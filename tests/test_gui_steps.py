"""GUI steps tab (GET /api/steps): L1 lanes read from content, links and files at a step only by pointer."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import shlex
import unittest
from unittest import mock

from project_support import minimal_project
from inspan.gui import steps as gui_steps
from inspan.core.query import ModelQuery
from inspan.gui.api import GuiContext
from inspan.gui.steps import anchor, anchors, extract, station, steps_flows, steps_payload, FlowError
from inspan.core.model_store import read_snapshot


def node(nid, key, type, content, layer='L1', title=None):
    return {'schemaVersion': '0.0.1', 'id': nid, 'key': key, 'layer': layer, 'type': type, 'title': title or key,
            'revision': 1, 'lifecycle': 'draft', 'content': content}


def edge(eid, source, target, type='depends_on', status='confirmed', watch=None):
    value = {'schemaVersion': '0.0.1', 'id': eid, 'revision': 1, 'from': source, 'to': target, 'type': type,
             'status': status, 'origin': 'human', 'reason': 'fixture'}
    if watch:
        value['watchPaths'] = watch
    return value


def artifact(aid, path, *bindings):
    return {'schemaVersion': '0.0.1', 'id': aid, 'path': path, 'revision': 1,
            'bindings': [{'nodeId': nid, 'relation': 'implements', 'status': status, 'reason': 'fixture',
                          **({'nodePath': at} if at else {})} for nid, status, at in bindings]}


NODES = [
    node('n_wf_text', 'WF-001', 'workflow', {'description': 'Text steps', 'steps': ['Take the request', 'Review / refuse']}),
    node('n_wf_obj', 'WF-002', 'workflow', {'steps': [
        {'step': '1. Open', 'person': 'detective', 'system': 'case row', 'note': 'draft'},
        {'name': 'Assign', 'actor': 'lead', 'result': 'team set', 'title': 'ignored second label'},
        {'what': 'Report', 'step': 7}]}),
    node('n_wf_items', 'WF-003', 'workflow', {'steps': {'items': ['Collect', {'title': 'Check'}], 'sourceStatus': 'partial'}}),
    node('n_wf_list', 'WF-004', 'workflow', {'flows': ['Intake', 'Match']}),
    node('n_wf_none', 'WF-005', 'archive_policy', {'description': 'Keep for a year', 'rules': ['a', 'b']}),
    node('n_wf_bad', 'WF-006', 'workflow', {'steps': 'not a list'}),
    node('n_wf_item', 'WF-007', 'workflow', {'steps': ['ok', 3]}),
    node('n_role', 'DOM-090', 'role', {'description': 'A role'}),
    node('n_ux_child', 'UX-090', 'user_flow', {'steps': [{'step': 'Tap', 'person': 'agent'}, 'Confirm']}, layer='L3'),
    node('n_arc_hop', 'ARC-090', 'data_model', {'description': 'Store'}, layer='L4'),
]
EDGES = [
    edge('e_next', 'n_wf_obj', 'n_wf_text'),                                   # WF-002 comes after WF-001
    edge('e_next_s', 'n_wf_items', 'n_wf_obj', status='suggested'),            # WF-003 after WF-002, suggested
    edge('e_child', 'n_ux_child', 'n_wf_obj', 'implements', watch=['/content/steps/1/actor']),
    edge('e_whole', 'n_arc_hop', 'n_wf_obj', watch=['/content/steps']),        # the whole list: flow level
    edge('e_rejected', 'n_arc_hop', 'n_wf_text', status='rejected'),
    edge('e_transition', 'n_arc_hop', 'n_dom_002', 'constrained_by', watch=['/content/transitions/1']),
    edge('e_missing', 'n_wf_text', 'n_gone_000', 'related_to'),
]
ARTIFACTS = [
    artifact('a_step', 'src/assign.py', ('n_wf_obj', 'confirmed', '/content/steps/2'), ('n_wf_obj', 'suggested', None)),
    artifact('a_hop', 'src/store.py', ('n_arc_hop', 'confirmed', None), ('n_ux_child', 'confirmed', None)),
    artifact('a_unsure', 'src/maybe.py', ('n_ux_child', 'suggested', None)),
]


class StepsCase(unittest.TestCase):
    def setUp(self):
        self.store = minimal_project(self)
        for folder, items in (('nodes', NODES), ('edges', EDGES), ('artifacts', ARTIFACTS)):
            (self.store / 'model' / folder).mkdir(exist_ok=True)
            for item in items:
                self.write(f'model/{folder}/{item["id"]}.json', item)

    def write(self, path, value):
        (self.store / path).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def flows(self):
        result = steps_flows(ModelQuery(self.store))
        return result, {f['key']: f for f in result['flows']}


class ExtractTests(unittest.TestCase):
    def test_step_shapes(self):
        self.assertEqual(station('Review / refuse', '/content/steps/1'), {'path': '/content/steps/1', 'label': 'Review / refuse'})
        self.assertEqual(station({'step': 7, 'what': 'Report'}, '/x'), {'path': '/x', 'label': 'Report', 'extra': {'step': 7}})
        self.assertEqual(station({'person': 'p'}, '/x'), {'path': '/x', 'label': None, 'actor': 'p'})
        with self.assertRaises(FlowError) as raised:
            station(None, '/content/steps/0')
        self.assertEqual(raised.exception.code, 'STEP_ITEM')
        self.assertEqual(extract({'steps': [], 'flows': ['a']})['source'], 'list', 'an empty steps list falls through')
        self.assertEqual(extract({'states': ['a'], 'transitions': [{'from': 'a', 'to': 'b'}]})['transitions'][0]['condition'], None)
        self.assertEqual(extract({'states': 'a', 'transitions': []}), {'source': 'none', 'steps': [], 'rules': 0})
        with self.assertRaises(FlowError):
            extract(['not', 'an', 'object'])

    def test_anchor_needs_a_pointer_at_or_into_one_step(self):
        flow = extract({'steps': ['a', 'b']})
        self.assertEqual(anchor(flow, ['/content/steps/1/actor']), '/content/steps/1')
        self.assertEqual(anchor(flow, ['/content/steps/10']), None, '/content/steps/1 is not a prefix of /content/steps/10')
        self.assertIsNone(anchor(flow, ['/content/steps', '/content/description']))
        self.assertEqual(anchors(flow, ['/content/steps/1', '/content/x', '/content/steps/0/actor', '/content/steps/1/actor']),
                         ['/content/steps/1', '/content/steps/0'], 'every step named, once, in pointer order')
        self.assertEqual(anchors(flow, None), [])


class StepsFlowTests(StepsCase):
    def test_each_step_shape_becomes_stations(self):
        result, flows = self.flows()
        text, objects, items = flows['WF-001'], flows['WF-002'], flows['WF-003']
        self.assertEqual((text['source'], [s['label'] for s in text['steps']]), ('steps', ['Take the request', 'Review / refuse']))
        self.assertEqual(text['description'], 'Text steps')
        self.assertEqual(objects['steps'][0], {'path': '/content/steps/0', 'label': '1. Open', 'actor': 'detective',
                                               'system': 'case row', 'extra': {'note': 'draft'}})
        self.assertEqual(objects['steps'][1], {'path': '/content/steps/1', 'label': 'Assign', 'actor': 'lead', 'result': 'team set',
                                               'extra': {'title': 'ignored second label'}})
        self.assertEqual(objects['steps'][2]['label'], 'Report')
        self.assertEqual([s['path'] for s in items['steps']], ['/content/steps/items/0', '/content/steps/items/1'])
        self.assertEqual(items['steps'][1]['label'], 'Check')
        self.assertEqual((flows['WF-004']['source'], flows['WF-004']['listKey']), ('list', 'flows'))
        self.assertEqual((flows['WF-005']['source'], flows['WF-005']['rules']), ('none', 2))
        self.assertEqual([c['key'] for c in result['chips']], ['DOM-090'])
        self.assertNotIn('UX-090', flows, 'only L1 workflow, domain_rule and archive_policy are lanes')

    def test_state_machine(self):
        _, flows = self.flows()
        rule = flows['DOM-002']
        self.assertEqual(rule['source'], 'transitions')
        self.assertEqual(rule['states'], ['received', 'in_progress', 'completed'])
        self.assertEqual([s['path'] for s in rule['steps']], ['/content/states/0', '/content/states/1', '/content/states/2'])
        self.assertEqual(rule['transitions'][1], {'from': 'in_progress', 'to': 'completed', 'condition': '업무 종료 승인',
                                                  'path': '/content/transitions/1'})
        at = {l['edgeId']: l['at'] for l in rule['links']}
        self.assertEqual(at['e_transition'], '/content/states/1', 'a transition pointer sits at its from state')
        self.assertIsNone(at['e_001'], 'watchPaths on the whole states list stay flow level')

    def test_next_children_links_and_files(self):
        result, flows = self.flows()
        self.assertEqual(flows['WF-001']['next'], [{'nodeId': 'n_wf_obj', 'edgeId': 'e_next', 'status': 'confirmed'}])
        self.assertEqual(flows['WF-002']['next'], [{'nodeId': 'n_wf_items', 'edgeId': 'e_next_s', 'status': 'suggested'}])
        self.assertEqual(flows['WF-001']['links'], [], 'next lanes and rejected Edges are not links')
        lane = flows['WF-002']
        child, = lane['children']
        self.assertEqual((child['key'], child['edgeType'], child['source']), ('UX-090', 'implements', 'steps'))
        self.assertEqual([s['label'] for s in child['steps']], ['Tap', 'Confirm'])
        links = {l['edgeId']: l for l in lane['links']}
        self.assertEqual(links['e_child']['at'], '/content/steps/1')
        self.assertIsNone(links['e_whole']['at'])
        self.assertEqual([l['edgeId'] for l in lane['links']], ['e_child', 'e_whole'], 'step links first, in step order')
        files = {f['path']: f for f in lane['files']}
        self.assertEqual(set(files), {'src/assign.py', 'src/store.py'}, 'suggested bindings are left out')
        self.assertEqual((files['src/assign.py']['direct'], files['src/assign.py']['at']), (True, '/content/steps/2'))
        self.assertEqual((files['src/store.py']['direct'], sorted(files['src/store.py']['via'])), (False, ['n_arc_hop', 'n_ux_child']))
        self.assertIsNone(files['src/store.py']['at'], 'a file one step down is flow level')
        self.assertEqual(result['brokenLinks'], 1, 'the Edge to a missing Node')

    def test_dependents_by_depth_with_summary_and_files(self):
        hop = dict(NODES[-1], summary='Keeps the cases')
        self.write('model/nodes/n_arc_hop.json', hop)
        self.write('model/nodes/n_fea.json', node('n_fea', 'FEA-001', 'feature_spec', {'description': 'x'}, layer='L6'))
        self.write('model/nodes/n_fea_s.json', node('n_fea_s', 'FEA-002', 'feature_spec', {'description': 'x'}, layer='L6'))
        self.write('model/nodes/n_fea_deep.json', node('n_fea_deep', 'FEA-003', 'feature_spec', {'description': 'x'}, layer='L6'))
        self.write('model/edges/e_dep2.json', edge('e_dep2', 'n_fea', 'n_arc_hop'))
        self.write('model/edges/e_dep2_s.json', edge('e_dep2_s', 'n_fea_s', 'n_ux_child', status='suggested'))
        self.write('model/edges/e_dep3.json', edge('e_dep3', 'n_fea_deep', 'n_fea', 'verifies'))
        self.write('model/edges/e_dep3_dup.json', edge('e_dep3_dup', 'n_fea_deep', 'n_arc_hop'))
        self.write('model/edges/e_hop_lane.json', edge('e_hop_lane', 'n_wf_items', 'n_arc_hop'))
        self.write('model/edges/e_hop_twice.json', edge('e_hop_twice', 'n_arc_hop', 'n_wf_obj', 'constrained_by', status='suggested'))
        result, flows = self.flows()
        rows = {r['nodeId']: r for r in flows['WF-002']['dependents']}
        self.assertEqual([(r['nodeId'], r['depth']) for r in flows['WF-002']['dependents']],
                         [('n_ux_child', 1), ('n_arc_hop', 1), ('n_fea', 2), ('n_fea_deep', 2)])
        self.assertEqual(sorted(rows['n_arc_hop']['edges']), ['e_hop_twice', 'e_whole'], 'one row per Node, every link Edge kept')
        self.assertEqual((rows['n_arc_hop']['edgeId'], rows['n_arc_hop']['status']), ('e_whole', 'confirmed'))
        self.assertEqual((rows['n_fea']['from'], rows['n_fea']['fromKey'], rows['n_fea']['edgeType']), ('n_arc_hop', 'ARC-090', 'depends_on'))
        self.assertEqual(rows['n_fea_deep']['from'], 'n_arc_hop', 'the nearest depth wins over the longer path')
        self.assertNotIn('n_fea_s', rows, 'deeper rows follow confirmed Edges only')
        self.assertNotIn('n_wf_items', rows, 'a lane is never walked into')
        self.assertEqual(flows['WF-002']['dependentsCut'], 0)
        self.assertEqual(result['nodes']['n_arc_hop']['summary'], 'Keeps the cases')
        self.assertEqual(result['nodes']['n_arc_hop']['files'], [{'path': 'src/store.py', 'relation': 'implements'}])
        self.assertEqual(result['nodes']['n_ux_child']['files'], [{'path': 'src/store.py', 'relation': 'implements'}],
                         'suggested bindings are left out')
        self.assertIsNone(result['nodes']['n_fea']['summary'])
        self.assertEqual(flows['WF-001']['dependents'], [])

    def test_a_child_carries_its_own_links_files_and_dependents(self):
        self.write('model/nodes/n_fea.json', node('n_fea', 'FEA-001', 'feature_spec', {'description': 'x'}, layer='L6'))
        self.write('model/nodes/n_fea_deep.json', node('n_fea_deep', 'FEA-003', 'feature_spec', {'description': 'x'}, layer='L6'))
        self.write('model/nodes/n_ux_child.json', dict(NODES[-2], content=dict(NODES[-2]['content'], description='Tap flow')))
        self.write('model/edges/e_ux_at.json', edge('e_ux_at', 'n_fea', 'n_ux_child', watch=['/content/steps/0/person']))
        self.write('model/edges/e_ux_deep.json', edge('e_ux_deep', 'n_fea_deep', 'n_fea', 'verifies'))
        self.write('model/edges/e_ux_lane.json', edge('e_ux_lane', 'n_wf_text', 'n_ux_child'))
        result, flows = self.flows()
        kid, = flows['WF-002']['children']
        self.assertEqual(kid['description'], 'Tap flow')
        self.assertEqual([(l['edgeId'], l['at']) for l in kid['links']], [('e_ux_at', '/content/steps/0')], 'lanes are not links')
        self.assertEqual([(r['nodeId'], r['depth'], r['from']) for r in kid['dependents']],
                         [('n_fea', 1, 'n_ux_child'), ('n_fea_deep', 2, 'n_fea')])
        self.assertEqual([(f['path'], f['direct']) for f in kid['files']], [('src/store.py', True)])
        self.assertIn('n_fea_deep', result['nodes'], 'child rows get Node info too')

    def test_a_node_linked_at_two_steps_carries_both(self):
        self.write('model/edges/e_at0.json', edge('e_at0', 'n_arc_hop', 'n_wf_obj', watch=['/content/steps/0']))
        self.write('model/edges/e_at2.json', edge('e_at2', 'n_arc_hop', 'n_wf_obj', 'constrained_by', watch=['/content/steps/2/actor']))
        _, flows = self.flows()
        row, = [r for r in flows['WF-002']['dependents'] if r['nodeId'] == 'n_arc_hop']
        self.assertEqual(sorted(row['ats']), ['/content/steps/0', '/content/steps/2'], 'a flow-level link adds no step')

    def closure(self, flow_id, path, lanes):
        """The Nodes resting on one step, straight from the Edge files: no gui_steps code."""
        edges = [json.loads(f.read_text(encoding='utf-8')) for f in sorted((self.store / 'model' / 'edges').glob('*.json'))]
        nodes = {f.stem for f in (self.store / 'model' / 'nodes').glob('*.json')}
        flow = [e for e in edges if e['type'] != 'related_to' and e['from'] in nodes and e['to'] in nodes and e['from'] != e['to']]
        roots = {}
        for e in flow:
            points = any(w == path or w.startswith(path + '/') for w in e.get('watchPaths', ()))
            if e['to'] == flow_id and points and e['status'] in ('confirmed', 'suggested') and roots.get(e['from']) != 'confirmed':
                roots[e['from']] = e['status']
        found, front = set(roots), [n for n, status in roots.items() if status == 'confirmed' and n not in lanes]
        while front:
            reached = {e['from'] for e in flow if e['to'] in front and e['status'] == 'confirmed'} - found - lanes - {flow_id}
            found |= reached
            front = list(reached)
        return found

    def test_each_step_lists_every_node_resting_on_it(self):
        # WF-002: UX-090 at step 2 (e_child), UX-091 at step 3; FEA-001 rests on both and FEA-003 on FEA-001.
        # The lane-wide walk reaches FEA-001 through UX-090 first, and ARC-090 is a flow-level link itself.
        for nid, key, layer in (('n_ux_two', 'UX-091', 'L3'), ('n_fea', 'FEA-001', 'L6'), ('n_fea_deep', 'FEA-003', 'L6'),
                                ('n_fea_s', 'FEA-002', 'L6'), ('n_fea_under_s', 'FEA-004', 'L6'), ('n_mix', 'ARC-091', 'L4'),
                                ('n_under_mix', 'FEA-005', 'L6'), ('n_twice', 'ARC-092', 'L4')):
            self.write(f'model/nodes/{nid}.json', node(nid, key, 'feature_spec', {'description': 'x'}, layer=layer))
        for item in (
                edge('e_two', 'n_ux_two', 'n_wf_obj', 'implements', watch=['/content/steps/2']),
                edge('e_fea_one', 'n_fea', 'n_ux_child'), edge('e_fea_two', 'n_fea', 'n_ux_two'),
                edge('e_deep', 'n_fea_deep', 'n_fea', 'verifies'),
                edge('e_hop_two', 'n_arc_hop', 'n_ux_two', 'constrained_by'),          # a flow-level link that rests on step 3 too
                edge('e_sug', 'n_fea_s', 'n_wf_obj', status='suggested', watch=['/content/steps/0']),
                edge('e_under_s', 'n_fea_under_s', 'n_fea_s'),                       # under a suggested link: not followed
                edge('e_mix_flow', 'n_mix', 'n_wf_obj'),
                edge('e_mix_step', 'n_mix', 'n_wf_obj', 'constrained_by', status='suggested', watch=['/content/steps/0/person']),
                edge('e_under_mix', 'n_under_mix', 'n_mix'),
                edge('e_twice', 'n_twice', 'n_wf_obj', watch=['/content/steps/0/person', '/content/steps/2']),
                edge('e_lane_on_two', 'n_wf_items', 'n_ux_two'),                      # another lane: never entered
                edge('e_lane_self', 'n_wf_obj', 'n_fea_deep', 'verifies')):          # the lane itself: never a row
            self.write(f'model/edges/{item["id"]}.json', item)
        result, flows = self.flows()
        lane = flows['WF-002']
        lanes = {f['nodeId'] for f in result['flows']}
        steps = lane['stepDependents']
        ids = {path: [r['nodeId'] for r in found['rows']] for path, found in steps.items()}
        self.assertEqual(ids, {
            '/content/steps/0': ['n_mix', 'n_twice', 'n_fea_s'],
            '/content/steps/1': ['n_ux_child', 'n_fea', 'n_fea_deep'],
            '/content/steps/2': ['n_ux_two', 'n_twice', 'n_arc_hop', 'n_fea', 'n_fea_deep']})
        for step in lane['steps']:
            self.assertEqual(set(ids[step['path']]), self.closure('n_wf_obj', step['path'], lanes), step['path'])
        # The lane-wide list names FEA-001 once, under the Node that reached it first; a step's list does not depend on that.
        whole = {r['nodeId']: r for r in lane['dependents']}
        self.assertEqual((whole['n_fea']['from'], whole['n_arc_hop']['depth']), ('n_ux_child', 1))
        at3 = {r['nodeId']: r for r in steps['/content/steps/2']['rows']}
        self.assertEqual((at3['n_fea']['depth'], at3['n_fea']['from'], at3['n_fea']['fromKey']), (2, 'n_ux_two', 'UX-091'))
        self.assertEqual((at3['n_arc_hop']['depth'], at3['n_arc_hop']['from'], at3['n_arc_hop']['edgeId']), (2, 'n_ux_two', 'e_hop_two'))
        self.assertEqual((at3['n_fea_deep']['depth'], at3['n_fea_deep']['from']), (3, 'n_fea'))
        self.assertEqual((at3['n_ux_two']['depth'], at3['n_ux_two']['from'], at3['n_ux_two']['at']), (1, 'n_wf_obj', '/content/steps/2'))
        # At a step a row carries the link that points there: ARC-091 is confirmed for the flow, suggested at step 1.
        at1 = {r['nodeId']: r for r in steps['/content/steps/0']['rows']}
        self.assertEqual((whole['n_mix']['status'], whole['n_under_mix']['depth']), ('confirmed', 2))
        self.assertEqual((at1['n_mix']['status'], at1['n_mix']['edgeId'], at1['n_mix']['edges']), ('suggested', 'e_mix_step', ['e_mix_step']))
        self.assertNotIn('n_under_mix', at1, 'only confirmed links of the step are followed')
        self.assertNotIn('n_fea_under_s', at1)
        # An Edge that watches two steps rests on both.
        link, = [l for l in lane['links'] if l['edgeId'] == 'e_twice']
        self.assertEqual((link['at'], link['ats']), ('/content/steps/0', ['/content/steps/0', '/content/steps/2']))
        self.assertEqual(whole['n_twice']['ats'], ['/content/steps/0', '/content/steps/2'])
        self.assertEqual(steps['/content/steps/1']['layers'], [{'layer': 'L3', 'n': 1}, {'layer': 'L6', 'n': 2}])
        self.assertEqual(steps['/content/steps/1']['cut'], 0)
        self.assertTrue(set(sum(ids.values(), [])) <= set(result['nodes']), 'every step row has its Node info')
        self.assertEqual(flows['WF-001']['stepDependents'], {}, 'a step without a link pointing at it has no entry')

    def test_past_the_cap_the_cut_and_the_layer_counts_cover_every_row(self):
        for i in range(5):
            self.write(f'model/nodes/n_many_{i}.json', node(f'n_many_{i}', f'FEA-10{i}', 'feature_spec', {'description': 'x'},
                                                             layer='L6' if i else 'L5'))
            self.write(f'model/edges/e_many_{i}.json', edge(f'e_many_{i}', f'n_many_{i}', 'n_wf_obj', watch=['/content/steps/0']))
        with mock.patch.object(gui_steps, 'MAX_DEPENDENTS', 3):
            result, flows = self.flows()
        lane = flows['WF-002']
        self.assertEqual((len(lane['dependents']), lane['dependentsCut']), (3, 4), '5 + UX-090 + ARC-090')
        self.assertEqual(lane['dependentsLayers'], [{'layer': 'L3', 'n': 1}, {'layer': 'L4', 'n': 1}, {'layer': 'L5', 'n': 1},
                                                    {'layer': 'L6', 'n': 4}])
        at1 = lane['stepDependents']['/content/steps/0']
        self.assertEqual((len(at1['rows']), at1['cut'], at1['layers']), (3, 2, [{'layer': 'L5', 'n': 1}, {'layer': 'L6', 'n': 4}]))
        self.assertTrue({r['nodeId'] for r in at1['rows']} <= set(result['nodes']), 'step rows past the lane cap have Node info')
        self.assertEqual(flows['WF-001']['dependentsLayers'], [])

    def test_a_child_tied_by_two_edges_is_one_child_and_the_confirmed_edge_wins(self):
        self.write('model/edges/e_a_dup.json', edge('e_a_dup', 'n_ux_child', 'n_wf_obj', 'depends_on', status='suggested'))
        _, flows = self.flows()
        child, = flows['WF-002']['children']
        self.assertEqual((child['edgeId'], child['status']), ('e_child', 'confirmed'))

    def test_a_malformed_flow_is_broken_and_the_rest_render(self):
        _, flows = self.flows()
        self.assertEqual(flows['WF-006']['broken']['code'], 'STEPS_SHAPE')
        self.assertEqual(flows['WF-007']['broken']['code'], 'STEP_ITEM')
        self.assertIn('/content/steps/1', flows['WF-007']['broken']['message'])
        self.assertEqual(flows['WF-007']['steps'], [])
        self.assertIsNone(flows['WF-001']['broken'])

    def test_a_lane_with_unreadable_steps_keeps_what_rests_on_it(self):
        # WF-006 (steps is a text): an L3 child whose own steps are unreadable, a link, a lane after it and a file.
        self.write('model/nodes/n_ux_bad.json', node('n_ux_bad', 'UX-092', 'user_flow', {'steps': {'foo': 1}, 'description': 'Bad child'}, layer='L3'))
        self.write('model/nodes/n_fea.json', node('n_fea', 'FEA-001', 'feature_spec', {'description': 'x'}, layer='L6'))
        self.write('model/nodes/n_fea_deep.json', node('n_fea_deep', 'FEA-003', 'feature_spec', {'description': 'x'}, layer='L6'))
        for item in (edge('e_bad_child', 'n_ux_bad', 'n_wf_bad', 'implements', watch=['/content/steps/0']),
                     edge('e_bad_link', 'n_arc_hop', 'n_wf_bad'), edge('e_bad_deep', 'n_fea', 'n_arc_hop'),
                     edge('e_bad_next', 'n_wf_item', 'n_wf_bad'),
                     edge('e_kid_link', 'n_fea_deep', 'n_ux_bad', 'verifies', watch=['/content/steps/0'])):
            self.write(f'model/edges/{item["id"]}.json', item)
        self.write('model/artifacts/a_bad.json', artifact('a_bad', 'src/bad.py', ('n_wf_bad', 'confirmed', '/content/steps/0'),
                                                         ('n_ux_bad', 'confirmed', None)))
        result, flows = self.flows()
        lane = flows['WF-006']
        self.assertEqual(lane['broken'], {'code': 'STEPS_SHAPE', 'message': 'content.steps is str, neither a list nor {items: [...]}'})
        self.assertEqual((lane['source'], lane['steps'], lane['stepDependents']), ('none', [], {}))
        self.assertEqual([(l['edgeId'], l['at'], l['ats']) for l in lane['links']],
                         [('e_bad_child', None, []), ('e_bad_link', None, [])], 'no station to point at: every link is flow level')
        self.assertEqual([(r['nodeId'], r['depth'], r['from']) for r in lane['dependents']],
                         [('n_ux_bad', 1, 'n_wf_bad'), ('n_arc_hop', 1, 'n_wf_bad'), ('n_fea', 2, 'n_arc_hop'), ('n_fea_deep', 2, 'n_ux_bad')])
        self.assertEqual([(f['path'], f['direct'], f['at'], f['via']) for f in lane['files']],
                         [('src/bad.py', True, None, ['n_ux_bad']), ('src/store.py', False, None, ['n_arc_hop'])])
        self.assertEqual(lane['next'], [{'nodeId': 'n_wf_item', 'edgeId': 'e_bad_next', 'status': 'confirmed'}],
                         'the lanes after a malformed lane keep their place')
        kid, = lane['children']
        self.assertEqual((kid['key'], kid['broken']['code'], kid['description'], kid['steps']), ('UX-092', 'STEPS_SHAPE', 'Bad child', []))
        self.assertEqual([(l['edgeId'], l['at']) for l in kid['links']], [('e_kid_link', None)])
        self.assertEqual([r['nodeId'] for r in kid['dependents']], ['n_fea_deep'])
        self.assertEqual([(f['path'], f['direct']) for f in kid['files']], [('src/bad.py', True)])
        self.assertEqual((flows['WF-007']['broken']['code'], flows['WF-007']['links'], flows['WF-007']['next']), ('STEP_ITEM', [], []))
        self.assertTrue({'n_ux_bad', 'n_arc_hop', 'n_fea', 'n_fea_deep'} <= set(result['nodes']))

    def test_a_broken_record_lane_counts_the_edges_it_cannot_follow(self):
        broken = node('n_wf_broken', 'WF-008', 'workflow', {'steps': ['x']})
        broken['lifecycle'] = 'bogus'
        self.write('model/nodes/n_wf_broken.json', broken)
        for item in (edge('e_on_broken', 'n_arc_hop', 'n_wf_broken', watch=['/content/steps/0']),
                     edge('e_on_broken_s', 'n_ux_child', 'n_wf_broken', 'implements', status='suggested'),
                     edge('e_on_broken_r', 'n_ux_child', 'n_wf_broken', 'verifies', status='rejected'),
                     edge('e_on_broken_rel', 'n_role', 'n_wf_broken', 'related_to'),
                     edge('e_from_broken', 'n_wf_broken', 'n_wf_text')):
            self.write(f'model/edges/{item["id"]}.json', item)
        _, flows = self.flows()
        lane = flows['WF-008']
        self.assertEqual((lane['broken']['code'], lane['broken']['unfollowed']), ('BROKEN_RECORD', 2),
                         'live flow Edges into the record; rejected, related_to and outgoing ones do not rest on it')
        self.assertEqual((lane['links'], lane['dependents'], lane['dependentsLayers'], lane['stepDependents'], lane['children']), ([], [], [], {}, []))
        self.assertNotIn('unfollowed', flows['WF-006']['broken'], 'unreadable steps alone leave the links followed')

    def test_a_lane_that_fails_while_it_is_read_is_the_last_resort(self):
        with mock.patch.object(gui_steps, 'rests', side_effect=TypeError('odd record')):
            _, flows = self.flows()
        lane = flows['WF-002']
        self.assertEqual(lane['broken'], {'code': 'UNREADABLE', 'message': 'TypeError: odd record', 'unfollowed': 3},
                         'e_child, e_whole and the lane after it (e_next_s)')
        self.assertEqual((lane['steps'], lane['dependents'], lane['next']), ([], [], []))

    def test_broken_records_become_lanes_and_the_payload_reads_only(self):
        broken = node('n_wf_broken', 'WF-008', 'workflow', {'steps': ['x']})
        broken.pop('title')
        self.write('model/nodes/n_wf_broken.json', broken)
        (self.store / 'model/nodes/n_unreadable.json').write_text('{"layer": "L1"', encoding='utf-8')
        self.write('model/edges/e_to_broken.json', edge('e_to_broken', 'n_wf_broken', 'n_wf_text'))
        before = read_snapshot(self.store)
        payload = steps_payload(GuiContext(self.store))
        self.assertEqual(read_snapshot(self.store), before)
        flows = {f['nodeId']: f for f in payload['result']['flows']}
        lane = flows['n_wf_broken']
        self.assertEqual((lane['key'], lane['broken']['code'], lane['broken']['path']),
                         ('WF-008', 'BROKEN_RECORD', 'model/nodes/n_wf_broken.json'))
        self.assertNotIn('n_unreadable', flows, 'a record without a readable L1 lane hint has no lane')
        self.assertEqual(payload['result']['brokenLinks'], 2)
        self.assertEqual([n['edgeId'] for n in flows['n_wf_text']['next']], ['e_next'], 'the Edge from the broken Node is detached')
        self.assertIn('list --layer L1', payload['gui']['cli']['list'])
        change = shlex.split(payload['gui']['cli']['change'])
        self.assertEqual(change[1:3], ['change', 'steps.proposal.json'], 'one line checks, compiles, prepares and applies')
        self.assertEqual(change[-2], '--project')

    def test_a_broken_lane_without_a_readable_key_sorts_by_its_id(self):
        broken = node('n_wf_numkey', 'WF-010', 'workflow', {'steps': ['a']})
        broken['key'] = 10  # schema failure; the hint keeps text fields only
        self.write('model/nodes/n_wf_numkey.json', broken)
        result, _ = self.flows()
        lane = next(f for f in result['flows'] if f['nodeId'] == 'n_wf_numkey')
        self.assertEqual((lane['key'], lane['broken']['code']), ('n_wf_numkey', 'BROKEN_RECORD'))
        self.assertEqual(result['flows'][-1]['nodeId'], 'n_wf_numkey')

if __name__ == '__main__':
    unittest.main()
