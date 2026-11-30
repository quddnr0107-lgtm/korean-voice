"""Real local Git state with fake remote operations; no credentials or network."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import park_sojeong_private_git as private_git


class LocalGitBackend(private_git.PrivateGitBackend):
    """Keep Git's real index/commits; replace only the external command seam."""

    def __init__(self, root):
        # Deliberately bypass the production credential-reading constructor.
        self.checkout = Path(root) / 'checkout'
        self.checkout.mkdir(parents=True)
        self.env = {'PATH': os.defpath, 'LC_ALL': 'C', 'GIT_CONFIG_GLOBAL': os.devnull,
                    'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0'}
        self.commands, self.api_calls, self.lfs_stores = [], [], []
        self.remote_overrides, self.lfs_payloads = {}, {}
        self.reject_push = False
        self.after_add = None
        self.git('init', '-q')
        self.git('config', 'user.name', 'Synthetic Git Test')
        self.git('config', 'user.email', 'synthetic@example.invalid')
        self.git('commit', '-q', '--allow-empty', '-m', 'Synthetic base')

    def git(self, *arguments):
        if arguments[0] not in {'init', 'config', 'commit', 'add', 'rev-parse', 'show', 'diff', 'rm'}:
            raise AssertionError('Only local fixture Git operations are allowed')
        return subprocess.run(['git', *arguments], cwd=self.checkout, env=self.env,
                              capture_output=True, check=True, timeout=15).stdout

    def prepare(self, relative):
        private_git.validate_directory(relative)
        return self.git('rev-parse', 'HEAD').decode().strip()

    def api(self, suffix):
        self.api_calls.append(suffix)
        if not suffix.startswith('/git/commits/'):
            raise AssertionError('Unexpected remote API operation')
        return {'sha': suffix.removeprefix('/git/commits/')}

    def run(self, command, *, cwd=None, data=None, output=None, allowed=(0,)):
        self.commands.append(tuple(command))
        if command[0] != 'git':
            raise AssertionError('No gh or other external tool may run in these tests')
        if command[1] == 'push':
            if self.reject_push:
                result = subprocess.CompletedProcess(command, 1, b'', b'non-fast-forward')
                with patch.object(private_git.subprocess, 'run', return_value=result):
                    return super().run(command, cwd=cwd, data=data, output=output, allowed=allowed)
            return b''
        if command[1] == 'fetch':
            return b''
        if command[1] == 'show':
            name = command[2].rsplit('/', 1)[-1]
            raw = self.remote_overrides.get(name)
            if raw is None:
                raw = self.git('show', command[2])
            output.write(raw)
            return None
        if command[1] == '-c':
            if len(command) != 9 or command[3:8] != ['-c', 'lfs.skipdownloaderrors=false', 'lfs', 'smudge', '--']:
                raise AssertionError('Unexpected LFS command')
            if not command[2].startswith('lfs.storage='):
                raise AssertionError('LFS must name its independent storage')
            storage = Path(command[2].split('=', 1)[1])
            self.lfs_stores.append((storage, storage.exists(), data))
            storage.mkdir(parents=True, exist_ok=True)
            (storage / 'synthetic-cache-marker').write_bytes(b'fixture')
            output.write(self.lfs_payloads[command[-1].rsplit('/', 1)[-1]])
            return None
        if command[1] not in {'add', 'diff', 'commit', 'rev-parse'}:
            raise AssertionError('Unexpected Git command; remote execution is forbidden')
        result = super().run(command, cwd=cwd, data=data, output=output, allowed=allowed)
        if command[1] == 'add' and self.after_add is not None:
            self.after_add()
        return result


@unittest.skipUnless(shutil.which('git'), 'Synthetic local Git tests require Git')
class ParkPrivateGitTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {'PATH': os.defpath}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.relative = '/'.join((private_git.PRIVATE_ROOT, private_git.c.MIGRATION,
                                  'DR-025', 'a' * 64, 'b' * 64))
        source = self.root / 'verified-plaintext-fixture'
        source.mkdir()
        self.files = {}
        for name in sorted(private_git.NAMES):
            self.files[name] = source / name
            self.files[name].write_bytes(('synthetic-private-' + name).encode('ascii'))
        self.expected = {name: private_git.fingerprint(path) for name, path in self.files.items()}

    def backend(self, name='case'):
        return LocalGitBackend(self.root / name)

    def commit_file(self, backend, relative, raw):
        path = backend.checkout / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        backend.git('add', '--', relative)
        backend.git('commit', '-q', '-m', 'Synthetic existing file')
        return backend.git('rev-parse', 'HEAD').decode().strip()

    def pointer(self, name='audio.wav', *, digest=None, size=None):
        identity = self.expected[name]
        return ('version https://git-lfs.github.com/spec/v1\noid sha256:' +
                (identity['sha256'] if digest is None else digest) + '\nsize ' +
                str(identity['bytes'] if size is None else size) + '\n').encode('ascii')

    def test_new_candidate_adds_only_its_files_and_reads_back_exact_bytes(self):
        backend = self.backend()
        parent = backend.git('rev-parse', 'HEAD').decode().strip()
        result = backend.publish(self.relative, self.files)
        self.assertEqual(result['write_status'], 'appended')
        self.assertEqual(result['private_parent_commit'], parent)
        self.assertEqual(result['files'], self.expected)
        self.assertIs(result['remote_audio_bytes_readback_verified'], True)
        changes = backend.git('diff', '--name-status', 'HEAD^', 'HEAD').decode().splitlines()
        self.assertEqual(set(changes), {'A\t' + self.relative + '/' + name for name in self.files})
        self.assertIn(('git', 'push', 'origin', 'HEAD:refs/heads/' + private_git.PRIVATE_BRANCH), backend.commands)

    def test_existing_immutable_collision_preserves_old_bytes_and_commit(self):
        backend = self.backend()
        target = self.relative + '/audio.mp3'
        before = self.commit_file(backend, target, b'previous-immutable-audio')
        with self.assertRaisesRegex(ValueError, '^private_existing_immutable_file_differs$'):
            backend.publish(self.relative, self.files)
        self.assertEqual((backend.checkout / target).read_bytes(), b'previous-immutable-audio')
        self.assertEqual(backend.git('rev-parse', 'HEAD').decode().strip(), before)
        self.assertEqual(backend.commands, [])

    def test_identical_existing_retry_creates_no_commit_or_push(self):
        backend = self.backend()
        for name, source in self.files.items():
            self.commit_file(backend, self.relative + '/' + name, source.read_bytes())
        before = backend.git('rev-parse', 'HEAD').decode().strip()
        result = backend.publish(self.relative, self.files)
        self.assertEqual(result['write_status'], 'identical_existing_candidate')
        self.assertEqual(result['private_commit'], before)
        self.assertEqual(result['private_parent_commit'], before)
        self.assertEqual(result['files'], self.expected)
        self.assertTrue(backend.api_calls)
        self.assertFalse(any(cmd[1] in {'commit', 'push'} for cmd in backend.commands))

    def test_actual_modified_deleted_or_unrelated_added_index_entries_are_rejected(self):
        for operation in ('modified', 'deleted', 'unrelated-added'):
            with self.subTest(operation=operation):
                backend = self.backend(operation)
                before = self.commit_file(backend, 'preserved-legacy.bin', b'legacy')

                def inject():
                    if operation == 'deleted':
                        backend.git('rm', '--', 'preserved-legacy.bin')
                    else:
                        name = 'unrelated-new.bin' if operation == 'unrelated-added' else 'preserved-legacy.bin'
                        (backend.checkout / name).write_bytes(b'unexpected-change')
                        backend.git('add', '--', name)

                backend.after_add = inject
                with self.assertRaisesRegex(ValueError, '^private_append_only_staging$'):
                    backend.publish(self.relative, self.files)
                self.assertEqual(backend.git('rev-parse', 'HEAD').decode().strip(), before)
                self.assertFalse(any(cmd[1] in {'commit', 'push'} for cmd in backend.commands))
                self.assertEqual(backend.api_calls, [])

    def test_non_fast_forward_returncode_blocks_completion_and_readback(self):
        backend = self.backend()
        backend.reject_push = True
        with self.assertRaisesRegex(ValueError, '^private_git_operation_failed$'):
            backend.publish(self.relative, self.files)
        pushes = [cmd for cmd in backend.commands if cmd[1] == 'push']
        self.assertEqual(pushes, [('git', 'push', 'origin', 'HEAD:refs/heads/' + private_git.PRIVATE_BRANCH)])
        self.assertEqual(backend.api_calls, [])
        self.assertFalse(any(cmd[1] == 'fetch' for cmd in backend.commands))

    def test_remote_byte_mismatch_cannot_return_completed_receipt(self):
        backend = self.backend()
        backend.remote_overrides['audio.mp3'] = b'wrong-remote-audio'
        with self.assertRaisesRegex(ValueError, '^private_remote_bytes_changed$'):
            backend.publish(self.relative, self.files)
        self.assertTrue(any(cmd[1] == 'push' for cmd in backend.commands))
        self.assertEqual(len(backend.api_calls), 1)

    def test_valid_lfs_pointer_uses_a_fresh_store_for_every_readback(self):
        backend = self.backend()
        pointer = self.pointer()
        commit = self.commit_file(backend, self.relative + '/audio.wav', pointer)
        backend.lfs_payloads['audio.wav'] = self.files['audio.wav'].read_bytes()
        expected = {'audio.wav': self.expected['audio.wav']}
        for _ in range(2):
            self.assertEqual(backend.readback(commit, self.relative, expected), expected)
        self.assertEqual(len(backend.lfs_stores), 2)
        first, second = backend.lfs_stores
        self.assertNotEqual(first[0], second[0])
        for storage, previously_existed, received_pointer in backend.lfs_stores:
            self.assertFalse(previously_existed)
            self.assertEqual(received_pointer, pointer)
            self.assertEqual(storage.name, 'fresh-lfs')
            self.assertNotIn(backend.checkout, storage.parents)
            self.assertFalse(storage.exists())
        commands = [cmd for cmd in backend.commands if cmd[1] == '-c']
        self.assertEqual(len(commands), 2)
        self.assertTrue(all(cmd[3:8] == ('-c', 'lfs.skipdownloaderrors=false', 'lfs', 'smudge', '--')
                            for cmd in commands))

    def test_wrong_lfs_pointer_hash_or_size_is_rejected_before_smudge(self):
        for label, pointer in [('hash', self.pointer(digest='0' * 64)),
                               ('size', self.pointer(size=self.expected['audio.wav']['bytes'] + 1))]:
            with self.subTest(changed=label):
                backend = self.backend(label)
                commit = self.commit_file(backend, self.relative + '/audio.wav', pointer)
                with self.assertRaisesRegex(ValueError, '^private_lfs_pointer_changed$'):
                    backend.readback(commit, self.relative, {'audio.wav': self.expected['audio.wav']})
                self.assertEqual(backend.lfs_stores, [])

    def test_lfs_bytes_must_match_even_when_the_pointer_is_exact(self):
        backend = self.backend()
        commit = self.commit_file(backend, self.relative + '/audio.wav', self.pointer())
        backend.lfs_payloads['audio.wav'] = b'wrong-remote-lfs-object'
        with self.assertRaisesRegex(ValueError, '^private_remote_bytes_changed$'):
            backend.readback(commit, self.relative, {'audio.wav': self.expected['audio.wav']})
        self.assertEqual(len(backend.lfs_stores), 1)


if __name__ == '__main__':
    unittest.main()
