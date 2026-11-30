#!/usr/bin/env python3
"""Pinned, offline Park Sojeong producer. No downloads, remote writes or deployment."""
from __future__ import annotations

import argparse
import copy
from datetime import datetime
import fcntl
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import types

HERE = Path(__file__).resolve().parent
PROFILE_SHA256 = "b3fbf5f8af57a63cbfb2b3f8457f849f8c0438f12bf335cb32aa9fba1c5ad7e3"
PLAN_SCHEMA = "production303-park-sojeong-plan/v1"
CHECKPOINT_SCHEMA = "production303-park-sojeong-checkpoint/v1"
LIMITS = {"TB": 25, "RL": 34, "DR": 78, "MS": 166}


class VoiceError(ValueError):
    def __init__(self, code, details=None):
        super().__init__(code)
        self.code, self.details = code, details or {}


def require(condition, code, details=None):
    if not condition:
        raise VoiceError(code, details)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def file_digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def audio_source_revision(script_sha256, recipe_sha256, wav_sha256, mp3_sha256):
    binding = {"script_sha256": script_sha256, "recipe_sha256": recipe_sha256,
               "wav_sha256": wav_sha256, "mp3_sha256": mp3_sha256}
    require(all(isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value)
                for value in binding.values()), "invalid_audio_source_revision_hash")
    return "sha256:" + digest(canonical(binding))


def utf16(text):
    return len(text.encode("utf-16-le")) // 2


def load_profile():
    raw = (HERE / "park-sojeong-profile.json").read_bytes()
    require(digest(raw) == PROFILE_SHA256, "pinned_profile_changed")
    return json.loads(raw)


def checked_profile(profile):
    expected = load_profile()
    require(profile is None or profile == expected, "pinned_profile_changed")
    return expected


def normalizer(profile):
    path = HERE / profile["normalizer"]["local_path"]
    raw = path.read_bytes()
    require(digest(raw) == profile["normalizer"]["sha256"], "pinned_normalizer_changed")
    blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    require(blob == profile["normalizer"]["git_blob_sha"], "pinned_normalizer_blob_changed")
    module = types.ModuleType("park_sojeong_pinned_normalizer")
    exec(compile(raw, str(path), "exec"), module.__dict__)
    require(module.RULESET == profile["normalizer"]["ruleset"], "normalizer_ruleset_changed")
    return module


def source_ranges(source, limit):
    """Preserve every character; split only at source lines or punctuation boundaries."""
    visible = [m for m in re.finditer(r"[^\r\n]+", source) if m[0].strip()]
    require(bool(visible), "empty_source")
    ranges = []
    boundary = re.compile(r"[.!?。！？][\"')\]”’』」]*[ \t]*(?=\s|$)|[,，、;；:：][ \t]+")
    for index, match in enumerate(visible):
        start = 0 if index == 0 else match.start()
        end = visible[index + 1].start() if index + 1 < len(visible) else len(source)
        cuts = [start + m.end() for m in boundary.finditer(source[start:end])] + [end]
        while end - start > limit:
            candidates = [cut for cut in cuts if start < cut <= start + limit and source[start:cut].strip()]
            require(bool(candidates), "clause_exceeds_chunk_limit", {"start_cp": start, "end_cp": end})
            cut = max(candidates)
            ranges.append((start, cut))
            start = cut
        if source[start:end].strip():
            ranges.append((start, end))
        elif ranges:
            ranges[-1] = (ranges[-1][0], end)
    require(ranges and ranges[0][0] == 0 and ranges[-1][1] == len(source)
            and all(a[1] == b[0] for a, b in zip(ranges, ranges[1:])), "source_coverage_mismatch")
    return ranges


def reviewed_flags(review, flags, script_sha256, normalizer_sha256):
    if review is None:
        return set()
    require(isinstance(review, dict) and review.get("schema") == "production303-normalization-review/v1"
            and review.get("script_sha256") == script_sha256
            and review.get("normalizer_sha256") == normalizer_sha256, "normalization_review_identity_mismatch")
    require(all(isinstance(review.get(key), str) and review[key].strip()
                for key in ("reviewed_by", "reviewed_at", "source_ref")), "normalization_review_provenance_missing")
    try:
        stamp = datetime.fromisoformat(review["reviewed_at"].replace("Z", "+00:00"))
    except ValueError:
        raise VoiceError("normalization_review_time_invalid") from None
    require(stamp.tzinfo is not None, "normalization_review_time_invalid")
    decisions = review.get("decisions")
    require(isinstance(decisions, list), "normalization_review_decisions_missing")
    allowed, seen = {flag["flag_id"] for flag in flags}, set()
    for row in decisions:
        require(isinstance(row, dict) and row.get("decision") == "retain_verbatim"
                and row.get("flag_id") in allowed and row["flag_id"] not in seen,
                "normalization_review_scope_mismatch")
        seen.add(row["flag_id"])
    return seen


def make_plan(source_bytes, lesson_id, profile=None, review=None):
    profile = checked_profile(profile)
    match = re.fullmatch(r"(TB|RL|DR|MS)-([0-9]{3})", lesson_id)
    require(match is not None and 1 <= int(match[2]) <= LIMITS[match[1]], "invalid_lesson_id")
    require(isinstance(source_bytes, bytes), "source_bytes_required")
    try:
        source = source_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise VoiceError("source_must_be_utf8") from None
    normalize = normalizer(profile).normalize
    chunks, flags = [], []
    for index, (start, end) in enumerate(source_ranges(source, profile["chunking"]["max_source_characters"])):
        raw = source[start:end]
        try:
            spoken, edits, unreviewed = normalize(raw)
        except ValueError:
            raise VoiceError("normalization_failed", {"chunk_index": index}) from None
        chunk_flags = []
        for flag in unreviewed:
            item = {**flag, "chunk_index": index, "source_start": start + flag["source_start"],
                    "source_end": start + flag["source_end"]}
            item["flag_id"] = digest(canonical(item))
            chunk_flags.append(item)
        flags.extend(chunk_flags)
        chunks.append({"index": index, "chunk_id": f"{lesson_id}:c{index:05d}",
            "start_cp": start, "end_cp": end, "start_utf16": utf16(source[:start]), "end_utf16": utf16(source[:end]),
            "source_text": raw, "spoken_text": spoken, "source_sha256": digest(raw.encode("utf-8")),
            "spoken_sha256": digest(spoken.encode("utf-8")), "normalization_edits": edits, "review_flags": chunk_flags})
    script_hash = digest(source_bytes)
    reviewed = reviewed_flags(review, flags, script_hash, profile["normalizer"]["sha256"])
    outstanding = sorted(flag["flag_id"] for flag in flags if flag["flag_id"] not in reviewed)
    migration = {key: profile[key] for key in ("migration_id", "voice_profile_id", "voice_profile_commit")}
    migration.update(sample_rate_hz=24000, channels=1, mp3_bitrate_bps=48000, video_aac_bitrate_bps=48000)
    plan = {"schema": PLAN_SCHEMA, "lesson_id": lesson_id, **{key: profile[key] for key in
            ("migration_id", "voice_profile_id", "voice_profile_commit")}, "voice_migration": migration,
        "profile_sha256": PROFILE_SHA256, "recipe_sha256": digest(canonical(profile)),
        "normalizer_sha256": profile["normalizer"]["sha256"], "normalization_ruleset": profile["normalizer"]["ruleset"],
        "script_sha256": script_hash, "source_script_revision_id": "sha256:" + script_hash,
        "source_bytes": len(source_bytes), "source_text": source,
        "chunks": chunks, "normalization_review": copy.deepcopy(review), "unreviewed_flag_ids": outstanding,
        "status": "blocked_normalization_review" if outstanding else "ready"}
    plan["plan_sha256"] = digest(canonical(plan))
    return plan


def validate_plan(plan, source_bytes, profile=None):
    require(isinstance(plan, dict) and plan.get("schema") == PLAN_SCHEMA, "invalid_plan")
    rebuilt = make_plan(source_bytes, plan.get("lesson_id", ""), profile, plan.get("normalization_review"))
    require(plan == rebuilt, "plan_or_source_changed")
    return rebuilt


def require_renderable(plan):
    require(plan.get("status") == "ready" and plan.get("unreviewed_flag_ids") == [], "unreviewed_normalization_flags",
            {"count": len(plan.get("unreviewed_flag_ids", []))})


def check_eos(tokens, actual_cap):
    require(actual_cap == 900, "generation_token_cap_changed")
    require(isinstance(tokens, list) and len(tokens) > 1 and all(type(x) is int for x in tokens), "invalid_generated_sequence")
    require(len(tokens) <= 900, "generation_exceeded_token_cap")
    require(tokens[-1] == 2150, "generation_did_not_end_with_eos", {"sequence_tokens": len(tokens)})
    require(2150 not in tokens[:-1], "eos_before_final_token")
    require(len(tokens) < 900, "eos_at_token_cap_requires_review", {"sequence_tokens": len(tokens)})
    return {"natural_eos": True, "eos_id": 2150, "sequence_tokens": len(tokens), "actual_max_new_tokens": actual_cap,
            "codec_frames": len(tokens) - 1, "expected_samples": (len(tokens) - 1) * 1920}


def validate_pcm(wave, sample_rate, eos):
    import numpy as np
    samples = np.asarray(wave)
    require(sample_rate == 24000 and samples.ndim == 1, "pcm_format_changed")
    require(len(samples) == eos["expected_samples"] and len(samples) > 0, "pcm_sample_count_mismatch")
    require(bool(np.isfinite(samples).all()), "nonfinite_pcm")
    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))
    require(peak <= 1.0, "clipped_pcm")
    require(rms > 1e-5, "silent_pcm")
    return {"sample_rate_hz": sample_rate, "channels": 1, "samples": len(samples),
            "seconds": len(samples) / sample_rate, "peak": peak, "rms": rms}


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        os.chmod(stream.name, 0o600)
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
        temporary = stream.name
    os.replace(temporary, path)


def verify_model(model_dir, profile=None):
    profile = checked_profile(profile)
    root = Path(model_dir).resolve(strict=True)
    verified = {}
    for name, expected in profile["model"]["files"].items():
        path = root / name
        require(path.is_file() and not path.is_symlink(), "missing_pinned_model_file", {"path": name})
        require(path.stat().st_size == expected["bytes"], "model_file_size_mismatch", {"path": name})
        require(file_digest(path) == expected["sha256"], "model_file_hash_mismatch", {"path": name})
        verified[name] = copy.deepcopy(expected)
    versions = {}
    for name, expected in profile["runtime"]["packages"].items():
        try:
            actual = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            raise VoiceError("runtime_package_missing", {"package": name}) from None
        require(actual == expected, "runtime_package_version_mismatch", {"package": name, "actual": actual})
        versions[name] = actual
    return {"model_directory": str(root), "repository": profile["model"]["repository"],
            "revision": profile["model"]["revision"], "files": verified, "packages": versions,
            "profile_sha256": PROFILE_SHA256, "model_loaded": False, "synthesis_performed": False}


def load_model(model_dir, profile):
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1")
    sys.dont_write_bytecode = True
    import torch
    from qwen_tts import Qwen3TTSModel
    torch.set_num_threads(4)
    torch.set_num_interop_threads(1)
    model = Qwen3TTSModel.from_pretrained(str(Path(model_dir).resolve()), device_map="cpu", dtype=torch.bfloat16,
        attn_implementation="sdpa", low_cpu_mem_usage=True, local_files_only=True)
    require(all(p.dtype == torch.bfloat16 and p.device.type == "cpu" for p in model.model.parameters()
                if p.is_floating_point()), "model_device_or_dtype_changed")
    require(int(model.model.config.talker_config.codec_eos_token_id) == 2150, "model_eos_id_changed")
    return model


def generate_chunk(model, spoken, profile):
    import torch
    observed = []
    talker, original = model.model.talker, model.model.talker.generate
    def observe(*args, **kwargs):
        require(kwargs.get("max_new_tokens") == 900, "generation_token_cap_changed")
        result = original(*args, **kwargs)
        require(tuple(result.sequences.shape[:1]) == (1,) and result.sequences.ndim == 2, "unexpected_generation_batch")
        observed.append(check_eos(result.sequences[0].tolist(), kwargs["max_new_tokens"]))
        return result
    talker.generate = observe
    try:
        torch.manual_seed(5192)
        with torch.inference_mode():
            waves, rate = model.generate_custom_voice(text=spoken, language="Korean", speaker="Sohee",
                instruct=profile["synthesis"]["instruct"], **profile["synthesis"]["options"])
    finally:
        talker.generate = original
    require(len(observed) == 1 and len(waves) == 1, "unexpected_generation_batch")
    return waves[0], rate, observed[0]


def identity(plan):
    keys = ("lesson_id", "migration_id", "voice_profile_id", "voice_profile_commit", "profile_sha256",
            "recipe_sha256", "script_sha256", "source_script_revision_id", "normalizer_sha256",
            "normalization_ruleset", "plan_sha256")
    return {**{key: plan[key] for key in keys}, "renderer_sha256": file_digest(Path(__file__))}


def verify_checkpoint(state, plan, directory):
    require(state.get("schema") == CHECKPOINT_SCHEMA and state.get("identity") == identity(plan), "checkpoint_identity_changed")
    rows = state.get("completed_chunks")
    require(isinstance(rows, list) and len(rows) <= len(plan["chunks"]), "invalid_checkpoint_chunks")
    for index, row in enumerate(rows):
        chunk = plan["chunks"][index]
        require(all(row.get(key) == chunk[key] for key in ("index", "chunk_id", "start_cp", "end_cp", "start_utf16",
                    "end_utf16", "source_sha256", "spoken_sha256")), "checkpoint_chunk_identity_changed")
        require(row.get("wav_file") == f"chunks/{index:05d}.wav", "invalid_checkpoint_output_path")
        path = directory / row["wav_file"]
        require(path.is_file() and not path.is_symlink() and path.stat().st_size == row.get("wav_bytes")
                and file_digest(path) == row.get("wav_sha256"), "checkpoint_audio_changed")
        eos = row.get("eos", {})
        require(eos.get("natural_eos") is True and eos.get("eos_id") == 2150 and eos.get("actual_max_new_tokens") == 900
                and 1 < eos.get("sequence_tokens", 0) < 900
                and eos.get("codec_frames") == eos["sequence_tokens"] - 1
                and eos.get("expected_samples") == (eos["sequence_tokens"] - 1) * 1920
                and row.get("signal", {}).get("samples") == eos["expected_samples"], "checkpoint_eos_or_pcm_changed")
    return rows


def save_chunk(directory, chunk, wave, rate, eos):
    import numpy as np
    import soundfile as sf
    signal = validate_pcm(wave, rate, eos)
    path = directory / "chunks" / f"{chunk['index']:05d}.wav"
    path.parent.mkdir(exist_ok=True, mode=0o700)
    require(not path.exists(), "orphaned_chunk_requires_review", {"chunk_index": chunk["index"]})
    require(shutil.disk_usage(directory).free > 128 * 1024 * 1024 + len(wave) * 4, "insufficient_output_disk")
    with tempfile.NamedTemporaryFile(suffix=".wav", dir=path.parent, delete=False) as temporary:
        name = temporary.name
    try:
        sf.write(name, wave, rate, subtype="FLOAT")
        restored, restored_rate = sf.read(name, dtype="float32")
        require(restored_rate == rate and np.array_equal(np.asarray(wave, dtype=np.float32), restored), "wav_roundtrip_changed_pcm")
        validate_pcm(restored, restored_rate, eos)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
    keys = ("index", "chunk_id", "start_cp", "end_cp", "start_utf16", "end_utf16", "source_sha256", "spoken_sha256")
    return {**{key: chunk[key] for key in keys}, "seed": 5192, "eos": eos, "signal": signal,
            "wav_file": str(path.relative_to(directory)), "wav_sha256": file_digest(path), "wav_bytes": path.stat().st_size}


def decode_sample_count(path):
    process = subprocess.Popen(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
        "-map", "0:a:0", "-ac", "1", "-ar", "24000", "-f", "f32le", "pipe:1"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    count = 0
    try:
        for raw in iter(lambda: process.stdout.read(1024 * 1024), b""):
            count += len(raw)
        require(process.wait() == 0 and count % 4 == 0, "mp3_decode_failed")
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
            process.wait()
    return count // 4


def assemble(directory, plan, state):
    import soundfile as sf
    rows = verify_checkpoint(state, plan, directory)
    require(len(rows) == len(plan["chunks"]), "incomplete_lecture")
    require(shutil.which("ffmpeg") and shutil.which("ffprobe"), "audio_encoder_missing")
    total = sum(row["signal"]["samples"] for row in rows)
    require(shutil.disk_usage(directory).free > total * 4 + (total / 24000) * 6000 + 128 * 1024 * 1024,
            "insufficient_assembly_disk")
    master, mp3 = directory / "audio.wav", directory / "audio.mp3"
    require(not master.exists() and not mp3.exists(), "uncommitted_final_outputs_require_review")
    with sf.SoundFile(master, mode="w", samplerate=24000, channels=1, subtype="FLOAT") as output:
        for row in rows:
            with sf.SoundFile(directory / row["wav_file"]) as source:
                require(source.samplerate == 24000 and source.channels == 1 and source.frames == row["signal"]["samples"],
                        "checkpoint_wav_format_changed")
                for block in source.blocks(blocksize=65536, dtype="float32"):
                    output.write(block)
    require(sf.info(master).frames == total, "assembled_pcm_sample_count_mismatch")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(master), "-map_metadata", "-1",
        "-c:a", "libmp3lame", "-b:a", "48k", "-ar", "24000", "-ac", "1", "-write_xing", "1", str(mp3)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    probe = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
        "stream=codec_name,sample_rate,channels,bit_rate", "-of", "json", str(mp3)], stderr=subprocess.DEVNULL))
    require(len(probe.get("streams", [])) == 1, "mp3_stream_count_changed")
    stream = probe["streams"][0]
    require(stream.get("codec_name") == "mp3" and stream.get("sample_rate") == "24000"
            and stream.get("channels") == 1 and stream.get("bit_rate") == "48000", "mp3_format_changed")
    require(decode_sample_count(mp3) == total, "mp3_decoded_sample_count_mismatch")
    outputs = {key: {"file": path.name, "sha256": file_digest(path), "bytes": path.stat().st_size}
               for key, path in (("wav", master), ("mp3", mp3))}
    binding = {"script_sha256": plan["script_sha256"], "recipe_sha256": plan["recipe_sha256"],
               "wav_sha256": outputs["wav"]["sha256"], "mp3_sha256": outputs["mp3"]["sha256"]}
    revision = audio_source_revision(**binding)
    manifest = {"schema": "production303-voice-generation-manifest/v1", **identity(plan), "voice_migration": plan["voice_migration"],
        "source_revision_id": revision, "actual_source_revision_id": revision, "source_revision_binding": binding,
        "wav_sha256": outputs["wav"]["sha256"], "mp3_sha256": outputs["mp3"]["sha256"],
        "status": "synthesized_pending_pronunciation_review", "sample_rate_hz": 24000, "channels": 1,
        "mp3_bitrate_bps": 48000, "video_aac_bitrate_bps": 48000, "samples": total, "seconds": total / 24000,
        "outputs": outputs, "chunks": rows, "model_verification": state["model_verification"],
        "normalization_review": plan["normalization_review"], "natural_eos_verified": True,
        "raw_pcm_length_verified": True, "mp3_decoded_samples_verified": True,
        "asr_verified": False, "human_listening_verified": False, "lexical_completeness_verified": False,
        "production_input_promoted": False, "old_audio_relabelled": False, "quality_approval": False}
    atomic_json(directory / "manifest.json", manifest)
    return manifest


def verify_final(directory, plan):
    manifest = json.loads((directory / "manifest.json").read_text())
    require(all(manifest.get(key) == value for key, value in identity(plan).items()), "manifest_identity_changed")
    for key, filename in (("wav", "audio.wav"), ("mp3", "audio.mp3")):
        row = manifest["outputs"][key]
        path = directory / filename
        require(row.get("file") == filename and path.is_file() and not path.is_symlink()
                and path.stat().st_size == row["bytes"] and file_digest(path) == row["sha256"], "final_audio_changed")
    binding = {"script_sha256": plan["script_sha256"], "recipe_sha256": plan["recipe_sha256"],
               "wav_sha256": manifest["outputs"]["wav"]["sha256"], "mp3_sha256": manifest["outputs"]["mp3"]["sha256"]}
    revision = audio_source_revision(**binding)
    require(manifest.get("source_revision_binding") == binding
            and manifest.get("source_revision_id") == manifest.get("actual_source_revision_id") == revision
            and all(manifest.get(key) == binding[key] for key in ("wav_sha256", "mp3_sha256")), "final_audio_source_revision_changed")
    return manifest


def render(plan, source_bytes, model_dir, output_dir, limit_chunks=None):
    profile = load_profile()
    validate_plan(plan, source_bytes, profile)
    require_renderable(plan)
    directory, model_root = Path(output_dir).resolve(), Path(model_dir).resolve(strict=True)
    require(not directory.is_relative_to(model_root) and not model_root.is_relative_to(directory), "output_overlaps_shared_model")
    require(limit_chunks is None or limit_chunks > 0, "invalid_chunk_budget")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / ".render.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise VoiceError("output_has_active_renderer") from None
        checkpoint = directory / "checkpoint.json"
        if checkpoint.exists():
            state = json.loads(checkpoint.read_text())
            require(json.loads((directory / "plan.json").read_text()) == plan, "checkpoint_plan_changed")
            verify_checkpoint(state, plan, directory)
        else:
            require(not any(path.name != ".render.lock" for path in directory.iterdir()), "output_directory_not_empty")
            state = {"schema": CHECKPOINT_SCHEMA, "identity": identity(plan), "completed_chunks": [], "status": "prepared"}
            atomic_json(directory / "plan.json", plan)
            atomic_json(checkpoint, state)
        if (directory / "manifest.json").exists():
            return verify_final(directory, plan)
        require(not state.get("failed_chunk"), "previous_chunk_failure_requires_review", state.get("failed_chunk"))
        if len(state["completed_chunks"]) < len(plan["chunks"]):
            verification = verify_model(model_root, profile)
            state["model_verification"] = verification
            atomic_json(checkpoint, state)
            model = load_model(model_root, profile)
            begin = len(state["completed_chunks"])
            end = len(plan["chunks"]) if limit_chunks is None else min(len(plan["chunks"]), begin + limit_chunks)
            for chunk in plan["chunks"][begin:end]:
                try:
                    wave, rate, eos = generate_chunk(model, chunk["spoken_text"], profile)
                    row = save_chunk(directory, chunk, wave, rate, eos)
                except Exception as exc:
                    state["failed_chunk"] = {"index": chunk["index"], "code": exc.code if isinstance(exc, VoiceError)
                                             else "generation_or_storage_failed", "error_type": type(exc).__name__}
                    state["status"] = "blocked"
                    atomic_json(checkpoint, state)
                    raise
                state["completed_chunks"].append(row)
                state["status"] = "partial"
                atomic_json(checkpoint, state)
                print(json.dumps({"event": "chunk_saved", "lesson_id": plan["lesson_id"], "index": chunk["index"],
                                  "seconds": row["signal"]["seconds"], "sha256": row["wav_sha256"]}), flush=True)
            del model
        if len(state["completed_chunks"]) < len(plan["chunks"]):
            return {"status": "partial", "completed_chunks": len(state["completed_chunks"]), "total_chunks": len(plan["chunks"])}
        manifest = assemble(directory, plan, state)
        state["status"] = manifest["status"]
        atomic_json(checkpoint, state)
        return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("plan")
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--lesson-id", required=True)
    p.add_argument("--review", type=Path)
    p.add_argument("--output", type=Path, required=True)
    p = commands.add_parser("check-model")
    p.add_argument("--model-dir", type=Path, required=True)
    p.add_argument("--report", type=Path)
    for command in ("render", "verify"):
        p = commands.add_parser(command)
        p.add_argument("--source", type=Path, required=True)
        p.add_argument("--plan", type=Path, required=True)
        p.add_argument("--output-dir", type=Path, required=True)
        if command == "render":
            p.add_argument("--model-dir", type=Path, required=True)
            p.add_argument("--limit-chunks", "--max-chunks", dest="limit_chunks", type=int,
                           help="Save at most this many new chunks, then stop; repeat the command to resume")
    args = parser.parse_args()
    try:
        if args.command == "plan":
            review = json.loads(args.review.read_text()) if args.review else None
            plan = make_plan(args.source.read_bytes(), args.lesson_id, review=review)
            atomic_json(args.output, plan)
            print(json.dumps({"status": plan["status"], "lesson_id": plan["lesson_id"], "chunks": len(plan["chunks"]),
                              "unreviewed_flags": len(plan["unreviewed_flag_ids"]), "plan_sha256": plan["plan_sha256"]}))
            return 2 if plan["unreviewed_flag_ids"] else 0
        if args.command == "check-model":
            report = verify_model(args.model_dir)
            if args.report:
                atomic_json(args.report, report)
            print(json.dumps({"status": "pinned_model_verified", "files": len(report["files"]),
                              "revision": report["revision"], "model_loaded": False, "synthesis_performed": False}))
            return 0
        plan, source = json.loads(args.plan.read_text()), args.source.read_bytes()
        validate_plan(plan, source)
        result = (render(plan, source, args.model_dir, args.output_dir, args.limit_chunks)
                  if args.command == "render" else verify_final(args.output_dir, plan))
        print(json.dumps({"status": result["status"], "lesson_id": plan["lesson_id"], "quality_approval": False}))
        return 0
    except VoiceError as exc:
        print(json.dumps({"status": "blocked", "code": exc.code, "details": exc.details}), file=sys.stderr)
        return 1
    except Exception as exc:
        print(json.dumps({"status": "failed", "error_type": type(exc).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
