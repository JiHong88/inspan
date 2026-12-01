"""Deterministic draft ages measured in committed ChangeSets, with derived caching."""
from copy import deepcopy
import json
from pathlib import Path
import time

from .draft_hold import hold_changed, open_question_ids, read_hold
from .inferred_record import open_inferred, standing

DRAFT_GRACE = 20
DRAFT_MAX_HOLD = 100
DRAFT_STATES = ('fresh', 'due', 'estimate', 'estimate_due', 'held', 'hold_expired', 'hold_invalid', 'hold_exhausted')
DRAFT_FAIL_STATES = ('due', 'estimate_due', 'hold_expired', 'hold_invalid', 'hold_exhausted')
CACHE_PATH = 'cache/drafts.json'


def draft_settings(config):
    value = config.get('approval', {}).get('drafts') or {}
    return {'graceChangeSets': value.get('graceChangeSets', DRAFT_GRACE),
            'maxHoldChangeSets': value.get('maxHoldChangeSets', DRAFT_MAX_HOLD)}


def _timed_out(deadline):
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError('draft age budget exhausted')


def draft_spans(root, history, node_ids, grace, *, deadline=None, cache=None):
    """Replay lifecycle facts only; journal reads are restricted to ambiguous updates/restores."""
    entries = list(reversed(history.committed_changes()))
    node_ids = set(node_ids)
    head = entries[-1] if entries else {}
    key = {'count': len(entries), 'newest': head.get('changeSetId'),
           'committedAt': head.get('committedAt'), 'grace': grace}
    cache = cache if isinstance(cache, dict) else {}
    cached_spans = cache.get('spans')
    if (cache.get('key') == key and isinstance(cached_spans, dict) and node_ids <= cached_spans.keys() and
            all(isinstance(cached_spans[nid], dict) and {'enteredDraft', 'lastEntered', 'reviveFloor', 'everConfirmed'} <= cached_spans[nid].keys()
                for nid in node_ids)):
        _timed_out(deadline)
        return {nid: deepcopy(cache['spans'][nid]) for nid in node_ids}
    if not isinstance(cache.get('journal'), dict):
        cache['journal'] = {}
    journal = cache['journal']
    spans = {nid: {'enteredDraft': None, 'lastEntered': None, 'reviveFloor': -1,
                   'everConfirmed': False, 'ageUnknown': 'no_history'} for nid in node_ids}
    tracking, leaves = {}, {}
    events = {nid: [] for nid in node_ids}
    for pos, entry in enumerate(entries):
        _timed_out(deadline)
        for op in entry['record'].get('operations', []):
            if op.get('entity') == 'node' and op.get('targetId') in events:
                events[op['targetId']].append((pos, entry, op))
    for nid, timeline in events.items():
        span = spans[nid]
        for index, (pos, entry, op) in enumerate(timeline):
            _timed_out(deadline)
            cs, record, action = entry['changeSetId'], entry['record'], op['action']
            lifecycle = tracking.get(nid)
            origin = None
            if action == 'create':
                origin = 'restructuring' if record.get('restructuring') else 'create'
            elif action == 'transition':
                target = op.get('transition', {}).get('to')
                if target == 'draft':
                    origin = 'transition'
                else:
                    leaves[nid] = (pos, cs, target)
                    tracking[nid] = target
                    span['everConfirmed'] |= target in ('review', 'approved')
            elif action == 'delete':
                leaves[nid] = (pos, cs, 'trash')
                tracking[nid] = 'trash'
            elif action == 'erased':
                span['ageUnknown'] = 'erased'
                tracking[nid] = 'erased'
            elif action == 'repair':
                span['reviveFloor'] = pos
                span['everConfirmed'] = True
                if lifecycle != 'draft' and index == len(timeline) - 1:
                    origin = 'repair'
            elif action == 'restore' or (action == 'update' and lifecycle in ('review', 'approved')):
                fact_key = cs + '/' + nid
                fact = journal.get(fact_key)
                if not isinstance(fact, dict) or not {'after', 'holdChanged'} <= fact.keys():
                    sides = history.node_sides(cs, [nid]).get(nid)
                    if sides is None:
                        span['ageUnknown'] = 'journal_unavailable'
                        continue
                    before, after = sides
                    fact = {'after': after.get('lifecycle') if after else None,
                            'holdChanged': hold_changed(before, after)}
                    journal[fact_key] = fact
                if action == 'restore':
                    span['everConfirmed'] = True
                    if fact['holdChanged']:
                        span['reviveFloor'] = pos
                if fact['after'] == 'draft' and lifecycle != 'draft':
                    origin = ('rollback' if record.get('reverts') else 'restore') if action == 'restore' else 'revised'
                elif fact['after'] != 'draft':
                    tracking[nid] = fact['after']
            if origin is not None:
                leave = leaves.get(nid)
                carry = (leave is not None and span['enteredDraft'] is not None and
                         (pos - leave[0] <= grace or (origin == 'rollback' and record.get('reverts') == leave[1])))
                if carry:
                    span['reopenedFrom'] = {'changeSetId': leave[1], 'to': leave[2]}
                else:
                    span['enteredDraft'] = {'changeSetId': cs, 'origin': origin}
                    span.pop('reopenedFrom', None)
                span['lastEntered'] = cs
                span.pop('ageUnknown', None)
                tracking[nid] = 'draft'
        if timeline and tracking.get(nid) != 'draft' and 'ageUnknown' not in span:
            span['ageUnknown'] = 'outside_edit'
    cache.update(key=key, spans=deepcopy(spans))
    return spans


def ever_confirmed(history, node_id):
    return any(op.get('entity') == 'node' and op.get('targetId') == node_id and
               (op.get('action') in ('restore', 'repair') or
                (op.get('action') == 'transition' and op.get('transition', {}).get('to') in ('review', 'approved')))
               for entry in history.committed_changes() for op in entry['record'].get('operations', []))


def _cache(root):
    path = Path(root) / CACHE_PATH
    try:
        if not path.parent.is_symlink() and not path.is_symlink():
            value = json.loads(path.read_text())
            return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        pass
    return {}


def _write_cache(root, cache):
    path = Path(root) / CACHE_PATH
    try:
        if path.parent.is_dir() and not path.parent.is_symlink() and not path.is_symlink():
            serialized = json.dumps(cache, separators=(',', ':'))
            if path.exists() and path.read_text() == serialized:
                return
            # O_NOFOLLOW prevents a concurrent symlink replacement from redirecting a derived write.
            import os
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'w') as handle:
                handle.write(serialized)
    except (OSError, ValueError):
        pass


def _until_done(until, node, query):
    if not until:
        return False
    if until['kind'] == 'question':
        return until['ref'] not in open_question_ids(node)
    if until['kind'] == 'implementation':
        targets = {n['id'] for n in query.nodes.values()
                   if until['ref'] in (n['id'], n.get('key'), *n.get('keyAliases', ()))}
        return any(binding.get('nodeId') in targets and binding.get('relation') == 'implements' and
                   binding.get('status') == 'confirmed' for artifact in query.artifacts.values()
                   for binding in artifact.get('bindings', []))
    return False


def draft_rows(root, query, history, *, budget_ms=None, write_cache=True):
    from .history import HistoryError
    nodes = [node for node in query.nodes.values() if node.get('lifecycle') == 'draft']
    if not nodes:
        return {'status': 'off', 'items': []}
    settings = draft_settings(query.config)
    deadline = time.monotonic() + budget_ms / 1000 if budget_ms is not None else None
    cache = _cache(root)
    try:
        spans = draft_spans(root, history, [n['id'] for n in nodes], settings['graceChangeSets'],
                            deadline=deadline, cache=cache)
    except TimeoutError:
        return None
    except HistoryError as exc:
        return {'status': 'not_checked', 'reason': 'HISTORY_UNAVAILABLE', 'message': str(exc), 'items': []}
    entries = list(reversed(history.committed_changes()))
    positions = {entry['changeSetId']: pos for pos, entry in enumerate(entries)}
    updates = {entry['changeSetId']: {op.get('targetId') for op in entry['record'].get('operations', [])
                                    if op.get('entity') == 'node' and op.get('action') == 'update'} for entry in entries}
    items = []
    for node in sorted(nodes, key=lambda n: (n.get('key', ''), n['id'])):
        if deadline is not None and time.monotonic() >= deadline:
            return None
        span = spans[node['id']]
        entered = (span.get('enteredDraft') or {}).get('changeSetId')
        age = len(entries) - 1 - positions[entered] if entered in positions else None
        due = bool(span.get('ageUnknown')) or age is None or age > settings['graceChangeSets']
        state = 'due' if due else 'fresh'
        row = {key: node.get(key) for key in ('key', 'layer', 'type', 'title', 'revision')}
        row.update(nodeId=node['id'], standing=standing(node), enteredDraft=span['enteredDraft'],
                   lastEntered=span['lastEntered'], ageChangeSets=age)
        for key in ('reopenedFrom', 'ageUnknown'):
            if key in span:
                row[key] = deepcopy(span[key])
        content = node.get('content') or {}
        if 'x-slot' in content:
            row['slot'] = content['x-slot']
        hold = read_hold(node)
        if hold:
            hpos = positions.get(hold.get('changeSetId'), -1)
            spos = positions.get(hold.get('heldSince'), -1)
            valid = ('problem' not in hold and not span.get('ageUnknown') and
                     node['id'] in updates.get(hold.get('changeSetId'), set()) and
                     hpos >= positions.get(span['lastEntered'], len(entries)) and hpos > span['reviveFloor'] and
                     0 <= spos <= hpos)
            if not valid:
                hold.update(validity='invalid', problem=hold.get('problem', 'hold is not stamped in the current draft span'))
                if due:
                    state = 'hold_invalid'
            else:
                hold['holdAge'] = len(entries) - 1 - spos
                validity = ('exhausted' if hold['holdAge'] > settings['maxHoldChangeSets'] else
                            'expired' if _until_done(hold.get('until'), node, query) else 'valid')
                hold['validity'] = validity
                state = 'held' if validity == 'valid' else 'hold_' + validity
                approval = entries[hpos]['record'].get('approval') or {}
                held_by = {'status': approval.get('status', 'not_required')}
                if held_by['status'] not in ('not_required', 'deferred'):
                    for source, target in (('approvedBy', 'by'), ('approvedVia', 'via')):
                        if source in approval:
                            held_by[target] = approval[source]
                hold['heldBy'] = held_by
            row['hold'] = hold
        if row['standing'] == 'estimate':
            state = 'estimate_due' if due else 'estimate'
        policy = query.config.get('approval') or {}
        row['approvalModeMin'] = policy.get('layerModes', {}).get(node.get('layer'), policy.get('defaultMode', 'strict'))
        if (content.get('x-important') or 'x-skeleton' in content or
                any(q.get('owner') == 'human' for q in open_inferred(node))):
            row['personOnlyActions'] = ['deprecate', 'trash', 'merge']
        row.update(state=state, answerTemplate={'nodeId': node['id'], 'revision': node['revision'],
                                                'action': '<promote|deprecate|trash|hold>', 'reason': '<why>'},
                   next=('inspan open-items --category questions,estimates,conflicts' if row['standing'] == 'estimate' else
                         'inspan answers <settle.json> --out design/<settle>.proposal.json'))
        items.append(row)
    if write_cache:
        _write_cache(root, cache)
    confirmed = {op.get('targetId') for entry in entries for op in entry['record'].get('operations', [])
                 if op.get('entity') == 'node' and (op.get('action') in ('restore', 'repair') or
                 op.get('transition', {}).get('to') in ('review', 'approved'))}
    return {'status': 'checked', 'items': items, 'settings': settings,
            'byState': {state: sum(row['state'] == state for row in items) for state in DRAFT_STATES},
            'failStates': list(DRAFT_FAIL_STATES),
            'signals': {'deprecatedNeverConfirmed': sum(n.get('lifecycle') == 'deprecated' and n['id'] not in confirmed
                                                        for n in query.nodes.values()),
                        'reopened': sum('reopenedFrom' in row for row in items),
                        'holdRenewals': sum(bool(row.get('hold', {}).get('heldSince')) and
                                            row['hold']['heldSince'] != row['hold'].get('changeSetId') for row in items)}}


def drafts_digest(category):
    rows = (category or {}).get('items') or []
    return {'due': sum(row['state'] in DRAFT_FAIL_STATES for row in rows),
            'estimate': sum(row['state'] in ('estimate', 'estimate_due') for row in rows),
            'held': sum(row['state'] == 'held' for row in rows),
            'abnormal': sum(row['state'] in ('hold_expired', 'hold_invalid', 'hold_exhausted') for row in rows),
            'oldest': max((row.get('ageChangeSets') or 0 for row in rows), default=0)}


def unsettled_slots(query, category=None):
    held = {row['nodeId'] for row in (category or {}).get('items', []) if row['state'] == 'held'}
    result = {}
    for node in query.nodes.values():
        slot = (node.get('content') or {}).get('x-slot')
        if slot and standing(node) == 'draft' and node['id'] not in held:
            result.setdefault(slot, []).append(node['id'])
    return {slot: sorted(ids) for slot, ids in sorted(result.items())}
