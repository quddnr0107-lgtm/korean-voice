"""Recover one missing exact-seed candidate without rewriting its failed origin.

Only this explicitly pinned reader accepts a failed source run. Common artifact
fetch still requires a successful run. Source ZIPs, successful worker packets and
all existing candidate/ASR bytes are preserved. The unchanged repair-run handles
the one retry; unchanged strict worker/merge validators check the completed batch.
"""
from __future__ import annotations
import argparse
import copy
import importlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import zipfile

b = importlib.import_module('repair-batch')
io = importlib.import_module('bake-final-io')
r, c = b.r, b.c
REPO = 'quddnr0107-lgtm/korean-voice'
SCHEMA = 'chagok-bora-repair-recovery-request/v1'


def context(request_path, global_request, data_dir, commit, run_id):
    raw, request = c.read_json(request_path)
    c.require(request.get('schema') == SCHEMA and request.get('repository') == REPO
              and request.get('authorized_to_generate') is True and request.get('candidate_only') is True
              and request.get('automatic_approval') is False and request.get('publication_allowed') is False,
              'recovery_explicit_scope_required')
    source = request['source']
    origin = b.context(global_request, data_dir, source['head_sha'], source['run_id'])
    c.require(source.get('helper_sha256') == origin['identity']['helper_sha256'],
              'recovery_original_helper_checkout_required')
    c.require(origin['request_sha'] == request.get('global_request_sha256')
              and source.get('conclusion') == 'failure'
              and source.get('workflow_path') == '.github/workflows/chagok-repair-batch.yml'
              and re.fullmatch('[a-f0-9]{40}', commit or '') and re.fullmatch('[1-9][0-9]*', str(run_id))
              and str(run_id) != str(source['run_id']), 'recovery_identity_invalid')
    workers, failed = source['workers'], source['failed_shard']
    c.require(type(failed) is int and 0 <= failed < origin['identity']['shards']
              and [x['shard'] for x in workers] == list(range(origin['identity']['shards']))
              and len({x['job_id'] for x in workers}) == len(workers), 'recovery_worker_pin_coverage')
    for worker in workers:
        spec = io.artifact_spec(worker['artifact'])
        c.require(spec['run_id'] == source['run_id'] and spec['head_sha'] == source['head_sha']
                  and spec['workflow_path'] == source['workflow_path']
                  and spec['name'] == f"chagok-v2-repair-batch-s{worker['shard']}-{source['run_id']}"
                  and type(spec.get('bytes')) is int and 0 < spec['bytes'] <= io.MAX_ASSET_BYTES
                  and type(worker['job_id']) is int and worker['job_id'] > 0
                  and worker['conclusion'] == ('failure' if worker['shard'] == failed else 'success'),
                  'recovery_worker_identity_invalid')
    retry = request['retry']
    _, _, partition = b.partition(origin, failed)
    c.require(retry.get('id') in partition['selected_ids']
              and retry.get('seed') in origin['cases'][retry['id']]['seeds']
              and retry.get('failure_code') == 'generation_timeout_480s'
              and request.get('max_new_candidates') == 1, 'recovery_single_original_pair_required')
    identity = dict(recovery_request_sha256=c.sha(raw), global_request_sha256=origin['request_sha'],
                    origin_run_id=str(source['run_id']), origin_source_commit=source['head_sha'],
                    origin_conclusion='failure', recovery_run_id=str(run_id), recovery_source_commit=commit,
                    corpus_sha256=origin['plan']['corpus_sha256'],
                    helper_sha256={name:c.sha((r.ROOT/name).read_bytes()) for name in
                                   ('repair-recovery.py','bake-final-io.py','repair-run.py','repair-common.py','repair-batch.py')})
    return dict(raw=raw, request=request, origin=origin, identity=identity, data_dir=data_dir)


def packet(root):
    root = Path(root)
    c.require(root.is_dir() and not root.is_symlink(), 'recovery_packet_directory_invalid')
    rows = []
    for path in sorted(root.rglob('*')):
        c.require(not path.is_symlink(), 'recovery_packet_symlink')
        if path.is_dir(): continue
        raw = c.regular(path).read_bytes()
        rows.append(dict(file=path.relative_to(root).as_posix(), bytes=len(raw), sha256=c.sha(raw)))
    return rows


def source_packet(root, worker):
    spec = worker['artifact']
    raw = c.regular(Path(root)/'source-archives'/f"{spec['artifact_id']}.zip",io.MAX_ASSET_BYTES).read_bytes()
    c.require(len(raw) == spec['bytes'] and c.sha(raw) == spec['sha256'],'recovery_source_packet_changed')
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        files = [x for x in archive.infolist() if not x.is_dir()]
        markers = [x for x in files if io.relative(x.filename).name == b.PARTITION_FILE]
        c.require(len(markers) == 1,'recovery_archive_worker_ambiguous')
        prefix = io.relative(markers[0].filename).parent
        rows = []
        for member in files:
            name = io.relative(member.filename).relative_to(prefix).as_posix()
            payload = archive.read(member)
            rows.append(dict(file=name,bytes=len(payload),sha256=c.sha(payload)))
    return sorted(rows,key=lambda x:x['file'])


def fetch(ctx, work_dir, *, api=None):
    root, request = Path(work_dir), ctx['request']
    c.require(not root.exists(), 'recovery_new_work_directory_required')
    source = request['source']; api = api or io.GitHub(REPO)
    c.require(api.repo == REPO, 'recovery_repository_mismatch')
    run = api.request('GET', f"/repos/{REPO}/actions/runs/{source['run_id']}")
    c.require(run.get('id') == source['run_id'] and run.get('head_sha') == source['head_sha']
              and run.get('repository',{}).get('full_name') == REPO
              and run.get('path') == source['workflow_path'] and run.get('status') == 'completed'
              and run.get('conclusion') == 'failure', 'recovery_pinned_failed_run_required')
    jobs = api.request('GET', f"/repos/{REPO}/actions/runs/{source['run_id']}/jobs?per_page=100")
    rows = jobs.get('jobs', [])
    c.require(jobs.get('total_count') == len(rows) and len({x['id'] for x in rows}) == len(rows),
              'recovery_complete_job_metadata_required')
    by_id = {x['id']:x for x in rows}
    for worker in source['workers']:
        job = by_id.get(worker['job_id'], {})
        c.require(job.get('run_id') == source['run_id']
                  and job.get('name') == f"Repair candidate shard {worker['shard']}"
                  and job.get('status') == 'completed' and job.get('conclusion') == worker['conclusion'],
                  'recovery_source_job_conclusion_mismatch')
    root.mkdir(parents=True)
    c.write_json(root/'source-run.json', run); c.write_json(root/'source-jobs.json', jobs)
    for worker in source['workers']:
        spec = worker['artifact']; ident = spec['artifact_id']
        metadata = api.request('GET', f'/repos/{REPO}/actions/artifacts/{ident}')
        c.require(metadata.get('id') == ident and metadata.get('name') == spec['name']
                  and metadata.get('expired') is False and metadata.get('size_in_bytes') == spec['bytes']
                  and metadata.get('digest') == 'sha256:' + spec['sha256']
                  and metadata.get('workflow_run',{}).get('id') == source['run_id']
                  and metadata['workflow_run'].get('head_sha') == source['head_sha'], 'recovery_source_artifact_mismatch')
        raw = io.download_artifact_zip(api, f'/repos/{REPO}/actions/artifacts/{ident}/zip')
        c.require(len(raw) == spec['bytes'] and c.sha(raw) == spec['sha256'], 'recovery_source_archive_changed')
        c.atomic(root/'source-archives'/f'{ident}.zip', raw)
        c.write_json(root/'source-archives'/f'{ident}.metadata.json', metadata)
        io.safe_extract(raw, root/'source-workers'/f"shard-{worker['shard']:03d}")
    c.write_json(root/'recovery-fetch.json', dict(schema='chagok-bora-repair-recovery-fetch/v1', **ctx['identity']))


def verify_partial(ctx, root, *, decode=True):
    origin, retry = ctx['origin'], ctx['request']['retry']
    shard = ctx['request']['source']['failed_shard']; root = Path(root)
    _, subset_raw, metadata = b.partition(origin, shard)
    c.require((root/b.SUBSET_FILE).read_bytes() == subset_raw
              and c.read_json(root/b.PARTITION_FILE)[1] == metadata
              and not (root/b.SEAL_FILE).exists(), 'recovery_partial_partition_or_seal_changed')
    reports = {name:c.read_json(root/name)[1] for name in b.REPORTS}
    baseline, generated, audit = [reports[name] for name in b.REPORTS]
    for report, schema, complete in ((baseline,'baseline',True),(generated,'candidates',False),(audit,'audit',False)):
        c.require(report.get('schema') == f'chagok-bora-repair-{schema}/v1'
                  and report.get('request_sha256') == metadata['subset_request_sha256']
                  and report.get('corpus_sha256') == origin['plan']['corpus_sha256']
                  and report.get('complete') is complete, 'recovery_partial_report_contract')
    ids = metadata['selected_ids']; missing = (retry['id'], retry['seed'])
    pairs = {(ident, seed) for ident in ids for seed in origin['cases'][ident]['seeds']}
    bases = {x['id']:x for x in baseline['clips']}
    c.require(len(baseline['clips']) == len(bases) == len(ids) and set(bases) == set(ids)
              and baseline.get('candidates') == len(pairs), 'recovery_partial_baseline_coverage')
    maps = []
    for report in (generated, audit):
        rows = report['records']; by_pair = {(x['id'],x['seed']):x for x in rows}
        c.require(report.get('automatic_approval') is False and report.get('production_eligible') is False
                  and len(rows) == len(by_pair) == len(pairs) and set(by_pair) == pairs, 'recovery_partial_pair_coverage')
        maps.append(by_pair)
    made, checked = maps
    c.require(made[missing]['status'] == 'unavailable' and checked[missing]['status'] == 'incomplete'
              and checked[missing].get('automatic_approval') is False
              and len(audit.get('errors',[])) == 1
              and (audit['errors'][0].get('id'), audit['errors'][0].get('seed'), audit['errors'][0].get('stage'))
                  == (*missing, 'candidate'), 'recovery_only_requested_failure_allowed')
    summary = c.read_json(root/f"seed-{retry['seed']}"/'shard-000-summary.json')[1]
    failed = [x for x in summary['records'] if x.get('status') == 'failed']
    c.require(len(failed) == 1 and failed[0].get('id') == retry['id']
              and len(failed[0].get('attempts',[])) == 1
              and failed[0]['attempts'][0].get('code') == retry['failure_code'], 'recovery_timeout_evidence_required')
    available = pairs - {missing}; wanted = b.payload_names(available)
    optional = {f'seed-{seed}/{name}' for seed in metadata['seeds'] for name in ('jobs.json','shard-000-summary.json')}
    optional |= {f'seed-{seed}/asr-{model}/summary.json' for seed in metadata['seeds'] for model in ('small','turbo')}
    names = {x['file'] for x in packet(root)}
    required = wanted | {b.SUBSET_FILE,b.PARTITION_FILE,*b.REPORTS}
    c.require(required <= names and names <= required | optional, 'recovery_partial_payload_coverage')
    for ident in ids:
        c.require(all(c.HASH.fullmatch(bases[ident].get(key,'')) for key in b.HASH_FIELDS)
                  and bases[ident]['mp3_sha256'] == origin['cases'][ident]['original_mp3_sha256'], 'recovery_baseline_pin_changed')
    for ident, seed in sorted(available):
        job = origin['jobs'][ident]
        _, _, pins = r.candidate_pair(r.candidate_directory(root,seed),job,seed,decode=decode)
        c.require(pins['model_asset_manifest_sha256'] == bases[ident]['model_asset_manifest_sha256'], 'recovery_model_changed')
        for report_row in (made[(ident,seed)],checked[(ident,seed)]):
            c.require(all(report_row.get(key) == value for key,value in pins.items())
                      and report_row.get('original_mp3_sha256') == bases[ident]['mp3_sha256'], 'recovery_existing_pair_changed')
        proof = {model:r.check_asr(c.regular(r.asr_path(root,seed,model,ident)).read_bytes(),job,pins['mp3_sha256'],model)
                 for model in ('small','turbo')}
        status = 'both_normalized_exact' if all(x['exact_normalized'] for x in proof.values()) else 'review_required'
        c.require(made[(ident,seed)]['status'] == 'generated' and checked[(ident,seed)].get('asr') == proof
                  and checked[(ident,seed)]['status'] == status and checked[(ident,seed)]['automatic_approval'] is False,
                  'recovery_existing_asr_changed')
    return reports, [x for x in packet(root) if x['file'] in wanted]


def retry_request(ctx):
    value = copy.deepcopy(ctx['origin']['request']); retry = ctx['request']['retry']
    case = copy.deepcopy(ctx['origin']['cases'][retry['id']]); case['seeds'] = [retry['seed']]
    value['cases'] = [case]
    value['recovery'] = dict(ctx['identity'], scope='one_originally_missing_pair', retry=retry)
    return value


def stage(ctx, work_dir, *, decode=True):
    root = Path(work_dir)
    _, receipt = c.read_json(root/'recovery-fetch.json')
    c.require(receipt == dict(schema='chagok-bora-repair-recovery-fetch/v1',**ctx['identity']), 'recovery_fetch_identity_changed')
    working = root/'workers'; c.require(not working.exists(), 'recovery_stage_must_be_new')
    packets, existing = [], []
    for worker in ctx['request']['source']['workers']:
        shard = worker['shard']; extracted = root/'source-workers'/f'shard-{shard:03d}'
        source = io.unique_file(extracted,b.PARTITION_FILE).parent
        c.require(packet(source) == source_packet(root,worker),'recovery_extracted_packet_changed')
        if shard == ctx['request']['source']['failed_shard']:
            _, existing = verify_partial(ctx,source,decode=decode)
        else:
            b.verify_worker(ctx['origin'],source,shard,require_seal=True,decode=False)
        members = packet(source)
        packets.append(dict(shard=shard,artifact=worker['artifact'],job_id=worker['job_id'],conclusion=worker['conclusion'],
                            packet_sha256=c.sha(c.encoded(members)),files=members))
        shutil.copytree(source,working/f'shard-{shard:03d}')
    digest = c.write_json(root/'retry-request.json',retry_request(ctx))
    c.write_json(root/'recovery-staged.json',dict(schema='chagok-bora-repair-recovery-staged/v1',**ctx['identity'],
        source_workers=packets,preserved_partial_payloads=existing,retry_request_sha256=digest))


def finish(ctx, work_dir, output_dir, *, decode=True):
    c.require(not os.environ.get('GITHUB_TOKEN') and not os.environ.get('GH_TOKEN'),'recovery_finish_has_credentials')
    root, output = Path(work_dir),Path(output_dir)
    c.require(not output.exists(), 'recovery_output_must_be_new')
    _, staged = c.read_json(root/'recovery-staged.json')
    c.require(all(staged.get(key) == value for key,value in ctx['identity'].items()),'recovery_stage_identity_changed')
    retry_raw = (root/'retry-request.json').read_bytes()
    c.require(retry_raw == c.encoded(retry_request(ctx)) and c.sha(retry_raw) == staged['retry_request_sha256'],
              'recovery_retry_request_changed')
    failed = ctx['request']['source']['failed_shard']; retry = ctx['request']['retry']; pair = (retry['id'],retry['seed'])
    c.require(len(staged.get('source_workers',[])) == len(ctx['request']['source']['workers'])
              and [x['shard'] for x in staged['source_workers']] == [x['shard'] for x in ctx['request']['source']['workers']],
              'recovery_staged_worker_coverage_changed')
    for worker, staged_worker in zip(ctx['request']['source']['workers'],staged['source_workers']):
        shard = worker['shard']; spec = worker['artifact']
        members = source_packet(root,worker)
        c.require(staged_worker['artifact'] == spec and staged_worker['job_id'] == worker['job_id']
                  and staged_worker['conclusion'] == worker['conclusion'] and staged_worker['files'] == members
                  and staged_worker['packet_sha256'] == c.sha(c.encoded(members)),'recovery_staged_packet_pin_changed')
        source = io.unique_file(root/'source-workers'/f'shard-{shard:03d}',b.PARTITION_FILE).parent
        c.require(packet(source) == members and packet(root/'workers'/f'shard-{shard:03d}') == members,
                  'recovery_preserved_worker_changed')
    target = root/'workers'/f'shard-{failed:03d}'
    original, _ = verify_partial(ctx,target,decode=False)
    fresh = root/'retry-candidate'; reports = {name:c.read_json(fresh/name)[1] for name in b.REPORTS}
    baseline, made, audit = [reports[name] for name in b.REPORTS]
    for report,schema in ((baseline,'baseline'),(made,'candidates'),(audit,'audit')):
        c.require(report.get('schema') == f'chagok-bora-repair-{schema}/v1' and report.get('complete') is True
                  and report.get('request_sha256') == c.sha(retry_raw)
                  and report.get('corpus_sha256') == ctx['identity']['corpus_sha256'], 'recovery_retry_report_incomplete')
    old_base = next(x for x in original['repair-baseline.json']['clips'] if x['id'] == retry['id'])
    c.require(baseline.get('clips') == [old_base] and baseline.get('candidates') == 1 and audit.get('errors') == [],
              'recovery_retry_baseline_or_audit_changed')
    job = ctx['origin']['jobs'][retry['id']]
    _, _, pins = r.candidate_pair(r.candidate_directory(fresh,retry['seed']),job,retry['seed'],decode=decode)
    c.require(pins['model_asset_manifest_sha256'] == old_base['model_asset_manifest_sha256'],'recovery_retry_model_changed')
    proof = {model:r.check_asr(c.regular(r.asr_path(fresh,retry['seed'],model,retry['id'])).read_bytes(),
                               job,pins['mp3_sha256'],model) for model in ('small','turbo')}
    status = 'both_normalized_exact' if all(x['exact_normalized'] for x in proof.values()) else 'review_required'
    for report,wanted_status in ((made,'generated'),(audit,status)):
        rows = report.get('records',[])
        c.require(report.get('automatic_approval') is False and report.get('production_eligible') is False
                  and len(rows) == 1 and all(rows[0].get(key) == value for key,value in pins.items())
                  and rows[0].get('status') == wanted_status and rows[0].get('original_mp3_sha256') == old_base['mp3_sha256'],
                  'recovery_retry_candidate_mismatch')
    c.require(audit['records'][0].get('asr') == proof and audit['records'][0].get('automatic_approval') is False,
              'recovery_retry_asr_mismatch')
    for name in b.payload_names({pair}):
        c.require(not (target/name).exists(), 'recovery_never_overwrites_candidate')
        c.atomic(target/name,c.regular(fresh/name).read_bytes())
    for name,report in (('repair-candidates.json',made),('repair-audit.json',audit)):
        rebuilt = copy.deepcopy(original[name])
        rebuilt['records'] = [report['records'][0] if (row['id'],row['seed']) == pair else row for row in rebuilt['records']]
        rebuilt.update(complete=True,recovery=dict(ctx['identity'],retry=retry))
        if name == 'repair-audit.json': rebuilt['errors'] = []
        c.write_json(target/name,rebuilt)
    for item in staged['preserved_partial_payloads']:
        raw = c.regular(target/item['file']).read_bytes()
        c.require(len(raw) == item['bytes'] and c.sha(raw) == item['sha256'],'recovery_existing_payload_changed')
    b.seal(ctx['origin'],target,failed,None,decode=decode)
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='repair-recovery-',dir=output.parent) as temp:
        merged = Path(temp)/'merged'
        marker = b.merge(ctx['origin'],root/'workers',merged,decode=False)
        evidence = merged/'recovery-evidence'; evidence.mkdir()
        shutil.copytree(root/'source-archives',evidence/'source-archives')
        for name in ('source-run.json','source-jobs.json','recovery-fetch.json','recovery-staged.json','retry-request.json'):
            shutil.copyfile(root/name,evidence/name)
        c.atomic(evidence/'recovery-request.json',ctx['raw'])
        for name in b.REPORTS: shutil.copyfile(fresh/name,evidence/('retry-'+name))
        provenance = dict(schema='chagok-bora-repair-recovery/v1',**ctx['identity'],
            origin_status='completed_failure',source_workers=staged['source_workers'],
            preserved_partial_payloads=staged['preserved_partial_payloads'],retry=retry,new_candidate=pins,new_asr=proof,
            retry_request_sha256=c.sha(retry_raw),evidence_files=packet(evidence),
            origin_batch_identity_retained=True,recovery_is_new_execution=True,
            automatic_approval=False,publication_allowed=False)
        recovery_sha = c.write_json(merged/'repair-recovery.json',provenance)
        for name,key in zip(b.REPORTS,('baseline_sha256','candidate_report_sha256','audit_sha256')):
            _, report = c.read_json(merged/name)
            report['recovery_provenance_sha256'] = recovery_sha
            marker[key] = c.write_json(merged/name,report)
        marker.update(recovery_provenance_sha256=recovery_sha,recovery_source_commit=ctx['identity']['recovery_source_commit'],
                      recovery_run_id=ctx['identity']['recovery_run_id'],origin_conclusion='failure')
        c.write_json(merged/'repair-batch-merged.json',marker)
        merged.replace(output)
    return dict(status='recovered_candidates_require_explicit_review',new_candidates=1,
                preserved_candidate_pairs=ctx['origin']['identity']['global_candidates']-1,
                recovery_provenance_sha256=recovery_sha,audit_sha256=marker['audit_sha256'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['fetch','stage','finish'])
    for name in ('request','global-request','data-dir','work-dir','source-commit','run-id'):
        parser.add_argument('--'+name,required=True)
    parser.add_argument('--output-dir')
    args = parser.parse_args()
    ctx = context(args.request,args.global_request,args.data_dir,args.source_commit,args.run_id)
    if args.command == 'fetch': result = fetch(ctx,args.work_dir)
    elif args.command == 'stage': result = stage(ctx,args.work_dir)
    else:
        c.require(args.output_dir is not None,'recovery_output_required')
        result = finish(ctx,args.work_dir,args.output_dir)
    print(json.dumps(result or dict(status=args.command+'_complete'),ensure_ascii=False),flush=True)


if __name__ == '__main__': main()
