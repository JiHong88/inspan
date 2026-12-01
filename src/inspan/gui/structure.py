"""The Structure tab (GET /api/structure...): the business flows as a vertical chart, entered flow by flow. Read only.

The model is never drawn whole. Every answer is at most STRUCTURE_BYTES bytes as the server sends it.

The flows (the default view):

- `structure_flows` (GET /api/structure?offset=): the business flows top-down, PAGE a page. A flow is an L1 lane
  Node (gui_steps.LANE_TYPES); lanes go in the order of the steps tab (steps.mjs laneOrder: a lane after the
  lanes it follows through L1 depends_on, ties and cycles by key). Each carries its step count, the Nodes
  resting on it (gui_steps.dependents, one total and the most common types), its `following` lanes and
  warnings; the answer counts the Nodes resting on no flow (`unassigned`).
- `structure_flow` (GET /api/structure/flow/{id}?offset=): one flow, a lane or an L3 user_flow under one
  (`gui.steps.lane` children): its stations and transitions, beside each station the Nodes resting on that step
  (depth 1 of a walk per step, gui_steps.dependents over the links whose watchPaths point there), the Nodes
  resting on the flow as a whole, the deeper Nodes counted under the box they rest on, its sub-flows and the
  flows before and after it. Boxes go PAGE a page in station order, the whole-flow group last.
- `structure_rests` (GET /api/structure/flow/{id}/rests?at=&box=&offset=): the list a number of one flow opens, PAGE
  a page: every Node resting on the flow (its `nodes`), or the deeper Nodes counted on one box (its `below`). The
  number and the list are the same rows of `StructureIndex.rests` and `StructureIndex.groups`, so they cannot differ.
- `structure_unassigned` (GET /api/structure/unassigned?offset=): the Nodes resting on no flow, PAGE a page.

The layers (secondary, Node browsing):

- `structure_layers` (GET /api/structure/layers): L0..L6 with their Node counts, broken Node records and the first
  AREA_CHIPS types as chips. No Edges: relations are the flows' to show.
- `structure_layer` (GET /api/structure/layer/{L}): every type of one layer, PAGE a page.
- `structure_area` (GET /api/structure/area?layer=&area=&offset=): the Nodes of one type, by key, PAGE a page.
- `structure_node` (GET /api/structure/node/{id}): one Node's own steps or states (gui_steps.read_steps).

When an answer does not fit, texts are shortened first, then rows left out from the end of the page; `cut`
says so, counts are never cut, and `next` is where the next page starts (None: the last one).

`StructureIndex` is everything kept between requests. The first request of a snapshot builds the layer table;
the first flow request builds the flow table (gui_steps.lane for every lane, once). Both are thrown away when
`ModelCache.generation` or the snapshot hash changes, as gui_focus.FocusIndex. The server serializes requests
with CORE_GATE, so the index needs no lock.
"""
from functools import lru_cache
import re
import time

from . import api as gui_api
from ..core.query import LAYERS, NotFoundError
from ..core.resources import schema_directory
from .focus import ELAPSED_ROOM, ELLIPSIS, FOCUS_BYTES, KEY_CHARS
from .steps import (FlowError, LANE_TYPES, StepIndex, broken_lane, broken_record_lanes, dependents, lane,
                        read_steps)
from ..core.model_store import decode_json

STRUCTURE_BYTES = FOCUS_BYTES  # bytes any answer of this module has at most
AREA_CHIPS = 12  # types a layer of the layer map carries; the layer's page lists every one
PAGE = 50  # rows (flows, Node boxes, Nodes or types) one page carries at most
STUBS = 8  # flows before and after a flow, and sub-flows, one answer names
KIND_CHIPS = 4  # types a flow box counts by name; the others are one number
SUMMARY_CHARS = 120  # characters of a one-line summary
LABEL_CHARS = 80  # characters of a station's label, person, system or result and of a transition's condition
STATIONS = 40  # stations one step chart carries
TRANSITIONS = 80  # transitions one state machine carries
# (title characters, summary characters) tried in this order before rows are left out.
ROW_CUTS = ((None, SUMMARY_CHARS), (80, 60), (48, 0), (24, 0))
TITLE_CUTS = (None, 48, 24, 0)
LABEL_CUTS = (LABEL_CHARS, 48, 24, 12)  # characters of a flow answer's texts, tried in this order
AREA = re.compile(r'^[a-z][a-z0-9_]{0,199}$')  # a type
NODE_ID = re.compile(r'[A-Za-z0-9_-]{3,80}')  # as gui_server.ID
WHOLE = 'flow'  # `at` of the group of the Nodes resting on a flow as a whole (`at` None in a flow answer)


@lru_cache(maxsize=1)
def catalog():
    """{layer: (types...)} of the bundled type catalog, in its order."""
    data = decode_json((schema_directory() / 'type-catalog.json').read_bytes())
    return {layer: tuple(types) for layer, types in data['layers'].items()}


def _head(text, chars):
    """`text` within `chars` characters (None: whole; 0: None)."""
    if chars == 0 or not isinstance(text, str):
        return None if chars == 0 else text
    return text if chars is None or len(text) <= chars else text[:chars - 1] + ELLIPSIS


SENTENCE = re.compile(r'(.+?[.!?。])(?=\s|$)', re.S)


def summary(node, chars=SUMMARY_CHARS):
    """The one-line summary of a Node: `summary`, else the first sentence of content.description; None without either."""
    text = node.get('summary') if isinstance(node, dict) else None
    if not (isinstance(text, str) and text.strip()):
        content = node.get('content') if isinstance(node, dict) else None
        text = content.get('description') if isinstance(content, dict) else None
        if not (isinstance(text, str) and text.strip()):
            return None
        found = SENTENCE.match(text.strip())
        text = found.group(1) if found else text
    return _head(' '.join(text.split()), chars)


def natural(key):
    """A sort key that reads the digits of a key as a number (FL-2 before FL-10), as steps.mjs byKey."""
    return tuple((0, int(part), '') if part.isdigit() else (1, 0, part.lower()) for part in re.split(r'(\d+)', str(key)) if part)


def _order(node):
    return (natural(node.get('key')), str(node.get('id')))


def flow_order(flows):
    """Lanes in the order of steps.mjs laneOrder: after every lane they follow, else by key; a cycle by key."""
    ids = {f['nodeId'] for f in flows}
    before = {f['nodeId']: 0 for f in flows}
    for f in flows:
        for n in f.get('next', ()):
            if n['nodeId'] in ids and n['nodeId'] != f['nodeId']:
                before[n['nodeId']] += 1
    ordered = sorted(flows, key=lambda f: (natural(f.get('key')), str(f['nodeId'])))
    done, out = set(), []
    while len(out) < len(flows):
        free = (next((f for f in ordered if f['nodeId'] not in done and before[f['nodeId']] == 0), None)
                or next(f for f in ordered if f['nodeId'] not in done))
        done.add(free['nodeId'])
        out.append(free)
        for n in free.get('next', ()):
            if n['nodeId'] in ids and n['nodeId'] not in done:
                before[n['nodeId']] -= 1
    return out


def dropped(flow):
    """Transitions of a state machine that name a state it does not list: they cannot be drawn."""
    if flow.get('source') != 'transitions':
        return 0
    states = set(flow.get('states', ()))
    return sum(1 for t in flow.get('transitions', ()) if t['from'] not in states or t['to'] not in states)


class StructureIndex:
    """The layer table (types, counts) and, once asked for, the flow table of one snapshot."""

    def __init__(self):
        self.stamp = None
        self.built = False  # whether this request built a table (`gui.cached` is its opposite)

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
        self.nodes = nodes = query.nodes
        self.members = {}
        for nid, node in sorted(nodes.items(), key=lambda item: _order(item[1])):
            self.members.setdefault((node['layer'], node['type']), []).append(nid)
        self.areas = {}
        for layer in LAYERS:
            listed = catalog().get(layer, ())
            types = [kind for (lay, kind) in self.members if lay == layer]
            types.sort(key=lambda kind: (kind not in listed, listed.index(kind) if kind in listed else 0, kind))
            self.areas[layer] = types
        self.counts = {layer: sum(1 for node in nodes.values() if node['layer'] == layer) for layer in LAYERS}
        self.broken = {layer: 0 for layer in LAYERS}
        for entry in query.broken:
            layer = entry['hint'].get('layer') if entry.get('entity') == 'node' and isinstance(entry.get('hint'), dict) else None
            if layer in self.broken:
                self.broken[layer] += 1
        self.stepped, self.grouped, self.sub_rests = {}, {}, {}
        self.flows = None  # the flow table, built by the first flow request (`flow_table`)

    # --- the flows -------------------------------------------------------------------------------
    def flow_table(self):
        """Builds the flows once per snapshot: every lane as gui_steps reads it, what rests on it, the order."""
        if self.flows is not None:
            return self
        query, nodes = self.query, self.nodes
        self.lanes = {nid for nid, node in nodes.items() if node['layer'] == 'L1' and node['type'] in LANE_TYPES}
        self.steps_index = StepIndex(query)
        flows = []
        for nid in self.lanes:
            try:
                flows.append(lane(self.steps_index, nodes[nid], self.lanes))
            except (FlowError, TypeError, ValueError, KeyError, AttributeError) as exc:
                flows.append(broken_lane(self.steps_index, nodes[nid], exc))
        flows.extend(broken_record_lanes(query))
        self.flows = flow_order(flows)
        self.by_id = {f['nodeId']: f for f in self.flows}
        self.position = {f['nodeId']: i for i, f in enumerate(self.flows)}
        self.previous, self.children, self.parents, self.reach = {}, {}, {}, {}
        for f in self.flows:
            for n in f.get('next', ()):
                if n['nodeId'] in self.by_id and n['nodeId'] != f['nodeId']:
                    self.previous.setdefault(n['nodeId'], []).append({'nodeId': f['nodeId'], 'status': n['status']})
            for kid in f.get('children', ()):
                self.children.setdefault(kid['nodeId'], (f, kid))  # drawn as read under its first lane
                self.parents.setdefault(kid['nodeId'], []).append({'nodeId': f['nodeId'], 'status': kid.get('status')})
            self.reach[f['nodeId']] = dependents(self.steps_index, f, f.get('links', []), self.lanes) if f.get('links') else []
        rest = set(self.lanes).union(*({row['nodeId'] for row in rows} for rows in self.reach.values()))
        self.unassigned = sorted((nid for nid in nodes if nid not in rest),
                                 key=lambda nid: (LAYERS.index(nodes[nid]['layer']) if nodes[nid]['layer'] in LAYERS else len(LAYERS),
                                                  *_order(nodes[nid])))
        return self

    def flow(self, nid):
        """(flow, parent lane or None) of a lane or an L3 sub-flow; NotFoundError for any other ID."""
        self.flow_table()
        if nid in self.by_id:
            return self.by_id[nid], None
        if nid in self.children:
            parent, kid = self.children[nid]
            return kid, parent
        raise NotFoundError(f'{nid} is not a business flow (an L1 {", ".join(LANE_TYPES)} Node or an L3 user_flow under one)')

    def rests(self, flow, parent=None):
        """The rows of every Node resting on a flow (gui_steps.dependents): what its `nodes` counts and its list lists."""
        nid = flow['nodeId']
        if parent is None:
            return self.reach[nid]
        if nid not in self.sub_rests:
            self.sub_rests[nid] = dependents(self.steps_index, flow, flow.get('links', []), self.lanes)
        return self.sub_rests[nid]

    def kinds(self, rows):
        """[{type, n}] of the Nodes of `rows`, most first, and how many Nodes the other types have."""
        counts = {}
        for row in rows:
            kind = self.nodes[row['nodeId']].get('type')
            counts[kind] = counts.get(kind, 0) + 1
        ranked = sorted(counts.items(), key=lambda item: (-item[1], str(item[0])))
        return [{'type': _head(kind, KEY_CHARS), 'n': n} for kind, n in ranked[:KIND_CHIPS]], sum(n for _, n in ranked[KIND_CHIPS:])

    def groups(self, flow):
        """[{at, count, deeper, rows, under}] of one flow, made once: per station (its index) the Nodes whose links point
        at it, then (`at` None) those resting on the flow as a whole. `rows` are the depth-1 rows with `below`, the
        number of the deeper Nodes reached through each; `under` holds those rows ({depth-1 Node: rows}), the list
        `below` opens."""
        nid = flow['nodeId']
        if nid not in self.grouped:
            links = flow.get('links', [])
            shown = [step['path'] for step in flow.get('steps', [])[:STATIONS]]
            out = []
            for i, path in enumerate(shown):
                here = [link for link in links if path in link['ats']]
                if here:
                    out.append(self._group(flow, i, here))
            loose = [link for link in links if not set(link['ats']) & set(shown)]
            if loose:
                out.append(self._group(flow, None, loose))
            self.grouped[nid] = out
        return self.grouped[nid]

    def _group(self, flow, at, links):
        rows = dependents(self.steps_index, flow, links, self.lanes)
        first = [row for row in rows if row['depth'] == 1]
        top, under = {}, {row['nodeId']: [] for row in first}
        for row in rows:
            top[row['nodeId']] = row['nodeId'] if row['depth'] == 1 else top.get(row['from'])
            if row['depth'] > 1 and top[row['nodeId']] in under:
                under[top[row['nodeId']]].append(row)
        return {'at': at, 'count': len(first), 'deeper': len(rows) - len(first), 'under': under,
                'rows': [{'nodeId': row['nodeId'], 'status': row['status'], 'edgeType': row['edgeType'], 'below': len(under[row['nodeId']])}
                         for row in first]}

    def has_steps(self, nid):
        """Whether a Node has stations of its own (steps, states or an ordered list)."""
        if nid not in self.stepped:
            self.stepped[nid] = bool(read_steps(self.nodes[nid])['steps'])
        return self.stepped[nid]

    # --- the layers -------------------------------------------------------------------------------
    def area(self, layer, area):
        """The Node IDs of one type in one layer, by key; NotFoundError when the layer has none."""
        if (layer, area) not in self.members:
            raise NotFoundError(f'layer {layer} has no Node of type {area}')
        return self.members[(layer, area)]

    def chip(self, layer, area):
        return {'area': area, 'count': len(self.members[(layer, area)])}


def structure_index(ctx):
    index = getattr(ctx, 'structure_index', None)
    if index is None:
        index = ctx.structure_index = StructureIndex()
    return index


def _gui(cache, index, started, cli=None):
    gui = {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cached': not index.built,
           'elapsedMs': round((time.perf_counter() - started) * 1000, 1)}
    if cli:
        gui['cli'] = cli
    return gui


def _fits(answer):
    return len(gui_api.json_body(answer)) + ELAPSED_ROOM <= STRUCTURE_BYTES


def _sized(make, sizes, finish):
    """The first answer `make(size)` that fits, trying `sizes` in order, with `finish()` as its gui."""
    for size in sizes:
        answer = make(size)
        answer['gui'] = {**finish(), 'elapsedMs': 0.0}
        if _fits(answer):
            answer['gui'] = finish()
            return answer
    raise RuntimeError(f'a Structure answer is over {STRUCTURE_BYTES} bytes at its smallest')


def _shrinking(count):
    """count, then fewer, down to 0: about a fifth less each time."""
    while count > 0:
        yield count
        count -= max(1, count // 5)
    yield 0


def _layer(layer):
    if layer not in LAYERS:
        raise ValueError(f'layer must be one of {", ".join(LAYERS)}')
    return layer


def _offset(offset):
    return gui_api.integer(offset, 'offset', 0, 10 ** 9, 0)


def _start(ctx):
    started = time.perf_counter()
    cache = ctx.cache.current()
    return started, cache, structure_index(ctx).current(cache)


def _page(total, offset, shown):
    end = offset + shown
    return {'total': total, 'offset': offset, 'next': end if end < total else None}


def _box(index, nid, title, more=None):
    """A Node as a box: {id, key, title, layer, type, lifecycle, steps}."""
    node = index.nodes[nid]
    return {'id': nid, 'key': _head(node['key'], KEY_CHARS), 'title': _head(node['title'], title), 'layer': node['layer'],
            'type': _head(node['type'], KEY_CHARS), 'lifecycle': node['lifecycle'], 'steps': index.has_steps(nid), **(more or {})}


def _flow_ref(index, nid, title, status=None):
    """A flow named by another: {id, key, title, status}."""
    f = index.by_id.get(nid) or index.flow(nid)[0]
    return {'id': nid, 'key': _head(f.get('key'), KEY_CHARS), 'title': _head(f.get('title'), title), 'status': status}


# --- the flows -------------------------------------------------------------------------------


def structure_flows(ctx, offset=None):
    """GET /api/structure?offset=: {result: {flows, total, offset, next, nodes, unassigned, cut}, gui}.

    A flow is {id, key, title, type, summary, steps, source, broken, dropped, nodes, kinds, kindsMore, subflows,
    following}: `nodes` counts every Node resting on it (gui_steps.dependents), `kinds` the most common types of them,
    `following` the lanes after it ({id, key, status}). `nodes` of the answer counts the readable Nodes, `unassigned`
    those resting on no flow (lanes are flows, not unassigned).
    """
    offset = _offset(offset)
    started, cache, index = _start(ctx)
    index.flow_table()
    flows = index.flows
    page = flows[offset:offset + PAGE]
    cli = {'change': ctx.cli('change', 'steps.proposal.json'), 'list': ctx.cli('list', '--layer', 'L1', '--summary')}

    def item(f, cuts):
        title, chars = cuts
        node = index.nodes.get(f['nodeId'])
        kinds, more = index.kinds(index.reach[f['nodeId']])
        return {'id': f['nodeId'], 'key': _head(f.get('key'), KEY_CHARS), 'title': _head(f.get('title'), title),
                'type': f.get('type'), 'summary': summary(node, chars) if node and chars else None,
                'steps': len(f.get('steps', [])), 'source': f.get('source'),
                'broken': f['broken']['code'] if f.get('broken') else None, 'dropped': dropped(f),
                'nodes': len(index.reach[f['nodeId']]), 'kinds': kinds, 'kindsMore': more, 'subflows': len(f.get('children', [])),
                'following': [{'id': n['nodeId'], 'key': _head(index.by_id[n['nodeId']].get('key'), KEY_CHARS), 'status': n['status']}
                              for n in f.get('next', ()) if n['nodeId'] in index.by_id][:STUBS]}

    def make(size):
        most, cuts = size
        shown = page[:most]
        cut = None if (most, cuts) == (len(page), ROW_CUTS[0]) else {'rows': most, 'chars': cuts[0], 'summary': cuts[1]}
        return {'result': {'flows': [item(f, cuts) for f in shown], **_page(len(flows), offset, len(shown)),
                           'nodes': len(index.nodes), 'unassigned': len(index.unassigned), 'cut': cut}}

    return _sized(make, [(most, cuts) for most in _shrinking(len(page)) for cuts in ROW_CUTS],
                  lambda: _gui(cache, index, started, cli))


def _stations(flow, chars):
    out = []
    for step in flow.get('steps', [])[:STATIONS]:
        station = {'label': _head(step['label'], chars) if isinstance(step.get('label'), str) else None}
        for name in ('actor', 'system', 'result'):
            if isinstance(step.get(name), str):
                station[name] = _head(step[name], chars)
        out.append(station)
    return out


def _condition(value, chars):
    if value is None:
        return None
    return _head(value if isinstance(value, str) else gui_api.json_body(value).decode('utf-8'), chars)


def _transitions(read, chars):
    """[{from, to, condition}] of a state machine; `from`/`to` are station indexes (None: not among those sent)."""
    at = {state: i for i, state in reversed(list(enumerate(read.get('states', [])[:STATIONS])))}  # a state's first station
    return [{'from': at.get(t['from']), 'to': at.get(t['to']), 'condition': _condition(t.get('condition'), chars)}
            for t in read.get('transitions', [])[:TRANSITIONS]]


def structure_flow(ctx, flow_id, offset=None):
    """GET /api/structure/flow/{id}?offset=: one flow and the Nodes resting on it, PAGE boxes a page from `offset`.

    {result: {flow, parents, parentsMore, previous, previousMore, following, followingMore, subflows, subflowsMore, source, listKey,
    broken, steps, transitions?, stepsCut, transitionsCut, dropped, nodes, groups, total, offset, next, cut}, gui}.
    `flow` is {id, key, title, layer, type, lifecycle, summary, kind: lane|sub}; `parents` every lane a sub-flow is under
    (STUBS, the rest counted in `parentsMore`), in flow order; `broken` is {code, message} with the message cut.
    A group is {at, count, deeper, boxes}: `at` a station index (None: the flow as a whole), `count` its depth-1 Nodes,
    `deeper` the Nodes resting on those, `boxes` the depth-1 Nodes on this page ({id, key, title, layer, type,
    lifecycle, steps, status, edgeType, below, sub}). `total` counts the boxes of every group, `nodes` every Node
    resting on the flow. `nodes` and each `below` are the `total` of the list they open (`structure_rests`).
    """
    offset = _offset(offset)
    started, cache, index = _start(ctx)
    flow, parent = index.flow(flow_id)
    node = index.nodes.get(flow_id)
    groups = index.groups(flow)
    every = [(g, row) for g in groups for row in g['rows']]
    page = every[offset:offset + PAGE]
    reach = index.rests(flow, parent)
    previous = [] if parent else sorted(index.previous.get(flow_id, []), key=lambda p: index.position[p['nodeId']])
    following = [] if parent else [n for n in flow.get('next', ()) if n['nodeId'] in index.by_id]
    kids = flow.get('children', [])
    steps = flow.get('steps', [])
    parents = index.parents.get(flow_id, []) if parent else []
    broken = flow.get('broken')  # a broken record's message and path come from the file: cut, the code is what is drawn
    broken = {'code': broken.get('code'), 'message': _head(broken.get('message'), SUMMARY_CHARS)} if broken else None
    fixed = {'source': flow.get('source'), 'listKey': flow.get('listKey'), 'broken': broken, 'parentsMore': max(0, len(parents) - STUBS),
             'stepsCut': max(0, len(steps) - STATIONS), 'transitionsCut': max(0, len(flow.get('transitions', [])) - TRANSITIONS),
             'dropped': dropped(flow), 'nodes': len(reach), 'previousMore': max(0, len(previous) - STUBS),
             'followingMore': max(0, len(following) - STUBS), 'subflowsMore': max(0, len(kids) - STUBS)}
    cli = {'get': ctx.cli('get', flow_id) if node else None, 'change': ctx.cli('change', 'steps.proposal.json')}

    def make(size):
        most, chars = size
        title = None if chars == LABEL_CHARS else chars
        shown = page[:most]
        out = []
        for g in groups:
            boxes = [_box(index, row['nodeId'], title, {'status': row['status'], 'edgeType': row['edgeType'], 'below': row['below'],
                                                        'sub': row['nodeId'] in index.children})
                     for group, row in shown if group is g]
            out.append({'at': g['at'], 'count': g['count'], 'deeper': g['deeper'], 'boxes': boxes})
        result = {**fixed, **_page(len(every), offset, len(shown)),
                  'flow': {'id': flow_id, 'key': _head(flow.get('key'), KEY_CHARS), 'title': _head(flow.get('title'), title),
                           'layer': flow.get('layer'), 'type': flow.get('type'), 'lifecycle': _head(flow.get('lifecycle'), KEY_CHARS),
                           'summary': summary(node, SUMMARY_CHARS if title is None else title) if node else None,
                           'kind': 'sub' if parent else 'lane'},
                  'parents': [_flow_ref(index, p['nodeId'], title, p['status']) for p in parents[:STUBS]],
                  'previous': [_flow_ref(index, p['nodeId'], title, p['status']) for p in previous[:STUBS]],
                  'following': [_flow_ref(index, n['nodeId'], title, n['status']) for n in following[:STUBS]],
                  'subflows': [{'id': kid['nodeId'], 'key': _head(kid.get('key'), KEY_CHARS), 'title': _head(kid.get('title'), title),
                                'steps': len(kid.get('steps', [])), 'status': kid.get('status')} for kid in kids[:STUBS]],
                  'steps': _stations(flow, chars), 'groups': out,
                  'cut': None if (most, chars) == (len(page), LABEL_CHARS) else {'rows': most, 'chars': chars}}
        if flow.get('source') == 'transitions':
            result['transitions'] = _transitions(flow, chars)
        return {'result': result}

    return _sized(make, [(most, chars) for most in _shrinking(len(page)) for chars in LABEL_CUTS],
                  lambda: _gui(cache, index, started, cli))


def structure_unassigned(ctx, offset=None):
    """GET /api/structure/unassigned?offset=: {result: {total, offset, next, rows, cut}, gui}.

    The readable Nodes resting on no flow, by layer and key; a row is {id, key, title, layer, type, lifecycle, steps, summary}.
    """
    offset = _offset(offset)
    started, cache, index = _start(ctx)
    index.flow_table()
    page = index.unassigned[offset:offset + PAGE]
    return _rows_answer(index, page, len(index.unassigned), offset, lambda: _gui(cache, index, started))


def structure_rests(ctx, flow_id, at=None, box=None, offset=None):
    """GET /api/structure/flow/{id}/rests?at=&box=&offset=: the Nodes one number of a flow counts, PAGE rows a page.

    Without `at` and `box`: every Node resting on the flow, `nodes` of its answer. With both: the deeper Nodes counted
    on the box of Node `box` in the group `at` (a station index, or `flow` for the flow as a whole), its `below`.
    {result: {flow, at, box, total, offset, next, rows, cut}, gui}: `total` is that number; `flow` and `box` are
    {id, key, title}; a row is a row of `structure_unassigned` with {depth, status, edgeType, fromKey}, the Node it
    rests on (depth counts from the flow). A flow without that group or box is NOT_FOUND.
    """
    if (at in (None, '')) != (box in (None, '')):
        raise ValueError('at and box are given together, or neither')
    where = None
    if box not in (None, ''):
        if not NODE_ID.fullmatch(box):
            raise ValueError('box must be a Node ID')
        where = None if at == WHOLE else gui_api.integer(at, 'at', 0, STATIONS - 1, None)
    offset = _offset(offset)
    started, cache, index = _start(ctx)
    flow, parent = index.flow(flow_id)
    if box in (None, ''):
        rows, box = index.rests(flow, parent), None
    else:
        group = next((g for g in index.groups(flow) if g['at'] == where), None)
        if group is None or box not in group['under']:
            raise NotFoundError(f'{box} is no box of {"the flow as a whole" if where is None else f"station {where}"} of {flow_id}')
        rows = group['under'][box]
    found = {row['nodeId']: row for row in rows}

    def named(nid, key, title):
        return {'id': nid, 'key': _head(key, KEY_CHARS), 'title': _head(title, LABEL_CHARS)}

    fixed = {'flow': named(flow_id, flow.get('key'), flow.get('title')), 'at': where if box else None,
             'box': named(box, index.nodes[box]['key'], index.nodes[box]['title']) if box else None}
    page = [row['nodeId'] for row in rows[offset:offset + PAGE]]
    return _rows_answer(index, page, len(rows), offset, lambda: _gui(cache, index, started), fixed,
                        lambda nid: {'depth': found[nid]['depth'], 'status': found[nid]['status'], 'edgeType': found[nid]['edgeType'],
                                     'fromKey': _head(found[nid]['fromKey'], KEY_CHARS)})


def _rows_answer(index, page, total, offset, finish, fixed=None, more=None):
    def make(size):
        most, (title, chars) = size
        shown = page[:most]
        cut = None if (most, (title, chars)) == (len(page), ROW_CUTS[0]) else {'rows': most, 'chars': title, 'summary': chars}
        rows = [_box(index, nid, title, {'summary': summary(index.nodes[nid], chars) if chars else None, **(more(nid) if more else {})})
                for nid in shown]
        return {'result': {**(fixed or {}), **_page(total, offset, len(shown)), 'rows': rows, 'cut': cut}}

    return _sized(make, [(most, cuts) for most in _shrinking(len(page)) for cuts in ROW_CUTS], finish)


# --- the layers -------------------------------------------------------------------------------


def structure_layers(ctx):
    """GET /api/structure/layers: {result: {layers, cut}, gui}.

    A layer is {layer, count, broken, areaCount, areas, more}: its readable Nodes, its broken Node records, its number
    of types and the first AREA_CHIPS of them as chips ({area, count}).
    """
    started, cache, index = _start(ctx)

    def make(most):
        layers = [{'layer': layer, 'count': index.counts[layer], 'broken': index.broken[layer], 'areaCount': len(index.areas[layer]),
                   'areas': [index.chip(layer, area) for area in index.areas[layer][:most]],
                   'more': max(0, len(index.areas[layer]) - most)} for layer in LAYERS]
        return {'result': {'layers': layers, 'cut': None if most == AREA_CHIPS else {'areas': most}}}

    return _sized(make, list(_shrinking(AREA_CHIPS)), lambda: _gui(cache, index, started, {'types': ctx.cli('types')}))


def structure_layer(ctx, layer, offset=None):
    """GET /api/structure/layer/{L}?offset=: {result: {layer, count, broken, total, offset, next, areas, cut}, gui}: PAGE types a page."""
    layer = _layer(layer)
    offset = _offset(offset)
    started, cache, index = _start(ctx)
    areas = index.areas[layer]

    def make(most):
        shown = areas[offset:offset + most]
        return {'result': {'layer': layer, 'count': index.counts[layer], 'broken': index.broken[layer], **_page(len(areas), offset, len(shown)),
                           'areas': [index.chip(layer, area) for area in shown], 'cut': None if most == PAGE else {'areas': most}}}

    return _sized(make, list(_shrinking(PAGE)),
                  lambda: _gui(cache, index, started, {'list': ctx.cli('list', '--layer', layer, '--summary')}))


def structure_area(ctx, layer=None, area=None, offset=None):
    """GET /api/structure/area?layer=&area=&offset=: the Nodes of one type, by key, PAGE rows a page from `offset`.

    {result: {layer, area, total, offset, next, rows, cut}, gui}; a row as in `structure_unassigned`. Arguments are
    checked first; a type the layer does not have is NOT_FOUND.
    """
    layer = _layer(layer)
    if not isinstance(area, str) or not AREA.match(area):
        raise ValueError('area must be a type')
    offset = _offset(offset)
    started, cache, index = _start(ctx)
    members = index.area(layer, area)
    cli = {'list': ctx.cli('list', '--layer', layer, '--type', area, '--summary')}
    return _rows_answer(index, members[offset:offset + PAGE], len(members), offset, lambda: _gui(cache, index, started, cli),
                        {'layer': layer, 'area': area})


def structure_node(ctx, node_id):
    """GET /api/structure/node/{id}: {result: {node, source, listKey, steps, transitions, stepsCut, transitionsCut, broken, flow, cut}, gui}.

    `node` is the Node's {id, key, title, layer, type, lifecycle, summary}. `steps` are its stations ({label, actor?,
    system?, result?}); a state machine has `transitions` ({from, to, condition}), `from` and `to` the indexes of its
    stations (None: a state that is not among the stations sent). A Node without stations has `source: none`; one whose
    content cannot be read as steps carries `broken`. `flow` says whether it is a flow of its own (#structure/flow/{id}).
    """
    started, cache, index = _start(ctx)
    node = cache.query.get_node(node_id)
    read = read_steps(node)
    steps = read['steps']
    index.flow_table()
    fixed = {'node': {key: node[key] for key in ('id', 'key', 'title', 'layer', 'type', 'lifecycle')},
             'source': read['source'], 'listKey': read.get('listKey'), 'broken': read['broken'],
             'flow': node_id in index.by_id or node_id in index.children,
             'stepsCut': max(0, len(steps) - STATIONS), 'transitionsCut': max(0, len(read.get('transitions', [])) - TRANSITIONS)}
    fixed['node']['summary'] = summary(node)

    def make(chars):
        result = {**fixed, 'steps': _stations(read, chars), 'cut': None if chars == LABEL_CHARS else {'chars': chars}}
        if read['source'] == 'transitions':
            result['transitions'] = _transitions(read, chars)
        return {'result': result}

    return _sized(make, LABEL_CUTS, lambda: _gui(cache, index, started))
