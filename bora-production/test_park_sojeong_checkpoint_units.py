"""Bounded recovery with real AES/PCM and a fake producer/backend, never speech."""
import argparse
from collections import Counter
import copy
import os
from pathlib import Path
import shutil
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

import park_sojeong_checkpoint as checkpoint
import park_sojeong_contract as contract
import park_sojeong_runtime as runtime
import park_sojeong_transport as transport
from test_park_sojeong_runtime import ACTUAL, ENV, gate_report, request
from test_park_sojeong_transport import FakeBackend


class BoundedCheckpointTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = ('문장입니다.\n' * 9).encode('utf-8')
        self.req = request()
        self.req['expected_script_sha256'] = contract.sha(self.source)
        self.frozen = contract.voice()
        self.plan = runtime.native_plan(self.source, self.req)
        self.assertEqual(len(self.plan['chunks']), 9)
        self.recipe = contract.configuration(request=self.req)[0]
        self.public = {'launch_gate': gate_report(self.req)}
        self.key = bytes(range(32))  # Synthetic test key only.
        self.generated = []
        self.backend = FakeBackend()
        self.args = argparse.Namespace(output=self.root/'cipher', resume_dir=self.root/'resume',
            github_output=self.root/'outputs', limit_chunks=4, session=self.root/'session.json')
        for guard in (patch.dict(os.environ, ENV, clear=True),
                      patch.object(runtime, 'rebuild', return_value=(self.recipe, self.req,
                                   self.public, self.source, self.plan, self.key))):
            guard.start()
            self.addCleanup(guard.stop)

    def fake_producer(self, source, plan, directory, work, capture, recipe, public, *,
                      limit_chunks=None, render_started_epoch=None):
        """Commit deterministic tiny PCM as the frozen producer's existing API does."""
        self.assertEqual(source, self.source)
        self.assertEqual(limit_chunks, 4)
        self.assertEqual(render_started_epoch,
                         contract.read(self.args.session)['render_started_epoch'])
        directory.mkdir(parents=True, exist_ok=True)
        state_path = directory/'checkpoint.json'
        if state_path.exists():
            state = contract.read(state_path)
        else:
            self.frozen.atomic_json(directory/'plan.json', plan)
            state = dict(schema=self.frozen.CHECKPOINT_SCHEMA, identity=self.frozen.identity(plan),
                         completed_chunks=[], status='partial', model_verification={'synthetic_fixture': True})
            self.frozen.atomic_json(state_path, state)
        capture.capture()
        begin = len(state['completed_chunks'])
        for chunk in plan['chunks'][begin:begin+limit_chunks]:
            index = chunk['index']
            self.generated.append(index)
            wave = (0.1*np.sin(np.arange(1920)*((index+1)*0.05))).astype(np.float32)
            row = self.frozen.save_chunk(directory, chunk, wave, 24000,
                                         self.frozen.check_eos([42, 2150], 900))
            state['completed_chunks'].append(row)
            self.frozen.atomic_json(state_path, state)
            capture.capture()
        return 0, None, {'exit_code': 0, 'synthetic_fixture': True}

    def render(self):
        with patch.object(runtime, 'run_producer', side_effect=self.fake_producer):
            return runtime.render(self.args)

    def upload(self):
        return transport.upload_and_resume(self.args.output, 'DR', 'DR-025',
                                            self.args.resume_dir, self.backend)

    def recover_only_from_remote(self):
        if self.args.resume_dir.exists():
            shutil.rmtree(self.args.resume_dir)
        return transport.download_lesson('DR-025', self.args.resume_dir, 'DR', self.backend)

    def test_three_units_cold_resume_real_ciphertext_and_never_repeat_committed_chunks(self):
        reports, names = [], []
        session_bytes = None
        for expected in (4, 8, 9):
            reports.append(self.render())
            files = list(self.args.output.iterdir())
            self.assertEqual(len(files), 1)
            names.append(files[0].name)
            public = checkpoint.validate_bundle(files[0], 'DR')
            self.assertEqual((public['run_id'], public['run_attempt']), ('12345', '1'))
            self.assertEqual(public['completed_chunks'], expected)
            self.assertFalse(public['quality_approval'])
            self.assertFalse(public['activation'])
            self.assertNotIn(self.source, files[0].read_bytes())
            current_session = self.args.session.read_bytes()
            if session_bytes is not None:
                self.assertEqual(current_session, session_bytes)
            session_bytes = current_session
            self.assertEqual(self.upload()['uploaded'], 1)
            self.assertEqual(list(self.args.output.iterdir()), [])
            # All native render workspaces are already gone. Also discard every
            # local encrypted prefix: the next unit depends only on remote bytes.
            self.assertEqual(self.recover_only_from_remote()['downloaded'], len(names))
        self.assertEqual(len(set(names)), 3)
        self.assertEqual(self.generated, list(range(9)))
        self.assertEqual([report['complete'] for report in reports], [False, False, True])
        self.assertEqual(self.args.github_output.read_text().splitlines(),
                         ['complete=false', 'continue_render=true', 'complete=false',
                          'continue_render=true', 'complete=true', 'continue_render=false'])
        state = checkpoint.restore(runtime.checkpoint_paths(self.args.resume_dir, 'DR-025'),
                                   self.key, self.plan, self.root/'restored')
        self.assertEqual(len(state['completed_chunks']), 9)
        for row in state['completed_chunks']:
            self.assertEqual(contract.sha((self.root/'restored'/row['wav_file']).read_bytes()), row['wav_sha256'])
        self.assertEqual(sum(event[0] == 'upload' for event in self.backend.events), 3)
        probe = argparse.Namespace(resume_dir=self.args.resume_dir, output=self.root/'probe.json',
                                   github_output=self.root/'probe-outputs')
        with patch.object(runtime, 'run_producer') as producer:
            self.assertTrue(runtime.probe(probe)['complete'])
        producer.assert_not_called()

    def test_loss_before_current_upload_repeats_only_uncommitted_unit(self):
        self.render(); self.upload()
        self.render(); self.upload()
        self.render()  # The last chunk has not reached remote storage.
        shutil.rmtree(self.args.output)
        self.recover_only_from_remote()
        self.render(); self.upload()
        self.assertEqual(Counter(self.generated), Counter({**{n: 1 for n in range(8)}, 8: 2}))
        self.assertEqual(len(self.backend.data), 3)

    def test_failed_remote_readback_blocks_reuse_and_identical_retry_recovers(self):
        self.render()
        outbox = next(self.args.output.iterdir())
        raw = outbox.read_bytes()

        def corrupt_download(asset, destination):
            data = self.backend.data[asset['id']]
            Path(destination).write_bytes(data[:-1] + bytes([data[-1] ^ 1]))

        with patch.object(self.backend, 'download', side_effect=corrupt_download), self.assertRaises(ValueError):
            self.upload()
        self.assertEqual(outbox.read_bytes(), raw)
        self.assertFalse(self.args.resume_dir.exists())
        with patch.object(runtime, 'run_producer') as producer, \
                self.assertRaisesRegex(ValueError, 'new_cipher_directory_not_empty'):
            runtime.render(self.args)
        producer.assert_not_called()
        result = self.upload()
        self.assertEqual((result['uploaded'], result['skipped']), (0, 1))
        self.assertEqual(sum(event[0] == 'upload' for event in self.backend.events), 1)
        self.assertEqual((self.args.resume_dir/outbox.name).read_bytes(), raw)
        self.assertFalse(outbox.exists())

    def test_snapshot_digest_tamper_is_refused_before_network(self):
        self.render()
        path = next(self.args.output.iterdir())
        data = path.read_bytes()
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, 'checkpoint_snapshot_digest'):
            self.upload()
        self.assertEqual(self.backend.events, [])
        self.assertTrue(path.exists())

    def test_same_source_replacement_during_upload_is_not_deleted(self):
        self.render()
        path = next(self.args.output.iterdir())
        original = path.read_bytes()
        replacement = b'synthetic-changed-outbox'
        self.backend.after_release = lambda: path.write_bytes(replacement)
        with self.assertRaisesRegex(ValueError, 'upload_source_changed_before_resume'):
            self.upload()
        self.assertEqual(path.read_bytes(), replacement)
        self.assertEqual(next(iter(self.backend.data.values())), original)

    def test_upload_resume_refuses_other_lesson_or_overlapping_directories(self):
        self.render()
        for lesson, destination in [('DR-026', self.root/'elsewhere'),
                                    ('DR-025', self.args.output),
                                    ('DR-025', self.args.output/'nested')]:
            with self.subTest(lesson=lesson, destination=destination), self.assertRaises(ValueError):
                transport.upload_and_resume(self.args.output, 'DR', lesson, destination, self.backend)
        self.assertEqual(self.backend.events, [])

    def test_session_clock_never_resets_and_binds_actual_owner_run_and_gate(self):
        started = int(time.time())
        self.public['launch_gate']['gate_started_epoch'] = started - 100
        with patch.object(runtime.time, 'time', return_value=started):
            first = runtime.render_session(self.args.session, self.req, self.public, ACTUAL)
        original = self.args.session.read_bytes()
        with patch.object(runtime.time, 'time', return_value=started + 2000):
            self.assertEqual(runtime.render_session(self.args.session, self.req, self.public, ACTUAL), first)
            self.assertEqual(runtime.remaining_budget(self.recipe, self.public,
                             render_started_epoch=first), self.recipe['soft_limit_seconds'] - 2000)
        self.assertEqual(self.args.session.read_bytes(), original)
        changes = [(dict(self.req, owner_binding_sha256='f'*64), self.public, ACTUAL),
                   (self.req, self.public, dict(ACTUAL, run_id='12346')),
                   (self.req, self.public, dict(ACTUAL, run_attempt='2')),
                   (self.req, {'launch_gate': dict(self.public['launch_gate'], ack_git_blob_sha='e'*40)}, ACTUAL)]
        for req, public, actual in changes:
            with self.subTest(actual=actual), self.assertRaisesRegex(ValueError, 'render_session_identity'):
                runtime.render_session(self.args.session, req, public, actual)
        self.assertEqual(self.args.session.read_bytes(), original)

    def test_expired_shared_budget_skips_new_producer_without_extending_session(self):
        started = int(time.time())
        with patch.object(runtime.time, 'time', return_value=started):
            runtime.render_session(self.args.session, self.req, self.public, ACTUAL)
        with patch.object(runtime.time, 'time', return_value=started + 14401), \
                patch.object(runtime, 'run_producer') as producer:
            result = runtime.render(self.args)
        producer.assert_not_called()
        self.assertEqual(result['stop_reason'], 'soft_job_deadline_before_unit')
        self.assertFalse(result['synthesis_started'])
        self.assertFalse(result['complete'])
        self.assertEqual(self.args.github_output.read_text(), 'complete=false\ncontinue_render=false\n')

    def test_lost_clock_after_committed_progress_cannot_restart_the_budget(self):
        self.render(); self.upload()
        self.args.session.unlink()
        with patch.object(runtime, 'run_producer') as producer, \
                self.assertRaisesRegex(ValueError, 'render_session_missing_after_progress'):
            runtime.render(self.args)
        producer.assert_not_called()
        self.assertFalse(self.args.session.exists())

    def test_session_refuses_symlinks_or_future_clock(self):
        target = self.root/'real'; target.mkdir()
        link = self.root/'link'; link.symlink_to(target, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'render_session_symlink'):
            runtime.render_session(link/'session', self.req, self.public, ACTUAL)
        runtime.render_session(self.args.session, self.req, self.public, ACTUAL)
        value = contract.read(self.args.session)
        value['render_started_epoch'] = int(time.time()) + 100
        contract.atomic(self.args.session, contract.enc(value))
        with self.assertRaisesRegex(ValueError, 'render_session_time'):
            runtime.render_session(self.args.session, self.req, self.public, ACTUAL)

    def test_bounded_arguments_cannot_expand_or_disable_session(self):
        for limit, session in [(5, self.args.session), (0, self.args.session),
                               (True, self.args.session), (4, None), (None, self.args.session)]:
            args = copy.copy(self.args)
            args.limit_chunks, args.session = limit, session
            with self.subTest(limit=limit, session=session), patch.object(runtime, 'run_producer') as producer, \
                    self.assertRaises(ValueError):
                runtime.render(args)
            producer.assert_not_called()

    def test_supervisor_receives_chunk_bound_and_enforces_interval_stall_and_job_deadline(self):
        for elapsed, progress, reason in [(901, 1, 'checkpoint_interval'),
                                          (1201, 0, 'chunk_progress_timeout'),
                                          (14401, 1, 'soft_job_deadline')]:
            with self.subTest(reason=reason):
                work = self.root/reason
                work.mkdir()
                clock = [0]
                process = SimpleNamespace(pid=123456, returncode=None)
                process.poll = lambda: process.returncode
                capture = SimpleNamespace(process_dir=work/'process', baseline_count=4, last_progress=0,
                    capture=lambda: {'completed_chunks': [{}]*(4+progress)})
                observed = []

                def spawn(command, **kwargs):
                    observed.append(command)
                    actual_command = command[command.index('--')+1:]
                    contract.atomic(capture.process_dir/'producer.process-start.json', contract.enc({
                        'command': actual_command, 'supervisor_pid': process.pid,
                        'gate_path': str(capture.process_dir/'producer.gate.json'),
                        'gate_request': {'synthetic_fixture': True}}))
                    clock[0] = elapsed
                    return process

                def stop(owned, directory):
                    self.assertIs(owned, process)
                    process.returncode = 143
                    contract.atomic(directory/'producer.process-terminal.json', contract.enc({
                        'process_wait_returned': True, 'all_owned_group_processes_terminal': True,
                        'actual_command_exec_record_present': True, 'exit_code': 143,
                        'synthetic_fixture': True}))

                with patch.dict(os.environ, {'BORA_MODEL': 'SYNTHETIC_NO_MODEL_FILE_ACCESS'}), \
                        patch.object(runtime.time, 'monotonic', side_effect=lambda: clock[0]), \
                        patch.object(runtime.subprocess, 'Popen', side_effect=spawn), \
                        patch.object(runtime, 'stop_supervisor', side_effect=stop):
                    code, actual_reason, terminal = runtime.run_producer(self.source, self.plan,
                        work/'voice', work, capture, self.recipe, self.public, limit_chunks=4,
                        render_started_epoch=int(time.time()))
                self.assertEqual((code, actual_reason), (143, reason))
                self.assertEqual(observed[0][-2:], ['--limit-chunks', '4'])
                self.assertTrue(terminal['all_owned_group_processes_terminal'])
                self.assertTrue((capture.process_dir/'producer.gate.json').is_file())


if __name__ == '__main__':
    unittest.main()
