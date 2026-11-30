"""Focused v2 regression checks; stdlib plus the installed FFmpeg, no model/API."""
from __future__ import annotations
import copy
import importlib
import json
import math
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

c = importlib.import_module("bake-common")
a = importlib.import_module("bake-assemble")
f = importlib.import_module("bake-finalize")
r = importlib.import_module("bake-restore")


def fixture_rows():
    rows = [dict(day=1, level=level, en=f"Example {level}.", ja=f"例文{level}。",
                 ko_en=f"영어 뜻 {level}.", ko_ja=f"일본어 뜻 {level}.") for level in range(1, 13)]
    rows[0]["ko_ja"] = rows[0]["ko_en"]
    return c.canonical_rows(rows, days=1)


def fixture_pair(job, audio=b"fixture bytes" * 50):
    recipe = c.recipe_for(job["language"], job)
    source = json.dumps(dict(language=job["language"], text=job["text"]),
                        ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    receipt = dict(schema="chagok-bora-clip/v1", status="ready", id=job["id"],
                   language=job["language"], text=job["text"], source_sha256=c.sha(source),
                   recipe=recipe, recipe_sha256=c.recipe_digest(recipe),
                   mp3_file=job["id"] + ".mp3", mp3_bytes=len(audio), mp3_sha256=c.sha(audio),
                   eos=dict(natural_eos=True), signal=dict(blocked=False))
    return c.encoded(receipt), audio


class CorpusAndReuseTests(unittest.TestCase):
    def test_language_specific_meanings_share_only_exact_korean_sources(self):
        rows, jobs = fixture_rows()
        self.assertEqual(len(jobs), 47)
        self.assertEqual(rows[0]["synthesis_key"]["ko_en"], rows[0]["synthesis_key"]["ko_ja"])
        self.assertNotEqual(rows[1]["synthesis_key"]["ko_en"], rows[1]["synthesis_key"]["ko_ja"])
        old = copy.deepcopy(jobs)
        edited = copy.deepcopy(rows)
        for row in edited:
            row.pop("synthesis_key")
        edited[1]["ko_ja"] = "교정된 일본어 뜻."
        _, current = c.canonical_rows(edited, days=1)
        reused, delta = c.split_jobs(current, old)
        self.assertEqual((len(reused), len(delta)), (46, 1))
        self.assertEqual(next(iter(delta.values()))["language"], "Korean")
        self.assertEqual(next(iter(delta.values()))["references"], [dict(day=1, level=2, slot="ko_ja")])
        exact, empty = c.split_jobs(jobs, old)
        self.assertEqual(set(exact), set(jobs))
        self.assertEqual(empty, {})
        c.check_renderer()

    def test_stale_mapping_ambiguous_alias_and_duplicate_coverage_are_rejected(self):
        rows, _ = fixture_rows()
        stale = copy.deepcopy(rows)
        stale[0]["ko_en"] = "바뀐 뜻."
        with self.assertRaisesRegex(ValueError, "stale_sentence"):
            c.canonical_rows(stale, days=1)
        ambiguous = copy.deepcopy(rows)
        ambiguous[0]["ko"] = "뜻."
        with self.assertRaisesRegex(ValueError, "ambiguous_korean"):
            c.canonical_rows(ambiguous, days=1)
        duplicate = copy.deepcopy(rows)
        duplicate[-1] = duplicate[0]
        with self.assertRaisesRegex(ValueError, "sentence_index"):
            c.canonical_rows(duplicate, days=1)

    def test_merge_reuses_original_receipts_and_rejects_tampered_audio(self):
        _, all_jobs = fixture_rows()
        keys = list(all_jobs)[:2]
        jobs = {key: all_jobs[key] for key in keys}
        original, delta = {keys[0]: jobs[keys[0]]}, {keys[1]: jobs[keys[1]]}
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            old, new, output = root / "old", root / "new", root / "combined"
            for directory, job in ((old, jobs[keys[0]]), (new, jobs[keys[1]])):
                directory.mkdir()
                receipt, audio = fixture_pair(job)
                (directory / (job["id"] + ".receipt.json")).write_bytes(receipt)
                (directory / (job["id"] + ".mp3")).write_bytes(audio)
            report = r.merge_current(jobs, original, delta, old, new, output)
            self.assertEqual({row["origin"] for row in report}, {"v1_reused", "v2_new"})
            self.assertEqual(r.merge_current(jobs, original, delta, old, new, output), report)
            self.assertEqual((old / (keys[0] + ".receipt.json")).read_bytes(),
                             (output / (keys[0] + ".receipt.json")).read_bytes())
            path = old / (keys[0] + ".mp3")
            path.write_bytes(path.read_bytes() + b"changed")
            with self.assertRaisesRegex(ValueError, "receipt_audio"):
                r.merge_current(jobs, original, delta, old, new, output)

    def test_empty_delta_remains_valid_without_empty_renderer_queue(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "empty.json.gz"
            digest = c.write_json(path, c.corpus({}, "only_new_exact_sources"))
            self.assertEqual(c.read_delta(path), (digest, {}))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class AssemblyAndBundleTests(unittest.TestCase):
    def test_four_profiles_use_correct_translation_pcm_and_deterministic_zip_offsets(self):
        rows, jobs = fixture_rows()
        table = {(row["day"], row["level"]): row for row in rows}
        plan = dict(corpus_sha256="a" * 64, sentences_sha256="b" * 64)
        fixtures = {}
        for i, ident in enumerate(jobs):
            frames = 1200 + 12 * i
            fixtures[ident] = b"".join(struct.pack("<h", int(1500 * math.sin(frame * 0.08)))
                                        for frame in range(frames))
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            output = root / "bundles"
            output.mkdir()
            manifests = {}
            with patch.object(a, "verified_pcm", side_effect=lambda clips, job, cache: fixtures[job["id"]]):
                for profile in c.PROFILES:
                    track = a.assemble_day(rows, jobs, root, root, profile, {})
                    slots = c.SLOTS[profile]
                    manifest = dict(schema="chagok-bora-day-cues/v2", version=c.VERSION,
                                    profile=profile, language=profile, complete=True,
                                    translation_for="en" if profile in ("en", "ko_en") else "ja",
                                    **plan, sample_rate=c.RATE, channels=1, bitrate_kbps=48,
                                    gap_ms=650, gap_samples=c.GAP, days_expected=1, days_ready=1,
                                    levels_per_day=12, source_slots=list(slots),
                                    order=[c.SLOT_LANG[slot] for slot in slots], tracks=[track],
                                    total_audio_bytes=track["bytes"], total_audio_seconds=track["seconds"])
                    f.validate_profile(manifest, profile, plan, table, root, expected_days=1)
                    self.assertEqual(len(track["segments"]), 12 * len(slots))
                    for cue in track["segments"]:
                        source = table[(1, cue["level"])]["synthesis_key"][cue["source_slot"]]
                        self.assertEqual(cue["end_sample"] - cue["start_sample"], len(fixtures[source]) // 2)
                    manifests[profile] = manifest
            self.assertEqual(manifests["en"]["tracks"][0]["segments"][4]["text"], rows[1]["ko_en"])
            self.assertEqual(manifests["ja"]["tracks"][0]["segments"][4]["text"], rows[1]["ko_ja"])
            wrong = copy.deepcopy(manifests["ja"])
            wrong["tracks"][0]["segments"][4]["text"] = rows[1]["ko_en"]
            with self.assertRaisesRegex(ValueError, "segment_source"):
                f.validate_profile(wrong, "ja", plan, table, root, expected_days=1)
            with self.assertRaises(ValueError):
                f.validate_profile(manifests["en"], "en", plan, table, root)
            manifest = manifests["ko_ja"]
            original = c.encoded(manifest)
            bundle, cue = f.make_bundle(manifest, original, root, output, "owner/repo", "1" * 40, "2" * 40)
            again, again_cue = f.make_bundle(manifest, original, root, output, "owner/repo", "1" * 40, "2" * 40)
            self.assertEqual(bundle, again)
            self.assertEqual(cue, again_cue)
            external = json.loads((output / cue["file"]).read_bytes())
            self.assertEqual(external["schema"], "chagok-bora-day-cues-zip/v2")
            track = external["tracks"][0]
            raw = (output / bundle["file"]).read_bytes()
            offset = track["zip"]["data_offset"]
            self.assertEqual(raw[offset:offset + track["bytes"]], (root / track["file"]).read_bytes())


class SpokenQAGateTests(unittest.TestCase):
    def test_all_audio_hashes_and_uncertain_counts_are_bound_before_publication(self):
        _, all_jobs = fixture_rows()
        jobs = {ident: all_jobs[ident] for ident in list(all_jobs)[:2]}
        plan = dict(corpus_sha256="a" * 64)
        inventory = dict(schema="chagok-bora-v2-restored/v1", complete=True, **plan,
                         clips=[dict(id=ident, mp3_sha256=str(i + 1) * 64) for i, ident in enumerate(jobs)])
        report = dict(schema="chagok-bora-spoken-qa/v1", complete=True, publication_allowed=True, **plan,
                      results=[dict(id=row["id"], mp3_sha256=row["mp3_sha256"], status="asr_exact")
                               for row in inventory["clips"]])
        report["results"][0].update(status="reviewed_uncertain", reason="Short-word ASR remains inconclusive; not counted as exact.")
        with tempfile.TemporaryDirectory() as name:
            qa, inv = Path(name) / "qa.json", Path(name) / "inventory.json"
            c.write_json(inv, inventory)
            c.write_json(qa, report)
            result = f.qa_summary(qa, inv, plan, jobs)
            self.assertEqual((result["asr_exact"], result["reviewed_uncertain"]), (1, 1))
            wrong = copy.deepcopy(report)
            wrong["results"][0]["mp3_sha256"] = "9" * 64
            c.write_json(qa, wrong)
            with self.assertRaisesRegex(ValueError, "spoken_qa_audio"):
                f.qa_summary(qa, inv, plan, jobs)
            wrong = copy.deepcopy(report)
            wrong["results"][0]["status"] = "mismatch"
            c.write_json(qa, wrong)
            with self.assertRaisesRegex(ValueError, "unresolved_or_mismatched"):
                f.qa_summary(qa, inv, plan, jobs)
            wrong["results"].pop()
            c.write_json(qa, wrong)
            with self.assertRaisesRegex(ValueError, "coverage_incomplete"):
                f.qa_summary(qa, inv, plan, jobs)


if __name__ == "__main__":
    unittest.main()
