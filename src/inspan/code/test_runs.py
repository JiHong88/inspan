"""Session-reported test runs bound to current observations of registered test code.

Re-runnable test code registered with `verifies` is the primary evidence; a test-run record
adds "this command was run with this result" as reported by the session (attestation
`session_reported`). Core never runs the command. A record is accepted only while every
listed test file's latest observation is current, and only for Nodes that test code verifies.
Records live in `test-runs/`, outside the design snapshot, so they never change a prepared
Apply. Permanent Node erasure deletes records that name the Node. A record that cannot be read is listed
as an issue and the other records are still read. `summary.failures` (optional) names the tests that failed as the
session reports them, never parsed from test output. The only thing read from output is the pass/fail/skip
count of a runner's own summary line (`parse_counts`, for `finish`/`fix --output`), and None when no summary
adds up. `node_test_states` reads each Node's latest run and
whether it regressed (open-items `tests`).
"""
from copy import deepcopy
from datetime import datetime
import re
import uuid

from ..core.apply_engine import check_documents
from ..core.artifact_observation import ArtifactObservationError, observation_records, observation_status
from ..core.resources import SCHEMA_VERSION, bundled_validator, schema_messages
from ..core.history import HistoryQuery
from ..core.model_store import (atomic_write, decode_json, document_hash, encode_json, project_access, read_snapshot,
                                safe_path, time_order)
from ..core.record_order import ordered, recorded_at


class TestRunError(ValueError):
    __test__ = False  # not a unittest case despite the name

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    def as_dict(self):
        return {'code': self.code, 'message': str(self)}


def _validate(value, part):
    messages = schema_messages(bundled_validator('test-run.schema.json', part), value)
    if messages:
        raise TestRunError('INVALID_TEST_RUN', '; '.join(messages))


def _outcome(run):
    if run['exitCode'] != 0:
        return 'failed'
    summary = run.get('summary')
    if summary is not None and summary['passed'] + summary['failed'] == 0:
        return 'no_tests'
    return 'passed'


def _instant(value):
    """RFC 3339 to an aware datetime on Python 3.10+, whatever the fraction length."""
    text = re.sub(r'\.\d+', '', value.upper()).replace('Z', '+00:00')
    return datetime.fromisoformat(text)


def _coverage_design_hash(root, change_set_ids):
    """Conservative canonical-design fingerprint; runtime evidence never changes it."""
    documents = {path: decode_json(raw) for path, raw in read_snapshot(root).items()}
    return document_hash({path: value for path, value in documents.items()
                          if not path.startswith('changes/') or value.get('id') in change_set_ids})


def prepare_test_coverage(root, query, change_set_ids, observations, extra=()):
    """Freeze explicit committed scopes before the host runs tests, under the caller's gate.

    Every live changed Node needs confirmed test coverage. All registered, unconditioned source/test files
    bound to those Nodes must have been observed by this preparation. No semantic review is inferred here.
    """
    ids = sorted(set(change_set_ids))
    nodes = set(extra)
    for change_id in ids:
        trace = HistoryQuery(root).trace(change_id)
        if trace['executionStatus'] != 'committed':
            raise TestRunError('INVALID_TEST_RUN', f'ChangeSet is not committed: {change_id}')
        nodes.update(op['targetId'] for op in trace['changeSet']['operations']
                     if op.get('entity') == 'node' and op.get('action') != 'delete'
                     and op['targetId'] in query.nodes)
    if not nodes:
        raise TestRunError('INVALID_TEST_RUN', 'shared test coverage needs live changed Nodes')
    node_ids, artifact_ids = run_targets(query, None, sorted(nodes))
    required = {a['id'] for a in query.artifacts.values() if 'condition' not in a
                and any(b['nodeId'] in nodes for b in a['bindings'])} | set(artifact_ids)
    observed = {item['artifactId']: item for item in observations}
    missing = sorted(required - observed.keys())
    if missing:
        raise TestRunError('STALE_OBSERVATION', f'{query.artifacts[missing[0]]["path"]} was not observed before '
                           'the shared run; compare it with the settled design and acknowledge that review first')
    frozen = [observed[aid] for aid in sorted(required)]
    if not observations_fresh(root, query, frozen):
        raise TestRunError('STALE_OBSERVATION', 'shared test coverage needs current source and test observations')
    return {'changeSetIds': ids, 'nodeIds': node_ids, 'artifactIds': artifact_ids,
            'observations': deepcopy(frozen), 'designHash': _coverage_design_hash(root, ids)}


def coverage_fresh(root, query, coverage):
    """Frozen model/bindings and all source/test observations still describe this execution's inputs."""
    return (_coverage_design_hash(root, coverage['changeSetIds']) == coverage['designHash']
            and observations_fresh(root, query, coverage['observations']))


def _check_coverage(root, query, run):
    coverage = run.get('coverage')
    if coverage is None:
        return
    if run.get('changeSetId') not in coverage['changeSetIds']:
        raise TestRunError('INVALID_TEST_RUN', 'shared coverage must include the primary ChangeSet')
    if (sorted(run['nodeIds']) != coverage['nodeIds'] or sorted(run['artifactIds']) != coverage['artifactIds']):
        raise TestRunError('INVALID_TEST_RUN', 'the run cannot change its frozen Node or test-file coverage')
    if not coverage_fresh(root, query, coverage):
        raise TestRunError('STALE_OBSERVATION', 'shared run inputs or design changed after preparation; prepare '
                           'the complete scope again and run fresh tests')
    for change_id in coverage['changeSetIds']:
        change = HistoryQuery(root).trace(change_id)['changeSet']
        if time_order(change['appliedAt'], '') > time_order(run['startedAt'], ''):
            raise TestRunError('INVALID_TEST_RUN', 'a covered ChangeSet was applied after this run started')
    for item in coverage['observations']:
        observed = observation_records(root, item['artifactId'])[-1]
        if time_order(observed['recordedAt'], '') > time_order(run['startedAt'], ''):
            raise TestRunError('INVALID_TEST_RUN', 'shared coverage must be observed before the run starts')
    expected = prepare_test_coverage(root, query, coverage['changeSetIds'], coverage['observations'],
                                     extra=coverage['nodeIds'])
    if expected != coverage:
        raise TestRunError('INVALID_TEST_RUN', 'shared coverage omits a changed Node, binding or observed file')
    if not run.get('summary') or run['summary']['skipped']:
        raise TestRunError('INVALID_TEST_RUN', 'shared coverage needs test counts with no skipped tests')


def _check_run(root, query, run):
    """Semantic checks of a run report. Returns the current observation list."""
    if _instant(run['finishedAt']) < _instant(run['startedAt']):
        raise TestRunError('INVALID_TEST_RUN', 'finishedAt is before startedAt')
    summary = run.get('summary')
    if summary and run['exitCode'] == 0 and (summary['failed'] or summary.get('failures')):
        raise TestRunError('INVALID_TEST_RUN', 'exit code 0 cannot report failed tests')
    _check_coverage(root, query, run)
    if 'changeSetId' in run:
        trace = HistoryQuery(root).trace(run['changeSetId'])
        if trace['executionStatus'] != 'committed':
            raise TestRunError('INVALID_TEST_RUN', f'ChangeSet is not committed: {run["changeSetId"]}')
    missing = [n for n in run['nodeIds'] if n not in query.nodes]
    if missing:
        raise TestRunError('INVALID_TEST_RUN', f'unknown Node: {missing[0]}')
    observations, verified, conditioned = [], set(), []
    for artifact_id in run['artifactIds']:
        artifact = query.artifacts.get(artifact_id)
        if artifact is None:
            raise TestRunError('INVALID_TEST_RUN', f'unknown Artifact: {artifact_id}')
        try:
            records = observation_records(root, artifact_id)
        except ArtifactObservationError as exc:
            raise TestRunError('STALE_OBSERVATION', str(exc)) from exc
        latest = records[-1] if records else None
        state = observation_status(root, query, artifact_id, latest)['state']
        if state != 'current':
            raise TestRunError('STALE_OBSERVATION',
                               f'{artifact["path"]} has no current observation ({state}); observe it after the run')
        observations.append({'artifactId': artifact_id, 'observationId': latest['id']})
        # A dead or stale test file (the Artifact's condition) is no longer test code for its Nodes.
        if 'condition' in artifact:
            conditioned.append(f'{artifact["path"]} is marked {artifact["condition"]["state"]}')
            continue
        verified |= {b['nodeId'] for b in artifact['bindings'] if b['relation'] == 'verifies'}
    unverified = [n for n in run['nodeIds'] if n not in verified]
    if unverified:
        raise TestRunError('INVALID_TEST_RUN', f'Node {unverified[0]} is not verified by the listed test code'
                           + (f' ({"; ".join(conditioned)})' if conditioned else ''))
    return observations


def _records(root):
    """(records oldest first, issues): a record that cannot be read is an issue `{path, code, message}`."""
    folder = safe_path(root, 'test-runs')
    if folder.exists() and not folder.is_dir():
        raise TestRunError('INVALID_TEST_RUN', 'test-runs must be a directory')
    records, issues = [], []
    for path in sorted(folder.glob('*.json')) if folder.exists() else []:
        relative = path.relative_to(root)
        try:
            record = decode_json(safe_path(root, relative).read_bytes())
            _validate(record, 'record')
            if path.name != record['id'] + '.json':
                raise TestRunError('INVALID_TEST_RUN', f'test-run record does not match its file: {path.name}')
        except (TestRunError, ValueError, OSError) as exc:
            issues.append({'path': relative.as_posix(), 'code': getattr(exc, 'code', 'INVALID_TEST_RUN'), 'message': str(exc)})
            continue
        records.append(record)
    return ordered(records), issues


def record_test_run(project, run):
    """Validate a session's run report, bind it to the current test-code observations and publish one immutable
    record. The same report against the same observations returns the existing record (`already_recorded`)."""
    run = deepcopy(run)
    _validate(run, 'run')
    with project_access(project) as root:
        query, _ = check_documents(read_snapshot(root))
        request = {'schemaVersion': SCHEMA_VERSION, 'kind': 'test_run_request', **run,
                   'observations': _check_run(root, query, run), 'attestation': 'session_reported'}
        request_hash = document_hash(request)
        records = _records(root)[0]
        for record in records:
            if record['requestHash'] == request_hash:
                return {'status': 'already_recorded', 'record': deepcopy(record)}
        record = {'schemaVersion': SCHEMA_VERSION, 'id': 'tr_' + uuid.uuid4().hex, 'recordedAt': recorded_at(records),
                  'request': request, 'requestHash': request_hash, 'outcome': _outcome(request)}
        atomic_write(safe_path(root, f'test-runs/{record["id"]}.json'), encode_json(record))
        return {'status': 'recorded', 'record': deepcopy(record)}


def observations_fresh(root, query, observations):
    """Whether every `{artifactId, observationId}` is still its file's latest observation and current."""
    for item in observations:
        try:
            records = observation_records(root, item['artifactId'])
        except ArtifactObservationError:
            return False
        latest = records[-1] if records else None
        if latest is None or latest['id'] != item['observationId']:
            return False
        if observation_status(root, query, item['artifactId'], latest)['state'] != 'current':
            return False
    return True


def _freshness(root, query, record):
    """current while every referenced observation is still the latest and current."""
    request = record['request']
    current = observations_fresh(root, query, request['observations'])
    if request.get('coverage'):
        current = current and coverage_fresh(root, query, request['coverage'])
    return 'current' if current else 'stale'


def test_run_evidence(root, query, run_id):
    """{id, nodeIds, outcome, recordedAt, freshness, artifactIds} of the recorded run `run_id`, read under the caller's
    gate: what the observation paths check before a run acknowledges a file (core artifact_observation, `--test-run`).
    An ID that is malformed or names no readable record is TEST_RUN_NOT_EVIDENCE."""
    if not isinstance(run_id, str) or not re.fullmatch(r'tr_[a-f0-9]{32}', run_id):
        raise ArtifactObservationError('TEST_RUN_NOT_EVIDENCE', f'invalid test run ID (tr_ and 32 hex digits): {run_id}')
    try:
        records = _records(root)[0]
    except TestRunError as exc:
        raise ArtifactObservationError('TEST_RUN_NOT_EVIDENCE', str(exc)) from exc
    record = next((item for item in records if item['id'] == run_id), None)
    if record is None:
        raise ArtifactObservationError('TEST_RUN_NOT_EVIDENCE', f'no readable test run record {run_id}')
    request = record['request']
    return {'id': run_id, 'nodeIds': list(request['nodeIds']), 'outcome': record['outcome'],
            'recordedAt': record['recordedAt'], 'freshness': _freshness(root, query, record),
            'artifactIds': list(request['artifactIds'])}


def run_order(item):
    """The order of recorded runs (oldest first): finishedAt, then recordedAt, then ID, as implementation_check reads
    the latest run of a Node. `item` is a runs_from item ({record, freshness}) or a record."""
    record = item.get('record', item)
    return record['request']['finishedAt'], record['recordedAt'], record['id']


def node_test_states(root, query, runs=None):
    """[{nodeId, runId, outcome, finishedAt, regression, lastPassedRunId?, failures?, changeSetId?}] of every live Node
    that at least one readable run names, by Node ID: its latest run (`run_order`), and `regression` true when that run
    did not pass and an earlier run of the Node passed (`lastPassedRunId`: the newest such run). `failures` and
    `changeSetId` are the latest run's own, when it has them. `runs` is a `runs_from` answer the caller already read
    (None: read here)."""
    items = (runs if runs is not None else runs_from(root, query))['items']
    by_node = {}
    for item in sorted(items, key=run_order):
        for node_id in item['record']['request']['nodeIds']:
            if node_id in query.nodes:
                by_node.setdefault(node_id, []).append(item['record'])
    states = []
    for node_id in sorted(by_node):
        history = by_node[node_id]
        latest, request = history[-1], history[-1]['request']
        passed = [record for record in history[:-1] if record['outcome'] == 'passed']
        regression = latest['outcome'] != 'passed' and bool(passed)
        failures = (request.get('summary') or {}).get('failures')
        states.append({'nodeId': node_id, 'runId': latest['id'], 'outcome': latest['outcome'],
                       'finishedAt': request['finishedAt'], 'regression': regression,
                       **({'lastPassedRunId': passed[-1]['id']} if regression else {}),
                       **({'failures': list(failures)} if failures else {}),
                       **({'changeSetId': request['changeSetId']} if 'changeSetId' in request else {})})
    return states


def run_targets(query, change, nodes=None, test_paths=None, extra=()):
    """(nodeIds, artifactIds) of a run report for one committed ChangeSet record `change` (None: a code-only fix,
    with no ChangeSet): the live Nodes it changed, and the `extra` ones (the Nodes a fix bound its files to), that
    registered test code verifies with a confirmed binding (or the `nodes` named), and that test code (or the files
    `test_paths` names). A file with a `condition` is not test code. Each list is sorted; a name outside them is
    INVALID_TEST_RUN, and so is an empty result."""
    changed = {op['targetId'] for op in (change or {}).get('operations', ())
               if op.get('entity') == 'node' and op.get('action') != 'delete'} | set(extra)
    wanted = set(nodes) if nodes else {nid for nid in changed if nid in query.nodes}
    unknown = sorted(n for n in wanted if n not in query.nodes)
    if unknown:
        raise TestRunError('INVALID_TEST_RUN', f'unknown Node: {unknown[0]}')
    files = {}
    for artifact in query.artifacts.values():
        if 'condition' in artifact:
            continue
        verified = {b['nodeId'] for b in artifact['bindings']
                    if b['relation'] == 'verifies' and b.get('status') == 'confirmed'} & wanted
        if verified:
            files[artifact['path']] = (artifact['id'], verified)
    if test_paths:
        unknown = sorted(set(test_paths) - set(files))
        if unknown:
            raise TestRunError('INVALID_TEST_RUN', f'{unknown[0]} is no registered test code confirmed to verify '
                                                   f'these Nodes; test code that does: {", ".join(sorted(files)) or "none"}')
        files = {path: files[path] for path in test_paths}
    covered = set().union(*(nodes for _, nodes in files.values())) if files else set()
    if nodes:
        missing = sorted(wanted - covered)
        if missing:
            raise TestRunError('INVALID_TEST_RUN', f'Node {missing[0]} has no registered test code with a confirmed '
                                                   'verifies binding' + (' among the files named' if test_paths else ''))
    if not covered:
        error = TestRunError('INVALID_TEST_RUN', 'no registered test code verifies a Node this ChangeSet changed '
                                                 'with a confirmed binding: bind the test file (verifies), or name the '
                                                 'Nodes it verifies (--node)')
        error.no_test_code = not nodes and not test_paths  # finish and fix then record no run (not_recorded)
        raise error
    return sorted(covered), sorted(aid for aid, _ in files.values())


# The summaries test runners print: node:test (spec `ℹ pass 3`, TAP `# pass 3`), pytest, unittest, vitest
# (`Tests  1 failed | 5 passed (6)`) and Jest (`Tests:       1 failed, 5 passed, 6 total`).
_ANSI = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')
_NODE_LINE = re.compile(r'^\s*(?:#|\u2139)\s*(tests|suites|pass|fail|cancelled|skipped|todo|duration_ms)\s+[0-9.]+\s*$')
_PYTEST_LINE = re.compile(r'^=+ (.*\bin [0-9.]+s.*) =+\s*$')
_PYTEST_COUNT = re.compile(r'(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)')
_UNITTEST_RAN = re.compile(r'^Ran (\d+) tests? in ')
_UNITTEST_END = re.compile(r'^(OK|FAILED)(?: \(([^)]*)\))?\s*$')
_VITEST_TESTS = re.compile(r'^\s*Tests\s+(\d.*?)\s+\((\d+)\)\s*$')
_JEST_TESTS = re.compile(r'^\s*Tests:\s+(.*?)\b(\d+) total\s*$')
_RUNNER_COUNT = re.compile(r'^(\d+) (passed|failed|skipped|todo|pending|expected fail)$')
_RUNNER_NAMES = {'passed': 'passed', 'expected fail': 'passed', 'failed': 'failed', 'skipped': 'skipped',
                 'todo': 'skipped', 'pending': 'skipped'}


def _node_block(block):
    if 'pass' not in block and 'fail' not in block:
        return False  # a lone `# tests 3` is no summary
    if 'pass' not in block or 'fail' not in block:
        return None
    return {'passed': block['pass'], 'failed': block['fail'] + block.get('cancelled', 0),
            'skipped': block.get('skipped', 0) + block.get('todo', 0)}


def _pytest(summary):
    counts = {}
    for number, name in _PYTEST_COUNT.findall(summary):
        counts[name.rstrip('s') if name.startswith('error') else name] = int(number)
    if not counts and 'no tests ran' not in summary:
        return None
    return {'passed': counts.get('passed', 0) + counts.get('xpassed', 0),
            'failed': counts.get('failed', 0) + counts.get('error', 0),
            'skipped': counts.get('skipped', 0) + counts.get('xfailed', 0)}


def _unittest(total, detail):
    detail = dict((key.strip(), int(value)) for key, value in
                  (part.split('=') for part in (detail or '').split(',') if '=' in part))
    failed = detail.get('failures', 0) + detail.get('errors', 0) + detail.get('unexpected successes', 0)
    skipped = detail.get('skipped', 0) + detail.get('expected failures', 0)
    # subTest failures and class-level errors are counted apart from the tests Ran counts: no guess then.
    return None if failed + skipped > total else {'passed': total - failed - skipped, 'failed': failed,
                                                  'skipped': skipped}


def _runner(parts, total):
    """vitest's `|` or Jest's `,` parts with their total: None when a part is unknown or they do not add up."""
    counts = {'passed': 0, 'failed': 0, 'skipped': 0}
    for part in parts:
        part = part.strip()
        if not part:
            continue
        found = _RUNNER_COUNT.match(part)
        if not found:
            return None
        counts[_RUNNER_NAMES[found.group(2)]] += int(found.group(1))
    return counts if sum(counts.values()) == total else None


def summaries(text):
    """[counts or None] of every test-run summary in `text`, in order (ANSI colors and carriage returns dropped):
    a summary that does not add up, or names a count Core does not know, is None."""
    lines = _ANSI.sub('', text).replace('\r\n', '\n').replace('\r', '\n').split('\n')
    found, block, ran = [], {}, None

    def close():
        nonlocal block
        if block:
            counts = _node_block(block)
            if counts is not False:
                found.append(counts)
        block = {}

    for line in lines:
        node = _NODE_LINE.match(line)
        if node:
            if node.group(1) in block:
                close()  # a second summary right after the first
            block[node.group(1)] = int(float(node.group(0).split()[-1]))
            continue
        close()
        match = _PYTEST_LINE.match(line)
        if match:
            found.append(_pytest(match.group(1)))
            continue
        match = _UNITTEST_RAN.match(line)
        if match:
            ran = int(match.group(1))
            continue
        match = _UNITTEST_END.match(line)
        if match and ran is not None:
            found.append(_unittest(ran, match.group(2)))
            ran = None
            continue
        match = _VITEST_TESTS.match(line)
        if match:
            found.append(_runner(match.group(1).split('|'), int(match.group(2))))
            continue
        match = _JEST_TESTS.match(line)
        if match:
            found.append(_runner(match.group(1).rstrip().rstrip(',').split(','), int(match.group(2))))
    close()
    return found


def parse_counts(text):
    """{passed, failed, skipped} summed over every summary the test runners printed (one command that runs the web
    tests with vitest and the mobile tests with node:test prints two), or None when none is found or one of them
    does not add up: no guess."""
    found = summaries(text)
    if not found or any(counts is None for counts in found):
        return None
    return {key: sum(counts[key] for counts in found) for key in ('passed', 'failed', 'skipped')}


def list_test_runs(project, change_set_id=None, node_id=None):
    """Recorded runs, newest finish first, each with its present freshness; `issues` lists records that cannot be read."""
    if change_set_id is not None and not re.fullmatch(r'chg_[A-Za-z0-9_-]{3,64}', change_set_id):
        raise ValueError('invalid ChangeSet ID')
    with project_access(project, mode='read') as root:
        return runs_from(root, check_documents(read_snapshot(root))[0], change_set_id, node_id)


def runs_from(root, query, change_set_id=None, node_id=None):
    """list_test_runs on a model the caller already read and checked under the read gate."""
    if node_id is not None:
        query.get_node(node_id)
    records, issues = _records(root)
    items = [{'record': record, 'freshness': _freshness(root, query, record)}
             for record in records
             if (change_set_id is None or record['request'].get('changeSetId') == change_set_id
                 or change_set_id in record['request'].get('coverage', {}).get('changeSetIds', ()))
             and (node_id is None or node_id in record['request']['nodeIds'])]
    items.sort(key=run_order, reverse=True)
    return {'items': items, 'issues': issues, 'attestation': 'session_reported',
            'note': 'Core did not run these commands; records state what the session reported.'}
