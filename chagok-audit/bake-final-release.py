"""Prepare reviewable final assets, then publish their exact bytes by a separate request.

Existing day MP3s remain byte-identical unless an explicitly approved sentence
repair affects that day/profile. Rebuilt days use original sentence MP3s, never
an already assembled lossy track. No synthesis, recognition, or Worker code is
loaded here. The immutable original renderer and corpus checks remain active.
"""
from __future__ import annotations
import argparse
import copy
from concurrent.futures import ProcessPoolExecutor
import gzip
import importlib
import json
import os
from pathlib import Path
import re
import shutil
from types import SimpleNamespace
import zipfile

c = importlib.import_module("bake-common")
io = importlib.import_module("bake-final-io")
index = importlib.import_module("build-reviewed-index")
pack = importlib.import_module("bake-finalize")
assembly = importlib.import_module("bake-assemble")
from publish_batches import GitHub
from finalize_release import COMMIT, MAX_BUNDLE, file_hash, same_remote

REQUEST_SCHEMA = "chagok-bora-final-request/v1"
PREPARED_SCHEMA = "chagok-bora-final-prepared/v1"
MANIFEST = "final-prepared.json"
INDEX = "site-index.json"
REPOSITORY = "quddnr0107-lgtm/korean-voice"
STAGING = "chagok-bora-365-48k-v2-staging-20261130"
SOURCE_MEANING = "Commit that verified the prepared base, assembled any approved repairs, and packaged these final assets; not the original synthesis commit."


def request(path, data_dir, mode=None):
    raw, value = c.read_json(path)
    index.parse_json(raw)
    plan_sha, plan, jobs, delta, table = c.verify_plan(data_dir)
    c.require(value.get("schema") == REQUEST_SCHEMA and value.get("version") == c.VERSION
              and value.get("repository") == REPOSITORY and value.get("plan_sha256") == plan_sha
              and value.get("reviewed_input_sha256") == plan["reviewed_input_sha256"]
              and value.get("renderer_sha256") == c.BASE_RENDERER_SHA
              and COMMIT.fullmatch(value.get("asset_anchor", ""))
              and value.get("mode") in ("prepare", "publish")
              and (mode is None or value["mode"] == mode), "final_request_scope_invalid")
    if value["mode"] == "prepare":
        c.require(value.get("publication_approved") is False
                  and value.get("staging_tag") == STAGING and "overlay" in value,
                  "prepare_must_not_authorize_publication")
        base = value.get("base", {})
        io.artifact_spec(base.get("artifact"))
        c.require(all(c.HASH.fullmatch(base.get(key, "")) for key in
                      ("summary_sha256", "inventory_sha256"))
                  and COMMIT.fullmatch(base.get("summary_source_commit", "")), "base_preparation_pins_required")
        c.require(isinstance(value.get("qa"), dict)
                  and c.HASH.fullmatch(value["qa"].get("sha256", "")), "complete_qa_pin_required")
        overlay = value["overlay"]
        if overlay is not None:
            c.require(isinstance(overlay, dict) and overlay.get("kind") in ("approved", "candidates")
                      and c.HASH.fullmatch(overlay.get("sha256", "")), "approved_overlay_pin_required")
            io.artifact_spec(overlay.get("artifact"))
    else:
        approval = value.get("approval", {})
        c.require(value.get("publication_approved") is True
                  and approval.get("decision") == "publish" and approval.get("reviewer") == "assistant"
                  and isinstance(approval.get("reason"), str) and bool(approval["reason"].strip()),
                  "explicit_final_publication_request_required")
        final = value.get("final", {})
        io.artifact_spec(final.get("artifact"))
        c.require(all(c.HASH.fullmatch(final.get(key, "")) for key in
                      ("manifest_sha256", "summary_sha256", "index_sha256", "qa_sha256", "inventory_sha256"))
                  and COMMIT.fullmatch(final.get("final_assembly_commit", ""))
                  and final["artifact"]["head_sha"] == final["final_assembly_commit"]
                  and isinstance(final.get("assets"), list) and len(final["assets"]) == 9,
                  "final_reviewed_output_pins_required")
    return c.sha(raw), value, plan, jobs, delta, table


def exact_hash(path, digest):
    path = c.regular(Path(path), MAX_BUNDLE)
    c.require(c.HASH.fullmatch(digest or "") and file_hash(path) == digest, "pinned_file_hash_mismatch:" + path.name)
    return path


def inventory(value, plan, jobs, *, baseline=False):
    c.require(value.get("schema") == "chagok-bora-v2-restored/v1" and value.get("complete") is True
              and value.get("corpus_sha256") == plan["corpus_sha256"]
              and value.get("delta_corpus_sha256") == plan["delta_corpus_sha256"]
              and value.get("base_corpus_sha256") == c.BASE_CORPUS_SHA
              and value.get("base_release_id") == c.BASE_RELEASE_ID
              and value.get("staging_tag") == STAGING and value.get("byte_and_recipe_verification") is True,
              "final_clip_inventory_contract")
    rows = value.get("clips", [])
    c.require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), "final_clip_inventory_rows")
    by_id = {row.get("id"): row for row in rows}
    c.require(len(by_id) == len(rows) == len(jobs) == value.get("unique_clips") and set(by_id) == set(jobs),
              "final_clip_inventory_coverage")
    for row in rows:
        c.require(row.get("origin") in ("v1_reused", "v2_new", "reviewed_repair")
                  and type(row.get("mp3_bytes")) is int and row["mp3_bytes"] > 0
                  and all(c.HASH.fullmatch(row.get(key, "")) for key in ("mp3_sha256", "receipt_sha256")),
                  "final_clip_inventory_payload_invalid")
    reused = sum(row["origin"] == "v1_reused" for row in rows)
    c.require(value.get("reused_clips") == reused and value.get("new_clips") == len(jobs) - reused,
              "final_clip_inventory_totals")
    if baseline:
        c.require(not value.get("repair_overlay_sha256") and not value.get("repaired_clips")
                  and all(row["origin"] != "reviewed_repair" for row in rows)
                  and reused == plan["reuse_candidates"] and value["new_clips"] == plan["new_clips"],
                  "original_prepared_inventory_required")
    return by_id


def selected_inventory(base, plan, jobs, entries=None, overlay_sha=None):
    """Project exactly repair-overlay.apply's inventory before fetching all clips.

    Inputs are the verified base inventory and the fully verified approved
    overlay. This lets the QA builder bind its output to the selected MP3s.
    Actual restoration/merge must later produce these same bytes.
    """
    old = inventory(base, plan, jobs, baseline=True)
    if not entries:
        c.require(overlay_sha is None, "empty_overlay_forbidden")
        return copy.deepcopy(base)
    c.require(c.HASH.fullmatch(overlay_sha or "") and set(entries) <= set(old), "selected_overlay_scope")
    rows = []
    for ident, previous in sorted(old.items()):
        row = dict(previous)
        if ident in entries:
            entry = entries[ident]
            c.require(entry["original_mp3_sha256"] == previous["mp3_sha256"]
                      and entry["original_receipt_sha256"] == previous["receipt_sha256"],
                      "repair_original_target_changed")
            row.update(origin="reviewed_repair", baseline_origin=previous["origin"],
                       repair_seed=entry["seed"], repair_overlay_sha256=overlay_sha,
                       mp3_bytes=entry["mp3_bytes"], mp3_sha256=entry["mp3_sha256"],
                       receipt_sha256=entry["receipt_sha256"])
            row.update(importlib.import_module("repair-common").inventory_variant_fields(entry))
        rows.append(row)
    reused = sum(row["origin"] == "v1_reused" for row in rows)
    return dict(base, unique_clips=len(jobs), reused_clips=reused, new_clips=len(jobs) - reused,
                repaired_clips=len(entries), base_reuse_candidates=plan["reuse_candidates"],
                base_new_source_clips=plan["new_clips"], repair_overlay_sha256=overlay_sha,
                spoken_content_verified=False, clips=rows)


def affected_days(table, repaired_ids):
    """Derive routing from the canonical manuscript, not optional job references."""
    affected, seen = set(), set()
    for (day, _), row in table.items():
        for profile, slots in c.SLOTS.items():
            ids = {row["synthesis_key"][slot] for slot in slots} & set(repaired_ids)
            if ids:
                affected.add((day, profile))
                seen.update(ids)
    c.require(seen == set(repaired_ids), "repair_has_no_canonical_day_reference")
    return affected


def fetch(request_path, data_dir, work_dir, checkout):
    digest, value, *_ = request(request_path, data_dir)
    root = Path(work_dir)
    c.require(not root.exists(), "final_work_directory_must_be_new")
    root.mkdir(parents=True)
    api = GitHub(value["repository"])
    if value["mode"] == "publish":
        io.fetch_artifact(api, value["final"]["artifact"], root / "final-artifact")
    else:
        io.fetch_artifact(api, value["base"]["artifact"], root / "base-artifact")
        io.json_input(api, value["qa"], checkout, root / "qa-artifact", root / "spoken-qa.json")
        overlay = value["overlay"]
        if overlay is not None:
            io.fetch_artifact(api, overlay["artifact"], root / "overlay-artifact")
            if overlay["kind"] == "candidates":
                for key in ("request", "review"):
                    io.json_input(api, overlay[key], checkout, root / ("repair-" + key + "-artifact"),
                                  root / ("repair-" + key + ".json"))
    c.write_json(root / "fetch-receipt.json", dict(schema="chagok-bora-final-inputs/v1", request_sha256=digest,
                                                   mode=value["mode"], authenticated_artifact_pins=True))
    return dict(status="final_inputs_fetched", mode=value["mode"], request_sha256=digest)


def fetched(request_path, data_dir, work_dir, mode):
    result = request(request_path, data_dir, mode)
    _, receipt = c.read_json(Path(work_dir) / "fetch-receipt.json")
    c.require(receipt.get("schema") == "chagok-bora-final-inputs/v1"
              and receipt.get("request_sha256") == result[0] and receipt.get("mode") == mode
              and receipt.get("authenticated_artifact_pins") is True, "final_inputs_request_changed")
    return result


def restore(request_path, data_dir, work_dir, old_corpus):
    _, value, *_ = fetched(request_path, data_dir, work_dir, "prepare")
    c.require(value["overlay"] is not None, "restore_needed_only_for_repairs")
    root = Path(work_dir)
    result = importlib.import_module("bake-restore").run(
        data_dir, value["repository"], STAGING, root / "restore-cache", root / "base-clips", old_corpus)
    exact_hash(root / "base-clips" / "bake-restored.json", value["base"]["inventory_sha256"])
    return result


def materialize_overlay(value, work_dir, data_dir):
    spec = value["overlay"]
    if spec is None:
        return None, None, {}
    root = Path(work_dir)
    if spec["kind"] == "approved":
        directory = io.unique_file(root / "overlay-artifact", "repair-overlay.json").parent
    else:
        candidates = io.unique_file(root / "overlay-artifact", "repair-audit.json").parent
        directory = root / "approved-overlay"
        importlib.import_module("repair-overlay").approve(
            root / "repair-request.json", data_dir, candidates, root / "repair-review.json", directory)
    overlay, entries, _ = importlib.import_module("repair-common").load_overlay(directory, spec["sha256"], data_dir)
    return directory, overlay, entries


def extract_days(release_dir, output, manifests):
    output.mkdir(parents=True, exist_ok=False)
    for profile, manifest in manifests.items():
        bundle = Path(release_dir) / f"chagok-bora-{profile}-365days-48k.zip"
        with zipfile.ZipFile(bundle) as archive:
            for track in manifest["tracks"]:
                raw = archive.read(track["file"])
                c.require(len(raw) == track["bytes"] and c.sha(raw) == track["sha256"], "base_day_changed_after_validation")
                c.atomic(output / track["file"], raw)


def rebuild_day(task):
    rows, jobs, clips, output, profiles, entries = task
    reader = importlib.import_module("repair-assemble").OverlayPCM(entries) if entries else None
    cache = {}  # Shared by this day's profiles, never by concurrent processes.
    return rows[0]["day"], {profile: assembly.assemble_day(
        rows, jobs, clips, output, profile, cache, clip_reader=reader) for profile in profiles}


def rebuild_days(manifests, table, jobs, clips, output, affected, entries, overlay_sha, workers=None):
    workers = min(4, os.cpu_count() or 1) if workers is None else workers
    c.require(type(workers) is int and 1 <= workers <= 4, "final_rebuild_workers_invalid")
    tasks = []
    for day in sorted({day for day, _ in affected}):
        rows = [table[(day, level)] for level in range(1, c.LEVELS + 1)]
        profiles = tuple(profile for profile in c.PROFILES if (day, profile) in affected)
        ids = {row["synthesis_key"][slot] for row in rows for profile in profiles for slot in c.SLOTS[profile]}
        tasks.append((rows, {ident: jobs[ident] for ident in ids}, clips, output, profiles,
                      {ident: entries[ident] for ident in ids if ident in entries}))
    # exact_seeds changes module globals: independent days must use processes.
    # map preserves input order and propagates failures before manifest writing.
    if len(tasks) > 1 and workers > 1:
        with ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
            rebuilt = list(pool.map(rebuild_day, tasks))
    else:
        rebuilt = list(map(rebuild_day, tasks))
    for day, tracks in rebuilt:
        for profile, track in tracks.items():
            manifests[profile]["tracks"][day - 1] = track
    for profile, manifest in manifests.items():
        if entries:
            manifest.update(repair_overlay_sha256=overlay_sha, repaired_source_clips=len(entries))
        manifest.update(total_audio_bytes=sum(t["bytes"] for t in manifest["tracks"]),
                        total_audio_seconds=sum(t["seconds"] for t in manifest["tracks"]))
        c.write_json(Path(output) / f"chagok-bora-{profile}-cues.json", manifest)


def checked_qa(path, inventory_path, plan, jobs):
    raw, qa = c.read_json(path)
    inventory_raw, _ = c.read_json(inventory_path)
    c.require(qa.get("clip_inventory_sha256") == c.sha(inventory_raw)
              and qa.get("sentences_sha256") == plan["sentences_sha256"], "qa_selected_inventory_hash_required")
    return raw, pack.qa_summary(path, inventory_path, plan, jobs)


def prepare(request_path, data_dir, work_dir, output_dir, source_commit, run_id, workers=None):
    request_sha, value, plan, jobs, _, table = fetched(request_path, data_dir, work_dir, "prepare")
    c.require(COMMIT.fullmatch(source_commit or "") and re.fullmatch(r"[1-9][0-9]*", str(run_id)),
              "actual_final_assembly_identity_required")
    root, output = Path(work_dir), Path(output_dir)
    c.require(not output.exists() and not output.resolve().is_relative_to(root.resolve()), "final_output_must_be_new_and_separate")
    base_summary_path = io.unique_file(root / "base-artifact", pack.SUMMARY)
    exact_hash(base_summary_path, value["base"]["summary_sha256"])
    base_inventory_path = io.unique_file(root / "base-artifact", "bake-restored.json")
    exact_hash(base_inventory_path, value["base"]["inventory_sha256"])
    base_raw, base_summary = c.read_json(base_summary_path)
    base_inv_raw, base_inventory = c.read_json(base_inventory_path)
    inventory(base_inventory, plan, jobs, baseline=True)
    c.require(base_summary.get("source_commit") == value["base"]["summary_source_commit"]
              and base_summary.get("asset_anchor") == value["asset_anchor"]
              and not base_summary.get("repair_overlay_sha256"), "base_summary_provenance_changed")
    # Normalize the artifact's optional enclosing directories into exactly nine
    # known public assets, without copying scripts or unrelated files.
    base_release = root / "base-release"
    base_release.mkdir()
    for name in [pack.SUMMARY] + [f"chagok-bora-{p}-{s}" for p in c.PROFILES for s in ("365days-48k.zip", "cues.json")]:
        shutil.copyfile(io.unique_file(root / "base-artifact", name), base_release / name)
    index.build_index(data_dir, base_release, base_summary["source_commit"])
    manifests = {}
    for profile in c.PROFILES:
        with zipfile.ZipFile(base_release / f"chagok-bora-{profile}-365days-48k.zip") as archive:
            manifests[profile] = index.parse_json(archive.read(f"chagok-bora-{profile}-cues.json"))
    overlay_dir, overlay, entries = materialize_overlay(value, root, data_dir)
    overlay_sha = value["overlay"]["sha256"] if value["overlay"] else None
    selected = selected_inventory(base_inventory, plan, jobs, entries, overlay_sha)
    selected_path = root / "selected-inventory.json"
    c.write_json(selected_path, selected)
    exact_hash(root / "spoken-qa.json", value["qa"]["sha256"])
    qa_raw, qa = checked_qa(root / "spoken-qa.json", selected_path, plan, jobs)
    affected = affected_days(table, entries)
    clips = None
    if entries:
        clips = root / "selected-clips"
        exact_hash(root / "base-clips" / "bake-restored.json", value["base"]["inventory_sha256"])
        importlib.import_module("repair-overlay").apply(data_dir, overlay_dir, overlay_sha, root / "base-clips", clips)
        c.require((clips / "bake-restored.json").read_bytes() == selected_path.read_bytes(),
                  "actual_merged_inventory_differs_from_qa_selection")
    days = root / "selected-days"
    extract_days(base_release, days, manifests)
    rebuild_days(manifests, table, jobs, clips, days, affected, entries, overlay_sha, workers=workers)
    output.mkdir(parents=True)
    release, evidence = output / "release", output / "evidence"
    evidence.mkdir()
    if entries:
        summary, assets = importlib.import_module("repair-finalize").prepare(SimpleNamespace(
            data_dir=data_dir, input_dir=days, output_dir=release, repo=value["repository"],
            asset_anchor=value["asset_anchor"], source_commit=source_commit, qa_report=root / "spoken-qa.json",
            clip_inventory=selected_path, overlay_dir=overlay_dir, overlay_sha256=overlay_sha))
    else:
        summary, assets = pack.prepare(data_dir, days, release, value["repository"], value["asset_anchor"],
                                        source_commit, root / "spoken-qa.json", selected_path)
    provenance = dict(final_assembly_commit=source_commit, final_assembly_run_id=str(run_id),
                      source_commit_meaning=SOURCE_MEANING,
                      base_preparation_commit=value["base"]["artifact"]["head_sha"],
                      base_summary_source_commit=base_summary["source_commit"],
                      base_preparation_run_id=value["base"]["artifact"]["run_id"],
                      base_summary_sha256=value["base"]["summary_sha256"],
                      base_inventory_sha256=value["base"]["inventory_sha256"],
                      day_tracks_rebuilt=len(affected), day_tracks_copied_verbatim=c.DAYS * len(c.PROFILES) - len(affected))
    summary.update(provenance)
    c.write_json(release / pack.SUMMARY, summary)
    for asset in assets:
        if asset["file"] == pack.SUMMARY:
            asset.update(bytes=(release / pack.SUMMARY).stat().st_size, sha256=file_hash(release / pack.SUMMARY))
    compact = index.build_index(data_dir, release, source_commit)
    index_sha = c.write_json(output / INDEX, compact)
    c.atomic(evidence / "spoken-qa.json", qa_raw)
    shutil.copyfile(selected_path, evidence / "clip-inventory.json")
    c.atomic(evidence / "base-summary.json", base_raw)
    c.atomic(evidence / "base-inventory.json", base_inv_raw)
    shutil.copyfile(request_path, evidence / "prepare-request.json")
    if overlay_dir:
        allowed = {"repair-overlay.json", "repair-request.json", "repair-review.json", "repair-audit.json", "repair-baseline.json"}
        allowed.update(ident + suffix for ident in entries for suffix in (".mp3", ".receipt.json", ".small.asr.json", ".turbo.asr.json"))
        target = evidence / "approved-overlay"
        target.mkdir()
        for name in sorted(allowed):
            shutil.copyfile(c.regular(overlay_dir / name), target / name)
    record = dict(schema=PREPARED_SCHEMA, complete=True, publication_executed=False, version=c.VERSION,
                  repository=value["repository"], plan_sha256=value["plan_sha256"], corpus_sha256=plan["corpus_sha256"],
                  sentences_sha256=plan["sentences_sha256"], asset_anchor=value["asset_anchor"], **provenance,
                  prepare_request_sha256=request_sha, base_artifact=value["base"]["artifact"],
                  repair_overlay_sha256=overlay_sha, repaired_source_clips=len(entries),
                  qa_sha256=c.sha(qa_raw), inventory_sha256=file_hash(selected_path),
                  summary_sha256=file_hash(release / pack.SUMMARY), index_sha256=index_sha,
                  spoken_qa=qa, assets=assets,
                  rebuilt_days=[dict(day=day, profile=profile) for day, profile in sorted(affected)])
    c.write_json(output / MANIFEST, record)  # Completion marker written last.
    return dict(status="final_prepared_not_published", manifest_sha256=file_hash(output / MANIFEST), **record)


def verify_final(request_path, data_dir, work_dir):
    _, value, plan, jobs, _, table = fetched(request_path, data_dir, work_dir, "publish")
    final = value["final"]
    manifest_path = io.unique_file(Path(work_dir) / "final-artifact", MANIFEST)
    exact_hash(manifest_path, final["manifest_sha256"])
    directory = manifest_path.parent
    _, record = c.read_json(manifest_path)
    c.require(record.get("schema") == PREPARED_SCHEMA and record.get("complete") is True
              and record.get("publication_executed") is False and record.get("version") == c.VERSION
              and record.get("repository") == value["repository"] and record.get("plan_sha256") == value["plan_sha256"]
              and record.get("corpus_sha256") == plan["corpus_sha256"]
              and record.get("sentences_sha256") == plan["sentences_sha256"]
              and record.get("asset_anchor") == value["asset_anchor"]
              and record.get("final_assembly_commit") == final["final_assembly_commit"]
              and str(record.get("final_assembly_run_id")) == str(final["artifact"]["run_id"])
              and record.get("source_commit_meaning") == SOURCE_MEANING, "final_prepared_identity_changed")
    for key in ("summary_sha256", "index_sha256", "qa_sha256", "inventory_sha256", "assets", "repair_overlay_sha256"):
        c.require(key in final and final[key] == record.get(key), "final_approval_output_changed:" + key)
    evidence, release = directory / "evidence", directory / "release"
    old_sha, prepare_request, *_ = request(evidence / "prepare-request.json", data_dir, "prepare")
    c.require(old_sha == record["prepare_request_sha256"] and prepare_request["base"]["artifact"] == record["base_artifact"]
              and prepare_request["base"]["summary_sha256"] == record["base_summary_sha256"]
              and prepare_request["base"]["inventory_sha256"] == record["base_inventory_sha256"]
              and prepare_request["asset_anchor"] == value["asset_anchor"], "final_prepare_evidence_changed")
    exact_hash(evidence / "base-summary.json", record["base_summary_sha256"])
    _, base_summary = c.read_json(evidence / "base-summary.json")
    c.require(base_summary.get("source_commit") == record.get("base_summary_source_commit")
              == prepare_request["base"]["summary_source_commit"]
              and record.get("base_preparation_commit") == record["base_artifact"]["head_sha"]
              and record.get("base_preparation_run_id") == record["base_artifact"]["run_id"],
              "final_base_preparation_identity_changed")
    exact_hash(evidence / "base-inventory.json", record["base_inventory_sha256"])
    _, base = c.read_json(evidence / "base-inventory.json")
    overlay_sha, entries = record["repair_overlay_sha256"], {}
    if overlay_sha:
        _, entries, _ = importlib.import_module("repair-common").load_overlay(evidence / "approved-overlay", overlay_sha, data_dir)
    c.require((prepare_request["overlay"]["sha256"] if prepare_request["overlay"] else None) == overlay_sha,
              "final_overlay_approval_changed")
    expected_inventory = selected_inventory(base, plan, jobs, entries, overlay_sha)
    inventory_path = exact_hash(evidence / "clip-inventory.json", record["inventory_sha256"])
    _, actual_inventory = c.read_json(inventory_path)
    c.require(actual_inventory == expected_inventory, "final_selected_inventory_changed")
    qa_path = exact_hash(evidence / "spoken-qa.json", record["qa_sha256"])
    c.require(prepare_request["qa"]["sha256"] == record["qa_sha256"], "final_qa_request_changed")
    _, qa = checked_qa(qa_path, inventory_path, plan, jobs)
    c.require(qa == record["spoken_qa"], "final_qa_summary_changed")
    affected = affected_days(table, entries)
    c.require(record.get("repaired_source_clips") == len(entries)
              and record.get("day_tracks_rebuilt") == len(affected)
              and record.get("day_tracks_copied_verbatim") == c.DAYS * len(c.PROFILES) - len(affected)
              and record.get("rebuilt_days") == [dict(day=day, profile=profile) for day, profile in sorted(affected)],
              "final_assembly_scope_changed")
    summary_path = exact_hash(release / pack.SUMMARY, record["summary_sha256"])
    _, summary = c.read_json(summary_path)
    c.require(summary.get("spoken_qa") == qa and summary.get("final_assembly_commit") == record["final_assembly_commit"]
              and summary.get("source_commit") == record["final_assembly_commit"]
              and summary.get("source_commit_meaning") == SOURCE_MEANING
              and summary.get("repair_overlay_sha256") == overlay_sha
              and summary.get("repaired_source_clips", 0) == len(entries)
              and summary.get("reused_source_clips") == actual_inventory["reused_clips"]
              and summary.get("new_source_clips") == actual_inventory["new_clips"]
              and all(summary.get(key) == record[key] for key in
                      ("final_assembly_run_id", "base_preparation_commit", "base_preparation_run_id", "base_summary_source_commit",
                       "base_summary_sha256", "base_inventory_sha256", "day_tracks_rebuilt", "day_tracks_copied_verbatim")),
              "final_summary_provenance_changed")
    expected_assets = summary["assets"] + [dict(file=pack.SUMMARY, bytes=summary_path.stat().st_size,
        sha256=record["summary_sha256"], download_url=summary["summary_asset"]["download_url"])]
    c.require(expected_assets == record["assets"], "final_asset_manifest_changed")
    compact = index.build_index(data_dir, release, record["final_assembly_commit"])
    exact_hash(directory / INDEX, record["index_sha256"])
    c.require(c.encoded(compact) == (directory / INDEX).read_bytes()
              and compact["publication_allowed"] is True, "final_index_changed_or_unapproved")
    return directory, record, summary, value


def export_review(prepared_dir, output_dir, artifact_id, artifact_sha256, workflow_path):
    """Export only small verified review files and the actual full-artifact pin."""
    prepared, output = Path(prepared_dir), Path(output_dir)
    c.require(not output.exists() and not output.resolve().is_relative_to(prepared.resolve()),
              "review_output_must_be_new_and_separate")
    raw, record = c.read_json(prepared / MANIFEST)
    c.require(record.get("schema") == PREPARED_SCHEMA and record.get("complete") is True
              and record.get("publication_executed") is False, "complete_final_preparation_required")
    full_artifact = dict(artifact_id=int(artifact_id), run_id=int(record["final_assembly_run_id"]),
                         head_sha=record["final_assembly_commit"],
                         name="chagok-v2-final-reviewed-" + record["final_assembly_run_id"],
                         sha256=artifact_sha256.removeprefix("sha256:"), workflow_path=workflow_path)
    io.artifact_spec(full_artifact)
    wanted = [(MANIFEST, MANIFEST, c.sha(raw), False),
              (INDEX, INDEX, record["index_sha256"], False),
              ("release/" + pack.SUMMARY, pack.SUMMARY, record["summary_sha256"], False),
              ("evidence/prepare-request.json", "prepare-request.json", record["prepare_request_sha256"], False),
              ("evidence/clip-inventory.json", "clip-inventory.json.gz", record["inventory_sha256"], True),
              ("evidence/spoken-qa.json", "spoken-qa.json.gz", record["qa_sha256"], True)]
    output.mkdir(parents=True)
    files = []
    for source, name, digest, compress in wanted:
        content = exact_hash(prepared / source, digest).read_bytes()
        payload = gzip.compress(content, compresslevel=9, mtime=0) if compress else content
        c.atomic(output / name, payload)
        files.append(dict(file=name, bytes=len(payload), sha256=c.sha(payload),
                          uncompressed_sha256=digest, compression="gzip" if compress else "none"))
    report = dict(schema="chagok-bora-final-review-transfer/v1", complete=True,
                  purpose="small_review_materials_for_exact_full_artifact", publication_executed=False,
                  full_artifact=full_artifact, final_manifest_sha256=c.sha(raw),
                  final_assembly_commit=record["final_assembly_commit"],
                  final_assembly_run_id=record["final_assembly_run_id"], files=files)
    c.write_json(output / "final-review-transfer.json", report)
    return report


def publish(request_path, data_dir, work_dir, publication_commit):
    directory, record, summary, value = verify_final(request_path, data_dir, work_dir)
    c.require(COMMIT.fullmatch(publication_commit or ""), "actual_publication_commit_required")
    api = GitHub(value["repository"])
    for commit in {record["asset_anchor"], record["final_assembly_commit"], publication_commit}:
        c.require(api.request("GET", f"/repos/{api.repo}/commits/{commit}").get("sha") == commit, "publication_source_commit_missing")
    release = api.create(c.VERSION, record["asset_anchor"])
    c.require(release.get("tag_name") == c.VERSION and release.get("target_commitish") == record["asset_anchor"],
              "final_release_anchor_conflict")
    release_id, assets = int(release["id"]), record["assets"]
    existing = api.assets(release_id)
    names = {a["file"] for a in assets}
    c.require(len(existing) == len({a["name"] for a in existing})
              and {a["name"] for a in existing} <= names, "unexpected_final_release_assets")
    by_name = {a["name"]: a for a in existing}
    # Check every already uploaded asset before adding another one.
    for asset in assets:
        if asset["file"] in by_name:
            same_remote(api, by_name[asset["file"]], asset)
    for asset in assets:
        if asset["file"] not in by_name:
            raw = c.regular(directory / "release" / asset["file"], MAX_BUNDLE).read_bytes()
            c.require(len(raw) == asset["bytes"] and c.sha(raw) == asset["sha256"], "final_asset_changed_before_upload")
            same_remote(api, api.upload(release_id, asset["file"], raw), asset)
    remote = api.assets(release_id)
    c.require(len(remote) == 9 and {a["name"] for a in remote} == names, "final_release_nine_assets_required")
    by_name = {a["name"]: a for a in remote}
    for asset in assets:
        same_remote(api, by_name[asset["file"]], asset)
    qa = record["spoken_qa"]
    body = ("차곡차곡 365 김보라 교정판 v2 · 영어·일본어·각 언어용 한국어 뜻, 4개 과정 총 1,460개 음원입니다.\n\n"
            "MP3 48kbps / 모노 / 24kHz / 문장 사이 650ms입니다.\n\n"
            f"실제 선택된 문장 음원 {summary['unique_source_clips']}개 전체를 음원 해시로 검수 기록과 연결했습니다. "
            f"기존 v1 음원 {summary['reused_source_clips']}개를 재사용했으며, "
            f"승인된 재생성 음원은 {record['repaired_source_clips']}개입니다.\n\n"
            f"ASR 일치 {qa['asr_exact']}개 · 표기 차이 검토 {qa['reviewed_equivalent']}개 · "
            f"검토 후 ASR 판정 불확실 {qa['reviewed_uncertain']}개. 불확실 항목을 ASR 통과로 집계하지 않습니다.\n\n"
            f"최종 조립·검증·포장 소스: https://github.com/{api.repo}/commit/{record['final_assembly_commit']}\n"
            f"기본 음원 준비 소스: https://github.com/{api.repo}/commit/{record['base_preparation_commit']}\n"
            f"기존 요약에 기록된 원제작 소스: https://github.com/{api.repo}/commit/{record['base_summary_source_commit']}\n"
            f"이 최종 파일의 공개 승인 소스: https://github.com/{api.repo}/commit/{publication_commit}\n"
            f"최종 명세 SHA256: {value['final']['manifest_sha256']}\n")
    result = api.request("PATCH", f"/repos/{api.repo}/releases/{release_id}", dict(
        draft=False, prerelease=False, name="차곡차곡 365 김보라 · 교정판 v2 · 48kbps", body=body))
    c.require(result.get("draft") is False and result.get("prerelease") is False, "final_release_not_published")
    return dict(status="published_exact_reviewed_assets", release_id=release_id, url=result.get("html_url"),
                final_assembly_commit=record["final_assembly_commit"], publication_commit=publication_commit,
                manifest_sha256=value["final"]["manifest_sha256"], index_sha256=record["index_sha256"], assets=assets)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("validate-request", "fetch", "restore", "prepare", "verify", "publish"):
        p = commands.add_parser(command)
        p.add_argument("--request", required=True)
        p.add_argument("--data-dir", required=True)
        if command != "validate-request":
            p.add_argument("--work-dir", required=True)
        if command == "fetch":
            p.add_argument("--checkout", default=".")
        if command == "restore":
            p.add_argument("--old-corpus", required=True)
        if command == "prepare":
            p.add_argument("--output-dir", required=True)
            p.add_argument("--source-commit", required=True)
            p.add_argument("--run-id", required=True)
            p.add_argument("--workers", type=int, choices=range(1, 5),
                           help="Independent day processes; default min(CPU count, 4).")
        if command == "publish":
            p.add_argument("--publication-commit", required=True)
    p = commands.add_parser("select-inventory")
    for key in ("data-dir", "base-inventory", "output"):
        p.add_argument("--" + key, required=True)
    p.add_argument("--overlay-dir")
    p.add_argument("--overlay-sha256")
    p = commands.add_parser("export-review")
    for key in ("prepared-dir", "output-dir", "artifact-id", "artifact-sha256", "workflow-path"):
        p.add_argument("--" + key, required=True)
    args = parser.parse_args()
    if args.command == "export-review":
        result = export_review(args.prepared_dir, args.output_dir, args.artifact_id,
                               args.artifact_sha256, args.workflow_path)
    elif args.command == "select-inventory":
        _, plan, jobs, _, _ = c.verify_plan(args.data_dir)
        _, base = c.read_json(args.base_inventory)
        c.require(bool(args.overlay_dir) == bool(args.overlay_sha256), "inventory_overlay_pin_required")
        entries = {}
        if args.overlay_dir:
            _, entries, _ = importlib.import_module("repair-common").load_overlay(
                args.overlay_dir, args.overlay_sha256, args.data_dir)
        selected = selected_inventory(base, plan, jobs, entries, args.overlay_sha256)
        result = dict(status="selected_inventory_prepared", inventory_sha256=c.write_json(args.output, selected),
                      repaired_clips=len(entries), unique_clips=len(jobs))
    elif args.command == "validate-request":
        digest, value, *_ = request(args.request, args.data_dir)
        result = dict(mode=value["mode"], has_overlay=value.get("overlay") is not None, request_sha256=digest)
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as stream:
                stream.write(f"mode={value['mode']}\nhas_overlay={str(result['has_overlay']).lower()}\n")
    elif args.command == "fetch":
        result = fetch(args.request, args.data_dir, args.work_dir, args.checkout)
    elif args.command == "restore":
        result = restore(args.request, args.data_dir, args.work_dir, args.old_corpus)
    elif args.command == "prepare":
        result = prepare(args.request, args.data_dir, args.work_dir, args.output_dir,
                         args.source_commit, args.run_id, workers=args.workers)
    elif args.command == "verify":
        _, record, _, _ = verify_final(args.request, args.data_dir, args.work_dir)
        result = dict(status="reviewed_final_artifact_verified", final_assembly_commit=record["final_assembly_commit"],
                      summary_sha256=record["summary_sha256"], index_sha256=record["index_sha256"])
    else:
        result = publish(args.request, args.data_dir, args.work_dir, args.publication_commit)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
