"""Candidate safety/transport tests: synthetic PCM, real loopback HTTP, no model/GPU."""
import contextlib
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from unittest.mock import patch

import park_sojeong_acceleration as a


def synthetic_wave():
    return [0.1 * math.sin(index / 12) for index in range(a.FRAME_SAMPLES * 2)]


def serving_identity(engine="vllm-omni"):
    _, profile = a.frozen_voice()
    return {"schema": a.IDENTITY_SCHEMA, "engine": engine, "model_repository": a.MODEL,
            "model_revision": a.REVISION, "profile_sha256": a.PROFILE_HASH,
            "model_files": profile["model"]["files"],
            "served_model_id": a.MODEL + "@" + a.REVISION + "-synthetic-test",
            "resolved_sampling": {**profile["synthesis"]["options"], "top_k": 50,
                "repetition_penalty": 1.05, "subtalker_dosample": True,
                "subtalker_temperature": 0.9, "subtalker_top_k": 50, "subtalker_top_p": 1.0},
            "packages": {engine: {"version": "synthetic-test-only",
                                   "source_commit": a.ENGINE_COMMITS[engine]}}}


@contextlib.contextmanager
def http_fixture(engine="vllm-omni", termination=None, model_id=None, redirect=False):
    state = {"identity": serving_identity(engine), "posts": [], "gets": []}
    state["identity_raw"] = a.canonical(state["identity"])
    audio = a.encode_float_wav(synthetic_wave())

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send(self, raw, content_type, extra=None):
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(raw)))
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            state["gets"].append(self.path)
            if redirect:
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/must-not-follow")
                self.end_headers()
            elif self.path == "/v1/models":
                model = model_id or state["identity"]["served_model_id"]
                self.send(a.canonical({"data": [{"id": model}]}), "application/json")
            elif self.path == "/.well-known/park-sojeong-model.json":
                self.send(state["identity_raw"], "application/json")
            else:
                self.send_error(404)

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state["posts"].append(json.loads(body))
            if self.path != "/v1/audio/speech":
                self.send_error(404)
                return
            default = {"X-Audio-Truncated": "false"} if engine == "vllm-omni" else {"X-Finish-Reason": "stop"}
            self.send(audio, "audio/wav", default if termination is None else termination)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    state["origin"] = f"http://127.0.0.1:{server.server_port}"
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class CorpusTests(unittest.TestCase):
    def test_default_has_24_source_bound_samples_and_six_categories(self):
        corpus, profile = a.load_corpus()
        self.assertEqual(len(corpus["samples"]), 24)
        self.assertEqual(len({row["category"] for row in corpus["samples"]}), 6)
        self.assertEqual(profile["synthesis"]["seed"], 5192)
        self.assertEqual(profile["synthesis"]["speaker"], "Sohee")
        self.assertTrue(all(len(row["source_text"]) <= 220 for row in corpus["samples"]))
        self.assertEqual(corpus["corpus_sha256"], "ad2d12694990235c0dd498b02a69f4eca544133fb1c2a3e68773a29b1ce75048")

    def test_corpus_edit_invalidates_digest_and_sample_binding(self):
        corpus, _ = a.load_corpus()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "corpus.json"
            corpus["samples"][0]["spoken_text"] = "달라진 문장입니다."
            a.write_json(path, corpus)
            with self.assertRaisesRegex(a.CandidateError, "corpus_digest"):
                a.load_corpus(path)
            corpus["corpus_sha256"] = a.identity({k: v for k, v in corpus.items() if k != "corpus_sha256"})
            a.write_json(path, corpus)
            with self.assertRaisesRegex(a.CandidateError, "text_digest"):
                a.load_corpus(path)

    def test_canonical_plan_is_rebuilt_before_selecting_24_chunks(self):
        voice, _ = a.frozen_voice()
        source = "\n".join("이 문장은 음성 비교를 위한 예시입니다." for _ in range(30)).encode()
        plan = voice.make_plan(source, "DR-001")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            a.write_json(path, plan)
            corpus = a.corpus_from_plans([path], 24)
            self.assertEqual(corpus["samples"][0]["sample_id"], "DR-001:c00000")
            self.assertEqual(corpus["samples"][-1]["sample_id"], "DR-001:c00029")
            self.assertEqual(len(corpus["samples"]), 24)
            plan["chunks"][0]["spoken_text"] = "원문과 다른 문장입니다."
            a.write_json(path, plan)
            with self.assertRaises(ValueError):
                a.corpus_from_plans([path])


class AudioTests(unittest.TestCase):
    def test_float_wav_roundtrip_and_pcm16_response(self):
        raw = a.encode_float_wav(synthetic_wave())
        values, stats = a.decode_wav(raw)
        self.assertEqual(stats["samples"], 3840)
        self.assertEqual(stats["seconds"], 0.16)
        pcm = struct.pack("<" + "h" * len(values), *(int(v * 32767) for v in values))
        fmt = struct.pack("<HHIIHH", 1, 1, 24000, 48000, 2, 16)
        chunks = b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(pcm)) + pcm
        pcm_wav = b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WAVE" + chunks
        _, decoded = a.decode_wav(pcm_wav)
        self.assertEqual(decoded["samples"], 3840)

    def test_partial_nonfinite_silent_and_wrong_rate_audio_fail_closed(self):
        raw = a.encode_float_wav(synthetic_wave())
        wrong_rate = bytearray(raw)
        struct.pack_into("<I", wrong_rate, 24, 22050)
        invalid = [raw[:-1], bytes(wrong_rate), a.encode_float_wav([float("nan")] * 1920),
                   a.encode_float_wav([0.0] * 1920), a.encode_float_wav([0.1] * 100)]
        for data in invalid:
            with self.subTest(size=len(data)), self.assertRaises(a.CandidateError):
                a.decode_wav(data)

    def test_natural_eos_requires_observed_padding_and_decoder_frame_count(self):
        good = a.check_batch_eos([14, 23, 2150, 0, 0], 0, 2)
        self.assertEqual(good["expected_samples"], 3840)
        self.assertEqual(good["sequence_tokens"], 3)
        failures = [([14, 23], 0, 2, False), ([14] * 899 + [2150], 0, 899, False),
                    ([14, 2150, 19], 0, 1, False), ([14, 2150], None, 1, False),
                    ([14, 2150], 0, 2, False), ([14, 2150], 0, 1, True)]
        for args in failures:
            with self.subTest(args=args[-2:]), self.assertRaises(a.CandidateError):
                a.check_batch_eos(*args)


class EndpointTests(unittest.TestCase):
    def test_remote_endpoint_needs_exact_https_allowlist(self):
        self.assertEqual(a.validate_origin("http://127.0.0.1:8000/"), "http://127.0.0.1:8000")
        self.assertEqual(a.validate_origin("https://gpu.example.test", ["https://gpu.example.test"]),
                         "https://gpu.example.test")
        invalid = ["https://gpu.example.test", "http://gpu.example.test", "http://localhost:8000",
                   "https://user:pass@gpu.example.test", "https://gpu.example.test/evil", "file:///tmp/model"]
        for url in invalid:
            with self.subTest(url=url), self.assertRaises(a.CandidateError):
                a.validate_origin(url)

    def test_identity_revision_and_each_weight_hash_must_match(self):
        _, profile = a.load_corpus()
        good = serving_identity()
        self.assertEqual(a.validate_serving_identity(good, "vllm-omni", profile), good)
        for field, wrong in [("model_revision", "a" * 40), ("engine", "sglang-omni"),
                             ("profile_sha256", "a" * 64), ("model_repository", "other/model")]:
            bad = copy.deepcopy(good)
            bad[field] = wrong
            with self.subTest(field=field), self.assertRaises(a.CandidateError):
                a.validate_serving_identity(bad, "vllm-omni", profile)
        bad = copy.deepcopy(good)
        bad["model_files"]["model.safetensors"]["sha256"] = "0" * 64
        with self.assertRaises(a.CandidateError):
            a.validate_serving_identity(bad, "vllm-omni", profile)

    def test_real_http_posts_exact_voice_instruction_seed_and_residual_parameters(self):
        corpus, profile = a.load_corpus()
        for engine in ("vllm-omni", "sglang-omni"):
            with self.subTest(engine=engine), http_fixture(engine) as fixture:
                backend = a.HTTPBackend(engine, fixture["origin"], profile, fixture["identity"])
                results, timing = backend.generate(corpus["samples"][:2])
                self.assertEqual(len(results), 2)
                self.assertGreater(timing["generation_seconds"], 0)
                self.assertTrue(all(row["eos"]["natural_eos"] for row in results))
                for payload in fixture["posts"]:
                    self.assertEqual(payload["instructions"], profile["synthesis"]["instruct"])
                    self.assertEqual((payload["voice"], payload["language"], payload["seed"]), ("Sohee", "Korean", 5192))
                    self.assertEqual(payload["max_new_tokens"], 900)
                    self.assertEqual(payload["temperature"], 0.8)
                    self.assertFalse(payload["stream"])
                    if engine == "vllm-omni":
                        self.assertEqual(payload["extra_params"]["top_p"], 0.9)
                        self.assertEqual(payload["extra_params"]["subtalker_sampling_params"]["temperature"], 0.9)
                    else:
                        self.assertEqual(payload["stage_params"]["tts_engine"]["subtalker_temperature"], 0.9)

    def test_http200_without_explicit_natural_stop_never_passes(self):
        cases = [("vllm-omni", {}), ("vllm-omni", {"x-audio-truncated": "true"}),
                 ("vllm-omni", {"x-audio-truncated": "false", "x-finish-reason": "length"}),
                 ("sglang-omni", {}), ("sglang-omni", {"x-finish-reason": "unknown"}),
                 ("sglang-omni", {"x-finish-reason": "length"})]
        for engine, headers in cases:
            with self.subTest(engine=engine, headers=headers), self.assertRaises(a.CandidateError):
                a.response_eos(engine, headers, 3840)

    def test_wrong_live_model_is_blocked_before_manuscript_post(self):
        _, profile = a.load_corpus()
        with http_fixture(model_id="wrong-model") as fixture:
            with self.assertRaisesRegex(a.CandidateError, "not_observed"):
                a.HTTPBackend("vllm-omni", fixture["origin"], profile, fixture["identity"])
            self.assertEqual(fixture["posts"], [])

    def test_redirect_is_refused(self):
        with http_fixture(redirect=True) as fixture:
            with self.assertRaisesRegex(a.CandidateError, "redirect_refused"):
                a.http_request(fixture["origin"], "/v1/models")
            self.assertEqual(fixture["gets"], ["/v1/models"])

    def test_http_response_with_missing_truncation_is_rejected_after_real_post(self):
        corpus, profile = a.load_corpus()
        with http_fixture(termination={}) as fixture:
            backend = a.HTTPBackend("vllm-omni", fixture["origin"], profile, fixture["identity"])
            with self.assertRaisesRegex(a.CandidateError, "truncation_flag"):
                backend.generate(corpus["samples"][:1])
            self.assertEqual(len(fixture["posts"]), 1)

    def test_managed_commands_select_one_engine_and_never_bind_public(self):
        vllm = a.server_command("vllm-omni", "/env/bin/vllm", "/weights", "pinned", 8000, "/config.yaml")
        sg = a.server_command("sglang-omni", "/env/bin/sgl-omni", "/weights", "pinned", 8001)
        self.assertEqual(vllm[:3], ["/env/bin/vllm", "serve", "/weights"])
        self.assertIn("--omni", vllm)
        self.assertEqual(sg[:4], ["/env/bin/sgl-omni", "serve", "--model-path", "/weights"])
        for command in (vllm, sg):
            self.assertEqual(command[command.index("--host") + 1], "127.0.0.1")
            self.assertNotIn("0.0.0.0", command)

    def test_managed_server_starts_one_real_child_and_cleans_it_on_context_exit(self):
        _, profile = a.load_corpus()
        server_code = (
            "import json,sys\n"
            "from http.server import BaseHTTPRequestHandler,HTTPServer\n"
            "class H(BaseHTTPRequestHandler):\n"
            " def log_message(self,*a): pass\n"
            " def do_GET(self):\n"
            "  raw=json.dumps({'data':[{'id':sys.argv[1]}]}).encode()\n"
            "  self.send_response(200); self.send_header('Content-Length',str(len(raw)))\n"
            "  self.end_headers(); self.wfile.write(raw)\n"
            "HTTPServer(('127.0.0.1',int(sys.argv[2])),H).serve_forever()\n"
        )
        launched = []
        original_popen = subprocess.Popen

        def launch(*args, **kwargs):
            process = original_popen(*args, **kwargs)
            launched.append(process)
            return process

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(a, "verify_model_files", return_value={"model_repository": a.MODEL,
                 "model_revision": a.REVISION, "model_files": profile["model"]["files"]}), \
             patch.object(a, "resolved_sampling", return_value=serving_identity()["resolved_sampling"]), \
             patch.object(a, "engine_packages", return_value=serving_identity()["packages"]), \
             patch.object(a, "server_command", side_effect=lambda engine, exe, model, served, port, config:
                          [sys.executable, "-c", server_code, served, str(port)]), \
             patch.object(a.subprocess, "Popen", side_effect=launch):
            with a.managed_server("vllm-omni", "/synthetic-weights", profile, Path(tmp),
                                  sys.executable, startup_timeout=5) as (endpoint, ident):
                self.assertTrue(endpoint.startswith("http://127.0.0.1:"))
                self.assertIn(a.REVISION, ident["served_model_id"])
                self.assertIsNone(launched[0].poll())
                self.assertTrue((Path(tmp) / "server-identity.json").exists())
            self.assertEqual(len(launched), 1)
            self.assertIsNotNone(launched[0].poll())

    def test_native_missing_cuda_has_no_silent_cpu_fallback(self):
        _, profile = a.load_corpus()
        torch = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False))
        qwen = types.SimpleNamespace(Qwen3TTSModel=object())
        with patch.dict(sys.modules, {"torch": torch, "qwen_tts": qwen}), \
             patch.object(a, "verify_model_files") as weights:
            with self.assertRaisesRegex(a.CandidateError, "cuda_unavailable_no_cpu_fallback"):
                a.NativeBackend("/synthetic-model", profile)
            weights.assert_not_called()


class SyntheticBackend:
    metadata = {"synthetic_test_only": True}
    sampling = serving_identity()["resolved_sampling"]

    def __init__(self, fail_call=None):
        self.calls = 0
        self.fail_call = fail_call

    def generate(self, rows):
        self.calls += 1
        if self.calls == self.fail_call:
            raise a.CandidateError("synthetic_truncation")
        samples = synthetic_wave()
        result = {"wav": a.encode_float_wav(samples), "signal": a.signal_summary(samples),
                  "eos": a.check_batch_eos([7, 8, 2150], 0, 2), "request_seconds": 0.1}
        return [copy.deepcopy(result) for _ in rows], {"generation_seconds": 0.1}


class BenchmarkTests(unittest.TestCase):
    def test_all_24_samples_complete_in_modes_1_2_4_without_quality_promotion(self):
        corpus, profile = a.load_corpus()
        with tempfile.TemporaryDirectory() as tmp:
            result = a.benchmark(SyntheticBackend(), "native-cuda", corpus, profile, Path(tmp))
            self.assertEqual([len(mode["rows"]) for mode in result["modes"]], [24, 24, 24])
            self.assertEqual([len(mode["calls"]) for mode in result["modes"]], [24, 12, 6])
            self.assertTrue(all(mode["complete"] for mode in result["modes"]))
            self.assertFalse(result["quality_approval"])
            self.assertFalse(result["activation"])
            self.assertFalse(result["production_eligible"])
            text = (Path(tmp) / "summary.json").read_text()
            self.assertNotIn(corpus["samples"][0]["source_text"], text)
            recipe = a.read_json(Path(tmp) / "batch4/candidate-recipe.json")
            self.assertFalse(recipe["per_paragraph_rng_equivalence_claimed"])

    def test_partial_failure_keeps_committed_prefix_and_no_speed_ratio(self):
        corpus, profile = a.load_corpus()
        with tempfile.TemporaryDirectory() as tmp:
            # Warmup succeeds, first row succeeds, next row fails without reroll.
            backend = SyntheticBackend(fail_call=3)
            with self.assertRaisesRegex(a.CandidateError, "synthetic_truncation"):
                a.benchmark(backend, "native-cuda", corpus, profile, Path(tmp))
            report = a.read_json(Path(tmp) / "summary.json")
            self.assertEqual(backend.calls, 3)
            self.assertEqual(len(report["modes"][0]["rows"]), 1)
            self.assertFalse(report["modes"][0]["complete"])
            self.assertNotIn("observed_rtf_ratio_to_first_mode", report["modes"][0])
            self.assertEqual(report["status"], "blocked_incomplete_no_speed_or_quality_claim")
            self.assertTrue((Path(tmp) / "batch1/000.wav").exists())

    def test_cli_runs_real_http_requests_and_writes_actual_candidate_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp, http_fixture() as fixture:
            output = Path(tmp) / "http-trial"
            result = subprocess.run([sys.executable, str(Path(a.__file__)), "benchmark",
                "--engine", "vllm-omni", "--endpoint", fixture["origin"],
                "--identity-sha256", a.digest(fixture["identity_raw"]), "--sizes", "1",
                "--output", str(output)], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(len(fixture["posts"]), 25)  # one measured-mode warmup + 24 samples
            report = a.read_json(output / "summary.json")
            self.assertTrue(report["modes"][0]["complete"])
            self.assertEqual(len(list((output / "concurrency1").glob("*.wav"))), 24)
            self.assertFalse(report["quality_approval"])

    def test_cli_identity_digest_mismatch_blocks_before_any_generation(self):
        with tempfile.TemporaryDirectory() as tmp, http_fixture() as fixture:
            result = subprocess.run([sys.executable, str(Path(a.__file__)), "benchmark",
                "--engine", "vllm-omni", "--endpoint", fixture["origin"],
                "--identity-sha256", "0" * 64, "--sizes", "1",
                "--output", str(Path(tmp) / "blocked")], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 2)
            self.assertIn("server_identity_document_changed", result.stdout)
            self.assertEqual(fixture["posts"], [])

    def test_output_refuses_existing_or_repository_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(a.CandidateError, "fresh_output"):
                a.output_directory(tmp)
        with self.assertRaisesRegex(a.CandidateError, "outside_repository"):
            a.output_directory(a.ROOT / "should-not-exist-candidate")


if __name__ == "__main__":
    unittest.main()
