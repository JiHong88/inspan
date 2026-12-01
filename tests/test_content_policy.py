"""A policy migration validates the whole final model under the OLD approval.

These filesystem journeys keep the same boundary for policy, design, connections,
history and recovery. Approvals here are synthetic test evidence only.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from unittest.mock import patch

from test_config_transactions import ConfigProjectCase
from test_impact_review import ReviewProjectCase
from test_restructuring import RestructuringCase
from test_content_validation import binding, settings
from inspan.core import content_validation as content
from inspan.core.apply_engine import ApplyError, apply_changeset, prepare_apply, recover_transaction, request_hash
from inspan.core.query import ModelQuery
from inspan.core.erasure import prepare_erasure
from inspan.core.history import HistoryQuery
from inspan.core.model_store import document_hash, encode_json, RecoveryRequiredError
from inspan.core.node_trash import prepare_node_deletion, prepare_node_restore
from inspan.core.proposal_compiler import CompileError
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_project


class PolicyJourney:
    def selection(self, *bindings, unmapped='warn', suffix='policy'):
        return self.proposal_with([self.config_update([
            {'op': 'add', 'path': '/validation', 'value': settings(*bindings, unmapped=unmapped)['validation']}
        ], revision=self.read('config.json')['revision'])], suffix)

    def fix(self, node_id='n_product'):
        node = self.read(f'model/nodes/{node_id}.json')
        return self.operation('update_node', nodeId=node_id, expectedRevision=node['revision'], changes=[
            {'op': 'add', 'path': '/content/acceptanceCriteria', 'value': ['A task can be completed']},
        ])

    def migration(self):
        proposal = self.selection(binding(schema='core.acceptance-criteria'))
        proposal['operations'].append(self.fix())
        return proposal


class ContentPolicyTests(PolicyJourney, ConfigProjectCase):
    def test_stricter_config_alone_is_rejected_by_compiler_and_direct_apply_without_writes(self):
        proposal = self.selection(binding(schema='core.acceptance-criteria'))
        before = self.snapshot()
        with self.assertRaisesRegex(CompileError, 'n_product:content:/content'):
            self.compile(proposal)
        change = self.compile()
        change['operations'][0]['patch'] = proposal['operations'][0]['changes']
        self.expect_error('INVALID_MODEL', prepare_apply, self.project, change)
        self.assertEqual(self.snapshot(), before)

    def test_final_config_and_nodes_are_order_independent_and_record_exact_rule(self):
        proposal = self.migration()
        change = self.compile(proposal)
        proposal['operations'].reverse()
        self.assertEqual(change['operations'], self.compile(proposal)['operations'])
        prepared = prepare_apply(self.project, change)
        # A direct ChangeSet may order Config after Nodes: still validate the final model.
        reverse = deepcopy(change)
        reverse['operations'].reverse()
        self.assertEqual(prepared['contentValidation'], prepare_apply(self.project, reverse)['contentValidation'])
        before = self.design_bytes()
        result = self.apply(prepared)
        report = self.read(f'validations/{result["transactionId"]}.json')
        product = next(n for n in report['nodes'] if n['nodeId'] == 'n_product')
        self.assertEqual(product['revision'], 2)
        self.assertEqual(product['contentValidation']['status'], 'passed')
        self.assertEqual(product['contentValidation']['contract']['schemaId'], 'core.acceptance-criteria')
        self.assertEqual(product['contentValidation']['contract']['version'], '0.0.1')
        self.assertEqual(len(product['contentValidation']['contract']['schemaHash']), 64)
        self.assertEqual(product['semantic'], 'unverified')
        self.assertEqual(report['scope']['implementation'], 'unverified')
        for path, raw in before.items():
            if path != 'model/nodes/n_product.json':
                self.assertEqual((self.project / path).read_bytes(), raw)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        trace = HistoryQuery(self.project).trace(result['changeSetId'])
        self.assertEqual(trace['validationReport'], report)

    def test_schema_only_change_never_revises_nodes_lifecycles_or_connections(self):
        node = self.read('model/nodes/n_product.json')
        node['lifecycle'] = 'approved'
        self.write('model/nodes/n_product.json', node)
        before = self.design_bytes()
        request = self.prepared(self.selection(binding()))
        self.assertEqual(request['impacts'], [])
        self.assertNotIn('lifecycleChanges', request)
        self.apply(request)
        self.assertEqual(self.design_bytes(), before)

    def test_unknown_duplicate_and_malformed_selections_are_rejected_on_both_entrypoints(self):
        for entries in ([binding(schema='core.unknown')], [binding(version='9.0.0')],
                        [binding(), binding(schema='core.acceptance-criteria')],
                        [{**binding(), 'file': 'my.schema.json'}]):
            with self.subTest(entries=entries):
                proposal = self.selection(*entries)
                before = self.snapshot()
                with self.assertRaises(CompileError):
                    self.compile(proposal)
                change = self.compile()
                change['operations'][0]['patch'] = proposal['operations'][0]['changes']
                with self.assertRaises(ApplyError):
                    prepare_apply(self.project, change)
                self.assertEqual(self.snapshot(), before)

    def test_unmapped_error_checks_unchanged_nodes_and_needs_no_empty_layers(self):
        with self.assertRaisesRegex(CompileError, 'content schema unavailable'):
            self.compile(self.selection(binding(), unmapped='error'))
        selections = [binding(n['layer'], n['type']) for n in ModelQuery(self.project).list_nodes()]
        request = self.prepared(self.selection(*selections, unmapped='error'))
        before = self.design_bytes()
        self.apply(request)
        self.assertEqual(self.design_bytes(), before)
        self.assertEqual(validate_project(self.project, quiet=True), ([], []))

    def test_unchanged_effective_policy_is_not_a_schema_migration(self):
        self.policy('autonomous', requiresExplicitApprovalFor=['schema_migration'])
        request = self.prepared(self.selection())
        self.assertNotIn('schema_migration', request['approvalRequirement']['riskFlags'])
        self.assertFalse(request['approvalRequirement']['required'])
        self.assertEqual(apply_changeset(self.project, request)['status'], 'applied')

    def test_tightening_the_content_policy_is_not_a_schema_migration(self):
        # A new binding for an unmapped type only tightens validation, and the whole final
        # model must pass it before Apply: reviewed as a Config change, not an explicit risk.
        self.policy('autonomous', requiresExplicitApprovalFor=['schema_migration'])
        request = self.prepared(self.migration())
        self.assertNotIn('schema_migration', request['approvalRequirement']['riskFlags'])
        self.assertFalse(request['approvalRequirement']['required'])
        self.assertEqual(apply_changeset(self.project, request)['status'], 'applied')

    def test_schema_migration_uses_old_risk_settings_and_cannot_self_authorize(self):
        self.policy('autonomous', requiresExplicitApprovalFor=['schema_migration'])
        self.apply(self.prepared(self.migration()))  # establishes a binding (tightening, no risk)
        # Dropping that binding changes the contract existing Nodes were checked under.
        proposal = self.selection(suffix='drop')
        proposal['operations'][0]['changes'].append({
            'op': 'replace', 'path': '/approval/requiresExplicitApprovalFor', 'value': []})
        request = self.prepared(proposal)
        self.assertIn('schema_migration', request['approvalRequirement']['explicitRiskFlags'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, request)
        self.apply(request)
        self.apply(self.prepared(self.selection(binding(schema='core.acceptance-criteria'), suffix='again')))
        later = self.prepared(self.selection(suffix='later'))
        self.assertIn('schema_migration', later['approvalRequirement']['riskFlags'])
        self.assertFalse(later['approvalRequirement']['required'])
        self.assertEqual(apply_changeset(self.project, later)['status'], 'applied')

    def test_operation_and_strict_gates_still_apply_when_risk_gate_is_disabled(self):
        for mode, selected in (('autonomous', ['config.update']), ('strict', [])):
            with self.subTest(mode=mode):
                self.policy(mode, requiresExplicitApprovalFor=[], requiresExplicitApprovalForOperations=selected)
                request = self.prepared(self.selection(binding()))
                self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, request)

    def test_drift_of_config_or_node_prevents_prepared_apply(self):
        for path in ('config.json', 'model/nodes/n_product.json'):
            with self.subTest(path=path):
                original = self.read(path)
                request = self.prepared(self.migration())
                changed = deepcopy(original)
                changed['revision'] += 1
                self.write(path, changed)
                self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, request, self.approve(request))
                self.write(path, original)

    def test_schema_definition_and_check_version_drift_invalidate_prepared_request(self):
        self.apply(self.prepared(self.selection(binding())))
        request = self.prepared(self.proposal_with([self.fix()], 'node'))
        load = content._load
        def changed(name):
            value = load(name)
            if name == 'description.content.schema.json':
                value['description'] = 'Changed bundle under the same version must require a new request'
            return value
        # The bundle is read once per process; a changed bundle is a new process (a new install).
        self.addCleanup(content._bundle.cache_clear)
        for change in (patch.object(content, '_load', changed), patch.object(content, 'VALIDATOR_VERSION', '0.0.2')):
            content._bundle.cache_clear()
            with change:
                self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, request, self.approve(request))
            content._bundle.cache_clear()

    def test_prepared_request_without_content_evidence_requires_reprepare(self):
        request = self.prepared(self.migration())
        del request['contentValidation']
        request['requestHash'] = request_hash(request)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, request, self.approve(request))

    def test_tampered_evidence_cannot_be_approved_into_a_different_plan(self):
        request = self.prepared(self.migration())
        request['contentValidation']['policyHash'] = '0' * 64
        request['requestHash'] = request_hash(request)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, request, self.approve(request))

    def test_crash_at_each_write_recovers_policy_nodes_history_and_validation_together(self):
        request = self.prepared(self.migration())
        before = self.snapshot()
        for boundary in range(1, 5):  # Config, Node, ChangeSet, validation report.
            with self.subTest(boundary=boundary):
                transaction = self.crash_after(request, boundary)
                with self.assertRaises(RecoveryRequiredError):
                    ModelQuery(self.project).get_content_schemas()
                self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
                self.assertEqual(self.snapshot(), before)
                self.assertFalse((self.project / f'validations/{transaction}.json').exists())
                self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(self.app.read_bytes(), b'# unrelated application\n')

    def test_recovery_does_not_overwrite_external_policy_edits(self):
        transaction = self.crash_after(self.prepared(self.migration()), 1)
        config = self.read('config.json')
        config['validation'] = settings(binding())['validation']
        self.write('config.json', config)
        before = self.snapshot()
        result = recover_transaction(self.project, transaction)
        self.assertEqual(result['status'], 'conflicted')
        self.assertIn('config.json', result['conflicts'])
        self.assertEqual(self.snapshot(), before)

    def test_whole_rollback_restores_policy_and_shape_with_new_revisions(self):
        original_node = self.read('model/nodes/n_product.json')
        source = self.apply(self.prepared(self.migration()))
        old_report = self.read(f'validations/{source["transactionId"]}.json')
        request = prepare_rollback(self.project, source['changeSetId'], 'Undo the content migration')
        self.assertIn('schema_migration', request['approvalRequirement']['riskFlags'])
        result = self.apply(request)
        self.assertNotIn('validation', self.read('config.json'))
        self.assertEqual(self.read('model/nodes/n_product.json'), {**original_node, 'revision': 3})
        self.assertEqual(self.read(f'validations/{source["transactionId"]}.json'), old_report)
        report = self.read(f'validations/{result["transactionId"]}.json')
        product = next(n for n in report['nodes'] if n['nodeId'] == 'n_product')
        self.assertEqual(product['contentValidation']['status'], 'unverified')

    def test_node_only_rollback_cannot_break_current_content_policy(self):
        source = self.apply(self.prepared(self.proposal_with([self.fix()], 'node')))
        self.apply(self.prepared(self.selection(binding(schema='core.acceptance-criteria'))))
        self.expect_error('INVALID_MODEL', prepare_rollback, self.project, source['changeSetId'], 'Restore old Node shape')

    def test_trash_is_not_retrovalidated_but_restore_uses_final_policy(self):
        deletion = self.apply(prepare_node_deletion(self.project, 'n_unrelated'))
        entry = ModelQuery(self.project).get_trash()[0]
        old_node = deepcopy(entry['node'])
        self.apply(self.prepared(self.selection(binding('L5', schema='core.acceptance-criteria'))))
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(ModelQuery(self.project).get_trash()[0]['node'], old_node)
        before = self.snapshot()
        with self.assertRaises((CompileError, ApplyError)):
            prepare_node_restore(self.project, entry['id'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(HistoryQuery(self.project).trace(deletion['changeSetId'])['changeSet']['status'], 'applied')
        proposal = self.selection(binding('L5'), suffix='restore')
        proposal['operations'].append(self.operation('restore_node', trashId=entry['id'], expectedRevision=entry['revision']))
        result = self.apply(self.prepared(proposal))
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(ModelQuery(self.project).get_node('n_unrelated')['content'], old_node['content'])

    def test_erasure_removes_node_validation_evidence_and_preserves_other_history(self):
        source = self.apply(self.prepared(self.selection(binding('L5'))))
        request = prepare_erasure(self.project, 'n_unrelated')
        self.assertIn('contentValidation', request)
        self.assertEqual(self.apply(request)['status'], 'applied')
        report = HistoryQuery(self.project).trace(source['changeSetId'])['validationReport']
        self.assertNotIn('n_unrelated', [n['nodeId'] for n in report['nodes']])
        self.assertIn('n_product', [n['nodeId'] for n in report['nodes']])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_erasure_preparation_also_binds_schema_definitions(self):
        request = prepare_erasure(self.project, 'n_unrelated')
        with patch.object(content, 'VALIDATOR_VERSION', '0.0.2'):
            self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, request, self.approve(request))


class ContentReviewTests(PolicyJourney, ReviewProjectCase):
    def test_related_schema_change_stales_review_without_touching_the_node(self):
        record = self.save_review()
        before = self.design_bytes()
        self.record(self.selection(binding('L6')))
        self.assertEqual(self.design_bytes(), before)
        self.assertEqual(self.state()['state'], 'stale')
        self.assertIn('design_context_changed', self.state()['staleReasons'])
        self.assertEqual(self.state()['latestRecord'], record)

    def test_unrelated_binding_and_project_name_do_not_stale_review(self):
        self.save_review()
        self.record(self.selection(binding('L5')))
        self.record(self.next_config())
        self.assertEqual(self.state()['state'], 'current')

    def test_old_review_without_schema_evidence_is_readable_and_stale(self):
        record = self.save_review()
        for item in record['context']:
            item.pop('contentValidation', None)
        record['request']['basis']['contextHash'] = document_hash(record['context'])
        record['requestHash'] = document_hash(record['request'])
        self.review_path(record).write_bytes(encode_json(record))
        self.assertEqual(self.state()['latestRecord'], record)
        self.assertEqual(self.state()['state'], 'stale')

    def test_schema_change_after_review_prepare_rejects_stale_submission(self):
        request = self.request()
        self.record(self.selection(binding('L6')))
        self.reject('STALE_REVIEW', request)

    def test_same_node_and_config_with_changed_validator_version_stales_review(self):
        self.save_review()
        with patch.object(content, 'VALIDATOR_VERSION', '0.0.2'):
            self.assertEqual(self.state()['state'], 'stale')


class ContentRestructuringTests(RestructuringCase):
    def with_rule(self, proposal):
        proposal['operations'].append(self.op('config', 'update_config', expectedRevision=1, changes=[
            {'op': 'add', 'path': '/validation', 'value': settings(binding('L1'))['validation']},
        ]))
        return proposal

    def add_descriptions(self, proposal):
        for op in proposal['operations']:
            if op['action'] == 'update_node':
                op['changes'].append({'op': 'add', 'path': '/content/description', 'value': 'Retained responsibility'})
            elif op['action'] == 'create_node':
                op['node']['content']['description'] = 'Extracted responsibility'
        # Beta survives a split, so the whole-model rule applies to it too.
        if proposal['restructuring']['kind'] == 'split':
            proposal['operations'].append(self.op('beta_content', 'update_node', nodeId='n_beta', expectedRevision=1,
                changes=[{'op': 'add', 'path': '/content/description', 'value': 'Independent responsibility'}]))
        # The new descriptive fields also need explicit responsibility ownership.
        for mapping in proposal['restructuring']['responsibilities']:
            for anchor in list(mapping['after']):
                if anchor['path'] in ('/content/task', '/content/notification'):
                    mapping['after'].append({'nodeId': anchor['nodeId'], 'path': '/content/description'})

    def test_split_validates_all_final_nodes_and_preserves_the_declared_rewiring(self):
        proposal = self.with_rule(self.split())
        self.assert_compile_rejected(proposal, 'content')
        self.add_descriptions(proposal)
        request = prepare_apply(self.project, self.compiled(proposal))
        self.apply(request)
        query = ModelQuery(self.project)
        new_id = query.edges['e_consumer']['to']
        self.assertNotEqual(new_id, 'n_alpha')
        self.assertEqual(query.edges['e_consumer']['watchPaths'], ['/content/notification'])
        self.assertEqual(query.get_views(new_id)[0]['id'], 'v_shared')
        self.assertEqual(query.get_artifacts(new_id)[0]['id'], 'a_shared')
        self.assertEqual(query.impact('n_alpha', ['/content/task']), [])
        self.assertIn('n_consumer', [n['nodeId'] for n in query.impact(new_id, ['/content/notification'])])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_merge_validates_retained_node_and_keeps_retired_content_in_trash(self):
        proposal = self.with_rule(self.merge())
        self.assert_compile_rejected(proposal, 'content')
        self.add_descriptions(proposal)
        request = prepare_apply(self.project, self.compiled(proposal))
        self.apply(request)
        query = ModelQuery(self.project)
        self.assertNotIn('n_beta', query.nodes)
        self.assertNotIn('e_beta', query.edges)
        self.assertNotIn('description', query.get_trash()[0]['node']['content'])
        self.assertEqual(query.get_content_schemas('n_alpha')['node']['contentValidation']['status'], 'passed')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
