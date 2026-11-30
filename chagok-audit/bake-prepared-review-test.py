"""Small review workflow boundary tests; no network, model or real speech.

The shared artifact fetch/extract and inventory validators run unchanged. The
index builder's full 1,460-track fixture tests live in reviewed-index-test.py;
these tests stub that expensive boundary and verify its exact arguments/output.
"""
from __future__ import annotations

import copy
import importlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

m = importlib.import_module('bake-prepared-review')
c = m.c
ORIGIN, ARTIFACT_HEAD, REVIEW_HEAD = '1' * 40, '2' * 40, '3' * 40
WORKFLOW = '.github/workflows/chagok-reviewed-bake.yml'


class FakeAPI:
    repo = m.REPOSITORY

    def __init__(self, raw, spec):
        self.raw, self.spec, self.calls = raw, spec, []

    def request(self, method, path, binary=False):
        self.calls.append((method, path, binary))
        if path.endswith('/zip'):
            return self.raw
        if '/actions/runs/' in path:
            return dict(id=self.spec['run_id'], head_sha=self.spec['head_sha'],
                        repository=dict(full_name=self.repo), path=self.spec['workflow_path'],
                        status='completed', conclusion='success')
        return dict(id=self.spec['artifact_id'], name=self.spec['name'], expired=False,
                    size_in_bytes=len(self.raw), digest='sha256:' + c.sha(self.raw),
                    workflow_run=dict(id=self.spec['run_id'], head_sha=self.spec['head_sha']))


class PreparedReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='prepared-review-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.plan = dict(corpus_sha256='c' * 64, sentences_sha256='d' * 64,
                         delta_corpus_sha256='e' * 64, reviewed_input_sha256='f' * 64,
                         reuse_candidates=0, new_clips=1)
        job = dict(id=c.job_id('en', 'Fixture.'), lang='en', language='English', text='Fixture.')
        self.jobs = {job['id']:job}
        mock = patch.object(c, 'verify_plan', return_value=('b' * 64, self.plan, self.jobs, self.jobs, {}))
        mock.start(); self.addCleanup(mock.stop)
        self.inventory = dict(schema='chagok-bora-v2-restored/v1', complete=True,
                              corpus_sha256=self.plan['corpus_sha256'], delta_corpus_sha256=self.plan['delta_corpus_sha256'],
                              base_corpus_sha256=c.BASE_CORPUS_SHA, base_release_id=c.BASE_RELEASE_ID,
                              staging_tag=m.final.STAGING, byte_and_recipe_verification=True,
                              unique_clips=1, reused_clips=0, new_clips=1,
                              clips=[dict(id=job['id'], origin='v2_new', mp3_bytes=1024,
                                          mp3_sha256='4' * 64, receipt_sha256='5' * 64)])
        files, assets = {}, []
        for profile in c.PROFILES:
            for suffix in ('365days-48k.zip', 'cues.json'):
                name = f'chagok-bora-{profile}-{suffix}'
                raw = ('index-boundary-fixture:' + name).encode()
                files[name] = raw
                assets.append(dict(file=name, bytes=len(raw), sha256=c.sha(raw)))
        self.summary = dict(schema='chagok-bora-final-release/v2', source_commit=ORIGIN, assets=assets,
                            spoken_qa=dict(status='pending', publication_allowed=False),
                            summary_asset=dict(file=m.SUMMARY, download_url='https://example.test/fixture-summary'))
        files[m.SUMMARY], files[m.INVENTORY] = c.encoded(self.summary), c.encoded(self.inventory)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_STORED) as archive:
            for name, raw in files.items():
                archive.writestr(name, raw)
        self.archive = buffer.getvalue()
        self.spec = dict(artifact_id=11, run_id=22, head_sha=ARTIFACT_HEAD, name='prepared-test-22',
                         workflow_path=WORKFLOW, sha256=c.sha(self.archive), bytes=len(self.archive))
        self.request = dict(schema=m.REQUEST_SCHEMA, version=c.VERSION, repository=m.REPOSITORY,
                            plan_sha256='b' * 64, reviewed_input_sha256=self.plan['reviewed_input_sha256'],
                            renderer_sha256=c.BASE_RENDERER_SHA, publication_approved=False, automatic_approval=False,
                            base=dict(artifact=self.spec, summary_source_commit=ORIGIN))
        self.request_path = self.root / 'request.json'
        self.save_request()
        self.work, self.output = self.root / 'work', self.root / 'small-output'
        self.index_calls = []

        def index_boundary(data, release, source):
            self.index_calls.append((data, source, {p.name for p in Path(release).iterdir()}))
            self.assertEqual(source, ORIGIN)
            self.assertEqual(len(self.index_calls[-1][2]), 9)
            return dict(schema='chagok-bora-site-index/v2', version=c.VERSION,
                        source_commit=source, total_day_tracks=1460, publication_allowed=False,
                        spoken_qa_status='pending', profiles={})

        mock_index = patch.object(m.idx, 'build_index', side_effect=index_boundary)
        mock_index.start(); self.addCleanup(mock_index.stop)

    def save_request(self):
        c.write_json(self.request_path, self.request)

    def fetch(self, api=None):
        api = api or FakeAPI(self.archive, self.spec)
        result = m.fetch(self.request_path, self.root / 'data', self.work, REVIEW_HEAD, 33, api=api)
        self.assertTrue(all(method == 'GET' for method, _, _ in api.calls))
        return result

    def review(self):
        return m.review(self.request_path, self.root / 'data', self.work, self.output, REVIEW_HEAD, 33)

    def test_four_small_outputs_preserve_pending_qa_and_separate_origin_from_artifact_head(self):
        self.fetch()
        result = self.review()
        self.assertEqual({p.name for p in self.output.iterdir()}, m.OUTPUT_NAMES)
        self.assertFalse(any(p.suffix == '.zip' for p in self.output.iterdir()))
        self.assertEqual(json.loads((self.output / m.INVENTORY).read_bytes()), self.inventory)
        self.assertEqual(json.loads((self.output / m.SUMMARY).read_bytes()), self.summary)
        receipt = json.loads((self.output / m.RECEIPT).read_bytes())
        index = json.loads((self.output / m.INDEX).read_bytes())
        self.assertEqual(receipt['artifact']['head_sha'], ARTIFACT_HEAD)
        self.assertEqual(receipt['base']['summary_source_commit'], ORIGIN)
        self.assertEqual(receipt['review_source_commit'], REVIEW_HEAD)
        self.assertFalse(receipt['publication_approved'])
        self.assertFalse(receipt['source_clip_mp3_bytes_rechecked'])
        self.assertFalse(index['publication_allowed'])
        self.assertEqual(index['spoken_qa_status'], 'pending')
        self.assertEqual(result['total_day_tracks'], 1460)
        self.assertEqual(receipt['base']['inventory_sha256'], c.sha((self.output / m.INVENTORY).read_bytes()))

    def test_caller_pinned_byte_count_is_checked_in_addition_to_api_size(self):
        self.request['base']['artifact']['bytes'] += 1; self.save_request()
        with self.assertRaisesRegex(ValueError, 'pinned_bytes_changed'):
            self.fetch()

    def test_wrong_artifact_digest_is_rejected(self):
        self.request['base']['artifact']['sha256'] = '0' * 64; self.save_request()
        with self.assertRaisesRegex(ValueError, 'download_hash_or_size'):
            self.fetch()

    def test_shared_fetch_rejects_a_different_run_head_or_workflow_path(self):
        for field, changed in [('head_sha', '7' * 40), ('path', '.github/workflows/other.yml')]:
            self.work = self.root / ('wrong-' + field)
            api = FakeAPI(self.archive, self.spec)
            original = api.request

            def mismatched(method, path, binary=False):
                value = original(method, path, binary)
                if '/actions/runs/' in path:
                    value[field] = changed
                return value

            with self.subTest(field=field), patch.object(api, 'request', side_effect=mismatched):
                with self.assertRaisesRegex(ValueError, 'artifact_run_identity'):
                    self.fetch(api)

    def test_read_only_wrapper_refuses_mutation_before_calling_api(self):
        api = FakeAPI(self.archive, self.spec)
        with self.assertRaisesRegex(ValueError, 'read_only'):
            m.ReadOnlyPinnedAPI(api, self.spec).request('POST', '/repos/example/releases')
        self.assertEqual(api.calls, [])

    def test_request_change_after_fetch_and_extra_artifact_payload_are_rejected(self):
        self.fetch()
        self.request['base']['summary_source_commit'] = '6' * 40; self.save_request()
        with self.assertRaisesRegex(ValueError, 'fetch_identity_changed'):
            self.review()
        self.request['base']['summary_source_commit'] = ORIGIN; self.save_request()
        (self.work / 'prepared-artifact' / 'unexpected.bin').write_bytes(b'extra')
        with self.assertRaisesRegex(ValueError, 'nine_assets_and_inventory_only'):
            self.review()
        self.assertFalse(self.output.exists())

    def test_inventory_change_after_verified_download_is_rejected_before_index(self):
        self.fetch()
        wrong = copy.deepcopy(self.inventory); wrong['clips'][0]['id'] = '0' * 64
        c.write_json(self.work / 'prepared-artifact' / m.INVENTORY, wrong)
        with self.assertRaisesRegex(ValueError, 'document_changed_after_fetch'):
            self.review()
        self.assertEqual(self.index_calls, [])

    def test_invalid_source_coverage_inside_the_pinned_artifact_is_rejected(self):
        wrong = copy.deepcopy(self.inventory); wrong['clips'][0]['id'] = '0' * 64
        buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(self.archive)) as source, zipfile.ZipFile(buffer, 'w') as target:
            for entry in source.infolist():
                target.writestr(entry, c.encoded(wrong) if entry.filename == m.INVENTORY else source.read(entry))
        self.archive = buffer.getvalue()
        self.spec.update(sha256=c.sha(self.archive), bytes=len(self.archive)); self.save_request()
        self.fetch()
        with self.assertRaisesRegex(ValueError, 'inventory_coverage'):
            self.review()
        self.assertEqual(self.index_calls, [])


if __name__ == '__main__':
    unittest.main()
