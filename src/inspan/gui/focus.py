"""Focus, read side: the connections of one Node, one step away, in groups.

Two GET payloads: `focus_node` (GET /api/focus/node/{id}: the target, its verdict line, and its
neighbour groups with at most GROUP_ROWS rows each) and `focus_group` (GET /api/focus/node/{id}/group:
every row of one group, PAGE rows a page, at most gui_find.LIST_BYTES bytes). Nothing here writes, and
nothing is read but the snapshot the server's ModelCache holds: no work folder, no ledger, no file of
the application.

Direction. For depends_on, implements, verifies and constrained_by the Edge's `from` rests on its `to`
(a change of `to` reaches `from`: `ModelQuery.impact`). Side `up` of a Node holds the Edges it is the
`from` of, by the layer of `to`; side `down` the Edges it is the `to` of, by the layer of `from`, and
after them its code groups: the bindings of registered files that name the Node, by relation. A
related_to Edge has no direction: all of a Node's are one group, `related_to`, on side `up`.

What is not a connection is in no group and is counted in `left`: rejected Edges, Edges from a Node to
itself, detached Edges and broken Edge records (`ModelQuery.incomplete`), and how many Artifact records
of the snapshot cannot be read (their bindings cannot be counted).

The marks of the verdict line follow Core, not a rule of the GUI: `isolated` is the overview's rule
(design_overview: no Edge that is not rejected touches the Node), `suggestedOnly` the quality finding
`node.suggested_only` (design_quality), and `missing` the two expectations Core defines, judged by
Core's `implementation_check.node_coverage` (CONFIRMED_ONLY): a Node of a Config `implementation.layers`
layer without a confirmed implements binding, an L6 Node without a verifies binding (a confirmed one in
a managed project, Config `implementation.managed`: `confirmed_only`). A file that carries a `condition`
(dead or stale) is not code or tests for its Nodes in Core, so it meets no expectation here either.
`disputed` counts the open conflict records (`content.x-conflicts`) that name the Node, as the anchor or in their
`nodeIds` (conflict_record.conflict_index: a deprecated anchor's records are left out), as open-items reads them.

The answer of `focus_node` is at most FOCUS_BYTES bytes as the server sends it. When the whole rows do
not fit, texts are shortened first and rows left out after that (`_Fitting`); counts are never cut, and
`cut` says what was. The folder tree of a code group is built once a request; each number of rows
tried only picks its rows from that tree again. A page of `focus_group` is at most gui_find.LIST_BYTES
bytes, as a page of the sibling group routes is: it gives every row whole, but for a file row's
`nodePath` (the part of the Node its binding names), which keeps the last NODE_PATH_CHARS characters
when it is longer; only when the page does not fit are its texts cut by the steps of CUT_CHARS (a
title or a unit keeps its start, a path its end), and `cut` says to what.

`FocusIndex` is everything kept between requests: the Edges of each Node by side and group, the
bindings of each Node by relation, and the sets the marks are read from. It is built by the first
Focus request of a model snapshot (one pass over the Edges, one over the Artifacts and Core's
node_coverage) and thrown away when `ModelCache.generation` or the snapshot hash changes, as
gui_review.ReviewIndex and gui_search.SearchIndex are. Home and the lists (gui_find) read the same
index and build it when they are asked first; no other route builds or reads it. Rows are put in
order for the one Node asked about, on each request. The server serializes requests with CORE_GATE,
so the index needs no lock.
"""
import time

from ..core.inferred_record import standing, open_inferred

from . import api as gui_api
from ..core.conflict_record import conflict_index, open_count
from ..core.query import LAYERS
from ..code.implementation_check import DEFAULT_LAYERS, EXPECTED, SPEC_LAYER, binding_counts, node_coverage

FOCUS_BYTES = 16384  # bytes the body of GET /api/focus/node/{id} has at most
GROUP_ROWS = 6  # rows one group carries in that answer at most
PAGE = 50  # rows one page of an expanded group carries at most
KEY_CHARS = 40  # characters of a Node key or type either answer carries (Core's schema sets no length for them)
NODE_PATH_CHARS = 120  # characters of a binding's nodePath a file row of the group route carries (the schema sets no length for it)
CUT_CHARS = (48, 32, 24, 20, 16)  # characters a row's title or a folder row's path is shortened to, tried in this order
ELLIPSIS = '…'  # ends a shortened title, key or type; starts a shortened path or nodePath
ELAPSED_ROOM = 16  # bytes kept free for the digits of gui.elapsedMs, which is known only after the answer was sized
SIDES = ('up', 'down')
RELATED = 'related_to'
CODE_RELATIONS = ('deviates', 'implements', 'verifies', 'follows', 'consumes')  # the order of the code groups
VERDICT_RELATIONS = ('implements', 'verifies', 'follows', 'deviates')  # the order of the verdict line
EXPECTATIONS = EXPECTED  # the code Core can expect of a Node
VERIFIED_LAYER = SPEC_LAYER  # the layer whose Nodes Core expects test code of
CONFIRMED_ONLY = ('implements',)  # the expectations a suggested binding does not meet (node_coverage)
STATUSES = ('confirmed', 'suggested')  # what a connection can be; confirmed rows come first
GROUPS = {'up': (*LAYERS, RELATED), 'down': (*LAYERS, *CODE_RELATIONS)}  # the groups of each side, in order
TARGET = ('id', 'key', 'title', 'layer', 'type', 'lifecycle')
GROUP_ARGS = ('side', 'group', 'offset', 'limit')  # the query arguments of the group route, in the order `focus_group` takes them


def confirmed_only(config):
    """The `confirmed_only` of Core's node_coverage for this project: CONFIRMED_ONLY, or True in a managed project
    (Config `implementation.managed`), where a suggested binding meets no expectation, as implementation-check and
    open-items judge it."""
    settings = config.get('implementation', {}) if isinstance(config, dict) else {}
    return True if isinstance(settings, dict) and isinstance(settings.get('managed'), dict) else CONFIRMED_ONLY


def implementation_layers(config):
    """Config `implementation.layers` as Core reads it (design_overview, implementation_check): the default when it is not set."""
    settings = config.get('implementation', {}) if isinstance(config, dict) else {}
    layers = settings.get('layers', DEFAULT_LAYERS) if isinstance(settings, dict) else DEFAULT_LAYERS
    return tuple(layers) if isinstance(layers, (list, tuple)) else DEFAULT_LAYERS


class _Folder:
    """A folder of the tree of `folder_tree`, or a file (a leaf: no children); the counts are of everything below it."""

    __slots__ = ('path', 'leaf', 'children', 'files', 'confirmed', 'suggested')

    def __init__(self, path, leaf=False):
        self.path, self.leaf, self.children = path, leaf, {}
        self.files = self.confirmed = self.suggested = 0

    def merged(self):
        """This folder, or the one child it has, followed down: a chain of single children is one row."""
        found = self
        while len(found.children) == 1:
            found = next(iter(found.children.values()))
        return found


def _folder_row(path, parts, rest=False):
    return {'path': path, 'files': sum(part.files for part in parts), 'confirmed': sum(part.confirmed for part in parts),
            'suggested': sum(part.suggested for part in parts), 'rest': rest}


def folder_groups(items, most):
    """At most `most` rows {path, files, confirmed, suggested, rest} that between them hold every file of `items`.

    `items` are bindings as (path, status) pairs; `files` counts distinct paths, `confirmed` and
    `suggested` count bindings. The page's groups.mjs follows the same rule, and both are held to the
    cases `folders` of the contract file (static/tests/focus-contract.json):

    1. Paths are split at `/` only, as the model holds them. A folder and a file of one name are two children.
    2. A chain of single children is one row, named by its deepest part: a row of one file is the file.
    3. Start with one row, the whole tree. While there are fewer than `most` rows, open the row with the
       most files that can be opened (a folder that is not a rest row and was not set aside; ties by
       path) into its children. When they all fit they replace it. Otherwise the children of 2 or more
       files are kept, largest first (ties by path), as many as fit beside one rest row, and every other
       child goes into that rest row (path: the folder; `rest`: true). When no child has 2 files the row
       is set aside and stays whole.
    4. Rows that are not rest come first, by files descending, then path; rest rows after them, by path.

    Paths compare by Unicode code point (Python's string order), never by the machine's path rules.
    It is `tree_rows(folder_tree(items), most)`: a caller that tries several numbers of rows for one
    list builds the tree once and picks the rows of each number from it.
    """
    return tree_rows(folder_tree(items), most)


def folder_tree(items):
    """The tree of `folder_groups` (rules 1 and 2): the root `_Folder` of the (path, status) pairs `items`.

    `tree_rows` only reads it, so one tree serves every number of rows.
    """
    root = _Folder('')
    for path, status in items:
        parts = path.split('/')
        trail = [root]
        for depth, part in enumerate(parts):
            leaf = depth == len(parts) - 1
            children = trail[-1].children
            if (part, leaf) not in children:
                children[(part, leaf)] = _Folder('/'.join(parts[:depth + 1]), leaf)
            trail.append(children[(part, leaf)])
        new = not (trail[-1].confirmed or trail[-1].suggested)
        for folder in trail:
            folder.files += new
            if status == 'confirmed':
                folder.confirmed += 1
            else:
                folder.suggested += 1
    return root


def tree_rows(root, most):
    """The rows of `folder_groups` (rules 3 and 4) for at most `most` rows, picked from the tree `folder_tree` built.

    The tree is not changed: every list here is a new one, so the same tree gives the same rows each time.
    """
    if most < 1 or not root.files:
        return []
    rows = [root.merged()]  # the folders and files that have a row of their own
    rests, aside = [], set()  # (folder, the children its rest row holds); the folders that stay whole
    while len(rows) + len(rests) < most:
        openable = [row for row in rows if not row.leaf and row.path not in aside]
        if not openable:
            break
        target = min(openable, key=lambda row: (-row.files, row.path))
        children = [child.merged() for child in target.children.values()]
        room = most - len(rows) - len(rests) + 1  # rows the children of `target` can take
        if len(children) <= room:
            kept = children
        else:
            kept = sorted((child for child in children if child.files >= 2), key=lambda child: (-child.files, child.path))[:room - 1]
            if not kept:
                aside.add(target.path)
                continue
            rests.append((target, [child for child in children if child not in kept]))
        rows.remove(target)
        rows.extend(kept)
    return ([_folder_row(row.path, [row]) for row in sorted(rows, key=lambda row: (-row.files, row.path))] +
            [_folder_row(folder.path, parts, True) for folder, parts in sorted(rests, key=lambda rest: rest[0].path)])


class FocusIndex:
    """What the Focus routes keep of one model snapshot (see the module text for what is built when).

    `edges` holds the Edges of each (Node, side, group key), `bindings` the (Artifact, place of the
    binding in its record) of each (Node, relation); neither is in row order. `rejected` and `selfs`
    count, by Node, the Edges that are in no group. `touched`, `connected` and `suggested` are the sets
    the marks `isolated` and `suggestedOnly` are read from, filled by the rules of design_overview and
    design_quality. `coverage` is Core's node_coverage of the snapshot, which `expects` and `missing` are
    read from. `unreadable` is the number of broken Artifact records.
    """

    def __init__(self):
        self.stamp = None
        self.built = False  # whether this request built the index (`gui.cached` is its opposite)
        self.query = None
        self.edges, self.bindings, self.rejected, self.selfs = {}, {}, {}, {}
        self.touched, self.connected, self.suggested = set(), set(), set()
        self.layers, self.coverage, self.unreadable = DEFAULT_LAYERS, {}, 0
        self.conflicts = {}

    def current(self, cache):
        stamp = (cache.generation, cache.snapshot_hash)
        self.built = False
        if self.stamp != stamp:
            self.stamp = None  # a build that fails half way leaves no table behind
            self._build(cache.query)
            self.stamp, self.built = stamp, True
        return self

    def _build(self, query):
        self.query = query
        nodes = query.nodes
        self.edges, self.bindings, self.rejected, self.selfs = {}, {}, {}, {}
        self.touched, self.connected, self.suggested = set(), set(), set()
        active = {node_id for node_id, node in nodes.items() if node['lifecycle'] != 'deprecated'}
        for edge in query.edges.values():
            start, end, status = edge['from'], edge['to'], edge['status']
            if status == 'rejected':
                for node_id in {start, end}:
                    self.rejected[node_id] = self.rejected.get(node_id, 0) + 1
                continue
            self.touched.update((start, end))
            if start in active and end in active:
                (self.connected if status == 'confirmed' else self.suggested).update((start, end))
            if start == end:
                self.selfs[start] = self.selfs.get(start, 0) + 1
            elif edge['type'] == RELATED:
                self.edges.setdefault((start, 'up', RELATED), []).append(edge)
                self.edges.setdefault((end, 'up', RELATED), []).append(edge)
            else:
                self.edges.setdefault((start, 'up', nodes[end]['layer']), []).append(edge)
                self.edges.setdefault((end, 'down', nodes[start]['layer']), []).append(edge)
        for artifact in query.artifacts.values():
            for at, binding in enumerate(artifact['bindings']):
                self.bindings.setdefault((binding['nodeId'], binding['relation']), []).append((artifact, at))
                if binding['status'] == 'confirmed' and binding['nodeId'] in active:
                    self.connected.add(binding['nodeId'])
        self.layers = implementation_layers(query.config)
        self.coverage = node_coverage(query, self.layers, confirmed_only=confirmed_only(query.config))
        self.unreadable = sum(1 for entry in query.broken if entry['entity'] == 'artifact')
        self.conflicts = conflict_index(nodes)

    def node_rows(self, node_id, side, key):
        """(Edge, the Node at its other end) of one group of Nodes, in row order.

        Confirmed before suggested, then the neighbour's key and id, then the Edge's type and id.
        """
        nodes = self.query.nodes
        rows = [(edge, nodes[edge['to'] if edge['from'] == node_id else edge['from']])
                for edge in self.edges.get((node_id, side, key), ())]
        rows.sort(key=lambda row: (row[0]['status'] != 'confirmed', row[1]['key'], row[1]['id'], row[0]['type'], row[0]['id']))
        return rows

    def file_rows(self, node_id, relation):
        """(Artifact, binding, unit name or None) of one code group, in row order.

        Confirmed before suggested, then the path, the unit name (a binding of the whole file first),
        the Artifact's id, the binding's `nodePath` (a binding of the whole Node first) and last its
        place in the record. A binding is one (Node, relation, unit, nodePath) of its file, so the
        place decides only between rows that carry the same texts (two units of one name).
        """
        rows = []
        for artifact, at in self.bindings.get((node_id, relation), ()):
            binding = artifact['bindings'][at]
            unit = next((unit['name'] for unit in artifact.get('units', ()) if unit['id'] == binding.get('unitId')), None)
            rows.append((artifact, binding, unit, at))
        rows.sort(key=lambda row: (row[1]['status'] != 'confirmed', row[0]['path'], row[2] is not None, row[2] or '', row[0]['id'],
                                   'nodePath' in row[1], row[1].get('nodePath', ''), row[3]))
        return [row[:3] for row in rows]

    def groups(self, node_id):
        """{side: [(key, rows)]}: the groups of a Node that have a row, in the order of GROUPS, each in row order."""
        found = {side: [] for side in SIDES}
        for side in SIDES:
            for key in GROUPS[side]:
                rows = self.file_rows(node_id, key) if key in CODE_RELATIONS else self.node_rows(node_id, side, key)
                if rows:
                    found[side].append((key, rows))
        return found


def focus_index(ctx):
    index = getattr(ctx, 'focus_index', None)
    if index is None:
        index = ctx.focus_index = FocusIndex()
    return index


def _gui(cache, index, started):
    return {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cached': not index.built,
            'elapsedMs': round((time.perf_counter() - started) * 1000, 1)}


def _head(text, chars):
    """`text` within `chars` characters: its start and the mark when it is longer."""
    return text if chars is None or len(text) <= chars else text[:chars - 1] + ELLIPSIS


def _tail(text, chars):
    """`text` within `chars` characters: the mark and its end when it is longer (the end of a path says most)."""
    return text if chars is None or len(text) <= chars else ELLIPSIS + text[len(text) - chars + 1:]


def _node_row(edge, other, chars=None):
    return {'id': other['id'], 'key': _head(other['key'], KEY_CHARS), 'title': _head(other['title'], chars),
            'layer': other['layer'], 'type': edge['type'], 'status': edge['status']}


def _file_row(artifact, binding, unit, chars=None):
    """One binding as a row of an expanded code group: what tells it from every other binding of the group.

    A binding is one (Node, relation, unit, nodePath) of its file: the group fixes the first two, `unit` and
    `nodePath` are the other two. Never a line, a unit's locator or file content. `chars` (None: whole)
    cuts `path` and `nodePath` to their end and `unit` to its start; the page draws the rows of a cut page flat,
    not under folders a cut path no longer names (focus-rules.mjs pageRows).
    """
    node_path = binding.get('nodePath')
    return {'id': artifact['id'], 'path': _tail(artifact['path'], chars), 'unit': None if unit is None else _head(unit, chars),
            'relation': binding['relation'], 'status': binding['status'], 'condition': artifact.get('condition', {}).get('state'),
            'nodePath': None if node_path is None else _tail(node_path, NODE_PATH_CHARS if chars is None else min(chars, NODE_PATH_CHARS))}


def _counts(statuses):
    found = dict.fromkeys(STATUSES, 0)
    for status in statuses:
        found[status] += 1
    return found


def _node_group(key, rows):
    """A group of Nodes of the first answer without its rows: the counts, which are of every row of the group."""
    counts = _counts(edge['status'] for edge, _ in rows)
    types = {}
    for edge, _ in rows:
        types[edge['type']] = types.get(edge['type'], 0) + 1
    return {'key': key, 'kind': 'nodes', 'total': len(rows), **counts, 'line': 'solid' if counts['confirmed'] else 'dotted',
            'types': dict(sorted(types.items())), 'review': counts['suggested']}


def _code_group(key, rows):
    """A code group of the first answer without its folder rows: the counts of its bindings and of its distinct files."""
    counts = _counts(binding['status'] for _, binding, _ in rows)
    return {'key': key, 'kind': 'files', 'total': len(rows), 'files': len({artifact['path'] for artifact, _, _ in rows}), **counts,
            'line': 'solid' if counts['confirmed'] else 'dotted'}


def _code_tree(rows):
    """The folder tree of a code group of the first answer, which its folder rows (`tree_rows`) are picked from.

    The server makes the folder groups, here and nowhere else. The rows are made from all the files of the
    relation, so a Node with hundreds of files shows where they are; the other answer would be the
    first file rows, grouped by the page.
    """
    return folder_tree([(artifact['path'], binding['status']) for artifact, binding, _ in rows])


def counted_bindings(index, node_id, relation):
    """The bindings of one relation that count as a connection of the Node.

    For the two relations Core can expect (EXPECTATIONS) a file that carries a `condition` is not code or
    tests, so its bindings are left out; for the others every binding counts (Core's rule scope judges a
    dead or stale file too).
    """
    found = index.bindings.get((node_id, relation), ())
    if relation in EXPECTATIONS:
        found = [(artifact, at) for artifact, at in found if binding_counts(artifact, artifact['bindings'][at])]
    return [artifact['bindings'][at] for artifact, at in found]


def binding_status(index, node_id, relation):
    """`confirmed` when one counted binding of the relation is confirmed, `suggested` when all are suggested, None without any."""
    statuses = {binding['status'] for binding in counted_bindings(index, node_id, relation)}
    return 'confirmed' if 'confirmed' in statuses else 'suggested' if statuses else None


def marks(index, node):
    """The marks of one Node: {suggestedOnly, isolated, expects, missing, conditioned[, disputed]} (the module text says whose rules they are).

    Focus's verdict line and the lists of gui_find are both read from this function, so "isolated",
    "suggested only" and "lacks an expected connection" mean one thing on every screen.
    """
    node_id = node['id']
    covered = index.coverage[node_id]
    disputed = open_count(index.conflicts, node_id)
    return {'suggestedOnly': node_id in index.suggested and node_id not in index.connected,
            'isolated': node_id not in index.touched,
            'expects': dict(covered['expects']), 'missing': list(covered['missing']),
            'conditioned': sum(len(index.bindings.get((node_id, relation), ())) - len(counted_bindings(index, node_id, relation))
                               for relation in EXPECTATIONS),
            **({'disputed': disputed} if disputed else {})}  # only when above 0: an answer without one keeps its bytes


def review_entry(index, node_id):
    """{address, suggested}: the Review tab's address for one Node and how many suggested Edges its groups hold."""
    return {'address': f'#review/node/{node_id}',
            'suggested': sum(edge['status'] == 'suggested' for side in SIDES for key in GROUPS[side] if key not in CODE_RELATIONS
                             for edge in index.edges.get((node_id, side, key), ()))}


def _verdict(index, node, code):
    """The verdict line of `node`; `code` holds the rows of each code relation that has any."""
    return {'bindings': {relation: _counts(binding['status'] for _, binding, _ in code.get(relation, ()))
                         for relation in VERDICT_RELATIONS},
            **marks(index, node)}


def _left(index, node_id):
    incomplete = index.query.incomplete([node_id]) or {'detachedEdgeIds': (), 'brokenEdgeIds': ()}
    return {'rejected': index.rejected.get(node_id, 0), 'selfEdges': index.selfs.get(node_id, 0),
            'detached': len(incomplete['detachedEdgeIds']), 'brokenEdges': len(incomplete['brokenEdgeIds']),
            'unreadableFiles': index.unreadable}


class _Fitting:
    """The first answer of one Node while it is made to fit FOCUS_BYTES.

    `groups` holds, for each side, each group without its rows (its counts) beside the rows it shows
    the first of; `fixed` is what no step changes (target, verdict, review, left) and `gui` the `gui`
    part the answer is sized with.
    """

    def __init__(self, fixed, groups, gui):
        self.fixed, self.groups, self.gui = fixed, groups, gui
        self.trees = {}  # the folder tree of a code group: built once, however many numbers of rows are tried
        self.folders = {}  # the folder rows of a code group for a number of rows: made once, however many lengths of text are tried

    def folder_rows(self, key, rows, most):
        if (key, most) not in self.folders:
            if key not in self.trees:
                self.trees[key] = _code_tree(rows)
            self.folders[key, most] = tree_rows(self.trees[key], most)
        return self.folders[key, most]

    def longest(self, most):
        """The characters of the longest title or folder path of the answer with `most` rows a group."""
        found = 0
        for side in SIDES:
            for head, rows in self.groups[side]:
                texts = ([other['title'] for _, other in rows[:most]] if head['kind'] == 'nodes' else
                         [row['path'] for row in self.folder_rows(head['key'], rows, most)])
                found = max([found, *map(len, texts)])
        return found

    def build(self, most, chars):
        """The answer with at most `most` rows a group and texts of at most `chars` characters (None: whole)."""
        shown = {side: [] for side in SIDES}
        for side in SIDES:
            for head, rows in self.groups[side]:
                if head['kind'] == 'nodes':
                    part = {'rows': [_node_row(edge, other, chars) for edge, other in rows[:most]]}
                else:
                    part = {'folders': [{**row, 'path': _tail(row['path'], chars)} for row in self.folder_rows(head['key'], rows, most)]}
                shown[side].append({**head, **part})
        cut = None if most == GROUP_ROWS and chars is None else {'rows': most, 'chars': chars}
        return {'result': {'target': self.fixed['target'], 'verdict': self.fixed['verdict'], **shown,
                           'review': self.fixed['review'], 'left': self.fixed['left'], 'cut': cut},
                'gui': self.gui}

    def fitted(self):
        """The first answer that is within FOCUS_BYTES as the server sends it.

        The most rows are tried first, and for each number of rows the longest texts: whole, then each
        length of CUT_CHARS that shortens a text. Last comes an answer without rows, which holds the
        counts alone.
        """
        for most in range(GROUP_ROWS, -1, -1):
            longest = self.longest(most)
            for chars in (None, *CUT_CHARS):
                if chars is not None and chars >= longest:
                    continue  # no text is that long: this would be the answer with whole texts again
                answer = self.build(most, chars)
                if len(gui_api.json_body(answer)) + ELAPSED_ROOM <= FOCUS_BYTES:
                    return answer
        raise RuntimeError(f'a Focus answer without rows is over {FOCUS_BYTES} bytes')


def focus_node(ctx, node_id):
    """GET /api/focus/node/{id}: {result: {target, verdict, up, down, review, left, cut}, gui}.

    `up` and `down` list the groups that have a row, in the order of GROUPS. A group of Nodes carries
    {key, kind: nodes, total, confirmed, suggested, line, types, review, rows}, a code group {key,
    kind: files, total, files, confirmed, suggested, line, folders}. `review` is the Review tab's
    address for this Node and its number of suggested Edges; `cut` is None, or {rows, chars} when the
    answer was shortened to stay within FOCUS_BYTES. An unknown id is NotFoundError, a broken Node
    record BrokenRecordError, as every Node read.
    """
    started = time.perf_counter()
    cache = ctx.cache.current()
    node = cache.query.get_node(node_id)
    index = focus_index(ctx).current(cache)
    listed = index.groups(node_id)
    groups = {side: [((_code_group if key in CODE_RELATIONS else _node_group)(key, rows), rows) for key, rows in listed[side]]
              for side in SIDES}
    fixed = {'target': {'standing': standing(node), **{key: node[key] for key in TARGET}, 'key': _head(node['key'], KEY_CHARS), 'type': _head(node['type'], KEY_CHARS)},
             'verdict': _verdict(index, node, {key: rows for key, rows in listed['down'] if key in CODE_RELATIONS}),
             'review': review_entry(index, node_id),
             'left': _left(index, node_id)}
    # Sized with the shortest time there is; ELAPSED_ROOM keeps the bytes the real one may need.
    answer = _Fitting(fixed, groups, {**_gui(cache, index, started), 'elapsedMs': 0.0}).fitted()
    answer['gui'] = _gui(cache, index, started)
    return answer


def _required(value, allowed, name):
    if value is None or value == '':
        raise ValueError(f'{name} is required: one of {", ".join(allowed)}')
    return gui_api._choice(value, allowed, name)


def focus_group(ctx, node_id, side=None, group=None, offset=None, limit=None):
    """GET /api/focus/node/{id}/group: {result: {id, side, group, kind, total, offset, limit, cut, rows | files}, gui}.

    One group of `focus_node`, every row of it, in the same order, `limit` rows (PAGE at most) from
    `offset`. A group of Nodes has `rows` (as there, with the Edge's id and the whole title), a code
    group `files`: one row a binding, {id, path, unit, relation, status, condition, nodePath}, where
    `unit` is the name of the unit the binding names and `nodePath` the part of the Node it names (None:
    the whole Node; at most NODE_PATH_CHARS characters, the end of a longer one). Never a line, a
    locator or file content. The arguments are checked before the Node is looked up; a group the Node
    has nothing in answers with `total` 0. The page is at most gui_find.LIST_BYTES bytes as the server
    sends it: when the whole texts do not fit, they are cut by the steps of CUT_CHARS and `cut` is
    {chars} (None: nothing cut). Rows keep the order of their whole texts.
    """
    side = _required(side, SIDES, 'side')
    group = _required(group, GROUPS[side], 'group')
    offset = gui_api.integer(offset, 'offset', 0, 10 ** 9, 0)
    limit = gui_api.integer(limit, 'limit', 1, PAGE, PAGE)
    started = time.perf_counter()
    cache = ctx.cache.current()
    cache.query.get_node(node_id)
    index = focus_index(ctx).current(cache)
    # gui_find imports this module, so it is read here; LIST_BYTES is read on each call.
    from . import find as gui_find
    head = {'id': node_id, 'side': side, 'group': group}
    if group in CODE_RELATIONS:
        rows, kind, field = index.file_rows(node_id, group), 'files', 'files'

        def row(found, chars):
            return _file_row(*found, chars)
    else:
        rows, kind, field = index.node_rows(node_id, side, group), 'nodes', 'rows'

        def row(found, chars):
            edge, other = found
            return {**_node_row(edge, other, chars), 'edgeId': edge['id']}
    chosen = rows[offset:offset + limit]
    # Sized with the shortest time there is; ELAPSED_ROOM keeps the bytes the real one may need.
    sized = {**_gui(cache, index, started), 'elapsedMs': 0.0}
    for chars in (None, *CUT_CHARS):
        answer = {'result': {**head, 'kind': kind, 'total': len(rows), 'offset': offset, 'limit': limit,
                             'cut': gui_find.list_cut(chars), field: [row(found, chars) for found in chosen]}, 'gui': sized}
        if len(gui_api.json_body(answer)) + ELAPSED_ROOM <= gui_find.LIST_BYTES:
            break
    else:
        raise RuntimeError(f'a page of a Node group with its texts cut is over {gui_find.LIST_BYTES} bytes')
    answer['gui'] = _gui(cache, index, started)
    return answer
