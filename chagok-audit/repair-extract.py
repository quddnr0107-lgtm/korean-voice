"""Diagnostic contiguous word excerpts from authenticated original Bora MP3s.

No TTS, target TTS receipt, approval, overlay, or publication is produced.
Whisper hears the full donor without a text prompt; its independently decoded
word timestamps select a bounded PCM interval. Both recognizers subsequently
hear the actual new MP3 without a text prompt. Timestamp accuracy is evidence,
not an assertion that a crop is a correct pronunciation.
"""
from __future__ import annotations
import argparse
from array import array
import collections
from decimal import Decimal
import gc
import importlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

r = importlib.import_module("repair-common")
full = importlib.import_module("asr-full-run")
collect = importlib.import_module("asr-collect")
io = importlib.import_module("bake-final-io")
c, renderer, storage, asr = r.c, r.renderer, r.storage, r.asr
ROOT = Path(__file__).resolve().parent
SCHEMA = "chagok-bora-extract-request/v1"
TARGETS = ("Vole.", "Fan.", "Shrew.", "Soup.", "Kite.", "Cod.",
           "Stoat.", "Wolf.", "Crab.", "Pheasant.", "Rope.", "Gull.")
INVENTORY_SHA = "e3882262a9263949242a4ddfa1360b8d8982eeb28a549d5edd34614bd1a624e1"
COLLECTION_SHA = "2da7200f3c217f45e74aa0c574a8fccb6645ecd80a7ca9f67a08626e5f3174dd"
SOURCE_REQUEST_SHA = "91dd9ce678d59aa8672ebdfc738f3f9d0a579f05da4166002518e84b5e4da439"
SOURCE_RUN = 46339806856
SOURCE_COMMIT = "e68a5912b5cdc793c2c67583fb3343242c7a2f98"
REPO = "quddnr0107-lgtm/korean-voice"
RATE = 24000
PADDING_MS = (20, 60)
ENCODING = dict(codec="libmp3lame", bit_rate=48000, bitrate="48k", channels=1,
                sample_rate=RATE, input_format="s16le", write_xing=True,
                metadata="removed", edge_fade_samples=0, tempo=1.0, pitch_shift=0.0)
ALIGN_SETTINGS = dict(full.SETTINGS, language="en", word_timestamps=True,
                      initial_prompt=None, prefix=None, hotwords=None)
NO_ACTION = dict(diagnostic_only=True, synthesize=False, automatic_approval=False,
                 production_eligible=False, publication_allowed=False, publish_audio=False, deploy=False)
BASE_FUNCTIONS = (renderer.style_for, renderer.seed_for, renderer.recipe_for)
WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)*")


def untouched():
    c.require(c.sha(Path(renderer.__file__).read_bytes()) == c.BASE_RENDERER_SHA
              and (renderer.style_for, renderer.seed_for, renderer.recipe_for) == BASE_FUNCTIONS,
              "extract_original_renderer_context_changed")


def original_jobs():
    path = c.UPSTREAM / "corpus.json.gz"
    return c.original_jobs(corpus_path=path) if path.exists() else c.original_jobs(
        sentences_path=ROOT.parent / "chagok-radio" / "sentences.json")


def words(text):
    return [word.lower().replace("’", "'") for word in WORD.findall(text)]


def exact(source, recognized):
    return (isinstance(recognized, str) and asr.normalized(source) == asr.normalized(recognized)
            and words(source) == words(recognized))


def identity(job):
    c.require(job.get("lang") == "en" and job.get("language") == "English"
              and job.get("id") == c.job_id("en", job.get("text", "")), "extract_english_source_identity")
    return {key: job[key] for key in ("id", "lang", "language", "text")}


def eligible_donor(target, donor, result, pin):
    return (donor["lang"] == "en" and donor["id"] != target["id"]
            and words(donor["text"]).count(words(target["text"])[0]) == 1
            and len(words(donor["text"])) > 1 and pin.get("origin") == "v1_reused"
            and result.get("status") == "matched" and result.get("prompt_used") is False
            and result.get("source") == donor["text"] and result.get("source_sha256") == donor["id"]
            and result.get("mp3_sha256") == pin.get("mp3_sha256")
            and bool(result.get("attempts")) and result["attempts"][-1].get("exact_normalized") is True
            and exact(donor["text"], result["attempts"][-1].get("text")))


class CachedAPI:
    """Authenticated connector cache, read only, for request creation/tests."""
    repo = REPO
    def __init__(self, path):
        self.path = Path(path); self.value = json.loads(self.path.read_bytes())
        c.require(self.value.get("schema") == "chagok-downloaded-asr-evidence/v1", "extract_cache_schema")
    def request(self, method, path, binary=False):
        c.require(method == "GET", "extract_cache_read_only")
        match = re.fullmatch(r"/repos/" + re.escape(self.repo) + r"/actions/(runs|artifacts)/(\d+)(/zip)?", path)
        c.require(match is not None, "extract_cache_unexpected_path")
        kind, ident, suffix = match.groups()
        if kind == "runs":
            return self.value["runs"][ident]["run"]
        assets = [a for run in self.value["runs"].values() for a in run["artifacts"] if str(a["id"]) == ident]
        c.require(len(assets) == 1, "extract_cache_artifact_identity")
        if not suffix:
            return assets[0]
        entry = self.value["archives"][ident]; local = self.path.parent / entry["file"]
        c.require(local.resolve().is_relative_to(self.path.parent.resolve()), "extract_cache_archive_path")
        raw = c.regular(local).read_bytes()
        c.require(c.sha(raw) == entry["sha256"], "extract_cache_archive_hash")
        return raw


class PinnedReadAPI:
    def __init__(self, api, spec):
        self.api, self.spec, self.repo = api, spec, api.repo
    def request(self, method, path, binary=False):
        c.require(method == "GET", "extract_evidence_read_only")
        result = io.download_artifact_zip(self.api, path) if binary else self.api.request(method, path)
        if binary:
            c.require(len(result) == self.spec["bytes"], "extract_pinned_artifact_bytes")
        elif path.endswith("/artifacts/" + str(self.spec["artifact_id"])):
            c.require(result.get("size_in_bytes") == self.spec["bytes"], "extract_pinned_artifact_metadata_size")
        return result


def artifact_proof(directory, spec, plan, jobs, delta, original):
    """Validate the full sealed shard before returning its selected evidence."""
    directory = Path(directory)
    prepared_raw, prepared = c.read_json(directory / "prepared.json")
    jobs_raw, shard_jobs = c.read_json(directory / "jobs.json")
    sealed_raw, sealed = c.read_json(directory / "results" / "sealed-summary.json")
    source, source_jobs, eligible, shards = full.phase_sources(plan, jobs, delta, "reuse", original)
    wanted = full.selected_jobs(source_jobs, eligible, spec["shard"], shards)
    c.require(prepared.get("schema") == full.PREPARED_SCHEMA and prepared.get("complete") is True
              and prepared.get("version") == c.VERSION and prepared.get("automatic_approval") is False
              and prepared.get("request_sha256") == SOURCE_REQUEST_SHA
              and prepared.get("workflow_source_commit") == spec["head_sha"] == SOURCE_COMMIT
              and str(prepared.get("workflow_run_id")) == str(spec["run_id"]) == str(SOURCE_RUN)
              and prepared.get("corpus_sha256") == plan["corpus_sha256"]
              and prepared.get("source_corpus_sha256") == source and prepared.get("phase") == "reuse"
              and prepared.get("shard") == spec["shard"] and prepared.get("shards") == shards
              and prepared.get("expected") == len(wanted) and prepared.get("jobs_sha256") == c.sha(jobs_raw)
              and prepared.get("model_pins") == asr.MODELS and prepared.get("model_names") == ["small", "turbo"]
              and prepared.get("runtime") == full.RUNTIME and prepared.get("settings") == full.SETTINGS
              and prepared.get("recognizer_sha256") == c.sha((ROOT / "asr-audit.py").read_bytes()),
              "extract_original_asr_prepared_identity")
    current = {job["id"]: job for job in shard_jobs}
    pins = {pin["id"]: pin for pin in prepared["clips"]}
    c.require(len(current) == len(shard_jobs) == len(wanted) and set(current) == set(wanted)
              and len(pins) == len(prepared["clips"]) and set(pins) == set(wanted)
              and all(all(job.get(k) == jobs[ident][k] for k in ("id", "lang", "language", "text"))
                      for ident, job in current.items()), "extract_original_asr_coverage")
    checked, invalid = collect.validated_sealed_rows(prepared_raw, prepared, sealed, current)
    c.require(sealed["complete"] is True and not invalid and set(checked) == set(wanted), "extract_original_asr_unsealed")
    rows = {}
    for ident in checked:
        raw, result = c.read_json(directory / "results" / (ident + ".asr.json"))
        validated = full.validate_result(result, current[ident], pins[ident], prepared)
        c.require(validated == checked[ident], "extract_original_asr_raw_changed")
        rows[ident] = dict(result_sha256=c.sha(raw), result=validated, pin=pins[ident])
    return dict(prepared_sha256=c.sha(prepared_raw), sealed_sha256=c.sha(sealed_raw), jobs_sha256=c.sha(jobs_raw)), rows


def make_request(data_dir, inventory_path, collection_path, cache_path, output):
    untouched()
    plan_sha, plan, jobs, delta, _ = c.verify_plan(data_dir)
    inv_raw, inventory = c.read_json(inventory_path); report_raw, report = c.read_json(collection_path)
    c.require(c.sha(inv_raw) == INVENTORY_SHA and c.sha(report_raw) == COLLECTION_SHA
              and inventory.get("schema") == "chagok-bora-v2-restored/v1" and inventory.get("complete") is True
              and inventory.get("byte_and_recipe_verification") is True
              and inventory.get("corpus_sha256") == report.get("corpus_sha256") == plan["corpus_sha256"]
              and report.get("schema") == "chagok-asr-collection/v1" and report.get("complete") is True,
              "extract_authenticated_source_snapshots_required")
    pins = {row["id"]: row for row in inventory["clips"]}; results = {row["id"]: row for row in report["results"]}
    c.require(len(pins) == len(inventory["clips"]) == len(jobs) and set(pins) == set(jobs)
              and len(results) == len(report["results"]) == plan["reuse_candidates"], "extract_snapshot_coverage")
    original = original_jobs(); positions = {ident: i % c.BASE_SHARDS for i, ident in enumerate(sorted(original))}
    selected = {}
    for text in TARGETS:
        target = jobs[c.job_id("en", text)]
        candidates = [job for ident, job in jobs.items() if ident in results and ident in original
                      and eligible_donor(target, job, results[ident], pins[ident])]
        candidates.sort(key=lambda job: (len(words(job["text"])), len(job["text"]), job["id"]))
        c.require(len(candidates) >= 2, "extract_two_authenticated_donors_missing:" + text)
        selected[target["id"]] = candidates[:2]
    api = CachedAPI(cache_path); run = api.value["runs"][str(SOURCE_RUN)]
    needed = {positions[job["id"]] for donors in selected.values() for job in donors}
    artifacts, proofs = [], {}
    with tempfile.TemporaryDirectory(prefix="extract-request-") as temporary:
        for shard in sorted(needed):
            records = [row for row in report["artifacts"] if row["phase"] == "reuse" and row["shard"] == shard]
            c.require(len(records) == 1 and records[0]["sealed_complete"] is True, "extract_single_sealed_source_shard")
            record = records[0]; assets = [a for a in run["artifacts"] if a["id"] == record["artifact_id"]]
            c.require(len(assets) == 1, "extract_source_artifact_metadata_missing")
            asset = assets[0]
            spec = dict(artifact_id=asset["id"], run_id=SOURCE_RUN, head_sha=SOURCE_COMMIT,
                        name=asset["name"], bytes=asset["size_in_bytes"], sha256=record["artifact_sha256"],
                        workflow_path=".github/workflows/chagok-full-speech-audit.yml", shard=shard)
            directory = io.fetch_artifact(PinnedReadAPI(api, spec), spec, Path(temporary) / str(shard))
            hashes, rows = artifact_proof(directory, spec, plan, jobs, delta, original)
            artifacts.append(dict(spec, **hashes))
            for ident, row in rows.items():
                proofs[ident] = dict(row, artifact_id=asset["id"])
    cases = []
    for text in TARGETS:
        target = jobs[c.job_id("en", text)]; donors = []
        for job in selected[target["id"]]:
            ident = job["id"]; proof = proofs[ident]; pin = pins[ident]
            c.require(all(proof["pin"][key] == pin[key] for key in ("mp3_sha256", "receipt_sha256", "mp3_bytes"))
                      and proof["result"]["attempts"] == results[ident]["attempts"]
                      and eligible_donor(target, job, proof["result"], pin), "extract_selected_source_proof_disagrees")
            donors.append(dict(**identity(job), source_sha256=ident, mp3_sha256=pin["mp3_sha256"],
                mp3_bytes=pin["mp3_bytes"], receipt_sha256=pin["receipt_sha256"],
                recipe_sha256=renderer.digest(renderer.recipe_for("English", job)),
                original_asr_artifact_id=proof["artifact_id"], original_asr_result_sha256=proof["result_sha256"],
                original_asr_result=proof["result"]))
        cases.append(dict(**identity(target), source_sha256=target["id"],
            original_mp3_sha256=pins[target["id"]]["mp3_sha256"],
            original_receipt_sha256=pins[target["id"]]["receipt_sha256"], donors=donors))
    value = dict(schema=SCHEMA, version=c.VERSION, request_id="chagok-extract-twelve-20261130-01",
        plan_sha256=plan_sha, corpus_sha256=plan["corpus_sha256"], reviewed_input_sha256=plan["reviewed_input_sha256"],
        source_inventory_sha256=INVENTORY_SHA, source_asr_collection_sha256=COLLECTION_SHA,
        source_asr_request_sha256=SOURCE_REQUEST_SHA, renderer_sha256=c.BASE_RENDERER_SHA,
        script_sha256=c.sha(Path(__file__).read_bytes()), recognizer_sha256=c.sha((ROOT / "asr-audit.py").read_bytes()),
        authorized_to_extract=True, max_donors_per_target=2, max_donor_seconds=30, max_word_seconds=4,
        padding_ms=list(PADDING_MS), encoding=ENCODING, asr_models=asr.MODELS, asr_runtime=full.RUNTIME,
        alignment_model="turbo", alignment_settings=ALIGN_SETTINGS, candidate_asr_settings=full.SETTINGS,
        always_run_both_asr=True, artifacts=artifacts, cases=cases, **NO_ACTION)
    c.write_json(output, value); request(output, data_dir)
    return dict(request_sha256=c.sha(Path(output).read_bytes()), cases=len(cases), donors=24, maximum_candidates=48, **NO_ACTION)


def request(path, data_dir):
    untouched()
    raw, value = c.read_json(path); plan_sha, plan, jobs, delta, _ = c.verify_plan(data_dir)
    c.require(value.get("schema") == SCHEMA and value.get("version") == c.VERSION
              and value.get("plan_sha256") == plan_sha and value.get("corpus_sha256") == plan["corpus_sha256"]
              and value.get("reviewed_input_sha256") == plan["reviewed_input_sha256"]
              and value.get("source_inventory_sha256") == INVENTORY_SHA
              and value.get("source_asr_collection_sha256") == COLLECTION_SHA
              and value.get("source_asr_request_sha256") == SOURCE_REQUEST_SHA
              and value.get("renderer_sha256") == c.BASE_RENDERER_SHA
              and value.get("script_sha256") == c.sha(Path(__file__).read_bytes())
              and value.get("recognizer_sha256") == c.sha((ROOT / "asr-audit.py").read_bytes())
              and value.get("authorized_to_extract") is True and value.get("max_donors_per_target") == 2
              and value.get("max_donor_seconds") == 30 and value.get("max_word_seconds") == 4
              and value.get("padding_ms") == list(PADDING_MS) and value.get("encoding") == ENCODING
              and value.get("asr_models") == asr.MODELS and value.get("asr_runtime") == full.RUNTIME
              and value.get("alignment_model") == "turbo" and value.get("alignment_settings") == ALIGN_SETTINGS
              and value.get("candidate_asr_settings") == full.SETTINGS and value.get("always_run_both_asr") is True
              and all(value.get(key) is flag for key, flag in NO_ACTION.items()), "extract_request_contract")
    artifacts = value.get("artifacts"); c.require(isinstance(artifacts, list) and artifacts, "extract_artifacts_required")
    specs = {spec["artifact_id"]: spec for spec in artifacts}
    c.require(len(specs) == len(artifacts), "extract_duplicate_artifact")
    for spec in artifacts:
        io.artifact_spec(spec)
        c.require(spec["run_id"] == SOURCE_RUN and spec["head_sha"] == SOURCE_COMMIT
                  and type(spec.get("bytes")) is int and 0 < spec["bytes"] < 16 * 1024**2
                  and type(spec.get("shard")) is int and 0 <= spec["shard"] < 80
                  and spec["name"] == f"chagok-v2-asr-reuse-s{spec['shard']}-{SOURCE_RUN}"
                  and spec["workflow_path"] == ".github/workflows/chagok-full-speech-audit.yml"
                  and all(c.HASH.fullmatch(spec.get(key, "")) for key in
                          ("prepared_sha256", "sealed_sha256", "jobs_sha256")), "extract_artifact_provenance")
    rows = value.get("cases"); expected = {c.job_id("en", text) for text in TARGETS}
    c.require(isinstance(rows, list) and len(rows) == len(expected) and {row.get("id") for row in rows} == expected,
              "extract_exact_twelve_targets_required")
    cases = {}; used = set()
    for case in rows:
        ident = case["id"]; job = jobs[ident]
        c.require(identity(case) == identity(job) and case.get("source_sha256") == ident
                  and all(c.HASH.fullmatch(case.get(key, "")) for key in ("original_mp3_sha256", "original_receipt_sha256")),
                  "extract_target_changed")
        donors = case.get("donors")
        c.require(isinstance(donors, list) and len(donors) == 2 and len({d["id"] for d in donors}) == 2,
                  "extract_donor_count")
        for donor in donors:
            job = jobs[donor["id"]]
            c.require(identity(donor) == identity(job) and donor.get("source_sha256") == donor["id"]
                      and donor["id"] not in delta and donor.get("original_asr_artifact_id") in specs
                      and all(c.HASH.fullmatch(donor.get(key, "")) for key in
                              ("mp3_sha256", "receipt_sha256", "recipe_sha256", "original_asr_result_sha256"))
                      and donor["recipe_sha256"] == renderer.digest(renderer.recipe_for("English", job))
                      and eligible_donor(case, donor, donor["original_asr_result"], dict(donor, origin="v1_reused")),
                      "extract_donor_source_or_literal_evidence")
            used.add(donor["original_asr_artifact_id"])
        cases[ident] = case
    c.require(used == set(specs), "extract_unused_artifact")
    return c.sha(raw), value, plan, jobs, delta, cases


def source_pair(directory, donor):
    untouched(); pair = storage.ready_pair(directory, donor)
    c.require(pair is not None and c.sha(pair[0]) == donor["receipt_sha256"]
              and c.sha(pair[1]) == donor["mp3_sha256"] and len(pair[1]) == donor["mp3_bytes"], "extract_original_pair_changed")
    receipt = renderer.verify_clip(directory, donor, decode=True)
    c.require(receipt is not None and receipt["recipe_sha256"] == donor["recipe_sha256"]
              and c.HASH.fullmatch(receipt.get("model_asset_manifest_sha256", "")), "extract_original_decode_or_model")
    return dict(**identity(donor), mp3_sha256=donor["mp3_sha256"], mp3_bytes=donor["mp3_bytes"],
                receipt_sha256=donor["receipt_sha256"], recipe=receipt["recipe"],
                recipe_sha256=receipt["recipe_sha256"], model_asset_manifest_sha256=receipt["model_asset_manifest_sha256"])


def prepare(request_path, data_dir, repo, clips_dir, output_dir):
    request_sha, value, plan, jobs, delta, cases = request(request_path, data_dir)
    c.require(repo == REPO, "extract_repository_changed")
    output = Path(output_dir); c.require(not output.exists(), "extract_prepare_output_must_be_new")
    output.mkdir(parents=True); api = storage.GitHub(repo); original = original_jobs()
    proofs = {}
    for spec in value["artifacts"]:
        directory = io.fetch_artifact(PinnedReadAPI(api, spec), spec, output / "source-evidence" / str(spec["artifact_id"]))
        hashes, rows = artifact_proof(directory, spec, plan, jobs, delta, original)
        c.require(all(spec[key] == digest for key, digest in hashes.items()), "extract_sealed_source_hash_changed")
        for ident, proof in rows.items():
            proofs[ident] = dict(proof, artifact_id=spec["artifact_id"])
    donors = {donor["id"]: donor for case in cases.values() for donor in case["donors"]}
    _, pins = c.read_json(ROOT / "bake-existing-checkpoints.json")
    c.require(pins.get("repository") == repo and pins.get("release_id") == c.BASE_RELEASE_ID
              and pins.get("corpus_sha256") == c.BASE_CORPUS_SHA and pins.get("shards") == 80,
              "extract_original_checkpoint_changed")
    positions = {ident: i % 80 for i, ident in enumerate(sorted(original))}
    for shard in sorted({positions[ident] for ident in donors}):
        storage.restore(api, {"id": c.BASE_RELEASE_ID}, c.BASE_CORPUS_SHA, original, clips_dir, shard, 80, pins["assets"])
    source_dir = output / "sources"; source_dir.mkdir()
    sources = []
    for ident, donor in sorted(donors.items()):
        proof = proofs[ident]
        c.require(proof["artifact_id"] == donor["original_asr_artifact_id"]
                  and proof["result_sha256"] == donor["original_asr_result_sha256"]
                  and proof["result"] == donor["original_asr_result"]
                  and all(proof["pin"][key] == donor[key] for key in ("mp3_sha256", "receipt_sha256", "mp3_bytes")),
                  "extract_original_evidence_changed")
        source = source_pair(clips_dir, donor)
        for suffix in (".mp3", ".receipt.json"):
            c.atomic(source_dir / (ident + suffix), c.regular(Path(clips_dir) / (ident + suffix)).read_bytes())
        sources.append(source)
    report = dict(schema="chagok-bora-extract-prepared/v1", complete=True, request_sha256=request_sha,
                  source_inventory_sha256=INVENTORY_SHA, source_asr_collection_sha256=COLLECTION_SHA,
                  corpus_sha256=plan["corpus_sha256"], workflow_source_commit=os.environ.get("GITHUB_SHA"),
                  workflow_run_id=os.environ.get("GITHUB_RUN_ID"), sources=sources, artifacts=value["artifacts"], **NO_ACTION)
    c.write_json(output / "extract-prepared.json", report)
    c.atomic(output / "extract-request.json", c.regular(Path(request_path)).read_bytes())
    return dict(request_sha256=request_sha, verified_donors=len(sources), **NO_ACTION)


def no_credentials():
    c.require(not any(os.environ.get(name) for name in ("GITHUB_TOKEN", "GH_TOKEN", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN")),
              "extract_offline_step_has_credentials")


def decode_pcm(path):
    result = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path),
        "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"],
        check=True, capture_output=True, timeout=60)
    c.require(result.stdout and len(result.stdout) % 2 == 0, "extract_decoded_pcm_invalid")
    return result.stdout


def pcm_meta(raw):
    return dict(sha256=c.sha(raw), samples=len(raw) // 2, bytes=len(raw), sample_rate=RATE, channels=1, sample_format="s16le")


def ffmpeg_version():
    return subprocess.run(["ffmpeg", "-version"], check=True, capture_output=True, text=True, timeout=10).stdout.splitlines()[0]


def aligned_word(target, donor, result, samples):
    c.require(0 < samples <= 30 * RATE, "extract_donor_over_30_seconds")
    c.require(exact(donor["text"], result.get("text")), "extract_alignment_full_sentence_not_literal_exact")
    items = result.get("words")
    c.require(isinstance(items, list) and len(items) == len(words(donor["text"]))
              and [words(w.get("word", "")) for w in items] == [[w] for w in words(donor["text"])],
              "extract_alignment_word_sequence_changed")
    previous = 0.0
    for item in items:
        start, end, probability = (item.get(key) for key in ("start", "end", "probability"))
        c.require(all(type(v) in (int, float) and math.isfinite(v) for v in (start, end, probability))
                  and 0 <= start < end <= samples / RATE and previous <= start and 0 <= probability <= 1,
                  "extract_alignment_nonfinite_or_overlapping_bounds")
        previous = end
    needle = words(target["text"])
    c.require(len(needle) == 1 and words(donor["text"]).count(needle[0]) == 1, "extract_target_word_not_unique")
    i = words(donor["text"]).index(needle[0]); item = items[i]
    c.require(item["end"] - item["start"] <= 4, "extract_word_over_4_seconds")
    # Decimal text avoids a shared 0.12s boundary becoming ceil=2881/floor=2880
    # merely because the binary float is slightly larger than 0.12.
    core_start = math.floor(Decimal(str(item["start"])) * RATE)
    core_end = math.ceil(Decimal(str(item["end"])) * RATE)
    lower = math.ceil(Decimal(str(items[i - 1]["end"])) * RATE) if i else 0
    upper = math.floor(Decimal(str(items[i + 1]["start"])) * RATE) if i + 1 < len(items) else samples
    c.require(0 <= lower <= core_start < core_end <= upper <= samples, "extract_rounded_neighbor_boundary_overlap")
    return dict(word_index=i, word=needle[0], word_start_sample=core_start, word_end_sample=core_end,
                previous_word_end_sample=lower, next_word_start_sample=upper)


def cut_range(bounds, padding_ms, samples):
    c.require(type(padding_ms) is int and padding_ms in PADDING_MS, "extract_padding_not_requested")
    start, end = bounds["word_start_sample"], bounds["word_end_sample"]
    lower, upper = bounds["previous_word_end_sample"], bounds["next_word_start_sample"]
    c.require(all(type(v) is int for v in (start, end, lower, upper, samples))
              and 0 <= lower <= start < end <= upper <= samples, "extract_cut_input_bounds")
    pad = padding_ms * RATE // 1000
    return dict(**bounds, padding_ms=padding_ms, requested_padding_samples=pad,
                start_sample=max(lower, start - pad), end_sample=min(upper, end + pad), edge_fade_samples=0)


def encode_pcm(raw, path):
    c.require(raw and len(raw) % 2 == 0, "extract_empty_pcm")
    values = array("h"); values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    c.require(max(abs(value) for value in values) >= 32
              and sum(value * value for value in values) / len(values) >= 4, "extract_silent_pcm")
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    c.require(not path.exists(), "extract_output_must_be_new")
    temporary = path.with_suffix(".partial.mp3")
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "s16le", "-ar", str(RATE), "-ac", "1",
        "-i", "pipe:0", "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "48k", "-ac", "1",
        "-ar", str(RATE), "-write_xing", "1", str(temporary)], input=raw, check=True, capture_output=True, timeout=60)
    renderer.decode_check(temporary)
    decoded = decode_pcm(temporary)
    c.require(len(decoded) == len(raw), "extract_encoded_sample_count_changed")
    os.replace(temporary, path)
    return decoded


def derivation_identity(request_sha, target, source, pcm, alignment_sha, cut):
    return dict(request_sha256=request_sha, target=identity(target), donor=source, decoded_source_pcm=pcm_meta(pcm),
                alignment_sha256=alignment_sha, cut=cut, encoding=ENCODING)


def write_excerpt(root, request_sha, target, source, pcm, alignment_sha, cut, tool_version):
    identity_fields = derivation_identity(request_sha, target, source, pcm, alignment_sha, cut)
    variant_id = c.sha(c.encoded(identity_fields)); directory = Path(root) / ("excerpt-" + variant_id)
    directory.mkdir(parents=True, exist_ok=True)
    segment = pcm[cut["start_sample"] * 2:cut["end_sample"] * 2]
    path = directory / (target["id"] + ".mp3")
    if path.exists():
        verify_excerpt(directory, request_sha, target, source, pcm, alignment_sha, cut, tool_version)
        _, receipt = c.read_json(directory / (target["id"] + ".derivation.json"))
        return directory, receipt
    encoded_pcm = encode_pcm(segment, path)
    c.require(len(segment) == len(encoded_pcm), "extract_encoded_sample_count_changed")
    audio = c.regular(path).read_bytes()
    receipt = dict(schema="chagok-bora-pcm-excerpt/v1", status="ready_diagnostic", derivation_id=variant_id,
        **identity_fields, source_inventory_sha256=INVENTORY_SHA, source_asr_collection_sha256=COLLECTION_SHA,
        derived_pcm=pcm_meta(segment), encoded_mp3=dict(file=path.name, sha256=c.sha(audio), bytes=len(audio)),
        decoded_output_pcm=pcm_meta(encoded_pcm), ffmpeg_version=tool_version,
        source_tts_receipt_unchanged=True, target_tts_receipt_created=False, natural_eos_claimed=False, **NO_ACTION)
    receipt_path = directory / (target["id"] + ".derivation.json")
    if receipt_path.exists():
        _, old = c.read_json(receipt_path); c.require(old == receipt, "extract_existing_derivation_changed")
    else:
        c.write_json(receipt_path, receipt)
    return directory, receipt


def verify_excerpt(directory, request_sha, target, source, pcm, alignment_sha, cut, tool_version):
    directory = Path(directory)
    c.require(not (directory / (target["id"] + ".receipt.json")).exists(), "extract_must_not_create_target_tts_receipt")
    raw, receipt = c.read_json(directory / (target["id"] + ".derivation.json"))
    expected = derivation_identity(request_sha, target, source, pcm, alignment_sha, cut)
    ident = c.sha(c.encoded(expected)); audio = c.regular(directory / (target["id"] + ".mp3")).read_bytes()
    c.require(receipt.get("encoded_mp3") == dict(file=target["id"] + ".mp3", sha256=c.sha(audio), bytes=len(audio)),
              "extract_derivation_binding_changed")
    decoded = decode_pcm(directory / (target["id"] + ".mp3")); renderer.decode_check(directory / (target["id"] + ".mp3"))
    segment = pcm[cut["start_sample"] * 2:cut["end_sample"] * 2]
    c.require(receipt.get("schema") == "chagok-bora-pcm-excerpt/v1" and receipt.get("status") == "ready_diagnostic"
              and receipt.get("derivation_id") == ident and directory.name == "excerpt-" + ident
              and all(receipt.get(key) == value for key, value in expected.items())
              and receipt.get("derived_pcm") == pcm_meta(segment) and receipt.get("decoded_output_pcm") == pcm_meta(decoded)
              and len(decoded) == len(segment) and receipt.get("ffmpeg_version") == tool_version
              and receipt.get("encoded_mp3") == dict(file=target["id"] + ".mp3", sha256=c.sha(audio), bytes=len(audio))
              and receipt.get("source_inventory_sha256") == INVENTORY_SHA and receipt.get("source_asr_collection_sha256") == COLLECTION_SHA
              and receipt.get("source_tts_receipt_unchanged") is True and receipt.get("target_tts_receipt_created") is False
              and receipt.get("natural_eos_claimed") is False and all(receipt.get(k) is v for k, v in NO_ACTION.items()),
              "extract_derivation_binding_changed")
    return dict(derivation_id=ident, derivation_receipt_sha256=c.sha(raw), mp3_sha256=c.sha(audio), mp3_bytes=len(audio))


class WhisperCPU:
    def __init__(self, directory, name):
        c.require({key: importlib.metadata.version(key) for key in full.RUNTIME} == full.RUNTIME, "extract_asr_runtime_changed")
        from faster_whisper import WhisperModel
        pin = asr.MODELS[name]; folder = Path(directory) / name
        c.require(asr.sha(folder / "model.bin") == pin["sha256"], "extract_asr_model_changed")
        self.engine = WhisperModel(str(folder), device="cpu", compute_type="int8", cpu_threads=4,
                                   num_workers=1, local_files_only=True)
    def recognize(self, path, timestamps=False):
        segments, _ = self.engine.transcribe(str(path), language="en", beam_size=5, temperature=0,
            condition_on_previous_text=False, vad_filter=False, word_timestamps=timestamps,
            initial_prompt=None, prefix=None, hotwords=None)
        segments = list(segments)
        return dict(text="".join(segment.text for segment in segments).strip(),
                    words=[dict(word=w.word, start=float(w.start), end=float(w.end), probability=float(w.probability))
                           for segment in segments for w in (segment.words or [])] if timestamps else [])


def verify_api():
    """Check the actually installed pinned package, without downloading a model."""
    import inspect
    from faster_whisper import WhisperModel
    from faster_whisper.transcribe import Word
    c.require(importlib.metadata.version("faster-whisper") == "1.2.1", "extract_whisper_api_version")
    names = set(inspect.signature(WhisperModel.transcribe).parameters)
    c.require({"audio", "language", "beam_size", "temperature", "condition_on_previous_text", "vad_filter",
               "word_timestamps", "initial_prompt", "prefix", "hotwords"} <= names
              and {"word", "start", "end", "probability"} <= set(Word.__dataclass_fields__), "extract_whisper_word_api")
    return dict(faster_whisper="1.2.1", word_timestamp_api_verified=True, model_loaded=False, **NO_ACTION)


def error_record(error):
    if isinstance(error, ValueError) and re.fullmatch(r"[a-zA-Z0-9_:. -]{1,240}", str(error)):
        return dict(type=type(error).__name__, code=str(error))
    return renderer.error_record(error)


def recognize_candidate(engine, name, directory, job, pins):
    recognized = engine.recognize(directory / (job["id"] + ".mp3"), False)
    text = recognized["text"]; c.require(isinstance(text, str) and len(text) <= 10000, "extract_asr_text_invalid")
    equal = asr.normalized(job["text"]) == asr.normalized(text)
    result = dict(id=job["id"], language="en", source=job["text"], source_sha256=job["id"],
                  mp3_sha256=pins["mp3_sha256"], derivation_receipt_sha256=pins["derivation_receipt_sha256"],
                  prompt_used=False, status="matched" if equal else "review_required",
                  attempts=[dict(model=name, revision=asr.MODELS[name]["revision"], text=text, exact_normalized=equal)])
    raw = c.encoded(result); proof = r.check_asr(raw, job, pins["mp3_sha256"], name)
    c.atomic(directory / ("asr-" + name) / (job["id"] + ".asr.json"), raw)
    return proof


def run(request_path, data_dir, output_dir, models_dir, engine_factory=WhisperCPU):
    no_credentials(); request_sha, value, plan, jobs, _, cases = request(request_path, data_dir)
    root = Path(output_dir); prepared_raw, prepared = c.read_json(root / "extract-prepared.json")
    donors = {d["id"]: d for case in cases.values() for d in case["donors"]}
    sources = {source["id"]: source for source in prepared["sources"]}
    c.require(prepared.get("schema") == "chagok-bora-extract-prepared/v1" and prepared.get("complete") is True
              and prepared.get("request_sha256") == request_sha and prepared.get("corpus_sha256") == plan["corpus_sha256"]
              and prepared.get("source_inventory_sha256") == INVENTORY_SHA
              and prepared.get("source_asr_collection_sha256") == COLLECTION_SHA
              and prepared.get("artifacts") == value["artifacts"] and len(sources) == len(prepared["sources"])
              and set(sources) == set(donors) and all(prepared.get(k) is v for k, v in NO_ACTION.items()), "extract_preparation_changed")
    # Recheck actual original receipts/audio before loading any recognizer.
    for ident, donor in donors.items():
        c.require(sources[ident] == source_pair(root / "sources", donor), "extract_prepared_source_changed")
    version = ffmpeg_version(); donor_records, candidates, errors = [], [], []
    turbo = None
    for target_id, case in cases.items():
        for donor in case["donors"]:
            record = dict(target_id=target_id, donor_id=donor["id"], status="incomplete")
            try:
                c.require(sources[donor["id"]] == source_pair(root / "sources", donor), "extract_source_changed_before_alignment")
                pcm = decode_pcm(root / "sources" / (donor["id"] + ".mp3"))
                c.require(len(pcm) // 2 <= 30 * RATE, "extract_donor_over_30_seconds")
                if turbo is None:
                    turbo = engine_factory(models_dir, "turbo")
                recognized = turbo.recognize(root / "sources" / (donor["id"] + ".mp3"), True)
                alignment = dict(schema="chagok-bora-word-alignment/v1", request_sha256=request_sha,
                    donor_id=donor["id"], donor_mp3_sha256=donor["mp3_sha256"], donor_receipt_sha256=donor["receipt_sha256"],
                    decoded_source_pcm=pcm_meta(pcm), model="turbo", model_pin=asr.MODELS["turbo"],
                    runtime=full.RUNTIME, settings=ALIGN_SETTINGS, prompt_used=False,
                    recognized=recognized, **NO_ACTION)
                alignment_path = root / "alignments" / (donor["id"] + ".json")
                alignment_sha = c.write_json(alignment_path, alignment)
                record.update(alignment_sha256=alignment_sha, recognized_text=recognized["text"])
                bounds = aligned_word(case, donor, recognized, len(pcm) // 2)
                c.require(sources[donor["id"]] == source_pair(root / "sources", donor), "extract_source_changed_during_alignment")
                for padding in PADDING_MS:
                    cut = cut_range(bounds, padding, len(pcm) // 2)
                    directory, receipt = write_excerpt(root, request_sha, case, sources[donor["id"]], pcm, alignment_sha, cut, version)
                    pins = verify_excerpt(directory, request_sha, case, sources[donor["id"]], pcm, alignment_sha, cut, version)
                    item = dict(id=target_id, donor_id=donor["id"], padding_ms=padding, **pins,
                                status="incomplete", asr={}, **NO_ACTION)
                    candidates.append((directory, case, sources[donor["id"]], pcm, alignment_sha, cut, item))
                    try:
                        item["asr"]["turbo"] = recognize_candidate(turbo, "turbo", directory, case, pins)
                    except Exception as error:
                        item.setdefault("errors", []).append(dict(model="turbo", **error_record(error)))
                record["status"] = "extracted"
            except ValueError as error:
                deferred = str(error).startswith("extract_alignment_") or str(error) in (
                    "extract_donor_over_30_seconds", "extract_word_over_4_seconds",
                    "extract_rounded_neighbor_boundary_overlap", "extract_target_word_not_unique")
                record.update(status="deferred" if deferred else "failed", error=error_record(error))
                if not deferred:
                    errors.append(record)
            except Exception as error:
                record.update(status="failed", error=error_record(error)); errors.append(record)
            donor_records.append(record)
            c.write_json(root / "extract-progress.json", dict(request_sha256=request_sha, donors=donor_records,
                         candidate_count=len(candidates), **NO_ACTION))
    del turbo; gc.collect()
    small = None
    for directory, job, source, pcm, alignment_sha, cut, item in candidates:
        try:
            pins = verify_excerpt(directory, request_sha, job, source, pcm, alignment_sha, cut, version)
            if small is None:
                small = engine_factory(models_dir, "small")
            item["asr"]["small"] = recognize_candidate(small, "small", directory, job, pins)
            verify_excerpt(directory, request_sha, job, source, pcm, alignment_sha, cut, version)
            if set(item["asr"]) == {"small", "turbo"}:
                item["status"] = "both_normalized_exact" if all(p["exact_normalized"] for p in item["asr"].values()) else "review_required"
        except Exception as error:
            item.setdefault("errors", []).append(dict(model="small", **error_record(error)))
    del small; gc.collect(); untouched()
    records = [item[-1] for item in candidates]
    report = dict(schema="chagok-bora-extract-audit/v1", request_sha256=request_sha,
        prepared_sha256=c.sha(prepared_raw), corpus_sha256=plan["corpus_sha256"],
        workflow_source_commit=os.environ.get("GITHUB_SHA"), workflow_run_id=os.environ.get("GITHUB_RUN_ID"),
        source_inventory_sha256=INVENTORY_SHA, source_asr_collection_sha256=COLLECTION_SHA,
        expected_targets=len(cases), expected_donors=sum(len(case["donors"]) for case in cases.values()),
        checked_donors=len(donor_records), maximum_candidates=2 * len(donor_records), candidates=len(records),
        complete=not errors and all(row["status"] != "incomplete" for row in records),
        all_donors_extracted=all(row["status"] == "extracted" for row in donor_records),
        donor_statuses=dict(collections.Counter(row["status"] for row in donor_records)),
        candidate_statuses=dict(collections.Counter(row["status"] for row in records)),
        models=asr.MODELS, runtime=full.RUNTIME, alignment_settings=ALIGN_SETTINGS,
        candidate_asr_settings=full.SETTINGS, ffmpeg_version=version,
        donors=donor_records, records=records, errors=errors, **NO_ACTION)
    c.write_json(root / "extract-audit.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__); commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("api-check")
    for name in ("make-request", "validate", "prepare", "run"):
        p = commands.add_parser(name); p.add_argument("--data-dir", required=True)
        if name == "make-request":
            for field in ("inventory", "collection", "cached-evidence", "output"):
                p.add_argument("--" + field, required=True)
        else:
            p.add_argument("--request", required=True)
        for field in {"make-request": (), "validate": (), "prepare": ("repo", "clips-dir", "output-dir"),
                      "run": ("output-dir", "models-dir")}[name]:
            p.add_argument("--" + field, required=True)
    args = parser.parse_args()
    if args.command == "api-check":
        report = verify_api()
    elif args.command == "make-request":
        report = make_request(args.data_dir, args.inventory, args.collection, args.cached_evidence, args.output)
    elif args.command == "validate":
        digest, _, _, _, _, cases = request(args.request, args.data_dir)
        report = dict(request_sha256=digest, cases=len(cases), donors=sum(len(v["donors"]) for v in cases.values()), **NO_ACTION)
    elif args.command == "prepare":
        report = prepare(args.request, args.data_dir, args.repo, args.clips_dir, args.output_dir)
    else:
        report = run(args.request, args.data_dir, args.output_dir, args.models_dir)
    print(json.dumps({key: val for key, val in report.items() if key not in ("records", "donors", "errors", "models")}, ensure_ascii=False))
    if report.get("complete") is False:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
