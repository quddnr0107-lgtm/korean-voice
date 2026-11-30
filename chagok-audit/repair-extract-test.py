"""Codec, donor provenance, timestamp boundaries and blind-model isolation."""
from __future__ import annotations
import copy
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

x = importlib.import_module("repair-extract")
c, renderer = x.c, x.renderer


class RecognitionInterface(unittest.TestCase):
    def test_real_wrapper_calls_audio_only_word_api_and_consumes_lazy_segments(self):
        calls = []
        class Engine:
            def transcribe(self, audio, **options):
                calls.append((audio, options))
                return iter([SimpleNamespace(text=" A vole.", words=[
                    SimpleNamespace(word=" A", start=.04, end=.2, probability=.9),
                    SimpleNamespace(word=" vole.", start=.2, end=.6, probability=.9)])]), None
        wrapper = object.__new__(x.WhisperCPU); wrapper.engine = Engine()
        result = wrapper.recognize(Path("actual-donor.mp3"), True)
        self.assertEqual(result["text"], "A vole.")
        self.assertEqual(len(result["words"]), 2)
        self.assertEqual(calls[0][0], "actual-donor.mp3")
        options = calls[0][1]
        self.assertTrue(options["word_timestamps"])
        self.assertEqual(options["language"], "en")
        self.assertFalse(options["condition_on_previous_text"])
        self.assertTrue(all(options[k] is None for k in ("initial_prompt", "prefix", "hotwords")))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class ExcerptBoundaries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.sources = self.root / "sources"; self.sources.mkdir()
        self.target = dict(id=c.job_id("en", "Vole."), lang="en", language="English", text="Vole.")
        self.donor = dict(id=c.job_id("en", "There is a vole."), lang="en", language="English", text="There is a vole.")
        self.path = self.sources / (self.donor["id"] + ".mp3")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
            "sine=frequency=440:sample_rate=24000:duration=1.6", "-ac", "1", "-ar", "24000",
            "-c:a", "libmp3lame", "-b:a", "48k", str(self.path)], check=True, capture_output=True)
        renderer.checkpoint_receipt(self.donor, self.sources,
            dict(blocked=False, sample_rate=24000, samples=38400, seconds=1.6),
            dict(natural_eos=True), 0.0, 1, "a" * 64)
        receipt_path = self.sources / (self.donor["id"] + ".receipt.json")
        self.donor.update(mp3_sha256=c.sha(self.path.read_bytes()), mp3_bytes=self.path.stat().st_size,
            receipt_sha256=c.sha(receipt_path.read_bytes()), recipe_sha256=renderer.digest(renderer.recipe_for("English", self.donor)))
        self.original_receipt = receipt_path.read_bytes(); self.original_mp3 = self.path.read_bytes()
        self.source = x.source_pair(self.sources, self.donor)
        self.pcm = x.decode_pcm(self.path); self.version = x.ffmpeg_version()
        self.aligned = dict(text="There is a vole.", words=[
            dict(word="There", start=0.04, end=0.20, probability=0.99),
            dict(word=" is", start=0.20, end=0.40, probability=0.99),
            dict(word=" a", start=0.40, end=0.78, probability=0.99),
            dict(word=" vole.", start=0.80, end=1.16, probability=0.99)])
        self.bounds = x.aligned_word(self.target, self.donor, self.aligned, len(self.pcm) // 2)
        self.cut = x.cut_range(self.bounds, 60, len(self.pcm) // 2)
        self.request_sha = "b" * 64; self.alignment_sha = "c" * 64

    def tearDown(self):
        x.untouched(); self.tmp.cleanup()

    def excerpt(self):
        return x.write_excerpt(self.root, self.request_sha, self.target, self.source, self.pcm,
                               self.alignment_sha, self.cut, self.version)

    def verify(self, directory):
        return x.verify_excerpt(directory, self.request_sha, self.target, self.source, self.pcm,
                                self.alignment_sha, self.cut, self.version)

    def test_real_48k_codec_exact_pcm_interval_and_original_receipt_are_preserved(self):
        directory, receipt = self.excerpt(); proof = self.verify(directory)
        raw_cut = self.pcm[self.cut["start_sample"] * 2:self.cut["end_sample"] * 2]
        self.assertEqual(self.cut["start_sample"], int(0.78 * 24000))  # 60ms padding clamped at previous word.
        self.assertEqual(receipt["derived_pcm"]["sha256"], c.sha(raw_cut))
        self.assertEqual(receipt["decoded_output_pcm"]["samples"], len(raw_cut) // 2)
        self.assertLess(receipt["decoded_output_pcm"]["samples"], 24000)  # Legitimate subsecond words.
        self.assertEqual(receipt["encoding"], x.ENCODING)
        self.assertEqual(receipt["cut"]["edge_fade_samples"], 0)
        self.assertEqual(proof["mp3_sha256"], receipt["encoded_mp3"]["sha256"])
        self.assertEqual(receipt["donor"]["recipe"]["speaker"], "Sohee")
        self.assertFalse(receipt["target_tts_receipt_created"])
        self.assertFalse(receipt["natural_eos_claimed"])
        self.assertFalse((directory / (self.target["id"] + ".receipt.json")).exists())
        self.assertIsNone(x.storage.ready_pair(directory, self.target))
        self.assertEqual(self.path.read_bytes(), self.original_mp3)
        self.assertEqual((self.sources / (self.donor["id"] + ".receipt.json")).read_bytes(), self.original_receipt)
        self.assertEqual(x.source_pair(self.sources, self.donor), self.source)

    def test_word_and_neighbor_guards_reject_extra_words_overlaps_nan_and_long_input(self):
        for change in (lambda v: v.update(text="There is a bowl."),
                       lambda v: v["words"][-1].update(start=0.70),
                       lambda v: v["words"][-1].update(end=float("nan")),
                       lambda v: v["words"][-1].update(end=1.61),
                       lambda v: v["words"][-1].update(word="vole vole")):
            value = copy.deepcopy(self.aligned); change(value)
            with self.assertRaises(ValueError):
                x.aligned_word(self.target, self.donor, value, len(self.pcm) // 2)
        with self.assertRaisesRegex(ValueError, "over_30"):
            x.aligned_word(self.target, self.donor, self.aligned, 30 * 24000 + 1)
        bad = dict(self.bounds, previous_word_end_sample=self.bounds["word_start_sample"] + 1)
        with self.assertRaisesRegex(ValueError, "cut_input_bounds"):
            x.cut_range(bad, 20, len(self.pcm) // 2)
        repeated = dict(self.donor, text="A vole and a vole.")
        repeated_alignment = dict(text=repeated["text"], words=[dict(word=w, start=i * .1,
            end=(i + 1) * .1, probability=.9) for i, w in enumerate(["A", "vole", "and", "a", "vole."])])
        with self.assertRaisesRegex(ValueError, "not_unique"):
            x.aligned_word(self.target, repeated, repeated_alignment, len(self.pcm) // 2)

    def test_shared_decimal_timestamp_boundary_is_not_shifted_into_neighbor(self):
        value = copy.deepcopy(self.aligned)
        value["words"][-2]["end"] = value["words"][-1]["start"] = .80
        bounds = x.aligned_word(self.target, self.donor, value, len(self.pcm) // 2)
        cut = x.cut_range(bounds, 60, len(self.pcm) // 2)
        self.assertEqual(cut["start_sample"], 19200)
        self.assertEqual(cut["previous_word_end_sample"], 19200)

    def test_receipt_binds_donor_model_target_sample_range_and_actual_mp3(self):
        directory, receipt = self.excerpt(); path = directory / (self.target["id"] + ".derivation.json")
        for mutate in (lambda v: v["target"].update(text="Voles."),
                       lambda v: v["donor"].update(model_asset_manifest_sha256="d" * 64),
                       lambda v: v["donor"]["recipe"].update(speaker="Other"),
                       lambda v: v["cut"].update(start_sample=v["cut"]["start_sample"] - 1),
                       lambda v: v.update(alignment_sha256="d" * 64)):
            changed = copy.deepcopy(receipt); mutate(changed); c.write_json(path, changed)
            with self.assertRaisesRegex(ValueError, "binding_changed"):
                self.verify(directory)
        c.write_json(path, receipt)
        fake_receipt = directory / (self.target["id"] + ".receipt.json")
        fake_receipt.write_bytes(self.original_receipt)
        with self.assertRaisesRegex(ValueError, "must_not_create"):
            self.verify(directory)
        fake_receipt.unlink()
        audio = directory / (self.target["id"] + ".mp3"); audio.write_bytes(audio.read_bytes() + b"unexpected_metadata")
        with self.assertRaisesRegex(ValueError, "binding_changed"):
            self.verify(directory)
        path.unlink()
        with self.assertRaises((ValueError, OSError)):
            self.excerpt()  # An interrupted audio file cannot acquire a new invented provenance receipt.

    def prepare_fixture(self):
        self.case = dict(self.target, donors=[self.donor])
        self.plan = dict(corpus_sha256="d" * 64)
        c.write_json(self.root / "extract-prepared.json", dict(schema="chagok-bora-extract-prepared/v1", complete=True,
            request_sha256=self.request_sha, corpus_sha256=self.plan["corpus_sha256"],
            source_inventory_sha256=x.INVENTORY_SHA, source_asr_collection_sha256=x.COLLECTION_SHA,
            sources=[self.source], artifacts=[], **x.NO_ACTION))
        return patch.object(x, "request", return_value=(self.request_sha, dict(artifacts=[]), self.plan,
            {self.target["id"]: self.target}, {}, {self.target["id"]: self.case}))

    def test_models_load_once_both_always_run_blind_and_disagreements_remain(self):
        calls, loads = [], []; fixture = self
        class Engine:
            def __init__(self, unused, name):
                self.name = name; loads.append(name)
            def recognize(self, path, timestamps=False):
                calls.append((self.name, Path(path).name, timestamps))
                if timestamps:
                    self_check = Path(path).name == fixture.donor["id"] + ".mp3"
                    assert self_check
                    return copy.deepcopy(fixture.aligned)
                return dict(text="Vole." if self.name == "turbo" else "Bowl.", words=[])
        with self.prepare_fixture():
            report = x.run("unused", "unused", self.root, "unused", engine_factory=Engine)
        self.assertTrue(report["complete"])
        self.assertEqual(loads, ["turbo", "small"])
        self.assertEqual([a[0] for a in calls], ["turbo", "turbo", "turbo", "small", "small"])
        self.assertEqual([a[2] for a in calls], [True, False, False, False, False])
        self.assertEqual(report["candidate_statuses"], {"review_required": 2})
        for item in report["records"]:
            self.assertEqual(set(item["asr"]), {"small", "turbo"})
            self.assertFalse(item["automatic_approval"])
            self.assertFalse(item["production_eligible"])
        self.assertEqual(self.path.read_bytes(), self.original_mp3)

    def test_nonliteral_full_donor_is_deferred_without_extracting_or_approving(self):
        class Engine:
            def __init__(self, unused, name):
                pass
            def recognize(self, path, timestamps=False):
                return dict(text="There is a bowl.", words=[])
        with self.prepare_fixture():
            report = x.run("unused", "unused", self.root, "unused", engine_factory=Engine)
        self.assertTrue(report["complete"])  # Terminal diagnostic, not successful extraction.
        self.assertFalse(report["all_donors_extracted"])
        self.assertEqual(report["donor_statuses"], {"deferred": 1})
        self.assertEqual(report["candidates"], 0)
        self.assertFalse(list(self.root.glob("excerpt-*")))
        self.assertTrue(all(report[k] is v for k, v in x.NO_ACTION.items()))

    def test_original_receipt_or_mp3_hash_must_match_authenticated_inventory(self):
        for key in ("receipt_sha256", "mp3_sha256"):
            donor = dict(self.donor, **{key: "f" * 64})
            with self.assertRaisesRegex(ValueError, "original_pair_changed"):
                x.source_pair(self.sources, donor)
        bad = dict(self.donor, recipe_sha256="f" * 64)
        with self.assertRaisesRegex(ValueError, "original_decode_or_model"):
            x.source_pair(self.sources, bad)

    def test_original_asr_must_be_in_sealed_current_shard_and_bound_to_actual_mp3(self):
        directory = self.root / "evidence"; directory.mkdir()
        job = x.identity(self.donor); ident = job["id"]; current = {ident: job}
        plan = dict(corpus_sha256="d" * 64)
        jobs_sha = c.write_json(directory / "jobs.json", [job])
        pin = {key: self.donor[key] for key in ("id", "mp3_sha256", "receipt_sha256", "mp3_bytes")}
        prepared = dict(schema=x.full.PREPARED_SCHEMA, complete=True, automatic_approval=False,
            version=c.VERSION, request_id="fixture", request_sha256=x.SOURCE_REQUEST_SHA,
            workflow_source_commit=x.SOURCE_COMMIT, workflow_run_id=str(x.SOURCE_RUN),
            corpus_sha256=plan["corpus_sha256"], source_corpus_sha256=c.BASE_CORPUS_SHA,
            phase="reuse", shard=0, shards=80, expected=1, jobs_sha256=jobs_sha,
            model_pins=x.asr.MODELS, model_names=["small", "turbo"], runtime=x.full.RUNTIME, settings=x.full.SETTINGS,
            recognizer_sha256=c.sha((x.ROOT / "asr-audit.py").read_bytes()), clips=[pin])
        prepared_sha = c.write_json(directory / "prepared.json", prepared)
        result = dict(id=ident, language="en", source=job["text"], source_sha256=ident,
            mp3_sha256=pin["mp3_sha256"], prompt_used=False, status="matched",
            attempts=[dict(model="small", revision=x.asr.MODELS["small"]["revision"], text="There is a vole.",
                           exact_normalized=True, same_reading=True, character_errors=0, cer=0.0)])
        path = directory / "results" / (ident + ".asr.json"); c.write_json(path, result)
        checked = x.full.validate_result(result, job, pin, prepared)
        sealed = dict(prepared, schema=x.full.SEALED_SCHEMA, publication_allowed=False, prompt_used=False,
            prepared_sha256=prepared_sha, checked=1, pending_ids=[], invalid_results=[],
            results=[checked], statuses={"matched": 1}, reported_statuses={"matched": 1}, languages={"en": 1})
        c.write_json(directory / "results" / "sealed-summary.json", sealed)
        spec = dict(head_sha=x.SOURCE_COMMIT, run_id=x.SOURCE_RUN, shard=0)
        with patch.object(x.full, "phase_sources", return_value=(c.BASE_CORPUS_SHA, current, current, 80)):
            _, proofs = x.artifact_proof(directory, spec, plan, current, {}, current)
            self.assertEqual(proofs[ident]["pin"]["receipt_sha256"], self.donor["receipt_sha256"])
            c.write_json(path, dict(result, mp3_sha256="f" * 64))
            with self.assertRaisesRegex(ValueError, "source_or_status_invalid"):
                x.artifact_proof(directory, spec, plan, current, {}, current)
            c.write_json(path, result)
            rejected = dict(sealed, checked=0, complete=False, pending_ids=[ident], results=[],
                statuses={}, reported_statuses={}, languages={}, invalid_results=[dict(id=ident, reason="input_changed")])
            c.write_json(directory / "results" / "sealed-summary.json", rejected)
            with self.assertRaisesRegex(ValueError, "unsealed"):
                x.artifact_proof(directory, spec, plan, current, {}, current)


if __name__ == "__main__":
    unittest.main()
