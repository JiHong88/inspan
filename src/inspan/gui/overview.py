"""The overview screen: Core figures from design_overview, cached per snapshot.

The cache key is the snapshotHash, the record folders with their per-Artifact or
per-ChangeSet subfolders (observations, test runs, Git links), and the options. Entries
also expire after MAX_AGE because drift and observation states read application files
the key cannot see.

One entry holds three things: the figures of `collect` (`get`: the design-status report's sourceHash
input, byte for byte), those figures with the GUI's binding fields (`display`: what the lists of kind
`ids` are made from, gui_find.overview_items) and the answer of GET /api/overview (`page`): the figures
cut to what the Overview tab draws (`overview_view`). Every card of that tab draws CARD_ROWS rows at
most, so the answer carries no more of any list; what a card counts beside its rows is a number made by
the function its list is made with.

GET /api/bulk (the Overview's ledger cards) answers the ledger's status beside the first CARD_ROWS rows and
the totals of the lists `documents` and `questions`, made by gui_find.find_list: the function those lists
are made with. The source map itself is not sent; Home, the search and `/api/bulk/nodes` read it here
(`BulkCache.get`). A ledger or index that cannot be read is not an error answer there: `bulk_answer` gives
result null and `gui.unavailable` (`ledger_unreadable`, the lists' shape) with the CLI's error.
"""
import hashlib
import time

from pathlib import Path

from ..report.design_overview import collect, options
from ..core.bulk_input import BulkInputError, checked_index, section_text, whole_file_ids, with_root
from ..cli.check import SUGGESTED
from ..cli.main import UNMAPPED, error_envelope
from ..core.query import LAYERS, read_input
from ..code.implementation_check import EXPECTED, binding_counts
from ..intake.ledger import checked_ledger, ledger_status, recorded_store, source_map
from ..intake.source_report import render_source_map
from . import api as gui_api
from .api import MAX_AGE, records_signature, repair_commands
from ..core.model_store import RecoveryRequiredError, StoreBusyError, decode_json, project_access, read_snapshot, snapshot_hash
from ..core.query import ModelQuery
from ..core.validate import check_snapshot
from ..intake import ledger as ledger_module

LIMIT = 4  # cached option sets
CARD_ROWS = 10  # rows one card of the Overview tab draws at most (CARD_ROWS of overview.mjs)
ERRORS_SHOWN = 5  # structural errors the checks card names; checks.validationErrors counts every one
FEATURE_LAYER = 'L6'
UPSTREAM_LAYERS = tuple(layer for layer in LAYERS if layer != FEATURE_LAYER)  # the layers a feature rests on


class OverviewCache:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.entries = {}

    def get(self, ctx, opts, with_open_items=False):
        """(design_overview.collect figures, cached). Saved-report currency hashes exactly the figures of the report,
        `with_open_items` (an entry of its own: the Overview never reads open items)."""
        data, _, _, cached = self._entry(ctx, opts, with_open_items)
        return data, cached

    def display(self, ctx, opts):
        """(the figures plus the GUI-only binding fields of `binding_display`, cached): what the lists of kind `ids` are made from."""
        _, shown, _, cached = self._entry(ctx, opts)
        return shown, cached

    def page(self, ctx, opts):
        """(the result of GET /api/overview: `overview_view` of the displayed figures, cached)."""
        _, _, view, cached = self._entry(ctx, opts)
        return view, cached

    def _entry(self, ctx, opts, with_open_items=False):
        key = (ctx.cache.current().snapshot_hash, records_signature(ctx.store), tuple(sorted(opts.items())), with_open_items)
        hit = self.entries.get(key)
        if hit and self.clock() - hit[0] < MAX_AGE:
            return (*hit[1:], True)
        started = self.clock()
        with project_access(ctx.store, mode='read') as root:
            snapshot = read_snapshot(root)
            digest = snapshot_hash(snapshot)
            # The model cache already validated these bytes once; the overview reuses that result.
            checked = ctx.cache.checked if digest == ctx.cache.snapshot_hash else None
            if checked is None:
                checked = check_snapshot(dict(sorted(snapshot.items())))
            data = collect(root, snapshot, opts, checked, with_open_items=with_open_items)
            query = ModelQuery.from_snapshot(snapshot, checked)
            shown = binding_display(data, query)
            view = overview_view(shown, query)
        if digest == key[0]:
            if len(self.entries) >= LIMIT:
                self.entries.clear()
            self.entries[key] = (started, data, shown, view)
        return data, shown, view, False


def binding_display(data, query):
    """A copy of overview `data` that tells files bound only by suggested bindings from confirmed ones.

    Adds `suggestedImplements`/`suggestedVerifies` to each implementation row and trace feature, and
    `withConfirmedImplements`/`specsWithConfirmedVerifies` to the coverage. These are GUI-only: they stay
    out of `collect`, whose figures are the design-status report's sourceHash input, so saved reports
    keep their identity.
    """
    confirmed = {}
    for artifact in query.artifacts.values():
        for binding in artifact['bindings']:
            # A dead or stale file is not in the overview rows either (Core's binding_counts).
            if binding['relation'] in EXPECTED and binding_counts(artifact, binding, confirmed_only=True):
                confirmed.setdefault((binding['nodeId'], binding['relation']), set()).add(artifact['path'])

    def marked(row):
        return {**row, **{f'suggested{relation.capitalize()}':
                          sorted(set(row.get(relation, ())) - confirmed.get((row['id'], relation), set()))
                          for relation in ('implements', 'verifies')}}

    implementation = data['implementation']
    nodes = [marked(row) for row in implementation['nodes']]
    in_layers = [n for n in nodes if n['implementationLayer']]
    specs = [n for n in nodes if n['layer'] == 'L6']
    coverage = {**implementation['coverage'],
                'withConfirmedImplements': sum(len(n['implements']) > len(n['suggestedImplements']) for n in in_layers),
                'specsWithConfirmedVerifies': sum(len(n['verifies']) > len(n['suggestedVerifies']) for n in specs)}
    traces = data['traces']
    return {**data, 'implementation': {**implementation, 'nodes': nodes, 'coverage': coverage},
            'traces': {**traces, 'features': [marked(feature) for feature in traces['features']]}}


def feature_gaps(feature, layers):
    """The gaps of one feature's trace, in this order: each layer of `layers` it rests on no Node of, `code` when
    no confirmed code implements it (only suggested bindings, or none: the rule of the `features` list's
    `code=unconfirmed`), `tests` when no test code verifies it (the rule of the item `noTests`). `feature` is a
    row of `binding_display`'s traces; `layers` are the upstream layers that hold Nodes (a layer with none is
    no feature's gap)."""
    gaps = [layer for layer in layers if not feature['upstream'].get(layer)]
    if not set(feature['implements']) - set(feature['suggestedImplements']):
        gaps.append('code')
    if not feature['verifies']:
        gaps.append('tests')
    return gaps


def trace_rows(shown):
    """(the rows of the feature-traces card, how many features have a gap): the features with a gap, most gaps
    first, then by Node ID, CARD_ROWS at most. A row counts the Nodes it rests on per layer instead of naming them."""
    layers = [row['layer'] for row in shown['layers'] if row['layer'] in UPSTREAM_LAYERS and row['count']]
    found = [(feature, feature_gaps(feature, layers)) for feature in shown['traces']['features']]
    found = sorted((entry for entry in found if entry[1]), key=lambda entry: (-len(entry[1]), entry[0]['id']))
    rows = [{**{key: feature[key] for key in ('id', 'key', 'layer', 'type', 'title', 'revision', 'lifecycle', 'implements', 'verifies',
                                               'suggestedImplements', 'suggestedVerifies', 'latestTestRun')},
             'counts': {layer: len(ids) for layer, ids in sorted(feature['upstream'].items())}, 'gaps': gaps}
            for feature, gaps in found[:CARD_ROWS]]
    return rows, len(found)


def suggested_pairs(suggested, query):
    """Suggested Edges counted per (from layer, to layer), largest first, as /api/edges counts its `gui.groups`
    (gui_api._edge_layers: a layer outside L0..L6 is `other`): {pairs (CARD_ROWS at most), morePairs, moreEdges}.
    An Edge whose end the snapshot does not have is not counted."""
    counts = {}
    for edge in suggested:
        if edge['from'] in query.nodes and edge['to'] in query.nodes:
            pair = gui_api._edge_layers(query, edge)  # as gui_review groups the Edges
            counts[pair] = counts.get(pair, 0) + 1
    groups = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    rest = groups[CARD_ROWS:]
    return {'pairs': [{'from': a, 'to': b, 'count': n} for (a, b), n in groups[:CARD_ROWS]],
            'morePairs': len(rest), 'moreEdges': sum(n for _, n in rest)}


def folded_warnings(warnings):
    """How many structural warnings `inspan validate` prints: it folds its per-Node "content schema unavailable"
    lines (cli.UNMAPPED) into one (cli.summarize_unmapped) and moves its per-Edge suggested lines (cli.check.SUGGESTED)
    to `info` (cli.check.summarize_suggested)."""
    warnings = [warning for warning in warnings if not SUGGESTED.fullmatch(warning)]
    unmapped = sum(1 for warning in warnings if UNMAPPED.fullmatch(warning))
    return len(warnings) - unmapped + min(unmapped, 1)


def overview_view(shown, query):
    """The result of GET /api/overview: the figures of `display` cut to what the Overview tab draws.

    No list goes past CARD_ROWS. What a card counts beside its rows stays: `items` holds the length of each
    entry of gui_find.overview_items (the function the lists of kind `ids` are made from, on these same figures),
    `traces.total` the L6 features (the `features` list), `broken.count` the broken records (the `broken` list),
    `warningCount`, `implementation.tableRows`, `validation.foldedWarnings` and the pair counts the rest. The
    figures of `collect` (the report's) and of `display` (the lists') are not changed.
    """
    from . import find as gui_find  # gui_find reads this module's caches: imported when the first answer is made
    items = {name: len(entries) for name, entries in gui_find.overview_items(shown).items()}
    validation = shown['validation']
    relations = shown['relations']
    implementation = shown['implementation']
    table = [node for node in implementation['nodes'] if node['implementationLayer'] or node['implements'] or node['verifies']]
    traces, gapped = trace_rows(shown)
    view = {key: shown[key] for key in ('snapshotHash', 'options', 'project', 'counts', 'layerFlows', 'impact', 'checks')}
    view.update({
        # The ladder draws counts: no Node of a layer is listed (the recent changes open ChangeSet Focus by ID).
        'layers': [{key: value for key, value in layer.items() if key != 'nodes'} for layer in shown['layers']],
        'validation': {'status': validation['status'], 'errors': validation['errors'][:ERRORS_SHOWN],
                       'foldedWarnings': folded_warnings(validation['warnings'])},
        'relations': {**{key: relations[key] for key in ('byType', 'totals', 'watchPaths')},
                      'suggestedPairs': suggested_pairs(relations['suggested'], query)},
        'contentSchemas': {'withoutSchema': shown['contentSchemas']['withoutSchema']},
        'quality': {key: value for key, value in shown['quality'].items() if key != 'findings'},
        'implementation': {**{key: implementation[key] for key in ('layers', 'artifacts', 'coverage', 'testRuns', 'units')},
                           'observations': {'counts': implementation['observations']['counts']},
                           'drift': {key: implementation['drift'][key] for key in ('status', 'git', 'summary', 'reason')
                                     if key in implementation['drift']},
                           'nodes': table[:CARD_ROWS], 'tableRows': len(table)},
        'traces': {'features': traces, 'total': len(shown['traces']['features']), 'gapped': gapped, 'basis': shown['traces']['basis']},
        'items': items,
        'warnings': shown['warnings'][:CARD_ROWS], 'warningCount': len(shown['warnings']),
    })
    broken = shown.get('broken')
    if broken:  # only when there are any, as in the figures
        view['broken'] = {'count': broken['count'], 'byKind': broken['byKind'],
                          'items': sorted(broken['items'], key=lambda entry: entry['path'])[:CARD_ROWS],  # the `broken` list's order
                          'detachedCount': len(broken['detached'])}
    return view


def repair_view(repair, broken):
    """gui.repair of /api/overview: the commands of the rows the broken-records card draws (its first CARD_ROWS
    broken records)."""
    paths = {entry['path'] for entry in (broken['items'] if broken else [])}
    return {**repair, 'byPath': {path: entry for path, entry in repair['byPath'].items() if path in paths},
            'states': {path: state for path, state in repair['states'].items() if path in paths}}


def overview_payload(ctx, cache, top_impact=None, recent=None, drift=None):
    opts = options(top_impact, recent, drift)
    started = time.perf_counter()
    data, cached = cache.page(ctx, opts)
    # Broken records: the copyable repair commands of the model cache's snapshot (null when valid), of the rows shown.
    repair = repair_commands(ctx, ctx.cache.current())
    if repair:
        repair = repair_view(repair, data.get('broken'))
    return {'result': data,
            'gui': {'cached': cached, 'elapsedMs': round((time.perf_counter() - started) * 1000, 1),
                    **({'repair': repair} if repair else {}),
                    'cli': {'nodes': ctx.cli('list', '--summary'), 'edges': ctx.cli('edges', '--summary'),
                            'impact': ctx.cli('impact', '<nodeId>'), 'quality': ctx.cli('quality'),
                            'validate': ctx.cli('validate'), 'drift': ctx.cli('drift'),
                            'artifacts': ctx.cli('artifacts'), 'testRuns': ctx.cli('test-run', 'show'),
                            'log': ctx.cli('log', '--limit', CARD_ROWS),  # the recent changes card draws CARD_ROWS rows
                            'report': ctx.cli('report', 'design-status'),
                            **({'repairCheck': repair['check'], 'repairAll': repair['all']} if repair else {})}}}


class BulkCache:
    """One source map and one ledger status per (ledger bytes, index bytes, snapshot); expires like the overview cache.

    The status (`ledger_status`, what `/api/bulk` answers beside the map) is kept in the entry of the map, so it
    has the map's key and is never older than the map: a call that finds both reads and hashes the two files
    and computes nothing. The key covers what the two read (the two documents; the project's ChangeSets and model
    records are in the snapshot) except the indexed source files, which `ledger_status` hashes to warn that
    they changed since the index was made. That warning is as old as the entry: MAX_AGE at most.
    """

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.entry = None  # [key, when its first part began to be computed, source map, ledger status or None]
        self.refs = None  # (source map it was read with, cited references per Node)

    def cited_refs(self, ctx, ledger, index, raw):
        """The non-section sourceRefs per Node (`cited_refs`), read once per cached source map."""
        data, _ = self.get(ctx, ledger, index, raw)
        if self.refs is None or self.refs[0] is not data:
            self.refs = (data, cited_refs(ctx.store, index, ledger))
        return self.refs[1]

    def _kept(self, ctx, raw, snapshot=None):
        """(the key of these bytes on a snapshot, the entry of that key while it is young enough or None).

        The snapshot is the server's current one, or the snapshotHash `snapshot` when a caller read the model already
        (gui_source.SourceIndex asks for the snapshot it was asked for, not for whatever the store holds by now).
        """
        key = (hashlib.sha256(raw[0]).hexdigest(), hashlib.sha256(raw[1]).hexdigest(),
               snapshot if snapshot is not None else ctx.cache.current().snapshot_hash)
        entry = self.entry
        return key, entry if entry and entry[0] == key and self.clock() - entry[1] < MAX_AGE else None

    def get(self, ctx, ledger, index, raw, snapshot=None):
        """(source map, cached): the one source map of these bytes and snapshot, which every reader of the server shares.

        `/api/bulk`, `/api/bulk/nodes`, the section search and the ledger tables of gui_source (Home's documents
        launcher, the lists and the Focus answers of the ledger) all read it here, so whichever comes first computes
        it and the others take it.
        """
        key, entry = self._kept(ctx, raw, snapshot)
        if entry:
            return entry[2], True
        started = self.clock()
        self.entry = [key, started, source_map(ledger, index, project=ctx.store), None]
        return self.entry[2], False

    def status(self, ctx, ledger, index, raw):
        """(`ledger_status` without its section list, source map, cached); cached only when neither was computed.

        A map another route computed first (Home, the search) gets its status here and keeps its own age, so the
        two expire together.
        """
        key, entry = self._kept(ctx, raw)
        if entry and entry[3] is not None:
            return entry[3], entry[2], True
        started = self.clock()
        status = ledger_status(ledger, index, project=ctx.store, summary=True)
        if entry is None:
            entry = self.entry = [key, started, source_map(ledger, index, project=ctx.store), None]
        entry[3] = status
        return status, entry[2], False


NODE_ACTIONS = ('create', 'update', 'transition', 'restore')  # the operations source_map reads citations from


def cited_refs(store, index, ledger=None):
    """sourceRefs items of live Node operations that cite no indexed section, per Node, as written.

    Scanner Proposals cite `scan:<id>` inventory facts. When `ledger.citation_targets` resolves such a ref to
    sections, the source map already counts it as an exact source and it is left out here; a ref that resolves
    to nothing (an unknown ID, `scan:inventory`, free text, or any `scan:` ref with a ledger module that does not
    resolve them) is listed verbatim, so the Source tab does not claim that nothing was cited.
    """
    sections = {section['id'] for section in index['sections']}
    resolve = getattr(ledger_module, 'citation_targets', None)
    targets = resolve(index, ledger) if resolve is not None else {}
    out = {}
    for change in ledger_module._citing_changes(ledger_module._changes(store)):
        for op in change['operations']:
            if op.get('entity') != 'node' or op.get('action') not in NODE_ACTIONS or 'targetId' not in op:
                continue
            for ref in op.get('sourceRefs', ()):
                if not isinstance(ref, str):
                    continue
                # The token a sourceRefs item cites is the item or its first word (as ledger.source_map reads it).
                token = (ref.split(None, 1) or [''])[0]
                if token in sections or targets.get(token):
                    continue
                refs = out.setdefault(op['targetId'], [])
                if ref not in refs:
                    refs.append(ref)
    return out


def _bulk_root(bulk):
    """The `inspan gui --root` folder (None: read the sources below the index's own root)."""
    return bulk[2] if len(bulk) > 2 else None


def _root_args(bulk):
    """`--root <folder>` for the printed bulk status/section commands when the server was started with it."""
    root = _bulk_root(bulk)
    return ('--root', str(root)) if root is not None else ()


_READ = [None]  # (key, ledger, index) of the last two documents _bulk_documents read: read only, never changed


def _folder(root):
    """True when the --root folder is still there (what bulk_input.with_root checks beside the index)."""
    try:
        return Path(root).expanduser().resolve(strict=True).is_dir()
    except OSError:
        return False


def _bulk_documents(bulk):
    """(ledger path, index path, ledger, index, raw bytes); with --root the index reads its sources there
    (`bulk_input.with_root`, as `inspan bulk section --root` does). `raw` stays the file bytes, so the cache key is unchanged.

    The two files are read on every call. Bytes and a --root equal to the last call's give that call's documents
    (the index's schema check, the largest part of reading them, runs once for those bytes, not once in each answer
    that reads them, e.g. /api/bulk's status and the ledger tables of gui_source). Every caller only reads them.
    """
    ledger_path, index_path = (Path(item) for item in bulk[:2])
    raw = (read_input(ledger_path), read_input(index_path))  # a moved file is INVALID_INPUT, not STORE_ERROR
    root = _bulk_root(bulk)
    key = (hashlib.sha256(raw[0]).digest(), hashlib.sha256(raw[1]).digest(), None if root is None else str(root))
    kept = _READ[0]
    if kept and kept[0] == key and (root is None or _folder(root)):
        return ledger_path, index_path, kept[1], kept[2], raw
    ledger, index = decode_json(raw[0]), decode_json(raw[1])
    if not isinstance(ledger, dict) or not isinstance(index, dict):
        raise ValueError('ledger and index must be JSON objects')
    checked_ledger(ledger)  # INVALID_LEDGER and INVALID_INDEX come from reading them, not from a later step (bulk_read)
    if root is None:
        checked_index(index)
    else:  # with_root checks the index itself
        index = with_root(index, root)
    _READ[0] = (key, ledger, index)
    return ledger_path, index_path, ledger, index, raw


def bulk_node_payload(ctx, bulk, cache, node_id):
    """Where one Node came from, read from the cached source map: cited sections (exact), or the batch that wrote it
    without a citation (approx, with the best-matching section as a hint), plus the open questions tied to it.

    Without --ledger the result is null; a Node no batch wrote has `known: false`.
    """
    if bulk is None:
        return {'result': None, 'gui': {'cli': ctx.cli('bulk', 'where', '<section>', '--index', '<index>', '--ledger', '<ledger>')}}
    ledger_path, index_path, ledger, index, raw = _bulk_documents(bulk)
    data, cached = cache.get(ctx, ledger, index, raw)
    cited = cache.cited_refs(ctx, ledger, index, raw).get(node_id, [])
    sections = {section['id']: section for section in index['sections']}
    states = {section['id']: section for section in data['sections']}
    files = {file['fileId']: file['path'] for file in index['files']}
    batches = {batch['batchId']: batch for batch in data['batches']}
    whole = whole_file_ids(index)

    def section_info(section_id, change_ids=()):
        section = sections[section_id]
        state = states.get(section_id)
        return {'id': section_id, 'path': section['path'], 'anchor': section['anchor'], 'headingPath': section['headingPath'],
                'wholeFile': section['fileId'] in whole,  # an empty headingPath is '(whole file)', not '(preamble)'
                'state': state['state'] if state else None, 'batchIds': state['batchIds'] if state else [],
                'changeSetIds': list(change_ids)}

    node = data['nodes'].get(node_id)
    if node is None:
        result = {'nodeId': node_id, 'known': False, 'exact': [], 'approx': None, 'questions': [], 'files': [], 'batchIds': [],
                  'citedRefs': cited}
        ref = None
    else:
        exact = [section_info(item['sectionId'], item['changeSetIds']) for item in node['exact'] if item['sectionId'] in sections]
        approx = None
        if node['approx']:
            batch = batches[node['approx']['batchId']]
            best = node['approx']['bestSectionId']
            approx = {'batchId': batch['batchId'], 'proposalId': batch['proposalId'], 'changeSetId': batch['changeSetId'],
                      'state': batch['state'], 'score': node['approx']['score'],
                      'bestSection': section_info(best) if best in sections else None,
                      'files': [files[file_id] for file_id in batch['fileIds'] if file_id in files]}
        result = {'nodeId': node_id, 'known': True, 'exact': exact, 'approx': approx,
                  'questions': [question for question in data['questions'] if node_id in question['relatedNodeIds']],
                  'files': [files[file_id] for file_id in node['fileIds'] if file_id in files], 'batchIds': node['batchIds'],
                  'citedRefs': cited}
        ref = exact[0]['id'] if exact else approx['bestSection']['id'] if approx and approx['bestSection'] else None
    cli = (ctx.cli('bulk', 'where', ref, '--index', str(index_path), '--ledger', str(ledger_path)) if ref
           else ctx.cli('bulk', 'map', str(ledger_path), '--index', str(index_path)))
    return {'result': result, 'gui': {'cached': cached, 'cli': cli}}


def bulk_section_payload(ctx, bulk, section_id):
    """One section's current text, re-read from the source (`inspan bulk section`); a changed file is refused."""
    if bulk is None:
        return {'result': None, 'gui': {'cli': ctx.cli('bulk', 'section', '<index>', section_id, '--format', 'markdown',
                                                       project=False)}}
    _, index_path, _, index, _ = _bulk_documents(bulk)
    # `inspan bulk section` reads the index and its sources only: it takes no --project.
    return {'result': section_text(index, section_id),
            'gui': {'cli': ctx.cli('bulk', 'section', str(index_path), section_id, '--format', 'markdown', *_root_args(bulk),
                                   project=False)}}


def bulk_source_map(ctx, bulk, cache):
    """The cached source map of the server's ledger (None without --ledger)."""
    if bulk is None:
        return None, False
    _, _, ledger, index, raw = _bulk_documents(bulk)
    return cache.get(ctx, ledger, index, raw)


def bulk_search_sources(ctx, bulk, cache):
    """What the search builds its section table from: (the cached source map, {fileId: application path}).

    The second maps each file the index holds as one whole-file section to its path under the project's
    application folder (None when it lies elsewhere), read from the index root exactly as `ledger.source_map`
    finds the Artifact registered at a file. The search uses it to tell a registered file from a document.
    """
    _, _, ledger, index, raw = _bulk_documents(bulk)
    data, _ = cache.get(ctx, ledger, index, raw)
    store = Path(data['project'])
    return data, {item['fileId']: ledger_module._app_path(index, store, item['path'])
                  for item in data['files'] if item['split'] == 'whole'}


def source_report_payload(ctx, bulk, cache, format='markdown', lang='en'):
    """The GUI's `source-map` report: `inspan bulk map --format … --lang …` on the server's ledger and index."""
    if bulk is None:
        raise ValueError('the source-map report needs inspan gui --ledger <ledger> --index <index>')
    data, _ = bulk_source_map(ctx, bulk, cache)
    ledger_path, index_path = (str(Path(item)) for item in bulk[:2])
    result = render_source_map(data, format, lang)
    return {'result': result, 'gui': {'cli': ctx.cli('bulk', 'map', ledger_path, '--index', index_path, '--format', format, '--lang', lang)}}


def first_rows(ctx, bulk, bulk_cache, kind, limit=CARD_ROWS, **arguments):
    """(result, gui) of the first `limit` rows of the list `kind` with `arguments`: gui_find.find_list, the function
    that answers `/api/find` for that list (rows in its order, `total` counting all; `total` None and
    `head.unavailable` without a readable ledger)."""
    from . import find as gui_find  # gui_find reads this module's caches: imported when the first answer is made
    found = gui_find.find_list(ctx, {'kind': kind, 'limit': str(limit), **arguments}, None, bulk, bulk_cache)
    return found['result'], found['gui']


def bulk_lists(ctx, bulk, bulk_cache):
    """(the ledger cards' lists, the snapshot stamp, computed): the first rows of `documents` and `questions`, and
    the totals of every document (`documents&every=true`), of the blocking questions and of the batches, and the
    first assumptions with their total (gui_source.assumptions_head), all of one model snapshot (built again when
    the model changed meanwhile, as gui_find answers are)."""
    from . import find as gui_find
    from . import source as gui_source
    for _ in range(gui_find.ATTEMPTS):
        parts = {'documents': first_rows(ctx, bulk, bulk_cache, 'documents'),
                 'questions': first_rows(ctx, bulk, bulk_cache, 'questions'),
                 'indexedDocuments': first_rows(ctx, bulk, bulk_cache, 'documents', 1, every='true'),
                 'blockingQuestions': first_rows(ctx, bulk, bulk_cache, 'questions', 1, blocking='true'),
                 'batchCount': first_rows(ctx, bulk, bulk_cache, 'batches', 1)}
        assumptions, stamp = gui_source.assumptions_head(ctx, bulk, CARD_ROWS)
        stamps = {(gui['generation'], gui['snapshotHash']) for _, gui in parts.values()} | {stamp}
        if len(stamps) == 1:
            lists = {name: result if name in ('documents', 'questions') else result['total'] for name, (result, _) in parts.items()}
            lists['assumptions'] = assumptions
            return lists, stamps.pop(), any(not gui['cached'] for _, gui in parts.values())
    raise StoreBusyError('the model changed while the answer was being built; retry')


def bulk_payload(ctx, bulk, cache=None, documents=None):
    """Read-only progress of a bulk-input ledger the server was started with (`inspan gui --ledger --index`).

    Both working documents are re-read on every call and never written; `reflected` is computed from
    the GUI project's applied ChangeSets, as `inspan bulk status --project <GUI project>` does, and
    `projectMismatch` says when the ledger was made for another project. The status is cached by the two
    files' bytes and the snapshot (`BulkCache.status`, beside the source map; the map is not sent). With the server's cache (the route) the answer also holds
    what the ledger cards draw, made by the lists' own function (`bulk_lists`): `documents` and `questions`
    (the first CARD_ROWS rows and the total of each list's default view), `indexedDocuments`,
    `blockingQuestions` and `batchCount` (the totals of `documents&every=true`, `questions&blocking=true` and
    `batches`), and `assumptions` (the first CARD_ROWS assumptions of the batches and their total); `gui.cached` is true only when nothing was computed. Without a cache (the start-up check of
    --ledger, --index and --root) no list is made. Without --ledger the result is null and
    `gui.unavailable` says how to start the server with one (gui_source.unavailable, the lists' words).
    A ledger or index that cannot be read raises here; the route and the start-up check tell it from other errors
    with `bulk_read`. `documents`: what `_bulk_documents(bulk)` already gave (read again when None).
    """
    if bulk is None:
        from . import source as gui_source
        return {'result': None, 'gui': {'cli': ctx.cli('bulk', 'status', '<ledger>', '--index', '<index>'),
                                        'unavailable': gui_source.unavailable(ctx, None)}}
    ledger_path, index_path, ledger, index, raw = documents or _bulk_documents(bulk)
    status, _, cached = (cache or BulkCache()).status(ctx, ledger, index, raw)
    lists, stamp, computed = bulk_lists(ctx, bulk, cache) if cache is not None else ({}, None, False)
    ledger_project = recorded_store(ledger).expanduser().absolute().resolve()
    return {'result': {'root': status['root'], 'ledgerRevision': status['ledgerRevision'], 'progress': status['progress'],
                       'progressByClassification': status['progressByClassification'],
                       'project': status['project'], 'ledgerProject': ledger['project'],
                       'projectMismatch': ledger_project != Path(ctx.store).expanduser().absolute().resolve(),
                       'warnings': len(status['warnings']), 'ledgerPath': str(ledger_path), 'indexPath': str(index_path),
                       **lists},
            # snapshotHash: the snapshot the lists were made of; the page keeps one answer per snapshot (bulk.mjs).
            'gui': {'cached': cached and not computed, 'snapshotHash': stamp[1] if stamp else ctx.cache.snapshot_hash,
                    'cli': ctx.cli('bulk', 'status', str(ledger_path), '--index', str(index_path), *_root_args(bulk))}}


def bulk_read(ctx, bulk, cache=None):
    """(`bulk_payload`, None), or (None, the error) when the ledger or index cannot be read: reading the two documents
    (`_bulk_documents`: a missing or unreadable file, JSON the store refuses, a schema the CLI refuses, a --root that is
    gone) or a pair that does not fit (a BulkInputError of the status, e.g. INDEX_MISMATCH). STORE_BUSY and
    RECOVERY_REQUIRED, and every error of the other steps (the model snapshot, the lists), are raised as they are.
    The route (`bulk_answer`) and the start-up check (gui_server.make_server) both decide by it."""
    try:
        documents = _bulk_documents(bulk)
    except (StoreBusyError, RecoveryRequiredError):
        raise
    except (OSError, ValueError) as exc:
        return None, exc
    try:
        return bulk_payload(ctx, bulk, cache, documents), None
    except BulkInputError as exc:
        return None, exc


def bulk_answer(ctx, bulk, cache):
    """GET /api/bulk: `bulk_payload`, except that a ledger or index that cannot be read (`bulk_read`) is a 200 with
    result null and `gui.unavailable` {state: ledger_unreadable, cli: None, error}: the lists' shape, with the error
    object the CLI prints for it (`cli.main.error_envelope`: INVALID_INPUT for a missing file, INVALID_LEDGER, STORE_ERROR
    for a file the OS refuses or JSON the store refuses, as `inspan bulk status` says). Other errors stay errors
    (STORE_BUSY is retried by the page, as for any read)."""
    if bulk is None:
        return bulk_payload(ctx, bulk, cache)
    answer, error = bulk_read(ctx, bulk, cache)
    if error is None:
        return answer
    from . import source as gui_source
    return {'result': None, 'gui': {'cli': ctx.cli('bulk', 'status', str(bulk[0]), '--index', str(bulk[1]), *_root_args(bulk)),
                                    'unavailable': gui_source.unavailable(ctx, error_envelope(error))}}
