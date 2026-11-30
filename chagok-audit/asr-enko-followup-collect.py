"""Collect authenticated, hash-bound English/Korean follow-up evidence, without approval.

Only GET operations are used. Exact downloaded artifacts may instead be supplied
in the existing chagok-downloaded-asr-evidence/v1 cache format. The artifacts do
not contain MP3 payloads: the pinned runner checked those bytes before and after
recognition; this collector authenticates that evidence and all selected hashes.
"""
from __future__ import annotations
import argparse
import collections
import importlib
import io
import json
from pathlib import Path
import re
import tempfile
import zipfile

f = importlib.import_module("asr-enko-followup")
c = f.c
cached = importlib.import_module("asr-collect")
REQUEST_SCHEMA = "chagok-enko-followup-collection-request/v1"
SCHEMA = "chagok-enko-followup-collection/v1"
WORKFLOW = ".github/workflows/chagok-enko-followup.yml"
MAX_ARCHIVE = 32 * 1024 * 1024


pure = importlib.import_module("asr-ja-followup-collect")
strict, no_approval, comparable = pure.strict, pure.no_approval, pure.comparable


def validate_checkpoint_refs(refs, cases, plan, original, delta):
    """Bind the runner's restored archives to the selected source partitions."""
    positions = {"reuse": {ident: i % c.BASE_SHARDS for i, ident in enumerate(sorted(original))},
                 "delta": {ident: i % plan["shards"] for i, ident in enumerate(sorted(delta))}}
    wanted = {(case["phase"], positions[case["phase"]][case["id"]]) for case in cases}
    c.require(isinstance(refs, list) and 0 < len(refs) <= 1000, "enko_collect_checkpoint_refs")
    original_assets = {asset["id"]: asset for asset in f.base.checkpoint_pins()[1]["assets"]}
    seen, covered, delta_release_ids = set(), set(), set()
    for ref in refs:
        phase = ref.get("phase")
        c.require(phase in ("reuse", "delta"), "enko_collect_checkpoint_phase")
        source = c.BASE_CORPUS_SHA if phase == "reuse" else plan["delta_corpus_sha256"]
        count = c.BASE_SHARDS if phase == "reuse" else plan["shards"]
        match = f.storage.ASSET_RE.fullmatch(ref.get("name", ""))
        c.require(match is not None and match[1] == source[:16] and int(match[3]) == count
                  and (phase, int(match[2])) in wanted and ref.get("source_corpus_sha256") == source
                  and ref.get("sha256") == match[5]
                  and type(ref.get("asset_id")) is int and ref["asset_id"] > 0 and ref["asset_id"] not in seen
                  and type(ref.get("release_id")) is int and ref["release_id"] > 0
                  and type(ref.get("bytes")) is int and 0 < ref["bytes"] <= f.storage.MAX_ASSET_BYTES,
                  "enko_collect_checkpoint_source_or_hash")
        if phase == "reuse":
            pin = original_assets.get(ref["asset_id"], {})
            c.require(ref["release_id"] == c.BASE_RELEASE_ID and ref["name"] == pin.get("name")
                      and "sha256:" + ref["sha256"] == pin.get("digest") and ref["bytes"] == pin.get("size"),
                      "enko_collect_original_checkpoint_changed")
        else:
            delta_release_ids.add(ref["release_id"])
        seen.add(ref["asset_id"]); covered.add((phase, int(match[2])))
    c.require(covered == wanted and len(delta_release_ids) <= 1, "enko_collect_checkpoint_coverage")


def validate_summary(summary, raw_rows, specs, jobs, prepared_raw, prepared):
    """Only the durable summary's rows may enter the report; raw orphans cannot."""
    no_approval(summary)
    prepared_sha = c.sha(prepared_raw)
    identity = ("version", "request_sha256", "workflow_source_commit", "workflow_run_id", "corpus_sha256",
                "sentences_sha256", "shard", "shards", "language", "model", "runtime", "settings")
    allowed = set(identity) | set(f.NO_ACTION) | {"schema", "prepared_sha256", "expected", "recorded", "recognized",
        "statuses", "processing_complete", "complete", "pending_ids", "ffmpeg_version", "results"}
    c.require(set(summary) == allowed and summary.get("schema") == f.SUMMARY_SCHEMA
              and summary.get("prepared_sha256") == prepared_sha
              and all(summary.get(key) == prepared.get(key) for key in identity)
              and isinstance(summary.get("ffmpeg_version"), str) and 0 < len(summary["ffmpeg_version"]) <= 300,
              "enko_collect_summary_identity")
    rows = summary.get("results")
    c.require(isinstance(rows, list) and all(isinstance(row, dict) and isinstance(row.get("id"), str) for row in rows),
              "enko_collect_summary_rows")
    keys = [row["id"] for row in rows]
    by_key = {spec["id"]: spec for spec in specs}
    c.require(len(keys) == len(set(keys)) and set(keys) <= set(by_key), "enko_collect_duplicate_or_unrequested_result")
    for row in rows:
        key, spec = row["id"], by_key[row["id"]]
        c.require(raw_rows.get(key) == row, "enko_collect_summary_raw_result_changed")
        expected = f.result_identity(spec, jobs[spec["id"]], prepared_sha, prepared)
        no_approval(row)
        if row.get("status") == "error":
            allowed_row = set(expected) | {"status", "model_executed", "model_invoked", "text", "exact_normalized", "error"}
            error = row.get("error")
            c.require(set(row) == allowed_row and all(row.get(k) == v for k, v in expected.items())
                      and row.get("text") is None and row.get("exact_normalized") is None
                      and type(row.get("model_invoked")) is bool
                      and row.get("model_executed") is (None if row["model_invoked"] else False)
                      and isinstance(error, dict) and set(error) in ({"type", "code"}, {"type", "code", "returncode"})
                      and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{0,100}", error.get("type", ""))
                      and re.fullmatch(r"[a-z0-9_:.-]{1,240}", error.get("code", ""))
                      and ("returncode" not in error or type(error["returncode"]) is int), "enko_collect_error_row_invalid")
        else:
            f.valid_result(row, expected)
            allowed_row = set(expected) | {"decoded_samples", "decoded_pcm_sha256", "decoded_seconds", "ffmpeg_version",
                                           "status", "model_executed", "text", "exact_normalized"}
            if row["status"] == "deferred_over_30_seconds":
                allowed_row.add("reason")
                c.require(isinstance(row.get("reason"), str) and 0 < len(row["reason"]) <= 1000, "enko_collect_deferral_reason")
            c.require(set(row) == allowed_row and row.get("ffmpeg_version") == summary["ffmpeg_version"]
                      and row.get("decoded_seconds") == row["decoded_samples"] / f.SETTINGS["pcm_sample_rate"],
                      "enko_collect_result_fields")
    statuses = dict(collections.Counter(row["status"] for row in rows))
    pending = [spec["id"] for spec in specs if spec["id"] not in set(keys)]
    recognized = statuses.get("transcribed", 0)
    c.require(all(type(summary.get(key)) is int for key in ("expected", "recorded", "recognized"))
              and summary["expected"] == len(specs) and summary["recorded"] == len(rows)
              and summary["recognized"] == recognized and summary.get("statuses") == statuses
              and summary.get("pending_ids") == pending
              and summary.get("processing_complete") is (len(rows) == len(specs))
              and summary.get("complete") is (recognized == len(specs)), "enko_collect_summary_coverage")
    return rows


def validate_archive(raw, followup_path, data_dir, context, run_id, commit, shard):
    request_sha, request, plan, jobs, delta, original, groups = context
    c.require(0 <= shard < len(groups), "enko_collect_unrequested_shard")
    expected_specs = groups[shard]
    allowed_files = {"request.json", "prepared.json", "inputs.json", "results/summary.json"}
    allowed_files.update("results/" + spec["id"] + ".sensevoice.json" for spec in expected_specs)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        members = archive.infolist()
        c.require(0 < len(members) <= 1100 and sum(info.file_size for info in members) <= MAX_ARCHIVE,
                  "enko_collect_archive_expansion")
        c.require(all(info.is_dir() or info.filename in allowed_files for info in members), "enko_collect_unexpected_member")
    with tempfile.TemporaryDirectory(prefix="enko-collected-") as name:
        root = f.base.io.safe_extract(raw, Path(name) / "evidence")
        documents = {str(path.relative_to(root)): strict(path)[1] for path in root.rglob("*.json")}
        embedded_request, _ = strict(root / "request.json")
        c.require(c.sha(embedded_request) == request_sha, "enko_collect_embedded_request_changed")
        prepared_raw, prepared, specs, checked_jobs = f.prepared_inputs(followup_path, data_dir, root)
        c.require(prepared.get("shard") == shard and prepared.get("version") == c.VERSION
                  and prepared.get("workflow_source_commit") == commit and str(prepared.get("workflow_run_id")) == str(run_id)
                  and prepared.get("request_id") == request["request_id"], "enko_collect_prepared_run_or_inputs")
        validate_checkpoint_refs(prepared.get("checkpoint_archives"), groups[shard], plan, original, delta)
        for actual, wanted in zip(specs, expected_specs):
            c.require(set(actual) == set(wanted) | {"mp3_bytes", "tts_model_asset_manifest_sha256"},
                      "enko_collect_unexpected_input_fields")
            job = checked_jobs[actual["id"]]
            recipe = f.renderer.recipe_for(job["language"], job)
            c.require(actual["recipe_sha256"] == c.recipe_digest(recipe), "enko_collect_synthesis_recipe_changed")
        raw_rows = {key.removeprefix("results/").removesuffix(".sensevoice.json"): value
                    for key, value in documents.items() if key.endswith(".sensevoice.json")}
        summary = documents.get("results/summary.json")
        rows = validate_summary(summary, raw_rows, specs, jobs, prepared_raw, prepared) if summary is not None else []
        accepted_keys = {row["id"] for row in rows}
        metadata = dict(shard=shard, language=prepared["language"], expected=len(specs), recorded=len(rows),
                        phases=dict(collections.Counter(spec["phase"] for spec in specs)), prepared_sha256=c.sha(prepared_raw),
                        inputs_sha256=prepared["inputs_sha256"],
                        summary_sha256=c.sha((root / "results/summary.json").read_bytes()) if summary is not None else None,
                        missing_summary=summary is None, unsealed_raw_ids=sorted(set(raw_rows) - accepted_keys),
                        ffmpeg_version=summary["ffmpeg_version"] if summary is not None else None)
        return rows, metadata, {spec["id"]: spec for spec in specs}


def collect(data_dir, followup_path, request_path, output_dir, cache_path=None):
    context = f.validated_request(followup_path, data_dir)
    c.require(f.NO_ACTION == pure.f.NO_ACTION, "enko_collect_shared_evidence_flags_changed")
    request_sha, followup, plan, jobs, delta, original, groups = context
    collection_raw, request = strict(request_path)
    c.require(request.get("schema") == REQUEST_SCHEMA and request.get("repository") == f.REPOSITORY
              and request.get("request_sha256") == request_sha and type(request.get("require_complete", False)) is bool,
              "enko_collect_request_contract")
    selected_runs = request.get("runs")
    c.require(isinstance(selected_runs, list) and 0 < len(selected_runs) <= 20, "enko_collect_runs_invalid")
    run_ids = []
    for selected in selected_runs:
        c.require(type(selected.get("run_id")) is int and selected["run_id"] > 0
                  and re.fullmatch(r"[a-f0-9]{40}", selected.get("source_commit", "")), "enko_collect_run_pin_required")
        run_ids.append(selected["run_id"])
    c.require(len(run_ids) == len(set(run_ids)), "enko_collect_duplicate_run")
    cache_raw = strict(cache_path)[0] if cache_path else None
    api = cached.CachedEvidence(cache_path) if cache_path else f.storage.GitHub(f.REPOSITORY)
    wanted = {spec["id"]: spec for group in groups for spec in group}
    rows, references, specs_by_key, evidence, attempt_errors, seen_assets = {}, {}, {}, [], [], set()
    for selected in selected_runs:
        run_id, commit = selected["run_id"], selected["source_commit"]
        run = api.request("GET", f"/repos/{f.REPOSITORY}/actions/runs/{run_id}")
        c.require(run.get("id") == run_id and run.get("head_sha") == commit
                  and run.get("repository", {}).get("full_name", "").lower() == f.REPOSITORY.lower()
                  # GitHub can report queued again after the completed smoke
                  # shard while the remaining matrix waits for runner slots.
                  # Accept only individually sealed artifacts below; a queued
                  # run itself supplies no missing results or approval.
                  and run.get("path") == WORKFLOW and run.get("status") in ("queued", "in_progress", "completed"),
                  "enko_collect_run_identity")
        assets = []
        for page in range(1, 5):
            part = api.request("GET", f"/repos/{f.REPOSITORY}/actions/runs/{run_id}/artifacts?per_page=100&page={page}")["artifacts"]
            c.require(isinstance(part, list) and len(part) <= 100, "enko_collect_artifact_page")
            assets.extend(part)
            if len(part) < 100:
                break
        c.require(len(assets) <= 300, "enko_collect_too_many_artifacts")
        for asset in assets:
            match = re.fullmatch(r"chagok-enko-followup-s(\d+)-" + str(run_id), asset.get("name", ""))
            if not match:
                continue
            ident, size = asset.get("id"), asset.get("size_in_bytes")
            c.require(type(ident) is int and ident > 0 and ident not in seen_assets
                      and asset.get("expired") is False and type(size) is int and 0 < size <= MAX_ARCHIVE
                      and asset.get("workflow_run", {}).get("id") == run_id
                      and asset["workflow_run"].get("head_sha") == commit
                      and re.fullmatch(r"sha256:[a-f0-9]{64}", asset.get("digest", "")), "enko_collect_artifact_identity")
            seen_assets.add(ident)
            raw = api.request("GET", f"/repos/{f.REPOSITORY}/actions/artifacts/{ident}/zip", binary=True)
            c.require(len(raw) == size and "sha256:" + c.sha(raw) == asset["digest"], "enko_collect_artifact_hash_or_bytes")
            received, meta, input_specs = validate_archive(raw, followup_path, data_dir, context, run_id, commit, int(match[1]))
            evidence.append(dict(meta, artifact_id=ident, artifact_name=asset["name"], artifact_sha256=c.sha(raw),
                                 artifact_bytes=len(raw), run_id=run_id, source_commit=commit, workflow_path=WORKFLOW,
                                 run_status=run["status"], run_conclusion=run.get("conclusion")))
            for row in received:
                key = row["id"]
                c.require(key not in specs_by_key or specs_by_key[key] == input_specs[key],
                          "enko_collect_conflicting_prepared_inputs")
                if row["status"] == "error":
                    attempt_errors.append(dict(id=row["id"], artifact_id=ident, error=row["error"]))
                if key not in rows or rows[key]["status"] == "error":
                    rows[key] = row
                    specs_by_key[key] = input_specs[key]
                    references[key] = [ident]
                elif row["status"] != "error":
                    c.require(comparable(rows[key]) == comparable(row), "enko_collect_contradictory_duplicate_evidence")
                    references[key].append(ident)
    c.require(strict(request_path)[0] == collection_raw
              and (not cache_path or strict(cache_path)[0] == cache_raw), "enko_collect_metadata_changed_during_read")
    missing = sorted(set(wanted) - set(rows))
    ordered = [dict(rows[key], evidence_artifact_ids=references[key], mp3_bytes=specs_by_key[key]["mp3_bytes"],
                    tts_model_asset_manifest_sha256=specs_by_key[key]["tts_model_asset_manifest_sha256"])
               for key in sorted(rows)]
    statuses = dict(collections.Counter(row["status"] for row in ordered))
    recognized = statuses.get("transcribed", 0)
    report = dict(schema=SCHEMA, version=c.VERSION, request_id=followup["request_id"], repository=f.REPOSITORY,
        request_sha256=request_sha, collection_request_sha256=c.sha(collection_raw),
        collector_sha256=c.sha(Path(__file__).read_bytes()), collection_helpers_sha256=c.sha(Path(pure.__file__).read_bytes()),
        script_sha256=followup["script_sha256"], pure_helper_sha256=followup["pure_helper_sha256"],
        cached_metadata_sha256=c.sha(cache_raw) if cache_raw is not None else None,
        corpus_sha256=followup["corpus_sha256"], sentences_sha256=followup["sentences_sha256"],
        expected_cases=len(followup["cases"]), expected=len(wanted), recorded=len(rows), recognized=recognized,
        expected_shards=len(groups), received_shards=len({item["shard"] for item in evidence}),
        complete=recognized == len(wanted), processing_complete=not missing, statuses=statuses,
        languages=dict(collections.Counter(row["language"] for row in ordered)),
        phases=dict(collections.Counter(row["phase"] for row in ordered)),
        normalized_exact=sum(row.get("exact_normalized") is True for row in ordered),
        normalized_different=sum(row.get("exact_normalized") is False for row in ordered),
        missing_ids=missing,
        error_ids=[row["id"] for row in ordered if row["status"] == "error"],
        deferred_ids=[row["id"] for row in ordered if row["status"] == "deferred_over_30_seconds"],
        model=f.MODEL, runtime=f.RUNTIME, runtime_wheel_sha256=f.WHEELS, settings=f.SETTINGS,
        review_required=True, manual_listening_claimed=False, audio_payloads_rechecked_by_collector=False,
        verification_boundary="Pinned runner verified actual MP3/receipt bytes; collector authenticated artifacts and all selected hashes.",
        results=ordered, artifacts=evidence, attempt_errors=attempt_errors, **f.NO_ACTION)
    output = Path(output_dir)
    c.require(not output.is_symlink(), "enko_collect_output_symlink")
    c.write_json(output / "summary.json", report)
    counts = {key: report[key] for key in ("schema", "expected", "recorded", "recognized", "normalized_exact",
              "normalized_different", "received_shards", "expected_shards", "complete", "processing_complete", "statuses")}
    counts.update(missing=len(missing), errors=len(report["error_ids"]), deferred=len(report["deferred_ids"]))
    print(json.dumps(counts, ensure_ascii=False))
    c.require(not request.get("require_complete") or report["complete"], "enko_collect_requested_complete_evidence_missing")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data-dir", "followup-request", "request", "output-dir"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--cached-evidence")
    args = parser.parse_args()
    collect(args.data_dir, args.followup_request, args.request, args.output_dir, args.cached_evidence)


if __name__ == "__main__":
    main()
