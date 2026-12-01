"""Prepare compensating ChangeSets from checked history; never write model files.

Apply calls the same reconstruction again under its gate. Restore is not a
general-purpose full-document write, and an old approval is never inherited.
"""
from copy import deepcopy
import uuid

from .apply_engine import ApplyError, check_model, entity_paths, prepare_apply, timestamp
from .resources import SCHEMA_VERSION
from .history import HistoryError, HistoryQuery
from .model_store import decode_json, document_hash, project_access, read_snapshot


def rollback_operations(project, source_id, snapshot, change_id=None):
    """Reconstruct the whole inverse using current state, returning plain operations."""
    try:
        history = HistoryQuery(project)
        source = history.committed_snapshot(source_id)
        if any(op['action'] == 'erased' for op in source['changeSet']['operations']):
            raise ApplyError('PERMANENTLY_ERASED', 'this ChangeSet contains erased Node payloads and cannot be rolled back')
        if any(op['action'] == 'repair' for op in source['changeSet']['operations']):
            # Undoing a repair would bring the broken record back; its bytes stay visible in log/trace/diff.
            raise ApplyError('UNSUPPORTED_OPERATION', 'a repair ChangeSet cannot be rolled back; '
                             'inspect the replaced bytes with inspan trace or inspan diff')
        reverted = any(item['record'].get('reverts') == source_id for item in history.committed_changes())
    except HistoryError as exc:
        raise ApplyError(exc.code, str(exc)) from exc
    if reverted:
        raise ApplyError('ALREADY_REVERTED', 'this ChangeSet already has a committed compensation')
    paths = {kind: entity_paths(snapshot, kind) for kind in ('node', 'edge', 'view', 'artifact', 'trash', 'config')}
    operations = []
    for index, item in enumerate(source['files'], 1):
        kind, target = item['entity'], item['targetId']
        path = paths[kind].get(target)
        current = decode_json(snapshot[path]) if path is not None else None
        # The target must still be the committed result, revision included: no later write touched it.
        if document_hash(current) != document_hash(item['after']):
            raise ApplyError('ROLLBACK_CONFLICT', f'target differs from the committed result: {kind}/{target}')
        previous = item['before']
        if kind == 'config' and (previous is None or current is None):
            raise ApplyError('UNSUPPORTED_OPERATION', 'Config creation/deletion cannot be compensated')
        op = {'id': f'op_rollback_{index:03d}', 'entity': kind, 'targetId': target,
              'action': 'delete' if previous is None else 'restore'}
        if current is not None:
            op.update(expectedRevision=current['revision'], beforeHash=document_hash(current))
        if previous is not None:
            data = deepcopy(previous)
            data['revision'] = max(previous['revision'], current['revision'] if current is not None else 0) + 1
            if kind == 'node':
                data['lifecycle'] = 'draft'
            elif kind == 'trash':
                node_path = paths['node'].get(data['node']['id'])
                live = decode_json(snapshot[node_path]) if node_path else None
                if live:
                    data['node']['revision'] = max(data['node']['revision'], live['revision'])
                    # This compensation is the CURRENT deletion event. Keeping
                    # the old origin here disconnects a later selective restore.
                    data['deletedBy'] = change_id
            op['data'] = data
        operations.append(op)
    return operations


def validate_rollback(project, change, snapshot, expected=None):
    """A reverts link cannot authorize a hand-edited or partial compensating plan.

    `expected` is the inverse the caller just built on this snapshot (prepare_rollback); otherwise it is rebuilt.
    """
    if (change['id'] == change['reverts'] or change['trigger']['entity'] != 'external' or
            change['trigger']['targetId'] != change['reverts']):
        raise ApplyError('INVALID_ROLLBACK', 'rollback requires a new ID and its source as external trigger')
    if expected is None:
        expected = rollback_operations(project, change['reverts'], snapshot, change['id'])
    if document_hash(change['operations']) != document_hash(expected) or change['impacts'] or 'impactHops' in change:
        raise ApplyError('INVALID_ROLLBACK', 'rollback operations must exactly match the entire recorded change')


def prepare_rollback(project, change_set_id, reason):
    """Build and prepare a whole compensating change, without modifying the store."""
    if not isinstance(reason, str) or not reason.strip():
        raise ApplyError('INVALID_ROLLBACK', 'a nonempty rollback reason is required')
    if not isinstance(change_set_id, str) or not change_set_id:
        raise ApplyError('INVALID_ROLLBACK', 'a ChangeSet ID is required')
    if change_set_id.startswith('er_'):
        raise ApplyError('PERMANENTLY_ERASED', 'permanent erasure cannot be rolled back')
    with project_access(project) as root:
        snapshot = read_snapshot(root)
        check_model(snapshot)
        change_id = 'chg_' + uuid.uuid4().hex
        operations = rollback_operations(root, change_set_id, snapshot, change_id)
        change = {
            'schemaVersion': SCHEMA_VERSION, 'id': change_id, 'status': 'planned',
            'trigger': {'entity': 'external', 'targetId': change_set_id, 'reason': reason},
            'operations': operations, 'impacts': [], 'approval': {'status': 'pending'},
            'validation': {'status': 'unverified'}, 'createdAt': timestamp(), 'reverts': change_set_id,
        }
        return prepare_apply(root, change, inverse=operations)
