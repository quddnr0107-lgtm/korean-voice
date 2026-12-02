"""Park-specific authenticated chunks and candidate bundles; no FP32 envelopes."""
from __future__ import annotations
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

import lecture_crypto as crypto
from park_sojeong_contract import (HERE, HASH, MIGRATION, PROFILE_COMMIT, RECIPE_SHA256,
                                   RL001_RECIPE_SHA256, RL001_SCRIPT_SHA256, atomic, enc, execution_campaign,
                                   identity, read, require, sha, voice)

KEY_ID = 'integrated-lectures-media-v1'
MAX_RECORD = 64 * 1024 * 1024
MAX_BUNDLE = 512 * 1024 * 1024
BINDING_KEYS = {'lesson_id', 'migration_id', 'voice_profile_id', 'voice_profile_commit', 'profile_sha256',
                'recipe_sha256', 'script_sha256', 'source_script_revision_id', 'normalizer_sha256',
                'normalization_ruleset', 'plan_sha256', 'renderer_sha256', 'execution_recipe_sha256'}
HASH_KEYS = {'profile_sha256', 'recipe_sha256', 'script_sha256', 'normalizer_sha256',
             'plan_sha256', 'renderer_sha256', 'execution_recipe_sha256'}


def canonical_json(raw):
    """Accept one exact JSON representation, with no duplicate or nonfinite data."""
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, 'duplicate_json_key')
            result[key] = value
        return result

    def constant(value):
        raise ValueError('nonfinite_json')

    parsed = json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)
    require(isinstance(raw, bytes) and raw == enc(parsed), 'noncanonical_json')
    return parsed


def canonical_zip(members):
    """One stored ZIP layout; public comments, timestamps and extra fields are absent."""
    require(isinstance(members, dict) and members and all(
        isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', name)
        and isinstance(raw, bytes) for name, raw in members.items()), 'canonical_zip_members')
    first = 'report.json' if 'report.json' in members else 'metadata.json'
    names = ([first] if first in members else []) + sorted(set(members) - {first})
    memory = io.BytesIO()
    with zipfile.ZipFile(memory, 'w', zipfile.ZIP_STORED, allowZip64=False) as bundle:
        for name in names:
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.create_version = info.extract_version = 20
            info.internal_attr = 0
            info.external_attr = 0o100600 << 16
            info.flag_bits = 0
            info.extra = info.comment = b''
            bundle.writestr(info, members[name])
    return memory.getvalue()


def canonical_archive(raw, cap):
    require(isinstance(raw, bytes) and 0 < len(raw) <= cap, 'zip_size_bounds')
    bundle = zipfile.ZipFile(io.BytesIO(raw))
    try:
        entries = bundle.infolist()
        names = [entry.filename for entry in entries]
        require(0 < len(entries) <= 10003 and len(names) == len(set(names))
                and all(entry.compress_type == zipfile.ZIP_STORED
                        and entry.file_size == entry.compress_size
                        and 0 <= entry.file_size <= cap for entry in entries)
                and sum(entry.file_size for entry in entries) <= cap, 'zip_member_bounds')
        members = {entry.filename: bundle.read(entry) for entry in entries}
        require(raw == canonical_zip(members), 'noncanonical_zip')
        return bundle
    except BaseException:
        bundle.close()
        raise


def cipher_bytes(value):
    require(isinstance(value, str), 'cipher_base64_type')
    raw = base64.b64decode(value, validate=True)
    require(base64.b64encode(raw).decode('ascii') == value, 'noncanonical_base64')
    return raw


def make_binding(plan):
    binding = voice().identity(plan)
    recipe = RECIPE_SHA256
    if binding['lesson_id'] == 'RL-001' and binding['script_sha256'] == RL001_SCRIPT_SHA256:
        recipe = RL001_RECIPE_SHA256
    return {**binding, 'execution_recipe_sha256': recipe}


def validate_binding(binding, *, historical_delivery=False):
    recipe = read(HERE / 'park-sojeong-recipe.json')
    require(identity(recipe) == RECIPE_SHA256, 'park_recipe_changed')
    require(isinstance(binding, dict) and set(binding) == BINDING_KEYS, 'checkpoint_binding_fields')
    require(all(isinstance(binding[k], str) and HASH.fullmatch(binding[k]) for k in HASH_KEYS), 'checkpoint_hash')
    crypto.namespace_for(binding['lesson_id'])
    execution_campaign(binding['execution_recipe_sha256'], binding['lesson_id'],
                       binding['script_sha256'], historical_delivery=historical_delivery)
    require(binding['migration_id'] == MIGRATION and binding['voice_profile_id'] == 'park-sojeong'
            and binding['voice_profile_commit'] == PROFILE_COMMIT
            and binding['recipe_sha256'] == recipe['voice_recipe_sha256']
            and binding['profile_sha256'] == recipe['frozen_files']['park-sojeong-profile.json']
            and binding['renderer_sha256'] == recipe['frozen_files']['synthesize_park_sojeong.py']
            and binding['normalizer_sha256'] == recipe['frozen_files']['tts_normalize.py']
            and binding['normalization_ruleset'] == 'lecture-tts-normalize/v1'
            and binding['source_script_revision_id'] == 'sha256:' + binding['script_sha256'], 'checkpoint_fixed_pins')


def checked_cipher(manifest, blob, lesson_id, kind):
    crypto.validate(manifest, blob)
    require(manifest['lesson_id'] == lesson_id and manifest['kind'] == kind
            and manifest['key_id'] == KEY_ID, 'cipher_scope')
    for index, expected in enumerate(manifest['cipher_sha256']):
        require(sha(blob[index * (crypto.CHUNK + 16):(index + 1) * (crypto.CHUNK + 16)]) == expected,
                'cipher_hash_mismatch')


def seal_checkpoint(key, binding, kind, index, content, wav=None):
    validate_binding(binding)
    require(kind in ('chunk', 'state') and type(index) is int and index >= 0, 'checkpoint_type')
    meta = {'schema': 'park-sojeong-private-checkpoint/v1', 'binding': binding,
            'kind': kind, 'index': index, 'content': content}
    members = {'metadata.json': enc(meta)}
    if kind == 'chunk':
        require(isinstance(wav, bytes) and 0 < len(wav) <= MAX_RECORD // 2, 'chunk_wav_bounds')
        require(sha(wav) == content['wav_sha256'] and len(wav) == content['wav_bytes'], 'chunk_wav_hash')
        members['chunk.wav'] = wav
    else:
        require(wav is None and index == len(content['completed_chunks']), 'state_prefix_scope')
    plain = canonical_zip(members)
    require(len(plain) <= MAX_RECORD // 2, 'checkpoint_record_size')
    manifest, cipher = crypto.seal(key, plain, binding['lesson_id'], 'checkpoint', KEY_ID)
    return {'schema': 'park-sojeong-envelope/v1', 'binding': binding, 'kind': kind, 'index': index,
            'plain_sha256': sha(plain), 'manifest': manifest, 'cipher_b64': base64.b64encode(cipher).decode('ascii')}


def validate_envelope(envelope):
    require(isinstance(envelope, dict) and set(envelope) == {'schema', 'binding', 'kind', 'index',
            'plain_sha256', 'manifest', 'cipher_b64'} and envelope.get('schema') == 'park-sojeong-envelope/v1',
            'park_envelope_schema')
    validate_binding(envelope['binding'])
    require(envelope['kind'] in ('chunk', 'state') and type(envelope['index']) is int
            and 0 <= envelope['index'] <= 10000 and HASH.fullmatch(envelope['plain_sha256']), 'envelope_scope')
    blob = cipher_bytes(envelope['cipher_b64'])
    require(len(blob) <= MAX_RECORD, 'envelope_size')
    checked_cipher(envelope['manifest'], blob, envelope['binding']['lesson_id'], 'checkpoint')
    return blob


def open_checkpoint(key, envelope, binding):
    blob = validate_envelope(envelope)
    require(envelope['binding'] == binding, 'checkpoint_source_or_recipe_changed')
    plain, _ = crypto.open_range(key, envelope['manifest'], blob, expected_id=binding['lesson_id'],
                                expected_kind='checkpoint', expected_key_id=KEY_ID)
    require(sha(plain) == envelope['plain_sha256'], 'checkpoint_plain_hash')
    with canonical_archive(plain, MAX_RECORD // 2) as bundle:
        wanted = {'metadata.json', 'chunk.wav'} if envelope['kind'] == 'chunk' else {'metadata.json'}
        require(set(bundle.namelist()) == wanted and len(bundle.namelist()) == len(wanted)
                and sum(i.file_size for i in bundle.infolist()) <= MAX_RECORD // 2, 'checkpoint_private_members')
        meta = canonical_json(bundle.read('metadata.json'))
        require(set(meta) == {'schema', 'binding', 'kind', 'index', 'content'}
                and meta['schema'] == 'park-sojeong-private-checkpoint/v1'
                and all(meta[k] == envelope[k] for k in ('binding', 'kind', 'index')), 'checkpoint_authenticated_scope')
        wav = bundle.read('chunk.wav') if 'chunk.wav' in wanted else None
    return meta['content'], wav


def _zip(path, schema, suffix, course, *, historical_delivery=False):
    path = Path(path)
    # Only checkpoint snapshots may carry a content address. The actual Actions
    # run/attempt stay unchanged across bounded units; candidate names stay v2.
    snapshot = r'(?:-s([a-f0-9]{64}))?' if suffix == 'park-checkpoints' else ''
    match = re.fullmatch(r'((?:TB|RL|DR|MS)-[0-9]{3})-r([1-9][0-9]{0,19})-a([1-9][0-9]{0,9})'
                        + snapshot + r'\.' + suffix + r'\.zip', path.name)
    require(match is not None and match[1].startswith(course + '-') and path.is_file()
            and not path.is_symlink() and 0 < path.stat().st_size <= MAX_BUNDLE, 'park_bundle_path')
    require(not any(parent.is_symlink() for parent in path.parents), 'park_bundle_parent_symlink')
    raw = path.read_bytes()
    if suffix == 'park-checkpoints' and match[4] is not None:
        require(sha(raw) == match[4], 'checkpoint_snapshot_digest')
    bundle = canonical_archive(raw, MAX_BUNDLE)
    try:
        names = bundle.namelist()
        require('report.json' in names and len(names) == len(set(names))
                and len(names) <= 10003 and all('/' not in n and '\\' not in n for n in names)
                and sum(i.file_size for i in bundle.infolist()) <= MAX_BUNDLE
                and bundle.getinfo('report.json').file_size <= 4 * 1024 * 1024, 'park_bundle_members')
        report = canonical_json(bundle.read('report.json'))
        require(report.get('schema') == schema and report.get('lesson_id') == match[1]
                and report.get('run_id') == match[2] and report.get('run_attempt') == match[3]
                and report.get('quality_approval') is False and report.get('activation') is False, 'park_report_scope')
        validate_binding(report['binding'], historical_delivery=historical_delivery)
        require(report['binding']['lesson_id'] == report['lesson_id'], 'park_report_lesson')
        records = report.get('records')
        require(isinstance(records, list) and len(records) == len(names) - 1
                and len({r['name'] for r in records}) == len(records)
                and {r['name'] for r in records} == set(names) - {'report.json'}
                and [r['name'] for r in records] == sorted(r['name'] for r in records), 'park_bundle_inventory')
        for record in records:
            require(set(record) == {'name', 'sha256', 'bytes'} and isinstance(record['sha256'], str)
                    and HASH.fullmatch(record['sha256']) and type(record['bytes']) is int
                    and 0 < record['bytes'] <= MAX_BUNDLE
                    and bundle.getinfo(record['name']).file_size == record['bytes'], 'park_record_metadata')
            raw = bundle.read(record['name'])
            require(sha(raw) == record['sha256'], 'park_record_hash')
        return bundle, report
    except BaseException:
        bundle.close()
        raise


def validate_bundle(path, course):
    bundle, report = _zip(path, 'park-sojeong-checkpoint-bundle/v1', 'park-checkpoints', course)
    with bundle:
        require(set(report) == {'schema', 'lesson_id', 'run_id', 'run_attempt', 'binding', 'quality_approval',
            'activation', 'records', 'completed_chunks', 'total_chunks'}, 'checkpoint_report_fields')
        require(type(report['completed_chunks']) is int and type(report['total_chunks']) is int
                and 0 <= report['completed_chunks'] <= report['total_chunks'] <= 10000, 'checkpoint_report_counts')
        chunks, states = set(), []
        for row in report['records']:
            require(row['bytes'] <= MAX_RECORD * 2 and re.fullmatch(r'(?:chunk-[0-9]{5}|state-[a-f0-9]{64})\.sealed\.json', row['name']),
                    'checkpoint_record_name')
            envelope = canonical_json(bundle.read(row['name']))
            validate_envelope(envelope)
            require(envelope['binding'] == report['binding'], 'checkpoint_report_binding')
            if envelope['kind'] == 'chunk':
                require(row['name'] == f"chunk-{envelope['index']:05d}.sealed.json"
                        and envelope['index'] not in chunks and envelope['index'] < report['completed_chunks'], 'checkpoint_chunk_inventory')
                chunks.add(envelope['index'])
            else:
                require(row['name'] == 'state-' + envelope['plain_sha256'] + '.sealed.json', 'checkpoint_state_name')
                states.append(envelope['index'])
        require(states and max(states) == report['completed_chunks'], 'checkpoint_state_count')
    return report


def write_bundle(path, binding, run, attempt, records, completed, total):
    report = {'schema': 'park-sojeong-checkpoint-bundle/v1', 'lesson_id': binding['lesson_id'],
              'run_id': run, 'run_attempt': attempt, 'binding': binding, 'quality_approval': False,
              'activation': False, 'completed_chunks': completed, 'total_chunks': total,
              'records': [{'name': name, 'sha256': sha(raw), 'bytes': len(raw)} for name, raw in sorted(records.items())]}
    raw = canonical_zip({'report.json': enc(report), **records})
    require(len(raw) <= MAX_BUNDLE, 'checkpoint_bundle_size')
    atomic(path, raw)
    validate_bundle(path, binding['lesson_id'][:2])
    return report


def freeze_bundle(path):
    """Give a stopped unit's exact ciphertext its own immutable remote name."""
    path = Path(path)
    match = re.fullmatch(r'((?:TB|RL|DR|MS)-[0-9]{3})-r([1-9][0-9]{0,19})-a([1-9][0-9]{0,9})'
                        r'\.park-checkpoints\.zip', path.name)
    require(match is not None, 'checkpoint_snapshot_source_name')
    validate_bundle(path, match[1][:2])
    raw = path.read_bytes()
    target = path.with_name(f'{match[1]}-r{match[2]}-a{match[3]}-s{sha(raw)}.park-checkpoints.zip')
    require(not target.exists() or (target.is_file() and not target.is_symlink()
            and target.read_bytes() == raw), 'checkpoint_snapshot_collision')
    if not target.exists():
        atomic(target, raw)
    validate_bundle(target, match[1][:2])
    require(path.read_bytes() == raw, 'checkpoint_changed_while_freezing')
    path.unlink()
    return target


def restore(paths, key, plan, directory):
    frozen = voice()
    binding = make_binding(plan)
    rows, states = {}, []
    for path in sorted({Path(p) for p in paths}):
        report = validate_bundle(path, plan['lesson_id'][:2])
        if report['binding'] != binding:
            continue  # Authenticated old source/recipe is preserved, never relabelled.
        require(report['total_chunks'] == len(plan['chunks']), 'checkpoint_total_changed')
        with zipfile.ZipFile(path) as bundle:
            for record in report['records']:
                envelope = canonical_json(bundle.read(record['name']))
                content, wav = open_checkpoint(key, envelope, binding)
                index = envelope['index']
                if envelope['kind'] == 'chunk':
                    require(content.get('index') == index and index < len(plan['chunks'])
                            and sha(wav) == content.get('wav_sha256') and len(wav) == content.get('wav_bytes'), 'restored_chunk_hash')
                    if index in rows:
                        require(rows[index] == (content, wav), 'conflicting_committed_chunk')
                    rows[index] = (content, wav)
                else:
                    require(index == len(content.get('completed_chunks', [])), 'restored_state_count')
                    states.append(content)
    directory = Path(directory)
    require(not directory.exists() or not any(directory.iterdir()), 'restore_destination_not_empty')
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not states:
        require(not rows, 'chunk_without_committed_state')
        return None
    longest = max(len(state['completed_chunks']) for state in states)
    require(set(rows) == set(range(longest)), 'committed_prefix_gap_or_unlisted_chunk')
    latest = [s for s in states if len(s['completed_chunks']) == longest]
    # Any recorded failure at this prefix is authoritative; never silently retry it.
    state = next((s for s in latest if s.get('failed_chunk')), latest[0])
    for prior in states:
        require(prior.get('identity') == frozen.identity(plan)
                and prior['completed_chunks'] == state['completed_chunks'][:len(prior['completed_chunks'])], 'checkpoint_state_fork')
        require(not prior.get('failed_chunk') or len(prior['completed_chunks']) == longest, 'completed_after_unresolved_failure')
    for index in range(longest):
        row, wav = rows[index]
        require(row == state['completed_chunks'][index], 'checkpoint_state_receipt_mismatch')
        atomic(directory / 'chunks' / f'{index:05d}.wav', wav)
    frozen.atomic_json(directory / 'plan.json', plan)
    frozen.atomic_json(directory / 'checkpoint.json', state)
    frozen.verify_checkpoint(state, plan, directory)
    import soundfile as sf
    for row in state['completed_chunks']:
        data, rate = sf.read(directory / row['wav_file'], dtype='float32')
        frozen.validate_pcm(data, rate, row['eos'])
    return state


FINAL_KINDS = {'mp3': 'audio', 'wav': 'checkpoint', 'metadata': 'private-metadata'}
CANDIDATE_SCHEMA = 'park-sojeong-candidate-bundle/v2'
FINAL_ENVELOPE_SCHEMA = 'park-sojeong-final-envelope/v2'
PRIVATE_GENERATION_SCHEMA = 'park-sojeong-private-generation/v1'
PRODUCER_KEYS = {'run_id', 'run_attempt', 'request_commit', 'request_sha256', 'worker_key', 'owner_binding_sha256'}
EXPECTED_KEYS = {'lesson_id', 'script_sha256', 'wav_sha256', 'mp3_sha256', 'source_revision_id',
                 'producer', 'normalization_review'}
PUBLIC_MANIFEST_KEYS = {'source_revision_id', 'actual_source_revision_id', 'source_revision_binding',
                        'wav_sha256', 'mp3_sha256', 'sample_rate_hz', 'channels', 'mp3_bitrate_bps', 'samples'}


def validate_producer(producer, run=None, attempt=None):
    require(isinstance(producer, dict) and set(producer) == PRODUCER_KEYS
            and all(isinstance(value, str) for value in producer.values()), 'candidate_producer_fields')
    require(re.fullmatch(r'[1-9][0-9]{0,19}', producer['run_id'])
            and re.fullmatch(r'[1-9][0-9]{0,9}', producer['run_attempt'])
            and re.fullmatch(r'[a-f0-9]{40}', producer['request_commit'])
            and HASH.fullmatch(producer['request_sha256'])
            and HASH.fullmatch(producer['owner_binding_sha256'])
            and producer['worker_key'] in ('W06', 'W07'), 'candidate_producer_identity')
    require((run is None or producer['run_id'] == run)
            and (attempt is None or producer['run_attempt'] == attempt), 'candidate_producer_run_scope')
    return producer


def validate_expected(expected):
    require(isinstance(expected, dict) and set(expected) == EXPECTED_KEYS, 'candidate_expected_fields')
    crypto.namespace_for(expected['lesson_id'])
    require(all(isinstance(expected[k], str) and HASH.fullmatch(expected[k])
                for k in ('script_sha256', 'wav_sha256', 'mp3_sha256'))
            and isinstance(expected['source_revision_id'], str)
            and re.fullmatch(r'sha256:[a-f0-9]{64}', expected['source_revision_id'])
            and (expected['normalization_review'] is None or isinstance(expected['normalization_review'], dict)),
            'candidate_expected_identity')
    validate_producer(expected['producer'])
    return expected


def seal_candidate(path, key, binding, run, attempt, generation, directory, *, producer):
    validate_binding(binding)
    validate_producer(producer, run, attempt)
    producer = dict(producer)
    frozen = voice()
    directory = Path(directory)
    plan = read(directory / 'plan.json')
    require(isinstance(plan, dict) and isinstance(plan.get('source_text'), str), 'candidate_native_plan')
    frozen.validate_plan(plan, plan['source_text'].encode('utf-8'))
    frozen.require_renderable(plan)
    require(make_binding(plan) == binding, 'candidate_native_plan_binding')
    require(all(generation.get(k) == v for k, v in binding.items() if k != 'execution_recipe_sha256'),
            'candidate_generation_binding')
    private = enc({'schema': PRIVATE_GENERATION_SCHEMA, 'plan': plan,
                   'generation': generation, 'producer': producer})
    require(len(private) <= crypto.MAX_PRIVATE_METADATA, 'candidate_private_metadata_bounds')
    records, outputs = {}, generation['outputs']
    for kind, raw in [('wav', (directory / 'audio.wav').read_bytes()),
                      ('mp3', (directory / 'audio.mp3').read_bytes()), ('metadata', private)]:
        if kind in outputs:
            require(sha(raw) == outputs[kind]['sha256'] and len(raw) == outputs[kind]['bytes'], 'candidate_plain_hash')
        manifest, cipher = crypto.seal(key, raw, binding['lesson_id'], FINAL_KINDS[kind], KEY_ID)
        envelope = {'schema': FINAL_ENVELOPE_SCHEMA, 'kind': kind, 'binding': binding,
                    'plain_sha256': sha(raw), 'manifest': manifest, 'cipher_b64': base64.b64encode(cipher).decode('ascii')}
        records[kind + '.sealed.json'] = enc(envelope)
    public = {k: generation[k] for k in ('source_revision_id', 'actual_source_revision_id', 'source_revision_binding',
              'wav_sha256', 'mp3_sha256', 'sample_rate_hz', 'channels', 'mp3_bitrate_bps', 'samples')}
    report = {'schema': CANDIDATE_SCHEMA, 'lesson_id': binding['lesson_id'], 'run_id': run,
              'run_attempt': attempt, 'binding': binding, 'quality_approval': False, 'activation': False,
              'producer': producer, 'manifest': public,
              'records': [{'name': n, 'sha256': sha(r), 'bytes': len(r)} for n, r in sorted(records.items())]}
    raw = canonical_zip({'report.json': enc(report), **records})
    require(len(raw) <= MAX_BUNDLE, 'candidate_bundle_size')
    atomic(path, raw)
    validate_candidate(path, binding['lesson_id'][:2])
    return report


def _validate_candidate_contents(bundle, report):
    require(set(report) == {'schema', 'lesson_id', 'run_id', 'run_attempt', 'binding',
                           'quality_approval', 'activation', 'producer', 'manifest', 'records'}, 'candidate_report_fields')
    validate_producer(report['producer'], report['run_id'], report['run_attempt'])
    public = report['manifest']
    require(isinstance(public, dict) and set(public) == PUBLIC_MANIFEST_KEYS, 'candidate_manifest_fields')
    expected = {'script_sha256': report['binding']['script_sha256'], 'recipe_sha256': report['binding']['recipe_sha256'],
                'wav_sha256': public['wav_sha256'], 'mp3_sha256': public['mp3_sha256']}
    revision = voice().audio_source_revision(**expected)
    require(public['source_revision_binding'] == expected
            and public['source_revision_id'] == public['actual_source_revision_id'] == revision
            and all(type(public[k]) is int for k in ('sample_rate_hz', 'channels', 'mp3_bitrate_bps', 'samples'))
            and public['sample_rate_hz'] == 24000 and public['channels'] == 1
            and public['mp3_bitrate_bps'] == 48000 and public['samples'] > 0, 'candidate_actual_audio_binding')
    require({r['name'] for r in report['records']} == {k + '.sealed.json' for k in FINAL_KINDS}, 'candidate_members')
    for row in report['records']:
        envelope = canonical_json(bundle.read(row['name']))
        require(isinstance(envelope, dict)
                and set(envelope) == {'schema', 'kind', 'binding', 'plain_sha256', 'manifest', 'cipher_b64'}
                and envelope['schema'] == FINAL_ENVELOPE_SCHEMA
                and envelope['kind'] in FINAL_KINDS and envelope['kind'] + '.sealed.json' == row['name']
                and envelope['binding'] == report['binding'] and isinstance(envelope['plain_sha256'], str)
                and HASH.fullmatch(envelope['plain_sha256']), 'candidate_envelope')
        kind = envelope['kind']
        blob = cipher_bytes(envelope['cipher_b64'])
        checked_cipher(envelope['manifest'], blob, report['lesson_id'], FINAL_KINDS[kind])
        if kind in ('wav', 'mp3'):
            require(envelope['plain_sha256'] == public[kind + '_sha256'], 'candidate_plain_identity')
    return report


def validate_candidate(path, course, *, historical_delivery=False):
    bundle, report = _zip(path, CANDIDATE_SCHEMA, 'park-candidate', course,
                          historical_delivery=historical_delivery)
    with bundle:
        return _validate_candidate_contents(bundle, report)


def _check_generation(generation, plan, report, plain, frozen):
    require(isinstance(generation, dict)
            and generation.get('schema') == 'production303-voice-generation-manifest/v1'
            and all(generation.get(k) == v for k, v in frozen.identity(plan).items()),
            'candidate_authenticated_generation_identity')
    require(generation.get('voice_migration') == plan['voice_migration']
            and generation.get('normalization_review') == plan['normalization_review']
            and generation.get('status') == 'synthesized_pending_pronunciation_review'
            and all(generation.get(k) is False for k in ('quality_approval', 'production_input_promoted',
                'asr_verified', 'human_listening_verified', 'lexical_completeness_verified', 'old_audio_relabelled'))
            and all(generation.get(k) is True for k in ('natural_eos_verified', 'raw_pcm_length_verified',
                'mp3_decoded_samples_verified')), 'candidate_pending_review_flags')
    outputs = generation.get('outputs')
    require(isinstance(outputs, dict) and set(outputs) == {'wav', 'mp3'}, 'candidate_output_inventory')
    for kind in ('wav', 'mp3'):
        require(outputs[kind] == {'file': 'audio.'+kind, 'sha256': sha(plain[kind]), 'bytes': len(plain[kind])},
                'candidate_authenticated_output_bytes')
    binding = {'script_sha256': plan['script_sha256'], 'recipe_sha256': plan['recipe_sha256'],
               'wav_sha256': sha(plain['wav']), 'mp3_sha256': sha(plain['mp3'])}
    revision = frozen.audio_source_revision(**binding)
    require(generation.get('source_revision_binding') == binding
            and generation.get('source_revision_id') == generation.get('actual_source_revision_id') == revision
            and generation.get('wav_sha256') == binding['wav_sha256']
            and generation.get('mp3_sha256') == binding['mp3_sha256']
            and {k: generation.get(k) for k in PUBLIC_MANIFEST_KEYS} == report['manifest'],
            'candidate_authenticated_audio_revision')
    rows = generation.get('chunks')
    require(isinstance(rows, list) and len(rows) == len(plan['chunks']) and rows, 'candidate_chunk_coverage')
    total = 0
    for index, (row, chunk) in enumerate(zip(rows, plan['chunks'])):
        require(isinstance(row, dict) and all(row.get(k) == chunk[k] for k in
                ('index', 'chunk_id', 'start_cp', 'end_cp', 'start_utf16', 'end_utf16', 'source_sha256', 'spoken_sha256'))
                and type(row.get('seed')) is int and row['seed'] == 5192
                and row.get('wav_file') == f'chunks/{index:05d}.wav'
                and isinstance(row.get('wav_sha256'), str) and HASH.fullmatch(row['wav_sha256'])
                and type(row.get('wav_bytes')) is int and 0 < row['wav_bytes'] <= MAX_RECORD // 2,
                'candidate_authenticated_chunk_identity')
        eos = row.get('eos', {})
        count = eos.get('sequence_tokens')
        require(type(count) is int and 1 < count < 900, 'candidate_chunk_eos')
        expected_eos = frozen.check_eos([0] * (count - 1) + [2150], 900)
        require(eos == expected_eos and row.get('signal', {}).get('samples') == eos['expected_samples'],
                'candidate_chunk_eos')
        total += eos['expected_samples']
    require(generation.get('sample_rate_hz') == 24000 and generation.get('channels') == 1
            and generation.get('mp3_bitrate_bps') == generation.get('video_aac_bitrate_bps') == 48000
            and generation.get('samples') == total and generation.get('seconds') == total / 24000,
            'candidate_authenticated_sample_count')
    # Verify real decoded WAV samples without launching an encoder or ASR.
    import soundfile as sf
    with sf.SoundFile(io.BytesIO(plain['wav'])) as source:
        require(source.format == 'WAV' and source.subtype == 'FLOAT' and source.samplerate == 24000
                and source.channels == 1 and source.frames == total, 'candidate_wav_format')
        for row in rows:
            frozen.validate_pcm(source.read(row['eos']['expected_samples'], dtype='float32'), 24000, row['eos'])
    return generation


def open_candidate(path, key, plan=None, destination=None, expected=None, *, historical_delivery=False):
    """Authenticate the current plan and actual audio before exposing any bytes."""
    frozen = voice()
    require(not historical_delivery or (plan is None and expected is not None),
            'historical_delivery_external_expectation_required')
    require(plan is not None or expected is not None, 'candidate_external_expectation_required')
    if expected is not None:
        validate_expected(expected)
    if plan is not None:
        require(isinstance(plan, dict) and isinstance(plan.get('source_text'), str), 'candidate_native_plan')
        frozen.validate_plan(plan, plan['source_text'].encode('utf-8'))
        frozen.require_renderable(plan)
    lesson = plan['lesson_id'] if plan is not None else expected['lesson_id']
    bundle, report = _zip(path, CANDIDATE_SCHEMA, 'park-candidate', lesson[:2],
                          historical_delivery=historical_delivery)
    with bundle:
        _validate_candidate_contents(bundle, report)
        require(report['lesson_id'] == lesson, 'candidate_expected_lesson')
        if expected is not None:
            require(expected['lesson_id'] == lesson and report['producer'] == expected['producer'],
                    'candidate_external_producer_or_lesson')
        plain = {}
        for row in report['records']:
            envelope = canonical_json(bundle.read(row['name']))
            kind = envelope['kind']
            data, _ = crypto.open_range(key, envelope['manifest'], cipher_bytes(envelope['cipher_b64']),
                                       expected_id=lesson, expected_kind=FINAL_KINDS[kind],
                                       expected_key_id=KEY_ID)
            require(sha(data) == envelope['plain_sha256'], 'candidate_authenticated_plain_hash')
            plain[kind] = data
    private = canonical_json(plain['metadata'])
    require(isinstance(private, dict) and set(private) == {'schema', 'plan', 'generation', 'producer'}
            and private.get('schema') == PRIVATE_GENERATION_SCHEMA, 'candidate_private_generation_schema')
    validate_producer(private['producer'], report['run_id'], report['run_attempt'])
    require(private['producer'] == report['producer'], 'candidate_authenticated_producer')
    embedded = private['plan']
    require(isinstance(embedded, dict) and isinstance(embedded.get('source_text'), str), 'candidate_native_plan')
    frozen.validate_plan(embedded, embedded['source_text'].encode('utf-8'))
    frozen.require_renderable(embedded)
    require(plan is None or plan == embedded, 'candidate_embedded_plan_changed')
    plan = embedded
    expected_binding = make_binding(plan)
    if historical_delivery:
        expected_binding['execution_recipe_sha256'] = report['binding']['execution_recipe_sha256']
    validate_binding(expected_binding, historical_delivery=historical_delivery)
    require(report['binding'] == expected_binding, 'candidate_expected_binding')
    generation = private['generation']
    _check_generation(generation, plan, report, plain, frozen)
    if expected is not None:
        require(all(generation.get(k) == expected[k] for k in
                    ('lesson_id', 'script_sha256', 'wav_sha256', 'mp3_sha256', 'source_revision_id'))
                and plan['normalization_review'] == expected['normalization_review'],
                'candidate_external_audio_or_review')
    if destination is not None:
        destination = Path(destination).absolute()
        require(not any(p.is_symlink() for p in (destination, *destination.parents))
                and (not destination.exists() or destination.is_dir() and not any(destination.iterdir())),
                'candidate_destination_not_empty_or_symlink')
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(prefix='.park-candidate-', dir=destination.parent) as temporary:
            temporary = Path(temporary)
            for name, raw in (('audio.wav', plain['wav']), ('audio.mp3', plain['mp3']), ('manifest.json', enc(generation))):
                atomic(temporary / name, raw)
            # Rename a fully verified directory; never overwrite existing files.
            os.rename(temporary, destination)
    return generation
