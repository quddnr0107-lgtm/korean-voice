"""Offline Park Sojeong adapter. Parent owns the grant; child binds one real job.

Only the frozen producer performs synthesis. Source and media keys enter the
existing protected offline namespace; transport is a separate keyless step.
"""
from __future__ import annotations

import argparse
import base64
import copy
import ctypes
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import zlib

import lecture_crypto as crypto
import runtime as legacy
import park_sojeong_checkpoint as checkpoints
import park_sojeong_contract as contract

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
AUTHORITY = 'parent_verified_grant_child_bound_request'
require = contract.require
MAX_UNIT_CHUNKS = 4
UNIT_CHECKPOINT_SECONDS = 15 * 60


def source_bytes(lesson, campaign, source_key, expected_sha, root=ROOT):
    """Authenticate the existing bank without its old pronunciation overlays."""
    row = next(row for row in campaign['inputs'] if row['id'] == lesson)
    root = Path(root)
    sealed = contract.read(root / row['source_directory'] / 'inputs' / row['file'])
    cipher = base64.b64decode(sealed['cipher_b64'], validate=True)
    require(contract.sha(cipher) == row['cipher_sha256'], 'source_cipher_pin')
    compressed = crypto.open_input(source_key, contract.read(HERE / 'receiver-public.json'),
        contract.read(HERE / 'receiver-wrapped.json'), sealed['record'], cipher, lesson)
    inflater = zlib.decompressobj()
    raw = inflater.decompress(compressed, 16 * 1024 * 1024 + 1)
    require(len(raw) <= 16 * 1024 * 1024 and inflater.eof and not inflater.unused_data
            and not inflater.unconsumed_tail, 'source_expansion')
    payload = contract.parse(raw)
    require(isinstance(payload, dict) and set(payload) == {'version', 'course', 'source_sha256', 'lesson', 'recipe'}
            and payload['version'] == 'integrated-lecture-input/v1'
            and crypto.namespace_for(lesson) == 'integrated-lectures/v1/' + payload['course']
            and payload['lesson']['id'] == lesson
            and payload['recipe'] == contract.read(root / row['source_directory'] / 'recipe.json'), 'source_payload_scope')
    chunks, cursor = payload['lesson']['chunks'], 0
    require(isinstance(chunks, list) and chunks, 'source_chunks')
    for index, chunk in enumerate(chunks):
        require(isinstance(chunk, dict) and type(chunk.get('index')) is int and chunk['index'] == index
                and isinstance(chunk.get('text'), str) and chunk.get('start_cp') == cursor
                and chunk.get('end_cp') == cursor + len(chunk['text'])
                and contract.sha(chunk['text'].encode('utf-8')) == chunk.get('sha256'), 'source_chunk_coverage')
        cursor = chunk['end_cp']
    source = ''.join(chunk['text'] for chunk in chunks).encode('utf-8')
    require(contract.sha(source) == payload['lesson']['source_sha256'], 'source_plain_pin')
    # No strip(), newline repair, old audio relabel, or corrected-script fallback.
    require(contract.sha(source) == expected_sha, 'current_granted_script_not_in_source_bank')
    return source


def native_plan(source, request):
    frozen = contract.voice()
    plan = frozen.make_plan(source, request['lesson_id'], review=request.get('normalization_review'))
    frozen.require_renderable(plan)
    return plan


def public_plan(args):
    recipe, campaign, request = contract.configuration()
    gate = contract.validate_gate_report(contract.read(args.gate_report), request)
    source_key, _ = legacy.protected_keys(profile='park_sojeong')
    source = source_bytes(request['lesson_id'], campaign, source_key, request['expected_script_sha256'])
    plan = native_plan(source, request)
    public = {'schema': 'park-sojeong-public-plan/v1', 'lesson_id': request['lesson_id'],
              'course': request['lesson_id'][:2], 'request_sha256': contract.identity(request),
              'binding': checkpoints.make_binding(plan), 'total_chunks': len(plan['chunks']),
              'launch_gate': gate, 'authority_mode': AUTHORITY, 'child_live_grant_verification': False,
              'quality_approval': False, 'activation': False}
    contract.atomic(args.output, contract.enc(public))
    return {'status': 'source_and_frozen_plan_bound', 'lesson_id': request['lesson_id'],
            'script_sha256': plan['script_sha256'], 'total_chunks': len(plan['chunks']),
            'request_sha256': public['request_sha256'], 'child_live_grant_verification': False}


def rebuild(args, media=True):
    recipe, campaign, request = contract.configuration()
    public = contract.read(args.plan)
    expected_fields = {'schema', 'lesson_id', 'course', 'request_sha256', 'binding', 'total_chunks',
                       'launch_gate', 'authority_mode', 'child_live_grant_verification', 'quality_approval', 'activation'}
    require(isinstance(public, dict) and set(public) == expected_fields
            and public['schema'] == 'park-sojeong-public-plan/v1'
            and public['request_sha256'] == contract.identity(request)
            and public['lesson_id'] == args.lesson_id == request['lesson_id']
            and public['course'] == request['lesson_id'][:2]
            and public['authority_mode'] == AUTHORITY and public['child_live_grant_verification'] is False
            and public['quality_approval'] is False and public['activation'] is False, 'public_plan_scope')
    contract.validate_gate_report(public['launch_gate'], request)
    checkpoints.validate_binding(public['binding'])
    source_key, media_key = legacy.protected_keys(media=media, profile='park_sojeong')
    source = source_bytes(request['lesson_id'], campaign, source_key, request['expected_script_sha256'])
    plan = native_plan(source, request)
    require(public['binding'] == checkpoints.make_binding(plan)
            and type(public['total_chunks']) is int and public['total_chunks'] == len(plan['chunks']), 'public_plan_changed')
    return recipe, request, public, source, plan, media_key


def checkpoint_paths(directory, lesson):
    directory = Path(directory)
    if not directory.exists():
        return []
    require(directory.is_dir() and not directory.is_symlink(), 'checkpoint_directory')
    paths = sorted(directory.iterdir())
    require(all(path.is_file() and not path.is_symlink()
                and re.fullmatch(re.escape(lesson) + r'-r[1-9][0-9]{0,19}-a[1-9][0-9]{0,9}'
                                 r'(?:-s[a-f0-9]{64})?\.park-checkpoints\.zip', path.name)
                for path in paths), 'checkpoint_input_scope')
    return paths


def coverage(state, plan):
    require(not state or not state.get('failed_chunk'), 'previous_chunk_failure_requires_review')
    done = len(state['completed_chunks']) if state else 0
    return {'completed_chunks': done, 'total_chunks': len(plan['chunks']), 'complete': done == len(plan['chunks'])}


def github_output(path, values):
    require(path is not None, 'github_output_missing')
    path = Path(path)
    require(not path.is_symlink(), 'github_output_symlink')
    with path.open('a', encoding='ascii') as stream:
        for key, value in values.items():
            require(key in ('needs_synthesis', 'complete', 'continue_render') and type(value) is bool,
                    'github_output_scope')
            stream.write(key + '=' + str(value).lower() + '\n')


def probe(args):
    _, request, _, _, plan, key = rebuild(args)
    with tempfile.TemporaryDirectory(prefix='park-probe-') as temporary:
        state = checkpoints.restore(checkpoint_paths(args.resume_dir, request['lesson_id']), key, plan, Path(temporary) / 'voice')
        counts = coverage(state, plan)
    report = {'status': 'authenticated_checkpoint_coverage', 'lesson_id': request['lesson_id'], **counts,
              'needs_synthesis': not counts['complete'], 'quality_approval': False, 'activation': False}
    contract.atomic(args.output, contract.enc(report))
    github_output(args.github_output, {'complete': counts['complete'], 'needs_synthesis': not counts['complete']})
    return report


def available_memory():
    available = next(int(line.split()[1]) * 1024 for line in Path('/proc/meminfo').read_text().splitlines()
                     if line.startswith('MemAvailable:'))
    limit, used = Path('/sys/fs/cgroup/memory.max'), Path('/sys/fs/cgroup/memory.current')
    if limit.is_file() and used.is_file():
        maximum = limit.read_text().strip()
        if maximum != 'max':
            available = min(available, max(0, int(maximum) - int(used.read_text())))
    return available


def preflight(args):
    contract.require_keyless()
    recipe, _, _ = contract.configuration()
    # Keep the existing offline namespace proof; this operation never reads keys.
    legacy.validate_snapshot(os.getuid(), os.getuid(), socket.if_nameindex(), Path('/proc/net/route').read_text(),
        os.readlink('/proc/self/ns/net'), os.environ.get('BORA_HOST_NETNS', ''), Path('/proc/net/ipv6_route').read_text())
    require(os.getuid() != 0 and os.getuid() == os.geteuid(), 'unprivileged_namespace')
    memory = available_memory()
    require(memory >= recipe['minimum_available_memory_bytes'], 'insufficient_model_memory')
    verified = contract.voice().verify_model(Path(os.environ['BORA_MODEL']))
    report = {'schema': 'park-sojeong-model-preflight/v1', 'model_verification': verified,
              'available_memory_bytes': memory, 'minimum_available_memory_bytes': recipe['minimum_available_memory_bytes'],
              'synthesis_performed': False, 'quality_approval': False}
    contract.atomic(args.output, contract.enc(report))
    return report


def execution_evidence(directory):
    """Private evidence only; it is included inside the encrypted state envelope."""
    directory = Path(directory)
    result = {'schema': 'park-sojeong-local-execution/v1', **contract.context()}
    for kind in ('start', 'exec', 'terminal'):
        path = directory / ('producer.process-' + kind + '.json')
        if path.is_file():
            result[kind] = contract.read(path, cap=2 * 1024 * 1024)
    return result


class CheckpointCapture:
    """Seal each newly committed prefix before the next producer observation."""
    def __init__(self, directory, destination, key, plan, baseline_count, actual, process_dir):
        self.directory, self.destination = Path(directory), Path(destination)
        self.key, self.plan, self.binding = key, plan, checkpoints.make_binding(plan)
        self.baseline_count, self.actual, self.process_dir = baseline_count, actual, Path(process_dir)
        self.records, self.last_hash, self.last_state = {}, None, None
        self.last_progress = time.monotonic()

    def capture(self):
        path = self.directory / 'checkpoint.json'
        if not path.is_file():
            return None
        state = contract.read(path)
        evidence = execution_evidence(self.process_dir)
        state = copy.deepcopy(state)
        state['park_adapter_execution'] = evidence
        fingerprint = contract.identity(state)
        if fingerprint == self.last_hash:
            return self.last_state
        frozen = contract.voice()
        rows = frozen.verify_checkpoint(state, self.plan, self.directory)
        if self.last_state:
            previous = self.last_state['completed_chunks']
            require(rows[:len(previous)] == previous and len(rows) >= len(previous), 'producer_committed_prefix_changed')
            require(not self.last_state.get('failed_chunk') or state.get('failed_chunk') == self.last_state['failed_chunk'],
                    'producer_cleared_failure')
        for row in rows[self.baseline_count:]:
            name = f"chunk-{row['index']:05d}.sealed.json"
            if name not in self.records:
                raw = (self.directory / row['wav_file']).read_bytes()
                envelope = checkpoints.seal_checkpoint(self.key, self.binding, 'chunk', row['index'], row, raw)
                self.records[name] = contract.enc(envelope)
        envelope = checkpoints.seal_checkpoint(self.key, self.binding, 'state', len(rows), state)
        self.records['state-' + envelope['plain_sha256'] + '.sealed.json'] = contract.enc(envelope)
        checkpoints.write_bundle(self.destination, self.binding, self.actual['run_id'], self.actual['run_attempt'],
                                 self.records, len(rows), len(self.plan['chunks']))
        if self.last_state is None or len(rows) > len(self.last_state['completed_chunks']):
            self.last_progress = time.monotonic()
        self.last_hash, self.last_state = fingerprint, state
        return state


def remaining_budget(recipe, public, now_epoch=None, render_started_epoch=None):
    now_epoch = time.time() if now_epoch is None else now_epoch
    span = (recipe['soft_limit_seconds'] if render_started_epoch is None else
            render_started_epoch + recipe['soft_limit_seconds'] - now_epoch)
    return min(span, public['launch_gate']['gate_started_epoch'] + 300 * 60 - now_epoch)


def render_session(path, request, public, actual):
    """One immutable clock for all units of this same registered Actions job."""
    path = Path(path)
    require(not any(p.is_symlink() for p in (path, *path.parents)), 'render_session_symlink')
    now = int(time.time())
    expected = {'schema': 'park-sojeong-render-session/v1', **actual,
                'request_sha256': contract.identity(request),
                'owner_binding_sha256': request['owner_binding_sha256'],
                'launch_gate_sha256': contract.identity(public['launch_gate'])}
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        value = {**expected, 'render_started_epoch': now}
        # An existing clock is never reset by a later unit, retry or collision.
        try:
            with path.open('xb') as stream:
                os.chmod(path, 0o600)
                stream.write(contract.enc(value))
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            pass
    session = contract.read(path, cap=65536)
    require(set(session) == set(expected) | {'render_started_epoch'}
            and all(session.get(key) == value for key, value in expected.items()), 'render_session_identity')
    started = session['render_started_epoch']
    require(type(started) is int and public['launch_gate']['gate_started_epoch'] <= started <= now,
            'render_session_time')
    return started


def supervisor_exec(parent_pid, command):
    """No child can outlive a vanished adapter without receiving SIGTERM."""
    libc = ctypes.CDLL(None, use_errno=True)
    require(libc.prctl(1, signal.SIGTERM, 0, 0, 0) == 0, 'supervisor_parent_death_signal_failed')
    if os.getppid() != parent_pid:
        return 125
    os.execvpe(command[0], command, os.environ.copy())


def stop_supervisor(process, process_dir):
    if process.poll() is not None:
        return
    process.send_signal(signal.SIGTERM)
    try:
        process.wait(timeout=45)
    except subprocess.TimeoutExpired:
        # A fallback may target only the observed, still matching owned PGID.
        start = contract.read(Path(process_dir) / 'producer.process-start.json')
        pid = start['pid']
        stat = Path(f'/proc/{pid}/stat')
        if stat.is_file():
            raw = stat.read_text()
            fields = raw[raw.rfind(')') + 2:].split()
            require(Path('/proc/sys/kernel/random/boot_id').read_text().strip() == start['boot_id']
                    and int(fields[19]) == start['proc_start_ticks']
                    and int(fields[2]) == pid == start['process_group'], 'owned_process_identity_changed')
            os.killpg(pid, signal.SIGKILL)
        process.wait(timeout=10)


def run_producer(source, plan, directory, work, capture, recipe, public, *, limit_chunks=None,
                 render_started_epoch=None):
    budget = remaining_budget(recipe, public, render_started_epoch=render_started_epoch)
    require(budget > 60, 'job_budget_exhausted_before_synthesis')
    require(limit_chunks is None or (type(limit_chunks) is int and 1 <= limit_chunks <= MAX_UNIT_CHUNKS),
            'render_unit_bounds')
    contract.atomic(work / 'source.txt', source)
    contract.voice().atomic_json(work / 'plan.json', plan)
    process_dir = capture.process_dir
    process_dir.mkdir(mode=0o700)
    frozen = HERE / 'park_sojeong_voice'
    command = [sys.executable, str(frozen / 'process_supervisor.py'), '--record-dir', str(process_dir), '--label', 'producer', '--',
               sys.executable, str(frozen / 'synthesize_park_sojeong.py'), 'render', '--source', str(work / 'source.txt'),
               '--plan', str(work / 'plan.json'), '--model-dir', os.environ['BORA_MODEL'], '--output-dir', str(directory)]
    if limit_chunks is not None:
        command += ['--limit-chunks', str(limit_chunks)]
    stopped, process, gate_opened = [], None, False
    old_handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    for sig in old_handlers:
        signal.signal(sig, lambda signum, frame: stopped.append(signum))
    deadline = time.monotonic() + budget
    checkpoint_deadline = time.monotonic() + UNIT_CHECKPOINT_SECONDS
    reason = None
    try:
        # No source/media key or token is inherited by the producer process.
        require(not any(os.environ.get(name) for name in ('ADMIN_LAW_PREMIUM_SOURCE_KEY_B64',
                    'ADMIN_LAW_PREMIUM_MEDIA_KEY_B64', 'GITHUB_TOKEN', 'GH_TOKEN')), 'producer_environment_has_credentials')
        with (work / 'supervisor-events.log').open('wb') as events:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '_supervisor', str(os.getpid()), *command],
                                       stdout=events, stderr=subprocess.STDOUT)
            while process.poll() is None:
                start_path = process_dir / 'producer.process-start.json'
                if not gate_opened and start_path.is_file():
                    start = contract.read(start_path)
                    require(start['command'] == command[command.index('--') + 1:]
                            and start['supervisor_pid'] == process.pid
                            and Path(start['gate_path']) == process_dir / 'producer.gate.json', 'local_process_gate_changed')
                    # The outer actual Actions run was registered and acknowledged before keys.
                    contract.atomic(start['gate_path'], contract.enc(start['gate_request']))
                    gate_opened = True
                state = capture.capture()
                if stopped:
                    reason = 'parent_or_runner_cancelled'
                elif time.monotonic() >= deadline:
                    reason = 'soft_job_deadline'
                elif time.monotonic() - capture.last_progress > recipe['chunk_timeout_seconds']:
                    reason = 'chunk_progress_timeout'
                elif (limit_chunks is not None and time.monotonic() >= checkpoint_deadline
                      and state is not None and len(state['completed_chunks']) > capture.baseline_count):
                    # A completed prefix becomes durable between offline units.
                    # An in-flight chunk may be discarded, never marked passed.
                    reason = 'checkpoint_interval'
                if reason:
                    stop_supervisor(process, process_dir)
                    break
                time.sleep(1)
    finally:
        try:
            if process is not None:
                stop_supervisor(process, process_dir)
            capture.capture()
        finally:
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)
    require(process is not None, 'producer_not_started')
    terminal = contract.read(process_dir / 'producer.process-terminal.json')
    require(terminal.get('process_wait_returned') is True
            and terminal.get('all_owned_group_processes_terminal') is True, 'owned_process_terminal_unconfirmed')
    require(gate_opened and terminal.get('actual_command_exec_record_present') is True, 'producer_never_executed')
    return process.returncode, reason, terminal


def render(args):
    recipe, request, public, source, plan, key = rebuild(args)
    output = Path(args.output)
    require(not output.exists() or (output.is_dir() and not any(output.iterdir())), 'new_cipher_directory_not_empty')
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    actual = contract.context()
    limit_chunks = getattr(args, 'limit_chunks', None)
    session_path = getattr(args, 'session', None)
    require((limit_chunks is None) == (session_path is None), 'bounded_render_requires_session')
    require(limit_chunks is None or (type(limit_chunks) is int and 1 <= limit_chunks <= MAX_UNIT_CHUNKS),
            'render_unit_bounds')
    resume_paths = checkpoint_paths(args.resume_dir, request['lesson_id'])
    if session_path is not None and not Path(session_path).exists():
        current_prefix = f"{request['lesson_id']}-r{actual['run_id']}-a{actual['run_attempt']}"
        require(not any(path.name.startswith(current_prefix + '-s')
                        or path.name == current_prefix + '.park-checkpoints.zip' for path in resume_paths),
                'render_session_missing_after_progress')
    started = render_session(session_path, request, public, actual) if session_path is not None else None
    name = f"{request['lesson_id']}-r{actual['run_id']}-a{actual['run_attempt']}.park-checkpoints.zip"
    with tempfile.TemporaryDirectory(prefix='park-render-') as temporary:
        work, directory = Path(temporary), Path(temporary) / 'voice'
        state = checkpoints.restore(resume_paths, key, plan, directory)
        counts = coverage(state, plan)
        require(not counts['complete'], 'complete_checkpoint_requires_assembly_only')
        baseline = counts['completed_chunks']
        if limit_chunks is not None and remaining_budget(recipe, public, render_started_epoch=started) <= 60:
            github_output(args.github_output, {'complete': False, 'continue_render': False})
            return {'status': 'checkpointed_partial', 'lesson_id': request['lesson_id'], **counts,
                    'stop_reason': 'soft_job_deadline_before_unit', 'synthesis_started': False,
                    'quality_approval': False, 'activation': False}
        capture = CheckpointCapture(directory, output / name, key, plan, counts['completed_chunks'], actual, work / 'process')
        try:
            code, reason, terminal = run_producer(source, plan, directory, work, capture, recipe, public,
                                                 limit_chunks=limit_chunks, render_started_epoch=started)
        finally:
            # This runs after the supervisor's owned-process cleanup, including
            # failure/cancellation. Each unit retains a distinct immutable name.
            if limit_chunks is not None and (output / name).is_file():
                checkpoints.freeze_bundle(output / name)
        counts = coverage(capture.last_state, plan)
        if limit_chunks is not None:
            require(baseline <= counts['completed_chunks'] <= baseline + limit_chunks, 'bounded_chunk_count_exceeded')
        success = code == 0 and reason is None
        partial = reason in ('soft_job_deadline', 'checkpoint_interval')
        require(not success or counts['completed_chunks'] > baseline, 'producer_made_no_progress')
        keep_going = (limit_chunks is not None and not counts['complete']
                      and (success or reason == 'checkpoint_interval')
                      and remaining_budget(recipe, public, render_started_epoch=started) > 60)
        report = {'status': 'candidate_chunks_complete' if success and counts['complete'] else
                  'checkpointed_unit' if keep_going else 'checkpointed_partial' if partial else
                  'checkpointed_unit' if success else 'producer_failed_or_cancelled',
                  'lesson_id': request['lesson_id'], **counts, 'process_exit_code': terminal['exit_code'],
                  'supervisor_exit_code': code, 'stop_reason': reason, 'quality_approval': False, 'activation': False}
        github_output(args.github_output, {'complete': counts['complete'] and (success or partial),
                                          'continue_render': keep_going})
        require(success or partial, 'producer_failed_or_cancelled')
        return report


def assemble(args):
    _, request, _, _, plan, key = rebuild(args)
    paths = checkpoint_paths(args.resume_dir, request['lesson_id']) + checkpoint_paths(args.new_checkpoint_dir, request['lesson_id'])
    output = Path(args.output)
    require(not output.exists() or (output.is_dir() and not any(output.iterdir())), 'candidate_directory_not_empty')
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    actual = contract.context()
    with tempfile.TemporaryDirectory(prefix='park-assemble-') as temporary:
        directory = Path(temporary) / 'voice'
        state = checkpoints.restore(paths, key, plan, directory)
        require(coverage(state, plan)['complete'], 'incomplete_lecture')
        frozen = contract.voice()
        frozen.assemble(directory, plan, state)
        generation = frozen.verify_final(directory, plan)
        target = output / f"{request['lesson_id']}-r{actual['run_id']}-a{actual['run_attempt']}.park-candidate.zip"
        producer = {**actual, 'request_sha256': contract.identity(request),
                    'worker_key': request['worker_key'], 'owner_binding_sha256': request['owner_binding_sha256']}
        report = checkpoints.seal_candidate(target, key, checkpoints.make_binding(plan), actual['run_id'],
                                             actual['run_attempt'], generation, directory, producer=producer)
        # Keyless transport proves ciphertext integrity only. This protected readback
        # proves the encrypted identity and actual decoded plaintext hashes agree.
        checkpoints.open_candidate(target, key, plan)
    return {'status': 'encrypted_candidate_pending_review', 'lesson_id': request['lesson_id'],
            'source_revision_id': report['manifest']['source_revision_id'], 'candidate_sha256': contract.sha(target.read_bytes()),
            'quality_approval': False, 'activation': False}


def main():
    if len(sys.argv) >= 5 and sys.argv[1] == '_supervisor':
        return supervisor_exec(int(sys.argv[2]), sys.argv[3:])
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    plan = commands.add_parser('plan')
    plan.add_argument('--gate-report', type=Path, required=True)
    plan.add_argument('--output', type=Path, required=True)
    flight = commands.add_parser('preflight')
    flight.add_argument('--output', type=Path, required=True)
    for name in ('probe', 'render', 'assemble'):
        sub = commands.add_parser(name)
        sub.add_argument('--lesson-id', required=True)
        sub.add_argument('--plan', type=Path, required=True)
        sub.add_argument('--resume-dir', type=Path, required=True)
        sub.add_argument('--output', type=Path, required=True)
        if name in ('probe', 'render'):
            sub.add_argument('--github-output', type=Path, required=True)
            if name == 'render':
                sub.add_argument('--limit-chunks', type=int, choices=range(1, MAX_UNIT_CHUNKS + 1))
                sub.add_argument('--session', type=Path)
        else:
            sub.add_argument('--new-checkpoint-dir', type=Path, required=True)
    args = parser.parse_args()
    try:
        result = {'plan': public_plan, 'probe': probe, 'preflight': preflight, 'render': render, 'assemble': assemble}[args.operation](args)
        print(json.dumps(result, ensure_ascii=True, sort_keys=True), flush=True)
    except Exception as exc:
        code = getattr(exc, 'code', None) or (str(exc) if isinstance(exc, ValueError) else '')
        code = code if isinstance(code, str) and re.fullmatch('[a-z][a-z0-9_]{0,127}', code) else 'park_offline_stage_failed'
        print(json.dumps({'status': 'blocked', 'code': code, 'error_type': type(exc).__name__,
                          'quality_approval': False, 'activation': False}), flush=True)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
