"""Append-only byte-verified delivery through the existing private Git target.

This module receives no production keys. It never creates a repository or branch,
overwrites an existing object, force-pushes, rebases, or changes old audio paths.
"""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import park_sojeong_contract as c
from park_sojeong_delivery import PRIVATE_REPO, PRIVATE_BRANCH, PRIVATE_ROOT, require_keyless

require = c.require
LFS_THRESHOLD = 100 * 1024 * 1024
NAMES = {'audio.wav', 'audio.mp3', 'manifest.json', 'provenance.json'}


def fingerprint(path):
    path = Path(path)
    digest = hashlib.sha256()
    size = 0
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            size += len(block); digest.update(block)
    return {'sha256': digest.hexdigest(), 'bytes': size}


def validate_directory(relative):
    pattern = re.escape(PRIVATE_ROOT + '/' + c.MIGRATION) + r'/((?:TB|RL|DR|MS)-[0-9]{3})/[0-9a-f]{64}/[0-9a-f]{64}'
    match = re.fullmatch(pattern, relative)
    require(match is not None, 'private_destination_scope')
    lesson = match[1]; prefix, number = lesson.split('-')
    require(1 <= int(number) <= c.LIMITS[prefix], 'private_destination_lesson')


class PrivateGitBackend:
    def __init__(self, checkout):
        require_keyless()
        require(os.environ.get('GH_TOKEN') and not os.environ.get('GITHUB_TOKEN'), 'private_destination_token_scope')
        require(shutil.which('git') and shutil.which('gh'), 'private_git_tools_missing')
        self.checkout = Path(checkout).absolute()
        require(not self.checkout.exists() and not any(p.is_symlink() for p in (self.checkout, *self.checkout.parents)),
                'private_checkout_must_be_new')
        names = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'SSL_CERT_FILE', 'SSL_CERT_DIR',
                 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy')
        self.env = {k: v for k, v in os.environ.items() if k in names}
        self.env.update(GH_TOKEN=os.environ['GH_TOKEN'], GH_HOST='github.com', GH_PROMPT_DISABLED='1',
                        GH_NO_UPDATE_NOTIFIER='1', GH_NO_EXTENSION_UPDATE_NOTIFIER='1', GIT_TERMINAL_PROMPT='0')

    def run(self, command, *, cwd=None, data=None, output=None, allowed=(0,)):
        require_keyless()
        try:
            result = subprocess.run(command, cwd=cwd, input=data, stdout=output or subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=self.env, timeout=1200)
        except (OSError, subprocess.SubprocessError):
            raise ValueError('private_git_operation_failed') from None
        require(result.returncode in allowed, 'private_git_operation_failed')
        return result.stdout

    def api(self, suffix):
        return c.parse(self.run(['gh', 'api', '/repos/' + PRIVATE_REPO + suffix]))

    def prepare(self, relative):
        validate_directory(relative)
        info = self.api('')
        require(info.get('full_name') == PRIVATE_REPO and info.get('private') is True
                and info.get('permissions', {}).get('push') is True, 'private_destination_not_authorized')
        # The existing branch must already exist; there is no create-branch path.
        branch = self.api('/branches/' + PRIVATE_BRANCH.replace('/', '%2F'))
        require(branch.get('name') == PRIVATE_BRANCH and re.fullmatch('[0-9a-f]{40}', branch.get('commit', {}).get('sha', '')),
                'private_existing_branch_required')
        self.run(['gh', 'auth', 'setup-git'])
        self.run(['git', 'clone', '--filter=blob:none', '--no-checkout', '--single-branch', '--depth=1',
                  '--branch', PRIVATE_BRANCH, 'https://github.com/' + PRIVATE_REPO + '.git', str(self.checkout)])
        self.run(['git', 'sparse-checkout', 'init', '--no-cone'], cwd=self.checkout)
        parts = relative.split('/')
        attributes = ['/.gitattributes'] + ['/' + '/'.join(parts[:i]) + '/.gitattributes' for i in range(1, len(parts) + 1)]
        patterns = '\n'.join(attributes + ['/' + relative + '/']) + '\n'
        self.run(['git', 'sparse-checkout', 'set', '--no-cone', '--stdin'], cwd=self.checkout, data=patterns.encode())
        self.run(['git', 'checkout', PRIVATE_BRANCH], cwd=self.checkout)
        self.run(['git', 'lfs', 'install', '--local'], cwd=self.checkout)
        self.run(['git', 'lfs', 'pull', '--include=' + relative + '/*'], cwd=self.checkout)
        self.run(['git', 'config', 'user.name', 'github-actions'], cwd=self.checkout)
        self.run(['git', 'config', 'user.email', 'github-actions@users.noreply.github.com'], cwd=self.checkout)
        require(self.run(['git', 'status', '--porcelain'], cwd=self.checkout).strip() == b'', 'private_checkout_not_clean')
        parent = self.run(['git', 'rev-parse', 'HEAD'], cwd=self.checkout).decode().strip()
        require(re.fullmatch('[0-9a-f]{40}', parent), 'private_parent_commit')
        return parent

    def readback(self, commit, relative, expected):
        """Read the remote commit and actual LFS object bytes, not our worktree."""
        require(re.fullmatch('[0-9a-f]{40}', commit), 'private_readback_commit')
        remote = self.api('/git/commits/' + commit)
        require(remote.get('sha') == commit, 'private_remote_commit_missing')
        self.run(['git', 'fetch', '--depth=1', 'origin', commit], cwd=self.checkout)
        rows = {}
        with tempfile.TemporaryDirectory(prefix='park-private-readback-') as temporary:
            # A fresh LFS store forces a remote object fetch. The producer's
            # upload cache cannot serve as evidence of successful remote storage.
            fresh_lfs = Path(temporary) / 'fresh-lfs'
            for name, identity in sorted(expected.items()):
                path = Path(temporary) / name
                with path.open('xb') as target:
                    os.chmod(path, 0o600)
                    self.run(['git', 'show', commit + ':' + relative + '/' + name], cwd=self.checkout, output=target)
                if path.stat().st_size < 1024 and path.read_bytes().startswith(b'version https://git-lfs.github.com/spec/v1\n'):
                    pointer = path.read_bytes()
                    expected_pointer = ('version https://git-lfs.github.com/spec/v1\noid sha256:' + identity['sha256'] +
                                        '\nsize ' + str(identity['bytes']) + '\n').encode()
                    require(pointer == expected_pointer, 'private_lfs_pointer_changed')
                    with path.open('wb') as target:
                        self.run(['git', '-c', 'lfs.storage=' + str(fresh_lfs), '-c',
                                  'lfs.skipdownloaderrors=false', 'lfs', 'smudge', '--', relative + '/' + name], cwd=self.checkout,
                                 data=pointer, output=target)
                require(fingerprint(path) == identity, 'private_remote_bytes_changed')
                rows[name] = identity
        return rows

    def publish(self, relative, files):
        require_keyless(); validate_directory(relative)
        require(set(files) == NAMES and all(Path(p).is_file() and not Path(p).is_symlink() for p in files.values()),
                'private_exact_file_inventory')
        expected = {name: fingerprint(path) for name, path in files.items()}
        parent = self.prepare(relative)
        target = self.checkout / relative
        require(not any(p.is_symlink() for p in (target, *target.parents)), 'private_destination_symlink')
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
        require({p.name for p in target.iterdir()} <= NAMES | {'.gitattributes'}, 'private_destination_existing_inventory')
        for name, source in sorted(files.items()):
            path = target / name
            if path.exists():
                require(path.is_file() and not path.is_symlink() and fingerprint(path) == expected[name],
                        'private_existing_immutable_file_differs')
            else:
                with Path(source).open('rb') as incoming, path.open('xb') as out:
                    os.chmod(path, 0o600)
                    shutil.copyfileobj(incoming, out, 1024 * 1024)
                    out.flush(); os.fsync(out.fileno())
                require(fingerprint(path) == expected[name], 'private_local_copy_changed')
        large = sorted(name for name, row in expected.items() if row['bytes'] > LFS_THRESHOLD)
        attributes = target / '.gitattributes'
        if large:
            desired = ''.join(name + ' filter=lfs diff=lfs merge=lfs -text\n' for name in large).encode()
            require(not attributes.exists() or attributes.is_file() and not attributes.is_symlink()
                    and attributes.read_bytes() == desired, 'private_existing_attributes_differ')
            if not attributes.exists():
                c.atomic(attributes, desired)
        paths = [relative + '/' + name for name in sorted(files)]
        if attributes.exists():
            require(attributes.is_file() and not attributes.is_symlink(), 'private_attributes_symlink')
            paths.append(relative + '/.gitattributes')
        self.run(['git', 'add', '--sparse', '--', *paths], cwd=self.checkout)
        staged = self.run(['git', 'diff', '--cached', '--name-status'], cwd=self.checkout).decode().splitlines()
        require(all(line.startswith('A\t') and line[2:] in paths for line in staged), 'private_append_only_staging')
        if staged:
            self.run(['git', 'commit', '-m', 'Store unapproved Park Sojeong candidate ' + relative.split('/')[-3]], cwd=self.checkout)
            commit = self.run(['git', 'rev-parse', 'HEAD'], cwd=self.checkout).decode().strip()
            require(self.run(['git', 'rev-parse', 'HEAD^'], cwd=self.checkout).decode().strip() == parent,
                    'private_commit_parent_changed')
            # Ordinary fast-forward push rejects a changed branch. Never force,
            # rebase, delete, or silently replace somebody else's commit.
            self.run(['git', 'push', 'origin', 'HEAD:refs/heads/' + PRIVATE_BRANCH], cwd=self.checkout)
            status = 'appended'
        else:
            commit, status = parent, 'identical_existing_candidate'
        rows = self.readback(commit, relative, expected)
        return {'private_commit': commit, 'private_parent_commit': parent, 'write_status': status,
                'files': rows, 'remote_audio_bytes_readback_verified': True}
