"""Claude Code PostToolUse hook: read-only Inspan feedback on the file an edit touched or the files a Bash call changed.

`inspan hook claude-post-edit` reads the hook JSON from stdin. For an Edit, Write, MultiEdit or
NotebookEdit inside an Inspan application (and for each file a Bash call changed, below) it reports, as
`additionalContext` for the agent:

- declared `test`/`symbol` units of the registered file that the text no longer contains;
- exported names or test cases the edit introduced that no unit declares (only for a file that
  already declares units);
- for a file registered without units (file-level, as `scan inventory --suggest-out` drafts it),
  the Nodes its bindings link to; a file-level registration without bindings stays quiet;
- an unregistered code file in a folder that holds registered Artifacts (Git-visible files only;
  `implementation.ignore`, hidden paths such as `.env` and non-code files such as docs and config
  excluded; silent without Git, as in drift);
- the Nodes linked to the file, with the reminder that implementation changes go through a Proposal;
- one line for each open conflict record (content.x-conflicts, conflict_record) that names a Node the file is
  bound to: the disputed path is the person's to decide, not the edit's;
- the rule check hits (content.checks of the rules whose scope holds the file, registered or not: code/rule_check)
  that the edit introduced since HEAD, at most five lines (every hit outside Git or for a file HEAD lacks). Its
  failure is silent, and it alone can make a note;
- design lag the edit made (code/design_lag.edit_vanished): an identifier the file had at HEAD that the edit removed
  (for Edit and MultiEdit, one the replaced text held), that no other live code file has and that a Node states,
  one line per term (LAG_TERMS) with the Nodes that state it. It runs after the read gate within POST_LAG_MS, is
  silent on any failure, and alone can make a note, also for a file whose declared units are all there.

A generated document (an Artifact whose description is the marker `inspan:generated view=…`, report/generated_docs)
gets one line instead of all of these (`_generated_note`) when its bytes are not ones Core wrote
(generated_docs.written_by_core: a hand edit, or the original the marker was given to): it is the rendering of a View,
a hand edit there is not design, the Nodes change by Proposal and `inspan render --doc PATH` writes it again; a hand
edit is listed under open-items `docs` until then. Bytes Core wrote (render --doc, a restore by checkout) get no
note. Only the marker and the observation records are read: nothing is rendered.

In a managed project (Config `implementation.managed`) the last two are judged from the one file alone
(`implementation_check.managed_code`: code under `managed.roots`), so the first file of a new folder gets a
note and no Git is needed (inside a Git worktree a file Git ignores still gets none): an unregistered code
file, and a registered one that no binding links to a Node (a symlink or an empty file gets neither note:
`implementation_check.linkable_file`). An unregistered file's note names the command that drafts its
registration and binding (`inspan finish <chg>`, which drafts, submits and observes it) for the newest ChangeSet
that changed an implementation-layer Node (`implementation_check.draft_change`, as open-items `coverage` picks it),
or `drift --suggest-out <draft>` when there is none yet, then `inspan change <draft> --observe --wait N`. When
another completed ChangeSet still owes code (one that is not the newest, or two or more) the note picks none: it
lists them and gives the command form that names this file (`--file`) and leaves the ChangeSet to the agent,
with a draft named after the file. Otherwise the draft is the file every other command names for this round
(`implementation_check.binding_draft_arg`: `design/…` from the application folder). The commands run from the
session folder (`cwd` of the hook input): below the application the draft is an absolute path, and outside it
(a monorepo root) each command also names the application with `--project` (`_session`).

Who edited and where changes a managed note, never whether there is one:

- A sub-agent (`agent_id` in the hook input, `_sub_agent`) gets the report form (`_report_hint`): it runs no
  inspan command, and reports the paths it wrote and the Node key or ChangeSet they were written for to the agent
  that delegated to it, with the ChangeSets and Nodes that still owe code to choose from. No draft or submit
  command is printed: a sub-agent's draft would hold the files of every other agent.
- A file in a Git worktree that is not the session's own (`_worktree`: a linked worktree, or another
  worktree of the repository than the one `CLAUDE_PROJECT_DIR` is in) and holds a checked-out copy of `.inspan`
  gets one more line (`_worktree_line`): design changes that are not committed on that branch are not in the copy,
  so the code is linked after the merge unless the ChangeSet of the task is there. A session without `agent_id`
  whose `CLAUDE_PROJECT_DIR` is in that worktree is a normal session: its linked worktree gets the one sentence
  open-items gives there. For an unregistered file while the copy holds no ChangeSet that changed an
  implementation-layer Node that is the likely cause; otherwise it is when to link in this copy (the ChangeSet
  the note picks is one of the copy, which need not be the one the file was written for).

A Bash call names no file, so the hook finds what it changed (`bash_changed`): nothing for a command whose every
part is read-only by its shape (`read_only_command`: ls, cat, grep, git status/diff/log, a test run, … with no
redirection to a file, no option that writes or runs another command, `env` judged by the command it runs, a `#`
read as a comment only where bash reads one); otherwise the files Git status lists against HEAD in the repository
of `cwd` (outside `.git` and `.inspan`, at most BASH_ENTRIES examined) that lie in an Inspan application and whose
mtime or ctime is within BASH_WINDOW seconds of now. A deleted file counts only when the command names it, a folder
that held it or a glob that matches it, and its nearest folder changed within the window. Files the command names
come first, then code files, then the newest. Each of at most BASH_FILES gets the note an Edit of it would get with
no edit text (the Write form: every undeclared candidate; every design-lag term the file had at HEAD and no other
live code has, in words that do not blame the command for it); a deleted file gets only its design-lag lines. A file
starts only while BASH_MS has as much time left as the slowest file so far took; the files not checked are counted
in the note, also when no checked file had one. No state is kept between calls, so a file another tool changed
within the window is checked again; outside Git a Bash call gets no note.

It prints nothing when nothing is relevant, never writes the model or any file, never blocks the
edit, and exits 0 on every condition: no project, a path outside it, a broken model, a busy lock,
bad input or an internal error. While the runtime lock file does not exist yet (a fresh clone or Git worktree
before any `inspan` command: taking the read gate would create it) or the gate is busy, the model is not read:
a managed project then gets one fixed line for a code file under `managed.roots`, judged from config.json and the
file alone (`_unread_note`, `implementation_check.managed_code_unread`), and any other project stays silent. Git
runs outside the read gate. It checks one file (a Bash call: up to BASH_FILES) and never runs the full drift report.
The hook process exits 0 with no output once HOOK_DEADLINE seconds pass (`run_hook`), below the host's hook timeout.
"""
from fnmatch import fnmatchcase
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import sys
import threading
import time

from ..core.apply_engine import check_documents
from ..core.artifact_model import generated_marker
from ..core.conflict_record import notice_entries
from ..code.design_lag import CODE_WORD, JournalTimes, bound_code_changed, edit_vanished, vanished
from ..code.drift import (MANAGED as MANAGED_PATHS, app_repository, application_files, code_role, folders_of, path_key,
                          project_option, registered_suffixes)
from ..core.file_fingerprint import relative_file_path
from ..code.git_read import GitError, git_read, repository_layout
from ..code.implementation_check import (CHANGE_PLACEHOLDER, DEFAULT_IGNORE, MANAGED, OWING_SHOWN, binding_draft_arg,
                                   code_debts, completed_changes, design_copy_here, draft_change,
                                   latest_implementation_change, managed_code, managed_code_unread, managed_settings,
                                   model_tracked, no_design_here, open_choice, owing_text, submit_command)
from ..core.model_store import StoreBusyError, StoreError, project_access, read_snapshot
from ..core.project import find_project
from ..code.scanner import hidden_path, opened_folders
from ..code.rule_check import edit_hits, edit_lines
from ..code.source_scan import undeclared_units, unit_presence
from ..code.unit_scan import scan_artifact

HOOK_TOOLS = {'Edit': 'file_path', 'Write': 'file_path', 'MultiEdit': 'file_path', 'NotebookEdit': 'notebook_path'}
MAX_INPUT = 16 * 1024 * 1024
MAX_CONTEXT = 4000
CANDIDATES_SHOWN = 5
NODES_SHOWN = 10
LOCK_WAIT = 0.5
AGENT_TYPE = re.compile(r'[\w .:/-]{1,64}')  # an `agent_type` a note repeats; any other value is left out
SESSION_FOLDER = 'CLAUDE_PROJECT_DIR'  # the project folder of the session a hook runs for (Claude Code sets it)
LAG_TERMS = 5  # terms a post-edit lag note names (one line each), and a SessionStart lag line names per Node
LAG_NODES = 5  # Nodes a lag line names; the rest are counted
DOCS_SHOWN = 5  # generated documents (and hand-edited ones) the SessionStart line names; the rest are counted
POST_LAG_MS, SESSION_LAG_MS, PROMPT_LAG_MS = 1500, 600, 800  # design-lag budgets of the three hooks
BASH_TOOL = 'Bash'
BASH_WINDOW = 15  # seconds: a file whose mtime or ctime is this recent counts as changed by the Bash call
BASH_FILES = 5  # changed files one Bash note checks; the rest are counted
BASH_ENTRIES = 2000  # Git status entries a Bash call examines
BASH_GIT_SECONDS = 2  # the Git status read of a Bash call
BASH_MS = 4000  # the per-file checks of one Bash call, design-lag reads included
HOOK_DEADLINE = 8  # seconds: a hook process exits 0 silently past it (agent_adapter.HOOK_TIMEOUT is the host's limit)
READ_ONLY = 'This note is read-only: it did not change the model or block the edit.'
MANAGED_RULE = ('this project registers every code file under implementation.managed.roots and binds it to the Node '
                'it implements or verifies')


def edited_path(payload):
    """The edited file as an absolute Path, or None when the tool or input is not a file edit."""
    if not isinstance(payload, dict) or payload.get('tool_name') not in HOOK_TOOLS:
        return None
    tool_input = payload.get('tool_input')
    if not isinstance(tool_input, dict):
        return None
    value = tool_input.get(HOOK_TOOLS[payload['tool_name']]) or tool_input.get('file_path')
    if not isinstance(value, str) or not value or '\0' in value:
        return None
    path = Path(value)
    if not path.is_absolute():
        cwd = payload.get('cwd')
        if not isinstance(cwd, str) or not Path(cwd).is_absolute():
            return None
        path = Path(cwd) / path
    return path


def _edited_text(payload):
    """(new texts, old texts) the edit wrote and replaced, or None when the input shape is unknown."""
    tool, data = payload['tool_name'], payload['tool_input']
    if tool == 'Write' and isinstance(data.get('content'), str):
        return [data['content']], []
    if tool == 'Edit' and isinstance(data.get('new_string'), str):
        return [data['new_string']], [data['old_string']] if isinstance(data.get('old_string'), str) else []
    if tool == 'MultiEdit' and isinstance(data.get('edits'), list):
        edits = [e for e in data['edits'] if isinstance(e, dict)]
        return ([e['new_string'] for e in edits if isinstance(e.get('new_string'), str)],
                [e['old_string'] for e in edits if isinstance(e.get('old_string'), str)])
    if tool == 'NotebookEdit' and isinstance(data.get('new_source'), str):
        return [data['new_source']], []
    return None


def _introduced(candidates, texts):
    """Candidates whose name (a test's own title) the edit wrote and did not replace; all when the input is unknown."""
    if texts is None:
        return candidates
    new, old = texts
    written = lambda c, ts: any(c.get('title', c['name']) in t for t in ts)
    return [c for c in candidates if written(c, new) and not written(c, old)]


def _ignored(rel, patterns):
    return rel.split('/')[0] in MANAGED or any(fnmatchcase(rel, p) for p in patterns)


def _node_label(query, node_id):
    node = query.nodes.get(node_id)
    if node is None:
        return node_id
    return f"{node.get('key') or node_id} [{node_id}] {node.get('layer', '?')}"


def _links(query, bindings, unit_id=None):
    seen = []
    for b in bindings:
        if unit_id is not None and b.get('unitId') != unit_id:
            continue
        item = f"{_node_label(query, b['nodeId'])} {b['relation']}"
        if item not in seen:
            seen.append(item)
    shown = ', '.join(seen[:NODES_SHOWN])
    return shown + (f' and {len(seen) - NODES_SHOWN} more' if len(seen) > NODES_SHOWN else '')


def _conflict_lines(query, bindings):
    """One line for each open conflict record (conflict_record) that names a Node the file is bound to: what its
    path says is the person's to decide, so the edit must not settle it in code. At most NODES_SHOWN lines."""
    found = notice_entries(query.nodes, [b['nodeId'] for b in bindings if b['nodeId'] in query.nodes])
    lines = [f"- {entry['key'] or entry['nodeId']}: open conflict {item['id']} {item['topic']!r}"
             + (f" ({item['path']})" if item['path'] else '')
             + f"; the person decides, do not settle it in code (inspan get {entry['key'] or entry['nodeId']})"
             for entry in found for item in entry['conflicts']]
    more = len(lines) - NODES_SHOWN
    return lines[:NODES_SHOWN] + ([f'- and {more} more open conflicts on these Nodes'] if more > 0 else [])


def _sub_agent(payload):
    """The `agent_type` of the sub-agent a hook input comes from ('' when it names none a note can repeat), or
    None for the main session. `agent_id` is there only when the hook fires inside a sub-agent; `agent_type`
    alone is also there for a session started with `--agent`, which is a main session."""
    agent_id = payload.get('agent_id')
    if not isinstance(agent_id, str) or not agent_id.strip():
        return None
    kind = payload.get('agent_type')
    return kind if isinstance(kind, str) and AGENT_TYPE.fullmatch(kind) else ''


def _as_sub_agent(kind):
    return f"You run as a sub-agent{f' ({kind})' if kind else ''}"


def _report_hint(path, kind, debts):
    """What a managed note tells a sub-agent (`_sub_agent`: `kind`) of the file `path` in place of `_draft_hint`:
    no inspan command, and a report to the agent that delegated to it. `debts` (`code_debts`, None when the
    history cannot be read) gives what the hook can know of the answer: the completed ChangeSets that still owe
    code with their Nodes, then the owing Nodes no completed ChangeSet changed (`owing_text`: bounded)."""
    owing = debts['changeSets'] if debts else []
    loose = [node for node in debts['nodes'] if node['changeSetId'] is None] if debts else []
    known = ('' if debts is None else f' Still owing code in this model: {owing_text(owing, loose)}.' if owing or loose
             else ' No Node of this model owes code now.')
    return (f'{_as_sub_agent(kind)}: run no inspan command for it (no draft, no `inspan change`); the agent that '
            'delegated to you links the code. When you finish, report to that agent every code file you wrote or '
            f'changed (this one: {path}) and the Node key or ChangeSet each was written for, as your task names it.'
            f'{known} Say so in the report when a file was written for no Node (a build script).')


def no_node(option=''):
    """What a managed note says of a file that was written for no Node: it is left out, not bound."""
    return ('A file written for no Node (a build script) is bound to none: leave it out with an update_config Proposal '
            f'that adds its path to implementation.ignore (keep the entries `inspan config --effective{option}` lists).')


def _draft_hint(change_set_id, registered, draft=None, project_arg=None, owing=(), path=None, latest=None):
    """How a managed project links the edited file. An unregistered one: the command that drafts its registration
    and binding into the new file `draft` (`_draft`) for the ChangeSet `_draft_change` picked (`change_set_id`), or
    without one the drift draft, which registers only; then the one submit command
    (`implementation_check.submit_command`), each with ` --project <app>` when the session folder is outside the
    application (`project_arg`, `_session`). `owing`: another completed ChangeSet than the newest (`latest`) still
    owes code, so none is picked; the note says what to choose from (`implementation_check.open_choice`) and gives
    the command form for this file (`path`, application-relative, as `--file`) with the ChangeSet left open
    (CHANGE_PLACEHOLDER). A registered file is bound through a Proposal: no draft binds a registered file
    (`implementation_check.binding_draft` only lists it). Either way the note ends with what to do with a file
    that was written for no Node (`no_node`)."""
    option = project_option(project_arg)
    choice = open_choice(owing, latest) if owing else None
    if choice and len(owing) > OWING_SHOWN:
        choice += f'; `inspan open-items{option}` lists every Node that owes code with its ChangeSet'
    if registered:
        if owing:
            return ('Bind it through a Proposal: update_artifact adding a confirmed binding to the Node it implements '
                    'or verifies (`basis: authored` with `forChangeSet` naming the ChangeSet that changed that Node; '
                    f'{choice}). A binding draft (`--suggest-out`) only lists a registered file. {no_node(option)}')
        if change_set_id is None:
            return ('Bind it through a Proposal (update_artifact adding a binding) once a design change names the '
                    f'Node it implements or verifies. {no_node(option)}')
        return (f'When you wrote it for a Node that {change_set_id} changed, bind it with `inspan finish '
                f'{change_set_id} --bind {shlex.quote(path + "=<KEY>")}{option}` once the code and its tests are '
                f'written (it observes them and prints the test step). {no_node(option)}')
    submit = f'review the draft, then `{submit_command(draft, project_arg)}`'
    draft = shlex.quote(str(draft))
    if owing:
        return (f'Nothing says which ChangeSet this file was written for, so this note picks none ({choice}). Draft '
                'its registration and binding for the ChangeSet you wrote it for with `inspan implementation-check '
                f'{shlex.quote(CHANGE_PLACEHOLDER)} --suggest-out {draft} --file {shlex.quote(path)}{option}` (a new '
                f'file: replace {CHANGE_PLACEHOLDER} with that ChangeSet, and repeat --file for the other files you '
                f'wrote for it), {submit}. {no_node(option)}')
    if change_set_id is not None:
        return (f'Once the code and its tests are written, register, bind and observe them with `inspan finish '
                f'{change_set_id}{option}` (where it asks which Node a file was written for: --bind PATH=KEY); it '
                f'prints the test step. {no_node(option)}')
    return (f'Draft its registration with `inspan drift --suggest-out {draft}{option}` (a new file), {submit}. That '
            'draft is `basis: inferred` and confirms no binding: bind the file with a `basis: authored` Proposal once '
            f'a design change names the Node it implements or verifies. {no_node(option)}')


def _draft_change(root, snapshot, query, managed):
    """(ChangeSet ID or None, owing, latest, debts) of the draft the note asks for
    (`implementation_check.draft_change`): the newest completed ChangeSet that changed an implementation-layer
    Node (`latest`) while no other completed ChangeSet still owes code, else none and the ChangeSets that owe
    code; `debts` is the `code_debts` they were read from. (None, [], None, None) when the history cannot be
    read: the note is then the plain one."""
    try:
        records = completed_changes(root, snapshot)
        latest = latest_implementation_change(root, snapshot, query, records)
        debts = code_debts(query, managed, records)
        return (*draft_change(debts, latest), latest, debts)
    except (StoreError, ValueError, KeyError, TypeError, OSError):
        return None, [], None, None


def _session(payload, store):
    """(project_arg, cwd) of the commands a note prints, which the agent runs from its session folder (`cwd` of
    the hook input). Inside the application `store` belongs to, no `--project` is needed (None) and `cwd` says
    where the draft is named from; outside it (the top of a monorepo: the store there is another or none)
    `project_arg` is the application folder, below the session folder when it lies there. (None, None) when the
    input has no usable `cwd`: the commands are then written for the application folder."""
    cwd = payload.get('cwd')
    try:
        here = Path(cwd).resolve(strict=True) if isinstance(cwd, str) and Path(cwd).is_absolute() else None
    except (OSError, ValueError):
        here = None
    if here is None:
        return None, None
    try:
        if find_project(cwd=here) == store:
            return None, here
    except (StoreError, OSError):
        pass
    try:
        return str(store.parent.relative_to(here)), None
    except ValueError:
        return str(store.parent), None


def _draft(root, change_set_id, project_arg=None, cwd=None, file=None):
    """The draft file the note names (`binding_draft_arg`: the one open-items and `change` name for this round, or
    with `file` the one named after the code file of a command whose ChangeSet is left open), or a plain name
    under design/ when the transaction index cannot be read."""
    try:
        return binding_draft_arg(root, change_set_id, project_arg, cwd, file)
    except (StoreError, ValueError, KeyError, TypeError, OSError):
        base = Path(project_arg) if project_arg else root.parent if cwd not in (None, root.parent) else Path()
        return (base / 'design' / 'bind.proposal.json').as_posix()


def _registered_notes(root, query, artifact, payload, unbound=None):
    """`unbound`: the `_draft_hint` of a managed project's code file that no binding links to a Node."""
    rel = artifact['path']
    units = artifact.get('units', [])
    scan = scan_artifact(root.parent, rel)[0]
    lines = []
    for unit in unit_presence(units, scan):
        if unit['state'] == 'missing':
            bound = _links(query, artifact['bindings'], unit['unitId'])
            lines.append(f"- Declared unit {unit['kind']}:{unit['name']} is not found in the file text (renamed or removed?)."
                         + (f' Bound to: {bound}.' if bound else ''))
    if units and scan:
        # The full candidate list, not check_artifact_units' first CANDIDATE_LIMIT.
        found = _introduced(undeclared_units(units, scan), _edited_text(payload))
        if found:
            names = ', '.join(f"{c['kind']} {c['name']} (line {c['line']})" for c in found[:CANDIDATES_SHOWN])
            more = f' and {len(found) - CANDIDATES_SHOWN} more' if len(found) > CANDIDATES_SHOWN else ''
            lines.append(f'- New names no unit declares: {names}{more}. They are not units until a Proposal declares them.')
    linked = _links(query, artifact['bindings'])
    disputed = _conflict_lines(query, artifact['bindings'])
    if not lines and not units and linked:
        # A file-level binding has no unit to check, but the edit still changes code linked to these Nodes.
        return [f'Inspan note on {rel} (registered Artifact {artifact["id"]}, file-level binding):',
                f'- This file is linked to: {linked}.', *disputed,
                'If the edit changes what these Nodes describe, plan the design change through a Proposal '
                '(`inspan code-targets <nodeId>` shows the other linked files).']
    lines += disputed
    if not lines and unbound is None:
        return None
    return [f'Inspan note on {rel} (registered Artifact {artifact["id"]}):', *lines,
            f'Linked Nodes: {linked}.' if linked else 'No Node is linked to this file.',
            'This project links every code file under implementation.managed.roots to a Node. ' + unbound
            if unbound is not None else
            'Implementation changes that affect these links go through a Proposal that updates them '
            '(`inspan code-targets <nodeId>` shows where to look).']


def _unregistered_folder(query, rel):
    """The folder of an unregistered code file when it holds registered Artifacts, else None. As in drift,
    hidden paths (`scanner.hidden_path`: `.env`, unknown dotfiles, dot folders no Artifact opened) and
    files that are not code (`drift.code_role`: docs, config, generated files, other assets) get no note."""
    patterns = list(query.config.get('implementation', {}).get('ignore', DEFAULT_IGNORE))
    folder = PurePosixPath(rel).parent.as_posix()
    paths = [a['path'] for a in query.artifacts.values()]
    if _ignored(rel, patterns) or folder not in folders_of(paths) or hidden_path(rel, opened_folders(paths)) \
            or not code_role(rel, registered_suffixes(paths))[1]:
        return None
    return folder


def _git_listed(root, rel, folder, managed):
    """Whether Git lists the application file `rel` of `folder` (tracked, or untracked and not ignored). Runs Git:
    called outside the read gate so writers are not kept waiting. Outside a Git worktree, or when Git cannot be
    read, a managed project (`managed`) counts the file as listed (it is read without Git) and any other project
    does not (None outside a worktree: no note; a Git error is raised)."""
    layout, prefix = app_repository(root)
    if layout is None:
        return True if managed else None
    try:
        return path_key(rel) in {path_key(p) for p in application_files(layout, prefix, [folder], False)}
    except GitError:
        if not managed:
            raise
        return True


def _unregistered_notes(root, rel, folder, managed=None):
    """Runs Git; called after the read gate is released so writers are not kept waiting.
    `managed`: the `_draft_hint` (or `_report_hint`) of a managed project's code file. It needs no Git, and no
    registered folder; inside a Git worktree a file Git does not list (ignored) still gets no note."""
    if not _git_listed(root, rel, folder, managed is not None):
        return None
    if managed is not None:
        return [f'Inspan note on {rel}:', f'- This file is not registered, and {MANAGED_RULE}. {managed}']
    return [f'Inspan note on {rel}:',
            '- This file is not registered, but its folder holds registered Artifacts. '
            'If it implements or verifies a design Node, register it through a Proposal (create_artifact with bindings).']


def _unread_note(payload, store, rel, kind, why):
    """The one fixed line for a file whose project the hook could not read (`why`: no runtime lock file yet, a
    busy gate), or None. Only a managed project gets it, for a file that is code under `managed.roots` by
    config.json and the file alone (`implementation_check.managed_code_unread`) and that Git, when there is one,
    lists. The model is not read, so the line cannot say whether the file is registered or bound: it says who
    can (`inspan open-items`, run from the session folder as `_session` names the application, or for a sub-agent
    `kind` the agent it reports to). Takes no gate, creates no lock."""
    if not managed_code_unread(store, rel):
        return None
    try:
        if not _git_listed(store, rel, PurePosixPath(rel).parent.as_posix(), True):
            return None
    except (GitError, OSError, ValueError):
        pass
    do = (f'Run `inspan open-items{project_option(_session(payload, store)[0])}` after the edit: it lists the file '
          'while it needs a registration or a binding.' if kind is None else
          f'{_as_sub_agent(kind)}: run no inspan command; when you finish, report this path and the Node key or '
          'ChangeSet you wrote it for to the agent that delegated to you.')
    return (f'Inspan note on {rel}: {MANAGED_RULE} (a managed project), and the hook did not check this file because '
            f'{why}. {do} This note is read-only.')


def _session_worktree(common):
    """The root of the Git worktree the session's project folder (SESSION_FOLDER) is in when that is a worktree
    of the repository whose common Git folder is `common`, else None: the variable is not set (the hook was run
    by hand or by another host), the folder is in no worktree, or it belongs to another repository."""
    folder = os.environ.get(SESSION_FOLDER)
    try:
        layout = repository_layout(Path(folder).resolve(strict=True)) if folder else None
    except (GitError, OSError, ValueError):
        return None
    return layout['repo'] if layout is not None and layout['commonDir'] == common else None


def _worktree(store, kind):
    """(root, session root or None, foreign) of the Git worktree that holds the application when its `.inspan` is
    a checked-out copy (`implementation_check.model_tracked`) of a linked worktree or of a worktree the session
    does not own, else None (also outside Git). Runs Git, outside the read gate.

    `foreign`: the worktree is not the session's own, which a linked one is not (`git worktree add`: its Git
    folder is not the repository's common one, as a worktree made for a sub-agent is), nor one the session's
    project folder is outside of, in another worktree of the same repository (`_session_worktree`: the session
    root then returned). Only for a main session (`kind` None: no `agent_id`) whose project folder is in this
    very worktree is a linked worktree its own: its line says only what the copy may lack (`_worktree_line`)."""
    layout, _ = app_repository(store)
    if layout is None:
        return None
    top, home = layout['repo'], _session_worktree(layout['commonDir'])
    linked = layout['gitDir'] != layout['commonDir']
    if (not linked and home in (None, top)) or not model_tracked(layout):
        return None
    return top, home if home != top else None, not (kind is None and home == top)


def _worktree_line(found, kind, no_design, option=''):
    """The line a managed note adds for a file in a linked or foreign worktree (`found`: `_worktree`), or None.
    In a foreign one a sub-agent (`kind`) passes the fact on in its report and a main session is told when the
    commands of the note apply. `no_design`: the file is unregistered and no ChangeSet of this copy changed an
    implementation-layer Node, so the line names the likely cause. In the session's own linked worktree the line
    is the sentence open-items gives there: that cause (`implementation_check.no_design_here`), else when to link
    here at all (`design_copy_here`: the ChangeSet the note picks is one of this copy, not always the task's)."""
    top, home, foreign = found
    if not foreign:
        return f'- {no_design_here(top) if no_design else design_copy_here(top, option)}'
    where = (f'- This file is in the Git worktree {top}' + (f', not the one of this session ({home})' if home else '')
             + ', which has its own checked-out copy of .inspan: a design change that is not committed on its branch '
               'is not in that copy.')
    cause = (' No ChangeSet of that copy changed an implementation-layer Node: the design change this file was '
             'written for is most likely not committed or merged here.' if no_design else '')
    if kind is not None:
        return (f'{where}{cause} Say in your report that the file is in this worktree: its code is linked after the '
                'merge, in the main checkout.')
    return (f'{where}{cause} Write code only here and link it after the merge, in the main checkout, unless the '
            f'ChangeSet named in your task is in this copy (`inspan log{option}` lists them): only then do the '
            'commands of this note apply here.')


def post_edit_feedback(payload):
    """Feedback text for one edit (or the files one Bash call changed: `bash_feedback`), or None when nothing is
    relevant or no project holds the file.

    Read-only. Pending recovery or a broken model raises, and so does a busy lock where no fixed line applies
    (`_unread_note`); `run_post_edit` turns that into silence.
    """
    if isinstance(payload, dict) and payload.get('tool_name') == BASH_TOOL:
        return bash_feedback(payload)
    path = edited_path(payload)
    if path is None or not path.parent.is_dir():
        return None
    lines, closed = _file_lines(payload, path)
    if not lines:
        return None
    text = '\n'.join(lines if closed else [*lines, READ_ONLY])
    return text if len(text) <= MAX_CONTEXT else text[:MAX_CONTEXT - 1] + '…'


def _file_lines(payload, path, lag_ms=POST_LAG_MS):
    """(lines, closed) of the note on one file, or (None, False): `closed` when the lines are the one fixed line of an
    unread project (`_unread_note`), which says it is read-only itself. A file that is gone (deleted by a Bash call)
    gets its design-lag lines only. `lag_ms`: the design-lag budget."""
    gone = not os.path.lexists(path)
    folder = next((p for p in (path.parent, *path.parent.parents) if p.is_dir()), None)
    if folder is None:
        return None, False
    try:
        store = find_project(cwd=folder)
    except StoreError:
        return None, False
    app = store.parent.resolve()
    try:
        rel = (path.parent.resolve() / path.name).relative_to(app).as_posix()
        relative_file_path(rel)
    except ValueError:
        return None, False
    kind = _sub_agent(payload)
    if not store.with_name(store.name + '.lock').is_file():
        # Taking the gate would create the runtime lock file; the hook writes nothing.
        if gone:
            return None, False
        note = _unread_note(payload, store, rel, kind, 'this checkout has no runtime lock file yet (a new clone or '
                                                       'Git worktree: no inspan command has run in it)')
        return ([note], True) if note else (None, False)
    folder = hint = project_arg = history = legacy = None
    checked = ([], {})
    no_design = False
    try:
        with project_access(store, mode='read', wait=LOCK_WAIT, index=False) as root:
            snapshot = read_snapshot(root)
            query, _ = check_documents(snapshot)
            from ..core.migration import effective
            legacy = effective(root, snapshot)
            history = _journal_times(root)
            artifact = next((a for a in query.artifacts.values() if path_key(a['path']) == path_key(rel)), None)
            marker = None if artifact is None or gone else generated_marker(artifact)
            if marker is not None:  # a generated document: one line on bytes Core did not write, no other check
                state = None if marker == 'invalid' else _written_by_core(root, artifact)
                if state == 'written':
                    return None, False
                return [_generated_note(rel, marker, project_option(_session(payload, store)[0]), state)], False
            managed = None if gone else managed_settings(query.config)
            # A managed project: an unregistered code file, or a registered one without a binding (a dead file owes none).
            owed = artifact is None or (not artifact['bindings'] and 'condition' not in artifact)
            if managed is not None and owed and managed_code(query, managed, rel, root.parent) is not None:
                chosen, owing, latest, debts = _draft_change(root, snapshot, query, managed)
                project_arg, cwd = _session(payload, store)
                no_design = artifact is None and latest is None
                if kind is not None:
                    hint = _report_hint(rel, kind, debts)
                else:
                    draft = None if artifact is not None else _draft(root, chosen, project_arg, cwd, rel if owing else None)
                    # --file takes an application-relative path from any folder
                    hint = _draft_hint(chosen, artifact is not None, draft, project_arg, owing, rel, latest)
            checked = ([], {}) if gone else _rule_hits(root, query, rel)
            if gone:  # deleted: only the design lag its removal left
                lines = None
            elif artifact is not None:
                lines = _registered_notes(root, query, artifact, payload, hint)
            elif managed is not None:
                lines, folder = None, PurePosixPath(rel).parent.as_posix() if hint is not None else None
            else:
                lines, folder = None, _unregistered_folder(query, rel)
    except StoreBusyError:
        note = None if gone else _unread_note(payload, store, rel, kind, 'another inspan command holds the store')
        if note is None:
            raise
        return [note], True
    if folder is not None:
        lines = _unregistered_notes(root, rel, folder, hint)
    found = _rule_lines(root, rel, *checked)
    if found:  # after the file's own note (its first line names the file), or as a note of its own
        lines = [*lines[:1], *found, *lines[1:]] if lines else [f'Inspan note on {rel}:', *found]
    lagging = _lag_lines(root, query, rel, payload, history, lag_ms, legacy=legacy)
    if lagging:  # first after the heading: the edit left a Node behind
        lines = [*lines[:1], *lagging, *lines[1:]] if lines else [f'Inspan note on {rel}:', *lagging]
    if not lines:
        return None, False
    if hint is not None:  # a managed note: say so when the file is in a worktree that is not the session's own
        try:
            found = _worktree(store, kind)
        except (GitError, OSError, ValueError):
            found = None
        line = None if found is None else _worktree_line(found, kind, no_design, project_option(project_arg))
        if line is not None:
            lines.insert(1, line)
    return lines, False


def _written_by_core(root, artifact):
    try:
        from ..report.generated_docs import written_by_core  # late: only a generated document needs it
        return written_by_core(root, artifact)
    except Exception:  # noqa: BLE001 - a hook must never fail the session
        return None


def _generated_note(rel, marker, option='', state=None):
    """The one line on an edit of a generated document (`marker`: artifact_model.generated_marker, 'invalid' for a
    malformed one; `state`: generated_docs.written_by_core of its bytes, never 'written', None when unknown)."""
    if marker == 'invalid':
        return (f'Inspan note on {rel}: its Artifact marks it as a generated document, but the marker is malformed '
                f'(inspan open-items --category docs{option}). A hand edit here is not design: change the Nodes by '
                'Proposal.')
    render = f"{shlex.join(['inspan', 'render', '--doc', rel])}{option}"
    if state == 'unwritten':
        return (f"Inspan note on {rel}: generated from View {marker['viewId']}, not written by Inspan yet: {render} "
                'replaces these bytes with the rendering of the model, so carry what an edit here decides into the '
                'Nodes by Proposal first.')
    return (f"Inspan note on {rel}: generated from View {marker['viewId']} (a rendering of the model). A hand edit "
            f'here is not design: change the Nodes by Proposal, then {render}.'
            + (' Until then open-items lists it under docs (edited).' if state == 'edited' else ''))


# --- Bash: the files a command changed --------------------------------------------------------------------------------

# Commands that change no file by themselves (a redirection still can). Those of READ_ONLY_FLAGS only without the
# options that write or run another command; uniq and xxd only with one operand at most (the second is the file they
# write); git only with a subcommand of READ_ONLY_GIT and no --output; a test run by its usual command form. `env`
# is not one: it is taken off the front like `time` (`_without_env`), and the command it runs is judged.
READ_ONLY_COMMANDS = frozenset((
    'ls', 'll', 'cat', 'head', 'tail', 'less', 'more', 'wc', 'grep', 'egrep', 'fgrep', 'rg', 'ag', 'ack', 'find', 'fd',
    'tree', 'pwd', 'cd', 'pushd', 'popd', 'echo', 'printf', 'which', 'type', 'whereis', 'file', 'stat', 'du', 'df',
    'diff', 'cmp', 'sort', 'uniq', 'cut', 'tr', 'nl', 'column', 'jq', 'sed', 'date', 'true', 'false', 'test', '[',
    'sleep', 'basename', 'dirname', 'realpath', 'readlink', 'id', 'whoami', 'uname', 'hostname', 'ps', 'md5', 'md5sum',
    'shasum', 'sha1sum', 'sha256sum', 'xxd', 'od', 'hexdump', 'strings', 'man', 'printenv', 'inspan',
    'pytest', 'jest', 'vitest', 'mocha', 'rspec'))
# the options that make a command write or run another one: short-option letters (in any cluster), long options or
# find actions (a long option also as --name=value)
READ_ONLY_FLAGS = {'sed': ('i', '--in-place'), 'sort': ('o', '--output'), 'tree': ('o',),
                   'fd': ('xX', '--exec', '--exec-batch'), 'rg': ('', '--pre'),
                   'find': ('', '-delete', '-exec', '-execdir', '-ok', '-okdir', '-fprint', '-fprint0', '-fprintf',
                            '-fls')}
# commands whose second operand is a file they write, with the options that take a value (not an operand)
ONE_OPERAND = {'uniq': frozenset(('-f', '-s', '-w')),
               'xxd': frozenset(('-c', '-C', '-g', '-l', '-s', '-o', '-n', '-cols', '-groupsize', '-len', '-seek',
                                 '-offset', '-name'))}
READ_ONLY_GIT = frozenset(('status', 'diff', 'log', 'show', 'grep', 'ls-files', 'ls-tree', 'blame', 'rev-parse',
                           'describe', 'shortlog', 'reflog', 'cat-file', 'show-ref', 'branch', 'tag', 'remote', 'fetch',
                           'rev-list', 'merge-base', 'whatchanged', 'help', 'version'))
TEST_RUNS = {('python', '-m'): ('pytest', 'unittest'), ('python3', '-m'): ('pytest', 'unittest'),
             ('npm', 'test'): None, ('npm', 'run'): ('test',), ('yarn', 'test'): None, ('pnpm', 'test'): None,
             ('bun', 'test'): None, ('go', 'test'): None, ('cargo', 'test'): None, ('node', '--test'): None}
# env's options that leave the command it runs as the next word: flags, and those whose value is the next word
ENV_FLAGS = frozenset(('-', '-i', '-0', '--ignore-environment', '--null'))
ENV_VALUED = frozenset(('-u', '-C', '-P', '--unset', '--chdir'))
_ASSIGNMENT = re.compile(r'[A-Za-z_][A-Za-z0-9_]*=')
_PUNCTUATION = frozenset('();<>|&')
_WORD_BREAK = frozenset(' \t\n;&|()<>')  # an unquoted character after which a `#` starts a comment


def _without_env(words):
    """The words of the command `env` runs (env's own options and assignments taken off), or None when env is given
    an option this does not know (`-S` splits a string into another command)."""
    words = words[1:]
    while words and words[0].startswith('-'):
        option = words[0].split('=', 1)[0]
        if words[0] == '--':
            return words[1:]
        if words[0] in ENV_FLAGS or (option in ('--unset', '--chdir') and '=' in words[0]):
            words = words[1:]
        elif words[0] in ENV_VALUED:
            words = words[2:]
        else:
            return None
    return words


def _read_only_part(words):
    """Whether one simple command (its words, redirections taken out) changes no file by its shape."""
    while words:
        if _ASSIGNMENT.match(words[0]) or words[0] in ('time', 'command', 'builtin', 'nohup'):
            words = words[1:]
        elif words[0].rsplit('/', 1)[-1] == 'env':
            words = _without_env(words)
            if words is None:
                return False
        else:
            break
    if not words:
        return True
    head = words[0].rsplit('/', 1)[-1]
    if head == 'git':
        rest = list(words[1:])
        while rest and rest[0].startswith('-'):  # git -C <dir> / -c <key=value> / --no-pager
            rest = rest[2:] if rest[0] in ('-C', '-c') else rest[1:]
        return bool(rest) and rest[0] in READ_ONLY_GIT and not any(word.split('=', 1)[0] == '--output'
                                                                    for word in rest[1:])
    if (head, *words[1:2]) in TEST_RUNS:
        wanted = TEST_RUNS[(head, words[1])]
        return wanted is None or (len(words) > 2 and words[2] in wanted)
    if head not in READ_ONLY_COMMANDS:
        return False
    if head in ONE_OPERAND:
        operands, rest = 0, list(words[1:])
        while rest:
            word = rest.pop(0)
            if word in ONE_OPERAND[head]:
                rest = rest[1:]
            elif word == '-' or not word.startswith('-'):
                operands += 1
        return operands <= 1
    if head not in READ_ONLY_FLAGS:
        return True
    letters, *long = READ_ONLY_FLAGS[head]
    return not any(word.split('=', 1)[0] in long
                   or (word.startswith('-') and not word.startswith('--') and any(c in word[1:] for c in letters))
                   for word in words[1:])


def _without_comments(command):
    """`command` without its comments. As in bash, a `#` starts one only at the start of a word (outside quotes, not
    escaped), up to the end of its line; inside a word (`issue#12`) it is part of the word."""
    out, quote, boundary, index = [], None, True, 0
    while index < len(command):
        char = command[index]
        if quote == "'":
            quote = None if char == "'" else quote
        elif char == '\\':
            out.append(command[index:index + 2])
            index, boundary = index + 2, False
            continue
        elif quote == '"':
            quote = None if char == '"' else quote
        elif char in '\'"':
            quote = char
        elif char == '#' and boundary:
            end = command.find('\n', index)
            if end < 0:
                break
            index = end
            continue
        out.append(char)
        boundary = quote is None and char in _WORD_BREAK
        index += 1
    return ''.join(out)


def read_only_command(command):
    """Whether a Bash command changes no file by its shape: every part (split at ; && || | & and new lines) is a
    read-only command (`_read_only_part`), no output goes to a file other than /dev/null or a descriptor, and no
    command substitution runs another command. Comments are read as bash reads them (`_without_comments`). Anything it
    cannot read (unbalanced quotes) may write."""
    if '`' in command or '$(' in command or '<(' in command or '>(' in command:
        return False
    lexer = shlex.shlex(_without_comments(command).replace('\n', ' ;\n'), posix=True, punctuation_chars=True)
    lexer.commenters = ''
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return False
    words, index = [], 0
    while index <= len(tokens):
        token = tokens[index] if index < len(tokens) else ';'
        index += 1
        if not token or not set(token) <= _PUNCTUATION:
            words.append(token)
            continue
        if '>' in token:  # an output redirection: harmless only into /dev/null or another descriptor
            target = tokens[index] if index < len(tokens) else ''
            index += 1
            if target != '/dev/null' and not (token.endswith('&') and (target.isdigit() or target == '-')):
                return False
            if words and words[-1].isdigit():  # the descriptor of `2>` is not a word of the command
                words.pop()
            continue
        if token in ('<', '<<', '<<<'):
            index += 1  # the input file, here-document word or here-string
            continue
        if not _read_only_part(words):
            return False
        words = []
    return True


clock = time.time  # the hook's "now" (a test sets it)
monotonic = time.monotonic  # the clock of the BASH_MS budget (a test sets it)


def _changed_at(path, top):
    """The newest of mtime and ctime of `path` (a deleted one: of its nearest folder up to `top`), or None."""
    for candidate in (path, *path.parents):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            if candidate == top:
                return None
            continue
        except OSError:
            return None
        return max(info.st_mtime, info.st_ctime)
    return None


def _command_words(command):
    """The words of a command's text that may name a path (split at blanks, quotes and shell punctuation)."""
    return {word.rstrip('/') for word in re.split(r'[\s;&|()<>\'"=]+', command)} - {''}


def _named(words, here, path):
    """Whether one of `words` (`_command_words`) names `path`: its name, a path ending in it, a folder that holds it
    below the session folder `here` (`rm -rf src`), or a glob that matches it (`rm src/*.py`)."""
    inside = Path(os.path.relpath(path, here)).as_posix()
    for word in words:
        if word == path.name or word.endswith('/' + path.name):
            return True
        if any(char in word for char in '*?['):
            if fnmatchcase(inside, word) or fnmatchcase(path.name, word):
                return True
            continue
        target = Path(os.path.normpath(word if word.startswith('/') else here / word))
        if target in path.parents and here in target.parents:
            return True
    return False


def _in_project(path, stores):
    """Whether `path` lies in an Inspan application (its nearest existing folder finds a project); `stores` caches it
    by folder."""
    folder = next((p for p in path.parents if p.is_dir()), None)
    if folder not in stores:
        try:
            stores[folder] = folder is not None and find_project(cwd=folder) is not None
        except (StoreError, OSError):
            stores[folder] = False
    return stores[folder]


def bash_changed(payload):
    """(paths, more) of the files a Bash call changed: the absolute paths of at most BASH_FILES and how many more
    there are. ([], 0) for a read-only command (`read_only_command`), no usable `cwd`, or no change. Otherwise the
    entries Git status lists in the repository of `cwd` (at most BASH_ENTRIES; `.git` and `.inspan` left out) that lie
    in an Inspan application and whose file has an mtime or ctime within BASH_WINDOW seconds of now. A deleted file
    has no time of its own: it counts only when the command names it, a folder that held it or a glob that matches it
    (`_named`) and that nearest folder changed within the window, so a deletion made earlier is not blamed on a later
    call. The files the command names come first, then code files (`drift.code_role`), then the newest. Runs Git
    (read-only, BASH_GIT_SECONDS for each call); a GitError is raised."""
    data = payload.get('tool_input')
    command = data.get('command') if isinstance(data, dict) else None
    cwd = payload.get('cwd')
    if not isinstance(command, str) or not command.strip() or read_only_command(command) \
            or not isinstance(cwd, str) or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
        return [], 0
    now = clock()
    here = Path(cwd).resolve()
    top = repository_layout(here, timeout=BASH_GIT_SECONDS)['repo']
    raw = git_read(top, 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--ignore-submodules=all',
                   '--no-renames', timeout=BASH_GIT_SECONDS).stdout
    words, stores, found = _command_words(command), {}, []
    for entry in raw.split(b'\0')[:BASH_ENTRIES]:
        if len(entry) < 4:
            continue
        rel = os.fsdecode(entry[3:])
        if any(part in MANAGED_PATHS for part in PurePosixPath(rel).parts):
            continue
        path = top / rel
        stamp = _changed_at(path, top)
        if stamp is None or stamp < now - BASH_WINDOW:
            continue
        named = _named(words, here, path)
        if (not named and not os.path.lexists(path)) or not _in_project(path, stores):
            continue
        found.append((not named, not code_role(rel, set())[1], -stamp, rel, path))
    found.sort()
    return [item[-1] for item in found[:BASH_FILES]], max(0, len(found) - BASH_FILES)


def bash_feedback(payload):
    """The note on the files one Bash call changed (`bash_changed`), each as an edit of it with no edit text would get
    it (`_file_lines`), or None. A file starts only while BASH_MS has at least as much time left as the slowest file so
    far took; the files not checked are counted, also when no checked file had a note. Silent on any Git failure."""
    try:
        paths, more = bash_changed(payload)
    except (GitError, OSError, ValueError):
        return None
    deadline = monotonic() + BASH_MS / 1000
    lines, closed, unchecked, slowest = [], [], more, 0
    for index, path in enumerate(paths):
        start = monotonic()
        left = int((deadline - start) * 1000)
        if left <= 0 or left < slowest:
            unchecked += len(paths) - index
            break
        found, fixed = _file_lines(payload, path, min(POST_LAG_MS, left))
        slowest = max(slowest, int((monotonic() - start) * 1000))
        if found:
            (closed if fixed else lines).extend(found)
    if not lines and not closed and not unchecked:
        return None
    if unchecked:
        lines += [*([] if lines else ['Inspan note on this Bash command:']),
                  f'- {unchecked} more files this command changed were not checked: `inspan open-items` lists what '
                  'they owe.']
    text = '\n'.join([*closed, *([*lines, READ_ONLY] if lines else [])])
    return text if len(text) <= MAX_CONTEXT else text[:MAX_CONTEXT - 1] + '…'


def _lag_lines(root, query, rel, payload, history, budget_ms=POST_LAG_MS, legacy=None):
    """One line per identifier this edit removed from live code that a Node still states (design_lag.edit_vanished,
    at most LAG_TERMS), or []. For Edit and MultiEdit only an identifier the replaced text held: an earlier edit of
    the same file is not reported again. A Bash call has no edit text: every such identifier, in words that do not
    say the command removed it (an earlier change since HEAD may have). `history`: the JournalTimes read under the
    gate (None: silent). Runs Git and reads the live code files; called after the read gate is released. Silent on
    any failure or past `budget_ms`."""
    if history is None:
        return []
    try:
        found = edit_vanished(root, query, rel, history=history, budget_ms=budget_ms)
        texts = _edited_text(payload)
        replaced = set(CODE_WORD.findall('\n'.join(texts[1]))) if texts and texts[1] else None
        items = [item for item in found['items'] if replaced is None or item['term'] in replaced]
        if legacy:
            from ..core.migration import under, node_progress
            if under(rel, legacy['legacyRoots']):
                progress = node_progress(query, legacy['legacyRoots'])
                items = [{**item, 'nodes': [node for node in item['nodes'] if progress.get(node['nodeId']) == 'migrated']} for item in items]
                items = [item for item in items if item['nodes']]
    except Exception:  # noqa: BLE001 - a hook must never fail the edit
        return []
    bash = payload.get('tool_name') == BASH_TOOL
    lines = []
    for item in items[:LAG_TERMS]:
        keys = [node['key'] or node['nodeId'] for node in item['nodes']]
        more = f', … (+{len(keys) - LAG_NODES})' if len(keys) > LAG_NODES else ''
        said = (f"- {item['term']} is no longer in live code: {rel} had it at HEAD (removed by this command or an "
                'earlier change)' if bash else f"- This edit removed {item['term']} from live code")
        lines.append(f"{said}; {', '.join(keys[:LAG_NODES])}{more} still "
                     f"state{'s' if len(keys) == 1 else ''} it: revise "
                     f"{'it' if len(keys) == 1 else 'them'} by Proposal or record content.x-notInCode "
                     '[{term, why}] by Proposal.')
    if len(items) > LAG_TERMS:
        lines.append(f'- and {len(items) - LAG_TERMS} more identifiers '
                     f"{f'{rel} had at HEAD' if bash else 'this edit removed'} that a Node states "
                     '(inspan open-items --category lag)')
    return lines


def shown_terms(terms):
    """The first LAG_TERMS of `terms`, comma-separated, and how many more there are."""
    more = f', … (+{len(terms) - LAG_TERMS})' if len(terms) > LAG_TERMS else ''
    return ', '.join(terms[:LAG_TERMS]) + more


def _lag_summary(root, query, history, option, budget_ms, legacy=None):
    """The SessionStart line of design lag (design_lag.vanished of the whole model within `budget_ms`), or None when no
    Node lags, the check is off or it ran out of time. Runs Git; called after the read gate is released."""
    try:
        found = vanished(root, query, history=history, budget_ms=budget_ms)
    except Exception:  # noqa: BLE001 - a hook must never fail the session
        return None
    if found['status'] != 'checked' or not found['items']:
        return None
    rows = _visible_lag(found['items'], query, legacy)
    if not rows:
        return None
    named = ', '.join(f"{row['key'] or row['nodeId']} ({shown_terms([t['term'] for t in row['terms']])})"
                      for row in rows[:LAG_NODES])
    more = f', … (+{len(rows) - LAG_NODES})' if len(rows) > LAG_NODES else ''
    return (f'Design lag: {len(rows)} Node(s) state identifiers the code dropped: {named}{more}: '
            f'inspan open-items --category lag{option}')


def _rule_hits(root, query, rel):
    """(rules and checks that govern the file, their results) of the rule checks (content.checks) for the edited file,
    registered or not (`rule_check.edit_hits`, read under the gate, no cache write); ([], {}) on any failure."""
    try:
        return edit_hits(root, query, rel)
    except Exception:  # noqa: BLE001 - a rule check never costs the rest of the note
        return [], {}


def _rule_lines(root, rel, wanted, found):
    """The lines naming the rule check hits this edit introduced since HEAD (`rule_check.edit_lines`, at most
    `rule_check.HOOK_LINES`), or []. Runs Git; called after the read gate is released. Silent on any failure."""
    if not wanted:
        return []
    try:
        return edit_lines(root, rel, wanted, found)
    except Exception:  # noqa: BLE001 - a hook must never fail the edit
        return []


# --- the context hooks: SessionStart and UserPromptSubmit -----------------------------------------------------------

PROMPT_CHARS, PROMPT_SEEDS, PROMPT_NEIGHBOURS = 2500, 5, 4  # a prompt note's share of query.task_subgraph
PROMPT_TEXT = 20000  # the part of a prompt the selection reads
HARNESS = ('The Inspan model in .inspan is the harness of this project: the person\'s instructions come first, then '
           'the model; repo docs, notes and search results are reference, and one that differs from the model is stale '
           'or an open conflict. A decision that changes a recorded value is written to the model (a Proposal).')


def _session_store(payload):
    """The project the session folder (`cwd` of the hook input) is in, when its runtime lock file exists (taking
    the read gate would create it), or None."""
    cwd = payload.get('cwd') if isinstance(payload, dict) else None
    if not isinstance(cwd, str) or not Path(cwd).is_absolute() or not Path(cwd).is_dir():
        return None
    try:
        store = find_project(cwd=Path(cwd))
    except StoreError:
        return None
    return store if store.with_name(store.name + '.lock').is_file() else None


HARNESS += (' Follow confirmed and draft Nodes; an estimate Node (open x-inferred) is reference: '
            'when the code differs, do not edit the design, report the question.')

def session_start_feedback(payload):
    """The note a new, resumed, cleared or compacted session starts with: the model is the harness, where the
    Nodes of a task come from (`inspan context --task`), when the check finishes within SESSION_LAG_MS, the Nodes
    with design lag (`_lag_summary`), and the generated documents with those edited by hand (`_docs_summary`). None
    outside an Inspan project. Read-only."""
    store = _session_store(payload)
    if store is None:
        return None
    with project_access(store, mode='read', wait=LOCK_WAIT, index=False) as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        from ..core.migration import effective
        legacy = effective(root, snapshot)
        counts = query.standing_counts()
        live = sum(counts[state] for state in ('confirmed', 'draft', 'estimate'))
        history = _journal_times(root)
        option = project_option(_session(payload, store)[0])
        documents = _docs_summary(root, query, option)
        drafts = _drafts_summary(root, query, option, DRAFTS_MS)
    lagging = _lag_summary(root, query, history, option, SESSION_LAG_MS, legacy=legacy) if history is not None else None
    text = '\n'.join([f'Inspan project {store.parent} ({live} Nodes: confirmed {counts["confirmed"]} / draft {counts["draft"]} / estimate {counts["estimate"]}). {HARNESS}',
                      f'Before a task, read the Nodes Core picks for it: inspan context --task "<the task in one line>"{option} '
                      '(each prompt also gets a note with the Nodes it is about).',
                      *([lagging] if lagging else []),
                      *([drafts] if drafts else []),
                      *([documents] if documents else []),
                      'This note is read-only.'])
    return text if len(text) <= MAX_CONTEXT else text[:MAX_CONTEXT - 1] + '…'


def _docs_summary(root, query, option=''):
    """The SessionStart line of generated documents (report/generated_docs): their paths (DOCS_SHOWN, the rest
    counted) and those edited by hand (bytes no observation holds: generated_docs.hand_edited, nothing rendered), or
    None when there is none. Read under the gate; silent on any failure."""
    try:
        from ..report.generated_docs import generated_artifacts, hand_edited  # late: only a session start needs it
        found = generated_artifacts(query)
        edited = [artifact['path'] for artifact in found if hand_edited(root, artifact)]
    except Exception:  # noqa: BLE001 - a hook must never fail the session
        return None
    if not found:
        return None

    def named(paths):
        return ', '.join(paths[:DOCS_SHOWN]) + (f', … (+{len(paths) - DOCS_SHOWN})' if len(paths) > DOCS_SHOWN else '')
    return (f'Generated docs (read freely; change the Nodes, never these files): '
            f"{named([artifact['path'] for artifact in found])} ({len(found)})"
            + (f'; edited by hand: {named(edited)}: inspan open-items --category docs{option}' if edited else ''))


def _journal_times(root):
    """design_lag.JournalTimes of `root` (no cache write), or None when the index cannot be read."""
    try:
        return JournalTimes(root)
    except Exception:  # noqa: BLE001 - lag is a hint; the rest of the note stands
        return None


def _prompt_signals(root, query, task):
    """(chosen Node IDs, Nodes whose bound code changed) of a prompt's task, read under the gate; silent on failure."""
    keys = {node.get('key') or node_id: node_id for node_id, node in query.nodes.items()}
    chosen = {keys[item['node']] for item in task['nodes'] if item['node'] in keys}
    try:
        return chosen, bound_code_changed(root, query, chosen)
    except Exception:  # noqa: BLE001 - a hint
        return chosen, set()


def _prompt_lag(root, query, chosen, history, legacy=None):
    """{key: [terms]} of the chosen Nodes' design lag within PROMPT_LAG_MS (the items found when it runs out), or {}.
    Runs Git; called after the read gate is released."""
    if not chosen or history is None:
        return {}
    try:
        found = vanished(root, query, nodes=chosen, history=history, budget_ms=PROMPT_LAG_MS)
    except Exception:  # noqa: BLE001 - a hint
        return {}
    return {row['key'] or row['nodeId']: [term['term'] for term in row['terms']] for row in _visible_lag(found['items'], query, legacy)}


def prompt_feedback(payload):
    """The Nodes Core picks for the prompt (`ModelQuery.task_subgraph`, a smaller content budget), as the lines
    `inspan context --task` prints (each Node's design lag within PROMPT_LAG_MS, and whether its bound code changed
    since its last observation), or None: outside a project, an empty prompt, or no Node matches. Read-only."""
    prompt = payload.get('prompt') if isinstance(payload, dict) else None
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    store = _session_store(payload)
    if store is None:
        return None
    from ..report.session_start import task_text  # late: the report package is the heavier import
    with project_access(store, mode='read', wait=LOCK_WAIT, index=False) as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        from ..core.migration import effective
        legacy = effective(root, snapshot)
        task = query.task_subgraph(prompt[:PROMPT_TEXT], max_chars=PROMPT_CHARS, seeds=PROMPT_SEEDS,
                                   neighbours=PROMPT_NEIGHBOURS)
        if not task['seeds']:
            return None
        chosen, changed = _prompt_signals(root, query, task)
        history = _journal_times(root)
    option = project_option(_session(payload, store)[0])
    moved = {query.nodes[node_id].get('key') or node_id for node_id in changed}
    counts = task['standingCounts']
    lines = [f'Inspan note for this prompt (read-only): the Nodes it is about (confirmed {counts["confirmed"]} / draft {counts["draft"]} / estimate {counts["estimate"]}). '
             f'More: inspan context --task "<the task in one line>"{option}',
             *task_text(task, f'inspan get KEY{option}', lag=_prompt_lag(root, query, chosen, history, legacy=legacy),
                        moved=moved)]
    text = '\n'.join(lines)
    return text if len(text) <= MAX_CONTEXT else text[:MAX_CONTEXT - 1] + '…'


HOOK_FEEDBACK = {'claude-post-edit': ('PostToolUse', post_edit_feedback),
                 'claude-session-start': ('SessionStart', session_start_feedback),
                 'claude-prompt': ('UserPromptSubmit', prompt_feedback)}


def hook_output(text, event='PostToolUse'):
    return {'hookSpecificOutput': {'hookEventName': event, 'additionalContext': text}}


def run_post_edit(stdin=None, stdout=None):
    """`inspan hook claude-post-edit` (run_hook)."""
    return run_hook('claude-post-edit', stdin, stdout)


def _watchdog(gate):
    """A timer that ends the process with exit 0 and no output HOOK_DEADLINE seconds from now, unless the note is being
    written (`gate` held), so a slow repository costs the note and never a host hook timeout."""
    def stop():
        if gate.acquire(blocking=False):
            os._exit(0)
    timer = threading.Timer(HOOK_DEADLINE, stop)
    timer.daemon = True
    timer.start()
    return timer


def run_hook(name, stdin=None, stdout=None):
    """Hook entry point: always returns 0 and writes nothing to stderr (except with INSPAN_DEBUG). Writing to the
    process's own stdout (`stdout` None), it exits 0 silently past HOOK_DEADLINE (`_watchdog`)."""
    gate = threading.Lock()
    timer = _watchdog(gate) if stdout is None else None
    try:
        event, feedback = HOOK_FEEDBACK[name]
        stream = stdin if stdin is not None else sys.stdin.buffer
        data = stream.read(MAX_INPUT + 1)
        if isinstance(data, str):
            data = data.encode('utf-8')
        if not data or len(data) > MAX_INPUT:
            return 0
        text = feedback(json.loads(data.decode('utf-8')))
        if text:
            gate.acquire()  # the watchdog no longer stops the process (it is exiting when it holds the gate)
            out = stdout if stdout is not None else sys.stdout
            try:
                out.write(json.dumps(hook_output(text, event)) + '\n')
                out.flush()
            except OSError:  # a closed stdout: drop the note, and leave nothing for the exit-time flush to fail on
                if stdout is None:
                    os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except BaseException as exc:  # noqa: BLE001 - a hook must never fail the edit
        if isinstance(exc, SystemExit):
            return 0
        if os.environ.get('INSPAN_DEBUG'):
            import traceback
            traceback.print_exc()
    finally:
        if timer is not None:
            timer.cancel()
    return 0


DRAFTS_MS = 300


def _visible_lag(items, query, legacy):
    from ..core.migration import split_lag
    from ..core.inferred_record import standing
    rows, _ = split_lag(items, query, legacy)
    return [row for row in rows if standing(query.nodes.get(row['nodeId'], {})) != 'estimate']


def _drafts_summary(root, query, option, budget_ms):
    from ..core.history import HistoryQuery
    from ..core.draft_age import draft_rows, drafts_digest
    try:
        category = draft_rows(root, query, HistoryQuery(root, index=False), budget_ms=budget_ms, write_cache=False)
        summary = drafts_digest(category)
        if category.get('status') != 'checked' or not summary['due']:
            return None
        return f"Drafts past due: {summary['due']} (oldest {summary['oldest']} ChangeSets): inspan open-items --category drafts{option}"
    except Exception:  # noqa: BLE001 - a hook hint must not fail the session
        return None
