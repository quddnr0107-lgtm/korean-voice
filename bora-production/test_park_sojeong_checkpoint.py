"""Real AES and tiny synthetic PCM tests; no model, ASR, encoder or network."""
import base64
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from cryptography.exceptions import InvalidTag
import numpy as np
import soundfile as sf

import park_sojeong_checkpoint as checkpoint


class ParkCheckpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frozen = checkpoint.voice()
        cls.plan = cls.frozen.make_plan('첫 문장입니다.\n둘째 문장입니다.'.encode('utf-8'), 'DR-025')
        cls.binding = checkpoint.make_binding(cls.plan)
        cls.key = bytes(range(32))  # Synthetic fixture key, never an environment credential.

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.audio = self.root/'audio'
        self.audio.mkdir()
        self.rows, self.waves = [], []
        eos = self.frozen.check_eos([42, 2150], 900)
        for index, chunk in enumerate(self.plan['chunks']):
            wave = (0.1*np.sin(np.arange(1920)*((index+1)*0.05))).astype(np.float32)
            self.waves.append(wave)
            self.rows.append(self.frozen.save_chunk(self.audio, chunk, wave, 24000, eos))

    def state(self, count, failed=False, **changes):
        state = dict(schema=self.frozen.CHECKPOINT_SCHEMA, identity=self.frozen.identity(self.plan),
                     completed_chunks=copy.deepcopy(self.rows[:count]), status='partial',
                     model_verification={'synthetic_fixture': True},
                     park_adapter_execution={'opaque_future_extension': {'kept': True}})
        if failed:
            state.update(status='blocked', failed_chunk=dict(index=count, code='synthetic_failure', error_type='ValueError'))
        state.update(changes)
        return state

    def bundle(self, count, run='123', *, state=None, include=None):
        state = self.state(count) if state is None else state
        include = range(count) if include is None else include
        records = {}
        for index in include:
            raw = (self.audio/self.rows[index]['wav_file']).read_bytes()
            envelope = checkpoint.seal_checkpoint(self.key, self.binding, 'chunk', index, self.rows[index], raw)
            records[f'chunk-{index:05d}.sealed.json'] = checkpoint.enc(envelope)
        envelope = checkpoint.seal_checkpoint(self.key, self.binding, 'state', count, state)
        records['state-'+envelope['plain_sha256']+'.sealed.json'] = checkpoint.enc(envelope)
        path = self.root/f'DR-025-r{run}-a1.park-checkpoints.zip'
        checkpoint.write_bundle(path, self.binding, run, '1', records, count, len(self.plan['chunks']))
        return path

    def members(self, path):
        with zipfile.ZipFile(path) as archive:
            return {name: archive.read(name) for name in archive.namelist()}

    def rewrite(self, path, members):
        report = checkpoint.canonical_json(members['report.json'])
        report['records'] = [dict(name=name, sha256=checkpoint.sha(raw), bytes=len(raw))
                             for name, raw in sorted(members.items()) if name != 'report.json']
        members['report.json'] = checkpoint.enc(report)
        path.write_bytes(checkpoint.canonical_zip(members))

    def generation(self):
        sf.write(self.audio/'audio.wav', np.concatenate(self.waves), 24000, subtype='FLOAT')
        # Opaque MP3 fixture bytes exercise authenticated byte identity only.
        # No MP3 encoder/decoder or production media-format claim occurs here.
        (self.audio/'audio.mp3').write_bytes(b'synthetic-mp3-identity-fixture')
        outputs = {kind: dict(file='audio.'+kind, sha256=checkpoint.sha((self.audio/('audio.'+kind)).read_bytes()),
                              bytes=(self.audio/('audio.'+kind)).stat().st_size) for kind in ('wav', 'mp3')}
        binding = dict(script_sha256=self.plan['script_sha256'], recipe_sha256=self.plan['recipe_sha256'],
                       wav_sha256=outputs['wav']['sha256'], mp3_sha256=outputs['mp3']['sha256'])
        revision = self.frozen.audio_source_revision(**binding)
        return dict(schema='production303-voice-generation-manifest/v1', **self.frozen.identity(self.plan),
                    voice_migration=self.plan['voice_migration'], source_revision_id=revision,
                    actual_source_revision_id=revision, source_revision_binding=binding,
                    wav_sha256=outputs['wav']['sha256'], mp3_sha256=outputs['mp3']['sha256'],
                    status='synthesized_pending_pronunciation_review', sample_rate_hz=24000, channels=1,
                    mp3_bitrate_bps=48000, video_aac_bitrate_bps=48000, samples=3840, seconds=3840/24000,
                    outputs=outputs, chunks=self.rows, model_verification={'synthetic_fixture': True},
                    normalization_review=self.plan['normalization_review'], natural_eos_verified=True,
                    raw_pcm_length_verified=True, mp3_decoded_samples_verified=True,
                    asr_verified=False, human_listening_verified=False, lexical_completeness_verified=False,
                    production_input_promoted=False, old_audio_relabelled=False, quality_approval=False)

    def candidate(self):
        generation = self.generation()
        path = self.root/'DR-025-r321-a1.park-candidate.zip'
        checkpoint.seal_candidate(path, self.key, self.binding, '321', '1', generation, self.audio)
        return path, generation

    def replace_private(self, members, kind, raw):
        name = kind+'.sealed.json'
        envelope = checkpoint.canonical_json(members[name])
        manifest, cipher = checkpoint.crypto.seal(self.key, raw, 'DR-025', checkpoint.FINAL_KINDS[kind], checkpoint.KEY_ID)
        envelope.update(manifest=manifest, cipher_b64=base64.b64encode(cipher).decode('ascii'), plain_sha256=checkpoint.sha(raw))
        members[name] = checkpoint.enc(envelope)

    def test_real_aes_checkpoint_and_prefix_resume_preserve_all_state_extensions(self):
        first, second = self.bundle(1), self.bundle(2, '124', include=[1])
        restored = checkpoint.restore([first, second], self.key, self.plan, self.root/'restored')
        self.assertEqual(restored['completed_chunks'], self.rows)
        self.assertEqual(restored['park_adapter_execution'], self.state(2)['park_adapter_execution'])
        for row in self.rows:
            self.assertEqual((self.root/'restored'/row['wav_file']).read_bytes(), (self.audio/row['wav_file']).read_bytes())

    def test_real_validator_transport_and_keyed_restore_work_together(self):
        import park_sojeong_transport as transport
        from test_park_sojeong_transport import FakeBackend
        path = self.bundle(1)
        upload = self.root/'upload'
        upload.mkdir()
        (upload/path.name).write_bytes(path.read_bytes())
        backend = FakeBackend()
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(transport.upload_directory(upload, 'DR', backend)['uploaded'], 1)
            self.assertEqual(transport.download_lesson('DR-025', self.root/'download', 'DR', backend)['downloaded'], 1)
        restored = checkpoint.restore([self.root/'download'/path.name], self.key, self.plan, self.root/'restored')
        self.assertEqual(restored['completed_chunks'], self.rows[:1])

    def test_empty_committed_state_is_a_valid_zero_prefix(self):
        result = checkpoint.restore([self.bundle(0)], self.key, self.plan, self.root/'restored')
        self.assertEqual(result['completed_chunks'], [])

    def test_prefix_gap_and_unlisted_chunk_are_rejected(self):
        path = self.bundle(2, include=[1])
        with self.assertRaisesRegex(ValueError, 'committed_prefix_gap_or_unlisted_chunk'):
            checkpoint.restore([path], self.key, self.plan, self.root/'restored')

    def test_forked_state_receipt_is_rejected(self):
        first = self.bundle(1)
        bad = self.state(1)
        bad['completed_chunks'][0]['wav_sha256'] = '0'*64
        second = self.bundle(1, '124', state=bad, include=[])
        with self.assertRaisesRegex(ValueError, 'checkpoint_state_fork'):
            checkpoint.restore([first, second], self.key, self.plan, self.root/'restored')

    def test_failed_prefix_remains_authoritative(self):
        good = self.bundle(1)
        failed = self.bundle(1, '124', state=self.state(1, failed=True), include=[])
        state = checkpoint.restore([good, failed], self.key, self.plan, self.root/'restored')
        self.assertEqual(state['failed_chunk']['code'], 'synthetic_failure')
        self.assertEqual(state['status'], 'blocked')

    def test_progress_after_unresolved_failure_is_rejected(self):
        failed = self.bundle(1, state=self.state(1, failed=True))
        later = self.bundle(2, '124', include=[1])
        with self.assertRaisesRegex(ValueError, 'completed_after_unresolved_failure'):
            checkpoint.restore([failed, later], self.key, self.plan, self.root/'restored')

    def test_wrong_key_cannot_restore_or_create_plaintext_outputs(self):
        path = self.bundle(1)
        with self.assertRaises(InvalidTag):
            checkpoint.restore([path], b'wrong-test-key'.ljust(32, b'!'), self.plan, self.root/'restored')
        self.assertFalse((self.root/'restored').exists())

    def test_canonical_json_rejects_duplicate_nonfinite_and_noncanonical_bytes(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'{"a":Infinity}', b'{"a":-Infinity}',
                    b'{"a":1e999}', b'{ "a":1}', b'{"a":1}\n'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                checkpoint.canonical_json(raw)

    def test_real_public_bundle_rejects_duplicate_report_and_envelope_keys(self):
        path = self.bundle(1)
        original = self.members(path)
        report_bad = dict(original)
        report_bad['report.json'] = b'{"lesson_id":"private hidden value",'+original['report.json'][1:]
        path.write_bytes(checkpoint.canonical_zip(report_bad))
        with self.assertRaisesRegex(ValueError, 'duplicate_json_key'):
            checkpoint.validate_bundle(path, 'DR')
        envelope_bad = dict(original)
        name = 'chunk-00000.sealed.json'
        envelope_bad[name] = b'{"cipher_b64":"private hidden value",'+original[name][1:]
        self.rewrite(path, envelope_bad)
        with self.assertRaisesRegex(ValueError, 'duplicate_json_key'):
            checkpoint.validate_bundle(path, 'DR')

    def test_real_public_bundle_rejects_zip_prefix_suffix_comments_extra_and_order(self):
        path = self.bundle(1)
        original = path.read_bytes()
        variants = [b'private prefix'+original, original+b'private suffix']
        with zipfile.ZipFile(io.BytesIO(original)) as source:
            for changed in ('comment', 'extra', 'order', 'timestamp'):
                memory = io.BytesIO()
                with zipfile.ZipFile(memory, 'w', zipfile.ZIP_STORED) as output:
                    entries = list(source.infolist())
                    if changed == 'order':
                        entries.reverse()
                    for entry in entries:
                        entry = copy.copy(entry)
                        if changed == 'extra':
                            entry.extra = b'\xfe\xca\x03\x00abc'
                        if changed == 'timestamp':
                            entry.date_time = (2026, 11, 30, 0, 0, 0)
                        output.writestr(entry, source.read(entry.filename))
                    if changed == 'comment':
                        output.comment = b'private zip comment'
                variants.append(memory.getvalue())
        for raw in variants:
            path.write_bytes(raw)
            with self.subTest(size=len(raw)), self.assertRaisesRegex(ValueError, 'noncanonical_zip'):
                checkpoint.validate_bundle(path, 'DR')

    def test_private_zip_and_metadata_have_the_same_canonical_requirements(self):
        state = self.state(0)
        envelope = checkpoint.seal_checkpoint(self.key, self.binding, 'state', 0, state)
        raw, _ = checkpoint.crypto.open_range(self.key, envelope['manifest'], checkpoint.cipher_bytes(envelope['cipher_b64']),
            expected_id='DR-025', expected_kind='checkpoint', expected_key_id=checkpoint.KEY_ID)
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        invalid_metadata = dict(members)
        invalid_metadata['metadata.json'] = b'{"kind":"hidden",'+members['metadata.json'][1:]
        for bad, code in [(raw+b'hidden plaintext', 'noncanonical_zip'),
                          (checkpoint.canonical_zip(invalid_metadata), 'duplicate_json_key')]:
            manifest, cipher = checkpoint.crypto.seal(self.key, bad, 'DR-025', 'checkpoint', checkpoint.KEY_ID)
            mutated = dict(envelope, manifest=manifest, cipher_b64=base64.b64encode(cipher).decode(), plain_sha256=checkpoint.sha(bad))
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, code):
                checkpoint.open_checkpoint(self.key, mutated, self.binding)

    def test_valid_candidate_keyed_readback_and_atomic_export(self):
        path, generation = self.candidate()
        destination = self.root/'export'
        checked = checkpoint.open_candidate(path, self.key, self.plan, destination)
        self.assertEqual(checked, generation)
        self.assertEqual({p.name for p in destination.iterdir()}, {'audio.wav', 'audio.mp3', 'manifest.json'})
        for name in ('audio.wav', 'audio.mp3'):
            self.assertEqual((destination/name).read_bytes(), (self.audio/name).read_bytes())
        self.assertEqual(checkpoint.canonical_json((destination/'manifest.json').read_bytes()), generation)

    def test_candidate_wrong_key_exports_nothing(self):
        path, _ = self.candidate()
        destination = self.root/'export'
        with self.assertRaises(InvalidTag):
            checkpoint.open_candidate(path, b'0'*32, self.plan, destination)
        self.assertFalse(destination.exists())

    def test_existing_candidate_destination_is_preserved(self):
        path, _ = self.candidate()
        destination = self.root/'export'
        destination.mkdir()
        (destination/'keep').write_bytes(b'old artifact')
        with self.assertRaisesRegex(ValueError, 'candidate_destination_not_empty_or_symlink'):
            checkpoint.open_candidate(path, self.key, self.plan, destination)
        self.assertEqual({p.name for p in destination.iterdir()}, {'keep'})
        self.assertEqual((destination/'keep').read_bytes(), b'old artifact')

    def test_candidate_public_binding_cannot_substitute_another_plan(self):
        path, _ = self.candidate()
        other = self.frozen.make_plan('다른 원문입니다.\n둘째 문장입니다.'.encode('utf-8'), 'DR-025')
        with self.assertRaisesRegex(ValueError, 'candidate_expected_binding'):
            checkpoint.open_candidate(path, self.key, other)

    def test_fixed_profile_and_recipe_substitution_are_rejected(self):
        path, _ = self.candidate()
        original = self.members(path)
        for field in ('profile_sha256', 'renderer_sha256', 'recipe_sha256', 'normalizer_sha256'):
            members = copy.deepcopy(original)
            report = checkpoint.canonical_json(members['report.json'])
            report['binding'][field] = '0'*64
            members['report.json'] = checkpoint.enc(report)
            self.rewrite(path, members)
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'checkpoint_fixed_pins'):
                checkpoint.validate_candidate(path, 'DR')

    def test_authenticated_candidate_still_rejects_nonfinite_silent_and_truncated_pcm(self):
        for defect in ('nonfinite', 'silent', 'truncated'):
            generation = self.generation()
            samples = np.concatenate(self.waves)
            if defect == 'nonfinite':
                samples[0] = np.nan
            elif defect == 'silent':
                samples[:] = 0
            else:
                samples = samples[:-1]
            sf.write(self.audio/'audio.wav', samples, 24000, subtype='FLOAT')
            raw = (self.audio/'audio.wav').read_bytes()
            digest = checkpoint.sha(raw)
            generation['outputs']['wav'].update(sha256=digest, bytes=len(raw))
            generation['wav_sha256'] = generation['source_revision_binding']['wav_sha256'] = digest
            revision = self.frozen.audio_source_revision(**generation['source_revision_binding'])
            generation['source_revision_id'] = generation['actual_source_revision_id'] = revision
            path = self.root/'DR-025-r321-a1.park-candidate.zip'
            checkpoint.seal_candidate(path, self.key, self.binding, '321', '1', generation, self.audio)
            expected = {'nonfinite': 'nonfinite_pcm', 'silent': 'silent_pcm', 'truncated': 'candidate_wav_format'}[defect]
            with self.subTest(defect=defect), self.assertRaisesRegex(ValueError, expected):
                checkpoint.open_candidate(path, self.key, self.plan, self.root/'export')
            self.assertFalse((self.root/'export').exists())

    def test_keyless_valid_old_ciphertext_relabel_is_rejected_by_private_generation_identity(self):
        path, _ = self.candidate()
        members = self.members(path)
        other = self.frozen.make_plan('다른 원문입니다.\n둘째 문장입니다.'.encode('utf-8'), 'DR-025')
        replacement = checkpoint.make_binding(other)
        report = checkpoint.canonical_json(members['report.json'])
        report['binding'] = replacement
        public = report['manifest']
        public['source_revision_binding']['script_sha256'] = other['script_sha256']
        revision = self.frozen.audio_source_revision(**public['source_revision_binding'])
        public['source_revision_id'] = public['actual_source_revision_id'] = revision
        members['report.json'] = checkpoint.enc(report)
        for kind in checkpoint.FINAL_KINDS:
            name = kind+'.sealed.json'
            envelope = checkpoint.canonical_json(members[name])
            envelope['binding'] = replacement
            members[name] = checkpoint.enc(envelope)
        self.rewrite(path, members)
        checkpoint.validate_candidate(path, 'DR')  # A keyless structural check cannot see the stale private identity.
        with self.assertRaisesRegex(ValueError, 'candidate_authenticated_generation_identity'):
            checkpoint.open_candidate(path, self.key, other, self.root/'export')
        self.assertFalse((self.root/'export').exists())

    def test_audio_bytes_reencrypted_without_matching_private_generation_are_rejected(self):
        path, _ = self.candidate()
        original = self.members(path)
        for kind, raw in [('mp3', b'other synthetic bytes'), ('wav', (self.audio/'audio.wav').read_bytes()+b'changed')]:
            members = copy.deepcopy(original)
            self.replace_private(members, kind, raw)
            report = checkpoint.canonical_json(members['report.json'])
            public = report['manifest']
            public[kind+'_sha256'] = public['source_revision_binding'][kind+'_sha256'] = checkpoint.sha(raw)
            revision = self.frozen.audio_source_revision(**public['source_revision_binding'])
            public['source_revision_id'] = public['actual_source_revision_id'] = revision
            members['report.json'] = checkpoint.enc(report)
            self.rewrite(path, members)
            checkpoint.validate_candidate(path, 'DR')
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'candidate_authenticated_output_bytes'):
                checkpoint.open_candidate(path, self.key, self.plan, self.root/'export')
            self.assertFalse((self.root/'export').exists())

    def test_authenticated_metadata_must_remain_pending_review(self):
        path, generation = self.candidate()
        original = self.members(path)
        for change in [dict(quality_approval=True), dict(production_input_promoted=True),
                       dict(human_listening_verified=True), dict(status='approved')]:
            members = copy.deepcopy(original)
            self.replace_private(members, 'metadata', checkpoint.enc(dict(generation, **change)))
            self.rewrite(path, members)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, 'candidate_pending_review_flags'):
                checkpoint.open_candidate(path, self.key, self.plan, self.root/'export')
            self.assertFalse((self.root/'export').exists())

    def test_duplicate_private_candidate_metadata_is_rejected_after_real_aes_open(self):
        path, generation = self.candidate()
        members = self.members(path)
        raw = b'{"quality_approval":"hidden plaintext",'+checkpoint.enc(generation)[1:]
        self.replace_private(members, 'metadata', raw)
        self.rewrite(path, members)
        with self.assertRaisesRegex(ValueError, 'duplicate_json_key'):
            checkpoint.open_candidate(path, self.key, self.plan, self.root/'export')
        self.assertFalse((self.root/'export').exists())


if __name__ == '__main__':
    unittest.main()
