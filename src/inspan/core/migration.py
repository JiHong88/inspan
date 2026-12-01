"""Journal-authorized code migration settings, progress and cutover measurements."""
from copy import deepcopy
from pathlib import PurePosixPath
import re

from .inferred_record import read_inferred, standing
from .skeleton import fills, node_slot, read_skeleton, uncovered_files

FIELD = 'migration'
DEFAULT_GATE = {'maxEstimateRatio': 0.10, 'maxEstimateRatioL0L2': 0, 'maxOutsideSkeletonRatio': 0.05,
                'minFileCoverage': 0.98, 'minSlotFill': 1.0, 'maxNonBlockingQuestions': 20,
                'maxQualityWarnings': {'node.duplicate_title': 10, 'node.term_avoided': 0, 'skeleton.slot_overfilled': 0},
                'auditSize': 30, 'maxAuditFails': 0}
PROGRESS = ('legacy', 'in_progress', 'migrated', 'unbound')
PROGRESS_RELATIONS = ('implements', 'consumes', 'follows', 'deviates')
AUDIT_DRIFT = 0.10


def configured(config):
    return (config or {}).get(FIELD)


def effective(root, snapshot):
    from .ai_decisions import journaled_config
    return configured(journaled_config(root, snapshot))


def normalize_root(text):
    if not isinstance(text, str):
        raise ValueError('legacy root must be a relative application folder')
    path = text.replace('\\', '/')
    while path.startswith('./'):
        path = path[2:]
    if path.startswith('/') or re.match(r'^[A-Za-z]:', path):
        raise ValueError('legacy root must be relative to the application')
    parts = (path[:-1] if path.endswith('/') else path).split('/')
    if any(part in ('', '.', '..', '.inspan') for part in parts):
        raise ValueError('legacy root cannot contain empty segments, dot segments or .inspan')
    return '/'.join(parts) + '/'


def under(path, roots):
    return isinstance(path, str) and not path.startswith('/') and any(path.startswith(root) for root in roots)


def _paths(query):
    paths = {key: set() for key, node in query.nodes.items() if node.get('lifecycle') != 'deprecated'}
    for artifact in query.artifacts.values():
        for binding in artifact.get('bindings', []):
            key = binding.get('nodeId')
            if key in paths and binding.get('relation') in PROGRESS_RELATIONS:
                paths[key].add(artifact['path'])
    return paths


def _progress(paths, roots):
    if not paths:
        return 'unbound'
    legacy = {under(path, roots) for path in paths}
    return 'in_progress' if len(legacy) > 1 else 'legacy' if True in legacy else 'migrated'


def node_progress(query, roots):
    return {key: _progress(paths, roots) for key, paths in sorted(_paths(query).items())}


def _slots(query):
    sk = read_skeleton(query.nodes)
    domains = {value['nodeId']: slot for slot, value in sk.domains.items()} if sk else {}
    return {key: node_slot(node) or domains.get(key) or 'node:' + key for key, node in query.nodes.items()}


def slot_progress(query, roots):
    slots, paths, grouped = _slots(query), _paths(query), {}
    for key in sorted(paths):
        group = grouped.setdefault(slots[key], {'nodeIds': [], 'paths': set()})
        group['nodeIds'].append(key)
        group['paths'].update(paths[key])
    return {slot: {'progress': _progress(value['paths'], roots), 'nodeIds': value['nodeIds']} for slot, value in sorted(grouped.items())}


def split_lag(items, query, settings):
    if settings is None:
        return list(items), {}
    roots, slots = settings['legacyRoots'], _slots(query)
    progress, ordinary, legacy = node_progress(query, roots), [], {}
    for item in items:
        key, keep = item['nodeId'], []
        for term in item.get('terms', []):
            legacy_only = term.get('state', 'vanished') == 'vanished' and term.get('lastSeenPaths') and all(under(path, roots) for path in term['lastSeenPaths'])
            if legacy_only and progress.get(key, 'unbound') != 'migrated':
                legacy.setdefault(slots.get(key, 'node:' + key), []).append((key, deepcopy(term)))
            elif term.get('state') == 'now_missing' and progress.get(key, 'unbound') != 'migrated':
                continue
            else:
                keep.append(deepcopy(term))
        if keep:
            ordinary.append({**item, 'terms': keep})
    return ordinary, legacy


def scan_origin_ids(query, history):
    from .change_review import reverted_ids
    changes = history.committed_changes()
    records = {entry['record']['id']: entry['record'] for entry in changes}
    reverted = reverted_ids(records)
    result = {}
    for entry in reversed(changes):
        change = entry['record']
        if change['id'] in reverted:
            continue
        for op in change.get('operations', []):
            if op.get('entity') != 'node' or op.get('action') != 'create':
                continue
            key = op.get('targetId')
            if key not in query.nodes or query.nodes[key].get('lifecycle') == 'deprecated':
                continue
            if any(isinstance(ref, str) and ref.split() and ref.split()[0].startswith(('scan:', 'skeleton:')) for ref in op.get('sourceRefs', [])):
                result[key] = op
    return result


def metrics(query, history, settings, *, report_categories, quality_findings, coverage):
    gate = settings['gate']
    nodes = {key: node for key, node in query.nodes.items() if node.get('lifecycle') != 'deprecated'}
    sk, result = read_skeleton(nodes), {}
    def count(name, value, limit, *, numerator=None, denominator=None, minimum=False):
        item = {'value': value, 'limit': limit, 'status': 'exceeded' if (value < limit if minimum else value > limit) else 'within'}
        if numerator is not None:
            item.update(numerator=numerator, denominator=denominator)
        result[name] = item
    def ratio(name, numerator, denominator, limit, minimum=False):
        count(name, numerator / denominator if denominator else 0, limit, numerator=numerator, denominator=denominator, minimum=minimum)
    estimated = {key for key, node in nodes.items() if standing(node) == 'estimate'}
    high = {key for key, node in nodes.items() if node.get('layer') in ('L0', 'L1', 'L2')}
    ratio('estimateRatio', len(estimated), len(nodes), gate['maxEstimateRatio'])
    ratio('estimateRatioL0L2', len(estimated & high), len(high), gate['maxEstimateRatioL0L2'])
    skeleton_nodes = {sk.root_id, *[domain['nodeId'] for domain in sk.domains.values()]} if sk else set()
    origin = set(scan_origin_ids(query, history)) - skeleton_nodes
    ratio('outsideSkeletonRatio', sum(node_slot(nodes[key]) is None for key in origin), len(origin), gate['maxOutsideSkeletonRatio'])
    if coverage is None:
        result['fileCoverage'] = {'status': 'skipped'}
    elif isinstance(coverage, dict):
        result['fileCoverage'] = deepcopy(coverage)
    else:
        paths = sorted(set(coverage))
        covered = len(paths) - len(uncovered_files(sk, paths)) if sk else 0
        ratio('fileCoverage', covered, len(paths), gate['minFileCoverage'], True)
    slots = fills(sk, nodes) if sk else {}
    ratio('slotFill', sum(bool(ids) for ids in slots.values()), len(slots), gate['minSlotFill'], True)
    nonblocking = sum(record['state'] == 'open' and record.get('blocking') is False for node in nodes.values() for record in read_inferred(node))
    nonblocking += sum(item.get('blocking') is False and item.get('state') in ('open', 'carried') for item in report_categories.get('questions', {}).get('items', []))
    count('nonBlockingQuestions', nonblocking, gate['maxNonBlockingQuestions'])
    for rule, limit in gate['maxQualityWarnings'].items():
        count('quality:' + rule, sum(item['ruleId'] == rule for item in quality_findings), limit)
    result['aiResolvedEstimates'] = {'value': sum(any(record['state'] == 'resolved' and str(record.get('resolution', {}).get('decidedBy', '')).startswith('ai:') for record in read_inferred(node)) for node in nodes.values())}
    return result


def threshold_rows(metrics, settings):
    rows = []
    for name, item in metrics.items():
        if item.get('status') == 'not_checked':
            rows.append({'kind': 'metric_not_checked', 'metric': name, 'reason': item.get('reason', 'not checked'),
                         'next': 'inspan open-items --fail-on cutover --ledger <ledger>'})
        elif item.get('status') == 'exceeded':
            command = ('inspan quality' if name.startswith('quality:') else 'inspan open-items --category ' +
                       ('estimates' if name.startswith('estimate') else 'questions,estimates' if name == 'nonBlockingQuestions' else 'scan'))
            rows.append({'kind': 'threshold', 'metric': name, **{key: item[key] for key in ('value', 'limit', 'numerator', 'denominator') if key in item}, 'next': command})
    return rows
