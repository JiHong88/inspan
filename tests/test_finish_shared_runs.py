"""One real host execution, explicitly frozen before testing, can cover related committed ChangeSets."""
import _paths  # noqa: F401
from datetime import datetime, timedelta
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_finish import FinishFixture, OUTPUT
from inspan.code import test_runs
from inspan.code.test_runs import TestRunError, list_test_runs, record_test_run
from inspan.cli.finish import _record_run
from inspan.core.artifact_observation import observation_records, record_artifact_observation
from inspan.core.model_store import encode_json


class SharedFinishTests(FinishFixture):
    def related(self):
        path = self.directory / 'design' / 'spec.proposal.json'
        path.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_shared_spec',
            'status': 'ready', 'summary': 'Addition specification', 'questions': [],
            'operations': [self.node('spec', 'L6', 'feature_specification', 'Addition specification')]}))
        change = json.loads(self.execute('change', path, '--format', 'json').stdout)['changeSetId']
        [node] = json.loads(self.execute('search', 'Addition specification').stdout)
        self.related_id, self.related_node = change, node
        return change

    def shared(self):
        related = self.related()
        result = self.finish('--include-change', related, '--bind', f'app.py={self.key},{self.related_node["key"]}',
                             '--bind', f'test_app.py={self.key},{self.related_node["key"]}')
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        self.assertEqual(result['coveredChangeSets'], sorted([self.change_id, related]))
        return result

    def token(self):
        return self.directory / 'design' / f'finish-{self.change_id[4:12]}.json'

    def records(self):
        return list_test_runs(self.store)['items']

    def test_one_real_execution_is_the_same_record_for_both_changes_and_retry(self):
        self.shared()
        command = [sys.executable, '-m', 'unittest', 'test_app']
        executed = subprocess.run(command, cwd=self.directory, text=True, capture_output=True, check=False)
        self.assertEqual(executed.returncode, 0, executed.stderr)
        (self.directory / 'design' / 'test.out').write_text(executed.stdout + executed.stderr)
        args = ('--ran', '0', '--output', 'design/test.out', '--', *command)
        result = self.finish(*args)
        self.assertEqual(result['status'], 'done', result)
        run_id = result['testRun']['id']
        self.assertEqual(self.finish(*args)['testRun']['id'], run_id)
        self.assertEqual(len(self.records()), 1)
        for cid in (self.change_id, self.related_id):
            [item] = list_test_runs(self.store, cid)['items']
            self.assertEqual((item['record']['id'], item['freshness']), (run_id, 'current'))
            check = json.loads(self.execute('implementation-check', cid).stdout)
            self.assertFalse(any(item['kind'] == 'no_test_run' for item in check['items']), check)

    def test_interrupted_publication_resumes_the_exact_execution(self):
        self.shared()
        args = SimpleNamespace(change_set_id=self.change_id, argv=['python', '-m', 'unittest'],
                               output=Path('design/test.out'), nodes=None, test_files=None, failed_tests=None,
                               passed=None, failed=None, skipped=None, ran=0)
        before = Path.cwd()
        try:
            os.chdir(self.directory)
            with patch.object(test_runs, 'atomic_write', side_effect=OSError('synthetic full disk')):
                with self.assertRaises(OSError):
                    _record_run(self.store, args, {}, json.loads(self.token().read_text()))
        finally:
            os.chdir(before)
        self.assertIn('testRunReceipt', json.loads(self.token().read_text()))
        self.assertEqual(self.records(), [])
        result = self.record()
        self.assertEqual(self.record()['testRun']['id'], result['testRun']['id'])
        self.assertEqual(len(self.records()), 1)

    def test_changed_report_and_output_cannot_reuse_the_frozen_execution(self):
        self.shared()
        self.record()
        (self.directory / 'design' / 'test.out').write_text(OUTPUT + 'another execution\n')
        error = self.record(code=2)['error']
        self.assertEqual(error['code'], 'INVALID_TEST_RUN')
        self.assertIn('different run report', error['message'])
        self.assertEqual(len(self.records()), 1)

    def test_inclusion_and_selection_cannot_widen_after_the_tests(self):
        self.shared()
        for args in (('--include-change', self.related_id), ('--node', self.key), ('--test-file', 'test_app.py')):
            with self.subTest(args=args):
                self.assertEqual(self.record(*args, code=2)['error']['code'], 'INVALID_INPUT')
        self.assertEqual(self.records(), [])

    def test_related_live_node_without_test_binding_is_refused(self):
        related = self.related()
        error = self.finish('--include-change', related, '--bind', f'app.py={self.key}',
                            '--bind', f'test_app.py={self.key}', code=2)['error']
        self.assertEqual(error['code'], 'INVALID_TEST_RUN')
        self.assertIn('no registered test code', error['message'])
        self.assertFalse(self.token().exists())

    def test_unknown_related_change_is_refused_before_binding_writes(self):
        error = self.finish('--include-change', 'chg_unknown', '--bind', f'test_app.py={self.key}', code=2)['error']
        self.assertEqual(error['code'], 'UNKNOWN_CHANGESET')
        self.assertFalse(self.token().exists())
        self.assertEqual(json.loads(self.execute('artifacts').stdout), [])

    def test_source_and_test_edits_are_both_refused(self):
        self.shared()
        for name in ('app.py', 'test_app.py'):
            with self.subTest(name=name):
                path = self.directory / name
                old = path.read_bytes()
                path.write_bytes(old + b'\n# changed after preparation\n')
                self.assertEqual(self.record(code=2)['error']['code'], 'STALE_OBSERVATION')
                path.write_bytes(old)
        self.assertEqual(self.records(), [])

    def test_restore_bytes_after_a_new_observation_does_not_carry_shared_evidence(self):
        self.shared()
        token = json.loads(self.token().read_text())
        [artifact] = [a for a in token['coverage']['observations']
                      if a['artifactId'] not in token['coverage']['artifactIds']]
        path = self.directory / 'app.py'
        old = path.read_bytes()
        path.write_bytes(old + b'\n# temporarily edited\n')
        record_artifact_observation(self.store, artifact['artifactId'], outside=None)
        path.write_bytes(old)
        record_artifact_observation(self.store, artifact['artifactId'], outside=None)
        self.assertEqual(self.record(code=2)['error']['code'], 'STALE_OBSERVATION')

    def test_lifecycle_change_after_preparation_invalidates_the_scope(self):
        self.shared()
        path, request, _ = self.prepare({
            'opId': 'op_review', 'action': 'transition_node', 'nodeId': self.related_node['id'],
            'expectedRevision': 1, 'fromLifecycle': 'draft', 'toLifecycle': 'review',
            'basis': 'user_explicit', 'reason': 'Reviewed design, before any further validation'})
        self.apply(path, request if request['approvalRequirement']['required'] else None)
        self.assertEqual(self.record(code=2)['error']['code'], 'STALE_OBSERVATION')

    def test_a_record_becomes_stale_when_source_changes_even_with_unchanged_test_code(self):
        self.shared()
        self.record()
        with (self.directory / 'app.py').open('a') as stream:
            stream.write('\n# later source edit\n')
        for cid in (self.change_id, self.related_id):
            self.assertEqual(list_test_runs(self.store, cid)['items'][0]['freshness'], 'stale')

    def test_failing_and_zero_test_executions_are_recorded_and_do_not_finish(self):
        self.shared()
        (self.directory / 'design' / 'test.out').write_text('Ran 1 test in 0.001s\n\nFAILED (failures=1)\n')
        failed = self.finish('--ran', '1', '--output', 'design/test.out', '--', 'python', '-m', 'unittest', code=1)
        self.assertEqual((failed['status'], failed['testRun']['outcome']), ('open', 'failed'))
        # A new preparation permits a distinct real execution report; old output is not attached to it.
        self.finish('--include-change', self.related_id)
        (self.directory / 'design' / 'test.out').write_text('Ran 0 tests in 0.001s\n\nOK\n')
        empty = self.record(code=1)
        self.assertEqual((empty['status'], empty['testRun']['outcome']), ('open', 'no_tests'))
        self.assertEqual(len(self.records()), 2)

    def test_skipped_shared_suite_is_explicitly_refused_without_passed_evidence(self):
        self.shared()
        (self.directory / 'design' / 'test.out').write_text('Ran 2 tests in 0.001s\n\nOK (skipped=1)\n')
        error = self.record(code=2)['error']
        self.assertEqual(error['code'], 'INVALID_TEST_RUN')
        self.assertIn('no skipped tests', error['message'])
        self.assertEqual(self.records(), [])

    def test_core_rejects_omitted_nodes_and_missing_source_observations(self):
        self.shared()
        self.record()
        original = self.records()[0]['record']['request']
        for omit in ('node', 'observation'):
            run = json.loads(json.dumps(original))
            for key in ('schemaVersion', 'kind', 'observations', 'attestation'):
                run.pop(key)
            if omit == 'node':
                run['nodeIds'] = [self.node_id]
                run['coverage']['nodeIds'] = [self.node_id]
            else:
                tests = set(run['artifactIds'])
                run['coverage']['observations'] = [item for item in run['coverage']['observations']
                                                  if item['artifactId'] in tests]
            with self.subTest(omit=omit), self.assertRaises(TestRunError):
                record_test_run(self.store, run)
        self.assertEqual(len(self.records()), 1)

    def test_core_refuses_an_observation_after_start_even_in_the_same_second(self):
        self.shared()
        self.record()
        run = json.loads(json.dumps(self.records()[0]['record']['request']))
        for key in ('schemaVersion', 'kind', 'observations', 'attestation'):
            run.pop(key)
        latest = max(datetime.fromisoformat(observation_records(self.store, item['artifactId'])[-1]['recordedAt']
                                            .replace('Z', '+00:00'))
                     for item in run['coverage']['observations'])
        run['startedAt'] = (latest - timedelta(microseconds=1)).isoformat().replace('+00:00', 'Z')
        with self.assertRaisesRegex(TestRunError, 'observed before the run starts'):
            record_test_run(self.store, run)
        self.assertEqual(len(self.records()), 1)
