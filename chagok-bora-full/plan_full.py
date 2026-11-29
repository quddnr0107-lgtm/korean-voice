"""Validate the approved corpus and create only a draft audio checkpoint release."""
import json
import os
from pathlib import Path
from publish_batches import GitHub, load_corpus, require, sha, encoded
from assemble_days import validate_sentences
from render_corpus import recipe_for

root = Path(__file__).resolve().parent
request = json.loads((root / "request.json").read_text())
source, jobs = load_corpus(root / "corpus.json.gz")
sentence_hash, table = validate_sentences(root / "sentences.json.gz", jobs)
require(source == request["corpus_sha256"] and sentence_hash == request["sentences_sha256"], "source_changed")
require(len(jobs) == 13115 and len(table) == 4380, "coverage_changed")
require(request["shards"] == 80 and request["max_parallel"] == 40, "parallelism_changed")
require(sha((root / "render_corpus.py").read_bytes()) == request["renderer_sha256"], "renderer_changed_since_pilot")
for language in ("English", "Japanese", "Korean"):
    recipe = recipe_for(language)
    require(recipe["bitrate"] == "48k" and recipe["channels"] == 1 and recipe["sample_rate"] == 24000, "audio_format_changed")
github = GitHub(os.environ["GITHUB_REPOSITORY"])
pilot = github.request("GET", f"/repos/{github.repo}/actions/runs/{request['pilot_run_id']}")
require(pilot["conclusion"] == "success" and pilot["head_sha"] == request["pilot_commit"], "pilot_not_passed")
selected = request.get("selected_shards", list(range(80)))
require(isinstance(selected, list) and selected and len(selected) == len(set(selected))
        and all(type(x) is int and 0 <= x < 80 for x in selected), "selected_shards_invalid")
release = github.create(request["staging_tag"], request["asset_anchor"])
require(release["draft"] is True, "staging_release_must_remain_draft")
origin_basis = {"schema": "chagok-bora-production-origin/v1", "corpus_sha256": source,
                "sentences_sha256": sentence_hash, "renderer_sha256": request["renderer_sha256"],
                "asset_anchor": request["asset_anchor"], "final_tag": request["final_tag"]}
origins = [asset for asset in github.assets(release["id"]) if asset["name"] == "production-origin.json"]
require(len(origins) <= 1, "duplicate_production_origin")
if origins:
    origin = json.loads(github.download(origins[0]))
    require(all(origin.get(key) == value for key, value in origin_basis.items()), "production_origin_changed")
else:
    origin = dict(origin_basis, source_commit=os.environ["GITHUB_SHA"])
    github.upload(release["id"], "production-origin.json", encoded(origin))
require(isinstance(origin.get("source_commit"), str) and len(origin["source_commit"]) == 40,
        "production_origin_commit_invalid")
with open(os.environ["GITHUB_OUTPUT"], "a") as output:
    output.write("matrix=" + json.dumps(selected, separators=(",", ":")) + "\n")
    output.write("staging_tag=" + request["staging_tag"] + "\n")
    output.write("final_tag=" + request["final_tag"] + "\n")
    output.write("asset_anchor=" + request["asset_anchor"] + "\n")
    output.write("source_commit=" + origin["source_commit"] + "\n")
print(json.dumps({"status": "full_corpus_planned", "unique_jobs": len(jobs), "lessons": len(table),
                  "shards": len(selected), "max_parallel": 40, "bitrate_kbps": 48,
                  "checkpoint_release_id": release["id"]}), flush=True)

