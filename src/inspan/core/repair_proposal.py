"""Rewrite broken model records with a Proposal: replace_node, replace_edge, replace_view,
discard_node, discard_edge, discard_view for duplicate-id copies, and rekey_node for a Node that
shares its journaled key with an earlier-created Node.

Read-only. plan_replace checks a repair Proposal against the store and builds the repair
operations compile puts in its ChangeSet; validate-proposal reports the same errors, so a
passed report never fails compile. Each operation goes through the Apply Engine's own
check (check_repair_operation), so compile, prepare and apply judge it the same way.

The Proposal names the file by path and gives the record without the fields Core manages
(MANAGED). Core derives those like an update: key, lifecycle, origin and timestamps come
from the journal value, else from the broken file when they are valid there, else as for a
new record; the revision is one above every known one. A record with no single last write
(ambiguous) takes them from the candidate write the Proposal names (basisTransactionId),
else from the candidates' agreed values, and is draft. An unchanged journal value
compiles to a journal repair (route 1), so one Proposal carries both routes (decision 1). A
discard_* removes a duplicate-id copy no journaled write left, so one Proposal can rewrite one
record and remove another's copy; a discard is only ever named, never drafted unasked.
restore_journal_artifact and restore_journal_trash restore a broken Artifact or trash
entry's journaled version (its only route), so a Proposal that rewrites records carries them too.
A rekey_node names the file only: compile issues the new key (keyScheme, after every key and
keyAlias of the store and the keys replace_node issues) and keeps the old one as a keyAlias.

draft_repair_proposal writes nothing in the store: it returns a Proposal filled from
the journal where route 1 can restore a record, and from the broken file's valid fields
otherwise (basis inferred), with every field it could not fill named in a question.
"""
from pathlib import Path
import json
import shlex
import uuid

from jsonschema import Draft202012Validator, FormatChecker

from .apply_engine import (KEPT, ApplyError, check_repair_operation, complete_discards, dropped_edits,
                           present_candidates, readable_document, repair_journal, repair_reference, repair_revision)
from .content_validation import ContentValidator
from .query import ModelQuery
from .resources import SCHEMA_VERSION, schema_directory
from .model_repair import (CONFIG_ID, CONFIG_PATH, DRAFT_FILE, EDITED, JOURNAL_ONLY, NOT_REKEYABLE, config_entry, rekeyable,
                           repair_records, repair_target)
from .model_store import byte_hash, document_hash, encode_json, project_access, read_snapshot
from .node_lifecycle import revise_node
from .node_trash import reserved_node_keys
from .proposal_compiler import (PREFIX, CompileError, compute_impacts, cycle_path, issue_key, key_scheme, source_refs,
                                suggested_candidates, validate_entity)
from .repair_restore import RepairTargetError, discard_operation, journal_operation, rekey_operation, select_records
from .validate import (check_snapshot, load_json, max_node_bytes, naming_repairs, repair_blockers, repair_files,
                       repair_incomplete_message, repair_targets)
from .validate_proposal import (CONFIG_ACTIONS, DISCARD_ACTIONS, REKEY_ACTIONS, REPLACE_ACTIONS, RESTORE_JOURNAL_ACTIONS,
                                scope_unverified)

# Fields Core derives; a replace_* record that names one is refused (an update cannot set them either).
MANAGED = {'node': ('id', 'revision', 'schemaVersion', 'key', 'keyAliases', 'lifecycle', 'createdAt', 'updatedAt'),
           'edge': ('id', 'revision', 'schemaVersion', 'origin', 'createdAt', 'updatedAt'),
           'view': ('id', 'revision', 'schemaVersion'), 'config': ('revision', 'schemaVersion')}
FIELDS = {'node': ('layer', 'type', 'title', 'summary', 'content'),
          'edge': ('from', 'to', 'type', 'status', 'reason', 'watchPaths'),
          'view': ('title', 'description', 'sections'),
          'config': ('project', 'approval', 'ai', 'validation', 'implementation')}
REQUIRED = {'node': ('layer', 'type', 'title', 'content'), 'edge': ('from', 'to', 'type', 'status', 'reason'),
            'view': ('title', 'sections'), 'config': ('project', 'approval', 'ai')}
REWRITE_ACTIONS = {**REPLACE_ACTIONS, **CONFIG_ACTIONS}  # replace_* that write a record
ORIGIN = {'inferred': 'ai', 'user_explicit': 'human', 'source_explicit': 'import'}  # as link_nodes
EXCERPT = 240  # characters of broken JSON shown around the decoder's position
SHOWN = 5
_validators = {}


def replace_operations(proposal, actions=REPLACE_ACTIONS):
    """The replace_* operations of a Proposal, in its order (tolerant of a malformed one)."""
    operations = proposal.get('operations') if isinstance(proposal, dict) else None
    return [op for op in operations or [] if isinstance(op, dict) and op.get('action') in actions]


def target_id(path):
    """The record id a repair of this path names: the file stem, or `project` for config.json."""
    return CONFIG_ID if path == CONFIG_PATH else Path(path).stem


def discard_operations(proposal, actions=DISCARD_ACTIONS):
    """The discard_* (or other `actions`) operations of a Proposal, in its order (tolerant of a malformed one)."""
    operations = proposal.get('operations') if isinstance(proposal, dict) else None
    return [op for op in operations or [] if isinstance(op, dict) and op.get('action') in actions]


def managed_field_errors(proposal):
    """One error per managed field a replace_* record names; checked before the schema for a clear message."""
    errors = []
    for op in replace_operations(proposal):
        entity = REPLACE_ACTIONS[op['action']]
        record = op.get(entity)
        if isinstance(record, dict):
            errors += [f"{op.get('opId')}: '{field}' is managed by Core; omit it from {op['action']}"
                       for field in MANAGED[entity] if field in record]
    return errors


def _valid(entity, field, value):
    """Whether one field value passes its entity schema's property rule (formats included)."""
    if (entity, field) not in _validators:
        schema = load_json(schema_directory() / f'{entity}.schema.json')
        _validators[entity, field] = Draft202012Validator(schema['properties'][field], format_checker=FormatChecker())
    return _validators[entity, field].is_valid(value)


def excerpt(raw):
    """(text, truncated) around where the JSON decoder stopped: a safe view of bytes that do not parse."""
    text = raw.decode('utf-8', errors='replace')
    try:
        json.loads(text)
        position = 0
    except ValueError as exc:
        position = getattr(exc, 'pos', 0) or 0
    except RecursionError:
        position = 0  # nested too deep: the start of the file
    start = max(0, min(position - EXCERPT // 2, len(text) - EXCERPT))
    shown = text[start:start + EXCERPT]
    return shown, start > 0 or start + EXCERPT < len(text)


def _taken_keys(snapshot, targets):
    """Node keys a repaired Node may not take: every readable key and keyAlias in other Node files and in the trash."""
    return reserved_node_keys(None, snapshot=snapshot, skip=targets)


def _kept(entity, field, ref, current):
    """A managed field from the journal value, else from the broken file when valid there, else None."""
    if isinstance(ref, dict) and field in ref:
        return ref[field]
    if isinstance(current, dict) and field in current and _valid(entity, field, current[field]):
        return current[field]
    return None


def _preferred_key(record, ref, current):
    """The key a repaired Node keeps: the journaled one, else the file's own when valid for the layer."""
    if isinstance(ref, dict) and isinstance(ref.get('key'), str):
        return ref['key']
    key = current.get('key') if isinstance(current, dict) else None
    if isinstance(key, str) and _valid('node', 'key', key) and key.startswith(PREFIX[record['layer']] + '-'):
        return key
    return None


def _data(op, entity, target, ref, current, revision, key, *, single=True):
    """The full record a replace_* operation writes: its fields plus the derived managed ones.

    `single` is False when `ref` is one candidate of a record with no single last write: its
    managed fields stay, but the lifecycle is draft.
    """
    record = op[entity]
    if entity == 'config':
        # config.json has no id; Core sets the version and the revision.
        return {'schemaVersion': SCHEMA_VERSION, 'revision': revision,
                **{field: record[field] for field in FIELDS[entity] if field in record}}
    data = {'schemaVersion': SCHEMA_VERSION, 'id': target, 'revision': revision,
            **{field: record[field] for field in FIELDS[entity] if field in record}}
    if entity == 'node':
        data['key'] = key
        aliases = _kept('node', 'keyAliases', ref, current)
        if aliases is not None:
            data['keyAliases'] = aliases  # former keys stay: reads still resolve them
        # Decision 2: route 2 follows the update rules, so changed design content of a reviewed Node is draft.
        data['lifecycle'] = (revise_node(ref, dict(data, lifecycle=ref['lifecycle']))['lifecycle']
                             if ref and single else 'draft')
    elif entity == 'edge':
        data['origin'] = _kept('edge', 'origin', ref, current) or ORIGIN[op['basis']]
    for field in ('createdAt', 'updatedAt') if entity != 'view' else ():
        value = _kept(entity, field, ref, current)
        if value is not None:
            data[field] = value
    return data


def from_commands(path, candidates):
    """The `--draft-out ... --from TX PATH` command per candidate write (quoted)."""
    return [shlex.join(['inspan', 'repair', '--draft-out', DRAFT_FILE, '--from', tx, path]) for tx in candidates]


def disagreement(entity, present):
    """The first managed field (KEPT) the present candidates' values disagree on, or None."""
    for field in KEPT[entity]:
        if len({json.dumps(after.get(field, None), sort_keys=True) + str(field in after) for _, after in present}) > 1:
            return field
    return None


def _candidate_reference(entity, path, record, items, basis):
    """The journal value whose managed fields an ambiguous rewrite keeps.

    The candidate the Proposal names (basisTransactionId), else the first one when every
    candidate that left a record agrees on them; None when none did. Never a guess.
    """
    candidates = record.get('candidateTransactionIds', [])
    present = present_candidates(record, items)
    if basis is not None:
        if basis not in candidates:
            raise ApplyError('INVALID_OPERATION', f'{path}: basisTransactionId {basis} is not a candidate write; '
                             f'candidates: {", ".join(candidates)}')
        value = dict(present).get(basis)
        if value is None:
            raise ApplyError('INVALID_OPERATION', f'{path}: candidate {basis} deleted the file; name one that wrote it')
        return value
    field = disagreement(entity, present)
    if field is not None:
        raise ApplyError('INVALID_OPERATION', f'{path}: candidates {", ".join(candidates)} disagree on {field}; name '
                         f'basisTransactionId (inspan repair --draft-out FILE --from TX {path})')
    return present[0][1] if present else None


def _resolve(op, snapshot, checked, journal):
    """(--check record, journal items, journal value) of one replace_* target, or ApplyError in Proposal terms."""
    entity, path = REWRITE_ACTIONS[op['action']], op['path']
    raw = snapshot.get(path)
    record = repair_target(snapshot, checked, journal['writes'], path)
    if record is None:
        if raw is not None:
            raise ApplyError('INVALID_OPERATION', f'{path} is not broken; use update_{entity}')
        raise ApplyError('INVALID_OPERATION', f'{path} does not exist')
    route = record['routes']['proposal']
    if not route['available']:
        raise ApplyError('INVALID_OPERATION', f'{path} cannot be rewritten: {route["reason"]}')
    if op['baseFileHash'] != byte_hash(raw):
        raise ApplyError('PRECONDITION_CONFLICT', f'{path} changed since the Proposal was written: baseFileHash is '
                         f'{op["baseFileHash"]}, the file is now {byte_hash(raw)}; run inspan repair --check')
    items, ref = repair_reference(journal, path, record)
    basis = op.get('basisTransactionId')
    if basis is not None and record['state'] != 'ambiguous':
        raise ApplyError('INVALID_OPERATION', f'{path}: basisTransactionId is only for a record with no single last '
                         f'journaled write; this one is {record["state"]}, so omit it')
    if record['state'] == 'ambiguous':
        ref = _candidate_reference(entity, path, record, items, basis)
    if entity == 'node' and isinstance(ref, dict):
        node = op['node']
        if (node['layer'], node['type']) != (ref.get('layer'), ref.get('type')):
            raise ApplyError('INVALID_OPERATION', f'{path}: layer and type stay {ref.get("layer")}/{ref.get("type")} '
                             'as journaled; an update cannot change them either')
    return record, items, ref


def _resolve_discard(op, snapshot, checked, journal):
    """The --check record of one discard_* target, or ApplyError in Proposal terms."""
    path = op['path']
    raw = snapshot.get(path)
    record = repair_target(snapshot, checked, journal['writes'], path) if raw is not None else None
    if record is None:
        raise ApplyError('INVALID_OPERATION', f'{path} is not a broken file' if raw is not None else
                         f'{path} does not exist')
    route = record['routes'].get('discard', {'available': False, 'reason': 'only a duplicate-id file can be discarded'})
    if not route['available']:
        raise ApplyError('INVALID_OPERATION', f'{path} cannot be discarded: {route["reason"]}')
    if op['baseFileHash'] != byte_hash(raw):
        raise ApplyError('PRECONDITION_CONFLICT', f'{path} changed since the Proposal was written: baseFileHash is '
                         f'{op["baseFileHash"]}, the file is now {byte_hash(raw)}; run inspan repair --check')
    return record


def _resolve_rekey(op, snapshot, checked, journal):
    """The --check record of one rekey_node target (a later-created holder of a journaled key clash)."""
    path = op['path']
    raw = snapshot.get(path)
    record = repair_target(snapshot, checked, journal['writes'], path) if raw is not None else None
    if record is None:
        raise ApplyError('INVALID_OPERATION', f'{path} is not a broken file' if raw is not None else
                         f'{path} does not exist')
    route = record['routes'].get('rekey', {'available': False, 'reason': NOT_REKEYABLE})
    if not route['available']:
        raise ApplyError('INVALID_OPERATION', f'{path} cannot be rekeyed: {route["reason"]}')
    if op['baseFileHash'] != byte_hash(raw):
        raise ApplyError('PRECONDITION_CONFLICT', f'{path} changed since the Proposal was written: baseFileHash is '
                         f'{op["baseFileHash"]}, the file is now {byte_hash(raw)}; run inspan repair --check')
    return record


def _scheme(snapshot, ops):
    """The keyScheme new keys follow: a replace_config's, else the config's (sequential when unreadable)."""
    for op in ops:
        if op['action'] == 'replace_config':
            return key_scheme(op['config'])
    return key_scheme(readable_document(snapshot.get(CONFIG_PATH))[1])


def _resolve_restore(op, snapshot, checked, journal):
    """The --check record of one restore_journal_* target (an Artifact or trash entry route 1 restores)."""
    path = op['path']
    raw = snapshot.get(path)
    record = repair_target(snapshot, checked, journal['writes'], path) if raw is not None else None
    if record is None:
        raise ApplyError('INVALID_OPERATION', f'{path} is not a broken file' if raw is not None else
                         f'{path} does not exist')
    route = record['routes']['journal']
    if not route['available']:
        raise ApplyError('INVALID_OPERATION', f'{path} cannot be restored from the journal: {route["reason"]}')
    if op['baseFileHash'] != byte_hash(raw):
        raise ApplyError('PRECONDITION_CONFLICT', f'{path} changed since the Proposal was written: baseFileHash is '
                         f'{op["baseFileHash"]}, the file is now {byte_hash(raw)}; run inspan repair --check')
    return record


def plan_replace(proposal, root, *, write=True):
    """Check a schema-valid repair Proposal against the store; never writes model data.

    Returns {model, errors, final, operations, repairs, impacts, impactHops, suggestedOnly, warnings}
    (impactHops is a set of hop tuples, see proposal_compiler.compute_impacts):
    `model` is the start-check refusal (another broken record or error the Proposal does not
    repair), `errors` the per-operation problems, `final` the refusal of the repaired model.
    `write=False` keeps a reader from saving a rebuilt journal index.
    """
    result = {'model': None, 'errors': [], 'final': None, 'operations': [], 'repairs': [], 'impacts': [],
              'impactHops': set(), 'suggestedOnly': [], 'warnings': []}
    ops, discards = replace_operations(proposal, REWRITE_ACTIONS), discard_operations(proposal)
    restores = discard_operations(proposal, RESTORE_JOURNAL_ACTIONS)
    rekeys = sorted(discard_operations(proposal, REKEY_ACTIONS), key=lambda op: op['path'])
    snapshot = read_snapshot(root)
    checked = check_snapshot(snapshot)
    targets = {op['path']: target_id(op['path']) for op in ops + discards + restores + rekeys}
    blocking, others = repair_blockers(checked, repair_targets(checked, targets))
    journal = repair_journal(root, write=write)
    if blocking:
        result['model'] = repair_incomplete_message(others, blocking, proposal=True)
        return result
    resolved = {}
    for op in ops:
        try:
            resolved[op['opId']] = _resolve(op, snapshot, checked, journal)
        except ApplyError as exc:
            result['errors'].append(f"{op['opId']}: {exc}")
    restored = {}
    for op in restores:
        try:
            restored[op['opId']] = _resolve_restore(op, snapshot, checked, journal)
        except ApplyError as exc:
            result['errors'].append(f"{op['opId']}: {exc}")
    removed = {}
    for op in discards:
        try:
            removed[op['opId']] = _resolve_discard(op, snapshot, checked, journal)
        except ApplyError as exc:
            result['errors'].append(f"{op['opId']}: {exc}")
    rekeyed = {}
    for op in rekeys:
        try:
            rekeyed[op['opId']] = _resolve_rekey(op, snapshot, checked, journal)
        except ApplyError as exc:
            result['errors'].append(f"{op['opId']}: {exc}")
    if result['errors']:
        return result
    # Keys first: a journaled key always stays (a clash it leaves fails the final check), a still
    # valid key of the file stays when free (path order), the rest get new ones (keyScheme), then
    # each rekey_node one, in path order. A rewrite of a later holder of a journaled key clash gets a
    # new key too, its journaled key appended to keyAliases, as a rekey.
    taken, keys = _taken_keys(snapshot, targets), {}
    for op in rekeys:
        # A rekeyed holder's own key and former keys stay taken too: its key moves to keyAliases.
        taken |= reserved_node_keys(None, snapshot={op['path']: snapshot[op['path']]})
    node_ops = sorted((op for op in ops if op['action'] == 'replace_node'), key=lambda op: op['path'])
    for op in node_ops:
        # A rewritten Node keeps its former keys, so no new key may be one of them either.
        _, _, ref = resolved[op['opId']]
        taken.update(_kept('node', 'keyAliases', ref, readable_document(snapshot.get(op['path']))[1]) or ())
    rekeyed_rewrites = {op['opId'] for op in node_ops if rekeyable(resolved[op['opId']][0])}
    for journaled in (True, False):
        for op in node_ops:
            _, _, ref = resolved[op['opId']]
            if ((isinstance(ref, dict) and isinstance(ref.get('key'), str)) != journaled or op['opId'] in keys or
                    op['opId'] in rekeyed_rewrites):
                continue
            key = _preferred_key(op['node'], ref, readable_document(snapshot.get(op['path']))[1])
            if key is not None and (journaled or key not in taken):
                keys[op['opId']] = key
                taken.add(key)
    scheme = _scheme(snapshot, ops)
    for op in node_ops:
        if op['opId'] not in keys:
            keys[op['opId']] = issue_key(op['node']['layer'], target_id(op['path']), taken, scheme)
    after = dict(snapshot)
    seeds, sources, touched, unverified = [], set(), set(), {}
    for op in ops:
        entity, path, target = REWRITE_ACTIONS[op['action']], op['path'], target_id(op['path'])
        rec, items, ref = resolved[op['opId']]
        raw = snapshot.get(path)
        _, current = readable_document(raw)
        data = _data(op, entity, target, ref, current, repair_revision(items, current), keys.get(op['opId']),
                     single=rec['state'] != 'ambiguous')
        if op['opId'] in rekeyed_rewrites:
            data['keyAliases'] = [*ref.get('keyAliases', []), ref['key']]  # the shared key becomes a former key
        try:
            validate_entity(data, f'{entity}.schema.json')
        except CompileError as exc:
            result['errors'].append(f"{op['opId']}: {exc}")
            continue
        head = rec['headTransactionId']
        journaled = (rec['routes']['journal']['available'] and isinstance(ref, dict) and
                     document_hash(data) == document_hash(dict(ref, revision=data['revision'])))
        operation = {'id': op['opId'], 'entity': entity, 'action': 'repair', 'targetId': target, 'path': path,
                     'beforeFileHash': op['baseFileHash'], 'source': 'journal' if journaled else 'proposal',
                     **({'sourceTransactionId': head} if journaled else {}),
                     'replacesTransactionId': head, 'data': data, **source_refs(op)}
        try:
            data, ref, summary = check_repair_operation(operation, snapshot, checked, journal)
        except ApplyError as exc:
            result['errors'].append(f"{op['opId']}: {exc}")
            continue
        summary = {'opId': op['opId'], **summary}
        if rec['cause'] == 'invalid_json' and raw is not None:
            summary['excerpt'], summary['excerptTruncated'] = excerpt(raw)
        result['operations'].append(operation)
        result['repairs'].append(summary)
        after[path] = encode_json(data)
        if entity == 'node':
            touched.add(target)
            if not journaled:
                seeds.append((target, None))  # a journal value seeds nothing, as in Apply
        elif entity == 'edge' and not journaled:
            for edge in (ref, data):
                if isinstance(edge, dict) and isinstance(edge.get('from'), str):
                    seeds.append((edge['from'], None))
                    sources.add(edge['from'])
    for op in restores:
        operation, problem = journal_operation(restored[op['opId']], snapshot, journal, op['opId'])
        if problem is not None:
            result['errors'].append(f"{op['opId']}: {problem['reason']}")
            continue
        operation.update(source_refs(op))
        try:
            data, _, summary = check_repair_operation(operation, snapshot, checked, journal)
        except ApplyError as exc:
            result['errors'].append(f"{op['opId']}: {exc}")
            continue
        result['operations'].append(operation)
        result['repairs'].append({'opId': op['opId'], **summary})
        after[op['path']] = encode_json(data)
    for op in rekeys:
        operation, problem = rekey_operation(rekeyed[op['opId']], snapshot, journal, op['opId'], taken, scheme)
        if problem is not None:
            result['errors'].append(f"{op['opId']}: {problem['reason']}")
            continue
        operation.update(source_refs(op))
        try:
            data, _, summary = check_repair_operation(operation, snapshot, checked, journal)
        except ApplyError as exc:
            result['errors'].append(f"{op['opId']}: {exc}")
            continue
        result['operations'].append(operation)
        result['repairs'].append({'opId': op['opId'], **summary})
        after[op['path']] = encode_json(data)
        touched.add(operation['targetId'])  # its content is unchanged: no seed, as a journal repair
    for op in discards:
        operation = dict(discard_operation(removed[op['opId']], snapshot, op['opId']), **source_refs(op))
        try:
            _, _, summary = check_repair_operation(operation, snapshot, checked, journal)
        except ApplyError as exc:
            result['errors'].append(f"{op['opId']}: {exc}")
            continue
        result['operations'].append(operation)
        result['repairs'].append({'opId': op['opId'], **summary})
        after.pop(op['path'])
    if result['errors']:
        return result
    try:
        result['warnings'] += complete_discards(result['repairs'], checked, snapshot, after)[0]
    except ApplyError as exc:
        result['errors'].append(str(exc))
        return result
    final = check_snapshot(after)
    if final.errors:
        result['final'] = repair_incomplete_message(final.broken, final.errors, proposal=True)
        return result
    query = ModelQuery.from_snapshot(after, final)
    cycle = cycle_path(query.edges.values())
    if cycle:
        result['final'] = 'confirmed dependency cycle in the repaired model: ' + ' -> '.join(cycle)
        return result
    limit = max_node_bytes(query.config)
    validator = ContentValidator(query.config)
    for nid in sorted(touched):
        size = len(encode_json(query.nodes[nid]))
        if size > limit:
            result['errors'].append(f'{nid}: Node document is {size} bytes; validation.maxNodeBytes allows {limit}')
        unverified[nid] = validator.validate(query.nodes[nid])[2]
    result['warnings'] = scope_unverified(unverified, touched, False) + result['warnings']
    edges = list(query.edges.values())
    result['impacts'], result['impactHops'] = compute_impacts(query, seeds, edges, touched, sources)
    result['suggestedOnly'] = suggested_candidates(query, seeds, edges, touched, result['impacts'])
    return result


def _filled(entity, current):
    """(record, omitted fields) of the broken document's fields that pass their own schema rule."""
    record, omitted = {}, []
    document = current if isinstance(current, dict) else {}
    for field in FIELDS[entity]:
        if field in document and _valid(entity, field, document[field]):
            record[field] = document[field]
        elif field in document or field in REQUIRED[entity]:
            omitted.append(field)
    extra = sorted(k for k in document if k not in FIELDS[entity] and k not in MANAGED[entity])
    return record, omitted + extra


def _diff_commands(journal, item):
    """`inspan diff` of each candidate write's ChangeSet, limited to this record (quoted)."""
    stem = target_id(item['path'])
    return [shlex.join(['inspan', 'diff', journal['index'][tx]['changeSetId'], '--entity', item['entity'],
                        '--target', stem]) for tx in item.get('candidateTransactionIds', [])]


def _quoted(fields):
    return ', '.join(fields[:SHOWN]) + (', …' if len(fields) > SHOWN else '')


def draft_repair_proposal(project, targets=(), *, all_records=False, reason=None, basis=None, discards=()):
    """A replace_* Proposal for the named broken records (or --all), and a report; writes nothing in the store.

    Returns (proposal, report), or (None, result) with status ok when nothing is broken.
    A target route 1 can restore is filled from the journal (basis source_explicit, the
    outside edits it drops named in a question); any other is filled from its file's valid
    fields (basis inferred), and the fields it lacks block the Proposal until a human gives them.
    A record with no single last write lists one `--from TX` per candidate write, and blocks
    when they disagree on a managed field. `basis` (`--from`, one target) fills that record from
    the named candidate and records it as basisTransactionId. `discards` (`--discard`) add a discard_* per
    named duplicate-id copy; `--all` never adds one.
    """
    if reason is not None and (not isinstance(reason, str) or not reason.strip()):
        raise ApplyError('INVALID_INPUT', '--reason must not be empty')
    if (all_records and targets) or not (all_records or targets or discards):
        raise ApplyError('INVALID_INPUT', 'name the records to rewrite, or use --all (not both); --discard names copies '
                                          'to remove')
    if basis is not None and len(targets) != 1:
        raise ApplyError('INVALID_INPUT', '--from names a candidate write of one record: name exactly one target')
    with project_access(project, mode='read') as root, naming_repairs(root):
        snapshot = read_snapshot(root)
        journal = repair_journal(root, write=False)
        report, partition = repair_records(snapshot, journal['index'], root, journal)
        selected = select_records(targets, snapshot, report, partition, all_records=all_records, route='proposal',
                                  discards=discards)
        records, discarded = selected or ([], [])
        if not records and not discarded:
            if basis is not None:
                raise ApplyError('INVALID_INPUT', f'--from: {targets[0]} is not broken')
            return None, {'kind': 'repair_draft', 'status': 'ok', 'message': 'nothing to repair',
                          'targets': list(targets), 'records': []}
        if basis is not None and len(records) == 1 and (records[0]['state'] != 'ambiguous' or
                                                         basis not in records[0]['candidateTransactionIds']):
            item = records[0]
            raise ApplyError('INVALID_INPUT', f'--from {basis} is not a candidate write of {item["path"]}; '
                             + (f'candidates: {", ".join(item["candidateTransactionIds"])}'
                                if item['state'] == 'ambiguous' else
                                f'it has {"one last journaled write" if item["headTransactionId"] else "no journaled write"}'
                                f' ({item["state"]}), so omit --from'))
        errors = {entry['path']: entry['errors'] for entry in partition.broken}
        config = config_entry(snapshot)
        if config is not None:
            errors[CONFIG_PATH] = config['errors']
        operations, questions, items, problems = [], [], [], []
        for index, item in enumerate(sorted(records, key=lambda record: record['path']), start=1):
            path, entity = item['path'], item['entity']
            raw = snapshot.get(path)
            readable, current = readable_document(raw)
            op_id, question_id = f'op_repair_{index:03d}', f'q_repair_{index:03d}'
            target = {'opId': op_id, 'path': path, 'entity': entity, 'state': item['state'], 'cause': item['cause'],
                      'transactionId': item['headTransactionId']}
            op = {'opId': op_id, 'action': f'replace_{entity}', 'path': path, 'baseFileHash': byte_hash(raw)}
            if entity in JOURNAL_ONLY:
                # No rewrite for an Artifact or trash entry: the Proposal restores its journaled version.
                try:
                    _, ref = repair_reference(journal, path, item)
                except ApplyError as exc:
                    if journal['unindexed']:
                        raise
                    problems.append({'target': path, 'entity': entity, 'path': path, 'state': item['state'],
                                     'problem': 'journal_invalid', 'reason': f'{exc}; run inspan log to check it'})
                    continue
                dropped = dropped_edits(current, ref, errors.get(path, [])) if readable else []
                op = {'opId': op_id, 'action': f'restore_journal_{entity}', 'path': path, 'baseFileHash': byte_hash(raw),
                      'basis': 'source_explicit',
                      'reason': f'Restore {path} to its journaled version ({item["headTransactionId"]})'}
                target.update(filledFrom='journal', omittedFields=[], droppedEdits=dropped)
                if dropped:
                    questions.append({'id': question_id, 'blocking': False, 'relatedOpIds': [op_id],
                                      'text': f'{path} was edited outside Core at {_quoted(dropped)}; restoring the '
                                              'journaled version drops these edits, and no Proposal can rewrite an '
                                              'Artifact or a trash entry. Confirm with the user before compiling.'})
            elif rekeyable(item):
                # A journaled key clash: the Node created later gets a new key at compile; nothing else changes.
                rekey = item['routes']['rekey']
                kept = ', '.join(rekey['keptPaths'])
                dropped = []
                if item['state'] == 'edited' and readable:
                    # The rekey restores the journaled version: name the outside edits it drops.
                    try:
                        _, ref = repair_reference(journal, path, item)
                    except ApplyError as exc:
                        if journal['unindexed']:
                            raise
                        problems.append({'target': path, 'entity': entity, 'path': path, 'state': item['state'],
                                         'problem': 'journal_invalid', 'reason': f'{exc}; run inspan log to check it'})
                        continue
                    dropped = dropped_edits(current, ref, errors.get(path, []))
                op = {'opId': op_id, 'action': 'rekey_node', 'path': path, 'baseFileHash': byte_hash(raw),
                      'basis': 'source_explicit',
                      'reason': f'Rekey {path}: {kept} was created first and keeps {rekey["key"]}'}
                target.update(filledFrom='journal', omittedFields=[], droppedEdits=dropped,
                              rekey={'from': rekey['key'], 'keptPaths': list(rekey['keptPaths'])})
                text = (f'{path} shares key {rekey["key"]} with {kept}, which was created first and keeps it. Compile '
                        f'gives {path} a new key and keeps {rekey["key"]} as its former key (keyAliases): reads by '
                        f'{rekey["key"]} find the kept Node, the new key reads this one, and search lists both. ')
                if dropped:
                    text += (f'{path} was edited outside Core at {_quoted(dropped)}; the rekey restores its journaled '
                             f'version and drops these edits. To keep them, replace {op_id} with a replace_node of '
                             f'the values to keep (it gets a new key too). ')
                questions.append({'id': question_id, 'blocking': False, 'relatedOpIds': [op_id],
                                  'text': text + 'Confirm with the user before compiling; do not guess.'})
            elif item['cause'] == EDITED and readable:
                # A valid file edited outside Core (route 2): the rewrite keeps the edit, now through Core.
                record = {field: current[field] for field in FIELDS[entity] if field in current}
                op.update(basis='source_explicit', reason=f'Keep the outside edit of {path}: rewrite it through Core '
                          'with its current content', **{entity: record})
                target.update(filledFrom='file', omittedFields=[], droppedEdits=[])
                questions.append({'id': question_id, 'blocking': False, 'relatedOpIds': [op_id],
                                  'text': f'{path} was edited outside Core after its last journaled write; this draft '
                                          'keeps the edit as it is (inspan repair ' + path + ' restores the journaled '
                                          'version instead). Confirm with the user before compiling; do not guess.'})
            elif item['routes']['journal']['available']:
                try:
                    _, ref = repair_reference(journal, path, item)
                except ApplyError as exc:
                    if journal['unindexed']:
                        raise
                    problems.append({'target': path, 'entity': entity, 'path': path, 'state': item['state'],
                                     'problem': 'journal_invalid', 'reason': f'{exc}; run inspan log to check it'})
                    continue
                record = {field: ref[field] for field in FIELDS[entity] if field in ref}
                dropped = dropped_edits(current, ref, errors.get(path, [])) if readable else []
                op.update(basis='source_explicit', reason=f'Rewrite {path} with its journaled version '
                          f'({item["headTransactionId"]})', **{entity: record})
                target.update(filledFrom='journal', omittedFields=[], droppedEdits=dropped)
                if dropped:
                    questions.append({'id': question_id, 'blocking': False, 'relatedOpIds': [op_id],
                                      'text': f'{path} was edited outside Core at {_quoted(dropped)}; this draft keeps '
                                              f'the journaled values there. Keep any of these outside edits? Compare the '
                                              f'file with the journal (inspan diff, inspan repair --check) and edit {op_id} '
                                              'before compiling; do not guess.'})
            elif basis is not None:
                try:
                    found, _ = repair_reference(journal, path, item)
                except ApplyError as exc:
                    if journal['unindexed']:
                        raise
                    problems.append({'target': path, 'entity': entity, 'path': path, 'state': item['state'],
                                     'problem': 'journal_invalid', 'reason': f'{exc}; run inspan log to check it'})
                    continue
                value = dict(present_candidates(item, found)).get(basis)
                if value is None:
                    raise ApplyError('INVALID_INPUT', f'--from {basis} deleted {path}; name a candidate that wrote it')
                record = {field: value[field] for field in FIELDS[entity] if field in value}
                others = [tx for tx in item['candidateTransactionIds'] if tx != basis]
                # A config keeps no managed field from one candidate: every candidate bounds its policy.
                based = {} if entity == 'config' else {'basisTransactionId': basis}
                op.update(basis='source_explicit', reason=f'Rewrite {path} with candidate journal write {basis}',
                          **based, **{entity: record})
                target.update(filledFrom='journal', basisTransactionId=basis, omittedFields=[], droppedEdits=[])
                questions.append({'id': question_id, 'blocking': False, 'relatedOpIds': [op_id],
                                  'text': f'{path} has no single last journaled write; this draft keeps candidate '
                                          f'{basis} (its values, key and timestamps) and drafts it again. Other '
                                          f'candidates: {", ".join(others) or "none"}; compare them '
                                          f'({"; ".join(_diff_commands(journal, item))}) and confirm the choice with '
                                          'the user before compiling; do not guess.'})
            else:
                record, omitted = _filled(entity, current)
                filled = 'file' if record else 'empty'
                op.update(basis='inferred', reason=f'Rewrite {path} from the valid fields of its broken file' if record
                          else f'Rewrite {path}: nothing in the broken file is usable', **{entity: record})
                target.update(filledFrom=filled, omittedFields=omitted, droppedEdits=[])
                candidates = item.get('candidateTransactionIds') or []
                disagreed = None
                if candidates:
                    try:
                        found, _ = repair_reference(journal, path, item)
                    except ApplyError as exc:
                        if journal['unindexed']:
                            raise
                        problems.append({'target': path, 'entity': entity, 'path': path, 'state': item['state'],
                                         'problem': 'journal_invalid', 'reason': f'{exc}; run inspan log to check it'})
                        continue
                    disagreed = disagreement(entity, present_candidates(item, found))
                seen = (f'; its candidate journal writes disagree on {disagreed}, so name the one to keep'
                        if disagreed else '; candidate journal writes') if candidates else ''
                if candidates:
                    seen += (f': {"; ".join(from_commands(path, candidates))} (compare them: '
                             f'{"; ".join(_diff_commands(journal, item))})')
                missing = [field for field in REQUIRED[entity] if field not in record]
                text = (f'{path} ({item["state"]}, {item["cause"]}) has no journal value to restore{seen}. '
                        + (f'The values in {op_id} were read from the broken file; confirm them. ' if record else '')
                        + (f'Give {_quoted(omitted)} from the user or a source; ' if omitted else '')
                        + 'see inspan repair --check and do not guess.')
                blocking = bool(missing) or not readable or disagreed is not None
                questions.append({'id': question_id, 'blocking': blocking, 'relatedOpIds': [op_id], 'text': text})
                if blocking:
                    op['blockedBy'] = [question_id]
            if not readable and raw is not None:
                target['excerpt'], target['excerptTruncated'] = excerpt(raw)
            operations.append(op)
            items.append(target)
        if problems:
            parts = '; '.join(f'{p["path"]} ({p["state"]}: {p["reason"]})' for p in problems)
            raise RepairTargetError(f'cannot draft {len(problems)} target(s) from the journal: {parts}', problems)
        for index, item in enumerate(sorted(discarded, key=lambda record: record['path']), start=1):
            op, target, question = _discard_draft(item, snapshot, index)
            operations.append(op)
            items.append(target)
            if question:
                questions.append(question)
    paths = [op['path'] for op in operations]
    verb = 'Rewrite or discard' if any(op['action'] in DISCARD_ACTIONS for op in operations) else 'Rewrite'
    if any(op['action'] in REKEY_ACTIONS for op in operations):
        verb = 'Rekey' if all(op['action'] in REKEY_ACTIONS for op in operations) else verb + ' or rekey'
    summary = reason or (f'{verb} {len(paths)} broken record(s): ' + ', '.join(paths[:SHOWN]) +
                         (', …' if len(paths) > SHOWN else ''))
    blocked = any(q['blocking'] for q in questions)
    proposal = {'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal', 'proposalId': 'prop_repair_' + uuid.uuid4().hex,
                'status': 'needs_clarification' if blocked else 'ready', 'summary': summary,
                'operations': operations, 'questions': questions}
    return proposal, {'kind': 'repair_draft', 'status': proposal['status'], 'proposalId': proposal['proposalId'],
                      'targets': items}


def _discard_draft(item, snapshot, index):
    """(discard_* operation, report target, question or None) of one named duplicate-id copy.

    The user named it (`--discard`), so the basis is user_explicit; a copy whose content differs
    from the kept holder asks to confirm what it drops (non-blocking).
    """
    from .history import field_changes  # late: History reads the journal through this module
    path, entity, kept = item['path'], item['entity'], item['routes']['discard']['keptPaths']
    op_id = f'op_discard_{index:03d}'
    op = {'opId': op_id, 'action': f'discard_{entity}', 'path': path, 'baseFileHash': byte_hash(snapshot[path]),
          'basis': 'user_explicit', 'reason': f'Discard {path}, a copy of {entity} {item["id"]} kept in {", ".join(kept)}'}
    target = {'opId': op_id, 'path': path, 'entity': entity, 'state': item['state'], 'cause': item['cause'],
              'transactionId': item['headTransactionId'], 'discard': True, 'recordId': item['id'], 'keptPaths': kept}
    changes = [c['path'] for c in field_changes(readable_document(snapshot[path])[1],
                                                 readable_document(snapshot.get(kept[0]))[1]) if c['path'] != '/revision']
    question = None
    if changes:
        question = {'id': f'q_discard_{index:03d}', 'blocking': False, 'relatedOpIds': [op_id],
                    'text': f'{path} differs from the kept {kept[0]} at {_quoted(changes)}; discarding it drops those '
                            'values from the model (the journal keeps the bytes). Confirm with the user before '
                            'compiling; do not guess.'}
    return op, target, question


def draft_next(path, proposal, project=None):
    """The commands that follow a draft, for the report (quoted). The plan and prepared files are named after the
    draft's path and content (validate.repair_files), so the next draft never meets the files this one leaves; with
    `project`, under its design/ folder as seen from the working directory (validate.naming_repairs)."""
    with naming_repairs(project):
        prepared, _ = repair_files([str(path), document_hash(proposal)])
    plan = prepared[:-len('.prepared.json')] + '.plan.json'
    return [shlex.join(['inspan', 'validate-proposal', str(path)]),
            shlex.join(['inspan', 'compile', str(path), '--out', plan]),
            shlex.join(['inspan', 'prepare', plan, '--out', prepared])]
