"""Values marked important that were kept instead of changed, and the history of every marked value.

A value marked important (`content.x-important`, core/important) changes only on the person's yes. When a request
asks to change one, the session keeps it and the person decides; this module records that it was kept, so the person
sees what waits for them, and lists every marked value with what happened to it.

A record (`important-kept/ik_<32hex>.json`, important-kept.schema.json, append-only, outside the snapshot every
requestHash covers) names the Node (ID and key), the entry (path, value, why, sourceRefs), who kept it (`keptBy`:
ai:<name>, `session`, or the person's name; `keptByKind` ai, session or person), when, what the request asked in the
requester's words (`asked`, `requestedChange`, `requestedValue`), why it was kept (`reason`) and the tickets it answers
(`refs`). Two ways write one:

- `record_stop`: `inspan change` (and finish or fix, which run it) stops on an important_change at exit 4. Core keeps
  one record per entry and requestHash (`recordedVia` change, with the ChangeSet, the requestHash and the prepared
  file): the same ChangeSet prepared again in the same file, with the same change of the entry, is the same record; a
  revised request (another ChangeSet, file or change) is a new one, so the person's line names the newest request.
  The person's line to approve the change is shown only while that file still asks it (`_prepared_holds`).
- `keep_value`: `inspan important keep KEY --path PATH [--value JSON]` (`recordedVia` command), for a session that
  keeps the value before it writes any Proposal (with `--asked` and `--reason`), and for the person who says to keep
  it (`--by NAME`, their words in `--reason`; `terminal` whether typed at one). `--value` names the element when
  several entries share the path (one per element of an array). The same content again is the same record
  (`already_recorded`); a person's keep names the unresolved records it resolves, so their same words after a newer
  stop are a new record.

An entry is (nodeId, path, value): records, resolutions and waiting rows match on all three.

The state of a record is derived on read (`kept_records`), never stored: a person's record is `resolved` itself; an
AI's or a session's is `resolved` by the first of a later committed ChangeSet whose approved request changed or
removed that entry (`changed` or `removed`, with its approver) and a later person's record for that entry
(`kept_by_person`); else by the entry no longer being marked on a live Node (`unmarked`); else it is `unresolved`:
a person's decision waits (`waiting`: the exact choice, the person's line that changes it, the line that keeps it).
`inspan decisions`, `inspan open-items` (category `important`), `inspan context` and `inspan log` show them.

`important_values` (`inspan important`) lists every value marked important with its events: `marked` (the ChangeSet
that wrote the entry), `kept` and `kept_by_person` (these records), `changed` and `removed` (a ChangeSet that broke
the entry, as the Apply Engine judges it: important.broken_important), read from the committed journals. Permanent
erasure of a Node deletes its records (core/erasure). Nothing here approves or changes the model.
"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shlex

from .apply_engine import ApplyError, check_documents, timestamp
from .important import FIELD, broken_important, holds, important_entries, important_records, same_value as _same
from .model_store import (atomic_write, decode_json, encode_json, project_access, read_snapshot, safe_path,
                          time_order)
from .resources import SCHEMA_VERSION, bundled_validator, schema_messages

FOLDER = 'important-kept'
SCHEMA = 'important-kept.schema.json'
CODE = 'INVALID_IMPORTANT_KEPT'
SESSION = 'session'
KINDS = ('ai', 'session', 'person')
OUTCOMES = ('changed', 'removed', 'kept_by_person', 'unmarked')
ASKED_CHARS, REASON_CHARS = 4000, 1000
STOP_REASON = ('stopped before apply (exit 4): a value marked important changes only on the person\'s yes; the session '
               'kept it and asks them')
# The placeholders of the person's keep line: the last words of the line, unquoted when printed.
PERSON_NAME, PERSON_WORDS = '<name>', '<their words>'
RECENT = 3  # unresolved records `inspan context` shows; the rest are counted
REASON_SHOWN = 200  # a ChangeSet's trigger reason in an event, cut


def _fail(message, code=CODE):
    raise ApplyError(code, message)


def _shown(value):
    return json.dumps(value, ensure_ascii=False)


def _text(value, what, most):
    if not isinstance(value, str) or not value.strip():
        _fail(f'{what} is required', 'INVALID_INPUT')
    value = value.strip()
    if len(value) > most:
        _fail(f'{what} is at most {most} characters', 'INVALID_INPUT')
    return value


def _check(record):
    messages = schema_messages(bundled_validator(SCHEMA), record)
    if messages:
        _fail('; '.join(messages))


def _id(parts):
    return 'ik_' + hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()[:32]


def stored_records(root):
    """Every record, checked, in (keptAt, id) order. INVALID_IMPORTANT_KEPT for one that does not read or match its
    file name, or a folder that is not one."""
    folder = safe_path(root, FOLDER)
    if not folder.exists():
        return []
    if not folder.is_dir():
        _fail(f'{FOLDER} must be a directory')
    found = []
    for path in sorted(folder.glob('*.json')):
        try:
            record = decode_json(safe_path(root, path.relative_to(root)).read_bytes())
        except ValueError as exc:
            _fail(f'{FOLDER}/{path.name}: {exc}')
        _check(record)
        if path.name != record['id'] + '.json':
            _fail(f'an important-kept record does not match its file: {FOLDER}/{path.name}')
        found.append(record)
    return sorted(found, key=lambda record: time_order(record['keptAt'], record['id']))


def _write(root, record):
    """Write `record` unless its file is there; True when written."""
    _check(record)
    target = safe_path(root, f'{FOLDER}/{record["id"]}.json')
    if target.exists():
        return False
    target.parent.mkdir(exist_ok=True)
    atomic_write(target, encode_json(record))
    return True


ANY = object()  # _entry: any value (the first entry at the path)


def _at(node, path):
    """The x-important entries of `node` at `path` (several for an array: one per element)."""
    return [entry for entry in important_entries(node) if entry.get('path') == path]


def _entry(node, path, value=ANY):
    """The x-important entry of `node` at `path` whose value is `value` (ANY: the first one), or None."""
    return next((entry for entry in _at(node, path) if value is ANY or _same(entry.get('value'), value)), None)


def _content(record):
    """What a command record says, without its ID, time or derived state: two keeps that say the same."""
    return _shown({key: record.get(key) for key in ('nodeId', 'path', 'value', 'keptBy', 'keptByKind', 'asked',
                                                    'reason', 'requestedValue', 'refs')})


def _matches(record, other):
    """Whether two records (or a record and an importantChanges item) name the same entry: Node, path and value."""
    return ((record['nodeId'], record['path']) == (other.get('nodeId'), other.get('path'))
            and _same(record.get('value'), other.get('value')))


def _base(node, entry):
    record = {'nodeId': node['id'], 'key': node.get('key') or node['id'], 'path': entry['path'],
              'value': deepcopy(entry.get('value')), 'why': str(entry.get('why') or '')[:500] or '-'}
    if entry.get('sourceRefs'):
        record['sourceRefs'] = list(entry['sourceRefs'])
    return record


# --- writing ----------------------------------------------------------------------------------------------------

def keep_value(project, node_ref, path, *, kept_by, kind, reason, asked=None, requested=None, has_requested=False,
               refs=(), terminal=None, value=ANY):
    """`inspan important keep`: record that the value at `path` of the Node `node_ref` (ID or key) was kept. `kind` ai
    (kept_by ai:<name>), session (kept_by `session`) or person (kept_by their name, `terminal` whether typed at one).
    An AI or a session gives `asked` (the request in the requester's words); `requested` (with `has_requested`) is
    the value it asked for. `value` names the entry when several share `path` (INVALID_INPUT without it then).
    NOT_IMPORTANT when no x-important entry of a live Node has `path` (and `value`). The same content again writes
    nothing (`already_recorded`); a person's record names the unresolved records it resolves in its ID."""
    if kind not in KINDS:
        _fail(f'kind must be one of {", ".join(KINDS)}', 'INVALID_INPUT')
    reason = _text(reason, '--reason (why it is kept; a person\'s own words)', REASON_CHARS)
    asked = _text(asked, '--asked (what the request asked, in the requester\'s words)', ASKED_CHARS) \
        if kind != 'person' or asked is not None else None
    refs = list(dict.fromkeys(str(ref).strip() for ref in refs or ()))
    with project_access(project) as root:
        query, _ = check_documents(read_snapshot(root))
        node = query.get_node(query.node_id(node_ref))  # NotFoundError for an unknown ID or key
        label = node.get('key') or node['id']
        shared = _at(node, path)
        if value is ANY and len(shared) > 1:
            _fail(f'{label} {path} has {len(shared)} entries marked important (one per element): name the one kept '
                  'with --value (' + ', '.join(_shown(e.get('value')) for e in shared) + '); nothing was recorded',
                  'INVALID_INPUT')
        entry = _entry(node, path, value)
        if entry is None:
            marked = ', '.join(e['path'] + ('' if len(_at(node, e['path'])) < 2 else f' {_shown(e.get("value"))}')
                               for e in important_entries(node) if isinstance(e.get('path'), str))
            _fail(f'{label} {path}' + ('' if value is ANY else f' {_shown(value)}')
                  + ' is not marked important (x-important)'
                  + (f'; its marked paths: {marked}' if marked else '; it marks no value'), 'NOT_IMPORTANT')
        record = {'schemaVersion': SCHEMA_VERSION, 'id': '', **_base(node, entry), 'keptBy': kept_by,
                  'keptByKind': kind, 'keptAt': timestamp('microseconds'), 'recordedVia': 'command', 'reason': reason}
        if kind == 'person':
            record['terminal'] = bool(terminal)
        if asked is not None:
            record['asked'] = asked
        if has_requested:
            record['requestedValue'] = deepcopy(requested)
            record['requestedChange'] = 'changed'
        if refs:
            record['refs'] = refs
        content = ['command', record['nodeId'], record['path'], record['value'], kept_by, kind, asked, reason,
                   record.get('requestedValue'), refs]
        known = kept_records(root, read_snapshot(root)) if kind == 'person' else []
        resolves = sorted(item['id'] for item in known if item['state'] == 'unresolved' and _matches(item, record))
        # A person's keep names what it resolves: the same words after a newer stop are a new record; with nothing
        # left to resolve, the same words are the record already there.
        same = None if resolves else next((item for item in known if item['keptByKind'] == 'person'
                                           and _content(item) == _content(record)), None)
        record['id'] = same['id'] if same else _id(content + ([resolves] if resolves else []))
        written = _write(root, record)
        if not written:
            record = decode_json(safe_path(root, f'{FOLDER}/{record["id"]}.json').read_bytes())
        found = next(item for item in kept_records(root, read_snapshot(root)) if item['id'] == record['id'])
    return {'kind': 'important_kept_result', 'status': 'recorded' if written else 'already_recorded', 'record': found}


def record_stop(project, prepared, proposal, *, kept_by=SESSION, prepared_path=None):
    """Record each importantChanges entry of a prepared request that stopped before apply (`inspan change` exit 4):
    kept by `kept_by` (ai:<name> when the session named one, else `session`), asked in the Proposal's summary, with
    its externalRefs, the ChangeSet, the requestHash and the prepared file. One record per entry (Node, path, value)
    and requestHash: the item's own value and why, never another element's; the same ChangeSet prepared again in the
    same file with the same change of the entry reuses its unresolved record. ([record ID], [the person's keep line,
    keep_argv]) of each entry, written or found; the line names --value when several entries share the path."""
    items = ((prepared.get('approvalRequirement') or {}).get('importantChanges')) or []
    if not items:
        return [], []
    kind = 'session' if kept_by == SESSION else 'ai'
    summary = proposal.get('summary') if isinstance(proposal, dict) else None
    asked = (summary.strip()[:ASKED_CHARS] if isinstance(summary, str) and summary.strip() else
             prepared['changeSet']['trigger'].get('reason') or 'the change prepared in ' + str(prepared_path))
    refs = list(proposal.get('externalRefs') or ()) if isinstance(proposal, dict) else []
    ids, argvs = [], []
    with project_access(project) as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        records = kept_records(root, snapshot)
        relative = None
        if prepared_path is not None:
            try:
                relative = Path(prepared_path).resolve().relative_to(root.parent.resolve()).as_posix()
            except ValueError:
                relative = None
        for item in items:
            node = query.nodes.get(item['nodeId'])
            entry = _entry(node, item['path'], item.get('value')) if node else None
            base = (_base(node, entry) if entry is not None else
                    {'nodeId': item['nodeId'], 'key': item['key'], 'path': item['path'],
                     'value': deepcopy(item.get('value')), 'why': str(item.get('why') or '')[:500] or '-'})
            parts = ['change', prepared['requestHash'], item['nodeId'], item['path']]
            shared = len(_at(node, item['path'])) > 1
            if shared:
                parts.append(item.get('value'))  # one record per element of an array
            record = {'schemaVersion': SCHEMA_VERSION, 'id': _id(parts), **base,
                      'keptBy': kept_by, 'keptByKind': kind, 'keptAt': timestamp('microseconds'),
                      'recordedVia': 'change', 'asked': asked, 'requestedChange': item['change'],
                      'reason': STOP_REASON, 'changeSetId': prepared['changeSet']['id'],
                      'requestHash': prepared['requestHash']}
            if 'newValue' in item:
                record['requestedValue'] = deepcopy(item['newValue'])
            if refs:
                record['refs'] = refs
            if relative:
                record['prepared'] = relative
            # The same ChangeSet prepared again in the same file (a new requestHash, the same change of this entry)
            # is the record already there: its prepared file is this request.
            same = next((old for old in records if old['state'] == 'unresolved' and old['keptByKind'] != 'person'
                         and _matches(old, record)
                         and (old.get('changeSetId'), old.get('prepared'), old.get('requestedChange'))
                         == (record['changeSetId'], record.get('prepared'), record['requestedChange'])
                         and _same(old.get('requestedValue'), record.get('requestedValue'))), None)
            if same is not None:
                record = same
            else:
                _write(root, record)
            ids.append(record['id'])
            argvs.append(keep_argv(base['key'], base['path'], value=base['value'] if shared else ANY))
    return ids, argvs


# --- state --------------------------------------------------------------------------------------------------------

def _when(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00'))
    except (AttributeError, ValueError):
        return None


def _later(first, second):
    """Whether time `second` is after time `first` (unparsable: no)."""
    a, b = _when(first), _when(second)
    return a is not None and b is not None and b > a


def _approved_changes(history, nodes):
    """[(committedAt, changeSetId, approval, importantChanges item)] of every committed ChangeSet whose request changed
    or removed an x-important entry of a Node of `nodes`, oldest first."""
    from .history import HistoryError  # late: history imports the Apply Engine like this module
    found = []
    for entry in reversed(history.committed_changes()):
        record = entry['record']
        if not any(op['entity'] == 'node' and op['targetId'] in nodes for op in record['operations']):
            continue
        try:
            request = history.committed_request(entry['changeSetId']) or {}
        except (HistoryError, ApplyError, ValueError):
            continue  # an unreadable journal is reported by history and recovery, not here
        for item in (request.get('approvalRequirement') or {}).get('importantChanges') or ():
            if item.get('nodeId') in nodes:
                found.append((entry.get('committedAt') or record.get('appliedAt'), entry['changeSetId'],
                              record.get('approval') or {}, item))
    return found


def keep_argv(key, path, project_arg=None, value=ANY):
    """The line that records the person's keep: `inspan important keep KEY --path PATH [--value JSON] --by <name>
    --reason <their words>` (the last four words are the person's; `--value` when several entries share the path)."""
    return ['inspan', 'important', 'keep', key, '--path', path,
            *([] if value is ANY else ['--value', json.dumps(value, ensure_ascii=False)]),
            *(['--project', str(project_arg)] if project_arg else []), '--by', PERSON_NAME, '--reason', PERSON_WORDS]


def person_line(argv):
    """A person line as printed: quoted, with its last four words (`--by <name> --reason <their words>`) as they are."""
    return f'{shlex.join(argv[:-4])} {" ".join(argv[-4:])}'


def choice_text(record):
    """The exact choice the person makes: `KEY PATH: keep VALUE ("why") or change it to VALUE` (or `remove it`)."""
    if record.get('requestedChange') == 'removed' and 'requestedValue' not in record:
        other = 'remove it'
    elif 'requestedValue' in record:
        other = f'change it to {_shown(record["requestedValue"])}'
    else:
        other = 'change it as asked'
    return f'{record["key"]} {record["path"]}: keep {_shown(record["value"])} ("{record["why"]}") or {other}'


def _prepared_holds(root, record):
    """Whether the record's prepared file is there and still asks what the record says: the same ChangeSet, with an
    importantChanges item that changes this entry (Node, path, value) as the record names it."""
    prepared = record.get('prepared')
    if not prepared:
        return False
    try:
        found = decode_json((root.parent / prepared).read_bytes())
    except (OSError, ValueError):
        return False
    if not isinstance(found, dict) or (found.get('changeSet') or {}).get('id') != record.get('changeSetId'):
        return False
    items = (found.get('approvalRequirement') or {}).get('importantChanges') or ()
    return any(isinstance(item, dict) and _matches(record, item) and item.get('change') == record.get('requestedChange')
               and _same(item.get('newValue'), record.get('requestedValue')) for item in items)


def _waiting(root, record, project_arg, shared=False):
    """What the person decides for an unresolved record: the choice, the line that keeps it (with --value when
    `shared`: several entries share the path), and the line that records their yes to the change (`personArgv`, with
    `applyArgv`) while its prepared file is still that request, else how to prepare it (the change alone: `inspan
    change` stops at exit 4 and prints the person's line)."""
    from .prepared_requests import decision_path, person_approve_argv  # late: it imports the Apply Engine
    found = {'choice': choice_text(record), 'decidedBy': 'the person',
             'keepArgv': keep_argv(record['key'], record['path'], project_arg,
                                   record['value'] if shared else ANY)}
    prepared = record.get('prepared')
    if _prepared_holds(root, record):
        approval = Path(decision_path(prepared)).as_posix()
        tail = ['--project', str(project_arg)] if project_arg else []
        found['personArgv'] = person_approve_argv(prepared, approval)
        found['applyArgv'] = ['inspan', 'apply', prepared, '--approval', approval, *tail]
    else:
        found['changeHow'] = ('on the person\'s yes, prepare the change of this value alone in a Proposal: inspan '
                              'change stops at exit 4 and prints the line that records their yes')
    return found


def kept_records(root, snapshot, history=None, project_arg=None):
    """Every record (stored_records) with its derived `state` (`resolved`, `unresolved`) and `resolution`
    {outcome, at, ...} or, unresolved, `waiting` (_waiting). Caller holds the gate on `root`."""
    records = stored_records(root)
    if not records:
        return []
    query, _ = check_documents(snapshot)
    open_ids = {record['nodeId'] for record in records if record['keptByKind'] != 'person'}
    changes = []
    if open_ids:
        from .history import HistoryQuery  # late: history imports the Apply Engine like this module
        changes = _approved_changes(history or HistoryQuery(root), open_ids)
    shown = []
    for record in records:
        item = deepcopy(record)
        if record['keptByKind'] == 'person':
            item.update(state='resolved', resolution={'outcome': 'kept_by_person', 'at': record['keptAt'],
                                                      'by': record['keptBy'], 'recordId': record['id'],
                                                      'terminal': bool(record.get('terminal'))})
            shown.append(item)
            continue
        candidates = []
        for at, change_id, approval, change in changes:
            if _matches(record, change) and _later(record['keptAt'], at):
                resolution = {'outcome': change['change'], 'at': at, 'changeSetId': change_id,
                              'approvedBy': approval.get('approvedBy'), 'approvedVia': approval.get('approvedVia')}
                if 'newValue' in change:
                    resolution['newValue'] = deepcopy(change['newValue'])
                candidates.append(resolution)
                break
        person = next((other for other in records if other['keptByKind'] == 'person' and _matches(record, other)
                       and _later(record['keptAt'], other['keptAt'])), None)
        if person is not None:
            candidates.append({'outcome': 'kept_by_person', 'at': person['keptAt'], 'by': person['keptBy'],
                               'recordId': person['id'], 'reason': person['reason'],
                               'terminal': bool(person.get('terminal'))})
        node = query.nodes.get(record['nodeId'])
        if candidates:
            item.update(state='resolved', resolution=min(candidates, key=lambda found: _when(found['at'])))
        elif _entry(node, record['path'], record['value']) is None:
            item.update(state='resolved', resolution={'outcome': 'unmarked', 'at': None})
        else:
            item.update(state='unresolved', waiting=_waiting(root, record, project_arg,
                                                             len(_at(node, record['path'])) > 1))
        shown.append(item)
    return shown


def unresolved(records):
    """The unresolved records, newest first."""
    return [record for record in reversed(records) if record['state'] == 'unresolved']


def waiting_values(records):
    """One row per marked value (Node, path, value) with unresolved records, newest first: {nodeId, key, path, value,
    why, keptIds, latest (the newest record), waiting (of the newest record)}."""
    rows = {}
    for record in unresolved(records):
        row = rows.setdefault((record['nodeId'], record['path'], _shown(record['value'])), {
            'nodeId': record['nodeId'], 'key': record['key'], 'path': record['path'], 'value': record['value'],
            'why': record['why'], 'keptIds': [], 'latest': brief(record), **record['waiting']})
        row['keptIds'].append(record['id'])
    return list(rows.values())


def brief(record):
    """A record in a few fields: id, keptBy, keptByKind, keptAt, terminal (a person's), asked, requestedChange,
    requestedValue, reason, refs, state, resolution."""
    return {key: deepcopy(record[key]) for key in ('id', 'keptBy', 'keptByKind', 'keptAt', 'terminal', 'asked',
                                                   'requestedChange', 'requestedValue', 'reason', 'refs', 'state',
                                                   'resolution')
            if key in record}


def kept_by_text(by, terminal):
    """`by NAME`, with `, recorded without a terminal` for a person's keep not typed at one."""
    return f'by {by}' + (', recorded without a terminal' if terminal is False else '')


def kept_line(record):
    """One line of a record: `KEY PATH kept by WHO at WHEN: asked "..." [state]`."""
    asked = record.get('asked')
    if isinstance(asked, str) and len(asked) > 120:
        asked = asked[:119] + '…'
    state = record['state'] if record['state'] == 'unresolved' else f"resolved: {record['resolution']['outcome']}"
    return (f"{record['key']} {record['path']} kept {kept_by_text(record['keptBy'], record.get('terminal'))} at "
            f"{record['keptAt']}"
            + (f': asked "{asked}"' if asked else '') + f' [{state}]')


# --- the view of every marked value --------------------------------------------------------------------------

def _events(history, scope):
    """{(nodeId, path): [event]} of the committed ChangeSets that wrote a Node of `scope`, oldest first: `marked` (an
    entry written: a new path, or a value marked again), `changed` and `removed` (an entry broken)."""
    from .history import HistoryError  # late: history imports the Apply Engine like this module
    found = {}
    for entry in reversed(history.committed_changes()):
        record = entry['record']
        targets = {op['targetId'] for op in record['operations'] if op['entity'] == 'node'} & scope
        if not targets:
            continue
        try:
            sides = history.node_sides(entry['changeSetId'], targets)
        except (HistoryError, ApplyError, ValueError):
            continue  # an unreadable journal is reported by history and recovery, not here
        approval = record.get('approval') or {}
        reason = str((record.get('trigger') or {}).get('reason') or '')
        common = {'changeSetId': entry['changeSetId'], 'at': entry.get('committedAt') or record.get('appliedAt'),
                  'by': approval.get('approvedBy'), 'via': approval.get('approvedVia'),
                  'reason': reason if len(reason) <= REASON_SHOWN else reason[:REASON_SHOWN - 1] + '…'}
        for node_id, (before, after) in sorted(sides.items()):
            changed_paths = set()
            if isinstance(before, dict) and important_entries(before):
                broken = broken_important(before, after)
                for item in important_records(before, broken, after):
                    event = {'event': item['change'], **common, 'value': item.get('value'), 'why': item['why']}
                    if 'newValue' in item:
                        event['newValue'] = item['newValue']
                    found.setdefault((node_id, item['path']), []).append(event)
                    if item['change'] == 'changed':
                        changed_paths.add(item['path'])
            earlier = important_entries(before) if isinstance(before, dict) else []
            for mark in important_entries(after) if isinstance(after, dict) else []:
                if not isinstance(mark.get('path'), str) or mark['path'] in changed_paths:
                    continue
                if any(_same(mark, old) for old in earlier):
                    continue
                found.setdefault((node_id, mark['path']), []).append(
                    {'event': 'marked', **common, 'value': mark.get('value'), 'why': mark.get('why')})
    return found


def important_values(project, *, node=None, only_unresolved=False, project_arg=None):
    """`inspan important`: every value marked important on a live Node (or of the Node `node`, an ID or key), each
    {nodeId, key, title, layer, path, value, holds (whether the value is still at path), why, sourceRefs, marked (the
    newest `marked` event, or None when no
    committed journal shows it), events, unresolvedKept}, in layer, key and path order; `unmarked`: the values of
    those Nodes (or with records) that are no longer marked, with their events. `only_unresolved` keeps the values
    a person's decision waits on. Read-only."""
    from .history import HistoryQuery  # late: history imports the Apply Engine like this module
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        node_id = query.get_node(query.node_id(node))['id'] if node is not None else None
        history = HistoryQuery(root)
        records = kept_records(root, snapshot, history, project_arg)
        live = {nid for nid, item in query.nodes.items() if important_entries(item)}
        scope = ({node_id} if node_id is not None else
                 live | {record['nodeId'] for record in records})
        events = _events(history, scope)
    for record in records:
        if record['nodeId'] not in scope:
            continue
        event = {'event': 'kept_by_person' if record['keptByKind'] == 'person' else 'kept', 'at': record['keptAt'],
                 'by': record['keptBy'], 'recordId': record['id'], 'value': deepcopy(record['value']),
                 'reason': record['reason'], 'state': record['state']}
        for key in ('terminal', 'asked', 'requestedChange', 'requestedValue', 'refs', 'resolution', 'changeSetId'):
            if key in record:
                event[key] = deepcopy(record[key])
        events.setdefault((record['nodeId'], record['path']), []).append(event)
    for rows in events.values():
        rows.sort(key=lambda event: time_order(event['at'] or '', event.get('changeSetId') or event.get('recordId')))
    items, current = [], set()
    for nid in sorted(scope & set(query.nodes), key=lambda i: (query.nodes[i]['layer'], query.nodes[i].get('key') or '~', i)):
        found = query.nodes[nid]
        for entry in important_entries(found):
            if not isinstance(entry.get('path'), str):
                continue
            current.add((nid, entry['path']))
            rows = events.get((nid, entry['path']), [])
            if len(_at(found, entry['path'])) > 1:  # one entry per element: only this element's events
                rows = [event for event in rows if _same(event.get('value'), entry.get('value'))
                        or ('newValue' in event and _same(event['newValue'], entry.get('value')))]
            marks = [event for event in rows if event['event'] in ('marked', 'changed') and
                     _same(event.get('newValue' if event['event'] == 'changed' else 'value'), entry.get('value'))]
            item = {'nodeId': nid, 'key': found.get('key') or nid, 'title': found.get('title'), 'layer': found['layer'],
                    'path': entry['path'], 'value': deepcopy(entry.get('value')), 'holds': holds(found, entry),
                    'why': entry.get('why'),
                    'sourceRefs': list(entry.get('sourceRefs') or ()),
                    'marked': ({key: marks[-1][key] for key in ('changeSetId', 'at', 'by')} if marks else None),
                    'events': rows, 'unresolvedKept': sum(1 for event in rows if event.get('state') == 'unresolved')}
            items.append(item)
    gone = []
    for (nid, path), rows in sorted(events.items()):
        if (nid, path) in current:
            continue
        found = query.nodes.get(nid)
        gone.append({'nodeId': nid, 'key': (found or {}).get('key') or next(
            (r['key'] for r in records if r['nodeId'] == nid), nid), 'live': found is not None, 'path': path,
            'events': rows})
    if only_unresolved:
        items = [item for item in items if item['unresolvedKept']]
        gone = []
    waiting = waiting_values(records if node_id is None else [r for r in records if r['nodeId'] == node_id])
    return {'kind': 'important_values', 'node': node_id, 'count': len(items),
            'unresolved': sum(len(row['keptIds']) for row in waiting), 'items': items, 'unmarked': gone,
            'waiting': waiting}


def important_text(result):
    """What `inspan important` prints: each marked value, its events, then what waits for the person."""
    lines = [f"Values marked important ({FIELD}): {result['count']}"
             + (f"; {result['unresolved']} kept, waiting for the person's decision" if result['unresolved'] else '')]
    for item in result['items']:
        refs = f" (sources: {', '.join(item['sourceRefs'])})" if item['sourceRefs'] else ''
        marked = item['marked']
        held = '' if item['holds'] else ' (no longer holds there)'
        lines += ['', f"{item['key']} {item['path']} = {_shown(item['value'])}{held}: \"{item['why']}\"{refs}",
                  '  marked ' + (f"by {marked['changeSetId']} at {marked['at']}" + (f" ({marked['by']})"
                                                                                    if marked['by'] else '')
                                 if marked else 'before the recorded history (no committed journal shows it)')]
        lines += [f"  {_event_line(event)}" for event in item['events']]
    if result['unmarked']:
        lines += ['', 'No longer marked:']
        for item in result['unmarked']:
            lines.append(f"  {item['key']} {item['path']}" + ('' if item['live'] else ' (the Node is gone)'))
            lines += [f"    {_event_line(event)}" for event in item['events']]
    if result['waiting']:
        lines += ['', "Waiting for the person (only they decide; ask them the choice):"]
        for row in result['waiting']:
            lines.append(f"  - {row['choice']}")
            lines.append(f"    keep: {person_line(row['keepArgv'])}")
            if row.get('personArgv'):
                lines.append(f"    change, on their yes: {person_line(row['personArgv'])}, then "
                             f"{shlex.join(row['applyArgv'])}")
            else:
                lines.append(f"    change: {row['changeHow']}")
    return '\n'.join(lines) + '\n'


def _event_line(event):
    kind = event['event']
    who = f" {kept_by_text(event['by'], event.get('terminal'))}" if event.get('by') else ''
    if kind in ('marked', 'changed', 'removed'):
        what = (f"{_shown(event.get('value'))} -> {_shown(event['newValue'])}" if 'newValue' in event else
                _shown(event.get('value')))
        return f"{event['at']} {kind} in {event['changeSetId']}{who}: {what}"
    asked = f': asked "{event["asked"]}"' if event.get('asked') else ''
    state = '' if kind == 'kept_by_person' else (
        ' [unresolved]' if event['state'] == 'unresolved' else f" [resolved: {event['resolution']['outcome']}]")
    return f"{event['at']} {kind}{who}{asked}; why kept: {event['reason']}{state}"
