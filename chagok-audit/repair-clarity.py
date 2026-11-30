"""Twelve exact-source clarity diagnostics. No approval, overlay, or publication.

Only instruction and seed differ from the immutable original recipe. The
original model is loaded before entering any single-job variant context.
Whisper receives audio and its language, never a pronunciation hint or prompt.
"""
from __future__ import annotations
import argparse
from contextlib import contextmanager
import copy
import gc
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import signal
import time

r = importlib.import_module("repair-common")
full = importlib.import_module("asr-full-run")
c, renderer, storage = r.c, r.renderer, r.storage
ROOT = Path(__file__).resolve().parent
SCHEMA = "chagok-bora-clarity-request/v1"
SEEDS = (7319, 9601)
TARGETS = (("en", "Vole."), ("ko", "오늘은 적갈색을 골라 봐."),
           ("ko", "방금 이 커다란 그림에서 홍학을 발견했어."),
           ("en", "Soup."), ("en", "Beige."), ("en", "Kite."),
           ("en", "Folder."), ("en", "Fan."), ("en", "Shrew."), ("ja", "イカ。"),
           ("ja", "私の青い定規が見つかったよ。"), ("ja", "スープを少し味見してみて。"))
NO_ACTION = dict(candidate_only=True, automatic_approval=False, production_eligible=False,
                 publication_allowed=False, publish_audio=False, deploy=False)
BASE_FUNCTIONS = (renderer.style_for, renderer.seed_for, renderer.recipe_for)
BASE_CONFIG = copy.deepcopy({key: getattr(renderer, key) for key in
    ("MODEL", "REVISION", "STYLE", "SAMPLING", "PACKAGES", "SEED", "SEED_OVERRIDES", "SAMPLE_RATE", "MAX_NEW_TOKENS")})


def untouched():
    c.require((renderer.style_for, renderer.seed_for, renderer.recipe_for) == BASE_FUNCTIONS
              and all(getattr(renderer, key) == value for key, value in BASE_CONFIG.items())
              and c.sha(Path(renderer.__file__).read_bytes()) == c.BASE_RENDERER_SHA,
              "clarity_baseline_context_changed")


def instruction(job):
    c.require((job["lang"], job["text"]) in TARGETS
              and job["language"] == c.LANGUAGES[job["lang"]]
              and job["id"] == c.job_id(job["lang"], job["text"]), "clarity_source_outside_exact_scope")
    if job["lang"] == "en":
        text = ("Read only the supplied English word once, clearly and completely, at a natural pace. "
                "Do not repeat, add words, explain, or use fillers.")
        return text + (" Pronounce 'vole' as /voʊl/, one syllable." if job["text"] == "Vole." else "")
    if job["lang"] == "ja":
        cue = {"イカ。": "「イカ」は「いか」と読みます。",
               "私の青い定規が見つかったよ。": "「定規」は「じょうぎ」と読みます。",
               "スープを少し味見してみて。": "「味見」は「あじみ」と読みます。"}[job["text"]]
        return ("提示された日本語だけを、自然な速さではっきり一度だけ読んでください。"
                "繰り返したり、説明や言葉を付け加えたりしないでください。" + cue)
    text = ("제시된 한국어 문장만 정확히 한 번, 자연스러운 속도로 또렷하게 읽어 주세요. "
            "낱말을 바꾸거나 설명과 추임새를 덧붙이지 마세요. ")
    if job["text"] == "오늘은 적갈색을 골라 봐.":
        return text + "'적갈색'은 표준 발음 [적깔쌕]으로 읽어 주세요."
    return text + "'홍학'의 둘째 음절 첫소리 ㅎ을 생략하지 말고 분명하게 발음해 주세요."


def variant(job, seed):
    untouched()
    c.require(type(seed) is int and seed in SEEDS, "clarity_seed_outside_pilot")
    recipe = copy.deepcopy(renderer.recipe_for(job["language"], job))
    recipe.update(seed=seed, instruct=instruction(job))
    recipe_sha = renderer.digest(recipe)
    identity = dict(id=job["id"], source_sha256=renderer.source_hash(job), recipe_sha256=recipe_sha)
    return dict(variant_id=renderer.digest(identity), seed=seed, instruction=recipe["instruct"],
                instruction_sha256=c.sha(recipe["instruct"].encode()), recipe=recipe, recipe_sha256=recipe_sha)


@contextmanager
def variant_context(job, selected):
    """Reject other jobs and restore all temporary functions even on failure."""
    c.require(selected == variant(job, selected.get("seed")), "clarity_variant_recipe_changed")
    identity = {key: job[key] for key in ("id", "lang", "language", "text")}
    def check(actual):
        c.require(isinstance(actual, dict) and all(actual.get(k) == v for k, v in identity.items()),
                  "clarity_context_source_mismatch")
    def style(language):
        c.require(language == job["language"], "clarity_context_language_mismatch")
        return selected["instruction"]
    def seed(actual=None):
        check(actual)
        return selected["seed"]
    def recipe(language, actual=None):
        check(actual)
        c.require(language == job["language"], "clarity_context_language_mismatch")
        return BASE_FUNCTIONS[2](language, actual)
    renderer.style_for, renderer.seed_for, renderer.recipe_for = style, seed, recipe
    try:
        c.require(renderer.recipe_for(job["language"], job) == selected["recipe"], "clarity_effective_recipe_changed")
        yield
    finally:
        renderer.style_for, renderer.seed_for, renderer.recipe_for = BASE_FUNCTIONS
        untouched()


def original_jobs():
    path = c.UPSTREAM / "corpus.json.gz"
    return c.original_jobs(corpus_path=path) if path.exists() else c.original_jobs(
        sentences_path=ROOT.parent / "chagok-radio" / "sentences.json")


def source_followup():
    sources, hashes, cases = {}, {}, {}
    original = original_jobs()
    for group in ("enko", "ja"):
        raw, source = c.read_json(ROOT / f"asr-{group}-followup-request.json")
        c.require(source.get("schema") == f"chagok-{group}-followup-request/v1", "clarity_source_manifest_schema")
        sources[group], hashes[group] = source, c.sha(raw)
        for row in source["cases"]:
            if group == "enko":
                cases[row["id"]] = dict(row)
            else:
                job = original[row["id"]]
                cases[row["id"]] = dict(id=row["id"], lang="ja", phase="reuse", **row["original"],
                    recipe_sha256=renderer.digest(renderer.recipe_for(job["language"], job)))
    return hashes, sources, cases


def validate_case(case, job, original):
    instruction(job)
    c.require(all(case.get(k) == job[k] for k in ("id", "lang", "language", "text"))
              and case.get("source_sha256") == renderer.source_hash(job)
              and case.get("original_mp3_sha256") == original["mp3_sha256"]
              and case.get("original_receipt_sha256") == original["receipt_sha256"]
              and case.get("baseline_recipe_sha256") == original["recipe_sha256"]
              == renderer.digest(renderer.recipe_for(job["language"], job))
              and case.get("variants") == [variant(job, seed) for seed in SEEDS], "clarity_case_identity_changed")


def request(path, data_dir):
    untouched()
    raw, value = c.read_json(path)
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    source_sha, source, originals = source_followup()
    c.require(value.get("schema") == SCHEMA and value.get("version") == c.VERSION
              and value.get("plan_sha256") == plan_sha and value.get("corpus_sha256") == plan["corpus_sha256"]
              and value.get("reviewed_input_sha256") == plan["reviewed_input_sha256"]
              and value.get("renderer_sha256") == c.BASE_RENDERER_SHA
              and value.get("script_sha256") == c.sha(Path(__file__).read_bytes())
              and value.get("recognizer_sha256") == c.sha((ROOT / "asr-audit.py").read_bytes())
              and value.get("followup_requests_sha256") == source_sha
              and all(item.get("corpus_sha256") == plan["corpus_sha256"] for item in source.values())
              and value.get("authorized_to_generate") is True and value.get("changed_recipe_fields") == ["instruct", "seed"]
              and value.get("max_attempts_per_variant") == 1 and value.get("always_run_both_asr") is True
              and value.get("asr_models") == r.asr.MODELS and value.get("asr_runtime") == full.RUNTIME
              and value.get("asr_settings") == full.SETTINGS
              and all(value.get(k) is v for k, v in NO_ACTION.items()), "clarity_request_contract")
    rows = value.get("cases")
    expected = {c.job_id(lang, text) for lang, text in TARGETS}
    c.require(isinstance(rows, list) and len(rows) == len(expected)
              and {row.get("id") for row in rows} == expected, "clarity_exact_twelve_cases_required")
    cases = {}
    for case in rows:
        ident = case["id"]
        c.require(ident in jobs and ident in originals and originals[ident]["phase"] == "reuse", "clarity_original_source_missing")
        validate_case(case, jobs[ident], originals[ident]); cases[ident] = case
    return c.sha(raw), value, plan, jobs, cases


def make_request(data_dir, crosscheck_path, output):
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    source_sha, source, originals = source_followup()
    report_raw, report = c.read_json(crosscheck_path)
    c.require(report.get("schema") == "chagok-enko-crosscheck/v1" and report.get("request_sha256") == source_sha["enko"]
              and report.get("automatic_approval") is False, "clarity_authenticated_comparison_required")
    evidence = {row["id"]: row for row in report["results"]}
    cases = []
    for lang, text in TARGETS:
        ident = c.job_id(lang, text); job = jobs[ident]; pin = originals[ident]
        if lang == "ja":
            proof = dict(kind="pinned_original_followup_request", request_file="asr-ja-followup-request.json",
                         request_sha256=source_sha["ja"], original_mp3_sha256=pin["mp3_sha256"],
                         original_receipt_sha256=pin["receipt_sha256"])
        else:
            row = evidence[ident]
            c.require(row["source"] == text and all(row[k] == pin[k] for k in
                      ("id", "lang", "mp3_sha256", "receipt_sha256", "recipe_sha256")), "clarity_baseline_evidence_changed")
            original_proof = row["whisper"]
            c.require(any(original_proof["artifact_id"] == p["artifact_id"] and original_proof["artifact_sha256"] == p["artifact_sha256"]
                          and original_proof["prepared_sha256"] == p["prepared_sha256"]
                          for origin in source["enko"]["source_evidence"]["sources"] for p in origin["artifacts"]),
                      "clarity_unpinned_trigger_artifact")
            proof = {k: original_proof[k] for k in ("artifact_id", "artifact_sha256", "prepared_sha256", "asr_result_sha256", "run_id", "source_commit")}
        cases.append(dict(id=ident, lang=lang, language=job["language"], text=text,
            source_sha256=renderer.source_hash(job), original_mp3_sha256=pin["mp3_sha256"],
            original_receipt_sha256=pin["receipt_sha256"], baseline_recipe_sha256=pin["recipe_sha256"],
            baseline_evidence=proof,
            classification="diagnostic_recheck_not_confirmed_defect", variants=[variant(job, seed) for seed in SEEDS]))
    value = dict(schema=SCHEMA, version=c.VERSION, request_id="chagok-clarity-twelve-20261130-01",
        plan_sha256=plan_sha, corpus_sha256=plan["corpus_sha256"], reviewed_input_sha256=plan["reviewed_input_sha256"],
        renderer_sha256=c.BASE_RENDERER_SHA, script_sha256=c.sha(Path(__file__).read_bytes()),
        recognizer_sha256=c.sha((ROOT / "asr-audit.py").read_bytes()), followup_requests_sha256=source_sha,
        comparison_sha256=c.sha(report_raw), authorized_to_generate=True, changed_recipe_fields=["instruct", "seed"],
        max_attempts_per_variant=1, always_run_both_asr=True, asr_models=r.asr.MODELS,
        asr_runtime=full.RUNTIME, asr_settings=full.SETTINGS, approval_policy="diagnostic_only_no_overlay_support",
        cases=cases, **NO_ACTION)
    c.write_json(output, value); request(output, data_dir)
    return dict(request_sha256=c.sha(Path(output).read_bytes()), cases=len(cases), candidates=2 * len(cases), **NO_ACTION)


def baseline_pair(directory, job, case):
    untouched()
    pair, receipt = r.baseline_pair(directory, job, case)
    c.require(c.sha(pair[0]) == case["original_receipt_sha256"], "clarity_original_receipt_changed")
    return receipt


def candidate_directory(root, selected):
    c.require(c.HASH.fullmatch(selected.get("variant_id", "")), "clarity_variant_path_invalid")
    return Path(root) / ("variant-" + selected["variant_id"])


def candidate_pair(directory, job, selected, model_assets_sha, *, decode=True):
    directory = Path(directory)
    raw = c.regular(directory / (job["id"] + ".receipt.json")).read_bytes()
    audio = c.regular(directory / (job["id"] + ".mp3")).read_bytes()
    with variant_context(job, selected):
        receipt = storage.check_pair(job, raw, audio)
        c.require(renderer.verify_clip(directory, job, decode=decode) is not None, "clarity_signal_or_decode_invalid")
    c.require(receipt.get("recipe") == selected["recipe"] and receipt.get("seed") == selected["seed"]
              and receipt.get("model_asset_manifest_sha256") == model_assets_sha
              and c.HASH.fullmatch(model_assets_sha), "clarity_candidate_recipe_or_model_changed")
    return dict(id=job["id"], source_sha256=renderer.source_hash(job), text=job["text"], language=job["language"],
        variant_id=selected["variant_id"], seed=selected["seed"], instruction_sha256=selected["instruction_sha256"],
        recipe_sha256=selected["recipe_sha256"], recipe=selected["recipe"], receipt_sha256=c.sha(raw),
        mp3_sha256=c.sha(audio), mp3_bytes=len(audio), model_asset_manifest_sha256=model_assets_sha)


def prepare(request_path, data_dir, repo, clips_dir, output_dir):
    request_sha, value, plan, jobs, cases = request(request_path, data_dir)
    _, inventory = c.read_json(ROOT / "bake-existing-checkpoints.json")
    c.require(repo == inventory.get("repository") == "quddnr0107-lgtm/korean-voice"
              and inventory.get("release_id") == c.BASE_RELEASE_ID
              and inventory.get("corpus_sha256") == c.BASE_CORPUS_SHA, "clarity_checkpoint_inventory_changed")
    original = original_jobs()
    positions = {ident: number % c.BASE_SHARDS for number, ident in enumerate(sorted(original))}
    shards = sorted({positions[ident] for ident in cases})
    api = storage.GitHub(repo)
    for shard in shards:
        storage.restore(api, {"id": c.BASE_RELEASE_ID}, c.BASE_CORPUS_SHA, original, clips_dir,
                        shard, c.BASE_SHARDS, inventory["assets"])
    receipts = {ident: baseline_pair(clips_dir, jobs[ident], case) for ident, case in cases.items()}
    output = Path(output_dir); output.mkdir(parents=True, exist_ok=True)
    c.atomic(output / "clarity-request.json", Path(request_path).read_bytes())
    result = dict(schema="chagok-bora-clarity-baseline/v1", complete=True, request_sha256=request_sha,
        corpus_sha256=plan["corpus_sha256"], workflow_source_commit=os.environ.get("GITHUB_SHA"),
        workflow_run_id=os.environ.get("GITHUB_RUN_ID"), original_shards=shards,
        clips=[dict(id=ident, mp3_sha256=cases[ident]["original_mp3_sha256"],
                    receipt_sha256=cases[ident]["original_receipt_sha256"],
                    model_asset_manifest_sha256=receipt["model_asset_manifest_sha256"])
               for ident, receipt in receipts.items()], **NO_ACTION)
    c.write_json(output / "clarity-baseline.json", result)
    return result


def no_credentials():
    c.require(not any(os.environ.get(k) for k in ("GITHUB_TOKEN", "GH_TOKEN", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN")),
              "clarity_worker_has_credentials")


def selected_baselines(root, request_sha, cases):
    raw, report = c.read_json(Path(root) / "clarity-baseline.json")
    c.require(report.get("schema") == "chagok-bora-clarity-baseline/v1" and report.get("complete") is True
              and report.get("request_sha256") == request_sha
              and all(report.get(k) is v for k, v in NO_ACTION.items()), "clarity_prepared_identity_changed")
    rows = {row["id"]: row for row in report["clips"]}
    c.require(len(rows) == len(report["clips"]) and set(rows) == set(cases), "clarity_baseline_coverage_changed")
    for ident, row in rows.items():
        c.require(row["mp3_sha256"] == cases[ident]["original_mp3_sha256"]
                  and row["receipt_sha256"] == cases[ident]["original_receipt_sha256"]
                  and c.HASH.fullmatch(row["model_asset_manifest_sha256"]), "clarity_baseline_pair_changed")
    return c.sha(raw), rows


def render(request_path, data_dir, baseline_dir, model_dir, output_dir, deadline=9000, producer_factory=None):
    no_credentials()
    request_sha, value, plan, jobs, cases = request(request_path, data_dir)
    output = Path(output_dir)
    prepared_sha, baseline = selected_baselines(output, request_sha, cases)
    for ident, case in cases.items():
        receipt = baseline_pair(baseline_dir, jobs[ident], case)
        c.require(receipt["model_asset_manifest_sha256"] == baseline[ident]["model_asset_manifest_sha256"],
                  "clarity_restored_model_manifest_changed")
    stopped = [False]
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    for sig in handlers:
        signal.signal(sig, lambda *_: stopped.__setitem__(0, True))
    started, model = time.monotonic(), None
    records = []
    report = dict(schema="chagok-bora-clarity-candidates/v1", request_sha256=request_sha,
                  prepared_sha256=prepared_sha, corpus_sha256=plan["corpus_sha256"],
                  expected=sum(len(case["variants"]) for case in cases.values()), complete=False, records=records, **NO_ACTION)
    def save():
        report.update(complete=len(records) == report["expected"] and all(row["status"] == "generated" for row in records),
                      elapsed_seconds=round(time.monotonic() - started, 3))
        c.write_json(output / "clarity-candidates.json", report)
    save()
    try:
        for ident, case in cases.items():
            job = jobs[ident]
            for selected in case["variants"]:
                if stopped[0] or time.monotonic() - started >= deadline:
                    save(); return report
                directory = candidate_directory(output, selected)
                try:
                    with variant_context(job, selected):
                        ready = renderer.verify_clip(directory, job) is not None
                    if not ready:
                        if model is None:
                            untouched()
                            model = (producer_factory or renderer.OriginalBora)(model_dir)
                        c.require(model.assets_digest == baseline[ident]["model_asset_manifest_sha256"], "clarity_model_assets_changed")
                        with variant_context(job, selected):
                            renderer.run_shard([job], directory, 0, 1, lambda: model,
                                soft_deadline_seconds=max(1, deadline - (time.monotonic() - started)), max_attempts=1,
                                stop_requested=lambda: stopped[0])
                    pins = candidate_pair(directory, job, selected, baseline[ident]["model_asset_manifest_sha256"])
                    record = dict(pins, status="generated", original_mp3_sha256=case["original_mp3_sha256"])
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
                  "clarity_asr_runtime_changed")
        from faster_whisper import WhisperModel
        pin = r.asr.MODELS[name]; folder = Path(directory) / name
        c.require(r.asr.sha(folder / "model.bin") == pin["sha256"], "clarity_asr_model_changed")
        self.engine = WhisperModel(str(folder), device="cpu", compute_type="int8", cpu_threads=4,
                                   num_workers=1, local_files_only=True)

    def transcribe(self, path, language):
        segments, _ = self.engine.transcribe(str(path), language=language, beam_size=5, temperature=0,
            condition_on_previous_text=False, vad_filter=False, word_timestamps=False)
        return "".join(segment.text for segment in segments).strip()


def audit(request_path, data_dir, candidates_dir, models_dir, engine_factory=WhisperCPU):
    no_credentials()
    request_sha, value, plan, jobs, cases = request(request_path, data_dir)
    root = Path(candidates_dir); prepared_sha, baseline = selected_baselines(root, request_sha, cases)
    errors = []
    # One model load per recognizer. Every available candidate reaches both loops.
    for name in ("small", "turbo"):
        engine = None
        for ident, case in cases.items():
            job = jobs[ident]
            for selected in case["variants"]:
                directory = candidate_directory(root, selected)
                path = directory / ("asr-" + name) / (ident + ".asr.json")
                try:
                    pins = candidate_pair(directory, job, selected, baseline[ident]["model_asset_manifest_sha256"])
                    if path.exists():
                        r.check_asr(c.regular(path).read_bytes(), job, pins["mp3_sha256"], name)
                        continue
                    if engine is None:
                        engine = engine_factory(models_dir, name)
                    with variant_context(job, selected):
                        storage.ready_pair(directory, job)
                        text = engine.transcribe(directory / (ident + ".mp3"), job["lang"])
                    c.require(isinstance(text, str) and len(text) <= 10000, "clarity_asr_text_invalid")
                    exact = r.asr.normalized(text) == r.asr.normalized(job["text"])
                    result = dict(id=ident, language=job["lang"], source=job["text"], source_sha256=ident,
                        mp3_sha256=pins["mp3_sha256"], prompt_used=False, status="matched" if exact else "review_required",
                        attempts=[dict(model=name, revision=r.asr.MODELS[name]["revision"], text=text,
                                       exact_normalized=exact)])
                    candidate_pair(directory, job, selected, baseline[ident]["model_asset_manifest_sha256"])
                    raw = c.encoded(result); r.check_asr(raw, job, pins["mp3_sha256"], name)
                    c.atomic(path, raw)
                except Exception as error:
                    errors.append(dict(id=ident, variant_id=selected["variant_id"], model=name, error=renderer.error_record(error)))
        del engine; gc.collect()
    records = []
    for ident, case in cases.items():
        for selected in case["variants"]:
            directory = candidate_directory(root, selected)
            record = dict(id=ident, variant_id=selected["variant_id"], seed=selected["seed"], status="incomplete", **NO_ACTION)
            try:
                pins = candidate_pair(directory, jobs[ident], selected, baseline[ident]["model_asset_manifest_sha256"])
                proof = {name: r.check_asr(c.regular(directory / ("asr-" + name) / (ident + ".asr.json")).read_bytes(),
                                         jobs[ident], pins["mp3_sha256"], name) for name in ("small", "turbo")}
                record.update(pins, asr=proof, original_mp3_sha256=case["original_mp3_sha256"],
                    status="both_normalized_exact" if all(row["exact_normalized"] for row in proof.values()) else "review_required")
            except Exception as error:
                record["error"] = renderer.error_record(error)
            records.append(record)
    report = dict(schema="chagok-bora-clarity-audit/v1", request_sha256=request_sha, prepared_sha256=prepared_sha,
        corpus_sha256=plan["corpus_sha256"], model_pins=r.asr.MODELS, runtime=full.RUNTIME, settings=full.SETTINGS,
        complete=all(row["status"] != "incomplete" for row in records), expected=len(records), records=records,
        errors=errors, approval_policy="diagnostic_only_no_overlay_support", **NO_ACTION)
    c.write_json(root / "clarity-audit.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("make-request", "validate", "prepare", "render", "audit"):
        p = commands.add_parser(command); p.add_argument("--data-dir", required=True)
        if command == "make-request":
            p.add_argument("--crosscheck", required=True); p.add_argument("--output", required=True)
            continue
        p.add_argument("--request", required=True)
        fields = {"validate": (), "prepare": ("repo", "clips-dir", "output-dir"),
                  "render": ("baseline-dir", "model-dir", "output-dir"),
                  "audit": ("candidates-dir", "models-dir")}[command]
        for name in fields:
            p.add_argument("--" + name, required=True)
    args = parser.parse_args()
    if args.command == "make-request":
        result = make_request(args.data_dir, args.crosscheck, args.output)
    elif args.command == "validate":
        digest, _, _, _, cases = request(args.request, args.data_dir)
        result = dict(request_sha256=digest, cases=len(cases), candidates=sum(len(x["variants"]) for x in cases.values()), **NO_ACTION)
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
