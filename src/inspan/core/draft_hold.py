"""Draft holds: lenient reads, validated writes and compiler-owned history stamps."""
from copy import deepcopy

from jsonschema import Draft202012Validator

FIELD = 'x-draftHold'
MAX_REASON = 500
UNTIL_KINDS = ('implementation', 'question', 'external')
ENTRY_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['reason', 'changeSetId', 'heldSince'],
    'properties': {
        'reason': {'type': 'string', 'minLength': 1, 'maxLength': MAX_REASON, 'pattern': r'\S'},
        'until': {'type': 'object', 'additionalProperties': False, 'required': ['kind', 'ref'],
                  'properties': {'kind': {'enum': list(UNTIL_KINDS)},
                                 'ref': {'type': 'string', 'minLength': 1, 'maxLength': 200, 'pattern': r'\S'}}},
        **{key: {'type': 'string', 'pattern': r'^chg_[A-Za-z0-9_-]{3,64}(?![\s\S])'}
           for key in ('changeSetId', 'heldSince')},
    },
}
_STORED = Draft202012Validator(ENTRY_SCHEMA)
_INPUT = Draft202012Validator({**ENTRY_SCHEMA, 'required': ['reason']})


class DraftHoldError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def reserved_annotation():
    return {FIELD: {'schema': ENTRY_SCHEMA,
                    'example': {'reason': 'Wait for the provider contract',
                                'until': {'kind': 'external', 'ref': 'PROVIDER-42'},
                                'changeSetId': 'chg_hold_example', 'heldSince': 'chg_hold_example'},
                    'note': 'A hold postpones a draft decision. Write reason and optional until; Core stamps '
                            'changeSetId and heldSince. Renewals keep the original hold age.'}}


def hold_value(node):
    content = node.get('content') if isinstance(node, dict) else None
    return content.get(FIELD) if isinstance(content, dict) else None


def read_hold(node):
    value = hold_value(node)
    if value is None and (not isinstance(node, dict) or FIELD not in (node.get('content') or {})):
        return None
    error = next(_STORED.iter_errors(value), None)
    return {'problem': error.message} if error else deepcopy(value)


def hold_changed(before, after):
    if after is None:
        return False
    present_before = isinstance(before, dict) and FIELD in (before.get('content') or {})
    present_after = FIELD in (after.get('content') or {})
    return present_before != present_after or hold_value(before) != hold_value(after)


def semantic(hold):
    return {key: deepcopy(hold[key]) for key in ('reason', 'until') if key in hold} if isinstance(hold, dict) else hold


def open_question_ids(node):
    from .conflict_record import read_conflicts
    from .inferred_record import read_inferred
    return {row.get('id') for row in [*read_conflicts(node), *read_inferred(node)] if row.get('state') == 'open'}


def write_errors(before, after, *, estimate, nodes=None):
    value = hold_value(after)
    if FIELD not in (after.get('content') or {}) or (before is not None and value == hold_value(before) and value is not None):
        return []
    if before is None:
        return [('HOLD_ON_CREATE', 'create the Node first, then hold it in a separate Proposal')]
    if after.get('lifecycle') != 'draft':
        return [('HOLD_ON_SETTLED', 'only a draft Node can be held')]
    if estimate:
        return [('HOLD_ON_ESTIMATE', 'answer the estimate questions first with inspan answers')]
    if isinstance(value, dict) and isinstance(value.get('reason'), str) and len(value['reason']) > MAX_REASON:
        return [('HOLD_TOO_LONG', f'hold reason must be at most {MAX_REASON} characters')]
    # Host stamps are ignored, including malformed stamps. Only Core may supply these values.
    candidate = {key: val for key, val in value.items() if key not in ('changeSetId', 'heldSince')} if isinstance(value, dict) else value
    error = next(_INPUT.iter_errors(candidate), None)
    problem = error.message if error else None
    if not problem:
        from .validate_proposal import is_placeholder
        if is_placeholder(candidate['reason']) or (candidate.get('until') and is_placeholder(candidate['until']['ref'])):
            problem = 'replace the hold placeholder with a concrete reason and reference'
        until = candidate.get('until') or {}
        if until.get('kind') == 'question' and until['ref'] not in open_question_ids(after):
            problem = 'until.question must name an open qi_ or cf_ item on this Node'
        if until.get('kind') == 'implementation' and nodes is not None:
            if not any(until['ref'] in (node.get('id'), node.get('key'), *node.get('keyAliases', ()))
                       for node in nodes.values()):
                problem = 'until.implementation must name a live Node ID or key'
    return [('HOLD_MALFORMED', problem + '; see inspan content-schemas --node KEY reservedAnnotations')] if problem else []


def stamped(before, after, change_id, held_since):
    return {**semantic(hold_value(after)), 'changeSetId': change_id, 'heldSince': held_since}


def stamp_errors(change_id, before, after):
    if not hold_changed(before, after) or FIELD not in (after.get('content') or {}):
        return []
    value = read_hold(after)
    if not value or 'problem' in value:
        return ['the draft hold is malformed']
    old = read_hold(before) or {}
    if value['changeSetId'] != change_id or value['heldSince'] not in (change_id, old.get('heldSince')):
        return ['draft hold stamps must be supplied by the compiler for this ChangeSet']
    return []


def check_holds(writes, live, operations, change_id, project):
    """Validate compiler writes and append authoritative hold stamps to their patches."""
    from .inferred_record import standing
    history = spans = positions = None
    compiled = {op['id']: op for op in operations}
    for op_id, before, after, _paths in writes:
        if after is None or FIELD not in (after.get('content') or {}):
            continue
        old, new = hold_value(before), hold_value(after)
        if old == new and new is not None:
            continue
        if before is not None and new is not None and semantic(old) == semantic(new):
            value = deepcopy(old)
        else:
            errors = write_errors(before, after, estimate=standing(after) == 'estimate', nodes=live)
            if errors:
                code, message = errors[0]
                raise DraftHoldError(code, f'{op_id}: {message}')
            held_since = change_id
            old_read = read_hold(before)
            if old_read and 'problem' not in old_read:
                if history is None:
                    from .history import HistoryQuery
                    from .draft_age import draft_settings, draft_spans
                    from .model_store import read_snapshot, project_access, decode_json
                    history = HistoryQuery(project)
                    with project_access(project, mode='read') as root:
                        grace = draft_settings(decode_json(read_snapshot(root)['config.json']))['graceChangeSets']
                    positions = {entry['changeSetId']: pos for pos, entry in enumerate(reversed(history.committed_changes()))}
                    spans = draft_spans(project, history, [node['id'] for _, _, node, _ in writes if node], grace)
                span = spans.get(after['id'], {})
                since_pos = positions.get(old_read['heldSince'], -1)
                entered_pos = positions.get((span.get('enteredDraft') or {}).get('changeSetId'), len(positions))
                if since_pos >= entered_pos:
                    held_since = old_read['heldSince']
            value = stamped(before, after, change_id, held_since)
        compiled[op_id]['patch'].append({'op': 'add', 'path': '/content/' + FIELD, 'value': deepcopy(value)})
        after['content'][FIELD] = deepcopy(value)
        live[after['id']]['content'][FIELD] = deepcopy(value)
