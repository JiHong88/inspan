"""GET /api/pending: prepared requests in the project's design folder that wait for a person. Read-only.

`inspan change` leaves NAME.prepared.json next to its Proposal under <app>/design/ (or in <app>/design/) when the
request needs approval; `inspan prepare --out` may leave a prepared.json there too. A person who did not run
the command (the business owner the AI worked for) finds them here: the Overview draws this answer as a card
at its top while it is not empty. Each item says when it was prepared, the Proposal's summary, the operations
counted by kind (request_summary.operation_counts; the page has the words), whether approval is required, and
the one line the person copies into their own terminal: `inspan apply PREPARED --approve` (with the approval
file `inspan change` names), `inspan apply PREPARED --approval FILE` when a person's approval of this request is
already there (`reusable`), or the plain apply line when no approval is required.

What is read, and nothing else: the names in <app>/design/ and in each folder directly below it (links are
not followed; the review tab's work folder is left out, its batches are listed there and counted here as
`reviewOpen`), at most SCAN_NAMES names; then the files named *.prepared.json or prepared.json, newest first,
each up to FILE_BYTES, parsed again only when their size, time or inode changed. A file whose ChangeSet is in the
history (`applied`) is not counted against READ_FILES: the AI leaves every prepared file behind, so applied ones
pile up and would push an older request that still waits out of the newest READ_FILES. The reading stops at
READ_FILES files that are not applied, or once READ_BYTES of files not read before were read (an answer that
stops there is `cut`; the next answer goes on from what it kept). Of a request that would be listed, the approval
file next to it (`approval_path`) is opened when it is there, up to DECISION_BYTES: a `rejected` record of the
same requestHash (the GUI's [Reject], gui.approve) skips the request. Nothing is written, approved or applied here;
the person's own approval, apply and rejection from the card are gui.approve's.

A file is listed only when it is a prepared_apply request of this project, unchanged since prepare (its
requestHash), whose ChangeSet is not in the model's history, that still rebuilds to itself on the model as it is
(apply_engine.request_holds, the test apply makes; `stale` otherwise, read again once per snapshot) and that
nobody rejected. Every other file is counted by reason (`skipped`), and the first SKIPPED_SHOWN are named.
"""
from datetime import datetime, timezone
import itertools
import json
import os
from pathlib import Path
import shlex
import stat

from . import api as gui_api
from . import sessions as gui_sessions
from ..core.prepared_requests import decision_path, rejection_of
from ..core.apply_engine import ApplyError, request_holds, validate_contract
from ..core.model_store import document_hash, StoreError
from ..core.request_summary import operation_counts, shown

SCAN_NAMES = 4000  # names looked at in design/ and the folders below it
READ_FILES = 100  # prepared files not applied that are read, the newest first (applied ones are not counted)
READ_BYTES = 64 * 1024 * 1024  # bytes of files not read before that one answer reads at most (at least one file)
FILE_BYTES = 32 * 1024 * 1024  # a prepared file larger than this is skipped (too_large)
SHOWN = 10  # items the answer carries; `total` counts them all
SKIPPED_SHOWN = 5  # skipped files the answer names
SUMMARY_CHARS = 200  # the Proposal's summary, cut
PENDING_BYTES = 16384  # bytes the body of GET /api/pending has at most
DECISION_BYTES = 64 * 1024  # an approval file larger than this is not read (state `other`)
REUSED_VIA = ('gui', 'interactive_tty')  # approvals of the same requestHash a person left that applying uses
REASONS = ('applied', 'stale', 'changed', 'rejected', 'other_project', 'other_kind', 'unreadable', 'too_large')


def is_prepared(name):
    return name == 'prepared.json' or (name.endswith('.prepared.json') and len(name) > len('.prepared.json'))


def _scan(ctx):
    """(prepared files as (path, stat), cut) under <app>/design/ and one folder level below, no link followed."""
    design = ctx.app / 'design'
    try:
        if not stat.S_ISDIR(os.lstat(design).st_mode):
            return [], False
    except OSError:
        return [], False
    work = os.path.normcase(str(ctx.work_dir.absolute()))
    found, folders, seen = [], [design], 0
    for folder in folders:
        try:
            with os.scandir(folder) as names:  # at most the names left to look at, plus one to know there are more
                entries = list(itertools.islice(names, SCAN_NAMES - seen + 1))
        except OSError:
            continue
        for entry in sorted(entries, key=lambda item: item.name):
            seen += 1
            if seen > SCAN_NAMES:
                return found, True
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode):
                if folder == design and not entry.name.startswith('.') and os.path.normcase(entry.path) != work:
                    folders.append(Path(entry.path))
            elif stat.S_ISREG(info.st_mode) and is_prepared(entry.name):
                found.append((Path(entry.path), info))
    return found, False


def load(path, info):
    """(document, None) of one prepared_apply file unchanged since prepare, or (document or None, skip reason)."""
    if info.st_size > FILE_BYTES:
        return None, 'too_large'
    try:
        with open(path, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None, 'unreadable'
            document = json.loads(stream.read(FILE_BYTES + 1).decode('utf-8'))
    except (OSError, ValueError, RecursionError):
        return None, 'unreadable'
    if not isinstance(document, dict):
        return None, 'unreadable'
    if document.get('kind') != 'prepared_apply':
        return document, 'other_kind'
    change_set = document.get('changeSet')
    requirement = document.get('approvalRequirement')
    request = document.get('requestHash')
    if not isinstance(change_set, dict) or not isinstance(requirement, dict) or not isinstance(request, str):
        return None, 'unreadable'
    try:
        if document_hash({key: value for key, value in document.items() if key != 'requestHash'}) != request:
            return document, 'changed'
    except (TypeError, ValueError):
        return None, 'unreadable'
    return document, None


def kept(document):
    """What the list keeps of a prepared request that load() took."""
    change_set, requirement = document['changeSet'], document['approvalRequirement']
    trigger = change_set.get('trigger') if isinstance(change_set.get('trigger'), dict) else {}
    return {'projectRoot': document.get('projectRoot'), 'changeSetId': change_set.get('id'),
            'requestHash': document['requestHash'],
            'summary': shown(trigger.get('reason') or '', SUMMARY_CHARS),
            'proposalId': trigger.get('targetId') if trigger.get('entity') == 'external' else None,
            'counts': operation_counts(change_set.get('operations') if isinstance(change_set.get('operations'), list) else []),
            'required': person_approves(requirement),
            'impactCount': len(document.get('impacts')) if isinstance(document.get('impacts'), list) else 0}


def person_approves(requirement):
    """Whether a person applying this request here approves it: approval is required, or deferred review
    (approval.deferral `deferred`) would apply it unreviewed. A person who applies it from the card approves it, so it
    does not wait in the deferred-review queue afterwards."""
    deferral = requirement.get('deferral')
    return requirement.get('required') is True or (isinstance(deferral, dict) and deferral.get('status') == 'deferred')


def _read(path, info):
    """What is kept of one prepared file: its listed fields, or {'skip': reason}."""
    document, reason = load(path, info)
    return {'skip': reason} if reason is not None else kept(document)


def _held(ctx, path, record, snapshot_hash, document=None, info=None):
    """Whether the request still rebuilds to itself on the model (apply_engine.request_holds), once per snapshot.

    The document is read again from `path` when the caller does not hold it; a file that no longer loads, or a
    model that cannot be read, counts as held: apply checks it under its lock.
    """
    memo = record.setdefault('held', {})
    if snapshot_hash not in memo:
        if document is None:
            try:
                document, reason = load(path, info if info is not None else os.lstat(path))
            except OSError:
                return True
            if reason is not None:
                return True
        try:
            held = request_holds(ctx.store, document)
        except (OSError, StoreError, ValueError):
            return True  # not checked: apply checks it under its lock
        memo.clear()
        memo[snapshot_hash] = held
    return memo[snapshot_hash]


def when(info):
    return datetime.fromtimestamp(info.st_mtime, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def approval_path(path):
    """The approval file of a prepared file: the one `inspan change` names (NAME.approval.json next to
    NAME.prepared.json); a prepared.json keeps apply's default, approval.json next to it. One rule with the
    terminal's (prepared_requests.decision_path), which also finds a person's rejection there (refuse_rejected)."""
    return decision_path(path)


def read_decision(path):
    """The approval file next to a prepared file: None when nothing is there, {'state': 'other'} when what is there
    is no approval record (a link, a folder, too large, not JSON, not approval.schema.json), else the record's
    {'state': its status, 'requestHash', 'approvedBy', 'approvedAt', 'approvedVia', 'reason', 'record'}."""
    target = approval_path(path)
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        return None
    except OSError:
        return {'state': 'other'}
    if not stat.S_ISREG(info.st_mode) or info.st_size > DECISION_BYTES:
        return {'state': 'other'}
    try:
        with open(target, 'rb') as stream:
            record = json.loads(stream.read(DECISION_BYTES + 1).decode('utf-8'))
        validate_contract(record, 'approval.schema.json')
    except (OSError, ValueError, RecursionError, ApplyError):
        return {'state': 'other'}
    return {'state': record['status'], 'record': record,
            **{key: record.get(key) for key in ('requestHash', 'approvedBy', 'approvedAt', 'approvedVia', 'reason')}}


def rejected(path, request_hash):
    """Whether a person's rejection stops this request (prepared_requests.rejection_of, the rule `apply` and `change` use):
    any rejection in NAME.approval.json, one of this requestHash in a shared approval.json. It leaves the list."""
    return rejection_of(path, request_hash) is not None


def reusable(decision, request_hash):
    """Whether the approval file (read_decision) holds an approval of this requestHash a person left (at a
    terminal, or in the GUI's review panel) that applying uses instead of a new one."""
    return (decision is not None and decision['state'] == 'approved' and decision.get('requestHash') == request_hash
            and decision.get('approvedVia') in REUSED_VIA)


def command(ctx, path, required, reuse=False):
    """The line a person copies: apply --approve asks the name and `yes <hash8>` in their own terminal. With an
    approval a person already left for this request (`reuse`, a GUI apply that failed after recording it) the line
    applies with that file: apply --approve takes only one typed at a terminal."""
    project = ['--project', shlex.quote(str(ctx.app))]
    if not required:
        return ' '.join(['inspan', 'apply', shlex.quote(str(path)), *project])
    if reuse:
        return ' '.join(['inspan', 'apply', shlex.quote(str(path)), '--approval', shlex.quote(str(approval_path(path))), *project])
    approval = [] if path.name == 'prepared.json' else ['--approval', shlex.quote(str(approval_path(path)))]
    return ' '.join(['inspan', 'apply', shlex.quote(str(path)), '--approve', *approval, *project])


def _review_open(ctx, cache):
    """Review batches still open (or to prepare again) in the work folder; None when the folder cannot be read."""
    try:
        state = gui_sessions.work_state(ctx, cache)
    except Exception:  # noqa: BLE001 - the review tab says what is wrong with its folder; this count is a hint
        return None
    return sum(1 for view in state.sessions if view['state'] in gui_sessions.HOLDING_STATES)


def waiting(ctx, path, found, cache, store=None, *, document=None, info=None):
    """None while a prepared request that load() took still waits, else why it does not: other_project, applied,
    stale (it no longer rebuilds to itself: apply would answer PRECONDITION_CONFLICT) or rejected (the approval file
    next to it rejects this requestHash). `document` or `info` saves reading the file again for the stale test."""
    store = store if store is not None else os.path.normcase(str(ctx.store.resolve()))
    root = found['projectRoot']
    if not isinstance(root, str) or os.path.normcase(str(Path(root).resolve())) != store:
        return 'other_project'
    if f'changes/{found["changeSetId"]}.json' in cache.change_paths:
        return 'applied'
    if not _held(ctx, path, found, cache.snapshot_hash, document, info):
        return 'stale'
    if rejected(path, found['requestHash']):
        return 'rejected'
    return None


def pending_payload(ctx):
    cache = ctx.cache.current()
    files, cut = _scan(ctx)
    files.sort(key=lambda item: (-item[1].st_mtime_ns, str(item[0])))
    memo = getattr(ctx, 'pending_files', None)
    if memo is None:
        memo = ctx.pending_files = {}
    kept, store = {}, os.path.normcase(str(ctx.store.resolve()))
    items, skipped, counts = [], [], dict.fromkeys(REASONS, 0)
    counted = spent = 0  # files read that are not applied; bytes of files not read before
    for path, info in files:
        if counted >= READ_FILES:
            cut = True
            break
        key = (info.st_mtime_ns, info.st_size, info.st_ino)
        record = memo.get(path)
        if record is None or record[0] != key:
            if info.st_size <= FILE_BYTES:  # a larger file is too_large without being read
                if spent and spent + info.st_size > READ_BYTES:
                    cut = True
                    break
                spent += info.st_size
            record = (key, _read(path, info))
        kept[path] = record
        found = record[1]
        reason = found.get('skip')
        if reason is None:
            reason = waiting(ctx, path, found, cache, store, info=info)
        if reason != 'applied':
            counted += 1
        if reason is not None:
            counts[reason] += 1
            if reason != 'applied' and len(skipped) < SKIPPED_SHOWN:
                skipped.append({'path': str(path), 'reason': reason})
            continue
        reuse = found['required'] and reusable(read_decision(path), found['requestHash'])
        items.append({'path': str(path), 'name': path.relative_to(ctx.app).as_posix(), 'preparedAt': when(info),
                      'summary': found['summary'], 'proposalId': found['proposalId'],
                      'changeSetId': found['changeSetId'], 'hash8': found['requestHash'][:8],
                      'counts': found['counts'], 'impactCount': found['impactCount'],
                      'approvalRequired': found['required'], 'command': command(ctx, path, found['required'], reuse)})
    ctx.pending_files = kept
    answer = {'result': {'items': items[:SHOWN], 'total': len(items), 'skipped': skipped, 'skippedCounts': counts,
                         'cut': cut, 'reviewOpen': _review_open(ctx, cache), 'folder': str(ctx.app / 'design')},
              'gui': {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'edit': ctx.edit}}
    deferred = _deferred(ctx, cache)
    if deferred is not None:  # only while deferred review is on or something deferred is open
        answer['result']['deferred'] = deferred
    while len(gui_api.json_body(answer)) > PENDING_BYTES and answer['result']['items']:
        answer['result']['items'].pop()  # `total` still counts it; the card says how many are not shown
        answer['result']['cut'] = True
    while deferred is not None and len(gui_api.json_body(answer)) > PENDING_BYTES and deferred['items']:
        deferred['items'].pop()  # `total` still counts it
    return answer


def _deferred(ctx, cache):
    """The deferred-review section (gui_deferred.deferred_block) on the server's history, or None; a history that
    cannot be read leaves the section out (GET /api/deferred says why)."""
    from . import deferred as gui_deferred  # late: it imports the CLI modules this one does
    history = getattr(ctx, 'history', None)
    try:
        return gui_deferred.deferred_block(ctx, history.current(cache.snapshot_hash) if history is not None else None)
    except (OSError, ValueError):
        return None
