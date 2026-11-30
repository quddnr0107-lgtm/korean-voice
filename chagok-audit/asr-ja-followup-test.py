"""Boundary tests with real local MP3 fixtures; no model install, ASR or API calls."""
from __future__ import annotations
import copy
import importlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

m = importlib.import_module("asr-ja-followup")
r = importlib.import_module("repair-common")
c = m.c


class ModelAndPartitionTests(unittest.TestCase):
    def test_source_groups_partition_without_duplicate_or_missing_ids(self):
        original = {f"{i:064x}": {} for i in range(1600)}
        cases = [dict(id=ident) for ident in list(original)[::2]]
        groups = m.partitions(cases, original, 75)
        flat = [case["id"] for group in groups for case in group]
        self.assertEqual(len(flat), len(set(flat)))
        self.assertEqual(set(flat), {case["id"] for case in cases})
        self.assertTrue(all(1 <= len(group) <= 75 for group in groups))
        # Sorting by source checkpoint shard limits redundant TAR downloads.
        self.assertEqual([int(ident, 16) % 80 for ident in flat], sorted(int(ident, 16) % 80 for ident in flat))

    def test_model_file_hash_is_checked_in_addition_to_size(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            path = root / "model.onnx"
            path.write_bytes(b"verified")
            fixture = dict(m.MODEL, files={path.name: dict(bytes=8, sha256=c.sha(b"verified"))})
            with patch.object(m, "MODEL", fixture):
                m.verify_models(root)
                path.write_bytes(b"tampered")
                with self.assertRaisesRegex(ValueError, "model_file_pin"):
                    m.verify_models(root)

    def test_runtime_constructor_uses_cpu_greedy_and_no_text_bias(self):
        factory = Mock(return_value=object())
        sherpa = SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_transducer=factory))
        with patch.object(m, "verify_models"), patch.object(m, "no_credentials"), \
             patch.object(m.importlib.metadata, "version", side_effect=lambda key: m.RUNTIME[key]), \
             patch.dict("sys.modules", {"sherpa_onnx": sherpa, "numpy": SimpleNamespace()}):
            m.ReazonCPU("unused-model-directory")
        options = factory.call_args.kwargs
        self.assertEqual(options["provider"], "cpu")
        self.assertEqual(options["decoding_method"], "greedy_search")
        for key in ("hotwords_file", "lm", "bpe_vocab", "rule_fsts", "rule_fars", "hr_dict_dir", "hr_lexicon", "lodr_fst"):
            self.assertEqual(options[key], "")
        self.assertNotIn("prompt", options)
        self.assertEqual(options["dither"], 0.0)

    def test_pinned_runtime_reads_stream_result_with_audio_only_arguments(self):
        stream = SimpleNamespace(accept_waveform=Mock(), result=SimpleNamespace(text="ポンチョ"))
        recognizer = SimpleNamespace(create_stream=Mock(return_value=stream), decode_stream=Mock())
        samples = Mock()
        cast = samples.astype.return_value
        cast.__truediv__ = Mock(return_value=[0.0, 0.25])
        engine = object.__new__(m.ReazonCPU)
        engine.numpy = SimpleNamespace(frombuffer=Mock(return_value=samples), float32="fixture-float32")
        engine.recognizer = recognizer
        self.assertEqual(engine.transcribe(b"\0\0\0\x20"), "ポンチョ")
        recognizer.create_stream.assert_called_once_with()
        stream.accept_waveform.assert_called_once_with(16000, [0.0, 0.25])
        recognizer.decode_stream.assert_called_once_with(stream)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class ExactInputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="ja-followup-test-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.plan_sha = "a" * 64
        self.plan = dict(corpus_sha256="b" * 64, sentences_sha256="c" * 64, reviewed_input_sha256="d" * 64)
        self.jobs = {}
        for text in ("ポンチョ。", "タンジェリンを一つ。"):
            ident = c.job_id("ja", text)
            self.jobs[ident] = dict(id=ident, lang="ja", language="Japanese", text=text)
        self.jobs = dict(sorted(self.jobs.items()))
        self.ident = next(ident for ident, job in self.jobs.items() if job["text"] == "ポンチョ。")
        self.original = self.root / "original"
        self.candidates = self.root / "candidates"
        self.pin_digest = "e" * 64
        self.checkpoints = dict(repository=m.REPOSITORY, release_id=c.BASE_RELEASE_ID, corpus_sha256=c.BASE_CORPUS_SHA,
                                shards=c.BASE_SHARDS, assets=[])
        self.patches = [patch.object(c, "verify_plan", return_value=(self.plan_sha, self.plan, self.jobs, {}, {})),
                        patch.object(m, "source_jobs", return_value=self.jobs),
                        patch.object(m, "checkpoint_pins", side_effect=lambda: (self.pin_digest, self.checkpoints))]
        for item in self.patches:
            item.start(); self.addCleanup(item.stop)
        for number, job in enumerate(self.jobs.values()):
            self.make_clip(self.original, job, frequency=440 + number * 80)
        for seed in (7319, 9601):
            self.make_clip(self.candidates / f"seed-{seed}", self.jobs[self.ident], seed=seed, frequency=700 + seed % 100)
        self.case_list = []
        for ident, job in self.jobs.items():
            case = dict(id=ident, original=self.pins(self.original, job), candidates=[])
            if ident == self.ident:
                for seed in (7319, 9601):
                    case["candidates"].append(dict(artifact="pilot", seed=seed,
                        **self.pins(self.candidates / f"seed-{seed}", job)))
            self.case_list.append(case)

    def make_clip(self, directory, job, seed=None, seconds=0.18, frequency=440):
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (job["id"] + ".mp3")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"sine=frequency={frequency}:sample_rate=24000:duration={seconds}", "-ac", "1", "-ar", "24000",
                        "-c:a", "libmp3lame", "-b:a", "48k", str(path)], check=True, capture_output=True)
        stats = dict(blocked=False, sample_rate=24000, samples=round(seconds * 24000), seconds=seconds)
        if seed is None:
            m.renderer.checkpoint_receipt(job, directory, stats, dict(natural_eos=True), 0, 1, "f" * 64)
        else:
            with r.exact_seeds([(job, seed)]):
                m.renderer.checkpoint_receipt(job, directory, stats, dict(natural_eos=True), 0, 1, "f" * 64)

    def pins(self, directory, job):
        return dict(mp3_sha256=c.sha((directory / (job["id"] + ".mp3")).read_bytes()),
                    receipt_sha256=c.sha((directory / (job["id"] + ".receipt.json")).read_bytes()))

    def setup_request(self, cases=None):
        self.raw_archives = {}
        for shard in range(len(self.jobs)):
            selected = m.storage.chosen_jobs(self.jobs, shard, c.BASE_SHARDS)
            name, raw, _ = m.storage.make_archive(c.BASE_CORPUS_SHA, shard, c.BASE_SHARDS, 0, list(selected.values()), self.original)
            self.raw_archives[name] = raw
        self.checkpoints["assets"] = [dict(id=index + 1, name=name, size=len(raw), digest="sha256:" + c.sha(raw), state="uploaded")
                                      for index, (name, raw) in enumerate(self.raw_archives.items())]
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as target:
            for path in sorted(self.candidates.rglob("*")):
                if path.is_file():
                    target.writestr(str(path.relative_to(self.candidates)), path.read_bytes())
        self.candidate_archive = archive.getvalue()
        self.artifact = dict(artifact_id=10, run_id=20, head_sha="1" * 40, name="repair-fixture", sha256=c.sha(self.candidate_archive),
                             workflow_path=".github/workflows/chagok-repair.yml")
        cases = copy.deepcopy(cases if cases is not None else self.case_list)
        selected = self.root / "selection.json"
        has_candidates = any(case.get("candidates") for case in cases)
        c.write_json(selected, dict(cases=cases, candidate_artifacts={"pilot": self.artifact} if has_candidates else {}))
        self.request = self.root / "request.json"
        m.make_request(self.root, selected, self.request, "ja-fixture", 75, 2)

    def prepare_evidence(self, cases=None):
        self.setup_request(cases)
        owner = self
        class API:
            repo = m.REPOSITORY
            def download(self, asset):
                return owner.raw_archives[asset["name"]]
            def request(self, method, url, binary=False):
                if method != "GET":
                    raise AssertionError("Follow-up must never mutate an external service")
                if "/actions/runs/" in url:
                    return dict(id=20, head_sha="1" * 40, repository=dict(full_name=self.repo),
                                path=owner.artifact["workflow_path"], status="completed", conclusion="success")
                if binary:
                    return owner.candidate_archive
                return dict(id=10, name=owner.artifact["name"], expired=False, workflow_run=dict(id=20, head_sha="1" * 40),
                            size_in_bytes=len(owner.candidate_archive), digest="sha256:" + c.sha(owner.candidate_archive))
        self.clips, self.evidence = self.root / "clips", self.root / "evidence"
        with patch.object(m.storage, "GitHub", return_value=API()):
            return m.prepare(self.request, self.root, 0, self.clips, self.evidence)

    def test_original_and_two_candidates_are_exactly_pinned_and_remain_unapproved(self):
        prepared = self.prepare_evidence()
        self.assertEqual(prepared["expected"], 4)
        _, inputs = c.read_json(self.evidence / "inputs.json")
        calls = []
        owner = self
        class Engine:
            def transcribe(self, pcm):
                owner.assertIsInstance(pcm, bytes)
                index = len(calls)
                calls.append(c.sha(pcm))
                return owner.jobs[inputs[index]["id"]]["text"]
        factory = Mock(return_value=Engine())
        result = m.run(self.request, self.root, self.clips, self.evidence, "unused-model", engine_factory=factory)
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(len(calls), 4)
        self.assertTrue(result["complete"])
        self.assertTrue(all(row["exact_normalized"] for row in result["results"]))
        self.assertFalse(result["publication_allowed"])
        self.assertFalse(result["automatic_approval"])
        self.assertTrue(all(row["prompt_used"] is False and row["additional_evidence_only"] is True for row in result["results"]))
        unused = Mock(side_effect=AssertionError("Verified resume should not reload the model"))
        resumed = m.run(self.request, self.root, self.clips, self.evidence, "unused-model", engine_factory=unused)
        unused.assert_not_called()
        self.assertEqual(resumed["results"], result["results"])

    def test_tampered_selected_audio_is_an_error_and_cannot_reuse_a_transcript(self):
        self.prepare_evidence()
        _, rows = c.read_json(self.evidence / "inputs.json")
        first = rows[0]
        path = self.clips / first["key"] / (first["id"] + ".mp3")
        path.write_bytes(path.read_bytes() + b"changed")
        result = m.run(self.request, self.root, self.clips, self.evidence, "unused",
                       engine_factory=lambda _: SimpleNamespace(transcribe=lambda pcm: "別の語"))
        self.assertEqual(result["results"][0]["status"], "error")
        self.assertFalse(result["complete"])
        self.assertEqual(result["recognized"], 3)

    def test_candidate_receipt_for_another_seed_is_rejected_even_with_matching_audio_hash(self):
        job = self.jobs[self.ident]
        directory = self.candidates / "seed-7319"
        spec = dict(kind="candidate", seed=9601, **self.pins(directory, job))
        with self.assertRaisesRegex(ValueError, "recipe"):
            m.pair(directory, spec, job)

    def test_over_30_seconds_is_explicitly_deferred_without_loading_model(self):
        job = self.jobs[self.ident]
        self.make_clip(self.original, job, seconds=30.1)
        case = dict(id=self.ident, original=self.pins(self.original, job), candidates=[])
        self.prepare_evidence([case])
        factory = Mock(side_effect=AssertionError("Over-limit input must not invoke recognition"))
        result = m.run(self.request, self.root, self.clips, self.evidence, "unused", engine_factory=factory)
        factory.assert_not_called()
        self.assertTrue(result["processing_complete"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["recognized"], 0)
        self.assertEqual(result["results"][0]["status"], "deferred_over_30_seconds")
        self.assertIsNone(result["results"][0]["text"])

    def test_model_initialization_failure_is_not_retried_for_every_input(self):
        self.prepare_evidence()
        factory = Mock(side_effect=RuntimeError("fixture runtime failure"))
        result = m.run(self.request, self.root, self.clips, self.evidence, "unused", engine_factory=factory)
        self.assertEqual(factory.call_count, 1)
        self.assertEqual(result["statuses"], {"error": 1})
        self.assertEqual(len(result["pending_keys"]), 3)
        self.assertFalse(result["complete"])

    def test_only_requested_original_pairs_are_written_from_a_verified_archive(self):
        job = self.jobs[self.ident]
        with patch.object(c, "BASE_SHARDS", 1):
            name, raw, _ = m.storage.make_archive(c.BASE_CORPUS_SHA, 0, 1, 0, list(self.jobs.values()), self.original)
            case = dict(id=self.ident, original=self.pins(self.original, job))
            destination = self.root / "selected-only"
            m.restore_selected(SimpleNamespace(download=lambda asset: raw), self.jobs, [case], destination,
                                [dict(id=1, name=name)])
        self.assertEqual([p.name for p in destination.iterdir()], [self.ident + "--original"])
        self.assertEqual(len(list(destination.rglob("*.mp3"))), 1)

    def test_request_cannot_change_model_prompt_policy_or_original_hash(self):
        self.setup_request()
        raw, request = c.read_json(self.request)
        request["settings"]["expected_text_prompt"] = True
        c.write_json(self.request, request)
        with self.assertRaisesRegex(ValueError, "contract_changed"):
            m.validated_request(self.request, self.root)
        self.request.write_bytes(raw)
        request = json.loads(raw)
        request["cases"][0]["original"]["receipt_sha256"] = "bad"
        c.write_json(self.request, request)
        with self.assertRaisesRegex(ValueError, "original_audio_pins"):
            m.validated_request(self.request, self.root)

    def test_original_only_request_from_inventory_requires_the_actual_original_pairs(self):
        inventory = dict(schema="chagok-bora-v2-restored/v1", complete=True,
                         corpus_sha256=self.plan["corpus_sha256"],
                         clips=[dict(id=job["id"], origin="v1_reused", **self.pins(self.original, job))
                                for job in self.jobs.values()])
        inventory_path, ids_path = self.root / "inventory.json", self.root / "ids.json"
        digest = c.write_json(inventory_path, inventory)
        c.write_json(ids_path, [self.ident])
        target = self.root / "original-request.json"
        result = m.make_original_request(self.root, inventory_path, ids_path, target, "original-only")
        self.assertEqual(result["cases"], 1)
        _, request = c.read_json(target)
        self.assertEqual(request["source_inventory_sha256"], digest)
        self.assertEqual(request["candidate_artifacts"], {})
        self.assertEqual(request["cases"][0]["original"], self.pins(self.original, self.jobs[self.ident]))
        next(row for row in inventory["clips"] if row["id"] == self.ident)["origin"] = "reviewed_repair"
        c.write_json(inventory_path, inventory)
        with self.assertRaisesRegex(ValueError, "not_original"):
            m.make_original_request(self.root, inventory_path, ids_path, target, "must-reject-repair")

    def test_cached_request_uses_sealed_artifact_receipts_and_rejects_changed_archive(self):
        full = importlib.import_module("asr-full-run")
        fixtures = importlib.import_module("asr-full-test")
        evidence = self.root / "old-asr"
        results = evidence / "results"
        results.mkdir(parents=True)
        jobs_path, prepared_path = evidence / "jobs.json", evidence / "prepared.json"
        inventory = []
        for job in self.jobs.values():
            pins = self.pins(self.original, job)
            inventory.append(dict(id=job["id"], language="ja", **pins))
            flagged = job["id"] == self.ident
            row = fixtures.result_for(job, pins["mp3_sha256"], text="異なる認識" if flagged else job["text"],
                                      status="review_required" if flagged else "matched", same_reading=not flagged)
            c.write_json(results / (job["id"] + ".asr.json"), row)
        prepared = dict(schema=full.PREPARED_SCHEMA, version=c.VERSION, complete=True,
                        request_id="authentic-original-asr", request_sha256="8" * 64, phase="reuse",
                        workflow_source_commit="1" * 40, workflow_run_id="55", corpus_sha256=self.plan["corpus_sha256"],
                        source_corpus_sha256=c.BASE_CORPUS_SHA, shard=0, shards=1, expected=2,
                        jobs_sha256=c.write_json(jobs_path, list(self.jobs.values())),
                        recognizer_sha256=c.sha((full.ROOT / "asr-audit.py").read_bytes()),
                        model_names=["small", "turbo"], model_pins=full.recognizer.MODELS,
                        runtime=full.RUNTIME, settings=full.SETTINGS, clips=inventory, automatic_approval=False)
        c.write_json(prepared_path, prepared)
        full.seal(prepared_path, jobs_path, results, self.original)
        archive_path = self.root / "85.zip"
        with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(prepared_path, "prepared.json")
            archive.write(jobs_path, "jobs.json")
            for path in results.iterdir():
                archive.write(path, "results/" + path.name)
        digest = c.sha(archive_path.read_bytes())
        asset = dict(id=85, name="chagok-v2-asr-reuse-s0-55", expired=False, digest="sha256:" + digest,
                     workflow_run=dict(id=55, head_sha="1" * 40))
        cache_path, collection_path = self.root / "cache.json", self.root / "collection-request.json"
        c.write_json(cache_path, dict(schema="chagok-downloaded-asr-evidence/v1",
            runs={"55": dict(run=dict(id=55, head_sha="1" * 40, repository=dict(full_name=m.REPOSITORY),
                                     path=".github/workflows/chagok-full-speech-audit.yml"), artifacts=[asset])},
            archives={"85": dict(file=archive_path.name, sha256=digest)}))
        c.write_json(collection_path, dict(schema="chagok-asr-collection-request/v1", corpus_sha256=self.plan["corpus_sha256"],
            phases=["reuse"], require_complete=True,
            runs=[dict(run_id=55, source_commit="1" * 40, phase="reuse", request_sha256="8" * 64)]))
        output = self.root / "cached-request.json"
        self.plan["reuse_candidates"] = 2
        with patch.object(c, "original_jobs", return_value=self.jobs), patch.object(c, "BASE_SHARDS", 1):
            result = m.make_cached_request(self.root, cache_path, collection_path, None, output, "cached-originals")
            self.assertEqual(result["cases"], 1)
            _, request = c.read_json(output)
            self.assertEqual(request["cases"], [dict(id=self.ident, original=self.pins(self.original, self.jobs[self.ident]))])
            self.assertEqual(request["source_asr_evidence"]["artifacts"][0]["artifact_sha256"], digest)
            self.assertEqual(request["source_asr_evidence"]["artifacts"][0]["prepared_sha256"], c.sha(prepared_path.read_bytes()))
            self.assertFalse(request["automatic_approval"])
            archive_path.write_bytes(archive_path.read_bytes() + b"changed")
            with self.assertRaisesRegex(ValueError, "cached_archive_digest"):
                m.make_cached_request(self.root, cache_path, collection_path, None, output, "must-reject-changed-cache")


if __name__ == "__main__":
    unittest.main()
