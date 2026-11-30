"""Collect explicitly selected Actions speech-audit evidence; never approve it.

Run identities are supplied by the coordinating review. Every transcript is
revalidated against the current source job and its restored MP3 hash. Rerun
artifacts may fill missing shards, but contradictory duplicate evidence fails.
"""
from __future__ import annotations
import argparse
import collections
import importlib
import io
import json
from pathlib import Path
import re
import zipfile

c = importlib.import_module('bake-common')
full = importlib.import_module('asr-full-run')
from publish_batches import GitHub

class CachedEvidence:
    """Read connector-fetched API metadata and exact downloaded artifact archives."""
    def __init__(self,path):
        self.path=Path(path); self.value=json.loads(self.path.read_text())
        c.require(self.value.get('schema') == 'chagok-downloaded-asr-evidence/v1','cached_evidence_schema')
    def request(self,method,url,binary=False):
        c.require(method=='GET','cached_evidence_is_read_only')
        if '/actions/artifacts/' in url:
            ident=url.rsplit('/',2)[1]
            item=self.value['archives'][ident]
            path=self.path.parent/item['file']
            c.require(path.resolve().is_relative_to(self.path.parent.resolve()),'cached_archive_path')
            raw=path.read_bytes()
            c.require(c.sha(raw)==item['sha256'],'cached_archive_digest')
            return raw
        match=re.search(r'/actions/runs/(\d+)',url)
        c.require(match is not None,'unexpected_cached_metadata')
        run=self.value['runs'][match[1]]
        if '/artifacts?' in url:
            page=int(url.rsplit('page=',1)[1])
            return {'artifacts':run['artifacts'][(page-1)*100:page*100]}
        return run['run']

def collect(data_dir, request_path, output_dir, repo, cached=None):
    _, plan, jobs, delta, _ = c.verify_plan(data_dir)
    _, request = c.read_json(request_path)
    c.require(request.get('schema') == 'chagok-asr-collection-request/v1'
        and request.get('corpus_sha256') == plan['corpus_sha256'], 'collection_request_contract')
    original = c.original_jobs(corpus_path=c.UPSTREAM / 'corpus.json.gz')
    phases = request.get('phases')
    c.require(isinstance(phases,list) and set(phases) <= {'reuse','delta'} and phases,
        'collection_phases_invalid')
    expected = {ident:job for ident,job in jobs.items()
        if ('delta' if ident in delta else 'reuse') in phases}
    runs = request.get('runs')
    c.require(isinstance(runs,list) and runs and len(runs) <= 20, 'collection_runs_invalid')
    api = CachedEvidence(cached) if cached else GitHub(repo)
    rows, evidence, shard_coverage = {}, [], set()
    for selected in runs:
        run_id, commit, phase = selected.get('run_id'), selected.get('source_commit'), selected.get('phase')
        c.require(type(run_id) is int and run_id > 0 and re.fullmatch('[a-f0-9]{40}',commit or '')
            and phase in phases and c.HASH.fullmatch(selected.get('request_sha256','')),
            'collection_run_identity_invalid')
        run = api.request('GET',f'/repos/{repo}/actions/runs/{run_id}')
        c.require(run.get('head_sha') == commit and run.get('path') == '.github/workflows/chagok-full-speech-audit.yml',
            'collection_run_source_changed')
        assets = []
        for page in range(1,5):
            part = api.request('GET',f'/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100&page={page}')['artifacts']
            assets.extend(part)
            if len(part)<100:break
        c.require(len(assets) <= 300, 'too_many_audit_artifacts')
        for asset in assets:
            match = re.fullmatch(r'chagok-v2-asr-(reuse|delta)-s(\d+)-' + str(run_id), asset['name'])
            if not match:continue
            c.require(match[1] == phase and not asset.get('expired'), 'artifact_phase_or_retention')
            raw = api.request('GET', f'/repos/{repo}/actions/artifacts/{int(asset["id"])}/zip', binary=True)
            if asset.get('digest'):
                c.require(asset['digest'] == 'sha256:' + c.sha(raw), 'artifact_digest_mismatch')
            archive = zipfile.ZipFile(io.BytesIO(raw))
            c.require(len(archive.infolist()) <= 1000 and sum(x.file_size for x in archive.infolist()) < 16*1024*1024,
                'artifact_uncompressed_limit')
            names = archive.namelist()
            c.require(len(names) == len(set(names)) and all(not n.startswith('/') and '..' not in Path(n).parts for n in names),
                'artifact_paths_invalid')
            def read(name):
                data = archive.read(name)
                c.require(len(data) < 8*1024*1024, 'artifact_json_size')
                return data, json.loads(data)
            prepared_raw, prepared = read('prepared.json')
            jobs_raw, selected_jobs = read('jobs.json')
            _, sealed = read('results/sealed-summary.json')
            c.require(prepared.get('schema') == full.PREPARED_SCHEMA and prepared.get('complete') is True
                and prepared.get('request_sha256') == selected['request_sha256']
                and prepared.get('workflow_source_commit') == commit
                and str(prepared.get('workflow_run_id')) == str(run_id)
                and prepared.get('phase') == phase and prepared.get('shard') == int(match[2])
                and prepared.get('corpus_sha256') == plan['corpus_sha256']
                and prepared.get('jobs_sha256') == c.sha(jobs_raw), 'artifact_prepared_identity')
            source, source_jobs, eligible, shards = full.phase_sources(plan,jobs,delta,phase,original)
            c.require(prepared.get('source_corpus_sha256') == source
                and prepared.get('model_pins') == full.recognizer.MODELS
                and prepared.get('model_names') == ['small','turbo']
                and prepared.get('settings') == full.SETTINGS, 'artifact_recognition_provenance')
            wanted = full.selected_jobs(source_jobs,eligible,int(match[2]),shards)
            current = {job['id']:job for job in selected_jobs}
            c.require(len(current) == len(selected_jobs) == len(wanted)
                and set(current) == set(wanted), 'artifact_source_partition')
            for ident, job in current.items():
                c.require(all(job.get(k) == jobs[ident][k] for k in ['id','text','lang','language']),
                    'artifact_source_manuscript_mismatch')
            pins = {row['id']:row for row in prepared['clips']}
            c.require(set(pins) == set(wanted) and len(pins) == len(prepared['clips']), 'artifact_audio_inventory')
            c.require(sealed.get('schema') == full.SEALED_SCHEMA and sealed.get('publication_allowed') is False,
                'artifact_must_not_claim_approval')
            accepted = 0
            for ident, job in current.items():
                filename = f'results/{ident}.asr.json'
                if filename not in names:continue
                _, result = read(filename)
                result = full.validate_result(result,job,pins[ident],prepared)
                if ident in rows:
                    c.require(rows[ident]['mp3_sha256'] == result['mp3_sha256']
                        and rows[ident]['attempts'] == result['attempts'], 'contradictory_duplicate_evidence')
                result['references'] = jobs[ident].get('references',[])
                rows[ident] = result; accepted += 1
            if accepted == len(wanted):shard_coverage.add((phase,int(match[2])))
            evidence.append(dict(run_id=run_id,source_commit=commit,artifact_id=asset['id'],
                artifact_sha256=c.sha(raw),phase=phase,shard=int(match[2]),checked=accepted,expected=len(wanted)))
    c.require(set(rows) <= set(expected), 'unexpected_collected_source')
    output = Path(output_dir);output.mkdir(parents=True,exist_ok=True)
    ordered = [rows[key] for key in sorted(rows)]
    pending = sorted(set(expected)-set(rows))
    report = dict(schema='chagok-asr-collection/v1',version=c.VERSION,
        corpus_sha256=plan['corpus_sha256'],sentences_sha256=plan['sentences_sha256'],
        phases=phases,complete=not pending,expected=len(expected),checked=len(rows),
        pending_ids=pending,statuses=dict(collections.Counter(r['status'] for r in ordered)),
        languages=dict(collections.Counter(r['language'] for r in ordered)),
        artifacts=evidence,completed_shards=len(shard_coverage),publication_allowed=False,results=ordered)
    c.write_json(output/'summary.json',report)
    c.write_json(output/'review-required.json',[r for r in ordered if r['status'] != 'matched'])
    print(json.dumps({k:v for k,v in report.items() if k not in ['results','artifacts','pending_ids']},ensure_ascii=False))
    if request.get('require_complete') and pending:
        raise ValueError('Requested complete evidence still has missing clips')
    return report

def main():
    p=argparse.ArgumentParser()
    for arg in ['data-dir','request','output-dir','repo']:p.add_argument('--'+arg,required=True)
    p.add_argument('--cached-evidence')
    args=p.parse_args();collect(args.data_dir,args.request,args.output_dir,args.repo,args.cached_evidence)

if __name__=='__main__':main()
