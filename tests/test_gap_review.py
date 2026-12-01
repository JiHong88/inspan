"""Regression tests for the review of the design-gap work (relations, units, bulk, impact)."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import time
import unittest

from test_artifact_model import binding, create_op
from test_drift import DriftCase
from test_impact_hops import HopProjectCase
from test_gap_bulk import GapCase, draft
from test_gap_relations import RelationCase, judged
from test_implementation_check import rules
from test_restructuring import RestructuringCase
from test_test_runs import report
from inspan.core.apply_engine import prepare_apply
from inspan.core.content_validation import ContentValidator
from inspan.core.bulk_input import BulkInputError, duplicate_files
from inspan.intake.ledger import inflight_batches, ledger_init, link_batch, make_batch
from inspan.code.scanner import check_scan_refs, inventory_index, scan_inventory
from inspan.core.artifact_observation import record_artifact_observation
from inspan.core.query import ModelQuery
from inspan.report.design_overview import collect
from inspan.gui.overview import binding_display
from inspan.code.implementation_check import implementation_check
from inspan.core.model_store import read_snapshot
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.code.source_scan import scan_source, undeclared_units, unit_presence
from inspan.core.rule_scope import compile_pattern, files_for_rule, list_rules, rules_for_path
from inspan.code.text_scan import scan_text
from inspan.code.test_runs import TestRunError, record_test_run
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal


class RestructuringWithoutHopsTests(RestructuringCase):
    """A ChangeSet carries impactHops only when Core computed hops."""
    def test_split_moving_a_follows_binding_with_no_confirmed_dependents_compiles_and_applies(self):
        edge = self.read('model/edges/e_consumer.json')
        self.write('model/edges/e_consumer.json', dict(edge, status='suggested'))
        artifact = self.read('model/artifacts/a_shared.json')
        artifact['bindings'][0]['relation'] = 'follows'
        self.write('model/artifacts/a_shared.json', artifact)
        change = compile_proposal(self.split(), self.project)[0]
        self.assertEqual(change['schemaVersion'], '0.0.1')
        self.assertNotIn('impactHops', change)
        self.apply(prepare_apply(self.project, change))
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])


class ConditionedFilesTests(RelationCase):
    """A dead or stale file is not code or test code anywhere: run checks, overview, report coverage, GUI."""
    def stale_test(self, suffix='stale'):
        self.app_file(f'tests/test_{suffix}.py', b'def test_old(): ...\n')
        op = create_op(f'tests/test_{suffix}.py', [judged('n_feat_012', 'verifies')])
        op['artifact']['condition'] = {'state': 'stale', 'reason': 'Asserts the old status codes'}
        _, meta, _ = self.commit_ops([op], suffix)
        artifact_id = meta['temporaryIds']['tmp:file']
        record_artifact_observation(self.project, artifact_id, outside=None)
        return artifact_id

    def feature(self, data):
        return next(n for n in data['implementation']['nodes'] if n['id'] == 'n_feat_012')

    def test_a_run_of_only_stale_tests_is_refused_and_says_why(self):
        artifact_id = self.stale_test()
        with self.assertRaisesRegex(TestRunError, 'tests/test_stale.py is marked stale'):
            record_test_run(self.project, report(artifact_id))

    def test_overview_and_gui_do_not_count_a_stale_test(self):
        self.stale_test()
        data = collect(self.project, read_snapshot(self.project))
        self.assertEqual(self.feature(data)['verifies'], [])
        self.assertEqual(data['implementation']['coverage']['specsWithVerifies'], 0)
        shown = binding_display(data, ModelQuery(self.project))
        self.assertEqual(shown['implementation']['coverage']['specsWithConfirmedVerifies'], 0)

    def test_a_run_before_the_stale_mark_no_longer_counts_as_passing(self):
        self.app_file('tests/test_live.py', b'def test_live(): ...\n')
        _, meta, _ = self.commit_ops([create_op('tests/test_live.py', [judged('n_feat_012', 'verifies')])], 'live')
        live = meta['temporaryIds']['tmp:file']
        record_artifact_observation(self.project, live, outside=None)
        record_test_run(self.project, report(live))
        self.assertEqual(collect(self.project, read_snapshot(self.project))['implementation']['coverage']
                         ['specsWithPassingRun'], 1)
        artifact = ModelQuery(self.project).get_artifact(live)
        self.commit_ops([self.update_op(live, [{'op': 'add', 'path': '/condition',
                                                'value': {'state': 'stale', 'reason': 'Old codes'}}])], 'mark')
        self.assertEqual(artifact['path'], 'tests/test_live.py')
        coverage = collect(self.project, read_snapshot(self.project))['implementation']['coverage']
        self.assertEqual((coverage['specsWithVerifies'], coverage['specsWithPassingRun']), (0, 0))


class DeadCodeTests(DriftCase):
    def test_a_node_whose_only_code_is_dead_has_no_code(self):
        self.init_git()
        base = self.git_commit()
        self.app_file('src/old.py', b'def old(): ...\n')
        op = create_op('src/old.py', [binding('n_arc_008')])
        op['artifact']['condition'] = {'state': 'dead', 'reason': 'No caller left'}
        self.commit_ops([op], 'dead')
        node = ModelQuery(self.project).get_node('n_arc_008')
        edit = {'opId': 'op_change', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'design change',
                'nodeId': 'n_arc_008', 'expectedRevision': node['revision'],
                'changes': [{'op': 'replace', 'path': '/title', 'value': node['title'] + ' (v2)'}]}
        change = self.commit_ops([edit], 'change')[0]['id']
        result = implementation_check(self.project, change, base=base)
        self.assertIn(('node_without_code', 'ARC-008'), rules(result))
        row = next(n for n in result['nodes'] if n['nodeId'] == 'n_arc_008')
        self.assertEqual(row['implementedBy'], [])
        self.assertEqual(row['conditioned'], [{'path': 'src/old.py', 'state': 'dead'}])


class ForeignGlobTests(RelationCase):
    def test_other_glob_dialects_are_refused_and_literal_brackets_stay(self):
        for pattern in ('frontend/src/**/*.tsx?', 'src/[a-z]*.ts', 'src/[!a]*.ts', '!**/*.test.ts',
                        'src/**/*.@(ts|tsx)', 'src/{a|b}/**'):
            with self.assertRaises(ValueError, msg=pattern):
                compile_pattern(pattern)
        for pattern in ('app/[id]/**', 'app/(auth)/**', 'app/[[...slug]]/page.tsx', 'src/?.ts',
                        'node_modules/@types/**', 'src/**/*.{ts,tsx}'):
            compile_pattern(pattern)
        self.assertTrue(compile_pattern('app/[id]/**')[0].match('app/[id]/page.tsx'))

    def test_a_foreign_pattern_fails_validation_and_stored_ones_are_scope_issues(self):
        op = {'opId': 'op_rule', 'action': 'create_node', 'reason': 'r', 'basis': 'user_explicit', 'tempId': 'tmp:rule',
              'node': {'layer': 'L5', 'type': 'coding_rule', 'title': 'Regex scope',
                       'content': {'appliesTo': ['frontend/src/**/*.tsx?']}}}
        self.assertTrue(any('{ts,tsx}' in e for e in validate_proposal(self.plan([op], 'bad'), self.project)))
        with self.assertRaises(CompileError):
            compile_proposal(self.plan([op], 'bad'), self.project)
        op['node']['content']['appliesTo'] = ['web/**']
        _, meta, _ = self.commit_ops([op], 'okay')
        rule = meta['temporaryIds']['tmp:rule']
        path = self.project / f'model/nodes/{rule}.json'
        stored = json.loads(path.read_text(encoding='utf-8'))
        stored['content']['appliesTo'] = ['web/**/*.tsx?']
        path.write_text(json.dumps(stored, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        result = files_for_rule(self.project, rule)
        self.assertEqual(result['status'], 'invalid_scope')
        self.assertEqual(result['scopeIssues'][0]['pattern'], 'web/**/*.tsx?')


class DeprecatedRuleTests(RelationCase):
    def test_a_deprecated_rule_governs_nothing_by_scope_in_any_mode(self):
        op = {'opId': 'op_rule', 'action': 'create_node', 'reason': 'r', 'basis': 'user_explicit', 'tempId': 'tmp:rule',
              'node': {'layer': 'L5', 'type': 'coding_rule', 'title': 'Web rule',
                       'content': {'description': 'x', 'appliesTo': ['web/**']}}}
        _, meta, _ = self.commit_ops([op], 'rule')
        rule = meta['temporaryIds']['tmp:rule']
        self.register([binding('n_prd_003')], path='web/a.ts', suffix='file_a')
        self.register([judged(rule, 'follows')], path='web/b.ts', suffix='file_b')
        self.assertEqual(files_for_rule(self.project, rule)['coverage']['inScope'], 2)
        path = self.project / f'model/nodes/{rule}.json'
        stored = json.loads(path.read_text(encoding='utf-8'))
        stored['lifecycle'] = 'deprecated'
        path.write_text(json.dumps(stored, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        self.assertEqual(rules_for_path(self.project, 'web/a.ts')['rules'], [])
        result = files_for_rule(self.project, rule)
        self.assertEqual(result['files'], [])
        self.assertEqual([f['path'] for f in result['boundOutsideScope']], ['web/b.ts'])
        listed = next(r for r in list_rules(self.project)['rules'] if r['nodeId'] == rule)
        self.assertEqual((listed['coverage']['inScope'], listed['coverage']['boundOutsideScope']), (0, 1))



def text_names(path, text):
    return [s['name'] for s in scan_text(path, text.encode())['symbols']]


class TextScanReviewTests(unittest.TestCase):
    def test_mysql_delimiter_scripts_and_dollars_inside_names_hide_nothing(self):
        script = ('DELIMITER $$\nCREATE PROCEDURE p1() BEGIN SELECT 1; END$$\n'
                  'CREATE PROCEDURE p2() BEGIN SELECT 2; END $$\nDELIMITER ;\nCREATE TABLE orders (id INT);\n')
        self.assertEqual(text_names('a.sql', script), ['p1', 'p2', 'orders'])
        self.assertEqual(text_names('a.sql', 'CREATE TABLE a$b$c (x int); CREATE TABLE later (y int);'), ['a$b$c', 'later'])
        postgres = ('CREATE FUNCTION f() RETURNS int AS $$ CREATE TABLE inner_t (x int); $$ LANGUAGE sql;\n'
                    'CREATE TABLE after_t (x int);\n')
        self.assertEqual(text_names('a.sql', postgres), ['f', 'after_t'], 'a PostgreSQL body is still blanked')

    def test_mysqldump_version_comments_are_code(self):
        dump = ("/*!50001 CREATE ALGORITHM=UNDEFINED */\n/*!50013 DEFINER=`root`@`localhost` SQL SECURITY DEFINER */\n"
                "/*!50001 VIEW `v_stock` AS select 1 */;\n/*!50003 CREATE*/ /*!50017 DEFINER=`root`@`%`*/ "
                "/*!50003 TRIGGER `trg_inv` BEFORE INSERT ON `inventory` FOR EACH ROW SET NEW.x = 1 */;;\n"
                "CREATE TABLE `inventory` (id int); /* CREATE TABLE hidden (x int) */")
        self.assertEqual(text_names('dump.sql', dump), ['v_stock', 'trg_inv', 'inventory'])

    def test_yaml_long_space_runs_stay_linear(self):
        for text in ('- a' + ' ' * 200000 + 'x\n', 'a' + ' ' * 400000 + 'b\n', '"k"' + ' ' * 200000 + 'x\n'):
            started = time.perf_counter()
            self.assertEqual(text_names('a.yaml', text), [])
            self.assertLess(time.perf_counter() - started, 2.0)
        self.assertEqual(text_names('a.yaml', 'a' + ' ' * 1000 + ': 1\n'), ['a'])
        self.assertEqual(text_names('a.yaml', "a:\n  'c d': |\n    x: 1\n  e: 2\nlist:\n  - k: |\n      z: 1\nh: 2\n"),
                         ['a', 'a.c d', 'a.e', 'list', 'h'])

    def test_shell_ansi_c_quotes_and_dotted_dotenv_keys(self):
        self.assertEqual(text_names('a.sh', "msg=$'it\\'s'\nfoo() { :; }\nexport TOKEN=x\n"), ['foo', 'TOKEN'])
        self.assertEqual(text_names('.env.example', 'app.name=demo\nA_B=1\n'), ['app', 'app.name', 'A_B'])


class UnitPresenceReviewTests(unittest.TestCase):
    def test_test_units_on_text_files_are_not_checked(self):
        units = [{'id': 'u_1', 'kind': 'test', 'name': 'inventory table exists'},
                 {'id': 'u_2', 'kind': 'symbol', 'name': 'inventory'}]
        scan = scan_text('db/tests/inventory.sql', b'CREATE TABLE inventory (id int);')
        self.assertEqual([u['state'] for u in unit_presence(units, scan)], ['not_checked', 'found'])

    def test_a_python_member_does_not_stand_in_for_a_removed_function(self):
        scan = scan_source('repo.py', b'class Repo:\n    def save(self): ...\n')
        units = [{'id': 'u_1', 'kind': 'symbol', 'name': 'save'}, {'id': 'u_2', 'kind': 'symbol', 'name': 'Repo.save'}]
        self.assertEqual([u['state'] for u in unit_presence(units, scan)], ['missing', 'found'])

    def test_typescript_const_enums_are_named(self):
        scan = scan_source('x.ts', b'const enum Dir { Up }\nexport const enum E { A }\n')
        self.assertEqual([(s['name'], s['form'], s['exported']) for s in scan['symbols']],
                         [('Dir', 'enum', False), ('E', 'enum', True)])
        self.assertEqual([c['name'] for c in undeclared_units([], scan)], ['E'])



class ParallelBatchReviewTests(GapCase):
    def test_contested_nodes_name_one_owner_and_own_batch_is_not_a_sibling(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_first')
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/total.ts'], batch_id='b_second')
        ledger = link_batch(ledger, 'b_first', 'prop_rev_first', proposal=draft('prop_rev_first', 'Shared Feature'))
        ledger = link_batch(ledger, 'b_second', 'prop_rev_second',
                            proposal=draft('prop_rev_second', ' shared  feature', 'Own Node'))
        found = inflight_batches(ledger, self.index)
        contested = {b['batchId']: b.get('contested') for b in found['batches']}
        self.assertEqual(contested['b_first'], [{'tempId': 'tmp:node1', 'title': 'Shared Feature',
                                                 'batchIds': ['b_first', 'b_second'], 'owner': 'b_first'}])
        self.assertEqual(contested['b_second'][0]['owner'], 'b_first')
        self.assertEqual(len(contested['b_second']), 1, 'a Node only one batch plans is not contested')
        mine = inflight_batches(ledger, self.index, exclude='b_second')
        self.assertEqual(([b['batchId'] for b in mine['batches']], mine['excluded']), (['b_first'], 'b_second'))
        self.assertEqual(mine['batches'][0]['contested'][0]['batchIds'], ['b_first', 'b_second'],
                         'the caller\'s own plan still counts')
        self.assertEqual(inflight_batches(ledger, self.index, exclude='b_first', paths=['src/user/**'])['count'], 0)
        with self.assertRaises(BulkInputError):
            inflight_batches(ledger, self.index, exclude='b_none')
        cli = self.json_of('bulk', 'inflight', self.save('ledger.json', ledger), '--index',
                           self.save('index.json', self.index), '--batch', 'b_first')
        self.assertEqual([b['batchId'] for b in cli['batches']], ['b_second'])

    def test_brief_inflight_is_capped_by_max_chars(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_big')
        ledger = link_batch(ledger, 'b_big', 'prop_rev_big',
                            proposal=draft('prop_rev_big', *[f'Planned node number {n} with a long title' for n in range(200)]))
        ledger, _ = make_batch(ledger, self.index, paths=['src/user/**'], batch_id='b_user')
        _, brief = make_batch(ledger, self.index, paths=['src/cart/total.ts'], batch_id='b_small', max_chars=2000)
        self.assertEqual([b['batchId'] for b in brief['inflight']], [])
        self.assertEqual(brief['inflightOmitted'], 2)
        self.assertTrue(any('--batch b_small' in note and 'more are in' in note for note in brief['notes']))
        _, roomy = make_batch(ledger, self.index, paths=['src/cart/total.ts'], batch_id='b_small')
        self.assertEqual(len(roomy['inflight']), 2)
        self.assertNotIn('inflightOmitted', roomy)


class CopyReviewTests(GapCase):
    def setUp(self):
        super().setUp()
        text = '# Guide\n\n## Steps\n### One\nfirst step of the guide, written out\n\n### Two\nsecond step of the guide, also written out\n'
        self.write('app/docs/guide.md', text)
        self.write('app/copy/guide.md', text)
        self.write('app/pkg_a/__init__.py', '')
        self.write('app/pkg_b/__init__.py', '')
        self.inventory = scan_inventory(self.app)
        self.index = inventory_index(self.inventory)
        self.ledger = ledger_init(self.index, self.app, no_skeleton=True)

    def test_both_twins_are_marked_and_empty_files_are_not_copies(self):
        copies = duplicate_files(self.index)
        paths = {f['fileId']: f['path'] for f in self.index['files']}
        self.assertEqual({paths[a]: paths[b] for a, b in copies.items()}, {'docs/guide.md': 'copy/guide.md'})
        ledger, first = make_batch(self.ledger, self.index, paths=['docs/**'], batch_id='b_docs')
        self.assertTrue(all('copyOf' in s for s in first['sections'] if s['headingPath'][-1] in ('One', 'Two')))
        _, second = make_batch(ledger, self.index, paths=['copy/**'], batch_id='b_copy')
        twins = [s['copies'] for s in second['sections'] if 'copies' in s]
        self.assertEqual([[(c['path'], c['state']) for c in t] for t in twins],
                         [[('docs/guide.md', 'batched')], [('docs/guide.md', 'batched')]])
        self.assertTrue(any('sections[].copies' in note for note in second['notes']))


class CitationHintTests(unittest.TestCase):
    def test_an_unresolved_section_citation_names_the_missing_index(self):
        inventory = {'files': [], 'facts': []}
        proposal = {'operations': [{'opId': 'op_001', 'action': 'create_node', 'basis': 'source_explicit',
                                    'sourceRefs': ['sec_e607abbfe289503d'], 'tempId': 'tmp:a', 'reason': 'r', 'node': {}}]}
        from unittest import mock
        with mock.patch('inspan.core.scan_refs.checked_inventory'), mock.patch('inspan.core.scan_refs.section_files', return_value={}):
            errors, _ = check_scan_refs(proposal, inventory)
        self.assertIn('--index', errors[0])
        proposal['operations'][0]['sourceRefs'] = ['nothing']
        with mock.patch('inspan.core.scan_refs.checked_inventory'), mock.patch('inspan.core.scan_refs.section_files', return_value={}):
            errors, _ = check_scan_refs(proposal, inventory)
        self.assertNotIn('--index', errors[0])



class ApprovedAnnotationTests(HopProjectCase):
    """An x- annotation edit on a review/approved Node keeps its lifecycle and propagates nothing."""
    def edit(self, changes, suffix):
        node = self.read('model/nodes/n_foundation.json')
        return self.proposal_with([self.operation('update_node', nodeId='n_foundation', expectedRevision=node['revision'],
                                                  changes=changes)], suffix)

    def approve_foundation(self):
        node = self.read('model/nodes/n_foundation.json')
        self.write('model/nodes/n_foundation.json', dict(node, lifecycle='approved'))

    def test_annotation_only_edit_keeps_approved_and_seeds_nothing_but_still_needs_approval(self):
        self.approve_foundation()
        notes = self.prepared(self.edit([{'op': 'add', 'path': '/content/x-codeObservations', 'value': ['note']}],
                                        'notes'))
        self.assertEqual(notes['impacts'], [])
        self.assertEqual(notes['impactAnalysis']['seeds'], [])
        self.assertEqual(notes['impactAnalysis']['notPropagated'][0]['reason'], 'annotation_only')
        self.assertTrue(notes['approvalRequirement']['required'], 'editing an approved Node still needs approval')
        self.assertIn('non_draft_node', notes['approvalRequirement']['balancedReviewReasons'])
        self.assertEqual(self.apply(notes)['status'], 'applied')
        node = ModelQuery(self.project).get_node('n_foundation')
        self.assertEqual((node['lifecycle'], node['content']['x-codeObservations']), ('approved', ['note']))

    def test_a_design_edit_on_an_approved_node_still_reopens_it_and_seeds_the_whole_node(self):
        self.approve_foundation()
        mixed = self.prepared(self.edit([{'op': 'add', 'path': '/content/x-knownGaps', 'value': ['y']},
                                         {'op': 'add', 'path': '/content/limits', 'value': 3}], 'mixed'))
        self.assertEqual(mixed['impactAnalysis']['seeds'][0]['changes'], ['lifecycle'])
        self.assertEqual({i['nodeId'] for i in mixed['impacts']}, {'n_consumer', 'n_product', 'n_architecture'})
        self.apply(mixed)
        self.assertEqual(ModelQuery(self.project).get_node('n_foundation')['lifecycle'], 'draft')


class BindingGuidanceTests(HopProjectCase):
    def test_the_binding_patch_matches_the_config_shape(self):
        node = {'layer': 'L2', 'type': 'design_rule'}  # bound by no default: the message says how to bind one
        message = ContentValidator({}).binding(node)['message']
        self.assertIn('"path": "/validation", "value": {"contentSchemas": [', message)
        message = ContentValidator({'validation': {'unmappedContent': 'warn'}}).binding(node)['message']
        self.assertIn('"path": "/validation/contentSchemas", "value": [', message)
        bound = {'validation': {'contentSchemas': [{'layer': 'L1', 'type': 'domain_rule',
                                                    'schemaId': 'core.state-machine', 'version': '0.0.1'}]}}
        message = ContentValidator(bound).binding(node)['message']
        self.assertIn('"path": "/validation/contentSchemas/-"', message)
        bound_node = ContentValidator(bound).binding({'layer': 'L1', 'type': 'domain_rule'})
        self.assertEqual((bound_node['bound'], bound_node['source']), (True, 'config'))
        self.assertNotIn('"path"', bound_node['message'], 'a bound Node needs no patch')


if __name__ == '__main__':
    unittest.main()
