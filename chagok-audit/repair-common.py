"""Hash-bound, exact-source seed candidates and explicitly approved repair overlays.

The original renderer and default checkpoint validator are never edited. An
alternate seed is visible only for the exact (ID, language, text) tuple inside
a short-lived context, and every overlay read additionally requires its approved
MP3, receipt, recipe and independent-ASR hashes.
"""
from __future__ import annotations
from contextlib import contextmanager
import importlib
import json
from pathlib import Path

c = importlib.import_module("bake-common")
asr = importlib.import_module("asr-audit")
import render_corpus as renderer
import publish_batches as storage

ROOT = Path(__file__).resolve().parent
REQUEST_SCHEMA = "chagok-bora-repair-request/v1"
OVERLAY_SCHEMA = "chagok-bora-approved-repairs/v1"
BASE_OVERRIDES = dict(renderer.SEED_OVERRIDES)


@contextmanager
def exact_seeds(pairs):
    c.require(renderer.SEED_OVERRIDES == BASE_OVERRIDES, "nested_or_leaked_seed_context")
    overrides = {}
    for job, seed in pairs:
        c.require(type(seed) is int and 0 < seed < 2 ** 31, "repair_seed_invalid")
        key = job["id"], job["language"], job["text"]
        c.require(key not in overrides, "duplicate_seed_override")
        overrides[key] = seed
    renderer.SEED_OVERRIDES.update(overrides)
    try:
        yield
    finally:
        renderer.SEED_OVERRIDES.clear()
        renderer.SEED_OVERRIDES.update(BASE_OVERRIDES)


def recipe(job, seed):
    result = renderer.recipe_for(job["language"], job)
    result["seed"] = seed
    return result


def request(path, data_dir):
    raw, value = c.read_json(path)
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    c.require(value.get("schema") == REQUEST_SCHEMA and value.get("version") == c.VERSION
              and value.get("plan_sha256") == plan_sha and value.get("corpus_sha256") == plan["corpus_sha256"]
              and value.get("reviewed_input_sha256") == plan["reviewed_input_sha256"]
              and value.get("renderer_sha256") == c.BASE_RENDERER_SHA
              and value.get("recognizer_sha256") == c.sha((ROOT / "asr-audit.py").read_bytes())
              and value.get("authorized_to_generate") is True and value.get("candidate_only") is True
              and value.get("automatic_approval") is False and value.get("max_attempts_per_seed") == 1
              and value.get("asr_models") == ["small", "turbo"] and value.get("always_run_both_asr") is True,
              "repair_request_contract")
    cases = value.get("cases")
    c.require(isinstance(cases, list) and 0 < len(cases) <= len(jobs), "repair_cases_invalid")
    by_id = {}
    for case in cases:
        ident, seeds = case.get("id"), case.get("seeds")
        c.require(ident in jobs and ident not in by_id and case.get("source_sha256") == renderer.source_hash(jobs[ident])
                  and c.HASH.fullmatch(case.get("original_mp3_sha256", ""))
                  and case.get("baseline_recipe_sha256") == renderer.digest(renderer.recipe_for(jobs[ident]["language"], jobs[ident]))
                  and isinstance(seeds, list) and 1 <= len(seeds) <= 3 and len(seeds) == len(set(seeds))
                  and all(type(seed) is int and 0 < seed < 2 ** 31
                          and seed != renderer.seed_for(jobs[ident]) for seed in seeds), "repair_case_mismatch")
        by_id[ident] = case
    return c.sha(raw), value, plan, jobs, by_id


def baseline_pair(directory, job, case):
    pair = storage.ready_pair(directory, job)
    c.require(pair is not None and c.sha(pair[1]) == case["original_mp3_sha256"], "repair_baseline_audio_mismatch")
    receipt = json.loads(pair[0])
    c.require(receipt.get("recipe_sha256") == case["baseline_recipe_sha256"]
              and c.HASH.fullmatch(receipt.get("model_asset_manifest_sha256", "")), "repair_baseline_recipe_or_model_mismatch")
    return pair, receipt


def candidate_directory(root, seed):
    c.require(type(seed) is int and 0 < seed < 2 ** 31, "repair_seed_invalid")
    return Path(root) / f"seed-{seed}"


def candidate_pair(directory, job, seed, pins=None, decode=True):
    directory = Path(directory)
    receipt_raw = c.regular(directory / (job["id"] + ".receipt.json")).read_bytes()
    audio_raw = c.regular(directory / (job["id"] + ".mp3")).read_bytes()
    actual = dict(id=job["id"], seed=seed, mp3_sha256=c.sha(audio_raw), mp3_bytes=len(audio_raw),
                  receipt_sha256=c.sha(receipt_raw), recipe_sha256=renderer.digest(recipe(job, seed)))
    if pins is not None:
        c.require(all(pins.get(key) == val for key, val in actual.items()), "repair_approved_payload_mismatch")
    with exact_seeds([(job, seed)]):
        receipt = storage.check_pair(job, receipt_raw, audio_raw)
        checked = renderer.verify_clip(directory, job, decode=decode)
        c.require(checked is not None and receipt.get("seed") == seed, "repair_signal_decode_or_seed_failed")
    c.require(c.HASH.fullmatch(receipt.get("model_asset_manifest_sha256", "")), "repair_model_provenance_missing")
    actual.update(source_sha256=renderer.source_hash(job), model_asset_manifest_sha256=receipt["model_asset_manifest_sha256"])
    return receipt_raw, audio_raw, actual


def asr_path(root, seed, model, ident):
    c.require(model in ("small", "turbo"), "repair_asr_model_invalid")
    return candidate_directory(root, seed) / ("asr-" + model) / (ident + ".asr.json")


def check_asr(raw, job, audio_hash, model):
    row = json.loads(raw)
    attempts = row.get("attempts")
    c.require(row.get("id") == job["id"] and row.get("source_sha256") == job["id"]
              and row.get("source") == job["text"] and row.get("language") == job["lang"]
              and row.get("mp3_sha256") == audio_hash and row.get("prompt_used") is False
              and isinstance(attempts, list) and len(attempts) == 1, "repair_asr_source_mismatch")
    attempt = attempts[0]
    c.require(attempt.get("model") == model and attempt.get("revision") == asr.MODELS[model]["revision"]
              and isinstance(attempt.get("text"), str), "repair_asr_model_mismatch")
    exact = asr.normalized(job["text"]) == asr.normalized(attempt["text"])
    c.require(attempt.get("exact_normalized") is exact, "repair_asr_exact_claim_invalid")
    return dict(model=model, revision=attempt["revision"], text=attempt["text"],
                exact_normalized=exact, sha256=c.sha(raw), mp3_sha256=audio_hash)


def load_overlay(directory, expected_sha, data_dir, *, decode=True):
    directory = Path(directory)
    raw, overlay = c.read_json(directory / "repair-overlay.json")
    if overlay.get("schema") == "chagok-bora-approved-repairs/v2":
        return typed_support().load_overlay(directory, expected_sha, data_dir, decode=decode)
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    c.require(c.HASH.fullmatch(expected_sha or "") and c.sha(raw) == expected_sha
              and overlay.get("schema") == OVERLAY_SCHEMA and overlay.get("status") == "approved"
              and overlay.get("automatic_approval") is False and overlay.get("plan_sha256") == plan_sha
              and overlay.get("corpus_sha256") == plan["corpus_sha256"]
              and overlay.get("renderer_sha256") == c.BASE_RENDERER_SHA, "repair_overlay_contract")
    evidence = {}
    for filename, field in (("repair-request.json", "request_sha256"),
                            ("repair-review.json", "review_sha256"),
                            ("repair-audit.json", "audit_sha256"),
                            ("repair-baseline.json", "baseline_report_sha256")):
        evidence_raw, value = c.read_json(directory / filename)
        c.require(c.sha(evidence_raw) == overlay.get(field), "repair_overlay_provenance_hash_mismatch")
        evidence[filename] = value
    review = evidence["repair-review.json"]
    c.require(review.get("schema") == "chagok-bora-repair-review/v1"
              and review.get("request_sha256") == overlay["request_sha256"]
              and review.get("audit_sha256") == overlay["audit_sha256"], "repair_overlay_review_binding")
    decisions = {row["id"]: row for row in review.get("decisions", [])}
    c.require(len(decisions) == len(review.get("decisions", [])), "repair_overlay_duplicate_review")
    entries = overlay.get("entries")
    c.require(isinstance(entries, list) and entries, "repair_overlay_empty")
    by_id = {}
    for entry in entries:
        ident = entry.get("id")
        c.require(ident in jobs and ident not in by_id and entry.get("source_sha256") == renderer.source_hash(jobs[ident])
                  and entry.get("approval_basis") == "both_normalized_exact"
                  and isinstance(entry.get("review_reason"), str) and bool(entry["review_reason"].strip())
                  and c.HASH.fullmatch(entry.get("original_mp3_sha256", ""))
                  and entry.get("seed") != renderer.seed_for(jobs[ident]), "repair_overlay_entry_invalid")
        decision = decisions.get(ident, {})
        c.require(decision.get("decision") == "approve" and decision.get("seed") == entry["seed"]
                  and decision.get("mp3_sha256") == entry["mp3_sha256"]
                  and decision.get("reason") == entry["review_reason"], "repair_overlay_explicit_approval_missing")
        _, _, actual = candidate_pair(directory, jobs[ident], entry["seed"], entry, decode=decode)
        c.require(actual["model_asset_manifest_sha256"] == entry.get("model_asset_manifest_sha256"),
                  "repair_overlay_model_mismatch")
        for model in ("small", "turbo"):
            evidence = c.regular(directory / (ident + "." + model + ".asr.json")).read_bytes()
            checked = check_asr(evidence, jobs[ident], entry["mp3_sha256"], model)
            c.require(checked["exact_normalized"] is True and checked == entry.get("asr", {}).get(model),
                      "repair_overlay_independent_asr_not_exact")
        by_id[ident] = entry
    c.require(set(by_id) == set(decisions), "repair_overlay_approval_coverage")
    return overlay, by_id, jobs


def approved_pair(directory, job, entries, *, decode=False):
    """Strict baseline validator by default; exact approved hashes for repaired IDs."""
    entry = entries.get(job["id"])
    if entry is None:
        pair = storage.ready_pair(directory, job)
        c.require(pair is not None, "baseline_clip_missing")
        return pair
    if entry.get("variant_kind") == "clarity":
        return typed_support().approved_pair(directory, job, entry, decode=decode)
    c.require(entry.get("variant_kind") in (None, "seed"), "repair_unknown_variant_kind")
    if entry.get("variant_kind") == "seed":
        expected = recipe(job, entry["seed"])
        c.require(entry.get("recipe") == expected
                  and entry.get("instruction_sha256") == c.sha(expected["instruct"].encode())
                  and entry.get("variant_id") == renderer.digest(dict(id=job["id"],
                      source_sha256=renderer.source_hash(job), recipe_sha256=renderer.digest(expected))),
                  "repair_typed_seed_identity_changed")
    receipt, audio, _ = candidate_pair(directory, job, entry["seed"], entry, decode=decode)
    return receipt, audio


def typed_support():
    # The diagnostic module captures baseline functions at import; never import
    # it for the first time from inside a seed/instruction override context.
    c.require(renderer.SEED_OVERRIDES == BASE_OVERRIDES and all(
        getattr(renderer, name).__module__ == renderer.__name__
        and getattr(renderer, name).__name__ == name
        for name in ("style_for", "seed_for", "recipe_for")), "typed_support_requires_baseline_context")
    return importlib.import_module("repair-clarity-approve")


def inventory_variant_fields(entry):
    """Legacy inventory bytes stay identical; typed selections retain their kind."""
    kind = entry.get("variant_kind")
    if kind is None:
        return {}
    c.require(kind in ("seed", "clarity") and all(c.HASH.fullmatch(entry.get(key, "")) for key in
              ("variant_id", "recipe_sha256", "instruction_sha256")), "repair_inventory_variant_invalid")
    result = dict(repair_variant_kind=kind, repair_variant_id=entry["variant_id"],
                  repair_recipe_sha256=entry["recipe_sha256"], repair_instruction_sha256=entry["instruction_sha256"])
    if kind == "clarity":
        c.require(all(c.HASH.fullmatch(entry.get(key, "")) for key in
                  ("clarity_request_sha256", "clarity_script_sha256")), "repair_inventory_clarity_pin_missing")
        result.update(repair_clarity_request_sha256=entry["clarity_request_sha256"],
                      repair_clarity_script_sha256=entry["clarity_script_sha256"])
    return result
