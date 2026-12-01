"""Deterministic 7-layer column layout for report diagrams and the GUI's related-Node payload.

Layers L0..L6 are fixed columns from left to right; Nodes of an unknown layer go to
one last column. Inside a column, rows start in key order and are reordered by two
barycenter sweeps (left to right using neighbours on the left, then right to left)
to reduce Edge crossings; equal barycenters follow key order, then Node ID. The result is kept only when it has
no more crossings than plain key order. A column with more than `max_rows` Nodes
wraps into side-by-side sub-columns and sets `overflow`; `layer_gap` adds space between
layers so wrapped sub-columns stay visibly grouped.

Pure function: the same Nodes and Edges always give the same coordinates. The report
draws SVG from them; /api/nodes/{id}/related returns them with its payload (`gui.layout`).
"""
from collections import defaultdict
from math import ceil

LAYERS = ('L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6')
OTHER = 'other'
SWEEPS = 2


def _column(layer):
    return LAYERS.index(layer) if layer in LAYERS else len(LAYERS)


def _pairs(edges, column, known):
    """Edges between two different columns as (left node, right node)."""
    pairs = []
    for edge in edges:
        a, b = edge['from'], edge['to']
        if a not in known or b not in known or column[a] == column[b]:
            continue
        pairs.append((a, b) if column[a] < column[b] else (b, a))
    return pairs


def crossings(pairs, column, rank):
    """Crossings among Edges that join the same two columns (the layered-drawing measure)."""
    groups = defaultdict(list)
    for a, b in pairs:
        groups[(column[a], column[b])].append((rank[a], rank[b]))
    total = 0
    for items in groups.values():
        items.sort()
        for i, (a1, b1) in enumerate(items):
            for a2, b2 in items[i + 1:]:
                if a1 != a2 and b1 > b2:
                    total += 1
    return total


def _offsets(order):
    """Row position centred on 0 so short columns sit in the middle of tall ones."""
    position = {}
    for ids in order.values():
        middle = (len(ids) - 1) / 2
        for row, nid in enumerate(ids):
            position[nid] = row - middle
    return position


def _sweep(order, neighbours, columns, position, sort_key):
    for col in columns:
        ids = order[col]
        def key(nid):
            near = neighbours[nid]
            return (sum(position[n] for n in near) / len(near) if near else position[nid], sort_key[nid])
        order[col] = sorted(ids, key=key)
        middle = (len(ids) - 1) / 2
        for row, nid in enumerate(order[col]):
            position[nid] = row - middle


def layout(nodes, edges, *, column_gap=180, row_gap=80, layer_gap=60, max_rows=60):
    """{positions: {nodeId: {x, y, column, row, layer}}, bands, overflow, crossings}."""
    if column_gap <= 0 or row_gap <= 0 or layer_gap < 0 or max_rows < 1:
        raise ValueError('column_gap, row_gap and max_rows must be positive; layer_gap nonnegative')
    nodes = sorted(nodes, key=lambda n: (_column(n['layer']), n['key'], n['id']))
    column = {n['id']: _column(n['layer']) for n in nodes}
    sort_key = {n['id']: (n['key'], n['id']) for n in nodes}
    pairs = _pairs(edges, column, column)
    baseline = defaultdict(list)
    for n in nodes:
        baseline[column[n['id']]].append(n['id'])
    columns = sorted(baseline)

    order = {col: list(ids) for col, ids in baseline.items()}
    position = _offsets(order)
    left, right = defaultdict(list), defaultdict(list)
    for a, b in pairs:
        right[a].append(b)
        left[b].append(a)
    # Barycenters use the position of neighbours; equal barycenters fall back to key order, then Node ID.
    # A Node with no neighbours on the sweep side keeps its current position.
    for _ in range(SWEEPS):
        _sweep(order, left, columns, position, sort_key)
        _sweep(order, right, columns[::-1], position, sort_key)
    rank = {nid: row for ids in order.values() for row, nid in enumerate(ids)}
    base_rank = {nid: row for ids in baseline.values() for row, nid in enumerate(ids)}
    found, plain = crossings(pairs, column, rank), crossings(pairs, column, base_rank)
    if found > plain:
        order, rank, found = baseline, base_rank, plain

    positions, bands, x = {}, [], 0
    for col in columns:
        ids = order[col]
        width = ceil(len(ids) / max_rows)
        rows = min(len(ids), max_rows)
        layer = LAYERS[col] if col < len(LAYERS) else OTHER
        for index, nid in enumerate(ids):
            sub, row = divmod(index, max_rows)
            in_column = min(rows, len(ids) - sub * max_rows)
            positions[nid] = {'x': x + sub * column_gap, 'y': round((row - (in_column - 1) / 2) * row_gap, 3),
                              'column': col, 'row': index, 'layer': layer}
        bands.append({'layer': layer, 'column': col, 'count': len(ids), 'x': x,
                      'width': (width - 1) * column_gap, 'subColumns': width})
        x += width * column_gap + layer_gap
    return {'positions': positions, 'bands': bands, 'crossings': found,
            'overflow': any(len(ids) > max_rows for ids in order.values()),
            'columnGap': column_gap, 'rowGap': row_gap, 'layerGap': layer_gap}


def file_column(placed, artifacts, node_ids, *, max_rows=60):
    """Registered files as one more column right of the layers, for the GUI's code-link overlay.

    Only bindings to the given Nodes are drawn. Files are ordered by the average height of the
    Nodes they are bound to (then path), so links run mostly sideways; the column wraps like a
    layer column. Links are (file, Node, relation) once each; a file with several unit bindings
    to the same Node still gets one line per relation.
    """
    node_ids = set(node_ids)
    positions, gap = placed['positions'], placed['columnGap']
    rows = []
    links = {}
    for artifact in artifacts:
        bound = [b for b in artifact['bindings'] if b['nodeId'] in node_ids]
        if not bound:
            continue
        ys = [positions[b['nodeId']]['y'] for b in bound if b['nodeId'] in positions]
        rows.append((sum(ys) / len(ys) if ys else 0, artifact['path'], artifact['id']))
        for binding in bound:
            key = (artifact['id'], binding['nodeId'], binding['relation'])
            # A confirmed binding wins over a suggested one for the same file, Node and relation.
            if key not in links or binding['status'] == 'confirmed':
                links[key] = binding['status']
    rows.sort()
    bands = placed['bands']
    start = bands[-1]['x'] + bands[-1]['width'] + gap + placed['layerGap'] if bands else 0
    width = max(1, ceil(len(rows) / max_rows))
    out = {}
    for index, (_, _, aid) in enumerate(rows):
        sub, row = divmod(index, max_rows)
        in_column = min(max_rows, len(rows) - sub * max_rows)
        out[aid] = {'x': start + sub * gap, 'y': round((row - (in_column - 1) / 2) * placed['rowGap'], 3), 'row': index}
    return {'positions': out,
            'band': {'layer': 'files', 'count': len(rows), 'x': start, 'width': (width - 1) * gap, 'subColumns': width},
            'links': [{'id': f'code:{aid}:{nid}:{relation}', 'from': aid, 'to': nid, 'relation': relation, 'status': status}
                      for (aid, nid, relation), status in sorted(links.items())]}
