"""Build the site's compact v2 index from verified, local prepared release assets.

This command does not publish or approve spoken QA. It carries the prepared
summary's explicit QA state through to the index. Every archive/member hash and
byte range is checked; optional FFprobe repeats the assembly-time codec check.
"""
from __future__ import annotations

import argparse
import copy
import importlib
import json
from pathlib import Path
import stat
import struct
import tempfile
import zipfile

c = importlib.import_module("bake-common")
from finalize_release import (COMMIT, MAX_BUNDLE, close_number, download_url,
                              file_hash, inspect_stored_zip, probe_audio)

REPOSITORY = "quddnr0107-lgtm/korean-voice"
SUMMARY = "chagok-bora-release-summary.json"
MAX_AUDIO = 8 * 1024 * 1024  # Same bound enforced by bora-v2-router.mjs.
MAX_CUES = 64 * 1024 * 1024
MAX_SAMPLES = c.RATE * 900
QA_COUNTS = ("asr_exact", "reviewed_equivalent", "reviewed_uncertain")


def integer(value, minimum=0, maximum=2**53 - 1):
    return type(value) is int and minimum <= value <= maximum


def fields(value, expected, code):
    c.require(isinstance(value, dict), code)
    for key, wanted in expected.items():
        actual = value.get(key)
        c.require(actual == wanted and (type(wanted) not in (bool, int)
                  or type(actual) is type(wanted)), code + ":" + key)


def parse_json(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            c.require(key not in value, "duplicate_json_key:" + key)
            value[key] = item
        return value

    def constant(value):
        raise ValueError("nonfinite_json_number:" + value)

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def read_json(path, limit=MAX_CUES):
    raw = c.regular(Path(path), limit).read_bytes()
    return raw, parse_json(raw)


def validate_qa(qa, unique_clips):
    c.require(isinstance(qa, dict) and type(qa.get("publication_allowed")) is bool,
              "spoken_qa_explicit_boolean_required")
    c.require(all(integer(qa.get(key), 0, unique_clips) for key in
                  ("checked_clips", *QA_COUNTS)), "spoken_qa_counts_invalid")
    if qa["publication_allowed"]:
        expected_status = ("reviewed_with_uncertainty" if qa["reviewed_uncertain"]
                           else "review_complete")
        c.require(qa.get("status") == expected_status
                  and qa["checked_clips"] == unique_clips
                  and sum(qa[key] for key in QA_COUNTS) == unique_clips
                  and all(isinstance(qa.get(key), str) and c.HASH.fullmatch(qa[key])
                          for key in ("report_sha256", "clip_inventory_sha256")),
                  "spoken_qa_approved_summary_inconsistent")
    else:
        c.require(qa.get("status") == "pending" and qa["checked_clips"] == 0
                  and all(qa[key] == 0 for key in QA_COUNTS),
                  "spoken_qa_pending_summary_inconsistent")


def validate_typed_repair_metadata(overlay, jobs):
    """Check explicit variant identity without changing legacy seed semantics.

    Payload, source-artifact and explicit-decision validation happens when the
    final assembler loads the overlay. The index independently binds the full
    recipe and instruction retained in its release summary.
    """
    repairs = importlib.import_module("repair-common")
    support = repairs.typed_support()
    c.require(c.sha(Path(support.x.__file__).read_bytes()) == support.CLARITY_SCRIPT_SHA,
              "release_clarity_code_pin")
    entries = overlay["entries"]
    kinds = {row.get("variant_kind") for row in entries}
    c.require(kinds and kinds <= {"seed", "clarity"}
              and overlay.get("variant_kinds") == sorted(kinds)
              and overlay.get("overlay_kind") in ("clarity", "union")
              and (overlay["overlay_kind"] != "clarity" or kinds == {"clarity"})
              and overlay.get("clarity_request_sha256") == support.CLARITY_REQUEST_SHA
              and overlay.get("clarity_script_sha256") == support.CLARITY_SCRIPT_SHA,
              "release_typed_repair_contract")
    for row in entries:
        job = jobs[row["id"]]
        seed = row.get("seed")
        c.require(type(seed) is int and 0 < seed < 2 ** 31, "release_typed_repair_seed")
        if row["variant_kind"] == "seed":
            expected = repairs.recipe(job, seed)
        else:
            c.require(row.get("clarity_request_sha256") == support.CLARITY_REQUEST_SHA
                      and row.get("clarity_script_sha256") == support.CLARITY_SCRIPT_SHA,
                      "release_clarity_repair_pin")
            expected = support.x.variant(job, seed)["recipe"]
        digest = repairs.renderer.digest(expected)
        c.require(row.get("source_sha256") == repairs.renderer.source_hash(job)
                  and row.get("recipe") == expected and row.get("recipe_sha256") == digest
                  and row.get("instruction_sha256") == c.sha(expected["instruct"].encode())
                  and row.get("variant_id") == repairs.renderer.digest(dict(
                      id=job["id"], source_sha256=repairs.renderer.source_hash(job), recipe_sha256=digest)),
                  "release_typed_repair_recipe_identity")


def validate_summary(summary, plan, jobs, source_commit):
    fields(summary, dict(schema="chagok-bora-final-release/v2", complete=True,
                         version=c.VERSION, repository=REPOSITORY, tag=c.VERSION,
                         corpus_sha256=plan["corpus_sha256"],
                         sentences_sha256=plan["sentences_sha256"],
                         reviewed_input_sha256=plan["reviewed_input_sha256"],
                         unique_source_clips=len(jobs),
                         source_commit=source_commit,
                         source_commit_url=f"https://github.com/{REPOSITORY}/commit/{source_commit}",
                         speaker="Sohee", bitrate_kbps=48, channels=1, sample_rate=c.RATE,
                         gap_ms=650, total_days_per_profile=c.DAYS,
                         total_day_tracks=c.DAYS * len(c.PROFILES), expected_release_asset_count=9),
           "release_summary_contract")
    repair_fields = {"planned_reused_source_clips", "planned_new_source_clips",
                     "repaired_source_clips", "repair_overlay_sha256", "repair_overlay"}
    if repair_fields & set(summary):
        c.require(repair_fields <= set(summary), "release_repair_provenance_incomplete")
        fields(summary, dict(planned_reused_source_clips=plan["reuse_candidates"],
                             planned_new_source_clips=plan["new_clips"]), "release_repair_plan_mismatch")
        reused, new, repaired = (summary.get(key) for key in
                                ("reused_source_clips", "new_source_clips", "repaired_source_clips"))
        c.require(integer(reused, 0, plan["reuse_candidates"])
                  and integer(new, plan["new_clips"], len(jobs))
                  and integer(repaired, 1, len(jobs)) and reused + new == len(jobs)
                  and 0 <= plan["reuse_candidates"] - reused <= repaired,
                  "release_repair_actual_counts")
        overlay = summary["repair_overlay"]
        c.require(isinstance(overlay, dict)
                  and overlay.get("schema") in ("chagok-bora-approved-repairs/v1", "chagok-bora-approved-repairs/v2")
                  and overlay.get("status") == "approved" and overlay.get("automatic_approval") is False
                  and overlay.get("version") == c.VERSION
                  and overlay.get("corpus_sha256") == plan["corpus_sha256"]
                  and overlay.get("renderer_sha256") == c.BASE_RENDERER_SHA
                  and c.HASH.fullmatch(summary["repair_overlay_sha256"] or "")
                  and c.sha(c.encoded(overlay)) == summary["repair_overlay_sha256"],
                  "release_repair_overlay_mismatch")
        entries = overlay.get("entries")
        c.require(isinstance(entries, list) and len(entries) == repaired
                  and all(isinstance(row, dict) and row.get("id") in jobs for row in entries)
                  and len({row["id"] for row in entries}) == repaired,
                  "release_repair_overlay_coverage")
        if overlay["schema"] == "chagok-bora-approved-repairs/v2":
            validate_typed_repair_metadata(overlay, jobs)
    else:
        fields(summary, dict(reused_source_clips=plan["reuse_candidates"],
                             new_source_clips=plan["new_clips"]), "release_summary_contract")
    c.require(isinstance(summary.get("asset_anchor"), str)
              and COMMIT.fullmatch(summary["asset_anchor"]), "release_anchor_invalid")
    c.require(isinstance(summary.get("profiles"), dict)
              and set(summary["profiles"]) == set(c.PROFILES), "release_profile_coverage")
    validate_qa(summary.get("spoken_qa"), len(jobs))
    fields(summary.get("summary_asset"), dict(file=SUMMARY,
           download_url=download_url(REPOSITORY, c.VERSION, SUMMARY)), "summary_asset_contract")


def validate_assets(directory, summary):
    names = {f"chagok-bora-{p}-{suffix}" for p in c.PROFILES
             for suffix in ("365days-48k.zip", "cues.json")}
    assets = summary.get("assets")
    c.require(isinstance(assets, list) and len(assets) == 8
              and all(isinstance(a, dict) and isinstance(a.get("file"), str) for a in assets),
              "release_asset_list_invalid")
    by_name = {asset["file"]: asset for asset in assets}
    c.require(len(by_name) == 8 and set(by_name) == names, "release_asset_coverage")
    c.require(directory.is_dir() and not directory.is_symlink()
              and {p.name for p in directory.iterdir()} == names | {SUMMARY},
              "release_directory_must_contain_exactly_nine_assets")
    for name, asset in by_name.items():
        limit = MAX_BUNDLE if name.endswith(".zip") else MAX_CUES
        path = c.regular(directory / name, limit)
        c.require(integer(asset.get("bytes"), 1, limit)
                  and asset["bytes"] == path.stat().st_size
                  and isinstance(asset.get("sha256"), str)
                  and c.HASH.fullmatch(asset["sha256"])
                  and file_hash(path) == asset["sha256"], "prepared_asset_hash_or_bytes:" + name)
        fields(asset, dict(download_url=download_url(REPOSITORY, c.VERSION, name)),
               "release_asset_url")
        if name.endswith(".zip"):
            fields(asset, dict(compression="ZIP_STORED"), "bundle_compression")
    return by_name


def validate_profile_sources(manifest, profile, plan, table):
    slots = c.SLOTS[profile]
    fields(manifest, dict(schema="chagok-bora-day-cues-zip/v2",
                         original_manifest_schema="chagok-bora-day-cues/v2",
                         version=c.VERSION, profile=profile, language=profile, complete=True,
                         translation_for="en" if profile in ("en", "ko_en") else "ja",
                         corpus_sha256=plan["corpus_sha256"], sentences_sha256=plan["sentences_sha256"],
                         sample_rate=c.RATE, channels=1, bitrate_kbps=48, gap_ms=650,
                         gap_samples=c.GAP, days_expected=c.DAYS, days_ready=c.DAYS,
                         levels_per_day=c.LEVELS, source_slots=list(slots),
                         order=[c.SLOT_LANG[s] for s in slots]), "profile_manifest_contract")
    tracks = manifest.get("tracks")
    c.require(isinstance(tracks, list) and len(tracks) == c.DAYS
              and all(isinstance(t, dict) and type(t.get("day")) is int for t in tracks)
              and [t["day"] for t in tracks] == list(range(1, c.DAYS + 1)),
              "daily_coverage_incomplete")
    total_bytes, total_seconds = 0, 0.0
    for track in tracks:
        day = track["day"]
        fields(track, dict(profile=profile, language=profile,
                           translation_for=manifest["translation_for"],
                           file=f"chagok-bora-{profile}-day-{day:03d}.mp3",
                           sample_rate=c.RATE, channels=1, bitrate_kbps=48),
               "track_profile_or_format_mismatch")
        c.require(integer(track.get("bytes"), 500, MAX_AUDIO)
                  and integer(track.get("samples"), 1, MAX_SAMPLES)
                  and isinstance(track.get("sha256"), str)
                  and c.HASH.fullmatch(track["sha256"]), "track_size_or_hash_contract")
        segments, levels = track.get("segments"), track.get("levels")
        c.require(isinstance(segments, list) and len(segments) == c.LEVELS * len(slots)
                  and isinstance(levels, list) and len(levels) == c.LEVELS,
                  "segment_coverage_invalid")
        cursor = 0
        for level in range(1, c.LEVELS + 1):
            row, start = table[(day, level)], cursor
            positions = list(range((level - 1) * len(slots), level * len(slots)))
            first_duration = None
            for position, slot in enumerate(slots):
                cue = segments[positions[position]]
                fields(cue, dict(day=day, level=level, position_in_level=position,
                                 source_slot=slot, language=c.SLOT_LANG[slot], text=row[slot],
                                 clip_id=row["synthesis_key"][slot], start_sample=cursor),
                       "segment_source_or_start_mismatch")
                end = cue.get("end_sample")
                c.require(integer(end, cursor + 1, MAX_SAMPLES)
                          and close_number(cue.get("start"), cursor / c.RATE)
                          and close_number(cue.get("end"), end / c.RATE), "segment_timeline_mismatch")
                if position == 0:
                    first_duration = end - cursor
                if position == 2:
                    c.require(end - cursor == first_duration, "repeated_source_duration_mismatch")
                cursor = end + c.GAP
            level_cue = levels[level - 1]
            fields(level_cue, dict(level=level, segments=positions,
                                   start_sample=start, end_sample=cursor), "level_timeline_mismatch")
            c.require(close_number(level_cue.get("start"), start / c.RATE)
                      and close_number(level_cue.get("end"), cursor / c.RATE), "level_seconds_mismatch")
        c.require(track["samples"] == cursor and close_number(track.get("seconds"), cursor / c.RATE),
                  "track_duration_mismatch")
        total_bytes += track["bytes"]
        total_seconds += track["seconds"]
    fields(manifest, dict(total_audio_bytes=total_bytes), "profile_bytes_mismatch")
    c.require(close_number(manifest.get("total_audio_seconds"), total_seconds), "profile_seconds_mismatch")


def verified_bundle(path, manifest, summary, *, probe=None):
    """Return compact day rows after checking ZIP headers, bytes and cue parity."""
    tracks = manifest["tracks"]
    cue_name = f"chagok-bora-{manifest['profile']}-cues.json"
    expected_names = [track["file"] for track in tracks] + [cue_name, "README-ko.txt"]
    size = path.stat().st_size
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        c.require([i.filename for i in infos] == expected_names and not archive.comment,
                  "zip_exact_member_coverage")
        for info in infos:
            limit = MAX_CUES if info.filename == cue_name else 65536 if info.filename == "README-ko.txt" else MAX_AUDIO
            c.require(info.compress_type == zipfile.ZIP_STORED and info.flag_bits & 9 == 0
                      and not info.is_dir() and stat.S_ISREG(info.external_attr >> 16)
                      and 0 < info.file_size <= limit and info.compress_size == info.file_size
                      and info.extract_version <= 20, "zip_member_contract")
    # The pinned helper checks every actual local header, CRC32 and SHA256.
    offsets = inspect_stored_zip(path)
    compact = []
    with zipfile.ZipFile(path) as archive, path.open("rb") as raw:
        cursor = 0
        for info in archive.infolist():
            member = offsets[info.filename]
            c.require(info.header_offset == cursor and integer(member["data_offset"], cursor + 30, size)
                      and member["data_offset"] + member["bytes"] <= size,
                      "zip_member_ranges_overlap_or_gap")
            cursor = member["data_offset"] + member["bytes"]
        raw.seek(-22, 2)
        footer = raw.read(22)
        signature, disk, start_disk, disk_count, count, cd_size, cd_offset, comment = struct.unpack("<IHHHHIIH", footer)
        c.require(signature == 0x06054B50 and disk == start_disk == comment == 0
                  and disk_count == count == len(expected_names) and cd_offset == cursor
                  and cd_offset + cd_size + 22 == size, "zip_end_directory_contract")
        for track in tracks:
            member = offsets[track["file"]]
            c.require(track.get("zip") == member, "declared_zip_offset_or_integrity_mismatch")
            c.require(member["bytes"] == track["bytes"] and member["sha256"] == track["sha256"],
                      "zip_track_payload_mismatch")
            # Explicitly bind the precise HTTP range that the Worker will use.
            raw.seek(member["data_offset"])
            payload = raw.read(track["bytes"])
            c.require(len(payload) == track["bytes"] and c.sha(payload) == track["sha256"],
                      "zip_range_payload_mismatch")
            if probe is not None:
                with tempfile.TemporaryDirectory(prefix="chagok-index-codec-") as name:
                    audio = Path(name) / track["file"]
                    audio.write_bytes(payload)
                    probe(audio)
            compact.append([track["bytes"], track["sha256"], track["samples"],
                            member["data_offset"], [cue["end_sample"] for cue in track["segments"]]])
        internal = parse_json(archive.read(cue_name))
        expected = copy.deepcopy(manifest)
        expected["schema"] = expected.pop("original_manifest_schema")
        for field in ("source_commit", "asset_anchor", "bundle"):
            expected.pop(field)
        for track in expected["tracks"]:
            track.pop("zip")
        c.require(internal == expected, "internal_external_cue_mismatch")
        readme = archive.read("README-ko.txt").decode("utf-8")
        commit_line = f"실제 제작 소스: {summary['source_commit_url']}"
        anchor_line = f"음원 자산 연결 기준 커밋: {summary['asset_anchor']}"
        c.require(readme.splitlines().count(commit_line) == 1
                  and readme.splitlines().count(anchor_line) == 1, "zip_readme_provenance_mismatch")
    return compact


def build_index(data_dir, release_dir, source_commit, *, probe=None):
    c.require(isinstance(source_commit, str) and COMMIT.fullmatch(source_commit),
              "expected_full_source_commit_required")
    _, plan, jobs, _, table = c.verify_plan(data_dir)
    fields(plan, dict(days=c.DAYS, levels_per_day=c.LEVELS, daily_tracks=1460), "index_plan_contract")
    c.require(isinstance(plan.get("reviewed_input_sha256"), str)
              and c.HASH.fullmatch(plan["reviewed_input_sha256"]), "reviewed_input_sha_invalid")
    directory = Path(release_dir)
    _, summary = read_json(directory / SUMMARY)
    validate_summary(summary, plan, jobs, source_commit)
    assets = validate_assets(directory, summary)
    profiles, total_bytes, total_seconds = {}, 0, 0.0
    for profile in c.PROFILES:
        cue_name, bundle_name = f"chagok-bora-{profile}-cues.json", f"chagok-bora-{profile}-365days-48k.zip"
        _, manifest = read_json(directory / cue_name)
        fields(manifest, dict(source_commit=source_commit, asset_anchor=summary["asset_anchor"],
                              bundle=assets[bundle_name]), "cue_release_provenance_mismatch")
        if "repair_overlay_sha256" in summary:
            fields(manifest, dict(repair_overlay_sha256=summary["repair_overlay_sha256"],
                                  repaired_source_clips=summary["repaired_source_clips"]),
                   "cue_repair_provenance_mismatch")
        else:
            c.require("repair_overlay_sha256" not in manifest and "repaired_source_clips" not in manifest,
                      "unexpected_cue_repair_provenance")
        validate_profile_sources(manifest, profile, plan, table)
        profile_summary = summary["profiles"][profile]
        fields(profile_summary, dict(days=c.DAYS, levels_per_day=c.LEVELS,
                                     segments_per_day=c.LEVELS * len(c.SLOTS[profile]),
                                     audio_bytes=manifest["total_audio_bytes"],
                                     bundle=bundle_name, cues=cue_name), "summary_profile_mismatch")
        c.require(close_number(profile_summary.get("audio_seconds"), manifest["total_audio_seconds"]),
                  "summary_profile_seconds_mismatch")
        days = verified_bundle(directory / bundle_name, manifest, summary, probe=probe)
        profiles[profile] = dict(bytes=assets[bundle_name]["bytes"], days=days)
        total_bytes += manifest["total_audio_bytes"]
        total_seconds += manifest["total_audio_seconds"]
    fields(summary, dict(total_audio_bytes=total_bytes), "release_total_bytes_mismatch")
    c.require(close_number(summary.get("total_audio_seconds"), total_seconds), "release_total_seconds_mismatch")
    return dict(schema="chagok-bora-site-index/v2", version=c.VERSION,
                corpus_sha256=plan["corpus_sha256"], sentences_sha256=plan["sentences_sha256"],
                total_day_tracks=1460, source_commit=source_commit,
                publication_allowed=summary["spoken_qa"]["publication_allowed"],
                spoken_qa_status=summary["spoken_qa"]["status"], profiles=profiles)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--release-dir", type=Path, required=True)
    parser.add_argument("--source-commit", required=True, help="Expected exact 40-character prepare-job source SHA")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--probe-audio", action="store_true", help="Also repeat FFprobe codec checks for all 1,460 MP3s")
    args = parser.parse_args()
    output = args.output.resolve()
    c.require(not args.output.is_symlink() and not output.is_relative_to(args.release_dir.resolve())
              and not output.is_relative_to(args.data_dir.resolve()), "index_output_must_be_separate")
    index = build_index(args.data_dir, args.release_dir, args.source_commit,
                        probe=probe_audio if args.probe_audio else None)
    digest = c.write_json(args.output, index)
    print(json.dumps(dict(output=str(args.output), index_sha256=digest,
                          release_summary_sha256=file_hash(args.release_dir / SUMMARY),
                          total_day_tracks=index["total_day_tracks"], source_commit=index["source_commit"],
                          publication_allowed=index["publication_allowed"], spoken_qa_status=index["spoken_qa_status"],
                          codec_probe_performed=args.probe_audio), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
