"""Read-only history from recorded ChangeSets and checked transaction snapshots.

Never replay a historical patch against today's model or infer cross-change
causality. A rolled-back attempt is not evidence of a committed design change.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime

from .apply_engine import load_manifest, repair_operations, snapshot_value, unpack
from .model_store import (decode_json, document_hash, project_access, read_optional, read_snapshot, time_order,
                          transaction_index)
from .impact_paths import all_edge_ids, edge_ids, hop_index, route_hops
from .proposal_compiler import validate_entity


class HistoryError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    def as_dict(self):
        return {'code': self.code, 'message': str(self)}


def _time(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def _same(left, right):
    # Python considers True == 1; JSON design values must retain that distinction.
    return document_hash(left) == document_hash(right)


def _field_changes(before, after, *, before_exists=True, after_exists=True, path=''):
    if before_exists and after_exists and _same(before, after):
        return []
    if before_exists and after_exists and isinstance(before, dict) and isinstance(after, dict):
        result = []
        for key in sorted(before.keys() | after.keys()):
            escaped = key.replace('~', '~0').replace('/', '~1')
            result.extend(_field_changes(before.get(key), after.get(key),
                                         before_exists=key in before, after_exists=key in after,
                                         path=path + '/' + escaped))
        return result
    item = {'path': path, 'kind': 'added' if not before_exists else 'removed' if not after_exists else 'changed',
            'beforeExists': before_exists, 'afterExists': after_exists}
    if before_exists:
        item['before'] = deepcopy(before)
    if after_exists:
        item['after'] = deepcopy(after)
    # Arrays are compared as whole values; index shifts are not independent edits.
    return [item]


def field_changes(before, after):
    """JSON Pointer changes from one document to another, as `inspan diff` shows them (a repair's approval diffs)."""
    return _field_changes(before, after)


def _filter(entity, target_id, node_id=None):
    if node_id is not None:
        if entity is not None or target_id is not None:
            raise HistoryError('INVALID_QUERY', 'use --node or --entity/--target, not both')
        entity, target_id = 'node', node_id
    if entity is not None and entity not in ('node', 'edge', 'view', 'artifact', 'trash', 'config'):
        raise HistoryError('INVALID_QUERY', 'unknown history entity type')
    if target_id is not None and (entity is None or not isinstance(target_id, str) or not target_id):
        raise HistoryError('INVALID_QUERY', 'a nonempty target requires an entity type')
    return entity, target_id


def summarize_operations(document, key):
    """`document` with its operation list replaced by operationCount and operationCounts
    (entity.action -> count); `log --summary` and `trace --summary` use it."""
    operations = document.get(key) or []
    counts = {}
    for op in operations:
        name = f"{op.get('entity')}.{op.get('action')}"
        counts[name] = counts.get(name, 0) + 1
    result = {name: value for name, value in document.items() if name != key}
    result.update(operationCount=len(operations), operationCounts=dict(sorted(counts.items())))
    return result


def _attempt(transaction_id, manifest):
    """The index-shaped facts of one attempt, taken from a fully checked manifest."""
    result = {key: manifest[key] for key in ('status', 'changeSetId', 'createdAt')}
    result.update(transactionId=transaction_id, requestHash=manifest['request']['requestHash'])
    if 'error' in manifest:
        result['error'] = manifest['error']
    return result


def _attempt_summary(attempt):
    result = {key: attempt[key] for key in ('transactionId', 'status', 'createdAt', 'requestHash')}
    if 'error' in attempt:
        result['error'] = deepcopy(attempt['error'])
    return result


def committed_evidence(manifest):
    """(snapshots by entity identity, journal history copy, validation report) of a committed manifest.

    Snapshots are matched by entity identity, not filenames or current model state. manifestHash
    covers what Apply wrote, so nothing is matched again against the plan. A repaired file's before
    is the broken record it replaced: it may be opaque (shown as {opaque, byteHash}), not an object
    or carry another id, so only its written after names it. A discard writes no after: its
    operation names the file by stem (targetId).
    """
    snapshots, history, report = {}, None, None
    repairs = repair_operations(manifest['request']['changeSet'])
    for item in manifest['files']:
        path = item['path']
        if 'erased' in item:
            snapshots[(item['erased']['entity'], item['erased']['targetId'])] = {**item, 'before': None, 'after': None}
            continue
        before, after = snapshot_value(item, 'before'), snapshot_value(item, 'after')
        kind = next((kind for kind in ('node', 'edge', 'view', 'artifact') if path.startswith(f'model/{kind}s/')), None)
        if path.startswith('trash/nodes/'):
            kind = 'trash'
        if path == 'config.json':
            kind = 'config'
        if kind and path in repairs and repairs[path]['source'] == 'discard':
            snapshots[(repairs[path]['entity'], repairs[path]['targetId'])] = {**item, 'before': before, 'after': None}
        elif kind:
            value = after if after is not None or path in repairs else before
            snapshots[(kind, 'project' if kind == 'config' else value['id'])] = {**item, 'before': before, 'after': after}
        elif path.startswith('changes/'):
            history = (path, after)
        elif path == f'validations/{manifest["transactionId"]}.json':
            report = (path, after, unpack(item['after']))
    if history is None or report is None:
        raise HistoryError('INVALID_HISTORY', 'committed transaction is missing history or validation evidence')
    return snapshots, history, report


class HistoryQuery:
    """A consistent point-in-time history view under the existing Core read gate.

    Listing reads the recorded ChangeSet files and the derived transaction index.
    The byte snapshots of a committed journal are decoded and checked the first
    time that ChangeSet's evidence is needed (trace, diff, committed_snapshot,
    entity filters) or when verify() is called. Committed journals are immutable
    apart from permanent erasure, which keeps the deferred reads consistent.

    `evidence_limit` is for a caller that keeps the object over many requests: the
    journal data (checked manifests, decoded snapshots) of at most that many
    ChangeSets stays in memory. The data of the ChangeSets used longest ago is
    dropped and read and checked again when a trace, a diff or a snapshot needs it.
    What an entity filter needs of a journal is kept for every ChangeSet as a small
    table (`_relevance`). None keeps everything that was read.
    """
    def __init__(self, project, evidence_limit=None, *, index=True):
        if evidence_limit is not None and (type(evidence_limit) is not int or evidence_limit < 1):
            raise ValueError('evidence_limit must be a positive integer or None')
        self._index = index
        self._entries = {}
        self._manifests = {}
        self._evidence = {}
        self._roles = {}
        self._reverted = None  # IDs a live committed rollback reverts (change_review.reverted_ids), once read
        self._evidence_limit = evidence_limit
        self._recent = {}  # ChangeSet ids whose journal data is held, least recently used first
        with project_access(project, mode='read', index=self._index) as root:
            self._root = root
            with self._guarded():
                self._load(root)
        if evidence_limit is not None:
            # The load reads journals only where the index or a ChangeSet file is missing; none is kept for later.
            self._manifests.clear()
            self._evidence.clear()
            self._recent.clear()

    @contextmanager
    def _guarded(self):
        try:
            yield
        except HistoryError:
            raise
        except (ValueError, KeyError, TypeError) as exc:
            raise HistoryError('INVALID_HISTORY', str(exc)) from exc

    def _manifest(self, transaction_id):
        """One fully checked manifest; the read gate is re-entered for a deferred load."""
        if transaction_id not in self._manifests:
            with project_access(self._root, mode='read', index=self._index) as root, self._guarded():
                self._manifests[transaction_id] = load_manifest(root, transaction_id)
        return self._manifests[transaction_id]

    def _runs(self, entry):
        """Fully checked manifests of every attempt, newest first."""
        missing = [run['transactionId'] for run in entry['runs'] if run['transactionId'] not in self._manifests]
        if missing:
            with project_access(self._root, mode='read', index=self._index) as root, self._guarded():
                for transaction_id in missing:
                    self._manifests[transaction_id] = load_manifest(root, transaction_id)
        return [self._manifests[run['transactionId']] for run in entry['runs']]

    def _committed(self, change_id):
        """Checked snapshots, journal history copy and validation report of the committed attempt."""
        entry = self._entries[change_id]
        self._held(change_id)
        transaction_id = entry['committedTransactionId']
        if transaction_id is None:
            return None
        if change_id not in self._evidence:
            manifest = self._manifest(transaction_id)
            with self._guarded():
                snapshots, history, report = committed_evidence(manifest)
            self._evidence[change_id] = {'manifest': manifest, 'snapshots': snapshots, 'history': history,
                                         'report': report}
        return self._evidence[change_id]

    def _held(self, change_id):
        """With an evidence limit: this ChangeSet's journal data is in use; drop that of the ones used longest ago."""
        if self._evidence_limit is None:
            return
        self._recent.pop(change_id, None)
        self._recent[change_id] = True
        while len(self._recent) > self._evidence_limit:
            oldest = next(iter(self._recent))
            del self._recent[oldest]
            self._evidence.pop(oldest, None)
            for run in self._entries[oldest]['runs']:
                self._manifests.pop(run['transactionId'], None)

    def verify(self):
        """Load and check every attempt and every committed journal now (erasure uses this)."""
        for change_id, entry in sorted(self._entries.items()):
            self._runs(entry)
            self._committed(change_id)
        return self

    def _load(self, root):
        changes, attempts = {}, {}
        for path, raw in read_snapshot(root).items():
            if not path.startswith('changes/'):
                continue
            change = decode_json(raw)
            validate_entity(change, 'changeset.schema.json')
            if change['id'] in changes:
                raise HistoryError('INVALID_HISTORY', f'duplicate ChangeSet ID: {change["id"]}')
            changes[change['id']] = (path, change)
        for transaction_id, indexed in sorted(transaction_index(root, write=self._index).items()):
            if indexed.get('partial') or 'requestHash' not in indexed:
                attempt = _attempt(transaction_id, self._manifest(transaction_id))
            else:
                attempt = {**indexed, 'transactionId': transaction_id}
            attempts.setdefault(attempt['changeSetId'], []).append(attempt)
        for change_id in sorted(changes.keys() | attempts.keys()):
            runs = sorted(attempts.get(change_id, []), key=lambda a: (_time(a['createdAt']), a['transactionId']), reverse=True)
            committed = [a for a in runs if a['status'] == 'committed']
            if len(committed) > 1:
                raise HistoryError('INVALID_HISTORY', f'multiple committed transactions for {change_id}')
            warnings = []
            current = changes.get(change_id)
            head = committed[0] if committed else None
            entry = {'runs': runs, 'committedTransactionId': head['transactionId'] if head else None,
                     'current': current[1] if current else None, 'record': None, 'source': None}
            self._entries[change_id] = entry
            if head:
                # The ChangeSet file is the record; the journal copy stands in only when the file is missing.
                if current:
                    record, source = current[1], 'changeset'
                else:
                    record, source = self._committed(change_id)['history'][1], 'journal'
                    warnings.append('ChangeSet file is missing; showing the committed journal copy')
                if read_optional(root, f'validations/{head["transactionId"]}.json') is None:
                    warnings.append('Validation file is missing; showing its committed journal snapshot')
            elif current:
                record, source = current[1], 'changeset'
            else:
                record, source = self._manifest(runs[0]['transactionId'])['request']['changeSet'], 'attempt'
            execution = 'committed' if head else 'rolled_back' if runs else 'not_recorded'
            if not head:
                warnings.append('No committed journal; actual before/after data is unavailable')
            if any(op['action'] == 'erased' for op in record['operations']):
                warnings.append('Selected Node payloads were permanently erased; whole-ChangeSet rollback is unavailable.')
            entry.update({
                'record': record, 'source': source, 'executionStatus': execution, 'warnings': warnings,
                'occurredAt': record.get('appliedAt', runs[0]['createdAt'] if runs else record['createdAt']),
                'committedAt': head['createdAt'] if head else None,
            })
            # Newest-first order: occurredAt (second-precise appliedAt), then the committed journal's createdAt
            # (journal order, sub-second), then the ChangeSet ID.
            entry['order'] = (_time(entry['occurredAt']), time_order(head['createdAt'] if head else None, change_id))

    def has_change_set(self, change_set_id):
        """Whether a ChangeSet file, attempt or committed journal with this ID exists."""
        return change_set_id in self._entries

    def committed_changes(self):
        """Every committed ChangeSet, newest first as `list_changes` orders them: [{changeSetId, occurredAt, committedAt,
        record}] with copies of the records. `committedAt` is the committed journal's createdAt (microseconds, taken
        under the write gate: the order Core committed it in). Reads no journal beyond what loading the history read."""
        entries = sorted(((change_id, entry) for change_id, entry in self._entries.items()
                          if entry['executionStatus'] == 'committed'),
                         key=lambda pair: pair[1]['order'], reverse=True)
        return [{'changeSetId': change_id, 'occurredAt': entry['occurredAt'], 'committedAt': entry['committedAt'],
                 'record': deepcopy(entry['record'])} for change_id, entry in entries]

    def committed_request(self, change_set_id):
        """A copy of the request (prepared_apply) the committed transaction of this ChangeSet applied, or None."""
        entry = self._get(change_set_id)
        evidence = self._committed(change_set_id)
        return deepcopy(evidence['manifest']['request']) if evidence else None

    def node_sides(self, change_set_id, node_ids):
        """{Node ID: (before, after)} of the Nodes of `node_ids` that the committed journal of this ChangeSet wrote (a
        side is None where the Node file was absent); a permanently erased or repaired file is left out, and so is
        every Node of a ChangeSet without a committed journal."""
        evidence = self._committed(change_set_id)
        if evidence is None:
            return {}
        repaired = {op['targetId'] for op in self._entries[change_set_id]['record']['operations']
                    if op['entity'] == 'node' and op['action'] == 'repair'}
        return {target: (deepcopy(item['before']), deepcopy(item['after']))
                for (kind, target), item in evidence['snapshots'].items()
                if kind == 'node' and target in node_ids and target not in repaired and 'erased' not in item}

    def _review(self, change_id, record):
        """The derived deferred-review state of a record applied under approval.deferReview (change_review), or None."""
        from .change_review import is_deferred, reverted_ids, review_state  # late: it imports this module's peers
        if not is_deferred(record):
            return None
        if self._reverted is None:
            self._reverted = reverted_ids({change_id: entry['record'] for change_id, entry in self._entries.items()
                                           if entry['executionStatus'] == 'committed'})
        with project_access(self._root, mode='read', index=self._index) as root, self._guarded():
            return review_state(root, record, self._reverted)

    def _get(self, change_set_id):
        if change_set_id not in self._entries:
            raise HistoryError('UNKNOWN_CHANGESET', f'unknown ChangeSet: {change_set_id}')
        return self._entries[change_set_id]

    def committed_snapshot(self, change_set_id):
        """Return checked model snapshots for deterministic compensating plans.

        Callers receive data, never permission to restore files directly. A new
        mutation must use current preconditions and the normal Apply transaction.
        """
        entry = self._get(change_set_id)
        evidence = self._committed(change_set_id)
        if evidence is None:
            raise HistoryError('HISTORY_UNAVAILABLE', 'a committed transaction is required')
        return deepcopy({
            'changeSet': entry['record'],
            'transactionId': entry['committedTransactionId'],
            'files': [{'entity': kind, 'targetId': target, **item}
                      for (kind, target), item in sorted(evidence['snapshots'].items())],
        })

    def _matches(self, change_id, entry, entity, target_id):
        targets = self._relevance(change_id, entry).get(entity, {})
        if target_id is not None:
            return list(targets.get(target_id, ()))
        return sorted({role for roles in targets.values() for role in roles})

    def _relevance(self, change_id, entry):
        """{entity: {target id: sorted roles}} of everything the records and journals of one ChangeSet name.

        Computed once per ChangeSet: an entity filter then needs each journal once, not once per call.
        """
        if change_id in self._roles:
            return self._roles[change_id]
        found = {}

        def match(kind, target, role):
            # A filter names an entity type and a target as strings. A target that is no string can only
            # count for a filter without a target, so it is kept under None.
            if isinstance(kind, str):
                found.setdefault(kind, {}).setdefault(target if isinstance(target, str) else None, set()).add(role)

        manifests = self._runs(entry)
        evidence = self._committed(change_id)
        snapshots = evidence['snapshots'] if evidence else {}
        records = [entry['record'], *(m['request']['changeSet'] for m in manifests)]
        for index, record in enumerate(records):
            prefix = 'attempt_' if index or entry['source'] == 'attempt' else ''
            trigger = record['trigger']
            if record.get('restructuring'):
                from .restructuring import restructuring_node_ids
                for nid in restructuring_node_ids(record['restructuring']):
                    match('node', nid, prefix + 'restructuring_context')
            match(trigger['entity'], trigger['targetId'], prefix + 'trigger')
            for op in record['operations']:
                match(op['entity'], op['targetId'], prefix + 'operation')
            for impact in record['impacts']:
                match('node', impact['nodeId'], prefix + 'impact')
            for edge_id in all_edge_ids(record):
                match('edge', edge_id, prefix + 'impact_reference')
        for manifest in manifests:
            prefix = '' if manifest['status'] == 'committed' else 'attempt_'
            # A discard names its file by stem; the record whose copy it removed is the id it held.
            for summary in manifest['request'].get('repairs', []):
                if summary['source'] == 'discard' and 'recordId' in summary:
                    match(summary['entity'], summary['recordId'], prefix + 'operation')
            for nid in manifest['request']['approvalRequirement']['nodeIds']:
                match('node', nid, prefix + 'approval_scope')
            for impact in manifest['request']['impacts']:
                match('node', impact['nodeId'], prefix + 'impact')
            for edge_id in all_edge_ids(manifest['request']):
                match('edge', edge_id, prefix + 'impact_reference')
        # Only recorded snapshots/data establish old endpoints and View membership. The broken
        # record a repair replaced is not evidence of either.
        repaired = {(op['entity'], op['targetId']) for op in entry['record']['operations'] if op['action'] == 'repair'}
        values = []
        for key, item in snapshots.items():
            sides = (item['after'],) if key in repaired else (item['before'], item['after'])
            values += [(key[0], value, '') for value in sides if value is not None]
        values += [(op['entity'], op['data'], 'attempt_' if index or entry['source'] == 'attempt' else '')
                   for index, r in enumerate(records) for op in r['operations'] if 'data' in op]
        for kind, value, prefix in values:
            if kind == 'edge':
                for side in ('from', 'to'):
                    if side in value:
                        match('node', value[side], prefix + 'edge_endpoint')
            elif kind == 'view':
                for section in value.get('sections', []):
                    for nid in section.get('nodeIds', []):
                        match('node', nid, prefix + 'view_reference')
            elif kind == 'artifact':
                for binding in value.get('bindings', []):
                    match('node', binding['nodeId'], prefix + 'artifact_binding')
            elif kind == 'trash':
                match('node', value['node']['id'], prefix + 'trash_entry')
        shared = {}  # most targets have the same few roles: one tuple each, not one set per target
        self._roles[change_id] = {
            kind: {target: shared.setdefault(tuple(sorted(roles)), tuple(sorted(roles))) for target, roles in targets.items()}
            for kind, targets in found.items()}
        return self._roles[change_id]

    def list_changes(self, *, node_id=None, entity=None, target_id=None, limit=20, offset=0, summary=False, ref=None):
        """Recorded ChangeSets, newest first. `summary` replaces each item's operation list and impact
        Node IDs with counts (operationCount, operationCounts by entity.action, impactCount). `ref` keeps the
        ChangeSets whose externalRefs hold exactly that string; every item carries its externalRefs ([] when none)."""
        entity, target_id = _filter(entity, target_id, node_id)
        if ref is not None and (not isinstance(ref, str) or not ref):
            raise HistoryError('INVALID_QUERY', 'a ref filter must be a nonempty string')
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            raise HistoryError('INVALID_QUERY', 'limit must be 1..100 and offset a nonnegative integer')
        entries = sorted(self._entries.items(), key=lambda pair: pair[1]['order'], reverse=True)
        items = []
        for change_id, entry in entries:
            record = entry['record']
            if ref is not None and ref not in (record.get('externalRefs') or ()):
                continue
            matches = self._matches(change_id, entry, entity, target_id) if entity else []
            if entity and not matches:
                continue
            item = {key: record[key] for key in ('status', 'createdAt', 'trigger', 'approval', 'validation')}
            item.update(changeSetId=change_id, source=entry['source'], executionStatus=entry['executionStatus'],
                        occurredAt=entry['occurredAt'],
                        snapshotsAvailable=entry['committedTransactionId'] is not None,
                        operations=[{key: op[key] for key in ('id', 'entity', 'action', 'targetId')}
                                    for op in record['operations']],
                        impactNodeIds=sorted({impact['nodeId'] for impact in record['impacts']}),
                        transactions=[_attempt_summary(a) for a in entry['runs']],
                        externalRefs=list(record.get('externalRefs') or ()))
            for key in ('appliedAt', 'gitCommits'):
                if key in record:
                    item[key] = record[key]
            if record.get('erasedNodeIds'):
                item.update(erasedNodeIds=record['erasedNodeIds'],
                            rollbackAvailable=not any(op['action'] == 'erased' for op in record['operations']))
            review = self._review(change_id, record) if entry['executionStatus'] == 'committed' else None
            if review is not None:
                item['review'] = review
            if entity:
                item['matches'] = matches
            if summary:
                item = summarize_operations(item, 'operations')
                item['impactCount'] = len(item.pop('impactNodeIds'))
            items.append(item)
        return deepcopy({'items': items[offset:offset + limit], 'total': len(items),
                         'offset': offset, 'limit': limit, 'hasMore': offset + limit < len(items)})

    def trace(self, change_set_id, route=None, summary=False):
        """Recorded reasons, approvals and impact evidence of one ChangeSet.

        `summary` replaces the operation list of the ChangeSet and of every transaction's request
        copy with operationCount/operationCounts; reasons, approvals, validation and impact
        evidence stay whole (`diff --summary` names the changed files).

        A record with impactHops keeps one hop table: each item's edgeEvidence covers its own hops and
        impactHopEvidence covers every hop. `route` (a candidate Node ID) adds that candidate's
        whole route, the closure over the hops.
        """
        entry = self._get(change_set_id)
        record = entry['record']
        manifests = self._runs(entry)
        evidence = self._committed(change_set_id)
        manifest = evidence['manifest'] if evidence else None
        snapshots = evidence['snapshots'] if evidence else {}

        def edge_evidence(edge_id, **extra):
            item = snapshots.get(('edge', edge_id))
            edge = {**extra, 'edgeId': edge_id, 'snapshotAvailable': item is not None}
            if item:
                edge.update(before=item['before'], after=item['after'])
            else:
                edge['reason'] = 'No Edge version recorded in this committed transaction'
            return edge

        hops = record.get('impactHops', [])
        index = hop_index(hops)
        impacts = []
        for impact in record['impacts']:
            if 'viaEdgeIds' in impact:
                own = impact['viaEdgeIds']
            else:
                own = sorted({edge_id for edge_id, _ in index.get(impact['nodeId'], ())})
            impacts.append({**impact, 'edgeEvidence': [edge_evidence(edge_id) for edge_id in own]})
        extra = {}
        if hops:
            extra['impactHopEvidence'] = [edge_evidence(hop['edgeId'], nodeId=hop['nodeId'], toNodeId=hop['toNodeId'])
                                          for hop in hops]
        if route is not None:
            item = next((i for i in record['impacts'] if i['nodeId'] == route), None)
            if item is None:
                raise HistoryError('NOT_IMPACT_CANDIDATE', f'{route} is not a recorded impact candidate of {change_set_id}')
            explicit = 'viaEdgeIds' in item
            extra['route'] = {'nodeId': route, 'source': 'viaEdgeIds' if explicit else 'impactHops',
                              'hops': [] if explicit else route_hops(hops, route, index),
                              'edgeIds': edge_ids(record, route, index)}
        links = []
        if record.get('reverts'):
            links.append({'type': 'reverts', 'from': change_set_id, 'to': record['reverts'],
                          'targetAvailable': record['reverts'] in self._entries})
        for other_id, other in sorted(self._entries.items()):
            if other['record'].get('reverts') == change_set_id:
                links.append({'type': 'reverts', 'from': other_id, 'to': change_set_id, 'targetAvailable': True})
        result = deepcopy({
            'changeSet': record, 'source': entry['source'], 'executionStatus': entry['executionStatus'],
            'transactions': [{**_attempt_summary(a), 'changeSet': m['request']['changeSet'],
                              'approvalRequirement': m['request']['approvalRequirement'],
                              'approval': m['approval'], 'preparedImpacts': m['request']['impacts'],
                              'lifecycleChanges': m['request'].get('lifecycleChanges', []),
                              **({'repairs': m['request']['repairs']} if 'repairs' in m['request'] else {}),
                              'warnings': m['request']['warnings']}
                             for a, m in zip(entry['runs'], manifests)],
            'approvalRequirement': manifest['request']['approvalRequirement'] if manifest else None,
            'lifecycleChanges': manifest['request'].get('lifecycleChanges', []) if manifest else None,
            'validationReport': evidence['report'][1] if evidence else None, 'impactEvidence': impacts,
            'operationLinks': [{'from': op['causedByOperationId'], 'to': op['id']}
                               for op in record['operations'] if 'causedByOperationId' in op],
            'relatedChangeSets': links, 'snapshotsAvailable': manifest is not None, **extra,
            'erasedNodeIds': record.get('erasedNodeIds', []),
            # A repair is never rolled back (rollback.rollback_operations refuses it), like erased payloads.
            'rollbackAvailable': manifest is not None and not any(op['action'] in ('erased', 'repair')
                                                                  for op in record['operations']),
            'warnings': entry['warnings'],
        })
        review = self._review(change_set_id, record) if entry['executionStatus'] == 'committed' else None
        if review is not None:
            result['review'] = review
        if summary:
            result['changeSet'] = summarize_operations(result['changeSet'], 'operations')
            for transaction in result['transactions']:
                transaction['changeSet'] = summarize_operations(transaction['changeSet'], 'operations')
        return result

    def diff(self, change_set_id, *, entity=None, target_id=None, summary=False):
        """Committed before/after per operation. `summary` keeps per file its IDs, action, revisions,
        changeCount and changedPaths (the JSON Pointers that changed) without values, paths or hashes,
        and adds fileCount/fileCounts (entity.action -> count)."""
        entity, target_id = _filter(entity, target_id)
        entry = self._get(change_set_id)
        evidence = self._committed(change_set_id)
        result = {'changeSetId': change_set_id, 'available': evidence is not None, 'files': []}
        if evidence is None:
            result['reason'] = 'No committed journal; recorded patches are intent, not an actual before/after diff'
            return result
        result['transactionId'] = entry['committedTransactionId']
        # A discard names its file by stem; like relevance_roles, it also belongs to the id the copy held.
        held = {(r['entity'], r['targetId']): r['recordId'] for r in evidence['manifest']['request'].get('repairs', [])
                if r['source'] == 'discard' and 'recordId' in r}
        for op in entry['record']['operations']:
            if entity is not None and (op['entity'] != entity or target_id is not None and
                                       target_id not in (op['targetId'], held.get((op['entity'], op['targetId'])))):
                continue
            item = evidence['snapshots'][(op['entity'], op['targetId'])]
            if item.get('erased'):
                result['files'].append({'operationId': op['id'], 'entity': op['entity'], 'targetId': op['targetId'],
                                        'action': 'erased', 'available': False, 'reason': 'permanently_deleted'})
                continue
            before, after = item['before'], item['after']
            if op['action'] == 'repair' and op['source'] == 'discard':
                # A duplicate-id copy removed: the whole file, no field walk.
                changes = [{'path': '', 'kind': 'removed', 'beforeExists': True, 'afterExists': False,
                            'before': deepcopy(before)}]
            elif op['action'] == 'repair':
                # The replaced record may be opaque or broken: one whole-document change, no field walk.
                changes = [{'path': '', 'kind': 'added' if before is None else 'changed', 'beforeExists': before is not None,
                            'afterExists': True, **({'before': deepcopy(before)} if before is not None else {}),
                            'after': deepcopy(after)}]
            else:
                changes = _field_changes(before, after, before_exists=before is not None, after_exists=after is not None)
            revision = before.get('revision') if isinstance(before, dict) and not item.get('beforeOpaque') else None
            result['files'].append({
                'operationId': op['id'], 'entity': op['entity'], 'targetId': op['targetId'], 'action': op['action'],
                'path': item['path'], 'beforeHash': item['beforeHash'], 'afterHash': item['afterHash'],
                'beforeRevision': revision if type(revision) is int else None,
                'afterRevision': after.get('revision') if after is not None else None,
                'changes': changes,
                **({'recordId': held[(op['entity'], op['targetId'])]}
                   if (op['entity'], op['targetId']) in held else {}),
            })
        result['files'].sort(key=lambda item: (item['entity'], item['targetId']))
        if summary:
            counts = {}
            for item in result['files']:
                name = f"{item['entity']}.{item['action']}"
                counts[name] = counts.get(name, 0) + 1
                for key in ('path', 'beforeHash', 'afterHash'):
                    item.pop(key, None)
                changes = item.pop('changes', None)
                if changes is not None:
                    item.update(changeCount=len(changes), changedPaths=[change['path'] for change in changes])
            result.update(fileCount=len(result['files']), fileCounts=dict(sorted(counts.items())))
        return deepcopy(result)
