"""Partition and verify seed-candidate batches without approving or publishing.

The existing repair-run prepare/render/audit commands do the work unchanged.
Each worker receives at most 30 sorted IDs and one or two seeds per ID, so its
one render invocation loads OriginalBora once. Complete worker evidence is sealed
and revalidated before an atomic merge into repair-overlay.approve's input format.
"""
from __future__ import annotations

import argparse
import copy
import importlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

r = importlib.import_module('repair-common')
c = r.c
MAX_IDS, MAX_SHARDS, MAX_PARALLEL = 30, 256, 20
PARTITION_SCHEMA = 'chagok-bora-repair-batch-partition/v1'
SEAL_SCHEMA = 'chagok-bora-repair-batch-seal/v1'
MERGED_SCHEMA = 'chagok-bora-repair-batch-merged/v1'
PARTITION_FILE, SEAL_FILE = 'repair-batch-partition.json', 'repair-batch-shard.json'
SUBSET_FILE = 'subset-request.json'
REPORTS = ('repair-baseline.json', 'repair-candidates.json', 'repair-audit.json')
HASH_FIELDS = ('mp3_sha256', 'receipt_sha256', 'model_asset_manifest_sha256')


def immutable(path, raw):
    path = Path(path)
    if path.exists():
        c.require(c.regular(path).read_bytes() == raw, 'batch_immutable_file_conflict')
    else:
        c.atomic(path, raw)


def context(request_path, data_dir, source_commit, run_id):
    c.require(isinstance(source_commit, str) and re.fullmatch('[a-f0-9]{40}', source_commit),
              'batch_full_source_commit_required')
    run_id = str(run_id)
    c.require(re.fullmatch('[1-9][0-9]{0,19}', run_id), 'batch_run_id_invalid')
    request_sha, request, plan, jobs, cases = r.request(request_path, data_dir)
    raw = c.regular(Path(request_path)).read_bytes()
    c.require(c.sha(raw) == request_sha, 'batch_global_request_changed')
    c.require(all(1 <= len(case['seeds']) <= 2 for case in cases.values()),
              'batch_one_or_two_seeds_per_case_required')
    seeds = sorted({seed for case in cases.values() for seed in case['seeds']})
    shards = (len(cases) + MAX_IDS - 1) // MAX_IDS
    c.require(1 <= shards <= MAX_SHARDS, 'batch_matrix_limit_exceeded')
    parallel = request.get('max_parallel', MAX_PARALLEL)
    c.require(type(parallel) is int and 1 <= parallel <= 40, 'batch_max_parallel_invalid')
    identity = dict(version=c.VERSION, global_request_sha256=request_sha,
                    source_commit=source_commit, workflow_run_id=run_id,
                    corpus_sha256=plan['corpus_sha256'], plan_sha256=request['plan_sha256'],
                    renderer_sha256=request['renderer_sha256'], recognizer_sha256=request['recognizer_sha256'],
                    helper_sha256={name:c.sha((r.ROOT / name).read_bytes())
                                   for name in ('repair-common.py', 'repair-run.py', 'repair-overlay.py', 'repair-batch.py')},
                    shards=shards, max_ids_per_worker=MAX_IDS, max_seeds_per_case=2,
                    max_parallel_requested=parallel, max_parallel=min(parallel, shards),
                    global_seeds=seeds, global_ids=len(cases),
                    global_candidates=sum(len(case['seeds']) for case in cases.values()),
                    automatic_approval=False, production_eligible=False, publication_allowed=False)
    return dict(request=request, raw=raw, request_sha=request_sha, plan=plan, jobs=jobs,
                cases=cases, ids=sorted(cases), identity=identity)


def partition(ctx, shard):
    c.require(type(shard) is int and 0 <= shard < ctx['identity']['shards'], 'batch_shard_invalid')
    selected = ctx['ids'][shard * MAX_IDS:(shard + 1) * MAX_IDS]
    seeds = sorted({seed for ident in selected for seed in ctx['cases'][ident]['seeds']})
    metadata = dict(ctx['identity'], shard=shard, selected_ids=selected,
                    seeds=seeds, expected_ids=len(selected),
                    expected_candidates=sum(len(ctx['cases'][ident]['seeds']) for ident in selected))
    subset = copy.deepcopy(ctx['request'])
    subset['cases'] = [copy.deepcopy(ctx['cases'][ident]) for ident in selected]
    subset['batch'] = dict(schema=PARTITION_SCHEMA, **metadata)
    raw = c.encoded(subset)
    return subset, raw, dict(schema=PARTITION_SCHEMA, **metadata, subset_request_sha256=c.sha(raw))


def split(ctx, shard, output_dir):
    output = Path(output_dir)
    c.require(not output.is_symlink() and (not output.exists() or not any(output.iterdir())),
              'batch_fresh_worker_directory_required')
    _, raw, metadata = partition(ctx, shard)
    output.mkdir(parents=True, exist_ok=True)
    immutable(output / SUBSET_FILE, raw)
    immutable(output / PARTITION_FILE, c.encoded(metadata))
    return metadata


def file_inventory(root):
    files = []
    for path in sorted(root.rglob('*')):
        c.require(not path.is_symlink(), 'batch_symlink_forbidden')
        if path.is_dir():
            continue
        raw = c.regular(path).read_bytes()
        name = path.relative_to(root).as_posix()
        if name != SEAL_FILE:
            files.append(dict(file=name, bytes=len(raw), sha256=c.sha(raw)))
    return files


def payload_names(pairs):
    return {f'seed-{seed}/{ident}{suffix}' for ident, seed in pairs
            for suffix in ('.mp3', '.receipt.json')} | {
                f'seed-{seed}/asr-{model}/{ident}.asr.json' for ident, seed in pairs
                for model in ('small', 'turbo')}


def verify_worker(ctx, root, shard, *, require_seal, baseline_dir=None, decode=True):
    root = Path(root)
    c.require(root.is_dir() and not root.is_symlink(), 'batch_worker_directory_invalid')
    subset, subset_raw, metadata = partition(ctx, shard)
    c.require(c.regular(root / SUBSET_FILE).read_bytes() == subset_raw, 'batch_subset_request_mismatch')
    _, actual_partition = c.read_json(root / PARTITION_FILE)
    c.require(actual_partition == metadata, 'batch_partition_identity_mismatch')
    ids, seeds, request_sha = metadata['selected_ids'], metadata['seeds'], metadata['subset_request_sha256']
    expected_pairs = {(ident, seed) for ident in ids for seed in ctx['cases'][ident]['seeds']}
    required = {SUBSET_FILE, PARTITION_FILE, *REPORTS} | payload_names(expected_pairs)
    optional = {f'seed-{seed}/{name}' for seed in seeds for name in ('jobs.json', 'shard-000-summary.json')}
    optional |= {f'seed-{seed}/asr-{model}/summary.json' for seed in seeds for model in ('small', 'turbo')}
    inventory = file_inventory(root)
    names = {row['file'] for row in inventory}
    c.require(required <= names and names <= required | optional, 'batch_payload_file_coverage')
    reports = {name:c.read_json(root / name)[1] for name in REPORTS}
    baseline, candidates, audit = (reports[name] for name in REPORTS)
    for value, schema in ((baseline, 'chagok-bora-repair-baseline/v1'),
                          (candidates, 'chagok-bora-repair-candidates/v1'),
                          (audit, 'chagok-bora-repair-audit/v1')):
        c.require(value.get('schema') == schema and value.get('request_sha256') == request_sha
                  and value.get('corpus_sha256') == ctx['plan']['corpus_sha256']
                  and value.get('complete') is True, 'batch_report_contract')
    for value in (candidates, audit):
        c.require(value.get('automatic_approval') is False and value.get('production_eligible') is False,
                  'batch_report_must_not_approve')
    c.require(audit.get('errors') == [], 'batch_audit_errors_remain')
    base_rows = baseline.get('clips')
    c.require(isinstance(base_rows, list) and all(isinstance(row, dict) for row in base_rows),
              'batch_baseline_rows_invalid')
    bases = {row.get('id'):row for row in base_rows}
    c.require(len(base_rows) == len(bases) == len(ids) and set(bases) == set(ids)
              and baseline.get('candidates') == len(expected_pairs), 'batch_baseline_coverage')
    for key, limit in (('original_shards', c.BASE_SHARDS), ('delta_shards', ctx['plan'].get('shards', 256))):
        values = baseline.get(key)
        c.require(isinstance(values, list) and values == sorted(set(values))
                  and all(type(value) is int and 0 <= value < limit for value in values),
                  'batch_baseline_shards_invalid')
    maps = []
    for value in (candidates, audit):
        rows = value.get('records')
        c.require(isinstance(rows, list) and all(isinstance(row, dict) for row in rows), 'batch_candidate_records_invalid')
        by_pair = {(row.get('id'), row.get('seed')):row for row in rows}
        c.require(len(rows) == len(by_pair) == len(expected_pairs) and set(by_pair) == expected_pairs,
                  'batch_candidate_pair_coverage')
        maps.append(by_pair)
    generated, audited = maps
    for ident in ids:
        base, case, job = bases[ident], ctx['cases'][ident], ctx['jobs'][ident]
        c.require(all(isinstance(base.get(field), str) and c.HASH.fullmatch(base[field]) for field in HASH_FIELDS)
                  and base['mp3_sha256'] == case['original_mp3_sha256'], 'batch_baseline_source_or_hash_mismatch')
        if baseline_dir is not None:
            pair, receipt = r.baseline_pair(baseline_dir, job, case)
            c.require(base['receipt_sha256'] == c.sha(pair[0])
                      and base['model_asset_manifest_sha256'] == receipt['model_asset_manifest_sha256'],
                      'batch_baseline_receipt_mismatch')
        for seed in ctx['cases'][ident]['seeds']:
            made, checked = generated[(ident, seed)], audited[(ident, seed)]
            _, _, pins = r.candidate_pair(r.candidate_directory(root, seed), job, seed, decode=decode)
            c.require(pins['model_asset_manifest_sha256'] == base['model_asset_manifest_sha256'],
                      'batch_candidate_changed_model')
            for record in (made, checked):
                c.require(all(record.get(key) == value for key, value in pins.items())
                          and record.get('original_mp3_sha256') == case['original_mp3_sha256'],
                          'batch_candidate_source_audio_or_seed_mismatch')
            c.require(made.get('status') == 'generated' and checked.get('automatic_approval') is False,
                      'batch_candidate_status_invalid')
            proof = {model:r.check_asr(c.regular(r.asr_path(root, seed, model, ident)).read_bytes(),
                                      job, pins['mp3_sha256'], model) for model in ('small', 'turbo')}
            status = 'both_normalized_exact' if all(value['exact_normalized'] for value in proof.values()) else 'review_required'
            c.require(checked.get('asr') == proof and checked.get('status') == status,
                      'batch_asr_source_audio_or_claim_mismatch')
    seal = dict(schema=SEAL_SCHEMA, **{key:value for key, value in metadata.items() if key != 'schema'},
                complete=True, files=inventory)
    if require_seal:
        _, stored = c.read_json(root / SEAL_FILE)
        c.require(stored == seal, 'batch_seal_identity_or_payload_changed')
    return dict(root=root, metadata=metadata, seal=seal, reports=reports, payloads=payload_names(expected_pairs))


def seal(ctx, worker_dir, shard, baseline_dir, *, decode=True):
    checked = verify_worker(ctx, worker_dir, shard, require_seal=False, baseline_dir=baseline_dir, decode=decode)
    immutable(Path(worker_dir) / SEAL_FILE, c.encoded(checked['seal']))
    return checked['seal']


def merge(ctx, artifacts_dir, output_dir, *, decode=True):
    artifacts, output = Path(artifacts_dir), Path(output_dir)
    c.require(artifacts.is_dir() and not artifacts.is_symlink() and not output.exists()
              and not output.is_symlink() and not output.resolve().is_relative_to(artifacts.resolve()),
              'batch_separate_new_merge_directory_required')
    roots = sorted(artifacts.iterdir())
    c.require(len(roots) == ctx['identity']['shards'] and all(p.is_dir() and not p.is_symlink() for p in roots),
              'batch_worker_coverage_incomplete')
    workers = {}
    for root in roots:
        _, marker = c.read_json(root / SEAL_FILE)
        shard = marker.get('shard')
        c.require(type(shard) is int and shard not in workers, 'batch_duplicate_or_invalid_shard')
        workers[shard] = verify_worker(ctx, root, shard, require_seal=True, decode=decode)
    c.require(set(workers) == set(range(ctx['identity']['shards'])), 'batch_worker_coverage_incomplete')
    workers = [workers[shard] for shard in sorted(workers)]
    audit_records, generated_records, base_rows, payloads, evidence = [], [], [], {}, []
    original_shards, delta_shards = set(), set()
    for worker in workers:
        root, reports, shard = worker['root'], worker['reports'], worker['metadata']['shard']
        base_rows.extend(reports['repair-baseline.json']['clips'])
        original_shards.update(reports['repair-baseline.json']['original_shards'])
        delta_shards.update(reports['repair-baseline.json']['delta_shards'])
        audit_records.extend(reports['repair-audit.json']['records'])
        generated_records.extend(reports['repair-candidates.json']['records'])
        inventory = {item['file']:item for item in worker['seal']['files']}
        for name in worker['payloads']:
            c.require(name not in payloads, 'batch_duplicate_candidate_payload')
            payloads[name] = (root / name, inventory[name])
        for name, item in inventory.items():
            if name not in worker['payloads']:
                payloads[f'batch-evidence/shard-{shard:03d}/{name}'] = (root / name, item)
        seal_raw = c.regular(root / SEAL_FILE).read_bytes()
        payloads[f'batch-evidence/shard-{shard:03d}/{SEAL_FILE}'] = (root / SEAL_FILE,
            dict(bytes=len(seal_raw), sha256=c.sha(seal_raw)))
        evidence.append(dict(shard=shard, subset_request_sha256=worker['metadata']['subset_request_sha256'],
                             seal_sha256=c.sha(seal_raw), expected_ids=worker['metadata']['expected_ids'],
                             expected_candidates=worker['metadata']['expected_candidates']))
    pairs = {(ident, seed) for ident in ctx['ids'] for seed in ctx['cases'][ident]['seeds']}
    c.require(len(base_rows) == len(ctx['ids']) and {row['id'] for row in base_rows} == set(ctx['ids'])
              and len(audit_records) == len(pairs)
              and {(row['id'], row['seed']) for row in audit_records} == pairs,
              'batch_global_coverage_invalid')
    provenance = dict(ctx['identity'], worker_evidence=evidence)
    baseline = dict(schema='chagok-bora-repair-baseline/v1', complete=True,
                    request_sha256=ctx['request_sha'], corpus_sha256=ctx['plan']['corpus_sha256'],
                    original_shards=sorted(original_shards), delta_shards=sorted(delta_shards),
                    candidates=len(pairs), clips=sorted(base_rows, key=lambda row:row['id']), batch=provenance)
    audit = dict(schema='chagok-bora-repair-audit/v1', complete=True,
                 request_sha256=ctx['request_sha'], corpus_sha256=ctx['plan']['corpus_sha256'],
                 automatic_approval=False, production_eligible=False, errors=[],
                 records=sorted(audit_records, key=lambda row:(row['id'], row['seed'])), batch=provenance)
    candidates = dict(schema='chagok-bora-repair-candidates/v1', complete=True,
                      request_sha256=ctx['request_sha'], corpus_sha256=ctx['plan']['corpus_sha256'],
                      automatic_approval=False, production_eligible=False,
                      records=sorted(generated_records, key=lambda row:(row['id'], row['seed'])), batch=provenance)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.repair-batch-merge-', dir=output.parent))
    try:
        # Nothing is committed until all workers and every copied payload verify.
        for name, (source, pins) in sorted(payloads.items()):
            raw = c.regular(source).read_bytes()
            c.require(len(raw) == pins['bytes'] and c.sha(raw) == pins['sha256'], 'batch_payload_changed_during_merge')
            c.atomic(temporary / name, raw)
        c.atomic(temporary / 'repair-request.json', ctx['raw'])
        for name, value in zip(REPORTS, (baseline, candidates, audit)):
            c.write_json(temporary / name, value)
        marker = dict(schema=MERGED_SCHEMA, **provenance, complete=True,
                      baseline_sha256=c.sha(c.encoded(baseline)), audit_sha256=c.sha(c.encoded(audit)),
                      candidate_report_sha256=c.sha(c.encoded(candidates)),
                      both_normalized_exact=sum(row['status'] == 'both_normalized_exact' for row in audit_records),
                      review_required=sum(row['status'] == 'review_required' for row in audit_records))
        c.write_json(temporary / 'repair-batch-merged.json', marker)
        c.require(not output.exists(), 'batch_merge_output_appeared')
        temporary.replace(output)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return marker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('plan', 'split', 'seal', 'merge'):
        item = commands.add_parser(command)
        for arg in ('request', 'data-dir', 'source-commit', 'run-id'):
            item.add_argument('--' + arg, required=True)
        if command in ('split', 'seal'):
            item.add_argument('--shard', type=int, required=True)
        if command == 'split':
            item.add_argument('--output-dir', required=True)
        elif command == 'seal':
            item.add_argument('--worker-dir', required=True)
            item.add_argument('--baseline-dir', required=True)
        elif command == 'merge':
            item.add_argument('--artifacts-dir', required=True)
            item.add_argument('--output-dir', required=True)
    args = parser.parse_args()
    ctx = context(args.request, args.data_dir, args.source_commit, args.run_id)
    if args.command == 'plan':
        result = dict(ctx['identity'], matrix=list(range(ctx['identity']['shards'])))
        if os.environ.get('GITHUB_OUTPUT'):
            with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as handle:
                for key in ('matrix', 'max_parallel'):
                    handle.write(key + '=' + json.dumps(result[key], separators=(',', ':')) + '\n')
    elif args.command == 'split':
        result = split(ctx, args.shard, args.output_dir)
    elif args.command == 'seal':
        result = seal(ctx, args.worker_dir, args.shard, args.baseline_dir)
    else:
        result = merge(ctx, args.artifacts_dir, args.output_dir)
    print(json.dumps({key:value for key, value in result.items() if key != 'files'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
