"""The batches still in flight (`bulk inflight`, the brief's `inflight`), so parallel batches see each other's drafts."""
from copy import deepcopy

from ..core.bulk_input import MIN_COPY_BYTES, BulkInputError, glob_regex
from . import ledger_core
from .ledger_core import (LIVE_STATUSES, change_state, checked_ledger, common_folder, expected_change_set_id,
                          matching_units, nfc, recorded_store, retired_applied, store_path)
from ..core.model_store import document_hash


MAX_INFLIGHT_FILES = 50


def _contested(found, planners, exists, terms=None):
    """Mark on each listed batch the planned Nodes that several in-flight batches plan (same layer, same title
    ignoring case and spacing). `planners` is every in-flight batch in ledger order, `{batchId, plannedNodes,
    superseded}`, the caller's own and those a --path filter hides included (withdrawn batches are not in flight). The
    tie-break is that order: the first batch not `superseded` (`owner`) creates the Node; the others wait for it to
    apply and update it, or leave it out. When the project already has that Node (`exists`, see `_existing_nodes`),
    nobody creates it: `owner` is None and `nodeId` names the Node every batch updates.
    """
    key = lambda node: _plan_key(node, terms)
    by_key = {}
    stale = {item['batchId'] for item in planners if item['superseded']}
    for item in planners:
        for node in item['plannedNodes']:
            if key(node) is not None and item['batchId'] not in by_key.setdefault(key(node), []):
                by_key[key(node)].append(item['batchId'])
    for item in found:
        contested = []
        for node in item['plannedNodes']:
            batch_ids = by_key.get(key(node), []) if key(node) is not None else []
            if len(batch_ids) > 1:
                entry = {'tempId': node['tempId'], 'title': node['title'], 'batchIds': batch_ids}
                if key(node) in exists:
                    entry.update(owner=None, nodeId=exists[key(node)]['nodeId'])
                else:
                    entry['owner'] = ([batch_id for batch_id in batch_ids if batch_id not in stale] or batch_ids)[0]
                contested.append(entry)
        if contested:
            item['contested'] = contested


def _update_keys(item):
    """[(key, entry)] of what a batch's draft changes in place: Node IDs (plannedUpdates), Edge IDs and new links
    between existing Nodes (plannedEdges), Artifact IDs and paths (plannedArtifacts)."""
    keys = [(('node', node_id), {'kind': 'node', 'id': node_id}) for node_id in item.get('plannedUpdates', ())]
    for edge in item.get('plannedEdges', ()):
        if edge.get('edgeId'):
            keys.append((('edge', edge['edgeId']), {'kind': 'edge', 'id': edge['edgeId']}))
        elif all(edge.get(end) for end in ('from', 'to', 'type')) and not edge['from'].startswith('tmp:') \
                and not edge['to'].startswith('tmp:'):
            link = {'from': edge['from'], 'to': edge['to'], 'type': edge['type']}
            keys.append((('link', edge['from'], edge['to'], edge['type']), {'kind': 'edge', 'link': link}))
    for artifact in item.get('plannedArtifacts', ()):
        if artifact.get('artifactId'):
            keys.append((('artifact', artifact['artifactId']), {'kind': 'artifact', 'id': artifact['artifactId']}))
        if artifact.get('path'):
            keys.append((('path', nfc(artifact['path']).casefold()), {'kind': 'artifact', 'path': artifact['path']}))
    return keys


def _contested_updates(found, planners):
    """Mark on each listed batch what several in-flight batches change in place (`contestedUpdates`): the same Node,
    the same Edge (or the same new link between existing Nodes), the same Artifact or Artifact path. `owner` is the
    first batch in ledger order not `superseded`, as for `contested`; the others compile after the owner applied."""
    stale = {item['batchId'] for item in planners if item['superseded']}
    by_key = {}
    for item in planners:
        for key, _ in _update_keys(item):
            if item['batchId'] not in by_key.setdefault(key, []):
                by_key[key].append(item['batchId'])
    for item in found:
        contested, seen = [], set()
        for key, entry in _update_keys(item):
            batch_ids = by_key.get(key, [])
            if len(batch_ids) > 1 and key not in seen:
                seen.add(key)
                contested.append({**entry, 'batchIds': batch_ids,
                                  'owner': ([batch_id for batch_id in batch_ids if batch_id not in stale] or batch_ids)[0]})
        if contested:
            item['contestedUpdates'] = contested


def _shared_sources(found, planners, index):
    """Mark on each listed batch the planned Nodes that cite the same source as a planned Node of another in-flight batch
    (`sharedSources`): the same section ID or scan reference, or a section with the same text (SHA-256, at least
    MIN_COPY_BYTES bytes), in the same layer when both name one. A deterministic hint only: two Nodes may rightly come
    from one section; whether they are one concept is the host AI's call. Pairs already in `contested` are left out."""
    sections = {section['id']: section for section in index['sections']}

    def norm(ref):
        section = sections.get(ref)
        if section is not None and section.get('bytes', 0) >= MIN_COPY_BYTES:
            return 'sha:' + section['sha256']
        return ref
    by_ref = {}
    for item in planners:
        for node in item['plannedNodes']:
            for ref in node.get('sourceRefs', ()):
                by_ref.setdefault(norm(ref), []).append((item['batchId'], node))
    for item in found:
        shared = []
        for node in item['plannedNodes']:
            refs, others = [], {}
            for ref in node.get('sourceRefs', ()):
                for batch_id, other in by_ref.get(norm(ref), ()):
                    if batch_id == item['batchId'] or (_plan_key(other) is not None and _plan_key(other) == _plan_key(node)):
                        continue
                    if node.get('layer') and other.get('layer') and node['layer'] != other['layer']:
                        continue
                    if ref not in refs:
                        refs.append(ref)
                    others.setdefault((batch_id, other['tempId']), {'batchId': batch_id, 'tempId': other['tempId'],
                                      **{field: other[field] for field in ('title', 'layer') if other.get(field)}})
            if others:
                shared.append({'tempId': node['tempId'], **({'title': node['title']} if node.get('title') else {}),
                               'sourceRefs': refs, 'others': list(others.values())[:20]})
        if shared:
            item['sharedSources'] = shared


def _existing_nodes(ledger, changes, nodes, terms=None):
    """{plan key: {nodeId, key?, changeSetId?, batchId?, deprecated?}} of the Nodes the project has now, so an
    in-flight batch never plans one again, whichever batch (or other source) made it and after its owner applied.

    Matched by `_plan_key` on the Node's current layer and title, and also on the title it was created with (a Node
    renamed since still matches its original title). `changeSetId` is a live ChangeSet that created (or restored) it,
    one linked from this ledger first, and `batchId` that ChangeSet's batch (the batch linking it, else the batch that
    retired it: `retiredProposalIds`). Erased and trashed Nodes are not in the model. One pass over the ChangeSets'
    operations; ties (two Nodes with the same key) go to the smaller Node ID."""
    by_change = {}
    for batch in ledger['batches']:
        for proposal_id in batch.get('retiredProposalIds', ()):
            by_change.setdefault(expected_change_set_id(proposal_id), batch['batchId'])
    by_change.update({expected_change_set_id(batch['proposalId']): batch['batchId'] for batch in ledger['batches']
                      if batch['proposalId']})
    creator, created_as = {}, {}
    for change_id in sorted(changes):
        change = changes[change_id]
        if change.get('status') not in LIVE_STATUSES:
            continue
        for op in change.get('operations', []):
            target = op.get('targetId')
            if op.get('entity') != 'node' or op.get('action') not in ('create', 'restore') or target not in nodes:
                continue
            if target not in creator or (creator[target] not in by_change and change_id in by_change):
                creator[target] = change_id
            data = op.get('data') if isinstance(op.get('data'), dict) else {}
            if op['action'] == 'create':
                for key in (_plan_key(data, terms), _plan_key({**data, 'slot': None, 'content': {}}, terms)):
                    if key is not None:
                        created_as.setdefault(key, set()).add(target)
    found = {}

    def add(plan_key, node_id):
        if plan_key is None or plan_key in found:
            return
        node, change_id = nodes[node_id], creator.get(node_id)
        entry = {'nodeId': node_id}
        if isinstance(node.get('key'), str) and node['key']:
            entry['key'] = node['key']
        if change_id is not None:
            entry['changeSetId'] = change_id
            if change_id in by_change:
                entry['batchId'] = by_change[change_id]
        if node.get('status') == 'deprecated':
            entry['deprecated'] = True
        found[plan_key] = entry
    for node_id in sorted(nodes):
        add(_plan_key(nodes[node_id], terms), node_id)
        add(_plan_key({**nodes[node_id], 'slot': None, 'content': {}}, terms), node_id)
    for plan_key, node_ids in created_as.items():
        add(plan_key, min(node_ids))
    return found


def _plan_key(node, terms=None):
    """Same Node for `contested` and `alreadyCreated`: same layer, same title ignoring case and spacing."""
    from ..core.skeleton import canonical_title
    slot = node.get('slot') or node.get('content', {}).get('x-slot')
    if slot:
        return ('slot', slot)
    title = canonical_title(node.get('title', ''), terms)
    return (node.get('layer') or '', title) if title else None


def inflight_batches(ledger, index, *, project=None, paths=(), changes=None, exclude=None, nodes=None, ledger_path=None, skeleton=None):
    """Read-only: the batches still in flight, so parallel batches can see each other's work before it is applied.

    In flight is decided per batch: its own Proposal is not linked (`unlinked`) or has no ChangeSet in the project yet
    (`not_applied`), and at least one of its sections is open for it (no reference/excluded/deferred decision recorded
    after the batch was made). Failed, reverted, applied and withdrawn (`withdraw_batch`) batches are not in flight; the
    withdrawn ones are named in `withdrawn`. A section that another, applied batch already reflected does not hide the
    batch: it is listed as `rework` (`reworkSections`, `reflectedBy`). A section the current index no longer has
    (dropped or renamed by `bulk rebase`) stays open: it counts in `sections` and is named in `missingSectionIds`.

    `alreadyCreated` names, on every listed batch, the planned Nodes the project already has (same layer and title,
    `_existing_nodes`): whichever batch or other source created them, so a batch told to wait for a contested Node's
    owner still finds that Node (nodeId, key, the creating changeSetId and batchId) once the owner applied. `nodes` are
    the current model's Nodes from the same snapshot as `changes` (`project_records`); pass both or neither.

    A batch with a linked draft is never left out. A linked batch whose every open section was reflected by batches
    made after it is listed with `superseded: true` and `redoneBy`: its draft may still be worked on, but it never owns
    a contested Node; `inspan bulk link --unlink` retires an abandoned one. Unlinked batches have no plan to show, so two
    kinds leave `batches` but stay named: `superseded` (every open section reflected by later batches, `redoneBy`) and
    `orphaned` (every open section missing from the index).

    Each batch names its folder, its files (open sections in the index; the first 50, `fileCount` has all) and, when a
    draft Proposal was linked (`draftLinked`), the Nodes it plans to create (`plannedNodes`: opId, tempId, layer, type,
    title) and the Node IDs it plans to update (`plannedUpdates`), copied by `bulk link --proposal-file`. `paths`
    (relative globs) keep only the batches with a file under them, or with a missing section (its file is unknown).
    Nothing is written. `exclude` names the caller's own batch: it is left out of `batches` but its plan still counts
    for `contested`, the planned Nodes that several batches plan (see `_contested`), and it is reported as `mine`: the
    same entry with `inFlight: true` (its own `contested` and `alreadyCreated`, whatever --path filters), or
    `{batchId, inFlight: false, state}` once it left flight (reflected, reverted, status_*, decided, superseded,
    orphaned, withdrawn). `retiredApplied` (listed batches and `withdrawn` entries) names a Proposal the batch dropped
    that was applied anyway (`retired_applied`). The index must match the ledger.

    `plannedEdges` and `plannedArtifacts` (when the draft has them) name the Edges and Artifacts it changes;
    `contestedUpdates` marks a Node, Edge or Artifact several drafts change, and `sharedSources` planned Nodes that cite
    the same source as another batch's (`_contested_updates`, `_shared_sources`). With `ledger_path`, `warnings` names
    newer revisions and forked heads of the ledger's chain (`ledger_fork.fork_warnings`), whose batches are not listed.
    """
    checked_ledger(ledger)
    matching_units(ledger, index)  # like status and batch: another index would silently hide every renamed section
    if changes is None or nodes is None:
        # Through the module, so a test that replaces ledger_core.project_records reaches this read too.
        changes, nodes = ledger_core.project_records(store_path(project) if project is not None else recorded_store(ledger))
    terms = skeleton.terms if skeleton else None
    exists = _existing_nodes(ledger, changes, nodes, terms)
    sections = {section['id']: section for section in index['sections']}
    patterns = [glob_regex(nfc(pattern)) for pattern in paths]
    if exclude is not None and not any(batch['batchId'] == exclude for batch in ledger['batches']):
        raise BulkInputError('UNKNOWN_BATCH', f'not in this ledger: {exclude}')
    decisions = {}
    for decision in ledger['decisions']:
        decisions.setdefault(decision['sectionId'], []).append(decision['revision'])
    outcome = {batch['batchId']: change_state(changes, batch['proposalId'])
               for batch in ledger['batches'] if batch['proposalId']}
    applied = {}  # section ID → [(batch, changeSetId)] of the applied batches containing it, ledger order
    for batch in ledger['batches']:
        reflected, change_id, _, _, _ = outcome.get(batch['batchId'], (False, None, [], [], None))
        if reflected:
            for section_id in batch['sectionIds']:
                applied.setdefault(section_id, []).append((batch, change_id))
    retired = retired_applied(ledger, changes)
    found, planners, superseded, orphaned, withdrawn = [], [], [], [], []
    mine = None

    def left(batch, state):  # the caller's own batch is out of flight: say so instead of nothing
        nonlocal mine
        if batch['batchId'] == exclude:
            mine = {'batchId': batch['batchId'], 'inFlight': False, 'state': state}
    for batch in ledger['batches']:
        change_id = None
        if batch.get('withdrawn'):
            withdrawn.append({'batchId': batch['batchId'], 'withdrawnAt': batch['withdrawnAt'],
                              **({'reason': batch['withdrawReason']} if batch.get('withdrawReason') else {}),
                              **({'retiredApplied': retired[batch['batchId']]} if batch['batchId'] in retired else {})})
            left(batch, 'withdrawn')
            continue
        if batch['proposalId']:
            _, change_id, _, _, note = outcome[batch['batchId']]
            if note != 'not_applied':
                left(batch, 'reflected' if note == 'applied' else note)
                continue
        open_ids = [section_id for section_id in batch['sectionIds']
                    if not any(revision > batch['revision'] for revision in decisions.get(section_id, ()))]
        if not open_ids:
            left(batch, 'decided')
            continue
        missing = [section_id for section_id in open_ids if section_id not in sections]
        reflecting = {}  # applied batch ID → {changeSetId, sections, later}
        for section_id in open_ids:
            for other, other_change in applied.get(section_id, ()):
                if other['batchId'] != batch['batchId']:
                    entry = reflecting.setdefault(other['batchId'], {'batchId': other['batchId'], 'changeSetId': other_change,
                                                                     'sections': set(), 'later': other['revision'] > batch['revision']})
                    entry['sections'].add(section_id)
        rework_ids = {section_id for entry in reflecting.values() for section_id in entry['sections']}
        redone_by = [entry['batchId'] for entry in reflecting.values() if entry['later']]
        stale = {section_id for entry in reflecting.values() if entry['later'] for section_id in entry['sections']} == set(open_ids)
        if not batch['proposalId']:
            if stale:
                superseded.append({'batchId': batch['batchId'], 'redoneBy': sorted(redone_by)})
                left(batch, 'superseded')
                continue
            if len(missing) == len(open_ids):
                orphaned.append({'batchId': batch['batchId'], 'missingSectionIds': missing})
                left(batch, 'orphaned')
                continue
        planners.append({'batchId': batch['batchId'], 'plannedNodes': batch.get('plannedNodes', []), 'superseded': stale,
                         **{key: batch.get(key, []) for key in ('plannedUpdates', 'plannedEdges', 'plannedArtifacts')}})
        own = batch['batchId'] == exclude  # the caller's own batch: not a sibling, but its plan can conflict
        files = {}
        for section_id in open_ids:
            if section_id in sections:
                section = sections[section_id]
                files.setdefault(section['path'], {'path': section['path'], 'fileId': section['fileId'], 'sections': 0})['sections'] += 1
        if not own and patterns and not missing and not any(regex.search(nfc(path)) for path in files for regex in patterns):
            continue
        item = {'batchId': batch['batchId'], 'proposalId': batch['proposalId'], 'changeSetId': change_id,
                'state': 'not_applied' if batch['proposalId'] else 'unlinked', 'revision': batch['revision'],
                'sections': len(open_ids), 'folder': common_folder(list(files)),
                'files': list(files.values())[:MAX_INFLIGHT_FILES], 'fileCount': len(files),
                'draftLinked': 'plannedNodes' in batch, 'plannedNodes': deepcopy(batch.get('plannedNodes', [])),
                'plannedUpdates': list(batch.get('plannedUpdates', [])),
                **{key: deepcopy(batch[key]) for key in ('plannedEdges', 'plannedArtifacts') if batch.get(key)},
                'rework': bool(rework_ids)}
        if missing:
            item['missingSectionIds'] = missing
        if stale:
            item.update(superseded=True, redoneBy=sorted(redone_by))
        if rework_ids:
            item['reworkSections'] = len(rework_ids)
            item['reflectedBy'] = [{'batchId': entry['batchId'], 'changeSetId': entry['changeSetId'],
                                    'sections': len(entry['sections'])} for entry in reflecting.values()]
        matches = [{'tempId': node['tempId'], 'title': node['title'], **exists[_plan_key(node, terms)]}
                   for node in item['plannedNodes'] if _plan_key(node, terms) in exists]
        if matches:
            item['alreadyCreated'] = matches
        if batch['batchId'] in retired:
            item['retiredApplied'] = retired[batch['batchId']]
        if own:
            mine = {**item, 'inFlight': True}
            continue
        found.append(item)
    listed = found + ([mine] if mine is not None and mine['inFlight'] else [])
    _contested(listed, planners, exists, terms)
    _contested_updates(listed, planners)
    _shared_sources(listed, planners, index)
    forks = []
    if ledger_path is not None:
        from .ledger_fork import fork_warnings
        forks = fork_warnings(ledger, ledger_path, changes=changes)
    return {'kind': 'bulk_inflight', 'ledgerRevision': ledger['revision'], 'ledgerHash': document_hash(ledger),
            **({'warnings': forks} if forks else {}),
            'indexHash': ledger['indexHash'], **({'excluded': exclude} if exclude is not None else {}),
            **({'mine': mine} if mine is not None else {}),
            'count': len(found), 'batches': found, **({'superseded': superseded} if superseded else {}),
            **({'orphaned': orphaned} if orphaned else {}), **({'withdrawn': withdrawn} if withdrawn else {}),
            'notes': ['In flight: a batch whose own Proposal is not applied yet (unlinked, or linked with no ChangeSet in '
                      'the project) and that still has a section without a later reference/excluded/deferred decision. '
                      'A section another batch already applied does not hide it.',
                      'plannedNodes, plannedUpdates, plannedEdges and plannedArtifacts come from the draft Proposal last '
                      'linked with bulk link --proposal-file; draftLinked: false means none was linked yet. Link drafts '
                      'early and again after edits so sibling batches see them.',
                      'contested and alreadyCreated match Nodes by exact layer and title only: none listed does not mean '
                      'no duplicate. Compare the plannedNodes titles here and inspan search results by meaning before a '
                      'create_node.',
                      'Pass --batch <your batch> so your own batch is not listed as a sibling. Before a create_node, check '
                      'that no batch here plans the same Node; if one does, wait for it to apply and update its Node, or '
                      'leave the Edge out and record it in questions. A sibling\'s tempId cannot be referenced across '
                      'Proposals.',
                      *(['mine is your own batch (--batch). inFlight: true carries its own contested and alreadyCreated: '
                         'once the owner of a Node you waited for applied, that Node is in mine.alreadyCreated (update it, '
                         'never create it). inFlight: false gives its state (reflected, reverted, status_*, decided, '
                         'superseded, orphaned, withdrawn): do not compile a draft for a withdrawn batch.']
                        if mine is not None else []),
                      *inflight_notes(listed, superseded, orphaned, withdrawn),
                      'Each Proposal still goes through compile, prepare, approval and apply on its own; this list is '
                      'a snapshot of the ledger and the project, not a reservation.']}


def inflight_notes(found, superseded=(), orphaned=(), withdrawn=(), prefix='',
                   names=('superseded', 'orphaned', 'withdrawn')):
    """The notes for the marks the listed batches carry; in a brief `prefix` is `inflight[].` and `names` are the
    brief's `inflightSuperseded`, `inflightOrphaned` and `inflightWithdrawn`."""
    marks = {mark for item in [*found, *withdrawn]
             for mark in ('contested', 'rework', 'alreadyCreated', 'superseded', 'missingSectionIds', 'retiredApplied',
                          'contestedUpdates', 'sharedSources')
             if item.get(mark)}
    return [*([f'{prefix}contested lists the planned Nodes that several in-flight batches plan (same layer and title). '
               'The tie-break is the ledger order: only the owner (the first batch not marked superseded) creates the '
               'Node; every other batch waits for the owner to apply and updates that Node, or leaves it out. Never both '
               'wait. When nodeId is set the Node already exists in the project: owner is null, nobody creates it, every '
               'batch updates nodeId.'] if 'contested' in marks else []),
            *([f'{prefix}contestedUpdates lists what several in-flight drafts change in place: the same Node (update), '
               'Edge (or new link between existing Nodes), Artifact or Artifact path. Only the owner (ledger order, not '
               'superseded) compiles first; every other batch compiles after the owner applied, from the new revisions '
               '(inspan get, inspan artifacts --path), or leaves the change out.'] if 'contestedUpdates' in marks else []),
            *([f'{prefix}sharedSources names planned Nodes that cite the same section (or the same text in another file) '
               'as a planned Node of another batch, under a different title. It is a hint, not a verdict: if both are '
               'one concept, only one batch creates it and the other updates it after apply.']
              if 'sharedSources' in marks else []),
            *([f'{prefix}alreadyCreated names planned Nodes the project already has (same layer and title, current or as '
               'created): nodeId (key) was made by changeSetId of batchId, or by another source when batchId is absent. '
               'Update that Node instead of creating it again; a contested Node whose owner applied shows up here. '
               'deprecated: true needs a transition back to draft first.'] if 'alreadyCreated' in marks else []),
            *([f'{prefix}rework: true marks a batch with sections another batch already applied (reworkSections, '
               'reflectedBy): their Nodes may already exist, so update them (inspan bulk where) instead of creating them '
               'again.'] if 'rework' in marks else []),
            *([f'{prefix}superseded: true marks a linked batch whose every open section a later batch (redoneBy) already '
               'applied. It stays listed because its draft may still be worked on, but it never owns a contested Node. '
               'If it was abandoned: inspan bulk link <ledger> <batch> --withdraw.'] if 'superseded' in marks else []),
            *([f'{prefix}missingSectionIds are sections of the batch that the current index no longer has (bulk rebase '
               'dropped or renamed them). They count in sections but name no file; the batch stays listed while its '
               'draft is linked.'] if 'missingSectionIds' in marks else []),
            *([f'{names[0]} names unlinked batches whose every open section was applied by batches made after them '
               '(redoneBy): they were redone and are not listed. Link a draft to such a batch to list it again, or '
               'withdraw it (inspan bulk link <ledger> <batch> --withdraw).'] if superseded else []),
            *([f'{names[1]} names unlinked batches whose every open section is missing from the current index (bulk '
               'rebase dropped or renamed them): they have no plan and no file to show. Link a draft to list them '
               'again, or withdraw them.'] if orphaned else []),
            *([f'{names[2]} names batches cancelled with inspan bulk link <ledger> <batch> --withdraw: they plan nothing, '
               'own no Node and hold no section (reflected and decided counts are unchanged; a section only they held '
               'is pending again). Withdrawal is final: batch their sections again with a new batch.']
              if withdrawn else []),
            *([f'{prefix}retiredApplied (also on {names[2]} entries) names a Proposal the batch dropped (unlink, withdraw '
               'or relink) that was applied anyway: its Nodes exist (alreadyCreated, batchId). Link it to a batch over '
               'those sections (inspan bulk link <ledger> <batch> --proposal <id>) so they count as reflected.']
              if 'retiredApplied' in marks else [])]
