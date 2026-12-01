"""Question answers are policy risks; human ownership and the final verifies binding cannot be bypassed."""
import _paths  # noqa: F401
from copy import deepcopy
import unittest

from inspan.core import approval
from inspan.core.apply_engine import ApplyError, approval_for, prepare_apply
from inspan.core.model_store import encode_json
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.query import ModelQuery
from test_deferred_review import LoopJourney
from test_inferred_record import estimate
from test_artifact_model import ArtifactCase, binding


class QuestionApprovalJourney(LoopJourney):
    def question(self, owner=None):
        entry = estimate(**({'owner': owner} if owner else {}))
        key = self.created(self.node('feature', 'L6', 'feature_specification', 'Refund', description='Refund orders',
                                     **{'x-inferred': [entry]}))['tmp:feature']
        return key, entry

    def prepared(self, operation, suffix='answer'):
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_question_' + suffix,
                    'status': 'ready', 'summary': 'Answer a design question', 'questions': [], 'operations': [operation]}
        plan, _ = compile_proposal(proposal, self.store)
        return prepare_apply(self.store, plan)

    def edit(self, key, changes):
        return {'opId': 'op_answer', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Record the reviewed answer',
                'nodeId': key, 'expectedRevision': 1, 'changes': changes}

    @staticmethod
    def person(prepared, via, by='test-only-human'):
        return {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': by,
                'approvedAt': '2026-11-12T12:00:00Z', 'approvedVia': via, 'reason': 'The person confirmed the recorded answer'}

    def test_answer_requires_approval_in_each_mode_and_dropping_flag_is_terminal(self):
        key, entry = self.question()
        value = {**entry, 'status': 'resolved', 'resolution': {'text': 'Calendar days', 'sources': ['person:Ada']}}
        op = self.edit(key, [{'op': 'replace', 'path': '/content/x-inferred/0', 'value': value}])
        config = ModelQuery(self.store).config
        config['approval'].pop('deferReview', None)
        for mode in ('autonomous', 'balanced', 'strict'):
            config['approval']['layerModes']['L6'] = mode
            (self.store / 'config.json').write_bytes(encode_json(config))
            requirement = self.prepared(op)['approvalRequirement']
            self.assertTrue(requirement['required'], mode)
            self.assertIn('resolves_question', requirement['riskFlags'])
            self.assertEqual(requirement['resolvedQuestions'][0]['change'], 'resolved')
            self.assertEqual(requirement['decider'], 'person')
        config['approval']['layerModes']['L6'] = 'autonomous'
        (self.store / 'config.json').write_bytes(encode_json(config))
        config_op = {'opId': 'op_policy', 'action': 'update_config', 'basis': 'user_explicit', 'reason': 'Choose explicit approval risks',
                     'expectedRevision': config['revision'], 'changes': [{'op': 'replace', 'path': '/approval/requiresExplicitApprovalFor',
                     'value': [risk for risk in config['approval']['requiresExplicitApprovalFor'] if risk != 'resolves_question']}]}
        self.assertIn('approval.policy', self.prepared(config_op, 'policy')['approvalRequirement']['humanTerminal'])
        config['approval']['requiresExplicitApprovalFor'].remove('resolves_question')
        (self.store / 'config.json').write_bytes(encode_json(config))
        self.assertFalse(self.prepared(op)['approvalRequirement']['required'])

    def test_owner_human_answer_accepts_person_routes_but_never_ai(self):
        key, entry = self.question('human')
        value = {**entry, 'status': 'resolved', 'resolution': {'text': 'Calendar days', 'sources': ['person:Ada']}}
        prepared = self.prepared(self.edit(key, [{'op': 'replace', 'path': '/content/x-inferred/0', 'value': value}]))
        requirement = prepared['approvalRequirement']
        self.assertTrue(requirement['required'])
        self.assertIn('owner_human', [rule['rule'] for rule in requirement['requiredBy']])
        self.assertIn('owner_human', requirement['deferral']['blockedBy'])
        for via in ('interactive_tty', 'non_interactive', 'gui'):
            self.assertEqual(approval_for(prepared, self.person(prepared, via))['approvedVia'], via)
            with self.assertRaises(ApplyError):
                approval_for(prepared, self.person(prepared, via, 'ai:scanner'))
        decision = approval.ai_decision('ai', requirement, [])
        self.assertIn('owner_human', decision['notDecidable'])

    def test_owner_removal_delete_and_deprecation_require_terminal(self):
        key, entry = self.question('human')
        operations = [self.edit(key, [{'op': 'remove', 'path': '/content/x-inferred/0/owner'}]),
                      {'opId': 'op_delete', 'action': 'delete_node', 'basis': 'user_explicit', 'reason': 'Retire unsupported draft',
                       'nodeId': key, 'expectedRevision': 1},
                      {'opId': 'op_deprecate', 'action': 'transition_node', 'basis': 'user_explicit', 'reason': 'Retire unsupported draft',
                       'nodeId': key, 'expectedRevision': 1, 'fromLifecycle': 'draft', 'toLifecycle': 'deprecated'}]
        for op in operations:
            with self.subTest(action=op['action']):
                prepared = self.prepared(op)
                self.assertIn('x-inferred.owner', prepared['approvalRequirement']['humanTerminal'])
                for via in ('non_interactive', 'gui'):
                    with self.assertRaises(ApplyError) as error:
                        approval_for(prepared, self.person(prepared, via))
                    self.assertEqual(error.exception.code, 'APPROVAL_REQUIRED')
                self.assertEqual(approval_for(prepared, self.person(prepared, 'interactive_tty'))['approvedVia'], 'interactive_tty')
                with self.assertRaises(ApplyError) as error:
                    approval_for(prepared, self.person(prepared, 'interactive_tty', 'ai:scanner'))
                self.assertEqual(error.exception.code, 'APPROVAL_REQUIRED')

    def test_approval_setting_terminal_message_is_stable(self):
        self.assertEqual(approval.terminal_subject(['approval.decider']), 'a weakened approval policy (approval.decider)')


class LastVerifiesTests(ArtifactCase):
    def test_removing_last_confirmed_verifies_needs_a_person_in_every_mode(self):
        self.app_file('tests/test_order.py')
        aid, _, _ = self.register([binding('n_prd_003', relation='verifies')], path='tests/test_order.py')
        op = self.delete_op(aid)
        plan, _ = compile_proposal(self.plan([op], 'drop_last'), self.project)
        prepared = prepare_apply(self.project, plan)
        requirement = prepared['approvalRequirement']
        self.assertIn('last_verifies', requirement['riskFlags'])
        self.assertTrue(requirement['required'])
        for via in ('interactive_tty', 'non_interactive', 'gui'):
            record = {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-only-human',
                      'approvedAt': '2026-11-12T12:00:00Z', 'approvedVia': via, 'reason': 'The person confirmed the test removal'}
            self.assertEqual(approval_for(prepared, record)['approvedVia'], via)
            record['approvedBy'] = 'ai:scanner'
            with self.assertRaises(ApplyError):
                approval_for(prepared, record)
