#!/usr/bin/env python3
"""Schema and structural validation, separated from plan applicability checks."""
from __future__ import annotations

import argparse
import contextlib
import contextvars
import hashlib
import os
from pathlib import Path
import shlex

from .model_store import byte_hash, decode_json, encode_json, project_access, read_snapshot, StoreError
from .resources import bundled_validator
from .artifact_model import check_artifacts, referenced_nodes, shared_paths
from .content_validation import ContentValidator, ContentValidationError
from .conflict_record import stored_warnings as conflict_warnings
from .inferred_record import stored_warnings as inferred_warnings
from .important import setting_warning as important_setting_warning
from .graph_traversal import confirmed_dependencies, cycle_trails

DEFAULT_MAX_NODE_BYTES = 262144
CONFIG_PATH = 'config.json'
DUPLICATE_PATH_ERROR = 'duplicate artifact path: '  # the validation error of Artifacts that register one file


def max_node_bytes(config):
    """Canonical JSON byte ceiling per Node document; compile enforces, validate warns."""
    return (config or {}).get('validation', {}).get('maxNodeBytes', DEFAULT_MAX_NODE_BYTES)


def load_json(path):
    return decode_json(Path(path).read_bytes())


MODEL_FOLDERS = {'node': 'model/nodes/', 'edge': 'model/edges/', 'view': 'model/views/',
                 'artifact': 'model/artifacts/', 'trash': 'trash/nodes/'}
# Readable fields a broken record still shows, only for placing and naming it.
HINT_FIELDS = {'node': ('key', 'layer', 'type', 'title', 'lifecycle'), 'edge': ('from', 'to', 'type', 'status'),
               'view': ('title',), 'artifact': ('path',), 'trash': ()}


def repair_operation_issues(change):
    """Repair-operation rules a JSON Schema cannot state, for a ChangeSet that already passed its schema.

    A repair names its file by path, so the path must be the target's own file (compared by
    case: a case variant would write another name on a case-insensitive disk). A journal repair
    restores the write it replaces, so both transaction links are the same.
    """
    issues = []
    for op in change['operations']:
        if op['action'] != 'repair':
            continue
        expected = (CONFIG_PATH if op['entity'] == 'config' else
                    f'{MODEL_FOLDERS[op["entity"]]}{op["targetId"]}.json')
        if op['path'] != expected:
            issues.append(f'repair {op["id"]}: path must be {expected}')
        if op['source'] == 'journal' and op['replacesTransactionId'] != op['sourceTransactionId']:
            issues.append(f'repair {op["id"]}: a journal repair replaces its sourceTransactionId')
    return issues


def changeset_issues(change):
    """The rules of one ChangeSet document a JSON Schema cannot state, for a ChangeSet that passed its schema."""
    issues = []
    op_ids = [op['id'] for op in change['operations']]
    if len(op_ids) != len(set(op_ids)):
        issues.append('duplicate operation ID')
    issues.extend(repair_operation_issues(change))
    for op in change['operations']:
        if op['action'] == 'erased':
            continue  # Explicitly unavailable historical payload, never executable.
        if op.get('causedByOperationId') and op['causedByOperationId'] not in op_ids:
            issues.append('unknown causedByOperationId')
        for patch in op.get('patch', []):
            if any(patch['path'] == field or patch['path'].startswith(field + '/')
                   for field in ('/id', '/schemaVersion', '/revision')):
                issues.append(f'patch mutates immutable or managed field: {patch["path"]}')
    return issues


class ModelPartition:
    """The model records of one snapshot split into readable, broken and detached ones.

    `tables[kind]` holds the records Core can index (id -> document, in path order) and
    `paths[kind]` their files. `broken` lists records that are not valid JSON, fail their
    schema, or share an id or a Node key with another record; every record of a duplicate is
    broken, since nothing says which one is right. `detached` holds schema-valid Edges whose
    endpoint is missing or broken; they are left out of `tables['edge']`, so no traversal reaches
    them. Records that pass their schema but break another rule (content, size, self-Edge,
    logical duplicate) stay readable and appear only in `errors`.

    Reads use this to show a broken record as broken; it never repairs or writes anything.
    `errors`/`warnings` are filled only by check_snapshot (the full validation). `sources` names
    the record or reference behind an error, so a repair can tell its own errors from others.
    """

    def __init__(self):
        self.tables = {kind: {} for kind in MODEL_FOLDERS}
        self.paths = {kind: {} for kind in MODEL_FOLDERS}
        self.broken, self.detached = [], {}
        self.errors = self.warnings = None
        self.content = {}  # Node id -> content result of check_snapshot's pass (validation_report reuses it)
        self.sources = {}  # error index -> what caused it; only repair_blockers reads it
        self._index = {}

    def add(self, entity, path, value, cause, issues, raw):
        identifier = value.get('id') if isinstance(value, dict) else None
        named = isinstance(identifier, str) and bool(identifier)
        hint = {key: value[key] for key in HINT_FIELDS[entity]
                if isinstance(value, dict) and isinstance(value.get(key), str)}
        entry = {'entity': entity, 'id': identifier if named else Path(path).stem,
                 'idSource': 'document' if named else 'filename', 'path': path, 'cause': cause,
                 'errors': issues, 'hint': hint, 'byteHash': byte_hash(raw)}
        self.broken.append(entry)
        self._index.setdefault((entity, entry['id']), entry)
        return entry

    def find(self, entity, identifier):
        """The broken record of that entity and id (the file stem when the id is unreadable), or None."""
        try:
            return self._index.get((entity, identifier))
        except TypeError:  # an unhashable id from a caller
            return None

    def settle(self, readable, documents, snapshot):
        """Duplicates become broken; the rest fill `tables`; Edges off the readable Nodes become detached."""
        unique = {kind: {} for kind in MODEL_FOLDERS}
        for kind, found in readable.items():
            for identifier, paths in found.items():
                if len(paths) == 1:
                    unique[kind][identifier] = paths[0]
                    continue
                for path in paths:
                    others = ', '.join(p for p in paths if p != path)
                    self.add(kind, path, documents[path], 'duplicate_id',
                             [{'pointer': '/id', 'message': f'duplicate {kind} id {identifier} (also in {others})'}],
                             snapshot[path])
        by_key = {}
        for nid, path in unique['node'].items():
            by_key.setdefault(documents[path]['key'], []).append(nid)
        for key, ids in by_key.items():
            if len(ids) > 1:
                for nid in ids:
                    path = unique['node'].pop(nid)
                    others = ', '.join(i for i in ids if i != nid)
                    self.add('node', path, documents[path], 'duplicate_key',
                             [{'pointer': '/key', 'message': f'duplicate node key {key} (also on {others})'}], snapshot[path])
        for kind, found in unique.items():
            ordered = sorted(found.items(), key=lambda item: item[1])
            self.tables[kind] = {identifier: documents[path] for identifier, path in ordered}
            self.paths[kind] = dict(ordered)
        nodes = self.tables['node']
        for eid, edge in list(self.tables['edge'].items()):
            ends = sorted({nid for nid in (edge['from'], edge['to']) if nid not in nodes})
            if ends:
                reason = 'broken_endpoint' if all(self.find('node', nid) for nid in ends) else 'missing_endpoint'
                self.detached[eid] = {'id': eid, 'path': self.paths['edge'].pop(eid), 'reason': reason,
                                      'nodeIds': ends, 'edge': self.tables['edge'].pop(eid)}

    def reference(self, node_id):
        """ok, broken or missing: the state of one Node reference (View section, binding, endpoint)."""
        if node_id in self.tables['node']:
            return 'ok'
        return 'broken' if self.find('node', node_id) else 'missing'


def compact_broken(entry):
    """One line per broken record for list outputs: where it is and its first error."""
    first = entry['errors'][0] if entry['errors'] else {'pointer': '/', 'message': entry['cause']}
    return {'entity': entry['entity'], 'id': entry['id'], 'path': entry['path'], 'cause': entry['cause'],
            'error': f'{first["pointer"]}: {first["message"]}'}


def compact_detached(item):
    return {key: item[key] for key in ('id', 'path', 'reason', 'nodeIds')}


def repair_blockers(checked, targets):
    """Start-check errors a repair ChangeSet cannot get past, and the broken records it leaves.

    `targets` maps each repaired path to the ids it repairs (the operation's targetId and the
    broken file's own id). An error passes only when it is
    - the JSON or schema error of a target file (cause invalid_json or schema), config.json included,
    - a reference (Edge endpoint, View section, Artifact binding) whose every absent id is a
      target; a dangling Edge must also be detached, so partition_snapshot owns that cascade,
    - a duplicate Node key whose holders are all targets but one: repairing them clears it,
    - a duplicate Node/Edge/View id whose files are all targets but one (a discard or a rewrite of
      the others); the final check still sees the result,
    - a duplicate Artifact path whose holders are all targets (a merge into the first-created one and a
      discard of the others).
    Everything else blocks, so a request without repairs never gets here.
    """
    ids = set().union(*targets.values()) if targets else set()
    by_path = {entry['path']: entry for entry in checked.broken}
    cleared, cleared_ids = set(), set()

    def passes(source):
        if source is None:
            return False
        if source[0] == 'record' and source[1] == CONFIG_PATH:
            return CONFIG_PATH in targets  # config.json is no partition record (model_repair.config_record)
        if source[0] == 'record':
            entry = by_path.get(source[1])
            return source[1] in targets and entry is not None and entry['cause'] in ('invalid_json', 'schema')
        if source[0] == 'reference':
            _, kind, identifier, absent = source
            return set(absent) <= ids and (kind != 'edge' or identifier in checked.detached)
        if source[0] == 'duplicate_key':
            if len(set(source[1]) - ids) <= 1:
                cleared.update(source[1])
                return True
        if source[0] == 'duplicate_path':
            return all(checked.paths['artifact'].get(holder) in targets for holder in source[1])
        if source[0] == 'duplicate_id':
            holders = {e['path'] for e in checked.broken
                       if e['cause'] == 'duplicate_id' and (e['entity'], e['id']) == source[1:]}
            if len(holders - targets.keys()) <= 1:
                cleared_ids.add(source[1:])
                return True
        return False

    blocking = [message for index, message in enumerate(checked.errors) if not passes(checked.sources.get(index))]
    others = [entry for entry in checked.broken if entry['path'] not in targets and
              not (entry['cause'] == 'duplicate_key' and entry['id'] in cleared) and
              not (entry['cause'] == 'duplicate_id' and (entry['entity'], entry['id']) in cleared_ids)]
    return blocking, others


def repair_targets(checked, repairs):
    """repair_blockers' targets from {path: targetId}: each path repairs its target id and the broken file's own id."""
    by_path = {entry['path']: entry for entry in checked.broken}
    return {path: {target} | ({by_path[path]['id']} if path in by_path else set()) for path, target in repairs.items()}


# The store whose <app>/design/ the repair files printed in this context are named under (naming_repairs), and the
# folder the printed commands are run in when that is not the working directory (printing_in).
_NAMING = contextvars.ContextVar('inspan_repair_naming', default=None)
_RUN_IN = contextvars.ContextVar('inspan_repair_run_in', default=None)


@contextlib.contextmanager
def naming_repairs(project):
    """Name the repair files printed inside this block under `project`'s <app>/design/ (repair_files); None keeps
    the enclosing store (or, with none, the plain `design/...`)."""
    if project is None:
        yield
        return
    token = _NAMING.set(Path(project))
    try:
        yield
    finally:
        _NAMING.reset(token)


@contextlib.contextmanager
def printing_in(directory):
    """Name the repair files printed inside this block for commands run in `directory` (the merge guard tells the user
    to run them in the application folder), not the working directory; None keeps the working directory."""
    if directory is None:
        yield
        return
    token = _RUN_IN.set(Path(directory))
    try:
        yield
    finally:
        _RUN_IN.reset(token)


def printed_design_path(project, name):
    """<app>/design/<name> as a printed command names it, so the command works from where it is run (the working
    directory, or printing_in's folder): relative to it when that is the application folder, inside it or above it,
    else absolute."""
    design = Path(project).resolve().parent / 'design'
    try:
        cwd = (_RUN_IN.get() or Path.cwd()).resolve()
    except OSError:
        return str(design / name)
    app = design.parent
    if cwd == app or app in cwd.parents or cwd in app.parents:
        return os.path.relpath(design / name, cwd)
    return str(design / name)


def repair_files(keys):
    """(prepared, approval): the `--out` and `--approval` a printed repair command names, under <app>/design/
    (agents/common.md, section 9) and named after `keys` (the targets and their journal heads): a repair moves every
    target, so the next suggestion gets a new name and never meets the files the last repair left (`--out` and the
    approval are written by exclusive create).
    Inside naming_repairs the path is printed_design_path of that store, so the command works from a subfolder of the
    application (cli_common.design_folder creates the folder); outside it, `design/...` as given."""
    stem = f"repair-{hashlib.sha256(chr(10).join(keys).encode()).hexdigest()[:12]}"
    project = _NAMING.get()
    names = (f'{stem}.prepared.json', f'{stem}.approval.json')
    if project is None:
        return tuple(f'design/{name}' for name in names)
    return tuple(printed_design_path(project, name) for name in names)


def _repair_all_command(broken):
    """The command that repairs every broken record in one ChangeSet, as `inspan repair --check` prints it (its
    `--out` is named after every target's record key: model_repair.record_key), when the store is known and Core
    has one; else `inspan repair --all` named after these records' keys."""
    project = _NAMING.get()
    if project is not None:
        from .model_repair import check_repairs  # late: model_repair reads this module
        try:
            commands = check_repairs(project)['commands']
        except (OSError, ValueError, StoreError):
            commands = []
        if commands and ' --out ' in commands[0]:
            return commands[0]
    keys = [f"{e['path']} {e['state']} {e.get('headTransactionId') or '-'}" if 'state' in e else e['path']
            for e in broken]
    return f'inspan repair --all --out {shlex.quote(repair_files(keys)[0])}'


def repair_incomplete_message(broken, errors, *, proposal=False):
    """The INVALID_MODEL text of a repair ChangeSet: the broken records it leaves first, then a few errors.

    `proposal` words the fix for a replace_* Proposal instead of a journal restore.
    """
    named = [f'{e["path"]} ({compact_broken(e)["error"]})' for e in broken]
    fix = ('add a replace_* operation for each, restore_journal_* for an Artifact or trash entry, rekey_node for a Node '
           'that shares its journaled key with an earlier-created Node (inspan repair --draft-out FILE --all drafts them '
           'all)' if proposal else
           f'{_repair_all_command(broken)}, or name every path')
    head = (f'{len(named)} broken record(s) are not repaired by this ChangeSet: ' + '; '.join(named[:5]) +
            ('; …' if len(named) > 5 else '') + f'; repair every broken record in one ChangeSet ({fix}). ') if named else ''
    # An error of a record already named says nothing new (its first error is in the list).
    listed = tuple(f'{e["path"]}: ' for e in broken[:5])
    errors = [message for message in errors if not message.startswith(listed)]
    shown = '; '.join(errors[:3]) + (f'; … {len(errors) - 3} more' if len(errors) > 3 else '')
    if any(message.startswith(DUPLICATE_PATH_ERROR) for message in errors):
        # A repair that leaves two Artifacts on one file. `repair --check` reads only valid Artifact files for that
        # clash, so the restore of a broken one whose path another Artifact registers is offered and ends here.
        return head + shown + (' (the repaired store would hold Artifacts that register one file; inspan repair --check '
                               'prints the merge that clears it. If it prints the restore of one of those Artifact files '
                               'instead, make that file valid by hand first, for example from version control)')
    return head + shown + ' (run inspan repair --check to list every broken record)'


def invalid_model_message(errors, broken=()):
    """The INVALID_MODEL / compile refusal text: broken records first (path and first error), then every error."""
    named = [f'{e["path"]} ({compact_broken(e)["error"]})' for e in broken]
    head = f'{len(named)} broken model record(s): ' + '; '.join(named[:5]) + ('; …' if len(named) > 5 else '') + '. ' if named else ''
    # Two branches each registered one file: `inspan repair --check` prints the command that merges the Artifacts.
    merge = ('; inspan repair --check prints the repair of a duplicate Artifact path'
             if any(error.startswith(DUPLICATE_PATH_ERROR) for error in errors) else '')
    return head + '; '.join(errors) + f' (run inspan validate to list every error{merge})'


def validate_documents(snapshot):
    """Validate an in-memory store snapshot without reading/writing project files.

    ChangeSet files (changes/) are history: HistoryQuery reads and checks them.
    """
    checked = check_snapshot(snapshot)
    return checked.errors, checked.warnings


def partition_snapshot(snapshot):
    """Only the record pass (JSON, record schemas, duplicate ids and keys, detached Edges).

    Reads build ModelQuery from it; content rules and cycles are not checked here.
    """
    return _inspect(snapshot, full=False)


def check_snapshot(snapshot):
    """validate_documents as a ModelPartition: the same errors and warnings plus the record split."""
    return _inspect(snapshot, full=True)


def _inspect(snapshot, full):
    errors, warnings, sources = [], [], {}
    documents, unreadable = {}, {}

    def blame(message, source):
        sources[len(errors)] = source
        errors.append(message)
    model_prefixes = tuple(MODEL_FOLDERS.values())
    for path, raw in snapshot.items():
        if path.startswith('changes/') or (not full and not path.startswith(model_prefixes)):
            continue
        try:
            documents[path] = decode_json(raw)
        except (ValueError, UnicodeError) as exc:
            blame(f'{path}: invalid JSON: {exc}', ('record', path))
            unreadable[path] = f'invalid JSON: {exc}'

    def check(data, schema_name, label):
        issues = []
        for err in bundled_validator(schema_name).iter_errors(data):
            loc = '/'.join(str(x) for x in err.path)
            blame(f'{label}: {loc or "/"}: {err.message}', ('record', label))
            issues.append({'pointer': '/' + loc, 'message': err.message})
        return issues

    def validate(data, schema_name, label):
        return not check(data, schema_name, label)

    partition = ModelPartition()
    readable = {kind: {} for kind in MODEL_FOLDERS}
    config = documents.get('config.json')
    config_valid = validate(config, 'config.schema.json', 'config.json') if full else False
    tables = {}
    for kind in ('node', 'edge', 'view', 'artifact', 'trash'):
        prefix = MODEL_FOLDERS[kind]
        table = tables[kind] = {}
        for path in snapshot:
            if not path.startswith(prefix):
                continue
            if path in unreadable:
                partition.add(kind, path, None, 'invalid_json', [{'pointer': '/', 'message': unreadable[path]}],
                              snapshot[path])
                continue
            value = documents[path]
            issues = check(value, kind + '.schema.json', path)
            if not issues and kind == 'node' and value['key'] in value.get('keyAliases', ()):
                # A rule JSON Schema cannot state: a broken record of this file, as a schema error is,
                # so `inspan repair --check` offers its journaled keyAliases back.
                issues = [{'pointer': '/keyAliases', 'message': f'keyAliases holds its own key {value["key"]}'}]
                blame(f'{path}: keyAliases: {issues[0]["message"]}', ('record', path))
            if issues:
                partition.add(kind, path, value, 'schema', issues, snapshot[path])
                continue
            identifier = value['id']
            if identifier in table:
                if kind in ('node', 'edge', 'view'):
                    # A repair that discards or rewrites all holders but one clears it (repair_blockers).
                    blame(f'duplicate {kind} id: {identifier}', ('duplicate_id', kind, identifier))
                else:
                    errors.append(f'duplicate {kind} id: {identifier}')
            table[identifier] = value
            readable[kind].setdefault(identifier, []).append(path)
    partition.settle(readable, documents, snapshot)
    if not full:
        return partition
    nodes, edges, views = (tables[k] for k in ('node', 'edge', 'view'))
    # A Node that failed its schema is not in `nodes`; a reference to it names the broken
    # record instead of calling the Node missing.
    unreadable_node = {e['id']: e for e in partition.broken
                       if e['entity'] == 'node' and e['cause'] in ('invalid_json', 'schema') and e['id'] not in nodes}

    def named(ids):
        return ', '.join(f'{nid} ({unreadable_node[nid]["path"]})' for nid in ids)

    trashed_ids = set()
    for entry in tables['trash'].values():
        nid = entry['node']['id']
        if nid in nodes or nid in trashed_ids:
            errors.append(f'{nid}: live/trash identity collision')
        trashed_ids.add(nid)
    for path, tombstone in documents.items():
        if path.startswith('erasures/nodes/'):
            if not validate(tombstone, 'erasure-tombstone.schema.json', path):
                continue
            if path != f'erasures/nodes/{tombstone["nodeId"]}.json':
                errors.append(f'{path}: invalid erasure tombstone')
            elif tombstone['nodeId'] in nodes or tombstone['nodeId'] in trashed_ids:
                errors.append(f'{path}: permanently erased Node cannot exist in live model or trash')
    content_validator = None
    if config_valid:
        try:
            content_validator = ContentValidator(config)
        except ContentValidationError as exc:
            # A config whose content policy Core rejects is a broken config.json (config repair).
            blame(str(exc), ('record', 'config.json'))
    keys = set()
    holders = {}
    for node in nodes.values():
        holders.setdefault(node['key'], []).append(node['id'])
    size_limit = max_node_bytes(config if config_valid else None)
    for node in nodes.values():
        if node['key'] in keys:
            blame(f'duplicate node key: {node["key"]}', ('duplicate_key', tuple(holders[node['key']])))
        keys.add(node['key'])
        size = len(encode_json(node))
        if size > size_limit:
            warnings.append(f'{node["id"]}: Node document is {size} bytes; validation.maxNodeBytes allows {size_limit}')
        if content_validator is not None:
            partition.content[node['id']], found, unchecked = content_validator.validate(node)
            errors.extend(found)
            warnings.extend(unchecked)
    # Stored conflict records (content.x-conflicts) are read as they are: a problem is a warning, never an error.
    warnings.extend(conflict_warnings(nodes))
    warnings.extend(inferred_warnings(nodes))
    from .skeleton import stored_warnings as skeleton_warnings
    warnings.extend(skeleton_warnings(nodes))
    ignored = important_setting_warning(config) if config_valid else None
    if ignored:
        warnings.append(ignored)  # config approval.important: Core ignores it (advisory)
    # A trashed key taken by a live Node blocks that entry's restore and the
    # deletion's rollback. Existing projects must stay compilable to fix it.
    for entry in tables['trash'].values():
        if entry['node']['key'] in keys:
            warnings.append(f'{entry["id"]}: live/trash key collision: {entry["node"]["key"]} is held by a live Node;'
                            ' restore and deletion rollback are blocked until that Node is deleted')
    triples = set()
    for edge in edges.values():
        frm, to, typ = edge['from'], edge['to'], edge['type']
        absent = [nid for nid in (frm, to) if nid not in nodes]
        if absent and all(nid in unreadable_node for nid in absent):
            blame(f'{edge["id"]}: edge references broken node {named(absent)}; fix that record first',
                  ('reference', 'edge', edge['id'], tuple(absent)))
        elif absent:
            blame(f'{edge["id"]}: dangling edge reference {frm} -> {to}', ('reference', 'edge', edge['id'], tuple(absent)))
        if frm == to:
            errors.append(f'{edge["id"]}: self-edge prohibited')
        triple = (typ, *sorted([frm, to])) if typ == 'related_to' else (typ, frm, to)
        if triple in triples:
            errors.append(f'{edge["id"]}: duplicate logical edge {triple}')
        triples.add(triple)
        if edge['status'] == 'suggested':
            warnings.append(f'{edge["id"]}: suggested edge is not auto-propagation ground')
    for view in views.values():
        for section in view['sections']:
            for nid in section['nodeIds']:
                if nid in unreadable_node:
                    blame(f'{view["id"]}: view references broken node {named([nid])}', ('reference', 'view', view['id'], (nid,)))
                elif nid not in nodes:
                    blame(f'{view["id"]}: view references missing node {nid}', ('reference', 'view', view['id'], (nid,)))

    for artifact in tables['artifact'].values():
        broken_targets = sorted(referenced_nodes(artifact) & unreadable_node.keys())
        if broken_targets:
            blame(f'{artifact["id"]}: artifact references broken node {named(broken_targets)}',
                  ('reference', 'artifact', artifact['id'], tuple(broken_targets)))
    # Artifacts that register one file (two branches each registered it): a repair that merges them into the
    # first-created one clears it (repair_blockers). The other rules are checked on one holder per path.
    later = set()
    for shared, holders in shared_paths(tables['artifact'].values()):
        blame(f'{DUPLICATE_PATH_ERROR}{shared}', ('duplicate_path', tuple(holders)))
        later.update(holders[1:])
    try:
        check_artifacts([artifact for artifact in tables['artifact'].values() if artifact['id'] not in later],
                        {**nodes, **dict.fromkeys(unreadable_node)})
    except ValueError as exc:
        errors.append(str(exc))

    adjacency = confirmed_dependencies(edges.values())
    for trail, _ in cycle_trails(adjacency, nodes):
        warnings.append('cyclic confirmed dependency (requires SCC review): ' + ' -> '.join(trail))
    partition.errors, partition.warnings, partition.sources = errors, warnings, sources
    return partition


def validate_project(project_dir, quiet=False):
    """Structural validation of the store."""
    with project_access(project_dir, mode='read') as root:
        try:
            errors, warnings = validate_documents(read_snapshot(root))
        except (OSError, StoreError) as exc:
            errors, warnings = [str(exc)], []
    if not quiet:
        for warning in warnings:
            print('WARN:', warning)
        for error in errors:
            print('ERROR:', error)
        print('PASS (structural checks only)' if not errors else 'FAIL')
    return errors, warnings


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('project_dir', type=Path)
    args = parser.parse_args()
    try:
        errs, _ = validate_project(args.project_dir)
    except (OSError, StoreError) as exc:
        print('ERROR:', exc)
        raise SystemExit(2)
    raise SystemExit(1 if errs else 0)
