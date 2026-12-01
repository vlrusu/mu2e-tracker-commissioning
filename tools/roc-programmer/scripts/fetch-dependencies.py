#!/usr/bin/env python3
"""Fetch the recorded dependency sources into NEW directories; never build or use hardware."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess


def main():
    package = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--destination', type=Path, default=package / '_deps' / 'srcs')
    parser.add_argument('--fetch', action='store_true', help='perform the printed plan (default: preview)')
    args = parser.parse_args()
    manifest = json.loads((package / 'dependencies' / 'sources.json').read_text())
    destination = args.destination.resolve()
    plan = []
    for repo in manifest['repositories']:
        name, url, commit = repo['name'], repo['url'], repo['commit']
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', name) or not re.fullmatch(r'[0-9a-f]{40}', commit):
            parser.error('Invalid repository name or commit in manifest')
        if url != 'https://github.com/Mu2e/' + name + '.git':
            parser.error('Unexpected repository URL in manifest')
        target = destination / name
        if target.exists():
            parser.error('Refusing existing checkout: ' + str(target) + '; choose a new destination')
        steps = [
            ['git', 'clone', '--no-checkout', url, str(target)],
            ['git', '-C', str(target), 'checkout', '--detach', commit],
        ]
        if 'patch' in repo:
            patch = (package / 'dependencies' / repo['patch']).resolve()
            if not patch.is_relative_to((package / 'dependencies').resolve()):
                parser.error('Patch outside dependencies directory')
            if hashlib.sha256(patch.read_bytes()).hexdigest() != repo['patch_sha256']:
                parser.error('Patch checksum mismatch: ' + str(patch))
            steps += [
                ['git', '-C', str(target), 'apply', '--check', str(patch)],
                ['git', '-C', str(target), 'apply', str(patch)],
            ]
        plan += steps
    for step in plan:
        print(shlex.join(step), flush=True)
    if not args.fetch:
        print('\nPreview only. Add --fetch to download sources; nothing is built or installed.')
        return
    destination.mkdir(parents=True, exist_ok=True)
    for step in plan:
        subprocess.run(step, check=True)
    print('\nSources ready. Configure/build dependencies in your OTS/artdaq environment; see BUILDING.md.')


if __name__ == '__main__':
    main()
