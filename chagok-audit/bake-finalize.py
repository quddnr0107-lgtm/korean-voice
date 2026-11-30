"""Verify 1,460 v2 day tracks and create four stored ZIPs plus cues and summary.

Publication requires a complete, audio-hash-bound spoken QA report. Preparing
files alone never mutates a GitHub release. No voice or audio reencoding occurs.
"""
from __future__ import annotations
import argparse
import copy
import importlib
import json
from pathlib import Path
import re
import tempfile
import zipfile

c = importlib.import_module("bake-common")
from finalize_release import (file_hash, close_number, probe_audio, inspect_stored_zip,
                              download_url, same_remote, MAX_BUNDLE, MAX_TRACK, COMMIT)
from publish_batches import GitHub

SUMMARY = "chagok-bora-release-summary.json"
LABELS = {"en": "영어 → 영어 문장의 한국어 뜻 → 영어", "ja": "일본어 → 일본어 문장의 한국어 뜻 → 일본어",
          "ko_en": "영어 문장의 한국어 뜻", "ko_ja": "일본어 문장의 한국어 뜻"}


def validate_profile(manifest, profile, plan, table, directory, *, expected_days=c.DAYS, probe=probe_audio):
    slots = c.SLOTS[profile]
    expected = dict(schema="chagok-bora-day-cues/v2", version=c.VERSION,
                    profile=profile, language=profile, complete=True,
                    translation_for="en" if profile in ("en", "ko_en") else "ja",
                    corpus_sha256=plan["corpus_sha256"], sentences_sha256=plan["sentences_sha256"],
                    sample_rate=c.RATE, channels=1, bitrate_kbps=48, gap_ms=650, gap_samples=c.GAP,
                    days_expected=expected_days, days_ready=expected_days, levels_per_day=c.LEVELS,
                    source_slots=list(slots), order=[c.SLOT_LANG[slot] for slot in slots])
    c.require(all(manifest.get(key) == value for key, value in expected.items()), "profile_manifest_contract")
    tracks = manifest.get("tracks")
    c.require(isinstance(tracks, list) and len(tracks) == expected_days
              and [track.get("day") for track in tracks] == list(range(1, expected_days + 1)),
              "daily_coverage_incomplete")
    total_bytes, total_seconds = 0, 0.0
    for track in tracks:
        day = track["day"]
        filename = f"chagok-bora-{profile}-day-{day:03d}.mp3"
        c.require(track.get("profile") == profile and track.get("language") == profile
                  and track.get("translation_for") == expected["translation_for"]
                  and track.get("file") == filename and track.get("sample_rate") == c.RATE
                  and track.get("channels") == 1 and track.get("bitrate_kbps") == 48,
                  "track_profile_or_format_mismatch")
        segments, levels = track.get("segments"), track.get("levels")
        c.require(isinstance(segments, list) and len(segments) == c.LEVELS * len(slots)
                  and isinstance(levels, list) and len(levels) == c.LEVELS, "segment_coverage_invalid")
        cursor = 0
        for level in range(1, c.LEVELS + 1):
            row, start = table[(day, level)], cursor
            positions = list(range((level - 1) * len(slots), level * len(slots)))
            first_duration = None
            for position, slot in enumerate(slots):
                cue = segments[positions[position]]
                c.require(cue.get("day") == day and cue.get("level") == level
                          and cue.get("position_in_level") == position and cue.get("source_slot") == slot
                          and cue.get("language") == c.SLOT_LANG[slot] and cue.get("text") == row[slot]
                          and cue.get("clip_id") == row["synthesis_key"][slot], "segment_source_mismatch")
                end = cue.get("end_sample")
                c.require(type(end) is int and end > cursor and cue.get("start_sample") == cursor
                          and close_number(cue.get("start"), cursor / c.RATE)
                          and close_number(cue.get("end"), end / c.RATE), "segment_timeline_mismatch")
                if position == 0:
                    first_duration = end - cursor
                if position == 2:
                    c.require(end - cursor == first_duration, "repeated_source_duration_mismatch")
                cursor = end + c.GAP
            cue = levels[level - 1]
            c.require(cue.get("level") == level and cue.get("segments") == positions
                      and cue.get("start_sample") == start and cue.get("end_sample") == cursor
                      and close_number(cue.get("start"), start / c.RATE)
                      and close_number(cue.get("end"), cursor / c.RATE), "level_timeline_mismatch")
        c.require(track.get("samples") == cursor and close_number(track.get("seconds"), cursor / c.RATE),
                  "track_duration_mismatch")
        path = c.regular(Path(directory) / filename, MAX_TRACK)
        c.require(type(track.get("bytes")) is int and path.stat().st_size == track["bytes"]
                  and c.HASH.fullmatch(track.get("sha256", "")) and file_hash(path) == track["sha256"],
                  "track_hash_or_bytes_mismatch")
        probe(path)
        total_bytes += track["bytes"]
        total_seconds += track["seconds"]
    c.require(manifest.get("total_audio_bytes") == total_bytes
              and close_number(manifest.get("total_audio_seconds"), total_seconds), "profile_totals_mismatch")
    return manifest


def qa_summary(qa_path, inventory_path, plan, jobs):
    if qa_path is None:
        c.require(inventory_path is None, "qa_and_inventory_required_together")
        return dict(status="pending", publication_allowed=False, checked_clips=0,
                    asr_exact=0, reviewed_equivalent=0, reviewed_uncertain=0)
    c.require(inventory_path is not None, "qa_inventory_required")
    inventory_raw, inventory = c.read_json(inventory_path)
    raw, report = c.read_json(qa_path)
    c.require(inventory.get("schema") == "chagok-bora-v2-restored/v1"
              and inventory.get("complete") is True and inventory.get("corpus_sha256") == plan["corpus_sha256"],
              "qa_inventory_contract")
    clips = inventory.get("clips", [])
    expected = {clip["id"]: clip["mp3_sha256"] for clip in clips}
    c.require(len(clips) == len(expected) == len(jobs) and set(expected) == set(jobs)
              and all(c.HASH.fullmatch(value or "") for value in expected.values()), "qa_inventory_coverage")
    c.require(report.get("schema") == "chagok-bora-spoken-qa/v1" and report.get("complete") is True
              and report.get("publication_allowed") is True
              and report.get("corpus_sha256") == plan["corpus_sha256"], "spoken_qa_not_approved")
    rows = report.get("results", [])
    c.require(isinstance(rows, list) and len(rows) == len(jobs), "spoken_qa_coverage_incomplete")
    counts = dict(asr_exact=0, reviewed_equivalent=0, reviewed_uncertain=0)
    seen = set()
    for row in rows:
        ident, status = row.get("id"), row.get("status")
        c.require(ident in expected and ident not in seen and row.get("mp3_sha256") == expected[ident],
                  "spoken_qa_audio_mismatch")
        c.require(status in counts, "spoken_qa_unresolved_or_mismatched")
        if status != "asr_exact":
            c.require(isinstance(row.get("reason"), str) and bool(row["reason"].strip()),
                      "spoken_qa_review_reason_missing")
        seen.add(ident)
        counts[status] += 1
    return dict(status="reviewed_with_uncertainty" if counts["reviewed_uncertain"] else "review_complete",
                publication_allowed=True, checked_clips=len(rows), **counts,
                report_sha256=c.sha(raw), clip_inventory_sha256=c.sha(inventory_raw),
                note="reviewed_uncertain is reported separately and is not an ASR pass")


def zip_info(name):
    info = zipfile.ZipInfo(name, (2026, 11, 30, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    return info


def make_bundle(manifest, cue_raw, input_dir, output_dir, repo, anchor, source_commit):
    profile = manifest["profile"]
    name, cue_name = f"chagok-bora-{profile}-365days-48k.zip", f"chagok-bora-{profile}-cues.json"
    target = Path(output_dir) / name
    c.require(not target.is_symlink(), "bundle_output_symlink")
    readme = (f"차곡차곡 365 · 김보라 음성 · 교정판 v2\n{LABELS[profile]}\n"
              "365일 · 하루 12단계 · MP3 48kbps · 모노 · 24kHz\n"
              "각 외국어에 맞는 한국어 뜻을 사용합니다. 문장 사이 쉼은 0.65초입니다.\n"
              "목소리·음높이·재생속도 변조 없이 제작했습니다.\n"
              f"실제 제작 소스: https://github.com/{repo}/commit/{source_commit}\n"
              f"음원 자산 연결 기준 커밋: {anchor}\n").encode()
    with tempfile.NamedTemporaryFile(dir=output_dir, prefix=".bundle-", suffix=".zip", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED, allowZip64=False) as archive:
            for track in manifest["tracks"]:
                raw = c.regular(Path(input_dir) / track["file"], MAX_TRACK).read_bytes()
                c.require(len(raw) == track["bytes"] and c.sha(raw) == track["sha256"], "track_changed_during_packaging")
                archive.writestr(zip_info(track["file"]), raw)
            archive.writestr(zip_info(cue_name), cue_raw)
            archive.writestr(zip_info("README-ko.txt"), readme)
        offsets = inspect_stored_zip(temporary)
        c.require(len(offsets) == len(manifest["tracks"]) + 2, "bundle_member_count")
        for track in manifest["tracks"]:
            c.require(offsets[track["file"]]["bytes"] == track["bytes"]
                      and offsets[track["file"]]["sha256"] == track["sha256"], "bundle_member_hash")
        c.require(0 < temporary.stat().st_size <= MAX_BUNDLE, "bundle_too_large")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    bundle = dict(file=name, bytes=target.stat().st_size, sha256=file_hash(target),
                  compression="ZIP_STORED", download_url=download_url(repo, c.VERSION, name))
    external = copy.deepcopy(manifest)
    external.update(schema="chagok-bora-day-cues-zip/v2", original_manifest_schema=manifest["schema"],
                    source_commit=source_commit, asset_anchor=anchor, bundle=bundle)
    for track in external["tracks"]:
        track["zip"] = offsets[track["file"]]
    c.write_json(Path(output_dir) / cue_name, external)
    cue_path = Path(output_dir) / cue_name
    cue_asset = dict(file=cue_name, bytes=cue_path.stat().st_size, sha256=file_hash(cue_path),
                     download_url=download_url(repo, c.VERSION, cue_name))
    return bundle, cue_asset


def prepare(data_dir, input_dir, output_dir, repo, anchor, source_commit, qa_path=None, inventory_path=None):
    c.require(COMMIT.fullmatch(anchor or "") and COMMIT.fullmatch(source_commit or ""), "full_commit_sha_required")
    c.require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo), "repository_invalid")
    _, plan, jobs, _, table = c.verify_plan(data_dir)
    qa = qa_summary(qa_path, inventory_path, plan, jobs)
    input_dir, output_dir = Path(input_dir), Path(output_dir)
    c.require(input_dir.resolve() != output_dir.resolve() and not output_dir.is_symlink(), "separate_output_directory_required")
    verified = {}
    for profile in c.PROFILES:
        raw = c.regular(input_dir / f"chagok-bora-{profile}-cues.json", MAX_TRACK).read_bytes()
        verified[profile] = validate_profile(json.loads(raw), profile, plan, table, input_dir), raw
    output_dir.mkdir(parents=True, exist_ok=True)
    assets, profiles = [], {}
    for profile in c.PROFILES:
        manifest, raw = verified[profile]
        bundle, cue = make_bundle(manifest, raw, input_dir, output_dir, repo, anchor, source_commit)
        assets.extend((bundle, cue))
        profiles[profile] = dict(days=c.DAYS, levels_per_day=c.LEVELS,
                                 segments_per_day=c.LEVELS * len(c.SLOTS[profile]),
                                 audio_bytes=manifest["total_audio_bytes"],
                                 audio_seconds=manifest["total_audio_seconds"],
                                 bundle=bundle["file"], cues=cue["file"], label=LABELS[profile])
    summary = dict(schema="chagok-bora-final-release/v2", complete=True, version=c.VERSION,
                   repository=repo, tag=c.VERSION, corpus_sha256=plan["corpus_sha256"],
                   sentences_sha256=plan["sentences_sha256"], reviewed_input_sha256=plan["reviewed_input_sha256"],
                   unique_source_clips=len(jobs), reused_source_clips=plan["reuse_candidates"],
                   new_source_clips=plan["new_clips"], spoken_qa=qa,
                   source_commit=source_commit, source_commit_url=f"https://github.com/{repo}/commit/{source_commit}",
                   asset_anchor=anchor, asset_anchor_purpose="audio release tag anchor only",
                   voice="김보라", speaker="Sohee", bitrate_kbps=48, channels=1,
                   sample_rate=c.RATE, gap_ms=650, total_days_per_profile=c.DAYS,
                   total_day_tracks=1460, total_audio_seconds=sum(x["audio_seconds"] for x in profiles.values()),
                   total_audio_bytes=sum(x["audio_bytes"] for x in profiles.values()),
                   profiles=profiles, assets=assets, expected_release_asset_count=9,
                   summary_asset=dict(file=SUMMARY, download_url=download_url(repo, c.VERSION, SUMMARY)))
    c.write_json(output_dir / SUMMARY, summary)
    path = output_dir / SUMMARY
    all_assets = assets + [dict(file=SUMMARY, bytes=path.stat().st_size, sha256=file_hash(path),
                                download_url=download_url(repo, c.VERSION, SUMMARY))]
    c.require(len(all_assets) == len({a["file"] for a in all_assets}) == 9, "final_asset_count")
    return summary, all_assets


def publish(output_dir, summary, assets):
    c.require(summary.get("schema") == "chagok-bora-final-release/v2" and summary.get("complete") is True
              and summary.get("total_day_tracks") == 1460 and set(summary.get("profiles", {})) == set(c.PROFILES)
              and summary.get("spoken_qa", {}).get("publication_allowed") is True
              and summary["spoken_qa"]["checked_clips"] == summary["unique_source_clips"]
              and len(assets) == 9, "publication_coverage_or_qa_not_complete")
    for asset in assets:
        path = c.regular(Path(output_dir) / asset["file"], MAX_BUNDLE)
        c.require(path.stat().st_size == asset["bytes"] and file_hash(path) == asset["sha256"], "prepared_asset_changed")
    api = GitHub(summary["repository"])
    for commit in {summary["asset_anchor"], summary["source_commit"]}:
        c.require(api.request("GET", f"/repos/{api.repo}/commits/{commit}").get("sha") == commit, "source_commit_missing")
    release = api.create(c.VERSION, summary["asset_anchor"])
    c.require(release.get("tag_name") == c.VERSION and release.get("target_commitish") == summary["asset_anchor"], "release_anchor_conflict")
    release_id = int(release["id"])
    names = {asset["file"] for asset in assets}
    existing = api.assets(release_id)
    c.require(len({asset["name"] for asset in existing}) == len(existing)
              and {asset["name"] for asset in existing} <= names, "unexpected_release_assets")
    by_name = {asset["name"]: asset for asset in existing}
    for asset in assets:
        if asset["file"] in by_name:
            same_remote(api, by_name[asset["file"]], asset)
        else:
            raw = c.regular(Path(output_dir) / asset["file"], MAX_BUNDLE).read_bytes()
            c.require(len(raw) == asset["bytes"] and c.sha(raw) == asset["sha256"], "asset_changed_before_upload")
            same_remote(api, api.upload(release_id, asset["file"], raw), asset)
    final = api.assets(release_id)
    c.require(len(final) == 9 and {asset["name"] for asset in final} == names, "final_release_assets_incomplete")
    by_name = {asset["name"]: asset for asset in final}
    for asset in assets:
        same_remote(api, by_name[asset["file"]], asset)
    qa = summary["spoken_qa"]
    body = ("차곡차곡 365 김보라 교정판 v2입니다.\n\n"
            "영어·일본어·영어용 한국어 뜻·일본어용 한국어 뜻, 각각 365일 총 1,460개 음원입니다. "
            "MP3 48kbps / 모노 / 24kHz / 문장 사이 650ms입니다.\n\n"
            f"기존 음원 {summary['reused_source_clips']}개를 정확한 원문과 음원 해시로 재사용하고 "
            f"새 문장 {summary['new_source_clips']}개를 제작했습니다.\n\n"
            f"발화 검사: ASR 일치 {qa['asr_exact']}개, 표기 차이 검토 {qa['reviewed_equivalent']}개, "
            f"검토 후에도 ASR 판정 불확실 {qa['reviewed_uncertain']}개. 불확실 항목은 ASR 통과로 집계하지 않습니다.\n\n"
            f"실제 제작 소스: [{summary['source_commit']}]({summary['source_commit_url']})\n")
    final_release = api.request("PATCH", f"/repos/{api.repo}/releases/{release_id}",
                                dict(draft=False, prerelease=False, name="차곡차곡 365 김보라 · 교정판 v2 · 48kbps", body=body))
    c.require(final_release.get("draft") is False and final_release.get("prerelease") is False, "release_not_published")
    return dict(status="published", release_id=release_id, url=final_release.get("html_url"), assets=assets)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data-dir", "input-dir", "output-dir", "repo", "asset-anchor", "source-commit"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--qa-report")
    parser.add_argument("--clip-inventory")
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    summary, assets = prepare(args.data_dir, args.input_dir, args.output_dir, args.repo,
                              args.asset_anchor, args.source_commit, args.qa_report, args.clip_inventory)
    print(json.dumps(publish(args.output_dir, summary, assets) if args.publish else
                     dict(status="prepared_not_published", spoken_qa=summary["spoken_qa"], assets=assets),
                     ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
