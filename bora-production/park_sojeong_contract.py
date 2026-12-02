"""Explicit Park Sojeong mode and parent-authorized launch binding.

The worker parent owns the private exam80 grant. This child NEVER claims to
read that grant. A same-repository acknowledgement only binds its real Actions
run to the parent's already registered job; it is not a substitute live check.
"""
from __future__ import annotations
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import time
import tempfile
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
REPO = 'quddnr0107-lgtm/korean-voice'
BRANCH = 'integrated-lectures-premium-20261028'
PROFILE = 'park_sojeong'
MIGRATION = 'exam80-park-sojeong-48k-20261130-v1'
PROFILE_COMMIT = '6ed950d0201d0208f3d4e85d73064434ff22c92b'
CAMPAIGN_PATH = 'park-source-campaigns/84711bc874a61bb223e437dfe464ba693a504a7abab8ab61c53d100c1b74c93e.json'
CAMPAIGN_SHA256 = '84711bc874a61bb223e437dfe464ba693a504a7abab8ab61c53d100c1b74c93e'
RECIPE_SHA256 = '7d8d10aa911ffe5699bfc121c75c3793dc7592c005848ef7e0480abd80aa6d26'
RL001_SCRIPT_SHA256 = '220bb35353ba58c5cf34b31d2e8c2979f30f2f95fc8aee899e84400a08175c4f'
RL001_RECIPE_SHA256 = '06fccc16375e4fd6c9fc549c1c35e41bedf378a09d72b2710b570a1b468b6ffb'
RL001_CAMPAIGN_SHA256 = '6ddc18914c55ce8893deb7bbec64146dce2f7da07e3ddc0a607049bd7c8befbb'
HISTORICAL_DELIVERY_RECIPE_SHA256 = 'dfeb78ca125c187587e627175b83861fe16fb1337f37bd40f03c2f1e6ae3c9f4'
HISTORICAL_DELIVERY_CAMPAIGN_SHA256 = '811eeb894fc0097e6e61377dc3546f73d32ff896ab9bc98de57a3c5b9bcdf0ea'
HISTORICAL_DELIVERY_LESSON = 'MS-157'
HISTORICAL_DELIVERY_SCRIPT_SHA256 = 'af014cbdc3452dfa6e94200681ad34618e3eab0e7dcd1756fd412f9b8929470d'
LIMITS = {'TB': 25, 'RL': 34, 'DR': 78, 'MS': 166}
HASH = re.compile(r'[0-9a-f]{64}')


def require(ok, code):
    if not ok:
        raise ValueError(code)


def enc(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def identity(value):
    return sha(enc(value))


def parse(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            require(key not in value, 'duplicate_json_key')
            value[key] = item
        return value
    def constant(_):
        raise ValueError('nonfinite_json_value')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def read(path, cap=16 * 1024 * 1024):
    path = Path(path)
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= cap, 'json_bounds')
    return parse(path.read_bytes())


def atomic(path, raw):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(not path.is_symlink(), 'output_symlink')
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.park-pending-', delete=False) as out:
        temporary = Path(out.name)
        os.chmod(temporary, 0o600)
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def execution_campaign(execution_recipe_sha256, lesson_id, script_sha256, *, historical_delivery=False):
    """Resolve the fixed recipe and campaign for an exact source revision."""
    if execution_recipe_sha256 == RL001_RECIPE_SHA256:
        require(lesson_id == 'RL-001' and script_sha256 == RL001_SCRIPT_SHA256, 'park_rl001_source_scope')
        return RL001_CAMPAIGN_SHA256
    if execution_recipe_sha256 == RECIPE_SHA256:
        return CAMPAIGN_SHA256
    require(historical_delivery is True
            and execution_recipe_sha256 == HISTORICAL_DELIVERY_RECIPE_SHA256
            and lesson_id == HISTORICAL_DELIVERY_LESSON
            and script_sha256 == HISTORICAL_DELIVERY_SCRIPT_SHA256, 'park_historical_delivery_scope')
    return HISTORICAL_DELIVERY_CAMPAIGN_SHA256


def validate_request(request, *, historical_delivery=False):
    recipe_pin, campaign_pin = RECIPE_SHA256, CAMPAIGN_SHA256
    require(isinstance(request, dict), 'park_request_fields')
    if historical_delivery or request.get('recipe_sha256') == RL001_RECIPE_SHA256:
        recipe_pin = request.get('recipe_sha256')
        campaign_pin = execution_campaign(recipe_pin, request.get('lesson_id'),
            request.get('expected_script_sha256'), historical_delivery=historical_delivery)
    if recipe_pin == RL001_RECIPE_SHA256:
        require(request.get('worker_key') == 'W07', 'park_rl001_source_worker')
    expected = {'schema': 'park-sojeong-request/v1', 'execution_profile': PROFILE,
                'migration_id': MIGRATION, 'voice_profile_id': 'park-sojeong',
                'voice_profile_commit': PROFILE_COMMIT, 'recipe_sha256': recipe_pin,
                'campaign_sha256': campaign_pin}
    required = set(expected) | {'request_id', 'lesson_id', 'expected_script_sha256',
                                'worker_key', 'owner_binding_sha256'}
    require(isinstance(request, dict) and required <= set(request)
            and not set(request) - required - {'normalization_review'}, 'park_request_fields')
    require(all(request.get(k) == v for k, v in expected.items()), 'park_request_pins')
    require(isinstance(request['request_id'], str)
            and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,95}', request['request_id']), 'park_request_id')
    match = re.fullmatch(r'(TB|RL|DR|MS)-([0-9]{3})', request['lesson_id'])
    require(match is not None and 1 <= int(match[2]) <= LIMITS[match[1]], 'park_lesson_scope')
    require(request['worker_key'] in ('W06', 'W07'), 'park_worker_scope')
    require(all(isinstance(request[k], str) and HASH.fullmatch(request[k])
                for k in ('expected_script_sha256', 'owner_binding_sha256')), 'park_request_hash')
    if 'normalization_review' in request:
        review = request['normalization_review']
        require(isinstance(review, dict) and review.get('schema') == 'production303-normalization-review/v1'
                and review.get('script_sha256') == request['expected_script_sha256'], 'park_review_scope')
        require(set(review) == {'schema', 'script_sha256', 'normalizer_sha256', 'reviewed_by',
                               'reviewed_at', 'source_ref', 'decisions'}, 'park_review_fields')
        require(isinstance(review['decisions'], list) and all(isinstance(d, dict)
                and set(d) == {'flag_id', 'decision'} and HASH.fullmatch(d.get('flag_id', ''))
                and d['decision'] == 'retain_verbatim' for d in review['decisions']), 'park_review_decisions')
    return request


def configuration(root=HERE, request=None, *, historical_delivery=False):
    root = Path(root)
    request = validate_request(read(root / 'request.json') if request is None else request,
                               historical_delivery=historical_delivery)
    recipe = read(root / 'park-sojeong-recipe.json')
    require(identity(recipe) == RECIPE_SHA256, 'park_execution_recipe_changed')
    require(recipe.get('source_bank_campaign_sha256') == CAMPAIGN_SHA256,
            'park_source_bank_recipe_mismatch')
    campaign_pin = request['campaign_sha256']
    path = CAMPAIGN_PATH
    if request['recipe_sha256'] == RL001_RECIPE_SHA256:
        revised = read(root / 'park-source-recipes' / (RL001_RECIPE_SHA256 + '.json'))
        require(identity(revised) == RL001_RECIPE_SHA256
                and revised == {**recipe, 'source_bank_campaign_sha256': RL001_CAMPAIGN_SHA256},
                'park_rl001_recipe_changed')
        recipe = revised
        path = 'park-source-campaigns/' + RL001_CAMPAIGN_SHA256 + '.json'
    elif request['recipe_sha256'] != RECIPE_SHA256:
        # The acoustic recipe is identical. Reconstruct the one fixed old data
        # revision without changing its digest or the authenticated media.
        recipe = {**recipe, 'source_bank_campaign_sha256': campaign_pin}
        require(identity(recipe) == HISTORICAL_DELIVERY_RECIPE_SHA256, 'historical_delivery_recipe_changed')
        path = 'park-source-campaigns/' + HISTORICAL_DELIVERY_CAMPAIGN_SHA256 + '.json'
    campaign = read(root / path)
    require(identity(campaign) == campaign_pin and campaign.get('authorized') is True,
            'source_bank_campaign_changed')
    require(campaign.get('repository') == REPO and campaign.get('branch') == BRANCH
            and campaign.get('environment') == 'admin-law-premium-production'
            and campaign.get('courses') == LIMITS and campaign.get('delete_existing') is False
            and campaign.get('new_paid_services') is False, 'source_bank_scope')
    expected_ids = {f'{course}-{n:03d}' for course, count in LIMITS.items() for n in range(1, count + 1)}
    rows = campaign.get('inputs', [])
    require(len(rows) == 303 and {row['id'] for row in rows} == expected_ids, 'source_bank_inventory')
    for name, expected in recipe['frozen_files'].items():
        path = root / 'park_sojeong_voice' / name
        require(path.is_file() and not path.is_symlink() and sha(path.read_bytes()) == expected,
                'frozen_producer_changed')
    return recipe, campaign, request


def voice(root=HERE):
    path = Path(root) / 'park_sojeong_voice/synthesize_park_sojeong.py'
    spec = importlib.util.spec_from_file_location('park_sojeong_frozen_producer', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def context():
    expected = {'GITHUB_REPOSITORY': REPO, 'GITHUB_REF': 'refs/heads/' + BRANCH,
                'GITHUB_EVENT_NAME': 'push',
                'GITHUB_WORKFLOW_REF': REPO + '/.github/workflows/bora-fp32-production.yml@refs/heads/' + BRANCH}
    require(all(os.environ.get(k) == v for k, v in expected.items()), 'park_workflow_context')
    run, attempt, commit = (os.environ.get(k, '') for k in ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'GITHUB_SHA'))
    require(re.fullmatch(r'[1-9][0-9]{0,19}', run) and re.fullmatch(r'[1-9][0-9]{0,9}', attempt)
            and re.fullmatch(r'[a-f0-9]{40}', commit), 'park_actual_run_identity')
    return {'run_id': run, 'run_attempt': attempt, 'request_commit': commit}


def require_keyless():
    require(not any(os.environ.get(k) for k in ('ADMIN_LAW_PREMIUM_SOURCE_KEY_B64',
                                               'ADMIN_LAW_PREMIUM_MEDIA_KEY_B64')), 'keyless_stage_has_keys')


def acknowledgement_path(request, actual):
    return ('bora-production/park-launch-acks/' + request['request_id'] +
            '-r' + actual['run_id'] + '-a' + actual['run_attempt'] + '.json')


def validate_acknowledgement(ack, request, actual):
    expected = {'schema': 'park-sojeong-parent-launch-ack/v1', 'request_sha256': identity(request),
                **actual, 'worker_key': request['worker_key'],
                'owner_binding_sha256': request['owner_binding_sha256'], 'status': 'job_registered',
                'authority_mode': 'parent_verified_grant_child_bound_request',
                'child_live_grant_verification': False}
    require(isinstance(ack, dict) and set(ack) == set(expected) | {'registered_at', 'registration_journal_sha256'}
            and all(ack.get(k) == v for k, v in expected.items()), 'launch_ack_identity')
    require(isinstance(ack['registration_journal_sha256'], str)
            and HASH.fullmatch(ack['registration_journal_sha256']), 'launch_ack_journal_hash')
    stamp = datetime.fromisoformat(ack['registered_at'].replace('Z', '+00:00'))
    require(stamp.tzinfo is not None and stamp <= datetime.now(timezone.utc), 'launch_ack_time')
    return ack


def fetch_acknowledgement(path):
    require_keyless()
    token = os.environ.get('GITHUB_TOKEN')
    require(bool(token), 'same_repository_job_token_missing')
    url = f'https://api.github.com/repos/{REPO}/contents/{path}?ref={BRANCH}'
    request = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token,
                                      'Accept': 'application/vnd.github+json', 'User-Agent': 'park-sojeong-launch-gate'})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            raw = response.read(131073)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise ValueError('launch_ack_read_failed') from None
    require(len(raw) <= 131072, 'launch_ack_response_size')
    result = parse(raw)
    require(result.get('encoding') == 'base64' and result.get('path') == path, 'launch_ack_response_scope')
    data = base64.b64decode(''.join(result['content'].split()), validate=True)
    require(len(data) <= 65536 and hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
            == result.get('sha'), 'launch_ack_blob')
    return parse(data), result['sha'], sha(data)


def gate(output, *, timeout_seconds=300, root=HERE, fetch=fetch_acknowledgement):
    started_epoch = int(time.time())
    require_keyless()
    _, _, request = configuration(root)
    actual = context()
    path = acknowledgement_path(request, actual)
    require(0 < timeout_seconds <= 300, 'launch_gate_timeout_bounds')
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        found = fetch(path)
        if found is not None:
            ack, blob, raw_hash = found
            validate_acknowledgement(ack, request, actual)
            report = {'schema': 'park-sojeong-launch-gate/v1', **actual,
                'gate_started_epoch': started_epoch,
                'request_sha256': identity(request), 'owner_binding_sha256': request['owner_binding_sha256'],
                'worker_key': request['worker_key'], 'ack_path': path, 'ack_git_blob_sha': blob,
                'ack_sha256': raw_hash, 'acknowledgement': ack,
                'authority_mode': 'parent_verified_grant_child_bound_request', 'child_live_grant_verification': False}
            atomic(output, enc(report))
            print(json.dumps({'status': 'parent_job_registration_acknowledged', 'request_id': request['request_id'],
                              'run_id': actual['run_id'], 'child_live_grant_verification': False}), flush=True)
            return report
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise ValueError('parent_job_registration_ack_timeout_no_synthesis')


def validate_gate_report(report, request):
    actual = context()
    fields = {'schema', 'run_id', 'run_attempt', 'request_commit', 'gate_started_epoch',
              'request_sha256', 'owner_binding_sha256', 'worker_key', 'ack_path',
              'ack_git_blob_sha', 'ack_sha256', 'acknowledgement', 'authority_mode',
              'child_live_grant_verification'}
    require(isinstance(report, dict) and set(report) == fields
            and report.get('schema') == 'park-sojeong-launch-gate/v1'
            and report.get('request_sha256') == identity(request)
            and all(report.get(k) == v for k, v in actual.items())
            and report.get('owner_binding_sha256') == request['owner_binding_sha256']
            and report.get('worker_key') == request['worker_key']
            and report.get('ack_path') == acknowledgement_path(request, actual)
            and isinstance(report.get('ack_git_blob_sha'), str)
            and re.fullmatch(r'[a-f0-9]{40}', report['ack_git_blob_sha'])
            and isinstance(report.get('ack_sha256'), str) and HASH.fullmatch(report['ack_sha256'])
            and report.get('authority_mode') == 'parent_verified_grant_child_bound_request'
            and report.get('child_live_grant_verification') is False, 'launch_gate_report_changed')
    require(type(report['gate_started_epoch']) is int
            and 0 <= time.time() - report['gate_started_epoch'] <= 330 * 60, 'launch_gate_report_expired')
    validate_acknowledgement(report['acknowledgement'], request, actual)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['gate'])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        gate(args.output)
    except Exception as exc:
        print(json.dumps({'status': 'blocked', 'error_type': type(exc).__name__,
                          'code': str(exc) if isinstance(exc, ValueError) else 'launch_gate_failed'}))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
