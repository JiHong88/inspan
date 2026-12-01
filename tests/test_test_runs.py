"""Session-reported test runs bound to current observations of registered test code."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import subprocess
from unittest.mock import patch

from test_artifact_model import ArtifactCase, binding
from test_cli import CLI
from test_node_deletion import SECRET, DeletionCase
from inspan.core.artifact_observation import record_artifact_observation
from inspan.core.query import ModelQuery
from inspan.core.model_store import StoreError, encode_json, project_access, read_snapshot
from inspan.code import test_runs as runs
from inspan.code.test_runs import TestRunError, list_test_runs, record_test_run


def report(artifact_id, nodes=('n_feat_012',), exit_code=0, summary=(3, 0, 1), **extra):
    value = {'nodeIds': list(nodes), 'artifactIds': [artifact_id],
             'command': {'argv': ['pytest', 'tests/test_feature.py'], 'cwd': '.'},
             'startedAt': '2026-10-27T10:00:00Z', 'finishedAt': '2026-10-27T10:00:04.5Z',
             'exitCode': exit_code, **extra}
    if summary is not None:
        value['summary'] = dict(zip(('passed', 'failed', 'skipped'), summary))
    return value


class TestRunCase(ArtifactCase):
    def setUp(self):
        super().setUp()
        self.app_file('tests/test_feature.py', b'def test_add(): ...\n')
        self.tests, _, _ = self.register([binding('n_feat_012', relation='verifies')],
                                         path='tests/test_feature.py', suffix='tests')

    def observe(self, aid=None):
        aid = aid or self.tests
        return record_artifact_observation(self.project, aid, outside=None)['record']

    def expect(self, code, function, *args):
        with self.assertRaises(TestRunError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code, str(caught.exception))


class TestRunTests(TestRunCase):
    def test_record_binds_current_observation_and_is_immutable_and_idempotent(self):
        observation = self.observe()
        before = read_snapshot(self.project)
        published = record_test_run(self.project, report(self.tests))
        request = published['record']['request']
        self.assertEqual(request['observations'], [{'artifactId': self.tests, 'observationId': observation['id']}])
        self.assertEqual(request['attestation'], 'session_reported')
        self.assertEqual((published['status'], published['record']['outcome']), ('recorded', 'passed'))
        self.assertTrue((self.project / f"test-runs/{published['record']['id']}.json").is_file())
        again = record_test_run(self.project, report(self.tests))
        self.assertEqual((again['status'], again['record']['id']), ('already_recorded', published['record']['id']))
        self.assertEqual(read_snapshot(self.project), before, 'runs live outside the design snapshot')

    def test_record_needs_the_write_gate(self):
        self.observe()
        with project_access(self.project, mode='read'):
            with self.assertRaisesRegex(StoreError, 'cannot be upgraded'):
                record_test_run(self.project, report(self.tests))
        self.assertEqual(record_test_run(self.project, report(self.tests))['status'], 'recorded')

    def test_failure_before_publication_leaves_nothing_and_retry_records(self):
        self.observe()
        with patch.object(runs, 'atomic_write', side_effect=OSError('no space')):
            with self.assertRaises(OSError) as caught:
                record_test_run(self.project, report(self.tests))
        self.assertNotIsInstance(caught.exception, TestRunError)
        self.assertEqual(list((self.project / 'test-runs').glob('*.json')), [])
        self.assertEqual(record_test_run(self.project, report(self.tests))['status'], 'recorded')

    def test_outcome_is_derived_from_exit_code_and_summary(self):
        self.observe()
        outcome = lambda **kw: record_test_run(self.project, report(self.tests, **kw))['record']['outcome']
        self.assertEqual(outcome(exit_code=1, summary=(2, 1, 0)), 'failed')
        self.assertEqual(outcome(summary=(0, 0, 4)), 'no_tests')
        self.assertEqual(outcome(summary=None, note='summary unavailable'), 'passed')

    def test_failures_are_kept_in_the_record_and_its_input_within_their_bounds(self):
        self.observe()
        failing = report(self.tests, exit_code=1, summary=(2, 1, 0))
        failing['summary']['failures'] = ['tests/test_feature.py::test_add']
        record = record_test_run(self.project, failing)['record']
        self.assertEqual(record['request']['summary']['failures'], ['tests/test_feature.py::test_add'])
        runs._validate(record, 'record')  # the record's request carries it too
        stored = json.loads((self.project / f"test-runs/{record['id']}.json").read_text(encoding='utf-8'))
        self.assertEqual(stored['request']['summary']['failures'], ['tests/test_feature.py::test_add'])
        for bad in (['t'] * 201, [''], [], ['x' * 501]):
            value = report(self.tests, exit_code=1, summary=(2, 1, 0))
            value['summary']['failures'] = bad
            self.expect('INVALID_TEST_RUN', record_test_run, self.project, value)
            with self.assertRaises(TestRunError):
                runs._validate({**record, 'request': {**record['request'], 'summary': value['summary']}}, 'record')
        passed = report(self.tests)
        passed['summary']['failures'] = ['tests/test_feature.py::test_add']
        self.expect('INVALID_TEST_RUN', record_test_run, self.project, passed)  # exit 0 names no failed test
        most = report(self.tests, exit_code=1, summary=(0, 200, 0))
        most['summary']['failures'] = [f'test_{i}' for i in range(200)]
        self.assertEqual(len(record_test_run(self.project, most)['record']['request']['summary']['failures']), 200)

    def test_reports_need_current_test_code_observations_that_verify_the_nodes(self):
        self.expect('STALE_OBSERVATION', record_test_run, self.project, report(self.tests))
        self.observe()
        self.app_file('tests/test_feature.py', b'def test_add(): edited after observing\n')
        self.expect('STALE_OBSERVATION', record_test_run, self.project, report(self.tests))
        self.observe()
        self.expect('INVALID_TEST_RUN', record_test_run, self.project, report(self.tests, nodes=('n_prd_003',)))
        self.expect('INVALID_TEST_RUN', record_test_run, self.project, report(self.tests, summary=(1, 2, 0)))
        self.expect('INVALID_TEST_RUN', record_test_run, self.project,
                    report(self.tests, startedAt='2026-10-27T11:00:00Z'))
        self.expect('INVALID_TEST_RUN', record_test_run, self.project, report(self.tests, nodes=('n_missing_node',)))
        self.expect('INVALID_TEST_RUN', record_test_run, self.project, dict(report(self.tests), extra='field'))

    def test_list_filters_and_shows_present_freshness(self):
        self.observe()
        chg = self.commit_ops([self.update_op(self.tests, [{'op': 'add', 'path': '/description', 'value': 'tests'}])],
                              'describe')[0]['id']
        self.observe()
        run = record_test_run(self.project, report(self.tests, changeSetId=chg))['record']
        listed = list_test_runs(self.project, change_set_id=chg)
        self.assertEqual([(i['record']['id'], i['freshness']) for i in listed['items']], [(run['id'], 'current')])
        self.assertEqual(list_test_runs(self.project, node_id='n_prd_003')['items'], [])
        self.app_file('tests/test_feature.py', b'def test_add(): drifted\n')
        self.assertEqual(list_test_runs(self.project, node_id='n_feat_012')['items'][0]['freshness'], 'stale')

    def test_one_unreadable_record_is_listed_as_an_issue_and_the_others_are_read(self):
        from inspan.report.design_overview import collect
        self.observe()
        run = record_test_run(self.project, report(self.tests))['record']
        (self.project / 'test-runs/tr_broken.json').write_bytes(b'{"truncated"')
        listed = list_test_runs(self.project)
        self.assertEqual([i['record']['id'] for i in listed['items']], [run['id']])
        self.assertEqual([(i['path'], i['code']) for i in listed['issues']], [('test-runs/tr_broken.json', 'INVALID_TEST_RUN')])
        with project_access(self.project, mode='read') as root:
            overview = collect(root, read_snapshot(root))
        self.assertEqual(overview['implementation']['testRuns']['records'], 1)
        self.assertIn('test run test-runs/tr_broken.json is unreadable (INVALID_TEST_RUN)', overview['warnings'])
        again = record_test_run(self.project, report(self.tests))
        self.assertEqual((again['status'], again['record']['id']), ('already_recorded', run['id']))

    def test_records_read_in_recorded_order_at_any_precision(self):
        self.observe()
        first = record_test_run(self.project, report(self.tests))['record']
        self.assertRegex(first['recordedAt'], r'\.\d{6}Z$')
        older = {**first, 'id': 'tr_' + '0' * 32, 'recordedAt': first['recordedAt'][:19] + 'Z'}
        (self.project / f"test-runs/{older['id']}.json").write_bytes(encode_json(older))
        with project_access(self.project, mode='read') as root:
            self.assertEqual([r['id'] for r in runs._records(root)[0]], [older['id'], first['id']])

    def test_cli_record_show(self):
        self.observe()
        source = self.project.parent / 'run.json'
        source.write_text(json.dumps(report(self.tests)), encoding='utf-8')
        cli = lambda *args: subprocess.run([*CLI, 'test-run', *args, '--project', str(self.project)],
                                           capture_output=True, text=True, encoding='utf-8', timeout=60)
        recorded = cli('record', str(source))
        self.assertEqual(json.loads(recorded.stdout)['status'], 'recorded', recorded.stderr)
        shown = json.loads(cli('show', '--node', 'n_feat_012').stdout)
        self.assertEqual(len(shown['items']), 1)
        source.write_text(json.dumps(report(self.tests, nodes=('n_prd_003',))), encoding='utf-8')
        bad = cli('record', str(source))
        self.assertEqual(json.loads(bad.stderr)['error']['code'], 'INVALID_TEST_RUN')


class TestRunErasureTests(DeletionCase):
    def approve(self, prepared):
        # Removing the final verifies binding requires a person's recorded approval channel.
        return {**super().approve(prepared), 'approvedVia': 'interactive_tty'}

    def test_erasure_deletes_runs_that_name_the_node_and_keeps_others(self):
        test_file = self.project.parent / 'tests/test_feature.py'
        test_file.parent.mkdir(parents=True)
        test_file.write_bytes(b'def test_both(): ...\n')
        created = self.commit([self.operation('create_artifact', tempId='tmp:tests', artifact={
            'path': 'tests/test_feature.py',
            'bindings': [binding(self.node, relation='verifies'), binding(self.other, relation='verifies')]})])
        aid = next(op['targetId'] for op in created['operations'] if op['entity'] == 'artifact')
        record_artifact_observation(self.project, aid, outside=None)
        runs = {node: record_test_run(self.project, report(aid, nodes=(node,)))['record']
                for node in (self.node, self.other)}
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.commit([self.operation('update_artifact', artifactId=aid, expectedRevision=artifact['revision'],
                                    changes=[{'op': 'remove', 'path': '/bindings/0'}])])
        self.purge()
        remaining = sorted(p.stem for p in (self.project / 'test-runs').glob('*.json'))
        self.assertEqual(remaining, [runs[self.other]['id']])
        self.assert_no_payload()


class ObservationErasureTests(DeletionCase):
    def test_a_reason_that_acknowledged_the_nodes_change_goes_with_what_cites_it(self):
        from test_impact_review import assessment
        from inspan.core.artifact_observation import get_artifact_status
        from inspan.core.impact_review import get_impact_reviews, prepare_impact_review, record_impact_review
        test_file = self.project.parent / 'tests/test_feature.py'
        test_file.parent.mkdir(parents=True)
        test_file.write_bytes(b'def test_other(): ...\n')
        self.commit([self.operation('link_nodes', **{'from': self.other, 'to': self.node, 'type': 'depends_on'})])
        created = self.commit([self.operation('create_artifact', tempId='tmp:tests', artifact={
            'path': 'tests/test_feature.py', 'bindings': [binding(self.other, relation='verifies')]})])
        aid = next(op['targetId'] for op in created['operations'] if op['entity'] == 'artifact')
        observe = lambda **why: record_artifact_observation(self.project, aid,
                                                            **why, outside=None)['record']
        first = observe()
        self.commit([self.operation('update_node', nodeId=self.node, expectedRevision=1,
                                    changes=[{'op': 'add', 'path': '/content/rule', 'value': 'new rule'}])])
        acknowledged = observe(reason=f'The test does not read the rule "{SECRET}"')
        # A later change of the other Node only: its candidate's review and a test run cite the next observation.
        hub = self.commit([{'opId': 'op_hub', 'action': 'create_node', 'tempId': 'tmp:hub', 'basis': 'user_explicit',
                            'reason': 'Fixture creation', 'node': {'layer': 'L6', 'type': 'feature_specification',
                                                                   'title': 'Hub', 'content': {'description': 'Hub'}}},
                           {**self.operation('link_nodes', **{'from': 'tmp:hub', 'to': self.other, 'type': 'depends_on'}),
                            'opId': 'op_hub_link'}])
        hub_id = next(op['targetId'] for op in hub['operations'] if op['entity'] == 'node')
        later = self.commit([self.operation('update_node', nodeId=self.other, expectedRevision=1,
                                            changes=[{'op': 'add', 'path': '/content/rule', 'value': 'other rule'}])])
        latest = observe(reason='The other rule does not change this test')
        request = prepare_impact_review(self.project, later['id'], hub_id, track_artifacts=True)
        request['artifactEvidence'] = [{'artifactId': aid, 'observationId': latest['id']}]
        request['assessment'] = assessment()
        review = record_impact_review(self.project, request)['record']
        run = record_test_run(self.project, report(aid, nodes=(self.other,)))['record']
        edge = next(e for e in ModelQuery(self.project).get_edges(self.node) if e['to'] == self.node)
        self.commit([self.operation('unlink_nodes', edgeId=edge['id'], expectedRevision=edge['revision'])])
        prepared, _ = self.purge()
        deleted = {f['path'] for f in prepared['files'] if f['afterHash'] is None}
        self.assertTrue({f'artifact-observations/{aid}/{acknowledged["id"]}.json',
                         f'artifact-observations/{aid}/{latest["id"]}.json',
                         f'reviews/{later["id"]}/{hub_id}/{review["id"]}.json', f'test-runs/{run["id"]}.json'} <= deleted)
        self.assert_no_payload()
        self.assertEqual([r['id'] for r in get_artifact_status(self.project, aid)['records']], [first['id']],
                         'the byte-only first observation stays')
        item = next(i for i in get_impact_reviews(self.project, later['id'])['items'] if i['nodeId'] == hub_id)
        self.assertEqual(item['state'], 'erased_evidence')
        self.assertFalse((self.project / 'test-runs').exists() and list((self.project / 'test-runs').glob('*.json')))

    def test_a_reason_for_another_nodes_change_survives(self):
        test_file = self.project.parent / 'tests/test_feature.py'
        test_file.parent.mkdir(parents=True)
        test_file.write_bytes(b'def test_other(): ...\n')
        created = self.commit([self.operation('create_artifact', tempId='tmp:tests', artifact={
            'path': 'tests/test_feature.py', 'bindings': [binding(self.other, relation='verifies')]})])
        aid = next(op['targetId'] for op in created['operations'] if op['entity'] == 'artifact')
        record_artifact_observation(self.project, aid, outside=None)
        self.commit([self.operation('update_node', nodeId=self.other, expectedRevision=1,
                                    changes=[{'op': 'add', 'path': '/content/rule', 'value': 'other rule'}])])
        kept = record_artifact_observation(self.project, aid,
                                           reason='The other rule does not change this test', outside=None)['record']
        path = self.project / f'artifact-observations/{aid}/{kept["id"]}.json'
        before = path.read_bytes()
        self.purge()
        self.assertEqual(path.read_bytes(), before)


if __name__ == '__main__':
    import unittest
    unittest.main()
