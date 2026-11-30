"""Focused source-partition and evidence tests; no model, credentials, or API calls."""
from __future__ import annotations
import copy
import importlib
from pathlib import Path
import tempfile
import unittest

a = importlib.import_module("asr-full-run")
c = a.c
from render_corpus import source_hash


def job(lang, text):
    return dict(id=c.job_id(lang, text), lang=lang, language=c.LANGUAGES[lang], text=text)


def pair_for(source):
    audio = b"test receipt-bound bytes" * 30
    recipe = c.recipe_for(source["language"], source)
    receipt = c.encoded(dict(schema="chagok-bora-clip/v1", status="ready", id=source["id"],
                             language=source["language"], text=source["text"], source_sha256=source_hash(source),
                             recipe=recipe, recipe_sha256=c.recipe_digest(recipe),
                             mp3_file=source["id"] + ".mp3", mp3_bytes=len(audio), mp3_sha256=c.sha(audio),
                             eos=dict(natural_eos=True), signal=dict(blocked=False)))
    return receipt, audio


def result_for(source, audio_hash, text=None, status="matched", same_reading=True):
    recognized = source["text"] if text is None else text
    return dict(id=source["id"], language=source["lang"], source=source["text"],
                source_sha256=source["id"], mp3_sha256=audio_hash, prompt_used=False,
                status=status, elapsed_seconds=1,
                attempts=[dict(model="small", revision=a.recognizer.MODELS["small"]["revision"],
                               text=recognized,
                               exact_normalized=a.recognizer.normalized(source["text"]) == a.recognizer.normalized(recognized),
                               same_reading=same_reading, character_errors=0, cer=0.0)])


class SourcePartitionTests(unittest.TestCase):
    def test_reuse_filter_keeps_original_archive_shard_positions(self):
        ids = [f"{number:064x}" for number in range(8)]
        original = {ident: dict(id=ident, old=True) for ident in ids}
        eligible = {ids[number]: dict(id=ids[number], current=True) for number in (0, 2, 3, 5, 6)}
        selected = [a.selected_jobs(original, eligible, shard, 4) for shard in range(4)]
        self.assertEqual(list(selected[0]), [ids[0]])
        self.assertEqual(list(selected[1]), [ids[5]])
        self.assertEqual(list(selected[2]), [ids[2], ids[6]])
        self.assertEqual(list(selected[3]), [ids[3]])
        self.assertEqual(sum(len(group) for group in selected), len(eligible))
        self.assertEqual(set().union(*(set(group) for group in selected)), set(eligible))
        self.assertTrue(all(value["current"] for group in selected for value in group.values()))

    def test_delta_has_its_own_source_partition_and_empty_delta_is_rejected(self):
        source = job("ko", "교정된 뜻.")
        delta = {source["id"]: source}
        plan = dict(delta_corpus_sha256="d" * 64, shards=35)
        digest, source_jobs, eligible, shards = a.phase_sources(plan, delta, delta, "delta")
        self.assertEqual((digest, shards), ("d" * 64, 35))
        self.assertEqual(source_jobs, eligible)
        with self.assertRaisesRegex(ValueError, "no_new_clips"):
            a.phase_sources(plan, delta, {}, "delta")


class TranscriptEvidenceTests(unittest.TestCase):
    def test_kana_equivalence_never_silently_approves_contextual_reading(self):
        source = job("ja", "朝ご飯。")
        prepared = dict(model_names=["small", "turbo"], model_pins=a.recognizer.MODELS)
        result = result_for(source, "1" * 64, "あさごめし", "matched_japanese_reading")
        checked = a.validate_result(result, source, dict(mp3_sha256="1" * 64), prepared)
        self.assertEqual(checked["status"], "review_required")
        self.assertEqual(checked["reported_status"], "matched_japanese_reading")
        self.assertFalse(checked["automatic_approval"])
        self.assertEqual(result["status"], "matched_japanese_reading")

    def test_exact_claim_model_revision_and_audio_hash_must_match_evidence(self):
        source = job("en", "Water.")
        prepared = dict(model_names=["small", "turbo"], model_pins=a.recognizer.MODELS)
        pin = dict(mp3_sha256="1" * 64)
        good = result_for(source, pin["mp3_sha256"])
        self.assertEqual(a.validate_result(good, source, pin, prepared)["status"], "matched")
        bad = copy.deepcopy(good)
        bad["attempts"][0]["text"] = "Fire."
        with self.assertRaisesRegex(ValueError, "exact_flag_disagrees"):
            a.validate_result(bad, source, pin, prepared)
        bad = copy.deepcopy(good)
        bad["attempts"][0]["revision"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "attempt_contract"):
            a.validate_result(bad, source, pin, prepared)
        bad = copy.deepcopy(good)
        bad["mp3_sha256"] = "2" * 64
        with self.assertRaisesRegex(ValueError, "source_or_status"):
            a.validate_result(bad, source, pin, prepared)

    def test_partial_and_changed_audio_results_are_preserved_without_false_completion(self):
        jobs = [job("en", "Water."), job("ko", "물.")]
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            clips, results = root / "clips", root / "results"
            clips.mkdir(); results.mkdir()
            inventory = []
            for source in jobs:
                receipt, audio = pair_for(source)
                (clips / (source["id"] + ".mp3")).write_bytes(audio)
                (clips / (source["id"] + ".receipt.json")).write_bytes(receipt)
                inventory.append(dict(id=source["id"], mp3_sha256=c.sha(audio), receipt_sha256=c.sha(receipt)))
            jobs_path, prepared_path = root / "jobs.json", root / "prepared.json"
            jobs_hash = c.write_json(jobs_path, jobs)
            prepared = dict(schema=a.PREPARED_SCHEMA, complete=True, expected=2, clips=inventory,
                            jobs_sha256=jobs_hash, recognizer_sha256=c.sha((a.ROOT / "asr-audit.py").read_bytes()),
                            model_names=["small", "turbo"], model_pins=a.recognizer.MODELS,
                            request_id="fixture", request_sha256="a" * 64, corpus_sha256="b" * 64,
                            source_corpus_sha256="c" * 64, phase="reuse", shard=0, shards=80)
            c.write_json(prepared_path, prepared)
            c.write_json(results / (jobs[0]["id"] + ".asr.json"), result_for(jobs[0], inventory[0]["mp3_sha256"]))
            report = a.seal(prepared_path, jobs_path, results, clips)
            self.assertFalse(report["complete"])
            self.assertEqual(report["checked"], 1)
            self.assertEqual(report["pending_ids"], [jobs[1]["id"]])
            self.assertFalse(report["publication_allowed"])
            c.write_json(results / (jobs[1]["id"] + ".asr.json"),
                         result_for(jobs[1], inventory[1]["mp3_sha256"], "불", "review_required", False))
            report = a.seal(prepared_path, jobs_path, results, clips)
            self.assertTrue(report["complete"])
            self.assertEqual(report["statuses"], {"matched": 1, "review_required": 1})
            self.assertFalse(report["automatic_approval"])
            target = clips / (jobs[0]["id"] + ".mp3")
            target.write_bytes(target.read_bytes() + b"changed")
            report = a.seal(prepared_path, jobs_path, results, clips)
            self.assertFalse(report["complete"])
            self.assertEqual(report["checked"], 1)
            self.assertEqual(report["invalid_results"][0]["id"], jobs[0]["id"])


if __name__ == "__main__":
    unittest.main()
