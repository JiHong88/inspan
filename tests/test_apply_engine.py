"""Real-filesystem transaction, approval, precondition, and crash recovery tests."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
from inspan.core import apply_engine as engine
from inspan.core.apply_engine import ApplyError, apply_changeset, prepare_apply, recover_transaction
from inspan.core.query import ModelQuery
from inspan.core.model_store import (
    decode_json, encode_json, pending_transactions, project_access, read_snapshot,
    RecoveryRequiredError, StoreBusyError, StoreError,
)
from inspan.core.proposal_compiler import compile_proposal, digest
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal
from inspan.core.impact import impact

EXAMPLE = ROOT / 'tests/fixtures/minimal/.inspan'
PROPOSAL = ROOT / 'tests/fixtures/minimal/proposals/case-hold-resolved.proposal.json'


class SimulatedCrash(BaseException):
    pass


class ProjectCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name) / '.inspan'
        shutil.copytree(EXAMPLE, self.project)
        self.proposal = decode_json(PROPOSAL.read_bytes())

    def compile(self, proposal=None):
        return compile_proposal(proposal or self.proposal, self.project)[0]

    def read(self, path):
        return decode_json((self.project / path).read_bytes())

    def write(self, path, data):
        (self.project / path).write_bytes(encode_json(data))

    def snapshot(self):
        return read_snapshot(self.project)

    def approve(self, prepared):
        return {'status': 'approved', 'requestHash': prepared['requestHash'],
                'approvedBy': 'test-human', 'approvedAt': '2026-10-20T12:00:00Z'}

    def prepare(self):
        return prepare_apply(self.project, self.compile())

    def apply(self, prepared=None):
        prepared = prepared or self.prepare()
        return apply_changeset(self.project, prepared, self.approve(prepared))

    def autonomous(self):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'autonomous'}
        self.write('config.json', config)

    def expect_error(self, code, function, *args):
        before = self.snapshot()
        with self.assertRaises(ApplyError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(before, self.snapshot())
        return caught.exception

    def crash_after(self, prepared, count):
        write = engine.write_file
        calls = 0

        def crashing_write(*args):
            nonlocal calls
            write(*args)
            calls += 1
            if calls == count:
                raise SimulatedCrash()
        with patch.object(engine, 'write_file', crashing_write):
            with self.assertRaises(SimulatedCrash):
                self.apply(prepared)
        return pending_transactions(self.project)[0]


class ApplyFlowTests(ProjectCase):
    def test_compile_prepare_do_not_change_canonical_files(self):
        before = self.snapshot()
        change = self.compile()
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared, prepare_apply(self.project, change))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(list((self.project / 'transactions').glob('*')), [])

    def test_core_outputs_fit_their_contracts(self):
        # Core writes these without validating its own output at run time; this test is that check.
        prepared = self.prepare()
        engine.validate_contract(prepared, 'prepared-apply.schema.json')
        interrupted = self.crash_after(prepared, 1)
        engine.validate_contract(self.read(f'transactions/{interrupted}/manifest.json'), 'transaction.schema.json')
        recovered = recover_transaction(self.project, interrupted)
        engine.validate_contract(recovered, 'apply-result.schema.json')
        engine.validate_contract(self.read(f'transactions/{interrupted}/manifest.json'), 'transaction.schema.json')
        result = self.apply(prepared)
        engine.validate_contract(result, 'apply-result.schema.json')
        tx = result['transactionId']
        engine.validate_contract(self.read(f'transactions/{tx}/manifest.json'), 'transaction.schema.json')
        engine.validate_contract(self.read(f'validations/{tx}.json'), 'validation.schema.json')
        engine.validate_entity(self.read(f"changes/{result['changeSetId']}.json"), 'changeset.schema.json')

    def test_update_create_temp_link_history_and_unrelated_data(self):
        before = self.snapshot()
        prepared = self.prepare()
        result = self.apply(prepared)
        self.assertEqual(result['status'], 'applied')
        query = ModelQuery(self.project)
        updated = query.get_node('n_dom_002')
        self.assertEqual(updated['revision'], 4)
        self.assertIn('on_hold', updated['content']['states'])
        created = next(op['targetId'] for op in prepared['changeSet']['operations'] if op['entity'] == 'node' and op['action'] == 'create')
        self.assertEqual(query.get_node(created)['revision'], 1)
        self.assertEqual(len(query.get_edges(created)), 1)
        self.assertEqual(query.get_edges(created)[0]['to'], 'n_dom_002')
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['status'], 'applied')
        self.assertEqual(history['approval']['approvedBy'], 'test-human')
        self.assertEqual(history['validation']['status'], 'unverified')
        report = self.read(f'validations/{result["transactionId"]}.json')
        self.assertEqual(report['scope']['structural'], 'passed')
        self.assertEqual(report['scope']['semantic'], 'unverified')
        self.assertEqual(report['scope']['implementation'], 'unverified')
        self.assertIn('n_ux_005', report['reviewNodeIds'])
        node_report = next(item for item in report['nodes'] if item['nodeId'] == 'n_dom_002')
        self.assertEqual({key: node_report[key] for key in ('nodeId', 'revision', 'structural', 'semantic')},
                         {'nodeId': 'n_dom_002', 'revision': 4, 'structural': 'passed', 'semantic': 'unverified'})
        self.assertEqual(node_report['contentValidation']['contract']['schemaId'], 'core.state-machine')
        manifest = self.read(f'transactions/{result["transactionId"]}/manifest.json')
        self.assertEqual(manifest['status'], 'committed')
        self.assertEqual(manifest['approval']['requestHash'], prepared['requestHash'])
        for path, raw in before.items():
            if path != 'model/nodes/n_dom_002.json':
                self.assertEqual((self.project / path).read_bytes(), raw, path)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_normal_update_only_and_next_proposal(self):
        self.proposal['operations'] = [self.proposal['operations'][0]]
        self.apply()
        self.proposal['proposalId'] += '_next'
        self.proposal['operations'][0]['expectedRevision'] = 4
        self.proposal['operations'][0]['changes'] = [{'op': 'replace', 'path': '/title', 'value': 'Updated title'}]
        second = self.apply()
        self.assertEqual(second['status'], 'applied')
        self.assertEqual(ModelQuery(self.project).get_node('n_dom_002')['revision'], 5)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_create_only_starts_draft(self):
        self.proposal['operations'] = [self.proposal['operations'][1]]
        prepared = self.prepare()
        self.apply(prepared)
        nid = prepared['changeSet']['operations'][0]['targetId']
        self.assertEqual(ModelQuery(self.project).get_node(nid)['lifecycle'], 'draft')

    def test_existing_pending_plan_can_be_applied_in_its_actual_file(self):
        change = self.compile()
        self.write('changes/custom-plan-filename.json', change)
        prepared = prepare_apply(self.project, change)
        result = self.apply(prepared)
        self.assertEqual(self.read('changes/custom-plan-filename.json')['status'], 'applied')
        self.assertIn('changes/custom-plan-filename.json', result['paths'])
        self.assertFalse((self.project / f'changes/{change["id"]}.json').exists())

    def test_update_uses_entity_id_not_filename(self):
        original = self.project / 'model/nodes/n_dom_002.json'
        original.rename(original.with_name('domain-state.json'))
        self.apply()
        self.assertEqual(self.read('model/nodes/domain-state.json')['revision'], 4)
        self.assertFalse(original.exists())

    def test_unlink_history_remains_valid_and_compile_can_continue(self):
        self.proposal['operations'] = [{'opId': 'op_unlink', 'action': 'unlink_nodes', 'edgeId': 'e_001',
                                       'expectedRevision': 1, 'reason': 'explicit unlink', 'basis': 'user_explicit'}]
        result = self.apply()
        self.assertFalse((self.project / 'model/edges/e_001.json').exists())
        self.assertEqual(self.read(f'changes/{result["changeSetId"]}.json')['operations'][0]['action'], 'delete')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.proposal = decode_json(PROPOSAL.read_bytes())
        self.proposal['proposalId'] += '_after_unlink'
        self.assertEqual(self.compile()['status'], 'awaiting_approval')

    def test_replay_and_reprepare_cannot_apply_twice(self):
        prepared = self.prepare()
        self.apply(prepared)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))
        self.expect_error('DUPLICATE_CHANGESET', prepare_apply, self.project, prepared['changeSet'])

    def test_committed_recovery_never_reverts_later_changes(self):
        result = self.apply()
        path = 'model/nodes/n_dom_002.json'
        node = self.read(path)
        node['title'] = 'Later external edit'
        self.write(path, node)
        before = self.snapshot()
        recovered = recover_transaction(self.project, result['transactionId'])
        self.assertEqual(recovered['status'], 'applied')
        self.assertEqual(before, self.snapshot())


class PreconditionsTests(ProjectCase):
    def test_revision_and_hash_required_and_enforced(self):
        original = self.compile()
        for mutation, code in [('revision', 'PRECONDITION_CONFLICT'), ('hash', 'PRECONDITION_CONFLICT'), ('missing', 'MISSING_PRECONDITION')]:
            with self.subTest(mutation=mutation):
                change = deepcopy(original)
                op = next(op for op in change['operations'] if op['action'] == 'update')
                if mutation == 'revision':
                    op['expectedRevision'] += 1
                elif mutation == 'hash':
                    op['beforeHash'] = '0' * 64
                else:
                    del op['beforeHash']
                self.expect_error(code, prepare_apply, self.project, change)

    def test_external_edit_without_revision_bump_invalidates_compiled_hash(self):
        change = self.compile()
        node = self.read('model/nodes/n_dom_002.json')
        node['title'] = 'external edit'
        self.write('model/nodes/n_dom_002.json', node)
        self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, change)

    def test_a_policy_change_refuses_the_request_and_a_byte_only_edit_does_not(self):
        # Apply rebuilds the request on the project as it is: a config that changes the request refuses it,
        # bytes that decode to the same documents rebuild the same request.
        prepared = self.prepare()
        original = (self.project / 'config.json').read_bytes()
        config = self.read('config.json')
        self.write('config.json', dict(config, approval={**config['approval'], 'defaultMode': 'autonomous'}))
        error = self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))
        self.assertIn('first difference at /approvalRequirement', str(error))
        (self.project / 'config.json').write_bytes(original + b'\n')
        self.assertEqual(self.apply(prepared)['status'], 'applied')

    def test_an_unrelated_change_keeps_the_approval_when_the_request_is_unchanged(self):
        """The request rebuilt on the changed project is the one approved."""
        prepared = self.prepare()
        for path in ['model/views/v_case_overview.json', 'model/edges/e_001.json', 'model/nodes/n_ux_005.json']:
            (self.project / path).write_bytes((self.project / path).read_bytes() + b'\n')
        result = self.apply(prepared)
        self.assertEqual(result['status'], 'applied')
        manifest = self.read(f'transactions/{result["transactionId"]}/manifest.json')
        self.assertEqual(manifest['request'], prepared)

    def test_an_unrelated_change_that_alters_the_request_needs_a_new_approval(self):
        prepared = self.prepare()
        impacted = next(item['nodeId'] for item in prepared['impacts'] if item['nodeId'] != 'n_dom_002')
        node = self.read(f'model/nodes/{impacted}.json')
        node['layer'] = 'L5' if node['layer'] != 'L5' else 'L6'
        self.write(f'model/nodes/{impacted}.json', node)
        error = self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))
        self.assertIn('first difference at', str(error))

    def test_bad_and_unsupported_patches_are_not_silently_ignored(self):
        patches = [
            {'op': 'replace', 'path': '/content/missing', 'value': 1},
            {'op': 'add', 'path': '/revision', 'value': 999},
            {'op': 'add', 'path': '/content/states/99', 'value': 'bad'},
            {'op': 'add', 'path': '/content/states/01', 'value': 'bad'},
            {'op': 'add', 'path': '/content/states/١', 'value': 'bad'},
            {'op': 'add', 'path': '/content/a~2b', 'value': 1},
            {'op': 'test', 'path': '/title', 'value': 'ignored?'},
        ]
        original = self.compile()
        for item in patches:
            with self.subTest(patch=item):
                change = deepcopy(original)
                next(op for op in change['operations'] if op['action'] == 'update')['patch'] = [item]
                self.expect_error('INVALID_PATCH', prepare_apply, self.project, change)

    def test_invalid_typed_content_rejected(self):
        change = self.compile()
        next(op for op in change['operations'] if op['action'] == 'update')['patch'] = [{'op': 'remove', 'path': '/content/states/1'}]
        self.expect_error('INVALID_MODEL', prepare_apply, self.project, change)

    def test_referential_duplicate_edge_and_cycle_validation(self):
        original = self.compile()
        for mode, code in [('dangling', 'INVALID_MODEL'), ('duplicate', 'INVALID_MODEL'), ('cycle', 'DEPENDENCY_CYCLE')]:
            with self.subTest(mode=mode):
                change = deepcopy(original)
                edge = next(op['data'] for op in change['operations'] if op['entity'] == 'edge')
                edge['status'] = 'confirmed'
                if mode == 'dangling':
                    edge['to'] = 'n_missing'
                elif mode == 'duplicate':
                    edge['from'], edge['to'] = 'n_prd_003', 'n_dom_002'
                else:
                    edge['from'], edge['to'] = 'n_dom_002', 'n_prd_003'
                self.expect_error(code, prepare_apply, self.project, change)

    def test_unknown_content_schema_stays_unverified(self):
        prepared = self.prepare()
        self.assertTrue(any('content schema unavailable' in warning for warning in prepared['warnings']))
        self.assertEqual(self.apply(prepared)['validation']['semantic'], 'unverified')

    def test_create_key_and_id_collision(self):
        original = self.compile()
        change = deepcopy(original)
        node = next(op['data'] for op in change['operations'] if op['entity'] == 'node' and op['action'] == 'create')
        node['key'] = 'DOM-002'
        self.assertIn('held by n_dom_002', str(self.expect_error('KEY_CONFLICT', prepare_apply, self.project, change)))
        change = deepcopy(original)
        op = next(op for op in change['operations'] if op['entity'] == 'node' and op['action'] == 'create')
        op['data']['id'] = op['targetId'] = 'n_dom_002'
        self.expect_error('TARGET_EXISTS', prepare_apply, self.project, change)

    def test_unsupported_operation_and_duplicate_operation_fail_closed(self):
        original = self.compile()
        change = deepcopy(original)
        change['operations'].append(deepcopy(change['operations'][0]))
        self.expect_error('DUPLICATE_OPERATION', prepare_apply, self.project, change)
        change = deepcopy(original)
        change['operations'] = [{'id': 'op_delete_node', 'entity': 'node', 'action': 'delete',
                                 'targetId': 'n_dom_002', 'expectedRevision': 3, 'beforeHash': '0' * 64}]
        self.expect_error('UNSUPPORTED_OPERATION', prepare_apply, self.project, change)

    def test_tampered_prepared_data_does_not_bypass_reconstruction(self):
        prepared = self.prepare()
        prepared['approvalRequirement']['required'] = False
        prepared['requestHash'] = engine.request_hash(prepared)
        error = self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared)
        self.assertIn('first difference at /', str(error))

    def test_a_conflict_names_the_first_differing_prepared_field_without_its_value(self):
        prepared = self.prepare()
        for mutate, pointer in (
            (lambda p: p['approvalRequirement'].update(required=False), '/approvalRequirement/required'),
            (lambda p: p['impacts'][0].update(decision='none'), '/impacts/0/decision'),
            (lambda p: p.update(projectRoot='/elsewhere/.inspan'), '/projectRoot'),
        ):
            with self.subTest(pointer=pointer):
                tampered = deepcopy(prepared)
                mutate(tampered)
                tampered['requestHash'] = engine.request_hash(tampered)
                error = self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, tampered)
                self.assertIn(f'first difference at {pointer}', str(error))
                self.assertNotIn('/elsewhere', str(error).split('first difference')[1])

    def test_malformed_model_and_duplicate_json_keys_rejected(self):
        change = self.compile()
        path = self.project / 'model/nodes/n_dom_002.json'
        path.write_text('{"id":"one", "id":"two"}')
        self.expect_error('INVALID_MODEL', prepare_apply, self.project, change)


class ApprovalTests(ProjectCase):
    def test_missing_approval_rejected_and_no_journal_created(self):
        prepared = self.prepare()
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.assertFalse((self.project / 'transactions').exists())

    def test_rejection_even_in_autonomous(self):
        self.autonomous()
        prepared = self.prepare()
        self.expect_error('APPROVAL_REJECTED', apply_changeset, self.project, prepared,
                          {'status': 'rejected', 'requestHash': prepared['requestHash']})
        change = self.compile()
        change['approval']['status'] = 'rejected'
        self.expect_error('APPROVAL_REJECTED', prepare_apply, self.project, change)

    def test_approval_is_bound_to_request_and_has_actor_timestamp(self):
        prepared = self.prepare()
        wrong = self.approve(prepared)
        wrong['requestHash'] = '0' * 64
        self.expect_error('APPROVAL_CONFLICT', apply_changeset, self.project, prepared, wrong)
        invalid = self.approve(prepared)
        del invalid['approvedBy']
        self.expect_error('INVALID_CONTRACT', apply_changeset, self.project, prepared, invalid)

    def test_approved_at_must_be_a_real_rfc3339_timestamp(self):
        # `format: date-time` is only checked when rfc3339-validator is installed; the
        # declared dependency and core_resources make that a hard requirement so the
        # same approval file is judged the same way on every machine.
        from inspan.core import resources as core_resources
        self.assertIn('date-time', core_resources.FormatChecker.checkers)
        with self.assertRaisesRegex(RuntimeError, 'rfc3339-validator'):
            core_resources.require_date_time_format({'date', 'email'})
        prepared = self.prepare()
        for value in ('not-a-date', '2026-13-45T99:99:99Z', '2026-10-20 12:00:00', ''):
            with self.subTest(approvedAt=value):
                approval = self.approve(prepared)
                approval['approvedAt'] = value
                error = self.expect_error('INVALID_CONTRACT', apply_changeset, self.project, prepared, approval)
                self.assertIn('approval.schema.json', str(error))
                self.assertFalse((self.project / 'transactions').exists())
        self.assertEqual(self.apply(prepared)['status'], 'applied')

    def test_change_set_approved_flag_alone_does_not_authorize(self):
        change = self.compile()
        change['approval'] = {'status': 'approved'}
        change['status'] = 'approved'
        prepared = prepare_apply(self.project, change)
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_approval_for_one_checkout_cannot_authorize_an_identical_copy(self):
        prepared = self.prepare()
        other = Path(self.temp.name) / 'another-project'
        shutil.copytree(self.project, other)
        original = read_snapshot(other)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, other, prepared, self.approve(prepared))
        self.assertEqual(original, read_snapshot(other))

    def test_balanced_existing_approved_design_requires_approval(self):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'balanced'}
        self.write('config.json', config)
        prepared = self.prepare()
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'balanced')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_autonomous_non_destructive_and_explicit_layer_override(self):
        self.autonomous()
        prepared = self.prepare()
        self.assertFalse(prepared['approvalRequirement']['required'])
        result = apply_changeset(self.project, prepared)
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(self.read(f'changes/{result["changeSetId"]}.json')['approval']['status'], 'not_required')

    def test_impacted_stricter_layer_cannot_be_hidden_by_empty_impacts(self):
        self.autonomous()
        config = self.read('config.json')
        config['approval']['layerModes'] = {'L3': 'strict'}
        self.write('config.json', config)
        change = self.compile()
        change['impacts'] = []
        prepared = prepare_apply(self.project, change)
        self.assertIn('n_ux_005', prepared['approvalRequirement']['nodeIds'])
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_edge_endpoint_strict_policy_is_included(self):
        self.autonomous()
        config = self.read('config.json')
        config['approval']['layerModes'] = {'L1': 'strict'}
        self.write('config.json', config)
        self.proposal['operations'] = [self.proposal['operations'][1], self.proposal['operations'][2]]
        prepared = self.prepare()
        self.assertTrue(prepared['approvalRequirement']['required'])
        self.assertIn('n_dom_002', prepared['approvalRequirement']['nodeIds'])

    def test_array_index_shift_rechecks_dependents_of_later_elements(self):
        self.autonomous()
        config = self.read('config.json')
        config['approval']['layerModes'] = {'L3': 'strict'}
        self.write('config.json', config)
        edge = self.read('model/edges/e_002.json')
        edge['watchPaths'] = ['/content/states/2']
        self.write('model/edges/e_002.json', edge)
        self.proposal['operations'] = [self.proposal['operations'][0]]
        self.proposal['operations'][0]['changes'] = [
            {'op': 'add', 'path': '/content/states/0', 'value': 'new_state'}]
        change = self.compile()
        self.assertIn('n_ux_005', [item['nodeId'] for item in change['impacts']])
        change['impacts'] = []
        prepared = prepare_apply(self.project, change)
        self.assertTrue(prepared['approvalRequirement']['required'])
        self.assertIn('n_ux_005', prepared['approvalRequirement']['nodeIds'])

    def test_dangerous_operations_require_separate_policy_even_autonomous(self):
        # Removing design content stays an explicit risk even in Autonomous. Replacing a
        # value is a revision the journal keeps and rollback can restore, so it is not.
        self.autonomous()
        for item, destructive in [({'op': 'remove', 'path': '/content/rules/0'}, True),
                                  ({'op': 'replace', 'path': '/title', 'value': 'new'}, False),
                                  ({'op': 'add', 'path': '/title', 'value': 'overwrites'}, False)]:
            with self.subTest(patch=item):
                self.proposal['operations'] = [self.proposal['operations'][0]]
                self.proposal['operations'][0]['changes'] = [item]
                prepared = self.prepare()
                if destructive:
                    self.assertIn('destructive_change', prepared['approvalRequirement']['riskFlags'])
                    self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
                else:
                    self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
                    self.assertFalse(prepared['approvalRequirement']['required'])


class RecoveryTests(ProjectCase):
    def test_atomic_replace_failure_leaves_no_partial_file(self):
        prepared = self.prepare()
        original = self.snapshot()
        replace = os.replace
        failed = False

        def fail_node_once(source, destination):
            nonlocal failed
            if Path(destination) == self.project.resolve() / 'model/nodes/n_dom_002.json' and not failed:
                failed = True
                raise OSError('atomic replacement failed')
            return replace(source, destination)
        with patch('inspan.core.model_store.os.replace', fail_node_once):
            result = self.apply(prepared)
        self.assertTrue(failed)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(original, self.snapshot())
        self.assertEqual(list(self.project.rglob('.inspan-*.tmp')), [])

    def test_crash_before_first_model_write_is_recoverable(self):
        prepared = self.prepare()
        original = self.snapshot()
        save = engine.save_manifest

        def crash_after_prepare(project, manifest):
            save(project, manifest)
            if manifest['status'] == 'prepared':
                raise SimulatedCrash()
        with patch.object(engine, 'save_manifest', crash_after_prepare):
            with self.assertRaises(SimulatedCrash):
                self.apply(prepared)
        self.assertEqual(original, self.snapshot())
        tx = pending_transactions(self.project)[0]
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')

    def test_crash_after_commit_is_success_and_never_reverted(self):
        prepared = self.prepare()
        save = engine.save_manifest

        def crash_after_commit(project, manifest):
            save(project, manifest)
            if manifest['status'] == 'committed':
                raise SimulatedCrash()
        with patch.object(engine, 'save_manifest', crash_after_commit):
            with self.assertRaises(SimulatedCrash):
                self.apply(prepared)
        self.assertEqual(pending_transactions(self.project), [])
        current = self.snapshot()
        tx = next((self.project / 'transactions').iterdir()).name
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'applied')
        self.assertEqual(current, self.snapshot())
        self.assertEqual(ModelQuery(self.project).get_node('n_dom_002')['revision'], 4)

    def test_interrupted_unlink_restores_deleted_edge_exactly(self):
        self.proposal['operations'] = [{'opId': 'op_unlink', 'action': 'unlink_nodes',
                                       'edgeId': 'e_001', 'expectedRevision': 1,
                                       'reason': 'unlink', 'basis': 'user_explicit'}]
        original = self.snapshot()
        tx = self.crash_after(self.prepare(), 1)
        self.assertFalse((self.project / 'model/edges/e_001.json').exists())
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')
        self.assertEqual(original, self.snapshot())

    def test_disk_write_failure_rolls_back_exact_original_bytes(self):
        prepared = self.prepare()
        original = self.snapshot()
        write = engine.write_file
        count = 0

        def fail_second(*args):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError('simulated disk failure')
            return write(*args)
        with patch.object(engine, 'write_file', fail_second):
            result = self.apply(prepared)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(original, self.snapshot())
        self.assertEqual(pending_transactions(self.project), [])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(list((self.project / 'validations').glob('*.json')), [])
        self.assertEqual(self.apply(prepared)['status'], 'applied')

    def test_partial_failure_blocks_every_core_reader_until_recovery(self):
        prepared = self.prepare()
        before = self.snapshot()
        tx = self.crash_after(prepared, 2)
        readers = [lambda: ModelQuery(self.project),
                   lambda: validate_project(self.project, quiet=True),
                   lambda: compile_proposal(self.proposal, self.project),
                   lambda: validate_proposal(self.proposal, self.project),
                   lambda: impact(self.project, 'n_dom_002'),
                   lambda: prepare_apply(self.project, prepared['changeSet'])]
        for reader in readers:
            with self.assertRaises(RecoveryRequiredError):
                reader()
        result = recover_transaction(self.project, tx)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_recovery_does_not_overwrite_foreign_edits_or_partially_restore(self):
        prepared = self.prepare()
        tx = self.crash_after(prepared, 2)
        path = 'model/nodes/n_dom_002.json'
        node = self.read(path)
        node['title'] = 'foreign edit after interruption'
        self.write(path, node)
        conflict_snapshot = self.snapshot()
        result = recover_transaction(self.project, tx)
        self.assertEqual(result['status'], 'conflicted')
        self.assertIn(path, result['conflicts'])
        self.assertEqual(self.snapshot(), conflict_snapshot)
        with self.assertRaises(RecoveryRequiredError):
            ModelQuery(self.project)
        journal = engine.load_manifest(self.project, tx)
        entry = next(item for item in journal['files'] if item['path'] == path)
        (self.project / path).write_bytes(engine.unpack(entry['after']))
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')

    def test_recovery_preserves_unrelated_external_data(self):
        tx = self.crash_after(self.prepare(), 1)
        path = 'model/nodes/n_ux_005.json'
        node = self.read(path)
        node['title'] = 'unrelated edit'
        self.write(path, node)
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')
        self.assertEqual(self.read(path), node)

    def test_recovery_can_restart_after_second_io_failure(self):
        before = self.snapshot()
        tx = self.crash_after(self.prepare(), 2)
        with patch.object(engine, 'write_file', side_effect=OSError('disk still unavailable')):
            self.assertEqual(recover_transaction(self.project, tx)['status'], 'recovery_required')
        self.assertIn(tx, pending_transactions(self.project))
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)

    def test_failure_after_all_writes_rolls_back_history_too(self):
        prepared = self.prepare()
        original = self.snapshot()
        history_path = self.project / f'changes/{prepared["changeSet"]["id"]}.json'
        write, failed = engine.write_file, []

        def fail_last_write(root, path, data):
            # The validation record is the last file written: every model file and the history are on disk.
            if path.startswith('validations/') and data is not None and not failed:
                self.assertTrue(history_path.exists())
                failed.append(True)
                raise OSError('injected failure at the last write')
            return write(root, path, data)
        with patch.object(engine, 'write_file', fail_last_write):
            result = self.apply(prepared)
        self.assertTrue(failed)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(original, self.snapshot())
        self.assertFalse(history_path.exists())
        self.assertEqual(list((self.project / 'validations').glob('*.json')), [])

    def test_failed_commit_marker_recovers_even_after_all_outputs_written(self):
        prepared = self.prepare()
        original = self.snapshot()
        save = engine.save_manifest

        def fail_commit(project, manifest):
            if manifest['status'] == 'committed':
                raise OSError('commit marker failed')
            return save(project, manifest)
        with patch.object(engine, 'save_manifest', fail_commit):
            result = self.apply(prepared)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(original, self.snapshot())

    def test_unwritable_first_journal_cannot_modify_model(self):
        original = self.snapshot()
        with patch.object(engine, 'save_manifest', side_effect=OSError('no space')):
            self.expect_error('JOURNAL_WRITE_FAILED', self.apply)
        self.assertEqual(original, self.snapshot())

    def test_corrupt_manifest_hash_is_rejected_before_any_restore(self):
        tx = self.crash_after(self.prepare(), 2)
        path = f'transactions/{tx}/manifest.json'
        manifest = self.read(path)
        manifest['files'][0]['afterHash'] = '0' * 64
        self.write(path, manifest)
        before = self.snapshot()
        with self.assertRaisesRegex(ApplyError, 'manifest checksum mismatch'):
            recover_transaction(self.project, tx)
        self.assertEqual(before, self.snapshot())
        with self.assertRaises(RecoveryRequiredError):
            ModelQuery(self.project)

    def test_tampered_manifest_matrix_is_refused_by_recover_without_touching_the_model(self):
        # Every refusal is INVALID_TRANSACTION, names the manifest, and leaves the
        # interrupted files exactly as they are; the header (manifestHash) is valid.
        def erased_marker(manifest):
            manifest['files'][0]['erased'] = {'entity': 'node', 'targetId': 'n_dom_002', 'nodeId': 'n_dom_002'}

        matrix = (
            ('manifest identity mismatch', lambda m: m.update(changeSetId='chg_' + '0' * 32)),
            ('invalid erased snapshot marker', erased_marker),
        )
        for message, tamper in matrix:
            with self.subTest(message=message):
                self.setUp()
                tx = self.crash_after(self.prepare(), 2)
                path = f'transactions/{tx}/manifest.json'
                manifest = self.read(path)
                tamper(manifest)
                manifest['manifestHash'] = engine.manifest_checksum(manifest)
                self.write(path, manifest)
                self.assertEqual(pending_transactions(self.project), [tx])
                error = self.expect_error('INVALID_TRANSACTION', recover_transaction, self.project, tx)
                self.assertIn(message, str(error))
                self.assertIn(path, str(error))
                self.assertEqual(self.read(path), manifest)
                with self.assertRaises(RecoveryRequiredError):
                    ModelQuery(self.project)

    def test_recovery_rejects_path_escape(self):
        tx = self.crash_after(self.prepare(), 1)
        path = f'transactions/{tx}/manifest.json'
        manifest = self.read(path)
        manifest['files'][0]['path'] = '../outside.json'
        engine.save_manifest(self.project, manifest)
        with self.assertRaises(StoreError):
            recover_transaction(self.project, tx)
        self.assertFalse((self.project.parent / 'outside.json').exists())

    def test_os_exit_at_each_file_boundary_and_before_commit(self):
        prepared = self.prepare()
        original = self.snapshot()
        prepared_path = Path(self.temp.name) / 'prepared.json'
        prepared_path.write_bytes(encode_json(prepared))
        # Three model operations, one history, one validation record. os._exit
        # skips Python cleanup: the next process must obtain the OS lock safely.
        code = '''
import os, sys
sys.path.insert(0, sys.argv[1])
from inspan.core import apply_engine as engine
from inspan.core.query import load
project, filename, boundary = sys.argv[2], sys.argv[3], int(sys.argv[4])
prepared = load(filename)
approval = {'status':'approved','requestHash':prepared['requestHash'],
            'approvedBy':'subprocess','approvedAt':'2026-10-20T12:00:00Z'}
write = engine.write_file
calls = 0
def crash(*args):
    global calls
    write(*args)
    calls += 1
    if calls == boundary:
        os._exit(73)
engine.write_file = crash
engine.apply_changeset(project, prepared, approval)
'''
        for boundary in range(1, 6):
            with self.subTest(boundary=boundary):
                process = subprocess.run([sys.executable, '-c', code, str(ROOT / 'src'),
                                          str(self.project), str(prepared_path), str(boundary)],
                                         capture_output=True, text=True, timeout=15)
                self.assertEqual(process.returncode, 73, process.stderr)
                tx = pending_transactions(self.project)[0]
                self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')
                self.assertEqual(self.snapshot(), original)


class StoreIsolationTests(ProjectCase):
    def test_second_process_cannot_read_or_write_during_gate(self):
        code = '''
import sys
sys.path.insert(0, sys.argv[1])
from inspan.core.query import ModelQuery
from inspan.core.model_store import StoreBusyError
try:
    ModelQuery(sys.argv[2])
except StoreBusyError:
    sys.exit(42)
sys.exit(1)
'''
        with project_access(self.project):
            process = subprocess.run([sys.executable, '-c', code, str(ROOT / 'src'), str(self.project)],
                                     capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 42, process.stderr)
        self.assertEqual(len(ModelQuery(self.project).nodes), 5)

    def test_second_writer_is_rejected_while_first_holds_gate(self):
        prepared = self.prepare()
        prepared_path = Path(self.temp.name) / 'prepared.json'
        prepared_path.write_bytes(encode_json(prepared))
        code = '''
import sys
sys.path.insert(0, sys.argv[1])
from inspan.core.apply_engine import apply_changeset
from inspan.core.query import load
from inspan.core.model_store import StoreBusyError
try:
    apply_changeset(sys.argv[2], load(sys.argv[3]))
except StoreBusyError:
    sys.exit(42)
sys.exit(1)
'''
        original = self.snapshot()
        with project_access(self.project):
            process = subprocess.run([sys.executable, '-c', code, str(ROOT / 'src'),
                                      str(self.project), str(prepared_path)],
                                     capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 42, process.stderr)
        self.assertEqual(original, self.snapshot())

    def test_symlinked_entity_or_directory_cannot_be_modified(self):
        if not hasattr(os, 'symlink'):
            self.skipTest('symlinks unavailable')
        change = self.compile()
        target = self.project / 'model/nodes/n_dom_002.json'
        outside = Path(self.temp.name) / 'external.json'
        target.rename(outside)
        try:
            target.symlink_to(outside)
        except OSError:
            self.skipTest('symlink permission unavailable')
        original = outside.read_bytes()
        with self.assertRaises(StoreError):
            prepare_apply(self.project, change)
        self.assertEqual(original, outside.read_bytes())

    def test_invalid_schema_data_reports_errors_instead_of_crashing(self):
        path = 'model/nodes/n_dom_002.json'
        node = self.read(path)
        node['content'] = {'states': {}, 'transitions': [None]}
        self.write(path, node)
        self.assertTrue(validate_project(self.project, quiet=True)[0])

    def test_cli_compile_prepare_approve_apply_validate_and_recover(self):
        def run(script, *args, expected=0):
            process = subprocess.run([sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan.core.' + Path(script).stem, *map(str, args)],
                                     capture_output=True, text=True, timeout=15)
            self.assertEqual(process.returncode, expected, process.stderr + process.stdout)
            return process

        plan = run('proposal_compiler.py', PROPOSAL, '--project', self.project)
        plan_path = Path(self.temp.name) / 'plan.json'
        plan_path.write_text(plan.stdout, encoding='utf-8')
        prepared_run = run('apply_engine.py', '--project', self.project, 'prepare', plan_path)
        prepared = json.loads(prepared_run.stdout)
        prepared_path = Path(self.temp.name) / 'prepared.json'
        prepared_path.write_text(prepared_run.stdout, encoding='utf-8')
        denied = run('apply_engine.py', '--project', self.project, 'apply', prepared_path, expected=2)
        self.assertEqual(json.loads(denied.stderr)['error']['code'], 'APPROVAL_REQUIRED')
        approval_path = Path(self.temp.name) / 'approval.json'
        approval_path.write_bytes(encode_json(self.approve(prepared)))
        applied = run('apply_engine.py', '--project', self.project, 'apply', prepared_path,
                      '--approval', approval_path)
        result = json.loads(applied.stdout)
        self.assertEqual(result['status'], 'applied')
        run('validate.py', self.project)
        recovered = run('apply_engine.py', '--project', self.project, 'recover', result['transactionId'])
        self.assertEqual(json.loads(recovered.stdout)['status'], 'applied')
        run('apply_engine.py', '--project', self.project, 'apply', prepared_path,
            '--approval', approval_path, expected=2)


class CaseFoldedPathTests(ProjectCase):
    """Two IDs that differ only by letter case name one file on macOS and Windows: one record was lost while the
    request applied and the journal recorded both."""

    def test_create_that_differs_only_by_case_is_refused(self):
        change = self.compile()
        change = change.get('changeSet', change)
        create = next(op for op in change['operations'] if op['entity'] == 'node' and op['action'] == 'create')
        twin = deepcopy(create)
        twin['id'] = create['id'] + 'x'
        twin['targetId'] = 'n_' + create['targetId'][2:].swapcase()
        self.assertNotEqual(twin['targetId'], create['targetId'])
        twin['data']['id'] = twin['targetId']
        prefix, number = create['data']['key'].rsplit('-', 1)
        twin['data']['key'] = f'{prefix}-{int(number) + 50:03d}'
        change['operations'].append(twin)
        before = self.snapshot()
        with self.assertRaises(ApplyError) as error:
            prepare_apply(self.project, change)
        self.assertEqual(error.exception.code, 'TARGET_EXISTS')
        self.assertIn('letter case', str(error.exception))
        self.assertEqual(self.snapshot(), before)


class AiActorApprovalTests(unittest.TestCase):
    """An approval whose approvedBy names an AI is an AI decision: without approvedVia ai_decision it would skip the
    decidable check (a Config change under decider ai was applied this way)."""

    def test_ai_actor_without_ai_decision_is_refused(self):
        prepared = {'requestHash': 'a' * 64, 'approvalRequirement': {'required': True}}
        base = {'status': 'approved', 'requestHash': 'a' * 64, 'approvedAt': '2026-12-02T00:00:00Z'}
        for via in (None, 'interactive_tty', 'non_interactive', 'gui'):
            for name in ('ai:bot', ' AI:bot'):
                record = {**base, 'approvedBy': name, **({'approvedVia': via} if via else {})}
                with self.subTest(via=via, name=name), self.assertRaises(ApplyError) as error:
                    engine.approval_for(prepared, record)
                self.assertEqual(error.exception.code, 'APPROVAL_REQUIRED')
        person = {**base, 'approvedBy': 'Alice'}
        self.assertEqual(engine.approval_for(prepared, person)['approvedBy'], 'Alice')


if __name__ == '__main__':
    unittest.main()
