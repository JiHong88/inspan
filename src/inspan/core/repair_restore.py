"""Prepare a journal restore of broken model records; never write model files.

`inspan repair <target>…` and `inspan repair --all` name records as `inspan repair --check` lists them and
build one repair ChangeSet whose data is each path's last journaled write, read through checked
history, one revision up with its lifecycle unchanged (decision 2); Artifacts and trash entries too
(their only route). A Node that shares its journaled key with an earlier-created Node (a journaled
key clash, `routes.rekey`) is rekeyed instead: its journaled version with a newly issued key, the old
key appended to keyAliases. `--discard PATH` adds the removal
of a duplicate-id copy no journaled write left; `--all` never implies one. The first-created Artifact of a
duplicate Artifact path (`routes.merge`) is written with the bindings and units of the other holders, which
the same ChangeSet removes (`--discard` each). Apply judges the
same plan again under its gate, including "every broken record in one ChangeSet" (decision 1) for
named targets; this module resolves the targets and refuses with one listing of every problem.
"""
from copy import deepcopy
from pathlib import Path
import shlex
import uuid

from .resources import SCHEMA_VERSION
from .apply_engine import (ApplyError, prepare_apply, readable_document, repair_journal, repair_reference,
                           repair_revision, timestamp)
from .artifact_model import merge_artifacts
from .model_repair import (CONFIG_ID, CONFIG_PATH, DRAFT_FILE, JOURNAL_ONLY, NOT_BROKEN, SCOPE, combined_commands,
                           discard_argv, draftable, merge_command, mergeable, needs_repair, record_key, rekeyable,
                           repair_records)
from .model_store import byte_hash, decode_json, project_access, read_snapshot
from .node_trash import reserved_node_keys
from .proposal_compiler import CompileError, issue_key, key_scheme, validate_entity
from .validate import naming_repairs

SHOWN = 5  # paths named in the default reason
ROUTES = {'journal': 'restored from the journal or rekeyed', 'proposal': 'rewritten with a Proposal',
          'discard': 'discarded'}
MERGED_ROUTE = 'restored from the journal, rekeyed or merged'  # the journal route where an Artifact path is doubled
NOT_DISCARDABLE = 'only a duplicate-id file can be discarded'
OUT_OF_SCOPE = ('repair covers Node, Edge, View, Artifact and trash files and config.json (an Artifact or trash '
                'entry only for unreadable JSON or a schema break), not ChangeSet files')


def draft_command(path):
    """The `inspan repair --draft-out` command that drafts a replace_* Proposal for one path (quoted)."""
    return shlex.join(['inspan', 'repair', '--draft-out', DRAFT_FILE, path])


class RepairTargetError(ApplyError):
    """INVALID_INPUT naming every target `inspan repair` cannot restore and why (`targets[]`)."""

    def __init__(self, message, targets):
        super().__init__('INVALID_INPUT', message)
        self.targets = targets

    def as_dict(self):
        return {**super().as_dict(), 'targets': self.targets}


def _problem(target, problem, reason, *, item=None, path=None, entity=None):
    item = item or {}
    return {'target': target, 'entity': item.get('entity', entity), 'path': item.get('path', path),
            'state': item.get('state'), 'problem': problem, 'reason': reason}


def discard_command(item):
    """The `inspan repair --discard` command that removes one duplicate-id copy (quoted): its `--out` is named after
    the record's key (model_repair.record_key), as `inspan repair --check` names it."""
    return shlex.join(['inspan', *discard_argv([item['path']], [record_key(item)])])


def _route_problem(target, item, route='journal'):
    """The problem of a resolved record without that route (journal, proposal or discard), or None when it has it."""
    found = item['routes'].get(route, {'available': False, 'reason': NOT_DISCARDABLE})
    if found['available'] or (route == 'proposal' and draftable(item)) or (
            route == 'journal' and (rekeyable(item) or mergeable(item))):
        # An Artifact or trash entry's Proposal restores its journal version (restore_journal_*); a
        # later-created holder of a journaled key clash is rekeyed by both (rekey_node in a Proposal); the
        # first-created Artifact of a duplicate path is merged by `inspan repair` only.
        return None
    reason = found['reason']
    if item.get('pathClash'):
        # One command merges every holder of a duplicate Artifact path; no Proposal carries the merge.
        command = merge_command(item)
        reason += (f'; no Proposal merges Artifacts: run {command}' if route == 'proposal' and command else
                   f'; merge them with {command}' if command else '')
        return _problem(target, {'discard': 'no_discard_route', 'proposal': 'no_route'}.get(route, 'no_journal_route'),
                        reason, item=item)
    if reason == 'the Node was permanently erased':
        return _problem(target, 'erased', reason, item=item)
    if reason.startswith(NOT_BROKEN):
        return _problem(target, 'not_broken', f'{reason}; drop it from the targets', item=item)
    if route == 'discard':
        return _problem(target, 'no_discard_route', reason, item=item)
    if item['routes'].get('discard', {}).get('available'):
        # A duplicate-id copy is removed only when named: say so, never discard it implicitly.
        reason += f'; discard it by name ({discard_command(item)}; check which file to keep first)'
        return _problem(target, 'no_route' if route == 'proposal' else 'no_journal_route', reason, item=item)
    if route == 'proposal':
        if item['entity'] in JOURNAL_ONLY:
            reason = f'{item["routes"]["journal"]["reason"]}; {reason}'
        return _problem(target, 'no_route', reason, item=item)
    if item['routes']['proposal']['available']:
        reason += f'; rewrite it with a Proposal ({draft_command(item["path"])})'
    return _problem(target, 'no_journal_route', reason, item=item)


def _trash_id(snapshot, node_id):
    for path, raw in sorted(snapshot.items()):
        if path.startswith('trash/nodes/'):
            try:
                entry = decode_json(raw)
                if entry['node']['id'] == node_id:
                    return entry['id']
            except (ValueError, UnicodeError, KeyError, TypeError):
                continue
    return None


def _resolve(target, snapshot, report, partition):
    """(records, problem) of one argument: a model path, a record id or file stem, or a Node key. A valid file edited
    outside Core (the report's `edited`) is a target too when it is named."""
    records = report['records'] + report.get('edited', [])
    if target in (CONFIG_PATH, 'config', CONFIG_ID):
        found = [item for item in records if item['path'] == CONFIG_PATH]
        if found:
            return found, None
        return [], _problem(target, 'not_broken', 'config.json is valid; drop it from the targets',
                            path=CONFIG_PATH, entity='config')
    if '/' in target or target.endswith('.json'):
        found = [item for item in records if item['path'] == target]
        if found:
            return found, None
        entity = next((kind for kind, prefix in SCOPE.items() if target.startswith(prefix)), None)
        outside = next((e for e in report['outOfScope'] if e['path'] == target), None)
        if entity is None or outside:
            reason = OUT_OF_SCOPE
            if outside:
                reason = f'{outside["cause"]}: {outside["error"]}; {reason}; fix it first'
            return [], _problem(target, 'out_of_scope', reason, path=target, entity=outside and outside['entity'])
        if target in snapshot:
            return [], _problem(target, 'not_broken', 'the file is valid; drop it from the targets',
                                path=target, entity=entity)
        return [], _problem(target, 'unknown', 'no such file and no journaled write of it; see inspan repair --check',
                            path=target, entity=entity)
    found = [item for item in records if target in (item['id'], Path(item['path']).stem)]
    if not found:
        live = next(((kind, partition.paths[kind][target]) for kind in SCOPE if target in partition.paths[kind]), None)
        keys = {node['key']: nid for nid, node in partition.tables['node'].items()}
        if live is None and target in keys:
            live = ('node', partition.paths['node'][keys[target]])
        edited = [item for item in records if live is not None and item['path'] == live[1]]
        if edited:
            return edited, None  # a valid record edited outside Core, named by its key
        if live is not None:
            return [], _problem(target, 'not_broken', 'the record is valid; drop it from the targets',
                                path=live[1], entity=live[0])
        if target in partition.detached:
            detached = partition.detached[target]
            return [], _problem(target, 'not_broken', f'the Edge is valid but detached from {", ".join(detached["nodeIds"])}; '
                                'repair that Node instead', path=detached['path'], entity='edge')
        keyed = {e['path'] for e in partition.broken if e['entity'] == 'node' and e['hint'].get('key') == target}
        found = [item for item in records if item['path'] in keyed]
        if len(found) > 1 and sum(needs_repair(item) for item in found) == 1:
            # A shared key whose other holders only explain the clash (the first-created holder of a
            # journaled key clash keeps it) names the one record to repair.
            found = [item for item in found if needs_repair(item)]
    if len(found) > 1:
        return [], _problem(target, 'ambiguous_target',
                            'several records match: ' + ', '.join(item['path'] for item in found) + '; name a path')
    if found:
        return found, None
    if f'erasures/nodes/{target}.json' in snapshot:
        return [], _problem(target, 'erased', 'the Node was permanently erased', entity='node')
    trash_id = _trash_id(snapshot, target)
    if trash_id is not None:
        return [], _problem(target, 'trashed', 'the Node is in the trash: use '
                            + shlex.join(['inspan', 'restore', trash_id]), entity='node')
    return [], _problem(target, 'unknown', 'no broken, live or journaled record has this id, key or path; '
                        'see inspan repair --check')


def _listing(problems):
    parts = []
    for p in problems:
        where = f' → {p["path"]}' if p['path'] and p['path'] != p['target'] else ''
        parts.append(f'{p["target"]}{where} ({p["state"] + ": " if p["state"] else ""}{p["reason"]})')
    return '; '.join(parts)


def _select_all(report, route, discarded=()):
    """Every record --all repairs (besides the `--discard` paths); refused when some broken record lacks the route
    (decision 1)."""
    broken = [item for item in report['records'] if needs_repair(item) and item['path'] not in discarded]
    problems = [_route_problem(item['path'], item, route) for item in broken]
    problems = [p for p in problems if p is not None]
    problems += [_problem(e['path'], 'out_of_scope', f'{e["cause"]}: {e["error"]}; {OUT_OF_SCOPE}; fix them first',
                          path=e['path'], entity=e['entity'])
                 for e in report['outOfScope']]
    if problems:
        # One Proposal can carry every record only when each can be rewritten and nothing is out of scope.
        drafted = not report['outOfScope'] and all(draftable(item) for item in broken)
        tail = ('; rewrite them all with one Proposal (' + shlex.join(['inspan', 'repair', '--draft-out', DRAFT_FILE, '--all'])
                + ')' if route == 'journal' and drafted else '')
        # A duplicate Artifact path is merged by naming its later holders (--discard): the one command for all.
        combined = combined_commands(report['records'], report['outOfScope'])
        if route == 'journal' and combined and '--out' in combined[0] and any(
                (item.get('pathClash') and item['path'] in {p['path'] for p in problems}) for item in broken):
            tail = '; repair them all with ' + shlex.join(['inspan', *combined[0]])
        # The merge is named only where an Artifact path is doubled: any other store reads as it did before.
        how = MERGED_ROUTE if route == 'journal' and any(item.get('pathClash') for item in broken) else ROUTES[route]
        raise RepairTargetError(f'every broken record must be repaired in one ChangeSet, but {len(problems)} cannot be '
                                f'{how}: {_listing(problems)}{tail}', problems)
    return broken


def select_records(targets, snapshot, report, partition, *, all_records=False, route='journal', discards=()):
    """(records, discarded) that `inspan repair` targets (or --all) and `--discard` paths name, or None when nothing is broken.

    Every problem target is refused together (RepairTargetError). `route` is journal for a
    restore, proposal for a `--draft-out` draft; `discards` name duplicate-id copies to remove.
    """
    discarded, problems = {}, []
    for target in discards:
        found, problem = _resolve(target, snapshot, report, partition)
        if problem is None:
            problem = _route_problem(target, found[0], 'discard')
        if problem is not None:
            problems.append(problem)
        else:
            discarded[found[0]['path']] = found[0]
    if all_records:
        if problems:
            raise RepairTargetError(f'cannot discard {len(problems)} target(s): {_listing(problems)}', problems)
        return _select_all(report, route, discarded), list(discarded.values())
    selected = {}
    for target in targets:
        found, problem = _resolve(target, snapshot, report, partition)
        if problem is None:
            problem = (_problem(target, 'duplicate_target', 'also named by --discard; name it once')
                       if found[0]['path'] in discarded else _route_problem(target, found[0], route))
        if problem is not None:
            problems.append(problem)
        else:
            selected[found[0]['path']] = found[0]
    broken = [item for item in report['records'] if needs_repair(item)] or report['outOfScope']
    if problems and not selected and not discarded and not broken and all(p['problem'] == 'not_broken' for p in problems):
        return None  # nothing is broken: the restore already happened, or never was needed
    if problems:
        verb = 'restore' if route == 'journal' else 'rewrite'
        raise RepairTargetError(f'cannot {verb} {len(problems)} target(s){" from the journal" if route == "journal" else ""}: '
                                f'{_listing(problems)}', problems)
    return list(selected.values()), list(discarded.values())


def discard_operation(item, snapshot, op_id):
    """The repair operation that removes one duplicate-id copy (source discard, named by its file stem)."""
    path = item['path']
    return {'id': op_id, 'entity': item['entity'], 'action': 'repair', 'targetId': Path(path).stem, 'path': path,
            'beforeFileHash': byte_hash(snapshot.get(path)), 'source': 'discard',
            'replacesTransactionId': item['headTransactionId']}


def journal_operation(item, snapshot, journal, op_id):
    """(repair operation, None) restoring one record's head value through checked history one revision up,
    or (None, problem)."""
    path, entity = item['path'], item['entity']
    raw = snapshot.get(path)
    try:
        history, ref = repair_reference(journal, path, item)
    except ApplyError as exc:
        if journal['unindexed']:
            raise  # every repair is refused, not this target
        return None, _problem(path, 'journal_invalid', f'{exc}; run inspan log to check it', item=item)
    data = deepcopy(ref)
    target = CONFIG_ID if entity == 'config' else Path(path).stem
    if not isinstance(data, dict) or (entity != 'config' and data.get('id') != target):
        return None, _problem(path, 'journal_invalid', 'the journaled version names another id', item=item)
    _, current = readable_document(raw)
    data['revision'] = repair_revision(history, current)
    try:
        validate_entity(data, f'{entity}.schema.json')
    except CompileError as exc:
        fix = (f'rewrite it with a Proposal ({draft_command(path)})' if entity not in JOURNAL_ONLY else
               'fix the file by hand (no Proposal rewrites an Artifact or a trash entry)')
        return None, _problem(path, 'journal_invalid', f'the journaled version fails the current schema ({exc}); {fix}',
                              item=item)
    head = item['headTransactionId']
    return {'id': op_id, 'entity': entity, 'action': 'repair', 'targetId': target, 'path': path,
            'beforeFileHash': byte_hash(raw), 'source': 'journal', 'sourceTransactionId': head,
            'replacesTransactionId': head, 'data': data}, None


def rekey_operation(item, snapshot, journal, op_id, taken, scheme='sequential'):
    """(repair operation, None) rekeying one later-created holder of a journaled key clash, or (None, problem).

    The data is the head value through checked history, one revision up, with a key issued as
    compile issues one (keyScheme) over `taken` (every key and keyAlias of a readable Node or
    trash file, the keys this request already issued included; the new key is added), and the old
    key appended to keyAliases. Lifecycle and timestamps stay: no design content changes.
    """
    path = item['path']
    raw = snapshot.get(path)
    try:
        history, ref = repair_reference(journal, path, item)
    except ApplyError as exc:
        if journal['unindexed']:
            raise  # every repair is refused, not this target
        return None, _problem(path, 'journal_invalid', f'{exc}; run inspan log to check it', item=item)
    target = Path(path).stem
    if not isinstance(ref, dict) or ref.get('id') != target or ref.get('key') != item['routes']['rekey']['key']:
        return None, _problem(path, 'journal_invalid', 'the journaled version names another id or key', item=item)
    _, current = readable_document(raw)
    data = deepcopy(ref)
    data['key'] = issue_key(ref['layer'], target, taken, scheme)
    data['keyAliases'] = [*ref.get('keyAliases', []), ref['key']]
    data['revision'] = repair_revision(history, current)
    try:
        validate_entity(data, 'node.schema.json')
    except CompileError as exc:
        return None, _problem(path, 'journal_invalid', f'the journaled version fails the current schema ({exc}); '
                              f'rewrite it with a Proposal ({draft_command(path)})', item=item)
    return {'id': op_id, 'entity': 'node', 'action': 'repair', 'targetId': target, 'path': path,
            'beforeFileHash': byte_hash(raw), 'source': 'rekey', 'replacesTransactionId': item['headTransactionId'],
            'data': data}, None


def merge_operation(item, snapshot, journal, op_id):
    """(repair operation, None) that writes the first-created Artifact of a duplicate path with the bindings and
    units of every other holder (artifact_model.merge_artifacts), one revision up, or (None, problem).

    The holders are valid records, read as they are now. The same ChangeSet discards the others: Apply refuses
    the merge otherwise."""
    path = item['path']
    raw = snapshot.get(path)
    try:
        history, _ = repair_reference(journal, path, item)
    except ApplyError as exc:
        if journal['unindexed']:
            raise  # every repair is refused, not this target
        return None, _problem(path, 'journal_invalid', f'{exc}; run inspan log to check it', item=item)
    _, current = readable_document(raw)
    try:
        others = [readable_document(snapshot.get(other))[1] for other in item['routes']['merge']['paths']]
        data = dict(merge_artifacts(current, others), revision=repair_revision(history, current))
        validate_entity(data, 'artifact.schema.json')
    except (ValueError, KeyError, TypeError, CompileError) as exc:
        return None, _problem(path, 'not_mergeable', f'the Artifacts that register this file cannot be merged ({exc}); '
                              'fix the files by hand, then run inspan repair --check', item=item)
    return {'id': op_id, 'entity': 'artifact', 'action': 'repair', 'targetId': Path(path).stem, 'path': path,
            'beforeFileHash': byte_hash(raw), 'source': 'merge', 'replacesTransactionId': item['headTransactionId'],
            'data': data}, None


def rekey_keys(snapshot):
    """(taken keys, keyScheme) a rekey issues its new key from: every readable key and keyAlias, and config's scheme."""
    _, config = readable_document(snapshot.get(CONFIG_PATH))
    return reserved_node_keys(None, snapshot=snapshot), key_scheme(config)


def _operations(root, snapshot, journal, records):
    """One journal repair or rekey per record, sorted by path (the head value through checked history, one
    revision up); rekeys issue their keys in that order."""
    operations, problems = [], []
    taken, scheme = rekey_keys(snapshot)
    for item in sorted(records, key=lambda record: record['path']):
        op_id = f'op_repair_{len(operations) + 1:03d}'
        op, problem = (journal_operation(item, snapshot, journal, op_id) if item['routes']['journal']['available'] else
                       merge_operation(item, snapshot, journal, op_id) if mergeable(item) else
                       rekey_operation(item, snapshot, journal, op_id, taken, scheme))
        if problem is not None:
            problems.append(problem)
        else:
            operations.append(op)
    if problems:
        raise RepairTargetError(f'cannot restore {len(problems)} target(s) from the journal: {_listing(problems)}',
                                problems)
    return operations


def _unmerged(records, discarded):
    """Problems of a selection that takes only part of a duplicate Artifact path: the merge needs the first-created
    Artifact as a target and every other holder as a `--discard`, in one ChangeSet."""
    selected = {item['path'] for item in records} | {item['path'] for item in discarded}
    problems = []
    for item in [*records, *discarded]:
        clash = item.get('pathClash')
        missing = [path for path in [clash['keptPath'], *clash['discardedPaths']] if path not in selected] if clash else []
        if missing:
            problems.append(_problem(item['path'], 'incomplete_merge', f'the Artifacts that register {clash["path"]} are '
                                     f'merged in one ChangeSet, and {", ".join(missing)} is not named: run '
                                     f'{merge_command(item)}', item=item))
    return problems


def prepare_restore(project, targets=(), *, all_records=False, reason=None, discards=()):
    """Prepare the journal restore of the named broken records (or --all), without modifying the store.

    `discards` name duplicate-id copies the same ChangeSet removes (source discard). Returns a
    prepared_apply request, or a `repair_restore` result with status ok when nothing is broken.
    The write gate is held so each beforeFileHash is from the snapshot Apply prepares.
    """
    if reason is not None and (not isinstance(reason, str) or not reason.strip()):
        raise ApplyError('INVALID_INPUT', '--reason must not be empty')
    if (all_records and targets) or not (all_records or targets or discards):
        raise ApplyError('INVALID_INPUT', 'name the records to restore, or use --all (not both); --discard names copies '
                                          'to remove')
    # naming_repairs: a refusal (discard hint, or the --all of the records it leaves) names this store's design/ files.
    with project_access(project) as root, naming_repairs(root):
        snapshot = read_snapshot(root)
        journal = repair_journal(root)
        report, partition = repair_records(snapshot, journal['index'], root, journal)
        selected = select_records(targets, snapshot, report, partition, all_records=all_records, discards=discards)
        if not selected or not any(selected):
            return {'kind': 'repair_restore', 'status': 'ok', 'message': 'nothing to repair',
                    'targets': list(targets) + list(discards), 'records': []}
        records, discarded = selected
        unmerged = _unmerged(records, discarded)
        if unmerged:
            raise RepairTargetError(f'cannot merge {len(unmerged)} target(s): {_listing(unmerged)}', unmerged)
        operations = _operations(root, snapshot, journal, records)
        operations += [discard_operation(item, snapshot, f'op_discard_{index:03d}')
                       for index, item in enumerate(sorted(discarded, key=lambda i: i['path']), start=1)]
        paths = [op['path'] for op in operations if op['source'] == 'journal']
        rekeyed = [op['path'] for op in operations if op['source'] == 'rekey']
        merged = [op['path'] for op in operations if op['source'] == 'merge']
        absorbed = {path for item in records if mergeable(item) for path in item['routes']['merge']['paths']}
        removed = [op['path'] for op in operations if op['source'] == 'discard' and op['path'] not in absorbed]
        absorbed = sorted(op['path'] for op in operations if op['source'] == 'discard' and op['path'] in absorbed)
        default = '; '.join(part for part in (
            (f'Restore the journaled version of {len(paths)} broken record(s): ' + ', '.join(paths[:SHOWN]) +
             (', …' if len(paths) > SHOWN else '')) if paths else '',
            (f'Rekey {len(rekeyed)} Node(s) sharing a key with an earlier-created Node: ' + ', '.join(rekeyed[:SHOWN]) +
             (', …' if len(rekeyed) > SHOWN else '')) if rekeyed else '',
            (f'Merge the Artifacts that register one file into {len(merged)} first-created Artifact(s): '
             + ', '.join(merged[:SHOWN]) + (', …' if len(merged) > SHOWN else '') + f' (discarding {len(absorbed)}: '
             + ', '.join(absorbed[:SHOWN]) + (', …' if len(absorbed) > SHOWN else '') + ')') if merged else '',
            (f'Discard {len(removed)} duplicate-id copy(ies): ' + ', '.join(removed[:SHOWN]) +
             (', …' if len(removed) > SHOWN else '')) if removed else '') if part)
        change = {
            'schemaVersion': SCHEMA_VERSION, 'id': 'chg_' + uuid.uuid4().hex, 'status': 'planned',
            'trigger': {'entity': 'external', 'targetId': 'journal_restore', 'reason': reason or default},
            'operations': operations, 'impacts': [], 'approval': {'status': 'pending'},
            'validation': {'status': 'unverified'}, 'createdAt': timestamp(),
        }
        return prepare_apply(root, change)
