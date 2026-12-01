"""Broken model records and the ways Core can repair them.

Read-only: nothing here writes model data. A record's journal state comes from the derived
transaction index (per-path [beforeHash, afterHash] in journal order) and the file's current bytes; the state itself
needs no manifest (the gate may rebuild the index), and `--check` reads only the head writes a restore
would replace, to name the outside edits it drops. Restoring the journal version (route 1,
`inspan repair <path>`, repair_restore) and rewriting a record with a Proposal (route 2, `replace_*`,
repair_proposal), discarding an unrecorded duplicate-id copy (`--discard`, `discard_*`), and
rekeying a later-created holder of a journaled key clash (`inspan repair <path>`, `rekey_node`) all
start from this report, and Apply asks it again per repair operation
(repair_target). Artifacts and trash entries take route 1 only (a Proposal carries it as
restore_journal_*). Artifacts that register one file path (two branches each registered it: path_clashes) are
merged: the first-created one takes the bindings and units of the others (`merge`), which are discarded, in
one ChangeSet (`inspan repair <kept> --discard <other>`). Apply rebuilds the index from every manifest (no cached entry) and reads the
journal value through checked history, so a tampered index can mislead this report but not a write.
"""
import re
import shlex
from pathlib import Path

from .artifact_model import merge_artifacts, shared_paths
from .resources import bundled_validator
from .model_store import StoreError, byte_hash, decode_json, project_access, read_snapshot, time_order, transaction_index
from .validate import compact_broken, compact_detached, naming_repairs, partition_snapshot, repair_files

SCOPE = {'node': 'model/nodes/', 'edge': 'model/edges/', 'view': 'model/views/',
         'artifact': 'model/artifacts/', 'trash': 'trash/nodes/'}
CONFIG_PATH = 'config.json'
CONFIG_ID = 'project'  # config.json has no id: its repair names this target
# Artifacts and trash entries are repaired by journal restore only: unreadable JSON or a schema
# break, nothing else (a duplicate Artifact or trash id stays out of scope). A gone file is
# never a repair target, so a trash emptied by hand blocks nothing.
JOURNAL_ONLY = ('artifact', 'trash')
JOURNAL_ONLY_CAUSES = ('invalid_json', 'schema')
JOURNAL_ONLY_REASON = 'journal restore only: no Proposal rewrites an Artifact or a trash entry'
FIRST_ERRORS = 3
HINTS = {
    'journaled': 'the file equals its last journaled write',
    'edited': 'edited outside Core after its last journaled write',
    'unrecorded': 'no journaled write of this path',
    'ambiguous': 'the journal does not show which write came last',
}
DUPLICATE_ID = 'another file holds the same id'
# Why a file equal to its journal is broken anyway, by cause (restoring it would change nothing).
JOURNALED_CAUSES = {
    'schema': 'the journaled version itself fails the current schema',
    'duplicate_key': 'another Node has the same key',
    'duplicate_id': DUPLICATE_ID,
}
DUPLICATE_PATH = 'duplicate_path'  # the cause of an Artifact file whose file path another Artifact registers too
NOT_MERGEABLE = 'only the first-created Artifact of a duplicate path takes the bindings of the others'
# A duplicate-id file kept as the record: at its own path and not edited since its journal said so.
KEEPABLE = ('journaled', 'unrecorded')
STEM = {'node': re.compile(r'n_[A-Za-z0-9_-]{3,64}'), 'edge': re.compile(r'e_[A-Za-z0-9_-]{3,64}'),
        'view': re.compile(r'v_[A-Za-z0-9_-]{3,64}')}
BAD_STEM = 'the file name is not a valid id'
# Route reasons of records listed only to explain another one: repairing that one fixes them.
NOT_BROKEN = 'not broken: '
# Edited, or not provably untouched: a record in these states may have caused a key clash.
TOUCHED = ('edited', 'ambiguous')
# Holders whose file is the key Core issued and nobody changed since. A holder edited outside Core whose
# last journaled write has the same key counts too (its edit did not make the clash). Two or more of them
# sharing a key is a journaled key clash (two branches each created a Node with the same next key), and
# all but the first-created are rekeyed.
ISSUED = ('journaled',)
NOT_REKEYABLE = 'only a Node that shares its journaled key with an earlier-created Node is rekeyed'
KEEPS_FIRST = NOT_BROKEN + 'it keeps key '  # the route reason of a clash's first-created holder
DRAFT_FILE = 'repair.proposal.json'  # the file name the suggested `--draft-out` commands write


class JournalWrites(dict):
    """journal_writes' {path: writes}; `created` maps each summarized committed transaction to its createdAt.

    `reader(path, transactionId)` returns the value one committed write left, read through checked
    history; apply_engine.repair_journal sets it, and the key clash check reads the head value of an
    edited duplicate-key holder with it (journaled_key). Without it that key counts as unknown.
    """

    created = {}
    reader = None


def journal_writes(index):
    """Committed writes per path as (transactionId, beforeHash, afterHash) in journal order, plus unindexed
    committed journals.

    Journal order is the manifest createdAt (sub-second), then the transaction id (model_store.time_order).
    """
    writes, unindexed, created = {}, [], {}
    for transaction_id, entry in sorted(index.items(), key=lambda item: time_order(item[1].get('createdAt'), item[0])):
        if entry['status'] != 'committed':
            continue
        if entry.get('partial') or not isinstance(entry.get('files'), dict):
            unindexed.append(transaction_id)
            continue
        created[transaction_id] = entry.get('createdAt')
        for path, hashes in entry['files'].items():
            writes.setdefault(path, []).append((transaction_id, hashes[0], hashes[1]))
    result = JournalWrites(writes)
    result.created = created
    return result, unindexed


def journal_head(writes):
    """The last committed write of one path; `writes` are in journal order (journal_writes).

    The head is the last write. Its parent is the latest earlier write whose after is the head's
    before. A write after the parent did not lead to the head: the head was made without seeing it
    (a fork, typically two branches merged by Git), so the path is ambiguous and the head and those
    writes are candidates. Without a parent, a write from the same bytes as the head is such a fork.
    A later write resolves the fork. Returns (kind, writes): ('head', [w]); ('absent', deletions)
    when the head and every write of its fork deleted the file; ('ambiguous', candidates); (None, [])
    without writes.
    """
    if not writes:
        return None, []
    *earlier, last = writes
    parent = next((i for i in range(len(earlier) - 1, -1, -1)
                   if last[1] is not None and earlier[i][2] == last[1]), None)
    if parent is not None:
        fork = sorted([*earlier[parent + 1:], last])
    else:
        fork = sorted(w for w in writes if w[1] == last[1]) if last[1] is not None else [last]
    if all(write[2] is None for write in fork):
        return 'absent', fork
    if len(fork) > 1:
        return 'ambiguous', fork
    return 'head', fork


def _schema_issues(value, name):
    return [{'pointer': '/' + '/'.join(str(x) for x in err.path), 'message': err.message}
            for err in bundled_validator(name).iter_errors(value)]


def in_scope(entry):
    """Whether repair covers one broken entry: any Node/Edge/View cause; an Artifact or trash entry's JSON
    or schema break."""
    return entry['entity'] in SCOPE and (entry['entity'] not in JOURNAL_ONLY or entry['cause'] in JOURNAL_ONLY_CAUSES)


def draftable(item):
    """Whether a `--draft-out` Proposal can carry one record: a rewrite, (Artifact, trash) its journal restore,
    or (a Node of a journaled key clash) its rekey (rekey_node)."""
    return (item['routes']['proposal']['available'] or rekeyable(item) or
            (item['entity'] in JOURNAL_ONLY and item['routes']['journal']['available']))


def rekeyable(item):
    """Whether a `--check` record has the rekey route (a later-created holder of a journaled key clash)."""
    return item['routes'].get('rekey', {}).get('available', False)


def mergeable(item):
    """Whether a `--check` record has the merge route (the first-created Artifact of a duplicate path)."""
    return item['routes'].get('merge', {}).get('available', False)


def restorable(item):
    """Whether `inspan repair <target>` (or `--all`) can repair one record: a journal restore, a rekey or a merge."""
    return item['routes']['journal']['available'] or rekeyable(item) or mergeable(item)


def config_entry(snapshot):
    """The broken entry of config.json (as partition_snapshot lists model files), or None when it is valid or absent.

    Broken is unreadable JSON, a config schema break, or a content policy Core rejects (cause schema),
    the same three reasons the full check refuses it for.
    """
    from .content_validation import ContentValidationError, ContentValidator  # late: content rules load the registry
    raw = snapshot.get(CONFIG_PATH)
    if raw is None:
        return None
    try:
        value = decode_json(raw)
    except (ValueError, UnicodeError, RecursionError) as exc:
        cause, issues = 'invalid_json', [{'pointer': '/', 'message': f'invalid JSON: {exc}'}]
    else:
        cause, issues = 'schema', _schema_issues(value, 'config.schema.json')
        if not issues:
            try:
                ContentValidator(value)
            except ContentValidationError as exc:
                issues = [{'pointer': '/validation', 'message': str(exc)}]
    if not issues:
        return None
    return {'entity': 'config', 'id': CONFIG_ID, 'idSource': 'fixed', 'path': CONFIG_PATH, 'cause': cause,
            'errors': issues, 'hint': {}, 'byteHash': byte_hash(raw)}


def _out_of_scope(partition):
    """Broken records repair does not cover: duplicate Artifact/trash ids."""
    return [compact_broken(e) for e in partition.broken if not in_scope(e)]


def _erased(snapshot, entity, ids):
    return entity == 'node' and any(f'erasures/nodes/{i}.json' in snapshot for i in ids if isinstance(i, str))


def _path_routes(path, shared):
    """The routes of one holder of a duplicate Artifact path: `merge` for the first-created one (it takes the
    bindings and units of the others), `discard` for each other one. Neither a journal restore nor a rewrite
    changes which Artifact registers the file."""
    kept = shared['kept'] == path
    others = ', '.join(shared['paths'])
    # An Artifact file the journal shows no creation of sorts first (path_clashes): say so, not "created first".
    journaled = shared['keptTransactionId'] is not None
    why = (f'{others} {"registers" if len(shared["paths"]) == 1 else "register"} the same file {shared["path"]}; this '
           + ('first-created Artifact takes' if journaled else
              'Artifact has no journaled creation, so it counts as the first and takes')
           + ' their bindings and units (merge)' if kept else
           f'{shared["kept"]} ' + (f'registered the file {shared["path"]} first' if journaled else
                                   f'has no journaled creation, so it counts as the first to register {shared["path"]},')
           + ' and takes the bindings and units of this Artifact, which is discarded')
    unavailable = {'available': False, 'reason': shared['reason'] or why}
    routes = {'journal': dict(unavailable), 'proposal': {'available': False, 'reason': JOURNAL_ONLY_REASON}}
    if shared['reason']:
        routes['merge' if kept else 'discard'] = dict(unavailable)
    elif kept:
        routes['merge'] = {'available': True, 'path': shared['path'], 'paths': list(shared['paths'])}
        routes['discard'] = {'available': False, 'reason': f'it registered {shared["path"]} first and keeps it; '
                                                           f'discard {others} instead'}
    else:
        routes['discard'] = {'available': True, 'keptPaths': [shared['kept']]}
    return routes


def _routes(cause, state, head, erased, partner_of=None, *, path=None, entity=None, kind=None,
            holders=None, clash=None, shared=None):
    if cause == DUPLICATE_PATH:
        return _path_routes(path, shared)
    # An untouched Node whose key an edited Node copied is not broken itself: repairing that Node clears
    # the clash; likewise the kept holder of a duplicate id, the others are discarded or repaired, and
    # the first-created holder of a journaled key clash, the others are rekeyed.
    kept = holders['kept'] if holders else None
    others = ', '.join(p for p in (holders or {}).get('paths', ()) if p != path)
    first = clash is not None and clash['kept'] == path
    blocked = ('the Node was permanently erased' if erased else
               f'{NOT_BROKEN}the duplicate id comes from {others}; discard or repair that' if kept and kept == path else
               f'{KEEPS_FIRST}{clash["key"]} as the first-created holder; {", ".join(clash["paths"])} '
               f'{"gets a new key" if len(clash["paths"]) == 1 else "get new keys"} (rekey)' if first else
               f'{NOT_BROKEN}the duplicate key comes from {partner_of}; repair that record' if partner_of else None)
    # A rewrite writes the record its file name names, so a file named otherwise cannot be rewritten.
    stem_ok = path is None or entity not in STEM or STEM[entity].fullmatch(Path(path).stem) is not None
    rekeyed = clash is not None and not first and not blocked and stem_ok
    journal = {'available': False}
    if blocked:
        journal['reason'] = blocked
    elif rekeyed and state not in ISSUED:
        # Restoring an edited later holder brings back the shared key: the rekey restores it with a new one.
        journal['reason'] = (f'restoring keeps the journaled key {clash["key"]}, which {clash["kept"]} keeps as the '
                             'first-created holder; rekey it instead (the journaled version with a new key)')
    elif state in ('unrecorded', 'ambiguous'):
        journal['reason'] = 'no single journaled write to restore' if state == 'ambiguous' else 'no journaled write'
    elif head is None:
        journal['reason'] = 'the last journaled write deleted this file'
    elif state == 'journaled':
        journal['reason'] = 'the file already equals the journal'
    else:
        journal = {'available': True, 'transactionId': head[0]}
    # A rewrite of a later holder of a journaled key clash gets a new key as a rekey does (and keeps its edits).
    proposal = ({'available': False, 'reason': blocked} if blocked else
                {'available': False, 'reason': JOURNAL_ONLY_REASON} if entity in JOURNAL_ONLY else
                {'available': True} if stem_ok else {'available': False, 'reason': BAD_STEM})
    routes = {'journal': journal, 'proposal': proposal}
    if cause == 'duplicate_key':
        # Rekey gives a Node that shares its journaled key with an earlier-created Node a new key and keeps
        # the old one as a former key (keyAliases); the earlier-created holder keeps the key. A rewrite
        # (route 2) of that Node gets a new key the same way.
        routes['rekey'] = ({'available': True, 'key': clash['key'], 'keptPaths': [clash['kept']]} if rekeyed else
                           {'available': False, 'reason': blocked or (BAD_STEM if not stem_ok else NOT_REKEYABLE)})
    if cause == 'duplicate_id':
        # Discard removes a file no journaled write left there: an unrecorded copy, or one written
        # again outside Core after its last write deleted it. A journaled holder is restored or rewritten.
        routes['discard'] = ({'available': False, 'reason': blocked} if blocked else
                             {'available': False, 'reason': 'its last journaled write left this file; restore or '
                                                            'rewrite it instead'} if kind not in (None, 'absent') else
                             {'available': True, 'keptPaths': [kept] if kept else
                              [p for p in holders['paths'] if p != path]})
    return routes


def _record(entity, path, entry, state, kind, writes, *, erased=False, partner_of=None, holders=None, clash=None,
            shared=None):
    head = writes[0] if kind == 'head' else None
    deletion = writes[0] if kind == 'absent' and len(writes) == 1 else None
    routes = _routes(entry['cause'], state, head, erased, partner_of, path=path, entity=entity, kind=kind,
                     holders=holders, clash=clash, shared=shared)
    item = {'entity': entity, 'id': entry['id'], 'idSource': entry['idSource'], 'path': path,
            'cause': entry['cause'], 'errors': entry['errors'][:FIRST_ERRORS], 'errorCount': len(entry['errors']),
            'state': state, 'headTransactionId': (head or deletion or (None,))[0], 'routes': routes}
    if state == 'ambiguous':
        item['candidateTransactionIds'] = sorted({w[0] for w in writes})
    hint = HINTS[state]
    if kind == 'absent' and state == 'edited':
        hint = 'the last journaled write deleted this file; it was written again outside Core'
    if state == 'journaled' and entry['cause'] in JOURNALED_CAUSES:
        hint += '; ' + JOURNALED_CAUSES[entry['cause']]
    elif entry['cause'] == 'duplicate_id':
        hint += '; ' + DUPLICATE_ID
    draft = shlex.join(['inspan', *draft_argv(path)])
    keys = [record_key(item)]  # the suggested --out is named after this record (validate.repair_files)
    discard, rekey = routes.get('discard', {}), routes.get('rekey', {})
    if entry['cause'] == DUPLICATE_PATH:
        # One command merges every holder of the file: the same line on each of them.
        merge = merge_argv(shared)
        item['pathClash'] = {'path': shared['path'], 'keptPath': shared['kept'], 'discardedPaths': list(shared['paths']),
                             'keptTransactionId': shared['keptTransactionId']}
        spelled = shared['spellings']
        if len(spelled) > 1:
            # Core reads paths that differ only in letter case or Unicode form as one file; a file system may not.
            hint += (f'; the Artifacts spell the file differently ({", ".join(spelled)}) and the merged one keeps '
                     f'{spelled[0]}: check that they are one file before approving')
        item['hint'] = hint + '; ' + routes['journal']['reason'] + (
            f': {shlex.join(["inspan", *merge])} (one repair for every holder; a person then applies the file '
            'it writes at a terminal with inspan apply <that file> --approve; afterwards observe the file again '
            'with inspan artifact-observation record)' if merge else
            '; fix the files by hand (for example from version control), then run inspan repair --check')
        item['commands'] = [shlex.join(['inspan', 'log', '--entity', entity, '--target', Path(path).stem])] if writes else []
        if merge:
            item['commands'].append(shlex.join(['inspan', *merge]))
        return item
    if rekey.get('available'):
        hint += (f'; {rekey["keptPaths"][0]} was created first and keeps {rekey["key"]}: give this Node a new key with '
                 f'{shlex.join(["inspan", *restore_argv(path, keys)])} (rekey: its journaled version with a new key; '
                 f'{rekey["key"]} becomes its former key in keyAliases, reads by {rekey["key"]} find the kept Node and '
                 'search lists both), or rewrite it with a Proposal, which gets a new key too '
                 f'({draft})')
    elif discard.get('available'):
        hint += (f'; discard this copy with {shlex.join(["inspan", *discard_argv([path], keys)])} '
                 f'(keeps {", ".join(discard["keptPaths"])}; compare them first)')
        if routes['journal']['available']:
            hint += f', or restore it with {shlex.join(["inspan", *restore_argv(path, keys)])}'
        elif routes['proposal']['available']:
            hint += f', or rewrite it with a Proposal ({draft})'
    elif routes['journal']['available'] and routes['proposal']['available']:
        hint += (f'; restore the journaled version with {shlex.join(["inspan", *restore_argv(path, keys)])} or rewrite it with a '
                 f'Proposal ({draft})')
    elif routes['journal']['available'] and entity in JOURNAL_ONLY:
        hint += f'; restore the journaled version with {shlex.join(["inspan", *restore_argv(path, keys)])} (journal restore only)'
    elif routes['journal']['available']:
        hint += (f'; restore the journaled version with {shlex.join(["inspan", *restore_argv(path, keys)])} '
                 f'({routes["proposal"]["reason"]}, so no Proposal can rewrite it)')
    elif routes['proposal']['available']:
        hint += f'; rewrite it with a Proposal ({draft})'
    elif entity in JOURNAL_ONLY:
        hint += (f'; {routes["journal"]["reason"]} and {JOURNAL_ONLY_REASON}, so Core cannot repair it: fix the file '
                 'by hand (for example from version control), then run inspan repair --check')
    else:
        hint += '; ' + routes['proposal']['reason']
    item['hint'] = hint
    # Core writes a record only to its own file, so the journal knows this path by its stem,
    # not by an id an outside edit may have changed. Quoted: the name comes from the store.
    target = CONFIG_ID if entity == 'config' else Path(path).stem
    item['commands'] = [shlex.join(['inspan', 'log', '--entity', entity, '--target', target])] if writes else []
    if routes['journal']['available'] or rekey.get('available'):
        item['commands'].append(shlex.join(['inspan', *restore_argv(path, keys)]))
    if routes['proposal']['available'] or rekey.get('available'):
        item['commands'].append(draft)
    if discard.get('available'):
        item['commands'].append(shlex.join(['inspan', *discard_argv([path], keys)]))
    return item


def record_key(item):
    """What names a record's suggested repair file (validate.repair_files): its path, state and last journaled write.
    Repairing it writes the file again, so the next suggestion for the same path gets another name."""
    return f"{item['path']} {item['state']} {item['headTransactionId'] or '-'}"


def prepared_file(keys):
    """The `--out` of a suggested restore or discard (design/repair-<hash>.prepared.json)."""
    return repair_files(keys)[0]


def restore_argv(target, keys):
    """`inspan repair` arguments that restore one target's journaled version (route 1), or `--all`.

    With `--out` (prepared_file of `keys`), so `inspan approve` has the prepared request to read.
    """
    return ['repair', target, '--out', prepared_file(keys)]


def draft_argv(target):
    """`inspan repair` arguments that draft a replace_* Proposal for one target, or for `--all` (route 2)."""
    return ['repair', '--draft-out', DRAFT_FILE, target]


def discard_argv(paths, keys=None, *, all_records=False):
    """`inspan repair` arguments that discard duplicate-id files, with `--all` restoring every other broken record.
    The `--out` is named after `keys` (record_key of every target), or after the paths when none are given."""
    return ['repair', *(['--all'] if all_records else []), *(a for p in paths for a in ('--discard', p)),
            '--out', prepared_file(list(paths) if keys is None else keys)]


def merge_argv(shared):
    """`inspan repair` arguments that merge the Artifacts of one duplicate path (path_clashes): the first-created
    one is the target and every other one a `--discard`, in one ChangeSet; None when Core cannot merge them. The
    `--out` is named after every holder's file, state and last write."""
    if shared['reason']:
        return None
    return ['repair', shared['kept'], *(a for p in shared['paths'] for a in ('--discard', p)),
            '--out', prepared_file(shared['keys'])]


def merge_command(item):
    """The quoted `inspan repair` command a duplicate-path record prints (merge_argv), or None when it has none."""
    return next((c for c in item['commands'] if c.startswith('inspan repair ')), None) if item.get('pathClash') else None


def record_command(item):
    """('repair' | 'rewrite' | 'discard', argv) of the one repair command a `--check` record offers, or None.

    Restoring the journal comes first (a rekey is prepared by the same command); a record route 1
    cannot restore is drafted as a Proposal, and a duplicate-id copy no journaled write left is
    discarded. The GUI shows this one command; `--check` lists every route. A holder of a duplicate
    Artifact path has the one command that merges all of them.
    """
    if item.get('pathClash'):
        command = merge_command(item)
        return ('repair', shlex.split(command)[1:]) if command else None
    if restorable(item):
        return 'repair', restore_argv(item['path'], [record_key(item)])
    if item['routes'].get('discard', {}).get('available'):
        return 'discard', discard_argv([item['path']], [record_key(item)])
    if item['routes']['proposal']['available']:
        return 'rewrite', draft_argv(item['path'])
    return None


def combined_commands(records, out_of_scope):
    """argv lists of the commands that repair every broken record in one ChangeSet (decision 1).

    `--all` only when the journal can restore (or a rekey can repair) all of them and nothing out of scope is broken;
    the draft of one Proposal for all of them only when each can be rewritten (an Artifact or trash
    entry: restored from the journal by that Proposal, draftable). A duplicate-id copy
    is discarded by name (`--discard`, never implied by `--all`), and only when its id has a kept
    holder: which copy goes is otherwise the user's choice.
    """
    targets = [item for item in records if needs_repair(item)]
    if not targets or out_of_scope:
        return []
    groups = {(i['entity'], i['id']) for i in targets if i['cause'] == 'duplicate_id'}
    kept = {(i['entity'], i['id']) for i in records if i['cause'] == 'duplicate_id' and not needs_repair(i)}
    if not groups <= kept:
        return []  # no holder is kept as it is, so which file stays is the user's choice
    discards = [i['path'] for i in targets if i['routes'].get('discard', {}).get('available')]
    rest = [i for i in targets if i['path'] not in discards]
    named = [a for p in discards for a in ('--discard', p)]
    commands = []
    keys = [record_key(i) for i in targets]
    if all(restorable(i) for i in rest):
        commands.append(discard_argv(discards, keys, all_records=bool(rest)) if discards else restore_argv('--all', keys))
    if rest and all(draftable(i) for i in rest):
        commands.append(['repair', '--draft-out', DRAFT_FILE, '--all', *named])
    return commands


def needs_repair(item):
    """Whether a `--check` record must be in the repair ChangeSet itself.

    An untouched duplicate-key partner and the first-created holder of a journaled key clash are
    listed only to explain another record; repairing that one fixes them.
    """
    return not item['routes']['journal'].get('reason', '').startswith(NOT_BROKEN)


def first_holder(item):
    """Whether a `--check` record is the first-created holder of a journaled key clash (it keeps the key)."""
    return item['routes']['journal'].get('reason', '').startswith(KEEPS_FIRST)


def _state(raw, writes):
    """(state, head kind, head writes) of one present broken file."""
    kind, heads = journal_head(writes)
    if kind is None:
        state = 'unrecorded'
    elif kind == 'ambiguous':
        state = 'ambiguous'
    elif kind == 'absent':
        state = 'edited'
    elif byte_hash(raw) == heads[0][2]:
        state = 'journaled'
    else:
        state = 'edited'
    return state, kind, heads


def journaled_file(raw, writes):
    """Whether `raw` (a file's current bytes) equals its last journaled write (state `journaled`); `writes` are the
    path's journal_writes entries. AI decision mode counts approval.decider only from a journaled config.json
    (ai_decisions.effective_decider)."""
    return bool(writes) and raw is not None and _state(raw, writes)[0] == 'journaled'


def _id_partners(snapshot, partition, writes):
    """{path: {kept, paths}} of every duplicate-id file: the id's holders and the one kept as the record.

    The kept holder sits at its own path (stem = id) in state journaled or
    unrecorded; the others are discarded or repaired. With no such holder `kept` is None and every
    holder is a target: which file stays is the user's choice.
    """
    groups = {}
    for entry in partition.broken:
        if entry['cause'] == 'duplicate_id':
            groups.setdefault((entry['entity'], entry['id']), []).append(entry['path'])
    partners = {}
    for (_, identifier), paths in groups.items():
        paths = sorted(paths)
        kept = next((p for p in paths if Path(p).stem == identifier and
                     _state(snapshot[p], writes.get(p, []))[0] in KEEPABLE), None)
        partners.update({p: {'kept': kept, 'paths': paths} for p in paths})
    return partners


def creation(writes, path):
    """(createdAt, transactionId) of the earliest committed write that created this file, or None.

    A create is a write whose before is None (a create_node, or a restore from the trash); its time
    is the derived index's createdAt of that transaction. `writes` is journal_writes' JournalWrites,
    in journal order; a plain dict knows no times, so no write counts.
    """
    created = getattr(writes, 'created', {})
    return next(((created[w[0]], w[0]) for w in writes.get(path, []) if w[1] is None and w[0] in created), None)


def journaled_key(writes, path, kind, heads):
    """The key of a Node file's one last journaled write, read through checked history (writes.reader).

    None when the file has no single last write, no reader is given or that journal cannot be read:
    the holder then counts as an edit that may have made the clash.
    """
    reader = getattr(writes, 'reader', None)
    if kind != 'head' or reader is None:
        return None
    try:
        value = reader(path, heads[0][0])
    except (ValueError, KeyError, TypeError, OSError, StoreError):
        return None
    key = value.get('key') if isinstance(value, dict) else None
    return key if isinstance(key, str) else None


def _key_groups(snapshot, partition, writes):
    """({path: clash paths} of key partners, {path: clash} of journaled key clashes) of every duplicate key.

    A holder is issued when its key is the one Core journaled for it: its file equals its last
    journaled write (ISSUED states), or it was edited outside Core and that write has the same key
    (journaled_key). Two or more issued holders are a journaled key clash, typical after a git merge:
    two branches each created a Node in one layer and each got the same next key. They are put in
    creation order: first, by Node id, holders the journal shows no creation for (they were in the
    store before its first journaled write of them: a baseline), then the others by the earliest
    committed write that created the file (creation: createdAt, then the Node id). The first keeps the key, edited or not (an edit made outside Core is not a break); every
    other one is rekeyed. Holders in other states (edited to this key, ambiguous, unrecorded) keep
    their own routes.
    Otherwise, when some holders are touched (edited to this key, or ambiguous) and others are not,
    only the touched ones made the clash: the issued holder (or, with none, every other holder) is
    their partner and is not broken itself. When none or all are touched, every holder stays a target.
    clash: {key, kept (path), keptTransactionId (its creation, or None), paths (the rekeyed ones)}.
    """
    groups = {}
    for entry in partition.broken:
        if entry['cause'] == 'duplicate_key' and isinstance(entry['hint'].get('key'), str):
            groups.setdefault(entry['hint']['key'], []).append(entry)
    partners, clashes = {}, {}
    for key, entries in groups.items():
        issued, touched, others = [], [], []
        for entry in entries:
            path = entry['path']
            state, kind, heads = _state(snapshot[path], writes.get(path, []))
            if state in ISSUED or (state == 'edited' and journaled_key(writes, path, kind, heads) == key):
                issued.append(entry)
            elif state in TOUCHED:
                touched.append(path)
            else:
                others.append(path)
        if len(issued) >= 2:
            order = []
            for entry in issued:
                made = creation(writes, entry['path'])
                order.append(((1, time_order(made[0], entry['id'])) if made else (0, entry['id']), entry, made))
            order.sort(key=lambda item: item[0])
            _, first, made = order[0]
            clash = {'key': key, 'kept': first['path'], 'keptTransactionId': made[1] if made else None,
                     'paths': [entry['path'] for _, entry, _ in order[1:]]}
            clashes.update({entry['path']: clash for _, entry, _ in order})
        elif touched and (issued or others):
            # An unrecorded holder beside an issued one is a target: a rewrite gives it a free key.
            kept = [entry['path'] for entry in issued] or others
            partners.update({path: ', '.join(touched) for path in kept})
    return partners, clashes


def path_clashes(snapshot, partition, writes):
    """{file: clash} of every Artifact file whose file path another Artifact registers too (a duplicate Artifact path).

    Typical after a git merge: two branches each registered the same new file under their own Artifact ID, so
    Git merged the two records cleanly and every Core write then fails. The holders are put in creation order
    as the holders of a journaled key clash are (_key_groups): the first keeps the registration and takes the
    bindings and units of the others (artifact_model.merge_artifacts), which are discarded. The records are
    valid and are merged as they are now, whatever their journal state.
    clash: {path (the registered file), kept (file), keptTransactionId (its creation, or None: a file the journal
    shows no creation of sorts first), paths (the discarded files), ids {file: Artifact ID}, spellings (the
    file path as each holder writes it, the kept one's first, each once), keys (what names the repair file),
    reason}. `reason` says why Core cannot merge them, else None: a holder not in its own file, or two
    different units under one unit ID (merge_artifacts).
    """
    clashes = {}
    table, files = partition.tables['artifact'], partition.paths['artifact']
    for shared, ids in shared_paths(table.values()):
        order, keys, misplaced = [], [], []
        for artifact_id in ids:
            file = files[artifact_id]
            state, kind, heads = _state(snapshot[file], writes.get(file, []))
            made = creation(writes, file)
            order.append(((1, time_order(made[0], artifact_id)) if made else (0, artifact_id), file, made))
            head = heads[0][0] if kind == 'head' or (kind == 'absent' and len(heads) == 1) else '-'
            keys.append(f'{file} {state} {head}')
            if Path(file).stem != artifact_id:
                misplaced.append(file)
        order.sort(key=lambda item: item[0])
        kept, others, made = order[0][1], [file for _, file, _ in order[1:]], order[0][2]
        by_file = {files[artifact_id]: artifact_id for artifact_id in ids}
        spellings = list(dict.fromkeys(table[by_file[file]]['path'] for file in (kept, *others)))
        reason = None
        if misplaced:
            reason = (f'{", ".join(misplaced)} {"is" if len(misplaced) == 1 else "are"} not named after the Artifact ID, '
                      f'so Core does not merge the Artifacts that register {shared}')
        else:
            try:
                merge_artifacts(table[by_file[kept]], [table[by_file[file]] for file in others])
            except ValueError as exc:
                reason = f'Core does not merge the Artifacts that register {shared}: {exc}'
        clash = {'path': shared, 'kept': kept, 'keptTransactionId': made[1] if made else None, 'paths': others,
                 'ids': by_file, 'spellings': spellings, 'keys': sorted(keys), 'reason': reason}
        clashes.update({file: clash for file in by_file})
    return clashes


def path_entries(snapshot, clashes):
    """One broken entry (as partition_snapshot lists them) per holder of a duplicate Artifact path, in path order.
    The partition does not list these records: each is valid and stays readable, only together they are not."""
    entries = []
    for file, clash in sorted(clashes.items()):
        others = ', '.join(clash['ids'][other] for other in sorted(clash['ids']) if other != file)
        entries.append({'entity': 'artifact', 'id': clash['ids'][file], 'idSource': 'document', 'path': file,
                        'cause': DUPLICATE_PATH,
                        'errors': [{'pointer': '/path', 'message': f'duplicate artifact path {clash["path"]} '
                                                                   f'(also registered by {others})'}],
                        'hint': {'path': clash['path']}, 'byteHash': byte_hash(snapshot[file])})
    return entries


def _partners(snapshot, partition, writes):
    keys, clashes = _key_groups(snapshot, partition, writes)
    return keys, _id_partners(snapshot, partition, writes), clashes, path_clashes(snapshot, partition, writes)


def _broken_record(snapshot, entry, writes, partners):
    entity, path = entry['entity'], entry['path']
    state, kind, heads = _state(snapshot[path], writes.get(path, []))
    erased = _erased(snapshot, entity, {entry['id'], Path(path).stem})
    keys, ids, clashes, shared = partners
    clash = clashes.get(path)
    return _record(entity, path, entry, state, kind, heads if kind else [], erased=erased,
                   partner_of=None if clash else keys.get(path), holders=ids.get(path), clash=clash,
                   shared=shared.get(path) if entry['cause'] == DUPLICATE_PATH else None)


def mark_dropped_edits(project, snapshot, partition, records, index):
    """Add `droppedEdits` to each record a journal restore would cost outside edits (the fields Apply lists).

    Reads only the head writes through checked history under the read gate; a record whose
    journal cannot be read gets no field (prepare then refuses it with the reason).
    """
    from .apply_engine import ApplyError, dropped_edits, readable_document, repair_journal, repair_reference
    # A rekey of an edited Node restores its journaled version too (with a new key).
    restorable = [item for item in records if item['routes']['journal']['available'] or
                  (rekeyable(item) and item['state'] == 'edited')]
    if not restorable:
        return
    journal = repair_journal(project, write=False, index=index)
    errors = {entry['path']: entry['errors'] for entry in partition.broken}
    config = config_entry(snapshot)
    if config is not None:
        errors[CONFIG_PATH] = config['errors']
    for item in restorable:
        readable, current = readable_document(snapshot.get(item['path']))
        if not readable:
            continue
        try:
            _, ref = repair_reference(journal, item['path'], item)
        except ApplyError:
            continue
        dropped = dropped_edits(current, ref, errors.get(item['path'], []))
        if dropped:
            item['droppedEdits'] = dropped
            item['hint'] += (f'; {"the rekey restores the journaled version and " if rekeyable(item) else "restoring "}'
                             f'drops the outside edits to {", ".join(dropped[:5])}'
                             f'{", …" if len(dropped) > 5 else ""} (a Proposal rewrite keeps them)')


def repair_target(snapshot, partition, writes, path):
    """The `--check` record of one model file, or None when it is not broken (or out of scope). A valid file edited
    outside Core after its last journaled write (edited_entries) has a record too (cause EDITED).

    `writes` is journal_writes of the current index. Apply asks this per repair operation, so a
    repair and `inspan repair --check` judge a file the same way.
    """
    if path == CONFIG_PATH:
        entry = config_entry(snapshot)
        if entry is None:
            entry = next((e for e in edited_entries(snapshot, partition, writes) if e['path'] == path), None)
        return _broken_record(snapshot, entry, writes, ({}, {}, {}, {})) if entry is not None else None
    entry = next((e for e in partition.broken if e['path'] == path), None)
    if entry is not None:
        return _broken_record(snapshot, entry, writes, _partners(snapshot, partition, writes)) if in_scope(entry) else None
    if path.startswith(SCOPE['artifact']) and path in snapshot:
        # A holder of a duplicate Artifact path: a valid record the partition keeps readable (path_entries).
        partners = _partners(snapshot, partition, writes)
        entry = next((e for e in path_entries(snapshot, partners[3]) if e['path'] == path), None)
        if entry is not None:
            return _broken_record(snapshot, entry, writes, partners)
    entry = next((e for e in edited_entries(snapshot, partition, writes) if e['path'] == path), None)
    if entry is not None:  # a valid file edited outside Core: routes 1 and 2 take it when it is named
        return _broken_record(snapshot, entry, writes, ({}, {}, {}, {}))
    return None


# The entities whose valid files outside_edits compares with their journal head (trash entries are left out: Core
# writes them only with the Node delete or restore that a later write would show), and the cause of their records.
EDIT_SCOPE = ('node', 'edge', 'view', 'artifact')
EDITED = 'edited_outside_core'
EDITED_MESSAGE = 'valid, but edited outside Core after its last journaled write (a hand edit of model JSON)'


def _edited(snapshot, partition, writes):
    """[(entity, id, path)] of the valid files outside_edits lists, in path order (`writes`: journal_writes)."""
    candidates = [(kind, identifier, path) for kind in EDIT_SCOPE for identifier, path in partition.paths[kind].items()]
    if CONFIG_PATH in snapshot and config_entry(snapshot) is None:
        candidates.append(('config', CONFIG_ID, CONFIG_PATH))
    found = []
    for kind, identifier, path in sorted(candidates, key=lambda item: item[2]):
        raw = snapshot.get(path)
        if raw is None or not writes.get(path):
            continue  # unrecorded: no journaled write of this path (fixtures, init's config.json, pre-journal stores)
        if kind == 'node' and _erased(snapshot, 'node', [identifier]):
            continue
        state, head_kind, _ = _state(raw, writes[path])
        if state == 'edited' and head_kind != 'ambiguous':
            found.append((kind, identifier, path))
    return found


def edited_entries(snapshot, partition, writes):
    """The entries (as partition_snapshot lists broken ones, cause EDITED) of the valid files edited outside Core:
    `inspan repair <path>` restores one from the journal (route 1) and `--draft-out` rewrites a Node, Edge, View
    or config.json with its current content (route 2, to keep the edit)."""
    entries = []
    for kind, identifier, path in _edited(snapshot, partition, writes):
        value = partition.tables[kind].get(identifier, {}) if kind != 'config' else {}
        hint = {key: value[key] for key in ('key', 'layer', 'type', 'title', 'lifecycle', 'from', 'to', 'path')
                if isinstance(value.get(key), str)}
        entries.append({'entity': kind, 'id': identifier, 'idSource': 'fixed' if kind == 'config' else 'record',
                        'path': path, 'cause': EDITED, 'errors': [{'pointer': '/', 'message': EDITED_MESSAGE}],
                        'hint': hint, 'byteHash': byte_hash(snapshot[path])})
    return entries


DELETED = 'deleted_outside_core'
EDIT_FOLDERS = {'model/nodes/': 'node', 'model/edges/': 'edge', 'model/views/': 'view', 'model/artifacts/': 'artifact'}


def _deleted(snapshot, writes, index):
    """[(entity, id, path, changeSetId)] of the model files (EDIT_FOLDERS) whose journal head wrote them and that are
    gone: deleted outside Core (a hand `rm`). The id is the file stem, the ChangeSet the one whose write is the head."""
    found = []
    for path in sorted(writes):
        folder = next((prefix for prefix in EDIT_FOLDERS if path.startswith(prefix)), None)
        if folder is None or path in snapshot or '/' in path[len(folder):] or not path.endswith('.json'):
            continue
        kind, heads = journal_head(writes[path])
        if kind != 'head' or heads[0][2] is None:
            continue  # deleted by Core (absent), never written, or two branches wrote it (the merge guard's)
        identifier = Path(path).stem
        if _erased(snapshot, EDIT_FOLDERS[folder], [identifier]):
            continue
        found.append((EDIT_FOLDERS[folder], identifier, path, (index.get(heads[0][0]) or {}).get('changeSetId')))
    return found


def outside_edits(snapshot, index):
    """[{path, entity, targetId, nodeId?, key?, state, changeSetId?}] of the model files changed outside Core after
    their last journaled write: `edited`, a valid Node, Edge, View or Artifact file (as partition_snapshot reads it) or
    a valid config.json whose bytes differ from their journal head (a hand edit of model JSON); `deleted`, a Node,
    Edge, View or Artifact file the journal head wrote that is gone (a hand delete; `changeSetId` names the ChangeSet
    whose write is the head, `inspan diff` shows its bytes). Read-only; reuses journal_writes, journal_head and _state.

    Left out: broken files (`inspan repair --check` lists them), an ambiguous head (two branches wrote the path:
    the merge guard owns it), a permanently erased Node (its journal items are erased, their hashes cleared), and an
    `unrecorded` file with no journaled write: checked-in fixtures, init's config.json, pre-journal projects and a file
    created by hand hold those, so Core cannot judge them. `nodeId` and `key` name the Node of a Node file."""
    partition = partition_snapshot(snapshot)
    writes, _ = journal_writes(index)
    found = []
    for kind, identifier, path in _edited(snapshot, partition, writes):
        item = {'path': path, 'entity': kind, 'targetId': identifier}
        if kind == 'node':
            item['nodeId'] = identifier
            key = partition.tables['node'].get(identifier, {}).get('key')
            if isinstance(key, str):
                item['key'] = key
        item['state'] = 'edited'
        found.append(item)
    for kind, identifier, path, change_id in _deleted(snapshot, writes, index):
        item = {'path': path, 'entity': kind, 'targetId': identifier}
        if kind == 'node':
            item['nodeId'] = identifier
        item['state'] = 'deleted'
        if change_id:
            item['changeSetId'] = change_id
        found.append(item)
    return sorted(found, key=lambda item: item['path'])


def check_repairs(project):
    """What `inspan repair --check` prints: every broken model file (Node, Edge, View, Artifact, trash entry,
    config.json) and how it can be repaired.

    Only the read gate is held (entering it may refresh the derived index, nothing else is written).
    A record a journal restore would cost outside edits names them (`droppedEdits`).
    """
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        index = transaction_index(root, write=False)
        result, partition = repair_records(snapshot, index, root)
        mark_dropped_edits(root, snapshot, partition, result['records'] + result['edited'], index)
    return result


def repair_records(snapshot, index, root, journal=None):
    """(`--check` result, partition) of one snapshot and journal index; `inspan repair` resolves its targets here.

    `journal` (apply_engine.repair_journal of the same index) reads the journaled key of an edited
    duplicate-key holder through checked history; without it one is built for the store `root`, so every caller
    judges a key clash the same way. The suggested repair files are named under that store's design/ folder as seen
    from the working directory (validate.naming_repairs).
    """
    with naming_repairs(root):
        return _repair_records(snapshot, index, root, journal)


def _repair_records(snapshot, index, root, journal):
    partition = partition_snapshot(snapshot)
    if journal is None and root is not None:
        from .apply_engine import repair_journal  # late: Apply reads this module
        journal = repair_journal(root, write=False, index=index)
    writes, unindexed = (journal['writes'], journal['unindexed']) if journal is not None else journal_writes(index)
    partners = _partners(snapshot, partition, writes)
    records = [_broken_record(snapshot, entry, writes, partners)
               for entry in partition.broken if in_scope(entry)]
    records += [_broken_record(snapshot, entry, writes, partners) for entry in path_entries(snapshot, partners[3])]
    config = config_entry(snapshot)
    if config is not None:
        records.append(_broken_record(snapshot, config, writes, partners))
    records.sort(key=lambda item: item['path'])
    out_of_scope = _out_of_scope(partition)
    commands = [shlex.join(['inspan', *argv]) for argv in combined_commands(records, out_of_scope)]
    # Valid files edited outside Core: not broken, so --check's status and --all leave them; a target names one.
    edited = [_broken_record(snapshot, entry, writes, ({}, {}, {}, {}))
              for entry in edited_entries(snapshot, partition, writes)]
    result = {'kind': 'repair_check', 'status': 'broken' if records or out_of_scope else 'ok',
              'records': records, 'outOfScope': out_of_scope, 'edited': edited,
              'detachedEdges': [compact_detached(item) for item in partition.detached.values()],
              'journal': {'source': 'transaction_index', 'unindexedTransactionIds': unindexed},
              'commands': commands}
    if unindexed:
        result['journal']['warning'] = ('these committed journals could not be summarized, so their writes are not '
                                        'counted; run inspan log to check them')
    return result, partition
