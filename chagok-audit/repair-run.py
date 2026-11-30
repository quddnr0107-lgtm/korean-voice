"""Create and independently audit exact-source seed candidates; never approve them."""
from __future__ import annotations
import argparse
import gc
import importlib
import json
import os
from pathlib import Path
import signal
import time
from types import SimpleNamespace

r = importlib.import_module("repair-common")
c, renderer, storage = r.c, r.renderer, r.storage


def make_request(data_dir, baseline_asr_dir, ids, seeds, output):
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    c.require(ids and len(ids) == len(set(ids)), "repair_id_selection_invalid")
    cases = []
    for ident in ids:
        c.require(ident in jobs, "repair_source_not_in_current_course")
        raw, evidence = c.read_json(Path(baseline_asr_dir) / (ident + ".asr.json"))
        job = jobs[ident]
        c.require(evidence.get("id") == ident and evidence.get("source") == job["text"]
                  and evidence.get("source_sha256") == ident and evidence.get("language") == job["lang"]
                  and c.HASH.fullmatch(evidence.get("mp3_sha256", "")), "repair_trigger_source_mismatch")
        cases.append(dict(id=ident, source_sha256=renderer.source_hash(job), seeds=seeds,
                          original_mp3_sha256=evidence["mp3_sha256"],
                          baseline_recipe_sha256=renderer.digest(renderer.recipe_for(job["language"], job)),
                          trigger_asr_sha256=c.sha(raw), classification="diagnostic_recheck_not_confirmed_defect"))
    value = dict(schema=r.REQUEST_SCHEMA, version=c.VERSION, request_id="chagok-seed-recheck-20261130-01",
                 plan_sha256=plan_sha, corpus_sha256=plan["corpus_sha256"],
                 reviewed_input_sha256=plan["reviewed_input_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
                 recognizer_sha256=c.sha((r.ROOT / "asr-audit.py").read_bytes()),
                 authorized_to_generate=True, candidate_only=True, automatic_approval=False,
                 max_attempts_per_seed=1, asr_models=["small", "turbo"], always_run_both_asr=True,
                 approval_policy="explicit_review_and_both_normalized_exact", cases=cases)
    c.write_json(output, value)
    r.request(output, data_dir)
    return dict(status="diagnostic_request_prepared", ids=len(cases), candidates=len(cases) * len(seeds),
                request_sha256=c.sha(Path(output).read_bytes()))


def prepare(request_path, data_dir, repo, clips_dir, output_dir):
    request_sha, request, plan, jobs, cases = r.request(request_path, data_dir)
    original = c.original_jobs(corpus_path=c.UPSTREAM / "corpus.json.gz")
    _, delta = c.read_delta(Path(data_dir) / "bake-delta-corpus.json.gz")
    old_positions = {ident: index % c.BASE_SHARDS for index, ident in enumerate(sorted(original))}
    new_positions = {ident: index % plan["shards"] for index, ident in enumerate(sorted(delta))}
    old_shards = sorted({old_positions[ident] for ident in cases if ident in original})
    new_shards = sorted({new_positions[ident] for ident in cases if ident not in original})
    api = storage.GitHub(repo)
    if old_shards:
        _, pins = c.read_json(r.ROOT / "bake-existing-checkpoints.json")
        c.require(pins.get("repository") == repo and pins.get("release_id") == c.BASE_RELEASE_ID
                  and pins.get("corpus_sha256") == c.BASE_CORPUS_SHA, "repair_original_inventory_mismatch")
        for shard in old_shards:
            storage.restore(api, {"id": c.BASE_RELEASE_ID}, c.BASE_CORPUS_SHA, original,
                            clips_dir, shard, c.BASE_SHARDS, pins["assets"])
    if new_shards:
        release = api.release("chagok-bora-365-48k-v2-staging-20261130")
        c.require(release.get("draft") is True, "repair_delta_checkpoint_not_draft")
        assets = api.assets(release["id"])
        for shard in new_shards:
            storage.restore(api, release, plan["delta_corpus_sha256"], delta,
                            clips_dir, shard, plan["shards"], assets)
    rows = []
    for ident, case in cases.items():
        pair, receipt = r.baseline_pair(clips_dir, jobs[ident], case)
        rows.append(dict(id=ident, mp3_sha256=c.sha(pair[1]), receipt_sha256=c.sha(pair[0]),
                         model_asset_manifest_sha256=receipt["model_asset_manifest_sha256"]))
    report = dict(schema="chagok-bora-repair-baseline/v1", complete=True, request_sha256=request_sha,
                  corpus_sha256=plan["corpus_sha256"], original_shards=old_shards, delta_shards=new_shards,
                  candidates=sum(len(case["seeds"]) for case in cases.values()), clips=rows)
    c.write_json(Path(output_dir) / "repair-baseline.json", report)
    return report


def render(request_path, data_dir, baseline_dir, model_dir, output_dir, deadline=7200):
    c.require(not os.environ.get("GITHUB_TOKEN") and not os.environ.get("GH_TOKEN"), "repair_renderer_has_credentials")
    request_sha, request, plan, jobs, cases = r.request(request_path, data_dir)
    baselines = {ident: r.baseline_pair(baseline_dir, jobs[ident], case)[1] for ident, case in cases.items()}
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    groups = {seed: [jobs[ident] for ident, case in cases.items() if seed in case["seeds"]]
              for seed in sorted({seed for case in cases.values() for seed in case["seeds"]})}
    stopped = [False]
    for event in (signal.SIGTERM, signal.SIGINT):
        signal.signal(event, lambda *_: stopped.__setitem__(0, True))
    started = time.monotonic()
    report = dict(schema="chagok-bora-repair-candidates/v1", request_sha256=request_sha,
                  corpus_sha256=plan["corpus_sha256"], production_eligible=False,
                  automatic_approval=False, complete=False, records=[])
    c.write_json(output / "repair-candidates.json", report)
    need_model = False
    for seed, group in groups.items():
        with r.exact_seeds([(job, seed) for job in group]):
            need_model |= any(renderer.verify_clip(r.candidate_directory(output, seed), job) is None for job in group)
    # Instantiate under the untouched baseline guard, then reuse the model for every seed.
    model = renderer.OriginalBora(model_dir) if need_model and not stopped[0] else None
    for seed, group in groups.items():
        remaining = deadline - (time.monotonic() - started)
        if remaining <= 0 or stopped[0]:
            break
        with r.exact_seeds([(job, seed) for job in group]):
            renderer.run_shard(group, r.candidate_directory(output, seed), 0, 1,
                               lambda: model, soft_deadline_seconds=remaining, max_attempts=1,
                               stop_requested=lambda: stopped[0])
        records = []
        for candidate_seed, candidate_jobs in groups.items():
            for job in candidate_jobs:
                try:
                    _, _, record = r.candidate_pair(r.candidate_directory(output, candidate_seed), job, candidate_seed)
                    c.require(record["model_asset_manifest_sha256"] == baselines[job["id"]]["model_asset_manifest_sha256"],
                              "repair_changed_model_assets")
                    record.update(status="generated", original_mp3_sha256=cases[job["id"]]["original_mp3_sha256"])
                except Exception as error:
                    record = dict(id=job["id"], seed=candidate_seed, status="unavailable", error=renderer.error_record(error))
                records.append(record)
        report.update(records=records, complete=all(row["status"] == "generated" for row in records),
                      elapsed_seconds=round(time.monotonic() - started, 3))
        c.write_json(output / "repair-candidates.json", report)
    return report


def audit(request_path, data_dir, candidates_dir, models_dir):
    c.require(not os.environ.get("GITHUB_TOKEN") and not os.environ.get("GH_TOKEN"), "repair_asr_has_credentials")
    request_sha, request, plan, jobs, cases = r.request(request_path, data_dir)
    root = Path(candidates_dir)
    groups = {seed: [jobs[ident] for ident, case in cases.items() if seed in case["seeds"]]
              for seed in sorted({seed for case in cases.values() for seed in case["seeds"]})}
    errors = []
    for seed, group in groups.items():
        directory = r.candidate_directory(root, seed)
        valid = []
        for job in group:
            try:
                r.candidate_pair(directory, job, seed)
                valid.append(job)
            except Exception as error:
                errors.append(dict(id=job["id"], seed=seed, stage="candidate", error=renderer.error_record(error)))
        if not valid:
            continue
        jobs_path = directory / "jobs.json"
        c.write_json(jobs_path, valid)
        for model in ("small", "turbo"):
            try:
                # Separate calls guarantee turbo runs even if small exactly matches.
                with r.exact_seeds([(job, seed) for job in valid]):
                    r.asr.transcribe(SimpleNamespace(clips=str(directory), jobs=str(jobs_path), models=models_dir,
                                                     output=str(directory / ("asr-" + model)), model_names=model))
            except Exception as error:
                errors.append(dict(seed=seed, model=model, stage="asr", error=renderer.error_record(error)))
            gc.collect()
    records = []
    for seed, group in groups.items():
        for job in group:
            record = dict(id=job["id"], seed=seed, status="incomplete", automatic_approval=False)
            try:
                _, _, pins = r.candidate_pair(r.candidate_directory(root, seed), job, seed)
                proof = {}
                for model in ("small", "turbo"):
                    raw = c.regular(r.asr_path(root, seed, model, job["id"])).read_bytes()
                    proof[model] = r.check_asr(raw, job, pins["mp3_sha256"], model)
                record.update(pins, asr=proof, original_mp3_sha256=cases[job["id"]]["original_mp3_sha256"],
                              status="both_normalized_exact" if all(row["exact_normalized"] for row in proof.values()) else "review_required")
            except Exception as error:
                record["error"] = renderer.error_record(error)
            records.append(record)
    report = dict(schema="chagok-bora-repair-audit/v1", request_sha256=request_sha,
                  corpus_sha256=plan["corpus_sha256"], automatic_approval=False, production_eligible=False,
                  complete=all(row["status"] != "incomplete" for row in records), records=records, errors=errors)
    c.write_json(root / "repair-audit.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("make-request")
    for name in ("data-dir", "baseline-asr-dir", "ids", "output"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--seeds", default="7319,9601")
    for command in ("prepare", "render", "audit"):
        p = commands.add_parser(command)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--request", required=True)
        if command == "prepare":
            for name in ("repo", "clips-dir", "output-dir"):
                p.add_argument("--" + name, required=True)
        elif command == "render":
            for name in ("baseline-dir", "model-dir", "output-dir"):
                p.add_argument("--" + name, required=True)
            p.add_argument("--deadline-seconds", type=int, default=7200)
        else:
            p.add_argument("--candidates-dir", required=True)
            p.add_argument("--models-dir", required=True)
    args = parser.parse_args()
    if args.command == "make-request":
        result = make_request(args.data_dir, args.baseline_asr_dir, args.ids.split(","),
                              [int(seed) for seed in args.seeds.split(",")], args.output)
    elif args.command == "prepare":
        result = prepare(args.request, args.data_dir, args.repo, args.clips_dir, args.output_dir)
    elif args.command == "render":
        result = render(args.request, args.data_dir, args.baseline_dir, args.model_dir, args.output_dir, args.deadline_seconds)
    else:
        result = audit(args.request, args.data_dir, args.candidates_dir, args.models_dir)
    print(json.dumps({key: value for key, value in result.items() if key not in ("records", "clips")}, ensure_ascii=False), flush=True)
    if result.get("complete") is False:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
