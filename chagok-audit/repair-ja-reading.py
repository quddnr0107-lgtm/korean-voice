"""Eight isolated Japanese synthesis-input diagnostics; never approve or publish.

The canonical/display job never becomes the renderer's input job. The unchanged
renderer receives a separate, hash-identified kana input and issues its ordinary
receipt for that actual input. A second binding document relates that genuine
receipt and MP3 to the reviewed source, exact substitutions, request and variant.
Both fixed recognizers receive only the audio path and language. Reading checks
are reported separately and cannot promote a candidate to an approved repair.
"""
from __future__ import annotations

import argparse
import copy
import gc
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import signal
import time

r = importlib.import_module("repair-common")
full = importlib.import_module("asr-full-run")
ja = importlib.import_module("asr-japanese-reading")
c, renderer, storage = r.c, r.renderer, r.storage
ROOT = Path(__file__).resolve().parent
SCHEMA = "chagok-bora-ja-reading-request/v1"
PROPOSALS_SHA = "1e839d5913e3ea86e1d15d5837bb637923f9025cd903388abd0af2408a76d2be"
TRIAGE_SHA = "c3c9cc21c2df5d1afe64dc21865f2e72896e6d2da801665e675d4a2b9db453ce"
SEEDS = (7319, 9601)
TARGETS = (("定規", "じょうぎ"), ("絆創膏", "ばんそうこう"),
           ("象牙色", "ぞうげいろ"), ("深紅", "しんく"),
           ("桟橋", "さんばし"), ("船着き場", "ふなつきば"),
           ("青銅色", "せいどうしょく"), ("懐中電灯", "かいちゅうでんとう"))
NO_ACTION = dict(candidate_only=True, automatic_approval=False, production_eligible=False,
                 publication_allowed=False, publish_audio=False, deploy=False,
                 audio_listened=False)
BASE_FUNCTIONS = (renderer.style_for, renderer.seed_for, renderer.recipe_for)
BASE_CONFIG = copy.deepcopy({key: getattr(renderer, key) for key in
    ("MODEL", "REVISION", "STYLE", "SAMPLING", "PACKAGES", "SEED", "SEED_OVERRIDES", "SAMPLE_RATE", "MAX_NEW_TOKENS")})


def untouched():
    c.require((renderer.style_for, renderer.seed_for, renderer.recipe_for) == BASE_FUNCTIONS
              and all(getattr(renderer, key) == value for key, value in BASE_CONFIG.items())
              and c.sha(Path(renderer.__file__).read_bytes()) == c.BASE_RENDERER_SHA,
              "reading_original_renderer_context_changed")


def no_credentials():
    c.require(not any(os.environ.get(key) for key in
              ("GITHUB_TOKEN", "GH_TOKEN", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN")),
              "reading_worker_has_credentials")


def dependencies():
    return {name: c.sha((ROOT / name).read_bytes()) for name in
            ("repair-common.py", "bake-common.py", "asr-audit.py", "asr-full-run.py", "asr-japanese-reading.py")}


def proposals():
    raw, value = c.read_json(ROOT / "japanese-tts-reading-proposals.json")
    c.require(c.sha(raw) == PROPOSALS_SHA and value.get("proposal_count") == 52
              and value.get("source_changed") is False and value.get("automatic_approval") is False,
              "reading_frozen_proposals_changed")
    rows = value.get("proposals", [])
    result = {row["id"]: row for row in rows}
    c.require(len(rows) == len(result) == 52, "reading_proposal_coverage_changed")
    return result


def apply_mappings(text, mappings, catalog):
    """Apply only declared, exact, nonoverlapping source spans; no normalization."""
    c.require(isinstance(text, str) and isinstance(mappings, list) and mappings,
              "reading_mapping_invalid")
    pieces, end = [], 0
    for row in mappings:
        start, stop = row.get("start"), row.get("end")
        p = catalog.get(row.get("proposal_id"), {})
        c.require(type(start) is int and type(stop) is int and end <= start < stop <= len(text),
                  "reading_mapping_overlap_or_bounds")
        c.require(row.get("source_fragment") == p.get("display_source_fragment")
                  and row.get("input_fragment") == p.get("proposed_synthesis_input_fragment")
                  and row.get("proposal_document_sha256") == PROPOSALS_SHA
                  and text[start:stop] == row["source_fragment"], "reading_unreviewed_or_inexact_substitution")
        for longer in p.get("do_not_match_inside", []):
            c.require(not any(m.start() <= start and stop <= m.end()
                              for m in re.finditer(re.escape(longer), text)),
                      "reading_partial_compound_substitution")
        pieces.extend((text[end:start], row["input_fragment"])); end = stop
    pieces.append(text[end:])
    result = "".join(pieces)
    c.require(result != text and "\x00" not in result and len(result) <= 2000,
              "reading_input_not_a_distinct_valid_text")
    return result


def mapping_for(job, catalog):
    term = job["text"][:-1]
    c.require((term, dict(TARGETS).get(term)) in TARGETS and job["text"] == term + "。"
              and job["lang"] == "ja" and job["language"] == "Japanese"
              and job["id"] == c.job_id("ja", job["text"]), "reading_source_outside_eight_targets")
    matches = [row for row in catalog.values() if row["display_source_fragment"] == term
               and row["proposed_synthesis_input_fragment"] == dict(TARGETS)[term]]
    c.require(len(matches) == 1, "reading_target_mapping_missing")
    p = matches[0]
    eligible = [row for row in p["eligible_remaining_originals"] if row["id"] == job["id"]]
    c.require(len(eligible) == 1 and eligible[0]["source_fragment_spans_unicode_codepoints"] == [[0, len(term)]],
              "reading_source_not_in_reviewed_mapping_scope")
    return [dict(proposal_id=p["id"], proposal_document_sha256=PROPOSALS_SHA,
                 source_fragment=term, input_fragment=dict(TARGETS)[term], start=0, end=len(term))]


def input_job(job, mappings, catalog):
    text = apply_mappings(job["text"], mappings, catalog)
    return dict(id=c.job_id("ja", text), lang="ja", language="Japanese", text=text)


def variant(job, mappings, seed, catalog):
    untouched()
    c.require(type(seed) is int and seed in SEEDS, "reading_seed_outside_two_attempts")
    generated = input_job(job, mappings, catalog)
    original_recipe = renderer.recipe_for(job["language"], job)
    c.require(renderer.recipe_for(generated["language"], generated) == original_recipe,
              "reading_input_changed_baseline_recipe")
    recipe = copy.deepcopy(original_recipe); recipe["seed"] = seed
    identity = dict(canonical_id=job["id"], canonical_source_sha256=renderer.source_hash(job),
                    synthesis_input_id=generated["id"], synthesis_input_source_sha256=renderer.source_hash(generated),
                    mappings_sha256=renderer.digest(mappings), proposal_document_sha256=PROPOSALS_SHA,
                    recipe_sha256=renderer.digest(recipe))
    return dict(variant_kind="explicit_japanese_reading_diagnostic", variant_id=renderer.digest(identity),
                seed=seed, recipe=recipe, input_job=generated, **identity)


def original_jobs():
    path = c.UPSTREAM / "corpus.json.gz"
    return c.original_jobs(corpus_path=path) if path.exists() else c.original_jobs(
        sentences_path=ROOT.parent / "chagok-radio" / "sentences.json")


def source_pins(plan):
    raw, value = c.read_json(ROOT / "asr-ja-followup-request.json")
    c.require(value.get("schema") == "chagok-ja-followup-request/v1"
              and value.get("corpus_sha256") == plan["corpus_sha256"]
              and value.get("reviewed_input_sha256") == plan["reviewed_input_sha256"],
              "reading_original_followup_changed")
    rows = value.get("cases", [])
    pins = {row["id"]: row["original"] for row in rows}
    c.require(len(pins) == len(rows), "reading_original_duplicate_pin")
    return c.sha(raw), pins


def case_identity(job, pin, catalog):
    mappings = mapping_for(job, catalog)
    proposal = catalog[mappings[0]["proposal_id"]]
    scope = next(row for row in proposal["eligible_remaining_originals"] if row["id"] == job["id"])
    c.require(scope["mp3_sha256"] == pin["mp3_sha256"], "reading_reviewed_audio_pin_changed")
    return dict(id=job["id"], lang="ja", language="Japanese", text=job["text"],
                canonical_source_sha256=renderer.source_hash(job), display_text=job["text"],
                original_mp3_sha256=pin["mp3_sha256"], original_receipt_sha256=pin["receipt_sha256"],
                baseline_recipe_sha256=renderer.digest(renderer.recipe_for("Japanese", job)),
                mappings=mappings, mappings_sha256=renderer.digest(mappings),
                variants=[variant(job, mappings, seed, catalog) for seed in SEEDS])


def request(path, data_dir):
    untouched()
    raw, value = c.read_json(path)
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    followup_sha, originals = source_pins(plan); catalog = proposals()
    c.require(value.get("schema") == SCHEMA and value.get("version") == c.VERSION
              and value.get("plan_sha256") == plan_sha and value.get("corpus_sha256") == plan["corpus_sha256"]
              and value.get("reviewed_input_sha256") == plan["reviewed_input_sha256"]
              and value.get("renderer_sha256") == c.BASE_RENDERER_SHA
              and value.get("script_sha256") == c.sha(Path(__file__).read_bytes())
              and value.get("dependencies_sha256") == dependencies()
              and value.get("proposal_document_sha256") == PROPOSALS_SHA
              and value.get("original_followup_sha256") == followup_sha
              and value.get("original_triage_sha256") == TRIAGE_SHA
              and value.get("authorized_to_generate") is True
              and value.get("changed_recipe_fields") == ["seed"]
              and value.get("changed_synthesis_field") == "text"
              and value.get("display_source_unchanged") is True
              and value.get("max_attempts_per_variant") == 1
              and value.get("always_run_both_asr") is True
              and value.get("asr_models") == r.asr.MODELS
              and value.get("asr_runtime") == full.RUNTIME and value.get("asr_settings") == full.SETTINGS
              and value.get("approval_policy") == "diagnostic_only_no_overlay_support"
              and all(value.get(k) is v for k, v in NO_ACTION.items()), "reading_request_contract")
    expected = {c.job_id("ja", term + "。") for term, _ in TARGETS}
    rows = value.get("cases")
    c.require(isinstance(rows, list) and len(rows) == 8 and {row.get("id") for row in rows} == expected,
              "reading_exact_eight_sources_required")
    cases = {}
    for row in rows:
        ident = row["id"]
        c.require(ident in jobs and ident in originals, "reading_original_source_missing")
        core = case_identity(jobs[ident], originals[ident], catalog)
        c.require(all(row.get(k) == v for k, v in core.items()), "reading_case_identity_changed")
        proof = row.get("observed_original_asr", {})
        c.require(proof.get("source") == jobs[ident]["text"] and proof.get("id") == ident
                  and proof.get("mp3_sha256") == originals[ident]["mp3_sha256"]
                  and proof.get("receipt_sha256") == originals[ident]["receipt_sha256"],
                  "reading_original_trigger_identity_changed")
        for model in proof.get("models", {}).values():
            if model.get("text") is not None:
                c.require(model.get("transcript_sha256") == c.sha(model["text"].encode()),
                          "reading_original_transcript_hash_changed")
        cases[ident] = row
    return c.sha(raw), value, plan, jobs, cases


def prior_clarity_evidence():
    """Observed same-word evidence, explicitly from a different full sentence."""
    root = ROOT / "repair-clarity-evidence"
    path = root / "candidates" / "clarity-audit.json"
    raw, audit = c.read_json(path)
    _, run = c.read_json(root / "run-metadata.json")
    _, artifact = c.read_json(root / "artifact-metadata.json")
    rows = [row for row in audit["records"] if row.get("text") == "私の青い定規が見つかったよ。"]
    c.require(len(rows) == 2 and {row["seed"] for row in rows} == set(SEEDS),
              "reading_known_clarity_evidence_missing")
    clarity = importlib.import_module("repair-clarity")
    for row in rows:
        job = dict(id=row["id"], lang="ja", language="Japanese", text=row["text"])
        selected = clarity.variant(job, row["seed"])
        directory = clarity.candidate_directory(root / "candidates", selected)
        pins = clarity.candidate_pair(directory, job, selected, row["model_asset_manifest_sha256"])
        c.require(pins["mp3_sha256"] == row["mp3_sha256"] and pins["receipt_sha256"] == row["receipt_sha256"],
                  "reading_known_clarity_payload_changed")
        for name in ("small", "turbo"):
            checked = r.check_asr(c.regular(directory / ("asr-" + name) / (job["id"] + ".asr.json")).read_bytes(),
                                  job, row["mp3_sha256"], name)
            c.require(checked == row["asr"][name] and not checked["exact_normalized"],
                      "reading_known_clarity_transcript_changed")
    return dict(scope="same_lexical_target_in_another_sentence_not_this_L1_audio",
                source="私の青い定規が見つかったよ。", audit_sha256=c.sha(raw),
                run_id=run.get("id"), source_commit=run.get("head_sha"), artifact=artifact,
                records=rows, automatic_approval=False)


def make_request(data_dir, output):
    untouched()
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    followup_sha, originals = source_pins(plan); catalog = proposals()
    raw, triage = c.read_json(ROOT / "asr-ja-remaining-432-triage.json")
    c.require(c.sha(raw) == TRIAGE_SHA, "reading_original_triage_changed")
    evidence = {row["id"]: row for row in triage["results"]}
    known = prior_clarity_evidence()
    cases = []
    for term, _ in TARGETS:
        ident = c.job_id("ja", term + "。"); old = evidence[ident]
        case = case_identity(jobs[ident], originals[ident], catalog)
        case.update(classification="observed_ASR_disagreement_not_confirmed_audio_defect",
                    observed_original_asr={k: old[k] for k in
                        ("id", "source", "source_sha256", "mp3_sha256", "receipt_sha256", "references", "models")},
                    prior_regeneration_observed=term == "定規",
                    prior_regeneration_evidence=known if term == "定規" else None)
        cases.append(case)
    value = dict(schema=SCHEMA, version=c.VERSION, request_id="chagok-ja-eight-reading-input-20261130-01",
                 plan_sha256=plan_sha, corpus_sha256=plan["corpus_sha256"],
                 reviewed_input_sha256=plan["reviewed_input_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
                 script_sha256=c.sha(Path(__file__).read_bytes()), dependencies_sha256=dependencies(),
                 proposal_document_sha256=PROPOSALS_SHA, original_followup_sha256=followup_sha,
                 original_triage_sha256=TRIAGE_SHA, authorized_to_generate=True,
                 changed_recipe_fields=["seed"], changed_synthesis_field="text", display_source_unchanged=True,
                 max_attempts_per_variant=1, always_run_both_asr=True, asr_models=r.asr.MODELS,
                 asr_runtime=full.RUNTIME, asr_settings=full.SETTINGS,
                 approval_policy="diagnostic_only_no_overlay_support", cases=cases, **NO_ACTION)
    c.write_json(output, value); request(output, data_dir)
    return dict(request_sha256=c.sha(Path(output).read_bytes()), sources=8, candidates=16, **NO_ACTION)


def baseline_pair(directory, job, case):
    untouched()
    pair, receipt = r.baseline_pair(directory, job, case)
    c.require(c.sha(pair[0]) == case["original_receipt_sha256"], "reading_original_receipt_changed")
    return pair, receipt


def workflow_identity():
    return dict(workflow_source_commit=os.environ.get("GITHUB_SHA"), workflow_run_id=os.environ.get("GITHUB_RUN_ID"))


def prepare(request_path, data_dir, repo, clips_dir, output_dir):
    request_sha, value, plan, jobs, cases = request(request_path, data_dir)
    _, inventory = c.read_json(ROOT / "bake-existing-checkpoints.json")
    c.require(repo == inventory.get("repository") == "quddnr0107-lgtm/korean-voice"
              and inventory.get("release_id") == c.BASE_RELEASE_ID
              and inventory.get("corpus_sha256") == c.BASE_CORPUS_SHA, "reading_checkpoint_inventory_changed")
    original = original_jobs()
    positions = {ident: n % c.BASE_SHARDS for n, ident in enumerate(sorted(original))}
    shards = sorted({positions[ident] for ident in cases})
    api = storage.GitHub(repo)
    for shard in shards:
        storage.restore(api, {"id": c.BASE_RELEASE_ID}, c.BASE_CORPUS_SHA, original, clips_dir,
                        shard, c.BASE_SHARDS, inventory["assets"])
    output = Path(output_dir); output.mkdir(parents=True, exist_ok=True)
    c.atomic(output / "reading-request.json", Path(request_path).read_bytes())
    c.atomic(output / "reading-proposals.json", (ROOT / "japanese-tts-reading-proposals.json").read_bytes())
    clips = []
    for ident, case in cases.items():
        pair, receipt = baseline_pair(clips_dir, jobs[ident], case)
        c.atomic(output / "original-receipts" / (ident + ".receipt.json"), pair[0])
        clips.append(dict(id=ident, mp3_sha256=case["original_mp3_sha256"],
                          receipt_sha256=case["original_receipt_sha256"],
                          model_asset_manifest_sha256=receipt["model_asset_manifest_sha256"]))
    report = dict(schema="chagok-bora-ja-reading-baseline/v1", complete=True,
                  request_sha256=request_sha, corpus_sha256=plan["corpus_sha256"], original_shards=shards,
                  clips=clips, **workflow_identity(), **NO_ACTION)
    c.write_json(output / "reading-baseline.json", report)
    return report


def selected_baselines(root, request_sha, cases):
    raw, report = c.read_json(Path(root) / "reading-baseline.json")
    c.require(report.get("schema") == "chagok-bora-ja-reading-baseline/v1" and report.get("complete") is True
              and report.get("request_sha256") == request_sha
              and all(report.get(k) is v for k, v in NO_ACTION.items()), "reading_prepared_identity_changed")
    rows = {row["id"]: row for row in report.get("clips", [])}
    c.require(len(rows) == len(report["clips"]) and set(rows) == set(cases), "reading_baseline_coverage_changed")
    for ident, row in rows.items():
        c.require(row["mp3_sha256"] == cases[ident]["original_mp3_sha256"]
                  and row["receipt_sha256"] == cases[ident]["original_receipt_sha256"]
                  and c.HASH.fullmatch(row["model_asset_manifest_sha256"]), "reading_baseline_pin_changed")
        original_raw, original = c.read_json(Path(root) / "original-receipts" / (ident + ".receipt.json"))
        c.require(c.sha(original_raw) == cases[ident]["original_receipt_sha256"]
                  and original.get("id") == ident and original.get("text") == cases[ident]["text"]
                  and original.get("language") == "Japanese"
                  and original.get("mp3_sha256") == cases[ident]["original_mp3_sha256"]
                  and original.get("recipe_sha256") == cases[ident]["baseline_recipe_sha256"]
                  and original.get("model_asset_manifest_sha256") == row["model_asset_manifest_sha256"],
                  "reading_original_receipt_or_model_anchor_changed")
    c.require(c.sha(c.regular(Path(root) / "reading-request.json").read_bytes()) == request_sha,
              "reading_prepared_request_changed")
    return c.sha(raw), rows


def candidate_directory(root, selected):
    c.require(c.HASH.fullmatch(selected.get("variant_id", "")), "reading_variant_path_invalid")
    return Path(root) / ("variant-" + selected["variant_id"])


def input_pair(directory, job, case, selected, model_assets_sha, catalog, *, decode=True):
    c.require(selected == variant(job, case["mappings"], selected.get("seed"), catalog),
              "reading_variant_changed")
    raw, audio, pins = r.candidate_pair(directory, selected["input_job"], selected["seed"], decode=decode)
    receipt = json.loads(raw)
    c.require(receipt.get("text") == selected["input_job"]["text"]
              and receipt.get("text") != job["text"] and receipt.get("id") != job["id"]
              and receipt.get("recipe") == selected["recipe"]
              and receipt.get("model_asset_manifest_sha256") == model_assets_sha
              and c.HASH.fullmatch(model_assets_sha), "reading_actual_input_receipt_or_model_changed")
    return raw, audio, pins


def binding_value(job, case, selected, raw_receipt, audio, model_assets_sha, request_sha, prepared_sha):
    return dict(schema="chagok-bora-ja-reading-binding/v1", status="diagnostic_generated",
                canonical_job={k: job[k] for k in ("id", "lang", "language", "text")},
                canonical_source_sha256=renderer.source_hash(job), display_text=job["text"],
                synthesis_input_job=selected["input_job"],
                synthesis_input_source_sha256=selected["synthesis_input_source_sha256"],
                renderer_receipt_sha256=c.sha(raw_receipt), mp3_sha256=c.sha(audio), mp3_bytes=len(audio),
                variant_id=selected["variant_id"], seed=selected["seed"], recipe=selected["recipe"],
                recipe_sha256=selected["recipe_sha256"], model_asset_manifest_sha256=model_assets_sha,
                original_mp3_sha256=case["original_mp3_sha256"],
                original_receipt_sha256=case["original_receipt_sha256"],
                mappings=case["mappings"], mappings_sha256=selected["mappings_sha256"],
                proposal_document_sha256=PROPOSALS_SHA, request_sha256=request_sha,
                prepared_sha256=prepared_sha, script_sha256=c.sha(Path(__file__).read_bytes()), **NO_ACTION)


def candidate_pair(directory, job, case, selected, model_assets_sha, request_sha, prepared_sha, catalog, *, decode=True):
    raw, audio, _ = input_pair(directory, job, case, selected, model_assets_sha, catalog, decode=decode)
    expected = binding_value(job, case, selected, raw, audio, model_assets_sha, request_sha, prepared_sha)
    binding_raw, binding = c.read_json(Path(directory) / "reading-binding.json")
    c.require(binding == expected, "reading_binding_or_generated_receipt_changed")
    return dict(id=job["id"], canonical_source_sha256=renderer.source_hash(job), text=job["text"],
                synthesis_input=selected["input_job"], synthesis_input_source_sha256=selected["synthesis_input_source_sha256"],
                variant_id=selected["variant_id"], seed=selected["seed"], mp3_sha256=c.sha(audio), mp3_bytes=len(audio),
                renderer_receipt_sha256=c.sha(raw), binding_sha256=c.sha(binding_raw),
                recipe_sha256=selected["recipe_sha256"], mappings_sha256=selected["mappings_sha256"],
                model_asset_manifest_sha256=model_assets_sha)


def render(request_path, data_dir, baseline_dir, model_dir, output_dir, deadline=7200, producer_factory=None):
    no_credentials()
    request_sha, value, plan, jobs, cases = request(request_path, data_dir)
    output = Path(output_dir); catalog = proposals()
    prepared_sha, baseline = selected_baselines(output, request_sha, cases)
    for ident, case in cases.items():
        _, receipt = baseline_pair(baseline_dir, jobs[ident], case)
        c.require(receipt["model_asset_manifest_sha256"] == baseline[ident]["model_asset_manifest_sha256"],
                  "reading_restored_model_manifest_changed")
    stopped = [False]
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    for sig in handlers:
        signal.signal(sig, lambda *_: stopped.__setitem__(0, True))
    started, model, records = time.monotonic(), None, []
    report = dict(schema="chagok-bora-ja-reading-candidates/v1", request_sha256=request_sha,
                  prepared_sha256=prepared_sha, corpus_sha256=plan["corpus_sha256"],
                  expected=sum(len(case["variants"]) for case in cases.values()), complete=False,
                  records=records, **workflow_identity(), **NO_ACTION)
    def save():
        report.update(complete=len(records) == report["expected"] and all(row["status"] == "generated" for row in records),
                      elapsed_seconds=round(time.monotonic() - started, 3))
        c.write_json(output / "reading-candidates.json", report)
    save()
    try:
        for ident, case in cases.items():
            job = jobs[ident]; assets = baseline[ident]["model_asset_manifest_sha256"]
            for selected in case["variants"]:
                if stopped[0] or time.monotonic() - started >= deadline:
                    save(); return report
                directory = candidate_directory(output, selected); generated = selected["input_job"]
                try:
                    with r.exact_seeds([(generated, selected["seed"])]):
                        ready = renderer.verify_clip(directory, generated) is not None
                    if not ready:
                        if model is None:
                            untouched(); model = (producer_factory or renderer.OriginalBora)(model_dir)
                        c.require(model.assets_digest == assets, "reading_model_assets_changed")
                        with r.exact_seeds([(generated, selected["seed"])]):
                            renderer.run_shard([generated], directory, 0, 1, lambda: model,
                                soft_deadline_seconds=max(1, deadline - (time.monotonic() - started)), max_attempts=1,
                                stop_requested=lambda: stopped[0])
                    raw, audio, _ = input_pair(directory, job, case, selected, assets, catalog)
                    binding_path = directory / "reading-binding.json"
                    if not binding_path.exists():
                        c.write_json(binding_path, binding_value(job, case, selected, raw, audio, assets, request_sha, prepared_sha))
                    pins = candidate_pair(directory, job, case, selected, assets, request_sha, prepared_sha, catalog)
                    record = dict(pins, status="generated", original_mp3_sha256=case["original_mp3_sha256"], **NO_ACTION)
                except Exception as error:
                    record = dict(id=ident, variant_id=selected["variant_id"], seed=selected["seed"],
                                  status="unavailable", error=renderer.error_record(error))
                records.append(record); save()
    finally:
        for sig, previous in handlers.items():
            signal.signal(sig, previous)
        untouched(); save()
    return report


class WhisperCPU:
    def __init__(self, directory, name):
        c.require({key: importlib.metadata.version(key) for key in full.RUNTIME} == full.RUNTIME,
                  "reading_asr_runtime_changed")
        from faster_whisper import WhisperModel
        pin = r.asr.MODELS[name]; folder = Path(directory) / name
        c.require(r.asr.sha(folder / "model.bin") == pin["sha256"], "reading_asr_model_changed")
        self.engine = WhisperModel(str(folder), device="cpu", compute_type="int8", cpu_threads=4,
                                   num_workers=1, local_files_only=True)

    def transcribe(self, path, language):
        segments, _ = self.engine.transcribe(str(path), language=language, beam_size=5, temperature=0,
            condition_on_previous_text=False, vad_filter=False, word_timestamps=False)
        return "".join(segment.text for segment in segments).strip()


def asr_context(job, selected, pins, request_sha, prepared_sha, name):
    return dict(schema="chagok-bora-ja-reading-asr/v1", id=job["id"], language="ja", source=job["text"],
                source_sha256=job["id"], canonical_source_sha256=renderer.source_hash(job),
                synthesis_input_id=selected["input_job"]["id"],
                synthesis_input_source_sha256=selected["synthesis_input_source_sha256"],
                variant_id=selected["variant_id"], seed=selected["seed"],
                mp3_sha256=pins["mp3_sha256"], renderer_receipt_sha256=pins["renderer_receipt_sha256"],
                binding_sha256=pins["binding_sha256"], mappings_sha256=selected["mappings_sha256"],
                request_sha256=request_sha, prepared_sha256=prepared_sha,
                model_pins=r.asr.MODELS[name], runtime=full.RUNTIME, settings=full.SETTINGS,
                prompt_used=False, hotwords_used=False, expected_text_passed_to_recognizer=False,
                reading_helper_sha256=c.sha((ROOT / "asr-japanese-reading.py").read_bytes()), **NO_ACTION)


def check_asr(raw, job, selected, pins, request_sha, prepared_sha, name):
    row = json.loads(raw)
    expected = asr_context(job, selected, pins, request_sha, prepared_sha, name)
    c.require(all(row.get(k) == v and (not isinstance(v, bool) or row.get(k) is v) for k, v in expected.items()),
              "reading_asr_binding_changed")
    checked = r.check_asr(raw, job, pins["mp3_sha256"], name)
    text = checked["text"]
    c.require(len(text) <= 10000 and row.get("reading_diagnostic") == ja.classify(job["text"], text)
              and row.get("status") == ("normalized_exact" if checked["exact_normalized"] else "review_required"),
              "reading_asr_diagnostic_claim_changed")
    return dict(checked, reading_diagnostic=row["reading_diagnostic"],
                reading_diagnostic_is_approval=False, **NO_ACTION)


def audit(request_path, data_dir, candidates_dir, models_dir, engine_factory=WhisperCPU):
    no_credentials()
    request_sha, value, plan, jobs, cases = request(request_path, data_dir)
    root = Path(candidates_dir); catalog = proposals()
    prepared_sha, baseline = selected_baselines(root, request_sha, cases)
    errors = []
    for name in ("small", "turbo"):
        engine = None
        for ident, case in cases.items():
            job = jobs[ident]; assets = baseline[ident]["model_asset_manifest_sha256"]
            for selected in case["variants"]:
                directory = candidate_directory(root, selected)
                path = directory / ("asr-" + name) / (ident + ".asr.json")
                try:
                    pins = candidate_pair(directory, job, case, selected, assets, request_sha, prepared_sha, catalog)
                    if path.exists():
                        check_asr(c.regular(path).read_bytes(), job, selected, pins, request_sha, prepared_sha, name)
                        continue
                    if engine is None:
                        engine = engine_factory(models_dir, name)
                    # Deliberately no expected source, kana input, prompt or hotword parameter.
                    text = engine.transcribe(directory / (selected["input_job"]["id"] + ".mp3"), "ja")
                    c.require(isinstance(text, str) and len(text) <= 10000, "reading_asr_text_invalid")
                    exact = r.asr.normalized(text) == r.asr.normalized(job["text"])
                    result = dict(asr_context(job, selected, pins, request_sha, prepared_sha, name),
                        status="normalized_exact" if exact else "review_required",
                        attempts=[dict(model=name, revision=r.asr.MODELS[name]["revision"], text=text, exact_normalized=exact)],
                        reading_diagnostic=ja.classify(job["text"], text))
                    after = candidate_pair(directory, job, case, selected, assets, request_sha, prepared_sha, catalog)
                    c.require(after == pins, "reading_audio_changed_during_recognition")
                    raw = c.encoded(result)
                    check_asr(raw, job, selected, pins, request_sha, prepared_sha, name); c.atomic(path, raw)
                except Exception as error:
                    errors.append(dict(id=ident, variant_id=selected["variant_id"], model=name, error=renderer.error_record(error)))
        del engine; gc.collect()
    records = []
    for ident, case in cases.items():
        for selected in case["variants"]:
            record = dict(id=ident, variant_id=selected["variant_id"], seed=selected["seed"], status="incomplete", **NO_ACTION)
            try:
                directory = candidate_directory(root, selected)
                pins = candidate_pair(directory, jobs[ident], case, selected,
                    baseline[ident]["model_asset_manifest_sha256"], request_sha, prepared_sha, catalog)
                proof = {name: check_asr(c.regular(directory / ("asr-" + name) / (ident + ".asr.json")).read_bytes(),
                         jobs[ident], selected, pins, request_sha, prepared_sha, name) for name in ("small", "turbo")}
                exact = all(row["exact_normalized"] for row in proof.values())
                record.update(pins, asr=proof, original_mp3_sha256=case["original_mp3_sha256"],
                    both_normalized_exact=exact, status="both_normalized_exact" if exact else "review_required")
            except Exception as error:
                record["error"] = renderer.error_record(error)
            records.append(record)
    report = dict(schema="chagok-bora-ja-reading-audit/v1", request_sha256=request_sha, prepared_sha256=prepared_sha,
        corpus_sha256=plan["corpus_sha256"], model_pins=r.asr.MODELS, runtime=full.RUNTIME, settings=full.SETTINGS,
        complete=all(row["status"] != "incomplete" for row in records), expected=len(records), records=records,
        errors=errors, approval_policy="diagnostic_only_no_overlay_support", **workflow_identity(), **NO_ACTION)
    c.write_json(root / "reading-audit.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("make-request", "validate", "prepare", "render", "audit"):
        p = commands.add_parser(command); p.add_argument("--data-dir", required=True)
        if command == "make-request":
            p.add_argument("--output", required=True); continue
        p.add_argument("--request", required=True)
        fields = {"validate": (), "prepare": ("repo", "clips-dir", "output-dir"),
                  "render": ("baseline-dir", "model-dir", "output-dir"),
                  "audit": ("candidates-dir", "models-dir")}[command]
        for name in fields:
            p.add_argument("--" + name, required=True)
    args = parser.parse_args()
    if args.command == "make-request":
        result = make_request(args.data_dir, args.output)
    elif args.command == "validate":
        digest, _, _, _, cases = request(args.request, args.data_dir)
        result = dict(request_sha256=digest, sources=len(cases), candidates=sum(len(row["variants"]) for row in cases.values()), **NO_ACTION)
    elif args.command == "prepare":
        result = prepare(args.request, args.data_dir, args.repo, args.clips_dir, args.output_dir)
    elif args.command == "render":
        result = render(args.request, args.data_dir, args.baseline_dir, args.model_dir, args.output_dir)
    else:
        result = audit(args.request, args.data_dir, args.candidates_dir, args.models_dir)
    print(json.dumps({k: v for k, v in result.items() if k not in ("records", "clips")}, ensure_ascii=False))
    if result.get("complete") is False:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
