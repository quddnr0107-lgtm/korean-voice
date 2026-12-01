#!/usr/bin/env python3
"""Executable, opt-in Park Sojeong acceleration trials; never production approval.

The frozen CPU producer remains authoritative. This module reuses its profile,
normalizer and plans, but writes a new candidate recipe for each runtime/batch.
Optional inference packages are imported only by the selected native backend.
HTTP engines can be started as owned, loopback-only subprocesses using verified
local weights. Existing endpoints require an explicitly pinned identity document.
"""
from __future__ import annotations

import argparse
import array
import concurrent.futures
import contextlib
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import inspect
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import park_sojeong_contract as contract

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
ENGINES = ("native-cuda", "vllm-omni", "sglang-omni")
ENGINE_COMMITS = {"vllm-omni": "b8699bf29afe2c61aee0ad2454141fc007b8f06b",
                  "sglang-omni": "7b2818129760a5cb105b2ff5f7ec64220675b0a1"}
SCHEMA = "park-sojeong-acceleration-trial/v1"
CORPUS_SCHEMA = "park-sojeong-benchmark-corpus/v1"
IDENTITY_SCHEMA = "park-sojeong-serving-identity/v1"
PROFILE_HASH = "b3fbf5f8af57a63cbfb2b3f8457f849f8c0438f12bf335cb32aa9fba1c5ad7e3"
MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
REVISION = "0c0e3051f131929182e2c023b9537f8b1c68adfe"
INFERENCE_HASH = "e1da450732857c1f5fe3e36ebab85db2f6dc6a48caaff6973f463384e30275e4"
MODELING_HASH = "25c42656bcf810f06ef6bc1839bd7083f3c8cfedac3a147c4060b4262b1c96a0"
MAX_AUDIO_BYTES = 16 * 1024 * 1024
CAP, SEED, RATE, FRAME_SAMPLES = 900, 5192, 24000, 1920


class CandidateError(ValueError):
    """Stable, non-sensitive failure code; do not include manuscript/API bodies."""


def require(ok, code):
    if not ok:
        raise CandidateError(code)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def identity(value):
    return digest(canonical(value))


def read_json(path, cap=16 * 1024 * 1024):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= cap,
            "invalid_json_file")
    return contract.parse(path.read_bytes())


def atomic(path, raw):
    path = Path(path)
    require(not path.is_symlink(), "symlink_output_refused")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        os.chmod(temporary, 0o600)
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_json(path, value):
    atomic(path, json.dumps(value, ensure_ascii=False, indent=2,
                           allow_nan=False).encode("utf-8") + b"\n")


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def frozen_voice():
    # No import-time inference, network access, or production permission check.
    # Verify source before importing it, exactly as the production recipe does.
    recipe = read_json(HERE / "park-sojeong-recipe.json")
    require(contract.identity(recipe) == contract.RECIPE_SHA256, "canonical_recipe_changed")
    for name, expected in recipe["frozen_files"].items():
        path = HERE / "park_sojeong_voice" / name
        require(path.is_file() and not path.is_symlink() and file_hash(path) == expected,
                "frozen_voice_file_changed")
    voice = contract.voice()
    profile = voice.load_profile()
    require(voice.PROFILE_SHA256 == PROFILE_HASH
            and profile["model"]["repository"] == MODEL
            and profile["model"]["revision"] == REVISION,
            "canonical_profile_changed")
    return voice, profile


def verify_model_files(directory, profile):
    directory = Path(directory).resolve(strict=True)
    require(directory.is_dir(), "model_directory_missing")
    for name, expected in profile["model"]["files"].items():
        path = directory / name
        require(path.is_file() and not path.is_symlink(), "pinned_model_file_missing")
        require(path.stat().st_size == expected["bytes"]
                and file_hash(path) == expected["sha256"], "pinned_model_file_changed")
    config = read_json(directory / "config.json")
    require(config.get("tts_model_type") == "custom_voice"
            and config.get("tts_model_size") == "1b7", "wrong_custom_voice_checkpoint")
    return {"model_repository": MODEL, "model_revision": REVISION,
            "model_files": profile["model"]["files"],
            "model_directory": str(directory), "model_files_verified_locally": True}


def resolved_sampling(directory, profile):
    # qwen-tts 0.1.1 merges explicit arguments over generation_config over these
    # hard defaults. Keep residual predictor defaults separate from talker .8.
    defaults = {"do_sample": True, "top_k": 50, "top_p": 1.0,
                "temperature": 0.9, "repetition_penalty": 1.05,
                "subtalker_dosample": True, "subtalker_top_k": 50,
                "subtalker_top_p": 1.0, "subtalker_temperature": 0.9,
                "max_new_tokens": 2048}
    stored = read_json(Path(directory) / "generation_config.json")
    defaults.update({key: stored[key] for key in defaults if key in stored})
    defaults.update(profile["synthesis"]["options"])
    return defaults


def normalize_sample(voice, profile, row):
    source = row.get("source_text")
    require(isinstance(source, str) and 0 < len(source) <= 220, "benchmark_source_length_invalid")
    spoken, edits, flags = voice.normalizer(profile).normalize(source)
    require(not flags, "benchmark_normalization_review_required")
    return {"sample_id": row["sample_id"], "category": row.get("category", "canonical_chunk"),
            "source_text": source, "spoken_text": spoken,
            "source_sha256": digest(source.encode()), "spoken_sha256": digest(spoken.encode()),
            "normalization_edits": edits}


def load_corpus(path=None):
    voice, profile = frozen_voice()
    if path is None:
        payload = read_json(HERE / "park-sojeong-benchmark-fixtures.json")
        require(payload.get("schema") == "park-sojeong-public-benchmark-fixtures/v1",
                "fixture_schema_invalid")
        rows = [normalize_sample(voice, profile, row) for row in payload["samples"]]
        corpus = {"schema": CORPUS_SCHEMA, "profile_sha256": PROFILE_HASH,
                  "source_kind": "synthetic_public_benchmark_not_lecture_text",
                  "fixture_file_sha256": file_hash(HERE / "park-sojeong-benchmark-fixtures.json"),
                  "samples": rows}
        corpus["corpus_sha256"] = identity(corpus)
    else:
        corpus = read_json(path)
    require(corpus.get("schema") == CORPUS_SCHEMA
            and corpus.get("profile_sha256") == PROFILE_HASH,
            "benchmark_corpus_profile_mismatch")
    require(corpus.get("corpus_sha256") == identity({k: v for k, v in corpus.items()
                                                     if k != "corpus_sha256"}),
            "benchmark_corpus_digest_mismatch")
    rows = corpus.get("samples")
    require(isinstance(rows, list) and 20 <= len(rows) <= 30, "benchmark_needs_20_to_30_samples")
    seen = set()
    for row in rows:
        sample_id = row.get("sample_id")
        require(isinstance(sample_id, str) and re.fullmatch(r"[A-Za-z0-9:_-]{1,90}", sample_id)
                and sample_id not in seen, "benchmark_sample_id_invalid")
        seen.add(sample_id)
        for key in ("source", "spoken"):
            require(isinstance(row.get(key + "_text"), str) and row[key + "_text"].strip()
                    and digest(row[key + "_text"].encode()) == row.get(key + "_sha256"),
                    "benchmark_text_digest_mismatch")
        require(len(row["source_text"]) <= 220, "benchmark_source_length_invalid")
    return corpus, profile


def corpus_from_plans(paths, count=24):
    require(20 <= count <= 30, "benchmark_needs_20_to_30_samples")
    voice, _ = frozen_voice()
    rows, inputs = [], []
    for path in paths:
        plan = read_json(path)
        source = plan.get("source_text")
        require(isinstance(source, str), "canonical_full_plan_required")
        voice.validate_plan(plan, source.encode())
        voice.require_renderable(plan)
        inputs.append({key: plan[key] for key in ("lesson_id", "plan_sha256", "script_sha256")})
        for chunk in plan["chunks"]:
            rows.append({"sample_id": chunk["chunk_id"], "category": "canonical_chunk",
                         **{key: chunk[key] for key in ("source_text", "spoken_text", "source_sha256", "spoken_sha256")},
                         "source_plan_sha256": plan["plan_sha256"],
                         "normalization_edits": chunk["normalization_edits"]})
    require(len(rows) >= count, "insufficient_canonical_chunks_for_benchmark")
    # Deterministic spread includes the first and last available chunks.
    selected = [rows[(i * (len(rows) - 1)) // (count - 1)] for i in range(count)]
    require(len({r["sample_id"] for r in selected}) == count, "duplicate_canonical_chunk")
    corpus = {"schema": CORPUS_SCHEMA, "profile_sha256": PROFILE_HASH,
              "source_kind": "verified_canonical_plans", "source_plans": inputs,
              "selection": "deterministic_even_spread_in_input_order", "samples": selected}
    corpus["corpus_sha256"] = identity(corpus)
    return corpus


def signal_summary(samples, eos=None):
    require(0 < len(samples) <= (CAP - 2) * FRAME_SAMPLES, "audio_length_outside_eos_cap")
    require(len(samples) % FRAME_SAMPLES == 0, "audio_codec_frame_coverage_invalid")
    require(all(math.isfinite(float(value)) for value in samples), "nonfinite_pcm")
    peak = max(abs(float(value)) for value in samples)
    rms = math.sqrt(sum(float(value) ** 2 for value in samples) / len(samples))
    require(peak <= 1.0 and rms > 1e-5, "clipped_or_silent_pcm")
    if eos is not None:
        require(len(samples) == eos["expected_samples"], "pcm_eos_sample_count_mismatch")
    return {"sample_rate_hz": RATE, "channels": 1, "samples": len(samples),
            "seconds": len(samples) / RATE, "peak": peak, "rms": rms}


def encode_float_wav(samples):
    values = array.array("f", samples)
    if sys.byteorder != "little":
        values.byteswap()
    pcm = values.tobytes()
    fmt = struct.pack("<HHIIHH", 3, 1, RATE, RATE * 4, 4, 32)
    fact = struct.pack("<I", len(values))
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    chunks += b"fact" + struct.pack("<I", len(fact)) + fact
    chunks += b"data" + struct.pack("<I", len(pcm)) + pcm
    return b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WAVE" + chunks


def decode_wav(raw):
    require(len(raw) <= MAX_AUDIO_BYTES and len(raw) >= 44 and raw[:4] == b"RIFF"
            and raw[8:12] == b"WAVE" and struct.unpack_from("<I", raw, 4)[0] + 8 == len(raw),
            "invalid_or_partial_wav")
    offset, fmt, pcm = 12, None, None
    while offset + 8 <= len(raw):
        name, size = raw[offset:offset + 4], struct.unpack_from("<I", raw, offset + 4)[0]
        end = offset + 8 + size
        require(end <= len(raw), "invalid_or_partial_wav")
        body = raw[offset + 8:end]
        if name == b"fmt ":
            require(fmt is None and size >= 16, "invalid_wav_format")
            fmt = body
        elif name == b"data":
            require(pcm is None, "multiple_wav_data_chunks")
            pcm = body
        offset = end + (size % 2)
    require(offset == len(raw) and fmt is not None and pcm is not None, "invalid_or_partial_wav")
    code, channels, rate, byte_rate, alignment, bits = struct.unpack_from("<HHIIHH", fmt)
    if code == 65534:
        require(len(fmt) >= 40 and fmt[28:40] == bytes.fromhex("00001000800000aa00389b71"),
                "unsupported_wav_extensible_format")
        code = struct.unpack_from("<I", fmt, 24)[0]
    require(channels == 1 and rate == RATE and (code, bits) in ((1, 16), (3, 32))
            and alignment == bits // 8 and byte_rate == RATE * alignment
            and len(pcm) % alignment == 0, "wav_must_be_native_24khz_mono")
    values = array.array("h" if code == 1 else "f")
    values.frombytes(pcm)
    if sys.byteorder != "little":
        values.byteswap()
    samples = [value / 32768.0 for value in values] if code == 1 else values
    return samples, signal_summary(samples)


def check_batch_eos(tokens, pad_id, code_frames, contains_eos=False):
    require(isinstance(tokens, list) and 1 < len(tokens) <= CAP
            and all(type(t) is int for t in tokens), "invalid_generated_sequence")
    require(2150 in tokens, "generation_did_not_end_with_eos")
    first = tokens.index(2150)
    require(first > 0 and first + 1 < CAP, "eos_at_token_cap_requires_review")
    require(type(pad_id) is int and all(t == pad_id for t in tokens[first + 1:]),
            "unverified_post_eos_padding")
    require(code_frames == first and not contains_eos, "decoder_eos_frame_mismatch")
    return {"natural_eos": True, "eos_id": 2150, "sequence_tokens": first + 1,
            "actual_max_new_tokens": CAP, "codec_frames": first,
            "expected_samples": first * FRAME_SAMPLES,
            "resolved_pad_token_id": pad_id, "post_eos_padding_tokens": len(tokens) - first - 1,
            "talker_sequence_sha256": identity(tokens), "evidence": "observed_talker_and_decoder"}


@contextlib.contextmanager
def time_limit(seconds):
    # This is a Python-level guard. Deployments should additionally supervise the
    # entire CLI process (as the canonical producer already does).
    def expired(*_):
        raise CandidateError("inference_timeout")
    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


class NativeBackend:
    def __init__(self, model_dir, profile, attention="sdpa", timeout=1200):
        try:
            import torch
            from qwen_tts import Qwen3TTSModel
        except ImportError:
            raise CandidateError("native_optional_dependencies_missing") from None
        require(torch.cuda.is_available(), "cuda_unavailable_no_cpu_fallback")
        require(torch.cuda.is_bf16_supported(), "cuda_bfloat16_unsupported")
        require(importlib.metadata.version("qwen-tts") == "0.1.1"
                and importlib.metadata.version("transformers") == "4.57.3",
                "native_generation_contract_version_changed")
        if attention == "flash_attention_2":
            require(torch.cuda.get_device_capability()[0] >= 8, "flash_attention_gpu_unsupported")
            try:
                importlib.metadata.version("flash-attn")
            except importlib.metadata.PackageNotFoundError:
                raise CandidateError("flash_attention_optional_dependency_missing") from None
        self.identity = verify_model_files(model_dir, profile)
        self.profile, self.torch, self.timeout = profile, torch, timeout
        self.sampling = resolved_sampling(model_dir, profile)
        os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                          HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1")
        start = time.perf_counter()
        with time_limit(timeout):
            self.model = Qwen3TTSModel.from_pretrained(str(Path(model_dir).resolve()),
                device_map="cuda:0", dtype=torch.bfloat16, attn_implementation=attention,
                low_cpu_mem_usage=True, local_files_only=True)
        self.model.model.eval()
        require(all(p.device.type == "cuda" and p.dtype == torch.bfloat16
                    for p in self.model.model.parameters() if p.is_floating_point()),
                "native_parameter_device_or_dtype_changed")
        require(file_hash(inspect.getsourcefile(type(self.model))) == INFERENCE_HASH
                and file_hash(inspect.getsourcefile(type(self.model.model))) == MODELING_HASH,
                "native_batch_source_contract_changed")
        require(int(self.model.model.config.talker_config.codec_eos_token_id) == 2150
                and int(self.model.model.speech_tokenizer.get_decode_upsample_rate()) == FRAME_SAMPLES,
                "native_codec_contract_changed")
        self.metadata = {"device": torch.cuda.get_device_name(0), "dtype": "bfloat16",
            "attention": attention, "model_load_seconds": time.perf_counter() - start,
            "model_load_count": 1, "model_resident_between_modes": True,
            "packages": {name: importlib.metadata.version(name)
                         for name in ("torch", "qwen-tts", "transformers", "numpy", "soundfile")},
            "cuda_runtime": torch.version.cuda, "runtime_source_contract_verified": True}

    def generate(self, rows):
        torch, model = self.torch, self.model
        talker, core = model.model.talker, model.model
        original_talker, original_core = talker.generate, core.generate
        original_special = talker._prepare_special_tokens
        observed = {"special": [], "sequences": [], "decoder": []}

        def special(config, *args, **kwargs):
            result = original_special(config, *args, **kwargs)
            pad, eos = getattr(config, "_pad_token_tensor", None), getattr(config, "_eos_token_tensor", None)
            observed["special"].append({"pad": int(pad.item()) if pad is not None and pad.numel() == 1 else None,
                "eos": eos.reshape(-1).tolist() if eos is not None else []})
            return result

        def generate_talker(*args, **kwargs):
            require(kwargs.get("max_new_tokens") == CAP, "generation_token_cap_changed")
            result = original_talker(*args, **kwargs)
            observed["sequences"].append(result.sequences.tolist())
            return result

        def generate_core(*args, **kwargs):
            result = original_core(*args, **kwargs)
            codes, _ = result
            observed["decoder"].append([{"frames": int(code.shape[0]),
                "contains_eos": bool((code[:, 0] == 2150).any().item())} for code in codes])
            return result

        talker._prepare_special_tokens = special
        talker.generate, core.generate = generate_talker, generate_core
        torch.manual_seed(SEED)
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()
        started = time.perf_counter()
        try:
            texts = [row["spoken_text"] for row in rows]
            kwargs = {"text": texts[0] if len(rows) == 1 else texts,
                      "language": "Korean", "speaker": "Sohee",
                      "instruct": self.profile["synthesis"]["instruct"],
                      **self.profile["synthesis"]["options"]}
            with time_limit(self.timeout), torch.inference_mode():
                waves, rate = model.generate_custom_voice(**kwargs)
            torch.cuda.synchronize()
            elapsed = time.perf_counter() - started
        finally:
            talker._prepare_special_tokens = original_special
            talker.generate, core.generate = original_talker, original_core
        require(rate == RATE and len(waves) == len(rows)
                and all(len(observed[k]) == 1 for k in observed), "native_observation_count_mismatch")
        special_values = observed["special"][0]
        sequences, decoded = observed["sequences"][0], observed["decoder"][0]
        require(special_values["eos"] == [2150] and len(sequences) == len(decoded) == len(rows),
                "native_observation_count_mismatch")
        outputs = []
        for wave, tokens, decoder in zip(waves, sequences, decoded):
            require(getattr(wave, "ndim", None) == 1, "native_pcm_not_mono")
            eos = check_batch_eos(tokens, special_values["pad"], decoder["frames"], decoder["contains_eos"])
            samples = wave.tolist()
            outputs.append({"wav": encode_float_wav(samples), "signal": signal_summary(samples, eos),
                            "eos": eos, "request_seconds": elapsed})
        return outputs, {"generation_seconds": elapsed,
                         "peak_cuda_allocated_bytes": torch.cuda.max_memory_allocated(),
                         "peak_cuda_reserved_bytes": torch.cuda.max_memory_reserved()}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise CandidateError("endpoint_redirect_refused")


def validate_origin(url, allow_origins=()):
    parsed = urllib.parse.urlsplit(url)
    require(parsed.scheme in ("http", "https") and parsed.hostname and not parsed.username
            and not parsed.password and not parsed.query and not parsed.fragment
            and parsed.path in ("", "/"), "endpoint_must_be_an_origin")
    try:
        port = parsed.port
    except ValueError:
        raise CandidateError("endpoint_port_invalid") from None
    require(port is None or 1 <= port <= 65535, "endpoint_port_invalid")
    origin = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
    local = parsed.hostname in ("127.0.0.1", "::1")
    require(local or (parsed.scheme == "https" and origin in allow_origins),
            "remote_endpoint_requires_exact_https_allowlist")
    return origin


def http_request(origin, path, payload=None, timeout=1200, authorization=None, max_bytes=MAX_AUDIO_BYTES):
    require(path in ("/v1/models", "/v1/audio/speech", "/.well-known/park-sojeong-model.json"),
            "endpoint_path_not_allowed")
    headers = {"Accept": "audio/wav, application/json", "Content-Type": "application/json"}
    if authorization:
        headers["Authorization"] = "Bearer " + authorization
    request = urllib.request.Request(origin + path, data=canonical(payload) if payload is not None else None,
                                     headers=headers, method="POST" if payload is not None else "GET")
    # Do not inherit a proxy or follow a redirect with manuscript/auth contents.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            require(response.status == 200, "http_backend_status_not_success")
            raw = response.read(max_bytes + 1)
            require(len(raw) <= max_bytes, "http_backend_body_too_large")
            return raw, {key.lower(): value for key, value in response.headers.items()}
    except CandidateError:
        raise
    except (urllib.error.URLError, OSError):
        # Never put error bodies/URLs/tokens/manuscript in a public report.
        raise CandidateError("http_backend_unavailable_or_error") from None


def validate_serving_identity(value, engine, profile):
    require(isinstance(value, dict) and value.get("schema") == IDENTITY_SCHEMA
            and value.get("engine") == engine and value.get("model_repository") == MODEL
            and value.get("model_revision") == REVISION
            and value.get("profile_sha256") == PROFILE_HASH
            and value.get("model_files") == profile["model"]["files"],
            "serving_model_revision_or_files_mismatch")
    require(isinstance(value.get("served_model_id"), str)
            and REVISION in value["served_model_id"], "served_model_id_missing_revision")
    require(isinstance(value.get("resolved_sampling"), dict), "server_sampling_identity_missing")
    require(value.get("packages", {}).get(engine, {}).get("source_commit") == ENGINE_COMMITS[engine],
            "serving_engine_source_revision_mismatch")
    sampling = value["resolved_sampling"]
    require(set(sampling) == {"do_sample", "top_k", "top_p", "temperature", "repetition_penalty",
                             "subtalker_dosample", "subtalker_top_k", "subtalker_top_p",
                             "subtalker_temperature", "max_new_tokens"},
            "server_sampling_fields_mismatch")
    require(all(sampling.get(k) == v for k, v in profile["synthesis"]["options"].items()),
            "server_sampling_profile_mismatch")
    require(type(sampling["subtalker_dosample"]) is bool
            and type(sampling["top_k"]) is int and 1 <= sampling["top_k"] <= 2048
            and type(sampling["subtalker_top_k"]) is int and 1 <= sampling["subtalker_top_k"] <= 2048
            and type(sampling["repetition_penalty"]) in (int, float)
            and math.isfinite(sampling["repetition_penalty"]) and sampling["repetition_penalty"] > 0
            and type(sampling["subtalker_temperature"]) in (int, float)
            and math.isfinite(sampling["subtalker_temperature"]) and sampling["subtalker_temperature"] >= 0
            and type(sampling["subtalker_top_p"]) in (int, float)
            and 0 < sampling["subtalker_top_p"] <= 1, "server_sampling_values_invalid")
    return value


def http_payload(engine, row, profile, serving_identity):
    sampling = serving_identity["resolved_sampling"]
    payload = {"model": serving_identity["served_model_id"], "task_type": "CustomVoice",
               "input": row["spoken_text"], "voice": "Sohee", "language": "Korean",
               "instructions": profile["synthesis"]["instruct"], "seed": SEED,
               "max_new_tokens": CAP, "temperature": 0.8, "response_format": "wav",
               "speed": 1.0, "stream": False}
    if engine == "vllm-omni":
        require(sampling.get("subtalker_top_p") == 1.0, "vllm_residual_top_p_unsupported")
        payload["extra_params"] = {"top_p": 0.9, "top_k": sampling["top_k"],
            "repetition_penalty": sampling["repetition_penalty"],
            "subtalker_sampling_params": {"do_sample": sampling["subtalker_dosample"],
                "temperature": sampling["subtalker_temperature"],
                "top_k": sampling["subtalker_top_k"], "top_p": sampling["subtalker_top_p"]}}
    else:
        require(engine == "sglang-omni", "unsupported_http_engine")
        payload.update(top_p=0.9, top_k=sampling["top_k"],
                       repetition_penalty=sampling["repetition_penalty"], sample_rate=RATE,
                       stage_params={"tts_engine": dict(sampling)})
        # Official request_builders._GENERATION_FIELDS consumes these per-stage
        # residual overrides before top-level values; record all resolved values.
    return payload


def response_eos(engine, headers, sample_count):
    if engine == "vllm-omni":
        require(headers.get("x-audio-truncated", "").lower() == "false",
                "vllm_missing_or_true_truncation_flag")
        require(headers.get("x-finish-reason", "stop").lower() == "stop",
                "vllm_conflicting_finish_reason")
        basis = "x-audio-truncated:false"
    else:
        require(headers.get("x-finish-reason", "").lower() == "stop",
                "sglang_missing_or_nonstop_finish_reason")
        require(headers.get("x-audio-truncated", "false").lower() == "false",
                "sglang_audio_truncated")
        basis = "x-finish-reason:stop"
    frames = sample_count // FRAME_SAMPLES
    require(sample_count % FRAME_SAMPLES == 0 and 0 < frames + 1 < CAP,
            "server_eos_sample_count_outside_cap")
    return {"natural_eos": True, "actual_max_new_tokens": CAP, "eos_id": 2150,
            "codec_frames_from_pcm": frames, "expected_samples": sample_count,
            "evidence": basis, "raw_codec_tokens_observed": False,
            "lexical_completeness_verified": False}


class HTTPBackend:
    def __init__(self, engine, endpoint, profile, serving_identity, *, timeout=1200,
                 allow_origins=(), authorization=None, local_verified=False):
        self.engine, self.profile, self.timeout = engine, profile, timeout
        self.origin = validate_origin(endpoint, allow_origins)
        self.authorization = authorization
        self.identity = validate_serving_identity(serving_identity, engine, profile)
        raw, _ = http_request(self.origin, "/v1/models", timeout=min(timeout, 30),
                              authorization=authorization, max_bytes=1024 * 1024)
        models = contract.parse(raw)
        require(any(row.get("id") == self.identity["served_model_id"]
                    for row in models.get("data", [])), "served_model_id_not_observed")
        self.sampling = self.identity["resolved_sampling"]
        self.metadata = {"endpoint_origin": self.origin,
                         "model_revision_verification": "owned_process_verified_local_files" if local_verified
                         else "explicitly_pinned_deployment_attestation",
                         "server_identity_sha256": identity(self.identity),
                         "server_packages": self.identity.get("packages", {}),
                         "raw_codec_tokens_observed": False,
                         "residual_predictor_overrides_sent": True}

    def _one(self, row):
        payload = http_payload(self.engine, row, self.profile, self.identity)
        start = time.perf_counter()
        raw, headers = http_request(self.origin, "/v1/audio/speech", payload,
                                   self.timeout, self.authorization)
        elapsed = time.perf_counter() - start
        require(headers.get("content-type", "").split(";", 1)[0].lower()
                in ("audio/wav", "audio/x-wav", "audio/wave"), "http_backend_not_wav")
        samples, stats = decode_wav(raw)
        eos = response_eos(self.engine, headers, len(samples))
        return {"wav": encode_float_wav(samples), "signal": stats, "eos": eos,
                "request_seconds": elapsed, "request_sha256": identity(payload)}

    def generate(self, rows):
        started = time.perf_counter()
        # Each request keeps its seed. The backend chooses its own dynamic batch;
        # client concurrency is not mislabelled as an observed GPU batch size.
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(rows)) as pool:
            results = list(pool.map(self._one, rows))
        return results, {"generation_seconds": time.perf_counter() - started,
                         "observed_server_batch_size": None}


def server_command(engine, executable, model_dir, served_id, port, config_path=None):
    require(engine in ("vllm-omni", "sglang-omni"), "unsupported_http_engine")
    require(type(port) is int and 1 <= port <= 65535, "endpoint_port_invalid")
    base = [str(executable), "serve"]
    if engine == "vllm-omni":
        require(config_path is not None, "vllm_deploy_config_required")
        return base + [str(model_dir), "--omni", "--deploy-config", str(config_path),
                       "--served-model-name", served_id, "--host", "127.0.0.1", "--port", str(port)]
    return base + ["--model-path", str(model_dir), "--model-name", served_id,
                   "--host", "127.0.0.1", "--port", str(port)]


def engine_packages(executable, engine):
    """Inspect the selected executable's environment, not the client environment."""
    python = Path(executable).absolute().parent / "python"
    require(python.is_file(), "engine_environment_python_missing")
    code = (
        "import importlib.metadata as m,json\n"
        "out={}\n"
        "for n in ('torch','transformers','qwen-tts','vllm','vllm-omni','sglang','sglang-omni'):\n"
        " try:\n"
        "  d=m.distribution(n); row={'version':d.version}; raw=d.read_text('direct_url.json')\n"
        "  if raw:\n"
        "   commit=json.loads(raw).get('vcs_info',{}).get('commit_id')\n"
        "   if commit: row['source_commit']=commit\n"
        "  out[n]=row\n"
        " except m.PackageNotFoundError: pass\n"
        "print(json.dumps(out))\n"
    )
    try:
        result = subprocess.run([str(python), "-c", code], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=30, check=True)
        packages = contract.parse(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise CandidateError("engine_environment_metadata_unavailable") from None
    require(engine in packages and "torch" in packages, "selected_engine_package_missing")
    require(packages[engine].get("source_commit") == ENGINE_COMMITS[engine],
            "selected_engine_source_revision_mismatch")
    return packages


@contextlib.contextmanager
def managed_server(engine, model_dir, profile, output, executable=None, startup_timeout=900):
    """Start only the chosen installed engine; no install, download or GPU rental."""
    verified = verify_model_files(model_dir, profile)
    executable = executable or shutil.which("vllm" if engine == "vllm-omni" else "sgl-omni")
    require(executable and Path(executable).is_file(), "selected_engine_executable_missing")
    packages = engine_packages(executable, engine)
    # Reserve an OS-selected loopback port. The revision+nonce model ID ensures
    # a raced/pre-existing listener cannot pass readiness under another model.
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    served_id = MODEL + "@" + REVISION + "-" + os.urandom(8).hex()
    serving_identity = {"schema": IDENTITY_SCHEMA, "engine": engine,
        "profile_sha256": PROFILE_HASH, **verified, "served_model_id": served_id,
        "resolved_sampling": resolved_sampling(model_dir, profile), "packages": packages}
    config = HERE / "park-sojeong-vllm-deploy.yaml" if engine == "vllm-omni" else None
    command = server_command(engine, executable, Path(model_dir).resolve(), served_id, port, config)
    env = os.environ.copy()
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
               HF_HUB_DISABLE_IMPLICIT_TOKEN="1")
    # Never pass source/media keys or inherited service credentials to a backend.
    for name in list(env):
        if re.search(r"(?:TOKEN|SECRET|PASSWORD|API_KEY|KEY_B64|CREDENTIAL)", name, re.I):
            env.pop(name, None)
    log_path = output / "engine-private.log"
    atomic(log_path, b"")
    start = time.perf_counter()
    with log_path.open("ab") as log:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                   env=env, start_new_session=True)
        try:
            endpoint = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + startup_timeout
            while time.monotonic() < deadline:
                require(process.poll() is None, "selected_engine_exited_before_ready")
                try:
                    raw, _ = http_request(endpoint, "/v1/models", timeout=2, max_bytes=1024 * 1024)
                    models = contract.parse(raw)
                    if any(row.get("id") == served_id for row in models.get("data", [])):
                        break
                except (CandidateError, ValueError):
                    pass
                time.sleep(0.25)
            else:
                raise CandidateError("selected_engine_startup_timeout")
            serving_identity["startup_seconds"] = time.perf_counter() - start
            serving_identity["launch_command_sha256"] = identity(command)
            if config is not None:
                serving_identity["deploy_config_sha256"] = file_hash(config)
            write_json(output / "server-identity.json", serving_identity)
            yield endpoint, serving_identity
        finally:
            # A server parent can exit before its GPU workers. Clean the owned
            # process group even after the direct child has already terminated.
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                process.poll()
                try:
                    os.killpg(process.pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.1)
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.wait(timeout=15)


def candidate_recipe(engine, size, corpus, profile, backend):
    return {"schema": "park-sojeong-candidate-recipe/v1", "engine": engine,
            "profile_sha256": PROFILE_HASH, "voice_profile_commit": profile["voice_profile_commit"],
            "model_repository": MODEL, "model_revision": REVISION,
            "speaker": "Sohee", "language": "Korean", "seed": SEED,
            "instruction": profile["synthesis"]["instruct"],
            "sampling": profile["synthesis"]["options"], "resolved_sampling": backend.sampling,
            "batch_size" if engine == "native-cuda" else "client_concurrency": size,
            "seed_policy": "reset_5192_before_each_call" if engine == "native-cuda" else "5192_per_http_request",
            "per_paragraph_rng_equivalence_claimed": False,
            "batch_waveform_equivalence_claimed": False, "runtime": backend.metadata,
            "corpus_sha256": corpus["corpus_sha256"],
            "runner_sha256": file_hash(Path(__file__)), "audio": profile["audio"],
            "quality_approval": False, "activation": False, "production_eligible": False}


def percentile95(values):
    return sorted(values)[max(0, math.ceil(len(values) * 0.95) - 1)] if values else None


def benchmark(backend, engine, corpus, profile, output, sizes=(1, 2, 4)):
    require(tuple(sizes) in ((1,), (1, 2), (1, 2, 4)), "benchmark_must_start_at_batch1")
    report = {"schema": SCHEMA, "status": "running", "engine": engine,
              "started_at": datetime.now(timezone.utc).isoformat(),
              "profile_sha256": PROFILE_HASH, "corpus_sha256": corpus["corpus_sha256"],
              "samples": len(corpus["samples"]), "mode_order": list(sizes), "modes": [],
              "quality_approval": False, "activation": False, "production_eligible": False,
              "human_listening_verified": False, "asr_performed": False,
              "speedup_claim_validated_for_production": False}
    write_json(output / "summary.json", report)
    try:
        for size in sizes:
            mode = {"mode": f"batch{size}" if engine == "native-cuda" else f"concurrency{size}",
                    "complete": False, "calls": [], "rows": []}
            report["modes"].append(mode)
            recipe = candidate_recipe(engine, size, corpus, profile, backend)
            mode["candidate_recipe_sha256"] = identity(recipe)
            directory = output / mode["mode"]
            directory.mkdir(mode=0o700)
            write_json(directory / "candidate-recipe.json", recipe)
            _, warmup = backend.generate(corpus["samples"][:size])
            mode["warmup_generation_seconds"] = warmup["generation_seconds"]
            started = time.perf_counter()
            for start in range(0, len(corpus["samples"]), size):
                batch = corpus["samples"][start:start + size]
                results, call = backend.generate(batch)
                require(len(results) == len(batch), "backend_result_count_mismatch")
                mode["calls"].append({"sample_ids": [row["sample_id"] for row in batch], **call})
                for offset, (row, result) in enumerate(zip(batch, results)):
                    require(result.get("eos", {}).get("natural_eos") is True,
                            "backend_eos_evidence_missing")
                    _, observed_signal = decode_wav(result["wav"])
                    require(observed_signal["samples"] == result["signal"]["samples"],
                            "backend_wav_signal_mismatch")
                    filename = f"{start + offset:03d}.wav"
                    atomic(directory / filename, result["wav"])
                    mode["rows"].append({"sample_id": row["sample_id"], "category": row.get("category"),
                        "source_sha256": row["source_sha256"], "spoken_sha256": row["spoken_sha256"],
                        "wav_file": mode["mode"] + "/" + filename,
                        "wav_sha256": digest(result["wav"]), "wav_bytes": len(result["wav"]),
                        "signal": observed_signal, "eos": result["eos"],
                        "request_seconds": result["request_seconds"], "seed": SEED})
                # Each completed group is durable and source-bound. Failure does
                # not reroll a seed or silently restart a partially completed trial.
                write_json(output / "summary.json", report)
            elapsed = time.perf_counter() - started
            audio = sum(row["signal"]["seconds"] for row in mode["rows"])
            generation = sum(call["generation_seconds"] for call in mode["calls"])
            mode.update(complete=len(mode["rows"]) == len(corpus["samples"]),
                        generation_seconds=generation, measured_mode_wall_seconds=elapsed,
                        audio_seconds=audio, generation_rtf=generation / audio,
                        end_to_end_rtf=elapsed / audio,
                        audio_seconds_per_generation_second=audio / generation,
                        p95_request_seconds=percentile95([r["request_seconds"] for r in mode["rows"]]))
            write_json(output / "summary.json", report)
        report["status"] = "completed_candidate_benchmark_requires_quality_review"
        baseline = report["modes"][0]["generation_rtf"]
        for mode in report["modes"]:
            mode["observed_rtf_ratio_to_first_mode"] = baseline / mode["generation_rtf"]
        report["comparison_caveat"] = (
            "Candidate measurements only; fixed mode order, different RNG consumption and waveform lengths. "
            "CPU/GPU/engine/batch tone and legal-term completeness require separate listening and transcript review.")
    except BaseException as error:
        report["status"] = "blocked_incomplete_no_speed_or_quality_claim"
        report["error_code"] = str(error) if isinstance(error, CandidateError) else type(error).__name__
        write_json(output / "summary.json", report)
        raise
    write_json(output / "summary.json", report)
    return report


def output_directory(value):
    path = Path(value).absolute()
    require(not path.exists() and not path.is_symlink(), "fresh_output_directory_required")
    require(not path.resolve().is_relative_to(ROOT.resolve()), "candidate_output_must_be_outside_repository")
    path.mkdir(parents=True, mode=0o700)
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare-corpus", help="Extract 20–30 samples from verified full canonical plans")
    prepare.add_argument("--plan", type=Path, action="append", required=True)
    prepare.add_argument("--count", type=int, default=24)
    prepare.add_argument("--output", type=Path, required=True)
    run = commands.add_parser("benchmark", help="Actually synthesize candidates using exactly one selected engine")
    run.add_argument("--engine", choices=ENGINES, required=True)
    run.add_argument("--model-dir", type=Path)
    run.add_argument("--corpus", type=Path)
    run.add_argument("--output", type=Path, required=True)
    run.add_argument("--sizes", choices=("1", "1,2", "1,2,4"), default="1,2,4")
    run.add_argument("--attention", choices=("sdpa", "flash_attention_2"), default="sdpa")
    run.add_argument("--engine-executable", type=Path)
    run.add_argument("--timeout", type=float, default=1200)
    run.add_argument("--startup-timeout", type=float, default=900)
    run.add_argument("--endpoint", help="Existing server; requires pinned identity URL response")
    run.add_argument("--allow-origin", action="append", default=[])
    run.add_argument("--identity-sha256", help="Out-of-band trusted SHA256 of raw serving identity JSON")
    run.add_argument("--api-key-env", help="Explicit environment variable holding the endpoint token")
    args = parser.parse_args()
    output = None
    try:
        contract.require_keyless()
        if args.command == "prepare-corpus":
            require(not args.output.exists() and not args.output.is_symlink(), "fresh_corpus_output_required")
            require(not args.output.resolve().is_relative_to(ROOT.resolve()), "corpus_must_be_outside_repository")
            result = corpus_from_plans(args.plan, args.count)
            write_json(args.output, result)
            print(json.dumps({"status": "prepared", "samples": len(result["samples"]),
                              "corpus_sha256": result["corpus_sha256"]}))
            return 0
        require(math.isfinite(args.timeout) and 0 < args.timeout <= 7200
                and math.isfinite(args.startup_timeout) and 0 < args.startup_timeout <= 3600,
                "timeout_out_of_range")
        corpus, profile = load_corpus(args.corpus)
        if args.model_dir is not None:
            require(not args.output.resolve().is_relative_to(args.model_dir.resolve()),
                    "candidate_output_must_be_outside_model_directory")
        output = output_directory(args.output)
        sizes = tuple(int(value) for value in args.sizes.split(","))
        if args.engine == "native-cuda":
            require(args.model_dir is not None and args.endpoint is None, "native_requires_local_model")
            backend = NativeBackend(args.model_dir, profile, args.attention, args.timeout)
            result = benchmark(backend, args.engine, corpus, profile, output, sizes)
        elif args.endpoint:
            require(args.model_dir is None and args.engine_executable is None,
                    "existing_and_managed_server_options_conflict")
            origin = validate_origin(args.endpoint, args.allow_origin)
            require(args.identity_sha256 is not None and re.fullmatch(r"[0-9a-f]{64}", args.identity_sha256),
                    "existing_server_requires_pinned_identity")
            authorization = None
            if args.api_key_env:
                require(re.fullmatch(r"[A-Z][A-Z0-9_]{1,100}", args.api_key_env), "invalid_api_key_env_name")
                authorization = os.environ.get(args.api_key_env)
                require(bool(authorization), "endpoint_api_key_missing")
            raw, _ = http_request(origin, "/.well-known/park-sojeong-model.json", timeout=30,
                                  authorization=authorization, max_bytes=1024 * 1024)
            require(digest(raw) == args.identity_sha256, "server_identity_document_changed")
            serving = validate_serving_identity(contract.parse(raw), args.engine, profile)
            backend = HTTPBackend(args.engine, origin, profile, serving, timeout=args.timeout,
                                  allow_origins=args.allow_origin, authorization=authorization)
            result = benchmark(backend, args.engine, corpus, profile, output, sizes)
        else:
            require(args.model_dir is not None, "http_engine_requires_verified_local_model_or_endpoint")
            with managed_server(args.engine, args.model_dir, profile, output, args.engine_executable,
                                args.startup_timeout) as (endpoint, serving):
                backend = HTTPBackend(args.engine, endpoint, profile, serving,
                                      timeout=args.timeout, local_verified=True)
                result = benchmark(backend, args.engine, corpus, profile, output, sizes)
        print(json.dumps({"status": result["status"], "engine": args.engine,
                          "samples": result["samples"], "quality_approval": False, "activation": False}))
        return 0
    except (CandidateError, ValueError, OSError, ImportError) as error:
        code = str(error) if isinstance(error, CandidateError) else type(error).__name__
        if output is not None and not (output / "summary.json").exists():
            write_json(output / "summary.json", {"schema": SCHEMA, "status": "blocked_before_benchmark_requests",
                "error_code": code, "quality_approval": False, "activation": False,
                "production_eligible": False})
        print(json.dumps({"status": "blocked", "error_code": code,
                          "quality_approval": False, "activation": False}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
