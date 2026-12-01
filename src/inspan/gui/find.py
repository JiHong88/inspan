"""Home and Find, read side: the whole model in numbers, and the lists those numbers open.

Two GET payloads: `home_payload` (GET /api/home: the layer connection matrix, exactly 8 rows by 12
columns, and 7 launchers) and `find_list` (GET /api/find: one page of a list, PAGE rows at most). Nothing
here writes. `find_list` answers every kind of the route: `suggested_edges`, the review queue, goes to
gui_review.find_payload as it always did; the fourteen kinds of KIND_ARGS are answered here. The kind `reach`
lists what a number of a reach ladder counts: `gui.reach.Reach.members` gives both. The workflows
launcher and list count and carry the downward reach of each workflow (`gui.reach.ReachIndex`).
The kinds `documents`, `batches` and `questions` list what the server's ledger holds (gui_source), the
kind `changes` the history entries (gui_history); their rows come from those modules, the page and
its cut from here, and the launchers `documents` and `changes` are the totals of two of them.

A number and the list it opens come from one function. `HomeIndex.members` gives the Nodes of a cell,
of a part of a row's bar, of a launcher: `home_payload` counts them and `find_list` lists them, so the
two cannot differ. The same holds for the rules (`HomeIndex.rule_nodes`) and the broken records.

What the numbers mean is Core's, not a rule of the GUI:

- A layer cell (row Lx, column Ly) counts the Nodes of Lx that rest on Ly: they are the `from` of an
  Edge whose `to` is in Ly. That is side `up` of gui_focus.FocusIndex, the direction Focus draws, and
  `rests_on` reads it from there. A Node is `confirmed` when one such Edge is confirmed, `suggested` when
  all are suggested. Rejected Edges, Edges from a Node to itself, detached and broken Edges are no
  connection, as in Focus. MATRIX_EXCLUDED_TYPES names the Edge types the layer columns leave out.
- A code cell (row Lx, column relation) counts the Nodes of Lx by their bindings of that relation
  (gui_focus.binding_status: a file with a `condition` is not code or tests, so it does not count for
  implements and verifies). `none` is counted only where Core expects the relation: implements in the
  layers of Config `implementation.layers`, verifies in VERIFIED_LAYER. Every other cell has no `none`.
- The marks of a Node (`isolated`, `suggestedOnly`, `missing`, `disputed`) are gui_focus.marks, the function
  Focus's verdict line is read from. A row's bar and the list of gaps are those marks, counted; the list of every
  gap and the launcher `gaps` count the connection gaps (CONNECTION_GAPS), `disputed` is a list of its own.
- The rules are Core's rule scope (rule_scope.scope_index, files_for_rule_query): a rule's judgement
  counts are `files_for_rule`'s coverage, number for number.
- The row `broken` has no cell with a number: a record Core cannot read has no layer, status or
  binding to count. Its head carries how many there are.

What is kept between requests: one `HomeIndex` per model snapshot, built by the first Home or list
request of the snapshot on top of the FocusIndex of the same snapshot and thrown away when
`ModelCache.generation` or the snapshot hash changes. It holds the status of every Node in every
column, the marks, the rules with their compiled globs, and the lists that were asked for. Which rule
governs which file is matched by the first `rules` or `files` list (Home does not need it). Three
things depend on more than the model and are read on each request that shows them: the review entries
of the cells (the sessions and defers of the work folder, as the review summary reads them), the
`documents` launcher and its lists (the server's ledger and index: gui_source.SourceIndex, which keeps them
per snapshot and stat of the two files), the list `changes` (the history: gui_history.HistoryTable) and the
lists of kind `ids` (the figures /api/overview keeps; item `document` reads the source map /api/bulk keeps). The server serializes requests with CORE_GATE,
so nothing here needs a lock. Another process can still change the model while an answer is being
built: `_of_one_snapshot` builds the answer again then, so an answer is of the one snapshot it names.

Bytes. A Home answer carries numbers only and is at most HOME_BYTES while every count is below
1,000,000. A page of a list is at most LIST_BYTES: keys and types are cut to KEY_CHARS, paths to
PATH_CHARS, unit names to UNIT_CHARS and globs to PATTERN_CHARS always, and when the page is still too
large every title, path, unit name and glob is cut to the steps of gui_focus.CUT_CHARS (`cut` says to
which). A page of the files of a reach (kind `reach`, mark `files`) carries fewer bindings a row after that,
BINDING_STEPS (`cut` names the number; `bindingTotal` and every count stay). Code is named by path and unit
name only: never a line, a locator or file content.
"""
import re
import time

from . import api as gui_api
from . import focus as gui_focus
from . import overview as gui_overview
from . import reach as gui_reach
from . import review as gui_review
from ..core import rule_scope
from ..core.query import LAYERS, NotFoundError
from ..report.design_overview import options
from ..core.history import HistoryError
from ..code.implementation_check import binding_counts
from ..core.model_store import StoreBusyError

HOME_BYTES = 16384  # bytes the body of GET /api/home has at most
LIST_BYTES = 65536  # bytes one page of a list has at most
PAGE = gui_focus.PAGE  # rows one page carries at most
KEY_CHARS = gui_focus.KEY_CHARS
ID_CHARS = 80  # characters of a broken record's ID a row carries: its file may name any text (a readable record's ID has at most 80)
PATH_CHARS = 240  # characters of a path a row carries (its end is kept); Core's schema sets no length
UNIT_CHARS = 80  # characters of a unit name
PATTERN_CHARS = 120  # characters of a glob
BINDINGS_MAX = 6  # bindings a file row carries; `bindingTotal` counts every one
# Bindings a file row of the reach carries when its page does not fit with every text at its shortest, tried in this
# order: such a row names a Node for each binding, so its texts alone cannot always bring 50 rows within LIST_BYTES.
BINDING_STEPS = (3, 1)
MATCHED_MAX = 3  # globs a file row's `why` carries; `matchedTotal` counts every one
CODE_COLUMNS = ('implements', 'verifies', 'follows', 'deviates', 'consumes')  # the order of the matrix
HOME_COLUMNS = (*LAYERS, *CODE_COLUMNS)
BROKEN_ROW = 'broken'
HOME_ROWS = (*LAYERS, BROKEN_ROW)
MARKS = ('confirmed', 'suggested', 'none')  # the three numbers of a cell and of a row's bar
REST = 'rest'  # the Nodes of a row that are in none of the three parts of its bar
# Decided here and nowhere else: the Edge types the layer columns
# of the matrix leave out. `rests_on` (the cells) and `review_entries` (the K of a cell's review entry) read it.
MATRIX_EXCLUDED_TYPES = (gui_focus.RELATED,)
FEATURE_LAYER = 'L6'  # the launcher `features` and its list
WORKFLOW_LAYER = 'L1'  # the launcher `workflows` and its list
# What "a section that is not in the model yet" is, in the states of Core's ledger (the number of the launcher `documents`).
OPEN_SECTION_STATES = ('pending', 'batched', 'deferred')
LAUNCHERS = ('features', 'rules', 'gaps', 'workflows', 'documents', 'changes', 'broken')  # in the order docs/gui.md lists them
REVIEW_KIND = gui_review.KINDS[0]
# The kinds this module answers, each with its arguments. No kind and no argument takes a text to search for: the
# search of ChangeSets and of Edge reasons is the unified search's (gui_search).
# `breaks` of `workflows` and the kind `reach`: the lists behind the numbers of a ladder (gui_reach).
# The lists of the ledger (`documents`, `batches`, `questions`: gui_source) and of the history (`changes`: gui_history).
KIND_ARGS = {'nodes': ('row', 'col', 'mark'), 'features': ('code',), 'rules': ('judgement',), 'files': ('rule', 'judgement'), 'gaps': ('gap',),
             'workflows': ('breaks',), 'suggested': ('row', 'col'), 'broken': (), 'ids': ('item', 'file', 'row', 'change'),
             'reach': ('node', 'dir', 'layer', 'mark'), 'documents': ('every',), 'batches': ('state', 'document'),
             'questions': ('blocking', 'batch', 'document'), 'changes': ('every', 'node')}
LEDGER_KINDS = ('documents', 'batches', 'questions')  # the lists of the server's ledger (gui_source)
HISTORY_KIND = 'changes'  # the list of the history (gui_history)
KINDS = tuple(KIND_ARGS)
PAGING = ('offset', 'limit')
# Every query field of GET /api/find, in the order the route hands them over.
FIND_ARGS = tuple(dict.fromkeys(('kind', *gui_review.FIND_ARGS[1:], *(name for names in KIND_ARGS.values() for name in names), *PAGING)))
CODES = ('confirmed', 'unconfirmed')
RULE_JUDGEMENTS = ('deviates',)
OUTSIDE = 'outside'
FILE_JUDGEMENTS = ('follows', 'deviates', 'mixed', 'linked', 'unjudged', OUTSIDE)
GAPS = ('isolated', 'suggested_only', 'missing', 'disputed')
# The gaps a list of every gap (no `gap` argument) and the Home launcher `gaps` count: the connection gaps.
# `disputed` (open conflict records name the Node: gui_focus.marks) is listed only when asked for by name.
CONNECTION_GAPS = GAPS[:3]
BREAKS = ('some', 'none')  # the workflows with a break in their downward reach, and those without
NODE_SETS = ('badRuns', 'noTests', 'noRun', 'runsUnchecked', 'noCode', 'isolated', 'disputed')
FINDING_ITEMS = ('quality', 'findings')
ITEMS = (*NODE_SETS, *FINDING_ITEMS, 'withoutSchema', 'document', 'change')
ITEM_ARGS = {'document': (('file',), ('row',)), 'change': (('change',), ())}  # (what the item needs, what it may take)
NODE_ID = gui_review.NODE_ID
FILE_ID = re.compile(r'[A-Za-z0-9_.-]{3,80}')  # a file ID of the source map
UNKNOWN = ('no_ledger', 'ledger_unreadable')  # why the `documents` launcher has no number
ATTEMPTS = 3  # times an answer is built at most: once, and again each time the model changed while it was being built


def rests_on(focus, node_id, layer):
    """The Edges by which a Node rests on a layer: it is their `from`, their `to` is a Node of `layer`.

    Read from side `up` of the FocusIndex, so the direction is Focus's. The types of
    MATRIX_EXCLUDED_TYPES are left out; were `related_to` not among them, the Node's own related_to
    Edges into the layer would be counted here too.
    """
    found = focus.edges.get((node_id, 'up', layer), ())
    if gui_focus.RELATED not in MATRIX_EXCLUDED_TYPES:
        nodes = focus.query.nodes
        found = [*found, *(edge for edge in focus.edges.get((node_id, 'up', gui_focus.RELATED), ())
                           if edge['from'] == node_id and nodes[edge['to']]['layer'] == layer)]
    return [edge for edge in found if edge['type'] not in MATRIX_EXCLUDED_TYPES]


class HomeIndex:
    """What Home and the lists keep of one model snapshot (see the module text for what is built when).

    `order` are the Nodes by layer, key and ID, `by_layer` those of each layer in that order. `status`
    is {(Node ID, column): confirmed | suggested | None}, `marks` the marks of each Node, `part` the part
    of its row's bar each Node is in. `scope` is Core's rule scope index of the snapshot, `deviating`
    the number of files bound to each Node by `deviates`. `refused` says that Core's check_documents refuses
    this model (structural errors), so no command that needs a valid model can
    print a number of it.
    """

    def __init__(self):
        self.stamp = None
        self.built = False  # whether this request built the index (`gui.cached` is its opposite)

    def current(self, ctx, cache):
        focus = gui_focus.focus_index(ctx).current(cache)
        stamp = (cache.generation, cache.snapshot_hash)
        self.built = False
        if self.stamp != stamp:
            self.stamp = None  # a build that fails half way leaves no table behind
            self._build(cache, focus)
            self.stamp, self.built = stamp, True
        self.reach = gui_reach.reach_index(ctx).current(ctx, cache)  # the reach of the workflows, of the same snapshot
        return self

    def _build(self, cache, focus):
        query = self.query = cache.query
        self.focus = focus
        self.order = sorted(query.nodes.values(), key=lambda node: (node['layer'], node['key'], node['id']))
        self.by_layer = {layer: [] for layer in LAYERS}
        self.status, self.marks, self.part, self.lists, self.files = {}, {}, {}, {}, {}
        for node in self.order:
            node_id = node['id']
            self.by_layer.setdefault(node['layer'], []).append(node)
            for layer in LAYERS:
                statuses = {edge['status'] for edge in rests_on(focus, node_id, layer)}
                self.status[node_id, layer] = 'confirmed' if 'confirmed' in statuses else 'suggested' if statuses else None
            for relation in CODE_COLUMNS:
                self.status[node_id, relation] = gui_focus.binding_status(focus, node_id, relation)
            found = self.marks[node_id] = gui_focus.marks(focus, node)
            self.part[node_id] = ('none' if found['isolated'] else 'suggested' if found['suggestedOnly'] else
                                  'confirmed' if node_id in focus.connected else REST)
        self.expects = {'implements': [layer for layer in LAYERS if layer in focus.layers], 'verifies': [gui_focus.VERIFIED_LAYER]}
        self.scope = rule_scope.scope_index(query)
        self.deviating = {}
        for artifact in query.artifacts.values():
            for node_id in {binding['nodeId'] for binding in artifact['bindings'] if binding['relation'] == 'deviates'}:
                self.deviating[node_id] = self.deviating.get(node_id, 0) + 1
        self.broken = sorted(query.broken, key=lambda entry: entry['path'])
        self.refused = bool(cache.checked.errors)
        repairs = cache.repairs
        # `repair --check` lists the broken records it covers: its number is the list's only when it covers every one.
        # The server runs the check when validation failed; without it no command is named.
        self.repair_lists_broken = repairs is not None and len(repairs['records']) == len(self.broken)

    def members(self, kind, row=None, col=None, mark=None, code=None, gap=None, breaks=None):
        """The Nodes of one list of Nodes, in row order: what a number of Home counts and what its list shows."""
        key = (kind, row, col, mark, code, gap, breaks)
        if key not in self.lists:
            self.lists[key] = self._members(*key)
        return self.lists[key]

    def _members(self, kind, row, col, mark, code, gap, breaks):
        marks = self.marks
        if kind == 'suggested':
            if row is None:
                return [node for node in self.order if marks[node['id']]['suggestedOnly']]
            kind, mark = 'nodes', 'suggested'
        if kind == 'nodes':
            nodes = self.order if row is None else self.by_layer[row]
            if col is not None:
                wanted = None if mark == 'none' else mark
                return [node for node in nodes if self.status[node['id'], col] == wanted]
            return [node for node in nodes if mark is None or self.part[node['id']] == mark]
        if kind == 'features':
            return [node for node in self.by_layer[FEATURE_LAYER]
                    if code is None or (self.status[node['id'], 'implements'] == 'confirmed') == (code == 'confirmed')]
        if kind == 'workflows':
            numbers = self.reach.workflow_numbers() if breaks else None
            return [node for node in self.by_layer[WORKFLOW_LAYER] if not breaks or (numbers[node['id']]['breaks'] > 0) == (breaks == 'some')]
        if kind == 'gaps':
            has = {'isolated': lambda found: found['isolated'], 'suggested_only': lambda found: found['suggestedOnly'],
                   'missing': lambda found: bool(found['missing']), 'disputed': lambda found: found.get('disputed', 0) > 0}
            wanted = [has[gap]] if gap else [has[name] for name in CONNECTION_GAPS]
            return [node for node in self.order if any(test(marks[node['id']]) for test in wanted)]
        raise ValueError(f'{kind} is no list of Nodes')

    def rule_nodes(self, judgement=None):
        """The rule Nodes (those that declare appliesTo) in row order; with `deviates` those a registered file deviates from."""
        key = ('rules', judgement)
        if key not in self.lists:
            nodes = sorted((entry[0] for entry in self.scope.rules.values()), key=lambda node: (node['layer'], node['key'], node['id']))
            self.lists[key] = [node for node in nodes if judgement is None or self.deviating.get(node['id'], 0) > 0]
        return self.lists[key]

    def rule_files(self, node_id):
        """Core's `files_for_rule` for one Node of this snapshot, computed once."""
        if node_id not in self.files:
            self.files[node_id] = rule_scope.files_for_rule_query(self.query, node_id, self.scope)
        return self.files[node_id]


def home_index(ctx):
    index = getattr(ctx, 'home_index', None)
    if index is None:
        index = ctx.home_index = HomeIndex()
    return index


def _gui(cache, index, started):
    # `cached` is false when this request built a table of the snapshot: the aggregate, or a reach (gui_reach).
    return {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cached': not (index.built or index.reach.built),
            'elapsedMs': round((time.perf_counter() - started) * 1000, 1)}


def _of_one_snapshot(ctx, build, *arguments, stamp=None):
    """The answer `build(ctx, started, *arguments)` gives, when every part of it is of the snapshot it names.

    Parts of an answer probe the store again or read it by themselves (the source map of the ledger, the
    figures of the Overview, the history). A model that changed while the answer was being built would
    give the tables of the snapshot before the change beside numbers of the one after it, under the hash
    and the generation of either. So the store is probed once more when the answer is built, and an answer
    whose tables are no longer of the snapshot the store holds is built again. A model that changed during
    every one of ATTEMPTS builds answers as a store that is being written does: the page asks again.
    `stamp(answer)` is the (generation, snapshot hash) the answer was built of; without it, the HomeIndex's
    (the answers of Home and of the lists that read it).
    """
    started = time.perf_counter()
    for _ in range(ATTEMPTS):
        answer = build(ctx, started, *arguments)
        cache = ctx.cache.current()
        if (cache.generation, cache.snapshot_hash) == (stamp(answer) if stamp else home_index(ctx).stamp):
            return answer
    raise StoreBusyError('the model changed while the answer was being built; retry')


def review_entries(ctx, cache):
    """{(from layer, to layer): [K, related]}: what the review queue holds for each pair of layers now.

    K counts the Edges of the lanes whose type the cells count, `related` those of MATRIX_EXCLUDED_TYPES;
    both are the `remaining` of gui_review's lanes, so an Edge that is deferred or held by a prepared
    batch is in neither, exactly as in the queue the entry opens.
    """
    found = {}
    for lane in gui_review.current_index(ctx, cache).summary['lanes']:
        if lane['remaining']:
            entry = found.setdefault((lane['from'], lane['to']), [0, 0])
            entry[lane['type'] in MATRIX_EXCLUDED_TYPES] += lane['remaining']
    return found


def changes_number(cache):
    """The number of the `changes` launcher: the ChangeSet records of the snapshot (the files of `changes/`).

    The history is not read for it (Core checks every ChangeSet against its schema to list them).
    """
    return len(cache.change_paths)


def home_payload(ctx, bulk=None, bulk_cache=None):
    """GET /api/home: {result: {matrix: {rows, columns, cells, excludedTypes, expects, unreadableFiles}, launchers}, gui}.

    `rows` are the 8 heads ({key, nodes, bar, records}), `cells` the 96 cells in row-major order
    ({row, col, confirmed, suggested, none, review}; a number that is None is not counted there),
    `launchers` the 7 of LAUNCHERS ({key, number, of, opens, ofOpens, unknown}). `bulk` is the server's
    (ledger path, index path[, --root folder]) or None. The launcher `documents` counts the documents with
    an open section of every document and opens the list `documents`, and `changes` opens the list `changes`.
    """
    return _of_one_snapshot(ctx, _home, bulk, bulk_cache)


def _home(ctx, started, bulk, bulk_cache):
    cache = ctx.cache.current()
    index = home_index(ctx).current(ctx, cache)
    review = review_entries(ctx, cache)
    count = lambda kind, **query: len(index.members(kind, **query))  # noqa: E731
    rows, cells = [], []
    for row in LAYERS:
        bar = {mark: count('nodes', row=row, mark=mark) for mark in MARKS}
        total = count('nodes', row=row)
        rows.append({'key': row, 'nodes': total, 'bar': {**bar, REST: total - sum(bar.values())}, 'records': None})
        for col in HOME_COLUMNS:
            entry = review.get((row, col)) if col in LAYERS else None
            cells.append({'row': row, 'col': col, 'confirmed': count('nodes', row=row, col=col, mark='confirmed'),
                          'suggested': count('nodes', row=row, col=col, mark='suggested'),
                          'none': count('nodes', row=row, col=col, mark='none') if row in index.expects.get(col, ()) else None,
                          'review': {'suggested': entry[0], 'related': entry[1], 'address': f'#review/pair/{row}-{col}'}
                          if entry and entry[0] else None})
    rows.append({'key': BROKEN_ROW, 'nodes': None, 'bar': None, 'records': len(index.broken)})
    cells += [{'row': BROKEN_ROW, 'col': col, 'confirmed': None, 'suggested': None, 'none': None, 'review': None} for col in HOME_COLUMNS]
    from . import source as gui_source
    documents, of_documents, unknown = gui_source.documents_numbers(ctx, cache, bulk)
    # (number, of, what the number opens, what `of` opens). `workflows` counts the workflows whose downward
    # reach has a break (gui_reach), of every workflow. `documents` counts the documents with an open section of
    # every document and `changes` the ChangeSet records; each opens its list.
    numbers = {
        'features': (count('features', code='unconfirmed'), count('features'), {'kind': 'features', 'code': 'unconfirmed'}, {'kind': 'features'}),
        'rules': (len(index.rule_nodes('deviates')), len(index.rule_nodes()), {'kind': 'rules', 'judgement': 'deviates'}, {'kind': 'rules'}),
        'gaps': (count('gaps'), None, {'kind': 'gaps'}, None),
        'workflows': (count('workflows', breaks='some'), count('workflows'), {'kind': 'workflows', 'breaks': 'some'}, {'kind': 'workflows'}),
        'documents': (documents, of_documents, {'kind': 'documents'}, {'kind': 'documents', 'every': 'true'}),
        'changes': (changes_number(cache), None, {'kind': HISTORY_KIND}, None),
        'broken': (len(index.broken), None, {'kind': 'broken'}, None),
    }
    launchers = [{'key': key, 'number': numbers[key][0], 'of': numbers[key][1], 'opens': numbers[key][2], 'ofOpens': numbers[key][3],
                  'unknown': unknown if key == 'documents' else None} for key in LAUNCHERS]
    return {'result': {'matrix': {'rows': rows, 'columns': list(HOME_COLUMNS), 'cells': cells, 'excludedTypes': list(MATRIX_EXCLUDED_TYPES),
                                  'expects': index.expects, 'unreadableFiles': index.focus.unreadable},
                       'launchers': launchers},
            'gui': _gui(cache, index, started)}


# --- the rows of the lists ----------------------------------------------------------------------------

def list_cut(chars, bindings=None):
    """`cut` of a page: None (whole), {chars} (texts cut to `chars`), or {chars, bindings} (a row carries at most `bindings` bindings too)."""
    if chars is None:
        return None
    return {'chars': chars} if bindings is None else {'chars': chars, 'bindings': bindings}


def _within(chars, most):
    """The characters a text may have on a page cut to `chars` (None: not cut) when its own limit is `most`."""
    return most if chars is None else min(chars, most)


def _node_row(index, node, why, chars=None, **more):
    return gui_reach.node_row(node, index.marks.get(node['id']) or gui_focus.marks(index.focus, node), why, chars, **more)


def _edges_why(index, node, layer):
    """Why a Node is in a layer cell: its Edges into the layer, counted, and the first of them in Focus's row order."""
    nodes = index.query.nodes
    edges = rests_on(index.focus, node['id'], layer)
    first = min(edges, key=lambda edge: (edge['status'] != 'confirmed', nodes[edge['to']]['key'], edge['to'], edge['type'], edge['id']))
    other = nodes[first['to']]
    return {'kind': 'edges', **gui_focus._counts(edge['status'] for edge in edges),
            'via': {'edgeId': first['id'], 'type': first['type'], 'status': first['status'],
                    'node': {'id': other['id'], 'key': gui_focus._head(other['key'], KEY_CHARS), 'layer': other['layer']}}}


def _bindings_why(index, node, relation, chars=None):
    """Why a Node is in a code cell: its bindings of the relation that count, and the first of them in Focus's row order."""
    rows = index.focus.file_rows(node['id'], relation)
    counted = [row for row in rows if relation not in gui_focus.EXPECTATIONS or binding_counts(row[0], row[1])]
    via = None
    if counted:
        artifact, binding, unit = counted[0]
        via = {'id': artifact['id'], 'path': gui_focus._tail(artifact['path'], _within(chars, PATH_CHARS)),
               'unit': None if unit is None else gui_focus._head(unit, _within(chars, UNIT_CHARS)), 'status': binding['status']}
    return {'kind': 'bindings', 'relation': relation, **gui_focus._counts(binding['status'] for _, binding, _ in counted),
            'conditioned': len(rows) - len(counted), 'via': via}


def _cell_why(index, node, col, mark, chars):
    if col in LAYERS:
        return _edges_why(index, node, col)
    if mark == 'none':
        return {'kind': 'expected', 'relation': col, 'conditioned': len(index.focus.bindings.get((node['id'], col), ()))}
    return _bindings_why(index, node, col, chars)


def _file_row(index, node_id, entry, chars):
    """One file of a rule: its path, judgement and bindings to the rule, and the globs that put it in the scope."""
    artifact = index.query.artifacts[entry['artifactId']]
    units = {unit['id']: unit['name'] for unit in artifact.get('units', ())}
    bound = [binding for binding in artifact['bindings'] if binding['nodeId'] == node_id]
    matched = entry.get('matched')
    return {'id': artifact['id'], 'path': gui_focus._tail(artifact['path'], _within(chars, PATH_CHARS)), 'judgement': entry['judgement'],
            'condition': artifact.get('condition', {}).get('state'),
            'bindings': [{'relation': binding['relation'], 'status': binding['status'],
                          'unit': gui_focus._head(units[binding['unitId']], _within(chars, UNIT_CHARS)) if binding.get('unitId') in units else None}
                         for binding in bound[:BINDINGS_MAX]],
            'bindingTotal': len(bound),
            'why': {'kind': 'bound'} if matched is None else
                   {'kind': 'glob', 'matched': [gui_focus._head(pattern, _within(chars, PATTERN_CHARS)) for pattern in matched[:MATCHED_MAX]],
                    'matchedTotal': len(matched)}}


def _reached_file_row(artifact, found, chars, most=BINDINGS_MAX):
    """One file of a list of the reach: its bindings to the Nodes of the list (`found`: [(gui_reach.Entry, binding)]).

    Confirmed first, then the Node's key and ID, the relation in the order of Focus's code groups and the unit name
    (the whole file first); at most `most` (BINDINGS_MAX, or a step of BINDING_STEPS when the page is cut so far),
    `bindingTotal` counts every one. Never a line, a locator or content.
    """
    units = {unit['id']: unit['name'] for unit in artifact.get('units', ())}
    relations = gui_focus.CODE_RELATIONS
    named = [(entry, binding, units.get(binding.get('unitId'))) for entry, binding in found]
    named.sort(key=lambda item: (item[1]['status'] != 'confirmed', item[0].node['key'], item[0].node['id'],
                                 relations.index(item[1]['relation']) if item[1]['relation'] in relations else len(relations),
                                 item[2] is not None, item[2] or ''))
    return {'id': artifact['id'], 'path': gui_focus._tail(artifact['path'], _within(chars, PATH_CHARS)),
            'condition': artifact.get('condition', {}).get('state'),
            'bindings': [{'relation': binding['relation'], 'status': binding['status'],
                          'unit': None if unit is None else gui_focus._head(unit, _within(chars, UNIT_CHARS)),
                          'node': {'id': entry.node['id'], 'key': gui_focus._head(entry.node['key'], KEY_CHARS), 'layer': entry.node['layer']}}
                         for entry, binding, unit in named[:most]],
            'bindingTotal': len(found), 'why': {'kind': 'bound', 'nodes': len({entry.node['id'] for entry, _ in found})}}


def _record_row(entry):
    hint = entry.get('hint') or {}
    key, layer = hint.get('key'), hint.get('layer')
    return {'entity': entry['entity'], 'id': gui_focus._head(entry['id'], ID_CHARS), 'path': entry['path'], 'cause': entry['cause'],
            'key': gui_focus._head(key, KEY_CHARS) if isinstance(key, str) else None, 'layer': layer if layer in LAYERS else None,
            'why': {'kind': 'record', 'errors': len(entry.get('errors') or ())}}


# --- kind `ids`: what the Overview's items list -------------------------------------------------------

def _stale(run):
    return run['outcome'] != 'passed' or run['freshness'] != 'current'


def overview_items(data):
    """{item: its entries} for the items of kind `ids` that are read from the figures of /api/overview.

    The rules are the server's alone: GET /api/overview counts each item by them (`items`) and the list of
    kind `ids` lists its entries, so a count of the Overview and the total of the list it opens are one rule.
    The cases they are held to are `items.cases` of the contract file. An entry is a Node of the figures, or
    a finding of Core's quality report.
    """
    features = data['traces']['features']
    checked = data['implementation']['testRuns'] is not None  # None: Core could not read the test runs
    tested = [feature for feature in features if feature['verifies']]
    findings = data['quality']['findings']
    return {'noTests': [feature for feature in features if not feature['verifies']],
            'noRun': [feature for feature in tested if not feature.get('latestTestRun')] if checked else [],
            'badRuns': [feature for feature in tested if feature.get('latestTestRun') and _stale(feature['latestTestRun'])] if checked else [],
            'runsUnchecked': [] if checked else tested,
            'noCode': [node for node in data['implementation']['nodes'] if node['implementationLayer'] and not node['implements']],
            'isolated': data['relations']['isolated'],
            'disputed': data.get('conflicts', {}).get('nodes', []),  # Nodes that open conflict records name
            'withoutSchema': data['contentSchemas']['nodes'],
            'quality': [finding for finding in findings if finding['severity'] == 'warning'],
            'findings': list(findings)}


def _changed(ctx, change_id):
    """(trigger Node ID or None, Node IDs) a ChangeSet names: its trigger, then the Nodes of its operations, as the history lists them."""
    with gui_api._history(ctx) as history:
        offset, item = 0, None
        while item is None:
            page = history.list_changes(limit=100, offset=offset)
            item = next((entry for entry in page['items'] if entry['changeSetId'] == change_id), None)
            if item is None and not page['hasMore']:
                raise HistoryError('UNKNOWN_CHANGESET', f'unknown ChangeSet: {change_id}')
            offset += 100
    return changed_ids(item)


def changed_ids(item):
    """(trigger Node ID or None, Node IDs) of a ChangeSet as the history lists it: its trigger when that is a Node, then the Nodes of its operations, each once.

    The server alone holds this rule (the page draws the rows it is sent); `items.changes` of home-contract.json holds it.
    """
    trigger = item.get('trigger') or {}
    first = trigger.get('targetId') if trigger.get('entity') == 'node' else None
    return first, list(dict.fromkeys([*([first] if first else []), *(op['targetId'] for op in item['operations'] if op['entity'] == 'node')]))


def document_nodes(source, map_nodes, row=None):
    """[(Node ID, exact)] of a file of the source map: its exact and approximate Nodes that the map has, each once; those of layer `row` when one is given.

    The server alone holds this rule (the page draws the rows it is sent); `items.documents` of home-contract.json holds it.
    """
    exact = set(source['exactNodeIds'])
    return [(node_id, node_id in exact) for node_id in dict.fromkeys([*source['exactNodeIds'], *source['approxNodeIds']])
            if node_id in map_nodes and row in (None, map_nodes[node_id]['layer'])]


def _ids(ctx, cache, index, query, overview, bulk, bulk_cache):
    """(entries, command, field, source) of one item of kind `ids`; an entry is (Node, why).

    `source` is the file of the source map that item `document` lists the Nodes of, None for every other item.
    """
    nodes = index.query.nodes
    order = lambda entry: (entry[0]['layer'], entry[0]['key'], entry[0]['id'])  # noqa: E731
    item = query['item']
    if item == 'document':
        if bulk is None:
            raise ValueError('item document needs a server started with --ledger and --index')
        data, _ = gui_overview.bulk_source_map(ctx, bulk, bulk_cache if bulk_cache is not None else gui_overview.BulkCache())
        source = next((file for file in data['files'] if file['fileId'] == query['file']), None)
        if source is None:
            raise NotFoundError(f'unknown file {query["file"]}')
        found = [(nodes[node_id], {'kind': 'source', 'exact': exact})
                 for node_id, exact in document_nodes(source, data['nodes'], query['row']) if node_id in nodes]
        return sorted(found, key=order), None, None, source
    if item == 'change':
        trigger, changed = _changed(ctx, query['change'])
        found = [(nodes[node_id], {'kind': 'change', 'trigger': node_id == trigger}) for node_id in changed if node_id in nodes]
        return sorted(found, key=order), None, None, None
    data, _ = (overview if overview is not None else gui_overview.OverviewCache()).display(ctx, options())
    entries = overview_items(data)[item]
    if item in FINDING_ITEMS:
        found = [(nodes[finding['nodeIds'][0]], {'kind': 'finding', 'rule': finding['ruleId'], 'nodes': len(finding['nodeIds'])}, finding)
                 for finding in entries if finding['nodeIds'] and finding['nodeIds'][0] in nodes]
        found.sort(key=lambda entry: (*order(entry), entry[2]['ruleId'], entry[2]['targetId'], entry[2]['path']))
        reported = data['quality']['status'] == 'reported'
        field = 'summary.findingCounts.warning' if item == 'quality' else 'findings'
        return [entry[:2] for entry in found], ('quality',) if reported else None, field if reported else None, None
    return sorted(((nodes[entry['id']], {'kind': 'item'}) for entry in entries if entry['id'] in nodes), key=order), None, None, None


# --- GET /api/find ------------------------------------------------------------------------------------

def _title(kind, query):
    if kind == 'nodes':
        return 'nodes.cell' if query['col'] else 'nodes.bar' if query['mark'] else 'nodes.layer' if query['row'] else 'nodes.all'
    if kind == 'suggested':
        return 'suggested.cell' if query['col'] else 'suggested.layer' if query['row'] else 'suggested.all'
    if kind == 'reach':
        return f'reach.{query["dir"]}.{query["mark"] or "all"}'
    if kind in LEDGER_KINDS:
        from . import source as gui_source
        return gui_source.list_title(kind, query)
    if kind == HISTORY_KIND:
        from . import history as gui_history
        return gui_history.changes_title(query)
    name = {'features': 'code', 'rules': 'judgement', 'files': 'judgement', 'gaps': 'gap', 'ids': 'item', 'workflows': 'breaks'}.get(kind)
    return f'{kind}.{query[name] or "all"}' if name else f'{kind}.all'


def _checked(kind, given):
    """The arguments of one kind, each of its fixed list, None for one that was not given. Nothing of the model is read."""
    query = {name: given.get(name) for name in KIND_ARGS[kind]}
    choice = gui_api._choice
    if 'row' in query:
        choice(query['row'], LAYERS, 'row')
    if 'col' in query:
        choice(query['col'], HOME_COLUMNS, 'col')
        if query['col'] and not query['row']:
            raise ValueError('col needs row')
    if kind == 'nodes':
        choice(query['mark'], MARKS, 'mark')
        if query['mark'] and not query['row']:
            raise ValueError('mark needs row')
        if query['col'] and not query['mark']:
            raise ValueError('col needs mark: one of ' + ', '.join(MARKS))
        if query['mark'] == 'none' and query['col'] and query['col'] not in gui_focus.EXPECTATIONS:
            raise ValueError(f'mark none is counted only where Core expects the relation: no cell of column {query["col"]} has it')
    elif kind == 'features':
        choice(query['code'], CODES, 'code')
    elif kind == 'rules':
        choice(query['judgement'], RULE_JUDGEMENTS, 'judgement')
    elif kind == 'gaps':
        choice(query['gap'], GAPS, 'gap')
    elif kind == 'workflows':
        choice(query['breaks'], BREAKS, 'breaks')
    elif kind == 'reach':
        if not query['node'] or not NODE_ID.fullmatch(query['node']):
            raise ValueError('node is required: a Node ID')
        gui_focus._required(query['dir'], gui_reach.DIRS, 'dir')
        choice(query['layer'], LAYERS, 'layer')
        choice(query['mark'], gui_reach.MARKS, 'mark')
    elif kind == 'files':
        choice(query['judgement'], FILE_JUDGEMENTS, 'judgement')
        if not query['rule'] or not NODE_ID.fullmatch(query['rule']):
            raise ValueError('rule is required: a Node ID')
    elif kind == 'ids':
        gui_focus._required(query['item'], ITEMS, 'item')
        needs, takes = ITEM_ARGS.get(query['item'], ((), ()))
        for name in ('file', 'row', 'change'):
            if query[name] and name not in (*needs, *takes):
                raise ValueError(f'item {query["item"]} does not take {name}')
            if not query[name] and name in needs:
                raise ValueError(f'item {query["item"]} needs {name}')
        if query['file'] and not FILE_ID.fullmatch(query['file']):
            raise ValueError('file must be a file ID of the source map')
        if query['change'] and not NODE_ID.fullmatch(query['change']):
            raise ValueError('change must be a ChangeSet ID')
    elif kind in LEDGER_KINDS:
        from . import source as gui_source
        gui_source.checked(kind, query)
    elif kind == HISTORY_KIND:
        choice(query['every'], ('true',), 'every')
        if query['node'] and not NODE_ID.fullmatch(query['node']):
            raise ValueError('node must be a Node ID')
        if query['every'] and query['node']:
            raise ValueError('every and node are not given together: the list of a Node holds every entry that names it')
    return query


def find_list(ctx, arguments, overview=None, bulk=None, bulk_cache=None):
    """GET /api/find: {result: {kind, query, total, offset, limit, cut, head: {title, cli, field, subject}, rows}, gui}.

    `arguments` holds the query fields of FIND_ARGS (None or empty: not given). `kind` picks the list;
    an argument of another kind is refused. `suggested_edges` is answered by gui_review.find_payload with
    the arguments it always took, and as always it reads no other field. `rows` are `limit` rows (PAGE at most) from `offset` of a list in a
    fixed order; `total` counts every row. `head.cli` is the one command that prints `total` (at
    `head.field` of its JSON output; `''` when the output is the list itself), or None when no command
    does. `head.subject` names what the list is a list of where its arguments name that by an ID alone:
    the Node of `files` and of `reach` ({kind: node, id, key, title, layer}) and the document of `ids`
    with item `document` ({kind: document, id, path}); None for
    every other list (a ChangeSet is named by its ID, a cell by its row, column and mark). Its texts
    are cut as the rows' are. `overview`, `bulk` and `bulk_cache` are the server's OverviewCache, its
    (ledger path, index path[, --root folder]) or None, and its BulkCache.
    """
    given = {name: value for name, value in arguments.items() if value not in (None, '')}
    kind = given.get('kind')
    if kind not in (REVIEW_KIND, *KINDS):
        raise ValueError(f'kind must be one of: {", ".join((REVIEW_KIND, *KINDS))}')
    if kind == REVIEW_KIND:  # as before the other kinds came: it reads its own arguments and no other field
        return gui_review.find_payload(ctx, *(arguments.get(name) for name in gui_review.FIND_ARGS))
    takes = (*KIND_ARGS[kind], *PAGING)
    for name in given:
        if name != 'kind' and name not in takes:
            raise ValueError(f'kind {kind} does not take {name}; it takes: {", ".join(takes)}')
    query = _checked(kind, given)
    offset = gui_api.integer(given.get('offset'), 'offset', 0, 10 ** 9, 0)
    limit = gui_api.integer(given.get('limit'), 'limit', 1, PAGE, PAGE)
    if kind in (*LEDGER_KINDS, HISTORY_KIND):
        return _of_one_snapshot(ctx, _source_page, kind, query, offset, limit, bulk,
                                stamp=lambda answer: (answer['gui']['generation'], answer['gui']['snapshotHash']))
    return _of_one_snapshot(ctx, _page, kind, query, offset, limit, overview, bulk, bulk_cache)


def _source_page(ctx, started, kind, query, offset, limit, bulk):
    """A page of the lists of the ledger and the history (LEDGER_KINDS, HISTORY_KIND): their rows are gui_source's and gui_history's, the page and its cut are this module's.

    `head.unavailable` is None, or why a list of the ledger has no rows ({state, cli, error}: no ledger, or
    one that cannot be read); its `total` is None then. The HomeIndex is not read.
    """
    from . import history as gui_history
    from . import source as gui_source
    cache = ctx.cache.current()
    title = _title(kind, query)
    unavailable = subject = None
    if kind == HISTORY_KIND:
        entries, command, field, built = gui_history.changes_entries(ctx, query)
        build = lambda entry, chars: gui_history.change_row(*entry, chars)  # noqa: E731
        node = cache.query.nodes.get(query['node']) if query['node'] else None
        if node is not None:
            def subject(chars):
                return {'kind': 'node', 'id': node['id'], 'key': gui_focus._head(node['key'], KEY_CHARS), 'title': gui_focus._head(node['title'], chars),
                        'layer': node['layer']}
    else:
        entries, build, command, field, subject, unavailable, built = gui_source.list_entries(ctx, cache, bulk, kind, query)
    cli = ctx.cli(*command) if command else None
    chosen = (entries or [])[offset:offset + limit]
    gui = lambda: {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cached': not built,  # noqa: E731
                   'elapsedMs': round((time.perf_counter() - started) * 1000, 1)}
    for chars in (None, *gui_focus.CUT_CHARS):
        answer = {'result': {'kind': kind, 'query': query, 'total': None if entries is None else len(entries), 'offset': offset, 'limit': limit,
                             'cut': list_cut(chars),
                             'head': {'title': title, 'cli': cli, 'field': field, 'subject': subject(chars) if subject else None, 'unavailable': unavailable},
                             'rows': [build(entry, chars) for entry in chosen]},
                  'gui': {**gui(), 'elapsedMs': 0.0}}
        if len(gui_api.json_body(answer)) + gui_focus.ELAPSED_ROOM <= LIST_BYTES:
            break
    else:
        raise RuntimeError(f'a page of {kind} with its texts cut is over {LIST_BYTES} bytes')
    answer['gui'] = gui()
    return answer


def _page(ctx, started, kind, query, offset, limit, overview, bulk, bulk_cache):
    cache = ctx.cache.current()
    index = home_index(ctx).current(ctx, cache)
    command = field = subject = None
    if kind in ('nodes', 'suggested', 'features', 'workflows', 'gaps'):
        row, col, mark = (query.get(name) for name in ('row', 'col', 'mark'))
        if mark == 'none' and col and row not in index.expects[col]:
            raise ValueError(f'mark none is counted only where Core expects the relation: no cell {row}/{col} has it')
        entries = index.members(kind, **query)
        layer = FEATURE_LAYER if kind == 'features' else WORKFLOW_LAYER if kind == 'workflows' else row if kind == 'nodes' and not (col or mark) else None
        if kind == 'nodes' and not (row or col or mark):
            command, field = ('list', '--summary', '--limit', 1), 'total'
        elif layer and not query.get('code') and not query.get('breaks'):
            command, field = ('list', '--layer', layer, '--summary', '--limit', 1), 'total'
        shown = 'suggested' if kind == 'suggested' else mark

        def build(node, chars):
            if kind == 'features':
                why = _bindings_why(index, node, 'implements', chars)
            elif col:
                why = _cell_why(index, node, col, shown, chars)
            elif kind == 'workflows':
                why = {'kind': 'breaks' if query['breaks'] else 'layer'}
            else:
                why = {'kind': 'marks'} if kind in ('gaps', 'suggested') or mark else {'kind': 'layer'}
            more = ({'review': gui_focus.review_entry(index.focus, node['id'])} if kind == 'suggested' else
                    {'reach': index.reach.workflow_numbers()[node['id']]} if kind == 'workflows' else {})
            return _node_row(index, node, why, chars, **more)
    elif kind == 'rules':
        entries = index.rule_nodes(query['judgement'])
        if not query['judgement'] and not index.refused:
            command, field = ('rules',), 'summary.rules'

        def build(node, chars):
            found = index.rule_files(node['id'])
            why = {'kind': 'scope', 'patterns': len(found['patterns']), 'issues': len(found['scopeIssues']), 'deviating': index.deviating.get(node['id'], 0)}
            return _node_row(index, node, why, chars, status=found['status'], coverage=found['coverage'])
    elif kind == 'files':
        found = index.rule_files(query['rule'])  # an unknown ID is NotFoundError, a broken record BrokenRecordError, as every Node read
        judgement = query['judgement']
        entries = found['boundOutsideScope'] if judgement == OUTSIDE else [entry for entry in found['files'] if judgement in (None, entry['judgement'])]
        if not index.refused:
            command = ('rules', query['rule'])
            field = 'coverage.' + ('boundOutsideScope' if judgement == OUTSIDE else judgement or 'inScope')

        rule = index.query.nodes[query['rule']]

        def subject(chars):
            return {'kind': 'node', 'id': rule['id'], 'key': gui_focus._head(rule['key'], KEY_CHARS), 'title': gui_focus._head(rule['title'], chars),
                    'layer': rule['layer']}

        def build(entry, chars):
            return _file_row(index, query['rule'], entry, chars)
    elif kind == 'reach':
        reach = index.reach.reach(query['node'], query['dir'])  # an unknown ID is NotFoundError, a broken record BrokenRecordError
        mark = query['mark']
        entries = reach.members(query['layer'], mark)
        if query['dir'] == 'down' and not query['layer'] and mark in (None, 'confirmed'):
            # `inspan impact` prints the list itself, or {items, incomplete} when Core reports records around it it could not read.
            command = ('impact', query['node'], *(() if mark else ('--include-suggested',)))
            field = 'items' if cache.query.incomplete([query['node'], *(entry.node['id'] for entry in entries)]) else ''
        target = index.query.nodes[query['node']]

        def subject(chars):
            return {'kind': 'node', 'id': target['id'], 'key': gui_focus._head(target['key'], KEY_CHARS), 'title': gui_focus._head(target['title'], chars),
                    'layer': target['layer']}

        def build(entry, chars, most=BINDINGS_MAX):
            if mark == 'files':
                return _reached_file_row(*entry, chars, most)
            return (gui_reach.break_row if mark == 'breaks' else gui_reach.reached_row)(reach, entry, chars)
    elif kind == 'broken':
        entries = index.broken
        if index.repair_lists_broken:
            command, field = ('repair', '--check'), 'records'

        def build(entry, chars):
            return _record_row(entry)
    else:
        entries, command, field, source = _ids(ctx, cache, index, query, overview, bulk, bulk_cache)
        if source is not None:
            def subject(chars):
                return {'kind': 'document', 'id': source['fileId'], 'path': gui_focus._tail(source['path'], _within(chars, PATH_CHARS))}

        def build(entry, chars):
            return _node_row(index, entry[0], entry[1], chars)
    title, cli = _title(kind, query), ctx.cli(*command) if command else None
    chosen = entries[offset:offset + limit]
    # (chars, bindings a row carries; None: as always) in the order they are tried: the texts first, then the bindings of a row of the files of a reach.
    fewer = BINDING_STEPS if kind == 'reach' and query['mark'] == 'files' else ()
    for chars, most in (*((chars, None) for chars in (None, *gui_focus.CUT_CHARS)), *((gui_focus.CUT_CHARS[-1], most) for most in fewer)):
        # Sized with the shortest time there is; ELAPSED_ROOM keeps the bytes the real one may need.
        answer = {'result': {'kind': kind, 'query': query, 'total': len(entries), 'offset': offset, 'limit': limit,
                             'cut': list_cut(chars, most),
                             'head': {'title': title, 'cli': cli, 'field': field, 'subject': subject(chars) if subject else None},
                             'rows': [build(entry, chars) if most is None else build(entry, chars, most) for entry in chosen]},
                  'gui': {**_gui(cache, index, started), 'elapsedMs': 0.0}}
        if len(gui_api.json_body(answer)) + gui_focus.ELAPSED_ROOM <= LIST_BYTES:
            break
    else:
        raise RuntimeError(f'a page of {kind} with its texts{" and bindings" if fewer else ""} cut is over {LIST_BYTES} bytes')
    answer['gui'] = _gui(cache, index, started)
    return answer
