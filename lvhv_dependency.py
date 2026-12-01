"""Fetch only pinned LVHV client inputs; launches never fetch or update them."""
from __future__ import annotations
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile
from urllib.parse import urlsplit


class DependencyError(ValueError):
    pass


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def local_path(base, name):
    if not isinstance(name, str) or not name:
        raise DependencyError('Invalid dependency file path.')
    relative = PurePosixPath(name)
    if relative.is_absolute() or '..' in relative.parts or '\\' in name or str(relative) != name:
        raise DependencyError('Dependency paths must be relative, without traversal.')
    target = base / name
    cursor = target
    while cursor != base.parent:
        if cursor.is_symlink():
            raise DependencyError('Dependency files must not use symbolic links: ' + name)
        cursor = cursor.parent
    if not target.resolve().is_relative_to(base.resolve()):
        raise DependencyError('Dependency path escapes its directory: ' + name)
    return target


def validate_lock(spec):
    try:
        url = urlsplit(spec['repository'])
        valid = (url.scheme == 'https' and url.hostname == 'github.com' and
                 url.username is None and url.password is None and url.port is None and
                 not url.query and not url.fragment and
                 re.fullmatch(r'/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git', url.path))
        if not valid or not re.fullmatch(r'[0-9a-f]{40}', spec['revision']):
            raise ValueError
        if not spec['files'] or set(spec['files']) != set(spec['required_paths']):
            raise ValueError
        if 'commands.h' not in spec['files']:
            raise ValueError
        for name, record in spec['files'].items():
            path = PurePosixPath(name)
            if path.is_absolute() or '..' in path.parts or '\\' in name or str(path) != name:
                raise ValueError
            for key in ('sha256', 'upstream_sha256'):
                if not re.fullmatch(r'[0-9a-f]{64}', record[key]):
                    raise ValueError
        for patch in spec['patches']:
            path = PurePosixPath(patch['path'])
            if path.parts[:1] != ('patches',) or '..' in path.parts or '\\' in patch['path'] or str(path) != patch['path']:
                raise ValueError
            if not re.fullmatch(r'[0-9a-f]{64}', patch['sha256']):
                raise ValueError
    except (KeyError, TypeError, ValueError):
        raise DependencyError('Invalid pinned LVHVBox repository, revision, paths or checksums.') from None


def patch_errors(root, spec):
    errors = []
    for record in spec['patches']:
        path = local_path(root, record['path'])
        if not path.is_file() or sha256(path.read_bytes()) != record['sha256']:
            errors.append('LVHVBox: missing or modified commissioning patch: ' + record['path'])
    return errors


def file_state(path, spec):
    missing, modified = [], []
    if path.exists() and not path.is_dir():
        raise DependencyError('LVHVBox cache path is not a directory; preserved: ' + str(path))
    for name, record in spec['files'].items():
        file = local_path(path, name)
        if not file.exists():
            missing.append(name)
        elif not file.is_file() or sha256(file.read_bytes()) != record['sha256']:
            modified.append(name)
    return missing, modified


def source_errors(root, path, spec):
    errors = patch_errors(root, spec)
    missing, modified = file_state(path, spec)
    errors.extend('LVHVBox: missing ' + name + '; run python3 bootstrap.py' for name in missing)
    errors.extend('LVHVBox: checksum differs; local file preserved: ' + name for name in modified)
    return errors


def git(*args):
    try:
        return subprocess.run(
            ['git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.autocrlf=false',
             '-c', 'protocol.file.allow=never', '-c', 'protocol.ext.allow=never', *map(str, args)],
            check=True, capture_output=True, timeout=90,
            env=dict(os.environ, GIT_TERMINAL_PROMPT='0')).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise DependencyError('Pinned LVHVBox fetch/patch failed (' + type(error).__name__ +
                              '); check GitHub access and Git installation. Existing sources preserved.') from None


def ensure_sources(root, path, spec, *, offline=False, dry_run=False):
    validate_lock(spec)
    errors = patch_errors(root, spec)
    missing, modified = file_state(path, spec)
    if modified:
        errors.append('LVHVBox: local edits preserved; checksum differs: ' + ', '.join(modified))
    if errors:
        raise DependencyError('; '.join(errors))
    label = spec['repository'] + ' @ ' + spec['revision']
    if not missing:
        return 'Verified cached LVHVBox: ' + label + ' (no download)'
    if offline:
        raise DependencyError('LVHVBox cache incomplete in offline mode; run python3 bootstrap.py with GitHub access.')
    if dry_run:
        return 'Would fetch ' + str(len(missing)) + ' missing LVHVBox files from ' + label + (
            ' and apply locked source patches.' if spec['patches'] else '; no source patches.')

    # Fetch into an isolated bare repo; never checkout/run upstream build scripts.
    # Only the explicitly listed, checksum-verified blobs reach the local cache.
    with tempfile.TemporaryDirectory(prefix='.lvhv-bootstrap-', dir=root) as folder:
        repository = Path(folder) / 'repository.git'
        tree = Path(folder) / 'files'
        git('init', '--bare', '--template=', repository)
        git('-C', repository, 'fetch', '--depth=1', '--no-tags', '--no-recurse-submodules',
            spec['repository'], spec['revision'])
        if git('-C', repository, 'rev-parse', 'FETCH_HEAD').decode().strip() != spec['revision']:
            raise DependencyError('LVHVBox fetched revision does not match the lock.')
        for name, record in spec['files'].items():
            if git('-C', repository, 'cat-file', '-t', spec['revision'] + ':' + name).strip() != b'blob':
                raise DependencyError('Expected a regular upstream LVHVBox file: ' + name)
            data = git('-C', repository, 'show', spec['revision'] + ':' + name)
            if sha256(data) != record['upstream_sha256']:
                raise DependencyError('LVHVBox upstream checksum mismatch: ' + name)
            file = tree / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
        # Make patch paths relative to this staging tree even when bootstrap's
        # workspace is itself a Git checkout.
        git('init', '--template=', tree)
        for record in spec['patches']:
            patch = local_path(root, record['path'])
            if sha256(patch.read_bytes()) != record['sha256']:
                raise DependencyError('Commissioning patch changed during fetch.')
            git('-C', tree, 'apply', '--check', patch)
            git('-C', tree, 'apply', patch)
        for name, record in spec['files'].items():
            if sha256((tree / name).read_bytes()) != record['sha256']:
                raise DependencyError('Patched LVHVBox checksum mismatch: ' + name)

        # Recheck after download, preserving edits made while the network was busy.
        missing, modified = file_state(path, spec)
        if modified:
            raise DependencyError('LVHVBox changed during fetch; existing files preserved.')
        published = []
        try:
            for name in missing:
                target = local_path(path, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                # Atomic, exclusive publication: no partial file or replacement
                # of a file created since the recheck (same filesystem as root).
                os.link(tree / name, target)
                published.append((target, spec['files'][name]['sha256']))
            remaining, changed = file_state(path, spec)
            if remaining or changed:
                raise DependencyError('LVHVBox verification failed after installation.')
        except Exception:
            for target, expected in published:
                if target.is_file() and sha256(target.read_bytes()) == expected:
                    target.unlink()
            raise
    return 'Fetched and verified ' + str(len(missing)) + ' LVHVBox files: ' + label + (
        '; source patches applied.' if spec['patches'] else '; no source patches.')
