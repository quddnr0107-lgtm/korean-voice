"""Review pinned prepared bundles in CI and export only four small JSON files.

The complete artifact is downloaded inside CI through the shared read-only
fetch/extract helper. All nine prepared assets are verified by the real compact
index builder. This path does not synthesize, reencode, approve QA or publish.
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

c = importlib.import_module('bake-common')
io = importlib.import_module('bake-final-io')
idx = importlib.import_module('build-reviewed-index')
final = importlib.import_module('bake-final-release')
from publish_batches import GitHub, MAX_ASSET_BYTES

REQUEST_SCHEMA = 'chagok-bora-prepared-review-request/v1'
FETCH_SCHEMA = 'chagok-bora-prepared-review-fetch/v1'
RECEIPT_SCHEMA = 'chagok-bora-prepared-review/v1'
SUMMARY, INVENTORY, INDEX, RECEIPT = idx.SUMMARY, 'bake-restored.json', 'site-index.json', 'prepared-review-receipt.json'
REPOSITORY = idx.REPOSITORY
OUTPUT_NAMES = {SUMMARY, INVENTORY, INDEX, RECEIPT}


class ReadOnlyPinnedAPI:
    """Add caller-pinned byte length to the shared helper's existing checks."""
    def __init__(self, api, spec):
        self.api, self.repo, self.spec = api, api.repo, spec
        self.metadata_path = f"/repos/{self.repo}/actions/artifacts/{spec['artifact_id']}"

    def request(self, method, path, binary=False):
        c.require(method == 'GET', 'prepared_review_api_is_read_only')
        result = (io.download_artifact_zip(self.api, path) if binary and path == self.metadata_path + '/zip'
                  else self.api.request(method, path, binary=binary))
        if path == self.metadata_path:
            c.require(result.get('size_in_bytes') == self.spec['bytes'], 'prepared_artifact_pinned_bytes_changed')
        elif path == self.metadata_path + '/zip':
            c.require(binary and isinstance(result, bytes) and len(result) == self.spec['bytes'],
                      'prepared_download_pinned_bytes_changed')
        return result


def context(request_path, data_dir, review_commit, review_run_id):
    c.require(isinstance(review_commit, str) and re.fullmatch('[a-f0-9]{40}', review_commit)
              and re.fullmatch('[1-9][0-9]{0,19}', str(review_run_id)), 'prepared_review_workflow_identity')
    raw, request = c.read_json(request_path)
    idx.parse_json(raw)
    plan_sha, plan, jobs, _, _ = c.verify_plan(data_dir)
    c.require(request.get('schema') == REQUEST_SCHEMA and request.get('version') == c.VERSION
              and request.get('repository') == REPOSITORY and request.get('plan_sha256') == plan_sha
              and request.get('reviewed_input_sha256') == plan['reviewed_input_sha256']
              and request.get('renderer_sha256') == c.BASE_RENDERER_SHA
              and request.get('publication_approved') is False and request.get('automatic_approval') is False,
              'prepared_review_request_contract')
    base = request.get('base')
    c.require(isinstance(base, dict) and isinstance(base.get('summary_source_commit'), str)
              and re.fullmatch('[a-f0-9]{40}', base['summary_source_commit']),
              'prepared_summary_source_commit_pin_required')
    spec = io.artifact_spec(base.get('artifact'))
    c.require(type(spec.get('bytes')) is int and 0 < spec['bytes'] <= MAX_ASSET_BYTES,
              'prepared_artifact_byte_pin_required')
    # An artifact's retry-run head need not equal the original production-origin
    # source_commit recorded by bake-plan.launch. They are independently pinned.
    identity = dict(request_sha256=c.sha(raw), review_source_commit=review_commit,
                    review_workflow_run_id=str(review_run_id), corpus_sha256=plan['corpus_sha256'],
                    sentences_sha256=plan['sentences_sha256'], plan_sha256=plan_sha,
                    artifact=copy.deepcopy(spec), summary_source_commit=base['summary_source_commit'],
                    code_sha256={name:c.sha((c.HERE / name).read_bytes()) for name in (
                        'bake-prepared-review.py', 'bake-final-io.py', 'bake-final-release.py', 'build-reviewed-index.py')})
    return dict(request=request, raw=raw, plan=plan, jobs=jobs, identity=identity)


def fetch(request_path, data_dir, work_dir, review_commit, review_run_id, *, api=None):
    ctx = context(request_path, data_dir, review_commit, review_run_id)
    root = Path(work_dir)
    c.require(not root.exists() and not root.is_symlink(), 'prepared_review_work_directory_must_be_new')
    root.mkdir(parents=True)
    spec = ctx['identity']['artifact']
    api = api or GitHub(REPOSITORY)
    c.require(api.repo == REPOSITORY, 'prepared_review_repository_changed')
    artifact = io.fetch_artifact(ReadOnlyPinnedAPI(api, spec), spec, root / 'prepared-artifact')
    documents = {}
    for name in (SUMMARY, INVENTORY):
        path = io.unique_file(artifact, name)
        raw = c.regular(path, 64 * 1024 * 1024).read_bytes()
        documents[name] = dict(member=path.relative_to(artifact).as_posix(), bytes=len(raw), sha256=c.sha(raw))
    receipt = dict(schema=FETCH_SCHEMA, **ctx['identity'], authenticated_artifact_pins=True,
                   input_documents=documents, api_methods=['GET'], publication_approved=False, automatic_approval=False)
    c.write_json(root / 'fetch-receipt.json', receipt)
    return dict(status='pinned_prepared_artifact_fetched', request_sha256=ctx['identity']['request_sha256'],
                artifact_id=spec['artifact_id'], bytes=spec['bytes'])


def review(request_path, data_dir, work_dir, output_dir, review_commit, review_run_id):
    c.require(not os.environ.get('GITHUB_TOKEN') and not os.environ.get('GH_TOKEN'),
              'prepared_local_review_has_credentials')
    ctx = context(request_path, data_dir, review_commit, review_run_id)
    root, output = Path(work_dir), Path(output_dir)
    _, receipt = c.read_json(root / 'fetch-receipt.json')
    documents = receipt.get('input_documents')
    c.require(isinstance(documents, dict) and set(documents) == {SUMMARY, INVENTORY},
              'prepared_review_document_pins_missing')
    expected_receipt = dict(schema=FETCH_SCHEMA, **ctx['identity'], authenticated_artifact_pins=True,
                            input_documents=documents,
                            api_methods=['GET'], publication_approved=False, automatic_approval=False)
    c.require(receipt == expected_receipt, 'prepared_review_fetch_identity_changed')
    artifact = root / 'prepared-artifact'
    expected_assets = {SUMMARY} | {f'chagok-bora-{profile}-{suffix}' for profile in c.PROFILES
                                  for suffix in ('365days-48k.zip', 'cues.json')}
    assets = {name:io.unique_file(artifact, name) for name in expected_assets}
    summary_path, inventory_path = assets[SUMMARY], io.unique_file(artifact, INVENTORY)
    c.require({p.resolve() for p in artifact.rglob('*') if p.is_file()} ==
                  {inventory_path.resolve()} | {path.resolve() for path in assets.values()},
              'prepared_artifact_must_contain_nine_assets_and_inventory_only')
    inventory_raw, inventory = c.read_json(inventory_path)
    summary_raw, summary = c.read_json(summary_path)
    for name, path, raw in ((INVENTORY, inventory_path, inventory_raw), (SUMMARY, summary_path, summary_raw)):
        c.require(documents[name] == dict(member=path.relative_to(artifact).as_posix(), bytes=len(raw), sha256=c.sha(raw)),
                  'prepared_review_document_changed_after_fetch:' + name)
    idx.parse_json(inventory_raw); idx.parse_json(summary_raw)
    final.inventory(inventory, ctx['plan'], ctx['jobs'], baseline=True)
    # upload-artifact may preserve parent folders or place all ten files at the
    # root. Give the index builder exactly nine unchanged assets in either case;
    # hard links avoid copying several hundred MB again on the runner.
    with tempfile.TemporaryDirectory(prefix='verified-nine-assets-', dir=root) as temporary_release:
        release = Path(temporary_release)
        for name, path in assets.items():
            os.link(path, release / name)
        compact = idx.build_index(data_dir, release, ctx['identity']['summary_source_commit'])
    qa = summary['spoken_qa']
    c.require(compact['publication_allowed'] is qa['publication_allowed']
              and compact['spoken_qa_status'] == qa['status'], 'prepared_qa_state_changed')
    c.require(inventory_path.read_bytes() == inventory_raw and summary_path.read_bytes() == summary_raw
              and Path(request_path).read_bytes() == ctx['raw'], 'prepared_review_input_changed_during_verification')
    index_raw = c.encoded(compact)
    delivered = {INVENTORY:inventory_raw, SUMMARY:summary_raw, INDEX:index_raw}
    pins = {name:dict(bytes=len(raw), sha256=c.sha(raw)) for name, raw in delivered.items()}
    verified_assets = [dict(asset) for asset in summary['assets']]
    verified_assets.append(dict(file=SUMMARY, bytes=len(summary_raw), sha256=c.sha(summary_raw),
                                download_url=summary['summary_asset']['download_url']))
    result = dict(schema=RECEIPT_SCHEMA, complete=True, **ctx['identity'],
                  input_documents=documents,
                  base=dict(artifact=copy.deepcopy(ctx['identity']['artifact']),
                            summary_source_commit=ctx['identity']['summary_source_commit'],
                            summary_sha256=c.sha(summary_raw), inventory_sha256=c.sha(inventory_raw)),
                  prepared_assets_verified=9, total_day_tracks=compact['total_day_tracks'],
                  source_inventory_clips=len(ctx['jobs']), source_inventory_original_bytes_preserved=True,
                  prepared_day_audio_hashes_and_zip_ranges_verified=True,
                  source_clip_mp3_bytes_rechecked=False, codec_probe_repeated=False,
                  source_clip_inventory_basis='Exact pinned prepared artifact; schema, current corpus coverage and declared per-clip hashes validated.',
                  spoken_qa_status=qa['status'], source_summary_publication_allowed=qa['publication_allowed'],
                  spoken_qa_approval_changed=False, publication_approved=False, automatic_approval=False,
                  synthesis_performed=False, audio_reencoded=False, published=False, deployed=False,
                  verified_release_assets=verified_assets, outputs=pins,
                  output_files=sorted(OUTPUT_NAMES))
    delivered[RECEIPT] = c.encoded(result)
    c.require(not output.exists() and not output.is_symlink()
              and not output.resolve().is_relative_to(root.resolve())
              and not output.resolve().is_relative_to(Path(data_dir).resolve()),
              'prepared_review_output_must_be_new_and_separate')
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix='.prepared-small-review-', dir=output.parent))
    try:
        for name, raw in delivered.items():
            c.atomic(temporary / name, raw)
        c.require({p.name for p in temporary.iterdir()} == OUTPUT_NAMES, 'prepared_review_output_allowlist')
        c.require(not output.exists(), 'prepared_review_output_appeared')
        temporary.replace(output)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    return dict(status='prepared_small_review_verified', output=str(output),
                total_day_tracks=result['total_day_tracks'], source_inventory_clips=result['source_inventory_clips'],
                output_bytes=sum(len(raw) for raw in delivered.values()),
                index_sha256=pins[INDEX]['sha256'], receipt_sha256=c.sha(delivered[RECEIPT]),
                spoken_qa_status=qa['status'], publication_approved=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for command in ('fetch', 'review'):
        item = commands.add_parser(command)
        for argument in ('request', 'data-dir', 'work-dir', 'review-source-commit', 'review-run-id'):
            item.add_argument('--' + argument, required=True)
        if command == 'review':
            item.add_argument('--output-dir', required=True)
    args = parser.parse_args()
    if args.command == 'fetch':
        result = fetch(args.request, args.data_dir, args.work_dir, args.review_source_commit, args.review_run_id)
    else:
        result = review(args.request, args.data_dir, args.work_dir, args.output_dir,
                        args.review_source_commit, args.review_run_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
