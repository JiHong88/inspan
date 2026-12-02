"""In-flow check: did registrations, observations and test code follow a design change into code?

Inside the Inspan flow, an implementation handoff is complete only when this check has
no errors. It is a handoff condition, not a gate: it never blocks Apply or Git links, never
edits the model or files, and never runs tests. Outside the flow, `drift` reports instead.

Changed files come from Git (commit `base` to HEAD plus the working tree) or from an explicit
list. Config `implementation.layers` (default L3-L6) selects which changed Nodes need code
links; `implementation.ignore` (default `design/**`, the agents' working folder, and AI-agent
instruction files such as `AGENTS.md` and `CLAUDE.md`) lists application paths that are not
implementation. Unregistered paths the scanner skips as hidden (`.agents/`, `.codex/`, `.env`, ...)
are never implementation changes, by the same rule as `scan` (`scanner.hidden_path`); a registered
Artifact under a hidden folder (`.storybook/`, `.husky/`, ...), or a registered file of the default
AI-agent list, is still checked, and a hidden folder that holds a registered Artifact counts as
opened for the other files in it (as in drift).

Before the first commit (an unborn HEAD) there is no commit to diff from: with no `base`, every staged
and untracked-unignored application file is a changed file (`scope.source: unborn`).

An unregistered changed file is an error when the ChangeSet changed a Node in an implementation layer
and the file is code by drift's rule (`drift.code_role`): a `source` or `test` file, or a file the
scanner does not recognise (`asset`) whose extension a registered Artifact already has. Other files
(doc, config, generated, other assets such as locale JSON or SVG), and every unregistered file under
a design-only or registration-only ChangeSet, are warnings.

A ChangeSet that changed a Node outside the implementation layers (an L1 rule, an L2 requirement) also
owns every implementation-layer Node among its recorded impact candidates (`impactScope`): every file bound
to such a candidate is done when it changed in the checked range, or when the candidate's latest impact
review is a current `no_change` or `addressed` (`impact_review.accepted_review`). Otherwise it is an
`unaddressed_impact` error naming the candidate, the Edge path to the change that made it one and the
review commands. A ChangeSet that changed only implementation-layer Nodes asks only for its own Nodes' code
links, test code and observations.

Rule checks (`content.checks`, code/rule_check): a changed registered file in a check's scope gets one `rule_violation`
item per check whose hits this change introduced (compared with the base commit's text; every hit without one), with the
check's own severity, so an `error` check makes the handoff incomplete. A known deviation does not hide an introduced
hit (`knownDeviation`); hits the base already had are never reported here.

Config `implementation.findings: warn` (set by `init --preset lite`) reports every error as a warning
instead: the items and their kinds stay (`ruleSeverity: error`), the check becomes `complete`.

Config `implementation.managed` (`managed_settings`) marks a project inspan manages from the start, and changes
three things here. Only a confirmed binding is code or test code of a changed Node, and only an `implements` or
`follows` one is its code (test code alone, or a deviation, does not build it): one that has suggested
bindings alone keeps its error, with `suggestedOnly: true`. Unregistered files are looked for on disk
too: every code file under `managed.roots` (`managed_files`: from Git's file list, or from the folders
themselves outside a Git worktree), not only the changed ones, so the check runs without Git and without a
changed-file list (`scope.source: filesystem`). And a registered code file under those roots that no binding
links to a Node is an error (`unbound_file`), as an unregistered one is. An unregistered changed file in a
third-party folder (`scanner.THIRD_PARTY_FOLDERS`: `node_modules`, `vendor`, `venv`, ...) is ignored there too, as
that file list, open-items `coverage`, drift and the edit hook leave it out: Git lists such a file until a
`.gitignore` names it. So is a code file with nothing to bind (`linkable_file`: a symlink, an empty file, a file
that is gone). Without the key nothing changes: a binding's status is not read and such a file is a changed file.

`suggest` (`--suggest-out`) adds a draft Proposal that registers and binds what the check found unregistered
(`binding_draft`): `basis: authored` operations for this ChangeSet, a confirmed binding only where one changed
Node can be meant. It is a draft to review, never applied here, and never registers a file in a third-party folder.
A file that is already registered is never given a binding: nothing says it was written for this ChangeSet, so
it is only listed (`candidates`) for the reviewer to bind. A draft with no operation says why and what to do next
(`note`). The draft reads the disk, not who wrote what: in a managed project it fills a binding in only while no
Node outside the ChangeSet still owes code (`code_debts`) and no newer ChangeSet changed an implementation-layer
Node, and otherwise registers the files unbound and says so (`warning`). `files` (`--file`) keeps the draft to the
files the caller names as written for this ChangeSet.
"""
from collections import deque
from datetime import datetime
from fnmatch import fnmatchcase
from ..core.inferred_record import standing

import os
from pathlib import Path, PurePosixPath
import re
import shlex
import stat
from types import SimpleNamespace

from ..core.apply_engine import check_documents
from ..core.artifact_model import generated_marker
from ..core.artifact_observation import (AI_DECISION_WORDS, IMPACT_REVIEW_PLACEHOLDER, OTHER_CHECKOUT,
                                         REASON_PLACEHOLDER, ArtifactObservationError, ai_decides, authored_scope,
                                         loop_mode, observation_records, observation_status, unedited_design_change)
from .drift import (app_repository, application_files, changed_app_files, code_role, path_key, project_option,
                    proposal_draft, registered_suffixes)
from ..core.file_fingerprint import FingerprintError, relative_file_path
from .git_read import GitError, git_read
from ..core.history import HistoryError, HistoryQuery
from ..core.impact_paths import annotation_only_operation, hop_index
from ..core.impact_review import ImpactReviewError, accepted_review, candidate_reviews, node_reviews
from ..core.model_store import (decode_json, document_hash, project_access, read_snapshot, recorded_changes, safe_path,
                          transaction_index)
from .scanner import GENERATED_FOLDERS, THIRD_PARTY_FOLDERS, hidden_folder, hidden_path, opened_folders
from .test_runs import runs_from
from .source_scan import MAX_SOURCE_BYTES
from .unit_scan import check_artifact_units, summarize_units

DEFAULT_LAYERS = ('L3', 'L4', 'L5', 'L6')
AGENT_FILES = ('AGENTS.md', '*/AGENTS.md', 'CLAUDE.md', '*/CLAUDE.md', 'CLAUDE.local.md', '*/CLAUDE.local.md',
               'GEMINI.md', '*/GEMINI.md', '.github/copilot-instructions.md')  # AI-agent instruction files
DEFAULT_IGNORE = ('design/**', *AGENT_FILES)
# Config `implementation.findings`: `error` keeps each rule's severity; `warn` (init --preset lite) reports every
# finding as a warning (`ruleSeverity` keeps the rule's own), so the check is never incomplete.
DEFAULT_FINDINGS = 'error'
FINDINGS = ('error', 'warn')
MANAGED = ('.inspan', '.inspan.lock', '.git')
# Config `implementation.managed.lifecycles`: the Node lifecycles that owe code. A created Node is always a
# draft, so the default keeps it; a deprecated Node never owes code.
DEFAULT_LIFECYCLES = ('draft', 'review', 'approved')
EXPECTED = ('implements', 'verifies')  # the code Core can expect of a Node, in this order
SPEC_LAYER = 'L6'  # the layer whose Nodes Core expects test code of
CONFIRMABLE = ('implements', 'follows', 'verifies')  # the suggested bindings a binding draft confirms (binding_draft)
BUILT = ('implements', 'follows')  # the bindings that are a Node's code in a managed project (node_coverage `built_only`)
OWING_SHOWN = 5  # the ChangeSets or Nodes that owe code which a warning, a note or open-items names before `and N more`
SUBMIT_WAIT = 30  # seconds the printed `inspan change <draft> --observe` retries a busy store (`--wait`)
# The ChangeSet of a printed draft command when nothing says which ChangeSet a file was written for (`draft_change`
# picks none). Quoted, it reaches the CLI as it is: an unedited command is refused (UNKNOWN_CHANGESET). The draft
# file of that command is named after the code file, never after this placeholder (`binding_draft_path`).
CHANGE_PLACEHOLDER = '<chg>'
# The message of `node_without_code` in a managed project: test code, a deviation or a suggestion is not its code.
NO_BUILT_CODE = 'Changed Node in an implementation layer has no confirmed implements or follows binding.'

RULES = {
    'unregistered_change': ('error', 'Changed file is not registered as an Artifact.'),
    'unregistered_other_change': ('warning', 'Changed file is not registered as an Artifact; it is not a source or test '
                                             'file (a doc, config or generated file, or an asset whose extension no '
                                             'registered Artifact has), or this ChangeSet changed no Node in an '
                                             'implementation layer.'),
    'stale_observation': ('error', 'Changed registered file has no observation that is current for its bytes and design.'),
    'node_without_code': ('error', 'Changed Node in an implementation layer has no file or unit binding.'),
    'spec_without_test_code': ('error', 'Changed L6 Node has no verifies binding to test code.'),
    # open-items `coverage` (a managed project): the two rules above for every Node, and these two for every file.
    'unmanaged_file': ('error', 'Code file under implementation.managed.roots is not registered as an Artifact.'),
    'unbound_file': ('error', 'Registered code file under implementation.managed.roots has no binding to a Node.'),
    'test_code_unchanged': ('warning', 'Changed L6 Node is verified only by test files this change did not touch; '
                                       'confirm the existing tests cover the new behaviour.'),
    'out_of_scope_change': ('warning', 'Changed registered file is not bound to a Node this ChangeSet changed or '
                                       'listed as an impact candidate.'),
    'no_test_run': ('warning', 'Changed L6 Node has no recorded test run for this ChangeSet.'),
    'failing_test_run': ('warning', 'The latest recorded test run for this Node did not pass.'),
    'stale_test_run': ('warning', 'The latest recorded test run is bound to test code that changed or was observed again.'),
    'missing_unit': ('warning', 'Declared unit of a changed file is not found in its text: rename the unit or move its '
                                'bindings when a binding names it (unitId); otherwise it is an inventory entry that does '
                                'not block a handoff.'),
    # missing_unit of a changed file that a confirmed verifies binding covers (test code): a test that went away.
    'test_unit_missing': ('error', 'Declared unit of a changed test file is not found in its text: the test was '
                                   'removed, or renamed with no single new test to pair it with. Restore it, rename '
                                   'the unit, or remove it from the Artifact when the test was meant to go.'),
    'implementation_gap': ('warning', 'A binding of a changed Node records a gap (partial, mismatch or broken '
                                      'implementation): finish the code, or keep the gap as known work.'),
    'unaddressed_impact': ('error', 'File bound to an implementation-layer impact candidate of a design change outside '
                                    'the implementation layers did not change, and the candidate has no current '
                                    'no_change or addressed impact review: change the file, or prepare an impact '
                                    'review, add the assessment and record it (next).'),
    # Its severity is the check's own (`severity`, warning by default): see rule_check.changed_violations.
    'rule_violation': ('warning', 'Changed registered file has rule check hits this change introduced (violation '
                                  'candidates): fix the lines, or propose a deviates binding when the deviation is '
                                  'intended.'),
}


def _item(rule, **extra):
    severity, message = RULES[rule]
    return {'kind': rule, 'severity': severity, 'message': message, **extra}


def _changed_files(root, base, changed_files, managed=False):
    """`managed`: outside a Git worktree, with no `base`, no file is known to have changed (`source: filesystem`)
    and the check goes on with what is on disk (`managed_files`) instead of refusing."""
    if changed_files is not None:
        files = set()
        for path in changed_files:
            files.add(relative_file_path(path))
        return {'source': 'explicit', 'base': None}, files
    layout, prefix = app_repository(root)
    if layout is None:
        if managed and base is None:
            return {'source': 'filesystem', 'base': None}, set()
        raise GitError('NOT_GIT_WORKTREE', 'project is not in a Git worktree; pass the changed files explicitly')
    oid, files = changed_app_files(layout, prefix, base)
    return {'source': 'git' if oid else 'unborn', 'base': oid}, files  # unborn: no commit yet, every file is new


def _base_reader(root, origin):
    """A function of an application-relative path returning `(path at the base, bytes)` of the file at the scope's
    base commit (`origin.base`, Git only), or None: the earlier text unit_scan compares a missing test unit with.
    A path the base lacks is looked up as the new side of a rename the index records against the base (`git diff
    --cached -M`, so no worktree filter runs). Git is asked only when a file has a missing test unit."""
    if origin.get('source') != 'git' or not origin.get('base'):
        return None
    oid, found = origin['base'], {}

    def read(path):
        if path in found:
            return found[path]
        found[path] = None
        try:
            layout, prefix = app_repository(root)
            if layout is None:
                return None
            old = prefix + path
            blob = git_read(layout['repo'], 'cat-file', 'blob', f'{oid}:{old}', check=False)
            if blob.returncode:
                raw = git_read(layout['repo'], 'diff', '--cached', '--name-status', '-z', '-M', '--no-ext-diff',
                               '--no-textconv', oid, '--').stdout
                parts, renamed, at = [os.fsdecode(part) for part in raw.split(b'\0')], [], 0
                while at < len(parts) and parts[at]:
                    status = parts[at]
                    width = 2 if status[:1] in ('R', 'C') else 1  # a rename or copy names two paths
                    paths = parts[at + 1:at + 1 + width]
                    if status[:1] == 'R' and len(paths) == 2 and paths[1] == old and paths[0].startswith(prefix):
                        renamed.append(paths[0])
                    at += 1 + width
                if len(renamed) != 1:
                    return None
                old = renamed[0]
                blob = git_read(layout['repo'], 'cat-file', 'blob', f'{oid}:{old}', check=False)
                if blob.returncode:
                    return None
            if len(blob.stdout) <= MAX_SOURCE_BYTES:
                found[path] = (old[len(prefix):], blob.stdout)
        except (GitError, OSError):
            return None
        return found[path]
    return read


RENAME_WHY = {'same_body': 'same test body', 'same_position': 'same position', 'similar_body': 'similar body'}


def rename_fields(renamed):
    """{to, why[, similarity, bodyDiff]} of a `renamedTo`."""
    return {'to': renamed['name'], 'why': renamed.get('why', 'same_body'),
            **{key: renamed[key] for key in ('similarity', 'bodyDiff') if key in renamed}}


def renamed_message(unit):
    """The message of a missing test unit with `renamedTo` or `renameCandidates` (check_artifact_units), else None."""
    name = f"Declared test unit {unit['name']!r}"
    renamed = unit.get('renamedTo')
    if renamed:
        return (f"{name} is gone from its changed file; the test {renamed['name']!r} (line {renamed['line']}) takes "
                f"its place ({rename_label(renamed)}): the first inspan finish or fix call renames the unit in its "
                "bind Proposal, which is approved like any unit change")
    shown = ', '.join(f"{item['name']!r} (line {item['line']})" for item in unit.get('renameCandidates', ())[:3])
    if not shown:
        return None
    more = len(unit['renameCandidates']) - 3
    return (f"{name} is gone from its changed file and may have been renamed to one of: {shown}"
            + (f' and {more} more' if more > 0 else '') + "; with several candidates nothing is renamed: rename the "
            "unit in a Proposal (replace /units/<i>/name), restore the test, or remove the unit when the test was "
            "meant to go")


def rename_label(renamed):
    """`same test body`, or `same position, body changed, similarity 0.93` and the like (renamedTo): a changed body
    is one with `similarity`."""
    label = RENAME_WHY.get(renamed.get('why'), RENAME_WHY['same_body'])
    return label + (f", body changed, similarity {renamed['similarity']:.2f}" if 'similarity' in renamed else '')


def unit_renames(root, query, paths, base='HEAD'):
    """[{artifactId, path, unitId, from, to, why[, similarity]}] of the declared test units of the registered files
    among `paths` whose test was renamed since commit `base` (unit_scan.renamed_test_units; `inspan fix`, which has
    no ChangeSet scope). The caller holds the read gate on `root`. Outside Git nothing is found."""
    by_path = {path_key(a['path']): a for a in query.artifacts.values()}
    reader, found = _base_reader(root, {'source': 'git', 'base': base}), []
    for path in paths:
        artifact = by_path.get(path_key(path))
        if artifact is None or not any(unit['kind'] == 'test' for unit in artifact.get('units', ())):
            continue
        for unit in check_artifact_units(root.parent, artifact, base=reader)['units']:
            if 'renamedTo' in unit:
                found.append({'artifactId': artifact['id'], 'path': artifact['path'], 'unitId': unit['unitId'],
                              'from': unit['name'], **rename_fields(unit['renamedTo'])})
    return found


def _ignored(path, patterns, registered, default_patterns, opened=frozenset()):
    """Managed data and `implementation.ignore` matches. Hidden paths, and the default AI-agent instruction
    files, are ignored only when no Artifact registers them: a registered file is always checked. A hidden
    folder in `opened` (it holds a registered Artifact, `scanner.opened_folders`) is not hidden, as in drift."""
    if path.split('/')[0] in MANAGED:
        return True
    if path_key(path) in registered:
        patterns = [p for p in patterns if not (default_patterns and p in AGENT_FILES)]
        return any(fnmatchcase(path, pattern) for pattern in patterns)
    return hidden_path(path, opened) or any(fnmatchcase(path, pattern) for pattern in patterns)


def managed_settings(config):
    """Config `implementation.managed` as {roots, lifecycles} (`lifecycles` defaults to DEFAULT_LIFECYCLES), or
    None: the project is not managed by inspan from the start, and no rule of a managed project applies to it."""
    managed = config.get('implementation', {}).get('managed')
    if managed is None:
        return None
    return {'roots': list(managed['roots']), 'lifecycles': list(managed.get('lifecycles', DEFAULT_LIFECYCLES))}


def in_roots(path, roots):
    """Whether an application-relative file is under one of the managed `roots`. `.` is the whole application; any
    other root is a glob of the engine `implementation.ignore` uses (`*` crosses `/`) that the path or one of its
    folders matches, so `src` and `packages/*/src` each name every file below."""
    folders = [folder.as_posix() for folder in PurePosixPath(path).parents][:-1]
    for root in roots:
        pattern = root.strip().removeprefix('./').strip('/')
        if pattern in ('', '.') or any(fnmatchcase(name, pattern) for name in (path, *folders)):
            return True
    return False


def _third_party(path):
    """Whether an application-relative path lies in, or is, a third-party folder (`scanner.THIRD_PARTY_FOLDERS`):
    code the project installed, never code written for a Node. Git lists a symlinked `frontend/node_modules` (a
    worktree's link to the main checkout's packages) as one path, so the last part counts too."""
    return any(part.casefold() in THIRD_PARTY_FOLDERS for part in PurePosixPath(path).parts)


def third_party_summary(paths):
    """{count, folders, line} of changed unregistered paths in a third-party folder (`_third_party`, such as a
    symlinked `node_modules` Git lists as one path): the check names them in one info line instead of an
    `unregistered_other_change` warning each, so an edit there still leaves a trace."""
    folders = sorted({part for path in paths for part in PurePosixPath(path).parts
                      if part.casefold() in THIRD_PARTY_FOLDERS})
    return {'count': len(paths), 'folders': folders,
            'line': f"{len(paths)} third-party path{'s' if len(paths) != 1 else ''} changed "
                    f"({', '.join(folders)}): not checked"}


def linkable_file(app, path):
    """Whether an application-relative code file is there to register and bind in a managed project: a regular
    file that is no symlink and holds more than whitespace. An empty file (an empty `__init__.py`) has nothing
    to bind, a link is the file it points to, and a path that is gone has no file. The one rule
    implementation-check, the binding draft, open-items `coverage`, drift and the edit hook share, so none of
    them asks for a registration that another leaves out."""
    full = Path(app) / path
    try:
        if not stat.S_ISREG(os.lstat(full).st_mode):
            return False
        with open(full, 'rb') as stream:
            while chunk := stream.read(65536):
                if chunk.strip():
                    return True
    except OSError:
        return False
    return False


def _disk_files(app, opened):
    """Regular files below the application folder, for a project outside a Git worktree. Managed data, third-party
    and generated trees and hidden folders (but one that leads to an `opened` folder) are not entered and
    symlinks are not followed. `.gitignore` is not read: `implementation.ignore` is the only other filter."""
    skipped = {*MANAGED, *THIRD_PARTY_FOLDERS, *GENERATED_FOLDERS}
    files = []
    for current, folders, names in os.walk(app, followlinks=False):
        relative = Path(current).relative_to(app).as_posix()
        prefix = '' if relative == '.' else relative + '/'
        folders[:] = sorted(
            name for name in folders
            if name.casefold() not in skipped and not os.path.islink(os.path.join(current, name))
            and (not hidden_folder(name) or any((folder + '/').startswith(prefix + name + '/') for folder in opened)))
        files += [prefix + name for name in sorted(names)
                  if os.path.isfile(os.path.join(current, name)) and not os.path.islink(os.path.join(current, name))]
    return files


def _managed_rule(query, roots):
    """path -> whether a managed project's file list keeps an application-relative file: it is under `roots`
    (`in_roots`), is not managed data, lies in no third-party folder and matches no `implementation.ignore`
    pattern (a registered file of the default AI-agent list stays, as for a changed file). Hidden paths are kept."""
    settings = query.config.get('implementation', {})
    patterns = list(settings.get('ignore', DEFAULT_IGNORE))
    agent_free = [pattern for pattern in patterns if not ('ignore' not in settings and pattern in AGENT_FILES)]
    registered = {path_key(a['path']) for a in query.artifacts.values()}

    def kept(path):
        if not in_roots(path, roots) or path.split('/')[0] in MANAGED or _third_party(path):
            return False
        active = agent_free if path_key(path) in registered else patterns
        return not any(fnmatchcase(path, pattern) for pattern in active)
    return kept


def managed_listing(root, query, managed):
    """(source, {path: tracked}) of the application files under `managed['roots']`, by path. The caller holds the
    read gate on `root`. implementation-check, open-items `coverage` and drift read a managed project's files
    through this one list.

    Files are listed from Git (tracked, and untracked but not ignored; `source: git`, also before the first
    commit) or, outside a Git worktree or when Git cannot be read, from the folders themselves (`source:
    filesystem`, which knows no `.gitignore` and tracks nothing). Managed data, files in a third-party folder and
    `implementation.ignore` matches are left out (`_managed_rule`). Hidden paths stay in the list: the caller
    counts or drops them (`scanner.hidden_path`)."""
    layout, prefix = app_repository(root)
    listed, source = None, 'git'
    if layout is not None:
        try:
            listed = application_files(layout, prefix, ['.'], True)
        except GitError:
            listed = None
    if listed is None:
        opened = opened_folders(a['path'] for a in query.artifacts.values())
        listed, source = dict.fromkeys(_disk_files(root.parent, opened), False), 'filesystem'
    kept = _managed_rule(query, managed['roots'])
    return source, {path: listed[path] for path in sorted(listed) if kept(path)}


def managed_code(query, managed, path, app=None):
    """The role (`drift.code_role`) of one application-relative file when it is code a managed project registers
    and binds, else None: the judgement of `managed_files` for a single path, with no Git and no walk (the edit
    hook's, so `.gitignore` is not read). An unregistered hidden path is never code; a registered one is judged
    as any other registered file. With `app` (the application folder) the file must also be `linkable_file`."""
    paths = [a['path'] for a in query.artifacts.values()]
    role, code = code_role(path, registered_suffixes(paths))
    if not code or not _managed_rule(query, managed['roots'])(path):
        return None
    if app is not None and not linkable_file(app, path):
        return None
    registered = path_key(path) in {path_key(known) for known in paths}
    return None if not registered and hidden_path(path, opened_folders(paths)) else role


def design_targets(operations, query):
    """The IDs of the Nodes a ChangeSet's `operations` create, update, restore, repair or transition, as a set: a
    deleted Node, and one only annotated (every update of it an `annotation_only_operation`, such as an x-conflicts
    record), are left out. An annotation changes no design, so it owes no code, binding or test run.

    Except when the same ChangeSet's design change reaches the annotated Node over confirmed propagating Edges of
    `query` (from a changed or deleted Node, or from the source of a changed Edge): the Compiler leaves a Node the
    ChangeSet touched out of `impacts`, so it would otherwise be neither a changed Node nor an impact candidate."""
    found, annotated, seeds, sources = set(), set(), set(), set()
    for op in operations:
        if op.get('entity') == 'node':
            if op.get('action') == 'delete':
                seeds.add(op['targetId'])
            elif annotation_only_operation(op):
                annotated.add(op['targetId'])
            else:
                found.add(op['targetId'])
        elif op.get('entity') == 'edge':
            for edge in (query.edges.get(op.get('targetId')), op.get('data')):
                if isinstance(edge, dict) and isinstance(edge.get('from'), str):
                    sources.add(edge['from'])
    annotated -= found
    if annotated and (found or seeds or sources):
        reached = set(sources)
        for seed in sorted((found | seeds | sources) & set(query.nodes)):
            reached.update(item['nodeId'] for item in query.impact(seed, include_edge_ids=False))
        found |= annotated & reached
    return found


def completed_changes(root, snapshot):
    """The records of the completed ChangeSets (committed, and not reverted: `ledger.reverted_change_sets`), newest
    first. Reads the ChangeSet files of `snapshot` and the transaction index without writing its cache."""
    from ..intake.ledger import reverted_change_sets  # late: the ledger's modules import the Compiler and Apply
    committed = {entry.get('changeSetId') for entry in transaction_index(root, write=False).values()
                 if entry.get('status') == 'committed'}
    changes = {change_id: record for change_id, (_, record) in recorded_changes(snapshot).items()}
    reverted = reverted_change_sets(changes)

    def applied(record):
        stamp = record.get('appliedAt') or record.get('createdAt')
        return datetime.fromisoformat((stamp if isinstance(stamp, str) else '1970-01-01T00:00:00Z').replace('Z', '+00:00'))
    return sorted((record for change_id, record in changes.items() if change_id in committed and change_id not in reverted),
                  key=lambda record: (applied(record), record['id']), reverse=True)


def latest_implementation_change(root, snapshot, query, records=None):
    """The ID of the newest completed ChangeSet (`completed_changes`, or the `records` the caller already read) that
    changed a Node still live in an implementation layer, or None: the ChangeSet a binding draft is asked for when
    only a file is known and no ChangeSet still owes code (`draft_change`)."""
    layers = query.config.get('implementation', {}).get('layers', DEFAULT_LAYERS)
    for record in completed_changes(root, snapshot) if records is None else records:
        if any(query.nodes.get(node_id, {}).get('layer') in layers
               for node_id in design_targets(record['operations'], query)):
            return record['id']
    return None


def code_debts(query, managed, records, coverage=None):
    """The code a managed project still owes, as open-items `coverage` judges it: {nodes, changeSets}.

    `nodes`: every Node of an implementation layer and of `managed.lifecycles` that lacks confirmed code
    (`implements` or `follows`) or, for an L6 Node, confirmed test code (`node_coverage`, or the `coverage` the
    caller already read with those lifecycles), as {nodeId, key, layer, title, changeSetId} by layer and key.
    `changeSetId` is the newest completed ChangeSet that changed the Node (`records`: the completed ChangeSet
    records, newest first), None when none did. `changeSets`: the completed ChangeSets that still owe code,
    [{changeSetId, nodes}] newest first, each with the Nodes above that name it. The one judgement of "which
    work is a file on disk for" that the binding draft, open-items and the edit hook share."""
    layers = list(query.config.get('implementation', {}).get('layers', DEFAULT_LAYERS))
    if coverage is None:
        coverage = node_coverage(query, layers, managed['lifecycles'], confirmed_only=True, built_only=True)
    changed, order = {}, {}
    for record in records:
        order.setdefault(record['id'], len(order))
        for node_id in design_targets(record['operations'], query):
            changed.setdefault(node_id, record['id'])
    nodes = sorted(({'nodeId': node_id, 'key': query.nodes[node_id]['key'], 'layer': query.nodes[node_id]['layer'],
                     'title': query.nodes[node_id]['title'], 'changeSetId': changed.get(node_id)}
                    for node_id, found in coverage.items()
                    if found['expects']['implements'] and (not found['code'] or 'verifies' in found['missing'])),
                   key=lambda node: (node['layer'], node['key'], node['nodeId']))
    groups = {}
    for node in nodes:
        if node['changeSetId'] is not None:
            groups.setdefault(node['changeSetId'], []).append(node)
    return {'nodes': nodes, 'changeSets': [{'changeSetId': change_id, 'nodes': groups[change_id]}
                                           for change_id in sorted(groups, key=order.get)]}


def draft_change(debts, latest):
    """(ChangeSet ID or None, owing) of the binding draft a printed command asks for when only a file is known
    (open-items `unmanaged_file`, the edit hook). `debts` is `code_debts`, `latest` the newest completed ChangeSet
    that changed an implementation-layer Node (or None).

    `latest` is picked while no other completed ChangeSet owes code: none owes any (None: no such ChangeSet yet, a
    drift draft registers the file), or `latest` alone does. Its draft is then safe unfiltered: `binding_draft`
    fills a binding in only while no Node outside the ChangeSet owes code. Any other ChangeSet that owes code
    (one that is not `latest`, or two or more) leaves the file open between that work and the newest: nothing says
    which one it was written for, and an unfiltered draft of the owing one would settle its Node with a file of
    the newest work. So no ChangeSet is picked (None) and `owing` lists them (`debts['changeSets']`, else []):
    the command then names CHANGE_PLACEHOLDER and the file (`--file`), and `open_choice` says what to choose from."""
    owing = debts['changeSets']
    if [entry['changeSetId'] for entry in owing] in ([], [latest]):
        return latest, []
    return None, owing


def open_choice(owing, latest, total=None):
    """What a file's ChangeSet is chosen from when `draft_change` picks none, as a clause: the ChangeSets that
    still owe code (`owing_text`; `total` when `owing` is only the first of them) and, when it is not one of
    them, the newest completed ChangeSet that changed an implementation-layer Node (`latest`), which owes none."""
    more = (total or len(owing)) - len(owing)
    text = f"still owing code: {owing_text(owing)}{f' and {more} more' if more > 0 else ''}"
    if latest is not None and all(entry['changeSetId'] != latest for entry in owing):
        text += f'; the newest ChangeSet that changed an implementation-layer Node, {latest}, owes none'
    return text


def node_label(node, limit=40):
    """`KEY title` of a Node in a printed list, the title cut to `limit` characters."""
    title = node.get('title') or ''
    return f"{node['key']} {title if len(title) <= limit else title[:limit - 1] + '…'}".strip()


def owing_text(change_sets, loose=()):
    """The ChangeSets that still owe code as one line: `chg_… (KEY title, …)`, at most OWING_SHOWN entries and
    three Nodes each, then `and N more`. `loose` are owing Nodes no completed ChangeSet changed, named after them."""
    def nodes(found):
        return ', '.join(map(node_label, found[:3])) + (f' and {len(found) - 3} more' if len(found) > 3 else '')
    parts = [f"{entry['changeSetId']} ({nodes(entry['nodes'])})" for entry in change_sets]
    parts += [f'{node_label(node)} (no completed ChangeSet changed it)' for node in loose]
    more = len(parts) - OWING_SHOWN
    return ', '.join(parts[:OWING_SHOWN]) + (f' and {more} more' if more > 0 else '')


def managed_files(root, query, managed):
    """The code files of a managed project as they are on disk now, whatever changed and whenever:
    {source, files, unregistered, unbound, emptyRoots}. The caller holds the read gate on `root`; `managed` is
    `managed_settings`.

    The files are `managed_listing`'s: under `managed.roots`, from Git or (`source: filesystem`) from the folders
    themselves, not ignored as implementation-check ignores a changed file (`implementation.ignore`, hidden
    paths, managed data) and in no third-party folder. One counts when it is code by drift's rule
    (`drift.code_role`: `source`, `test`, or an asset with a registered extension; config, doc and generated
    files are not code) or registered. `files` is their number; `unregistered` lists the ones no Artifact
    registers ({path, role}, by path) and `unbound` the registered code files that have no binding at all
    ({path, role, artifactId}, by path; one with a `condition`, dead or stale, owes none, as for the edit hook):
    each is still on disk with something to bind (`linkable_file`: no symlink, no empty file). `emptyRoots` lists
    the `managed.roots` under which the list holds no file (a typing or letter-case mistake: the match is case
    sensitive); the whole application (`.`) is never one."""
    by_path = {path_key(a['path']): a for a in query.artifacts.values()}
    registered_paths = [a['path'] for a in query.artifacts.values()]
    opened, suffixes = opened_folders(registered_paths), registered_suffixes(registered_paths)
    app = root.parent
    source, listed = managed_listing(root, query, managed)
    files, unregistered, unbound = 0, [], []

    def on_disk(path):  # Git still lists a tracked file deleted from disk.
        return linkable_file(app, path)
    for path in listed:
        artifact = by_path.get(path_key(path))
        role, code = code_role(path, suffixes)
        if artifact is not None:
            files += 1
            if code and not artifact['bindings'] and 'condition' not in artifact and on_disk(path):
                unbound.append({'path': artifact['path'], 'role': role, 'artifactId': artifact['id']})
        elif code and not hidden_path(path, opened) and on_disk(path):
            files += 1
            unregistered.append({'path': path, 'role': role})
    empty = [root for root in managed['roots'] if root.strip().removeprefix('./').strip('/') not in ('', '.')
             and not any(in_roots(path, [root]) for path in listed)]
    return {'source': source, 'files': files, 'unregistered': unregistered, 'unbound': unbound, 'emptyRoots': empty}


def binding_counts(artifact, binding, confirmed_only=False):
    """Whether a binding is code or test code of its Node. A dead or stale file (Artifact `condition`) is a
    known gap, never code, and so is a binding whose `gap` says the implementation is broken (partial and mismatch
    still count: the code is there); a suggested binding does not count when `confirmed_only` is True or names its
    relation."""
    if 'condition' in artifact or (binding.get('gap') or {}).get('kind') == 'broken':
        return False
    strict = confirmed_only if isinstance(confirmed_only, bool) else binding['relation'] in confirmed_only
    return binding['status'] == 'confirmed' or not strict


def binding_gaps(bound):
    """[{path, relation, kind, evidence?, detail}] of the bindings in `bound` ((Artifact, binding) pairs) that record a
    `gap`, in path order: what code-targets, implementation-check and open-items show of a partial, mismatched or
    broken implementation."""
    found = [{'path': artifact['path'], 'relation': binding['relation'], 'kind': binding['gap']['kind'],
              **({'evidence': binding['gap']['evidence']} if 'evidence' in binding['gap'] else {}),
              'detail': binding['gap']['detail']}
             for artifact, binding in bound if isinstance(binding.get('gap'), dict)]
    return sorted(found, key=lambda item: (item['path'], item['relation'], item['kind']))


def node_coverage(query, layers, lifecycles=None, confirmed_only=False, built_only=False):
    """{nodeId: coverage} of every Node whose lifecycle is in `lifecycles` (None: every Node): the one place that
    judges which registered files are a Node's code and test code and what Core expects of it but does not find.
    implementation-check, the overview report and the GUI's marks read it, each with its own `confirmed_only`
    (False, True, or the relations whose suggested bindings do not count).

    coverage: `expects` {implements: the layer is in `layers`, verifies: an L6 Node}; `implements` and `verifies`,
    the sorted paths of the files whose binding of that relation counts (`binding_counts`); `code`, whether any
    counted binding but `consumes` exists (consuming a contract is not building it) or, with `built_only` (a
    managed project), whether a counted `implements` or `follows` one does (BUILT: test code or a deviation alone
    is not the Node built); `missing`, the expected relations without a counted file (EXPECTED order);
    `suggestedOnly` {code, verifies}, whether `code` or `verifies` is empty only because `confirmed_only` left out
    a suggested binding; `bound`, every (Artifact, binding) that names the Node, counted or not, in the order of
    `query.artifacts`."""
    def builds(relation):
        return relation in BUILT if built_only else relation != 'consumes'
    found = {}
    for artifact in query.artifacts.values():
        for binding in artifact['bindings']:
            found.setdefault(binding['nodeId'], []).append((artifact, binding))
    coverage = {}
    for node_id, node in query.nodes.items():
        if lifecycles is not None and node['lifecycle'] not in lifecycles:
            continue
        bound = found.get(node_id, [])
        counted = [(a, b) for a, b in bound if binding_counts(a, b, confirmed_only)]
        entry = {'expects': {'implements': node['layer'] in layers, 'verifies': node['layer'] == SPEC_LAYER},
                 **{relation: sorted({a['path'] for a, b in counted if b['relation'] == relation})
                    for relation in EXPECTED},
                 'code': any(builds(b['relation']) for _, b in counted), 'bound': bound}
        entry['missing'] = [relation for relation in EXPECTED if entry['expects'][relation] and not entry[relation]]
        loose = [b['relation'] for a, b in bound if binding_counts(a, b)] if confirmed_only else []
        entry['suggestedOnly'] = {'code': not entry['code'] and any(builds(relation) for relation in loose),
                                  'verifies': not entry['verifies'] and 'verifies' in loose}
        coverage[node_id] = entry
    return coverage


def _changed_nodes(change, query):
    """{nodeId: Node} of the Nodes the ChangeSet's operations target; a deleted Node is read from the trash."""
    trashed = {entry['node']['id']: entry['node'] for entry in query.trash.values()}
    found = {}
    for op in change['operations']:
        if op.get('entity') == 'node':
            node = query.nodes.get(op['targetId']) or trashed.get(op['targetId'])
            if node is not None:
                found[node['id']] = node
    return found


def _route_index(hops, item, query):
    """nodeId -> [(edgeId, toNodeId)] of one candidate's recorded route: the record's hop table (`hops`, an
    impact_paths.hop_index), or the item's explicit viaEdgeIds resolved against today's Edges (an Edge that
    no longer exists is dropped)."""
    if 'viaEdgeIds' not in item:
        return hops
    index = {}
    for edge_id in item['viaEdgeIds']:
        edge = query.edges.get(edge_id)
        if edge is not None:
            index.setdefault(edge['from'], []).append((edge_id, edge['to']))
    return index


def _relations(source):
    """nodeId -> [(edgeId, toNodeId)] of the Edges the committed ChangeSet created, changed or removed: every
    recorded version (before and after), so a removed or re-pointed relation still names its old target."""
    index = {}
    for item in (source or {}).get('files', ()):
        if item['entity'] != 'edge':
            continue
        for version in (item.get('before'), item.get('after')):
            if isinstance(version, dict) and isinstance(version.get('from'), str) and isinstance(version.get('to'), str):
                pair = (item['targetId'], version['to'])
                if pair not in index.setdefault(version['from'], []):
                    index[version['from']].append(pair)
    return index


def _cause(index, relations, start, design, changed):
    """(cause Node ID or None, Edge path) of one candidate.

    Breadth-first from the candidate over its recorded route and the Edges this ChangeSet changed
    (`relations`), neighbours in ID order. The cause is the nearest changed Node outside the implementation
    layers (`design`), else the nearest other changed Node, each with the hops that reach it. A route that
    reaches no changed Node but crosses a changed relation (the candidate of a link, re-point or unlink)
    ends at the nearest such Edge, with no cause Node. Nothing found: (None, [])."""
    parents, queue, order = {start: None}, deque([start]), []
    while queue:
        current = queue.popleft()
        order.append(current)
        steps = dict.fromkeys(index.get(current, ()), False)
        steps.update(dict.fromkeys(relations.get(current, ()), True))  # a hop over a changed Edge is a relation too
        for (edge_id, target), relation in sorted(steps.items()):
            if target not in parents:
                parents[target] = (current, edge_id, relation)
                queue.append(target)

    def path(node_id):
        hops = []
        while parents[node_id] is not None:
            previous, edge_id, _ = parents[node_id]
            hops.append({'nodeId': previous, 'edgeId': edge_id, 'toNodeId': node_id})
            node_id = previous
        return hops[::-1]

    reached = order[1:]
    for wanted in (design, changed):
        found = next((node_id for node_id in reached if node_id in wanted), None)
        if found is not None:
            return found, path(found)
    found = next((node_id for node_id in reached if parents[node_id][2]), None)
    return (None, path(found)) if found is not None else (None, [])


def _reviews(root, query, history, change_set_id, node_ids):
    """{nodeId: impact review item} of the scoped candidates; a ChangeSet whose reviews cannot be read at all
    leaves each candidate `unavailable` (not accepted) instead of failing the check."""
    if not node_ids:
        return {}
    try:
        return candidate_reviews(root, query, change_set_id, node_ids, history)
    except (ImpactReviewError, HistoryError, ArtifactObservationError, FingerprintError) as exc:
        return {node_id: {'nodeId': node_id, 'state': 'unavailable', 'error': exc.as_dict()} for node_id in node_ids}


def _review_summary(item):
    """What implementation-check shows of a candidate's review and whether it settles the candidate."""
    if 'error' in item:
        return {'state': item['state'], 'disposition': None, 'recordId': None, 'implementationFreshness': None,
                'accepted': False, 'error': item['error']}
    latest = item['latestRecord']
    summary = {'state': item['state'], 'disposition': item['disposition'],
               'recordId': latest['id'] if latest else None,
               'implementationFreshness': item['implementationFreshness'], 'accepted': accepted_review(item)}
    reasons = list(dict.fromkeys(item['staleReasons'] + item['implementationStaleReasons']))
    if reasons:
        summary['staleReasons'] = reasons
    return summary


def _review_file(node_id, item):
    """The --out name of a candidate's printed `impact-review prepare`: one per review baseline (the design basis
    and the head of the review chain), so a later round never collides with the file of an earlier one."""
    if 'error' in item:
        return f'review-{node_id}.json'
    head = item['latestRecord']['id'] if item['latestRecord'] else None
    return f'review-{node_id}-{document_hash({"basis": item["basis"], "head": head})[:12]}.json'


def _authored_files(history):
    """{ChangeSet ID: Artifact IDs}: the files a committed ChangeSet registered or changed for that ChangeSet as
    authored (`authoredFor`: the ChangeSet it names, or with null the operation's own)."""
    found = {}
    for entry in history.committed_changes():
        for op in entry['record']['operations']:
            if op.get('entity') == 'artifact' and op.get('authoredFor') is not None:
                found.setdefault(op['authoredFor'].get('changeSetId') or entry['changeSetId'], set()).add(op['targetId'])
    return found


def implementation_check(project, change_set_id, *, base=None, changed_files=None, project_arg=None, suggest=False,
                         files=None, draft_name=None, assets=None):
    """Read-only comparison of one committed ChangeSet with the files that actually changed.
    `project_arg` is the CLI's --project, repeated in the printed next commands. `suggest` adds
    `suggestedProposal`, the draft that registers and binds what the check found unlinked (`binding_draft`):
    `files` (`--file`: application-relative paths) keeps it to the files named as written for this ChangeSet, and
    `draft_name` (the file the draft is written to, as the CLI names it from the application folder) is mixed
    into its proposalId; `assets` (the paths `finish --bind` names) lets it register the asset files among them."""
    if changed_files is not None and base is not None:
        raise ValueError('use either a Git base commit or an explicit changed-file list')
    if files is not None and not suggest:
        raise ValueError('--file names the files of a binding draft: use it with --suggest-out')
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        history = HistoryQuery(root)
        trace = history.trace(change_set_id)
        if trace['executionStatus'] != 'committed':
            raise ValueError(f'ChangeSet is not committed: {change_set_id} ({trace["executionStatus"]})')
        scope = changed_scope(root, query, base, changed_files)
        runs = runs_from(root, query, change_set_id)['items']
        report = check_change(scope, query, change_set_id, trace['changeSet'], runs, project_arg,
                              root=root, history=history)
        if suggest:
            report['suggestedProposal'] = binding_draft(root, snapshot, query, scope, change_set_id, report,
                                                        files=files, name=draft_name, assets=assets)
        return report


def changed_scope(root, query, base=None, changed_files=None, listing=None):
    """What implementation_check reads once for any number of ChangeSets: the changed files (Git from `base`
    to HEAD plus the working tree, or the explicit list), which of them are ignored, the observation
    state and unit check of every changed registered file, and the code bound to every Node (`node_coverage`).
    The caller holds the read gate on `root`; `query` is `check_documents`'s result. Git errors
    (NOT_GIT_WORKTREE, an unknown base) are raised.

    A managed project (`managed_settings`) also carries the code files on disk (`managed_files`, or the
    `listing` the caller already read), counts confirmed bindings only (a Node's code: `implements` or `follows`),
    and outside a Git worktree is read with
    no changed file instead of raising NOT_GIT_WORKTREE (a `base` still needs Git). Its unregistered changed files
    in a third-party folder are ignored, as `managed_listing` leaves them out, and so is an unregistered changed
    code file that is not `linkable_file` (a symlink, an empty file, a file that is gone), as `managed_files`,
    the binding draft and open-items `coverage` leave it out; a registered one is still checked. A changed generated
    document (artifact_model.generated_marker) is registered and checked by nothing here: open-items `docs` owns it."""
    settings = query.config.get('implementation', {})
    layers = list(settings.get('layers', DEFAULT_LAYERS))
    patterns = list(settings.get('ignore', DEFAULT_IGNORE))
    findings = settings.get('findings', DEFAULT_FINDINGS)
    managed = managed_settings(query.config)
    origin, files = _changed_files(root, base, changed_files, managed is not None)
    if managed is not None and listing is None:
        listing = managed_files(root, query, managed)
    by_path = {path_key(a['path']): a for a in query.artifacts.values()}
    registered_paths = [a['path'] for a in query.artifacts.values()]
    opened, suffixes = opened_folders(registered_paths), registered_suffixes(registered_paths)
    def unlinkable(path):  # a managed project: an unregistered file no check, draft or coverage item asks for
        return managed is not None and path_key(path) not in by_path and (
            _third_party(path) or (code_role(path, suffixes)[1] and not linkable_file(root.parent, path)))
    ignored = sorted(path for path in files
                     if _ignored(path, patterns, by_path, 'ignore' not in settings, opened) or unlinkable(path))
    files = sorted(set(files) - set(ignored))
    # A generated document is no code of a ChangeSet: only render --doc records it (open-items `docs`).
    changed_artifacts = [by_path[path_key(path)] for path in files
                         if path_key(path) in by_path and generated_marker(by_path[path_key(path)]) is None]
    observations, unedited = {}, set()
    for artifact in changed_artifacts:
        try:
            records = observation_records(root, artifact['id'])
            state = observation_status(root, query, artifact['id'], records[-1] if records else None)
            observations[artifact['id']] = {'state': state['state'], 'staleReasons': state['staleReasons']}
            # Re-observing it needs --impact-review or --reason (artifact_observation.unedited_design_change).
            if state['state'] == 'changed' and unedited_design_change(state['staleReasons']):
                unedited.add(artifact['id'])
        except ArtifactObservationError as exc:
            observations[artifact['id']] = {'state': 'unreadable_history', 'staleReasons': [exc.code]}
    base_text = _base_reader(root, origin)
    unit_checks = [check_artifact_units(root.parent, artifact, base=base_text) for artifact in changed_artifacts]
    return {'origin': origin, 'files': files, 'ignored': ignored, 'layers': layers, 'patterns': patterns,
            'findings': findings, 'byPath': by_path, 'suffixes': suffixes, 'changedArtifacts': changed_artifacts,
            'observations': observations, 'unedited': unedited, 'unitChecks': unit_checks,
            'managed': managed, 'managedFiles': listing if managed is not None else None,
            'coverage': node_coverage(query, layers, confirmed_only=managed is not None,
                                      built_only=managed is not None)}


def check_change(scope, query, change_set_id, change, runs, project_arg=None, *, root, history):
    """implementation_check's report of one committed ChangeSet record `change`, from a `changed_scope` and
    the test runs recorded for it (`runs_from(..., change_set_id)['items']`). The caller holds the read gate
    on `root` (`history` is its HistoryQuery): the transitive scope reads this ChangeSet's committed evidence
    and its candidates' impact reviews. The report shares the scope's lists (changed files, observation
    reasons, unit checks), so a caller copies before editing it.

    A managed project outside a Git worktree knows no changed file (`source: filesystem`): there, a test file
    whose registration or binding was authored for this ChangeSet (`_authored_files`, read once for the scope)
    is test code this change wrote, so `test_code_unchanged` is not reported for it."""
    files, layers, by_path = scope['files'], scope['layers'], scope['byPath']
    changed_artifacts, observations, unit_checks = scope['changedArtifacts'], scope['observations'], scope['unitChecks']
    unedited, suffixes, coverage = scope['unedited'], scope['suffixes'], scope['coverage']
    # A Node the ChangeSet only annotated (x-* keys) is no changed Node: neither a cause nor owed code.
    targets = design_targets(change['operations'], query)
    only_annotated = {op['targetId'] for op in change['operations'] if annotation_only_operation(op)} - targets - {
        op['targetId'] for op in change['operations'] if op.get('entity') == 'node' and op.get('action') == 'delete'}
    # Transitive scope: implementation-layer candidates of a change outside the implementation layers.
    touched = {nid: node for nid, node in _changed_nodes(change, query).items() if nid not in only_annotated}
    design = {nid: node for nid, node in touched.items() if node['layer'] not in layers}
    changed_ids = {op['targetId'] for op in change['operations'] if op.get('entity') == 'node'}
    hops, scoped, changed_edges = hop_index(change.get('impactHops')), [], {}
    if design:
        try:
            changed_edges = _relations(history.committed_snapshot(change_set_id))
        except HistoryError:
            changed_edges = {}  # the reviews of this ChangeSet are unavailable too (_reviews)
    for impact in sorted(change.get('impacts', []) if design else [], key=lambda item: item['nodeId']):
        node = query.nodes.get(impact['nodeId'])
        # A candidate the ChangeSet also changed keeps the direct checks below; `none` was not flagged for review.
        if node is None or node['layer'] not in layers or impact['decision'] == 'none' or node['id'] in changed_ids:
            continue
        cause, route = _cause(_route_index(hops, impact, query), changed_edges, node['id'], design, touched)
        scoped.append((node, cause, route))
    reviews = _reviews(root, query, history, change_set_id, [node['id'] for node, _, _ in scoped])

    # An implementation-layer Node the ChangeSet only annotated (x-* keys) owes nothing: listed apart (annotationOnly).
    changed_nodes = sorted(node_id for node_id in targets if node_id in query.nodes)
    annotated = sorted(node_id for node_id in only_annotated
                       if node_id in query.nodes and query.nodes[node_id]['layer'] in layers)
    in_scope = set(changed_nodes) | {item['nodeId'] for item in change.get('impacts', [])}
    changed_paths = {path_key(path) for path in files}
    items, nodes = [], []

    needs_code = any(query.nodes[node_id]['layer'] in layers for node_id in changed_nodes)
    third_party = []  # unregistered changed paths in a third-party folder: counted in one line, never an item
    for path in files:
        if path_key(path) not in by_path:
            role, code = code_role(path, suffixes)
            rule = 'unregistered_change' if needs_code and code else 'unregistered_other_change'
            if rule == 'unregistered_other_change' and _third_party(path):
                third_party.append(path)
                continue
            items.append(_item(rule, path=path, role=role))
    # A managed project: every unregistered code file under managed.roots, whether or not it is known to have changed
    # (`managed: true`), by the rule of a changed one.
    for found in (scope['managedFiles'] or {}).get('unregistered', ()):
        if path_key(found['path']) not in changed_paths:
            items.append(_item('unregistered_change', **found, managed=True, message=RULES['unmanaged_file'][1])
                         if needs_code else _item('unregistered_other_change', **found, managed=True))
    # And every registered one that no binding links to a Node, under a ChangeSet that asks for code.
    for found in (scope['managedFiles'] or {}).get('unbound', ()) if needs_code else ():
        items.append(_item('unbound_file', **found, managed=True))
    for artifact in changed_artifacts:
        observation = observations[artifact['id']]
        if observation['state'] != 'current':
            items.append(_item('stale_observation', path=artifact['path'], artifactId=artifact['id'], **observation))
        if not {b['nodeId'] for b in artifact['bindings']} & in_scope:
            items.append(_item('out_of_scope_change', path=artifact['path'], artifactId=artifact['id']))
    for check in unit_checks:
        # A unit gone from test code (a file that a confirmed verifies binding covers, with no `condition`) is a test
        # removed: an error of this ChangeSet. In any other file it is an inventory entry (a warning).
        artifact = query.artifacts.get(check['artifactId']) or {}
        rule = ('test_unit_missing' if 'condition' not in artifact and any(
            b['relation'] == 'verifies' and b.get('status') == 'confirmed' for b in artifact.get('bindings', ()))
                else 'missing_unit')
        for unit in check['units']:
            if unit['state'] == 'missing':
                # A renamed test (unit_scan.renamed_test_units): `renamedTo` names the new test and why, and
                # `inspan finish`/`fix` record the rename before they observe; several possible new tests are
                # `renameCandidates`. The message names them.
                extra = {key: unit[key] for key in ('renamedTo', 'renameCandidates') if key in unit}
                message = renamed_message(unit)
                items.append(_item(rule, path=check['path'], artifactId=check['artifactId'],
                                   unitId=unit['unitId'], unit={'kind': unit['kind'], 'name': unit['name']},
                                   **extra, **({'message': message} if message else {})))

    for node_id in changed_nodes:
        node = query.nodes[node_id]
        if node['layer'] not in layers:
            continue
        # A dead or stale file (Artifact condition) is a known gap, not code or test code for the Node (node_coverage).
        covered = coverage[node_id]
        bound, tests = covered['bound'], list(covered['verifies'])
        nodes.append({'nodeId': node_id, 'key': node['key'], 'layer': node['layer'],
                      'implementedBy': list(covered['implements']), 'verifiedBy': tests})
        # follows/deviates/consumes and conditioned files are listed only when present.
        for relation, field in (('follows', 'followedBy'), ('deviates', 'deviatedBy'), ('consumes', 'consumedBy')):
            paths = sorted({a['path'] for a, b in bound if b['relation'] == relation})
            if paths:
                nodes[-1][field] = paths
        conditioned = sorted({(a['path'], a['condition']['state']) for a, _ in bound if 'condition' in a})
        if conditioned:
            nodes[-1]['conditioned'] = [{'path': path, 'state': state} for path, state in conditioned]
        gaps = binding_gaps(bound)
        if gaps:
            nodes[-1]['gaps'] = gaps
            items.append(_item('implementation_gap', nodeId=node_id, key=node['key'], gaps=gaps))
        # Consuming a contract is not building it: a Node bound only by consumers has no code of its own.
        # A managed project counts confirmed implements and follows bindings only (NO_BUILT_CODE): a Node with
        # suggested ones alone says `suggestedOnly`.
        if not covered['code']:
            items.append(_item('node_without_code', nodeId=node_id, key=node['key'],
                               **({'message': NO_BUILT_CODE} if scope['managed'] is not None else {}),
                               **({'consumedBy': nodes[-1]['consumedBy']} if 'consumedBy' in nodes[-1] else {}),
                               **({'suggestedOnly': True} if covered['suggestedOnly']['code'] else {})))
        if node['layer'] == SPEC_LAYER:
            if 'verifies' in covered['missing']:
                items.append(_item('spec_without_test_code', nodeId=node_id, key=node['key'],
                                   **({'suggestedOnly': True} if covered['suggestedOnly']['verifies'] else {})))
            elif not any(path_key(path) in changed_paths for path in tests):
                written = set()
                if scope['origin']['source'] == 'filesystem':
                    if 'authoredFiles' not in scope:
                        scope['authoredFiles'] = _authored_files(history)
                    written = scope['authoredFiles'].get(change_set_id, set())
                if not any(by_path[path_key(path)]['id'] in written for path in tests):
                    items.append(_item('test_code_unchanged', nodeId=node_id, key=node['key'], tests=tests))
            node_runs = sorted((r for r in runs if node_id in r['record']['request']['nodeIds']),
                               key=lambda r: (r['record']['request']['finishedAt'], r['record']['recordedAt'], r['record']['id']))
            if tests and not node_runs:
                items.append(_item('no_test_run', nodeId=node_id, key=node['key']))
            elif node_runs:
                latest = node_runs[-1]
                if latest['record']['outcome'] != 'passed':
                    items.append(_item('failing_test_run', nodeId=node_id, key=node['key'],
                                       runId=latest['record']['id'], outcome=latest['record']['outcome']))
                if latest['freshness'] != 'current':
                    items.append(_item('stale_test_run', nodeId=node_id, key=node['key'], runId=latest['record']['id']))
            nodes[-1]['testRuns'] = [r['record']['id'] for r in node_runs]

    option = project_option(project_arg)
    candidates, counts = [], {'candidates': len(scoped), 'files': 0, 'changed': 0, 'reviewed': 0, 'missing': 0}
    for node, cause, route in scoped:
        review = _review_summary(reviews[node['id']])
        by_artifact, bound, conditioned = {}, [], set()
        for artifact, b in coverage[node['id']]['bound']:
            by_artifact.setdefault(artifact['id'], set()).add(b['relation'])
        for artifact_id, relations in by_artifact.items():
            artifact, relations = query.artifacts[artifact_id], sorted(relations)
            if 'condition' in artifact:  # a dead or stale file is a known gap, as for changed Nodes
                conditioned.add((artifact['path'], artifact['condition']['state']))
            else:
                bound.append((artifact, relations))
        source = ({'nodeId': cause, 'key': touched[cause]['key'], 'layer': touched[cause]['layer']}
                  if cause is not None else None)
        entry = {'nodeId': node['id'], 'key': node['key'], 'layer': node['layer'], 'cause': source, 'edgePath': route,
                 'review': review, 'files': []}
        out = _review_file(node['id'], reviews[node['id']])
        commands = [f'inspan impact-review prepare {change_set_id} {node["id"]} --out {out}{option}',
                    f'inspan impact-review record {out}{option}']
        for artifact, relations in sorted(bound, key=lambda pair: (pair[0]['path'], pair[0]['id'])):
            state = ('changed' if path_key(artifact['path']) in changed_paths else
                     'reviewed' if review['accepted'] else 'missing')
            entry['files'].append({'artifactId': artifact['id'], 'path': artifact['path'], 'relations': relations,
                                   'state': state})
            counts['files'] += 1
            counts[state] += 1
            if state == 'missing':
                items.append(_item('unaddressed_impact', path=artifact['path'], artifactId=artifact['id'],
                                   relations=relations, nodeId=node['id'], key=node['key'], layer=node['layer'],
                                   cause=source, edgePath=route, review=review, next=commands))
        if conditioned:
            entry['conditioned'] = [{'path': path, 'state': state} for path, state in sorted(conditioned)]
        candidates.append(entry)

    # Rule checks (content.checks): hits introduced in the changed registered files, read once per scope.
    if 'ruleViolations' not in scope:
        from .rule_check import changed_violations  # late: rule_check imports drift, which this module imports
        scope['ruleViolations'] = changed_violations(root, query, changed_artifacts, scope['origin'])
    items += [{**_item('rule_violation', **found), 'severity': found['severity']} for found in scope['ruleViolations']]
    advisory_kinds = {'node_without_code', 'spec_without_test_code', 'implementation_gap', 'no_test_run',
                      'failing_test_run', 'stale_test_run', 'test_code_unchanged'}
    for item in items:
        if item['kind'] in advisory_kinds and standing(query.nodes.get(item.get('nodeId'), {})) == 'estimate':
            item.update(standing='estimate', advisory=True)
            if item['severity'] == 'error':
                item.update(severity='warning', ruleSeverity='error')
    if scope['findings'] == 'warn':
        for item in items:
            if item['severity'] == 'error':
                item.update(severity='warning', ruleSeverity='error')
    errors = sum(item['severity'] == 'error' for item in items)
    stale = [item['artifactId'] for item in items if item['kind'] == 'stale_observation'
             and item['state'] in ('changed', 'unobserved')]
    plain = [aid for aid in stale if aid not in unedited]
    design_only = [aid for aid in stale if aid in unedited]
    next_steps = [f'inspan artifact-observation record {" ".join(plain)}{option}'] if plain else []
    # Unedited bytes under a changed design: the record names what was inspected (or cites a review instead).
    # In loop mode (config approval.deferReview, or a decider Core does not count) a stated reason is refused: an
    # impact review. Under AI decision mode (Core counts the AI decider) the AI records its decision (--ai).
    words = (shlex.join(AI_DECISION_WORDS) if design_only and ai_decides(root) else
             f'--impact-review {shlex.quote(IMPACT_REVIEW_PLACEHOLDER)}' if loop_mode(query.config) else
             f'--reason {shlex.quote(REASON_PLACEHOLDER)}')
    next_steps += ([f'inspan artifact-observation record {" ".join(design_only)} {words}{option}']
                   if design_only else [])
    return {
        'kind': 'implementation_check', 'changeSetId': change_set_id,
        'status': 'incomplete' if errors else 'complete',
        'scope': {**scope['origin'], 'changedFiles': files, 'ignoredFiles': scope['ignored'], 'layers': layers,
                  'ignore': scope['patterns'], 'findings': scope['findings'],
                  **({'managed': {**scope['managed'], 'source': scope['managedFiles']['source'],
                                  'files': scope['managedFiles']['files'],
                                  'unregistered': len(scope['managedFiles']['unregistered']),
                                  'unbound': len(scope['managedFiles']['unbound'])}}
                     if scope['managed'] is not None else {})},
        'nodes': nodes,
        **({'annotationOnly': [{'nodeId': node_id, 'key': query.nodes[node_id]['key'],
                                'layer': query.nodes[node_id]['layer']} for node_id in annotated]}
           if annotated else {}),
        'impactScope': {'status': 'checked' if design else 'not_applicable',
                        'designNodes': [{'nodeId': nid, 'key': design[nid]['key'], 'layer': design[nid]['layer']}
                                        for nid in sorted(design)],
                        'candidates': candidates, 'counts': counts},
        'items': items,
        'summary': {'errors': errors, 'warnings': len(items) - errors, 'changedFiles': len(files),
                    'changedNodes': len(changed_nodes)},
        'testRuns': {'status': 'checked', 'records': len(runs), 'attestation': 'session_reported'},
        'units': {**summarize_units(unit_checks), 'scope': 'changed_files',
                  'files': [{key: c[key] for key in ('artifactId', 'path', 'scan', 'units', 'candidates', 'moreCandidates')}
                            for c in unit_checks]},
        **({'thirdParty': third_party_summary(third_party)} if third_party else {}),
        'authority': 'handoff_condition',
        'note': 'Completes the implementation handoff only; it never blocks Apply or Git links and never runs tests.',
        **({'next': next_steps} if next_steps else {}),
    }


# --- the binding draft (`implementation-check --suggest-out`) -----------------------------------------------

def _named_assets(app, query, scope, paths):
    """`finish --bind PATH=REL:KEY`: {path key: path} of the named files that are no code (`drift.code_role`) but an
    `asset` (a locale dictionary, an image): the caller binds each with an explicit relation, so the draft registers
    it with no unit scan and no binding of its own. A code file is left to the usual draft and a registered file to
    the caller (it only gets bindings, whatever its role); neither is returned. A file left out of the check, as `_named_files` reads it (implementation.ignore, a hidden path, a third-party
    folder, outside managed.roots), one with nothing to bind, and any other role (generated, config, doc, hidden,
    third-party) are refused (ValueError)."""
    by_path, suffixes, managed = scope['byPath'], scope['suffixes'], scope['managed']
    settings = query.config.get('implementation', {})
    opened = opened_folders(a['path'] for a in query.artifacts.values())
    kept = _managed_rule(query, managed['roots']) if managed is not None else None
    found = {}
    for value in paths:
        path = relative_file_path(value)
        if path_key(path) in by_path:
            continue  # registered: nothing to register, and binding it was never limited by its role
        role, code = code_role(path, suffixes)
        if code:
            continue
        full = app / path
        if not os.path.lexists(full):
            raise ValueError(f'--bind {value}: no such file in the application')
        if kept is not None:
            left_out = not kept(path) or hidden_path(path, opened)
        else:
            left_out = (_ignored(path, scope['patterns'], by_path, 'ignore' not in settings, opened)
                        or _third_party(path))
        if left_out:
            raise ValueError(f'--bind {value}: the check leaves this file out (implementation.ignore, a hidden path, '
                             'a third-party folder or, in a managed project, a path outside '
                             'implementation.managed.roots)')
        if role != 'asset':
            raise ValueError(f'--bind {value}: not a code or asset file (role {role}): a draft registers source and '
                             'test files, and an asset file named with REL:KEY')
        if not (linkable_file(app, path) if managed is not None else full.is_file() and not full.is_symlink()):
            raise ValueError(f'--bind {value}: nothing to bind (a symlink, an empty file or not a regular file)')
        found[path_key(path)] = path
    return found


def _named_files(app, query, scope, files, flag='--file'):
    """`--file`: {path key: path} of the files a binding draft is kept to, each application-relative. The caller
    names them as written for the ChangeSet, so each must be a file the draft can take: on disk, not left out of
    the check (`implementation.ignore`, managed data, an unregistered hidden path, a third-party folder; in a
    managed project also a file outside `managed.roots`), code (`drift.code_role`) and with something to bind
    (`linkable_file` in a managed project; a regular file that is no symlink elsewhere). An unregistered file of
    a managed project must also be one the check lists (`managed_files`: Git does not ignore it). The first file
    that is not is refused (ValueError naming `flag`; INVALID_FILE_PATH for a path that is not a portable relative
    one)."""
    by_path, suffixes, managed = scope['byPath'], scope['suffixes'], scope['managed']
    settings = query.config.get('implementation', {})
    opened = opened_folders(a['path'] for a in query.artifacts.values())
    kept = _managed_rule(query, managed['roots']) if managed is not None else None
    listed = {path_key(path) for path in scope['files']}
    listed |= {path_key(item['path']) for item in (scope['managedFiles'] or {}).get('unregistered', ())}
    found = {}
    for value in files:
        path = relative_file_path(value)
        artifact = by_path.get(path_key(path))
        path = artifact['path'] if artifact is not None else path
        full = app / path
        if not os.path.lexists(full):
            raise ValueError(f'{flag} {value}: no such file in the application')
        if kept is not None:
            left_out = not kept(path) or (artifact is None and hidden_path(path, opened))
        else:
            left_out = (_ignored(path, scope['patterns'], by_path, 'ignore' not in settings, opened)
                        or (artifact is None and _third_party(path)))
        if left_out:
            raise ValueError(f'{flag} {value}: the check leaves this file out (implementation.ignore, a hidden path, a '
                             'third-party folder or, in a managed project, a path outside implementation.managed.roots)')
        role, code = code_role(path, suffixes)
        if not code:
            raise ValueError(f'{flag} {value}: not a code file (role {role}): a draft registers source and test '
                             'files, and assets whose extension a registered Artifact has')
        if not (linkable_file(app, path) if managed is not None else full.is_file() and not full.is_symlink()):
            raise ValueError(f'{flag} {value}: nothing to bind (a symlink, an empty file or not a regular file)')
        if managed is not None and artifact is None and path_key(path) not in listed:
            raise ValueError(f'{flag} {value}: not among the code files the check lists under '
                             'implementation.managed.roots (Git ignores it, or it lies in a generated or hidden folder)')
        found[path_key(path)] = path
    return found


def binding_draft(root, snapshot, query, scope, change_set_id, report, files=None, name=None, assets=None):
    """The draft Proposal that links the code written for one committed ChangeSet, and what it leaves open:
    {proposal, operations, createArtifact, updateArtifact, bindings, candidates}. Read only; `scope` is the
    check's `changed_scope` and `report` its report of this ChangeSet (`check_change`): its `nodes` are the
    changed Nodes in an implementation layer.

    Every operation (but those of `registeredUnchanged`, below) is `basis: authored` with `forChangeSet`: the host
    AI wrote the file for this ChangeSet. A
    file's relation follows its role (`drift.code_role`): `verifies` for a test file, `implements` for any other
    code. Its candidate Nodes are the changed Nodes that relation can name (any for `implements`, the L6 ones
    for `verifies`) that are not deprecated and are in the scope the Compiler accepts
    (`artifact_observation.authored_scope`: none once the ChangeSet is reverted). Only a file the draft
    registers is given a binding, a confirmed file-level one when there is exactly one candidate. A registered
    file is never bound here, changed or not: nothing says its bytes were written for this ChangeSet, and a
    binding drafted from it would settle a Node's missing code with no code written. It is listed in
    `candidates` ({path, relation, nodes} with its `operation`, or its `artifactId` when no operation binds it;
    each Node as {nodeId, key, layer, title, summary}) for the reviewer to bind. Drafted, by path:
    - `create_artifact` for every unregistered code file the check saw (a changed one, or in a managed project
      one under `managed.roots`) that is on disk and in no third-party folder (`_third_party`: with or without
      `implementation.managed`, installed code is never drafted as written for a Node), declaring the unit
      candidates of the source scan (`unit_scan.check_artifact_units`) without binding them; with several
      candidate Nodes, or none, its `bindings` stay empty and it is listed;
    - `update_artifact` confirming the suggested `implements`, `follows` and `verifies` bindings that name a
      changed Node, in a changed file or in a managed project in any file of `managed.roots`: the binding
      already names the Node, the draft adds none. Its `reason` names the file.
    Listed only, by path: a registered code file that has no binding at all (a changed file, or in a managed
    project any file of `managed.roots`, as `managed_listing` keeps one: the check's `unbound_file`), and a
    changed registered code file bound only to Nodes outside this ChangeSet (the files `out_of_scope_change`
    names) when a candidate Node exists.
    A file with a `condition` (dead, stale) is never drafted or listed, and in a managed project neither is one
    that is not `linkable_file` (a symlink, an empty file).

    The draft reads the disk, not who wrote a file. So in a managed project, while a Node outside this ChangeSet
    still owes code (`code_debts`: another ChangeSet's work, or a Node no ChangeSet changed), an unregistered
    file may be that Node's: the single candidate is not filled in either. Nor is it while a newer completed
    ChangeSet changed a Node still live in an implementation layer (`latest_implementation_change`), whether or
    not that work still owes code: a file added to it later would settle this ChangeSet's Node. The files are
    registered with empty `bindings` and listed, and `warning` names the other ChangeSets and Nodes and the way
    out (a ChangeSet applied after the newest such one changed no Node of those layers itself: the warning says
    so and names that older ChangeSet). `files`
    (`--file`, `_named_files`) is that way: the caller names the files written for this ChangeSet, the draft
    holds only them (creates, confirmations and `candidates`; a named registered file bound only to other Nodes
    is listed like a changed one) and the single candidate is filled in whatever else owes code. `assets`
    (`finish --bind PATH=REL:KEY` paths, `_named_assets`) adds the asset files among them to whatever the draft
    holds, without switching it to `files`: an unregistered one gets a `create_artifact` with no units and empty
    `bindings`, which the caller fills; it is never listed in `candidates`. An unregistered code file among them
    that the draft would not take (no commit of the work changed it, such as a test another session wrote) is
    added as `--file` names one (`_named_files`, refused the same way), again without switching the draft to
    `files`, and listed in `registeredUnchanged`: nothing shows this work wrote it, so its `create_artifact` has
    basis `source_explicit` and no `forChangeSet` (registered as found), and the bindings the caller fills are
    confirmed bindings Balanced reviews (the person, or the AI decision under AI decision mode, approves them).

    `proposal` is None when nothing is drafted, and `note` then says why and what to do next (`_nothing_drafted`);
    its ID is derived from the operations, so the draft made after one was applied is a new Proposal, and from
    `name` (the file it is written to) when given, so two sessions that draft the same state into their own
    files do not submit one proposalId."""
    app, suffixes, by_path, managed = root.parent, scope['suffixes'], scope['byPath'], scope['managed']
    allowed = authored_scope(root, snapshot, query, change_set_id)[1]
    elsewhere = {item['artifactId'] for item in report['items'] if item['kind'] == 'out_of_scope_change'}
    found = [node for node in report['nodes'] if node['nodeId'] in allowed
             and query.nodes[node['nodeId']]['lifecycle'] != 'deprecated']
    changed_nodes = {node['nodeId'] for node in found}
    by_relation = {'implements': found, 'verifies': [node for node in found if node['layer'] == SPEC_LAYER]}
    taken = _named_assets(app, query, scope, assets) if assets else {}
    named = None if files is None else _named_files(app, query, scope, [
        value for value in files if path_key(relative_file_path(value)) not in taken])
    # A managed project, no file named: the Nodes outside this ChangeSet that still owe code, and the newest
    # completed ChangeSet that changed an implementation-layer Node when it is not this one (`newer`; `older`: it
    # was applied before this one, which then changed no Node still live in an implementation layer).
    others, owing, newer, older = [], [], None, False
    if managed is not None and named is None:
        own = design_targets(decode_json(snapshot[f'changes/{change_set_id}.json'])['operations'], query)
        records = completed_changes(root, snapshot)
        latest = latest_implementation_change(root, snapshot, query, records)
        newer = latest if latest != change_set_id else None
        order = [record['id'] for record in records]  # newest first
        older = newer is not None and change_set_id in order and order.index(change_set_id) < order.index(newer)
        debts = code_debts(query, managed, records)
        others = [node for node in debts['nodes'] if node['nodeId'] not in own]
        owing = [{**entry, 'nodes': nodes} for entry in debts['changeSets']
                 if (nodes := [node for node in entry['nodes'] if node['nodeId'] not in own])]

    def on_disk(path):  # a managed project: with something to bind too, as the check and coverage read it
        if managed is not None:
            return linkable_file(app, path)
        return (app / path).is_file() and not (app / path).is_symlink()

    def wanted_by(role):
        """(relation, candidate Nodes) of a file of this role."""
        relation = 'verifies' if role == 'test' else 'implements'
        return relation, by_relation[relation]

    def open_item(path, relation, wanted, **where):
        return {'path': path, **where, 'relation': relation,
                'nodes': [{**{key: node[key] for key in ('nodeId', 'key', 'layer')},
                           'title': query.nodes[node['nodeId']]['title'],
                           'summary': query.nodes[node['nodeId']].get('summary')} for node in wanted]}

    operations, candidates, bound = [], [], 0
    if named is not None:
        new = {key: path for key, path in named.items() if key not in by_path}
    else:
        new = {path_key(path): path for path in scope['files'] if path_key(path) not in by_path}
        new.update({path_key(item['path']): item['path']
                    for item in (scope['managedFiles'] or {}).get('unregistered', ())})
    new.update({key: path for key, path in taken.items() if key not in by_path})
    unchanged = {}
    if assets and named is None:
        # Code files --bind names that the draft does not take (unchanged by the work's commits): named like --file,
        # but nothing shows this work wrote them, so they are registered as found (basis source_explicit, no
        # forChangeSet) and Balanced reviews the bindings the caller gives them.
        found_unchanged = [value for value in assets if path_key(relative_file_path(value)) not in by_path
                           and path_key(relative_file_path(value)) not in new
                           and code_role(relative_file_path(value), suffixes)[1]]
        unchanged = _named_files(app, query, scope, found_unchanged, flag='--bind') if found_unchanged else {}
        new.update(unchanged)
    for path in sorted(new.values()):
        role, code = code_role(path, suffixes)
        if path_key(path) in taken:  # an asset the caller binds: registered with no unit scan and no binding
            number = len(operations) + 1
            operations.append({'opId': f'op_bind_{number:03d}', 'action': 'create_artifact', 'basis': 'authored',
                               'forChangeSet': change_set_id,
                               'reason': f'implementation-check: asset file written for {change_set_id}',
                               'tempId': f'tmp:bind_{number:03d}', 'artifact': {'path': path, 'bindings': []}})
            continue
        if not code or _third_party(path) or not on_disk(path):
            continue
        number = len(operations) + 1
        relation, wanted = wanted_by(role)
        # A confirmed binding only when exactly one Node can be meant, and no other work can be meant: no Node
        # outside the ChangeSet owes code and no newer ChangeSet changed an implementation-layer Node.
        verb = 'verify' if relation == 'verifies' else 'implement'
        binding = ({'nodeId': wanted[0]['nodeId'], 'relation': relation, 'status': 'confirmed',
                    'reason': f"Written to {verb} {wanted[0]['key']} ({change_set_id})"}
                   if len(wanted) == 1 and not others and newer is None else None)
        names = dict.fromkeys((unit['kind'], unit['name'])
                              for unit in check_artifact_units(app, {'id': None, 'path': path})['candidates'])
        units = [{'tempId': f'tmp:unit_{number:03d}_{i:03d}', 'kind': kind, 'name': name}
                 for i, (kind, name) in enumerate(names, 1)]
        found_here = path_key(path) in unchanged
        operations.append({'opId': f'op_bind_{number:03d}', 'action': 'create_artifact',
                           **({'basis': 'source_explicit',
                               'reason': f'implementation-check: code file named by --bind for {change_set_id}, '
                                         'unchanged by its commits (registered as found; its bindings are reviewed)'}
                              if found_here else
                              {'basis': 'authored', 'forChangeSet': change_set_id,
                               'reason': f'implementation-check: code file written for {change_set_id}'}),
                           'tempId': f'tmp:bind_{number:03d}',
                           'artifact': {'path': path, **({'units': units} if units else {}),
                                        'bindings': [binding] if binding else []}})
        bound += binding is not None
        if binding is None:
            candidates.append(open_item(path, relation, wanted, operation=operations[-1]['opId']))
    creates = len(operations)
    changed = {artifact['id'] for artifact in scope['changedArtifacts']}
    kept = _managed_rule(query, managed['roots']) if managed is not None else None
    for artifact in sorted(query.artifacts.values(), key=lambda a: (a['path'], a['id'])):
        path = artifact['path']
        if named is not None and path_key(path) not in named:
            continue
        role, code = code_role(path, suffixes)
        in_view = named is not None or artifact['id'] in changed or (kept is not None and kept(path))
        if not in_view or 'condition' in artifact or not code or not on_disk(path):
            continue
        changes = [{'op': 'replace', 'path': f'/bindings/{index}/status', 'value': 'confirmed'}
                   for index, item in enumerate(artifact['bindings']) if item['nodeId'] in changed_nodes
                   and item['status'] == 'suggested' and item['relation'] in CONFIRMABLE]
        relation, wanted = wanted_by(role)
        # No binding at all, or (a changed or named file) none that names a Node of this ChangeSet: the reviewer
        # binds it.
        apart = artifact['id'] in elsewhere or (
            named is not None and not any(item['nodeId'] in changed_nodes for item in artifact['bindings']))
        if not artifact['bindings'] or (apart and wanted):
            candidates.append(open_item(path, relation, wanted, artifactId=artifact['id']))
        if changes:
            operations.append({'opId': f'op_bind_{len(operations) + 1:03d}', 'action': 'update_artifact',
                               'basis': 'authored', 'forChangeSet': change_set_id,
                               'reason': f'implementation-check: suggested bindings of {path} confirmed for '
                                         f'{change_set_id}',
                               'artifactId': artifact['id'], 'expectedRevision': artifact['revision'],
                               'changes': changes})
            bound += len(changes)
    proposal = None
    if operations:
        proposal = proposal_draft(
            f"prop_bind_{document_hash([change_set_id, operations, *([name] if name else [])])[:12]}",
            f'Register and bind the code written for {change_set_id}, as implementation-check drafted it. Review every '
            'binding before submitting: bind each file left without one to the Node it was written for, and drop a '
            'file or unit that is not this work.', operations)
    warning = None
    if (others or newer) and creates:
        reasons = []
        if others:
            reasons.append(f"{len(others)} Node{'s' if len(others) != 1 else ''} outside this ChangeSet still "
                           f"owe{'s' if len(others) == 1 else ''} code: "
                           + owing_text(owing, [node for node in others if node['changeSetId'] is None]))
        if newer and all(entry['changeSetId'] != newer for entry in owing):
            reasons.append(f'this ChangeSet changed no Node still live in an implementation layer, and an older one '
                           f'did: {newer}' if older else
                           f'a newer ChangeSet changed implementation-layer Nodes: {newer}')
        warning = ('; '.join(reasons)[:1].upper() + '; '.join(reasons)[1:]
                   + '. This draft registers every unregistered code file on disk, and some may be their code, so no '
                     'binding is filled in: `candidates` lists each file with the Nodes of this ChangeSet. Name the '
                     'files written for this ChangeSet with --file PATH (repeatable) to draft only those, bound '
                     'where one Node can be meant; or bind each file yourself and drop the files of other work '
                     'before you submit the draft.')
    return {'proposal': proposal, 'operations': len(operations), 'createArtifact': creates,
            'updateArtifact': len(operations) - creates, 'bindings': bound, 'candidates': candidates,
            **({'assets': sorted(taken.values())} if taken else {}),
            **({'registeredUnchanged': sorted(unchanged.values())} if unchanged else {}),
            **({'warning': warning} if warning else {}),
            **({'note': _nothing_drafted(scope, report, candidates, named is not None)} if proposal is None else {})}


def _nothing_drafted(scope, report, candidates, named=False):
    """Why a binding draft has no operation, and what to do next: the `note` of an empty `suggestedProposal`.
    `named`: the draft was kept to the files `--file` named. Every one of them is then registered already (an
    unregistered one is always drafted), so the note does not say to write the code and run the command again:
    the same run would say the same."""
    owed = list(dict.fromkeys(item['key'] for item in report['items']
                              if item['kind'] in ('node_without_code', 'spec_without_test_code')))
    note = ('No draft was written: none of the files --file names is unregistered or holds a suggested binding to '
            'confirm.' if named else
            'No draft was written: the check found no unregistered code file and no suggested binding to confirm.')
    lacks = f" {', '.join(owed)} still lack{'s' if len(owed) == 1 else ''} confirmed code or test code"
    if owed and named:
        note += f'{lacks}, and every file named is registered already.'
        if not candidates:
            note += ' Name the file that holds that code with --file, or write it first.'
    elif owed:
        note += f'{lacks}: write it first, then run this command again.'
        source = scope['origin']['source']
        if source == 'filesystem' and not candidates:
            note += (' Without Git no changed file is known: when the code is in a file that is already registered, '
                     'name it with --changed-file PATH so `candidates` lists it.')
        elif source == 'git' and not candidates:
            note += (' When the code is already committed, the checked range does not show it as changed: pass '
                     '--base COMMIT (the commit before the code) or --changed-file PATH so the check sees it.')
    else:
        note += ' No Node of this ChangeSet lacks confirmed code or test code.'
    if candidates:
        note += (' The files in `candidates` are registered, and no draft binds a registered file: bind one that '
                 'was written for a Node with an update_artifact Proposal.')
    return note


def binding_next(out, change_set_id, *, base=None, changed_files=None, project_arg=None):
    """The commands that follow a written binding draft, once it is reviewed: submit it and observe the files it
    registers or changes (`submit_command`: a registered file needs a current observation to pass the check), then
    run the same check again."""
    option = project_option(project_arg)
    tail = (['--base', base] if base is not None else
            [arg for path in changed_files or () for arg in ('--changed-file', path)])
    return [submit_command(out, project_arg),
            shlex.join(['inspan', 'implementation-check', change_set_id, *tail]) + option]


def submit_command(draft, project_arg=None):
    """The one printed command that submits a reviewed draft: `inspan change <draft> --observe --wait N`. `--wait`
    (SUBMIT_WAIT seconds) retries a store another session holds instead of failing at once with STORE_BUSY, as
    `change` does without it."""
    return (shlex.join(['inspan', 'change', str(draft), '--observe', '--wait', str(SUBMIT_WAIT)])
            + project_option(project_arg))


DRAFT_FOLDER = 'design'  # the agents' working folder: `implementation.ignore` leaves it out by default


def committed_count(root):
    """The number of committed ChangeSets, the round `binding_draft_path` names (read once by a caller that names
    many drafts in one state). The caller holds the read gate on `root`; the index cache is not written."""
    return sum(entry.get('status') == 'committed' for entry in transaction_index(root, write=False).values())


def binding_draft_path(root, change_set_id=None, file=None, committed=None):
    """The new file every printed command writes a draft to (`--suggest-out`), as an absolute path: the one place
    that names it. `<app>/design/bind-<chg8>-<n>.proposal.json` for the binding draft of a ChangeSet (`chg8`: the
    first 8 characters of its ID after `chg_`), `<app>/design/register-<n>.proposal.json` for a drift draft that
    only registers files (no ChangeSet). `file` (a code file's path) names the binding draft of a command whose
    ChangeSet is left open (CHANGE_PLACEHOLDER): `<app>/design/bind-<stem>-<n>.proposal.json`, `stem` the file's
    name without its extension in letters, digits, `_` and `-`, so the name holds no placeholder and the command
    needs one edit. `n` is the number of committed ChangeSets: submitting a draft commits
    one, so the next round names a new file and never meets the draft, plan or prepared file of the round before
    (`inspan change` writes `<name>.plan.json` and `<name>.prepared.json` beside the draft). A draft that was
    written and not submitted keeps the name, and `--suggest-out` refuses it. The name is the same for every
    session in one state: sessions that work in parallel each pass a name of their own (docs/code-linking.md).
    The caller holds the read gate on `root`; the transaction index is read without writing its cache. `committed`
    is `committed_count(root)` when the caller already has it."""
    if committed is None:
        committed = committed_count(root)
    if file is not None:
        stem = re.sub(r'[^A-Za-z0-9_-]+', '-', PurePosixPath(file).stem).strip('-')[:32] or 'file'
        name = f'bind-{stem}-{committed}'
    else:
        name = f"bind-{change_set_id.removeprefix('chg_')[:8]}-{committed}" if change_set_id else f'register-{committed}'
    return Path(root).parent / DRAFT_FOLDER / f'{name}.proposal.json'


def binding_draft_arg(root, change_set_id=None, project_arg=None, cwd=None, file=None, committed=None):
    """`binding_draft_path` as a printed command names it where the current folder is not known (open-items, the
    edit hook): `design/<name>` from the application folder, or below the application `--project` named
    (`project_arg`, the folder or its `.inspan`), so the command runs from where the report was asked for.
    `cwd` is the folder the command will run in when the caller knows it and prints no `--project` (the CLI's
    current folder, the session folder of the edit hook): from a folder below the application `design/<name>`
    would name another folder, so the path is then absolute, as `change` prints it there."""
    path = binding_draft_path(root, change_set_id, file, committed)
    if project_arg is None:
        if cwd is not None and Path(cwd).resolve() != path.parent.parent:
            return str(path)
        return f'{DRAFT_FOLDER}/{path.name}'
    app = Path(project_arg)
    return str((app.parent if app.name == root.name else app) / DRAFT_FOLDER / path.name)


def registration_draft(project):
    """`binding_draft_path` of the drift draft that registers a managed project's files, for a caller that holds
    no gate (the hint of `inspan drift`); None when the project is not managed (`is_managed`: nothing else is
    read then) or the store cannot be read now (the report already stands: its hint keeps the plain name)."""
    if not is_managed(Path(project)):
        return None
    try:
        with project_access(project, mode='read') as root:
            return binding_draft_path(root)
    except (ValueError, OSError):
        return None


def is_managed(root):
    """Whether Config `implementation.managed` is set, from config.json alone: the question a command asks
    before it reads the whole store for a managed project's own work."""
    try:
        config = decode_json(safe_path(root, 'config.json').read_bytes())
        return config['implementation']['managed'] is not None
    except (OSError, ValueError, KeyError, TypeError):
        return False


def managed_code_unread(root, path):
    """Whether an application-relative file is code a managed project registers and binds, from config.json and
    the file alone (`managed_code` of a model with no Artifact; `linkable_file`): what the edit hook asks when
    it cannot read the store (no runtime lock file yet, a busy gate). No gate is taken and nothing else is read,
    so a registered file is judged as an unregistered one. False for a project that is not managed, a config
    that cannot be read and a file that is no such code."""
    try:
        config = decode_json(safe_path(root, 'config.json').read_bytes())
        managed = managed_settings(config)
        return managed is not None and managed_code(SimpleNamespace(config=config, artifacts={}), managed, path,
                                                    Path(root).parent) is not None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def model_tracked(layout):
    """Whether Git tracks the project's config.json in the worktree of `layout` (`git_read.repository_layout`):
    its `.inspan` is then a checked-out copy, as each worktree of the repository has one. A `.inspan` made in the
    worktree and never committed is the only one. False when Git cannot be read."""
    try:
        listed = git_read(layout['repo'], 'ls-files', '-z', '--full-name', '--',
                          f"{layout['projectPath']}/config.json").stdout
    except GitError:
        return False
    return bool(listed.strip(b'\0'))


def linked_worktree(root):
    """The root of the Git worktree that holds the project when that is a linked worktree (`git worktree add`: its
    Git folder is not the repository's common one) with a checked-out copy of `.inspan` (`model_tracked`), else
    None: the main checkout, a model made in the worktree, no Git, or Git cannot be read. Such a copy lacks what
    other worktrees have not committed."""
    layout, _ = app_repository(root)
    if layout is None or layout['gitDir'] == layout['commonDir'] or not model_tracked(layout):
        return None
    return layout['repo']


def no_design_here(worktree):
    """What open-items and the edit hook say of unregistered code in a linked Git worktree (`linked_worktree`)
    whose model holds no ChangeSet that changed an implementation-layer Node: the likely cause, in one sentence."""
    return (f'This application is in the Git worktree {worktree} and its copy of .inspan holds no ChangeSet that '
            'changed an implementation-layer Node: the design change this code was written for is most likely not '
            f'committed or merged here ({OTHER_CHECKOUT}).')


def design_copy_here(worktree, option=''):
    """What open-items and the edit hook say of unlinked code in a linked Git worktree (`linked_worktree`) whose
    model does hold a ChangeSet that changed an implementation-layer Node, in one sentence: the ChangeSet a printed
    command picks is one of this copy, and the design change the code was written for may not be in it (`option`:
    the ` --project <app>` of the commands around it)."""
    return (f'This application is in the Git worktree {worktree}, which has its own checked-out copy of .inspan: a '
            'design change that is not committed on its branch is not in this copy. Link code here only when the '
            f'ChangeSet named in your task is in this copy (`inspan log{option}` lists them); otherwise write code '
            'only and link it after the merge, in the main checkout.')


def unknown_change(change_set_id):
    """What `inspan implementation-check` adds to UNKNOWN_CHANGESET in a managed project: the placeholder of a
    printed command that was not replaced, else the likely cause (`artifact_observation.OTHER_CHECKOUT`)."""
    if change_set_id == CHANGE_PLACEHOLDER:
        return (f'replace {CHANGE_PLACEHOLDER} with the ChangeSet the file was written for (`inspan open-items` lists '
                'the ChangeSets that still owe code)')
    return OTHER_CHECKOUT


def changes_code(project, change_set_id):
    """Whether a just-applied ChangeSet of a managed project changed a live Node of an implementation layer and
    `managed.lifecycles` that is built in code (`node_coverage` expects implements), whether or not its code is linked
    yet: its code is then written or edited, observed and tested again (`inspan finish`)."""
    with project_access(project, mode='read') as root:
        if not is_managed(root):
            return False
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        record, managed = snapshot.get(f'changes/{change_set_id}.json'), managed_settings(query.config)
        if managed is None or record is None:
            return False
        layers = query.config.get('implementation', {}).get('layers', DEFAULT_LAYERS)
        coverage = node_coverage(query, layers, managed['lifecycles'], confirmed_only=True, built_only=True)
        changed = design_targets(decode_json(record)['operations'], query)
        return any(found['expects']['implements'] for node_id, found in coverage.items() if node_id in changed)


def binding_loop(project, change_set_id, project_arg=None, shown=None):
    """The commands that link the code of a just-applied ChangeSet in a managed project, in order: draft the
    registrations and bindings into a new file (`binding_draft_path`) once the code is written, then
    `binding_next` (submit the reviewed draft, check again). The step-by-step form of what `inspan finish` does;
    `change` and `apply` print `inspan finish <chg>` instead (cli.apply.linking_next).
    `shown` turns the draft's absolute path into the text of the command (the CLI: relative to the current
    folder); None names it as `binding_draft_arg` does.

    [] when the project is not managed (`is_managed`: the store is then not read at all), or the ChangeSet has
    nothing to bind: it changed no live Node of an implementation layer and `managed.lifecycles` that still lacks
    confirmed code or, for an L6 Node, confirmed test code (`node_coverage`, as open-items `coverage` judges it)."""
    with project_access(project, mode='read') as root:
        if not is_managed(root):
            return []
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        record, managed = snapshot.get(f'changes/{change_set_id}.json'), managed_settings(query.config)
        if managed is None or record is None:
            return []
        layers = query.config.get('implementation', {}).get('layers', DEFAULT_LAYERS)
        coverage = node_coverage(query, layers, managed['lifecycles'], confirmed_only=True, built_only=True)
        changed = design_targets(decode_json(record)['operations'], query)
        if not any(found['expects']['implements'] and (not found['code'] or 'verifies' in found['missing'])
                   for node_id, found in coverage.items() if node_id in changed):
            return []
        out = (binding_draft_arg(root, change_set_id, project_arg) if shown is None else
               shown(binding_draft_path(root, change_set_id)))
    return [shlex.join(['inspan', 'implementation-check', change_set_id, '--suggest-out', str(out)])
            + project_option(project_arg), *binding_next(out, change_set_id, project_arg=project_arg)]


# --- one Node's recorded checks (the GUI detail's two badges) -----------------------------------------------

CODE_GAPS = ('no_code', 'suggested_code', 'stale_observation', 'no_test', 'test_failed', 'test_stale')  # in this order


def node_verification(root, query, node_id):
    """What the records say of one Node, inside the caller's read gate on a checked model. Read only.

    `content`: the semantic result of the newest impact review of this Node that reports one (`passed` or
    `failed`), for the Node as it is now (its revision and hash: `reviewed` or `failed`), or for an earlier
    Node (`outdated`); `none` without one. `implementation`, for a Node of a Config `implementation.layers`
    layer (else `not_expected`): `confirmed` when a confirmed implements binding exists, every file so bound
    has a current latest observation, and the Node's latest recorded test run passed and is current; else the
    first of `gaps` (CODE_GAPS order). A dead or stale file (Artifact `condition`) is not code (`binding_counts`).
    Each part is `unavailable` with the error when its records cannot be read. Results are what sessions
    reported (impact reviews, test runs); Core verified neither.
    """
    node = query.nodes[node_id]
    try:
        content = _content_review(node, node_reviews(root, node_id))
    except (ValueError, OSError) as exc:  # a broken record (bad JSON, failed checks) is unreadable, not a failed detail
        content = {'state': 'unavailable', 'error': _read_error(exc)}
    settings = query.config.get('implementation', {})
    if node['layer'] not in settings.get('layers', DEFAULT_LAYERS):
        implementation = {'state': 'not_expected', 'gaps': []}
    else:
        try:
            implementation = _code_status(root, query, node_id)
        except (ValueError, OSError) as exc:  # ArtifactObservationError, TestRunError, bad JSON, …
            implementation = {'state': 'unavailable', 'error': _read_error(exc)}
    return {'content': content, 'implementation': implementation, 'authority': 'reported_only'}


def _read_error(exc):
    return exc.as_dict() if hasattr(exc, 'as_dict') else {'code': 'READ_FAILED', 'message': str(exc)}


def _content_review(node, reviews):
    reported = [r for r in reviews if r['request']['assessment']['validation']['semantic']['status'] != 'unverified']
    if not reported:
        return {'state': 'none'}
    current = (node['revision'], document_hash(node))
    now = [r for r in reported if (r['request']['basis']['nodeRevision'], r['request']['basis']['nodeHash']) == current]
    record = (now or reported)[0]
    status = record['request']['assessment']['validation']['semantic']['status']
    return {'state': ('reviewed' if status == 'passed' else 'failed') if now else 'outdated',
            'reviewId': record['id'], 'changeSetId': record['request']['changeSetId'],
            'nodeRevision': record['request']['basis']['nodeRevision'], 'recordedAt': record['recordedAt']}


def _code_status(root, query, node_id):
    statuses = {}
    for artifact in query.artifacts.values():
        for binding in artifact['bindings']:
            if (binding['nodeId'], binding['relation']) == (node_id, 'implements') and binding_counts(artifact, binding):
                statuses.setdefault(artifact['id'], set()).add(binding['status'])
    bound = sorted(aid for aid, found in statuses.items() if 'confirmed' in found)
    gaps = [] if bound else ['suggested_code' if statuses else 'no_code']
    stale = 0
    for aid in bound:
        records = observation_records(root, aid)
        stale += observation_status(root, query, aid, records[-1] if records else None)['state'] != 'current'
    if stale:
        gaps.append('stale_observation')
    runs = runs_from(root, query, node_id=node_id)['items']
    latest = runs[0] if runs else None
    if latest is None or latest['record']['outcome'] == 'no_tests':  # a run that found no tests tested nothing
        gaps.append('no_test')
    elif latest['record']['outcome'] != 'passed':
        gaps.append('test_failed')
    elif latest['freshness'] != 'current':
        gaps.append('test_stale')
    return {'state': gaps[0] if gaps else 'confirmed', 'gaps': gaps, 'files': len(bound), 'staleFiles': stale,
            'run': {'id': latest['record']['id'], 'outcome': latest['record']['outcome'],
                    'freshness': latest['freshness']} if latest else None}
