"""Focused checkpoint corruption, work partition, and partial failure tests.

Uses a short synthetic PCM fixture solely as an MP3 transport/checkpoint test.
It never invokes a voice model or produces user-facing speech.
"""
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("render_corpus", Path(__file__).with_name("render_corpus.py"))
render = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(render)


class CheckpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="chagok-checkpoint-test-")
        cls.fixture = Path(cls.temporary.name) / "short.mp3"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                        "sine=frequency=440:sample_rate=24000:duration=0.25",
                        "-ac", "1", "-c:a", "libmp3lame", "-b:a", "48k",
                        str(cls.fixture)], check=True, capture_output=True)
        cls.stats = dict(blocked=False, samples=6000, sample_rate=24000, seconds=0.25)
        cls.eos = dict(natural_eos=True, eos_seen=True, cap_reached=False)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def write(self, out, job, attempt=1):
        out = Path(out)
        out.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(self.fixture, out / (job["id"] + ".mp3"))
        return render.checkpoint_receipt(job, out, self.stats, self.eos, 0.01, attempt, "0" * 64)

    def test_eighty_shards_cover_each_actual_job_exactly_once(self):
        corpus = Path(__file__).with_name("corpus.json")
        jobs = render.load_jobs(corpus if corpus.exists() else corpus.with_suffix(".json.gz"))
        parts = [render.select_jobs(jobs, i, 80) for i in range(80)]
        ids = [j["id"] for part in parts for j in part]
        self.assertEqual(len(ids), len(jobs))
        self.assertEqual(len(set(ids)), len(jobs))
        self.assertLessEqual(max(map(len, parts)) - min(map(len, parts)), 1)
        selected = [jobs[0]["id"], jobs[450]["id"], jobs[-1]["id"]]
        self.assertEqual({j["id"] for j in render.select_jobs(jobs, 10, 80, selected)}, set(selected))
        with self.assertRaises(render.ClipError):
            render.select_jobs(jobs, 0, 80, ["not-present"])

    def test_short_clip_reuse_rejects_changed_source_corruption_and_missing_marker(self):
        job = dict(id="short", language="English", text="Water.")
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            self.write(out, job)
            self.assertIsNotNone(render.verify_clip(out, job))
            self.assertIsNone(render.verify_clip(out, dict(job, text="Cold water.")))
            mp3 = out / "short.mp3"
            data = mp3.read_bytes()
            mp3.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            self.assertIsNone(render.verify_clip(out, job))
            self.write(out, job)
            receipt = out / "short.receipt.json"
            row = json.loads(receipt.read_text())
            row["recipe"]["seed"] = 7319
            receipt.write_text(json.dumps(row))
            self.assertIsNone(render.verify_clip(out, job))
            self.write(out, job)
            receipt.unlink()
            self.assertIsNone(render.verify_clip(out, job))

    def test_one_exact_source_uses_verified_seed_without_changing_other_jobs(self):
        job = dict(id="30ac3aa69bc08a9d7508e9b1ea93b9e780372e937647041aa943389f3ca4bb42",
                   language="Japanese", text="水。")
        recovered = render.recipe_for("Japanese", job)
        original = render.recipe_for("Japanese")
        self.assertEqual(recovered["seed"], 7319)
        self.assertEqual({k: v for k, v in recovered.items() if k != "seed"},
                         {k: v for k, v in original.items() if k != "seed"})
        for changed in (dict(job, id="another-id"), dict(job, text="水"),
                        dict(job, language="Korean"),
                        dict(id="long-en", language="English", text="Mom, can I have some cold water?")):
            self.assertEqual(render.seed_for(changed), 5192)
            self.assertEqual(render.recipe_for(changed["language"], changed)["seed"], 5192)
        self.assertEqual(render.recipe_for("Korean")["seed"], 5192)
        with tempfile.TemporaryDirectory() as directory:
            row = self.write(directory, job)
            self.assertEqual(row["seed"], 7319)
            self.assertEqual(row["recipe"]["seed"], 7319)
            self.assertIsNotNone(render.verify_clip(directory, job))
            # Even a self-consistent old recipe hash cannot validate this one recovered source.
            row.update(seed=5192, recipe=original, recipe_sha256=render.digest(original))
            Path(directory, job["id"] + ".receipt.json").write_text(json.dumps(row))
            self.assertIsNone(render.verify_clip(directory, job))

    def test_failed_clip_does_not_stop_other_jobs_and_resume_reuses_completed_clips(self):
        jobs = [dict(id="a", language="English", text="Water."),
                dict(id="b", language="Japanese", text="お水。"),
                dict(id="c", language="Korean", text="물.")]
        owner = self
        calls = []
        class FailingProducer:
            def produce(self, job, output, attempt):
                calls.append((job["id"], attempt))
                if job["id"] == "a":
                    raise render.ClipError("test_generation_failure")
                owner.write(output, job, attempt)
        class RecoveredProducer:
            def produce(self, job, output, attempt):
                calls.append((job["id"], attempt))
                owner.write(output, job, attempt)
        with tempfile.TemporaryDirectory() as directory:
            self.write(directory, jobs[2])
            report = render.run_shard(jobs, directory, 0, 1, FailingProducer)
            self.assertEqual(calls, [("a", 1), ("a", 2), ("b", 1)])
            self.assertEqual((report["status"], report["ready"], report["failed"], report["pending"]),
                             ("incomplete", 2, 1, 0))
            calls.clear()
            report = render.run_shard(jobs, directory, 0, 1, RecoveredProducer)
            self.assertEqual(calls, [("a", 1)])
            self.assertEqual((report["status"], report["generated"], report["reused"]),
                             ("complete", 1, 2))
            def should_not_load():
                raise AssertionError("completed run must not load a voice model")
            report = render.run_shard(jobs, directory, 0, 1, should_not_load)
            self.assertEqual((report["ready"], report["reused"]), (3, 3))

    def test_graceful_stop_keeps_committed_audio_and_reports_remaining_work(self):
        jobs = [dict(id=str(i), language="English", text=f"Test word {i}.") for i in range(3)]
        owner = self
        stop = [False]
        class StopAfterFirst:
            def produce(self, job, output, attempt):
                owner.write(output, job, attempt)
                stop[0] = True
        with tempfile.TemporaryDirectory() as directory:
            report = render.run_shard(jobs, directory, 0, 1, StopAfterFirst,
                                      stop_requested=lambda: stop[0])
            self.assertEqual((report["status"], report["ready"], report["pending"]),
                             ("incomplete", 1, 2))
            self.assertEqual(report["stop_reason"], "stop_requested")
            self.assertIsNotNone(render.verify_clip(directory, jobs[0]))
            persisted = json.loads((Path(directory) / "shard-000-summary.json").read_text())
            self.assertEqual(persisted["ready"] + persisted["failed"] + persisted["pending"], 3)


if __name__ == "__main__":
    unittest.main()
