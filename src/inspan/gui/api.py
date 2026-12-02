"""Read API of the local GUI, independent of HTTP so tests call it directly.

Every payload keeps the Core return value unchanged under `result` and puts what
the GUI derives (layout coordinates, neighbour labels, the equivalent CLI command)
under `gui`. No approval, impact or revision logic is repeated here: the functions
call the same Core APIs as the CLI. The server serializes calls with one process
lock (CORE_GATE), so ModelCache needs no lock of its own.
"""
from ..core.inferred_record import standing, open_inferred

from contextlib import contextmanager
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import time

from ..core.apply_engine import ApplyError
from ..core.artifact_observation import get_artifact_status
from ..code.code_targets import code_targets
from ..code.design_lag import vanished
from ..core.query import ModelQuery, NotFoundError
from ..code.drift import drift_report
from ..report.design_quality import inspect_quality
from ..report.graph_layout import LAYERS, OTHER, file_column, layout
from . import search as gui_search
from ..report.tokens import LANGUAGES, layer_names
from ..core.history import HistoryQuery
from ..code.implementation_check import node_verification
from ..core.model_repair import (JOURNAL_ONLY, combined_commands, draft_argv, mark_dropped_edits, needs_repair, record_command,
                           repair_records)
from ..core.model_store import (RecoveryRequiredError, StoreBusyError, decode_json, document_hash,
                          inspect_pending, project_access, read_snapshot, safe_path, snapshot_hash,
                          transaction_index)
from ..report.open_items import open_items
from ..intake import ledger_find, ledger_sources
from ..report import open_items as open_items_module
from ..code.test_runs import list_test_runs
from ..core.validate import check_snapshot

MAX_AGE = 60.0  # seconds before a cached snapshot is re-read even when no mtime changed
WATCHED = ('config.json', 'model/nodes', 'model/edges', 'model/views', 'model/artifacts', 'trash/nodes',
           'erasures/nodes', 'erasures/events', 'changes', 'transactions')
RECORDS = ('artifact-observations', 'test-runs', 'git-links', 'reviews')
NESTED_RECORDS = ('reviews',)  # one subfolder per ChangeSet, then one per candidate Node (reviews/<id>/<nodeId>/...)
COMPACT = ('id', 'key', 'layer', 'type', 'title', 'revision', 'lifecycle')
EDGE_COMPACT = ('id', 'from', 'to', 'type', 'status', 'revision')
SEARCH_LIMIT = 50  # rows one page of one search kind carries
RAW_LIMIT = 65536  # characters of a broken record's file text a payload carries
BROKEN_PATH = re.compile(r'(model/(nodes|edges|views|artifacts)|trash/nodes)/[^/]+\.json')


def _stat(path):
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return None
    return (info.st_mtime_ns, info.st_size)


def signature(root, names=WATCHED):
    """Lock-free change probe. Atomic writes replace files, so the folder mtime moves."""
    return tuple(_stat(root / name) for name in names)


def records_signature(root, names=RECORDS):
    """Record folders keep one subfolder per Artifact or ChangeSet (artifact-observations/<id>/...).

    A second record for the same Artifact only touches its subfolder, so each subfolder is
    stat-ed too; 1,000 Artifacts stay in the millisecond range. Impact reviews keep one folder per
    candidate Node inside the ChangeSet's (NESTED_RECORDS), so those are stat-ed one level deeper.
    """
    items = []

    def children(folder):
        try:
            return sorted((entry for entry in os.scandir(folder) if entry.is_dir(follow_symlinks=False)),
                          key=lambda entry: entry.name)
        except (FileNotFoundError, NotADirectoryError):
            return []

    for name in names:
        folder = Path(root) / name
        items.append((name, _stat(folder)))
        for entry in children(folder):
            items.append((f'{name}/{entry.name}', _stat(entry.path)))
            if name in NESTED_RECORDS:
                items.extend((f'{name}/{entry.name}/{inner.name}', _stat(inner.path)) for inner in children(entry.path))
    return tuple(items)


HISTORY_FOLDERS = ('changes', 'transactions', 'validations', 'erasures/nodes', 'erasures/events')


def _stat_entry(path):
    try:
        info = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return (info.st_mtime_ns, info.st_size)


def history_signature(root):
    """Lock-free probe of everything a HistoryQuery reads: ChangeSet files, each journal's manifest,
    the validation copies and the erasure records, one stat each (mtime and size, as the journal index
    trusts a manifest). A new or finished journal, a recovery or an erasure moves it."""
    items = []
    for name in HISTORY_FOLDERS:
        folder = os.path.join(root, *name.split('/'))
        items.append((name, _stat_entry(folder)))
        try:
            names = sorted(entry.name for entry in os.scandir(folder))
        except (FileNotFoundError, NotADirectoryError):
            continue
        for child in names:
            path = os.path.join(folder, child, 'manifest.json') if name == 'transactions' else os.path.join(folder, child)
            items.append((f'{name}/{child}', _stat_entry(path)))
    return tuple(items)


HISTORY_EVIDENCE_KEPT = 4


class HistoryCache:
    """One HistoryQuery per history state, so a second listing or a paged one reads no journal again.

    A Node-filtered listing has to check every ChangeSet's journal once; without this every request
    paid that again. Of each journal the HistoryQuery keeps only which entities it names in which
    role, which is all a later listing needs. The journal data itself (manifests with their byte
    snapshots, decoded before and after) stays for the last HISTORY_EVIDENCE_KEPT ChangeSets a
    listing, a trace or a diff used, so the cache does not grow with the number of ChangeSets by
    their whole journals; a trace or diff of another ChangeSet reads that one journal again.
    The key is the model snapshotHash (the ChangeSet bytes) and `history_signature`. `counts` keeps
    the per-filter totals of that state. Requests are serialized by the server's CORE_GATE, like
    ModelCache.
    """

    def __init__(self, store):
        self.store = Path(store)
        self.key = self.history = None
        self.counts = {}

    def current(self, snapshot_hash):
        key = (snapshot_hash, history_signature(self.store))
        if self.history is None or key != self.key:
            self.history = None
            self.history, self.key, self.counts = HistoryQuery(self.store, evidence_limit=HISTORY_EVIDENCE_KEPT), key, {}
        return self.history


class ModelCache:
    """One validation and one ModelQuery per snapshot, re-read when a probe sees a change or MAX_AGE passes.

    `checked` (validate.check_snapshot) serves the project payload, the overview and the
    broken-record views; `raw` keeps the file bytes of broken records only.
    `repairs` is the `inspan repair --check` result of the same snapshot, read only when validation
    failed (a healthy store pays nothing); None then, or when the journal index cannot be read.
    `change_paths` (the ChangeSet files) says whether a prepared review session's ChangeSet was committed
    (gui_sessions). It is of the same bytes as everything else here.
    """

    def __init__(self, root, clock=time.monotonic):
        self.root = Path(root)
        self.clock = clock
        self.query = self.checked = self.repairs = None
        self.raw = {}
        self.change_paths = frozenset()
        self.snapshot_hash = None
        self.generation = 0
        self.signature = None
        self.verified_at = None

    def refresh(self):
        with project_access(self.root, mode='read') as root:
            probe = signature(root)
            snapshot = read_snapshot(root)
            digest = snapshot_hash(snapshot)
        if digest != self.snapshot_hash:
            checked = check_snapshot(snapshot)
            repairs = self._repairs(snapshot, probe) if checked.errors else None
            self.query = ModelQuery.from_snapshot(snapshot, checked)
            self.checked, self.raw = checked, {entry['path']: snapshot[entry['path']] for entry in checked.broken}
            self.repairs = repairs
            self.change_paths = frozenset(path for path in snapshot if path.startswith('changes/'))
            self.snapshot_hash = digest
            self.generation += 1
        self.signature, self.verified_at = probe, self.clock()
        return self

    def _repairs(self, snapshot, probe):
        """The `--check` result of this snapshot (model_repair.repair_records), read under the read gate.

        The journal index is read without saving it. A store that changed since the snapshot
        (another signature) gives None; the next probe sees the change and reads both again.
        """
        try:
            with project_access(self.root, mode='read') as root:
                if signature(root) != probe:
                    return None
                index = transaction_index(root, write=False)
        except (RecoveryRequiredError, OSError, ValueError):
            return None  # the GUI then shows only inspan repair --check
        report, partition = repair_records(snapshot, index, root)
        try:
            mark_dropped_edits(self.root, snapshot, partition, report['records'], index)
        except (RecoveryRequiredError, OSError, ValueError):
            pass  # the restore command stays; prepare names the dropped edits
        return report

    def probe(self):
        stale = (self.query is None or signature(self.root) != self.signature or
                 self.clock() - self.verified_at >= MAX_AGE)
        return self.refresh() if stale else self

    def current(self, force=False):
        return self.refresh() if force else self.probe()


MANAGED_NAMES = {'.inspan', '.inspan.lock', '.git'}


def check_export_dir(path, store, option='--export-dir'):
    """Refuse an export folder inside the store, its lock or .git before anything is created there."""
    resolved = path.resolve()
    store = Path(store).resolve()
    if (resolved == store or store in resolved.parents or
            any(part.casefold() in MANAGED_NAMES for part in (*path.parts, *resolved.parts))):
        raise ValueError(f'{option} must be outside .inspan, its lock file and .git: {path}')
    return path


def check_work_dir(path, store):
    """The same rule for the folder of review sessions and defers (`--work-dir`), and it is a folder or can become one.

    Nothing is created here. What is at `path` must be a folder; while nothing is there, the nearest part
    of the path that exists must be one (a file or a link that leads nowhere in the way is refused at the
    start, not at the first batch).
    """
    check_export_dir(path, store, '--work-dir')
    for place in (path, *path.parents):
        if os.path.lexists(place):
            if not os.path.isdir(place):
                raise ValueError(f'--work-dir must be a folder or a path where one can be made; this is not a folder: {place}')
            break
    return path


class GuiContext:
    """The project fixed at server start; requests never name another project."""

    def __init__(self, store, export_dir=None, work_dir=None, edit=False):
        self.store = Path(store)
        self.app = self.store.parent
        self.export_dir = check_export_dir(Path(export_dir).expanduser().absolute() if export_dir
                                           else self.app / 'design' / 'docs', self.store)
        # Review sessions and defers (gui_sessions): read by every server, written only with `edit` (`inspan gui`
        # without --read-only). The default here stays False: a context made in code writes nothing unless asked.
        self.work_dir = check_work_dir(Path(work_dir).expanduser().absolute() if work_dir
                                       else self.app / 'design' / 'gui', self.store)
        self.edit = bool(edit)
        self.given_dirs = (export_dir, work_dir)  # what --export-dir/--work-dir were given (gui_options)
        self.port = None  # the bound port, set by the server (gui_server.App)
        self.cache = ModelCache(self.store)
        self.history = HistoryCache(self.store)

    def cli(self, *args, project=True):
        """The copyable CLI line; `project=False` for the few commands that take no --project (`bulk section`)."""
        return ' '.join(['inspan', *map(shlex.quote, map(str, args)),
                         *(['--project', shlex.quote(str(self.app))] if project else [])])

    def gui_options(self):
        """The `inspan gui` options of this server: a line that starts it again (once it is stopped) keeps its port,
        folders and --read-only, so the open page reloads at the same address."""
        options = ['--port', self.port] if self.port else []
        for flag, given, path in (('--export-dir', self.given_dirs[0], self.export_dir), ('--work-dir', self.given_dirs[1], self.work_dir)):
            if given:
                options += [flag, path]
        return options + ([] if self.edit else ['--read-only'])

    def query(self):
        return self.cache.current().query


def json_body(value):
    """The bytes of a JSON answer exactly as the server sends them; ValueError for NaN or Infinity (they are not JSON).

    One function writes them and sizes them, so an answer that is held to a number of bytes (gui_focus) is
    measured as it will be sent. A lone surrogate, which UTF-8 cannot carry, goes out as its \\u escape.
    """
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8', errors='backslashreplace')


def _compact(node):
    return {**{key: node[key] for key in COMPACT}, 'standing': standing(node)}


def canvas_layout(nodes, edges, artifacts=None):
    """graph_layout coordinates for the canvas, as {id: [x, y]} to keep 1,000-Node payloads small.

    With `artifacts`, the registered files bound to these Nodes are added as a `code` overlay:
    a file column right of the layers and one link per file, Node and relation.
    """
    placed = layout(nodes, edges)
    if artifacts is not None:
        column = file_column(placed, artifacts, [n['id'] for n in nodes])
        by_id = {a['id']: a for a in artifacts}
        placed['code'] = {
            'files': [{'id': aid, 'path': by_id[aid]['path'], 'units': len(by_id[aid].get('units', [])),
                       'position': [p['x'], p['y']]} for aid, p in column['positions'].items()],
            'band': column['band'], 'links': column['links']}
    placed['positions'] = {nid: [p['x'], p['y']] for nid, p in placed['positions'].items()}
    return placed


def _edge(edge):
    value = {key: edge[key] for key in EDGE_COMPACT}
    if edge.get('watchPaths'):
        value['watchPaths'] = edge['watchPaths']
    return value


def _choice(value, allowed, name):
    if value is not None and value not in allowed:
        raise ValueError(f'{name} must be one of: {", ".join(allowed)}')
    return value


def integer(value, name, low, high, default):
    """Query-string integer in [low, high]; INVALID_INPUT otherwise."""
    if value is None or value == '':
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be an integer {low}..{high}') from None
    if str(number) != str(value).strip() or not low <= number <= high:
        raise ValueError(f'{name} must be an integer {low}..{high}')
    return number


def pointers(values):
    if not values:
        return None
    if not all(isinstance(v, str) and v.startswith('/') for v in values):
        raise ValueError('changedPath must be a JSON pointer starting with /')
    return list(values)


def broken_summary(query):
    """{count, byKind, items, detached} of one snapshot; zero and empty lists for a healthy store."""
    by_kind = {}
    for entry in query.broken:
        by_kind[entry['entity']] = by_kind.get(entry['entity'], 0) + 1
    return {'count': len(query.broken), 'byKind': dict(sorted(by_kind.items())), 'items': list(query.broken),
            'detached': [{key: d[key] for key in ('id', 'path', 'reason', 'nodeIds')} for d in query.detached.values()]}


REPAIR_FOLDER = 'repairs'  # under the GUI work folder: the prepared request and approval of a copied repair line


def repair_line(ctx, cache, argv):
    """The copyable line of one model_repair command; a restore or discard (`--out`) is prepared, approved and applied.

    Its `--out` becomes `<work folder>/repairs/repair-<key>.prepared.json`, absolute and named after the snapshot and
    the command, so the same broken state always gives the same line. `test -e P ||` skips the prepare when P is
    already there (a rerun after a refused confirmation or a failed apply: same snapshot, same request), and
    `inspan apply P --approve` asks the name and `yes <hash8>` at the terminal or reuses that request's approval
    (cli.approval_at_terminal). `mkdir -p` comes first when the folder is not there yet. In a POSIX shell `&&` and
    `||` bind left to right: ((mkdir && test) || repair) && apply. A draft (`--draft-out`) stays as it is.
    """
    if '--out' not in argv:
        return ctx.cli(*argv)
    folder = ctx.work_dir / REPAIR_FOLDER
    key = hashlib.sha256('\0'.join([cache.snapshot_hash, *argv]).encode('utf-8')).hexdigest()[:12]
    prepared, approval = (folder / f'repair-{key}.{name}.json' for name in ('prepared', 'approval'))
    at = argv.index('--out')
    line = (f'test -e {shlex.quote(str(prepared))} || {ctx.cli(*argv[:at + 1], prepared, *argv[at + 2:])} && '
            + ctx.cli('apply', prepared, '--approve', '--approval', approval))
    return line if folder.is_dir() else f'mkdir -p {shlex.quote(str(folder))} && {line}'


def repair_commands(ctx, cache, always=False):
    """gui.repair: copyable `inspan repair` commands for the broken records, or None for a valid model.

    {check, all, targets, byPath: {path: {name, command[, rewrite, droppedEdits]} | {reason}}, states: {path: state}};
    name is repair, rewrite or discard (model_repair.record_command; an Artifact or trash entry
    has only repair). A restore that would drop outside edits names them (`droppedEdits`) and, where a
    Proposal can rewrite the record, also offers that rewrite, which keeps them. An Artifact or trash
    entry gets no `rewrite`: its drafted Proposal is the same journal restore and drops the edits too.
    `all` repairs every broken record in one ChangeSet (decision 1), so one record's own command is
    refused while others are broken; it is null when no single command covers them all. Commands only: the GUI
    never runs them.
    """
    if not (cache.checked.errors or always):
        return None
    result = {'check': ctx.cli('repair', '--check'), 'all': None, 'targets': None, 'byPath': {}, 'states': {}}
    report = cache.repairs
    if report is None:
        return result
    combined = combined_commands(report['records'], report['outOfScope'])
    result.update(all=repair_line(ctx, cache, combined[0]) if combined else None,
                  targets=sum(1 for item in report['records'] if needs_repair(item)))
    for item in report['records']:
        found = record_command(item)
        reason = item['routes']['journal'].get('reason')
        if item['entity'] in JOURNAL_ONLY and reason:
            reason += '; ' + item['routes']['proposal']['reason']  # nothing else repairs an Artifact or trash entry
        result['byPath'][item['path']] = ({'name': found[0], 'command': repair_line(ctx, cache, found[1])} if found else
                                          {'reason': reason})
        if found and item.get('droppedEdits'):
            result['byPath'][item['path']]['droppedEdits'] = item['droppedEdits']
            if item['routes']['proposal']['available']:
                result['byPath'][item['path']]['rewrite'] = ctx.cli(*draft_argv(item['path']))
        result['states'][item['path']] = item['state']
    return result


def validation_status(cache):
    """`passed` or `failed` for the snapshot a ModelCache holds, as /api/project and the review summary report it."""
    return 'failed' if cache.checked.errors else 'passed'


def project_payload(ctx):
    cache = ctx.cache.current()
    query = cache.query
    # Same figures as `inspan validate`.
    errors, warnings = cache.checked.errors, cache.checked.warnings
    repair = repair_commands(ctx, cache)
    return {'result': {'projectRoot': str(ctx.app), 'store': str(ctx.store), 'config': query.get_config(),
                       'snapshotHash': cache.snapshot_hash, 'generation': cache.generation,
                       'counts': {'nodes': len(query.nodes), 'edges': len(query.edges), 'views': len(query.views),
                                  'artifacts': len(query.artifacts), 'trash': len(query.trash)},
                       'validation': {'status': validation_status(cache), 'errors': errors,
                                      'warnings': warnings},
                       'broken': broken_summary(query)},
            'gui': {'cli': ctx.cli('validate'), **({'repair': repair} if repair else {}),
                    'exportDir': str(ctx.export_dir), 'layerNames': {lang: layer_names(lang) for lang in LANGUAGES},
                    'edit': ctx.edit, 'workDir': str(ctx.work_dir),
                    'exportRelative': (ctx.export_dir.relative_to(ctx.app).as_posix()
                                       if ctx.app in ctx.export_dir.parents else str(ctx.export_dir)),
                    'cliProject': '--project ' + shlex.quote(str(ctx.app))}}


def status_payload(ctx):
    """ok / busy / recovery_required, never raising for the two expected states."""
    try:
        pending = inspect_pending(ctx.store)
    except StoreBusyError as exc:
        return {'result': {'state': 'busy', 'message': str(exc), 'pending': []}, 'gui': {}}
    items = ([{'id': t['id'], 'kind': 'tx', **{k: t[k] for k in ('status', 'changeSetId', 'error') if k in t}}
              for t in pending['transactions']] +
             [{'id': e['id'], 'kind': 'er'} for e in pending['erasures']] +
             [{'id': None, 'kind': u['kind'], 'message': u['message']} for u in pending['unreadable']])
    if pending['state'] == 'recovery_required':
        # Erasures resume first; `recover` takes both transaction and erasure IDs.
        commands = [ctx.cli('recover', item['id']) for kind in ('er', 'tx') for item in items if item['kind'] == kind]
        # `all`: every line in that order as one, for one copy and one run; `recover` exits 2 when one is not
        # recovered, so `&&` stops there (null for fewer than two lines).
        return {'result': {'state': 'recovery_required', 'pending': items},
                'gui': {'commands': commands, 'all': ' && '.join(commands) if len(commands) > 1 else None,
                        'cli': ctx.cli('recover', '<transactionId>')}}
    try:
        cache = ctx.cache.probe()
    except StoreBusyError as exc:
        return {'result': {'state': 'busy', 'message': str(exc), 'pending': []}, 'gui': {}}
    return {'result': {'state': 'ok', 'pending': [], 'snapshotHash': cache.snapshot_hash,
                       'generation': cache.generation}, 'gui': {}}


def flag(value, name):
    """Query-string boolean: 1/true or 0/false; false when absent."""
    if value in (None, '', '0', 'false'):
        return False
    if value in ('1', 'true'):
        return True
    raise ValueError(f'{name} must be true or false')


EDGE_LIST = 500  # Edges one listing carries at most; `total` and `gui.groups` count every one
EDGE_LAYERS = (*LAYERS, OTHER)


def _edge_layers(query, edge):
    """(from layer, to layer) of an Edge by its Nodes; a layer outside L0..L6 is `other`, as in the overview."""
    return tuple(layer if layer in LAYERS else OTHER
                 for layer in (query.nodes[edge[side]]['layer'] for side in ('from', 'to')))


def edges_payload(ctx, status=None, from_layer=None, to_layer=None, limit=None, offset=None):
    """Edges with their reason, as `inspan edges [--status]` prints them (and `origin`, which its --details adds), plus
    compact labels of the Nodes they join.

    `from`/`to` keep the Edges that join those layers, `limit` (0..EDGE_LIST) and `offset` page them. `total`
    counts every Edge that matches, and gui.groups counts every Edge of the status per layer pair (largest
    first) whatever the page and the layer filter are, so a listing of more than EDGE_LIST Edges still shows
    true group sizes: a reader opens one pair and pages through it.
    """
    query = ctx.query()
    _choice(status, ('confirmed', 'suggested', 'rejected'), 'status')
    _choice(from_layer or None, EDGE_LAYERS, 'from')
    _choice(to_layer or None, EDGE_LAYERS, 'to')
    limit = integer(limit, 'limit', 0, EDGE_LIST, EDGE_LIST)
    offset = integer(offset, 'offset', 0, 10 ** 9, 0)
    edges = sorted(query.get_edges(status=status or None), key=lambda e: e['id'])
    pairs = [_edge_layers(query, edge) for edge in edges]
    counts = {}
    for pair in pairs:
        counts[pair] = counts.get(pair, 0) + 1
    groups = [{'from': a, 'to': b, 'count': n} for (a, b), n in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]
    wanted = [edge for edge, (a, b) in zip(edges, pairs)
              if (not from_layer or a == from_layer) and (not to_layer or b == to_layer)]
    shown = [{key: edge.get(key) for key in ('id', 'from', 'to', 'type', 'status', 'revision', 'reason', 'origin')}
             for edge in wanted[offset:offset + limit]]
    ids = {edge['from'] for edge in shown} | {edge['to'] for edge in shown}
    return {'result': {'edges': shown, 'total': len(wanted)},
            'gui': {'nodes': _labels(query, ids), 'groups': groups, 'snapshotHash': ctx.cache.snapshot_hash,
                    'cli': ctx.cli('edges', *(['--status', status] if status else []))}}


def search_payload(ctx, text, limit=None, kind=None, layer=None, offset=None):
    """GET /api/search: the GUI's unified search (gui_search) over Nodes, registered files and document sections.

    Without `kind` every group answers with its top rows; with it that group alone, paged by `limit` and `offset`.
    `layer` keeps Nodes of that layer and the files and sections tied to one. The result is the GUI's own
    (substring terms, all-term rows first, one snippet per row), not `inspan search`, so there is no `gui.cli`.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError('q must not be blank')
    kind = _choice(kind or None, gui_search.KINDS, 'kind')
    layer = _choice(layer or None, LAYERS, 'layer')
    limit = integer(limit, 'limit', 1, SEARCH_LIMIT, gui_search.PAGE)
    offset = integer(offset, 'offset', 0, 10 ** 9, 0)
    started = time.perf_counter()
    cache = ctx.cache.current()
    index = getattr(ctx, 'search_index', None)
    if index is None:
        index = ctx.search_index = gui_search.SearchIndex()
    tables, errors = index.tables(ctx, cache, (kind,) if kind else gui_search.KINDS)
    result = gui_search.search(tables, errors, text, kind, layer, limit, offset)
    return {'result': result,
            'gui': {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cached': not index.built,
                    'elapsedMs': round((time.perf_counter() - started) * 1000, 1)}}


def _labels(query, ids):
    return {nid: _compact(query.nodes[nid]) for nid in sorted(ids) if nid in query.nodes}


BRIEF_LIMIT = 160  # characters of one neighbour's brief on the links tab
_SENTENCE = re.compile(r'.*?(?:[.!?](?=\s|$)|[。！？])')


def brief(node, limit=BRIEF_LIMIT):
    """One line on what a Node is: its summary, else the first sentence of content.description, cut to `limit`.

    Same rules as brief() in gui/static/detail.mjs (which keeps a summary whole in the header). '' when neither exists.
    """
    summary = node.get('summary')
    text = ' '.join(summary.split()) if isinstance(summary, str) else ''
    if not text:
        content = node.get('content')
        description = content.get('description') if isinstance(content, dict) else None
        flat = ' '.join(description.split()) if isinstance(description, str) else ''
        found = _SENTENCE.match(flat)
        text = found.group(0) if found else flat
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _incomplete(query, node_ids):
    """(ModelQuery.incomplete of a traversal over `node_ids`, the records it names, their readable end Nodes).

    The records are what a tab shows beside "this list is incomplete": `nodes` are the broken Node
    entries' readable hints, `edges` the detached Edges (`state: detached`, with why) and the broken
    Edge records (`state: broken`, with their file). (None, None, set()) when nothing was left out.
    """
    found = query.incomplete(node_ids)
    if not found:
        return None, None, set()
    entries = {(e['entity'], e['id']): e for e in query.broken}
    nodes = [{'id': nid, **{key: entries[('node', nid)]['hint'][key] for key in ('key', 'title', 'layer')
                            if ('node', nid) in entries and key in entries[('node', nid)]['hint']}}
             for nid in found['brokenNodeIds']]
    edges = [{**{key: query.detached[eid]['edge'][key] for key in ('id', 'from', 'to', 'type', 'status')},
              'state': 'detached', 'reason': query.detached[eid]['reason']} for eid in found['detachedEdgeIds']]
    for eid in found['brokenEdgeIds']:
        entry = entries[('edge', eid)]
        edges.append({'id': eid, **{key: entry['hint'][key] for key in ('from', 'to', 'type', 'status') if key in entry['hint']},
                      'state': 'broken', 'path': entry['path']})
    ends = {edge[side] for edge in edges for side in ('from', 'to') if isinstance(edge.get(side), str)}
    return found, {'nodes': nodes, 'edges': edges}, ends


def _broken_detail(ctx, cache, entry):
    """One broken record: its entry, capped file text, the parsed document when it is JSON, and what points at it."""
    raw = cache.raw[entry['path']]
    text = raw.decode('utf-8', errors='replace')
    try:
        parsed = decode_json(raw)
    except (ValueError, UnicodeError):
        parsed = None
    query = cache.query
    result = {'broken': entry, 'raw': text[:RAW_LIMIT], 'rawTruncated': len(text) > RAW_LIMIT, 'parsed': parsed}
    target = entry['id']
    # Repair commands first: this record's own, then the one for every broken record, then --check.
    repair = repair_commands(ctx, cache, always=True)
    own = repair['byPath'].get(entry['path'], {})
    cli = {own['name']: own['command']} if 'command' in own else {}
    if 'rewrite' in own:
        cli['rewrite'] = own['rewrite']
    if repair['all'] and (repair['targets'] or 0) > 1:
        cli['all'] = repair['all']
    cli.update(check=repair['check'], validate=ctx.cli('validate'),
               history=ctx.cli('log', '--entity', entry['entity'], '--target', target))
    if entry['entity'] == 'node':
        # Edges to a broken Node are detached: shown here with their reason, never traversed.
        result['edges'] = [{**d['edge'], 'detachedReason': d['reason']} for d in query.detached.values()
                           if target in (d['edge']['from'], d['edge']['to'])]
        result['references'] = query.reference_slots(target)
        cli['history'] = ctx.cli('log', '--node', target)
    # A broken Edge is named by its ends when they can be read (it has no title of its own).
    ends = {entry['hint'][side] for side in ('from', 'to')
            if entry['entity'] == 'edge' and isinstance(entry['hint'].get(side), str)}
    return {'result': result, 'gui': {'neighbors': _labels(query, {r['targetId'] for r in result.get('references', [])
                                                                  if r['entity'] == 'node'} | ends |
                                                          {e[side] for e in result.get('edges', []) for side in ('from', 'to')}),
                                      'snapshotHash': cache.snapshot_hash, 'cli': cli,
                                      'repair': {'state': repair['states'].get(entry['path']),
                                                 'reason': own.get('reason'), 'targets': repair['targets'],
                                                 **({'droppedEdits': own['droppedEdits']} if 'droppedEdits' in own
                                                    else {})}}}


def broken_payload(ctx, path):
    """GET /api/broken?path=model/<kind>s/<file>.json: one broken record by its file (Edges, Views, Artifacts and trash have no ID route).

    Only paths in the model folders and trash/nodes; the bytes come from the cached snapshot, no file is opened here.
    """
    if not isinstance(path, str) or not BROKEN_PATH.fullmatch(path):
        raise ValueError('path must be a model record file: model/{nodes,edges,views,artifacts}/<name>.json or '
                         'trash/nodes/<name>.json')
    safe_path(ctx.store, path)
    cache = ctx.cache.current()
    entry = next((e for e in cache.checked.broken if e['path'] == path), None)
    if entry is None:
        raise NotFoundError(f'no broken record at {path}')
    return _broken_detail(ctx, cache, entry)


DETAIL_ROWS = 200  # rows of each list the detail answer carries, and the most one page of its list route gives
DETAIL_LISTS = ('edges', 'impact', 'references', 'views', 'artifacts', 'suggestedNeighbors')
EDGE_RANK = {'confirmed': 0, 'suggested': 1}  # rejected and any other status after these


def _detail_edges(query, node_id):
    """The Node's Edges in the Connections tab's row order (gui_focus node_rows): confirmed, suggested, then the
    rest (rejected); then the neighbour's key and ID, the Edge type and ID. The first page is the confirmed links."""
    def order(edge):
        other = edge['to'] if edge['from'] == node_id else edge['from']
        return (EDGE_RANK.get(edge['status'], 2), query.nodes.get(other, {}).get('key', ''), other, edge['type'], edge['id'])
    return sorted(query.get_edges(node_id, 'both'), key=order)


def _suggested_neighbors(query, node_id, edges):
    """Neighbours joined to the Node by suggested Edges only, as compact labels in ID order."""
    status = {}
    for edge in edges:
        status.setdefault(edge['to'] if edge['from'] == node_id else edge['from'], set()).add(edge['status'])
    return [{**_compact(query.nodes[nid]), 'note': 'suggested only: not used for impact'}
            for nid in sorted(nid for nid, found in status.items() if found == {'suggested'})]


def _own_bindings(query, node_id):
    """The files bound to the Node, each with this Node's bindings only (the panel draws no other; a file shared by
    many Nodes would otherwise carry them all and the row cap would not bound the answer)."""
    return [{**item, 'bindings': [binding for binding in item['bindings'] if binding['nodeId'] == node_id]}
            for item in query.get_artifacts(node_id)]


def _detail_list(query, node_id, kind, changed_paths=None):
    """The whole list `kind` of the detail answer, in the order its pages are cut from."""
    if kind == 'edges':
        return _detail_edges(query, node_id)
    if kind == 'impact':
        return query.impact(node_id, changed_paths)
    if kind == 'references':
        return query.get_node_references(node_id)['references']
    if kind == 'views':
        return query.get_views(node_id)
    if kind == 'artifacts':
        return _own_bindings(query, node_id)
    return _suggested_neighbors(query, node_id, _detail_edges(query, node_id))


def _row_nodes(node_id, kind, rows):
    """The Nodes a page of rows names and the tab labels: the other end of an Edge, an impact candidate."""
    if kind == 'edges':
        return {edge['to'] if edge['from'] == node_id else edge['from'] for edge in rows}
    if kind == 'impact':
        return {item['nodeId'] for item in rows}
    return set()


def _summaries(query, ids):
    """gui.neighborSummaries: the brief of each readable Node in `ids` that has one."""
    return {nid: text for nid in sorted(ids) if nid in query.nodes for text in [brief(query.nodes[nid])] if text}


def _list_facts(node_id, kind, rows, shown):
    """gui.lists[kind]: {total, shown} and what a tab counts over the whole list (the rows on screen are a part of it).

    edges: `in`/`out` {total, types: {type: n}} (a self-loop is on both sides, as the links tab shows it);
    references: `byEntity` {edge, view, artifact}; artifacts: `bindings`, this Node's bindings over every file.
    """
    facts = {'total': len(rows), 'shown': shown}
    if kind == 'edges':
        for side, end in (('in', 'to'), ('out', 'from')):
            types = {}
            for edge in rows:
                if edge[end] == node_id:
                    types[edge['type']] = types.get(edge['type'], 0) + 1
            facts[side] = {'total': sum(types.values()), 'types': dict(sorted(types.items()))}
    elif kind == 'references':
        facts['byEntity'] = {entity: sum(1 for row in rows if row['entity'] == entity) for entity in ('edge', 'view', 'artifact')}
    elif kind == 'artifacts':
        facts['bindings'] = sum(1 for item in rows for binding in item['bindings'] if binding['nodeId'] == node_id)
    return facts


def _list_cli(ctx, node_id, kind, changed_paths=None):
    """The CLI command that prints the whole list `kind`. For suggestedNeighbors it prints every suggested Edge of
    the Node: a superset of that list, since a neighbour with a confirmed Edge too is there as well."""
    if kind == 'impact':
        return ctx.cli('impact', node_id, *(arg for path in changed_paths or [] for arg in ('--changed-path', path)))
    if kind == 'references':
        return ctx.cli('references', node_id)
    if kind == 'suggestedNeighbors':
        return ctx.cli('edges', '--node', node_id, '--status', 'suggested')
    return ctx.cli(kind, '--node', node_id)


def node_detail(ctx, node_id):
    """A readable Node's detail; a broken Node's broken view (200, `result.broken`); unknown IDs stay NotFound.

    Each list (DETAIL_LISTS) carries its first DETAIL_ROWS rows; gui.lists has every list's total, and
    GET /api/nodes/{id}/list (node_list) gives the rest page by page. gui.neighbors and gui.neighborSummaries
    name the Nodes of the rows carried (and the ends of what the impact traversal could not follow).
    """
    cache = ctx.cache.current()
    query = cache.query
    if node_id not in query.nodes and query.partition.find('node', node_id):
        return _broken_detail(ctx, cache, query.partition.find('node', node_id))
    node = query.get_node(node_id)
    references = query.get_node_references(node_id)
    edges = _detail_edges(query, node_id)
    full = {'edges': edges, 'impact': query.impact(node_id), 'references': references['references'],
            'views': query.get_views(node_id), 'artifacts': _own_bindings(query, node_id),
            'suggestedNeighbors': _suggested_neighbors(query, node_id, edges)}
    shown = {kind: rows[:DETAIL_ROWS] for kind, rows in full.items()}
    schema = query.get_content_schemas(node_id)
    # What the impact list and the link tables could not follow (as /api/nodes/{id}/impact and `inspan impact` report):
    # of the whole impact list, not of the rows carried.
    incomplete, records, ends = _incomplete(query, [node_id, *(i['nodeId'] for i in full['impact'])])
    return {
        'result': {'node': {**node, 'hash': document_hash(node)}, 'edges': shown['edges'],
                   'references': {**references, 'references': shown['references']}, 'views': shown['views'],
                   'artifacts': shown['artifacts'], 'impact': shown['impact'], 'contentSchema': schema['node']},
        'gui': {'standing': standing(node), 'openInferred': [item['id'] for item in open_inferred(node)],
                'neighbors': _labels(query, _row_nodes(node_id, 'edges', shown['edges']) |
                                     _row_nodes(node_id, 'impact', shown['impact']) | ends),
                # The links tab unfolds a neighbour to this line; the impact list's Nodes get none (it can be long).
                'neighborSummaries': _summaries(query, _row_nodes(node_id, 'edges', shown['edges'])),
                'suggestedNeighbors': shown['suggestedNeighbors'],
                'lists': {kind: _list_facts(node_id, kind, rows, len(shown[kind])) for kind, rows in full.items()},
                **({'incomplete': incomplete, 'incompleteRecords': records} if incomplete else {}),
                'snapshotHash': ctx.cache.snapshot_hash,
                'verification': _verification(ctx, cache, node_id),
                'designLag': _design_lag(ctx, cache, node_id),
                'cli': {'node': ctx.cli('get', node_id), 'edges': ctx.cli('edges', '--node', node_id),
                        'references': ctx.cli('references', node_id), 'views': ctx.cli('views', '--node', node_id),
                        'artifacts': ctx.cli('artifacts', '--node', node_id), 'impact': ctx.cli('impact', node_id),
                        'contentSchema': ctx.cli('content-schemas', '--node', node_id)}},
    }


def node_list(ctx, node_id, kind, offset=None, limit=None, changed_paths=None):
    """GET /api/nodes/{id}/list?kind=&offset=&limit=[&changedPath=]: one page of one list of the detail answer.

    `kind` is one of DETAIL_LISTS, `limit` 1..DETAIL_ROWS (default DETAIL_ROWS); `changedPath` only with
    kind=impact (the narrowed list of /api/nodes/{id}/impact). The rows are cut from the same whole list in the
    same order as the detail answer's, so the pages one after another give that list once. The arguments are
    checked before the Node is looked up. A broken Node answers its broken view, as the detail route does.
    """
    if kind not in DETAIL_LISTS:
        raise ValueError(f'kind must be one of: {", ".join(DETAIL_LISTS)}')
    offset = integer(offset, 'offset', 0, 10 ** 9, 0)
    limit = integer(limit, 'limit', 1, DETAIL_ROWS, DETAIL_ROWS)
    if changed_paths and kind != 'impact':
        raise ValueError('changedPath is taken with kind=impact only')
    paths = pointers(changed_paths)
    cache = ctx.cache.current()
    query = cache.query
    if node_id not in query.nodes and query.partition.find('node', node_id):
        return _broken_detail(ctx, cache, query.partition.find('node', node_id))
    query.get_node(node_id)
    rows = _detail_list(query, node_id, kind, paths)
    page = rows[offset:offset + limit]
    ids = _row_nodes(node_id, kind, page)
    gui = {'neighbors': _labels(query, ids), 'snapshotHash': cache.snapshot_hash, 'cli': _list_cli(ctx, node_id, kind, paths)}
    if kind == 'edges':
        gui['neighborSummaries'] = _summaries(query, ids)
    return {'result': {'kind': kind, 'total': len(rows), 'offset': offset, 'limit': limit, 'rows': page}, 'gui': gui}


def _verification(ctx, cache, node_id):
    """The detail head's two badges: implementation_check.node_verification of the cached model, read under one
    read gate. An invalid model has no trustworthy baselines (observations compare against it): both parts are
    `unavailable` with INVALID_MODEL, as the code tab shows it."""
    if cache.checked.errors:
        error = {'code': 'INVALID_MODEL', 'message': 'the model does not validate: inspan validate'}
        return {'content': {'state': 'unavailable', 'error': error},
                'implementation': {'state': 'unavailable', 'error': error}, 'authority': 'reported_only'}
    with project_access(ctx.store, mode='read') as root:
        return node_verification(root, cache.query, node_id)


LAG_BUDGET_MS = 1000  # the detail head's design-lag check; past it the badge is left out


def _design_lag(ctx, cache, node_id):
    """The detail head's lag badge: {status[, reason], terms} of design_lag.vanished for this Node, read under one read
    gate with the cached history. An invalid model, or a check that fails, has no badge (status unavailable)."""
    if cache.checked.errors:
        return {'status': 'unavailable', 'terms': []}
    try:
        with _history(ctx) as history, project_access(ctx.store, mode='read') as root:
            found = vanished(root, cache.query, nodes=[node_id], history=history, budget_ms=LAG_BUDGET_MS)
            from ..core.migration import effective, split_lag
            from ..core.model_store import safe_path
            config = {'config.json': safe_path(root, 'config.json').read_bytes()}  # all `effective` reads
            found['items'], _ = split_lag(found['items'], cache.query, effective(root, config))
            if standing(cache.query.nodes.get(node_id, {})) == 'estimate':
                found['items'] = []
    except Exception:  # noqa: BLE001 - a badge; the detail stands without it
        return {'status': 'unavailable', 'terms': []}
    terms = [term['term'] for item in found['items'] for term in item['terms']]
    return {'status': found['status'], **({'reason': found['reason']} if found.get('reason') else {}), 'terms': terms}


def impact_payload(ctx, node_id, changed_paths=None):
    """The impact list narrowed by `changedPath`: its first DETAIL_ROWS rows, the rest through
    GET /api/nodes/{id}/list?kind=impact with the same changedPath (gui.lists.impact counts them all)."""
    query = ctx.query()
    paths = pointers(changed_paths)
    found = query.impact(node_id, paths)
    shown = found[:DETAIL_ROWS]
    incomplete, records, ends = _incomplete(query, [node_id, *(i['nodeId'] for i in found)])
    return {'result': shown, 'gui': {'neighbors': _labels(query, {i['nodeId'] for i in shown} | ends),
                                     'cli': _list_cli(ctx, node_id, 'impact', paths),
                                     'lists': {'impact': {'total': len(found), 'shown': len(shown)}},
                                     'snapshotHash': ctx.cache.snapshot_hash,
                                     **({'incomplete': incomplete, 'incompleteRecords': records} if incomplete else {})}}


def related_payload(ctx, node_id, depth=None, code=False):
    query = ctx.query()
    depth = integer(depth, 'depth', 0, 6, 1)
    related = query.related(node_id, depth)
    nodes = [_compact(n) for n in related['nodes']]
    edges = [_edge(e) for e in related['edges']]
    layout_ = canvas_layout(nodes, edges, list(query.artifacts.values()) if code else None)
    return {'result': related, 'gui': {'nodes': nodes, 'edges': edges, 'layout': layout_,
                                       'cli': ctx.cli('related', node_id, '--depth', depth)}}


def _needs_valid_model(function, *args):
    """(value, None), or (None, error) when this Core read refuses an invalid model (INVALID_MODEL).

    Code targets, drift and observations compare against design baselines that a broken record
    would falsify, so Core refuses them; the GUI shows that as `gui.unavailable` with a 200.
    """
    try:
        return function(*args), None
    except ApplyError as exc:
        if exc.code != 'INVALID_MODEL':
            raise
        return None, exc.as_dict()


def code_targets_payload(ctx, node_id, changed_paths=None):
    paths = pointers(changed_paths)
    targets, unavailable = _needs_valid_model(code_targets, ctx.store, node_id, paths)
    runs = list_test_runs(ctx.store, node_id=node_id) if unavailable is None else None
    extra = [arg for path in paths or [] for arg in ('--changed-path', path)]
    return {'result': {'codeTargets': targets, 'testRuns': runs},
            'gui': {'cli': {'codeTargets': ctx.cli('code-targets', node_id, *extra),
                            'testRuns': ctx.cli('test-run', 'show', '--node', node_id),
                            **({'validate': ctx.cli('validate')} if unavailable else {})},
                    **({'unavailable': unavailable} if unavailable else {})}}


@contextmanager
def _history(ctx):
    """The cached HistoryQuery of the current history state, inside one read gate.

    HistoryQuery re-enters the gate for every journal it reads later; inside an enclosing access those
    are nested (model_store.project_access), so the recovery barrier is checked once per request
    instead of once per ChangeSet.
    """
    digest = ctx.cache.current().snapshot_hash
    with project_access(ctx.store, mode='read'):
        yield ctx.history.current(digest)


HISTORY_LIMIT = 100  # `inspan log --limit` takes 1..100: the most ChangeSets one command prints


def history_list(ctx, node=None, entity=None, target=None, limit=None, offset=None):
    """One page of `inspan log`, with `gui.cli` (the command of this page) and `gui.shown`.

    The history card appends pages: once this page is on it, the card lists every ChangeSet from the newest
    to the end of this page. `gui.shown` is the one command that prints those rows, `{cli, rows}`; `rows` is
    capped at HISTORY_LIMIT, so a longer card can say that its command prints the first `rows`. An empty page
    has no `shown`.
    """
    limit = integer(limit, 'limit', 1, HISTORY_LIMIT, 20)
    offset = integer(offset, 'offset', 0, 10 ** 9, 0)
    filters = {'node_id': node or None, 'entity': entity or None, 'target_id': target or None}
    with _history(ctx) as history:
        page = history.list_changes(**filters, limit=limit, offset=offset)
        key = tuple(filters.values())
        if key not in ctx.history.counts:  # every page of one filter shares its totals
            ctx.history.counts[key] = history_counts(history, filters, page['total'])
        counts = dict(ctx.history.counts[key])
    args = [a for name, value in (('--node', node), ('--entity', entity), ('--target', target)) if value
            for a in (name, value)]
    gui = {'cli': ctx.cli('log', *args, '--limit', limit, '--offset', offset), 'counts': counts}
    if page['items']:
        rows = min(offset + len(page['items']), HISTORY_LIMIT)
        gui['shown'] = {'cli': ctx.cli('log', *args, '--limit', rows, '--offset', 0), 'rows': rows}
    return {'result': page, 'gui': gui}


def history_counts(history, filters, total):
    """Approved, rejected and committed ChangeSets over every page (the harness band shows totals, never one page)."""
    counts = {'total': total, 'approved': 0, 'rejected': 0, 'committed': 0}
    for offset in range(0, total, 100):
        for item in history.list_changes(**filters, limit=100, offset=offset, summary=True)['items']:
            status = (item.get('approval') or {}).get('status')
            if status in ('approved', 'rejected'):
                counts[status] += 1
            counts['committed'] += item['executionStatus'] == 'committed'
    return counts


def history_trace(ctx, change_set_id):
    with _history(ctx) as history:
        result = history.trace(change_set_id)
    return {'result': result, 'gui': {'cli': ctx.cli('trace', change_set_id)}}


def history_diff(ctx, change_set_id, entity=None, target=None):
    with _history(ctx) as history:
        result = history.diff(change_set_id, entity=entity or None, target_id=target or None)
    args = [a for name, value in (('--entity', entity), ('--target', target)) if value for a in (name, value)]
    return {'result': result, 'gui': {'cli': ctx.cli('diff', change_set_id, *args)}}


def quality_payload(ctx, node=None):
    args = ['--node', node] if node else []
    report = inspect_quality(ctx.store, node or None)
    gui = {'cli': ctx.cli('quality', *args)}
    if report['status'] == 'not_checked':
        # `inspan validate` lists the errors; `inspan repair --check` only helps with broken records.
        gui.update(validate=ctx.cli('validate'), repairCheck=ctx.cli('repair', '--check'))
    return {'result': report, 'gui': gui}


def _view_references(query, view):
    """[{nodeId, state: broken|missing}] for the View's references that are not readable Nodes."""
    ids = dict.fromkeys(nid for section in view['sections'] for nid in section['nodeIds'])
    return [{'nodeId': nid, 'state': query.reference(nid)} for nid in ids if nid not in query.nodes]


def views_payload(ctx):
    query = ctx.query()
    refs = {view['id']: found for view in query.views.values() if (found := _view_references(query, view))}
    return {'result': query.get_views(), 'gui': {'cli': ctx.cli('views'), **({'brokenReferences': refs} if refs else {})}}


def view_payload(ctx, view_id):
    query = ctx.query()
    view = query.get_view(view_id)
    ids = {nid for section in view['sections'] for nid in section['nodeIds']}
    refs = _view_references(query, view)
    return {'result': view, 'gui': {'neighbors': _labels(query, ids), 'cli': ctx.cli('view', view_id),
                                    **({'brokenReferences': refs} if refs else {})}}


def artifacts_payload(ctx):
    return {'result': ctx.query().get_artifacts(), 'gui': {'cli': ctx.cli('artifacts')}}


def artifact_payload(ctx, artifact_id):
    status, unavailable = _needs_valid_model(get_artifact_status, ctx.store, artifact_id)
    return {'result': status, 'gui': {'cli': ctx.cli('artifact-observation', 'show', artifact_id),
                                      **({'unavailable': unavailable} if unavailable else {})}}


def drift_payload(ctx):
    report, unavailable = _needs_valid_model(drift_report, ctx.store)
    return {'result': report, 'gui': {'cli': ctx.cli('drift'), **({'unavailable': unavailable} if unavailable else {})}}


WORK_ROWS = 10  # rows of each group /api/open-items answers without `who` (a card's rows: CARD_ROWS of the Overview)
WORK_PAGE = 50  # rows of the one group it answers with `who`, a page from `offset`
WORK_DROPPED = ('next', 'record', 'owner')  # item fields a row of a group does not carry: its `command` is the one it shows
WORK_BYTES = 16384  # bytes the body of GET /api/open-items has at most: rows past it are left to the next page
QUESTION_ROW_CHARS = 300  # characters of a ledger question's text its row carries (`inspan bulk map` reads it whole)


def work_row(category, item):
    """One row of a group of /api/open-items: the item's own fields, its `category` and, for a human, the one
    command the row copies (an impact review's one-line `record` when it has one, else `next`). An AI's row carries
    no command: the page hands the AI a request that names the item, and the AI reads `inspan open-items` itself."""
    if category == 'decisions':
        # A bounded preview, with a command for the complete audit record. Reading is optional; the card does not
        # present a read receipt (which acknowledges everything through this item) as the next task.
        row = {'category': category, **{key: item[key] for key in (
            'decisionId', 'kind', 'decidedBy', 'decidedAt', 'state', 'notificationPriority', 'important',
            'irreversible', 'changeSetId', 'nodeId') if key in item}}
        previews = {'decision': item.get('decision'), 'reason': item.get('reason')}
        changes = item.get('importantChanges') or []
        if changes:
            previews['importantChanges'] = '; '.join(
                f"{change.get('key') or change.get('nodeId')} {change.get('path')}: "
                f"{json.dumps(change.get('value'), ensure_ascii=False)} → "
                f"{json.dumps(change.get('newValue'), ensure_ascii=False)}" for change in changes[:3])
            if len(changes) > 3:
                previews['importantChanges'] += f'; +{len(changes) - 3} …'
        evidence = item.get('evidence') or []
        if evidence:
            previews['evidence'] = '; '.join(f"{entry['reference']}: {entry.get('description', '')}" for entry in evidence[:3])
            if len(evidence) > 3:
                previews['evidence'] += f'; +{len(evidence) - 3} …'
        for key, limit in (('decision', 160), ('reason', 300), ('importantChanges', 600), ('evidence', 300)):
            if previews.get(key):
                value = previews[key]
                row[key + 'Preview'] = value if len(value) <= limit else value[:limit - 1] + '…'
        row['command'] = item.get('details') or 'inspan decisions --format text'
        return row
    row = {'category': category, **{key: value for key, value in item.items() if key not in WORK_DROPPED}}
    if category == 'questions' and len(row['text']) > QUESTION_ROW_CHARS:  # a recorded question may be 20,000 characters
        row['text'] = row['text'][:QUESTION_ROW_CHARS - 1] + '…'
    if item['owner'] == 'human':
        row['command'] = item.get('record') or item['next']
    return row


def ledger_questions_of(ctx):
    """The `questions` the server hands `open_items` (`ledger_sources.ledger_questions` of the CLI, from the server's
    ledger): the rows of its cached source map (`questions_from_map`: the rows `open_questions` makes) of `ctx.bulk`,
    the ledger given with --ledger or the one the server follows. None without one (the category is `off`), unless the
    last look for a ledger (`ctx.ledger_seen`, gui_source.found_ledger) chose none for a reason (a fork, no index, too
    many files): then that reason (`not_checked`). A ledger that cannot be read is LEDGER_UNREADABLE."""
    bulk = getattr(ctx, 'bulk', None)
    if bulk is None:
        seen = getattr(ctx, 'ledger_seen', None)
        found = seen[1] if seen else None
        return ledger_find.not_chosen(found) if found and found.get('status') in ledger_find.NOT_CHOSEN else None
    from . import overview as gui_overview  # it imports this module
    try:
        ledger_path, index_path, ledger, index, raw = gui_overview._bulk_documents(bulk)
        cache = getattr(ctx, 'bulk_cache', None)  # the server's BulkCache; a bare context has none
        data = (cache.get(ctx, ledger, index, raw)[0] if cache is not None
                else ledger_sources.source_map(ledger, index, project=ctx.store))
        rows = ledger_sources.questions_from_map(data)
    except (StoreBusyError, RecoveryRequiredError):
        raise
    except (ValueError, OSError, KeyError, TypeError) as exc:
        return {'status': 'unreadable', 'reason': ledger_find.NOT_CHOSEN['unreadable'], 'ledger': str(bulk[0]),
                'index': str(bulk[1]), 'message': f'{bulk[0]}: {exc}'}
    return {'status': 'given', 'ledger': str(ledger_path), 'index': str(index_path), 'revision': ledger.get('revision'),
            'rows': rows}


def _work_group(ctx, report, who, start, size, category, options):
    """One group of /api/open-items: {total, offset, rows, byCategory, folded, listed[, category]}. Without `category`
    a FOLDABLE category with more than FOLD_AT items of this owner is one `folded` entry {category, total, by, details,
    next} and its items are not among `rows` (`listed` counts the rows the pages go through); with it, the rows of that
    category alone."""
    found = open_items_module.work(report, who)
    if category != 'decisions':
        found = [entry for entry in found if entry[0] != 'decisions']
    by_category = {}
    for name, _ in found:
        by_category[name] = by_category.get(name, 0) + 1
    group = {'total': len(found), 'offset': start, 'byCategory': by_category}
    if category is not None:
        rows = [entry for entry in found if entry[0] == category]
        return {**group, 'category': category, 'listed': len(rows), 'folded': [],
                'rows': [work_row(*entry) for entry in rows[start:start + size]]}
    folded = [name for name in open_items_module.FOLDABLE if by_category.get(name, 0) > open_items_module.FOLD_AT]
    rows = [entry for entry in found if entry[0] not in folded]
    return {**group, 'listed': len(rows), 'rows': [work_row(*entry) for entry in rows[start:start + size]],
            'folded': [{'category': name, 'total': by_category[name],
                        'by': open_items_module.fold_by(name, [item for kind, item in found if kind == name]),
                        'details': ctx.cli('open-items', '--category', name, '--details', '--owner', who,
                                           *(options if name == 'questions' else ())),
                        'next': list(report['categories'][name].get('next', ()))} for name in folded]}


def open_items_payload(ctx, who=None, offset=None, category=None):
    """GET /api/open-items[?who=human|ai[&category=NAME]&offset=N]: `inspan open-items --format json --project <app>`,
    read-only, in the two groups of `open_items.owner`, with the questions of the server's ledger (ledger_questions_of).
    `result` is the report with each category's status, reason and scope but without its items, plus `work`: per group
    `_work_group` (its total, its count per category, the categories that fold and the rows of the others, in the
    report's order, excluding decision notifications), WORK_ROWS of each group, or with `who` WORK_PAGE rows of that group alone from `offset` (with
    `category` too, of that category alone). An invalid model is `gui.unavailable`. The history index is the server's
    (HistoryCache), so only the reviews and journals of ChangeSets with impact candidates are read again.
    `notificationItems` previews WORK_ROWS attention records separately; `who=human&category=decisions` reads all
    notifications by page. Read receipts never count as work and no read acknowledges a record."""
    _choice(who, open_items_module.OWNERS, 'who')
    _choice(category, open_items_module.CATEGORIES, 'category')
    start = integer(offset, 'offset', 0, 10 ** 9, 0) if who else 0
    if offset not in (None, '') and not who:
        raise ValueError('offset needs who')
    if category and not who:
        raise ValueError('category needs who')
    questions = ledger_questions_of(ctx)
    options = ('--ledger', questions['ledger'], '--index', questions['index']) if questions and questions.get('rows') is not None else ()
    with _history(ctx) as history:
        report, unavailable = _needs_valid_model(partial(open_items, project_arg=str(ctx.app), history=history,
                                                         questions=questions), ctx.store)
    if report is not None:
        size = WORK_PAGE if who else WORK_ROWS
        groups = {name: _work_group(ctx, report, name, start, size, category or None, options)
                  for name in ((who,) if who else open_items_module.OWNERS)}
        attention = open_items_module.attention_notifications(report['categories']['decisions'].get('items', ()))
        notifications = {'total': len(attention), 'listed': len(attention), 'offset': 0,
                         'rows': [work_row('decisions', item) for item in attention[:WORK_ROWS]] if not who else []}
        report = {**report, 'categories': {name: {key: value for key, value in category.items() if key not in ('items', 'next')}
                                           for name, category in report['categories'].items()},
                  'work': groups, 'notificationItems': notifications}
    answer = {'result': report, 'gui': {'cli': ctx.cli('open-items'), 'failOnAny': ctx.cli('open-items', '--fail-on', 'any'),
                                        **({'unavailable': unavailable} if unavailable else {})}}
    if report is not None:
        _fit_work(answer, {**report['work'], 'notifications': report['notificationItems']})
    return answer


def _fit_work(answer, groups):
    """Holds the answer to WORK_BYTES: the last row of the longest group goes until it fits (each group keeps one row,
    so a page always moves on). `total` stays: "All N ›" and the next page carry the rows left out."""
    while len(json_body(answer)) > WORK_BYTES:
        longest = max(groups.values(), key=lambda group: len(group['rows']))
        if len(longest['rows']) <= 1:
            return
        longest['rows'].pop()
