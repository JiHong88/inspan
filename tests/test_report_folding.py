"""design-status report at app scale: file and drift rows are folded, and Korean covers rule messages."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from pathlib import Path
import re
import unittest

from test_artifact_model import create_op
from test_gui_api import GuiCase
from inspan.report.design_quality import inspect_quality
from inspan.report.renderer import FILE_ROWS, render_report
from inspan.report.text import TEXT

FIXED = '2026-10-27T00:00:00Z'


def section(markdown, heading):
    start = markdown.index(f'### {heading}')
    end = markdown.find('\n### ', start + 1)
    return markdown[start:end if end != -1 else len(markdown)]


class ReportFoldingTests(GuiCase):
    def render(self, lang='ko'):
        return render_report(self.project, options={'lang': lang, 'diagram': 'none'}, generated_at=FIXED)['content']

    def test_quiet_observation_states_are_counted_and_exceptions_are_capped(self):
        extra = FILE_ROWS + 5
        self.commit_ops([create_op(f'gone/f{i:02d}.py', [], name=f'gone{i:02d}') for i in range(extra)], 'gone')
        korean = self.render()
        files = section(korean, '파일별 관찰 상태')
        self.assertEqual(files.count('| missing |'), FILE_ROWS)
        self.assertIn('외 5개는 나열하지 않았습니다', files)
        self.assertNotIn('src/feature.py', files, 'an unobserved file is counted, not listed')
        self.assertIn('current 1, unobserved 1', files)
        drift = section(korean, 'drift')
        self.assertEqual(drift.count('`missing`'), FILE_ROWS)
        self.assertIn('외 5개', drift)
        self.assertNotIn('unobserved` |', drift, 'the unobserved files are not listed a second time')
        self.assertIn('unobserved 파일 1개는 위 관찰 상태에서 세었으므로', drift)
        english = self.render('en')
        self.assertIn('5 more not listed', section(english, 'Observation by file'))

    def test_small_projects_still_show_every_exception_row(self):
        (self.project.parent / 'src/feature.py').unlink()
        files = section(self.render('en'), 'Observation by file')
        self.assertIn('`src/feature.py` | missing', files)
        self.assertNotIn('more not listed', files)

    def test_korean_report_translates_every_quality_rule_message(self):
        source = (Path(__file__).resolve().parents[1] / 'src/inspan/report/design_quality.py').read_text(encoding='utf-8')
        rules = set(re.findall(r"finding\('([a-z_]+\.[a-z_]+)'", source))
        self.assertTrue(rules)
        self.assertEqual(rules, set(TEXT['ko']['ruleMessages']), 'each rule has a Korean sentence')
        self.assertEqual(TEXT['en']['ruleMessages'], {}, 'English keeps Core messages')
        self.commit_ops([{'opId': 'op_note', 'action': 'create_node', 'basis': 'user_explicit', 'reason': 'A finding',
                          'tempId': 'tmp:note', 'node': {'layer': 'L0', 'type': 'memo', 'title': 'A loose note',
                                                         'content': {'description': 'Nothing links it.'}}}], 'note')
        findings = inspect_quality(self.project)['findings']
        self.assertTrue(findings)
        korean, english = self.render(), self.render('en')
        for finding in findings:
            words = ' '.join(finding['message'].split()[:3])  # Markdown escapes punctuation further on
            self.assertNotIn(words, korean)
            self.assertIn(words, english)
        self.assertIn("type 'memo'은 레이어 L0의 권장 유형 목록에 없습니다", korean)


    def test_korean_rule_messages_name_the_values_of_the_english_message(self):
        from types import SimpleNamespace
        from inspan.report.renderer import _rule_message
        query = SimpleNamespace(
            edges={'e_ab': {'id': 'e_ab', 'from': 'n_a', 'to': 'n_b', 'watchPaths': ['/content/x', '/content/limits']}},
            artifacts={'art_1': {'id': 'art_1', 'bindings': [
                {'nodeId': 'n_a', 'relation': 'implements'},
                {'nodeId': 'n_a', 'relation': 'implements', 'nodePath': '/content/rules/0'}]}},
            nodes={'n_c': {'id': 'n_c', 'layer': 'L6', 'type': 'feature_spec', 'content': {}}})
        keys = {'n_b': 'B-001'}
        t = TEXT['ko']

        def message(rule, entity, target, path, nodes, english='English message'):
            return _rule_message({'ruleId': rule, 'entity': entity, 'targetId': target, 'path': path,
                                  'nodeIds': nodes, 'message': english}, t, keys, query)
        self.assertEqual(message('edge.watch_path_missing', 'edge', 'e_ab', '/watchPaths/1', ['n_a', 'n_b']),
                         "감시 경로 '/content/limits'가 대상 Node B-001에 없습니다.")
        self.assertEqual(message('artifact.node_path_missing', 'artifact', 'art_1', '/bindings/1/nodePath', ['n_a']),
                         "연결된 경로 '/content/rules/0'가 Node n_a에 더 이상 없습니다.")
        self.assertIn('(implements)', message('artifact.binding_overlap', 'artifact', 'art_1', '/bindings', ['n_a']))
        self.assertIn("'feature_spec'", message('node.unknown_type', 'node', 'n_c', '/type', ['n_c']))
        self.assertIn('L6', message('node.unknown_type', 'node', 'n_c', '/type', ['n_c']))
        self.assertEqual(message('edge.watch_path_missing', 'edge', 'e_gone', '/watchPaths/0', ['n_a']), 'English message',
                         'values that cannot be read keep Core\'s English message')
        self.assertEqual(message('edge.watch_path_missing', 'edge', 'e_ab', '/watchPaths/9', ['n_a']), 'English message')
        self.assertEqual(message('rule.from_the_future', 'node', 'n_c', '', ['n_c']), 'English message')

if __name__ == '__main__':
    unittest.main()
