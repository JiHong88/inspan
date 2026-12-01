"""Focus, read side: GET /api/focus/node/{id} and GET /api/focus/node/{id}/group.

The first answer is the target, its verdict line and its neighbour groups: at most 16,384 bytes, 20 groups
and 6 rows a group; the second gives one group whole, 50 rows a page, in the same order. Every number is
held here to a count over the record files that knows nothing of gui_focus, and every mark to the Core
function it is taken from. Nothing is written.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from collections import Counter
import hashlib
import http.client
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import quote, urlencode

from project_support import BROKEN_NODE, MINIMAL, TODOLIST, broken_project, example_copy
from test_gui_review import ARC, DOM, FEAT, PRD, UX, ReviewCase, shape
from inspan.report import design_overview
from inspan.gui import api as gui_api
from inspan.gui import find as gui_find
from inspan.gui import focus as gui_focus
from inspan.gui import lens as gui_lens
from inspan.gui import overview as gui_overview
from inspan.gui import reach as gui_reach
from inspan.gui import review as gui_review
from inspan.core.query import LAYERS, BrokenRecordError, ModelQuery, NotFoundError, bundled_schema
from inspan.core.resources import schema_directory
from inspan.gui.server import make_server
from inspan.code.implementation_check import DEFAULT_LAYERS
from inspan.core.model_store import encode_json, project_access, read_snapshot

CONTRACT = Path(__file__).resolve().parents[1] / 'src/inspan/gui/static/tests/focus-contract.json'
FOCUS_ROWS = 170  # rows a Focus screen draws at most: the page's cap (focus.mjs), shared as focusRows of source-contract.json
CODE = ('deviates', 'implements', 'verifies', 'follows', 'consumes')  # the code groups, in the order docs/gui.md lists them
NODE_ROW = {'id', 'key', 'title', 'layer', 'type', 'status'}
FILE_ROW = {'id', 'path', 'unit', 'relation', 'status', 'condition', 'nodePath'}
FOLDER_ROW = {'path', 'files', 'confirmed', 'suggested', 'rest'}


def node_record(node_id, key, layer, title, **fields):
    return {'schemaVersion': '0.0.1', 'id': node_id, 'key': key, 'layer': layer, 'type': 'note', 'title': title, 'revision': 1,
            'lifecycle': 'draft', 'content': {'description': f'About {key}'}, **fields}


def edge_record(edge_id, source, target, type='depends_on', status='confirmed'):
    return {'schemaVersion': '0.0.1', 'id': edge_id, 'revision': 1, 'from': source, 'to': target, 'type': type, 'status': status,
            'origin': 'ai', 'reason': f'{source} to {target}'}


def file_record(artifact_id, path, bindings, units=(), condition=None):
    """A registered file. A binding is (Node ID, relation, status), (Node ID, relation, status, unit ID) or
    (Node ID, relation, status, unit ID or None, nodePath): the nodePath is a JSON pointer to the part of the Node it names.

    A unit is (unit ID, name) or (unit ID, name, locator): the locator says where in the file the unit is.
    """
    document = {'schemaVersion': '0.0.1', 'id': artifact_id, 'path': path, 'revision': 1,
                'bindings': [{'nodeId': binding[0], 'relation': binding[1], 'status': binding[2], 'reason': 'fixture',
                              **({'unitId': binding[3]} if len(binding) > 3 and binding[3] else {}),
                              **({'nodePath': binding[4]} if len(binding) > 4 else {})} for binding in bindings]}
    if units:
        document['units'] = [{'id': unit[0], 'kind': 'symbol', 'name': unit[1], **({'locator': unit[2]} if len(unit) > 2 else {})}
                             for unit in units]
    if condition:
        document['condition'] = {'state': condition, 'reason': 'fixture'}
    return document


def put(store, document):
    """Write one record as a file of the store, the way the fixtures' own records are."""
    folder = store / 'model' / {'n': 'nodes', 'e': 'edges', 'a': 'artifacts'}[document['id'][0]]
    folder.mkdir(exist_ok=True)
    (folder / f'{document["id"]}.json').write_bytes(encode_json(document))
    return document['id']


def crowd(store, name, ids, title, path, neighbours, files):
    """A Node with `neighbours` Nodes in every layer on each side, and what the 16 KB test asks for beside them.

    Eight related_to Edges (four from it, four to it), three rejected Edges, and `files` registered files
    over the five code relations: every tenth is bound a second time through a unit, every 25th carries a
    `condition`. IDs have `ids` characters; `title(number)` and `path(number)` give the texts. Returns the Node's ID.
    """
    wide = lambda text: (text + '_' + '0' * 80)[:ids]  # noqa: E731
    target = put(store, node_record(wide(f'n_{name}'), f'{name.upper()}-000', 'L3', f'The {name} target'))
    number = 0
    for layer in LAYERS:
        for side in ('up', 'down'):
            for at in range(neighbours):
                number += 1
                other = put(store, node_record(wide(f'n_{name}_{side}_{layer}_{at:03d}'), f'{name.upper()}-{number:04d}', layer, title(number)))
                ends = (target, other) if side == 'up' else (other, target)
                put(store, edge_record(wide(f'e_{name}_{side}_{layer}_{at:03d}'), *ends, type=('depends_on', 'constrained_by')[at % 5 == 4],
                                       status='suggested' if at % 3 == 0 else 'confirmed'))
    for at in range(8):
        other = put(store, node_record(wide(f'n_{name}_related_{at}'), f'{name.upper()}-9{at:03d}', LAYERS[at % 7], title(9000 + at)))
        ends = (target, other) if at % 2 else (other, target)
        put(store, edge_record(wide(f'e_{name}_related_{at}'), *ends, type='related_to', status='suggested' if at % 4 else 'confirmed'))
    for at in range(3):
        put(store, edge_record(wide(f'e_{name}_rejected_{at}'), target, wide(f'n_{name}_up_L0_{at:03d}'), type='verifies', status='rejected'))
    for at in range(files):
        relation = CODE[at % 5] if at < 50 else 'implements'
        status = 'suggested' if at % 4 == 0 else 'confirmed'
        unit = f'u_{name}_{at:04d}'
        put(store, file_record(wide(f'a_{name}_{at:04d}'), path(at),
                               [(target, relation, status), *([(target, relation, 'confirmed', unit)] if at % 10 == 0 else [])],
                               units=[(unit, f'unit{at}')] if at % 10 == 0 else (), condition=('stale', 'dead')[at % 2] if at % 25 == 0 else None))
    return target


class Records:
    """The record files of a store, read as JSON and counted here: nothing of gui_focus or ModelQuery is used.

    A file that is not JSON, or lacks a field the count needs, is no record here; an Edge whose end is no Node is none either.
    """

    def __init__(self, store):
        def read(folder, *needed):
            found = []
            for path in sorted((Path(store) / 'model' / folder).glob('*.json')):
                try:
                    document = json.loads(path.read_text(encoding='utf-8'))
                except ValueError:
                    continue
                if all(name in document for name in needed):
                    found.append(document)
            return found
        self.nodes = {node['id']: node for node in read('nodes', 'id', 'layer')}
        self.edges = [edge for edge in read('edges', 'id', 'from', 'to', 'type', 'status') if edge['from'] in self.nodes and edge['to'] in self.nodes]
        self.files = read('artifacts', 'id', 'path', 'bindings')

    def groups(self, node_id, ids=False):
        """{(side, key): {total, confirmed, suggested, types}} of the Edges that are connections of `node_id`; with `ids`, their IDs."""
        found, edges = {}, {}
        for edge in self.edges:
            if node_id not in (edge['from'], edge['to']) or edge['status'] == 'rejected' or edge['from'] == edge['to']:
                continue
            if edge['type'] == 'related_to':
                place = ('up', 'related_to')
            elif edge['from'] == node_id:
                place = ('up', self.nodes[edge['to']]['layer'])  # the Node rests on `to`
            else:
                place = ('down', self.nodes[edge['from']]['layer'])  # `from` rests on the Node
            group = found.setdefault(place, {'total': 0, 'confirmed': 0, 'suggested': 0, 'types': {}})
            group['total'] += 1
            group[edge['status']] += 1
            group['types'][edge['type']] = group['types'].get(edge['type'], 0) + 1
            edges.setdefault(place, set()).add(edge['id'])
        return edges if ids else found

    def bindings(self, node_id):
        """{relation: {confirmed, suggested, paths}} of the bindings that name `node_id`."""
        found = {}
        for artifact in self.files:
            for binding in artifact['bindings']:
                if binding['nodeId'] == node_id:
                    group = found.setdefault(binding['relation'], {'confirmed': 0, 'suggested': 0, 'paths': set()})
                    group[binding['status']] += 1
                    group['paths'].add(artifact['path'])
        return found

    def conditioned(self, node_id):
        """How many implements and verifies bindings of `node_id` are of a file that carries a `condition`: bindings, not files."""
        return sum(1 for artifact in self.files if 'condition' in artifact for binding in artifact['bindings']
                   if binding['nodeId'] == node_id and binding['relation'] in ('implements', 'verifies'))

    def rejected(self, node_id):
        return sum(edge['status'] == 'rejected' and node_id in (edge['from'], edge['to']) for edge in self.edges)


def listed(result):
    """{(side, key): group} of a first answer."""
    return {(side, group['key']): group for side in ('up', 'down') for group in result[side]}


def keys(result, side):
    return [group['key'] for group in result[side]]


class FocusCase(ReviewCase):
    """A copy of tests/fixtures/minimal (PRD, UX and ARC rest on DOM; FEAT rests on PRD) to add records to."""

    def file(self, artifact_id, path, *bindings, units=(), condition=None):
        return put(self.project, file_record(artifact_id, path, bindings, units, condition))

    def focus(self, node_id):
        return gui_focus.focus_node(self.ctx, node_id)['result']

    def page(self, node_id, side, group, **arguments):
        return gui_focus.focus_group(self.ctx, node_id, side, group, **arguments)['result']

    def core(self):
        """Core's own overview of the store as it is now (design_overview.collect): the reference of the three marks."""
        with project_access(self.project, mode='read') as root:
            return design_overview.collect(root, read_snapshot(root))

    def assert_true_numbers(self, node_id, records=None):
        """The counts of every group, the verdict line and the review number of one Node equal the counts over the files."""
        records = records or Records(self.project)
        result = self.focus(node_id)
        groups, bindings = records.groups(node_id), records.bindings(node_id)
        found = listed(result)
        self.assertEqual({place: {key: group[key] for key in ('total', 'confirmed', 'suggested', 'types')}
                          for place, group in found.items() if group['kind'] == 'nodes'}, groups, node_id)
        self.assertEqual({key: {'confirmed': group['confirmed'], 'suggested': group['suggested'], 'total': group['total'], 'files': group['files']}
                          for (_, key), group in found.items() if group['kind'] == 'files'},
                         {relation: {'confirmed': count['confirmed'], 'suggested': count['suggested'],
                                     'total': count['confirmed'] + count['suggested'], 'files': len(count['paths'])}
                          for relation, count in bindings.items()}, node_id)
        self.assertEqual(result['verdict']['bindings'],
                         {relation: {status: bindings.get(relation, {}).get(status, 0) for status in ('confirmed', 'suggested')}
                          for relation in ('implements', 'verifies', 'follows', 'deviates')}, node_id)
        self.assertEqual(result['review']['suggested'], sum(group['suggested'] for group in groups.values()), node_id)
        self.assertEqual(result['verdict']['conditioned'], records.conditioned(node_id), node_id)
        self.assertEqual(result['left']['rejected'], records.rejected(node_id), node_id)
        return result


class DirectionTests(FocusCase):
    def test_up_is_what_the_node_rests_on_and_down_what_rests_on_it(self):
        prd = self.focus(PRD)
        self.assertEqual((keys(prd, 'up'), keys(prd, 'down')), (['L1'], ['L6']))
        self.assertEqual([row['id'] for row in prd['up'][0]['rows']], [DOM], 'PRD -> DOM: PRD rests on DOM')
        self.assertEqual([row['id'] for row in prd['down'][0]['rows']], [FEAT], 'FEAT -> PRD: FEAT rests on PRD')
        self.assertEqual(set(prd['up'][0]['rows'][0]), NODE_ROW, 'a row of the first answer has no Edge id')
        dom = self.focus(DOM)
        self.assertEqual((dom['up'], keys(dom, 'down')), ([], ['L2', 'L3', 'L4']))
        self.assertEqual(dom['down'][2]['types'], {'constrained_by': 1})
        # The rule is Core's: a change of a Node reaches what rests on it (ModelQuery.impact follows `to` back to `from`).
        query = ModelQuery(self.project)
        for node_id in query.nodes:
            result = self.focus(node_id)
            reached = {item['nodeId'] for item in query.impact(node_id)}
            for group in result['down']:
                self.assertLessEqual({row['id'] for row in group['rows']}, reached, f'a change of {node_id} reaches its side down')
            for group in result['up']:
                for row in group['rows']:
                    self.assertIn(node_id, {item['nodeId'] for item in query.impact(row['id'])}, f'a change of {row["id"]} reaches {node_id}')

    def test_groups_are_the_layers_of_the_neighbours_in_order_then_related_to_and_the_code_relations(self):
        hub = self.node('n_hub', 'L3')
        for at, layer in enumerate(('L5', 'L0', 'L2')):
            self.edge(f'e_up_{at}', hub, self.node(f'n_up_{at}', layer))
        for at, layer in enumerate(('L6', 'L1', 'L3')):
            self.edge(f'e_down_{at}', self.node(f'n_down_{at}', layer), hub)
        self.edge('e_related', self.node('n_related', 'L4'), hub, type='related_to')
        for at, relation in enumerate(('consumes', 'follows', 'verifies', 'implements', 'deviates')):
            self.file(f'a_code_{at}', f'src/{relation}.py', (hub, relation, 'confirmed'))
        result = self.focus(hub)
        self.assertEqual(keys(result, 'up'), ['L0', 'L2', 'L5', 'related_to'])
        self.assertEqual(keys(result, 'down'), ['L1', 'L3', 'L6', *CODE])
        self.assertEqual([group['kind'] for group in result['down']], ['nodes'] * 3 + ['files'] * 5)
        self.assertEqual(gui_focus.GROUPS, {'up': (*LAYERS, 'related_to'), 'down': (*LAYERS, *CODE)})
        self.assertEqual(sum(map(len, gui_focus.GROUPS.values())), 20, 'an answer cannot have more than 20 groups')

    def test_every_related_to_edge_is_in_the_one_group_on_side_up_whichever_end_the_node_is(self):
        self.edge('e_outward', UX, self.node('n_far', 'L5'), type='related_to', status='confirmed')
        self.edge('e_inward', self.node('n_near', 'L0'), UX, type='related_to')
        result = self.focus(UX)
        self.assertEqual((keys(result, 'up'), keys(result, 'down')), (['L1', 'related_to'], []))
        related = result['up'][1]
        self.assertEqual([(row['id'], row['layer'], row['type'], row['status']) for row in related['rows']],
                         [('n_far', 'L5', 'related_to', 'confirmed'), ('n_near', 'L0', 'related_to', 'suggested')])
        self.assertEqual((related['total'], related['types'], related['line'], related['review']), (2, {'related_to': 2}, 'solid', 1))
        self.assertEqual(keys(self.focus('n_far'), 'up'), ['related_to'], 'the other end has it in the same group')
        self.assertEqual(self.focus('n_far')['down'], [])
        self.assertEqual([row['edgeId'] for row in self.page(UX, 'up', 'related_to')['rows']], ['e_outward', 'e_inward'])

    def test_what_is_not_a_connection_is_in_no_group_and_left_counts_it(self):
        self.edge('e_rejected', UX, PRD, status='rejected')
        self.edge('e_rejected_in', ARC, UX, type='related_to', status='rejected')
        self.edge('e_self', UX, UX, status='confirmed')
        self.edge('e_self_rejected', UX, UX, type='related_to', status='rejected')
        self.edge('e_detached', UX, 'n_nobody_here')
        (self.project / 'model/edges/e_broken.json').write_text('{"id": "e_broken", "from": "' + UX + '", "to": "' + PRD + '"}', encoding='utf-8')
        (self.project / 'model/artifacts').mkdir()
        (self.project / 'model/artifacts/a_broken.json').write_text('{"id": "a_broken", "path": "src/gone.py"', encoding='utf-8')
        self.file('a_fine', 'src/fine.py', (UX, 'implements', 'confirmed'))
        result = self.assert_true_numbers(UX)
        self.assertEqual((keys(result, 'up'), keys(result, 'down')), (['L1'], ['implements']))
        self.assertEqual(result['left'], {'rejected': 3, 'selfEdges': 1, 'detached': 1, 'brokenEdges': 1, 'unreadableFiles': 1})
        self.assertEqual(result['review'], {'address': f'#review/node/{UX}', 'suggested': 0})
        self.assertEqual(self.page(UX, 'up', 'L2')['total'], 0, 'the rejected Edge to PRD is no row of the group route either')
        # The other end of a rejected Edge counts it too; a Node that none touches counts none.
        self.assertEqual(self.focus(PRD)['left'], {'rejected': 1, 'selfEdges': 0, 'detached': 0, 'brokenEdges': 1, 'unreadableFiles': 1})
        self.assertEqual(self.focus(FEAT)['left'], {'rejected': 0, 'selfEdges': 0, 'detached': 0, 'brokenEdges': 0, 'unreadableFiles': 1})

    def test_rows_are_confirmed_first_then_by_key_and_the_same_in_both_routes(self):
        hub = self.node('n_hub', 'L3')
        for name, key, status in (('row_d', 'ZED-001', 'confirmed'), ('row_c', 'ABC-010', 'suggested'), ('row_b', 'ABC-002', 'suggested'),
                                  ('row_a', 'MID-500', 'confirmed'), ('row_e', 'ABC-001', 'confirmed')):
            self.edge(f'e_{name}', self.node(f'n_{name}', 'L4', key=key), hub, status=status)
        # Three more Edges of one neighbour: among rows of one Node the Edge's type decides, then its id (not the order they were written in).
        self.edge('e_also', 'n_row_e', hub, type='verifies', status='confirmed')
        self.edge('e_third', 'n_row_e', hub, type='constrained_by', status='suggested')
        self.edge('e_twin', 'n_row_e', hub, status='confirmed')
        first = self.focus(hub)['down'][0]
        rows = [(row['key'], row['type'], row['status']) for row in first['rows']]
        self.assertEqual(rows, [('ABC-001', 'depends_on', 'confirmed'), ('ABC-001', 'depends_on', 'confirmed'), ('ABC-001', 'verifies', 'confirmed'),
                                ('MID-500', 'depends_on', 'confirmed'), ('ZED-001', 'depends_on', 'confirmed'), ('ABC-001', 'constrained_by', 'suggested')])
        self.assertEqual(list(first['types'].items()), [('constrained_by', 1), ('depends_on', 6), ('verifies', 1)], 'the types by name, not as the rows come')
        whole = self.page(hub, 'down', 'L4')
        self.assertEqual((first['total'], whole['total'], len(whole['rows'])), (8, 8, 8))
        self.assertEqual([{key: row[key] for key in NODE_ROW} for row in whole['rows'][:6]], first['rows'], 'the first six of the group route')
        self.assertEqual([row['edgeId'] for row in whole['rows']], ['e_row_e', 'e_twin', 'e_also', 'e_row_a', 'e_row_d', 'e_third', 'e_row_b', 'e_row_c'])
        self.assertEqual(set(whole['rows'][0]), NODE_ROW | {'edgeId'})

    def test_one_line_a_group_solid_when_a_row_is_confirmed_and_dotted_when_all_are_suggested(self):
        self.edge('e_one', FEAT, UX)
        self.edge('e_two', FEAT, ARC)
        self.edge('e_three', FEAT, ARC, type='constrained_by', status='confirmed')
        self.file('a_one', 'src/one.py', (FEAT, 'verifies', 'suggested'))
        self.file('a_two', 'src/two.py', (FEAT, 'implements', 'suggested'), (FEAT, 'implements', 'confirmed', 'u_two'), units=[('u_two', 'two')])
        groups = listed(self.focus(FEAT))
        self.assertEqual({place: (group['line'], group['confirmed'], group['suggested']) for place, group in groups.items()},
                         {('up', 'L2'): ('solid', 1, 0), ('up', 'L3'): ('dotted', 0, 1), ('up', 'L4'): ('solid', 1, 1),
                          ('down', 'implements'): ('solid', 1, 1), ('down', 'verifies'): ('dotted', 0, 1)})
        self.assertEqual({place: group['review'] for place, group in groups.items() if group['kind'] == 'nodes'},
                         {('up', 'L2'): 0, ('up', 'L3'): 1, ('up', 'L4'): 1}, 'the entry `Review >` is of a group with suggested Edges')
        self.assertTrue(all('review' not in group and 'types' not in group and 'rows' not in group
                            for group in groups.values() if group['kind'] == 'files'), 'a binding is not in the review queue')


class VerdictTests(FocusCase):
    def crowded(self):
        """Nodes and files of every case the three marks tell apart; the model stays valid (Core scores it)."""
        self.node('n_alone', 'L4')
        self.node('n_turned_down', 'L4')
        self.edge('e_turned_down', 'n_turned_down', DOM, status='rejected')
        self.node('n_proposed', 'L4')
        self.edge('e_proposed', 'n_proposed', DOM)
        self.node('n_both', 'L4')
        self.edge('e_both_a', 'n_both', DOM)
        self.edge('e_both_b', 'n_both', PRD, status='confirmed')
        self.node('n_coded', 'L4')
        self.edge('e_coded', 'n_coded', DOM)
        self.file('a_coded', 'src/coded.py', ('n_coded', 'follows', 'confirmed'))
        self.node('n_maybe_coded', 'L4')
        self.edge('e_maybe_coded', 'n_maybe_coded', DOM)
        self.file('a_maybe', 'src/maybe.py', ('n_maybe_coded', 'implements', 'suggested'))
        self.node('n_old', 'L4', lifecycle='deprecated')
        self.edge('e_old', 'n_old', DOM)
        self.node('n_to_old', 'L4')
        self.edge('e_to_old', 'n_to_old', 'n_old')
        self.node('n_spec', 'L6')
        self.file('a_spec', 'src/spec.py', ('n_spec', 'implements', 'confirmed'))
        self.file('a_spec_test', 'tests/test_spec.py', ('n_spec', 'verifies', 'suggested'))
        self.node('n_spec_bare', 'L6')
        self.node('n_spec_stale', 'L6')
        self.file('a_stale', 'src/stale.py', ('n_spec_stale', 'implements', 'confirmed'), condition='stale')
        self.file('a_dead_test', 'tests/test_dead.py', ('n_spec_stale', 'verifies', 'confirmed'), condition='dead')
        self.node('n_spec_live', 'L6')
        self.file('a_live', 'src/live.py', ('n_spec_live', 'implements', 'suggested'), ('n_spec_live', 'implements', 'confirmed', 'u_live'),
                  units=[('u_live', 'live')])
        self.file('a_live_test', 'tests/test_live.py', ('n_spec_live', 'verifies', 'confirmed'))

    def test_the_verdict_counts_equal_a_direct_count_of_the_bindings_by_relation_and_status(self):
        """Counted from the record files, without FocusIndex."""
        self.crowded()
        for at, (relation, status) in enumerate([(relation, status) for relation in CODE for status in ('confirmed', 'suggested')] * 2):
            self.file(f'a_many_{at}', f'src/many/{relation}/f{at}.py', (UX, relation, status),
                      *([(UX, relation, 'confirmed', f'u_many_{at}')] if at % 3 == 0 else []), units=[(f'u_many_{at}', f'part{at}')] if at % 3 == 0 else ())
        records = Records(self.project)
        for node_id in records.nodes:
            self.assert_true_numbers(node_id, records)
        verdict = self.focus(UX)['verdict']['bindings']
        self.assertEqual(verdict, {'implements': {'confirmed': 4, 'suggested': 2}, 'verifies': {'confirmed': 3, 'suggested': 2},
                                   'follows': {'confirmed': 3, 'suggested': 2}, 'deviates': {'confirmed': 3, 'suggested': 2}})
        self.assertEqual(list(verdict), ['implements', 'verifies', 'follows', 'deviates'])
        self.assertEqual(listed(self.focus(UX))[('down', 'consumes')]['total'], 6, 'consumes is a code group and not in the verdict line')

    def test_isolated_and_suggested_only_are_cores_own_rules(self):
        self.crowded()
        core = self.core()
        self.assertEqual(core['validation']['status'], 'passed')
        isolated = {node['id'] for node in core['relations']['isolated']}
        suggested_only = {finding['targetId'] for finding in core['quality']['findings'] if finding['ruleId'] == 'node.suggested_only'}
        self.assertEqual(suggested_only, {'n_proposed', 'n_maybe_coded'})
        self.assertGreaterEqual(isolated, {'n_alone', 'n_turned_down', 'n_spec', 'n_spec_bare'})
        for node_id in ModelQuery(self.project).nodes:
            verdict = self.focus(node_id)['verdict']
            self.assertEqual((verdict['isolated'], verdict['suggestedOnly']), (node_id in isolated, node_id in suggested_only), node_id)
        # A deprecated Node is not scored by Core, and an Edge to one does not connect: neither is "suggested only".
        self.assertEqual([self.focus(node_id)['verdict']['suggestedOnly'] for node_id in ('n_old', 'n_to_old')], [False, False])
        # An Edge from a Node to itself is no connection, yet Core does not call that Node unlinked (the model no longer validates).
        self.node('n_selfish', 'L4')
        self.edge('e_selfish', 'n_selfish', 'n_selfish')
        self.reread()
        core = self.core()
        self.assertEqual(core['validation']['status'], 'failed')
        self.assertNotIn('n_selfish', {node['id'] for node in core['relations']['isolated']})
        selfish = self.focus('n_selfish')
        self.assertEqual((selfish['verdict']['isolated'], selfish['up'], selfish['down'], selfish['left']['selfEdges']), (False, [], [], 1))

    def test_no_expected_code_is_cores_two_expectations_and_nothing_else(self):
        self.crowded()
        rows = {row['id']: row for row in self.core()['implementation']['nodes']}
        for node_id, row in rows.items():
            verdict = self.focus(node_id)['verdict']
            self.assertEqual(verdict['expects'], {'implements': row['implementationLayer'], 'verifies': row['layer'] == 'L6'}, node_id)
            self.assertEqual('verifies' in verdict['missing'], row['layer'] == 'L6' and not row['verifies'], node_id)
            if row['implementationLayer'] and not row['implements']:
                self.assertIn('implements', verdict['missing'], f'{node_id}: Core lists no implementing file')
            if not row['implementationLayer']:
                self.assertNotIn('implements', verdict['missing'], node_id)
        said = {node_id: (self.focus(node_id)['verdict']['missing'], self.focus(node_id)['verdict']['conditioned']) for node_id in rows}
        self.assertEqual({node_id: said[node_id] for node_id in ('n_spec', 'n_spec_bare', 'n_spec_stale', 'n_spec_live', 'n_maybe_coded', DOM, PRD)},
                         {'n_spec': ([], 0), 'n_spec_bare': (['implements', 'verifies'], 0),
                          'n_spec_stale': (['implements', 'verifies'], 2),  # a stale or dead file is not code or tests for its Node
                          'n_spec_live': ([], 0), 'n_maybe_coded': (['implements'], 0),  # a suggested implements is not yet code
                          DOM: ([], 0), PRD: ([], 0)})  # L1 and L2: Core expects no code of them
        self.assertEqual(gui_focus.implementation_layers({}), DEFAULT_LAYERS)

    def test_conditioned_counts_the_implements_and_verifies_bindings_of_files_with_a_condition_and_no_other(self):
        """Bindings, not files: a file bound twice counts twice. Only the two relations Core can expect of a Node count."""
        worn = self.node('n_worn', 'L6')
        self.file('a_worn', 'src/worn.py', (worn, 'implements', 'confirmed'), (worn, 'implements', 'suggested', 'u_worn'),
                  units=[('u_worn', 'worn')], condition='stale')
        self.file('a_worn_test', 'tests/test_worn.py', (worn, 'verifies', 'confirmed'), (worn, 'verifies', 'suggested', 'u_case'),
                  units=[('u_case', 'case')], condition='dead')
        for relation in ('follows', 'deviates', 'consumes'):
            self.file(f'a_worn_{relation}', f'src/worn/{relation}.py', (worn, relation, 'confirmed'), condition='stale')
        self.file('a_fresh', 'src/fresh.py', (worn, 'implements', 'confirmed'), (worn, 'implements', 'confirmed', 'u_fresh'), units=[('u_fresh', 'fresh')])
        self.file('a_fresh_test', 'tests/test_fresh.py', (worn, 'verifies', 'suggested'))
        self.assertEqual(self.core()['validation']['status'], 'passed')
        verdict = self.assert_true_numbers(worn)['verdict']
        self.assertEqual(verdict['conditioned'], 4, 'two implements and two verifies bindings of two files; follows, deviates and consumes are left out')
        self.assertEqual(verdict['bindings'], {'implements': {'confirmed': 3, 'suggested': 1}, 'verifies': {'confirmed': 1, 'suggested': 2},
                                               'follows': {'confirmed': 1, 'suggested': 0}, 'deviates': {'confirmed': 1, 'suggested': 0}})
        self.assertEqual(verdict['missing'], [], 'the files without a condition meet both expectations')

    def test_the_layers_that_expect_code_are_the_configs(self):
        config = json.loads((self.project / 'config.json').read_text(encoding='utf-8'))
        config['implementation'] = {'layers': ['L2']}
        (self.project / 'config.json').write_bytes(encode_json(config))
        self.assertEqual(self.core()['implementation']['layers'], ['L2'])
        self.assertEqual(self.focus(PRD)['verdict']['expects'], {'implements': True, 'verifies': False})
        self.assertEqual(self.focus(PRD)['verdict']['missing'], ['implements'])
        self.assertEqual(self.focus(UX)['verdict']['expects'], {'implements': False, 'verifies': False})
        feat = self.focus(FEAT)['verdict']
        self.assertEqual((feat['expects'], feat['missing']), ({'implements': False, 'verifies': True}, ['verifies']))

    def test_review_counts_what_the_review_queue_lists_for_the_node(self):
        self.crowded()
        self.edge('e_related', UX, 'n_alone', type='related_to')
        self.edge('e_more', ARC, UX)
        self.edge('e_self', 'n_both', 'n_both')  # in the queue's list of the Node, but no connection: not counted here
        for node_id in ModelQuery(self.project).nodes:
            result = self.focus(node_id)
            queue = [row for row in gui_review.find_payload(self.ctx, 'suggested_edges', node=node_id, limit=None)['result']['items']
                     if row['from']['id'] != row['to']['id']]
            self.assertEqual(result['review'], {'address': f'#review/node/{node_id}', 'suggested': len(queue)}, node_id)
            self.assertEqual(sum(group['review'] for group in listed(result).values() if group['kind'] == 'nodes'), len(queue), node_id)
        self.assertEqual(self.focus(UX)['review']['suggested'], 2)


class GroupRouteTests(FocusCase):
    def crowd(self, neighbours=7, files=9):
        """UX with `neighbours` Nodes of L4 that rest on it and `files` files that implement it (some twice, through a unit)."""
        for at in range(neighbours):
            self.edge(f'e_n{at:03d}', self.node(f'n_n{at:03d}', 'L4', key=f'NEAR-{at:03d}', title=f'Neighbour {at} ' + '가' * 60), UX,
                      status='suggested' if at % 4 == 0 else 'confirmed')
        for at in range(files):
            self.file(f'a_f{at:03d}', f'src/app/part{at % 3}/file{at:03d}.py', (UX, 'implements', 'suggested' if at % 5 == 0 else 'confirmed'),
                      *([(UX, 'implements', 'confirmed', f'u_f{at:03d}')] if at % 4 == 0 else []),
                      units=[(f'u_f{at:03d}', f'handler{at}')] if at % 4 == 0 else (), condition='stale' if at == 1 else None)

    def pages(self, node_id, side, group, limit, field):
        rows, offset = [], 0
        while True:
            page = self.page(node_id, side, group, offset=str(offset), limit=str(limit))
            self.assertEqual((page['offset'], page['limit']), (offset, limit), 'a page says which rows it holds: the offset and the limit asked')
            self.assertLessEqual(len(page[field]), limit)
            rows += page[field]
            offset += limit
            if offset >= page['total']:
                return rows, page['total']

    def test_an_expanded_group_gives_fifty_rows_a_page_and_its_pages_cover_the_group_once(self):
        self.crowd(neighbours=120, files=130)
        whole = self.page(UX, 'down', 'L4')
        self.assertEqual((whole['total'], whole['offset'], whole['limit'], len(whole['rows']), gui_focus.PAGE), (120, 0, 50, 50, 50))
        for limit in (50, 7, 1):
            rows, total = self.pages(UX, 'down', 'L4', limit, 'rows')
            self.assertEqual((total, len(rows), len({row['edgeId'] for row in rows})), (120, 120, 120), limit)
            self.assertEqual({row['edgeId'] for row in rows}, {f'e_n{at:03d}' for at in range(120)})
            self.assertEqual([row['edgeId'] for row in rows[:50]], [row['edgeId'] for row in whole['rows']], 'the same order whatever the page')
        files, total = self.pages(UX, 'down', 'implements', 50, 'files')
        bound = 130 + len(range(0, 130, 4))
        self.assertEqual((total, len(files), len({(row['id'], row['unit']) for row in files})), (bound, bound, bound))
        self.assertEqual(listed(self.focus(UX))[('down', 'implements')]['total'], bound)
        self.assertEqual(self.page(UX, 'down', 'L4', offset='120')['rows'], [], 'past the end')
        self.assertEqual(len(self.page(UX, 'down', 'L4', offset='119')['rows']), 1)

    def test_node_rows_carry_the_edge_and_the_whole_title(self):
        self.crowd()
        rows = self.page(UX, 'down', 'L4')['rows']
        self.assertEqual([set(row) for row in rows], [NODE_ROW | {'edgeId'}] * 7)
        self.assertEqual(rows[0], {'id': 'n_n001', 'key': 'NEAR-001', 'title': 'Neighbour 1 ' + '가' * 60, 'layer': 'L4', 'type': 'depends_on',
                                   'status': 'confirmed', 'edgeId': 'e_n001'})
        self.assertEqual([row['status'] for row in rows], ['confirmed'] * 5 + ['suggested'] * 2)

    def test_file_rows_are_bindings_named_by_path_and_unit_never_by_line_or_content(self):
        self.crowd()
        (self.app / 'src/app/part0').mkdir(parents=True)
        (self.app / 'src/app/part0/file000.py').write_text('SECRET = "the content of the file"\n', encoding='utf-8')
        # One file bound through two units and as a whole, written in another order, and once through a unit it does not have.
        # One of the bound units has a locator: where in the file it is, which no answer may carry.
        self.file('a_units', 'src/app/units.py', (UX, 'implements', 'confirmed', 'u_zeta'), (UX, 'implements', 'confirmed', 'u_alpha'),
                  (UX, 'implements', 'confirmed'), (UX, 'implements', 'suggested', 'u_gone'),
                  units=[('u_zeta', 'zeta', 'app.units marker 41'), ('u_alpha', 'alpha')])
        self.assertEqual(ModelQuery(self.project).artifacts['a_units']['units'][0]['locator'], 'app.units marker 41', 'the model holds the locator')
        files = self.page(UX, 'down', 'implements')['files']
        self.assertEqual([set(row) for row in files], [FILE_ROW] * 16)
        self.assertEqual([(row['path'][-10:], row['unit'], row['status'], row['condition']) for row in files], [
            ('file000.py', 'handler0', 'confirmed', None), ('file003.py', None, 'confirmed', None), ('file006.py', None, 'confirmed', None),
            ('file001.py', None, 'confirmed', 'stale'), ('file004.py', None, 'confirmed', None), ('file004.py', 'handler4', 'confirmed', None),
            ('file007.py', None, 'confirmed', None), ('file002.py', None, 'confirmed', None), ('file008.py', None, 'confirmed', None),
            ('file008.py', 'handler8', 'confirmed', None), ('p/units.py', None, 'confirmed', None), ('p/units.py', 'alpha', 'confirmed', None),
            ('p/units.py', 'zeta', 'confirmed', None), ('file000.py', None, 'suggested', None), ('file005.py', None, 'suggested', None),
            ('p/units.py', None, 'suggested', None)],
            'confirmed first, then the path, a binding of the whole file before one of a unit, units by name; a unit the file lacks has no name')
        self.assertEqual({row['relation'] for row in files}, {'implements'})
        self.assertEqual(files[0], {'id': 'a_f000', 'path': 'src/app/part0/file000.py', 'unit': 'handler0', 'relation': 'implements',
                                    'status': 'confirmed', 'condition': None, 'nodePath': None})
        for answer in (gui_focus.focus_node(self.ctx, UX), gui_focus.focus_group(self.ctx, UX, 'down', 'implements')):
            self.assertNotIn('SECRET', json.dumps(answer))
            self.assertNotIn('locator', json.dumps(answer))
            self.assertNotIn('marker 41', json.dumps(answer), 'the text of a locator, under whatever name')

    def test_a_file_bound_to_two_parts_of_one_node_gives_rows_that_differ_in_node_path(self):
        # A binding is one (Node, relation, unit, nodePath) of its file: one file and one unit can be bound to two parts
        # of one Node. Written in another order than the rows have, beside bindings of the whole Node and of the whole file.
        self.file('a_parts', 'src/app/parts.py',
                  (UX, 'implements', 'confirmed', 'u_handler', '/content/steps/1'), (UX, 'implements', 'confirmed', 'u_handler', '/content/steps/0'),
                  (UX, 'implements', 'suggested', 'u_handler', '/content/steps/10'), (UX, 'implements', 'confirmed', 'u_handler'),
                  (UX, 'implements', 'confirmed', None, '/title'), (UX, 'implements', 'confirmed'),
                  units=[('u_handler', 'handler', 'app.parts marker 7')])
        files = self.page(UX, 'down', 'implements')['files']
        self.assertEqual([set(row) for row in files], [FILE_ROW] * 6)
        self.assertEqual([(row['unit'], row['status'], row['nodePath']) for row in files],
                         [(None, 'confirmed', None), (None, 'confirmed', '/title'), ('handler', 'confirmed', None),
                          ('handler', 'confirmed', '/content/steps/0'), ('handler', 'confirmed', '/content/steps/1'),
                          ('handler', 'suggested', '/content/steps/10')],
                         'a binding without a nodePath says null and comes first; then the nodePath decides, not the place in the record')
        first, second = files[3:5]
        self.assertEqual({name: first[name] for name in FILE_ROW - {'nodePath'}}, {name: second[name] for name in FILE_ROW - {'nodePath'}},
                         'the two bindings of one file and one unit differ in nothing else a row carries')
        self.assertNotEqual(first['nodePath'], second['nodePath'])
        self.assertEqual(len({(row['id'], row['unit'], row['nodePath']) for row in files}), 6, 'no two rows of the group read the same')
        # Nothing else of the two answers changed: the group and the verdict count bindings, the folder row the bindings of its file.
        answer = gui_focus.focus_node(self.ctx, UX)
        group = listed(self.assert_true_numbers(UX))[('down', 'implements')]
        self.assertEqual(group, {'key': 'implements', 'kind': 'files', 'total': 6, 'files': 1, 'confirmed': 5, 'suggested': 1, 'line': 'solid',
                                 'folders': [{'path': 'src/app/parts.py', 'files': 1, 'confirmed': 5, 'suggested': 1, 'rest': False}]})
        self.assertEqual(answer['result']['verdict']['bindings']['implements'], {'confirmed': 5, 'suggested': 1})
        self.assertNotIn('nodePath', json.dumps(answer), 'the first answer carries folder rows, not bindings')
        for sent in (answer, gui_focus.focus_group(self.ctx, UX, 'down', 'implements')):
            self.assertNotIn('locator', json.dumps(sent))
            self.assertNotIn('marker 7', json.dumps(sent), 'the bound unit has a locator: no answer carries it')

    def test_a_node_path_longer_than_the_cap_keeps_its_end_and_the_rows_stay_in_the_order_of_the_whole_one(self):
        chars = gui_focus.NODE_PATH_CHARS
        fits = '/content/' + 'b' * (chars - 9)
        long = '/content/a/' + '단계' * chars + '/last'
        self.assertEqual((chars, len(fits)), (120, 120))
        self.file('a_long', 'src/app/long.py', (UX, 'follows', 'confirmed', None, fits), (UX, 'follows', 'confirmed', None, long))
        rows = self.page(UX, 'down', 'follows')['files']
        cut = rows[0]['nodePath']
        self.assertEqual((len(cut), cut[0], cut[1:]), (chars, gui_focus.ELLIPSIS, long[-(chars - 1):]), 'the mark, then the end of the pointer')
        self.assertEqual(rows[1]['nodePath'], fits, 'one of exactly that many characters is whole')
        self.assertLess(long, fits, 'the order is of the whole pointer: by the texts the rows carry the cut one would come last')
        self.assertEqual(listed(self.assert_true_numbers(UX))[('down', 'follows')]['total'], 2)

    def test_the_pages_cover_a_group_of_files_bound_to_several_parts_exactly(self):
        self.crowd(files=30)
        for at in range(40):  # one unit of each file bound to three parts of the Node and to the whole Node
            self.file(f'a_p{at:03d}', f'src/app/parts/file{at:03d}.py', *[(UX, 'implements', 'suggested' if at % 6 == 0 else 'confirmed', f'u_p{at:03d}', f'/content/items/{part}')
                                                                       for part in (2, 0, 1)], (UX, 'implements', 'confirmed', f'u_p{at:03d}'),
                      units=[(f'u_p{at:03d}', f'part{at}')])
        records = Records(self.project)
        names = {(artifact['id'], unit['id']): unit['name'] for artifact in records.files for unit in artifact.get('units', ())}
        bound = sorted((artifact['id'], names.get((artifact['id'], binding.get('unitId'))) or '', binding.get('nodePath') or '')
                       for artifact in records.files for binding in artifact['bindings']
                       if binding['nodeId'] == UX and binding['relation'] == 'implements')
        self.assertEqual(len(bound), 30 + len(range(0, 30, 4)) + 40 * 4)
        whole = None
        for limit in (50, 7, 1):
            rows, total = self.pages(UX, 'down', 'implements', limit, 'files')
            self.assertEqual(total, len(bound), limit)
            self.assertEqual(sorted((row['id'], row['unit'] or '', row['nodePath'] or '') for row in rows), bound, 'every binding once, none twice, none missing')
            whole = whole or rows
            self.assertEqual(rows, whole, 'the same order whatever the page')
        parts = [row['nodePath'] for row in whole if row['id'] == 'a_p001']
        self.assertEqual(parts, [None, '/content/items/0', '/content/items/1', '/content/items/2'])
        self.assertEqual(listed(self.assert_true_numbers(UX, records))[('down', 'implements')]['total'], len(bound))

    def test_a_group_the_node_has_nothing_in_answers_with_no_rows(self):
        self.assertEqual(self.page(DOM, 'up', 'L5'), {'id': DOM, 'side': 'up', 'group': 'L5', 'kind': 'nodes', 'total': 0, 'offset': 0,
                                                      'limit': 50, 'cut': None, 'rows': []})
        self.assertEqual(self.page(DOM, 'down', 'deviates', limit='5'), {'id': DOM, 'side': 'down', 'group': 'deviates', 'kind': 'files', 'total': 0,
                                                                         'offset': 0, 'limit': 5, 'cut': None, 'files': []})
        for side in ('up', 'down'):
            for group in gui_focus.GROUPS[side]:
                page = self.page(DOM, side, group)
                self.assertEqual((page['kind'], page['total']), ('files' if group in CODE else 'nodes',
                                                                 1 if (side, group) in (('down', 'L2'), ('down', 'L3'), ('down', 'L4')) else 0))

    def test_arguments_outside_the_contract_are_refused_before_the_node_is_looked_up(self):
        for arguments in ({'side': 'left', 'group': 'L1'}, {'side': 'UP', 'group': 'L1'}, {'side': None, 'group': 'L1'}, {'side': '', 'group': 'L1'},
                          {'side': 'up', 'group': None}, {'side': 'up', 'group': ''}, {'side': 'up', 'group': 'L7'}, {'side': 'up', 'group': 'l1'},
                          {'side': 'up', 'group': 'implements'}, {'side': 'down', 'group': 'related_to'}, {'side': 'up', 'group': 'L1', 'limit': '0'},
                          {'side': 'up', 'group': 'L1', 'limit': '51'}, {'side': 'up', 'group': 'L1', 'limit': 'ten'},
                          {'side': 'up', 'group': 'L1', 'limit': '5.0'}, {'side': 'up', 'group': 'L1', 'limit': '-1'},
                          {'side': 'up', 'group': 'L1', 'offset': '-1'}, {'side': 'up', 'group': 'L1', 'offset': 'x'},
                          {'side': 'up', 'group': 'L1', 'offset': '1e3'}, {'side': 'up', 'group': 'L1', 'offset': str(10 ** 9 + 1)},
                          {'side': 'up', 'group': 'L1', 'offset': str(2 ** 63)}):
            for node_id in (PRD, 'n_nobody_here'):
                with self.assertRaises(ValueError, msg=arguments) as caught:
                    gui_focus.focus_group(self.ctx, node_id, **arguments)
                self.assertNotIsInstance(caught.exception, (NotFoundError, BrokenRecordError), arguments)
        # An argument that is missing or empty is said to be missing, with the values it can take.
        for arguments, message in (({'group': 'L1'}, 'side is required: one of up, down'), ({'side': '', 'group': 'L1'}, 'side is required: one of up, down'),
                                   ({'side': 'up', 'group': ''}, 'group is required: one of L0, L1, L2, L3, L4, L5, L6, related_to'),
                                   ({'side': 'down'}, 'group is required: one of L0, L1, L2, L3, L4, L5, L6, deviates, implements, verifies, follows, consumes'),
                                   ({'side': 'up', 'group': 'implements'}, 'group must be one of: L0, L1, L2, L3, L4, L5, L6, related_to')):
            with self.assertRaises(ValueError) as caught:
                gui_focus.focus_group(self.ctx, PRD, **arguments)
            self.assertEqual(str(caught.exception), message)
        with self.assertRaises(NotFoundError):
            self.page('n_nobody_here', 'up', 'L1')
        self.assertEqual(self.page(PRD, 'up', 'L1', limit='1', offset='0')['limit'], 1)
        # The largest offset the server takes is 1,000,000,000: it is past every group, so it answers with no rows.
        far = self.page(PRD, 'up', 'L1', offset=str(10 ** 9))
        self.assertEqual((far['offset'], far['total'], far['rows']), (10 ** 9, 1, []))


    def sent(self, path, most=None):
        """(the page as the server sends it, its bytes) with the page cap at `most` bytes (None: gui_find.LIST_BYTES)."""
        with patch.object(gui_find, 'LIST_BYTES', most or gui_find.LIST_BYTES):
            status, body = self.request(path)
        self.assertEqual(status, 200, body[:300])
        return json.loads(body), len(body)

    def test_a_page_of_a_group_is_within_the_bytes_of_a_list_page_and_cuts_its_titles_only_when_it_must(self):
        """Characters that JSON writes longer than they are (a control character, a quote) and bytes of every width."""
        titles = {3: '😀' * 200, 7: '"' * 200}
        for at in range(50):
            self.edge(f'e_wide_{at:02d}_' + 'e' * 55, self.node(f'n_wide_{at:02d}_' + 'n' * 55, 'L4', key=f'WIDE-{at:03d}', title=titles.get(at % 10, '\x01' * 200)),
                      PRD, status='confirmed')
        self.serve()
        path = f'/api/focus/node/{PRD}/group?side=down&group=L4'
        with patch.object(gui_find, 'LIST_BYTES', 10 ** 9):
            whole = len(gui_api.json_body(gui_focus.focus_group(self.ctx, PRD, 'down', 'L4')))
        self.assertGreater(whole, gui_find.LIST_BYTES, 'the whole titles do not fit')
        answer, sent = self.sent(path)
        result = answer['result']
        self.assertLessEqual(sent, gui_find.LIST_BYTES)
        self.assertIn(result['cut'], [{'chars': chars} for chars in gui_focus.CUT_CHARS])
        self.assertEqual((result['total'], len(result['rows'])), (50, 50), 'no row is given up, and the count is whole')
        chars = result['cut']['chars']
        self.assertTrue(all(len(row['title']) == chars and row['title'].endswith('…') for row in result['rows']))
        self.assertEqual([row['edgeId'] for row in result['rows']], [row['edgeId'] for row in self.page(PRD, 'down', 'L4', limit='50')['rows']],
                         'the rows keep the order of their whole titles')
        # Whole as long as the whole page fits; the room for the time is kept; the first step that fits is the one taken.
        answer, sent = self.sent(path, whole + gui_focus.ELAPSED_ROOM)
        self.assertIsNone(answer['result']['cut'])
        self.assertEqual([row['title'] for row in answer['result']['rows']][:4], ['\x01' * 200] * 3 + ['😀' * 200])
        steps = []
        for most in range(20000, 64000, 2000):
            answer, sent = self.sent(path, most)
            self.assertLessEqual(sent, most)
            steps.append(answer['result']['cut']['chars'])
        self.assertEqual(steps, sorted(steps), 'a larger cap never cuts more')
        self.assertGreaterEqual(len(set(steps)), 3)

    def test_a_page_of_a_code_group_cuts_its_long_paths_to_their_end(self):
        root = 'backend/' + 'deep/' * 400
        for at in range(50):
            self.file(f'a_long_{at:02d}', f'{root}File{at:02d}.java', (UX, 'implements', 'confirmed', f'u_long_{at:02d}', '/content/' + 'x' * 300),
                      units=[(f'u_long_{at:02d}', 'handler_' + '가' * 380)])
        self.serve()
        answer, sent = self.sent(f'/api/focus/node/{UX}/group?side=down&group=implements')
        result = answer['result']
        self.assertLessEqual(sent, gui_find.LIST_BYTES)
        self.assertIn(result['cut'], [{'chars': chars} for chars in gui_focus.CUT_CHARS])
        chars = result['cut']['chars']
        self.assertEqual((result['total'], len(result['files'])), (50, 50))
        for at, row in enumerate(result['files']):
            self.assertEqual(row['path'], '…' + f'{root}File{at:02d}.java'[-(chars - 1):], 'a path keeps its end')
            self.assertEqual(row['unit'], ('handler_' + '가' * 380)[:chars - 1] + '…', 'a unit keeps its start')
            self.assertEqual(row['nodePath'], '…' + 'x' * (chars - 1), 'a nodePath keeps its end, within the step too')
        self.assertEqual(len(gui_focus.focus_group(self.ctx, UX, 'down', 'implements', limit='1')['result']['files'][0]['path']), len(root) + 11,
                         'a page that fits keeps the whole path')


class CapTests(FocusCase):
    """The first answer holds to its number of bytes whatever the model holds; what is cut is said, and no number is."""

    LONG = 'backend/src/main/java/com/example/warehouse/outbound'

    def crowd(self, title=70, paths=None):
        """PRD with eight L4 Nodes that rest on it (titles of `title` characters) and implementing files at `paths`."""
        for at in range(8):
            self.edge(f'e_near{at}', self.node(f'n_near{at}', 'L4', title=f'Neighbour {at} ' + '가' * (title - 12)), PRD, status='confirmed')
        for at, path in enumerate(paths or [f'{self.LONG}/web/Controller{at}.java' for at in range(3)] + [f'{self.LONG}/service/Service{at}.java' for at in range(2)]):
            self.file(f'a_file{at}', path, (PRD, 'implements', 'confirmed'))

    def sized(self, node_id, most):
        """(the answer, its bytes as the server sends them) with the cap at `most` bytes."""
        with patch.object(gui_focus, 'FOCUS_BYTES', most):
            answer = gui_focus.focus_node(self.ctx, node_id)
        return answer, len(gui_api.json_body(answer))

    def whole(self, node_id):
        """(the answer with nothing cut, the smallest cap it fits in).

        The server sizes an answer before it knows `gui.elapsedMs`, so it keeps ELAPSED_ROOM bytes free for
        the digits: the cap an answer fits in is its bytes with the shortest time, plus that room.
        """
        self.sized(node_id, 10 ** 9)  # the first request of a snapshot builds the index and says so (`cached`: one byte more)
        answer, _ = self.sized(node_id, 10 ** 9)
        return answer, len(gui_api.json_body({**answer, 'gui': {**answer['gui'], 'elapsedMs': 0.0}})) + gui_focus.ELAPSED_ROOM

    def test_texts_are_shortened_first_and_rows_left_out_after_in_the_order_of_the_contract(self):
        self.crowd()
        whole, fits = self.whole(PRD)
        self.assertIsNone(whole['result']['cut'])
        self.assertIsNone(self.sized(PRD, fits)[0]['result']['cut'], 'an answer that fits is whole')
        ladder = [None] + [{'rows': rows, 'chars': chars} for rows in range(6, 0, -1) for chars in (None, 48, 32, 24, 20, 16)][1:] \
            + [{'rows': 0, 'chars': None}]
        seen = []
        for most in range(fits - 1, 0, -7):
            try:
                answer, sent = self.sized(PRD, most)
            except RuntimeError:
                break
            self.assertLessEqual(sent, most, 'never more than the cap')
            if answer['result']['cut'] not in seen:
                seen.append(answer['result']['cut'])
            result = answer['result']
            self.assertEqual({key: value for key, value in result.items() if key not in ('up', 'down', 'cut')},
                             {key: value for key, value in whole['result'].items() if key not in ('up', 'down', 'cut')}, 'no number is cut')
            for side in ('up', 'down'):
                for group, full in zip(result[side], whole['result'][side]):
                    self.assertEqual({key: value for key, value in group.items() if key not in ('rows', 'folders')},
                                     {key: value for key, value in full.items() if key not in ('rows', 'folders')}, 'a group keeps its counts')
        self.assertEqual(seen[0], {'rows': 6, 'chars': 48}, 'the first thing given up is the end of the long texts')
        self.assertEqual(seen[-1], {'rows': 0, 'chars': None}, 'the last answer has no rows')
        self.assertEqual(seen, [step for step in ladder if step in seen], 'the steps come in the order of the contract')
        self.assertGreater(len(seen), 12)
        with self.assertRaises(RuntimeError):
            self.sized(PRD, 200)

    def test_a_cut_title_keeps_its_start_and_a_cut_path_its_end_within_the_number_of_characters(self):
        self.crowd()
        result = self.sized(PRD, self.whole(PRD)[1] - 1)[0]['result']
        self.assertEqual(result['cut'], {'rows': 6, 'chars': 48})
        nodes, files = listed(result)[('down', 'L4')], listed(result)[('down', 'implements')]
        self.assertEqual([row['title'] for row in nodes['rows']], [f'Neighbour {at} ' + '가' * 35 + '…' for at in range(6)])
        self.assertEqual({len(row['title']) for row in nodes['rows']}, {48})
        self.assertEqual([row['path'] for row in files['folders']],
                         ['…xample/warehouse/outbound/service/Service0.java', '…xample/warehouse/outbound/service/Service1.java',
                          '…example/warehouse/outbound/web/Controller0.java', '…example/warehouse/outbound/web/Controller1.java',
                          '…example/warehouse/outbound/web/Controller2.java'], 'the mark and the last 47 characters')
        self.assertEqual({len(row['path']) for row in files['folders']}, {48})
        self.assertEqual(result['target']['title'], ModelQuery(self.project).get_node(PRD)['title'], 'the title of the target is whole')
        # A target keeps its whole title whatever is cut: with one short row there is nothing to give up but the row.
        _, fits = self.whole('n_near0')
        near = self.sized('n_near0', fits - 1)[0]['result']
        self.assertEqual((near['cut'], near['target']['title']), ({'rows': 0, 'chars': None}, 'Neighbour 0 ' + '가' * 58))
        # The whole texts are one request away: the group route cuts nothing.
        self.assertEqual(self.page(PRD, 'down', 'L4')['rows'][0]['title'], 'Neighbour 0 ' + '가' * 58)
        self.assertEqual(self.page(PRD, 'down', 'implements')['files'][0]['path'], f'{self.LONG}/service/Service0.java')

    def test_folder_rows_are_made_again_for_the_smaller_number_and_still_hold_every_file(self):
        self.crowd(title=12, paths=['a/1.py', 'a/2.py', 'a/3.py', 'b/1.py', 'b/2.py', 'top.py'])
        seen = {}
        for most in range(self.whole(PRD)[1], 0, -5):
            try:
                result = self.sized(PRD, most)[0]['result']
            except RuntimeError:
                break
            rows = 6 if result['cut'] is None else result['cut']['rows']
            self.assertIn(result['cut'], (None, {'rows': rows, 'chars': None}), 'texts of 16 characters or fewer are never cut')
            nodes, files = listed(result)[('down', 'L4')], listed(result)[('down', 'implements')]
            self.assertEqual((len(nodes['rows']), nodes['total'], files['total'], files['files']), (rows, 8, 6, 6))
            seen[rows] = [(row['path'], row['files'], row['rest']) for row in files['folders']]
            if rows:
                self.assertEqual([sum(row[key] for row in files['folders']) for key in ('files', 'confirmed', 'suggested')], [6, 6, 0], rows)
        self.assertEqual(seen, {6: [('a/1.py', 1, False), ('a/2.py', 1, False), ('a/3.py', 1, False), ('b/1.py', 1, False), ('b/2.py', 1, False),
                                    ('top.py', 1, False)],
                                5: [('b', 2, False), ('a/1.py', 1, False), ('a/2.py', 1, False), ('a/3.py', 1, False), ('top.py', 1, False)],
                                4: [('a', 3, False), ('b/1.py', 1, False), ('b/2.py', 1, False), ('top.py', 1, False)],
                                3: [('a', 3, False), ('b', 2, False), ('top.py', 1, False)],
                                2: [('a', 3, False), ('', 3, True)],
                                1: [('', 6, False)],
                                0: []})

    def test_a_key_or_a_type_of_any_length_is_cut_to_forty_characters_in_both_routes(self):
        long_key, long_type = 'KEY-' + '1' * 300, 'kind_' + 'x' * 300
        self.node('n_long', 'L4', key=long_key, type=long_type)
        self.edge('e_long', 'n_long', PRD, status='confirmed')
        target = self.focus('n_long')['target']
        self.assertEqual((target['key'], target['type']), ('KEY-' + '1' * 35 + '…', 'kind_' + 'x' * 34 + '…'))
        self.assertEqual((len(target['key']), len(target['type'])), (40, 40))
        self.assertEqual(listed(self.focus(PRD))[('down', 'L4')]['rows'][0]['key'], 'KEY-' + '1' * 35 + '…')
        self.assertEqual(self.page(PRD, 'down', 'L4')['rows'][0]['key'], 'KEY-' + '1' * 35 + '…')
        self.node('n_exact', 'L4', key='KEY-' + '2' * 36)
        self.reread()
        self.assertEqual(self.focus('n_exact')['target']['key'], 'KEY-' + '2' * 36, 'forty characters are whole')

    def test_the_time_a_request_took_has_its_room_within_the_cap(self):
        """`gui.elapsedMs` is known only after the answer was sized: a request that took a day is within the cap all the same."""
        self.crowd()
        _, fits = self.whole(PRD)
        ticks = iter((0.0, 0.0, 86400.0))  # the clock at the start, when the answer is sized, and when it is done
        with patch.object(gui_focus, 'time', SimpleNamespace(perf_counter=lambda: next(ticks))):
            answer, sent = self.sized(PRD, fits)
        self.assertEqual(answer['gui']['elapsedMs'], 86400000.0)
        self.assertIsNone(answer['result']['cut'], 'the cap it fits in with the shortest time is the cap it fits in')
        self.assertLessEqual(sent, fits)
        self.assertGreater(sent, fits - gui_focus.ELAPSED_ROOM)

    def test_the_bytes_are_counted_as_they_are_sent(self):
        """Characters that JSON writes longer than they are (a quote, a control character) and bytes of every width."""
        for at, title in enumerate(('"' * 200, '\x01' * 200, '가' * 200, '😀' * 200, '\\' * 200)):
            self.edge(f'e_wide_{at}', self.node(f'n_wide_{at}', 'L4', title=title), PRD, status='confirmed')
        self.serve()
        _, body = self.request(f'/api/focus/node/{PRD}')
        self.assertLessEqual(len(body), 16384)
        fits = self.whole(PRD)[1]
        for most in range(fits + 20, fits - 1500, -1):
            answer, sent = self.sized(PRD, most)
            self.assertLessEqual(sent, most, answer['result']['cut'])
            self.assertEqual(answer['result']['cut'] is None, most >= fits, most)
        with patch.object(gui_focus, 'FOCUS_BYTES', fits - 1):
            status, body = self.request(f'/api/focus/node/{PRD}')
        self.assertEqual(status, 200)
        self.assertLessEqual(len(body), fits - 1, 'the body on the wire')
        self.assertEqual(json.loads(body)['result']['cut'], {'rows': 6, 'chars': 48})


class GeneratedCase(FocusCase):
    """One store for a class of tests, only read: the Node the 16 KB test describes, and one whose texts are all short."""
    maxDiff = None

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix='inspan-focus-')
        cls.addClassCleanup(folder.cleanup)
        cls.store = Path(folder.name).resolve() / '.inspan'
        shutil.copytree(MINIMAL, cls.store)
        # 60 neighbours in each of the 7 layers on each side and 320 files, with IDs, titles and paths of the length real ones have.
        cls.long = crowd(cls.store, 'long', 34, lambda number: f'이웃 {number}: 출고 지시와 재고 할당을 함께 다루는 화면의 긴 제목 {number}',
                         lambda at: f'backend/src/main/java/com/example/warehouse/module{at % 9}/part{at % 4}/File{at:04d}.java', 60, 320)
        # The longest IDs Core allows and no text over 16 characters: only rows can be given up.
        cls.short = crowd(cls.store, 'short', 66, lambda number: f'Node {number}', lambda at: f's/m{at % 9}/F{at:04d}.py', 7, 40)
        put(cls.store, edge_record('e_only_suggested', FEAT, UX, status='suggested'))  # a group whose line is dotted
        # One file whose one unit is bound to the whole of DOM and to two parts of it: rows that differ in `nodePath` alone.
        put(cls.store, file_record('a_two_parts', 'src/parts/two.py', [(DOM, 'follows', 'confirmed', 'u_part', '/content/description'),
                                                                     (DOM, 'follows', 'confirmed', 'u_part', '/title'),
                                                                     (DOM, 'follows', 'confirmed', 'u_part')], units=[('u_part', 'part')]))
        cls.records = Records(cls.store)
        cls.shared = gui_api.GuiContext(cls.store)
        cls.server = make_server(cls.store, 0)
        cls.port, cls.token = cls.server.server_address[1], cls.server.app.token
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.project, self.ctx = self.store, self.shared


class GeneratedModelTests(GeneratedCase):
    def test_the_generated_model_is_a_valid_one(self):
        self.assertEqual(self.shared.cache.current().checked.errors, [])
        self.assertEqual((len(self.records.nodes), len(self.records.edges), len(self.records.files)), (5 + 849 + 107, 5 + 851 + 109, 360 + 1))

    def test_the_answer_for_sixty_neighbours_a_layer_and_three_hundred_files_is_within_16384_bytes(self):
        status, body = self.request(f'/api/focus/node/{self.long}')
        self.assertEqual(status, 200)
        self.assertLessEqual(len(body), 16384)
        self.assertGreater(len(body), 15000, 'the cap is used, not avoided')
        result = json.loads(body)['result']
        groups = result['up'] + result['down']
        self.assertEqual(len(groups), 20)
        self.assertEqual((keys(result, 'up'), keys(result, 'down')), ([*LAYERS, 'related_to'], [*LAYERS, *CODE]))
        self.assertEqual([group['total'] for group in groups], [60] * 7 + [8] + [60] * 7 + [15, 307, 10, 10, 10])
        self.assertEqual([group['files'] for group in result['down'][7:]], [10, 280, 10, 10, 10])
        cut = result['cut']
        self.assertEqual(cut, {'rows': 4, 'chars': 24})
        for group in groups:
            if group['kind'] == 'nodes':
                self.assertEqual(len(group['rows']), min(cut['rows'], group['total']), group['key'])
                self.assertTrue(all(len(row['title']) == cut['chars'] and row['title'].endswith('…') for row in group['rows']))
            else:
                self.assertLessEqual(len(group['folders']), cut['rows'])
                self.assertTrue(all(len(row['path']) <= cut['chars'] for row in group['folders']))
                self.assertEqual(sum(row['files'] for row in group['folders']), group['files'], 'the folder rows hold every file of the relation')
        self.assert_true_numbers(self.long, self.records)

    def test_an_answer_of_short_texts_gives_up_rows_only(self):
        status, body = self.request(f'/api/focus/node/{self.short}')
        self.assertEqual(status, 200)
        self.assertLessEqual(len(body), 16384)
        result = json.loads(body)['result']
        self.assertEqual(len(result['up'] + result['down']), 20)
        self.assertEqual(result['cut'], {'rows': 4, 'chars': None})
        self.assertEqual({len(group['rows']) for group in result['up'] + result['down'] if group['kind'] == 'nodes'}, {4})
        self.assert_true_numbers(self.short, self.records)

    def test_every_node_of_the_model_answers_within_the_caps_with_true_numbers(self):
        sizes = []
        for node_id in self.records.nodes:
            result = self.assert_true_numbers(node_id, self.records)
            groups = result['up'] + result['down']
            self.assertLessEqual(len(groups), 20, node_id)
            self.assertTrue(all(len(group.get('rows', group.get('folders'))) <= 6 for group in groups), node_id)
            sizes.append(len(gui_api.json_body(gui_focus.focus_node(self.ctx, node_id))))
        self.assertLessEqual(max(sizes), 16384)
        self.assertEqual(len(sizes), 961)

    def test_the_folder_rows_of_three_hundred_files_show_where_they_are(self):
        with patch.object(gui_focus, 'FOCUS_BYTES', 10 ** 9):
            group = listed(self.focus(self.long))[('down', 'implements')]
        self.assertEqual((group['total'], group['files'], group['confirmed'], group['suggested']), (307, 280, 238, 69))
        self.assertEqual([set(row) for row in group['folders']], [FOLDER_ROW] * 6)
        base = 'backend/src/main/java/com/example/warehouse'
        self.assertEqual([(row['path'], row['files'], row['rest']) for row in group['folders']],
                         [(f'{base}/module1', 32, False), (f'{base}/module0', 31, False), (f'{base}/module2', 31, False),
                          (f'{base}/module3', 31, False), (f'{base}/module4', 31, False), (base, 124, True)])
        self.assertEqual([sum(row[key] for row in group['folders']) for key in ('files', 'confirmed', 'suggested')], [280, 238, 69])
        # The page's own grouping takes up to 40 rows of the same rule.
        items = [(artifact['path'], binding['status']) for artifact in self.records.files for binding in artifact['bindings']
                 if binding['nodeId'] == self.long and binding['relation'] == 'implements']
        wide = gui_focus.folder_groups(items, 40)
        self.assertEqual((len(wide), sum(row['files'] for row in wide), sum(row['rest'] for row in wide)), (36, 280, 0))

    def test_the_folder_tree_of_a_code_group_is_built_once_a_request_however_many_numbers_of_rows_are_tried(self):
        # A count, not a time: before, each number of rows built the tree again (15 trees for the 5 code groups at rows 6, 5, 4).
        with patch.object(gui_focus, 'folder_tree', wraps=gui_focus.folder_tree) as tree, \
                patch.object(gui_focus, 'tree_rows', wraps=gui_focus.tree_rows) as picked:
            result = gui_focus.focus_node(self.ctx, self.long)['result']
        self.assertEqual(result['cut'], {'rows': 4, 'chars': 24})
        self.assertEqual(tree.call_count, 5, 'one tree for each code group')
        self.assertEqual(Counter(call.args[1] for call in picked.call_args_list), {6: 5, 5: 5, 4: 5}, 'rows picked once a number of rows')
        # The worst case: no answer fits, so every number of rows down to 0 is tried with every length of text.
        with patch.object(gui_focus, 'folder_tree', wraps=gui_focus.folder_tree) as tree, patch.object(gui_focus, 'FOCUS_BYTES', 1):
            with self.assertRaises(RuntimeError):
                gui_focus.focus_node(self.ctx, self.long)
        self.assertEqual(tree.call_count, 5)

    def test_the_answer_is_the_one_a_tree_built_again_for_each_number_of_rows_gives(self):
        def rebuilt(fitting, key, rows, most):  # the rows as they were made before the tree was kept: a new tree each time
            if (key, most) not in fitting.folders:
                fitting.folders[key, most] = gui_focus.folder_groups([(artifact['path'], binding['status']) for artifact, binding, _ in rows], most)
            return fitting.folders[key, most]

        def answer(node_id, most):
            with patch.object(gui_focus, 'FOCUS_BYTES', most):
                try:
                    return gui_api.json_body(gui_focus.focus_node(self.ctx, node_id)['result'])
                except RuntimeError:
                    return None

        cuts = set()
        for node_id in (self.long, self.short):
            for most in (10 ** 9, 16384, 12000, 9000, 6000, 3000):
                kept = answer(node_id, most)
                with patch.object(gui_focus._Fitting, 'folder_rows', rebuilt):
                    self.assertEqual(kept, answer(node_id, most), (node_id, most))
                cuts.add(json.dumps(json.loads(kept)['cut']) if kept else None)
        self.assertGreaterEqual(len(cuts), 5, 'several numbers of rows are compared')

    def test_the_pages_of_a_group_of_the_generated_model_cover_it_once_in_the_order_of_the_first_answer(self):
        with patch.object(gui_focus, 'FOCUS_BYTES', 10 ** 9):
            first = listed(self.focus(self.long))
        for (side, key), group in first.items():
            field = 'rows' if group['kind'] == 'nodes' else 'files'
            rows = []
            for offset in range(0, group['total'], 50):
                status, body = self.request(f'/api/focus/node/{self.long}/group?' + urlencode({'side': side, 'group': key, 'offset': offset}))
                self.assertEqual(status, 200)
                self.assertLessEqual(len(body), gui_find.LIST_BYTES, (side, key, offset))
                page = json.loads(body)['result']
                self.assertIsNone(page['cut'], 'a page of the generated model is whole')
                self.assertEqual((page['total'], page['kind'], page['limit'], page['offset']), (group['total'], group['kind'], 50, offset))
                self.assertLessEqual(len(page[field]), 50)
                rows += page[field]
            self.assertEqual(len(rows), group['total'], (side, key))
            identity = (lambda row: row['edgeId']) if field == 'rows' else (lambda row: (row['id'], row['unit']))
            self.assertEqual(len({identity(row) for row in rows}), group['total'], 'no row twice')
            if field == 'rows':
                self.assertEqual([{name: row[name] for name in NODE_ROW} for row in rows[:6]], group['rows'], (side, key))
                self.assertEqual({row['edgeId'] for row in rows}, self.records.groups(self.long, ids=True)[(side, key)], 'none missing')
            else:
                self.assertEqual(sorted(row['path'] for row in rows),
                                 sorted(artifact['path'] for artifact in self.records.files for binding in artifact['bindings']
                                        if binding['nodeId'] == self.long and binding['relation'] == key), 'none missing')
                self.assertEqual([row['status'] for row in rows], sorted((row['status'] for row in rows), key=('confirmed', 'suggested').index))


class FolderTests(unittest.TestCase):
    """The rule the server and the page's groups.mjs share, held on both sides by the cases of the contract file."""

    def setUp(self):
        self.folders = json.loads(CONTRACT.read_text(encoding='utf-8'))['folders']

    def test_the_cases_of_the_contract_file(self):
        self.assertGreaterEqual(len(self.folders['cases']), 20)
        for case in self.folders['cases']:
            items = self.folders['items'][case['items']] if isinstance(case['items'], str) else case['items']
            self.assertEqual(gui_focus.folder_groups([(item['path'], item['status']) for item in items], case['max']), case['groups'], case['name'])

    def test_rows_hold_every_file_once_whatever_the_number_of_rows(self):
        items = [(f'app/{part}/{name}/f{at}.py', 'suggested' if at % 3 else 'confirmed')
                 for part in ('api', 'web', 'jobs', 'shared/kernel/base') for name in ('a', 'b', 'c') for at in range(1 + len(part) % 4)]
        items += [('README.md', 'confirmed'), ('app/api/a/f0.py', 'suggested')]
        paths = {path for path, _ in items}
        for most in range(1, 45):
            rows = gui_focus.folder_groups(items, most)
            self.assertLessEqual(len(rows), most)
            self.assertEqual([sum(row[key] for row in rows) for key in ('files', 'confirmed', 'suggested')],
                             [len(paths), sum(status == 'confirmed' for _, status in items), sum(status == 'suggested' for _, status in items)], most)
            self.assertEqual({row['path'] for row in rows if row['files'] == 1 and not row['rest']} - paths, set(), 'a row of one file is the file')
            order = sorted(rows, key=lambda row: (row['rest'], 0 if row['rest'] else -row['files'], row['path']))
            self.assertEqual(rows, order, most)
        self.assertEqual(len(gui_focus.folder_groups(items, 44)), len(paths), 'with room for every file each is a row')
        self.assertEqual(gui_focus.folder_groups(items, 0), [])

    def test_one_tree_gives_every_number_of_rows_what_a_new_tree_gives(self):
        # _Fitting and rule Focus build a tree once and pick the rows of each number from it: picking must leave the tree as it was.
        lists = [[(item['path'], item['status']) for item in (self.folders['items'][case['items']] if isinstance(case['items'], str) else case['items'])]
                 for case in self.folders['cases']]
        lists.append([(f'app/{part}/{name}/f{at}.py', 'suggested' if at % 3 else 'confirmed')
                      for part in ('api', 'web', 'jobs', 'shared/kernel/base') for name in ('a', 'b', 'c') for at in range(1 + len(part) % 4)] +
                     [('README.md', 'confirmed'), ('app/api/a/f0.py', 'suggested')])
        for items in lists:
            for order in (range(44, -1, -1), range(0, 45)):
                tree = gui_focus.folder_tree(items)
                for most in order:
                    self.assertEqual(gui_focus.tree_rows(tree, most), gui_focus.folder_groups(items, most), (items[:2], most))
        self.assertEqual(gui_focus.tree_rows(gui_focus.folder_tree([]), 6), [])

    def test_the_grouping_does_not_follow_the_separator_of_the_machine(self):
        items = [('src\\app\\one.py', 'confirmed'), ('src\\app\\two.py', 'confirmed'), ('src/app/three.py', 'confirmed'), ('src/app/four.py', 'confirmed')]
        with patch('os.sep', '\\'), patch('os.path.sep', '\\'):
            rows = gui_focus.folder_groups(items, 3)
        self.assertEqual([(row['path'], row['files']) for row in rows], [('src/app', 2), ('src\\app\\one.py', 1), ('src\\app\\two.py', 1)])


class IndexTests(FocusCase):
    def test_the_index_is_built_by_the_first_focus_request_of_a_snapshot_and_again_only_after_the_model_changed(self):
        self.assertIsNone(getattr(self.ctx, 'focus_index', None))
        first = gui_focus.focus_node(self.ctx, PRD)
        self.assertIs(first['gui']['cached'], False)
        tables = self.ctx.focus_index.edges
        again = gui_focus.focus_node(self.ctx, DOM)
        group = gui_focus.focus_group(self.ctx, DOM, 'down', 'L2')
        self.assertEqual((again['gui']['cached'], group['gui']['cached']), (True, True))
        self.assertIs(self.ctx.focus_index.edges, tables, 'the same tables answer every Node')
        self.ctx.cache.current(force=True)  # the files are read again and are the same: no new generation
        self.assertIs(gui_focus.focus_node(self.ctx, PRD)['gui']['cached'], True)
        self.assertIs(self.ctx.focus_index.edges, tables)
        self.assertEqual(keys(first['result'], 'down'), ['L6'])
        self.edge('e_new', ARC, PRD, status='confirmed')
        self.ctx.cache.current(force=True)
        changed = gui_focus.focus_node(self.ctx, PRD)
        self.assertIs(changed['gui']['cached'], False, 'a new model generation builds the index again')
        self.assertIsNot(self.ctx.focus_index.edges, tables)
        self.assertEqual(changed['gui']['generation'], first['gui']['generation'] + 1)
        self.assertEqual(keys(changed['result'], 'down'), ['L4', 'L6'])
        self.assertEqual(set(changed['gui']), {'snapshotHash', 'generation', 'cached', 'elapsedMs'})
        self.assertEqual(changed['gui']['snapshotHash'], self.ctx.cache.snapshot_hash)

    def test_the_group_route_builds_it_too_and_an_unknown_node_does_not(self):
        with self.assertRaises(NotFoundError):
            gui_focus.focus_node(self.ctx, 'n_nobody_here')
        self.assertIsNone(getattr(self.ctx, 'focus_index', None), 'a request that fails before the index builds nothing')
        self.assertIs(gui_focus.focus_group(self.ctx, PRD, 'up', 'L1')['gui']['cached'], False)
        self.assertIs(gui_focus.focus_node(self.ctx, PRD)['gui']['cached'], True)

    def test_no_other_route_builds_or_waits_for_the_index(self):
        self.serve()
        for path in ('/api/project', f'/api/nodes/{PRD}', f'/api/nodes/{PRD}/impact', '/api/search?q=case', '/api/overview',
                     '/api/find?kind=suggested_edges', '/api/review/summary', '/api/edges'):
            self.get(path)
        self.assertIsNone(getattr(self.server.app.ctx, 'focus_index', None))
        self.assertIs(self.get(f'/api/focus/node/{PRD}')['gui']['cached'], False)
        self.assertIsNotNone(self.server.app.ctx.focus_index.stamp)

    def test_a_build_that_fails_leaves_no_table_behind(self):
        gui_focus.focus_node(self.ctx, PRD)
        self.edge('e_new', ARC, PRD, status='confirmed')
        self.ctx.cache.current(force=True)
        with patch.object(gui_focus, 'implementation_layers', side_effect=OSError('the disk went away')):
            with self.assertRaises(OSError):
                gui_focus.focus_node(self.ctx, PRD)
        self.assertIsNone(self.ctx.focus_index.stamp)
        again = gui_focus.focus_node(self.ctx, PRD)
        self.assertIs(again['gui']['cached'], False)
        self.assertEqual(keys(again['result'], 'down'), ['L4', 'L6'])


def tree(folder):
    """{path: sha256} of every file below `folder`, and the folders themselves."""
    return {str(path.relative_to(folder)): hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else 'folder'
            for path in sorted(Path(folder).rglob('*'))}


class RouteTests(FocusCase):
    """The two routes over HTTP: status codes, the checks every route has, and no write anywhere."""

    def setUp(self):
        super().setUp()
        self.edge('e_suggested', ARC, PRD)
        self.file('a_one', 'src/one.py', (PRD, 'implements', 'confirmed'))
        self.node_path = f'/api/focus/node/{PRD}'
        self.group_path = f'/api/focus/node/{PRD}/group?side=down&group=L4'

    def test_the_routes_answer_what_the_functions_answer(self):
        self.serve()
        answer = self.get(self.node_path)
        self.assertEqual(answer['result'], gui_focus.focus_node(self.ctx, PRD)['result'])
        self.assertEqual(set(answer), {'result', 'gui'})
        self.assertEqual(set(answer['result']), {'target', 'verdict', 'up', 'down', 'review', 'left', 'cut'})
        node = ModelQuery(self.project).get_node(PRD)
        self.assertEqual(answer['result']['target'], {**{key: node[key] for key in ('id', 'key', 'title', 'layer', 'type', 'lifecycle')}, 'standing': 'confirmed'})
        self.assertEqual((node['key'], node['layer']), ('PRD-003', 'L2'))
        self.assertEqual(answer['gui']['snapshotHash'], self.get('/api/project')['result']['snapshotHash'])
        page = self.get(self.group_path)
        self.assertEqual(page['result'], gui_focus.focus_group(self.ctx, PRD, 'down', 'L4')['result'])
        self.assertEqual(self.get(f'/api/focus/node/{PRD}/group?side=down&group=implements&limit=1')['result']['files'][0]['path'], 'src/one.py')

    def test_hostile_queries_are_refused_and_never_reach_a_file(self):
        self.serve()
        group = f'/api/focus/node/{PRD}/group'
        for query in ('', '?side=up', '?group=L1', '?side=left&group=L1', '?side=up&group=L9', '?side=up&group=implements', '?side=down&group=related_to',
                      '?side=up&group=../../etc/passwd', '?side=up&group=L1&limit=0', '?side=up&group=L1&limit=51', '?side=up&group=L1&limit=ten',
                      '?side=up&group=L1&limit=-5', '?side=up&group=L1&limit=1e1', '?side=up&group=L1&offset=-1', '?side=up&group=L1&offset=two',
                      '?side=up&group=L1&offset=%00', '?side=up&group=L1&offset=1000000001', f'?side=up&group=L1&offset={2 ** 63}',
                      '?side=%00&group=L1', '?side=up%00&group=L1', '?side[]=up&group=L1'):
            self.assertEqual(self.get(group + query, 400)['error']['code'], 'INVALID_INPUT', query)
            self.assertEqual(self.get(f'/api/focus/node/n_nobody_here/group{query}', 400)['error']['code'], 'INVALID_INPUT', query)
        far = self.get(f'{group}?side=down&group=L4&offset=1000000000')['result']
        self.assertEqual((far['offset'], far['total'], far['rows']), (10 ** 9, 1, []), 'the largest offset there is: past every row')
        # An argument the routes do not know is not read; a repeated one uses its first value.
        self.assertEqual(self.get(f'{self.node_path}?side=left&lens=origin&limit=0')['result']['target']['id'], PRD)
        twice = self.get(f'{group}?side=down&side=left&group=L4&group=L9&limit=1&limit=99&offset=0&offset=-1&path=/etc/passwd')['result']
        self.assertEqual((twice['side'], twice['group'], twice['limit'], twice['offset'], twice['total']), ('down', 'L4', 1, 0, 1))
        # An id is of the server's ID pattern or the path is no route; an id no Node has is not found.
        for found in ('n_nobody_here', 'e_001', 'a_one', 'PRD-003', 'v_case_overview'):
            for path in (f'/api/focus/node/{found}', f'/api/focus/node/{found}/group?side=up&group=L1'):
                self.assertEqual(self.get(path, 404)['error'], {'code': 'NOT_FOUND', 'message': f'unknown node {found}', 'action': 'inspect', 'retryable': False}, path)
        for hostile in ('ab', 'n_' + 'a' * 79, 'n_' + 'a' * 4998, '..', '../..', f'..%2F{PRD}', f'{PRD}%2F..%2F..%2Fconfig', f'{PRD}/../{DOM}', f'{PRD}.json',
                        f'{PRD}%00', quote('n_가나다'), '%2e%2e%2f%2e%2e%2fetc%2fpasswd', f'{PRD}%20', f'{PRD}%0a', f'%0a{PRD}'):
            for tail in ('', '/group?side=up&group=L1'):
                error = self.get(f'/api/focus/node/{hostile}{tail}', 404)['error']
                self.assertEqual(error['code'], 'NOT_FOUND', hostile[:40])
                self.assertIn('no API route', error['message'], hostile[:40])
        self.assertEqual(self.get('/api/focus/node/', 404)['error']['code'], 'NOT_FOUND')
        # P1 had the kind `node` only; P3 added `rule` and `file` (tests/test_gui_lens.py). A kind no stage has is no route.
        self.assertEqual(self.get(f'/api/focus/edge/{PRD}', 404)['error']['code'], 'NOT_FOUND', 'no Focus of an Edge')
        self.assertEqual(self.get(f'{self.node_path}/group/rows', 404)['error']['code'], 'NOT_FOUND')

    def test_a_broken_node_record_answers_as_the_other_node_routes_do(self):
        self.project = broken_project(self, 'missing_title')
        self.serve()
        reference = self.get(f'/api/nodes/{BROKEN_NODE}/impact', 400)['error']
        self.assertEqual(reference['code'], 'BROKEN_RECORD')
        for path in (f'/api/focus/node/{BROKEN_NODE}', f'/api/focus/node/{BROKEN_NODE}/group?side=up&group=L1'):
            self.assertEqual(self.get(path, 400)['error'], reference, path)
        # A Node of the same store that can be read answers, and counts the Edges to the broken one as what it could not follow.
        edges = [json.loads(path.read_text(encoding='utf-8')) for path in sorted((self.project / 'model/edges').glob('*.json'))]
        for node_id in {end for edge in edges for end in (edge['from'], edge['to'])} - {BROKEN_NODE}:
            left = self.get(f'/api/focus/node/{node_id}')['result']['left']
            self.assertEqual(left['detached'], sum({edge['from'], edge['to']} == {node_id, BROKEN_NODE} for edge in edges), node_id)
        self.assertEqual(sum(BROKEN_NODE in (edge['from'], edge['to']) for edge in edges), 3)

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
            for path in (self.node_path, self.group_path, f'/api/focus/node/n_nobody_here', f'{self.node_path}/group?side=left'):
                self.assertEqual(self.get(path, 403, **options), expected, (path, options))
        for options in ({'headers': {'Origin': f'http://127.0.0.1:{self.port}', 'Sec-Fetch-Site': 'same-origin'}}, {'headers': {'Host': f'localhost:{self.port}'}}):
            self.get(reference, 200, **options)
            for path in (self.node_path, self.group_path):
                self.get(path, 200, **options)
        for path in (self.node_path, self.group_path):
            for method in ('POST', 'PUT', 'DELETE'):
                body = {} if method == 'POST' else None
                self.assertEqual(self.get(path, 405, method=method, body=body)['error'],
                                 {'code': 'METHOD_NOT_ALLOWED', 'message': self.get(reference, 405, method=method, body=body)['error']['message']
                                  .replace(reference, path.split('?')[0]), 'action': 'inspect', 'retryable': False},
                                 (method, path))
            self.assertEqual(self.request(path, method='HEAD'), (200, b''))

    def test_the_answers_carry_the_headers_of_every_api_answer(self):
        self.serve()
        headers = {}
        for path in ('/api/project', self.node_path, self.group_path, '/api/focus/node/n_nobody_here'):
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
            self.addCleanup(connection.close)
            connection.request('GET', path, headers={'Host': f'127.0.0.1:{self.port}', 'X-Inspan-Token': self.token})
            response = connection.getresponse()
            response.read()
            headers[path] = {name.lower(): value for name, value in response.getheaders() if name.lower() not in ('content-length', 'date')}
        self.assertIn('content-security-policy', headers['/api/project'])
        self.assertEqual(headers['/api/project']['cache-control'], 'no-store')
        for path, found in headers.items():
            self.assertEqual(found, headers['/api/project'], path)

    def test_nothing_is_written_by_any_request(self):
        work = self.app / 'design' / 'gui'
        self.serve()
        self.get('/api/project')  # the first read of a store may make its lock file: that is not Focus
        before = tree(self.app)
        for path in (self.node_path, self.group_path, f'/api/focus/node/{PRD}/group?side=down&group=implements', f'/api/focus/node/{DOM}',
                     f'/api/focus/node/{FEAT}/group?side=up&group=related_to&offset=3&limit=2'):
            self.get(path)
        self.get('/api/focus/node/n_nobody_here', 404)
        self.get(f'{self.node_path}/group?side=x', 400)
        self.get(self.node_path, 405, method='POST', body={'write': True})
        self.assertEqual(tree(self.app), before)
        self.assertFalse(work.exists(), 'Focus does not read or make the work folder')

    def test_the_first_screen_is_the_connections_tab_unless_the_server_has_a_ledger(self):
        self.serve()
        page = self.request('/', token=False)[1].decode('utf-8')
        self.assertIn('name="inspan-landing" content="focus"', page)
        bulk = self.sources()
        with_ledger = make_server(self.project, 0, bulk=bulk)
        self.addCleanup(with_ledger.server_close)
        self.assertIn('name="inspan-landing" content="overview"', with_ledger.app.index)


class TodolistTests(FocusCase):
    """The other bundled model, as it stands: every Node answers, with the numbers of its files."""

    def test_every_node_of_the_bundled_example_answers_with_true_numbers(self):
        self.project = example_copy(self, TODOLIST).resolve()
        self.ctx = gui_api.GuiContext(self.project)
        records = Records(self.project)
        self.assertGreaterEqual(len(records.nodes), 8)
        for node_id in records.nodes:
            result = self.assert_true_numbers(node_id, records)
            self.assertIsNone(result['cut'])
            self.assertEqual(result['left'], {'rejected': records.rejected(node_id), 'selfEdges': 0, 'detached': 0, 'brokenEdges': 0, 'unreadableFiles': 0})


class ContractTests(GeneratedCase):
    """One file says what the two Focus routes answer, to the server and to the page: focus-contract.json.

    The real routes are held to its samples here: the same fields, of the same JSON types, null where a
    sample is null, and no field more. The page's tests build the answers of their stand-in server from the
    same samples, and a read of a field that no sample has fails there (focus-contract.mjs).
    """

    def setUp(self):
        super().setUp()
        self.contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
        self.routes, self.values = self.contract['routes'], self.contract['values']

    def collect(self):
        """Answers of the generated model and of a small one that between them hold every case the samples show."""
        node, group = self.routes['node']['path'], self.routes['group']['path']
        answers = {'node': [], 'group': [], 'error': []}
        neighbour = next(row['id'] for row in self.focus(self.long)['up'][0]['rows'])
        for node_id in (self.long, self.short, neighbour, DOM, FEAT):
            answers['node'].append(self.get(node.replace('{id}', node_id)))
        # A Node an open conflict record names (verdict.disputed), for this answer only: the store is the class's.
        kept = self.store / 'model' / 'nodes' / f'{UX}.json'
        before = kept.read_bytes()
        record = json.loads(before)
        record['content'] = {**(record.get('content') or {}), 'x-conflicts': [
            {'id': 'cf_contract', 'status': 'open', 'topic': 'which screen opens first',
             'readings': [{'text': 'the list', 'sources': ['docs/a.md'], 'inContent': True}, {'text': 'the form', 'sources': ['docs/b.md']}]}]}
        try:
            put(self.store, record)
            self.server.app.ctx.cache.current(force=True)  # a file rewritten in place moves no folder's mtime
            answers['node'].append(self.get(node.replace('{id}', UX)))
        finally:
            kept.write_bytes(before)
            self.server.app.ctx.cache.current(force=True)
        for side, key in (('up', 'L0'), ('up', 'related_to'), ('down', 'L6'), ('down', 'implements'), ('down', 'deviates')):
            answers['group'].append(self.get(group.replace('{id}', self.long) + '?' + urlencode({'side': side, 'group': key})))
        with patch.object(gui_find, 'LIST_BYTES', 10 ** 9):
            whole = len(gui_api.json_body(gui_focus.focus_group(self.ctx, self.long, 'up', 'L1', limit=20)))
        with patch.object(gui_find, 'LIST_BYTES', whole + gui_focus.ELAPSED_ROOM - 1):  # a page whose titles are cut to fit
            answers['group'].append(self.get(group.replace('{id}', self.long) + '?' + urlencode({'side': 'up', 'group': 'L1', 'limit': 20})))
        for side, key in (('up', 'L5'), ('down', 'consumes'), ('down', 'L2'), ('down', 'follows')):
            answers['group'].append(self.get(group.replace('{id}', DOM) + '?' + urlencode({'side': side, 'group': key, 'limit': 5})))
        answers['error'] += [self.get(node.replace('{id}', 'n_nobody_here'), 404), self.get(group.replace('{id}', DOM) + '?side=up&group=implements', 400),
                             self.get(node.replace('{id}', DOM), 403, token=False), self.get(node.replace('{id}', DOM), 405, method='POST', body={})]
        return answers

    def test_the_real_routes_answer_in_the_shape_of_the_samples(self):
        answers = self.collect()
        for name in ('node', 'group'):
            route = self.routes[name]
            opaque = set(route.get('opaque', ()))
            self.assertEqual(shape(answers[name], opaque), shape(route['samples'].values(), opaque),
                             f'{route["path"]}: the answers of the real route (first) and the samples of {CONTRACT.name} (second) differ')
        self.assertEqual(shape(answers['error']), shape([self.contract['error']]))
        self.assertEqual(sorted(self.routes), ['group', 'node'], 'a route of the contract that is not held here')
        # The values a field takes are the ones the contract lists.
        groups = [(side, found) for answer in answers['node'] for side in ('up', 'down') for found in answer['result'][side]]
        self.assertEqual({found['kind'] for _, found in groups}, set(self.values['kinds']))
        self.assertEqual({found['line'] for _, found in groups}, set(self.values['lines']))
        self.assertTrue(all(found['key'] in self.values['groups'][side] for side, found in groups))
        self.assertLessEqual({kind for _, found in groups if found['kind'] == 'nodes' for kind in found['types']}, set(self.values['edgeTypes']))
        self.assertEqual({row['status'] for _, found in groups for row in found.get('rows', ())}, set(self.values['statuses']))
        self.assertEqual({row['condition'] for answer in answers['group'] for row in answer['result'].get('files', ())}, {None, *self.values['conditions']})
        self.assertEqual([row['nodePath'] for row in answers['group'][-1]['result']['files']], [None, '/content/description', '/title'],
                         'the file bound to two parts of DOM')
        self.assertLessEqual({answer['result']['target']['lifecycle'] for answer in answers['node']}, set(self.values['lifecycles']))
        self.assertEqual({name for answer in answers['node'] for name in answer['result']['verdict']['missing']}, set(self.values['expectations']))
        self.assertEqual([answer['result']['cut'] in [{'chars': chars} for chars in self.values['cutChars']] for answer in answers['group'] if answer['result']['cut']],
                         [True], 'the one page that was cut')
        cuts = [answer['result']['cut'] for answer in answers['node'] if answer['result']['cut']]
        self.assertTrue(all(cut['rows'] <= self.values['rows'] and cut['chars'] in (None, *self.values['cutChars']) for cut in cuts))
        for answer in answers['node']:
            self.assertEqual(answer['result']['review']['address'], self.values['addresses']['review'].replace('{id}', answer['result']['target']['id']))

    def test_the_values_and_the_arguments_are_the_servers(self):
        values = self.values
        self.assertEqual((values['sides'], values['layers'], values['codeRelations'], values['verdictRelations'], values['expectations'], values['statuses']),
                         (list(gui_focus.SIDES), list(LAYERS), list(gui_focus.CODE_RELATIONS), list(gui_focus.VERDICT_RELATIONS),
                          list(gui_focus.EXPECTATIONS), list(gui_focus.STATUSES)))
        self.assertEqual(values['groups'], {side: list(found) for side, found in gui_focus.GROUPS.items()})
        self.assertEqual({name: values[name] for name in ('bytes', 'listBytes', 'rows', 'page', 'keyChars', 'nodePathChars', 'cutChars', 'ellipsis')},
                         {'bytes': gui_focus.FOCUS_BYTES, 'listBytes': gui_find.LIST_BYTES, 'rows': gui_focus.GROUP_ROWS, 'page': gui_focus.PAGE, 'keyChars': gui_focus.KEY_CHARS,
                          'nodePathChars': gui_focus.NODE_PATH_CHARS, 'cutChars': list(gui_focus.CUT_CHARS), 'ellipsis': gui_focus.ELLIPSIS})
        self.assertEqual((values['bytes'], values['rows'], values['page'], values['groupsMax']), (16384, 6, 50, 20), 'the caps of the plan (3.2, 6 P1)')
        self.assertEqual(values['groupsMax'], sum(map(len, gui_focus.GROUPS.values())))
        self.assertEqual(values['folderMax']['focus'], gui_focus.GROUP_ROWS)
        # What Core's schemas allow is what the contract lists.
        artifact = json.loads((schema_directory() / 'artifact.schema.json').read_text(encoding='utf-8'))
        binding = artifact['properties']['bindings']['items']['properties']
        self.assertEqual(sorted(values['codeRelations']), sorted(binding['relation']['enum']))
        self.assertEqual(sorted(values['statuses']), sorted(binding['status']['enum']))
        self.assertEqual(values['conditions'], artifact['properties']['condition']['properties']['state']['enum'])
        # A nodePath is a pointer that starts with `/` and has no length in the schema: the row cuts it, and the mark tells a cut one.
        self.assertTrue(binding['nodePath']['pattern'].startswith('^/'))
        self.assertNotIn('maxLength', binding['nodePath'])
        self.assertEqual(sorted(values['edgeTypes']), sorted(bundled_schema('edge')['properties']['type']['enum']))
        self.assertEqual(sorted([*values['statuses'], 'rejected']), sorted(bundled_schema('edge')['properties']['status']['enum']))
        self.assertEqual(values['lifecycles'], bundled_schema('node')['properties']['lifecycle']['enum'])
        self.assertEqual(values['layers'], bundled_schema('node')['properties']['layer']['enum'])
        # The arguments of the group route, and the one address the page opens for `Review >`.
        arguments = self.routes['group']['arguments']
        self.assertEqual((arguments['accepted'], self.routes['node']['arguments']['accepted']), (list(gui_focus.GROUP_ARGS), []))
        group = self.routes['group']['path'].replace('{id}', self.long)
        every = {'side': 'down', 'group': 'implements', 'offset': 50, 'limit': values['page']}
        self.assertEqual(sorted(every), sorted(arguments['accepted']))
        self.assertEqual(len(self.get(f'{group}?' + urlencode(every))['result']['files']), values['page'])
        self.get(f'{group}?' + urlencode({**every, 'limit': values['page'] + 1}), 400)
        for name in arguments['required']:
            self.get(f'{group}?' + urlencode({key: value for key, value in every.items() if key != name}), 400)
        for side in values['sides']:
            for key in values['groups'][side]:
                self.assertEqual(self.get(f'{group}?' + urlencode({'side': side, 'group': key}))['result']['kind'],
                                 'files' if key in values['codeRelations'] else 'nodes')
        self.assertEqual(values['landing'], ['overview', 'focus'])
        self.assertIn(f'name="inspan-landing" content="{values["landing"][1]}"', self.server.app.index)

    def test_the_error_samples_are_what_the_routes_answer(self):
        errors = self.contract['errors']
        node, group = self.routes['node']['path'], self.routes['group']['path']
        unknown = errors['a Node the model does not have']
        self.assertEqual(self.get(node.replace('{id}', 'n_nobody_here'), unknown['status']), unknown['body'])
        invalid = errors['an argument that is not valid']
        self.assertEqual(self.get(group.replace('{id}', DOM) + '?side=up&group=implements', invalid['status']), invalid['body'])
        forbidden = errors['a request without the token or from another origin']
        self.assertEqual(self.get(node.replace('{id}', DOM), forbidden['status'], token=False), forbidden['body'])
        self.assertEqual(self.get(group.replace('{id}', DOM) + '?side=up&group=L1', forbidden['status'], headers={'Origin': 'http://evil.example'}),
                         forbidden['body'])
        broken = errors['a Node whose record is broken']
        store = broken_project(self, 'missing_title')
        server = make_server(store, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port, self.token = server.server_address[1], server.app.token
        found = self.get(node.replace('{id}', BROKEN_NODE), broken['status'])
        self.assertEqual(shape([found]), shape([broken['body']]))
        self.assertEqual((found['error']['code'], found['error']['entity'], found['error']['cause']), ('BROKEN_RECORD', 'node', 'schema'))
        busy = errors['the store is being written']
        self.assertEqual((busy['status'], shape([busy['body']])), (423, shape([self.contract['error']])))


if __name__ == '__main__':
    unittest.main()
