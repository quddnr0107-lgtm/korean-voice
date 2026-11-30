"""Plan, restore and seal the actual-MP3 audit without approving or publishing audio.

Recognition itself is performed by asr-audit.py with its existing pinned models
and settings. Original clips retain their original 80-way checkpoint sharding;
new clips use the independent synthesis-delta sharding.
"""
from __future__ import annotations
import argparse
import collections
import importlib
import json
import math
import os
from pathlib import Path
import re

c = importlib.import_module("bake-common")
recognizer = importlib.import_module("asr-audit")
import publish_batches as storage

ROOT = Path(__file__).resolve().parent
REQUEST_SCHEMA = "chagok-full-speech-audit-request/v1"
PREPARED_SCHEMA = "chagok-full-speech-audit-prepared/v1"
SEALED_SCHEMA = "chagok-full-speech-audit-shard/v1"
STATUS = {"matched", "matched_japanese_reading", "review_required"}
RUNTIME = {"faster-whisper": "1.2.1", "ctranslate2": "4.9.0", "av": "18.1.0",
           "soundfile": "0.14.0", "numpy": "2.5.4", "scipy": "1.18.1",
           "onnxruntime": "1.31.1", "huggingface-hub": "0.36.2", "pykakasi": "2.3.0"}
SETTINGS = dict(device="cpu", compute_type="int8", cpu_threads=4, num_workers=1,
                language="forced_from_job", beam_size=5, temperature=0,
                condition_on_previous_text=False, vad_filter=False, word_timestamps=False,
                expected_text_prompt=False)


def phase_sources(plan, jobs, delta, phase, original=None):
    c.require(phase in ("reuse", "delta"), "audit_phase_invalid")
    if phase == "delta":
        c.require(bool(delta), "no_new_clips_to_audit")
        return plan["delta_corpus_sha256"], delta, delta, plan["shards"]
    original = original if original is not None else c.original_jobs(corpus_path=c.UPSTREAM / "corpus.json.gz")
    reused, expected_delta = c.split_jobs(jobs, original)
    c.require(set(expected_delta) == set(delta) and len(reused) == plan["reuse_candidates"],
              "audit_source_partition_mismatch")
    return c.BASE_CORPUS_SHA, original, reused, c.BASE_SHARDS


def make_request(data_dir, phase, output, max_parallel=40, selected=None, attempt=1, old_sentences=None):
    plan_sha, plan, jobs, delta, _ = c.verify_plan(data_dir)
    original = c.original_jobs(sentences_path=old_sentences) if old_sentences and phase == "reuse" else None
    source, _, eligible, shards = phase_sources(plan, jobs, delta, phase, original)
    c.require(type(max_parallel) is int and 1 <= max_parallel <= 40
              and type(attempt) is int and attempt >= 1, "audit_execution_limits_invalid")
    selected = list(range(shards)) if selected is None else selected
    c.require(selected and len(set(selected)) == len(selected)
              and all(type(shard) is int and 0 <= shard < shards for shard in selected),
              "audit_selected_shards_invalid")
    request = dict(schema=REQUEST_SCHEMA, version=c.VERSION,
                   request_id=f"chagok-v2-asr-{phase}-20261130-{attempt:02d}",
                   phase=phase, attempt=attempt, plan_sha256=plan_sha,
                   corpus_sha256=plan["corpus_sha256"], sentences_sha256=plan["sentences_sha256"],
                   reviewed_input_sha256=plan["reviewed_input_sha256"], source_corpus_sha256=source,
                   eligible_clips=len(eligible), shards=shards, selected_shards=selected,
                   max_parallel=max_parallel, model_names=["small", "turbo"],
                   model_pins=recognizer.MODELS, runtime=RUNTIME, settings=SETTINGS,
                   recognizer_sha256=c.sha((ROOT / "asr-audit.py").read_bytes()),
                   base_release_id=c.BASE_RELEASE_ID, base_staging_tag=c.BASE_TAG,
                   delta_staging_tag="chagok-bora-365-48k-v2-staging-20261130",
                   synthesize=False, publish_audio=False, deploy=False,
                   automatic_approval=False, japanese_reading_matches_require_review=True)
    c.write_json(output, request)
    return request


def validated_request(path, data_dir, original=None):
    raw, request = c.read_json(path)
    plan_sha, plan, jobs, delta, _ = c.verify_plan(data_dir)
    c.require(request.get("schema") == REQUEST_SCHEMA and request.get("version") == c.VERSION
              and request.get("plan_sha256") == plan_sha
              and request.get("corpus_sha256") == plan["corpus_sha256"]
              and request.get("sentences_sha256") == plan["sentences_sha256"]
              and request.get("reviewed_input_sha256") == plan["reviewed_input_sha256"]
              and request.get("recognizer_sha256") == c.sha((ROOT / "asr-audit.py").read_bytes()),
              "audit_reviewed_source_or_recognizer_changed")
    c.require(request.get("model_names") == ["small", "turbo"]
              and request.get("model_pins") == recognizer.MODELS
              and request.get("runtime") == RUNTIME and request.get("settings") == SETTINGS
              and all(request.get(key) is False for key in ("synthesize", "publish_audio", "deploy", "automatic_approval"))
              and request.get("japanese_reading_matches_require_review") is True,
              "audit_recognition_contract_changed")
    source, source_jobs, eligible, shards = phase_sources(plan, jobs, delta, request.get("phase"), original)
    selected = request.get("selected_shards")
    c.require(request.get("source_corpus_sha256") == source and request.get("shards") == shards
              and request.get("eligible_clips") == len(eligible)
              and isinstance(selected, list) and selected and len(selected) == len(set(selected))
              and all(type(shard) is int and 0 <= shard < shards for shard in selected)
              and type(request.get("max_parallel")) is int and 1 <= request["max_parallel"] <= 40
              and request.get("base_release_id") == c.BASE_RELEASE_ID
              and request.get("base_staging_tag") == c.BASE_TAG
              and request.get("delta_staging_tag") == "chagok-bora-365-48k-v2-staging-20261130",
              "audit_phase_or_shards_mismatch")
    return c.sha(raw), request, source_jobs, eligible


def selected_jobs(source_jobs, eligible, shard, shards):
    # Select by the ORIGINAL source shard first. Resharding the filtered subset
    # would make each runner fetch unrelated checkpoint archives.
    selected = storage.chosen_jobs(source_jobs, shard, shards)
    return {ident: eligible[ident] for ident in selected if ident in eligible}


def plan_workflow(request_path, data_dir):
    _, request, source_jobs, eligible = validated_request(request_path, data_dir)
    selected = request["selected_shards"]
    sizes = {shard: len(selected_jobs(source_jobs, eligible, shard, request["shards"])) for shard in selected}
    # Zero-item shards do not need to load either recognition model.
    matrix = [shard for shard in selected if sizes[shard]]
    c.require(bool(matrix), "audit_no_selected_work")
    output = dict(matrix=json.dumps(matrix, separators=(",", ":")), phase=request["phase"],
                  max_parallel=request["max_parallel"], model_names=",".join(request["model_names"]),
                  shards=request["shards"], expected=sum(sizes.values()))
    with open(os.environ["GITHUB_OUTPUT"], "a") as handle:
        for key, value in output.items():
            handle.write(f"{key}={value}\n")
    return dict(status="actual_mp3_audit_planned", **output, smallest_shard=min(sizes[s] for s in matrix),
                largest_shard=max(sizes.values()), automatic_approval=False)


def prepare(request_path, data_dir, shard, clips_dir, output_dir, repo):
    request_sha, request, source_jobs, eligible = validated_request(request_path, data_dir)
    c.require(shard in request["selected_shards"], "unrequested_audit_shard")
    jobs = selected_jobs(source_jobs, eligible, shard, request["shards"])
    c.require(bool(jobs), "audit_shard_has_no_current_clips")
    output = Path(output_dir)
    c.require(not output.is_symlink(), "audit_output_symlink")
    output.mkdir(parents=True, exist_ok=True)
    api = storage.GitHub(repo)
    if request["phase"] == "reuse":
        _, pins = c.read_json(ROOT / "bake-existing-checkpoints.json")
        c.require(pins.get("repository") == repo and pins.get("release_id") == c.BASE_RELEASE_ID
                  and pins.get("corpus_sha256") == c.BASE_CORPUS_SHA and pins.get("shards") == 80,
                  "original_checkpoint_inventory_mismatch")
        release, assets = {"id": c.BASE_RELEASE_ID}, pins["assets"]
    else:
        release = api.release(request["delta_staging_tag"])
        c.require(release.get("draft") is True, "delta_checkpoint_not_draft")
        assets = None
    state = storage.restore(api, release, request["source_corpus_sha256"], source_jobs,
                            clips_dir, shard, request["shards"], assets)
    c.require(set(state["published_ids"]) == set(storage.chosen_jobs(source_jobs, shard, request["shards"])),
              "audit_checkpoint_shard_incomplete")
    inventory = []
    for ident, job in sorted(jobs.items()):
        pair = storage.ready_pair(clips_dir, job)
        c.require(pair is not None, "audit_verified_clip_missing")
        inventory.append(dict(id=ident, language=job["lang"], mp3_sha256=c.sha(pair[1]),
                              mp3_bytes=len(pair[1]), receipt_sha256=c.sha(pair[0])))
    jobs_sha = c.write_json(output / "jobs.json", [jobs[key] for key in sorted(jobs)])
    report = dict(schema=PREPARED_SCHEMA, complete=True, request_id=request["request_id"],
                  request_sha256=request_sha, phase=request["phase"], version=c.VERSION,
                  workflow_source_commit=os.environ.get("GITHUB_SHA"), workflow_run_id=os.environ.get("GITHUB_RUN_ID"),
                  corpus_sha256=request["corpus_sha256"], source_corpus_sha256=request["source_corpus_sha256"],
                  shard=shard, shards=request["shards"], expected=len(jobs), jobs_sha256=jobs_sha,
                  recognizer_sha256=request["recognizer_sha256"], model_names=request["model_names"],
                  model_pins=request["model_pins"], runtime=RUNTIME, settings=SETTINGS,
                  clips=inventory, automatic_approval=False)
    c.write_json(output / "prepared.json", report)
    return {key: value for key, value in report.items() if key not in ("clips", "model_pins")}


def validate_result(row, job, pin, prepared):
    ident, lang = job["id"], job["lang"]
    c.require(row.get("id") == ident and row.get("source_sha256") == ident
              and row.get("source") == job["text"] and row.get("language") == lang
              and row.get("mp3_sha256") == pin["mp3_sha256"] and row.get("prompt_used") is False
              and row.get("status") in STATUS, "asr_result_source_or_status_invalid")
    attempts = row.get("attempts")
    names = prepared["model_names"]
    c.require(isinstance(attempts, list) and 1 <= len(attempts) <= len(names), "asr_attempt_count_invalid")
    for index, attempt in enumerate(attempts):
        name = names[index]
        c.require(attempt.get("model") == name and attempt.get("revision") == prepared["model_pins"][name]["revision"]
                  and isinstance(attempt.get("text"), str) and len(attempt["text"]) <= 10000
                  and type(attempt.get("exact_normalized")) is bool and type(attempt.get("same_reading")) is bool
                  and type(attempt.get("character_errors")) is int and attempt["character_errors"] >= 0
                  and type(attempt.get("cer")) in (int, float) and math.isfinite(attempt["cer"])
                  and attempt["cer"] >= 0, "asr_attempt_contract_invalid")
        c.require(attempt["exact_normalized"]
                  == (recognizer.normalized(job["text"]) == recognizer.normalized(attempt["text"])),
                  "asr_exact_flag_disagrees_with_transcript")
    if row["status"] == "matched":
        c.require(attempts[-1]["exact_normalized"] is True, "asr_exact_status_inconsistent")
    if row["status"] == "matched_japanese_reading":
        c.require(lang == "ja" and attempts[-1]["same_reading"] is True,
                  "asr_reading_status_inconsistent")
    result = dict(row, reported_status=row["status"], automatic_approval=False)
    if row["status"] == "matched_japanese_reading":
        result.update(status="review_required", review_reason="Japanese reading equivalence needs separate context review")
    return result


def seal(prepared_path, jobs_path, results_dir, clips_dir):
    prepared_raw, prepared = c.read_json(prepared_path)
    jobs_raw, jobs = c.read_json(jobs_path)
    c.require(prepared.get("schema") == PREPARED_SCHEMA and prepared.get("complete") is True
              and c.sha(jobs_raw) == prepared.get("jobs_sha256")
              and prepared.get("recognizer_sha256") == c.sha((ROOT / "asr-audit.py").read_bytes()),
              "asr_preparation_or_recognizer_changed")
    expected = {job["id"]: job for job in jobs}
    pins = {pin["id"]: pin for pin in prepared["clips"]}
    c.require(len(expected) == len(jobs) == prepared["expected"] and set(expected) == set(pins),
              "asr_prepared_coverage_invalid")
    directory = Path(results_dir)
    directory.mkdir(parents=True, exist_ok=True)
    rows, invalid = [], []
    files = sorted(directory.glob("*.asr.json"))
    for path in files:
        ident = path.name.removesuffix(".asr.json")
        try:
            c.require(ident in expected, "asr_unexpected_result")
            _, row = c.read_json(path)
            pair = storage.ready_pair(clips_dir, expected[ident])
            c.require(pair is not None and c.sha(pair[1]) == pins[ident]["mp3_sha256"]
                      and c.sha(pair[0]) == pins[ident]["receipt_sha256"], "asr_input_changed_during_recognition")
            rows.append(validate_result(row, expected[ident], pins[ident], prepared))
        except (ValueError, TypeError, KeyError, OSError) as error:
            invalid.append(dict(id=ident, reason=str(error) if isinstance(error, ValueError) else type(error).__name__))
    present = {row["id"] for row in rows}
    report = dict(schema=SEALED_SCHEMA, version=c.VERSION, request_id=prepared["request_id"],
                  workflow_source_commit=prepared.get("workflow_source_commit"), workflow_run_id=prepared.get("workflow_run_id"),
                  request_sha256=prepared["request_sha256"], prepared_sha256=c.sha(prepared_raw),
                  corpus_sha256=prepared["corpus_sha256"], source_corpus_sha256=prepared["source_corpus_sha256"],
                  phase=prepared["phase"], shard=prepared["shard"], shards=prepared["shards"],
                  expected=len(expected), checked=len(rows), complete=present == set(expected) and not invalid,
                  statuses=dict(collections.Counter(row["status"] for row in rows)),
                  reported_statuses=dict(collections.Counter(row["reported_status"] for row in rows)),
                  languages=dict(collections.Counter(row["language"] for row in rows)),
                  model_names=prepared["model_names"], model_pins=prepared["model_pins"],
                  recognizer_sha256=prepared["recognizer_sha256"], runtime=RUNTIME, settings=SETTINGS,
                  prompt_used=False, automatic_approval=False, publication_allowed=False,
                  pending_ids=sorted(set(expected) - present), invalid_results=invalid, results=rows)
    c.write_json(directory / "sealed-summary.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("request")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--phase", required=True, choices=("reuse", "delta"))
    p.add_argument("--output", required=True)
    p.add_argument("--max-parallel", type=int, default=40)
    p.add_argument("--attempt", type=int, default=1)
    p.add_argument("--selected-shards")
    p.add_argument("--old-sentences", help="Pinned v1 sentences for local preparation without copying corpus.gz")
    for command in ("plan", "prepare"):
        p = commands.add_parser(command)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--request", required=True)
        if command == "prepare":
            p.add_argument("--shard", type=int, required=True)
            p.add_argument("--clips-dir", required=True)
            p.add_argument("--output-dir", required=True)
            p.add_argument("--repo", required=True)
    p = commands.add_parser("seal")
    for name in ("prepared", "jobs", "results-dir", "clips-dir"):
        p.add_argument("--" + name, required=True)
    args = parser.parse_args()
    if args.command == "request":
        selected = [int(value) for value in args.selected_shards.split(",")] if args.selected_shards else None
        result = make_request(args.data_dir, args.phase, args.output, args.max_parallel,
                              selected, args.attempt, args.old_sentences)
    elif args.command == "plan":
        result = plan_workflow(args.request, args.data_dir)
    elif args.command == "prepare":
        result = prepare(args.request, args.data_dir, args.shard, args.clips_dir, args.output_dir, args.repo)
    else:
        result = seal(args.prepared, args.jobs, args.results_dir, args.clips_dir)
    print(json.dumps({key: value for key, value in result.items() if key not in ("results", "model_pins")},
                     ensure_ascii=False), flush=True)
    if args.command == "seal" and not result["complete"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
