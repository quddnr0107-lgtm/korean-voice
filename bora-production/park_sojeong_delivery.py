"""Existing protected private-delivery mode for one exact Park candidate.

The parent owns the current private grant. This child acknowledges its actual
registered Actions run, authenticates one pinned candidate, and never promotes it.
No source key, new recipient, production-media-key export, or public audio exists.
"""
from __future__ import annotations
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import tempfile
import time

import park_sojeong_contract as c

HERE = Path(__file__).resolve().parent
REQUEST = HERE / 'park-sojeong-delivery-request.json'
WORKFLOW = 'bora-private-yebijun.yml'
AUTHORITY = 'parent_verified_grant_child_bound_request'
REQUEST_PREFIX = 'Park Sojeong private delivery request:'
PREPARATION_MESSAGE = 'Park Sojeong private delivery preparation without dispatch'
PRIVATE_REPO = 'quddnr0107-lgtm/yebijun-muhanhoidok234'
PRIVATE_BRANCH = 'audio/import-bora-originals-v4'
PRIVATE_ROOT = 'private-assets/park-sojeong-audio'
MAX_CANDIDATE = 512 * 1024 * 1024
PRODUCER_KEYS = {'run_id', 'run_attempt', 'request_commit', 'request_sha256', 'worker_key', 'owner_binding_sha256'}
require = c.require


def validate_request(request):
    fixed = {'schema': 'park-sojeong-delivery-request/v1', 'execution_profile': 'park_sojeong_private_delivery',
             'migration_id': c.MIGRATION, 'voice_profile_id': 'park-sojeong', 'voice_profile_commit': c.PROFILE_COMMIT}
    fields = set(fixed) | {'recipe_sha256', 'request_id', 'worker_key', 'owner_binding_sha256', 'lesson_id',
                          'expected_script_sha256', 'expected_wav_sha256', 'expected_mp3_sha256',
                          'expected_source_revision_id', 'producer', 'producer_request', 'candidate'}
    require(isinstance(request, dict) and set(request) == fields
            and all(request.get(k) == v for k, v in fixed.items()), 'delivery_request_fields_or_pins')
    require(isinstance(request['request_id'], str) and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', request['request_id'])
            and request['worker_key'] in ('W06', 'W07'), 'delivery_current_worker')
    for name in ('owner_binding_sha256', 'expected_script_sha256', 'expected_wav_sha256', 'expected_mp3_sha256'):
        require(isinstance(request[name], str) and c.HASH.fullmatch(request[name]), 'delivery_expected_hash')
    original = c.validate_request(request['producer_request'], historical_delivery=True)
    require(request['recipe_sha256'] == original['recipe_sha256'], 'delivery_execution_recipe_changed')
    require(request['lesson_id'] == original['lesson_id']
            and request['expected_script_sha256'] == original['expected_script_sha256'], 'delivery_original_source_changed')
    producer = request['producer']
    require(isinstance(producer, dict) and set(producer) == PRODUCER_KEYS
            and isinstance(producer['run_id'], str) and re.fullmatch('[1-9][0-9]{0,19}', producer['run_id'])
            and isinstance(producer['run_attempt'], str) and re.fullmatch('[1-9][0-9]{0,9}', producer['run_attempt'])
            and isinstance(producer['request_commit'], str) and re.fullmatch('[0-9a-f]{40}', producer['request_commit'])
            and producer['request_sha256'] == c.identity(original)
            and producer['worker_key'] == original['worker_key']
            and producer['owner_binding_sha256'] == original['owner_binding_sha256'], 'delivery_producer_identity')
    candidate = request['candidate']
    require(isinstance(candidate, dict) and set(candidate) == {'release_tag', 'release_id', 'asset_id', 'name', 'bytes', 'sha256'}
            and candidate['release_tag'] == 'park-sojeong-48k-20261130-v1-' + request['lesson_id'][:2].lower() + '-candidates'
            and candidate['name'] == request['lesson_id'] + '-r' + producer['run_id'] + '-a' + producer['run_attempt'] + '.park-candidate.zip'
            and all(type(candidate[k]) is int and 1 <= candidate[k] < 2**53 for k in ('release_id', 'asset_id'))
            and type(candidate['bytes']) is int and 0 < candidate['bytes'] <= MAX_CANDIDATE
            and isinstance(candidate['sha256'], str) and c.HASH.fullmatch(candidate['sha256']), 'delivery_candidate_pin')
    recipe = c.read(HERE / 'park-sojeong-recipe.json')
    revision = c.voice().audio_source_revision(request['expected_script_sha256'], recipe['voice_recipe_sha256'],
                                              request['expected_wav_sha256'], request['expected_mp3_sha256'])
    require(request['expected_source_revision_id'] == revision, 'delivery_actual_source_revision')
    return request


def configuration(path=REQUEST):
    request = validate_request(c.read(path, cap=65536))
    # Reuse exact campaign/frozen-file admission without reading its source key.
    c.configuration(request=request['producer_request'], historical_delivery=True)
    return request


def actual_context():
    wanted = {'GITHUB_REPOSITORY': c.REPO, 'GITHUB_REF': 'refs/heads/' + c.BRANCH,
              'GITHUB_EVENT_NAME': 'push',
              'GITHUB_WORKFLOW_REF': c.REPO + '/.github/workflows/' + WORKFLOW + '@refs/heads/' + c.BRANCH}
    require(all(os.environ.get(k) == v for k, v in wanted.items()), 'delivery_workflow_context')
    run, attempt, commit = (os.environ.get(k, '') for k in ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'GITHUB_SHA'))
    require(re.fullmatch('[1-9][0-9]{0,19}', run) and re.fullmatch('[1-9][0-9]{0,9}', attempt)
            and re.fullmatch('[a-f0-9]{40}', commit), 'delivery_actual_run_identity')
    return {'run_id': run, 'run_attempt': attempt, 'request_commit': commit}


def require_keyless():
    require(not any(re.search(r'(?:SOURCE|MEDIA).*KEY|KEY.*(?:SOURCE|MEDIA)', name, re.I)
                    for name in os.environ), 'delivery_keyless_environment_has_keys')


def expected_candidate(request):
    return {'lesson_id': request['lesson_id'], 'script_sha256': request['expected_script_sha256'],
            'wav_sha256': request['expected_wav_sha256'], 'mp3_sha256': request['expected_mp3_sha256'],
            'source_revision_id': request['expected_source_revision_id'], 'producer': request['producer'],
            'normalization_review': request['producer_request'].get('normalization_review')}


def ack_path(request, actual):
    return ('bora-production/park-delivery-acks/' + request['request_id'] + '-r' + actual['run_id'] +
            '-a' + actual['run_attempt'] + '.json')


def validate_ack(ack, request, actual):
    fixed = {'schema': 'park-sojeong-delivery-launch-ack/v1', 'request_sha256': c.identity(request), **actual,
             'worker_key': request['worker_key'], 'owner_binding_sha256': request['owner_binding_sha256'],
             'status': 'job_registered', 'authority_mode': AUTHORITY, 'child_live_grant_verification': False}
    require(isinstance(ack, dict) and set(ack) == set(fixed) | {'registered_at', 'registration_journal_sha256'}
            and all(ack.get(k) == v for k, v in fixed.items())
            and ack['child_live_grant_verification'] is False, 'delivery_ack_identity')
    require(isinstance(ack['registration_journal_sha256'], str) and c.HASH.fullmatch(ack['registration_journal_sha256']),
            'delivery_ack_journal_hash')
    stamp = datetime.fromisoformat(ack['registered_at'].replace('Z', '+00:00'))
    require(stamp.tzinfo is not None and stamp <= datetime.now(timezone.utc), 'delivery_ack_time')


def gate(output, request_path=REQUEST, fetch=c.fetch_acknowledgement, timeout=300):
    require_keyless()
    request, actual = configuration(request_path), actual_context()
    require(0 < timeout <= 300, 'delivery_gate_timeout')
    started = int(time.time()); deadline = time.monotonic() + timeout
    path = ack_path(request, actual)
    while time.monotonic() < deadline:
        found = fetch(path)
        if found is not None:
            ack, blob, digest = found
            validate_ack(ack, request, actual)
            result = {'schema': 'park-sojeong-delivery-gate/v1', **actual, 'gate_started_epoch': started,
                      'request_sha256': c.identity(request), 'ack_path': path, 'ack_git_blob': blob,
                      'ack_sha256': digest, 'acknowledgement': ack,
                      'authority_mode': AUTHORITY, 'child_live_grant_verification': False}
            c.atomic(output, c.enc(result))
            return {'status': 'delivery_job_registration_acknowledged', 'request_sha256': c.identity(request), **actual}
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise ValueError('delivery_parent_registration_timeout_no_private_access')


def validate_gate(path, request):
    report, actual = c.read(path, cap=65536), actual_context()
    require(set(report) == {'schema', 'run_id', 'run_attempt', 'request_commit', 'gate_started_epoch', 'request_sha256',
                           'ack_path', 'ack_git_blob', 'ack_sha256', 'acknowledgement', 'authority_mode', 'child_live_grant_verification'}
            and report['schema'] == 'park-sojeong-delivery-gate/v1'
            and all(report[k] == v for k, v in actual.items()) and report['request_sha256'] == c.identity(request)
            and report['ack_path'] == ack_path(request, actual) and re.fullmatch('[0-9a-f]{40}', report['ack_git_blob'])
            and c.HASH.fullmatch(report['ack_sha256']) and report['authority_mode'] == AUTHORITY
            and report['child_live_grant_verification'] is False, 'delivery_gate_changed')
    require(type(report['gate_started_epoch']) is int and 0 <= time.time() - report['gate_started_epoch'] <= 60 * 60,
            'delivery_gate_expired')
    validate_ack(report['acknowledgement'], request, actual)
    return report


def verify_producer_provider(request, backend):
    producer = request['producer']
    raw = backend._run(['api', '/repos/' + c.REPO + '/actions/runs/' + producer['run_id'] +
                        '/attempts/' + producer['run_attempt']])
    run = c.parse(raw)
    require(str(run.get('id')) == producer['run_id'] and str(run.get('run_attempt')) == producer['run_attempt']
            and run.get('head_sha') == producer['request_commit'] and run.get('head_branch') == c.BRANCH
            and run.get('path') == '.github/workflows/bora-fp32-production.yml' and run.get('event') == 'push'
            and run.get('status') == 'completed' and run.get('conclusion') == 'success'
            and run.get('repository', {}).get('full_name') == c.REPO, 'delivery_producer_not_exact_successful_terminal')
    response = c.parse(backend._run(['api', '/repos/' + c.REPO + '/contents/bora-production/request.json?ref=' + producer['request_commit']]))
    require(response.get('encoding') == 'base64' and response.get('path') == 'bora-production/request.json',
            'delivery_original_request_response')
    raw = base64.b64decode(''.join(response['content'].split()), validate=True)
    require(len(raw) <= 65536 and hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest() == response.get('sha'),
            'delivery_original_request_blob')
    original = c.validate_request(c.parse(raw), historical_delivery=True)
    require(original == request['producer_request'] and c.identity(original) == producer['request_sha256'],
            'delivery_original_request_changed')


def verify_public_candidate(path, request):
    import park_sojeong_checkpoint as k
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and path.name == request['candidate']['name']
            and path.stat().st_size == request['candidate']['bytes']
            and c.sha(path.read_bytes()) == request['candidate']['sha256'], 'delivery_candidate_bytes')
    report = k.validate_candidate(path, request['lesson_id'][:2], historical_delivery=True)
    expected = expected_candidate(request)
    require(report['binding']['execution_recipe_sha256'] == request['producer_request']['recipe_sha256']
            and report['lesson_id'] == expected['lesson_id'] and report['producer'] == expected['producer']
            and report['binding']['script_sha256'] == expected['script_sha256']
            and report['manifest']['source_revision_id'] == expected['source_revision_id']
            and report['manifest']['wav_sha256'] == expected['wav_sha256']
            and report['manifest']['mp3_sha256'] == expected['mp3_sha256'], 'delivery_public_candidate_changed')
    return report


def download(args, backend=None):
    require_keyless()
    request = configuration(args.request); validate_gate(args.gate_report, request)
    import transport as legacy
    import park_sojeong_transport as transfer
    backend = backend or legacy.GitHubBackend()
    verify_producer_provider(request, backend)
    course, pin = request['lesson_id'][:2], request['candidate']
    release = transfer._draft(backend, course, 'candidate')
    require(release is not None and release['id'] == pin['release_id'], 'delivery_release_identity')
    assets = transfer._assets(backend, release, course, 'candidate')
    asset = assets.get(pin['name'])
    require(asset is not None and asset['id'] == pin['asset_id'] and asset['size'] == pin['bytes']
            and asset.get('digest') in (None, 'sha256:' + pin['sha256']), 'delivery_asset_identity')
    out = Path(args.output)
    require(not out.exists(), 'delivery_input_directory_exists')
    out.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix='.park-delivery-input-', dir=out.parent) as temporary:
        temporary = Path(temporary); target = temporary / pin['name']
        backend.download(asset, target)
        verify_public_candidate(target, request)
        os.rename(temporary, out)
    return {'status': 'exact_terminal_candidate_downloaded', 'candidate_sha256': pin['sha256'],
            'producer_live_grant_verification': False, 'quality_approval': False, 'activation': False}


def private_relative_path(request):
    return '/'.join((PRIVATE_ROOT, c.MIGRATION, request['lesson_id'],
                     request['expected_source_revision_id'].split(':', 1)[1], request['candidate']['sha256']))


def provenance(request):
    return {'schema': 'park-sojeong-private-audio-provenance/v1', 'migration_id': c.MIGRATION,
            'voice_profile_id': 'park-sojeong', 'voice_profile_commit': c.PROFILE_COMMIT,
            'lesson_id': request['lesson_id'], 'producer': request['producer'],
            'candidate': request['candidate'], 'source_revision_id': request['expected_source_revision_id'],
            'script_sha256': request['expected_script_sha256'], 'wav_sha256': request['expected_wav_sha256'],
            'mp3_sha256': request['expected_mp3_sha256'], 'quality_approval': False, 'activation': False}


def offline_media_key():
    from namespace_guard import validate_snapshot
    require(not any(name in os.environ for name in ('GH_TOKEN', 'GITHUB_TOKEN', 'DEST_TOKEN', 'SOURCE_TOKEN'))
            and {name for name in os.environ if re.search(r'(?:SOURCE|MEDIA).*KEY|KEY.*(?:SOURCE|MEDIA)', name, re.I)}
                == {'MEDIA_KEY'}, 'delivery_offline_credential_scope')
    validate_snapshot(os.getuid(), os.getuid(), socket.if_nameindex(), Path('/proc/net/route').read_text(),
        os.readlink('/proc/self/ns/net'), os.environ.get('BORA_HOST_NETNS', ''), Path('/proc/net/ipv6_route').read_text())
    require(os.getuid() != 0 and os.getuid() == os.geteuid(), 'delivery_unprivileged_namespace')
    key = base64.b64decode(os.environ.pop('MEDIA_KEY', ''), validate=True)
    require(len(key) == 32, 'delivery_media_key_shape')
    return key


def recover(args):
    request = configuration(args.request); validate_gate(args.gate_report, request)
    key = offline_media_key()
    import park_sojeong_checkpoint as k
    source = Path(args.input) / request['candidate']['name']
    require(Path(args.input).is_dir() and not Path(args.input).is_symlink()
            and {p.name for p in Path(args.input).iterdir()} == {source.name}, 'delivery_input_inventory')
    output = Path(args.output)
    require(not output.exists(), 'delivery_plain_directory_exists')
    output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix='.park-keyed-recovery-', dir=output.parent) as temporary:
        temporary = Path(temporary); snapshot = temporary / source.name
        require(source.is_file() and not source.is_symlink() and source.stat().st_size == request['candidate']['bytes'],
                'delivery_candidate_bounds')
        c.atomic(snapshot, source.read_bytes())
        verify_public_candidate(snapshot, request)
        destination = temporary / 'verified'
        generation = k.open_candidate(snapshot, key, expected=expected_candidate(request), destination=destination,
                                      historical_delivery=True)
        c.atomic(destination / 'provenance.json', c.enc(provenance(request)))
        require({p.name for p in destination.iterdir()} == {'audio.wav', 'audio.mp3', 'manifest.json', 'provenance.json'},
                'delivery_verified_inventory')
        # Only a fully authenticated directory becomes visible to the keyless writer.
        os.rename(destination, output)
    return {'status': 'candidate_privately_authenticated', 'request_sha256': c.identity(request),
            'source_revision_id': generation['source_revision_id'], 'candidate_sha256': request['candidate']['sha256'],
            'quality_approval': False, 'activation': False}


def verified_plain_files(directory, request):
    """Independent expected byte hashes still apply at the network boundary."""
    directory = Path(directory)
    names = {'audio.wav', 'audio.mp3', 'manifest.json', 'provenance.json'}
    require(directory.is_dir() and not directory.is_symlink()
            and {p.name for p in directory.iterdir()} == names, 'private_upload_inventory')
    require(all(p.is_file() and not p.is_symlink() and 0 < p.stat().st_size <= MAX_CANDIDATE for p in directory.iterdir()),
            'private_upload_file_bounds')
    for kind in ('wav', 'mp3'):
        require(c.sha((directory / ('audio.' + kind)).read_bytes()) == request['expected_' + kind + '_sha256'],
                'private_upload_audio_changed')
    require((directory / 'provenance.json').read_bytes() == c.enc(provenance(request)), 'private_upload_provenance_changed')
    manifest = c.read(directory / 'manifest.json', cap=8 * 1024 * 1024)
    import park_sojeong_checkpoint as k
    binding = {**{name: manifest.get(name) for name in k.BINDING_KEYS - {'execution_recipe_sha256'}},
               'execution_recipe_sha256': request['producer_request']['recipe_sha256']}
    k.validate_binding(binding, historical_delivery=True)
    require(manifest.get('schema') == 'production303-voice-generation-manifest/v1'
            and manifest.get('lesson_id') == request['lesson_id'] and manifest.get('script_sha256') == request['expected_script_sha256']
            and manifest.get('voice_profile_id') == 'park-sojeong' and manifest.get('voice_profile_commit') == c.PROFILE_COMMIT
            and manifest.get('source_revision_id') == manifest.get('actual_source_revision_id') == request['expected_source_revision_id']
            and manifest.get('wav_sha256') == request['expected_wav_sha256'] and manifest.get('mp3_sha256') == request['expected_mp3_sha256']
            and manifest.get('status') == 'synthesized_pending_pronunciation_review'
            and manifest.get('normalization_review') == request['producer_request'].get('normalization_review')
            and all(manifest.get(name) is False for name in ('quality_approval', 'production_input_promoted',
                    'asr_verified', 'human_listening_verified', 'lexical_completeness_verified', 'old_audio_relabelled'))
            and all(manifest.get(name) is True for name in ('natural_eos_verified', 'raw_pcm_length_verified',
                                                          'mp3_decoded_samples_verified')),
            'private_upload_manifest_changed')
    require(manifest.get('source_revision_binding') == {
                'script_sha256': request['expected_script_sha256'], 'recipe_sha256': binding['recipe_sha256'],
                'wav_sha256': request['expected_wav_sha256'], 'mp3_sha256': request['expected_mp3_sha256']}
            and all(manifest.get('outputs', {}).get(kind) == {
                'file': 'audio.' + kind, 'sha256': request['expected_' + kind + '_sha256'],
                'bytes': (directory / ('audio.' + kind)).stat().st_size} for kind in ('wav', 'mp3')),
            'private_upload_output_binding_changed')
    return {name: directory / name for name in sorted(names)}


def publish(args, backend=None):
    require_keyless()
    request = configuration(args.request); validate_gate(args.gate_report, request)
    # Snapshot all plaintext files in a private local directory before credentials
    # are used. The destination is the fixed existing private repository only.
    with tempfile.TemporaryDirectory(prefix='park-private-upload-') as temporary:
        snapshot = Path(temporary)
        files = verified_plain_files(args.input, request)
        for name, source in files.items():
            c.atomic(snapshot / name, source.read_bytes())
        files = verified_plain_files(snapshot, request)
        if backend is None:
            from park_sojeong_private_git import PrivateGitBackend
            backend = PrivateGitBackend(args.checkout)
        result = backend.publish(private_relative_path(request), files)
        require(set(result) == {'private_commit', 'private_parent_commit', 'write_status', 'files',
                                'remote_audio_bytes_readback_verified'}
                and result['remote_audio_bytes_readback_verified'] is True
                and all(re.fullmatch('[0-9a-f]{40}', result[name]) for name in ('private_commit', 'private_parent_commit'))
                and result['write_status'] in ('appended', 'identical_existing_candidate')
                and result['files'] == {name: {'sha256': c.sha(path.read_bytes()), 'bytes': path.stat().st_size}
                                       for name, path in files.items()}, 'private_delivery_readback_incomplete')
    report = {'schema': 'park-sojeong-private-delivery-receipt/v1', 'status': 'private_candidate_stored_and_read_back',
              **actual_context(), 'request_sha256': c.identity(request), 'owner_binding_sha256': request['owner_binding_sha256'],
              'worker_key': request['worker_key'], 'producer': request['producer'], 'candidate': request['candidate'],
              'source_revision_id': request['expected_source_revision_id'], 'destination_repository': PRIVATE_REPO,
              'destination_branch': PRIVATE_BRANCH, 'destination_directory': private_relative_path(request), **result,
              'child_live_grant_verification': False, 'quality_approval': False, 'activation': False}
    c.atomic(args.output, c.enc(report))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['gate', 'download', 'recover', 'publish'])
    parser.add_argument('--request', type=Path, default=REQUEST)
    parser.add_argument('--gate-report', type=Path)
    parser.add_argument('--input', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--checkout', type=Path)
    args = parser.parse_args()
    try:
        if args.operation == 'gate':
            result = gate(args.output, args.request)
        else:
            require(args.gate_report is not None, 'delivery_gate_report_required')
            result = {'download': download, 'recover': recover, 'publish': publish}[args.operation](args)
        print(json.dumps(result, ensure_ascii=True, sort_keys=True), flush=True)
    except Exception as exc:
        code = str(exc) if isinstance(exc, ValueError) else ''
        code = code if re.fullmatch('[a-z][a-z0-9_]{0,127}', code) else 'park_private_delivery_failed'
        print(json.dumps({'status': 'blocked', 'code': code, 'error_type': type(exc).__name__,
                          'quality_approval': False, 'activation': False}), flush=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
