"""Batch isolation tests with synthetic bytes; no real speech, network or production approvals.

The existing receipt, recipe, hash and ASR validators are exercised. Codec decode
is disabled only for these synthetic fixtures; production CLI has no such option.
"""
from __future__ import annotations

import copy
import importlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

b = importlib.import_module('repair-batch')
run = importlib.import_module('repair-run')
overlay = importlib.import_module('repair-overlay')
r, c = b.r, b.c
COMMIT, RUN_ID, MODEL_SHA = '2' * 40, '123456789', 'a' * 64


def clip(root, job, seed):
    root.mkdir(parents=True, exist_ok=True)
    payload = (f"synthetic-batch-fixture:{job['id']}:{seed}:".encode() * 30)[:1600]
    (root / (job['id'] + '.mp3')).write_bytes(payload)
    stats = dict(blocked=False, sample_rate=24000, samples=4320, seconds=0.18)
    if seed is None:
        receipt = r.renderer.checkpoint_receipt(job, root, stats, dict(natural_eos=True), 0.0, 1, MODEL_SHA)
    else:
        with r.exact_seeds([(job, seed)]):
            receipt = r.renderer.checkpoint_receipt(job, root, stats, dict(natural_eos=True), 0.0, 1, MODEL_SHA)
    return payload, receipt


def fake_asr(root, job, seed, model, mismatch=False):
    audio = c.regular(r.candidate_directory(root, seed) / (job['id'] + '.mp3')).read_bytes()
    heard = job['text'] + (' extra.' if mismatch else '')
    errors = r.asr.edit_distance(r.asr.normalized(job['text']), r.asr.normalized(heard))
    row = dict(id=job['id'], source_sha256=job['id'], source=job['text'], language=job['lang'],
               mp3_sha256=c.sha(audio), prompt_used=False,
               attempts=[dict(model=model, revision=r.asr.MODELS[model]['revision'], text=heard,
                              exact_normalized=not mismatch, same_reading=not mismatch,
                              character_errors=errors, cer=errors / len(r.asr.normalized(job['text'])))])
    path = r.asr_path(root, seed, model, job['id'])
    c.write_json(path, row)
    return r.check_asr(path.read_bytes(), job, c.sha(audio), model)


class BatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='repair-batch-fixture-')
        cls.root = Path(cls.temp.name)
        cls.baseline, cls.artifacts = cls.root / 'baseline', cls.root / 'artifacts'
        cls.baseline.mkdir(); cls.artifacts.mkdir()
        cls.jobs = {}
        for number in range(31):
            text = f'Batch source {number}.'
            job = dict(id=c.job_id('en', text), lang='en', language='English', text=text)
            cls.jobs[job['id']] = job
        cls.plan = dict(corpus_sha256='c' * 64, reviewed_input_sha256='d' * 64,
                        reuse_candidates=len(cls.jobs), new_clips=0, shards=35)
        cls.mock_plan = patch.object(c, 'verify_plan', return_value=('b' * 64, cls.plan, cls.jobs, {}, {}))
        cls.mock_plan.start()
        cases = []
        for job in cls.jobs.values():
            audio, _ = clip(cls.baseline, job, None)
            cases.append(dict(id=job['id'], source_sha256=r.renderer.source_hash(job), seeds=[7319, 9601],
                              original_mp3_sha256=c.sha(audio),
                              baseline_recipe_sha256=r.renderer.digest(r.renderer.recipe_for(job['language'], job))))
        # The second worker represents a pilot retry with a different seed pair.
        next(case for case in cases if case['id'] == max(cls.jobs))['seeds'] = [10003, 12007]
        request = dict(schema=r.REQUEST_SCHEMA, version=c.VERSION, request_id='synthetic-test-only',
                       plan_sha256='b' * 64, corpus_sha256=cls.plan['corpus_sha256'],
                       reviewed_input_sha256=cls.plan['reviewed_input_sha256'],
                       renderer_sha256=c.BASE_RENDERER_SHA,
                       recognizer_sha256=c.sha((r.ROOT / 'asr-audit.py').read_bytes()),
                       authorized_to_generate=True, candidate_only=True, automatic_approval=False,
                       max_attempts_per_seed=1, asr_models=['small', 'turbo'], always_run_both_asr=True,
                       cases=list(reversed(cases)))
        cls.request = cls.root / 'request.json'
        c.write_json(cls.request, request)
        cls.ctx = b.context(cls.request, cls.root, COMMIT, RUN_ID)
        cls.pins = {}
        for shard in range(cls.ctx['identity']['shards']):
            worker = cls.artifacts / f'worker-{shard}'
            metadata = b.split(cls.ctx, shard, worker)
            base_rows, generated, audited = [], [], []
            for ident in metadata['selected_ids']:
                job, case = cls.jobs[ident], cls.ctx['cases'][ident]
                base_pair, base = r.baseline_pair(cls.baseline, job, case)
                base_rows.append(dict(id=ident, mp3_sha256=c.sha(base_pair[1]), receipt_sha256=c.sha(base_pair[0]),
                                      model_asset_manifest_sha256=base['model_asset_manifest_sha256']))
                for seed in metadata['seeds']:
                    clip(r.candidate_directory(worker, seed), job, seed)
                    _, _, pins = r.candidate_pair(r.candidate_directory(worker, seed), job, seed, decode=False)
                    cls.pins[(ident, seed)] = pins
                    generated.append(dict(pins, status='generated', original_mp3_sha256=case['original_mp3_sha256']))
                    mismatch = ident == cls.ctx['ids'][0] and seed == 9601
                    proof = {model:fake_asr(worker, job, seed, model, mismatch) for model in ('small', 'turbo')}
                    audited.append(dict(pins, status='review_required' if mismatch else 'both_normalized_exact',
                                        automatic_approval=False, original_mp3_sha256=case['original_mp3_sha256'], asr=proof))
            common = dict(request_sha256=metadata['subset_request_sha256'], corpus_sha256=cls.plan['corpus_sha256'], complete=True)
            c.write_json(worker / 'repair-baseline.json', dict(schema='chagok-bora-repair-baseline/v1', **common,
                         original_shards=[0], delta_shards=[], candidates=len(generated), clips=base_rows))
            c.write_json(worker / 'repair-candidates.json', dict(schema='chagok-bora-repair-candidates/v1', **common,
                         automatic_approval=False, production_eligible=False, records=generated))
            c.write_json(worker / 'repair-audit.json', dict(schema='chagok-bora-repair-audit/v1', **common,
                         automatic_approval=False, production_eligible=False, records=audited, errors=[]))
            b.seal(cls.ctx, worker, shard, cls.baseline, decode=False)

    @classmethod
    def tearDownClass(cls):
        cls.mock_plan.stop()
        cls.temp.cleanup()

    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix='repair-batch-tamper-')
        self.addCleanup(self.scratch.cleanup)
        self.work = Path(self.scratch.name)
        self.inputs = self.work / 'artifacts'
        shutil.copytree(self.artifacts, self.inputs)

    def tearDown(self):
        self.assertEqual(r.renderer.SEED_OVERRIDES, r.BASE_OVERRIDES)

    def load(self, shard, name):
        return json.loads((self.inputs / f'worker-{shard}' / name).read_bytes())

    def save(self, shard, name, value):
        c.write_json(self.inputs / f'worker-{shard}' / name, value)

    def merge(self):
        return b.merge(self.ctx, self.inputs, self.work / 'merged', decode=False)

    def test_sorted_exact_partition_30_plus_1_preserves_global_request(self):
        original = self.request.read_bytes()
        first, raw0, meta0 = b.partition(self.ctx, 0)
        second, raw1, meta1 = b.partition(self.ctx, 1)
        self.assertEqual([len(first['cases']), len(second['cases'])], [30, 1])
        self.assertEqual([x['id'] for x in first['cases'] + second['cases']], sorted(self.jobs))
        self.assertNotEqual(meta0['subset_request_sha256'], meta1['subset_request_sha256'])
        self.assertEqual(meta0['global_request_sha256'], c.sha(original))
        self.assertEqual(meta0['source_commit'], COMMIT)
        self.assertEqual(meta0['workflow_run_id'], RUN_ID)
        self.assertEqual(self.request.read_bytes(), original)

    def test_case_specific_seeds_are_allowed_but_never_more_than_two(self):
        for seeds in ([7319], [10003, 12007]):
            request = json.loads(self.request.read_bytes())
            request['cases'][0]['seeds'] = seeds
            path = self.work / 'different-seeds-request.json'; c.write_json(path, request)
            with self.subTest(seeds=seeds):
                ctx = b.context(path, self.root, COMMIT, RUN_ID)
                self.assertEqual(ctx['identity']['global_candidates'], 60 + len(seeds))
                selected = [case for shard in range(ctx['identity']['shards'])
                            for case in b.partition(ctx, shard)[0]['cases']]
                self.assertEqual(next(case['seeds'] for case in selected if case['id'] == request['cases'][0]['id']), seeds)
        request['cases'][0]['seeds'] = [7319, 9601, 10003]
        c.write_json(path, request)
        with self.assertRaisesRegex(ValueError, 'one_or_two_seeds_per_case'):
            b.context(path, self.root, COMMIT, RUN_ID)

    def test_existing_render_loads_tts_once_for_the_30_id_two_seed_subset(self):
        worker = self.inputs / 'worker-0'
        calls, model = [], object()

        def make_model(directory):
            self.assertEqual(r.renderer.SEED_OVERRIDES, r.BASE_OVERRIDES)
            return model

        def run_shard(jobs, output, shard, shards, factory, **kwargs):
            self.assertIs(factory(), model)
            self.assertEqual(len(jobs), 30)
            calls.append((Path(output).name, len(jobs)))

        def pair(directory, job, seed, **kwargs):
            return b'', b'', self.pins[(job['id'], seed)]

        with patch.object(r.renderer, 'verify_clip', return_value=None), \
             patch.object(r.renderer, 'OriginalBora', side_effect=make_model) as loaded, \
             patch.object(r.renderer, 'run_shard', side_effect=run_shard), \
             patch.object(r, 'candidate_pair', side_effect=pair):
            report = run.render(worker / b.SUBSET_FILE, self.root, self.baseline, 'unused-model', self.work / 'render-probe')
        self.assertEqual(loaded.call_count, 1)
        self.assertEqual(calls, [('seed-7319', 30), ('seed-9601', 30)])
        self.assertTrue(report['complete'])

    def test_requested_parallelism_is_pinned_and_bounded_one_to_forty(self):
        for parallel in (1, 40):
            request = json.loads(self.request.read_bytes()); request['max_parallel'] = parallel
            path = self.work / 'parallel-request.json'; c.write_json(path, request)
            ctx = b.context(path, self.root, COMMIT, RUN_ID)
            self.assertEqual(ctx['identity']['max_parallel_requested'], parallel)
            self.assertEqual(ctx['identity']['max_parallel'], min(parallel, 2))
        for parallel in (0, 41, True, '40'):
            request['max_parallel'] = parallel; c.write_json(path, request)
            with self.subTest(parallel=parallel), self.assertRaisesRegex(ValueError, 'max_parallel_invalid'):
                b.context(path, self.root, COMMIT, RUN_ID)

    def test_complete_merge_preserves_every_candidate_and_is_compatible_with_explicit_overlay_review(self):
        report = self.merge()
        merged = self.work / 'merged'
        self.assertEqual(report['global_candidates'], 62)
        self.assertEqual(report['global_seeds'], [7319, 9601, 10003, 12007])
        self.assertEqual(report['both_normalized_exact'], 61)
        self.assertEqual(report['review_required'], 1)
        self.assertFalse(report['publication_allowed'])
        self.assertFalse(report['automatic_approval'])
        self.assertFalse((merged / 'repair-overlay.json').exists())
        audit = json.loads((merged / 'repair-audit.json').read_bytes())
        baseline = json.loads((merged / 'repair-baseline.json').read_bytes())
        self.assertEqual(audit['request_sha256'], self.ctx['request_sha'])
        self.assertEqual(len(audit['records']), 62)
        self.assertEqual(len(baseline['clips']), 31)
        self.assertEqual((merged / 'repair-request.json').read_bytes(), self.request.read_bytes())
        selected = next(row for row in audit['records'] if row['status'] == 'both_normalized_exact')
        review = self.work / 'explicit-test-review.json'
        c.write_json(review, dict(schema='chagok-bora-repair-review/v1', request_sha256=self.ctx['request_sha'],
                     audit_sha256=c.sha((merged / 'repair-audit.json').read_bytes()),
                     decisions=[dict(id=selected['id'], seed=selected['seed'], mp3_sha256=selected['mp3_sha256'],
                                     decision='approve', reason='Synthetic fixture compatibility test only.')]))
        # Exercise the unchanged approval API without claiming synthetic bytes are MP3 speech.
        with patch.object(r.renderer, 'decode_check', return_value=None):
            result = overlay.approve(self.request, self.root, merged, review, self.work / 'test-overlay')
        self.assertEqual(result['repaired_clips'], 1)

    def test_missing_or_duplicated_worker_is_rejected_without_output(self):
        shutil.rmtree(self.inputs / 'worker-1')
        with self.assertRaisesRegex(ValueError, 'worker_coverage'):
            self.merge()
        shutil.copytree(self.inputs / 'worker-0', self.inputs / 'duplicate-worker-0')
        with self.assertRaisesRegex(ValueError, 'duplicate_or_invalid_shard'):
            self.merge()
        self.assertFalse((self.work / 'merged').exists())

    def test_global_request_source_commit_run_id_and_subset_are_bound(self):
        marker = self.load(0, b.SEAL_FILE)
        for field, value in [('global_request_sha256', 'f' * 64), ('source_commit', '3' * 40),
                             ('workflow_run_id', '999'), ('subset_request_sha256', 'e' * 64)]:
            bad = dict(marker, **{field:value}); self.save(0, b.SEAL_FILE, bad)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'seal_identity'):
                self.merge()
        self.save(0, b.SEAL_FILE, marker)
        subset = self.load(0, b.SUBSET_FILE); subset['cases'][0]['seeds'][0] = 10003
        self.save(0, b.SUBSET_FILE, subset)
        with self.assertRaisesRegex(ValueError, 'subset_request_mismatch'):
            self.merge()

    def test_wrong_seed_duplicate_pair_missing_pair_and_asr_claim_are_rejected(self):
        original = self.load(0, 'repair-audit.json')
        variants = []
        bad = copy.deepcopy(original); bad['records'][0]['seed'] = 10003; variants.append(bad)
        bad = copy.deepcopy(original); bad['records'].append(bad['records'][0]); variants.append(bad)
        bad = copy.deepcopy(original); bad['records'].pop(); variants.append(bad)
        for bad in variants:
            self.save(0, 'repair-audit.json', bad)
            with self.assertRaisesRegex(ValueError, 'candidate_pair_coverage'):
                self.merge()
        bad = copy.deepcopy(original)
        nonexact = next(row for row in bad['records'] if row['status'] == 'review_required')
        nonexact['status'] = 'both_normalized_exact'
        self.save(0, 'repair-audit.json', bad)
        with self.assertRaisesRegex(ValueError, 'asr_source_audio_or_claim'):
            self.merge()

    def test_changed_candidate_mp3_and_wrong_source_receipt_fail(self):
        worker = self.inputs / 'worker-0'
        ident = self.ctx['ids'][0]
        path = worker / 'seed-7319' / (ident + '.mp3')
        original = path.read_bytes(); path.write_bytes(original + b'tamper')
        with self.assertRaises(ValueError):
            self.merge()
        path.write_bytes(original)
        receipt_path = worker / 'seed-7319' / (ident + '.receipt.json')
        receipt = json.loads(receipt_path.read_bytes()); receipt['text'] = 'Changed source.'
        c.write_json(receipt_path, receipt)
        with self.assertRaisesRegex(ValueError, 'receipt_source'):
            self.merge()

    def test_original_audio_hash_and_foreign_candidate_files_cannot_be_substituted(self):
        baseline = self.load(0, 'repair-baseline.json')
        baseline['clips'][0]['mp3_sha256'] = 'f' * 64
        self.save(0, 'repair-baseline.json', baseline)
        with self.assertRaisesRegex(ValueError, 'baseline_source_or_hash'):
            self.merge()
        shutil.copy2(self.artifacts / 'worker-0' / 'repair-baseline.json', self.inputs / 'worker-0' / 'repair-baseline.json')
        foreign = self.inputs / 'worker-0' / 'seed-12345' / 'foreign.mp3'
        foreign.parent.mkdir(); foreign.write_bytes(b'foreign')
        with self.assertRaisesRegex(ValueError, 'payload_file_coverage'):
            self.merge()


if __name__ == '__main__':
    unittest.main()
