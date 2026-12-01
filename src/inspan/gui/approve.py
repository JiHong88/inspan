"""The pending card's review panel: one waiting prepared request in full, and the person's own decision on it.

GET /api/pending/item?path=design/NAME.prepared.json[&lang=en|ko]: what the panel shows before anything is
decided: the plain summary a terminal shows (request_summary, on the cached snapshot), the operations, the
approval requirement and its reasons, the impact candidates, warnings and lifecycle changes, the requestHash,
the approval file next to it (gui_pending.approval_path) and whether the GUI can act on it (`canAct`). Every
server answers it; it reads and writes nothing else.

POST /api/pending/apply {path, requestHash, approvedBy?} and POST /api/pending/reject {path, requestHash,
rejectedBy?, reason?}: in the route table only without `inspan gui --read-only`, run inside WRITE_GATE (not
waited for: a second one answers 423 GUI_BUSY) and CORE_GATE like the review writes. Each re-reads the prepared
file and refuses (409) when its requestHash is not the one the person saw (REQUEST_CHANGED) or it no longer waits
(NOT_PENDING with the gui_pending reason: applied, stale, changed, rejected, ...). Apply records the approval
when the request needs one, as a new file by exclusive create where `inspan change` and `apply --approve` put it
({status: approved, requestHash, approvedBy, approvedAt, approvedVia: gui}; an approval of this requestHash a
person already left there, at a terminal or here, is used instead; any other file is never overwritten:
APPROVAL_EXISTS), then applies with Core's apply_changeset under Core's own project lock. A request without
required approval is applied with no file. A rejection that stops the request (prepared_requests.rejection_of) takes it
off the list (`rejected`, so an apply answers NOT_PENDING), as `apply` and `change` refuse it in a terminal. Reject writes {status: rejected, ..., approvedVia: gui, reason?} the
same way; the model is not touched and gui_pending skips the request from then on (`rejected`).

The approver is a person at this page: the GUI is local, and an AI with a shell could run `inspan approve`
anyway, so nothing more than the server's browser checks (loopback Host, Origin/Sec-Fetch-Site, the per-start
token) stands in the way, and the record says honestly where the decision was made (`approvedVia: gui`). A host
AI never calls these routes (agents/common.md). Three kinds stay in the terminal: an erasure (prepared_erasure,
never listed), a repair request and a change that weakens the approval policy (approvalRequirement.humanTerminal; Apply
takes only `approvedVia: interactive_tty` for both): `canAct` is false (blockedBy `repair` or `human_terminal`), POST
answers 409 TERMINAL_ONLY, and the line to copy stays.
"""
import os
import re
import stat

from . import pending as gui_pending
from ..core.apply_engine import apply_changeset, timestamp
from ..cli.apply import git_user_name, human_terminal, repairs_in
from ..cli.common import HANDLED_ERRORS, CLIError, encode_json, error_envelope, write_output_bytes
from ..core.query import NotFoundError
from .api import json_body
from ..core.model_store import StoreError
from ..core.request_summary import (BOOKKEEPING, TEXT, Names, operation_counts, operation_kind, operation_line, plain_summary,
                              required_lines, shown)

OPERATIONS_SHOWN = 100  # operation lines the item answer carries; `operationCount` counts them all
IMPACTS_SHOWN = 100
WARNINGS_SHOWN = 30
WARNING_CHARS = 300
LIFECYCLE_SHOWN = 100
ITEM_BYTES = 256 * 1024  # the body of GET /api/pending/item at most; longer lists are cut (`cut`)
NAME_CHARS = 200  # approvedBy
REASON_CHARS = 1000  # a rejection's reason
REQUEST_HASH = re.compile(r'[a-f0-9]{64}')
PATH_HINT = 'path names a prepared file under design/: design/NAME.prepared.json or design/FOLDER/NAME.prepared.json'


class DecisionError(CLIError):
    """A refusal of these routes whose body carries more than a code and a message (`fields`)."""

    def __init__(self, code, message, **fields):
        super().__init__(code, message)
        self.fields = fields

    def as_dict(self):
        return {**super().as_dict(), **self.fields}


def locate(ctx, name):
    """(path, stat) of the prepared file `name` (relative to the project folder, under design/ as /api/pending names
    it), on the scan's rules: one folder below design/ at most, no hidden folder, not the work folder, no link."""
    if not isinstance(name, str) or not name or len(name) > 1024 or '\\' in name or '\0' in name:
        raise CLIError('INVALID_INPUT', PATH_HINT)
    parts = name.split('/')
    if (parts[0] != 'design' or len(parts) not in (2, 3) or any(part in ('', '.', '..') for part in parts)
            or not gui_pending.is_prepared(parts[-1]) or (len(parts) == 3 and parts[1].startswith('.'))):
        raise CLIError('INVALID_INPUT', PATH_HINT)
    path = ctx.app.joinpath(*parts)
    if len(parts) == 3 and os.path.normcase(str(path.parent)) == os.path.normcase(str(ctx.work_dir.absolute())):
        raise CLIError('INVALID_INPUT', f"{PATH_HINT}; the Review tab's work folder is not one")
    for folder in [path.parents[index] for index in range(len(parts) - 1)]:
        try:
            if not stat.S_ISDIR(os.lstat(folder).st_mode):
                raise NotFoundError(f'no prepared request {name}')
        except OSError:
            raise NotFoundError(f'no prepared request {name}') from None
    try:
        info = os.lstat(path)
    except OSError:
        raise NotFoundError(f'no prepared request {name}') from None
    if not stat.S_ISREG(info.st_mode):
        raise NotFoundError(f'no prepared request {name}')
    return path, info


def _not_pending(name, reason):
    return DecisionError('NOT_PENDING', f'{name} no longer waits for a decision ({reason}); nothing was written',
                         reason=reason)


def _terminal_only(name, kind):
    what = {'erasure': 'an erasure', 'human_terminal': 'a change only a person approves at a terminal'}.get(
        kind, 'a repair request')
    return DecisionError('TERMINAL_ONLY', f'{what} is approved and applied by a person at a terminal, not in the GUI: '
                         f'run the line of {name} there; nothing was written', terminalOnly=kind)


def waiting_request(ctx, name, cache, seen=None):
    """(path, stat, prepared, decision) of a request that still waits, after the checks both POSTs share.

    `seen` is the requestHash the person saw: a file that holds another one is REQUEST_CHANGED (prepared again).
    """
    path, info = locate(ctx, name)
    document, reason = gui_pending.load(path, info)
    if isinstance(document, dict) and document.get('kind') == 'prepared_erasure':
        raise _terminal_only(name, 'erasure')
    if reason is None and seen is not None and document['requestHash'] != seen:
        raise DecisionError('REQUEST_CHANGED', f'{name} holds another request now (requestHash '
                            f'{document["requestHash"][:8]}, not {seen[:8]}): review it again; nothing was written',
                            requestHash=document['requestHash'])
    if reason is None:
        reason = gui_pending.waiting(ctx, path, gui_pending.kept(document), cache, document=document)
    if reason is not None:
        raise _not_pending(name, reason)
    return path, info, document, gui_pending.read_decision(path)


def _approval_file(path, prepared, decision):
    """What is in the approval file's place, and whether apply would use it."""
    target = str(gui_pending.approval_path(path))
    if decision is None:
        return {'path': target, 'state': 'absent', 'reusable': False}
    same = decision.get('requestHash') == prepared['requestHash']
    return {'path': target, 'state': decision['state'], 'sameRequest': same,
            'reusable': gui_pending.reusable(decision, prepared['requestHash']),
            **{key: decision.get(key) for key in ('approvedBy', 'approvedAt', 'approvedVia')}}


def blocked_by(prepared, approval_file):
    """Why the GUI cannot act on a waiting request (None when it can)."""
    if repairs_in(prepared):
        return 'repair'
    if human_terminal(prepared):
        return 'human_terminal'
    required = gui_pending.person_approves(prepared['approvalRequirement'])
    if required and approval_file['state'] != 'absent' and not approval_file['reusable']:
        return 'approval_file'
    return None


def can_reject(prepared, approval_file):
    """Whether [Reject] can record anything: only into an empty place (a file there is never overwritten)."""
    return not repairs_in(prepared) and not human_terminal(prepared) and approval_file['state'] == 'absent'


def _language(lang):
    if lang in (None, ''):
        return 'en'
    if lang not in TEXT:
        raise CLIError('INVALID_INPUT', f'lang must be one of {", ".join(sorted(TEXT))}')
    return lang


def _gui(ctx, cache):
    return {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'edit': ctx.edit}


def item_payload(ctx, name, lang=None):
    """GET /api/pending/item: one waiting request in words, on the cached snapshot."""
    lang = _language(lang)
    cache = ctx.cache.current()
    path, info, prepared, decision = waiting_request(ctx, name, cache)
    words = TEXT[lang]
    names = Names.of(prepared, cache.query)
    change_set = prepared['changeSet']
    trigger = change_set.get('trigger') if isinstance(change_set.get('trigger'), dict) else {}
    operations = [op for op in change_set.get('operations') or []
                  if isinstance(op, dict) and operation_kind(op) not in BOOKKEEPING]
    requirement = prepared['approvalRequirement']
    impacts = [item for item in prepared.get('impacts') or [] if isinstance(item, dict)]
    warnings = [item for item in prepared.get('warnings') or [] if isinstance(item, str)]
    lifecycle = [item for item in prepared.get('lifecycleChanges') or [] if isinstance(item, dict)]
    approval_file = _approval_file(path, prepared, decision)
    reason = blocked_by(prepared, approval_file)
    required = gui_pending.person_approves(requirement)
    result = {
        'name': name, 'path': str(path), 'preparedAt': gui_pending.when(info),
        'summary': shown(trigger.get('reason') or '', 2000),
        'proposalId': trigger.get('targetId') if trigger.get('entity') == 'external' else None,
        'changeSetId': change_set.get('id'), 'requestHash': prepared['requestHash'], 'hash8': prepared['requestHash'][:8],
        'lines': plain_summary(prepared, names, lang),
        'counts': operation_counts(operations),
        'operations': [operation_line(op, names, words) for op in operations[:OPERATIONS_SHOWN]],
        'operationCount': len(operations),
        'approval': {'required': required, 'mode': requirement.get('effectiveMode'),
                     'reasons': required_lines(requirement, words) if required else [],
                     'riskFlags': list(requirement.get('riskFlags') or [])},
        'impacts': [{'nodeId': item.get('nodeId'), 'name': names.name(item.get('nodeId')), 'decision': item.get('decision'),
                     'reason': shown(item.get('reason') or '', WARNING_CHARS)} for item in impacts[:IMPACTS_SHOWN]],
        'impactCount': len(impacts),
        'warnings': [shown(item, WARNING_CHARS) for item in warnings[:WARNINGS_SHOWN]],
        'warningCount': len(warnings),
        'lifecycleChanges': [{'nodeId': item.get('nodeId'), 'name': names.name(item.get('nodeId')), 'from': item.get('from'),
                              'to': item.get('to'), 'reason': item.get('reason')} for item in lifecycle[:LIFECYCLE_SHOWN]],
        'approvalFile': approval_file,
        'canAct': reason is None, 'blockedBy': reason, 'canReject': reason is None and can_reject(prepared, approval_file),
        'approver': git_user_name(ctx.app) if reason is None else None,  # the name an approval or a rejection records
        'command': gui_pending.command(ctx, path, required, required and approval_file['reusable']),
        'cut': False,
    }
    answer = {'result': result, 'gui': _gui(ctx, cache)}
    while len(json_body(answer)) > ITEM_BYTES:
        longest = max(('operations', 'impacts', 'warnings', 'lifecycleChanges'), key=lambda key: len(result[key]))
        if not result[longest]:
            break
        del result[longest][len(result[longest]) // 2:]  # the counts still say how many there are
        result['cut'] = True
    return answer


def _hash(body):
    seen = body.get('requestHash')
    if not isinstance(seen, str) or not REQUEST_HASH.fullmatch(seen):
        raise CLIError('INVALID_INPUT', 'requestHash must be the 64-character requestHash the person reviewed')
    return seen


def _text(body, key, most, what):
    """A person's words from the body: None when absent; trimmed; control characters and an empty value refused."""
    if key not in body or body[key] is None:
        return None
    value = body[key]
    if not isinstance(value, str) or not value.strip():
        raise CLIError('INVALID_INPUT', f'{key} must name {what}')
    value = value.strip()
    if len(value) > most or any(not char.isprintable() for char in value):
        raise CLIError('INVALID_INPUT', f'{key} is at most {most} characters on one line')
    return value


def _person(ctx, body, key):
    """The name recorded: the body's, else `git config user.name` of the project folder (cli_apply.git_user_name)."""
    name = _text(body, key, NAME_CHARS, "the person who decides")
    if name is None:
        name = git_user_name(ctx.app)
    if not name:
        raise CLIError('INVALID_INPUT', f'{key} must name the person who decides (no git user.name to default to)')
    return name


def _record(target, record, ctx):
    """Write the decision as a new file; one already there is never overwritten."""
    try:
        write_output_bytes(target, encode_json(record), ctx.store)
    except FileExistsError as exc:
        raise _exists(target) from exc
    except (OSError, StoreError) as exc:
        if os.path.lexists(target) and 'already exists' in str(exc):
            raise _exists(target) from exc
        raise CLIError('OUTPUT_WRITE_FAILED', f'{exc}; nothing was written or applied') from exc


def _exists(target):
    return DecisionError('APPROVAL_EXISTS', f'{target} is there already and is not an approval of this request the GUI '
                         'can use; it is never overwritten, and apply --approve in a terminal refuses it too: a person '
                         'moves it away, then decides again; nothing was written',
                         approvalPath=str(target))


def apply_pending(ctx, body):
    """POST /api/pending/apply: approve (when required) as the person named, then apply with Core."""
    name, seen = body.get('path'), _hash(body)
    cache = ctx.cache.current()
    path, _, prepared, decision = waiting_request(ctx, name, cache, seen)
    if repairs_in(prepared):
        raise _terminal_only(name, 'repair')
    if human_terminal(prepared):
        raise _terminal_only(name, 'human_terminal')
    required = gui_pending.person_approves(prepared['approvalRequirement'])
    approval, approval_path, reused = None, None, False
    if required:
        target = gui_pending.approval_path(path)
        found = _approval_file(path, prepared, decision)
        if found['reusable']:
            approval, approval_path, reused = decision['record'], str(target), True
        elif found['state'] != 'absent':
            raise _exists(target)
        else:
            approval = {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': _person(ctx, body, 'approvedBy'),
                        'approvedAt': timestamp(), 'approvedVia': 'gui'}
            _record(target, approval, ctx)
            approval_path = str(target)
    try:
        applied = apply_changeset(ctx.store, prepared, approval)
    except HANDLED_ERRORS as exc:
        if approval_path is None:
            raise
        error = error_envelope(exc)
        raise DecisionError(error['code'], f'{error["message"]}; nothing was applied, the approval stays in {approval_path}',
                            **{key: value for key, value in error.items() if key not in ('code', 'message')},
                            approvalPath=approval_path) from exc
    cache = ctx.cache.current()  # the snapshot the apply made: the answer names it, so the page reads again
    result = {'changeSetId': applied['changeSetId'], 'status': applied['status'], 'transactionId': applied['transactionId'],
              'approvalRequired': required, 'approvalPath': approval_path, 'approvalReused': reused,
              'approvedBy': approval.get('approvedBy') if approval else None}
    if applied.get('error'):
        result['error'] = applied['error']
    return {'result': result, 'gui': _gui(ctx, cache)}


def reject_pending(ctx, body):
    """POST /api/pending/reject: record the person's rejection next to the request; the model is not touched."""
    name, seen = body.get('path'), _hash(body)
    reason = _text(body, 'reason', REASON_CHARS, 'why, in words')
    cache = ctx.cache.current()
    path, _, prepared, _ = waiting_request(ctx, name, cache, seen)
    if repairs_in(prepared):
        raise _terminal_only(name, 'repair')
    if human_terminal(prepared):
        raise _terminal_only(name, 'human_terminal')
    target = gui_pending.approval_path(path)
    record = {'status': 'rejected', 'requestHash': prepared['requestHash'], 'approvedBy': _person(ctx, body, 'rejectedBy'),
              'approvedAt': timestamp(), 'approvedVia': 'gui', **({'reason': reason} if reason else {})}
    _record(target, record, ctx)
    return {'result': {'changeSetId': prepared['changeSet'].get('id'), 'status': 'rejected', 'approvalPath': str(target),
                       'rejectedBy': record['approvedBy']}, 'gui': _gui(ctx, cache)}

