"""Package repaired tracks with repair provenance and actual reuse counts before publication."""
from __future__ import annotations
import argparse
import importlib
import json
from pathlib import Path

r = importlib.import_module("repair-common")
c = r.c
finalizer = importlib.import_module("bake-finalize")


def prepare(args):
    overlay, entries, jobs = r.load_overlay(args.overlay_dir, args.overlay_sha256, args.data_dir)
    _, inventory = c.read_json(args.clip_inventory)
    c.require(inventory.get("repair_overlay_sha256") == args.overlay_sha256
              and inventory.get("unique_clips") == len(jobs) and inventory.get("repaired_clips") == len(entries),
              "repair_final_inventory_mismatch")
    for profile in c.PROFILES:
        _, manifest = c.read_json(Path(args.input_dir) / f"chagok-bora-{profile}-cues.json")
        c.require(manifest.get("repair_overlay_sha256") == args.overlay_sha256
                  and manifest.get("repaired_source_clips") == len(entries), "repaired_tracks_required")
    # No external operation occurs until the base packager has verified all daily
    # hashes/cues and the QA report matches the updated MP3 inventory.
    summary, assets = finalizer.prepare(args.data_dir, args.input_dir, args.output_dir, args.repo,
                                        args.asset_anchor, args.source_commit, args.qa_report, args.clip_inventory)
    summary.update(planned_reused_source_clips=summary["reused_source_clips"],
                   planned_new_source_clips=summary["new_source_clips"],
                   reused_source_clips=inventory["reused_clips"], new_source_clips=inventory["new_clips"],
                   repaired_source_clips=len(entries), repair_overlay_sha256=args.overlay_sha256,
                   repair_overlay=overlay)
    c.require(summary["reused_source_clips"] + summary["new_source_clips"] == len(jobs), "repair_reuse_count_mismatch")
    path = Path(args.output_dir) / finalizer.SUMMARY
    c.write_json(path, summary)
    for asset in assets:
        if asset["file"] == finalizer.SUMMARY:
            asset.update(bytes=path.stat().st_size, sha256=c.sha(path.read_bytes()))
    return summary, assets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data-dir", "input-dir", "output-dir", "overlay-dir", "overlay-sha256", "clip-inventory",
                 "qa-report", "repo", "asset-anchor", "source-commit"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    summary, assets = prepare(args)
    result = finalizer.publish(args.output_dir, summary, assets) if args.publish else dict(
        status="repaired_release_prepared_not_published", repair_overlay_sha256=args.overlay_sha256, assets=assets)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
