"""Warn about untracked files the wheel would carry: the wheel is built from the working tree, a commit is not."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ('src', 'schemas', 'agents', 'adapters', 'docs')


def untracked_sources(root):
    """Sorted untracked, not ignored paths under FOLDERS, or None outside a Git checkout or without git."""
    try:
        result = subprocess.run(['git', 'ls-files', '--others', '--exclude-standard', '-z', '--', *FOLDERS],
                                cwd=root, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return sorted(os.fsdecode(p) for p in result.stdout.split(b'\0') if p) if result.returncode == 0 else None


def check(root=ROOT, stream=None):
    """Print a warning for each untracked source on `stream` (stderr). Never fails."""
    for path in untracked_sources(root) or []:
        print(f'check_tracked: warning: untracked, but a wheel built here carries it: {path}', file=stream or sys.stderr)


if __name__ == '__main__':
    check()
