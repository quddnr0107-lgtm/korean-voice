"""Assemble four v2 profiles with separate English/Japanese Korean meanings."""
from __future__ import annotations
import argparse
import importlib
import json
from pathlib import Path
import shutil

c = importlib.import_module("bake-common")
from assemble_days import verified_pcm, write_track


def assemble_day(rows, jobs, clips, output, profile, cache, clip_reader=None):
    c.require(profile in c.PROFILES and len(rows) == c.LEVELS
              and [row["level"] for row in rows] == list(range(1, c.LEVELS + 1))
              and len({row["day"] for row in rows}) == 1, "day_coverage_invalid")
    day = rows[0]["day"]
    pieces, cues, levels, cursor = [], [], [], 0
    gap = b"\0" * c.GAP * 2
    for row in rows:
        start, positions = cursor, []
        for position, slot in enumerate(c.SLOTS[profile]):
            lang, text = c.SLOT_LANG[slot], row[slot]
            ident = row["synthesis_key"][slot]
            c.require(ident in jobs and jobs[ident]["text"] == text
                      and jobs[ident]["language"] == c.LANGUAGES[lang], "segment_source_invalid")
            audio = (clip_reader or verified_pcm)(clips, jobs[ident], cache)
            end = cursor + len(audio) // 2
            positions.append(len(cues))
            cues.append(dict(day=day, level=row["level"], position_in_level=position,
                             language=lang, source_slot=slot, clip_id=ident, text=text,
                             start_sample=cursor, end_sample=end,
                             start=cursor / c.RATE, end=end / c.RATE))
            pieces.extend((audio, gap))
            cursor = end + c.GAP
        levels.append(dict(level=row["level"], segments=positions,
                           start_sample=start, end_sample=cursor,
                           start=start / c.RATE, end=cursor / c.RATE))
    track = write_track(output, profile, day, pieces, cues, levels, cursor)
    track.update(profile=profile, translation_for="en" if profile in ("en", "ko_en") else "ja")
    return track


def run(data_dir, clips_dir, output_dir, profiles=c.PROFILES, day_start=1, day_end=c.DAYS, clip_reader=None):
    _, plan, jobs, _, table = c.verify_plan(data_dir)
    c.require(profiles and len(set(profiles)) == len(profiles)
              and set(profiles) <= set(c.PROFILES), "profiles_invalid")
    c.require(1 <= day_start <= day_end <= c.DAYS, "day_range_invalid")
    c.require(shutil.which("ffmpeg"), "ffmpeg_missing")
    output = Path(output_dir)
    c.require(not output.is_symlink(), "output_directory_symlink")
    output.mkdir(parents=True, exist_ok=True)
    manifests = {}
    for profile in profiles:
        manifests[profile] = dict(schema="chagok-bora-day-cues/v2", version=c.VERSION,
                                  profile=profile, language=profile,
                                  translation_for="en" if profile in ("en", "ko_en") else "ja",
                                  corpus_sha256=plan["corpus_sha256"],
                                  sentences_sha256=plan["sentences_sha256"],
                                  sample_rate=c.RATE, channels=1, bitrate_kbps=48,
                                  gap_ms=650, gap_samples=c.GAP, days_expected=c.DAYS,
                                  levels_per_day=c.LEVELS, source_slots=list(c.SLOTS[profile]),
                                  order=[c.SLOT_LANG[slot] for slot in c.SLOTS[profile]],
                                  complete=False, tracks=[])
    for day in range(day_start, day_end + 1):
        rows = [table[(day, level)] for level in range(1, c.LEVELS + 1)]
        cache = {}
        for profile in profiles:
            track = assemble_day(rows, jobs, clips_dir, output, profile, cache, clip_reader=clip_reader)
            manifest = manifests[profile]
            manifest["tracks"].append(track)
            c.write_json(output / f"chagok-bora-{profile}-cues.json", manifest)
            print(json.dumps(dict(status="day_assembled", profile=profile, day=day,
                                  bytes=track["bytes"], seconds=track["seconds"])), flush=True)
    for profile, manifest in manifests.items():
        manifest.update(complete=[track["day"] for track in manifest["tracks"]] == list(range(1, c.DAYS + 1)),
                        days_ready=len(manifest["tracks"]),
                        total_audio_bytes=sum(track["bytes"] for track in manifest["tracks"]),
                        total_audio_seconds=sum(track["seconds"] for track in manifest["tracks"]))
        c.write_json(output / f"chagok-bora-{profile}-cues.json", manifest)
    return dict(status="assembly_complete" if all(m["complete"] for m in manifests.values())
                else "selected_days_assembled", profiles=list(profiles),
                day_tracks=sum(len(m["tracks"]) for m in manifests.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data-dir", "clips-dir", "output-dir"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--profiles", default=",".join(c.PROFILES))
    parser.add_argument("--day-start", type=int, default=1)
    parser.add_argument("--day-end", type=int, default=c.DAYS)
    args = parser.parse_args()
    print(json.dumps(run(args.data_dir, args.clips_dir, args.output_dir,
                         args.profiles.split(","), args.day_start, args.day_end)), flush=True)


if __name__ == "__main__":
    main()
