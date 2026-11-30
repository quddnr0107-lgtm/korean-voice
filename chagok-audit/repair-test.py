"""Focused repair boundary tests using local tone fixtures; no TTS, ASR, or API runs."""
from __future__ import annotations
import copy
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

r = importlib.import_module("repair-common")
run = importlib.import_module("repair-run")
overlay = importlib.import_module("repair-overlay")
assembly = importlib.import_module("repair-assemble")
c = r.c


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class RepairBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.baseline = self.root / "baseline"
        self.candidates = self.root / "candidates"
        self.baseline.mkdir(); self.candidates.mkdir()
        self.job = dict(id=c.job_id("en", "Map."), lang="en", language="English", text="Map.")
        self.jobs = {self.job["id"]: self.job}
        self.plan_sha = "b" * 64
        self.plan = dict(corpus_sha256="c" * 64, reviewed_input_sha256="d" * 64,
                         reuse_candidates=1, new_clips=0)
        self.mock_plan = patch.object(c, "verify_plan", return_value=(self.plan_sha, self.plan, self.jobs, {}, {}))
        self.mock_plan.start()
        self.base_receipt, self.base_audio = self.make_clip(self.baseline, None, 440)
        self.make_clip(r.candidate_directory(self.candidates, 7319), 7319, 660)
        self.request_path = self.root / "request.json"
        self.request = dict(schema=r.REQUEST_SCHEMA, version=c.VERSION, plan_sha256=self.plan_sha,
                            corpus_sha256=self.plan["corpus_sha256"], reviewed_input_sha256=self.plan["reviewed_input_sha256"],
                            renderer_sha256=c.BASE_RENDERER_SHA,
                            recognizer_sha256=c.sha((r.ROOT / "asr-audit.py").read_bytes()),
                            authorized_to_generate=True, candidate_only=True, automatic_approval=False,
                            max_attempts_per_seed=1, asr_models=["small", "turbo"], always_run_both_asr=True,
                            cases=[dict(id=self.job["id"], source_sha256=r.renderer.source_hash(self.job),
                                        original_mp3_sha256=c.sha(self.base_audio), seeds=[7319],
                                        baseline_recipe_sha256=r.renderer.digest(r.renderer.recipe_for("English", self.job)))])
        c.write_json(self.request_path, self.request)
        self.write_baseline_report()

    def tearDown(self):
        self.mock_plan.stop()
        self.temporary.cleanup()
        self.assertEqual(r.renderer.SEED_OVERRIDES, r.BASE_OVERRIDES)

    def make_clip(self, directory, seed, frequency):
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (self.job["id"] + ".mp3")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        f"sine=frequency={frequency}:sample_rate=24000:duration=0.18", "-ac", "1", "-ar", "24000",
                        "-c:a", "libmp3lame", "-b:a", "48k", str(path)], check=True, capture_output=True)
        stats = dict(blocked=False, sample_rate=24000, samples=4320, seconds=0.18)
        if seed is None:
            r.renderer.checkpoint_receipt(self.job, directory, stats, dict(natural_eos=True), 0.0, 1, "a" * 64)
        else:
            with r.exact_seeds([(self.job, seed)]):
                r.renderer.checkpoint_receipt(self.job, directory, stats, dict(natural_eos=True), 0.0, 1, "a" * 64)
        return (directory / (self.job["id"] + ".receipt.json")).read_bytes(), path.read_bytes()

    def write_baseline_report(self):
        c.write_json(self.candidates / "repair-baseline.json", dict(
            schema="chagok-bora-repair-baseline/v1", complete=True,
            request_sha256=c.sha(self.request_path.read_bytes()),
            clips=[dict(id=self.job["id"], mp3_sha256=c.sha(self.base_audio),
                        receipt_sha256=c.sha(self.base_receipt), model_asset_manifest_sha256="a" * 64)]))

    def fake_transcribe(self, args, text="Map."):
        job = json.loads(Path(args.jobs).read_bytes())[0]
        audio = (Path(args.clips) / (job["id"] + ".mp3")).read_bytes()
        exact = r.asr.normalized(job["text"]) == r.asr.normalized(text)
        model = args.model_names
        value = dict(id=job["id"], language=job["lang"], source=job["text"], source_sha256=job["id"],
                     mp3_sha256=c.sha(audio), prompt_used=False, status="matched" if exact else "review_required",
                     attempts=[dict(model=model, revision=r.asr.MODELS[model]["revision"], text=text,
                                    exact_normalized=exact, same_reading=exact, character_errors=0 if exact else 3, cer=0 if exact else 1)])
        c.write_json(Path(args.output) / (job["id"] + ".asr.json"), value)

    def audit(self, bad_small=False):
        def transcribe(args):
            self.fake_transcribe(args, "Map the." if bad_small and args.model_names == "small" else "Map.")
        with patch.object(r.asr, "transcribe", side_effect=transcribe):
            return run.audit(self.request_path, self.root, self.candidates, "unused-models")

    def approve(self):
        report = self.audit()
        review = self.root / "review.json"
        c.write_json(review, dict(schema="chagok-bora-repair-review/v1",
                                  request_sha256=c.sha(self.request_path.read_bytes()),
                                  audit_sha256=c.sha((self.candidates / "repair-audit.json").read_bytes()),
                                  decisions=[dict(id=self.job["id"], seed=7319,
                                                  mp3_sha256=report["records"][0]["mp3_sha256"], decision="approve",
                                                  reason="Fixture source and two independent exact transcripts reviewed.")]))
        output = self.root / "approved"
        result = overlay.approve(self.request_path, self.root, self.candidates, review, output)
        return output, result["overlay_sha256"]

    def test_seed_scope_keeps_every_other_recipe_unchanged_and_restores_after_error(self):
        baseline = r.renderer.recipe_for("English", self.job)
        other = dict(id=c.job_id("ko", "지도."), lang="ko", language="Korean", text="지도.")
        with self.assertRaisesRegex(RuntimeError, "fixture"):
            with r.exact_seeds([(self.job, 7319)]):
                changed = r.renderer.recipe_for("English", self.job)
                self.assertEqual(changed, dict(baseline, seed=7319))
                self.assertEqual(r.renderer.seed_for(other), 5192)
                raise RuntimeError("fixture")
        self.assertEqual(r.renderer.recipe_for("English", self.job), baseline)
        with self.assertRaisesRegex(ValueError, "receipt_recipe"):
            r.storage.ready_pair(r.candidate_directory(self.candidates, 7319), self.job)
        c.check_renderer()

    def test_candidate_requires_exact_payload_and_cannot_change_pitch_or_top_level_seed(self):
        directory = r.candidate_directory(self.candidates, 7319)
        _, _, pins = r.candidate_pair(directory, self.job, 7319)
        with self.assertRaisesRegex(ValueError, "approved_payload"):
            r.candidate_pair(directory, self.job, 7319, dict(pins, mp3_sha256="f" * 64))
        path = directory / (self.job["id"] + ".receipt.json")
        original = path.read_bytes()
        altered = json.loads(original)
        altered["recipe"]["pitch_shift"] = 1
        altered["recipe_sha256"] = r.renderer.digest(altered["recipe"])
        c.write_json(path, altered)
        with self.assertRaisesRegex(ValueError, "receipt_recipe"):
            r.candidate_pair(directory, self.job, 7319)
        path.write_bytes(original)
        altered = json.loads(original); altered["seed"] = 5192
        c.write_json(path, altered)
        with self.assertRaisesRegex(ValueError, "signal_decode_or_seed"):
            r.candidate_pair(directory, self.job, 7319)

    def test_both_models_run_for_every_seed_even_when_small_matches(self):
        self.request["cases"][0]["seeds"] = [7319, 9601]
        c.write_json(self.request_path, self.request)
        self.make_clip(r.candidate_directory(self.candidates, 9601), 9601, 880)
        self.write_baseline_report()
        calls = []
        def recognize(args):
            calls.append((Path(args.clips).name, args.model_names))
            self.fake_transcribe(args)
        with patch.object(r.asr, "transcribe", side_effect=recognize):
            result = run.audit(self.request_path, self.root, self.candidates, "unused-models")
        self.assertEqual(calls, [("seed-7319", "small"), ("seed-7319", "turbo"),
                                 ("seed-9601", "small"), ("seed-9601", "turbo")])
        self.assertTrue(result["complete"])
        self.assertEqual([row["status"] for row in result["records"]], ["both_normalized_exact"] * 2)
        self.assertFalse(result["automatic_approval"])

    def test_disagreeing_asr_cannot_be_promoted_by_an_approval_flag(self):
        report = self.audit(bad_small=True)
        self.assertEqual(report["records"][0]["status"], "review_required")
        review = self.root / "review.json"
        c.write_json(review, dict(schema="chagok-bora-repair-review/v1",
                                  request_sha256=c.sha(self.request_path.read_bytes()),
                                  audit_sha256=c.sha((self.candidates / "repair-audit.json").read_bytes()),
                                  decisions=[dict(id=self.job["id"], seed=7319, decision="approve", reason="Fixture",
                                                  mp3_sha256=report["records"][0]["mp3_sha256"])]))
        with self.assertRaisesRegex(ValueError, "candidate_not_checked"):
            overlay.approve(self.request_path, self.root, self.candidates, review, self.root / "approved")

    def test_approved_overlay_preserves_baseline_and_exact_gapless_decoding(self):
        approved, digest = self.approve()
        manifest, entries, _ = r.load_overlay(approved, digest, self.root)
        with self.assertRaisesRegex(ValueError, "overlay_contract"):
            r.load_overlay(approved, "f" * 64, self.root)
        c.write_json(self.baseline / "bake-restored.json", dict(
            schema="chagok-bora-v2-restored/v1", complete=True, corpus_sha256=self.plan["corpus_sha256"],
            unique_clips=1, reused_clips=1, new_clips=0,
            clips=[dict(id=self.job["id"], origin="v1_reused", mp3_sha256=c.sha(self.base_audio),
                        receipt_sha256=c.sha(self.base_receipt), mp3_bytes=len(self.base_audio))]))
        merged = self.root / "merged"
        result = overlay.apply(self.root, approved, digest, self.baseline, merged)
        self.assertEqual(result["actual_reused_clips"], 0)
        self.assertEqual((self.baseline / (self.job["id"] + ".mp3")).read_bytes(), self.base_audio)
        self.assertEqual((merged / (self.job["id"] + ".mp3")).read_bytes(),
                         (approved / (self.job["id"] + ".mp3")).read_bytes())
        with self.assertRaisesRegex(ValueError, "receipt_recipe"):
            r.approved_pair(merged, self.job, {})
        pcm = assembly.OverlayPCM(entries)(merged, self.job, {})
        expected = assembly.decode_clip(approved / (self.job["id"] + ".mp3"))
        self.assertEqual(pcm, expected)
        self.assertEqual(len(pcm) // 2, 4320)
        self.assertEqual(manifest["corpus_sha256"], self.plan["corpus_sha256"])


if __name__ == "__main__":
    unittest.main()
