"""Design gap "binding relation is only implements or verifies": follows/deviates/consumes, the Artifact
condition (dead or stale file), and rule scope from content.appliesTo (`inspan rules`)."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
import subprocess
import unittest

from jsonschema import Draft202012Validator

from test_artifact_model import binding, create_op
from test_artifact_units import UnitCase, scoped, unit
from test_cli import CLI
from test_drift import DriftCase
from test_restructuring import RestructuringCase
from inspan.core.apply_engine import prepare_apply
from test_implementation_check import rules
from inspan.core.artifact_observation import record_artifact_observation
from inspan.code.code_targets import code_targets
from inspan.core.query import ModelQuery
from inspan.core.resources import schema_directory
from inspan.code.implementation_check import implementation_check
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.rollback import prepare_rollback
from inspan.core.rule_scope import compile_pattern, expand_braces, files_for_rule, list_rules, rules_for_path, scope_of
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal


def judged(node, relation, reason='Registered judgement', **extra):
    return {'nodeId': node, 'relation': relation, 'status': 'confirmed', 'reason': reason, **extra}


class RelationCase(UnitCase):
    """The Artifact and unit helpers for relation, condition and rule-scope cases."""


class RelationTests(RelationCase):
    def test_new_relations_are_stored_validated_and_rolled_back(self):
        bindings = [judged('n_dom_002', 'follows'), judged('n_ux_005', 'deviates', 'Uses inline styles; the rule asks for tokens'),
                    judged('n_arc_008', 'consumes', 'API client of the booking contract')]
        self.assertEqual(validate_proposal(self.plan([create_op('web/api.ts', bindings)], 'new')), [])
        self.app_file('web/api.ts', b'export const api = 1\n')
        aid, change, result = self.register(bindings, path='web/api.ts', suffix='new')
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual(artifact['schemaVersion'], '0.0.1')
        self.assertEqual([b['relation'] for b in artifact['bindings']], ['follows', 'deviates', 'consumes'])
        self.assertEqual(change['schemaVersion'], '0.0.1')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.apply(prepare_rollback(self.project, change['id'], 'Undo registration'))
        self.assertEqual(ModelQuery(self.project).get_artifacts(path='web/api.ts'), [])

    def test_an_update_adds_or_relabels_a_judged_relation_and_rollback_restores_the_bindings(self):
        aid, _, _ = self.register([binding()])
        before = ModelQuery(self.project).get_artifact(aid)
        add = [{'op': 'add', 'path': '/bindings/-', 'value': judged('n_dom_002', 'follows')}]
        self.assertEqual(validate_proposal(self.plan([self.update_op(aid, add)], 'add')), [])
        relabel = [{'op': 'replace', 'path': '/bindings/0/relation', 'value': 'deviates'}]
        self.assertEqual(validate_proposal(self.plan([self.update_op(aid, relabel)], 'relabel')), [])
        change, _, _ = self.commit_ops([self.update_op(aid, add)], 'follow')
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual((artifact['schemaVersion'], artifact['bindings'][1]['relation']), ('0.0.1', 'follows'))
        self.apply(prepare_rollback(self.project, change['id'], 'Undo follows'))
        restored = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual((restored['schemaVersion'], restored['bindings']), ('0.0.1', [binding()]))
        self.assertEqual(dict(restored, revision=before['revision']), before)  # rollback is a new revision

    def test_one_file_part_cannot_both_follow_and_deviate_from_a_node(self):
        both = [judged('n_dom_002', 'follows'), judged('n_dom_002', 'deviates', 'Breaks it')]
        with self.assertRaisesRegex(CompileError, 'both follows and deviates'):
            compile_proposal(self.plan([create_op('src/app.py', both)], 'both'), self.project)
        self.assertTrue(any('both follows and deviates' in e for e in
                            validate_proposal(self.plan([create_op('src/app.py', both)], 'both'), self.project)))
        # The file follows the rule as a whole; one unit knowingly deviates.
        self.app_file('src/api.py', b'def create(): ...\n')
        op = create_op('src/api.py', [judged('n_dom_002', 'follows'),
                                      judged('n_dom_002', 'deviates', 'Skips the audit log', unitId='tmp:create')])
        op['artifact']['units'] = [unit('tmp:create', 'create', kind='symbol')]
        change, meta, result = self.commit_ops([op], 'split')
        self.assertEqual(result['status'], 'applied')

    def test_condition_marks_a_dead_or_stale_file_and_code_targets_report_it(self):
        op = create_op('tests/test_old.py', [judged('n_feat_012', 'verifies')])
        op['artifact']['condition'] = {'state': 'stale', 'reason': 'Asserts the pre-v6 status codes'}
        self.assertEqual(validate_proposal(self.plan([deepcopy(op)], 'condition')), [])
        bad = deepcopy(op)
        bad['artifact']['condition']['state'] = 'broken'
        self.assertTrue(validate_proposal(self.plan([bad], 'bad')))
        self.app_file('tests/test_old.py', b'def test_old(): ...\n')
        change, meta, _ = self.commit_ops([op], 'stale')
        aid = meta['temporaryIds']['tmp:file']
        self.assertEqual(ModelQuery(self.project).get_artifact(aid)['condition']['state'], 'stale')
        result = code_targets(self.project, 'n_feat_012')
        self.assertEqual(result['targets'][0]['condition'], {'state': 'stale', 'reason': 'Asserts the pre-v6 status codes'})
        self.assertEqual(result['summary']['conditioned'], 1)
        # Clearing the condition is an ordinary patch.
        self.commit_ops([self.update_op(aid, [{'op': 'remove', 'path': '/condition'}])], 'fixed')
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.assertEqual((artifact['schemaVersion'], 'condition' in artifact), ('0.0.1', False))

    def test_code_targets_summary_adds_new_relation_counts_only_when_present(self):
        self.register([binding()], suffix='plain')
        keys = {'files', 'units', 'implements', 'verifies', 'observed', 'missingUnits', 'related'}
        self.assertEqual(set(code_targets(self.project, 'n_prd_003')['summary']), keys)
        self.register([judged('n_prd_003', 'consumes', 'Client')], path='web/client.ts', suffix='client')
        summary = code_targets(self.project, 'n_prd_003')['summary']
        self.assertEqual((set(summary) - keys, summary['consumes'], summary['implements']), ({'consumes'}, 1, 1))

    def test_the_artifact_and_restructuring_schemas_hold_every_relation(self):
        relations = ['implements', 'verifies', 'follows', 'deviates', 'consumes']
        schema = lambda name: json.loads((schema_directory() / name).read_text(encoding='utf-8'))  # noqa: E731
        artifact = schema('artifact.schema.json')
        self.assertEqual(artifact['properties']['bindings']['items']['properties']['relation']['enum'], relations)
        restructuring = schema('restructuring.schema.json')
        relation = restructuring['$defs']['beforeReference']['properties']['binding']['properties']['relation']['enum']
        self.assertEqual(relation, relations)
        Draft202012Validator.check_schema(schema('proposal.schema.json'))


class ConsumerTests(DriftCase):
    """implementation-check: consuming a contract is not code for it; a stale test is not test code."""
    def setUp(self):
        super().setUp()
        self.app_file('src/feature.py', b'def add(): ...\n')
        self.app_file('tests/test_feature.py', b'def test_add(): ...\n')
        self.code, _, _ = self.register([binding('n_feat_012')], path='src/feature.py', suffix='code')
        self.tests, _, _ = self.register([binding('n_feat_012', relation='verifies')],
                                         path='tests/test_feature.py', suffix='tests')

    def change(self, node_id, suffix):
        node = ModelQuery(self.project).get_node(node_id)
        op = {'opId': 'op_change', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'design change',
              'nodeId': node_id, 'expectedRevision': node['revision'],
              'changes': [{'op': 'replace', 'path': '/title', 'value': f"{node['title']} ({suffix})"}]}
        return self.commit_ops([op], suffix)[0]['id']

    def git_base(self):
        self.init_git()
        return self.git_commit()

    def test_a_contract_with_only_consumers_has_no_code(self):
        self.app_file('web/client.ts', b'export const c = 1\n')
        self.register([judged('n_arc_008', 'consumes', 'API client')], path='web/client.ts', suffix='client')
        base = self.git_base()
        report = implementation_check(self.project, self.change('n_arc_008', 'contract'), base=base)
        self.assertEqual(rules(report), [('node_without_code', 'ARC-008')])
        self.assertEqual(report['items'][0]['consumedBy'], ['web/client.ts'])
        self.assertEqual(report['nodes'][0]['consumedBy'], ['web/client.ts'])

    def test_a_stale_test_file_does_not_count_as_test_code(self):
        base = self.git_base()
        self.commit_ops([self.update_op(self.tests, [{'op': 'add', 'path': '/condition',
                                                      'value': {'state': 'stale', 'reason': 'Old status codes'}}])], 'stale')
        chg = self.change('n_feat_012', 'stale-tests')
        self.app_file('src/feature.py', b'def add(): implemented\n')
        record_artifact_observation(self.project, self.code, outside=None)
        report = implementation_check(self.project, chg, base=base)
        self.assertIn(('spec_without_test_code', 'FEAT-012'), rules(report))
        self.assertEqual(report['nodes'][0]['conditioned'], [{'path': 'tests/test_feature.py', 'state': 'stale'}])


class RestructuringTests(RestructuringCase):
    """A split moves a follows binding: the Proposal, the ChangeSet and the plan check accept it."""
    def test_split_moves_a_follows_binding(self):
        artifact = self.read('model/artifacts/a_shared.json')
        artifact['bindings'][0]['relation'] = 'follows'
        self.write('model/artifacts/a_shared.json', artifact)
        change = compile_proposal(self.split(), self.project)[0]
        self.assertEqual((change['schemaVersion'], change['restructuring']['schemaVersion']), ('0.0.1', '0.0.1'))
        self.apply(prepare_apply(self.project, change))
        moved = ModelQuery(self.project).artifacts['a_shared']['bindings'][0]
        self.assertEqual(moved['relation'], 'follows')
        self.assertNotEqual(moved['nodeId'], 'n_alpha')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])


class GlobTests(unittest.TestCase):
    def test_braces_double_stars_and_segments(self):
        self.assertEqual(expand_braces('src/**/{api,hooks}/**'), ['src/**/api/**', 'src/**/hooks/**'])
        self.assertEqual(expand_braces('{a,b}/{c,d}'), ['a/c', 'a/d', 'b/c', 'b/d'])
        regexes = compile_pattern('frontend/src/**/{api,stores}/**')
        self.assertTrue(any(r.match('frontend/src/features/brand/api/client.ts') for r in regexes))
        self.assertFalse(any(r.match('frontend/src/features/brand/pages/List.tsx') for r in regexes))
        self.assertTrue(compile_pattern('src/*.ts')[0].match('src/a.ts'))
        self.assertFalse(compile_pattern('src/*.ts')[0].match('src/x/a.ts'))
        for bad in ('/abs/**', 'a/../b', 'src/{a,b', 'frontend/**/*.tsx (admin web)', '', 'a\\b'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                compile_pattern(bad)

    def test_stored_prose_is_an_issue_not_a_match(self):
        node = {'content': {'appliesTo': ['frontend/src/**/*.tsx', 'every human-readable text']}}
        patterns, issues = scope_of(node)
        self.assertEqual([text for text, _ in patterns], ['frontend/src/**/*.tsx'])
        self.assertEqual(issues[0]['pattern'], 'every human-readable text')
        self.assertEqual(scope_of({'content': {'appliesTo': 'src/**'}})[1], [], 'a single string is one pattern')
        self.assertIsNone(scope_of({'content': {}}))
        self.assertEqual(scope_of({'content': {'appliesTo': 7}})[0], [])


class RuleScopeTests(RelationCase):
    def rule(self, applies_to, suffix='rule', key_hint='frontend api'):
        op = {'opId': 'op_rule', 'action': 'create_node', 'reason': 'Coding rule from .claude/rules', 'basis': 'user_explicit',
              'tempId': 'tmp:rule', 'node': {'layer': 'L5', 'type': 'coding_rule', 'title': f'Rule for {key_hint}',
                                              'content': {'description': 'Use the shared client', 'appliesTo': applies_to}}}
        change, meta, _ = self.commit_ops([op], suffix)
        return meta['temporaryIds']['tmp:rule']

    def test_applies_to_is_checked_when_written_and_tolerated_when_stored(self):
        bad = {'opId': 'op_rule', 'action': 'create_node', 'reason': 'r', 'basis': 'user_explicit', 'tempId': 'tmp:rule',
               'node': {'layer': 'L5', 'type': 'coding_rule', 'title': 'Prose scope',
                        'content': {'appliesTo': ['frontend/**/*.tsx (admin web)']}}}
        # Each problem names the operation, the Node and its /content/appliesTo path, as content errors do.
        with self.assertRaisesRegex(CompileError, r'op_rule: tmp:rule:content:/content/appliesTo/0 \(rule scope\): '
                                                  r"'frontend/\*\*/\*\.tsx \(admin web\)': .*whitespace"):
            compile_proposal(self.plan([bad], 'bad'), self.project)
        self.assertTrue(any('whitespace' in e for e in validate_proposal(self.plan([bad], 'bad'), self.project)))
        rule = self.rule(['web/src/**/api/**'])
        node = ModelQuery(self.project).get_node(rule)
        # Prose already in a store (written before the check) is read as an issue; editing another field still works.
        path = self.project / f'model/nodes/{rule}.json'
        stored = json.loads(path.read_text(encoding='utf-8'))
        stored['content']['appliesTo'].append('every human-readable text')
        path.write_text(json.dumps(stored, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        edit = {'opId': 'op_edit', 'action': 'update_node', 'reason': 'r', 'basis': 'user_explicit', 'nodeId': rule,
                'expectedRevision': node['revision'], 'changes': [{'op': 'replace', 'path': '/title', 'value': 'Renamed'}]}
        compile_proposal(self.plan([edit], 'edit'), self.project)
        widen = dict(edit, changes=[{'op': 'add', 'path': '/content/appliesTo/-', 'value': 'web/src/**/stores/**'}])
        with self.assertRaisesRegex(CompileError, 'whitespace'):
            compile_proposal(self.plan([widen], 'widen'), self.project)
        self.assertEqual(files_for_rule(self.project, rule)['scopeIssues'][0]['pattern'], 'every human-readable text')

    def test_rules_for_a_path_separate_scope_from_judgement(self):
        rule = self.rule(['web/src/**/{api,stores}/**'])
        self.app_file('web/src/brand/api/client.ts', b'export const c = 1\n')
        self.register([judged(rule, 'deviates', 'Calls fetch directly')], path='web/src/brand/api/client.ts', suffix='client')
        self.register([judged('n_dom_002', 'follows')], path='web/src/brand/pages/List.tsx', suffix='page')
        client = rules_for_path(self.project, 'web/src/brand/api/client.ts')
        self.assertEqual([(r['nodeId'], r['scope'], r['judgement']) for r in client['rules']],
                         [(rule, {'matched': ['web/src/**/{api,stores}/**']}, 'deviates')])
        self.assertEqual(client['summary']['deviates'], 1)
        page = rules_for_path(self.project, './web/src/brand/pages/List.tsx')
        self.assertEqual([(r['key'], r['scope'], r['judgement']) for r in page['rules']], [('DOM-002', None, 'follows')])
        self.assertEqual(page['summary']['boundOutsideScope'], 1)
        unregistered = rules_for_path(self.project, 'web/src/brand/stores/brand.ts')
        self.assertEqual((unregistered['registered'], unregistered['rules'][0]['judgement']), (False, 'unjudged'))
        self.assertEqual(unregistered['summary']['unjudged'], 1, 'in scope with no judgement is unjudged, not compliant')

    def test_files_for_a_rule_report_coverage(self):
        rule = self.rule(['web/src/**/api/**'])
        self.register([judged(rule, 'follows')], path='web/src/a/api/one.ts', suffix='one')
        self.register([judged(rule, 'deviates', 'Breaks it')], path='web/src/b/api/two.ts', suffix='two')
        self.register([binding('n_prd_003')], path='web/src/c/api/three.ts', suffix='three')
        self.register([judged(rule, 'follows')], path='server/elsewhere.py', suffix='four')
        result = files_for_rule(self.project, rule)
        self.assertEqual(result['status'], 'scoped')
        self.assertEqual([(f['path'], f['judgement']) for f in result['files']],
                         [('web/src/a/api/one.ts', 'follows'), ('web/src/b/api/two.ts', 'deviates'),
                          ('web/src/c/api/three.ts', 'unjudged')])
        self.assertEqual([f['path'] for f in result['boundOutsideScope']], ['server/elsewhere.py'])
        self.assertEqual(result['coverage'], {'inScope': 3, 'judged': 2, 'follows': 1, 'deviates': 1, 'mixed': 0,
                                              'linked': 0, 'unjudged': 1, 'boundOutsideScope': 1})
        self.assertEqual(files_for_rule(self.project, 'n_prd_003')['status'], 'unscoped')
        listed = list_rules(self.project)
        self.assertEqual([r['nodeId'] for r in listed['rules']], [rule])

    def run_cli(self, *args):
        return subprocess.run([*CLI, 'rules', *args, '--project', str(self.project)], capture_output=True, text=True)

    def test_cli_rules_reads_by_key_path_or_lists(self):
        rule = self.rule(['web/**'])
        key = ModelQuery(self.project).get_node(rule)['key']
        by_key = json.loads(self.run_cli(key).stdout)
        self.assertEqual((by_key['mode'], by_key['nodeId']), ('rule', rule))
        by_path = json.loads(self.run_cli('--path', 'web/index.ts').stdout)
        self.assertEqual([r['key'] for r in by_path['rules']], [key])
        self.assertEqual(json.loads(self.run_cli().stdout)['summary']['rules'], 1)
        both = self.run_cli(key, '--path', 'web/index.ts')
        self.assertEqual((both.returncode, json.loads(both.stderr)['error']['code']), (2, 'INVALID_INPUT'))
        outside = self.run_cli('--path', '../elsewhere.ts')
        self.assertEqual((outside.returncode, json.loads(outside.stderr)['error']['code']), (2, 'INVALID_FILE_PATH'))

if __name__ == '__main__':
    unittest.main()
