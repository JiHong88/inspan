"""Business steps of the L1 flows for the GUI steps tab (GET /api/steps). Read only.

One lane per L1 `workflow`, `domain_rule` or `archive_policy` Node. Its stations come from the
Node's own content, first rule that applies: `steps` (strings, objects, or {items: [...]}), a
state machine (states as stations, transitions as arrows), another ordered list (`flows`,
`matchingFlow`, `processing`; shown as a guess), else none. Nothing is matched by text: a link
or a file sits at a step only when an Edge's watchPaths or a binding's nodePath points at it;
every other link is flow level. Each lane is computed on its own. A lane whose content cannot
be read as steps carries `broken` and no stations but keeps its links, children, files and
dependents; broken L1 records from the store partition become lanes too (nothing of them is
followed; `broken.unfollowed` counts the Edges into them).
`dependents` lists every Node resting on a lane by depth (1 = its links), `stepDependents` the
same per step, each step walked on its own; an L3 child carries its own links (at its own steps),
files and dependents the same way. `nodes` holds their title, summary and confirmed files once
for all lanes and children.
"""
from ..core.validate import compact_broken

LANE_TYPES = ('workflow', 'domain_rule', 'archive_policy')
CHIP_TYPES = ('role', 'glossary')
CHILD = ('L3', 'user_flow')
CHILD_EDGES = ('implements', 'depends_on')
# Edge types that say "rests on"; related_to has no direction.
FLOW_TYPES = ('depends_on', 'implements', 'constrained_by', 'verifies')
LIVE = ('confirmed', 'suggested')  # rejected Edges are not drawn
LABEL_KEYS = ('step', 'name', 'title', 'what')
ACTOR_KEYS = ('person', 'actor')
PLAIN_KEYS = ('system', 'result')
LISTS = ('flows', 'matchingFlow', 'processing')
COMPACT = ('key', 'layer', 'type', 'title', 'lifecycle')
MAX_DEPENDENTS = 300  # per lane and per step; the rest is counted in dependentsCut / cut
LAYERS = ('L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6')


class FlowError(ValueError):
    """A lane whose content cannot be read as steps; it is shown with this code and message."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _kind(value):
    return 'null' if value is None else 'list' if isinstance(value, list) else type(value).__name__


def station(item, path):
    """One step: a text, or an object whose label is its first step|name|title|what text.

    actor comes from person|actor, system and result from the same keys; every other key
    (and a label key that is not text) stays in `extra`.
    """
    if isinstance(item, str):
        return {'path': path, 'label': item}
    if not isinstance(item, dict):
        raise FlowError('STEP_ITEM', f'{path} is {_kind(item)}, not a text or an object')
    out = {'path': path, 'label': None}
    used = set()
    for name, keys in (('label', LABEL_KEYS), ('actor', ACTOR_KEYS), *((k, (k,)) for k in PLAIN_KEYS)):
        found = next((k for k in keys if isinstance(item.get(k), str)), None)
        if found is not None:
            out[name] = item[found]
            used.add(found)
    extra = {k: v for k, v in item.items() if k not in used}
    if extra:
        out['extra'] = extra
    return out


def is_state_machine(content):
    """Same test as content.mjs isStateMachine: text states and {from, to} transitions."""
    states, transitions = content.get('states'), content.get('transitions')
    return (isinstance(states, list) and all(isinstance(s, str) for s in states) and isinstance(transitions, list)
            and all(isinstance(t, dict) and 'from' in t and 'to' in t for t in transitions))


def extract(content):
    """{source, steps, ...} of one Node's content; FlowError when it cannot be read as steps."""
    if not isinstance(content, dict):
        raise FlowError('CONTENT_SHAPE', f'content is {_kind(content)}, not an object')
    steps = content.get('steps')
    if steps is not None:
        base = '/content/steps'
        if isinstance(steps, dict) and isinstance(steps.get('items'), list):
            steps, base = steps['items'], base + '/items'
        elif not isinstance(steps, list):
            raise FlowError('STEPS_SHAPE', f'content.steps is {_kind(steps)}, neither a list nor {{items: [...]}}')
        if steps:
            return {'source': 'steps', 'steps': [station(item, f'{base}/{i}') for i, item in enumerate(steps)]}
    if is_state_machine(content) and content['states']:
        return {'source': 'transitions',
                'steps': [{'path': f'/content/states/{i}', 'label': s} for i, s in enumerate(content['states'])],
                'states': list(content['states']),
                'transitions': [{'from': t['from'], 'to': t['to'], 'condition': t.get('condition'),
                                 'path': f'/content/transitions/{i}'} for i, t in enumerate(content['transitions'])]}
    for key in LISTS:
        value = content.get(key)
        if isinstance(value, list) and value and all(isinstance(v, (str, dict)) for v in value):
            return {'source': 'list', 'listKey': key,
                    'steps': [station(item, f'/content/{key}/{i}') for i, item in enumerate(value)]}
    rules = content.get('rules')
    return {'source': 'none', 'steps': [], 'rules': len(rules) if isinstance(rules, list) else 0}


def _under(pointer, path):
    return isinstance(pointer, str) and (pointer == path or pointer.startswith(path + '/'))


def anchors(flow, pointers):
    """The station paths `pointers` point at or into, in pointer order; [] is flow level.

    A transition pointer sits at its `from` state. A pointer to the whole list (/content/steps)
    stays flow level: it does not name one step.
    """
    out = []
    for pointer in pointers or ():
        for step in flow['steps']:
            if _under(pointer, step['path']) and step['path'] not in out:
                out.append(step['path'])
        for t in flow.get('transitions', ()):
            if _under(pointer, t['path']) and t['from'] in flow['states']:
                path = f'/content/states/{flow["states"].index(t["from"])}'
                if path not in out:
                    out.append(path)
    return out


def anchor(flow, pointers):
    """The first station path `pointers` point at or into, or None (flow level)."""
    found = anchors(flow, pointers)
    return found[0] if found else None


def _link(flow, source, edge):
    """One Edge into a flow: `at` is the first step its watchPaths point at, `ats` every one."""
    ats = anchors(flow, edge.get('watchPaths'))
    return {**_compact(source), 'edgeId': edge['id'], 'edgeType': edge['type'], 'status': edge['status'],
            'at': ats[0] if ats else None, 'ats': ats}


def _compact(node):
    return {'nodeId': node['id'], **{key: node.get(key) for key in COMPACT}}


def _sort_key(*values):
    return tuple(str(v) for v in values)  # keys of broken or odd records must never compare mixed types


class StepIndex:
    """Edges and bindings of one snapshot, indexed once for every lane."""

    def __init__(self, query):
        self.query = query
        self.incoming = {}
        for edge in query.edges.values():
            if edge['type'] in FLOW_TYPES and edge['status'] in LIVE and edge['from'] != edge['to']:
                self.incoming.setdefault(edge['to'], []).append(edge)
        self.bindings = {}
        for artifact in query.artifacts.values():
            for binding in artifact['bindings']:
                self.bindings.setdefault(binding['nodeId'], []).append((artifact, binding))

    def files(self, node_id, flow=None):
        """Confirmed file bindings of one Node; with `flow`, each at the station its nodePath points at."""
        return [{'artifactId': artifact['id'], 'path': artifact['path'], 'relation': binding['relation'],
                 'status': binding['status'], 'nodePath': binding.get('nodePath'),
                 'at': anchor(flow, [binding.get('nodePath')]) if flow and binding.get('nodePath') else None}
                for artifact, binding in self.bindings.get(node_id, ()) if binding['status'] == 'confirmed']


def lane(index, node, lanes):
    """One L1 lane: its stations, the lanes after it, its L3 user_flow children, links and files.

    A lane whose content cannot be read as steps has no stations and carries `broken`; what rests
    on it is still followed, every link at flow level.
    """
    query = index.query
    flow = {**_compact(node), **read_steps(node)}
    nexts, links, children = {}, [], {}
    for edge in sorted(index.incoming.get(node['id'], ()), key=lambda e: _sort_key(e['id'])):
        source = query.nodes.get(edge['from'])
        if source is None:
            continue
        if edge['from'] in lanes and edge['type'] == 'depends_on':
            # The lane that depends on this one comes after it; a confirmed Edge wins over a suggested one.
            if nexts.get(edge['from'], {}).get('status') != 'confirmed':
                nexts[edge['from']] = {'nodeId': edge['from'], 'edgeId': edge['id'], 'status': edge['status']}
            continue
        links.append(_link(flow, source, edge))
        if (source.get('layer'), source.get('type')) == CHILD and edge['type'] in CHILD_EDGES:
            # One child per Node though several Edges may tie it here; a confirmed Edge wins, as for nexts.
            if children.get(edge['from'], {}).get('status') != 'confirmed':
                children[edge['from']] = child(source, edge)
    flow['children'] = sorted(children.values(), key=lambda c: _sort_key(c['key'], c['nodeId']))
    for kid in flow['children']:
        rests(index, kid, child_links(index, kid, lanes), lanes)
    rests(index, flow, links, lanes)
    flow['next'] = sorted(nexts.values(), key=lambda n: _sort_key(n['nodeId']))
    return flow


def child_links(index, kid, lanes):
    """Links into an L3 child, anchored at its own steps; lanes (its parent among them) are left out."""
    query = index.query
    out = []
    for edge in sorted(index.incoming.get(kid['nodeId'], ()), key=lambda e: _sort_key(e['id'])):
        source = query.nodes.get(edge['from'])
        if source is None or edge['from'] in lanes:
            continue
        out.append(_link(kid, source, edge))
    return out


def rests(index, flow, links, lanes):
    """Sets links (step links first, in step order), files, dependents and stepDependents on a lane or a child."""
    order = {step['path']: i for i, step in enumerate(flow['steps'])}
    links.sort(key=lambda l: (order.get(l['at'], len(order)),) + _sort_key(l['layer'], l['key'], l['edgeId']))
    # One row per file and relation: bound to the flow itself (`direct`) and/or through the
    # confirmed links one step down (`via`, their Node IDs).
    files = {}
    for found in index.files(flow['nodeId'], flow):
        row = files.setdefault((found['artifactId'], found['relation']), {**found, 'direct': True, 'via': []})
        row['at'] = row['at'] or found['at']
    for link in links:
        if link['status'] != 'confirmed':
            continue
        for found in index.files(link['nodeId']):
            row = files.setdefault((found['artifactId'], found['relation']),
                                   {**found, 'nodePath': None, 'direct': False, 'via': []})
            if link['nodeId'] not in row['via']:
                row['via'].append(link['nodeId'])
    rows, cut, layers = _capped(index, dependents(index, flow, links, lanes))
    flow.update(links=links, files=sorted(files.values(), key=lambda f: (not f['direct'],) + _sort_key(f['path'], f['relation'])),
                dependents=rows, dependentsCut=cut, dependentsLayers=layers,
                stepDependents=step_dependents(index, flow, links, lanes))


def _first_rows(flow, links):
    """Depth 1: one row per linked Node in link order (a confirmed link wins; `edges` lists all its
    links here, `ats` every step they point at)."""
    rows, first = [], {}
    for link in links:
        row = first.get(link['nodeId'])
        if row is None:
            row = first[link['nodeId']] = {'nodeId': link['nodeId'], 'depth': 1, 'from': flow['nodeId'], 'fromKey': flow['key'],
                                           'edgeId': link['edgeId'], 'edgeType': link['edgeType'], 'status': link['status'],
                                           'at': link['at'], 'ats': [], 'edges': []}
            rows.append(row)
        elif row['status'] != 'confirmed' and link['status'] == 'confirmed':
            row.update(edgeId=link['edgeId'], edgeType=link['edgeType'], status='confirmed', at=link['at'])
        row['edges'].append(link['edgeId'])
        row['ats'].extend(at for at in link['ats'] if at not in row['ats'])
    return rows


def _walk(index, flow, rows, lanes):
    """`rows` (depth 1) and every row below them, nearest first.

    Deeper rows rest on a confirmed row one depth up through a confirmed Edge; the walk never
    enters another lane (those are `next`) or the flow itself. `from` is the Node a row rests on.
    """
    query = index.query
    rows = list(rows)
    seen = {flow['nodeId']} | set(lanes) | {row['nodeId'] for row in rows}
    front = [row for row in rows if row['status'] == 'confirmed' and row['nodeId'] not in lanes]
    depth = 1
    while front:
        depth += 1
        reached = []
        for parent in front:
            for edge in sorted(index.incoming.get(parent['nodeId'], ()), key=lambda e: _sort_key(e['id'])):
                if edge['status'] != 'confirmed' or edge['from'] in seen or edge['from'] not in query.nodes:
                    continue
                seen.add(edge['from'])
                reached.append({'nodeId': edge['from'], 'depth': depth, 'from': parent['nodeId'],
                                'fromKey': query.nodes[parent['nodeId']].get('key'), 'edgeId': edge['id'],
                                'edgeType': edge['type'], 'status': 'confirmed', 'at': None, 'ats': [], 'edges': [edge['id']]})
        node = query.nodes.get
        reached.sort(key=lambda r: _sort_key(node(r['nodeId']).get('layer'), node(r['nodeId']).get('key'), r['nodeId']))
        rows.extend(reached)
        front = reached
    return rows


def _capped(index, rows):
    """(the first MAX_DEPENDENTS rows, how many were left out, [{layer, n}] over all of them)."""
    counts = {}
    for row in rows:
        layer = index.query.nodes[row['nodeId']].get('layer')
        layer = layer if isinstance(layer, str) else ''
        counts[layer] = counts.get(layer, 0) + 1
    layers = [{'layer': layer, 'n': n} for layer, n in sorted(counts.items(), key=lambda c: (c[0] not in LAYERS, c[0]))]
    return rows[:MAX_DEPENDENTS], max(0, len(rows) - MAX_DEPENDENTS), layers


def dependents(index, flow, links, lanes):
    """[{nodeId, depth, from, fromKey, edgeId, edgeType, status, at, ats, edges}] of one lane, uncut.

    Depth 1 is one row per linked Node; deeper rows are named after the first row that reached
    them, so this list says how far a Node is from the flow, not which step it rests on (that is
    `step_dependents`).
    """
    return _walk(index, flow, _first_rows(flow, links), lanes)


def step_dependents(index, flow, links, lanes):
    """{station path: {rows, cut, layers}} for every station a link points at.

    Each step is walked on its own: depth 1 is the Nodes whose link points at this step (status and
    Edge of that link), below them everything resting on a confirmed one. A Node therefore shows at
    every step it rests on, also when the lane-wide walk reached it through another Node first or
    when it is a flow-level link of the lane as well.
    """
    out = {}
    for step in flow['steps']:
        here = sorted(({**link, 'at': step['path'], 'ats': [step['path']]} for link in links if step['path'] in link['ats']),
                      key=lambda l: _sort_key(l['layer'], l['key'], l['edgeId']))
        if here:
            rows, cut, layers = _capped(index, _walk(index, flow, _first_rows(flow, here), lanes))
            out[step['path']] = {'rows': rows, 'cut': cut, 'layers': layers}
    return out


def dependent_nodes(index, flows):
    """{nodeId: compact + summary + confirmed files} for every row of every lane's dependents."""
    out = {}
    for flow in flows:
        for row in [r for f in (flow, *flow.get('children', ())) for r in
                    (*f.get('dependents', ()), *(r for found in f.get('stepDependents', {}).values() for r in found['rows']))]:
            nid = row['nodeId']
            if nid in out:
                continue
            node = index.query.nodes[nid]
            files = {(f['path'], f['relation']) for f in index.files(nid)}
            out[nid] = {**_compact(node), 'summary': node.get('summary') if isinstance(node.get('summary'), str) else None,
                        'files': [{'path': p, 'relation': r} for p, r in sorted(files, key=lambda f: _sort_key(*f))]}
    return out


def read_steps(node):
    """{broken, description, source, steps, ...} of one Node: `extract`, or no stations and `broken`."""
    content = node.get('content')
    description = content.get('description') if isinstance(content, dict) else None
    out = {'broken': None, 'description': description if isinstance(description, str) else None}
    try:
        out.update(extract(content))
    except FlowError as exc:
        out.update(source='none', steps=[], broken={'code': exc.code, 'message': str(exc)})
    return out


def child(node, edge):
    """An L3 user_flow under a lane, with its own steps; `rests` adds its links, files and dependents."""
    return {**_compact(node), 'edgeId': edge['id'], 'edgeType': edge['type'], 'status': edge['status'],
            **read_steps(node), 'next': []}


def _unfollowed():
    """What a lane that could not be followed carries; its `broken.unfollowed` counts the Edges into it."""
    return {'description': None, 'source': 'none', 'steps': [], 'next': [], 'links': [], 'children': [], 'files': [],
            'dependents': [], 'dependentsCut': 0, 'dependentsLayers': [], 'stepDependents': {}}


def broken_lane(index, node, exc):
    """The last resort for a lane that raised while it was read: nothing of it is followed."""
    code = getattr(exc, 'code', 'UNREADABLE')
    message = str(exc) if isinstance(exc, FlowError) else f'{type(exc).__name__}: {exc}'
    return {**_compact(node), **_unfollowed(),
            'broken': {'code': code, 'message': message, 'unfollowed': len(index.incoming.get(node['id'], ()))}}


def broken_record_lanes(query):
    """Broken Node records whose readable hint says L1 and a lane type (or no type): lanes with BROKEN_RECORD.

    The model keeps the Edges of a broken record out of every walk (`detached`), so nothing is
    listed under such a lane; `broken.unfollowed` counts the live flow Edges that point at it.
    """
    into = {}
    for found in query.detached.values():
        edge = found['edge']
        if edge.get('type') in FLOW_TYPES and edge.get('status') in LIVE and edge.get('from') != edge.get('to'):
            into[edge.get('to')] = into.get(edge.get('to'), 0) + 1
    seen, out = set(), []
    for entry in query.broken:
        hint = entry['hint']
        if (entry['entity'] != 'node' or entry['id'] in seen or entry['id'] in query.nodes or
                hint.get('layer') != 'L1' or hint.get('type', LANE_TYPES[0]) not in LANE_TYPES):
            continue
        seen.add(entry['id'])
        out.append({'nodeId': entry['id'], **{key: hint.get(key) for key in COMPACT}, 'key': hint.get('key') or entry['id'],
                    **_unfollowed(),
                    'broken': {'code': 'BROKEN_RECORD', 'message': compact_broken(entry)['error'],
                               'path': entry['path'], 'cause': entry['cause'], 'unfollowed': into.get(entry['id'], 0)}})
    return out


def broken_links(query, ids):
    """Edges touching a lane that cannot be followed: detached ones and broken Edge records."""
    detached = sum(1 for d in query.detached.values() if {d['edge']['from'], d['edge']['to']} & ids)
    records = sum(1 for e in query.broken if e['entity'] == 'edge' and {e['hint'].get('from'), e['hint'].get('to')} & ids)
    return detached + records


def steps_flows(query):
    """{flows, chips, nodes, brokenLinks} of one ModelQuery; flows sorted by key (the GUI orders lanes by `next`)."""
    nodes = [n for n in query.nodes.values() if n.get('layer') == 'L1']
    lanes = {n['id'] for n in nodes if n.get('type') in LANE_TYPES}
    index = StepIndex(query)
    flows = []
    for node in nodes:
        if node['id'] not in lanes:
            continue
        try:
            flows.append(lane(index, node, lanes))
        except (FlowError, TypeError, ValueError, KeyError, AttributeError) as exc:
            flows.append(broken_lane(index, node, exc))
    flows.extend(broken_record_lanes(query))
    flows.sort(key=lambda f: _sort_key(f['key'], f['nodeId']))
    chips = sorted((_compact(n) for n in nodes if n.get('type') in CHIP_TYPES), key=lambda c: _sort_key(c['type'], c['key']))
    return {'flows': flows, 'chips': chips, 'nodes': dependent_nodes(index, flows),
            'brokenLinks': broken_links(query, {f['nodeId'] for f in flows})}


def steps_payload(ctx):
    """GET /api/steps: the L1 business flows of the cached snapshot. Nothing is written or repaired."""
    cache = ctx.cache.current()
    return {'result': steps_flows(cache.query),
            'gui': {'snapshotHash': cache.snapshot_hash,
                    'cli': {'list': ctx.cli('list', '--layer', 'L1', '--summary'),
                            # one line: validate, compile, prepare, and apply (or name the approval to give)
                            'change': ctx.cli('change', 'steps.proposal.json')}}}
