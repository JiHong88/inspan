"""Append-only human audit samples and verdicts, outside model snapshots and approval hashes."""
from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
import hashlib
import uuid

from . import migration
from .apply_engine import ApplyError, check_documents, timestamp
from .history import HistoryQuery
from .inferred_record import read_inferred, standing
from .model_store import atomic_write, decode_json, document_hash, encode_json, project_access, read_snapshot, safe_path, time_order
from .resources import SCHEMA_VERSION, bundled_validator, schema_messages
from .scan_refs import checked_inventory, explicit_unsupported as unsupported_operations
from .skeleton import node_slot, read_skeleton

FOLDER = 'audits'
SCHEMA = 'audit-record.schema.json'
CODE = 'INVALID_AUDIT'
FLAGS = ('estimate', 'outside', 'explicit_unsupported', 'ai_resolved')


def _check(record):
    errors = schema_messages(bundled_validator(SCHEMA), record)
    if errors:
        raise ApplyError(CODE, '; '.join(errors[:5]))


def _person(by):
    if not isinstance(by, str) or not by.strip() or len(by.strip()) > 200 or by.strip().lower().startswith('ai:'):
        raise ApplyError('INVALID_INPUT', '--by must name the person (1..200 characters), never an ai: name')
    return by.strip()


def _actor(root, by, ai, reason, evidence):
    if ai is None:
        if reason is not None or evidence:
            raise ApplyError('INVALID_INPUT', 'audit reason/evidence require an AI actor')
        return _person(by), 'interactive_tty', {}
    from .ai_decisions import check_actor, decision_text, effective_ai_scope, evidence_items
    if by is not None:
        raise ApplyError('INVALID_INPUT', 'name either the person or the AI, not both')
    if effective_ai_scope(root) != 'all':
        raise ApplyError('AI_NOT_DECIDABLE', 'an AI audit requires effective approval.aiScope all')
    return check_actor(ai), 'ai_decision', {'scope': 'all', 'reason': decision_text(reason, '--reason'),
                                          'evidence': evidence_items(evidence)}


def records(root):
    try:
        folder = safe_path(root, FOLDER)
    except ValueError as exc:
        raise ApplyError(CODE, str(exc)) from exc
    found = []
    if folder.exists() and not folder.is_dir():
        raise ApplyError(CODE, 'audits must be a directory')
    for path in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        try:
            record = decode_json(safe_path(root, path.relative_to(root)).read_bytes())
            _check(record)
            if path.name != record['id'] + '.json':
                raise ApplyError(CODE, 'audit record ID does not match its file name')
            found.append(record)
        except ApplyError:
            raise
        except (OSError, ValueError, TypeError) as exc:
            raise ApplyError(CODE, f'{path.name}: {exc}') from exc
    return found


def active(records):
    return max((item for item in records if item['kind'] == 'audit_start'),
               key=lambda item: time_order(item['startedAt'], item['id']), default=None)


def design_hash(node):
    value = {key: node.get(key) for key in ('layer', 'type', 'title', 'summary')}
    value['content'] = {key: data for key, data in node.get('content', {}).items() if not key.startswith('x-')}
    return document_hash(value)


def population(query, history, *, explicit_unsupported=None):
    sk, rows = read_skeleton(query.nodes), []
    skeleton_nodes = {sk.root_id, *[item['nodeId'] for item in sk.domains.values()]} if sk else set()
    for key, op in sorted(migration.scan_origin_ids(query, history).items()):
        node, flags = query.nodes[key], []
        basis = op.get('basis', 'unknown')
        if basis not in ('user_explicit', 'source_explicit', 'inferred'):
            basis = 'unknown'
        if standing(node) == 'estimate':
            flags.append('estimate')
        if 'skeleton:outside' in op.get('sourceRefs', []) or key not in skeleton_nodes and node_slot(node) is None:
            flags.append('outside')
        if explicit_unsupported is not None and key in explicit_unsupported:
            flags.append('explicit_unsupported')
        if any(item['state'] == 'resolved' and str(item.get('resolution', {}).get('decidedBy', '')).startswith('ai:') for item in read_inferred(node)):
            flags.append('ai_resolved')
        rows.append({'nodeId': key, 'layer': node['layer'], 'basis': basis, 'stratum': node['layer'] + '/' + basis, 'flags': flags})
    return rows


def explicit_unsupported_ids(query, history, inventory):
    try:
        checked_inventory(inventory)
    except ValueError as exc:
        raise ApplyError('INVALID_INPUT', str(exc)) from exc
    origin = migration.scan_origin_ids(query, history)
    operations = [{'opId': op['id'], 'action': 'create_node', 'basis': op.get('basis', 'unknown'),
                   'sourceRefs': op.get('sourceRefs', []), 'node': op.get('data', {})} for op in origin.values()]
    unsupported = set(unsupported_operations({'operations': operations}, inventory))
    return {key for key, op in origin.items() if op['id'] in unsupported}


def tickets(node_id, seed, flagged):
    return [hashlib.sha256(f'{seed}\x00{node_id}\x00{n}'.encode('utf-8')).hexdigest() for n in range(2 if flagged else 1)]


def draw(population, seed, size):
    size = min(size, len(population))
    if size <= 0:
        return []
    groups, all_tickets = defaultdict(list), []
    by_id = {item['nodeId']: item for item in population}
    for item in population:
        values = [(ticket, item['nodeId']) for ticket in tickets(item['nodeId'], seed, bool(item['flags']))]
        groups[item['stratum']].extend(values)
        all_tickets.extend(values)
    total = len(all_tickets)
    exact = {name: Fraction(size * len(values), total) for name, values in groups.items()}
    quotas = {name: int(value) for name, value in exact.items()}
    remainder = size - sum(quotas.values())
    for name in sorted(groups, key=lambda name: (-(exact[name] - quotas[name]), name))[:remainder]:
        quotas[name] += 1
    if size >= len(groups):
        for name in sorted(groups):
            if quotas[name] == 0:
                donor = min((other for other in groups if quotas[other] > 1), key=lambda other: (-quotas[other], other))
                quotas[donor] -= 1
                quotas[name] += 1
    picked = set()
    for name in sorted(groups):
        count = 0
        for _, key in sorted(groups[name]):
            if count >= quotas[name]:
                break
            if key not in picked:
                picked.add(key)
                count += 1
    for _, key in sorted(all_tickets):
        if len(picked) >= size:
            break
        picked.add(key)
    first = {key: min(tickets(key, seed, bool(by_id[key]['flags']))) for key in picked}
    return [deepcopy(by_id[key]) for key in sorted(picked, key=lambda key: (first[key], key))]


def _preview(root, seed, inventory):
    if not isinstance(seed, str) or not seed.strip() or len(seed) > 200:
        raise ApplyError('INVALID_INPUT', '--seed must be nonblank and at most 200 characters')
    snapshot = read_snapshot(root)
    settings = migration.effective(root, snapshot)
    if settings is None:
        raise ApplyError('MIGRATION_OFF', 'a person must turn config migration on before starting an audit')
    query, _ = check_documents(snapshot)
    history = HistoryQuery(root)
    unsupported = explicit_unsupported_ids(query, history, inventory) if inventory is not None else None
    people = population(query, history, explicit_unsupported=unsupported)
    if not people:
        raise ApplyError('INVALID_INPUT', 'there are no live scan-origin Nodes to audit')
    changes = history.committed_changes()
    result = {'seed': seed, 'auditSize': settings['gate']['auditSize'], 'population': len(people),
              'headChangeSetId': changes[0]['changeSetId'] if changes else None,
              'weights': {'explicitUnsupported': 'checked' if inventory is not None else 'not_checked'},
              'sample': draw(people, seed, settings['gate']['auditSize'])}
    return result, query, history, settings


def preview(project, seed, *, inventory=None):
    with project_access(project, mode='read') as root:
        return _preview(root, seed, inventory)[0]


def start(project, seed, *, by=None, inventory=None, expect, ai=None, reason=None, evidence=None):
    with project_access(project) as root:
        by, via, decision = _actor(root, by, ai, reason, evidence)
        result, query, _, _ = _preview(root, seed, inventory)
        if [item['nodeId'] for item in result['sample']] != list(expect):
            raise ApplyError('AUDIT_SAMPLE_MOVED', 'the model changed while you confirmed; run it again')
        result.update(schemaVersion=SCHEMA_VERSION, kind='audit_start', id='aud_' + uuid.uuid4().hex,
                      startedBy=by, startedAt=timestamp('microseconds'), startedVia=via, **decision)
        result['sample'] = [{**item, 'designHash': design_hash(query.nodes[item['nodeId']])} for item in result['sample']]
        _check(result)
        atomic_write(safe_path(root, f'{FOLDER}/{result["id"]}.json'), encode_json(result))
        return result


def record(project, node_ref, verdict, *, by=None, note=None, ai=None, reason=None, evidence=None):
    if verdict not in ('pass', 'fail'):
        raise ApplyError('INVALID_INPUT', '--verdict must be pass or fail')
    if note is not None and (not isinstance(note, str) or not note.strip() or len(note) > 1000):
        raise ApplyError('INVALID_INPUT', '--note must be nonblank and at most 1000 characters')
    with project_access(project) as root:
        by, via, decision = _actor(root, by, ai, reason, evidence)
        current = active(records(root))
        if current is None:
            raise ApplyError('AUDIT_NOT_STARTED', 'start the audit at a terminal: inspan audit start --seed <seed> --by <your name>')
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        key = node_ref if node_ref in query.nodes else next((key for key, node in query.nodes.items() if node.get('key') == node_ref), node_ref)
        if not any(item.get('nodeId') == key for item in current['sample']):
            raise ApplyError('AUDIT_NOT_SAMPLED', f'{node_ref} is not in the active audit sample')
        result = {'schemaVersion': SCHEMA_VERSION, 'kind': 'audit_verdict', 'id': 'av_' + uuid.uuid4().hex,
                  'auditId': current['id'], 'nodeId': key, 'verdict': verdict, 'recordedBy': by,
                  'recordedAt': timestamp('microseconds'), 'recordedVia': via, **decision}
        if note is not None:
            result['note'] = note
        _check(result)
        atomic_write(safe_path(root, f'{FOLDER}/{result["id"]}.json'), encode_json(result))
        return result


def state(root, query, history, settings):
    found = records(root)
    current = active(found)
    if current is None:
        return {'auditId': None, 'size': 0, 'population': 0, 'judged': 0, 'fails': 0, 'unjudged': [], 'failed': [], 'outdated': False, 'previous': 0}
    verdicts = {}
    for item in sorted((item for item in found if item['kind'] == 'audit_verdict' and item['auditId'] == current['id']), key=lambda item: time_order(item['recordedAt'], item['id'])):
        verdicts[item['nodeId']] = item
    deleted = set()
    for entry in history.committed_changes():
        if entry['changeSetId'] == current['headChangeSetId']:
            break
        deleted.update(op.get('targetId') for op in entry['record'].get('operations', []) if op.get('entity') == 'node' and op.get('action') in ('delete', 'split', 'merge'))
    failed, unjudged = [], []
    for item in current['sample']:
        key = item.get('nodeId')
        node = query.nodes.get(key)
        reason = ('deleted' if item.get('erased') or node is None or node.get('lifecycle') == 'deprecated' or key in deleted else
                  'edited' if design_hash(node) != item['designHash'] else
                  'verdict' if verdicts.get(key, {}).get('verdict') == 'fail' else None)
        if reason:
            failed.append({'nodeId': key, 'key': node.get('key') if node else None, 'reason': reason})
        elif key not in verdicts:
            unjudged.append({'nodeId': key, 'key': node.get('key'), 'stratum': item['stratum']})
    now = len(migration.scan_origin_ids(query, history))
    required_size = min(settings['gate']['auditSize'], now) if settings is not None else 0
    return {'auditId': current['id'], 'size': len(current['sample']), 'population': current['population'],
            'judged': len(current['sample']) - len(unjudged), 'fails': len(failed), 'unjudged': unjudged, 'failed': failed,
            'outdated': (now > current['population'] * (1 + migration.AUDIT_DRIFT)
                         or len(current['sample']) < required_size), 'now': now,
            'previous': sum(item['kind'] == 'audit_start' for item in found) - 1}
