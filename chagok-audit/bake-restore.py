"""Restore v1 once plus the v2 delta, then combine only receipt-verified current clips."""
from __future__ import annotations
import argparse
import importlib
import json
from pathlib import Path

c = importlib.import_module("bake-common")
from publish_batches import GitHub, restore, ready_pair


def merge_current(jobs, original, delta, old_dir, delta_dir, output_dir):
    reused, expected_delta = c.split_jobs(jobs, original)
    c.require(set(expected_delta) == set(delta) and all(delta[key] == jobs[key] for key in delta),
              "delta_partition_mismatch")
    output = Path(output_dir)
    c.require(not output.is_symlink(), "output_directory_symlink")
    output.mkdir(parents=True, exist_ok=True)
    inventory = []
    for ident, job in sorted(jobs.items()):
        source_dir = old_dir if ident in reused else delta_dir
        pair = ready_pair(source_dir, job)
        c.require(pair is not None, "required_verified_clip_missing:" + ident)
        receipt, audio = pair
        previous = ready_pair(output, job)
        if previous is not None:
            c.require(previous == pair, "combined_clip_conflict:" + ident)
        else:
            c.atomic(output / (ident + ".mp3"), audio)
            c.atomic(output / (ident + ".receipt.json"), receipt)
        inventory.append(dict(id=ident, origin="v1_reused" if ident in reused else "v2_new",
                              mp3_bytes=len(audio), mp3_sha256=c.sha(audio),
                              receipt_sha256=c.sha(receipt)))
    return inventory


def run(data_dir, repo, staging_tag, cache_root, output_dir, old_corpus):
    _, plan, jobs, delta, _ = c.verify_plan(data_dir)
    original = c.original_jobs(corpus_path=old_corpus)
    reused, expected_delta = c.split_jobs(jobs, original)
    c.require(set(delta) == set(expected_delta) and len(reused) == plan["reuse_candidates"],
              "delta_partition_mismatch")
    cache = Path(cache_root)
    old_dir, delta_dir = cache / "v1", cache / "v2"
    api = GitHub(repo)
    if reused:
        release = api.request("GET", f"/repos/{repo}/releases/{c.BASE_RELEASE_ID}")
        c.require(release.get("tag_name") == c.BASE_TAG, "base_release_identity_mismatch")
        old_state = restore(api, release, c.BASE_CORPUS_SHA, original, old_dir, -1, c.BASE_SHARDS)
        c.require(set(old_state["published_ids"]) == set(original), "base_checkpoint_coverage_incomplete")
    if delta:
        release = api.release(staging_tag)
        c.require(release.get("draft") is True, "delta_checkpoint_release_must_be_draft")
        new_state = restore(api, release, plan["delta_corpus_sha256"], delta, delta_dir, -1, plan["shards"])
        c.require(set(new_state["published_ids"]) == set(delta), "delta_checkpoint_coverage_incomplete")
    inventory = merge_current(jobs, original, delta, old_dir, delta_dir, output_dir)
    report = dict(schema="chagok-bora-v2-restored/v1", complete=True,
                  corpus_sha256=plan["corpus_sha256"], delta_corpus_sha256=plan["delta_corpus_sha256"],
                  base_corpus_sha256=c.BASE_CORPUS_SHA, base_release_id=c.BASE_RELEASE_ID,
                  staging_tag=staging_tag, unique_clips=len(jobs), reused_clips=len(reused),
                  new_clips=len(delta), byte_and_recipe_verification=True,
                  spoken_content_verified=False, clips=inventory)
    c.write_json(Path(output_dir) / "bake-restored.json", report)
    return {key: value for key, value in report.items() if key != "clips"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data-dir", "repo", "staging-tag", "cache-root", "output-dir", "old-corpus"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.data_dir, args.repo, args.staging_tag, args.cache_root,
                         args.output_dir, args.old_corpus)), flush=True)


if __name__ == "__main__":
    main()
