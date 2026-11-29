"""Create a separate, checked Worker candidate; never upload or overwrite its input.

The public patch contains no copy of the existing Worker or manuscript. Example:
  python site_bora_patch.py --worker-input /private/current-worker.mjs \
    --sentences sentences.json.gz --release-summary /private/final-summary.json \
    --cue-dir /private/final-cues --output /private/bora-candidate.mjs
Before completion, --allow-unready creates an explicit 503-only preview instead.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile


SOURCE_SHA = "d25b44198e2bd7e32de23b15549346197b629bbd1ba6241778822d9cd8f4b9fa"
SCRIPT_SHA = "6990c0949a6824695d441424fd59215ba21c7efe75dc7bde28f5aa6a71920d23"
SENTENCES_SHA = "385462b82b404579341dae968486f288ec87ca29b29461eafb1cb8348a065325"
CORPUS_SHA = "d4855efb687feb2209244c295c1af535a40c7f26164037fd9ba80031b9f2bcd0"
VERSION = "chagok-bora-365-48k-v1-20261129"
ROOT = Path(__file__).resolve().parent


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read_sentences(path):
    raw = Path(path).read_bytes()
    if str(path).endswith(".gz"):
        raw = gzip.decompress(raw)
    require(sha(raw) == SENTENCES_SHA, "manuscript_hash_mismatch")
    return raw


def cue_pins(summary):
    require(summary.get("schema") == "chagok-bora-final-release/v1"
            and summary.get("complete") is True and summary.get("tag") == VERSION
            and summary.get("repository") == "quddnr0107-lgtm/korean-voice"
            and summary.get("sentences_sha256") == SENTENCES_SHA
            and summary.get("corpus_sha256") == CORPUS_SHA
            and summary.get("total_day_tracks") == 1095, "release_summary_mismatch")
    pins = {}
    for language in ("en", "ja", "ko"):
        matches = [asset for asset in summary.get("assets", [])
                   if asset.get("file") == f"chagok-bora-{language}-cues.json"]
        require(len(matches) == 1 and re.fullmatch(r"[a-f0-9]{64}", matches[0].get("sha256", "")),
                "release_cue_hash_missing")
        pins[language] = matches[0]["sha256"]
    return pins


def build_day_index(summary, cue_dir, rows):
    """Validate all original cue texts/IDs once at build time; ship only numbers and hashes."""
    pins = cue_pins(summary)
    source_commit = summary.get("source_commit", "")
    require(re.fullmatch(r"[a-f0-9]{40}", source_commit), "release_source_commit_missing")
    table = {(row["day"], row["level"]): row for row in rows}
    require(len(rows) == len(table) == 4380, "manuscript_coverage")
    assets = {asset["file"]: asset for asset in summary["assets"]}
    result = dict(schema="chagok-bora-site-index/v1", version=VERSION, source_commit=source_commit,
                  corpus_sha256=CORPUS_SHA, sentences_sha256=SENTENCES_SHA,
                  cue_sha256=pins, languages={})
    close = lambda value, expected: type(value) in (int, float) and math.isfinite(value) and abs(value - expected) < 1e-8
    for lang in ("en", "ja", "ko"):
        path = Path(cue_dir) / f"chagok-bora-{lang}-cues.json"
        require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 12 * 1024 * 1024,
                "cue_file_size_or_type")
        raw = path.read_bytes()
        require(sha(raw) == pins[lang], "cue_asset_hash_mismatch")
        manifest = json.loads(raw)
        order = [lang, "ko", lang] if lang != "ko" else ["ko"]
        expected = dict(schema="chagok-bora-day-cues-zip/v1", complete=True, language=lang,
                        corpus_sha256=CORPUS_SHA, sentences_sha256=SENTENCES_SHA,
                        source_commit=source_commit, sample_rate=24000, channels=1,
                        bitrate_kbps=48, gap_ms=650, gap_samples=15600,
                        days_ready=365, days_expected=365, levels_per_day=12, order=order)
        require(all(manifest.get(key) == value for key, value in expected.items()), "cue_manifest_contract")
        bundle = manifest.get("bundle", {})
        name = f"chagok-bora-{lang}-365days-48k.zip"
        asset = assets.get(name, {})
        require(bundle.get("file") == name and bundle.get("compression") == "ZIP_STORED"
                and type(bundle.get("bytes")) is int and 0 < bundle["bytes"] < 2 ** 31
                and bundle["bytes"] == asset.get("bytes") and bundle.get("sha256") == asset.get("sha256")
                and re.fullmatch(r"[a-f0-9]{64}", bundle.get("sha256", ""))
                and bundle.get("download_url") == "https://github.com/quddnr0107-lgtm/korean-voice/releases/download/"
                    + VERSION + "/" + name, "bundle_contract")
        tracks = manifest.get("tracks", [])
        require(len(tracks) == 365 and [track.get("day") for track in tracks] == list(range(1, 366)), "day_coverage")
        compact, previous_end = [], 0
        for track in tracks:
            day = track["day"]
            filename = f"chagok-bora-{lang}-day-{day:03d}.mp3"
            require(track.get("file") == filename and track.get("language") == lang
                    and track.get("sample_rate") == 24000 and track.get("channels") == 1
                    and track.get("bitrate_kbps") == 48 and type(track.get("bytes")) is int
                    and 500 <= track["bytes"] <= 8 * 1024 * 1024
                    and type(track.get("samples")) is int and 0 < track["samples"] <= 24000 * 900
                    and close(track.get("seconds"), track["samples"] / 24000)
                    and re.fullmatch(r"[a-f0-9]{64}", track.get("sha256", "")), "day_contract")
            part = track.get("zip", {})
            require(part.get("compression") == "ZIP_STORED" and part.get("member") == filename
                    and part.get("bytes") == track["bytes"] and part.get("sha256") == track["sha256"]
                    and type(part.get("data_offset")) is int and part["data_offset"] >= max(30, previous_end)
                    and part["data_offset"] + track["bytes"] <= bundle["bytes"], "zip_range_contract")
            previous_end = part["data_offset"] + track["bytes"]
            segments, levels = track.get("segments", []), track.get("levels", [])
            require(len(segments) == 12 * len(order) and len(levels) == 12, "segment_coverage")
            cursor, ends = 0, []
            for level in range(1, 13):
                row, start = table[(day, level)], cursor
                positions = list(range((level - 1) * len(order), level * len(order)))
                duration = None
                for position, spoken in enumerate(order):
                    cue = segments[positions[position]]
                    text = row["ko_spoken_text"] if spoken == "ko" else row[spoken]
                    require(cue.get("day") == day and cue.get("level") == level
                            and cue.get("position_in_level") == position and cue.get("language") == spoken
                            and cue.get("text") == text and cue.get("clip_id") == row["synthesis_key"][spoken],
                            "cue_manuscript_or_clip_mismatch")
                    end = cue.get("end_sample")
                    require(cue.get("start_sample") == cursor and type(end) is int and cursor < end <= track["samples"]
                            and close(cue.get("start"), cursor / 24000) and close(cue.get("end"), end / 24000), "cue_timeline")
                    if position == 0:
                        duration = end - cursor
                    if position == 2:
                        require(end - cursor == duration, "repeated_clip_duration_mismatch")
                    ends.append(end)
                    cursor = end + 15600
                cue = levels[level - 1]
                require(cue.get("level") == level and cue.get("segments") == positions
                        and cue.get("start_sample") == start and cue.get("end_sample") == cursor
                        and close(cue.get("start"), start / 24000) and close(cue.get("end"), cursor / 24000), "level_timeline")
            require(cursor == track["samples"], "day_duration")
            compact.append([track["bytes"], track["sha256"], track["samples"], part["data_offset"], ends])
        result["languages"][lang] = dict(bytes=bundle["bytes"], sha256=bundle["sha256"], days=compact)
    require(len(json.dumps(result, separators=(",", ":")).encode()) < 1_000_000, "inline_index_too_large")
    return result


def patch_source(raw, adapter, router, index=None):
    require(sha(raw) == SOURCE_SHA, "worker_hash_mismatch: inspect the new original before updating this patch")
    source = raw.decode("utf-8")
    marker = "const dayPage="
    require(source.count(marker) == 1 and source.count("const learning=") == 1, "worker_marker_mismatch")
    offset = source.index(marker) + len(marker)
    page, consumed = json.JSONDecoder().raw_decode(source[offset:])
    require(source[offset + consumed:].startswith(";\nconst learning="), "day_page_boundary_mismatch")
    scripts = list(re.finditer(r"<script>([\s\S]*?)</script>", page))
    require(len(scripts) == 1 and sha(scripts[0][1].encode()) == SCRIPT_SHA, "day_script_hash_mismatch")
    original = scripts[0][1]
    show = re.findall(r"^function show\(\)\{[^\n]*\}$", original, re.MULTILINE)
    require(len(show) == 1 and adapter.count("/*__BORA_EXISTING_SHOW__*/") == 1, "show_marker_mismatch")
    boundary = "const synth=window.speechSynthesis;"
    require(original.count(boundary) == 1, "speech_boundary_mismatch")
    require("if(el('bilingual').checked&&phase<2)phase++;" in original
            and "else{phase=0;if(++step===12){step=0;round++}}" in original
            and "},650);" in original, "playback_contract_mismatch")
    new_script = original[:original.index(boundary)] + adapter.replace("/*__BORA_EXISTING_SHOW__*/", show[0])
    require("</script" not in new_script.lower(), "adapter_script_terminator")
    page = page[:scripts[0].start(1)] + new_script + page[scripts[0].end(1):]
    page, count = re.subn(r'<div id="speechHelp" hidden>[\s\S]*?</div>',
        '<div id="speechHelp" hidden><p>음원을 불러오지 못하면 잠시 후 재생을 다시 눌러 주세요. '
        '앱 안에서는 외부 브라우저로 열어 주세요.</p></div>', page, count=1)
    require(count == 1, "speech_help_marker_mismatch")
    require(VERSION in adapter and VERSION in router and SENTENCES_SHA in adapter and SENTENCES_SHA in router,
            "adapter_release_mismatch")
    exports = "export {createBoraAudioRouter, chagokBoraAudio, BORA_VERSION, BORA_CORPUS_SHA, BORA_SENTENCES_SHA};"
    require(router.count(exports) == 1, "router_export_marker_mismatch")
    router = router.replace(exports, "")
    if index is not None:
        require(index.get("version") == VERSION and index.get("sentences_sha256") == SENTENCES_SHA
                and index.get("corpus_sha256") == CORPUS_SHA and set(index.get("languages", {})) == {"en", "ja", "ko"},
                "inline_index_contract")
        marker = "const BORA_DAY_INDEX = null;"
        require(router.count(marker) == 1, "day_index_marker_mismatch")
        router = router.replace(marker, "const BORA_DAY_INDEX = " + json.dumps(index, separators=(",", ":")) + ";")
    result = source[:offset] + json.dumps(page, ensure_ascii=False) + source[offset + consumed:]
    learning = "const learning={fetch(request,env,ctx){const u=new URL(request.url);"
    require(result.count(learning) == 1, "learning_route_marker_mismatch")
    result = result.replace(learning, router + "\n" + learning
        + "if(u.pathname.startsWith('/audio/bora/'))return chagokBoraAudio(request,env,ctx);", 1)
    require(result.count("export default {") == 1, "worker_export_mismatch")
    return result.encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-input", required=True)
    parser.add_argument("--sentences", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--release-summary")
    parser.add_argument("--cue-dir")
    parser.add_argument("--allow-unready", action="store_true", help="Create a non-production candidate whose audio endpoints return 503")
    args = parser.parse_args()
    source, output = Path(args.worker_input), Path(args.output)
    require(source.is_file() and not source.is_symlink(), "regular_input_required")
    require(source.resolve() != output.resolve() and not output.exists() and not output.is_symlink(),
            "output_must_be_a_new_separate_file")
    rows = json.loads(read_sentences(args.sentences))
    require(bool(args.release_summary) == bool(args.cue_dir), "release_summary_and_cue_dir_required_together")
    require(args.release_summary or args.allow_unready, "completed_release_required: use --allow-unready only for a 503 preview")
    require(not (args.release_summary and args.allow_unready), "production_and_preview_modes_are_exclusive")
    index = build_day_index(json.loads(Path(args.release_summary).read_text()), args.cue_dir, rows) if args.release_summary else None
    candidate = patch_source(source.read_bytes(), (ROOT / "bora_day_adapter.js").read_text(),
                             (ROOT / "bora_audio_worker.mjs").read_text(), index)
    # Parse the whole candidate without evaluating site code or accessing the network.
    with tempfile.TemporaryDirectory(prefix="bora-patch-check-") as temporary:
        check = Path(temporary) / "candidate.mjs"
        check.write_bytes(candidate)
        result = subprocess.run(["node", "--check", str(check)], capture_output=True, timeout=30)
        require(result.returncode == 0, "candidate_syntax_invalid")
    with output.open("xb") as handle:
        handle.write(candidate)
    print(json.dumps({"status": "prepared_not_deployed", "source_sha256": SOURCE_SHA,
                      "candidate_sha256": sha(candidate), "candidate_bytes": len(candidate),
                      "version": VERSION, "mode": "production" if index else "unready_preview",
                      "inline_index_bytes": len(json.dumps(index, separators=(",", ":")).encode()) if index else 0}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as error:
        print(json.dumps({"status": "failed", "reason": str(error)}, ensure_ascii=False))
        raise SystemExit(1)
