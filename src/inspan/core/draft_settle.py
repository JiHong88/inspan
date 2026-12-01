"""Build one draft-settlement Proposal, grouping only identical approval routes.

The host supplies decisions. Core checks them against the live model, compiles and
prepares dry runs, and returns a document; it never approves or applies that document.
"""
from collections import Counter
from copy import deepcopy
import hashlib
import json

from .resources import SCHEMA_VERSION, bundled_validator, schema_messages
from .model_store import decode_json, project_access, read_snapshot
from .inferred_record import open_inferred, standing
from .conflict_record import read_conflicts

SETTLE_PART_MAX, SETTLE_PART_LOOP = 50, 20


class DraftSettleError(ValueError):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)

    def as_dict(self):
        return {'code': self.code, 'message': str(self)}


def read_settle(document):
    from .answers import string_leaves
    from .validate_proposal import is_placeholder
    if isinstance(document, dict) and 'settle' in document and 'items' in document:
        raise DraftSettleError('SETTLE_MIXED', 'settle and answer items use separate input documents')
    errors = schema_messages(bundled_validator('answers.schema.json'), document)
    if errors or not isinstance(document, dict) or 'settle' not in document:
        raise DraftSettleError('SETTLE_INVALID', '; '.join(errors) or 'settle is required')
    if any(is_placeholder(value) for _, value in string_leaves(document)):
        raise DraftSettleError('SETTLE_INVALID', 'fill every settlement template placeholder')
    ids = [item['nodeId'] for item in document['settle']]
    if len(set(ids)) != len(ids):
        raise DraftSettleError('SETTLE_DUPLICATE_NODE', 'each Node may occur only once in settle')
    return dict(deepcopy(document), to=document.get('to', 'review'))


def _operation(item, suffix, action, **fields):
    refs = list(dict.fromkeys(entry['reference'] for entry in item.get('evidence', ())))
    token = hashlib.sha256((item['nodeId'] + ':' + suffix).encode()).hexdigest()[:16]
    return {'opId': 'op_settle_' + token, 'action': action, 'basis': 'inferred', 'reason': item['reason'],
            **({'sourceRefs': refs} if refs else {}), **fields}


def _edge_key(edge):
    endpoints = sorted((edge['from'], edge['to'])) if edge['type'] == 'related_to' else (edge['from'], edge['to'])
    return (edge['type'], *endpoints)


def _node(query, ref):
    identifier = next((node['id'] for node in query.nodes.values()
                       if ref == node.get('key') or ref in node.get('keyAliases', ())), ref)
    return query.get_node(identifier)


def item_operations(query, item, part_ids):
    """Ordinary Proposal operations, including exact reference moves for trash into a survivor."""
    node = _node(query, item['nodeId'])
    nid = node['id']
    action = item['action']
    if action in ('promote', 'deprecate'):
        target = item.get('to', 'review') if action == 'promote' else 'deprecated'
        return [_operation(item, 'transition', 'transition_node', nodeId=nid, expectedRevision=item['revision'],
                           fromLifecycle=node['lifecycle'], toLifecycle=target)]
    if action == 'hold':
        if 'hold' not in item:
            raise DraftSettleError('HOLD_MALFORMED', 'hold action requires hold {reason, until?}')
        from .draft_hold import write_errors
        after = deepcopy(node)
        after['content']['x-draftHold'] = deepcopy(item['hold'])
        errors = write_errors(node, after, estimate=standing(after) == 'estimate', nodes=query.nodes)
        if errors:
            raise DraftSettleError(*errors[0])
        return [_operation(item, 'hold', 'update_node', nodeId=nid, expectedRevision=item['revision'],
                           changes=[{'op': 'add', 'path': '/content/x-draftHold', 'value': deepcopy(item['hold'])}])]
    if action == 'merge':
        raise DraftSettleError('SETTLE_MERGE_SEPARATE', 'write a separate restructuring Proposal for merge')
    refs = query.get_node_references(nid)['references']
    into = item.get('into')
    if refs and not into:
        raise DraftSettleError('REFERENCES_REMAIN', 'move the Node references with into, or clear them first')
    operations = []
    if into:
        try:
            survivor = _node(query, into)
        except KeyError as exc:
            raise DraftSettleError('SETTLE_INTO_INVALID', 'into must name a live surviving Node') from exc
        target = survivor['id']
        if target == nid or target in part_ids or survivor.get('lifecycle') == 'deprecated':
            raise DraftSettleError('SETTLE_INTO_INVALID', 'into cannot be this Node or a Node being trashed in the part')
        if any(ref['entity'] not in ('edge', 'artifact', 'view') for ref in refs):
            raise DraftSettleError('REFERENCES_REMAIN', 'some references require an explicit restructuring Proposal')
        keys = {_edge_key(edge) for edge in query.edges.values() if nid not in (edge['from'], edge['to'])}
        for edge in sorted(query.edges.values(), key=lambda e: e['id']):
            if nid not in (edge['from'], edge['to']):
                continue
            after = dict(edge, **{end: target if edge[end] == nid else edge[end] for end in ('from', 'to')})
            key = _edge_key(after)
            if after['from'] == after['to'] or key in keys:
                operations.append(_operation(item, edge['id'], 'unlink_nodes', edgeId=edge['id'],
                                              expectedRevision=edge['revision']))
            else:
                keys.add(key)
                operations.append(_operation(item, edge['id'], 'update_edge', edgeId=edge['id'],
                                              expectedRevision=edge['revision'], changes=[
                                                  {'op': 'replace', 'path': '/' + end, 'value': target}
                                                  for end in ('from', 'to') if edge[end] == nid]))
        for artifact in sorted(query.artifacts.values(), key=lambda a: a['id']):
            changes = [{'op': 'replace', 'path': f'/bindings/{i}/nodeId', 'value': target}
                       for i, binding in enumerate(artifact.get('bindings', ())) if binding['nodeId'] == nid]
            if changes:
                operations.append(_operation(item, artifact['id'], 'update_artifact', artifactId=artifact['id'],
                                              expectedRevision=artifact['revision'], changes=changes))
        for view in sorted(query.views.values(), key=lambda v: v['id']):
            sections = deepcopy(view['sections'])
            changed = False
            for section in sections:
                if nid in section.get('nodeIds', ()):
                    section['nodeIds'] = list(dict.fromkeys(target if value == nid else value
                                                         for value in section['nodeIds']))
                    changed = True
            if changed:
                operations.append(_operation(item, view['id'], 'update_view', viewId=view['id'],
                                              expectedRevision=view['revision'], changes=[
                                                  {'op': 'replace', 'path': '/sections', 'value': sections}]))
    operations.append(_operation(item, 'delete', 'delete_node', nodeId=nid, expectedRevision=item['revision']))
    return operations


def requirement_signature(prepared):
    req = prepared['approvalRequirement']
    defer = req.get('deferral') or {}
    return (req['required'], req['effectiveMode'], tuple(sorted(
        rule['rule'] + (':' + rule['reason'] if rule.get('reason') else '') for rule in req.get('requiredBy', ()))),
        tuple(req.get('explicitRiskFlags', ())), tuple((req.get('operationReview') or {}).get('matched', ())),
        defer.get('status'), tuple(defer.get('blockedBy', ())), (req.get('aiDecision') or {}).get('decidable'),
        bool(req.get('humanTerminal')), bool(req.get('importantChanges')))


def _bucket(query, item):
    from .approval import RULE_TYPES
    node = query.nodes[item['nodeId']]
    policy = query.config['approval']
    content = node['content']
    return (item['action'], item.get('to'), node['layer'],
            policy.get('layerModes', {}).get(node['layer'], policy['defaultMode']),
            node['layer'] == 'L0' or node['layer'] == 'L1' and node['type'] in RULE_TYPES,
            bool(content.get('x-important')), bool(content.get('x-skeleton')), bool(item.get('into')))


def _proposal(document, items, operations):
    fingerprint = hashlib.sha256(json.dumps(document, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]
    first = next(i for i, item in enumerate(document['settle'], 1) if item['nodeId'] == items[0]['nodeId'])
    counts = Counter(item['action'] for item in items)
    return {'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal',
            'proposalId': f'prop_settle-{fingerprint}-{first}', 'status': 'ready',
            'summary': f'Settle {len(items)} draft(s): ' + ', '.join(f'{action} {n}' for action, n in counts.items()),
            'operations': operations, 'questions': []}


def _coalesce(operations):
    """Combine disjoint patches to the same record; conflicting moves remain separate parts."""
    result, targets = [], {}
    for operation in operations:
        op = deepcopy(operation)
        target = next((op[key] for key in ('nodeId', 'edgeId', 'artifactId', 'viewId') if key in op), None)
        if target not in targets:
            targets[target] = op
            result.append(op)
        elif op == targets[target]:
            continue
        elif op['action'] == targets[target]['action'] and 'changes' in op:
            current = targets[target]
            by_path = {patch['path']: patch for patch in current['changes']}
            if any(patch['path'] in by_path and patch != by_path[patch['path']] for patch in op['changes']):
                raise DraftSettleError('ANSWER_OPERATION_CONFLICT', 'reference moves overlap; settle these Nodes separately')
            current['changes'].extend(patch for patch in op['changes'] if patch['path'] not in by_path)
        else:
            raise DraftSettleError('ANSWER_OPERATION_CONFLICT', 'two settlement decisions touch the same record')
    return result


def settle_part(project, decisions, *, max_ops=None, drop_stale=False, ai=None):
    from .ai_decisions import effective_decider, is_actor
    from .apply_engine import ApplyError, check_documents, prepare_apply
    from .proposal_compiler import CompileError, compile_proposal
    from .prepared_requests import waiting_requests
    from .draft_age import ever_confirmed
    from .history import HistoryQuery
    from .change_review import deferred_queue
    decisions = read_settle(decisions)
    result = {'kind': 'answers_result', 'mode': 'settle', 'status': 'nothing', 'proposal': None,
              'separate': [], 'excluded': [], 'dropped': [], 'refused': [], 'warnings': [], 'remaining': 0, 'next': []}
    with project_access(project) as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        decider = effective_decider(root, snapshot)
        if ai and decider != 'ai':
            raise DraftSettleError('AI_DECIDES_OFF', '--ai requires effective AI decision mode')
        if decider == 'ai' and not is_actor(ai):
            raise DraftSettleError('INVALID_INPUT', 'AI decision mode requires --ai NAME')
        waiting = waiting_requests(root, snapshot)
        pending = set()
        for row in waiting:
            try:
                from pathlib import Path
                request = decode_json(Path(row['path']).read_bytes())
                pending.update(op['targetId'] for op in request['changeSet']['operations'] if op['entity'] == 'node')
            except (OSError, ValueError, KeyError, TypeError):
                continue
        limit = max_ops if max_ops is not None else (SETTLE_PART_LOOP if waiting or
                 query.config['approval'].get('deferReview') is not None else SETTLE_PART_MAX)
        if type(limit) is not int or not 1 <= limit <= SETTLE_PART_MAX:
            raise DraftSettleError('INVALID_INPUT', '--max-ops is 1..50')
        history = HistoryQuery(root, index=False)
        queue = deferred_queue(root, history)
        result['deferQueue'] = {'open': queue['open'], 'maxOpen': queue['maxOpen'], 'fullAfter': False}
        usable, seen = [], set()
        for index, original in enumerate(decisions['settle']):
            item = dict(original, to=decisions['to'])
            try:
                node = _node(query, item['nodeId'])
            except KeyError:
                node = None
            if node is None or node['revision'] != item['revision']:
                result['dropped' if drop_stale else 'refused'].append(
                    {'nodeId': item['nodeId'], 'code': 'SETTLE_STALE', 'message': 'read the current Node revision again'})
                continue
            item['nodeId'] = node['id']
            decisions['settle'][index]['nodeId'] = node['id']
            if node['id'] in seen:
                raise DraftSettleError('SETTLE_DUPLICATE_NODE', 'a key and ID refer to the same Node twice')
            seen.add(node['id'])
            if node['id'] in pending:
                result['excluded'].append({'nodeId': node['id'], 'code': 'SETTLE_PENDING_ELSEWHERE'})
                continue
            code = message = suggest = None
            if item['action'] == 'merge':
                code, message = 'SETTLE_MERGE_SEPARATE', 'write a separate restructuring Proposal'
            elif item['action'] == 'promote' and item['to'] == 'review' and standing(node) == 'estimate':
                code, message = 'ESTIMATE_NOT_DRAFT', 'answer the open estimate questions before promotion'
            elif item['action'] == 'deprecate' and not ever_confirmed(history, node['id']):
                code, message, suggest = 'DEPRECATE_NEVER_CONFIRMED', 'a draft never confirmed is trashed, not deprecated', 'trash'
            elif node['lifecycle'] != ('review' if item['action'] == 'promote' and item['to'] == 'approved' else 'draft'):
                code, message = 'SETTLE_INVALID', 'the Node is not in the lifecycle this settlement action requires'
            if code:
                result['refused'].append({'nodeId': node['id'], 'code': code, 'message': message,
                                           **({'suggest': suggest} if suggest else {})})
            else:
                usable.append(item)
        if result['refused']:
            result.update(status='refused', remaining=len(usable))
            return result
        if not usable:
            return result
        groups = {}
        for item in usable:
            groups.setdefault(_bucket(query, item), []).append(item)
        regular, separate = [], []

        def prepare(items):
            operations = _coalesce([op for item in items for op in item_operations(query, item,
                                     {i['nodeId'] for i in items if i['action'] == 'trash'})])
            proposal = _proposal(decisions, items, operations)
            change, _ = compile_proposal(proposal, root)
            return proposal, prepare_apply(root, change)

        for group in groups.values():
            for item in group[:2 * limit]:
                try:
                    proposal, prepared = prepare([item])
                except (DraftSettleError, CompileError, ApplyError) as exc:
                    result['refused'].append({'nodeId': item['nodeId'], 'code': exc.code, 'message': str(exc)})
                    continue
                req = prepared['approvalRequirement']
                all_ai = (req.get('aiDecision') or {}).get('scope') == 'all' and (req.get('aiDecision') or {}).get('decidable')
                special = not all_ai and (req.get('humanTerminal') or {'important_change', 'skeleton_change'} & set(req['riskFlags']))
                row = (item, proposal, prepared, requirement_signature(prepared))
                if special:
                    separate.append(row)
                    result['separate'].append({'nodeId': item['nodeId'], 'why': 'human_terminal' if req.get('humanTerminal')
                                                else next(r for r in ('important_change', 'skeleton_change') if r in req['riskFlags'])})
                else:
                    regular.append(row)
            if regular:
                break  # the first ordinary approval group takes precedence over terminal-only groups
        if result['refused']:
            result.update(status='refused', remaining=len(usable))
            return result
        rows = regular or separate[:1]
        if not rows:
            return result
        signature = rows[0][3]
        picked, count = [], 0
        for item, proposal, _, sig in rows:
            if sig != signature:
                continue
            length = len(proposal['operations'])
            if count + length > limit:
                break
            picked.append(item)
            count += length
        if not picked:
            return dict(result, status='refused', refused=[{'nodeId': rows[0][0]['nodeId'], 'code': 'SETTLE_INVALID',
                        'message': 'this settlement needs more operations than --max-ops; raise it or move references first'}])
        while True:
            try:
                proposal, prepared = prepare(picked)
                stable = requirement_signature(prepared) == signature
            except (DraftSettleError, CompileError, ApplyError):
                if len(picked) == 1:
                    raise
                stable = False
            if stable or len(picked) == 1:
                break
            picked = picked[:max(1, len(picked) // 2)]
        req = prepared['approvalRequirement']
        route = ('ai' if (req.get('aiDecision') or {}).get('scope') == 'all' and (req.get('aiDecision') or {}).get('decidable') else
                 'human_terminal' if req.get('humanTerminal') else 'deferred' if
                 (req.get('deferral') or {}).get('status') == 'deferred' else 'none' if not req['required'] else
                 'ai' if (req.get('aiDecision') or {}).get('decidable') else 'person')
        rules = sorted({rule['rule'] + (':' + rule['reason'] if rule.get('reason') else '') for rule in req['requiredBy']})
        result.update(status='written', proposal=proposal, remaining=len(usable) - len(picked),
                      part={'nodeIds': [item['nodeId'] for item in picked], 'operations': len(proposal['operations']),
                            'route': route, 'signature': {'required': req['required'], 'effectiveMode': req['effectiveMode'],
                                                       'rules': rules, 'deferral': req.get('deferral')}})
        result['deferQueue']['fullAfter'] = route == 'deferred' and queue['open'] + 1 >= queue['maxOpen']
        for item in picked:
            if item['action'] in ('deprecate', 'trash'):
                node = query.nodes[item['nodeId']]
                ids = [row['id'] for row in open_inferred(node)] + [row['id'] for row in read_conflicts(node) if row['state'] == 'open']
                if ids:
                    result['warnings'].append('SETTLE_CLOSES_RECORD: ' + node['id'] + ': ' + ', '.join(ids))
            if item.get('into'):
                for op in item_operations(query, item, {i['nodeId'] for i in picked if i['action'] == 'trash'}):
                    if op['action'] == 'unlink_nodes':
                        result['warnings'].append('EDGE_DROPPED_ON_MOVE: ' + op['edgeId'])
        command = ['inspan', 'change', 'P']
        if route == 'ai':
            evidence = [entry for item in picked for entry in item.get('evidence', ())][:20]
            command += ['--ai-decide', ai, '--reason', '; '.join(item['reason'] for item in picked)[:1000]]
            for entry in evidence:
                command += ['--evidence', entry['reference'], entry['description']]
        result['next'] = [command]
        return result
