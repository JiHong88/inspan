"""Rule checks (content.checks): validation, the line-pattern engine and its cache, and every surface that reads it.

A WMS-like front end is built in a temporary copy (no checked-in fixture changes): an L5 coding rule that forbids
Hangul literals in TypeScript outside locale files and tests (comments ignored, console calls allowed) with severity
error, and a second check for hex colours. A hit is a violation candidate: the tests pin which lines are candidates,
how deviates/follows bindings fold or flag them, which hits a change introduced, and that a project without checks
reads as before.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import ntpath
from pathlib import PureWindowsPath
import shutil
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_artifact_model import binding
from test_drift import DriftCase
from inspan.ai.claude_hook import post_edit_feedback
from inspan.cli.main import main as cli_main
from inspan.code import rule_check
from inspan.code.drift import drift_report
from inspan.code.implementation_check import implementation_check
from inspan.core.apply_engine import check_documents
from inspan.core.content_validation import ContentValidator, new_project_bindings
from inspan.core.model_store import project_access, read_snapshot
from inspan.core.project import MANAGED_GATE
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.query import ModelQuery
from inspan.core.rule_checks import checks_errors, checks_of, compile_regex
from inspan.core.rule_scope import files_for_rule, list_rules
from inspan.core.validate_proposal import check_proposal, validate_proposal
from inspan.report.open_items import CATEGORIES, fail_on_categories, gate, open_items

HANGUL = {'id': 'hangul-literal', 'pattern': '[가-힣]', 'ignore': ['comments'],
          'unless': r'console\.(log|warn|error)\(|new Error\(',
          'exclude': ['frontend/src/locales/**', '**/__tests__/**'],
          'message': 'Hard-coded Hangul: use an i18n key', 'severity': 'error'}
HEX = {'id': 'hex-colour', 'pattern': r'#[0-9A-Fa-f]{3,8}\b', 'exclude': ['frontend/src/theme.ts'],
       'message': 'Use a theme token, not a hex colour'}
HOME = '''import { t } from "../i18n";
// 주석의 한글은 검사하지 않는다
export function Home() {
  console.log("디버그 한글");
  const title = "주문 목록";
  return <div style={{ color: "#ff0000" }}>{/* 주석 */}{title}</div>;
}
'''


def rule_op(checks, applies=('frontend/src/**/*.{ts,tsx}',), temp='eng016', **content):
    body = {'description': 'Frontend strings come from i18n keys', **content}
    if applies is not None:
        body['appliesTo'] = list(applies)
    if checks is not None:
        body['checks'] = checks
    return {'opId': 'op_' + temp, 'action': 'create_node', 'tempId': 'tmp:' + temp, 'basis': 'user_explicit',
            'reason': 'Rule from the engineering guide',
            'node': {'layer': 'L5', 'type': 'coding_rule', 'title': 'No hard-coded Hangul', 'content': body}}


class ValidationTests(DriftCase):
    def test_checks_errors_name_each_problem_at_its_path(self):
        self.assertEqual(checks_errors([HANGUL, HEX]), [])
        self.assertEqual(checks_errors([]), [('', checks_errors([])[0][1])])
        problems = dict(checks_errors([
            {'id': '-bad', 'pattern': 'a\nb', 'message': ''},
            {'id': 'x', 'pattern': '(a+)+', 'message': 'm', 'flags': 'g', 'ignore': ['strings'], 'severity': 'fatal',
             'extra': 1},
            {'id': 'x', 'pattern': '(', 'unless': '(a*)*', 'message': 'm', 'appliesTo': ['src/[a-z].ts'],
             'exclude': 'src/**'},
        ]))
        self.assertIn('/0/id', problems)
        self.assertIn('per line', problems['/0/pattern'])
        self.assertIn('/0/message', problems)
        self.assertIn('nested unbounded quantifier', problems['/1/pattern'])
        for pointer in ('/1/flags', '/1/ignore', '/1/severity', '/2/pattern', '/2/unless', '/2/appliesTo/0',
                        '/2/exclude'):
            self.assertIn(pointer, problems)
        self.assertIn("unknown key 'extra'", problems['/1'])
        self.assertIn("repeats /content/checks/1/id", problems['/2/id'])
        self.assertEqual(checks_errors([{'id': 'a', 'pattern': 'x', 'message': 'm'}], scoped=False),
                         [('/0', 'no scope: the rule has no appliesTo, so this check needs an appliesTo of its own')])
        self.assertEqual(checks_errors([{'id': 'a', 'pattern': 'x', 'message': 'm', 'appliesTo': ['src/**']}],
                                       scoped=False), [])
        for pattern in (r'console\.log\(', r'^(export\s+)?const\s+\w+\s*=.*\bt\(', r'\b(bg|text)-(red|blue)-\d{2,3}\b'):
            compile_regex(pattern)

    def test_a_stored_bad_check_is_an_issue_and_skipped(self):
        node = {'id': 'n_r', 'content': {'checks': [HANGUL, {'id': 'bad', 'pattern': '(', 'message': 'm'},
                                                    {'id': 'hangul-literal', 'pattern': 'x', 'message': 'dup'}]}}
        from inspan.core.rule_scope import compile_pattern
        checks, issues = checks_of(node, [('frontend/**', compile_pattern('frontend/**'))])
        self.assertEqual([c['id'] for c in checks], ['hangul-literal'])
        self.assertEqual([(i['index'], i['checkId']) for i in issues], [(1, 'bad'), (2, 'hangul-literal')])
        self.assertEqual(checks_of({'content': {'checks': 'prose'}}, None)[1][0]['problem'], 'checks is not a list of checks')
        self.assertIsNone(checks_of({'content': {}}, None))
        unscoped = checks_of({'id': 'n', 'content': {'checks': [HEX]}}, None)
        self.assertEqual(unscoped[0], [])
        self.assertIn('no scope', unscoped[1][0]['problem'])

    def test_compile_and_validate_proposal_check_the_checks_a_proposal_writes(self):
        bad = dict(HANGUL, pattern='(a+)+')
        proposal = self.plan([rule_op([bad])], 'bad_rule')
        with self.assertRaises(CompileError) as caught:
            compile_proposal(proposal, self.project)
        self.assertIn('tmp:eng016:content:/content/checks/0/pattern (rule check)', str(caught.exception))
        report = check_proposal(proposal, self.project)
        self.assertEqual(report['status'], 'failed')
        self.assertTrue(any('/content/checks/0/pattern (rule check)' in e for e in report['errors']), report['errors'])
        unscoped = self.plan([rule_op([HEX], applies=None, temp='noscope')], 'noscope')
        self.assertTrue(any('/content/checks/0 (rule check): no scope' in e
                            for e in validate_proposal(unscoped, self.project)))
        good = self.plan([rule_op([HANGUL, HEX])], 'good_rule')
        self.assertEqual(validate_proposal(good, self.project), [])

    def test_rule_content_schemas_define_checks(self):
        validator = ContentValidator({'validation': {'contentSchemas': new_project_bindings()}})
        policy = {'id': 'n_p', 'layer': 'L1', 'type': 'policy',
                  'content': {'description': 'Strings are localized', 'appliesTo': ['src/**'], 'checks': [HANGUL]}}
        self.assertTrue(validator.declares(policy, 'checks'))
        self.assertEqual(validator.validate(policy)[1], [])
        unknown = dict(policy, content=dict(policy['content'], checks=[dict(HANGUL, other=1)]))
        self.assertTrue(validator.validate(unknown)[1], 'the schema refuses an unknown key of a check')
        broken = dict(policy, content=dict(policy['content'], checks=[{'id': 'x', 'pattern': 'a', 'message': 'm',
                                                                        'other': 1}]))
        from inspan.core.proposal_compiler import scope_errors
        # The schema owns the shape (an unknown key); scope_errors checks only what the schema cannot state.
        self.assertEqual(scope_errors(None, broken, final_validator=lambda: validator), [])
        broken['content']['checks'] = [dict(HANGUL, pattern='(a+)+')]
        self.assertEqual(len(scope_errors(None, broken, final_validator=lambda: validator)), 1)


class WmsCase(DriftCase):
    """A front end with a rule ENG-016 (Hangul literals, error) and its hex-colour check."""

    def setUp(self):
        super().setUp()
        self.app_file('frontend/src/pages/Home.tsx', HOME.encode('utf-8'))
        self.app_file('frontend/src/locales/ko.ts', 'export default { title: "주문 목록" };\n'.encode('utf-8'))
        self.app_file('frontend/src/__tests__/home.test.tsx', 'it("한글 제목", () => {});\n'.encode('utf-8'))
        self.app_file('frontend/src/theme.ts', b'export const red = "#ff0000";\n')
        change, meta, _ = self.commit_ops([rule_op([HANGUL, HEX])], 'rule')
        self.rule = meta['temporaryIds']['tmp:eng016']
        self.key = ModelQuery(self.project).get_node(self.rule)['key']
        self.home, _, _ = self.register([binding('n_prd_003')], path='frontend/src/pages/Home.tsx', suffix='home')
        self.locale, _, _ = self.register([binding('n_prd_003')], path='frontend/src/locales/ko.ts', suffix='locale')
        self.theme, _, _ = self.register([binding('n_prd_003')], path='frontend/src/theme.ts', suffix='theme')

    def run_checks(self, **options):
        with project_access(self.project, mode='read') as root:
            query, _ = check_documents(read_snapshot(root))
            return rule_check.run_checks(root, query, **options)

    def bind(self, aid, relation, status='confirmed', node_path=None, suffix='bind'):
        artifact = ModelQuery(self.project).get_artifact(aid)
        value = {**binding(self.rule, relation, status), **({'nodePath': node_path} if node_path else {})}
        self.commit_ops([self.update_op(aid, [{'op': 'add', 'path': '/bindings/-', 'value': value}])], suffix)
        return artifact

    def hits(self, report):
        return sorted((i['path'], i['checkId'], tuple(h['line'] for h in i['hits'])) for i in report['items'])


class NativePathTests(unittest.TestCase):
    def test_windows_full_sweep_keeps_nested_paths_in_the_design_path_format(self):
        root = PureWindowsPath(r'C:\project\.inspan')
        folders = ['frontend', '.inspan', 'node_modules']
        walked = [(str(root.parent), folders, ['README.md']),
                  (r'C:\project\frontend\src\pages', [], ['New.tsx'])]
        with patch.object(rule_check, 'Path', PureWindowsPath), \
                patch.object(rule_check, 'app_repository', return_value=(None, '')), \
                patch.object(rule_check.os.path, 'relpath', ntpath.relpath), \
                patch.object(rule_check.os, 'walk', return_value=walked):
            files = rule_check._all_files(root, SimpleNamespace(artifacts={}))
        self.assertEqual(files, {'README.md': False, 'frontend/src/pages/New.tsx': False})
        self.assertEqual(folders, ['frontend'])


class EngineTests(WmsCase):
    def test_line_hits_respect_ignore_unless_exclude_and_scope(self):
        report = self.run_checks()
        self.assertEqual(self.hits(report), [('frontend/src/pages/Home.tsx', 'hangul-literal', (5,)),
                                             ('frontend/src/pages/Home.tsx', 'hex-colour', (6,))])
        item = next(i for i in report['items'] if i['checkId'] == 'hangul-literal')
        self.assertEqual((item['key'], item['checkSeverity'], item['severity'], item['registered'], item['judgement']),
                         (self.key, 'error', 'warning', True, 'unjudged'))
        self.assertEqual(item['hits'][0]['excerpt'], 'const title = "주문 목록";')
        self.assertEqual((report['authority'], report['scope']['registeredOnly']), ('pointer_only', True))
        self.assertIn('not a verdict', report['note'])
        self.assertEqual(report['summary']['unknown'], 2)
        # Only that rule, or only one file (registered or not), or every application file.
        self.assertEqual(len(self.run_checks(node_ids=['n_prd_003'])['items']), 0)
        self.app_file('frontend/src/pages/New.tsx', 'export const x = "새 화면";\n'.encode('utf-8'))
        self.assertEqual(self.hits(self.run_checks(paths=['frontend/src/pages/New.tsx'])),
                         [('frontend/src/pages/New.tsx', 'hangul-literal', (1,))])
        self.assertNotIn('frontend/src/pages/New.tsx', {i['path'] for i in self.run_checks()['items']})
        every = self.run_checks(include_unregistered=True)
        self.assertIn(('frontend/src/pages/New.tsx', False),
                      {(i['path'], i['registered']) for i in every['items']})
        with patch.object(rule_check, 'MAX_FILES', 2):
            self.assertTrue(self.run_checks(include_unregistered=True)['scope']['truncated'])

    def test_binary_long_lines_and_hit_cap(self):
        self.app_file('frontend/src/pages/Home.tsx', b'\x00binary')
        report = self.run_checks()
        self.assertEqual(report['scope']['skipped'], {'BINARY_FILE': 1})
        long_line = 'x' * (rule_check.MAX_LINE + 1) + '한'
        self.app_file('frontend/src/pages/Home.tsx', ('const a = "한";\n' * 205 + long_line + '\n').encode('utf-8'))
        item = next(i for i in self.run_checks(details=True)['items'] if i['checkId'] == 'hangul-literal')
        self.assertEqual((len(item['hits']), item['moreHits'], item['hitCount']), (rule_check.MAX_HITS, 5, 205))
        short = next(i for i in self.run_checks()['items'] if i['checkId'] == 'hangul-literal')
        self.assertEqual((len(short['hits']), short['moreHits']), (rule_check.ITEM_HITS, 205 - rule_check.ITEM_HITS))

    def test_deprecated_rule_runs_no_check(self):
        node = ModelQuery(self.project).get_node(self.rule)
        self.commit_ops([{'opId': 'op_dep', 'action': 'transition_node', 'basis': 'user_explicit', 'reason': 'retired',
                          'nodeId': self.rule, 'expectedRevision': node['revision'],
                          'fromLifecycle': node['lifecycle'], 'toLifecycle': 'deprecated'}], 'dep')
        self.assertEqual(self.run_checks()['items'], [])


class KnownTests(WmsCase):
    def test_confirmed_deviation_folds_hits_of_its_check_only(self):
        self.bind(self.home, 'deviates', node_path='/content/checks/0')
        report = self.run_checks()
        self.assertEqual(self.hits(report), [('frontend/src/pages/Home.tsx', 'hex-colour', (6,))])
        self.assertEqual(report['summary']['known'], 1)
        self.assertEqual(report['rules'][0]['checks'][0]['known'], 1)
        self.assertEqual(len(self.run_checks(details=True)['known']), 1)

    def test_a_deviation_without_check_path_folds_every_check(self):
        self.bind(self.home, 'deviates')
        self.assertEqual(self.run_checks()['items'], [])

    def test_suggested_deviation_and_follows_are_flagged(self):
        self.bind(self.home, 'deviates', status='suggested', node_path='/content/checks/0', suffix='sug')
        self.bind(self.home, 'follows', suffix='fol')
        items = {i['checkId']: i for i in self.run_checks()['items']}
        self.assertEqual((items['hangul-literal']['deviation'], items['hangul-literal']['severity']), ('suggested', 'info'))
        self.assertEqual(items['hex-colour']['contradicts'], 'follows')

    def test_cleared_only_for_a_check_path_deviation(self):
        self.bind(self.home, 'deviates', node_path='/content/checks/0', suffix='chk')
        self.bind(self.theme, 'deviates', suffix='thm')
        self.app_file('frontend/src/pages/Home.tsx', b'export const a = 1;\n')
        report = self.run_checks()
        self.assertEqual([(c['path'], c['checkId']) for c in report['cleared']],
                         [('frontend/src/pages/Home.tsx', 'hangul-literal')])

    def test_suggest_draft_records_suggested_deviations(self):
        report = self.run_checks()
        with project_access(self.project, mode='read') as root:
            query, _ = check_documents(read_snapshot(root))
        draft = rule_check.suggestion(query, report)
        op, = draft['operations']
        self.assertEqual((op['action'], op['artifactId'], op['basis']), ('update_artifact', self.home, 'inferred'))
        values = [c['value'] for c in op['changes']]
        self.assertEqual([(v['relation'], v['status'], v['nodePath']) for v in values],
                         [('deviates', 'suggested', '/content/checks/0'), ('deviates', 'suggested', '/content/checks/1')])
        self.assertIn('rule check hangul-literal: 1 hit(s) (lines 5)', values[0]['reason'])
        self.assertEqual(validate_proposal(draft, self.project), [])


class CacheTests(WmsCase):
    def test_stat_and_sha_reuse_and_one_check_invalidated(self):
        (self.project / 'cache').mkdir(exist_ok=True)
        first = self.run_checks()
        self.assertEqual(first['scope']['cache'], {'reused': 0, 'scanned': 3})
        stored = json.loads((self.project / 'cache/rule-checks.json').read_text(encoding='utf-8'))
        self.assertEqual(stored['kind'], 'rule_check_cache')
        self.assertEqual(self.run_checks()['scope']['cache'], {'reused': 3, 'scanned': 0})
        home = self.project.parent / 'frontend/src/pages/Home.tsx'
        data = home.read_bytes()
        home.write_bytes(data + b'')  # same bytes, new mtime: read, not scanned again
        import os
        os.utime(home, ns=(1, 1))
        self.assertEqual(self.run_checks()['scope']['cache'], {'reused': 3, 'scanned': 0})
        self.assertEqual(self.hits(self.run_checks()), self.hits(first))
        # Changing one check rescans only for it: the other's results stay cached.
        node = ModelQuery(self.project).get_node(self.rule)
        self.commit_ops([{'opId': 'op_msg', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'wording',
                          'nodeId': self.rule, 'expectedRevision': node['revision'],
                          'changes': [{'op': 'replace', 'path': '/content/checks/1/message', 'value': 'Theme token'}]}],
                        'msg')
        with patch.object(rule_check, 'scan_text', wraps=rule_check.scan_text) as scanned:
            self.run_checks()
        self.assertTrue(all([c['id'] for c in call.args[2]] == ['hex-colour'] for call in scanned.call_args_list))

    def test_no_cache_folder_and_write_failures_leave_no_file(self):
        shutil.rmtree(self.project / 'cache', ignore_errors=True)
        self.run_checks()
        self.assertFalse((self.project / 'cache/rule-checks.json').exists())
        (self.project / 'cache').mkdir()
        with patch.object(rule_check, 'atomic_write', side_effect=OSError('disk full')):
            self.assertEqual(len(self.run_checks()['items']), 2)
        self.assertFalse((self.project / 'cache/rule-checks.json').exists())


class IntroducedTests(WmsCase):
    def test_only_new_lines_are_introduced_and_moves_are_not(self):
        base = self.git_base()
        moved = HOME.replace('  const title = "주문 목록";\n', '') + 'const title = "주문 목록";\nconst more = "추가";\n'
        self.app_file('frontend/src/pages/Home.tsx', moved.encode('utf-8'))
        report = self.run_checks(changed=True, base=base)
        self.assertEqual((report['scope']['baseline'], report['scope']['base']), ('commit', base))
        item = next(i for i in report['items'] if i['checkId'] == 'hangul-literal')
        self.assertEqual([(h['excerpt'], h['introduced']) for h in item['hits']],
                         [('const title = "주문 목록";', False), ('const more = "추가";', True)])
        self.assertEqual((item['introduced'], report['summary']['introduced']), (1, 1))
        # A new file holds only introduced hits; a file Git does not list as changed is not read.
        self.app_file('frontend/src/pages/New.tsx', 'export const x = "새";\n'.encode('utf-8'))
        paths = {i['path'] for i in self.run_checks(changed=True)['items']}
        self.assertEqual(paths, {'frontend/src/pages/Home.tsx', 'frontend/src/pages/New.tsx'})

    def git_base(self):
        self.init_git()
        return self.git_commit()

    def test_implementation_check_reports_introduced_hits_with_the_check_severity(self):
        base = self.git_base()
        node = ModelQuery(self.project).get_node('n_prd_003')
        change, _, _ = self.commit_ops([{'opId': 'op_touch', 'action': 'update_node', 'basis': 'user_explicit',
                                         'reason': 'design', 'nodeId': 'n_prd_003',
                                         'expectedRevision': node['revision'],
                                         'changes': [{'op': 'add', 'path': '/content/note', 'value': 'x'}]}], 'touch')
        self.app_file('frontend/src/pages/Home.tsx', (HOME + 'export const added = "추가";\n').encode('utf-8'))
        report = implementation_check(self.project, change['id'], base=base)
        found = [i for i in report['items'] if i['kind'] == 'rule_violation']
        self.assertEqual([(i['checkId'], i['severity'], i['introduced'], [h['line'] for h in i['hits']]) for i in found],
                         [('hangul-literal', 'error', 1, [8])])
        self.assertEqual(report['status'], 'incomplete')
        # Existing hits never count; a known deviation does not hide a new one.
        self.bind(self.home, 'deviates', node_path='/content/checks/0', suffix='known')
        again, = [i for i in implementation_check(self.project, change['id'], base=base)['items']
                  if i['kind'] == 'rule_violation']
        self.assertTrue(again['knownDeviation'])
        # Without a base commit every hit of a changed file counts.
        listed = implementation_check(self.project, change['id'], changed_files=['frontend/src/pages/Home.tsx'])
        kinds = sorted((i['checkId'], i['baseline']) for i in listed['items'] if i['kind'] == 'rule_violation')
        self.assertEqual(kinds, [('hangul-literal', 'none'), ('hex-colour', 'none')])


class SurfaceTests(WmsCase):
    def cli(self, *argv):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli_main([*map(str, argv), '--project', str(self.project)])
        return code, out.getvalue()

    def test_rules_check_cli_and_rows(self):
        code, text = self.cli('rules', '--check')
        result = json.loads(text)
        self.assertEqual((code, result['kind'], len(result['items'])), (0, 'rule_check', 2))
        code, text = self.cli('rules', '--check', self.key, '--path', 'frontend/src/theme.ts')
        self.assertEqual(json.loads(text)['items'], [])
        draft = self.project.parent / 'design' / 'rules.proposal.json'
        draft.parent.mkdir(exist_ok=True)
        code, text = self.cli('rules', '--check', '--suggest-out', draft)
        self.assertEqual(json.loads(text)['suggestion'], {'operations': 1, 'output': str(draft)})
        self.assertEqual(json.loads(draft.read_text(encoding='utf-8'))['operations'][0]['action'], 'update_artifact')
        code, _ = self.cli('rules', '--check', '--suggest-out', draft)
        self.assertEqual(code, 2, 'a draft is never overwritten')
        self.assertEqual(self.cli('rules', '--details')[0], 2, '--details goes with --check')
        row, = [r for r in list_rules(self.project)['rules'] if r['nodeId'] == self.rule]
        self.assertEqual((row['checks'], row['checkIssues']), (2, []))
        self.assertEqual(files_for_rule(self.project, self.rule)['checks'], 2)

    def test_drift_section_and_status(self):
        report = drift_report(self.project)
        self.assertEqual(report['status'], 'drift')
        self.assertEqual(report['ruleChecks']['summary']['unknown'], 2)
        self.assertEqual({i['kind'] for i in report['items']} & {'rule_hit'}, {'rule_hit'})

    def test_open_items_rules_category(self):
        report = open_items(self.project)
        rules = report['categories']['rules']
        self.assertEqual((rules['status'], len(rules['items'])), ('checked', 2))
        self.assertEqual({i['owner'] for i in rules['items']}, {'ai'})
        self.assertIn('inspan rules --check', rules['items'][0]['next'])
        self.assertEqual(gate(report, fail_on_categories(['rules']))['status'], 'failed')
        self.assertNotIn('rules', MANAGED_GATE.split(','))
        self.assertIn('rules', fail_on_categories(['any']))
        self.assertIn('rules', CATEGORIES)

    def test_design_status_lists_the_rule_check_hits(self):
        from inspan.report.renderer import render_report
        text = render_report(self.project, generated_at='2026-01-01T00:00:00Z')['content']
        self.assertIn('| Rule check hits \\(violation candidates\\) | 2 |', text)
        self.assertIn('hangul\\-literal: L5', text)

    def test_hook_names_the_hits_an_edit_introduced(self):
        self.init_git()
        self.git_commit()
        self.app_file('frontend/src/pages/Home.tsx', (HOME + 'export const added = "추가";\n').encode('utf-8'))
        payload = {'session_id': 's', 'hook_event_name': 'PostToolUse', 'cwd': str(self.project.parent),
                   'tool_name': 'Edit', 'tool_input': {'file_path': str(self.project.parent / 'frontend/src/pages/Home.tsx'),
                                                       'old_string': 'x', 'new_string': 'y'}, 'tool_response': {}}
        text = post_edit_feedback(payload)
        self.assertIn('hangul-literal L8', text)
        self.assertNotIn('L5:', text, 'a hit HEAD already had is not named again')
        # An unregistered file in scope gets the note too.
        self.app_file('frontend/src/pages/Other.tsx', 'export const o = "다른";\n'.encode('utf-8'))
        payload['tool_input']['file_path'] = str(self.project.parent / 'frontend/src/pages/Other.tsx')
        self.assertIn('hangul-literal L1', post_edit_feedback(payload))
        with patch('inspan.ai.claude_hook.edit_lines', side_effect=RuntimeError('boom')):
            self.assertNotIn('hangul', post_edit_feedback(payload) or '')


class WithoutChecksTests(DriftCase):
    def test_a_project_without_checks_reads_as_before(self):
        self.registered()
        self.assertNotIn('ruleChecks', drift_report(self.project))
        self.assertEqual(open_items(self.project)['categories']['rules'], {'status': 'off', 'items': []})
        for row in list_rules(self.project)['rules']:
            self.assertNotIn('checks', row)


class EstimateRuleTests(WmsCase):
    def test_only_draft_estimates_are_advisory(self):
        path = f'model/nodes/{self.rule}.json'
        node = self.read(path)
        node['content']['x-inferred'] = [{'id': 'qi_rule', 'status': 'open', 'blocking': False,
            'guess': 'No Hangul literals', 'question': 'Does this rule apply to every module?'}]
        node['lifecycle'] = 'draft'; self.write(path, node)
        report = self.run_checks()
        self.assertTrue(report['items'])
        self.assertTrue(all(item['advisory'] and item['severity'] == 'info' for item in report['items']))
        self.assertEqual(report['summary']['advisory'], len(report['items']))
        node['lifecycle'] = 'approved'; self.write(path, node)
        report = self.run_checks()
        self.assertTrue(all(not item.get('advisory') and item['severity'] == 'warning' for item in report['items']))
