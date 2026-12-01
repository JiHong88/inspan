"""Home and Find (stage P2): GET /api/home and the lists of GET /api/find.

The numbers must be true: every number of Home is the `total` of the list it opens (one function gives
both), and each is counted here a second time straight from the record files (`Counts`), with nothing of
gui_find, gui_focus or ModelQuery. The page is held to the same answers by home-contract.json; what stage
P3 made of the launcher `workflows` and of its list (the workflows whose downward reach has a break) is
held by lens-contract.json, and the lists of the kind `reach` by tests/test_gui_reach.py.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import ast
import http.client
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from project_support import BROKEN_NODE, MINIMAL, TODOLIST, broken_project, example_copy
from test_gui_focus import FocusCase, Records, edge_record, file_record, node_record, put, tree
from test_gui_review import ARC, DOM, FEAT, PRD, UX, shape
from test_cli import CLI
from test_gui_review_defers import defer
from inspan.report import design_overview
from inspan.gui import api as gui_api
from inspan.gui import find as gui_find
from inspan.gui import focus as gui_focus
from inspan.gui import overview as gui_overview
from inspan.gui import review as gui_review
from inspan.gui import server as gui_server
from inspan.gui import sessions as gui_sessions
from inspan.gui import source as gui_source
from inspan.core import rule_scope
from inspan.core.query import LAYERS, ModelQuery
from inspan.gui.server import make_server
from inspan.code.implementation_check import DEFAULT_LAYERS
from inspan.core.model_store import StoreBusyError, encode_json

CONTRACT = Path(__file__).resolve().parents[1] / 'src/inspan/gui/static/tests/home-contract.json'
SOURCE_CONTRACT = CONTRACT.with_name('source-contract.json')
# The kinds of home-contract.json: `reach` is P3's (lens-contract.json), the lists of the ledger and the history P4's (source-contract.json).
HOME_KINDS = tuple(kind for kind in gui_find.KINDS if kind not in ('reach', *gui_find.LEDGER_KINDS, gui_find.HISTORY_KIND))
RELATIONS = ('implements', 'verifies', 'follows', 'deviates', 'consumes')
COLUMNS = (*LAYERS, *RELATIONS)
MARKS = ('confirmed', 'suggested', 'none')


class Counts:
    """Every number of Home, counted from the record files alone (`Records` reads them as JSON).

    `layers` are the layers Config `implementation.layers` names (the default when it names none). `broken`
    are the IDs of the Nodes a test broke in a way `Records` does not see (a field its counts do not need).
    """

    def __init__(self, store, layers=DEFAULT_LAYERS, broken=()):
        records = Records(store)
        self.nodes = {node_id: node for node_id, node in records.nodes.items() if node_id not in broken}
        self.edges = [edge for edge in records.edges if edge['from'] in self.nodes and edge['to'] in self.nodes]
        self.files, self.layers = records.files, tuple(layers)
        self.active = {node_id for node_id, node in self.nodes.items() if node.get('lifecycle') != 'deprecated'}
        self.resting, self.missing = {}, {}
        for edge in self.edges:
            if edge['type'] != 'related_to' and edge['status'] != 'rejected':
                self.resting.setdefault(edge['to'], set()).add(edge['from'])

    def of_layer(self, layer):
        return {node_id for node_id, node in self.nodes.items() if node['layer'] == layer}

    def statuses(self, node_id, col):
        """The statuses of what connects one Node to one column."""
        if col in LAYERS:
            return {edge['status'] for edge in self.edges
                    if edge['from'] == node_id and edge['to'] != node_id and self.nodes[edge['to']]['layer'] == col
                    and edge['type'] != 'related_to' and edge['status'] != 'rejected'}
        return {binding['status'] for artifact in self.files if not (col in ('implements', 'verifies') and 'condition' in artifact)
                for binding in artifact['bindings'] if binding['nodeId'] == node_id and binding['relation'] == col}

    def expected(self, row, col):
        return (col == 'implements' and row in self.layers) or (col == 'verifies' and row == 'L6')

    def cell(self, row, col):
        found = {'confirmed': set(), 'suggested': set(), 'none': set() if self.expected(row, col) else None}
        for node_id in self.of_layer(row):
            statuses = self.statuses(node_id, col)
            if 'confirmed' in statuses:
                found['confirmed'].add(node_id)
            elif statuses:
                found['suggested'].add(node_id)
            elif found['none'] is not None:
                found['none'].add(node_id)
        return found

    def marks(self, node_id):
        """(isolated, suggested only, missing) of one Node by Core's rules, read from design_overview and design_quality."""
        live = [edge for edge in self.edges if edge['status'] != 'rejected']
        isolated = not any(node_id in (edge['from'], edge['to']) for edge in live)
        between = [edge for edge in live if node_id in (edge['from'], edge['to']) and {edge['from'], edge['to']} <= self.active]
        connected = node_id in self.active and (
            any(edge['status'] == 'confirmed' for edge in between) or
            any(binding['status'] == 'confirmed' for artifact in self.files for binding in artifact['bindings'] if binding['nodeId'] == node_id))
        suggested_only = not connected and any(edge['status'] == 'suggested' for edge in between)
        layer = self.nodes[node_id]['layer']
        missing = [name for name, wanted in (('implements', 'confirmed' not in self.statuses(node_id, 'implements') and layer in self.layers),
                                             ('verifies', not self.statuses(node_id, 'verifies') and layer == 'L6')) if wanted]
        return isolated, suggested_only, missing, connected

    def breaks(self, node_id):
        """The Nodes that rest on `node_id` through confirmed and suggested Edges but related_to, at any depth (the
        Node itself never), that lack what Core expects: the breaks of its downward reach."""
        below, todo = set(), [node_id]
        while todo:
            for found in self.resting.get(todo.pop(), ()):
                if found not in below and found != node_id:
                    below.add(found)
                    todo.append(found)
        for found in below - set(self.missing):
            self.missing[found] = self.marks(found)[2]
        return {found for found in below if self.missing[found]}

    def bar(self, row):
        found = {'confirmed': set(), 'suggested': set(), 'none': set(), 'rest': set()}
        for node_id in self.of_layer(row):
            isolated, suggested_only, _, connected = self.marks(node_id)
            found['none' if isolated else 'suggested' if suggested_only else 'confirmed' if connected else 'rest'].add(node_id)
        return found

    def rules(self):
        """{rule Node ID: the number of files bound to it by deviates} for every Node whose content has appliesTo."""
        return {node_id: sum(any(binding['nodeId'] == node_id and binding['relation'] == 'deviates' for binding in artifact['bindings'])
                             for artifact in self.files)
                for node_id, node in self.nodes.items() if isinstance(node.get('content'), dict) and 'appliesTo' in node['content']}

    def launchers(self, store):
        features = self.of_layer('L6')
        gaps = {node_id for node_id in self.nodes if any(self.marks(node_id)[:3])}
        rules = self.rules()
        return {'features': (len(features - self.cell('L6', 'implements')['confirmed']), len(features)),
                'rules': (sum(count > 0 for count in rules.values()), len(rules)), 'gaps': (len(gaps), None),
                'workflows': (sum(bool(self.breaks(node_id)) for node_id in self.of_layer('L1')), len(self.of_layer('L1'))), 'changes': (len(list((Path(store) / 'changes').glob('*.json'))), None)}


def numbers_that_open_lists(home):
    """(number, the arguments of the list it opens) for every number of a Home answer that opens a list."""
    matrix = home['matrix']
    for row in matrix['rows']:
        if row['key'] == 'broken':
            yield row['records'], {'kind': 'broken'}
            continue
        yield row['nodes'], {'kind': 'nodes', 'row': row['key']}
        for mark in MARKS:
            yield row['bar'][mark], {'kind': 'nodes', 'row': row['key'], 'mark': mark}
        yield row['bar']['suggested'], {'kind': 'suggested', 'row': row['key']}
    for cell in matrix['cells']:
        for mark in MARKS:
            if cell[mark] is not None:
                yield cell[mark], {'kind': 'nodes', 'row': cell['row'], 'col': cell['col'], 'mark': mark}
        if cell['suggested'] is not None:
            yield cell['suggested'], {'kind': 'suggested', 'row': cell['row'], 'col': cell['col']}
    for launcher in home['launchers']:
        for number, opens in ((launcher['number'], launcher['opens']), (launcher['of'], launcher['ofOpens'])):
            if opens and 'kind' in opens:
                yield number, opens


def kind_error(case, found):
    """The error of a kind /api/find does not have: the message of `found` (home-contract.json, lens-contract.json) is the server's,
    and so is source-contract.json's: every contract file names every kind, the four lists of stage P4 among them."""
    errors = json.loads(SOURCE_CONTRACT.read_text(encoding='utf-8'))['errors']
    answer = case.get('/api/find?kind=everything', found['status'])
    case.assertEqual(answer, found['body'])
    case.assertEqual(answer, errors['a kind the list does not have']['body'])


def stock(store):
    """Records beside the five Nodes of tests/fixtures/minimal: every case a cell, a mark or a rule can be in.

    PRD, UX and ARC rest on DOM and FEAT on PRD already (four confirmed Edges).
    """
    for document in (
            node_record('n_goal', 'GOAL-001', 'L0', 'A goal'), node_record('n_goal_alone', 'GOAL-002', 'L0', 'A goal nothing touches'),
            node_record('n_flow_b', 'DOM-050', 'L1', 'A workflow tied by a suggestion'),
            node_record('n_rule_a', 'RULE-001', 'L5', 'Python stays in src', content={'description': 'x', 'appliesTo': ['src/**/*.py', 'web/{a,b}/**']}),
            node_record('n_rule_old', 'RULE-002', 'L5', 'An old rule', lifecycle='deprecated', content={'description': 'x', 'appliesTo': ['src/**']}),
            node_record('n_rule_prose', 'RULE-003', 'L3', 'A rule in prose', content={'description': 'x', 'appliesTo': 'not a glob at all'}),
            node_record('n_feat_b', 'FEAT-050', 'L6', 'A feature with suggested code'), node_record('n_feat_c', 'FEAT-051', 'L6', 'A feature on a stale file'),
            node_record('n_feat_d', 'FEAT-052', 'L6', 'A feature with code and tests'),
            node_record('n_feat_dep', 'FEAT-053', 'L6', 'A deprecated feature', lifecycle='deprecated'),
            edge_record('e_goal', DOM, 'n_goal'), edge_record('e_flow_b', 'n_flow_b', 'n_goal', status='suggested'),
            edge_record('e_feat_ux', FEAT, UX), edge_record('e_feat_arc', FEAT, ARC, status='suggested'),
            edge_record('e_b_prd', 'n_feat_b', PRD, type='implements', status='suggested'), edge_record('e_d_prd', 'n_feat_d', PRD),
            edge_record('e_related', FEAT, ARC, type='related_to'), edge_record('e_related_b', 'n_feat_b', UX, type='related_to', status='suggested'),
            edge_record('e_rejected', 'n_feat_c', PRD, status='rejected'), edge_record('e_dep_prd', 'n_feat_dep', PRD),
            edge_record('e_ux_prd', UX, PRD, type='constrained_by', status='suggested'), edge_record('e_arc_prd', ARC, PRD, type='constrained_by', status='suggested'),
            edge_record('e_rule_ux', 'n_rule_a', UX),
            file_record('a_one', 'src/one.py', [(FEAT, 'implements', 'confirmed'), ('n_rule_a', 'follows', 'confirmed')]),
            file_record('a_two', 'src/two.py', [(FEAT, 'implements', 'suggested'), ('n_rule_a', 'deviates', 'confirmed')]),
            file_record('a_three', 'src/sub/three.py', [('n_feat_b', 'implements', 'suggested'), ('n_rule_a', 'follows', 'suggested', 'u_three'),
                                                        ('n_rule_a', 'deviates', 'confirmed')], units=[('u_three', 'three', 'src.sub.three marker 41')]),
            file_record('a_stale', 'src/old.py', [('n_feat_c', 'implements', 'confirmed'), ('n_feat_c', 'verifies', 'confirmed')], condition='stale'),
            file_record('a_test', 'tests/test_one.py', [(FEAT, 'verifies', 'confirmed'), ('n_feat_c', 'verifies', 'suggested')]),
            file_record('a_dee', 'web/a/d.ts', [('n_feat_d', 'implements', 'confirmed'), ('n_feat_d', 'verifies', 'confirmed', 'u_dee')], units=[('u_dee', 'checkD')]),
            file_record('a_out', 'docs/x.md', [('n_rule_a', 'follows', 'confirmed'), (ARC, 'consumes', 'confirmed')]),
            file_record('a_web', 'web/b/page.ts', []),
            file_record('a_lib', 'src/lib.py', [(UX, 'implements', 'confirmed'), ('n_rule_a', 'implements', 'confirmed')]),
            file_record('a_dep', 'src/dep.py', [('n_rule_old', 'deviates', 'confirmed'), (PRD, 'follows', 'suggested')], condition='dead')):
        put(store, document)


class HomeCase(FocusCase):
    """A copy of tests/fixtures/minimal to add records to, with the two functions of gui_find."""
    maxDiff = None

    def home(self, bulk=None):
        return gui_find.home_payload(self.ctx, bulk, self.bulk_cache if bulk else None)['result']

    def setUp(self):
        super().setUp()
        self.bulk_cache, self.overview = gui_overview.BulkCache(), gui_overview.OverviewCache()

    def list_of(self, bulk=None, **arguments):
        return gui_find.find_list(self.ctx, arguments, self.overview, bulk, self.bulk_cache)['result']

    def sourced_model(self):
        """(bulk, {temporary ID: Node ID}): the ChangeSet of batch b_one makes one Node that cites the document's
        `Rules` part and one that cites nothing, so the document's row of the Overview has an exact and an approximate Node."""
        bulk = self.sources()
        create = lambda name, layer, **more: {'opId': f'op_{name}', 'action': 'create_node', 'tempId': f'tmp:{name}', 'basis': 'source_explicit',  # noqa: E731
                                              'reason': 'batch', **more,
                                              'node': {'layer': layer, 'type': 'note', 'title': f'A {name} Node', 'content': {'description': 'x'}}}
        _, meta = self.commit([create('cited', 'L2', sourceRefs=[f'{self.rules["id"]} the rule']), create('plain', 'L0')], 'prop_review_evidence')
        self.reread()
        return bulk, meta['temporaryIds']

    def every_row(self, **arguments):
        """Every row of a list, read in pages of 7: the pages cover it once, in one order, and `total` is their number."""
        whole = self.list_of(**arguments)
        rows, offset = [], 0
        while True:
            page = self.list_of(**arguments, offset=str(offset), limit='7')
            self.assertEqual((page['total'], page['offset'], page['limit']), (whole['total'], offset, 7), arguments)
            rows += page['rows']
            offset += 7
            if not page['rows']:
                break
            self.assertLessEqual(len(page['rows']), 7)
        self.assertEqual(len(rows), whole['total'], arguments)
        name = lambda row: row['path'] if 'entity' in row else row['id']  # noqa: E731  (a record by its file, a Node or a file by its ID)
        self.assertEqual([name(row) for row in rows[:50]], [name(row) for row in whole['rows']], arguments)
        if not whole['cut']:  # a page of 50 that had to shorten its texts shows the same rows with shorter texts
            self.assertEqual(rows[:50], whole['rows'], arguments)
        return rows

    def assert_numbers_open_lists(self, home):
        """Every number of a Home answer is the `total` of the list it opens."""
        checked = 0
        for number, arguments in numbers_that_open_lists(home):
            self.assertEqual(self.list_of(**arguments)['total'], number, arguments)
            checked += 1
        return checked

    def assert_true_matrix(self, home, counts):
        """The cells, the bars and the marks of the lists equal the counts over the record files."""
        cells = {(cell['row'], cell['col']): cell for cell in home['matrix']['cells']}
        for row in LAYERS:
            for col in COLUMNS:
                counted = counts.cell(row, col)
                self.assertEqual({mark: cells[row, col][mark] for mark in MARKS},
                                 {mark: None if counted[mark] is None else len(counted[mark]) for mark in MARKS}, (row, col))
                for mark in MARKS:
                    if counted[mark]:
                        self.assertEqual({found['id'] for found in self.every_row(kind='nodes', row=row, col=col, mark=mark)}, counted[mark], (row, col, mark))
            head = next(found for found in home['matrix']['rows'] if found['key'] == row)
            bar = counts.bar(row)
            self.assertEqual((head['nodes'], head['bar']), (len(counts.of_layer(row)), {name: len(found) for name, found in bar.items()}), row)
            for mark in MARKS:
                self.assertEqual({found['id'] for found in self.every_row(kind='nodes', row=row, mark=mark)}, bar[mark], (row, mark))

    def assert_gaps_are_the_verdict(self, node_ids):
        """Membership in the three gap lists equals the marks of each Node's Focus answer (one function)."""
        listed = {gap: {row['id'] for row in self.every_row(kind='gaps', gap=gap)} for gap in ('isolated', 'suggested_only', 'missing')}
        every = {row['id'] for row in self.every_row(kind='gaps')}
        for node_id in node_ids:
            verdict = self.focus(node_id)['verdict']
            self.assertEqual((node_id in listed['isolated'], node_id in listed['suggested_only'], node_id in listed['missing']),
                             (verdict['isolated'], verdict['suggestedOnly'], bool(verdict['missing'])), node_id)
            self.assertEqual(node_id in every, verdict['isolated'] or verdict['suggestedOnly'] or bool(verdict['missing']), node_id)


class HomeTests(HomeCase):
    def test_the_home_answer_is_96_cells_and_7_launchers_whatever_the_model(self):
        stores = [self.project, example_copy(self, TODOLIST), broken_project(self, 'missing_title', 'broken_edge')]
        stock(self.project)
        empty = example_copy(self)
        for folder in ('nodes', 'edges'):
            for path in (empty / 'model' / folder).glob('*.json'):
                path.unlink()
        for store in (*stores, empty):
            home = gui_find.home_payload(gui_api.GuiContext(store))['result']
            matrix = home['matrix']
            self.assertEqual((len(matrix['cells']), len(matrix['rows']), len(matrix['columns']), len(home['launchers'])), (96, 8, 12, 7), store)
            self.assertEqual([(cell['row'], cell['col']) for cell in matrix['cells']], [(row, col) for row in (*LAYERS, 'broken') for col in COLUMNS])
            self.assertEqual([row['key'] for row in matrix['rows']], [*LAYERS, 'broken'])
            self.assertEqual(matrix['columns'], list(COLUMNS))
            self.assertEqual([launcher['key'] for launcher in home['launchers']], ['features', 'rules', 'gaps', 'workflows', 'documents', 'changes', 'broken'])
        self.assertEqual({row['nodes'] for row in home['matrix']['rows'][:7]}, {0}, 'the last store has no Node')
        self.assertTrue(all(cell[mark] in (0, None) for cell in home['matrix']['cells'] for mark in MARKS))

    def test_every_number_of_home_is_the_total_of_the_list_it_opens(self):
        stock(self.project)
        self.assertGreater(self.assert_numbers_open_lists(self.home()), 200)
        self.project = example_copy(self, TODOLIST)
        self.reread()
        self.assert_numbers_open_lists(self.home())

    def test_every_number_equals_a_count_over_the_record_files(self):
        stock(self.project)
        home = self.home()
        counts = Counts(self.project)
        self.assert_true_matrix(home, counts)
        cells = {(cell['row'], cell['col']): cell for cell in home['matrix']['cells']}
        # What the fixture was built to show, by hand.
        self.assertEqual((cells['L6', 'implements']['confirmed'], cells['L6', 'implements']['suggested'], cells['L6', 'implements']['none']), (2, 1, 2))
        self.assertEqual((cells['L6', 'verifies']['confirmed'], cells['L6', 'verifies']['suggested'], cells['L6', 'verifies']['none']), (2, 1, 2))
        self.assertEqual((cells['L6', 'L2']['confirmed'], cells['L6', 'L2']['suggested'], cells['L6', 'L2']['none']), (3, 1, None))
        self.assertEqual((cells['L5', 'deviates']['confirmed'], cells['L5', 'follows']['confirmed'], cells['L4', 'consumes']['confirmed']), (2, 1, 1))
        launchers = {launcher['key']: (launcher['number'], launcher['of']) for launcher in home['launchers']}
        self.assertEqual({key: launchers[key] for key in ('features', 'rules', 'gaps', 'workflows', 'changes')}, counts.launchers(self.project))
        # Workflows: DOM-002 has breaks below it (PRD, UX, ARC and the features lack their code); DOM-050 has nothing below it.
        self.assertEqual((launchers['features'], launchers['rules'], launchers['workflows'], launchers['broken']), ((3, 5), (2, 3), (1, 2), (0, None)))

    def test_a_layer_cell_counts_the_nodes_that_rest_on_the_columns_layer(self):
        """Direction: FEAT (L6) is the `from` of an Edge to PRD (L2), so FEAT is in cell (L6, L2), never in (L2, L6)."""
        cells = {(cell['row'], cell['col']): cell for cell in self.home()['matrix']['cells']}
        self.assertEqual((cells['L6', 'L2']['confirmed'], cells['L2', 'L6']['confirmed']), (1, 0))
        self.assertEqual([row['id'] for row in self.list_of(kind='nodes', row='L6', col='L2', mark='confirmed')['rows']], [FEAT])
        self.assertEqual(self.focus(FEAT)['up'][0]['key'], 'L2', 'the side Focus calls up')
        self.edge('e_back', PRD, FEAT, status='suggested')
        self.reread()
        cells = {(cell['row'], cell['col']): cell for cell in self.home()['matrix']['cells']}
        self.assertEqual((cells['L2', 'L6']['confirmed'], cells['L2', 'L6']['suggested'], cells['L6', 'L2']['confirmed']), (0, 1, 1))
        self.edge('e_back_too', PRD, FEAT, type='constrained_by', status='confirmed')
        self.reread()
        cell = next(cell for cell in self.home()['matrix']['cells'] if (cell['row'], cell['col']) == ('L2', 'L6'))
        self.assertEqual((cell['confirmed'], cell['suggested']), (1, 0), 'one confirmed Edge makes the Node confirmed')

    def test_what_is_no_connection_is_in_no_layer_cell(self):
        before = [cell for cell in self.home()['matrix']['cells'] if cell['col'] in LAYERS]
        self.edge('e_related', FEAT, UX, type='related_to', status='confirmed')
        self.edge('e_rejected', FEAT, ARC, status='rejected')
        self.edge('e_self', FEAT, FEAT, status='confirmed')
        self.edge('e_nowhere', FEAT, 'n_nobody_here', status='confirmed')
        self.reread()
        home = self.home()
        self.assertEqual([cell for cell in home['matrix']['cells'] if cell['col'] in LAYERS], before)
        self.assertEqual(home['matrix']['excludedTypes'], ['related_to'])
        self.assertEqual(gui_find.MATRIX_EXCLUDED_TYPES, ('related_to',))
        with patch.object(gui_find, 'MATRIX_EXCLUDED_TYPES', ()):  # the one constant: another choice of excluded types
            self.reread()
            cell = next(cell for cell in self.home()['matrix']['cells'] if (cell['row'], cell['col']) == ('L6', 'L3'))
            self.assertEqual(cell['confirmed'], 1, 'with related_to counted, FEAT rests on UX')

    def test_none_is_counted_only_where_core_expects_the_relation(self):
        stock(self.project)
        home = self.home()
        self.assertEqual(home['matrix']['expects'], {'implements': list(DEFAULT_LAYERS), 'verifies': ['L6']})
        for cell in home['matrix']['cells']:
            expected = cell['row'] in home['matrix']['expects'].get(cell['col'], ())
            self.assertEqual(cell['none'] is not None, expected, (cell['row'], cell['col']))
            if expected:
                head = next(row for row in home['matrix']['rows'] if row['key'] == cell['row'])
                self.assertEqual(cell['confirmed'] + cell['suggested'] + cell['none'], head['nodes'])
        config = json.loads((self.project / 'config.json').read_text(encoding='utf-8'))
        (self.project / 'config.json').write_bytes(encode_json({**config, 'implementation': {'layers': ['L6']}}))
        self.reread()
        home = self.home()
        self.assertEqual(home['matrix']['expects'], {'implements': ['L6'], 'verifies': ['L6']})
        self.assertEqual([(cell['row'], cell['col']) for cell in home['matrix']['cells'] if cell['none'] is not None], [('L6', 'implements'), ('L6', 'verifies')])
        self.assert_true_matrix(home, Counts(self.project, ['L6']))
        self.assert_numbers_open_lists(home)
        with self.assertRaisesRegex(ValueError, 'no cell L5/implements has it'):
            self.list_of(kind='nodes', row='L5', col='implements', mark='none')

    def test_a_file_with_a_condition_is_no_code_or_tests_but_is_still_judged(self):
        stock(self.project)
        cells = {(cell['row'], cell['col']): cell for cell in self.home()['matrix']['cells']}
        # n_feat_c has confirmed implements and verifies on a stale file only, and a suggested verifies on a live one.
        self.assertIn('n_feat_c', {row['id'] for row in self.list_of(kind='nodes', row='L6', col='implements', mark='none')['rows']})
        self.assertIn('n_feat_c', {row['id'] for row in self.list_of(kind='nodes', row='L6', col='verifies', mark='suggested')['rows']})
        row = next(row for row in self.list_of(kind='nodes', row='L6', col='implements', mark='none')['rows'] if row['id'] == 'n_feat_c')
        self.assertEqual(row['why'], {'kind': 'expected', 'relation': 'implements', 'conditioned': 1})
        self.assertEqual(self.focus('n_feat_c')['verdict']['missing'], ['implements'])
        # The dead file's deviates and follows bindings count: rule_scope judges it.
        self.assertEqual((cells['L5', 'deviates']['confirmed'], cells['L2', 'follows']['suggested']), (2, 1))

    def test_the_bar_of_a_row_is_a_partition_by_cores_marks(self):
        stock(self.project)
        self.node('n_tied_to_old', 'L6')
        self.edge('e_to_old', 'n_tied_to_old', 'n_feat_dep', status='confirmed')
        self.reread()
        home = self.home()
        head = next(row for row in home['matrix']['rows'] if row['key'] == 'L6')
        self.assertEqual(head['bar'], {'confirmed': 2, 'suggested': 1, 'none': 1, 'rest': 2})
        self.assertEqual(sum(head['bar'].values()), head['nodes'])
        self.assertEqual({row['id'] for row in self.list_of(kind='nodes', row='L6', mark='none')['rows']}, {'n_feat_c'})
        self.assertEqual({row['id'] for row in self.list_of(kind='nodes', row='L6', mark='suggested')['rows']}, {'n_feat_b'})
        core = self.core()
        self.assertEqual({node['id'] for node in core['relations']['isolated']},
                         {row['id'] for layer in LAYERS for row in self.list_of(kind='nodes', row=layer, mark='none')['rows']})
        self.assertEqual({finding['targetId'] for finding in core['quality']['findings'] if finding['ruleId'] == 'node.suggested_only'},
                         {row['id'] for row in self.list_of(kind='suggested')['rows']})
        self.assert_true_matrix(home, Counts(self.project))

    def test_the_row_of_broken_records_is_neutral_and_its_head_counts_them(self):
        self.project = broken_project(self, 'missing_title', 'broken_edge')
        (self.project / 'model/artifacts').mkdir(exist_ok=True)
        (self.project / 'model/artifacts/a_half.json').write_text('{"id": "a_half"', encoding='utf-8')
        self.reread()
        home = self.home()
        self.assertEqual(home['matrix']['rows'][7], {'key': 'broken', 'nodes': None, 'bar': None, 'records': 3})
        self.assertEqual(home['matrix']['cells'][84:], [{'row': 'broken', 'col': col, 'confirmed': None, 'suggested': None, 'none': None, 'review': None}
                                                        for col in COLUMNS])
        self.assertEqual(home['matrix']['unreadableFiles'], 1)
        self.assertEqual(home['launchers'][6]['number'], 3)
        rows = self.every_row(kind='broken')
        self.assertEqual([row['path'] for row in rows], sorted(row['path'] for row in rows))
        self.assertEqual({(row['entity'], row['cause']) for row in rows}, {('node', 'schema'), ('edge', 'schema'), ('artifact', 'invalid_json')})
        node = next(row for row in rows if row['entity'] == 'node')
        self.assertEqual((node['id'], node['key'], node['layer'], node['why']), (BROKEN_NODE, 'ARC-001', 'L4', {'kind': 'record', 'errors': 1}))
        self.assertEqual(len(rows), len(ModelQuery(self.project).broken))
        # Every other number is counted over what can be read.
        self.assert_numbers_open_lists(home)
        self.assert_true_matrix(home, Counts(self.project, broken={BROKEN_NODE}))
        with self.assertRaises(ValueError):
            self.list_of(kind='nodes', row='broken')

    def test_a_broken_record_that_names_a_text_of_any_length_stays_a_short_row(self):
        for number in range(55):
            (self.project / f'model/nodes/n_wide_{number:02d}.json').write_text(
                json.dumps({'id': f'n_{number:02d}_' + '가' * 100000, 'key': 'K' * 5000, 'layer': 'L' * 3000}), encoding='utf-8')
        self.reread()
        self.assertEqual(self.home()['matrix']['rows'][7]['records'], 55)
        answer = gui_find.find_list(self.ctx, {'kind': 'broken'})
        self.assertLessEqual(len(gui_api.json_body(answer)), 30000)
        rows = answer['result']['rows']
        self.assertEqual({(len(row['id']), row['id'][-1], len(row['key']), row['key'][-1], row['layer']) for row in rows}, {(80, '…', 40, '…', None)})
        self.assertEqual([row['path'] for row in rows], [f'model/nodes/n_wide_{number:02d}.json' for number in range(50)], 'the path is whole: it opens the record')
        self.assertEqual(gui_api.broken_payload(self.ctx, rows[0]['path'])['result']['broken']['path'], rows[0]['path'])

    def test_the_review_entry_of_a_cell_is_what_the_queue_holds_for_the_pair(self):
        stock(self.project)
        self.edge('e_ux_dom_related', UX, PRD, type='related_to', status='suggested')
        self.edge('e_feat_prd_2', 'n_feat_c', PRD, type='verifies', status='suggested')
        self.reread()

        def entries():
            return {(cell['row'], cell['col']): cell['review'] for cell in self.home()['matrix']['cells'] if cell['review']}

        def queue(pair):
            return gui_review.find_payload(self.ctx, 'suggested_edges', pair=pair)['result']

        found = entries()
        self.assertEqual(found['L3', 'L2'], {'suggested': 1, 'related': 1, 'address': '#review/pair/L3-L2'})
        self.assertEqual(found['L6', 'L2'], {'suggested': 2, 'related': 0, 'address': '#review/pair/L6-L2'})
        self.assertNotIn(('L6', 'L3'), found, 'only a related_to Edge is suggested there: the cell does not count it')
        records = Records(self.project)
        for (row, col), entry in found.items():
            listed = queue(f'{row}-{col}')
            self.assertEqual(entry['suggested'] + entry['related'], listed['total'], (row, col))
            self.assertEqual(entry['related'], sum(item['type'] == 'related_to' for item in listed['items']), (row, col))
            self.assertEqual(entry['suggested'], sum(edge['status'] == 'suggested' and edge['type'] != 'related_to' and
                                                     (records.nodes[edge['from']]['layer'], records.nodes[edge['to']]['layer']) == (row, col)
                                                     for edge in records.edges), (row, col))
        self.assertEqual(sum(entry['suggested'] for entry in found.values()),
                         sum(edge['status'] == 'suggested' and edge['type'] != 'related_to' for edge in records.edges))
        # An Edge that is deferred is not in the queue, so it is not in K: the entry and the queue say the same.
        other = gui_api.GuiContext(self.project, edit=True)
        gui_sessions.save_defers(other, {'items': [defer('e_feat_prd_2')]})
        self.assertEqual(entries()['L6', 'L2']['suggested'], 1)
        self.assertEqual(queue('L6-L2')['total'], 1)
        gui_sessions.save_defers(other, {'items': [defer('e_b_prd')]})
        self.assertNotIn(('L6', 'L2'), entries(), 'no Edge of the pair is left in the queue')
        cell = next(cell for cell in self.home()['matrix']['cells'] if (cell['row'], cell['col']) == ('L6', 'L2'))
        self.assertEqual(cell['suggested'], 2, 'the cell still counts the two Nodes: their Edges are suggested in the model')

    def test_the_documents_launcher_counts_the_documents_with_a_section_that_is_not_in_the_model(self):
        # From P4 the launcher counts documents, of every document, and opens their lists (tests/test_gui_source.py holds the lists).
        self.assertEqual(self.home()['launchers'][4], {'key': 'documents', 'number': None, 'of': None, 'opens': {'kind': 'documents'},
                                                       'ofOpens': {'kind': 'documents', 'every': 'true'}, 'unknown': 'no_ledger'})
        self.assertEqual([entry['unknown'] for entry in self.home()['launchers']], [None, None, None, None, 'no_ledger', None, None],
                         'only the documents launcher can be without a number')
        bulk = self.sources()  # a document of three parts (one in batch b_one) and a code file
        from inspan.intake.ledger import decide, ledger_status
        ledger, index = (json.loads(path.read_text(encoding='utf-8')) for path in bulk)
        other = next(section for section in index['sections'] if section['headingPath'][-1:] == ['Other'])
        ledger = decide(ledger, index, other['id'], 'deferred', reason='later', actor='test-human')
        ledger = decide(ledger, index, self.code['id'], 'excluded', reason='generated code', actor='test-human')
        self.ledger_path.write_bytes(encode_json(ledger))
        progress = ledger_status(ledger, index, project=self.project, summary=True)['progress']
        self.assertEqual({name: progress[name] for name in ('total', 'pending', 'batched', 'reflected', 'reference', 'excluded', 'deferred')},
                         {'total': 4, 'pending': 1, 'batched': 1, 'reflected': 0, 'reference': 0, 'excluded': 1, 'deferred': 1}, 'what `bulk status` prints')
        launcher = self.home(bulk)['launchers'][4]
        self.assertEqual((launcher['number'], launcher['of'], launcher['unknown']), (1, 2, None),
                         'the document has parts that wait, are in a batch or were put off; the code file was decided')
        self.assertEqual((self.list_of(bulk, kind='documents')['total'], self.list_of(bulk, kind='documents', every='true')['total']), (1, 2))
        self.assertEqual(gui_find.OPEN_SECTION_STATES, ('pending', 'batched', 'deferred'))
        with patch.object(gui_find, 'OPEN_SECTION_STATES', ('excluded',)):  # the one place of the definition
            self.reread()
            self.assertEqual(self.home(bulk)['launchers'][4]['number'], 1, 'the code file is the one document with an excluded part')
            self.assertEqual([row['path'] for row in self.list_of(bulk, kind='documents')['rows']], ['src/cart.ts'])
        self.reread()
        self.commit([self.link('op_cited', UX, PRD)], 'prop_review_evidence')  # the Proposal of the batch is applied: its part is in the model
        self.reread()
        launcher = self.home(bulk)['launchers'][4]
        self.assertEqual((launcher['number'], launcher['of']), (1, 2), 'two parts of the document are still open')
        self.assertEqual(ledger_status(ledger, index, project=self.project, summary=True)['progress']['reflected'], 1)
        # The ledger alone changes (the parts are decided, the model is the same snapshot): the number follows on the next request of the same server.
        generation = self.ctx.cache.generation
        for section in ledger_status(ledger, index, project=self.project)['sections']:
            if section['state'] in ('pending', 'deferred'):
                ledger = decide(ledger, index, section['id'], 'excluded', reason='not design', actor='test-human')
        self.ledger_path.write_bytes(encode_json(ledger))
        launcher = self.home(bulk)['launchers'][4]
        self.assertEqual((launcher['number'], launcher['of'], self.ctx.cache.generation), (0, 2, generation), 'no part of the document is open any more')
        for broken in (b'{not json', b'[]', b'{"sections": 5}'):
            self.index_path.write_bytes(broken)
            launcher = self.home(bulk)['launchers'][4]
            self.assertEqual((launcher['number'], launcher['of'], launcher['unknown']), (None, None, 'ledger_unreadable'), broken)
        self.index_path.unlink()
        self.assertEqual(self.home(bulk)['launchers'][4]['unknown'], 'ledger_unreadable')
        self.assertEqual(len(self.home(bulk)['matrix']['cells']), 96, 'Home answers whatever the ledger is')

    def test_the_changes_launcher_counts_the_changeset_records(self):
        self.assertEqual(self.home()['launchers'][5]['number'], 1, 'the fixture has one ChangeSet')
        self.commit([self.link('op_one', UX, PRD)], 'prop_home_one')
        self.commit([self.link('op_two', ARC, PRD)], 'prop_home_two')
        self.reread()
        launcher = self.home()['launchers'][5]
        self.assertEqual((launcher['number'], launcher['of'], launcher['opens']), (3, None, {'kind': 'changes'}))
        self.assertEqual(launcher['number'], len(list((self.project / 'changes').glob('*.json'))))
        self.assertEqual(launcher['number'], self.list_of(kind='changes')['total'], 'the list it opens (tests/test_gui_history.py holds it)')
        self.assertEqual(launcher['number'], gui_api.history_list(self.ctx)['result']['total'], 'what `log` prints while every apply committed')


class ListTests(HomeCase):
    def setUp(self):
        super().setUp()
        stock(self.project)

    def requests(self):
        """The arguments of one list of every kind and of every way a kind is narrowed."""
        found = [{'kind': 'nodes'}, {'kind': 'features'}, {'kind': 'features', 'code': 'unconfirmed'}, {'kind': 'features', 'code': 'confirmed'},
                 {'kind': 'rules'}, {'kind': 'rules', 'judgement': 'deviates'}, {'kind': 'gaps'}, {'kind': 'workflows'}, {'kind': 'suggested'},
                 {'kind': 'broken'}, {'kind': 'files', 'rule': FEAT}]
        found += [{'kind': 'gaps', 'gap': gap} for gap in gui_find.GAPS]
        found += [{'kind': 'files', 'rule': 'n_rule_a', **({'judgement': judgement} if judgement else {})} for judgement in (None, *gui_find.FILE_JUDGEMENTS)]
        found += [{'kind': 'ids', 'item': item} for item in gui_find.ITEMS if item not in gui_find.ITEM_ARGS]
        found += [arguments for _, arguments in numbers_that_open_lists(self.home()) if arguments['kind'] in HOME_KINDS]  # P4's: tests/test_gui_source.py
        return found

    def test_the_pages_of_every_list_cover_it_once_in_a_fixed_order(self):
        seen = set()
        for arguments in self.requests():
            rows = self.every_row(**arguments)
            kind = arguments['kind']
            seen.add(kind)
            if kind == 'files':
                order = [(row['path'], row['id']) for row in rows]
            elif kind == 'broken':
                order = [row['path'] for row in rows]
            else:
                order = [(row['layer'], row['key'], row['id']) for row in rows]
            self.assertEqual(order, sorted(order), arguments)
            if arguments.get('item') not in gui_find.FINDING_ITEMS:
                self.assertEqual(len(order), len(set(order)), f'a row twice: {arguments}')
            self.assertEqual(rows, self.every_row(**arguments), 'the same rows when asked again')
        self.assertEqual(seen, set(HOME_KINDS), 'the lists of the reach are held by tests/test_gui_reach.py')
        far = self.list_of(kind='nodes', offset='1000000000')
        self.assertEqual((far['rows'], far['total'], far['offset']), ([], 15, 10 ** 9))
        # Order is by code point, whatever the locale: an upper case letter before a lower case one, Korean after both.
        for number, name in enumerate(('가', 'a', 'Z', 'b', '_')):
            put(self.project, file_record(f'a_order_{number}', f'src/{name}.py', []))
        put(self.project, node_record('n_flow_z', 'Z-001', 'L1', 'Last by key'))
        put(self.project, node_record('n_flow_A', 'DOM-0500', 'L1', 'Between by key'))
        self.reread()
        self.assertEqual([row['path'] for row in self.list_of(kind='files', rule='n_rule_a')['rows'] if row['id'].startswith('a_order')],
                         ['src/Z.py', 'src/_.py', 'src/a.py', 'src/b.py', 'src/가.py'])
        self.assertEqual([row['key'] for row in self.list_of(kind='workflows')['rows']], ['DOM-002', 'DOM-050', 'DOM-0500', 'Z-001'])

    def test_a_page_too_large_is_cut_in_the_steps_of_the_contract_and_is_never_over_the_cap(self):
        for number in range(60):
            put(self.project, node_record(f'n_wide_{number:02d}', f'WIDE-{number:03d}', 'L1', '긴 제목 ' * 40))
        self.reread()
        whole = gui_find.find_list(self.ctx, {'kind': 'workflows'})
        self.assertIsNone(whole['result']['cut'], 'a page that fits is whole')
        fits, seen = len(gui_api.json_body(whole)) + gui_focus.ELAPSED_ROOM, []
        for most in range(fits, 0, -200):
            with patch.object(gui_find, 'LIST_BYTES', most):
                try:
                    answer = gui_find.find_list(self.ctx, {'kind': 'workflows'})
                except RuntimeError:
                    break
            self.assertLessEqual(len(gui_api.json_body(answer)), most, 'never more than the cap')
            result = answer['result']
            if result['cut'] not in seen:
                seen.append(result['cut'])
            self.assertEqual((len(result['rows']), result['total'], [row['id'] for row in result['rows']]),
                             (50, 62, [row['id'] for row in whole['result']['rows']]), 'no row and no number is given up')
            if result['cut']:
                self.assertEqual({len(row['title']) for row in result['rows'][2:]}, {result['cut']['chars']})
                self.assertEqual({row['title'][-1] for row in result['rows'][2:]}, {'…'}, 'a cut title keeps its start')
        self.assertEqual(seen, [None, *({'chars': chars} for chars in gui_focus.CUT_CHARS)], 'the steps come in the order of the contract')
        # `gui.elapsedMs` is known only after the page was sized: the page is whole only when the room for its digits is free too.
        warm = gui_find.find_list(self.ctx, {'kind': 'workflows'})  # not `whole`: the first answer of a snapshot says `cached: false`, one byte more
        size = len(gui_api.json_body({**warm, 'gui': {**warm['gui'], 'elapsedMs': 0.0}}))
        for most, cut in ((size + gui_focus.ELAPSED_ROOM, None), (size + gui_focus.ELAPSED_ROOM - 1, {'chars': gui_focus.CUT_CHARS[0]})):
            with patch.object(gui_find, 'LIST_BYTES', most):
                self.assertEqual(gui_find.find_list(self.ctx, {'kind': 'workflows'})['result']['cut'], cut, most - size)
        with patch.object(gui_find, 'LIST_BYTES', 2000):
            with self.assertRaisesRegex(RuntimeError, 'a page of workflows with its texts cut is over 2000 bytes'):
                gui_find.find_list(self.ctx, {'kind': 'workflows'})

    def test_every_row_says_why_it_is_in_the_list(self):
        whys = {}
        for arguments in self.requests():
            for row in self.every_row(**arguments):
                self.assertIn('why', row, arguments)
                whys.setdefault(arguments['kind'], set()).add(row['why']['kind'])
        self.assertEqual(whys, {'nodes': {'layer', 'marks', 'edges', 'bindings', 'expected'}, 'features': {'bindings'}, 'rules': {'scope'},
                                'files': {'glob', 'bound'}, 'gaps': {'marks'}, 'workflows': {'layer', 'breaks'}, 'suggested': {'marks', 'edges', 'bindings'},
                                'ids': {'item', 'finding'}})
        feat = next(row for row in self.list_of(kind='nodes', row='L6', col='L2', mark='confirmed')['rows'] if row['id'] == FEAT)
        self.assertEqual(feat['why'], {'kind': 'edges', 'confirmed': 1, 'suggested': 0,
                                       'via': {'edgeId': 'e_004', 'type': 'implements', 'status': 'confirmed', 'node': {'id': PRD, 'key': 'PRD-003', 'layer': 'L2'}}})
        code = next(row for row in self.list_of(kind='features')['rows'] if row['id'] == FEAT)
        self.assertEqual(code['why'], {'kind': 'bindings', 'relation': 'implements', 'confirmed': 1, 'suggested': 1, 'conditioned': 0,
                                       'via': {'id': 'a_one', 'path': 'src/one.py', 'unit': None, 'status': 'confirmed'}})
        tested = next(row for row in self.list_of(kind='nodes', row='L6', col='verifies', mark='confirmed')['rows'] if row['id'] == 'n_feat_d')
        self.assertEqual(tested['why']['via'], {'id': 'a_dee', 'path': 'web/a/d.ts', 'unit': 'checkD', 'status': 'confirmed'})
        without = next(row for row in self.list_of(kind='features')['rows'] if row['id'] == 'n_feat_dep')
        self.assertEqual(without['why'], {'kind': 'bindings', 'relation': 'implements', 'confirmed': 0, 'suggested': 0, 'conditioned': 0, 'via': None})
        # Code is named by path and unit name only. One bound unit of the fixture has a locator (where in the file it is):
        # no list carries its text under whatever name, and the file row of the rule names the unit by its name.
        self.assertEqual(ModelQuery(self.project).artifacts['a_three']['units'][0]['locator'], 'src.sub.three marker 41', 'the model holds the locator')
        text = json.dumps([self.list_of(**arguments) for arguments in self.requests()])
        for word in ('locator', 'marker 41', '"line"', 'reason', 'content', 'byteHash'):
            self.assertNotIn(word, text)
        named = [binding['unit'] for row in self.list_of(kind='files', rule='n_rule_a')['rows'] if row['id'] == 'a_three' for binding in row['bindings']]
        self.assertEqual(named, ['three', None])
        # Of several Edges into the layer the one named is the first in the row order of Focus:
        # a confirmed Edge before a suggested one, then the key of the Node at the other end.
        cell = lambda: next(row['why'] for row in self.list_of(kind='nodes', row='L6', col='L2', mark='confirmed')['rows'] if row['id'] == 'n_feat_d')  # noqa: E731
        put(self.project, node_record('n_prd_a', 'PRD-001', 'L2', 'A requirement before the others by key'))
        put(self.project, edge_record('e_d_first', 'n_feat_d', 'n_prd_a', status='suggested'))
        self.reread()
        self.assertEqual((cell()['confirmed'], cell()['suggested'], cell()['via']['edgeId'], cell()['via']['status']), (1, 1, 'e_d_prd', 'confirmed'))
        put(self.project, node_record('n_prd_b', 'PRD-002', 'L2', 'A requirement between the others by key'))
        put(self.project, edge_record('e_d_second', 'n_feat_d', 'n_prd_b'))
        self.reread()
        self.assertEqual((cell()['confirmed'], cell()['suggested'], cell()['via']['edgeId'], cell()['via']['node']['key']), (2, 1, 'e_d_second', 'PRD-002'))

    def test_node_rows_carry_the_node_and_the_marks_of_its_focus_answer(self):
        nodes = ModelQuery(self.project).nodes
        rows = self.every_row(kind='nodes')
        self.assertEqual(len(rows), len(nodes))
        for row in rows:
            node, verdict = nodes[row['id']], self.focus(row['id'])['verdict']
            self.assertEqual({key: row[key] for key in ('id', 'key', 'title', 'layer', 'type', 'lifecycle')},
                             {key: node[key] for key in ('id', 'key', 'title', 'layer', 'type', 'lifecycle')})
            self.assertEqual(row['marks'], {'isolated': verdict['isolated'], 'suggestedOnly': verdict['suggestedOnly'], 'missing': verdict['missing']})
            self.assertEqual(set(row), {'id', 'key', 'title', 'layer', 'type', 'lifecycle', 'standing', 'marks', 'why'})
        self.assertEqual([row['id'] for row in self.list_of(kind='nodes', row='L2')['rows']], [PRD])

    def test_membership_in_the_gap_lists_equals_the_marks_of_focus_for_every_node(self):
        self.assert_gaps_are_the_verdict(ModelQuery(self.project).nodes)
        counts = Counts(self.project)
        for node_id in counts.nodes:
            isolated, suggested_only, missing, _ = counts.marks(node_id)
            verdict = self.focus(node_id)['verdict']
            self.assertEqual((verdict['isolated'], verdict['suggestedOnly'], verdict['missing']), (isolated, suggested_only, missing), node_id)
        self.assertEqual({row['id'] for row in self.list_of(kind='gaps', gap='isolated')['rows']}, {'n_goal_alone', 'n_feat_c', 'n_rule_old', 'n_rule_prose'})
        self.assertEqual({row['id'] for row in self.list_of(kind='gaps', gap='suggested_only')['rows']}, {'n_flow_b', 'n_feat_b'})
        # A feature whose only gap is its tests is in the list of what is missing and in no other.
        put(self.project, node_record('n_feat_e', 'FEAT-054', 'L6', 'A feature with code and no tests'))
        put(self.project, edge_record('e_e_prd', 'n_feat_e', PRD))
        put(self.project, file_record('a_code_e', 'src/e.py', [('n_feat_e', 'implements', 'confirmed')]))
        self.reread()
        self.assertEqual(self.focus('n_feat_e')['verdict']['missing'], ['verifies'])
        self.assertEqual([gap for gap in gui_find.GAPS if 'n_feat_e' in {row['id'] for row in self.every_row(kind='gaps', gap=gap)}], ['missing'])
        self.assert_gaps_are_the_verdict(ModelQuery(self.project).nodes)
        self.project = example_copy(self, TODOLIST)
        self.reread()
        self.assert_gaps_are_the_verdict(ModelQuery(self.project).nodes)

    def test_suggested_is_the_list_of_mark_suggested_with_the_review_entry_of_each_node(self):
        for arguments in ({'row': 'L6'}, {'row': 'L6', 'col': 'L2'}, {'row': 'L6', 'col': 'implements'}, {'row': 'L1', 'col': 'L0'}, {'row': 'L3', 'col': 'L2'}):
            suggested = self.every_row(kind='suggested', **arguments)
            marked = self.every_row(kind='nodes', mark='suggested', **arguments)
            self.assertTrue(suggested, arguments)
            self.assertEqual([{key: value for key, value in row.items() if key != 'review'} for row in suggested], marked, arguments)
            for row in suggested:
                self.assertEqual(row['review'], self.focus(row['id'])['review'], row['id'])
        self.assertEqual({row['id'] for row in self.list_of(kind='suggested')['rows']}, {'n_flow_b', 'n_feat_b'})
        self.assertEqual(self.list_of(kind='suggested', row='L6', col='implements')['rows'][0]['review'], {'address': '#review/node/n_feat_b', 'suggested': 2})

    def test_a_rules_judgement_counts_are_files_for_rule_and_its_numbers_open_the_files(self):
        rows = {row['id']: row for row in self.every_row(kind='rules')}
        listed = rule_scope.list_rules(self.project)
        self.assertEqual(list(rows), [rule['nodeId'] for rule in sorted(listed['rules'], key=lambda rule: (rule['layer'], rule['key'], rule['nodeId']))])
        self.assertEqual(set(rows), {'n_rule_a', 'n_rule_old', 'n_rule_prose'})
        for node_id, row in rows.items():
            core = rule_scope.files_for_rule(self.project, node_id)
            self.assertEqual((row['coverage'], row['status']), (core['coverage'], core['status']), node_id)
            self.assertEqual(row['why'], {'kind': 'scope', 'patterns': len(core['patterns']), 'issues': len(core['scopeIssues']),
                                          'deviating': sum(any(binding['relation'] == 'deviates' for binding in found['bindings'])
                                                           for found in (*core['files'], *core['boundOutsideScope']))}, node_id)
            for judgement, field in ((None, 'inScope'), ('follows', 'follows'), ('deviates', 'deviates'), ('mixed', 'mixed'), ('linked', 'linked'),
                                     ('unjudged', 'unjudged'), ('outside', 'boundOutsideScope')):
                files = self.every_row(kind='files', rule=node_id, **({'judgement': judgement} if judgement else {}))
                self.assertEqual(len(files), core['coverage'][field], (node_id, judgement))
                wanted = core['boundOutsideScope'] if judgement == 'outside' else [found for found in core['files'] if judgement in (None, found['judgement'])]
                self.assertEqual([(found['id'], found['path'], found['judgement']) for found in files],
                                 [(found['artifactId'], found['path'], found['judgement']) for found in wanted], (node_id, judgement))
        self.assertEqual(rows['n_rule_a']['coverage'], {'inScope': 8, 'judged': 3, 'follows': 1, 'deviates': 1, 'mixed': 1, 'linked': 1, 'unjudged': 4,
                                                        'boundOutsideScope': 1})
        self.assertEqual([row['id'] for row in self.list_of(kind='rules', judgement='deviates')['rows']], ['n_rule_a', 'n_rule_old'])
        mixed = self.list_of(kind='files', rule='n_rule_a', judgement='mixed')['rows'][0]
        self.assertEqual(mixed, {'id': 'a_three', 'path': 'src/sub/three.py', 'judgement': 'mixed', 'condition': None,
                                 'bindings': [{'relation': 'follows', 'status': 'suggested', 'unit': 'three'},
                                              {'relation': 'deviates', 'status': 'confirmed', 'unit': None}],
                                 'bindingTotal': 2, 'why': {'kind': 'glob', 'matched': ['src/**/*.py'], 'matchedTotal': 1}})
        outside = self.list_of(kind='files', rule='n_rule_a', judgement='outside')['rows']
        self.assertEqual([(row['path'], row['why']) for row in outside], [('docs/x.md', {'kind': 'bound'})])
        self.assertEqual([row['condition'] for row in self.list_of(kind='files', rule='n_rule_old', judgement='outside')['rows']], ['dead'])
        self.assertEqual(self.list_of(kind='files', rule=FEAT)['total'], 0, 'a Node without appliesTo governs nothing')
        self.assertEqual(self.list_of(kind='files', rule=FEAT, judgement='outside')['total'], 3)

    def test_every_command_a_list_head_names_prints_the_lists_number(self):
        (self.project / 'model/edges/e_half.json').write_text('{"id": ', encoding='utf-8')  # a broken record: `repair --check` lists it
        self.reread()
        self.assertEqual(self.list_of(kind='rules')['head'], {'title': 'rules.all', 'cli': None, 'field': None, 'subject': None},
                         'Core refuses the model: `rules` prints an error')
        named = {'broken.all ': self.list_of(kind='broken')}
        (self.project / 'model/edges/e_half.json').unlink()
        self.reread()
        for arguments in self.requests():
            found = self.list_of(**arguments)
            title = found['head']['title']
            self.assertEqual(title.split('.')[0], arguments['kind'])
            self.assertEqual(found['head']['cli'] is None, found['head']['field'] is None, title)
            if found['head']['cli']:
                named.setdefault(f'{title} {arguments.get("row") or arguments.get("rule") or ""}', found)
        self.assertEqual({name.split(' ')[0] for name in named},
                         {'nodes.all', 'nodes.layer', 'features.all', 'workflows.all', 'rules.all', 'broken.all', 'ids.quality', 'ids.findings',
                          'files.all', *(f'files.{judgement}' for judgement in gui_find.FILE_JUDGEMENTS)})
        for name, found in named.items():
            if name.startswith('broken.all'):
                (self.project / 'model/edges/e_half.json').write_text('{"id": ', encoding='utf-8')
            words = shlex.split(found['head']['cli'])
            self.assertEqual(words[-2:], ['--project', str(self.app)], name)
            self.assertEqual(found['head']['cli'], self.ctx.cli(*words[1:-2]), 'built by the one place that makes command lines')
            printed = subprocess.run([*CLI, *words[1:]], capture_output=True, text=True, encoding='utf-8')
            value = json.loads(printed.stdout)
            for part in found['head']['field'].split('.'):
                value = value[part]
            self.assertEqual(len(value) if isinstance(value, list) else value, found['total'], (name, found['head']))
            if name.startswith('broken.all'):
                (self.project / 'model/edges/e_half.json').unlink()
        self.assertEqual(named['broken.all ']['total'], 1)

    def test_the_broken_list_names_the_repair_check_only_when_it_lists_exactly_these_records(self):
        check = lambda: json.loads(subprocess.run([*CLI, 'repair', '--check', '--project', str(self.app)],  # noqa: E731
                                                  capture_output=True, text=True, encoding='utf-8').stdout)['records']
        command = self.ctx.cli('repair', '--check')
        self.assertEqual(self.list_of(kind='broken')['head'], {'title': 'broken.all', 'cli': None, 'field': None, 'subject': None},
                         'a store that validates: the server did not run the check, so it names no command')
        made = self.commit([{'opId': 'op_new', 'action': 'create_node', 'tempId': 'tmp:new', 'basis': 'user_explicit', 'reason': 'fixture',
                             'node': {'layer': 'L0', 'type': 'note', 'title': 'A Node Core wrote', 'content': {'description': 'x'}}}],
                           'prop_home_new')[1]['temporaryIds']
        (self.project / 'model/edges/e_half.json').write_text('{"id": ', encoding='utf-8')
        self.reread()
        found = self.list_of(kind='broken')
        self.assertEqual((found['total'], found['head'], len(check())), (1, {'title': 'broken.all', 'cli': command, 'field': 'records', 'subject': None}, 1))
        (self.project / f'model/nodes/{made["tmp:new"]}.json').unlink()  # deleted by hand: no broken record, and none in the check
        self.reread()
        found = self.list_of(kind='broken')
        self.assertEqual((found['total'], found['head'], len(check())), (1, {'title': 'broken.all', 'cli': command, 'field': 'records', 'subject': None}, 1))
        artifact = sorted((self.project / 'model/artifacts').glob('*.json'))[0]
        (self.project / 'model/artifacts/copy.json').write_bytes(artifact.read_bytes())  # a duplicate-id Artifact: out of the check's scope
        self.reread()
        found = self.list_of(kind='broken')
        self.assertEqual((found['total'], found['head'], len(check())), (3, {'title': 'broken.all', 'cli': None, 'field': None, 'subject': None}, 1),
                         'the command would print another number: none is named')

    def test_the_items_of_the_overview_list_what_the_overview_counts(self):
        self.node('n_spec_tested', 'L6')
        self.file('a_spec_test', 'tests/test_spec.py', ('n_spec_tested', 'verifies', 'confirmed'))
        self.edge('e_blank', 'n_spec_tested', PRD, status='confirmed', reason='  ')
        self.reread()
        data = self.overview.display(self.ctx, design_overview.options())[0]
        implementation, features = data['implementation'], data['traces']['features']
        warnings = [finding for finding in data['quality']['findings'] if finding['severity'] == 'warning']
        shown = {'noTests': len([feature for feature in features if not feature['verifies']]),
                 'noRun': len([feature for feature in features if feature['verifies'] and not feature['latestTestRun']]), 'badRuns': 0, 'runsUnchecked': 0,
                 'noCode': len([node for node in implementation['nodes'] if node['implementationLayer'] and not node['implements']]),
                 'isolated': data['checks']['isolatedNodes'], 'quality': len(warnings),
                 'findings': data['checks']['qualityFindings']['warning'] + data['checks']['qualityFindings']['info'],
                 'withoutSchema': data['checks']['nodesWithoutContentSchema']}
        self.assertEqual(shown['noTests'], len([node for node in implementation['nodes'] if node['layer'] == 'L6' and not node['verifies']]),
                         'the implementation card counts the same Nodes')
        for item, number in shown.items():
            rows = self.every_row(kind='ids', item=item)
            self.assertEqual(len(rows), number, item)
        self.assertGreater(min(shown[item] for item in ('noTests', 'noRun', 'noCode', 'isolated', 'quality', 'findings', 'withoutSchema')), 0)
        self.assertEqual({row['id'] for row in self.list_of(kind='ids', item='isolated')['rows']},
                         {row['id'] for row in self.list_of(kind='gaps', gap='isolated')['rows']})
        self.assertEqual({row['id'] for row in self.list_of(kind='ids', item='noRun')['rows']}, {FEAT, 'n_feat_c', 'n_feat_d', 'n_spec_tested'})
        self.assertGreater(shown['findings'], shown['quality'], 'the fixture has findings that are no warning')
        blank = [row for row in self.list_of(kind='ids', item='quality')['rows'] if row['why']['rule'] == 'edge.reason_blank']
        self.assertEqual([(row['why'], row['id']) for row in blank], [({'kind': 'finding', 'rule': 'edge.reason_blank', 'nodes': 2}, min('n_spec_tested', PRD))])
        self.assertEqual(sorted(gui_find.overview_items(data)), sorted(item for item in gui_find.ITEMS if item not in gui_find.ITEM_ARGS))

    def test_the_items_the_page_counts_are_the_cases_of_the_contract(self):
        # The cases gui_find.overview_items is held to (home-contract.json `items`): the count GET /api/overview gives
        # beside an item and the total of the list of kind `ids` it opens come from that one rule.
        cases = json.loads(CONTRACT.read_text(encoding='utf-8'))['items']
        seen = set()
        for case in cases['cases']:
            more = case.get('figures', {})
            figures = {'traces': {'features': case['features']},
                       'implementation': {'testRuns': {} if case['checked'] else None, 'nodes': more.get('implementation', {}).get('nodes', [])},
                       'relations': more.get('relations', {'isolated': []}), 'contentSchemas': more.get('contentSchemas', {'nodes': []}),
                       'quality': more.get('quality', {'findings': []}), 'conflicts': more.get('conflicts', {'nodes': []})}
            found = gui_find.overview_items(figures)
            self.assertEqual({item: [entry['id'] for entry in found[item]] for item in case['ids']}, case['ids'], case['name'])
            self.assertEqual({item: [finding['ruleId'] for finding in found[item]] for item in case.get('findings', {})}, case.get('findings', {}), case['name'])
            seen.update(case['ids'], case.get('findings', {}))
        self.assertEqual(sorted(seen), sorted(item for item in gui_find.ITEMS if item not in gui_find.ITEM_ARGS), 'every item of the figures has a case')
        self.assertTrue(cases['documents'] and cases['changes'])
        for case in cases['documents']:
            source = next(file for file in case['map']['files'] if file['fileId'] == case['file'])
            self.assertEqual(dict(gui_find.document_nodes(source, case['map']['nodes'])), case['ids'], case['name'])
            for layer in LAYERS:
                self.assertEqual(sorted(node_id for node_id, _ in gui_find.document_nodes(source, case['map']['nodes'], layer)),
                                 sorted(case['rows'].get(layer, [])), (case['name'], layer))
        for case in cases['changes']:
            trigger, changed = gui_find.changed_ids(case['change'])
            self.assertEqual((trigger, [node_id for node_id in changed if node_id in case['known']]), (case['trigger'], case['ids']), case['name'])

    def test_a_document_row_and_a_changeset_of_the_overview_list_their_nodes(self):
        bulk, made = self.sourced_model()
        data, _ = gui_overview.bulk_source_map(self.ctx, bulk, self.bulk_cache)
        files = [file for file in data['files'] if file['exactNodeIds'] or file['approxNodeIds']]
        self.assertEqual([(file['path'], file['exactNodeIds'], file['approxNodeIds']) for file in files],
                         [('NOTES.md', [made['tmp:cited']], [made['tmp:plain']])])
        for file in files:
            shown = [node_id for node_id in (*file['exactNodeIds'], *file['approxNodeIds']) if node_id in data['nodes']]  # the Nodes of the model the document names
            rows = self.every_row(bulk=bulk, kind='ids', item='document', file=file['fileId'])
            self.assertEqual(sorted(row['id'] for row in rows), sorted(shown), file['path'])
            self.assertEqual([(row['layer'], row['id']) for row in rows], [('L0', made['tmp:plain']), ('L2', made['tmp:cited'])], 'by layer, key, ID as every list of Nodes')
            self.assertEqual({row['id']: row['why'] for row in rows},
                             {node_id: {'kind': 'source', 'exact': node_id in file['exactNodeIds']} for node_id in shown})
            for layer in LAYERS:
                pill = [node_id for node_id in shown if data['nodes'][node_id]['layer'] == layer]
                rows = self.list_of(bulk=bulk, kind='ids', item='document', file=file['fileId'], row=layer)['rows']
                self.assertEqual(sorted(row['id'] for row in rows), sorted(pill))
        with self.assertRaisesRegex(KeyError, 'unknown file f_nobody_here'):
            self.list_of(bulk=bulk, kind='ids', item='document', file='f_nobody_here')
        with self.assertRaisesRegex(ValueError, 'needs a server started with --ledger'):
            self.list_of(kind='ids', item='document', file=files[0]['fileId'])
        for hostile in ('../ledger', 'f_abc/..', 'f abc', 'f_' + 'a' * 5000, 'f_' + 'a' * 79, 'ab'):
            with self.assertRaisesRegex(ValueError, 'file must be a file ID of the source map', msg=hostile[:20]):
                self.list_of(bulk=bulk, kind='ids', item='document', file=hostile)
        with self.assertRaisesRegex(KeyError, 'unknown file f_a{78}$'):  # 80 characters are of the pattern, 81 (above) are not
            self.list_of(bulk=bulk, kind='ids', item='document', file='f_' + 'a' * 78)
        # A ChangeSet: its trigger Node first in the page's list, then the Nodes of its operations that the model still has.
        history = gui_api.history_list(self.ctx)['result']['items']
        ordered = False
        for item in history:
            trigger = item['trigger'] if item['trigger'].get('entity') == 'node' else {}
            changed = {node_id for node_id in [trigger.get('targetId'), *(op['targetId'] for op in item['operations'] if op['entity'] == 'node')]
                       if node_id in ModelQuery(self.project).nodes}  # gui_find.changed_ids: the trigger, then the operations
            rows = self.every_row(kind='ids', item='change', change=item['changeSetId'])
            self.assertEqual({row['id'] for row in rows}, changed, item['changeSetId'])
            if made['tmp:plain'] in changed:  # the ChangeSet that made two Nodes: by layer, key, ID as every list of Nodes
                self.assertEqual([(row['layer'], row['id']) for row in rows], [('L0', made['tmp:plain']), ('L2', made['tmp:cited'])])
                ordered = True
            self.assertEqual({row['why']['trigger'] for row in rows if row['id'] != trigger.get('targetId')} - {False}, set())
        self.assertTrue(ordered, 'the ChangeSet of two Nodes was listed')
        from inspan.core.history import HistoryError
        with self.assertRaisesRegex(HistoryError, 'unknown ChangeSet: cs_nobody_here'):
            self.list_of(kind='ids', item='change', change='cs_nobody_here')

    def test_the_head_names_the_rule_of_a_files_list_and_the_document_of_a_document_list(self):
        # A list opened by an address knows its rule or its document by an ID alone: the head carries the name to show.
        nodes = ModelQuery(self.project).nodes
        for node_id in ('n_rule_a', 'n_rule_prose', FEAT):  # a rule, a rule whose scope is no glob, a Node that declares no scope
            for judgement in (None, *gui_find.FILE_JUDGEMENTS):
                arguments = {'kind': 'files', 'rule': node_id, **({'judgement': judgement} if judgement else {})}
                for offset in ('0', '50'):  # also on a page past the end
                    node = nodes[node_id]
                    self.assertEqual(self.list_of(**arguments, offset=offset)['head']['subject'],
                                     {'kind': 'node', 'id': node_id, 'key': node['key'], 'title': node['title'], 'layer': node['layer']}, arguments)
        for arguments in self.requests():
            if arguments['kind'] != 'files':
                self.assertIsNone(self.list_of(**arguments)['head']['subject'], arguments)
        bulk, _ = self.sourced_model()
        data, _ = gui_overview.bulk_source_map(self.ctx, bulk, self.bulk_cache)
        self.assertGreater(len(data['files']), 1)
        for file in data['files']:  # with Nodes or without
            for row in (None, 'L2'):
                arguments = {'kind': 'ids', 'item': 'document', 'file': file['fileId'], **({'row': row} if row else {})}
                self.assertEqual(self.list_of(bulk=bulk, **arguments)['head']['subject'],
                                 {'kind': 'document', 'id': file['fileId'], 'path': file['path']}, arguments)
        change = gui_api.history_list(self.ctx)['result']['items'][0]['changeSetId']
        self.assertIsNone(self.list_of(kind='ids', item='change', change=change)['head']['subject'], 'a ChangeSet is named by its ID, which the query echoes')
        self.assertEqual(self.list_of(kind='ids', item='change', change=change)['query']['change'], change)
        # The texts of the subject are bounded as the rows' are: a key of 40 characters, a title cut with the page, a path of 240 that keeps its end.
        long_key, long_title = 'RULE-' + '9' * 60, '긴 규칙 제목 ' * 24
        put(self.project, node_record('n_rule_long', long_key, 'L5', long_title, content={'description': 'x', 'appliesTo': WIDE_GLOBS}))
        wide_files(self.project, 'n_rule_long')
        self.reread()
        whole = self.list_of(kind='files', rule='n_rule_long', limit='2')
        self.assertIsNone(whole['cut'])
        self.assertEqual(whole['head']['subject'],
                         {'kind': 'node', 'id': 'n_rule_long', 'key': long_key[:gui_find.KEY_CHARS - 1] + '…', 'title': long_title, 'layer': 'L5'})
        cut = self.list_of(kind='files', rule='n_rule_long')
        chars = cut['cut']['chars']
        self.assertEqual(cut['head']['subject']['title'], long_title[:chars - 1] + '…', 'the title of the subject is cut with the titles of the page')
        self.assertEqual(cut['head']['subject']['key'], whole['head']['subject']['key'])
        source = {'fileId': 'f_long', 'path': '문서/' + '깊은_폴더/' * 60 + 'spec.md'}
        with patch.object(gui_find, '_ids', return_value=([], None, None, source)):
            subject = self.list_of(kind='ids', item='document', file='f_long')['head']['subject']
        self.assertEqual(subject, {'kind': 'document', 'id': 'f_long', 'path': '…' + source['path'][-(gui_find.PATH_CHARS - 1):]})
        self.assertEqual(len(subject['path']), gui_find.PATH_CHARS)


class IndexTests(HomeCase):
    def test_the_aggregate_is_built_once_a_snapshot_and_again_only_after_the_model_changed(self):
        stock(self.project)
        with patch.object(gui_find.HomeIndex, '_build', autospec=True, side_effect=gui_find.HomeIndex._build) as build, \
                patch.object(rule_scope, 'scope_index', side_effect=rule_scope.scope_index) as scope:
            first = gui_find.home_payload(self.ctx)
            self.assertIs(first['gui']['cached'], False)
            for _ in range(3):
                self.assertIs(gui_find.home_payload(self.ctx)['gui']['cached'], True)
                self.assertIs(gui_find.find_list(self.ctx, {'kind': 'rules'})['gui']['cached'], True)
                self.assertIs(gui_find.find_list(self.ctx, {'kind': 'files', 'rule': 'n_rule_a'})['gui']['cached'], True)
                self.assertIs(gui_focus.focus_node(self.ctx, FEAT)['gui']['cached'], True, 'Focus reads the index Home built')
            self.assertEqual((build.call_count, scope.call_count), (1, 1))
            before, generation = self.home(), self.ctx.cache.generation
            self.ctx.cache.current(force=True)  # the files are read again and are the same: no new generation
            self.assertIs(gui_find.home_payload(self.ctx)['gui']['cached'], True)
            self.assertEqual((build.call_count, scope.call_count, self.ctx.cache.generation), (1, 1, generation), 'not before the model changed')
            put(self.project, node_record('n_new', 'NEW-001', 'L1', 'A new workflow'))
            self.ctx.cache.current(force=True)
            after = gui_find.home_payload(self.ctx)
            self.assertEqual((after['gui']['generation'], after['gui']['cached']), (generation + 1, False))
            self.assertEqual(after['result']['matrix']['rows'][1]['nodes'], before['matrix']['rows'][1]['nodes'] + 1)
            self.assertEqual((build.call_count, scope.call_count), (2, 2))
            self.assertEqual(self.list_of(kind='workflows')['total'], 3)

    def test_which_rule_governs_which_file_is_matched_by_the_first_rules_list_and_once(self):
        stock(self.project)
        with patch.object(rule_scope, 'matched', side_effect=rule_scope.matched) as matched:
            self.home()
            self.list_of(kind='gaps')
            self.assertEqual(matched.call_count, 0, 'Home needs no glob')
            self.list_of(kind='rules')
            calls = matched.call_count
            self.assertGreater(calls, 0)
            self.list_of(kind='rules', judgement='deviates')
            self.list_of(kind='files', rule='n_rule_a')
            self.list_of(kind='files', rule='n_rule_old', judgement='outside')
            self.assertEqual(matched.call_count, calls)

    def test_the_files_of_a_rule_are_read_again_after_the_model_changed(self):
        stock(self.project)

        def shown():
            row = next(row for row in self.list_of(kind='rules')['rows'] if row['id'] == 'n_rule_a')
            totals = [self.list_of(kind='files', rule='n_rule_a', judgement=judgement)['total'] for judgement in ('deviates', 'follows')]
            return (row['why']['deviating'], row['coverage']['deviates'], row['coverage']['follows'], *totals), row['coverage']

        self.assertEqual(shown()[0], (2, 1, 1, 1, 1))
        # A file that followed the rule now deviates from it; the same server reads the model again (not a new one: that would keep nothing).
        put(self.project, file_record('a_one', 'src/one.py', [(FEAT, 'implements', 'confirmed'), ('n_rule_a', 'deviates', 'confirmed')]))
        self.ctx.cache.current(force=True)
        numbers, coverage = shown()
        self.assertEqual(numbers, (3, 2, 0, 2, 0), "the rule's row and the lists its numbers open follow the model")
        self.assertEqual(coverage, rule_scope.files_for_rule(self.project, 'n_rule_a')['coverage'])
        self.assertEqual([row['id'] for row in self.list_of(kind='files', rule='n_rule_a', judgement='deviates')['rows']], ['a_one', 'a_two'])

    def test_no_other_route_builds_or_waits_for_the_aggregate(self):
        self.serve()
        for path in ('/api/project', f'/api/nodes/{PRD}', '/api/search?q=case', '/api/overview', '/api/find?kind=suggested_edges',
                     '/api/review/summary', '/api/edges'):
            self.get(path)
        self.assertIsNone(getattr(self.server.app.ctx, 'home_index', None))
        self.assertIsNone(getattr(self.server.app.ctx, 'focus_index', None))
        self.assertIs(self.get('/api/home')['gui']['cached'], False)
        self.assertIs(self.get('/api/find?kind=nodes')['gui']['cached'], True)
        self.assertIsNotNone(self.server.app.ctx.home_index.stamp)

    def test_a_build_that_fails_leaves_no_table_behind(self):
        before = self.home()
        self.assertIsNotNone(self.ctx.home_index.stamp)
        put(self.project, node_record('n_new', 'NEW-001', 'L1', 'A new workflow'))
        self.ctx.cache.current(force=True)
        with patch.object(rule_scope, 'scope_index', side_effect=RuntimeError('half way')):
            with self.assertRaises(RuntimeError):
                self.home()
        self.assertIsNone(self.ctx.home_index.stamp, 'neither the old tables nor half of the new ones answer the next request')
        after = gui_find.home_payload(self.ctx)
        self.assertIs(after['gui']['cached'], False)
        self.assertEqual(after['result']['matrix']['rows'][1]['nodes'], before['matrix']['rows'][1]['nodes'] + 1)


class OneSnapshotTests(HomeCase):
    """An answer is of one snapshot of the model and names that one, also when the model changes while it is being built."""

    def setUp(self):
        super().setUp()
        stock(self.project)
        self.bulk = self.sources()
        # The document's other two parts are decided: its one open part is the one batch b_one holds (`applied` brings it into the model).
        from inspan.intake.ledger import decide
        ledger, index = (json.loads(path.read_text(encoding='utf-8')) for path in self.bulk)
        for section in index['sections']:
            if section['path'] == 'NOTES.md' and section['id'] != self.rules['id']:
                ledger = decide(ledger, index, section['id'], 'excluded', reason='not design', actor='test-human')
        self.ledger_path.write_bytes(encode_json(ledger))
        self.time = 1_000_000_000
        self.seen()

    def seen(self):
        """The store's folders get a time of their own, so that the server's next probe (one stat of each) sees
        what was written since the last one, whatever the clock's step is."""
        self.time += 1
        for name in gui_api.WATCHED:
            if (self.project / name).exists():
                os.utime(self.project / name, (self.time, self.time))

    def ask_home(self, ctx, overview, bulk_cache):
        return gui_find.home_payload(ctx, self.bulk, bulk_cache)

    def alone(self, ask):
        """{snapshot hash: result}: what a server answers that read the store as it is now and nothing before."""
        answer = ask(gui_api.GuiContext(self.project), gui_overview.OverviewCache(), gui_overview.BulkCache())
        return {answer['gui']['snapshotHash']: answer['result']}

    def raced(self, ask, change, after=(gui_find.HomeIndex, 'current')):
        """(the answer, the snapshot before the change and the one after it as {hash: result}) of a server that is
        asked once, while `change()` changes the model right after `after` returned for the first time."""
        truth, pending, real = self.alone(ask), [change], getattr(*after)

        def changing(*arguments):
            found = real(*arguments)
            if pending:
                pending.pop()()
                self.seen()
            return found

        ctx = gui_api.GuiContext(self.project)
        with patch.object(*after, autospec=True, side_effect=changing):
            answer = ask(ctx, gui_overview.OverviewCache(), gui_overview.BulkCache())
        self.assertEqual(pending, [], 'the model changed inside the request')
        truth.update(self.alone(ask))
        self.assertEqual(len(truth), 2, 'the change made another snapshot')
        # The rule: every number is of the snapshot the answer names, and the generation is the one its tables were built in.
        self.assertEqual(answer['result'], truth[answer['gui']['snapshotHash']])
        self.assertEqual((answer['gui']['generation'], answer['gui']['snapshotHash']), ctx.home_index.stamp)
        return answer, list(truth.values())

    def applied(self):
        """Another process applies the Proposal of batch b_one: a Node more, a ChangeSet more, and a part of the document is in the model."""
        self.commit([{'opId': 'op_late', 'action': 'create_node', 'tempId': 'tmp:late', 'basis': 'source_explicit', 'reason': 'batch',
                      'sourceRefs': [f'{self.rules["id"]} the rule'],
                      'node': {'layer': 'L1', 'type': 'note', 'title': 'A workflow written meanwhile', 'content': {'description': 'x'}}}],
                    'prop_review_evidence')

    def test_home_is_of_one_snapshot_when_the_model_changes_while_it_is_being_answered(self):
        # Between the first probe and the probe of BulkCache._kept: the tables were built, the source map is not read yet.
        _, (before, after) = self.raced(self.ask_home, self.applied)
        for part in (lambda home: home['matrix'], lambda home: home['launchers'][3], lambda home: home['launchers'][4], lambda home: home['launchers'][5]):
            self.assertNotEqual(part(before), part(after), 'the matrix, the workflows, the documents and the ChangeSets all tell the two snapshots apart')
        # The workflows with a break: DOM-002 before and after (the new workflow has nothing below it); `of` counts 2 and then 3.
        # The documents with an open part: the document and the code file, then the code file alone.
        self.assertEqual(([launcher['number'] for launcher in before['launchers'][3:6]], [launcher['number'] for launcher in after['launchers'][3:6]]),
                         ([1, 2, 1], [1, 1, 2]))
        self.assertEqual((before['launchers'][3]['of'], after['launchers'][3]['of']), (2, 3))

    def test_home_is_of_one_snapshot_when_the_model_changes_after_the_last_probe_of_the_request(self):
        # After the ledger's tables were read from the store (gui_source.SourceIndex.current, the last read of Home since P4).
        self.raced(self.ask_home, self.applied, after=(gui_source.SourceIndex, 'current'))

    def test_a_list_is_of_one_snapshot_when_the_model_changes_while_it_is_being_answered(self):
        early, made = self.commit([{'opId': 'op_early', 'action': 'create_node', 'tempId': 'tmp:early', 'basis': 'user_explicit', 'reason': 'fixture',
                                    'node': {'layer': 'L0', 'type': 'note', 'title': 'A goal Core wrote', 'content': {'description': 'x'}}}], 'prop_home_early')
        self.seen()
        written = self.project / f'model/nodes/{made["temporaryIds"]["tmp:early"]}.json'
        # Between the first probe and the Overview's cache, the source map (BulkCache._kept) and the history: each probes the store again.
        for arguments, change, totals in (
                ({'item': 'isolated'}, lambda: put(self.project, node_record('n_late', 'LATE-001', 'L1', 'A workflow written meanwhile')), (5, 6)),
                ({'item': 'document', 'file': self.rules['fileId']}, self.applied, (0, 1)),
                ({'item': 'change', 'change': early['id']}, written.unlink, (1, 0))):
            ask = lambda ctx, overview, bulk_cache: gui_find.find_list(ctx, {'kind': 'ids', **arguments}, overview, self.bulk, bulk_cache)  # noqa: E731
            _, (before, after) = self.raced(ask, change)
            self.assertEqual((before['total'], after['total']), totals, arguments)

    def test_a_model_that_changes_during_every_build_answers_as_a_store_that_is_being_written(self):
        ctx, real, built = gui_api.GuiContext(self.project), gui_find.HomeIndex.current, []

        def changing(index, *arguments):
            found = real(index, *arguments)
            built.append(index.stamp)
            put(self.project, node_record(f'n_late_{self.time}', f'LATE-{self.time}', 'L1', 'A workflow written meanwhile'))
            self.seen()
            return found

        for ask in (self.ask_home, lambda ctx, overview, bulk_cache: gui_find.find_list(ctx, {'kind': 'workflows'})):
            del built[:]
            with patch.object(gui_find.HomeIndex, 'current', autospec=True, side_effect=changing):
                with self.assertRaises(StoreBusyError) as raised:
                    ask(ctx, self.overview, self.bulk_cache)
            self.assertEqual((len(built), len(set(built)), gui_find.ATTEMPTS), (3, 3, 3), 'built again each time the model had changed, three times at most')
            status, body = gui_server.error_for(raised.exception)
            self.assertEqual((status, body['error']['code']), (423, 'STORE_BUSY'), 'as a store that is being written: the page asks again')
            # At rest the same server answers, and of the store as it is.
            answer = ask(ctx, self.overview, self.bulk_cache)
            self.assertEqual(answer['result'], self.alone(ask)[answer['gui']['snapshotHash']])
        self.assertEqual(answer['result']['total'], 2 + 2 * 3, 'every workflow written meanwhile is in the list')


class RouteTests(HomeCase):
    """The two routes over HTTP: status codes, the checks every route has, and no write anywhere."""

    def setUp(self):
        super().setUp()
        stock(self.project)

    def test_the_routes_answer_what_the_functions_answer(self):
        self.serve()
        answer = self.get('/api/home')
        self.assertEqual(answer['result'], self.home())
        self.assertEqual((set(answer), set(answer['result']), set(answer['gui'])),
                         ({'result', 'gui'}, {'matrix', 'launchers'}, {'snapshotHash', 'generation', 'cached', 'elapsedMs'}))
        self.assertEqual(answer['gui']['snapshotHash'], self.get('/api/project')['result']['snapshotHash'])
        for arguments in ({'kind': 'nodes', 'row': 'L6', 'col': 'implements', 'mark': 'none'}, {'kind': 'files', 'rule': 'n_rule_a', 'judgement': 'mixed'},
                          {'kind': 'ids', 'item': 'noCode'}, {'kind': 'rules', 'limit': '1', 'offset': '1'}):
            found = self.get('/api/find?' + urlencode(arguments))
            self.assertEqual(found['result'], self.list_of(**arguments), arguments)
            self.assertEqual(set(found['result']), {'kind', 'query', 'total', 'offset', 'limit', 'cut', 'head', 'rows'})
        self.assertEqual(self.get('/api/home?kind=nodes&row=L9')['result'], answer['result'], 'Home reads no query field')

    def test_the_review_queue_answers_as_before_through_the_new_dispatch(self):
        self.serve()
        for query in ('kind=suggested_edges', 'kind=suggested_edges&view=queue&pair=L6-L2', 'kind=suggested_edges&type=related_to&limit=0',
                      f'kind=suggested_edges&node={FEAT}&limit=1&offset=1', 'kind=suggested_edges&view=rejected'):
            arguments = dict(part.split('=') for part in query.split('&'))
            direct = gui_review.find_payload(self.ctx, *(arguments.get(name) for name in gui_review.FIND_ARGS))
            status, body = self.request(f'/api/find?{query}')
            sent = json.loads(body)
            self.assertEqual(status, 200)
            sent['gui']['elapsedMs'] = direct['gui']['elapsedMs'] = 0
            sent['gui']['cached'] = direct['gui']['cached'] = True
            self.assertEqual(json.dumps(sent, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), gui_api.json_body(direct), query)
            # The queue never read a field that is not its own, and it still does not: an argument of a new list changes nothing.
            for more in ('row=L3', 'rule=abc', 'item=noTests', 'col=L1&mark=none&code=x&judgement=y&gap=z&file=..&change=c'):
                status, body = self.request(f'/api/find?{query}&{more}')
                self.assertEqual(status, 200, (query, more, body[:200]))
                again = json.loads(body)
                again['gui']['elapsedMs'], again['gui']['cached'] = 0, True
                self.assertEqual(again, sent, (query, more))
        for query, message in (('kind=suggested_edges&view=later', 'view must be one of: queue, deferred, batched, rejected'),
                               ('kind=suggested_edges&pair=L9-L1', 'pair must be Lx-Ly with layers L0..L6, from layer first'),
                               ('kind=suggested_edges&reach=2', 'reach must be <dir>.<target Node ID>.<Node ID> with dir one of: down, up'),
                               ('kind=suggested_edges&limit=51', 'limit must be an integer 0..50')):
            self.assertEqual(self.get(f'/api/find?{query}', 400)['error'], {'code': 'INVALID_INPUT', 'message': message, 'action': 'fix_input', 'retryable': False})
        self.assertEqual(self.get('/api/find?kind=suggested_edges&node=n_nobody_here', 404)['error']['code'], 'NOT_FOUND')

    def test_hostile_queries_are_refused_and_never_reach_a_file(self):
        self.serve()
        long = 'n_' + 'a' * 4998
        for query in ('', 'kind=', 'kind=everything', 'kind=NODES', 'kind=nodes%00', 'kind=document', 'kind=change', 'kind=../../etc/passwd',
                      'kind=features&row=L6', 'kind=features&mark=none', 'kind=workflows&code=confirmed', 'kind=gaps&judgement=deviates', 'kind=rules&rule=n_rule_a',
                      'kind=broken&item=noCode', 'kind=nodes&view=queue', 'kind=nodes&pair=L1-L0', 'kind=nodes&node=n_goal', 'kind=nodes&type=depends_on',
                      'kind=suggested&mark=suggested', 'kind=suggested&col=follows',
                      'kind=nodes&row=L7', 'kind=nodes&row=broken', 'kind=nodes&row=l1', 'kind=nodes&col=L1', 'kind=nodes&mark=confirmed',
                      'kind=nodes&row=L1&col=L0', 'kind=nodes&row=L1&col=related_to&mark=confirmed', 'kind=nodes&row=L1&col=L0&mark=missing',
                      'kind=nodes&row=L1&col=L0&mark=none', 'kind=nodes&row=L1&col=follows&mark=none', 'kind=nodes&row=L1&col=implements&mark=none',
                      'kind=nodes&row=L1&col=verifies&mark=none', 'kind=nodes&row=../L1', 'kind=suggested&col=L1', 'kind=features&code=missing',
                      'kind=rules&judgement=follows', 'kind=gaps&gap=suggested', 'kind=files', 'kind=files&rule=', 'kind=files&rule=ab',
                      'kind=files&rule=../config', 'kind=files&rule=n_rule_a%2F..', 'kind=files&rule=n_rule_a%00', f'kind=files&rule={long}',
                      'kind=files&rule=n_rule_a&judgement=compliant', 'kind=ids', 'kind=ids&item=everything', 'kind=ids&item=noCode&file=f_abc',
                      'kind=ids&item=noCode&row=L1', 'kind=ids&item=noCode&change=cs_abc', 'kind=ids&item=document', 'kind=ids&item=document&file=f_abc',
                      'kind=ids&item=document&file=..%2Fledger', 'kind=ids&item=change', 'kind=ids&item=change&change=..%2F..', f'kind=ids&item=change&change={long}',
                      'kind=ids&item=change&change=cs_abc&row=L1', 'kind=ids&ids=n_goal,n_flow_b', 'kind=nodes&limit=0', 'kind=nodes&limit=51', 'kind=nodes&limit=ten',
                      'kind=nodes&limit=-5', 'kind=nodes&limit=1e1', 'kind=nodes&offset=-1', 'kind=nodes&offset=two', 'kind=nodes&offset=%00',
                      'kind=nodes&offset=1000000001', f'kind=nodes&offset={2 ** 63}', 'kind[]=nodes'):
            error = self.get(f'/api/find?{query}', 400)['error']
            self.assertEqual(error['code'], 'INVALID_INPUT', query)
        # A kind that is not in the fixed list is refused by name of the list; it is never handed on as another kind.
        for query in ('', 'kind=everything', 'kind=everything&view=queue&pair=L1-L0'):
            self.assertEqual(self.get(f'/api/find?{query}', 400)['error']['message'],
                             'kind must be one of: ' + ', '.join((gui_review.KINDS[0], *gui_find.KINDS)), query)
        self.assertEqual({self.get(f'/api/find?kind=suggested&col={col}', 400)['error']['message'] for col in ('L3', 'follows')}, {'col needs row'})
        self.assertEqual(self.get('/api/find?kind=ids&ids=n_goal&item=noCode')['result']['query']['item'], 'noCode', 'a field no kind takes is not read')
        for kind, empty in (('features', 'mark=&row=&view='), ('workflows', 'code='), ('nodes', 'row=&col=&mark=')):  # an empty value is no value
            self.assertEqual(self.get(f'/api/find?kind={kind}&{empty}')['result'], self.get(f'/api/find?kind={kind}')['result'], (kind, empty))
        twice = self.get('/api/find?kind=nodes&kind=rules&row=L6&row=L9&limit=1&limit=99&offset=0&offset=-1&path=/etc/passwd')['result']
        self.assertEqual((twice['kind'], twice['query']['row'], twice['limit'], twice['offset']), ('nodes', 'L6', 1, 0), 'a repeated field uses its first value')
        # An id of the right pattern that no record has answers as the other routes do.
        for found in ('n_nobody_here', 'e_feat_ux', 'a_one', 'RULE-001'):
            self.assertEqual(self.get(f'/api/find?kind=files&rule={found}', 404)['error'], {'code': 'NOT_FOUND', 'message': f'unknown node {found}', 'action': 'inspect', 'retryable': False})
        reference = self.get('/api/history/cs_nobody_here', 400)['error']
        self.assertEqual(self.get('/api/find?kind=ids&item=change&change=cs_nobody_here', 400)['error'], reference)
        self.assertEqual(reference['code'], 'UNKNOWN_CHANGESET')
        for path in ('/api/home/cells', '/api/home/', '/api/find/nodes', '/api/homes'):
            self.assertEqual(self.get(path, 404)['error']['code'], 'NOT_FOUND', path)

    def test_a_broken_rule_record_answers_as_the_other_node_routes_do(self):
        self.project = broken_project(self, 'missing_title')
        self.serve()
        reference = self.get(f'/api/nodes/{BROKEN_NODE}/impact', 400)['error']
        self.assertEqual(reference['code'], 'BROKEN_RECORD')
        self.assertEqual(self.get(f'/api/find?kind=files&rule={BROKEN_NODE}', 400)['error'], reference)
        self.assertEqual(self.get('/api/home')['result']['matrix']['rows'][7]['records'], 1)

    def test_host_origin_and_token_are_checked_exactly_as_on_the_other_get_routes(self):
        self.serve()
        reference = f'/api/nodes/{PRD}'
        paths = ('/api/home', '/api/find?kind=nodes', '/api/find?kind=files&rule=n_rule_a', '/api/find?kind=everything', '/api/find?kind=ids&item=noCode')
        hostile = [{'headers': {'Host': f'evil.example:{self.port}'}}, {'headers': {'Host': 'attacker.test'}}, {'token': False},
                   {'headers': {'X-Inspan-Token': 'wrong'}}, {'headers': {'X-Inspan-Token': ''}}, {'headers': {'Origin': 'http://evil.example'}},
                   {'headers': {'Origin': f'http://127.0.0.1:{self.port + 1}'}}, {'headers': {'Origin': 'null'}},
                   {'headers': {'Sec-Fetch-Site': 'cross-site'}}, {'headers': {'Sec-Fetch-Site': 'same-site'}},
                   {'token': False, 'headers': {'Cookie': f'X-Inspan-Token={self.token}'}}]
        for options in hostile:
            expected = self.get(reference, 403, **options)
            self.assertEqual(expected['error']['code'], 'FORBIDDEN_ORIGIN', options)
            for path in paths:
                self.assertEqual(self.get(path, 403, **options), expected, (path, options))
        self.assertIsNone(getattr(self.server.app.ctx, 'home_index', None), 'a refused request reads nothing')
        for options in ({'headers': {'Origin': f'http://127.0.0.1:{self.port}', 'Sec-Fetch-Site': 'same-origin'}}, {'headers': {'Host': f'localhost:{self.port}'}}):
            for path in (reference, *paths[:3]):
                self.get(path, 200, **options)
        for path in paths[:2]:
            for method in ('POST', 'PUT', 'DELETE'):
                body = {} if method == 'POST' else None
                self.assertEqual(self.get(path, 405, method=method, body=body)['error'],
                                 {'code': 'METHOD_NOT_ALLOWED', 'message': self.get(reference, 405, method=method, body=body)['error']['message']
                                  .replace(reference, path.split('?')[0]), 'action': 'inspect', 'retryable': False},
                                 (method, path))
            self.assertEqual(self.request(path, method='HEAD'), (200, b''))
        headers = {}
        for path in ('/api/project', *paths):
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
        work = self.app / 'design' / 'gui'
        bulk = self.sources()
        self.serve(bulk=bulk)
        self.get('/api/project')  # the first read of a store may make its lock file: that is not Home
        before = tree(self.app)
        home = self.get('/api/home')['result']
        self.assertEqual(home['launchers'][4]['unknown'], None)
        for _, arguments in numbers_that_open_lists(home):
            self.get('/api/find?' + urlencode(arguments))
        for query in ('kind=ids&item=noCode', 'kind=ids&item=quality', 'kind=files&rule=n_rule_a', 'kind=broken', 'kind=suggested_edges'):
            self.get(f'/api/find?{query}')
        self.get('/api/find?kind=files&rule=n_nobody_here', 404)
        self.get('/api/find?kind=nodes&row=x', 400)
        self.get('/api/home', 405, method='POST', body={'write': True})
        self.assertEqual(tree(self.app), before)
        self.assertFalse(work.exists(), 'neither route makes the work folder')

    def test_the_stage_adds_one_get_route_and_no_route_that_writes(self):
        session = rf'/api/review/sessions/(?P<id>{gui_server.ID})/abandon'
        for edit, writes in ((False, ['/api/export']), (True, ['/api/export', '/api/review/sessions', '/api/review/defers', session,
                                                                '/api/pending/apply', '/api/pending/reject',
                                                                '/api/deferred/accept', '/api/deferred/rollback'])):
            self.serve(edit=edit)
            routes = [(method, pattern) for method, pattern, _ in self.server.app.routes()]
            self.assertEqual([pattern for method, pattern in routes if method != 'GET'], writes, 'the routes that write are those of the stages before')
            self.assertEqual({method for method, _ in routes}, {'GET', 'POST'})
            self.assertEqual([route for route in routes if route[1] in ('/api/home', '/api/find')], [('GET', '/api/home'), ('GET', '/api/find')])
            self.assertEqual(len(routes) - len(writes), 33 + 4 + 9 + 1 + 4 + 4 + 2 + 1 + 1, 'the GET routes of P1 still served, /api/home, the four Focus routes of P3, the nine of P4, /api/open-items, the four Structure routes and its four flow routes, /api/pending and /api/pending/item, /api/nodes/{id}/list, /api/deferred')
        # No name of a Core function that applies, approves or recovers: SafetyTests of tests/test_gui_review_sessions.py
        # walks every gui/*.py, and the module of this stage is one of them.
        source = Path(gui_find.__file__)
        self.assertIn(source, sorted(source.parent.glob('*.py')))
        parsed = ast.parse(source.read_text(encoding='utf-8'))
        names = {node.id for node in ast.walk(parsed) if isinstance(node, ast.Name)} | {node.attr for node in ast.walk(parsed) if isinstance(node, ast.Attribute)} | \
            {part for node in ast.walk(parsed) if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names for part in alias.name.split('.')}
        self.assertEqual(names & {'apply_changeset', 'apply_erasure', 'approve_request', 'recover_transaction', 'recover_erasure', 'write_bytes', 'write_text',
                                  'mkdir', 'unlink', 'rename', 'replace', 'open'}, set(), 'nor a call that writes a file')


WIDE_FOLDER = '깊은_폴더_' * 45
WIDE_GLOBS = [f'wide/{WIDE_FOLDER}*', f'wide/{WIDE_FOLDER[:-6]}*', 'wide/**']  # two globs of over 120 characters and a short one


def wide_files(store, rule):
    """60 files with paths of 277 characters, each bound seven times to `rule` through units with names of 122 characters."""
    for number in range(60):
        units = [(f'u_w{at}_{number:02d}', f'{at}_' + '단위_이름_' * 20) for at in range(7)]
        put(store, file_record(f'a_wide_{number:02d}', f'wide/{WIDE_FOLDER}{number:02d}.py',
                               [(rule, ('follows', 'deviates')[at % 2], 'confirmed', unit) for at, (unit, _) in enumerate(units)], units=units))


def generated_store(case_class):
    """(store, {layer: Node IDs}, the ID of a rule of wide files): 130 Nodes a layer with Korean titles of 200
    characters, keys of 58 and types of 65, 221 rules and 760 files with paths of 300 characters; 60 of the files are bound seven times each
    to one rule through units with long Korean names, in the scope of long Korean globs."""
    folder = tempfile.TemporaryDirectory(prefix='home-')
    case_class.addClassCleanup(folder.cleanup)
    store = Path(folder.name).resolve() / '.inspan'
    shutil.copytree(MINIMAL, store)
    title = lambda number: (f'노드 {number}: 출고 지시와 재고 할당을 함께 다루는 화면의 아주 긴 제목 ' * 8)[:200]  # noqa: E731
    deep = '/'.join(f'폴더_{at:02d}_이름이_아주_긴_폴더' for at in range(9))
    ids = {layer: [] for layer in LAYERS}
    for at, layer in enumerate(LAYERS):
        for number in range(130):
            rule = layer == 'L5' and number < 110 or layer == 'L3' and number < 110
            content = {'description': 'x', **({'appliesTo': [f'src/{deep}/module_{number % 12}/**', 'web/**/*.{ts,tsx}']} if rule else {})}
            ids[layer].append(put(store, node_record(f'n_gen_{layer}_{number:03d}' + '_' * 50, f'GEN{at}-{"7" * 50}{number:03d}', layer, title(number),
                                                     content=content, lifecycle='deprecated' if number % 43 == 42 else 'draft', type='note_' + 'y' * 60)))
            if at and number % 7:
                for step in range(1, 1 + number % 3):
                    target = ids[LAYERS[max(0, at - step)]][(number * 3 + step) % 130]
                    put(store, edge_record(f'e_gen_{layer}_{number:03d}_{step}', ids[layer][-1], target,
                                           type=('depends_on', 'implements', 'constrained_by', 'related_to')[(number + step) % 4],
                                           status=('confirmed', 'suggested', 'confirmed', 'rejected')[(number + 2 * step) % 4]))
    for number in range(700):
        feature, rule = ids['L6'][number % 130], ids['L5'][number % 110]
        bindings = [(feature, RELATIONS[number % 2], 'suggested' if number % 5 == 0 else 'confirmed'),
                    (rule, ('follows', 'deviates', 'implements', 'follows')[number % 4], 'confirmed', f'u_{number:04d}'),
                    (ids['L4'][number % 130], 'consumes', 'confirmed')]
        path = f'src/{deep}/module_{number % 12}/{"파일_" * 30}{number:04d}.py' if number % 3 else f'web/{deep}/page_{number:04d}.tsx'
        put(store, file_record(f'a_gen_{number:04d}', path, bindings, units=[(f'u_{number:04d}', f'unit_{number}_' + 'x' * 100)],
                               condition=('stale', 'dead')[number % 2] if number % 31 == 0 else None))
    wide = put(store, node_record('n_gen_wide_rule', 'WIDE-001', 'L5', 'A rule of wide files', content={'description': 'x', 'appliesTo': WIDE_GLOBS}))
    wide_files(store, wide)
    return store, ids, wide


class GeneratedTests(HomeCase):
    """One generated store for the class, only read: the caps in bytes, and the true numbers on a model of some size."""

    @classmethod
    def setUpClass(cls):
        cls.store, cls.ids, cls.wide = generated_store(cls)
        cls.shared = gui_api.GuiContext(cls.store)
        cls.caches = (gui_overview.BulkCache(), gui_overview.OverviewCache())

    def setUp(self):
        self.project, self.app, self.ctx = self.store, self.store.parent, self.shared
        self.bulk_cache, self.overview = self.caches

    def test_the_generated_model_is_a_valid_one_of_the_size_the_caps_are_held_on(self):
        cache = self.ctx.cache.current()
        self.assertEqual(cache.checked.errors, [])
        self.assertEqual((len(cache.query.nodes), len(cache.query.artifacts)), (7 * 130 + 6, 760))
        self.assertEqual(self.home()['launchers'][1]['of'], 221)
        self.assertGreater(len(cache.query.edges), 600)

    def test_the_home_answer_of_the_generated_model_is_within_16384_bytes_and_true(self):
        answer = gui_find.home_payload(self.ctx)
        size = len(gui_api.json_body(answer))
        self.assertLessEqual(size, gui_find.HOME_BYTES)
        self.assertEqual(gui_find.HOME_BYTES, 16384)
        home = answer['result']
        self.assertEqual((len(home['matrix']['cells']), len(home['launchers'])), (96, 7))
        self.assertGreater(sum(cell['review'] is not None for cell in home['matrix']['cells']), 5)
        self.assertGreater(self.assert_numbers_open_lists(home), 200)
        self.assert_true_matrix(home, Counts(self.store))
        counts = Counts(self.store)
        launchers = {launcher['key']: (launcher['number'], launcher['of']) for launcher in home['launchers']}
        self.assertEqual({key: launchers[key] for key in ('features', 'rules', 'gaps', 'workflows', 'changes')}, counts.launchers(self.store))
        # A rule of docs/gui.md (Home과 목록 응답): the L6 row's implements and verifies cells and the gaps launcher equal the `total` of their lists.
        cells = {(cell['row'], cell['col']): cell for cell in home['matrix']['cells']}
        for col in ('implements', 'verifies'):
            for mark in MARKS:
                self.assertEqual(self.list_of(kind='nodes', row='L6', col=col, mark=mark)['total'], cells['L6', col][mark])
                self.assertGreater(cells['L6', col][mark], 0, (col, mark))
        self.assertEqual(self.list_of(kind='gaps')['total'], launchers['gaps'][0])
        # Numbers of six digits everywhere still fit: the answer holds no text of the model.
        wide = json.loads(json.dumps(answer))
        for cell in wide['result']['matrix']['cells'][:84]:
            cell.update(confirmed=999999, suggested=999999, **({'none': 999999} if cell['none'] is not None else {}),
                        **({'review': {'suggested': 999999, 'related': 999999, 'address': f'#review/pair/{cell["row"]}-{cell["col"]}'}}
                           if cell['col'] in LAYERS else {}))
        for row in wide['result']['matrix']['rows'][:7]:
            row.update(nodes=999999, bar=dict.fromkeys(row['bar'], 999999))
        for launcher in wide['result']['launchers']:
            launcher.update(number=999999, of=999999)
        self.assertLessEqual(len(gui_api.json_body(wide)), gui_find.HOME_BYTES)

    def test_every_page_of_the_generated_model_is_within_65536_bytes(self):
        largest, cut, bounded = 0, set(), set()
        requests = [{'kind': 'nodes'}, {'kind': 'nodes', 'row': 'L6'}, {'kind': 'features'}, {'kind': 'features', 'code': 'confirmed'},
                    {'kind': 'files', 'rule': self.wide}, {'kind': 'files', 'rule': self.wide, 'judgement': 'mixed'}, {'kind': 'gaps'},
                    {'kind': 'workflows'}, {'kind': 'rules'},
                    {'kind': 'rules', 'judgement': 'deviates'}, {'kind': 'suggested'}, {'kind': 'nodes', 'row': 'L6', 'col': 'implements', 'mark': 'confirmed'},
                    {'kind': 'nodes', 'row': 'L6', 'col': 'L5', 'mark': 'confirmed'}, {'kind': 'ids', 'item': 'noCode'}, {'kind': 'ids', 'item': 'findings'},
                    {'kind': 'ids', 'item': 'withoutSchema'}, {'kind': 'files', 'rule': self.ids['L5'][4]}, {'kind': 'files', 'rule': self.ids['L3'][5]},
                    {'kind': 'nodes', 'row': 'L5', 'col': 'follows', 'mark': 'confirmed'}]
        for arguments in requests:
            for offset in (0, 50, 100):
                answer = gui_find.find_list(self.ctx, {**arguments, 'offset': str(offset)}, self.overview)
                size = len(gui_api.json_body(answer))
                self.assertLessEqual(size, gui_find.LIST_BYTES, (arguments, offset))
                self.assertLessEqual(len(answer['result']['rows']), 50)
                largest = max(largest, size)
                if answer['result']['cut']:
                    cut.add(arguments['kind'])
                    chars = answer['result']['cut']['chars']
                    self.assertIn(chars, gui_focus.CUT_CHARS)
                    for row in answer['result']['rows']:
                        for text in (row.get('title'), row.get('path')):
                            if text is not None:
                                self.assertLessEqual(len(text), chars)
                                self.assertTrue(len(text) < chars or '…' in (text[0], text[-1]))
                # The texts with a length of their own: a type, the key at the other end of an Edge, the unit name of a why.
                chars = (answer['result']['cut'] or {}).get('chars')
                for row in answer['result']['rows']:
                    self.assertLessEqual(len(row.get('type', '')), gui_find.KEY_CHARS, arguments)
                    via = row['why'].get('via') or {}
                    if 'node' in via:
                        self.assertLessEqual(len(via['node']['key']), gui_find.KEY_CHARS, arguments)
                        bounded.add('the key at the other end of an Edge')
                    if via.get('unit'):
                        self.assertLessEqual(len(via['unit']), chars or gui_find.UNIT_CHARS, arguments)
                        bounded.add('the unit of a why on a cut page' if chars else 'the unit of a why on a whole page')
        self.assertEqual(bounded, {'the key at the other end of an Edge', 'the unit of a why on a cut page', 'the unit of a why on a whole page'},
                         'each was seen: the keys of the model have 58 characters, its unit names over 100')
        self.assertEqual(gui_find.LIST_BYTES, 65536)
        self.assertGreater(largest, 50000, 'the generated model fills a page')
        self.assertLessEqual({'nodes', 'features', 'files'}, cut, 'a page of 50 rows with titles of 200 and paths of 240 Korean characters is cut')
        whole = gui_find.find_list(self.ctx, {'kind': 'nodes', 'limit': '10'})['result']
        self.assertIsNone(whole['cut'])
        self.assertEqual({len(row['title']) for row in whole['rows']}, {200}, 'a page that fits keeps every title whole')
        self.assertEqual({len(row['key']) for row in whole['rows']}, {40}, 'a key is cut to 40 characters')
        self.assertEqual({(len(row['type']), row['type'][-1]) for row in whole['rows']}, {(40, '…')}, 'and so is a type')
        files = gui_find.find_list(self.ctx, {'kind': 'files', 'rule': self.ids['L5'][4], 'limit': '5'})['result']
        self.assertTrue(all(len(row['path']) <= gui_find.PATH_CHARS and row['path'].startswith('…') for row in files['rows']))
        self.assertTrue(all(len(binding['unit']) <= gui_find.UNIT_CHARS for row in files['rows'] for binding in row['bindings'] if binding['unit']))
        wide = gui_find.find_list(self.ctx, {'kind': 'files', 'rule': self.wide, 'limit': '5'})['result']
        self.assertIsNone(wide['cut'])
        self.assertEqual({(len(row['path']), len(row['bindings']), row['bindingTotal'], row['judgement'], row['why']['matchedTotal']) for row in wide['rows']},
                         {(gui_find.PATH_CHARS, gui_find.BINDINGS_MAX, 7, 'mixed', 3)})
        self.assertEqual({len(binding['unit']) for row in wide['rows'] for binding in row['bindings']}, {gui_find.UNIT_CHARS})
        self.assertEqual([len(pattern) for pattern in wide['rows'][0]['why']['matched']], [gui_find.PATTERN_CHARS, gui_find.PATTERN_CHARS, 7])
        cut = gui_find.find_list(self.ctx, {'kind': 'files', 'rule': self.wide})['result']
        chars = cut['cut']['chars']
        self.assertEqual({(len(row['path']), row['path'][0]) for row in cut['rows']}, {(chars, '…')}, 'a cut path keeps its end')
        self.assertEqual({(len(binding['unit']), binding['unit'][-1]) for row in cut['rows'] for binding in row['bindings']}, {(chars, '…')})
        self.assertEqual([len(pattern) for pattern in cut['rows'][0]['why']['matched']], [chars, chars, 7])

    def test_the_rules_of_the_generated_model_equal_cores_and_gaps_equal_focus(self):
        listed = {rule['nodeId']: rule for rule in rule_scope.list_rules(self.store)['rules']}
        rows = self.every_row(kind='rules')
        self.assertEqual(len(rows), 221)
        fields = {None: 'inScope', 'follows': 'follows', 'deviates': 'deviates', 'mixed': 'mixed', 'linked': 'linked', 'unjudged': 'unjudged',
                  'outside': 'boundOutsideScope'}
        seen = dict.fromkeys(fields.values(), 0)
        for row in rows:
            self.assertEqual(row['coverage'], listed[row['id']]['coverage'], row['id'])
            # A rule of docs/gui.md (Home과 목록 응답): every judgement count of the rules list is the `total` of the list it opens.
            for judgement, field in fields.items():
                total = self.list_of(kind='files', rule=row['id'], limit='1', **({'judgement': judgement} if judgement else {}))['total']
                self.assertEqual(total, row['coverage'][field], (row['id'], judgement))
                seen[field] += total
        self.assertGreater(min(seen.values()), 0, 'the generated model has files of every judgement')
        for node_id in (self.ids['L5'][3], self.ids['L3'][5], self.ids['L5'][42], self.wide):
            core = rule_scope.files_for_rule(self.store, node_id)
            self.assertEqual(next(row for row in rows if row['id'] == node_id)['coverage'], core['coverage'])
            self.assertEqual([(found['id'], found['judgement']) for found in self.every_row(kind='files', rule=node_id)],
                             [(found['artifactId'], found['judgement']) for found in core['files']], node_id)
        self.assert_gaps_are_the_verdict([ids[at] for ids in self.ids.values() for at in range(0, 130, 9)])


class ContractTests(HomeCase):
    """One file says what the two routes answer, to the server and to the page: home-contract.json.

    The real routes are held to its samples here: the same fields, of the same JSON types, null where a
    sample is null, and no field more. The page's tests build the answers of their stand-in server from the
    same samples, and a read of a field that no sample has fails there (home-contract.mjs).

    Stage P3 changed three things these samples show: the list `workflows` (its argument `breaks` and the
    reach numbers of its rows), the launcher `workflows` and the message that names the kinds of the route
    (the kind `reach` is new). home-contract.json has them as lens-contract.json has them (the page's
    find.test.mjs holds the two files to one route and one launcher), and these tests read it alone.
    """

    def setUp(self):
        super().setUp()
        self.contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
        self.routes, self.values = self.contract['routes'], self.contract['values']
        self.launchers = self.values['launchers']

    def serve_on(self, store, bulk=None):
        server = make_server(store, 0, bulk=bulk)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port, self.token = server.server_address[1], server.app.token
        return server

    def collect(self):
        """Answers of a few small stores that between them hold every case the samples show."""
        answers = {name: [] for name in self.routes}
        ask = lambda **arguments: answers[arguments['kind']].append(self.get('/api/find?' + urlencode(arguments)))  # noqa: E731
        # 1. The stock model with a ledger: every list.
        stock(self.project)
        put(self.project, file_record('a_unit', 'src/unit.py', [('n_feat_dep', 'implements', 'confirmed', 'u_make')], units=[('u_make', 'make')]))
        put(self.project, node_record('n_feat_e', 'FEAT-054', 'L6', 'A feature whose code is suggested through a unit'))
        put(self.project, file_record('a_unit_e', 'src/unit_e.py', [('n_feat_e', 'implements', 'suggested', 'u_sketch')], units=[('u_sketch', 'sketch')]))
        bulk, _ = self.sourced_model()
        self.serve_on(self.project, bulk)
        answers['home'].append(self.get('/api/home'))
        for arguments in ({}, {'row': 'L1'}, {'row': 'L1', 'mark': 'suggested'}, {'row': 'L6', 'col': 'L2', 'mark': 'confirmed'}, {'row': 'L0', 'offset': 100},
                          {'row': 'L6', 'col': 'implements', 'mark': 'confirmed'}, {'row': 'L6', 'col': 'verifies', 'mark': 'confirmed'},
                          {'row': 'L6', 'col': 'verifies', 'mark': 'none'}, {'row': 'L0'}):
            ask(kind='nodes', **arguments)
        for arguments in ({}, {'code': 'unconfirmed'}, {'code': 'confirmed', 'offset': 50}):
            ask(kind='features', **arguments)
        for arguments in ({}, {'judgement': 'deviates'}):
            ask(kind='rules', **arguments)
        for arguments in ({}, {'judgement': 'deviates'}, {'judgement': 'outside'}, {'judgement': 'mixed'}, {'judgement': 'linked'}):
            ask(kind='files', rule='n_rule_a', **arguments)
        for arguments in ({}, {'gap': 'isolated'}, {'gap': 'missing', 'offset': 50}):
            ask(kind='gaps', **arguments)
        for arguments in ({}, {'breaks': 'some'}, {'breaks': 'none'}):
            ask(kind='workflows', **arguments)
        for arguments in ({}, {'row': 'L1'}, {'row': 'L1', 'col': 'L0'}, {'row': 'L6', 'col': 'implements'}, {'row': 'L0'}):
            ask(kind='suggested', **arguments)
        ask(kind='broken')
        file_id = next(row['id'] for row in self.get('/api/find?kind=documents&every=true')['result']['rows'] if row['nodes']['exact'])
        change = self.get('/api/history')['result']['items'][0]['changeSetId']
        for arguments in ({'item': 'noTests'}, {'item': 'quality'}, {'item': 'document', 'file': file_id}, {'item': 'document', 'file': file_id, 'row': 'L2'},
                          {'item': 'change', 'change': change}, {'item': 'badRuns'}):
            ask(kind='ids', **arguments)
        errors = [self.get('/api/find?kind=everything', 400), self.get('/api/find?kind=features&row=L6', 400), self.get('/api/find?kind=nodes&row=L1&mark=most', 400),
                  self.get('/api/find?kind=nodes&row=L1&col=implements&mark=none', 400), self.get('/api/find?kind=files&rule=n_nobody_here', 404),
                  self.get('/api/find?kind=ids&item=change&change=cs_nobody_here', 400), self.get('/api/home', 403, token=False)]
        self.index_path.write_bytes(b'{not json')  # the ledger's index cannot be read any more
        answers['home'].append(self.get('/api/home'))
        # A duplicate-id Artifact beside a broken Edge: the list has all three, `repair --check` the Edge alone (the copies are out of its scope).
        (self.project / 'model/artifacts/copy.json').write_bytes((self.project / 'model/artifacts/a_unit.json').read_bytes())
        (self.project / 'model/edges/e_half.json').write_text('{"id": ', encoding='utf-8')
        ask(kind='broken')
        self.assertEqual([(answer['result']['total'], answer['result']['head']['cli']) for answer in answers['broken']], [(0, None), (3, None)])
        # 2. A store with broken records, where Core refuses the model.
        broken = broken_project(self, 'missing_title')
        (broken / 'model/edges/e_half.json').write_text('{"id": ', encoding='utf-8')
        put(broken, node_record('n_rule_x', 'RULE-900', 'L5', 'A rule', content={'description': 'x', 'appliesTo': ['src/**']}))
        self.serve_on(broken)
        answers['home'].append(self.get('/api/home'))
        ask(kind='broken')
        ask(kind='rules')
        ask(kind='files', rule='n_rule_x', judgement='mixed')
        # 3. An empty model without a ledger.
        empty = example_copy(self)
        for folder in ('nodes', 'edges'):
            for path in (empty / 'model' / folder).glob('*.json'):
                path.unlink()
        self.serve_on(empty)
        answers['home'].append(self.get('/api/home'))
        for kind in ('workflows', 'rules', 'broken', 'features'):
            ask(kind=kind)
        # 4. A model of long texts: a page of every kind but `broken` has to cut them. JSON writes a control character with six bytes.
        wide = example_copy(self)
        for number in range(60):
            put(wide, node_record(f'n_flow_{number:02d}', f'FLOW-{number:03d}', 'L1', '\x01' * 200, content={'description': 'x', 'appliesTo': WIDE_GLOBS}))
            put(wide, edge_record(f'e_flow_{number:02d}', f'n_flow_{number:02d}', DOM, status='suggested'))
            put(wide, node_record(f'n_wide_{number:02d}', f'WIDE-{number:03d}', 'L6', '\x01' * 200))
        wide_files(wide, 'n_flow_00')
        self.serve_on(wide)
        for arguments in ({'kind': 'nodes', 'row': 'L1'}, {'kind': 'features'}, {'kind': 'rules'}, {'kind': 'files', 'rule': 'n_flow_00'}, {'kind': 'gaps'},
                          {'kind': 'workflows'}, {'kind': 'suggested'}, {'kind': 'ids', 'item': 'withoutSchema'}):
            ask(**arguments)
            self.assertIn(answers[arguments['kind']][-1]['result']['cut'], [{'chars': chars} for chars in gui_focus.CUT_CHARS], arguments)
        return answers, errors

    def test_the_real_routes_answer_in_the_shape_of_the_samples(self):
        answers, errors = self.collect()
        self.assertEqual(sorted(self.routes), sorted(['home', *HOME_KINDS]), 'a route of the contract that is not held here')
        for name, route in self.routes.items():
            self.assertEqual(shape(answers[name]), shape(route['samples'].values()),
                             f'{name}: the answers of the real route (first) and the samples of {CONTRACT.name} (second) differ')
        self.assertEqual(shape(errors), shape([self.contract['error']]))
        values = self.values
        rows = [row for name in HOME_KINDS for answer in answers[name] for row in answer['result']['rows']]
        self.assertEqual({row['why']['kind'] for row in rows}, set(values['whyKinds']))
        self.assertLessEqual({answer['result']['head']['title'] for name in HOME_KINDS for answer in answers[name]}, set(values['titles']))
        self.assertEqual({launcher['unknown'] for answer in answers['home'] for launcher in answer['result']['launchers']}, {None, *values['unknown']})
        self.assertEqual({row['judgement'] for answer in answers['files'] for row in answer['result']['rows']} | {'unjudged'}, set(values['judgements']))
        self.assertEqual({row['status'] for answer in answers['rules'] for row in answer['result']['rows']}, set(values['ruleStatuses']))
        self.assertLessEqual({row['entity'] for answer in answers['broken'] for row in answer['result']['rows']}, set(values['entities']))
        for answer in answers['home']:
            self.assertEqual([(launcher['key'], launcher['opens'], launcher['ofOpens']) for launcher in answer['result']['launchers']],
                             [(launcher['key'], launcher['opens'], launcher['ofOpens']) for launcher in self.launchers])
            for cell in answer['result']['matrix']['cells']:
                if cell['review']:
                    self.assertEqual(cell['review']['address'], values['addresses']['pair'].replace('{from}', cell['row']).replace('{to}', cell['col']))
        for answer in answers['suggested']:
            for row in answer['result']['rows']:
                self.assertEqual(row['review']['address'], values['addresses']['node'].replace('{id}', row['id']))

    def test_the_values_and_the_arguments_are_the_servers(self):
        values = self.values
        self.assertEqual((values['rows'], values['columns'], values['layers'], values['codeRelations'], values['marks'], values['kinds']),
                         (list(gui_find.HOME_ROWS), list(gui_find.HOME_COLUMNS), list(LAYERS), list(gui_find.CODE_COLUMNS), list(gui_find.MARKS),
                          list(HOME_KINDS)))
        self.assertEqual((values['cells'], len(values['rows']) * len(values['columns']), len(values['launchers']), values['page']), (96, 96, 7, 50),
                         'the caps of the plan')
        self.assertEqual([launcher['key'] for launcher in values['launchers']], list(gui_find.LAUNCHERS))
        self.assertEqual((values['codes'], values['ruleJudgements'], values['fileJudgements'], values['gaps'], values['items'], values['unknown']),
                         (list(gui_find.CODES), list(gui_find.RULE_JUDGEMENTS), list(gui_find.FILE_JUDGEMENTS), list(gui_find.GAPS), list(gui_find.ITEMS),
                          list(gui_find.UNKNOWN)))
        self.assertEqual(values['itemArguments'], {item: {'required': list(needs), 'optional': list(takes)} for item, (needs, takes) in gui_find.ITEM_ARGS.items()})
        self.assertEqual((values['excludedTypes'], values['verifiedLayers'], values['defaultImplementationLayers'], values['expectations']),
                         (list(gui_find.MATRIX_EXCLUDED_TYPES), [gui_focus.VERIFIED_LAYER], list(DEFAULT_LAYERS), list(gui_focus.EXPECTATIONS)))
        self.assertEqual({name: values[name] for name in ('homeBytes', 'listBytes', 'keyChars', 'pathChars', 'unitChars', 'patternChars', 'cutChars', 'ellipsis',
                                                          'bindingsMax', 'matchedMax', 'page')},
                         {'homeBytes': gui_find.HOME_BYTES, 'listBytes': gui_find.LIST_BYTES, 'keyChars': gui_find.KEY_CHARS, 'pathChars': gui_find.PATH_CHARS,
                          'unitChars': gui_find.UNIT_CHARS, 'patternChars': gui_find.PATTERN_CHARS, 'cutChars': list(gui_focus.CUT_CHARS),
                          'ellipsis': gui_focus.ELLIPSIS, 'bindingsMax': gui_find.BINDINGS_MAX, 'matchedMax': gui_find.MATCHED_MAX, 'page': gui_find.PAGE})
        self.assertEqual(self.routes['home']['arguments'], {'accepted': [], 'required': []})
        for kind in HOME_KINDS:
            self.assertEqual(self.routes[kind]['arguments']['accepted'], ['kind', *gui_find.KIND_ARGS[kind], 'offset', 'limit'], kind)
            self.assertEqual((self.routes[kind]['path'], self.routes[kind]['kind']), ('/api/find', kind))
        stock(self.project)
        for kind in HOME_KINDS:
            given = {'kind': kind, 'rule': 'n_rule_a', 'item': 'noCode'}
            for name in self.routes[kind]['arguments']['required']:
                with self.assertRaises(ValueError, msg=(kind, name)):
                    self.list_of(**{key: value for key, value in given.items() if key in self.routes[kind]['arguments']['required'] and key != name})
            for other in set(gui_find.FIND_ARGS) - set(self.routes[kind]['arguments']['accepted']):
                with self.assertRaisesRegex(ValueError, f'kind {kind} does not take {other}', msg=(kind, other)):
                    self.list_of(**{key: value for key, value in given.items() if key in self.routes[kind]['arguments']['required']}, **{other: 'L1'})
        self.assertEqual(self.list_of(kind='nodes', limit=str(values['page']))['limit'], values['page'])
        with self.assertRaises(ValueError):
            self.list_of(kind='nodes', limit=str(values['page'] + 1))

    def test_the_error_samples_are_what_the_routes_answer(self):
        errors = self.contract['errors']
        stock(self.project)
        self.serve()
        kind_error(self, errors['a kind the route does not have'])
        for name, path in (('an argument of another kind', '/api/find?kind=features&row=L6'),
                           ('a value outside its list', '/api/find?kind=nodes&row=L1&mark=most'),
                           ('a none number the cell does not have', '/api/find?kind=nodes&row=L1&col=implements&mark=none'),
                           ('a rule the model does not have', '/api/find?kind=files&rule=n_nobody_here'),
                           ('a ChangeSet the store does not have', '/api/find?kind=ids&item=change&change=cs_nobody_here')):
            self.assertEqual(self.get(path, errors[name]['status']), errors[name]['body'], name)
        forbidden = errors['a request without the token or from another origin']
        self.assertEqual(self.get('/api/home', forbidden['status'], token=False), forbidden['body'])
        self.assertEqual(self.get('/api/find?kind=nodes', forbidden['status'], headers={'Origin': 'http://evil.example'}), forbidden['body'])
        busy = errors['the store is being written']
        self.assertEqual((busy['status'], shape([busy['body']])), (423, shape([self.contract['error']])))


if __name__ == '__main__':
    unittest.main()
