"""Six isolated pronunciation diagnostics; never production-ready checkpoints.

Loads the approved OriginalBora model once. Tests the two disputed short words
with an alternate existing seed, a lexical instruction, and an explicit spoken
form. Source text and actual submitted text are recorded separately throughout.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import render_corpus as render


LEXICAL_STYLE = ("Speak {language} clearly in the same natural voice. "
                 "Read only the supplied word exactly once. "
                 "Do not repeat, expand, translate, or explain it. "
                 "Keep a natural pace and finish after the word.")


def run(corpus, model_dir, output_dir):
    jobs = render.load_jobs(corpus)
    sources = []
    for language, text, short in (("Korean", "물.", "ko"), ("Japanese", "水。", "ja")):
        found = [job for job in jobs if job["language"] == language and job["text"] == text]
        render.require(len(found) == 1, "diagnostic_source_not_unique")
        sources.append((short, found[0]))
    out = Path(output_dir)
    render.require(not out.exists() and not out.is_symlink()
                   and not any(p.is_symlink() for p in out.parents), "fresh_output_directory_required")
    out.mkdir(parents=True)
    report_path = out / "trial-report.json"
    report = dict(schema="chagok-bora-pronunciation-trial/v1", status="loading_model",
                  production_eligible=False, purpose="resolve_two_short_word_pronunciation_mismatches",
                  voice="김보라", speaker="Sohee", model=render.MODEL,
                  model_revision=render.REVISION, dtype="float32", device="cpu",
                  bitrate_kbps=48, sample_rate=24000, channels=1,
                  pitch_shift=0, tempo_factor=1, candidate_count_expected=6,
                  candidates=[])
    render.atomic_json(report_path, report)
    # Original namespace, fixed model, dependency, and base-style guards run intact.
    backend = render.OriginalBora(model_dir)
    original_seed, original_style_for = render.SEED, render.style_for
    variants = (
        ("a-original-seed7319", 7319, False, False),
        ("b-lexical-seed5192", 5192, True, False),
        ("c-spoken-form-seed5192", 5192, False, True),
    )
    try:
        report["status"] = "rendering"
        render.atomic_json(report_path, report)
        for variant, seed, lexical, spoken_form in variants:
            destination = out / variant
            destination.mkdir()
            render.SEED = seed
            render.style_for = ((lambda language: LEXICAL_STYLE.format(language=language))
                                if lexical else original_style_for)
            for short, source in sources:
                spoken = source["text"]
                if spoken_form:
                    spoken = "みず。" if short == "ja" else "물"
                ident = "trial-" + short + "-" + source["id"]
                job = dict(id=ident, language=source["language"], text=spoken)
                record = dict(variant=variant, language=source["language"],
                              source_job_id=source["id"], source_text=source["text"],
                              source_sha256=render.source_hash(source), spoken_text=spoken,
                              spoken_sha256=render.source_hash(job), seed=seed,
                              instruct=render.style_for(source["language"]),
                              production_eligible=False)
                try:
                    receipt = backend.produce(job, destination, attempt=1)
                    expected_recipe = render.recipe_for(job["language"])
                    render.require(receipt["text"] == spoken and receipt["recipe"] == expected_recipe
                                   and receipt["recipe"]["seed"] == seed
                                   and receipt["recipe"]["instruct"] == record["instruct"],
                                   "trial_receipt_actual_settings_mismatch")
                    render.decode_check(destination / receipt["mp3_file"])
                    # Diagnostic schema deliberately cannot pass the production checkpoint reader.
                    receipt.update(schema="chagok-bora-pronunciation-trial-clip/v1",
                                   production_eligible=False, trial_variant=variant,
                                   trial_source_job_id=source["id"], trial_source_text=source["text"],
                                   trial_source_sha256=record["source_sha256"],
                                   actual_spoken_text=spoken)
                    render.atomic_json(destination / (ident + ".receipt.json"), receipt)
                    record.update(status="ready_for_comparison",
                                  file=variant + "/" + receipt["mp3_file"],
                                  receipt_file=variant + "/" + ident + ".receipt.json",
                                  seconds=receipt["signal"]["seconds"],
                                  mp3_bytes=receipt["mp3_bytes"], mp3_sha256=receipt["mp3_sha256"],
                                  signal=receipt["signal"], eos=receipt["eos"],
                                  recipe_sha256=receipt["recipe_sha256"],
                                  generation_seconds=receipt["generation_seconds"])
                except Exception as error:
                    record.update(status="failed", stage=getattr(backend, "stage", "job"),
                                  error=render.error_record(error))
                report["candidates"].append(record)
                render.atomic_json(report_path, report)
                print(json.dumps(record, ensure_ascii=False), flush=True)
    finally:
        render.SEED, render.style_for = original_seed, original_style_for
    ready = sum(row["status"] == "ready_for_comparison" for row in report["candidates"])
    report.update(status="complete" if ready == 6 else "partial_failure",
                  completed_candidates=ready, failed_candidates=6-ready)
    render.atomic_json(report_path, report)
    return 0 if ready == 6 else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    args = parser.parse_args()
    return run(args.corpus, args.model_dir, args.output_dir)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(status="trial_failed", production_eligible=False,
                              error=render.error_record(error))), file=sys.stderr, flush=True)
        raise SystemExit(1)
