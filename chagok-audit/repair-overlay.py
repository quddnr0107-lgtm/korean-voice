"""Approve explicitly selected, doubly checked candidates and merge a pinned overlay."""
from __future__ import annotations
import argparse
import importlib
import json
from pathlib import Path

r = importlib.import_module("repair-common")
c, storage = r.c, r.storage


def immutable(path, raw):
    path = Path(path)
    if path.exists():
        c.require(c.regular(path).read_bytes() == raw, "repair_immutable_file_conflict")
    else:
        c.atomic(path, raw)


def approve(request_path, data_dir, candidates_dir, review_path, output_dir):
    request_sha, request, plan, jobs, cases = r.request(request_path, data_dir)
    root, output = Path(candidates_dir), Path(output_dir)
    c.require(root.resolve() != output.resolve() and not output.is_symlink(), "separate_overlay_directory_required")
    audit_raw, audit = c.read_json(root / "repair-audit.json")
    baseline_raw, baseline = c.read_json(root / "repair-baseline.json")
    review_raw, review = c.read_json(review_path)
    c.require(audit.get("schema") == "chagok-bora-repair-audit/v1" and audit.get("request_sha256") == request_sha
              and audit.get("corpus_sha256") == plan["corpus_sha256"] and audit.get("automatic_approval") is False,
              "repair_audit_contract")
    c.require(baseline.get("schema") == "chagok-bora-repair-baseline/v1"
              and baseline.get("request_sha256") == request_sha and baseline.get("complete") is True,
              "repair_baseline_report_contract")
    base_by_id = {row["id"]: row for row in baseline["clips"]}
    c.require(len(base_by_id) == len(baseline["clips"]) == len(cases) and set(base_by_id) == set(cases),
              "repair_baseline_coverage")
    records = {(row["id"], row["seed"]): row for row in audit["records"]}
    c.require(len(records) == len(audit["records"])
              and set(records) == {(ident, seed) for ident, case in cases.items() for seed in case["seeds"]},
              "repair_audit_coverage")
    c.require(review.get("schema") == "chagok-bora-repair-review/v1"
              and review.get("request_sha256") == request_sha and review.get("audit_sha256") == c.sha(audit_raw)
              and isinstance(review.get("decisions"), list) and review["decisions"], "explicit_repair_review_required")
    entries, payloads, seen = [], {}, set()
    for decision in review["decisions"]:
        ident, seed = decision.get("id"), decision.get("seed")
        c.require(decision.get("decision") == "approve" and ident not in seen and ident in cases
                  and (ident, seed) in records and isinstance(decision.get("reason"), str)
                  and bool(decision["reason"].strip()), "repair_approval_selection_invalid")
        record = records[(ident, seed)]
        c.require(record.get("status") == "both_normalized_exact"
                  and decision.get("mp3_sha256") == record.get("mp3_sha256"), "repair_selected_candidate_not_checked")
        receipt, audio, pins = r.candidate_pair(r.candidate_directory(root, seed), jobs[ident], seed, record)
        base = base_by_id[ident]
        c.require(base.get("mp3_sha256") == cases[ident]["original_mp3_sha256"]
                  and pins["model_asset_manifest_sha256"] == base.get("model_asset_manifest_sha256"),
                  "repair_candidate_changed_source_model")
        proof = {}
        for model in ("small", "turbo"):
            raw = c.regular(r.asr_path(root, seed, model, ident)).read_bytes()
            proof[model] = r.check_asr(raw, jobs[ident], pins["mp3_sha256"], model)
            c.require(proof[model]["exact_normalized"] is True and proof[model] == record.get("asr", {}).get(model),
                      "repair_two_independent_exact_results_required")
            payloads[ident + "." + model + ".asr.json"] = raw
        entries.append(dict(pins, original_mp3_sha256=cases[ident]["original_mp3_sha256"],
                            original_receipt_sha256=base["receipt_sha256"],
                            baseline_recipe_sha256=cases[ident]["baseline_recipe_sha256"],
                            approval_basis="both_normalized_exact", review_reason=decision["reason"], asr=proof))
        payloads[ident + ".mp3"], payloads[ident + ".receipt.json"] = audio, receipt
        seen.add(ident)
    overlay = dict(schema=r.OVERLAY_SCHEMA, status="approved", automatic_approval=False,
                   version=c.VERSION, plan_sha256=request["plan_sha256"], corpus_sha256=plan["corpus_sha256"],
                   renderer_sha256=c.BASE_RENDERER_SHA, recognizer_sha256=request["recognizer_sha256"],
                   request_sha256=request_sha, review_sha256=c.sha(review_raw), audit_sha256=c.sha(audit_raw),
                   baseline_report_sha256=c.sha(baseline_raw), entries=sorted(entries, key=lambda row: row["id"]))
    output.mkdir(parents=True, exist_ok=True)
    for name, raw in payloads.items():
        immutable(output / name, raw)
    immutable(output / "repair-request.json", Path(request_path).read_bytes())
    immutable(output / "repair-review.json", review_raw)
    immutable(output / "repair-audit.json", audit_raw)
    immutable(output / "repair-baseline.json", baseline_raw)
    raw = c.encoded(overlay)
    immutable(output / "repair-overlay.json", raw)  # Commit marker is written last.
    r.load_overlay(output, c.sha(raw), data_dir)
    return dict(status="approved_overlay_prepared", repaired_clips=len(entries), overlay_sha256=c.sha(raw),
                corpus_sha256=plan["corpus_sha256"], corpus_changed=False)


def apply(data_dir, overlay_dir, overlay_sha, baseline_dir, output_dir):
    overlay, entries, jobs = r.load_overlay(overlay_dir, overlay_sha, data_dir)
    _, plan, _, _, _ = c.verify_plan(data_dir)
    baseline, output = Path(baseline_dir), Path(output_dir)
    c.require(baseline.resolve() != output.resolve() and Path(overlay_dir).resolve() != output.resolve()
              and not output.is_symlink(), "separate_repaired_output_required")
    _, inventory = c.read_json(baseline / "bake-restored.json")
    c.require(inventory.get("schema") == "chagok-bora-v2-restored/v1" and inventory.get("complete") is True
              and inventory.get("corpus_sha256") == plan["corpus_sha256"], "repair_base_inventory_invalid")
    old = {row["id"]: row for row in inventory["clips"]}
    c.require(len(old) == len(inventory["clips"]) == len(jobs) and set(old) == set(jobs), "repair_base_coverage_invalid")
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for ident, job in sorted(jobs.items()):
        pair = storage.ready_pair(baseline, job)
        c.require(pair is not None and c.sha(pair[0]) == old[ident]["receipt_sha256"]
                  and c.sha(pair[1]) == old[ident]["mp3_sha256"], "repair_baseline_inventory_changed")
        row = dict(old[ident])
        if ident in entries:
            entry = entries[ident]
            c.require(c.sha(pair[1]) == entry["original_mp3_sha256"]
                      and c.sha(pair[0]) == entry["original_receipt_sha256"], "repair_original_target_changed")
            pair = r.approved_pair(overlay_dir, job, entries)
            row.update(origin="reviewed_repair", baseline_origin=old[ident].get("origin"),
                       repair_seed=entry["seed"], repair_overlay_sha256=overlay_sha)
            row.update(r.inventory_variant_fields(entry))
        immutable(output / (ident + ".mp3"), pair[1])
        immutable(output / (ident + ".receipt.json"), pair[0])
        row.update(mp3_bytes=len(pair[1]), mp3_sha256=c.sha(pair[1]), receipt_sha256=c.sha(pair[0]))
        rows.append(row)
    reused = sum(row.get("origin") == "v1_reused" for row in rows)
    report = dict(inventory, unique_clips=len(jobs), reused_clips=reused, new_clips=len(jobs) - reused,
                  repaired_clips=len(entries), base_reuse_candidates=plan["reuse_candidates"],
                  base_new_source_clips=plan["new_clips"], repair_overlay_sha256=overlay_sha,
                  spoken_content_verified=False, clips=rows)
    immutable(output / "bake-restored.json", c.encoded(report))
    return dict(status="approved_repairs_merged", repaired_clips=len(entries), unique_clips=len(jobs),
                actual_reused_clips=reused, repair_overlay_sha256=overlay_sha, corpus_changed=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("approve")
    for name in ("request", "data-dir", "candidates-dir", "review", "output-dir"):
        p.add_argument("--" + name, required=True)
    p = commands.add_parser("apply")
    for name in ("data-dir", "overlay-dir", "overlay-sha256", "baseline-dir", "output-dir"):
        p.add_argument("--" + name, required=True)
    args = parser.parse_args()
    if args.command == "approve":
        result = approve(args.request, args.data_dir, args.candidates_dir, args.review, args.output_dir)
    else:
        result = apply(args.data_dir, args.overlay_dir, args.overlay_sha256, args.baseline_dir, args.output_dir)
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
