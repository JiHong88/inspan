"""Whole-design status figures shared by the GUI overview and the design-status report.

Every value is a Core result (validation, quality, impact, observations, drift, test
runs, history and, for the report only, open items) counted over one snapshot; nothing here judges whether the
design is right. The caller holds the read gate (`project_access(mode='read')`). Drift, test
runs and open items take the snapshot read here (`drift_from`, `runs_from`, `open_items_from`); history
reads its own journals under the same re-entered gate, so no writer can change anything in between.
"""
from collections import Counter, defaultdict

from ..core.artifact_observation import ArtifactObservationError, observation_records, observation_status
from ..core.conflict_record import conflict_index
from ..core.content_validation import ContentValidator
from ..core.query import ModelQuery
from .design_quality import quality_documents
from ..core.apply_engine import ApplyError, check_documents
from ..code.drift import drift_from
from ..code.git_read import GitError
from .graph_layout import LAYERS
from ..core.graph_traversal import confirmed_dependencies, cycle_trails
from ..core.history import HistoryError, HistoryQuery
from ..code.implementation_check import DEFAULT_LAYERS, node_coverage
from ..core.model_store import StoreError, snapshot_hash
from .open_items import open_items_from
from ..code.test_runs import TestRunError, runs_from
from ..core.validate import check_snapshot, compact_detached

EDGE_TYPES = ('depends_on', 'implements', 'verifies', 'constrained_by', 'related_to')
EDGE_STATUSES = ('confirmed', 'suggested', 'rejected')
LIFECYCLES = ('draft', 'review', 'approved', 'deprecated')
OBSERVATION_STATES = ('current', 'changed', 'unobserved', 'missing', 'unreadable', 'unreadable_history')
DEFAULT_OPTIONS = {'topImpact': 10, 'recentChanges': 20, 'drift': True}
READ_ERRORS = (ValueError, KeyError, TypeError, OSError)


def options(top_impact=None, recent_changes=None, drift=None):
    """Checked report options; defaults fill what is not given."""
    value = dict(DEFAULT_OPTIONS)
    for key, given in (('topImpact', top_impact), ('recentChanges', recent_changes)):
        if given is not None:
            if type(given) is not int or not 1 <= given <= 100:
                raise ValueError(f'{key} must be an integer 1..100')
            value[key] = given
    if drift is not None:
        if not isinstance(drift, bool):
            raise ValueError('drift must be true or false')
        value['drift'] = drift
    return value


def _compact(node):
    """The Node's identity and state; a former key (keyAliases, from a rekey repair) only when it has one."""
    compact = {key: node[key] for key in ('id', 'key', 'layer', 'type', 'title', 'revision', 'lifecycle')}
    if node.get('keyAliases'):
        compact['keyAliases'] = list(node['keyAliases'])
    return compact


def _layer(layer):
    return layer if layer in LAYERS else 'other'


def _layers(query):
    by_layer = defaultdict(list)
    for node in query.nodes.values():
        by_layer[_layer(node['layer'])].append(node)
    incoming, outgoing, flows = Counter(), Counter(), Counter()
    for edge in query.edges.values():
        if edge['status'] != 'confirmed' or not {edge['from'], edge['to']} <= query.nodes.keys():
            continue
        a, b = _layer(query.nodes[edge['from']]['layer']), _layer(query.nodes[edge['to']]['layer'])
        if a != b:
            outgoing[a] += 1
            incoming[b] += 1
            flows[(a, b)] += 1
    order = list(LAYERS) + (['other'] if by_layer.get('other') else [])
    layers = []
    for layer in order:
        nodes = sorted(by_layer.get(layer, []), key=lambda n: (n['key'], n['id']))
        lifecycle = Counter(n['lifecycle'] for n in nodes)
        layers.append({'layer': layer, 'count': len(nodes),
                       'lifecycle': {name: lifecycle[name] for name in LIFECYCLES if lifecycle[name]},
                       'incoming': incoming[layer], 'outgoing': outgoing[layer],
                       'nodes': [_compact(n) for n in nodes]})
    return layers, [{'from': a, 'to': b, 'confirmed': n} for (a, b), n in sorted(flows.items())]


def _relations(query):
    table = {t: {s: 0 for s in EDGE_STATUSES} for t in EDGE_TYPES}
    watched = 0
    touched = set()
    for edge in query.edges.values():
        table.setdefault(edge['type'], {s: 0 for s in EDGE_STATUSES})[edge['status']] += 1
        watched += bool(edge.get('watchPaths'))
        if edge['status'] != 'rejected':
            touched.update((edge['from'], edge['to']))
    isolated = sorted((n for nid, n in query.nodes.items() if nid not in touched), key=lambda n: (n['key'], n['id']))
    suggested = sorted((e for e in query.edges.values() if e['status'] == 'suggested'), key=lambda e: e['id'])
    totals = {s: sum(row[s] for row in table.values()) for s in EDGE_STATUSES}
    return {'byType': table, 'totals': totals,
            'watchPaths': {'withPaths': watched, 'total': len(query.edges)},
            'isolated': [_compact(n) for n in isolated],
            'suggested': [{key: e[key] for key in ('id', 'from', 'to', 'type', 'reason')} for e in suggested]}


def _impact(query, top):
    rows = []
    for nid, node in query.nodes.items():
        found = query.impact(nid, include_edge_ids=False)
        if found:
            rows.append({**_compact(node), 'candidates': len(found), 'maxDepth': max(i['depth'] for i in found)})
    rows.sort(key=lambda r: (-r['candidates'], r['key'], r['id']))
    return {'items': rows[:top], 'withCandidates': len(rows), 'more': max(0, len(rows) - top),
            'basis': 'confirmed, non-related_to Edges (suggested excluded)'}


def _content_schemas(query):
    validator = ContentValidator(query.config)
    missing = [n for n in query.nodes.values() if validator.validate(n)[0]['status'] == 'unverified']
    missing.sort(key=lambda n: (n['key'], n['id']))
    return {'withoutSchema': len(missing), 'nodes': [_compact(n) for n in missing]}


def _observations(root, query, warnings):
    """(rows of every registered file, counts by state)."""
    items = []
    for artifact in sorted(query.artifacts.values(), key=lambda a: (a['path'], a['id'])):
        unread = sorted(b['nodeId'] for b in artifact['bindings'] if b['nodeId'] not in query.nodes)
        if unread:  # the design baseline includes a Node that cannot be read: no state to compare
            warnings.append(f'observation of {artifact["path"]} is not shown (bound to broken or missing Node {unread[0]})')
            items.append({'artifactId': artifact['id'], 'path': artifact['path'], 'state': 'unreadable',
                          'staleReasons': ['BROKEN_NODE_REFERENCE'], 'units': len(artifact.get('units', []))})
            continue
        try:
            records = observation_records(root, artifact['id'])
            state = observation_status(root, query, artifact['id'], records[-1] if records else None)
            items.append({'artifactId': artifact['id'], 'path': artifact['path'], 'state': state['state'],
                          'staleReasons': state['staleReasons'], 'units': len(artifact.get('units', []))})
        except ArtifactObservationError as exc:
            warnings.append(f'observation history of {artifact["path"]} is unreadable ({exc.code})')
            items.append({'artifactId': artifact['id'], 'path': artifact['path'], 'state': 'unreadable_history',
                          'staleReasons': [exc.code], 'units': len(artifact.get('units', []))})
    counts = Counter(item['state'] for item in items)
    return items, {state: counts[state] for state in OBSERVATION_STATES if counts[state]}


def _test_runs(root, query, checked, warnings):
    latest = {}
    try:
        if isinstance(checked, Exception):
            raise checked
        listed = runs_from(root, checked)
    except (TestRunError, *READ_ERRORS) as exc:
        warnings.append(f'test runs are not shown ({getattr(exc, "code", type(exc).__name__)})')
        return None
    runs = listed['items']
    warnings.extend(f"test run {issue['path']} is unreadable ({issue['code']})" for issue in listed['issues'])
    for item in runs:  # newest first
        for nid in item['record']['request']['nodeIds']:
            if nid in query.nodes and nid not in latest:
                record = item['record']
                latest[nid] = {'runId': record['id'], 'outcome': record['outcome'], 'freshness': item['freshness'],
                               'finishedAt': record['request']['finishedAt'],
                               'command': record['request']['command']['argv'],
                               'changeSetId': record['request'].get('changeSetId')}
    return {'records': len(runs), 'latest': latest, 'attestation': 'session_reported'}


def _drift(root, snapshot, checked, enabled, warnings):
    if not enabled:
        return {'status': 'not_checked', 'reason': 'disabled by option'}
    try:
        if isinstance(checked, Exception):
            raise checked
        report = drift_from(root, snapshot, checked)
    except (GitError, *READ_ERRORS) as exc:
        warnings.append(f'drift is not shown ({getattr(exc, "code", type(exc).__name__)})')
        return {'status': 'not_checked', 'reason': str(exc)}
    kinds = Counter(item['kind'] for item in report['items'])
    return {'status': report['status'], 'git': report['scope']['git'], 'summary': report['summary'],
            'byKind': dict(sorted(kinds.items())),
            'units': {key: value for key, value in report['units'].items() if key != 'files'},
            'items': [{key: item.get(key) for key in ('kind', 'severity', 'path', 'artifactId', 'nodeIds', 'unit')}
                      for item in report['items']]}


def _final(snapshot, checked):
    """The checked model (`check_documents`, a confirmed cycle is only a warning) drift, test runs and open items read, or the error that refused it."""
    try:
        if checked.errors:
            raise ApplyError('INVALID_MODEL', f'structural validation failed ({len(checked.errors)} errors); run inspan validate')
        return check_documents(snapshot, checked)[0]
    except (ValueError, KeyError, TypeError) as exc:
        return exc


def _implementation(root, snapshot, query, checked, enabled_drift, warnings, observed):
    """`checked` is `_final`'s result: the checked model, or the error its sections report. `observed` is
    `_observations`' (rows, counts)."""
    settings = query.config.get('implementation', {})
    layers = list(settings.get('layers', DEFAULT_LAYERS))
    files, counts = observed
    # A dead or stale file (Artifact condition) is not code or tests for its Nodes; a suggested binding counts here,
    # but not in a managed project (Config implementation.managed), as implementation-check and open-items judge it.
    coverage = node_coverage(query, layers, confirmed_only=settings.get('managed') is not None)
    runs = _test_runs(root, query, checked, warnings)
    nodes = []
    for node in sorted(query.nodes.values(), key=lambda n: (n['layer'], n['key'], n['id'])):
        links = coverage[node['id']]
        row = {**_compact(node), 'implements': links['implements'], 'verifies': links['verifies'],
               'implementationLayer': links['expects']['implements']}
        if node['layer'] == 'L6':
            row['latestTestRun'] = (runs or {}).get('latest', {}).get(node['id'])
        nodes.append(row)
    in_layers = [n for n in nodes if n['implementationLayer']]
    specs = [n for n in nodes if n['layer'] == 'L6']
    drift = _drift(root, snapshot, checked, enabled_drift, warnings)
    return {
        'layers': layers,
        'artifacts': {'files': len(query.artifacts), 'units': sum(len(a.get('units', [])) for a in query.artifacts.values()),
                      'filesWithUnits': sum(bool(a.get('units')) for a in query.artifacts.values())},
        'observations': {'counts': counts, 'files': files},
        'coverage': {'implementationNodes': len(in_layers),
                     'withImplements': sum(bool(n['implements']) for n in in_layers),
                     'specNodes': len(specs), 'specsWithVerifies': sum(bool(n['verifies']) for n in specs),
                     # A run counts only while the spec still has live test code (a run before a stale mark does not).
                     'specsWithPassingRun': sum(bool(n['verifies']) and bool(n.get('latestTestRun'))
                                                and n['latestTestRun']['outcome'] == 'passed'
                                                and n['latestTestRun']['freshness'] == 'current' for n in specs)},
        'nodes': nodes,
        'drift': drift,
        'testRuns': None if runs is None else {k: runs[k] for k in ('records', 'attestation')},
        'units': drift.pop('units', {'status': 'not_checked', 'reason': drift.get('reason', 'drift not available')}),
    }


def _open_items(root, checked, files, enabled_drift, warnings):
    """`inspan open-items` on the same snapshot (open_items_from), with the observation states read above
    (`files`: their rows).

    Without drift (`--no-drift`) the implementation category is `not_checked` (no Git reads). A model the final
    checks refuse, or history that cannot be read, gives {status: not_checked, reason} and a warning, as drift."""
    try:
        if isinstance(checked, Exception):
            raise checked
        return open_items_from(root, checked, implementation=enabled_drift, observations=files)
    except (GitError, *READ_ERRORS) as exc:
        warnings.append(f'open items are not shown ({getattr(exc, "code", type(exc).__name__)})')
        return {'status': 'not_checked', 'reason': str(exc)}


def rests_on_reach(query, statuses):
    """What a Node rests on, transitively: `reach(node_id, via=None)` over the Edges of `query`, read once.

    It follows the Edges whose status is in `statuses`, whose type is not related_to and whose `to` is a
    Node of the snapshot, from `from` to `to` (the Node depends on / implements / verifies / is
    constrained by `to`), breadth first, the ends of each Node's Edges in ID order. `reach` gives the set
    of Node IDs reached, never with the Node itself; a dict passed as `via` is filled with {reached Node:
    the Node it was reached from}, in the order reached. `_traces` asks it with confirmed Edges only, as
    impact follows them; the GUI's upward reach asks it with ('confirmed',) and ('confirmed', 'suggested').
    """
    outgoing = defaultdict(list)
    for edge in query.edges.values():
        if edge['status'] in statuses and edge['type'] != 'related_to' and edge['to'] in query.nodes:
            outgoing[edge['from']].append(edge['to'])

    def reach(node_id, via=None):
        seen, queue = {node_id}, [node_id]
        while queue:
            current = queue.pop(0)
            for target in sorted(outgoing[current]):
                if target not in seen:
                    seen.add(target)
                    queue.append(target)
                    if via is not None:
                        via[target] = current
        seen.discard(node_id)
        return seen

    return reach


def _traces(query, implementation):
    """For each L6 feature: what it rests on (per layer) and where it ends (code, tests).

    "Rests on" follows confirmed, non-related_to Edges outward from the feature (the feature
    depends on / implements / is constrained by them), transitively, like a dependency chain
    read from L6 back to L0 (`rests_on_reach`). Suggested Edges are left out, as in impact.
    """
    reach = rests_on_reach(query, ('confirmed',))
    rows = {n['id']: n for n in implementation['nodes']}
    features = sorted((n for n in query.nodes.values() if n['layer'] == 'L6'), key=lambda n: (n['key'], n['id']))
    traces, used = [], set()
    for feature in features:
        seen = reach(feature['id'])
        by_layer = defaultdict(list)
        for nid in seen:
            by_layer[_layer(query.nodes[nid]['layer'])].append(nid)
        upstream = {layer: sorted(ids, key=lambda nid: (query.nodes[nid]['key'], nid)) for layer, ids in by_layer.items()}
        used.update(seen)
        row = rows.get(feature['id'], {})
        traces.append({**_compact(feature), 'upstream': upstream, 'implements': row.get('implements', []),
                       'verifies': row.get('verifies', []), 'latestTestRun': row.get('latestTestRun')})
    return {'features': traces, 'nodes': {nid: _compact(query.nodes[nid]) for nid in sorted(used)},
            'basis': 'confirmed, non-related_to Edges from each L6 Node, transitively'}


def _recent(root, limit, warnings):
    try:
        page = HistoryQuery(root).list_changes(limit=limit)
    except (HistoryError, StoreError) as exc:
        warnings.append(f'recent changes are not shown ({getattr(exc, "code", "STORE_ERROR")})')
        return None
    items = [{'changeSetId': i['changeSetId'], 'status': i['status'], 'executionStatus': i['executionStatus'],
              'createdAt': i['createdAt'], 'occurredAt': i['occurredAt'], 'trigger': i['trigger'],
              'approvedBy': (i.get('approval') or {}).get('approvedBy'), 'operations': len(i['operations'])}
             for i in page['items']]
    return {'items': items, 'total': page['total']}


def _broken(query):
    """Broken and detached records, or None for a healthy store (the figures then stay as before)."""
    if not query.broken and not query.detached:
        return None
    by_kind = Counter(entry['entity'] for entry in query.broken)
    return {'count': len(query.broken), 'byKind': dict(sorted(by_kind.items())),
            'items': [{key: value for key, value in entry.items() if key != 'byteHash'} for entry in query.broken],
            'detached': [compact_detached(item) for item in query.detached.values()]}


def collect(root, snapshot, opts=None, checked=None, *, with_open_items=False):
    """All overview figures for one snapshot. The caller holds the read gate on `root`.

    `checked` is a check_snapshot result of the same bytes (the GUI cache); it saves a validation.
    Broken records are left out of every figure and listed under `broken` (only when there are any).
    `with_open_items` adds `openItems` (`inspan open-items` on the same snapshot): the design-status report
    shows it, the GUI Overview does not and does not read it.
    """
    opts = opts or dict(DEFAULT_OPTIONS)
    warnings = []
    if checked is None:
        checked = check_snapshot(dict(sorted(snapshot.items())))
    quality = quality_documents(snapshot, checked=checked)
    validation = quality['validation']
    query = ModelQuery.from_snapshot(snapshot, checked)
    layers, flows = _layers(query)
    relations = _relations(query)
    cycles = [[query.nodes[nid]['key'] if nid in query.nodes else nid for nid in trail]
              for trail, _ in cycle_trails(confirmed_dependencies(query.edges.values()), sorted(query.nodes))]
    findings = Counter(item['severity'] for item in quality['findings'])
    schemas = _content_schemas(query)
    config = query.config
    final = _final(snapshot, checked)  # drift, test runs and open items need the checked model
    files, counts = _observations(root, query, warnings)
    implementation = _implementation(root, snapshot, query, final, opts['drift'], warnings, (files, counts))
    open_items = _open_items(root, final, files, opts['drift'], warnings) if with_open_items else None
    broken = _broken(query)
    disputed = conflict_index(query.nodes)  # open conflict records by the Nodes they name (anchor and nodeIds)
    return {
        'snapshotHash': snapshot_hash(snapshot),
        'options': opts,
        'project': {'name': config['project']['name'], 'approvalMode': config['approval']['defaultMode']},
        'counts': {'nodes': len(query.nodes), 'edges': len(query.edges), 'views': len(query.views),
                   'artifacts': len(query.artifacts), 'trash': len(query.trash)},
        'validation': {'status': 'failed' if validation['errors'] else 'passed', 'errors': validation['errors'],
                       'warnings': validation['warnings']},
        'layers': layers,
        'layerFlows': flows,
        'relations': relations,
        'impact': _impact(query, opts['topImpact']),
        'checks': {'validationErrors': len(validation['errors']),
                   'validationWarnings': len(validation['warnings']),
                   'isolatedNodes': len(relations['isolated']), 'cycles': cycles,
                   # open conflict records (content.x-conflicts) and the Nodes they name: only when there are any
                   **({'openConflicts': sum(anchor == nid for nid, entries in disputed.items() for anchor, _ in entries)}
                      if disputed else {}),
                   'qualityFindings': {s: findings[s] for s in ('warning', 'info')},
                   'nodesWithoutContentSchema': schemas['withoutSchema']},
        'contentSchemas': schemas,
        **({'conflicts': {'nodes': [_compact(query.nodes[nid]) for nid in sorted(disputed)]}} if disputed else {}),
        'quality': {'status': quality['status'], 'ruleSetVersion': quality['ruleSetVersion'],
                    'findings': quality['findings'],
                    **{key: quality[key] for key in ('reason', 'brokenRecordCount') if key in quality}},
        'implementation': implementation,
        'traces': _traces(query, implementation),
        **({'openItems': open_items} if with_open_items else {}),
        'recentChanges': _recent(root, opts['recentChanges'], warnings),
        'warnings': warnings,
        **({'broken': broken} if broken else {}),
    }
