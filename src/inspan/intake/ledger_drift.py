"""Stage ⑤ of bulk input: source-change tracking (`bulk drift`) and pointing a ledger at a rebuilt index (`bulk rebase`)."""
import codecs

from ..core.bulk_input import (MAX_FILE_BYTES, checked_index, cut_text, index_content_hash, reindex_hint, section_label,
                         source_path, whole_file_ids)
from ..core.resources import SCHEMA_VERSION
from ..core.file_fingerprint import FingerprintError, read_source_file
from .ledger_core import (batched_sections, checked_ledger, matching_units, next_revision, project_changes,
                          recorded_store, section_states, store_path)
from ..core.model_store import StoreError, document_hash, project_access


def _recut(index):
    """(sections by file path, files that could not be read) from the sources as they are now."""
    current, missing = {}, []
    for file in index['files']:
        try:
            snapshot = read_source_file(source_path(index['root'], file['path']), capture_bytes=MAX_FILE_BYTES)
            text = codecs.decode(snapshot['bytes'], 'utf-8-sig')
        except FingerprintError as error:
            missing.append({'path': file['path'], 'reason': error.code}); continue
        except UnicodeDecodeError:
            missing.append({'path': file['path'], 'reason': 'NOT_TEXT'}); continue
        sections, _ = cut_text(text, file['path'], file['fileId'])
        current[file['path']] = {'sha256': snapshot['sha256'], 'sections': sections}
    return current, missing


def bulk_drift(ledger, index, *, project=None):
    """Read-only report of indexed sections whose source text changed, vanished, moved or appeared.

    Nothing is rebuilt and no original is copied: the index holds only hashes, so the report says
    which sections differ and which batches, ChangeSets and Nodes came from them. A changed section
    is a candidate to re-read; it is not evidence that a Node is wrong (same rule as code drift).
    """
    checked_ledger(ledger)
    store = store_path(project) if project is not None else recorded_store(ledger)
    states = section_states(ledger, index, changes=project_changes(store))
    current, missing = _recut(index)
    old = {section['id']: section for section in index['sections']}
    new = {section['id']: section for path in current for section in current[path]['sections']}
    missing_paths = {item['path'] for item in missing}
    items = []

    def describe(section, kind, severity, **extra):
        state = states.get(section['id'])
        return {'kind': kind, 'severity': severity, 'sectionId': section['id'], 'path': section['path'],
                'headingPath': section['headingPath'], 'anchor': section['anchor'],
                'state': state['state'] if state else None, 'batchIds': state['batchIds'] if state else [],
                'changeSetId': state['changeSetId'] if state else None, 'nodeIds': state['nodeIds'] if state else [], **extra}

    removed = [section for section_id, section in old.items() if section_id not in new and section['path'] not in missing_paths]
    added = [section for section_id, section in new.items() if section_id not in old]
    by_hash = {}
    for section in added:
        if section['bytes']:
            by_hash.setdefault(section['sha256'], []).append(section)
    moved_new = set()
    for section in removed:
        twins = by_hash.get(section['sha256']) if section['bytes'] else None
        if twins:
            twin = twins.pop(0); moved_new.add(twin['id'])
            items.append(describe(section, 'moved', 'info', newSectionId=twin['id'], newPath=twin['path'],
                                  newHeadingPath=twin['headingPath']))
        else:
            items.append(describe(section, 'removed', 'warning' if states.get(section['id'], {}).get('state') == 'reflected' else 'info',
                                  bytesBefore=section['bytes']))
    unchanged = 0
    for section_id, section in old.items():
        if section['path'] in missing_paths or section_id not in new:
            continue
        now = new[section_id]
        if now['sha256'] == section['sha256']:
            unchanged += 1
        else:
            state = states.get(section_id, {}).get('state')
            items.append(describe(section, 'changed', 'warning' if state in ('reflected', 'batched') else 'info',
                                  bytesBefore=section['bytes'], bytesAfter=now['bytes'],
                                  lineStart=now['lineStart'], lineEnd=now['lineEnd']))
    for section in added:
        if section['id'] not in moved_new:
            items.append({'kind': 'added', 'severity': 'info', 'sectionId': section['id'], 'path': section['path'],
                          'headingPath': section['headingPath'], 'anchor': section['anchor'], 'state': 'unindexed',
                          'batchIds': [], 'changeSetId': None, 'nodeIds': [], 'bytesAfter': section['bytes']})
    for item in missing:
        affected = [section for section in index['sections'] if section['path'] == item['path']]
        items.append({'kind': 'file_missing', 'severity': 'warning', 'path': item['path'], 'reason': item['reason'],
                      'sections': len(affected),
                      'nodeIds': sorted({node for section in affected for node in states.get(section['id'], {}).get('nodeIds', [])})})
    files = [{'path': file['path'], 'state': 'missing' if file['path'] in missing_paths else
              'current' if current[file['path']]['sha256'] == file['sha256'] else 'changed'} for file in index['files']]
    reported = {item['path'] for item in items}
    for file in files:
        if file['state'] == 'changed' and file['path'] not in reported:
            affected = [section for section in index['sections'] if section['path'] == file['path']]
            items.append({'kind': 'file_changed', 'severity': 'warning', 'path': file['path'], 'sections': len(affected),
                          'nodeIds': sorted({node for section in affected for node in states.get(section['id'], {}).get('nodeIds', [])}),
                          'message': 'the file bytes changed (line endings, BOM or trailing spaces) but no section text did; '
                                     'batch and section refuse it until the index is rebuilt'})
    order = {'file_missing': 0, 'file_changed': 1, 'changed': 2, 'removed': 3, 'moved': 4, 'added': 5}
    items.sort(key=lambda item: (order[item['kind']], item['path'], item.get('sectionId') or ''))
    counts = {kind: sum(item['kind'] == kind for item in items) for kind in order}
    counts.update(unchanged=unchanged, warning=sum(item['severity'] == 'warning' for item in items),
                  info=sum(item['severity'] == 'info' for item in items))
    whole = whole_file_ids(index)
    suggestion = _drift_suggestion([{**item, 'label': section_label(old[item['sectionId']], whole)}
                                    for item in items if item['kind'] in ('changed', 'removed') and item['nodeIds']],
                                   'prop_bulk_drift_' + document_hash({'ledgerHash': document_hash(ledger), 'indexHash': ledger['indexHash'],
                                                                       'files': {path: current[path]['sha256'] for path in current},
                                                                       'missing': sorted(missing_paths)})[:16])
    return {'kind': 'bulk_drift', 'root': index['root'], 'indexHash': ledger['indexHash'], 'ledgerHash': document_hash(ledger),
            'indexCurrent': not items, 'counts': counts, 'files': files, 'items': items, 'suggestedProposal': suggestion,
            'notes': ['A changed section is a candidate to re-read; it does not prove the Nodes from its batch are wrong.',
                      'The index stores hashes only, so the previous text is not available here; read the Nodes and the current section.',
                      f'To track the new text, {reindex_hint(index).replace("see inspan bulk drift, then ", "")}; rebase reports '
                      'the batched and reflected sections whose text changed (changedSections).']}


def _drift_suggestion(items, proposal_id):
    if not items:
        return None
    questions = []
    for number, item in enumerate(items, 1):
        where = item['label']
        verb = 'changed' if item['kind'] == 'changed' else 'was removed'
        questions.append({'id': f'q_drift_{number:03d}', 'blocking': True,
                          'text': f"Section {item['sectionId']} ({item['path']}: {where}) {verb} after batch "
                                  f"{', '.join(item['batchIds'])} was applied as {item['changeSetId']}. Re-read it and decide whether "
                                  f"Nodes {', '.join(item['nodeIds'])} need an update_node, a new Node, or no change."})
    return {'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'needs_clarification',
            'summary': 'Source sections changed after their batch was reflected. Each question names the section and the Nodes '
                       'that came from its batch; replace the questions with update_node operations after reading both.',
            'sourceRefs': [item['sectionId'] for item in items], 'operations': [], 'questions': questions}


def rebase_ledger(ledger, index, new_index, *, project=None):
    """Point a ledger at a rebuilt index of the same sources; batches and decisions are kept as history.

    Section IDs survive body edits, so a rebuilt index normally keeps them; IDs that vanished are
    reported in the result and stay in their batch records (they were handed over at the time).
    Rebasing accepts the new text: every section of a batch whose hash differs between the two indexes is
    reported in `changedSections` with its state (reflected sections came into the model from the old text; read
    them again or run `bulk drift --suggest-out` on the old ledger first). A new index built in another folder
    (the project moved, another checkout) is accepted with a `root_changed` warning and the ledger records the new
    root. `project` records a moved project in the ledger (and is read for the states); otherwise the ledger's
    project is read, and when it cannot be read the states are `unknown`. Scan IDs the new index no longer gives the same
    path go to `previousFileIds` with their path, so citations of them still resolve: file IDs (a hash of the content),
    fact IDs (their key has the line number) and a duplicate copy's file ID the scanner now gives to the other copy
    (`reused_file_ids` warning). An old ID whose path the new index lacks (renamed or deleted) cites nothing and is
    dropped, so the map does not grow without bound.
    """
    matching_units(ledger, index)
    checked_index(new_index)
    result = next_revision(ledger)
    result['previousIndexHash'] = ledger['indexHash']
    result['indexHash'] = document_hash(new_index)
    result['indexContentHash'] = index_content_hash(new_index)
    result['root'] = new_index['root']
    # A scan file ID is a hash of the file's content and a fact ID has its line: keep each old ID the new index no
    # longer gives the same path, with that path, so `scan:f_<old>` / `scan:sf_<old>` citations in applied ChangeSets
    # still cite that file (citation_targets). A file ID reused for another copy is kept too and wins there.
    new_paths = {file['fileId']: file['path'] for file in new_index['files']}
    new_facts = {fact_id for section in new_index['sections'] for fact_id in section.get('factIds', ())}

    live_paths = set(new_paths.values())

    def stale(scan_id, path):  # an old ID whose path the new index lacks cites nothing: drop it so the map stays bounded
        return scan_id not in new_facts and new_paths.get(scan_id) != path and path in live_paths

    previous = {scan_id: path for scan_id, path in (ledger.get('previousFileIds') or {}).items() if stale(scan_id, path)}
    recorded = {file['fileId']: file['path'] for file in index['files'] if stale(file['fileId'], file['path'])}
    recorded.update({fact_id: section['path'] for section in index['sections'] for fact_id in section.get('factIds', ())
                     if stale(fact_id, section['path'])})
    previous.update(recorded)
    if previous:
        result['previousFileIds'] = dict(sorted(previous.items()))
    else:
        result.pop('previousFileIds', None)
    store = store_path(project) if project is not None else recorded_store(ledger)
    if project is not None:
        with project_access(store, mode='read'):
            pass  # a recorded project must exist and be readable
        result['project'] = str(store)
    known = {section['id'] for section in new_index['sections']}
    dropped = sorted({section_id for batch in ledger['batches'] for section_id in batch['sectionIds'] if section_id not in known}
                     | {decision['sectionId'] for decision in ledger['decisions'] if decision['sectionId'] not in known})
    before = {section['id']: section['sha256'] for section in index['sections']}
    after = {section['id']: section['sha256'] for section in new_index['sections']}
    handed = batched_sections(ledger)
    changed_ids = [section['id'] for section in index['sections']
                   if section['id'] in handed and section['id'] in after and after[section['id']] != before[section['id']]]
    try:
        states = section_states(ledger, index, changes=project_changes(store)) if changed_ids else {}
    except (StoreError, OSError):
        states = None
    changed = []
    for section_id in changed_ids:
        entry = states.get(section_id) if states is not None else None
        changed.append({'id': section_id, 'path': next(s['path'] for s in index['sections'] if s['id'] == section_id),
                        'state': entry['state'] if entry else 'unknown', 'batchIds': handed[section_id],
                        'changeSetId': entry['changeSetId'] if entry else None, 'nodeIds': entry['nodeIds'] if entry else []})
    warnings = []
    if new_index['root'] != index['root']:
        warnings.append({'code': 'root_changed', 'previousRoot': index['root'], 'root': new_index['root'],
                         'message': 'the new index was built from another folder; the ledger now reads its sources there'})
    live = [item['id'] for item in changed if item['state'] in ('reflected', 'batched', 'unknown')]
    if live:
        warnings.append({'code': 'sections_changed', 'changedSectionIds': live,
                         'message': f'{len(live)} batched or reflected sections have new text in the new index; the model still '
                                    'reflects the old text. Read them again (bulk drift on the previous ledger and index, or '
                                    'bulk where) and write an update Proposal where needed'})
    reused = [{'id': file_id, 'previousPath': path, 'path': new_paths[file_id]}
              for file_id, path in sorted(recorded.items()) if file_id in new_paths]
    if reused:
        warnings.append({'code': 'reused_file_ids', 'files': reused,
                         'message': f'{len(reused)} scan file IDs now name another file with the same content; citations '
                                    'of them keep citing their previous path. Cite the other file by its section ID'})
    return {'ledger': result, 'droppedSectionIds': dropped, 'changedSectionIds': [item['id'] for item in changed],
            'changedSections': changed, 'warnings': warnings,
            'notes': ['Dropped IDs stay in batch and decision records; they no longer count in status.',
                      'changedSections are sections of a batch whose text differs in the new index, with their state before '
                      'the rebase; rebase accepts the new text and later status and drift compare with it.']}
