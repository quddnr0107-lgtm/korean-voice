"""Independent, prompt-free Japanese follow-up evidence from the exact MP3s.

This does not synthesize, select repairs, alter QA decisions or publish audio.
Official model: https://huggingface.co/reazon-research/reazonspeech-k2-v2
Pinned file sizes/LFS SHA256s were read from its revision tree; tokens.txt's
SHA256 was computed from the exact 45,754-byte file at that same revision.
Runtime wheel hashes are from each exact package version's official PyPI JSON.
"""
from __future__ import annotations
import argparse
import collections
import contextlib
import hashlib
import importlib
import importlib.metadata
import io as byte_io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile

c = importlib.import_module("bake-common")
io = importlib.import_module("bake-final-io")
import publish_batches as storage
import render_corpus as renderer

ROOT = Path(__file__).resolve().parent
REQUEST_SCHEMA = "chagok-ja-followup-request/v1"
PREPARED_SCHEMA = "chagok-ja-followup-prepared/v1"
RESULT_SCHEMA = "chagok-ja-followup-result/v1"
SUMMARY_SCHEMA = "chagok-ja-followup-summary/v1"
REPOSITORY = "quddnr0107-lgtm/korean-voice"
MODEL = dict(repo="reazon-research/reazonspeech-k2-v2",
             revision="291488c8151be24d7da4bf7af26e533fad96e407", precision="fp32",
             files={
                 "encoder-epoch-99-avg-1.onnx": dict(bytes=592347848, sha256="ecdb0b771e16104aaf8e579cb3c1e32fbd589eb641c5946d82b615bd366c5f96"),
                 "decoder-epoch-99-avg-1.onnx": dict(bytes=11767836, sha256="58b18211ae06265466bfa17172dab574df94f76c8bcb61a3640c28ba860e4124"),
                 "joiner-epoch-99-avg-1.onnx": dict(bytes=10720115, sha256="d38a81d1191c9ed6de6a1719503692e07e3e973e2364adde0abae5eaaded1174"),
                 "tokens.txt": dict(bytes=45754, sha256="2c3ac659818a48a0c04010e0593bbc4d7c8a24a054340b01131499c05fd52def")})
RUNTIME = {"sherpa-onnx": "2.0.3", "sherpa-onnx-core": "2.0.3", "numpy": "2.5.4"}
# Ubuntu x86_64 / CPython 3.12 wheels; the core wheel is Python-version neutral.
WHEELS = {
    "sherpa-onnx": "e45a7d3b1e664b8ef684f86d85ef36e33bda75f3649428151d6fb896a75117d7",
    "sherpa-onnx-core": "3c4e54ed9ac03ef8cc9b7340dc18a1203017bdd0e4ecc9923562560006d881e0",
    "numpy": "fbde6962867ee75b48b0ee29b2b9372ec5d617799dbaf38e82dc0596f2f7738a"}
OPTIONS = dict(num_threads=4, sample_rate=16000, feature_dim=80, dither=0.0,
               decoding_method="greedy_search", max_active_paths=4, hotwords_file="", hotwords_score=0.0,
               blank_penalty=0.0, modeling_unit="cjkchar", bpe_vocab="", debug=False, provider="cpu",
               model_type="transducer", rule_fsts="", rule_fars="", lm="", lm_scale=0.0,
               hr_dict_dir="", hr_rule_fsts="", hr_lexicon="", lodr_fst="", lodr_scale=0.0)
SETTINGS = dict(language="ja", recognizer_options=OPTIONS, expected_text_prompt=False,
                vad=False, clip_repetition=False, pcm_sample_rate=16000, pcm_format="s16le",
                max_audio_seconds=30, normalization="NFKC_lower_alphanumeric_comparison_only")
NO_ACTION = dict(automatic_approval=False, publication_allowed=False, synthesize=False,
                 publish_audio=False, deploy=False, additional_evidence_only=True)


def normalized(text):
    return "".join(char for char in unicodedata.normalize("NFKC", text).lower() if char.isalnum())


def source_jobs():
    path = c.UPSTREAM / "corpus.json.gz"
    return c.original_jobs(corpus_path=path) if path.exists() else c.original_jobs(
        sentences_path=ROOT.parent / "chagok-radio" / "sentences.json")


def checkpoint_pins():
    raw, pins = c.read_json(ROOT / "bake-existing-checkpoints.json")
    c.require(pins.get("repository") == REPOSITORY and pins.get("release_id") == c.BASE_RELEASE_ID
              and pins.get("corpus_sha256") == c.BASE_CORPUS_SHA and pins.get("shards") == c.BASE_SHARDS,
              "ja_original_checkpoint_inventory_invalid")
    return c.sha(raw), pins


def validate_cases(cases, artifacts, jobs, original):
    c.require(isinstance(cases, list) and 0 < len(cases) <= len(jobs)
              and isinstance(artifacts, dict) and len(artifacts) <= 20, "ja_selection_invalid")
    for key, pin in artifacts.items():
        c.require(re.fullmatch(r"[A-Za-z0-9_-]{1,32}", key), "ja_artifact_key_invalid")
        io.artifact_spec(pin)
    seen, referenced = set(), set()
    for case in cases:
        ident = case.get("id")
        c.require(ident in jobs and ident in original and ident not in seen
                  and jobs[ident].get("lang") == "ja" and jobs[ident].get("language") == "Japanese"
                  and all(jobs[ident].get(k) == original[ident].get(k) for k in ("id", "language", "text")),
                  "ja_original_source_invalid")
        c.require(isinstance(case.get("original"), dict)
                  and all(c.HASH.fullmatch(case["original"].get(key, ""))
                          for key in ("mp3_sha256", "receipt_sha256")), "ja_original_audio_pins_required")
        candidates = case.get("candidates", [])
        c.require(isinstance(candidates, list) and len(candidates) <= 8, "ja_candidate_selection_invalid")
        variants = set()
        for candidate in candidates:
            key, seed = candidate.get("artifact"), candidate.get("seed")
            c.require(key in artifacts and type(seed) is int and 0 < seed < 2**31
                      and seed != renderer.seed_for(jobs[ident]) and (key, seed) not in variants
                      and all(c.HASH.fullmatch(candidate.get(k, "")) for k in ("mp3_sha256", "receipt_sha256")),
                      "ja_candidate_pins_invalid")
            variants.add((key, seed)); referenced.add(key)
        seen.add(ident)
    c.require(referenced == set(artifacts), "ja_unused_candidate_artifact")


def partitions(cases, original, size):
    c.require(type(size) is int and 50 <= size <= 100, "ja_cases_per_shard_invalid")
    positions = {ident: index % c.BASE_SHARDS for index, ident in enumerate(sorted(original))}
    ordered = sorted(cases, key=lambda case: (positions[case["id"]], case["id"]))
    return [ordered[start:start + size] for start in range(0, len(ordered), size)]


def make_request(data_dir, selection_path, output, request_id, cases_per_shard=75, max_parallel=20):
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    _, selection = c.read_json(selection_path)
    original = source_jobs()
    cases, artifacts = selection.get("cases"), selection.get("candidate_artifacts", {})
    validate_cases(cases, artifacts, jobs, original)
    value = dict(schema=REQUEST_SCHEMA, version=c.VERSION, request_id=request_id, repository=REPOSITORY,
                 plan_sha256=plan_sha, corpus_sha256=plan["corpus_sha256"], sentences_sha256=plan["sentences_sha256"],
                 reviewed_input_sha256=plan["reviewed_input_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
                 script_sha256=c.sha(Path(__file__).read_bytes()), checkpoint_inventory_sha256=checkpoint_pins()[0],
                 model=MODEL, runtime=RUNTIME, runtime_wheel_sha256=WHEELS, settings=SETTINGS,
                 cases_per_shard=cases_per_shard, max_parallel=max_parallel,
                 candidate_artifacts=artifacts, cases=cases, **NO_ACTION)
    c.write_json(output, value)
    validated_request(output, data_dir)
    return dict(request_sha256=c.sha(Path(output).read_bytes()), cases=len(cases),
                audio_inputs=sum(1 + len(case.get("candidates", [])) for case in cases),
                shards=len(partitions(cases, original, cases_per_shard)), **NO_ACTION)


def make_original_request(data_dir, inventory_path, ids_path, output, request_id, cases_per_shard=75, max_parallel=20):
    """Convenience path for a large original-only selection; no audio is fetched."""
    _, plan, jobs, _, _ = c.verify_plan(data_dir)
    inventory_raw, inventory = c.read_json(inventory_path)
    _, ids = c.read_json(ids_path)
    c.require(inventory.get("schema") == "chagok-bora-v2-restored/v1" and inventory.get("complete") is True
              and inventory.get("corpus_sha256") == plan["corpus_sha256"], "ja_source_inventory_invalid")
    rows = inventory.get("clips", [])
    by_id = {row["id"]: row for row in rows}
    c.require(len(rows) == len(by_id) == len(jobs) and set(by_id) == set(jobs), "ja_source_inventory_coverage")
    c.require(isinstance(ids, list) and ids and all(isinstance(ident, str) for ident in ids)
              and len(ids) == len(set(ids)) and set(ids) <= set(jobs), "ja_original_id_selection_invalid")
    cases = []
    for ident in ids:
        row = by_id[ident]
        c.require(row.get("origin") == "v1_reused", "ja_inventory_input_is_not_original")
        cases.append(dict(id=ident, original={key: row[key] for key in ("mp3_sha256", "receipt_sha256")}))
    with tempfile.TemporaryDirectory(prefix="ja-original-selection-") as name:
        path = Path(name) / "selection.json"
        c.write_json(path, dict(cases=cases, candidate_artifacts={}))
        result = make_request(data_dir, path, output, request_id, cases_per_shard, max_parallel)
    _, value = c.read_json(output)
    value["source_inventory_sha256"] = c.sha(inventory_raw)
    result["request_sha256"] = c.write_json(output, value)
    return result


def make_cached_request(data_dir, cache_path, collection_path, ids_path, output, request_id,
                        cases_per_shard=75, max_parallel=20):
    """Derive real original pins from independently validated cached ASR artifacts.

    No bake inventory is fabricated. The existing collector first revalidates
    run/artifact identities, original source partitions, sealed rows and raw
    transcripts. Only those sealed rows can supply selected original MP3 pins.
    Receipt pins come from the matching, hash-bound prepared.json in that exact
    artifact. The later checkpoint restore checks both actual files again.
    With ids_path=None, select all Japanese rows still marked review_required.
    """
    collector = importlib.import_module("asr-collect")
    collection_raw, collection = c.read_json(collection_path)
    cache_raw, _ = c.read_json(cache_path)
    c.require(collection.get("phases") == ["reuse"], "ja_cached_collection_must_be_original_only")
    with tempfile.TemporaryDirectory(prefix="ja-source-evidence-") as name:
        with contextlib.redirect_stdout(byte_io.StringIO()):
            report = collector.collect(data_dir, collection_path, name, REPOSITORY, cached=cache_path)
        report_raw, _ = c.read_json(Path(name) / "summary.json")
    rows = {row["id"]: row for row in report["results"]}
    if ids_path:
        _, ids = c.read_json(ids_path)
    else:
        ids = sorted(ident for ident, row in rows.items()
                     if row["language"] == "ja" and row["status"] == "review_required")
    c.require(isinstance(ids, list) and ids and all(isinstance(ident, str) for ident in ids)
              and len(ids) == len(set(ids)) and set(ids) <= set(rows), "ja_cached_selection_missing_sealed_evidence")
    wanted, found, evidence = set(ids), {}, []
    c.require(all(rows[ident]["language"] == "ja" for ident in wanted), "ja_cached_non_japanese_selection")
    api = collector.CachedEvidence(cache_path)
    for artifact in report["artifacts"]:
        c.require(artifact["phase"] == "reuse", "ja_cached_non_original_artifact")
        raw = api.request("GET", f"/repos/{REPOSITORY}/actions/artifacts/{artifact['artifact_id']}/zip", binary=True)
        c.require(c.sha(raw) == artifact["artifact_sha256"], "ja_cached_validated_archive_changed")
        with zipfile.ZipFile(byte_io.BytesIO(raw)) as archive:
            prepared_raw = archive.read("prepared.json")
        prepared = io.index.parse_json(prepared_raw)
        selected_here = []
        for pin in prepared["clips"]:
            ident = pin["id"]
            if ident not in wanted:
                continue
            c.require(pin.get("mp3_sha256") == rows[ident]["mp3_sha256"]
                      and all(c.HASH.fullmatch(pin.get(key, "")) for key in ("mp3_sha256", "receipt_sha256")),
                      "ja_cached_audio_pin_disagrees_with_sealed_result")
            pair_pins = {key: pin[key] for key in ("mp3_sha256", "receipt_sha256")}
            c.require(ident not in found or found[ident] == pair_pins, "ja_cached_conflicting_original_pins")
            found[ident] = pair_pins
            selected_here.append(ident)
        if selected_here:
            evidence.append(dict(artifact_id=artifact["artifact_id"], run_id=artifact["run_id"],
                                 head_sha=artifact["source_commit"], artifact_sha256=artifact["artifact_sha256"],
                                 prepared_sha256=c.sha(prepared_raw), selected=len(selected_here)))
    c.require(set(found) == wanted, "ja_cached_original_receipts_missing")
    c.require(c.read_json(cache_path)[0] == cache_raw and c.read_json(collection_path)[0] == collection_raw,
              "ja_cached_metadata_changed_during_selection")
    cases = [dict(id=ident, original=found[ident]) for ident in sorted(wanted)]
    with tempfile.TemporaryDirectory(prefix="ja-cached-selection-") as name:
        selection_path = Path(name) / "selection.json"
        c.write_json(selection_path, dict(cases=cases, candidate_artifacts={}))
        result = make_request(data_dir, selection_path, output, request_id, cases_per_shard, max_parallel)
    _, value = c.read_json(output)
    value["source_asr_evidence"] = dict(collection_request_sha256=c.sha(collection_raw),
                                        cached_metadata_sha256=c.sha(cache_raw),
                                        validated_collection_sha256=c.sha(report_raw), artifacts=evidence,
                                        selection="explicit_ids" if ids_path else "all_japanese_review_required")
    result["request_sha256"] = c.write_json(output, value)
    return result


def validated_request(path, data_dir):
    raw, value = c.read_json(path)
    io.index.parse_json(raw)
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    c.require(value.get("schema") == REQUEST_SCHEMA and value.get("version") == c.VERSION
              and value.get("repository") == REPOSITORY and value.get("plan_sha256") == plan_sha
              and value.get("corpus_sha256") == plan["corpus_sha256"]
              and value.get("sentences_sha256") == plan["sentences_sha256"]
              and value.get("reviewed_input_sha256") == plan["reviewed_input_sha256"]
              and value.get("renderer_sha256") == c.BASE_RENDERER_SHA
              and value.get("script_sha256") == c.sha(Path(__file__).read_bytes())
              and value.get("checkpoint_inventory_sha256") == checkpoint_pins()[0], "ja_request_source_or_code_changed")
    c.require(value.get("model") == MODEL and value.get("runtime") == RUNTIME
              and value.get("runtime_wheel_sha256") == WHEELS and value.get("settings") == SETTINGS
              and all(value.get(key) is wanted for key, wanted in NO_ACTION.items()), "ja_additional_evidence_contract_changed")
    c.require(isinstance(value.get("request_id"), str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", value["request_id"])
              and type(value.get("max_parallel")) is int and 1 <= value["max_parallel"] <= 40,
              "ja_request_limits_invalid")
    original = source_jobs()
    validate_cases(value.get("cases"), value.get("candidate_artifacts"), jobs, original)
    groups = partitions(value["cases"], original, value.get("cases_per_shard"))
    return c.sha(raw), value, jobs, original, groups


def input_specs(cases):
    rows = []
    for case in cases:
        ident = case["id"]
        rows.append(dict(key=ident + "--original", id=ident, kind="original", **case["original"]))
        for candidate in case.get("candidates", []):
            rows.append(dict(key=ident + f"--candidate-{candidate['artifact']}-{candidate['seed']}",
                             id=ident, kind="candidate", **candidate))
    return rows


def pair(directory, spec, job, *, decode=False):
    if spec["kind"] == "candidate":
        repair = importlib.import_module("repair-common")
        receipt, audio, info = repair.candidate_pair(directory, job, spec["seed"], decode=decode)
    else:
        found = storage.ready_pair(directory, job)
        c.require(found is not None and renderer.verify_clip(directory, job, decode=decode) is not None,
                  "ja_original_receipt_or_signal_invalid")
        receipt, audio = found
        value = json.loads(receipt)
        info = dict(id=job["id"], seed=renderer.seed_for(job), mp3_sha256=c.sha(audio), mp3_bytes=len(audio),
                    receipt_sha256=c.sha(receipt), recipe_sha256=value["recipe_sha256"],
                    model_asset_manifest_sha256=value.get("model_asset_manifest_sha256"))
    c.require(c.sha(audio) == spec["mp3_sha256"] and c.sha(receipt) == spec["receipt_sha256"]
              and c.HASH.fullmatch(info.get("model_asset_manifest_sha256", "")), "ja_selected_audio_or_receipt_changed")
    return receipt, audio, info


def restore_selected(api, original, cases, clips_dir, assets):
    """Read only relevant original shards and persist only selected clip pairs."""
    positions = {ident: index % c.BASE_SHARDS for index, ident in enumerate(sorted(original))}
    wanted = {case["id"]: case for case in cases}
    shards = {positions[ident] for ident in wanted}
    selected_assets = []
    for asset in assets:
        match = storage.ASSET_RE.fullmatch(asset.get("name", ""))
        if match and match[1] == c.BASE_CORPUS_SHA[:16] and int(match[3]) == c.BASE_SHARDS and int(match[2]) in shards:
            selected_assets.append(asset)
    seen, used = {}, []
    for asset in sorted(selected_assets, key=lambda a: a["name"]):
        raw = api.download(asset)
        manifest, files = storage.unpack_archive(asset["name"], raw, c.BASE_CORPUS_SHA, original, c.BASE_SHARDS)
        for entry in manifest["entries"]:
            ident = entry["id"]
            if ident not in wanted:
                continue
            receipt, audio = files[ident + ".receipt.json"], files[ident + ".mp3"]
            spec = wanted[ident]["original"]
            digests = c.sha(receipt), c.sha(audio)
            c.require(digests == (spec["receipt_sha256"], spec["mp3_sha256"])
                      and (ident not in seen or seen[ident] == digests), "ja_original_checkpoint_pin_conflict")
            directory = Path(clips_dir) / (ident + "--original")
            c.atomic(directory / (ident + ".mp3"), audio)
            c.atomic(directory / (ident + ".receipt.json"), receipt)
            seen[ident] = digests
        used.append(dict(id=asset["id"], name=asset["name"], sha256=c.sha(raw)))
    c.require(set(seen) == set(wanted), "ja_selected_originals_missing")
    return sorted(shards), used


def prepare(request_path, data_dir, shard, clips_dir, output_dir):
    request_sha, value, jobs, original, groups = validated_request(request_path, data_dir)
    c.require(type(shard) is int and 0 <= shard < len(groups), "ja_shard_invalid")
    clips, output = Path(clips_dir), Path(output_dir)
    c.require(not clips.exists() and not output.exists() and clips.resolve() != output.resolve(), "ja_prepare_outputs_must_be_new")
    clips.mkdir(parents=True); output.mkdir(parents=True)
    cases, api = groups[shard], storage.GitHub(REPOSITORY)
    _, checkpoints = checkpoint_pins()
    old_shards, archives = restore_selected(api, original, cases, clips, checkpoints["assets"])
    artifacts = {}
    for key in sorted({candidate["artifact"] for case in cases for candidate in case.get("candidates", [])}):
        artifacts[key] = io.fetch_artifact(api, value["candidate_artifacts"][key], clips / ("artifact-" + key))
    specs, records = input_specs(cases), []
    baseline_models = {}
    for spec in specs:
        ident, directory = spec["id"], clips / spec["key"]
        if spec["kind"] == "candidate":
            sources = [p for p in artifacts[spec["artifact"]].rglob(ident + ".mp3")
                       if p.parent.name == f"seed-{spec['seed']}" and p.is_file()]
            c.require(len(sources) == 1, "ja_candidate_missing_or_ambiguous")
            receipt, audio, info = pair(sources[0].parent, spec, jobs[ident], decode=True)
            c.require(info["model_asset_manifest_sha256"] == baseline_models[ident], "ja_candidate_changed_tts_model")
            c.atomic(directory / (ident + ".mp3"), audio)
            c.atomic(directory / (ident + ".receipt.json"), receipt)
        else:
            _, _, info = pair(directory, spec, jobs[ident], decode=True)
            baseline_models[ident] = info["model_asset_manifest_sha256"]
        records.append(dict(spec, mp3_bytes=info["mp3_bytes"], recipe_sha256=info["recipe_sha256"],
                            tts_model_asset_manifest_sha256=info["model_asset_manifest_sha256"]))
    selection_sha = c.write_json(output / "inputs.json", records)
    report = dict(schema=PREPARED_SCHEMA, complete=True, request_sha256=request_sha,
                  request_id=value["request_id"], version=c.VERSION, corpus_sha256=value["corpus_sha256"],
                  sentences_sha256=value["sentences_sha256"], script_sha256=value["script_sha256"],
                  workflow_source_commit=os.environ.get("GITHUB_SHA"), workflow_run_id=os.environ.get("GITHUB_RUN_ID"),
                  shard=shard, shards=len(groups), cases=len(cases), expected=len(records), inputs_sha256=selection_sha,
                  original_shards=old_shards, original_checkpoint_archives=archives,
                  candidate_artifacts={key: value["candidate_artifacts"][key] for key in artifacts},
                  model=MODEL, runtime=RUNTIME, runtime_wheel_sha256=WHEELS, settings=SETTINGS, **NO_ACTION)
    c.atomic(output / "request.json", Path(request_path).read_bytes())
    c.write_json(output / "prepared.json", report)
    return {key: val for key, val in report.items() if key not in ("model", "original_checkpoint_archives")}


def file_sha(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def verify_models(directory):
    root = Path(directory)
    c.require(root.is_dir() and not root.is_symlink(), "ja_model_directory_invalid")
    for name, pin in MODEL["files"].items():
        path = root / name
        c.require(path.is_file() and not path.is_symlink() and path.stat().st_size == pin["bytes"]
                  and file_sha(path) == pin["sha256"], "ja_model_file_pin_mismatch:" + name)


def no_credentials():
    c.require(not any(os.environ.get(key) for key in ("GITHUB_TOKEN", "GH_TOKEN", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN")),
              "ja_recognition_must_not_receive_credentials")


def download_models(directory):
    no_credentials()
    root = Path(directory)
    c.require(not root.is_symlink(), "ja_model_output_symlink")
    root.mkdir(parents=True, exist_ok=True)
    for name, pin in MODEL["files"].items():
        path = root / name
        if path.is_file() and not path.is_symlink() and path.stat().st_size == pin["bytes"] and file_sha(path) == pin["sha256"]:
            continue
        url = f"https://huggingface.co/{MODEL['repo']}/resolve/{MODEL['revision']}/{name}"
        for attempt in range(4):
            temporary = root / ("." + name + ".partial")
            try:
                c.require(not temporary.is_symlink(), "ja_model_partial_symlink")
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "chagok-ja-independent-audit"}), timeout=120) as source, temporary.open("wb") as target:
                    size, digest = 0, hashlib.sha256()
                    while chunk := source.read(1024 * 1024):
                        size += len(chunk)
                        c.require(size <= pin["bytes"], "ja_model_download_too_large")
                        digest.update(chunk); target.write(chunk)
                c.require(size == pin["bytes"] and digest.hexdigest() == pin["sha256"], "ja_model_download_hash_mismatch")
                temporary.replace(path)
                break
            except (OSError, urllib.error.URLError, TimeoutError):
                temporary.unlink(missing_ok=True)
                if attempt == 3:
                    raise
                time.sleep(min(10, 2 ** attempt))
    verify_models(root)
    return dict(status="pinned_japanese_model_verified", model=MODEL)


class ReazonCPU:
    """Audio-only interface: source text never reaches the recognition call."""
    def __init__(self, directory):
        no_credentials()
        verify_models(directory)
        for package, version in RUNTIME.items():
            c.require(importlib.metadata.version(package) == version, "ja_runtime_version_mismatch:" + package)
        import numpy as np
        import sherpa_onnx
        self.numpy = np
        root = Path(directory)
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=str(root / "encoder-epoch-99-avg-1.onnx"), decoder=str(root / "decoder-epoch-99-avg-1.onnx"),
            joiner=str(root / "joiner-epoch-99-avg-1.onnx"), tokens=str(root / "tokens.txt"), **OPTIONS)

    def transcribe(self, pcm):
        samples = self.numpy.frombuffer(pcm, dtype="<i2").astype(self.numpy.float32) / 32768.0
        stream = self.recognizer.create_stream()
        stream.accept_waveform(SETTINGS["pcm_sample_rate"], samples)
        self.recognizer.decode_stream(stream)
        # The pinned 2.0.3 OfflineRecognizer exposes results on the stream.
        return stream.result.text


def decode_audio(audio):
    # A seekable MP3 is essential for correct encoder delay/end-padding removal.
    with tempfile.NamedTemporaryFile(prefix="ja-verified-", suffix=".mp3") as handle:
        handle.write(audio); handle.flush()
        result = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", handle.name,
                                 "-vn", "-ac", "1", "-ar", str(SETTINGS["pcm_sample_rate"]), "-f", "s16le", "pipe:1"],
                                check=True, capture_output=True, timeout=120)
    pcm = result.stdout
    c.require(pcm and len(pcm) % 2 == 0 and len(pcm) <= 90 * SETTINGS["pcm_sample_rate"] * 2, "ja_decoded_signal_invalid")
    return pcm


def prepared_inputs(request_path, data_dir, evidence_dir):
    request_sha, value, jobs, _, groups = validated_request(request_path, data_dir)
    prepared_raw, prepared = c.read_json(Path(evidence_dir) / "prepared.json")
    inputs_raw, rows = c.read_json(Path(evidence_dir) / "inputs.json")
    shard = prepared.get("shard")
    c.require(type(shard) is int and 0 <= shard < len(groups), "ja_prepared_shard_invalid")
    expected = input_specs(groups[shard])
    c.require(prepared.get("schema") == PREPARED_SCHEMA and prepared.get("complete") is True
              and prepared.get("request_sha256") == request_sha and prepared.get("script_sha256") == value["script_sha256"]
              and prepared.get("inputs_sha256") == c.sha(inputs_raw) and prepared.get("expected") == len(expected)
              and prepared.get("shards") == len(groups) and len(rows) == len(expected)
              and prepared.get("corpus_sha256") == value["corpus_sha256"]
              and prepared.get("sentences_sha256") == value["sentences_sha256"]
              and prepared.get("model") == MODEL and prepared.get("runtime") == RUNTIME
              and prepared.get("runtime_wheel_sha256") == WHEELS
              and prepared.get("settings") == SETTINGS and all(prepared.get(k) is v for k, v in NO_ACTION.items()),
              "ja_prepared_identity_mismatch")
    for actual, wanted in zip(rows, expected):
        c.require(all(actual.get(key) == val for key, val in wanted.items())
                  and type(actual.get("mp3_bytes")) is int and actual["mp3_bytes"] > 0
                  and all(c.HASH.fullmatch(actual.get(k, "")) for k in ("recipe_sha256", "tts_model_asset_manifest_sha256")),
                  "ja_prepared_input_changed")
    return prepared_raw, prepared, rows, jobs


def result_identity(spec, job, prepared_sha, prepared):
    return dict(schema=RESULT_SCHEMA, key=spec["key"], id=spec["id"], input_kind=spec["kind"],
                source=job["text"], source_sha256=job["id"], language="ja",
                mp3_sha256=spec["mp3_sha256"], receipt_sha256=spec["receipt_sha256"],
                recipe_sha256=spec["recipe_sha256"], prepared_sha256=prepared_sha,
                request_sha256=prepared["request_sha256"], script_sha256=prepared["script_sha256"],
                model=MODEL, runtime=RUNTIME, settings=SETTINGS, prompt_used=False,
                candidate_seed=spec.get("seed"), candidate_artifact=spec.get("artifact"), **NO_ACTION)


def valid_result(row, expected):
    c.require(all(row.get(key) == val for key, val in expected.items())
              and all(row.get(key) is val for key, val in NO_ACTION.items())
              and row.get("prompt_used") is False, "ja_result_identity_changed")
    samples = row.get("decoded_samples")
    c.require(type(samples) is int and samples > 0 and c.HASH.fullmatch(row.get("decoded_pcm_sha256", "")),
              "ja_result_decode_proof_missing")
    if row.get("status") == "deferred_over_30_seconds":
        c.require(samples > 30 * SETTINGS["pcm_sample_rate"] and row.get("model_executed") is False
                  and row.get("text") is None and row.get("exact_normalized") is None, "ja_false_duration_deferral")
    else:
        c.require(row.get("status") == "transcribed" and samples <= 30 * SETTINGS["pcm_sample_rate"]
                  and row.get("model_executed") is True and isinstance(row.get("text"), str) and len(row["text"]) <= 10000
                  and type(row.get("exact_normalized")) is bool
                  and row["exact_normalized"] == (normalized(row["text"]) == normalized(expected["source"])),
                  "ja_transcript_or_exact_claim_invalid")
    return row


def error_record(error):
    if isinstance(error, ValueError) and re.fullmatch(r"[a-z0-9_:.-]{1,240}", str(error)):
        return dict(type=type(error).__name__, code=str(error))
    if isinstance(error, subprocess.CalledProcessError):
        return dict(type=type(error).__name__, code="ja_media_command_failed", returncode=error.returncode)
    if isinstance(error, subprocess.TimeoutExpired):
        return dict(type=type(error).__name__, code="ja_media_command_timeout")
    return dict(type=type(error).__name__, code="ja_runtime_or_io_error")


def run(request_path, data_dir, clips_dir, evidence_dir, model_dir, *, deadline=5400, engine_factory=ReazonCPU):
    no_credentials()
    prepared_raw, prepared, rows, jobs = prepared_inputs(request_path, data_dir, evidence_dir)
    c.require(deadline > 0, "ja_deadline_invalid")
    prepared_sha = c.sha(prepared_raw)
    results_dir = Path(evidence_dir) / "results"
    results_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_version = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, check=True).stdout.splitlines()[0]
    stopped = [False]
    previous_handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    for sig in previous_handlers:
        signal.signal(sig, lambda *_: stopped.__setitem__(0, True))
    engine, results, started = None, [], time.monotonic()
    engine_attempted = False
    def summary():
        counts = dict(collections.Counter(row["status"] for row in results))
        recognized = counts.get("transcribed", 0)
        report = dict(schema=SUMMARY_SCHEMA, version=c.VERSION, request_sha256=prepared["request_sha256"],
            prepared_sha256=prepared_sha, workflow_source_commit=prepared.get("workflow_source_commit"),
            workflow_run_id=prepared.get("workflow_run_id"), corpus_sha256=prepared["corpus_sha256"],
            sentences_sha256=prepared["sentences_sha256"], shard=prepared["shard"], shards=prepared["shards"],
            expected=len(rows), recorded=len(results), recognized=recognized, statuses=counts,
            processing_complete=len(results) == len(rows), complete=recognized == len(rows),
            pending_keys=[row["key"] for row in rows if row["key"] not in {r["key"] for r in results}],
            model=MODEL, runtime=RUNTIME, settings=SETTINGS, ffmpeg_version=ffmpeg_version,
            results=results, **NO_ACTION)
        c.write_json(results_dir / "summary.json", report)
        return report
    try:
        summary()
        for spec in rows:
            if stopped[0] or time.monotonic() - started >= deadline:
                break
            job, directory = jobs[spec["id"]], Path(clips_dir) / spec["key"]
            expected = result_identity(spec, job, prepared_sha, prepared)
            path = results_dir / (spec["key"] + ".reazon.json")
            model_invoked = False
            try:
                _, audio, actual = pair(directory, spec, job)
                c.require(actual["recipe_sha256"] == spec["recipe_sha256"]
                          and actual["model_asset_manifest_sha256"] == spec["tts_model_asset_manifest_sha256"],
                          "ja_input_recipe_or_model_changed")
                pcm = decode_audio(audio)
                samples, pcm_sha = len(pcm) // 2, c.sha(pcm)
                if path.exists():
                    _, previous = c.read_json(path)
                    try:
                        valid_result(previous, expected)
                        c.require(previous["decoded_samples"] == samples and previous["decoded_pcm_sha256"] == pcm_sha,
                                  "ja_resume_decoded_audio_changed")
                    except (ValueError, KeyError, TypeError):
                        previous = None
                    if previous is not None:
                        results.append(previous); summary(); continue
                row = dict(expected, decoded_samples=samples, decoded_pcm_sha256=pcm_sha,
                           decoded_seconds=samples / SETTINGS["pcm_sample_rate"], ffmpeg_version=ffmpeg_version)
                if samples > 30 * SETTINGS["pcm_sample_rate"]:
                    row.update(status="deferred_over_30_seconds", model_executed=False, text=None, exact_normalized=None,
                               reason="Official model documents inputs up to approximately 30 seconds; no truncation or splitting performed.")
                else:
                    if engine is None:
                        engine_attempted = True
                        engine = engine_factory(model_dir)  # Loaded once per worker, only if an eligible input exists.
                    model_invoked = True
                    text = engine.transcribe(pcm)  # Audio only; no job/source/prompt argument.
                    c.require(isinstance(text, str) and len(text) <= 10000, "ja_transcript_invalid")
                    row.update(status="transcribed", model_executed=True, text=text,
                               exact_normalized=normalized(text) == normalized(job["text"]))
                pair(directory, spec, job)  # Recheck the same selected MP3 and receipt after inference.
                valid_result(row, expected)
            except Exception as error:
                row = dict(expected, status="error", model_executed=None if model_invoked else False,
                           model_invoked=model_invoked, text=None,
                           exact_normalized=None, error=error_record(error))
            c.write_json(path, row)
            results.append(row)
            summary()
            if engine_attempted and engine is None:
                break  # A model/runtime initialization failure must not reload 615 MB for every input.
    finally:
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)
    return summary()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("request")
    for key in ("data-dir", "output", "request-id"):
        p.add_argument("--" + key, required=True)
    p.add_argument("--selection", help="Original/candidate selection document")
    p.add_argument("--inventory", help="Complete original bake-restored inventory for original-only requests")
    p.add_argument("--cached-evidence", help="Verified downloaded original ASR cache; derives actual prepared receipt pins")
    p.add_argument("--collection-request", help="Exact reuse collection request; required with --cached-evidence")
    p.add_argument("--ids-file", help="JSON array of Japanese IDs; required with --inventory, optional with --cached-evidence")
    p.add_argument("--cases-per-shard", type=int, default=75)
    p.add_argument("--max-parallel", type=int, default=20)
    for command in ("plan", "prepare", "transcribe"):
        p = commands.add_parser(command)
        for key in ("request", "data-dir"):
            p.add_argument("--" + key, required=True)
        if command in ("prepare", "transcribe"):
            p.add_argument("--clips-dir", required=True)
            p.add_argument("--evidence-dir", required=True)
        if command == "prepare":
            p.add_argument("--shard", type=int, required=True)
        if command == "transcribe":
            p.add_argument("--model-dir", required=True)
            p.add_argument("--soft-deadline-seconds", type=int, default=5400)
    p = commands.add_parser("download-models")
    p.add_argument("--model-dir", required=True)
    p = commands.add_parser("requirements")
    args = parser.parse_args()
    if args.command == "requirements":
        for name, version in RUNTIME.items():
            print(f"{name}=={version} --hash=sha256:{WHEELS[name]}")
        return
    if args.command == "download-models":
        result = download_models(args.model_dir)
    elif args.command == "request":
        c.require(sum(bool(x) for x in (args.selection, args.inventory, args.cached_evidence)) == 1
                  and bool(args.cached_evidence) == bool(args.collection_request)
                  and (not args.inventory or args.ids_file) and (not args.selection or not args.ids_file),
                  "ja_one_selection_method_required")
        if args.selection:
            result = make_request(args.data_dir, args.selection, args.output, args.request_id,
                                  args.cases_per_shard, args.max_parallel)
        elif args.cached_evidence:
            result = make_cached_request(args.data_dir, args.cached_evidence, args.collection_request, args.ids_file,
                                         args.output, args.request_id, args.cases_per_shard, args.max_parallel)
        else:
            result = make_original_request(args.data_dir, args.inventory, args.ids_file, args.output,
                                           args.request_id, args.cases_per_shard, args.max_parallel)
    elif args.command == "plan":
        digest, value, _, _, groups = validated_request(args.request, args.data_dir)
        result = dict(matrix=json.dumps(list(range(len(groups))), separators=(",", ":")),
                      remaining_matrix=json.dumps(list(range(1, len(groups))), separators=(",", ":")),
                      max_parallel=value["max_parallel"], shards=len(groups), request_sha256=digest,
                      cases=len(value["cases"]), audio_inputs=sum(len(input_specs(group)) for group in groups), **NO_ACTION)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
                for key in ("matrix", "remaining_matrix", "max_parallel", "shards", "request_sha256"):
                    stream.write(f"{key}={result[key]}\n")
    elif args.command == "prepare":
        result = prepare(args.request, args.data_dir, args.shard, args.clips_dir, args.evidence_dir)
    else:
        result = run(args.request, args.data_dir, args.clips_dir, args.evidence_dir, args.model_dir,
                     deadline=args.soft_deadline_seconds)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    if args.command == "transcribe" and (result["pending_keys"] or result["statuses"].get("error")):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
