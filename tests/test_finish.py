"""`inspan finish`: the steps after the code of a managed ChangeSet in two calls around the session's own test run.

The first call registers, binds and observes; the second records the run the session reported, its impact reviews
and the handoff gate. Core never runs the tests, an unresolved binding writes nothing, and a file changed between
the calls is refused (STALE_OBSERVATION).
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
import shlex
import tempfile
from pathlib import Path
import unittest

from test_ai_decides import turn_ai_decides
from test_init_preset import PresetJourney
from inspan.cli.apply import CHANGE_APPROVAL
from inspan.report.open_items import EDGES_OPTIONAL
from inspan.cli.finish import (BLOCKED_ON, RENAME_DECIDE_WHY, RENAME_EVIDENCE, _pending_proposal, ai_decide_steps,
                               approval_note, blocked_on, finish_text, next_lines)
from inspan.code.test_runs import parse_counts
from inspan.core.model_store import encode_json

APP = b'def add(a, b):\n    return a + b\n'
TEST = b'import unittest\nfrom app import add\n\n\nclass T(unittest.TestCase):\n    def test_add(self):\n' \
       b'        self.assertEqual(add(1, 2), 3)\n'
OUTPUT = 'Ran 1 test in 0.000s\n\nOK\n'


class FinishFixture(PresetJourney):
    """An applied L3 screen change of a lite project, with code and test code written for it."""

    def setUp(self):
        super().setUp()
        self.execute('init', '--preset', 'lite')
        proposal = self.directory / 'design' / 'screen.proposal.json'
        proposal.parent.mkdir(exist_ok=True)
        proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_finish_screen',
            'status': 'ready', 'summary': 'Synthetic finish fixture', 'questions': [],
            'operations': [self.node('screen', 'L3', 'screen', 'Task list')]}))
        result = json.loads(self.execute('change', proposal, '--format', 'json').stdout)
        self.change_id = result['changeSetId']
        self.assertEqual(result['next'], [f'inspan finish {self.change_id}'])
        [node] = json.loads(self.execute('search', 'Task list').stdout)
        self.key, self.node_id = node['key'], node['id']
        (self.directory / 'app.py').write_bytes(APP)
        (self.directory / 'test_app.py').write_bytes(TEST)

    def finish(self, *args, code=0):
        result = self.execute('finish', self.change_id, '--format', 'json', *args, code=code)
        return json.loads(result.stdout) if result.stdout else json.loads(result.stderr)

    def prepared(self, output=OUTPUT):
        result = self.finish('--bind', f'test_app.py={self.key}')
        (self.directory / 'design' / 'test.out').write_text(output)  # the tests run after the first call
        return result

    def record(self, *args, code=0):
        return self.finish('--ran', '0', '--output', 'design/test.out', *args,
                           '--', 'python', '-m', 'unittest', code=code)



class FinishTests(FinishFixture):
    def test_an_unknown_node_for_a_file_writes_nothing_and_names_the_flag(self):
        before = sorted(p.name for p in (self.directory / 'design').iterdir())
        result = self.finish(code=1)
        self.assertEqual(result['status'], 'needs_binding')
        self.assertEqual((result['blockedOn'], result['humanItems']), (['ai_work', 'test_run'], 0))
        self.assertIn(f"inspan finish {self.change_id} --bind 'test_app.py=<KEY>'", result['next'])
        self.assertEqual(sorted(p.name for p in (self.directory / 'design').iterdir()), before)

    def test_under_ai_decision_mode_the_change_next_carries_the_bind_decision_words(self):
        # Loop-12 round 6 (t02): under AI decision mode change's next was a bare finish, and the session ran it before
        # the call with its decision. The next names the words of the first call, as the start bundle's aiFirstCall.
        turn_ai_decides(self.store, 'on')
        proposal = self.directory / 'design' / 'detail.proposal.json'
        proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_finish_detail',
            'status': 'ready', 'summary': 'Synthetic detail screen', 'questions': [],
            'operations': [self.node('detail', 'L3', 'screen', 'Task detail')]}))
        result = json.loads(self.execute('change', proposal, '--format', 'json').stdout)
        change = result['changeSetId']
        self.assertEqual(result['next'], [f"inspan finish {change} --bind '<PATH=KEY>' --ai 'ai:<name>' --reason "
                                          "'<why>' --evidence '<what you checked>' '<what it showed>'"])

    def test_a_node_owed_code_gets_a_bind_placeholder_in_next(self):
        # Loop-12 round 6 (t01): the needs_binding next repeated the --bind values without the Node owed code.
        result = self.finish('--bind', f'test_app.py={self.key}', '--file', 'test_app.py', code=1)
        self.assertEqual(result['status'], 'needs_binding', result)
        [owed] = [item for item in result['left'] if item['kind'] == 'node_without_code']
        self.assertEqual(owed['line'], f"{self.key} has no code: write it, or name the file written for it: "
                                       f"--bind <file>={self.key}")
        self.assertEqual(result['nextArgv'][0]['argv'][-2:], ['--bind', f'<file>={self.key}'])
        self.assertIn(f'{self.key} (L3 screen) -> {self.key}', result['notes'][-1])

    def test_needs_binding_under_ai_decision_mode_carries_the_decision_words_and_the_test_chain(self):
        # Loop-12 round 6 (t01): the needs_binding next left out --ai/--reason/--evidence, so the filled line stopped
        # once more for the bind approval; and the filled <file>=KEY placeholder named a file --bind already named.
        turn_ai_decides(self.store, 'on')
        result = self.finish('--bind', f'test_app.py={self.key}', '--file', 'test_app.py', code=1)
        self.assertEqual(result['status'], 'needs_binding', result)
        argv = result['nextArgv'][0]['argv']
        self.assertEqual(argv[-7:], ['--ai', 'ai:<name>', '--reason', '<why>', '--evidence', '<what you checked>',
                                     '<what it showed>'])
        given = self.finish('--bind', f'test_app.py={self.key}', '--file', 'test_app.py', '--ai', 'claude',
                            '--reason', 'Bound my files', '--evidence', 'test_app.py', 'tests the screen', code=1)
        self.assertEqual(given['nextArgv'][0]['argv'][-7:], ['--ai', 'claude', '--reason', 'Bound my files',
                                                           '--evidence', 'test_app.py', 'tests the screen'])
        # The text form of a first call that stopped carries the tests and the --ran call after it.
        text = self.execute('finish', self.change_id, '--bind', f'test_app.py={self.key}', '--file', 'test_app.py',
                            code=1).stdout
        output = shlex.quote(str(Path('design/test.out')))
        self.assertIn(f"--evidence '<what you checked>' '<what it showed>' && {{ <your test command> > "
                      f"{output} 2>&1; inspan finish {self.change_id} --ran $? --output {output} -- "
                      "<your test command>; }", text)
        self.assertNotIn('&&', json.dumps(result['next']))  # JSON keeps the plain call
        # The placeholder filled with a file another --bind names runs as it is: both values are joined.
        done = self.finish('--bind', f'test_app.py={self.key}', '--bind', f'app.py={self.key}',
                           '--bind', f'app.py={self.key}', '--ai', 'claude', '--reason', 'Bound my files',
                           '--evidence', 'app.py', 'implements the screen')
        self.assertEqual(done['status'], 'observed', done)

    def test_owed_bind_follows_an_engineering_rule_and_a_spec_gets_a_test_file(self):
        from inspan.cli.finish import owed_bind
        self.assertEqual(owed_bind({'kind': 'node_without_code', 'key': 'ENG-001', 'layer': 'L5'}),
                         '<file>=follows:ENG-001')
        self.assertEqual(owed_bind({'kind': 'node_without_code', 'key': 'ARC-001', 'layer': 'L4'}), '<file>=ARC-001')
        self.assertEqual(owed_bind({'kind': 'spec_without_test_code', 'key': 'FEAT-001', 'layer': 'L6'}),
                         '<test file>=FEAT-001')

    def test_two_calls_link_observe_record_and_pass_the_gate(self):
        first = self.prepared()
        self.assertEqual(first['status'], 'observed')
        self.assertEqual((first['blockedOn'], first['exitCode']), (['test_run'], 0))  # the tests come next
        self.assertEqual(first['bind']['status'], 'applied')
        token = self.directory / 'design' / f'finish-{self.change_id[4:12]}.json'
        self.assertTrue(token.exists())
        output = shlex.quote(str(Path('design/test.out')))
        self.assertIn(f'--ran $? --output {output} -- <your test command>', first['next'][0])
        second = self.record()
        self.assertEqual(second['status'], 'done')
        self.assertEqual((second['blockedOn'], second['humanItems'], second['exitCode']), ([], 0, 0))
        self.assertEqual((second['testRun']['outcome'], second['testRun']['summary']),
                         ('passed', {'passed': 1, 'failed': 0, 'skipped': 0}))
        self.assertEqual((second['check']['status'], second['scopeGate']['status'], second['projectGate']['status']),
                         ('complete', 'passed', 'passed'))
        self.assertEqual(second['testRun']['status'], 'recorded')
        runs = json.loads(self.execute('test-run', 'show', '--change-set', self.change_id).stdout)
        [item] = runs['items']
        self.assertEqual(item['record']['request']['command']['argv'], ['python', '-m', 'unittest'])
        self.execute('open-items', '--fail-on', 'loop')  # the loop gate finish checks: MANAGED_GATE

    def test_a_file_changed_after_the_first_call_is_refused(self):
        self.prepared()
        (self.directory / 'app.py').write_bytes(APP + b'# edited after the observation\n')
        error = self.record(code=2)
        self.assertEqual(error['error']['code'], 'STALE_OBSERVATION')

    def test_a_registration_only_change_between_the_calls_is_observed_again_not_refused(self):
        """A test unit rename (or any Artifact-only change) applied between the calls moves the file's registration,
        not its bytes or design: the second call observes it again with the same bytes and records the run. A design
        change between the calls still refuses it."""
        self.prepared()
        listed = json.loads(self.execute('artifacts', '--path', 'test_app.py', '--details').stdout)
        [artifact] = listed['items'] if isinstance(listed, dict) else listed
        proposal = self.directory / 'design' / 'units.proposal.json'
        proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_finish_units',
            'status': 'ready', 'summary': 'Declare the test unit', 'questions': [],
            'operations': [{'opId': 'op_units', 'action': 'update_artifact', 'basis': 'user_explicit',
                            'reason': 'Declare its test', 'artifactId': artifact['id'],
                            'expectedRevision': artifact['revision'],
                            'changes': [{'op': 'add', 'path': '/units', 'value': [
                                {'tempId': 'tmp:unit_add', 'kind': 'test', 'name': 'T.test_add'}]}]}]}))
        stopped = json.loads(self.execute('change', proposal, '--format', 'json', code=CHANGE_APPROVAL).stdout)
        (self.directory / 'design' / 'units.approval.json').write_bytes(encode_json({
            'status': 'approved', 'requestHash': stopped['requestHash'], 'approvedBy': 'test-only-synthetic-human',
            'approvedAt': '2026-11-12T12:00:00Z'}))
        self.execute('apply', 'design/units.prepared.json', '--approval', 'design/units.approval.json')
        token = self.directory / 'design' / f'finish-{self.change_id[4:12]}.json'
        before = json.loads(token.read_text())['observations']
        second = self.record()
        self.assertEqual(second['status'], 'done', second)
        self.assertTrue(any(note.startswith('observed again with the same bytes: test_app.py')
                            for note in second['notes']), second['notes'])
        self.assertNotEqual(json.loads(token.read_text())['observations'], before)
        # A design change between the calls is no registration change: still refused.
        self.prepared()
        node = json.loads(self.execute('get', self.key).stdout)
        proposal = self.directory / 'design' / 'title.proposal.json'
        proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_finish_design',
            'status': 'ready', 'summary': 'Rename the screen', 'questions': [],
            'operations': [{'opId': 'op_title', 'action': 'update_node', 'basis': 'user_explicit',
                            'reason': 'Renamed', 'nodeId': self.node_id, 'expectedRevision': node['revision'],
                            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Task board'}]}]}))
        self.execute('change', proposal, '--format', 'json')
        self.assertEqual(self.record(code=2)['error']['code'], 'STALE_OBSERVATION')

    def test_output_written_before_the_first_call_is_refused(self):
        out = self.directory / 'design' / 'test.out'
        out.write_text(OUTPUT)
        self.finish('--bind', f'test_app.py={self.key}')
        os.utime(out, (0, 0))
        self.assertEqual(self.record(code=2)['error']['code'], 'INVALID_TEST_RUN')

    def test_a_test_file_the_first_call_did_not_observe_is_refused(self):
        """Bound and observed by another command between the calls: the run would cite bytes that never ran."""
        self.finish('--file', 'app.py', '--bind', f'app.py={self.key}', code=0)
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        proposal = self.directory / 'design' / 'tests.proposal.json'
        proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_finish_tests',
            'status': 'ready', 'summary': 'Synthetic finish fixture', 'questions': [],
            'operations': [{'opId': 'op_tests', 'action': 'create_artifact', 'tempId': 'tmp:tests',
                            'basis': 'authored', 'forChangeSet': self.change_id, 'reason': 'Its test',
                            'artifact': {'path': 'test_app.py', 'bindings': [
                                {'nodeId': self.node_id, 'relation': 'verifies', 'status': 'confirmed',
                                 'reason': 'Its test'}]}}]}))
        self.execute('change', proposal, '--observe')
        self.assertEqual(self.record(code=2)['error']['code'], 'STALE_OBSERVATION')

    def test_a_failed_run_is_recorded_as_failed_and_is_not_done(self):
        self.prepared('FAIL: test_add\nRan 1 test in 0.000s\n\nFAILED (failures=1)\n')
        result = self.finish('--ran', '1', '--output', 'design/test.out', '--', 'python', '-m', 'unittest', code=1)
        self.assertEqual((result['testRun']['outcome'], result['status']), ('failed', 'open'))
        self.assertIn('test_run', result['blockedOn'])
        self.assertEqual(result['exitCode'], 1)

    def test_a_placeholder_reason_is_refused(self):
        self.assertEqual(self.finish('--bind', f'test_app.py={self.key}', '--reason', '<why>', code=2)['error']['code'],
                         'INVALID_INPUT')

    def test_flags_of_the_other_call_are_refused(self):
        for args in (('--ran', '0', '--bind', 'app.py=X'), ('--output', 'design/test.out'),
                     ('--review', 'X', 'no_change', 'why', '--bind', 'app.py=X')):
            with self.subTest(args=args):
                self.assertEqual(self.finish(*args, code=2)['error']['code'], 'INVALID_INPUT')

    def test_a_review_with_a_placeholder_or_addressed_is_refused_before_the_run_is_recorded(self):
        self.prepared()
        for review in (('--review', self.key, 'addressed', 'done'), ('--review', self.key, 'no_change', '<why>'),
                       ('--review', self.key, 'no_change', 'not a candidate of this ChangeSet')):
            with self.subTest(review=review):
                self.record(*review, '--actor', 'test-agent', code=2)
        runs = json.loads(self.execute('test-run', 'show', '--change-set', self.change_id).stdout)
        self.assertEqual(runs['items'], [])


    def test_a_lone_actor_is_noted_not_refused(self):
        result = self.finish('--bind', f'test_app.py={self.key}', '--actor', 'Dana')
        self.assertEqual(result['status'], 'observed')
        self.assertIn('--actor was ignored', ' '.join(result['notes']))

class BlockedOnTests(unittest.TestCase):
    """`blockedOn` names every reason done is false, in BLOCKED_ON order; `humanItems` counts the person's items."""

    def recorded(self, **changes):
        result = {'stage': 'recorded', 'status': 'open', 'check': {'status': 'complete'},
                  'scopeGate': {'status': 'passed'}, 'left': []}
        result.update(changes)
        return result

    def test_each_reason_of_the_second_call(self):
        cases = (
            ('implementation_check', self.recorded(check={'status': 'incomplete'}), {}),
            ('scope_gate', self.recorded(scopeGate={'status': 'failed'}), {}),
            ('ai_work', self.recorded(left=[{'owner': 'ai'}]), {}),
            ('review_errors', self.recorded(), {'review_errors': True}),
            ('test_run', self.recorded(), {'ran_ok': False}),
        )
        for reason, result, flags in cases:
            with self.subTest(reason=reason):
                flags = {'ran_ok': True, **flags}
                self.assertEqual(blocked_on(result, 1, **flags)['blockedOn'], [reason])
        fix = {'stage': 'recorded', 'status': 'open', 'scopeGate': {'status': 'passed'}, 'left': []}
        self.assertEqual(blocked_on(fix, 1, ran_ok=True)['blockedOn'], [])  # fix has no implementation check

    def test_all_reasons_keep_their_order_and_done_has_none(self):
        everything = self.recorded(check={'status': 'incomplete'}, scopeGate={'status': 'failed'},
                                   left=[{'owner': 'ai'}, {'owner': 'human'}, {'owner': 'human'}],
                                   waitingOnPerson=[{'decideArgv': ['inspan', 'approve']}])
        found = blocked_on(everything, CHANGE_APPROVAL, ran_ok=False, review_errors=True)
        # A waiting Edge decision is optional, never a reason; ai_decision and approval exclude each other.
        self.assertEqual(found, {'blockedOn': [r for r in BLOCKED_ON if r != 'ai_decision'], 'humanItems': 2})
        decidable = blocked_on({**everything, 'decideArgv': ['inspan', 'approve']}, CHANGE_APPROVAL, ran_ok=False,
                               review_errors=True)
        self.assertEqual(decidable['blockedOn'], [r for r in BLOCKED_ON if r != 'approval'])
        done = self.recorded(status='done', left=[{'owner': 'human'}])
        self.assertEqual(blocked_on(done, 0, ran_ok=True), {'blockedOn': [], 'humanItems': 1})

    def test_the_first_call(self):
        self.assertEqual(blocked_on({'stage': 'observed', 'status': 'observed'}, 0)['blockedOn'], ['test_run'])
        self.assertEqual(blocked_on({'stage': 'observe', 'status': 'needs_reason', 'left': [{'kind': 'x'}]}, 1),
                         {'blockedOn': ['ai_work', 'test_run'], 'humanItems': 0})
        waiting = {'stage': 'bind', 'status': 'approval_required'}  # the bind Proposal waits for a person (exit 4)
        self.assertEqual(blocked_on(waiting, CHANGE_APPROVAL)['blockedOn'], ['test_run', 'approval'])
        # Under AI decision mode a decidable request is the AI's (decideArgv): ai_decision, as change's blockedOn.
        decidable = {**waiting, 'decideArgv': ['inspan', 'approve']}
        self.assertEqual(blocked_on(decidable, CHANGE_APPROVAL)['blockedOn'], ['test_run', 'ai_decision'])
        # An Edge decision is optional: one waiting, even one the AI may decide, blocks nothing.
        edge = {'stage': 'observed', 'status': 'observed', 'waitingOnPerson': [{'decideArgv': ['inspan', 'finish']}]}
        self.assertEqual(blocked_on(edge, 0)['blockedOn'], ['test_run'])
        person = {'stage': 'observed', 'status': 'observed', 'waitingOnPerson': [{'next': ['inspan apply']}]}
        self.assertEqual(blocked_on(person, 0)['blockedOn'], ['test_run'])


class PendingProposalTests(unittest.TestCase):
    """finish and fix take the newest uncommitted Proposal file of the same draft again instead of a new number."""

    def test_the_newest_file_with_the_same_operations(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / '.inspan'
            design = Path(temp) / 'design'
            design.mkdir()
            ops = [{'opId': 'op_a', 'action': 'update_artifact'}]
            self.assertIsNone(_pending_proposal(project, 'finish-1-bind', {'operations': ops}))
            for n, operations in ((1, ops), (2, [{'opId': 'op_b'}]), (3, ops), (10, [{'opId': 'op_c'}])):
                (design / f'finish-1-bind-{n}.proposal.json').write_bytes(encode_json({'operations': operations}))
            (design / 'finish-1-bind-04.proposal.json').write_bytes(encode_json({'operations': ops}))
            self.assertEqual(_pending_proposal(project, 'finish-1-bind', {'operations': ops}).name,
                             'finish-1-bind-3.proposal.json')
            self.assertIsNone(_pending_proposal(project, 'finish-1-bind', {'operations': [{'opId': 'op_d'}]}))
            self.assertIsNone(_pending_proposal(project, 'finish-2-bind', {'operations': ops}))


class PrintedPlaceholderTests(unittest.TestCase):
    def test_an_ai_decision_refuses_a_printed_placeholder_as_its_reason_or_evidence(self):
        from inspan.core.ai_decisions import decision_text, evidence_items
        for bad in ('<why>', ' <what you compared> '):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                decision_text(bad, '--reason')
        with self.assertRaises(ValueError):
            evidence_items([('<what you checked>', 'the diff')])
        with self.assertRaises(ValueError):
            evidence_items([('HEAD', '<what it showed>')])
        self.assertEqual(decision_text('kept <b> tags', '--reason'), 'kept <b> tags')  # not one whole placeholder
        self.assertEqual(evidence_items([('a.py', 'uses <T>')]), [{'reference': 'a.py', 'description': 'uses <T>'}])

    def test_a_partial_body_diff_asks_for_the_whole_test(self):
        from inspan.cli.finish import diff_partial, rename_lines
        whole = {'path': 't.py', 'from': 'a', 'to': 'b', 'why': 'same_position', 'similarity': 0.9,
                 'bodyDiff': ['x [-1-] {+2+} y']}
        self.assertFalse(diff_partial(whole))
        for diff in ([], ['x [-1-] {+2+} y', '… 3 more changes'], ['x' * 239 + '…']):
            with self.subTest(diff=diff):
                item = {**whole, 'bodyDiff': diff}
                self.assertTrue(diff_partial(item))
                self.assertEqual(rename_lines({'unitRenames': [item]})[-1],
                                 '  body: partial: compare the whole test (git diff t.py)')
        self.assertNotIn('partial', '\n'.join(rename_lines({'unitRenames': [whole]})))


class AiDecideStepsTests(unittest.TestCase):
    """A bind Proposal that stopped for approval (exit 4): under AI decision mode with `aiDecidable` the AI's
    approve --ai and apply lines; otherwise the person's note and `next` alone."""

    def test_the_ai_lines_come_only_with_ai_decidable(self):
        prepared = str(Path('/app/design/finish-1-bind-1.prepared.json').resolve())
        approval = str(Path('/app/design/finish-1-bind-1.approval.json').resolve())
        change = {'aiDecidable': True, 'files': {'prepared': prepared}}
        steps = ai_decide_steps(change, '/app/.inspan')
        self.assertEqual(steps['decideArgv'][:5], ['inspan', 'approve', prepared,
                                                   '--ai', 'ai:<name>'])
        self.assertEqual(steps['decideArgv'][-2:], ['--out', approval])
        self.assertEqual(steps['applyArgv'], ['inspan', 'apply', prepared,
                                              '--approval', approval,
                                              '--project', '/app/.inspan'])
        self.assertEqual(ai_decide_steps({**change, 'aiDecidable': False}), {})
        self.assertEqual(ai_decide_steps({'files': change['files']}), {})
        self.assertTrue(approval_note(True, 'nothing was observed').startswith('an AI decision may approve it'))
        self.assertTrue(approval_note(False, 'nothing was observed').startswith('a person must approve'))
        lines = next_lines({**steps, 'next': ['inspan apply x --approve --approval y']})
        self.assertEqual(lines[:2], ['decide (AI decision mode), then run this command again (it applies the '
                                     'decided request):', '  ' + shlex.join(steps['decideArgv'])])
        self.assertEqual(lines[-2:], ['if the evidence does not settle it, hand the person:',
                                      '  inspan apply x --approve --approval y'])
        self.assertEqual(next_lines({'next': ['inspan x']}), ['next:', '  inspan x'])


class ParseCountsTests(unittest.TestCase):
    def test_runner_summaries(self):
        for text, expected in [
            ('ℹ tests 5\nℹ pass 4\nℹ fail 1\nℹ skipped 0\nℹ todo 0\n', (4, 1, 0)),
            ('# tests 3\n# pass 3\n# fail 0\n# skipped 1\n', (3, 0, 1)),
            ('==== 2 failed, 10 passed, 1 skipped, 1 error in 0.5s ====\n', (10, 3, 1)),
            ('==== 4 passed, 1 xfailed in 0.1s ====\n', (4, 0, 1)),
            ('Ran 6 tests in 0.01s\n\nFAILED (failures=1, errors=1, skipped=1)\n', (3, 2, 1)),
            ('Ran 2 tests in 0.01s\n\nOK\n', (2, 0, 0)),
        ]:
            with self.subTest(text=text):
                counts = parse_counts(text)
                self.assertEqual((counts['passed'], counts['failed'], counts['skipped']), expected)

    def test_no_summary_is_no_guess(self):
        self.assertIsNone(parse_counts('built in 2s\nall good\n'))
        # subTest failures are counted apart from the tests Ran counts
        self.assertIsNone(parse_counts('Ran 2 tests in 0.1s\n\nFAILED (failures=3)\n'))

    def test_the_summaries_of_one_output_are_summed(self):
        self.assertEqual(parse_counts('ℹ pass 3\nℹ fail 0\n\n==== 1 failed, 2 passed in 0.1s ====\n'),
                         {'passed': 5, 'failed': 1, 'skipped': 0})
        self.assertEqual(parse_counts('Ran 2 tests in 0.1s\n\nFAILED (unexpected successes=1)\n'),
                         {'passed': 1, 'failed': 1, 'skipped': 0})
        # two node:test runs, one after the other
        self.assertEqual(parse_counts('# pass 2\n# fail 0\n# pass 1\n# fail 1\n'),
                         {'passed': 3, 'failed': 1, 'skipped': 0})
        # one summary that cannot be read makes the whole output unread: no partial count
        self.assertIsNone(parse_counts('      Tests  6 passed (6)\nℹ pass 4\n'))

    def test_vitest_and_jest_summaries(self):
        for text, expected in [
            (' Test Files  2 passed (2)\n      Tests  6 passed (6)\n', (6, 0, 0)),
            ('      Tests  1 failed | 5 passed | 2 skipped | 1 todo (9)\n', (5, 1, 3)),
            ('Tests:       1 failed, 1 skipped, 4 passed, 6 total\n', (4, 1, 1)),
            ('Tests:       3 passed, 3 total\r\n', (3, 0, 0)),
        ]:
            with self.subTest(text=text):
                counts = parse_counts(text)
                self.assertEqual((counts['passed'], counts['failed'], counts['skipped']), expected)
        # a total that does not add up, or a count Core does not know, is no guess
        self.assertIsNone(parse_counts('      Tests  5 passed (6)\n'))
        self.assertIsNone(parse_counts('      Tests  5 passed | 1 flaky (6)\n'))
        # the `Test Files` line counts files, not tests
        self.assertIsNone(parse_counts(' Test Files  1 passed (1)\n'))

    def test_runner_output_fixtures(self):
        """Real runner output: vitest with and without ANSI colors, Jest, and one command running web vitest and
        mobile node:test (both summaries count)."""
        folder = Path(__file__).resolve().parent / 'fixtures' / 'test-output'
        for name, expected in [('vitest-pass.txt', (6, 0, 0)), ('vitest-fail-color.txt', (5, 1, 1)),
                               ('jest-fail.txt', (4, 1, 1)), ('vitest-plus-node.txt', (10, 0, 0))]:
            with self.subTest(name=name):
                counts = parse_counts((folder / name).read_text(encoding='utf-8'))
                self.assertEqual((counts['passed'], counts['failed'], counts['skipped']), expected)


if __name__ == '__main__':
    unittest.main()


class FewerRoundTripsTests(PresetJourney):
    """The answers an agent used to fetch in extra calls: the schema of one type, a valid Proposal to start from,
    an Edge's end keys, and `change` after the agent ran compile/prepare --out itself."""

    def setUp(self):
        super().setUp()
        self.execute('init', '--preset', 'lite')

    def test_content_schemas_of_one_type(self):
        found = json.loads(self.execute('content-schemas', '--type', 'business_rule').stdout)
        self.assertEqual({b['type'] for b in found['bindings']}, {'business_rule'})
        self.assertEqual({s['schemaId'] for s in found['schemas']}, {b['schemaId'] for b in found['bindings']})
        self.assertNotIn('catalog', found)
        none = json.loads(self.execute('content-schemas', '--type', 'no_such_type').stdout)
        self.assertEqual((none['bindings'], none['schemas']), ([], []))
        self.assertIn('not schema-checked', none['note'])
        self.execute('content-schemas', '--type', 'screen', '--node', 'n_whatever', code=2)

    def test_the_proposal_example_is_valid_and_bad_names_get_a_hint(self):
        import jsonschema
        from inspan.core.query import bundled_schema
        example = json.loads(self.execute('schema', 'proposal', '--example').stdout)
        jsonschema.Draft202012Validator(bundled_schema('proposal')).validate(example['proposal'])
        # The notes name the reads that answer the rest: one type's fields, the update_node of a field, the limit
        # the summary warning checks, and a Node's ID by key (never a whole-model list).
        from inspan.core.validate_proposal import SUMMARY_MAX_CHARS
        notes = ' '.join(example['notes'])
        for said in ('inspan types --content TYPE... once, naming each type you create', '--as-update',
                     f'a Node summary holds at most {SUMMARY_MAX_CHARS} characters', 'inspan get KEY ... --brief'):
            with self.subTest(note=said):
                self.assertIn(said, notes)
        self.assertNotIn('inspan list', notes)
        questions = json.loads(self.execute('schema', 'proposal', '--def', 'questions').stdout)
        self.assertEqual((questions['$comment'], questions['items']['required']),
                         ('top-level field questions of a proposal (required)', ['id', 'text', 'blocking']))
        jsonschema.Draft202012Validator.check_schema(questions)
        # A field with $defs of its own: they move to the top level, so its $refs resolve in what is printed.
        restructuring = json.loads(self.execute('schema', 'proposal', '--def', 'restructuring').stdout)
        self.assertNotIn('#/properties/', json.dumps(restructuring))
        jsonschema.Draft202012Validator.check_schema(restructuring)
        error = json.loads(self.execute('schema', 'proposal', '--def', 'create_edge', code=2).stderr)['error']
        self.assertIn('an Edge is created with linkNodes', error['message'])
        error = json.loads(self.execute('schema', 'edge', '--def', 'link', code=2).stderr)['error']
        self.assertNotIn('linkNodes', error['message'])  # that hint names a Proposal entry
        self.execute('schema', 'node', '--example', code=2)

    def test_edges_name_their_ends_by_key(self):
        def change(proposal_id, *operations):
            self.execute('change', self.save(proposal_id + '.json', {
                'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id,
                'status': 'ready', 'summary': 'Synthetic', 'questions': [], 'operations': list(operations)}))
        change('prop_finish_store', self.node('store', 'L4', 'data_model', 'Task storage'))
        keys = {n['title']: n for n in json.loads(self.execute('list', '--summary').stdout)}
        change('prop_finish_link', self.node('feature', 'L6', 'feature_specification', 'Export tasks'),
               self.link('tmp:feature', keys['Task storage']['id'], basis='inferred'))
        [edge] = json.loads(self.execute('edges', '--details').stdout)
        keys = {n['id']: n['key'] for n in json.loads(self.execute('list', '--summary').stdout)}
        self.assertEqual((edge['fromKey'], edge['toKey']), (keys[edge['from']], keys[edge['to']]))

    def test_change_writes_again_what_compile_and_prepare_wrote_for_the_same_proposal(self):
        design = self.directory / 'design'
        design.mkdir(exist_ok=True)
        proposal = design / 'rule.proposal.json'
        proposal.write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_finish_rule',
            'status': 'ready', 'summary': 'Synthetic', 'questions': [],
            'operations': [self.node('store', 'L4', 'data_model', 'Task storage')]}))
        self.execute('compile', proposal, '--out', design / 'rule.plan.json')
        self.execute('prepare', design / 'rule.plan.json', '--out', design / 'rule.prepared.json')
        # A decision next to them keeps them: never written over.
        (design / 'rule.approval.json').write_text('{}')
        error = json.loads(self.execute('change', proposal, code=2).stderr)['error']
        self.assertEqual(error['code'], 'OUTPUT_WRITE_FAILED')
        (design / 'rule.approval.json').unlink()
        result = json.loads(self.execute('change', proposal, '--format', 'json').stdout)
        self.assertEqual(result['status'], 'applied')
        self.assertIn('written again', ' '.join(result['notes']))
        # A plan that is not compile's (a field of another shape) is refused as any other file there.
        other = json.loads(proposal.read_bytes())
        other['proposalId'] = 'prop_finish_rule_other'  # the same content under its own ID: not applied yet
        (design / 'other.proposal.json').write_bytes(encode_json(other))
        (design / 'other.plan.json').write_text('{"compileInfo": "x"}')
        self.assertEqual(json.loads(self.execute('change', design / 'other.proposal.json', code=2).stderr)
                         ['error']['code'], 'OUTPUT_WRITE_FAILED')
        # Applied: a rerun applies nothing again and writes nothing (already_applied, exit 0).
        again = json.loads(self.execute('change', proposal, '--format', 'json').stdout)
        self.assertEqual((again['status'], again['changeSetId']), ('already_applied', result['changeSetId']))


    def test_a_bound_node_gets_its_schema_and_an_unbound_one_the_catalog(self):
        def change(proposal_id, *operations):
            self.execute('change', self.save(proposal_id + '.json', {
                'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id,
                'status': 'ready', 'summary': 'Synthetic', 'questions': [], 'operations': list(operations)}))
        change('prop_finish_nodes', self.node('store', 'L4', 'data_model', 'Task storage'),
               self.node('screen', 'L3', 'screen', 'Task list'))
        keys = {n['title']: n['key'] for n in json.loads(self.execute('list', '--summary').stdout)}
        bound = json.loads(self.execute('content-schemas', '--node', keys['Task storage']).stdout)
        self.assertEqual(bound['schema']['schemaId'], 'core.description')
        self.assertNotIn('catalog', bound)
        self.assertNotIn('policy', bound)
        self.assertIn('catalog', json.loads(self.execute('content-schemas', '--node', keys['Task list']).stdout))


class FinishLoopTests(FinishFixture):
    """What made the first call ask again and again: a suggested binding --bind could not confirm, an undecided
    suggested Edge left for after the tests, a rolled-back ChangeSet."""

    def submit(self, name, *operations):
        return json.loads(self.execute('change', self.save(name + '.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + name, 'status': 'ready',
            'summary': 'Synthetic', 'questions': [], 'operations': list(operations)}), '--format', 'json').stdout)

    def test_bind_confirms_a_suggested_binding(self):
        self.submit('loop_register', {
            'opId': 'op_file', 'action': 'create_artifact', 'tempId': 'tmp:file', 'basis': 'inferred',
            'reason': 'Synthetic suggestion', 'artifact': {'path': 'app.py', 'bindings': [
                {'nodeId': self.node_id, 'relation': 'implements', 'status': 'suggested', 'reason': 'Looks like it'}]}})
        result = self.finish('--bind', f'app.py={self.key}', '--bind', f'test_app.py={self.key}')
        self.assertEqual(result['status'], 'observed', result)
        [artifact] = [a for a in json.loads(self.execute('artifacts').stdout) if a['path'] == 'app.py']
        self.assertEqual([b['status'] for b in artifact['bindings']], ['confirmed'])

    def test_an_undecided_suggested_edge_is_deferred_and_stops_nothing(self):
        self.submit('loop_other', self.node('other', 'L3', 'screen', 'Other screen'))
        [other] = json.loads(self.execute('search', 'Other screen').stdout)
        self.submit('loop_edge', self.link(self.node_id, other['id'], basis='inferred'))
        [edge] = json.loads(self.execute('edges', self.node_id).stdout)
        result = self.finish('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                             '--bind', f'test_app.py={self.key}')
        self.assertEqual(result['status'], 'observed')
        self.assertEqual([(item['edgeId'], item['createdHere']) for item in result['deferredEdges']['edges']],
                         [(edge['id'], False)])
        self.assertNotIn('--confirm-edge', result['next'][0])
        self.assertTrue(result['deferredEdges']['optional'])
        # finish and open-items say the same thing: optional, not part of finishing a change, nothing waits on it.
        text = self.execute('finish', self.change_id, '--file', 'app.py', '--file', 'test_app.py').stdout
        # Loop-12 round 6: every finish call repeated 9-11 Edge lines. The text counts them in one line and lists only
        # the Edges this ChangeSet created, and those to ask the person about (askWhenUnclear); the JSON keeps them all.
        self.assertIn('suggested Edges near this change: 1 (0 created by this ChangeSet), optional, nothing waits '
                      'on them: inspan open-items --category edges (or the GUI Review tab)\n', text)
        self.assertTrue(result['deferredEdges']['edges'][0]['askWhenUnclear'])
        self.assertIn(f"  - {edge['id']} depends_on", text)
        self.assertIn('(ask the person when unclear)\n', text)
        self.assertNotIn(f"--confirm-edge {edge['id']}", text)  # one line says how, no line per Edge invites it
        quiet = finish_text({**result, 'deferredEdges': {**result['deferredEdges'], 'edges': [
            {**result['deferredEdges']['edges'][0], 'askWhenUnclear': False}]}})
        self.assertNotIn(f"- {edge['id']} ", quiet)
        created = finish_text({**result, 'deferredEdges': {**result['deferredEdges'], 'edges': [
            {**result['deferredEdges']['edges'][0], 'createdHere': True}]}})
        self.assertIn("(1 created by this ChangeSet), optional, nothing waits on them: inspan open-items --category "
                      "edges (or the GUI Review tab); to decide one, add --confirm-edge EDGE '<why>' (or --reject-edge) "
                      f"to a finish call\n  - {edge['id']} ", created)
        self.assertNotIn("the AI's to decide", text)
        listed = self.execute('open-items', '--category', 'edges').stdout
        self.assertIn(EDGES_OPTIONAL[1:], listed)
        self.assertIn('(the AI decides', listed)

    def test_a_rolled_back_change_has_nothing_to_finish(self):
        rolled = self.directory / 'design' / 'rolled.prepared.json'
        request = json.loads(self.execute('rollback', self.change_id, '--reason', 'Synthetic rollback',
                                          '--out', rolled).stdout)
        if request['approvalRequirement']['required']:
            approval = self.save('rolled-approval.json', {
                'status': 'approved', 'requestHash': request['requestHash'],
                'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-11-12T12:00:00Z'})
            self.execute('apply', rolled, '--approval', approval)
        else:
            self.execute('apply', rolled)
        error = self.finish(code=2)['error']
        self.assertIn('was rolled back', error['message'])


class CommittedOutsideTests(FinishFixture):
    """A file a commit changed after its last check, while the session's own edits stay uncommitted: recording it
    as it is would vouch for that commit against the design, so the first call asks for --reason."""

    def git(self, *args, later=0):
        import subprocess
        import time
        env = dict(os.environ)
        if later:  # a commit some seconds after the checks just recorded (commit times are whole seconds)
            stamp = f'{int(time.time()) + later} +0000'
            env.update(GIT_COMMITTER_DATE=stamp, GIT_AUTHOR_DATE=stamp)
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'core.autocrlf=false',
                        *args], cwd=self.directory, check=True, capture_output=True, env=env)

    def checked_and_committed(self):
        self.prepared()
        self.assertEqual(self.record()['status'], 'done')
        self.git('init', '-q')
        self.git('add', '-A')
        self.git('commit', '-qm', 'checked')

    def test_a_done_finish_reports_the_rule_check_of_the_changed_files(self):
        # Loop-12 round 6: every handoff ran `rules --check --changed` (about 1 KB) after a done finish. The done
        # result carries it in one line; it reports and decides nothing.
        self.prepared()
        second = self.record()
        self.assertEqual(second['status'], 'done')
        self.assertEqual(second['ruleCheck']['status'], 'not_checked')  # outside Git: --changed has no base
        self.assertIn('rules --check --changed: not checked (', finish_text(second))
        self.git('init', '-q')
        self.git('add', '-A')
        self.git('commit', '-qm', 'checked')
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        self.prepared()
        again = self.record()
        self.assertEqual(again['ruleCheck'], {'status': 'no_checks',
                                              'line': 'rules --check --changed: no rule declares checks'})
        self.assertIn('\nrules --check --changed: no rule declares checks\n', finish_text(again))
        self.assertNotIn('ruleCheck', self.prepared())  # only a done result

    def test_a_file_committed_after_its_check_needs_a_reason(self):
        self.checked_and_committed()
        # Nothing changed since the check: no question.
        self.assertEqual(self.finish('--bind', f'test_app.py={self.key}')['status'], 'observed')
        (self.directory / 'app.py').write_bytes(APP.replace(b'a + b', b'b + a'))
        self.git('commit', '-qam', 'tidy', later=5)
        before = sorted(p.name for p in (self.directory / 'design').iterdir())
        result = self.finish(code=1)
        self.assertEqual(result['status'], 'needs_reason')
        [item] = result['left']
        self.assertEqual((item['kind'], item['path']), ('committed_outside', 'app.py'))
        self.assertIn(self.key, item['line'])
        self.assertIn('--reason', result['next'][0])
        self.assertEqual(sorted(p.name for p in (self.directory / 'design').iterdir()), before)
        found = self.finish('--reason', 'Read the tidy commit: b + a is the same sum as the design says')
        self.assertEqual(found['status'], 'observed')
        # An uncommitted edit of the session itself is not a commit from outside.
        (self.directory / 'app.py').write_bytes(APP)
        self.assertEqual(self.finish()['status'], 'observed')

    def test_a_first_call_ai_decision_with_bind_never_acknowledges_an_outside_commit(self):
        """Under AI decision mode the --ai of a call with --bind is the bind decision, even when every binding
        already holds and no bind Proposal results: a file a commit made outside the session changed stops
        (needs_reason, COMMITTED_OUTSIDE) with the restore note, and its own --ai line without --bind acknowledges
        it."""
        self.checked_and_committed()
        turn_ai_decides(self.store, 'on')
        (self.directory / 'app.py').write_bytes(APP.replace(b'a + b', b'b + a'))
        self.git('commit', '-qam', 'teammate tidy', later=5)
        result = self.finish('--bind', f'test_app.py={self.key}', '--ai', 'claude', '--reason', 'Bind of my test file',
                             '--evidence', 'test_app.py', 'bound to the screen', code=1)
        self.assertEqual((result['status'], result['bind']), ('needs_reason', None), result)
        self.assertEqual([item['kind'] for item in result['left']], ['committed_outside'])
        self.assertTrue(any('decides the bind only' in n for n in result['notes']), result['notes'])
        [line] = result['next']
        self.assertNotIn('--bind', line)
        self.assertIn('--ai', line)
        self.assertEqual(json.loads(self.execute('decisions').stdout)['items'], [])
        found = self.finish('--ai', 'claude', '--reason', 'Read the tidy commit: b + a is the same sum',
                            '--evidence', 'HEAD', 'same sum as the design')
        self.assertEqual(found['status'], 'observed', found)
        [item] = json.loads(self.execute('decisions').stdout)['items']
        self.assertEqual((item['kind'], item['reason']), ('observation', 'Read the tidy commit: b + a is the same sum'))

    def test_a_first_call_ai_decision_acknowledges_only_files_a_stop_showed(self):
        """Without --bind the --ai of a finish call acknowledges files, but only those an earlier output listed: the
        printed first call (change's next) with its --ai never acknowledges an outside commit nobody showed. The
        stop lists it, and the same call then acknowledges it; a later outside commit stops again."""
        self.checked_and_committed()
        turn_ai_decides(self.store, 'on')
        (self.directory / 'app.py').write_bytes(APP.replace(b'a + b', b'b + a'))
        self.git('commit', '-qam', 'teammate tidy', later=5)
        words = ('--ai', 'claude', '--reason', 'Read the tidy commit: b + a is the same sum', '--evidence', 'HEAD',
                 'same sum as the design')
        blind = self.finish(*words, code=1)
        self.assertEqual(blind['status'], 'needs_reason', blind)
        self.assertEqual([item['kind'] for item in blind['left']], ['committed_outside'])
        self.assertTrue(any(n.startswith('no stop showed these files yet') for n in blind['notes']), blind['notes'])
        self.assertEqual(json.loads(self.execute('decisions').stdout)['items'], [])
        shown = json.loads((self.directory / 'design' / f'shown-finish-{self.change_id[4:12]}.json').read_text())
        self.assertEqual(shown['kind'], 'shown_files')
        found = self.finish(*words)
        self.assertEqual(found['status'], 'observed', found)
        [item] = json.loads(self.execute('decisions').stdout)['items']
        self.assertEqual(item['kind'], 'observation')
        (self.directory / 'app.py').write_bytes(APP.replace(b'a + b', b'(b + a)'))
        self.git('commit', '-qam', 'second teammate tidy', later=10)
        again = self.finish(*words, code=1)  # a commit no output showed yet
        self.assertEqual(again['status'], 'needs_reason', again)

    def test_the_sessions_own_uncommitted_edits_are_never_asked_about(self):
        self.checked_and_committed()
        for n in range(2):  # observed uncommitted, edited again, observed again: no commit in between
            (self.directory / 'app.py').write_bytes(APP + f'# edit {n}\n'.encode())
            self.assertEqual(self.finish()['status'], 'observed')

    def test_a_commit_of_the_checked_bytes_is_not_asked_about(self):
        self.checked_and_committed()
        (self.directory / 'app.py').write_bytes(APP + b'# reviewed\n')
        self.assertEqual(self.finish()['status'], 'observed')
        self.git('commit', '-qam', 'the person commits the checked work', later=5)
        self.assertEqual(self.finish()['status'], 'observed')

    def test_a_commit_of_the_checked_bytes_is_left_out_of_a_later_outside_commit(self):
        """A harness commits each session's checked work; a teammate's commit after it is the only outside one."""
        self.checked_and_committed()
        (self.directory / 'app.py').write_bytes(APP + b'# reviewed\n')
        self.assertEqual(self.finish()['status'], 'observed')
        self.git('commit', '-qam', 'session work as checked', later=5)
        own = self.git_head()
        (self.directory / 'app.py').write_bytes(APP.replace(b'a + b', b'b + a'))
        self.git('commit', '-qam', 'teammate tidy', later=10)
        teammate = self.git_head()
        result = self.finish(code=1)
        self.assertEqual(result['status'], 'needs_reason')
        [item] = result['left']
        self.assertIn(teammate, item['line'])
        self.assertNotIn(own, item['line'])

    def git_head(self):
        import subprocess
        return subprocess.run(['git', 'rev-parse', '--short=7', 'HEAD'], cwd=self.directory, check=True,
                              capture_output=True, text=True).stdout.strip()

    def test_a_file_whose_checkout_converts_line_endings_is_not_judged(self):
        (self.directory / '.gitattributes').write_text('*.py text eol=crlf\n')
        self.checked_and_committed()
        # The checked work as a checkout writes it (CRLF), committed by the person (LF in the blob).
        (self.directory / 'app.py').write_bytes((APP + b'# reviewed\n').replace(b'\n', b'\r\n'))
        self.assertEqual(self.finish()['status'], 'observed')
        self.git('commit', '-qam', 'the person commits the checked work', later=5)
        self.assertEqual(self.finish()['status'], 'observed')


class TestUnitRenameTests(FinishFixture):
    """A test renamed in its file with the same body: the first call writes the unit rename into the bind Proposal
    before it observes, so once it is applied the next call finds every unit and no observation is stale. The rename
    is a unit change on the Proposal's approval path (Core cannot see the same body from the JSON): under AI decision
    mode the AI decides it with decideArgv. A test whose body also changed is renamed the same way when it keeps its
    place or is the one similar body; several possible new tests keep the test_unit_missing error."""

    git = CommittedOutsideTests.git
    checked_and_committed = CommittedOutsideTests.checked_and_committed

    def unit_names(self):
        [artifact] = [a for a in json.loads(self.execute('artifacts', '--path', 'test_app.py', '--details').stdout)]
        return [unit['name'] for unit in artifact['units'] if unit['kind'] == 'test']

    def test_a_renamed_test_is_synced_before_the_observation(self):
        self.checked_and_committed()
        self.assertEqual(self.unit_names(), ['test_add'])
        (self.directory / 'test_app.py').write_bytes(TEST.replace(b'test_add', b'test_add_sums_two_numbers'))
        turn_ai_decides(self.store, 'on')
        first = self.finish(code=CHANGE_APPROVAL)
        self.assertEqual((first['stage'], first['status']), ('bind', 'approval_required'), first)
        self.assertEqual([(item['path'], item['from'], item['to']) for item in first['unitRenames']],
                         [('test_app.py', 'test_add', 'test_add_sums_two_numbers')])
        self.assertIn('artifact_change', first['change']['approvalRequirement']['balancedReviewReasons'])
        self.assertEqual(self.unit_names(), ['test_add'])  # nothing applied before the decision
        # decideArgv is this finish call with the AI decision: it decides, applies and observes in one call.
        self.assertTrue(first['decideSameCall'])
        self.assertEqual(first['decideArgv'][:3], ['inspan', 'finish', self.change_id])
        argv = list(first['decideArgv'][1:])
        argv[argv.index('ai:<name>')] = 'claude'
        argv[argv.index('--reason'):] = ['--reason', 'Same test body under a new name',
                                         '--evidence', 'test_app.py', 'renamed, same body', '--format', 'json']
        again = json.loads(self.execute(*argv).stdout)
        self.assertEqual((again['status'], again['bind']['status']), ('observed', 'applied'), again)
        self.assertEqual(again['bind']['aiDecision'], {'decisionId': f"{again['bind']['changeSetId']}#approval"})
        self.assertEqual(self.unit_names(), ['test_add_sums_two_numbers'])
        text = self.execute('finish', self.change_id).stdout
        self.assertNotIn('unit renamed', text)  # synced: the next first call has nothing to rename
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        second = self.record()
        self.assertEqual((second['status'], second['check']['status']), ('done', 'complete'), second)

    def test_a_renamed_test_whose_body_changed_is_paired_by_its_place(self):
        """The round-3 shape: the test is renamed and its assertion changes in the same edit. It keeps its place, so
        the first call writes the rename into the bind Proposal (why same_position, with the similarity), the AI
        decision line asks the reason to say the body changed, and once decided nothing is stale."""
        self.checked_and_committed()
        (self.directory / 'test_app.py').write_bytes(
            TEST.replace(b'test_add', b'test_adds').replace(b'add(1, 2), 3', b'add(2, 2), 4'))
        turn_ai_decides(self.store, 'on')
        first = self.finish(code=CHANGE_APPROVAL)
        self.assertEqual((first['stage'], first['status']), ('bind', 'approval_required'), first)
        [renamed] = first['unitRenames']
        self.assertEqual((renamed['from'], renamed['to'], renamed['why']), ('test_add', 'test_adds', 'same_position'))
        self.assertLess(renamed['similarity'], 1)
        # Loop-12 round 6: each such stop was followed by a `git diff` turn. The stop shows how the body changed.
        self.assertEqual(renamed['bodyDiff'], ['(self): [-self.assertEqual(add(1,-] {+self.assertEqual(add(2,+} 2), [-3)-] {+4)+}'])
        self.assertIn('\n  body: (self): [-self.assertEqual(add(1,-] {+self.assertEqual(add(2,+} 2), [-3)-] {+4)+}\n', finish_text(first))
        self.assertIn(RENAME_DECIDE_WHY, first['decideArgv'])
        note, = [n for n in first['notes'] if 'body changed too' in n]
        self.assertIn('test_app.py: test_add -> test_adds (same position, body changed, similarity', note)
        proposal = json.loads((self.directory / first['bind']['proposal']).read_text())
        self.assertIn('body changed', proposal['summary'])
        self.assertIn('test_add -> test_adds (same position, body changed', proposal['operations'][-1]['reason'])
        argv = list(first['decideArgv'][1:])
        argv[argv.index('ai:<name>')] = 'claude'
        argv[argv.index('--reason'):] = [
            '--reason', 'Renamed, and the body changed: it checks another sum of the same add',
            '--evidence', 'test_app.py', 'one assertion changed', '--format', 'json']
        again = json.loads(self.execute(*argv).stdout)
        self.assertEqual((again['status'], again['bind']['status']), ('observed', 'applied'), again)
        self.assertEqual(self.unit_names(), ['test_adds'])
        # The decision record says what it approved: Core adds the renamed test whose body changed to its evidence.
        record = json.loads((self.store / 'changes' / f"{again['bind']['changeSetId']}.json").read_text())
        self.assertEqual(record['approval']['evidence'][0], {'reference': 'test_app.py',
                                                             'description': 'one assertion changed'})
        self.assertEqual(record['approval']['evidence'][1]['reference'], RENAME_EVIDENCE)
        self.assertIn('test_add -> test_adds (same position, body changed', record['approval']['evidence'][1]['description'])
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        second = self.record()
        self.assertEqual((second['status'], second['check']['status']), ('done', 'complete'), second)
        self.assertNotIn('STALE_OBSERVATION', json.dumps(second))

    def test_one_first_call_with_the_ai_decision_decides_applies_and_observes(self):
        """Under AI decision mode --ai, --reason and --evidence on the first call decide the bind Proposal that needs
        approval (a renamed test, same body), apply it and observe: no exit 4, no approve, no second first call. A
        --ran call before any first call names that exact first call."""
        self.checked_and_committed()
        (self.directory / 'test_app.py').write_bytes(TEST.replace(b'test_add', b'test_adds'))
        turn_ai_decides(self.store, 'on')
        (self.directory / 'design' / f'finish-{self.change_id[4:12]}.json').unlink()  # as for a change never finished
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        early = json.loads(self.execute('finish', self.change_id, '--ran', '0', '--output', 'design/test.out',
                                        '--', 'python', '-m', 'unittest', code=2).stderr)['error']
        self.assertEqual(early['code'], 'INVALID_INPUT')
        self.assertIn('then your tests again, then this --ran call', early['message'])
        self.assertEqual(early['nextArgv'], [['inspan', 'finish', self.change_id]])
        one = self.finish('--ai', 'claude', '--reason', 'Renamed; the same add test',
                          '--evidence', 'test_app.py', 'same body')
        self.assertEqual((one['stage'], one['status'], one['bind']['status']), ('observed', 'observed', 'applied'), one)
        self.assertIn('aiDecision', one['bind'])
        self.assertNotIn('decideArgv', one)
        self.assertEqual(self.unit_names(), ['test_adds'])
        feed = json.loads(self.execute('decisions').stdout)
        self.assertIn(one['bind']['aiDecision']['decisionId'], [item['decisionId'] for item in feed['items']])
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        second = self.record()
        self.assertEqual((second['status'], second['check']['status']), ('done', 'complete'), second)
        # Loop-12 round 6: handoffs ran `inspan decisions | tail` after a done finish. The result carries the line the
        # person acknowledges from (the AI never runs decisions ack).
        self.assertEqual(second['decisionsReport'], feed['reportLine'])
        self.assertIn(f"\nReport (one line, as is): {feed['reportLine']}\n", finish_text(second))

    def test_a_first_call_ai_decision_never_decides_a_renamed_test_whose_body_changed_unseen(self):
        """The first call's --ai is written before the session sees unitRenames: a renamed test whose body changed
        stops (exit 4) with decideArgv (this call, the reason asking how the body changed) and records nothing; the
        call that follows that stop decides the request it showed."""
        self.checked_and_committed()
        (self.directory / 'test_app.py').write_bytes(
            TEST.replace(b'test_add', b'test_adds').replace(b'add(1, 2), 3', b'add(2, 2), 4'))
        turn_ai_decides(self.store, 'on')
        words = ['--ai', 'claude', '--reason', 'bind my files', '--evidence', 'test_app.py', 'bound']
        first = self.finish(*words, code=CHANGE_APPROVAL)
        self.assertEqual((first['stage'], first['status']), ('bind', 'approval_required'), first)
        self.assertTrue(first['decideSameCall'])
        self.assertIn(RENAME_DECIDE_WHY, first['decideArgv'])
        self.assertTrue(any(n.startswith('no decision was recorded: a renamed test body changed') for n in first['notes']))
        self.assertEqual(self.unit_names(), ['test_add'])
        self.assertEqual(json.loads(self.execute('decisions').stdout)['items'], [])
        again = self.finish('--ai', 'claude', '--reason', 'Renamed, and it checks another sum of the same add',
                            '--evidence', 'test_app.py', 'one assertion changed')
        self.assertEqual((again['status'], again['bind']['status']), ('observed', 'applied'), again)
        self.assertEqual(again['bind']['proposal'], first['bind']['proposal'])  # the request the stop showed
        self.assertEqual(self.unit_names(), ['test_adds'])

    def test_a_decision_after_a_stop_never_decides_a_request_that_changed_since(self):
        """decideArgv decides the request its stop showed: when the code changed after the stop, the same line
        drafts another request, records nothing and stops again with it (the first stays undecided)."""
        self.checked_and_committed()
        (self.directory / 'test_app.py').write_bytes(TEST.replace(b'test_add', b'test_adds'))
        turn_ai_decides(self.store, 'on')
        first = self.finish(code=CHANGE_APPROVAL)
        self.assertEqual(first['unitRenames'][0]['why'], 'same_body')
        (self.directory / 'test_app.py').write_bytes(
            TEST.replace(b'test_add', b'test_adds').replace(b'add(1, 2), 3', b'add(0, 0), 0'))
        argv = list(first['decideArgv'][1:])
        argv[argv.index('ai:<name>')] = 'claude'
        argv[argv.index('--reason'):] = ['--reason', 'Pure rename: same body', '--evidence', 'test_app.py',
                                         'same body', '--format', 'json']
        stopped = json.loads(self.execute(*argv, code=CHANGE_APPROVAL).stdout)
        self.assertEqual(stopped['status'], 'approval_required', stopped)
        self.assertNotEqual(stopped['bind']['proposal'], first['bind']['proposal'])
        self.assertNotIn('aiDecision', stopped['bind'])
        self.assertTrue(stopped['decideSameCall'])
        self.assertEqual(json.loads(self.execute('decisions').stdout)['items'], [])
        self.assertEqual(self.unit_names(), ['test_add'])

    def test_a_ran_call_after_a_bind_stop_names_the_first_call_with_its_binds(self):
        """The round-5 chain: the bind stopped (exit 4), the session ran its tests and --ran with no token. The error
        names the first call with the --bind words of the waiting bind Proposal and, while it is undecided under AI
        decision mode, the AI decision words: that one call decides, applies and observes."""
        self.checked_and_committed()
        (self.directory / 'test_app.py').write_bytes(TEST.replace(b'test_add', b'test_add_sums_two_numbers'))
        (self.directory / 'helper.py').write_bytes(b'def twice(a):\n    return a + a\n')
        turn_ai_decides(self.store, 'on')
        first = self.finish(code=CHANGE_APPROVAL)
        self.assertEqual(first['status'], 'approval_required')
        (self.directory / 'design' / f'finish-{self.change_id[4:12]}.json').unlink()  # as for a change never finished
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        error = json.loads(self.execute('finish', self.change_id, '--ran', '0', '--output', 'design/test.out',
                                        '--', 'python', '-m', 'unittest', code=2).stderr)['error']
        [argv] = error['nextArgv']
        self.assertEqual(argv[:3], ['inspan', 'finish', self.change_id])
        self.assertEqual(argv[3:5], ['--bind', f'helper.py=implements:{self.key}'])
        self.assertEqual(argv[-7:], ['--ai', 'ai:<name>', '--reason', '<why>', '--evidence', '<what you checked>',
                                     '<what it showed>'])
        argv = argv[1:]
        argv[argv.index('ai:<name>')] = 'claude'
        argv[argv.index('--reason'):] = ['--reason', 'Same test body under a new name', '--evidence', 'test_app.py',
                                         'renamed, same body', '--format', 'json']
        again = json.loads(self.execute(*argv).stdout)
        self.assertEqual((again['status'], again['bind']['status']), ('observed', 'applied'), again)
        self.assertEqual(again['bind']['proposal'], first['bind']['proposal'])  # the waiting Proposal, not a new one

    def test_two_possible_new_tests_keep_the_error_and_name_them(self):
        self.checked_and_committed()
        changed = TEST.replace(b'test_add', b'test_adds').replace(b'add(1, 2), 3', b'add(2, 2), 4')
        (self.directory / 'test_app.py').write_bytes(
            changed + changed.split(b'class T(unittest.TestCase):\n')[1].replace(b'test_adds', b'test_adds_too'))
        first = self.prepared()
        self.assertEqual(first['status'], 'observed')
        self.assertNotIn('unitRenames', first)
        second = self.record(code=1)
        missing, = [i for i in second['check']['items'] if i['kind'] == 'test_unit_missing']
        self.assertIn("one of: 'test_adds' (line 6), 'test_adds_too' (line 8)", missing['message'])
        self.assertNotIn('tests shrank', missing['message'])
        self.assertEqual(self.unit_names(), ['test_add'])
