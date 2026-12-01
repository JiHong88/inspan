"""Estimate standing is explicit in sessions, GUI and generated output, without strengthening it into a rule."""
import _paths  # noqa: F401
from types import SimpleNamespace
import unittest

from inspan.report.session_start import _node_index, _index_line, task_text
from inspan.report.view_renderer import _badges
from inspan.report.scope_gate import owned, work_scope


def inferred():
    return {'id': 'qi_window', 'status': 'open', 'blocking': False, 'guess': 'Seven days', 'question': 'Business days?'}


def node(identifier, lifecycle='draft', estimate=False):
    return {'id': identifier, 'key': identifier.upper(), 'layer': 'L0', 'type': 'goal', 'title': 'Return window',
            'revision': 1, 'lifecycle': lifecycle, 'content': {'description': 'Window', **({'x-inferred': [inferred()]} if estimate else {})}}


class EstimateSurfaceTests(unittest.TestCase):
    def test_index_marks_draft_and_estimate_and_excludes_deprecated(self):
        nodes = {n['id']: n for n in [node('n_plain'), node('n_guess', estimate=True),
                                    node('n_fixed', 'approved', estimate=True), node('n_old', 'deprecated')]}
        rows, more = _node_index(SimpleNamespace(nodes=nodes), set())
        self.assertEqual(more, {})
        self.assertEqual({r['node'] for r in rows}, {'N_PLAIN', 'N_GUESS', 'N_FIXED'})
        lines = {r['node']: _index_line(r) for r in rows}
        self.assertIn('(draft)', lines['N_PLAIN'])
        self.assertIn('(estimate qi_window)', lines['N_GUESS'])
        self.assertNotIn('(estimate', lines['N_FIXED'])

    def test_badges_add_estimate_without_displacing_revision(self):
        ordinary = _badges(node('n_plain'), {'revision': 'revision'}, {})
        estimate = _badges(node('n_guess', estimate=True), {'revision': 'revision'}, {})
        self.assertEqual(ordinary[-2:], ['draft', 'revision 1'])
        self.assertEqual(estimate[-3:], ['draft', 'estimate', 'revision 1'])

    def test_task_text_never_calls_estimate_design_to_follow(self):
        task = {'nodes': [{'node': 'N_GUESS', 'layer': 'L0', 'type': 'goal', 'title': 'Window', 'revision': 1,
                          'basis': 'seed', 'lifecycle': 'draft', 'standing': 'estimate', 'openInferred': ['qi_window']}],
                'content': {}, 'edges': [], 'conflicts': [], 'omitted': [], 'terms': ['window']}
        text = '\n'.join(task_text(task, 'inspan get N_GUESS'))
        self.assertIn('[estimate qi_window]', text)
        self.assertIn('do not edit the design, report the question', text)

    def test_missing_renamed_identifier_belongs_only_to_the_nodes_work(self):
        item = {'nodeId': 'n_rule', 'terms': [{'term': 'old_name', 'now': 'new_name', 'state': 'now_missing'}]}
        self.assertFalse(owned('lag', item, work_scope(paths=['src/unrelated.py'])))
        self.assertTrue(owned('lag', item, work_scope(node_ids=['n_rule'])))
        self.assertTrue(owned('lag', item, work_scope(bound_node_ids=['n_rule'])))

    def test_skeleton_quality_messages_keep_terms_slots_and_counts_in_korean(self):
        from inspan.report.renderer import _rule_message
        from inspan.report.text import TEXT
        from test_skeleton import skeleton_nodes
        nodes = skeleton_nodes()
        nodes['n_root']['title'] = 'Cart thing'
        query = SimpleNamespace(nodes=nodes, edges={}, artifacts={})
        def message(rule, target, path, ids):
            return _rule_message({'ruleId': rule, 'entity': 'node', 'targetId': target, 'path': path,
                                  'nodeIds': ids, 'message': 'English fallback'}, TEXT['ko'], {}, query)
        self.assertIn("'Cart thing'", message('node.term_avoided', 'n_root', '/title', ['n_root']))
        self.assertIn('n_root, n_orders', message('node.duplicate_title', 'n_root', '/title', ['n_root', 'n_orders']))
        self.assertIn('배치되어 있지 않습니다', message('node.outside_skeleton', 'n_root', '', ['n_root']))
        path = '/content/x-skeleton/plan/0'
        self.assertIn('sl_order', message('skeleton.unfilled', 'n_orders', path, ['n_orders']))
        self.assertIn('2개', message('skeleton.slot_overfilled', 'n_orders', path, ['n_orders', 'n_a', 'n_b']))
