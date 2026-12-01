"""The rule scope on a model that was read: `rules` prints what it printed before, and each function equals its twin.

rule_scope.py has a twin of `rules_for_path` and of `files_for_rule` that takes a ModelQuery, and
`scope_index`, which matches every rule against every registered file once (the GUI's Home and lists
read one model for many rules). tests/fixtures/rule-scope/rules-output.json holds what the `rules`
command printed for the fixture below BEFORE the twins existed, in its three modes.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from project_support import example_copy
from test_cli import CLI
from test_gui_focus import file_record, node_record, put
from inspan.core import rule_scope
from inspan.cli.main import node_ref
from inspan.core.query import ModelQuery, NotFoundError

GOLDEN = Path(__file__).resolve().parent / 'fixtures/rule-scope/rules-output.json'
RULES = ('n_rule_braces', 'n_rule_old', 'n_rule_issue', 'n_rule_string', 'n_rule_bad', 'n_rule_nested')


def rules_fixture(case):
    """A copy of tests/fixtures/minimal with six rules and eleven registered files.

    Rules: globs with braces, a deprecated rule, a rule with scope issues, a single string, a value that is
    no list, nested braces beside literal brackets. Files: follows, deviates, both (one through a unit),
    another relation only, a file bound outside the scope, a stale file, files with no binding.
    """
    store = example_copy(case).resolve()

    def rule(node_id, key, layer, applies, lifecycle='draft'):
        put(store, node_record(node_id, key, layer, f'Rule {key}', lifecycle=lifecycle, content={'description': f'About {key}', 'appliesTo': applies}))

    rule('n_rule_braces', 'RULE-001', 'L5', ['frontend/src/**/{api,hooks}/**', 'backend/**/*.java'])
    rule('n_rule_old', 'RULE-002', 'L5', ['frontend/**'], lifecycle='deprecated')
    rule('n_rule_issue', 'RULE-003', 'L3', ['src/[a-z]*.ts', 'this is prose', 'docs/**'])
    rule('n_rule_string', 'RULE-004', 'L5', 'scripts/**')
    rule('n_rule_bad', 'RULE-005', 'L5', 5)
    rule('n_rule_nested', 'RULE-006', 'L5', ['app/{a,b{c,d}}/[id]/**', 'app/(auth)/**'])
    for document in (
            file_record('a_client', 'frontend/src/cart/api/client.ts', [('n_rule_braces', 'follows', 'confirmed')]),
            file_record('a_hook', 'frontend/src/cart/hooks/useCart.ts',
                        [('n_rule_braces', 'deviates', 'confirmed'), ('n_rule_braces', 'follows', 'suggested', 'u_hook')], units=[('u_hook', 'useCart')]),
            file_record('a_java_b', 'backend/a/B.java', [('n_prd_003', 'implements', 'confirmed')]),
            file_record('a_java_c', 'backend/a/C.java', [('n_rule_braces', 'implements', 'confirmed')]),
            file_record('a_java_d', 'backend/a/b/D.java', [('n_rule_braces', 'deviates', 'suggested')], condition='stale'),
            file_record('a_tool', 'tools/x.py', [('n_rule_braces', 'follows', 'confirmed'), ('n_prd_003', 'deviates', 'confirmed')]),
            file_record('a_readme', 'docs/readme.md', [('n_rule_issue', 'follows', 'confirmed')]),
            file_record('a_front', 'frontend/x.ts', [('n_rule_old', 'deviates', 'confirmed')]),
            file_record('a_script', 'scripts/run.sh', []),
            file_record('a_nested', 'app/bc/[id]/page.tsx', [('n_rule_nested', 'follows', 'confirmed')]),
            file_record('a_auth', 'app/(auth)/login.tsx', [])):
        put(store, document)
    return store


def printed(value):
    """The text of a JSON value with its keys in their order: two answers are the same output when these are equal."""
    return json.dumps(value, ensure_ascii=False)


class RulesOutputTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.store = rules_fixture(self)
        self.golden = json.loads(GOLDEN.read_text(encoding='utf-8'))

    def answer(self, arguments):
        """What the `rules` command computes for its arguments (cli.py): the three public functions."""
        if not arguments:
            return rule_scope.list_rules(self.store)
        if arguments[0] == '--path':
            return rule_scope.rules_for_path(self.store, arguments[1])
        return rule_scope.files_for_rule(self.store, node_ref(self.store, arguments[0]))

    def test_the_three_modes_answer_what_they_answered_before_the_twins(self):
        modes = set()
        for entry in self.golden:
            if entry['exit']:
                with self.assertRaises(NotFoundError) as caught:
                    self.answer(entry['arguments'])
                self.assertEqual(str(caught.exception), entry['stderr']['error']['message'])
                continue
            self.assertEqual(printed(self.answer(entry['arguments'])), printed(entry['stdout']), entry['arguments'])
            modes.add(entry['stdout']['mode'])
        self.assertEqual(modes, {'list', 'rule', 'path'})
        self.assertEqual(len(self.golden), 33)
        listed = self.golden[0]['stdout']
        self.assertEqual(sorted(rule['nodeId'] for rule in listed['rules']), sorted(RULES), 'the saved outputs are of this fixture')

    def test_the_command_prints_the_same_bytes(self):
        by_arguments = {tuple(entry['arguments']): entry for entry in self.golden}
        for arguments in ((), ('n_rule_braces',), ('RULE-003',), ('--path', 'frontend/src/cart/hooks/useCart.ts'), ('--path', 'not/registered.ts'),
                          ('n_prd_003',), ('n_nobody_here_at_all',)):
            entry = by_arguments[arguments]
            done = subprocess.run([*CLI, 'rules', *arguments, '--project', str(self.store.parent)], capture_output=True)
            self.assertEqual(done.returncode, entry['exit'], arguments)
            if entry['exit']:
                self.assertEqual((done.stdout, json.loads(done.stderr)), (b'', entry['stderr']), arguments)
            else:
                self.assertEqual(done.stdout.decode('utf-8'), json.dumps(entry['stdout'], ensure_ascii=False, indent=2) + '\n', arguments)


class QueryTwinTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.store = rules_fixture(self)
        self.query = ModelQuery(self.store)
        self.paths = sorted(artifact['path'] for artifact in self.query.artifacts.values())
        self.unregistered = ['not/registered.ts', 'frontend/src/order/api/new.ts', 'backend/New.java', 'docs/new.md', 'frontend/y.ts', 'app/bd/[id]/x.tsx']

    def test_each_public_function_equals_its_twin_on_a_model_that_was_read(self):
        index = rule_scope.scope_index(self.query)
        for node_id in self.query.nodes:
            public = printed(rule_scope.files_for_rule(self.store, node_id))
            self.assertEqual(printed(rule_scope.files_for_rule_query(self.query, node_id)), public, node_id)
            self.assertEqual(printed(rule_scope.files_for_rule_query(self.query, node_id, index)), public, f'{node_id} with the index of the model')
        for path in (*self.paths, *self.unregistered):
            public = printed(rule_scope.rules_for_path(self.store, path))
            self.assertEqual(printed(rule_scope.rules_for_path_query(self.query, path)), public, path)
            self.assertEqual(printed(rule_scope.rules_for_path_query(self.query, path, index)), public, f'{path} with the index of the model')
        listed = rule_scope.list_rules(self.store)
        self.assertEqual([rule['nodeId'] for rule in listed['rules']], list(index.rules))
        for rule in listed['rules']:
            found = rule_scope.files_for_rule_query(self.query, rule['nodeId'], index)
            self.assertEqual((rule['coverage'], rule['patterns'], rule['scopeIssues']), (found['coverage'], found['patterns'], found['scopeIssues']), rule['nodeId'])
        with self.assertRaises(NotFoundError):
            rule_scope.files_for_rule_query(self.query, 'n_nobody_here')

    def test_what_the_fixture_was_built_to_show(self):
        files = lambda node_id: rule_scope.files_for_rule_query(self.query, node_id)  # noqa: E731
        braces = files('n_rule_braces')
        self.assertEqual([(found['path'], found['judgement'], found['matched']) for found in braces['files']],
                         [('backend/a/B.java', 'unjudged', ['backend/**/*.java']), ('backend/a/C.java', 'linked', ['backend/**/*.java']),
                          ('backend/a/b/D.java', 'deviates', ['backend/**/*.java']),
                          ('frontend/src/cart/api/client.ts', 'follows', ['frontend/src/**/{api,hooks}/**']),
                          ('frontend/src/cart/hooks/useCart.ts', 'mixed', ['frontend/src/**/{api,hooks}/**'])])
        self.assertEqual([found['path'] for found in braces['boundOutsideScope']], ['tools/x.py'])
        self.assertEqual(braces['coverage'], {'inScope': 5, 'judged': 3, 'follows': 1, 'deviates': 1, 'mixed': 1, 'linked': 1, 'unjudged': 1, 'boundOutsideScope': 1})
        self.assertEqual(braces['files'][2]['condition'], {'state': 'stale', 'reason': 'fixture'})
        old = files('n_rule_old')
        self.assertEqual((old['status'], old['files'], [found['path'] for found in old['boundOutsideScope']]), ('scoped', [], ['frontend/x.ts']),
                         'a deprecated rule governs nothing: the file bound to it is outside')
        issue = files('n_rule_issue')
        self.assertEqual((issue['status'], issue['patterns'], len(issue['scopeIssues']), [found['path'] for found in issue['files']]),
                         ('scoped', ['docs/**'], 2, ['docs/readme.md']))
        self.assertEqual((files('n_rule_bad')['status'], files('n_rule_string')['patterns'], files('n_prd_003')['status']),
                         ('invalid_scope', ['scripts/**'], 'unscoped'))
        self.assertEqual([found['path'] for found in files('n_prd_003')['boundOutsideScope']], ['backend/a/B.java', 'tools/x.py'])
        self.assertEqual([found['path'] for found in files('n_rule_nested')['files']], ['app/(auth)/login.tsx', 'app/bc/[id]/page.tsx'])
        tool = rule_scope.rules_for_path_query(self.query, 'tools/x.py')
        self.assertEqual([(rule['nodeId'], rule['scope'], rule['judgement']) for rule in tool['rules']],
                         [('n_prd_003', None, 'deviates'), ('n_rule_braces', None, 'follows')])
        new = rule_scope.rules_for_path_query(self.query, 'frontend/src/order/api/new.ts')
        self.assertEqual((new['registered'], [(rule['nodeId'], rule['judgement']) for rule in new['rules']]), (False, [('n_rule_braces', 'unjudged')]),
                         'a path the model does not register is matched against the rules that are not deprecated')

    def test_a_registered_file_that_two_globs_of_one_rule_match_names_both_globs(self):
        # The fixture has no such file. The case is added to this test's own copy of the store, so the saved outputs stay the fixture's.
        put(self.store, node_record('n_rule_two', 'RULE-007', 'L5', 'Rule RULE-007', content={'description': 'About RULE-007', 'appliesTo': ['src/**', 'src/*.py']}))
        put(self.store, file_record('a_both', 'src/a.py', []))
        both = ['src/**', 'src/*.py']
        by_path = rule_scope.rules_for_path(self.store, 'src/a.py')
        self.assertEqual([(rule['nodeId'], rule['scope']) for rule in by_path['rules']], [('n_rule_two', {'matched': both})])
        by_rule = rule_scope.files_for_rule(self.store, 'n_rule_two')
        self.assertEqual([(found['path'], found['matched']) for found in by_rule['files']], [('src/a.py', both)])
        self.assertEqual(rule_scope.rules_for_path(self.store, 'src/b.py')['rules'][0]['scope'], {'matched': both}, 'a path the model does not register')
        query = ModelQuery(self.store)
        index = rule_scope.scope_index(query)
        self.assertEqual(printed(rule_scope.rules_for_path_query(query, 'src/a.py', index)), printed(by_path))
        self.assertEqual(printed(rule_scope.files_for_rule_query(query, 'n_rule_two', index)), printed(by_rule))
        self.assertEqual((index.governing(query.artifacts['a_both']), [(artifact['id'], hits) for artifact, hits in index.inside('n_rule_two')]),
                         ({'n_rule_two': both}, [('a_both', both)]), 'the two sides of the table')

    def test_the_index_matches_every_rule_against_every_file_once(self):
        with patch.object(rule_scope, 'matched', side_effect=rule_scope.matched) as matched:
            index = rule_scope.scope_index(self.query)
            self.assertEqual(matched.call_count, 0, 'building the index matches nothing')
            self.assertEqual([artifact['path'] for artifact in index.files], self.paths, 'the files in path order')
            self.assertEqual(set(index.rules), set(RULES))
            for node_id in self.query.nodes:
                rule_scope.files_for_rule_query(self.query, node_id, index)
            calls = matched.call_count
            self.assertEqual(calls, len(self.paths) * 4, 'one match a file and rule that has a glob and is not deprecated')
            for _ in range(3):
                for node_id in self.query.nodes:
                    rule_scope.files_for_rule_query(self.query, node_id, index)
                for path in self.paths:
                    rule_scope.rules_for_path_query(self.query, path, index)
            self.assertEqual(matched.call_count, calls, 'a registered file is not matched again')
            rule_scope.rules_for_path_query(self.query, 'not/registered.ts', index)
            self.assertEqual(matched.call_count, calls + 5, 'a path the model does not register is matched when asked, against the rules that are not deprecated')
        # The two sides of the table say the same: a file is in a rule's scope exactly when the rule governs the file.
        for node_id in index.rules:
            inside = {artifact['id']: hits for artifact, hits in index.inside(node_id)}
            for artifact in index.files:
                self.assertEqual(index.governing(artifact).get(node_id), inside.get(artifact['id']), (node_id, artifact['path']))
        self.assertEqual({artifact['id'] for artifact in index.bound('n_rule_braces')}, {'a_client', 'a_hook', 'a_java_c', 'a_java_d', 'a_tool'})
        self.assertEqual(index.bound('n_nobody_here'), [])


if __name__ == '__main__':
    unittest.main()
