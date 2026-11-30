"""Real local codec/receipt boundaries; no downloaded model or external API."""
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

x = importlib.import_module("repair-clarity")
c, renderer = x.c, x.renderer


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class ClarityBoundaries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.baseline = self.root / "baseline"; self.baseline.mkdir()
        self.output = self.root / "candidates"; self.output.mkdir()
        self.job = dict(id=c.job_id("en", "Vole."), lang="en", language="English", text="Vole.")
        self.audio_path = self.baseline / (self.job["id"] + ".mp3")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=24000:duration=0.18", "-ac", "1", "-ar", "24000",
                        "-c:a", "libmp3lame", "-b:a", "48k", str(self.audio_path)], check=True, capture_output=True)
        self.stats = dict(blocked=False, sample_rate=24000, samples=4320, seconds=0.18)
        self.assets = "a" * 64
        renderer.checkpoint_receipt(self.job, self.baseline, self.stats, dict(natural_eos=True), 0.0, 1, self.assets)
        self.case = dict(self.job, source_sha256=renderer.source_hash(self.job),
            original_mp3_sha256=c.sha(self.audio_path.read_bytes()),
            original_receipt_sha256=c.sha((self.baseline / (self.job["id"] + ".receipt.json")).read_bytes()),
            baseline_recipe_sha256=renderer.digest(renderer.recipe_for("English", self.job)),
            variants=[x.variant(self.job, seed) for seed in x.SEEDS])
        self.cases = {self.job["id"]: self.case}; self.jobs = {self.job["id"]: self.job}
        self.plan = dict(corpus_sha256="b" * 64)
        self.request_sha = "c" * 64
        c.write_json(self.output / "clarity-baseline.json", dict(schema="chagok-bora-clarity-baseline/v1",
            complete=True, request_sha256=self.request_sha,
            clips=[dict(id=self.job["id"], mp3_sha256=self.case["original_mp3_sha256"],
                        receipt_sha256=self.case["original_receipt_sha256"], model_asset_manifest_sha256=self.assets)], **x.NO_ACTION))

    def tearDown(self):
        x.untouched()
        self.tmp.cleanup()

    def candidate(self, selected):
        directory = x.candidate_directory(self.output, selected); directory.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.audio_path, directory / self.audio_path.name)
        with x.variant_context(self.job, selected):
            renderer.checkpoint_receipt(self.job, directory, self.stats, dict(natural_eos=True), 0.0, 1, self.assets)
        return directory

    def request_patch(self):
        return patch.object(x, "request", return_value=(self.request_sha, {}, self.plan, self.jobs, self.cases))

    def test_context_changes_only_instruction_and_seed_then_restores_after_exception(self):
        before = copy.deepcopy(renderer.recipe_for("English", self.job))
        functions = renderer.style_for, renderer.seed_for, renderer.recipe_for
        selected = self.case["variants"][0]
        with self.assertRaisesRegex(RuntimeError, "fixture_stop"):
            with x.variant_context(self.job, selected):
                actual = renderer.recipe_for("English", self.job)
                self.assertEqual({k for k in before if before[k] != actual[k]}, {"instruct", "seed"})
                self.assertEqual(actual, selected["recipe"])
                self.assertEqual(actual["speaker"], "Sohee")
                self.assertEqual((actual["bitrate"], actual["sample_rate"], actual["channels"]), ("48k", 24000, 1))
                with self.assertRaisesRegex(ValueError, "source_mismatch"):
                    renderer.recipe_for("English", dict(self.job, text="Vole extra."))
                with self.assertRaisesRegex(ValueError, "source_mismatch"):
                    renderer.seed_for(dict(self.job, id="f" * 64))
                with self.assertRaisesRegex(ValueError, "context_changed"):
                    with x.variant_context(self.job, selected):
                        pass
                raise RuntimeError("fixture_stop")
        self.assertEqual(functions, (renderer.style_for, renderer.seed_for, renderer.recipe_for))
        self.assertEqual(renderer.recipe_for("English", self.job), before)

    def test_source_and_model_or_sampling_changes_are_rejected(self):
        source = dict(mp3_sha256=self.case["original_mp3_sha256"], receipt_sha256=self.case["original_receipt_sha256"],
                      recipe_sha256=self.case["baseline_recipe_sha256"])
        x.validate_case(self.case, self.job, source)
        for key, replacement in (("id", "f" * 64), ("text", "Voles."), ("language", "Korean")):
            bad = dict(self.case); bad[key] = replacement
            with self.assertRaisesRegex(ValueError, "case_identity_changed"):
                x.validate_case(bad, self.job, source)
        for field, replacement in (("speaker", "Other"), ("model", "other/model"), ("sampling", {})):
            bad = copy.deepcopy(self.case["variants"][0]); bad["recipe"][field] = replacement
            bad["recipe_sha256"] = renderer.digest(bad["recipe"])
            with self.assertRaisesRegex(ValueError, "variant_recipe_changed"):
                with x.variant_context(self.job, bad):
                    pass
        with self.assertRaisesRegex(ValueError, "outside_exact_scope"):
            x.instruction(dict(id=c.job_id("en", "Unlisted."), lang="en", language="English", text="Unlisted."))

    def test_real_candidate_receipt_binds_variant_audio_and_model_but_baseline_stays_strict(self):
        selected = self.case["variants"][0]; directory = self.candidate(selected)
        pins = x.candidate_pair(directory, self.job, selected, self.assets)
        receipt = json.loads((directory / (self.job["id"] + ".receipt.json")).read_bytes())
        self.assertEqual(pins["recipe_sha256"], receipt["recipe_sha256"])
        self.assertEqual(receipt["recipe"]["instruct"], selected["instruction"])
        self.assertEqual(pins["receipt_sha256"], c.sha((directory / (self.job["id"] + ".receipt.json")).read_bytes()))
        self.assertIsNone(renderer.verify_clip(directory, self.job))
        with self.assertRaisesRegex(ValueError, "receipt_recipe"):
            x.storage.ready_pair(directory, self.job)
        self.assertIsNotNone(renderer.verify_clip(self.baseline, self.job))
        with self.assertRaisesRegex(ValueError, "model_changed"):
            x.candidate_pair(directory, self.job, selected, "d" * 64)
        with (directory / self.audio_path.name).open("ab") as stream:
            stream.write(b"changed")
        with self.assertRaises(ValueError):
            x.candidate_pair(directory, self.job, selected, self.assets)

    def test_original_receipt_hash_cannot_be_replaced_by_another_valid_receipt(self):
        path = self.baseline / (self.job["id"] + ".receipt.json")
        receipt = json.loads(path.read_bytes()); receipt["generation_seconds"] = 10.0
        c.write_json(path, receipt)
        with self.assertRaisesRegex(ValueError, "original_receipt_changed"):
            x.baseline_pair(self.baseline, self.job, self.case)

    def test_model_loads_once_under_baseline_and_both_recognizers_run_without_source_prompt(self):
        loads, calls = [], []
        fixture = self
        class Producer:
            assets_digest = fixture.assets
            def __init__(self, unused):
                x.untouched(); loads.append("tts")
            def produce(self, job, output, attempt):
                shutil.copyfile(fixture.audio_path, Path(output) / fixture.audio_path.name)
                renderer.checkpoint_receipt(job, output, fixture.stats, dict(natural_eos=True), 0.0, attempt, self.assets_digest)
        class Engine:
            def __init__(self, unused, name):
                self.name = name; loads.append(name)
            def transcribe(self, path, language):
                # The callable accepts no text, instruction, hint, or prompt.
                self.asserted_path = Path(path)
                calls.append((self.name, path.parent.name, language))
                return "Vole."
        with self.request_patch(), contextlib.redirect_stdout(io.StringIO()):
            produced = x.render("unused", "unused", self.baseline, "unused", self.output, producer_factory=Producer)
            report = x.audit("unused", "unused", self.output, "unused", engine_factory=Engine)
        self.assertTrue(produced["complete"]); self.assertTrue(report["complete"])
        self.assertEqual(loads, ["tts", "small", "turbo"])
        self.assertEqual([row[0] for row in calls], ["small", "small", "turbo", "turbo"])
        self.assertTrue(all(row[2] == "en" for row in calls))
        self.assertEqual([row["status"] for row in report["records"]], ["both_normalized_exact"] * 2)
        self.assertTrue(all(report[key] is value for key, value in x.NO_ACTION.items()))
        self.assertTrue(all(row["production_eligible"] is False for row in report["records"]))

    def test_disagreeing_recognizer_stays_review_required_and_tampered_audio_is_incomplete(self):
        for selected in self.case["variants"]:
            self.candidate(selected)
        calls = []
        class Engine:
            def __init__(self, unused, name):
                self.name = name
            def transcribe(self, path, language):
                calls.append(self.name)
                return "Vole extra." if self.name == "small" else "Vole."
        with self.request_patch():
            report = x.audit("unused", "unused", self.output, "unused", engine_factory=Engine)
        self.assertEqual(calls, ["small", "small", "turbo", "turbo"])
        self.assertEqual([row["status"] for row in report["records"]], ["review_required"] * 2)
        target = x.candidate_directory(self.output, self.case["variants"][0]) / self.audio_path.name
        target.write_bytes(target.read_bytes() + b"different_mp3")
        with self.request_patch():
            rejected = x.audit("unused", "unused", self.output, "unused", engine_factory=Engine)
        self.assertFalse(rejected["complete"])
        self.assertEqual(rejected["records"][0]["status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
