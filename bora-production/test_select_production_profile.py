"""Synthetic profile routing and workflow boundaries; no models, keys or jobs."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

import execution_profiles as profiles
import select_production_profile as selector


class ProfileSelectionTests(unittest.TestCase):
    def park_request(self, **changes):
        return dict(schema='park-sojeong-request/v1', execution_profile='park_sojeong',
                    lesson_id='DR-025', **changes)

    def test_legacy_request_never_imports_the_park_contract(self):
        request = dict(schema='bora-fp32-request/v1', course='TB', request_id='legacy')
        with patch.dict(sys.modules, {'park_sojeong_contract': None}):
            self.assertEqual(selector.select_request(request),
                             dict(profile='eager', course='TB', lesson_id=''))
            self.assertIsNone(profiles.validate_request(request, 'eager'))

    def test_park_selection_requires_the_full_contract_and_exports_only_public_scope(self):
        request = self.park_request(normalization_review={'private': 'not an output'})
        contract = types.SimpleNamespace(validate_request=Mock())
        with patch.dict(sys.modules, {'park_sojeong_contract': contract}):
            result = selector.select_request(request)
        contract.validate_request.assert_called_once_with(request)
        self.assertEqual(result, dict(profile='park_sojeong', course='DR', lesson_id='DR-025'))

    def test_contract_rejection_cannot_fall_back_to_eager(self):
        contract = types.SimpleNamespace(validate_request=Mock(side_effect=ValueError('invalid_binding')))
        with patch.dict(sys.modules, {'park_sojeong_contract': contract}), \
                self.assertRaisesRegex(ValueError, 'invalid_binding'):
            selector.select_request(self.park_request())

    def test_real_contract_and_selector_agree_on_pinned_single_lesson_request(self):
        import park_sojeong_contract as contract
        request = dict(schema='park-sojeong-request/v1', execution_profile=contract.PROFILE,
                       migration_id=contract.MIGRATION, voice_profile_id='park-sojeong',
                       voice_profile_commit=contract.PROFILE_COMMIT,
                       recipe_sha256=contract.RECIPE_SHA256, campaign_sha256=contract.CAMPAIGN_SHA256,
                       request_id='synthetic-route', lesson_id='DR-025',
                       expected_script_sha256='1'*64, owner_binding_sha256='2'*64, worker_key='W07')
        self.assertEqual(selector.select_request(request),
                         dict(profile='park_sojeong', course='DR', lesson_id='DR-025'))
        for change in [dict(recipe_sha256='0'*64), dict(worker_key='W01'),
                       dict(lesson_id='DR-079'), dict(lesson_ids=['DR-025'])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                selector.select_request(dict(request, **change))

    def test_cross_profile_and_unknown_schema_requests_are_refused(self):
        cases = [None, [], {},
                 dict(schema='park-sojeong-request/v1', lesson_id='DR-025'),
                 dict(schema='park-sojeong-request/v1', execution_profile='eager'),
                 dict(schema='bora-fp32-request/v1', course='TB', execution_profile='park_sojeong'),
                 dict(schema='bora-fp32-request/v1', course='TB', execution_profile=profiles.PROFILE_ID),
                 dict(schema='bora-fp32-request/v1', course='TB', execution_profile=profiles.SINGLE_PASS_PROFILE_ID),
                 dict(schema='bora-fp32-request/v1', course='TB', execution_profile=None),
                 dict(schema='unknown', execution_profile='eager', course='TB')]
        for request in cases:
            with self.subTest(request=request), self.assertRaises(ValueError):
                selector.select_request(request)

    def test_output_injection_and_conflicting_course_are_refused(self):
        for lesson, course in [('DR-025\nprofile=eager', 'DR'), ('DR/025', 'DR'),
                               ('DR-025', 'MS'), (25, 'DR')]:
            request = dict(schema='park-sojeong-request/v1', execution_profile='park_sojeong',
                           lesson_id=lesson, course=course)
            with self.subTest(lesson=lesson, course=course), \
                    patch.object(profiles, 'validate_request'), self.assertRaises(ValueError):
                selector.select_request(request)
        for course in ['TB\nprofile=park_sojeong', 'XX', ['TB'], None]:
            with self.subTest(course=course), self.assertRaises(ValueError):
                selector.select_request(dict(schema='bora-fp32-request/v1', course=course))

    def test_cli_appends_only_validated_outputs_and_preserves_previous_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request, output = root/'request.json', root/'outputs'
            request.write_text(json.dumps(dict(schema='bora-fp32-request/v1', course='RL')))
            output.write_text('previous=kept\n')
            with contextlib.redirect_stdout(io.StringIO()) as stdout:
                self.assertEqual(selector.main(['--request', str(request), '--github-output', str(output)]), 0)
            self.assertEqual(output.read_text(), 'previous=kept\nprofile=eager\ncourse=RL\nlesson_id=\n')
            self.assertEqual(json.loads(stdout.getvalue()),
                             dict(profile='eager', course='RL', lesson_id=''))

    def test_rejected_cli_request_does_not_emit_partial_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request, output = root/'request.json', root/'outputs'
            request.write_text(json.dumps(self.park_request()))
            output.write_text('previous=kept\n')
            with patch.object(profiles, 'validate_request', side_effect=ValueError('stale_request')), \
                    self.assertRaisesRegex(ValueError, 'stale_request'):
                selector.main(['--request', str(request), '--github-output', str(output)])
            self.assertEqual(output.read_text(), 'previous=kept\n')

    def test_existing_profile_file_and_workflow_identities_are_unchanged(self):
        expected = {'eager': ('request.json', 'bora-fp32-production.yml'),
                    'compiled': ('compiled-profile-request.json', 'bora-fp32-compiled-pilot.yml'),
                    'single_pass': ('single-pass-request.json', 'bora-fp32-single-pass.yml'),
                    'park_sojeong': ('request.json', 'bora-fp32-production.yml')}
        for profile, pair in expected.items():
            with self.subTest(profile=profile):
                self.assertEqual((profiles.request_filename(profile), profiles.workflow_filename(profile)), pair)
        for unknown in ('park', 'Park_Sojeong', None, 'compiled/v2'):
            with self.subTest(profile=unknown), self.assertRaises(ValueError):
                profiles.validate_profile(unknown)

    def test_compiled_pilot_scope_still_refuses_expansion(self):
        request = dict(schema='bora-fp32-request/v1', campaign_sha256=profiles.CAMPAIGN_SHA256,
                       course='TB', lesson_ids=['TB-002'], request_id=profiles.COMPILED_REQUEST_ID,
                       retry_blocked=False, execution_shard_chars=2000, execution_profile=profiles.PROFILE_ID)
        profiles.validate_request(request, 'compiled')
        for change in [dict(lesson_ids=['TB-002', 'TB-003']), dict(retry_blocked=0),
                       dict(execution_profile='park_sojeong'), dict(execution_shard_chars=2000.0)]:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'compiled_request_scope'):
                profiles.validate_request(dict(request, **change), 'compiled')

    def test_single_pass_contract_still_rejects_wrong_profile_and_bool_coercion(self):
        request = dict(schema='bora-fp32-request/v1', campaign_sha256=profiles.CAMPAIGN_SHA256,
                       course='TB', request_id='synthetic-legacy', retry_blocked=False,
                       execution_profile=profiles.SINGLE_PASS_PROFILE_ID)
        profiles.validate_request(request, 'single_pass')
        for change in [dict(retry_blocked=0), dict(execution_profile='park_sojeong')]:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'single_pass_request_scope'):
                profiles.validate_request(dict(request, **change), 'single_pass')


class ProductionWorkflowBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = (Path(__file__).resolve().parents[1]/'.github/workflows/bora-fp32-production.yml').read_text()
        cls.park = cls.text.split('\n  park_sojeong:\n', 1)[1]
        cls.steps = re.split(r'(?m)^      - ', cls.park)[1:]
        cls.unit = (Path(__file__).resolve().parents[1]/'.github/actions/park-checkpoint-unit/action.yml').read_text()
        cls.unit_steps = re.split(r'(?m)^    - ', cls.unit)[1:]

    def step(self, identifier):
        return next(step for step in self.steps if step.startswith('id: '+identifier+'\n'))

    def test_trigger_permissions_and_concurrency_group_remain_with_durable_pending_queue(self):
        prefix = self.text.split('jobs:\n', 1)[0]
        self.assertEqual(prefix.count('  queue: max\n'), 1)
        self.assertEqual(hashlib.sha256(prefix.replace('  queue: max\n', '', 1).encode()).hexdigest(),
                         '45b64d33be9aa2653b833b7f2b145985353b2b32a908ed61628c630bcc423905')

    def test_legacy_five_jobs_change_only_the_routing_guard(self):
        legacy = self.text[self.text.index('  preflight:\n'):self.text.index('\n  park_sojeong:\n')]
        legacy = legacy.replace('  preflight:\n    needs: select\n', '  preflight:\n', 1)
        legacy = legacy.replace(" && needs.select.outputs.profile == 'eager'", '', 1)
        self.assertEqual(hashlib.sha256(legacy.encode()).hexdigest(),
                         '358e6294bb3d0f494195279b563d76cabd8002d56169d655340812cb8c07d40d')

    def test_selector_has_no_keys_no_model_and_no_protected_environment(self):
        block = self.text.split('  select:\n', 1)[1].split('  preflight:\n', 1)[0]
        for forbidden in ('secrets.', 'GITHUB_TOKEN:', 'environment:', 'setup_runtime.sh', 'download_models.py'):
            self.assertNotIn(forbidden, block)
        self.assertIn('select_production_profile.py --github-output "$GITHUB_OUTPUT"', block)

    def test_park_job_retains_exact_context_and_protected_environment(self):
        for required in ("github.repository == 'quddnr0107-lgtm/korean-voice'",
                         "github.ref == 'refs/heads/integrated-lectures-premium-20261028'",
                         "github.event_name == 'push'", "needs.select.outputs.profile == 'park_sojeong'",
                         'environment: admin-law-premium-production', 'timeout-minutes: 330',
                         'permissions:\n      contents: write'):
            self.assertIn(required, self.park)
        self.assertNotIn('persist-credentials: true', self.park)

    def test_launch_ack_gate_precedes_every_key_and_dependency_step(self):
        self.assertTrue(self.steps[2].startswith('id: gate\n'))
        gate = self.step('gate')
        self.assertIn('park_sojeong_contract.py gate --output', gate)
        self.assertIn('GITHUB_TOKEN: ${{ github.token }}', gate)
        self.assertNotIn('secrets.', gate)
        self.assertNotIn('continue-on-error', self.park)

    def test_keys_are_only_present_in_offline_bound_steps(self):
        protected = [s for s in self.steps if 'secrets.' in s and 'uses:' not in s]
        self.assertEqual([s.splitlines()[0] for s in protected],
                         ['id: plan', 'id: probe', 'id: final_probe', 'id: assemble'])
        unit_render, unit_upload = self.unit_steps
        for step in protected + [unit_render]:
            self.assertIn('unshare --net --setgid "$(id -g)" --setuid "$(id -u)"', step)
            self.assertIn('umask 077', step)
            self.assertIn('GITHUB_SHA', step)
            self.assertNotIn('GITHUB_TOKEN', step)
        self.assertNotIn('ADMIN_LAW_PREMIUM_MEDIA_KEY_B64', self.step('plan'))
        self.assertIn('ADMIN_LAW_PREMIUM_SOURCE_KEY_B64: ${{ inputs.source-key }}', unit_render)
        self.assertIn('ADMIN_LAW_PREMIUM_MEDIA_KEY_B64: ${{ inputs.media-key }}', unit_render)
        self.assertIn('GITHUB_TOKEN: ${{ inputs.github-token }}', unit_upload)
        self.assertNotIn('inputs.source-key', unit_upload)
        self.assertNotIn('inputs.media-key', unit_upload)
        self.assertNotIn('continue-on-error', self.unit)

    def test_units_are_sequential_in_the_same_job_and_share_one_clock(self):
        units = [step for step in self.steps if 'uses: ./.github/actions/park-checkpoint-unit\n' in step]
        self.assertEqual(len(units), 32)
        self.assertIn("if: steps.probe.outputs.needs_synthesis == 'true'", units[0])
        self.assertIn('with: &park_checkpoint_inputs', units[0])
        self.assertEqual(re.findall(r'secrets\.([A-Z0-9_]+)', units[0]),
                         ['ADMIN_LAW_PREMIUM_SOURCE_KEY_B64', 'ADMIN_LAW_PREMIUM_MEDIA_KEY_B64'])
        for index, step in enumerate(units[1:], 2):
            previous = 'render' if index == 2 else f'render_{index-1:02d}'
            self.assertTrue(step.startswith(f'id: render_{index:02d}\n'))
            self.assertIn("success() && !cancelled() && steps."+previous+".outputs.continue_render == 'true'", step)
            self.assertIn('with: *park_checkpoint_inputs', step)
        self.assertIn('--limit-chunks 4 --session "$RUNNER_TEMP/park-render-session.json"', self.unit)
        self.assertNotIn('strategy:', self.park)
        self.assertNotIn('workflow_dispatch', self.park)
        self.assertNotIn('request.json', self.unit)

    def test_complete_checkpoint_skips_all_model_steps(self):
        for step in self.steps:
            if any(command in step for command in ('cpu_wait_policy.py', 'setup_runtime.sh',
                                                   'download_models.py', ' preflight --output',
                                                   'park_sojeong_runtime.py render')):
                self.assertIn("if: steps.probe.outputs.needs_synthesis == 'true'", step)
        assembly = self.step('assemble')
        self.assertIn("steps.probe.outputs.complete == 'true' || steps.final_probe.outputs.complete == 'true'", assembly)
        self.assertIn('park_sojeong_runtime.py probe ', self.step('final_probe'))
        self.assertIn("success() && !cancelled() && steps.probe.outputs.needs_synthesis == 'true'", self.step('final_probe'))
        self.assertIn('--new-checkpoint-dir "$RUNNER_TEMP/park-cipher"', assembly)

    def test_upload_survives_failed_render_but_never_activates_or_uses_fp32_transport(self):
        upload = next(s for s in self.unit_steps if 'park_sojeong_transport.py upload ' in s)
        self.assertIn('always()', upload)
        self.assertIn("steps.render.outcome == 'failure'", upload)
        self.assertIn("steps.render.outcome == 'cancelled'", upload)
        self.assertNotIn("steps.render.outcome != 'skipped'", upload)
        self.assertIn('--resume-out "$RUNNER_TEMP/park-resume"', upload)
        self.assertNotIn('bora-production/transport.py ', self.park)
        self.assertNotIn('bora-production/runtime.py ', self.park)
        self.assertNotRegex(self.park, r'\b(publish|activate)\b')
        candidate = next(s for s in self.steps if 'park_sojeong_transport.py candidate ' in s)
        self.assertIn("if: steps.assemble.outcome == 'success'", candidate)
        self.assertNotIn('secrets.', candidate)


if __name__ == '__main__':
    unittest.main()
