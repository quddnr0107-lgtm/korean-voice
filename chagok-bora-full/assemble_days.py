"""Assemble verified Chagok clips into daily 48 kbps study tracks and cues.

EN and JA tracks use foreign -> Korean -> foreign at every one of 12 levels.
KO tracks contain the corresponding 12 Korean sentences. All cue positions
derive from the actual decoded 24 kHz mono PCM, with exact 650 ms pauses.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from publish_batches import atomic, check_pair, encoded, load_corpus, regular, require, sha


RATE = 24000
BYTES_PER_SAMPLE = 2
EXPECTED_DAYS = 365
EXPECTED_LEVELS = 12
LANGUAGE_NAMES = {"en": "English", "ja": "Japanese", "ko": "Korean"}


def decode(path):
    result = subprocess.run([
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-i", str(path), "-vn", "-ac", "1", "-ar", str(RATE),
        "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
    ], check=True, capture_output=True, timeout=60)
    require(len(result.stdout) > 0 and len(result.stdout) % BYTES_PER_SAMPLE == 0,
            "decoded_pcm_invalid")
    require(len(result.stdout) <= RATE * BYTES_PER_SAMPLE * 90, "clip_duration_too_long")
    return result.stdout


def verified_pcm(clips, job, cache):
    ident = job["id"]
    if ident in cache:
        return cache[ident]
    audio = regular(Path(clips) / (ident + ".mp3"))
    receipt = regular(Path(clips) / (ident + ".receipt.json")).read_bytes()
    check_pair(job, receipt, audio.read_bytes())
    cache[ident] = decode(audio)
    return cache[ident]


def decode_size(path):
    process = subprocess.Popen([
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(path),
        "-vn", "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1",
    ], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    count = 0
    assert process.stdout is not None
    for chunk in iter(lambda: process.stdout.read(1024 * 1024), b""):
        count += len(chunk)
    _, stderr = process.communicate(timeout=60)
    require(process.returncode == 0 and not stderr, "assembled_mp3_decode_failed")
    return count


def write_track(output, language, day, pieces, cues, levels, frame_count):
    filename = f"chagok-bora-{language}-day-{day:03d}.mp3"
    target = Path(output) / filename
    require(not target.is_symlink(), "output_symlink")
    with tempfile.TemporaryDirectory(prefix="chagok-day-", dir=output) as temporary:
        pcm = Path(temporary) / "input.pcm"
        mp3 = Path(temporary) / "output.mp3"
        with pcm.open("wb") as handle:
            for piece in pieces:
                handle.write(piece)
        require(pcm.stat().st_size == frame_count * BYTES_PER_SAMPLE, "assembled_pcm_size_mismatch")
        subprocess.run([
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "s16le",
            "-ar", str(RATE), "-ac", "1", "-i", str(pcm), "-map_metadata", "-1",
            "-c:a", "libmp3lame", "-b:a", "48k", "-ar", str(RATE), "-ac", "1",
            "-write_xing", "1", str(mp3),
        ], check=True, capture_output=True, timeout=180)
        decoded = decode_size(mp3)
        require(decoded == frame_count * BYTES_PER_SAMPLE, "assembled_mp3_gapless_length_mismatch")
        raw = regular(mp3, 64 * 1024 * 1024).read_bytes()
        atomic(target, raw)
    return {"day": day, "language": language, "file": filename, "bytes": len(raw),
            "sha256": sha(raw), "sample_rate": RATE, "samples": frame_count,
            "seconds": frame_count / RATE, "bitrate_kbps": 48, "channels": 1,
            "levels": levels, "segments": cues}


def assemble_one_day(rows, jobs, clips, output, language, gap_samples, cache):
    require(len(rows) == EXPECTED_LEVELS and [x["level"] for x in rows] == list(range(1, 13)),
            "day_level_coverage_invalid")
    day = rows[0]["day"]
    order = [language, "ko", language] if language != "ko" else ["ko"]
    gap = b"\0" * gap_samples * BYTES_PER_SAMPLE
    pieces, cues, level_cues = [], [], []
    position = 0
    for row in rows:
        level_start = position
        segment_numbers = []
        for repetition, spoken_language in enumerate(order):
            ident = row["synthesis_key"][spoken_language]
            require(ident in jobs, "sentence_clip_reference_missing")
            job = jobs[ident]
            expected_text = row["ko_spoken_text"] if spoken_language == "ko" else row[spoken_language]
            require(job["language"] == LANGUAGE_NAMES[spoken_language] and job["text"] == expected_text,
                    "sentence_clip_text_mismatch")
            audio = verified_pcm(clips, job, cache)
            frames = len(audio) // BYTES_PER_SAMPLE
            start, end = position, position + frames
            segment_numbers.append(len(cues))
            cues.append({"day": day, "level": row["level"], "language": spoken_language,
                         "position_in_level": repetition, "clip_id": ident,
                         "text": expected_text, "start_sample": start, "end_sample": end,
                         "start": start / RATE, "end": end / RATE})
            pieces.extend((audio, gap))
            position = end + gap_samples
        level_cues.append({"level": row["level"], "start_sample": level_start,
                           "end_sample": position, "start": level_start / RATE,
                           "end": position / RATE, "segments": segment_numbers})
    return write_track(output, language, day, pieces, cues, level_cues, position)


def validate_sentences(path, jobs):
    raw = regular(path, 64 * 1024 * 1024).read_bytes()
    if str(path).endswith(".gz"):
        raw = gzip.decompress(raw)
        require(len(raw) <= 64 * 1024 * 1024, "sentences_uncompressed_size_invalid")
    rows = json.loads(raw)
    require(isinstance(rows, list) and len(rows) == EXPECTED_DAYS * EXPECTED_LEVELS,
            "sentence_count_invalid")
    table = {}
    for row in rows:
        day, level = row.get("day"), row.get("level")
        require(type(day) is int and 1 <= day <= EXPECTED_DAYS
                and type(level) is int and 1 <= level <= EXPECTED_LEVELS,
                "sentence_index_invalid")
        require((day, level) not in table, "duplicate_sentence_index")
        require(not row.get("additional_korean_explanations"), "extra_explanations_need_explicit_mapping")
        for lang in LANGUAGE_NAMES:
            ident = row.get("synthesis_key", {}).get(lang)
            text = row.get("ko_spoken_text") if lang == "ko" else row.get(lang)
            require(ident in jobs and jobs[ident]["language"] == LANGUAGE_NAMES[lang]
                    and jobs[ident]["text"] == text, "sentence_reference_invalid")
        table[(day, level)] = row
    require(set(table) == {(day, level) for day in range(1, 366) for level in range(1, 13)},
            "sentence_coverage_invalid")
    return sha(raw), table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sentences", required=True)
    parser.add_argument("--corpus", required=True)
    parser.add_argument("--clips-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--gap-ms", type=int, default=650, choices=(650,))
    parser.add_argument("--bitrate", default="48k", choices=("48k",))
    parser.add_argument("--languages", default="en,ja,ko")
    parser.add_argument("--day-start", type=int, default=1)
    parser.add_argument("--day-end", type=int, default=365)
    args = parser.parse_args()
    require(shutil.which("ffmpeg") is not None, "ffmpeg_missing")
    corpus_hash, jobs = load_corpus(args.corpus)
    sentences_hash, table = validate_sentences(args.sentences, jobs)
    languages = args.languages.split(",")
    require(languages and len(set(languages)) == len(languages)
            and all(lang in LANGUAGE_NAMES for lang in languages), "language_selection_invalid")
    require(1 <= args.day_start <= args.day_end <= 365, "day_selection_invalid")
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    require(not output.is_symlink(), "output_directory_symlink")
    gap_samples = RATE * args.gap_ms // 1000
    manifests = {lang: {"schema": "chagok-bora-day-cues/v1", "language": lang,
                        "corpus_sha256": corpus_hash, "sentences_sha256": sentences_hash,
                        "sample_rate": RATE, "channels": 1, "bitrate_kbps": 48,
                        "gap_ms": args.gap_ms, "gap_samples": gap_samples,
                        "days_expected": 365, "levels_per_day": 12,
                        "order": [lang, "ko", lang] if lang != "ko" else ["ko"],
                        "complete": False, "tracks": []} for lang in languages}
    for day in range(args.day_start, args.day_end + 1):
        rows = [table[(day, level)] for level in range(1, 13)]
        cache = {}
        for lang in languages:
            track = assemble_one_day(rows, jobs, args.clips_dir, output, lang, gap_samples, cache)
            manifests[lang]["tracks"].append(track)
            atomic(output / f"chagok-bora-{lang}-cues.json", encoded(manifests[lang]))
            print(json.dumps({"status": "day_assembled", "language": lang, "day": day,
                              "seconds": track["seconds"], "bytes": track["bytes"]}), flush=True)
    for lang in languages:
        manifest = manifests[lang]
        manifest["complete"] = [track["day"] for track in manifest["tracks"]] == list(range(1, 366))
        manifest["days_ready"] = len(manifest["tracks"])
        manifest["total_audio_seconds"] = sum(track["seconds"] for track in manifest["tracks"])
        manifest["total_audio_bytes"] = sum(track["bytes"] for track in manifest["tracks"])
        atomic(output / f"chagok-bora-{lang}-cues.json", encoded(manifest))
    print(json.dumps({"status": "assembly_complete" if all(x["complete"] for x in manifests.values())
                      else "selected_days_assembled", "languages": languages,
                      "day_start": args.day_start, "day_end": args.day_end,
                      "bitrate_kbps": 48, "gap_ms": args.gap_ms}), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(json.dumps({"status": "failed", "reason": type(error).__name__,
                          "detail": str(error) if isinstance(error, ValueError) else None}), flush=True)
        raise SystemExit(1)
