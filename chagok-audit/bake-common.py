"""Shared v2 corpus contract; the original voice and checkpoint engine stay unchanged."""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
UPSTREAM = HERE.parent / "chagok-bora-full"
if not UPSTREAM.is_dir():
    UPSTREAM = HERE / "upstream"  # Read-only pinned sources used by local preparation/tests.
sys.path.insert(0, str(UPSTREAM))
from publish_batches import atomic, encoded, load_corpus, require, sha, check_pair, regular
from render_corpus import recipe_for, digest as recipe_digest

VERSION = "chagok-bora-365-48k-v2-20261130"
BASE_CORPUS_SHA = "d4855efb687feb2209244c295c1af535a40c7f26164037fd9ba80031b9f2bcd0"
BASE_SENTENCES_SHA = "385462b82b404579341dae968486f288ec87ca29b29461eafb1cb8348a065325"
BASE_RENDERER_SHA = "d432352c17fc38bd97c45cb1a9ab8ca185ef0696344d2815c840af20649e4eb3"
BASE_TAG = "chagok-bora-365-48k-staging-20261129"
BASE_RELEASE_ID = 462153147
BASE_SHARDS = 80
DAYS, LEVELS, RATE, GAP = 365, 12, 24000, 15600
PROFILES = ("en", "ja", "ko_en", "ko_ja")
SLOT_LANG = {"en": "en", "ja": "ja", "ko_en": "ko", "ko_ja": "ko"}
LANGUAGES = {"en": "English", "ja": "Japanese", "ko": "Korean"}
SLOTS = {"en": ("en", "ko_en", "en"), "ja": ("ja", "ko_ja", "ja"),
         "ko_en": ("ko_en",), "ko_ja": ("ko_ja",)}
HASH = re.compile(r"[a-f0-9]{64}\Z")


def read_json(path, limit=64 * 1024 * 1024):
    raw = regular(path, limit).read_bytes()
    if str(path).endswith(".gz"):
        raw = gzip.decompress(raw)
    require(len(raw) <= limit, "json_uncompressed_size_invalid")
    return raw, json.loads(raw)


def write_json(path, value):
    raw = encoded(value)
    atomic(Path(path), gzip.compress(raw, compresslevel=9, mtime=0)
           if str(path).endswith(".gz") else raw)
    return sha(raw)


def job_id(lang, text):
    require(lang in LANGUAGES and isinstance(text, str), "source_language_invalid")
    return hashlib.sha256((lang + "\0" + text).encode("utf-8")).hexdigest()


def canonical_rows(rows, *, days=DAYS):
    require(isinstance(rows, list) and len(rows) == days * LEVELS, "sentence_count_invalid")
    table, jobs = {}, {}
    for source in rows:
        require(isinstance(source, dict), "sentence_row_invalid")
        row = dict(source)
        day, level = row.get("day"), row.get("level")
        require(type(day) is int and 1 <= day <= days and type(level) is int
                and 1 <= level <= LEVELS and (day, level) not in table,
                "sentence_index_invalid")
        require("ko" not in row and "ko_spoken_text" not in row,
                "ambiguous_korean_alias_forbidden")
        keys = {}
        for slot, lang in SLOT_LANG.items():
            text = row.get(slot)
            require(isinstance(text, str) and text == text.strip() and 0 < len(text) <= 2000
                    and all(ord(char) >= 32 or char == "\n" for char in text),
                    "sentence_text_invalid:" + slot)
            ident = job_id(lang, text)
            keys[slot] = ident
            if ident not in jobs:
                jobs[ident] = dict(id=ident, lang=lang, language=LANGUAGES[lang],
                                   text=text, references=[])
            require(jobs[ident]["text"] == text and jobs[ident]["lang"] == lang,
                    "source_id_collision")
            jobs[ident]["references"].append(dict(day=day, level=level, slot=slot))
        if "synthesis_key" in row:
            require(row["synthesis_key"] == keys, "stale_sentence_synthesis_keys")
        row["synthesis_key"] = keys
        table[(day, level)] = row
    require(set(table) == {(day, level) for day in range(1, days + 1)
                          for level in range(1, LEVELS + 1)}, "sentence_coverage_invalid")
    for job in jobs.values():
        job["references"].sort(key=lambda ref: (ref["day"], ref["level"], ref["slot"]))
    return [table[key] for key in sorted(table)], {key: jobs[key] for key in sorted(jobs)}


def validate_sentences(path, jobs, *, days=DAYS):
    raw, rows = read_json(path)
    normalized, expected = canonical_rows(rows, days=days)
    require(rows == normalized, "canonical_sentence_order_or_keys_required")
    require(set(jobs) == set(expected), "corpus_sentence_coverage_mismatch")
    for ident, job in expected.items():
        require(all(jobs[ident].get(field) == job[field]
                    for field in ("id", "lang", "language", "text")),
                "corpus_sentence_source_mismatch")
    return sha(raw), {(row["day"], row["level"]): row for row in rows}


def split_jobs(jobs, original):
    reuse, delta = {}, {}
    for ident, job in jobs.items():
        if ident in original:
            require(all(original[ident].get(field) == job[field]
                        for field in ("id", "language", "text")), "old_source_id_collision")
            require(recipe_for(job["language"], job)
                    == recipe_for(original[ident]["language"], original[ident]), "reuse_recipe_changed")
            reuse[ident] = job
        else:
            delta[ident] = job
    return reuse, delta


def original_jobs(*, corpus_path=None, sentences_path=None):
    require(bool(corpus_path) != bool(sentences_path), "one_base_inventory_required")
    if corpus_path:
        source, jobs = load_corpus(corpus_path)
        require(source == BASE_CORPUS_SHA and len(jobs) == 13115, "base_corpus_mismatch")
        return jobs
    raw, rows = read_json(sentences_path)
    require(sha(raw) == BASE_SENTENCES_SHA and len(rows) == DAYS * LEVELS,
            "base_sentences_mismatch")
    jobs = {}
    for row in rows:
        for lang in LANGUAGES:
            text = row["ko_spoken_text"] if lang == "ko" else row[lang]
            ident = job_id(lang, text)
            require(ident == row["synthesis_key"][lang], "base_sentence_id_mismatch")
            jobs[ident] = dict(id=ident, lang=lang, language=LANGUAGES[lang], text=text)
    require(len(jobs) == 13115, "base_sentence_unique_count_mismatch")
    return jobs


def corpus(jobs, purpose):
    return dict(schema="chagok-bora-corpus/v1", version=VERSION, purpose=purpose,
                jobs=[jobs[key] for key in sorted(jobs)])


def read_delta(path):
    raw, value = read_json(path)
    require(value.get("schema") == "chagok-bora-corpus/v1"
            and value.get("version") == VERSION and isinstance(value.get("jobs"), list),
            "delta_corpus_contract")
    if value["jobs"]:
        return load_corpus(path)
    return sha(raw), {}


def check_renderer():
    require(sha((UPSTREAM / "render_corpus.py").read_bytes()) == BASE_RENDERER_SHA,
            "approved_renderer_changed")
    for language in LANGUAGES.values():
        recipe = recipe_for(language)
        require(recipe["bitrate"] == "48k" and recipe["sample_rate"] == RATE
                and recipe["channels"] == 1, "approved_audio_recipe_changed")


def verify_plan(directory):
    directory = Path(directory)
    raw, plan = read_json(directory / "bake-plan.json")
    require(plan.get("schema") == "chagok-bora-v2-plan/v1" and plan.get("version") == VERSION,
            "plan_contract")
    source, jobs = load_corpus(directory / "bake-corpus.json.gz")
    delta_hash, delta = read_delta(directory / "bake-delta-corpus.json.gz")
    sentence_hash, table = validate_sentences(directory / "bake-sentences.json.gz", jobs)
    require(source == plan.get("corpus_sha256") and delta_hash == plan.get("delta_corpus_sha256")
            and sentence_hash == plan.get("sentences_sha256") and len(jobs) == plan.get("unique_clips")
            and len(delta) == plan.get("new_clips") and set(delta) <= set(jobs)
            and len(jobs) - len(delta) == plan.get("reuse_candidates")
            and plan.get("profiles") == list(PROFILES) and plan.get("daily_tracks") == 1460,
            "plan_data_changed")
    for ident, job in delta.items():
        require(job == jobs[ident], "delta_source_mismatch")
    check_renderer()
    return sha(raw), plan, jobs, delta, table
