"""The deferred-review section of the pending card: ChangeSets applied under config approval.deferReview that wait
for the person (core.change_review), and the person's own review of them.

GET /api/deferred: the queue as `change_review.deferred_queue` reads it, the open ChangeSets oldest first (at most
SHOWN; `total` counts them all), each with why the policy asked for a person (requiredBy messages), its operation
and impact counts and whether a rollback can be prepared now (`rollback`: available, blocked by later ChangeSets
that wrote the same records, or unavailable), plus `open`/`maxOpen`. Read-only, on every server. `/api/pending`
carries the same block as `deferred` (deferred_block) while deferred review is on or something deferred is open,
so the Overview draws both sections from one answer.

POST /api/deferred/accept {changeSetIds[], reviewedBy?, reason?}: records the person's review that keeps each
ChangeSet (change_review.record_change_review, reviewedVia gui; the name defaults to `git config user.name` like
the pending card). POST /api/deferred/rollback {changeSetId, reason}: prepares the compensating ChangeSet
(rollback.prepare_rollback) and writes it as a new file design/rollback-<chg8>.prepared.json; the pending card
lists it and the person approves and applies it there (gui.approve, approvedVia gui). Neither route exists with
`inspan gui --read-only`. Both run inside WRITE_GATE like the other writes. A host AI never calls them.
"""
import os

from ..cli.apply import git_user_name
from ..cli.common import CLIError, encode_json, write_output_bytes
from ..core.change_review import deferred_queue, record_change_review
from ..core.model_store import StoreError
from ..core.request_summary import shown
from ..core.rollback import prepare_rollback

SHOWN = 10  # open deferred ChangeSets an answer carries; `total` counts them all
SUMMARY_CHARS = 200
REASON_CHARS = 1000
NAME_CHARS = 200
ACCEPT_MOST = 100  # ChangeSets one accept takes


def _row(item):
    return {'changeSetId': item['changeSetId'], 'appliedAt': item['appliedAt'],
            'summary': shown(item['summary'], SUMMARY_CHARS),
            'reasons': list(dict.fromkeys(rule['message'] for rule in item['requiredBy'])),
            'counts': item['counts'], 'operationCount': item['operationCount'], 'impactCount': item['impactCount'],
            'rollback': item.get('rollback')}


def deferred_block(ctx, history=None):
    """{enabled, open, maxOpen, total, items}, or None when deferred review is off and nothing deferred is open."""
    queue = deferred_queue(ctx.store, history)
    if not queue['enabled'] and not queue['items']:
        return None
    return {'enabled': queue['enabled'], 'open': queue['open'], 'maxOpen': queue['maxOpen'],
            'total': len(queue['items']), 'items': [_row(item) for item in queue['items'][:SHOWN]]}


def _gui(ctx, cache):
    return {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'edit': ctx.edit}


def deferred_payload(ctx):
    """GET /api/deferred."""
    cache = ctx.cache.current()
    block = deferred_block(ctx) or {'enabled': False, 'open': 0, 'maxOpen': None, 'total': 0, 'items': []}
    return {'result': block, 'gui': _gui(ctx, cache)}


def _text(body, key, most, what, *, required=False):
    value = body.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise CLIError('INVALID_INPUT', f'{key} must name {what}')
    value = value.strip()
    if len(value) > most or any(not char.isprintable() for char in value):
        raise CLIError('INVALID_INPUT', f'{key} is at most {most} characters on one line')
    return value


def accept_deferred(ctx, body):
    """POST /api/deferred/accept: the person's review that keeps these deferred ChangeSets."""
    ids = body.get('changeSetIds')
    if not isinstance(ids, list) or not ids or len(ids) > ACCEPT_MOST or not all(isinstance(i, str) for i in ids):
        raise CLIError('INVALID_INPUT', f'changeSetIds must list 1..{ACCEPT_MOST} deferred ChangeSet IDs')
    name = _text(body, 'reviewedBy', NAME_CHARS, 'the person who reviewed') or git_user_name(ctx.app)
    if not name:
        raise CLIError('INVALID_INPUT', 'reviewedBy must name the person who reviewed (no git user.name to default to)')
    reason = _text(body, 'reason', REASON_CHARS, 'what was checked')
    result = record_change_review(ctx.store, ids, by=name, via='gui', reason=reason)
    return {'result': result, 'gui': _gui(ctx, ctx.cache.current())}


def rollback_deferred(ctx, body):
    """POST /api/deferred/rollback: prepare the rollback of one deferred ChangeSet into design/ for the pending card."""
    change_id = body.get('changeSetId')
    if not isinstance(change_id, str) or not change_id.startswith('chg_'):
        raise CLIError('INVALID_INPUT', 'changeSetId must name a deferred ChangeSet (chg_...)')
    reason = _text(body, 'reason', REASON_CHARS, 'why it is rolled back', required=True)
    queue = deferred_queue(ctx.store)
    if not any(item['changeSetId'] == change_id for item in queue['items']):
        raise CLIError('NOT_DEFERRED', f'{change_id} is not an open deferred ChangeSet')
    prepared = prepare_rollback(ctx.store, change_id, reason)
    folder = ctx.app / 'design'
    target = None
    for number in range(1, 1000):
        name = f'rollback-{change_id[4:12]}' + ('' if number == 1 else f'-{number}') + '.prepared.json'
        if not os.path.lexists(folder / name):
            target = folder / name
            break
    if target is None:
        raise CLIError('OUTPUT_EXISTS', f'no free rollback file name in {folder}')
    try:
        folder.mkdir(exist_ok=True)
        write_output_bytes(target, encode_json(prepared), ctx.store)
    except (OSError, StoreError) as exc:
        raise CLIError('OUTPUT_WRITE_FAILED', f'{exc}; nothing was written') from exc
    return {'result': {'changeSetId': change_id, 'rollbackChangeSetId': prepared['changeSet']['id'],
                       'path': str(target), 'name': target.relative_to(ctx.app).as_posix(),
                       'hash8': prepared['requestHash'][:8]},
            'gui': _gui(ctx, ctx.cache.current())}
