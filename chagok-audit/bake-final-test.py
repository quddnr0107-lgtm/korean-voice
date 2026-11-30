"""Focused final handoff tests: synthetic ZIP fixtures, no network/model/ASR.

The existing 365-day index fixture supplies synthetic bytes. Only FFprobe is
stubbed for that fixture; source coverage, timelines, stored ZIP ranges, hashes,
QA binding and publication ordering all use the real production validators.
The parallel rebuild comparison uses real FFmpeg clips, receipts and day files.
"""
from __future__ import annotations
import copy
from email.message import Message
import importlib
import io
import json
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse
import urllib.request
import urllib.response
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

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_parallel_rebuild_matches_serial_codec_bytes_cues_and_unchanged_days(self):
        r = importlib.import_module("repair-common")
        rows, jobs = c.canonical_rows([
            dict(day=day, level=level,
                 en="Map." if day == 1 and level % 2 else "Book.", ja="地図。",
                 ko_en="지도." if day == 1 or level % 2 else "책.", ko_ja="책.")
            for day in (1, 2) for level in range(1, c.LEVELS + 1)], days=2)
        table = {(row["day"], row["level"]): row for row in rows}
        baseline = self.directory / "real-clips"
        baseline.mkdir()

        def tone(directory, job, frequency, seed=None):
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i",
                            f"sine=frequency={frequency}:sample_rate=24000:duration=0.18",
                            "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame", "-b:a", "48k",
                            str(directory / (job["id"] + ".mp3"))], check=True, capture_output=True)
            stats = dict(blocked=False, sample_rate=24000, samples=4320, seconds=0.18)
            with r.exact_seeds([] if seed is None else [(job, seed)]):
                r.renderer.checkpoint_receipt(job, directory, stats, dict(natural_eos=True), 0.0, 1, "a" * 64)

        for number, job in enumerate(jobs.values()):
            tone(baseline, job, 440 + number * 110)
        selected = self.directory / "selected-clips"
        shutil.copytree(baseline, selected)
        entries = {}
        for language, text, seed, frequency in (("en", "Map.", 7319, 1210), ("ko", "지도.", 9601, 1430)):
            ident = c.job_id(language, text)
            tone(selected, jobs[ident], frequency, seed)
            _, _, entries[ident] = r.candidate_pair(selected, jobs[ident], seed)
        selected_before = {path.name: path.read_bytes() for path in selected.iterdir()}
        base_days = self.directory / "real-days"
        base_days.mkdir()
        manifests = {profile: dict(profile=profile, tracks=[]) for profile in c.PROFILES}
        for day in (1, 2):
            cache = {}
            day_rows = [table[(day, level)] for level in range(1, c.LEVELS + 1)]
            for profile in c.PROFILES:
                manifests[profile]["tracks"].append(f.assembly.assemble_day(
                    day_rows, jobs, baseline, base_days, profile, cache))
        # An empty affected set must not create child processes or read clips.
        with patch.object(f, "ProcessPoolExecutor", side_effect=AssertionError("empty rebuild spawned workers")):
            f.rebuild_days(manifests, table, jobs, None, base_days, set(), {}, None)
        affected = f.affected_days(table, entries)
        self.assertEqual(affected, {(day, profile) for day in (1, 2) for profile in ("en", "ko_en")})
        serial, parallel = self.directory / "serial", self.directory / "parallel"
        shutil.copytree(base_days, serial)
        shutil.copytree(base_days, parallel)
        serial_manifests, parallel_manifests = copy.deepcopy(manifests), copy.deepcopy(manifests)
        f.rebuild_days(serial_manifests, table, jobs, selected, serial, affected, entries, "f" * 64, workers=1)
        f.rebuild_days(parallel_manifests, table, jobs, selected, parallel, affected, entries, "f" * 64, workers=2)
        self.assertEqual(c.encoded(serial_manifests), c.encoded(parallel_manifests))
        self.assertEqual({path.name for path in serial.iterdir()}, {path.name for path in parallel.iterdir()})
        for path in serial.iterdir():
            self.assertEqual(path.read_bytes(), (parallel / path.name).read_bytes(), path.name)
        for profile, manifest in parallel_manifests.items():
            self.assertEqual([track["day"] for track in manifest["tracks"]], [1, 2])
            for track in manifest["tracks"]:
                actual = (parallel / track["file"]).read_bytes()
                original = (base_days / track["file"]).read_bytes()
                self.assertEqual(c.sha(actual), track["sha256"])
                self.assertEqual(actual != original, (track["day"], profile) in affected)
                self.assertTrue(all(cue["end_sample"] - cue["start_sample"] == 4320 for cue in track["segments"]))
        self.assertEqual(selected_before, {path.name: path.read_bytes() for path in selected.iterdir()})
        self.assertEqual(r.renderer.SEED_OVERRIDES, r.BASE_OVERRIDES)
        # A failed receipt/audio pin in one worker must fail the whole rebuild,
        # without writing a completion manifest from the other successful day.
        bad_days = self.directory / "failed-days"
        shutil.copytree(base_days, bad_days)
        ident = c.job_id("en", "Map.")
        with (selected / (ident + ".mp3")).open("ab") as stream:
            stream.write(b"tampered")
        failed_manifests = copy.deepcopy(manifests)
        with self.assertRaisesRegex(ValueError, "repair_approved_payload_mismatch"):
            f.rebuild_days(failed_manifests, table, jobs, selected, bad_days, affected, entries, "f" * 64, workers=2)
        self.assertEqual(failed_manifests, manifests)
        for profile in c.PROFILES:
            name = f"chagok-bora-{profile}-cues.json"
            self.assertEqual((bad_days / name).read_bytes(), (base_days / name).read_bytes())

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


class ArtifactHTTPContractTests(unittest.TestCase):
    """Use real GitHub.request/opener/redirect/fetch; replace only the wire."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="artifact-http-test-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("evidence/file.json", "{}")
        self.raw = stream.getvalue()
        self.spec = dict(artifact(101, FINAL_COMMIT, "reviewed-artifact"),
                         sha256=c.sha(self.raw), bytes=len(self.raw))

    def client(self, insecure=False):
        test = self
        with patch.dict("os.environ", {"GH_TOKEN": "fixture-token"}, clear=True):
            api = f.io.GitHub(f.REPOSITORY)
        class Wire(urllib.request.BaseHandler):
            handler_order = 100
            def __init__(self):
                self.calls = []

            def https_request(self, request):
                if urllib.parse.urlsplit(request.full_url).netloc == "api.github.com":
                    request.add_header("Cookie", "ordinary-fixture-cookie")
                    request.add_unredirected_header("Cookie", "unredirected-fixture-cookie")
                return request

            def http_open(self, request):
                raise AssertionError("An insecure redirect reached the transport.")

            def https_open(self, request):
                url = urllib.parse.urlsplit(request.full_url)
                headers = {key.lower(): value for key, value in request.header_items()}
                self.calls.append((url.netloc, url.path, headers))
                code, payload, extra = 200, b"", {}
                if url.netloc == "api.github.com":
                    test.assertEqual(headers.get("authorization"), "Bearer fixture-token")
                    test.assertEqual(headers.get("x-github-api-version"), "2022-11-28")
                    if url.path.endswith("/actions/runs/101"):
                        payload = c.encoded(dict(id=101, head_sha=FINAL_COMMIT, repository=dict(full_name=api.repo),
                            path=test.spec["workflow_path"], status="completed", conclusion="success"))
                    elif url.path.endswith("/actions/artifacts/1101"):
                        payload = c.encoded(dict(id=1101, name=test.spec["name"], expired=False,
                            workflow_run=dict(id=101, head_sha=FINAL_COMMIT), size_in_bytes=len(test.raw),
                            digest="sha256:" + c.sha(test.raw)))
                    elif url.path.endswith("/actions/artifacts/1101/zip"):
                        if headers.get("accept") != "application/vnd.github+json":
                            code = 415  # Reproduce the actual Actions endpoint failure.
                        else:
                            code = 302
                            extra["Location"] = ("http://objects.example.test/artifact.zip" if insecure
                                                  else "https://api.github.com/redirected-artifact")
                    elif url.path == "/redirected-artifact":
                        code, extra["Location"] = 302, "https://objects.example.test/artifact.zip"
                    elif url.path.endswith("/releases/assets/999"):
                        test.assertEqual(headers.get("accept"), "application/octet-stream")
                        payload = b"unchanged-release-asset"
                    else:
                        raise AssertionError("Unexpected API transport path: " + url.path)
                elif url.netloc == "objects.example.test":
                    test.assertNotIn("authorization", headers)
                    test.assertNotIn("cookie", headers)
                    test.assertFalse(any(key.lower() in ("authorization", "cookie")
                                         for key in request.headers | request.unredirected_hdrs))
                    payload = test.raw
                else:
                    raise AssertionError("Unexpected transport host: " + url.netloc)
                response_headers = Message()
                for key, value in extra.items():
                    response_headers[key] = value
                response = urllib.response.addinfourl(io.BytesIO(payload), response_headers, request.full_url, code)
                response.msg = "Found" if code == 302 else "Unsupported Media Type" if code == 415 else "OK"
                return response
        wire = Wire()
        api.opener.add_handler(wire)
        return api, wire

    def test_actions_json_accept_preserves_auth_redirect_stripping_and_release_asset_accept(self):
        prepared = importlib.import_module("bake-prepared-review")
        union = importlib.import_module("repair-union")
        for kind in ("direct", "prepared", "union"):
            with self.subTest(consumer=kind):
                api, wire = self.client()
                # The unchanged upstream binary method reproduces the real 415.
                with self.assertRaises(urllib.error.HTTPError) as failure:
                    api.request("GET", f"/repos/{api.repo}/actions/artifacts/1101/zip", binary=True)
                self.assertEqual(failure.exception.code, 415)
                wire.calls.clear()
                client = (prepared.ReadOnlyPinnedAPI(api, self.spec) if kind == "prepared" else
                          union.ReadOnlyAPI(api, {1101: self.spec}) if kind == "union" else api)
                output = f.io.fetch_artifact(client, self.spec, self.directory / kind)
                self.assertEqual((output / "evidence/file.json").read_bytes(), b"{}")
                self.assertEqual(len(wire.calls), 5)  # Metadata, ZIP and two redirect hops.
                self.assertTrue(all(headers.get("accept") == "application/vnd.github+json"
                                    for host, _, headers in wire.calls if host == "api.github.com"))
                self.assertEqual(api.request("GET", f"/repos/{api.repo}/releases/assets/999", binary=True),
                                 b"unchanged-release-asset")

    def test_actions_artifact_still_refuses_non_https_redirect_before_extraction(self):
        api, wire = self.client(insecure=True)
        with self.assertRaisesRegex(ValueError, "insecure_download_redirect"):
            f.io.fetch_artifact(api, self.spec, self.directory / "insecure")
        self.assertFalse((self.directory / "insecure").exists())
        self.assertFalse(any(host == "objects.example.test" for host, _, _ in wire.calls))


if __name__ == "__main__":
    unittest.main()
