"""Rule Focus and file Focus (stage P3): GET /api/focus/rule/{id}, GET /api/focus/file/{id} and its group route.

Rule Focus is Core's `files_for_rule` for one Node, number for number, and each of its counts opens P2's
list `files` of that rule; file Focus is the file's record, the Nodes bound to it counted straight from the
record files, and Core's `rules_for_path` for its path (what `inspan rules --path` prints). ContractTests
holds every answer of stage P3 (these, the ladder, the lists of the reach and the workflows) to
lens-contract.json, the file the page's tests build their stand-in server from.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import shlex
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from project_support import BROKEN_NODE, broken_project, example_copy
from test_cli import CLI
from test_gui_focus import Records, edge_record, file_record, node_record, put
from test_gui_home import WIDE_GLOBS, kind_error, stock, wide_files
from test_gui_reach import ReachCase, assert_list_cut_in_order, bound_model, reach_model, ruled_file
from test_gui_review import ARC, DOM, FEAT, PRD, UX, shape
from inspan.gui import api as gui_api
from inspan.gui import find as gui_find
from inspan.gui import focus as gui_focus
from inspan.gui import lens as gui_lens
from inspan.gui import reach as gui_reach
from inspan.gui import review as gui_review
from inspan.core import rule_scope
from inspan.core.query import LAYERS, ModelQuery, NotFoundError
from inspan.gui.server import make_server

CONTRACT = Path(__file__).resolve().parents[1] / 'src/inspan/gui/static/tests/lens-contract.json'
SAVED_PROJECT = '/work/app'  # the project the saved answers of lens-contract.json name in their commands
# The counts of rule Focus that open P2's list `files` of the rule, and the judgement each asks for (None: the whole scope).
COVERAGE_OPENS = {'inScope': None, 'follows': 'follows', 'deviates': 'deviates', 'mixed': 'mixed', 'linked': 'linked', 'unjudged': 'unjudged',
                  'boundOutsideScope': 'outside'}


def real_files(store):
    """Three registered files beside the five Nodes of tests/fixtures/minimal, which has none: one is bound by every code relation.

    lens-contract.json saves the answer of GET /api/focus/file/{id} of each (`realAnswers`): ContractTests holds the saved
    answers equal to what the route answers, and lens-contract.test.mjs holds them to the checks of lens-contract.mjs.
    """
    for document in (
            node_record('n_rule_real', 'RULE-070', 'L5', 'Handlers keep to the wrapper', content={'description': 'x', 'appliesTo': ['src/real/**']}),
            file_record('a_real_all', 'src/real/all.py', [(FEAT, 'implements', 'confirmed', 'u_handler'), (FEAT, 'verifies', 'suggested'),
                                                           ('n_rule_real', 'follows', 'confirmed'), ('n_rule_real', 'deviates', 'suggested', 'u_handler'),
                                                           (ARC, 'consumes', 'confirmed', None, '/content/description')], units=[('u_handler', 'handler')]),
            file_record('a_real_stale', 'src/real/stale.py', [(UX, 'implements', 'suggested')], condition='stale'),
            file_record('a_real_none', 'src/real/none.py', [])):
        put(store, document)


class LensCase(ReachCase):
    def rule(self, node_id):
        return gui_lens.focus_rule(self.ctx, node_id)['result']

    def file(self, artifact_id):
        return gui_lens.focus_file(self.ctx, artifact_id)['result']

    def group(self, artifact_id, group, **arguments):
        return gui_lens.focus_file_group(self.ctx, artifact_id, group, arguments.get('offset'), arguments.get('limit'))['result']

    def every_group_row(self, artifact_id, group):
        whole, rows, offset = self.group(artifact_id, group), [], 0
        while True:
            page = self.group(artifact_id, group, offset=str(offset), limit='3')
            self.assertEqual((page['total'], page['offset'], page['limit']), (whole['total'], offset, 3))
            if not page['rows']:
                break
            rows += page['rows']
            offset += 3
        self.assertEqual(len(rows), whole['total'])
        self.assertEqual(rows[:50], whole['rows'])
        return rows


class RuleFocusTests(LensCase):
    def setUp(self):
        super().setUp()
        stock(self.project)  # rules with braces in appliesTo, a deprecated rule, a rule in prose, bindings outside a scope
        self.reread()

    def test_every_rule_focus_is_cores_files_for_rule_and_its_counts_open_p2s_lists(self):
        query = ModelQuery(self.project)
        for node_id in sorted(query.nodes):
            core = rule_scope.files_for_rule(self.project, node_id)
            found = self.rule(node_id)
            self.assertEqual((found['status'], found['coverage']), (core['status'], core['coverage']), node_id)
            self.assertEqual((found['patterns'], found['issues']['total']), ({'total': len(core['patterns']), 'rows': core['patterns'][:20]}, len(core['scopeIssues'])))
            self.assertEqual(found['issues']['rows'], [{'pattern': issue['pattern'], 'problem': issue['problem']} for issue in core['scopeIssues']])
            for count, judgement in COVERAGE_OPENS.items():
                listed = self.list_of(kind='files', rule=node_id, **({'judgement': judgement} if judgement else {}))
                self.assertEqual(listed['total'], found['coverage'][count], (node_id, count))
            deviates = self.list_of(kind='files', rule=node_id, judgement='deviates')
            self.assertEqual((found['deviates']['total'], found['deviates']['rows']), (deviates['total'], deviates['rows'][:gui_lens.DEVIATES_ROWS]))
            unjudged = {row['path'] for row in self.every_row(kind='files', rule=node_id, judgement='unjudged')}
            self.assertEqual(sum(row['files'] for row in found['unjudged']['folders']), len(unjudged) == found['unjudged']['total'] and len(unjudged))
            for row in found['unjudged']['folders']:
                inside = {path for path in unjudged if path == row['path'] or path.startswith(row['path'] + '/')}
                self.assertEqual(len(inside) >= row['files'], True, row)
            self.assertEqual(found['cli'], self.ctx.cli('rules', node_id))
            self.assertLessEqual(len(gui_api.json_body(gui_lens.focus_rule(self.ctx, node_id))), gui_focus.FOCUS_BYTES)

    def test_the_rules_of_the_fixture_by_hand(self):
        braces = self.rule('n_rule_a')
        self.assertEqual((braces['status'], braces['patterns']['rows']), ('scoped', ['src/**/*.py', 'web/{a,b}/**']))
        self.assertEqual(braces['coverage'], {'inScope': 8, 'judged': 3, 'follows': 1, 'deviates': 1, 'mixed': 1, 'linked': 1, 'unjudged': 4,
                                              'boundOutsideScope': 1})
        self.assertEqual([row['path'] for row in braces['deviates']['rows']], ['src/two.py'])
        # Four unjudged files fit in six rows, so each is a row of its own (gui_focus.folder_groups, the rule of P1's code groups).
        self.assertEqual(braces['unjudged']['folders'], [{'path': path, 'files': 1, 'rest': False} for path in ('src/dep.py', 'src/old.py', 'web/a/d.ts', 'web/b/page.ts')])
        old = self.rule('n_rule_old')
        self.assertEqual((old['target']['lifecycle'], old['coverage']['inScope'], old['coverage']['boundOutsideScope']), ('deprecated', 0, 1),
                         'a deprecated rule has no scope: the file bound to it is outside')
        prose = self.rule('n_rule_prose')
        self.assertEqual((prose['status'], prose['patterns'], prose['issues']['total']), ('invalid_scope', {'total': 0, 'rows': []}, 1))
        plain = self.rule(FEAT)
        self.assertEqual((plain['status'], plain['coverage']['boundOutsideScope'], plain['unjudged'], plain['deviates']['rows']),
                         ('unscoped', 3, {'total': 0, 'folders': []}, []), 'a Node that is not a rule: the files bound to it, outside any scope')

    def test_the_command_prints_what_rule_focus_shows(self):
        for node_id in ('n_rule_a', 'n_rule_old', 'n_rule_prose', FEAT):
            found = self.rule(node_id)
            words = shlex.split(found['cli'])
            printed = json.loads(subprocess.run([*CLI, *words[1:]], capture_output=True, text=True, encoding='utf-8').stdout)
            self.assertEqual((printed['status'], printed['coverage'], printed['patterns'][:20], len(printed['scopeIssues'])),
                             (found['status'], found['coverage'], found['patterns']['rows'], found['issues']['total']), node_id)

    def test_a_model_core_refuses_names_no_command(self):
        self.project = broken_project(self, 'missing_title')
        put(self.project, node_record('n_rule_x', 'RULE-900', 'L5', 'A rule', content={'description': 'x', 'appliesTo': ['src/**']}))
        self.reread()
        found = self.rule('n_rule_x')
        self.assertEqual((found['status'], found['cli']), ('scoped', None))

    def wide_rule(self):
        """A rule of 33 globs over 60 wide files that both follow and deviate (mixed) and 30 deep files that deviate."""
        globs = [*WIDE_GLOBS, 'deep/**', *(f'wide/{number}/**' for number in range(30))]
        put(self.project, node_record('n_rule_wide', 'RULE-010', 'L5', ('규칙 ' * 70)[:200], content={'description': 'x', 'appliesTo': globs}))
        wide_files(self.project, 'n_rule_wide')
        for number in range(30):
            put(self.project, file_record(f'a_deep_{number:02d}', f'deep/{"깊은_폴더_이름/" * 30}{number:02d}.py', [('n_rule_wide', 'deviates', 'confirmed')]))
        self.reread()
        return 'n_rule_wide'

    def test_a_rule_of_many_files_is_cut_in_the_steps_of_the_contract_and_stays_true(self):
        answer = gui_lens.focus_rule(self.ctx, self.wide_rule())
        found, core = answer['result'], rule_scope.files_for_rule(self.project, 'n_rule_wide')
        self.assertLessEqual(len(gui_api.json_body(answer)), gui_focus.FOCUS_BYTES)
        steps = [*({'rows': 20, 'chars': chars} for chars in gui_focus.CUT_CHARS), *({'rows': rows, 'chars': 16} for rows in gui_lens.ROW_STEPS[1:])]
        self.assertIn(found['cut'], steps)
        self.assertEqual((found['coverage'], found['deviates']['total'], found['patterns']['total']), (core['coverage'], 30, len(core['patterns'])),
                         'counts are never cut')
        rows = found['cut']['rows']
        self.assertEqual(len(found['patterns']['rows']), min(rows, gui_lens.PATTERNS_MAX, len(core['patterns'])))
        self.assertEqual(len(found['deviates']['rows']), min(rows, gui_lens.DEVIATES_ROWS))
        self.assertEqual(len(found['issues']['rows']), min(rows, gui_lens.ISSUES_MAX, found['issues']['total']))
        self.assertLessEqual(len(found['unjudged']['folders']), min(rows, gui_lens.FOLDERS_MAX))
        self.assertTrue(all(len(row['path']) <= found['cut']['chars'] and row['path'].startswith(gui_focus.ELLIPSIS) for row in found['deviates']['rows']),
                        'a cut path keeps its end')
        rows_of = len(found['patterns']['rows']) + len(found['issues']['rows']) + len(found['deviates']['rows']) + len(found['unjudged']['folders'])
        self.assertLessEqual(rows_of, gui_lens.PATTERNS_MAX + gui_lens.ISSUES_MAX + gui_lens.DEVIATES_ROWS + gui_lens.FOLDERS_MAX)
        self.assertEqual(gui_lens.PATTERNS_MAX + gui_lens.ISSUES_MAX + gui_lens.DEVIATES_ROWS + gui_lens.FOLDERS_MAX, 56, 'the rows of contract section 6')

    def test_a_wide_rule_tries_every_step_of_the_contract_in_its_order(self):
        rule = self.wide_rule()
        assert_cut_in_the_contracts_order(self, lambda: gui_lens.focus_rule(self.ctx, rule))

    def test_the_issues_and_the_folder_rows_of_a_rule_stop_at_their_caps(self):
        # 12 globs in prose (each an issue) beside one usable glob, and 20 files in scope that no binding ties to the rule, two in each of
        # ten folders: whole, the answer carries 10 issues and 6 folder rows (five folders and a rest row) and is not cut.
        prose = [f'see the wiki page {number}' for number in range(12)]
        put(self.project, node_record('n_rule_caps', 'RULE-020', 'L5', 'A rule of many issues', content={'description': 'x', 'appliesTo': ['cap/**', *prose]}))
        for number in range(10):
            for name in ('a', 'b'):
                put(self.project, file_record(f'a_cap_{number}_{name}', f'cap/f{number}/{name}.py', [(FEAT, 'implements', 'confirmed')]))
        self.reread()
        found = self.rule('n_rule_caps')
        self.assertIsNone(found['cut'])
        self.assertEqual((found['status'], found['issues']['total'], len(found['issues']['rows'])), ('scoped', 12, gui_lens.ISSUES_MAX))
        self.assertEqual(found['issues']['rows'], [{'pattern': issue['pattern'], 'problem': issue['problem']}
                                                   for issue in rule_scope.files_for_rule(self.project, 'n_rule_caps')['scopeIssues'][:gui_lens.ISSUES_MAX]])
        folders = found['unjudged']['folders']
        self.assertEqual((found['unjudged']['total'], len(folders), sum(row['files'] for row in folders)), (20, gui_lens.FOLDERS_MAX, 20))
        self.assertEqual([row['rest'] for row in folders], [False] * 5 + [True], 'five folders of two files and a rest row hold all twenty')

    def test_the_folder_tree_of_the_unjudged_files_is_built_once_however_many_numbers_of_rows_are_tried(self):
        # A count, not a time. No answer fits one byte, so every step is tried: folder rows of 6, 3 and 0 from one tree.
        for number in range(10):
            for name in ('a', 'b'):
                put(self.project, file_record(f'a_cap_{number}_{name}', f'cap/f{number}/{name}.py', [(FEAT, 'implements', 'confirmed')]))
        put(self.project, node_record('n_rule_tree', 'RULE-021', 'L5', 'A rule of twenty unjudged files', content={'description': 'x', 'appliesTo': ['cap/**']}))
        self.reread()
        whole = self.rule('n_rule_tree')['unjudged']['folders']
        with patch.object(gui_focus, 'folder_tree', wraps=gui_focus.folder_tree) as tree, \
                patch.object(gui_focus, 'tree_rows', wraps=gui_focus.tree_rows) as picked, patch.object(gui_lens, 'FOCUS_BYTES', 1):
            with self.assertRaises(RuntimeError):
                gui_lens.focus_rule(self.ctx, 'n_rule_tree')
        self.assertEqual(tree.call_count, 1)
        self.assertEqual([call.args[1] for call in picked.call_args_list], [6, 3, 0])
        self.assertEqual([{name: row[name] for name in ('path', 'files', 'rest')} for row in gui_focus.folder_groups(
            [(f'cap/f{number}/{name}.py', 'confirmed') for number in range(10) for name in ('a', 'b')], 6)], whole)


class BareModelTests(LensCase):
    def test_a_model_without_rules_and_without_files(self):
        # tests/fixtures/minimal has no rule and no registered file.
        found = self.rule(DOM)
        self.assertEqual((found['status'], found['coverage'], found['deviates'], found['unjudged'], found['cli']),
                         ('unscoped', dict.fromkeys(found['coverage'], 0), {'total': 0, 'rows': []}, {'total': 0, 'folders': []}, self.ctx.cli('rules', DOM)))
        self.assertEqual(found['coverage'], rule_scope.files_for_rule(self.project, DOM)['coverage'])
        for artifact_id in ('a_one', 'a_nobody_here'):
            with self.assertRaisesRegex(NotFoundError, f'unknown artifact {artifact_id}'):
                self.file(artifact_id)
        self.assertEqual(self.ladder(DOM, 'down')['total']['files'], 0)

    def test_an_empty_model(self):
        for folder in ('nodes', 'edges'):
            for path in (self.project / 'model' / folder).glob('*.json'):
                path.unlink()
        self.reread()
        for call in (lambda: self.rule(DOM), lambda: self.ladder(DOM, 'up'), lambda: self.file('a_one'), lambda: self.group('a_one', 'units')):
            with self.assertRaises(NotFoundError):
                call()


class FileFocusTests(LensCase):
    def setUp(self):
        super().setUp()
        stock(self.project)
        reach_model(self.project)
        put(self.project, file_record('a_many', 'src/many.py', [
            (FEAT, 'implements', 'confirmed', 'u_zeta'), (FEAT, 'implements', 'confirmed', 'u_alpha'), (FEAT, 'verifies', 'suggested'),
            ('n_rule_a', 'follows', 'confirmed', None, '/content/appliesTo/0'), ('n_rule_a', 'deviates', 'suggested', 'u_alpha'),
            (ARC, 'consumes', 'confirmed'), (UX, 'implements', 'suggested'), ('n_eng_a', 'implements', 'confirmed')],
            units=[('u_zeta', 'zeta', 'src.many marker 3'), ('u_alpha', 'alpha')]))
        self.reread()

    def test_the_groups_are_the_bindings_of_the_file_counted_from_the_record(self):
        records = Records(self.project)
        for artifact in records.files:
            found = self.file(artifact['id'])
            self.assertEqual(found['target'], {'id': artifact['id'], 'path': artifact['path'], 'condition': artifact.get('condition', {}).get('state')})
            expected = {}
            for binding in artifact['bindings']:
                node = records.nodes.get(binding['nodeId'])
                if node:
                    group = expected.setdefault(node['layer'], {'total': 0, 'nodes': set(), 'confirmed': 0, 'suggested': 0, 'relations': {}})
                    group['total'] += 1
                    group['nodes'].add(node['id'])
                    group[binding['status']] += 1
                    group['relations'][binding['relation']] = group['relations'].get(binding['relation'], 0) + 1
            self.assertEqual([group['key'] for group in found['groups']], [layer for layer in LAYERS if layer in expected], artifact['id'])
            for group in found['groups']:
                want = expected[group['key']]
                self.assertEqual((group['total'], group['nodes'], group['confirmed'], group['suggested'], group['relations'], group['line']),
                                 (want['total'], len(want['nodes']), want['confirmed'], want['suggested'], want['relations'],
                                  'solid' if want['confirmed'] else 'dotted'), (artifact['id'], group['key']))
                self.assertEqual(self.every_group_row(artifact['id'], group['key'])[:gui_focus.GROUP_ROWS], group['rows'])
            self.assertEqual(found['units'], {'total': len(artifact.get('units', ())), 'rows': sorted(unit['name'] for unit in artifact.get('units', ()))})

    def test_the_rows_of_a_layer_are_confirmed_first_then_by_node_relation_unit_and_node_path(self):
        rows = self.every_group_row('a_many', 'L6')
        self.assertEqual([(row['id'], row['relation'], row['status'], row['unit'], row['nodePath']) for row in rows],
                         [(FEAT, 'implements', 'confirmed', 'alpha', None), (FEAT, 'implements', 'confirmed', 'zeta', None),
                          (FEAT, 'verifies', 'suggested', None, None)])
        rule = self.every_group_row('a_many', 'L5')
        self.assertEqual([(row['id'], row['relation'], row['status'], row['nodePath']) for row in rule],
                         [('n_eng_a', 'implements', 'confirmed', None), ('n_rule_a', 'follows', 'confirmed', '/content/appliesTo/0'),
                          ('n_rule_a', 'deviates', 'suggested', None)])
        self.assertEqual(self.every_group_row('a_many', 'units'), [{'name': 'alpha'}, {'name': 'zeta'}])
        self.assertNotIn('marker 3', json.dumps([self.file('a_many'), *(self.group('a_many', group) for group in gui_lens.FILE_GROUPS)]),
                         'a unit is named, never located')

    def test_the_rules_of_a_file_are_cores_rules_for_path_and_the_command_prints_their_number(self):
        query = ModelQuery(self.project)
        for artifact_id in sorted(query.artifacts):
            found = self.file(artifact_id)
            path = query.artifacts[artifact_id]['path']
            core = rule_scope.rules_for_path(self.project, path)
            self.assertEqual(found['rules']['summary'], core['summary'], artifact_id)
            self.assertEqual([row['id'] for row in found['rules']['rows']], [row['nodeId'] for row in core['rules']][:gui_lens.RULES_MAX])
            self.assertEqual([(row['judgement'], row['scope'] and row['scope']['matched']) for row in found['rules']['rows']],
                             [(row['judgement'], row['scope'] and row['scope']['matched'][:gui_find.MATCHED_MAX]) for row in core['rules']])
            self.assertEqual(self.every_group_row(artifact_id, 'rules'), [gui_lens._rule_row(query.artifacts[artifact_id], row, None) for row in core['rules']])
            self.assertEqual((found['cli'], found['field']), (self.ctx.cli('rules', '--path', path), 'summary.rules'))
        for artifact_id in ('a_many', 'a_web'):
            words = shlex.split(self.file(artifact_id)['cli'])
            printed = json.loads(subprocess.run([*CLI, *words[1:]], capture_output=True, text=True, encoding='utf-8').stdout)
            self.assertEqual(printed['summary']['rules'], self.file(artifact_id)['rules']['total'])

    def test_a_file_with_no_binding_shows_the_rules_whose_scope_holds_its_path(self):
        found = self.file('a_web')
        self.assertEqual((found['groups'], found['units']['total'], found['left']), ([], 0, {'unreadableNodes': 0}))
        self.assertEqual([(row['id'], row['judgement'], row['scope']) for row in found['rules']['rows']],
                         [('n_rule_a', 'unjudged', {'matched': ['web/{a,b}/**'], 'matchedTotal': 1})])

    def test_a_file_bound_to_a_node_the_model_cannot_read(self):
        put(self.project, file_record('a_ghost', 'src/ghost.py', [('n_nobody_here', 'follows', 'confirmed'), (FEAT, 'implements', 'suggested')]))
        put(self.project, file_record('a_half', 'src/half.py', [('n_nobody_here', 'implements', 'confirmed'), (FEAT, 'implements', 'suggested')]))
        self.reread()
        ghost = self.file('a_ghost')
        self.assertEqual((ghost['rules'], ghost['cli'], ghost['field'], ghost['left']), (None, None, None, {'unreadableNodes': 1}),
                         'Core cannot judge a file that follows a Node it cannot read: no number is shown for its rules')
        self.assertEqual([group['key'] for group in ghost['groups']], ['L6'])
        with self.assertRaisesRegex(ValueError, 'group rules has no answer'):
            self.group('a_ghost', 'rules')
        half = self.file('a_half')
        self.assertEqual((half['left'], half['rules']['total']), ({'unreadableNodes': 1}, 1), 'an implements binding is judged by no rule')
        self.assertIsNone(half['cli'], 'Core refuses the model: no command prints the number')

    def test_errors_of_the_file_routes(self):
        with self.assertRaisesRegex(NotFoundError, f'unknown artifact {DOM}'):
            self.file(DOM)
        with self.assertRaisesRegex(NotFoundError, 'unknown node a_many'):
            self.rule('a_many')
        for group, message in ((None, 'group is required: one of L0, L1, L2, L3, L4, L5, L6, units, rules'), ('', 'group is required'),
                               ('L7', 'group must be one of: L0, L1'), ('implements', 'group must be one of')):
            with self.assertRaisesRegex(ValueError, message):
                gui_lens.focus_file_group(self.ctx, 'a_nobody_here', group)
        with self.assertRaisesRegex(ValueError, 'limit must be an integer 1..50'):
            gui_lens.focus_file_group(self.ctx, 'a_many', 'L6', None, '51')
        self.assertEqual(self.group('a_many', 'L0'), {'id': 'a_many', 'group': 'L0', 'total': 0, 'offset': 0, 'limit': 50, 'cut': None, 'rows': []})
        far = self.group('a_many', 'units', offset='1000000000')
        self.assertEqual((far['rows'], far['total'], far['offset']), ([], 2, 10 ** 9))

    def test_an_unreadable_file_record_answers_as_a_broken_record(self):
        (self.project / 'model/artifacts/a_bad.json').write_text('{"id": "a_bad", ', encoding='utf-8')
        self.serve()
        reference = self.get('/api/focus/file/a_bad', 400)['error']
        self.assertEqual({name: reference[name] for name in ('code', 'entity', 'id', 'path', 'cause')},
                         {'code': 'BROKEN_RECORD', 'entity': 'artifact', 'id': 'a_bad', 'path': 'model/artifacts/a_bad.json', 'cause': 'invalid_json'})
        self.assertEqual(self.get('/api/focus/file/a_bad/group?group=units', 400)['error'], reference)
        self.assertEqual(self.get('/api/focus/file/a_many')['result']['target']['id'], 'a_many', 'every other file still answers')

    def wide_file(self):
        """A file of a path of 304 characters bound to 300 Nodes of every layer, with Korean titles of 200 characters, through 40 units."""
        long_path = 'src/' + '아주_긴_폴더_이름/' * 30 + 'file.py'
        ids = []
        for number in range(300):
            ids.append(put(self.project, node_record(f'n_wide_{number:03d}', f'WIDE-{number:03d}', LAYERS[number % 7], ('아주 긴 한국어 제목 ' * 25)[:200])))
        units = [(f'u_{number:03d}', '단위_이름_' * 20 + str(number)) for number in range(40)]
        put(self.project, file_record('a_wide', long_path, [(node_id, ('implements', 'consumes', 'verifies')[number % 3], 'confirmed', units[number % 40][0])
                                                            for number, node_id in enumerate(ids)], units=units))
        self.reread()
        return 'a_wide'

    def test_a_long_path_bound_to_hundreds_of_nodes_is_within_the_caps(self):
        answer = gui_lens.focus_file(self.ctx, self.wide_file())
        found = answer['result']
        self.assertLessEqual(len(gui_api.json_body(answer)), gui_focus.FOCUS_BYTES)
        self.assertEqual(sum(group['total'] for group in found['groups']), 300)
        self.assertEqual((found['units']['total'], found['cli']), (40, None), 'a path of over 240 characters names no command: cut, it would name another file')
        self.assertTrue(found['target']['path'].startswith(gui_focus.ELLIPSIS))
        self.assertIsNotNone(found['cut'])
        cut = found['cut']['rows']
        self.assertTrue(all(len(group['rows']) == min(gui_lens.GROUP_ROWS, cut, group['total']) for group in found['groups']))
        self.assertEqual(len(found['units']['rows']), min(gui_lens.UNITS_MAX, cut, 40))
        rows = len(found['units']['rows']) + sum(len(group['rows']) for group in found['groups']) + len(found['rules']['rows'])
        self.assertLessEqual(rows, gui_lens.UNITS_MAX + len(LAYERS) * gui_lens.GROUP_ROWS + gui_lens.RULES_MAX)
        self.assertEqual(gui_lens.UNITS_MAX + len(LAYERS) * gui_lens.GROUP_ROWS + gui_lens.RULES_MAX, 82, 'the rows of contract section 6')
        for group in (*(group['key'] for group in found['groups']), 'units', 'rules'):
            total = self.group('a_wide', group)['total']
            for offset in range(0, max(total, 1), 50):
                page = gui_lens.focus_file_group(self.ctx, 'a_wide', group, str(offset))
                self.assertLessEqual(len(gui_api.json_body(page)), gui_find.LIST_BYTES)
                self.assertLessEqual(len(page['result']['rows']), 50)

    def test_a_wide_file_tries_every_step_of_the_contract_in_its_order(self):
        artifact = self.wide_file()
        assert_cut_in_the_contracts_order(self, lambda: gui_lens.focus_file(self.ctx, artifact))

    def test_a_layer_of_more_bindings_than_a_group_carries_shows_its_first_rows(self):
        ids = [put(self.project, node_record(f'n_lth_{number}', f'LTH-{number:03d}', 'L3', f'A screen {number}')) for number in range(8)]
        put(self.project, file_record('a_eight', 'src/eight.py', [(node_id, 'implements', 'confirmed') for node_id in ids]))
        self.reread()
        found = self.file('a_eight')
        self.assertIsNone(found['cut'])
        group = next(group for group in found['groups'] if group['key'] == 'L3')
        self.assertEqual((group['total'], group['nodes'], len(group['rows'])), (8, 8, gui_lens.GROUP_ROWS))
        self.assertEqual(group['rows'], self.every_group_row('a_eight', 'L3')[:gui_lens.GROUP_ROWS], 'the first rows of the group route, in its order')

    def test_a_page_of_the_rules_of_a_file_cuts_its_texts_then_the_bindings_of_its_rows(self):
        artifact_id = ruled_file(self.project, 4)
        self.reread()
        chars = [{'chars': chars} for chars in gui_focus.CUT_CHARS]
        rules = assert_list_cut_in_order(self, lambda: gui_lens.focus_file_group(self.ctx, artifact_id, 'rules'),
                                         [None, *chars, *({'chars': gui_focus.CUT_CHARS[-1], 'bindings': most} for most in gui_find.BINDING_STEPS)])
        self.assertRegex(rules, r'^a page of a file group with every text and list cut is over \d+ bytes$')
        page = gui_lens.focus_file_group(self.ctx, artifact_id, 'rules')['result']
        self.assertEqual([(row['bindingTotal'], len(row['bindings'])) for row in page['rows']], [(7, gui_find.BINDINGS_MAX)] * 4, 'uncut: six of seven')
        # A row of a layer is one binding: its page cuts its texts only.
        assert_list_cut_in_order(self, lambda: gui_lens.focus_file_group(self.ctx, artifact_id, 'L5'), [None, *chars])


class ContractTests(LensCase):
    """One file says what the answers of stage P3 look like, to the server and to the page: lens-contract.json.

    The real routes are held to its samples here: the same fields, of the same JSON types, null where a
    sample is null, and no field more. The page's tests build the answers of their stand-in server from the
    same samples, and a read of a field that no sample has fails there (lens-contract.mjs).
    """

    def setUp(self):
        super().setUp()
        self.contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
        self.routes, self.values = self.contract['routes'], self.contract['values']

    def serve_on(self, store):
        server = make_server(store, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port, self.token = server.server_address[1], server.app.token
        self.app = Path(store).parent
        return server

    def collect(self):
        """Answers of a few small stores that between them hold every case the samples show."""
        answers = {name: [] for name in self.routes}
        launchers = []

        def ask(name, path, **arguments):
            answers[name].append(self.get(path + ('?' + urlencode(arguments) if arguments else '')))

        def lists(**arguments):
            ask(arguments['kind'], '/api/find', **arguments)

        # 1. The model of the reach and the rules of P2.
        stock(self.project)
        reach_model(self.project)
        put(self.project, file_record('a_many', 'src/many.py', [(FEAT, 'implements', 'confirmed', 'u_alpha'), ('n_rule_a', 'follows', 'confirmed', None, '/content/x'),
                                                               (ARC, 'consumes', 'suggested'), (FEAT, 'verifies', 'suggested')], units=[('u_alpha', 'alpha')]))
        put(self.project, file_record('a_unit_dev', 'src/unit_dev.py', [('n_rule_a', 'deviates', 'confirmed', 'u_handler')], units=[('u_handler', 'handler')]))
        put(self.project, node_record('n_rule_alone', 'RULE-050', 'L5', 'A rule nothing touches', content={'description': 'x', 'appliesTo': ['lib/**']}))
        self.serve_on(self.project)
        launchers.append(self.get('/api/home')['result'])
        for node_id, direction in ((DOM, 'down'), ('n_feat_b', 'up'), ('n_rule_alone', 'down')):
            ask('ladder', f'/api/focus/node/{node_id}/reach', dir=direction)
        for node_id in ('n_rule_a', 'n_rule_prose', FEAT):
            ask('rule', f'/api/focus/rule/{node_id}')
        for artifact_id in sorted(ModelQuery(self.project).artifacts):  # every file of the store, whatever binds it
            ask('file', f'/api/focus/file/{artifact_id}')
        for group, arguments in (('L6', {}), ('L5', {}), ('units', {}), ('rules', {}), ('L0', {}), ('units', {'offset': 50})):
            ask('fileGroup', '/api/focus/file/a_many/group', group=group, **arguments)
        for artifact_id in ('a_unit_dev', 'a_out'):
            ask('fileGroup', f'/api/focus/file/{artifact_id}/group', group='rules')
        for arguments in ({}, {'mark': 'confirmed'}, {'layer': 'L3', 'mark': 'suggested'}, {'layer': 'L6', 'mark': 'files'}, {'mark': 'files'},
                          {'mark': 'breaks'}):
            lists(kind='reach', node=DOM, dir='down', **arguments)
        lists(kind='reach', node=DOM, dir='up', mark='breaks')
        lists(kind='reach', node='n_lost', dir='up')
        for arguments in ({}, {'breaks': 'some'}, {'breaks': 'none'}):
            lists(kind='workflows', **arguments)
        # 2. A store with broken records, where Core refuses the model: a rule in prose, and a reach with unreadable records around it.
        broken = broken_project(self, 'missing_title')
        put(broken, node_record('n_rule_x', 'RULE-900', 'L5', 'A rule in prose', content={'description': 'x', 'appliesTo': 7}))
        put(broken, file_record('a_ghost', 'src/ghost.py', [('n_nobody_here', 'deviates', 'confirmed'), (BROKEN_NODE, 'implements', 'suggested')]))
        self.serve_on(broken)
        ask('rule', '/api/focus/rule/n_rule_x')
        ask('file', '/api/focus/file/a_ghost')
        edges = [json.loads(path.read_text(encoding='utf-8')) for path in sorted((broken / 'model/edges').glob('*.json'))]
        near = next(edge['to'] for edge in edges if edge['from'] == BROKEN_NODE)
        lists(kind='reach', node=near, dir='down', mark='confirmed')
        # 3. An empty model.
        empty = example_copy(self)
        for folder in ('nodes', 'edges'):
            for path in (empty / 'model' / folder).glob('*.json'):
                path.unlink()
        self.serve_on(empty)
        launchers.append(self.get('/api/home')['result'])
        lists(kind='workflows')
        # 4. A model of long texts: every answer has to cut them. JSON writes a control character with six bytes.
        wide = example_copy(self)
        put(wide, node_record('n_flow', 'FLOW-001', 'L1', '\x01' * 200, content={'description': 'x', 'appliesTo': [*WIDE_GLOBS, 'deep/**']}))
        for number in range(60):
            put(wide, node_record(f'n_wide_{number:02d}', f'WIDE-{number:03d}', 'L3', '\x01' * 200))
            put(wide, node_record(f'n_flow_{number:02d}', f'FLOW-{number + 100:03d}', 'L1', '\x01' * 200))
            put(wide, edge_record(f'e_wide_{number:02d}', f'n_wide_{number:02d}', 'n_flow', status='suggested' if number % 2 else 'confirmed'))
        wide_files(wide, 'n_flow')
        for number in range(60):
            put(wide, file_record(f'a_deep_{number:02d}', f'deep/{"깊은폴더" * 60}/{number:02d}.py', [('n_flow', 'deviates', 'suggested' if number % 2 else 'confirmed')],
                                  condition='stale' if number % 3 == 0 else None))
        put(wide, file_record('a_wide_one', 'src/' + 'p' * 300 + '.py', [(f'n_wide_{number:02d}', 'implements', 'suggested') for number in range(60)],
                              units=[(f'u_{number:03d}', '\x01' * 390 + str(number)) for number in range(30)], condition='dead'))
        self.serve_on(wide)
        ask('ladder', '/api/focus/node/n_flow/reach', dir='down')
        ask('rule', '/api/focus/rule/n_flow')
        ask('file', '/api/focus/file/a_wide_one')
        ask('fileGroup', '/api/focus/file/a_wide_one/group', group='L3')
        lists(kind='reach', node='n_flow', dir='down')
        lists(kind='workflows')
        for name in ('ladder', 'rule', 'file', 'fileGroup', 'reach', 'workflows'):
            self.assertIsNotNone(answers[name][-1]['result']['cut'], name)
        # 5. Rows that name many bindings through long names: the files of a reach and the rules of a file carry fewer of them.
        bound = example_copy(self)
        root, ruled = bound_model(bound, 50), ruled_file(bound)
        self.serve_on(bound)
        lists(kind='reach', node=root, dir='down', mark='files')
        ask('fileGroup', f'/api/focus/file/{ruled}/group', group='rules')
        for name in ('reach', 'fileGroup'):
            self.assertEqual(answers[name][-1]['result']['cut'], {'chars': gui_focus.CUT_CHARS[-1], 'bindings': gui_find.BINDING_STEPS[0]}, name)
        return answers, launchers

    def test_the_real_routes_answer_in_the_shape_of_the_samples(self):
        answers, launchers = self.collect()
        self.assertEqual(sorted(self.routes), sorted(['ladder', 'rule', 'file', 'fileGroup', 'reach', 'workflows']))
        for name, route in self.routes.items():
            # What the page's suite leaves alone (lens-contract.mjs passes `opaque` to shapeOf) this suite leaves alone too: one file, one reading.
            opaque = set(route.get('opaque', ()))
            self.assertEqual(shape(answers[name], opaque), shape(route['samples'].values(), opaque),
                             f'{name}: the answers of the real route (first) and the samples of {CONTRACT.name} (second) differ')
        self.assertEqual({name: route.get('opaque') for name, route in self.routes.items() if route.get('opaque')},
                         {'file': ['result.groups[].relations']}, 'an object keyed by relation: its keys are values, checked on their own')
        # `relations` is keyed by relation, so the keys are values: some of the code relations, each with its number of bindings.
        relations = [group['relations'] for answer in answers['file'] for group in answer['result']['groups']]
        self.assertTrue(all(set(found) <= set(self.values['codeRelations']) and all(isinstance(n, int) and n > 0 for n in found.values())
                            for found in relations))
        self.assertEqual({name for found in relations for name in found}, set(self.values['codeRelations']), 'every relation seen once')
        found = [launcher for home in launchers for launcher in home['launchers'] if launcher['key'] == 'workflows']
        self.assertEqual(shape(found), shape(self.contract['launchers'].values()))
        self.assertEqual({(launcher['key'], json.dumps(launcher['opens']), json.dumps(launcher['ofOpens'])) for launcher in found},
                         {(self.values['launcher']['key'], json.dumps(self.values['launcher']['opens']), json.dumps(self.values['launcher']['ofOpens']))})
        values = self.values
        rows = {name: {row['why']['kind'] for answer in answers[name] for row in answer['result']['rows']} for name in ('reach', 'workflows')}
        self.assertEqual(rows, {name: set(kinds) for name, kinds in values['whyKinds'].items()})
        self.assertLessEqual({answer['result']['head']['title'] for name in ('reach', 'workflows') for answer in answers[name]}, set(values['titles']))
        self.assertLessEqual({row['status'] for answer in answers['rule'] for row in [answer['result']]}, set(values['ruleStatuses']))
        for answer in answers['ladder']:
            for row in answer['result']['breaks']['rows']:
                review = row['why']['review']
                if review:
                    self.assertEqual(review['address'], values['addresses']['review'].replace('{dir}', answer['result']['dir'])
                                     .replace('{target}', answer['result']['target']['id']).replace('{id}', row['id']))

    def test_the_saved_real_answers_are_what_the_route_answers(self):
        # lens-contract.test.mjs runs these through the checks of lens-contract.mjs (answerFaults and a read of every field through
        # `strict`): the answer of every file of a fixture, as the real route gives it, is one the page's suite accepts.
        saved = self.contract['realAnswers']['file']
        self.assertEqual(real_file_answers(self), saved['answers'],
                         f'the saved answers of {CONTRACT.name} are not what the route answers now: write them again with '
                         f'PYTHONPATH=src python3 tests/test_gui_lens.py --write')
        self.assertEqual({relation for answer in saved['answers'] for group in answer['result']['groups'] for relation in group['relations']},
                         set(self.values['codeRelations']), 'every code relation is in a saved answer')

    def test_the_values_and_the_arguments_are_the_servers(self):
        values = self.values
        self.assertEqual({name: values[name] for name in ('layers', 'dirs', 'reachMarks', 'breaks', 'bases', 'statuses', 'expectations', 'codeRelations',
                                                          'fileGroups', 'kinds')},
                         {'layers': list(LAYERS), 'dirs': list(gui_reach.DIRS), 'reachMarks': list(gui_reach.MARKS), 'breaks': list(gui_find.BREAKS),
                          'bases': list(gui_reach.BASES), 'statuses': list(gui_focus.STATUSES), 'expectations': list(gui_focus.EXPECTATIONS),
                          'codeRelations': list(gui_focus.CODE_RELATIONS), 'fileGroups': list(gui_lens.FILE_GROUPS), 'kinds': ['reach', 'workflows']})
        self.assertEqual({name: values[name] for name in ('breaksMax', 'focusBytes', 'listBytes', 'page', 'groupRows', 'rowSteps', 'deviatesRows', 'patternsMax',
                                                          'issuesMax', 'unitsMax', 'rulesMax', 'foldersMax', 'bindingsMax', 'bindingSteps', 'matchedMax', 'keyChars',
                                                          'pathChars', 'unitChars', 'patternChars', 'problemChars', 'nodePathChars', 'cutChars', 'ellipsis',
                                                          'reachKept', 'steps')},
                         {'breaksMax': gui_reach.BREAKS_MAX, 'focusBytes': gui_focus.FOCUS_BYTES, 'listBytes': gui_find.LIST_BYTES, 'page': gui_find.PAGE,
                          'groupRows': gui_lens.GROUP_ROWS, 'rowSteps': list(gui_lens.ROW_STEPS), 'deviatesRows': gui_lens.DEVIATES_ROWS,
                          'patternsMax': gui_lens.PATTERNS_MAX, 'issuesMax': gui_lens.ISSUES_MAX, 'unitsMax': gui_lens.UNITS_MAX, 'rulesMax': gui_lens.RULES_MAX,
                          'foldersMax': gui_lens.FOLDERS_MAX, 'bindingsMax': gui_find.BINDINGS_MAX, 'bindingSteps': list(gui_find.BINDING_STEPS),
                          'matchedMax': gui_find.MATCHED_MAX,
                          'keyChars': gui_focus.KEY_CHARS, 'pathChars': gui_find.PATH_CHARS, 'unitChars': gui_find.UNIT_CHARS,
                          'patternChars': gui_find.PATTERN_CHARS, 'problemChars': gui_lens.PROBLEM_CHARS, 'nodePathChars': gui_focus.NODE_PATH_CHARS,
                          'cutChars': list(gui_focus.CUT_CHARS), 'ellipsis': gui_focus.ELLIPSIS, 'reachKept': gui_reach.REACH_KEPT, 'steps': len(LAYERS)})
        self.assertEqual(values['coverageOpens'], COVERAGE_OPENS)
        self.assertEqual(values['reachArgument']['pattern'], '^' + gui_review.REACH.pattern + '$')
        self.assertEqual(values['reachArgument']['alone'], list(gui_review.REACH_ALONE))
        self.assertEqual((self.routes['ladder']['arguments'], self.routes['fileGroup']['arguments']),
                         ({'accepted': ['dir'], 'required': ['dir']}, {'accepted': list(gui_lens.FILE_GROUP_ARGS), 'required': ['group']}))
        for kind in ('reach', 'workflows'):
            self.assertEqual(self.routes[kind]['arguments']['accepted'], ['kind', *gui_find.KIND_ARGS[kind], 'offset', 'limit'], kind)
        self.assertEqual(self.routes['reach']['arguments']['required'], ['kind', 'node', 'dir'])
        stock(self.project)
        self.reread()
        for other in set(gui_find.FIND_ARGS) - set(self.routes['reach']['arguments']['accepted']):
            with self.assertRaisesRegex(ValueError, f'kind reach does not take {other}', msg=other):
                self.list_of(kind='reach', node=DOM, dir='down', **{other: 'L1'})
        for name in ('node', 'dir'):
            with self.assertRaises(ValueError, msg=name):
                self.list_of(**{key: value for key, value in {'kind': 'reach', 'node': DOM, 'dir': 'down'}.items() if key != name})

    def test_the_error_samples_are_what_the_routes_answer(self):
        errors = self.contract['errors']
        stock(self.project)
        self.reread()
        self.serve()
        for name, path in (('a direction the ladder does not have', f'/api/focus/node/{DOM}/reach?dir=left'),
                           ('a ladder asked without a direction', f'/api/focus/node/{DOM}/reach'),
                           ('a Node the model does not have', '/api/focus/rule/n_nobody_here'),
                           ('a file the model does not have', '/api/focus/file/a_nobody_here'),
                           ('a group the file does not have', '/api/focus/file/a_one/group?group=L9'),
                           ('a list of the reach without its Node', '/api/find?kind=reach&dir=down'),
                           ('a mark the reach does not have', f'/api/find?kind=reach&node={DOM}&dir=down&mark=none'),
                           ('a value of breaks outside its list', '/api/find?kind=workflows&breaks=all'),
                           ('a reach that is not three parts', f'/api/find?kind=suggested_edges&reach=down.{DOM}'),
                           ('a reach given with another narrowing argument', f'/api/find?kind=suggested_edges&reach=down.{DOM}.{UX}&pair=L3-L1')):
            self.assertEqual(self.get(path, errors[name]['status']), errors[name]['body'], name)
        kind_error(self, errors['a kind the route does not have'])
        forbidden = errors['a request without the token or from another origin']
        self.assertEqual(self.get(f'/api/focus/rule/{DOM}', forbidden['status'], token=False), forbidden['body'])
        self.assertEqual(self.get('/api/focus/file/a_one', forbidden['status'], headers={'Origin': 'http://evil.example'}), forbidden['body'])
        busy = errors['the store is being written']
        self.assertEqual((busy['status'], shape([busy['body']])), (423, shape([self.contract['error']])))


def assert_cut_in_the_contracts_order(case, call):
    """`call()` (rule Focus or file Focus) is cut in every step of the contract, in its order, and the first step that fits is sent.

    The cap is set one byte below the answer that fitted last, so the next answer is the next step whose answer is smaller; at the
    end, with every text and list cut, an answer that still does not fit is refused (the server answers 500 INTERNAL_ERROR).
    """
    call()  # the first answer of a snapshot says `cached: false`, a byte more than the answers after it
    expected = [None, *({'rows': gui_lens.ROW_STEPS[0], 'chars': chars} for chars in gui_focus.CUT_CHARS),
                *({'rows': rows, 'chars': gui_focus.CUT_CHARS[-1]} for rows in gui_lens.ROW_STEPS[1:])]
    seen, most = [], 10 ** 9
    while len(seen) <= len(expected):
        with patch.object(gui_lens, 'FOCUS_BYTES', most):
            try:
                answer = call()
            except RuntimeError as error:
                case.assertIn('with every text and list cut is over', str(error))
                break
        size = len(gui_api.json_body({**answer, 'gui': {**answer['gui'], 'elapsedMs': 0.0}}))
        case.assertLessEqual(size + gui_focus.ELAPSED_ROOM, most, 'never more than the cap')
        seen.append(answer['result']['cut'])
        most = size + gui_focus.ELAPSED_ROOM - 1
    case.assertEqual(seen, expected, 'every step of the contract is tried in its order: texts first, then rows')


def real_file_answers(case):
    """[the answer of GET /api/focus/file/{id}] of every file of real_files on a copy of tests/fixtures/minimal, in ID order.

    The parts that are the machine's are written as the samples write them: `gui` is the first file sample's, and the command
    names the project SAVED_PROJECT (after it was checked to be the one the server builds).
    """
    real_files(case.project)
    case.reread()
    gui = next(iter(json.loads(CONTRACT.read_text(encoding='utf-8'))['routes']['file']['samples'].values()))['gui']
    answers = []
    for artifact_id in sorted(ModelQuery(case.project).artifacts):
        result = gui_lens.focus_file(case.ctx, artifact_id)['result']
        if result['cli'] is not None:
            path = result['target']['path']
            case.assertEqual(result['cli'], case.ctx.cli('rules', '--path', path))
            result['cli'] = case.ctx.cli('rules', '--path', path, project=False) + ' --project ' + SAVED_PROJECT
        answers.append({'result': result, 'gui': gui})
    return answers


if __name__ == '__main__':
    if sys.argv[1:] == ['--write']:
        case = ContractTests('setUp')
        case.setUp()
        try:
            contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
            contract['realAnswers']['file']['answers'] = real_file_answers(case)
            CONTRACT.write_text(json.dumps(contract, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')
        finally:
            case.doCleanups()
        print(CONTRACT)
    else:
        unittest.main()
