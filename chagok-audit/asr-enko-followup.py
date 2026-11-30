"""Independent English/Korean SenseVoiceSmall diagnostics for exact selected MP3s.

Official runtime/model documentation:
https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html
https://huggingface.co/FunAudioLLM/SenseVoiceSmall
The documented sherpa conversion, immutable revision, FP32 LFS SHA and token
bytes are pinned below. No source text is ever passed to the recognizer.
"""
from __future__ import annotations
import argparse
import collections
import contextlib
import importlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

base = importlib.import_module("asr-ja-followup")
c, storage, renderer = base.c, base.storage, base.renderer
collector = importlib.import_module("asr-collect")
repair = importlib.import_module("repair-common")
ROOT = Path(__file__).resolve().parent
REPOSITORY = base.REPOSITORY
DELTA_TAG = "chagok-bora-365-48k-v2-staging-20261130"
REQUEST_SCHEMA = "chagok-enko-followup-request/v1"
PREPARED_SCHEMA = "chagok-enko-followup-prepared/v1"
RESULT_SCHEMA = "chagok-enko-followup-result/v1"
SUMMARY_SCHEMA = "chagok-enko-followup-summary/v1"
RUNTIME, WHEELS, NO_ACTION = dict(base.RUNTIME), dict(base.WHEELS), dict(base.NO_ACTION)
MODEL = dict(repo="csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
             revision="2365baeacb507f821a0c8120fcee3d484dba7a07", precision="fp32", files={
                 "model.onnx": dict(bytes=937617178, sha256="977016bd9c79f9eb343430b5cc305e07ab64d5212dff41b0dcfa1694bee9a8cb"),
                 "tokens.txt": dict(bytes=315894, sha256="f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc")})
# Confirmed against the exact SHA-pinned 2.0.3 wheel's from_sense_voice API.
OPTIONS = dict(num_threads=4, sample_rate=16000, feature_dim=80, decoding_method="greedy_search",
               debug=False, provider="cpu", use_itn=False, rule_fsts="", rule_fars="",
               hr_dict_dir="", hr_rule_fsts="", hr_lexicon="")
SETTINGS = dict(recognizer_options=OPTIONS, language_from_source=True, languages=["en", "ko"],
                expected_text_prompt=False, hotwords=False, language_model=False, vad=False, clip_repetition=False,
                pcm_sample_rate=16000, pcm_format="s16le", max_audio_seconds=30,
                normalization="NFKC_lower_alphanumeric_comparison_only")


def validate_cases(cases, jobs, delta, original):
    c.require(isinstance(cases, list) and 0 < len(cases) <= len(jobs), "enko_cases_invalid")
    seen = set()
    fields = {"id", "lang", "phase", "mp3_sha256", "receipt_sha256", "recipe_sha256"}
    for case in cases:
        ident = case.get("id")
        c.require(set(case) == fields and ident in jobs and ident not in seen
                  and case.get("lang") in ("en", "ko") and jobs[ident]["lang"] == case["lang"]
                  and case.get("phase") == ("delta" if ident in delta else "reuse")
                  and all(c.HASH.fullmatch(case.get(key, "")) for key in ("mp3_sha256", "receipt_sha256", "recipe_sha256"))
                  and case["recipe_sha256"] == c.recipe_digest(renderer.recipe_for(jobs[ident]["language"], jobs[ident])),
                  "enko_selected_source_or_recipe_invalid")
        if case["phase"] == "reuse":
            c.require(ident in original and all(jobs[ident][key] == original[ident][key] for key in ("id", "language", "text")),
                      "enko_reused_source_changed")
        seen.add(ident)


def partitions(cases, original, delta, plan, size=75):
    c.require(type(size) is int and 50 <= size <= 100, "enko_batch_size_invalid")
    positions = {"reuse": {ident: i % c.BASE_SHARDS for i, ident in enumerate(sorted(original))},
                 "delta": {ident: i % plan["shards"] for i, ident in enumerate(sorted(delta))}}
    groups = []
    for language in ("en", "ko"):
        ordered = sorted((case for case in cases if case["lang"] == language),
                         key=lambda case: (case["phase"], positions[case["phase"]][case["id"]], case["id"]))
        groups.extend(ordered[start:start + size] for start in range(0, len(ordered), size))
    return groups


def make_request(data_dir, cache_path, source_paths, output, request_id, batch_size=75, max_parallel=20):
    plan_sha, plan, jobs, delta, _ = c.verify_plan(data_dir)
    original = base.source_jobs()
    cache_raw, _ = c.read_json(cache_path)
    cases, sources, seen_phases = [], [], set()
    api = collector.CachedEvidence(cache_path)
    c.require(0 < len(source_paths) <= 2, "enko_source_selections_invalid")
    for selection_path, collection_path in source_paths:
        selection_raw, selection = c.read_json(selection_path)
        _, _, _, _, selected = repair.request(selection_path, data_dir)
        collection_raw, collection_request = c.read_json(collection_path)
        phases = collection_request.get("phases")
        c.require(phases in (["reuse"], ["delta"]) and phases[0] not in seen_phases, "enko_source_phase_invalid")
        phase = phases[0]; seen_phases.add(phase)
        with tempfile.TemporaryDirectory(prefix="enko-validated-source-") as name:
            with contextlib.redirect_stdout(io.StringIO()):
                report = collector.collect(data_dir, collection_path, name, REPOSITORY, cached=cache_path)
            report_raw, _ = c.read_json(Path(name) / "summary.json")
        c.require(c.sha(report_raw) == selection.get("source_collection_sha256"), "enko_source_collection_changed")
        rows = {row["id"]: row for row in report["results"]}
        c.require(set(selected) <= set(rows), "enko_selection_missing_sealed_evidence")
        pins, evidence = {}, []
        for artifact in report["artifacts"]:
            raw = api.request("GET", f"/repos/{REPOSITORY}/actions/artifacts/{artifact['artifact_id']}/zip", binary=True)
            c.require(c.sha(raw) == artifact["artifact_sha256"], "enko_source_archive_changed")
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                prepared_raw = archive.read("prepared.json")
            prepared = base.io.index.parse_json(prepared_raw)
            selected_count = 0
            for pin in prepared["clips"]:
                ident = pin["id"]
                if ident not in selected:
                    continue
                c.require(artifact["phase"] == phase and jobs[ident]["lang"] in ("en", "ko")
                          and pin["mp3_sha256"] == rows[ident]["mp3_sha256"] == selected[ident]["original_mp3_sha256"]
                          and c.HASH.fullmatch(pin.get("receipt_sha256", "")), "enko_baseline_audio_pin_mismatch")
                item = dict(id=ident, lang=jobs[ident]["lang"], phase=phase, mp3_sha256=pin["mp3_sha256"],
                            receipt_sha256=pin["receipt_sha256"], recipe_sha256=selected[ident]["baseline_recipe_sha256"])
                c.require(ident not in pins or pins[ident] == item, "enko_conflicting_original_pins")
                pins[ident] = item; selected_count += 1
            if selected_count:
                evidence.append(dict(run_id=artifact["run_id"], source_commit=artifact["source_commit"],
                    artifact_id=artifact["artifact_id"], artifact_sha256=artifact["artifact_sha256"],
                    prepared_sha256=c.sha(prepared_raw), selected=selected_count))
        c.require(set(pins) == set(selected) and c.read_json(selection_path)[0] == selection_raw
                  and c.read_json(collection_path)[0] == collection_raw, "enko_source_selection_changed_or_missing")
        cases.extend(pins.values())
        sources.append(dict(phase=phase, selection_request_sha256=c.sha(selection_raw),
                            collection_request_sha256=c.sha(collection_raw), collection_sha256=c.sha(report_raw),
                            artifacts=evidence))
    c.require(c.read_json(cache_path)[0] == cache_raw, "enko_cached_metadata_changed")
    cases.sort(key=lambda case: case["id"])
    validate_cases(cases, jobs, delta, original)
    value = dict(schema=REQUEST_SCHEMA, version=c.VERSION, request_id=request_id, repository=REPOSITORY,
        plan_sha256=plan_sha, corpus_sha256=plan["corpus_sha256"], sentences_sha256=plan["sentences_sha256"],
        reviewed_input_sha256=plan["reviewed_input_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
        script_sha256=c.sha(Path(__file__).read_bytes()), pure_helper_sha256=c.sha((ROOT / "asr-ja-followup.py").read_bytes()),
        checkpoint_inventory_sha256=base.checkpoint_pins()[0], delta_staging_tag=DELTA_TAG,
        model=MODEL, runtime=RUNTIME, runtime_wheel_sha256=WHEELS, settings=SETTINGS,
        cases_per_shard=batch_size, max_parallel=max_parallel, cases=cases,
        source_evidence=dict(cached_metadata_sha256=c.sha(cache_raw), sources=sources), **NO_ACTION)
    digest = c.write_json(output, value)
    _, _, _, _, _, _, groups = validated_request(output, data_dir)
    return dict(request_sha256=digest, cases=len(cases), languages=dict(collections.Counter(case["lang"] for case in cases)),
                shards=len(groups), **NO_ACTION)


def validated_request(path, data_dir):
    raw, value = c.read_json(path); base.io.index.parse_json(raw)
    plan_sha, plan, jobs, delta, _ = c.verify_plan(data_dir)
    c.require(value.get("schema") == REQUEST_SCHEMA and value.get("version") == c.VERSION
              and value.get("repository") == REPOSITORY and value.get("plan_sha256") == plan_sha
              and value.get("corpus_sha256") == plan["corpus_sha256"] and value.get("sentences_sha256") == plan["sentences_sha256"]
              and value.get("reviewed_input_sha256") == plan["reviewed_input_sha256"]
              and value.get("renderer_sha256") == c.BASE_RENDERER_SHA and value.get("script_sha256") == c.sha(Path(__file__).read_bytes())
              and value.get("pure_helper_sha256") == c.sha((ROOT / "asr-ja-followup.py").read_bytes())
              and value.get("checkpoint_inventory_sha256") == base.checkpoint_pins()[0]
              and value.get("delta_staging_tag") == DELTA_TAG, "enko_source_or_code_changed")
    c.require(value.get("model") == MODEL and value.get("runtime") == RUNTIME and value.get("runtime_wheel_sha256") == WHEELS
              and value.get("settings") == SETTINGS and all(value.get(key) is val for key, val in NO_ACTION.items())
              and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", value.get("request_id", ""))
              and type(value.get("max_parallel")) is int and 1 <= value["max_parallel"] <= 40,
              "enko_evidence_contract_changed")
    original = base.source_jobs()
    validate_cases(value.get("cases"), jobs, delta, original)
    groups = partitions(value["cases"], original, delta, plan, value.get("cases_per_shard"))
    return c.sha(raw), value, plan, jobs, delta, original, groups


def pair(directory, case, job, decode=False):
    found = storage.ready_pair(directory, job)
    c.require(found is not None and renderer.verify_clip(directory, job, decode=decode) is not None,
              "enko_original_receipt_or_signal_invalid")
    receipt, audio = found; value = json.loads(receipt)
    c.require(c.sha(receipt) == case["receipt_sha256"] and c.sha(audio) == case["mp3_sha256"]
              and value.get("recipe_sha256") == case["recipe_sha256"]
              and c.HASH.fullmatch(value.get("model_asset_manifest_sha256", "")), "enko_selected_pair_changed")
    return receipt, audio, dict(mp3_bytes=len(audio), tts_model_asset_manifest_sha256=value["model_asset_manifest_sha256"])


def restore_selected(api, cases, plan, delta, original, clips):
    found, archives = {}, []
    for phase in ("reuse", "delta"):
        selected = {case["id"]: case for case in cases if case["phase"] == phase}
        if not selected:
            continue
        source_jobs = original if phase == "reuse" else delta
        source = c.BASE_CORPUS_SHA if phase == "reuse" else plan["delta_corpus_sha256"]
        shards = c.BASE_SHARDS if phase == "reuse" else plan["shards"]
        positions = {ident: i % shards for i, ident in enumerate(sorted(source_jobs))}
        wanted_shards = {positions[ident] for ident in selected}
        if phase == "reuse":
            release_id, assets = c.BASE_RELEASE_ID, base.checkpoint_pins()[1]["assets"]
        else:
            release = api.release(DELTA_TAG)
            c.require(release.get("draft") is True, "enko_delta_checkpoint_not_draft")
            release_id, assets = release["id"], api.assets(release["id"])
        for asset in sorted(assets, key=lambda item: item["name"]):
            match = storage.ASSET_RE.fullmatch(asset["name"])
            if not match or match[1] != source[:16] or int(match[3]) != shards or int(match[2]) not in wanted_shards:
                continue
            raw = api.download(asset)
            manifest, files = storage.unpack_archive(asset["name"], raw, source, source_jobs, shards)
            for entry in manifest["entries"]:
                ident = entry["id"]
                if ident not in selected:
                    continue
                audio, receipt = files[ident + ".mp3"], files[ident + ".receipt.json"]
                pins = c.sha(audio), c.sha(receipt)
                c.require(pins == (selected[ident]["mp3_sha256"], selected[ident]["receipt_sha256"])
                          and (ident not in found or found[ident] == pins), "enko_checkpoint_selected_hash_changed")
                c.atomic(Path(clips) / (ident + ".mp3"), audio)
                c.atomic(Path(clips) / (ident + ".receipt.json"), receipt)
                found[ident] = pins
            archives.append(dict(phase=phase, source_corpus_sha256=source, release_id=release_id,
                                 asset_id=asset["id"], name=asset["name"], sha256=c.sha(raw), bytes=len(raw)))
    c.require(set(found) == {case["id"] for case in cases}, "enko_selected_checkpoint_inputs_missing")
    return archives


def prepare(request_path, data_dir, shard, clips_dir, evidence_dir):
    request_sha, request, plan, jobs, delta, original, groups = validated_request(request_path, data_dir)
    c.require(type(shard) is int and 0 <= shard < len(groups), "enko_shard_invalid")
    clips, output = Path(clips_dir), Path(evidence_dir)
    c.require(not clips.exists() and not output.exists() and clips.resolve() != output.resolve(), "enko_prepare_outputs_must_be_new")
    clips.mkdir(parents=True); output.mkdir(parents=True)
    cases = groups[shard]
    archives = restore_selected(storage.GitHub(REPOSITORY), cases, plan, delta, original, clips)
    inputs = [dict(case, **pair(clips, case, jobs[case["id"]], decode=True)[2]) for case in cases]
    inputs_sha = c.write_json(output / "inputs.json", inputs)
    prepared = dict(schema=PREPARED_SCHEMA, version=c.VERSION, complete=True, request_sha256=request_sha,
        request_id=request["request_id"], script_sha256=request["script_sha256"], pure_helper_sha256=request["pure_helper_sha256"],
        corpus_sha256=plan["corpus_sha256"], sentences_sha256=plan["sentences_sha256"],
        workflow_source_commit=os.environ.get("GITHUB_SHA"), workflow_run_id=os.environ.get("GITHUB_RUN_ID"),
        shard=shard, shards=len(groups), language=cases[0]["lang"], expected=len(inputs), inputs_sha256=inputs_sha,
        checkpoint_archives=archives, model=MODEL, runtime=RUNTIME, runtime_wheel_sha256=WHEELS, settings=SETTINGS, **NO_ACTION)
    c.atomic(output / "request.json", Path(request_path).read_bytes())
    c.write_json(output / "prepared.json", prepared)
    return {key: val for key, val in prepared.items() if key not in ("model", "checkpoint_archives")}


def verify_models(directory):
    root = Path(directory)
    c.require(root.is_dir() and not root.is_symlink(), "enko_model_directory_invalid")
    for name, pin in MODEL["files"].items():
        path = root / name
        c.require(path.is_file() and not path.is_symlink() and path.stat().st_size == pin["bytes"]
                  and base.file_sha(path) == pin["sha256"], "enko_model_file_pin_mismatch:" + name)


def download_models(directory):
    base.no_credentials()
    root = Path(directory)
    c.require(not root.is_symlink(), "enko_model_output_symlink")
    root.mkdir(parents=True, exist_ok=True)
    for name, pin in MODEL["files"].items():
        path = root / name
        if path.is_file() and not path.is_symlink() and path.stat().st_size == pin["bytes"] and base.file_sha(path) == pin["sha256"]:
            continue
        for attempt in range(4):
            try:
                with tempfile.NamedTemporaryFile(dir=root, prefix=".download-", delete=False) as target:
                    partial = Path(target.name)
                    url = f"https://huggingface.co/{MODEL['repo']}/resolve/{MODEL['revision']}/{name}"
                    with urllib.request.urlopen(url, timeout=120) as response:
                        size = 0
                        while chunk := response.read(1024 * 1024):
                            size += len(chunk); c.require(size <= pin["bytes"], "enko_model_download_too_large")
                            target.write(chunk)
                c.require(size == pin["bytes"] and base.file_sha(partial) == pin["sha256"], "enko_model_download_hash_mismatch")
                os.replace(partial, path); break
            except (OSError, urllib.error.URLError):
                if attempt == 3:
                    raise
            finally:
                if "partial" in locals():
                    partial.unlink(missing_ok=True)
    verify_models(root)
    return dict(model=MODEL, complete=True)


class SenseVoiceCPU:
    def __init__(self, directory, language):
        base.no_credentials(); verify_models(directory)
        c.require(language in ("en", "ko"), "enko_recognizer_language_invalid")
        for package, version in RUNTIME.items():
            c.require(importlib.metadata.version(package) == version, "enko_runtime_version_mismatch:" + package)
        import numpy as np
        import sherpa_onnx
        self.numpy = np
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(Path(directory) / "model.onnx"), tokens=str(Path(directory) / "tokens.txt"),
            language=language, **OPTIONS)

    def transcribe(self, pcm):
        samples = self.numpy.frombuffer(pcm, dtype="<i2").astype(self.numpy.float32) / 32768.0
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, samples)
        self.recognizer.decode_stream(stream)
        return stream.result.text


def prepared_inputs(request_path, data_dir, evidence_dir):
    request_sha, request, _, jobs, _, _, groups = validated_request(request_path, data_dir)
    prepared_raw, prepared = c.read_json(Path(evidence_dir) / "prepared.json")
    inputs_raw, inputs = c.read_json(Path(evidence_dir) / "inputs.json")
    shard = prepared.get("shard")
    c.require(type(shard) is int and 0 <= shard < len(groups), "enko_prepared_shard_invalid")
    wanted = groups[shard]
    c.require(prepared.get("schema") == PREPARED_SCHEMA and prepared.get("complete") is True
              and prepared.get("request_sha256") == request_sha and prepared.get("script_sha256") == request["script_sha256"]
              and prepared.get("pure_helper_sha256") == request["pure_helper_sha256"]
              and prepared.get("inputs_sha256") == c.sha(inputs_raw) and prepared.get("expected") == len(wanted)
              and prepared.get("shards") == len(groups) and prepared.get("language") == wanted[0]["lang"]
              and prepared.get("corpus_sha256") == request["corpus_sha256"]
              and prepared.get("sentences_sha256") == request["sentences_sha256"] and len(inputs) == len(wanted)
              and prepared.get("model") == MODEL and prepared.get("runtime") == RUNTIME
              and prepared.get("runtime_wheel_sha256") == WHEELS and prepared.get("settings") == SETTINGS
              and all(prepared.get(key) is val for key, val in NO_ACTION.items()), "enko_prepared_identity_changed")
    for actual, case in zip(inputs, wanted):
        c.require(set(actual) == set(case) | {"mp3_bytes", "tts_model_asset_manifest_sha256"}
                  and all(actual.get(key) == val for key, val in case.items())
                  and type(actual["mp3_bytes"]) is int and actual["mp3_bytes"] > 0
                  and c.HASH.fullmatch(actual["tts_model_asset_manifest_sha256"]), "enko_prepared_input_changed")
    return prepared_raw, prepared, inputs, jobs


def result_identity(case, job, prepared_sha, prepared):
    return dict(schema=RESULT_SCHEMA, id=job["id"], source=job["text"], source_sha256=job["id"], language=job["lang"],
        phase=case["phase"], mp3_sha256=case["mp3_sha256"], receipt_sha256=case["receipt_sha256"],
        recipe_sha256=case["recipe_sha256"], request_sha256=prepared["request_sha256"], prepared_sha256=prepared_sha,
        script_sha256=prepared["script_sha256"], pure_helper_sha256=prepared["pure_helper_sha256"],
        model=MODEL, runtime=RUNTIME, settings=SETTINGS, prompt_used=False, **NO_ACTION)


def valid_result(row, expected):
    c.require(all(row.get(key) == val for key, val in expected.items()) and row.get("prompt_used") is False
              and all(row.get(key) is val for key, val in NO_ACTION.items()), "enko_result_identity_changed")
    count = row.get("decoded_samples")
    c.require(type(count) is int and count > 0 and c.HASH.fullmatch(row.get("decoded_pcm_sha256", "")), "enko_decode_proof_missing")
    if row.get("status") == "deferred_over_30_seconds":
        c.require(count > 480000 and row.get("model_executed") is False and row.get("text") is None
                  and row.get("exact_normalized") is None, "enko_false_deferral")
    else:
        c.require(row.get("status") == "transcribed" and count <= 480000 and row.get("model_executed") is True
                  and isinstance(row.get("text"), str) and len(row["text"]) <= 10000
                  and type(row.get("exact_normalized")) is bool
                  and row["exact_normalized"] == (base.normalized(row["text"]) == base.normalized(expected["source"])),
                  "enko_transcript_or_exact_claim_invalid")
    return row


def run(request_path, data_dir, clips_dir, evidence_dir, model_dir, *, deadline=5400, engine_factory=SenseVoiceCPU):
    base.no_credentials()
    prepared_raw, prepared, inputs, jobs = prepared_inputs(request_path, data_dir, evidence_dir)
    c.require(deadline > 0, "enko_deadline_invalid")
    results_dir = Path(evidence_dir) / "results"; results_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=True).stdout.splitlines()[0]
    prepared_sha = c.sha(prepared_raw)
    stopped = [False]
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    for sig in handlers:
        signal.signal(sig, lambda *_: stopped.__setitem__(0, True))
    rows, engine, attempted, started = [], None, False, time.monotonic()
    def summary():
        statuses = dict(collections.Counter(row["status"] for row in rows)); recognized = statuses.get("transcribed", 0)
        present = {row["id"] for row in rows}
        result = dict(schema=SUMMARY_SCHEMA, version=c.VERSION, request_sha256=prepared["request_sha256"],
            prepared_sha256=prepared_sha, corpus_sha256=prepared["corpus_sha256"], sentences_sha256=prepared["sentences_sha256"],
            workflow_source_commit=prepared.get("workflow_source_commit"), workflow_run_id=prepared.get("workflow_run_id"),
            shard=prepared["shard"], shards=prepared["shards"], language=prepared["language"], expected=len(inputs),
            recorded=len(rows), recognized=recognized, statuses=statuses, processing_complete=len(rows) == len(inputs),
            complete=recognized == len(inputs), pending_ids=[case["id"] for case in inputs if case["id"] not in present],
            model=MODEL, runtime=RUNTIME, settings=SETTINGS, ffmpeg_version=ffmpeg, results=rows, **NO_ACTION)
        c.write_json(results_dir / "summary.json", result); return result
    try:
        summary()
        for case in inputs:
            if stopped[0] or time.monotonic() - started >= deadline:
                break
            job = jobs[case["id"]]; expected = result_identity(case, job, prepared_sha, prepared)
            path = results_dir / (case["id"] + ".sensevoice.json"); invoked = False
            try:
                _, audio, info = pair(clips_dir, case, job)
                c.require(info == {key: case[key] for key in info}, "enko_prepared_pair_changed")
                pcm = base.decode_audio(audio); count, pcm_sha = len(pcm) // 2, c.sha(pcm)
                if path.exists():
                    _, previous = c.read_json(path)
                    try:
                        valid_result(previous, expected)
                        c.require(previous["decoded_samples"] == count and previous["decoded_pcm_sha256"] == pcm_sha,
                                  "enko_resume_decoded_audio_changed")
                    except (ValueError, TypeError, KeyError):
                        previous = None
                    if previous is not None:
                        rows.append(previous); summary(); continue
                row = dict(expected, decoded_samples=count, decoded_pcm_sha256=pcm_sha,
                           decoded_seconds=count / 16000, ffmpeg_version=ffmpeg)
                if count > 480000:
                    row.update(status="deferred_over_30_seconds", model_executed=False, text=None, exact_normalized=None,
                               reason="Official direct inference is documented for inputs up to 30 seconds; no truncation or segmentation used.")
                else:
                    if engine is None:
                        attempted = True; engine = engine_factory(model_dir, prepared["language"])
                    invoked = True
                    text = engine.transcribe(pcm)
                    c.require(isinstance(text, str) and len(text) <= 10000, "enko_transcript_invalid")
                    row.update(status="transcribed", model_executed=True, text=text,
                               exact_normalized=base.normalized(text) == base.normalized(job["text"]))
                pair(clips_dir, case, job)
                valid_result(row, expected)
            except Exception as error:
                row = dict(expected, status="error", model_executed=None if invoked else False, model_invoked=invoked,
                           text=None, exact_normalized=None, error=base.error_record(error))
            c.write_json(path, row); rows.append(row); summary()
            if attempted and engine is None:
                break
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)
    return summary()


def main():
    parser = argparse.ArgumentParser(description=__doc__); commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("request")
    for name in ("data-dir", "cached-evidence", "output", "request-id"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--selection-request", action="append", required=True)
    p.add_argument("--collection-request", action="append", required=True)
    p.add_argument("--cases-per-shard", type=int, default=75); p.add_argument("--max-parallel", type=int, default=20)
    for name in ("plan", "prepare", "transcribe"):
        p = commands.add_parser(name)
        p.add_argument("--request", required=True); p.add_argument("--data-dir", required=True)
        if name != "plan":
            p.add_argument("--clips-dir", required=True); p.add_argument("--evidence-dir", required=True)
        if name == "prepare":
            p.add_argument("--shard", type=int, required=True)
        if name == "transcribe":
            p.add_argument("--model-dir", required=True); p.add_argument("--soft-deadline-seconds", type=int, default=5400)
    p = commands.add_parser("download-models"); p.add_argument("--model-dir", required=True)
    commands.add_parser("requirements")
    args = parser.parse_args()
    if args.command == "requirements":
        for package, version in RUNTIME.items():
            print(f"{package}=={version} --hash=sha256:{WHEELS[package]}")
        return
    if args.command == "request":
        c.require(len(args.selection_request) == len(args.collection_request), "enko_selection_collection_pairs_required")
        result = make_request(args.data_dir, args.cached_evidence, list(zip(args.selection_request, args.collection_request)),
                              args.output, args.request_id, args.cases_per_shard, args.max_parallel)
    elif args.command == "download-models":
        result = download_models(args.model_dir)
    elif args.command == "prepare":
        result = prepare(args.request, args.data_dir, args.shard, args.clips_dir, args.evidence_dir)
    elif args.command == "plan":
        digest, value, _, _, _, _, groups = validated_request(args.request, args.data_dir)
        result = dict(matrix=json.dumps(list(range(len(groups))), separators=(",", ":")),
                      remaining_matrix=json.dumps(list(range(1, len(groups))), separators=(",", ":")),
                      shards=len(groups), max_parallel=value["max_parallel"], request_sha256=digest, cases=len(value["cases"]), **NO_ACTION)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
                for key in ("matrix", "remaining_matrix", "shards", "max_parallel", "request_sha256"):
                    stream.write(f"{key}={result[key]}\n")
    else:
        result = run(args.request, args.data_dir, args.clips_dir, args.evidence_dir, args.model_dir,
                     deadline=args.soft_deadline_seconds)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if args.command == "transcribe" and (result["pending_ids"] or result["statuses"].get("error")):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
