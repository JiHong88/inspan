"""Read-only quality signals over the validated design snapshot.

Store lock -> one snapshot -> existing structural validation -> observations.
Findings never authorize, block Apply, mutate design, or certify its meaning.
"""
import re

from ..core.conflict_record import CONFLICT_LIKE, FIELD as CONFLICT_FIELD, read_conflicts
from ..core.query import ModelQuery
from ..core.resources import schema_directory
from ..core.model_store import decode_json, project_access, read_snapshot, snapshot_hash
from ..core.validate import check_snapshot

RULE_SET_VERSION = '0.0.1'
# A file confirmed for more Nodes than this, with no unit-scoped binding, hides which design a change touches:
# its bindings should go up to unit names (code-linking.md, "연결 강도").
BROAD_FILE_NODES = 5
# A Node with more files than this (one list page) bound to it as a whole by one relation, and no recorded
# scope: the bindings no longer narrow where to look, so they should come down to a rule's `appliesTo`
# scope, or go to the narrower Nodes the files build.
BROAD_NODE_FILES = 50
TYPE_CATALOG_PATH = schema_directory() / 'type-catalog.json'


def _has_pointer(document, path):
    """Presence, not truthiness; Edge schema already checked Pointer syntax."""
    value = document
    for token in path.split('/')[1:] if path else []:
        token = token.replace('~1', '/').replace('~0', '~')
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif isinstance(value, list):
            # RFC 6901 array indices have no leading zeros; '-' is not a value.
            if (not token.isascii() or not token.isdigit() or
                    len(token) > 1 and token[0] == '0' or len(token) > len(str(len(value)))):
                return False
            index = int(token)
            if index >= len(value):
                return False
            value = value[index]
        else:
            return False
    return True


def _text_list(value):
    return isinstance(value, list) and bool(value) and all(isinstance(v, str) and v.strip() for v in value)


def type_catalog():
    """Recommended (layer -> types) from the bundled catalog; advisory, never a rejection rule."""
    catalog = decode_json(TYPE_CATALOG_PATH.read_bytes())
    return {layer: frozenset(types) for layer, types in catalog['layers'].items()}


def not_checked_reason(broken):
    """Why a quality report is not_checked: the count of model files Core cannot read and the command that lists them."""
    if broken:
        return f'structural validation failed with {broken} unreadable model file(s); run inspan repair --check'
    return 'structural validation failed; run inspan validate'


def quality_documents(snapshot, node_id=None, checked=None):
    """Return deterministic diagnostics. A structurally invalid model is not scored.

    `checked` is a check_snapshot result of the same bytes the caller already has (the GUI cache).
    """
    if node_id is not None and (not isinstance(node_id, str) or not re.fullmatch(r'n_[A-Za-z0-9_-]{3,64}', node_id)):
        raise ValueError('node_id must be a valid Node ID')
    # Validation diagnostics (including cycle traversal) must use a stable order too.
    snapshot = dict(sorted(snapshot.items()))
    if checked is None:
        checked = check_snapshot(snapshot)
    errors, warnings = checked.errors, checked.warnings
    report = {
        'kind': 'quality_report', 'ruleSetVersion': RULE_SET_VERSION,
        'status': 'not_checked' if errors else 'reported', 'basisHash': snapshot_hash(snapshot),
        'scope': {'nodeId': node_id, 'checkedNodeIds': [], 'excludedDeprecatedNodeIds': [],
                  'semantic': 'unverified', 'implementation': 'unverified'},
        'validation': {'errors': errors, 'warnings': warnings}, 'findings': [],
        'summary': {'confirmedEdgeCount': 0, 'suggestedEdgeCount': 0, 'findingCounts': {'warning': 0, 'info': 0}},
    }
    if errors:
        # Decision 3 of the repair plan: no score while anything is broken, but say how to get one.
        report['brokenRecordCount'] = len(checked.broken)
        report['reason'] = not_checked_reason(len(checked.broken))
        return report
    catalog = type_catalog()
    query = ModelQuery.from_snapshot(snapshot, checked)
    if node_id is not None:
        query.get_node(node_id)
    active = {nid for nid, node in query.nodes.items() if node['lifecycle'] != 'deprecated'}
    selected = active if node_id is None else active & {node_id}
    report['scope']['checkedNodeIds'] = sorted(selected)
    report['scope']['excludedDeprecatedNodeIds'] = sorted(
        nid for nid in query.nodes.keys() - active if node_id is None or nid == node_id)
    connected, suggested = set(), set()
    whole_files = {}  # Node ID -> relation -> the Artifacts that bind that Node as a whole by that relation (any status)

    def finding(rule, entity, obj, path, nodes, message, suggestion, severity='warning'):
        if selected.intersection(nodes):
            report['findings'].append({
                'ruleId': rule, 'severity': severity, 'entity': entity, 'targetId': obj['id'],
                'revision': obj['revision'], 'path': path, 'nodeIds': sorted(nodes),
                'message': message, 'suggestion': suggestion,
            })

    for edge in query.edges.values():
        endpoints = {edge['from'], edge['to']}
        if not endpoints <= active or edge['status'] == 'rejected':
            continue
        if edge['status'] == 'confirmed':
            connected.update(endpoints)
            report['summary']['confirmedEdgeCount'] += 1
        else:
            suggested.update(endpoints)
            report['summary']['suggestedEdgeCount'] += 1
        if not edge['reason'].strip():
            finding('edge.reason_blank', 'edge', edge, '/reason', endpoints,
                    'The recorded relationship reason contains only whitespace.',
                    'Review why this relationship is needed and propose a supported reason.')
        for index, pointer in enumerate(edge.get('watchPaths', [])):
            if not _has_pointer(query.nodes[edge['to']], pointer):
                finding('edge.watch_path_missing', 'edge', edge, f'/watchPaths/{index}', endpoints,
                        f'The watched path {pointer!r} does not exist on target Node {edge["to"]}.',
                        'Review the target field and watchPaths together; a future field may be intentional.')
    for artifact in query.artifacts.values():
        connected.update(binding['nodeId'] for binding in artifact['bindings']
                         if binding['status'] == 'confirmed' and binding['nodeId'] in active)
        scoped = {(b['nodeId'], b['relation']) for b in artifact['bindings'] if 'unitId' in b or 'nodePath' in b}
        whole = {(b['nodeId'], b['relation']) for b in artifact['bindings'] if 'unitId' not in b and 'nodePath' not in b}
        for node_id, relation in whole:
            whole_files.setdefault(node_id, {}).setdefault(relation, set()).add(artifact['id'])
        for node_id, relation in sorted(scoped & whole):
            finding('artifact.binding_overlap', 'artifact', artifact, '/bindings', {node_id},
                    f'Node {node_id} is bound to this file both as a whole and through a unit or path ({relation}).',
                    'Keep the narrower binding if it is accurate, or remove it; both together blur where to look.')
        for index, binding in enumerate(artifact['bindings']):
            node = query.nodes.get(binding['nodeId'])
            if 'nodePath' in binding and node is not None and not _has_pointer(node, binding['nodePath']):
                finding('artifact.node_path_missing', 'artifact', artifact, f'/bindings/{index}/nodePath',
                        {binding['nodeId']},
                        f'The bound path {binding["nodePath"]!r} no longer exists on Node {binding["nodeId"]}.',
                        'Review the Node edit and move the binding to the current path, or drop the path.')
        broad = {b['nodeId'] for b in artifact['bindings']
                 if b['status'] == 'confirmed' and 'unitId' not in b and b['nodeId'] in active}
        if len(broad) > BROAD_FILE_NODES:
            finding('artifact.broad_file', 'artifact', artifact, '/bindings', broad,
                    f'This file is bound as a whole to {len(broad)} Nodes; a change cannot show which design it touches.',
                    'Declare units (API, component, store, test) and bind them where the file is structured that way.',
                    severity='info')
    for nid in sorted(selected):
        node = query.nodes[nid]
        if nid not in connected and nid in suggested:
            finding('node.suggested_only', 'node', node, '', {nid},
                    'Only suggested Edges connect this Node; no confirmed Edge or confirmed Artifact binding is recorded.',
                    'Review the suggested relationships with evidence and confirm or reject them through update_edge.',
                    severity='info')
        elif nid not in connected:
            finding('node.unconnected', 'node', node, '', {nid},
                    'No Edge to an active Node or confirmed Artifact binding is recorded.',
                    'Review whether this Node is intentionally independent; add only justified relationships.')
        if node['type'] not in catalog.get(node['layer'], ()):
            finding('node.unknown_type', 'node', node, '/type', {nid},
                    f'Type {node["type"]!r} is not in the recommended catalog for layer {node["layer"]}.',
                    'Review whether a catalogued type describes this responsibility; the type is accepted either way.')
        broad = broad_relations(node, whole_files.get(nid, {}))
        if broad:
            words = ', '.join(f'{count} as {relation}' for relation, count in broad)
            finding('node.broad_binding', 'node', node, '', {nid},
                    f'More than {BROAD_NODE_FILES} files are bound to this Node as a whole ({words}); '
                    'at that size the bindings no longer narrow where to look.',
                    'If many files share this rule or convention, record them as content.appliesTo globs on an L5 rule '
                    'and keep bindings for judgements (follows, deviates); otherwise bind the files to the narrower '
                    'Nodes they build, or split this Node.',
                    severity='info')
    for nid in sorted(active):  # conflict records: an involved Node selected alone sees its anchor's entries too
        node = query.nodes[nid]
        for record in read_conflicts(node):
            if record['state'] != 'open':
                continue  # a malformed entry is a validation warning already
            involved = {nid, *(other for other in record['nodeIds'] if other in active)}
            finding('node.open_conflict', 'node', node, f'/content/{CONFLICT_FIELD}/{record["index"]}', involved,
                    f'Open conflict {record["id"]} ({record["topic"]!r}): {len(record["readings"])} readings from '
                    'different sources, none decided'
                    + (f'; {record["path"]} holds one of them for now.' if record['path'] else '.'),
                    'Ask the person which reading holds, then resolve the entry with their decision '
                    '(status resolved, resolution.sources citing it); do not align code or documents to one reading first.')
        for key in sorted(node['content']):
            if key != CONFLICT_FIELD and CONFLICT_LIKE.match(key):
                finding('node.conflict_like_note', 'node', node, '/content/' + key.replace('~', '~0').replace('/', '~1'),
                        {nid}, f'The annotation key {key!r} looks like a note of conflicting sources kept in a shape of '
                               f'its own; open-items and the read commands do not see it.',
                        f'Rewrite each contradiction it holds as one {CONFLICT_FIELD} entry (inspan content-schemas '
                        '--node ID lists the shape under reservedAnnotations), or leave it if it is no conflict.',
                        severity='info')
    skeleton_findings(query, active, finding)
    report['findings'].sort(key=lambda item: (item['entity'], item['targetId'], item['ruleId'], item['path']))
    for item in report['findings']:
        report['summary']['findingCounts'][item['severity']] += 1
    return report


def broad_relations(node, files):
    """[(relation, files)] of the relations that bind more than BROAD_NODE_FILES files to the Node as a whole, in
    relation order, from `files` (relation -> the Artifacts that bind it as a whole); none for a Node whose scope
    is recorded (`content.appliesTo`: its bindings are then judgements of that scope)."""
    if _text_list(node['content'].get('appliesTo')):
        return []
    return [(relation, len(found)) for relation, found in sorted(files.items()) if len(found) > BROAD_NODE_FILES]


def inspect_quality(project, node_id=None):
    """Inspect current design through the same lock and recovery gate as Core reads."""
    with project_access(project, mode='read') as root:
        return quality_documents(read_snapshot(root), node_id)


def skeleton_findings(query, active, finding):
    """Observations derived from the applied skeleton; never semantic certification."""
    from ..core.skeleton import avoided_terms, canonical_title, fills, node_slot, read_skeleton
    sk = read_skeleton(query.nodes)
    if sk is None:
        return
    domain_nodes = {value['nodeId']: slot for slot, value in sk.domains.items()}
    groups = {}
    for nid in sorted(active):
        node = query.nodes[nid]
        slot = node_slot(node)
        domain = sk.plan.get(slot, {}).get('domain', domain_nodes.get(nid))
        groups.setdefault((node['layer'], canonical_title(node['title'], sk)), []).append((nid, domain))
        for field in ('title', 'summary'):
            words = avoided_terms(node.get(field, ''), sk)
            if words:
                finding('node.term_avoided', 'node', node, '/' + field, {nid},
                        'The skeleton avoids ' + ', '.join(repr(word) for word, _ in words) + '.',
                        'Use the skeleton term(s): ' + ', '.join(sorted({term for _, term in words})) + '.')
        if node['layer'] in ('L2', 'L3', 'L4', 'L5', 'L6') and slot is None:
            finding('node.outside_skeleton', 'node', node, '', {nid},
                    'This Node fills no skeleton plan slot.',
                    'Review whether it belongs to an existing slot or is intentionally outside the skeleton.', severity='info')
    for members in groups.values():
        for nid, domain in members:
            matching = {other for other, other_domain in members if domain is None or other_domain is None or domain == other_domain}
            if len(matching) > 1:
                finding('node.duplicate_title', 'node', query.nodes[nid], '/title', matching,
                        'Nodes in the same or an unknown domain share the same canonical title.',
                        'Review whether they describe the same responsibility; preserve distinct domain meanings.')
    for slot, occupied in fills(sk, query.nodes).items():
        entry = sk.plan[slot]
        node = query.nodes[entry['nodeId']]
        path = f'/content/x-skeleton/plan/{entry["index"]}'
        if not occupied:
            finding('skeleton.unfilled', 'node', node, path, {node['id']},
                    f'Skeleton slot {slot} has no live Node.', 'Scan its modules and cite skeleton:' + slot + '.', severity='info')
        elif entry['item'].get('cardinality', 'one') == 'one' and len(occupied) > 1:
            finding('skeleton.slot_overfilled', 'node', node, path, {node['id'], *occupied},
                    f'Skeleton slot {slot} allows one Node but has {len(occupied)}.',
                    'Review the Nodes together and reconcile their responsibilities or the slot cardinality.')
