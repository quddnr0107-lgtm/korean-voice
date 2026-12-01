"""Keyless immutable transport for encrypted, unapproved Park Sojeong assets.

The existing backend supplies authenticated HTTPS. This module has no publish,
activation, deletion, clobber, arbitrary repository, or arbitrary tag operation.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import tempfile

import transport as legacy


KINDS = ('checkpoints', 'candidate')
SCHEMAS = {'checkpoints': 'park-sojeong-checkpoint-bundle/v1',
           'candidate': 'park-sojeong-candidate-bundle/v2'}
NAME_RE = re.compile(
    r'(?P<lesson>(?:TB|RL|DR|MS)-[0-9]{3})-r(?P<run>[1-9][0-9]{0,19})'
    r'-a(?P<attempt>[1-9][0-9]{0,9})(?:-s(?P<snapshot>[a-f0-9]{64}))?'
    r'\.park-(?P<kind>checkpoints|candidate)\.zip')
require = legacy.require
TransportError = legacy.TransportError


def tag_for(course, kind='checkpoints'):
    legacy.course_ids(course)
    require(kind in KINDS, 'park_transport_kind')
    suffix = 'candidates' if kind == 'candidate' else 'checkpoints'
    return f'park-sojeong-48k-20261130-v1-{course.lower()}-{suffix}'


def _name(name, course, kind):
    match = NAME_RE.fullmatch(name)
    require(match is not None and match['kind'] == kind
            and match['lesson'] in legacy.course_ids(course)
            and (kind == 'checkpoints' or match['snapshot'] is None), 'park_asset_scope')
    return match


def _validate(path, course, kind):
    path = legacy._safe(path)
    require(path.is_file() and 0 < path.stat().st_size <= legacy.MAX_BUNDLE,
            'park_bundle_file')
    match = _name(path.name, course, kind)
    if match['snapshot'] is not None:
        require(legacy._sha(path) == match['snapshot'], 'checkpoint_snapshot_digest')
    from park_sojeong_checkpoint import validate_bundle, validate_candidate
    report = (validate_bundle if kind == 'checkpoints' else validate_candidate)(path, course)
    require(isinstance(report, dict) and report.get('schema') == SCHEMAS[kind]
            and report.get('lesson_id') == match['lesson']
            and report.get('run_id') == match['run']
            and report.get('run_attempt') == match['attempt']
            and report.get('quality_approval') is False
            and report.get('activation') is False, 'park_bundle_public_identity')
    return report


def _draft(backend, course, kind, create=False):
    release = legacy._release(backend, tag_for(course, kind), create=create)
    if release is not None:
        require(release.get('draft') is True and release.get('prerelease') is False,
                'park_release_must_be_draft')
    return release


def _assets(backend, release, course, kind):
    require(isinstance(release, dict) and release.get('tag_name') == tag_for(course, kind)
            and release.get('draft') is True and release.get('prerelease') is False,
            'park_release_must_be_draft')
    assets = legacy._assets(backend, release)
    for name in assets:
        _name(name, course, kind)
    return assets


def _same_remote(backend, asset, local):
    legacy._same_remote(backend, asset, local)
    if asset.get('digest') is not None:
        require(asset['digest'] == 'sha256:' + legacy._sha(local), 'immutable_asset_digest')


def _put(backend, release, path, assets, course, kind):
    existing = assets.get(path.name)
    if existing is not None:
        _same_remote(backend, existing, path)
        return False
    try:
        backend.upload(release, path)
    except TransportError:
        current = _assets(backend, _draft(backend, course, kind), course, kind)
        require(path.name in current, 'asset_upload_failed')
        _same_remote(backend, current[path.name], path)
        assets.update(current)
        return False
    current = _assets(backend, _draft(backend, course, kind), course, kind)
    require(path.name in current, 'asset_upload_missing')
    _same_remote(backend, current[path.name], path)
    assets.update(current)
    return True


def prepare(course, backend=None):
    legacy.assert_keyless()
    tag_for(course)
    backend = backend or legacy.GitHubBackend()
    release = _draft(backend, course, 'checkpoints', create=True)
    _assets(backend, release, course, 'checkpoints')
    return dict(status='ready', course=course, tag=release['tag_name'])


def _resume_snapshot(path, destination, course):
    """Commit the already read-back ciphertext; never overwrite local history."""
    target = legacy._safe(destination / path.name)
    if target.exists():
        _validate(target, course, 'checkpoints')
        require(legacy._sha(target) == legacy._sha(path), 'local_resume_collision')
        return
    # The temporary file is on the destination filesystem so link() is atomic.
    with tempfile.TemporaryDirectory(prefix='.park-resume-', dir=destination) as temporary:
        pending = Path(temporary) / path.name
        with path.open('rb') as source, pending.open('xb') as output:
            os.chmod(pending, 0o600)
            while block := source.read(1024 * 1024):
                output.write(block)
            output.flush()
            os.fsync(output.fileno())
        _validate(pending, course, 'checkpoints')
        require(legacy._sha(pending) == legacy._sha(path), 'local_resume_copy_changed')
        try:
            os.link(pending, target)
        except FileExistsError:
            _validate(target, course, 'checkpoints')
            require(legacy._sha(target) == legacy._sha(path), 'local_resume_collision')


def _upload(directory, course, kind, lesson_id=None, backend=None, resume_dir=None):
    legacy.assert_keyless()
    tag_for(course, kind)
    if lesson_id is not None:
        legacy._lesson(lesson_id, course)
    directory = legacy._safe(directory)
    require(directory.is_dir(), 'upload_directory')
    destination = None
    if resume_dir is not None:
        require(kind == 'checkpoints' and lesson_id is not None, 'resume_requires_checkpoint_lesson')
        destination = legacy._safe(resume_dir)
        require(destination != directory and not destination.is_relative_to(directory)
                and not directory.is_relative_to(destination), 'resume_directory_overlap')
        require(not destination.exists() or destination.is_dir(), 'resume_directory')
    files = sorted(directory.iterdir())
    require(all(path.is_file() and not path.is_symlink() for path in files), 'upload_files')
    if kind == 'candidate':
        require(lesson_id is not None and len(files) == 1, 'park_candidate_count')
    if not files:
        return dict(status='nothing_to_upload', uploaded=0, skipped=0)
    # Freeze the bytes we validate and send. A caller cannot replace a checked
    # path with plaintext or another generation while a network call is pending.
    with tempfile.TemporaryDirectory(prefix='park-transport-snapshot-') as temporary:
        snapshots = []
        for source in files:
            match = _name(source.name, course, kind)
            require(lesson_id is None or match['lesson'] == lesson_id, 'park_lesson_scope')
            require(0 < source.stat().st_size <= legacy.MAX_BUNDLE, 'park_bundle_file')
            target = Path(temporary) / source.name
            with source.open('rb') as input_file, target.open('xb') as output:
                os.chmod(target, 0o600)
                remaining = legacy.MAX_BUNDLE + 1
                while remaining:
                    block = input_file.read(min(1024 * 1024, remaining))
                    if not block:
                        break
                    output.write(block)
                    remaining -= len(block)
                require(remaining > 0, 'park_bundle_file')
            _validate(target, course, kind)
            snapshots.append(target)
        # No remote mutation or backend construction precedes complete validation.
        backend = backend or legacy.GitHubBackend()
        release = _draft(backend, course, kind, create=True)
        assets = _assets(backend, release, course, kind)
        added = sum(_put(backend, release, path, assets, course, kind) for path in snapshots)
        if destination is not None:
            destination.mkdir(parents=True, exist_ok=True, mode=0o700)
            # No next unit may see this prefix until every remote byte has been
            # read back and compared. Failed uploads leave the outbox untouched.
            for path in snapshots:
                _resume_snapshot(path, destination, course)
            # A source path could have changed during a network request. Never
            # delete replacement bytes or use them as an authenticated prefix.
            require(all(source.is_file() and not source.is_symlink()
                        and legacy._sha(source) == legacy._sha(snapshot)
                        for source, snapshot in zip(files, snapshots)), 'upload_source_changed_before_resume')
            for source in files:
                source.unlink()
    return dict(status='candidate_stored' if kind == 'candidate' else 'uploaded',
                course=course, uploaded=added, skipped=len(files)-added,
                quality_approval=False, activation=False)


def upload_directory(directory, course, backend=None):
    return _upload(directory, course, 'checkpoints', backend=backend)


def upload_and_resume(directory, course, lesson_id, resume_dir, backend=None):
    return _upload(directory, course, 'checkpoints', lesson_id=lesson_id,
                   backend=backend, resume_dir=resume_dir)


def upload_candidate(directory, course, lesson_id, backend=None):
    return _upload(directory, course, 'candidate', lesson_id=lesson_id, backend=backend)


def download_lesson(lesson_id, out, course, backend=None):
    legacy.assert_keyless()
    legacy._lesson(lesson_id, course)
    backend = backend or legacy.GitHubBackend()
    destination = legacy._safe(out)
    require(not destination.exists() or destination.is_dir(), 'download_directory')
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    release = _draft(backend, course, 'checkpoints')
    if release is None:
        return dict(status='no_checkpoints', lesson_id=lesson_id, downloaded=0, skipped=0)
    assets = _assets(backend, release, course, 'checkpoints')
    selected = [asset for name, asset in sorted(assets.items())
                if _name(name, course, 'checkpoints')['lesson'] == lesson_id]
    downloaded = skipped = 0
    for asset in selected:
        target = legacy._safe(destination / asset['name'])
        if target.exists():
            _validate(target, course, 'checkpoints')
            _same_remote(backend, asset, target)
            skipped += 1
            continue
        with tempfile.TemporaryDirectory(prefix='.park-download-', dir=destination) as temporary:
            local = Path(temporary) / asset['name']
            backend.download(asset, local)
            require(local.stat().st_size == asset['size'], 'download_size')
            _validate(local, course, 'checkpoints')
            if asset.get('digest') is not None:
                require(asset['digest'] == 'sha256:' + legacy._sha(local), 'download_digest')
            try:
                os.link(local, target)
            except FileExistsError:
                _validate(target, course, 'checkpoints')
                require(legacy._sha(target) == legacy._sha(local), 'local_download_collision')
                skipped += 1
            else:
                os.chmod(target, 0o600)
                downloaded += 1
    return dict(status='downloaded', lesson_id=lesson_id, downloaded=downloaded, skipped=skipped)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    prepare_parser = commands.add_parser('prepare')
    prepare_parser.add_argument('--course', required=True, choices=tuple(legacy.COURSES))
    download_parser = commands.add_parser('download')
    download_parser.add_argument('--course', required=True, choices=tuple(legacy.COURSES))
    download_parser.add_argument('--lesson', required=True)
    download_parser.add_argument('--out', type=Path, required=True)
    upload_parser = commands.add_parser('upload')
    upload_parser.add_argument('--course', required=True, choices=tuple(legacy.COURSES))
    upload_parser.add_argument('--directory', type=Path, required=True)
    upload_parser.add_argument('--lesson')
    upload_parser.add_argument('--resume-out', type=Path)
    candidate_parser = commands.add_parser('candidate')
    candidate_parser.add_argument('--course', required=True, choices=tuple(legacy.COURSES))
    candidate_parser.add_argument('--lesson', required=True)
    candidate_parser.add_argument('--directory', type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == 'prepare':
        report = prepare(args.course)
    elif args.command == 'download':
        report = download_lesson(args.lesson, args.out, args.course)
    elif args.command == 'upload':
        require((args.lesson is None) == (args.resume_out is None), 'resume_requires_checkpoint_lesson')
        report = (upload_directory(args.directory, args.course) if args.resume_out is None else
                  upload_and_resume(args.directory, args.course, args.lesson, args.resume_out))
    else:
        report = upload_candidate(args.directory, args.course, args.lesson)
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
