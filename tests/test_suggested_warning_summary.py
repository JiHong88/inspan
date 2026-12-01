"""Suggested-only reachability: one compile warning line, the full list in compileInfo.suggestedOnly."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import contextlib
import io
import json
import unittest

from test_compiler_graph import CompilerProjectCase
from inspan.cli import main as cli
from inspan.core.proposal_compiler import compile_proposal

LINE = 'reachable only through suggested'


class SuggestedWarningSummaryTests(CompilerProjectCase):
    def compile_update(self, node_id='n_ux_005'):
        return compile_proposal(self.proposal_with([self.update(node_id)]), self.project)[1]

    def test_no_suggested_edge_gives_no_line_and_an_empty_list(self):
        meta = self.compile_update()
        self.assertEqual(meta['suggestedOnly'], [])
        self.assertEqual([w for w in meta['warnings'] if LINE in w], [])

    def test_one_node_uses_singular_wording(self):
        self.edge('e_sug', 'n_feat_012', 'n_ux_005', status='suggested')
        meta = self.compile_update()
        self.assertEqual(meta['suggestedOnly'], [{'nodeId': 'n_feat_012', 'viaEdgeIds': ['e_sug']}])
        self.assertEqual([w for w in meta['warnings'] if LINE in w], [
            '1 Node is reachable only through suggested Edges; not an impact candidate until those Edges are confirmed'
            ' (compileInfo.suggestedOnly lists it)'])

    def test_many_nodes_collapse_into_one_line_and_stay_listed_in_order(self):
        self.edge('e_sug', 'n_feat_012', 'n_ux_005', status='suggested')
        self.edge('e_sug_chain', 'n_arc_008', 'n_feat_012', status='suggested')
        meta = self.compile_update()
        self.assertEqual(meta['suggestedOnly'], [
            {'nodeId': 'n_arc_008', 'viaEdgeIds': ['e_sug', 'e_sug_chain']},
            {'nodeId': 'n_feat_012', 'viaEdgeIds': ['e_sug']}])
        lines = [w for w in meta['warnings'] if LINE in w]
        self.assertEqual(lines, ['2 Nodes are reachable only through suggested Edges; not impact candidates until those'
                                 ' Edges are confirmed (compileInfo.suggestedOnly lists them)'])
        self.assertFalse(any(w.startswith('n_') and LINE in w for w in meta['warnings']))

    def test_cli_compile_output_carries_the_list(self):
        self.edge('e_sug', 'n_feat_012', 'n_ux_005', status='suggested')
        path = self.project.parent / 'proposal.json'
        path.write_text(json.dumps(self.proposal_with([self.update('n_ux_005')])), encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(['--project', str(self.project), 'compile', str(path)])
        self.assertEqual(code, 0)
        info = json.loads(out.getvalue())['compileInfo']
        self.assertEqual(info['suggestedOnly'], [{'nodeId': 'n_feat_012', 'viaEdgeIds': ['e_sug']}])
        self.assertEqual(len([w for w in info['warnings'] if LINE in w]), 1)


if __name__ == '__main__':
    unittest.main()
