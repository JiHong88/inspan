"""The review queue, write side: prepared batches (sessions) and defers under the work folder.

On a server started with `inspan gui` (not `--read-only`) a person sends the decisions of the tray. `create_session`
(POST /api/review/sessions) checks every decision, builds a review Proposal, runs Core's compile and
prepare, and only then writes one session folder; `abandon_session` (POST .../abandon) and
`save_defers` (POST /api/review/defers) each write one file. `sessions_payload` and `session_payload`
(GET) read the folder on any server. Approval and apply are not here: a person runs `inspan approve`
and `inspan apply` in a terminal, and the server never reads or writes the session's approval.json (the pending card's decisions, gui.approve, write next to
the prepared files under design/, never in a session folder).

What is written: only new files under the work folder (`--work-dir`, default `<app>/design/gui/`),
each by exclusive creation, never rewritten. No model record is written here; compile and prepare
write nothing but Core's derived caches.

    <work folder>/<session id>/draft.json      the decisions as sent
    <work folder>/<session id>/proposal.json   the review Proposal
    <work folder>/<session id>/plan.json       what `inspan compile --out` writes
    <work folder>/<session id>/prepared.json   what `inspan prepare --out` writes
    <work folder>/<session id>/session.json    written last: what the list, the states and the card are read from
    <work folder>/<session id>/abandon.json    the batch was abandoned
    <work folder>/defers/<time>-<8 hex>.json   one request of defers and undefers

A folder without a readable session.json is not a session: it is in no list and holds no Edge.
A record counts only when the fields the card and the states read are there and of their type, so one
damaged file never turns a read into an error. A session folder, `defers` or a record file that is a link
is not read.

A session's state is computed on every read, the first that fits: applied (its ChangeSet is in the
model's history), abandoned (abandon.json), superseded (another session names it), needs_re_prepare
(prepared.json no longer rebuilds to itself on the model, apply_engine.request_holds: apply would answer
PRECONDITION_CONFLICT), open. A session
holds its Edges while it is open or needs re-prepare: they leave the queue, and the overlap and cycle
checks count them.

Four choices live here, each in one place:
`BATCH_DECISIONS` (a defer is not a batch decision), `DEFER_MAX`, `DEFER_FILES_MAX` and `defer_name`;
`HOLDING_STATES`; `APPROVER_PLACEHOLDER`; `SESSION_STATES` and `session_notes`.

The server serializes requests with CORE_GATE and its seven write routes (the three here, the pending card's two in
gui.approve and the deferred-review two in gui.deferred) with its write gate, so nothing here needs a lock.
"""
from collections import deque
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import stat

from . import api as gui_api
from ..core.apply_engine import ApplyError, describe_stale, prepare_apply, request_holds, validate_contract
from ..cli.main import CLIError, encode_json, write_output_bytes
from ..core.query import NotFoundError
from ..core.resources import SCHEMA_VERSION
from ..core.graph_traversal import confirmed_dependencies
from ..core.model_store import StoreError
from ..core.proposal_compiler import CompileError, compile_proposal, cycle_edges, cycle_path

REVIEW_BATCH_MAX = 50  # decisions one prepared batch may hold; the summary carries it so the page uses the same number
BATCH_DECISIONS = ('confirm', 'reject', 'reopen')  # what counts toward the limit and enters a Proposal; a defer does not
STATUS_BEFORE = {'confirm': 'suggested', 'reject': 'suggested', 'reopen': 'rejected'}
STATUS_AFTER = {'confirm': 'confirmed', 'reject': 'rejected', 'reopen': 'suggested'}
OPERATION_REASON = {'confirm': 'GUI 검토 확정', 'reject': 'GUI 검토 거절', 'reopen': 'GUI 검토 재개'}
DEFER_ACTIONS = ('defer', 'undefer')
DEFER_MAX = 1000  # items one defers request may hold
DEFER_FILES_MAX = 5000  # record files `defers/` may hold: every review request lists them, so one more is refused (DEFERS_FULL)
NOTE_CHARS = 490  # one note per decision; `gui:note:` plus the note fits a sourceRefs item (500)
SESSION_STATES = ('open', 'needs_re_prepare', 'applied', 'abandoned', 'superseded')  # five, no "check again" state
HOLDING_STATES = ('open', 'needs_re_prepare')  # sessions whose Edges are out of the queue and count for overlap and cycles
APPROVER_PLACEHOLDER = '<name>'  # the copied approve line names no approver; the person types it in the terminal
EXPLICIT_APPROVAL = {'configKey': 'approval.requiresExplicitApprovalForOperations',
                     'operationTypes': ['edge.confirm', 'edge.update']}  # what a review batch is, to Core's approval policy
SESSION_PAGE = 50  # sessions one page of the list carries at most
SESSION_FILES = ('draft.json', 'proposal.json', 'plan.json', 'prepared.json', 'session.json')  # in the order they are written
ABANDON_FILE = 'abandon.json'
DEFERS_FOLDER = 'defers'
SESSION_ID = re.compile(r'[A-Za-z0-9_-]{3,57}')  # prop_guirev_<id> fits a proposalId; a folder name on every system
EDGE_ID = re.compile(r'[A-Za-z0-9_-]{3,80}')  # as gui_server.ID
DEFER_FILE = re.compile(r'\d{8}T\d{12}Z-[0-9a-f]{8}\.json')
RECORD_BYTES = 4 * 1024 * 1024  # a session.json or defers file larger than a request body is not one the server wrote
MAX_REVISION = 2 ** 53
ID_ATTEMPTS = 8
RELATED = 'related_to'
NODE_FIELDS = ('id', 'key', 'title', 'layer')  # what a card row keeps of each end Node
SESSION_KEYS = ('schemaVersion', 'kind', 'id', 'createdAt', 'proposalId', 'changeSetId', 'requestHash', 'supersedes', 'decisions',
                'approvalRequirement', 'impactCount')  # the fields of session.json, in the order they are written
DECISION_TEXT = ('operationId', 'type', 'statusBefore', 'statusAfter')  # the text fields of a row of session.json besides its IDs
MOMENT = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}Z')  # a defers record's `recordedAt`


class ReviewError(CLIError):
    """An error of the review routes whose body carries more than a code and a message (`fields`)."""

    def __init__(self, code, message, **fields):
        super().__init__(code, message)
        self.fields = fields

    def as_dict(self):
        return {**super().as_dict(), **self.fields}


# --- time and names: the only two things here that are not a function of the request and the files ---------

def utc_now():
    return datetime.now(timezone.utc)


def new_token():
    return secrets.token_hex(4)


def session_name(moment, token):
    """`20261110T013000Z-1a2b3c4d`: no `:` and no `.`, so it is a folder name on Windows too."""
    return f'{moment:%Y%m%dT%H%M%SZ}-{token}'


def defer_name(moment, token):
    """`defers/<UTC yyyymmddThhmmssffffffZ>-<8 hex>.json`, one file per request."""
    return f'{moment:%Y%m%dT%H%M%S%fZ}-{token}.json'


def _stamp(moment, precision='seconds'):
    return moment.isoformat(timespec=precision).replace('+00:00', 'Z')


def record_moment(now, last):
    """The time a new defers record carries: `now`, or one microsecond after `last` when the clock is not past it.

    `last` is the latest `recordedAt` in `defers/` (None without a record). "The latest record decides"
    then follows the order of the requests whatever the clock does: set back, the same microsecond twice,
    or a record whose time lies ahead (it is overtaken, not obeyed until the clock reaches it).
    """
    return now if last is None else max(now, _moment(last) + timedelta(microseconds=1))


# --- request bodies: every field is checked before anything is read from the model ---------------------

def _fields(value, name, allowed):
    if not isinstance(value, dict):
        raise ValueError(f'{name} must be a JSON object')
    unknown = sorted(str(key)[:40] for key in set(value) - set(allowed))
    if unknown:
        raise ValueError(f'unknown {name} fields: {", ".join(unknown[:5])}')
    return value


def _rows(value, name, most):
    if not isinstance(value, list):
        raise ValueError(f'{name} must be a list')
    if not 1 <= len(value) <= most:
        raise ValueError(f'{name} must hold 1..{most} items; this request has {len(value)}')
    return value


def _edge_id(value):
    if not isinstance(value, str) or not EDGE_ID.fullmatch(value):
        raise ValueError('edgeId must be an Edge ID')
    return value


def _revision(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_REVISION:
        raise ValueError('revision must be the revision of the Edge that was shown, an integer from 1')
    return value


def _note(value):
    """A note as it is stored: None for none or blank, else the text without the white space around it."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > NOTE_CHARS:
        raise ValueError(f'note must be text of at most {NOTE_CHARS} characters')
    try:
        value.encode('utf-8')
    except UnicodeEncodeError:
        raise ValueError('note must be text that can be stored as UTF-8') from None
    return value.strip() or None


def _note_at(value, name, index):
    """`_note` for the item at `index` of the request's list `name`: a refusal says where the note stands (`at`)."""
    try:
        return _note(value)
    except ValueError as exc:
        raise ReviewError('INVALID_INPUT', str(exc), at={'list': name, 'index': index, 'field': 'note'}) from None


def _choice(value, allowed, name):
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f'{name} must be one of: {", ".join(allowed)}')
    return value


def parse_batch(body):
    """(decisions, supersedes) of a POST /api/review/sessions body, or INVALID_INPUT."""
    body = _fields(body, 'request', ('decisions', 'supersedes'))
    decisions = []
    for index, item in enumerate(_rows(body.get('decisions'), 'decisions', REVIEW_BATCH_MAX)):
        item = _fields(item, 'decision', ('edgeId', 'decision', 'revision', 'note'))
        if item.get('decision') in DEFER_ACTIONS:
            raise ValueError('a defer is not a decision of a batch; save defers with POST /api/review/defers')
        decisions.append({'edgeId': _edge_id(item.get('edgeId')), 'decision': _choice(item.get('decision'), BATCH_DECISIONS, 'decision'),
                          'revision': _revision(item.get('revision')), 'note': _note_at(item.get('note'), 'decisions', index)})
    supersedes = body.get('supersedes')
    if supersedes is not None and (not isinstance(supersedes, str) or not SESSION_ID.fullmatch(supersedes)):
        raise ValueError('supersedes must be the ID of a session')
    return decisions, supersedes


def parse_defers(body):
    """The items of a POST /api/review/defers body, or INVALID_INPUT."""
    body = _fields(body, 'request', ('items',))
    items = []
    for index, item in enumerate(_rows(body.get('items'), 'items', DEFER_MAX)):
        item = _fields(item, 'item', ('edgeId', 'revision', 'action', 'note'))
        items.append({'edgeId': _edge_id(item.get('edgeId')), 'revision': _revision(item.get('revision')),
                      'action': _choice(item.get('action'), DEFER_ACTIONS, 'action'), 'note': _note_at(item.get('note'), 'items', index)})
    return items


# --- the work folder: its records, read again only where the listing shows a change ---------------------

def _is_folder(path):
    """Whether a folder that is no link is at `path`."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def _lstat(path):
    """(mtime, size, whether it is a regular file that is no link) of what is at `path`, or None when nothing is."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size, stat.S_ISREG(info.st_mode))


def _document(path):
    """The JSON object a record file holds, or None for anything else (too large, cut short, another shape)."""
    try:
        with open(path, 'rb') as stream:
            raw = stream.read(RECORD_BYTES + 1)
        value = json.loads(raw.decode('utf-8')) if len(raw) <= RECORD_BYTES else None
    except (OSError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _is(value, kind):
    return isinstance(value, kind) and not isinstance(value, bool)


def _note_ok(item):
    return 'note' in item and (item['note'] is None or isinstance(item['note'], str))


def _node(value):
    """An end Node as a session record holds it, with exactly NODE_FIELDS, or None."""
    if not isinstance(value, dict) or not all(isinstance(value.get(key), str) for key in NODE_FIELDS):
        return None
    return {key: value[key] for key in NODE_FIELDS}


def _decision(item):
    """One row of a session record with the fields the card reads, each of its type, or None."""
    if not isinstance(item, dict):
        return None
    source, target = _node(item.get('from')), _node(item.get('to'))
    if not (isinstance(item.get('edgeId'), str) and item.get('decision') in BATCH_DECISIONS and _is(item.get('revision'), int)
            and _note_ok(item) and all(isinstance(item.get(key), str) for key in DECISION_TEXT)
            and source is not None and target is not None):
        return None
    return {**{key: item[key] for key in ('edgeId', 'decision', 'revision', 'note', 'operationId', 'type')},
            'from': source, 'to': target, 'statusBefore': item['statusBefore'], 'statusAfter': item['statusAfter']}


def session_record(name, document):
    """The session.json of folder `name` as a copy with the fields the card and the states read, else None.

    Each field is checked for its type only, so a damaged record is no session and never turns a read into
    an error. `approvalRequirement` is Core's object and is kept as it is, provided it can be sent as JSON.
    """
    if not isinstance(document, dict) or any(key not in document for key in SESSION_KEYS):
        return None
    if document['kind'] != 'gui_review_session' or document['id'] != name:
        return None
    supersedes, requirement, decisions = document['supersedes'], document['approvalRequirement'], document['decisions']
    if not (all(isinstance(document[key], str) for key in ('createdAt', 'proposalId', 'changeSetId', 'requestHash'))
            and (supersedes is None or isinstance(supersedes, str)) and _is(document['impactCount'], int)
            and isinstance(requirement, dict) and isinstance(requirement.get('required'), bool)
            and isinstance(decisions, list) and decisions):
        return None
    rows = [_decision(item) for item in decisions]
    if None in rows:
        return None
    try:
        json.dumps(requirement, allow_nan=False)
    except (ValueError, RecursionError):
        return None
    return {**{key: document[key] for key in SESSION_KEYS}, 'decisions': rows}


def abandon_record(name, document):
    """The abandon.json of session `name` with its fields, else None."""
    if not isinstance(document, dict) or document.get('kind') != 'gui_review_abandon':
        return None
    if document.get('sessionId') != name or not isinstance(document.get('abandonedAt'), str):
        return None
    return {'schemaVersion': SCHEMA_VERSION, 'kind': 'gui_review_abandon', 'sessionId': name, 'abandonedAt': document['abandonedAt']}


def _moment(text):
    """The UTC time a `recordedAt` names (`2026-11-10T01:30:00.123456Z`), or None when it is not one."""
    if not isinstance(text, str) or not MOMENT.fullmatch(text):
        return None
    try:
        return datetime.strptime(text, '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def defers_record(document):
    """A defers file (`{schemaVersion: "0.0.1", recordedAt, items: [...]}`) as a copy with the fields that are read, else None."""
    if not isinstance(document, dict) or _moment(document.get('recordedAt')) is None:
        return None
    items = document.get('items')
    if not isinstance(items, list) or not items or not all(
            isinstance(item, dict) and isinstance(item.get('edgeId'), str) and _is(item.get('revision'), int)
            and item.get('action') in DEFER_ACTIONS and _note_ok(item)
            for item in items):
        return None
    return {'schemaVersion': SCHEMA_VERSION, 'recordedAt': document['recordedAt'],
            'items': [{key: item[key] for key in ('edgeId', 'revision', 'action', 'note')} for item in items]}


class WorkFolder:
    """The session and defer records under the work folder.

    `refresh` lists the folder on every call (names, and of each record file its size and time) and reads
    a file only when it is new or its size or time changed, so a file another process put there is seen by
    the next request and an unchanged folder costs a listing. `version` goes up whenever a record came,
    went or changed: what is computed from the records is kept under it.

    Nothing is read through a link: a `defers` that is not a folder (a link, a file: `defers_refused`)
    holds no records, a session folder or a record file that is a link is none.

    Of the defers files only what is in force is kept: per (Edge ID, revision) the latest record (the last
    by `recordedAt`, then by file name, then by its place in the file) with its action, its time and the
    note of a defer. A file is read once and then let go, so what the server holds grows with the pairs
    the files name, not with the files. When a file went or changed, the others are read again: it may
    have held the record in force of a pair (the server itself writes a file once and never removes one).
    """

    def __init__(self, ctx):
        self.ctx = ctx
        self.path = Path(ctx.work_dir)
        self.sessions = {}  # folder name -> ((session.json, abandon.json as _lstat gives them), record or None, abandonedAt or None)
        self.defers = {}  # file name -> (the file as _lstat gives it, its recordedAt, or None when it is no record)
        self.latest = {}  # (Edge ID, revision) -> (recordedAt, file name, action, note of a defer): the record in force
        self.last = None  # the latest recordedAt of all records
        self.defers_refused = False
        self.version = 0

    def _session_keys(self):
        found = {}
        try:
            entries = list(os.scandir(self.path))
        except OSError:
            return found
        for entry in entries:
            # `repairs` holds the files of a copied repair line (gui_api.repair_line), not a session.
            if (entry.name not in (DEFERS_FOLDER, gui_api.REPAIR_FOLDER) and SESSION_ID.fullmatch(entry.name)
                    and entry.is_dir(follow_symlinks=False)):
                found[entry.name] = (_lstat(os.path.join(entry.path, 'session.json')),
                                     _lstat(os.path.join(entry.path, ABANDON_FILE)))
        return found

    def _defers_place(self):
        """None when nothing is at `defers`, True when it is a folder that is no link, False for anything else."""
        path = self.path / DEFERS_FOLDER
        return _is_folder(path) if os.path.lexists(path) else None

    def _defer_keys(self):
        found = {}
        try:
            entries = list(os.scandir(self.path / DEFERS_FOLDER))
        except OSError:
            return found
        for entry in entries:
            if DEFER_FILE.fullmatch(entry.name):
                found[entry.name] = _lstat(entry.path)
        return found

    def refresh(self):
        place = self._defers_place()
        refused = place is False
        sessions, defers = self._session_keys(), self._defer_keys() if place else {}
        changed = refused != self.defers_refused
        self.defers_refused = refused
        for name in [name for name in self.sessions if name not in sessions]:
            del self.sessions[name]
            changed = True
        for name, key in sessions.items():
            if name not in self.sessions or self.sessions[name][0] != key:
                folder = self.path / name
                record = session_record(name, _document(folder / 'session.json')) if key[0] and key[0][2] else None
                abandon = abandon_record(name, _document(folder / ABANDON_FILE)) if key[1] and key[1][2] else None
                self.sessions[name] = (key, record, abandon['abandonedAt'] if abandon else None)
                changed = True
        if any(name not in defers or defers[name] != key for name, (key, _) in self.defers.items()):
            self.defers, self.latest, self.last = {}, {}, None
            changed = True
        for name in sorted(name for name in defers if name not in self.defers):
            key = defers[name]
            record = defers_record(_document(self.path / DEFERS_FOLDER / name)) if key and key[2] else None
            self.defers[name] = (key, record['recordedAt'] if record else None)
            if record:
                self._take(name, record)
            changed = True
        self.version += changed
        return self

    def _take(self, name, record):
        moment = record['recordedAt']
        for item in record['items']:
            pair = (item['edgeId'], item['revision'])
            held = self.latest.get(pair)
            if held is None or held[:2] <= (moment, name):  # `<=`: inside one file the later item is the later record
                self.latest[pair] = (moment, name, item['action'], item['note'] if item['action'] == 'defer' else None)
        if self.last is None or moment > self.last:
            self.last = moment


def work_folder(ctx):
    folder = getattr(ctx, 'work_folder', None)
    if folder is None:
        folder = ctx.work_folder = WorkFolder(ctx)
    return folder


# --- what the records mean on the model as it is ----------------------------------------------------------

def session_state(record, abandoned, superseded, cache, holds):
    """One of SESSION_STATES, the first that fits (docs/gui.md, 검토 탭).

    Applied comes first: a session's own apply raises the revision of its targets and creates its ChangeSet
    file, so every later test would call it changed. An abandoned session that was applied in a terminal
    anyway reads applied. `holds()` says whether its prepared.json still rebuilds to itself (prepared_holds).
    """
    if f'changes/{record["changeSetId"]}.json' in cache.change_paths:
        return 'applied'
    if abandoned:
        return 'abandoned'
    if superseded:
        return 'superseded'
    if not holds():
        return 'needs_re_prepare'
    return 'open'


def _prepared(document):
    """Whether `document` is a prepared request by its contract, as apply checks first."""
    try:
        validate_contract(document, 'prepared-apply.schema.json')
    except ApplyError:
        return False
    return True


def prepared_holds(ctx, record, snapshot_hash):
    """Whether the session's prepared.json still rebuilds to itself on the model (apply_engine.request_holds).

    A prepared.json that is not a regular file of this session's request (its requestHash) or not a prepared
    request at all (apply answers INVALID_CONTRACT) cannot be applied as the card shows it, so it does not hold. A model that cannot be read counts as held: apply checks it.
    The answer is kept per snapshot and per file (`ctx.session_holds`), so a new folder version alone rebuilds nothing.
    """
    path = ctx.work_dir / record['id'] / 'prepared.json'
    found = _lstat(path)
    memo = getattr(ctx, 'session_holds', None)
    if memo is None or memo[0] != snapshot_hash:
        memo = ctx.session_holds = (snapshot_hash, {})
    key = (record['id'], found)
    if key not in memo[1]:
        document = _document(path) if found and found[2] else None
        if document is None or document.get('requestHash') != record['requestHash'] or not _prepared(document):
            held = False
        else:
            try:
                held = request_holds(ctx.store, document)
            except (OSError, StoreError, ValueError):
                return True
        memo[1][key] = held
    return memo[1][key]


def session_notes(state, required):
    """What a card must say beyond its fields, as codes the page has words for.

    An open card holds on the snapshot it was read from; something applied after that can still make
    `inspan apply` refuse with PRECONDITION_CONFLICT, so every open card says so and offers to prepare again.
    """
    return ((['precondition_conflict'] if state == 'open' else []) +
            ([] if required else ['no_approval_required']))


class WorkState:
    """The sessions with their states, the Edges they hold and the defers in force, for one snapshot and one folder version."""

    def __init__(self, cache, folder):
        self.stamp = (cache.generation, cache.snapshot_hash, folder.version)
        query = cache.query
        records = sorted((record for _, record, _ in folder.sessions.values() if record is not None),
                         key=lambda record: (record['createdAt'], record['id']))
        ids = {record['id'] for record in records}
        replaced = {}
        for record in records:  # the earliest session that names another one is the one that replaced it
            if record['supersedes'] in ids:
                replaced.setdefault(record['supersedes'], record['id'])
        self.sessions, self.by_id, self.held = [], {}, {}
        for record in records:
            key, _, abandoned_at = folder.sessions[record['id']]
            state = session_state(record, key[1] is not None, record['id'] in replaced, cache,  # abandoned: the file is there
                                  lambda: prepared_holds(folder.ctx, record, cache.snapshot_hash))
            view = {'record': record, 'state': state, 'abandonedAt': abandoned_at, 'supersededBy': replaced.get(record['id'])}
            self.sessions.append(view)
            self.by_id[record['id']] = view
            if state in HOLDING_STATES:
                for decision in record['decisions']:
                    self.held.setdefault(decision['edgeId'], {'id': record['id'], 'state': state, 'decision': decision['decision']})
        # The list: sessions that hold Edges first, then the others; in each group the newest first.
        self.sessions.sort(key=lambda view: (view['record']['createdAt'], view['record']['id']), reverse=True)
        self.sessions.sort(key=lambda view: view['state'] not in HOLDING_STATES)
        self.deferred = {}
        for edge in query.edges.values():
            # A changed revision lifts the defer: only the record of the revision the Edge has now counts.
            if edge['status'] == 'suggested':
                moment, _, action, note = folder.latest.get((edge['id'], edge['revision']), (None, None, None, None))
                if action == 'defer':
                    self.deferred[edge['id']] = {'note': note, 'recordedAt': moment}  # a stored note is null or text, never blank
        # What looks like a record and is none: a session folder or a defers file that cannot be read, and a
        # `defers` that is not a folder.
        self.ignored = (sum(1 for _, record, _ in folder.sessions.values() if record is None) +
                        sum(1 for _, moment in folder.defers.values() if moment is None) + folder.defers_refused)


def work_state(ctx, cache):
    """The WorkState of the model snapshot `cache` holds and the work folder as it is now."""
    folder = work_folder(ctx).refresh()
    state = getattr(ctx, 'work_state', None)
    if state is None or state.stamp != (cache.generation, cache.snapshot_hash, folder.version):
        state = ctx.work_state = WorkState(cache, folder)
    return state


# --- the answers --------------------------------------------------------------------------------------

def _gui(ctx, cache=None):
    found = {'edit': ctx.edit, 'workDir': str(ctx.work_dir)}
    if cache is not None:
        found.update(snapshotHash=cache.snapshot_hash, generation=cache.generation)
    return found


def commands(ctx, folder, required):
    """The lines a person copies. Paths are quoted for a POSIX shell, as every copyable command of the GUI.

    `run` is the one line: `inspan apply … --approve` asks the approver's name and `yes <hash8>` in the
    person's own terminal, writes `approval.json` next to `prepared.json` and applies (a rerun reuses that
    approval). It names no approver, so it has no placeholder. Without a required approval it is the plain
    apply line. `approve` and `apply` are the same work in two steps, for a host AI that applies with
    an approval file a human made: `inspan approve` takes no --project, so its line is not made by
    `GuiContext.cli`. Its approver is a placeholder and the last word of the line: `<name>` unedited is
    then a redirection without a target, which bash, dash and zsh refuse as a syntax error before they run
    anything (in the middle of the line, `--by <name> --out FILE` would read a file called `name` and
    write one called `--out`). Without a required approval there is no approve line and apply takes no --approval.
    """
    prepared, approval = (shlex.quote(str(folder / name)) for name in ('prepared.json', 'approval.json'))
    project = ['--project', shlex.quote(str(ctx.app))]
    apply = ' '.join(['inspan', 'apply', prepared, *(['--approval', approval] if required else []), *project])
    return {'run': ' '.join(['inspan', 'apply', prepared, '--approve', *project]) if required else apply,
            'approve': f'inspan approve {prepared} --out {approval} --by {APPROVER_PLACEHOLDER}' if required else None,
            'apply': apply, 'approverPlaceholder': APPROVER_PLACEHOLDER}


def card(ctx, cache, view, full=True):
    """One session as the batch card shows it; a list item (`full=False`) leaves out the decisions and the approval requirement."""
    record, state = view['record'], view['state']
    required = record['approvalRequirement']['required']
    folder = ctx.work_dir / record['id']
    counts = dict.fromkeys(BATCH_DECISIONS, 0)
    for decision in record['decisions']:
        counts[decision['decision']] += 1
    found = {'id': record['id'], 'state': state, 'createdAt': record['createdAt'], 'abandonedAt': view['abandonedAt'],
             'folder': str(folder), 'proposalId': record['proposalId'], 'changeSetId': record['changeSetId'],
             'requestHash': record['requestHash'], 'hash8': record['requestHash'][:8], 'counts': counts,
             'impactCount': record['impactCount'], 'approvalRequired': required}
    if full:
        edges = cache.query.edges
        found['approvalRequirement'] = record['approvalRequirement']
        found['decisions'] = [
            {**{key: decision[key] for key in ('edgeId', 'operationId', 'decision', 'revision', 'note', 'type')},
             'from': {key: decision['from'][key] for key in NODE_FIELDS}, 'to': {key: decision['to'][key] for key in NODE_FIELDS},
             'statusBefore': decision['statusBefore'], 'statusAfter': decision['statusAfter'],
             'current': ({'revision': edges[decision['edgeId']]['revision'], 'status': edges[decision['edgeId']]['status']}
                         if decision['edgeId'] in edges else None)}
            for decision in record['decisions']]
    found.update(commands=commands(ctx, folder, required), explicitApproval=EXPLICIT_APPROVAL,
                 supersedes=record['supersedes'], supersededBy=view['supersededBy'],
                 canPrepareAgain=state in HOLDING_STATES, canAbandon=state in HOLDING_STATES,
                 notes=session_notes(state, required))
    return found


def sessions_payload(ctx, limit=None, offset=None):
    """GET /api/review/sessions: every session with its state, the ones that hold Edges first."""
    limit = gui_api.integer(limit, 'limit', 0, SESSION_PAGE, SESSION_PAGE)
    offset = gui_api.integer(offset, 'offset', 0, 10 ** 9, 0)
    cache = ctx.cache.current()
    state = work_state(ctx, cache)
    states = dict.fromkeys(SESSION_STATES, 0)
    for view in state.sessions:
        states[view['state']] += 1
    return {'result': {'items': [card(ctx, cache, view, full=False) for view in state.sessions[offset:offset + limit]],
                       'total': len(state.sessions), 'limit': limit, 'offset': offset, 'states': states,
                       'workDir': str(ctx.work_dir), 'workDirExists': ctx.work_dir.is_dir(),
                       'ignored': state.ignored},
            'gui': _gui(ctx, cache)}


def _session(state, session_id):
    view = state.by_id.get(session_id)
    if view is None:
        raise NotFoundError(f'unknown session {session_id}')
    return view


def session_payload(ctx, session_id):
    """GET /api/review/sessions/{id}: the batch card."""
    cache = ctx.cache.current()
    return {'result': card(ctx, cache, _session(work_state(ctx, cache), session_id)), 'gui': _gui(ctx, cache)}


# --- the checks of a batch: nothing is written while one item is blocked -------------------------------------

def blocked_items(query, items, held, kind):
    """The items that cannot be taken, each with its reason: [{edgeId, reason, ...}], in the order of the request.

    missing: the Edge is not in the model. duplicate: the request names it twice (Core takes one update of
    an Edge). revision: the Edge has another revision than the one that was shown. status: confirm and
    reject start from suggested, reopen from rejected, a defer or undefer from suggested. overlap: a session
    that is open or needs re-prepare holds the Edge. An Edge is listed once per reason; one named twice is
    checked as its first item says. `kind` is the field that says what the item asks (`decision` or `action`).
    """
    blocked, seen = [], set()
    named = {}
    for item in items:
        named[item['edgeId']] = named.get(item['edgeId'], 0) + 1
    for item in items:
        edge_id = item['edgeId']
        if edge_id in seen:
            continue
        seen.add(edge_id)
        edge = query.edges.get(edge_id)
        if edge is None:
            blocked.append({'edgeId': edge_id, 'reason': 'missing'})
        if named[edge_id] > 1:
            blocked.append({'edgeId': edge_id, 'reason': 'duplicate'})
        if edge is None:
            continue
        if edge['revision'] != item['revision']:
            blocked.append({'edgeId': edge_id, 'reason': 'revision', 'revision': item['revision'],
                            'currentRevision': edge['revision']})
        if edge['status'] != STATUS_BEFORE.get(item[kind], 'suggested'):
            blocked.append({'edgeId': edge_id, 'reason': 'status', kind: item[kind], 'currentStatus': edge['status']})
        holder = held.get(edge_id)
        if holder is not None:
            blocked.append({'edgeId': edge_id, 'reason': 'overlap', 'sessionId': holder['id'], 'sessionState': holder['state']})
    return blocked


def _path(adjacency, start, goal):
    """The Nodes of a shortest way from `start` to `goal` along `adjacency`, both included, or None."""
    if start == goal:
        return [start]
    parents, queue = {start: None}, deque([start])
    while queue:
        node = queue.popleft()
        for target in adjacency.get(node, ()):
            if target in parents:
                continue
            parents[target] = node
            if target == goal:
                trail = [goal]
                while parents[trail[-1]] is not None:
                    trail.append(parents[trail[-1]])
                return trail[::-1]
            queue.append(target)
    return None


def node_keys(query, node_ids):
    """The keys of Nodes in the order of their IDs: what a person reads beside `nodeIds` (the ID where the model has no such Node)."""
    return [(query.nodes.get(node) or {}).get('key') or node for node in node_ids]


def cycle_blocks(query, decisions, held):
    """The confirmations of this batch that would close a dependency cycle: [{edgeId, reason: cycle, cycle}].

    The graph is the confirmed Edges, this batch's confirmations and the confirmations other holding
    sessions wait with (the same sessions as the overlap check), each of the last two as a copy
    turned confirmed; `related_to` never counts. A confirmation counts, in this batch and in another,
    only while its Edge is still suggested: one that was rejected meanwhile (its session then needs
    re-prepare) can no longer be applied and closes nothing. The adjacency is Core's own
    (`graph_traversal.confirmed_dependencies`). An item is on a cycle exactly when its `to` Node reaches
    its `from` Node there: one search per item, so every cycle is found at once and the search ends
    whatever cycles the graph holds besides. The way is given by its Nodes, from the Edge's `from` back
    to it (their IDs and, in the same order, their keys), and by every Edge that joins each pair of it; `waiting` names, for each of those Edges that is
    a confirmation another batch waits with, that batch (the one to abandon or to prepare again).
    """
    confirms = {}
    for decision in decisions:
        edge = query.edges.get(decision['edgeId'])
        if decision['decision'] == 'confirm' and edge is not None and edge['status'] == 'suggested' and edge['type'] != RELATED:
            confirms.setdefault(edge['id'], edge)
    if not confirms:
        return []
    waiting = {edge_id: holder for edge_id, holder in held.items()
               if holder['decision'] == 'confirm' and edge_id in query.edges and query.edges[edge_id]['status'] == 'suggested'}
    graph = [{**edge, 'status': 'confirmed'} if edge['id'] in confirms or edge['id'] in waiting else edge
             for edge in query.edges.values()]
    adjacency = {node: sorted(set(targets)) for node, targets in confirmed_dependencies(graph).items()}
    joins = {}
    for edge in graph:
        if edge['status'] == 'confirmed' and edge['type'] != RELATED:
            joins.setdefault((edge['from'], edge['to']), []).append(edge['id'])
    blocked = []
    for edge in confirms.values():
        way = _path(adjacency, edge['to'], edge['from'])
        if way is None:
            continue
        ids = [edge['id']]
        for pair in zip(way, way[1:]):
            ids.extend(found for found in sorted(joins[pair]) if found not in ids)
        nodes = [edge['from'], *way]
        blocked.append({'edgeId': edge['id'], 'reason': 'cycle', 'cycle': {
            'nodeIds': nodes, 'nodeKeys': node_keys(query, nodes), 'edgeIds': ids,
            'waiting': [{'edgeId': found, 'sessionId': waiting[found]['id'], 'sessionState': waiting[found]['state']}
                        for found in ids if found in waiting and found not in confirms]}})
    return blocked


def _refuse(blocked, items, what):
    """One 409 with every blocked item, in the order of the request; the reasons of one Edge stay in the order of the checks."""
    if blocked:
        place = {}
        for position, item in enumerate(items):
            place.setdefault(item['edgeId'], position)
        blocked = sorted(blocked, key=lambda item: place[item['edgeId']])
        count = len({item['edgeId'] for item in blocked})
        raise ReviewError('REVIEW_BLOCKED', f'{count} of {len(items)} {what}; nothing was written', blocked=blocked, cycle=None)


# --- a batch: checks, the review Proposal, Core's compile and prepare, and only then the folder ---------------

def review_proposal(session, decisions):
    """The review Proposal of one session (docs/gui.md, 검토 배치 준비): an ordinary Proposal of one `update_edge` per decision.

    Each operation replaces `/status` alone. The note goes into `sourceRefs` (a ChangeSet keeps those, not
    an operation's reason), after the fixed item that names the session.
    """
    counts = dict.fromkeys(BATCH_DECISIONS, 0)
    for decision in decisions:
        counts[decision['decision']] += 1
    return {
        'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal', 'proposalId': f'prop_guirev_{session}', 'status': 'ready',
        'summary': f'GUI 검토 {session}: 확정 {counts["confirm"]} · 거절 {counts["reject"]} · 재개 {counts["reopen"]}',
        'questions': [],
        'operations': [
            {'opId': f'op_r{number:03d}', 'action': 'update_edge', 'basis': 'user_explicit',
             'reason': OPERATION_REASON[decision['decision']], 'edgeId': decision['edgeId'],
             'expectedRevision': decision['revision'],
             'changes': [{'op': 'replace', 'path': '/status', 'value': STATUS_AFTER[decision['decision']]}],
             'sourceRefs': [f'gui:review/{session}', *([f'gui:note:{decision["note"]}'] if decision['note'] else [])]}
            for number, decision in enumerate(decisions, 1)]}


def _free_session(ctx, moment):
    """A session ID whose folder is not there. The ID is the server's alone: nothing of a request is in it."""
    for _ in range(ID_ATTEMPTS):
        session = session_name(moment, new_token())
        if not os.path.lexists(ctx.work_dir / session):
            return session
    raise CLIError('OUTPUT_EXISTS', f'no free session folder under {ctx.work_dir}; nothing was written')


def _write(ctx, path, data):
    """One new file under the work folder, by the CLI's exclusive-create rule (never over a file, never in managed data)."""
    write_output_bytes(path, data, ctx.store)


def _unwritable(folder, why):
    return ReviewError('WORK_WRITE_FAILED', f'{why}; nothing was written', folder=str(folder), written=[])


def _folder(ctx, path):
    """Make the folder `path` (the work folder or `defers` in it), which may be there already, outside managed data."""
    try:
        gui_api.check_export_dir(path, ctx.store, '--work-dir')
        path.mkdir(parents=True, exist_ok=True)
    except ValueError as exc:
        raise _unwritable(path, str(exc)) from exc
    except (OSError, RuntimeError) as exc:  # RuntimeError: a loop of links before Python 3.13
        raise _unwritable(path, f'the folder cannot be created: {exc}') from exc


def create_session(ctx, body):
    """POST /api/review/sessions: check the decisions, compile and prepare them, then write the session folder.

    Nothing is on disk unless every step before the folder succeeded. The files are written in the order
    of SESSION_FILES, session.json last; a write that fails leaves the folder as it is, and without
    session.json it is no session. The answer is the card of the record that is written, on the snapshot the
    decisions were checked against (state open): it is made before the first file, so that a request whose
    files are on disk answers 200 whatever the store or the work folder do in the meantime.
    """
    decisions, supersedes = parse_batch(body)
    cache = ctx.cache.current()
    query = cache.query
    state = work_state(ctx, cache)
    if supersedes is not None:
        replaced = _session(state, supersedes)
        if replaced['state'] not in HOLDING_STATES:
            raise _closed(replaced)
    edges = list(query.edges.values())
    cycle = cycle_path(edges)
    if cycle is not None:  # compile refuses every Proposal that does not break it, and a review batch cannot
        raise ReviewError('REVIEW_BLOCKED', 'the model holds a cycle of confirmed Edges, so no batch can be prepared; '
                          'nothing was written', blocked=[],
                          cycle={'nodeIds': cycle, 'nodeKeys': node_keys(query, cycle),
                                 'edgeIds': [edge['id'] for edge in cycle_edges(cycle, edges)]})
    held = {edge_id: holder for edge_id, holder in state.held.items() if holder['id'] != supersedes}
    _refuse(blocked_items(query, decisions, held, 'decision') + cycle_blocks(query, decisions, held), decisions,
            'decisions cannot be prepared')
    moment = utc_now()
    session = _free_session(ctx, moment)
    proposal = review_proposal(session, decisions)
    try:
        change, info = compile_proposal(proposal, ctx.store)
    except CompileError as exc:
        if exc.code == 'STALE_REVISION' and exc.stale:
            exc.stale = describe_stale(ctx.store, exc.stale)  # currentRevision and the ChangeSet that moved it, as the CLI adds
        raise
    prepared = prepare_apply(ctx.store, change)
    patches = {op['targetId']: op for op in prepared['changeSet']['operations']}
    rows = []
    for decision in decisions:
        edge, op = query.edges[decision['edgeId']], patches[decision['edgeId']]
        rows.append({**decision, 'operationId': op['id'], 'type': edge['type'],
                     'from': {key: query.nodes[edge['from']][key] for key in NODE_FIELDS},
                     'to': {key: query.nodes[edge['to']][key] for key in NODE_FIELDS},
                     'statusBefore': STATUS_BEFORE[decision['decision']], 'statusAfter': op['patch'][0]['value']})
    record = {'schemaVersion': SCHEMA_VERSION, 'kind': 'gui_review_session', 'id': session, 'createdAt': _stamp(moment),
              'proposalId': proposal['proposalId'], 'changeSetId': change['id'], 'requestHash': prepared['requestHash'],
              'supersedes': supersedes, 'decisions': rows, 'approvalRequirement': prepared['approvalRequirement'],
              'impactCount': len(prepared['impacts'])}
    draft = {'schemaVersion': SCHEMA_VERSION, 'kind': 'gui_review_draft', 'sessionId': session, 'supersedes': supersedes,
             'decisions': decisions}
    # Everything that can still fail without the disk is done before the folder is made: the bytes of the five
    # files (plan.json and prepared.json: the bytes `--out` writes) and the answer itself.
    files = [encode_json(document) for document in (draft, proposal, {'changeSet': change, 'compileInfo': info}, prepared, record)]
    answer = {'result': card(ctx, cache, {'record': record, 'state': 'open', 'abandonedAt': None, 'supersededBy': None}),
              'gui': _gui(ctx, cache)}
    folder = ctx.work_dir / session
    _folder(ctx, ctx.work_dir)
    try:
        os.mkdir(folder)  # exclusive: a folder that is there is never written into
    except FileExistsError as exc:
        raise CLIError('OUTPUT_EXISTS', f'the session folder is there already; nothing was written: {folder}') from exc
    except OSError as exc:
        raise ReviewError('WORK_WRITE_FAILED', f'the session folder cannot be created, so nothing was written: {exc}',
                          folder=str(folder), written=[]) from exc
    written = []
    try:
        for name, data in zip(SESSION_FILES, files):
            _write(ctx, folder / name, data)
            written.append(name)
    except (OSError, StoreError) as exc:
        raise ReviewError('WORK_WRITE_FAILED', 'the session folder was left as it is; without session.json it is not a '
                          f'session: {exc}', folder=str(folder), written=written) from exc
    return answer  # made before the write: once session.json is on disk nothing is read again that could fail


def _closed(view):
    record, state = view['record'], view['state']
    return ReviewError('SESSION_CLOSED', f'session {record["id"]} is {state}; only an open session or one that needs '
                       're-prepare can be abandoned or replaced', sessionId=record['id'], state=state)


def abandon_session(ctx, session_id, body):
    """POST /api/review/sessions/{id}/abandon: record that an open or stale batch is given up (`abandon.json`, written once)."""
    _fields(body, 'request', ())
    cache = ctx.cache.current()
    view = _session(work_state(ctx, cache), session_id)
    if view['state'] not in HOLDING_STATES:
        raise _closed(view)
    session = view['record']['id']  # the name of a folder the server listed, not the text of the request
    folder = ctx.work_dir / session
    target = folder / ABANDON_FILE
    moment = _stamp(utc_now())
    data = encode_json({'schemaVersion': SCHEMA_VERSION, 'kind': 'gui_review_abandon', 'sessionId': session, 'abandonedAt': moment})
    # The card as it reads once the file is there, made before the file is (as in create_session).
    answer = {'result': card(ctx, cache, {**view, 'state': 'abandoned', 'abandonedAt': moment}), 'gui': _gui(ctx, cache)}
    if os.path.lexists(target):
        raise CLIError('OUTPUT_EXISTS', f'the session is abandoned already; nothing was written: {target}')
    try:
        _write(ctx, target, data)
    except FileExistsError as exc:
        raise CLIError('OUTPUT_EXISTS', f'the session is abandoned already; nothing was written: {target}') from exc
    except (OSError, StoreError) as exc:
        raise ReviewError('WORK_WRITE_FAILED', f'the session could not be marked as abandoned: {exc}',
                          folder=str(folder), written=[]) from exc
    return answer


def save_defers(ctx, body):
    """POST /api/review/defers: record the defers and undefers of one request in one new file.

    A defer is not in a batch and never in a Proposal; the latest record of an (Edge ID, revision)
    pair decides, and a changed revision lifts the defer. Every item is checked like a decision (the Edge
    is there, named once, of that revision, suggested, held by no session); one blocked item refuses all.

    The new record is later than every record in the folder (`record_moment`; the write gate keeps two
    requests of this server apart), so what it says is in force once it is written: `inForce` of the
    answer says so for each Edge it names.
    """
    items = parse_defers(body)
    cache = ctx.cache.current()
    state = work_state(ctx, cache)
    folder = ctx.work_dir / DEFERS_FOLDER
    records = work_folder(ctx)  # as `work_state` has just listed it
    if len(records.defers) >= DEFER_FILES_MAX:
        raise ReviewError('DEFERS_FULL', f'{folder} holds {len(records.defers)} record files, the most the server takes '
                          f'({DEFER_FILES_MAX}); remove old ones there, the oldest first, then save again; nothing was written',
                          folder=str(folder), files=len(records.defers), limit=DEFER_FILES_MAX)
    _refuse(blocked_items(cache.query, items, state.held, 'action'), items, 'defers cannot be saved')
    try:
        moment = record_moment(utc_now(), records.last)
    except OverflowError as exc:
        raise _unwritable(folder, f'a record in {folder} carries the last time there is ({records.last}), so none '
                          'can be written after it') from exc
    record = {'schemaVersion': SCHEMA_VERSION, 'recordedAt': _stamp(moment, 'microseconds'), 'items': items}
    for _ in range(ID_ATTEMPTS):
        target = folder / defer_name(moment, new_token())
        if not os.path.lexists(target):
            break
    else:
        raise CLIError('OUTPUT_EXISTS', f'no free file name under {folder}; nothing was written')
    counts = dict.fromkeys(DEFER_ACTIONS, 0)
    for item in items:
        counts[item['action']] += 1
    data = encode_json(record)
    # Every item passed the checks (its Edge is suggested and of that revision) and the record is the latest
    # of its pairs, so its action is what is in force.
    in_force = [{'edgeId': item['edgeId'], 'revision': item['revision'], 'deferred': item['action'] == 'defer'} for item in items]
    answer = {'result': {'file': target.name, 'recordedAt': record['recordedAt'], **counts, 'inForce': in_force}, 'gui': _gui(ctx)}
    _folder(ctx, folder)
    if not _is_folder(folder):  # a link there leads to records that are never read (WorkFolder)
        raise _unwritable(folder, f'a link is where the defers folder belongs: {folder}')
    try:
        _write(ctx, target, data)
    except FileExistsError as exc:
        raise CLIError('OUTPUT_EXISTS', f'the defers file is there already; nothing was written: {target}') from exc
    except (OSError, StoreError) as exc:
        raise ReviewError('WORK_WRITE_FAILED', f'the defers could not be saved: {exc}', folder=str(folder), written=[]) from exc
    return answer
