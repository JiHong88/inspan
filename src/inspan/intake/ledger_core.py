"""The ledger's shared ground (docs/bulk-input.md): validation, the index check, ledger revisions, and the
per-section states computed from the project's ChangeSets.

The other ledger modules (`ledger_records`, `ledger_inflight`, `ledger_progress`, `ledger_sources`, `ledger_drift`,
`ledger_find`) build on these names; `ledger` re-exports the ones callers used before the split. `reflected` is
never stored: it is computed from the applied ChangeSets, whose ID derives from the linked Proposal ID
(`expected_change_set_id`).
"""
from copy import deepcopy
from pathlib import Path, PurePosixPath
import unicodedata

from ..core.artifact_model import bound_node_ids
from ..core.bulk_input import BulkInputError, checked_index, index_content_hash
from ..core.resources import bundled_validator, schema_messages
from ..core.model_store import StoreError, decode_json, document_hash, project_access, read_snapshot, recorded_changes
from ..core.project import MODEL_DIR
from ..core.proposal_compiler import new_id

DEFAULT_MAX_CHARS = 40000
MAX_BATCH_CHARS = 200000
DECISION_STATES = ('reference', 'excluded', 'deferred')
STATES = ('pending', 'batched', 'reflected', *DECISION_STATES)
LIVE_STATUSES = frozenset({'applied', 'verified'})


def validate_part(value, part):
    """`value` against one `$defs` entry (or a JSON Pointer below `$defs`) of the bulk-input schema."""
    messages = schema_messages(bundled_validator('bulk-input.schema.json', part), value)
    if messages:
        raise BulkInputError('INVALID_LEDGER', '; '.join(messages))


def checked_ledger(ledger):
    """A ledger read from a file: its schema and unique batch IDs. A ledger the Core builds from a checked one and
    checked arguments is written as built."""
    validate_part(ledger, 'ledger')
    seen = set()
    for batch in ledger['batches']:
        if batch['batchId'] in seen:
            raise BulkInputError('INVALID_LEDGER', f"duplicate batch {batch['batchId']}")
        seen.add(batch['batchId'])
    return ledger


def nfc(text):
    return unicodedata.normalize('NFC', text)


def store_path(project):
    path = Path(project).expanduser().absolute().resolve()
    return path if path.name == MODEL_DIR else path / MODEL_DIR


def recorded_store(ledger):
    """The model folder the ledger names."""
    return Path(ledger['project'])


def counted_units(index):
    """Sections the ledger counts: leaves, plus headings whose own body (before the first child) has text."""
    checked_index(index)
    return {section['id']: section for section in index['sections'] if section['leaf'] or section['bytes'] > 0}


def index_match(ledger, index):
    """How an index matches the ledger: `exact` (the same document), `content` (the same files and sections read from
    another folder or catalog revision, e.g. after the project moved or with `--root`), or None."""
    if ledger['indexHash'] == document_hash(index):
        return 'exact'
    return 'content' if ledger['indexContentHash'] == index_content_hash(index) else None


def matching_units(ledger, index):
    if index_match(ledger, index) is None:
        raise BulkInputError('INDEX_MISMATCH', 'the ledger was made for a different section index (indexHash differs). '
                                              'Pass the index the ledger points at; after rebuilding the index move the ledger '
                                              'with inspan bulk rebase <ledger> --index <its index> --new-index <new index>. '
                                              'The same index read from a moved folder needs no rebuild: pass --root <folder>')
    return counted_units(index)


def root_warning(ledger, index):
    """A status warning when the index reads its sources from another folder than the ledger was made for, else None."""
    if index['root'] == ledger['root']:
        return None
    return {'code': 'index_root_changed', 'ledgerRoot': ledger['root'], 'indexRoot': index['root'],
            'message': 'the sources are read from another folder than the ledger was made for (same files and sections); '
                       'inspan bulk rebase records the new folder in the ledger'}


def project_root_warning(index, project):
    """A warning when a scan index (`origin: scan_inventory`) was built from another folder than the project's
    application folder, else None. A bulk index of design documents may lie anywhere and is not checked."""
    if index.get('origin') != 'scan_inventory':
        return None
    store = store_path(project)
    if Path(index['root']).expanduser().absolute().resolve() == store.parent:
        return None
    return {'code': 'project_root_differs', 'indexRoot': index['root'], 'projectRoot': str(store.parent),
            'message': 'the scan index was built from another folder than the project\'s application folder; check that '
                       'the index and the project belong to the same application (a moved project: inspan scan inventory '
                       '<app> → inspan scan index → inspan bulk rebase, or --root)'}


def next_revision(ledger):
    checked_ledger(ledger)
    result = deepcopy(ledger)
    result['revision'] += 1
    result['previousHash'] = document_hash(ledger)
    return result


def latest_decisions(ledger):
    latest = {}
    for decision in ledger['decisions']:
        latest[decision['sectionId']] = decision
    return latest


def batched_sections(ledger):
    """section ID → batch IDs that contain it, in ledger order. A withdrawn batch (`withdraw_batch`) holds no section."""
    result = {}
    for batch in ledger['batches']:
        if batch.get('withdrawn'):
            continue
        for section_id in batch['sectionIds']:
            result.setdefault(section_id, []).append(batch['batchId'])
    return result


def common_folder(paths):
    folders = [PurePosixPath(path).parent.parts for path in paths]
    common = []
    for parts in zip(*folders):
        if len(set(parts)) != 1:
            break
        common.append(parts[0])
    return '/'.join(common) + '/' if common else ''


def expected_change_set_id(proposal_id):
    """`inspan compile` derives the ChangeSet ID from the Proposal ID; the ledger relies on the same rule."""
    return new_id('chg', proposal_id, 'changeset')


def project_records(project):
    """(changes, nodes) of one project snapshot: the ChangeSets by ID, and the current model's Nodes as
    {nodeId: {layer, title, key, status}} (an unreadable Node file is skipped; `inspan validate` reports it)."""
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
    changes = {change_id: record for change_id, (_, record) in recorded_changes(snapshot).items()}
    nodes = {}
    for path, raw in snapshot.items():
        if path.startswith('model/nodes/'):
            try:
                node = decode_json(raw)
            except (StoreError, ValueError):
                continue
            if isinstance(node, dict) and isinstance(node.get('id'), str):
                lifecycle = node.get('lifecycle')  # a string: draft|review|approved|deprecated (node.schema.json)
                nodes[node['id']] = {'layer': node.get('layer'), 'title': node.get('title'), 'key': node.get('key'),
                                     'status': lifecycle if isinstance(lifecycle, str) else None,
                                     'questionRefs': _node_question_refs(node), 'slot': _node_slot(node)}
    return changes, nodes


def project_changes(project):
    return project_records(project)[0]


def is_reverted(changes, change_id):
    """True when a live ChangeSet reverts this one and is not itself reverted (a rollback of a rollback restores it)."""
    return change_id in reverted_change_sets(changes)


def reverted_change_sets(changes):
    """The IDs of `changes` ({id: ChangeSet record}) that a live ChangeSet reverts which is not itself reverted:
    a rollback of a rollback restores the first one. `open_items` reads completed ChangeSets with it."""
    reverters = {}
    for other in changes.values():
        if isinstance(other.get('reverts'), str) and other.get('status') in LIVE_STATUSES:
            reverters.setdefault(other['reverts'], []).append(other['id'])
    memo = {}

    def undone(target, seen):
        if target not in memo:
            memo[target] = any(not undone(other, seen | {target}) for other in reverters.get(target, []) if other not in seen)
        return memo[target]
    return {target for target in reverters if undone(target, frozenset())}


def change_state(changes, proposal_id):
    """(reflected?, changeSetId, nodeIds, erasedNodeIds, note) for one linked Proposal."""
    change_id = expected_change_set_id(proposal_id)
    change = changes.get(change_id)
    if change is None:
        return False, change_id, [], [], 'not_applied'
    if change.get('status') not in LIVE_STATUSES:
        return False, change_id, [], [], f"status_{change.get('status')}"
    reverted = is_reverted(changes, change_id)
    nodes = sorted({op['targetId'] for op in change.get('operations', [])
                    if op.get('entity') == 'node' and op.get('action') in ('create', 'update', 'transition', 'restore')
                    and isinstance(op.get('targetId'), str)})
    erased = sorted(change.get('erasedNodeIds', []))
    if reverted:
        return False, change_id, nodes, erased, 'reverted'
    return True, change_id, nodes, erased, 'applied'


def linked_nodes(changes, change_id, written):
    """Nodes a live ChangeSet reached without writing them (not in `written`), sorted: both ends of every Edge it
    created and every Node its Artifact operations bound (a created Artifact's bindings, the bindings an update added
    or replaced). Empty for a missing or not-live ChangeSet, like its nodeIds."""
    change = changes.get(change_id)
    if change is None or change.get('status') not in LIVE_STATUSES:
        return []
    found = set()
    for op in change.get('operations', []):
        if op.get('entity') == 'edge' and op.get('action') == 'create':
            data = op.get('data') or {}
            found.update(data[end] for end in ('from', 'to') if isinstance(data.get(end), str))
        elif op.get('entity') == 'artifact':
            found |= bound_node_ids(op)
    return sorted(found - set(written))


def retired_applied(ledger, changes):
    """{batchId: [{proposalId, changeSetId}]}: Proposals a batch dropped (`retiredProposalIds`) that are applied in the
    project although no batch links them now, so their sections do not count them as reflected."""
    linked = {batch['proposalId'] for batch in ledger['batches'] if batch['proposalId']}
    found = {}
    for batch in ledger['batches']:
        for proposal_id in batch.get('retiredProposalIds', ()):
            if proposal_id in linked:
                continue
            reflected, change_id, _, _, _ = change_state(changes, proposal_id)
            if reflected:
                found.setdefault(batch['batchId'], []).append({'proposalId': proposal_id, 'changeSetId': change_id})
    return found


def section_states(ledger, index, *, changes):
    """Per-section state.

    A decision recorded after the section's last batch wins. Otherwise reflected > batched > decision > pending.
    """
    leaves = matching_units(ledger, index)
    latest, batched = latest_decisions(ledger), batched_sections(ledger)
    batch_revision = {batch['batchId']: batch['revision'] for batch in ledger['batches']}
    outcome = {}
    if changes is not None:
        for batch in ledger['batches']:
            if batch['proposalId']:
                outcome[batch['batchId']] = change_state(changes, batch['proposalId'])
    states = {}
    for section_id, section in leaves.items():
        entry = {'id': section_id, 'path': section['path'], 'headingPath': section['headingPath'],
                 'state': 'pending', 'batchIds': batched.get(section_id, []), 'changeSetId': None,
                 'nodeIds': [], 'erasedNodeIds': [], 'decision': None}
        decision = latest.get(section_id)
        newest_batch = max((batch_revision[batch_id] for batch_id in entry['batchIds']), default=0)
        reflected_by = [batch_id for batch_id in entry['batchIds'] if outcome.get(batch_id, (False,))[0]]
        if decision and decision['revision'] > newest_batch:
            entry['state'] = decision['state']
        elif reflected_by:
            _, change_id, nodes, erased, _ = outcome[reflected_by[-1]]
            entry.update(state='reflected', changeSetId=change_id, nodeIds=nodes, erasedNodeIds=erased)
        elif entry['batchIds']:
            entry['state'] = 'batched'
        elif section_id in latest:
            entry['state'] = latest[section_id]['state']
        if section_id in latest:
            entry['decision'] = deepcopy(latest[section_id])
        states[section_id] = entry
    return states


def _node_question_refs(node):
    from ..core.inferred_record import read_inferred
    if node.get('lifecycle') == 'deprecated':
        return {}
    refs = {}
    for item in read_inferred(node):
        source = item.get('source')
        if item['state'] in ('open', 'resolved') and source and source.get('kind') == 'proposal':
            ref = source['ref']
            if refs.get(ref) != 'open':
                refs[ref] = item['state']
    return refs


def question_refs(nodes):
    """Union of carried question states; any still-open record wins over resolved copies."""
    refs = {}
    for node in nodes.values():
        if node.get('status') == 'deprecated':
            continue
        for ref, state in node.get('questionRefs', {}).items():
            if refs.get(ref) != 'open':
                refs[ref] = state
    return refs


def _node_slot(node):
    from ..core.skeleton import node_slot
    return node_slot(node)


def project_skeleton(project):
    """Read the applied skeleton from a single protected model snapshot."""
    from ..core.skeleton import read_skeleton
    nodes = {}
    with project_access(store_path(project), mode='read') as root:
        for path, raw in read_snapshot(root).items():
            if not path.startswith('model/nodes/'):
                continue
            try:
                node = decode_json(raw)
            except (ValueError, StoreError):
                continue
            if isinstance(node, dict) and isinstance(node.get('id'), str):
                nodes[node['id']] = node
    return read_skeleton(nodes)
