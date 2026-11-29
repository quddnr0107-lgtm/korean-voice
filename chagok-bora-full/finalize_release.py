"""Validate all 1,095 daily tracks, package deterministic ZIPs, then publish 7 assets.

No audio is reencoded. ZIP member data offsets are measured from local headers,
so a later reader can fetch one MP3 byte range from the stored language bundle.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import subprocess
import tempfile
import urllib.parse
import zipfile
import zlib

from assemble_days import validate_sentences
from publish_batches import GitHub, atomic, encoded, load_corpus, regular, require, sha

RATE, GAP, DAYS, LEVELS = 24000, 15600, 365, 12
LANGUAGES = ("en", "ja", "ko")
ZIP_DATE = (2026, 11, 29, 0, 0, 0)
SUMMARY_NAME = "chagok-bora-release-summary.json"
MAX_BUNDLE = 2 * 1024 * 1024 * 1024 - 1
MAX_TRACK = 64 * 1024 * 1024
HASH = re.compile(r"[a-f0-9]{64}\Z")
COMMIT = re.compile(r"[a-f0-9]{40}\Z")


def file_hash(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def close_number(value, expected):
    return (type(value) in (int, float) and math.isfinite(value)
            and math.isclose(value, expected, rel_tol=1e-10, abs_tol=1e-8))


def probe_audio(path):
    result = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0",
                             "-show_entries", "stream=codec_name,sample_rate,channels,bit_rate",
                             "-of", "json", str(path)], check=True, capture_output=True,
                            text=True, timeout=30)
    streams = json.loads(result.stdout).get("streams", [])
    require(len(streams) == 1 and streams[0].get("codec_name") == "mp3"
            and streams[0].get("sample_rate") == "24000"
            and streams[0].get("channels") == 1
            and streams[0].get("bit_rate") == "48000", "actual_audio_format_mismatch")


def validate_language(manifest, language, corpus_hash, sentences_hash, table, directory,
                      expected_days=DAYS, probe=probe_audio):
    order = [language, "ko", language] if language != "ko" else ["ko"]
    require(manifest.get("schema") == "chagok-bora-day-cues/v1"
            and manifest.get("language") == language and manifest.get("complete") is True,
            "language_manifest_not_complete")
    required = dict(corpus_sha256=corpus_hash, sentences_sha256=sentences_hash,
                    sample_rate=RATE, channels=1, bitrate_kbps=48, gap_ms=650,
                    gap_samples=GAP, days_expected=expected_days,
                    levels_per_day=LEVELS, days_ready=expected_days, order=order)
    require(all(manifest.get(k) == v for k, v in required.items()), "manifest_contract_mismatch")
    tracks = manifest.get("tracks")
    require(isinstance(tracks, list) and len(tracks) == expected_days
            and [t.get("day") for t in tracks] == list(range(1, expected_days + 1)),
            "daily_coverage_incomplete")
    total_bytes, total_seconds = 0, 0.0
    for track in tracks:
        day = track["day"]
        filename = f"chagok-bora-{language}-day-{day:03d}.mp3"
        require(track.get("file") == filename and track.get("language") == language
                and track.get("sample_rate") == RATE and track.get("channels") == 1
                and track.get("bitrate_kbps") == 48, "track_identity_or_format")
        segments, levels = track.get("segments"), track.get("levels")
        require(isinstance(segments, list) and len(segments) == LEVELS * len(order)
                and isinstance(levels, list) and len(levels) == LEVELS, "segment_or_level_count")
        cursor = 0
        for level in range(1, LEVELS + 1):
            row = table[(day, level)]
            level_start = cursor
            positions = list(range((level - 1) * len(order), level * len(order)))
            for position, spoken in enumerate(order):
                segment = segments[positions[position]]
                text = row["ko_spoken_text"] if spoken == "ko" else row[spoken]
                require(segment.get("day") == day and segment.get("level") == level
                        and segment.get("position_in_level") == position
                        and segment.get("language") == spoken
                        and segment.get("clip_id") == row["synthesis_key"][spoken]
                        and segment.get("text") == text, "segment_source_mismatch")
                end = segment.get("end_sample")
                require(type(end) is int and end > cursor
                        and segment.get("start_sample") == cursor
                        and close_number(segment.get("start"), cursor / RATE)
                        and close_number(segment.get("end"), end / RATE), "segment_timeline_mismatch")
                cursor = end + GAP
            cue = levels[level - 1]
            require(cue.get("level") == level and cue.get("segments") == positions
                    and cue.get("start_sample") == level_start and cue.get("end_sample") == cursor
                    and close_number(cue.get("start"), level_start / RATE)
                    and close_number(cue.get("end"), cursor / RATE), "level_timeline_mismatch")
        require(track.get("samples") == cursor and close_number(track.get("seconds"), cursor / RATE),
                "track_duration_mismatch")
        audio = regular(Path(directory) / filename, MAX_TRACK)
        require(type(track.get("bytes")) is int and audio.stat().st_size == track["bytes"]
                and isinstance(track.get("sha256"), str) and HASH.fullmatch(track["sha256"])
                and file_hash(audio) == track["sha256"], "track_bytes_or_hash_mismatch")
        probe(audio)
        total_bytes += track["bytes"]
        total_seconds += track["seconds"]
    require(manifest.get("total_audio_bytes") == total_bytes
            and close_number(manifest.get("total_audio_seconds"), total_seconds), "manifest_totals_mismatch")
    return manifest


def zip_member(name, data):
    info = zipfile.ZipInfo(name, ZIP_DATE)
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    info.flag_bits = 0
    return info, data


def inspect_stored_zip(path):
    """Verify actual local headers and payloads; return raw data ranges."""
    offsets = {}
    with Path(path).open("rb") as raw, zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            require(info.filename not in offsets and info.compress_type == zipfile.ZIP_STORED
                    and not info.is_dir(), "zip_member_invalid")
            raw.seek(info.header_offset)
            header = raw.read(30)
            require(len(header) == 30, "zip_header_truncated")
            signature, version, flags, method, mtime, mdate, crc, packed, size, nlen, xlen = struct.unpack("<IHHHHHIIIHH", header)
            require(signature == 0x04034B50 and method == 0 and flags & 9 == 0
                    and packed == size == info.file_size == info.compress_size
                    and crc == info.CRC, "zip_header_contract_mismatch")
            name = raw.read(nlen)
            require(name.decode("utf-8") == info.filename, "zip_member_name_mismatch")
            raw.seek(xlen, 1)
            offset = info.header_offset + 30 + nlen + xlen
            require(raw.tell() == offset, "zip_offset_mismatch")
            payload = raw.read(size)
            require(len(payload) == size and zlib.crc32(payload) & 0xFFFFFFFF == crc,
                    "zip_payload_crc_mismatch")
            offsets[info.filename] = dict(data_offset=offset, bytes=size,
                                           crc32=f"{crc:08x}", sha256=sha(payload),
                                           compression="ZIP_STORED", member=info.filename)
    return offsets


def download_url(repo, tag, name):
    return ("https://github.com/" + repo + "/releases/download/"
            + urllib.parse.quote(tag, safe="") + "/" + urllib.parse.quote(name, safe=""))


def make_bundle(manifest, original_cue, input_dir, output_dir, repo, tag, anchor, source_commit):
    lang = manifest["language"]
    name = f"chagok-bora-{lang}-365days-48k.zip"
    cue_name = f"chagok-bora-{lang}-cues.json"
    target = Path(output_dir) / name
    require(not target.is_symlink(), "bundle_symlink")
    readme = ("차곡차곡 365 · 김보라 음성\n"
              f"언어: {lang} / 365일 / 하루 12단계\n"
              "음질: MP3 48kbps · 모노 · 24kHz\n"
              "영어·일본어: 외국어 → 한국어 → 외국어 / 한국어: 한국어 12단계\n"
              "문장 사이 쉼: 0.65초. 속도·음높이 변조 없음.\n"
              "원하는 날짜의 MP3를 열어 반복해서 들으세요. cue JSON에는 문장별 위치가 있습니다.\n"
              f"실제 제작 소스: https://github.com/{repo}/commit/{source_commit}\n"
              f"음원 릴리스 기준 커밋: {anchor}\n").encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=output_dir, suffix=".zip", prefix=".bundle-", delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED, allowZip64=False) as archive:
            for track in manifest["tracks"]:
                data = regular(Path(input_dir) / track["file"], MAX_TRACK).read_bytes()
                require(len(data) == track["bytes"] and sha(data) == track["sha256"],
                        "audio_changed_during_packaging")
                archive.writestr(*zip_member(track["file"], data))
            archive.writestr(*zip_member(cue_name, original_cue))
            archive.writestr(*zip_member("README-ko.txt", readme))
        offsets = inspect_stored_zip(temporary)
        require(len(offsets) == len(manifest["tracks"]) + 2, "zip_entry_count")
        for track in manifest["tracks"]:
            require(offsets[track["file"]]["sha256"] == track["sha256"]
                    and offsets[track["file"]]["bytes"] == track["bytes"], "zip_track_integrity")
        require(0 < temporary.stat().st_size <= MAX_BUNDLE, "bundle_exceeds_release_limit")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    bundle = dict(file=name, bytes=target.stat().st_size, sha256=file_hash(target),
                  compression="ZIP_STORED", download_url=download_url(repo, tag, name))
    external = copy.deepcopy(manifest)
    external.update(schema="chagok-bora-day-cues-zip/v1", original_manifest_schema=manifest["schema"],
                    source_commit=source_commit, asset_anchor=anchor, bundle=bundle)
    for track in external["tracks"]:
        track["zip"] = offsets[track["file"]]
    atomic(Path(output_dir) / cue_name, encoded(external))
    return bundle, cue_name


def prepare(input_dir, output_dir, corpus, sentences, repo, tag, anchor, source_commit):
    require(COMMIT.fullmatch(anchor) and COMMIT.fullmatch(source_commit), "full_commit_sha_required")
    require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo), "repository_invalid")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", tag) and ".." not in tag,
            "release_tag_invalid")
    input_dir, output_dir = Path(input_dir), Path(output_dir)
    require(input_dir.resolve() != output_dir.resolve(), "separate_output_directory_required")
    require(not output_dir.is_symlink(), "output_directory_symlink")
    corpus_hash, jobs = load_corpus(corpus)
    sentences_hash, table = validate_sentences(sentences, jobs)
    verified = {}
    # Validate all languages before packaging, and all local outputs before any API mutation.
    for lang in LANGUAGES:
        raw = regular(input_dir / f"chagok-bora-{lang}-cues.json", MAX_TRACK).read_bytes()
        manifest = validate_language(json.loads(raw), lang, corpus_hash, sentences_hash, table, input_dir)
        verified[lang] = manifest, raw
    output_dir.mkdir(parents=True, exist_ok=True)
    assets, languages = [], {}
    for lang in LANGUAGES:
        manifest, raw = verified[lang]
        bundle, cue_name = make_bundle(manifest, raw, input_dir, output_dir, repo, tag, anchor, source_commit)
        cue = output_dir / cue_name
        cue_asset = dict(file=cue_name, bytes=cue.stat().st_size, sha256=file_hash(cue),
                         download_url=download_url(repo, tag, cue_name))
        assets.extend((bundle, cue_asset))
        languages[lang] = dict(days=DAYS, levels_per_day=LEVELS,
                               segments_per_day=12 if lang == "ko" else 36,
                               audio_bytes=manifest["total_audio_bytes"],
                               audio_seconds=manifest["total_audio_seconds"],
                               bundle=bundle["file"], cues=cue_name)
    summary = dict(schema="chagok-bora-final-release/v1", complete=True,
                   repository=repo, tag=tag, corpus_sha256=corpus_hash,
                   sentences_sha256=sentences_hash, unique_source_clips=len(jobs),
                   source_commit=source_commit, source_commit_url=f"https://github.com/{repo}/commit/{source_commit}",
                   asset_anchor=anchor, asset_anchor_purpose="audio release tag anchor only",
                   voice="김보라", speaker="Sohee", bitrate_kbps=48, channels=1,
                   sample_rate=RATE, gap_ms=650, total_days_per_language=DAYS,
                   total_day_tracks=1095, total_audio_seconds=sum(x["audio_seconds"] for x in languages.values()),
                   total_audio_bytes=sum(x["audio_bytes"] for x in languages.values()),
                   languages=languages, assets=assets, expected_release_asset_count=7,
                   summary_asset=dict(file=SUMMARY_NAME, download_url=download_url(repo, tag, SUMMARY_NAME)))
    atomic(output_dir / SUMMARY_NAME, encoded(summary))
    summary_path = output_dir / SUMMARY_NAME
    all_assets = assets + [dict(file=SUMMARY_NAME, bytes=summary_path.stat().st_size,
                                sha256=file_hash(summary_path), download_url=download_url(repo, tag, SUMMARY_NAME))]
    require(len(all_assets) == 7 and len({a["file"] for a in all_assets}) == 7, "final_asset_count")
    return summary, all_assets


def same_remote(api, asset, expected):
    require(asset.get("state") == "uploaded" and asset.get("name") == expected["file"]
            and asset.get("size") == expected["bytes"], "immutable_asset_identity_mismatch")
    if asset.get("digest"):
        require(asset["digest"] == "sha256:" + expected["sha256"], "immutable_asset_digest_conflict")
    else:
        require(sha(api.download(asset)) == expected["sha256"], "immutable_asset_bytes_conflict")


def publish(output_dir, summary, assets):
    require(summary.get("complete") is True and summary.get("total_day_tracks") == 1095
            and set(summary.get("languages", {})) == set(LANGUAGES)
            and all(x.get("days") == DAYS for x in summary["languages"].values())
            and len(assets) == 7 and len({a["file"] for a in assets}) == 7,
            "publication_coverage_not_complete")
    # Check every prepared payload again before creating a release or uploading anything.
    for expected in assets:
        local = regular(Path(output_dir) / expected["file"], MAX_BUNDLE)
        require(local.stat().st_size == expected["bytes"]
                and file_hash(local) == expected["sha256"], "final_file_changed_before_publication")
    api = GitHub(summary["repository"])
    # Both commits must actually exist; the asset tag never claims main contains the synthesis code.
    for value in {summary["asset_anchor"], summary["source_commit"]}:
        commit = api.request("GET", f"/repos/{api.repo}/commits/{value}")
        require(commit.get("sha") == value, "source_or_anchor_commit_missing")
    release = api.create(summary["tag"], summary["asset_anchor"])
    require(release.get("tag_name") == summary["tag"]
            and release.get("target_commitish") == summary["asset_anchor"], "release_anchor_conflict")
    release_id = int(release["id"])
    expected_names = {a["file"] for a in assets}
    existing = api.assets(release_id)
    require(len({a.get("name") for a in existing}) == len(existing)
            and {a.get("name") for a in existing} <= expected_names, "unexpected_final_release_assets")
    by_name = {a["name"]: a for a in existing}
    for expected in assets:
        name = expected["file"]
        if name in by_name:
            same_remote(api, by_name[name], expected)
            continue
        local = regular(Path(output_dir) / name, MAX_BUNDLE)
        raw = local.read_bytes()
        require(len(raw) == expected["bytes"] and sha(raw) == expected["sha256"], "final_file_changed")
        uploaded = api.upload(release_id, name, raw)
        same_remote(api, uploaded, expected)
    final = api.assets(release_id)
    require(len(final) == 7 and {a.get("name") for a in final} == expected_names,
            "final_release_not_exactly_seven_assets")
    by_name = {a["name"]: a for a in final}
    for expected in assets:
        same_remote(api, by_name[expected["file"]], expected)
    body = ("차곡차곡 365 김보라 음원 전체 완성본입니다.\n\n"
            "영어·일본어·한국어 각 365일, 총 1,095개 일일 음원입니다. MP3 48kbps / 모노 / 24kHz이며 문장 사이 쉼은 650ms입니다.\n\n"
            "영어와 일본어는 매 단계 외국어 → 한국어 → 외국어 순서이고, 한국어 묶음은 하루 12단계입니다. "
            "각 ZIP에는 365개 MP3, 원본 cue JSON, 한국어 안내문이 들어 있습니다. 외부 cue JSON에는 ZIP 내 MP3 바이트 위치가 포함됩니다.\n\n"
            f"실제 제작 소스: [{summary['source_commit']}]({summary['source_commit_url']})\n\n"
            f"릴리스 태그 기준 커밋 {summary['asset_anchor']}은 음원 자산 연결용입니다. 실제 제작 소스와 구분해 기록했습니다.\n\n"
            f"원고 SHA256: `{summary['corpus_sha256']}`\n")
    published = api.request("PATCH", f"/repos/{api.repo}/releases/{release_id}", {
        "draft": False, "prerelease": False, "name": "차곡차곡 365 김보라 · 영어·일본어·한국어 · 48kbps",
        "body": body,
    })
    require(published.get("draft") is False and published.get("prerelease") is False,
            "release_publication_not_confirmed")
    return dict(status="published", release_id=release_id, url=published.get("html_url"),
                assets=[dict(file=a["file"], sha256=a["sha256"], bytes=a["bytes"],
                             url=by_name[a["file"]].get("browser_download_url")) for a in assets])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("input-dir", "output-dir", "corpus", "sentences", "repo", "tag",
                 "asset-anchor", "source-commit"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    summary, assets = prepare(args.input_dir, args.output_dir, args.corpus, args.sentences,
                              args.repo, args.tag, args.asset_anchor, args.source_commit)
    if args.publish:
        report = publish(args.output_dir, summary, assets)
    else:
        report = dict(status="ready_to_publish", assets=assets)
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(json.dumps(dict(status="failed", reason=type(error).__name__,
                              detail=str(error) if isinstance(error, ValueError) else None)), flush=True)
        raise SystemExit(1)
