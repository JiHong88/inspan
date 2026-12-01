"""graph_layout: one deterministic 7-layer column layout for the GUI canvas and report diagrams."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from pathlib import Path
import random
import unittest

from project_support import example_copy
from inspan.core.query import ModelQuery
from inspan.report.graph_layout import LAYERS, _pairs, crossings, file_column, layout

ROOT = Path(__file__).resolve().parents[1]


def node(index, layer, key=None):
    return {'id': f'n_{index:04d}', 'key': key or f'K-{index:04d}', 'layer': layer}


def edge(a, b):
    return {'from': f'n_{a:04d}', 'to': f'n_{b:04d}'}


def key_order_crossings(nodes, edges):
    """Crossings of the plain layout: columns by layer, rows by key."""
    column = {n['id']: LAYERS.index(n['layer']) if n['layer'] in LAYERS else len(LAYERS) for n in nodes}
    rank = {}
    for col in set(column.values()):
        ids = sorted((n for n in nodes if column[n['id']] == col), key=lambda n: (n['key'], n['id']))
        rank.update({n['id']: row for row, n in enumerate(ids)})
    return crossings(_pairs(edges, column, column), column, rank)


class LayoutTests(unittest.TestCase):
    def test_todolist_layout_is_fixed(self):
        query = ModelQuery(example_copy(self, ROOT / 'tests/fixtures/todolist/.inspan'))
        placed = layout(list(query.nodes.values()), list(query.edges.values()))
        cells = {query.nodes[nid]['key']: (p['column'], p['row'], p['x'], p['y']) for nid, p in placed['positions'].items()}
        self.assertEqual(cells, {
            'FND-001': (0, 0, 0, 0.0), 'DOM-001': (1, 0, 240, 0.0), 'PRD-001': (2, 0, 480, 0.0),
            'UX-001': (3, 0, 720, 0.0), 'ARC-001': (4, 0, 960, 0.0), 'ENG-001': (5, 0, 1200, 0.0),
            'FEAT-001': (6, 0, 1440, -40.0), 'FEAT-002': (6, 1, 1440, 40.0)})
        self.assertEqual((placed['crossings'], placed['overflow']), (0, False))
        self.assertEqual([b['layer'] for b in placed['bands']], list(LAYERS))

    def test_equal_barycenters_follow_key_order_not_node_id(self):
        nodes = [{'id': 'n_z', 'key': 'A', 'layer': 'L1'}, {'id': 'n_a', 'key': 'B', 'layer': 'L1'},
                 {'id': 'n_m', 'key': 'H', 'layer': 'L0'}]
        edges = [{'from': 'n_m', 'to': 'n_z'}, {'from': 'n_m', 'to': 'n_a'}]
        rows = {nid: p['row'] for nid, p in layout(nodes, edges)['positions'].items()}
        self.assertEqual((rows['n_z'], rows['n_a']), (0, 1))

    def test_same_input_gives_same_output_in_any_order(self):
        rng = random.Random(3)
        nodes = [node(i, LAYERS[i % 7]) for i in range(80)]
        edges = [edge(rng.randrange(80), rng.randrange(80)) for _ in range(160)]
        first = layout(nodes, edges)
        shuffled_nodes, shuffled_edges = nodes[:], edges[:]
        rng.shuffle(shuffled_nodes)
        rng.shuffle(shuffled_edges)
        self.assertEqual(layout(shuffled_nodes, shuffled_edges)['positions'], first['positions'])

    def test_columns_follow_layer_order_and_unknown_layers_go_last(self):
        nodes = [node(1, 'L6'), node(2, 'L0'), node(3, 'X9'), node(4, 'L3')]
        placed = layout(nodes, [])
        xs = {n['layer']: placed['positions'][n['id']]['x'] for n in nodes}
        self.assertLess(xs['L0'], xs['L3'])
        self.assertLess(xs['L3'], xs['L6'])
        self.assertLess(xs['L6'], xs['X9'])
        self.assertEqual(placed['bands'][-1]['layer'], 'other')

    def test_barycenter_never_has_more_crossings_than_key_order(self):
        for seed in range(12):
            rng = random.Random(seed)
            nodes = [node(i, LAYERS[rng.randrange(7)]) for i in range(60)]
            edges = [edge(rng.randrange(60), rng.randrange(60)) for _ in range(90)]
            with self.subTest(seed=seed):
                self.assertLessEqual(layout(nodes, edges)['crossings'], key_order_crossings(nodes, edges))

    def test_barycenter_untangles_a_crossed_pair(self):
        # Key order puts A1 above A2 and B1 above B2, but A1-B2 and A2-B1 cross.
        nodes = [node(1, 'L0', 'A1'), node(2, 'L0', 'A2'), node(3, 'L1', 'B1'), node(4, 'L1', 'B2')]
        edges = [edge(1, 4), edge(2, 3)]
        self.assertEqual(key_order_crossings(nodes, edges), 1)
        self.assertEqual(layout(nodes, edges)['crossings'], 0)

    def test_overflow_boundary_wraps_columns(self):
        at_limit = layout([node(i, 'L5') for i in range(60)], [])
        self.assertFalse(at_limit['overflow'])
        self.assertEqual(at_limit['bands'][0]['subColumns'], 1)
        over = layout([node(i, 'L5') for i in range(61)], [])
        self.assertTrue(over['overflow'])
        self.assertEqual(over['bands'][0]['subColumns'], 2)
        self.assertEqual(len({p['x'] for p in over['positions'].values()}), 2)

    def test_files_form_one_more_column_ordered_by_their_nodes(self):
        nodes = [node(1, 'L1', 'A'), node(2, 'L1', 'B'), node(3, 'L6', 'C')]
        placed = layout(nodes, [])
        bind = lambda nid, relation='implements', status='confirmed': {'nodeId': f'n_{nid:04d}', 'relation': relation, 'status': status}
        artifacts = [
            {'id': 'a_low', 'path': 'src/low.py', 'bindings': [bind(2)]},
            {'id': 'a_high', 'path': 'src/high.py', 'bindings': [bind(1), bind(1, status='suggested'), bind(1, 'verifies')]},
            {'id': 'a_hidden', 'path': 'src/other.py', 'bindings': [{'nodeId': 'n_9999', 'relation': 'implements', 'status': 'confirmed'}]},
        ]
        column = file_column(placed, artifacts, [n['id'] for n in nodes])
        self.assertEqual(set(column['positions']), {'a_low', 'a_high'}, 'files bound only to hidden Nodes are left out')
        self.assertLess(column['positions']['a_high']['y'], column['positions']['a_low']['y'], 'ordered by the height of their Nodes')
        right = max(p['x'] for p in placed['positions'].values())
        self.assertGreater(column['band']['x'], right)
        self.assertEqual([(l['from'], l['relation'], l['status']) for l in column['links']],
                         [('a_high', 'implements', 'confirmed'), ('a_high', 'verifies', 'confirmed'), ('a_low', 'implements', 'confirmed')])

    def test_invalid_spacing_is_rejected(self):
        with self.assertRaises(ValueError):
            layout([], [], column_gap=0)


if __name__ == '__main__':
    unittest.main()
