"""User-selected operations add approval; they never authorize an exemption.

Validated before/after effects -> detected operations -> old policy OR extra rule
     -> one requestHash-bound approval -> shared transaction/history/recovery.

Tests use synthetic approvals and temporary stores. In particular, compensation
and irreversible erasure must not bypass a rule by using a different entry point.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from unittest.mock import patch

from test_config_transactions import ConfigProjectCase
from test_restructuring import RestructuringCase
from test_apply_engine import engine
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction, request_hash
from inspan.core.approval import approval_requirement, classify_operations, weakens_approval
from inspan.core.artifact_model import artifact_policy_nodes
from inspan.core.query import ModelQuery
from inspan.core.erasure import get_erasure_status, prepare_erasure
from inspan.core.history import HistoryQuery
from inspan.core.model_store import pending_transactions
from inspan.core.node_trash import prepare_node_deletion, prepare_node_restore
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_project

FIELD = 'requiresExplicitApprovalForOperations'


class OperationApprovalCase(ConfigProjectCase):
    def setUp(self):
        super().setUp()
        self.sequence = 0
        self.configure([])

    def configure(self, selected, mode='autonomous', **options):
        self.policy(mode, **{'requiresExplicitApprovalFor': [], FIELD: selected, **options})

    def plan(self, operations):
        self.sequence += 1
        return self.compile(self.proposal_with(operations, f'operations_{self.sequence}'))

    def request(self, operations):
        return prepare_apply(self.project, self.plan(operations))

    def link(self, basis='user_explicit', source='n_product', target='n_architecture'):
        return {**self.operation('link_nodes', **{'from': source, 'to': target, 'type': 'depends_on'}), 'basis': basis}

    def update_edge(self, changes):
        return self.operation('update_edge', edgeId='e_consumer', expectedRevision=1, changes=changes)

    def assert_rule(self, request, detected, matched, required=True):
        requirement = request['approvalRequirement']
        self.assertEqual(requirement['operationReview'], {
            'detected': sorted(detected), 'matched': sorted(matched), 'contextComplete': True})
        self.assertEqual(requirement['required'], required)
        if required:
            self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, request)


class OperationApprovalTests(OperationApprovalCase):
    def test_absent_and_empty_selection_preserve_existing_requirements_and_old_requests(self):
        self.policy('autonomous', requiresExplicitApprovalFor=[])
        change = self.plan([self.node_create()])
        with patch.object(engine, 'classify_operations', return_value=None):
            old = prepare_apply(self.project, change)
        self.assertEqual(old, prepare_apply(self.project, change))
        self.assertNotIn('operationReview', old['approvalRequirement'])
        self.configure([])
        empty = prepare_apply(self.project, change)
        self.assertEqual(empty['approvalRequirement'], old['approvalRequirement'])
        self.assertEqual(apply_changeset(self.project, empty)['status'], 'applied')

    def test_unknown_duplicate_mode_or_wildcard_selection_is_rejected_by_both_entry_points(self):
        for value in (['invented'], ['edge.*'], ['auto'], ['node.update', 'node.update'],
                      {'edge.confirm': 'strict'}, None, True, 'node.update'):
            with self.subTest(value=value):
                self.assert_bad_patch([{'op': 'add', 'path': '/approval/' + FIELD, 'value': value}], 'INVALID_ENTITY')

    def test_selected_node_create_requires_one_approval_and_records_the_reason(self):
        self.configure(['node.create'], mode='strict')
        request = self.request([self.node_create()])
        self.assert_rule(request, ['node.create'], ['node.create'])
        result = self.apply(request)
        trace = HistoryQuery(self.project).trace(result['changeSetId'])
        self.assertEqual(trace['approvalRequirement'], request['approvalRequirement'])
        self.assertEqual(trace['changeSet']['approval']['status'], 'approved')
        self.assertEqual(len(list((self.project / 'transactions').iterdir())), 1)
        self.assertEqual(trace['changeSet']['validation']['status'], 'unverified')

    def test_unselected_additive_work_remains_automatic_under_balanced(self):
        self.configure(['edge.confirm'], mode='balanced')
        request = self.request([self.node_create()])
        self.assert_rule(request, ['node.create'], [], required=False)
        self.assertEqual(request['approvalRequirement']['balancedReviewReasons'], [])
        self.assertEqual(apply_changeset(self.project, request)['status'], 'applied')

    def test_extra_rule_can_require_approval_without_changing_the_effective_mode(self):
        for mode in ('balanced', 'autonomous'):
            with self.subTest(mode=mode):
                self.configure(['node.create'], mode=mode)
                request = self.request([self.node_create()])
                self.assertEqual(request['approvalRequirement']['effectiveMode'], mode)
                self.assert_rule(request, ['node.create'], ['node.create'])

    def test_unmatched_rule_never_weakens_layer_or_risk_requirements(self):
        # A strict layer still gates a harmless reason edit; the risk rule still gates a
        # genuinely destructive update (un-confirming a confirmed relation).
        for options, changes in (
            ({'layerModes': {'L0': 'strict'}}, [{'op': 'replace', 'path': '/reason', 'value': 'Changed reason'}]),
            ({'requiresExplicitApprovalFor': ['destructive_change']}, [{'op': 'replace', 'path': '/status', 'value': 'rejected'}]),
        ):
            with self.subTest(options=options):
                self.configure(['node.create'], **options)
                request = self.request([self.update_edge(changes)])
                self.assert_rule(request, ['edge.update'], [])

    def test_confirmation_includes_new_confirmed_edges_but_not_inferred_suggestions(self):
        self.configure(['edge.confirm'])
        for basis in ('inferred', 'source_explicit', 'user_explicit'):
            with self.subTest(basis=basis):
                confirmed = basis != 'inferred'
                request = self.request([self.link(basis)])
                self.assert_rule(request, ['edge.create', 'edge.confirm'] if confirmed else ['edge.create'],
                                 ['edge.confirm'] if confirmed else [], required=confirmed)

    def test_edge_creation_rule_also_reviews_suggested_links(self):
        self.configure(['edge.create'])
        request = self.request([self.link('inferred')])
        self.assert_rule(request, ['edge.create'], ['edge.create'])

    def test_confirmation_uses_before_and_final_status_not_patch_spelling(self):
        self.configure(['edge.confirm'])
        for status in ('suggested', 'rejected', 'confirmed'):
            with self.subTest(status=status):
                edge = self.read('model/edges/e_consumer.json'); edge['status'] = status
                self.write('model/edges/e_consumer.json', edge)
                request = self.request([self.update_edge([
                    {'op': 'remove', 'path': '/status'}, {'op': 'add', 'path': '/status', 'value': 'confirmed'}])])
                confirmed = status != 'confirmed'
                self.assert_rule(request, ['edge.update', 'edge.confirm'] if confirmed else ['edge.update'],
                                 ['edge.confirm'] if confirmed else [], required=confirmed)

    def test_confirmation_is_not_a_destructive_risk_and_is_gated_only_by_its_own_rule(self):
        # Default explicit risks apply (not the [] that configure() sets): confirming
        # a suggested relation must auto-apply under Autonomous unless edge.confirm is selected.
        edge = self.read('model/edges/e_consumer.json'); edge['status'] = 'suggested'
        self.write('model/edges/e_consumer.json', edge)
        confirm = [{'op': 'replace', 'path': '/status', 'value': 'confirmed'}]
        self.policy('autonomous', **{FIELD: []})
        request = self.request([self.update_edge(confirm)])
        self.assertEqual(request['approvalRequirement']['riskFlags'], [])
        self.assertFalse(request['approvalRequirement']['required'])
        self.policy('autonomous', **{FIELD: ['edge.confirm']})
        request = self.request([self.update_edge(confirm)])
        self.assert_rule(request, ['edge.update', 'edge.confirm'], ['edge.confirm'])
        self.assertEqual(request['approvalRequirement']['riskFlags'], [])
        # Rejecting a suggestion is not data loss either; un-confirming a confirmed relation is.
        self.policy('autonomous', **{FIELD: []})
        request = self.request([self.update_edge([{'op': 'replace', 'path': '/status', 'value': 'rejected'}])])
        self.assertEqual(request['approvalRequirement']['riskFlags'], [])
        self.assertFalse(request['approvalRequirement']['required'])
        edge['status'] = 'confirmed'
        self.write('model/edges/e_consumer.json', edge)
        request = self.request([self.update_edge([{'op': 'replace', 'path': '/status', 'value': 'rejected'}])])
        self.assertEqual(request['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])
        self.assertTrue(request['approvalRequirement']['required'])

    def test_transient_confirmation_is_not_a_committed_confirmation(self):
        self.configure(['edge.confirm'])
        edge = self.read('model/edges/e_consumer.json'); edge['status'] = 'suggested'
        self.write('model/edges/e_consumer.json', edge)
        request = self.request([self.update_edge([
            {'op': 'replace', 'path': '/status', 'value': 'confirmed'},
            {'op': 'replace', 'path': '/status', 'value': 'suggested'}])])
        self.assert_rule(request, ['edge.update'], [], required=False)

    def test_existing_confirmed_edge_changes_still_match_update_and_delete_rules(self):
        self.configure(['edge.update', 'edge.delete'])
        for operation, detected in (
            (self.update_edge([{'op': 'add', 'path': '/watchPaths', 'value': ['/content/description']}]), ['edge.update']),
            (self.operation('unlink_nodes', edgeId='e_consumer', expectedRevision=1), ['edge.delete']),
        ):
            with self.subTest(detected=detected):
                self.assert_rule(self.request([operation]), detected, detected)

    def test_explicit_transition_and_content_invalidation_have_distinct_rules(self):
        self.configure(['node.transition'])
        request = self.request([self.operation('transition_node', nodeId='n_unrelated', expectedRevision=1,
                                               fromLifecycle='draft', toLifecycle='review')])
        self.assert_rule(request, ['node.transition'], ['node.transition'])
        node = self.read('model/nodes/n_unrelated.json'); node['lifecycle'] = 'approved'
        self.write('model/nodes/n_unrelated.json', node)
        request = self.request([self.operation('update_node', nodeId='n_unrelated', expectedRevision=1,
            changes=[{'op': 'add', 'path': '/content/rule', 'value': 'New rule'}])])
        self.assert_rule(request, ['node.update'], [], required=False)
        self.assertEqual(request['lifecycleChanges'][0]['to'], 'draft')

    def test_node_update_rule_covers_additive_content_and_does_not_rewrite_other_nodes(self):
        self.configure(['node.update'])
        before = self.snapshot()
        request = self.request([self.operation('update_node', nodeId='n_unrelated', expectedRevision=1,
            changes=[{'op': 'add', 'path': '/content/rule', 'value': 'New rule'}])])
        self.assert_rule(request, ['node.update'], ['node.update'])
        self.apply(request)
        for path, raw in before.items():
            if path.startswith('model/') and path != 'model/nodes/n_unrelated.json':
                self.assertEqual((self.project / path).read_bytes(), raw)
        self.assertEqual(self.app.read_bytes(), b'# unrelated application\n')

    def test_trash_delete_and_restore_have_distinct_rules_and_hide_internal_trash_operations(self):
        self.configure(['node.delete', 'node.restore'])
        deletion = prepare_node_deletion(self.project, 'n_unrelated')
        self.assert_rule(deletion, ['node.delete'], ['node.delete'])
        self.apply(deletion)
        entry = ModelQuery(self.project).get_trash()[0]
        restoration = prepare_node_restore(self.project, entry['id'])
        self.assert_rule(restoration, ['node.restore'], ['node.restore'])
        self.apply(restoration)
        self.assertEqual(ModelQuery(self.project).get_node('n_unrelated')['revision'], 2)

    def test_view_and_artifact_edits_use_the_same_additional_policy(self):
        self.write('model/artifacts/a_fixture.json', {'schemaVersion': '0.0.1', 'id': 'a_fixture', 'revision': 1,
            'path': 'app.py', 'bindings': [{'nodeId': 'n_product', 'relation': 'implements',
                                          'status': 'confirmed', 'reason': 'Fixture'}]})
        operations = [
            ('view.create', self.create()),
            ('view.update', self.operation('update_view', viewId='v_overview', expectedRevision=1,
                 changes=[{'op': 'replace', 'path': '/title', 'value': 'Changed view'}])),
            ('view.delete', self.delete()),
            ('artifact.create', self.operation('create_artifact', tempId='tmp:another', artifact={
                'path': 'another.py', 'bindings': [{'nodeId': 'n_product', 'relation': 'verifies',
                                                   'status': 'suggested', 'reason': 'Fixture'}]})),
            ('artifact.update', self.operation('update_artifact', artifactId='a_fixture', expectedRevision=1,
                 changes=[{'op': 'replace', 'path': '/bindings/0/relation', 'value': 'verifies'}])),
            ('artifact.delete', self.operation('delete_artifact', artifactId='a_fixture', expectedRevision=1)),
        ]
        for label, operation in operations:
            with self.subTest(label=label):
                self.configure([label])
                self.assert_rule(self.request([operation]), [label], [label])

    def test_a_binding_only_update_brings_only_its_changed_bindings_into_policy(self):
        def link(node, relation='implements'):
            return {'nodeId': node, 'relation': relation, 'status': 'confirmed', 'reason': 'Fixture'}
        before = {'id': 'a_x', 'path': 'app.py', 'revision': 1, 'bindings': [link('n_product')]}
        added = {**before, 'revision': 2, 'bindings': [link('n_product'), link('n_architecture')]}
        self.assertEqual(artifact_policy_nodes(before, added), {'n_architecture'})
        self.assertEqual(artifact_policy_nodes(added, before), {'n_architecture'})
        changed = {**before, 'bindings': [link('n_product', 'verifies')]}
        self.assertEqual(artifact_policy_nodes(before, changed), {'n_product'})
        self.assertEqual(artifact_policy_nodes(before, {**before, 'revision': 2}), set())
        # Any unit change, a test unit renamed included (Core cannot see the file renamed the test), is not binding-only.
        tested = {**before, 'units': [{'id': 'u_test', 'kind': 'test', 'name': 'test_a'},
                                      {'id': 'u_sym', 'kind': 'symbol', 'name': 'a'}]}
        self.assertEqual(artifact_policy_nodes(tested, {**tested, 'units': [
            {'id': 'u_test', 'kind': 'test', 'name': 'test_b'}, tested['units'][1]]}), {'n_product'})
        self.assertEqual(artifact_policy_nodes(tested, {**tested, 'units': [
            tested['units'][0], {'id': 'u_sym', 'kind': 'symbol', 'name': 'b'}]}), {'n_product'})
        self.assertEqual(artifact_policy_nodes(tested, {**tested, 'units': tested['units'][1:]}), {'n_product'})
        # Any other edit, a create and a delete bring in every Node either version binds.
        moved = {**added, 'path': 'other.py'}
        self.assertEqual(artifact_policy_nodes(before, moved), {'n_product', 'n_architecture'})
        dead = {**before, 'condition': {'state': 'dead', 'reason': 'Unused'}}
        self.assertEqual(artifact_policy_nodes(before, dead), {'n_product'})
        self.assertEqual(artifact_policy_nodes(None, added), {'n_product', 'n_architecture'})
        self.assertEqual(artifact_policy_nodes(added, None), {'n_product', 'n_architecture'})

    def test_an_authored_binding_is_additive_under_balanced_until_its_operation_type_is_selected(self):
        # self.app is app.py: the file the host wrote for the new Node of the same Proposal.
        operations = [self.node_create(), {**self.operation('create_artifact', tempId='tmp:file', artifact={
            'path': 'app.py', 'bindings': [{'nodeId': 'tmp:new_rule', 'relation': 'implements',
                                           'status': 'confirmed', 'reason': 'Written for it'}]}), 'basis': 'authored'}]
        detected = ['artifact.create', 'node.create']
        self.configure(['edge.confirm'], mode='balanced')
        request = self.request(operations)
        self.assert_rule(request, detected, [], required=False)
        self.assertEqual(request['approvalRequirement']['balancedReviewReasons'], [])
        # The project asks to see every registration: the additive binding is reviewed for that rule alone.
        for selected in (['artifact.create'], ['node.create', 'artifact.create']):
            with self.subTest(selected=selected):
                self.configure(selected, mode='balanced')
                request = self.request(operations)
                self.assert_rule(request, detected, selected)
                self.assertEqual(request['approvalRequirement']['balancedReviewReasons'], [])
                self.assertEqual([rule['rule'] for rule in request['approvalRequirement']['requiredBy']],
                                 ['operation_review'])
        # Strict is not relaxed either.
        self.configure([], mode='strict')
        self.assertTrue(self.request(operations)['approvalRequirement']['required'])

    def test_config_cannot_remove_its_own_additional_requirement_or_bundled_confirmation(self):
        self.configure(['config.update', 'edge.confirm'])
        request = self.request([
            self.config_update([{'op': 'remove', 'path': '/approval/' + FIELD}]), self.link()])
        self.assert_rule(request, ['config.update', 'edge.create', 'edge.confirm'], ['config.update', 'edge.confirm'])
        self.assertIn('destructive_change', request['approvalRequirement']['riskFlags'])
        self.apply(request)
        self.assertNotIn(FIELD, self.read('config.json')['approval'])

    def test_new_additional_rule_starts_on_the_next_transaction(self):
        request = self.request([
            self.config_update([{'op': 'add', 'path': '/approval/' + FIELD, 'value': ['edge.confirm']}]), self.link()])
        self.assertNotIn('operationReview', request['approvalRequirement'])
        self.assertFalse(request['approvalRequirement']['required'])
        apply_changeset(self.project, request)
        later = self.request([self.link(source='n_unrelated')])
        self.assert_rule(later, ['edge.create', 'edge.confirm'], ['edge.confirm'])

    def test_all_forms_of_rule_removal_are_detected_as_policy_weakening(self):
        self.configure(['node.create', 'edge.confirm'])
        before = self.read('config.json')
        for value in (None, [], ['node.create'], ['edge.confirm', 'edge.update']):
            with self.subTest(value=value):
                after = deepcopy(before)
                if value is None: after['approval'].pop(FIELD)
                else: after['approval'][FIELD] = value
                self.assertTrue(weakens_approval(before, after))
        after = deepcopy(before); after['approval'][FIELD].append('node.restore')
        self.assertFalse(weakens_approval(before, after))
        self.configure(['node.create'], requiresExplicitApprovalFor=['destructive_change'])
        request = self.request([self.config_update([{'op': 'replace', 'path': '/approval', 'value': {
            'defaultMode': 'autonomous', 'requiresExplicitApprovalFor': []}}])])
        self.assert_rule(request, ['config.update'], [])
        self.assertEqual(request['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])

    def test_removal_alone_uses_old_policy_without_inventing_an_unconfigured_gate(self):
        self.configure(['edge.confirm'])  # User explicitly disabled the separate destructive-risk gate.
        request = self.request([self.config_update([{'op': 'remove', 'path': '/approval/' + FIELD}])])
        # No operation rule matches, but dropping an explicit operation type weakens the policy: a person approves
        # it at a terminal whatever the policy says (humanTerminal), so it is required even here.
        self.assert_rule(request, ['config.update'], [], required=True)
        self.assertIn('destructive_change', request['approvalRequirement']['riskFlags'])
        self.assertEqual(request['approvalRequirement']['humanTerminal'], ['approval.policy'])
        for via in ({}, {'approvedVia': 'non_interactive'}, {'approvedVia': 'gui'}):
            approval = {'status': 'approved', 'requestHash': request['requestHash'], 'approvedBy': 'test-human',
                        'approvedAt': '2026-10-20T12:00:00Z', **via}
            self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, request, approval)
        approval = {'status': 'approved', 'requestHash': request['requestHash'], 'approvedBy': 'test-human',
                    'approvedAt': '2026-10-20T12:00:00Z', 'approvedVia': 'interactive_tty'}
        self.assertEqual(apply_changeset(self.project, request, approval)['status'], 'applied')

    def test_reordered_operations_produce_the_same_policy(self):
        self.configure(['config.update', 'node.create', 'edge.confirm'])
        change = self.plan([self.config_update(), self.node_create(), self.link()])
        first = prepare_apply(self.project, change)
        change['operations'].reverse()
        second = prepare_apply(self.project, change)
        self.assertEqual(first['approvalRequirement'], second['approvalRequirement'])

    def test_missing_or_unknown_classification_never_allows_new_policy_automatically(self):
        self.configure(['edge.confirm'])
        query = ModelQuery(self.project)
        for types in (None, {'future.operation'}):
            with self.subTest(types=types):
                result = approval_requirement(query.config, query.nodes, {'n_product'}, set(),
                                              operations=[], impacts=[], operation_types=types)
                self.assertTrue(result['required'])
                self.assertFalse(result['operationReview']['contextComplete'])
                self.assertEqual(result['operationReview']['matched'], [])
        self.assertIsNone(classify_operations([]))
        self.assertIsNone(classify_operations([({'entity': 'node', 'action': 'unknown'}, None, None)]))

    def test_forged_or_omitted_policy_evidence_does_not_bypass_reconstruction(self):
        self.configure(['node.create'])
        request = self.request([self.node_create()])
        for field in ('required', 'matched', 'detected', 'omit'):
            with self.subTest(field=field):
                forged = deepcopy(request)
                if field == 'omit': forged['approvalRequirement'].pop('operationReview')
                elif field == 'required': forged['approvalRequirement']['required'] = False
                else: forged['approvalRequirement']['operationReview'][field] = []
                forged['requestHash'] = request_hash(forged)
                self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, forged)
        change = deepcopy(request['changeSet']); change['approval'] = {'status': 'not_required'}
        direct = prepare_apply(self.project, change)
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, direct)

    def test_denial_and_changed_configuration_invalidate_old_approval(self):
        self.configure(['node.create'])
        change = self.plan([self.node_create()]); request = prepare_apply(self.project, change)
        self.expect_error('APPROVAL_REJECTED', apply_changeset, self.project, request,
                          {'status': 'rejected', 'requestHash': request['requestHash']})
        approval = self.approve(request)
        self.configure([])
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, request, approval)
        fresh = prepare_apply(self.project, change)
        self.expect_error('APPROVAL_CONFLICT', apply_changeset, self.project, fresh, approval)

    def test_confirmation_cannot_be_bypassed_by_rollback_restoring_an_edge(self):
        self.configure([])
        removal = self.request([self.operation('unlink_nodes', edgeId='e_consumer', expectedRevision=1)])
        apply_changeset(self.project, removal)
        self.configure(['edge.confirm'])
        inverse = prepare_rollback(self.project, removal['changeSet']['id'], 'Restore the dependency')
        self.assert_rule(inverse, ['rollback', 'edge.create', 'edge.confirm'], ['edge.confirm'])
        self.apply(inverse)
        self.assertEqual(ModelQuery(self.project).edges['e_consumer']['status'], 'confirmed')

    def test_rollback_updates_existing_edges_and_reconfirmation_matches_current_status(self):
        self.configure([])
        changed = self.request([self.update_edge([{'op': 'replace', 'path': '/status', 'value': 'suggested'}])])
        apply_changeset(self.project, changed)
        self.configure(['edge.confirm', 'edge.update'])
        inverse = prepare_rollback(self.project, changed['changeSet']['id'], 'Restore confirmed dependency')
        self.assert_rule(inverse, ['rollback', 'edge.update', 'edge.confirm'], ['edge.update', 'edge.confirm'])

    def test_rollback_of_node_edit_matches_restore_update_and_rollback(self):
        self.configure([])
        changed = self.request([self.operation('update_node', nodeId='n_unrelated', expectedRevision=1,
            changes=[{'op': 'add', 'path': '/content/rule', 'value': 'New rule'}])])
        apply_changeset(self.project, changed)
        self.configure(['node.update', 'node.restore', 'rollback'])
        inverse = prepare_rollback(self.project, changed['changeSet']['id'], 'Restore original responsibility')
        self.assert_rule(inverse, ['rollback', 'node.restore', 'node.update'], ['rollback', 'node.restore', 'node.update'])

    def test_config_rollback_cannot_restore_an_older_approval_policy_without_current_gate(self):
        self.configure([])
        changed = self.request([self.config_update([{'op': 'add', 'path': '/approval/' + FIELD,
                                                   'value': ['config.update']}])])
        apply_changeset(self.project, changed)
        inverse = prepare_rollback(self.project, changed['changeSet']['id'], 'Restore older settings')
        self.assert_rule(inverse, ['rollback', 'config.update'], ['config.update'])

    def test_permanent_erasure_matches_its_own_rule_and_preserves_unrelated_data(self):
        self.configure(['node.erase'])
        request = prepare_erasure(self.project, 'n_unrelated')
        self.assert_rule(request, ['node.erase'], ['node.erase'])
        before = self.snapshot()
        forged = deepcopy(request); forged['approvalRequirement']['operationReview']['matched'] = []
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, forged)
        result = self.apply(request)
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(get_erasure_status(self.project, result['erasureId'])['status'], 'applied')
        for path, raw in before.items():
            if path.startswith('model/') and path != 'model/nodes/n_unrelated.json':
                self.assertEqual((self.project / path).read_bytes(), raw)

    def test_ordinary_delete_and_permanent_erasure_are_separate_selections(self):
        self.configure(['node.erase'])
        self.assert_rule(prepare_node_deletion(self.project, 'n_unrelated'), ['node.delete'], [], required=False)
        self.configure(['node.delete'])
        self.assert_rule(prepare_erasure(self.project, 'n_unrelated'), ['node.erase'], [], required=False)

    def test_new_policy_and_model_recover_together_with_the_old_approval_evidence(self):
        self.configure(['config.update'])
        request = self.request([
            self.config_update([{'op': 'add', 'path': '/approval/' + FIELD, 'value': ['node.create']}]),
            self.node_create(), self.link()])
        before = self.snapshot()
        for boundary in range(1, len(request['changeSet']['operations']) + 3):
            with self.subTest(boundary=boundary):
                tx = self.crash_after(request, boundary)
                recorded = self.read(f'transactions/{tx}/manifest.json')['request']['approvalRequirement']
                self.assertEqual(recorded, request['approvalRequirement'])
                self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')
                self.assertEqual(self.snapshot(), before)
        self.apply(request)
        self.assertEqual(self.read('config.json')['approval'][FIELD], ['node.create'])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_io_failure_returns_original_state_without_losing_new_policy_evidence(self):
        self.configure(['edge.confirm'])
        request = self.request([self.link()]); before = self.snapshot()
        write = engine.write_file
        def fail_history(root, path, data):
            if path.startswith('changes/') and data is not None:
                raise OSError('Synthetic history write failure')
            return write(root, path, data)
        with patch.object(engine, 'write_file', side_effect=fail_history):
            result = self.apply(request)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)
        trace = HistoryQuery(self.project).trace(request['changeSet']['id'])
        self.assertIn('edge.confirm', str(trace))
        self.assertEqual(pending_transactions(self.project), [])


class RestructuringApprovalTests(RestructuringCase):
    def configure(self, selected):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'autonomous', 'requiresExplicitApprovalFor': [], FIELD: selected}
        self.write('config.json', config)

    def test_split_and_merge_match_intent_as_well_as_their_component_operations(self):
        for kind in ('split', 'merge'):
            with self.subTest(kind=kind):
                self.configure(['node.' + kind])
                request = prepare_apply(self.project, self.compiled(getattr(self, kind)()))
                evidence = request['approvalRequirement']['operationReview']
                self.assertEqual(evidence['matched'], ['node.' + kind])
                self.assertTrue(evidence['contextComplete'])
                self.assertIn('node.update', evidence['detected'])
                self.assertIn('node.create' if kind == 'split' else 'node.delete', evidence['detected'])
                self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, request)

    def test_merge_history_with_extra_approval_survives_erasure_of_absorbed_source(self):
        self.configure(['node.merge', 'node.erase'])
        change = self.compiled(self.merge()); request = prepare_apply(self.project, change)
        self.apply(request)
        erasure = prepare_erasure(self.project, 'n_beta')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, erasure)
        self.apply(erasure)
        trace = HistoryQuery(self.project).trace(change['id'])
        self.assertTrue(trace['changeSet']['restructuring']['erased'])
        self.assertEqual(trace['approvalRequirement']['operationReview']['matched'], ['node.merge'])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
