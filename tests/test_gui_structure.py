"""GUI Structure tab (GET /api/structure...): the business flows, one flow with what rests on its steps, the Nodes on no
flow; the layers and their types as a Node browser; one Node's steps. Every answer bounded."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import unittest

from project_support import minimal_project
from test_gui_server import ServerCase
from inspan.gui import api as gui_api
from inspan.gui import structure as gui_structure
from inspan.core.query import NotFoundError
from inspan.gui.api import GuiContext
from inspan.gui.server import STATIC
from inspan.gui.structure import (AREA_CHIPS, PAGE, STATIONS, STRUCTURE_BYTES, STUBS, WHOLE, structure_area, structure_flow, structure_flows,
                                  structure_layer, structure_layers, structure_node, structure_rests, structure_unassigned, summary)


def node(nid, key, layer, type, content=None, title=None, **more):
    return {'schemaVersion': '0.0.1', 'id': nid, 'key': key, 'layer': layer, 'type': type, 'title': title or key,
            'revision': 1, 'lifecycle': 'draft', 'content': content or {'description': f'{key} does one thing. And more.'}, **more}


def edge(eid, source, target, type='depends_on', status='confirmed', **more):
    return {'schemaVersion': '0.0.1', 'id': eid, 'revision': 1, 'from': source, 'to': target, 'type': type,
            'status': status, 'origin': 'human', 'reason': 'fixture', **more}


# Beside the minimal fixture (the DOM-002 lane; PRD-003, UX-005, ARC-008 rest on it as a whole; FEAT-012 on PRD-003):
# WF-001 (three steps) → WF-002 → WF-003 (suggested) → AA-001, whose key sorts first. On WF-001: UX-010, a user flow,
# at step 1; US-010 at step 2 with US-011 and US-012 resting on it; BR-001 on the flow as a whole. US-020 is on WF-002
# by a suggested Edge only. FND-001, US-021 and ZZ-001 rest on no flow.
NODES = [
    node('n_fnd_001', 'FND-001', 'L0', 'principle'),
    node('n_wf_001', 'WF-001', 'L1', 'workflow', {'description': 'Intake', 'steps': ['Receive', {'step': 'Check', 'person': 'clerk'}, 'File']}),
    node('n_wf_002', 'WF-002', 'L1', 'workflow', {'description': 'Close'}),
    node('n_wf_003', 'WF-003', 'L1', 'archive_policy', {'description': 'Keep. For ten years.'}),
    node('n_aa_001', 'AA-001', 'L1', 'workflow', {'description': 'Audit'}),
    node('n_br_001', 'BR-001', 'L1', 'business_rule', summary='A written summary wins over the description.'),
    node('n_us_010', 'US-010', 'L2', 'user_story'),
    node('n_us_011', 'US-011', 'L2', 'user_story'),
    node('n_us_012', 'US-012', 'L2', 'user_story'),
    node('n_us_020', 'US-020', 'L2', 'user_story'),
    node('n_us_021', 'US-021', 'L2', 'user_story'),
    node('n_zz_001', 'ZZ-001', 'L2', 'aaa_custom'),
    node('n_ux_010', 'UX-010', 'L3', 'user_flow', {'description': 'Screens', 'steps': ['Open', 'Fill']}),
]
EDGES = [
    edge('e_next1', 'n_wf_002', 'n_wf_001'),                      # WF-002 follows WF-001
    edge('e_next2', 'n_wf_003', 'n_wf_002', status='suggested'),  # WF-003 follows WF-002, suggested
    edge('e_next3', 'n_aa_001', 'n_wf_003'),                      # AA-001 follows WF-003
    edge('e_ux1', 'n_ux_010', 'n_wf_001', 'implements', watchPaths=['/content/steps/0']),
    edge('e_us1', 'n_us_010', 'n_wf_001', watchPaths=['/content/steps/1/person']),
    edge('e_rule', 'n_br_001', 'n_wf_001'),
    edge('e_dp2', 'n_us_011', 'n_us_010'),
    edge('e_dp3', 'n_us_012', 'n_us_011', 'implements'),
    edge('e_sugg', 'n_us_020', 'n_wf_002', status='suggested'),
    edge('e_upw', 'n_us_010', 'n_fnd_001', 'constrained_by'),    # US-010 rests on FND-001: FND-001 is on no flow
    edge('e_rel', 'n_us_021', 'n_wf_002', 'related_to'),         # no direction: US-021 is on no flow
    edge('e_rej', 'n_zz_001', 'n_wf_002', status='rejected'),
]


class StructureCase(unittest.TestCase):
    def setUp(self):
        self.store = minimal_project(self)
        self.add(NODES, EDGES)
        self.ctx = GuiContext(self.store)

    def add(self, nodes, edges=()):
        for folder, items in (('nodes', nodes), ('edges', edges)):
            for item in items:
                (self.store / 'model' / folder / f'{item["id"]}.json').write_text(json.dumps(item, ensure_ascii=False), encoding='utf-8')

    def again(self):
        self.ctx = GuiContext(self.store)

    def flows(self, **more):
        return structure_flows(self.ctx, **more)['result']

    def flow(self, nid, **more):
        return structure_flow(self.ctx, nid, **more)['result']


class FlowMapTests(StructureCase):
    def test_flows_go_top_down_after_the_flows_they_follow_then_by_key(self):
        result = self.flows()
        self.assertEqual([f['key'] for f in result['flows']], ['DOM-002', 'WF-001', 'WF-002', 'WF-003', 'AA-001'],
                         'AA-001 sorts first by key but follows WF-003')
        flows = {f['key']: f for f in result['flows']}
        self.assertEqual(flows['WF-001']['following'], [{'id': 'n_wf_002', 'key': 'WF-002', 'status': 'confirmed'}])
        self.assertEqual(flows['WF-002']['following'], [{'id': 'n_wf_003', 'key': 'WF-003', 'status': 'suggested'}])
        self.assertEqual((result['total'], result['offset'], result['next'], result['cut']), (5, 0, None, None))

    def test_a_flow_box_counts_its_steps_and_the_nodes_resting_on_it_by_type(self):
        flows = {f['key']: f for f in self.flows()['flows']}
        wf = flows['WF-001']
        self.assertEqual((wf['steps'], wf['source'], wf['nodes'], wf['subflows'], wf['type']), (3, 'steps', 5, 1, 'workflow'))
        self.assertEqual(wf['kinds'], [{'type': 'user_story', 'n': 3}, {'type': 'business_rule', 'n': 1}, {'type': 'user_flow', 'n': 1}])
        self.assertEqual(wf['kindsMore'], 0)
        self.assertEqual(wf['summary'], 'Intake')
        self.assertEqual(flows['WF-003']['summary'], 'Keep.', 'the first sentence of content.description')
        self.assertEqual((flows['WF-002']['nodes'], flows['WF-002']['steps']), (1, 0), 'a suggested link counts, related_to and rejected do not')
        self.assertEqual(flows['DOM-002']['dropped'], 0)

    def test_nodes_resting_on_no_flow_are_counted_and_listed(self):
        self.assertEqual(self.flows()['unassigned'], 3)
        rows = structure_unassigned(self.ctx)['result']
        self.assertEqual([(r['layer'], r['key']) for r in rows['rows']], [('L0', 'FND-001'), ('L2', 'US-021'), ('L2', 'ZZ-001')],
                         'by layer, then key; lanes are flows, not unassigned')
        self.assertEqual((rows['total'], rows['next']), (3, None))
        self.assertEqual(rows['rows'][0]['summary'], 'FND-001 does one thing.')

    def test_warnings_a_broken_lane_and_transitions_that_cannot_be_drawn(self):
        self.add([node('n_wf_bad', 'WF-900', 'L1', 'workflow', {'description': 'x', 'steps': 'not a list'}),
                  node('n_wf_sm', 'WF-901', 'L1', 'workflow', {'description': 'y', 'states': ['a', 'b'],
                                                                'transitions': [{'from': 'a', 'to': 'b'}, {'from': 'b', 'to': 'gone'}]})])
        self.again()
        flows = {f['key']: f for f in self.flows()['flows']}
        self.assertEqual((flows['WF-900']['broken'], flows['WF-900']['steps']), ('STEPS_SHAPE', 0))
        self.assertEqual(flows['WF-901']['dropped'], 1)
        broken = self.flow('n_wf_bad')['broken']
        self.assertEqual((set(broken), broken['code']), ({'code', 'message'}, 'STEPS_SHAPE'), 'the code and a cut message only')

    def test_a_model_without_lanes_has_no_flows_and_every_node_unassigned(self):
        for path in (self.store / 'model' / 'nodes').glob('*.json'):
            if json.loads(path.read_text(encoding='utf-8'))['layer'] == 'L1':
                path.unlink()
        self.again()
        answer = structure_flows(self.ctx)
        result = answer['result']
        self.assertEqual((result['flows'], result['total'], result['next']), ([], 0, None))
        self.assertEqual(result['unassigned'], result['nodes'])
        self.assertIn('inspan change steps.proposal.json', answer['gui']['cli']['change'])
        self.assertIn('--project', answer['gui']['cli']['change'])


class FlowTests(StructureCase):
    def test_a_flow_puts_the_nodes_of_each_step_beside_it_and_the_rest_in_a_whole_flow_group(self):
        result = self.flow('n_wf_001')
        self.assertEqual(result['flow']['kind'], 'lane')
        self.assertEqual([s['label'] for s in result['steps']], ['Receive', 'Check', 'File'])
        self.assertEqual(result['steps'][1]['actor'], 'clerk')
        groups = [(g['at'], g['count'], g['deeper'], [b['key'] for b in g['boxes']]) for g in result['groups']]
        self.assertEqual(groups, [(0, 1, 0, ['UX-010']), (1, 1, 2, ['US-010']), (None, 1, 0, ['BR-001'])],
                         'a watchPath into a step (or deeper into it) puts the Node at that step; no watchPath: the flow as a whole')
        us = result['groups'][1]['boxes'][0]
        self.assertEqual((us['below'], us['status'], us['edgeType'], us['layer'], us['sub']), (2, 'confirmed', 'depends_on', 'L2', False),
                         'the Nodes resting on US-010 are folded into its count')
        ux = result['groups'][0]['boxes'][0]
        self.assertTrue(ux['sub'] and ux['steps'], 'an L3 user flow under the lane can be entered')
        self.assertEqual(result['subflows'], [{'id': 'n_ux_010', 'key': 'UX-010', 'title': 'UX-010', 'steps': 2, 'status': 'confirmed'}])
        self.assertEqual((result['nodes'], result['total'], result['next']), (5, 3, None))

    def test_flows_before_and_after(self):
        result = self.flow('n_wf_002')
        self.assertEqual([(p['key'], p['status']) for p in result['previous']], [('WF-001', 'confirmed')])
        self.assertEqual([(p['key'], p['status']) for p in result['following']], [('WF-003', 'suggested')])
        self.assertEqual([(b['key'], b['status']) for g in result['groups'] for b in g['boxes']], [('US-020', 'suggested')])
        self.assertEqual(self.flow('n_dom_002')['previous'], [])

    def test_a_sub_flow_is_a_flow_of_its_own_under_its_lane(self):
        result = self.flow('n_ux_010')
        self.assertEqual((result['flow']['kind'], result['flow']['layer']), ('sub', 'L3'))
        self.assertEqual([p['key'] for p in result['parents']], ['WF-001'])
        self.assertEqual([s['label'] for s in result['steps']], ['Open', 'Fill'])
        self.assertEqual((result['previous'], result['following'], result['groups']), ([], [], []))
        self.add([], [edge('e_ux2', 'n_ux_010', 'n_wf_002', status='suggested')])
        self.again()
        result = self.flow('n_ux_010')
        self.assertEqual([(p['key'], p['status']) for p in result['parents']], [('WF-001', 'confirmed'), ('WF-002', 'suggested')],
                         'every lane a sub-flow is under, in flow order')
        self.assertEqual(result['parentsMore'], 0)

    def test_a_state_machine_has_transitions_between_station_indexes(self):
        result = self.flow('n_dom_002')
        self.assertEqual(result['source'], 'transitions')
        self.assertEqual(result['transitions'][1], {'from': 1, 'to': 2, 'condition': '업무 종료 승인'})
        self.assertEqual([b['key'] for g in result['groups'] for b in g['boxes']], ['PRD-003', 'UX-005', 'ARC-008'])
        self.assertEqual(result['groups'][0]['deeper'], 1, 'FEAT-012 rests on PRD-003')

    def test_only_flows_are_flows(self):
        for nid in ('n_us_010', 'n_br_001', 'n_missing_000'):
            with self.assertRaises(NotFoundError, msg=nid):
                structure_flow(self.ctx, nid)
        with self.assertRaises(ValueError):
            structure_flow(self.ctx, 'n_wf_001', 'x')

    def test_boxes_are_paged_in_station_order(self):
        self.add([node(f'n_pg_{i:03d}', f'PG-{i:03d}', 'L3', 'screen') for i in range(PAGE + 7)],
                 [edge(f'e_pg_{i:03d}', f'n_pg_{i:03d}', 'n_wf_001', watchPaths=['/content/steps/2']) for i in range(PAGE + 7)])
        self.again()
        first = self.flow('n_wf_001')
        self.assertEqual((first['total'], first['next']), (PAGE + 10, PAGE))
        self.assertEqual(sum(len(g['boxes']) for g in first['groups']), PAGE)
        self.assertEqual([g['count'] for g in first['groups']], [1, 1, PAGE + 7, 1], 'counts are whole on every page')
        second = self.flow('n_wf_001', offset=str(PAGE))
        self.assertEqual([len(g['boxes']) for g in second['groups']], [0, 0, 9, 1])
        self.assertIsNone(second['next'])


class RestsTests(StructureCase):
    """A number of a flow and the list it opens (structure_rests) are the same rows: total == the number, always."""

    def every(self, flow_id, **more):
        rows, offset = [], 0
        while offset is not None:
            page = structure_rests(self.ctx, flow_id, offset=str(offset), **more)['result']
            rows += page['rows']
            offset = page['next']
        self.assertEqual(len(rows), page['total'])
        return page['total'], rows

    def assert_numbers_are_their_lists(self, flow_id):
        result = self.flow(flow_id)
        total, rows = self.every(flow_id)
        self.assertEqual(total, result['nodes'], f'{flow_id}: nodes')
        flows = {f['id']: f for f in self.flows()['flows']}
        if flow_id in flows:
            self.assertEqual(flows[flow_id]['nodes'], total, f'{flow_id}: the flow map counts the same Nodes')
        for group in result['groups']:
            for box in group['boxes']:
                at = WHOLE if group['at'] is None else str(group['at'])
                total, under = self.every(flow_id, at=at, box=box['id'])
                self.assertEqual(total, box['below'], f'{flow_id}/{at}/{box["key"]}: below')
                self.assertNotIn(box['id'], [row['id'] for row in under])
        return rows

    def test_the_numbers_of_every_flow_are_the_totals_of_the_lists_they_open(self):
        rows = self.assert_numbers_are_their_lists('n_wf_001')
        self.assertEqual([(r['key'], r['depth'], r['fromKey'], r['status']) for r in rows],
                         [('UX-010', 1, 'WF-001', 'confirmed'), ('US-010', 1, 'WF-001', 'confirmed'), ('BR-001', 1, 'WF-001', 'confirmed'),
                          ('US-011', 2, 'US-010', 'confirmed'), ('US-012', 3, 'US-011', 'confirmed')])
        below = structure_rests(self.ctx, 'n_wf_001', at='1', box='n_us_010')['result']
        self.assertEqual([r['key'] for r in below['rows']], ['US-011', 'US-012'])
        self.assertEqual((below['flow']['key'], below['box']['key'], below['at']), ('WF-001', 'US-010', 1))
        for flow_id in ('n_wf_002', 'n_dom_002', 'n_ux_010'):
            self.assert_numbers_are_their_lists(flow_id)

    def test_numbers_and_lists_agree_where_the_reach_would_not(self):
        # A suggested Edge below a box, a Node two boxes reach and a Node of another lane: the Structure tab's rule
        # (confirmed Edges below depth 1, no other lane, each Node once) holds for the number and its list alike.
        self.add([node('n_us_030', 'US-030', 'L2', 'user_story'), node('n_us_031', 'US-031', 'L2', 'user_story')],
                 [edge('e_s30', 'n_us_030', 'n_us_010', status='suggested'),
                  edge('e_b1', 'n_br_001', 'n_us_011'), edge('e_31a', 'n_us_031', 'n_br_001'), edge('e_31b', 'n_us_031', 'n_us_012')])
        self.again()
        self.assert_numbers_are_their_lists('n_wf_001')
        self.assert_numbers_are_their_lists('n_wf_002')

    def test_paged_like_every_list(self):
        self.add([node(f'n_pg_{i:03d}', f'PG-{i:03d}', 'L3', 'screen') for i in range(PAGE + 7)],
                 [edge(f'e_pg_{i:03d}', f'n_pg_{i:03d}', 'n_us_010') for i in range(PAGE + 7)])
        self.again()
        first = structure_rests(self.ctx, 'n_wf_001', at='1', box='n_us_010')['result']
        self.assertEqual((first['total'], len(first['rows']), first['next']), (PAGE + 9, PAGE, PAGE))
        self.assert_numbers_are_their_lists('n_wf_001')

    def test_arguments_and_boxes_that_are_not_there(self):
        for more in ({'at': '1'}, {'box': 'n_us_010'}, {'at': 'x', 'box': 'n_us_010'}, {'at': str(STATIONS), 'box': 'n_us_010'},
                     {'at': '1', 'box': 'bad id!'}):
            with self.assertRaises(ValueError, msg=more):
                structure_rests(self.ctx, 'n_wf_001', **more)
        for flow_id, more in (('n_wf_001', {'at': '0', 'box': 'n_us_010'}), ('n_wf_001', {'at': WHOLE, 'box': 'n_us_011'}),
                              ('n_wf_001', {'at': '2', 'box': 'n_us_010'}), ('n_us_010', {})):
            with self.assertRaises(NotFoundError, msg=(flow_id, more)):
                structure_rests(self.ctx, flow_id, **more)
        self.assertEqual(structure_rests(self.ctx, 'n_wf_001', at=WHOLE, box='n_br_001')['result']['total'], 0)


class LayerTests(StructureCase):
    def test_layers_top_down_with_their_types_in_catalog_order(self):
        answer = structure_layers(self.ctx)
        layers = {layer['layer']: layer for layer in answer['result']['layers']}
        self.assertEqual(list(layers), ['L0', 'L1', 'L2', 'L3', 'L4', 'L5', 'L6'])
        self.assertEqual([a['area'] for a in layers['L2']['areas']], ['product_requirement', 'user_story', 'aaa_custom'],
                         'catalog types first, in its order, then the others by name')
        self.assertEqual([(a['area'], a['count']) for a in layers['L1']['areas']],
                         [('domain_rule', 1), ('business_rule', 1), ('workflow', 3), ('archive_policy', 1)])
        self.assertEqual(layers['L5'], {'layer': 'L5', 'count': 0, 'broken': 0, 'areaCount': 0, 'areas': [], 'more': 0})
        self.assertIn('inspan types', answer['gui']['cli']['types'])

    def test_the_layer_view_lists_nodes_and_carries_no_edges(self):
        self.assertEqual(set(structure_layers(self.ctx)['result']), {'layers', 'cut'}, 'relations are the flows\' to show')

    def test_a_layer_has_at_most_its_chips_and_its_page_lists_every_type(self):
        self.add([node(f'n_many_{i:03d}', f'MANY-{i:03d}', 'L5', f'kind_{i:02d}') for i in range(AREA_CHIPS + 5)])
        self.again()
        layer = structure_layers(self.ctx)['result']['layers'][5]
        self.assertEqual((len(layer['areas']), layer['more'], layer['areaCount']), (AREA_CHIPS, 5, AREA_CHIPS + 5))
        page = structure_layer(self.ctx, 'L5')['result']
        self.assertEqual((page['total'], len(page['areas']), page['next']), (AREA_CHIPS + 5, AREA_CHIPS + 5, None))
        self.assertEqual(structure_layer(self.ctx, 'L5', '10')['result']['areas'][0]['area'], 'kind_10')

    def test_a_type_is_a_list_of_its_nodes_by_key(self):
        self.add([node(f'n_pg_{i:04d}', f'PG-{i}', 'L4', 'service') for i in range(995, 995 + PAGE + 7)])
        self.again()
        first = structure_area(self.ctx, 'L4', 'service')['result']
        self.assertEqual((first['total'], len(first['rows']), first['next']), (PAGE + 7, PAGE, PAGE))
        self.assertEqual([r['key'] for r in first['rows'][4:6]], ['PG-999', 'PG-1000'], 'the digits of a key read as a number')
        second = structure_area(self.ctx, 'L4', 'service', str(PAGE))['result']
        self.assertEqual((len(second['rows']), second['next']), (7, None))
        row = structure_area(self.ctx, 'L1', 'business_rule')['result']['rows'][0]
        self.assertEqual(row['summary'], 'A written summary wins over the description.')

    def test_broken_node_records_are_counted_by_layer(self):
        (self.store / 'model' / 'nodes' / 'n_broken_01.json').write_text(json.dumps(
            {'schemaVersion': '0.0.1', 'id': 'n_broken_01', 'key': 'US-099', 'layer': 'L2', 'type': 'user_story'}), encoding='utf-8')
        self.again()
        layers = {layer['layer']: layer for layer in structure_layers(self.ctx)['result']['layers']}
        self.assertEqual((layers['L2']['broken'], layers['L2']['count']), (1, 7))
        self.assertEqual(structure_area(self.ctx, 'L2', 'user_story')['result']['total'], 5)

    def test_arguments_and_unknown_types(self):
        for layer, area in (('L9', 'user_story'), (None, 'user_story'), ('L2', None), ('L2', 'bad/area'), ('L2', ''), ('L1', 'n_wf_001x/')):
            with self.assertRaises(ValueError, msg=(layer, area)):
                structure_area(self.ctx, layer, area)
        with self.assertRaises(ValueError):
            structure_layer(self.ctx, 'L7')
        for layer, area in (('L2', 'no_such_type'), ('L1', 'user_story')):
            with self.assertRaises(NotFoundError, msg=(layer, area)):
                structure_area(self.ctx, layer, area)


class NodeTests(StructureCase):
    def test_steps_and_states_of_one_node(self):
        steps = structure_node(self.ctx, 'n_wf_001')['result']
        self.assertEqual((steps['source'], steps['flow']), ('steps', True))
        self.assertEqual(steps['steps'], [{'label': 'Receive'}, {'label': 'Check', 'actor': 'clerk'}, {'label': 'File'}])
        machine = structure_node(self.ctx, 'n_dom_002')['result']
        self.assertEqual(machine['transitions'][1], {'from': 1, 'to': 2, 'condition': '업무 종료 승인'})
        plain = structure_node(self.ctx, 'n_us_010')['result']
        self.assertEqual((plain['source'], plain['steps'], plain['flow']), ('none', [], False))
        self.assertEqual(plain['node']['summary'], 'US-010 does one thing.')
        self.assertTrue(structure_node(self.ctx, 'n_ux_010')['result']['flow'], 'a sub-flow can be entered')
        self.assertEqual(summary({'content': {'description': '첫 문장이다. 둘째 문장.'}}), '첫 문장이다.')
        with self.assertRaises(NotFoundError):
            structure_node(self.ctx, 'n_missing_000')

    def test_unknown_states_and_long_charts_are_cut_and_counted(self):
        states = [f's{i}' for i in range(STATIONS + 3)]
        transitions = [{'from': 's0', 'to': 'gone'}] + [{'from': states[i], 'to': states[i + 1], 'condition': '조건' * 200} for i in range(STATIONS + 2)]
        self.add([node('n_wf_big', 'WF-900', 'L1', 'workflow', {'description': 'big', 'states': states, 'transitions': transitions, 'rules': []})])
        self.again()
        for answer in (structure_node(self.ctx, 'n_wf_big'), structure_flow(self.ctx, 'n_wf_big')):
            result = answer['result']
            self.assertEqual((len(result['steps']), result['stepsCut']), (STATIONS, 3))
            self.assertEqual(result['transitions'][0], {'from': 0, 'to': None, 'condition': None})
            self.assertLessEqual(len(gui_api.json_body(answer)), STRUCTURE_BYTES)
        self.assertEqual(structure_flow(self.ctx, 'n_wf_big')['result']['dropped'], 1)


class BoundTests(StructureCase):
    def test_every_answer_stays_within_the_bound_on_a_large_model(self):
        long = '긴 제목 ' * 40
        steps = [f'단계 {i} ' + '아주 긴 이름 ' * 12 for i in range(STATIONS + 5)]
        nodes = [node(f'n_lane_{i:03d}', f'LANE-{i:03d}', 'L1', 'workflow', {'description': ('아주 긴 설명이다 ' * 30) + '.', 'steps': steps},
                      title=long[:200]) for i in range(80)]
        nodes += [node(f'n_big_{i:04d}', f'BIG-{i:04d}', 'L3', 'screen', title=long[:200]) for i in range(400)]
        nodes += [node(f'n_typ_{i:03d}', f'TYP-{i:03d}', 'L4', 'type_' + 'x' * 60 + f'_{i:03d}') for i in range(30)]
        edges = [edge(f'e_bl_{i:04d}', f'n_big_{i:04d}', 'n_lane_001', watchPaths=[f'/content/steps/{i % (STATIONS + 5)}']) for i in range(400)]
        edges += [edge(f'e_bb_{i:04d}', f'n_big_{i:04d}', f'n_big_{i - 1:04d}') for i in range(1, 400)]
        edges += [edge(f'e_nx_{i:03d}', f'n_lane_{i:03d}', f'n_lane_{i - 1:03d}') for i in range(1, 80)]
        self.add(nodes, edges)
        self.again()
        answers = [structure_flows(self.ctx), structure_flows(self.ctx, '50'), structure_flow(self.ctx, 'n_lane_001'),
                   structure_flow(self.ctx, 'n_lane_001', '350'), structure_unassigned(self.ctx), structure_layers(self.ctx),
                   structure_layer(self.ctx, 'L4'), structure_area(self.ctx, 'L3', 'screen'), structure_node(self.ctx, 'n_lane_001')]
        for answer in answers:
            self.assertLessEqual(len(gui_api.json_body(answer)), STRUCTURE_BYTES)
        flows = answers[0]['result']
        self.assertEqual(flows['total'], 85)
        self.assertEqual(flows['next'], len(flows['flows']), 'the next page starts after the last flow sent')
        self.assertIsNotNone(flows['cut'])
        chart = answers[2]['result']
        self.assertIsNotNone(chart['cut'], 'texts or boxes were shortened to fit')
        self.assertEqual((chart['total'], chart['nodes']), (400, 400))
        self.assertLessEqual(sum(len(g['boxes']) for g in chart['groups']), PAGE)
        self.assertEqual(chart['next'], sum(len(g['boxes']) for g in chart['groups']))
        self.assertLessEqual(len(answers[3]['result']['following']), STUBS)
        self.assertTrue(answers[2]['gui']['cached'], 'the flow table of a snapshot is built once')

    def test_the_index_is_built_once_per_snapshot(self):
        self.assertFalse(structure_layers(self.ctx)['gui']['cached'])
        self.assertTrue(structure_flows(self.ctx)['gui']['cached'])
        self.add([node('n_new_001', 'NEW-001', 'L2', 'user_story')])
        self.assertFalse(structure_flows(self.ctx)['gui']['cached'])
        self.assertEqual(structure_flows(self.ctx)['result']['unassigned'], 4)


class RouteTests(ServerCase):
    def test_the_routes_answer_and_map_errors(self):
        self.assertEqual(self.json('/api/structure')['result']['flows'][0]['id'], 'n_dom_002')
        self.assertEqual(self.json('/api/structure/flow/n_dom_002')['result']['flow']['kind'], 'lane')
        self.assertEqual(self.json('/api/structure/flow/n_dom_002/rests')['result']['total'],
                         self.json('/api/structure/flow/n_dom_002')['result']['nodes'])
        self.assertEqual(self.json('/api/structure/flow/n_dom_002/rests?at=0', 400)['error']['code'], 'INVALID_INPUT')
        self.assertEqual(self.json('/api/structure/unassigned')['result']['total'], 0)
        self.assertEqual(len(self.json('/api/structure/layers')['result']['layers']), 7)
        self.assertEqual(self.json('/api/structure/layer/L2')['result']['layer'], 'L2')
        self.assertEqual(self.json('/api/structure/area?layer=L1&area=domain_rule')['result']['total'], 1)
        self.assertEqual(self.json('/api/structure/node/n_dom_002')['result']['source'], 'transitions')
        self.assertEqual(self.json('/api/structure/layer/L9', 400)['error']['code'], 'INVALID_INPUT')
        self.assertEqual(self.json('/api/structure?offset=x', 400)['error']['code'], 'INVALID_INPUT')
        self.assertEqual(self.json('/api/structure/area?layer=L2&area=nothing_here', 404)['error']['code'], 'NOT_FOUND')
        self.assertEqual(self.json('/api/structure/flow/n_prd_003', 404)['error']['code'], 'NOT_FOUND')
        self.assertEqual(self.json('/api/structure/node/n_missing_000', 404)['error']['code'], 'NOT_FOUND')
        self.assertIn('structure.mjs', STATIC)


if __name__ == '__main__':
    unittest.main()
