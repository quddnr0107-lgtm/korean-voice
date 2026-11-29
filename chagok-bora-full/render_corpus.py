"""Resumable Chagok corpus synthesis with the approved original Bora sample recipe.

Public curriculum only. The workflow downloads pinned assets first, then invokes
render inside the original unprivileged offline network namespace. A receipt is
the commit marker: publishers may read a clip only after its receipt appears.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
REVISION = "0c0e3051f131929182e2c023b9537f8b1c68adfe"
SEED, SAMPLE_RATE, MAX_NEW_TOKENS = 5192, 24000, 1100
# A single confirmed pronunciation recovery; all three source identity fields
# must match. The original text, voice, instruction, and sampling stay intact.
SEED_OVERRIDES = {
    ("30ac3aa69bc08a9d7508e9b1ea93b9e780372e937647041aa943389f3ca4bb42",
     "Japanese", "水。"): 7319,
}
LANGUAGES = {"English", "Japanese", "Korean"}
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}\Z")
HASH_RE = re.compile(r"[0-9a-f]{64}\Z")
SAMPLING = dict(non_streaming_mode=True, do_sample=True, temperature=0.8,
                top_p=0.9, top_k=50, repetition_penalty=1.05,
                subtalker_dosample=True, subtalker_temperature=0.9,
                subtalker_top_p=1.0, subtalker_top_k=50)
STYLE = ("Speak Korean to one learner. Ask the questions with genuine curiosity, "
         "then explain with clear, conversational phrasing. Keep a consistent "
         "speaking voice throughout the paragraph. Allow occasional quiet, "
         "unforced inhalations and small thoughtful pauses at natural phrase "
         "boundaries when the meaning calls for them. Keep the vocal affect "
         "appropriate to the subject, and keep the spoken words clear and complete.")
PACKAGES = {"torch": "2.8.0+cpu", "torchaudio": "2.8.0+cpu", "qwen-tts": "0.1.1",
            "transformers": "4.57.3", "numpy": "2.5.4", "soundfile": "0.14.0",
            "scipy": "1.18.1"}
STOP_REQUESTED = False


class ClipError(RuntimeError):
    pass


def require(condition, code):
    if not condition:
        raise ClipError(code)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def file_hash(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def style_for(language):
    require(language in LANGUAGES, "unsupported_language")
    return STYLE.replace("Speak Korean to one learner.",
                         "Speak " + language + " to one learner.", 1)


def seed_for(job=None):
    if job is None:
        return SEED
    key = (job.get("id"), job.get("language"), job.get("text"))
    return SEED_OVERRIDES.get(key, SEED)


def recipe_for(language, job=None):
    require(job is None or job.get("language") == language, "recipe_language_mismatch")
    return dict(schema="chagok-bora-recipe/v1", model=MODEL, model_revision=REVISION,
                speaker="Sohee", language=language, instruct=style_for(language),
                seed=seed_for(job), sampling=dict(SAMPLING, max_new_tokens=MAX_NEW_TOKENS),
                device="cpu", dtype="float32", attention="sdpa", cpu_threads=4,
                cpu_interop_threads=1, packages=PACKAGES,
                sample_rate=SAMPLE_RATE, channels=1, codec="libmp3lame",
                bitrate="48k", pcm_subtype="PCM_16", audio_trimmed=False,
                audio_filtered=False, tempo_factor=1, pitch_shift=0)


def source_hash(job):
    return digest(dict(language=job["language"], text=job["text"]))


def load_jobs(path):
    path = Path(path)
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
    else:
        data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        require(data.get("schema") == "chagok-bora-corpus/v1", "corpus_schema")
        jobs = data.get("jobs")
    else:
        jobs = data
    require(isinstance(jobs, list) and bool(jobs), "empty_or_invalid_jobs")
    ids, texts = set(), set()
    for job in jobs:
        require(isinstance(job, dict), "invalid_job")
        item_id = job.get("id")
        require(isinstance(item_id, str) and bool(ID_RE.fullmatch(item_id))
                and ".." not in item_id, "invalid_job_id")
        require(item_id not in ids, "duplicate_job_id")
        ids.add(item_id)
        require(job.get("language") in LANGUAGES, "unsupported_language")
        text = job.get("text")
        require(isinstance(text, str) and bool(text.strip())
                and len(text) <= 2000 and "\x00" not in text, "invalid_job_text")
        key = job["language"], text
        require(key not in texts, "duplicate_language_and_text")
        texts.add(key)
    return sorted(jobs, key=lambda job: job["id"])


def select_jobs(jobs, shard, shards, job_ids=None):
    require(type(shard) is int and type(shards) is int
            and 1 <= shards <= 256 and 0 <= shard < shards, "invalid_shard")
    if job_ids is not None:
        require(isinstance(job_ids, list) and bool(job_ids)
                and len(set(job_ids)) == len(job_ids), "invalid_explicit_job_ids")
        wanted = set(job_ids)
        found = [job for job in sorted(jobs, key=lambda job: job["id"]) if job["id"] in wanted]
        require(len(found) == len(wanted), "explicit_job_id_not_found")
        return found
    return sorted(jobs, key=lambda job: job["id"])[shard::shards]


def regular(path):
    p = Path(path)
    return p.is_file() and not p.is_symlink()


def atomic_json(path, value):
    path = Path(path)
    require(not path.is_symlink(), "json_symlink")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".checkpoint-", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def decode_check(path):
    require(regular(path) and 0 < Path(path).stat().st_size <= 2 * 1024 * 1024,
            "mp3_file_invalid")
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-xerror", "-i", str(path), "-f", "null", "-"],
                   check=True, capture_output=True, timeout=60)
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                            "-show_entries", "stream=sample_rate,channels,bit_rate",
                            "-of", "json", str(path)], check=True,
                           capture_output=True, text=True, timeout=30)
    streams = json.loads(probe.stdout).get("streams", [])
    require(len(streams) == 1 and streams[0].get("sample_rate") == str(SAMPLE_RATE)
            and streams[0].get("channels") == 1
            and streams[0].get("bit_rate") == "48000", "mp3_format_mismatch")


def verify_clip(directory, job, decode=True):
    """Return a verified checkpoint, or None; never trust existence alone."""
    directory = Path(directory)
    mp3 = directory / (job["id"] + ".mp3")
    receipt_path = directory / (job["id"] + ".receipt.json")
    try:
        if not regular(receipt_path) or receipt_path.stat().st_size > 128 * 1024:
            return None
        row = json.loads(receipt_path.read_text(encoding="utf-8"))
        recipe = recipe_for(job["language"], job)
        require(row.get("schema") == "chagok-bora-clip/v1" and row.get("status") == "ready",
                "receipt_schema_or_status")
        require(all(row.get(key) == job[key] for key in ("id", "language", "text")),
                "receipt_source_mismatch")
        require(row.get("source_sha256") == source_hash(job)
                and row.get("recipe_sha256") == digest(recipe)
                and row.get("recipe") == recipe, "receipt_recipe_mismatch")
        require(row.get("seed", recipe["seed"]) == recipe["seed"], "receipt_seed_mismatch")
        require(row.get("mp3_file") == mp3.name and regular(mp3)
                and row.get("mp3_bytes") == mp3.stat().st_size
                and bool(HASH_RE.fullmatch(str(row.get("mp3_sha256", ""))))
                and file_hash(mp3) == row["mp3_sha256"], "mp3_integrity_mismatch")
        stats = row.get("signal", {})
        require(stats.get("blocked") is False and stats.get("sample_rate") == SAMPLE_RATE
                and type(stats.get("samples")) is int and stats["samples"] > 0
                and isinstance(stats.get("seconds"), (int, float))
                and math.isfinite(stats["seconds"]) and 0 < stats["seconds"] < 90,
                "invalid_signal_receipt")
        require(row.get("eos", {}).get("natural_eos") is True, "eos_receipt_invalid")
        if decode:
            decode_check(mp3)
        return row
    except (ClipError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None


def checkpoint_receipt(job, output, stats, eos, elapsed, attempt, assets_digest):
    mp3 = Path(output) / (job["id"] + ".mp3")
    recipe = recipe_for(job["language"], job)
    row = dict(schema="chagok-bora-clip/v1", status="ready", id=job["id"],
               language=job["language"], text=job["text"], source_sha256=source_hash(job),
               recipe=recipe, recipe_sha256=digest(recipe),
               seed=recipe["seed"],
               model_asset_manifest_sha256=assets_digest, mp3_file=mp3.name,
               mp3_sha256=file_hash(mp3), mp3_bytes=mp3.stat().st_size,
               signal=stats, eos=eos, generation_seconds=elapsed,
               attempt_count=attempt, asr_performed=False,
               created_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    atomic_json(Path(output) / (job["id"] + ".receipt.json"), row)
    return row


class OriginalBora:
    def __init__(self, model_dir):
        sys.path.insert(0, str(ROOT / "bora-production"))
        import fp32_renderer as original
        original.require_guard()
        require(original.MODEL_REPOSITORY == MODEL and original.MODEL_REVISION == REVISION
                and original.SAMPLING == SAMPLING and original.STYLES["explain"] == STYLE,
                "approved_original_recipe_changed")
        require({key: importlib.metadata.version(key) for key in PACKAGES} == PACKAGES,
                "runtime_package_mismatch")
        assets = original.verify_assets(model_dir, original.MODEL_REQUIRED, REVISION)
        self.assets_digest = digest(assets)
        self.original = original
        with original.quiet_native():
            import numpy as np
            import torch
            import soundfile as sf
            from qwen_tts import Qwen3TTSModel
            torch.set_num_threads(4)
            torch.set_num_interop_threads(1)
            model = Qwen3TTSModel.from_pretrained(str(model_dir), device_map="cpu",
                dtype=torch.float32, attn_implementation="sdpa",
                low_cpu_mem_usage=True, local_files_only=True)
        require({p.dtype for p in model.model.parameters() if p.is_floating_point()}
                == {torch.float32} and {p.device.type for p in model.model.parameters()}
                == {"cpu"}, "model_precision_or_device_mismatch")
        self.np, self.torch, self.sf, self.model = np, torch, sf, model

    def produce(self, job, output, attempt):
        self.stage = "generation"
        begin = time.perf_counter()
        original, torch, model = self.original, self.torch, self.model
        observed = {}
        talker = model.model.talker
        previous_generate = talker.generate
        eos_id = int(model.model.config.talker_config.codec_eos_token_id)

        def observe(*args, **kwargs):
            result = previous_generate(*args, **kwargs)
            observed.update(original.eos_observation(result.sequences[0].tolist(),
                                                     eos_id, MAX_NEW_TOKENS))
            return result

        def deadline(*args):
            raise ClipError("generation_timeout_480s")

        previous_alarm = signal.signal(signal.SIGALRM, deadline)
        talker.generate = observe
        signal.alarm(480)
        try:
            with original.quiet_native(), torch.inference_mode():
                torch.manual_seed(seed_for(job))
                waves, rate = model.generate_custom_voice(text=job["text"],
                    language=job["language"], speaker="Sohee", instruct=style_for(job["language"]),
                    **SAMPLING, max_new_tokens=MAX_NEW_TOKENS)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous_alarm)
            talker.generate = previous_generate
        require(len(waves) == 1 and rate == SAMPLE_RATE, "wave_count_or_rate")
        require(observed.get("natural_eos") is True, "natural_eos_missing")
        self.stage = "signal"
        wave = self.np.asarray(waves[0], dtype=self.np.float32)
        stats = original.signal_stats(wave, rate, max_seconds=90)
        require(stats["blocked"] is False and stats["samples"] > 0,
                "signal_invalid:" + ",".join(stats.get("reasons", [])))
        # No minimum duration: a genuine one-word utterance can be under one second.
        output = Path(output)
        with tempfile.TemporaryDirectory(prefix=".clip-work-", dir=output) as temporary:
            self.stage = "encode"
            wav = Path(temporary) / "raw.wav"
            encoded = Path(temporary) / "audio.mp3"
            self.sf.write(str(wav), wave, rate, subtype="PCM_16")
            subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                "-i", str(wav), "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "48k",
                "-ar", "24000", "-ac", "1", str(encoded)], check=True,
                capture_output=True, timeout=60)
            decode_check(encoded)
            destination = output / (job["id"] + ".mp3")
            require(not destination.is_symlink(), "mp3_symlink")
            with encoded.open("rb") as handle:
                os.fsync(handle.fileno())
            os.replace(encoded, destination)
        self.stage = "checkpoint"
        return checkpoint_receipt(job, output, stats, observed, time.perf_counter()-begin,
                                  attempt, self.assets_digest)


def error_record(error):
    if isinstance(error, ClipError):
        return dict(type=type(error).__name__, code=str(error)[:240])
    if isinstance(error, subprocess.CalledProcessError):
        return dict(type=type(error).__name__, code="media_command_failed",
                    command=Path(str(error.cmd[0])).name, returncode=error.returncode)
    if isinstance(error, subprocess.TimeoutExpired):
        return dict(type=type(error).__name__, code="media_command_timeout")
    if isinstance(error, OSError):
        return dict(type=type(error).__name__, code="filesystem_or_runtime_io_error", errno=error.errno)
    if isinstance(error, MemoryError) or "out of memory" in str(error).lower():
        return dict(type=type(error).__name__, code="out_of_memory")
    # Omit arbitrary exception strings, which can include full source or environment values.
    return dict(type=type(error).__name__, code="unexpected_generation_error")


def run_shard(jobs, output, shard, shards, producer_factory, soft_deadline_seconds=18000,
              max_attempts=2, stop_requested=None, job_ids=None):
    require(max_attempts in (1, 2), "max_attempts_must_be_one_or_two")
    require(soft_deadline_seconds > 0, "invalid_soft_deadline")
    out = Path(output)
    require(not out.is_symlink() and not any(p.is_symlink() for p in out.parents),
            "output_symlink")
    out.mkdir(parents=True, exist_ok=True)
    selected = select_jobs(jobs, shard, shards, job_ids)
    started = time.perf_counter()
    stop_requested = stop_requested or (lambda: STOP_REQUESTED)
    states = {job["id"]: dict(id=job["id"], status="pending") for job in selected}
    summary_path = out / f"shard-{shard:03d}-summary.json"
    summary = dict(schema="chagok-bora-shard/v1", shard=shard, shards=shards,
                   total_corpus=len(jobs), total_selected=len(selected),
                   selection_mode="explicit_ids" if job_ids is not None else "shard",
                   selected_ids_sha256=digest([job["id"] for job in selected]),
                   started_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))

    def save(reason=None):
        counts = collections.Counter(row["status"] for row in states.values())
        ready = counts["generated"] + counts["reused"]
        status = "complete" if ready == len(selected) else "incomplete"
        summary.update(status=status, ready=ready, generated=counts["generated"],
                       reused=counts["reused"], failed=counts["failed"],
                       pending=counts["pending"], elapsed_seconds=time.perf_counter()-started,
                       stop_reason=reason, records=list(states.values()))
        atomic_json(summary_path, summary)
        return summary

    save("checking_existing_checkpoints")
    for job in selected:
        if verify_clip(out, job) is not None:
            states[job["id"]] = dict(id=job["id"], status="reused")
    save()
    remaining = [job for job in selected if states[job["id"]]["status"] == "pending"]
    if not remaining:
        return save()
    if stop_requested() or time.perf_counter()-started >= soft_deadline_seconds:
        return save("stopped_before_model_load")
    try:
        producer = producer_factory()
    except Exception as error:
        summary["initialization_error"] = error_record(error)
        save("model_initialization_failed")
        raise
    for job in remaining:
        if stop_requested() or time.perf_counter()-started >= soft_deadline_seconds:
            return save("stop_requested" if stop_requested() else "soft_deadline")
        attempts = []
        for attempt in range(1, max_attempts + 1):
            if stop_requested() or time.perf_counter()-started >= soft_deadline_seconds:
                return save("stop_requested" if stop_requested() else "soft_deadline")
            try:
                producer.produce(job, out, attempt)
                require(verify_clip(out, job, decode=False) is not None,
                        "new_checkpoint_verification_failed")
                states[job["id"]] = dict(id=job["id"], status="generated",
                                         attempt_count=attempt, prior_errors=attempts)
                save()
                print(json.dumps(dict(status="audio_ready", id=job["id"],
                                      ready=summary["ready"], total=len(selected))), flush=True)
                break
            except Exception as error:
                failure = dict(attempt=attempt, stage=getattr(producer, "stage", "job"),
                               **error_record(error))
                attempts.append(failure)
                states[job["id"]] = dict(id=job["id"], status="failed", attempts=attempts)
                save()
                print(json.dumps(dict(status="clip_failed", id=job["id"], **failure)), flush=True)
    return save()


def main():
    global STOP_REQUESTED
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("validate", "download", "render", "verify"))
    parser.add_argument("--corpus")
    parser.add_argument("--model-dir")
    parser.add_argument("--output-dir")
    parser.add_argument("--shards", type=int, default=40)
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--job-ids", help="Exact comma-separated job IDs; overrides shard selection.")
    parser.add_argument("--soft-deadline-seconds", type=float, default=18000)
    parser.add_argument("--max-attempts", type=int, choices=(1, 2), default=2)
    args = parser.parse_args()
    if args.mode == "download":
        require(bool(args.model_dir), "model_dir_required")
        sys.path.insert(0, str(ROOT / "bora-production"))
        from no_asr_preview import download
        download(args.model_dir)
        return 0
    require(bool(args.corpus), "corpus_required")
    jobs = load_jobs(args.corpus)
    job_ids = args.job_ids.split(",") if args.job_ids is not None else None
    selected = select_jobs(jobs, args.shard, args.shards, job_ids)
    if args.mode == "validate":
        print(json.dumps(dict(status="valid", unique_jobs=len(jobs),
                              languages=dict(collections.Counter(j["language"] for j in jobs)),
                              selected=len(selected), shard=args.shard, shards=args.shards)))
        return 0
    require(bool(args.output_dir), "output_dir_required")
    if args.mode == "verify":
        ready = [j["id"] for j in selected if verify_clip(args.output_dir, j) is not None]
        ready_set = set(ready)
        print(json.dumps(dict(status="complete" if len(ready) == len(selected) else "incomplete",
                              ready=len(ready), total_selected=len(selected),
                              missing=[j["id"] for j in selected if j["id"] not in ready_set])))
        return 0 if len(ready) == len(selected) else 2
    require(bool(args.model_dir), "model_dir_required")
    def stop(signum, frame):
        global STOP_REQUESTED
        STOP_REQUESTED = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    summary = run_shard(jobs, args.output_dir, args.shard, args.shards,
                        lambda: OriginalBora(args.model_dir),
                        args.soft_deadline_seconds, args.max_attempts, job_ids=job_ids)
    print(json.dumps({k: v for k, v in summary.items() if k != "records"}), flush=True)
    return 0 if summary["status"] == "complete" else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(status="fatal", **error_record(error))), file=sys.stderr, flush=True)
        raise SystemExit(1)
