"""Deferred review (config approval.deferReview): ChangeSets applied before a person saw them, and the person's
later review of each.

A ChangeSet Apply committed with `approval.status: deferred` is open until a person accepts it (an append-only
record at `change-reviews/<chg>/<crv_id>.json`, change-review.schema.json) or a committed rollback that is not
itself rolled back reverts it. The state is derived, never stored: `open`, `accepted` or `reverted`. The records sit
outside the snapshot every requestHash covers (like impact reviews), so recording one changes no prepared request.
An accept record is a review of what was applied, not an approval, and its boundary is approve's: a person at a
terminal (interactive_tty), a person's unattended run (non_interactive) or the GUI (gui). A host AI records none,
except under AI decision mode (ai_decisions.effective_decider `ai`): then an AI accepts under an `ai:<name>` with its
reason and evidence (reviewedVia ai_decision), and `inspan decisions` lists the record for the person.
"""
from copy import deepcopy
import re
import uuid

from .apply_engine import ApplyError, entity_paths, timestamp
from .approval import DEFER_MAX_OPEN
from .model_store import (atomic_write, decode_json, document_hash, encode_json, project_access, read_snapshot,
                          recorded_changes, safe_path, time_order)
from .resources import SCHEMA_VERSION, bundled_validator, schema_messages

FOLDER = 'change-reviews'
LIVE_STATUSES = frozenset({'applied', 'verified'})
VIA = ('interactive_tty', 'non_interactive', 'gui', 'ai_decision')
PERSON_VIA = ('interactive_tty', 'non_interactive', 'gui')
CHANGE_ID = re.compile(r'^chg_[A-Za-z0-9_-]{3,64}$')
NAME_CHARS = 200
REASON_CHARS = 1000


def _check(record):
    messages = schema_messages(bundled_validator('change-review.schema.json'), record)
    if messages:
        raise ApplyError('INVALID_REVIEW', '; '.join(messages))


def is_deferred(record):
    """Whether a ChangeSet record was applied under deferred review."""
    approval = record.get('approval')
    return isinstance(approval, dict) and approval.get('status') == 'deferred'


def review_records(root, change_id):
    """The accept records of one ChangeSet, oldest first (reviewedAt, then id). A file that is not a record of this
    ChangeSet is an error: the history is append-only and Core wrote every file in it."""
    if not CHANGE_ID.match(change_id):
        return []
    for relative in (FOLDER, f'{FOLDER}/{change_id}'):
        parent = safe_path(root, relative)
        if parent.exists() and not parent.is_dir():
            raise ApplyError('INVALID_REVIEW', f'{relative} must be a directory')
    folder = safe_path(root, f'{FOLDER}/{change_id}')
    if not folder.exists():
        return []
    records = []
    for path in sorted(folder.glob('*.json')):
        record = decode_json(safe_path(root, path.relative_to(root)).read_bytes())
        _check(record)
        if path.name != record['id'] + '.json' or record['changeSetId'] != change_id:
            raise ApplyError('INVALID_REVIEW', f'change review record does not match its file: {path.name}')
        records.append(record)
    return sorted(records, key=lambda record: time_order(record['reviewedAt'], record['id']))


def reverted_ids(records):
    """IDs of `records` ({id: ChangeSet record}) that a live ChangeSet reverts which is not itself reverted (a rollback
    of a rollback restores the first one): the rule of open-items (ledger_core.reverted_change_sets)."""
    reverters = {}
    for other in records.values():
        if isinstance(other.get('reverts'), str) and other.get('status') in LIVE_STATUSES:
            reverters.setdefault(other['reverts'], []).append(other['id'])
    memo = {}

    def undone(target, seen):
        if target not in memo:
            memo[target] = any(not undone(other, seen | {target}) for other in reverters.get(target, []) if other not in seen)
        return memo[target]
    return {target for target in reverters if undone(target, frozenset())}


def review_state(root, record, reverted):
    """`{state: open|accepted|reverted, record?}` of a deferred ChangeSet record; None for any other record."""
    if not is_deferred(record):
        return None
    if record['id'] in reverted:
        return {'state': 'reverted'}
    found = review_records(root, record['id'])
    if found:
        return {'state': 'accepted', 'record': deepcopy(found[-1])}
    return {'state': 'open'}


def open_deferred_ids(root, snapshot):
    """IDs of the deferred ChangeSets of `snapshot` (changes/) still open, as Apply counts them for maxOpen."""
    records = {change_id: record for change_id, (_, record) in recorded_changes(snapshot).items()}
    reverted = reverted_ids(records)
    return sorted(change_id for change_id, record in records.items()
                  if record.get('status') in LIVE_STATUSES and is_deferred(record) and change_id not in reverted
                  and not review_records(root, change_id))


def open_deferred(root, snapshot):
    """How many deferred ChangeSets are open (approval.deferral's `open_count`)."""
    return len(open_deferred_ids(root, snapshot))


def settings(config):
    """{maxOpen, destructive} of config approval.deferReview with defaults, or None when it is off."""
    policy = config['approval'].get('deferReview')
    if policy is None:
        return None
    return {'maxOpen': policy.get('maxOpen', DEFER_MAX_OPEN), 'destructive': policy.get('destructive', 'defer')}


def _rollback(history, snapshot, entry, newer):
    """Whether a rollback of this ChangeSet can be prepared now (rollback.rollback_operations' test):
    {state: available}, {state: blocked, blockedBy: [later committed ChangeSets that wrote the same records, newest
    first]} or {state: unavailable, reason}."""
    record = entry['record']
    if any(op['action'] == 'erased' for op in record['operations']):
        return {'state': 'unavailable', 'reason': 'permanently_erased'}
    if any(op['action'] == 'repair' for op in record['operations']):
        return {'state': 'unavailable', 'reason': 'repair'}
    source = history.committed_snapshot(entry['changeSetId'])
    paths = {kind: entity_paths(snapshot, kind) for kind in ('node', 'edge', 'view', 'artifact', 'trash', 'config')}
    moved = set()
    for item in source['files']:
        path = paths[item['entity']].get(item['targetId'])
        current = decode_json(snapshot[path]) if path is not None else None
        if document_hash(current) != document_hash(item['after']):
            moved.add((item['entity'], item['targetId']))
    if not moved:
        return {'state': 'available'}
    blockers = [other['changeSetId'] for other in newer
                if any((op['entity'], op['targetId']) in moved for op in other['record']['operations'])]
    if blockers:
        return {'state': 'blocked', 'blockedBy': blockers}
    return {'state': 'unavailable', 'reason': 'changed_outside_history'}


def deferred_queue(project, history=None, *, include_closed=False):
    """The deferred-review queue: {enabled, maxOpen, destructive, open, items}. `items` are the open deferred
    ChangeSets oldest first (with `include_closed`, accepted and reverted ones too): changeSetId, appliedAt, summary
    (the trigger reason), requiredBy (why the policy asked for a person), counts (operations by entity.action),
    impactCount, review (review_state) and rollback (`_rollback`)."""
    from .history import HistoryQuery, summarize_operations  # late: history imports apply_engine like this module
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        config = decode_json(snapshot['config.json'])
        history = history or HistoryQuery(root)
        committed = history.committed_changes()  # newest first
        records = {entry['changeSetId']: entry['record'] for entry in committed}
        reverted = reverted_ids(records)
        items, open_count = [], 0
        for index, entry in enumerate(committed):
            record = entry['record']
            review = review_state(root, record, reverted)
            if review is None:
                continue
            open_count += review['state'] == 'open'
            if review['state'] != 'open' and not include_closed:
                continue
            request = history.committed_request(entry['changeSetId']) or {}
            requirement = request.get('approvalRequirement') or {}
            trigger = record.get('trigger') or {}
            counts = summarize_operations(record, 'operations')
            item = {'changeSetId': entry['changeSetId'], 'appliedAt': record.get('appliedAt', entry['occurredAt']),
                    'summary': trigger.get('reason') or '', 'requiredBy': deepcopy(requirement.get('requiredBy') or []),
                    'operationCount': counts['operationCount'], 'counts': counts['operationCounts'],
                    'impactCount': len(record.get('impacts') or []), 'review': review}
            if review['state'] == 'open':
                item['rollback'] = _rollback(history, snapshot, entry, committed[:index])
            items.append(item)
    items.reverse()  # oldest first: the order a person reviews them in
    found = settings(config)
    return {'kind': 'deferred_review_queue', 'enabled': found is not None,
            'maxOpen': found['maxOpen'] if found else None, 'destructive': found['destructive'] if found else None,
            'open': open_count, 'items': items}


def _text(value, most, what, *, required):
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{what} must not be empty')
    value = value.strip()
    if len(value) > most or any(not char.isprintable() for char in value):
        raise ValueError(f'{what} is at most {most} characters on one line')
    return value


def record_change_review(project, change_ids, *, by, via, reason=None, evidence=None):
    """Append one `accepted` record for each of `change_ids` (committed, deferred, open), all or none.

    Checked under the write gate: the ChangeSet is committed with approval.status deferred, no committed rollback
    reverts it, and no accept record exists yet (ALREADY_REVIEWED). `via` is how the person's review was captured
    (VIA); the caller enforces it (the CLI's terminal boundary, the GUI's token). `ai_decision` (an AI's review under
    AI decision mode) needs the effective decider ai (AI_DECIDES_OFF), an ai:<name> `by`, a reason and `evidence`
    ([{reference, description}], 1..20); a person's `via` refuses an ai: name.
    """
    from .ai_decisions import effective_decider, is_actor  # late: it imports apply_engine like this module
    from .history import HistoryQuery  # late: history imports apply_engine like this module
    if via not in VIA:
        raise ValueError(f'reviewedVia must be one of {", ".join(VIA)}')
    by = _text(by, NAME_CHARS, '--by (the reviewer name)', required=True)
    reason = _text(reason, REASON_CHARS, '--reason', required=via == 'ai_decision')
    if via == 'ai_decision':
        if not is_actor(by):
            raise ValueError(f'an AI review is recorded under ai:<name>, not {by!r}')
        if not evidence:
            raise ValueError('an AI review needs at least one --evidence REFERENCE DESCRIPTION')
    elif by.lower().startswith('ai:'):
        raise ValueError('a person\'s review is recorded under their own name, never an ai: name (an AI reviews with '
                         '--ai under AI decision mode)')
    elif evidence:
        raise ValueError('evidence goes with an AI review (--ai)')
    ids = list(dict.fromkeys(change_ids or []))
    if not ids:
        raise ValueError('name at least one deferred ChangeSet')
    with project_access(project) as root:
        if via == 'ai_decision' and effective_decider(root) != 'ai':
            raise ApplyError('AI_DECIDES_OFF', 'AI decision mode is off (config approval.decider is not ai, or '
                             'config.json differs from its journal): a person accepts deferred ChangeSets')
        history = HistoryQuery(root)
        committed = {entry['changeSetId']: entry for entry in history.committed_changes()}
        reverted = reverted_ids({change_id: entry['record'] for change_id, entry in committed.items()})
        planned = []
        for change_id in ids:
            entry = committed.get(change_id)
            if entry is None:
                raise ApplyError('UNKNOWN_CHANGESET' if not history.has_change_set(change_id) else 'HISTORY_UNAVAILABLE',
                                 f'not a committed ChangeSet: {change_id}')
            review = review_state(root, entry['record'], reverted)
            if review is None:
                raise ApplyError('NOT_DEFERRED', f'{change_id} was not applied under deferred review '
                                 f'(approval.status {entry["record"]["approval"]["status"]}); nothing to accept')
            if review['state'] == 'reverted':
                raise ApplyError('ALREADY_REVERTED', f'{change_id} is reverted by a committed rollback; nothing to accept')
            if review['state'] == 'accepted':
                raise ApplyError('ALREADY_REVIEWED', f'{change_id} was accepted by {review["record"]["reviewedBy"]} '
                                 f'at {review["record"]["reviewedAt"]}')
            request = history.committed_request(change_id)
            planned.append({'schemaVersion': SCHEMA_VERSION, 'id': 'crv_' + uuid.uuid4().hex, 'changeSetId': change_id,
                            'transactionId': history.committed_snapshot(change_id)['transactionId'],
                            'requestHash': request['requestHash'], 'decision': 'accepted', 'reviewedBy': by,
                            'reviewedAt': timestamp('microseconds'), 'reviewedVia': via,
                            **({'reason': reason} if reason else {}),
                            **({'evidence': deepcopy(evidence)} if via == 'ai_decision' else {})})
        for record in planned:
            _check(record)
        for record in planned:
            atomic_write(safe_path(root, f'{FOLDER}/{record["changeSetId"]}/{record["id"]}.json'), encode_json(record))
        left = open_deferred(root, read_snapshot(root))
    return {'kind': 'change_review_result', 'status': 'accepted', 'records': deepcopy(planned), 'open': left}
