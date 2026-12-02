"""Select CI coverage from a complete Git diff; uncertain inputs use the full matrix."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess


ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ('ubuntu-latest', 'macos-latest', 'windows-latest')
PYTHONS = ('3.10', '3.14')
FULL_PREFIXES = (
    'src/inspan/core/', 'src/inspan/ai/', 'src/inspan/intake/',
    'src/inspan/code/', 'schemas/', 'tools/', '.github/workflows/',
)
FULL_FILES = {
    'src/inspan/__init__.py', 'src/inspan/cli/setup.py',
    'requirements.txt', 'pyproject.toml', 'MANIFEST.in', 'LICENSE', '.gitattributes',
    'tests/http_support.py', 'tests/test_http_support.py',
}
# A regression test for persistence or portability deserves every supported environment too.
FULL_TEST_PREFIXES = tuple('tests/test_' + name for name in (
    'apply', 'approval', 'recovery', 'journal', 'history', 'model_store',
    'rollback', 'erasure', 'repair', 'migration', 'git_', 'portable',
    'cli_encoding', 'init_adapter', 'source_scan', 'scanner', 'test_runs',
))
DOC_PREFIXES = ('docs/', 'agents/', 'adapters/', 'guide/', 'assets/', 'docs_theme/')
DOC_FILES = {'README.md', 'README.ko.md', 'CONTRIBUTING.md', 'AGENTS.md', 'CLAUDE.md', 'mkdocs.yml'}


def plan_for_paths(paths, *, force_full=False, reason=None):
    paths = sorted(set(paths))
    if force_full or not paths:
        level = 'full'
        reason = reason or 'Manual run or unavailable change history'
    elif any(path in FULL_FILES or path.startswith(FULL_PREFIXES + FULL_TEST_PREFIXES) for path in paths):
        level, reason = 'full', 'Version, persistence, platform, packaging or CI changes'
    elif all(path in DOC_FILES or path.startswith(DOC_PREFIXES) for path in paths):
        level, reason = 'docs', 'Only documentation or bundled host instructions changed'
    elif all(path.startswith(('src/', 'tests/')) or path in DOC_FILES or path.startswith(DOC_PREFIXES)
             for path in paths):
        level, reason = 'standard', 'Ordinary source or test changes'
    else:
        level, reason = 'full', 'Unclassified changes require complete coverage'
    if level == 'full':
        matrix = [dict(os=os_name, python=python, suite='full', label='Full')
                  for os_name in PLATFORMS for python in PYTHONS]
    elif level == 'standard':
        matrix = [dict(os='ubuntu-latest', python=python, suite='full', label='Full') for python in PYTHONS]
        matrix += [dict(os=os_name, python='3.14', suite='native', label='Native')
                   for os_name in PLATFORMS[1:]]
    else:
        matrix = [dict(os='ubuntu-latest', python='3.10', suite='docs', label='Docs')]
    return dict(level=level, reason=reason, paths=paths, matrix={'include': matrix})


def _git(root, *args):
    return subprocess.check_output(['git', *args], cwd=root, stderr=subprocess.PIPE)


def event_plan(root, event_name, event):
    if event_name == 'workflow_dispatch':
        return plan_for_paths([], force_full=True, reason='Manual Core run requests all six environments')
    try:
        if event_name == 'push':
            base = event['before']
            if event.get('after') != _git(root, 'rev-parse', 'HEAD').decode().strip():
                raise ValueError('Push commit does not match checkout')
        elif event_name == 'pull_request':
            base = event['pull_request']['base']['sha']
        else:
            raise ValueError('Unknown event')
        if not isinstance(base, str) or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', base) or set(base) == {'0'}:
            raise ValueError('No previous commit')
        if event_name == 'pull_request':
            base = _git(root, 'merge-base', base, 'HEAD').decode().strip()
        # --no-renames includes both names: moving storage code into another directory cannot hide it.
        changed = _git(root, 'diff', '--name-only', '--no-renames', '-z', base, 'HEAD', '--')
        paths = [path for path in changed.decode('utf-8').split('\0') if path]
        return plan_for_paths(paths)
    except (KeyError, TypeError, ValueError, UnicodeError, OSError, subprocess.CalledProcessError):
        return plan_for_paths([], force_full=True, reason='Cannot establish the complete change set')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--event-name', default=os.environ.get('GITHUB_EVENT_NAME', ''))
    parser.add_argument('--event-path', default=os.environ.get('GITHUB_EVENT_PATH', ''))
    args = parser.parse_args(argv)
    try:
        event = json.loads(Path(args.event_path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        event = {}
    report = event_plan(args.root, args.event_name, event)
    print(json.dumps(report, indent=2))
    if os.environ.get('GITHUB_OUTPUT'):
        with Path(os.environ['GITHUB_OUTPUT']).open('a', encoding='utf-8') as stream:
            stream.write(f"level={report['level']}\n")
            stream.write('matrix=' + json.dumps(report['matrix'], separators=(',', ':')) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
