"""Final-release gates and deterministic ZIP ranges, without API calls or a model."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import finalize_release as final


class FinalReleaseTests(unittest.TestCase):
    def fixture(self, directory, language="en", days=2):
        table, tracks = {}, []
        order = [language, "ko", language] if language != "ko" else ["ko"]
        for day in range(1, days + 1):
            segments, levels, cursor = [], [], 0
            for level in range(1, 13):
                row = {"day": day, "level": level, "en": f"English {day} {level}",
                       "ja": f"日本語 {day} {level}", "ko_spoken_text": f"한국어 {day} {level}",
                       "synthesis_key": {lang: f"{lang}-{day}-{level}" for lang in final.LANGUAGES}}
                table[(day, level)] = row
                start = cursor
                positions = []
                for repeat, spoken in enumerate(order):
                    positions.append(len(segments))
                    end = cursor + 2400
                    segments.append(dict(day=day, level=level, language=spoken,
                        position_in_level=repeat, clip_id=row["synthesis_key"][spoken],
                        text=row["ko_spoken_text"] if spoken == "ko" else row[spoken],
                        start_sample=cursor, end_sample=end,
                        start=cursor / final.RATE, end=end / final.RATE))
                    cursor = end + final.GAP
                levels.append(dict(level=level, start_sample=start, end_sample=cursor,
                                   start=start / final.RATE, end=cursor / final.RATE, segments=positions))
            filename = f"chagok-bora-{language}-day-{day:03d}.mp3"
            # Tiny opaque bytes test packaging transport only; media probe is explicitly injected.
            raw = (f"fixture-{language}-{day}-".encode() * 10)
            (Path(directory) / filename).write_bytes(raw)
            tracks.append(dict(day=day, language=language, file=filename, bytes=len(raw),
                               sha256=final.sha(raw), sample_rate=final.RATE, samples=cursor,
                               seconds=cursor / final.RATE, bitrate_kbps=48, channels=1,
                               levels=levels, segments=segments))
        manifest = dict(schema="chagok-bora-day-cues/v1", language=language,
                        corpus_sha256="a" * 64, sentences_sha256="b" * 64,
                        sample_rate=final.RATE, channels=1, bitrate_kbps=48,
                        gap_ms=650, gap_samples=final.GAP, days_expected=days,
                        levels_per_day=12, order=order, complete=True, days_ready=days,
                        tracks=tracks, total_audio_bytes=sum(x["bytes"] for x in tracks),
                        total_audio_seconds=sum(x["seconds"] for x in tracks))
        return manifest, table

    def test_partial_365_day_manifest_is_blocked_before_file_or_media_access(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest, table = self.fixture(directory)
            manifest.update(days_expected=365, days_ready=365, complete=True)
            def must_not_probe(path):
                raise AssertionError("partial coverage must be rejected first")
            with self.assertRaisesRegex(ValueError, "daily_coverage_incomplete"):
                final.validate_language(manifest, "en", "a" * 64, "b" * 64,
                                        table, directory, probe=must_not_probe)

    def test_all_segment_order_and_650ms_positions_are_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            for language in final.LANGUAGES:
                manifest, table = self.fixture(directory, language)
                final.validate_language(manifest, language, "a" * 64, "b" * 64,
                                        table, directory, expected_days=2, probe=lambda path: None)
                changed = copy.deepcopy(manifest)
                changed["tracks"][0]["segments"][1]["start_sample"] += 1
                with self.assertRaisesRegex(ValueError, "segment_timeline_mismatch"):
                    final.validate_language(changed, language, "a" * 64, "b" * 64,
                                            table, directory, expected_days=2, probe=lambda path: None)

    def test_stored_zip_offsets_are_exact_and_rerun_hash_is_deterministic(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source"
            output_a = Path(directory) / "first"
            output_b = Path(directory) / "second"
            for path in (source, output_a, output_b):
                path.mkdir()
            manifest, table = self.fixture(source)
            original = final.encoded(manifest)
            args = ("owner/repo", "complete-v1", "1" * 40, "2" * 40)
            first, cue_name = final.make_bundle(manifest, original, source, output_a, *args)
            second, _ = final.make_bundle(manifest, original, source, output_b, *args)
            self.assertEqual(first["sha256"], second["sha256"])
            self.assertEqual((output_a / cue_name).read_bytes(), (output_b / cue_name).read_bytes())
            cue = json.loads((output_a / cue_name).read_text())
            self.assertEqual(cue["bundle"]["sha256"], first["sha256"])
            with (output_a / first["file"]).open("rb") as archive:
                for track in cue["tracks"]:
                    location = track["zip"]
                    archive.seek(location["data_offset"])
                    payload = archive.read(location["bytes"])
                    self.assertEqual(payload, (source / track["file"]).read_bytes())
                    self.assertEqual(final.sha(payload), track["sha256"])
            with zipfile.ZipFile(output_a / first["file"]) as archive:
                self.assertEqual(archive.read(cue_name), original)
                self.assertTrue(all(i.compress_type == zipfile.ZIP_STORED for i in archive.infolist()))
                self.assertTrue(all(i.date_time == final.ZIP_DATE for i in archive.infolist()))
            # Header/data CRC verification catches a changed stored payload.
            zip_path = output_a / first["file"]
            data = bytearray(zip_path.read_bytes())
            data[cue["tracks"][0]["zip"]["data_offset"]] ^= 1
            zip_path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "zip_payload_crc_mismatch"):
                final.inspect_stored_zip(zip_path)


if __name__ == "__main__":
    unittest.main()
