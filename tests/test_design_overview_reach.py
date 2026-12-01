"""design_overview.rests_on_reach and the bytes of design_overview.collect().

Stage P3 took the search of the Overview's feature traces out of `_traces` as `rests_on_reach(query,
statuses)`, so that the GUI's upward reach is that one function and not a copy. `collect()` must give the
same bytes as before: a saved report's hash is made from them (`report_identity`, `document_hash`: JSON with
sorted keys), and so are those of the Overview tab. The order of the keys of a feature's `upstream` follows
the order of a set of IDs, which changes with Python's string hash seed, so the bytes held are those of
that canonical form. OverviewBytesTests holds the whole output of `collect()` for a store with gaps in its
traces to a file made before the change:

    tests/fixtures/overview-traces/collect.json

It was first written by `python3 tests/test_design_overview_reach.py --write` on a tree of abc08ff (the
commit before the change) with this module's `traces_store`, and written again by the same command when
every version was reset to 0.0.1: only `ruleSetVersion` and `snapshotHash` moved. Running the same command on
any later tree writes what that tree gives, so `git diff` shows whether `collect()` moved.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from project_support import MINIMAL
from inspan.report import design_overview
from inspan.core.query import LAYERS, ModelQuery
from inspan.core.model_store import encode_json, project_access, read_snapshot

SAVED = Path(__file__).resolve().parent / 'fixtures/overview-traces/collect.json'


def _record(store, document):
    folder = store / 'model' / {'n': 'nodes', 'e': 'edges', 'a': 'artifacts'}[document['id'][0]]
    folder.mkdir(exist_ok=True)
    (folder / f'{document["id"]}.json').write_bytes(encode_json(document))


def _node(node_id, key, layer, lifecycle='draft'):
    return {'schemaVersion': '0.0.1', 'id': node_id, 'key': key, 'layer': layer, 'type': 'note', 'title': f'The node {key}', 'revision': 1,
            'lifecycle': lifecycle, 'content': {'description': f'About {key}'}}


def _edge(edge_id, source, target, type='depends_on', status='confirmed'):
    return {'schemaVersion': '0.0.1', 'id': edge_id, 'revision': 1, 'from': source, 'to': target, 'type': type, 'status': status,
            'origin': 'ai', 'reason': f'{source} to {target}'}


def _file(artifact_id, path, bindings):
    return {'schemaVersion': '0.0.1', 'id': artifact_id, 'path': path, 'revision': 1,
            'bindings': [{'nodeId': node_id, 'relation': relation, 'status': status, 'reason': 'fixture'} for node_id, relation, status in bindings]}


def traces_store(folder):
    """The minimal example and, beside its one traced feature, features whose traces have every kind of gap.

    A feature with no Edge; one whose chain runs into a cycle that comes back to it; one that rests on a
    Node only through a suggested Edge, a related_to Edge and a rejected Edge; one whose chain passes a
    deprecated Node; one with an Edge to itself; an Edge to a Node the model does not have; and code and
    tests bound to two features. Returns the store (its `.inspan` folder).
    """
    store = Path(folder) / '.inspan'
    shutil.copytree(MINIMAL, store)
    for node in (_node('n_feat_alone', 'FEAT-020', 'L6'), _node('n_feat_loop', 'FEAT-021', 'L6'), _node('n_ux_loop', 'UX-021', 'L3'),
                 _node('n_arc_loop', 'ARC-021', 'L4'), _node('n_feat_hint', 'FEAT-022', 'L6'), _node('n_feat_old', 'FEAT-023', 'L6'),
                 _node('n_eng_old', 'ENG-023', 'L5', 'deprecated'), _node('n_feat_self', 'FEAT-024', 'L6'), _node('n_feat_far', 'FEAT-025', 'L6')):
        _record(store, node)
    for edge in (_edge('e_loop_1', 'n_feat_loop', 'n_ux_loop'), _edge('e_loop_2', 'n_ux_loop', 'n_arc_loop'),
                 _edge('e_loop_3', 'n_arc_loop', 'n_ux_loop', 'constrained_by'), _edge('e_loop_4', 'n_arc_loop', 'n_feat_loop'),
                 _edge('e_loop_5', 'n_arc_loop', 'n_dom_002'),
                 _edge('e_hint_1', 'n_feat_hint', 'n_ux_005', status='suggested'), _edge('e_hint_2', 'n_feat_hint', 'n_dom_002', 'related_to'),
                 _edge('e_hint_3', 'n_feat_hint', 'n_arc_008', status='rejected'),
                 _edge('e_old_1', 'n_feat_old', 'n_eng_old', 'implements'), _edge('e_old_2', 'n_eng_old', 'n_arc_008'),
                 _edge('e_self_1', 'n_feat_self', 'n_feat_self'), _edge('e_far_1', 'n_feat_far', 'n_nowhere_000'),
                 _edge('e_far_2', 'n_feat_far', 'n_feat_012', 'verifies')):
        _record(store, edge)
    _record(store, _file('a_code_one', 'src/one.py', [('n_feat_012', 'implements', 'confirmed'), ('n_feat_loop', 'implements', 'suggested')]))
    _record(store, _file('a_test_one', 'tests/test_one.py', [('n_feat_012', 'verifies', 'confirmed'), ('n_feat_old', 'verifies', 'suggested')]))
    return store


def collected(store, **options):
    with project_access(store, mode='read') as root:
        return design_overview.collect(root, read_snapshot(root), design_overview.options(**options))


def text(value):
    """The bytes the saved file holds: one JSON document, its keys sorted as `document_hash` sorts them."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=1) + '\n'


class OverviewBytesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-traces-')
        self.addCleanup(temp.cleanup)
        self.store = traces_store(temp.name)

    def test_collect_gives_the_bytes_saved_before_the_search_was_taken_out(self):
        self.assertEqual(text(collected(self.store, drift=False)), SAVED.read_text(encoding='utf-8'))

    def test_the_traces_are_rests_on_reach_over_confirmed_edges(self):
        traces = collected(self.store, drift=False)['traces']
        query = ModelQuery(self.store)
        reach = design_overview.rests_on_reach(query, ('confirmed',))
        for feature in traces['features']:
            found = reach(feature['id'])
            self.assertEqual({layer: set(ids) for layer, ids in feature['upstream'].items()},
                             {layer: {node_id for node_id in found if query.nodes[node_id]['layer'] == layer} for layer in LAYERS
                              if any(query.nodes[node_id]['layer'] == layer for node_id in found)}, feature['key'])
        self.assertEqual(set(traces['nodes']), {node_id for feature in traces['features'] for node_id in reach(feature['id'])})


class RestsOnReachTests(unittest.TestCase):
    """What the search follows, held on the store of OverviewBytesTests with every kind of gap."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-traces-')
        self.addCleanup(temp.cleanup)
        self.query = ModelQuery(traces_store(temp.name))

    def test_it_follows_confirmed_edges_that_are_not_related_to_from_from_to_to(self):
        reach = design_overview.rests_on_reach(self.query, ('confirmed',))
        self.assertEqual(reach('n_feat_012'), {'n_prd_003', 'n_dom_002'})
        self.assertEqual(reach('n_feat_hint'), set(), 'a suggested, a related_to and a rejected Edge are not followed')
        self.assertEqual(reach('n_feat_alone'), set())
        self.assertEqual(reach('n_dom_002'), set(), 'nothing rests below a Node no Edge leaves')

    def test_a_cycle_is_walked_once_and_the_node_is_never_in_its_own_reach(self):
        reach = design_overview.rests_on_reach(self.query, ('confirmed',))
        self.assertEqual(reach('n_feat_loop'), {'n_ux_loop', 'n_arc_loop', 'n_dom_002'})
        self.assertEqual(reach('n_ux_loop'), {'n_arc_loop', 'n_feat_loop', 'n_dom_002'})
        self.assertEqual(reach('n_feat_self'), set(), 'an Edge to itself adds nothing')

    def test_a_deprecated_node_is_passed_and_an_edge_to_no_node_is_not(self):
        reach = design_overview.rests_on_reach(self.query, ('confirmed',))
        self.assertEqual(reach('n_feat_old'), {'n_eng_old', 'n_arc_008', 'n_dom_002'})
        self.assertEqual(reach('n_feat_far'), {'n_feat_012', 'n_prd_003', 'n_dom_002'})

    def test_with_suggested_statuses_it_follows_suggested_edges_too(self):
        both = design_overview.rests_on_reach(self.query, ('confirmed', 'suggested'))
        self.assertEqual(both('n_feat_hint'), {'n_ux_005', 'n_dom_002'})
        self.assertEqual(design_overview.rests_on_reach(self.query, ('suggested',))('n_feat_hint'), {'n_ux_005'})

    def test_via_names_the_node_each_was_reached_from_in_the_order_reached(self):
        reach = design_overview.rests_on_reach(self.query, ('confirmed',))
        via = {}
        self.assertEqual(reach('n_feat_loop', via), {'n_ux_loop', 'n_arc_loop', 'n_dom_002'})
        self.assertEqual(list(via.items()), [('n_ux_loop', 'n_feat_loop'), ('n_arc_loop', 'n_ux_loop'), ('n_dom_002', 'n_arc_loop')])


if __name__ == '__main__':
    if sys.argv[1:] == ['--write']:
        with tempfile.TemporaryDirectory(prefix='inspan-traces-') as folder:
            SAVED.parent.mkdir(parents=True, exist_ok=True)
            SAVED.write_text(text(collected(traces_store(folder), drift=False)), encoding='utf-8', newline='\n')
        print(SAVED)
    else:
        unittest.main()
