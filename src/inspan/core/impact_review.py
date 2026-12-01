"""Append-only impact dispositions and attributed validation reports.

These records do not approve, edit, or verify a design. Current dependency context
is bound explicitly; historical candidates never come from today's graph. A candidate's
reviews are read in record_order's order (recordedAt, then record id).
"""
from copy import deepcopy
import re
import uuid

from .apply_engine import check_documents
from .artifact_model import referenced_nodes as artifact_nodes
from .artifact_observation import ArtifactObservationError, observation_records, observation_status
from .resources import SCHEMA_VERSION, bundled_validator, schema_messages
from .content_validation import ContentValidator
from .file_fingerprint import FingerprintError
from .history import HistoryQuery
from .impact_paths import edge_ids, hop_index
from .model_store import (atomic_write, decode_json, document_hash, encode_json, project_access, read_snapshot, safe_path,
                          time_order)
from .record_order import ordered, recorded_at


class ImpactReviewError(ValueError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details  # STALE_OBSERVATION: blocking, autoBaseline (_current_observations)

    def as_dict(self):
        return {'code': self.code, 'message': str(self), **self.details}


def _validate(value, part):
    messages = schema_messages(bundled_validator('impact-review.schema.json', part), value)
    if messages:
        raise ImpactReviewError('INVALID_REVIEW', '; '.join(messages))


def _source(history, change_id):
    source = history.committed_snapshot(change_id)
    candidates = {item['nodeId']: item for item in source['changeSet']['impacts']}
    if len(candidates) != len(source['changeSet']['impacts']):
        raise ImpactReviewError('INVALID_REVIEW', 'duplicate recorded impact candidate')
    return source, candidates


def _candidate(candidates, node_id):
    if node_id not in candidates:
        raise ImpactReviewError('NOT_IMPACT_CANDIDATE', 'Node is not a recorded candidate of this committed change')
    return candidates[node_id]


def _entry(kind, target, value):
    return {'entity': kind, 'targetId': target,
            'revision': value['revision'] if value is not None else None,
            'hash': document_hash(value) if value is not None else None}


class _ModelIndex:
    """What every ChangeSet's candidates share of one checked model: the confirmed, non-related_to Edges by
    their `from`, and one ContentValidator."""

    def __init__(self, query):
        self.outgoing = {}
        for edge in query.edges.values():
            if edge['status'] == 'confirmed' and edge['type'] != 'related_to':
                self.outgoing.setdefault(edge['from'], []).append(edge)
        self.validator = ContentValidator(query.config)


class _Shared:
    """What every candidate of one ChangeSet shares under one read of the model: the confirmed outgoing
    dependencies, the hop table, the closure of the initiating edits, and each entry's document hash and
    content contract. Built once per call that reviews many candidates (candidate_reviews, get_impact_reviews)."""

    def __init__(self, query, source, model=None):
        """`model` is a `_ModelIndex` of the same `query` when one is shared across ChangeSets (ReviewStatus)."""
        self.query = query
        model = model if model is not None else _ModelIndex(query)
        self.outgoing = model.outgoing
        self.index = hop_index(source['changeSet'].get('impactHops'))
        self.validator = model.validator
        self.entries, self.by_node = {}, None
        nodes, edges, self.other = set(), set(), set()
        for item in source['files']:
            kind, target = item['entity'], item['targetId']
            if kind == 'node':
                nodes.add(target)
            elif kind == 'edge':
                edges.add(target)
            elif kind == 'artifact':
                self.other.add((kind, target))
                artifact = query.artifacts.get(target)
                if artifact:
                    nodes.update(artifact_nodes(artifact))
            elif kind == 'trash':
                continue  # Paired Node operations already describe the live design change.
            else:
                self.other.add((kind, target))
        self.nodes, self.edges = self.closure(nodes, edges, set())

    def closure(self, nodes, edges, known):
        """(nodes, edges): `nodes` and `edges` with their CURRENT endpoints and confirmed dependencies, except
        what is already below a Node in `known` (a closure computed before)."""
        nodes, edges = set(nodes), set(edges)
        # These are CURRENT Edge versions, not a reconstruction of old viaEdge paths.
        for edge_id in list(edges):
            edge = self.query.edges.get(edge_id)
            if edge:
                nodes.update((edge['from'], edge['to']))
        queue, visited = [n for n in nodes if n not in known], set(known)
        while queue:
            node_id = queue.pop()
            if node_id in visited:
                continue
            visited.add(node_id)
            for edge in self.outgoing.get(node_id, []):
                edges.add(edge['id'])
                nodes.add(edge['to'])
                queue.append(edge['to'])
        return nodes, edges

    def entry(self, kind, target):
        key = (kind, target)
        if key not in self.entries:
            query = self.query
            table = {'node': query.nodes, 'edge': query.edges, 'artifact': query.artifacts, 'trash': query.trash}
            value = query.config if kind == 'config' else table.get(kind, query.views).get(target)
            item = _entry(kind, target, value)
            if kind == 'node' and value is not None:
                item['contentValidation'] = self.validator.contract(value)
            self.entries[key] = item
        return self.entries[key]

    def artifacts_of(self, node_ids):
        """Artifacts bound to any of `node_ids`, by ID."""
        if self.by_node is None:
            self.by_node = {}
            for artifact in self.query.artifacts.values():
                for node_id in artifact_nodes(artifact):
                    self.by_node.setdefault(node_id, set()).add(artifact['id'])
        found = set()
        for node_id in node_ids:
            found |= self.by_node.get(node_id, set())
        return sorted(found)


def _context(query, source, candidate, shared=None):
    """Bind initiating edits and the candidate's current dependency context.

    Traversing outgoing dependencies detects newly added/repointed connections
    even when the Node revision is unchanged. Historical endpoints remain in the
    source journal; detached old dependencies are not kept as live obligations.
    """
    shared = shared if shared is not None else _Shared(query, source)
    # A record with impactHops gives the closure over its hops as the route; an item with
    # viaEdgeIds keeps exactly that list.
    own = set(edge_ids(source['changeSet'], candidate['nodeId'], shared.index))
    nodes, edges = shared.closure({candidate['nodeId']}, own, shared.nodes)
    nodes |= shared.nodes
    edges |= shared.edges
    result = [shared.entry('node', nid) for nid in nodes]
    result += [shared.entry('edge', eid) for eid in edges]
    result += [shared.entry(kind, target) for kind, target in shared.other]
    return sorted(result, key=lambda item: (item['entity'], item['targetId']))


def _basis(source, node_id, context):
    node = next(item for item in context if item['entity'] == 'node' and item['targetId'] == node_id)
    return {'sourceTransactionId': source['transactionId'], 'contextHash': document_hash(context),
            'nodeRevision': node['revision'], 'nodeHash': node['hash']}


def _records(root, change_id, node_id):
    for relative in ('reviews', f'reviews/{change_id}'):
        parent = safe_path(root, relative)
        if parent.exists() and not parent.is_dir():
            raise ImpactReviewError('INVALID_REVIEW', 'review history must be a directory')
    folder = safe_path(root, f'reviews/{change_id}/{node_id}')
    if not folder.exists():
        return []
    if not folder.is_dir():
        raise ImpactReviewError('INVALID_REVIEW', 'review history must be a directory')
    records = []
    for path in sorted(folder.glob('*.json')):
        record = decode_json(safe_path(root, path.relative_to(root)).read_bytes())
        _validate(record, 'record')
        request = record['request']
        if path.name != record['id'] + '.json' or request['changeSetId'] != change_id or request['nodeId'] != node_id:
            raise ImpactReviewError('INVALID_REVIEW', f'review record does not match its file: {path.name}')
        records.append(record)
    return ordered(records)


def review_chain(root, change_id, node_id):
    """The review records of one candidate (`reviews/<chg>/<node>/`), oldest first; the AI decision feed reads them."""
    return _records(root, change_id, node_id)


def _follow_ups(history, change_id, ids, context):
    relevant = {(item['entity'], item['targetId']) for item in context
                if item['entity'] in ('node', 'edge', 'artifact')}
    proofs = []
    nodes = {target for kind, target in relevant if kind == 'node'}
    for follow_id in ids:
        if follow_id == change_id:
            raise ImpactReviewError('INVALID_FOLLOW_UP', 'the initiating change is not its own follow-up')
        evidence = history.committed_snapshot(follow_id)
        targets = []
        for item in evidence['files']:
            linked = (item['entity'], item['targetId']) in relevant
            if item['entity'] == 'edge':
                # A repaired Edge's before may be an opaque marker or a broken record without endpoints.
                linked |= any(isinstance(value, dict) and
                              nodes.intersection(v for v in (value.get('from'), value.get('to')) if isinstance(v, str))
                              for value in (item['before'], item['after']))
            elif item['entity'] == 'artifact':
                linked |= any(value is not None and nodes.intersection(artifact_nodes(value))
                              for value in (item['before'], item['after']))
            if linked:
                targets.append(_entry(item['entity'], item['targetId'], item['after']))
        if not targets:
            raise ImpactReviewError('INVALID_FOLLOW_UP', 'follow-up has no recorded Node/Edge/Artifact operation in this context')
        proofs.append({'changeSetId': follow_id, 'transactionId': evidence['transactionId'], 'targets': targets})
    return proofs


def _assessment(request):
    value = request['assessment']
    if value['disposition'] == 'addressed' and not value['followUpChangeSetIds']:
        raise ImpactReviewError('INVALID_REVIEW', 'addressed requires a committed follow-up change')
    if value['disposition'] == 'no_change' and request['basis']['nodeRevision'] is None:
        raise ImpactReviewError('INVALID_REVIEW', 'an absent Node cannot be reported unchanged')
    for scope in ('semantic', 'implementation'):
        report = value['validation'][scope]
        if report['status'] != 'unverified' and not report['evidence']:
            raise ImpactReviewError('INVALID_REVIEW', f'{scope} result requires evidence')


def _fresh_follow_ups(proofs, query):
    targets = {}
    for proof in proofs:
        for item in proof['targets']:
            targets.setdefault((item['entity'], item['targetId']), []).append(item)
    # Every related target must match a linked result. This permits a sequence of
    # follow-ups on one entity without letting another unchanged entity mask drift.
    for (kind, target), versions in targets.items():
        value = {'node': query.nodes, 'edge': query.edges, 'artifact': query.artifacts}[kind].get(target)
        if _entry(kind, target, value) not in versions:
            return False
    return True


def _artifact_scope(query, context, shared=None):
    nodes = {item['targetId'] for item in context if item['entity'] == 'node'}
    if shared is not None:
        return [{'artifactId': aid, 'revision': query.artifacts[aid]['revision'],
                 'hash': document_hash(query.artifacts[aid])} for aid in shared.artifacts_of(nodes)]
    return [{'artifactId': a['id'], 'revision': a['revision'], 'hash': document_hash(a)}
            for a in sorted(query.artifacts.values(), key=lambda a: a['id'])
            if nodes.intersection(artifact_nodes(a))]


def _observation(root, ref):
    """The stored observation an artifactEvidence entry names, or None."""
    return next((r for r in observation_records(root, ref['artifactId']) if r['id'] == ref['observationId']), None)


def _check_artifact_evidence(root, request):
    """A file-tracked request names one stored observation for every registered file of its prepared scope."""
    if 'artifactScope' not in request:
        return
    ids = [entry['artifactId'] for entry in request['artifactScope']]
    ref_ids = [entry['artifactId'] for entry in request['artifactEvidence']]
    if len(set(ids)) != len(ids) or len(set(ref_ids)) != len(ref_ids) or set(ids) != set(ref_ids):
        raise ImpactReviewError('INVALID_REVIEW', 'artifact evidence must cover every registered file in the prepared scope once')
    if any(_observation(root, ref) is None for ref in request['artifactEvidence']):
        raise ImpactReviewError('INVALID_REVIEW', 'referenced artifact observation is missing')


def _artifact_freshness(root, query, context, request, shared=None):
    if 'artifactScope' not in request:
        return 'untracked', []
    reasons = []
    if request['artifactScope'] != _artifact_scope(query, context, shared):
        reasons.append('artifact_scope_changed')
    for ref in request['artifactEvidence']:
        record = _observation(root, ref)
        state = 'observation_missing' if record is None else observation_status(root, query, ref['artifactId'], record)['state']
        if state != 'current':
            reasons.append(ref['artifactId'] + ':' + state)
    return ('stale' if reasons else 'current' if request['artifactScope'] else 'untracked'), reasons


def prepare_impact_review(project, change_set_id, node_id, *, track_artifacts=False):
    """Read-only baseline. Add an assessment, then record with the same baseline."""
    # Prepare writes nothing and the gate is released before record, which rechecks under the write gate.
    with project_access(project, mode='read') as root:
        history = HistoryQuery(root)
        source, candidates = _source(history, change_set_id)
        candidate = _candidate(candidates, node_id)
        query, _ = check_documents(read_snapshot(root))
        records = _records(root, change_set_id, node_id)
        context = _context(query, source, candidate)
        result = {'schemaVersion': SCHEMA_VERSION, 'changeSetId': change_set_id, 'nodeId': node_id,
                  'basis': _basis(source, node_id, context),
                  'expectedPreviousRecordId': records[-1]['id'] if records else None}
        if track_artifacts:
            result.update(artifactScope=_artifact_scope(query, context), artifactEvidence=[])
        _validate(result, 'prepared')
        return result


def record_impact_review(project, request):
    """Append one attributed report; never modify a model, approval, or Apply log."""
    request = deepcopy(request)
    _validate(request, 'request')
    _assessment(request)
    with project_access(project) as root:
        history = HistoryQuery(root)
        source, candidates = _source(history, request['changeSetId'])
        candidate = _candidate(candidates, request['nodeId'])
        records = _records(root, request['changeSetId'], request['nodeId'])
        request_hash = document_hash(request)
        for record in records:
            if record['requestHash'] == request_hash:
                return {'status': 'already_recorded', 'record': deepcopy(record)}
        previous = records[-1]['id'] if records else None
        if request['expectedPreviousRecordId'] != previous:
            raise ImpactReviewError('REVIEW_CONFLICT', 'another review was recorded; inspect it and prepare again')
        query, _ = check_documents(read_snapshot(root))
        context = _context(query, source, candidate)
        if request['basis'] != _basis(source, request['nodeId'], context):
            raise ImpactReviewError('STALE_REVIEW', 'Node or dependency context changed; review and prepare again')
        proofs = _follow_ups(history, request['changeSetId'], request['assessment']['followUpChangeSetIds'], context)
        if not _fresh_follow_ups(proofs, query):
            raise ImpactReviewError('STALE_FOLLOW_UP', 'a linked target differs from all reported results')
        _check_artifact_evidence(root, request)
        freshness, _ = _artifact_freshness(root, query, context, request)
        if freshness == 'stale':
            raise ImpactReviewError('STALE_REVIEW', 'registered file scope, design or observed bytes changed')
        record = {'schemaVersion': SCHEMA_VERSION, 'id': 'ir_' + uuid.uuid4().hex, 'recordedAt': recorded_at(records),
                  'request': request, 'requestHash': request_hash, 'context': context, 'followUps': proofs}
        _validate(record, 'record')
        atomic_write(safe_path(root, f'reviews/{request["changeSetId"]}/{request["nodeId"]}/{record["id"]}.json'),
                     encode_json(record))
        return {'status': 'recorded', 'record': deepcopy(record)}


ACCEPTED_DISPOSITIONS = ('no_change', 'addressed')


def _review_item(root, query, source, change_set_id, node_id, candidate, erased_scopes, shared=None):
    """One candidate's review state as get_impact_reviews lists it."""
    records = _records(root, change_set_id, node_id)
    context = _context(query, source, candidate, shared)
    basis = _basis(source, node_id, context)
    latest = records[-1] if records else None
    reasons = []
    if latest:
        if latest['request']['basis'] != basis:
            reasons.append('design_context_changed')
        if not _fresh_follow_ups(latest['followUps'], query):
            reasons.append('follow_up_result_changed')
    state = ('stale' if reasons else 'current') if latest else 'unreviewed'
    if latest is None and (change_set_id, node_id) in erased_scopes:
        state = 'erased_evidence'
        reasons.append('permanent_erasure_removed_source_evidence')
    freshness, file_reasons = 'untracked', []
    if latest and 'artifactScope' in latest['request']:
        freshness, file_reasons = _artifact_freshness(root, query, context, latest['request'], shared)
        if state == 'stale':
            freshness = 'stale'
            file_reasons += reasons
    validation = {}
    for scope in ('semantic', 'implementation'):
        status = latest['request']['assessment']['validation'][scope]['status'] if latest else 'unverified'
        validation[scope] = 'reported_' + status if state == 'current' and status != 'unverified' else 'unverified'
        if scope == 'implementation' and latest and 'artifactScope' in latest['request'] and freshness != 'current':
            validation[scope] = 'unverified'
    return {'nodeId': node_id, 'candidate': candidate, 'basis': basis, 'context': context,
            'nodeExists': node_id in query.nodes, 'state': state, 'staleReasons': reasons,
            'validation': validation,
            'implementationFreshness': freshness, 'implementationStaleReasons': file_reasons,
            'disposition': latest['request']['assessment']['disposition'] if latest else None,
            'latestRecord': latest, 'records': records}


DISPOSITIONS = ('change_required', 'review_required', 'information_required', 'no_change', 'addressed')
VALIDATION_STATES = ('unverified', 'passed', 'failed')


def _current_observations(root, query, scope, source=None):
    """artifactEvidence naming each scoped file's latest observation; STALE_OBSERVATION when one is not current.
    The error splits those files: `blocking` ({artifactId, path, state}: bytes changed, missing, an unobserved file
    of this change) must be recorded; `autoBaseline` lists the ones a no_change review of the same scope observes
    itself once nothing blocks (_baseline_plan, the very rule _unchanged_baselines applies). `source`, the committed
    snapshot of the ChangeSet, is given for a no_change review only: for another disposition every file blocks."""
    evidence, stale = [], []
    for entry in scope:
        records = observation_records(root, entry['artifactId'])
        latest = records[-1] if records else None
        state = observation_status(root, query, entry['artifactId'], latest)['state']
        if state == 'current':
            evidence.append({'artifactId': entry['artifactId'], 'observationId': latest['id']})
        else:
            stale.append((entry['artifactId'], state))
    if stale:
        auto = set() if source is None else {a['id'] for a, _, _ in _baseline_plan(root, query, source, scope)[0]}

        def described(artifact_id, state):
            artifact = query.artifacts.get(artifact_id)
            return {'artifactId': artifact_id, 'path': artifact['path'] if artifact else None, 'state': state}
        blocking = [described(aid, state) for aid, state in stale if aid not in auto]
        baseline = [described(aid, state) for aid, state in stale if aid in auto]
        if not blocking:  # nothing blocked, yet a file is not current (it changed meanwhile): all must be recorded
            blocking, baseline = blocking + baseline, []
        message = ('no current observation for ' + ', '.join(f"{item['artifactId']} ({item['state']})"
                                                              for item in blocking) +
                   ' (bytes changed since the latest observation, the file is missing, or it is an unobserved file '
                   'of this change); review it, record one (inspan artifact-observation record <id>) and retry')
        if baseline:
            message += (f"; {len(baseline)} other file{'s' if len(baseline) != 1 else ''} whose bytes did not move "
                        'with this change (autoBaseline: ' + ', '.join(item['artifactId'] for item in baseline) +
                        ') this no_change review observes itself once those are current')
        raise ImpactReviewError('STALE_OBSERVATION', message, blocking=blocking, autoBaseline=baseline)
    return evidence


# The `designChange.reason` assess_impact records on a scoped file whose bytes did not change while its design context
# did, when the assessment is no_change: the review is the statement of what was inspected.
NO_CHANGE_REASON = 'impact review {key} (no_change) of {change}: {reason}'


def _baseline_plan(root, query, source, scope):
    """([(artifact, records, state)] a no_change review may observe, [artifact IDs] that block it): the rule of
    _unchanged_baselines, read only, so the STALE_OBSERVATION error names the same files a retry would observe."""
    own_nodes = {item['targetId'] for item in source['files'] if item['entity'] == 'node'}
    own_files = {item['targetId'] for item in source['files'] if item['entity'] == 'artifact'}
    planned, blocking = [], []
    for entry in scope:
        artifact = query.artifacts.get(entry['artifactId'])
        if artifact is None:
            blocking.append(entry['artifactId'])
            continue
        records = observation_records(root, artifact['id'])
        state = observation_status(root, query, artifact['id'], records[-1] if records else None)
        if state['state'] == 'current':
            continue
        if state['state'] == 'unobserved':
            if artifact['id'] in own_files or own_nodes & set(artifact_nodes(artifact)):
                blocking.append(artifact['id'])
                continue
        elif state['state'] != 'changed' or 'file_changed' in state['staleReasons']:
            blocking.append(artifact['id'])
            continue
        planned.append((artifact, records, state['state']))
    return planned, blocking


def _unchanged_baselines(root, query, source, scope, change_set_id, node_id, reason):
    """Observe, for a no_change review, the scoped files that have no current observation while their bytes did not
    change: a file never observed that this ChangeSet neither registered nor bound to a Node it changed (nothing
    shows its bytes moved with this change), and a file whose bytes are its latest observation's while its design
    context or registration changed (NO_CHANGE_REASON when the design changed). A file whose bytes differ from its
    latest observation, a missing or unreadable one, and an unobserved file of this change are left to
    _current_observations, which refuses them (STALE_OBSERVATION); while one is in scope nothing is observed, so a
    refused review leaves no observation citing it. Returns [{artifactId, path, state}]."""
    from .artifact_observation import observe_unchanged
    node = query.nodes.get(node_id)
    why = NO_CHANGE_REASON.format(key=node['key'] if node else node_id, change=change_set_id, reason=reason)
    planned, blocking = _baseline_plan(root, query, source, scope)
    if blocking:
        return []  # refused below: nothing is observed for a review that is not recorded
    observed = []
    for artifact, records, state in planned:
        observe_unchanged(root, query, artifact, records, why)
        observed.append({'artifactId': artifact['id'], 'path': artifact['path'], 'state': state})
    return observed


def assess_impact(project, change_set_id, node_id, assessment, *, track_artifacts=False):
    """prepare + assessment + record in one write gate: `impact-review record` given flags instead of a file.

    The request is exactly what prepare_impact_review returns with `assessment` added, so record_impact_review
    applies the same checks and writes the same record. With `track_artifacts` the prepared file scope is bound
    and each file's latest observation becomes its artifactEvidence; a file without a current observation is
    STALE_OBSERVATION. A `no_change` assessment first observes the scoped files whose bytes did not change
    (_unchanged_baselines; listed in the result's `observed`): nothing there moved that the reviewer could have
    missed, and the review's evidence then names those bytes. Running the same assessment again against an
    unchanged basis returns the latest record as already_recorded instead of appending a copy.
    """
    with project_access(project) as root:
        request = prepare_impact_review(root, change_set_id, node_id, track_artifacts=track_artifacts)
        request['assessment'] = deepcopy(assessment)
        observed = []
        if track_artifacts:
            query, _ = check_documents(read_snapshot(root))
            source = None
            if assessment.get('disposition') == 'no_change':
                _validate(request, 'request')  # a malformed assessment observes nothing
                _assessment(request)
                source = HistoryQuery(root).committed_snapshot(change_set_id)
                observed = _unchanged_baselines(root, query, source, request['artifactScope'], change_set_id,
                                                node_id, assessment['reason'])
            # Only a no_change review observes unchanged files itself: for another disposition every file blocks.
            request['artifactEvidence'] = _current_observations(root, query, request['artifactScope'], source)
        previous = request['expectedPreviousRecordId']
        if previous is not None:
            latest = _records(root, change_set_id, node_id)[-1]
            if latest['request'] == {**request, 'expectedPreviousRecordId': latest['request']['expectedPreviousRecordId']}:
                return {'status': 'already_recorded', 'record': deepcopy(latest),
                        **({'observed': observed} if observed else {})}
        result = record_impact_review(root, request)
        return {**result, **({'observed': observed} if observed else {})}


def get_impact_reviews(project, change_set_id):
    """Current design freshness plus original, attributed reports; no global pass."""
    with project_access(project, mode='read') as root:
        history = HistoryQuery(root)
        source = _source(history, change_set_id)
        query, _ = check_documents(read_snapshot(root))
        return ReviewStatus(root, history, query).status(change_set_id, source)


class ReviewStatus:
    """`get_impact_reviews` of one or many ChangeSets over one history and one checked model.

    The caller holds the read gate on `root`; `query` is `check_documents`'s result of its snapshot. The
    erased review scopes and the model's dependency index are read once and shared by every ChangeSet
    asked for (`open_items` asks for each completed ChangeSet with candidates).
    """

    def __init__(self, root, history, query):
        self.root, self.history, self.query = root, history, query
        self._erased = None
        self._model = None

    def status(self, change_set_id, source=None):
        """What get_impact_reviews returns for one ChangeSet. `source` is `_source` of it when already read."""
        root, history, query = self.root, self.history, self.query
        source, candidates = source or _source(history, change_set_id)
        if self._erased is None:
            from .erasure import erased_review_scopes
            self._erased = erased_review_scopes(root)
            self._model = _ModelIndex(query)
        shared = _Shared(query, source, self._model)
        items = [_review_item(root, query, source, change_set_id, node_id, candidate, self._erased, shared)
                 for node_id, candidate in sorted(candidates.items())]
        return deepcopy({'changeSetId': change_set_id, 'transactionId': source['transactionId'], 'items': items,
                         'validationAuthority': 'reported_only',
                         'implementationFreshness': 'per_item' if any(i['latestRecord'] and 'artifactScope' in i['latestRecord']['request'] for i in items) else 'untracked'})


def candidate_reviews(root, query, change_set_id, node_ids, history=None):
    """Review state of some recorded candidates of one committed ChangeSet, inside the caller's read gate.

    {nodeId: item as get_impact_reviews lists it}. A candidate whose review history or tracked file
    evidence (an observation chain in a `--track-artifacts` report's scope) cannot be read gets
    `{'nodeId', 'state': 'unreadable_history', 'error': {code, message}}` instead, so one damaged chain does
    not hide the others; a ChangeSet without committed evidence raises. `history` is the caller's
    HistoryQuery when it has one. The items share context entries: read them, do not change them.
    """
    history = history if history is not None else HistoryQuery(root)
    source, candidates = _source(history, change_set_id)
    from .erasure import erased_review_scopes
    erased_scopes = erased_review_scopes(root)
    shared = _Shared(query, source)
    result = {}
    for node_id in node_ids:
        candidate = _candidate(candidates, node_id)
        try:
            result[node_id] = _review_item(root, query, source, change_set_id, node_id, candidate,
                                           erased_scopes, shared)
        except (ImpactReviewError, ArtifactObservationError, FingerprintError) as exc:
            result[node_id] = {'nodeId': node_id, 'state': 'unreadable_history', 'error': exc.as_dict()}
    return result


def accepted_review(item):
    """Whether a candidate's review settles it without a code change: the latest record is `no_change` or
    `addressed`, its design basis is current, and a file-tracked report's file evidence is not stale.
    implementation-check counts the candidate's unchanged files as done."""
    return (item['state'] == 'current' and item['disposition'] in ACCEPTED_DISPOSITIONS and
            item['implementationFreshness'] != 'stale')


def find_review(root, review_id):
    """(changeSetId, nodeId) of the stored review record `review_id` (`reviews/<chg>/<n>/<id>.json`), or None."""
    if not isinstance(review_id, str) or not re.fullmatch(r'ir_[a-f0-9]{32}', review_id):
        raise ImpactReviewError('INVALID_REVIEW', 'invalid impact review ID')
    folder = safe_path(root, 'reviews')
    if not folder.exists():
        return None
    if not folder.is_dir():
        raise ImpactReviewError('INVALID_REVIEW', 'review history must be a directory')
    found = sorted(path.relative_to(folder).parts[:2] for path in folder.glob(f'*/*/{review_id}.json'))
    if len(found) > 1:
        raise ImpactReviewError('REVIEW_CONFLICT', f'review ID is stored more than once: {review_id}')
    return tuple(found[0]) if found else None


def node_reviews(root, node_id):
    """The latest record of every review chain of `node_id` (`reviews/<chg>/<node_id>/`), newest first, inside the
    caller's read gate. A chain that cannot be read raises, as `_records` does."""
    folder = safe_path(root, 'reviews')
    if not folder.exists():
        return []
    if not folder.is_dir():
        raise ImpactReviewError('INVALID_REVIEW', 'review history must be a directory')
    changes = sorted(path.parent.name for path in folder.glob(f'*/{node_id}')
                     if re.fullmatch(r'chg_[A-Za-z0-9_-]{3,64}', path.parent.name))
    latest = [records[-1] for change_id in changes for records in [_records(root, change_id, node_id)] if records]
    return sorted(latest, key=lambda record: time_order(record['recordedAt'], record['id']), reverse=True)
