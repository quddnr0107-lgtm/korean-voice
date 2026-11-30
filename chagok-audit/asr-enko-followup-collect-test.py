"""Exact artifact/MP3 provenance and partial EN/KO collection; entirely local fixtures."""
from __future__ import annotations
import collections
import contextlib
import copy
import importlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

m = importlib.import_module("asr-enko-followup-collect")
f, c = m.f, m.c


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="enko-collection-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.jobs, self.original, self.delta = {}, {}, {}
        for lang, text, phase in (("en", "Water.", "reuse"), ("en", "Vole.", "reuse"),
                                  ("ko", "물.", "reuse"), ("ko", "보충된 문장.", "delta")):
            ident = c.job_id(lang, text)
            job = dict(id=ident, lang=lang, language=c.LANGUAGES[lang], text=text)
            self.jobs[ident] = job
            (self.delta if phase == "delta" else self.original)[ident] = job
        self.plan = dict(corpus_sha256="a" * 64, sentences_sha256="b" * 64,
                         reviewed_input_sha256="c" * 64, delta_corpus_sha256="d" * 64, shards=35)
        self.assets = {"reuse": [], "delta": []}
        for phase, jobs, source, count in (("reuse", self.original, c.BASE_CORPUS_SHA, c.BASE_SHARDS),
                                           ("delta", self.delta, self.plan["delta_corpus_sha256"], self.plan["shards"])):
            for index, _ in enumerate(sorted(jobs)):
                digest = c.sha(f"checkpoint-{phase}-{index}".encode())
                name = f.storage.archive_name(source, index % count, count, 0, digest)
                self.assets[phase].append(dict(id=(100 if phase == "reuse" else 1000) + index, name=name,
                                               digest="sha256:" + digest, size=10240))
        self.pins = dict(assets=self.assets["reuse"])
        for item in (patch.object(c, "verify_plan", return_value=("e" * 64, self.plan, self.jobs, self.delta, {})),
                     patch.object(f.base, "source_jobs", return_value=self.original),
                     patch.object(f.base, "checkpoint_pins", return_value=("f" * 64, self.pins))):
            item.start(); self.addCleanup(item.stop)
        cases = [dict(id=ident, lang=job["lang"], phase="delta" if ident in self.delta else "reuse",
                      mp3_sha256=c.sha(("MP3-" + ident).encode()), receipt_sha256=c.sha(("receipt-" + ident).encode()),
                      recipe_sha256=c.recipe_digest(f.renderer.recipe_for(job["language"], job)))
                 for ident, job in sorted(self.jobs.items())]
        self.followup = dict(schema=f.REQUEST_SCHEMA, version=c.VERSION, request_id="enko-collection-fixture",
            repository=f.REPOSITORY, plan_sha256="e" * 64, corpus_sha256=self.plan["corpus_sha256"],
            sentences_sha256=self.plan["sentences_sha256"], reviewed_input_sha256=self.plan["reviewed_input_sha256"],
            renderer_sha256=c.BASE_RENDERER_SHA, script_sha256=c.sha(Path(f.__file__).read_bytes()),
            pure_helper_sha256=c.sha(Path(f.base.__file__).read_bytes()), checkpoint_inventory_sha256="f" * 64,
            delta_staging_tag=f.DELTA_TAG, model=f.MODEL, runtime=f.RUNTIME, runtime_wheel_sha256=f.WHEELS,
            settings=f.SETTINGS, cases_per_shard=75, max_parallel=20, cases=cases, **f.NO_ACTION)
        self.followup_path = self.root / "followup.json"
        self.request_sha = c.write_json(self.followup_path, self.followup)
        self.context = f.validated_request(self.followup_path, self.root)
        self.groups = self.context[-1]
        self.commit = "1" * 40
        self.cache = dict(schema="chagok-downloaded-asr-evidence/v1", runs={}, archives={})
        self.collection = dict(schema=m.REQUEST_SCHEMA, repository=f.REPOSITORY,
                               request_sha256=self.request_sha, require_complete=False, runs=[])

    def checkpoint_refs(self, cases):
        refs = []
        for phase in ("reuse", "delta"):
            source_jobs = self.original if phase == "reuse" else self.delta
            count = c.BASE_SHARDS if phase == "reuse" else self.plan["shards"]
            positions = {ident: index % count for index, ident in enumerate(sorted(source_jobs))}
            wanted = {positions[case["id"]] for case in cases if case["phase"] == phase}
            for asset in sorted(self.assets[phase], key=lambda row: row["name"]):
                match = f.storage.ASSET_RE.fullmatch(asset["name"])
                if int(match[2]) in wanted:
                    refs.append(dict(phase=phase, source_corpus_sha256=c.BASE_CORPUS_SHA if phase == "reuse" else self.plan["delta_corpus_sha256"],
                        release_id=c.BASE_RELEASE_ID if phase == "reuse" else 987, asset_id=asset["id"], name=asset["name"],
                        sha256=asset["digest"].removeprefix("sha256:"), bytes=asset["size"]))
        return refs

    def make_artifact(self, shard, run_id=321, overrides=None, orphan=False, no_summary=False):
        cases = self.groups[shard]
        inputs = [dict(case, mp3_bytes=100, tts_model_asset_manifest_sha256="2" * 64) for case in cases]
        language = cases[0]["lang"]
        prepared = dict(schema=f.PREPARED_SCHEMA, version=c.VERSION, complete=True, request_sha256=self.request_sha,
            request_id=self.followup["request_id"], script_sha256=self.followup["script_sha256"],
            pure_helper_sha256=self.followup["pure_helper_sha256"], corpus_sha256=self.plan["corpus_sha256"],
            sentences_sha256=self.plan["sentences_sha256"], workflow_source_commit=self.commit, workflow_run_id=str(run_id),
            shard=shard, shards=len(self.groups), language=language, expected=len(inputs), inputs_sha256=c.sha(c.encoded(inputs)),
            checkpoint_archives=self.checkpoint_refs(cases), model=f.MODEL, runtime=f.RUNTIME,
            runtime_wheel_sha256=f.WHEELS, settings=f.SETTINGS, **f.NO_ACTION)
        prepared_raw = c.encoded(prepared)
        rows = []
        for number, spec in enumerate(inputs):
            identity = f.result_identity(spec, self.jobs[spec["id"]], c.sha(prepared_raw), prepared)
            kind = (overrides or {}).get(number, "transcribed")
            if kind == "error":
                row = dict(identity, status="error", model_executed=False, model_invoked=False,
                           text=None, exact_normalized=None, error=dict(type="ValueError", code="fixture_signal_error"))
            else:
                samples = 480001 if kind == "deferred_over_30_seconds" else 2000
                row = dict(identity, status=kind, decoded_samples=samples, decoded_pcm_sha256=c.sha(("PCM-" + spec["id"]).encode()),
                           decoded_seconds=samples / 16000, ffmpeg_version="ffmpeg fixture 1",
                           model_executed=kind == "transcribed", text=identity["source"] if kind == "transcribed" else None,
                           exact_normalized=True if kind == "transcribed" else None)
                if kind != "transcribed":
                    row["reason"] = "Explicit over-30-second deferral fixture"
            rows.append(row)
        sealed = rows[:-1] if orphan else rows
        counts = dict(collections.Counter(row["status"] for row in sealed))
        summary = dict(schema=f.SUMMARY_SCHEMA, version=c.VERSION, request_sha256=self.request_sha,
            prepared_sha256=c.sha(prepared_raw), corpus_sha256=self.plan["corpus_sha256"], sentences_sha256=self.plan["sentences_sha256"],
            workflow_source_commit=self.commit, workflow_run_id=str(run_id), shard=shard, shards=len(self.groups),
            language=language, expected=len(inputs), recorded=len(sealed), recognized=counts.get("transcribed", 0), statuses=counts,
            processing_complete=len(sealed) == len(inputs), complete=counts.get("transcribed", 0) == len(inputs),
            pending_ids=[row["id"] for row in rows if row not in sealed], model=f.MODEL, runtime=f.RUNTIME,
            settings=f.SETTINGS, ffmpeg_version="ffmpeg fixture 1", results=sealed, **f.NO_ACTION)
        members = {"request.json": self.followup_path.read_bytes(), "prepared.json": prepared_raw, "inputs.json": c.encoded(inputs)}
        if not no_summary:
            members["results/summary.json"] = c.encoded(summary)
        for row in rows:
            members["results/" + row["id"] + ".sensevoice.json"] = c.encoded(row)
        ident = run_id * 100 + shard
        self.cache["runs"].setdefault(str(run_id), dict(run=dict(id=run_id, head_sha=self.commit,
            repository=dict(full_name=f.REPOSITORY), path=m.WORKFLOW, status="completed", conclusion="success"), artifacts=[]))
        if not any(item["run_id"] == run_id for item in self.collection["runs"]):
            self.collection["runs"].append(dict(run_id=run_id, source_commit=self.commit))
        self.save_artifact(ident, run_id, shard, members)
        return ident, rows, members

    def save_artifact(self, ident, run_id, shard, members):
        path = self.root / f"artifact-{ident}.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        raw = path.read_bytes()
        asset = dict(id=ident, name=f"chagok-enko-followup-s{shard}-{run_id}", expired=False,
                     size_in_bytes=len(raw), digest="sha256:" + c.sha(raw), workflow_run=dict(id=run_id, head_sha=self.commit))
        assets = self.cache["runs"][str(run_id)]["artifacts"]
        assets[:] = [value for value in assets if value["id"] != ident]
        assets.append(asset)
        self.cache["archives"][str(ident)] = dict(file=path.name, sha256=c.sha(raw))

    def collect(self):
        cache_path, request_path = self.root / "cache.json", self.root / "collection.json"
        c.write_json(cache_path, self.cache); c.write_json(request_path, self.collection)
        with contextlib.redirect_stdout(io.StringIO()):
            return m.collect(self.root, self.followup_path, request_path, self.root / "collected", cache_path)

    def rewrite_row(self, members, ident, change):
        name = "results/" + ident + ".sensevoice.json"
        row = json.loads(members[name]); change(row); members[name] = c.encoded(row)
        summary = json.loads(members["results/summary.json"])
        summary["results"] = [row if old["id"] == ident else old for old in summary["results"]]
        members["results/summary.json"] = c.encoded(summary)

    def test_complete_en_and_ko_both_source_phases_are_evidence_only(self):
        self.make_artifact(0); self.make_artifact(1)
        result = self.collect()
        self.assertEqual((result["expected"], result["recorded"], result["recognized"]), (4, 4, 4))
        self.assertEqual(result["languages"], {"en": 2, "ko": 2})
        self.assertEqual(result["phases"], {"reuse": 3, "delta": 1})
        self.assertTrue(result["complete"])
        self.assertFalse(result["automatic_approval"])
        self.assertFalse(result["publication_allowed"])
        self.assertFalse(result["audio_payloads_rechecked_by_collector"])
        self.assertTrue(result["review_required"])

    def test_queued_after_smoke_preserves_partial_coverage(self):
        self.make_artifact(0)
        self.cache["runs"]["321"]["run"].update(status="queued", conclusion=None)
        result = self.collect()
        self.assertEqual(result["recognized"], 2)
        self.assertEqual(len(result["missing_ids"]), 2)
        self.assertEqual(result["artifacts"][0]["run_status"], "queued")
        self.assertFalse(result["complete"])
        self.assertFalse(result["processing_complete"])

    def test_orphan_raw_file_and_missing_summary_cannot_fill_coverage(self):
        _, rows, _ = self.make_artifact(0, orphan=True)
        self.make_artifact(1, no_summary=True)
        result = self.collect()
        self.assertEqual(result["recognized"], 1)
        self.assertEqual(len(result["missing_ids"]), 3)
        self.assertIn(rows[-1]["id"], result["artifacts"][0]["unsealed_raw_ids"])
        self.collection["require_complete"] = True
        with self.assertRaisesRegex(ValueError, "complete_evidence_missing"):
            self.collect()
        _, preserved = c.read_json(self.root / "collected/summary.json")
        self.assertEqual(preserved["missing_ids"], result["missing_ids"])

    def test_prepared_mp3_receipt_phase_and_language_are_bound(self):
        ident, _, members = self.make_artifact(0)
        for field, value in (("mp3_sha256", "0" * 64), ("receipt_sha256", "0" * 64), ("phase", "delta"), ("lang", "ko")):
            with self.subTest(field=field):
                changed = copy.deepcopy(members)
                inputs = json.loads(changed["inputs.json"]); inputs[0][field] = value
                changed["inputs.json"] = c.encoded(inputs)
                prepared = json.loads(changed["prepared.json"]); prepared["inputs_sha256"] = c.sha(changed["inputs.json"])
                changed["prepared.json"] = c.encoded(prepared)
                self.save_artifact(ident, 321, 0, changed)
                with self.assertRaisesRegex(ValueError, "prepared_input_changed"):
                    self.collect()

    def test_raw_summary_model_and_false_exact_or_approval_claims_are_rejected(self):
        ident, rows, members = self.make_artifact(0)
        for change in (lambda row: row.update(text="Different speech"), lambda row: row.update(prompt_used=True),
                       lambda row: row.update(approved=True), lambda row: row.update(language="ko"),
                       lambda row: row["runtime"].update(**{"sherpa-onnx": "changed"})):
            changed = copy.deepcopy(members)
            self.rewrite_row(changed, rows[0]["id"], change)
            self.save_artifact(ident, 321, 0, changed)
            with self.assertRaises(ValueError):
                self.collect()
        changed = copy.deepcopy(members)
        name = "results/" + rows[0]["id"] + ".sensevoice.json"
        row = json.loads(changed[name]); row["text"] = "Changed only raw"; changed[name] = c.encoded(row)
        self.save_artifact(ident, 321, 0, changed)
        with self.assertRaisesRegex(ValueError, "summary_raw_result_changed"):
            self.collect()

    def test_run_artifact_digest_and_exact_byte_count_are_authenticated(self):
        self.make_artifact(0)
        original = copy.deepcopy(self.cache)
        changes = [lambda value: value["runs"]["321"]["run"].update(head_sha="0" * 40),
                   lambda value: value["runs"]["321"]["run"].update(path=".github/workflows/unrelated.yml"),
                   lambda value: value["runs"]["321"]["artifacts"][0]["workflow_run"].update(id=999),
                   lambda value: value["runs"]["321"]["artifacts"][0].update(digest="sha256:" + "0" * 64),
                   lambda value: value["runs"]["321"]["artifacts"][0].update(size_in_bytes=999),
                   lambda value: value["archives"]["32100"].update(sha256="0" * 64)]
        for change in changes:
            self.cache = copy.deepcopy(original); change(self.cache)
            with self.assertRaises(ValueError):
                self.collect()

    def test_error_and_deferral_are_not_complete_recognition(self):
        self.make_artifact(0, overrides={0: "error", 1: "deferred_over_30_seconds"}); self.make_artifact(1)
        result = self.collect()
        self.assertEqual(result["statuses"], {"error": 1, "deferred_over_30_seconds": 1, "transcribed": 2})
        self.assertTrue(result["processing_complete"])
        self.assertFalse(result["complete"])

    def test_rerun_fills_failed_input_but_conflicting_valid_transcript_is_rejected(self):
        failed, old, _ = self.make_artifact(0, overrides={0: "error"}); self.make_artifact(1)
        replacement, rows, members = self.make_artifact(0, run_id=322)
        result = self.collect()
        self.assertTrue(result["complete"])
        selected = next(row for row in result["results"] if row["id"] == old[0]["id"])
        self.assertEqual(selected["evidence_artifact_ids"], [replacement])
        self.assertEqual(result["attempt_errors"][0]["artifact_id"], failed)
        self.rewrite_row(members, rows[1]["id"], lambda row: row.update(text="Different recognition", exact_normalized=False))
        self.save_artifact(replacement, 322, 0, members)
        with self.assertRaisesRegex(ValueError, "contradictory_duplicate"):
            self.collect()

    def test_delta_archive_cannot_borrow_original_source_or_wrong_shard(self):
        ident, _, members = self.make_artifact(1)
        for field, value in (("source_corpus_sha256", c.BASE_CORPUS_SHA), ("sha256", "0" * 64)):
            changed = copy.deepcopy(members)
            prepared = json.loads(changed["prepared.json"])
            next(ref for ref in prepared["checkpoint_archives"] if ref["phase"] == "delta")[field] = value
            changed["prepared.json"] = c.encoded(prepared)
            self.save_artifact(ident, 321, 1, changed)
            with self.assertRaisesRegex(ValueError, "checkpoint_source_or_hash"):
                self.collect()


if __name__ == "__main__":
    unittest.main(verbosity=2)
