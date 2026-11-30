"""Focused collector trust-boundary fixtures; no network, models or audio inference."""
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

m = importlib.import_module("asr-ja-followup-collect")
f, c = m.f, m.c


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="ja-collector-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.jobs = {}
        for number in range(51):
            text = f"日本語の確認{number}。"
            ident = c.job_id("ja", text)
            self.jobs[ident] = dict(id=ident, language="Japanese", lang="ja", text=text)
        self.jobs = dict(sorted(self.jobs.items()))
        self.plan = dict(corpus_sha256="a" * 64, sentences_sha256="b" * 64, reviewed_input_sha256="c" * 64)
        assets = []
        for shard in range(51):
            digest = c.sha(f"checkpoint-{shard}".encode())
            name = f.storage.archive_name(c.BASE_CORPUS_SHA, shard, c.BASE_SHARDS, 0, digest)
            assets.append(dict(id=100 + shard, name=name, digest="sha256:" + digest))
        self.pins = dict(assets=assets)
        for item in (patch.object(c, "verify_plan", return_value=("d" * 64, self.plan, self.jobs, {}, {})),
                     patch.object(f, "source_jobs", return_value=self.jobs),
                     patch.object(f, "checkpoint_pins", return_value=("e" * 64, self.pins))):
            item.start(); self.addCleanup(item.stop)
        cases = [dict(id=ident, original=dict(mp3_sha256=c.sha(("MP3-" + ident).encode()),
                                             receipt_sha256=c.sha(("receipt-" + ident).encode())))
                 for ident in self.jobs]
        # A candidate shares its source ID but has an independent selected pair.
        cases[0]["candidates"] = [dict(artifact="pilot", seed=7319,
            mp3_sha256=c.sha(b"candidate MP3"), receipt_sha256=c.sha(b"candidate receipt"))]
        candidate = dict(artifact_id=900, run_id=800, head_sha="2" * 40, name="pinned-repair",
                         sha256="3" * 64, workflow_path=".github/workflows/chagok-repair.yml")
        selection = self.root / "selection.json"
        c.write_json(selection, dict(cases=cases, candidate_artifacts=dict(pilot=candidate)))
        self.followup_path = self.root / "followup.json"
        f.make_request(self.root, selection, self.followup_path, "ja-collection-fixture", 50, 2)
        self.context = f.validated_request(self.followup_path, self.root)
        self.request_sha, self.followup, _, _, self.groups = self.context
        self.commit = "1" * 40
        self.cache = dict(schema="chagok-downloaded-asr-evidence/v1", runs={}, archives={})
        self.collection = dict(schema=m.REQUEST_SCHEMA, repository=f.REPOSITORY,
                               request_sha256=self.request_sha, require_complete=False, runs=[])

    def make_artifact(self, shard, run_id=321, overrides=None, orphan=False, no_summary=False):
        inputs = []
        for spec in f.input_specs(self.groups[shard]):
            recipe = f.renderer.recipe_for("Japanese", self.jobs[spec["id"]])
            if spec["kind"] == "candidate":
                recipe["seed"] = spec["seed"]
            inputs.append(dict(spec, mp3_bytes=100, recipe_sha256=c.recipe_digest(recipe),
                               tts_model_asset_manifest_sha256="f" * 64))
        original_shards, archives = m.checkpoint_refs(self.groups[shard], self.jobs)
        candidate_keys = {spec["artifact"] for spec in inputs if spec["kind"] == "candidate"}
        prepared = dict(schema=f.PREPARED_SCHEMA, complete=True, request_sha256=self.request_sha,
                        request_id=self.followup["request_id"], version=c.VERSION,
                        corpus_sha256=self.plan["corpus_sha256"], sentences_sha256=self.plan["sentences_sha256"],
                        script_sha256=self.followup["script_sha256"], workflow_source_commit=self.commit,
                        workflow_run_id=str(run_id), shard=shard, shards=len(self.groups), cases=len(self.groups[shard]),
                        expected=len(inputs), inputs_sha256=c.sha(c.encoded(inputs)), original_shards=original_shards,
                        original_checkpoint_archives=archives,
                        candidate_artifacts={key: self.followup["candidate_artifacts"][key] for key in candidate_keys},
                        model=f.MODEL, runtime=f.RUNTIME, runtime_wheel_sha256=f.WHEELS, settings=f.SETTINGS, **f.NO_ACTION)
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
                row = dict(identity, status=kind, decoded_samples=samples,
                           decoded_pcm_sha256=c.sha(("PCM-" + spec["key"]).encode()), decoded_seconds=samples / 16000,
                           ffmpeg_version="ffmpeg fixture 1", model_executed=kind == "transcribed",
                           text=identity["source"] if kind == "transcribed" else None,
                           exact_normalized=True if kind == "transcribed" else None)
                if kind != "transcribed":
                    row["reason"] = "Explicit over-30-second deferral fixture"
            rows.append(row)
        sealed = rows[:-1] if orphan else rows
        counts = dict(collections.Counter(row["status"] for row in sealed))
        summary = dict(schema=f.SUMMARY_SCHEMA, version=c.VERSION, request_sha256=self.request_sha,
                       prepared_sha256=c.sha(prepared_raw), workflow_source_commit=self.commit, workflow_run_id=str(run_id),
                       corpus_sha256=self.plan["corpus_sha256"], sentences_sha256=self.plan["sentences_sha256"],
                       shard=shard, shards=len(self.groups), expected=len(inputs), recorded=len(sealed),
                       recognized=counts.get("transcribed", 0), statuses=counts,
                       processing_complete=len(sealed) == len(inputs), complete=counts.get("transcribed", 0) == len(inputs),
                       pending_keys=[row["key"] for row in rows if row not in sealed],
                       model=f.MODEL, runtime=f.RUNTIME, settings=f.SETTINGS, ffmpeg_version="ffmpeg fixture 1",
                       results=sealed, **f.NO_ACTION)
        members = {"request.json": self.followup_path.read_bytes(), "prepared.json": prepared_raw,
                   "inputs.json": c.encoded(inputs)}
        if not no_summary:
            members["results/summary.json"] = c.encoded(summary)
        for row in rows:
            members["results/" + row["key"] + ".reazon.json"] = c.encoded(row)
        artifact_id = run_id * 100 + shard
        self.cache["runs"].setdefault(str(run_id), dict(run=dict(id=run_id, head_sha=self.commit,
            repository=dict(full_name=f.REPOSITORY), path=m.WORKFLOW, status="completed", conclusion="success"), artifacts=[]))
        if not any(item["run_id"] == run_id for item in self.collection["runs"]):
            self.collection["runs"].append(dict(run_id=run_id, source_commit=self.commit))
        self.save_artifact(artifact_id, run_id, shard, members)
        return artifact_id, rows, members

    def save_artifact(self, ident, run_id, shard, members):
        path = self.root / f"artifact-{ident}.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        raw = path.read_bytes()
        asset = dict(id=ident, name=f"chagok-ja-followup-s{shard}-{run_id}", expired=False,
                     size_in_bytes=len(raw), digest="sha256:" + c.sha(raw), workflow_run=dict(id=run_id, head_sha=self.commit))
        assets = self.cache["runs"][str(run_id)]["artifacts"]
        assets[:] = [value for value in assets if value["id"] != ident]
        assets.append(asset)
        self.cache["archives"][str(ident)] = dict(file=path.name, sha256=c.sha(raw))

    def collect(self):
        cache_path, collection_path = self.root / "cache.json", self.root / "collection.json"
        c.write_json(cache_path, self.cache); c.write_json(collection_path, self.collection)
        with contextlib.redirect_stdout(io.StringIO()):
            return m.collect(self.root, self.followup_path, collection_path, self.root / "collected", cache_path)

    def rewrite_row(self, members, key, change):
        name = "results/" + key + ".reazon.json"
        row = json.loads(members[name]); change(row); members[name] = c.encoded(row)
        summary = json.loads(members["results/summary.json"])
        summary["results"] = [row if old["key"] == key else old for old in summary["results"]]
        members["results/summary.json"] = c.encoded(summary)

    def test_full_original_and_candidate_coverage_remains_additional_evidence(self):
        self.make_artifact(0); self.make_artifact(1)
        result = self.collect()
        self.assertEqual((result["expected_cases"], result["expected"], result["recognized"]), (51, 52, 52))
        self.assertEqual(result["received_shards"], 2)
        self.assertTrue(result["complete"])
        self.assertFalse(result["automatic_approval"])
        self.assertFalse(result["publication_allowed"])
        self.assertFalse(result["audio_payloads_rechecked_by_collector"])
        self.assertTrue(result["review_required"])
        self.assertEqual(len({row["key"] for row in result["results"]}), 52)
        self.assertEqual(sum(row["input_kind"] == "candidate" for row in result["results"]), 1)

    def test_queued_remaining_matrix_preserves_only_completed_smoke_evidence(self):
        self.make_artifact(0)
        self.cache["runs"]["321"]["run"].update(status="queued", conclusion=None)
        result = self.collect()
        self.assertEqual(result["recognized"], 51)
        self.assertEqual(len(result["missing_keys"]), 1)
        self.assertEqual(result["artifacts"][0]["run_status"], "queued")
        self.assertFalse(result["complete"])
        self.assertFalse(result["publication_allowed"])

    def test_missing_shard_and_unsealed_raw_files_are_never_fabricated(self):
        _, rows, _ = self.make_artifact(0, orphan=True)
        result = self.collect()
        self.assertEqual(len(result["missing_keys"]), 2)
        self.assertIn(rows[-1]["key"], result["missing_keys"])
        self.assertEqual(result["artifacts"][0]["unsealed_raw_keys"], [rows[-1]["key"]])
        self.assertFalse(result["complete"])
        self.collection["require_complete"] = True
        with self.assertRaisesRegex(ValueError, "complete_evidence_missing"):
            self.collect()
        _, preserved = c.read_json(self.root / "collected/summary.json")
        self.assertEqual(preserved["missing_keys"], result["missing_keys"])

    def test_prepared_only_artifact_has_no_accepted_transcripts(self):
        self.make_artifact(0, no_summary=True)
        result = self.collect()
        self.assertEqual(result["recognized"], 0)
        self.assertEqual(len(result["missing_keys"]), 52)
        self.assertTrue(result["artifacts"][0]["missing_summary"])

    def test_actual_selected_mp3_and_receipt_pins_cannot_change(self):
        ident, _, members = self.make_artifact(0)
        baseline = copy.deepcopy(members)
        for field in ("mp3_sha256", "receipt_sha256"):
            with self.subTest(field=field):
                changed = copy.deepcopy(baseline)
                inputs = json.loads(changed["inputs.json"]); inputs[0][field] = "0" * 64
                changed["inputs.json"] = c.encoded(inputs)
                prepared = json.loads(changed["prepared.json"])
                prepared["inputs_sha256"] = c.sha(changed["inputs.json"])
                changed["prepared.json"] = c.encoded(prepared)
                self.save_artifact(ident, 321, 0, changed)
                with self.assertRaisesRegex(ValueError, "prepared_input_changed"):
                    self.collect()

    def test_raw_transcript_cannot_disagree_with_durable_summary(self):
        ident, rows, members = self.make_artifact(0)
        path = "results/" + rows[0]["key"] + ".reazon.json"
        row = json.loads(members[path]); row["text"] = "違う文章"; members[path] = c.encoded(row)
        self.save_artifact(ident, 321, 0, members)
        with self.assertRaisesRegex(ValueError, "summary_raw_result_changed"):
            self.collect()

    def test_existing_valid_result_rejects_false_exact_and_source_hint(self):
        ident, rows, members = self.make_artifact(0)
        for change in (lambda row: row.update(text="違う文章"), lambda row: row.update(prompt_used=True)):
            changed = copy.deepcopy(members)
            self.rewrite_row(changed, rows[0]["key"], change)
            self.save_artifact(ident, 321, 0, changed)
            with self.assertRaises(ValueError):
                self.collect()

    def test_no_result_can_add_a_fabricated_approval(self):
        ident, rows, members = self.make_artifact(0)
        self.rewrite_row(members, rows[0]["key"], lambda row: row.update(approved=True))
        self.save_artifact(ident, 321, 0, members)
        with self.assertRaisesRegex(ValueError, "result_fields"):
            self.collect()

    def test_pinned_model_or_runtime_change_is_rejected(self):
        ident, _, members = self.make_artifact(0)
        prepared = json.loads(members["prepared.json"])
        prepared["runtime"]["sherpa-onnx"] = "changed"
        members["prepared.json"] = c.encoded(prepared)
        self.save_artifact(ident, 321, 0, members)
        with self.assertRaisesRegex(ValueError, "prepared_identity_mismatch"):
            self.collect()

    def test_run_artifact_digest_and_actual_byte_count_are_bound(self):
        self.make_artifact(0)
        original = copy.deepcopy(self.cache)
        changes = [
            lambda value: value["runs"]["321"]["run"].update(head_sha="0" * 40),
            lambda value: value["runs"]["321"]["run"].update(path=".github/workflows/unrelated.yml"),
            lambda value: value["runs"]["321"]["artifacts"][0]["workflow_run"].update(id=999),
            lambda value: value["runs"]["321"]["artifacts"][0].update(digest="sha256:" + "0" * 64),
            lambda value: value["runs"]["321"]["artifacts"][0].update(size_in_bytes=999),
            lambda value: value["archives"]["32100"].update(sha256="0" * 64),
        ]
        for change in changes:
            self.cache = copy.deepcopy(original); change(self.cache)
            with self.assertRaises(ValueError):
                self.collect()

    def test_error_and_duration_deferral_are_counted_without_full_completion(self):
        self.make_artifact(0, overrides={0: "error", 1: "deferred_over_30_seconds"})
        self.make_artifact(1)
        result = self.collect()
        self.assertEqual(result["statuses"], {"error": 1, "deferred_over_30_seconds": 1, "transcribed": 50})
        self.assertTrue(result["processing_complete"])
        self.assertFalse(result["complete"])
        self.assertEqual(len(result["error_keys"]), 1)
        self.assertEqual(len(result["deferred_keys"]), 1)

    def test_consistent_rerun_proves_same_unique_inputs_and_conflict_is_rejected(self):
        self.make_artifact(0); self.make_artifact(1)
        ident, rows, members = self.make_artifact(0, run_id=322)
        result = self.collect()
        self.assertEqual(result["recognized"], 52)
        self.assertTrue(any(len(row["evidence_artifact_ids"]) == 2 for row in result["results"]))
        self.rewrite_row(members, rows[0]["key"], lambda row: row.update(text="別の認識", exact_normalized=False))
        self.save_artifact(ident, 322, 0, members)
        with self.assertRaisesRegex(ValueError, "contradictory_duplicate"):
            self.collect()

    def test_later_valid_rerun_does_not_cite_failed_attempt_as_transcript_proof(self):
        failed_id, old_rows, _ = self.make_artifact(0, overrides={0: "error"})
        self.make_artifact(1)
        replacement_id, _, _ = self.make_artifact(0, run_id=322)
        result = self.collect()
        self.assertTrue(result["complete"])
        selected = next(row for row in result["results"] if row["key"] == old_rows[0]["key"])
        self.assertEqual(selected["evidence_artifact_ids"], [replacement_id])
        self.assertEqual(result["attempt_errors"][0]["artifact_id"], failed_id)


if __name__ == "__main__":
    unittest.main(verbosity=2)
