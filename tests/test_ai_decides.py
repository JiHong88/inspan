"""AI decision mode (config approval.decider ai): a person turns it on at a terminal; then an AI decides what the
approval policy leaves to a person, every decision is recorded with its reason and evidence, and `inspan decisions`
and open-items `decisions` tell the person. Turning it off restores the person's decisions.

Every journey runs on a temporary loop-preset project (test_deferred_review.LoopJourney). The decider is set by a
person-approved update_config (`config ai-decides on`) run in process with the terminal prompts patched; approvals of
other requests are synthetic test-only records.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import argparse
import io
import json
from pathlib import Path
import shlex
import unittest
import unittest.mock

from test_deferred_review import LoopJourney
from inspan.cli import apply as cli_apply
from inspan.cli import loop_mode as cli_loop_mode
from inspan.core import approval as core_approval
from inspan.core.ai_decisions import decision_feed, project_decider, record_ack
from inspan.core.apply_engine import ApplyError, approval_for
from inspan.core.artifact_observation import get_artifact_status, record_artifact_observation
from inspan.core.model_store import decode_json, encode_json, read_snapshot
from inspan.core.query import ModelQuery
from inspan.gui import approve as gui_approve

AI = 'ai:loop'
WHY = ['--reason', 'The rule change matches the agreed threshold', '--evidence', 'docs/limits.md', 'states 500']
OPEN_CONFLICT = {'id': 'cf_limit', 'status': 'open', 'topic': 'row limit', 'path': '/content/description',
                 'readings': [{'text': 'At most 1000 rows', 'sources': ['docs/a.md'], 'inContent': True},
                              {'text': 'No limit', 'sources': ['docs/b.md']}]}


def turn_ai_decides(store, state):
    """`config ai-decides on|off` as the person at their terminal (prompts patched); other test modules use it too."""
    args = argparse.Namespace(setting='ai-decides', loop_mode=state, max_open=None, destructive=None)
    with unittest.mock.patch.object(cli_apply, 'interactive', return_value=True), \
            unittest.mock.patch.object(cli_apply, 'ask_approver', return_value='test-only-synthetic-human'), \
            unittest.mock.patch.object(cli_apply, 'confirm_interactively'), \
            unittest.mock.patch('sys.stderr', io.StringIO()):
        return cli_loop_mode.run_loop_mode(args, store)


class AiDecidesJourney(LoopJourney):
    def decides(self, state):
        """`config ai-decides on|off` as the person at their terminal (prompts patched)."""
        return turn_ai_decides(self.store, state)

    def proposal(self, *operations, **extra):
        self.proposals += 1
        (self.directory / 'design').mkdir(exist_ok=True)
        return self.save(f'design/a{self.proposals}.proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_ai_{self.proposals}',
            'status': 'ready', 'summary': f'Synthetic AI decision change {self.proposals}', 'questions': [],
            'operations': list(operations), **extra})

    def change_args(self, path, *args, code=0):
        return json.loads(self.execute('change', path, '--format', 'json', *args, code=code).stdout)

    def error(self, *args, code=2):
        return json.loads(self.execute(*args, code=code).stderr)['error']['code']

    def rule(self):
        """An L1 business rule (no approval needed to create it under the loop preset) and its loosening update."""
        rule = self.created(self.node('rule', 'L1', 'business_rule', 'Large orders',
                                      description='Orders above the threshold need a check',
                                      parameters=[{'name': 'threshold', 'value': 120}]))['tmp:rule']
        return rule, {'opId': 'op_loosen', 'action': 'update_node', 'nodeId': rule, 'expectedRevision': 1,
                      'basis': 'user_explicit', 'reason': 'Raise the threshold',
                      'changes': [{'op': 'replace', 'path': '/content/parameters/0/value', 'value': 500}]}

    def decider_change(self):
        """A prepared update_config that turns the decider to ai (not applied)."""
        revision = ModelQuery(self.store).config['revision']
        path = self.proposal({'opId': 'op_decider', 'action': 'update_config', 'basis': 'user_explicit',
                              'reason': 'Turn the AI decider on', 'expectedRevision': revision,
                              'changes': [{'op': 'add', 'path': '/approval/decider', 'value': 'ai'}]})
        return self.change_args(path, code=cli_apply.CHANGE_APPROVAL)

    def conflict_node(self):
        return self.created(self.node('limit', 'L6', 'feature_specification', 'Export tasks',
                                      description='At most 1000 rows', **{'x-conflicts': [OPEN_CONFLICT]}))['tmp:limit']

    def resolve(self, node_id, decided_by=AI):
        resolution = {'text': 'No limit', 'sources': ['docs/b.md'], 'reading': 1}
        if decided_by is not None:
            resolution['decidedBy'] = decided_by
        return {'opId': 'op_resolve', 'action': 'update_node', 'nodeId': node_id, 'expectedRevision': 1,
                'basis': 'user_explicit', 'reason': 'Settle the row limit',
                'changes': [{'op': 'replace', 'path': '/content/x-conflicts/0/status', 'value': 'resolved'},
                            {'op': 'add', 'path': '/content/x-conflicts/0/resolution', 'value': resolution}]}

    @staticmethod
    def conflict_decision(node_id, decided_by=AI):
        return {'kind': 'conflict', 'decidedBy': decided_by, 'nodeId': node_id, 'conflictId': 'cf_limit',
                'decision': 'No limit', 'reason': 'docs/b.md is the newer agreed spec',
                'evidence': [{'reference': 'docs/b.md', 'description': 'dated after docs/a.md'}]}


class TurningItOnTests(AiDecidesJourney):
    def test_only_a_person_at_a_terminal_turns_it_on(self):
        before = read_snapshot(self.store)
        self.assertEqual(self.error('config', 'ai-decides', 'on'), 'NON_INTERACTIVE_APPROVAL')
        self.assertEqual(read_snapshot(self.store), before)
        approval = {'defaultMode': 'balanced'}
        self.assertTrue(core_approval.weakens_approval({'approval': approval},
                                                       {'approval': {**approval, 'decider': 'ai'}}))
        self.assertFalse(core_approval.weakens_approval({'approval': {**approval, 'decider': 'ai'}},
                                                        {'approval': approval}))
        result = self.decider_change()
        prepared_path = result['files']['prepared']
        prepared = json.loads(Path(prepared_path).read_text(encoding='utf-8'))
        self.assertEqual(prepared['approvalRequirement']['humanTerminal'], ['approval.decider'])
        self.assertIn('destructive_change', prepared['approvalRequirement']['riskFlags'])
        self.assertEqual(result['blockedOn'], ['human_approval'])
        self.assertEqual(self.error('approve', prepared_path, '--by', 'x', '--non-interactive'),
                         'NON_INTERACTIVE_APPROVAL')
        self.assertEqual(gui_approve.blocked_by(prepared, {'state': 'absent'}), 'human_terminal')
        self.assertFalse(gui_approve.can_reject(prepared, {'state': 'absent'}))
        for via in ({}, {'approvedVia': 'non_interactive'}, {'approvedVia': 'gui'}):
            written = self.save('hand.approval.json', {'status': 'approved', 'requestHash': prepared['requestHash'],
                                                       'approvedBy': 'someone', 'approvedAt': '2026-11-24T00:00:00Z',
                                                       **via})
            self.assertEqual(self.error('apply', prepared_path, '--approval', written), 'APPROVAL_REQUIRED')
        self.assertEqual(project_decider(self.store), 'person')

    def test_status_on_and_off(self):
        status = json.loads(self.execute('config', 'ai-decides', 'status').stdout)
        self.assertEqual((status['kind'], status['decider'], status['effective']), ('ai_decides', 'person', 'person'))
        self.assertIn('config_change', status['notDecidable'])
        self.assertIn('important_change', status['notDecidable'])  # a value marked important (x-important)
        self.assertNotIn('important_change', status['decidable'])
        self.assertNotIn('important', status)
        self.assertIn('weakens_rule', status['decidable'])
        on = self.decides('on')
        self.assertEqual((on['status'], on['decider'], on['effective']), ('applied', 'ai', 'ai'))
        summary = json.loads(self.execute('config', '--summary').stdout)['approval']  # a session's first read
        self.assertEqual((summary['decider'], summary['effective']), ('ai', 'ai'))
        self.assertTrue((self.directory / 'design' / 'ai-decides.approval.json').is_file())
        [record] = [item for item in json.loads(self.execute('log').stdout)['items']
                    if item['changeSetId'] == on['changeSetId']]
        self.assertEqual(record['approval']['approvedVia'], 'interactive_tty')
        self.assertEqual(self.decides('on')['status'], 'unchanged')
        off = self.decides('off')
        self.assertEqual((off['decider'], off['effective']), ('person', 'person'))
        self.assertNotIn('decider', ModelQuery(self.store).config['approval'])

    def test_a_hand_edited_config_does_not_turn_it_on(self):
        path = self.store / 'config.json'
        config = decode_json(path.read_bytes())
        config['approval']['decider'] = 'ai'
        path.write_bytes(encode_json(config))
        self.assertEqual(project_decider(self.store), 'person')
        _, loosen = self.rule()
        result = self.change_args(self.proposal(loosen), code=cli_apply.CHANGE_APPROVAL)
        self.assertNotIn('aiDecision', result['approvalRequirement'])
        self.assertEqual(self.error('approve', result['files']['prepared'], '--ai', AI, *WHY), 'AI_DECIDES_OFF')
        # Once journaled, a later hand edit of config.json turns it off again.
        path.write_bytes(encode_json({**config, 'approval': {k: v for k, v in config['approval'].items()
                                                              if k != 'decider'}}))
        self.decides('on')
        self.assertEqual(project_decider(self.store), 'ai')
        config = decode_json(path.read_bytes())
        config['project']['name'] = 'renamed by hand'
        path.write_bytes(encode_json(config))
        self.assertEqual(project_decider(self.store), 'person')


class DeciderOffTests(AiDecidesJourney):
    def test_every_ai_decision_is_refused_without_the_mode(self):
        _, loosen = self.rule()
        result = self.change_args(self.proposal(loosen), code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual(result['blockedOn'], ['human_approval'])
        self.assertNotIn('aiDecidable', result)
        prepared_path = result['files']['prepared']
        self.assertEqual(self.error('approve', prepared_path, '--ai', AI, *WHY), 'AI_DECIDES_OFF')
        prepared = json.loads(Path(prepared_path).read_text(encoding='utf-8'))
        written = self.save('ai.approval.json', {
            'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': AI,
            'approvedAt': '2026-11-24T00:00:00Z', 'approvedVia': 'ai_decision', 'reason': 'x',
            'evidence': [{'reference': 'a', 'description': 'b'}]})
        self.assertEqual(self.error('apply', prepared_path, '--approval', written), 'AI_DECIDES_OFF')
        deferred = self.deferred_link()['changeSetId']
        self.assertEqual(self.error('change-review', 'accept', deferred, '--ai', AI, *WHY), 'AI_DECIDES_OFF')
        node = self.conflict_node()
        path = self.proposal(self.resolve(node), aiDecisions=[self.conflict_decision(node)])
        self.assertEqual(self.error('compile', path), 'AI_DECIDES_OFF')
        # A person's resolution under an ai: name is an AI decision without its record.
        self.assertEqual(self.error('compile', self.proposal(self.resolve(node))), 'AI_DECISION_UNRECORDED')
        # A person's review never takes an ai: name.
        self.assertEqual(self.error('change-review', 'accept', deferred, '--by', AI, '--non-interactive'),
                         'INVALID_INPUT')


class DeciderOnTests(AiDecidesJourney):
    def setUp(self):
        super().setUp()
        self.decides('on')

    def test_a_weakened_rule_is_approved_by_the_ai_and_listed_and_reverted_by_a_rollback(self):
        _, loosen = self.rule()
        path = self.proposal(loosen)
        stopped = self.change_args(path, code=cli_apply.CHANGE_APPROVAL)
        requirement = stopped['approvalRequirement']
        self.assertEqual(requirement['deferral'], {'status': 'blocked', 'blockedBy': ['weakens_rule']})
        self.assertTrue(requirement['aiDecision']['decidable'])
        self.assertIn('blocked:weakens_rule', requirement['aiDecision']['rules'])
        self.assertEqual((stopped['aiDecidable'], stopped['blockedOn']), (True, ['ai_decision']))
        self.assertIn('--ai-decide', stopped['nextArgv'])
        result = self.change_args(path, '--replace', '--ai-decide', AI, *WHY)
        self.assertEqual((result['status'], result['approval']['approvedVia']), ('applied', 'ai_decision'))
        change_id = result['changeSetId']
        self.assertEqual(result['aiDecision'], {'decisionId': f'{change_id}#approval'})
        record = decode_json((self.store / 'changes' / f'{change_id}.json').read_bytes())
        self.assertEqual((record['approval']['approvedVia'], record['approval']['approvedBy']), ('ai_decision', AI))
        self.assertEqual(record['approval']['evidence'], [{'reference': 'docs/limits.md', 'description': 'states 500'}])
        feed = json.loads(self.execute('decisions').stdout)
        [entry] = [item for item in feed['items'] if item['decisionId'] == f'{change_id}#approval']
        self.assertEqual((entry['kind'], entry['decidedBy'], entry['state']), ('approval', AI, 'standing'))
        self.assertEqual(entry['overrideArgv'][:3], ['inspan', 'rollback', change_id])
        self.assertIn(f'{change_id}#approval', self.execute('decisions', '--format', 'text').stdout)
        # The person overrides it: a rollback (approved here by the AI too, a decidable rollback).
        rollback = self.directory / 'design' / 'rollback.prepared.json'
        self.execute('rollback', change_id, '--reason', 'Keep the old threshold', '--out', rollback)
        approval = self.directory / 'design' / 'rollback.approval.json'
        self.execute('approve', rollback, '--ai', AI, *WHY, '--out', approval)
        self.execute('apply', rollback, '--approval', approval)
        states = {item['decisionId']: item['state'] for item in decision_feed(self.store)['items']}
        self.assertEqual(states[f'{change_id}#approval'], 'reverted')
        self.assertEqual(json.loads(self.execute('decisions', '--since', f'{change_id}#approval').stdout)['count'], 1)
        self.assertEqual(self.error('decisions', '--since', 'chg_nope#approval'), 'UNKNOWN_DECISION')

    def test_the_first_change_call_decides_and_applies_with_ai_decide(self):
        """No plain run first and no --replace: the first `change --ai-decide` compiles, prepares, decides and applies
        a decidable request. A plain first call that stops on one says to give the decision on the first call; a
        request that needs no approval records no decision and says so."""
        _, loosen = self.rule()
        path = self.proposal(loosen)
        result = self.change_args(path, '--ai-decide', AI, *WHY)
        self.assertEqual((result['status'], result['approval']['approvedVia']), ('applied', 'ai_decision'))
        self.assertEqual(sorted(result['files']), ['approval', 'plan', 'prepared'])
        self.assertNotIn(cli_apply.FIRST_CALL_NOTE, result['notes'])
        _, again = self.rule()
        again = {**again, 'changes': [{'op': 'replace', 'path': '/content/parameters/0/value', 'value': 900}]}
        stopped = self.change_args(self.proposal(again), code=cli_apply.CHANGE_APPROVAL)
        self.assertIn(cli_apply.FIRST_CALL_NOTE, stopped['notes'])
        plain = self.change_args(self.proposal(self.node('plain', 'L1', 'business_rule', 'Plain rule',
                                                         description='Needs no approval')), '--ai-decide', AI, *WHY)
        self.assertEqual(plain['status'], 'applied')
        self.assertNotIn('aiDecision', plain)
        self.assertIn('no approval was needed: --ai-decide recorded no decision', plain['notes'])

    def test_one_report_line_and_the_first_call_lines_where_sessions_read(self):
        """The decisions the person has not acknowledged come as one short line (reportLine) in inspan decisions,
        its text, the open-items decisions category and the session-start bundle, so a report copies one line;
        under the AI decider the bundle names the first-call lines (change --ai-decide, finish --ai)."""
        bundle = json.loads(self.execute('context', '--format', 'json').stdout)
        self.assertNotIn('decisionsReport', bundle)
        self.assertIn('--ai-decide', bundle['aiFirstCall']['change'])
        self.assertIn("--ai 'ai:<name>'", bundle['aiFirstCall']['finish'])
        self.assertIn('AI decision mode: give your decision on the first call:',
                      self.execute('context').stdout)
        _, loosen = self.rule()
        change_id = self.change_args(self.proposal(loosen), '--ai-decide', AI, *WHY)['changeSetId']
        line = ('AI activity: 2 unread notifications (1 attention, 1 routine); audit trail: inspan decisions. '
                "A person's read receipt is optional and does not block work.")
        self.assertEqual(json.loads(self.execute('decisions').stdout)['reportLine'], line)
        self.assertIn(f'Report (one line): {line}', self.execute('decisions', '--format', 'text').stdout)
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertEqual(report['categories']['decisions']['reportLine'], line)
        self.assertEqual(json.loads(self.execute('context', '--format', 'json').stdout)['decisionsReport'], line)
        self.assertIn(f'Report (one line, as is): {line}', self.execute('context').stdout)
        # config.json edited by hand (no approval path): the setting is not taken, the line stays.
        original = (self.store / 'config.json').read_bytes()
        edited = decode_json(original)
        edited.setdefault('ai', {})['decisionsReport'] = False
        (self.store / 'config.json').write_bytes(encode_json(edited))
        self.assertEqual(json.loads(self.execute('decisions').stdout)['reportLine'], line)
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertEqual(report['categories']['decisions']['reportLine'], line)
        (self.store / 'config.json').write_bytes(original)
        # An unattended loop: the person sets config ai.decisionsReport false; the line goes, the decisions stay.
        revision = ModelQuery(self.store).config['revision']
        stopped = self.change_args(self.proposal({
            'opId': 'op_quiet', 'action': 'update_config', 'basis': 'user_explicit', 'reason': 'Unattended loop',
            'expectedRevision': revision, 'changes': [{'op': 'add', 'path': '/ai/decisionsReport', 'value': False}]}),
            code=cli_apply.CHANGE_APPROVAL)
        prepared = decode_json(Path(stopped['files']['prepared']).read_bytes())
        approval = self.save('quiet.approval.json', {
            'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-only-synthetic-human',
            'approvedAt': '2026-11-24T00:00:00Z', 'approvedVia': 'interactive_tty'})
        self.execute('apply', stopped['files']['prepared'], '--approval', approval)
        feed = json.loads(self.execute('decisions').stdout)
        self.assertEqual((feed['reportLine'], feed['unacknowledged']), (None, 2))
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertNotIn('reportLine', {k: v for k, v in report['categories']['decisions'].items() if v})
        self.assertEqual(len(report['categories']['decisions']['items']), 2)
        self.assertNotIn('decisionsReport', json.loads(self.execute('context', '--format', 'json').stdout))
        self.assertNotIn('Report (one line', self.execute('context').stdout)

    def test_what_stays_a_persons(self):
        revision = ModelQuery(self.store).config['revision']
        path = self.proposal({'opId': 'op_cfg', 'action': 'update_config', 'basis': 'user_explicit',
                              'reason': 'Review L3 too', 'expectedRevision': revision,
                              'changes': [{'op': 'replace', 'path': '/approval/layerModes/L3', 'value': 'balanced'}]})
        stopped = self.change_args(path, '--ai-decide', AI, *WHY, code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual((stopped['aiDecidable'], stopped['notDecidable'], stopped['blockedOn']),
                         (False, ['config_change'], ['human_approval']))
        self.assertTrue(any('AI_NOT_DECIDABLE' in note for note in stopped['notes']))
        self.assertNotIn('decideLine', stopped)
        text = self.execute('change', path, '--replace', code=cli_apply.CHANGE_APPROVAL).stdout
        self.assertIn("needs a person's approval", text)
        self.assertIn('not decidable by an AI (config_change)', text)
        self.assertNotIn('--ai-decide', text)
        self.assertEqual(self.error('approve', stopped['files']['prepared'], '--ai', AI, *WHY), 'AI_NOT_DECIDABLE')
        decide = core_approval.ai_decision
        repair = {'required': True, 'riskFlags': [], 'alwaysExplicit': ['node.repair'], 'requiredBy': []}
        self.assertEqual(decide('ai', repair, [{'entity': 'node', 'action': 'repair'}])['notDecidable'],
                         ['repair', 'always_explicit'])
        migration = {'required': True, 'riskFlags': ['schema_migration'], 'requiredBy': []}
        self.assertEqual(decide('ai', migration, [])['notDecidable'], ['schema_migration'])
        incomplete = {'required': True, 'riskFlags': [], 'requiredBy': [],
                      'operationReview': {'detected': [], 'matched': [], 'contextComplete': False}}
        self.assertEqual(decide('ai', incomplete, [])['notDecidable'], ['incomplete_classification'])
        self.assertIsNone(decide('person', migration, []))
        erasure = {'kind': 'prepared_erasure', 'requestHash': 'a' * 64, 'approvalRequirement': {'required': True}}
        with self.assertRaises(ApplyError) as raised:
            approval_for(erasure, {'status': 'approved', 'requestHash': 'a' * 64, 'approvedBy': AI,
                                   'approvedAt': '2026-11-24T00:00:00Z', 'approvedVia': 'ai_decision', 'reason': 'x',
                                   'evidence': [{'reference': 'a', 'description': 'b'}]})
        self.assertEqual(raised.exception.code, 'AI_NOT_DECIDABLE')

    def test_a_conflict_the_ai_resolves(self):
        node = self.conflict_node()
        self.assertEqual(self.error('compile', self.proposal(self.resolve(node))), 'AI_DECISION_UNRECORDED')
        wrong = self.conflict_decision(node, 'ai:other')
        self.assertEqual(self.error('compile', self.proposal(self.resolve(node), aiDecisions=[wrong])),
                         'AI_DECISION_MISMATCH')
        report = json.loads(self.execute('open-items', '--format', 'json', '--category', 'conflicts').stdout)
        [item] = report['categories']['conflicts']['items']
        self.assertEqual((item['owner'], item['aiDecision'], item['decideVia']), ('ai', True, 'answers'))
        # A plan compiled under the AI decider is not applied once the person turned it off.
        path = self.proposal(self.resolve(node), aiDecisions=[self.conflict_decision(node)])
        plan = self.directory / 'design' / 'late.plan.json'
        self.execute('compile', path, '--out', plan)
        self.decides('off')
        self.assertEqual(self.error('prepare', plan), 'AI_DECIDES_OFF')
        report = json.loads(self.execute('open-items', '--format', 'json', '--category', 'conflicts').stdout)
        self.assertEqual(report['categories']['conflicts']['items'][0]['owner'], 'human')
        self.assertNotIn('aiDecision', report['categories']['conflicts']['items'][0])
        self.decides('on')
        result = self.change_args(path)
        record = decode_json((self.store / 'changes' / f"{result['changeSetId']}.json").read_bytes())
        self.assertEqual(record['aiDecisions'][0]['conflictId'], 'cf_limit')
        [entry] = [item for item in decision_feed(self.store)['items'] if item['kind'] == 'conflict']
        self.assertEqual((entry['decisionId'], entry['state'], entry['subject']['nodeId']),
                         (f"{result['changeSetId']}#d0", 'standing', node))

    def test_a_question_the_ai_answers_is_copied_to_the_changeset(self):
        question = {'kind': 'question', 'decidedBy': AI, 'questionId': 'q_row_limit', 'batchId': 'b1',
                    'decision': 'Export every row', 'reason': 'The spec drops the limit',
                    'evidence': [{'reference': 'docs/b.md', 'description': 'no limit'}]}
        asked = self.proposal(self.node('export', 'L6', 'feature_specification', 'Export all'),
                              aiDecisions=[question])
        payload = decode_json(asked.read_bytes())
        payload['questions'] = [{'id': 'q_row_limit', 'text': 'Is there a row limit?', 'blocking': False}]
        asked.write_bytes(encode_json(payload))
        self.assertEqual(self.error('compile', asked), 'AI_DECISION_MISMATCH')
        result = self.change_args(self.proposal(self.node('export2', 'L6', 'feature_specification', 'Export all'),
                                                aiDecisions=[question]))
        record = decode_json((self.store / 'changes' / f"{result['changeSetId']}.json").read_bytes())
        self.assertEqual(record['aiDecisions'], [question])
        [entry] = [item for item in decision_feed(self.store)['items'] if item['kind'] == 'question']
        self.assertEqual(entry['subject'], {'changeSetId': result['changeSetId'], 'questionId': 'q_row_limit',
                                            'batchId': 'b1'})

    def test_a_deferred_change_the_ai_accepts_and_the_persons_notification(self):
        change_id = self.deferred_link()['changeSetId']
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        [item] = report['categories']['deferred']['items']
        self.assertEqual((item['owner'], item['aiDecision']), ('ai', True))
        self.assertEqual(item['decideArgv'][:5], ['inspan', 'change-review', 'accept', change_id, '--ai'])
        self.assertEqual(report['decider'], 'ai')
        self.assertEqual(report['categories']['edits']['status'], 'off')
        accepted = json.loads(self.execute('change-review', 'accept', change_id, '--ai', AI, *WHY).stdout)
        self.assertEqual((accepted['open'], accepted['records'][0]['reviewedVia']), (0, 'ai_decision'))
        self.assertEqual(accepted['records'][0]['reviewedBy'], AI)
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        decisions = report['categories']['decisions']
        self.assertEqual(decisions['status'], 'checked')
        [row] = [entry for entry in decisions['items'] if entry['kind'] == 'change_review']
        self.assertEqual(sum(entry['kind'] == 'registration' for entry in decisions['items']), 1)
        self.assertEqual((row['kind'], row['owner'], row['changeSetId']), ('change_review', 'human', change_id))
        self.assertNotIn('decisions', report['categories']['deferred'])
        gate = json.loads(self.execute('open-items', '--format', 'json', '--fail-on', 'merge', code=1).stdout)
        self.assertNotIn('decisions', gate['gate']['failOn'])
        self.assertEqual(self.error('decisions', 'ack', '--through', row['decisionId'], '--by', 'ai:loop',
                                    '--non-interactive'), 'INVALID_ACK')
        self.assertEqual(self.error('decisions', 'ack', '--through', row['decisionId'], '--by', 'someone'),
                         'NON_INTERACTIVE_REVIEW')
        # Under the AI decider an AI's shell cannot empty the notification under a person's name.
        self.assertEqual(self.error('decisions', 'ack', '--through', row['decisionId'], '--by',
                                    'test-only-synthetic-human', '--non-interactive'), 'INVALID_ACK')
        self.assertEqual(json.loads(self.execute('open-items', '--format', 'json').stdout)
                         ['categories']['decisions']['items'][-1]['decisionId'], row['decisionId'])
        ack = record_ack(self.store, row['decisionId'], by='test-only-synthetic-human', via='interactive_tty')
        self.assertEqual((ack['status'], ack['unacknowledged']), ('acknowledged', 0))
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertEqual(report['categories']['decisions']['items'], [])
        self.assertEqual(len(json.loads(self.execute('decisions').stdout)['items']), 2)  # the feed keeps registration and review
        # Off: the person's again, and the AI's review is refused.
        self.decides('off')
        other = self.deferred_link('Share tasks')['changeSetId']
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        [item] = report['categories']['deferred']['items']
        self.assertEqual(item['owner'], 'human')
        self.assertEqual(report['categories']['decisions']['status'], 'off')
        self.assertEqual(self.error('change-review', 'accept', other, '--ai', AI, *WHY), 'AI_DECIDES_OFF')

    def test_a_strict_judgement_by_an_agent_is_recorded_under_its_ai_name_and_listed(self):
        first = self.created(self.node('goal', 'L0', 'principle', 'Keep data local'))['tmp:goal']
        self.created(self.node('second', 'L0', 'principle', 'Keep data private'),
                     self.link('tmp:second', first))
        update = {'opId': 'op_goal', 'action': 'update_node', 'nodeId': first, 'expectedRevision': 1,
                  'basis': 'user_explicit', 'reason': 'Sharpen', 'changes': [
                      {'op': 'replace', 'path': '/content/description', 'value': 'Keep all data on the device'}]}
        path, request, _ = self.prepare(update)
        change_id = self.apply(path, request)['changeSetId']
        report = json.loads(self.execute('open-items', '--format', 'json', '--category', 'unreviewed').stdout)
        [item] = report['categories']['unreviewed']['items']
        self.assertEqual((item['owner'], item['aiDecision'], item['approvalMode']), ('ai', True, 'strict'))
        self.assertIn('--actor-kind', item['decideArgv'])
        self.execute('impact-review', 'record', '--change-set', change_id, '--node', item['nodeId'],
                     '--disposition', 'no_change', '--reason', 'Still holds', '--actor', 'bot',
                     '--actor-kind', 'agent', '--evidence', 'principle text', 'unchanged meaning')
        [entry] = [item for item in decision_feed(self.store)['items'] if item['kind'] == 'impact_review']
        # Under the mode an agent's review is recorded under ai:<name> (a bare name is normalized).
        self.assertEqual((entry['decidedBy'], entry['state'], entry['decision']), ('ai:bot', 'standing', 'no_change'))
        self.assertEqual(entry['overrideArgv'][:3], ['inspan', 'impact-review', 'record'])

    def test_an_observation_the_ai_acknowledged_is_listed_superseded_and_acknowledged(self):
        screen = self.created(self.node('screen', 'L3', 'screen', 'Task list'))['tmp:screen']
        code = self.directory / 'tasks.py'
        code.write_bytes(b'def tasks():\n    return []\n')
        aid = self.created({'opId': 'op_tasks', 'action': 'create_artifact', 'tempId': 'tmp:tasks',
                            'basis': 'user_explicit', 'reason': 'Its code', 'artifact': {'path': 'tasks.py', 'bindings': [
                                {'nodeId': screen, 'relation': 'implements', 'status': 'confirmed',
                                 'reason': 'Its code'}]}})['tmp:tasks']
        record_artifact_observation(self.store, aid, outside=None)
        code.write_bytes(b'def tasks():\n    return [1]\n')  # committed by a teammate (the Git check stands in)

        def outside(root, query, ids):
            return [{'artifactId': i, 'path': 'tasks.py', 'commits': ['abc1234'], 'committedAt': '2026-01-01T00:00:00Z',
                     'keys': []} for i in ids]

        decision = {'decidedBy': AI, 'reason': 'The commit returns a placeholder row; the screen still lists tasks',
                    'evidence': [{'reference': 'abc1234', 'description': 'one line changed in tasks()'}]}
        record = record_artifact_observation(self.store, aid, outside=outside, ai_decision=decision)['record']
        [entry] = [item for item in decision_feed(self.store)['items'] if item['kind'] == 'observation']
        self.assertEqual((entry['decisionId'], entry['decidedBy'], entry['decision'], entry['state']),
                         (record['id'], AI, 'acknowledged', 'standing'))
        self.assertEqual(entry['subject'], {'artifactId': aid, 'path': 'tasks.py', 'outsideCommits': ['abc1234']})
        self.assertEqual((entry['reason'], entry['evidence']), (decision['reason'], decision['evidence']))
        self.assertEqual(entry['overrideArgv'], ['inspan', 'artifact-observation', 'show', aid])
        rows = json.loads(self.execute('open-items', '--format', 'json').stdout)['categories']['decisions']['items']
        self.assertIn(('observation', record['id']), [(row['kind'], row['decisionId']) for row in rows])
        code.write_bytes(b'def tasks():\n    return [2]\n')
        newer = record_artifact_observation(self.store, aid, outside=None)['record']
        self.assertEqual(get_artifact_status(self.store, aid)['latestRecord']['id'], newer['id'])
        [entry] = [item for item in decision_feed(self.store)['items'] if item['kind'] == 'observation']
        self.assertEqual(entry['state'], 'superseded')
        ack = record_ack(self.store, entry['decisionId'], by='test-only-synthetic-human', via='interactive_tty')
        self.assertEqual((ack['status'], ack['unacknowledged']), ('acknowledged', 0))
        rows = json.loads(self.execute('open-items', '--format', 'json').stdout)['categories']['decisions']['items']
        self.assertEqual(rows, [])

    def test_an_approval_is_placed_in_the_feed_when_core_commits_it(self):
        """An approval the AI made earlier (even one back-dated by hand) but applied after the person acknowledged a
        later decision is not hidden behind that acknowledgement."""
        _, loosen = self.rule()
        stopped = self.change_args(self.proposal(loosen), code=cli_apply.CHANGE_APPROVAL)
        prepared = stopped['files']['prepared']
        approval = self.directory / 'design' / 'early.approval.json'
        self.execute('approve', prepared, '--ai', AI, *WHY, '--out', approval)
        record = decode_json(approval.read_bytes())
        approval.write_bytes(encode_json({**record, 'approvedAt': '2020-01-01T00:00:00Z'}))
        later = self.deferred_link()['changeSetId']
        self.execute('change-review', 'accept', later, '--ai', AI, *WHY)
        prior = decision_feed(self.store)['items']
        [accepted] = [item for item in prior if item['kind'] == 'change_review']
        record_ack(self.store, accepted['decisionId'], by='test-only-synthetic-human', via='interactive_tty')
        change_id = json.loads(self.execute('apply', prepared, '--approval', approval).stdout)['changeSetId']
        feed = decision_feed(self.store)
        self.assertEqual([item['decisionId'] for item in feed['items']], [item['decisionId'] for item in prior] + [f'{change_id}#approval'])
        self.assertEqual(feed['unacknowledged'], 1)
        entry = feed['items'][-1]
        self.assertEqual((entry['approvedVia'], entry['approvedAt']), ('ai_decision', '2020-01-01T00:00:00Z'))
        self.assertGreater(entry['decidedAt'], accepted['decidedAt'])
        since = decision_feed(self.store, since=accepted['decisionId'])
        self.assertEqual([item['decisionId'] for item in since['items']], [f'{change_id}#approval'])
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertEqual([row['decisionId'] for row in report['categories']['decisions']['items']],
                         [f'{change_id}#approval'])

    def test_an_approval_without_a_terminal_under_the_mode_is_listed(self):
        """Under the AI decider an AI could approve under a person's name with --non-interactive: the feed lists it."""
        _, loosen = self.rule()
        stopped = self.change_args(self.proposal(loosen), code=cli_apply.CHANGE_APPROVAL)
        prepared = stopped['files']['prepared']
        approval = self.directory / 'design' / 'unattended.approval.json'
        self.execute('approve', prepared, '--by', 'test-only-synthetic-human', '--non-interactive', '--out', approval)
        change_id = json.loads(self.execute('apply', prepared, '--approval', approval).stdout)['changeSetId']
        [entry] = [item for item in decision_feed(self.store)['items'] if item['decisionId'] == f'{change_id}#approval']
        self.assertEqual((entry['kind'], entry['decidedBy'], entry['approvedVia']),
                         ('approval', 'test-only-synthetic-human', 'non_interactive'))

    def test_every_conflict_resolved_under_the_mode_is_an_ai_decision(self):
        node = self.conflict_node()
        for decided_by in (None, 'test-only-synthetic-human'):
            with self.subTest(decided_by=decided_by):
                self.assertEqual(self.error('compile', self.proposal(self.resolve(node, decided_by))),
                                 'AI_DECISION_UNRECORDED')
        # A conflict written new and already resolved is a decision too.
        written = dict(OPEN_CONFLICT, id='cf_new', status='resolved',
                       resolution={'text': 'No limit', 'sources': ['docs/b.md'], 'reading': 1})
        self.assertEqual(self.error('compile', self.proposal(self.node(
            'fresh', 'L6', 'feature_specification', 'Fresh', description='x', **{'x-conflicts': [written]}))),
            'AI_DECISION_UNRECORDED')
        self.change_args(self.proposal(self.resolve(node), aiDecisions=[self.conflict_decision(node)]))


class AiNameTests(AiDecidesJourney):
    """What a host AI typed in practice: a bare name (`claude`) for --ai/--ai-decide, and --evidence without
    --reason. A bare name is the AI's ai:<name>; a phrase is still refused, and a person's --by never takes ai:."""

    def setUp(self):
        super().setUp()
        self.decides('on')

    def stopped(self):
        _, loosen = self.rule()
        path = self.proposal(loosen)
        return path, self.change_args(path, code=cli_apply.CHANGE_APPROVAL)

    def test_exit_4_prints_the_ai_line_and_change_ai_decide_takes_a_bare_name(self):
        path, stopped = self.stopped()
        self.assertEqual(stopped['decideLine'], shlex.join(stopped['nextArgv']))
        self.assertIn('ai:<name>', stopped['nextArgv'])
        self.assertNotIn('<ai:name>', stopped['nextArgv'])
        text = self.execute('change', path, '--replace', code=cli_apply.CHANGE_APPROVAL).stdout
        self.assertIn('AI decision mode: an AI may decide this request (', text)
        self.assertIn("--ai-decide 'ai:<name>' --reason '<why>' --evidence", text)
        self.assertIn('If the evidence does not settle it, hand the person:', text)
        self.assertIn('--approve --approval', text)
        self.assertNotIn("this request needs a person's approval", text)
        for name in ('Claude (AI decision mode)', 'ai:', 'x' * 65):
            with self.subTest(name=name):
                self.assertEqual(self.error('change', path, '--replace', '--ai-decide', name, *WHY), 'INVALID_INPUT')
        missing = json.loads(self.execute('change', path, '--replace', '--ai-decide', 'claude', '--evidence',
                                          'docs/limits.md', 'states 500', code=2).stderr)['error']
        self.assertEqual(missing['code'], 'INVALID_INPUT')
        self.assertIn('--reason', missing['message'])
        self.assertIn(f"inspan change {shlex.quote(str(path))} --replace --ai-decide ai:claude --reason '<why>' --evidence",
                      missing['message'])
        result = self.change_args(path, '--replace', '--ai-decide', 'claude', *WHY)
        self.assertEqual((result['status'], result['approval']['approvedBy']), ('applied', 'ai:claude'))

    def test_approve_ai_takes_a_bare_name_and_a_pending_changeset_carries_the_ai_line(self):
        _, stopped = self.stopped()
        change_id = stopped['changeSetId']
        error = json.loads(self.execute('finish', change_id, code=2).stderr)['error']
        # An AI may decide it: owner ai (as change's blockedOn ai_decision); `next` stays the person's fallback line.
        self.assertEqual((error['code'], error['owner']), ('CHANGESET_PENDING_APPROVAL', 'ai'))
        self.assertIn('--approve', error['next'][0])
        decide, apply = error['decideArgv'], error['applyArgv']
        self.assertEqual(decide[:2] + decide[3:5], ['inspan', 'approve', '--ai', 'ai:<name>'])
        self.assertIn('--reason', decide)
        self.assertEqual(apply[:2], ['inspan', 'apply'])
        self.assertIn('AI decision mode', error['message'])
        missing = json.loads(self.execute(*decide[1:4], 'claude', '--evidence', 'a', 'b', code=2).stderr)['error']
        self.assertEqual(missing['code'], 'INVALID_INPUT')
        self.assertIn(f"inspan approve {shlex.quote(decide[2])} --ai ai:claude --reason '<why>'", missing['message'])
        self.assertEqual(self.error(*decide[1:4], 'Claude (AI decision mode)', *WHY), 'INVALID_INPUT')
        argv = list(decide[1:])
        argv[argv.index('ai:<name>')] = 'claude'
        start = argv.index('--reason')
        argv[start:argv.index('--out')] = WHY
        self.execute(*argv)
        approval = decode_json((self.directory / apply[apply.index('--approval') + 1]).read_bytes())  # cwd-relative
        self.assertEqual((approval['approvedBy'], approval['approvedVia']), ('ai:claude', 'ai_decision'))
        self.assertEqual(json.loads(self.execute(*apply[1:]).stdout)['status'], 'applied')
        [entry] = [item for item in decision_feed(self.store)['items'] if item['decisionId'] == f'{change_id}#approval']
        self.assertEqual(entry['decidedBy'], 'ai:claude')

    def test_change_review_accept_ai_takes_a_bare_name_and_by_never_takes_ai(self):
        change_id = self.deferred_link()['changeSetId']
        self.assertEqual(self.error('change-review', 'accept', change_id, '--ai', 'Claude (AI decision mode)', *WHY),
                         'INVALID_INPUT')
        self.assertEqual(self.error('change-review', 'accept', change_id, '--by', 'ai:x', '--non-interactive'),
                         'INVALID_INPUT')
        accepted = json.loads(self.execute('change-review', 'accept', change_id, '--ai', 'claude', *WHY).stdout)
        self.assertEqual(accepted['records'][0]['reviewedBy'], 'ai:claude')


class WeakenedPolicyTests(AiDecidesJourney):
    """A Config change that weakens the approval policy is required and a person's at a terminal in every mode."""

    def setUp(self):
        super().setUp()
        # Fixture shortcut: an autonomous project that asks for no explicit risk, so nothing else requires approval.
        path = self.store / 'config.json'
        config = decode_json(path.read_bytes())
        config['approval'] = {'defaultMode': 'autonomous', 'layerModes': {}, 'requiresExplicitApprovalFor': []}
        path.write_bytes(encode_json(config))

    def weaken(self, change):
        revision = ModelQuery(self.store).config['revision']
        path = self.proposal({'opId': 'op_weaken', 'action': 'update_config', 'basis': 'user_explicit',
                              'reason': 'Weaken the policy', 'expectedRevision': revision, 'changes': [change]})
        return self.change_args(path, code=cli_apply.CHANGE_APPROVAL)

    def test_no_policy_lets_an_agent_weaken_approval_without_a_terminal(self):
        cases = {'approval.decider': {'op': 'add', 'path': '/approval/decider', 'value': 'ai'},
                 'approval.deferReview': {'op': 'add', 'path': '/approval/deferReview',
                                          'value': {'maxOpen': 25, 'destructive': 'defer'}}}
        for setting, change in cases.items():
            with self.subTest(setting=setting):
                stopped = self.weaken(change)
                requirement = stopped['approvalRequirement']
                self.assertEqual((requirement['required'], requirement['humanTerminal']), (True, [setting]))
                self.assertIn('human_terminal', [rule['rule'] for rule in requirement['requiredBy']])
                prepared = stopped['files']['prepared']
                self.assertEqual(self.error('approve', prepared, '--by', 'x', '--non-interactive'),
                                 'NON_INTERACTIVE_APPROVAL')
                request = json.loads(Path(prepared).read_text(encoding='utf-8'))
                for via in ({}, {'approvedVia': 'non_interactive'}, {'approvedVia': 'gui'}):
                    written = self.save('hand.approval.json', {
                        'status': 'approved', 'requestHash': request['requestHash'], 'approvedBy': 'someone',
                        'approvedAt': '2026-11-24T00:00:00Z', **via})
                    self.assertEqual(self.error('apply', prepared, '--approval', written), 'APPROVAL_REQUIRED')
                self.assertEqual(project_decider(self.store), 'person')
                self.assertNotIn('deferReview', ModelQuery(self.store).config['approval'])
        self.assertEqual(core_approval.terminal_settings(
            {'defaultMode': 'balanced'}, {'defaultMode': 'autonomous', 'requiresExplicitApprovalFor': []}),
            ['approval.policy'])
        self.assertEqual(core_approval.terminal_settings({'defaultMode': 'balanced'}, {'defaultMode': 'strict'}), [])


if __name__ == '__main__':
    unittest.main()
