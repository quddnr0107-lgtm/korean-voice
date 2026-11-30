"""Tamper tests for the actual prepared-release to compact-index verifier.

Fixtures cover all 365 days and four profiles. They contain synthetic bytes,
not speech; codec probing is deliberately omitted except for a callback test.
No model, network, GitHub credential, or real release download is needed.
"""
from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import zipfile

c = importlib.import_module("bake-common")
f = importlib.import_module("bake-finalize")
i = importlib.import_module("build-reviewed-index")
SOURCE_COMMIT = "2" * 40
ANCHOR = "1" * 40


def fixture(root):
    data, tracks_dir, release = root / "data", root / "tracks", root / "release"
    for directory in (data, tracks_dir, release):
        directory.mkdir()
    rows, jobs = c.canonical_rows([
        dict(day=day, level=level, en=f"Example {level}.", ja=f"例文{level}。",
             ko_en=f"영어 뜻 {level}.", ko_ja=f"영어 뜻 {level}." if level == 1 else f"일본어 뜻 {level}.")
        for day in range(1, 366) for level in range(1, 13)])
    corpus_hash = c.write_json(data / "bake-corpus.json.gz", c.corpus(jobs, "test_fixture"))
    delta_hash = c.write_json(data / "bake-delta-corpus.json.gz", c.corpus(jobs, "test_delta"))
    sentence_hash = c.write_json(data / "bake-sentences.json.gz", rows)
    plan = dict(schema="chagok-bora-v2-plan/v1", version=c.VERSION,
                corpus_sha256=corpus_hash, delta_corpus_sha256=delta_hash,
                sentences_sha256=sentence_hash, reviewed_input_sha256="9" * 64,
                unique_clips=len(jobs), new_clips=len(jobs), reuse_candidates=0,
                profiles=list(c.PROFILES), days=365, levels_per_day=12, daily_tracks=1460)
    c.write_json(data / "bake-plan.json", plan)
    table = {(row["day"], row["level"]): row for row in rows}
    assets, profiles = [], {}
    for profile in c.PROFILES:
        slots, tracks = c.SLOTS[profile], []
        for day in range(1, 366):
            name = f"chagok-bora-{profile}-day-{day:03d}.mp3"
            payload = (f"synthetic-index-test:{profile}:{day}:".encode() * 64)[:1024]
            (tracks_dir / name).write_bytes(payload)
            segments, levels, cursor = [], [], 0
            for level in range(1, 13):
                row, start = table[(day, level)], cursor
                positions = []
                for position, slot in enumerate(slots):
                    positions.append(len(segments))
                    end = cursor + 1200 + level * 12
                    segments.append(dict(day=day, level=level, position_in_level=position,
                                         source_slot=slot, language=c.SLOT_LANG[slot],
                                         text=row[slot], clip_id=row["synthesis_key"][slot],
                                         start_sample=cursor, end_sample=end,
                                         start=cursor / c.RATE, end=end / c.RATE))
                    cursor = end + c.GAP
                levels.append(dict(level=level, segments=positions, start_sample=start,
                                   end_sample=cursor, start=start / c.RATE, end=cursor / c.RATE))
            tracks.append(dict(day=day, profile=profile, language=profile,
                               translation_for="en" if profile in ("en", "ko_en") else "ja",
                               file=name, sample_rate=c.RATE, channels=1, bitrate_kbps=48,
                               bytes=len(payload), sha256=c.sha(payload), samples=cursor,
                               seconds=cursor / c.RATE, segments=segments, levels=levels))
        manifest = dict(schema="chagok-bora-day-cues/v2", version=c.VERSION,
                        profile=profile, language=profile, complete=True,
                        translation_for=tracks[0]["translation_for"],
                        corpus_sha256=corpus_hash, sentences_sha256=sentence_hash,
                        sample_rate=c.RATE, channels=1, bitrate_kbps=48,
                        gap_ms=650, gap_samples=c.GAP, days_expected=365, days_ready=365,
                        levels_per_day=12, source_slots=list(slots),
                        order=[c.SLOT_LANG[s] for s in slots], tracks=tracks,
                        total_audio_bytes=sum(t["bytes"] for t in tracks),
                        total_audio_seconds=sum(t["seconds"] for t in tracks))
        bundle, cue = f.make_bundle(manifest, c.encoded(manifest), tracks_dir, release,
                                    i.REPOSITORY, ANCHOR, SOURCE_COMMIT)
        assets.extend((bundle, cue))
        profiles[profile] = dict(days=365, levels_per_day=12, segments_per_day=12 * len(slots),
                                 audio_bytes=manifest["total_audio_bytes"],
                                 audio_seconds=manifest["total_audio_seconds"],
                                 bundle=bundle["file"], cues=cue["file"], label=f.LABELS[profile])
    summary = dict(schema="chagok-bora-final-release/v2", complete=True, version=c.VERSION,
                   repository=i.REPOSITORY, tag=c.VERSION, corpus_sha256=corpus_hash,
                   sentences_sha256=sentence_hash, reviewed_input_sha256=plan["reviewed_input_sha256"],
                   unique_source_clips=len(jobs), reused_source_clips=0, new_source_clips=len(jobs),
                   spoken_qa=dict(status="pending", publication_allowed=False, checked_clips=0,
                                  asr_exact=0, reviewed_equivalent=0, reviewed_uncertain=0),
                   source_commit=SOURCE_COMMIT,
                   source_commit_url=f"https://github.com/{i.REPOSITORY}/commit/{SOURCE_COMMIT}",
                   asset_anchor=ANCHOR, asset_anchor_purpose="audio release tag anchor only",
                   voice="김보라", speaker="Sohee", bitrate_kbps=48, channels=1,
                   sample_rate=c.RATE, gap_ms=650, total_days_per_profile=365, total_day_tracks=1460,
                   total_audio_seconds=sum(p["audio_seconds"] for p in profiles.values()),
                   total_audio_bytes=sum(p["audio_bytes"] for p in profiles.values()),
                   profiles=profiles, assets=assets, expected_release_asset_count=9,
                   summary_asset=dict(file=i.SUMMARY,
                                      download_url=f.download_url(i.REPOSITORY, c.VERSION, i.SUMMARY)))
    c.write_json(release / i.SUMMARY, summary)
    return data, release


class ReviewedIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_temp = tempfile.TemporaryDirectory(prefix="chagok-index-fixture-")
        cls.data, cls.prepared = fixture(Path(cls.fixture_temp.name))

    @classmethod
    def tearDownClass(cls):
        cls.fixture_temp.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="chagok-index-tamper-")
        self.addCleanup(self.temporary.cleanup)
        self.release = Path(self.temporary.name) / "release"
        shutil.copytree(self.prepared, self.release)

    def summary(self):
        return json.loads((self.release / i.SUMMARY).read_bytes())

    def save_summary(self, value):
        c.write_json(self.release / i.SUMMARY, value)

    def cue(self, profile):
        return json.loads((self.release / f"chagok-bora-{profile}-cues.json").read_bytes())

    def save_cue(self, profile, value):
        name = f"chagok-bora-{profile}-cues.json"
        path = self.release / name
        c.write_json(path, value)
        summary = self.summary()
        asset = next(a for a in summary["assets"] if a["file"] == name)
        asset.update(bytes=path.stat().st_size, sha256=f.file_hash(path))
        self.save_summary(summary)

    def build(self, **kwargs):
        return i.build_index(self.data, self.release, SOURCE_COMMIT, **kwargs)

    def test_all_1460_tracks_match_actual_ranges_and_pending_qa_is_preserved(self):
        probed = []

        def probe(path):
            self.assertTrue(path.read_bytes().startswith(b"synthetic-index-test:"))
            probed.append(path.name)

        index = self.build(probe=probe)
        self.assertEqual(index["schema"], "chagok-bora-site-index/v2")
        self.assertEqual(index["total_day_tracks"], 1460)
        self.assertEqual(index["source_commit"], SOURCE_COMMIT)
        self.assertIs(index["publication_allowed"], False)
        self.assertEqual(index["spoken_qa_status"], "pending")
        self.assertEqual(len(probed), 1460)
        for profile in c.PROFILES:
            compact = index["profiles"][profile]
            self.assertEqual(len(compact["days"]), 365)
            bundle = (self.release / f"chagok-bora-{profile}-365days-48k.zip").read_bytes()
            self.assertEqual(compact["bytes"], len(bundle))
            for number, digest, samples, offset, ends in compact["days"]:
                self.assertEqual(c.sha(bundle[offset:offset + number]), digest)
                self.assertEqual(ends[-1] + c.GAP, samples)
                self.assertEqual(len(ends), 12 * len(c.SLOTS[profile]))

    def test_cross_course_korean_slot_is_rejected_even_for_identical_text_and_clip_id(self):
        cue = self.cue("ja")
        segment = cue["tracks"][0]["segments"][1]
        english = self.cue("en")["tracks"][0]["segments"][1]
        self.assertEqual(segment["text"], english["text"])
        self.assertEqual(segment["clip_id"], english["clip_id"])
        segment["source_slot"] = "ko_en"
        self.save_cue("ja", cue)
        with self.assertRaisesRegex(ValueError, "segment_source_or_start_mismatch:source_slot"):
            self.build()

    def test_wrong_korean_text_is_rejected_after_outer_asset_hash_is_updated(self):
        cue = self.cue("ja")
        cue["tracks"][0]["segments"][4]["text"] = "잘못된 영어 뜻."
        self.save_cue("ja", cue)
        with self.assertRaisesRegex(ValueError, "segment_source_or_start_mismatch:text"):
            self.build()

    def test_wrong_source_clip_id_is_rejected(self):
        cue = self.cue("en")
        cue["tracks"][0]["segments"][0]["clip_id"] = "0" * 64
        self.save_cue("en", cue)
        with self.assertRaisesRegex(ValueError, "segment_source_or_start_mismatch:clip_id"):
            self.build()

    def test_wrong_declared_zip_range_is_rejected(self):
        cue = self.cue("en")
        cue["tracks"][0]["zip"]["data_offset"] += 1
        self.save_cue("en", cue)
        with self.assertRaisesRegex(ValueError, "declared_zip_offset_or_integrity_mismatch"):
            self.build()

    def test_wrong_track_hash_cannot_be_hidden_by_a_valid_outer_cue_hash(self):
        cue = self.cue("en")
        cue["tracks"][0]["sha256"] = "0" * 64
        self.save_cue("en", cue)
        with self.assertRaisesRegex(ValueError, "zip_track_payload_mismatch"):
            self.build()

    def test_changed_actual_zip_bytes_are_rejected(self):
        cue = self.cue("en")
        path = self.release / cue["bundle"]["file"]
        with path.open("r+b") as handle:
            handle.seek(cue["tracks"][0]["zip"]["data_offset"])
            handle.write(b"X")
        with self.assertRaisesRegex(ValueError, "prepared_asset_hash_or_bytes"):
            self.build()

    def test_incomplete_daily_coverage_is_rejected(self):
        cue = self.cue("ko_ja")
        cue["tracks"].pop()
        self.save_cue("ko_ja", cue)
        with self.assertRaisesRegex(ValueError, "daily_coverage_incomplete"):
            self.build()

    def test_full_commit_is_pinned_externally_and_again_in_every_cue(self):
        with self.assertRaisesRegex(ValueError, "expected_full_source_commit_required"):
            i.build_index(self.data, self.release, SOURCE_COMMIT[:7])
        with self.assertRaisesRegex(ValueError, "release_summary_contract:source_commit"):
            i.build_index(self.data, self.release, "3" * 40)
        cue = self.cue("ja")
        cue["source_commit"] = "3" * 40
        self.save_cue("ja", cue)
        with self.assertRaisesRegex(ValueError, "cue_release_provenance_mismatch:source_commit"):
            self.build()

    def test_exact_nine_assets_are_required(self):
        summary = self.summary()
        summary["assets"].pop()
        self.save_summary(summary)
        with self.assertRaisesRegex(ValueError, "release_asset_list_invalid"):
            self.build()
        shutil.copy2(self.prepared / i.SUMMARY, self.release / i.SUMMARY)
        (self.release / "unexpected.txt").write_text("unlisted asset")
        with self.assertRaisesRegex(ValueError, "exactly_nine_assets"):
            self.build()

    def test_stale_corpus_hash_is_rejected(self):
        summary = self.summary()
        summary["corpus_sha256"] = "0" * 64
        self.save_summary(summary)
        with self.assertRaisesRegex(ValueError, "release_summary_contract:corpus_sha256"):
            self.build()

    def test_internal_and_external_cues_must_agree_beyond_compact_fields(self):
        cue = self.cue("en")
        cue["unrecorded_extra_note"] = "This field is not in the packaged original cue."
        self.save_cue("en", cue)
        with self.assertRaisesRegex(ValueError, "internal_external_cue_mismatch"):
            self.build()

    def test_nonstored_zip_is_rejected_even_when_all_outer_hashes_are_updated(self):
        cue = self.cue("en")
        name = cue["bundle"]["file"]
        path = self.release / name
        with zipfile.ZipFile(path) as archive:
            members = [(entry.filename, archive.read(entry)) for entry in archive.infolist()]
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for member, raw in members:
                archive.writestr(member, raw)
        bundle = copy.deepcopy(cue["bundle"])
        bundle.update(bytes=path.stat().st_size, sha256=f.file_hash(path))
        cue["bundle"] = bundle
        self.save_cue("en", cue)
        summary = self.summary()
        summary["assets"] = [bundle if asset["file"] == name else asset for asset in summary["assets"]]
        self.save_summary(summary)
        with self.assertRaisesRegex(ValueError, "zip_member_contract"):
            self.build()

    def test_pending_qa_cannot_claim_publication_and_approved_counts_must_be_complete(self):
        summary = self.summary()
        summary["spoken_qa"]["publication_allowed"] = True
        self.save_summary(summary)
        with self.assertRaisesRegex(ValueError, "spoken_qa_approved_summary_inconsistent"):
            self.build()
        summary["spoken_qa"]["publication_allowed"] = "true"
        self.save_summary(summary)
        with self.assertRaisesRegex(ValueError, "spoken_qa_explicit_boolean_required"):
            self.build()

    def test_approved_uncertainty_is_propagated_without_becoming_an_asr_pass(self):
        summary = self.summary()
        count = summary["unique_source_clips"]
        summary["spoken_qa"] = dict(status="reviewed_with_uncertainty", publication_allowed=True,
                                    checked_clips=count, asr_exact=count - 1, reviewed_equivalent=0,
                                    reviewed_uncertain=1, report_sha256="4" * 64,
                                    clip_inventory_sha256="5" * 64)
        self.save_summary(summary)
        index = self.build()
        self.assertIs(index["publication_allowed"], True)
        self.assertEqual(index["spoken_qa_status"], "reviewed_with_uncertainty")

    def repaired_summary(self):
        summary = self.summary()
        _, plan, jobs, _, _ = c.verify_plan(self.data)
        plan = dict(plan, reuse_candidates=10, new_clips=len(jobs) - 10)
        overlay = dict(schema="chagok-bora-approved-repairs/v1", status="approved",
                       automatic_approval=False, version=c.VERSION,
                       corpus_sha256=plan["corpus_sha256"], renderer_sha256=c.BASE_RENDERER_SHA,
                       entries=[dict(id=next(iter(jobs)))])
        summary.update(planned_reused_source_clips=10, planned_new_source_clips=len(jobs) - 10,
                       reused_source_clips=9, new_source_clips=len(jobs) - 9,
                       repaired_source_clips=1, repair_overlay=overlay,
                       repair_overlay_sha256=c.sha(c.encoded(overlay)))
        return summary, plan, jobs

    def test_verified_repair_can_change_actual_reuse_but_not_plan_counts(self):
        summary, plan, jobs = self.repaired_summary()
        i.validate_summary(summary, plan, jobs, SOURCE_COMMIT)
        summary["planned_reused_source_clips"] -= 1
        with self.assertRaisesRegex(ValueError, "release_repair_plan_mismatch"):
            i.validate_summary(summary, plan, jobs, SOURCE_COMMIT)

    def test_repair_count_cannot_hide_extra_unexplained_replacements(self):
        summary, plan, jobs = self.repaired_summary()
        summary["reused_source_clips"] -= 1
        summary["new_source_clips"] += 1
        with self.assertRaisesRegex(ValueError, "release_repair_actual_counts"):
            i.validate_summary(summary, plan, jobs, SOURCE_COMMIT)

    def test_repair_counts_require_matching_embedded_overlay_hash(self):
        summary, plan, jobs = self.repaired_summary()
        summary["repair_overlay"]["entries"][0]["id"] = "f" * 64
        with self.assertRaisesRegex(ValueError, "release_repair_overlay_mismatch"):
            i.validate_summary(summary, plan, jobs, SOURCE_COMMIT)

    def test_partial_repair_provenance_is_rejected(self):
        summary, plan, jobs = self.repaired_summary()
        del summary["planned_new_source_clips"]
        with self.assertRaisesRegex(ValueError, "release_repair_provenance_incomplete"):
            i.validate_summary(summary, plan, jobs, SOURCE_COMMIT)


class TypedRepairMetadataTests(unittest.TestCase):
    def metadata(self):
        r = importlib.import_module("repair-common")
        support = r.typed_support()
        jobs, entries = {}, []
        for text, kind, seed in (("Example.", "seed", 7319), ("Beige.", "clarity", 7319)):
            ident = c.job_id("en", text)
            job = dict(id=ident, lang="en", language="English", text=text)
            jobs[ident] = job
            recipe = r.recipe(job, seed) if kind == "seed" else support.x.variant(job, seed)["recipe"]
            digest = r.renderer.digest(recipe)
            entry = dict(id=ident, source_sha256=r.renderer.source_hash(job), seed=seed,
                         variant_kind=kind, recipe=recipe, recipe_sha256=digest,
                         instruction_sha256=c.sha(recipe["instruct"].encode()),
                         variant_id=r.renderer.digest(dict(id=ident, source_sha256=r.renderer.source_hash(job),
                                                           recipe_sha256=digest)))
            if kind == "clarity":
                entry.update(clarity_request_sha256=support.CLARITY_REQUEST_SHA,
                             clarity_script_sha256=support.CLARITY_SCRIPT_SHA)
            entries.append(entry)
        return dict(schema="chagok-bora-approved-repairs/v2", overlay_kind="union",
                    variant_kinds=["clarity", "seed"], entries=entries,
                    clarity_request_sha256=support.CLARITY_REQUEST_SHA,
                    clarity_script_sha256=support.CLARITY_SCRIPT_SHA), jobs

    def test_explicit_seed_and_frozen_clarity_recipes_are_accepted(self):
        overlay, jobs = self.metadata()
        i.validate_typed_repair_metadata(overlay, jobs)

    def test_rehashing_a_changed_voice_or_instruction_does_not_authorize_it(self):
        r = importlib.import_module("repair-common")
        for position, key, value in ((0, "speaker", "AnotherVoice"), (1, "instruct", "Different instruction")):
            with self.subTest(position=position, key=key):
                overlay, jobs = self.metadata()
                entry = overlay["entries"][position]
                entry["recipe"][key] = value
                entry["recipe_sha256"] = r.renderer.digest(entry["recipe"])
                entry["instruction_sha256"] = c.sha(entry["recipe"]["instruct"].encode())
                entry["variant_id"] = r.renderer.digest(dict(id=entry["id"], source_sha256=entry["source_sha256"],
                                                              recipe_sha256=entry["recipe_sha256"]))
                with self.assertRaisesRegex(ValueError, "release_typed_repair_recipe_identity"):
                    i.validate_typed_repair_metadata(overlay, jobs)

    def test_variant_kind_omission_unknown_kind_and_stale_clarity_pin_are_rejected(self):
        for change in ("omit", "unknown", "pin"):
            with self.subTest(change=change):
                overlay, jobs = self.metadata()
                if change == "omit":
                    del overlay["entries"][0]["variant_kind"]
                elif change == "unknown":
                    overlay["entries"][0]["variant_kind"] = "unreviewed"
                else:
                    overlay["entries"][1]["clarity_request_sha256"] = "0" * 64
                with self.assertRaises(ValueError):
                    i.validate_typed_repair_metadata(overlay, jobs)


if __name__ == "__main__":
    unittest.main()
