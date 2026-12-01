"""The design model as JSON Lines for a search index or a RAG store: `inspan export`.

Read-only, under the read gate. The journal is every committed transaction and every committed permanent
erasure, in journal order (model_store.time_order of createdAt, then the ID). The cursor of an export is the ID of
the newest of them; an export `since` a cursor emits, once and in its current state, each record whose path a
committed transaction after the cursor wrote, a delete tombstone for one that is gone, and an erase line for each
Node permanently erased after it. Only current state is emitted, so erased content never appears. A file changed
outside Core has no journal write: a full export shows its current bytes, a `since` export does not name it.

This is not the GUI's `gui/export.py` (POST /api/export, saving rendered documents).
"""
import json

from .apply_engine import load_manifest, snapshot_value
from .erasure import get_erasure_status
from .history import HistoryError
from .model_store import decode_json, document_hash, project_access, read_snapshot, time_order, transaction_index

ENTITIES = ('node', 'edge', 'view')
FOLDERS = {'node': 'model/nodes/', 'edge': 'model/edges/', 'view': 'model/views/'}


def _kind(path):
    """The entity kind of a model record path (model/<kind>s/<file>.json), else None."""
    for kind, prefix in FOLDERS.items():
        name = path[len(prefix):]
        if path.startswith(prefix) and name.endswith('.json') and '/' not in name:
            return kind
    return None


def entity_kinds(entities):
    """The kinds asked for, in ENTITIES order; INVALID_QUERY for an empty, repeated or unknown kind."""
    values = list(entities) if isinstance(entities, (list, tuple)) else None
    if not values or any(value not in ENTITIES for value in values) or len(set(values)) != len(values):
        raise HistoryError('INVALID_QUERY', f'entities must be one or more of {", ".join(ENTITIES)}, each once')
    return tuple(kind for kind in ENTITIES if kind in values)


def _journal(root):
    """Committed transactions and committed erasures in journal order:
    [(id, 'transaction', changeSetId, {path: (beforeHash, afterHash)}) | (id, 'erasure', nodeId, None)].
    An erased snapshot names no path (its hashes are gone), like the transaction index."""
    events = []
    for transaction_id, entry in transaction_index(root).items():
        if entry['status'] != 'committed':
            continue
        change_id, files = entry.get('changeSetId'), entry.get('files')
        if entry.get('partial') or not isinstance(files, dict):
            manifest = load_manifest(root, transaction_id)
            change_id = manifest['changeSetId']
            files = {item['path']: (item['beforeHash'], item['afterHash'])
                     for item in manifest['files'] if 'erased' not in item}
        events.append((time_order(entry.get('createdAt'), transaction_id), transaction_id, 'transaction', change_id,
                       {path: tuple(hashes) for path, hashes in files.items()}))
    for status in get_erasure_status(root):
        if status['status'] == 'applied':
            events.append((time_order(status['createdAt'], status['erasureId']), status['erasureId'], 'erasure',
                           status['nodeId'], None))
    events.sort(key=lambda event: event[0])
    return [event[1:] for event in events]


def _deleted(root, path, writer):
    """(id, trashId or None) of the record the last write of `path` deleted, read from that journal's before; the
    file name stands in when the before names no id."""
    stem = path.rsplit('/', 1)[1][:-len('.json')]
    manifest = load_manifest(root, writer[0])
    item = next((item for item in manifest['files'] if item['path'] == path and 'erased' not in item), None)
    before = snapshot_value(item, 'before') if item is not None else None
    record_id = before['id'] if isinstance(before, dict) and isinstance(before.get('id'), str) else stem
    trash_id = None
    for other in manifest['files']:
        if other['path'].startswith('trash/nodes/') and 'erased' not in other and other['after'] is not None:
            entry = snapshot_value(other, 'after')
            if isinstance(entry, dict) and isinstance(entry.get('node'), dict) and entry['node'].get('id') == record_id:
                trash_id = entry.get('id')
    return record_id, trash_id


def export_events(project, since=None, entities=ENTITIES):
    """The JSON Lines of an export, as dicts in output order (encode_lines writes them).

    Without `since`: one upsert per live record of the kinds asked for. With `since` (a committed transaction or
    erasure ID, the cursor of an earlier export): only the records written after it, each once in its current
    state (upsert, or a delete tombstone when the file is gone), and an erase line per Node erased after it.
    A `since` that names no committed transaction or erasure: HistoryError UNKNOWN_CURSOR.

    Lines, ordered by kind (ENTITIES), then id:
      upsert  {kind, op: 'upsert', id, key?, revision, hash, changeSetId, transactionId, doc}
      delete  {kind, op: 'delete', id, changeSetId, transactionId, trashId?}
      erase   {kind: 'node', op: 'erase', id, erasureId}  (from the erasure-tombstone record; never content)
    then {kind: 'cursor', cursor, count[, skipped]}: the newest journal ID (None without any), the record line
    count and the model paths that did not read as a record with an id.

    changeSetId and transactionId name the last committed write of the record's path (None when no journal wrote
    it, as with a fixture or a file written outside Core).
    """
    kinds = entity_kinds(entities)
    if since is not None and (not isinstance(since, str) or not since):
        raise HistoryError('UNKNOWN_CURSOR', 'a cursor is the ID of a committed transaction or erasure')
    with project_access(project, mode='read') as root:
        journal = _journal(root)
        ids = [event[0] for event in journal]
        if since is not None and since not in ids:
            raise HistoryError('UNKNOWN_CURSOR', f'{since} names no committed transaction or permanent erasure '
                                                 'of this project; export without --since for a full feed')
        start = ids.index(since) + 1 if since is not None else 0
        last = {}  # path -> (transactionId, changeSetId, afterHash) of its last committed write
        for event_id, kind, subject, files in journal:
            if kind == 'transaction':
                for path, hashes in files.items():
                    last[path] = (event_id, subject, hashes[1])
        snapshot = read_snapshot(root)
        tombstones = {}
        for path, raw in snapshot.items():
            if path.startswith('erasures/nodes/'):
                value = decode_json(raw)
                tombstones[value['erasureId']] = value['nodeId']
        if since is None:
            paths = {path for path in snapshot if _kind(path) in kinds}
            erased = []
        else:
            later = journal[start:]
            paths = {path for _, kind, _, files in later if kind == 'transaction' for path in files
                     if _kind(path) in kinds}
            erased = [(event_id, tombstones.get(event_id, subject)) for event_id, kind, subject, _ in later
                      if kind == 'erasure'] if 'node' in kinds else []
        lines, skipped = [], []
        for path in sorted(paths):
            kind, writer = _kind(path), last.get(path)
            if path in snapshot:
                try:
                    doc = decode_json(snapshot[path])
                except (ValueError, UnicodeError):
                    doc = None
                if not isinstance(doc, dict) or not isinstance(doc.get('id'), str):
                    skipped.append(path)
                    continue
                line = {'kind': kind, 'op': 'upsert', 'id': doc['id']}
                if 'key' in doc:
                    line['key'] = doc['key']
                line.update(revision=doc.get('revision'), hash=document_hash(doc),
                            changeSetId=writer[1] if writer else None, transactionId=writer[0] if writer else None,
                            doc=doc)
            elif writer is not None and writer[2] is None:
                record_id, trash_id = _deleted(root, path, writer)
                line = {'kind': kind, 'op': 'delete', 'id': record_id, 'changeSetId': writer[1],
                        'transactionId': writer[0]}
                if trash_id is not None:
                    line['trashId'] = trash_id
            else:  # gone without a journal delete (removed outside Core)
                line = {'kind': kind, 'op': 'delete', 'id': path.rsplit('/', 1)[1][:-len('.json')],
                        'changeSetId': None, 'transactionId': None}
            lines.append(line)
        lines += [{'kind': 'node', 'op': 'erase', 'id': node_id, 'erasureId': event_id} for event_id, node_id in erased]
    lines.sort(key=lambda line: (ENTITIES.index(line['kind']), line['id'], line['op']))
    cursor = {'kind': 'cursor', 'cursor': ids[-1] if ids else None, 'count': len(lines)}
    if skipped:
        cursor['skipped'] = sorted(skipped)
    return lines + [cursor]


def encode_lines(lines):
    """JSON Lines bytes: one compact UTF-8 JSON object per line, keys in the order export_events built them."""
    return ''.join(json.dumps(line, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n'
                   for line in lines).encode('utf-8')
