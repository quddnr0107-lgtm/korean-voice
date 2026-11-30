"""Typed approval/union integration using real local MP3s and synthetic ASR.

Only model inference and immutable pilot request scope are fixtures. Codec,
receipt, explicit decisions, document byte hashes, union, inventory and QA
validators are the production implementations. No network calls are made.
"""
from __future__ import annotations
import contextlib
import copy
import importlib
import io
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

a = importlib.import_module("repair-clarity-approve")
x, r, c = a.x, a.r, a.c
u = importlib.import_module("repair-union")
legacy = importlib.import_module("repair-overlay")
legacy_run = importlib.import_module("repair-run")
final = importlib.import_module("bake-final-release")
qa = importlib.import_module("build-spoken-qa")
fixture = importlib.import_module("repair-clarity-test")


def asr_raw(job, audio_sha, model, text=None):
    text = job["text"] if text is None else text
    return c.encoded(dict(id=job["id"], language=job["lang"], source=job["text"], source_sha256=job["id"],
        mp3_sha256=audio_sha, prompt_used=False, attempts=[dict(model=model, revision=r.asr.MODELS[model]["revision"],
        text=text, exact_normalized=r.asr.normalized(text) == r.asr.normalized(job["text"]))]))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class TypedApprovalTests(unittest.TestCase):
    def setUp(self):
        self.base = fixture.ClarityBoundaries()
        self.base.setUp()
        self.root, self.job, self.case = self.base.root, self.base.job, self.base.case
        self.baseline, self.candidates = self.base.baseline, self.base.output
        self.jobs = {self.job["id"]: self.job}
        self.seed_job = dict(id=c.job_id("en", "Map."), lang="en", language="English", text="Map.")
        self.jobs[self.seed_job["id"]] = self.seed_job
        self.plan_sha = "d" * 64
        self.plan = dict(corpus_sha256="b" * 64, reviewed_input_sha256="e" * 64,
                         delta_corpus_sha256="a" * 64, sentences_sha256="f" * 64, reuse_candidates=2, new_clips=0)
        self.plan_patch = patch.object(c, "verify_plan", return_value=(self.plan_sha, self.plan, self.jobs, {}, {}))
        self.plan_patch.start(); self.addCleanup(self.plan_patch.stop)
        self.request_path = self.root / "clarity-request.json"
        request = dict(plan_sha256=self.plan_sha, recognizer_sha256=c.sha((r.ROOT / "asr-audit.py").read_bytes()),
                       cases=[self.case])
        self.request_path.write_text(json.dumps(request, ensure_ascii=False, indent=3) + "\n\n")
        self.request_sha = c.sha(self.request_path.read_bytes())
        self.frozen_patch = patch.object(a, "CLARITY_REQUEST_SHA", self.request_sha)
        self.frozen_patch.start(); self.addCleanup(self.frozen_patch.stop)
        self.scope_patch = patch.object(x, "request", return_value=(self.request_sha, request, self.plan, self.jobs,
                                                                   {self.job["id"]: self.case}))
        self.scope_patch.start(); self.addCleanup(self.scope_patch.stop)
        self.artifact = dict(artifact_id=201, run_id=101, head_sha="3" * 40, name="clarity-fixture",
                             workflow_path=a.WORKFLOW, sha256="6" * 64, bytes=1000)
        _, base = c.read_json(self.candidates / "clarity-baseline.json")
        base.update(request_sha256=self.request_sha, corpus_sha256=self.plan["corpus_sha256"],
                    workflow_source_commit=self.artifact["head_sha"], workflow_run_id=str(self.artifact["run_id"]))
        c.write_json(self.candidates / "clarity-baseline.json", base)
        for selected in self.case["variants"]:
            self.base.candidate(selected)
        class Engine:
            def __init__(self, unused, name):
                pass
            def transcribe(self, path, language):
                return "Vole."
        self.audit = x.audit(self.request_path, self.root, self.candidates, "unused", engine_factory=Engine)
        selected = self.audit["records"][0]
        self.review = dict(schema=a.REVIEW_SCHEMA, reviewer="assistant", automatic_approval=False,
            manual_listening_claimed=False, request_sha256=self.request_sha, clarity_script_sha256=a.CLARITY_SCRIPT_SHA,
            audit_sha256=c.sha((self.candidates / "clarity-audit.json").read_bytes()),
            baseline_report_sha256=c.sha((self.candidates / "clarity-baseline.json").read_bytes()),
            candidate_artifact=self.artifact, decisions=[dict({k:selected[k] for k in a.DECISION_PINS},
                variant_kind="clarity", decision="approve", reason="Synthetic fixture: both exact recognizers, explicit selection.")])
        self.review_path = self.root / "clarity-review.json"
        self.review_path.write_text(json.dumps(self.review, ensure_ascii=False, indent=5) + "\n")
        self.clarity = self.root / "clarity-approved"
        self.clarity_result = a.approve(self.request_path, self.root, self.candidates, self.review_path, self.clarity,
                                        expected_artifact=self.artifact)
        self.seed = self.make_seed()

    def tearDown(self):
        self.base.tearDown()

    def make_seed(self):
        job = self.seed_job; root = self.root / "seed-candidates"
        self.write_clip(self.baseline, job)
        target = r.candidate_directory(root, 7319); self.write_clip(target, job, 7319)
        original_receipt = (self.baseline / (job["id"] + ".receipt.json")).read_bytes()
        case = dict(id=job["id"], source_sha256=r.renderer.source_hash(job), seeds=[7319],
            original_mp3_sha256=c.sha((self.baseline / (job["id"] + ".mp3")).read_bytes()),
            baseline_recipe_sha256=r.renderer.digest(r.renderer.recipe_for("English", job)))
        request = dict(schema=r.REQUEST_SCHEMA, version=c.VERSION, plan_sha256=self.plan_sha,
            corpus_sha256=self.plan["corpus_sha256"], reviewed_input_sha256=self.plan["reviewed_input_sha256"],
            renderer_sha256=c.BASE_RENDERER_SHA, recognizer_sha256=c.sha((r.ROOT / "asr-audit.py").read_bytes()),
            authorized_to_generate=True, candidate_only=True, automatic_approval=False, max_attempts_per_seed=1,
            asr_models=["small", "turbo"], always_run_both_asr=True, cases=[case])
        path = self.root / "seed-request.json"; path.write_text(json.dumps(request, indent=3) + "\n\n")
        request_sha = c.sha(path.read_bytes())
        c.write_json(root / "repair-baseline.json", dict(schema="chagok-bora-repair-baseline/v1", complete=True,
            request_sha256=request_sha, corpus_sha256=self.plan["corpus_sha256"], clips=[dict(id=job["id"],
                mp3_sha256=case["original_mp3_sha256"], receipt_sha256=c.sha(original_receipt),
                model_asset_manifest_sha256=self.base.assets)]))
        def transcribe(args):
            current = json.loads(Path(args.jobs).read_bytes())[0]
            audio = (Path(args.clips) / (current["id"] + ".mp3")).read_bytes()
            c.atomic(Path(args.output) / (current["id"] + ".asr.json"), asr_raw(current, c.sha(audio), args.model_names))
        with patch.object(r.asr, "transcribe", side_effect=transcribe):
            audit = legacy_run.audit(path, self.root, root, "unused")
        review_path = self.root / "seed-review.json"
        c.write_json(review_path, dict(schema="chagok-bora-repair-review/v1", request_sha256=request_sha,
            audit_sha256=c.sha((root / "repair-audit.json").read_bytes()), decisions=[dict(id=job["id"], seed=7319,
                mp3_sha256=audit["records"][0]["mp3_sha256"], decision="approve", reason="Existing seed fixture approval.")]))
        output = self.root / "seed-approved"
        legacy.approve(path, self.root, root, review_path, output)
        return output

    def write_clip(self, directory, job, seed=None):
        directory.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.base.audio_path, directory / (job["id"] + ".mp3"))
        with r.exact_seeds([] if seed is None else [(job, seed)]):
            r.renderer.checkpoint_receipt(job, directory, self.base.stats, dict(natural_eos=True), 0, 1, self.base.assets)

    def union_input(self, directory, name, number):
        return dict(name=name, kind="approved", sha256=c.sha((directory / "repair-overlay.json").read_bytes()),
            artifact=dict(artifact_id=300+number, run_id=200+number, head_sha="4"*40, name=name,
                          workflow_path=".github/workflows/fixture.yml", sha256=str(number+1)*64, bytes=1000))

    def prepare_union(self, *, typed=True, inputs=None):
        inputs = inputs or [(self.seed, "seed"), (self.clarity, "clarity")]
        self.work = self.root / "union-work"; self.work.mkdir()
        values = [self.union_input(directory, name, i) for i, (directory,name) in enumerate(inputs)]
        for i, (directory, _) in enumerate(inputs):
            shutil.copytree(directory, self.work / f"input-{i:03d}" / "artifact")
        request = dict(schema=u.TYPED_REQUEST_SCHEMA if typed else u.REQUEST_SCHEMA, version=c.VERSION,
            repository=u.REPOSITORY, plan_sha256=self.plan_sha, reviewed_input_sha256=self.plan["reviewed_input_sha256"],
            renderer_sha256=c.BASE_RENDERER_SHA, recognizer_sha256=c.sha((r.ROOT / "asr-audit.py").read_bytes()),
            authorized_to_union=True, approved_inputs_only=True, synthesis_allowed=False, automatic_approval=False,
            publication_approved=False, inputs=values)
        if typed:
            request.update(allowed_variant_kinds=["seed","clarity"], clarity_request_sha256=a.CLARITY_REQUEST_SHA,
                           clarity_script_sha256=a.CLARITY_SCRIPT_SHA)
        self.union_request = self.root / "union-request.json"; c.write_json(self.union_request, request)
        ctx = u.context(self.union_request, self.root / "data", "5"*40, 901)
        c.write_json(self.work / "union-fetch-receipt.json", dict(schema=u.FETCH_SCHEMA, **ctx["identity"], authenticated_artifact_pins=True))
        return ctx

    def run_union(self):
        self.mixed = self.root / "mixed"
        return u.union(self.union_request, self.root / "data", self.work, self.mixed, "5"*40, 901)

    def test_clarity_and_legacy_remain_separate_and_decision_binds_full_variant(self):
        _, entries, _ = r.load_overlay(self.clarity, self.clarity_result["overlay_sha256"], self.root)
        entry = entries[self.job["id"]]
        self.assertEqual(entry["variant_kind"], "clarity")
        with self.assertRaisesRegex(ValueError, "repair_request_contract"):
            r.request(self.request_path, self.root)
        with self.assertRaisesRegex(ValueError, "recipe"):
            r.candidate_pair(self.clarity, self.job, entry["seed"])
        wrong = copy.deepcopy(self.review); wrong["decisions"][0]["recipe_sha256"] = "0"*64
        c.write_json(self.review_path, wrong)
        with self.assertRaisesRegex(ValueError, "selected_candidate_not_exact_or_changed"):
            a.approve(self.request_path, self.root, self.candidates, self.review_path, self.root / "wrong")

    def test_actual_candidate_artifact_must_equal_review_pin(self):
        with self.assertRaisesRegex(ValueError, "candidate_artifact_changed"):
            a.approve(self.request_path, self.root, self.candidates, self.review_path, self.root / "wrong-artifact",
                      expected_artifact=dict(self.artifact, artifact_id=999))

    def test_both_actual_asr_results_required_even_if_all_hashes_and_review_are_rebound(self):
        selected = self.case["variants"][0]
        path = x.candidate_directory(self.candidates, selected) / "asr-turbo" / (self.job["id"] + ".asr.json")
        raw = asr_raw(self.job, self.audit["records"][0]["mp3_sha256"], "turbo", "Vole extra.")
        c.atomic(path, raw)
        self.audit["records"][0]["asr"]["turbo"] = r.check_asr(raw, self.job, self.audit["records"][0]["mp3_sha256"], "turbo")
        c.write_json(self.candidates / "clarity-audit.json", self.audit)
        self.review["audit_sha256"] = c.sha((self.candidates / "clarity-audit.json").read_bytes())
        c.write_json(self.review_path, self.review)
        with self.assertRaisesRegex(ValueError, "two_literal_exact_results_required"):
            a.approve(self.request_path, self.root, self.candidates, self.review_path, self.root / "bad-asr")

    def test_typed_union_preserves_exact_documents_codec_inventory_and_existing_qa_gate(self):
        self.prepare_union(); result = self.run_union()
        _, entries, _ = r.load_overlay(self.mixed, result["overlay_sha256"], self.root)
        self.assertEqual({row["variant_kind"] for row in entries.values()}, {"seed", "clarity"})
        _, canonical = c.read_json(self.mixed / "repair-request.json")
        sources = {row["name"]:row for row in canonical["sources"]}
        for name, directory in (("seed",self.seed),("clarity",self.clarity)):
            for document in a.DOCUMENTS:
                raw = (directory / document).read_bytes()
                self.assertEqual(sources[name]["documents"][document]["text"].encode(), raw)
                self.assertEqual(sources[name]["documents"][document]["sha256"], c.sha(raw))
        for job in (self.seed_job, self.job, self.seed_job):
            pair = r.approved_pair(self.mixed, job, entries, decode=True)
            self.assertEqual(c.sha(pair[1]), entries[job["id"]]["mp3_sha256"])
        inventory = dict(schema="chagok-bora-v2-restored/v1", complete=True, corpus_sha256=self.plan["corpus_sha256"],
            delta_corpus_sha256=self.plan["delta_corpus_sha256"], base_corpus_sha256=c.BASE_CORPUS_SHA,
            base_release_id=c.BASE_RELEASE_ID, staging_tag=final.STAGING, byte_and_recipe_verification=True,
            unique_clips=2, reused_clips=2, new_clips=0, clips=[])
        for ident in sorted(self.jobs):
            receipt,audio = r.storage.ready_pair(self.baseline, self.jobs[ident])
            inventory["clips"].append(dict(id=ident, origin="v1_reused", mp3_bytes=len(audio), mp3_sha256=c.sha(audio), receipt_sha256=c.sha(receipt)))
        c.write_json(self.baseline / "bake-restored.json", inventory)
        projected = final.selected_inventory(inventory, self.plan, self.jobs, entries, result["overlay_sha256"])
        legacy.apply(self.root, self.mixed, result["overlay_sha256"], self.baseline, self.root / "selected")
        _, actual = c.read_json(self.root / "selected" / "bake-restored.json")
        self.assertEqual(c.encoded(projected), c.encoded(actual))
        self.assertEqual({row["repair_variant_kind"] for row in actual["clips"]}, {"seed","clarity"})
        reader = importlib.import_module("repair-assemble").OverlayPCM(entries)
        for job in (self.seed_job, self.job):
            self.assertEqual(len(reader(self.root / "selected", job, {})), self.base.stats["samples"] * 2)
        report = qa.build(self.plan, self.jobs, actual, [], dict(schema="chagok-bora-explicit-spoken-review/v1",
            corpus_sha256=self.plan["corpus_sha256"], reviewer="assistant", manual_listening_claimed=False,
            decisions=[]), entries)
        self.assertTrue(report["complete"])
        bad = copy.deepcopy(entries); bad[self.job["id"]]["asr"]["turbo"]["exact_normalized"] = False
        with self.assertRaisesRegex(ValueError, "qa_repair_recognition_mismatch"):
            qa.build(self.plan,self.jobs,actual,[],dict(schema="chagok-bora-explicit-spoken-review/v1",
                corpus_sha256=self.plan["corpus_sha256"],reviewer="assistant",manual_listening_claimed=False,decisions=[]),bad)

    def test_clarity_candidate_artifact_reproduces_the_exact_explicit_approval_in_union(self):
        self.prepare_union()
        directory = self.work / "input-001"
        shutil.rmtree(directory / "artifact")
        shutil.copytree(self.candidates, directory / "artifact")
        c.atomic(directory / "request.json", self.request_path.read_bytes())
        c.atomic(directory / "review.json", self.review_path.read_bytes())
        _, request = c.read_json(self.union_request)
        request["inputs"][1].update(kind="clarity_candidates", artifact=self.artifact,
            request=dict(kind="repository", path="chagok-audit/clarity-request-fixture.json", sha256=self.request_sha),
            review=dict(kind="repository", path="chagok-audit/clarity-review-fixture.json", sha256=c.sha(self.review_path.read_bytes())))
        c.write_json(self.union_request, request)
        ctx = u.context(self.union_request, self.root / "data", "5"*40, 901)
        c.write_json(self.work / "union-fetch-receipt.json", dict(schema=u.FETCH_SCHEMA, **ctx["identity"], authenticated_artifact_pins=True))
        result = self.run_union()
        _, entries, _ = r.load_overlay(self.mixed, result["overlay_sha256"], self.root)
        self.assertEqual(entries[self.job["id"]]["mp3_sha256"], self.audit["records"][0]["mp3_sha256"])

    def test_legacy_union_cannot_silently_accept_clarity_and_duplicate_ids_still_fail(self):
        self.prepare_union(typed=False)
        with self.assertRaisesRegex(ValueError, "typed_union_requires_explicit"):
            self.run_union()
        shutil.rmtree(self.work)
        self.prepare_union(inputs=[(self.clarity,"one"),(self.clarity,"two")])
        with self.assertRaisesRegex(ValueError, "union_duplicate_source_id"):
            self.run_union()

    def test_typed_union_keeps_full_legacy_baseline_and_audit_checks(self):
        _, baseline = c.read_json(self.seed / "repair-baseline.json")
        baseline["clips"][0]["model_asset_manifest_sha256"] = "9"*64
        c.write_json(self.seed / "repair-baseline.json", baseline)
        _, overlay = c.read_json(self.seed / "repair-overlay.json")
        overlay["baseline_report_sha256"] = c.sha((self.seed / "repair-baseline.json").read_bytes())
        c.write_json(self.seed / "repair-overlay.json", overlay)
        self.prepare_union()
        with self.assertRaisesRegex(ValueError, "union_baseline_or_model_changed"):
            self.run_union()


if __name__ == "__main__":
    unittest.main()
