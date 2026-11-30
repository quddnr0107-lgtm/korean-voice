"""Collector trust-chain regressions using real seal(), local ZIPs and cached API data.

No network, credentials, synthesis or recognition is used. The audio bytes only
exercise receipt/hash validation, as in asr-full-test.py.
"""
from __future__ import annotations
import contextlib
import importlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

m = importlib.import_module('asr-collect')
f = importlib.import_module('asr-full-test')
c, full = m.c, m.full


class CollectionEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo, self.commit = 'fixture/course', 'a' * 40
        self.jobs = [f.job('en','Water.'), f.job('ko','물.')]
        self.current = {row['id']:row for row in self.jobs}
        self.plan = dict(corpus_sha256='b' * 64, delta_corpus_sha256='c' * 64,
            sentences_sha256='d' * 64, shards=1)
        self.request_sha = 'e' * 64
        self.cache = dict(schema='chagok-downloaded-asr-evidence/v1',runs={},archives={})
        self.request = dict(schema='chagok-asr-collection-request/v1',
            corpus_sha256=self.plan['corpus_sha256'],phases=['delta'],runs=[])

    def artifact(self, run_id=321, invalid_index=None, change_sealed=None,
                 change_raw=None, change_prepared_bytes=None):
        directory = self.root / str(run_id)
        clips, results = directory/'clips', directory/'results'
        clips.mkdir(parents=True);results.mkdir()
        inventory = []
        for source in self.jobs:
            receipt, audio = f.pair_for(source)
            (clips/(source['id']+'.mp3')).write_bytes(audio)
            (clips/(source['id']+'.receipt.json')).write_bytes(receipt)
            inventory.append(dict(id=source['id'],language=source['lang'],mp3_sha256=c.sha(audio),
                receipt_sha256=c.sha(receipt),mp3_bytes=len(audio)))
            c.write_json(results/(source['id']+'.asr.json'),f.result_for(source,c.sha(audio)))
        jobs_path, prepared_path = directory/'jobs.json', directory/'prepared.json'
        prepared = dict(schema=full.PREPARED_SCHEMA,version=c.VERSION,complete=True,
            request_id='fixture',request_sha256=self.request_sha,phase='delta',
            workflow_source_commit=self.commit,workflow_run_id=str(run_id),
            corpus_sha256=self.plan['corpus_sha256'],source_corpus_sha256=self.plan['delta_corpus_sha256'],
            shard=0,shards=1,expected=len(self.jobs),jobs_sha256=c.write_json(jobs_path,self.jobs),
            recognizer_sha256=c.sha((full.ROOT/'asr-audit.py').read_bytes()),
            model_names=['small','turbo'],model_pins=full.recognizer.MODELS,
            runtime=full.RUNTIME,settings=full.SETTINGS,clips=inventory,automatic_approval=False)
        c.write_json(prepared_path,prepared)
        if invalid_index is not None:
            target=clips/(self.jobs[invalid_index]['id']+'.mp3')
            target.write_bytes(target.read_bytes()+b'changed after recognition')
        sealed=full.seal(prepared_path,jobs_path,results,clips)
        if change_sealed:
            change_sealed(sealed)
            c.write_json(results/'sealed-summary.json',sealed)
        if change_raw:
            target=results/(self.jobs[0]['id']+'.asr.json')
            raw=json.loads(target.read_text());change_raw(raw);c.write_json(target,raw)
        if change_prepared_bytes:
            prepared_path.write_bytes(change_prepared_bytes(prepared_path.read_bytes()))
        archive=self.root/(str(run_id)+'.zip')
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as handle:
            handle.write(prepared_path,'prepared.json');handle.write(jobs_path,'jobs.json')
            for path in results.iterdir():handle.write(path,'results/'+path.name)
        raw=archive.read_bytes();asset_id=run_id+1000
        asset=dict(id=asset_id,name=f'chagok-v2-asr-delta-s0-{run_id}',expired=False,
            digest='sha256:'+c.sha(raw),workflow_run=dict(id=run_id,head_sha=self.commit))
        self.cache['runs'][str(run_id)]=dict(run=dict(id=run_id,head_sha=self.commit,
            repository=dict(full_name=self.repo),path='.github/workflows/chagok-full-speech-audit.yml'),
            artifacts=[asset])
        self.cache['archives'][str(asset_id)]=dict(file=archive.name,sha256=c.sha(raw))
        self.request['runs'].append(dict(run_id=run_id,source_commit=self.commit,
            phase='delta',request_sha256=self.request_sha))
        return sealed,prepared,directory

    def collect(self):
        cache_path,request_path=self.root/'cache.json',self.root/'request.json'
        c.write_json(cache_path,self.cache);c.write_json(request_path,self.request)
        with patch.object(c,'verify_plan',return_value=('f'*64,self.plan,self.current,self.current,None)), \
             patch.object(c,'original_jobs',return_value={}),contextlib.redirect_stdout(io.StringIO()):
            return m.collect(self.root,request_path,self.root/'collected',self.repo,cached=cache_path)

    def test_seal_invalidated_raw_file_is_not_rescued(self):
        sealed,prepared,directory=self.artifact(invalid_index=0)
        invalid=self.jobs[0]['id'];valid=self.jobs[1]['id']
        self.assertFalse(sealed['complete'])
        self.assertEqual(sealed['invalid_results'][0]['id'],invalid)
        # The raw row still passes textual/model checks; only seal knows its
        # actual MP3/receipt no longer matches. The old collector rescued it.
        raw=json.loads((directory/'results'/(invalid+'.asr.json')).read_text())
        self.assertEqual(full.validate_result(raw,self.jobs[0],prepared['clips'][0],prepared)['status'],'matched')
        report=self.collect()
        self.assertEqual(report['checked'],1)
        self.assertEqual([row['id'] for row in report['results']],[valid])
        self.assertEqual(report['pending_ids'],[invalid])
        self.assertFalse(report['complete'])
        self.assertEqual(report['completed_shards'],0)
        self.assertEqual(report['artifacts'][0]['invalid_results'],sealed['invalid_results'])
        self.request['require_complete']=True
        with self.assertRaisesRegex(ValueError,'missing clips'):self.collect()

    def test_completed_valid_shard_is_counted(self):
        self.artifact();report=self.collect()
        self.assertEqual(report['checked'],2)
        self.assertTrue(report['complete'])
        self.assertEqual(report['completed_shards'],1)
        self.assertEqual(report['statuses'],{'matched':2})
        self.assertFalse(report['publication_allowed'])

    def test_complementary_partial_seals_can_fill_the_same_shard(self):
        self.artifact(run_id=321,invalid_index=0)
        self.artifact(run_id=322,invalid_index=1)
        report=self.collect()
        self.assertEqual(report['checked'],2)
        self.assertTrue(report['complete'])
        self.assertEqual(report['completed_shards'],1)
        self.assertTrue(all(not row['sealed_complete'] for row in report['artifacts']))

    def test_exact_prepared_bytes_are_bound_to_the_seal(self):
        self.artifact(change_prepared_bytes=lambda raw:raw+b'\n')
        with self.assertRaisesRegex(ValueError,'artifact_sealed_identity'):self.collect()

    def test_seal_identity_cannot_be_borrowed_from_another_run(self):
        self.artifact(change_sealed=lambda row:row.update(workflow_run_id='999'))
        with self.assertRaisesRegex(ValueError,'artifact_sealed_identity'):self.collect()

    def test_a_raw_transcript_changed_after_sealing_is_rejected(self):
        self.artifact(change_raw=lambda row:row['attempts'][0].update(text='Water?'))
        with self.assertRaisesRegex(ValueError,'artifact_sealed_raw_result_changed'):self.collect()

    def test_a_seal_cannot_both_accept_and_invalidate_the_same_row(self):
        self.artifact(change_sealed=lambda row:row['invalid_results'].append(
            dict(id=self.jobs[0]['id'],reason='asr_input_changed_during_recognition')))
        with self.assertRaisesRegex(ValueError,'artifact_sealed_inventory_invalid'):self.collect()

    def test_cached_download_digest_and_artifact_run_are_bound(self):
        self.artifact()
        self.cache['archives']['1321']['sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'cached_archive_digest'):self.collect()
        self.cache['archives']['1321']['sha256']=c.sha((self.root/'321.zip').read_bytes())
        self.cache['runs']['321']['artifacts'][0]['workflow_run']['id']=999
        with self.assertRaisesRegex(ValueError,'artifact_workflow_identity'):self.collect()


if __name__=='__main__':unittest.main(verbosity=2)
