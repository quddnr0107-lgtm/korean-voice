"""Union explicitly approved repairs into one unchanged v1 overlay.

No speech is generated or recognized. Candidate-artifact inputs first reproduce
an already pinned explicit approval, then every input passes load_overlay.
Selected payloads and original approval reasons are preserved. Union provenance
is embedded in the canonical repair request, whose SHA is part of the final
overlay; the final artifact contains exactly one repair-overlay.json basename.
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
approve = importlib.import_module('repair-overlay')
io = importlib.import_module('bake-final-io')
strict_json = importlib.import_module('build-reviewed-index').parse_json
c = r.c
from publish_batches import GitHub, MAX_ASSET_BYTES

REPOSITORY = 'quddnr0107-lgtm/korean-voice'
REQUEST_SCHEMA = 'chagok-bora-repair-union-request/v1'
TYPED_REQUEST_SCHEMA = 'chagok-bora-repair-union-request/v2'
FETCH_SCHEMA = 'chagok-bora-repair-union-fetch/v1'
PROVENANCE_SCHEMA = 'chagok-bora-repair-union-provenance/v1'
RECEIPT_SCHEMA = 'chagok-bora-repair-union-result/v1'
PIN_FIELDS = ('id', 'seed', 'mp3_sha256', 'mp3_bytes', 'receipt_sha256', 'recipe_sha256',
              'source_sha256', 'model_asset_manifest_sha256')


def artifact_pin(value):
    io.artifact_spec(value)
    c.require(type(value.get('bytes')) is int and 0 < value['bytes'] <= MAX_ASSET_BYTES,
              'union_artifact_bytes_pin_required')
    return value


def document_pin(value):
    c.require(isinstance(value, dict) and isinstance(value.get('sha256'), str)
              and c.HASH.fullmatch(value['sha256']), 'union_document_sha_required')
    if value.get('kind') == 'repository':
        io.relative(value.get('path'))
    elif value.get('kind') == 'artifact':
        artifact_pin(value.get('artifact'))
        io.relative(value.get('member'))
    else:
        raise ValueError('union_document_kind_invalid')


def context(request_path, data_dir, source_commit, run_id):
    c.require(isinstance(source_commit, str) and re.fullmatch('[a-f0-9]{40}', source_commit)
              and re.fullmatch('[1-9][0-9]{0,19}', str(run_id)), 'union_workflow_identity_invalid')
    raw, request = c.read_json(request_path)
    strict_json(raw)
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    recognizer_sha = c.sha((r.ROOT / 'asr-audit.py').read_bytes())
    c.require(request.get('schema') in (REQUEST_SCHEMA, TYPED_REQUEST_SCHEMA) and request.get('version') == c.VERSION
              and request.get('repository') == REPOSITORY and request.get('plan_sha256') == plan_sha
              and request.get('reviewed_input_sha256') == plan['reviewed_input_sha256']
              and request.get('renderer_sha256') == c.BASE_RENDERER_SHA
              and request.get('recognizer_sha256') == recognizer_sha
              and request.get('authorized_to_union') is True
              and request.get('approved_inputs_only') is True
              and request.get('synthesis_allowed') is False
              and request.get('automatic_approval') is False
              and request.get('publication_approved') is False, 'explicit_union_request_required')
    typed = request['schema'] == TYPED_REQUEST_SCHEMA
    if typed:
        support = r.typed_support()
        c.require(request.get('allowed_variant_kinds') == ['seed', 'clarity']
                  and request.get('clarity_request_sha256') == support.CLARITY_REQUEST_SHA
                  and request.get('clarity_script_sha256') == support.CLARITY_SCRIPT_SHA,
                  'explicit_typed_union_policy_required')
    values = request.get('inputs')
    c.require(isinstance(values, list) and 1 <= len(values) <= 64, 'union_inputs_invalid')
    names, artifacts = set(), {}
    for value in values:
        c.require(isinstance(value, dict) and isinstance(value.get('name'), str)
                  and re.fullmatch('[a-z0-9][a-z0-9_-]{0,63}', value['name'])
                  and value['name'] not in names
                  and value.get('kind') in (('approved', 'candidates', 'clarity_candidates') if typed else ('approved', 'candidates'))
                  and isinstance(value.get('sha256'), str) and c.HASH.fullmatch(value['sha256']),
                  'union_input_identity_invalid')
        names.add(value['name'])
        specs = [artifact_pin(value.get('artifact'))]
        if value['kind'] in ('candidates', 'clarity_candidates'):
            for field in ('request', 'review'):
                document_pin(value.get(field))
                if value[field]['kind'] == 'artifact':
                    specs.append(value[field]['artifact'])
        for spec in specs:
            ident = spec['artifact_id']
            c.require(ident not in artifacts or artifacts[ident] == spec, 'union_conflicting_artifact_pins')
            artifacts[ident] = copy.deepcopy(spec)
    identity = dict(request_sha256=c.sha(raw), source_commit=source_commit, workflow_run_id=str(run_id),
                    plan_sha256=plan_sha, corpus_sha256=plan['corpus_sha256'],
                    renderer_sha256=c.BASE_RENDERER_SHA, recognizer_sha256=recognizer_sha,
                    helper_sha256={name:c.sha((r.ROOT / name).read_bytes()) for name in
                                   ('repair-union.py', 'repair-common.py', 'repair-overlay.py', 'bake-final-io.py')},
                    inputs=copy.deepcopy(values), automatic_approval=False, publication_approved=False)
    if typed:
        identity['helper_sha256'].update({name:c.sha((r.ROOT / name).read_bytes()) for name in
                                         ('repair-clarity.py', 'repair-clarity-approve.py')})
    return dict(raw=raw, request=request, plan=plan, jobs=jobs, identity=identity,
                artifacts=artifacts, data_dir=data_dir)


class ReadOnlyAPI:
    def __init__(self, api, specs):
        self.api, self.repo, self.specs = api, api.repo, specs
        self.runs = {spec['run_id'] for spec in specs.values()}

    def request(self, method, path, binary=False):
        c.require(method == 'GET', 'union_api_is_read_only')
        match = re.fullmatch(re.escape('/repos/' + self.repo) + r'/actions/(runs|artifacts)/(\d+)(/zip)?', path)
        c.require(match is not None, 'union_unpinned_api_path')
        kind, ident, suffix = match[1], int(match[2]), match[3]
        c.require((kind == 'runs' and ident in self.runs and suffix is None)
                  or (kind == 'artifacts' and ident in self.specs), 'union_unpinned_artifact_or_run')
        result = (io.download_artifact_zip(self.api, path) if binary and kind == 'artifacts' and suffix
                  else self.api.request(method, path, binary=binary))
        if kind == 'artifacts':
            expected = self.specs[ident]['bytes']
            if suffix:
                c.require(binary and isinstance(result, bytes) and len(result) == expected, 'union_artifact_bytes_changed')
            else:
                c.require(result.get('size_in_bytes') == expected, 'union_artifact_size_changed')
        return result


def fetch(request_path, data_dir, work_dir, checkout, source_commit, run_id, *, api=None):
    ctx = context(request_path, data_dir, source_commit, run_id)
    root = Path(work_dir)
    c.require(not root.exists() and not root.is_symlink(), 'union_work_directory_must_be_new')
    root.mkdir(parents=True)
    api = api or GitHub(REPOSITORY)
    c.require(api.repo == REPOSITORY, 'union_repository_changed')
    api = ReadOnlyAPI(api, ctx['artifacts'])
    for position, value in enumerate(ctx['request']['inputs']):
        directory = root / f'input-{position:03d}'
        directory.mkdir()
        io.fetch_artifact(api, value['artifact'], directory / 'artifact')
        if value['kind'] in ('candidates', 'clarity_candidates'):
            for field in ('request', 'review'):
                io.json_input(api, value[field], checkout, directory / (field + '-artifact'), directory / (field + '.json'))
    receipt = dict(schema=FETCH_SCHEMA, **ctx['identity'], authenticated_artifact_pins=True)
    c.write_json(root / 'union-fetch-receipt.json', receipt)
    return dict(status='union_inputs_fetched_read_only', inputs=len(ctx['request']['inputs']),
                request_sha256=ctx['identity']['request_sha256'])


def matching_audit(root, expected_sha, filename='repair-audit.json'):
    """Batch artifacts also contain worker audits; select only the pinned global one."""
    c.require(isinstance(expected_sha, str) and c.HASH.fullmatch(expected_sha), 'union_audit_sha_required')
    paths = [path for path in Path(root).rglob(filename)
             if path.is_file() and c.sha(c.regular(path).read_bytes()) == expected_sha]
    c.require(len(paths) == 1, 'union_pinned_audit_missing_or_ambiguous')
    return paths[0].parent


def seed_evidence(selected, overlay, entries, data_dir, plan):
    """The unchanged full seed request/baseline/audit checks, reusable by v2."""
    selected = Path(selected)
    request_sha, request, _, _, cases = r.request(selected / 'repair-request.json', data_dir)
    c.require(overlay.get('schema') == r.OVERLAY_SCHEMA and overlay.get('version') == c.VERSION
              and overlay.get('recognizer_sha256') == c.sha((r.ROOT / 'asr-audit.py').read_bytes())
              and request_sha == overlay['request_sha256'], 'union_input_overlay_scope_changed')
    _, baseline = c.read_json(selected / 'repair-baseline.json')
    _, audit = c.read_json(selected / 'repair-audit.json')
    c.require(baseline.get('schema') == 'chagok-bora-repair-baseline/v1' and baseline.get('complete') is True
              and baseline.get('request_sha256') == request_sha and baseline.get('corpus_sha256') == plan['corpus_sha256']
              and audit.get('schema') == 'chagok-bora-repair-audit/v1' and audit.get('request_sha256') == request_sha
              and audit.get('corpus_sha256') == plan['corpus_sha256'] and audit.get('automatic_approval') is False,
              'union_input_evidence_contract')
    bases = {row['id']:row for row in baseline.get('clips', [])}
    records = {(row['id'], row['seed']):row for row in audit.get('records', [])}
    c.require(len(bases) == len(baseline.get('clips', [])) == len(cases) and set(bases) == set(cases)
              and len(records) == len(audit.get('records', []))
              and set(records) == {(ident, seed) for ident, case in cases.items() for seed in case['seeds']},
              'union_input_evidence_coverage')
    chosen = []
    for ident, entry in sorted(entries.items()):
        c.require(ident in cases and entry['seed'] in cases[ident]['seeds'], 'union_selection_not_in_input_request')
        case, base, record = cases[ident], bases[ident], records[(ident, entry['seed'])]
        c.require(entry['original_mp3_sha256'] == case['original_mp3_sha256'] == base['mp3_sha256']
                  and entry['original_receipt_sha256'] == base['receipt_sha256']
                  and entry['baseline_recipe_sha256'] == case['baseline_recipe_sha256']
                  and entry['model_asset_manifest_sha256'] == base['model_asset_manifest_sha256'],
                  'union_baseline_or_model_changed')
        c.require(record.get('status') == 'both_normalized_exact' and record.get('automatic_approval') is False
                  and all(record.get(key) == entry[key] for key in PIN_FIELDS)
                  and record.get('original_mp3_sha256') == entry['original_mp3_sha256']
                  and record.get('asr') == entry['asr'], 'union_input_candidate_not_exact_or_changed')
        chosen.append(dict(id=ident, entry=entry, case=case, baseline=base, record=record, directory=selected))
    return chosen, baseline


def load_input(ctx, root, value, position, *, decode=True):
    directory = Path(root) / f'input-{position:03d}'
    artifact = directory / 'artifact'
    if value['kind'] == 'approved':
        selected = io.unique_file(artifact, 'repair-overlay.json').parent
    else:
        for field in ('request', 'review'):
            raw, _ = c.read_json(directory / (field + '.json'))
            strict_json(raw)
            c.require(c.sha(raw) == value[field]['sha256'], 'union_explicit_document_changed')
        _, review = c.read_json(directory / 'review.json')
        clarity = value['kind'] == 'clarity_candidates'
        candidates = matching_audit(artifact, review.get('audit_sha256'),
                                    'clarity-audit.json' if clarity else 'repair-audit.json')
        selected = directory / 'reproduced-approved-overlay'
        if clarity:
            c.require(ctx['request']['schema'] == TYPED_REQUEST_SCHEMA, 'typed_union_request_required')
            result = r.typed_support().approve(directory / 'request.json', ctx['data_dir'], candidates,
                directory / 'review.json', selected, expected_artifact=value['artifact'])
        else:
            result = approve.approve(directory / 'request.json', ctx['data_dir'], candidates,
                                     directory / 'review.json', selected)
        c.require(result['overlay_sha256'] == value['sha256'], 'union_reproduced_overlay_hash_mismatch')
    overlay, entries, _ = r.load_overlay(selected, value['sha256'], ctx['data_dir'], decode=decode)
    if overlay['schema'] == r.OVERLAY_SCHEMA:
        chosen, baseline = seed_evidence(selected, overlay, entries, ctx['data_dir'], ctx['plan'])
    else:
        c.require(ctx['request']['schema'] == TYPED_REQUEST_SCHEMA and overlay.get('overlay_kind') == 'clarity',
                  'typed_union_requires_explicit_direct_clarity_input')
        chosen, baseline = r.typed_support().describe_clarity(selected, overlay, entries)
    provenance = dict(name=value['name'], kind=value['kind'], artifact=copy.deepcopy(value['artifact']),
                      overlay_sha256=value['sha256'], request_sha256=overlay['request_sha256'],
                      review_sha256=overlay['review_sha256'], audit_sha256=overlay['audit_sha256'],
                      baseline_report_sha256=overlay['baseline_report_sha256'], selected_ids=sorted(entries),
                      selected_seeds={ident:entry['seed'] for ident, entry in sorted(entries.items())})
    if overlay['schema'] != r.OVERLAY_SCHEMA:
        provenance['selected_variants'] = {ident:entry['variant_id'] for ident, entry in sorted(entries.items())}
    if value['kind'] in ('candidates', 'clarity_candidates'):
        provenance.update(request_input=copy.deepcopy(value['request']), review_input=copy.deepcopy(value['review']))
    return dict(chosen=chosen, provenance=provenance, baseline=baseline)


def union(request_path, data_dir, work_dir, output_dir, source_commit, run_id, *, decode=True):
    c.require(not os.environ.get('GITHUB_TOKEN') and not os.environ.get('GH_TOKEN'), 'union_local_verification_has_credentials')
    ctx = context(request_path, data_dir, source_commit, run_id)
    root, output = Path(work_dir), Path(output_dir)
    _, fetched = c.read_json(root / 'union-fetch-receipt.json')
    c.require(fetched == dict(schema=FETCH_SCHEMA, **ctx['identity'], authenticated_artifact_pins=True),
              'union_fetched_inputs_changed')
    c.require(not output.exists() and not output.is_symlink()
              and not output.resolve().is_relative_to(root.resolve())
              and not output.resolve().is_relative_to(Path(data_dir).resolve()), 'union_output_must_be_new_and_separate')
    selected, input_provenance, original_shards, delta_shards, loaded_inputs = {}, [], set(), set(), []
    for position, value in enumerate(ctx['request']['inputs']):
        loaded = load_input(ctx, root, value, position, decode=decode)
        loaded_inputs.append(loaded)
        input_provenance.append(loaded['provenance'])
        for row in loaded['chosen']:
            c.require(row['id'] not in selected, 'union_duplicate_source_id')
            selected[row['id']] = row
        original_shards.update(loaded['baseline'].get('original_shards', []))
        delta_shards.update(loaded['baseline'].get('delta_shards', []))
    c.require(selected, 'union_no_approved_entries')
    provenance = dict(schema=PROVENANCE_SCHEMA, **{key:value for key, value in ctx['identity'].items() if key != 'inputs'},
                      inputs=input_provenance, selected_clips=len(selected),
                      selection_basis='Only existing explicit approvals with both normalized-exact ASR results.',
                      new_synthesis_performed=False, new_asr_performed=False, new_content_approval_performed=False)
    provenance_raw = c.encoded(provenance)
    if ctx['request']['schema'] == TYPED_REQUEST_SCHEMA:
        return r.typed_support().write_union(ctx, loaded_inputs, selected, provenance, output, decode=decode)
    cases = [dict(copy.deepcopy(selected[ident]['case']), seeds=[selected[ident]['entry']['seed']]) for ident in sorted(selected)]
    # authorized_to_generate is a legacy mandatory field of repair-common.request.
    # Each selected (source, seed) was already authorized in its pinned input;
    # this union-only path never calls render/audit or grants new synthesis scope.
    canonical = dict(schema=r.REQUEST_SCHEMA, version=c.VERSION,
                     request_id='approved-union-' + ctx['identity']['request_sha256'][:16],
                     plan_sha256=ctx['identity']['plan_sha256'], corpus_sha256=ctx['plan']['corpus_sha256'],
                     reviewed_input_sha256=ctx['plan']['reviewed_input_sha256'], renderer_sha256=c.BASE_RENDERER_SHA,
                     recognizer_sha256=ctx['identity']['recognizer_sha256'], authorized_to_generate=True,
                     candidate_only=True, automatic_approval=False, max_attempts_per_seed=1,
                     asr_models=['small', 'turbo'], always_run_both_asr=True,
                     approval_policy='explicit_review_and_both_normalized_exact', union_only=True,
                     generation_performed=False, union_provenance=provenance,
                     union_provenance_sha256=c.sha(provenance_raw), cases=cases)
    canonical_raw = c.encoded(canonical)
    canonical_sha = c.sha(canonical_raw)
    common = dict(request_sha256=canonical_sha, corpus_sha256=ctx['plan']['corpus_sha256'])
    baseline = dict(schema='chagok-bora-repair-baseline/v1', **common, complete=True,
                    original_shards=sorted(original_shards), delta_shards=sorted(delta_shards),
                    candidates=len(selected), clips=[copy.deepcopy(selected[ident]['baseline']) for ident in sorted(selected)])
    audit = dict(schema='chagok-bora-repair-audit/v1', **common, complete=True,
                 automatic_approval=False, production_eligible=False, errors=[],
                 records=[copy.deepcopy(selected[ident]['record']) for ident in sorted(selected)])
    audit_raw = c.encoded(audit)
    review = dict(schema='chagok-bora-repair-review/v1', request_sha256=canonical_sha,
                  audit_sha256=c.sha(audit_raw), automatic_approval=False,
                  basis='Preserved explicit input approvals; no new speech judgment.',
                  union_provenance_sha256=c.sha(provenance_raw),
                  decisions=[dict(id=ident, seed=selected[ident]['entry']['seed'],
                                  mp3_sha256=selected[ident]['entry']['mp3_sha256'], decision='approve',
                                  reason=selected[ident]['entry']['review_reason']) for ident in sorted(selected)])
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.repair-union-', dir=output.parent))
    try:
        candidates, approved = temporary / 'candidates', temporary / 'approved'
        candidates.mkdir()
        for ident, row in sorted(selected.items()):
            entry, original = row['entry'], row['directory']
            for suffix, destination, digest in (
                ('.mp3', r.candidate_directory(candidates, entry['seed']) / (ident + '.mp3'), entry['mp3_sha256']),
                ('.receipt.json', r.candidate_directory(candidates, entry['seed']) / (ident + '.receipt.json'), entry['receipt_sha256']),
                ('.small.asr.json', r.asr_path(candidates, entry['seed'], 'small', ident), entry['asr']['small']['sha256']),
                ('.turbo.asr.json', r.asr_path(candidates, entry['seed'], 'turbo', ident), entry['asr']['turbo']['sha256'])):
                raw = c.regular(original / (ident + suffix)).read_bytes()
                c.require(c.sha(raw) == digest, 'union_selected_payload_changed')
                c.atomic(destination, raw)
        canonical_path, review_path = temporary / 'canonical-request.json', temporary / 'canonical-review.json'
        c.atomic(canonical_path, canonical_raw)
        c.write_json(review_path, review)
        c.write_json(candidates / 'repair-baseline.json', baseline)
        c.atomic(candidates / 'repair-audit.json', audit_raw)
        result = approve.approve(canonical_path, data_dir, candidates, review_path, approved)
        final_overlay, entries, _ = r.load_overlay(approved, result['overlay_sha256'], data_dir, decode=decode)
        c.require(set(entries) == set(selected) and final_overlay['request_sha256'] == canonical_sha,
                  'union_output_selection_changed')
        for ident, entry in entries.items():
            old = selected[ident]['entry']
            c.require(all(entry[key] == old[key] for key in (*PIN_FIELDS, 'original_mp3_sha256', 'original_receipt_sha256',
                         'baseline_recipe_sha256', 'review_reason', 'asr')), 'union_approved_entry_changed')
        c.atomic(approved / 'repair-union-request.json', ctx['raw'])
        c.atomic(approved / 'repair-union-provenance.json', provenance_raw)
        c.require(len(list(approved.rglob('repair-overlay.json'))) == 1, 'union_overlay_basename_not_unique')
        receipt = dict(schema=RECEIPT_SCHEMA, complete=True, overlay_sha256=result['overlay_sha256'],
                       root_union_request_sha256=ctx['identity']['request_sha256'],
                       canonical_request_sha256=canonical_sha, union_provenance_sha256=c.sha(provenance_raw),
                       source_commit=source_commit, workflow_run_id=str(run_id), inputs=len(input_provenance),
                       selected_clips=len(selected), overlay_schema=r.OVERLAY_SCHEMA, overlay_basename_count=1,
                       source_audio_receipt_model_and_asr_hashes_preserved=True,
                       automatic_approval=False, publication_approved=False,
                       synthesis_performed=False, asr_performed=False,
                       provenance_binding='overlay.request_sha256 covers the canonical request containing all union provenance.')
        c.write_json(approved / 'repair-union-receipt.json', receipt)
        c.require(not output.exists(), 'union_output_appeared')
        approved.replace(output)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('fetch', 'union'):
        item = commands.add_parser(command)
        for field in ('request', 'data-dir', 'work-dir', 'source-commit', 'run-id'):
            item.add_argument('--' + field, required=True)
        item.add_argument('--checkout' if command == 'fetch' else '--output-dir', required=True)
    args = parser.parse_args()
    if args.command == 'fetch':
        result = fetch(args.request, args.data_dir, args.work_dir, args.checkout, args.source_commit, args.run_id)
    else:
        result = union(args.request, args.data_dir, args.work_dir, args.output_dir, args.source_commit, args.run_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
