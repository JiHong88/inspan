"""Node retirement and reversible trash plans, executed by the existing Apply engine."""
from copy import deepcopy
import uuid

from .resources import SCHEMA_VERSION
from .model_store import decode_json, document_hash, project_access, read_snapshot, recorded_changes, transaction_index


def reserved_node_ids(project, snapshot=None):
    """Retired identities cannot be allocated again, even after permanent erasure.

    `snapshot` lets a caller that already holds the snapshot avoid a second read.
    Committed journals are consulted through the derived transaction index; a
    manifest the index could not summarize is loaded and checked in full.
    """
    result = set()
    snapshot = snapshot if snapshot is not None else read_snapshot(project)
    for path, raw in snapshot.items():
        if path.startswith('changes/'):
            continue
        doc = decode_json(raw)
        if path.startswith('model/nodes/'):
            result.add(doc['id'])
        elif path.startswith('trash/nodes/'):
            result.add(doc['node']['id'])
        elif path.startswith('erasures/nodes/'):
            result.add(doc['nodeId'])
    for _, doc in recorded_changes(snapshot).values():
        if doc['status'] in ('applied', 'verified', 'reverted'):
            result.update(op.get('targetId') for op in doc['operations'] if op.get('entity') == 'node')
    result.discard(None)
    # A missing ChangeSet file does not erase its committed journal evidence.
    for transaction_id, entry in transaction_index(project).items():
        if entry['status'] != 'committed':
            continue
        if entry.get('partial'):
            from .apply_engine import load_manifest
            manifest = load_manifest(project, transaction_id)
            result.update(op['targetId'] for op in manifest['request']['changeSet']['operations']
                          if op['entity'] == 'node')
        else:
            result.update(entry['targetIds'].get('node', []))
    return result


def node_keys(node):
    """A Node's key and its keyAliases: every key that resolves to it. Values that are no string are skipped."""
    if not isinstance(node, dict):
        return set()
    aliases = node.get('keyAliases')
    keys = {alias for alias in aliases if isinstance(alias, str)} if isinstance(aliases, list) else set()
    if isinstance(node.get('key'), str):
        keys.add(node['key'])
    return keys


def reserved_node_keys(project, snapshot=None, skip=()):
    """Live and trashed keys and keyAliases: none is issued again.

    A trashed Node must be able to return under its own key, and a former key keeps resolving to the
    Node a rekey moved it from. A file that does not parse reserves nothing (only a repair reads a
    broken model); `skip` leaves out paths whose keys the caller decides itself.
    """
    result = set()
    for path, raw in (snapshot if snapshot is not None else read_snapshot(project)).items():
        if path in skip or not path.startswith(('model/nodes/', 'trash/nodes/')):
            continue
        try:
            doc = decode_json(raw)
        except (ValueError, UnicodeError, RecursionError):
            continue
        if path.startswith('trash/nodes/'):
            doc = doc.get('node') if isinstance(doc, dict) else None
        result |= node_keys(doc)
    return result


def restored_node(entry):
    node = deepcopy(entry['node'])
    node['revision'] += 1
    node['lifecycle'] = 'draft'
    return node


def validate_trash_operations(change, query):
    """Prove both halves of every ordinary delete/restore; raw trash writes fail closed."""
    from .apply_engine import ApplyError
    from .proposal_compiler import validate_entity, CompileError
    if change.get('reverts'):
        return  # Whole inverse has already been checked against recorded evidence.
    # A trash repair restores a broken entry's journaled version: check_repair_operation judges it.
    for op in change['operations']:
        if op['entity'] == 'trash' and 'data' in op and op['action'] != 'repair':
            try:
                validate_entity(op['data'], 'trash.schema.json')
            except CompileError as exc:
                raise ApplyError('INVALID_TRASH', str(exc)) from exc
    ops = {(op['entity'], op['targetId']): op for op in change['operations']}
    for op in change['operations']:
        kind, action, target = op['entity'], op['action'], op['targetId']
        if kind == 'node' and action == 'delete':
            matches = [other for other in change['operations'] if other['entity'] == 'trash'
                       and other['action'] == 'create' and other.get('data', {}).get('node', {}).get('id') == target]
            if len(matches) != 1 or target not in query.nodes:
                raise ApplyError('UNSUPPORTED_OPERATION', 'ordinary Node delete requires exactly one matching trash entry')
            entry = matches[0]['data']
            if (entry['deletedBy'] != change['id'] or
                    document_hash(entry['node']) != document_hash(query.nodes[target])):
                raise ApplyError('INVALID_TRASH', 'trash must preserve the exact pre-deletion Node and deletion identity')
        elif kind == 'node' and action == 'restore':
            entry = query.trash.get(op.get('sourceTrashId'))
            deletion = ops.get(('trash', entry['id'])) if entry else None
            if (not entry or not deletion or deletion['action'] != 'delete' or target in query.nodes or
                    entry['node']['id'] != target or document_hash(op['data']) != document_hash(restored_node(entry)) or
                    any(key in op for key in ('expectedRevision', 'beforeHash'))):
                raise ApplyError('UNSUPPORTED_OPERATION', 'restore requires an unchanged trash entry, its removal, and a draft Node')
        elif kind == 'trash' and action != 'repair':
            if action == 'create':
                deletion = ops.get(('node', op['data']['node']['id']))
                valid = deletion and deletion['action'] == 'delete'
            elif action == 'delete':
                entry = query.trash.get(target)
                restore = ops.get(('node', entry['node']['id'])) if entry else None
                valid = restore and restore['action'] == 'restore' and restore.get('sourceTrashId') == target
            else:
                valid = False
            if not valid:
                raise ApplyError('INVALID_TRASH', 'trash changes must be paired with a Node deletion or restoration')
        if 'sourceTrashId' in op and (kind, action) != ('node', 'restore'):
            raise ApplyError('INVALID_TRASH', 'sourceTrashId is only valid for Node restoration')


def prepare_node_deletion(project, node_id, *, permanent=False):
    """CLI/API convenience; does not infer or silently remove reference decisions."""
    if type(permanent) is not bool:
        raise ValueError('permanent must be an explicit boolean')
    if permanent:
        from .erasure import prepare_erasure
        return prepare_erasure(project, node_id)
    return _prepare_node_operation(project, 'delete_node', node_id)


REFERENCES_SHOWN = 5


def _refuse_references(node_id, references, cause=None):
    """`inspan delete` never removes relationships: name what still points at the Node and how to clear it."""
    if not references:
        return
    from .apply_engine import ApplyError
    shown = ', '.join(f"{ref['entity']} {ref['targetId']} {ref['path']}" for ref in references[:REFERENCES_SHOWN])
    more = f' and {len(references) - REFERENCES_SHOWN} more' if len(references) > REFERENCES_SHOWN else ''
    raise ApplyError('REFERENCES_REMAIN',
                     f'{node_id} is still referenced ({len(references)}: {shown}{more}); inspan delete does not remove '
                     f'relationships. Run inspan references {node_id}, then write a Proposal that removes or moves them '
                     '(unlink_nodes, update_view, update_artifact) together with delete_node, or apply that first '
                     'and run inspan delete again') from cause


def prepare_node_restore(project, trash_id):
    return _prepare_node_operation(project, 'restore_node', trash_id)


def _prepare_node_operation(project, action, target):
    from .apply_engine import prepare_apply
    from .query import ModelQuery
    from .proposal_compiler import CompileError, compile_proposal
    with project_access(project) as root:
        query = ModelQuery(root)
        item = query.get_node(target) if action == 'delete_node' else query.get_trash(target)
        operation = {'opId': 'op_node_trash', 'action': action, 'expectedRevision': item['revision'],
                     'nodeId' if action == 'delete_node' else 'trashId': target,
                     'basis': 'user_explicit', 'reason': 'Requested Node trash operation'}
        proposal = {'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal',
                    'proposalId': 'prop_' + uuid.uuid4().hex, 'status': 'ready',
                    'summary': 'Move Node to trash' if action == 'delete_node' else 'Restore Node from trash',
                    'operations': [operation], 'questions': []}
        try:
            change, _ = compile_proposal(proposal, root)
        except CompileError as exc:
            # An invalid current model keeps its own refusal (it names the broken records first).
            if action == 'delete_node' and not str(exc).startswith('project model is invalid'):
                _refuse_references(target, query.reference_slots(target), exc)
            raise
        return prepare_apply(root, change)
