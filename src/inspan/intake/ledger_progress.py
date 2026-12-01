"""Progress of a ledger by counted section (`bulk status`), computed from the ledger and the project's ChangeSets."""
from pathlib import Path

from ..core.bulk_input import MAX_FILE_BYTES, duplicate_files, reindex_hint, source_path
from ..core.file_fingerprint import FingerprintError, read_source_file
from .ledger_core import (STATES, batched_sections, change_state, checked_ledger, latest_decisions, linked_nodes,
                          project_changes, project_root_warning, recorded_store, retired_applied, root_warning,
                          section_states, store_path)
from ..core.model_store import document_hash


def source_warnings(index):
    """Cheap source check for status: hash every indexed file and report the ones that differ or are gone."""
    if not Path(index['root']).is_dir():
        return [{'code': 'index_root_missing', 'root': index['root'],
                 'message': 'the indexed folder does not exist (moved?); batch and section need --root <folder> or a '
                            'rebuilt index (then inspan bulk rebase)'}]
    changed, missing = [], []
    for file in index['files']:
        # The same safe reader as bulk drift: a FIFO, a symlinked leaf or an oversized file counts as missing instead
        # of blocking or reading without end.
        try:
            digest = read_source_file(source_path(index['root'], file['path']), max_bytes=MAX_FILE_BYTES,
                                      capture_bytes=0)['sha256']
        except (FingerprintError, OSError):
            missing.append(file['path']); continue
        if digest != file['sha256']:
            changed.append(file['path'])
    if not changed and not missing:
        return []
    return [{'code': 'sources_changed', 'changedFiles': len(changed), 'missingFiles': len(missing),
             'paths': (changed + missing)[:20],
             'message': f'{len(changed)} indexed files changed and {len(missing)} are missing since the index was made; '
                        f'batch and section refuse them. Run inspan bulk drift to see the affected sections and Nodes; '
                        f'{reindex_hint(index).replace("see inspan bulk drift, then ", "")}'}]


def ledger_status(ledger, index, *, project=None, summary=False, check_sources=True, ledger_path=None):
    """Progress by counted section, computed from the ledger and the project's applied ChangeSets.

    `summary` leaves out the per-section list; progress, batches, warnings and notes stay. `check_sources` hashes the
    indexed files and warns (`sources_changed`, `index_root_missing`) when they no longer match the index; the details
    are `bulk drift`'s. An index read from another folder than the ledger's (`--root`, a moved project) adds
    `index_root_changed`; a scan index built from another folder than the project's application adds `project_root_differs`.
    With `ledger_path` (the file the ledger was read from) the other revisions of its chain are looked up
    (`ledger_fork.fork_warnings`): `ledger_not_newest`, and `ledger_forked` with the other branch's applied batches.
    """
    checked_ledger(ledger)
    store = store_path(project) if project is not None else recorded_store(ledger)
    changes = project_changes(store)
    states = section_states(ledger, index, changes=changes)
    batched = batched_sections(ledger)
    progress = {'total': len(states), **{state: 0 for state in STATES}}
    classification = {file['fileId']: file['classification'] for file in index['files']}
    by_class = {name: {'total': 0, **{state: 0 for state in STATES}} for name in ('design', 'reference')}
    sections = {section['id']: section for section in index['sections']}
    for entry in states.values():
        progress[entry['state']] += 1
        counts = by_class[classification[sections[entry['id']]['fileId']]]
        counts['total'] += 1
        counts[entry['state']] += 1
    batches = []
    warnings = [item for item in [root_warning(ledger, index), project_root_warning(index, store)] if item]
    from .ledger_records import uncarried_decisions
    uncarried = uncarried_decisions(ledger)
    if uncarried:
        warnings.append({'code': 'ai_decisions_uncarried', 'ledgerRevisions': [item['ledgerRevision'] for item in uncarried],
                         'message': 'AI ledger decisions must be carried by the next batch Proposal'})
    if check_sources:
        warnings.extend(source_warnings(index))
    if ledger_path is not None:
        from .ledger_fork import fork_warnings
        warnings.extend(fork_warnings(ledger, ledger_path, changes=changes))
    for batch in ledger['batches']:
        item = {'batchId': batch['batchId'], 'sections': len(batch['sectionIds']), 'chars': batch['chars'],
                'proposalId': batch['proposalId'], 'changeSetId': None, 'state': 'unlinked', 'nodeIds': [], 'linkedNodeIds': [],
                'erasedNodeIds': [], 'questions': len(batch.get('questions', ())),
                'blockingQuestions': sum(bool(question['blocking']) for question in batch.get('questions', ())),
                'assumptions': len(batch.get('assumptions', ()))}
        if 'plannedNodes' in batch:
            item['plannedNodes'] = len(batch['plannedNodes'])
        if batch.get('withdrawn'):
            item.update(state='withdrawn', withdrawnAt=batch['withdrawnAt'],
                        **({'withdrawReason': batch['withdrawReason']} if batch.get('withdrawReason') else {}))
        if batch['proposalId']:
            reflected, change_id, nodes, erased, note = change_state(changes, batch['proposalId'])
            item.update(changeSetId=change_id, state='reflected' if reflected else note, nodeIds=nodes,
                        linkedNodeIds=linked_nodes(changes, change_id, nodes), erasedNodeIds=erased)
            if note.startswith('status_') or note == 'reverted':
                warnings.append({'code': 'batch_not_live', 'batchId': batch['batchId'], 'changeSetId': change_id,
                                 'message': f"ChangeSet {change_id} is {note.replace('status_', '')}; the batch counts as batched, not reflected"})
            if reflected and item['blockingQuestions']:
                # Compile refuses a Proposal with blocking questions, so an applied batch answered them:
                # the copy is from before the answer (bulk link --proposal-file with the answered Proposal).
                warnings.append({'code': 'stale_questions', 'batchId': batch['batchId'], 'proposalId': batch['proposalId'],
                                 'message': f"the batch is applied but its copied questions still hold {item['blockingQuestions']} "
                                            'blocking one(s) from before the answer; link the answered Proposal again '
                                            '(bulk link --proposal-file) so bulk map shows what is still open'})
        batches.append(item)
    retired = retired_applied(ledger, changes)
    for batch, item in zip(ledger['batches'], batches):  # a dropped Proposal applied anyway: tie it back to the batch
        batch_id, withdrawn = batch['batchId'], batch.get('withdrawn')
        if batch_id in retired:
            item['retiredApplied'] = retired[batch_id]
        for entry in retired.get(batch_id, ()):
            warnings.append({'code': 'retired_proposal_applied', 'batchId': batch_id, **entry,
                             'message': f"{entry['proposalId']}, which {batch_id} dropped (unlink, withdraw or relink), was "
                                        f"applied anyway as {entry['changeSetId']}; no batch links it, so its sections do not "
                                        'count it as reflected. Link it to a batch over those sections: '
                                        + ('a new batch, since a withdrawn batch is final (inspan bulk batch --section ..., '
                                           'then inspan bulk link <ledger> <new batch> --proposal ' if withdrawn else
                                           f"inspan bulk link <ledger> {batch_id} --proposal ")
                                        + entry['proposalId']})
    batch_state = {item['batchId']: item['state'] for item in batches}
    linked = {}
    for batch in ledger['batches']:
        if batch['proposalId']:
            linked.setdefault(batch['proposalId'], []).append(batch['batchId'])
    for proposal_id, batch_ids in linked.items():
        if len(batch_ids) > 1:
            warnings.append({'code': 'proposal_in_several_batches', 'proposalId': proposal_id, 'batchIds': batch_ids,
                             'message': 'one Proposal is linked to several batches; one applied ChangeSet marks all of them reflected'})
    for section_id, batch_ids in batched.items():
        if len(batch_ids) > 1:
            warnings.append({'code': 'section_in_several_batches', 'sectionId': section_id, 'batchIds': batch_ids,
                             'message': 'the same section was handed to the host AI more than once'})
    # An unlinked batch whose every section was decided after it will never get a Proposal for them: its sections'
    # decisions are the record, like an applied batch's (it is not in flight either).
    latest = latest_decisions(ledger)
    closed = {batch['batchId'] for batch in ledger['batches'] if batch_state[batch['batchId']] == 'unlinked'
              and all(section_id in latest and latest[section_id]['revision'] > batch['revision']
                      for section_id in batch['sectionIds'])}
    decided_after = []
    for entry in states.values():
        if entry['decision'] and entry['state'] in ('reflected', 'batched'):
            warnings.append({'code': 'decision_overridden', 'sectionId': entry['id'], 'decision': entry['decision']['state'],
                             'state': entry['state'], 'message': 'a section marked as non-design was batched afterwards (--include-decided)'})
        elif entry['decision'] and entry['batchIds']:
            # Actionable only while a batch holding the section may still get a Proposal that models it. Once applied (or
            # failed/reverted, which batch_not_live reports), withdrawn (it holds no section, so it is not in batchIds) or
            # unlinked with every section decided (`closed`), the later decision is the record: a count.
            open_batches = [batch_id for batch_id in entry['batchIds']
                            if batch_state[batch_id] in ('unlinked', 'not_applied') and batch_id not in closed]
            if open_batches:
                warnings.append({'code': 'decision_after_batch', 'sectionId': entry['id'], 'decision': entry['decision']['state'],
                                 'batchIds': open_batches, 'message': 'a later decision says this section is not design while '
                                 'its batch is not applied yet; leave it out of that Proposal (it is not counted as reflected), '
                                 'or withdraw a batch that will not be applied (inspan bulk link <ledger> <batch> --withdraw)'})
            else:
                decided_after.append(entry['id'])
        if entry['erasedNodeIds']:
            warnings.append({'code': 'reflected_node_erased', 'sectionId': entry['id'], 'erasedNodeIds': entry['erasedNodeIds'],
                             'message': 'a Node that came from this section was permanently erased'})
    result = {'kind': 'ledger_status', 'root': ledger['root'], 'project': str(store), 'ledgerRevision': ledger['revision'],
              'ledgerHash': document_hash(ledger), 'indexHash': ledger['indexHash'], 'progress': progress,
              'progressByClassification': by_class, 'readyForNextBatch': progress['pending'] > 0, 'batches': batches,
              'decidedAfterBatch': decided_after, 'duplicateFiles': _duplicate_summary(index),
              'sections': [states[section['id']] for section in index['sections'] if section['id'] in states],
              'warnings': warnings,
            'notes': ['reflected is computed from applied ChangeSets whose ID derives from the linked proposalId; '
                      'the ledger stores no Node IDs.',
                      'Counted sections are leaves and headings with their own body text; a decision recorded after a batch wins over it.',
                      'A reflected section means its batch was applied, not that every sentence became a Node.',
                      'decidedAfterBatch: sections decided reference/excluded/deferred after their batch was applied (or '
                      'after an unlinked batch whose every section is decided); the decision is the record (no warning). '
                      'While a batch that may still be applied holds the section it is a decision_after_batch warning.',
                      'A withdrawn batch (bulk link --withdraw) holds no section: states ignore it, reflected and decided '
                      'counts are unchanged, and a section only it held goes from batched back to pending. Withdrawal is '
                      'final: a new batch takes its sections again. retired_proposal_applied warns when a Proposal a '
                      'batch dropped (unlink, withdraw or relink) was applied anyway.',
                      'duplicateFiles: indexed files with the same bytes as an earlier one (copyOf); model the original '
                      'once and decide the copy (bulk decide --file <copy> --as reference) or cite both.']}
    if summary:
        del result['sections']
    return result


def _duplicate_summary(index):
    """[{fileId, path, copyOf: {fileId, path}}] for the byte-identical copies among the indexed files."""
    paths = {file['fileId']: file['path'] for file in index['files']}
    return [{'fileId': copy, 'path': paths[copy], 'copyOf': {'fileId': original, 'path': paths[original]}}
            for copy, original in duplicate_files(index).items()]


def scan_ledger_rows(ledger, index, *, project=None, ledger_path=None):
    """Read-only scan work left in one ledger; no source body is read."""
    from ..code.scanner import conventional_role
    from collections import Counter
    status = ledger_status(ledger, index, project=project, summary=True, check_sources=False, ledger_path=ledger_path)
    store = store_path(project) if project is not None else recorded_store(ledger)
    states = section_states(ledger, index, changes=project_changes(store))
    folders = Counter()
    for section in index['sections']:
        if states.get(section['id'], {}).get('state') == 'pending':
            parts = section['path'].split('/')[:-1][:2]
            folders['/'.join(parts) + ('/' if parts else './')] += 1
    rows = [{'kind': 'sections_pending', 'path': path, 'count': count} for path, count in sorted(folders.items())]
    for batch in status['batches']:
        if batch['state'] in ('unlinked', 'not_applied'):
            rows.append({'kind': 'batch_unlinked' if batch['state'] == 'unlinked' else 'batch_inflight',
                         'batchId': batch['batchId'], **({'proposalId': batch['proposalId']} if batch['proposalId'] else {})})
    rows.extend({'kind': warning['code'], **{key: value for key, value in warning.items() if key != 'code'}}
                for warning in status['warnings'] if warning['code'] in ('ledger_forked', 'ai_decisions_uncarried'))
    return {'rows': rows, 'info': [{'kind': 'no_skeleton'}] if ledger.get('noSkeleton') else [],
            'sourcePaths': sorted(file['path'] for file in index['files'] if conventional_role(file['path'])[0] == 'source')}
