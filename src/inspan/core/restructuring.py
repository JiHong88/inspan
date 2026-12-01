"""Checked responsibility/reference assignments over existing Core operations.

Before snapshot -> complete owner/reference inventory -> declared assignments
                -> reconstructed final snapshot -> exact coverage + graph checks

These assertions check the declared structure, not the truth of semantic claims.
Compiler and Apply both use this module; it never writes model data.
"""
from copy import deepcopy
import re

from jsonschema import Draft202012Validator

from .query import ModelQuery
from .resources import SCHEMA_VERSION, schema_directory
from .model_store import decode_json, document_hash


class RestructuringError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(f'{code}: {message}')


def _fail(code, message):
    raise RestructuringError(code, message)


def _tables(query):
    return {'edge': query.edges, 'view': query.views, 'artifact': query.artifacts}


def _slots(kind, value):
    if kind == 'edge':
        return [(f'/{side}', value[side]) for side in ('from', 'to')]
    if kind == 'view':
        return [(f'/sections/{i}/nodeIds/{j}', node_id)
                for i, section in enumerate(value['sections']) for j, node_id in enumerate(section['nodeIds'])]
    return [(f'/bindings/{i}/nodeId', binding['nodeId']) for i, binding in enumerate(value['bindings'])]


def _inventory(query, node_ids, *, owners=(), versioned=False):
    """Scan once; include every slot in shared owners, not just participant slots."""
    owners = set(owners)
    references = []
    for kind, table in _tables(query).items():
        for identifier, value in sorted(table.items()):
            slots = _slots(kind, value)
            if (kind, identifier) not in owners and not any(n in node_ids for _, n in slots):
                continue
            owners.add((kind, identifier))
            version = {'revision': value['revision'], 'hash': document_hash(value)} if versioned else {}
            for path, nid in slots:
                reference = {'entity': kind, 'targetId': identifier, 'path': path, 'nodeId': nid, **version}
                if kind == 'artifact':
                    binding = value['bindings'][int(path.split('/')[2])]
                    reference.update(artifactPath=value['path'],
                                     binding={k: binding[k] for k in ('relation', 'status', 'unitId', 'nodePath')
                                              if k in binding})
                references.append(reference)
    return sorted(references, key=_slot_key), owners


def _slot_key(reference):
    return reference['entity'], reference['targetId'], reference['path']


def edge_expectations(query, owners):
    return [{'edgeId': identifier, **{key: deepcopy(query.edges[identifier][key])
                                    for key in ('from', 'to', 'type', 'status')},
             'watchPaths': deepcopy(query.edges[identifier].get('watchPaths', []))}
            for kind, identifier in sorted(owners) if kind == 'edge' and identifier in query.edges]


def get_restructuring_context(project, node_ids):
    """Return an isolated, read-only baseline; no assignment decisions are inferred."""
    if (not isinstance(node_ids, (list, tuple)) or not node_ids or
            any(not isinstance(n, str) for n in node_ids) or len(set(node_ids)) != len(node_ids)):
        _fail('INVALID_RESTRUCTURING', 'distinct source Node IDs are required')
    query = ModelQuery(project)
    sources = []
    for nid in sorted(node_ids):
        node = query.get_node(nid)
        sources.append({'nodeId': nid, 'revision': node['revision'], 'hash': document_hash(node)})
    references, owners = _inventory(query, set(node_ids), versioned=True)
    return {'sources': sources, 'references': references, 'edges': edge_expectations(query, owners)}


def resolve_restructuring(plan, temporary_ids, operations):
    """Resolve only typed references; reasons and content paths remain literal."""
    result = deepcopy(plan)
    by_op = {op['id']: op['targetId'] for op in operations}

    def resolve(value):
        if value.startswith('op:'):
            if value[3:] not in by_op:
                _fail('INVALID_RESTRUCTURING', f'unknown operation reference: {value}')
            return by_op[value[3:]]
        return temporary_ids.get(value, value)

    result['targetNodeIds'] = [resolve(n) for n in result['targetNodeIds']]
    for mapping in result['responsibilities']:
        for item in mapping['after']:
            item['nodeId'] = resolve(item['nodeId'])
    for mapping in result['references']:
        for item in mapping['after']:
            item['targetId'], item['nodeId'] = resolve(item['targetId']), resolve(item['nodeId'])
    for edge in result['edges']:
        for key in ('edgeId', 'from', 'to'):
            edge[key] = resolve(edge[key])
    return result


def _pointer(document, path):
    if not isinstance(path, str) or (path and not path.startswith('/')) or re.search(r'~(?![01])', path):
        _fail('INVALID_RESTRUCTURING', 'invalid JSON Pointer')
    value = document
    for token in path[1:].split('/') if path else []:
        token = token.replace('~1', '/').replace('~0', '~')
        if isinstance(value, list):
            if not re.fullmatch(r'0|[1-9][0-9]*', token) or int(token) >= len(value):
                _fail('INVALID_RESTRUCTURING', f'absent array position: {path}')
            value = value[int(token)]
        elif isinstance(value, dict) and token in value:
            value = value[token]
        else:
            _fail('INVALID_RESTRUCTURING', f'absent content/watch path: {path}')
    return value


def _coverage(declared, actual, label):
    keys = [_slot_key(item) for item in declared]
    if len(keys) != len(set(keys)):
        _fail('REFERENCE_COVERAGE', f'duplicate {label} reference decision')
    if sorted(declared, key=_slot_key) != sorted(actual, key=_slot_key):
        _fail('REFERENCE_COVERAGE', f'{label} references are incomplete, stale, or differ from the reconstructed model')


def _uncovered_content(value, anchors, path='/content'):
    """Cover structural values, including empty containers; do not interpret prose."""
    if path in anchors:
        return []
    if isinstance(value, dict) and value:
        children = ((str(key).replace('~', '~0').replace('/', '~1'), item) for key, item in value.items())
    elif isinstance(value, list) and value:
        children = ((str(index), item) for index, item in enumerate(value))
    else:
        return [path]
    return [missing for token, item in children for missing in _uncovered_content(item, anchors, path + '/' + token)]


def validate_restructuring(plan, before, after, operations):
    schema = decode_json((schema_directory() / 'restructuring.schema.json').read_bytes())
    errors = list(Draft202012Validator(schema).iter_errors(plan))
    if errors or plan.get('erased'):
        _fail('INVALID_RESTRUCTURING', 'an active, schema-valid restructuring plan is required')
    sources = {s['nodeId'] for s in plan['sources']}
    targets = set(plan['targetNodeIds'])
    retained = plan['retainedNodeId']
    if len(sources) != len(plan['sources']) or retained not in sources or retained not in targets:
        _fail('INVALID_RESTRUCTURING', 'one existing responsibility must retain its Node identity')
    for source in plan['sources']:
        node = before.nodes.get(source['nodeId'])
        if not node or source != {'nodeId': node['id'], 'revision': node['revision'], 'hash': document_hash(node)}:
            _fail('STALE_RESTRUCTURING', 'source Node revision/hash differs from the reviewed baseline')
    node_ops = {op['targetId']: op for op in operations if op['entity'] == 'node'}
    created = {nid for nid, op in node_ops.items() if op['action'] == 'create'}
    deleted = {nid for nid, op in node_ops.items() if op['action'] == 'delete'}
    if plan['kind'] == 'split':
        if (sources != {retained} or len(targets) < 2 or created != targets - sources or deleted or
                (targets - sources) & before.nodes.keys() or
                node_ops.get(retained, {}).get('action') != 'update' or
                before.nodes[retained]['content'] == after.nodes.get(retained, {}).get('content')):
            _fail('INVALID_RESTRUCTURING', 'split must revise the retained responsibility and create its declared new Nodes')
    elif len(sources) < 2 or targets != {retained} or created or deleted != sources - targets:
        _fail('INVALID_RESTRUCTURING', 'merge must retain one source and trash exactly the other sources')
    if any(nid not in after.nodes or after.nodes[nid]['lifecycle'] != 'draft' for nid in targets):
        _fail('INVALID_RESTRUCTURING', 'resulting responsibilities must exist as draft Nodes')

    # Responsibility paths are evidence anchors, not automatic text-copy commands.
    for side, nodes, required in (('before', before.nodes, sources), ('after', after.nodes, targets)):
        locations = []
        for mapping in plan['responsibilities']:
            for item in mapping[side]:
                nid, path = item['nodeId'], item['path']
                if nid not in required or not (path == '/content' or path.startswith('/content/')):
                    _fail('RESPONSIBILITY_COVERAGE', 'responsibility anchors must address participant content')
                _pointer(nodes[nid], path)
                if any(nid == n and (path == p or path.startswith(p + '/') or p.startswith(path + '/'))
                       for n, p in locations):
                    _fail('RESPONSIBILITY_COVERAGE', 'responsibility anchors overlap; combine their assignment explicitly')
                locations.append((nid, path))
        if {nid for nid, _ in locations} != required:
            _fail('RESPONSIBILITY_COVERAGE', f'{side} responsibility ownership is incomplete')
        for nid in required:
            if _uncovered_content(nodes[nid]['content'], {p for n, p in locations if n == nid}):
                _fail('RESPONSIBILITY_COVERAGE', f'{side} content contains an unassigned responsibility: {nid}')

    old_refs, owners = _inventory(before, sources, versioned=True)
    new_refs, final_owners = _inventory(after, targets, owners=owners)
    declared_old, declared_new = [], []
    for mapping in plan['references']:
        old, new, decision = mapping['before'], mapping['after'], mapping['decision']
        count = len(old), len(new)
        valid = {'keep': count == (1, 1), 'move': count == (1, 1),
                 'branch': len(old) == 1 and len(new) > 1,
                 'combine': len(old) > 1 and len(new) == 1,
                 'remove': bool(old) and not new, 'add': not old and bool(new)}[decision]
        if not valid:
            _fail('REFERENCE_COVERAGE', f'{decision} has invalid before/after cardinality')
        if decision == 'keep' and any(old[0][k] != new[0][k] for k in ('entity', 'targetId', 'nodeId')):
            _fail('REFERENCE_COVERAGE', 'keep must retain the same owner and Node; array positions may move')
        if decision == 'keep' and old[0]['entity'] == 'edge' and old[0]['path'] != new[0]['path']:
            _fail('REFERENCE_COVERAGE', 'keep cannot reverse an Edge endpoint')
        declared_old.extend(old)
        declared_new.extend(new)
    _coverage(declared_old, old_refs, 'before')
    _coverage(declared_new, new_refs, 'after')

    expected_edges = edge_expectations(after, final_owners)
    if sorted(plan['edges'], key=lambda e: e['edgeId']) != expected_edges:
        _fail('REFERENCE_RESULT_MISMATCH', 'final Edge direction/type/status/watchPaths differ from the declared result')
    for edge in expected_edges:
        for path in edge['watchPaths']:
            _pointer(after.nodes[edge['to']], path)
    return sources | targets | {ref['nodeId'] for ref in old_refs + new_refs}


def restructuring_node_ids(plan):
    if not plan:
        return set()
    if plan.get('erased'):
        return set(plan['nodeIds'])
    return ({s['nodeId'] for s in plan['sources']} | set(plan['targetNodeIds']) |
            {r['nodeId'] for mapping in plan['references'] for side in ('before', 'after') for r in mapping[side]})


def redact_restructuring(plan):
    """Retain identity lineage only; explanations/paths must not preserve erased text."""
    return {'schemaVersion': SCHEMA_VERSION, 'kind': plan['kind'], 'erased': True,
            'retainedNodeId': plan['retainedNodeId'], 'nodeIds': sorted(restructuring_node_ids(plan))}
