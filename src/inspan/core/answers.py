"""Deterministically turn host-authored answers into an ordinary, reviewable Proposal.

This module does no I/O and never approves or applies a change. Rows and Nodes must come
from one model snapshot; the ordinary compiler verifies the resulting Proposal again.
"""
from copy import deepcopy
import hashlib
import json

from .conflict_record import read_conflicts
from .inferred_record import read_inferred
from .resources import SCHEMA_VERSION, bundled_validator, schema_messages
from .validate_proposal import REPAIR_ACTIONS, is_placeholder

ANSWER_KINDS = ('conflict', 'inferred', 'ledger_applied')
ANSWER_ACTIONS = ('answer', 'move')
ANSWER_PART_MAX = 50
OPERATION_ACTIONS = ('create_node', 'update_node', 'link_nodes', 'unlink_nodes', 'update_edge', 'delete_node')
HUMAN_ONLY_ACTIONS = ('update_config', *sorted(REPAIR_ACTIONS))


class AnswerError(ValueError):
    def __init__(self, code, message, problems=()):
        self.code, self.message, self.problems = code, message, list(problems)
        super().__init__(message)

    def as_dict(self):
        return {'code': self.code, 'message': self.message, 'problems': self.problems}


def answer_kind(category, row):
    if category == 'conflicts' and row.get('state') == 'open':
        return 'conflict'
    if category in ('questions', 'estimates') and row.get('kind') == 'inferred_question':
        return 'inferred'
    if category == 'questions' and row.get('state') == 'carried':
        return 'ledger_applied'
    return None


def answer_via(category, row):
    if answer_kind(category, row):
        return 'answers'
    if category == 'questions' and row.get('state') in ('open', 'stale'):
        return 'relink'
    return None


def answer_template(category, row):
    kind = answer_kind(category, row)
    if kind is None:
        return None
    result = {'itemKey': row['itemKey'], 'kind': kind, 'text': '<the decision>' if kind == 'conflict' else '<the answer>',
              'reason': '<why>', 'evidence': [{'reference': '<where it was decided>' if kind == 'conflict' else
               '<scan:sf_… | path@commit | intake:brief#q_…>', 'description': '<what it showed>'}], 'changes': []}
    if kind == 'conflict':
        result['reading'] = '<index of the chosen reading>'
    if kind == 'ledger_applied':
        result.update(action='answer', nodeId='<one of batchNodeIds>', guess='<what the applied design assumed>')
    return result


def string_leaves(value, path=''):
    """Yield JSON-pointer/string pairs for template placeholder checks."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from string_leaves(child, path + '/' + str(key).replace('~', '~0').replace('/', '~1'))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from string_leaves(child, path + '/' + str(index))


def check_items(document):
    placeholders = [{'pointer': path, 'message': 'replace this placeholder with an answer'}
                    for path, value in string_leaves(document) if is_placeholder(value)]
    if placeholders:
        raise AnswerError('ANSWER_PLACEHOLDER', 'answer input still contains template placeholders', placeholders)
    problems = schema_messages(bundled_validator('answers.schema.json'), document)
    if problems or 'items' not in document or 'to' in document:
        raise AnswerError('ANSWER_INVALID', 'invalid answers input', problems or ['items mode does not accept to'])
    seen, problems = set(), []
    for index, item in enumerate(document['items']):
        key, action = item['itemKey'], item.get('action', 'answer')
        detail = {'itemKey': key, 'index': index}
        if key in seen:
            problems.append(dict(detail, message='duplicate itemKey'))
        seen.add(key)
        if action == 'answer' and not all(field in item for field in ('text', 'evidence')):
            problems.append(dict(detail, message='answer requires text and evidence'))
        if action == 'move' and (not all(field in item for field in ('nodeId', 'guess')) or
                                 any(field in item for field in ('text', 'evidence'))):
            problems.append(dict(detail, message='move requires nodeId and guess and forbids text and evidence'))
    if problems:
        raise AnswerError('ANSWER_INVALID', 'invalid answers', problems)
    return document['items']


def _touches(path, field):
    return isinstance(path, str) and (path in ('', '/content') or path == '/content/' + field
                                    or path.startswith('/content/' + field + '/'))


def _annotation_patch(patch, fields):
    return any(_touches(patch.get(key), field) for key in ('path', 'from') for field in fields)


def assemble(rows, items, nodes, *, decider, ai, proposal_id=None, max_answers=ANSWER_PART_MAX, ai_scope='standard'):
    """Build one bounded part. Node groups stay together whenever the part limit permits."""
    check_items({'items': items})
    if ai and decider != 'ai':
        raise AnswerError('AI_DECIDES_OFF', '--ai requires AI decision mode')
    if decider == 'ai' and not ai:
        raise AnswerError('INVALID_INPUT', 'AI decision mode requires --ai NAME')
    if not isinstance(max_answers, int) or isinstance(max_answers, bool) or not 1 <= max_answers <= ANSWER_PART_MAX:
        raise AnswerError('ANSWER_INVALID', f'max_answers must be 1..{ANSWER_PART_MAX}')
    groups, skipped, problems = {}, [], []

    def problem(code, item, message):
        problems.append({'code': code, 'itemKey': item['itemKey'], 'message': message})

    for item in items:
        found = rows.get(item['itemKey'])
        if found is None:
            skipped.append({'itemKey': item['itemKey'], 'reason': 'not_open'})
            continue
        category, row = found
        kind = answer_kind(category, row)
        if answer_via(category, row) == 'relink':
            problem('ANSWER_VIA_RELINK', item, 'answer this unapplied batch in its Proposal, then run inspan bulk link '
                    f"{row.get('ledger', '<ledger>')} {row.get('batchId', '<batch>')} --proposal-file <proposal.json>")
            continue
        if kind is None or item.get('kind', kind) != kind:
            problem('ANSWER_INVALID', item, 'this row does not accept the requested answer kind')
            continue
        if row.get('ownerHuman') and not (ai and ai_scope == 'all'):
            problem('ANSWER_HUMAN_ONLY', item, 'this question is owned by a person')
        if ai and item.get('basis') == 'user_explicit':
            problem('ANSWER_INVALID', item, 'an AI answer cannot claim user_explicit basis')
        if item.get('action') == 'move' and kind != 'ledger_applied':
            problem('ANSWER_INVALID', item, 'move is only available for applied ledger questions')
        node_id = item.get('nodeId') if kind == 'ledger_applied' else row.get('nodeId')
        if kind == 'ledger_applied' and (node_id not in row.get('batchNodeIds', []) or node_id not in nodes
                                        or nodes[node_id].get('lifecycle') == 'deprecated'):
            problem('ANSWER_NODE_NOT_IN_BATCH', item, 'nodeId must name a live Node written by this batch')
            continue
        if node_id not in nodes:
            problem('ANSWER_INVALID', item, 'the target Node no longer exists')
            continue
        if kind == 'ledger_applied' and not item.get('guess'):
            problem('ANSWER_INVALID', item, 'an applied ledger answer requires guess')
        for patch in item.get('changes', []):
            if _annotation_patch(patch, ('x-conflicts', 'x-inferred')):
                problem('ANSWER_INVALID', item, 'answers owns x-conflicts and x-inferred; changes cannot patch them')
            if ai and ai_scope != 'all' and _annotation_patch(patch, ('x-important',)):
                problem('ANSWER_HUMAN_ONLY', item, 'important-scope changes require a person')
        for op in item.get('operations', []):
            if op.get('action') in HUMAN_ONLY_ACTIONS or 'restructuring' in op or 'structuralSuggestions' in op:
                problem('ANSWER_HUMAN_ONLY', item, 'write this operation in a separate complete Proposal; answers does not assemble it')
            elif op.get('action') not in OPERATION_ACTIONS:
                problem('ANSWER_INVALID', item, 'unsupported answer operation')
            if op.get('action') == 'update_node':
                for patch in op.get('changes', []):
                    if _annotation_patch(patch, ('x-conflicts', 'x-inferred')):
                        problem('ANSWER_INVALID', item, 'extra operations cannot patch answer annotations')
                    if ai and ai_scope != 'all' and _annotation_patch(patch, ('x-important',)):
                        problem('ANSWER_HUMAN_ONLY', item, 'important-scope changes require a person')
            if ai and ai_scope != 'all' and op.get('action') == 'create_node' and 'x-important' in op.get('node', {}).get('content', {}):
                problem('ANSWER_HUMAN_ONLY', item, 'important-scope changes require a person')
        if kind in ('conflict', 'inferred'):
            identity = row.get('conflictId') if kind == 'conflict' else row.get('questionId')
            reader = read_conflicts if kind == 'conflict' else read_inferred
            record = next((r for r in reader(nodes[node_id]) if r['id'] == identity and r['state'] == 'open'), None)
            if record is None:
                skipped.append({'itemKey': item['itemKey'], 'reason': 'not_open'})
                continue
            if kind == 'conflict' and ('reading' not in item or item['reading'] >= len(record['readings'])):
                problem('ANSWER_INVALID', item, 'reading must select one of the current conflict readings')
        groups.setdefault(node_id, []).append((item, row, kind))
    if problems:
        raise AnswerError(problems[0]['code'], problems[0]['message'], problems)
    part, remaining, full = {}, [], False
    for node_id, group in groups.items():
        size = sum(map(len, part.values()))
        if full or size and size + len(group) > max_answers:
            remaining.extend(item['itemKey'] for item, _, _ in group)
            full = True
        else:
            part[node_id] = group[:max_answers - size]
            remaining.extend(item['itemKey'] for item, _, _ in group[max_answers - size:])
            full = size + len(group) >= max_answers
    operations, decisions, answered, moved, extras = [], [], [], [], []
    for node_id, group in part.items():
        node, patches, reasons, bases, refs = nodes[node_id], [], [], [], []
        inferred = deepcopy(node.get('content', {}).get('x-inferred', []))
        inferred_present = 'x-inferred' in node.get('content', {})
        for item, row, kind in group:
            resolution = {'text': item['text'], 'sources': list(dict.fromkeys(e['reference'] for e in item['evidence']))} \
                if item.get('action', 'answer') == 'answer' else None
            if resolution and ai:
                resolution['decidedBy'] = ai
            if kind in ('conflict', 'inferred'):
                identity = row.get('conflictId') if kind == 'conflict' else row['questionId']
                reader = read_conflicts if kind == 'conflict' else read_inferred
                record = next(r for r in reader(node) if r['id'] == identity and r['state'] == 'open')
                field = 'x-conflicts' if kind == 'conflict' else 'x-inferred'
                if kind == 'conflict':
                    resolution['reading'] = item['reading']
                prefix = f"/content/{field}/{record['index']}"
                patches.extend([{'op': 'replace', 'path': prefix + '/status', 'value': 'resolved'},
                                {'op': 'add', 'path': prefix + '/resolution', 'value': resolution}])
            else:
                source_ref = f"{row['proposalId']}#{row['questionId']}"
                identity = 'qi_' + hashlib.sha256(source_ref.encode()).hexdigest()[:16]
                entry = {'id': identity, 'status': 'resolved' if resolution else 'open',
                         'blocking': bool(row.get('blocking')), 'guess': item['guess'],
                         'question': row.get('text', row.get('question', ''))[:2000],
                         'source': {'kind': 'proposal', 'ref': source_ref}}
                if resolution:
                    entry['resolution'] = resolution
                if not isinstance(inferred, list):
                    raise AnswerError('ANSWER_INVALID', f'{node_id} has a malformed x-inferred value')
                existing = next((i for i, value in enumerate(inferred) if isinstance(value, dict)
                                 and value.get('id') == identity), None)
                if existing is not None:
                    inferred[existing] = entry
                    patches.append({'op': 'replace', 'path': f'/content/x-inferred/{existing}', 'value': entry})
                elif not inferred_present:
                    patches.append({'op': 'add', 'path': '/content/x-inferred', 'value': [entry]})
                    inferred_present = True
                    inferred.append(entry)
                else:
                    patches.append({'op': 'add', 'path': '/content/x-inferred/-', 'value': entry})
                    inferred.append(entry)
            patches.extend(deepcopy(item.get('changes', [])))
            reasons.append(item['reason'])
            bases.append(item.get('basis', 'source_explicit'))
            refs.extend(e['reference'] for e in item.get('evidence', []) if e['reference'].startswith(('scan:', 'sec_')))
            extras.extend(deepcopy(item.get('operations', [])))
            (answered if resolution else moved).append(item['itemKey'])
            if ai and resolution:
                decision = {'kind': 'conflict' if kind == 'conflict' else 'question', 'nodeId': node_id,
                            'conflictId' if kind == 'conflict' else 'questionId': identity,
                            'decidedBy': ai, 'decision': item['text'], 'reason': item['reason'],
                            'evidence': deepcopy(item['evidence'])}
                if kind == 'ledger_applied':
                    decision['batchId'] = row['batchId']
                decisions.append(decision)
        operation = {'opId': f'op_ans_{len(operations) + 1}', 'action': 'update_node', 'nodeId': node_id,
                     'expectedRevision': node['revision'], 'changes': patches, 'reason': '; '.join(reasons)[:4000],
                     'basis': bases[0] if len(set(bases)) == 1 else 'source_explicit'}
        if refs:
            operation['sourceRefs'] = list(dict.fromkeys(refs))[:50]
        operations.append(operation)
    op_ids = {op['opId'] for op in operations}
    for op in extras:
        if op.get('action') in ('update_node', 'delete_node') and op.get('nodeId') in part:
            raise AnswerError('ANSWER_OPERATION_CONFLICT', 'an extra operation touches an answer target Node')
        op_id = op.get('opId')
        if not isinstance(op_id, str) or op_id.startswith('op_ans_') or op_id in op_ids:
            raise AnswerError('ANSWER_INVALID', 'extra operation opIds must be unique and cannot start with op_ans_')
        op_ids.add(op_id)
    proposal = None
    if operations:
        identity = {'items': [item['itemKey'] for group in part.values() for item, _, _ in group],
                    'targets': [(node_id, nodes[node_id]['revision']) for node_id in part], 'ai': ai}
        digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:16]
        proposal = {'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal',
                    'proposalId': proposal_id or 'prop_ans_' + digest, 'status': 'ready',
                    'summary': f'Answers to {len(answered) + len(moved)} questions on {len(part)} Nodes (inspan answers)',
                    'operations': operations + extras, 'questions': []}
        if decisions:
            proposal['aiDecisions'] = decisions
    return {'proposal': proposal, 'answered': answered, 'moved': moved, 'remaining': remaining, 'skipped': skipped,
            'counts': {'answers': len(answered), 'moved': len(moved), 'nodes': len(part), 'aiDecisions': len(decisions),
                       'remaining': len(remaining), 'skipped': len(skipped)}}
