"""Impact routes stored as one shared hop table.

A ChangeSet or prepared request whose impacts Core computed with routes keeps `impactHops`:
every step of the impact search trees Core walked, `{nodeId, edgeId, toNodeId}`, where `nodeId`
is the Edge's `from` and `toNodeId` its `to`. A candidate's route is the closure over these hops
from its own Node, so routes never need today's graph. An item that carries `viaEdgeIds`
(written by a caller, or computed without hops) uses that list instead.

For a candidate the closure is a superset of the per-candidate union of shortest paths, and
the union over all items equals that union exactly. Everything here is pure and iterative.
"""
from __future__ import annotations

import json

FIELDS = ('nodeId', 'edgeId', 'toNodeId')


def hop_key(hop):
    return hop['nodeId'], hop['edgeId'], hop['toNodeId']


def sorted_hops(hops):
    """Canonical hop list from (nodeId, edgeId, toNodeId) tuples or hop objects."""
    keys = {hop if isinstance(hop, tuple) else hop_key(hop) for hop in hops}
    return [dict(zip(FIELDS, key)) for key in sorted(keys)]


def hop_index(hops):
    """nodeId -> [(edgeId, toNodeId)], for many closures over one table."""
    index = {}
    for hop in hops or ():
        index.setdefault(hop['nodeId'], []).append((hop['edgeId'], hop['toNodeId']))
    return index


def route_hops(hops, node_id, index=None):
    """The hops reachable from node_id, sorted; a visited set keeps a cycle from looping."""
    index = hop_index(hops) if index is None else index
    seen, stack, found = {node_id}, [node_id], set()
    while stack:
        current = stack.pop()
        for edge_id, target in index.get(current, ()):
            found.add((current, edge_id, target))
            if target not in seen:
                seen.add(target)
                stack.append(target)
    return sorted_hops(found)


def _item(record, node_id):
    return next((item for item in record.get('impacts', []) if item.get('nodeId') == node_id), None)


def edge_ids(record, node_id, index=None):
    """Sorted Edge IDs of one impact item's route.

    The item's explicit `viaEdgeIds` when present; otherwise the closure over the record's
    `impactHops` from that Node (empty without hops).
    """
    item = _item(record, node_id)
    if item is not None and 'viaEdgeIds' in item:
        return sorted(item['viaEdgeIds'])
    return sorted({hop['edgeId'] for hop in route_hops(record.get('impactHops'), node_id, index)})


def all_edge_ids(record):
    """Every Edge ID any route of the record names: explicit lists plus all hop edges."""
    found = {hop['edgeId'] for hop in record.get('impactHops', [])}
    for item in record.get('impacts', []):
        found.update(item.get('viaEdgeIds', []))
    return found


def mentions(record, node_id):
    """Whether a hop names the Node at either end."""
    return any(node_id in (hop['nodeId'], hop['toNodeId']) for hop in record.get('impactHops', []))


def check_hops(hops, *edge_tables):
    """Why a ChangeSet's impactHops are unusable, as a message, or None: not strictly sorted (so not unique; the
    schemas leave this to Core), or a hop whose Edge is in none of the tables with the same endpoints."""
    keys = [hop_key(hop) for hop in hops or ()]
    if any(a >= b for a, b in zip(keys, keys[1:])):
        return 'impactHops must be sorted by (nodeId, edgeId, toNodeId) without duplicates'
    for hop in hops or ():
        if not any(hop['edgeId'] in table and table[hop['edgeId']]['from'] == hop['nodeId'] and
                   table[hop['edgeId']]['to'] == hop['toNodeId'] for table in edge_tables):
            return (f'impact hop {hop["nodeId"]} -{hop["edgeId"]}-> {hop["toNodeId"]}'
                    ' does not match an Edge of the start or final graph')
    return None


def set_impacts(change, items, hops):
    """Store computed impacts on a ChangeSet or prepared request.

    With hops the record keeps `impactHops` and computed items drop their `viaEdgeIds` (the
    closure replaces them). Without hops nothing else changes: every computed item already has
    `viaEdgeIds: []`.
    """
    if hops:
        change['impacts'] = [{k: v for k, v in item.items() if k != 'viaEdgeIds'} for item in items]
        change['impactHops'] = sorted_hops(hops)
    else:
        change['impacts'] = items
    return change


# --- Impact explanations (prepared request impactAnalysis) -----------------------------------------
# A content key whose name starts with ANNOTATION_PREFIX (`/content/x-codeObservations`) holds notes
# about the design (code observations, known gaps), not the design. Editing only such keys is stored,
# journaled and approved like any edit, but it seeds no impact propagation. watchPaths never reach it.
ANNOTATION_PREFIX = 'x-'


def annotation_path(path):
    """Whether a changed JSON Pointer lies under a top-level `/content/x-*` annotation key."""
    parts = path.split('/')
    return len(parts) >= 3 and parts[1] == 'content' and parts[2].startswith(ANNOTATION_PREFIX)


def annotation_only_operation(op):
    """Whether a recorded ChangeSet operation is a Node update whose patches (path and any `from`) all lie under
    `/content/x-*` annotation keys (x-conflicts included): it changes no design and owes no code
    (implementation_check.design_targets)."""
    patches = op.get('patch')
    return (op.get('entity') == 'node' and op.get('action') == 'update' and isinstance(patches, list)
            and bool(patches) and all(isinstance(patch, dict) and isinstance(patch.get('path'), str)
                                      and annotation_path(patch['path'])
                                      and ('from' not in patch or annotation_path(str(patch['from'])))
                                      for patch in patches))


def propagates(edge):
    """An Edge version that is impact ground: confirmed and not related_to (suggested Edges never are)."""
    return edge is not None and edge.get('status') == 'confirmed' and edge.get('type') != 'related_to'


def confirmation_only(change, before, after):
    """Whether an Edge update only confirms a relation the model holds already: a suggested or rejected version
    becomes confirmed with the same endpoints and type (an Edge decision: inspan finish --confirm-edge, the GUI
    Review tab, an update_edge of /status)."""
    return (change == 'update' and before is not None and after is not None and not propagates(before)
            and propagates(after) and all(before.get(key) == after.get(key) for key in ('from', 'to', 'type')))


class ImpactAnalysis:
    """What Core analysed for one request and why each candidate is one.

    Seeds are the Nodes whose change propagates to their confirmed dependents; `notPropagated` names the
    changes Core analysed and did not propagate; `causes` maps each candidate to the changes that made it one.
    The candidates themselves stay in `impacts` (format unchanged); this is evidence beside them.
    """

    def __init__(self):
        self.seeds, self.skipped, self.causes, self.relations = {}, [], {}, {}
        self.direct = set()  # sources of a confirmation_only update: a candidate in their own right, never a seed

    def _seed(self, node_id, change, paths=None, edge_id=None):
        seed = self.seeds.setdefault(node_id, {'nodeId': node_id, 'changes': set(), 'paths': set(),
                                               'whole': False, 'edgeIds': set()})
        seed['changes'].add(change)
        if paths is None and change != 'relation':
            seed['whole'] = True
        seed['paths'].update(paths or ())
        if edge_id:
            seed['edgeIds'].add(edge_id)

    def node_change(self, node_id, change, paths=None):
        """The paths to seed for a Node change: None (whole Node), a list, or False (nothing propagates).

        `change` is content, lifecycle, delete, restore or repair; only content carries paths.
        """
        if paths is None:
            self._seed(node_id, change)
            return None
        design = [path for path in paths if not annotation_path(path)]
        notes = sorted({path for path in paths if annotation_path(path)})
        if notes:
            self.skipped.append({'nodeId': node_id, 'paths': notes, 'reason': 'annotation_only'})
        if not design and paths:
            return False
        self._seed(node_id, change, design)
        return design

    def relation_change(self, change, before, after):
        """Whether an Edge create/update/delete seeds its source: only when a version propagates.

        A propagating change also makes the source(s) a candidate in their own right
        (relation_change cause); a suggested or related_to change is listed as not propagated. The confirmation of
        a relation already in the model (confirmation_only: an update that makes a suggested or rejected Edge
        confirmed and keeps its endpoints and type) is listed as not propagated too: no Node content changes, so the
        source's own dependents have nothing new. The source itself stays a candidate (`direct`, no seed): a change
        of the target made while the Edge did not propagate reached it only as a suggested-only warning, so the
        confirmation is where it is checked against the target's current content.
        """
        edge = after if after is not None else before
        if not (propagates(before) or propagates(after)):
            self.skipped.append({'edgeId': edge['id'], 'reason': 'non_propagating_relation'})
            return []
        only = confirmation_only(change, before, after)
        if only:
            self.skipped.append({'edgeId': edge['id'], 'reason': 'confirmation_only'})
        sources = []
        for version in (before, after):
            if version is not None and version['from'] not in sources:
                sources.append(version['from'])
        for source in sources:
            if only:
                self.direct.add(source)
            else:
                self._seed(source, 'relation', edge_id=edge['id'])
            self.relations.setdefault(source, []).append({
                'kind': 'relation_change', 'edgeId': edge['id'], 'edgeType': edge['type'], 'direction': 'outgoing',
                'change': change, 'toNodeId': edge['to']})
        return [] if only else sources

    def reached(self, candidate, seed, edge):
        """A candidate found from a seed's search; `edge` runs from the candidate toward the seed."""
        self.add_cause(candidate, {'kind': 'upstream_change', 'nodeId': seed, 'edgeId': edge['id'],
                                   'edgeType': edge['type'], 'direction': 'outgoing'})

    def add_cause(self, candidate, cause):
        listed = self.causes.setdefault(candidate, [])
        if cause not in listed:
            listed.append(cause)

    def report(self, impacts):
        """The impactAnalysis object for these final candidates; plan-only items say so."""
        for item in impacts:
            for cause in self.relations.get(item['nodeId'], ()):
                self.add_cause(item['nodeId'], cause)
        causes = {}
        for item in impacts:
            listed = self.causes.get(item['nodeId']) or [{'kind': 'plan_listed'}]
            causes[item['nodeId']] = sorted(listed, key=lambda c: (c['kind'], c.get('nodeId', ''), c.get('edgeId', '')))
        seeds = []
        for node_id in sorted(self.seeds):
            seed = self.seeds[node_id]
            entry = {'nodeId': node_id, 'changes': sorted(seed['changes'])}
            if seed['paths'] and not seed['whole']:
                entry['paths'] = sorted(seed['paths'])
            if seed['edgeIds']:
                entry['edgeIds'] = sorted(seed['edgeIds'])
            seeds.append(entry)
        skipped = sorted({json_key(item): item for item in self.skipped}.values(), key=json_key)
        return {'status': 'computed', 'seeds': seeds, 'notPropagated': skipped, 'causes': causes}


def json_key(value):
    return json.dumps(value, sort_keys=True)
