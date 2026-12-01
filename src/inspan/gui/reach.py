"""The reach of one Node: what rests on it (`down`) and what it rests on (`up`), counted per layer.

Nothing here writes, and nothing is read but the snapshot the server's ModelCache holds. The two
searches are Core's, used as they are:

- `down` is `ModelQuery.impact_tree(id, include_suggested=True)`, the search behind `inspan impact <id>
  --include-suggested`: every Edge type but related_to, from an Edge's `to` back to its `from`, first
  over confirmed Edges, then over confirmed and suggested Edges together; a Node only the second pass
  finds has basis `suggested`. Rejected Edges are not followed; detached and broken Edge records are not
  Edges of the snapshot. A deprecated Node is reached like any other. The target is never in its reach.
- `up` is `design_overview.rests_on_reach(query, statuses)`, the search of the Overview's feature
  traces: asked with ('confirmed',) it gives the confirmed part, with ('confirmed', 'suggested') the
  whole; a Node only in the whole has basis `suggested`. Its depth and the Node it was reached from
  are those of a second pass made as impact_tree's is downward (`ReachIndex.beyond`): from the target
  and every confirmed Node at its confirmed depth, over confirmed and suggested Edges, never entering a
  Node already found. So a Node's depth is that of the Node it was reached from plus one, as downward.

A `Reach` lists the Nodes reached with their depth, basis and the Edge each was reached by, and
`Reach.members(layer, mark)` gives every set a number of the ladder counts: the ladder counts that
function and the lists of kind `reach` (gui.find) list it, so a number and its list cannot differ.

A break is a Node of the reach whose `gui.focus.marks` lack an expectation of Core (the rule of Focus's
verdict line and of Home's gaps list, kind=gaps&gap=missing): a Node of a Config `implementation.layers`
layer without a confirmed implements binding, an L6 Node without a verifies binding. In `up` a Node of
L0 is never a break. Home's "—" of the verifies column holds exactly the L6 Nodes without a verifies
binding; its "—" of the implements column counts a Node without any implements binding of a file without
a condition, so a Node whose such bindings are all suggested is "◌" there and a break here.

The path from the target to a reached Node is one Edge a step: `down` Core's `viaEdgeIds` (the parents
of `impact_tree`), `up` the `via` chain of `rests_on_reach` for a confirmed Node and of the second pass
for the others, where the Edge of a step from A to B is the one of smallest ID among the Edges from A
to B that the search of its basis follows. A path never runs through a suggested Edge into a Node the
confirmed part holds. The suggested Edges of that path are what the review entry of a break opens
(gui.review, argument `reach`).

What is kept: one `ReachIndex` per model snapshot (keyed as gui_focus.FocusIndex), holding the Edges
the searches read, the two upward searches, the marks asked for, the REACH_KEPT reaches asked for last
and the numbers of every workflow. The server serializes requests with CORE_GATE, so it needs no lock.
"""
from ..core.inferred_record import standing, open_inferred

from collections import OrderedDict

from . import focus as gui_focus
from ..core.query import LAYERS
from ..report.design_overview import rests_on_reach

DIRS = ('down', 'up')
BASES = ('confirmed', 'suggested')  # the basis of a reached Node; confirmed Nodes come first in no list: depth decides
MARKS = ('confirmed', 'suggested', 'files', 'breaks')  # what a list of the reach holds besides every Node reached
FOLLOWED = ('confirmed', 'suggested')  # the statuses of the Edges either search can follow
UP_STATUSES = {'confirmed': ('confirmed',), 'suggested': FOLLOWED}  # what rests_on_reach is asked with, for each basis
NOT_BREAKS = {'down': (), 'up': ('L0',)}  # the layers whose Nodes are never a break of that direction
BREAKS_MAX = 10  # break rows a ladder carries; the list of breaks holds all of them
REACH_KEPT = 16  # reaches (Node, direction) kept per snapshot, the last asked for
WORKFLOW_LAYER = 'L1'


class Entry:
    """One Node of a reach: its depth, basis, the Edge it was reached by and the Node at that Edge's other end."""

    __slots__ = ('node', 'depth', 'basis', 'edge', 'via')

    def __init__(self, node, depth, basis, edge, via):
        self.node, self.depth, self.basis, self.edge, self.via = node, depth, basis, edge, via


class Reach:
    """The reach of one Node in one direction, made of one snapshot's ReachIndex."""

    def __init__(self, index, target, direction):
        self.index, self.target, self.dir = index, target, direction
        query = index.query
        found = []
        if direction == 'down':
            order, self.parents = query.impact_tree(target, edges=index.followed, include_suggested=True)
            for node_id, depth, basis in order:
                via, edge_id = self.parents[node_id]
                found.append(Entry(query.nodes[node_id], depth, 'suggested' if basis else 'confirmed', query.edges[edge_id], query.nodes[via]))
        else:
            confirmed, depth = {}, {target: 0}
            index.upward('confirmed')(target, confirmed)
            for node_id, parent in confirmed.items():
                depth[node_id] = depth[parent] + 1
                found.append(Entry(query.nodes[node_id], depth[node_id], 'confirmed', index.step(parent, node_id, 'confirmed'), query.nodes[parent]))
            # The set is rests_on_reach's; the depth and the via of a Node it adds are those of the second pass, nearest layer first.
            beyond = index.beyond(target, confirmed)
            for node_id, parent in beyond.items():
                depth[node_id] = depth[parent] + 1
            for node_id in index.upward('suggested')(target) - confirmed.keys():
                parent = beyond[node_id]
                found.append(Entry(query.nodes[node_id], depth[node_id], 'suggested', index.step(parent, node_id, 'suggested'), query.nodes[parent]))
            self.vias = {'confirmed': confirmed, 'suggested': beyond}
        found.sort(key=lambda entry: (entry.depth, entry.node['key'], entry.node['id']))
        self.entries = found
        self.lists = {}

    def members(self, layer=None, mark=None):
        """The Nodes (Entry) of one number of the ladder, or with mark `files` its files [(Artifact, its bindings to them)].

        `layer` keeps those of one layer (None: every layer). Nodes are in the order depth, key, ID;
        files by path and ID. This is what the ladder counts and what the lists of kind `reach` list.
        """
        key = (layer, mark)
        if key not in self.lists:
            self.lists[key] = self._members(layer, mark)
        return self.lists[key]

    def _members(self, layer, mark):
        entries = [entry for entry in self.entries if layer is None or entry.node['layer'] == layer]
        if mark in BASES:
            return [entry for entry in entries if entry.basis == mark]
        if mark == 'breaks':
            return [entry for entry in entries if self.missing(entry)]
        if mark == 'files':
            found = {}
            for entry in entries:
                for artifact, at in self.index.bound(entry.node['id']):
                    found.setdefault(artifact['id'], (artifact, []))[1].append((entry, artifact['bindings'][at]))
            return sorted(found.values(), key=lambda item: (item[0]['path'], item[0]['id']))
        return entries

    def missing(self, entry):
        """What Core expects of a reached Node and does not find; nothing for a layer that is never a break of this direction."""
        if entry.node['layer'] in NOT_BREAKS[self.dir]:
            return []
        return self.index.marks(entry.node)['missing']

    def numbers(self):
        """(steps, total): {layer, confirmed, suggested, files} for each layer, and the numbers of the whole reach: the three of
        `totals` and `nodes`, every Node reached, counted by the call that lists kind=reach with no mark."""
        count = lambda layer, mark: len(self.members(layer, mark))  # noqa: E731
        steps = [{'layer': layer, 'confirmed': count(layer, 'confirmed'), 'suggested': count(layer, 'suggested'), 'files': count(layer, 'files')}
                 for layer in LAYERS]
        return steps, {**self.totals(), 'nodes': count(None, None)}

    def totals(self):
        """The three numbers of the whole reach: `total` of the ladder, and what a row of the workflows list carries."""
        return {name: len(self.members(None, name)) for name in ('confirmed', 'suggested', 'files')}

    def path(self, node_id):
        """The Edges (records) from the target to one reached Node, nearest the target first; [] for a Node not reached."""
        edges = self.index.query.edges
        found = []
        if self.dir == 'down':
            if node_id == self.target or node_id not in self.parents:
                return []
            current = node_id
            while self.parents[current] is not None:
                current, edge_id = self.parents[current]
                found.append(edges[edge_id])
            return found[::-1]
        if node_id not in self.vias['confirmed'] and node_id not in self.vias['suggested']:
            return []
        current = node_id
        while current != self.target:  # a Node of the second pass, back to the confirmed part or the target, then the confirmed chain
            basis = 'suggested' if current in self.vias['suggested'] else 'confirmed'
            parent = self.vias[basis][current]
            found.append(self.index.step(parent, current, basis))
            current = parent
        return found[::-1]

    def review(self, entry):
        """The review entry of one break: {address, suggested} when the path to it holds suggested Edges, else None."""
        suggested = sum(edge['status'] == 'suggested' for edge in self.path(entry.node['id']))
        return {'address': f'#review/reach/{self.dir}/{self.target}/{entry.node["id"]}', 'suggested': suggested} if suggested else None

    def closing(self, entry):
        """How many suggested bindings of the missing relations the Node has from files without a condition: confirming one closes the break."""
        return sum(binding['status'] == 'suggested' for relation in self.missing(entry)
                   for binding in gui_focus.counted_bindings(self.index.focus, entry.node['id'], relation))


class ReachIndex:
    """What the reach keeps of one model snapshot (see the module text)."""

    def __init__(self):
        self.stamp = None
        self.built = False  # whether this request built a table of the snapshot or a reach (`gui.cached` is its opposite)

    def current(self, ctx, cache):
        focus = gui_focus.focus_index(ctx).current(cache)
        stamp = (cache.generation, cache.snapshot_hash)
        self.built = focus.built
        if self.stamp != stamp:
            self.stamp = None  # a build that fails half way leaves no table behind
            self._build(cache.query, focus)
            self.stamp, self.built = stamp, True
        return self

    def _build(self, query, focus):
        self.query, self.focus = query, focus
        # The Edges impact_tree follows at all: it reads every Edge it is given once a search, and leaves out the others itself.
        self.followed = [edge for edge in query.edges.values() if edge['type'] != gui_focus.RELATED and edge['status'] in FOLLOWED]
        self.searches, self.pairs, self.outgoing, self.bindings, self.found = {}, None, None, None, {}
        self.kept = OrderedDict()
        self.workflows = None

    def upward(self, basis):
        """design_overview.rests_on_reach for one basis, made once per snapshot."""
        if basis not in self.searches:
            self.searches[basis] = rests_on_reach(self.query, UP_STATUSES[basis])
        return self.searches[basis]

    def beyond(self, target, confirmed):
        """{Node: the Node it was reached from}, in the order reached, of the Nodes the upward search over confirmed and suggested Edges
        adds to the confirmed part `confirmed` ({Node: the Node it was reached from}). It searches as impact_tree's second pass does
        downward: the frontier is the target and every confirmed Node at its confirmed depth, the nearest layer first, the ends of a
        Node's Edges in ID order (the Edges rests_on_reach follows), and it never enters a Node it already holds."""
        if self.outgoing is None:
            ends = {}
            for edge in self.followed:
                if edge['to'] in self.query.nodes:
                    ends.setdefault(edge['from'], set()).add(edge['to'])
            self.outgoing = {source: sorted(found) for source, found in ends.items()}
        depth = {target: 0}
        for node_id, parent in confirmed.items():
            depth[node_id] = depth[parent] + 1
        layers, via = {}, {}
        for node_id, at in depth.items():
            layers.setdefault(at, []).append(node_id)
        while layers:
            at = min(layers)
            for current in layers.pop(at):
                for found in self.outgoing.get(current, ()):
                    if found not in depth:
                        depth[found], via[found] = at + 1, current
                        layers.setdefault(at + 1, []).append(found)
        return via

    def step(self, source, target, basis):
        """The Edge of one step of an upward path: of the Edges from `source` to `target` that the search of `basis` follows, the smallest ID."""
        if self.pairs is None:
            self.pairs = {}
            for edge in sorted(self.followed, key=lambda edge: edge['id']):
                self.pairs.setdefault((edge['from'], edge['to']), []).append(edge)
        statuses = UP_STATUSES[basis]
        return next(edge for edge in self.pairs[source, target] if edge['status'] in statuses)

    def bound(self, node_id):
        """(Artifact, place of the binding) of every binding that names the Node, whatever its relation and status."""
        if self.bindings is None:
            self.bindings = {}
            for (bound_id, _), found in self.focus.bindings.items():
                self.bindings.setdefault(bound_id, []).extend(found)
        return self.bindings.get(node_id, ())

    def marks(self, node):
        """gui_focus.marks of one Node, computed once per snapshot."""
        if node['id'] not in self.found:
            self.found[node['id']] = gui_focus.marks(self.focus, node)
        return self.found[node['id']]

    def reach(self, node_id, direction):
        """The Reach of one Node; an unknown ID is NotFoundError and a broken record BrokenRecordError, as every Node read."""
        self.query.get_node(node_id)
        key = (node_id, direction)
        if key in self.kept:
            self.kept.move_to_end(key)
            return self.kept[key]
        found = self.kept[key] = Reach(self, node_id, direction)
        self.built = True
        while len(self.kept) > REACH_KEPT:
            self.kept.popitem(last=False)
        return found

    def workflow_numbers(self):
        """{L1 Node ID: {confirmed, suggested, files, breaks}} of the downward reach of every workflow, computed once per snapshot."""
        if self.workflows is None:
            self.workflows = {}
            for node in self.query.nodes.values():
                if node['layer'] == WORKFLOW_LAYER:
                    found = self.kept.get((node['id'], 'down')) or Reach(self, node['id'], 'down')
                    total = found.totals()  # the steps are not needed: a workflow's ladder is made when it is asked for
                    self.workflows[node['id']] = {**total, 'breaks': len(found.members(None, 'breaks'))}
            self.built = True
        return self.workflows


def reach_index(ctx):
    index = getattr(ctx, 'reach_index', None)
    if index is None:
        index = ctx.reach_index = ReachIndex()
    return index


def node_row(node, marks, why, chars=None, **more):
    """A row of Nodes of the lists of gui.find and of the breaks of a ladder: one shape on every screen.

    The key and the type are cut to gui_focus.KEY_CHARS, the title to `chars` (None: whole).
    """
    return {'id': node['id'], 'key': gui_focus._head(node['key'], gui_focus.KEY_CHARS), 'title': gui_focus._head(node['title'], chars),
            'layer': node['layer'], 'type': gui_focus._head(node['type'], gui_focus.KEY_CHARS), 'lifecycle': node['lifecycle'], 'standing': standing(node),
            'marks': {'isolated': marks['isolated'], 'suggestedOnly': marks['suggestedOnly'], 'missing': marks['missing']},
            'why': why, **more}


def break_row(reach, entry, chars=None):
    """A break as a row: the Node, and why it is one (what it lacks, what would close it, the review entry of its path)."""
    why = {'kind': 'break', 'depth': entry.depth, 'basis': entry.basis, 'missing': list(reach.missing(entry)),
           'suggestedBindings': reach.closing(entry), 'review': reach.review(entry)}
    return node_row(entry.node, reach.index.marks(entry.node), why, chars)


def reached_row(reach, entry, chars=None):
    """A Node of the reach as a row: its depth, basis, and the Edge it was reached by with the Node at its other end."""
    edge, via = entry.edge, entry.via
    why = {'kind': 'reach', 'depth': entry.depth, 'basis': entry.basis,
           'via': {'edgeId': edge['id'], 'type': edge['type'], 'status': edge['status'],
                   'node': {'id': via['id'], 'key': gui_focus._head(via['key'], gui_focus.KEY_CHARS), 'layer': via['layer']}}}
    return node_row(entry.node, reach.index.marks(entry.node), why, chars)
