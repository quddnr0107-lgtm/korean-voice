"""Rebuild daily tracks using an explicitly pinned, strictly verified repair overlay."""
from __future__ import annotations
import argparse
import importlib
import json
from pathlib import Path
import tempfile

r = importlib.import_module("repair-common")
c = r.c
assembly = importlib.import_module("bake-assemble")
from assemble_days import decode as decode_clip


class OverlayPCM:
    def __init__(self, entries):
        self.entries = entries

    def __call__(self, directory, job, cache):
        ident = job["id"]
        if ident in cache:
            return cache[ident]
        _, audio = r.approved_pair(directory, job, self.entries)
        # A seekable source is required for FFmpeg's exact MP3 end-padding removal.
        # Copy only the already hash-verified bytes into this private temporary file.
        with tempfile.NamedTemporaryFile(prefix="repair-verified-", suffix=".mp3") as temporary:
            temporary.write(audio)
            temporary.flush()
            cache[ident] = decode_clip(temporary.name)
        return cache[ident]


def run(data_dir, clips_dir, overlay_dir, overlay_sha, output_dir):
    _, entries, _ = r.load_overlay(overlay_dir, overlay_sha, data_dir)
    _, inventory = c.read_json(Path(clips_dir) / "bake-restored.json")
    c.require(inventory.get("repair_overlay_sha256") == overlay_sha
              and inventory.get("complete") is True and inventory.get("repaired_clips") == len(entries),
              "repair_merge_inventory_required")
    result = assembly.run(data_dir, clips_dir, output_dir, clip_reader=OverlayPCM(entries))
    for profile in c.PROFILES:
        path = Path(output_dir) / f"chagok-bora-{profile}-cues.json"
        _, manifest = c.read_json(path)
        manifest.update(repair_overlay_sha256=overlay_sha, repaired_source_clips=len(entries))
        c.write_json(path, manifest)
    result.update(repair_overlay_sha256=overlay_sha, repaired_source_clips=len(entries))
    c.write_json(Path(output_dir) / "repair-assembly.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data-dir", "clips-dir", "overlay-dir", "overlay-sha256", "output-dir"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    print(json.dumps(run(args.data_dir, args.clips_dir, args.overlay_dir, args.overlay_sha256, args.output_dir)), flush=True)


if __name__ == "__main__":
    main()
