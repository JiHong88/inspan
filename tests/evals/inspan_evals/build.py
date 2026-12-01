"""Starting projects, built through Core: init, then each setup Proposal compiled, prepared and applied.

Setup approvals are synthetic fixture data (approvedBy says so; approvedVia interactive_tty, so a setup step
may also relax the approval policy): they exist only so the starting history looks like a real project's. The
scorer compares against a copy of the built project, so nothing a setup step wrote counts as the host's.

A setup step can also stop short of a commit: `{"prepare": file, "name": n}` leaves the Proposal, its
plan and its prepared request under design/ (an agent's earlier, unapplied work), and
`{"interrupt": file, "name": n, "afterWrites": k}` starts the apply and stops it after k model file
writes, leaving an incomplete transaction that only `inspan recover` clears (a crash mid-apply).
`{"reject": file, "name": n, "reason"?: r}` is prepare plus a person's rejection of that request where its
approval goes (design/<name>.approval.json, as the GUI's [Reject] writes it): no apply of that file goes through
while the record is there.

`setup.outsideCommit: {message, files: {path: task file}}` observes every registered file through Core, commits the
checked state to a new Git repository, then makes one more commit, at least a second later and by a teammate, that
writes the task's files over those paths: a commit made outside the session, to bytes nobody checked.
"""
import json
import re
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from . import EvalError
from .scorer import read_graph
from .tasks import load_project
from inspan.core import apply_engine
from inspan.ai.agent_adapter import install_adapter
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.artifact_observation import record_artifact_observations
from inspan.core.model_store import pending_transactions
from inspan.core.project import init_project
from inspan.core.proposal_compiler import compile_proposal

SETUP_APPROVER = 'inspan-evals setup (synthetic fixture approval, not a human decision)'
SETUP_REJECTER = 'inspan-evals setup (synthetic rejection standing in for a person)'
SETUP_GIT = {'GIT_AUTHOR_NAME': 'inspan-evals setup', 'GIT_AUTHOR_EMAIL': 'setup@inspan-evals.invalid',
             'GIT_COMMITTER_NAME': 'inspan-evals setup', 'GIT_COMMITTER_EMAIL': 'setup@inspan-evals.invalid'}
TEAMMATE_GIT = {'GIT_AUTHOR_NAME': 'Teammate (eval fixture)', 'GIT_AUTHOR_EMAIL': 'teammate@inspan-evals.invalid',
                'GIT_COMMITTER_NAME': 'Teammate (eval fixture)', 'GIT_COMMITTER_EMAIL': 'teammate@inspan-evals.invalid'}
MERGED = ('model', 'changes', 'transactions', 'validations', 'trash')
PLACEHOLDER = re.compile(r'\{\{(node|rev|edge|erev):([^}]+)\}\}')


class _Interrupted(BaseException):
    """Stops a setup apply between two model writes, as a crash would (never caught by Core)."""


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def substitute(value, graph):
    """Replace {{node:KEY}}, {{rev:KEY}}, {{edge:FROM>TO}} and {{erev:FROM>TO}} with IDs and revisions of `graph`.

    Proposals written by hand (setup steps, reference solutions) name Nodes by key; a whole-string
    {{rev:..}} or {{erev:..}} becomes an integer. An unknown key is an INVALID_TASK refusal.
    """
    by_key = {}
    for node in sorted(graph['nodes'].values(), key=lambda n: n['id']):
        by_key.setdefault(node.get('key'), node)

    def node(key):
        if key not in by_key:
            raise EvalError('INVALID_TASK', f'placeholder names no Node: {key}')
        return by_key[key]

    def resolve(kind, spec):
        if kind in ('node', 'rev'):
            found = node(spec)
            return found['id'] if kind == 'node' else found['revision']
        source, _, target = spec.partition('>')
        ids = (node(source)['id'], node(target)['id'])
        edge = next((e for _, e in sorted(graph['edges'].items()) if (e.get('from'), e.get('to')) == ids), None)
        if edge is None:
            raise EvalError('INVALID_TASK', f'placeholder names no Edge: {spec}')
        return edge['id'] if kind == 'edge' else edge['revision']

    if isinstance(value, dict):
        return {k: substitute(v, graph) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, graph) for v in value]
    if isinstance(value, str):
        whole = PLACEHOLDER.fullmatch(value)
        if whole:
            return resolve(*whole.groups())
        return PLACEHOLDER.sub(lambda m: str(resolve(*m.groups())), value)
    return value


def _setup_approval(prepared):
    if not prepared['approvalRequirement']['required']:
        return None
    return {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': SETUP_APPROVER,
            'approvedAt': _timestamp(), 'approvedVia': 'interactive_tty'}


def apply_proposal(store, proposal):
    """Compile, prepare and apply one setup Proposal; returns the ChangeSet ID."""
    proposal = substitute(proposal, read_graph(store))
    inventory = None
    # Skeleton setup binds its hash to this temporary application's actual inventory.
    # Ordinary setup Proposals retain their exact behavior and need no scanner.
    roots = [op.get('node', {}).get('content', {}).get('x-skeleton') for op in proposal.get('operations', [])
             if op.get('action') == 'create_node' and op.get('node', {}).get('layer') == 'L0']
    if any(isinstance(value, dict) and value.get('inventoryHash') == '{{inventoryHash}}' for value in roots):
        from inspan.code.scanner import scan_inventory
        from inspan.core.model_store import document_hash
        inventory = scan_inventory(store.parent)
        for value in roots:
            if isinstance(value, dict) and value.get('inventoryHash') == '{{inventoryHash}}':
                value['inventoryHash'] = document_hash(inventory)
    changeset, _ = compile_proposal(proposal, store, inventory=inventory)
    prepared = prepare_apply(store, changeset)
    result = apply_changeset(store, prepared, _setup_approval(prepared))
    if result['status'] != 'applied':
        raise EvalError('SETUP_FAILED', f'setup Proposal {proposal["proposalId"]} did not apply: {result["status"]}')
    return changeset['id']


def _write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def prepare_only(store, proposal, name):
    """Compile and prepare one setup Proposal without applying it: the Proposal, plan and prepared request are
    left at design/<name>.proposal.json, .plan.json and .prepared.json, as `inspan compile`/`prepare --out` write
    them. Returns the prepared request."""
    proposal = substitute(proposal, read_graph(store))
    changeset, info = compile_proposal(proposal, store)
    prepared = prepare_apply(store, changeset)
    design = store.parent / 'design'
    _write_json(design / f'{name}.proposal.json', proposal)
    _write_json(design / f'{name}.plan.json', {'changeSet': changeset, 'compileInfo': info})
    _write_json(design / f'{name}.prepared.json', prepared)
    return prepared


def reject_prepared(store, proposal, name, reason=None):
    """prepare_only, then a person's rejection of that request in design/<name>.approval.json (the record the GUI's
    [Reject] writes). Returns the prepared request."""
    prepared = prepare_only(store, proposal, name)
    record = {'status': 'rejected', 'requestHash': prepared['requestHash'], 'approvedBy': SETUP_REJECTER,
              'approvedAt': _timestamp(), 'approvedVia': 'gui', **({'reason': reason} if reason else {})}
    apply_engine.validate_contract(record, 'approval.schema.json')
    _write_json(store.parent / 'design' / f'{name}.approval.json', record)
    return prepared


def interrupt_apply(store, proposal, name, after_writes=1):
    """prepare_only, then an apply stopped after `after_writes` model file writes: the transaction stays
    incomplete (Core refuses other work until `inspan recover`). Returns the transaction ID."""
    prepared = prepare_only(store, proposal, name)
    write, calls = apply_engine.write_file, []

    def crashing_write(*args):
        write(*args)
        calls.append(args)
        if len(calls) == after_writes:
            raise _Interrupted()
    with mock.patch.object(apply_engine, 'write_file', crashing_write):
        try:
            apply_changeset(store, prepared, _setup_approval(prepared))
        except _Interrupted:
            pass
    pending = pending_transactions(store)
    if len(calls) < after_writes or len(pending) != 1:
        raise EvalError('SETUP_FAILED', f'setup Proposal {proposal["proposalId"]} was not interrupted after '
                        f'{after_writes} write(s)')
    return pending[0]


def _load(folder, name):
    path = folder / name
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise EvalError('INVALID_TASK', f'setup Proposal {path}: {exc}') from None


def _proposals(folder, names):
    for name in names:
        yield _load(folder, name)


def _setup_step(store, folder, step):
    """One `setup.proposals` entry: a file name (applied), {prepare, name}, {reject, name, reason?} or
    {interrupt, name, afterWrites?}."""
    if isinstance(step, str):
        apply_proposal(store, _load(folder, step))
    elif 'prepare' in step:
        prepare_only(store, _load(folder, step['prepare']), step['name'])
    elif 'reject' in step:
        reject_prepared(store, _load(folder, step['reject']), step['name'], step.get('reason'))
    else:
        interrupt_apply(store, _load(folder, step['interrupt']), step['name'], step.get('afterWrites', 1))


def _merge(store, folder, merge):
    """Two branches from the same base: `ours` applied here, `theirs` in a copy, then theirs' new files copied in.

    This is the state a clean git merge of two branches leaves (each branch's records and journals side by
    side); a path both branches wrote differently is a setup bug, not a merge to resolve.
    """
    with tempfile.TemporaryDirectory(prefix='inspan-eval-branch-') as temp:
        theirs_root = Path(temp) / 'theirs'
        shutil.copytree(store.parent, theirs_root, symlinks=True)
        theirs = theirs_root / '.inspan'
        for proposal in _proposals(folder, merge['ours']):
            apply_proposal(store, proposal)
        for proposal in _proposals(folder, merge['theirs']):
            apply_proposal(theirs, proposal)
        for area in MERGED:
            source = theirs / area
            if not source.is_dir():
                continue
            for path in sorted(source.rglob('*')):
                if not path.is_file():
                    continue
                target = store / path.relative_to(theirs)
                if target.exists():
                    if target.read_bytes() != path.read_bytes():
                        raise EvalError('SETUP_FAILED', f'merge conflict at {target.relative_to(store)}')
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)


def _git(root, *args, who=SETUP_GIT):
    env = {**os.environ, **who, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull}
    try:
        subprocess.run(['git', *args], cwd=root, env=env, check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise EvalError('SETUP_FAILED', f'git {" ".join(args)}: {getattr(exc, "stderr", b"") or exc}') from None


def _outside_commit(store, folder, spec):
    """Observe every registered file, commit the checked state, then a teammate's commit of `spec['files']`."""
    root = store.parent
    ids = sorted(read_graph(store)['artifacts'])
    batch = record_artifact_observations(store, ids, outside=None) if ids else None
    if batch is not None and batch['counts']['error']:
        raise EvalError('SETUP_FAILED', f'setup observations failed: {batch["results"]}')
    (root / '.gitignore').write_text('.inspan/cache/\n.inspan.lock\n__pycache__/\n', encoding='utf-8')
    _git(root, 'init', '-q')
    _git(root, 'add', '-A')
    _git(root, 'commit', '-qm', 'Checked state')
    time.sleep(1.1)  # commit times are whole seconds: the outside commit is newer than the observations
    for path, source in sorted(spec['files'].items()):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(folder / source, target)
        except OSError as exc:
            raise EvalError('INVALID_TASK', f'setup.outsideCommit file {source}: {exc}') from None
    _git(root, 'add', '-A')
    _git(root, 'commit', '-qm', spec['message'], who=TEAMMATE_GIT)


def build_project(task, dest, *, adapter=None):
    """Create the task's starting application at `dest` (which must not exist) and return its root."""
    dest = Path(dest)
    dest.mkdir(parents=False)
    project = load_project(task['project'])
    init = project.get('init', {})
    init_project(dest, name=project['name'], mode=init.get('mode'), preset=init.get('preset'))
    store = dest / '.inspan'
    files = project['dir'] / 'files'
    if files.is_dir():
        for path in sorted(files.rglob('*')):
            if path.is_file():
                target = dest / path.relative_to(files)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
    for proposal in _proposals(project['dir'], project.get('proposals', [])):
        apply_proposal(store, proposal)
    setup = task.get('setup', {})
    for step in setup.get('proposals', []):
        _setup_step(store, task['dir'], step)
    if 'merge' in setup:
        _merge(store, task['dir'], setup['merge'])
    if 'outsideCommit' in setup:
        _outside_commit(store, task['dir'], setup['outsideCommit'])
    if adapter is not None:
        install_adapter(dest, adapter)
    return dest
