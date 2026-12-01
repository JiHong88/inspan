"""Read-only drift report: where registered code and the design may have drifted apart.

Outside the Inspan flow, code changes without the model knowing. This report makes
that visible and cheap to check (for example in CI). It never edits the model or files;
`suggestedProposal` is only a draft a person or AI may review and submit.

Sections:
- registered files whose latest observation is missing, stale or absent;
- unregistered files in folders that already hold registered Artifacts (or `roots`), listed from Git:
  outside a Git worktree they are not checked, and `scope.unregistered` says so. A managed project (Config
  `implementation.managed`) is read by its own rule instead: every file under `managed.roots` (or `roots`),
  recursively, from Git or outside a worktree from the folders themselves (`_managed_unregistered`). Paths the
  scanner skips as hidden (dot folders, unknown dotfiles, `.env`/`.env.*`) are left out by the same
  rule (`scanner.hidden_path`); a hidden folder that holds a registered Artifact (a `--role` rule
  opened it at scan time) counts as opened, so its other files are listed (`.env` and unknown
  dotfiles there stay hidden). Code files are warnings and draft registrations: `source`/`test` by
  the scanner's naming conventions, and an `asset` (a file the scanner does not recognise, such as a
  language it has no extension for) whose extension a registered Artifact already has. Other files
  (config, doc, generated, other assets) are info;
- with `since`, registered files changed after that commit whose bound Nodes no Git-linked
  ChangeSet in the same range touched or listed as an impact candidate.
- with rule checks (`content.checks` of a rule Node, code/rule_check), the registered files in their scope: each check
  with hits that no confirmed deviates binding makes known is a `rule_hit` warning (info under a suggested deviation;
  `contradicts: follows` under a confirmed follows), a confirmed `/content/checks/<i>` deviation whose check has no hit
  now a `rule_cleared` info, known hits a count, all under `ruleChecks`. A project without checks has no section.
Declared `test`/`symbol` units are checked against the file text by the built-in source scan
(`unit_scan`); exported names and test cases that no unit declares are listed as candidates
under `units`, never as items. `api`/`component`/`store` units stay `not_checked`.

Unless `details` is set, the report stays short on a freshly registered app: `unobserved` files are
folded into one count with how to record a baseline, and `units.files` lists only files with a
missing unit or an unreadable scan. `summary` always counts every finding.
"""
import os
from pathlib import PurePosixPath
import shlex
import unicodedata

from ..core.apply_engine import check_documents
from ..core.artifact_observation import ArtifactObservationError, observation_records, observation_status
from ..core.resources import SCHEMA_VERSION
from .git_integration import git_link_records
from .git_read import GitError, git_read, repository_context, repository_layout, resolve_commit, worktree_status
from ..core.model_store import document_hash, project_access, read_snapshot, recorded_changes, safe_path
from .scanner import conventional_role, hidden_path, opened_folders
from .unit_scan import check_artifact_units, summarize_units, unit_candidate_operations

SEVERITY = {'unobserved': 'info', 'changed': 'warning', 'missing': 'warning', 'unreadable': 'warning',
            'unreadable_history': 'warning', 'unregistered': 'warning', 'unlinked_change': 'warning',
            'missing_unit': 'warning'}
MESSAGES = {
    'missing_unit': 'Declared unit is not found in the file text: it was renamed, removed or never matched.',
    'unobserved': 'Registered file has no recorded observation.',
    'changed': 'File, registration or design context changed since the latest observation.',
    'missing': 'Registered file does not exist.',
    'unreadable': 'Registered file cannot be read safely.',
    'unreadable_history': 'Observation history cannot be read.',
    'unregistered': 'File in a folder with registered Artifacts has no registration.',
    'unregistered_other': 'File in a folder with registered Artifacts has no registration; it is not a source or '
                          'test file, which scan and drift do not register by default.',
    'unmanaged': 'Code file under implementation.managed.roots has no registration.',
    'unmanaged_other': 'File under implementation.managed.roots has no registration; it is not a source or test '
                       'file, which a managed project does not have to register.',
    'unlinked_change': 'Registered file changed in the range, but no Git-linked ChangeSet in that range '
                       'touched or listed its bound Nodes.',
}
MANAGED = {'.inspan', '.inspan.lock', '.git'}
REGISTERED_ROLES = ('source', 'test')  # the roles scan --suggest-out and drift draft as Artifacts


def project_option(project_arg):
    """` --project <path>` for a printed next command when the report was made with --project (run from outside the app)."""
    return '' if project_arg is None else ' ' + shlex.join(['--project', str(project_arg)])


def observe_hint(project_arg=None):
    """The folded-unobserved `next`; keeps --project so the command works run as printed from the same folder."""
    return (f'Record a baseline: inspan artifact-observation record --state unobserved{project_option(project_arg)}. '
            'inspan drift --details lists the files.')


def path_key(path):
    return unicodedata.normalize('NFC', path).casefold()


def _item(kind, path, **extra):
    return {'kind': kind, 'severity': SEVERITY[kind], 'path': path, 'message': MESSAGES[kind], **extra}


def _suffix(path):
    return PurePosixPath(path).suffix.casefold()


def registered_suffixes(paths):
    """File extensions of registered Artifact paths, for `code_role`."""
    return {_suffix(path) for path in paths} - {''}


def code_role(path, suffixes):
    """(role, code): the scanner's role, and whether drift, implementation-check and the edit hook treat
    the file as code: `source`/`test`, or an unrecognised `asset` whose extension is in `suffixes`."""
    role = conventional_role(path)[0]
    return role, role in REGISTERED_ROLES or (role == 'asset' and _suffix(path) in suffixes)


def _unregistered_item(path, tracked, suffixes, managed=False):
    """A code file (`code_role`) is a warning and a draft registration (`draft`); any other file is info.
    `managed`: the file was found under `implementation.managed.roots`, and the message says so."""
    role, code = code_role(path, suffixes)
    item = _item('unregistered', path, tracked=tracked, role=role, draft=code)
    if managed:
        item['message'] = MESSAGES['unmanaged']
    if not code:
        item.update(severity='info', message=MESSAGES['unmanaged_other' if managed else 'unregistered_other'])
    return item


def app_repository(root):
    """(layout, app prefix inside the repository) or (None, reason)."""
    try:
        layout = repository_layout(root)
    except GitError as exc:
        return None, exc.code
    prefix = PurePosixPath(layout['projectPath']).parent.as_posix()
    return layout, '' if prefix == '.' else prefix + '/'


def _app_paths(raw, prefix):
    for entry in raw.split(b'\0'):
        if not entry:
            continue
        path = os.fsdecode(entry)
        if prefix and not path.startswith(prefix):
            continue
        relative = path[len(prefix):]
        if not any(part in MANAGED for part in PurePosixPath(relative).parts):
            yield relative


def application_files(layout, prefix, folders, recursive):
    """Git-tracked and untracked-unignored application files in `folders`: {path: tracked}."""
    if not folders:
        return {}
    specs = [prefix + ('' if f == '.' else f) or '.' for f in folders]
    raw = git_read(layout['repo'], 'ls-files', '-z', '--full-name', '--cached', '--others', '--exclude-standard',
                   '--', *specs).stdout
    untracked = set(_app_paths(git_read(layout['repo'], 'ls-files', '-z', '--full-name', '--others',
                                        '--exclude-standard', '--', *specs).stdout, prefix))
    files = {}
    for path in _app_paths(raw, prefix):
        if path in files or (not recursive and PurePosixPath(path).parent.as_posix() not in folders):
            continue
        files[path] = path not in untracked
    return files


def folders_of(paths):
    return sorted({PurePosixPath(p).parent.as_posix() for p in paths})


def _unregistered(layout, prefix, artifacts, roots):
    """(items, hidden count): unregistered files in scope; hidden paths are counted, never listed.
    A hidden folder that holds a registered Artifact (opened by a `--role` rule at scan time) is opened."""
    registered = {path_key(a['path']) for a in artifacts}
    suffixes = registered_suffixes(a['path'] for a in artifacts)
    opened = opened_folders(a['path'] for a in artifacts)
    if roots is None:
        folders, recursive = folders_of(a['path'] for a in artifacts), False
    else:
        folders, recursive = sorted({PurePosixPath(r.strip('/') or '.').as_posix() for r in roots}), True
    items, hidden = [], 0
    for path, tracked in application_files(layout, prefix, folders, recursive).items():
        if path_key(path) in registered:
            continue
        if hidden_path(path, opened):
            hidden += 1
        else:
            items.append(_unregistered_item(path, tracked, suffixes))
    return items, hidden


def _managed_unregistered(root, query, roots):
    """(source, items, hidden count) of a managed project: the unregistered files under `roots` that are still
    on disk, by `implementation_check.managed_listing` (Git, or the folders themselves outside a worktree;
    `implementation.ignore` matches and third-party folders left out). A code file with nothing to bind (an
    empty file: `implementation_check.linkable_file`) is left out. Its code items are open-items'
    `unmanaged_file` items when `roots` are `managed.roots`."""
    from .implementation_check import linkable_file, managed_listing  # late: implementation_check imports this module
    artifacts = list(query.artifacts.values())
    registered = {path_key(a['path']) for a in artifacts}
    suffixes = registered_suffixes(a['path'] for a in artifacts)
    opened = opened_folders(a['path'] for a in artifacts)
    source, listed = managed_listing(root, query, {'roots': roots})
    items, hidden = [], 0
    for path, tracked in listed.items():
        full = root.parent / path
        if path_key(path) in registered or not full.is_file() or full.is_symlink():
            continue
        if hidden_path(path, opened):
            hidden += 1
        elif not code_role(path, suffixes)[1] or linkable_file(root.parent, path):
            items.append(_unregistered_item(path, tracked, suffixes, managed=True))
    return source, items, hidden


def _covered_nodes(root, snapshot, commits):
    """Nodes touched or listed as impacts by ChangeSets Git-linked to one of `commits`."""
    nodes, linked = set(), []
    folder = safe_path(root, 'git-links')
    if not folder.is_dir():
        return nodes, linked
    changes = recorded_changes(snapshot)
    for entry in sorted(folder.iterdir()):
        if not entry.is_dir():
            continue
        records = git_link_records(root, entry.name)
        if not any(r['request']['commitOid'] in commits for r in records):
            continue
        linked.append(entry.name)
        change = changes.get(entry.name, (None, {}))[1]
        impacts = change.get('impacts') if isinstance(change.get('impacts'), list) else []
        nodes.update(op.get('targetId') for op in change.get('operations', []) if op.get('entity') == 'node')
        nodes.update(item.get('nodeId') for item in impacts if isinstance(item, dict))
    nodes.discard(None)
    return nodes, linked


def changed_app_files(layout, prefix, base=None):
    """(commit, files): app-relative files changed from commit `base` (None: HEAD) to HEAD plus uncommitted
    working-tree changes.

    Commit-to-commit names come from `git diff --name-only`; working-tree changes come from the
    filter-disabled status reader, never a worktree diff, so content filters never run.

    Before the first commit (an unborn HEAD) with no `base`, every staged and untracked-unignored application
    file is a changed file and the commit is None. A `base` the caller named must resolve, and a HEAD that is
    damaged or ambiguous (not unborn) stays an error.
    """
    try:
        oid = resolve_commit(layout['repo'], base or 'HEAD', layout['objectFormat'])
    except GitError:
        if base is not None or repository_context(layout['project'], layout)[1]['head'] is not None:
            raise
        return None, set(application_files(layout, prefix, ['.'], True))
    changed = set(_app_paths(git_read(layout['repo'], 'diff', '--name-only', '-z', '--no-renames', '--no-ext-diff',
                                      '--no-textconv', oid, 'HEAD', '--').stdout, prefix))
    worktree = [e['path'] for e in worktree_status(layout['repo'], untracked='all')['entries']]
    changed |= set(_app_paths(b'\0'.join(os.fsencode(p) for p in worktree), prefix))
    return oid, changed


def _since(root, snapshot, layout, prefix, artifacts, since):
    oid, changed = changed_app_files(layout, prefix, since)
    commits = set(git_read(layout['repo'], 'rev-list', f'{oid}..HEAD').stdout.decode('ascii').split())
    covered, linked = _covered_nodes(root, snapshot, commits)
    items = []
    for artifact in sorted(artifacts, key=lambda a: a['path']):
        if not any(path_key(artifact['path']) == path_key(path) for path in changed):
            continue
        bound = {b['nodeId'] for b in artifact['bindings']}
        if bound & covered:
            continue
        items.append(_item('unlinked_change', artifact['path'], artifactId=artifact['id'], nodeIds=sorted(bound)))
    return {'commit': oid, 'commits': len(commits), 'linkedChangeSets': linked, 'changedFiles': len(changed)}, items


def proposal_draft(proposal_id, summary, operations):
    """A draft Proposal a report suggests (drift, implementation-check): ready to review, with no question."""
    return {'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready',
            'summary': summary, 'operations': operations, 'questions': []}


def _suggestion(items, checks, artifacts, managed=False):
    """The draft Proposal of a drift report, or None. `managed`: the files were found under
    `implementation.managed.roots`; the draft then says so and takes its ID from its operations, so the draft of
    every round of a managed project's registration is a new Proposal."""
    paths = [item['path'] for item in items if item['kind'] == 'unregistered' and item['draft']]
    where = 'under implementation.managed.roots' if managed else 'in a folder with registered Artifacts'
    operations = [{'opId': f'op_drift_{i:03d}', 'action': 'create_artifact', 'basis': 'inferred',
                   'reason': f'drift report: unregistered code file {where}',
                   'tempId': f'tmp:drift_{i:03d}', 'artifact': {'path': path, 'bindings': []}}
                  for i, path in enumerate(paths, 1)]
    operations += unit_candidate_operations(checks, {a['id']: a for a in artifacts})
    if not operations:
        return None
    proposal_id = f'prop_drift_{document_hash(operations)[:12]}' if managed else 'prop_drift_registration'
    summary = ('Register the code files and declare the unit candidates found by the drift report. Review each '
               'registration before adding bindings, and drop candidates that are not units.')
    if managed:  # a managed project counts confirmed bindings only, and an inferred operation confirms none
        summary += (' This draft is basis inferred: a binding added to it is stored as suggested. Bind a file to the '
                    'Node it was written for with a basis authored operation (forChangeSet), as inspan '
                    'implementation-check <chg> --suggest-out drafts it.')
    return proposal_draft(proposal_id, summary, operations)


def drift_report(project, since=None, roots=None, details=False, project_arg=None):
    """Read-only. Uses the Core read gate; Git is read with the restricted read-only runner.
    `details` lists every unobserved file and every file's unit check instead of folding them.
    `project_arg` is the CLI's --project, repeated in the printed next commands."""
    if roots is not None and (not isinstance(roots, (list, tuple)) or not all(isinstance(r, str) for r in roots)):
        raise ValueError('roots must be a list of application-relative folders')
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        return drift_from(root, snapshot, check_documents(snapshot)[0], since, roots, details, project_arg)


def drift_from(root, snapshot, query, since=None, roots=None, details=False, project_arg=None):
    """drift_report on a snapshot the caller already read and checked under the read gate."""
    artifacts = list(query.artifacts.values())
    items, checks = [], []
    for artifact in sorted(artifacts, key=lambda a: a['path']):
        try:
            records = observation_records(root, artifact['id'])
        except ArtifactObservationError as exc:
            items.append(_item('unreadable_history', artifact['path'], artifactId=artifact['id'],
                               error=exc.as_dict()))
            continue
        status = observation_status(root, query, artifact['id'], records[-1] if records else None)
        if status['state'] != 'current':
            items.append(_item(status['state'], artifact['path'], artifactId=artifact['id'],
                               staleReasons=status['staleReasons']))
        check = check_artifact_units(root.parent, artifact)
        checks.append(check)
        for unit in check['units']:
            if unit['state'] == 'missing':
                items.append(_item('missing_unit', artifact['path'], artifactId=artifact['id'],
                                   unitId=unit['unitId'], unit={'kind': unit['kind'], 'name': unit['name']}))
    layout, prefix = app_repository(root)
    git = {'status': 'available' if layout else 'not_available', 'reason': None if layout else prefix}
    # Unregistered files are listed from Git: without it the section is not checked, never silently empty.
    unregistered = {'status': 'checked' if layout else 'not_checked', 'reason': None if layout else prefix}
    managed = query.config.get('implementation', {}).get('managed')
    since_scope, hidden = None, 0
    if managed is not None:
        # A managed project needs neither Git nor a registered folder: its roots are read as they are on disk.
        roots = list(managed['roots']) if roots is None else roots
        source, found, hidden = _managed_unregistered(root, query, roots)
        items.extend(found)
        unregistered = {'status': 'checked', 'reason': None, 'managed': True, 'source': source}
    elif layout:
        found, hidden = _unregistered(layout, prefix, artifacts, roots)
        items.extend(found)
    if layout and since is not None:
        since_scope, found = _since(root, snapshot, layout, prefix, artifacts, since)
        items.extend(found)
    elif since is not None:
        raise GitError('NOT_GIT_WORKTREE', '--since needs the project to be in a Git worktree')
    rule_section = None
    from .rule_check import drift_section, has_checks  # late: rule_check imports this module
    if has_checks(query):  # a project without rule checks reads as before: no section, no item
        rule_section, found = drift_section(root, query, details)
        items.extend(found)
    counts = {'warning': sum(i['severity'] == 'warning' for i in items),
              'info': sum(i['severity'] == 'info' for i in items)}
    suggestion = _suggestion(items, checks, artifacts, managed is not None)
    folded = None
    if not details:
        unobserved = [i['artifactId'] for i in items if i['kind'] == 'unobserved']
        items = [i for i in items if i['kind'] != 'unobserved']
        if unobserved:
            folded = {'unobserved': {'count': len(unobserved), 'severity': 'info', 'message': MESSAGES['unobserved'],
                                     'next': observe_hint(project_arg)}}
    shown = [c for c in checks if details or c['scan']['state'] == 'unreadable'
             or any(u['state'] == 'missing' for u in c['units'])]
    report = {'kind': 'drift_report', 'status': 'drift' if counts['warning'] else 'clean',
              'scope': {'artifacts': len(artifacts), 'roots': roots, 'git': git, 'unregistered': unregistered,
                        'since': since_scope, 'hiddenSkipped': hidden, 'details': bool(details)},
              'units': {**summarize_units(checks),
                        'files': [{key: c[key] for key in ('artifactId', 'path', 'scan', 'units', 'candidates', 'moreCandidates')}
                                  for c in shown],
                        'filesOmitted': len(checks) - len(shown)},
              'items': items, 'summary': counts, 'suggestedProposal': suggestion,
              'authority': 'report_only',
              'note': 'A report, not a gate: it never edits the model or files. Review each item before acting.'}
    if folded:
        report['folded'] = folded
    if rule_section is not None:
        report['ruleChecks'] = rule_section
    return report


def drift_cli_view(report, details=False, project_arg=None, hint=True, draft=None):
    """What `inspan drift` prints: the draft Proposal goes to `--suggest-out`, so stdout carries only its counts
    (`suggestion`), unless `--details` asks for the full draft and no file took it. `next` keeps `--project`
    (`project_arg`); `hint=False` drops it (a failed `--suggest-out` write, whose error says what to fix).
    `draft` is the file `next` names in a managed project: the one open-items and the edit hook name for the
    same files (`implementation_check.binding_draft_path`); any other project keeps `drift.proposal.json`."""
    view = dict(report)
    proposal = view.pop('suggestedProposal')
    operations = proposal['operations'] if proposal else []
    view['suggestion'] = {
        'operations': len(operations),
        'createArtifact': sum(op['action'] == 'create_artifact' for op in operations),
        'unitCandidates': sum(op['action'] == 'update_artifact' for op in operations),
        'output': report.get('suggestionOutput'),
        'next': None if not hint or not operations or report.get('suggestionOutput') else
        f"inspan drift --suggest-out {shlex.quote(str(draft or 'drift.proposal.json'))}{project_option(project_arg)} "
        'writes the draft Proposal to a new file'}
    if details and proposal is not None and not report.get('suggestionOutput'):
        view['suggestedProposal'] = proposal
    return view
