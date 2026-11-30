"""Private delivery boundaries with synthetic AES/audio and fake providers only."""
import base64
import copy
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import types
import unittest
from unittest.mock import patch

import park_sojeong_contract as c
import park_sojeong_delivery as delivery
import test_park_sojeong_checkpoint as fixtures
import test_park_sojeong_transport as transport_fixtures


class SourceBackend(transport_fixtures.FakeBackend):
    def __init__(self, original, producer, candidate):
        super().__init__()
        self.run = dict(id=int(producer['run_id']), run_attempt=int(producer['run_attempt']),
                        head_sha=producer['request_commit'], head_branch=c.BRANCH,
                        path='.github/workflows/bora-fp32-production.yml', event='push',
                        status='completed', conclusion='success', repository={'full_name': c.REPO})
        raw = c.enc(original)
        self.source = dict(path='bora-production/request.json', encoding='base64',
                           content=base64.b64encode(raw).decode(),
                           sha=hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest())
        self.tag = 'park-sojeong-48k-20261130-v1-dr-candidates'
        self.add(self.tag, candidate.name, candidate.read_bytes())

    def _run(self, command):
        self.events.append(('api', command))
        if '/actions/runs/' in command[1]:
            return c.enc(self.run)
        if '/contents/bora-production/request.json?ref=' in command[1]:
            return c.enc(self.source)
        raise AssertionError('unplanned source endpoint')


class PrivateBackend:
    def __init__(self):
        self.calls = []
        self.result_override = None

    def publish(self, relative, files):
        self.calls.append((relative, {name: path.read_bytes() for name, path in files.items()}))
        result = dict(private_commit='a'*40, private_parent_commit='b'*40, write_status='appended',
                      files={name: {'sha256': c.sha(path.read_bytes()), 'bytes': path.stat().st_size}
                             for name, path in files.items()}, remote_audio_bytes_readback_verified=True)
        if self.result_override:
            result.update(self.result_override)
        return result


class ParkDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ParkCheckpointTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.ParkCheckpointTests('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.original = dict(schema='park-sojeong-request/v1', execution_profile='park_sojeong',
                             migration_id=c.MIGRATION, voice_profile_id='park-sojeong',
                             voice_profile_commit=c.PROFILE_COMMIT, recipe_sha256=c.RECIPE_SHA256,
                             campaign_sha256=c.CAMPAIGN_SHA256, request_id='synthetic-producer', lesson_id='DR-025',
                             expected_script_sha256=self.fixture.plan['script_sha256'], worker_key='W07',
                             owner_binding_sha256='5'*64)
        self.fixture.producer = dict(run_id='321', run_attempt='1', request_commit='3'*40,
                                    request_sha256=c.identity(self.original), worker_key='W07', owner_binding_sha256='5'*64)
        self.candidate, self.generation = self.fixture.candidate()
        self.backend = SourceBackend(self.original, self.fixture.producer, self.candidate)
        asset = self.backend.rows[self.backend.tag][self.candidate.name]
        self.request = dict(schema='park-sojeong-delivery-request/v1', execution_profile='park_sojeong_private_delivery',
                            migration_id=c.MIGRATION, voice_profile_id='park-sojeong', voice_profile_commit=c.PROFILE_COMMIT,
                            recipe_sha256=c.RECIPE_SHA256, request_id='synthetic-private-delivery', worker_key='W06',
                            owner_binding_sha256='6'*64, lesson_id='DR-025',
                            expected_script_sha256=self.generation['script_sha256'],
                            expected_wav_sha256=self.generation['wav_sha256'], expected_mp3_sha256=self.generation['mp3_sha256'],
                            expected_source_revision_id=self.generation['source_revision_id'], producer=self.fixture.producer,
                            producer_request=self.original,
                            candidate=dict(release_tag=self.backend.tag, release_id=1, asset_id=asset['id'],
                                           name=self.candidate.name, bytes=self.candidate.stat().st_size,
                                           sha256=c.sha(self.candidate.read_bytes())))
        self.path = self.root/'delivery-request.json'
        c.atomic(self.path, c.enc(self.request))
        self.environment = dict(GITHUB_REPOSITORY=c.REPO, GITHUB_REF='refs/heads/'+c.BRANCH, GITHUB_EVENT_NAME='push',
                                GITHUB_WORKFLOW_REF=c.REPO+'/.github/workflows/'+delivery.WORKFLOW+'@refs/heads/'+c.BRANCH,
                                GITHUB_RUN_ID='777', GITHUB_RUN_ATTEMPT='1', GITHUB_SHA='7'*40)
        self.env = patch.dict(os.environ, self.environment, clear=True)
        self.env.start(); self.addCleanup(self.env.stop)
        self.gate = self.root/'gate.json'
        self.ack = dict(schema='park-sojeong-delivery-launch-ack/v1', request_sha256=c.identity(self.request),
                        **delivery.actual_context(), worker_key='W06', owner_binding_sha256='6'*64,
                        status='job_registered', authority_mode=delivery.AUTHORITY, child_live_grant_verification=False,
                        registered_at=datetime.now(timezone.utc).isoformat(), registration_journal_sha256='8'*64)
        raw = c.enc(self.ack)
        delivery.gate(self.gate, self.path, fetch=lambda path: (self.ack, hashlib.sha1(
            b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest(), c.sha(raw)))

    def args(self, operation):
        return types.SimpleNamespace(request=self.path, gate_report=self.gate,
            input=self.root/('input' if operation == 'recover' else 'verified'),
            output=self.root/({'download': 'input', 'recover': 'verified', 'publish': 'receipt.json'}[operation]),
            checkout=self.root/'new-private-checkout')

    def recover(self):
        delivery.download(self.args('download'), self.backend)
        with patch.object(delivery, 'offline_media_key', return_value=self.fixture.key):
            delivery.recover(self.args('recover'))

    def test_real_aes_native_plan_to_private_bytes_and_metadata_receipt(self):
        self.recover()
        private = PrivateBackend()
        report = delivery.publish(self.args('publish'), private)
        relative, files = private.calls[0]
        self.assertEqual(relative, delivery.private_relative_path(self.request))
        self.assertEqual(files['audio.wav'], (self.fixture.audio/'audio.wav').read_bytes())
        self.assertEqual(files['audio.mp3'], (self.fixture.audio/'audio.mp3').read_bytes())
        self.assertEqual(c.parse(files['manifest.json']), self.generation)
        self.assertEqual(c.parse(files['provenance.json']), delivery.provenance(self.request))
        self.assertNotIn('plan', c.parse(files['manifest.json']))
        self.assertEqual(report['producer']['run_id'], '321')
        self.assertEqual(report['run_id'], '777')
        self.assertEqual(report['worker_key'], 'W06')
        self.assertTrue(report['remote_audio_bytes_readback_verified'])
        self.assertFalse(report['child_live_grant_verification'])
        self.assertFalse(report['quality_approval']); self.assertFalse(report['activation'])
        self.assertNotIn('source_text', c.enc(report).decode())

    def test_request_source_profile_actual_revision_and_producer_are_independent_pins(self):
        mutations = [('voice_profile_commit','0'*40), ('expected_script_sha256','0'*64),
                     ('expected_wav_sha256','0'*64), ('expected_mp3_sha256','0'*64),
                     ('expected_source_revision_id','sha256:'+'0'*64), ('worker_key','W02')]
        for name, value in mutations:
            with self.subTest(name=name), self.assertRaises(ValueError):
                bad = copy.deepcopy(self.request); bad[name] = value; delivery.validate_request(bad)
        bad = copy.deepcopy(self.request); bad['producer']['owner_binding_sha256'] = '0'*64
        with self.assertRaisesRegex(ValueError, 'delivery_producer_identity'):
            delivery.validate_request(bad)

    def test_candidate_filename_release_namespace_and_exact_asset_pins(self):
        for name, value in [('release_tag','integrated-lectures-dr-final'), ('name','DR-025-r999-a1.park-candidate.zip'),
                            ('asset_id', True), ('bytes', 0), ('sha256', 'not-a-hash')]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                bad = copy.deepcopy(self.request); bad['candidate'][name] = value; delivery.validate_request(bad)

    def test_ack_binds_current_delivery_not_original_producer(self):
        for name, value in [('run_id','321'), ('run_attempt','2'), ('request_commit','3'*40),
                            ('worker_key','W07'), ('owner_binding_sha256','5'*64),
                            ('request_sha256',c.identity(self.original)), ('child_live_grant_verification',True)]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                bad = copy.deepcopy(self.ack); bad[name] = value
                delivery.validate_ack(bad, self.request, delivery.actual_context())

    def test_absent_parent_ack_times_out_without_provider_or_private_access(self):
        output = self.root/'absent-gate.json'
        with patch.object(delivery.time, 'monotonic', side_effect=[0, 301]), self.assertRaisesRegex(
                ValueError, 'delivery_parent_registration_timeout_no_private_access'):
            delivery.gate(output, self.path, fetch=lambda _: None)
        self.assertFalse(output.exists())

    def test_gate_tamper_and_expiry_block_before_download(self):
        original = self.gate.read_bytes()
        for field, value in [('gate_started_epoch', 0), ('request_sha256', '0'*64), ('run_attempt','2')]:
            with self.subTest(field=field):
                report = c.parse(original); report[field] = value; c.atomic(self.gate, c.enc(report))
                self.backend.events.clear()
                with self.assertRaises(ValueError): delivery.download(self.args('download'), self.backend)
                self.assertEqual(self.backend.events, [])

    def test_producer_actual_successful_terminal_and_workflow_are_required(self):
        original = copy.deepcopy(self.backend.run)
        for field, value in [('id',999), ('run_attempt',2), ('head_sha','a'*40), ('head_branch','main'),
                            ('path','.github/workflows/other.yml'), ('event','workflow_dispatch'),
                            ('status','in_progress'), ('conclusion','failure'), ('repository',{'full_name':'other/repo'})]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'delivery_producer_not_exact_successful_terminal'):
                self.backend.run = {**original, field:value}
                delivery.verify_producer_provider(self.request, self.backend)

    def test_provider_source_request_is_exact_git_blob_and_original_request(self):
        self.backend.source['sha'] = '0'*40
        with self.assertRaisesRegex(ValueError, 'delivery_original_request_blob'):
            delivery.verify_producer_provider(self.request, self.backend)
        raw = c.enc({**self.original, 'request_id':'different-request'})
        self.backend.source.update(content=base64.b64encode(raw).decode(),
            sha=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest())
        with self.assertRaisesRegex(ValueError, 'delivery_original_request_changed'):
            delivery.verify_producer_provider(self.request, self.backend)

    def test_provider_asset_identity_cannot_be_substituted(self):
        self.backend.rows[self.backend.tag][self.candidate.name]['id'] += 1
        with self.assertRaisesRegex(ValueError, 'delivery_asset_identity'):
            delivery.download(self.args('download'), self.backend)
        self.assertFalse((self.root/'input').exists())

    def test_public_metadata_or_ciphertext_repackaging_fails_exact_zip_hash(self):
        asset = self.backend.rows[self.backend.tag][self.candidate.name]
        old = self.backend.data[asset['id']]
        self.backend.data[asset['id']] = old[:-1] + bytes([old[-1] ^ 1])
        with self.assertRaisesRegex(ValueError, 'delivery_candidate_bytes'):
            delivery.download(self.args('download'), self.backend)
        self.assertFalse((self.root/'input').exists())

    def test_keyed_recovery_wrong_key_and_between_stage_tamper_never_exports(self):
        delivery.download(self.args('download'), self.backend)
        with patch.object(delivery, 'offline_media_key', return_value=b'wrong'.ljust(32,b'!')), self.assertRaises(Exception):
            delivery.recover(self.args('recover'))
        self.assertFalse((self.root/'verified').exists())
        path = self.root/'input'/self.candidate.name
        raw = path.read_bytes(); path.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
        with patch.object(delivery, 'offline_media_key', return_value=self.fixture.key), self.assertRaises(ValueError):
            delivery.recover(self.args('recover'))
        self.assertFalse((self.root/'verified').exists())

    def test_network_stages_refuse_media_or_source_key_even_empty(self):
        for name in ('MEDIA_KEY', 'ADMIN_LAW_PREMIUM_MEDIA_KEY_B64', 'ADMIN_LAW_PREMIUM_SOURCE_KEY_B64'):
            with self.subTest(name=name), patch.dict(os.environ,{name:''}), self.assertRaisesRegex(
                    ValueError,'delivery_keyless_environment_has_keys'):
                delivery.download(self.args('download'), self.backend)

    def test_offline_key_scope_rejects_tokens_and_extra_keys_before_use(self):
        for name in ('GH_TOKEN','GITHUB_TOKEN','DEST_TOKEN','SOURCE_TOKEN','ADMIN_LAW_PREMIUM_SOURCE_KEY_B64',
                     'ADMIN_LAW_PREMIUM_MEDIA_KEY_B64'):
            with self.subTest(name=name), patch.dict(os.environ,{'MEDIA_KEY':base64.b64encode(self.fixture.key).decode(),name:''}), \
                    self.assertRaisesRegex(ValueError,'delivery_offline_credential_scope'):
                delivery.offline_media_key()

    def test_offline_key_invokes_namespace_guard_and_consumes_key(self):
        with patch.dict(os.environ,{'MEDIA_KEY':base64.b64encode(self.fixture.key).decode()}), \
                patch('namespace_guard.validate_snapshot') as namespace, patch.object(delivery.os,'getuid',return_value=1001), \
                patch.object(delivery.os,'geteuid',return_value=1001), \
                patch.object(delivery.socket,'if_nameindex',return_value=[(1,'lo')]), \
                patch.object(delivery.os,'readlink',return_value='net:[synthetic]'), patch.object(Path,'read_text',return_value=''):
            self.assertEqual(delivery.offline_media_key(), self.fixture.key)
            self.assertTrue(namespace.called)
            self.assertNotIn('MEDIA_KEY', os.environ)

    def test_offline_namespace_rejection_prevents_key_access(self):
        with patch.dict(os.environ,{'MEDIA_KEY':base64.b64encode(self.fixture.key).decode()}), \
                patch('namespace_guard.validate_snapshot',side_effect=ValueError('synthetic_namespace_rejected')), \
                patch.object(delivery.socket,'if_nameindex',return_value=[]), \
                patch.object(delivery.os,'readlink',return_value='net:[synthetic]'), patch.object(Path,'read_text',return_value=''), \
                self.assertRaisesRegex(ValueError,'synthetic_namespace_rejected'):
            delivery.offline_media_key()
        self.assertNotIn('MEDIA_KEY',os.environ)

    def test_private_writer_rechecks_audio_and_exact_inventory_before_backend(self):
        self.recover(); private=PrivateBackend()
        path=self.root/'verified/audio.wav'; raw=path.read_bytes(); path.write_bytes(raw+b'tamper')
        with self.assertRaisesRegex(ValueError,'private_upload_audio_changed'):
            delivery.publish(self.args('publish'),private)
        self.assertEqual(private.calls,[])
        path.write_bytes(raw); (self.root/'verified/unreviewed.txt').write_text('not uploaded')
        with self.assertRaisesRegex(ValueError,'private_upload_inventory'):
            delivery.publish(self.args('publish'),private)
        self.assertEqual(private.calls,[])

    def test_private_writer_rejects_source_recipe_output_or_quality_relabelling(self):
        self.recover(); path=self.root/'verified/manifest.json'; raw=path.read_bytes()
        for field, value in [('script_sha256','0'*64),('normalizer_sha256','0'*64),('quality_approval',True),
                            ('production_input_promoted',True),('asr_verified',True),('human_listening_verified',True),
                            ('lexical_completeness_verified',True),('old_audio_relabelled',True),('status','approved'),
                            ('normalization_review',{'unreviewed_change':True}),('natural_eos_verified',False),
                            ('raw_pcm_length_verified',False),('mp3_decoded_samples_verified',False),
                            ('source_revision_binding',{}),('outputs',{})]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                manifest=c.parse(raw); manifest[field]=value; c.atomic(path,c.enc(manifest))
                delivery.verified_plain_files(path.parent,self.request)

    def test_receipt_requires_exact_remote_readback_and_no_backend_override(self):
        self.recover()
        for override in ({'remote_audio_bytes_readback_verified':False},{'files':{}},
                         {'private_commit':'invalid'}, {'quality_approval':True}):
            private=PrivateBackend(); private.result_override=override
            with self.subTest(override=override), self.assertRaisesRegex(ValueError,'private_delivery_readback_incomplete'):
                delivery.publish(self.args('publish'),private)
            self.assertFalse((self.root/'receipt.json').exists())

    def test_private_path_is_content_bound_and_does_not_touch_old_namespace(self):
        first=delivery.private_relative_path(self.request)
        changed=copy.deepcopy(self.request); changed['candidate']['sha256']='f'*64
        self.assertNotEqual(first,delivery.private_relative_path(changed))
        self.assertTrue(first.startswith('private-assets/park-sojeong-audio/'+c.MIGRATION+'/DR-025/'))
        self.assertNotIn('private-assets/bora-audio',first)


if __name__ == '__main__':
    unittest.main()
