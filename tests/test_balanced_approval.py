"""Balanced boundaries through real compile/prepare/apply and recovery paths."""

import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from unittest.mock import patch

from test_apply_engine import ProjectCase, ROOT, engine
from inspan.core.approval import approval_requirement
from inspan.core.apply_engine import apply_changeset, prepare_apply, request_hash
from inspan.core.query import ModelQuery
from inspan.core.model_store import decode_json
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.rollback import prepare_rollback


class BalancedApprovalTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.policy()

    def policy(self, mode='balanced', **overrides):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': mode, **overrides}
        self.write('config.json', config)

    def draft_nodes(self):
        for path in (self.project / 'model/nodes').glob('*.json'):
            node = decode_json(path.read_bytes())
            node['lifecycle'] = 'draft'
            self.write(str(path.relative_to(self.project)), node)

    def create_only(self):
        self.proposal['operations'] = [self.proposal['operations'][1]]

    def update_only(self, patches=None):
        self.proposal['operations'] = [self.proposal['operations'][0]]
        self.proposal['operations'][0]['changes'] = patches or [
            {'op': 'add', 'path': '/summary', 'value': 'Additional draft explanation'},
        ]

    def require_review(self, prepared, *reasons):
        policy = prepared['approvalRequirement']
        self.assertTrue(policy['required'])
        self.assertTrue(set(reasons) <= set(policy['balancedReviewReasons']))
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.assertFalse((self.project / 'transactions').exists())

    def test_draft_create_is_automatic_and_reason_is_journaled(self):
        self.create_only()
        prepared = self.prepare()
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.assertEqual(prepared['approvalRequirement']['balancedReviewReasons'], [])
        result = apply_changeset(self.project, prepared)
        self.assertEqual(result['status'], 'applied')
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['approval'], {'status': 'not_required'})
        manifest = self.read(f'transactions/{result["transactionId"]}/manifest.json')
        self.assertIsNone(manifest['approval'])
        self.assertEqual(manifest['request']['approvalRequirement'], prepared['approvalRequirement'])
        self.assertEqual(result['validation'], {
            'structural': 'passed', 'semantic': 'unverified', 'implementation': 'unverified',
        })

    def test_additive_draft_update_without_watched_impacts_is_automatic(self):
        self.draft_nodes()
        self.update_only()
        before = self.snapshot()
        prepared = self.prepare()
        self.assertEqual(prepared['impacts'], [])
        self.assertFalse(prepared['approvalRequirement']['required'])
        result = apply_changeset(self.project, prepared)
        self.assertEqual(result['status'], 'applied')
        updated = self.read('model/nodes/n_dom_002.json')
        self.assertEqual(updated['revision'], 4)
        self.assertEqual(updated['summary'], 'Additional draft explanation')
        for path, raw in before.items():
            if path != 'model/nodes/n_dom_002.json':
                self.assertEqual((self.project / path).read_bytes(), raw)

    def test_review_approved_and_deprecated_nodes_require_approval(self):
        self.update_only()
        for lifecycle in ('review', 'approved', 'deprecated'):
            with self.subTest(lifecycle=lifecycle):
                node = self.read('model/nodes/n_dom_002.json')
                node['lifecycle'] = lifecycle
                self.write('model/nodes/n_dom_002.json', node)
                prepared = self.prepare()
                if lifecycle == 'deprecated':
                    self.assertEqual(prepared['impacts'], [])
                else:
                    # Resetting review/approval invalidates the whole design state.
                    self.assertIn('n_ux_005', {item['nodeId'] for item in prepared['impacts']})
                self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
                self.require_review(prepared, 'non_draft_node')

    def test_confirmed_relation_between_new_drafts_requires_matching_approval(self):
        self.proposal = decode_json((ROOT / 'tests/fixtures/agent-evaluation/resolved.proposal.json').read_bytes())
        link = next(op for op in self.proposal['operations'] if op['action'] == 'link_nodes')
        link['basis'] = 'user_explicit'
        prepared = self.prepare()
        self.assertEqual(prepared['impacts'], [])
        self.assertEqual(prepared['approvalRequirement']['balancedReviewReasons'], ['confirmed_relationship'])
        self.require_review(prepared, 'confirmed_relationship')
        result = self.apply(prepared)  # Synthetic approval only in this disposable fixture.
        self.assertEqual(result['status'], 'applied')
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['approval']['approvedBy'], 'test-human')

    def test_suggested_relation_still_checks_existing_endpoint_lifecycle(self):
        self.proposal['operations'] = self.proposal['operations'][1:]
        prepared = self.prepare()
        self.assertEqual(prepared['impacts'], [])
        self.assertIn('n_dom_002', prepared['approvalRequirement']['nodeIds'])
        self.require_review(prepared, 'non_draft_node')

    def test_a_suggested_relation_from_an_existing_draft_is_no_impact_ground(self):
        # A suggested Edge propagates nothing (as unlinking one): its source is no candidate.
        self.draft_nodes()
        self.proposal['operations'] = [{
            'opId': 'op_suggest_relation', 'action': 'link_nodes',
            'basis': 'inferred', 'reason': 'Proposed draft constraint',
            'from': 'n_arc_008', 'to': 'n_ux_005', 'type': 'constrained_by',
        }]
        change = self.compile()
        self.assertEqual(change['impacts'], [])
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['impacts'], [])
        edge_id = change['operations'][0]['targetId']
        self.assertEqual(prepared['impactAnalysis']['notPropagated'],
                         [{'edgeId': edge_id, 'reason': 'non_propagating_relation'}])
        self.assertFalse(prepared['approvalRequirement']['required'])

    def test_existing_draft_confirmed_relation_source_keeps_its_review_requirement(self):
        self.draft_nodes()
        self.proposal['operations'] = [{
            'opId': 'op_confirm_relation', 'action': 'link_nodes',
            'basis': 'user_explicit', 'reason': 'Confirmed draft constraint',
            'from': 'n_arc_008', 'to': 'n_ux_005', 'type': 'constrained_by',
        }]
        change = self.compile()
        change['impacts'] = []
        prepared = prepare_apply(self.project, change)
        self.assertIn('n_arc_008', {item['nodeId'] for item in prepared['impacts']})
        edge_id = change['operations'][0]['targetId']
        self.assertIn({'kind': 'relation_change', 'edgeId': edge_id, 'edgeType': 'constrained_by',
                       'direction': 'outgoing', 'change': 'create', 'toNodeId': 'n_ux_005'},
                      prepared['impactAnalysis']['causes']['n_arc_008'])
        self.require_review(prepared, 'impact_review', 'confirmed_relationship')

    def test_confirmed_dependents_cannot_be_hidden_by_missing_or_none_impacts(self):
        self.draft_nodes()
        self.update_only([{'op': 'add', 'path': '/content/states/-', 'value': 'on_hold'}])
        change = self.compile()
        for supplied in ([], [{**item, 'decision': 'none'} for item in change['impacts']]):
            with self.subTest(impacts=supplied):
                changed = deepcopy(change)
                changed['impacts'] = supplied
                prepared = prepare_apply(self.project, changed)
                self.assertIn('n_ux_005', {item['nodeId'] for item in prepared['impacts']})
                self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
                self.require_review(prepared, 'impact_review')

    def test_additional_review_is_preserved_and_none_does_not_require_review(self):
        self.draft_nodes()
        self.create_only()
        for decision in ('review', 'update', 'none'):
            with self.subTest(decision=decision):
                change = self.compile()
                change['impacts'] = [{'nodeId': 'n_dom_002', 'decision': decision}]
                prepared = prepare_apply(self.project, change)
                if decision == 'none':
                    self.assertFalse(prepared['approvalRequirement']['required'])
                else:
                    self.require_review(prepared, 'impact_review')

    def test_destructive_patch_stays_manual_when_separate_risk_requirement_is_disabled(self):
        self.policy(requiresExplicitApprovalFor=[])
        self.draft_nodes()
        self.update_only()
        for operation, destructive in (
            ({'op': 'replace', 'path': '/title', 'value': 'Replacement'}, False),
            ({'op': 'remove', 'path': '/content/rules/0'}, True),
            ({'op': 'add', 'path': '/title', 'value': 'Overwrite via add'}, False),
        ):
            with self.subTest(operation=operation):
                self.proposal['operations'][0]['changes'] = [operation]
                prepared = self.prepare()
                self.assertEqual(prepared['approvalRequirement']['explicitRiskFlags'], [])
                if destructive:
                    self.assertIn('destructive_change', prepared['approvalRequirement']['riskFlags'])
                    self.require_review(prepared, 'risky_change')
                else:
                    # A value edit is not a risk; Balanced still reviews its downstream impact.
                    self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
                    self.assertNotIn('risky_change', prepared['approvalRequirement']['balancedReviewReasons'])

    def test_suggested_edge_deletion_is_not_additive_work(self):
        self.policy(requiresExplicitApprovalFor=[])
        self.draft_nodes()
        edge = self.read('model/edges/e_001.json')
        edge['status'] = 'suggested'
        self.write('model/edges/e_001.json', edge)
        self.proposal['operations'] = [{
            'opId': 'op_remove_relation', 'action': 'unlink_nodes',
            'basis': 'user_explicit', 'reason': 'Remove a proposed relation',
            'edgeId': edge['id'], 'expectedRevision': edge['revision'],
        }]
        prepared = self.prepare()
        # Removing a suggested relation changes no dependency ground (same as the
        # Compiler), so there is no impact candidate; the deletion itself stays risky.
        self.assertEqual(prepared['impacts'], [])
        self.assertNotIn('impact_review', prepared['approvalRequirement']['balancedReviewReasons'])
        self.require_review(prepared, 'risky_change')

    def test_confirming_a_suggested_edge_is_reviewed_as_a_confirmed_relation_not_as_data_loss(self):
        self.policy(requiresExplicitApprovalFor=[])
        self.draft_nodes()
        edge = self.read('model/edges/e_001.json')
        edge['status'] = 'suggested'
        self.write('model/edges/e_001.json', edge)
        self.proposal['operations'] = [{
            'opId': 'op_confirm_relation', 'action': 'update_edge', 'edgeId': edge['id'],
            'expectedRevision': edge['revision'], 'basis': 'user_explicit', 'reason': 'Confirm the relation',
            'changes': [{'op': 'replace', 'path': '/status', 'value': 'confirmed'}],
        }]
        prepared = self.prepare()
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
        # Confirming a relation the model holds changes no Node content: only its source is a candidate
        # (confirmation_only: nothing propagates past it), reviewed as a confirmed relation.
        self.assertEqual([item['nodeId'] for item in prepared['impacts']], [edge['from']])
        self.assertEqual(prepared['impactAnalysis']['notPropagated'],
                         [{'edgeId': edge['id'], 'reason': 'confirmation_only'}])
        self.assertEqual(prepared['impactAnalysis']['seeds'], [])
        self.assertEqual(prepared['approvalRequirement']['balancedReviewReasons'],
                         ['confirmed_relationship', 'impact_review', 'relationship_update'])
        self.require_review(prepared, 'confirmed_relationship', 'relationship_update')
        # Rejecting a suggestion was never propagation ground: reviewed, not risky.
        self.proposal['operations'][0]['changes'] = [{'op': 'replace', 'path': '/status', 'value': 'rejected'}]
        self.proposal['proposalId'] += '_reject'
        prepared = self.prepare()
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
        self.require_review(prepared, 'relationship_update')
        # Un-confirming a confirmed relation removes dependency ground and stays risky.
        confirmed = self.read('model/edges/e_002.json')
        self.proposal['operations'] = [{
            'opId': 'op_unconfirm_relation', 'action': 'update_edge', 'edgeId': confirmed['id'],
            'expectedRevision': confirmed['revision'], 'basis': 'user_explicit', 'reason': 'Withdraw the relation',
            'changes': [{'op': 'replace', 'path': '/status', 'value': 'rejected'}],
        }]
        self.proposal['proposalId'] += '_unconfirm'
        prepared = self.prepare()
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], ['destructive_change'])
        self.require_review(prepared, 'risky_change', 'relationship_update')
        # The destructive operation is named, not only the risk.
        op_ids = [prepared['changeSet']['operations'][0]['id']]
        rules = {(item['rule'], item.get('reason')): item for item in prepared['approvalRequirement']['requiredBy']}
        self.assertEqual(rules[('balanced_review', 'risky_change')]['operationIds'], op_ids)
        self.policy(requiresExplicitApprovalFor=['destructive_change'])
        prepared = self.prepare()
        rules = {(item['rule'], item.get('reason')): item for item in prepared['approvalRequirement']['requiredBy']}
        self.assertEqual(rules[('explicit_risk', None)]['operationIds'], op_ids)

    def test_strict_layer_override_blocks_otherwise_automatic_work(self):
        self.policy(layerModes={'L2': 'strict'})
        self.create_only()
        prepared = self.prepare()
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.assertNotIn('balancedReviewReasons', prepared['approvalRequirement'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_autonomous_override_and_impacted_balanced_override_are_respected(self):
        self.policy(layerModes={'L1': 'autonomous'})
        self.draft_nodes()
        self.update_only()
        prepared = self.prepare()
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'autonomous')
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.assertNotIn('balancedReviewReasons', prepared['approvalRequirement'])
        self.policy('autonomous', layerModes={'L3': 'balanced'})
        self.draft_nodes()
        self.proposal['operations'][0]['changes'] = [
            {'op': 'add', 'path': '/content/states/-', 'value': 'on_hold'},
        ]
        prepared = self.prepare()
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'balanced')
        self.require_review(prepared, 'impact_review')

    def test_forged_requirement_or_reasons_cannot_bypass_reconstruction(self):
        self.update_only()
        prepared = self.prepare()
        for changes in ({'required': False}, {'balancedReviewReasons': []},
                        {'required': False, 'balancedReviewReasons': []}):
            with self.subTest(changes=changes):
                tampered = deepcopy(prepared)
                tampered['approvalRequirement'].update(changes)
                tampered['requestHash'] = request_hash(tampered)
                self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, tampered)

    def test_automatic_request_still_honors_denial_and_current_state(self):
        self.create_only()
        prepared = self.prepare()
        self.expect_error('APPROVAL_REJECTED', apply_changeset, self.project, prepared,
                          {'status': 'rejected', 'requestHash': prepared['requestHash']})
        self.policy('strict')
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared)

    def test_a_balanced_request_without_review_reasons_is_refused(self):
        self.create_only()
        current = self.prepare()
        bare = deepcopy(current)
        del bare['approvalRequirement']['balancedReviewReasons']
        bare['approvalRequirement']['required'] = True
        bare['requestHash'] = request_hash(bare)
        self.expect_error('INVALID_CONTRACT', engine.validate_contract, bare, 'prepared-apply.schema.json')
        self.expect_error('INVALID_CONTRACT', apply_changeset, self.project, bare, self.approve(bare))
        fresh = prepare_apply(self.project, bare['changeSet'])
        self.assertEqual(fresh['requestHash'], current['requestHash'])
        self.assertEqual(apply_changeset(self.project, fresh)['status'], 'applied')

    def test_automatic_apply_write_failure_restores_model_and_history(self):
        self.create_only()
        prepared = self.prepare()
        original = self.snapshot()
        write = engine.write_file
        calls = 0

        def fail_second_write(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError('injected history write failure')
            return write(*args)

        with patch.object(engine, 'write_file', side_effect=fail_second_write):
            result = apply_changeset(self.project, prepared)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(original, self.snapshot())
        manifest = self.read(f'transactions/{result["transactionId"]}/manifest.json')
        self.assertIsNone(manifest['approval'])

    def test_missing_context_and_future_operations_do_not_become_automatic(self):
        self.draft_nodes()
        query = ModelQuery(self.project)
        args = (query.config, query.nodes, {'n_dom_002'}, set())
        contextless = approval_requirement(*args)
        self.assertTrue(contextless['required'])
        self.assertIn('incomplete_context', contextless['balancedReviewReasons'])
        unknown = approval_requirement(*args, operations=[{'entity': 'node', 'action': 'split'}], impacts=[])
        self.assertTrue(unknown['required'])
        self.assertIn('unclassified_operation', unknown['balancedReviewReasons'])


class AuthoredBindingTests(ProjectCase):
    """A confirmed binding of a `basis: authored` operation is additive inside the scope Apply rebuilds from
    history (this ChangeSet's Nodes, or the committed ChangeSet `authoredFor` names). Every other review stays."""

    def setUp(self):
        super().setUp()
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'balanced'}
        self.write('config.json', config)
        for path in (self.project / 'model/nodes').glob('*.json'):
            self.write(str(path.relative_to(self.project)), {**decode_json(path.read_bytes()), 'lifecycle': 'draft'})
        self.create = self.proposal['operations'][1]  # one new L2 Node, tmp:notify_requirement
        self.steps = 0
        for name in ('app.py', 'other.py'):
            (self.project.parent / name).write_bytes(b'# written by the host\n')

    def request(self, *operations):
        """(ChangeSet, prepared request, temporary IDs) of one Proposal."""
        self.steps += 1
        change, meta = compile_proposal({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_authored_{self.steps}',
            'status': 'ready', 'summary': 'Link the code the host wrote', 'questions': [],
            'operations': list(operations)}, self.project)
        return change, prepare_apply(self.project, change), meta['temporaryIds']

    @staticmethod
    def link(node, status='confirmed'):
        return {'nodeId': node, 'relation': 'implements', 'status': status, 'reason': 'Builds it'}

    def file(self, node, basis='authored', status='confirmed', path='app.py', **fields):
        return {'opId': 'op_file', 'action': 'create_artifact', 'basis': basis, 'reason': 'Wrote it for this Node',
                'tempId': 'tmp:file', 'artifact': {'path': path, 'bindings': [self.link(node, status)]}, **fields}

    def edit(self, artifact_id, changes, basis='authored', **fields):
        return {'opId': 'op_edit', 'action': 'update_artifact', 'basis': basis, 'reason': 'Wrote it for this Node',
                'artifactId': artifact_id, 'changes': changes, **fields,
                'expectedRevision': ModelQuery(self.project).get_artifact(artifact_id)['revision']}

    def additive(self, prepared):
        policy = prepared['approvalRequirement']
        self.assertEqual((policy['required'], policy['balancedReviewReasons'], policy['requiredBy']), (False, [], []))
        result = apply_changeset(self.project, prepared)
        self.assertEqual(result['status'], 'applied')
        return result

    def reviewed(self, prepared, reason, said=None):
        policy = prepared['approvalRequirement']
        self.assertTrue(policy['required'])
        self.assertIn(reason, policy['balancedReviewReasons'])
        if said is not None:
            [rule] = [rule for rule in policy['requiredBy'] if rule.get('reason') == reason]
            self.assertIn(said, rule['message'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def designed(self):
        """One applied design ChangeSet that creates a draft Node: (ChangeSet ID, Node ID)."""
        change, prepared, ids = self.request(self.create)
        self.additive(prepared)
        return change['id'], ids[self.create['tempId']]

    def test_a_binding_to_a_node_of_its_own_change_set_is_applied_without_approval(self):
        change, prepared, ids = self.request(self.create, self.file(self.create['tempId']))
        result = self.additive(prepared)
        artifact = ModelQuery(self.project).get_artifact(ids['tmp:file'])
        self.assertEqual(artifact['bindings'], [self.link(ids[self.create['tempId']])])
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['approval'], {'status': 'not_required'})
        # The record says why no person saw the confirmed binding.
        self.assertEqual([op.get('authoredFor') for op in history['operations']], [None, {'changeSetId': None}])
        # The same binding on any other basis is still reviewed like a confirmed Edge.
        _, prepared, _ = self.request({**self.create, 'tempId': 'tmp:second', 'opId': 'op_second'},
                                      self.file('tmp:second', basis='user_explicit', path='other.py'))
        self.reviewed(prepared, 'artifact_change', 'adds a confirmed binding')
        # Rolling the ChangeSet back removes the registration with its Node, like any other.
        rollback = prepare_rollback(self.project, result['changeSetId'], 'Undo the feature')
        apply_changeset(self.project, rollback, self.approve(rollback))
        self.assertEqual(ModelQuery(self.project).get_artifacts(), [])

    def test_a_binding_for_a_committed_change_set_and_confirming_a_suggestion_are_additive(self):
        change_id, node = self.designed()
        _, prepared, ids = self.request(self.file(node, forChangeSet=change_id))
        self.additive(prepared)
        self.assertEqual(ModelQuery(self.project).get_artifact(ids['tmp:file'])['bindings'], [self.link(node)])
        # A suggested binding of a registered file is confirmed the same way.
        _, prepared, ids = self.request(self.file(node, basis='inferred', path='other.py'))
        self.additive(prepared)
        other = ids['tmp:file']
        self.assertEqual(ModelQuery(self.project).get_artifact(other)['bindings'][0]['status'], 'suggested')
        confirmed = {**self.link(node), 'reason': 'Read and confirmed'}
        confirm = [{'op': 'replace', 'path': '/bindings/0', 'value': confirmed}]
        _, prepared, _ = self.request(self.edit(other, confirm, basis='user_explicit'))
        self.reviewed(prepared, 'artifact_change', 'changes or removes an existing binding')
        _, prepared, _ = self.request(self.edit(other, confirm, forChangeSet=change_id))
        self.additive(prepared)
        self.assertEqual(ModelQuery(self.project).get_artifact(other)['bindings'], [confirmed])

    def test_a_node_that_is_not_draft_and_other_artifact_changes_are_still_reviewed(self):
        change_id, node = self.designed()
        _, prepared, ids = self.request(self.file(node, status='suggested', forChangeSet=change_id))
        self.additive(prepared)
        artifact = ids['tmp:file']
        confirm = {'op': 'replace', 'path': '/bindings/0/status', 'value': 'confirmed'}
        for label, change in (
            ('moves the file', {'op': 'replace', 'path': '/path', 'value': 'other.py'}),
            ('sets a condition', {'op': 'add', 'path': '/condition', 'value': {'state': 'dead', 'reason': 'Unused'}}),
        ):
            with self.subTest(label):
                _, prepared, _ = self.request(self.edit(artifact, [change, confirm], forChangeSet=change_id))
                self.reviewed(prepared, 'artifact_change')
        record = self.read(f'model/nodes/{node}.json')
        self.write(f'model/nodes/{node}.json', {**record, 'lifecycle': 'review'})
        _, prepared, _ = self.request(self.file(node, path='other.py', forChangeSet=change_id))
        self.assertEqual(prepared['approvalRequirement']['balancedReviewReasons'], ['non_draft_node'])
        self.reviewed(prepared, 'non_draft_node')

    def strict(self, prepared):
        policy = prepared['approvalRequirement']
        self.assertTrue(policy['required'])
        self.assertIn('strict_mode', [rule['rule'] for rule in policy['requiredBy']])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_an_unchanged_strict_layer_binding_does_not_make_a_binding_only_edit_strict(self):
        config = self.read('config.json')
        config['approval']['layerModes'] = {'L1': 'strict'}
        self.write('config.json', config)
        # app.py implements the strict-layer (L1) Node n_dom_002: a person approved that registration.
        _, prepared, ids = self.request(self.file('n_dom_002', basis='user_explicit'))
        self.strict(prepared)
        apply_changeset(self.project, prepared, self.approve(prepared))
        artifact = ids['tmp:file']
        change_id, node = self.designed()
        # Binding the same file to a draft Node of a committed ChangeSet changes only that binding: the L1 binding
        # it keeps brings no strict layer in, so the authored binding is additive.
        added = {'op': 'add', 'path': '/bindings/-', 'value': self.link(node)}
        _, prepared, _ = self.request(self.edit(artifact, [added], forChangeSet=change_id))
        self.additive(prepared)
        self.assertEqual(ModelQuery(self.project).get_artifact(artifact)['bindings'],
                         [self.link('n_dom_002'), self.link(node)])
        # Adding, changing or removing a binding to the L1 Node, moving the file and deleting it stay strict.
        for label, operation in (
            ('adds an L1 binding', self.edit(artifact, [{'op': 'add', 'path': '/bindings/-', 'value': {
                **self.link('n_dom_002'), 'relation': 'verifies'}}], basis='user_explicit')),
            ('changes the L1 binding', self.edit(artifact, [
                {'op': 'replace', 'path': '/bindings/0/reason', 'value': 'Builds the hold rule'}], basis='user_explicit')),
            ('removes the L1 binding', self.edit(artifact, [{'op': 'remove', 'path': '/bindings/0'}])),
            ('moves the file', self.edit(artifact, [{'op': 'replace', 'path': '/path', 'value': 'other.py'}],
                                         forChangeSet=change_id)),
            ('deletes the file', {'opId': 'op_drop', 'action': 'delete_artifact', 'basis': 'user_explicit',
                                  'reason': 'Gone', 'artifactId': artifact,
                                  'expectedRevision': ModelQuery(self.project).get_artifact(artifact)['revision']}),
        ):
            with self.subTest(label):
                _, prepared, _ = self.request(operation)
                self.strict(prepared)

    def test_a_test_unit_rename_is_a_unit_change(self):
        """Core cannot see from the JSON that the file renamed the test with the same body, so renaming a test unit
        is a unit change: Balanced reviews it, and a strict-layer binding to it asks for approval. A rename must not
        point a verifies unit at another test without approval (inspan finish puts the renames it reads from the text
        on this same approval path)."""
        test = {**self.file('n_dom_002', basis='user_explicit'),
                'artifact': {'path': 'app.py', 'units': [{'tempId': 'tmp:hold', 'kind': 'test', 'name': 'test_hold'}],
                             'bindings': [{**self.link('n_dom_002'), 'relation': 'verifies', 'unitId': 'tmp:hold'}]}}
        _, prepared, ids = self.request(test)
        apply_changeset(self.project, prepared, self.approve(prepared))
        artifact = ids['tmp:file']
        rename = [{'op': 'replace', 'path': '/units/0/name', 'value': 'test_noop'}]
        _, prepared, _ = self.request(self.edit(artifact, rename, basis='user_explicit'))
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], ['n_dom_002'])
        self.reviewed(prepared, 'artifact_change', 'changes or removes a declared unit')
        config = self.read('config.json')
        config['approval']['layerModes'] = {'L1': 'strict'}
        self.write('config.json', config)
        _, prepared, _ = self.request(self.edit(artifact, rename, basis='inferred'))
        self.strict(prepared)
        self.assertEqual(ModelQuery(self.project).get_artifact(artifact)['units'][0]['name'], 'test_hold')

    def test_apply_rebuilds_the_scope_and_trusts_no_authored_for_of_the_caller(self):
        change_id, node = self.designed()
        # An inferred binding edited to confirmed in the plan is a confirmed binding without a scope.
        change, _, _ = self.request(self.file('n_feat_012', basis='inferred'))
        change['operations'][0]['data']['bindings'][0]['status'] = 'confirmed'
        self.reviewed(prepare_apply(self.project, change), 'artifact_change', 'adds a confirmed binding')
        # Claiming a scope the history does not give changes nothing: this ChangeSet, a ChangeSet that changed
        # another Node, and one that was never recorded.
        for claimed in (None, change_id, 'chg_never_recorded'):
            with self.subTest(authoredFor=claimed):
                forged = deepcopy(change)
                forged['operations'][0]['authoredFor'] = {'changeSetId': claimed}
                self.reviewed(prepare_apply(self.project, forged), 'artifact_change',
                              'outside the scope of its authoredFor')
        # authoredFor belongs to an Artifact create or update.
        marked, _, _ = self.request({**self.create, 'tempId': 'tmp:marked', 'opId': 'op_marked'})
        marked['operations'][0]['authoredFor'] = {'changeSetId': None}
        self.expect_error('INVALID_CHANGESET', prepare_apply, self.project, marked)
        # A scope that held at compile is gone once its ChangeSet is reverted: the same plan is then reviewed.
        edit = deepcopy(self.proposal['operations'][0])
        edit['changes'] = [{'op': 'add', 'path': '/summary', 'value': 'Additional draft explanation'}]
        design, prepared, _ = self.request(edit)
        self.additive(prepared)
        change, prepared, _ = self.request(self.file('n_dom_002', path='other.py', forChangeSet=design['id']))
        self.assertFalse(prepared['approvalRequirement']['required'])
        rollback = prepare_rollback(self.project, design['id'], 'Undo the design change')
        apply_changeset(self.project, rollback, self.approve(rollback))
        self.reviewed(prepare_apply(self.project, change), 'artifact_change', 'outside the scope of its authoredFor')

    def test_the_policy_function_needs_the_operation_and_the_rebuilt_scope(self):
        query = ModelQuery(self.project)
        bound = {'id': 'a_x', 'path': 'app.py', 'revision': 1, 'bindings': [self.link('n_feat_012')]}
        op = {'id': 'op_a', 'entity': 'artifact', 'action': 'create', 'targetId': 'a_x', 'data': bound,
              'authoredFor': {'changeSetId': None}}

        def reasons(operation, **context):
            return approval_requirement({'approval': {'defaultMode': 'balanced'}}, query.nodes, {'n_feat_012'}, set(),
                                        operations=[operation], impacts=[], effects=[(operation, None, bound)],
                                        **context)['balancedReviewReasons']
        self.assertEqual(reasons(op, authored_scopes={'op_a': {'n_feat_012'}}), [])
        self.assertEqual(reasons(op), ['artifact_change'])  # a caller without the scope stays conservative
        self.assertEqual(reasons(op, authored_scopes={'op_a': {'n_dom_002'}}), ['artifact_change'])
        self.assertEqual(reasons(op, authored_scopes={'op_other': {'n_feat_012'}}), ['artifact_change'])
        unmarked = {key: value for key, value in op.items() if key != 'authoredFor'}
        self.assertEqual(reasons(unmarked, authored_scopes={'op_a': {'n_feat_012'}}), ['artifact_change'])

    def test_the_artifact_reason_keeps_the_sentence_that_prepared_requests_carry(self):
        # requiredBy is part of a prepared request, and so of its requestHash: a reworded reason refuses every
        # request that was prepared and approved before the upgrade (PRECONDITION_CONFLICT). The operation's `why` says
        # what an authored operation may add; the sentence of the reason stays.
        _, prepared, _ = self.request(self.file('n_feat_012', basis='user_explicit'))
        [rule] = [rule for rule in prepared['approvalRequirement']['requiredBy'] if rule.get('reason') == 'artifact_change']
        self.assertEqual(rule['message'], 'Balanced: changes file tracking in a way that is not additive '
                                          'suggested-only work (adds a confirmed binding, reviewed like a confirmed Edge)')
