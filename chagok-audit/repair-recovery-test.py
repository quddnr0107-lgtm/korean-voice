"""Recovery boundary tests; synthetic fixtures never authorize real replacement."""
from __future__ import annotations
import copy
import importlib
from io import BytesIO
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import zipfile

f = importlib.import_module('repair-batch-test')
m = importlib.import_module('repair-recovery')
b, r, c = m.b, m.r, m.c
RECOVERY_COMMIT, RECOVERY_RUN = '9' * 40, '987654321'


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        f.BatchTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        f.BatchTests.tearDownClass()

    def setUp(self):
        fixture = f.BatchTests
        self.temp = tempfile.TemporaryDirectory(prefix='recovery-boundary-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        source = self.root/'source'; shutil.copytree(fixture.artifacts, source)
        self.ident, self.seed = fixture.ctx['ids'][0], 7319
        self.pair = self.ident, self.seed
        failed = source/'worker-0'
        (failed/b.SEAL_FILE).unlink()
        for name in b.payload_names({self.pair}): (failed/name).unlink()
        for filename,status in [('repair-candidates.json','unavailable'),('repair-audit.json','incomplete')]:
            _, report = c.read_json(failed/filename)
            report['complete'] = False
            error = dict(code='unexpected_generation_error',type='ValueError')
            report['records'] = [dict(id=self.ident,seed=self.seed,status=status,automatic_approval=False,error=error)
                                 if (row['id'],row['seed']) == self.pair else row for row in report['records']]
            if filename == 'repair-audit.json':
                report['errors'] = [dict(id=self.ident,seed=self.seed,stage='candidate',error=error)]
            c.write_json(failed/filename,report)
        c.write_json(failed/f'seed-{self.seed}'/'shard-000-summary.json',dict(records=[
            dict(id=self.ident,status='failed',attempts=[dict(code='generation_timeout_480s')])]))
        self.zips, self.assets, workers = {}, {}, []
        for shard in range(fixture.ctx['identity']['shards']):
            buf = BytesIO()
            with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as archive:
                for path in sorted((source/f'worker-{shard}').rglob('*')):
                    if path.is_file(): archive.writestr(path.relative_to(source/f'worker-{shard}').as_posix(),path.read_bytes())
            raw = buf.getvalue(); artifact_id = 10000+shard
            spec = dict(artifact_id=artifact_id,run_id=int(f.RUN_ID),head_sha=f.COMMIT,
                        name=f'chagok-v2-repair-batch-s{shard}-{f.RUN_ID}',bytes=len(raw),sha256=c.sha(raw),
                        workflow_path='.github/workflows/chagok-repair-batch.yml')
            workers.append(dict(shard=shard,job_id=20000+shard,conclusion='failure' if shard==0 else 'success',artifact=spec))
            self.zips[artifact_id] = raw
            self.assets[artifact_id] = dict(id=artifact_id,name=spec['name'],expired=False,size_in_bytes=len(raw),
                                           digest='sha256:'+c.sha(raw),workflow_run=dict(id=int(f.RUN_ID),head_sha=f.COMMIT))
        request = dict(schema=m.SCHEMA,repository=m.REPO,authorized_to_generate=True,candidate_only=True,
                       automatic_approval=False,publication_allowed=False,max_new_candidates=1,
                       global_request_sha256=fixture.ctx['request_sha'],
                       source=dict(run_id=int(f.RUN_ID),head_sha=f.COMMIT,conclusion='failure',failed_shard=0,
                                   workflow_path='.github/workflows/chagok-repair-batch.yml',workers=workers,
                                   helper_sha256=fixture.ctx['identity']['helper_sha256']),
                       retry=dict(id=self.ident,seed=self.seed,failure_code='generation_timeout_480s'))
        self.request = self.root/'recovery-request.json'; c.write_json(self.request,request)
        self.ctx = m.context(self.request,fixture.request,fixture.root,RECOVERY_COMMIT,RECOVERY_RUN)
        self.work = self.root/'work'
        self.run = dict(id=int(f.RUN_ID),head_sha=f.COMMIT,repository=dict(full_name=m.REPO),
                        path=request['source']['workflow_path'],status='completed',conclusion='failure')
        self.jobs = dict(total_count=len(workers),jobs=[dict(id=x['job_id'],run_id=int(f.RUN_ID),
            name=f"Repair candidate shard {x['shard']}",status='completed',conclusion=x['conclusion']) for x in workers])
        self.calls = []
        owner = self
        class API:
            repo = m.REPO
            def request(self,method,path,**kwargs):
                owner.calls.append((method,path,kwargs))
                if method != 'GET': raise AssertionError('Recovery must be read-only')
                if path.endswith('/jobs?per_page=100'): return copy.deepcopy(owner.jobs)
                if '/actions/runs/' in path: return copy.deepcopy(owner.run)
                ident = int(path.split('/artifacts/')[1].split('/')[0])
                return owner.zips[ident] if kwargs.get('binary') else copy.deepcopy(owner.assets[ident])
        self.api = API()

    def prepare(self):
        m.fetch(self.ctx,self.work,api=self.api)
        m.stage(self.ctx,self.work,decode=False)

    def retry_result(self, *, mismatch=False):
        fresh = self.work/'retry-candidate'
        original = f.BatchTests.artifacts/'worker-0'
        for name in b.payload_names({self.pair}):
            c.atomic(fresh/name,(original/name).read_bytes())
        for name in b.REPORTS:
            _, report = c.read_json(original/name)
            report['request_sha256'] = c.sha((self.work/'retry-request.json').read_bytes())
            if name == 'repair-baseline.json':
                report['clips'] = [x for x in report['clips'] if x['id'] == self.ident]; report['candidates'] = 1
            else:
                report['records'] = [x for x in report['records'] if (x['id'],x['seed']) == self.pair]
            if name == 'repair-audit.json' and mismatch:
                row = report['records'][0]
                row['asr'] = {model:f.fake_asr(fresh,f.BatchTests.jobs[self.ident],self.seed,model,True)
                              for model in ('small','turbo')}
                row['status'] = 'review_required'
            c.write_json(fresh/name,report)

    def test_recovery_preserves_61_pairs_adds_one_and_binds_both_execution_identities(self):
        self.prepare(); self.retry_result()
        _, staged = c.read_json(self.work/'recovery-staged.json')
        self.assertEqual(len(staged['preserved_partial_payloads']),59*4)
        result = m.finish(self.ctx,self.work,self.root/'merged',decode=False)
        merged = self.root/'merged'
        self.assertEqual(result['preserved_candidate_pairs'],61)
        self.assertEqual(result['new_candidates'],1)
        _, proof = c.read_json(merged/'repair-recovery.json')
        self.assertEqual(proof['origin_run_id'],f.RUN_ID)
        self.assertEqual(proof['origin_conclusion'],'failure')
        self.assertEqual(proof['recovery_run_id'],RECOVERY_RUN)
        self.assertEqual(proof['origin_source_commit'],f.COMMIT)
        self.assertEqual(proof['recovery_source_commit'],RECOVERY_COMMIT)
        self.assertFalse(proof['automatic_approval']); self.assertFalse(proof['publication_allowed'])
        for artifact_id,raw in self.zips.items():
            self.assertEqual((merged/'recovery-evidence/source-archives'/f'{artifact_id}.zip').read_bytes(),raw)
        for worker in proof['source_workers']:
            if worker['shard'] != 0:
                self.assertEqual(m.packet(self.work/'workers'/f"shard-{worker['shard']:03d}"),worker['files'])
        for item in staged['preserved_partial_payloads']:
            self.assertEqual(c.sha((merged/item['file']).read_bytes()),item['sha256'])
        for name in b.REPORTS:
            _, report = c.read_json(merged/name)
            self.assertTrue(report['complete'])
            self.assertEqual(report['recovery_provenance_sha256'],result['recovery_provenance_sha256'])
        self.assertFalse(list(merged.rglob('repair-overlay.json')))
        self.assertTrue(all(method == 'GET' for method,_,_ in self.calls))

    def test_original_helper_pin_cannot_be_relabelled_as_current_code(self):
        value = json.loads(self.request.read_bytes()); value['source']['helper_sha256']['repair-common.py'] = '0'*64
        c.write_json(self.request,value)
        with self.assertRaisesRegex(ValueError,'original_helper_checkout_required'):
            m.context(self.request,f.BatchTests.request,f.BatchTests.root,RECOVERY_COMMIT,RECOVERY_RUN)

    def test_failed_run_requires_each_other_job_to_be_successful(self):
        self.jobs['jobs'][1]['conclusion'] = 'failure'
        with self.assertRaisesRegex(ValueError,'source_job_conclusion_mismatch'):
            m.fetch(self.ctx,self.work,api=self.api)
        self.assertFalse(self.work.exists())
        self.jobs['jobs'][1]['conclusion'] = 'success'; self.run['conclusion'] = 'success'
        with self.assertRaisesRegex(ValueError,'pinned_failed_run_required'):
            m.fetch(self.ctx,self.work,api=self.api)

    def test_artifact_digest_and_actual_bytes_must_both_match(self):
        self.assets[10000]['digest'] = 'sha256:'+'0'*64
        with self.assertRaisesRegex(ValueError,'source_artifact_mismatch'):
            m.fetch(self.ctx,self.work,api=self.api)
        shutil.rmtree(self.work)
        self.assets[10000]['digest'] = 'sha256:'+c.sha(self.zips[10000]); self.zips[10000] += b'x'
        with self.assertRaisesRegex(ValueError,'source_archive_changed'):
            m.fetch(self.ctx,self.work,api=self.api)

    def test_partial_rejects_missing_second_pair_and_missing_timeout_proof(self):
        m.fetch(self.ctx,self.work,api=self.api)
        worker = self.work/'source-workers/shard-000'
        summary = worker/f'seed-{self.seed}/shard-000-summary.json'
        original = summary.read_bytes(); summary.write_bytes(b'{"records":[]}')
        with self.assertRaisesRegex(ValueError,'timeout_evidence_required'):
            m.verify_partial(self.ctx,worker,decode=False)
        summary.write_bytes(original)
        next(p for p in worker.rglob('*.mp3')).unlink()
        with self.assertRaisesRegex(ValueError,'partial_payload_coverage'):
            m.verify_partial(self.ctx,worker,decode=False)

    def test_existing_bytes_cannot_be_changed_even_with_self_consistent_staged_report(self):
        self.prepare(); self.retry_result()
        target = next((self.work/'workers/shard-001').rglob('*.mp3')); target.write_bytes(b'changed')
        _, staged = c.read_json(self.work/'recovery-staged.json')
        staged['source_workers'][1]['files'] = m.packet(self.work/'workers/shard-001')
        staged['source_workers'][1]['packet_sha256'] = c.sha(c.encoded(staged['source_workers'][1]['files']))
        c.write_json(self.work/'recovery-staged.json',staged)
        with self.assertRaisesRegex(ValueError,'staged_packet_pin_changed'):
            m.finish(self.ctx,self.work,self.root/'merged',decode=False)
        self.assertFalse((self.root/'merged').exists())

    def test_retry_failure_or_changed_source_remains_closed(self):
        self.prepare(); self.retry_result()
        path = self.work/'retry-candidate/repair-audit.json'; original = path.read_bytes()
        _, audit = c.read_json(path); audit['complete'] = False; c.write_json(path,audit)
        with self.assertRaisesRegex(ValueError,'retry_report_incomplete'):
            m.finish(self.ctx,self.work,self.root/'merged',decode=False)
        path.write_bytes(original)
        asr_path = r.asr_path(self.work/'retry-candidate',self.seed,'small',self.ident)
        _, row = c.read_json(asr_path); row['source'] += ' extra'; c.write_json(asr_path,row)
        with self.assertRaisesRegex(ValueError,'asr_source_mismatch'):
            m.finish(self.ctx,self.work,self.root/'merged',decode=False)
        self.assertFalse((self.root/'merged').exists())

    def test_recognizer_disagreement_is_preserved_without_approval_or_overwrite(self):
        self.prepare(); self.retry_result(mismatch=True)
        m.finish(self.ctx,self.work,self.root/'merged',decode=False)
        _, audit = c.read_json(self.root/'merged/repair-audit.json')
        row = next(x for x in audit['records'] if (x['id'],x['seed']) == self.pair)
        self.assertEqual(row['status'],'review_required')
        self.assertFalse(row['automatic_approval'])
        with self.assertRaisesRegex(ValueError,'output_must_be_new'):
            m.finish(self.ctx,self.work,self.root/'merged',decode=False)


if __name__ == '__main__': unittest.main()
