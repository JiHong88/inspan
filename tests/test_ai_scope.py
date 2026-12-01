"""Explicit full AI delegation changes approval authority, never request or store integrity.

Activation approvals below are synthetic test setup, not observed human decisions.
"""
import _paths  # noqa: F401
from copy import deepcopy
import unittest
from unittest.mock import patch
import uuid

from test_repair_engine import RepairEngineCase, SimulatedCrash
from inspan.core import apply_engine as engine
from inspan.core.ai_decisions import decision_feed, effective_ai_scope, project_ai_scope, record_ack
from inspan.core.approval import ai_decision
from inspan.core.apply_engine import (ApplyError, apply_changeset, approval_for, prepare_apply, recover_transaction,
                                     pending_transactions, load_manifest)
from inspan.core.erasure import prepare_erasure
from inspan.core.model_store import decode_json, encode_json, read_snapshot
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.query import ModelQuery


class AiScopeTests(RepairEngineCase):
    def prepared(self, *operations):
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
                    'proposalId': 'prop_scope_' + uuid.uuid4().hex, 'status': 'ready',
                    'summary': 'Full AI scope regression', 'questions': [],
                    'operations': [dict(op, basis='user_explicit', reason='Synthetic scope test') for op in operations]}
        change, _ = compile_proposal(proposal, self.project)
        return prepare_apply(self.project, change)

    def config_request(self, **values):
        config = ModelQuery(self.project).config
        return self.prepared({'opId': 'op_config', 'action': 'update_config',
                              'expectedRevision': config['revision'],
                              'changes': [{'op': 'add', 'path': '/approval/' + key, 'value': value}
                                          for key, value in values.items()]})

    def activate(self, scope='all', **values):
        request = self.config_request(decider='ai', aiScope=scope, **values)
        self.apply(request)
        return request

    @staticmethod
    def ai_approval(request, **changes):
        result = {'status': 'approved', 'requestHash': request['requestHash'], 'approvedBy': 'ai:scope-test',
                  'approvedAt': '2026-12-01T00:00:00Z', 'approvedVia': 'ai_decision',
                  'reason': 'The requested change matches the explicit test policy.',
                  'evidence': [{'reference': 'tests/test_ai_scope.py', 'description': 'The controlled fixture request.'}]}
        if request['approvalRequirement'].get('aiDecision', {}).get('scope') == 'all':
            result['scope'] = 'all'
        result.update(changes)
        return result

    def important_node(self):
        self.propose({'opId': 'op_mark', 'action': 'update_node', 'nodeId': self.created,
                      'expectedRevision': ModelQuery(self.project).nodes[self.created]['revision'],
                      'changes': [{'op': 'add', 'path': '/content/threshold', 'value': 100},
                                  {'op': 'add', 'path': '/content/x-important', 'value': [
                                      {'path': '/content/threshold', 'value': 100, 'why': 'Protected test threshold'}]}]})
        node = ModelQuery(self.project).nodes[self.created]
        return self.prepared({'opId': 'op_threshold', 'action': 'update_node', 'nodeId': self.created,
                              'expectedRevision': node['revision'], 'changes': [
                                  {'op': 'replace', 'path': '/content/threshold', 'value': 120},
                                  {'op': 'replace', 'path': '/content/x-important/0/value', 'value': 120}]})

    def test_activation_uses_prior_authority_and_tampered_config_grants_nothing(self):
        request = self.config_request(decider='ai', aiScope='all')
        self.assertIn('approval.aiScope', request['approvalRequirement']['humanTerminal'])
        self.assertNotIn('aiDecision', request['approvalRequirement'])
        with self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, request, self.ai_approval(request, scope='all'))
        self.assertEqual(caught.exception.code, 'AI_DECIDES_OFF')
        self.assertEqual(project_ai_scope(self.project), 'standard')
        self.apply(request)
        self.assertEqual(project_ai_scope(self.project), 'all')
        config_path = self.project / 'config.json'
        config = decode_json(config_path.read_bytes())
        config['project']['name'] = 'Outside change'
        config_path.write_bytes(encode_json(config))
        self.assertEqual(effective_ai_scope(self.project, read_snapshot(self.project)), 'standard')

    def test_standard_and_ignored_important_ai_keep_existing_refusal(self):
        self.activate('standard', important='ai')
        request = self.important_node()
        decision = request['approvalRequirement']['aiDecision']
        self.assertIn('important_change', decision['notDecidable'])
        self.assertNotIn('scope', decision)
        with self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, request, self.ai_approval(request))
        self.assertEqual(caught.exception.code, 'AI_NOT_DECIDABLE')

    def test_important_ai_approval_keeps_scope_and_values_in_history_and_feed(self):
        self.activate()
        request = self.important_node()
        self.assertEqual(request['approvalRequirement']['aiDecision']['scope'], 'all')
        record = self.ai_approval(request)
        without_scope = deepcopy(record)
        without_scope.pop('scope')
        with self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, request, without_scope)
        self.assertEqual(caught.exception.code, 'APPROVAL_CONFLICT')
        result = apply_changeset(self.project, request, record)
        feed = decision_feed(self.project)
        entry = next(item for item in feed['items'] if item.get('subject', {}).get('changeSetId') == result['changeSetId'])
        self.assertEqual(entry['scope'], 'all')
        self.assertTrue(entry['important'])
        self.assertEqual((entry['importantChanges'][0]['value'], entry['importantChanges'][0]['newValue']), (100, 120))
        self.assertEqual(feed['effectiveScope'], 'all')

    def test_revocation_invalidates_prepared_full_scope_approval(self):
        self.activate()
        request = self.important_node()
        revoke = self.config_request(aiScope='standard')
        apply_changeset(self.project, revoke, self.ai_approval(revoke))
        self.assertEqual(project_ai_scope(self.project), 'standard')
        with self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, request, self.ai_approval(request))
        self.assertEqual(caught.exception.code, 'PRECONDITION_CONFLICT')

    def test_full_scope_repair_uses_normal_file_preconditions_and_logs_ai(self):
        self.activate()
        path = f'model/nodes/{self.created}.json'
        self.truncate(path)
        request = self.prepare(self.repair_op(path))
        self.assertEqual(request['approvalRequirement']['aiDecision']['scope'], 'all')
        result = apply_changeset(self.project, request, self.ai_approval(request))
        entry = next(item for item in decision_feed(self.project)['items']
                     if item.get('subject', {}).get('changeSetId') == result['changeSetId'])
        self.assertEqual(entry['scope'], 'all')
        self.assertEqual(ModelQuery(self.project).nodes[self.created]['id'], self.created)

    def test_interrupted_delegated_repair_keeps_rollback_and_scope_evidence(self):
        self.activate()
        path = f'model/nodes/{self.created}.json'
        self.truncate(path)
        broken = (self.project / path).read_bytes()
        request = self.prepare(self.repair_op(path))
        write = engine.write_file

        def crash(*args):
            write(*args)
            raise SimulatedCrash()

        with patch.object(engine, 'write_file', crash), self.assertRaises(SimulatedCrash):
            apply_changeset(self.project, request, self.ai_approval(request))
        transaction = pending_transactions(self.project)[0]
        manifest = load_manifest(self.project, transaction)
        self.assertEqual(manifest['approval']['scope'], 'all')
        self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
        self.assertEqual((self.project / path).read_bytes(), broken)
        self.assertEqual(pending_transactions(self.project), [])

    def test_delegated_recovery_refuses_to_overwrite_a_foreign_edit(self):
        self.activate()
        path = f'model/nodes/{self.created}.json'
        self.truncate(path)
        request = self.prepare(self.repair_op(path))
        write = engine.write_file

        def crash(*args):
            write(*args)
            raise SimulatedCrash()

        with patch.object(engine, 'write_file', crash), self.assertRaises(SimulatedCrash):
            apply_changeset(self.project, request, self.ai_approval(request))
        transaction = pending_transactions(self.project)[0]
        foreign = b'{"foreign": "must remain untouched"}\n'
        (self.project / path).write_bytes(foreign)
        result = recover_transaction(self.project, transaction)
        self.assertEqual(result['status'], 'conflicted')
        self.assertIn(path, result['conflicts'])
        self.assertEqual((self.project / path).read_bytes(), foreign)

    def test_owner_last_verifies_and_skeleton_apply_guards_obey_the_delegated_scope(self):
        self.activate()
        base = self.important_node()
        cases = [({'riskFlags': ['resolves_question'], 'resolvedQuestions': [
                      {'ownerHuman': True, 'change': 'resolved'}]}, 'owner_human'),
                 ({'riskFlags': ['last_verifies']}, 'last_verifies'),
                 ({'riskFlags': ['skeleton_change'], 'humanTerminal': ['skeleton']}, 'skeleton_change')]
        for additions, blocker in cases:
            with self.subTest(blocker=blocker):
                request = deepcopy(base)
                requirement = request['approvalRequirement']
                requirement.pop('importantChanges', None)
                requirement.update(additions)
                requirement['aiDecision'] = ai_decision('ai', requirement, [], scope='all')
                self.assertTrue(requirement['required'])
                self.assertEqual(approval_for(request, self.ai_approval(request))['scope'], 'all')
                requirement['aiDecision'] = ai_decision('ai', requirement, [])
                self.assertIn(blocker, requirement['aiDecision']['notDecidable'])
                with self.assertRaises(ApplyError) as caught:
                    approval_for(request, self.ai_approval(request))
                self.assertEqual(caught.exception.code, 'AI_NOT_DECIDABLE')

    def test_full_scope_erasure_keeps_sanitized_receipt_and_decision_feed(self):
        self.activate()
        with self.assertRaises(ApplyError) as caught:
            prepare_erasure(self.project, self.created)
        self.assertEqual(caught.exception.code, 'REFERENCES_REMAIN')
        created = self.prepared({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:erase',
                                 'node': {'layer': 'L1', 'type': 'business_rule', 'title': 'Disposable rule',
                                          'summary': 'Disposable rule', 'content': {'description': 'No references'}}})
        node_id = created['changeSet']['operations'][0]['targetId']
        self.apply(created)
        request = prepare_erasure(self.project, node_id)
        self.assertEqual(request['approvalRequirement']['aiDecision']['scope'], 'all')
        apply_changeset(self.project, request, self.ai_approval(request))
        self.assertNotIn(node_id, ModelQuery(self.project).nodes)
        entry = next(item for item in decision_feed(self.project)['items'] if item['kind'] == 'erasure')
        self.assertEqual((entry['scope'], entry['subject']['erasureId']), ('all', request['erasureId']))
        self.assertTrue(entry['irreversible'])
        self.assertEqual(entry['overrideArgv'], [])
        with self.assertRaises(ApplyError) as caught:
            record_ack(self.project, entry['decisionId'], by='ai:scope-test', via='interactive_tty')
        self.assertEqual(caught.exception.code, 'INVALID_ACK')
        acknowledged = record_ack(self.project, entry['decisionId'], by='test-only-synthetic-human',
                                  via='interactive_tty')
        self.assertEqual(acknowledged['record']['through'], entry['decisionId'])
        self.assertEqual(acknowledged['unacknowledged'], 0)

    def test_full_scope_never_approves_incomplete_classification_or_rejection(self):
        decision = ai_decision('ai', {'operationReview': {'contextComplete': False}}, [], scope='all')
        self.assertFalse(decision['decidable'])
        self.assertEqual(decision['notDecidable'], ['incomplete_classification'])
        self.activate()
        request = self.important_node()
        with self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, request, self.ai_approval(request, status='rejected'))
        self.assertEqual(caught.exception.code, 'APPROVAL_REJECTED')


if __name__ == '__main__':
    unittest.main()
