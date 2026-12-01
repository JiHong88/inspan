"""Approved, forward-only removal of Core-owned Node payloads and recovery copies.

The erasure journal stores hashes and sanitized outputs, NEVER original bytes.
After publication, recovery finishes erasure rather than resurrecting its input.
Completed receipts retain no output bodies. Historical approval hashes stay intact.
"""
from copy import deepcopy
from datetime import datetime, timezone
import os
import re
import uuid

from .approval import approval_requirement
from .resources import SCHEMA_VERSION, bundled_validator, schema_messages
from .content_validation import ContentValidator
from .impact_paths import mentions as hop_mentions
from .restructuring import restructuring_node_ids, redact_restructuring
from .model_store import (atomic_write, byte_hash, decode_json, document_hash, encode_json,
                          is_os_metadata, manifest_checksum, pending_transactions, project_access,
                          read_optional, read_snapshot, refresh_transaction_index, safe_path,
                          snapshot_hash, write_file)

ER_ID = re.compile(r'^er_[a-f0-9]{32}$')
NODE_ID = re.compile(r'^n_[A-Za-z0-9_-]{3,64}$')
MANAGED = ('model', 'trash', 'changes', 'transactions', 'validations', 'reviews',
           'artifact-observations', 'git-links', 'test-runs', 'important-kept', 'audits', 'erasures', 'cache')
REDACTED_REASON = 'Details removed by permanent Node erasure'
_verified_events = {}  # receipt bytes hash -> (event ID, status); see pending_erasures
_VERIFIED_LIMIT = 256


def _fail(code, message):
    from .apply_engine import ApplyError
    raise ApplyError(code, message)


def _contract(value, name):
    messages = schema_messages(bundled_validator(name), value)
    if messages:
        _fail('INVALID_ERASURE', '; '.join(messages))


def _request_hash(request):
    return document_hash({k: v for k, v in request.items() if k != 'requestHash'})


def _event_path(root, event_id):
    if not isinstance(event_id, str) or not ER_ID.fullmatch(event_id):
        _fail('INVALID_ERASURE', 'invalid erasure event ID')
    return safe_path(root, f'erasures/events/{event_id}.json')


def _save_event(root, event):
    event['manifestHash'] = manifest_checksum(event)
    _contract(event, 'erasure-event.schema.json')
    atomic_write(_event_path(root, event['id']), encode_json(event))


def _load_event(root, event_id):
    event = decode_json(_event_path(root, event_id).read_bytes())
    _contract(event, 'erasure-event.schema.json')
    request = event['request']
    _contract(request, 'prepared-erasure.schema.json')
    if (event['id'] != event_id or request['erasureId'] != event_id or
            manifest_checksum(event) != event['manifestHash'] or request['requestHash'] != _request_hash(request)):
        _fail('INVALID_ERASURE', 'erasure receipt identity or checksum mismatch')
    from .apply_engine import unpack
    for item in event['files']:
        safe_path(root, item['path'])
        # Recovery writes these outputs: an incomplete receipt must hold each one intact.
        if event['status'] != 'committed' and ('after' not in item or
                                               byte_hash(unpack(item['after'])) != item['afterHash']):
            _fail('INVALID_ERASURE', 'sanitized recovery output is missing or corrupt')
    return event


def pending_erasures(root):
    """Incomplete receipts. A receipt whose bytes were fully validated once in this
    process is not re-validated; any byte change invalidates the cached entry."""
    directory = safe_path(root, 'erasures/events')
    result = []
    for path in sorted(directory.glob('*.json')):
        digest = byte_hash(safe_path(root, path.relative_to(root)).read_bytes())
        cached = _verified_events.get(digest)
        if cached is None or cached[0] != path.stem:
            event = _load_event(root, path.stem)
            cached = (event['id'], event['status'])
            if len(_verified_events) >= _VERIFIED_LIMIT:
                _verified_events.clear()
            _verified_events[digest] = cached
        if cached[1] != 'committed':
            result.append(cached[0])
    return result


def erasure_events(root):
    """Validated erasure receipts for read-only history consumers; caller holds the project gate."""
    return [_load_event(root, path.stem) for path in sorted(safe_path(root, 'erasures/events').glob('*.json'))]


def _scope_snapshot(root, *, exclude_event=None):
    """Core-owned storage only. Inputs and user-owned exported plans are not scanned.

    Known OS metadata side files (.DS_Store, Thumbs.db, desktop.ini, ._*) are
    neither read, hashed, nor deleted: Finder or Explorer may add them at any time.
    """
    result = {'config.json': safe_path(root, 'config.json').read_bytes()}
    for folder in MANAGED:
        directory = safe_path(root, folder)
        if not directory.exists():
            continue
        for parent, directories, files in os.walk(directory, followlinks=False):
            for name in directories:
                safe_path(root, (os.path.join(parent, name))[len(str(root)) + 1:])
            for name in files:
                if is_os_metadata(name):
                    continue
                path = os.path.join(parent, name)
                relative = path[len(str(root)) + 1:].replace(os.sep, '/')
                if relative == f'erasures/events/{exclude_event}.json':
                    continue
                target = safe_path(root, relative)
                if not target.is_file():
                    _fail('INVALID_ERASURE', f'not a regular managed file: {relative}')
                result[relative] = target.read_bytes()
    return result


def _targets(change, op, node_id, trash_ids, discards):
    """Whether one operation wrote the Node: its own, its trash entry, or a discard of a copy of it.

    A discard names its file by stem, which may be any name, so it counts only for the ChangeSet
    `_build` found it in (`discards` holds (changeSetId, stem)).
    """
    if op['action'] == 'repair' and op.get('source') == 'discard':
        return (change['id'], op['targetId']) in discards
    return ((op['entity'] == 'node' and op['targetId'] == node_id) or
            (op['entity'] == 'trash' and op['targetId'] in trash_ids))


def _redact_change(value, node_id, trash_ids, *, force=False, discards=frozenset()):
    change = deepcopy(value)
    relevant = (force or any(_targets(change, op, node_id, trash_ids, discards) for op in change['operations']) or
                change['trigger']['targetId'] == node_id or
                any(i['nodeId'] == node_id for i in change['impacts']) or hop_mentions(change, node_id) or
                node_id in restructuring_node_ids(change.get('restructuring')))
    if not relevant:
        return change
    for index, op in enumerate(change['operations']):
        if _targets(change, op, node_id, trash_ids, discards):
            change['operations'][index] = {k: op[k] for k in ('id', 'entity', 'targetId')}
            change['operations'][index]['action'] = 'erased'
    change['trigger']['reason'] = REDACTED_REASON
    if node_id in restructuring_node_ids(change.get('restructuring')):
        change['restructuring'] = redact_restructuring(change['restructuring'])
    change['validation'].pop('notes', None)
    for impact in change['impacts']:
        impact.pop('reason', None)
    change['erasedNodeIds'] = sorted(set(change.get('erasedNodeIds', [])) | {node_id})
    return change


def _redact_report(value, node_id, *, force=False):
    """Drop the Node's own validation evidence everywhere. Only a transaction that
    touched the Node (force) loses its warnings wholesale; elsewhere just the
    warning lines naming the ID go, so unrelated audit warnings survive."""
    report = deepcopy(value)
    report['nodes'] = [n for n in report['nodes'] if n['nodeId'] != node_id]
    report['reviewNodeIds'] = [nid for nid in report['reviewNodeIds'] if nid != node_id]
    report['warnings'] = [] if force else [w for w in report['warnings'] if node_id not in w]
    return report


def _change_targets_node(change, node_id, trash_ids, discards=frozenset()):
    """The plan itself operated on the Node; being a mere impact candidate does not count."""
    return (any(_targets(change, op, node_id, trash_ids, discards) for op in change['operations']) or
            change['trigger']['targetId'] == node_id or
            node_id in restructuring_node_ids(change.get('restructuring')))


def _review_mentions(record, node_id):
    """Reviewer prose or linked follow-up evidence that names the Node.

    A context entry holds only the ID, revision and document hash; it does not count.
    """
    def scan(value):
        if isinstance(value, dict):
            return any(scan(v) for v in value.values())
        if isinstance(value, list):
            return any(scan(v) for v in value)
        return isinstance(value, str) and node_id in value
    return (scan(record['request']['assessment']) or
            any(t['entity'] == 'node' and t['targetId'] == node_id
                for follow_up in record['followUps'] for t in follow_up['targets']))


def _successors(records, doomed):
    """`doomed` and every record after one of them in its predecessor chain."""
    doomed, grown = set(doomed), True
    while grown:
        grown = False
        for rid, record in records.items():
            if rid not in doomed and record['request']['expectedPreviousRecordId'] in doomed:
                doomed.add(rid)
                grown = True
    return doomed


def _review_updates(reviews, node_id, targeted_changes, forced=frozenset()):
    """Decide per record. The candidate's own chain and chains reviewing a change that
    targeted the Node go entirely; elsewhere only records naming the Node, records in
    `forced` (file evidence on a deleted observation) and their successors go, so the
    predecessor chain stays unbroken."""
    deleted, scopes, retained = [], set(), 0
    for folder, records in sorted(reviews.items()):
        _, change_id, candidate = folder.split('/')
        if candidate == node_id or change_id in targeted_changes:
            doomed = set(records)
        else:
            doomed = _successors(records, {rid for rid, record in records.items()
                                           if rid in forced or _review_mentions(record, node_id)})
            retained += sum(1 for rid, record in records.items() if rid not in doomed and
                            any(v['entity'] == 'node' and v['targetId'] == node_id for v in record['context']))
        if doomed:
            scopes.add((change_id, candidate))
            deleted += [f'{folder}/{rid}.json' for rid in doomed]
    summary = {'deletedRecords': len(deleted), 'retainedContextRecords': retained,
               'deletedScopes': [{'changeSetId': c, 'nodeId': n} for c, n in sorted(scopes)]}
    return deleted, summary


def _names(value, node_id):
    if isinstance(value, dict):
        return any(_names(v, node_id) for v in value.values())
    if isinstance(value, list):
        return any(_names(v, node_id) for v in value)
    return isinstance(value, str) and node_id in value


def _observation_updates(chains, node_id, targeted_changes, deleted_reviews):
    """{observation ID: path} of the Artifact observations that go. Bytes and context entries (ID, revision,
    hash) never quote design, but a re-observation's `designChange` may: a record goes, with its successors,
    when its justification names the Node, cites a review of a change that targeted the Node or a review
    record this erasure deletes, or is a reason given while the Node's entry in the file's context changed
    since the previous record (the reason explains that change)."""
    def entry(record):
        return next((item for item in record['context'] if item['entity'] == 'node' and item['targetId'] == node_id),
                    None) if record is not None else None

    doomed = {}
    for folder, records in sorted(chains.items()):
        seeds = set()
        for rid, record in records.items():
            change = record.get('designChange')
            if change is None:
                continue
            review = change.get('impactReview')
            previous = records.get(record['request']['expectedPreviousRecordId'])
            if (_names(change, node_id) or
                    review is not None and (review['changeSetId'] in targeted_changes or review['id'] in deleted_reviews) or
                    'reason' in change and entry(record) != entry(previous)):
                seeds.add(rid)
        for rid in _successors(records, seeds):
            doomed[rid] = f'{folder}/{rid}.json'
    return doomed


def _redact_manifest(original, node_id, trash_ids, event_id, discards=frozenset()):
    from .apply_engine import pack, repair_operations, unpack
    value = deepcopy(original)
    request = value['request']
    # A repaired file's before is the broken record it replaced: possibly not JSON, without an id
    # or holding another one. Its repair operation's targetId names the record, never its bytes.
    repaired = repair_operations(request['changeSet'])
    # Apply may have computed more impacts than the input plan. Redact shared
    # annotations consistently across the plan, recorded change and prepared impacts.
    force = (_redact_change(request['changeSet'], node_id, trash_ids, discards=discards) != request['changeSet'] or
             any(i['nodeId'] == node_id for i in request['impacts']) or hop_mentions(request, node_id))
    for item in value['files']:
        if item['path'].startswith('changes/'):
            for side in ('before', 'after'):
                if item[side] is not None:
                    data = decode_json(unpack(item[side]))
                    force |= _redact_change(data, node_id, trash_ids, discards=discards) != data
    request['changeSet'] = _redact_change(request['changeSet'], node_id, trash_ids, force=force, discards=discards)
    for item in value['files']:
        if 'erased' in item:
            continue
        op = repaired.get(item['path'])
        if op is not None:
            if op['source'] == 'discard':
                # A discard's targetId is a file stem, never a record id: only a copy `_build` found
                # holding the Node goes, as for a version of it; a copy of another record keeps its bytes.
                if (value['changeSetId'], op['targetId']) in discards:
                    item.update(before=None, after=None, beforeHash=None, afterHash=None,
                                erased={'entity': op['entity'], 'targetId': op['targetId'], 'nodeId': node_id})
            elif (op['entity'], op['targetId']) == ('node', node_id) or (op['entity'] == 'trash' and
                                                                           op['targetId'] in trash_ids):
                # The Node's own repair or its trash entry's: the broken before goes with the version.
                item.pop('beforeOpaque', None)
                item.update(before=None, after=None, beforeHash=None, afterHash=None,
                            erased={'entity': op['entity'], 'targetId': op['targetId'], 'nodeId': node_id})
            continue  # another record's repair keeps its bytes, opaque ones undecoded
        versions = [decode_json(unpack(item[s])) for s in ('before', 'after') if item[s] is not None]
        kind = ('node' if item['path'].startswith('model/nodes/') else
                'trash' if item['path'].startswith('trash/nodes/') else None)
        target = next((v['id'] for v in versions if
                       (kind == 'node' and v['id'] == node_id) or
                       (kind == 'trash' and v['node']['id'] == node_id)), None)
        if target:
            item.update(before=None, after=None, beforeHash=None, afterHash=None,
                        erased={'entity': kind, 'targetId': target, 'nodeId': node_id})
            continue
        for side in ('before', 'after'):
            if item[side] is None or not item['path'].startswith(('changes/', 'validations/')):
                continue
            data = decode_json(unpack(item[side]))
            if item['path'].startswith('changes/'):
                data = _redact_change(data, node_id, trash_ids, force=force, discards=discards)
            else:
                data = _redact_report(data, node_id, force=force)
            # Preserve unrelated snapshot bytes, including their original formatting.
            if data != decode_json(unpack(item[side])):
                raw = encode_json(data)
                item[side], item[side + 'Hash'] = pack(raw), byte_hash(raw)
    if force:
        # Only a transaction that touched the Node loses its prose wholesale.
        request['warnings'] = []
        for impact in request['impacts']:
            impact.pop('reason', None)
        if 'error' in value:
            value['error']['message'] = REDACTED_REASON
    else:
        request['warnings'] = [w for w in request['warnings'] if node_id not in w]
        if 'error' in value and node_id in value['error']['message']:
            value['error']['message'] = REDACTED_REASON
    if 'lifecycleChanges' in request:
        request['lifecycleChanges'] = [v for v in request['lifecycleChanges'] if v['nodeId'] != node_id]
        if not request['lifecycleChanges']:
            del request['lifecycleChanges']
    if 'repairs' in request:
        # The Node's own repair summary holds its field values (changes, journalChanges); others
        # keep theirs and lose only the error lines that name the Node.
        # A discard summary names the record it held by recordId; its targetId is only a file stem.
        request['repairs'] = [dict(r, errors=[e for e in r['errors'] if node_id not in e['message']])
                              for r in request['repairs'] if not (r['entity'] == 'node' and node_id in (
                                  (r.get('recordId'),) if r['source'] == 'discard' else
                                  (r['targetId'], r.get('recordId')))) and
                              not (r['entity'] == 'trash' and r['targetId'] in trash_ids)]
        if not request['repairs']:
            del request['repairs']
    if value == original:
        return value  # Unrelated journals keep their exact bytes and audit warnings.
    value['erasedNodeIds'] = sorted(set(value.get('erasedNodeIds', [])) | {node_id})
    value['redactionEventId'] = event_id
    value['manifestHash'] = manifest_checksum(value)
    # requestHash / approval are deliberately the ORIGINAL approval identity.
    return value


def _copies_node(value, node_id, keys):
    """Whether a readable record (a dict with a string id) is this Node or a copy of it.

    Its own id or key, or those of a Node it wraps (a trash entry's `node`), at any path. Prose that
    mentions them is not a copy, as in ordinary history, where _redact_manifest never scans prose.
    """
    records = [value] + ([value['node']] if isinstance(value.get('node'), dict) else [])
    return any(record.get('id') == node_id or (isinstance(record.get('key'), str) and record['key'] in keys)
               for record in records)


def _check_replaced(replaced, node_id, keys):
    """Refuse when the Node's id or key survives in the broken bytes another record's repair replaced.

    Those bytes are kept exactly (an opaque before is never decoded), and blanking them would break
    that repair's beforeFileHash. A readable before that is a record (a dict with a string id) is
    judged by its structure (_copies_node), whatever its path: a Node copied into an Edge file still
    refuses. Other befores (not JSON, not a dict, no string id) keep the byte search: a Node file has
    no reason to name another Node's id, and no record but a Node holds a key; Edge and View befores
    name Node ids as references, like their readable history.
    """
    from .apply_engine import readable_document, unpack
    ident = re.compile(rb'(?<![A-Za-z0-9_-])' + re.escape(node_id.encode()) + rb'(?![A-Za-z0-9_-])')
    quoted = [b'"' + key.encode() + b'"' for key in keys]
    for transaction_id, item in replaced:
        raw = unpack(item['before'])
        if raw is None:
            continue
        readable, value = readable_document(raw)
        if readable and isinstance(value, dict) and isinstance(value.get('id'), str):
            copied = _copies_node(value, node_id, keys)
        else:
            copied = (item['path'].startswith('model/nodes/') and ident.search(raw)) or any(k in raw for k in quoted)
        if copied:
            _fail('UNSUPPORTED_OPERATION', f'repair journal {transaction_id} replaced {item["path"]}, a broken file '
                  "that holds this Node's id or key; its bytes cannot be redacted without breaking that repair's "
                  'history, so permanent erasure is refused')


def _build(root, node_id, event_id):
    if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id):
        _fail('INVALID_ERASURE', 'invalid Node ID')
    if read_optional(root, f'erasures/nodes/{node_id}.json') is not None:
        _fail('PERMANENTLY_ERASED', 'Node has already been permanently erased')
    from .apply_engine import check_model, load_manifest, repair_operations, unpack, validate_contract
    from .history import HistoryQuery, committed_evidence
    from .proposal_compiler import validate_entity
    query, _ = check_model(read_snapshot(root))
    HistoryQuery(root).verify()  # Never redact already corrupt history and call it repaired.
    if node_id in query.nodes and query.get_node_references(node_id)['references']:
        _fail('REFERENCES_REMAIN', 'explicitly reassign or remove all live references before permanent deletion')
    original = _scope_snapshot(root)
    trash_ids, versions, manifests, replaced, discards = set(), [], {}, [], set()
    for path, raw in original.items():
        if path.startswith('cache/') or path.rsplit('/', 1)[-1].startswith('.inspan-'):
            continue
        if not path.endswith('.json'):
            _fail('INVALID_ERASURE', f'unknown file in Core storage: {path}; remove it, then prepare the erasure again')
        value = decode_json(raw)
        if path.startswith('model/nodes/') and value['id'] == node_id:
            versions.append(value)
        elif path.startswith('trash/nodes/') and value['node']['id'] == node_id:
            trash_ids.add(value['id']); versions.append(value['node'])
        elif path.startswith('transactions/'):
            if path.count('/') != 2 or not path.endswith('/manifest.json'):
                _fail('INVALID_ERASURE', f'unknown transaction payload: {path}')
            manifest = load_manifest(root, path.split('/')[1])
            manifests[path] = manifest
            repairs = repair_operations(manifest['request']['changeSet'])
            for item in manifest['files']:
                op = repairs.get(item['path'])
                if op is not None and 'erased' not in item and op['source'] == 'discard':
                    # A discarded duplicate-id copy: a version of the Node when it held its id (blanked
                    # whole), else bytes another record's repair removed (checked like a replaced before).
                    copy = decode_json(unpack(item['before']))
                    if op['entity'] == 'node' and copy.get('id') == node_id:
                        versions.append(copy)
                        discards.add((manifest['changeSetId'], op['targetId']))
                    else:
                        replaced.append((manifest['transactionId'], item))
                    continue
                if op is not None and 'erased' not in item:
                    # Only the written after is a version: the before is the broken record it
                    # replaced (maybe opaque), never decoded and never a policy version.
                    after = decode_json(unpack(item['after']))
                    if op['entity'] == 'node' and op['targetId'] == node_id:
                        versions.append(after)
                    elif op['entity'] == 'trash' and after['node']['id'] == node_id:
                        # A repaired trash entry of the Node: its whole item goes (_redact_manifest).
                        trash_ids.add(op['targetId']); versions.append(after['node'])
                    elif op['source'] == 'rekey':
                        # Another Node's own journaled version (Apply checked it equals its last write):
                        # it held the shared key Core issued to it, so it copies nothing of this Node.
                        pass
                    else:
                        replaced.append((manifest['transactionId'], item))
                    continue
                for side in ('before', 'after'):
                    if item[side] is None:
                        continue
                    data = decode_json(unpack(item[side]))
                    if item['path'].startswith('model/nodes/') and data['id'] == node_id:
                        versions.append(data)
                    elif item['path'].startswith('trash/nodes/') and data['node']['id'] == node_id:
                        trash_ids.add(data['id']); versions.append(data['node'])
        elif path.startswith('changes/'):
            for op in value['operations']:
                data = op.get('data')
                if op['entity'] == 'node' and op['targetId'] == node_id and data:
                    versions.append(data)
                elif op['entity'] == 'trash' and data and data['node']['id'] == node_id:
                    trash_ids.add(op['targetId']); versions.append(data['node'])
    if not versions:
        _fail('MISSING_TARGET', 'no live, trashed, or recorded Node payload exists')
    _check_replaced(replaced, node_id, {v['key'] for v in versions if isinstance(v.get('key'), str)})
    redacted_manifests = {path: _redact_manifest(value, node_id, trash_ids, event_id, discards)
                         for path, value in manifests.items()}
    forced_changes = {value['changeSetId'] for value in redacted_manifests.values()
                      if node_id in value['request']['changeSet'].get('erasedNodeIds', [])}
    forced_transactions = {path.split('/')[1] for path, value in redacted_manifests.items()
                           if value['changeSetId'] in forced_changes}
    targeted_changes = {m['changeSetId'] for m in manifests.values()
                        if _change_targets_node(m['request']['changeSet'], node_id, trash_ids, discards)}
    updates, reviews, observations, runs = {}, {}, {}, {}
    for path, raw in original.items():
        name = path.rsplit('/', 1)[-1]
        if path.startswith('cache/') or name.startswith('.inspan-') and name.endswith('.tmp'):
            updates[path] = None
            continue
        value = decode_json(raw)
        after = value
        if path.startswith('model/nodes/') and value['id'] == node_id:
            updates[path] = None
        elif path.startswith('trash/nodes/') and value['node']['id'] == node_id:
            updates[path] = None
        elif path.startswith('changes/'):
            if _change_targets_node(value, node_id, trash_ids, discards):
                targeted_changes.add(value['id'])
            after = _redact_change(value, node_id, trash_ids, force=value['id'] in forced_changes, discards=discards)
        elif path in manifests:
            after = redacted_manifests[path]
        elif path.startswith('validations/'):
            after = _redact_report(value, node_id, force=name[:-len('.json')] in forced_transactions)
        elif path.startswith('reviews/'):
            if path.count('/') != 3:
                _fail('INVALID_ERASURE', f'unknown review payload: {path}')
            reviews.setdefault(path.rsplit('/', 1)[0], {})[value['id']] = value
        elif path.startswith('artifact-observations/'):
            if path.count('/') != 2:
                _fail('INVALID_ERASURE', f'unknown observation payload: {path}')
            observations.setdefault(path.rsplit('/', 1)[0], {})[value['id']] = value
        elif path.startswith('important-kept/'):
            if value.get('nodeId') == node_id:
                # A record that a value of the Node marked important was kept quotes its value and words.
                updates[path] = None
                continue
        elif path.startswith('audits/'):
            if value.get('nodeId') == node_id:
                updates[path] = None
                continue
            if any(item.get('nodeId') == node_id for item in value.get('sample', ())):
                after = deepcopy(value)
                after['sample'] = [({'erased': True, 'stratum': item['stratum']} if item.get('nodeId') == node_id else item)
                                   for item in after['sample']]
        elif path.startswith('test-runs/'):
            if node_id in value.get('request', {}).get('nodeIds', []):
                # A session-reported run names the Node; it cannot outlive the erased identity.
                updates[path] = None
                continue
            runs[path] = value
        if after != value:
            updates[path] = encode_json(after)
    # Review prose and a re-observation's reason can quote source design, but a downstream context entry cannot.
    # A deleted observation takes the reviews and test runs that cite it as file evidence, and a deleted review
    # the re-observations that cite it, until nothing more goes. Unrelated chains and byte-only observations remain.
    forced = set()
    while True:
        deleted_reviews, review_summary = _review_updates(reviews, node_id, targeted_changes, forced)
        deleted_ids = {path.rsplit('/', 1)[1][:-len('.json')] for path in deleted_reviews}
        doomed = _observation_updates(observations, node_id, targeted_changes, deleted_ids)
        more = {rid for records in reviews.values() for rid, record in records.items() if rid not in deleted_ids and
                any(item['observationId'] in doomed for item in record['request'].get('artifactEvidence', []))}
        if not more:
            break
        forced |= more
    for path in deleted_reviews + sorted(doomed.values()):
        updates[path] = None
    for path, value in runs.items():
        if any(item.get('observationId') in doomed for item in value.get('request', {}).get('observations', [])):
            updates[path] = None
    updates[f'erasures/nodes/{node_id}.json'] = encode_json({
        'schemaVersion': SCHEMA_VERSION, 'nodeId': node_id, 'erasureId': event_id})
    candidate = dict(read_snapshot(root))
    for path, raw in updates.items():
        if path in candidate or path.startswith('erasures/nodes/'):
            if raw is None:
                candidate.pop(path, None)
            else:
                candidate[path] = raw
    check_model(candidate)
    for manifest in redacted_manifests.values():
        validate_contract(manifest, 'transaction.schema.json')
        validate_contract(manifest['request'], 'prepared-apply.schema.json')
        validate_entity(manifest['request']['changeSet'], 'changeset.schema.json')
        if manifest['status'] == 'committed':
            _, history, _ = committed_evidence(manifest)
            if history[0] in candidate and decode_json(candidate[history[0]]) != history[1]:
                _fail('INVALID_ERASURE', 'planned history and redacted journal disagree')
    # Erasing historical versions must respect every layer in which the identity existed.
    policies = [approval_requirement(query.config, {node_id: node}, {node_id}, {'destructive_change'},
                                    operations=[{'entity': 'node', 'action': 'delete'}], impacts=[],
                                    before_nodes={node_id: node}, operation_types={'node.erase'}) for node in versions]
    rank = {'autonomous': 0, 'balanced': 1, 'strict': 2}
    policy = deepcopy(max(policies, key=lambda p: rank[p['effectiveMode']]))
    policy.pop('decider', None)  # erasure keeps its existing, person-only prepared contract
    policy['required'] = any(p['required'] for p in policies)
    policy['layerModes'] = {layer: mode for p in policies for layer, mode in p['layerModes'].items()}
    return original, dict(sorted(updates.items())), policy, review_summary


def _prepare(root, node_id, event_id):
    """(prepared request, original managed snapshot, planned updates) under the caller's write gate."""
    _event_path(root, event_id)
    original, updates, policy, review_summary = _build(root, node_id, event_id)
    from .ai_decisions import effective_ai_scope
    if effective_ai_scope(root, original) == 'all':
        from .approval import ai_decision
        # Erasure keeps its own rebuild and sanitized journal; delegation changes only the approver.
        policy['required'] = True
        policy['decider'] = 'ai'
        policy['aiDecision'] = ai_decision('ai', policy, [{'entity': 'node', 'action': 'delete'}],
                                           kind='prepared_erasure', scope='all')
    result = {'schemaVersion': SCHEMA_VERSION, 'kind': 'prepared_erasure', 'erasureId': event_id,
              'nodeId': node_id, 'projectRoot': str(root), 'baseHash': snapshot_hash(original),
              'irreversible': True, 'approvalRequirement': policy,
              'contentValidation': ContentValidator(decode_json(original['config.json'])).evidence(),
              'reviews': review_summary,
              'files': [{'path': path, 'beforeHash': byte_hash(original.get(path)), 'afterHash': byte_hash(raw)}
                        for path, raw in updates.items()]}
    result['requestHash'] = _request_hash(result)
    _contract(result, 'prepared-erasure.schema.json')
    return result, original, updates


def prepare_erasure(project, node_id):
    """Reviewable hashes, file scope and policy; no original Node bodies in the request."""
    with project_access(project) as root:
        return _prepare(root, node_id, 'er_' + uuid.uuid4().hex)[0]


def _result(event, status):
    return {'schemaVersion': SCHEMA_VERSION, 'kind': 'erasure_result', 'erasureId': event['id'],
            'transactionId': event['id'], 'nodeId': event['request']['nodeId'], 'status': status,
            'irreversible': True, 'paths': [f['path'] for f in event['files']],
            'conflicts': event.get('conflicts', [])}


def _resume(root, event):
    if event['status'] == 'committed':
        return _result(event, 'applied')
    from .apply_engine import check_model, unpack
    current = _scope_snapshot(root, exclude_event=event['id'])
    files = {item['path']: item for item in event['files']}
    allowed = {path: {digest} for path, digest in event['baseline'].items()}
    for path, item in files.items():
        allowed[path] = {item['beforeHash'], item['afterHash']}
    # Atomic-write leftovers contain only sanitized outputs. They are Core-owned
    # scratch files and must not become recoverable payload copies themselves.
    for path in list(current):
        name = path.rsplit('/', 1)[-1]
        if name.startswith('.inspan-') and name.endswith('.tmp') and path not in allowed:
            write_file(root, path, None)
            del current[path]
    conflicts = sorted(path for path in current.keys() | allowed.keys()
                       if byte_hash(current.get(path)) not in allowed.get(path, set()))
    if conflicts:
        event.update(status='conflicted', conflicts=conflicts)
        _save_event(root, event)
        return _result(event, 'conflicted')
    event.update(status='applying')
    event.pop('conflicts', None)
    _save_event(root, event)
    for item in event['files']:
        current_hash = byte_hash(read_optional(root, item['path']))
        if current_hash not in (item['beforeHash'], item['afterHash']):
            event.update(status='conflicted', conflicts=[item['path']])
            _save_event(root, event)
            return _result(event, 'conflicted')
        if current_hash != item['afterHash']:
            write_file(root, item['path'], unpack(item['after']))
    actual = _scope_snapshot(root, exclude_event=event['id'])
    expected = dict(event['baseline'])
    for item in event['files']:
        if item['afterHash'] is None:
            expected.pop(item['path'], None)
        else:
            expected[item['path']] = item['afterHash']
    if {p: byte_hash(raw) for p, raw in actual.items()} != expected:
        _fail('ERASURE_CONFLICT', 'managed files changed while completing erasure; recovery required')
    check_model(read_snapshot(root))
    event['status'] = 'committed'
    event['completedAt'] = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
    for item in event['files']:
        item.pop('after')
    _save_event(root, event)
    # The derived index under cache/ was removed with the other cache files; rebuild
    # it from the redacted journals now rather than on the next reader's gate.
    refresh_transaction_index(root)
    return _result(event, 'applied')


def apply_erasure(project, prepared, approval=None):
    _contract(prepared, 'prepared-erasure.schema.json')
    from .apply_engine import approval_for, pack
    with project_access(project) as root:
        path = _event_path(root, prepared['erasureId'])
        if path.exists():
            event = _load_event(root, prepared['erasureId'])
            if event['request'] != prepared:
                _fail('ERASURE_CONFLICT', 'erasure ID is already bound to another request')
            return _result(event, 'applied')
        current, original, updates = _prepare(root, prepared['nodeId'], prepared['erasureId'])
        if current != prepared:
            _fail('PRECONDITION_CONFLICT', 'erasure scope or policy changed; prepare and approve again')
        approval_for(current, approval)
        baseline = {path: byte_hash(raw) for path, raw in original.items()}
        event = {'schemaVersion': SCHEMA_VERSION, 'id': prepared['erasureId'], 'status': 'applying',
                 'createdAt': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
                 'request': deepcopy(prepared), 'approval': deepcopy(approval), 'baseline': baseline,
                 'files': [{**scope, 'after': pack(updates[scope['path']])} for scope in prepared['files']]}
        try:
            _save_event(root, event)  # Point of no return. No original bytes in this journal.
            return _resume(root, event)
        except Exception:
            if not path.exists():
                raise
            durable = _load_event(root, event['id'])
            return _result(durable, 'applied' if durable['status'] == 'committed' else 'recovery_required')


def recover_erasure(project, event_id):
    with project_access(project, recovery=True) as root:
        transactions, erasures = pending_transactions(root), pending_erasures(root)
        if transactions or any(e != event_id for e in erasures):
            from .apply_engine import ApplyError
            raise ApplyError('RECOVERY_CONFLICT', 'another incomplete transaction must be resolved first',
                             transaction_ids=transactions, erasure_ids=erasures)
        event = _load_event(root, event_id)
        try:
            return _resume(root, event)
        except OSError:
            durable = _load_event(root, event_id)
            return _result(durable, 'applied' if durable['status'] == 'committed' else 'recovery_required')


def get_erasure_status(project, event_id=None, *, node_id=None):
    with project_access(project, recovery=True, mode='read') as root:
        if event_id is None:
            if node_id is not None and (not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id)):
                _fail('INVALID_ERASURE', 'invalid Node ID')
            result = []
            for path in sorted(safe_path(root, 'erasures/events').glob('*.json')):
                event = _load_event(root, path.stem)
                if node_id is None or event['request']['nodeId'] == node_id:
                    result.append(get_erasure_status(root, event['id']))
            return result
        if node_id is not None:
            _fail('INVALID_ERASURE', 'use an erasure ID or a Node filter, not both')
        event = _load_event(root, event_id)
        return {**_result(event, 'applied' if event['status'] == 'committed' else event['status']),
                'createdAt': event['createdAt'], 'completedAt': event.get('completedAt'),
                'requestHash': event['request']['requestHash']}


def erased_review_scopes(root):
    """Explain missing review chains instead of silently reporting 'never reviewed'."""
    result = set()
    for path in safe_path(root, 'erasures/events').glob('*.json'):
        event = _load_event(root, path.stem)
        if event['status'] == 'committed':
            for item in event['files']:
                parts = item['path'].split('/')
                if len(parts) == 4 and parts[0] == 'reviews' and item['afterHash'] is None:
                    result.add((parts[1], parts[2]))
    return result
