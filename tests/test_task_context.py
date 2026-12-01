"""`inspan context --task`: Core picks the Nodes a ticket is about and hands them over with their content.

Loop-14 builders read repo docs some 280 to 450 times against 41 Inspan reads: `context` listed Node titles only, no
command turned a ticket into the Nodes it touches, and Korean ticket words ("작업관리자를") matched nothing.
These tests pin the selection (terms, weights, neighbours, budget) and the root-first content of `context NODE`.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import io
import json
import os
import unittest

from test_gui_focus import edge_record, node_record, put
from test_session_start import BundleCase
from inspan.core.model_store import read_snapshot
from inspan.core.query import ModelQuery, TASK_NEIGHBOURS, task_terms
from inspan.ai import claude_hook


def korean_model(store):
    """Six Nodes about a warehouse; the manager rule links to the state rule and to the team table."""
    nodes = [
        node_record('n_mgr', 'DOM-010', 'L1', '창고 작업관리자와 작업 승인',
                    content={'conditions': ['창고당 작업관리자 1명', '승인은 작업관리자만']}),
        node_record('n_state', 'DOM-015', 'L1', '작업 상태', content={'states': ['CREATED', 'APPROVED']}),
        node_record('n_team', 'ARC-010', 'L4', 'team / team_member', content={'columns': ['team_id', 'warehouse_id']}),
        node_record('n_stock', 'DOM-020', 'L1', '재고 반영', content={'rule': '완료 시 재고 반영'}),
        node_record('n_old', 'DOM-099', 'L1', '옛 작업관리자 규칙', lifecycle='deprecated',
                    content={'rule': '작업관리자 승인'}),
        node_record('n_big', 'FND-002', 'L0', '창고 개요', content={'description': '창고 ' * 3000}),
    ]
    for node in nodes:
        put(store, node)
    put(store, edge_record('e_mgr_state', 'n_state', 'n_mgr'))
    put(store, edge_record('e_mgr_team', 'n_mgr', 'n_team'))
    put(store, edge_record('e_rel', 'n_mgr', 'n_stock', type='related_to'))


class TaskTermTests(unittest.TestCase):
    def test_a_noun_ending_in_ui_keeps_two_letters(self):
        self.assertEqual(task_terms('문의 회의를'), ['문의', '회의를', '회의'])

    def test_korean_particles_and_endings_leave_the_stem_beside_the_word(self):
        self.assertEqual(task_terms('작업관리자를 팀으로 배정한다'),
                         ['작업관리자를', '작업관리자', '팀으로', '팀', '배정한다', '배정'])
        self.assertEqual(task_terms('API 경로 /api/teams'), ['api', '경로', 'teams'])
        self.assertEqual(task_terms('팀을 을'), ['팀을', '팀'], 'a one-letter word drops; a stem keeps one letter')


class TaskSelectionTests(BundleCase):
    def setUp(self):
        super().setUp()
        korean_model(self.store)
        self.q = ModelQuery(self.store)

    def test_seeds_rank_by_weighted_terms_and_leave_out_deprecated_nodes(self):
        seeds = self.q.task_seeds('작업관리자를 팀으로 배정한다. 창고마다 작업관리자 1명은 안 됨.')
        keys = [node['key'] for node, _, _ in seeds]
        self.assertEqual(keys[0], 'DOM-010')
        self.assertNotIn('DOM-099', keys, 'deprecated')
        self.assertIn('작업관리자', seeds[0][2])

    def test_a_key_written_in_the_text_is_a_seed(self):
        seeds = self.q.task_seeds('DOM-020 고친다')
        self.assertEqual(seeds[0][0]['key'], 'DOM-020')
        self.assertEqual(seeds[0][2][0], 'DOM-020')

    def test_a_key_is_matched_as_a_whole_token(self):
        from inspan.core.query import TASK_KEY
        self.assertEqual(TASK_KEY.findall('DOM-123A 와 DOM-010, xDOM-020'), ['DOM-123A', 'DOM-010'])

    def test_a_small_model_counts_every_matching_term(self):
        q = ModelQuery(self.store)
        q.nodes = {'n_mgr': q.nodes['n_mgr']}
        self.assertEqual([n['key'] for n, _, _ in q.task_seeds('창고 작업관리자')], ['DOM-010'])

    def test_no_match_is_an_empty_choice(self):
        self.assertEqual(self.q.task_seeds('zzzz qqqq'), [])
        self.assertEqual(self.q.task_subgraph('zzzz qqqq')['nodes'], [])

    def test_subgraph_adds_confirmed_neighbours_and_fits_content_to_the_budget(self):
        result = self.q.task_subgraph('작업관리자 승인')
        by_key = {item['node']: item for item in result['nodes']}
        self.assertEqual(by_key['DOM-010']['basis'], 'seed')
        self.assertEqual(by_key['ARC-010'], {**by_key['ARC-010'], 'basis': 'neighbour', 'via': 'DOM-010'})
        self.assertNotIn('DOM-020', by_key, 'related_to is not followed')
        self.assertIn({'from': 'DOM-015', 'type': 'depends_on', 'to': 'DOM-010'}, result['edges'])
        self.assertEqual(result['content']['DOM-010'], self.q.nodes['n_mgr']['content'])
        self.assertLessEqual(len(result['nodes']) - len(result['seeds']), TASK_NEIGHBOURS)
        small = self.q.task_subgraph('창고 작업관리자', max_chars=200)
        self.assertIn('FND-002', small['omitted'] + [i['node'] for i in small['nodes'] if i['node'] in small['content']])
        self.assertLessEqual(sum(len(json.dumps(c, ensure_ascii=False)) for c in small['content'].values()), 200)
        self.assertEqual(set(small['content']) | set(small['omitted']), {i['node'] for i in small['nodes']})

    def test_context_node_fills_the_root_content_first(self):
        result = self.q.context('n_mgr', 1, max_chars=1500)
        self.assertIn('n_mgr', result['content'])

    def test_cli_task_bundle_json_text_and_refusals(self):
        before = read_snapshot(self.store)
        bundle = self.inspan('context', '--task', '작업관리자를 팀으로 배정한다', '--format', 'json')
        task = bundle['scope']['task']
        self.assertEqual(task['seeds'][0]['node'], 'DOM-010')
        self.assertEqual(bundle['scope']['paths'], [])
        text = self.inspan('context', '--task', '작업관리자를 팀으로 배정한다', '--summary', raw=True)
        self.assertIn('Task model (Core chose these Nodes', text)
        self.assertIn('DOM-010 창고 작업관리자와 작업 승인', text)
        self.assertIn('"창고당 작업관리자 1명"', text)
        self.assertNotIn('Scope:', text)
        task_file = self.app / 'ticket.md'
        task_file.write_text('DOM-020 고친다', encoding='utf-8')
        from_file = self.inspan('context', '--task-file', task_file, '--format', 'json')
        self.assertEqual(from_file['scope']['task']['seeds'][0]['node'], 'DOM-020')
        self.assertEqual(self.inspan('context', 'DOM-010', '--task', 'x', code=2)['code'], 'INVALID_INPUT')
        self.assertEqual(self.inspan('context', '--task', ' ', code=2)['code'], 'INVALID_INPUT')
        self.assertEqual(self.inspan('context', '--task', 'a', '--task-file', task_file, code=2)['code'],
                         'INVALID_INPUT')
        self.assertEqual(read_snapshot(self.store), before, 'read-only')

    def test_a_task_naming_a_managed_file_leaves_it_out_of_the_scope(self):
        bundle = self.inspan('context', '--task', '.inspan/config.json 와 작업관리자', '--format', 'json')
        self.assertEqual(bundle['scope']['paths'], [])
        self.assertEqual(bundle['scope']['task']['seeds'][0]['node'], 'DOM-010')

    def test_a_file_the_task_names_joins_the_scope(self):
        target = self.app / 'src' / 'team.py'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('x = 1\n', encoding='utf-8')
        bundle = self.inspan('context', '--task', 'src/team.py 에 팀 배정 추가', '--format', 'json')
        self.assertEqual([item['path'] for item in bundle['scope']['paths']], ['src/team.py'])


def tree(folder):
    """Every file under `folder` with its bytes: a hook writes nothing."""
    return {path: path.read_bytes() for path in sorted(folder.rglob('*')) if path.is_file()}


class ContextHookTests(BundleCase):
    """`inspan hook claude-prompt` (UserPromptSubmit) and `claude-session-start` (SessionStart): what a session is
    given without asking. Read-only, silent outside a project and when nothing matches, exit 0 always."""

    def setUp(self):
        super().setUp()
        korean_model(self.store)
        self.inspan('context', '--format', 'json')  # an inspan command has run: the runtime lock file exists

    def run_hook(self, name, payload):
        out = io.StringIO()
        self.assertEqual(claude_hook.run_hook(name, io.BytesIO(json.dumps(payload).encode()), out), 0)
        return json.loads(out.getvalue())['hookSpecificOutput'] if out.getvalue() else None

    def test_a_prompt_gets_the_nodes_it_is_about_and_nothing_is_written(self):
        before = tree(self.app)
        said = self.run_hook('claude-prompt', {'cwd': str(self.app), 'prompt': '작업관리자를 팀으로 배정한다'})
        self.assertEqual(said['hookEventName'], 'UserPromptSubmit')
        text = said['additionalContext']
        self.assertTrue(text.startswith('Inspan note for this prompt (read-only)'))
        self.assertIn('DOM-010 창고 작업관리자와 작업 승인', text)
        self.assertIn('"창고당 작업관리자 1명"', text)
        self.assertLessEqual(len(text), claude_hook.MAX_CONTEXT)
        self.assertEqual(tree(self.app), before)

    def test_the_hooks_leave_a_missing_transaction_index_unwritten(self):
        # A journal the index does not list yet (a pull brought it): the read gate alone would rewrite the index.
        import shutil
        from project_support import TODOLIST
        journal = next((TODOLIST / 'transactions').iterdir())
        (self.store / 'transactions').mkdir(exist_ok=True)
        (self.store / 'cache').mkdir(exist_ok=True)
        shutil.copytree(journal, self.store / 'transactions' / journal.name)
        index = self.store / 'cache' / 'transactions-index.json'
        index.unlink(missing_ok=True)
        before = tree(self.app)
        self.assertIsNotNone(self.run_hook('claude-session-start', {'cwd': str(self.app)}))
        self.assertIsNotNone(self.run_hook('claude-prompt', {'cwd': str(self.app), 'prompt': '작업관리자 승인'}))
        self.assertFalse(index.exists())
        self.assertEqual(tree(self.app), before)

    def test_a_prompt_without_a_match_or_outside_a_project_is_silent(self):
        for payload in ({'cwd': str(self.app), 'prompt': 'ㅇㅇ 진행해'}, {'cwd': str(self.app), 'prompt': ' '},
                        {'cwd': os.path.dirname(str(self.app)), 'prompt': '작업관리자'}, {'prompt': '작업관리자'}, []):
            with self.subTest(payload=payload):
                self.assertIsNone(self.run_hook('claude-prompt', payload))

    def test_a_session_starts_with_the_harness_note(self):
        said = self.run_hook('claude-session-start', {'cwd': str(self.app), 'source': 'startup'})
        self.assertEqual(said['hookEventName'], 'SessionStart')
        self.assertIn('is the harness of this project', said['additionalContext'])
        self.assertIn('inspan context --task', said['additionalContext'])
        live = sum(1 for node in ModelQuery(self.store).nodes.values() if node.get('lifecycle') != 'deprecated')
        self.assertIn(f'({live} Nodes:', said['additionalContext'], 'deprecated Nodes are left out')
        self.assertRegex(said['additionalContext'], r'confirmed \d+ / draft \d+ / estimate \d+\)')


if __name__ == '__main__':
    unittest.main()
