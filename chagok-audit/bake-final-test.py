"""Focused final handoff tests: synthetic ZIP fixtures, no network/model/ASR.

The existing 365-day index fixture supplies synthetic bytes. Only FFprobe is
stubbed for that fixture; source coverage, timelines, stored ZIP ranges, hashes,
QA binding and publication ordering all use the real production validators.
"""
from __future__ import annotations
import copy
import importlib
import io
import json
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch
import zipfile

f = importlib.import_module("bake-final-release")
c = f.c
fixture = importlib.import_module("reviewed-index-test")
FINAL_COMMIT = "3" * 40
PUBLICATION_COMMIT = "4" * 40
BASE_RETRY_COMMIT = "5" * 40


def artifact(run_id, commit, name):
    return dict(artifact_id=run_id + 1000, run_id=run_id, head_sha=commit, name=name, sha256="a" * 64,
                workflow_path=".github/workflows/chagok-final.yml")


class FinalHandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="chagok-final-fixture-")
        cls.root = Path(cls.temporary.name)
        cls.data, cls.base = fixture.fixture(cls.root)
        cls.plan_sha, cls.plan, cls.jobs, _, cls.table = c.verify_plan(cls.data)
        cls.work = cls.root / "prepare-work"
        base_artifact = cls.work / "base-artifact"
        shutil.copytree(cls.base, base_artifact / "release")
        cls.inventory = dict(schema="chagok-bora-v2-restored/v1", complete=True,
            corpus_sha256=cls.plan["corpus_sha256"], delta_corpus_sha256=cls.plan["delta_corpus_sha256"],
            base_corpus_sha256=c.BASE_CORPUS_SHA, base_release_id=c.BASE_RELEASE_ID, staging_tag=f.STAGING,
            unique_clips=len(cls.jobs), reused_clips=0, new_clips=len(cls.jobs),
            byte_and_recipe_verification=True, spoken_content_verified=False,
            clips=[dict(id=ident, origin="v2_new", mp3_bytes=500, mp3_sha256=c.sha(ident.encode()),
                        receipt_sha256=c.sha((ident + "receipt").encode())) for ident in sorted(cls.jobs)])
        inv_sha = c.write_json(base_artifact / "bake-restored.json", cls.inventory)
        cls.qa = dict(schema="chagok-bora-spoken-qa/v1", complete=True, publication_allowed=True,
            corpus_sha256=cls.plan["corpus_sha256"], sentences_sha256=cls.plan["sentences_sha256"],
            clip_inventory_sha256=inv_sha,
            results=[dict(id=row["id"], mp3_sha256=row["mp3_sha256"], status="asr_exact")
                     for row in cls.inventory["clips"]])
        qa_sha = c.write_json(cls.work / "spoken-qa.json", cls.qa)
        cls.prepare_value = dict(schema=f.REQUEST_SCHEMA, mode="prepare", version=c.VERSION,
            repository=f.REPOSITORY, plan_sha256=cls.plan_sha, reviewed_input_sha256=cls.plan["reviewed_input_sha256"],
            renderer_sha256=c.BASE_RENDERER_SHA, asset_anchor=fixture.ANCHOR, publication_approved=False,
            staging_tag=f.STAGING, overlay=None,
            base=dict(artifact=artifact(100, BASE_RETRY_COMMIT, "base-prepared"),
                      summary_source_commit=fixture.SOURCE_COMMIT,
                      summary_sha256=f.file_hash(cls.base / f.pack.SUMMARY), inventory_sha256=inv_sha),
            qa=dict(kind="repository", path="chagok-audit/test-qa.json", sha256=qa_sha))
        cls.prepare_path = cls.root / "prepare.json"
        request_sha = c.write_json(cls.prepare_path, cls.prepare_value)
        c.write_json(cls.work / "fetch-receipt.json", dict(schema="chagok-bora-final-inputs/v1",
            request_sha256=request_sha, mode="prepare", authenticated_artifact_pins=True))
        cls.prepared = cls.root / "final-prepared"
        original_validate = f.pack.validate_profile
        def validate(*args, **kwargs):
            return original_validate(*args, **kwargs, probe=lambda path: None)
        with patch.object(f.pack, "validate_profile", side_effect=validate):
            cls.result = f.prepare(cls.prepare_path, cls.data, cls.work, cls.prepared, FINAL_COMMIT, 101)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="chagok-final-test-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def publication(self):
        work = self.directory / "publish-work"
        shutil.copytree(self.prepared, work / "final-artifact")
        _, record = c.read_json(self.prepared / f.MANIFEST)
        value = dict(schema=f.REQUEST_SCHEMA, mode="publish", version=c.VERSION,
            repository=f.REPOSITORY, plan_sha256=self.plan_sha,
            reviewed_input_sha256=self.plan["reviewed_input_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
            asset_anchor=fixture.ANCHOR, publication_approved=True,
            approval=dict(decision="publish", reviewer="assistant", reason="Fixture final bytes explicitly reviewed."),
            final=dict(artifact=artifact(101, FINAL_COMMIT, "final-reviewed"),
                       manifest_sha256=f.file_hash(self.prepared / f.MANIFEST),
                       final_assembly_commit=FINAL_COMMIT,
                       **{k: record[k] for k in ("summary_sha256", "index_sha256", "qa_sha256",
                                                "inventory_sha256", "repair_overlay_sha256", "assets")}))
        path = self.directory / "publish.json"
        digest = c.write_json(path, value)
        c.write_json(work / "fetch-receipt.json", dict(schema="chagok-bora-final-inputs/v1",
            request_sha256=digest, mode="publish", authenticated_artifact_pins=True))
        return path, work, value

    def test_no_overlay_reuses_all_1460_payloads_and_records_actual_final_commit(self):
        self.assertEqual(self.result["day_tracks_rebuilt"], 0)
        self.assertEqual(self.result["day_tracks_copied_verbatim"], 1460)
        self.assertIs(self.result["publication_executed"], False)
        self.assertEqual(self.result["final_assembly_commit"], FINAL_COMMIT)
        self.assertEqual(self.result["base_preparation_commit"], BASE_RETRY_COMMIT)
        self.assertEqual(self.result["base_summary_source_commit"], fixture.SOURCE_COMMIT)
        self.assertEqual(len(list((self.prepared / "release").iterdir())), 9)
        for profile in c.PROFILES:
            name = f"chagok-bora-{profile}-365days-48k.zip"
            with zipfile.ZipFile(self.base / name) as before, zipfile.ZipFile(self.prepared / "release" / name) as after:
                for day in range(1, 366):
                    filename = f"chagok-bora-{profile}-day-{day:03d}.mp3"
                    self.assertEqual(before.read(filename), after.read(filename))
        self.assertEqual({p.name for p in self.prepared.iterdir()}, {"release", "evidence", f.MANIFEST, f.INDEX})

    def test_only_canonical_slot_references_select_affected_profiles(self):
        row = self.table[(1, 2)]
        reduced = {(1, 2): row}
        self.assertEqual(f.affected_days(reduced, [row["synthesis_key"]["en"]]), {(1, "en")})
        self.assertEqual(f.affected_days(reduced, [row["synthesis_key"]["ko_en"]]), {(1, "en"), (1, "ko_en")})
        self.assertEqual(f.affected_days(reduced, [row["synthesis_key"]["ko_ja"]]), {(1, "ja"), (1, "ko_ja")})
        shared = self.table[(1, 1)]
        self.assertEqual(f.affected_days({(1, 1): shared}, [shared["synthesis_key"]["ko_en"]]),
                         {(1, profile) for profile in c.PROFILES})
        with self.assertRaisesRegex(ValueError, "no_canonical"):
            f.affected_days(reduced, ["f" * 64])

    def test_stale_or_missing_selected_mp3_recognition_cannot_pass_complete_qa(self):
        old = self.inventory["clips"][0]
        entry = dict(original_mp3_sha256=old["mp3_sha256"], original_receipt_sha256=old["receipt_sha256"],
                     seed=7319, mp3_bytes=600, mp3_sha256="e" * 64, receipt_sha256="f" * 64)
        selected = f.selected_inventory(self.inventory, self.plan, self.jobs, {old["id"]: entry}, "d" * 64)
        path = self.directory / "inventory.json"
        digest = c.write_json(path, selected)
        qa = dict(self.qa, clip_inventory_sha256=digest)
        qa_path = self.directory / "qa.json"
        c.write_json(qa_path, qa)
        with self.assertRaisesRegex(ValueError, "spoken_qa_audio_mismatch"):
            f.checked_qa(qa_path, path, self.plan, self.jobs)
        qa["results"] = self.qa["results"][1:]
        c.write_json(qa_path, qa)
        with self.assertRaisesRegex(ValueError, "coverage_incomplete"):
            f.checked_qa(qa_path, path, self.plan, self.jobs)

    def test_prepare_request_and_unapproved_publish_never_construct_a_network_client(self):
        with patch.object(f, "GitHub") as api:
            with self.assertRaisesRegex(ValueError, "scope_invalid"):
                f.publish(self.prepare_path, self.data, self.work, PUBLICATION_COMMIT)
            api.assert_not_called()
        path, work, value = self.publication()
        value["publication_approved"] = False
        c.write_json(path, value)
        with patch.object(f, "GitHub") as api:
            with self.assertRaisesRegex(ValueError, "explicit_final_publication"):
                f.publish(path, self.data, work, PUBLICATION_COMMIT)
            api.assert_not_called()

    def test_changed_final_bundle_is_rejected_before_any_external_mutation(self):
        path, work, _ = self.publication()
        bundle = work / "final-artifact" / "release" / "chagok-bora-en-365days-48k.zip"
        with bundle.open("r+b") as stream:
            stream.seek(100)
            stream.write(b"tampered")
        with patch.object(f, "GitHub") as api:
            with self.assertRaisesRegex(ValueError, "prepared_asset_hash_or_bytes"):
                f.publish(path, self.data, work, PUBLICATION_COMMIT)
            api.assert_not_called()

    def test_publication_preserves_reviewed_bytes_and_assembly_commit_until_all_nine_verified(self):
        path, work, _ = self.publication()
        calls = []
        class API:
            repo = f.REPOSITORY
            def __init__(self):
                self.rows = []
            def request(self, method, url, value=None):
                calls.append((method, url, value))
                if method == "GET":
                    return dict(sha=url.rsplit("/", 1)[-1])
                self.assert_complete(value)
                return dict(draft=False, prerelease=False, html_url="https://github.com/example/release")
            def assert_complete(self, value):
                if len(self.rows) != 9 or value["draft"] is not False:
                    raise AssertionError("Publication happened before all nine immutable assets.")
            def create(self, tag, anchor):
                calls.append(("create", tag, anchor))
                return dict(id=1, tag_name=tag, target_commitish=anchor, draft=True)
            def assets(self, release):
                return list(self.rows)
            def upload(self, release, name, raw):
                expected = (self_dir / name).read_bytes()
                if raw != expected:
                    raise AssertionError("Prepared bytes changed before publication.")
                row = dict(id=len(self.rows) + 1, name=name, size=len(raw), digest="sha256:" + c.sha(raw), state="uploaded")
                self.rows.append(row)
                return row
        self_dir = self.prepared / "release"
        api = API()
        with patch.object(f, "GitHub", return_value=api):
            result = f.publish(path, self.data, work, PUBLICATION_COMMIT)
        self.assertEqual(result["final_assembly_commit"], FINAL_COMMIT)
        self.assertEqual(result["publication_commit"], PUBLICATION_COMMIT)
        self.assertEqual(calls[-1][0], "PATCH")
        self.assertIn(FINAL_COMMIT, calls[-1][2]["body"])
        self.assertIn(PUBLICATION_COMMIT, calls[-1][2]["body"])
        self.assertEqual(f.file_hash(self.prepared / "release" / f.pack.SUMMARY),
                         f.file_hash(work / "final-artifact" / "release" / f.pack.SUMMARY))

    def test_artifact_extraction_rejects_paths_and_symlinks(self):
        for name, symlink in (("../worker.mjs", False), ("worker.mjs", True)):
            raw = io.BytesIO()
            with zipfile.ZipFile(raw, "w") as archive:
                info = zipfile.ZipInfo(name)
                if symlink:
                    info.create_system = 3
                    info.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(info, "untrusted")
            with self.assertRaisesRegex(ValueError, "relative_path|special_member"):
                f.io.safe_extract(raw.getvalue(), self.directory / ("bad-link" if symlink else "bad-path"))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_projected_repair_inventory_equals_the_actual_verified_merge(self):
        harness = importlib.import_module("repair-test").RepairBoundaryTests(
            "test_approved_overlay_preserves_baseline_and_exact_gapless_decoding")
        harness.setUp()
        self.addCleanup(harness.tearDown)
        harness.plan["delta_corpus_sha256"] = "a" * 64
        approved, digest = harness.approve()
        r = importlib.import_module("repair-common")
        _, entries, _ = r.load_overlay(approved, digest, harness.root)
        base = dict(schema="chagok-bora-v2-restored/v1", complete=True,
                    corpus_sha256=harness.plan["corpus_sha256"], delta_corpus_sha256="a" * 64,
                    base_corpus_sha256=c.BASE_CORPUS_SHA, base_release_id=c.BASE_RELEASE_ID,
                    staging_tag=f.STAGING, unique_clips=1, reused_clips=1, new_clips=0,
                    byte_and_recipe_verification=True, spoken_content_verified=False,
                    clips=[dict(id=harness.job["id"], origin="v1_reused", mp3_bytes=len(harness.base_audio),
                                mp3_sha256=c.sha(harness.base_audio), receipt_sha256=c.sha(harness.base_receipt))])
        c.write_json(harness.baseline / "bake-restored.json", base)
        selected = f.selected_inventory(base, harness.plan, harness.jobs, entries, digest)
        merged = harness.root / "actual-merge"
        importlib.import_module("repair-overlay").apply(harness.root, approved, digest, harness.baseline, merged)
        self.assertEqual(c.encoded(selected), (merged / "bake-restored.json").read_bytes())

    def test_artifact_fetch_binds_run_commit_metadata_and_actual_archive_digest(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("evidence/file.json", "{}")
        raw = buffer.getvalue()
        spec = artifact(101, FINAL_COMMIT, "final-reviewed")
        spec["sha256"] = c.sha(raw)
        class ReadOnlyAPI:
            repo = f.REPOSITORY
            commit = FINAL_COMMIT
            def request(self, method, url, binary=False):
                if method != "GET":
                    raise AssertionError("Fetching evidence must be read-only.")
                if "/actions/runs/" in url:
                    return dict(id=101, head_sha=self.commit, repository=dict(full_name=self.repo),
                                path=spec["workflow_path"], status="completed", conclusion="success")
                if binary:
                    return raw
                return dict(id=spec["artifact_id"], name=spec["name"], expired=False,
                            workflow_run=dict(id=101, head_sha=FINAL_COMMIT), size_in_bytes=len(raw),
                            digest="sha256:" + c.sha(raw))
        api = ReadOnlyAPI()
        extracted = f.io.fetch_artifact(api, spec, self.directory / "fetched")
        self.assertEqual((extracted / "evidence/file.json").read_bytes(), b"{}")
        api.commit = PUBLICATION_COMMIT
        with self.assertRaisesRegex(ValueError, "run_identity"):
            f.io.fetch_artifact(api, spec, self.directory / "wrong-run")

    def test_small_review_export_has_no_audio_and_preserves_exact_qa_and_full_artifact_pin(self):
        output = self.directory / "small-review"
        report = f.export_review(self.prepared, output, 1234, "sha256:" + "a" * 64,
                                 ".github/workflows/chagok-final-release.yml")
        self.assertEqual(report["full_artifact"]["artifact_id"], 1234)
        self.assertEqual(report["full_artifact"]["head_sha"], FINAL_COMMIT)
        self.assertEqual(report["full_artifact"]["sha256"], "a" * 64)
        self.assertEqual({p.name for p in output.iterdir()},
            {f.MANIFEST, f.INDEX, f.pack.SUMMARY, "prepare-request.json", "clip-inventory.json.gz",
             "spoken-qa.json.gz", "final-review-transfer.json"})
        self.assertEqual(c.read_json(output / "spoken-qa.json.gz")[0],
                         (self.prepared / "evidence" / "spoken-qa.json").read_bytes())
        self.assertEqual(c.read_json(output / "clip-inventory.json.gz")[0],
                         (self.prepared / "evidence" / "clip-inventory.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
