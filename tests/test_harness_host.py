"""Deterministic host-contract journeys through the real CLI and a real app test.

These checks do not launch an LLM or establish that a host follows instructions.
They protect the model/context/finish contract that a host must use. Test execution
belongs to this test driver; Core's stored result remains session-reported.
"""
import _paths  # noqa: F401
import json
import os
import subprocess
import sys
import unittest

from test_finish import FinishFixture
from inspan.core.model_store import encode_json


class HarnessHostTests(FinishFixture):
    def setUp(self):
        super().setUp()
        self.marker = self.directory / 'design' / 'test-executions'
        # A process-visible side effect distinguishes actually running the test
        # from copying runner output or merely recording --ran 0.
        test_file = self.directory / 'test_app.py'
        test_file.write_text('from pathlib import Path\n' + test_file.read_text().replace(
            '        self.assertEqual(add(1, 2), 3)',
            '        with Path("design/test-executions").open("a") as marker:\n'
            '            marker.write("run\\n")\n'
            '        self.assertEqual(add(1, 2), 3)'))

    def complete_with_real_test(self):
        first = self.finish('--bind', f'test_app.py={self.key}')
        self.assertEqual(first['status'], 'observed', first)
        self.assertEqual(first['blockedOn'], ['test_run'])
        self.assertFalse(self.marker.exists(), 'the first finish must not launch application tests')
        self.assertEqual(list((self.store / 'test-runs').glob('*.json')), [])
        argv = [sys.executable, '-B', '-m', 'unittest', '-v', 'test_app']
        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        ran = subprocess.run(argv, cwd=self.directory, env=env, capture_output=True,
                             text=True, encoding='utf-8', timeout=10)
        output = ran.stdout + ran.stderr
        self.assertEqual(ran.returncode, 0, output)
        self.assertIn('Ran 1 test', output)
        self.assertEqual(self.marker.read_text(), 'run\n')
        (self.directory / 'design' / 'test.out').write_text(output)
        done = self.finish('--ran', str(ran.returncode), '--output', 'design/test.out', '--', *argv)
        self.assertEqual(done['status'], 'done', done)
        self.assertEqual(self.marker.read_text(), 'run\n', 'the recording call must not execute tests again')
        self.assertEqual(done['scopeGate']['status'], 'passed')
        self.assertEqual(done['testRun']['summary'], {'passed': 1, 'failed': 0, 'skipped': 0})
        records = json.loads(self.execute('test-run', 'show', '--change-set', self.change_id).stdout)
        [item] = records['items']
        self.assertEqual(item['freshness'], 'current')
        request = item['record']['request']
        self.assertEqual(request['command']['argv'], argv)
        self.assertEqual(request['attestation'], 'session_reported')
        self.assertEqual(item['record']['outcome'], 'passed')
        return done, item['record']

    def test_real_test_process_runs_between_finish_calls_without_core_execution(self):
        done, record = self.complete_with_real_test()
        self.assertEqual(done['testRun']['id'], record['id'])
        self.assertEqual(done['projectGate']['status'], 'passed')
        self.execute('open-items', '--fail-on', 'loop')

    def test_model_revision_reaches_fresh_context_and_stales_prior_test_evidence(self):
        _, record = self.complete_with_real_test()
        old = json.loads(self.execute('get', self.key).stdout)
        description = 'Task list now shows only active entries.'
        proposal = self.directory / 'design' / 'active-only.proposal.json'
        proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_harness_active_only',
            'status': 'ready', 'summary': 'Change the task-list design before its implementation.', 'questions': [],
            'operations': [{'opId': 'op_active', 'action': 'update_node', 'basis': 'user_explicit',
                            'reason': 'The synthetic ticket requests only active entries.',
                            'nodeId': self.node_id, 'expectedRevision': old['revision'],
                            'changes': [{'op': 'replace', 'path': '/content/description', 'value': description}]}]}))
        self.execute('change', proposal, '--format', 'json')
        # Every execute launches a fresh CLI process; no previous session object
        # or chat is available to supply the updated rule.
        context = json.loads(self.execute('context', '--task', f'{self.key} task list', '--format', 'json').stdout)
        self.assertIn(description, json.dumps(context, ensure_ascii=False))
        current = json.loads(self.execute('get', self.key).stdout)
        self.assertGreater(current['revision'], old['revision'])
        self.assertEqual(current['content']['description'], description)
        records = json.loads(self.execute('test-run', 'show', '--change-set', self.change_id).stdout)
        [item] = records['items']
        self.assertEqual(item['record']['id'], record['id'])
        self.assertEqual(item['freshness'], 'stale')
        refused = self.record(code=2)
        self.assertEqual(refused['error']['code'], 'STALE_OBSERVATION')
        self.assertEqual(self.marker.read_text(), 'run\n')

    def test_done_scope_keeps_unrelated_open_model_question_visible(self):
        question = {'id': 'qi_archive_days', 'status': 'open', 'blocking': False, 'owner': 'human',
                    'guess': 'Keep archived tasks for thirty days.', 'question': 'How long should archived tasks remain?'}
        operation = self.node('retention', 'L1', 'business_rule', 'Archive retention',
                              description='Archive retention duration needs a decision.', **{'x-inferred': [question]})
        operation['basis'] = 'inferred'
        identifiers = self.created(operation)
        estimate_id = identifiers['tmp:retention']
        before = json.loads(self.execute('get', estimate_id).stdout)
        done, _ = self.complete_with_real_test()
        self.assertEqual(done['status'], 'done')
        after = json.loads(self.execute('get', estimate_id).stdout)
        self.assertEqual(after, before, 'finishing code must not resolve another design decision')
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertGreater(report['counts']['estimates'], 0)
        self.assertIn(question['question'], json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    unittest.main()
