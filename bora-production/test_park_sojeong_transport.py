"""Synthetic transport contracts; fake backend, no keys, network or media jobs."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

import park_sojeong_transport as transport


class FakeBackend:
    def __init__(self):
        self.releases = {}
        self.rows = {}
        self.data = {}
        self.events = []
        self.after_release = None
        self.upload_collision = False

    def release(self, tag):
        self.events.append(('release', tag))
        if self.after_release:
            callback, self.after_release = self.after_release, None
            callback()
        return self.releases.get(tag)

    def create(self, tag):
        self.events.append(('create', tag))
        result = dict(id=len(self.releases)+1, tag_name=tag, draft=True, prerelease=False)
        self.releases[tag] = result
        self.rows[tag] = {}
        return result

    def assets(self, release):
        self.events.append(('assets', release['tag_name']))
        return list(self.rows[release['tag_name']].values())

    def add(self, tag, name, data):
        release = self.releases.get(tag) or self.create(tag)
        asset = dict(id=len(self.data)+1, name=name, size=len(data), state='uploaded',
                     digest='sha256:'+hashlib.sha256(data).hexdigest())
        self.rows[tag][name] = asset
        self.data[asset['id']] = data
        return asset

    def upload(self, release, path):
        self.events.append(('upload', release['tag_name'], path.name))
        if path.name in self.rows[release['tag_name']]:
            raise AssertionError('unexpected overwrite attempt')
        self.add(release['tag_name'], path.name, Path(path).read_bytes())
        if self.upload_collision:
            raise transport.TransportError('simulated_concurrent_upload')

    def download(self, asset, destination):
        self.events.append(('download', asset['name']))
        with Path(destination).open('xb') as output:
            output.write(self.data[asset['id']])

    def publish(self, release):
        raise AssertionError('publication is forbidden')


class ParkTransportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.directory = self.root/'cipher'
        self.directory.mkdir()
        self.backend = FakeBackend()
        self.tag = transport.tag_for('DR')
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        validators = types.SimpleNamespace(validate_bundle=lambda p, c: self.report(p, c, 'checkpoints'),
                                          validate_candidate=lambda p, c: self.report(p, c, 'candidate'))
        self.module = patch.dict('sys.modules', {'park_sojeong_checkpoint': validators})
        self.module.start()
        self.addCleanup(self.module.stop)

    def report(self, path, course, kind):
        # Test only the transport's checks; the real ciphertext validators have
        # their own tests and are replaced here with a deterministic sentinel.
        if not Path(path).read_bytes().startswith(b'synthetic-cipher:'):
            raise ValueError('synthetic_invalid_ciphertext')
        match = transport.NAME_RE.fullmatch(Path(path).name)
        return dict(schema=transport.SCHEMAS[kind], lesson_id=match['lesson'],
                    run_id=match['run'], run_attempt=match['attempt'],
                    quality_approval=False, activation=False)

    def file(self, lesson='DR-025', run='123', kind='checkpoints', data=b'synthetic-cipher:a'):
        path = self.directory/f'{lesson}-r{run}-a1.park-{kind}.zip'
        path.write_bytes(data)
        return path

    def test_prepare_creates_only_the_new_draft_checkpoint_namespace(self):
        result = transport.prepare('DR', self.backend)
        self.assertEqual(result['tag'], 'park-sojeong-48k-20261130-v1-dr-checkpoints')
        self.assertEqual(set(self.backend.releases), {self.tag})
        self.assertTrue(self.backend.releases[self.tag]['draft'])
        self.assertFalse(self.backend.releases[self.tag]['prerelease'])
        self.assertEqual(transport.tag_for('DR', 'candidate'),
                         'park-sojeong-48k-20261130-v1-dr-candidates')
        for kind in ('final', 'publish', 'eager', 'single_pass'):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                transport.tag_for('DR', kind)

    def test_upload_verifies_readback_and_identical_retry_skips(self):
        path = self.file()
        first = transport.upload_directory(self.directory, 'DR', self.backend)
        second = transport.upload_directory(self.directory, 'DR', self.backend)
        self.assertEqual((first['uploaded'], second['uploaded'], second['skipped']), (1, 0, 1))
        self.assertEqual(sum(event[0] == 'upload' for event in self.backend.events), 1)
        self.assertEqual(sum(event[0] == 'download' for event in self.backend.events), 2)
        self.assertFalse(first['quality_approval'])
        self.assertFalse(first['activation'])
        self.assertEqual(next(iter(self.backend.data.values())), path.read_bytes())

    def test_different_bytes_under_same_name_are_never_overwritten(self):
        path = self.file()
        old = path.read_bytes()
        transport.upload_directory(self.directory, 'DR', self.backend)
        path.write_bytes(b'synthetic-cipher:b')
        with self.assertRaisesRegex(ValueError, 'immutable_asset_collision'):
            transport.upload_directory(self.directory, 'DR', self.backend)
        self.assertEqual(next(iter(self.backend.data.values())), old)
        self.assertEqual(sum(event[0] == 'upload' for event in self.backend.events), 1)

    def test_all_local_files_are_validated_before_any_remote_call(self):
        self.file(run='123')
        self.file(run='124', data=b'not ciphertext')
        with self.assertRaisesRegex(ValueError, 'synthetic_invalid_ciphertext'):
            transport.upload_directory(self.directory, 'DR', self.backend)
        self.assertEqual(self.backend.events, [])

    def test_validated_snapshot_survives_later_source_path_replacement(self):
        path = self.file()
        original = path.read_bytes()
        self.backend.after_release = lambda: path.write_bytes(b'private plaintext replacement')
        transport.upload_directory(self.directory, 'DR', self.backend)
        self.assertEqual(next(iter(self.backend.data.values())), original)

    def test_concurrent_identical_upload_is_reconciled_without_clobber(self):
        self.file()
        self.backend.upload_collision = True
        result = transport.upload_directory(self.directory, 'DR', self.backend)
        self.assertEqual((result['uploaded'], result['skipped']), (0, 1))
        self.assertEqual(len(self.backend.data), 1)

    def test_old_other_course_and_candidate_names_cannot_enter_checkpoint_namespace(self):
        names = ['DR-025-s000-r123-a1.zip', 'TB-001-r123-a1.park-checkpoints.zip',
                 'DR-025-r123-a1.park-candidate.zip', 'DR-025-r0-a1.park-checkpoints.zip',
                 'DR-079-r123-a1.park-checkpoints.zip', 'index.json']
        for name in names:
            path = self.directory/name
            path.write_bytes(b'synthetic-cipher:a')
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'park_asset_scope'):
                transport.upload_directory(self.directory, 'DR', self.backend)
            path.unlink()
        self.assertEqual(self.backend.events, [])

    def test_symlinks_and_subdirectories_are_rejected_before_network(self):
        target = self.root/'target'
        target.write_bytes(b'synthetic-cipher:a')
        link = self.directory/'DR-025-r123-a1.park-checkpoints.zip'
        link.symlink_to(target)
        with self.assertRaisesRegex(ValueError, 'upload_files'):
            transport.upload_directory(self.directory, 'DR', self.backend)
        link.unlink()
        link.mkdir()
        with self.assertRaisesRegex(ValueError, 'upload_files'):
            transport.upload_directory(self.directory, 'DR', self.backend)
        self.assertEqual(self.backend.events, [])

    def test_report_approval_or_identity_changes_are_refused_before_network(self):
        self.file()
        original = self.report
        for change in [dict(quality_approval=True), dict(activation=True),
                       dict(quality_approval=0), dict(run_id='456'), dict(lesson_id='DR-026'),
                       dict(schema='bora-fp32-checkpoint/v1')]:
            with self.subTest(change=change), \
                    patch.object(self, 'report', side_effect=lambda p, c, k: dict(original(p, c, k), **change)), \
                    self.assertRaisesRegex(ValueError, 'park_bundle_public_identity'):
                transport.upload_directory(self.directory, 'DR', self.backend)
        self.assertEqual(self.backend.events, [])

    def test_existing_published_namespace_is_refused(self):
        self.file()
        self.backend.create(self.tag)['draft'] = False
        with self.assertRaisesRegex(ValueError, 'park_release_must_be_draft'):
            transport.prepare('DR', self.backend)
        with self.assertRaisesRegex(ValueError, 'park_release_must_be_draft'):
            transport.upload_directory(self.directory, 'DR', self.backend)
        with self.assertRaisesRegex(ValueError, 'park_release_must_be_draft'):
            transport.download_lesson('DR-025', self.root/'out', 'DR', self.backend)
        self.assertFalse(any(event[0] == 'upload' for event in self.backend.events))

    def test_contaminated_remote_inventory_never_falls_back_to_fp32(self):
        self.backend.add(self.tag, 'DR-025-s000-r123-a1.zip', b'old FP32')
        with self.assertRaisesRegex(ValueError, 'park_asset_scope'):
            transport.download_lesson('DR-025', self.root/'out', 'DR', self.backend)
        self.assertFalse(any(event[0] == 'download' for event in self.backend.events))

    def test_download_selects_exact_lesson_and_validates_before_commit(self):
        expected = 'DR-025-r123-a1.park-checkpoints.zip'
        other = 'DR-026-r123-a1.park-checkpoints.zip'
        self.backend.add(self.tag, expected, b'synthetic-cipher:a')
        self.backend.add(self.tag, other, b'synthetic-cipher:b')
        result = transport.download_lesson('DR-025', self.root/'out', 'DR', self.backend)
        self.assertEqual(result['downloaded'], 1)
        self.assertEqual([path.name for path in (self.root/'out').iterdir()], [expected])
        repeated = transport.download_lesson('DR-025', self.root/'out', 'DR', self.backend)
        self.assertEqual((repeated['downloaded'], repeated['skipped']), (0, 1))
        self.assertFalse(any(event == ('download', other) for event in self.backend.events))

    def test_invalid_remote_bytes_and_digest_are_not_committed(self):
        name = 'DR-025-r123-a1.park-checkpoints.zip'
        asset = self.backend.add(self.tag, name, b'private plaintext')
        with self.assertRaisesRegex(ValueError, 'synthetic_invalid_ciphertext'):
            transport.download_lesson('DR-025', self.root/'out', 'DR', self.backend)
        self.assertFalse((self.root/'out'/name).exists())
        self.backend.data[asset['id']] = b'synthetic-cipher:a'
        asset['size'] = len(self.backend.data[asset['id']])
        with self.assertRaisesRegex(ValueError, 'download_digest'):
            transport.download_lesson('DR-025', self.root/'out', 'DR', self.backend)
        self.assertFalse((self.root/'out'/name).exists())

    def test_local_download_collision_preserves_previous_bytes(self):
        name = 'DR-025-r123-a1.park-checkpoints.zip'
        self.backend.add(self.tag, name, b'synthetic-cipher:a')
        out = self.root/'out'
        out.mkdir()
        target = out/name
        target.write_bytes(b'synthetic-cipher:b')
        with self.assertRaisesRegex(ValueError, 'immutable_asset_collision'):
            transport.download_lesson('DR-025', out, 'DR', self.backend)
        self.assertEqual(target.read_bytes(), b'synthetic-cipher:b')

    def test_candidate_requires_exact_lesson_and_separate_draft_tag(self):
        path = self.file(kind='candidate')
        result = transport.upload_candidate(self.directory, 'DR', 'DR-025', self.backend)
        self.assertEqual(result['status'], 'candidate_stored')
        self.assertFalse(result['activation'])
        self.assertFalse(result['quality_approval'])
        self.assertEqual(set(self.backend.releases), {transport.tag_for('DR', 'candidate')})
        self.assertEqual(next(iter(self.backend.rows.values())).keys(), {path.name})
        with self.assertRaisesRegex(ValueError, 'park_lesson_scope'):
            transport.upload_candidate(self.directory, 'DR', 'DR-026', self.backend)

    def test_empty_checkpoint_is_noop_but_empty_candidate_cannot_look_complete(self):
        self.assertEqual(transport.upload_directory(self.directory, 'DR', self.backend)['status'],
                         'nothing_to_upload')
        with self.assertRaisesRegex(ValueError, 'park_candidate_count'):
            transport.upload_candidate(self.directory, 'DR', 'DR-025', self.backend)
        self.assertEqual(self.backend.events, [])

    def test_key_or_wrong_repository_environment_is_refused_before_network(self):
        self.file()
        operations = [lambda: transport.prepare('DR', self.backend),
                      lambda: transport.upload_directory(self.directory, 'DR', self.backend),
                      lambda: transport.download_lesson('DR-025', self.root/'out', 'DR', self.backend),
                      lambda: transport.upload_candidate(self.directory, 'DR', 'DR-025', self.backend)]
        for environment in [{'ADMIN_LAW_PREMIUM_SOURCE_KEY_B64': ''},
                            {'ADMIN_LAW_PREMIUM_MEDIA_KEY_B64': 'synthetic'},
                            {'GITHUB_REPOSITORY': 'other/repository'}]:
            for operation in operations:
                with self.subTest(environment=list(environment)), patch.dict(os.environ, environment), \
                        self.assertRaises(ValueError):
                    operation()
        self.assertEqual(self.backend.events, [])

    def test_cli_has_no_publication_activation_tag_or_repository_override(self):
        for argv in [['publish'], ['activate'], ['prepare', '--course', 'DR', '--tag', 'old'],
                     ['prepare', '--course', 'DR', '--repo', 'other/repository']]:
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as raised:
                transport.main(argv)
            self.assertEqual(raised.exception.code, 2)


if __name__ == '__main__':
    unittest.main()
