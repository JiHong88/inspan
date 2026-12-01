"""Local, read-only Git inspection. Never executes a shell or retrieves remotes."""
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import subprocess

_COMMANDS = ('rev-parse', 'symbolic-ref', 'show-ref', 'status', 'ls-tree', 'ls-files', 'diff', 'rev-list', 'check-ignore',
             'cat-file', 'grep')  # cat-file: raw blob bytes only (no filters, no textconv); grep: no pager
_LAYOUT_KEYS = ('rev-parse', '--is-inside-work-tree', '--show-toplevel', '--absolute-git-dir',
                '--path-format=absolute', '--git-common-dir', '--show-object-format=storage')
# Variables that locate the user's own system and global config: Git reads the same config as the user's commands.
_USER_CONFIG = {'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM', 'GIT_CONFIG_NOSYSTEM'}


class GitError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    def as_dict(self):
        return {'code': self.code, 'message': str(self)}


def _environment(arguments):
    # Ambient Git state must not select another repository, index, object store,
    # injected config, executable helper, trace file, or Windows output redirection.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_') or k.upper() in _USER_CONFIG}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_NO_LAZY_FETCH='1', GIT_NO_REPLACE_OBJECTS='1',
               GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0', LC_ALL='C')
    if arguments[0] != 'check-ignore':
        # check-ignore refuses GIT_LITERAL_PATHSPECS; callers pass a './'-prefixed path so no magic is read.
        env['GIT_LITERAL_PATHSPECS'] = '1'
    return env


def _run(directory, arguments, env, timeout=30, stdin=None):
    try:
        return subprocess.run(
            ['git', '-c', 'core.fsmonitor=false', '-c', 'core.warnAmbiguousRefs=true',
             '-c', 'maintenance.auto=false', '-c', 'gc.auto=0', '-C', str(directory), *arguments],
            env=env, capture_output=True, timeout=timeout,
            **({'stdin': subprocess.DEVNULL} if stdin is None else {'input': stdin}),
        )
    except FileNotFoundError as exc:
        raise GitError('GIT_UNAVAILABLE', 'Git executable is not available') from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError('GIT_TIMEOUT', 'local Git inspection timed out') from exc


def unsafe_repository(result):
    return bool(result.returncode) and b'dubious ownership' in result.stderr


def git_read(directory, *arguments, check=True, timeout=None, stdin=None):
    """One read-only Git command (`_COMMANDS`); `timeout` seconds (default 30; GIT_TIMEOUT past it). `stdin`: bytes
    the command reads (the object names of `cat-file --batch`), else none."""
    if not arguments or arguments[0] not in _COMMANDS or (
            arguments[0] == 'grep' and any(a.startswith(('-O', '--open-files-in-pager')) for a in arguments)):
        raise GitError('GIT_READ_FAILED', 'unsupported read-only Git operation')
    env = _environment(arguments)
    extra = {**({'timeout': timeout} if timeout is not None else {}), **({'stdin': stdin} if stdin is not None else {})}
    result = _run(directory, arguments, env, **extra)
    if check and result.returncode:
        # stderr can contain repository config, paths or remote credentials.
        raise GitError('GIT_READ_FAILED', 'local Git inspection failed')
    return result


def _decode(raw):
    # Same policy as worktree paths: undecodable bytes survive as \udcXX escapes
    # on POSIX; Windows output is Unicode already.
    try:
        return os.fsdecode(raw)
    except UnicodeDecodeError as exc:
        raise GitError('GIT_READ_FAILED', 'Git output is not decodable') from exc


def _line(result):
    return _decode(result.stdout).removesuffix('\n')


def resolve_commit(directory, ref, object_format):
    if (not isinstance(ref, str) or not ref or len(ref) > 1024 or ref.startswith('-') or
            any(ord(c) < 32 for c in ref)):
        raise GitError('INVALID_COMMIT', 'expected one commit reference')
    result = git_read(directory, 'rev-parse', '--verify', '--end-of-options', ref + '^{commit}', check=False)
    oid = _line(result)
    size = 40 if object_format == 'sha1' else 64
    # Ambiguous branch/tag names can succeed with a warning. Do not pick one.
    if result.returncode or result.stderr or not re.fullmatch('[0-9a-f]{' + str(size) + '}', oid):
        raise GitError('INVALID_COMMIT', 'reference is missing, ambiguous, or does not name a local commit')
    return oid


def repository_layout(project, timeout=None):
    """Static facts of the repository containing the project: one Git call (`timeout` seconds as in `git_read`).

    Discovery is Git's own: the project directory and its ancestors on the same
    filesystem, with no ceiling. A repository above the project directory is
    reported, not rejected.
    """
    probe = git_read(project, *_LAYOUT_KEYS, check=False, timeout=timeout)
    if unsafe_repository(probe):
        raise GitError('GIT_UNSAFE_REPOSITORY',
                       'the repository is owned by another user; add it to safe.directory in Git\'s '
                       'global or system config, or fix its ownership')
    lines = _line(probe).split('\n') if probe.returncode == 0 else []
    if len(lines) != 5 or lines[0] != 'true':
        raise GitError('NOT_GIT_WORKTREE', 'project is not in an accessible Git worktree')
    repo = Path(lines[1]).resolve(strict=True)
    git_dir = Path(lines[2]).resolve(strict=True)
    common = Path(lines[3]).resolve(strict=True)
    object_format = lines[4]
    if object_format not in ('sha1', 'sha256'):
        raise GitError('GIT_UNSUPPORTED', 'unsupported Git object format')
    try:
        project_path = project.relative_to(repo).as_posix()
    except ValueError as exc:
        raise GitError('GIT_READ_FAILED', 'Git worktree does not contain the project') from exc
    return {'repo': repo, 'gitDir': git_dir, 'commonDir': common, 'objectFormat': object_format,
            'projectPath': project_path, 'project': project}


def repository_context(project, layout=None):
    """Project path, object format, HEAD and branch; the layout (root, Git dir,
    object format, project path) can be reused within one API call."""
    layout = layout or repository_layout(project)
    repo, object_format = layout['repo'], layout['objectFormat']
    branch_result = git_read(repo, 'symbolic-ref', '--quiet', 'HEAD', check=False)
    if branch_result.returncode not in (0, 1):
        raise GitError('GIT_READ_FAILED', 'cannot inspect HEAD branch')
    branch = _line(branch_result) if branch_result.returncode == 0 else None
    try:
        head = resolve_commit(repo, 'HEAD', object_format)
    except GitError as exc:
        if exc.code != 'INVALID_COMMIT' or branch is None:
            raise
        missing = git_read(repo, 'show-ref', '--verify', '--quiet', branch, check=False)
        if missing.returncode != 1:
            raise
        head = None  # Unborn branch only; damaged existing HEAD is not empty.
    return repo, {'projectPath': layout['projectPath'], 'objectFormat': object_format, 'head': head, 'branch': branch}


def lock_tracked(layout):
    """Whether the project's runtime lock file is in the Git index (ls-files)."""
    if layout['projectPath'] == '.':
        return False  # the project directory is the repository root: its lock lives outside the worktree
    project_path = PurePosixPath(layout['projectPath'])
    lock = (project_path.parent / (project_path.name + '.lock')).as_posix()
    result = git_read(layout['repo'], 'ls-files', '-z', '--full-name', '--', lock)
    return any(os.fsdecode(entry) == lock for entry in result.stdout.split(b'\0') if entry)


def worktree_status(repo, untracked='normal'):
    """`untracked='all'` lists files inside new folders instead of the folder itself."""
    if untracked not in ('normal', 'all'):
        raise ValueError('untracked must be normal or all')
    data = git_read(repo, 'status', '--porcelain=v1', '-z', f'--untracked-files={untracked}',
                    '--ignore-submodules=all').stdout
    parts = iter(data.split(b'\0')[:-1])
    entries = []
    for part in parts:
        item = {'status': part[:2].decode('ascii'), 'path': os.fsdecode(part[3:])}
        if b'R' in part[:2] or b'C' in part[:2]:
            item['originalPath'] = os.fsdecode(next(parts))
        entries.append(item)
    return {'clean': not entries, 'entries': entries, 'submodules': 'not_inspected'}


def history_evidence(repo, oid, object_format, path, raw, *, erased=False):
    """Compare tree metadata only; never read historical Node/ChangeSet bodies.

    The expected blob ID is calculated from Core's checked journal bytes. This
    also avoids unbounded blob reads and resurrecting erased payloads from Git.
    """
    result = {'scope': 'changeset_history_bytes', 'path': path, 'status': 'not_available',
              'reason': None, 'expectedBlobOid': None, 'actualBlobOid': None}
    if erased:
        return {**result, 'reason': 'history_erased'}
    expected = hashlib.new(object_format, b'blob ' + str(len(raw)).encode('ascii') + b'\0' + raw).hexdigest()
    result['expectedBlobOid'] = expected
    tree = git_read(repo, 'ls-tree', '-z', '--full-tree', oid, '--', path, check=False)
    if tree.returncode:
        return {**result, 'reason': 'tree_unavailable'}
    entries = tree.stdout.split(b'\0')[:-1]
    if not entries:
        return {**result, 'reason': 'history_path_missing'}
    if len(entries) != 1:
        raise GitError('GIT_READ_FAILED', 'ambiguous history tree entry')
    metadata, found_path = entries[0].split(b'\t', 1)
    mode, kind, actual = metadata.decode('ascii').split()
    if os.fsdecode(found_path) != path or kind != 'blob' or mode not in ('100644', '100755'):
        return {**result, 'reason': 'history_not_regular_file'}
    return {**result, 'status': 'matched' if expected == actual else 'mismatch',
            'actualBlobOid': actual}
