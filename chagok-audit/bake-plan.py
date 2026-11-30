"""Prepare a reviewed v2 full corpus and a minimal synthesis delta, or plan its workflow."""
from __future__ import annotations
import argparse
import importlib
import json
import math
import os
from pathlib import Path

c = importlib.import_module("bake-common")
from publish_batches import GitHub


def prepare(sentences, old_corpus, reviewed_sha256, output_dir, old_sentences=None):
    raw, rows = c.read_json(sentences)
    c.require(c.HASH.fullmatch(reviewed_sha256 or "") and c.sha(raw) == reviewed_sha256,
              "reviewed_manuscript_hash_mismatch")
    original = c.original_jobs(corpus_path=old_corpus, sentences_path=old_sentences)
    c.check_renderer()
    rows, jobs = c.canonical_rows(rows)
    reused, delta = c.split_jobs(jobs, original)
    output = Path(output_dir)
    c.require(not output.is_symlink(), "output_directory_symlink")
    output.mkdir(parents=True, exist_ok=True)
    source_hash = c.write_json(output / "bake-corpus.json.gz", c.corpus(jobs, "complete_v2_curriculum"))
    delta_hash = c.write_json(output / "bake-delta-corpus.json.gz", c.corpus(delta, "only_new_exact_sources"))
    sentence_hash = c.write_json(output / "bake-sentences.json.gz", rows)
    shards = min(40, max(1, math.ceil(len(delta) / 60)))
    plan = dict(schema="chagok-bora-v2-plan/v1", version=c.VERSION,
                reviewed_input_sha256=reviewed_sha256, sentences_sha256=sentence_hash,
                corpus_sha256=source_hash, delta_corpus_sha256=delta_hash,
                base_corpus_sha256=c.BASE_CORPUS_SHA, base_release_id=c.BASE_RELEASE_ID,
                base_inventory_basis="pinned_v1_sources",
                base_staging_tag=c.BASE_TAG, base_shards=c.BASE_SHARDS,
                renderer_sha256=c.BASE_RENDERER_SHA, profiles=list(c.PROFILES),
                days=c.DAYS, levels_per_day=c.LEVELS, daily_tracks=1460,
                source_slots=4 * len(rows), unique_clips=len(jobs), new_clips=len(delta),
                reuse_candidates=len(reused), reuse_bytes_verified=False,
                shards=shards, max_parallel=40,
                audio=dict(codec="mp3", bitrate_kbps=48, channels=1,
                           sample_rate=c.RATE, gap_ms=650),
                spoken_qa_status="not_run", semantic_review_basis="exact_caller_reviewed_input_hash")
    c.write_json(output / "bake-plan.json", plan)
    c.verify_plan(output)
    return plan


def launch(data_dir, request_path, repo):
    plan_hash, plan, jobs, delta, _ = c.verify_plan(data_dir)
    original = c.original_jobs(corpus_path=c.UPSTREAM / "corpus.json.gz")
    reused, expected_delta = c.split_jobs(jobs, original)
    c.require(set(expected_delta) == set(delta) and len(reused) == plan["reuse_candidates"],
              "delta_partition_mismatch")
    _, request = c.read_json(request_path)
    c.require(request.get("schema") == "chagok-bora-v2-request/v1"
              and request.get("semantic_review_complete") is True
              and request.get("plan_sha256") == plan_hash
              and request.get("reviewed_input_sha256") == plan["reviewed_input_sha256"]
              and request.get("final_tag") == c.VERSION, "reviewed_launch_request_mismatch")
    anchor = request.get("asset_anchor", "")
    c.require(isinstance(anchor, str) and len(anchor) == 40
              and all(ch in "0123456789abcdef" for ch in anchor), "asset_anchor_invalid")
    staging = request.get("staging_tag")
    c.require(staging == "chagok-bora-365-48k-v2-staging-20261130", "staging_tag_invalid")
    selected = request.get("selected_shards", list(range(plan["shards"]))) if delta else []
    c.require(isinstance(selected, list) and len(selected) == len(set(selected))
              and all(type(shard) is int and 0 <= shard < plan["shards"] for shard in selected)
              and (selected or not delta), "selected_shards_invalid")
    api = GitHub(repo)
    release = api.create(staging, anchor)
    c.require(release.get("draft") is True and release.get("target_commitish") == anchor,
              "staging_release_conflict")
    basis = dict(schema="chagok-bora-v2-production-origin/v1", plan_sha256=plan_hash,
                 corpus_sha256=plan["corpus_sha256"], sentences_sha256=plan["sentences_sha256"],
                 delta_corpus_sha256=plan["delta_corpus_sha256"],
                 renderer_sha256=c.BASE_RENDERER_SHA, asset_anchor=anchor, final_tag=c.VERSION)
    existing = [asset for asset in api.assets(release["id"]) if asset["name"] == "production-origin.json"]
    c.require(len(existing) <= 1, "duplicate_production_origin")
    if existing:
        origin = json.loads(api.download(existing[0]))
        c.require(all(origin.get(key) == value for key, value in basis.items()), "production_origin_changed")
    else:
        origin = dict(basis, source_commit=os.environ["GITHUB_SHA"])
        api.upload(release["id"], "production-origin.json", c.encoded(origin))
    outputs = dict(matrix=json.dumps(selected, separators=(",", ":")), shards=plan["shards"],
                   has_delta=str(bool(delta)).lower(), staging_tag=staging, final_tag=c.VERSION,
                   source_commit=origin["source_commit"], asset_anchor=anchor,
                   new_clips=len(delta), unique_clips=len(jobs))
    with open(os.environ["GITHUB_OUTPUT"], "a") as handle:
        for key, value in outputs.items():
            handle.write(f"{key}={value}\n")
    return dict(status="reviewed_delta_planned", **outputs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("prepare")
    for name in ("sentences", "reviewed-sha256", "output-dir"):
        p.add_argument("--" + name, required=True)
    base = p.add_mutually_exclusive_group(required=True)
    base.add_argument("--old-corpus")
    base.add_argument("--old-sentences")
    p = commands.add_parser("launch")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--request", required=True)
    p.add_argument("--repo", required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        result = prepare(args.sentences, args.old_corpus, args.reviewed_sha256, args.output_dir,
                         args.old_sentences)
    else:
        result = launch(args.data_dir, args.request, args.repo)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
