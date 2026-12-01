"""open-items `tests` and `unguarded`: a test run that did not pass, and a rule Node nothing guards, are work items.

`tests` lists each live Node whose latest recorded run (test_runs.node_test_states) did not pass, a regression first
when an earlier run passed; a later passing run takes it off. `unguarded` lists L1 Nodes of a rule type
(approval.RULE_TYPES) with no content.checks entry and no confirmed verifies binding; it is advice a finish never owns.
Every project here is a temporary copy of the minimal fixture (or a fresh `inspan init`).
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json

from test_artifact_model import binding
from test_finish import APP, OUTPUT, TEST, FinishFixture
from test_init_preset import PresetJourney
from test_test_runs import TestRunCase, report
from inspan.code.test_runs import node_test_states, record_test_run
from inspan.core.apply_engine import check_documents
from inspan.core.model_store import encode_json, project_access, read_snapshot
from inspan.core.query import ModelQuery
from inspan.report import open_items as open_items_module
from inspan.report.open_items import fold_report, item_key, open_items, open_items_text
from inspan.report.scope_gate import attribute, work_scope


def states(project):
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        return node_test_states(root, query)


class TestsCategoryTests(TestRunCase):
    def setUp(self):
        super().setUp()
        self.observe()

    def run_of(self, finished, exit_code=0, summary=(1, 0, 0), failures=None, nodes=('n_feat_012',), artifact=None):
        value = report(artifact or self.tests, nodes=nodes, exit_code=exit_code, summary=summary,
                       startedAt='2026-10-27T07:00:00Z', finishedAt=finished)
        if failures:
            value['summary']['failures'] = failures
        return record_test_run(self.project, value)['record']

    def category(self):
        return open_items(self.project)['categories']['tests']

    def test_off_until_a_run_is_recorded(self):
        self.assertEqual(self.category(), {'status': 'off', 'items': []})
        self.run_of('2026-10-27T10:00:05Z')
        self.assertEqual(self.category(), {'status': 'checked', 'items': []}, 'a passing run owes nothing')

    def test_a_pass_then_a_failure_is_a_regression_with_its_failures(self):
        passed = self.run_of('2026-10-27T10:00:05Z')
        before = open_items(self.project)['digest']
        failed = self.run_of('2026-10-27T10:05:00Z', exit_code=1, summary=(0, 1, 0),
                             failures=['tests/test_feature.py::test_add'])
        found = open_items(self.project)
        item, = found['categories']['tests']['items']
        self.assertEqual({key: item[key] for key in ('nodeId', 'key', 'layer', 'runId', 'outcome', 'regression',
                                                    'lastPassedRunId', 'failures', 'next', 'owner')},
                         {'nodeId': 'n_feat_012', 'key': 'FEAT-012', 'layer': 'L6', 'runId': failed['id'],
                          'outcome': 'failed', 'regression': True, 'lastPassedRunId': passed['id'],
                          'failures': ['tests/test_feature.py::test_add'], 'next': 'inspan context FEAT-012',
                          'owner': 'ai'})
        self.assertNotEqual(found['digest'], before, 'a failing run is a new item')
        self.assertIn(f"FEAT-012 n_feat_012 {failed['id']} [failed, regression since {passed['id']}: "
                      "tests/test_feature.py::test_add]", open_items_text(found))
        state, = states(self.project)
        self.assertEqual((state['runId'], state['regression'], state['lastPassedRunId'], state['finishedAt']),
                         (failed['id'], True, passed['id'], '2026-10-27T10:05:00Z'))

    def test_a_first_failure_is_no_regression_and_a_later_pass_clears_it(self):
        failed = self.run_of('2026-10-27T10:00:05Z', exit_code=1, summary=(0, 1, 0))
        item, = self.category()['items']
        self.assertEqual((item['runId'], item['regression']), (failed['id'], False))
        self.assertNotIn('lastPassedRunId', item)
        self.assertNotIn('failures', item)
        regressed = open_items(self.project)['digest']
        self.run_of('2026-10-27T10:05:00Z')
        self.assertEqual(self.category(), {'status': 'checked', 'items': []})
        self.assertNotEqual(open_items(self.project)['digest'], regressed)
        state, = states(self.project)
        self.assertEqual((state['outcome'], state['regression']), ('passed', False))

    def test_the_latest_run_is_read_by_finish_time_and_regressions_come_first(self):
        self.app_file('tests/test_contract.py', b'def test_contract(): ...\n')
        contract, _, _ = self.register([binding('n_arc_008', relation='verifies')], path='tests/test_contract.py',
                                       suffix='contract')
        self.observe(contract)
        self.run_of('2026-10-27T09:00:00Z', exit_code=1, summary=(0, 1, 0), nodes=('n_arc_008',), artifact=contract)
        self.run_of('2026-10-27T10:00:00Z')  # recorded first, finished later: the pass of FEAT-012
        self.run_of('2026-10-27T11:00:00Z', exit_code=1, summary=(0, 1, 0))
        self.run_of('2026-10-27T08:00:00Z', summary=(2, 0, 0))  # recorded last, finished first: not the latest
        items = self.category()['items']
        self.assertEqual([(item['key'], item['regression']) for item in items],
                         [('FEAT-012', True), ('ARC-008', False)], 'a regression first, then by layer and key')
        self.assertEqual([state['nodeId'] for state in states(self.project)], ['n_arc_008', 'n_feat_012'])

    def test_a_record_that_cannot_be_read_is_counted_and_the_category_is_checked(self):
        (self.project / 'test-runs').mkdir(exist_ok=True)
        (self.project / 'test-runs' / 'tr_broken.json').write_text('{', encoding='utf-8')
        found = self.category()
        self.assertEqual((found['status'], found['items'], len(found['issues'])), ('checked', [], 1))


class UnguardedTests(TestRunCase):
    def update(self, node_id, changes, suffix):
        node = ModelQuery(self.project).get_node(node_id)
        op = {'opId': 'op_' + suffix, 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Guard the rule',
              'nodeId': node_id, 'expectedRevision': node['revision'], 'changes': changes}
        self.commit_ops([op], suffix)

    def unguarded(self):
        return open_items(self.project)['categories']['unguarded']

    def test_an_l1_rule_without_check_or_test_code_is_listed_for_the_ai(self):
        found = self.unguarded()
        item, = found['items']
        expected = {'kind': 'unguarded_rule', 'nodeId': 'n_dom_002', 'key': 'DOM-002', 'layer': 'L1',
                    'type': 'domain_rule', 'next': 'inspan get DOM-002', 'owner': 'ai'}
        self.assertEqual(item, {**expected, 'itemKey': item_key('unguarded', expected), 'route': 'work'})
        self.assertEqual(found['status'], 'checked')

    def test_a_check_guards_the_rule(self):
        op = {'opId': 'op_rule', 'action': 'create_node', 'tempId': 'tmp:rule', 'basis': 'user_explicit',
              'reason': 'Synthetic fixture', 'node': {'layer': 'L1', 'type': 'business_rule', 'title': 'No skip',
                                                      'content': {'description': 'States are not skipped'}}}
        rule = self.commit_ops([op], 'rule')[1]['temporaryIds']['tmp:rule']
        self.assertEqual([item['nodeId'] for item in self.unguarded()['items']], ['n_dom_002', rule])
        check = {'id': 'no-skip', 'pattern': 'skip_state', 'message': 'States are not skipped'}
        self.update(rule, [{'op': 'add', 'path': '/content/appliesTo', 'value': ['src/**/*.py']},
                           {'op': 'add', 'path': '/content/checks', 'value': [check]}], 'checks')
        self.assertEqual([item['nodeId'] for item in self.unguarded()['items']], ['n_dom_002'])

    def test_a_confirmed_verifies_binding_guards_the_rule_and_a_suggested_one_does_not(self):
        self.app_file('tests/test_rule.py', b'def test_rule(): ...\n')
        self.register([binding('n_dom_002', relation='verifies', status='suggested')], path='tests/test_rule.py',
                      suffix='suggested')
        self.assertEqual([item['key'] for item in self.unguarded()['items']], ['DOM-002'])
        self.app_file('tests/test_rule2.py', b'def test_rule(): ...\n')
        self.register([binding('n_dom_002', relation='verifies')], path='tests/test_rule2.py', suffix='confirmed')
        self.assertEqual(self.unguarded(), {'status': 'off', 'items': []})

    def test_only_l1_rule_types_are_listed_and_deprecated_ones_are_not(self):
        ops = [{'opId': f'op_{temp}', 'action': 'create_node', 'tempId': f'tmp:{temp}', 'basis': 'user_explicit',
                'reason': 'Synthetic fixture', 'node': {'layer': layer, 'type': kind, 'title': title,
                                                        'content': {'description': title}}}
               for temp, layer, kind, title in (('glossary', 'L1', 'glossary', 'Order'),
                                                ('role', 'L1', 'role', 'Clerk'),
                                                ('flow', 'L3', 'business_rule', 'Not in L1'),
                                                ('rule', 'L1', 'business_rule', 'Orders over 100 ship free'))]
        _, meta, _ = self.commit_ops(ops, 'types')
        rule = meta['temporaryIds']['tmp:rule']
        listed = {item['nodeId']: item['type'] for item in self.unguarded()['items']}
        self.assertEqual(listed, {'n_dom_002': 'domain_rule', rule: 'business_rule'})
        node = ModelQuery(self.project).get_node(rule)
        self.commit_ops([{'opId': 'op_deprecate', 'action': 'transition_node', 'basis': 'user_explicit',
                          'reason': 'Retired rule', 'nodeId': rule, 'expectedRevision': node['revision'],
                          'fromLifecycle': node['lifecycle'], 'toLifecycle': 'deprecated'}], 'deprecate')
        self.assertEqual([item['nodeId'] for item in self.unguarded()['items']], ['n_dom_002'])

    def test_many_fold_by_type_and_a_finish_scope_never_owns_one(self):
        found = open_items(self.project)
        mine, elsewhere = attribute(found, work_scope(node_ids=['n_dom_002']))
        self.assertEqual((mine, elsewhere.get('unguarded')), ([], 1), 'advice: counted elsewhere, never owned')
        items = [{'kind': 'unguarded_rule', 'nodeId': f'n_rule_{i:03}', 'key': f'BR-{i:03}', 'layer': 'L1',
                  'type': 'business_rule', 'next': f'inspan get BR-{i:03}', 'owner': 'ai'} for i in range(12)]
        many = {**found, 'categories': {**found['categories'], 'unguarded': {'status': 'checked', 'items': items}}}
        folded = fold_report(many)['categories']['unguarded']
        self.assertEqual((len(folded['items']), folded['folded']['total'], folded['folded']['by']),
                         (open_items_module.FOLD_ROWS, 12, {'type': {'business_rule': 12}}))


class FinishUnguardedTests(FinishFixture):
    """A finish that changed an unguarded L1 rule Node stays done: the rule is listed elsewhere, as advice."""

    def setUp(self):
        PresetJourney.setUp(self)  # FinishFixture's project, with the rule in the same ChangeSet as the screen
        self.execute('init', '--preset', 'lite')
        proposal = self.directory / 'design' / 'screen.proposal.json'
        proposal.parent.mkdir(exist_ok=True)
        proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_finish_rule',
            'status': 'ready', 'summary': 'Synthetic finish fixture', 'questions': [],
            'operations': [self.node('screen', 'L3', 'screen', 'Task list'),
                           self.node('rule', 'L1', 'business_rule', 'Orders over 10 ship free')]}))
        result = json.loads(self.execute('change', proposal, '--format', 'json').stdout)
        self.change_id = result['changeSetId']
        [node] = json.loads(self.execute('search', 'Task list').stdout)
        self.key, self.node_id = node['key'], node['id']
        (self.directory / 'app.py').write_bytes(APP)
        (self.directory / 'test_app.py').write_bytes(TEST)

    def prepared(self, output=OUTPUT):
        result = self.finish('--bind', f'test_app.py={self.key}', '--bind', f'app.py={self.key}')
        (self.directory / 'design' / 'test.out').write_text(output)
        return result

    def test_finish_on_an_unguarded_rule_stays_done(self):
        self.prepared()
        second = self.record()
        self.assertEqual((second['status'], second['blockedOn']), ('done', []), second)
        self.assertEqual(second['elsewhere'].get('unguarded'), 1)
        self.assertFalse([item for item in second['left'] if item['category'] == 'unguarded'])
        listed = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertEqual([item['type'] for item in listed['categories']['unguarded']['items']], ['business_rule'])


class FinishFailedTestTests(FinishFixture):
    def test_failed_test_names_reach_the_record_and_the_tests_category(self):
        self.prepared('FAIL: test_add\nRan 1 test in 0.000s\n\nFAILED (failures=1)\n')
        result = self.finish('--ran', '1', '--output', 'design/test.out', '--failed-test', 'test_app.T.test_add',
                             '--', 'python', '-m', 'unittest', code=1)
        self.assertEqual(result['testRun']['summary'],
                         {'passed': 0, 'failed': 1, 'skipped': 0, 'failures': ['test_app.T.test_add']})
        runs = json.loads(self.execute('test-run', 'show', '--change-set', self.change_id).stdout)
        [item] = runs['items']
        self.assertEqual(item['record']['request']['summary']['failures'], ['test_app.T.test_add'])
        listed = json.loads(self.execute('open-items', '--format', 'json').stdout)
        [failing] = listed['categories']['tests']['items']
        self.assertEqual((failing['key'], failing['regression'], failing['failures'], failing['owner']),
                         (self.key, False, ['test_app.T.test_add'], 'ai'))
        self.assertIn('tests', [entry['category'] for entry in result['left']], 'the failing Node is this work\'s')

    def test_failed_test_belongs_to_the_second_call(self):
        error = self.finish('--failed-test', 'test_x', code=2)
        self.assertEqual(error['error']['code'], 'INVALID_INPUT')
        self.assertIn('--failed-test', error['error']['message'])

    def test_failed_test_with_a_passing_run_is_refused(self):
        self.prepared(OUTPUT)
        error = self.record('--failed-test', 'test_app.T.test_add', code=2)
        self.assertEqual(error['error']['code'], 'INVALID_TEST_RUN')


if __name__ == '__main__':
    import unittest
    unittest.main()
