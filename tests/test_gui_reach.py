"""The reach of a Node (stage P3): GET /api/focus/node/{id}/reach, the lists of kind `reach` and the workflows.

The numbers must be true. Downward the set is Core's `impact(include_suggested=True)` and its confirmed
part `impact()`; upward it is `design_overview.rests_on_reach`, the search of the Overview's feature traces.
Each is counted here a second time straight from the record files (`Walk`, which uses nothing of gui_reach,
ModelQuery or design_overview), every number of a ladder is the `total` of the list it opens, and a break
is exactly what Focus's verdict line says the Node lacks. Nothing is written.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import ast
import hashlib
import http.client
import itertools
import json
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote, urlencode

from project_support import BROKEN_NODE, MINIMAL, TODOLIST, broken_project, example_copy
from test_cli import CLI
from test_design_overview_reach import traces_store
from test_gui_focus import FocusCase, Records, edge_record, file_record, node_record, put, tree
from test_gui_review import ARC, DOM, FEAT, PRD, UX
from test_gui_review_defers import defer
from inspan.report import design_overview
from inspan.gui import api as gui_api
from inspan.gui import find as gui_find
from inspan.gui import focus as gui_focus
from inspan.gui import lens as gui_lens
from inspan.gui import reach as gui_reach
from inspan.gui import review as gui_review
from inspan.gui import server as gui_server
from inspan.gui import sessions as gui_sessions
from inspan.core.query import LAYERS, ModelQuery, NotFoundError
from inspan.code.implementation_check import DEFAULT_LAYERS
from inspan.core.model_store import encode_json

LADDER_NUMBERS = ('confirmed', 'suggested', 'files')


def reach_model(store):
    """Records beside the five Nodes of tests/fixtures/minimal (PRD, UX and ARC rest on DOM and FEAT on PRD, all confirmed).

    Read down from DOM: PRD, UX, ARC and FEAT through confirmed Edges, and below ARC and UX the engine parts
    ENG-001 and ENG-002 (deprecated) and the feature FEAT-021; UX-010 rests on PRD only by a suggested Edge, and
    ARC-010 and FEAT-020 hang below it by confirmed ones. DOM rests on the goal GOAL-001. A related_to Edge and a
    rejected one lead nowhere. Breaks downward from DOM: UX (its one implements binding is of a stale file),
    UX-010, ENG-001, ENG-002, ARC-010 and FEAT-020 (only a suggested implements binding, no tests).
    """
    for document in (
            node_record('n_goal', 'GOAL-001', 'L0', 'A goal'),
            node_record('n_ux_b', 'UX-010', 'L3', 'A screen tied by a suggestion'),
            node_record('n_arc_b', 'ARC-010', 'L4', 'An API below the suggestion'),
            node_record('n_eng_a', 'ENG-001', 'L5', 'An engine part'),
            node_record('n_eng_old', 'ENG-002', 'L5', 'An old engine part', lifecycle='deprecated'),
            node_record('n_feat_b', 'FEAT-020', 'L6', 'A feature with suggested code'),
            node_record('n_feat_c', 'FEAT-021', 'L6', 'A feature with code and suggested tests'),
            node_record('n_lost', 'UX-011', 'L3', 'A screen whose only Edge was rejected'),
            edge_record('e_goal', DOM, 'n_goal'),
            edge_record('e_s_uxb', 'n_ux_b', PRD, status='suggested'),
            edge_record('e_c_arcb', 'n_arc_b', 'n_ux_b'),
            edge_record('e_c_featb', 'n_feat_b', 'n_arc_b', type='implements'),
            edge_record('e_c_eng', 'n_eng_a', ARC),
            edge_record('e_c_old', 'n_eng_old', ARC),
            edge_record('e_c_featc', 'n_feat_c', UX, type='implements'),
            edge_record('e_related', 'n_feat_c', DOM, type='related_to'),
            edge_record('e_rejected', 'n_lost', DOM, status='rejected'),
            file_record('a_one', 'src/one.py', [(FEAT, 'implements', 'confirmed'), (FEAT, 'verifies', 'confirmed')]),
            file_record('a_two', 'src/b/two.py', [(ARC, 'implements', 'confirmed', 'u_api'), ('n_feat_c', 'implements', 'confirmed'),
                                                  ('n_feat_b', 'implements', 'suggested', 'u_api')], units=[('u_api', 'fetchCart', 'src.b.two marker 7')]),
            file_record('a_test', 'tests/test_c.py', [('n_feat_c', 'verifies', 'suggested')]),
            file_record('a_stale', 'src/stale.py', [(UX, 'implements', 'confirmed'), (PRD, 'consumes', 'confirmed')], condition='stale')):
        put(store, document)


def set_layers(store, layers):
    """Config `implementation.layers` of the store."""
    path = Path(store) / 'config.json'
    config = json.loads(path.read_text(encoding='utf-8'))
    config['implementation'] = {**config.get('implementation', {}), 'layers': list(layers)}
    path.write_bytes(encode_json(config))


class Walk:
    """The reach of a Node counted from the record files alone (`Records` reads them as JSON).

    Nothing of gui_reach, ModelQuery or design_overview is used: the Edges followed are those that are not
    related_to and not rejected, from `to` to `from` downward and from `from` to `to` upward, breadth first.
    `layers` are the layers Config `implementation.layers` names.
    """

    def __init__(self, store, layers=DEFAULT_LAYERS):
        records = Records(store)
        self.nodes, self.files, self.layers = records.nodes, records.files, tuple(layers)
        self.edges = [edge for edge in records.edges if edge['type'] != 'related_to' and edge['status'] != 'rejected']

    def reached(self, node_id, direction, statuses):
        """{Node ID: the fewest steps to it} of the Nodes reached through Edges of `statuses`; the Node itself never."""
        near, far = ('to', 'from') if direction == 'down' else ('from', 'to')
        nexts = {}
        for edge in self.edges:
            if edge['status'] in statuses:
                nexts.setdefault(edge[near], set()).add(edge[far])
        depth, todo = {node_id: 0}, [node_id]
        while todo:
            current = todo.pop(0)
            for found in sorted(nexts.get(current, ())):
                if found not in depth:
                    depth[found] = depth[current] + 1
                    todo.append(found)
        del depth[node_id]
        return depth

    def parts(self, node_id, direction):
        """(confirmed {ID: depth}, suggested {ID: depth in the whole search})."""
        confirmed = self.reached(node_id, direction, ('confirmed',))
        whole = self.reached(node_id, direction, ('confirmed', 'suggested'))
        return confirmed, {found: depth for found, depth in whole.items() if found not in confirmed}

    def missing(self, node_id):
        """What Core expects of the Node and no file without a condition gives: a confirmed implements binding, any verifies binding."""
        layer = self.nodes[node_id]['layer']
        statuses = {relation: {binding['status'] for artifact in self.files if 'condition' not in artifact for binding in artifact['bindings']
                               if binding['nodeId'] == node_id and binding['relation'] == relation} for relation in ('implements', 'verifies')}
        return [relation for relation, wanted in (('implements', layer in self.layers and 'confirmed' not in statuses['implements']),
                                                  ('verifies', layer == 'L6' and not statuses['verifies'])) if wanted]

    def files_of(self, ids):
        return {artifact['id'] for artifact in self.files for binding in artifact['bindings'] if binding['nodeId'] in ids}

    def ladder(self, node_id, direction):
        """(steps, total, the IDs of the breaks) as the ladder must show them."""
        confirmed, suggested = self.parts(node_id, direction)
        steps = []
        for layer in LAYERS:
            mine = [{found for found in part if self.nodes[found]['layer'] == layer} for part in (confirmed, suggested)]
            steps.append({'layer': layer, 'confirmed': len(mine[0]), 'suggested': len(mine[1]), 'files': len(self.files_of(mine[0] | mine[1]))})
        every = set(confirmed) | set(suggested)
        total = {'confirmed': len(confirmed), 'suggested': len(suggested), 'files': len(self.files_of(every)), 'nodes': len(every)}
        breaks = {found for found in every if self.missing(found) and not (direction == 'up' and self.nodes[found]['layer'] == 'L0')}
        return steps, total, breaks


class ReachCase(FocusCase):
    """A copy of tests/fixtures/minimal to add records to, with the reach's payloads."""
    maxDiff = None

    def ladder(self, node_id, direction):
        return gui_lens.focus_reach(self.ctx, node_id, direction)['result']

    def list_of(self, **arguments):
        return gui_find.find_list(self.ctx, arguments)['result']

    def every_row(self, **arguments):
        """Every row of a list, read in pages of 7: the pages cover it once, in one order, and `total` is their number."""
        whole = self.list_of(**arguments)
        rows, offset = [], 0
        while True:
            page = self.list_of(**arguments, offset=str(offset), limit='7')
            self.assertEqual((page['total'], page['offset'], page['limit']), (whole['total'], offset, 7), arguments)
            if not page['rows']:
                break
            self.assertLessEqual(len(page['rows']), 7)
            rows += page['rows']
            offset += 7
        self.assertEqual(len(rows), whole['total'], arguments)
        self.assertEqual([row['id'] for row in rows[:50]], [row['id'] for row in whole['rows']], arguments)
        self.assertEqual(len({row['id'] for row in rows}), len(rows), f'a row twice: {arguments}')
        return rows

    def assert_upward_rows_follow_one_path_rule(self, node_ids):
        """Every row of kind=reach&dir=up of each Node is one step beyond the Node it was reached from (its depth plus one), its path has
        that many Edges, one after the other from the target and ending in the row's Edge, and no suggested Edge of it leads into a
        Node the confirmed part holds (the rule impact_tree keeps downward). The number of rows checked is returned."""
        index = gui_reach.reach_index(self.ctx).current(self.ctx, self.ctx.cache.current())
        checked = 0
        for node_id in node_ids:
            total = self.list_of(kind='reach', node=node_id, dir='up')['total']
            rows = [row for offset in range(0, total, gui_find.PAGE) for row in self.list_of(kind='reach', node=node_id, dir='up', offset=str(offset))['rows']]
            self.assertEqual(len(rows), total)
            depth = {node_id: 0, **{row['id']: row['why']['depth'] for row in rows}}
            confirmed = {row['id'] for row in rows if row['why']['basis'] == 'confirmed'}
            reach = index.reach(node_id, 'up')
            for row in rows:
                why, path = row['why'], reach.path(row['id'])
                self.assertEqual(why['depth'], depth[why['via']['node']['id']] + 1, (node_id, row['id']))
                self.assertEqual((len(path), path[0]['from'], path[-1]['id'], path[-1]['to']), (why['depth'], node_id, why['via']['edgeId'], row['id']))
                self.assertTrue(all(step['to'] == after['from'] for step, after in zip(path, path[1:])), (node_id, row['id']))
                self.assertEqual([edge['id'] for edge in path if edge['status'] == 'suggested' and edge['to'] in confirmed], [], (node_id, row['id']))
                checked += 1
        return checked

    def assert_every_node_is_the_unmarked_list(self, node_id, direction, ladder=None):
        """`total.nodes` of a ladder (the Reach lens's "every Node of this reach") is the total of the list kind=reach with no mark,
        and every Node reached is reached by one basis: the sum of the confirmed and the suggested."""
        total = (ladder or self.ladder(node_id, direction))['total']
        self.assertEqual(self.list_of(kind='reach', node=node_id, dir=direction)['total'], total['nodes'], (node_id, direction))
        self.assertEqual(total['nodes'], total['confirmed'] + total['suggested'], (node_id, direction))

    def assert_true_ladders(self, store, node_ids=None, layers=DEFAULT_LAYERS):
        """Both ladders of every Node equal the walk over the record files, and the downward one Core's impact."""
        walk, query = Walk(store, layers), ModelQuery(store)
        checked = 0
        for node_id in node_ids or sorted(query.nodes):
            for direction in gui_reach.DIRS:
                ladder = self.ladder(node_id, direction)
                steps, total, breaks = walk.ladder(node_id, direction)
                self.assertEqual((ladder['steps'], ladder['total'], ladder['breaks']['total']), (steps, total, len(breaks)), (node_id, direction))
                self.assertEqual({row['id'] for row in ladder['breaks']['rows']} <= breaks, True, (node_id, direction))
                checked += 1
        return checked


class CoreTests(ReachCase):
    """Rule 5 (a), (b): the two searches are Core's, and nothing else."""

    def stores(self):
        reach_model(self.project)
        folder = tempfile.TemporaryDirectory(prefix='reach-')
        self.addCleanup(folder.cleanup)
        return [self.project, traces_store(folder.name), example_copy(self, TODOLIST)]

    def test_the_downward_set_is_cores_impact_and_its_confirmed_part_impact_without_suggested(self):
        for store in self.stores():
            self.project = store
            self.reread()
            query = ModelQuery(store)
            for node_id in sorted(query.nodes):
                reach = gui_reach.reach_index(self.ctx).current(self.ctx, self.ctx.cache.current()).reach(node_id, 'down')
                core = {item['nodeId']: item for item in query.impact(node_id, include_suggested=True)}
                self.assertEqual({entry.node['id'] for entry in reach.entries}, set(core), node_id)
                self.assertEqual({entry.node['id'] for entry in reach.members(None, 'confirmed')},
                                 {item['nodeId'] for item in query.impact(node_id)}, node_id)
                for entry in reach.entries:
                    item = core[entry.node['id']]
                    self.assertEqual((entry.depth, entry.basis), (item['depth'], item.get('basis', 'confirmed')), (node_id, entry.node['id']))
                    self.assertEqual([edge['id'] for edge in reach.path(entry.node['id'])], item['viaEdgeIds'], (node_id, entry.node['id']))
                    self.assertEqual(entry.edge['id'], item['viaEdgeIds'][-1])

    def test_the_upward_reach_is_the_function_of_the_feature_traces(self):
        self.assertIs(gui_reach.rests_on_reach, design_overview.rests_on_reach, 'one function, not a copy')
        for store in self.stores():
            self.project = store
            self.reread()
            query = ModelQuery(store)
            confirmed, whole = design_overview.rests_on_reach(query, ('confirmed',)), design_overview.rests_on_reach(query, ('confirmed', 'suggested'))
            for node_id in sorted(query.nodes):
                reach = gui_reach.reach_index(self.ctx).current(self.ctx, self.ctx.cache.current()).reach(node_id, 'up')
                self.assertEqual({entry.node['id'] for entry in reach.members(None, 'confirmed')}, confirmed(node_id), node_id)
                self.assertEqual({entry.node['id'] for entry in reach.entries}, whole(node_id), node_id)
            # What the Overview's traces show a feature rests on is the confirmed part of its upward ladder.
            for feature in self.core_of(store)['traces']['features']:
                ladder = self.ladder(feature['id'], 'up')
                upstream = {node_id for ids in feature['upstream'].values() for node_id in ids}
                self.assertEqual(sum(step['confirmed'] for step in ladder['steps']), len(upstream), feature['id'])
                self.assertEqual({entry['id'] for entry in self.every_row(kind='reach', node=feature['id'], dir='up', mark='confirmed')}, upstream)

    def core_of(self, store):
        self.project = store
        return self.core()

    def test_both_directions_are_one_relation_read_from_its_two_ends(self):
        for store in self.stores():
            query = ModelQuery(store)
            self.project = store
            self.reread()
            index = gui_reach.reach_index(self.ctx).current(self.ctx, self.ctx.cache.current())
            down = {node_id: {entry.node['id']: entry.basis for entry in index.reach(node_id, 'down').entries} for node_id in query.nodes}
            up = {node_id: {entry.node['id']: entry.basis for entry in index.reach(node_id, 'up').entries} for node_id in query.nodes}
            pairs = {(a, b) for a, found in up.items() for b in found}
            self.assertEqual(pairs, {(b, a) for a, found in down.items() for b in found}, 'B is above A exactly when A is below B')
            self.assertEqual({(a, b) for a, found in up.items() for b, basis in found.items() if basis == 'confirmed'},
                             {(b, a) for a, found in down.items() for b, basis in found.items() if basis == 'confirmed'})

    def test_upward_every_row_is_one_step_beyond_the_node_it_was_reached_from(self):
        checked = 0
        for store in self.stores():
            self.project = store
            self.reread()
            checked += self.assert_upward_rows_follow_one_path_rule(sorted(ModelQuery(store).nodes))
        self.assertGreater(checked, 60)

    def test_every_ladder_equals_a_walk_over_the_record_files(self):
        checked = 0
        for store in self.stores():
            self.project = store
            self.reread()
            checked += self.assert_true_ladders(store)
        self.assertGreater(checked, 60)


class LadderTests(ReachCase):
    def setUp(self):
        super().setUp()
        reach_model(self.project)
        self.reread()

    def test_the_ladder_of_a_workflow_by_hand(self):
        ladder = self.ladder(DOM, 'down')
        self.assertEqual(ladder['target'], {'id': DOM, 'key': 'DOM-002', 'title': ModelQuery(self.project).nodes[DOM]['title'], 'layer': 'L1',
                                            'type': 'domain_rule', 'lifecycle': 'approved', 'standing': 'confirmed'})
        self.assertEqual([(step['layer'], step['confirmed'], step['suggested'], step['files']) for step in ladder['steps']],
                         [('L0', 0, 0, 0), ('L1', 0, 0, 0), ('L2', 1, 0, 1), ('L3', 1, 1, 1), ('L4', 1, 1, 1), ('L5', 2, 0, 0), ('L6', 2, 1, 3)])
        self.assertEqual(ladder['total'], {'confirmed': 7, 'suggested': 3, 'files': 4, 'nodes': 10}, 'a file of two steps is one file of the whole reach')
        self.assertEqual((ladder['rule'], ladder['dir'], ladder['cut']), (False, 'down', None))
        self.assertEqual([(row['key'], row['why']['depth'], row['why']['basis'], row['why']['missing']) for row in ladder['breaks']['rows']],
                         [('UX-005', 1, 'confirmed', ['implements']), ('ENG-001', 2, 'confirmed', ['implements']), ('ENG-002', 2, 'confirmed', ['implements']),
                          ('UX-010', 2, 'suggested', ['implements']), ('ARC-010', 3, 'suggested', ['implements']),
                          ('FEAT-020', 4, 'suggested', ['implements', 'verifies'])])
        self.assertEqual(ladder['breaks']['total'], 6)
        up = self.ladder('n_feat_b', 'up')
        self.assertEqual([(step['layer'], step['confirmed'], step['suggested']) for step in up['steps']],
                         [('L0', 0, 1), ('L1', 0, 1), ('L2', 0, 1), ('L3', 1, 0), ('L4', 1, 0), ('L5', 0, 0), ('L6', 0, 0)])
        self.assertEqual([row['key'] for row in up['breaks']['rows']], ['ARC-010', 'UX-010'], 'the goal is never a break upward, PRD and DOM expect no code')

    def test_a_cycle_reaches_each_node_once_and_never_the_target(self):
        folder = tempfile.TemporaryDirectory(prefix='reach-')
        self.addCleanup(folder.cleanup)
        self.project = traces_store(folder.name)  # FEAT-021 -> UX-021 -> ARC-021 -> UX-021 and -> FEAT-021: a cycle back to the feature
        self.reread()
        for node_id in ('n_feat_loop', 'n_ux_loop', 'n_arc_loop'):
            for direction in gui_reach.DIRS:
                rows = self.every_row(kind='reach', node=node_id, dir=direction)
                self.assertNotIn(node_id, [row['id'] for row in rows], (node_id, direction))
        self.assertEqual([(row['id'], row['why']['depth']) for row in self.every_row(kind='reach', node='n_ux_loop', dir='down')],
                         [('n_arc_loop', 1), ('n_feat_loop', 1)])
        self.assertEqual({row['id'] for row in self.every_row(kind='reach', node='n_feat_loop', dir='up')}, {'n_ux_loop', 'n_arc_loop', DOM})
        # An Edge to itself adds nothing; an Edge to a Node the model does not have is not followed.
        self.assertEqual(self.ladder('n_feat_self', 'up')['total'], {'confirmed': 0, 'suggested': 0, 'files': 0, 'nodes': 0})
        self.assertEqual([row['id'] for row in self.every_row(kind='reach', node='n_feat_far', dir='up')], [FEAT, PRD, DOM])

    def test_a_deprecated_node_is_reached_and_listed_like_any_other(self):
        rows = self.every_row(kind='reach', node=ARC, dir='down')
        self.assertEqual([(row['id'], row['lifecycle']) for row in rows], [('n_eng_a', 'draft'), ('n_eng_old', 'deprecated')])
        self.assertIn('n_eng_old', [row['id'] for row in self.every_row(kind='reach', node=DOM, dir='down', mark='breaks')])
        self.assertEqual({row['id'] for row in self.every_row(kind='reach', node='n_eng_old', dir='up')}, {ARC, DOM, 'n_goal'})

    def test_of_two_edges_between_the_same_two_nodes_a_step_is_the_one_of_smaller_id(self):
        put(self.project, edge_record('e_a_featc', 'n_feat_c', UX))  # beside e_c_featc (implements), the same two Nodes
        put(self.project, edge_record('e_0_featb', 'n_feat_b', 'n_ux_b', status='suggested'))  # a suggested way beside a confirmed one
        self.reread()
        up = {row['id']: row['why'] for row in self.every_row(kind='reach', node='n_feat_c', dir='up')}
        self.assertEqual((up[UX]['via']['edgeId'], up[UX]['via']['type']), ('e_a_featc', 'depends_on'))
        down = {row['id']: row['why'] for row in self.every_row(kind='reach', node=UX, dir='down')}
        self.assertEqual(down['n_feat_c']['via']['edgeId'], 'e_a_featc', 'the choice impact_tree makes too')
        reach = gui_reach.reach_index(self.ctx).current(self.ctx, self.ctx.cache.current()).reach('n_feat_b', 'up')
        self.assertEqual([edge['id'] for edge in reach.path(DOM)], ['e_c_featb', 'e_c_arcb', 'e_s_uxb', 'e_001'],
                         'not through e_0_featb: UX-010 is in the confirmed part, and the way on starts from its confirmed path')
        self.assertEqual([edge['id'] for edge in reach.path('n_ux_b')], ['e_c_featb', 'e_c_arcb'], 'a confirmed Node by the confirmed search')

    def test_a_rejected_edge_on_the_only_path_and_a_related_to_edge_reach_nothing(self):
        self.assertNotIn('n_lost', [row['id'] for row in self.every_row(kind='reach', node=DOM, dir='down')])
        self.assertEqual(self.ladder('n_lost', 'up')['total'], {'confirmed': 0, 'suggested': 0, 'files': 0, 'nodes': 0})
        self.assertNotIn(DOM, [row['id'] for row in self.every_row(kind='reach', node='n_feat_c', dir='up') if row['why']['via']['type'] == 'related_to'])
        self.assertEqual({row['why']['via']['edgeId'] for row in self.every_row(kind='reach', node='n_feat_c', dir='up')}, {'e_c_featc', 'e_002', 'e_goal'})

    def test_a_node_that_reaches_nothing_has_seven_steps_of_zeros(self):
        for direction in gui_reach.DIRS:
            ladder = self.ladder('n_lost', direction)
            self.assertEqual(ladder['steps'], [{'layer': layer, 'confirmed': 0, 'suggested': 0, 'files': 0} for layer in LAYERS])
            self.assertEqual((ladder['breaks'], ladder['cut']), ({'total': 0, 'rows': []}, None))
            self.assertEqual(self.list_of(kind='reach', node='n_lost', dir=direction)['total'], 0)

    def test_files_are_counted_once_a_step_and_once_in_the_total_whatever_binds_them(self):
        files = self.every_row(kind='reach', node=DOM, dir='down', mark='files')
        self.assertEqual([row['path'] for row in files], ['src/b/two.py', 'src/one.py', 'src/stale.py', 'tests/test_c.py'])
        two = files[0]
        self.assertEqual(two['why'], {'kind': 'bound', 'nodes': 3})
        self.assertEqual([(binding['node']['id'], binding['relation'], binding['status'], binding['unit']) for binding in two['bindings']],
                         [(ARC, 'implements', 'confirmed', 'fetchCart'), ('n_feat_c', 'implements', 'confirmed', None),
                          ('n_feat_b', 'implements', 'suggested', 'fetchCart')], 'confirmed first, then the Node; a unit by its name')
        self.assertEqual(files[2]['condition'], 'stale', 'a file with a condition counts and says so')
        self.assertEqual([row['path'] for row in self.every_row(kind='reach', node=DOM, dir='down', mark='files', layer='L6')],
                         ['src/b/two.py', 'src/one.py', 'tests/test_c.py'])
        self.assertNotIn('marker 7', json.dumps(files), 'a unit is named, never located')

    def test_a_rule_node_says_so_and_another_does_not(self):
        put(self.project, node_record('n_rule', 'RULE-001', 'L5', 'A rule', content={'description': 'x', 'appliesTo': ['src/**']}))
        put(self.project, node_record('n_prose', 'RULE-002', 'L5', 'A rule in prose', content={'description': 'x', 'appliesTo': 'not a glob'}))
        self.reread()
        self.assertEqual([self.ladder(node_id, 'down')['rule'] for node_id in ('n_rule', 'n_prose', DOM)], [True, True, False])


class BreakTests(ReachCase):
    def setUp(self):
        super().setUp()
        reach_model(self.project)
        self.reread()

    def test_a_break_is_what_the_verdict_line_of_focus_says_the_node_lacks(self):
        query = ModelQuery(self.project)
        for node_id in sorted(query.nodes):
            for direction in gui_reach.DIRS:
                breaks = {row['id']: row for row in self.every_row(kind='reach', node=node_id, dir=direction, mark='breaks')}
                for row in self.every_row(kind='reach', node=node_id, dir=direction):
                    missing = gui_focus.focus_node(self.ctx, row['id'])['result']['verdict']['missing']
                    upward_goal = direction == 'up' and row['layer'] == 'L0'
                    self.assertEqual(row['id'] in breaks, bool(missing) and not upward_goal, (node_id, direction, row['id']))
                    self.assertEqual(row['marks']['missing'], missing, 'the row carries the marks of Focus')
                    if row['id'] in breaks:
                        self.assertEqual(breaks[row['id']]['why']['missing'], missing)

    def test_the_layers_that_expect_code_are_the_configs_and_l0_is_never_a_break_upward(self):
        set_layers(self.project, ['L0', 'L1', 'L2'])
        self.reread()
        self.assertEqual([row['key'] for row in self.every_row(kind='reach', node=DOM, dir='down', mark='breaks')], ['PRD-003', 'FEAT-020'],
                         'only L2 (and the tests of L6) expected: PRD lacks code, FEAT-020 tests')
        self.assertEqual([row['key'] for row in self.every_row(kind='reach', node=PRD, dir='up', mark='breaks')], ['DOM-002'],
                         'DOM expects code now; the goal of L0 lacks it too and is no break upward')
        self.assertEqual(gui_focus.focus_node(self.ctx, 'n_goal')['result']['verdict']['missing'], ['implements'])
        put(self.project, node_record('n_goal_b', 'GOAL-002', 'L0', 'A goal below a goal'))
        put(self.project, edge_record('e_goals', 'n_goal_b', 'n_goal'))
        self.reread()
        self.assertEqual([row['key'] for row in self.every_row(kind='reach', node='n_goal', dir='down', mark='breaks')][:3], ['DOM-002', 'GOAL-002', 'PRD-003'],
                         'downward an L0 Node is a break like any other')
        self.assertNotIn('GOAL-001', [row['key'] for row in self.every_row(kind='reach', node='n_goal_b', dir='up', mark='breaks')])

    def test_the_order_is_depth_then_key_then_id_by_code_point(self):
        for key, node_id in (('UXA-001', 'n_order_b'), ('U9-001', 'n_order_c'), ('UX-0010', 'n_order_d'), ('UX-001', 'n_order_a')):
            put(self.project, node_record(node_id, key, 'L3', f'Break {key}'))
            put(self.project, edge_record(f'e_{node_id}', node_id, DOM))
        self.reread()
        rows = self.every_row(kind='reach', node=DOM, dir='down', mark='breaks')
        self.assertEqual([(row['why']['depth'], row['key'], row['id']) for row in rows][:6],
                         [(1, 'U9-001', 'n_order_c'), (1, 'UX-001', 'n_order_a'), (1, 'UX-0010', 'n_order_d'), (1, 'UX-005', UX),
                          (1, 'UXA-001', 'n_order_b'), (2, 'ENG-001', 'n_eng_a')], 'by code point: a digit before a letter, `-` before both, 0010 before 005')
        self.assertEqual([row['id'] for row in self.ladder(DOM, 'down')['breaks']['rows']], [row['id'] for row in rows][:10])

    def test_ten_breaks_are_carried_with_the_true_total_and_the_list_holds_all(self):
        for number in range(13):
            put(self.project, node_record(f'n_many_{number:02d}', f'API-{number:03d}', 'L4', f'Break {number}'))
            put(self.project, edge_record(f'e_many_{number:02d}', f'n_many_{number:02d}', 'n_goal'))
        self.reread()
        ladder = self.ladder('n_goal', 'down')
        rows = self.every_row(kind='reach', node='n_goal', dir='down', mark='breaks')
        self.assertEqual((ladder['breaks']['total'], len(ladder['breaks']['rows']), len(rows)), (13 + 6, gui_reach.BREAKS_MAX, 19))
        self.assertEqual(ladder['breaks']['rows'], [gui_reach.break_row(self.reach('n_goal', 'down'), entry)
                                                    for entry in self.reach('n_goal', 'down').members(None, 'breaks')[:10]])
        self.assertEqual([row['id'] for row in ladder['breaks']['rows']], [row['id'] for row in rows[:10]], 'the first rows of the list, in its order')

    def reach(self, node_id, direction):
        return gui_reach.reach_index(self.ctx).current(self.ctx, self.ctx.cache.current()).reach(node_id, direction)

    def test_what_closes_a_break_and_what_only_makes_the_way_to_it_confirmed(self):
        rows = {row['key']: row['why'] for row in self.every_row(kind='reach', node=DOM, dir='down', mark='breaks')}
        # FEAT-020 has a suggested implements binding: confirming it closes the implements half of the break.
        self.assertEqual((rows['FEAT-020']['suggestedBindings'], rows['FEAT-020']['missing']), (1, ['implements', 'verifies']))
        # UX's one implements binding is of a stale file: nothing suggested closes it; ENG-001 has no binding at all.
        self.assertEqual((rows['UX-005']['suggestedBindings'], rows['ENG-001']['suggestedBindings']), (0, 0))
        # A suggested verifies binding already meets what Core expects of tests: FEAT-021 is no break.
        self.assertNotIn('FEAT-021', rows)
        # The way to UX-010, ARC-010 and FEAT-020 has one suggested Edge (e_s_uxb): their review entry. Confirming it
        # does not close a break; it makes the way confirmed. The way to UX, ENG-001 and ENG-002 is confirmed: no entry.
        self.assertEqual(rows['FEAT-020']['review'], {'address': f'#review/reach/down/{DOM}/n_feat_b', 'suggested': 1})
        self.assertEqual({key for key, why in rows.items() if why['review'] is None}, {'UX-005', 'ENG-001', 'ENG-002'})
        up = {row['key']: row['why'] for row in self.every_row(kind='reach', node='n_feat_b', dir='up', mark='breaks')}
        self.assertEqual((up['ARC-010']['review'], up['UX-010']['review']), (None, None), 'the way up to them is confirmed')
        self.assertEqual(up['UX-010']['basis'], 'confirmed')
        # A suggested binding of a file with a condition is not code (Core's rule): confirming it closes nothing.
        put(self.project, file_record('a_dead', 'src/dead.py', [('n_eng_a', 'implements', 'suggested')], condition='dead'))
        self.reread()
        rows = {row['key']: row['why'] for row in self.every_row(kind='reach', node=DOM, dir='down', mark='breaks')}
        self.assertEqual((rows['ENG-001']['suggestedBindings'], rows['FEAT-020']['suggestedBindings']), (0, 1))

    def test_a_node_with_only_suggested_implements_code_is_a_break_here_and_dotted_in_homes_cell(self):
        # An API (L4, a layer that expects code) below DOM whose one implements binding is suggested.
        put(self.project, node_record('n_api_s', 'API-030', 'L4', 'An API with suggested code only'))
        put(self.project, edge_record('e_c_apis', 'n_api_s', DOM))
        put(self.project, file_record('a_api_s', 'src/api_s.py', [('n_api_s', 'implements', 'suggested')]))
        self.reread()
        ids = lambda **arguments: {row['id'] for row in self.every_row(**arguments)}  # noqa: E731
        self.assertIn('n_api_s', ids(kind='nodes', row='L4', col='implements', mark='suggested'), "Home's implements cell: dotted")
        self.assertNotIn('n_api_s', ids(kind='nodes', row='L4', col='implements', mark='none'), 'not under "—"')
        self.assertIn('n_api_s', ids(kind='gaps', gap='missing'), 'the gaps list holds it')
        broken = {row['id']: row['why'] for row in self.every_row(kind='reach', node=DOM, dir='down', mark='breaks')}
        self.assertEqual((broken['n_api_s']['missing'], broken['n_api_s']['suggestedBindings']), (['implements'], 1))
        # The gaps list and the breaks are one rule; for verifies Home's "—" of L6 is that set too, for implements it is not.
        index = gui_reach.reach_index(self.ctx).current(self.ctx, self.ctx.cache.current())
        nodes = ModelQuery(self.project).nodes
        lacking = lambda relation, layers: {node_id for node_id, node in nodes.items() if node['layer'] in layers  # noqa: E731
                                            and relation in index.marks(node)['missing']}
        self.assertEqual(ids(kind='gaps', gap='missing'), lacking('implements', LAYERS) | lacking('verifies', LAYERS))
        self.assertEqual(ids(kind='nodes', row='L6', col='verifies', mark='none'), lacking('verifies', ('L6',)))
        dashes = set().union(*(ids(kind='nodes', row=layer, col='implements', mark='none') for layer in DEFAULT_LAYERS))
        self.assertEqual(lacking('implements', DEFAULT_LAYERS) - dashes, {'n_api_s', 'n_feat_b'}, 'the Nodes whose implements code is all suggested')

    def test_upward_a_suggested_way_goes_on_from_the_confirmed_part_as_impact_goes_downward(self):
        # T rests on A and A on X by confirmed Edges, T on X and X on S by suggested ones; S lacks its code. The whole search alone
        # reaches S through T -s-> X: depth 2 and two suggested Edges, one of them into X, which the confirmed part already holds.
        for node_id, key, layer in (('n_rv_t', 'RVT-001', 'L6'), ('n_rv_a', 'RVA-001', 'L5'), ('n_rv_x', 'RVX-001', 'L4'), ('n_rv_s', 'RVS-001', 'L3')):
            put(self.project, node_record(node_id, key, layer, f'Node {key}'))
        for edge_id, source, target, status in (('e_rv_ta', 'n_rv_t', 'n_rv_a', 'confirmed'), ('e_rv_ax', 'n_rv_a', 'n_rv_x', 'confirmed'),
                                                ('e_rv_tx', 'n_rv_t', 'n_rv_x', 'suggested'), ('e_rv_xs', 'n_rv_x', 'n_rv_s', 'suggested')):
            put(self.project, edge_record(edge_id, source, target, status=status))
        self.reread()
        rows = {row['id']: row['why'] for row in self.every_row(kind='reach', node='n_rv_t', dir='up')}
        self.assertEqual({node_id: (why['depth'], why['basis'], why['via']['node']['id'], why['via']['edgeId']) for node_id, why in rows.items()},
                         {'n_rv_a': (1, 'confirmed', 'n_rv_t', 'e_rv_ta'), 'n_rv_x': (2, 'confirmed', 'n_rv_a', 'e_rv_ax'),
                          'n_rv_s': (3, 'suggested', 'n_rv_x', 'e_rv_xs')})
        broken = {row['id']: row['why'] for row in self.every_row(kind='reach', node='n_rv_t', dir='up', mark='breaks')}
        self.assertEqual((broken['n_rv_s']['depth'], broken['n_rv_s']['review']), (3, {'address': '#review/reach/up/n_rv_t/n_rv_s', 'suggested': 1}))
        ladder = {row['id']: row['why'] for row in self.ladder('n_rv_t', 'up')['breaks']['rows']}
        self.assertEqual(ladder['n_rv_s'], broken['n_rv_s'], 'the ladder carries the same row')
        queue = gui_review.find_payload(self.ctx, 'suggested_edges', reach='up.n_rv_t.n_rv_s')['result']
        self.assertEqual([row['id'] for row in queue['items']], ['e_rv_xs'], 'only the Edge the way still needs')
        self.assertEqual(self.assert_upward_rows_follow_one_path_rule(['n_rv_t']), 3)

    def test_k_is_what_the_review_queue_shows_for_the_reach_or_more_when_an_edge_is_deferred(self):
        put(self.project, edge_record('e_s_featb', 'n_feat_b', 'n_ux_b', status='suggested'))  # a second way, shorter, and suggested
        put(self.project, edge_record('e_s_eng', 'n_eng_a', 'n_ux_b', status='suggested'))
        self.reread()
        for direction, target in (('down', DOM), ('down', PRD), ('up', 'n_feat_b'), ('up', 'n_eng_a')):
            for row in self.every_row(kind='reach', node=target, dir=direction, mark='breaks'):
                review = row['why']['review']
                queue = gui_review.find_payload(self.ctx, 'suggested_edges', reach=f'{direction}.{target}.{row["id"]}')['result']
                self.assertEqual(queue['total'], review['suggested'] if review else 0, (direction, target, row['id']))
                if review:
                    self.assertEqual(review['address'], f'#review/reach/{direction}/{target}/{row["id"]}')
        feat = next(row['why']['review'] for row in self.every_row(kind='reach', node=DOM, dir='down', mark='breaks') if row['id'] == 'n_feat_b')
        self.assertEqual(feat['suggested'], 2, 'e_s_uxb and e_s_featb: the way through ARC-010 is a step longer')
        # A deferred Edge is in no queue but still suggested in the model: K stays, the queue shows fewer, as the page says.
        gui_sessions.save_defers(gui_api.GuiContext(self.project, edit=True), {'items': [defer('e_s_uxb')]})
        queue = gui_review.find_payload(self.ctx, 'suggested_edges', reach=f'down.{DOM}.n_feat_b')['result']
        self.assertEqual(([row['id'] for row in queue['items']], feat['suggested']), (['e_s_featb'], 2))
        self.assertEqual(gui_review.find_payload(self.ctx, 'suggested_edges', view='deferred', reach=f'down.{DOM}.n_feat_b')['result']['total'], 1)


class ListTests(ReachCase):
    def setUp(self):
        super().setUp()
        reach_model(self.project)
        self.reread()

    def requests(self, node_id):
        for direction in gui_reach.DIRS:
            for layer in (None, *LAYERS):
                for mark in (None, *gui_reach.MARKS):
                    yield {'kind': 'reach', 'node': node_id, 'dir': direction, **({'layer': layer} if layer else {}), **({'mark': mark} if mark else {})}

    def test_every_number_of_a_ladder_is_the_total_of_the_list_it_opens_and_the_pages_cover_it(self):
        query = ModelQuery(self.project)
        for node_id in sorted(query.nodes):
            for direction in gui_reach.DIRS:
                ladder = self.ladder(node_id, direction)
                for step in ladder['steps']:
                    for mark in LADDER_NUMBERS:
                        self.assertEqual(self.list_of(kind='reach', node=node_id, dir=direction, layer=step['layer'], mark=mark)['total'], step[mark])
                for mark in LADDER_NUMBERS:
                    self.assertEqual(self.list_of(kind='reach', node=node_id, dir=direction, mark=mark)['total'], ladder['total'][mark])
                self.assertEqual(self.list_of(kind='reach', node=node_id, dir=direction, mark='breaks')['total'], ladder['breaks']['total'])
                self.assert_every_node_is_the_unmarked_list(node_id, direction, ladder)
        for arguments in self.requests(DOM):
            rows = self.every_row(**arguments)
            if arguments.get('mark') == 'files':
                order = [(row['path'], row['id']) for row in rows]
            else:
                order = [(row['why']['depth'], row['key'], row['id']) for row in rows]
                if arguments.get('layer'):
                    self.assertEqual({row['layer'] for row in rows} <= {arguments['layer']}, True)
            self.assertEqual(order, sorted(order), arguments)

    def test_every_row_says_why_it_is_in_the_list(self):
        whys = {}
        for arguments in self.requests(DOM):
            for row in self.every_row(**arguments):
                whys.setdefault(arguments.get('mark'), set()).add(row['why']['kind'])
        self.assertEqual(whys, {None: {'reach'}, 'confirmed': {'reach'}, 'suggested': {'reach'}, 'files': {'bound'}, 'breaks': {'break'}})
        rows = {row['id']: row for row in self.every_row(kind='reach', node=DOM, dir='down')}
        self.assertEqual(rows['n_arc_b']['why'], {'kind': 'reach', 'depth': 3, 'basis': 'suggested',
                                                  'via': {'edgeId': 'e_c_arcb', 'type': 'depends_on', 'status': 'confirmed',
                                                          'node': {'id': 'n_ux_b', 'key': 'UX-010', 'layer': 'L3'}}})
        up = {row['id']: row for row in self.every_row(kind='reach', node='n_feat_b', dir='up')}
        self.assertEqual(up[PRD]['why']['via'], {'edgeId': 'e_s_uxb', 'type': 'depends_on', 'status': 'suggested',
                                                 'node': {'id': 'n_ux_b', 'key': 'UX-010', 'layer': 'L3'}}, 'the Node towards the target')

    def test_the_head_names_the_target_and_only_the_whole_downward_reach_has_a_command(self):
        heads = {}
        for arguments in self.requests(DOM):
            head = self.list_of(**arguments)['head']
            self.assertEqual(head['title'], f'reach.{arguments["dir"]}.{arguments.get("mark") or "all"}')
            self.assertEqual(head['subject'], {'kind': 'node', 'id': DOM, 'key': 'DOM-002', 'title': ModelQuery(self.project).nodes[DOM]['title'], 'layer': 'L1'})
            if head['cli']:
                heads[json.dumps(arguments, sort_keys=True)] = head
            self.assertEqual(head['cli'] is None, head['field'] is None)
        self.assertEqual(sorted(heads), sorted(json.dumps(arguments, sort_keys=True) for arguments in (
            {'kind': 'reach', 'node': DOM, 'dir': 'down'}, {'kind': 'reach', 'node': DOM, 'dir': 'down', 'mark': 'confirmed'})))

    def test_every_command_a_head_names_prints_the_lists_number(self):
        def run(found):
            head = found['head']
            words = shlex.split(head['cli'])
            self.assertEqual((words[0], words[-2:]), ('inspan', ['--project', str(self.app)]))
            self.assertEqual(head['cli'], self.ctx.cli(*words[1:-2]), 'built by the one place that makes command lines')
            printed = subprocess.run([*CLI, *words[1:]], capture_output=True, text=True, encoding='utf-8')
            self.assertEqual(printed.returncode, 0, printed.stderr)
            value = json.loads(printed.stdout)
            if head['field']:
                value = value[head['field']]
            self.assertEqual(len(value), found['total'], head)
            return head['field']

        fields = set()
        for node_id in (DOM, PRD, 'n_lost'):
            for mark in (None, 'confirmed'):
                fields.add(run(self.list_of(kind='reach', node=node_id, dir='down', **({'mark': mark} if mark else {}))))
        # Core reports records it could not read around this reach: the command prints {items, incomplete}.
        self.project = broken_project(self, 'missing_title')
        self.app = self.project.parent
        self.reread()
        edges = [json.loads(path.read_text(encoding='utf-8')) for path in sorted((self.project / 'model/edges').glob('*.json'))]
        near = next(edge['to'] for edge in edges if edge['from'] == BROKEN_NODE)
        found = self.list_of(kind='reach', node=near, dir='down')
        self.assertEqual(found['head']['field'], 'items')
        fields.add(run(found))
        self.assertEqual(fields, {'', 'items'})

    def test_arguments_outside_the_lists_are_refused(self):
        for arguments, message in (({}, 'node is required: a Node ID'), ({'node': ''}, 'node is required: a Node ID'),
                                   ({'node': 'n/../x'}, 'node is required: a Node ID'), ({'node': 'n' * 81}, 'node is required: a Node ID'),
                                   ({'node': DOM}, 'dir is required: one of down, up'), ({'node': DOM, 'dir': 'sideways'}, 'dir must be one of: down, up'),
                                   ({'node': DOM, 'dir': 'down', 'layer': 'L7'}, 'layer must be one of: L0, L1, L2, L3, L4, L5, L6'),
                                   ({'node': DOM, 'dir': 'down', 'mark': 'none'}, 'mark must be one of: confirmed, suggested, files, breaks'),
                                   ({'node': DOM, 'dir': 'down', 'row': 'L1'}, 'kind reach does not take row'),
                                   ({'node': DOM, 'dir': 'down', 'breaks': 'some'}, 'kind reach does not take breaks'),
                                   ({'node': DOM, 'dir': 'down', 'reach': f'down.{DOM}.{UX}'}, 'kind reach does not take reach')):
            with self.assertRaisesRegex(ValueError, message, msg=arguments):
                self.list_of(kind='reach', **arguments)
        with self.assertRaisesRegex(NotFoundError, 'unknown node n_nobody_here'):
            self.list_of(kind='reach', node='n_nobody_here', dir='down')
        with self.assertRaisesRegex(NotFoundError, 'unknown node a_one'):
            self.list_of(kind='reach', node='a_one', dir='up')
        with self.assertRaisesRegex(ValueError, 'breaks must be one of: some, none'):
            self.list_of(kind='workflows', breaks='all')


class WorkflowTests(ReachCase):
    def test_the_launcher_counts_the_workflows_with_a_break_and_each_row_carries_its_ladder(self):
        reach_model(self.project)
        put(self.project, node_record('n_flow_quiet', 'DOM-050', 'L1', 'A workflow nothing rests on'))
        put(self.project, node_record('n_flow_kept', 'DOM-051', 'L1', 'A workflow whose one dependant has its code'))
        put(self.project, edge_record('e_kept', 'n_feat_c', 'n_flow_kept'))
        self.reread()
        home = gui_find.home_payload(self.ctx)['result']
        launcher = next(launcher for launcher in home['launchers'] if launcher['key'] == 'workflows')
        self.assertEqual(launcher, {'key': 'workflows', 'number': 1, 'of': 3, 'opens': {'kind': 'workflows', 'breaks': 'some'},
                                    'ofOpens': {'kind': 'workflows'}, 'unknown': None})
        self.assertEqual(self.list_of(**launcher['opens'])['total'], launcher['number'])
        self.assertEqual(self.list_of(**launcher['ofOpens'])['total'], launcher['of'])
        rows = self.every_row(kind='workflows')
        for row in rows:
            ladder = self.ladder(row['id'], 'down')
            # The numbers a row carries are those of the ladder (the row has no `nodes`: the list does not draw that number).
            self.assertEqual(row['reach'], {**{name: ladder['total'][name] for name in ('confirmed', 'suggested', 'files')}, 'breaks': ladder['breaks']['total']}, row['id'])
            self.assertEqual(row['why'], {'kind': 'layer'})
        self.assertEqual([row['key'] for row in self.every_row(kind='workflows', breaks='some')], ['DOM-002'])
        self.assertEqual([row['key'] for row in self.every_row(kind='workflows', breaks='none')], ['DOM-050', 'DOM-051'])
        self.assertEqual({row['why']['kind'] for row in self.every_row(kind='workflows', breaks='none')}, {'breaks'})
        heads = [self.list_of(kind='workflows', **arguments)['head'] for arguments in ({}, {'breaks': 'some'}, {'breaks': 'none'})]
        self.assertEqual([(head['title'], head['cli'] is None) for head in heads], [('workflows.all', False), ('workflows.some', True), ('workflows.none', True)])
        self.assertEqual(heads[0]['cli'], self.ctx.cli('list', '--layer', 'L1', '--summary', '--limit', 1))

    def test_a_model_without_workflows_or_without_anything(self):
        self.project = self.empty()
        self.reread()
        launcher = next(launcher for launcher in gui_find.home_payload(self.ctx)['result']['launchers'] if launcher['key'] == 'workflows')
        self.assertEqual((launcher['number'], launcher['of']), (0, 0))
        self.assertEqual([self.list_of(kind='workflows', **arguments)['total'] for arguments in ({}, {'breaks': 'some'}, {'breaks': 'none'})], [0, 0, 0])
        with self.assertRaises(NotFoundError):
            self.ladder(DOM, 'down')
        # The minimal model has one workflow and no rule and no file: its ladders count no file.
        self.project = example_copy(self, MINIMAL)
        self.reread()
        ladder = self.ladder(DOM, 'down')
        self.assertEqual((ladder['total']['files'], ladder['breaks']['total']), (0, 3), 'UX, ARC and FEAT lack their code')
        self.assertEqual(self.list_of(kind='workflows', breaks='some')['total'], 1)
        # Without its one Node of L1 the launcher counts none.
        (self.project / f'model/nodes/{DOM}.json').unlink()
        for edge in ('e_001', 'e_002', 'e_003'):
            (self.project / f'model/edges/{edge}.json').unlink()
        self.reread()
        launcher = next(launcher for launcher in gui_find.home_payload(self.ctx)['result']['launchers'] if launcher['key'] == 'workflows')
        self.assertEqual((launcher['number'], launcher['of']), (0, 0))
        self.assertEqual(self.ladder(PRD, 'down')['total'], {'confirmed': 1, 'suggested': 0, 'files': 0, 'nodes': 1})

    def empty(self):
        store = example_copy(self, MINIMAL)
        for folder in ('nodes', 'edges'):
            for path in (store / 'model' / folder).glob('*.json'):
                path.unlink()
        return store


class IndexTests(ReachCase):
    def setUp(self):
        super().setUp()
        reach_model(self.project)
        self.reread()

    def test_the_reach_is_built_once_a_snapshot_and_again_only_after_the_model_changed(self):
        real = ModelQuery.impact_tree
        with patch.object(ModelQuery, 'impact_tree', autospec=True, side_effect=real) as searched, \
                patch.object(gui_reach, 'rests_on_reach', side_effect=design_overview.rests_on_reach) as upward:
            first = gui_lens.focus_reach(self.ctx, DOM, 'down')
            self.assertIs(first['gui']['cached'], False)
            self.assertIs(gui_find.home_payload(self.ctx)['gui']['cached'], False, "Home builds P2's aggregate; the reach of DOM it reads is kept")
            for _ in range(3):
                self.assertIs(gui_lens.focus_reach(self.ctx, DOM, 'down')['gui']['cached'], True)
                self.assertIs(gui_find.find_list(self.ctx, {'kind': 'reach', 'node': DOM, 'dir': 'down', 'mark': 'breaks'})['gui']['cached'], True)
            self.assertEqual(searched.call_count, 1)
            for _ in range(2):
                gui_lens.focus_reach(self.ctx, 'n_feat_b', 'up')
                gui_lens.focus_reach(self.ctx, FEAT, 'up')
            self.assertEqual((searched.call_count, upward.call_count), (1, 2), 'the two upward searches are made once a snapshot')
            gui_find.find_list(self.ctx, {'kind': 'workflows'})
            gui_find.home_payload(self.ctx)
            gui_find.find_list(self.ctx, {'kind': 'workflows', 'breaks': 'some'})
            self.assertEqual(searched.call_count, 1, 'the one workflow was kept: its numbers cost no other search')
            generation = self.ctx.cache.generation
            self.ctx.cache.current(force=True)  # the files are read again and are the same: no new generation
            self.assertIs(gui_lens.focus_reach(self.ctx, DOM, 'down')['gui']['cached'], True)
            self.assertEqual((searched.call_count, self.ctx.cache.generation), (1, generation), 'not before the model changed')
            put(self.project, node_record('n_new', 'API-900', 'L4', 'A new API'))
            put(self.project, edge_record('e_new', 'n_new', DOM))
            self.ctx.cache.current(force=True)
            after = gui_lens.focus_reach(self.ctx, DOM, 'down')
            self.assertEqual((after['gui']['generation'], after['gui']['cached']), (generation + 1, False))
            self.assertEqual(after['result']['steps'][4]['confirmed'], first['result']['steps'][4]['confirmed'] + 1)
            self.assertEqual(searched.call_count, 2)
            gui_lens.focus_reach(self.ctx, FEAT, 'up')
            self.assertEqual(upward.call_count, 4, 'a new snapshot: the two searches are made again')

    def test_a_list_that_makes_a_reach_says_it_was_not_cached(self):
        self.assertIs(gui_find.home_payload(self.ctx)['gui']['cached'], False)
        self.assertIs(gui_find.find_list(self.ctx, {'kind': 'nodes'})['gui']['cached'], True, "P2's aggregate is built")
        arguments = {'kind': 'reach', 'node': FEAT, 'dir': 'up', 'mark': 'confirmed'}
        self.assertIs(gui_find.find_list(self.ctx, arguments)['gui']['cached'], False, 'this request made the reach')
        self.assertIs(gui_find.find_list(self.ctx, arguments)['gui']['cached'], True)
        self.assertIs(gui_find.find_list(self.ctx, {**arguments, 'mark': 'breaks'})['gui']['cached'], True, 'one reach for every list of it')

    def test_the_last_reaches_asked_for_are_kept_and_an_older_one_is_made_again(self):
        query = ModelQuery(self.project)
        pairs = [(node_id, direction) for node_id in sorted(query.nodes) for direction in gui_reach.DIRS][:gui_reach.REACH_KEPT + 1]
        real = ModelQuery.impact_tree
        with patch.object(ModelQuery, 'impact_tree', autospec=True, side_effect=real) as searched:
            for node_id, direction in pairs:
                gui_lens.focus_reach(self.ctx, node_id, direction)
            made = searched.call_count
            self.assertEqual(len(self.ctx.reach_index.kept), gui_reach.REACH_KEPT)
            gui_lens.focus_reach(self.ctx, *pairs[-1])
            self.assertEqual(searched.call_count, made, 'the last one is kept')
            again = gui_lens.focus_reach(self.ctx, *pairs[0])
            self.assertIs(again['gui']['cached'], False)
            self.assertEqual(searched.call_count, made + (pairs[0][1] == 'down'))
        self.assertEqual(again['result'], gui_lens.focus_reach(gui_api.GuiContext(self.project), *pairs[0])['result'], 'made again, the same')

    def test_a_build_that_fails_leaves_no_table_behind(self):
        gui_lens.focus_reach(self.ctx, DOM, 'down')
        put(self.project, node_record('n_new', 'API-900', 'L4', 'A new API'))
        self.ctx.cache.current(force=True)
        with patch.object(gui_reach.ReachIndex, '_build', side_effect=RuntimeError('half way')):
            with self.assertRaises(RuntimeError):
                gui_lens.focus_reach(self.ctx, DOM, 'down')
        self.assertIsNone(self.ctx.reach_index.stamp)
        self.assertIs(gui_lens.focus_reach(self.ctx, DOM, 'down')['gui']['cached'], False)

    def test_no_other_route_builds_the_reach(self):
        self.serve()
        for path in ('/api/project', f'/api/focus/node/{DOM}', f'/api/focus/node/{DOM}/group?side=down&group=L2', '/api/find?kind=nodes',
                     '/api/find?kind=suggested_edges', '/api/review/summary', f'/api/nodes/{DOM}/impact'):
            self.get(path)
        self.assertIsNone(self.server.app.ctx.reach_index.workflows, 'the lists of P2 that are not workflows need no reach')
        self.assertEqual(len(self.server.app.ctx.reach_index.kept), 0)
        self.get('/api/home')
        self.assertEqual(set(self.server.app.ctx.reach_index.workflows), {DOM})


class RouteTests(ReachCase):
    """The routes over HTTP: what the functions answer, the checks every GET route has, and no write anywhere."""

    def setUp(self):
        super().setUp()
        reach_model(self.project)
        self.reread()

    def paths(self):
        return (f'/api/focus/node/{DOM}/reach?dir=down', f'/api/focus/rule/{DOM}', '/api/focus/file/a_two', '/api/focus/file/a_two/group?group=L6',
                f'/api/find?kind=reach&node={DOM}&dir=down', '/api/find?kind=workflows&breaks=some',
                f'/api/find?kind=suggested_edges&reach=down.{DOM}.n_feat_b')

    def test_the_routes_answer_what_the_functions_answer(self):
        self.serve()
        for path, direct in ((f'/api/focus/node/{DOM}/reach?dir=down', lambda: gui_lens.focus_reach(self.ctx, DOM, 'down')),
                             (f'/api/focus/node/{FEAT}/reach?dir=up', lambda: gui_lens.focus_reach(self.ctx, FEAT, 'up')),
                             (f'/api/focus/rule/{DOM}', lambda: gui_lens.focus_rule(self.ctx, DOM)),
                             ('/api/focus/file/a_two', lambda: gui_lens.focus_file(self.ctx, 'a_two')),
                             ('/api/focus/file/a_two/group?group=units&limit=1', lambda: gui_lens.focus_file_group(self.ctx, 'a_two', 'units', None, '1')),
                             (f'/api/find?kind=reach&node={DOM}&dir=down&mark=breaks&limit=2&offset=1',
                              lambda: gui_find.find_list(self.ctx, {'kind': 'reach', 'node': DOM, 'dir': 'down', 'mark': 'breaks', 'limit': '2', 'offset': '1'}))):
            answer = self.get(path)
            self.assertEqual(answer['result'], direct()['result'], path)
            self.assertEqual(set(answer['gui']), {'snapshotHash', 'generation', 'cached', 'elapsedMs'})
            self.assertEqual(answer['gui']['snapshotHash'], self.get('/api/project')['result']['snapshotHash'])

    def test_hostile_requests_are_refused_and_never_reach_a_file(self):
        self.serve()
        long = 'n_' + 'a' * 4998
        for hostile in ('ab', 'n_' + 'a' * 79, long, '..', '../..', f'..%2F{DOM}', f'{DOM}%2F..%2F..%2Fconfig', f'{DOM}/../{PRD}', f'{DOM}.json',
                        f'{DOM}%00', quote('n_가나다'), '%2e%2e%2f%2e%2e%2fetc%2fpasswd', f'{DOM}%20', f'{DOM}%0a', f'%0a{DOM}'):
            for path in (f'/api/focus/node/{hostile}/reach?dir=down', f'/api/focus/rule/{hostile}', f'/api/focus/file/{hostile}',
                         f'/api/focus/file/{hostile}/group?group=L1'):
                error = self.get(path, 404)['error']
                self.assertEqual(error['code'], 'NOT_FOUND', path[:60])
                self.assertIn('no API route', error['message'], path[:60])
        # An id of the pattern that no record has, and a Node's id given as a file's or the reverse, are not found.
        for path, message in ((f'/api/focus/node/n_nobody_here/reach?dir=down', 'unknown node n_nobody_here'),
                              ('/api/focus/node/a_two/reach?dir=up', 'unknown node a_two'), ('/api/focus/rule/a_two', 'unknown node a_two'),
                              ('/api/focus/rule/e_001', 'unknown node e_001'), ('/api/focus/file/a_nobody_here', 'unknown artifact a_nobody_here'),
                              (f'/api/focus/file/{DOM}', f'unknown artifact {DOM}'), (f'/api/focus/file/{DOM}/group?group=L1', f'unknown artifact {DOM}'),
                              (f'/api/find?kind=reach&node=a_two&dir=down', 'unknown node a_two'),
                              (f'/api/find?kind=suggested_edges&reach=down.{DOM}.n_nobody_here', 'unknown node n_nobody_here'),
                              (f'/api/find?kind=suggested_edges&reach=up.a_two.{DOM}', 'unknown node a_two')):
            self.assertEqual(self.get(path, 404)['error'], {'code': 'NOT_FOUND', 'message': message, 'action': 'inspect', 'retryable': False}, path)
        for query in ('', '?dir=', '?dir=DOWN', '?dir=left', '?dir=down%00', '?dir[]=down', '?dir=../up'):
            self.assertEqual(self.get(f'/api/focus/node/{DOM}/reach{query}', 400)['error']['code'], 'INVALID_INPUT', query)
            self.assertEqual(self.get(f'/api/focus/node/n_nobody_here/reach{query}', 400)['error']['code'], 'INVALID_INPUT', 'checked before the Node')
        for query in ('', '?group=', '?group=L7', '?group=implements', '?group=../units', '?group=units&limit=0', '?group=units&limit=51',
                      '?group=units&offset=-1', '?group=units&offset=two', f'?group=units&offset={2 ** 63}'):
            self.assertEqual(self.get(f'/api/focus/file/a_two/group{query}', 400)['error']['code'], 'INVALID_INPUT', query)
            self.assertEqual(self.get(f'/api/focus/file/a_nobody_here/group{query}', 400)['error']['code'], 'INVALID_INPUT', query)
        for query in ('kind=reach', f'kind=reach&node={long}', 'kind=reach&node=..%2Fconfig', f'kind=reach&node={DOM}', f'kind=reach&node={DOM}&dir=x',
                      f'kind=reach&node={DOM}&dir=down&layer=L9', f'kind=reach&node={DOM}&dir=down&mark=all', f'kind=reach&node={DOM}&dir=down&rule={DOM}',
                      'kind=workflows&breaks=all', f'kind=suggested_edges&reach=down.{DOM}', f'kind=suggested_edges&reach=down.{DOM}.{long}',
                      f'kind=suggested_edges&reach=down.{DOM}.{UX}&node={UX}'):
            self.assertEqual(self.get(f'/api/find?{query}', 400)['error']['code'], 'INVALID_INPUT', query[:80])
        # An argument a route does not know is not read; a repeated one uses its first value.
        self.assertEqual(self.get(f'/api/focus/node/{DOM}/reach?dir=up&dir=down&lens=x&path=/etc/passwd')['result']['dir'], 'up')
        self.assertEqual(self.get('/api/focus/file/a_two?group=x&limit=0')['result']['target']['id'], 'a_two')
        for path in (f'/api/focus/node/{DOM}/reach/rows', f'/api/focus/rule/{DOM}/group', '/api/focus/file/', '/api/focus/files/a_two', f'/api/focus/edge/{DOM}'):
            self.assertEqual(self.get(path, 404)['error']['code'], 'NOT_FOUND', path)

    def test_a_broken_record_answers_as_the_other_node_routes_do(self):
        self.project = broken_project(self, 'missing_title')
        self.serve()
        reference = self.get(f'/api/nodes/{BROKEN_NODE}/impact', 400)['error']
        self.assertEqual(reference['code'], 'BROKEN_RECORD')
        for path in (f'/api/focus/node/{BROKEN_NODE}/reach?dir=down', f'/api/focus/node/{BROKEN_NODE}/reach?dir=up', f'/api/focus/rule/{BROKEN_NODE}',
                     f'/api/find?kind=reach&node={BROKEN_NODE}&dir=down', f'/api/find?kind=suggested_edges&reach=down.{BROKEN_NODE}.{BROKEN_NODE}'):
            self.assertEqual(self.get(path, 400)['error'], reference, path)

    def test_host_origin_and_token_are_checked_exactly_as_on_the_other_get_routes(self):
        self.serve()
        reference = f'/api/nodes/{PRD}'
        hostile = [{'headers': {'Host': f'evil.example:{self.port}'}}, {'headers': {'Host': 'attacker.test'}}, {'token': False},
                   {'headers': {'X-Inspan-Token': 'wrong'}}, {'headers': {'X-Inspan-Token': ''}}, {'headers': {'Origin': 'http://evil.example'}},
                   {'headers': {'Origin': f'http://127.0.0.1:{self.port + 1}'}}, {'headers': {'Origin': 'null'}},
                   {'headers': {'Sec-Fetch-Site': 'cross-site'}}, {'headers': {'Sec-Fetch-Site': 'same-site'}},
                   {'token': False, 'headers': {'Cookie': f'X-Inspan-Token={self.token}'}}]
        for options in hostile:
            expected = self.get(reference, 403, **options)
            self.assertEqual(expected['error']['code'], 'FORBIDDEN_ORIGIN', options)
            for path in self.paths():
                self.assertEqual(self.get(path, 403, **options), expected, (path, options))
        self.assertIsNone(getattr(self.server.app.ctx, 'reach_index', None), 'a refused request reads nothing')
        self.assertIsNone(getattr(self.server.app.ctx, 'home_index', None))
        for options in ({'headers': {'Origin': f'http://127.0.0.1:{self.port}', 'Sec-Fetch-Site': 'same-origin'}}, {'headers': {'Host': f'localhost:{self.port}'}}):
            for path in self.paths():
                self.get(path, 200, **options)
        for path in self.paths()[:4]:
            for method in ('POST', 'PUT', 'DELETE'):
                body = {} if method == 'POST' else None
                self.assertEqual(self.get(path, 405, method=method, body=body)['error'],
                                 {'code': 'METHOD_NOT_ALLOWED', 'message': self.get(reference, 405, method=method, body=body)['error']['message']
                                  .replace(reference, path.split('?')[0]), 'action': 'inspect', 'retryable': False},
                                 (method, path))
        headers = {}
        for path in ('/api/project', *self.paths()):
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
            self.addCleanup(connection.close)
            connection.request('GET', path, headers={'Host': f'127.0.0.1:{self.port}', 'X-Inspan-Token': self.token})
            response = connection.getresponse()
            response.read()
            headers[path] = {name.lower(): value for name, value in response.getheaders() if name.lower() not in ('content-length', 'date')}
        self.assertIn('content-security-policy', headers['/api/project'])
        for path, found in headers.items():
            self.assertEqual(found, headers['/api/project'], path)

    def test_nothing_is_written_by_any_request(self):
        self.serve()
        self.get('/api/project')  # the first read of a store may make its lock file
        before = tree(self.app)
        for path in self.paths():
            self.get(path)
        for node_id in (DOM, FEAT, 'n_feat_b'):
            for direction in gui_reach.DIRS:
                ladder = self.get(f'/api/focus/node/{node_id}/reach?dir={direction}')['result']
                for step in ladder['steps']:
                    self.get('/api/find?' + urlencode({'kind': 'reach', 'node': node_id, 'dir': direction, 'layer': step['layer'], 'mark': 'files'}))
        for group in ('units', 'rules', 'L4', 'L6'):
            self.get(f'/api/focus/file/a_two/group?group={group}')
        self.get(f'/api/focus/node/{DOM}/reach?dir=x', 400)
        self.get(f'/api/focus/rule/{DOM}', 405, method='POST', body={'write': True})
        self.assertEqual(tree(self.app), before)
        self.assertFalse((self.app / 'design' / 'gui').exists())

    def test_the_stage_adds_four_get_routes_and_no_route_that_writes(self):
        self.serve()
        routes = [(method, pattern) for method, pattern, _ in self.server.app.routes()]
        self.assertEqual([pattern for method, pattern in routes if method != 'GET'], ['/api/export'])
        identifier = gui_server.ID
        stage_p4 = ('/source', '/source/group', '/doc')  # the routes of P4 under the same heads: tests/test_gui_source.py holds them
        self.assertEqual([pattern for _, pattern in routes if pattern.startswith(('/api/focus/node/(', '/api/focus/rule', '/api/focus/file'))
                          and not pattern.endswith(stage_p4)],
                         [rf'/api/focus/node/(?P<id>{identifier})', rf'/api/focus/node/(?P<id>{identifier})/group',
                          rf'/api/focus/node/(?P<id>{identifier})/reach', rf'/api/focus/rule/(?P<id>{identifier})',
                          rf'/api/focus/file/(?P<id>{identifier})', rf'/api/focus/file/(?P<id>{identifier})/group'])
        # No name of a Core function that applies, approves or recovers, and no call that writes a file, in the modules of this stage.
        for module in (gui_reach, gui_lens):
            source = Path(module.__file__)
            self.assertIn(source, sorted(source.parent.glob('*.py')), 'SafetyTests of tests/test_gui_review_sessions.py walk it')
            parsed = ast.parse(source.read_text(encoding='utf-8'))
            names = {node.id for node in ast.walk(parsed) if isinstance(node, ast.Name)} | \
                {node.attr for node in ast.walk(parsed) if isinstance(node, ast.Attribute)} | \
                {part for node in ast.walk(parsed) if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names for part in alias.name.split('.')}
            self.assertEqual(names & {'apply_changeset', 'apply_erasure', 'approve_request', 'recover_transaction', 'recover_erasure', 'write_bytes',
                                      'write_text', 'mkdir', 'unlink', 'rename', 'replace', 'open'}, set(), module.__name__)


def deep_store(case_class):
    """(store, the root): one L0 root and 120 Nodes in each of L1 to L6, each resting on two Nodes of the layer above, one Edge
    confirmed and one suggested; titles of 200 Korean characters, keys of 60 characters. Every Node of L3 to L6 lacks its code:
    hundreds of breaks, and the reach of the root is every Node."""
    folder = tempfile.TemporaryDirectory(prefix='reach-deep-')
    case_class.addClassCleanup(folder.cleanup)
    store = Path(folder.name).resolve() / '.inspan'
    shutil.copytree(MINIMAL, store)
    title = lambda number: (f'노드 {number}: 출고 지시와 재고 할당을 함께 다루는 화면의 아주 긴 제목 ' * 8)[:200]  # noqa: E731
    put(store, node_record('n_root', 'ROOT-001', 'L0', title(0)))
    above = ['n_root']
    for at, layer in enumerate(LAYERS[1:], start=1):
        ids = []
        for number in range(120):
            node_id = put(store, node_record(f'n_deep_{layer}_{number:03d}', f'D{at}-{"9" * 50}{number:03d}', layer, title(number)))
            for step, status in ((0, 'confirmed'), (1, 'suggested')):
                put(store, edge_record(f'e_deep_{layer}_{number:03d}_{step}', node_id, above[(number + step * 7) % len(above)], status=status))
            ids.append(node_id)
        above = ids
    put(store, file_record('a_deep', 'src/' + '깊은_폴더/' * 40 + 'file.py', [(f'n_deep_L4_{number:03d}', 'consumes', 'confirmed') for number in range(120)]))
    return store, 'n_root'


WIDE = '\x01'  # JSON writes it with six bytes, the most any character takes
PATH_WIDE = '\U0001d538'  # a path may not hold a control character: UTF-8 writes this one with four bytes


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


RULE_UNITS = [('u_' + sha(f'rule unit {at}'), WIDE * 399 + str(at)) for at in range(7)]  # the units of `ruled_file`, of 400 characters


def bound_model(store, files=300):
    """The root (L0) of the model built to break the cap of a page of files: Node IDs of 66 characters, keys of 60, and `files`
    files each bound to the 8 Nodes of L4 below the root, each binding through its own unit with a Korean name of 400 characters."""
    key = lambda number: 'K' + 'A' * 54 + f'-{number:04d}'  # noqa: E731
    name = lambda number, at: ('입고 주문 표는 빈 목록이면 안내 문구를 보인다 ' * 20)[:394] + f'{number:03d}-{at:02d}'  # noqa: E731
    root = put(store, node_record('n_' + sha('root'), key(0), 'L0', '뿌리'))
    nodes = []
    for at in range(8):
        nodes.append(put(store, node_record('n_' + sha(f'l4_{at}'), key(at + 1), 'L4', f'구현 노드 {at}')))
        put(store, edge_record('e_' + sha(f'e{at}'), nodes[-1], root))
    for number in range(files):
        units = [('u_' + sha(f'u{number}_{at}'), name(number, at)) for at in range(8)]
        put(store, file_record('a_' + sha(f'a{number}'), f'src/module{number:03d}/service.py',
                               [(node, 'implements', 'confirmed', unit) for node, (unit, _) in zip(nodes, units)], units=units))
    return root


def ruled_file(store, rules=60, bindings=()):
    """The ID of a file in the scope of `rules` rules of L5 and bound to each seven times (and by `bindings` before them), through units
    whose names, like the rules' titles and globs, are of the character JSON writes with the most bytes: every row of the file's rules
    names six bindings of the longest texts there are. The path is of 300 characters of four bytes."""
    path = PATH_WIDE * 300
    globs = ['{' + WIDE * (100 - at) + ',' + path + '}' for at in range(3)]
    units, bindings = RULE_UNITS, list(bindings)
    for number in range(rules):
        node_id = put(store, {**node_record('n_' + sha(f'rule {number}'), 'R' + 'A' * 54 + f'-{number:04d}', 'L5', WIDE * 200, lifecycle='approved',
                                            content={'description': 'x', 'appliesTo': globs}), 'type': 'a' * 60})
        bindings += [(node_id, ('follows', 'deviates')[at % 2], 'suggested', unit) for at, (unit, _) in enumerate(units)]
    return put(store, file_record('a_' + sha('ruled'), path, bindings, units=units, condition='stale'))


def worst_model(store):
    """{root, flow, feature, file}: a model that `inspan validate` passes, whose every text is as long as the schema allows and of the
    character JSON writes with the most bytes. A root workflow and 59 more resting on it, 60 features below it, all by suggested
    Edges; 60 stale files each bound to 8 features through units of 400 characters; and one file (`ruled_file`) bound to every
    feature through node paths of 2,000 characters and seven times to each of 60 rules."""
    numbers = itertools.count(1)

    def node(name, layer):
        return put(store, {**node_record('n_' + sha(name), 'K' + 'A' * 54 + f'-{next(numbers):04d}', layer, WIDE * 200, lifecycle='deprecated'),
                           'type': 'a' * 60})

    root = node('root', 'L1')
    flows = [node(f'flow {number}', 'L1') for number in range(59)]
    features = [node(f'feature {number}', 'L6') for number in range(60)]
    for number, found in enumerate(flows + features):
        put(store, edge_record('e_' + sha(f'edge {number}'), found, root, type='constrained_by', status='suggested'))
    for number in range(60):
        units = [('u_' + sha(f'unit {number} {at}'), WIDE * 399 + str(at)) for at in range(8)]
        put(store, file_record('a_' + sha(f'file {number}'), PATH_WIDE * 297 + f'{number:03d}',
                               [(features[(number + at) % 60], 'implements', 'suggested', units[at][0]) for at in range(8)], units=units, condition='stale'))
    file_id = ruled_file(store, 60, [(feature, 'implements', 'suggested', RULE_UNITS[number % 7][0], '/content/' + WIDE * 2000)
                                     for number, feature in enumerate(features)])
    return {'root': root, 'flow': flows[0], 'feature': features[0], 'file': file_id}


def assert_list_cut_in_order(case, call, expected):
    """The cap of a page (gui_find.LIST_BYTES, patched) set one byte below the answer that fitted last: the answers go through the
    cuts `expected`, in that order, and then the page is refused. The sentence of the refusal is returned."""
    call()  # the first answer says cached false
    seen, most = [], 10 ** 9
    while len(seen) <= len(expected):
        with patch.object(gui_find, 'LIST_BYTES', most):
            try:
                answer = call()
            except RuntimeError as error:
                refused = str(error)
                break
        size = len(gui_api.json_body({**answer, 'gui': {**answer['gui'], 'elapsedMs': 0.0}}))
        case.assertLessEqual(size + gui_focus.ELAPSED_ROOM, most, 'never more than the cap')
        seen.append(answer['result']['cut'])
        most = size + gui_focus.ELAPSED_ROOM - 1
    else:
        refused = None
    case.assertEqual(seen, expected, 'the steps of the contract, in its order, and then a refusal')
    case.assertIsNotNone(refused, 'a page that does not fit at the last step is refused')
    return refused


def validated(case, store):
    """`inspan validate` passes the store's project."""
    done = subprocess.run([*CLI, 'validate', '--project', str(Path(store).parent)], capture_output=True, text=True, encoding='utf-8')
    case.assertEqual(done.returncode, 0, done.stdout[-600:] + done.stderr[-600:])
    case.assertEqual(json.loads(done.stdout)['status'], 'passed')


class GeneratedTests(ReachCase):
    """One generated store for the class, only read: the caps in bytes and rows on a deep and wide reach."""

    @classmethod
    def setUpClass(cls):
        cls.store, cls.root = deep_store(cls)
        cls.shared = gui_api.GuiContext(cls.store)

    def setUp(self):
        super().setUp()
        self.project, self.ctx = self.store, self.shared

    def test_a_ladder_of_hundreds_of_breaks_is_within_16384_bytes_and_true(self):
        for node_id, direction in ((self.root, 'down'), ('n_deep_L6_000', 'up'), ('n_deep_L3_005', 'down'), ('n_deep_L3_005', 'up')):
            answer = gui_lens.focus_reach(self.ctx, node_id, direction)
            body = gui_api.json_body(answer)
            self.assertLessEqual(len(body), gui_focus.FOCUS_BYTES, node_id)
            result = answer['result']
            self.assertLessEqual(len(result['breaks']['rows']), gui_reach.BREAKS_MAX)
            self.assertEqual(len(result['steps']), 7)
            self.assertLessEqual(len(result['steps']) + len(result['breaks']['rows']), 170)
        down = gui_lens.focus_reach(self.ctx, self.root, 'down')['result']
        self.assertEqual(down['total'], {'confirmed': 720, 'suggested': 0, 'files': 1, 'nodes': 720})
        self.assertEqual(down['breaks']['total'], 480)
        self.assertIn(down['cut'], [None, *({'chars': chars} for chars in gui_focus.CUT_CHARS)])
        self.assertTrue(all(row['title'].endswith(gui_focus.ELLIPSIS) for row in down['breaks']['rows']) or down['cut'] is None)
        self.assertEqual(self.assert_true_ladders(self.store, [self.root, 'n_deep_L3_005', 'n_deep_L6_119']), 6)

    def test_every_node_of_a_reach_is_the_total_of_its_list_with_no_mark(self):
        for node_id in sorted(ModelQuery(self.store).nodes):
            for direction in gui_reach.DIRS:
                self.assert_every_node_is_the_unmarked_list(node_id, direction)

    def test_upward_every_row_is_one_step_beyond_the_node_it_was_reached_from(self):
        # Each Node rests on one Node of the layer above by a confirmed Edge and on another by a suggested one.
        layers = {layer: sorted(node_id for node_id in ModelQuery(self.store).nodes if f'_{layer}_' in node_id) for layer in ('L3', 'L6')}
        self.assertGreater(self.assert_upward_rows_follow_one_path_rule([*layers['L6'][:40], *layers['L3'][:10]]), 800)

    def test_every_page_of_the_reach_is_within_65536_bytes_and_50_rows(self):
        for mark in (None, *gui_reach.MARKS):
            for direction, node_id in (('down', self.root), ('up', 'n_deep_L6_000')):
                arguments = {'kind': 'reach', 'node': node_id, 'dir': direction, **({'mark': mark} if mark else {})}
                total = self.list_of(**arguments)['total']
                for offset in range(0, max(total, 1), 50):
                    page = gui_find.find_list(self.ctx, {**arguments, 'offset': str(offset)})
                    self.assertLessEqual(len(gui_api.json_body(page)), gui_find.LIST_BYTES, (arguments, offset))
                    self.assertLessEqual(len(page['result']['rows']), 50)
        page = self.list_of(kind='reach', node=self.root, dir='down', mark='files')
        self.assertEqual(page['rows'][0]['path'][0], gui_focus.ELLIPSIS, 'a long path keeps its end')
        self.assertEqual(page['rows'][0]['bindingTotal'], 120)



class FewerBindingsTests(ReachCase):
    """A row of the files of a reach names a Node for each binding it carries, so cutting its texts cannot always bring a page within
    the cap: after the texts the rows carry fewer bindings (gui_find.BINDING_STEPS), `cut` says how many, and every count stays."""

    def test_every_page_of_files_bound_through_long_names_answers_within_the_cap(self):
        root = bound_model(self.project)
        self.reread()
        validated(self, self.project)
        self.serve()
        for layer in (None, 'L4'):
            for offset in range(0, 300, 50):
                arguments = {'kind': 'reach', 'node': root, 'dir': 'down', 'mark': 'files', **({'layer': layer} if layer else {}), 'offset': offset}
                status, data = self.request('/api/find?' + urlencode(arguments))
                self.assertEqual(status, 200, (arguments, data[:300]))
                self.assertLessEqual(len(data), gui_find.LIST_BYTES, arguments)
                result = json.loads(data)['result']
                self.assertEqual((result['total'], len(result['rows'])), (300, 50), arguments)
                self.assertIsNotNone(result['cut'], arguments)
                self.assertEqual(result['cut']['chars'], gui_focus.CUT_CHARS[-1], arguments)
                self.assertIn(result['cut']['bindings'], gui_find.BINDING_STEPS, arguments)
                for row in result['rows']:
                    self.assertEqual((len(row['bindings']), row['bindingTotal'], row['why']['nodes']), (result['cut']['bindings'], 8, 8))
        self.assertEqual(self.ladder(root, 'down')['total'], {'confirmed': 8, 'suggested': 0, 'files': 300, 'nodes': 8})

    def test_the_texts_are_cut_first_then_the_bindings_and_a_page_that_still_does_not_fit_answers_500(self):
        root = bound_model(self.project, 4)
        self.reread()
        files = {'kind': 'reach', 'node': root, 'dir': 'down', 'mark': 'files'}
        refused = assert_list_cut_in_order(self, lambda: gui_find.find_list(self.ctx, files),
                                           [None, *({'chars': chars} for chars in gui_focus.CUT_CHARS),
                                            *({'chars': gui_focus.CUT_CHARS[-1], 'bindings': most} for most in gui_find.BINDING_STEPS)])
        self.assertRegex(refused, r'^a page of reach with its texts and bindings cut is over \d+ bytes$')
        # Rows of Nodes carry no bindings: their page cuts its texts only, and says so when it is refused.
        with patch.object(gui_find, 'LIST_BYTES', 1000), self.assertRaisesRegex(RuntimeError, r'^a page of reach with its texts cut is over 1000 bytes$'):
            gui_find.find_list(self.ctx, {'kind': 'reach', 'node': root, 'dir': 'down'})
        # What the server does with a page that does not fit even then: a JSON 500, and no page.
        self.serve()
        with patch.object(gui_find, 'LIST_BYTES', 2000):
            status, data = self.request('/api/find?' + urlencode(files))
        self.assertEqual((status, json.loads(data)), (500, {'error': {'code': 'INTERNAL_ERROR', 'type': 'RuntimeError',
                                                                      'message': 'a page of reach with its texts and bindings cut is over 2000 bytes',
                                                                      'action': 'inspect', 'retryable': False}}))


class WorstTextTests(ReachCase):
    """No list of the stage answers 500 on a model `inspan validate` passes: every page of every list of the stage, of a model whose
    texts are all as long as the schema allows and of the character JSON writes with the most bytes, is within its cap."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix='reach-worst-')
        cls.addClassCleanup(folder.cleanup)
        cls.store = Path(folder.name).resolve() / '.inspan'
        shutil.copytree(MINIMAL, cls.store)
        cls.ids = worst_model(cls.store)
        cls.shared = gui_api.GuiContext(cls.store)

    def setUp(self):
        super().setUp()
        self.project, self.ctx = self.store, self.shared

    def pages(self, call, arguments):
        """Every page of a list: (its arguments, the answer)."""
        total = call(arguments)['result']['total']
        for offset in range(0, max(total, 1), gui_find.PAGE):
            yield {**arguments, 'offset': str(offset)}, call({**arguments, 'offset': str(offset)})

    def test_every_page_of_every_list_of_the_stage_is_within_its_cap(self):
        validated(self, self.store)
        ids, cuts = self.ids, {}
        find = lambda arguments: gui_find.find_list(self.ctx, arguments)  # noqa: E731
        group = lambda arguments: gui_lens.focus_file_group(self.ctx, ids['file'], arguments['group'], arguments.get('offset'))  # noqa: E731
        lists = [(find, {'kind': 'reach', 'node': node_id, 'dir': direction, **({'mark': mark} if mark else {}), **({'layer': layer} if layer else {})})
                 for direction, node_id in (('down', ids['root']), ('up', ids['feature']), ('up', ids['flow']))
                 for mark in (None, *gui_reach.MARKS) for layer in (None, *LAYERS)]
        lists += [(find, {'kind': 'workflows', **({'breaks': breaks} if breaks else {})}) for breaks in (None, *gui_find.BREAKS)]
        lists += [(group, {'group': name}) for name in gui_lens.FILE_GROUPS]
        for call, arguments in lists:
            for asked, answer in self.pages(call, arguments):
                self.assertLessEqual(len(gui_api.json_body(answer)), gui_find.LIST_BYTES, asked)
                self.assertLessEqual(len(answer['result']['rows']), gui_find.PAGE, asked)
                cuts.setdefault(arguments.get('mark') or arguments.get('group') or arguments['kind'], set()).add(json.dumps(answer['result']['cut']))
        for answer in (gui_lens.focus_reach(self.ctx, ids['root'], 'down'), gui_lens.focus_reach(self.ctx, ids['feature'], 'up'),
                       gui_lens.focus_file(self.ctx, ids['file']), gui_lens.focus_rule(self.ctx, gui_lens.focus_file_group(self.ctx, ids['file'], 'rules')['result']['rows'][0]['id'])):
            self.assertLessEqual(len(gui_api.json_body(answer)), gui_focus.FOCUS_BYTES)
        # The model holds what the steps are there for: the files of the reach and the rules of the file reach the bindings.
        last = gui_focus.CUT_CHARS[-1]
        self.assertIn(json.dumps({'chars': last, 'bindings': gui_find.BINDING_STEPS[0]}), cuts['files'])
        self.assertIn(json.dumps({'chars': last, 'bindings': gui_find.BINDING_STEPS[0]}), cuts['rules'])
        self.assertEqual(gui_find.find_list(self.ctx, {'kind': 'reach', 'node': ids['root'], 'dir': 'down', 'mark': 'files'})['result']['total'], 61)


if __name__ == '__main__':
    unittest.main()
