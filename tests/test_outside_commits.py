"""Commits made outside the session: a file a commit changed after its last check is recorded only with an
acknowledgement that may stand behind that commit (COMMITTED_OUTSIDE otherwise).

An impact review or a passed test run recorded after the commit acknowledges it; a caller's --reason does outside
loop mode only (LOOP_REASON_REFUSED in it), and Core's own reasons never do. Under AI decision mode an AI decision
(--ai --reason --evidence, designChange.aiDecision) acknowledges any file, test code included; a decider Core does
not count refuses it (AI_DECIDES_OFF). Every CLI caller passes the Git check.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import time
import unittest

from test_ai_decides import turn_ai_decides
from test_artifact_observation import ObservationCase
import test_finish
from test_finish import APP, FinishFixture
from test_impact_review import assessment
from test_test_runs import report
from inspan.code.outside_commits import OUTSIDE_NOTE, OUTSIDE_NOTE_AI, OUTSIDE_NOTE_LOOP
from inspan.code.test_runs import TestRunError, record_test_run
from inspan.core.ai_decisions import decision_feed
from inspan.core.artifact_observation import (ArtifactObservationError, get_artifact_status,
                                              record_artifact_observation, record_artifact_observations)
from inspan.core.impact_review import prepare_impact_review, record_impact_review
from inspan.core.model_store import decode_json, encode_json
from inspan.core.query import ModelQuery

ROOT = Path(__file__).resolve().parents[1]
OBSERVATION_CALLS = ('record_artifact_observation', 'record_artifact_observations', 'observe_change_set')


DECISION = {'decidedBy': 'ai:loop', 'reason': 'Read the tidy commit: it swaps the operands of a sum',
            'evidence': [{'reference': 'abc1234', 'description': 'a + b became b + a; same result'}]}
AI_WORDS = ['--ai', 'loop', '--reason', 'Read the tidy commit: b + a is the same sum',
            '--evidence', 'HEAD', 'a + b became b + a']


def stamp(delta=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=delta)).strftime('%Y-%m-%dT%H:%M:%SZ')


class OutsideAcknowledgementTests(ObservationCase):
    """Core's rules with a stand-in for the Git check: which acknowledgement records a file a commit changed."""

    def setUp(self):
        super().setUp()
        self.observe()
        self.file.write_bytes(b'changed by a commit made outside the session\n')
        self.committed_at = stamp(-3600)

    def outside(self, root, query, ids):
        return [{'artifactId': aid, 'path': query.artifacts[aid]['path'], 'commits': ['abc1234', 'def5678'],
                 'committedAt': self.committed_at, 'keys': ['PRD-003']} for aid in ids]

    def record(self, **why):
        return record_artifact_observation(self.project, self.aid, outside=self.outside, **why)['record']

    def refused(self, code, **why):
        with self.assertRaises(ArtifactObservationError) as caught:
            self.record(**why)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(self.status()['state'], 'changed', 'a refused record writes nothing')
        return caught.exception

    def evidence(self, **changes):
        value = {'id': 'tr_' + 'a' * 32, 'nodeIds': ['n_prd_003'], 'outcome': 'passed', 'recordedAt': stamp(1),
                 'freshness': 'current', 'artifactIds': []}
        return lambda root, query: {**value, **changes}

    def loop_mode(self):
        path = self.project / 'config.json'
        config = decode_json(path.read_bytes())
        config['approval']['deferReview'] = {'maxOpen': 25, 'destructive': 'block'}
        path.write_bytes(encode_json(config))

    def test_no_acknowledgement_is_refused_with_the_commits_and_keys(self):
        error = self.refused('COMMITTED_OUTSIDE')
        self.assertEqual(error.as_dict()['commits'], ['abc1234', 'def5678'])
        self.assertEqual(error.as_dict()['keys'], ['PRD-003'])
        self.assertIn('--reason', str(error))

    def test_a_reason_outside_loop_mode_records_the_commits(self):
        record = self.record(reason='Read the commit: it renames a local variable')
        self.assertEqual(record['designChange'], {'reason': 'Read the commit: it renames a local variable'})
        self.assertEqual(record['outsideCommits'], ['abc1234', 'def5678'])

    def test_a_reason_in_loop_mode_does_not_acknowledge(self):
        self.loop_mode()
        self.assertNotIn('--reason', str(self.refused('COMMITTED_OUTSIDE', reason='trust me')))

    def test_a_core_generated_reason_never_acknowledges(self):
        receipt = record_artifact_observations(self.project, [self.aid], outside=self.outside,
                                               reason='bound by the change', generated=True)
        [result] = receipt['results']
        self.assertEqual((result['status'], result['error']['code']), ('error', 'COMMITTED_OUTSIDE'))
        self.assertEqual(self.status()['state'], 'changed')

    def test_an_impact_review_records_the_commits(self):
        change = self.commit_ops([{  # a rule change n_prd_003, the Node the file is bound to, depends on
            'opId': 'op_edit_node', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Change design',
            'nodeId': 'n_dom_002', 'expectedRevision': ModelQuery(self.project).get_node('n_dom_002')['revision'],
            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Changed rule'}]}], 'review')[0]
        request = prepare_impact_review(self.project, change['id'], 'n_prd_003')
        request['assessment'] = assessment()
        review = record_impact_review(self.project, request)['record']
        self.loop_mode()
        record = self.record(impact_review=review['id'])
        self.assertEqual(record['designChange']['impactReview']['id'], review['id'])
        self.assertEqual(record['outsideCommits'], ['abc1234', 'def5678'])

    def test_a_passed_current_run_recorded_after_the_commit_records_the_file(self):
        self.loop_mode()
        record = self.record(test_run=self.evidence())
        self.assertEqual(record['designChange'], {'testRun': {'id': 'tr_' + 'a' * 32, 'nodeIds': ['n_prd_003']}})
        self.assertEqual(record['outsideCommits'], ['abc1234', 'def5678'])

    def test_a_run_that_is_no_evidence_is_refused(self):
        cases = {
            'failed': {'outcome': 'failed'},
            'stale': {'freshness': 'stale'},
            'before the commit': {'recordedAt': stamp(-7200)},
            'own test file': {'artifactIds': [self.aid]},
            'other Nodes': {'nodeIds': ['n_feat_012']},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                self.refused('TEST_RUN_NOT_EVIDENCE', test_run=self.evidence(**changes))
        self.committed_at = None
        with self.subTest('before the latest observation'):
            self.refused('TEST_RUN_NOT_EVIDENCE', test_run=self.evidence(recordedAt='2020-01-01T00:00:00Z'))

    def test_the_acknowledgements_are_exclusive(self):
        self.refused('INVALID_OBSERVATION', reason='x', test_run=self.evidence())

    def test_ai_decision_under_ai_decider_records_the_commit_with_ai_decision(self):
        turn_ai_decides(self.project, 'on')
        # The message names the AI decision, not an impact review the AI cannot get for a file outside a ChangeSet.
        message = str(self.refused('COMMITTED_OUTSIDE'))
        self.assertIn('--ai ai:<name>', message)
        self.assertNotIn('--impact-review', message)
        record = self.record(ai_decision=DECISION)
        self.assertEqual(record['designChange'], {'aiDecision': DECISION})
        self.assertEqual(record['outsideCommits'], ['abc1234', 'def5678'])

    def test_ai_decision_on_a_file_bound_to_an_important_value_names_it_in_the_feed(self):
        """The AI may acknowledge such a commit (it restores what breaks the decision first); the feed entry names the
        bound Nodes that hold a value marked important, so the person sees which decision it touched."""
        node = ModelQuery(self.project).get_node('n_prd_003')
        self.commit_ops([{'opId': 'op_keep', 'action': 'update_node', 'basis': 'user_explicit',
                          'reason': 'The person said to keep it', 'nodeId': 'n_prd_003',
                          'expectedRevision': node['revision'],
                          'changes': [{'op': 'add', 'path': '/content/x-important', 'value': [{
                              'path': '/content/description', 'value': node['content']['description'],
                              'why': 'keep this description'}]}]}], 'keep')
        turn_ai_decides(self.project, 'on')
        self.record(ai_decision=DECISION)
        [entry] = [item for item in decision_feed(self.project)['items'] if item['kind'] == 'observation']
        self.assertEqual(entry['subject']['importantNodeIds'], ['n_prd_003'])
        self.assertEqual(entry['subject']['outsideCommits'], ['abc1234', 'def5678'])

    def test_ai_decision_on_a_file_with_no_important_value_names_none(self):
        turn_ai_decides(self.project, 'on')
        self.record(ai_decision=DECISION)
        [entry] = [item for item in decision_feed(self.project)['items'] if item['kind'] == 'observation']
        self.assertNotIn('importantNodeIds', entry['subject'])

    def reviewed(self, actor):
        change = self.commit_ops([{
            'opId': 'op_edit_node', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Change design',
            'nodeId': 'n_dom_002', 'expectedRevision': ModelQuery(self.project).get_node('n_dom_002')['revision'],
            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Changed rule'}]}], 'review')[0]
        request = prepare_impact_review(self.project, change['id'], 'n_prd_003')
        request['assessment'] = {**assessment(), 'actor': actor}
        review = record_impact_review(self.project, request)['record']
        self.record(impact_review=review['id'])
        return review['id']

    def test_under_the_ai_decider_a_review_that_acknowledged_an_outside_commit_is_listed(self):
        """Whatever actor it names: an AI's review under a person's name would otherwise acknowledge it unseen."""
        turn_ai_decides(self.project, 'on')
        review = self.reviewed({'kind': 'human', 'name': 'Jane Doe'})
        [entry] = [item for item in decision_feed(self.project)['items'] if item['decisionId'] == review]
        self.assertEqual((entry['kind'], entry['decidedBy']), ('impact_review', 'Jane Doe'))
        self.assertEqual(entry['subject']['outsideCommits'], ['abc1234', 'def5678'])

    def test_under_the_person_decider_a_person_review_is_not_listed(self):
        review = self.reviewed({'kind': 'human', 'name': 'Jane Doe'})
        self.assertFalse([item for item in decision_feed(self.project)['items'] if item['decisionId'] == review])

    def test_ai_decision_acknowledges_test_code_where_a_run_cannot(self):
        turn_ai_decides(self.project, 'on')
        self.refused('TEST_RUN_NOT_EVIDENCE', test_run=self.evidence(artifactIds=[self.aid]))
        self.assertEqual(self.record(ai_decision=DECISION)['designChange'], {'aiDecision': DECISION})

    def test_ai_decision_with_hand_edited_decider_is_AI_DECIDES_OFF(self):
        self.refused('AI_DECIDES_OFF', ai_decision=DECISION)  # the person decider
        path = self.project / 'config.json'
        config = decode_json(path.read_bytes())
        config['approval']['decider'] = 'ai'  # by hand: Core does not count it
        path.write_bytes(encode_json(config))
        self.refused('AI_DECIDES_OFF', ai_decision=DECISION)


class OutsideCommitCLITests(FinishFixture):
    """The real Git check through the CLI: a third-party commit after the checks, at least a second later."""

    git = test_finish.CommittedOutsideTests.git

    def setUp(self):
        super().setUp()
        self.prepared()
        self.assertEqual(self.record()['status'], 'done')
        self.git('init', '-q')
        self.git('add', '-A')
        self.git('commit', '-qm', 'checked')
        query = ModelQuery(self.store)
        self.app = next(a['id'] for a in query.artifacts.values() if a['path'] == 'app.py')
        self.tests = next(a['id'] for a in query.artifacts.values() if a['path'] == 'test_app.py')
        self.early = self.run_record()  # a passed run recorded before the commit
        time.sleep(1.1)  # commit times are whole seconds: the commit is newer than the observations
        (self.directory / 'app.py').write_bytes(APP.replace(b'a + b', b'b + a'))
        self.git('commit', '-qam', 'third-party tidy')
        time.sleep(1.1)

    def run_record(self, exit_code=0):
        now = datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')
        value = report(self.tests, nodes=(self.node_id,), exit_code=exit_code,
                       summary=(1, 0, 0) if exit_code == 0 else (0, 1, 0), startedAt=now, finishedAt=now)
        return record_test_run(self.store, value)['record']['id']

    def observe(self, *args, code=0):
        result = self.execute('artifact-observation', 'record', self.app, *args, code=code)
        return json.loads(result.stdout if code == 0 else result.stderr)

    def loop_mode(self):
        config = decode_json((self.store / 'config.json').read_bytes())
        path, request, _ = self.prepare({
            'opId': 'op_loop', 'action': 'update_config', 'basis': 'user_explicit', 'reason': 'Loop mode on',
            'expectedRevision': config['revision'],
            'changes': [{'op': 'add', 'path': '/approval/deferReview', 'value': {'maxOpen': 25, 'destructive': 'block'}}]})
        # Turning loop mode on is a person's at a terminal (humanTerminal): a synthetic terminal approval.
        approval = self.save('loop-approval.json', {
            'status': 'approved', 'requestHash': request['requestHash'], 'approvedBy': 'test-only-synthetic-human',
            'approvedAt': '2026-11-12T12:00:00Z', 'approvedVia': 'interactive_tty'})
        self.assertEqual(json.loads(self.execute('apply', path, '--approval', approval).stdout)['status'], 'applied')

    def head(self):
        import subprocess
        return subprocess.run(['git', 'rev-parse', '--short=7', 'HEAD'], cwd=self.directory, check=True,
                              capture_output=True, text=True).stdout.strip()

    def latest(self):
        return get_artifact_status(self.store, self.app)['latestRecord']

    def test_record_is_refused_without_an_acknowledgement(self):
        error = self.observe(code=2)['error']
        self.assertEqual(error['code'], 'COMMITTED_OUTSIDE')
        self.assertEqual(error['commits'][0], self.head())
        self.assertIn(self.key, error['keys'])

    def test_a_reason_records_the_commit(self):
        self.observe('--reason', 'Read the tidy commit: b + a is the same sum')
        self.assertEqual(self.latest()['outsideCommits'][0], self.head())

    def test_an_unknown_impact_review_is_refused(self):
        # A stored review records the file with outsideCommits (OutsideAcknowledgementTests): here the flag's path.
        self.assertEqual(self.observe('--impact-review', 'ir_' + 'f' * 32, code=2)['error']['code'],
                         'UNKNOWN_IMPACT_REVIEW')

    def test_a_test_run_after_the_commit_records_it_and_others_are_refused(self):
        failed = self.run_record(exit_code=1)
        for run in (self.early, failed):
            with self.subTest(run=run):
                self.assertEqual(self.observe('--test-run', run, code=2)['error']['code'], 'TEST_RUN_NOT_EVIDENCE')
        passed = self.run_record()
        self.observe('--test-run', passed)
        self.assertEqual(self.latest()['designChange']['testRun'], {'id': passed, 'nodeIds': [self.node_id]})

    def test_a_stale_run_is_refused(self):
        passed = self.run_record()
        (self.directory / 'test_app.py').write_bytes(b'# the test changed after the run\n')
        self.assertEqual(self.observe('--test-run', passed, code=2)['error']['code'], 'TEST_RUN_NOT_EVIDENCE')

    def test_finish_and_change_observe_refuse_it(self):
        self.assertEqual(self.finish(code=1)['status'], 'needs_reason')
        proposal = self.save('design/again.proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_outside_again',
            'status': 'ready', 'summary': 'Synthetic outside fixture', 'questions': [],
            'operations': [{'opId': 'op_edit', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Edit',
                            'nodeId': self.node_id,
                            'expectedRevision': ModelQuery(self.store).get_node(self.node_id)['revision'],
                            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Task list v2'}]}]})
        result = self.execute('change', proposal, '--observe', '--format', 'json', code=5)
        observations = json.loads(result.stdout)['observations']
        codes = {item['path']: item['error']['code'] for item in observations['items'] if item['status'] == 'error'}
        self.assertEqual(codes['app.py'], 'COMMITTED_OUTSIDE')

    def test_loop_mode_refuses_a_reason_and_names_an_impact_review(self):
        self.loop_mode()
        refused = self.observe('--reason', 'trust me', code=2)['error']
        self.assertEqual(refused['code'], 'LOOP_REASON_REFUSED')
        self.assertEqual(self.finish('--reason', 'trust me', code=2)['error']['code'], 'LOOP_REASON_REFUSED')
        result = self.finish(code=1)
        self.assertEqual(result['status'], 'needs_reason')
        self.assertTrue(any('--impact-review' in line for line in result['next']), result['next'])
        self.assertFalse(any('--reason' in line for line in result['next']), result['next'])


    def ai_observe(self, *ids, code=0):
        result = self.execute('artifact-observation', 'record', *(ids or (self.app,)), *AI_WORDS, code=code)
        return json.loads(result.stdout if code == 0 else result.stderr)

    def test_ai_decision_under_ai_decider_records_the_commit_with_ai_decision(self):
        turn_ai_decides(self.store, 'on')
        error = self.observe(code=2)['error']
        self.assertEqual(error['code'], 'COMMITTED_OUTSIDE')
        self.assertIn('--ai ai:<name>', error['message'])
        self.ai_observe()
        latest = self.latest()
        self.assertEqual(latest['designChange']['aiDecision']['decidedBy'], 'ai:loop')  # a bare name is normalized
        self.assertEqual(latest['outsideCommits'][0], self.head())
        [entry] = [item for item in decision_feed(self.store)['items'] if item['kind'] == 'observation']
        self.assertEqual((entry['decisionId'], entry['subject']['path'], entry['state']),
                         (latest['id'], 'app.py', 'standing'))

    def test_ai_decision_acknowledges_test_code_changed_outside_then_test_run_records(self):
        """The loop's deadlock: an outside commit leaves a test file stale, so no run can be recorded (its test file is
        not current) and no run acknowledges its own test file. An AI decision records both files; the run and
        finish --ran then go through."""
        turn_ai_decides(self.store, 'on')
        (self.directory / 'test_app.py').write_bytes(test_finish.TEST + b'# tidy\n')
        self.git('commit', '-qam', 'third-party test tidy')
        time.sleep(1.1)
        with self.assertRaises(TestRunError) as caught:
            self.run_record()
        self.assertEqual(caught.exception.code, 'STALE_OBSERVATION')
        self.assertEqual(self.execute('artifact-observation', 'record', self.tests, '--test-run', self.early,
                                      code=2).returncode, 2)
        receipt = self.ai_observe(self.app, self.tests)
        self.assertEqual(receipt['counts']['recorded'], 2, receipt)
        tests = get_artifact_status(self.store, self.tests)['latestRecord']
        self.assertEqual(tests['designChange']['aiDecision']['decidedBy'], 'ai:loop')
        self.assertTrue(tests['outsideCommits'])
        self.run_record()  # the test file is current: the run is recorded
        self.assertEqual(self.finish()['status'], 'observed')
        (self.directory / 'design' / 'test.out').write_text(test_finish.OUTPUT)  # the tests run after the first call
        self.assertEqual(self.record()['status'], 'done')

    def count(self):
        return len(get_artifact_status(self.store, self.app)['records'])

    def test_reason_without_ai_under_ai_decider_names_the_argv(self):
        turn_ai_decides(self.store, 'on')
        before = self.count()
        error = self.observe('--reason', 'trust me', code=2)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('under AI decision mode a reason is an AI decision: add --ai ai:<name> and --evidence REF DESC',
                      error['message'])
        # One argv line in a list of argv lines, the shape of every error's nextArgv (as RECOVERY_REQUIRED's).
        self.assertEqual(error['nextArgv'], [['inspan', 'artifact-observation', 'record', self.app, '--ai',
                                              'ai:<name>', '--reason', 'trust me', '--evidence', '<commit>',
                                              '<what it showed>']])
        error = self.finish('--reason', 'trust me', code=2)['error']
        self.assertEqual((error['code'], error['nextArgv'][0][:3]),
                         ('INVALID_INPUT', ['inspan', 'finish', self.change_id]))
        missing = self.observe('--ai', 'loop', '--reason', 'x', code=2)['error']
        self.assertEqual(missing['nextArgv'][0][:3], ['inspan', 'artifact-observation', 'record'])
        # apply --observe names artifact-observation record --ai, never an --ai-decide it does not have.
        refused = json.loads(self.execute('apply', 'design/none.prepared.json', '--observe', '--reason', 'trust me',
                                          code=2).stderr)['error']
        self.assertEqual(refused['code'], 'INVALID_INPUT')
        self.assertIn('apply --observe takes --test-run TR or nothing', refused['message'])
        self.assertIn('artifact-observation record AID --ai ai:<name>', refused['message'])
        self.assertNotIn('--ai-decide', refused['message'])
        self.assertEqual(self.count(), before, 'nothing was recorded')

    def test_ai_decision_with_hand_edited_decider_is_AI_DECIDES_OFF(self):
        self.assertEqual(self.ai_observe(code=2)['error']['code'], 'AI_DECIDES_OFF')  # the person decider
        path = self.store / 'config.json'
        config = decode_json(path.read_bytes())
        config['approval']['decider'] = 'ai'  # by hand: Core does not count it
        path.write_bytes(encode_json(config))
        self.assertEqual(self.ai_observe(code=2)['error']['code'], 'AI_DECIDES_OFF')

    def test_defer_review_loop_mode_still_refuses_a_reason(self):
        self.loop_mode()
        self.assertEqual(self.observe('--reason', 'trust me', code=2)['error']['code'], 'LOOP_REASON_REFUSED')
        self.assertEqual(self.ai_observe(code=2)['error']['code'], 'AI_DECIDES_OFF')

    def test_ai_flags_need_reason_and_evidence(self):
        turn_ai_decides(self.store, 'on')
        before = self.count()
        cases = {
            'no reason': ['--ai', 'loop', '--evidence', 'HEAD', 'x'],
            'no evidence': ['--ai', 'loop', '--reason', 'x'],
            'evidence alone': ['--evidence', 'HEAD', 'x'],
            'a person name': ['--ai', 'Jane Doe', '--reason', 'x', '--evidence', 'HEAD', 'x'],
        }
        for name, words in cases.items():
            with self.subTest(name):
                self.assertEqual(self.observe(*words, code=2)['error']['code'], 'INVALID_INPUT')
        placeholder = self.observe('--ai', 'loop', '--reason', '<what you compared>', '--evidence', 'HEAD', 'x',
                                   code=2)['error']
        # The CLI refuses a printed placeholder before Core sees it (Core's own INVALID_OBSERVATION stays behind it).
        self.assertEqual(placeholder['code'], 'INVALID_INPUT')
        self.assertIn("printed placeholder '<what you compared>'", placeholder['message'])
        self.assertEqual(self.finish('--ai', 'loop', code=2)['error']['code'], 'INVALID_INPUT')
        self.assertEqual(self.count(), before, 'nothing was recorded')


    def test_finish_note_under_ai_decider_says_restore_and_record(self):
        turn_ai_decides(self.store, 'on')
        result = self.finish(code=1)
        self.assertEqual(result['status'], 'needs_reason')
        self.assertIn('no token was written: ' + OUTSIDE_NOTE_AI, result['notes'])
        self.assertNotIn('do not undo', OUTSIDE_NOTE_AI)
        for words in ('restore that part', 'never rewrite history', 'report each restoration', 'inferred'):
            self.assertIn(words, OUTSIDE_NOTE_AI)
        [line] = result['next']  # one --ai line acknowledges every file listed
        self.assertIn("--ai 'ai:<name>'", line)
        self.assertNotIn('--impact-review', line)

    def test_person_decider_note_unchanged(self):
        result = self.finish(code=1)
        self.assertIn('no token was written: ' + OUTSIDE_NOTE, result['notes'])
        self.assertIn('do not undo it or change the design yourself: report it for the person to decide', OUTSIDE_NOTE)
        self.assertFalse(any('--ai' in line for line in result['next']), result['next'])
        self.loop_mode()
        result = self.finish(code=1)
        self.assertIn('no token was written: ' + OUTSIDE_NOTE_LOOP, result['notes'])
        self.assertIn('do not undo it or change the design', OUTSIDE_NOTE_LOOP)

    def test_committed_outside_message_names_ai_form_under_ai_decider(self):
        person = self.observe(code=2)['error']['message']
        self.assertNotIn('--ai', person)
        self.assertNotIn('restore', person)
        turn_ai_decides(self.store, 'on')
        message = self.observe(code=2)['error']['message']
        for words in ('restore any part that contradicts a decision the design records', 'never rewriting history',
                      "--ai ai:<name> --reason '<what you compared>' --evidence <commit> '<what it showed>'",
                      'report each restoration to the person'):
            self.assertIn(words, message)
        self.assertNotIn('--impact-review', message)


class EveryCLICallerChecksGitTests(unittest.TestCase):
    def test_every_observation_call_under_cli_passes_outside(self):
        calls = []
        for path in sorted((ROOT / 'src/inspan/cli').glob('*.py')):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Call):
                    name = getattr(node.func, 'id', None) or getattr(node.func, 'attr', None)
                    if name in OBSERVATION_CALLS:
                        calls.append((path.name, node.lineno, {k.arg for k in node.keywords}))
        self.assertTrue(calls)
        self.assertEqual([c[:2] for c in calls if 'outside' not in c[2]], [])


if __name__ == '__main__':
    unittest.main()
