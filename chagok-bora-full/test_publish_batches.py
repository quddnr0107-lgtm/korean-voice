import io
import json
import math
from pathlib import Path
import struct
import subprocess
import tarfile
import tempfile
import unittest
import urllib.error
import urllib.request

import assemble_days as a
import publish_batches as p
from render_corpus import digest, recipe_for, source_hash


def write_fixture(directory, job, raw=b"test-mp3-byte-fixture" * 100):
    recipe = recipe_for(job["language"], job)
    receipt = {
        "schema": "chagok-bora-clip/v1", "status": "ready", **job,
        "source_sha256": source_hash(job), "recipe": recipe, "recipe_sha256": digest(recipe),
        "mp3_file": job["id"] + ".mp3", "mp3_bytes": len(raw), "mp3_sha256": p.sha(raw),
        "signal": {"blocked": False}, "eos": {"natural_eos": True},
    }
    (Path(directory) / (job["id"] + ".mp3")).write_bytes(raw)
    (Path(directory) / (job["id"] + ".receipt.json")).write_bytes(p.encoded(receipt))
    return receipt


class Checkpoints(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.directory = Path(self.tmp.name)
        self.job = {"id": "a001", "language": "English", "text": "Water."}
        self.jobs = {self.job["id"]: self.job}
        self.source = "a" * 64
        write_fixture(self.directory, self.job)

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip_deterministic_and_receipt_based(self):
        first = p.make_archive(self.source, 0, 1, 0, [self.job], self.directory)
        second = p.make_archive(self.source, 0, 1, 0, [self.job], self.directory)
        self.assertEqual(first[:2], second[:2])
        manifest, files = p.unpack_archive(first[0], first[1], self.source, self.jobs, 1, 0)
        self.assertEqual(manifest["entries"][0]["id"], "a001")
        self.assertEqual(set(files), {"manifest.json", "a001.mp3", "a001.receipt.json"})

    def test_corrupt_mp3_never_published(self):
        (self.directory / "a001.mp3").write_bytes(b"changed" * 100)
        with self.assertRaisesRegex(ValueError, "receipt_audio_mismatch"):
            p.make_archive(self.source, 0, 1, 0, [self.job], self.directory)

    def test_old_128k_recipe_rejected(self):
        path = self.directory / "a001.receipt.json"
        receipt = json.loads(path.read_text())
        receipt["recipe"]["bitrate"] = "128k"
        receipt["recipe_sha256"] = digest(receipt["recipe"])
        path.write_bytes(p.encoded(receipt))
        with self.assertRaisesRegex(ValueError, "recipe_mismatch"):
            p.make_archive(self.source, 0, 1, 0, [self.job], self.directory)

    def test_japanese_water_override_receipt_publishes_and_restores(self):
        job = {"id": "30ac3aa69bc08a9d7508e9b1ea93b9e780372e937647041aa943389f3ca4bb42",
               "language": "Japanese", "text": "水。"}
        receipt = write_fixture(self.directory, job)
        self.assertEqual(receipt["recipe"]["seed"], 7319)
        name, raw, manifest = p.make_archive(self.source, 0, 1, 0, [job], self.directory)
        restored, files = p.unpack_archive(name, raw, self.source, {job["id"]: job}, 1, 0)
        self.assertEqual(restored, manifest)
        self.assertEqual(json.loads(files[job["id"] + ".receipt.json"])["recipe"]["seed"], 7319)

    def test_japanese_water_old_default_seed_receipt_rejected(self):
        job = {"id": "30ac3aa69bc08a9d7508e9b1ea93b9e780372e937647041aa943389f3ca4bb42",
               "language": "Japanese", "text": "水。"}
        receipt = write_fixture(self.directory, job)
        receipt["recipe"] = recipe_for(job["language"])
        self.assertEqual(receipt["recipe"]["seed"], 5192)
        receipt["recipe_sha256"] = digest(receipt["recipe"])
        (self.directory / (job["id"] + ".receipt.json")).write_bytes(p.encoded(receipt))
        with self.assertRaisesRegex(ValueError, "receipt_recipe_mismatch"):
            p.make_archive(self.source, 0, 1, 0, [job], self.directory)

    def test_archive_hash_mismatch_rejected(self):
        name, raw, _ = p.make_archive(self.source, 0, 1, 0, [self.job], self.directory)
        with self.assertRaisesRegex(ValueError, "archive_hash_mismatch"):
            p.unpack_archive(name, raw[:-1] + b"x", self.source, self.jobs, 1, 0)

    def test_archive_traversal_rejected_even_with_valid_archive_hash(self):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w") as tar:
            info = tarfile.TarInfo("../escape")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        raw = out.getvalue()
        name = p.archive_name(self.source, 0, 1, 0, p.sha(raw))
        with self.assertRaisesRegex(ValueError, "unsafe_archive_member"):
            p.unpack_archive(name, raw, self.source, self.jobs, 1, 0)

    def test_archive_symlink_rejected(self):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w") as tar:
            info = tarfile.TarInfo("audio.mp3")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
        raw = out.getvalue()
        name = p.archive_name(self.source, 0, 1, 0, p.sha(raw))
        with self.assertRaisesRegex(ValueError, "unsafe_archive_member"):
            p.unpack_archive(name, raw, self.source, self.jobs, 1, 0)

    def test_different_corpus_cannot_restore(self):
        name, raw, _ = p.make_archive(self.source, 0, 1, 0, [self.job], self.directory)
        with self.assertRaises(ValueError):
            p.unpack_archive(name, raw, "b" * 64, self.jobs, 1, 0)

    def test_incomplete_file_without_receipt_ignored(self):
        (self.directory / "a001.receipt.json").unlink()
        self.assertIsNone(p.ready_pair(self.directory, self.job))

    def test_resume_records_verified_remote_jobs_without_uploading_again(self):
        name, raw, _ = p.make_archive(self.source, 0, 1, 0, [self.job], self.directory)
        class Fake:
            def assets(self, _):
                return [{"name": name}]
            def download(self, _):
                return raw
            def upload(self, *args):
                raise AssertionError("verified jobs must not upload again")
        target = self.directory / "restore"
        state = p.restore(Fake(), {"id": 1}, self.source, self.jobs, target, 0, 1)
        self.assertEqual(state["published_ids"], ["a001"])
        self.assertEqual(state["next_sequence"], 1)
        p.publish_ready(Fake(), {"id": 1}, self.source, self.jobs, target, state, 50, final=True)

    def test_partial_batch_only_uploads_when_final(self):
        uploads = []
        class Fake:
            def upload(self, release, name, raw):
                uploads.append(name)
                return {}
        state = p.empty_state(self.source, 0, 1)
        p.publish_ready(Fake(), {"id": 1}, self.source, self.jobs, self.directory, state, 50)
        self.assertEqual(uploads, [])
        p.publish_ready(Fake(), {"id": 1}, self.source, self.jobs, self.directory, state, 50, final=True)
        self.assertEqual(len(uploads), 1)
        self.assertEqual(state["published_ids"], ["a001"])

    def test_token_not_forwarded_to_asset_cdn(self):
        request = urllib.request.Request("https://api.github.com/repos/a/b/releases/assets/1",
                                         headers={"Authorization": "Bearer not-a-real-token"})
        target = p.SafeRedirect().redirect_request(request, None, 302, "Found", {},
                                                   "https://release-assets.githubusercontent.com/audio")
        self.assertNotIn("Authorization", target.headers)


class Assembly(unittest.TestCase):
    def test_three_language_tracks_use_exact_decoded_samples_and_650ms_pauses(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            frames = {"en": 2424, "ja": 8568, "ko": 5352}
            jobs = {}
            texts = {"en": "Water.", "ja": "水。", "ko": "물."}
            for lang, count in frames.items():
                job = {"id": "clip-" + lang, "language": a.LANGUAGE_NAMES[lang], "text": texts[lang]}
                raw_pcm = b"".join(struct.pack("<h", int(1000 * math.sin(i * .1))) for i in range(count))
                mp3 = root / (job["id"] + ".mp3")
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", "24000",
                                "-ac", "1", "-i", "pipe:0", "-c:a", "libmp3lame", "-b:a", "48k",
                                str(mp3)], input=raw_pcm, check=True, capture_output=True)
                write_fixture(root, job, mp3.read_bytes())
                jobs[job["id"]] = job
            rows = [{"day": 1, "level": level, **texts, "ko_spoken_text": texts["ko"],
                     "synthesis_key": {lang: "clip-" + lang for lang in frames}} for level in range(1, 13)]
            cache = {}
            for lang in ("en", "ja", "ko"):
                track = a.assemble_one_day(rows, jobs, root, root, lang, 15600, cache)
                count = 36 if lang != "ko" else 12
                self.assertEqual(len(track["segments"]), count)
                self.assertEqual(len(track["levels"]), 12)
                expected = 12 * ((2 * frames[lang] + frames["ko"] + 3 * 15600)
                                 if lang != "ko" else (frames["ko"] + 15600))
                self.assertEqual(track["samples"], expected)
                self.assertEqual(track["bitrate_kbps"], 48)
                self.assertEqual(track["segments"][0]["start_sample"], 0)
                for left, right in zip(track["segments"], track["segments"][1:]):
                    self.assertEqual(right["start_sample"] - left["end_sample"], 15600)
                order = [segment["language"] for segment in track["segments"][:3]]
                self.assertEqual(order, [lang, "ko", lang] if lang != "ko" else ["ko"] * 3)


class DraftReleaseLookup(unittest.TestCase):
    @staticmethod
    def missing(code=404):
        return urllib.error.HTTPError("https://api.github.com/test", code, "test", {}, io.BytesIO(b"{}"))

    def client(self, handler):
        github = p.GitHub.__new__(p.GitHub)
        github.repo = "owner/repo"
        github.request = handler
        return github

    def test_draft_fallback_searches_pages_and_matches_exact_tag(self):
        calls = []
        draft = {"id": 17, "tag_name": "wanted", "draft": True}
        def request(method, path, **kwargs):
            calls.append((method, path))
            if "/tags/" in path:
                raise self.missing()
            if path.endswith("page=1"):
                return [{"id": i, "tag_name": "other-" + str(i)} for i in range(100)]
            if path.endswith("page=2"):
                return [draft]
            raise AssertionError(path)
        self.assertEqual(self.client(request).release("wanted"), draft)
        self.assertEqual(len(calls), 3)

    def test_existing_draft_create_is_idempotent_and_never_posts(self):
        draft = {"id": 17, "tag_name": "wanted", "draft": True}
        def request(method, path, **kwargs):
            self.assertEqual(method, "GET")
            if "/tags/" in path:
                raise self.missing()
            return [draft]
        self.assertEqual(self.client(request).create("wanted", "anchor"), draft)

    def test_create_once_then_reuses_new_draft_without_a_published_tag(self):
        drafts = []
        writes = []
        def request(method, path, value=None, **kwargs):
            if method == "POST":
                writes.append(value)
                draft = {"id": 18, "tag_name": value["tag_name"], "draft": True}
                drafts.append(draft)
                return draft
            if "/tags/" in path:
                raise self.missing()
            return drafts[:]
        client = self.client(request)
        self.assertEqual(client.create("wanted", "anchor")["id"], 18)
        self.assertEqual(client.create("wanted", "anchor")["id"], 18)
        self.assertEqual(len(writes), 1)

    def test_direct_permission_failure_does_not_fallback_or_create(self):
        calls = []
        def request(method, path, **kwargs):
            calls.append((method, path))
            raise self.missing(403)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.client(request).create("wanted", "anchor")
        self.assertEqual(caught.exception.code, 403)
        self.assertEqual(len(calls), 1)

    def test_draft_listing_permission_failure_is_not_swallowed(self):
        def request(method, path, **kwargs):
            self.assertEqual(method, "GET")
            raise self.missing(404 if "/tags/" in path else 403)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.client(request).create("wanted", "anchor")
        self.assertEqual(caught.exception.code, 403)


if __name__ == "__main__":
    unittest.main()
