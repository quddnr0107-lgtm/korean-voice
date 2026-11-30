"""EN/KO independent-evidence boundaries; no model install, inference or API calls."""
from __future__ import annotations
import copy
import importlib
import importlib.metadata
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

m = importlib.import_module("asr-enko-followup")
c = m.c


class ModelAndPartitionTests(unittest.TestCase):
    def test_partition_keeps_languages_separate_and_covers_both_checkpoint_phases(self):
        original = {f"{i:064x}": {} for i in range(320)}
        delta = {f"{1000+i:064x}": {} for i in range(150)}
        cases = [dict(id=ident, lang="en" if index < 96 else "ko", phase="reuse")
                 for index, ident in enumerate(list(original)[:160])]
        cases += [dict(id=ident, lang="ko", phase="delta") for ident in list(delta)[:80]]
        groups = m.partitions(list(reversed(cases)), original, delta, dict(shards=35), 75)
        flat = [case for group in groups for case in group]
        self.assertEqual(len(flat), len(cases))
        self.assertEqual(len({case["id"] for case in flat}), len(cases))
        self.assertEqual({case["id"] for case in flat}, {case["id"] for case in cases})
        self.assertTrue(all(1 <= len(group) <= 75 and len({case["lang"] for case in group}) == 1 for group in groups))
        positions = {"reuse": {ident: index % c.BASE_SHARDS for index, ident in enumerate(sorted(original))},
                     "delta": {ident: index % 35 for index, ident in enumerate(sorted(delta))}}
        for language, phase in (("en", "reuse"), ("ko", "reuse"), ("ko", "delta")):
            observed = [positions[phase][case["id"]] for case in flat if case["lang"] == language and case["phase"] == phase]
            self.assertEqual(observed, sorted(observed))

    def test_model_hash_catches_same_length_changed_payload(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "model.onnx"
            path.write_bytes(b"verified")
            model = dict(m.MODEL, files={path.name: dict(bytes=8, sha256=c.sha(b"verified"))})
            with patch.object(m, "MODEL", model):
                m.verify_models(Path(name))
                path.write_bytes(b"tampered")
                with self.assertRaises(ValueError):
                    m.verify_models(Path(name))

    def test_runtime_uses_declared_language_cpu_and_no_text_bias(self):
        factory = Mock(return_value=object())
        sherpa = SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_sense_voice=factory))
        with patch.object(m, "verify_models"), \
             patch.object(importlib.metadata, "version", side_effect=lambda package: m.RUNTIME[package]), \
             patch.dict("sys.modules", {"sherpa_onnx": sherpa, "numpy": SimpleNamespace()}):
            m.SenseVoiceCPU("unused-model", "ko")
        options = factory.call_args.kwargs
        self.assertEqual(options["language"], "ko")
        self.assertEqual(options["provider"], "cpu")
        self.assertEqual(options["decoding_method"], "greedy_search")
        self.assertIs(options["use_itn"], False)
        for key in ("rule_fsts", "rule_fars", "hr_dict_dir", "hr_rule_fsts", "hr_lexicon"):
            self.assertEqual(options[key], "")
        for key in ("prompt", "text", "source", "hotwords", "lm"):
            self.assertNotIn(key, options)

    def test_audio_only_transcribe_uses_fresh_stream_and_its_result(self):
        stream = SimpleNamespace(accept_waveform=Mock(), result=SimpleNamespace(text="물"))
        recognizer = SimpleNamespace(create_stream=Mock(return_value=stream), decode_stream=Mock())
        samples = Mock()
        samples.astype.return_value.__truediv__ = Mock(return_value=[0.0, 0.25])
        engine = object.__new__(m.SenseVoiceCPU)
        engine.numpy = SimpleNamespace(frombuffer=Mock(return_value=samples), float32="fixture-float32")
        engine.recognizer = recognizer
        self.assertEqual(engine.transcribe(b"\0\0\0\x20"), "물")
        recognizer.create_stream.assert_called_once_with()
        stream.accept_waveform.assert_called_once_with(16000, [0.0, 0.25])
        recognizer.decode_stream.assert_called_once_with(stream)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class ExactInputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="enko-followup-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.plan_sha = "a" * 64
        self.plan = dict(corpus_sha256="b" * 64, sentences_sha256="c" * 64,
                         reviewed_input_sha256="d" * 64, delta_corpus_sha256="e" * 64, shards=2)
        self.jobs, self.original, self.delta = {}, {}, {}
        for lang, text, phase in (("en", "Water.", "reuse"), ("en", "Map.", "reuse"),
                                  ("ko", "물.", "reuse"), ("ko", "지도.", "delta")):
            ident = c.job_id(lang, text)
            job = dict(id=ident, lang=lang, language=c.LANGUAGES[lang], text=text)
            self.jobs[ident] = job
            (self.delta if phase == "delta" else self.original)[ident] = job
        self.jobs = dict(sorted(self.jobs.items()))
        self.source = self.root / "source-clips"
        self.checkpoints = dict(repository=m.REPOSITORY, release_id=c.BASE_RELEASE_ID,
                                corpus_sha256=c.BASE_CORPUS_SHA, shards=c.BASE_SHARDS, assets=[])
        for item in (patch.object(c, "verify_plan", return_value=(self.plan_sha, self.plan, self.jobs, self.delta, {})),
                     patch.object(m.base, "source_jobs", return_value=self.original),
                     patch.object(m.base, "checkpoint_pins", side_effect=lambda: ("1" * 64, self.checkpoints))):
            item.start(); self.addCleanup(item.stop)
        for number, job in enumerate(self.jobs.values()):
            self.make_clip(job, frequency=440 + number * 80)

    def make_clip(self, job, seconds=0.18, frequency=440):
        self.source.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency={frequency}:sample_rate=24000:duration={seconds}", "-ac", "1", "-ar", "24000",
                        "-c:a", "libmp3lame", "-b:a", "48k", str(self.source / (job["id"] + ".mp3"))],
                       check=True, capture_output=True)
        stats = dict(blocked=False, sample_rate=24000, samples=round(seconds * 24000), seconds=seconds)
        m.renderer.checkpoint_receipt(job, self.source, stats, dict(natural_eos=True), 0, 1, "f" * 64)

    def setup_request(self):
        cases = []
        for ident, job in self.jobs.items():
            receipt = (self.source / (ident + ".receipt.json")).read_bytes()
            cases.append(dict(id=ident, lang=job["lang"], phase="delta" if ident in self.delta else "reuse",
                              mp3_sha256=c.sha((self.source / (ident + ".mp3")).read_bytes()),
                              receipt_sha256=c.sha(receipt), recipe_sha256=json.loads(receipt)["recipe_sha256"]))
        request = dict(schema=m.REQUEST_SCHEMA, version=c.VERSION, request_id="enko-fixture", repository=m.REPOSITORY,
            plan_sha256=self.plan_sha, corpus_sha256=self.plan["corpus_sha256"], sentences_sha256=self.plan["sentences_sha256"],
            reviewed_input_sha256=self.plan["reviewed_input_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
            script_sha256=c.sha(Path(m.__file__).read_bytes()), pure_helper_sha256=c.sha(Path(m.base.__file__).read_bytes()),
            checkpoint_inventory_sha256="1" * 64, delta_staging_tag=m.DELTA_TAG, model=m.MODEL,
            runtime=m.RUNTIME, runtime_wheel_sha256=m.WHEELS, settings=m.SETTINGS,
            cases_per_shard=75, max_parallel=2, cases=cases, **m.NO_ACTION)
        self.request = self.root / "request.json"
        c.write_json(self.request, request)
        self.archives, self.delta_assets = {}, []
        for jobs, source, count, target in ((self.original, c.BASE_CORPUS_SHA, c.BASE_SHARDS, self.checkpoints["assets"]),
                                            (self.delta, self.plan["delta_corpus_sha256"], self.plan["shards"], self.delta_assets)):
            for shard in range(count):
                selected = m.storage.chosen_jobs(jobs, shard, count)
                if not selected:
                    continue
                name, raw, _ = m.storage.make_archive(source, shard, count, 0, list(selected.values()), self.source)
                self.archives[name] = raw
                target.append(dict(id=len(self.archives), name=name, size=len(raw), digest="sha256:" + c.sha(raw), state="uploaded"))

    def prepare_language(self, language="en"):
        self.setup_request()
        context = m.validated_request(self.request, self.root)
        shard = next(index for index, group in enumerate(context[-1]) if group[0]["lang"] == language)
        owner = self
        class API:
            def download(self, asset):
                return owner.archives[asset["name"]]
            def release(self, tag):
                owner.assertEqual(tag, m.DELTA_TAG)
                return dict(id=987, draft=True)
            def assets(self, release_id):
                owner.assertEqual(release_id, 987)
                return owner.delta_assets
            def request(self, method, *args, **kwargs):
                raise AssertionError("Fixtures must not perform external API operations: " + method)
        self.clips, self.evidence = self.root / "clips", self.root / "evidence"
        with patch.object(m.storage, "GitHub", return_value=API()):
            report = m.prepare(self.request, self.root, shard, self.clips, self.evidence)
        _, self.inputs = c.read_json(self.evidence / "inputs.json")
        return report

    def exact_factory(self):
        calls = []
        owner = self
        class Engine:
            def transcribe(self, pcm):
                owner.assertIsInstance(pcm, bytes)
                case = owner.inputs[len(calls)]
                calls.append(c.sha(pcm))
                return owner.jobs[case["id"]]["text"]
        return Mock(return_value=Engine()), calls

    def test_same_hash_resume_does_not_reload_model_or_claim_approval(self):
        prepared = self.prepare_language("en")
        self.assertEqual((prepared["language"], prepared["expected"]), ("en", 2))
        factory, calls = self.exact_factory()
        result = m.run(self.request, self.root, self.clips, self.evidence, "unused-model", engine_factory=factory)
        factory.assert_called_once_with("unused-model", "en")
        self.assertEqual(len(calls), 2)
        self.assertTrue(result["complete"])
        self.assertTrue(all(row["exact_normalized"] for row in result["results"]))
        self.assertFalse(result["automatic_approval"])
        self.assertFalse(result["publication_allowed"])
        self.assertTrue(all(row["prompt_used"] is False and row["additional_evidence_only"] is True for row in result["results"]))
        unused = Mock(side_effect=AssertionError("A fully hash-matching resume must not load the model"))
        resumed = m.run(self.request, self.root, self.clips, self.evidence, "unused-model", engine_factory=unused)
        unused.assert_not_called()
        self.assertEqual(resumed["results"], result["results"])

    def test_changed_mp3_cannot_reuse_a_previously_valid_transcript(self):
        self.prepare_language()
        factory, _ = self.exact_factory()
        m.run(self.request, self.root, self.clips, self.evidence, "unused-model", engine_factory=factory)
        target = self.clips / (self.inputs[0]["id"] + ".mp3")
        target.write_bytes(target.read_bytes() + b"changed after previous recognition")
        unused = Mock(side_effect=AssertionError("Invalid MP3 must not reach the model, and the other clip can resume"))
        result = m.run(self.request, self.root, self.clips, self.evidence, "unused-model", engine_factory=unused)
        unused.assert_not_called()
        self.assertEqual(result["results"][0]["status"], "error")
        self.assertEqual(result["recognized"], 1)
        self.assertFalse(result["complete"])

    def test_changed_receipt_during_inference_is_rejected_after_model_returns(self):
        self.prepare_language()
        target = self.clips / (self.inputs[0]["id"] + ".receipt.json")
        owner = self
        class Engine:
            def transcribe(self, pcm):
                target.write_bytes(target.read_bytes() + b"\n")
                return owner.jobs[owner.inputs[0]["id"]]["text"]
        result = m.run(self.request, self.root, self.clips, self.evidence, "unused-model",
                       engine_factory=lambda directory, language: Engine())
        self.assertEqual(result["results"][0]["status"], "error")
        self.assertTrue(result["results"][0]["model_invoked"])
        self.assertIsNone(result["results"][0]["model_executed"])
        self.assertFalse(result["complete"])

    def test_korean_reuse_and_delta_over_30_seconds_defer_without_loading_model(self):
        for job in self.jobs.values():
            if job["lang"] == "ko":
                self.make_clip(job, seconds=30.1)
        prepared = self.prepare_language("ko")
        self.assertEqual(prepared["language"], "ko")
        self.assertEqual({row["phase"] for row in self.inputs}, {"reuse", "delta"})
        factory = Mock(side_effect=AssertionError("Over-limit audio must not load or invoke the model"))
        result = m.run(self.request, self.root, self.clips, self.evidence, "unused-model", engine_factory=factory)
        factory.assert_not_called()
        self.assertEqual(result["statuses"], {"deferred_over_30_seconds": 2})
        self.assertTrue(result["processing_complete"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["recognized"], 0)
        self.assertTrue(all(row["text"] is None and row["model_executed"] is False for row in result["results"]))

    def test_model_initialization_failure_leaves_remaining_inputs_pending(self):
        self.prepare_language()
        factory = Mock(side_effect=RuntimeError("fixture model load failure"))
        result = m.run(self.request, self.root, self.clips, self.evidence, "unused-model", engine_factory=factory)
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(result["statuses"], {"error": 1})
        self.assertEqual(len(result["pending_ids"]), 1)
        self.assertFalse(result["processing_complete"])
        self.assertFalse(result["complete"])

    def test_prepared_language_and_source_phase_cannot_be_changed(self):
        self.prepare_language()
        path = self.evidence / "prepared.json"
        _, prepared = c.read_json(path)
        prepared["language"] = "ko"
        c.write_json(path, prepared)
        factory = Mock(side_effect=AssertionError("Changed declared language must fail before loading the model"))
        with self.assertRaisesRegex(ValueError, "prepared_identity_changed"):
            m.run(self.request, self.root, self.clips, self.evidence, "unused-model", engine_factory=factory)
        factory.assert_not_called()
        _, request = c.read_json(self.request)
        request["cases"][0]["phase"] = "delta" if request["cases"][0]["phase"] == "reuse" else "reuse"
        c.write_json(self.request, request)
        with self.assertRaisesRegex(ValueError, "source_or_recipe_invalid"):
            m.validated_request(self.request, self.root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
