"""Exercise real approval/overlay validation with synthetic, local-only fixtures.

Only codec decode and the frozen corpus lookup are substituted. These bytes are
not speech and these test approvals are never used by production. No TTS, ASR,
GitHub connection or existing request is executed or changed.
"""
from __future__ import annotations

import copy
import importlib
import io
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

u = importlib.import_module('repair-union')
r, c = u.r, u.c
COMMIT, RUN_ID, MODEL_SHA = '2' * 40, '123456789', 'a' * 64


def clip(directory, job, seed=None):
    directory.mkdir(parents=True, exist_ok=True)
    audio = (f"synthetic-union-fixture:{job['id']}:{seed}:".encode() * 30)[:1600]
    (directory / (job['id'] + '.mp3')).write_bytes(audio)
    stats = dict(blocked=False, sample_rate=24000, samples=4320, seconds=.18)
    if seed is None:
        r.renderer.checkpoint_receipt(job, directory, stats, dict(natural_eos=True), 0.0, 1, MODEL_SHA)
    else:
        with r.exact_seeds([(job, seed)]):
            r.renderer.checkpoint_receipt(job, directory, stats, dict(natural_eos=True), 0.0, 1, MODEL_SHA)
    return audio


def asr(root, job, seed, model):
    audio_sha = c.sha((r.candidate_directory(root, seed) / (job['id'] + '.mp3')).read_bytes())
    row = dict(id=job['id'], source_sha256=job['id'], source=job['text'], language=job['lang'],
               mp3_sha256=audio_sha, prompt_used=False,
               attempts=[dict(model=model, revision=r.asr.MODELS[model]['revision'], text=job['text'],
                              exact_normalized=True, same_reading=True, character_errors=0, cer=0)])
    raw = c.encoded(row)
    c.atomic(r.asr_path(root, seed, model, job['id']), raw)
    return r.check_asr(raw, job, audio_sha, model)


def zip_tree(root):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_STORED) as archive:
        for path in sorted(root.rglob('*')):
            if path.is_file():
                archive.writestr('payload/' + path.relative_to(root).as_posix(), path.read_bytes())
    return stream.getvalue()


class FakeAPI:
    repo = u.REPOSITORY

    def __init__(self, artifacts):
        self.artifacts = artifacts
        self.calls = []
        self.run_changes, self.asset_changes = {}, {}

    def request(self, method, path, binary=False):
        self.calls.append((method, path, binary))
        if method != 'GET':
            raise AssertionError('Only GET may reach the fake artifact endpoint.')
        match = re.fullmatch(re.escape('/repos/' + self.repo) + r'/actions/(runs|artifacts)/(\d+)(/zip)?', path)
        if match is None:
            raise AssertionError('Unexpected artifact path: ' + path)
        kind, ident, suffix = match[1], int(match[2]), match[3]
        if kind == 'runs':
            spec = next(spec for spec, _ in self.artifacts.values() if spec['run_id'] == ident)
            return dict(id=ident, head_sha=spec['head_sha'], path=spec['workflow_path'],
                        repository=dict(full_name=self.repo), status='completed', conclusion='success', **self.run_changes)
        spec, raw = self.artifacts[ident]
        if suffix:
            return raw
        result = dict(id=ident, name=spec['name'], expired=False, size_in_bytes=len(raw),
                      digest='sha256:' + c.sha(raw), workflow_run=dict(id=spec['run_id'], head_sha=spec['head_sha']))
        result.update(self.asset_changes)
        return result


class UnionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='repair-union-fixture-')
        cls.root = Path(cls.temporary.name)
        cls.jobs = {}
        for lang, text in [('en', 'The union source.'), ('ko', '통합 예문이에요.'), ('ja', '統合の例文です。')]:
            job = dict(id=c.job_id(lang, text), lang=lang, language=c.LANGUAGES[lang], text=text)
            cls.jobs[job['id']] = job
        cls.en, cls.ko, cls.ja = cls.jobs.values()
        cls.plan = dict(corpus_sha256='c' * 64, reviewed_input_sha256='d' * 64,
                        reuse_candidates=3, new_clips=0, shards=35)
        cls.mock_plan = patch.object(c, 'verify_plan', return_value=('b' * 64, cls.plan, cls.jobs, {}, {}))
        cls.mock_plan.start()
        cls.mock_decode = patch.object(r.renderer, 'decode_check', return_value=None)
        cls.mock_decode.start()
        cls.no_tts = patch.object(r.renderer, 'OriginalBora', side_effect=AssertionError('Union must never load TTS.'))
        cls.no_tts.start()
        cls.no_asr = patch.object(r.asr, 'transcribe', side_effect=AssertionError('Union must never run ASR.'))
        cls.no_asr.start()
        cls.fixtures = {}
        # A includes an unselected Japanese case. Only its explicitly reviewed EN
        # candidate may survive, while B selects the Korean candidate's other seed.
        for name, jobs, selected, seed in [('a', [cls.en, cls.ja], cls.en, 7319),
                                           ('b', [cls.ko], cls.ko, 9601)]:
            base = cls.root / name
            candidates, original = base / 'candidates', base / 'baseline'
            cases, bases, records = [], [], []
            for job in jobs:
                audio = clip(original, job)
                case = dict(id=job['id'], source_sha256=r.renderer.source_hash(job), seeds=[7319, 9601],
                            original_mp3_sha256=c.sha(audio),
                            baseline_recipe_sha256=r.renderer.digest(r.renderer.recipe_for(job['language'], job)))
                cases.append(case)
                pair, receipt = r.baseline_pair(original, job, case)
                bases.append(dict(id=job['id'], mp3_sha256=c.sha(pair[1]), receipt_sha256=c.sha(pair[0]),
                                  model_asset_manifest_sha256=receipt['model_asset_manifest_sha256']))
                for candidate_seed in case['seeds']:
                    clip(r.candidate_directory(candidates, candidate_seed), job, candidate_seed)
                    _, _, pins = r.candidate_pair(r.candidate_directory(candidates, candidate_seed), job, candidate_seed)
                    proofs = {model:asr(candidates, job, candidate_seed, model) for model in ('small', 'turbo')}
                    records.append(dict(pins, status='both_normalized_exact', automatic_approval=False,
                                        original_mp3_sha256=case['original_mp3_sha256'], asr=proofs))
            request = dict(schema=r.REQUEST_SCHEMA, version=c.VERSION, request_id='synthetic-' + name,
                           plan_sha256='b' * 64, corpus_sha256=cls.plan['corpus_sha256'],
                           reviewed_input_sha256=cls.plan['reviewed_input_sha256'], renderer_sha256=c.BASE_RENDERER_SHA,
                           recognizer_sha256=c.sha((r.ROOT / 'asr-audit.py').read_bytes()), authorized_to_generate=True,
                           candidate_only=True, automatic_approval=False, max_attempts_per_seed=1,
                           asr_models=['small', 'turbo'], always_run_both_asr=True, cases=cases)
            request_path = base / 'request.json'
            request_sha = c.write_json(request_path, request)
            common = dict(request_sha256=request_sha, corpus_sha256=cls.plan['corpus_sha256'], complete=True)
            c.write_json(candidates / 'repair-baseline.json', dict(schema='chagok-bora-repair-baseline/v1', **common,
                         original_shards=[0], delta_shards=[], candidates=len(records), clips=bases))
            audit_sha = c.write_json(candidates / 'repair-audit.json', dict(schema='chagok-bora-repair-audit/v1', **common,
                                    automatic_approval=False, production_eligible=False, errors=[], records=records))
            chosen = next(row for row in records if row['id'] == selected['id'] and row['seed'] == seed)
            review_path = base / 'review.json'
            c.write_json(review_path, dict(schema='chagok-bora-repair-review/v1', request_sha256=request_sha,
                         audit_sha256=audit_sha, automatic_approval=False,
                         decisions=[dict(id=selected['id'], seed=seed, mp3_sha256=chosen['mp3_sha256'], decision='approve',
                                         reason='Explicit synthetic fixture approval ' + name + '.')]))
            approved = base / 'approved'
            result = u.approve.approve(request_path, cls.root, candidates, review_path, approved)
            # Real batch artifacts preserve worker audits as nested evidence.
            c.write_json(candidates / 'batch-evidence/shard-000/repair-audit.json', dict(schema='worker-only', records=[]))
            cls.fixtures[name] = dict(base=base, candidates=candidates, approved=approved,
                                      request=request_path, review=review_path, sha256=result['overlay_sha256'])

    @classmethod
    def tearDownClass(cls):
        for mocked in (cls.no_asr, cls.no_tts, cls.mock_decode, cls.mock_plan):
            mocked.stop()
        cls.temporary.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='repair-union-tamper-')
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        self.inputs, self.output = self.work / 'fetched', self.work / 'output'
        self.request_path = self.work / 'union-request.json'
        self.artifacts = {}
        self.request = dict(schema=u.REQUEST_SCHEMA, version=c.VERSION, repository=u.REPOSITORY,
                            plan_sha256='b' * 64, reviewed_input_sha256=self.plan['reviewed_input_sha256'],
                            renderer_sha256=c.BASE_RENDERER_SHA,
                            recognizer_sha256=c.sha((r.ROOT / 'asr-audit.py').read_bytes()),
                            authorized_to_union=True, approved_inputs_only=True, synthesis_allowed=False,
                            automatic_approval=False, publication_approved=False,
                            inputs=[self.make_input('a'), self.make_input('b')])
        self.no_tokens = patch.dict('os.environ', {'GITHUB_TOKEN':'', 'GH_TOKEN':''})
        self.no_tokens.start()
        self.addCleanup(self.no_tokens.stop)

    def tearDown(self):
        self.assertEqual(r.renderer.SEED_OVERRIDES, r.BASE_OVERRIDES)

    def artifact(self, directory):
        ident = len(self.artifacts) + 1
        raw = zip_tree(directory)
        spec = dict(artifact_id=ident, run_id=ident + 100, head_sha='3' * 40, name=f'fixture-{ident}',
                    sha256=c.sha(raw), bytes=len(raw), workflow_path='.github/workflows/fixture.yml')
        self.artifacts[ident] = (copy.deepcopy(spec), raw)
        return spec

    def make_input(self, name, kind='approved', directory=None):
        fixture = self.fixtures[name]
        selected = directory or fixture['approved' if kind == 'approved' else 'candidates']
        value = dict(name='fixture-' + name, kind=kind, artifact=self.artifact(selected), sha256=fixture['sha256'])
        if kind == 'candidates':
            for field in ('request', 'review'):
                value[field] = dict(kind='repository', path=fixture[field].relative_to(self.root).as_posix(),
                                    sha256=c.sha(fixture[field].read_bytes()))
        elif directory is not None:
            value['sha256'] = c.sha((directory / 'repair-overlay.json').read_bytes())
        return value

    def fetch(self):
        c.write_json(self.request_path, self.request)
        self.api = FakeAPI(self.artifacts)
        return u.fetch(self.request_path, self.root, self.inputs, self.root, COMMIT, RUN_ID, api=self.api)

    def union(self, **kwargs):
        return u.union(self.request_path, self.root, self.inputs, self.output,
                       kwargs.get('source_commit', COMMIT), kwargs.get('run_id', RUN_ID))

    def input_overlay(self, position=0):
        return u.io.unique_file(self.inputs / f'input-{position:03d}/artifact', 'repair-overlay.json').parent

    def changed_approved(self, evidence_file, mutate):
        directory = self.work / 'changed-approved'
        shutil.copytree(self.fixtures['a']['approved'], directory)
        value = json.loads((directory / evidence_file).read_bytes())
        mutate(value)
        digest = c.write_json(directory / evidence_file, value)
        overlay = json.loads((directory / 'repair-overlay.json').read_bytes())
        field = {'repair-baseline.json':'baseline_report_sha256', 'repair-audit.json':'audit_sha256'}[evidence_file]
        overlay[field] = digest
        if evidence_file == 'repair-audit.json':
            review = json.loads((directory / 'repair-review.json').read_bytes())
            review['audit_sha256'] = digest
            overlay['review_sha256'] = c.write_json(directory / 'repair-review.json', review)
        c.write_json(directory / 'repair-overlay.json', overlay)
        self.request['inputs'][0] = self.make_input('a', directory=directory)

    def test_approved_union_preserves_exact_selected_bytes_and_bound_provenance(self):
        self.fetch()
        result = self.union()
        overlay, entries, _ = r.load_overlay(self.output, result['overlay_sha256'], self.root)
        self.assertEqual(set(entries), {self.en['id'], self.ko['id']})
        self.assertNotIn(self.ja['id'], entries)
        self.assertEqual(list(self.output.rglob('repair-overlay.json')), [self.output / 'repair-overlay.json'])
        request_raw, canonical = c.read_json(self.output / 'repair-request.json')
        provenance_raw, provenance = c.read_json(self.output / 'repair-union-provenance.json')
        self.assertEqual(c.sha(request_raw), overlay['request_sha256'])
        self.assertEqual(c.sha(provenance_raw), canonical['union_provenance_sha256'])
        self.assertEqual(canonical['union_provenance'], provenance)
        self.assertEqual([case['id'] for case in canonical['cases']], sorted(entries))
        self.assertTrue(all(case['seeds'] == [entries[case['id']]['seed']] for case in canonical['cases']))
        for name, fixture in self.fixtures.items():
            old, old_entries, _ = r.load_overlay(fixture['approved'], fixture['sha256'], self.root)
            proof = next(row for row in provenance['inputs'] if row['name'] == 'fixture-' + name)
            for field in ('request_sha256', 'review_sha256', 'audit_sha256', 'baseline_report_sha256'):
                self.assertEqual(proof[field], old[field])
            self.assertEqual(proof['overlay_sha256'], fixture['sha256'])
            for ident, entry in old_entries.items():
                self.assertEqual(entries[ident], entry)
                for suffix in ('.mp3', '.receipt.json', '.small.asr.json', '.turbo.asr.json'):
                    self.assertEqual((self.output / (ident + suffix)).read_bytes(),
                                     (fixture['approved'] / (ident + suffix)).read_bytes())
        self.assertFalse(result['synthesis_performed'])
        self.assertFalse(result['asr_performed'])
        self.assertFalse(result['automatic_approval'])
        self.assertFalse(result['publication_approved'])
        self.assertTrue(all(method == 'GET' for method, _, _ in self.api.calls))

    def test_candidate_input_reproduces_pinned_approval_despite_nested_worker_audit(self):
        self.request['inputs'][0] = self.make_input('a', 'candidates')
        self.fetch()
        result = self.union()
        self.assertEqual(result['selected_clips'], 2)
        provenance = json.loads((self.output / 'repair-union-provenance.json').read_bytes())
        self.assertEqual(provenance['inputs'][0]['kind'], 'candidates')
        self.assertEqual(provenance['inputs'][0]['overlay_sha256'], self.fixtures['a']['sha256'])
        self.assertEqual(provenance['inputs'][0]['request_input'], self.request['inputs'][0]['request'])
        self.assertEqual(len(list(self.output.rglob('repair-overlay.json'))), 1)
        self.assertFalse((self.output / 'batch-evidence').exists())

    def test_candidate_documents_can_come_from_independently_pinned_artifacts(self):
        value = self.make_input('a', 'candidates')
        documents = self.work / 'documents'
        documents.mkdir()
        for field in ('request', 'review'):
            shutil.copyfile(self.fixtures['a'][field], documents / (field + '.json'))
        spec = self.artifact(documents)
        for field in ('request', 'review'):
            value[field] = dict(kind='artifact', artifact=spec, member='payload/' + field + '.json',
                                sha256=c.sha(self.fixtures['a'][field].read_bytes()))
        self.request['inputs'][0] = value
        self.fetch()
        self.assertEqual(self.union()['selected_clips'], 2)

    def test_duplicate_selected_source_is_rejected_even_when_bytes_identical(self):
        value = copy.deepcopy(self.request['inputs'][0]); value['name'] = 'duplicate'
        self.request['inputs'].append(value)
        self.fetch()
        with self.assertRaisesRegex(ValueError, 'union_duplicate_source_id'):
            self.union()
        self.assertFalse(self.output.exists())

    def test_candidate_expected_overlay_hash_is_mandatory_and_reproduction_must_match(self):
        self.request['inputs'][0] = self.make_input('a', 'candidates')
        self.request['inputs'][0]['sha256'] = 'f' * 64
        self.fetch()
        with self.assertRaisesRegex(ValueError, 'union_reproduced_overlay_hash_mismatch'):
            self.union()
        self.assertFalse(self.output.exists())

    def test_changed_request_or_review_after_fetch_is_rejected(self):
        self.request['inputs'][0] = self.make_input('a', 'candidates')
        self.fetch()
        for field in ('request', 'review'):
            path = self.inputs / ('input-000/' + field + '.json')
            raw = path.read_bytes()
            path.write_bytes(raw + b'\n')
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'union_explicit_document_changed'):
                self.union()
            path.write_bytes(raw)
        self.assertFalse(self.output.exists())

    def test_changed_mp3_receipt_and_two_asr_evidence_are_rejected(self):
        self.fetch()
        root = self.input_overlay()
        for suffix in ('.mp3', '.receipt.json', '.small.asr.json', '.turbo.asr.json'):
            path = root / (self.en['id'] + suffix)
            raw = path.read_bytes()
            path.write_bytes(raw + b'\n')
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                self.union()
            path.write_bytes(raw)
        self.assertFalse(self.output.exists())

    def test_full_original_case_coverage_is_required_even_for_unselected_cases(self):
        self.changed_approved('repair-baseline.json', lambda value:value['clips'].pop())
        self.fetch()
        with self.assertRaisesRegex(ValueError, 'union_input_evidence_coverage'):
            self.union()

    def test_original_model_hash_cannot_be_reassigned_in_input_baseline(self):
        def change(value):
            next(row for row in value['clips'] if row['id'] == self.en['id'])['model_asset_manifest_sha256'] = 'f' * 64
        self.changed_approved('repair-baseline.json', change)
        self.fetch()
        with self.assertRaisesRegex(ValueError, 'union_baseline_or_model_changed'):
            self.union()

    def test_selected_audit_must_itself_record_two_exact_results(self):
        def change(value):
            next(row for row in value['records'] if row['id'] == self.en['id'] and row['seed'] == 7319)['status'] = 'review_required'
        self.changed_approved('repair-audit.json', change)
        self.fetch()
        with self.assertRaisesRegex(ValueError, 'union_input_candidate_not_exact_or_changed'):
            self.union()

    def test_root_request_source_commit_run_and_helper_pins_cannot_change_between_stages(self):
        self.fetch()
        for kwargs in ({'source_commit':'4' * 40}, {'run_id':'987654321'}):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, 'union_fetched_inputs_changed'):
                self.union(**kwargs)
        receipt_path = self.inputs / 'union-fetch-receipt.json'
        raw = receipt_path.read_bytes(); receipt = json.loads(raw)
        receipt['helper_sha256']['repair-overlay.py'] = 'f' * 64
        c.write_json(receipt_path, receipt)
        with self.assertRaisesRegex(ValueError, 'union_fetched_inputs_changed'):
            self.union()
        receipt_path.write_bytes(raw)
        self.request_path.write_bytes(self.request_path.read_bytes() + b'\n')
        with self.assertRaisesRegex(ValueError, 'union_fetched_inputs_changed'):
            self.union()

    def test_explicit_union_authorization_and_read_only_scope_are_required(self):
        for field, bad in [('authorized_to_union', False), ('approved_inputs_only', False),
                           ('synthesis_allowed', True), ('automatic_approval', True), ('publication_approved', True)]:
            changed = dict(self.request, **{field:bad})
            c.write_json(self.request_path, changed)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'explicit_union_request_required'):
                u.context(self.request_path, self.root, COMMIT, RUN_ID)
        api = u.ReadOnlyAPI(FakeAPI(self.artifacts), {ident:row[0] for ident, row in self.artifacts.items()})
        for method, path in [('POST', '/repos/' + u.REPOSITORY + '/actions/artifacts/1'),
                             ('GET', '/repos/' + u.REPOSITORY + '/actions/artifacts/999'),
                             ('GET', '/repos/' + u.REPOSITORY + '/releases')]:
            with self.subTest(method=method, path=path), self.assertRaises(ValueError):
                api.request(method, path)

    def test_artifact_bytes_and_completed_run_identity_are_pinned(self):
        c.write_json(self.request_path, self.request)
        for changes in ({'size_in_bytes':1}, {'expired':True}):
            api = FakeAPI(self.artifacts); api.asset_changes = changes
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                u.fetch(self.request_path, self.root, self.work / ('bad-' + next(iter(changes))),
                        self.root, COMMIT, RUN_ID, api=api)
        spec = self.request['inputs'][0]['artifact']
        self.request['inputs'][0]['artifact'] = dict(spec, head_sha='4' * 40)
        c.write_json(self.request_path, self.request)
        with self.assertRaisesRegex(ValueError, 'artifact_run_identity_or_completion'):
            u.fetch(self.request_path, self.root, self.work / 'bad-head', self.root, COMMIT, RUN_ID, api=FakeAPI(self.artifacts))

    def test_union_has_no_credentials_and_never_overwrites_an_existing_output(self):
        self.fetch()
        with patch.dict('os.environ', {'GITHUB_TOKEN':'synthetic-test-token'}):
            with self.assertRaisesRegex(ValueError, 'union_local_verification_has_credentials'):
                self.union()
        self.output.mkdir()
        sentinel = self.output / 'keep.txt'; sentinel.write_bytes(b'unchanged')
        with self.assertRaisesRegex(ValueError, 'union_output_must_be_new_and_separate'):
            self.union()
        self.assertEqual(sentinel.read_bytes(), b'unchanged')


if __name__ == '__main__':
    unittest.main()
