"""Synthetic contract/runtime tests. No model, network, real keys, or inference."""
import argparse
import base64
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch, Mock
import zlib

import park_sojeong_contract as c
import park_sojeong_runtime as r
import park_sojeong_checkpoint as k


SOURCE = '안녕하세요. 오늘은 법을 배웁니다.\n'.encode('utf-8')
ENV = {'GITHUB_REPOSITORY': c.REPO, 'GITHUB_REF': 'refs/heads/' + c.BRANCH,
       'GITHUB_EVENT_NAME': 'push', 'GITHUB_WORKFLOW_REF': c.REPO + '/.github/workflows/bora-fp32-production.yml@refs/heads/' + c.BRANCH,
       'GITHUB_RUN_ID': '12345', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': 'a' * 40}
ACTUAL = {'run_id': '12345', 'run_attempt': '1', 'request_commit': 'a' * 40}


def request():
    return {'schema': 'park-sojeong-request/v1', 'execution_profile': 'park_sojeong',
            'migration_id': c.MIGRATION, 'voice_profile_id': 'park-sojeong', 'voice_profile_commit': c.PROFILE_COMMIT,
            'recipe_sha256': c.RECIPE_SHA256, 'campaign_sha256': c.CAMPAIGN_SHA256,
            'request_id': 'synthetic-dr025-1', 'lesson_id': 'DR-025', 'expected_script_sha256': c.sha(SOURCE),
            'worker_key': 'W07', 'owner_binding_sha256': 'b' * 64}


def acknowledgement(req):
    return {'schema': 'park-sojeong-parent-launch-ack/v1', 'request_sha256': c.identity(req), **ACTUAL,
            'worker_key': req['worker_key'], 'owner_binding_sha256': req['owner_binding_sha256'],
            'status': 'job_registered', 'authority_mode': r.AUTHORITY, 'child_live_grant_verification': False,
            'registered_at': datetime.now(timezone.utc).isoformat(), 'registration_journal_sha256': 'c' * 64}


def gate_report(req):
    ack = acknowledgement(req)
    return {'schema': 'park-sojeong-launch-gate/v1', **ACTUAL, 'gate_started_epoch': int(time.time()),
            'request_sha256': c.identity(req), 'owner_binding_sha256': req['owner_binding_sha256'],
            'worker_key': req['worker_key'], 'ack_path': c.acknowledgement_path(req, ACTUAL),
            'ack_git_blob_sha': 'd' * 40, 'ack_sha256': c.sha(c.enc(ack)), 'acknowledgement': ack,
            'authority_mode': r.AUTHORITY, 'child_live_grant_verification': False}


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.env = patch.dict(os.environ, ENV, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_configuration_pins_frozen_files_and_original_bank(self):
        recipe, campaign, req = c.configuration(request=request())
        self.assertEqual(len(campaign['inputs']), 303)
        self.assertEqual(recipe['soft_limit_seconds'], 14400)
        self.assertEqual(req['worker_key'], 'W07')

    def test_exact_request_and_worker_scope(self):
        for key, wrong in [('worker_key', 'W02'), ('voice_profile_commit', 'f' * 40),
                           ('execution_profile', 'eager'), ('expected_script_sha256', 'x'),
                           ('lesson_id', 'DR-079'), ('recipe_sha256', 'a' * 64)]:
            value = request(); value[key] = wrong
            with self.subTest(key=key), self.assertRaises((ValueError, TypeError)):
                c.validate_request(value)
        value = request(); value['raw_lease_token'] = 'do-not-accept'
        with self.assertRaises(ValueError):
            c.validate_request(value)

    def test_ack_binds_actual_run_attempt_commit_and_owner(self):
        req = request()
        c.validate_acknowledgement(acknowledgement(req), req, ACTUAL)
        for key, wrong in [('run_id', '12346'), ('run_attempt', '2'), ('request_commit', 'f' * 40),
                           ('owner_binding_sha256', 'f' * 64), ('request_sha256', 'f' * 64),
                           ('child_live_grant_verification', True), ('status', 'pending')]:
            value = acknowledgement(req); value[key] = wrong
            with self.subTest(key=key), self.assertRaises(ValueError):
                c.validate_acknowledgement(value, req, ACTUAL)

    def test_gate_requires_actual_ack_and_records_observed_start_time(self):
        req = request(); ack = acknowledgement(req)
        with patch.object(c, 'configuration', return_value=({}, {}, req)):
            result = c.gate(self.directory / 'gate.json', fetch=lambda path: (ack, 'a' * 40, c.sha(c.enc(ack))))
        c.validate_gate_report(result, req)
        self.assertIs(result['child_live_grant_verification'], False)
        self.assertEqual(c.read(self.directory / 'gate.json'), result)

    def test_missing_ack_times_out_without_any_producer(self):
        with patch.object(c, 'configuration', return_value=({}, {}, request())), \
             patch.object(c.time, 'monotonic', side_effect=[0, 0, 0.001, 1]), \
             patch.object(c.time, 'sleep'), self.assertRaisesRegex(ValueError, 'ack_timeout_no_synthesis'):
            c.gate(self.directory / 'gate.json', timeout_seconds=0.01, fetch=lambda path: None)
        self.assertFalse((self.directory / 'gate.json').exists())

    def test_gate_refuses_key_bearing_environment(self):
        with patch.dict(os.environ, {'ADMIN_LAW_PREMIUM_SOURCE_KEY_B64': 'synthetic'}), self.assertRaisesRegex(ValueError, 'has_keys'):
            c.gate(self.directory / 'gate.json')

    def test_gate_report_scope_and_deadline(self):
        req = request(); c.validate_gate_report(gate_report(req), req)
        for key, wrong in [('gate_started_epoch', 1), ('gate_started_epoch', int(time.time()) + 100),
                           ('worker_key', 'W06'), ('child_live_grant_verification', True), ('ack_path', 'wrong')]:
            value = gate_report(req); value[key] = wrong
            with self.subTest(key=key), self.assertRaises(ValueError):
                c.validate_gate_report(value, req)
        value = gate_report(req); value['source_text'] = 'forbidden'
        with self.assertRaises(ValueError):
            c.validate_gate_report(value, req)

    def test_strict_json_rejects_duplicate_and_nonfinite(self):
        for raw in (b'{"a":1,"a":2}', b'{"n":NaN}', b'{"n":Infinity}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                c.parse(raw)


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        directory = self.root / 'lecture-premium'
        (directory / 'inputs').mkdir(parents=True)
        self.cipher = b'synthetic-authenticated-input'
        self.campaign = {'inputs': [{'id': 'DR-025', 'source_directory': 'lecture-premium',
                                    'file': 'DR-025.sealed.json', 'cipher_sha256': c.sha(self.cipher)}]}
        c.atomic(directory / 'inputs/DR-025.sealed.json', c.enc({'record': {}, 'cipher_b64': base64.b64encode(self.cipher).decode()}))
        c.atomic(directory / 'recipe.json', c.enc({'source_recipe': 'synthetic'}))
        text = SOURCE.decode()
        self.payload = {'version': 'integrated-lecture-input/v1', 'course': 'directive',
            'source_sha256': c.sha(SOURCE), 'recipe': {'source_recipe': 'synthetic'},
            'lesson': {'id': 'DR-025', 'source_sha256': c.sha(SOURCE),
            'chunks': [{'index': 0, 'start_cp': 0, 'end_cp': len(text), 'text': text, 'sha256': c.sha(SOURCE)}]}}

    def open(self, expected=None):
        with patch.object(r.crypto, 'open_input', return_value=zlib.compress(c.enc(self.payload))):
            return r.source_bytes('DR-025', self.campaign, b'not-a-real-key', expected or c.sha(SOURCE), root=self.root)

    def test_source_bytes_exact_including_final_newline(self):
        self.assertEqual(self.open(), SOURCE)

    def test_source_hash_mismatch_holds_without_padding_fallback(self):
        with self.assertRaisesRegex(ValueError, 'current_granted_script_not_in_source_bank'):
            self.open(c.sha(SOURCE.rstrip()))

    def test_source_chunk_hash_or_offsets_cannot_change(self):
        for key, bad in [('start_cp', 1), ('end_cp', 1), ('sha256', 'a' * 64)]:
            old = self.payload['lesson']['chunks'][0][key]
            self.payload['lesson']['chunks'][0][key] = bad
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'source_chunk_coverage'):
                self.open()
            self.payload['lesson']['chunks'][0][key] = old

    def test_source_cipher_pin_before_open_input(self):
        self.campaign['inputs'][0]['cipher_sha256'] = 'f' * 64
        with patch.object(r.crypto, 'open_input') as opened, self.assertRaisesRegex(ValueError, 'source_cipher_pin'):
            r.source_bytes('DR-025', self.campaign, b'synthetic', c.sha(SOURCE), root=self.root)
        opened.assert_not_called()

    def test_source_extra_compressed_stream_rejected(self):
        packed = zlib.compress(c.enc(self.payload)) + b'other-private-content'
        with patch.object(r.crypto, 'open_input', return_value=packed), self.assertRaisesRegex(ValueError, 'source_expansion'):
            r.source_bytes('DR-025', self.campaign, b'synthetic', c.sha(SOURCE), root=self.root)

    def test_unreviewed_normalization_is_blocked(self):
        found = False
        for text in ('NASA와 함께합니다.', 'ABC를 배웁니다.', '대한민국 3/7을 설명합니다.'):
            req = request(); source = text.encode(); req['expected_script_sha256'] = c.sha(source)
            plan = c.voice().make_plan(source, req['lesson_id'])
            if plan['unreviewed_flag_ids']:
                with self.assertRaises(Exception):
                    r.native_plan(source, req)
                found = True
                break
        self.assertTrue(found, 'synthetic source must exercise a real outstanding normalizer flag')


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.req = request()
        self.plan = r.native_plan(SOURCE, self.req)
        self.env = patch.dict(os.environ, ENV, clear=True)
        self.env.start(); self.addCleanup(self.env.stop)

    def test_public_plan_has_no_private_manuscript(self):
        gate = self.directory / 'gate.json'; output = self.directory / 'plan.json'
        c.atomic(gate, c.enc(gate_report(self.req)))
        with patch.object(c, 'configuration', return_value=({}, {}, self.req)), \
             patch.object(r.legacy, 'protected_keys', return_value=(b'synthetic', b'')), \
             patch.object(r, 'source_bytes', return_value=SOURCE):
            r.public_plan(argparse.Namespace(gate_report=gate, output=output))
        public = c.read(output)
        self.assertNotIn(SOURCE.decode().strip(), output.read_text())
        self.assertNotIn('source_text', output.read_text())
        self.assertEqual(public['binding'], k.make_binding(self.plan))
        self.assertFalse(public['child_live_grant_verification'])

    def test_wrong_public_request_blocked_before_key_access(self):
        path = self.directory / 'wrong.json'; c.atomic(path, c.enc({'schema': 'other'}))
        with patch.object(c, 'configuration', return_value=({}, {}, self.req)), \
             patch.object(r.legacy, 'protected_keys') as keys, self.assertRaisesRegex(ValueError, 'public_plan_scope'):
            r.rebuild(argparse.Namespace(plan=path, lesson_id='DR-025'))
        keys.assert_not_called()

    def test_probe_complete_bypasses_model_and_producer(self):
        args = argparse.Namespace(resume_dir=self.directory/'absent', output=self.directory/'probe.json',
                                  github_output=self.directory/'outputs')
        state = {'completed_chunks': [{} for _ in self.plan['chunks']]}
        with patch.object(r, 'rebuild', return_value=({}, self.req, {}, SOURCE, self.plan, b'synthetic')), \
             patch.object(k, 'restore', return_value=state), patch.object(r, 'run_producer') as producer:
            report = r.probe(args)
        self.assertTrue(report['complete']); self.assertFalse(report['needs_synthesis'])
        self.assertEqual(args.github_output.read_text(), 'complete=true\nneeds_synthesis=false\n')
        producer.assert_not_called()

    def test_failed_checkpoint_never_retries(self):
        with self.assertRaisesRegex(ValueError, 'previous_chunk_failure_requires_review'):
            r.coverage({'completed_chunks': [], 'failed_chunk': {'index': 0}}, self.plan)

    def test_partial_checkpoint_cannot_assemble(self):
        args = argparse.Namespace(resume_dir=self.directory/'old', new_checkpoint_dir=self.directory/'new',
                                  output=self.directory/'candidate')
        frozen = Mock()
        with patch.object(r, 'rebuild', return_value=({}, self.req, {}, SOURCE, self.plan, b'synthetic')), \
             patch.object(k, 'restore', return_value={'completed_chunks': []}), \
             patch.object(c, 'voice', return_value=frozen), self.assertRaisesRegex(ValueError, 'incomplete_lecture'):
            r.assemble(args)
        frozen.assemble.assert_not_called()

    def test_budget_limits_absolute_job_age_and_local_span(self):
        recipe = {'soft_limit_seconds': 14400}
        public = {'launch_gate': {'gate_started_epoch': 1000}}
        self.assertEqual(r.remaining_budget(recipe, public, now_epoch=1100), 14400)
        self.assertEqual(r.remaining_budget(recipe, public, now_epoch=18000), 1000)
        self.assertLess(r.remaining_budget(recipe, public, now_epoch=20000), 0)

    def test_expired_budget_does_not_spawn_producer(self):
        capture = Mock()
        with patch.object(r, 'remaining_budget', return_value=0), patch.object(r.subprocess, 'Popen') as spawned, \
             self.assertRaisesRegex(ValueError, 'job_budget_exhausted'):
            r.run_producer(SOURCE, self.plan, self.directory, self.directory, capture, {}, {})
        spawned.assert_not_called()

    def test_checkpoint_scope_excludes_wrong_lesson_and_plaintext(self):
        for name in ('DR-026-r123-a1.park-checkpoints.zip', 'DR-025.txt'):
            path = self.directory/name; path.write_bytes(b'synthetic')
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'checkpoint_input_scope'):
                r.checkpoint_paths(self.directory, 'DR-025')
            path.unlink()

    def test_capture_seals_initial_state_and_terminal_evidence(self):
        voice_dir = self.directory/'voice'; voice_dir.mkdir()
        process_dir = self.directory/'process'; process_dir.mkdir()
        frozen = c.voice()
        state = {'schema': frozen.CHECKPOINT_SCHEMA, 'identity': frozen.identity(self.plan),
                 'completed_chunks': [], 'status': 'prepared'}
        frozen.atomic_json(voice_dir/'checkpoint.json', state)
        destination = self.directory/'DR-025-r12345-a1.park-checkpoints.zip'
        capture = r.CheckpointCapture(voice_dir, destination, b'1'*32, self.plan, 0, ACTUAL, process_dir)
        first = capture.capture()
        self.assertTrue(destination.exists())
        self.assertEqual(first['completed_chunks'], [])
        self.assertIs(capture.capture(), first)
        c.atomic(process_dir/'producer.process-terminal.json', c.enc({'exit_code': 143, 'process_wait_returned': True}))
        second = capture.capture()
        self.assertEqual(second['park_adapter_execution']['terminal']['exit_code'], 143)
        restored = k.restore([destination], b'1'*32, self.plan, self.directory/'restored')
        # Either same-prefix state is allowed; terminal evidence remains encrypted
        # in a committed state record and public metadata never exposes source.
        self.assertEqual(restored['completed_chunks'], [])
        self.assertNotIn(SOURCE, destination.read_bytes())


if __name__ == '__main__':
    unittest.main()
