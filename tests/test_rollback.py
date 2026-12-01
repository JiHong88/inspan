"""A rollback is a new approved change, not an overwrite with old file bytes."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

from test_config_transactions import ConfigProjectCase
from test_edge_update import EdgeProjectCase
from test_apply_engine import engine
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction, request_hash
from inspan.core.impact_paths import edge_ids
from inspan.core.query import ModelQuery
from inspan.core.history import HistoryQuery
from inspan.core.model_store import decode_json, encode_json, pending_transactions, RecoveryRequiredError
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_project


class RollbackProjectCase(ConfigProjectCase):
    def record(self, proposal=None):
        result = self.apply(self.prepared(proposal))
        self.assertEqual(result['status'], 'applied')
        return result

    def rollback(self, source):
        return prepare_rollback(self.project, source['changeSetId'], 'Undo the recorded test change')

    def node_edit(self, node_id='n_foundation', title='Changed intent', suffix='node'):
        node = self.read(f'model/nodes/{node_id}.json')
        return self.proposal_with([self.operation('update_node', nodeId=node_id,
            expectedRevision=node['revision'], changes=[{'op': 'replace', 'path': '/title', 'value': title}])], suffix)

    def all_bytes(self):
        return {p.relative_to(self.project).as_posix(): p.read_bytes()
                for p in self.project.rglob('*') if p.is_file()}

    def committed_bytes(self, source):
        return {name: (self.project / name).read_bytes() for name in (
            f'changes/{source["changeSetId"]}.json',
            f'validations/{source["transactionId"]}.json',
            f'transactions/{source["transactionId"]}/manifest.json',
        )}

    def expect_rollback_error(self, code, source):
        self.expect_error(code, prepare_rollback, self.project, source['changeSetId'], 'Test compensation')


class RollbackContractTests(RollbackProjectCase):
    def test_prepare_is_read_only_and_contains_the_entire_mixed_change(self):
        source = self.record(self.mixed_proposal())
        before = self.all_bytes()
        prepared = self.rollback(source)
        change = prepared['changeSet']
        self.assertEqual(change['reverts'], source['changeSetId'])
        self.assertNotEqual(change['id'], source['changeSetId'])
        self.assertEqual(change['trigger']['entity'], 'external')
        self.assertEqual(change['trigger']['targetId'], source['changeSetId'])
        self.assertEqual(change['approval'], {'status': 'pending'})
        self.assertEqual([(op['entity'], op['action']) for op in change['operations']], [
            ('config', 'restore'), ('edge', 'delete'), ('node', 'delete'), ('node', 'restore'), ('view', 'delete'),
        ])
        self.assertEqual(self.all_bytes(), before)
        self.assertEqual(prepare_apply(self.project, change), prepared)

    def test_whole_compensation_preserves_old_history_and_unrelated_data(self):
        original = self.snapshot()
        source = self.record(self.mixed_proposal())
        old_records = self.committed_bytes(source)
        prepared = self.rollback(source)
        result = self.apply(prepared)
        self.assertEqual(result['status'], 'applied')
        for path, raw in original.items():
            expected = decode_json(raw)
            if path in ('config.json', 'model/nodes/n_foundation.json'):
                expected['revision'] += 2
            self.assertEqual(self.read(path), expected, path)
        self.assertEqual({p for p in self.snapshot() if p.startswith('model/')},
                         {p for p in original if p.startswith('model/')})
        self.assertEqual(self.committed_bytes(source), old_records)
        self.assertEqual(self.app.read_bytes(), b'# unrelated application\n')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        query = HistoryQuery(self.project)
        trace = query.trace(result['changeSetId'])
        self.assertEqual(trace['changeSet']['reverts'], source['changeSetId'])
        self.assertEqual(trace['validationReport']['scope']['semantic'], 'unverified')
        self.assertEqual(trace['validationReport']['reviewNodeIds'], ['n_consumer'])
        deleted = next(op['targetId'] for op in prepared['changeSet']['operations'] if op['entity'] == 'node' and op['action'] == 'delete')
        self.assertNotIn(deleted, [n['nodeId'] for n in trace['validationReport']['nodes']])
        self.assertEqual(query.list_changes(node_id=deleted)['total'], 2)
        self.assertEqual(len(query.diff(result['changeSetId'])['files']), 5)
        self.assertEqual(query.trace(source['changeSetId'])['relatedChangeSets'][0]['from'], result['changeSetId'])

    def test_restored_content_is_draft_for_every_prior_lifecycle(self):
        for state, name in zip(('draft', 'review', 'approved', 'deprecated'),
                               ('foundation', 'product', 'architecture', 'unrelated')):
            with self.subTest(state=state):
                path = f'model/nodes/n_{name}.json'
                node = self.read(path)
                node['lifecycle'] = state
                self.write(path, node)
                source = self.record(self.node_edit(node['id'], suffix=state))
                prepared = self.rollback(source)
                self.apply(prepared)
                restored = self.read(path)
                self.assertEqual(restored['title'], node['title'])
                self.assertEqual(restored['lifecycle'], 'draft')
                self.assertEqual(restored['revision'], 3)
                self.assertEqual(restored['id'], node['id'])

    def test_lifecycle_only_rollback_does_not_resurrect_approval(self):
        path = 'model/nodes/n_foundation.json'
        node = self.read(path)
        node['lifecycle'] = 'review'
        self.write(path, node)
        proposal = self.proposal_with([self.operation('transition_node', nodeId=node['id'],
            expectedRevision=1, fromLifecycle='review', toLifecycle='approved')])
        source = self.record(proposal)
        prepared = self.rollback(source)
        self.assertEqual(prepared['lifecycleChanges'], [{
            'nodeId': node['id'], 'from': 'approved', 'to': 'draft',
            'fromRevision': 2, 'toRevision': 3, 'reason': 'rollback_restore',
        }])
        self.apply(prepared)
        self.assertEqual(self.read(path)['lifecycle'], 'draft')

    def test_created_node_can_be_removed_only_as_checked_compensation(self):
        source = self.record(self.proposal_with([self.node_create()]))
        prepared = self.rollback(source)
        node_id = prepared['changeSet']['operations'][0]['targetId']
        result = self.apply(prepared)
        self.assertFalse((self.project / f'model/nodes/{node_id}.json').exists())
        before = self.snapshot()
        self.assertEqual(recover_transaction(self.project, result['transactionId'])['status'], 'applied')
        self.assertEqual(self.snapshot(), before)

    def test_deleted_edge_and_view_restore_identity_metadata_and_increased_revision(self):
        edge = self.read('model/edges/e_consumer.json')
        edge.update(status='rejected', origin='scanner', watchPaths=['/content/description'])
        self.write('model/edges/e_consumer.json', edge)
        view = self.read('model/views/v_overview.json')
        source = self.record(self.proposal_with([
            self.operation('unlink_nodes', edgeId=edge['id'], expectedRevision=1), self.delete(),
        ]))
        prepared = self.rollback(source)
        self.assertTrue(all(op['action'] == 'restore' and 'expectedRevision' not in op for op in prepared['changeSet']['operations']))
        self.apply(prepared)
        for kind, previous in (('edge', edge), ('view', view)):
            expected = {**previous, 'revision': 2}
            self.assertEqual(self.read(f'model/{kind}s/{previous["id"]}.json'), expected)
        self.assertEqual(HistoryQuery(self.project).diff(prepared['changeSet']['id'])['files'][0]['beforeRevision'], None)

    def test_view_restore_checks_both_references_without_node_content_changes(self):
        source = self.record(self.proposal_with([self.operation('update_view', viewId='v_overview', expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/sections', 'value': [{'title': 'New', 'nodeIds': ['n_architecture']}]}])]))
        before = self.design_bytes()
        prepared = self.rollback(source)
        self.assertEqual(prepared['impacts'], [])
        self.assertEqual(set(prepared['approvalRequirement']['nodeIds']), {'n_foundation', 'n_product', 'n_architecture'})
        self.apply(prepared)
        self.assertEqual(self.design_bytes(), before)
        self.assertEqual(ModelQuery(self.project).get_view('v_overview')['revision'], 3)

    def test_actual_current_filename_is_used_instead_of_id_or_historical_path(self):
        source = self.record(self.node_edit())
        path = self.project / 'model/nodes/n_foundation.json'
        path.rename(path.with_name('different-name.json'))
        result = self.apply(self.rollback(source))
        self.assertFalse(path.exists())
        self.assertEqual(self.read('model/nodes/different-name.json')['revision'], 3)
        self.assertEqual(HistoryQuery(self.project).diff(result['changeSetId'])['files'][0]['path'], 'model/nodes/different-name.json')

    def test_compensating_a_compensation_preserves_monotonic_revisions_and_draft(self):
        first = self.record(self.mixed_proposal())
        node_id = next(op['targetId'] for op in HistoryQuery(self.project).trace(first['changeSetId'])['changeSet']['operations']
                       if op['entity'] == 'node' and op['action'] == 'create')
        second = self.apply(self.rollback(first))
        third = self.apply(self.rollback(second))
        self.assertEqual(self.read(f'model/nodes/{node_id}.json')['revision'], 2)
        self.assertEqual(self.read('model/nodes/n_foundation.json')['revision'], 4)
        fourth = self.apply(self.rollback(third))
        self.assertFalse((self.project / f'model/nodes/{node_id}.json').exists())
        self.apply(self.rollback(fourth))
        self.assertEqual(self.read(f'model/nodes/{node_id}.json')['revision'], 3)
        self.assertEqual(self.read(f'model/nodes/{node_id}.json')['lifecycle'], 'draft')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_saved_absence_restore_plan_validates_and_uses_its_existing_history_filename(self):
        source = self.record(self.proposal_with([self.delete()]))
        prepared = self.rollback(source)
        plan_path = 'changes/reviewed-rollback.json'
        self.write(plan_path, prepared['changeSet'])
        errors, warnings = validate_project(self.project, quiet=True)
        self.assertEqual(errors, [])
        self.assertFalse(any('missing target' in warning for warning in warnings))
        request = prepare_apply(self.project, prepared['changeSet'])
        result = self.apply(request)
        self.assertEqual(self.read(plan_path)['id'], result['changeSetId'])
        self.assertEqual(self.read(plan_path)['status'], 'applied')
        self.assertFalse((self.project / f'changes/{result["changeSetId"]}.json').exists())

    def test_removed_node_and_edge_keep_surviving_consumers_as_impact_candidates(self):
        source = self.record(self.proposal_with([
            self.node_create(), self.operation('link_nodes', **{
                'from': 'n_foundation', 'to': 'tmp:new_rule', 'type': 'depends_on',
            }),
        ], 'consumer_link'))
        history = HistoryQuery(self.project).trace(source['changeSetId'])['changeSet']
        node_id = next(op['targetId'] for op in history['operations'] if op['entity'] == 'node')
        edge_id = next(op['targetId'] for op in history['operations'] if op['entity'] == 'edge')
        before = {nid: self.read(f'model/nodes/{nid}.json') for nid in ('n_foundation', 'n_consumer')}
        prepared = self.rollback(source)
        impacts = {item['nodeId']: item for item in prepared['impacts']}
        self.assertEqual(set(impacts), {'n_foundation', 'n_consumer'})
        self.assertIn(edge_id, edge_ids(prepared, 'n_foundation'))
        self.assertEqual(set(prepared['approvalRequirement']['nodeIds']), {node_id, *before})
        self.apply(prepared)
        for nid, expected in before.items():
            self.assertEqual(self.read(f'model/nodes/{nid}.json'), expected)


class RollbackSafetyTests(RollbackProjectCase):
    def test_unknown_planned_legacy_and_rolled_back_sources_require_committed_evidence(self):
        self.expect_rollback_error('UNKNOWN_CHANGESET', {'changeSetId': 'chg_missing'})
        change = self.compile()
        for state in ('planned', 'applied'):
            change['status'] = state
            self.write(f'changes/{change["id"]}.json', change)
            self.expect_rollback_error('HISTORY_UNAVAILABLE', {'changeSetId': change['id']})
        (self.project / f'changes/{change["id"]}.json').unlink()
        request = self.prepared()
        transaction = self.crash_after(request, 1)
        recover_transaction(self.project, transaction)
        self.expect_rollback_error('HISTORY_UNAVAILABLE', {'changeSetId': request['changeSet']['id']})

    def test_missing_canonical_history_uses_checked_journal_without_recreating_old_record(self):
        source = self.record()
        path = self.project / f'changes/{source["changeSetId"]}.json'
        path.unlink()
        self.assertEqual(self.apply(self.rollback(source))['status'], 'applied')
        self.assertFalse(path.exists())

    def test_reason_is_required_and_the_source_cannot_be_its_own_compensation(self):
        source = self.record()
        for reason in ('', '  ', None, 4):
            self.expect_error('INVALID_ROLLBACK', prepare_rollback, self.project, source['changeSetId'], reason)
        change = self.rollback(source)['changeSet']
        change['id'] = source['changeSetId']
        self.expect_error('DUPLICATE_CHANGESET', prepare_apply, self.project, change)

    def test_changed_revision_or_same_revision_content_blocks_the_entire_rollback(self):
        source = self.record(self.mixed_proposal())
        path = 'model/nodes/n_foundation.json'
        original = self.read(path)
        for field, value in (('revision', 3), ('title', 'External intent')):
            edited = {**original, field: value}
            self.write(path, edited)
            self.expect_rollback_error('ROLLBACK_CONFLICT', source)
        self.write(path, original)
        self.assertTrue(self.rollback(source))

    def test_unrelated_later_changes_are_preserved(self):
        source = self.record(self.node_edit())
        self.record(self.node_edit('n_unrelated', 'Later unrelated decision', 'unrelated'))
        later = (self.project / 'model/nodes/n_unrelated.json').read_bytes()
        self.apply(self.rollback(source))
        self.assertEqual((self.project / 'model/nodes/n_unrelated.json').read_bytes(), later)

    def test_preparation_reads_only_the_source_journal(self):
        # Preparation grows with the source alone, not with the whole history.
        source = self.record(self.node_edit())
        unrelated = {self.record(self.node_edit('n_unrelated', f'Unrelated decision {index}', f'unrelated_{index}'))
                     ['changeSetId'] for index in range(4)}
        loaded, original = [], HistoryQuery.committed_snapshot

        def spy(history, change_set_id):
            loaded.append(change_set_id)
            return original(history, change_set_id)
        with patch.object(HistoryQuery, 'committed_snapshot', spy):
            prepared = self.rollback(source)
        self.assertEqual(set(loaded), {source['changeSetId']})
        self.assertFalse(set(loaded) & unrelated, loaded)
        self.assertEqual(self.apply(prepared)['status'], 'applied')
        self.expect_rollback_error('ALREADY_REVERTED', source)

    def test_preparation_builds_the_inverse_once(self):
        import inspan.core.rollback as rollback
        source = self.record(self.node_edit())
        calls, real = [], rollback.rollback_operations
        with patch.object(rollback, 'rollback_operations', lambda *args: calls.append(args) or real(*args)):
            prepared = self.rollback(source)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.apply(prepared)['status'], 'applied')

    def test_later_edit_with_original_content_still_conflicts_on_revision(self):
        source = self.record(self.node_edit())
        self.record(self.node_edit(title='Changed again', suffix='later'))
        self.record(self.node_edit(title='Changed intent', suffix='same_content'))
        self.expect_rollback_error('ROLLBACK_CONFLICT', source)

    def test_new_edge_or_view_reference_blocks_node_creation_undo_without_removing_foreign_references(self):
        source = self.record(self.proposal_with([self.node_create()]))
        nid = self.rollback(source)['changeSet']['operations'][0]['targetId']
        edge = self.read('model/edges/e_consumer.json')
        edge.update(id='e_new_reference', to=nid)
        self.write('model/edges/e_new_reference.json', edge)
        self.expect_rollback_error('INVALID_MODEL', source)
        (self.project / 'model/edges/e_new_reference.json').unlink()
        view = self.read('model/views/v_other.json')
        view.update(id='v_new_reference', sections=[{'title': 'New use', 'nodeIds': [nid]}])
        self.write('model/views/v_new_reference.json', view)
        self.expect_rollback_error('INVALID_MODEL', source)

    def test_restoring_edge_rechecks_duplicate_and_cycle_in_current_graph(self):
        edge = self.read('model/edges/e_consumer.json')
        source = self.record(self.proposal_with([self.operation('unlink_nodes', edgeId=edge['id'], expectedRevision=1)]))
        copy = {**edge, 'id': 'e_new_relation'}
        self.write('model/edges/e_new_relation.json', copy)
        self.expect_rollback_error('INVALID_MODEL', source)
        copy.update(**{'from': edge['to'], 'to': edge['from']})
        self.write('model/edges/e_new_relation.json', copy)
        self.expect_rollback_error('DEPENDENCY_CYCLE', source)

    def test_restored_view_requires_current_node_references(self):
        source = self.record(self.proposal_with([self.delete()]))
        (self.project / 'model/nodes/n_product.json').unlink()
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.expect_rollback_error('INVALID_MODEL', source)

    def test_occupied_restoration_path_and_reused_node_key_are_not_overwritten(self):
        source = self.record(self.proposal_with([self.delete()]))
        other = self.read('model/views/v_other.json')
        other['id'] = 'v_foreign'
        self.write('model/views/v_overview.json', other)
        self.expect_rollback_error('TARGET_EXISTS', source)
        (self.project / 'model/views/v_overview.json').unlink()
        created = self.record(self.proposal_with([self.node_create()], 'create_for_key'))
        removal = self.apply(self.rollback(created))
        nid = HistoryQuery(self.project).trace(removal['changeSetId'])['changeSet']['operations'][0]['targetId']
        old = HistoryQuery(self.project).committed_snapshot(removal['changeSetId'])['files'][0]['before']
        old['id'] = 'n_foreign_key'
        self.write('model/nodes/n_foreign_key.json', old)
        self.expect_rollback_error('INVALID_MODEL', removal)
        self.assertFalse((self.project / f'model/nodes/{nid}.json').exists())

    def test_partial_extra_and_tampered_inverse_operations_are_rejected(self):
        source = self.record(self.mixed_proposal())
        plan = self.rollback(source)['changeSet']
        variants = []
        for mutate in (
            lambda c: c['operations'].pop(),
            lambda c: c['operations'][0]['data']['project'].update(name='Different outcome'),
            lambda c: c['operations'][0].update(expectedRevision=99),
            lambda c: c['operations'].append(deepcopy(c['operations'][0])),
            lambda c: c['trigger'].update(targetId='chg_other'),
            lambda c: c['impacts'].append({'nodeId': 'n_unrelated', 'decision': 'none'}),
        ):
            changed = deepcopy(plan)
            mutate(changed)
            variants.append(changed)
        for changed in variants:
            self.expect_error('INVALID_ROLLBACK', prepare_apply, self.project, changed)

    def test_ordinary_changes_cannot_use_restore_or_delete_nodes(self):
        source = self.record(self.node_edit())
        change = self.rollback(source)['changeSet']
        change.pop('reverts')
        self.expect_error('INVALID_CHANGESET', prepare_apply, self.project, change)
        change['operations'] = [{
            'id': 'op_delete_node', 'entity': 'node', 'action': 'delete', 'targetId': 'n_foundation',
            'expectedRevision': 2, 'beforeHash': '0' * 64,
        }]
        self.expect_error('UNSUPPORTED_OPERATION', prepare_apply, self.project, change)

    def test_prepared_plan_and_source_evidence_are_rechecked_before_writing(self):
        source = self.record(self.node_edit())
        prepared = self.rollback(source)
        tampered = deepcopy(prepared)
        tampered['approvalRequirement']['required'] = False
        tampered['requestHash'] = request_hash(tampered)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, tampered, self.approve(tampered))

    def test_prepared_state_and_duplicate_compensations_are_rejected(self):
        source = self.record(self.node_edit())
        first, second = self.rollback(source), self.rollback(source)
        self.assertNotEqual(first['changeSet']['id'], second['changeSet']['id'])
        self.apply(first)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, second, self.approve(second))
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, first, self.approve(first))
        self.expect_rollback_error('ALREADY_REVERTED', source)

    def test_connected_history_is_accepted_even_if_timestamps_go_backwards(self):
        with patch.object(engine, 'timestamp', return_value='2030-01-01T00:00:00Z'):
            self.record(self.node_edit())
        with patch.object(engine, 'timestamp', return_value='2020-01-01T00:00:00Z'):
            latest = self.record(self.node_edit(title='Second', suffix='second'))
        self.apply(self.rollback(latest))
        self.assertEqual(self.read('model/nodes/n_foundation.json')['title'], 'Changed intent')


class RollbackPolicyTests(RollbackProjectCase):
    def test_deleted_nodes_keep_their_layer_in_the_current_approval_scope(self):
        self.policy('autonomous', requiresExplicitApprovalFor=[])
        source = self.record(self.proposal_with([self.node_create()]))
        self.policy('autonomous', layerModes={'L1': 'strict'}, requiresExplicitApprovalFor=[])
        prepared = self.rollback(source)
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], [prepared['changeSet']['operations'][0]['targetId']])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_old_approval_cannot_authorize_rollback_and_explicit_denial_is_preserved(self):
        original = self.prepared()
        source = self.apply(original)
        prepared = self.rollback(source)
        self.expect_error('APPROVAL_CONFLICT', apply_changeset, self.project, prepared, self.approve(original))
        rejected = {**self.approve(prepared), 'status': 'rejected'}
        self.expect_error('APPROVAL_REJECTED', apply_changeset, self.project, prepared, rejected)
        self.assertIn('rollback', prepared['approvalRequirement']['balancedReviewReasons'])

    def test_autonomous_still_honors_explicit_destructive_risk_policy(self):
        # A rollback is judged by its effects. Undoing a value edit restores a revision and
        # applies under Autonomous; undoing a creation deletes a Node and stays an explicit risk.
        self.policy('autonomous')
        edited = self.record(self.node_edit())
        prepared = self.rollback(edited)
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.assertEqual(apply_changeset(self.project, prepared)['status'], 'applied')
        created = self.record(self.proposal_with([self.node_create()], 'created'))
        prepared = self.rollback(created)
        self.assertEqual(prepared['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.policy('autonomous', requiresExplicitApprovalFor=[])
        prepared = self.rollback(created)
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.assertEqual(apply_changeset(self.project, prepared)['status'], 'applied')

    def test_config_restore_uses_current_strict_policy_not_the_restored_autonomous_policy(self):
        self.policy('autonomous', requiresExplicitApprovalFor=[])
        source = self.record(self.proposal_for([{'op': 'replace', 'path': '/approval/defaultMode', 'value': 'strict'}]))
        prepared = self.rollback(source)
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.assertEqual(len(prepared['approvalRequirement']['layerModes']), 7)
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.apply(prepared)
        self.assertEqual(self.read('config.json')['approval']['defaultMode'], 'autonomous')
        self.assertEqual(self.read('config.json')['revision'], 3)

    def test_restoring_strict_settings_uses_current_policy_then_changes_future_requests(self):
        self.policy('strict', requiresExplicitApprovalFor=[])
        source = self.record(self.proposal_for([{'op': 'replace', 'path': '/approval/defaultMode', 'value': 'autonomous'}]))
        prepared = self.rollback(source)
        self.assertFalse(prepared['approvalRequirement']['required'])
        apply_changeset(self.project, prepared)
        next_request = self.prepared(self.node_edit())
        self.assertEqual(next_request['approvalRequirement']['effectiveMode'], 'strict')


class RollbackEdgeTests(EdgeProjectCase):
    def test_rewiring_rollback_keeps_old_new_endpoints_impacts_and_watch_paths(self):
        old = self.read('model/edges/e_target.json')
        source = self.apply(self.prepared(self.rewire()))
        prepared = prepare_rollback(self.project, source['changeSetId'], 'Restore the original connection')
        self.assertEqual({i['nodeId'] for i in prepared['impacts']}, {'n_old_source', 'n_old_consumer', 'n_new_source', 'n_new_consumer'})
        self.assertEqual(set(prepared['approvalRequirement']['nodeIds']), {
            'n_old_source', 'n_old_dependency', 'n_old_consumer',
            'n_new_source', 'n_new_dependency', 'n_new_consumer',
        })
        before_nodes = {p: raw for p, raw in self.snapshot().items() if p.startswith('model/nodes/')}
        self.apply(prepared)
        self.assertEqual(self.read('model/edges/e_target.json'), {**old, 'revision': 3})
        self.assertEqual({p: raw for p, raw in self.snapshot().items() if p.startswith('model/nodes/')}, before_nodes)

    def test_rollback_keeps_strict_policy_of_the_endpoint_it_will_detach(self):
        source = self.apply(self.prepared(self.rewire()))
        self.policy('autonomous', layerModes={'L1': 'strict'}, requiresExplicitApprovalFor=[])
        prepared = prepare_rollback(self.project, source['changeSetId'], 'Restore the original connection')
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.assertIn('n_new_dependency', prepared['approvalRequirement']['nodeIds'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)


class RollbackRecoveryTests(RollbackProjectCase):
    def test_failure_after_all_writes_restores_model_and_removes_new_history(self):
        source = self.record(self.mixed_proposal())
        prepared = self.rollback(source)
        before, records = self.snapshot(), self.committed_bytes(source)
        write, failed = engine.write_file, []
        change_id = prepared['changeSet']['id']

        def fail_last_write(root, path, data):
            # The validation record is the last file written: the model and the new history are on disk.
            if path.startswith('validations/') and data is not None and not failed:
                self.assertTrue((self.project / f'changes/{change_id}.json').exists())
                failed.append(True)
                raise OSError('injected failure at the last write')
            return write(root, path, data)

        with patch.object(engine, 'write_file', fail_last_write):
            result = self.apply(prepared)
        self.assertTrue(failed)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.committed_bytes(source), records)
        self.assertFalse((self.project / f'changes/{change_id}.json').exists())

    def test_recovering_committed_compensation_never_overwrites_a_later_design(self):
        source = self.record(self.node_edit())
        compensation = self.apply(self.rollback(source))
        self.record(self.node_edit(title='A new decision after rollback', suffix='after_rollback'))
        before = self.snapshot()
        self.assertEqual(recover_transaction(self.project, compensation['transactionId'])['status'], 'applied')
        self.assertEqual(self.snapshot(), before)

    def test_crashes_at_each_file_boundary_restore_the_state_before_compensation(self):
        source = self.record(self.mixed_proposal())
        original_root = self.project
        # Config + Edge + two Nodes + View + new history + validation = seven writes.
        for count in range(1, 8):
            with self.subTest(count=count), tempfile.TemporaryDirectory(prefix='inspan-rollback-crash-') as directory:
                self.project = Path(directory) / '.inspan'
                shutil.copytree(original_root, self.project)
                prepared = self.rollback(source)
                before, records = self.snapshot(), self.committed_bytes(source)
                transaction = self.crash_after(prepared, count)
                with self.assertRaises(RecoveryRequiredError):
                    HistoryQuery(self.project)
                result = recover_transaction(self.project, transaction)
                self.assertEqual(result['status'], 'rolled_back')
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.committed_bytes(source), records)
                self.assertFalse((self.project / f'validations/{transaction}.json').exists())
                self.assertEqual(self.apply(self.rollback(source))['status'], 'applied')
        self.project = original_root

    def test_disk_failure_during_compensation_keeps_original_commit_and_all_current_data(self):
        source = self.record(self.mixed_proposal())
        prepared = self.rollback(source)
        before = self.snapshot()
        old = self.committed_bytes(source)
        write = engine.write_file
        calls = 0

        def fail(*args):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError('injected rollback write failure')
            return write(*args)

        with patch.object(engine, 'write_file', fail):
            result = self.apply(prepared)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.committed_bytes(source), old)
        failed = HistoryQuery(self.project).trace(prepared['changeSet']['id'])
        self.assertEqual(failed['executionStatus'], 'rolled_back')
        self.assertFalse(HistoryQuery(self.project).diff(prepared['changeSet']['id'])['available'])
        self.assertEqual(self.apply(self.rollback(source))['status'], 'applied')

    def test_recovery_conflict_preserves_foreign_file_without_partially_recovering(self):
        source = self.record(self.mixed_proposal())
        prepared = self.rollback(source)
        transaction = self.crash_after(prepared, 3)
        path = next(f['path'] for f in engine.load_manifest(self.project, transaction)['files'] if f['after'] is None and f['path'].startswith('model/nodes/'))
        (self.project / path).write_bytes(b'{foreign content after interrupted deletion')
        before = self.snapshot()
        result = recover_transaction(self.project, transaction)
        self.assertEqual(result['status'], 'conflicted')
        self.assertEqual(result['conflicts'], [path])
        self.assertEqual(self.snapshot(), before)

    def test_real_process_exit_after_node_deletion_is_recoverable(self):
        source = self.record(self.mixed_proposal())
        prepared = self.rollback(source)
        before = self.snapshot()
        request = Path(self.temp.name) / 'rollback-request.json'
        request.write_bytes(encode_json(prepared))
        script = '''
import json, os, sys
sys.path.insert(0, sys.argv[1])
from inspan.core import apply_engine as engine
prepared = json.load(open(sys.argv[3]))
original = engine.write_file
def crash(root, path, data):
    original(root, path, data)
    if path.startswith('model/nodes/') and data is None:
        os._exit(71)
engine.write_file = crash
engine.apply_changeset(sys.argv[2], prepared, {
    'status': 'approved', 'requestHash': prepared['requestHash'],
    'approvedBy': 'synthetic-process-test', 'approvedAt': '2026-10-21T00:00:00Z',
})
'''
        result = subprocess.run([sys.executable, '-c', script, str(Path(engine.__file__).parents[1]), str(self.project), str(request)],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 71, result.stdout + result.stderr)
        transaction = pending_transactions(self.project)[0]
        with self.assertRaises(RecoveryRequiredError):
            self.rollback(source)
        self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)
