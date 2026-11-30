"""Explicit, hash-bound approval of the frozen clarity pilot and typed unions.

No synthesis, recognition, network access, or automatic review is performed.
Legacy seed approval remains in repair-overlay; v2 is an explicit new contract.
"""
from __future__ import annotations
import argparse
import copy
import importlib
import json
from pathlib import Path
import shutil
import tempfile

r = importlib.import_module("repair-common")
x = importlib.import_module("repair-clarity")
io = importlib.import_module("bake-final-io")
strict_json = importlib.import_module("build-reviewed-index").parse_json
c = r.c
OVERLAY_SCHEMA = "chagok-bora-approved-repairs/v2"
REVIEW_SCHEMA = "chagok-bora-clarity-review/v1"
UNION_SCHEMA = "chagok-bora-typed-repair-union/v1"
CLARITY_REQUEST_SHA = "1ec4b9234a43f4246f0539bd36066766f399ee4619bf6d1b71a4fc9ae9f884a2"
CLARITY_SCRIPT_SHA = "b5d301a3acb4f7b999bec279e9ac43fec700e906d326758181ce56ed681a2917"
WORKFLOW = ".github/workflows/chagok-clarity-diagnostic.yml"
DOCUMENTS = ("repair-request.json", "repair-review.json", "repair-audit.json", "repair-baseline.json", "repair-overlay.json")
SUFFIXES = (".mp3", ".receipt.json", ".small.asr.json", ".turbo.asr.json")
PIN_FIELDS = ("id", "source_sha256", "variant_id", "seed", "instruction_sha256", "recipe_sha256",
              "mp3_sha256", "mp3_bytes", "receipt_sha256", "model_asset_manifest_sha256")
DECISION_PINS = tuple(key for key in PIN_FIELDS if key != "mp3_bytes")


def read(path):
    raw, _ = c.read_json(path)
    return raw, strict_json(raw)


def immutable(path, raw):
    path = Path(path)
    if path.exists():
        c.require(c.regular(path, 64 * 1024 * 1024).read_bytes() == raw, "typed_overlay_immutable_conflict")
    else:
        c.atomic(path, raw)


def frozen_request(path, data_dir):
    x.untouched()
    c.require(c.sha(Path(x.__file__).read_bytes()) == CLARITY_SCRIPT_SHA
              and c.sha(c.regular(path).read_bytes()) == CLARITY_REQUEST_SHA, "frozen_clarity_request_or_code_changed")
    return x.request(path, data_dir)


def variant_entry(job, entry, kind):
    """Only the explicit typed schema adds metadata to a legacy seed entry."""
    result = copy.deepcopy(entry)
    if kind == "seed":
        recipe = r.recipe(job, entry["seed"])
        c.require(entry["recipe_sha256"] == r.renderer.digest(recipe), "typed_seed_recipe_changed")
        result.update(variant_kind="seed", recipe=recipe,
            instruction_sha256=c.sha(recipe["instruct"].encode()),
            variant_id=r.renderer.digest(dict(id=job["id"], source_sha256=r.renderer.source_hash(job),
                                             recipe_sha256=entry["recipe_sha256"])))
    else:
        c.require(kind == "clarity" and entry.get("variant_kind") == kind, "typed_variant_kind_invalid")
    return result


def approved_pair(directory, job, entry, *, decode=False):
    c.require(entry.get("variant_kind") == "clarity"
              and entry.get("clarity_request_sha256") == CLARITY_REQUEST_SHA
              and entry.get("clarity_script_sha256") == CLARITY_SCRIPT_SHA,
              "clarity_approved_variant_identity")
    selected = x.variant(job, entry.get("seed"))
    actual = x.candidate_pair(directory, job, selected, entry.get("model_asset_manifest_sha256"), decode=decode)
    c.require(all(entry.get(key) == value for key, value in actual.items()), "clarity_approved_payload_mismatch")
    receipt = c.regular(Path(directory) / (job["id"] + ".receipt.json")).read_bytes()
    audio = c.regular(Path(directory) / (job["id"] + ".mp3")).read_bytes()
    c.require(c.sha(receipt) == actual["receipt_sha256"] and c.sha(audio) == actual["mp3_sha256"],
              "clarity_payload_changed_after_validation")
    return receipt, audio


def clarity_materials(request_path, data_dir, directory, review_path, *, flat=False, decode=True,
                      expected_artifact=None):
    request_sha, request, plan, jobs, cases = frozen_request(request_path, data_dir)
    root = Path(directory)
    audit_raw, audit = read(root / ("repair-audit.json" if flat else "clarity-audit.json"))
    base_raw, baseline = read(root / ("repair-baseline.json" if flat else "clarity-baseline.json"))
    review_raw, review = read(review_path)
    c.require(baseline.get("schema") == "chagok-bora-clarity-baseline/v1"
              and baseline.get("complete") is True and baseline.get("request_sha256") == request_sha
              and baseline.get("corpus_sha256") == plan["corpus_sha256"]
              and all(baseline.get(k) is v for k, v in x.NO_ACTION.items()), "clarity_approval_baseline_contract")
    bases = {row["id"]: row for row in baseline.get("clips", [])}
    c.require(len(bases) == len(baseline.get("clips", [])) == len(cases) and set(bases) == set(cases),
              "clarity_approval_baseline_coverage")
    for ident, row in bases.items():
        c.require(row.get("mp3_sha256") == cases[ident]["original_mp3_sha256"]
                  and row.get("receipt_sha256") == cases[ident]["original_receipt_sha256"]
                  and c.HASH.fullmatch(row.get("model_asset_manifest_sha256", "")), "clarity_approval_original_pair_changed")
    wanted = {(ident, selected["variant_id"]): selected for ident, case in cases.items() for selected in case["variants"]}
    records = {(row["id"], row["variant_id"]): row for row in audit.get("records", [])}
    c.require(audit.get("schema") == "chagok-bora-clarity-audit/v1" and audit.get("request_sha256") == request_sha
              and audit.get("prepared_sha256") == c.sha(base_raw) and audit.get("corpus_sha256") == plan["corpus_sha256"]
              and audit.get("model_pins") == r.asr.MODELS and audit.get("runtime") == x.full.RUNTIME
              and audit.get("settings") == x.full.SETTINGS
              and all(audit.get(k) is v for k, v in x.NO_ACTION.items())
              and len(records) == len(audit.get("records", [])) == audit.get("expected") == len(wanted)
              and set(records) == set(wanted)
              and type(audit.get("complete")) is bool
              and audit["complete"] == all(row.get("status") != "incomplete" for row in records.values()),
              "clarity_approval_audit_contract_or_coverage")
    for key, record in records.items():
        c.require(record.get("seed") == wanted[key]["seed"]
                  and record.get("status") in ("incomplete", "review_required", "both_normalized_exact")
                  and all(record.get(k) is v for k, v in x.NO_ACTION.items()), "clarity_audit_variant_changed")
    c.require(review.get("schema") == REVIEW_SCHEMA and review.get("request_sha256") == request_sha
              and review.get("clarity_script_sha256") == CLARITY_SCRIPT_SHA
              and review.get("audit_sha256") == c.sha(audit_raw) and review.get("baseline_report_sha256") == c.sha(base_raw)
              and review.get("reviewer") == "assistant" and review.get("automatic_approval") is False
              and review.get("manual_listening_claimed") is False
              and isinstance(review.get("decisions"), list) and review["decisions"], "explicit_clarity_review_required")
    artifact = review.get("candidate_artifact")
    io.artifact_spec(artifact)
    c.require(type(artifact.get("bytes")) is int and artifact["bytes"] > 0 and artifact.get("workflow_path") == WORKFLOW
              and artifact["head_sha"] == baseline.get("workflow_source_commit")
              and str(artifact["run_id"]) == str(baseline.get("workflow_run_id"))
              and (expected_artifact is None or artifact == expected_artifact), "clarity_review_candidate_artifact_changed")
    entries, payloads, seen = [], {}, set()
    for decision in review["decisions"]:
        ident, variant_id = decision.get("id"), decision.get("variant_id")
        key = ident, variant_id
        c.require(ident not in seen and key in wanted and decision.get("decision") == "approve"
                  and decision.get("variant_kind") == "clarity" and isinstance(decision.get("reason"), str)
                  and bool(decision["reason"].strip()), "clarity_explicit_variant_selection_invalid")
        selected, record, job = wanted[key], records[key], jobs[ident]
        target = root if flat else x.candidate_directory(root, selected)
        pins = x.candidate_pair(target, job, selected, bases[ident]["model_asset_manifest_sha256"], decode=decode)
        c.require(record.get("status") == "both_normalized_exact"
                  and all(record.get(k) == v for k, v in pins.items())
                  and record.get("original_mp3_sha256") == cases[ident]["original_mp3_sha256"]
                  and all(decision.get(k) == pins[k] for k in DECISION_PINS), "clarity_selected_candidate_not_exact_or_changed")
        proof = {}
        for model in ("small", "turbo"):
            path = target / (ident + "." + model + ".asr.json") if flat else target / ("asr-" + model) / (ident + ".asr.json")
            raw = c.regular(path).read_bytes()
            proof[model] = r.check_asr(raw, job, pins["mp3_sha256"], model)
            c.require(proof[model]["exact_normalized"] is True and proof[model] == record.get("asr", {}).get(model),
                      "clarity_two_literal_exact_results_required")
            payloads[ident + "." + model + ".asr.json"] = raw
        for suffix, field in ((".mp3", "mp3_sha256"), (".receipt.json", "receipt_sha256")):
            raw = c.regular(target / (ident + suffix)).read_bytes()
            c.require(c.sha(raw) == pins[field], "clarity_payload_changed_after_approval_check")
            payloads[ident + suffix] = raw
        entries.append(dict(pins, variant_kind="clarity", clarity_request_sha256=request_sha,
            clarity_script_sha256=CLARITY_SCRIPT_SHA, original_mp3_sha256=cases[ident]["original_mp3_sha256"],
            original_receipt_sha256=cases[ident]["original_receipt_sha256"],
            baseline_recipe_sha256=cases[ident]["baseline_recipe_sha256"], approval_basis="both_normalized_exact",
            review_reason=decision["reason"], asr=proof))
        seen.add(ident)
    documents = {"repair-request.json": Path(request_path).read_bytes(), "repair-review.json": review_raw,
                 "repair-audit.json": audit_raw, "repair-baseline.json": base_raw}
    overlay = dict(schema=OVERLAY_SCHEMA, overlay_kind="clarity", variant_kinds=["clarity"],
        status="approved", automatic_approval=False, version=c.VERSION, plan_sha256=request["plan_sha256"],
        corpus_sha256=plan["corpus_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
        recognizer_sha256=request["recognizer_sha256"], clarity_request_sha256=request_sha,
        clarity_script_sha256=CLARITY_SCRIPT_SHA, candidate_artifact=artifact,
        request_sha256=request_sha, review_sha256=c.sha(review_raw), audit_sha256=c.sha(audit_raw),
        baseline_report_sha256=c.sha(base_raw), entries=sorted(entries, key=lambda row: row["id"]))
    documents["repair-overlay.json"] = c.encoded(overlay)
    return overlay, documents, payloads, jobs


def approve(request_path, data_dir, candidates_dir, review_path, output_dir, *, expected_artifact=None):
    root, output = Path(candidates_dir), Path(output_dir)
    c.require(root.resolve() != output.resolve() and not output.is_symlink(), "separate_clarity_overlay_required")
    overlay, documents, payloads, _ = clarity_materials(request_path, data_dir, root, review_path,
                                                      expected_artifact=expected_artifact)
    output.mkdir(parents=True, exist_ok=True)
    for name, raw in payloads.items():
        immutable(output / name, raw)
    for name in DOCUMENTS:
        immutable(output / name, documents[name])
    digest = c.sha(documents["repair-overlay.json"])
    r.load_overlay(output, digest, data_dir)
    return dict(status="explicit_clarity_overlay_prepared", overlay_sha256=digest,
                repaired_clips=len(overlay["entries"]), automatic_approval=False, publication_approved=False)


def describe_clarity(directory, overlay, entries):
    _, request = read(Path(directory) / "repair-request.json")
    _, baseline = read(Path(directory) / "repair-baseline.json")
    _, audit = read(Path(directory) / "repair-audit.json")
    cases = {row["id"]: row for row in request["cases"]}; bases = {row["id"]: row for row in baseline["clips"]}
    records = {(row["id"], row["variant_id"]): row for row in audit["records"]}
    return [dict(id=ident, entry=entry, case=cases[ident], baseline=bases[ident],
                 record=records[(ident, entry["variant_id"])], directory=Path(directory))
            for ident, entry in sorted(entries.items())], baseline


def union_expected(request_raw, directory, data_dir, *, decode=True):
    """Authenticate embedded original approval bytes and every selected payload."""
    canonical = strict_json(request_raw)
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    c.require(canonical.get("schema") == UNION_SCHEMA and canonical.get("version") == c.VERSION
              and canonical.get("plan_sha256") == plan_sha and canonical.get("corpus_sha256") == plan["corpus_sha256"]
              and canonical.get("renderer_sha256") == c.BASE_RENDERER_SHA
              and canonical.get("recognizer_sha256") == c.sha((r.ROOT / "asr-audit.py").read_bytes())
              and canonical.get("clarity_request_sha256") == CLARITY_REQUEST_SHA
              and canonical.get("clarity_script_sha256") == CLARITY_SCRIPT_SHA
              and canonical.get("new_content_approval_performed") is False
              and canonical.get("synthesis_performed") is False and canonical.get("asr_performed") is False,
              "typed_union_request_contract")
    provenance = canonical.get("union_provenance")
    c.require(isinstance(provenance, dict) and canonical.get("union_provenance_sha256") == c.sha(c.encoded(provenance)),
              "typed_union_provenance_changed")
    sources = canonical.get("sources")
    c.require(isinstance(sources, list) and 1 <= len(sources) <= 64
              and len({row.get("name") for row in sources}) == len(sources), "typed_union_sources_invalid")
    source_pins = {row["name"]: row for row in provenance.get("inputs", [])}
    c.require(len(source_pins) == len(provenance.get("inputs", [])) == len(sources)
              and set(source_pins) == {row["name"] for row in sources}, "typed_union_source_coverage")
    entries, chosen = {}, {}
    root = Path(directory)
    with tempfile.TemporaryDirectory(prefix="typed-repair-proof-") as temporary:
        for number, source in enumerate(sources):
            c.require(set(source.get("documents", {})) == set(DOCUMENTS)
                      and source.get("overlay_sha256") == source_pins[source["name"]]["overlay_sha256"],
                      "typed_union_source_documents_missing")
            target = Path(temporary) / str(number); target.mkdir()
            for name, document in source["documents"].items():
                c.require(isinstance(document.get("text"), str) and c.HASH.fullmatch(document.get("sha256", "")),
                          "typed_union_document_pin_invalid")
                raw = document["text"].encode("utf-8")
                c.require(c.sha(raw) == document["sha256"], "typed_union_original_document_changed")
                strict_json(raw); c.atomic(target / name, raw)
            _, original = read(target / "repair-overlay.json")
            c.require(c.sha((target / "repair-overlay.json").read_bytes()) == source["overlay_sha256"]
                      and (original.get("schema") == r.OVERLAY_SCHEMA or
                           (original.get("schema") == OVERLAY_SCHEMA and original.get("overlay_kind") == "clarity")),
                      "typed_union_input_must_be_seed_or_direct_clarity")
            for entry in original.get("entries", []):
                ident = entry.get("id")
                c.require(ident in jobs and ident not in entries, "typed_union_duplicate_or_unknown_source")
                for suffix in SUFFIXES:
                    c.atomic(target / (ident + suffix), c.regular(root / (ident + suffix)).read_bytes())
            verified, current, _ = r.load_overlay(target, source["overlay_sha256"], data_dir, decode=decode)
            pin = source_pins[source["name"]]
            io.artifact_spec(pin.get("artifact"))
            c.require(type(pin["artifact"].get("bytes")) is int and pin["artifact"]["bytes"] > 0
                      and pin.get("kind") in ("approved", "candidates", "clarity_candidates")
                      and all(pin.get(key) == verified.get(key) for key in
                              ("request_sha256", "review_sha256", "audit_sha256", "baseline_report_sha256"))
                      and pin.get("selected_ids") == sorted(current)
                      and pin.get("selected_seeds") == {ident:entry["seed"] for ident, entry in sorted(current.items())},
                      "typed_union_source_provenance_changed")
            if pin["kind"] != "approved":
                c.require(pin.get("request_input", {}).get("sha256") == verified["request_sha256"]
                          and pin.get("review_input", {}).get("sha256") == verified["review_sha256"],
                          "typed_union_explicit_documents_changed")
            if pin["kind"] == "clarity_candidates":
                c.require(verified.get("overlay_kind") == "clarity" and verified.get("candidate_artifact") == pin["artifact"],
                          "typed_union_clarity_artifact_role_changed")
            elif pin["kind"] == "candidates":
                c.require(verified["schema"] == r.OVERLAY_SCHEMA, "typed_union_legacy_candidate_kind_changed")
            if verified["schema"] == r.OVERLAY_SCHEMA:
                selected, _ = importlib.import_module("repair-union").seed_evidence(target, verified, current, data_dir, plan)
                kind = "seed"
            else:
                c.require(pin.get("selected_variants") == {ident:entry["variant_id"] for ident, entry in sorted(current.items())},
                          "typed_union_selected_variants_changed")
                selected, _ = describe_clarity(target, verified, current); kind = "clarity"
            for row in selected:
                ident = row["id"]
                c.require(ident not in entries, "typed_union_duplicate_source_id")
                entry = variant_entry(jobs[ident], row["entry"], kind)
                entry.update(source_input=source["name"], source_overlay_sha256=source["overlay_sha256"])
                entries[ident], chosen[ident] = entry, row
    request_sha = c.sha(request_raw)
    common = dict(request_sha256=request_sha, corpus_sha256=plan["corpus_sha256"], new_content_approval_performed=False)
    baseline = dict(schema="chagok-bora-typed-repair-baseline/v1", complete=True, **common,
                    clips=[chosen[ident]["baseline"] for ident in sorted(chosen)])
    audit = dict(schema="chagok-bora-typed-repair-audit/v1", complete=True, automatic_approval=False, **common,
                 preserved_records=[dict(id=ident, source_input=entries[ident]["source_input"],
                                         record=chosen[ident]["record"]) for ident in sorted(chosen)])
    review = dict(schema="chagok-bora-typed-union-review/v1", decision="preserve_existing_approvals", **common,
        selections=[dict(id=ident, variant_kind=entry["variant_kind"], variant_id=entry["variant_id"],
                         source_input=entry["source_input"], source_overlay_sha256=entry["source_overlay_sha256"],
                         reason=entry["review_reason"]) for ident, entry in sorted(entries.items())])
    docs = {"repair-request.json": request_raw, "repair-baseline.json": c.encoded(baseline),
            "repair-audit.json": c.encoded(audit), "repair-review.json": c.encoded(review)}
    overlay = dict(schema=OVERLAY_SCHEMA, overlay_kind="union", variant_kinds=sorted({e["variant_kind"] for e in entries.values()}),
        status="approved", automatic_approval=False, version=c.VERSION, plan_sha256=plan_sha,
        corpus_sha256=plan["corpus_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
        recognizer_sha256=canonical["recognizer_sha256"], clarity_request_sha256=CLARITY_REQUEST_SHA,
        clarity_script_sha256=CLARITY_SCRIPT_SHA, request_sha256=request_sha,
        review_sha256=c.sha(docs["repair-review.json"]), audit_sha256=c.sha(docs["repair-audit.json"]),
        baseline_report_sha256=c.sha(docs["repair-baseline.json"]), union_provenance_sha256=canonical["union_provenance_sha256"],
        entries=[entries[ident] for ident in sorted(entries)])
    docs["repair-overlay.json"] = c.encoded(overlay)
    return overlay, docs, entries, jobs


def write_union(ctx, loaded_inputs, selected, provenance, output_dir, *, decode=True):
    sources = []
    for loaded in loaded_inputs:
        directory = loaded["chosen"][0]["directory"]
        source = dict(name=loaded["provenance"]["name"], overlay_sha256=loaded["provenance"]["overlay_sha256"], documents={})
        for name in DOCUMENTS:
            raw = c.regular(Path(directory) / name, 64 * 1024 * 1024).read_bytes()
            strict_json(raw)
            source["documents"][name] = dict(text=raw.decode("utf-8"), sha256=c.sha(raw))
        sources.append(source)
    canonical = dict(schema=UNION_SCHEMA, version=c.VERSION, plan_sha256=ctx["identity"]["plan_sha256"],
        corpus_sha256=ctx["plan"]["corpus_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
        recognizer_sha256=ctx["identity"]["recognizer_sha256"], clarity_request_sha256=CLARITY_REQUEST_SHA,
        clarity_script_sha256=CLARITY_SCRIPT_SHA, new_content_approval_performed=False, synthesis_performed=False,
        asr_performed=False, union_provenance=provenance, union_provenance_sha256=c.sha(c.encoded(provenance)), sources=sources)
    request_raw = c.encoded(canonical)
    c.require(len(request_raw) <= 64 * 1024 * 1024, "typed_union_embedded_documents_too_large")
    output = Path(output_dir); output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".typed-repair-union-", dir=output.parent))
    try:
        for ident, row in sorted(selected.items()):
            for suffix in SUFFIXES:
                c.atomic(temporary / (ident + suffix), c.regular(row["directory"] / (ident + suffix)).read_bytes())
        overlay, documents, entries, _ = union_expected(request_raw, temporary, ctx["data_dir"], decode=decode)
        c.require(set(entries) == set(selected), "typed_union_selection_changed")
        for name in DOCUMENTS:
            immutable(temporary / name, documents[name])
        digest = c.sha(documents["repair-overlay.json"])
        r.load_overlay(temporary, digest, ctx["data_dir"], decode=False)
        receipt = dict(schema="chagok-bora-repair-union-result/v1", complete=True, overlay_sha256=digest,
            root_union_request_sha256=ctx["identity"]["request_sha256"], canonical_request_sha256=c.sha(request_raw),
            union_provenance_sha256=canonical["union_provenance_sha256"], source_commit=ctx["identity"]["source_commit"],
            workflow_run_id=ctx["identity"]["workflow_run_id"], inputs=len(sources), selected_clips=len(entries),
            overlay_schema=OVERLAY_SCHEMA, overlay_basename_count=1, source_audio_receipt_model_and_asr_hashes_preserved=True,
            automatic_approval=False, publication_approved=False, synthesis_performed=False, asr_performed=False,
            provenance_binding="Exact source approval document bytes are embedded in the canonical request.")
        immutable(temporary / "repair-union-request.json", ctx["raw"])
        immutable(temporary / "repair-union-provenance.json", c.encoded(provenance))
        immutable(temporary / "repair-union-receipt.json", c.encoded(receipt))
        c.require(not output.exists(), "typed_union_output_exists")
        temporary.replace(output)
        return receipt
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def load_overlay(directory, expected_sha, data_dir, *, decode=True):
    root = Path(directory)
    raw, overlay = read(root / "repair-overlay.json")
    c.require(c.HASH.fullmatch(expected_sha or "") and c.sha(raw) == expected_sha
              and overlay.get("schema") == OVERLAY_SCHEMA, "typed_overlay_hash_or_schema_changed")
    if overlay.get("overlay_kind") == "clarity":
        expected, documents, _, jobs = clarity_materials(root / "repair-request.json", data_dir, root,
            root / "repair-review.json", flat=True, decode=decode)
        entries = {row["id"]: row for row in expected["entries"]}
    else:
        c.require(overlay.get("overlay_kind") == "union", "typed_overlay_kind_invalid")
        expected, documents, entries, jobs = union_expected(c.regular(root / "repair-request.json", 64 * 1024 * 1024).read_bytes(),
                                                           root, data_dir, decode=decode)
    c.require(overlay == expected and all(c.regular(root / name, 64 * 1024 * 1024).read_bytes() == value
                                        for name, value in documents.items()), "typed_overlay_document_or_entry_changed")
    return overlay, entries, jobs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("request", "data-dir", "candidates-dir", "review", "output-dir"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    print(json.dumps(approve(args.request, args.data_dir, args.candidates_dir, args.review, args.output_dir)))


if __name__ == "__main__":
    main()
