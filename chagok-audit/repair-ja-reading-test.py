"""Boundary fixtures use local sine MP3s, never claim generated speech quality."""
from __future__ import annotations

import contextlib
import copy
import importlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

x = importlib.import_module("repair-ja-reading")
c, renderer = x.c, x.renderer


class FrozenRequest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = x.ROOT / "repair-ja-reading-request.json"
        cls.data = x.ROOT / "bake-data"
        cls.raw = json.loads(cls.path.read_bytes())

    def test_real_request_is_exact_eight_words_two_seeds_and_separate_input_identities(self):
        _, value, _, jobs, cases = x.request(self.path, self.data)
        self.assertEqual(len(cases), 8)
        self.assertEqual(sum(len(case["variants"]) for case in cases.values()), 16)
        for ident, case in cases.items():
            original = renderer.recipe_for("Japanese", jobs[ident])
            for v in case["variants"]:
                self.assertNotEqual(v["input_job"]["text"], case["text"])
                self.assertNotEqual(v["input_job"]["id"], ident)
                self.assertEqual(v["input_job"]["id"], c.job_id("ja", v["input_job"]["text"]))
                self.assertEqual(v["synthesis_input_source_sha256"], renderer.source_hash(v["input_job"]))
                self.assertEqual({k for k in original if original[k] != v["recipe"][k]}, {"seed"})
                self.assertEqual((v["recipe"]["speaker"], v["recipe"]["bitrate"], v["recipe"]["sample_rate"],
                                  v["recipe"]["channels"]), ("Sohee", "48k", 24000, 1))
            self.assertEqual([v["seed"] for v in case["variants"]], [7319, 9601])
        self.assertTrue(all(value[k] is v for k, v in x.NO_ACTION.items()))

    def test_source_input_recipe_and_scope_tampering_are_rejected(self):
        changes = (
            lambda v: v["cases"][0].update(display_text="定期。"),
            lambda v: v["cases"][0]["variants"][0]["input_job"].update(text="ていき。"),
            lambda v: v["cases"][0]["variants"][0]["recipe"].update(speaker="Other"),
            lambda v: v["cases"][0]["variants"].append(copy.deepcopy(v["cases"][0]["variants"][0])),
            lambda v: v["cases"].append(copy.deepcopy(v["cases"][0])),
            lambda v: v.update(proposal_document_sha256="f" * 64),
            lambda v: v.update(automatic_approval=True),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "request.json"
            for change in changes:
                bad = copy.deepcopy(self.raw); change(bad); c.write_json(path, bad)
                with self.subTest(change=change), self.assertRaises(ValueError):
                    x.request(path, self.data)

    def test_original_and_actual_clarity_transcripts_are_not_overstated(self):
        rows = self.raw["cases"]
        observed = [row for row in rows if row["prior_regeneration_observed"]]
        self.assertEqual([r["text"] for r in observed], ["定規。"])
        evidence = observed[0]["prior_regeneration_evidence"]
        self.assertEqual(evidence["source"], "私の青い定規が見つかったよ。")
        self.assertEqual({r["seed"] for r in evidence["records"]}, {7319, 9601})
        for row in evidence["records"]:
            self.assertTrue(all("定期" in a["text"] and a["exact_normalized"] is False for a in row["asr"].values()))
        for row in rows:
            self.assertEqual(row["observed_original_asr"]["source"], row["text"])
            self.assertEqual(set(row["observed_original_asr"]["models"]), {"small", "turbo", "reazon"})


class ExactMappings(unittest.TestCase):
    def setUp(self):
        self.catalog = x.proposals()
        self.job = dict(id=c.job_id("ja", "定規。"), lang="ja", language="Japanese", text="定規。")
        self.mapping = x.mapping_for(self.job, self.catalog)

    def test_only_exact_reviewed_nonoverlap_spans_apply(self):
        self.assertEqual(x.apply_mappings("定規。", self.mapping, self.catalog), "じょうぎ。")
        bad = copy.deepcopy(self.mapping); bad[0]["input_fragment"] = "じょぎ"
        with self.assertRaisesRegex(ValueError, "unreviewed_or_inexact"):
            x.apply_mappings("定規。", bad, self.catalog)
        with self.assertRaisesRegex(ValueError, "overlap_or_bounds"):
            x.apply_mappings("定規。", self.mapping * 2, self.catalog)
        with self.assertRaisesRegex(ValueError, "unreviewed_or_inexact"):
            x.apply_mappings("定期。", self.mapping, self.catalog)

    def test_shorter_fragments_cannot_corrupt_compound_words(self):
        for source, fragment, start in (("青銅色。", "銅色", 1), ("鉛筆。", "筆", 1)):
            p = next(row for row in self.catalog.values() if row["display_source_fragment"] == fragment)
            mapping = [dict(proposal_id=p["id"], proposal_document_sha256=x.PROPOSALS_SHA,
                            source_fragment=fragment, input_fragment=p["proposed_synthesis_input_fragment"],
                            start=start, end=start + len(fragment))]
            with self.assertRaisesRegex(ValueError, "partial_compound"):
                x.apply_mappings(source, mapping, self.catalog)

    def test_seed_context_changes_only_input_job_seed_and_always_restores(self):
        selected = x.variant(self.job, self.mapping, 7319, self.catalog)
        generated = selected["input_job"]
        before = copy.deepcopy(renderer.recipe_for("Japanese", self.job))
        with self.assertRaisesRegex(RuntimeError, "stop_fixture"):
            with x.r.exact_seeds([(generated, selected["seed"])]):
                self.assertEqual(renderer.recipe_for("Japanese", generated), selected["recipe"])
                self.assertEqual(renderer.recipe_for("Japanese", self.job), before)
                raise RuntimeError("stop_fixture")
        x.untouched()
        self.assertEqual(renderer.recipe_for("Japanese", self.job), before)
        with self.assertRaisesRegex(ValueError, "two_attempts"):
            x.variant(self.job, self.mapping, 11213, self.catalog)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class GeneratedInputBoundaries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.baseline = self.root / "baseline"; self.baseline.mkdir()
        self.output = self.root / "candidates"; self.output.mkdir()
        self.catalog = x.proposals()
        self.job = dict(id=c.job_id("ja", "定規。"), lang="ja", language="Japanese", text="定規。")
        self.path = self.baseline / (self.job["id"] + ".mp3")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=24000:duration=0.18", "-ac", "1", "-ar", "24000",
                        "-c:a", "libmp3lame", "-b:a", "48k", str(self.path)], check=True, capture_output=True)
        self.stats = dict(blocked=False, sample_rate=24000, samples=4320, seconds=0.18)
        self.assets = "a" * 64
        renderer.checkpoint_receipt(self.job, self.baseline, self.stats, dict(natural_eos=True), 0.0, 1, self.assets)
        mapping = x.mapping_for(self.job, self.catalog)
        self.case = dict(id=self.job["id"], text=self.job["text"], mappings=mapping,
            original_mp3_sha256=c.sha(self.path.read_bytes()),
            original_receipt_sha256=c.sha((self.baseline / (self.job["id"] + ".receipt.json")).read_bytes()),
            baseline_recipe_sha256=renderer.digest(renderer.recipe_for("Japanese", self.job)),
            variants=[x.variant(self.job, mapping, seed, self.catalog) for seed in x.SEEDS])
        self.cases = {self.job["id"]: self.case}; self.jobs = {self.job["id"]: self.job}
        self.plan = dict(corpus_sha256="b" * 64)
        c.atomic(self.output / "original-receipts" / (self.job["id"] + ".receipt.json"),
                 (self.baseline / (self.job["id"] + ".receipt.json")).read_bytes())
        c.write_json(self.output / "reading-request.json", {"fixture": "not a production request"})
        self.request_sha = c.sha((self.output / "reading-request.json").read_bytes())
        c.write_json(self.output / "reading-baseline.json", dict(schema="chagok-bora-ja-reading-baseline/v1",
            complete=True, request_sha256=self.request_sha,
            clips=[dict(id=self.job["id"], mp3_sha256=self.case["original_mp3_sha256"],
                        receipt_sha256=self.case["original_receipt_sha256"], model_asset_manifest_sha256=self.assets)], **x.NO_ACTION))
        self.prepared_sha, _ = x.selected_baselines(self.output, self.request_sha, self.cases)

    def tearDown(self):
        x.untouched(); self.tmp.cleanup()

    def candidate(self, selected):
        directory = x.candidate_directory(self.output, selected); directory.mkdir(parents=True, exist_ok=True)
        generated = selected["input_job"]
        shutil.copyfile(self.path, directory / (generated["id"] + ".mp3"))
        with x.r.exact_seeds([(generated, selected["seed"])]):
            renderer.checkpoint_receipt(generated, directory, self.stats, dict(natural_eos=True), 0.0, 1, self.assets)
        raw, audio, _ = x.input_pair(directory, self.job, self.case, selected, self.assets, self.catalog)
        c.write_json(directory / "reading-binding.json", x.binding_value(self.job, self.case, selected,
            raw, audio, self.assets, self.request_sha, self.prepared_sha))
        return directory

    def pair(self, selected, assets=None):
        return x.candidate_pair(x.candidate_directory(self.output, selected), self.job, self.case, selected,
            assets or self.assets, self.request_sha, self.prepared_sha, self.catalog)

    def request_patch(self):
        return patch.object(x, "request", return_value=(self.request_sha, {}, self.plan, self.jobs, self.cases))

    def test_renderer_receipt_truthfully_records_actual_input_and_cannot_be_original(self):
        selected = self.case["variants"][0]; directory = self.candidate(selected)
        pins = self.pair(selected); generated = selected["input_job"]
        raw = (directory / (generated["id"] + ".receipt.json")).read_bytes(); receipt = json.loads(raw)
        self.assertEqual(receipt["text"], "じょうぎ。")
        self.assertEqual(receipt["source_sha256"], renderer.source_hash(generated))
        self.assertEqual(pins["renderer_receipt_sha256"], c.sha(raw))
        self.assertFalse((directory / (self.job["id"] + ".receipt.json")).exists())
        self.assertIsNone(renderer.verify_clip(directory, self.job))
        self.assertIsNone(x.storage.ready_pair(directory, self.job))
        self.assertIsNotNone(renderer.verify_clip(self.baseline, self.job))
        original = (self.baseline / (self.job["id"] + ".receipt.json")).read_bytes()
        (directory / (generated["id"] + ".receipt.json")).write_bytes(original)
        with self.assertRaises(ValueError):
            self.pair(selected)

    def test_binding_rejects_input_source_request_and_receipt_substitution(self):
        selected = self.case["variants"][0]; directory = self.candidate(selected)
        path = directory / "reading-binding.json"; original = json.loads(path.read_bytes())
        for field, replacement in (("display_text", "定期。"), ("request_sha256", "f" * 64),
                                   ("renderer_receipt_sha256", "f" * 64), ("mappings", [])):
            changed = copy.deepcopy(original); changed[field] = replacement; c.write_json(path, changed)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "binding_or_generated_receipt"):
                self.pair(selected)
        c.write_json(path, original)
        with self.assertRaisesRegex(ValueError, "receipt_or_model"):
            self.pair(selected, "d" * 64)
        path = directory / (selected["input_job"]["id"] + ".mp3")
        path.write_bytes(path.read_bytes() + b"changed_audio")
        with self.assertRaises(ValueError):
            self.pair(selected)

    def test_original_receipt_hash_and_duplicate_baseline_entries_are_rejected(self):
        path = self.baseline / (self.job["id"] + ".receipt.json")
        row = json.loads(path.read_bytes()); row["generation_seconds"] = 999; c.write_json(path, row)
        with self.assertRaisesRegex(ValueError, "original_receipt_changed"):
            x.baseline_pair(self.baseline, self.job, self.case)
        path = self.output / "reading-baseline.json"; row = json.loads(path.read_bytes())
        row["clips"].append(copy.deepcopy(row["clips"][0])); c.write_json(path, row)
        with self.assertRaisesRegex(ValueError, "coverage_changed"):
            x.selected_baselines(self.output, self.request_sha, self.cases)

    def test_baseline_model_cannot_be_rebound_without_the_pinned_original_receipt(self):
        path = self.output / "reading-baseline.json"; row = json.loads(path.read_bytes())
        row["clips"][0]["model_asset_manifest_sha256"] = "e" * 64; c.write_json(path, row)
        with self.assertRaisesRegex(ValueError, "receipt_or_model_anchor"):
            x.selected_baselines(self.output, self.request_sha, self.cases)

    def test_real_input_reaches_renderer_and_both_blind_models_run_on_each_seed(self):
        loads, produced, recognized = [], [], []
        fixture = self
        class Producer:
            assets_digest = fixture.assets
            def __init__(self, unused):
                x.untouched(); loads.append("tts")
            def produce(self, job, output, attempt):
                produced.append((dict(job), renderer.recipe_for(job["language"], job)))
                shutil.copyfile(fixture.path, Path(output) / (job["id"] + ".mp3"))
                renderer.checkpoint_receipt(job, output, fixture.stats, dict(natural_eos=True), 0.0, attempt, self.assets_digest)
        class Engine:
            def __init__(self, unused, name):
                self.name = name; loads.append(name)
            def transcribe(self, path, language):
                # Extra source, prompt, hotword or kana input parameters would fail this signature.
                recognized.append((self.name, Path(path).name, language))
                return "定規。"
        with self.request_patch(), contextlib.redirect_stdout(io.StringIO()):
            render = x.render("unused", "unused", self.baseline, "unused", self.output, producer_factory=Producer)
            audit = x.audit("unused", "unused", self.output, "unused", engine_factory=Engine)
        self.assertTrue(render["complete"]); self.assertTrue(audit["complete"])
        self.assertEqual(loads, ["tts", "small", "turbo"])
        self.assertEqual([j[0]["text"] for j in produced], ["じょうぎ。", "じょうぎ。"])
        self.assertEqual([j[1]["seed"] for j in produced], [7319, 9601])
        self.assertEqual([row[0] for row in recognized], ["small", "small", "turbo", "turbo"])
        self.assertTrue(all(row[2] == "ja" for row in recognized))
        self.assertTrue(all(row[1] == c.job_id("ja", "じょうぎ。") + ".mp3" for row in recognized))
        self.assertEqual([r["status"] for r in audit["records"]], ["both_normalized_exact"] * 2)
        self.assertTrue(all(r["automatic_approval"] is False and r["production_eligible"] is False for r in audit["records"]))

    def test_kana_reading_diagnostic_never_promotes_a_nonexact_transcript(self):
        for selected in self.case["variants"]:
            self.candidate(selected)
        class Engine:
            def __init__(self, unused, name):
                self.name = name
            def transcribe(self, path, language):
                return "じょうぎ。" if self.name == "small" else "定規。"
        with self.request_patch():
            report = x.audit("unused", "unused", self.output, "unused", engine_factory=Engine)
        self.assertTrue(report["complete"])
        for row in report["records"]:
            self.assertEqual(row["status"], "review_required")
            self.assertFalse(row["both_normalized_exact"])
            self.assertFalse(row["asr"]["small"]["exact_normalized"])
            self.assertTrue(row["asr"]["small"]["reading_diagnostic"]["equivalent"])
            self.assertFalse(row["asr"]["small"]["reading_diagnostic_is_approval"])

    def test_cached_transcript_binding_tampering_is_not_rescued(self):
        for selected in self.case["variants"]:
            self.candidate(selected)
        class Engine:
            def __init__(self, unused, name):
                self.name = name
            def transcribe(self, path, language):
                return "定規。"
        with self.request_patch():
            x.audit("unused", "unused", self.output, "unused", engine_factory=Engine)
        selected = self.case["variants"][0]
        path = x.candidate_directory(self.output, selected) / "asr-small" / (self.job["id"] + ".asr.json")
        row = json.loads(path.read_bytes()); row["synthesis_input_id"] = self.job["id"]; c.write_json(path, row)
        with self.request_patch():
            report = x.audit("unused", "unused", self.output, "unused", engine_factory=Engine)
        self.assertFalse(report["complete"])
        self.assertEqual(report["records"][0]["status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
