"""Append-only file observations, separate from approved design metadata.

An observation binds bytes to a registry revision and its current dependencies.
It is neither a test run nor an approval, and never stores application contents.

Recording reads the design, hashes the file and appends the record in one call under the write gate. A
file whose latest observation already matches its bytes and design is left as it is (`current`), so a
second record of an unchanged file changes nothing. A batch (`record_artifact_observations`) records many
files under one read of the design, for example the baseline of every unobserved file after a scan
registered them; each record is its own append-only file: a batch is a convenience, not one transaction.

Re-observing a file whose bytes are unchanged while its design context changed (the latest observation's
stale reasons hold `design_context_changed` and not `file_changed`, whatever happened to the registration)
re-baselines the file to a design it was not edited for. Such a record must carry `designChange`: a stored
impact review (its ID), a stated reason, a passed test run recorded after the file's latest observation
(`testRun`) or an AI decision (`aiDecision`). Without one, record refuses with DESIGN_CHANGE_UNACKNOWLEDGED.

A file a commit made outside the session changed since its latest observation (the caller's `outside`, Git's
code/outside_commits.committed_outside, which Core cannot import) is recorded only with the caller's
acknowledgement: an impact review, a test run (also recorded after that commit), outside loop mode the caller's
reason, or, while Core counts the AI decider (ai_decisions.effective_decider), an AI decision (`aiDecision`:
decidedBy ai:<name>, reason, evidence; AI_DECIDES_OFF otherwise). An AI decision acknowledges any file, test code
and files no test verifies included, and `inspan decisions` lists it (kind observation). Core's own reasons never
acknowledge one. Without one the file is refused with COMMITTED_OUTSIDE; with one the record keeps `outsideCommits`. Every recording function takes `outside` as a required keyword (None
outside Git, as tests pass it), so a caller that forgets it fails instead of skipping the check.

A history is read in record_order's order (recordedAt, then record id), so a history that two Git branches
extended reads after the merge.
"""
from copy import deepcopy
import re
import uuid

from .apply_engine import check_documents, load_manifest, snapshot_value
from .artifact_model import generated_marker, referenced_nodes
from .resources import SCHEMA_VERSION, bundled_validator, schema_messages
from .bulk_input import BulkInputError, glob_regex
from .file_fingerprint import FingerprintError, fingerprint_file
from .model_store import (atomic_write, decode_json, document_hash, encode_json, project_access, read_snapshot,
                          recorded_changes, safe_path, time_order, transaction_index)
from .record_order import ordered, recorded_at


REASON_LIMIT = 4000  # characters of a designChange reason, as an Artifact condition reason
REASON_PLACEHOLDER = '<what you inspected>'  # printed in implementation-check's next; never a reason itself
IMPACT_REVIEW_PLACEHOLDER = '<IR>'  # what a next line names in place of --reason REASON_PLACEHOLDER in loop mode
# What a next line names under AI decision mode (an AI decision: artifact-observation record, finish, fix --ai); the
# placeholders are refused as values.
AI_DECISION_WORDS = ('--ai', 'ai:<name>', '--reason', '<what you compared>', '--evidence', '<commit>', '<what it showed>')


class ArtifactObservationError(ValueError):
    """`details` (COMMITTED_OUTSIDE: commits, keys) follow code and message in the error object."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self):
        return {'code': self.code, 'message': str(self), **self.details}


def _validate(value, part):
    """A record read from a file against its `$defs` entry."""
    messages = schema_messages(bundled_validator('artifact-observation.schema.json', part), value)
    if messages:
        raise ArtifactObservationError('INVALID_OBSERVATION', '; '.join(messages))


def _identifier(artifact_id):
    if not isinstance(artifact_id, str) or not re.fullmatch(r'a_[A-Za-z0-9_-]{3,64}', artifact_id):
        raise ArtifactObservationError('INVALID_OBSERVATION', 'invalid Artifact ID')


def _context(query, artifact):
    nodes, edges = referenced_nodes(artifact), set()
    queue, visited = list(nodes), set()
    outgoing = {}
    for edge in query.edges.values():
        if edge['status'] == 'confirmed' and edge['type'] != 'related_to':
            outgoing.setdefault(edge['from'], []).append(edge)
    while queue:
        node_id = queue.pop()
        if node_id in visited:
            continue
        visited.add(node_id)
        for edge in outgoing.get(node_id, []):
            edges.add(edge['id'])
            nodes.add(edge['to'])
            queue.append(edge['to'])
    return [{'entity': kind, 'targetId': target, 'revision': table[target]['revision'],
             'hash': document_hash(table[target])}
            for kind, table, ids in [('edge', query.edges, edges), ('node', query.nodes, nodes)]
            for target in sorted(ids)]


def _basis(artifact, context):
    return {'artifactRevision': artifact['revision'], 'artifactHash': document_hash(artifact),
            'contextHash': document_hash(context)}


def observation_records(root, artifact_id):
    """The stored history of one Artifact, oldest first (record_order)."""
    _identifier(artifact_id)
    for relative in ('artifact-observations', f'artifact-observations/{artifact_id}'):
        folder = safe_path(root, relative)
        if folder.exists() and not folder.is_dir():
            raise ArtifactObservationError('INVALID_OBSERVATION', 'observation history must be a directory')
    records = []
    for path in sorted(folder.glob('*.json')):
        record = decode_json(safe_path(root, path.relative_to(root)).read_bytes())
        _validate(record, 'record')
        if path.name != record['id'] + '.json' or record['request']['artifactId'] != artifact_id:
            raise ArtifactObservationError('INVALID_OBSERVATION', f'observation record does not match its file: {path.name}')
        records.append(record)
    return ordered(records)


def acknowledgement_arguments(impact_review, reason, test_run=None, ai_decision=None):
    """Check the caller's justification before any read: one of the four, well formed, or none."""
    if sum(value is not None for value in (impact_review, reason, test_run, ai_decision)) > 1:
        raise ArtifactObservationError('INVALID_OBSERVATION',
                                       'pass one of an impact review ID, a test run, a reason or an AI decision, '
                                       'not more')
    if ai_decision is not None:
        _validate(ai_decision, 'aiDecision')
        given = {ai_decision['reason'].strip(), *(value.strip() for item in ai_decision['evidence']
                                                  for value in (item['reference'], item['description']))}
        left = sorted(given & set(AI_DECISION_WORDS[3::2] + AI_DECISION_WORDS[6:]))
        if left:
            raise ArtifactObservationError('INVALID_OBSERVATION', 'replace the placeholder ' + ', '.join(left)
                                           + ' with what you compared and what it showed')
    if reason is not None and (not isinstance(reason, str) or not reason.strip() or len(reason) > REASON_LIMIT):
        raise ArtifactObservationError('INVALID_OBSERVATION', f'reason must be non-blank text of at most {REASON_LIMIT} characters')
    if reason is not None and reason.strip() == REASON_PLACEHOLDER:
        raise ArtifactObservationError('INVALID_OBSERVATION',
                                       f'replace the placeholder {REASON_PLACEHOLDER} with what you inspected in the file')
    if impact_review is not None and (not isinstance(impact_review, str) or not re.fullmatch(r'ir_[a-f0-9]{32}', impact_review)):
        raise ArtifactObservationError('INVALID_OBSERVATION', 'invalid impact review ID (ir_ and 32 hex digits)')


def check_observation_reason(reason):
    """The `--reason` of `apply|change --observe`, checked before the apply as record checks it."""
    acknowledgement_arguments(None, reason)


def loop_mode(config):
    """Whether config holds loop mode (approval.deferReview) or the AI decider (approval.decider ai): a caller's
    reason then never acknowledges a commit made outside the session (under the AI decider an AI decision does).

    It reads config.json as it is, not the effective decider (ai_decisions.effective_decider): a hand-edited decider
    that Core does not count still refuses --reason here, and an AI decision is refused there too (AI_DECIDES_OFF).
    That only makes the observation paths stricter, never looser, so a hand edit cannot turn a reason into an
    acknowledgement; the decider every other path reports stays person."""
    approval = (config or {}).get('approval') or {}
    return approval.get('deferReview') is not None or approval.get('decider') == 'ai'


class _Acknowledgement:
    """What the caller gave to stand behind a record: a stored impact review, a reason or an AI decision (`change`,
    the designChange stored as it is), or a test run (`evidence`, checked per file), and whether it may acknowledge a
    commit made outside the session (`outside`: a caller's review, run or AI decision always; a caller's reason
    outside loop mode only; Core's own reasons never)."""

    def __init__(self, change=None, evidence=None, outside=False):
        self.change, self.evidence, self.outside = change, evidence, outside

    def given(self):
        return self.change is not None or self.evidence is not None


def ai_decides(root, snapshot=None):
    """Whether Core counts the AI decider (ai_decisions.effective_decider `ai`); caller holds the gate on `root`."""
    from .ai_decisions import effective_decider  # late: it reads the journal through model_repair
    return effective_decider(root, snapshot) == 'ai'


def acknowledgement(root, query, impact_review, reason, test_run, ai_decision=None, *, generated=False):
    """The caller's _Acknowledgement under the write gate. `test_run` is the CLI's resolver
    (root, query) -> evidence (code/test_runs.test_run_evidence); `generated` marks `reason` as Core's own.
    `ai_decision` ({decidedBy, reason, evidence}) is taken only while Core counts the AI decider (AI_DECIDES_OFF
    otherwise, a hand-edited decider included); it acknowledges any file, test code and files no test verifies too."""
    if ai_decision is not None:
        if not ai_decides(root):
            raise ArtifactObservationError(
                'AI_DECIDES_OFF', 'an AI decision acknowledges an observation only under AI decision mode (a person '
                                  'turns it on with inspan config ai-decides on); nothing was recorded')
        return _Acknowledgement(change={'aiDecision': deepcopy(ai_decision)}, outside=True)
    if test_run is not None:
        evidence = test_run(root, query)
        return _Acknowledgement(evidence=evidence, outside=True)
    change = _design_change(root, impact_review, reason)
    if change is None:
        return _Acknowledgement()
    caller = impact_review is not None or (not generated and not loop_mode(query.config))
    return _Acknowledgement(change=change, outside=caller)


def _not_evidence(artifact, why):
    return ArtifactObservationError('TEST_RUN_NOT_EVIDENCE', f"{artifact['id']} ({artifact['path']}): {why}")


def _test_run_change(artifact, records, evidence, committed_at=None):
    """The `designChange` a test run gives one file, or TEST_RUN_NOT_EVIDENCE: the run passed, does not list the file
    among its own test files (a test file emptied by an outside commit is acknowledged only by an impact review), is
    current, was recorded after the file's latest observation (and after `committed_at`, the newest outside commit)
    and verifies a Node the file is bound to."""
    run = evidence['id']
    if evidence.get('outcome') != 'passed':
        raise _not_evidence(artifact, f"test run {run} did not pass ({evidence.get('outcome')})")
    if artifact['id'] in (evidence.get('artifactIds') or ()):
        raise _not_evidence(artifact, f'the file is test code of test run {run} itself: only an impact review '
                                      'acknowledges a change of it')
    if evidence.get('freshness') != 'current':
        raise _not_evidence(artifact, f'test run {run} is stale: a test file it ran changed since')
    recorded = time_order(evidence['recordedAt'], run)[0]
    if records and recorded <= time_order(records[-1]['recordedAt'], records[-1]['id'])[0]:
        raise _not_evidence(artifact, f'test run {run} was recorded before the latest observation of this file')
    if committed_at is not None and recorded <= time_order(committed_at, '')[0]:
        raise _not_evidence(artifact, f'test run {run} was recorded before the commit that changed this file')
    nodes = sorted(referenced_nodes(artifact) & set(evidence.get('nodeIds') or ()))
    if not nodes:
        raise _not_evidence(artifact, f'test run {run} verifies none of the Nodes this file is bound to')
    return {'testRun': {'id': run, 'nodeIds': nodes}}


def _design_change(root, impact_review, reason):
    """The `designChange` stored for the given arguments, or None. A cited review must be a stored record."""
    if reason is not None:
        return {'reason': reason}
    if impact_review is None:
        return None
    from .impact_review import ImpactReviewError, find_review
    try:
        found = find_review(root, impact_review)
    except ImpactReviewError as exc:
        raise ArtifactObservationError(exc.code, f'{impact_review}: {exc}') from exc
    if found is None:
        raise ArtifactObservationError('UNKNOWN_IMPACT_REVIEW', f'no impact review record {impact_review}')
    change_id, node_id = found
    return {'impactReview': {'id': impact_review, 'changeSetId': change_id, 'nodeId': node_id}}


def unedited_design_change(stale_reasons):
    """Whether an observation's stale reasons say that its file's design context changed and its bytes did not:
    re-observing the file then needs an impact review or a reason, whether or not its registration changed too."""
    return 'design_context_changed' in stale_reasons and 'file_changed' not in stale_reasons


def _needs_acknowledgement(previous, request):
    """unedited_design_change for a request: since the `previous` observation the context hash changed and the
    bytes (checked against today's file) did not."""
    if previous is None:
        return False
    old, new = previous['request'], request
    return old['basis']['contextHash'] != new['basis']['contextHash'] and old['file'] == new['file']


def _commit_line(found):
    return (f"commit {', '.join(found['commits'])}" if found.get('commits') else 'a commit')


def _acknowledged(root, query, artifact, records, ack, found):
    """_observe for a file under the caller's _Acknowledgement `ack`; `found` is its committed_outside item (a commit
    made outside the session changed it since its latest observation) or None. COMMITTED_OUTSIDE when such a file
    has no acknowledgement that may stand behind it. A test run or an AI decision is stored only on a file that needs
    an acknowledgement (`found`, or a design change under unchanged bytes): the feed lists an AI decision only where
    it decided something."""
    if found is not None and not ack.outside:
        keys = list(found.get('keys') or ())
        against = ('nobody checked against the design: read that change (git show) against '
                   + (', '.join(keys) if keys else 'the Nodes it is bound to'))
        if ai_decides(root):
            how = ("; restore any part that contradicts a decision the design records (only those hunks, never "
                   "rewriting history), then record what you kept and restored as an AI decision: --ai ai:<name> "
                   "--reason '<what you compared>' --evidence <commit> '<what it showed>', and report each "
                   "restoration to the person")
        else:
            how = (' and record it with --impact-review IR or --test-run TR (a passed run recorded after the commit)'
                   + ('' if loop_mode(query.config) else ", or --reason '<what you inspected>'"))
        raise ArtifactObservationError(
            'COMMITTED_OUTSIDE', f"{artifact['id']} ({artifact['path']}): {_commit_line(found)} changed it after its "
                                 f"last check, to bytes {against}{how}",
            commits=list(found.get('commits') or ()), keys=keys)
    change = ack.change
    if ack.evidence is not None or 'aiDecision' in (change or {}):
        needed = found is not None or _needs_acknowledgement_now(root, query, artifact, records)
        if ack.evidence is not None and needed:
            change = _test_run_change(artifact, records, ack.evidence, found.get('committedAt') if found else None)
        elif not needed:
            change = None
    commits = list(found.get('commits') or ())[:5] if found is not None else []
    return _observe(root, query, artifact, records, change, **({'outside_commits': commits} if commits else {}))


def _needs_acknowledgement_now(root, query, artifact, records):
    """Whether the file's latest observation's stale reasons say its design changed under unchanged bytes."""
    if not records:
        return False
    found = observation_status(root, query, artifact['id'], records[-1])
    return unedited_design_change(found['staleReasons'])


def _outside(outside, root, query, ids):
    """{Artifact ID: committed_outside item} for the files among `ids` (`outside` None: none, as outside Git)."""
    if outside is None or not ids:
        return {}
    return {item['artifactId']: item for item in outside(root, query, list(ids))}


def _observe(root, query, artifact, records, design_change, outside_commits=None, expected_sha256=None):
    """Hash the file now and append its observation after the `records` of its history. A file whose design context
    changed and bytes did not needs a `design_change` (DESIGN_CHANGE_UNACKNOWLEDGED). `outside_commits` (the short
    SHAs of the commits made outside the session that a `design_change` acknowledges) are stored with it. With
    `expected_sha256`, a file whose bytes are not those is refused (GENERATED_DOC_CHANGED) and nothing is recorded."""
    previous = records[-1] if records else None
    context = _context(query, artifact)
    file = fingerprint_file(root.parent, artifact['path'])
    if expected_sha256 is not None and file['sha256'] != expected_sha256:
        raise ArtifactObservationError(
            'GENERATED_DOC_CHANGED', f"{artifact['path']} changed after Inspan wrote it, before its observation was "
                                     'recorded; nothing was recorded: run the command again (a hand edit is then '
                                     'judged as one)')
    request = {'schemaVersion': SCHEMA_VERSION, 'artifactId': artifact['id'], 'basis': _basis(artifact, context),
               'file': file, 'expectedPreviousRecordId': previous['id'] if previous else None}
    if design_change is None and _needs_acknowledgement(previous, request):
        raise ArtifactObservationError(
            'DESIGN_CHANGE_UNACKNOWLEDGED',
            f"{artifact['id']} ({artifact['path']}): its design context changed since the latest observation and its "
            'bytes did not; record it with an impact review ID (--impact-review), a passed test run recorded after '
            'its latest observation (--test-run), outside loop mode a reason (--reason) or, under AI decision mode, '
            'an AI decision (--ai ai:<name> --reason --evidence)')
    record = {'schemaVersion': SCHEMA_VERSION, 'id': 'ao_' + uuid.uuid4().hex, 'recordedAt': recorded_at(records),
              'request': request, 'requestHash': document_hash(request), 'context': context}
    if design_change is not None:
        record['designChange'] = deepcopy(design_change)
        if outside_commits:
            record['outsideCommits'] = list(outside_commits)
    atomic_write(safe_path(root, f'artifact-observations/{artifact["id"]}/{record["id"]}.json'), encode_json(record))
    return record


def generated_refused(artifact):
    """GENERATED_DOC for a generated document (artifact_model.generated_marker): its baseline is the rendering
    `inspan render --doc` writes and records (observe_generated), never bytes recorded as they are."""
    if generated_marker(artifact) is not None:
        raise ArtifactObservationError(
            'GENERATED_DOC', f"{artifact['id']} ({artifact['path']}) is a generated document: only inspan render --doc "
                             f"{artifact['path']} writes and records it; nothing was recorded",
            nextArgv=[['inspan', 'render', '--doc', artifact['path']]])


def observe_generated(root, query, artifact, records, design_change=None, *, expected_sha256):
    """Append the observation of a generated document's bytes, under the caller's write gate, right after
    report/generated_docs wrote (or found) its rendering: the baseline its next state is judged against.
    `expected_sha256` is the rendering's: a file that holds other bytes by now (an editor wrote in between) is
    refused (GENERATED_DOC_CHANGED), so a hand edit never becomes a baseline. `design_change` (a reason or an AI
    decision) stands behind overwriting a hand edit. The Artifact binds nothing, so its design context never
    changes and no acknowledgement is asked here."""
    return _observe(root, query, artifact, records, deepcopy(design_change) if design_change else None,
                    expected_sha256=expected_sha256)


def observe_unchanged(root, query, artifact, records, reason):
    """Append an observation of a file under the caller's write gate (impact_review.assess_impact): `reason` is
    stored as its `designChange` when its design context changed since the latest of `records`. The caller has
    checked that the file's bytes are that observation's (or that it was never observed)."""
    previous = records[-1] if records else None
    changed = (previous is not None
               and previous['request']['basis']['contextHash'] != document_hash(_context(query, artifact)))
    return _observe(root, query, artifact, records, {'reason': reason[:REASON_LIMIT]} if changed else None)


def record_artifact_observation(project, artifact_id, *, outside, impact_review=None, reason=None, test_run=None,
                                ai_decision=None):
    """Hash the registered file and append one immutable observation of it against the current design.

    A file whose latest observation is current is left as it is (`current`, that record). `impact_review` (an
    `ir_` ID), `reason`, `test_run` (the CLI's resolver of a recorded run, see acknowledgement) or `ai_decision`
    ({decidedBy, reason, evidence}, under AI decision mode only) is stored as the record's `designChange`; one of them is required when the file's design context changed since its latest
    observation and its bytes did not, and when a commit made outside the session changed it (`outside`, a
    callable (root, query, ids) -> committed_outside items, or None outside Git): COMMITTED_OUTSIDE otherwise."""
    _identifier(artifact_id)
    acknowledgement_arguments(impact_review, reason, test_run, ai_decision)
    with project_access(project) as root:
        query, _ = check_documents(read_snapshot(root))
        artifact = query.artifacts.get(artifact_id)
        if artifact is None:
            raise ArtifactObservationError('MISSING_ARTIFACT', f'Artifact is not registered: {artifact_id}')
        generated_refused(artifact)
        records = observation_records(root, artifact_id)
        if records and observation_status(root, query, artifact_id, records[-1])['state'] == 'current':
            return {'status': 'current', 'record': deepcopy(records[-1])}
        ack = acknowledgement(root, query, impact_review, reason, test_run, ai_decision)
        found = _outside(outside, root, query, [artifact_id]).get(artifact_id)
        record = _acknowledged(root, query, artifact, records, ack, found)
        return {'status': 'recorded', 'record': deepcopy(record)}


def observation_status(root, query, artifact_id, record):
    """Compare one specific observation with the current mapping, design and bytes."""
    artifact = query.artifacts.get(artifact_id)
    reasons = []
    if artifact is None:
        return {'state': 'unregistered', 'staleReasons': ['artifact_removed'], 'file': None}
    if record:
        context = _context(query, artifact)
        basis = record['request']['basis']
        if basis['artifactHash'] != document_hash(artifact):
            reasons.append('artifact_changed')
        if basis['contextHash'] != document_hash(context):
            reasons.append('design_context_changed')
    try:
        file = fingerprint_file(root.parent, artifact['path'])
    except FingerprintError as exc:
        return {'state': 'missing' if exc.code == 'FILE_MISSING' else 'unreadable',
                'staleReasons': reasons + [exc.code], 'file': None, 'error': exc.as_dict()}
    if record and record['request']['file'] != file:
        reasons.append('file_changed')
    return {'state': 'changed' if reasons else 'current' if record else 'unobserved',
            'staleReasons': reasons, 'file': file}


BATCH_STATES = ('unobserved', 'changed')


def _select(root, query, artifact_ids, paths, states):
    """[(artifact, records, state)] chosen by explicit IDs, path globs and current states; and skipped entries."""
    try:
        patterns = [glob_regex(pattern) for pattern in paths or ()]
    except BulkInputError as exc:
        raise ArtifactObservationError('INVALID_OBSERVATION', str(exc)) from exc
    for state in states or ():
        if state not in BATCH_STATES:
            raise ArtifactObservationError('INVALID_OBSERVATION', f'state must be one of {", ".join(BATCH_STATES)}')
    explicit = list(dict.fromkeys(artifact_ids or ()))
    for artifact_id in explicit:
        _identifier(artifact_id)
        if artifact_id not in query.artifacts:
            raise ArtifactObservationError('MISSING_ARTIFACT', f'Artifact is not registered: {artifact_id}')
    filtered = bool(patterns or states)
    wanted = set(states or BATCH_STATES)
    chosen, skipped = [], []
    for artifact in sorted(query.artifacts.values(), key=lambda a: (a['path'], a['id'])):
        named = artifact['id'] in explicit
        if not named and (not filtered or (patterns and not any(p.match(artifact['path']) for p in patterns))):
            continue
        try:
            records = observation_records(root, artifact['id'])
            state = observation_status(root, query, artifact['id'], records[-1] if records else None)['state']
        except ArtifactObservationError as exc:
            # One damaged history must not stop the batch (drift calls it unreadable_history); a named ID still fails,
            # now saying which Artifact.
            if named:
                raise ArtifactObservationError(exc.code, f"{artifact['id']} ({artifact['path']}): {exc}") from exc
            skipped.append({'artifactId': artifact['id'], 'path': artifact['path'], 'state': 'unreadable_history',
                            'reason': f'{exc.code}: {exc}'})
            continue
        if generated_marker(artifact) is not None:
            skipped.append({'artifactId': artifact['id'], 'path': artifact['path'], 'state': 'generated_doc',
                            'reason': f"a generated document: inspan render --doc {artifact['path']} records it"})
        elif state in ('missing', 'unreadable'):
            skipped.append({'artifactId': artifact['id'], 'path': artifact['path'], 'state': state,
                            'reason': 'the file cannot be read'})
        elif named or state in wanted:
            chosen.append((artifact, records, state))
    return chosen, skipped


def record_artifact_observations(project, artifact_ids=None, *, outside, paths=None, states=None, impact_review=None,
                                 reason=None, test_run=None, ai_decision=None, generated=False):
    """Record every selected file under one read of the design and one write gate.

    Explicit `artifact_ids` are always taken; `paths` (globs like `src/**`) and `states` (`unobserved`,
    `changed`) select more, and a filter without `states` takes files that are not current. Missing or
    unreadable files are listed under `skipped`, and so is a filtered file whose observation history cannot be
    read (`unreadable_history`, with the error code in `reason`); a named one fails with its ID. A generated
    document, named or not, is skipped too (`generated_doc`: render --doc records it). A named file
    that is already current is left as it is (`current`). `impact_review` or `reason` is checked once, when a
    file is to be recorded (a review that is not stored refuses the whole batch), and stored on every record
    this call writes; a file that needs one and has none is reported as an error and the others are still
    recorded. `test_run` is checked per file. `outside` is as for record_artifact_observation: a file a commit
    made outside the session changed, with no acknowledgement that may stand behind it, is an error item
    (COMMITTED_OUTSIDE, with its commits and keys). `generated` marks `reason` as Core's own (finish's
    TEST_CODE_REASON): it never acknowledges such a commit. `ai_decision` is as for record_artifact_observation:
    checked once (AI_DECIDES_OFF refuses the whole batch) and stored on every record this call writes.
    """
    if not artifact_ids and not paths and not states:
        raise ArtifactObservationError('INVALID_OBSERVATION', 'name Artifact IDs, path globs or states to record')
    acknowledgement_arguments(impact_review, reason, test_run, ai_decision)
    with project_access(project) as root:
        query, _ = check_documents(read_snapshot(root))
        chosen, skipped = _select(root, query, artifact_ids, paths, states)
        due = [artifact['id'] for artifact, _, state in chosen if state != 'current']
        ack = (acknowledgement(root, query, impact_review, reason, test_run, ai_decision, generated=generated) if due
               else _Acknowledgement())
        outside_found = _outside(outside, root, query, due)
        results = []
        for artifact, records, state in chosen:
            result = {'artifactId': artifact['id']}
            if state == 'current':
                results.append({**result, 'status': 'current', 'recordId': records[-1]['id']})
                continue
            try:
                record = _acknowledged(root, query, artifact, records, ack, outside_found.get(artifact['id']))
            except (ArtifactObservationError, FingerprintError) as exc:
                results.append({**result, 'status': 'error', 'error': exc.as_dict()})
                continue
            results.append({**result, 'status': 'recorded', 'recordId': record['id']})
    counts = {status: sum(r['status'] == status for r in results) for status in ('recorded', 'current', 'error')}
    status = 'recorded' if not counts['error'] else 'partial' if counts['error'] < len(results) else 'failed'
    return {'status': status, 'kind': 'artifact_observation_batch_receipt', 'results': results, 'skipped': skipped,
            'counts': {**counts, 'skipped': len(skipped)}, 'validationAuthority': 'bytes_only'}


def committed_edge_versions(root, change_set_id):
    """Every Edge version (before and after) the committed transaction of a ChangeSet wrote, from its journal.

    Empty when no committed transaction of that ChangeSet is indexed. An opaque before (a repaired record) and
    an erased item carry no Edge and are left out. A journal that fails its checks raises (load_manifest).
    """
    committed = sorted(transaction_id for transaction_id, entry in transaction_index(root, write=False).items()
                       if entry.get('changeSetId') == change_set_id and entry.get('status') == 'committed')
    versions = []
    for transaction_id in committed:
        for item in load_manifest(root, transaction_id)['files']:
            if item['path'].startswith('model/edges/') and 'erased' not in item:
                versions += [value for value in (snapshot_value(item, 'before'), snapshot_value(item, 'after'))
                             if isinstance(value, dict)]
    return versions


def change_set_targets(query, change, edge_versions=()):
    """(Node IDs, Artifacts) whose files `apply --observe` observes after a committed ChangeSet.

    The Nodes are the Nodes the ChangeSet touched that are still live: the targets of its Node operations and
    both endpoints of every Edge it created, changed or removed (`edge_versions`, the before/after the
    committed journal keeps, with the create data and the live Edge as well), since a dependency change moves
    the observation basis of the endpoint's files. The Artifacts are the registered files bound to one of
    them, and the files the ChangeSet itself registered or changed (a live target of an Artifact operation), except
    generated documents (artifact_model.generated_marker): only `inspan render --doc` records their baseline.
    Impact candidates are not included: an observation states that the file's bytes are the baseline for its
    current design, and a candidate's code may still have to follow.
    """
    operations = change.get('operations') or []
    touched = {op.get('targetId') for op in operations if op.get('entity') == 'node'}
    edge_ids = {op.get('targetId') for op in operations if op.get('entity') == 'edge'}
    versions = [*edge_versions, *(op['data'] for op in operations
                                  if op.get('entity') == 'edge' and isinstance(op.get('data'), dict)),
                *(query.edges[edge_id] for edge_id in sorted(edge_ids) if edge_id in query.edges)]
    for edge in versions:
        touched.update(edge[side] for side in ('from', 'to') if isinstance(edge.get(side), str))
    nodes = sorted(touched & query.nodes.keys())
    direct = {op.get('targetId') for op in operations if op.get('entity') == 'artifact'}
    artifacts = [artifact for artifact in sorted(query.artifacts.values(), key=lambda a: (a['path'], a['id']))
                 if (artifact['id'] in direct or referenced_nodes(artifact) & set(nodes))
                 and generated_marker(artifact) is None]
    return nodes, artifacts


# What an unknown ChangeSet most likely means where one project is worked on in more than one checkout (a Git
# worktree per agent, a branch): the design change was applied elsewhere. The one clause the Compiler
# (`forChangeSet`), `implementation-check`, open-items and the edit hook add (docs/git-integration.md).
OTHER_CHECKOUT = ('a design change applied in another checkout or Git worktree is in this one only once it is committed '
                  'there and merged here; `inspan log` lists the ChangeSets of this one')


def authored_scope(root, snapshot, query, change_set_id):
    """(state, Node IDs): the Nodes a `basis: authored` Artifact operation may bind as confirmed by naming a
    recorded ChangeSet (`forChangeSet`, the ChangeSet operation's `authoredFor.changeSetId`).

    The Nodes are change_set_targets' Nodes of that ChangeSet: the live Nodes it touched. Only a committed
    ChangeSet that no live rollback reverts (`ledger.reverted_change_sets`) has any, and `state` is then
    `committed`; otherwise it is `unknown` (no ChangeSet record with this ID), `not_committed` or `reverted`,
    with no Node. The Proposal Compiler reads this to accept the binding and Apply reads it again before
    Balanced counts the binding as additive, so neither trusts what a Proposal or a ChangeSet says of itself.
    """
    from ..intake.ledger import reverted_change_sets  # late: the ledger's modules import the Compiler and Apply
    changes = {change_id: record for change_id, (_, record) in recorded_changes(snapshot).items()}
    change = changes.get(change_set_id)
    if change is None:
        return 'unknown', set()
    if not any(entry.get('changeSetId') == change_set_id and entry.get('status') == 'committed'
               for entry in transaction_index(root, write=False).values()):
        return 'not_committed', set()
    if change_set_id in reverted_change_sets(changes):
        return 'reverted', set()
    versions = (committed_edge_versions(root, change_set_id)
                if any(op.get('entity') == 'edge' for op in change['operations']) else [])
    return 'committed', set(change_set_targets(query, change, versions)[0])


# Config `implementation.layers` when unset: the layers whose Nodes are built as code (implementation_check's
# DEFAULT_LAYERS, which Core cannot import).
IMPLEMENTATION_LAYERS = ('L3', 'L4', 'L5', 'L6')


def implementation_layers(config):
    return tuple((config or {}).get('implementation', {}).get('layers', IMPLEMENTATION_LAYERS))


def fix_scope(nodes, config, node_ids):
    """The Node IDs of a `forNodes` (Proposal) or `authoredFor.nodeIds` (ChangeSet) that give an authored binding
    its scope: live Nodes (`nodes`, ID -> Node) of the implementation layers. The Compiler refuses a Node that is not
    live (FIX_NODE_INVALID) and takes a live Node outside the layers with the warning fix_node_reviewed, giving it no
    scope (Balanced reviews that binding); Apply keeps only these when it rebuilds the scope, so a Node trashed or
    moved out of the layers since compile makes the binding reviewed like any confirmed binding."""
    layers = implementation_layers(config)
    return {node_id for node_id in node_ids or () if node_id in nodes and nodes[node_id].get('layer') in layers}


def written_since_observed(root, artifact, sha256):
    """Whether a registered file's bytes (`sha256`) show an edit since its latest observation: `written` (they
    differ), `unwritten` (they are the observed ones) or `unobserved` (no observation, so Core cannot tell)."""
    records = observation_records(root, artifact['id'])
    if not records:
        return 'unobserved'
    return 'unwritten' if records[-1]['request']['file'].get('sha256') == sha256 else 'written'


def fix_written(root, before, after):
    """Whether Core can show the host wrote the file of an Artifact operation, so its `authoredFor.nodeIds` give
    scope: a created Artifact (an unregistered path), or a registered one whose bytes now differ from its latest
    observation (written_since_observed). Apply asks this again instead of trusting the ChangeSet, so nodeIds
    written by hand into a ChangeSet, or kept after the file was observed or rewritten, give no scope."""
    if before is None:
        return True
    if not isinstance(after, dict) or not isinstance(after.get('path'), str):
        return False
    try:
        found = fingerprint_file(root.parent, after['path'])
    except FingerprintError:
        return False
    return written_since_observed(root, before, found['sha256']) == 'written'


def _committed_artifacts_before(root, change_set_id):
    """{Artifact ID: the Artifact as it was} for every Artifact the committed transaction of a ChangeSet rewrote,
    from its journal (as committed_edge_versions reads the Edges). A created Artifact has no before."""
    committed = sorted(transaction_id for transaction_id, entry in transaction_index(root, write=False).items()
                       if entry.get('changeSetId') == change_set_id and entry.get('status') == 'committed')
    found = {}
    for transaction_id in committed:
        for item in load_manifest(root, transaction_id)['files']:
            if item['path'].startswith('model/artifacts/') and 'erased' not in item:
                value = snapshot_value(item, 'before')
                if isinstance(value, dict) and isinstance(value.get('bindings'), list) and 'id' in value:
                    found.setdefault(value['id'], value)
    return found


def _bound_only(query, before, previous):
    """Whether the design context an Artifact had with its bindings `before` this ChangeSet is, in today's model,
    the context of its `previous` observation: since that observation nothing moved under the file but the
    bindings the ChangeSet itself wrote."""
    try:
        return (before is not None
                and document_hash(_context(query, before)) == previous['request']['basis']['contextHash'])
    except KeyError:  # a Node it was bound to is gone
        return False


# The `designChange.reason` observe_change_set records for a file whose design context changed only because an
# authored operation of the observed ChangeSet bound it (`_bound_only`).
AUTHORED_BINDING_REASON = ('{change}: an authored Artifact operation of this ChangeSet changed the bindings of this file '
                           '(written for the Node it binds); nothing else in its design context changed since the '
                           'latest observation.')


# The `designChange.reason` observe_change_set records, with no caller reason, for a file whose bytes did not change
# under a ChangeSet that only decides Edges (edge_decisions): the decisions and the ChangeSet's own reason are what
# was inspected, so a person's later approval needs no new statement (`apply --observe` is enough).
EDGE_DECISION_REASON = ('{change} only decided Edges ({decisions}); the bytes of this file did not change, its design '
                        'context changed with them. Why: {why}')


def edge_decisions(change):
    """`edge_id status` of every operation when each one only sets an Edge's status (an Edge-decision ChangeSet:
    inspan finish --confirm-edge, the GUI Review tab), else []."""
    found = []
    for op in change.get('operations') or ():
        patch = op.get('patch') or []
        if (op.get('entity') != 'edge' or op.get('action') != 'update' or not patch
                or any(item.get('op') != 'replace' or item.get('path') != '/status' for item in patch)):
            return []
        found.append(f"{op.get('targetId')} {patch[-1].get('value')}")
    return found


def observe_change_set(project, change_set_id, *, outside, reason=None, test_run=None):
    """Record a baseline for the files a committed ChangeSet touched (`inspan apply|change --observe`).

    Runs after the apply, under its own write gate: one read of the design, then a record for every target file
    that is not current (unobserved, or changed after the apply). A target that is already current is left as it
    is (`current`); a missing or unreadable file, or one whose observation history cannot be read, is `skipped`.
    A skipped target has no current observation, so the result is not `complete`: like an `error` item it makes
    the status `partial` (something was recorded) or `failed`. Only registered files are targets: an Artifact the
    ChangeSet deleted is none.
    The targets are change_set_targets'; a ChangeSet with Edge operations also reads its committed journal for the
    Edges' before/after endpoints. Nothing here changes the model. A target whose design context changed while its
    bytes did not needs `reason` (what was inspected), as for `artifact-observation record --reason`: without one
    it is an `error` item (DESIGN_CHANGE_UNACKNOWLEDGED) and the others are still recorded. A given `reason` is
    stored on every record this call writes.

    One such target needs no `reason` from the caller: a file an authored operation of this ChangeSet changed
    (`authoredFor`: the host AI wrote the file for the Node it binds) whose design context, with the bindings it
    had before the ChangeSet, is still the one of its latest observation (`_bound_only`). The binding is then the
    only design change under the unchanged bytes, and the operation is its statement: the record carries
    AUTHORED_BINDING_REASON. Any other design change under the file still asks for a reason.

    A ChangeSet that only decides Edges (edge_decisions) needs no `reason` either: an unedited file it reopens gets
    EDGE_DECISION_REASON, built from the decisions and the ChangeSet's trigger reason.

    `outside` and `test_run` are as for record_artifact_observation: a target a commit made outside the session
    changed needs the caller's acknowledgement (an `error` item COMMITTED_OUTSIDE otherwise); Core's own reasons
    above never give one.
    """
    with project_access(project) as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        recorded = recorded_changes(snapshot).get(change_set_id)
        if recorded is None:
            raise ArtifactObservationError('UNKNOWN_CHANGESET', f'no committed ChangeSet {change_set_id}')
        change = recorded[1]
        edges = (committed_edge_versions(root, change_set_id)
                 if any(op.get('entity') == 'edge' for op in change['operations']) else [])
        nodes, targets = change_set_targets(query, change, edges)
        authored = {op.get('targetId') for op in change['operations']
                    if op.get('entity') == 'artifact' and op.get('authoredFor') is not None} if reason is None else set()
        try:
            earlier = _committed_artifacts_before(root, change_set_id) if authored else {}
        except (ValueError, OSError):  # a journal that cannot be read: every file then asks for its reason, as before
            earlier = {}
        acknowledgement_arguments(None, reason, test_run)
        ack = acknowledgement(root, query, None, reason, test_run)
        bound = {'reason': AUTHORED_BINDING_REASON.format(change=change_set_id)}
        decisions = edge_decisions(change) if reason is None else []
        decided = ({'reason': EDGE_DECISION_REASON.format(
            change=change_set_id, decisions='; '.join(decisions),
            why=(change.get('trigger') or {}).get('reason') or '-')[:REASON_LIMIT]} if decisions else None)
        items, due = [], []
        for artifact in targets:
            try:
                records = observation_records(root, artifact['id'])
            except ArtifactObservationError:
                continue
            if observation_status(root, query, artifact['id'], records[-1] if records else None)['state'] != 'current':
                due.append(artifact['id'])
        outside_found = _outside(outside, root, query, due)
        for artifact in targets:
            item = {'artifactId': artifact['id'], 'path': artifact['path']}
            try:
                records = observation_records(root, artifact['id'])
            except ArtifactObservationError as exc:
                items.append({**item, 'status': 'skipped', 'state': 'unreadable_history', 'reason': f'{exc.code}: {exc}'})
                continue
            found = observation_status(root, query, artifact['id'], records[-1] if records else None)
            state = found['state']
            if state == 'current':
                items.append({**item, 'status': 'current', 'state': state})
                continue
            if state in ('missing', 'unreadable'):
                items.append({**item, 'status': 'skipped', 'state': state, 'reason': 'the file cannot be read'})
                continue
            own = (artifact['id'] in authored and records and unedited_design_change(found['staleReasons'])
                   and _bound_only(query, earlier.get(artifact['id']), records[-1]))
            try:
                edge_only = decided is not None and records and unedited_design_change(found['staleReasons'])
                commit = outside_found.get(artifact['id'])
                if commit is None and (own or edge_only):
                    record = _observe(root, query, artifact, records, bound if own else decided)
                else:  # the caller's acknowledgement, if any; Core's own reasons never pass an outside commit
                    record = _acknowledged(root, query, artifact, records, ack, commit)
            except (ArtifactObservationError, FingerprintError) as exc:
                items.append({**item, 'status': 'error', 'state': state, 'error': exc.as_dict()})
                continue
            items.append({**item, 'status': 'recorded', 'state': state, 'recordId': record['id']})
    counts = {status: sum(item['status'] == status for item in items) for status in ('recorded', 'current', 'skipped', 'error')}
    status = ('none' if not items else 'complete' if not counts['error'] + counts['skipped'] else
              'partial' if counts['recorded'] else 'failed')
    return {'kind': 'change_set_observations', 'changeSetId': change_set_id, 'status': status, 'nodeIds': nodes,
            'items': items, 'counts': counts, 'validationAuthority': 'bytes_only'}


def carry_observations(project, observations):
    """A finish or fix token's `{artifactId, observationId}` items brought forward where only the file's registration
    moved after the token observed it: `(items, carried paths)`.

    An item still its file's latest observation whose only stale reason is `artifact_changed` (an applied ChangeSet
    rewrote the Artifact record, e.g. renamed its test units, while the bytes and the design context stayed) gets a
    new observation of the same bytes; it needs no acknowledgement, as `artifact-observation record` would ask none.
    An item a later observation of the same bytes superseded, that one current, moves to it. Every other item is
    left as it is, so a changed file or design still fails the caller's freshness check (STALE_OBSERVATION)."""
    items, carried = [], []
    with project_access(project) as root:
        query, _ = check_documents(read_snapshot(root))
        for item in observations:
            artifact = query.artifacts.get(item['artifactId'])
            try:
                records = observation_records(root, item['artifactId'])
            except ArtifactObservationError:
                records = []
            before = next((r for r in records if r['id'] == item['observationId']), None)
            if artifact is None or before is None:
                items.append(item)
                continue
            latest = records[-1]
            found = observation_status(root, query, artifact['id'], latest)
            if latest['id'] != before['id']:
                if found['state'] == 'current' and latest['request']['file'] == before['request']['file']:
                    item = {'artifactId': artifact['id'], 'observationId': latest['id']}
                    carried.append(artifact['path'])
            elif found['staleReasons'] == ['artifact_changed']:
                try:
                    record = _observe(root, query, artifact, records, None)
                except (ArtifactObservationError, FingerprintError):
                    record = None
                if record is not None:
                    item = {'artifactId': artifact['id'], 'observationId': record['id']}
                    carried.append(artifact['path'])
            items.append(item)
    return items, carried


def get_artifact_status(project, artifact_id):
    _identifier(artifact_id)
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        records = observation_records(root, artifact_id)
        latest = records[-1] if records else None
        return deepcopy({'artifactId': artifact_id, 'artifact': query.artifacts.get(artifact_id),
                         **observation_status(root, query, artifact_id, latest),
                         'latestRecord': latest, 'records': records,
                         'validationAuthority': 'bytes_only'})
