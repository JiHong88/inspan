"""Where to look in code for one Node: bound files and units with their evidence level.

The result is a pointer for review, not proof of implementation. Evidence levels:
`observed` when the Artifact's latest observation is current for its bytes and design
context, otherwise `declared`. Observation is file-level even for a unit binding.
No binding means no recorded link, not missing implementation.

Each unit target carries `unitState` from the built-in source scan (found, missing,
not_checked). `related` lists files that import a target file — registered or not, in the
target files' folders when Git is available — as places to look, with `evidence: inferred`.
Each target keeps its binding's relation (implements, verifies, follows, deviates, consumes) and,
for a dead or stale file, the Artifact's `condition`. Rule scope (`appliesTo`) is `rule_scope`.
A Node that an open conflict record names (conflict_record) also carries `openConflicts` and `conflicts`: the
disputed paths are not decided, so code is not aligned to one reading.
"""
from ..core.apply_engine import check_documents
from ..core.artifact_model import EXTRA_RELATIONS
from ..core.artifact_observation import ArtifactObservationError, observation_records, observation_status
from ..core.conflict_record import notice_entries
from .drift import app_repository, application_files, folders_of
from ..core.model_store import project_access, read_snapshot
from .unit_scan import check_artifact_units, importers_of

NOTE = ('Bindings point where to look; they do not prove implementation or tests. '
        'No binding means no recorded link, not missing implementation. '
        'Related files are found by import statements and are not links.')


def _evidence(root, query, artifact_id):
    try:
        records = observation_records(root, artifact_id)
    except ArtifactObservationError as exc:
        return {'level': 'declared', 'observation': {'state': 'unreadable_history', 'error': exc.as_dict()}}
    latest = records[-1] if records else None
    status = observation_status(root, query, artifact_id, latest)
    observation = {'state': status['state'], 'staleReasons': status['staleReasons'],
                   'recordId': latest['id'] if latest else None, 'scope': 'file'}
    return {'level': 'observed' if status['state'] == 'current' else 'declared', 'observation': observation}


def code_targets(project, node_id, changed_paths=None, path_filter=None, path=None):
    """Read-only. Same lock and recovery gate as other Core reads.

    `path_filter(path)` keeps only those files (`path` is the filter as given, echoed back). A Node whose targets are
    all outside the filter is `filtered_out`, never `no_links`: narrowing must not read as having no binding.
    """
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        every = query.get_code_targets(node_id, changed_paths)
        targets = [t for t in every if path_filter is None or path_filter(t['path'])]
        artifact_ids = sorted({t['artifactId'] for t in targets})
        evidence = {aid: _evidence(root, query, aid) for aid in artifact_ids}
        units = {aid: {u['unitId']: u['state'] for u in check_artifact_units(root.parent, query.artifacts[aid])['units']}
                 for aid in artifact_ids}
        related = _related(root, query, sorted({t['path'] for t in targets})) if targets else []
        disputed = notice_entries(query.nodes, [node_id])
    for target in targets:
        target['evidence'] = evidence[target['artifactId']]
        target['unitState'] = units[target['artifactId']][target['unit']['id']] if target['unit'] else None
    narrowed = {'path': path, 'filteredOut': len(every) - len(targets)} if path_filter is not None else {}
    return {
        'nodeId': node_id, 'changedPaths': changed_paths,
        'status': 'linked' if targets else 'filtered_out' if every else 'no_links', **narrowed,
        # Open conflict records that name this Node: what their paths say is not decided (only when there are any).
        **({'openConflicts': len(disputed[0]['conflicts']), 'conflicts': disputed[0]['conflicts']} if disputed else {}),
        'targets': targets, 'related': related,
        'summary': {'files': len(evidence), 'units': len({(t['artifactId'], t['unit']['id']) for t in targets if t['unit']}),
                    'implements': sum(t['relation'] == 'implements' for t in targets),
                    'verifies': sum(t['relation'] == 'verifies' for t in targets),
                    'observed': sum(t['evidence']['level'] == 'observed' for t in targets),
                    'missingUnits': len({(t['artifactId'], t['unit']['id']) for t in targets if t['unitState'] == 'missing'}),
                    'related': len(related),
                    # follows/deviates/consumes (and dead or stale files) are counted only when present.
                    **{relation: n for relation in EXTRA_RELATIONS
                       if (n := sum(t['relation'] == relation for t in targets))},
                    **({'conditioned': n} if (n := len({t['artifactId'] for t in targets if 'condition' in t})) else {}),
                    **({'gaps': n} if (n := sum('gap' in t for t in targets)) else {})},
        'authority': 'pointer_only', 'note': NOTE,
    }


def _related(root, query, target_paths):
    """Importers among registered files plus the Git-visible files in the target files' folders."""
    registered = {a['path']: a['id'] for a in query.artifacts.values()}
    files = set(registered)
    layout, prefix = app_repository(root)
    if layout:
        files |= set(application_files(layout, prefix, folders_of(target_paths), False))
    return importers_of(root.parent, files, target_paths, registered)
