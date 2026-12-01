"""Sections, Nodes and questions tied to their source documents: `bulk where` (one reference) and `bulk map`
(`source_map`, every section), through the sourceRefs citations of live ChangeSets and registered Artifacts."""
from pathlib import Path
import re

from ..core.bulk_input import BulkInputError, checked_index, descendants
from ..core.query import BrokenRecordError, ModelQuery, NotFoundError, term_score, text_terms
from .ledger_core import (LIVE_STATUSES, STATES, change_state, checked_ledger, is_reverted, linked_nodes, nfc,
                          project_changes, recorded_store, section_states, store_path)
from ..core.model_store import document_hash


def app_path(index, store, path):
    """The application-relative path (NFC) of an indexed file, or None when it lies outside the project's application
    folder (a design-document index kept elsewhere). Artifact paths are relative to that folder."""
    try:
        relative = (Path(index['root']).expanduser().absolute().resolve() / path).relative_to(store.parent)
    except ValueError:
        return None
    return nfc(relative.as_posix())


def artifacts_by_path(query):
    """{NFC path: Artifact} of the model's registered files."""
    return {nfc(artifact['path']): artifact for artifact in query.artifacts.values()}


def _binding_summary(artifact_id, binding):
    return {'artifactId': artifact_id, **{field: binding[field] for field in ('relation', 'status', 'unitId', 'nodePath')
                                          if field in binding}}


def _where_sections(index, ref):
    """Sections a reference names: a section ID, `path#anchor` or `path` (full or a unique suffix at a '/')."""
    ids = checked_index(index)
    if ref in ids:
        return descendants(index, ref)
    ref = nfc(ref)
    paths = [nfc(file['path']) for file in index['files']]
    def known(text):
        return text in paths or any(item.endswith('/' + text) for item in paths)
    path, anchor = ref, None
    if not known(ref) and '#' in ref:
        # Paths may contain '#'; try each split from the last '#' and keep the first that names a file.
        cuts = [i for i, char in enumerate(ref) if char == '#'][::-1]
        cut = next((i for i in cuts if known(ref[:i])), cuts[0])
        path, anchor = ref[:cut], ref[cut + 1:]
    found = [item for item in paths if item == path] or [item for item in paths if item.endswith('/' + path)]
    if not found:
        raise BulkInputError('UNKNOWN_FILE', f'no indexed file is {path} or ends with /{path}')
    if len(found) > 1:
        raise BulkInputError('AMBIGUOUS_PATH', f'{path} matches {len(found)} indexed files: {", ".join(found)}; give more of the path')
    in_file = [section for section in index['sections'] if nfc(section['path']) == found[0]]
    if anchor is None:
        return in_file
    named = next((section for section in in_file if section['anchor'] == anchor), None)
    if named is None:
        known = [section['anchor'] for section in in_file if section['anchor']]
        raise BulkInputError('UNKNOWN_SECTION', f'{found[0]} has no anchor {anchor}'
                                                + (f'; anchors: {", ".join(known[:20])}' if known else '; it has no anchors'))
    return descendants(index, named['id'])


def citation_targets(index, ledger=None):
    """sourceRefs token → the counted section IDs it cites.

    A token is the item itself or its first whitespace-separated part (`sec_x 접근 권한`). A section ID cites that
    section. The Scanner cites inventory IDs instead: `scan:f_…` cites every section of that indexed file (a code file
    is one whole-file section) and `scan:sf_…` the section holding that fact, from the `factIds` that `inspan scan index`
    writes into each section. A heading without a body of its own (only subsections) is not counted, so a citation of
    it, or of a fact on its heading line, cites its counted subsections, as `--group` would hand them over.
    A scan file ID is a hash of the file's content and changes when the file is edited, and a fact ID changes when its
    line moves; the old IDs that `bulk rebase` keeps in the ledger's `previousFileIds` still cite the file at that path
    (every counted section of it). An old file ID the scanner gave to another file (a copy with the same content) keeps
    citing its old path. `scan:inventory` and unknown IDs cite nothing.
    """
    children = {}
    for section in index['sections']:
        children.setdefault(section['parentId'], []).append(section)
    covered = {}

    def counted(section):
        if section['id'] not in covered:
            covered[section['id']] = ([section['id']] if section['leaf'] or section['bytes'] > 0 else
                                      [item for child in children.get(section['id'], ()) for item in counted(child)])
        return covered[section['id']]

    targets, by_path = {}, {}
    for section in index['sections']:
        ids = counted(section)
        targets[section['id']] = list(ids)
        if section['leaf'] or section['bytes'] > 0:
            targets.setdefault('scan:' + section['fileId'], []).append(section['id'])
            by_path.setdefault(section['path'], []).append(section['id'])
        for fact_id in section.get('factIds', ()):
            targets.setdefault('scan:' + fact_id, []).extend(ids)
    # rebase keeps only IDs the new index lacks or gave to another path, so a kept entry wins over the current ID.
    for file_id, path in ((ledger or {}).get('previousFileIds') or {}).items():
        if path in by_path:
            targets['scan:' + file_id] = list(by_path[path])
    return targets


def cited_sections(refs, targets):
    """Section IDs a list of sourceRefs items cites, in first-mention order."""
    found = {}
    for ref in refs if isinstance(refs, (list, tuple)) else ():
        if isinstance(ref, str):
            for section_id in targets.get(cited_section(ref), ()):
                found[section_id] = None
    return list(found)


def citing_changes(changes):
    """Live, non-reverted ChangeSets with at least one operation `sourceRefs`, sorted by ID."""
    return [changes[change_id] for change_id in sorted(changes)
            if changes[change_id].get('status') in LIVE_STATUSES
            and any(op.get('sourceRefs') for op in changes[change_id].get('operations', []))
            and not is_reverted(changes, change_id)]


def bulk_where(ledger, index, ref, *, project=None):
    """Read-only: the counted sections a reference names, their ledger state, and the Nodes and Edges tied to them.

    The ledger keeps no per-Node source link. An operation of any live ChangeSet whose own `sourceRefs` names the
    section (compiled from the Proposal operation's `sourceRefs`) is an exact match: its Node comes first with
    `match: sourceRef`, its Edge is listed under `edges`, whichever batch wrote it (a later batch citing a priority
    reference, or an earlier batch of a rebatched section). A cited Artifact operation (create or update) makes the
    Nodes that Artifact is bound to now exact matches too (`artifactIds`). The Nodes bound by the Artifact registered
    at the section's file follow with `match: binding`: a model fact about the whole file, not a citation. Every other
    Node the section's reflecting ChangeSet wrote follows with `match: text`. All kinds carry `score`, the words shared
    between the section heading (and anchor) and the Node's title/summary, and are ordered by it within their kind.
    Without operation `sourceRefs` and Artifacts only text matches remain, as before.
    """
    checked_ledger(ledger)
    store = store_path(project) if project is not None else recorded_store(ledger)
    from .ledger_core import project_records, question_refs
    changes, current_nodes = project_records(store)
    kept_questions = question_refs(current_nodes)
    states = section_states(ledger, index, changes=changes)
    targets = citation_targets(index, ledger)
    citing = [(change, op, set(cited_sections(op.get('sourceRefs', ()), targets)))
              for change in citing_changes(changes) for op in change['operations']]
    chosen = [section for section in _where_sections(index, ref) if section['id'] in states]
    query = ModelQuery(store) if chosen else None
    at_path = artifacts_by_path(query) if chosen else {}
    items, outside = [], []
    for section in chosen:
        entry = states[section['id']]
        if app_path(index, store, section['path']) is None and (store.parent / section['path']).is_file():
            # The same file sits in the project's application, so the index was read from another copy (a moved
            # project); a design index kept outside the application has no such file and gets no warning.
            outside.append(section['path'])
        terms = text_terms(' '.join(section['headingPath'] + [section['anchor'] or '']))
        # A cited deletion removed the Node, Edge or Artifact on purpose; only ones an operation wrote or changed are listed.
        cited_nodes, cited_edges, cited_artifacts = {}, {}, {}
        for change, op, cites in citing:
            if section['id'] not in cites:
                continue
            if op['entity'] == 'node' and op['action'] in ('create', 'update', 'transition', 'restore'):
                cited_nodes.setdefault(op['targetId'], []).append(change['id'])
            elif op['entity'] == 'edge' and op['action'] in ('create', 'update'):
                cited_edges.setdefault(op['targetId'], []).append(change['id'])
            elif op['entity'] == 'artifact' and op['action'] in ('create', 'update'):
                cited_artifacts.setdefault(op['targetId'], []).append(change['id'])
        # Artifacts: the cited ones (their bindings are exact) and the one registered at this file (binding-derived).
        registered = at_path.get(app_path(index, store, section['path']))
        artifacts, missing_artifacts, bound = [], [], {}
        for artifact_id in sorted(set(cited_artifacts) | ({registered['id']} if registered else set())):
            artifact = query.artifacts.get(artifact_id)
            if artifact is None:
                missing_artifacts.append(artifact_id); continue
            cited = artifact_id in cited_artifacts
            artifacts.append({'id': artifact_id, 'path': artifact['path'], 'match': 'sourceRef' if cited else 'path',
                              'changeSetIds': sorted(set(cited_artifacts.get(artifact_id, ())))})
            for binding in artifact['bindings']:
                bound.setdefault(binding['nodeId'], []).append(_binding_summary(artifact_id, binding))
                if cited:
                    cited_nodes.setdefault(binding['nodeId'], []).extend(cited_artifacts[artifact_id])
        text_nodes = entry['nodeIds'] if entry['state'] == 'reflected' else []
        candidates, missing = [], []
        for node_id in sorted(set(text_nodes) | set(cited_nodes) | set(bound)):
            try:
                node = query.get_node(node_id)
            except (NotFoundError, BrokenRecordError):
                missing.append(node_id); continue
            match = 'sourceRef' if node_id in cited_nodes else 'binding' if node_id in bound else 'text'
            candidate = {'id': node_id, 'layer': node['layer'], 'type': node['type'], 'title': node['title'], 'match': match,
                         'changeSetIds': (sorted(set(cited_nodes[node_id])) if match == 'sourceRef' else
                                          [entry['changeSetId']] if node_id in text_nodes else []),
                         'score': term_score(terms, node['title'], node.get('summary', ''))}
            if node_id in bound:
                candidate.update(artifactIds=sorted({item['artifactId'] for item in bound[node_id]}), bindings=bound[node_id])
            candidates.append(candidate)
        rank = {'sourceRef': 0, 'binding': 1, 'text': 2}
        candidates.sort(key=lambda item: (rank[item['match']], -item['score'], item['id']))
        edges, missing_edges = [], []
        for edge_id in sorted(cited_edges):
            edge = query.edges.get(edge_id)
            if edge is None:
                missing_edges.append(edge_id)
            else:
                edges.append({'id': edge_id, 'from': edge['from'], 'to': edge['to'], 'type': edge['type'],
                              'changeSetIds': sorted(set(cited_edges[edge_id]))})
        items.append({'id': section['id'], 'path': section['path'], 'anchor': section['anchor'],
                      'headingPath': section['headingPath'], 'state': entry['state'], 'batchIds': entry['batchIds'],
                      'changeSetId': entry['changeSetId'], 'candidates': candidates, 'missingNodeIds': missing,
                      'missingSourceRefNodeIds': [node_id for node_id in missing if node_id in cited_nodes],
                      'edges': edges, 'missingEdgeIds': missing_edges,
                      'artifacts': artifacts, 'missingArtifactIds': missing_artifacts})
    return {'kind': 'bulk_where', 'ref': ref, 'indexHash': ledger['indexHash'], 'ledgerHash': document_hash(ledger),
            'count': len(items), 'sections': items,
            # An index read from another folder than the project's application (a moved copy) maps no file to a
            # registered Artifact: say so instead of silently listing no binding candidates.
            'warnings': ([{'code': 'index_root_outside_project', 'paths': sorted(set(outside))[:20], 'count': len(set(outside)),
                           'message': 'these indexed files lie outside the project\'s application folder, so their registered '
                                      'Artifacts and binding candidates cannot be found, although the same paths exist there; '
                                      'pass --root with the folder that holds the sources now (moved project or another checkout)'}]
                         if outside and query is not None and query.artifacts else []),
            'notes': ['match: sourceRef means an operation of a live ChangeSet cites this section in its sourceRefs '
                      '(its section ID, or for a scan index scan:f_<file> / scan:sf_<fact> inside it), '
                      'from this section\'s batch or any other (changeSetIds names them); a cited create/update_artifact '
                      'makes every Node that Artifact is bound to now a sourceRef match (artifactIds, bindings). '
                      'match: binding Nodes are bound by the Artifact registered at this section\'s file (artifacts with '
                      'match: path): a file-level model fact, not a citation. match: text Nodes were written '
                      'by the reflecting batch\'s ChangeSet (changeSetId) without citing the section: a batch-level text '
                      'match, not proven ownership. score counts words shared with the section heading.',
                      'edges are the Edges a live ChangeSet created or changed with an operation citing this section.',
                      'missingNodeIds were cited or written by those ChangeSets but are no longer in the model; '
                      'missingSourceRefNodeIds is the cited part of them. missingEdgeIds are cited Edges and '
                      'missingArtifactIds cited Artifacts no longer in the model.',
                      'Cited deletions are not listed. A section neither reflected, cited nor bound has no candidates.']}


def _file_by_ref(index, ref):
    """One indexed file named by its file ID, full path, or a unique '/'-suffix of the path (NFC)."""
    ref = nfc(ref)
    files = index['files']
    found = [file for file in files if file['fileId'] == ref or nfc(file['path']) == ref]
    if not found:
        found = [file for file in files if nfc(file['path']).endswith('/' + ref)]
    if not found:
        raise BulkInputError('UNKNOWN_FILE', f'no indexed file is {ref} or ends with /{ref}')
    if len(found) > 1:
        raise BulkInputError('AMBIGUOUS_PATH', f'{ref} matches {len(found)} indexed files: '
                                               f'{", ".join(file["path"] for file in found)}; give more of the path')
    return found[0]


_SECTION_ID = re.compile(r'sec_[0-9a-f]{16}(?:\.\d+)?')


def cited_section(ref):
    """The section ID a sourceRefs item names: the item, or its first whitespace-separated token."""
    return ref.split(None, 1)[0] if ref else ''


def source_map(ledger, index, *, project=None, file=None):
    """Read-only: every counted section, Node and open question of a ledger, each tied to its source document.

    One pass over the ledger, the index and the project's live ChangeSets (what `bulk where` does for one
    reference, for all of them). A Node is `exact` for a section when an operation of a live, non-reverted
    ChangeSet cites it in `sourceRefs`; it is `approx` for a batch when that batch's reflecting ChangeSet
    wrote it without citing any section (the file and the best-scoring section of the batch are a guess).
    Questions come from the batches' copies of their Proposals (`bulk link --proposal-file`); their
    `relatedOpIds` are resolved to Node IDs through the applied ChangeSet's operation IDs. `file` narrows
    the files, sections, Nodes and questions to one indexed file.

    A cited Artifact operation (create or update) makes every Node that Artifact is bound to now `exact` for the
    section (the exact entry names `artifactIds`): the citation ties the section to the file, the bindings tie the file
    to Nodes. It does not move the Node's origin: a Node no Node operation cites keeps its `approx` origin batch, and
    its `batchIds`/`fileIds` list both. Sections and files also list `boundNodeIds`, the Nodes bound by the Artifact registered at the file's
    application path, cited or not: a file-level model fact, kept apart from exact and approx.
    """
    checked_ledger(ledger)
    store = store_path(project) if project is not None else recorded_store(ledger)
    from .ledger_core import project_records, question_refs
    changes, current_nodes = project_records(store)
    kept_questions = question_refs(current_nodes)
    states = section_states(ledger, index, changes=changes)
    sections = {section['id']: section for section in index['sections']}
    only = _file_by_ref(index, file)['fileId'] if file is not None else None
    files = [item for item in index['files'] if only is None or item['fileId'] == only]
    file_ids = {item['fileId'] for item in files}
    counted = [section for section in index['sections'] if section['id'] in states and section['fileId'] in file_ids]
    query = ModelQuery(store)
    # Exact: operation citations of any live ChangeSet, keyed by section; a cited Artifact stands for its bound Nodes.
    exact = {}  # sectionId → {nodeId: [changeSetIds]}
    via = {}  # sectionId → {nodeId: {artifactIds}}
    cited_nodes = set()  # Nodes a Node operation cites; a Node reached only through an Artifact keeps its approx origin
    targets = citation_targets(index, ledger)
    for change in citing_changes(changes):
        for op in change['operations']:
            if op.get('entity') == 'node' and op.get('action') in ('create', 'update', 'transition', 'restore'):
                node_ids, artifact = [op['targetId']], None
            elif op.get('entity') == 'artifact' and op.get('action') in ('create', 'update'):
                artifact = query.artifacts.get(op['targetId'])
                node_ids = sorted({binding['nodeId'] for binding in artifact['bindings']}) if artifact else []
            else:
                continue
            for section_id in cited_sections(op.get('sourceRefs', ()), targets):
                for node_id in node_ids:
                    exact.setdefault(section_id, {}).setdefault(node_id, []).append(change['id'])
                    if artifact is not None:
                        via.setdefault(section_id, {}).setdefault(node_id, set()).add(artifact['id'])
                    else:
                        cited_nodes.add(node_id)
    # Binding-derived: the Nodes bound by the Artifact registered at each indexed file.
    registered = artifacts_by_path(query)
    bound = {}
    for item in files:
        artifact = registered.get(app_path(index, store, item['path']))
        bound[item['fileId']] = sorted({binding['nodeId'] for binding in artifact['bindings']}) if artifact else []
    # Batches: what each one wrote, and which files and sections it covered.
    batches = []
    for batch in ledger['batches']:
        reflected, change_id, nodes, erased, note = (False, None, [], [], 'withdrawn' if batch.get('withdrawn') else 'unlinked')
        if batch['proposalId']:
            reflected, change_id, nodes, erased, note = change_state(changes, batch['proposalId'])
        covered = [section_id for section_id in batch['sectionIds'] if section_id in sections]
        batch_files = sorted({sections[section_id]['fileId'] for section_id in covered})
        created = sorted({op['targetId'] for op in changes.get(change_id, {}).get('operations', ())
                          if op.get('entity') == 'node' and op.get('action') == 'create'}) if reflected else []
        batches.append({'batchId': batch['batchId'], 'proposalId': batch['proposalId'], 'changeSetId': change_id,
                        'state': 'reflected' if reflected else note, 'sectionIds': covered, 'fileIds': batch_files,
                        'nodeIds': nodes if reflected else [],
                        'linkedNodeIds': linked_nodes(changes, change_id, nodes) if reflected else [],
                        'createdNodeIds': created, 'erasedNodeIds': erased,
                        'questions': len(batch.get('questions', ())), 'assumptions': list(batch.get('assumptions', ()))})
    missing = set()
    node_entries = {}

    def node_entry(node_id):
        if node_id in node_entries or node_id in missing:
            return node_entries.get(node_id)
        try:
            node = query.get_node(node_id)
        except (NotFoundError, BrokenRecordError):
            missing.add(node_id)
            return None
        node_entries[node_id] = {'id': node_id, 'key': node['key'], 'layer': node['layer'], 'type': node['type'],
                                 'title': node['title'], 'exact': [], 'approx': None, 'batchIds': [], 'fileIds': []}
        return node_entries[node_id]

    section_items = []
    file_nodes = {file_id: {'exact': set(), 'approx': set()} for file_id in file_ids}
    for section in counted:
        entry = states[section['id']]
        cited = exact.get(section['id'], {})
        exact_ids = [node_id for node_id in sorted(cited) if node_entry(node_id) is not None]
        for node_id in exact_ids:
            artifact_ids = via.get(section['id'], {}).get(node_id)
            node_entries[node_id]['exact'].append({'sectionId': section['id'], 'changeSetIds': sorted(set(cited[node_id])),
                                                   **({'artifactIds': sorted(artifact_ids)} if artifact_ids else {})})
            file_nodes[section['fileId']]['exact'].add(node_id)
        section_items.append({'id': section['id'], 'fileId': section['fileId'], 'path': section['path'], 'anchor': section['anchor'],
                              'headingPath': section['headingPath'], 'state': entry['state'], 'batchIds': entry['batchIds'],
                              'changeSetId': entry['changeSetId'], 'exactNodeIds': exact_ids,
                              'boundNodeIds': bound[section['fileId']],
                              'missingNodeIds': sorted(node_id for node_id in cited if node_id in missing)})
    # Approx: Nodes a reflected batch wrote without citing any section go to every file of the batch, with the
    # best-scoring section of the batch as a hint. A cited Artifact ties a code file to the Nodes it is bound to; it
    # does not make that file the origin of a Node another batch wrote, so only a Node operation's citation counts here.
    for batch in batches:
        if batch['state'] != 'reflected':
            continue
        heading_terms = {section_id: text_terms(' '.join(sections[section_id]['headingPath'] + [sections[section_id]['anchor'] or '']))
                         for section_id in batch['sectionIds']}
        for node_id in batch['nodeIds']:
            node = node_entry(node_id)
            if node is None or node_id in cited_nodes:
                continue
            node['batchIds'].append(batch['batchId'])
            if node['approx'] is not None and node_id not in batch['createdNodeIds']:
                continue  # the batch that created the Node is its origin; later updates only add to batchIds
            best = max(((term_score(terms, node['title'], query.get_node(node_id).get('summary', '')), section_id)
                        for section_id, terms in heading_terms.items()), default=(0, None))
            node['approx'] = {'batchId': batch['batchId'], 'changeSetId': batch['changeSetId'],
                              'bestSectionId': best[1] if best[0] > 0 else None, 'score': best[0]}
            # With a heading hint the Node goes to that section's file only; without one, to every file of the batch.
            homes = [sections[best[1]]['fileId']] if best[0] > 0 else batch['fileIds']
            for file_id in homes:
                if file_id in file_nodes:
                    file_nodes[file_id]['approx'].add(node_id)
    for node in node_entries.values():
        approx_files = []
        if node['approx']:
            best = node['approx']['bestSectionId']
            approx_files = [sections[best]['fileId']] if best else next(batch['fileIds'] for batch in batches
                                                                        if batch['batchId'] == node['approx']['batchId'])
        if node['exact']:  # a Node exact only through an Artifact keeps its approx origin batch and files too
            node['batchIds'] = sorted({batch_id for item in node['exact'] for batch_id in states[item['sectionId']]['batchIds']}
                                      | set(node['batchIds']))
            node['fileIds'] = sorted({sections[item['sectionId']]['fileId'] for item in node['exact']} | set(approx_files))
        elif node['approx']:
            node['fileIds'] = approx_files
    # Questions: copied from the Proposals at link time; related operations resolve to Nodes through the ChangeSet.
    questions = []
    for batch, record in zip(batches, ledger['batches']):
        change = changes.get(batch['changeSetId']) if batch['changeSetId'] else None
        op_targets = {op['id']: op['targetId'] for op in (change or {}).get('operations', ())
                      if op.get('entity') == 'node' and 'targetId' in op} if batch['state'] == 'reflected' else {}
        batch_file_ids = batch['fileIds']
        for question in record.get('questions', ()):
            cited = [section_id for section_id in dict.fromkeys(_SECTION_ID.findall(question['text'])) if section_id in sections]
            related = sorted({op_targets[op_id] for op_id in question.get('relatedOpIds', ()) if op_id in op_targets})
            q_files = sorted({sections[section_id]['fileId'] for section_id in cited}) or batch_file_ids
            if only is not None and only not in q_files:
                continue
            questions.append({'id': question['id'], 'batchId': batch['batchId'], 'proposalId': batch['proposalId'],
                              'blocking': question['blocking'], 'text': question['text'],
                              'relatedOpIds': list(question.get('relatedOpIds', ())), 'relatedNodeIds': related,
                              'sectionIds': cited, 'fileIds': q_files, 'batchState': batch['state'],
                              'state': question_state(batch['state'], question['blocking'],
                                                      kept_questions.get(f"{batch['proposalId']}#{question['id']}"))})
    file_items = []
    for item in files:
        own = [section for section in section_items if section['fileId'] == item['fileId']]
        own_questions = [question for question in questions if item['fileId'] in question['fileIds']]
        file_items.append({'fileId': item['fileId'], 'path': item['path'], 'classification': item['classification'], 'split': item['split'],
                           'sections': len(own), 'states': {state: sum(section['state'] == state for section in own) for state in STATES},
                           'batchIds': sorted({batch_id for section in own for batch_id in section['batchIds']}),
                           'exactNodeIds': sorted(file_nodes[item['fileId']]['exact']),
                           'approxNodeIds': sorted(file_nodes[item['fileId']]['approx'] - file_nodes[item['fileId']]['exact']),
                           'boundNodeIds': bound[item['fileId']],
                           'questions': len(own_questions), 'blockingQuestions': sum(question['blocking'] for question in own_questions)})
    shown = {node_id: node for node_id, node in node_entries.items() if only is None or only in node['fileIds']}
    return {'kind': 'source_map', 'root': ledger['root'], 'project': str(store), 'ledgerRevision': ledger['revision'],
            'ledgerHash': document_hash(ledger), 'indexHash': ledger['indexHash'], 'file': file,
            'counts': {'files': len(file_items), 'sections': len(section_items),
                       'nodes': {'exact': sum(bool(node['exact']) for node in shown.values()),
                                 'approx': sum(not node['exact'] and bool(node['approx']) for node in shown.values()),
                                 'total': len(shown)},
                       'questions': {'total': len(questions), 'blocking': sum(question['blocking'] for question in questions)},
                       'missingNodeIds': sorted(missing)},
            'files': file_items, 'sections': section_items, 'batches': batches,
            'nodes': {node_id: shown[node_id] for node_id in sorted(shown)}, 'questions': questions,
            'notes': ['exact: an operation of a live ChangeSet cites the section in its sourceRefs (its section ID, or for a '
                      'scan index scan:f_<file> / scan:sf_<fact> inside it). approx: the batch\'s '
                      'ChangeSet wrote the Node without citing any section (a Node exact only through a cited Artifact '
                      'keeps it as its origin); bestSectionId is the batch section sharing most '
                      'heading words with the Node title, a hint and not ownership.',
                      'A file\'s approxNodeIds are the uncited Nodes whose bestSectionId lies in the file, plus every uncited '
                      'Node without a hint of every batch that touched the file.',
                      'questions are the batches\' copies of their Proposals (bulk link --proposal-file); relatedNodeIds come '
                      'from the applied ChangeSet\'s operation IDs, sectionIds from section IDs written in the question text. '
                      'An answer goes into a new Proposal; nothing here records it.']}


def source_map_markdown(result, lang='en'):
    """The source map as Markdown (`source_report.render_source_map`); the GUI's source-map report uses the same renderer."""
    from .source_report import render_source_map
    return render_source_map(result, 'markdown', lang)['content']


# --- open questions (open-items `questions`) -------------------------------------------------------------------

QUESTION_STATES = ('open', 'stale', 'carried', 'moved', 'answered', 'withdrawn')
QUESTION_PATHS = 3  # paths of the documents a question row names at most


def question_state(batch_state, blocking, kept=None):
    """The state of a recorded question, read only from what the ledger holds: its batch's state (`source_map` batch
    `state`: reflected, withdrawn, not_applied, unlinked, reverted, status_*) and whether it blocks. The ledger records
    no answer, so no state says "answered". `stale`: an applied batch whose copy still holds a blocking question
    (compile refuses one, so the copy is from before the answer: ledger_status's `stale_questions`). `carried`:
    applied with a question that blocked nothing. `withdrawn`: its batch was withdrawn. `open`: anything else (not
    applied yet, no Proposal linked, rolled back, or a ChangeSet that is not live). The GUI reads the same rule."""
    if kept == 'resolved':
        return 'answered'
    if kept == 'open':
        return 'moved'
    if batch_state == 'reflected':
        return 'stale' if blocking else 'carried'
    if batch_state == 'withdrawn':
        return 'withdrawn'
    return 'open'


# Rows go stale first (the AI relinks the answered Proposal), then open with the blocking ones first, then carried;
# within each, in the ledger's batch order and the batch's own order.
_QUESTION_ORDER = {'stale': 0, 'open': 1, 'carried': 2}


def _question_rows(rows):
    """Drop withdrawn questions and order the rest (_QUESTION_ORDER); `rows` are in ledger order."""
    kept = [(position, row) for position, row in enumerate(rows) if row['state'] not in ('withdrawn', 'moved', 'answered')]
    kept.sort(key=lambda entry: (_QUESTION_ORDER[entry[1]['state']], entry[1]['state'] == 'open' and not entry[1]['blocking'],
                                 entry[0]))
    return [row for _, row in kept]


def _question_row(question, batch_id, proposal_id, change_id, batch_state, section_ids, paths, related, kept=None, batch_node_ids=()):
    return {'questionId': question['id'], 'batchId': batch_id, 'proposalId': proposal_id, 'changeSetId': change_id,
            'batchState': batch_state, 'state': question_state(batch_state, question['blocking'], kept),
            'blocking': bool(question['blocking']), 'text': question['text'], 'sectionIds': section_ids,
            'paths': paths[:QUESTION_PATHS], 'relatedNodeIds': related, 'batchNodeIds': sorted(batch_node_ids)}


def open_questions(ledger, index, *, project=None):
    """The questions the ledger's batches hold (`bulk link --proposal-file` copies), without withdrawn ones, in the
    order of _QUESTION_ORDER: [{questionId, batchId, proposalId, changeSetId, batchState, state, blocking, text,
    sectionIds, paths, relatedNodeIds}]. Lighter than `source_map`: no Node is resolved and no section scored, only
    each batch's ChangeSet state (`change_state`) and its operation IDs. `paths` are the indexed documents of the
    section IDs the text names, else of the batch's sections (QUESTION_PATHS at most). `questions_from_map` makes the
    same rows from a source map."""
    checked_ledger(ledger)
    store = store_path(project) if project is not None else recorded_store(ledger)
    from .ledger_core import project_records, question_refs
    changes, current_nodes = project_records(store)
    kept_questions = question_refs(current_nodes)
    sections = {section['id']: section for section in index['sections']}
    paths = {item['fileId']: item['path'] for item in index['files']}
    rows = []
    for batch in ledger['batches']:
        if not batch.get('questions'):
            continue
        reflected, change_id, state = False, None, 'withdrawn' if batch.get('withdrawn') else 'unlinked'
        if batch['proposalId']:
            reflected, change_id, _, _, note = change_state(changes, batch['proposalId'])
            state = 'reflected' if reflected else note
        op_targets = {op['id']: op['targetId'] for op in changes.get(change_id, {}).get('operations', ())
                      if op.get('entity') == 'node' and 'targetId' in op} if reflected else {}
        batch_files = sorted({sections[section_id]['fileId'] for section_id in batch['sectionIds'] if section_id in sections})
        for question in batch['questions']:
            cited = [section_id for section_id in dict.fromkeys(_SECTION_ID.findall(question['text'])) if section_id in sections]
            files = sorted({sections[section_id]['fileId'] for section_id in cited}) or batch_files
            related = sorted({op_targets[op_id] for op_id in question.get('relatedOpIds', ()) if op_id in op_targets})
            rows.append(_question_row(question, batch['batchId'], batch['proposalId'], change_id, state, cited,
                                      sorted(paths[file_id] for file_id in files if file_id in paths), related,
                                      kept_questions.get(f"{batch['proposalId']}#{question['id']}"),
                                      set(op_targets.values())))
    return _question_rows(rows)


def questions_from_map(data):
    """`open_questions` rows from a whole-ledger `source_map` result (the GUI's cached one): the same rows, read from the
    map's questions, batches and files."""
    batches = {batch['batchId']: batch for batch in data['batches']}
    paths = {item['fileId']: item['path'] for item in data['files']}
    rows = []
    for question in data['questions']:
        batch = batches[question['batchId']]
        rows.append(_question_row(question, question['batchId'], question['proposalId'], batch['changeSetId'],
                                  question['batchState'], list(question['sectionIds']),
                                  sorted(paths[file_id] for file_id in question['fileIds'] if file_id in paths),
                                  list(question['relatedNodeIds']),
                                  {'moved': 'open', 'answered': 'resolved'}.get(question.get('state'))))
    return _question_rows(rows)


def _ledger_questions(project, ledger, index, cwd, cache=None, batches=False):
    """ledger_questions of one ledger (or none given: find_ledger from `cwd`). `batches` adds `batches` {batchId:
    (sectionIds, question IDs it holds now)}, a withdrawn batch holding none (merge_questions)."""
    from .ledger_find import read_resolved, resolve_ledger
    found = resolve_ledger(project, ledger, index, cwd, cache)
    if found['status'] == 'none':
        return None
    if found['status'] not in ('found', 'given'):
        return found
    read = read_resolved(found)
    if read['status'] == 'unreadable':
        return read
    try:
        rows = open_questions(read['ledgerDocument'], read['indexDocument'], project=project)
    except (BulkInputError, ValueError, KeyError, TypeError, OSError) as exc:
        return {**{key: found[key] for key in ('ledger', 'index')}, 'status': 'unreadable', 'reason': 'LEDGER_UNREADABLE',
                'message': f"{found['ledger']}: {exc}"}
    answer = {'status': found['status'], 'ledger': found['ledger'], 'index': found['index'],
              'revision': read['ledgerDocument'].get('revision'), 'rows': rows}
    from ..core.bulk_input import from_scan
    if from_scan(read['indexDocument']):
        from .ledger_progress import scan_ledger_rows
        answer['scan'] = scan_ledger_rows(read['ledgerDocument'], read['indexDocument'], project=project, ledger_path=found['ledger'])
    if batches:
        answer['batches'] = {batch['batchId']: (tuple(batch['sectionIds']), set() if batch.get('withdrawn') else
                                                {question['id'] for question in batch.get('questions') or ()})
                             for batch in read['ledgerDocument']['batches']}
    return answer


def merge_questions(answers):
    """The rows of several read ledgers (`_ledger_questions` answers with `batches`, in the order given) as one list
    and the questions a newer ledger no longer holds: (rows, superseded [{questionId, batchId, ledger}]).

    A question carried in several chains (the same batchId and questionId) is one row, the one of the ledger with the
    highest `revision` (the first given on a tie), with `ledger`, `index` and `revision` of that ledger and `ledgers`
    (every ledger that holds it, in the order given). A question is left out when a ledger of a higher revision than
    that one holds the same batch (the same batchId and sectionIds) without it: the batch was linked again there
    without the question (answered) or withdrawn. Ordered as open_questions orders (stale, open blocking first,
    carried), each by first appearance."""
    merged, order = {}, []
    for answer in answers:
        for row in answer['rows']:
            key = (row['batchId'], row['questionId'])
            here = {**row, 'ledger': answer['ledger'], 'index': answer['index'], 'revision': answer['revision']}
            if key not in merged:
                order.append(key)
                merged[key] = {**here, 'ledgers': [answer['ledger']]}
                continue
            kept = merged[key]
            ledgers = kept['ledgers'] + [answer['ledger']]
            if (answer['revision'] or 0) > (kept['revision'] or 0):
                kept = here
            merged[key] = {**kept, 'ledgers': ledgers}
    kept, settled = [], []
    for key in order:
        row = merged[key]
        newer = next((answer['ledger'] for answer in answers if (answer['revision'] or 0) > (row['revision'] or 0)
                      and key[0] in answer['batches'] and key[1] not in answer['batches'][key[0]][1]
                      and answer['batches'][key[0]][0] == _batch_sections(answers, row)), None)
        if newer is None:
            kept.append(row)
        else:
            settled.append({'questionId': key[1], 'batchId': key[0], 'ledger': newer})
    return _question_rows(kept), settled


def _batch_sections(answers, row):
    """The sectionIds of a row's batch in the ledger the row was taken from."""
    answer = next(answer for answer in answers if answer['ledger'] == row['ledger'])
    return answer['batches'][row['batchId']][0]


def ledger_questions(project, *, ledger=None, index=None, cwd=None):
    """What open-items reads as its `questions` category (`open_items(questions=...)`): the ledger `resolve_ledger`
    names (the pair given, the index found for a ledger given alone, or `find_ledger` from `cwd`) and its
    `open_questions`. None when no ledger is there (the category is `off`). {status: found|given, ledger, index,
    revision, rows} when one is read; {status: ambiguous|truncated|no_index|unreadable, reason, message, ...} when
    none can be read (the category is `not_checked`).

    `ledger` may also be a list of ledger files and folders (`open-items --ledger`, repeated); a folder stands for its
    newest ledgers (`ledger_find.ledgers_in`), and `index`, when given, is taken for every ledger. When that names one
    ledger the answer is the one above. When it names more, each is read as above and their rows are merged
    (`merge_questions`): {status: given, merged: true, ledger: None, index: None, revision: None, rows, ledgers:
    [{ledger, index, revision, questions}], unread: [{ledger, status, reason, message}], superseded: [{questionId,
    batchId, ledger}]}; when none of them can be read, the first one's answer with every `message` joined."""
    from .ledger_find import absolute, ledgers_in, not_chosen
    if ledger is None or isinstance(ledger, (str, Path)):
        return _ledger_questions(project, ledger, index, cwd)
    paths, unread = [], []
    for value in ledger:
        path = absolute(value)
        if not path.is_dir():
            paths.append(str(path))
            continue
        found = ledgers_in(path)
        if found['status'] == 'found':
            paths += found['ledgers']
        elif found['status'] == 'truncated':
            unread.append({**not_chosen(found), 'ledger': str(path)})
        else:
            unread.append({'status': 'unreadable', 'reason': 'LEDGER_UNREADABLE', 'ledger': str(path),
                           'message': f'{path}: no ledger in this folder or the folders directly below it'})
    paths = list(dict.fromkeys(paths))
    if len(paths) == 1 and not unread:
        return _ledger_questions(project, paths[0], index, cwd)
    cache, read = {}, []
    for path in paths:
        answer = _ledger_questions(project, path, index, cwd, cache, batches=True)
        if answer is not None and answer['status'] in ('found', 'given'):
            read.append(answer)
        elif answer is not None:
            unread.append({**answer, 'ledger': answer.get('ledger') or path})
    unread = [{key: item.get(key) for key in ('ledger', 'status', 'reason', 'message')} for item in unread]
    if not read:
        first = unread[0] if unread else {'status': 'unreadable', 'reason': 'LEDGER_UNREADABLE', 'message': 'no ledger'}
        return {**first, 'message': ' '.join(item['message'] for item in unread) or first['message'],
                'ledgers': [item['ledger'] for item in unread]}
    rows, superseded = merge_questions(read)
    scans = [answer for answer in read if 'scan' in answer]
    scan = {'rows': [{**row, 'ledger': answer['ledger']} for answer in scans for row in answer['scan']['rows']],
            'info': [row for answer in scans for row in answer['scan']['info']],
            'sourcePaths': sorted({path for answer in scans for path in answer['scan']['sourcePaths']})}
    return {'status': 'given', 'merged': True, 'ledger': None, 'index': None, 'revision': None, 'rows': rows,
            'ledgers': [{'ledger': answer['ledger'], 'index': answer['index'], 'revision': answer['revision'],
                         'questions': len(answer['rows'])} for answer in read],
            'unread': unread, 'superseded': superseded, **({'scan': scan} if scans else {})}
