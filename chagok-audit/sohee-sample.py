"""Export one receipt-verified Sohee MP3 from the pinned original checkpoint shard.

No synthesis, transcoding, release creation, or external write is performed.
Only the four pinned archives belonging to the original shard 27 are downloaded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parent
UPSTREAM = HERE.parent / "chagok-bora-full"
if not UPSTREAM.is_dir():
    UPSTREAM = HERE / "upstream"
sys.path.insert(0, str(UPSTREAM))

from publish_batches import (ASSET_RE, GitHub, atomic, check_pair, chosen_jobs,
                             encoded, load_corpus, ready_pair, require, restore, sha)

REPOSITORY = "quddnr0107-lgtm/korean-voice"
RELEASE_ID = 462153147
TAG = "chagok-bora-365-48k-staging-20261129"
CORPUS_SHA = "d4855efb687feb2209244c295c1af535a40c7f26164037fd9ba80031b9f2bcd0"
RENDERER_SHA = "d432352c17fc38bd97c45cb1a9ab8ca185ef0696344d2815c840af20649e4eb3"
TEXT = "엄마, 찬물 좀 주시겠어요?"
CLIP_ID = "24e325c9a8fcdab7782d3f2c332cc98e2b9dd01b45a5b62de54e7c41ddbadb30"
SHARDS = 80
EXPECTED_SHARD = 27
MP3_NAME = "sohee-one-sample.mp3"


def build_plan(jobs, pins):
    require(len(jobs) == 13115 and CLIP_ID in jobs, "original_inventory_mismatch")
    job = jobs[CLIP_ID]
    require(job["language"] == "Korean" and job["text"] == TEXT,
            "sample_source_mismatch")
    require(hashlib.sha256(("ko\0" + TEXT).encode("utf-8")).hexdigest() == CLIP_ID,
            "sample_source_identity_mismatch")
    shard = sorted(jobs).index(CLIP_ID) % SHARDS
    require(shard == EXPECTED_SHARD, "sample_shard_changed")
    require(pins.get("schema") == "chagok-bora-existing-checkpoints/v1"
            and pins.get("repository") == REPOSITORY
            and pins.get("release_id") == RELEASE_ID and pins.get("tag") == TAG
            and pins.get("corpus_sha256") == CORPUS_SHA and pins.get("shards") == SHARDS,
            "checkpoint_pin_identity_mismatch")
    inventory = pins.get("assets")
    require(isinstance(inventory, list), "checkpoint_inventory_invalid")
    assets = [asset for asset in inventory if ASSET_RE.fullmatch(asset.get("name", ""))]
    other = [asset for asset in inventory if not ASSET_RE.fullmatch(asset.get("name", ""))]
    require(len(assets) == 320 and (not other or len(other) == 1
            and other[0].get("name") == "production-origin.json"),
            "checkpoint_inventory_not_320_archives")
    selected, seen = [], set()
    for asset in assets:
        match = ASSET_RE.fullmatch(asset.get("name", ""))
        require(match and match[1] == CORPUS_SHA[:16] and int(match[3]) == SHARDS,
                "checkpoint_asset_identity_mismatch")
        require(asset.get("state") == "uploaded" and asset.get("digest") == "sha256:" + match[5]
                and type(asset.get("id")) is int and type(asset.get("size")) is int
                and 0 < asset["size"] <= 16 * 1024 * 1024 and asset["id"] not in seen,
                "checkpoint_asset_pin_invalid")
        seen.add(asset["id"])
        if int(match[2]) == shard:
            selected.append(asset)
    selected.sort(key=lambda asset: asset["name"])
    require(len(selected) == 4, "sample_shard_asset_count_changed")
    require(CLIP_ID in chosen_jobs(jobs, shard, SHARDS), "sample_not_in_shard")
    return job, shard, selected


def run(corpus, pins_path, request_path, output_dir):
    require(sha((UPSTREAM / "render_corpus.py").read_bytes()) == RENDERER_SHA,
            "original_voice_recipe_code_changed")
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    require(request.get("schema") == "chagok-sohee-one-sample-request/v1"
            and request.get("speaker") == "Sohee" and request.get("language") == "Korean"
            and request.get("text") == TEXT and request.get("clip_id") == CLIP_ID
            and request.get("sample_count") == 1,
            "one_sample_request_mismatch")
    source, jobs = load_corpus(corpus)
    require(source == CORPUS_SHA, "original_corpus_hash_mismatch")
    pins_raw = Path(pins_path).read_bytes()
    job, shard, assets = build_plan(jobs, json.loads(pins_raw))
    output = Path(output_dir)
    require(not output.is_symlink() and (not output.exists() or not any(output.iterdir())),
            "sample_output_must_be_empty")
    output.mkdir(parents=True, exist_ok=True)

    api = GitHub(REPOSITORY)
    release = api.request("GET", f"/repos/{REPOSITORY}/releases/{RELEASE_ID}")
    require(release.get("id") == RELEASE_ID and release.get("tag_name") == TAG,
            "original_release_identity_mismatch")
    # The authenticated token is used only here, to read the existing draft release.
    with tempfile.TemporaryDirectory(prefix="chagok-sohee-shard-", dir=os.environ.get("RUNNER_TEMP")) as cache:
        state = restore(api, release, source, jobs, cache, shard, SHARDS, asset_list=assets)
        require(CLIP_ID in state["published_ids"] and len(state["asset_names"]) == 4,
                "sample_checkpoint_missing")
        pair = ready_pair(cache, job)
        require(pair is not None, "sample_receipt_missing")
        receipt_raw, audio = pair
        receipt = check_pair(job, receipt_raw, audio)
        recipe = receipt["recipe"]
        require(recipe.get("speaker") == "Sohee" and recipe.get("bitrate") == "48k"
                and recipe.get("sample_rate") == 24000 and recipe.get("channels") == 1
                and recipe.get("codec") == "libmp3lame"
                and recipe.get("tempo_factor") == 1 and recipe.get("pitch_shift") == 0,
                "sohee_48k_recipe_mismatch")
        atomic(output / MP3_NAME, audio)
        atomic(output / "source.receipt.json", receipt_raw)
        metadata = dict(schema="chagok-sohee-one-sample/v1", complete=True,
                        sample_count=1, speaker="Sohee", language="Korean", text=TEXT,
                        file=MP3_NAME, bytes=len(audio), sha256=sha(audio),
                        bitrate_kbps=48, sample_rate=24000, channels=1,
                        generated_now=False, restored_existing_verified_clip=True,
                        source=dict(day=1, level=10, clip_id=CLIP_ID,
                                    repository=REPOSITORY, release_id=RELEASE_ID, tag=TAG,
                                    corpus_sha256=CORPUS_SHA, shard=shard, shards=SHARDS,
                                    checkpoint_pins_sha256=sha(pins_raw)),
                        receipt_file="source.receipt.json", receipt_sha256=sha(receipt_raw),
                        original_receipt_mp3_filename=receipt["mp3_file"],
                        recipe_sha256=receipt["recipe_sha256"],
                        physical_mp3_hash_verified=True, source_and_recipe_verified=True)
        atomic(output / "sample.json", encoded(metadata))
    require(sorted(p.name for p in output.iterdir()) == sorted([MP3_NAME, "source.receipt.json", "sample.json"]),
            "sample_artifact_has_unexpected_files")
    print(json.dumps(metadata, ensure_ascii=False), flush=True)
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", default=str(UPSTREAM / "corpus.json.gz"))
    parser.add_argument("--pins", default=str(HERE / "bake-existing-checkpoints.json"))
    parser.add_argument("--request", default=str(HERE / "sample-request.json"))
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    run(args.corpus, args.pins, args.request, args.output)


if __name__ == "__main__":
    main()
