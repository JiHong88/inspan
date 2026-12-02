#!/usr/bin/env python3
"""Require a successful full main Core run covering every Core input in a release.

README, guide and branding-only commits can reuse an ancestor's Core result.
The workflow path filters must match CORE_INPUT_PATHS (test_release_ci checks both events).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


CORE_INPUT_PATHS = (
    'src/**',
    'schemas/**',
    'agents/**',
    'adapters/**',
    'docs/**',
    'tests/**',
    'tools/**',
    'requirements.txt',
    'pyproject.toml',
    'MANIFEST.in',
    'LICENSE',
    '.gitattributes',
    '.github/workflows/core.yml',
    '.github/workflows/publish.yml',
)

FULL_MATRIX_JOBS = frozenset(
    f'Full / {platform} / Python {python}'
    for platform in ('ubuntu-latest', 'macos-latest', 'windows-latest')
    for python in ('3.10', '3.14')
)


class ReleaseCIError(ValueError):
    """The available CI evidence does not cover the release's Core inputs."""


def github_runs(repository):
    """Latest main run only: never hide a failed or running result behind an older pass."""
    endpoint = f'repos/{repository}/actions/workflows/core.yml/runs?branch=main&per_page=1'
    return _github_json(endpoint)


def _github_json(endpoint):
    result = subprocess.run(['gh', 'api', endpoint], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)


def github_run(repository, run_id):
    return _github_json(f'repos/{repository}/actions/runs/{run_id}')


def github_jobs(repository, run_id):
    """Read every job of the latest attempt, including matrices beyond one API page."""
    jobs = []
    page = 1
    while True:
        payload = _github_json(
            f'repos/{repository}/actions/runs/{run_id}/jobs?filter=latest&per_page=100&page={page}')
        batch = payload.get('jobs') if isinstance(payload, dict) else None
        if not isinstance(batch, list) or any(not isinstance(job, dict) for job in batch):
            raise ReleaseCIError('Core CI returned invalid job evidence')
        jobs.extend(batch)
        if len(batch) < 100:
            return jobs
        page += 1


def _git(root, *args):
    result = subprocess.run(['git', *args], cwd=root, capture_output=True, check=True)
    return result.stdout


def _core_path(path):
    return any(path.startswith(pattern[:-2]) if pattern.endswith('/**') else path == pattern
               for pattern in CORE_INPUT_PATHS)


def check_release_ci(root: Path, repository: str, commit: str = 'HEAD', *, run_id=None,
                     fetch_runs=None, fetch_run=None, fetch_jobs=None):
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ReleaseCIError('A GitHub owner/repository is required')
    if commit != 'HEAD' and not re.fullmatch(r'[0-9a-fA-F]{40}|[0-9a-fA-F]{64}', commit):
        raise ReleaseCIError('The release commit must be HEAD or a full commit SHA')
    if run_id is not None and (type(run_id) is not int or run_id <= 0):
        raise ReleaseCIError('The Core run ID must be a positive integer')
    try:
        if run_id is None:
            payload = (fetch_runs or github_runs)(repository)
            runs = payload.get('workflow_runs') if isinstance(payload, dict) else None
            if not isinstance(runs, list) or not runs or not isinstance(runs[0], dict):
                raise ReleaseCIError('No main Core CI run is available')
            run = runs[0]
        else:
            run = (fetch_run or github_run)(repository, run_id)
        if not isinstance(run, dict) or type(run.get('id')) is not int or run['id'] <= 0:
            raise ReleaseCIError('Core CI has no valid run ID')
        if run_id is not None and run['id'] != run_id:
            raise ReleaseCIError('Core CI evidence does not match the requested run')
        if run.get('path') != '.github/workflows/core.yml':
            raise ReleaseCIError('Release evidence must come from core.yml')
        for field in ('repository', 'head_repository'):
            owner = run.get(field)
            if not isinstance(owner, dict) or str(owner.get('full_name', '')).lower() != repository.lower():
                raise ReleaseCIError('Core CI evidence belongs to a different repository')
        if run.get('event') not in ('push', 'workflow_dispatch') or run.get('head_branch') != 'main':
            raise ReleaseCIError('Core CI evidence must be a main push or manual run')
        if run.get('status') != 'completed' or run.get('conclusion') != 'success':
            raise ReleaseCIError(f'Latest Core CI is not successful: {run.get("status")} / {run.get("conclusion")}')
        tested = run.get('head_sha')
        if not isinstance(tested, str) or not re.fullmatch(r'[0-9a-fA-F]{40}|[0-9a-fA-F]{64}', tested):
            raise ReleaseCIError('Core CI has no valid tested commit SHA')
        release = _git(root, 'rev-parse', '--verify', f'{commit}^{{commit}}').decode().strip()
        if run_id is not None and tested != release:
            raise ReleaseCIError('The triggering Core run must test the exact release commit')
        ancestor = subprocess.run(['git', 'merge-base', '--is-ancestor', tested, release], cwd=root,
                                  capture_output=True)
        if ancestor.returncode:
            raise ReleaseCIError('The tested Core CI commit is not an available ancestor of the release')
        changed = _git(root, 'diff', '--name-only', '--no-renames', '-z', tested, release, '--')
        affected = [path for path in changed.decode('utf-8', errors='surrogateescape').split('\0')
                    if path and _core_path(path)]
        if affected:
            raise ReleaseCIError('Core inputs changed after the tested commit: ' + ', '.join(affected))
        jobs = (fetch_jobs or github_jobs)(repository, run['id'])
        if not isinstance(jobs, list) or any(not isinstance(job, dict) for job in jobs):
            raise ReleaseCIError('Core CI returned invalid job evidence')
        for name in sorted(FULL_MATRIX_JOBS):
            matches = [job for job in jobs if job.get('name') == name]
            if (len(matches) != 1 or matches[0].get('run_id') != run['id']
                    or matches[0].get('status') != 'completed'
                    or matches[0].get('conclusion') != 'success'):
                raise ReleaseCIError(f'Full release coverage is missing or unsuccessful: {name}')
        return {'ciCommit': tested, 'releaseCommit': release, 'ciUrl': run.get('html_url'),
                'ciRunId': run['id'], 'fullMatrixPassed': True, 'coreInputsUnchanged': True}
    except (subprocess.CalledProcessError, OSError, json.JSONDecodeError) as error:
        raise ReleaseCIError(f'Cannot verify Core CI: {error}') from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', default=os.environ.get('GITHUB_REPOSITORY', ''))
    parser.add_argument('--commit', default=os.environ.get('GITHUB_SHA', 'HEAD'))
    parser.add_argument('--run-id', type=int, default=os.environ.get('RELEASE_CI_RUN_ID') or None,
                        help='verify this triggering run and its exact commit instead of the latest main run')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    try:
        report = check_release_ci(args.root, args.repository, args.commit, run_id=args.run_id)
    except ReleaseCIError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
