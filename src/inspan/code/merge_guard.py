"""Merge guard: catch the duplicate Node keys and duplicate Artifact paths a git merge can bring in, before the
next Core write fails.

Two branches that each create a Node in one layer both get the same next key, and two branches that each
register the same new file get two Artifacts for one path; Git merges the files cleanly and every Core write
then fails. Nothing here is installed silently: the hooks exist only after `inspan guard install`.

- `inspan guard install` (install_guard) adds two Git hooks that run `inspan hook git-post-merge`:
  post-merge (a merge that commits by itself) and post-commit, only when the new commit is a merge
  (`git commit` concluding a merge that stopped on conflicts: Git runs no post-merge then). It
  writes only hook files that do not exist yet; an existing hook is never changed, the result names
  the line to add instead. It writes nothing when Git runs the hooks from a directory outside the
  repository (a core.hooksPath shared with other repositories), and warns when `.inspan/cache/` is
  tracked or not ignored (every merge of two branches that wrote the store then conflicts on it).
- `inspan guard ci` (ci_snippet) prints a GitHub Actions workflow running `inspan validate --fail-on error`,
  and for a managed project (Config `implementation.managed`) the merge gate `inspan open-items --fail-on merge
  --no-ledger` (`project.MERGE_GATE`). `inspan init --preset loop` writes it to CI_PATH (cli/setup).
- `inspan hook git-post-merge` (run_post_merge) validates the store read-only and prints what is
  broken and the repair commands (`inspan repair --check` decides them). It always exits 0, so a
  merge never fails because of it.
"""
import os
from pathlib import Path
import shlex
import sys

from .git_read import GitError, git_read, repository_layout
from ..core.model_store import StoreError, decode_json
from ..core.project import MERGE_GATE, find_project

HOOK_EVENTS = ('post-merge', 'post-commit')
MARKER = '# inspan merge guard'
# post-commit runs after every commit: only a merge commit (a second parent) is checked.
MERGE_COMMIT = 'git rev-parse -q --verify HEAD^2 >/dev/null 2>&1'
CI_PATH = '.github/workflows/inspan-validate.yml'
SHOWN = 5  # errors and holders the hook prints


def _relative(app, repo):
    """The application directory relative to the Git worktree root ('.' at the root), as the hook names it."""
    return Path(app).relative_to(repo).as_posix() or '.'


def hook_command(project_path, event='post-merge'):
    """The line a guard hook runs (quoted for sh); it never fails the merge or the commit."""
    command = shlex.join(['inspan', 'hook', 'git-post-merge', '--project', project_path]) + ' || true'
    return command if event == 'post-merge' else f'{MERGE_COMMIT} && {{ {command}; }}'


def hook_script(project_path, event='post-merge'):
    """The whole hook file `inspan guard install` writes for one event."""
    when = ('after a merge' if event == 'post-merge' else
            'after a commit that concludes a merge (Git runs no post-merge hook for a merge that stopped on conflicts)')
    return (f'#!/bin/sh\n'
            f'{MARKER} (inspan guard install): {when}, check the design store for duplicate Node keys.\n'
            f'# Read-only and never fails the {"merge" if event == "post-merge" else "commit"}; delete this file to turn '
            f'it off.\n'
            + ('' if event == 'post-merge' else f'{MERGE_COMMIT} || exit 0\n') +
            f'command -v inspan >/dev/null 2>&1 || {{ echo "inspan merge guard: inspan is not on PATH; '
            f'run inspan validate yourself" >&2; exit 0; }}\n'
            f'{hook_command(project_path)}\n').encode('utf-8')


def _layout(project):
    root = find_project(project)
    layout = repository_layout(root.parent)
    return root, layout, _relative(root.parent, layout['repo'])


def _hooks_directory(repo):
    """Where Git runs this worktree's hooks from: `git rev-parse --git-path hooks` (core.hooksPath counts)."""
    result = git_read(repo, 'rev-parse', '--path-format=absolute', '--git-path', 'hooks')
    path = os.fsdecode(result.stdout).removesuffix('\n')
    if not path:
        raise GitError('GIT_READ_FAILED', 'cannot find the Git hooks directory')
    return Path(path)


def _inside(path, *roots):
    """Whether `path` is one of `roots` or below one (resolved)."""
    path = Path(path).resolve()
    return any(path == root or root in path.parents for root in (Path(r).resolve() for r in roots))


# A file name inside cache/ that the ignore decision is asked about: cache/ may be empty or absent (right after init).
CACHE_PROBE = 'inspan-merge-guard-probe'


def _ignored(repo, path):
    """`git check-ignore -q --no-index`: 0 ignored, 1 not ignored, anything else (or a Git error) unknown.

    The path is './'-prefixed so a leading ':' is not read as pathspec magic."""
    try:
        return git_read(repo, 'check-ignore', '-q', '--no-index', '--', f'./{path}', check=False).returncode
    except GitError:
        return None


def _cache_warning(repo, relative):
    """A warning when the store's derived cache/ is tracked, or nothing ignores it (files or not, cache/ would be added)."""
    cache = (Path(relative) / '.inspan' / 'cache').as_posix().removeprefix('./')
    result = git_read(repo, 'ls-files', '-z', '--cached', '--', cache, check=False)
    tracked = result.returncode == 0 and bool(result.stdout.strip(b'\0'))
    if not tracked and _ignored(repo, f'{cache}/{CACHE_PROBE}') != 1:
        return None
    state = 'tracked' if tracked else "not ignored by the repository's .gitignore"
    return (f'{cache}/ is {state}: it differs per branch, so every merge of two branches that wrote the store conflicts '
            f'on it, and Git runs no post-merge hook for a merge that stopped on conflicts. Add {cache}/ to .gitignore'
            + (f' and untrack it (git rm -r --cached {shlex.quote(cache)})' if tracked else '') + '.')


def _hook_state(path, script, command):
    """installed (this guard, or a hook that already runs its line), absent, or conflict for one hook file."""
    if not (path.is_symlink() or path.exists()):
        return 'absent'
    try:
        content = None if path.is_symlink() or not path.is_file() else path.read_bytes()
    except OSError:
        content = None
    if content is not None and (content == script or
                                command.encode('utf-8') in (line.strip() for line in content.splitlines())):
        return 'installed'
    return 'conflict'


def _write_hook(path, script):
    """Create one hook file, never over another (O_EXCL); False when one appeared meanwhile."""
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755)
    except FileExistsError:
        return False
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(script)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(path, 0o755)  # the umask may have cleared the execute bits
    return True


def install_guard(project=None):
    """Install the post-merge and post-commit hooks that do not exist yet; never change an existing one.

    Returns {kind, status (installed | conflict), changed, hooks [{event, path, command, status, changed}],
    ci {path, command}, next, warnings}; a conflict adds `instructions` (the lines to add by hand). A hook
    file that already runs the guard line counts as installed. When Git runs the hooks from a directory outside
    the repository (a core.hooksPath shared with other repositories), nothing is written: status conflict.
    """
    root, layout, relative = _layout(project)
    hooks = _hooks_directory(layout['repo'])
    entries = [{'event': event, 'path': str(hooks / event), 'command': hook_command(relative, event)}
               for event in HOOK_EVENTS]
    result = {'kind': 'merge_guard', 'status': 'installed', 'changed': False, 'hooks': entries,
              'ci': {'path': CI_PATH, 'command': shlex.join(['inspan', 'guard', 'ci', '--project', relative])},
              'warnings': []}
    cache = _cache_warning(layout['repo'], relative)
    if cache:
        result['warnings'].append(cache)
    if not _inside(hooks, layout['repo'], layout['commonDir']):
        for entry in entries:
            entry.update(status='conflict', changed=False)
        lines = '; '.join(f'{event}: {hook_command(relative, event)}' for event in HOOK_EVENTS)
        result.update(status='conflict', instructions=(
            f'Git runs this repository\'s hooks from {hooks} (a core.hooksPath outside this repository), so nothing '
            f'was written. Add these lines to the hooks there yourself (each only reads and never fails the merge or '
            f'commit): {lines}'))
        result['next'] = _next(relative, False)
        return result
    problems = []
    for event, entry in zip(HOOK_EVENTS, entries):
        path = Path(entry['path'])
        state = _hook_state(path, hook_script(relative, event), entry['command'])
        if state == 'absent':
            hooks.mkdir(parents=True, exist_ok=True)
            state = 'installed' if _write_hook(path, hook_script(relative, event)) else 'appeared'
            entry['changed'] = state == 'installed'
        else:
            entry['changed'] = False
        if state == 'appeared':
            problems.append(f'{path} appeared while installing; check it, then run inspan guard install again')
            state = 'conflict'
        elif state == 'conflict':
            problems.append(f'{path} already exists and is not this merge guard, so it was left unchanged. Add this line '
                            f'to it yourself (it only reads and never fails the {"merge" if event == "post-merge" else "commit"}): '
                            f'{entry["command"]}')
        entry['status'] = state
    result['changed'] = any(entry['changed'] for entry in entries)
    if problems:
        result.update(status='conflict', instructions=' '.join(problems))
    result['next'] = _next(relative, not problems)
    return result


def _next(relative, installed):
    """What to do after `guard install`: what the hooks do (once installed), and the CI workflow."""
    ci = (f'For CI: mkdir -p {Path(CI_PATH).parent.as_posix()} && inspan guard ci --project {shlex.quote(relative)} '
          f'> {CI_PATH}')
    if not installed:
        return [ci]
    return [f'After each merge, and after the commit that concludes a merge that stopped on conflicts, Git runs '
            f'{shlex.join(["inspan", "hook", "git-post-merge", "--project", relative])}; it prints the repair commands '
            'when Node keys or Artifact paths clash. A rebase or cherry-pick runs neither hook: run inspan validate after one.', ci]


def ci_snippet(project=None):
    """A GitHub Actions workflow (text) that fails a push or pull request whose design store does not validate.
    For a managed project (Config `implementation.managed`) it also runs the merge gate (`--fail-on merge`,
    `project.MERGE_GATE`): it fails one whose code is not linked (an implementation check with an error, a code file or
    Node that open-items `coverage` lists, a registered file whose observation is not current: `code`, the only
    category that sees a committed edit), a Node whose latest test run failed, a model file edited outside Core, or
    a decision still waiting (an open conflict, a deferred review) or a rule check hit. `--no-ledger`: the gate does
    not depend on a ledger file in the checkout (questions is off)."""
    root, _, relative = _layout(project)
    command = shlex.join(['inspan', 'validate', '--project', relative, '--fail-on', 'error'])
    try:
        managed = decode_json((root / 'config.json').read_bytes())['implementation']['managed'] is not None
    except (OSError, ValueError, KeyError, TypeError):  # no such key, or a config validate reports: the gate is left out
        managed = False
    gate = shlex.join(['inspan', 'open-items', '--project', relative, '--fail-on', 'merge', '--no-ledger'])
    linked = f'''      # A managed project (implementation.managed), the merge gate ({MERGE_GATE}):
      # every code file is registered, bound and observed as committed (code: nothing else reports a committed edit),
      # no Node's latest test run failed, no model file was edited outside Core, and no conflict, deferred review or
      # rule check hit waits.
      - run: {gate}
''' if managed else ''
    # The merge gate's lag reads the commit before each ChangeSet: a managed project checks out the whole history.
    checkout = '''      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
''' if managed else '''      - uses: actions/checkout@v4
'''
    return f'''# {CI_PATH}: fail a push or pull request whose merged design store has structural errors,
# such as two branches that each created a Node with the same key (repair: inspan repair --check).
# --fail-on warning also fails on warnings.
name: inspan validate
on:
  push:
  pull_request:
jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
{checkout}      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      # inspan is not on PyPI: install the wheel or checkout your team uses.
      - run: python -m pip install ./path/to/inspan
      - run: {command}
{linked}'''


def _holder(item):
    """One duplicate-key holder as the hook names it: what the repair does to it."""
    from ..core.model_repair import first_holder, needs_repair, rekeyable
    if rekeyable(item):
        return f'{item["path"]} (gets a new key)'
    if first_holder(item):
        return f'{item["path"]} (keeps it: created first)'
    if not needs_repair(item):
        return f'{item["path"]} (keeps it: another holder is repaired)'
    return f'{item["path"]} ({item["state"]}: see inspan repair --check)'


def _key(item):
    """The shared key a duplicate-key record names in its first error ('?' when it names none)."""
    for error in item['errors']:
        message = error.get('message', '')
        if message.startswith('duplicate node key '):
            return message[len('duplicate node key '):].split(' ', 1)[0]
    return '?'


def _path_holder(item):
    """One holder of a duplicate Artifact path as the hook names it: what the repair does to it."""
    from ..core.model_repair import mergeable
    if mergeable(item):
        # A file the journal shows no creation of sorts first (model_repair.path_clashes): it was not "created first".
        return (f'{item["path"]} (keeps the file: created first)' if item['pathClash']['keptTransactionId'] else
                f'{item["path"]} (keeps the file: no journaled creation, so it counts as the first)')
    if item['routes'].get('discard', {}).get('available'):
        return f'{item["path"]} (discarded: its bindings and units move)'
    return f'{item["path"]} (see inspan repair --check)'


def _duplicate_report(report):
    """Lines naming each clashing key's holders, each doubly registered file's Artifacts, and the repair commands,
    from `inspan repair --check` (`report`)."""
    keys = {}
    for item in report['records']:
        if item['cause'] == 'duplicate_key':
            keys.setdefault(_key(item), []).append(_holder(item))
        elif item.get('pathClash'):
            keys.setdefault(item['pathClash']['path'], []).append(_path_holder(item))
    lines = [f'  {key}: ' + ', '.join(holders[:SHOWN]) + (', …' if len(holders) > SHOWN else '')
             for key, holders in sorted(keys.items())]
    commands = report['commands']
    if not commands:
        return lines + ['Core cannot repair them all in one step: see inspan repair --check.']
    lines += ['Repair (a human approves every repair):', f'  {commands[0]}']
    argv = shlex.split(commands[0])
    if argv[-2:-1] == ['--out'] and argv[-1].endswith('.prepared.json'):
        # apply --approve asks the approver's name and `yes <hash8>` at the terminal, then applies. The approval
        # file is named like the prepared one (validate.repair_files), so a later repair never meets it.
        prepared = argv[-1]
        approval = prepared[:-len('.prepared.json')] + '.approval.json'
        lines += ['  ' + shlex.join(['inspan', 'apply', prepared, '--approve', '--approval', approval])]
    return lines + ['Details: inspan repair --check']


def post_merge_lines(project=None):
    """What the post-merge hook prints: nothing when the store validates, else the problem and what to run."""
    from ..core.validate import DUPLICATE_PATH_ERROR, printing_in, validate_project
    root = find_project(project)
    errors, _ = validate_project(root, quiet=True)
    if not errors:
        return []
    duplicate = [e for e in errors if e.startswith('duplicate node key: ')]
    shared = [e for e in errors if e.startswith(DUPLICATE_PATH_ERROR)]
    lines = [f'inspan merge guard: the design store has {len(errors)} structural error(s) after this merge.']
    lines += [f'  {e}' for e in errors[:SHOWN]] + ([f'  … {len(errors) - SHOWN} more'] if len(errors) > SHOWN else [])
    if duplicate:
        lines.append('Two branches each created a Node with the same key; the Node created later gets a new key and keeps '
                     'the old one as a former key (keyAliases):')
    if duplicate or shared:
        from ..core.model_repair import check_repairs, mergeable  # late: the repair check reads the journal
        # The report says to run its commands in the application folder when --project names it: name the repair
        # files from there (validate.printing_in); else from the working directory, where the store was found.
        named_from = root.parent if project is not None and Path(project) != Path('.') else None
        with printing_in(named_from):
            report = check_repairs(root)
        if shared:
            # Only what Core can do is promised: Artifacts it cannot merge get the reason from repair --check.
            lines.append('Two branches each registered the same file; the Artifact created first takes the bindings and '
                         'units of the others, which are discarded (observe the file again afterwards):'
                         if any(mergeable(item) for item in report['records']) else
                         'Two branches each registered the same file, and Core cannot merge these Artifacts:')
        lines += _duplicate_report(report)
    else:
        lines.append('Run inspan validate and inspan repair --check to see what to fix.')
    if project is not None and Path(project) != Path('.'):
        lines.append(f'Run these commands in {project} (or add --project {shlex.quote(str(project))}).')
    return lines


def run_post_merge(argv=()):
    """`inspan hook git-post-merge [--project P]`: print the post-merge report; always exit 0."""
    project = None
    args = list(argv)
    for index, value in enumerate(args):
        if value == '--project' and index + 1 < len(args):
            project = Path(args[index + 1])
        elif value.startswith('--project='):
            project = Path(value.split('=', 1)[1])
    try:
        lines = post_merge_lines(project)
    except (StoreError, GitError, OSError, ValueError) as exc:
        lines = [f'inspan merge guard: could not check the design store ({exc}); run inspan validate yourself.']
    except Exception as exc:  # a hook never fails the merge
        lines = [f'inspan merge guard: internal error ({type(exc).__name__}: {exc}); run inspan validate yourself.']
    try:
        for line in lines:
            print(line, file=sys.stdout)
        sys.stdout.flush()
    except (BrokenPipeError, OSError):
        pass
    return 0
