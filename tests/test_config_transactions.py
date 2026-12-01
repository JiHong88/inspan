"""Project settings cannot authorize themselves or their bundled design changes.

The old project/default and all seven layer policies govern Config updates. New
settings govern subsequent transactions. Policy and model recover together.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from test_view_transactions import ViewProjectCase
from test_apply_engine import engine
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction, request_hash
from inspan.core.impact_paths import edge_ids
from inspan.code.implementation_check import DEFAULT_LIFECYCLES, managed_settings
from inspan.cli.query import effective_config
from inspan.core.query import ModelQuery
from inspan.core.model_store import decode_json, encode_json, pending_transactions, RecoveryRequiredError
from inspan.core.project import init_project
from inspan.core.proposal_compiler import CompileError, compile_proposal, digest
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal


class ConfigProjectCase(ViewProjectCase):
    def setUp(self):
        super().setUp()
        self.proposal = self.proposal_for([
            {'op': 'replace', 'path': '/project/name', 'value': 'Renamed project'},
        ])
        self.app = Path(self.temp.name) / 'app.py'
        self.app.write_bytes(b'# unrelated application\n')

    def approve(self, prepared):
        # A Config change that weakens the approval policy is a person's at a terminal (approvalRequirement
        # humanTerminal), so the synthetic test approvals of these cases claim one.
        return {**super().approve(prepared), 'approvedVia': 'interactive_tty'}

    def proposal_with(self, operations, suffix='edit'):
        return {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_config_{suffix}',
            'status': 'ready', 'summary': 'Update project settings safely',
            'questions': [], 'operations': operations,
        }

    def config_update(self, changes=None, revision=1):
        return self.operation('update_config', expectedRevision=revision, changes=changes or [
            {'op': 'replace', 'path': '/project/name', 'value': 'Renamed project'},
        ])

    def proposal_for(self, changes):
        return self.proposal_with([self.config_update(changes)])

    def mixed_proposal(self):
        # The Compiler must resolve the View/Edge's temporary Node references.
        return self.proposal_with([
            self.config_update(),
            self.create(sections=[{'title': 'New rule', 'nodeIds': ['tmp:new_rule']}]),
            self.operation('link_nodes', **{'from': 'tmp:new_rule', 'to': 'n_foundation', 'type': 'depends_on'}),
            self.node_create(),
            self.operation('update_node', nodeId='n_foundation', expectedRevision=1,
                           changes=[{'op': 'replace', 'path': '/title', 'value': 'Revised foundation'}]),
        ], 'mixed')

    def assert_original_model(self, before):
        for path, data in before.items():
            if path.startswith('model/'):
                self.assertEqual((self.project / path).read_bytes(), data, path)
        self.assertEqual(self.app.read_bytes(), b'# unrelated application\n')


class ConfigContractTests(ConfigProjectCase):
    def test_query_compile_and_prepare_are_read_only_and_target_the_singleton(self):
        before = self.snapshot()
        original = deepcopy(self.proposal)
        change, info = compile_proposal(self.proposal, self.project)
        prepared = prepare_apply(self.project, change)
        self.assertEqual(change['operations'], [{
            'id': 'op_update_config', 'entity': 'config', 'action': 'update', 'targetId': 'project',
            'expectedRevision': 1, 'beforeHash': digest(self.read('config.json')),
            'patch': self.proposal['operations'][0]['changes'],
        }])
        self.assertEqual(change['trigger']['entity'], 'config')
        self.assertEqual(change['trigger']['targetId'], 'project')
        self.assertEqual(info['temporaryIds'], {})
        self.assertEqual(ModelQuery(self.project).get_config(), self.read('config.json'))
        self.assertEqual(prepared['impacts'], [])
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], [])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.proposal, original)
        self.assertEqual(list((self.project / 'transactions').glob('*')), [])

    def test_name_and_adapter_update_preserve_models_and_do_not_install_an_adapter(self):
        before = self.snapshot()
        proposal = self.proposal_for([
            {'op': 'replace', 'path': '/project/name', 'value': '새 프로젝트'},
            {'op': 'replace', 'path': '/ai/adapter', 'value': 'codex'},
        ])
        result = self.apply(self.prepared(proposal))
        self.assertEqual(result['status'], 'applied')
        config = ModelQuery(self.project).get_config()
        self.assertEqual(config['revision'], 2)
        self.assertEqual(config['schemaVersion'], '0.0.1')
        self.assertEqual(config['project'], {'name': '새 프로젝트'})
        self.assertEqual(config['ai'], {'adapter': 'codex'})
        self.assertEqual(config['approval'], decode_json(before['config.json'])['approval'])
        self.assertFalse((Path(self.temp.name) / 'AGENTS.md').exists())
        self.assert_original_model(before)

    def test_optional_policy_fields_can_be_added_edited_and_removed_without_changing_defaults(self):
        self.policy('balanced')
        proposal = self.proposal_for([
            {'op': 'add', 'path': '/approval/layerModes', 'value': {'L0': 'strict'}},
            {'op': 'add', 'path': '/approval/layerModes/L6', 'value': 'autonomous'},
            {'op': 'add', 'path': '/approval/requiresExplicitApprovalFor', 'value': ['external_deploy']},
            {'op': 'add', 'path': '/approval/requiresExplicitApprovalFor/-', 'value': 'destructive_change'},
        ])
        self.apply(self.prepared(proposal))
        config = self.read('config.json')
        self.assertEqual(config['approval']['layerModes'], {'L0': 'strict', 'L6': 'autonomous'})
        self.assertEqual(config['approval']['requiresExplicitApprovalFor'], ['external_deploy', 'destructive_change'])
        second = self.proposal_with([self.config_update([
            {'op': 'remove', 'path': '/approval/layerModes'},
            {'op': 'remove', 'path': '/approval/requiresExplicitApprovalFor'},
        ], revision=2)], 'remove_optional')
        prepared = self.prepared(second)
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.apply(prepared)
        self.assertEqual(self.read('config.json')['approval'], {'defaultMode': 'balanced'})
        self.assertEqual(self.read('config.json')['revision'], 3)

    def test_implementation_managed_is_set_narrowed_and_removed_through_update_config(self):
        """Config implementation.managed marks a project inspan manages from the start: `roots` is required,
        `lifecycles` defaults to draft, review and approved, and the store validates with the key and without it."""
        self.assertIsNone(managed_settings(self.read('config.json')), 'no key: not a managed project')
        self.apply(self.prepared(self.proposal_for([
            {'op': 'add', 'path': '/implementation', 'value': {'managed': {'roots': ['.']}}}])))
        config = self.read('config.json')
        self.assertEqual(config['implementation'], {'managed': {'roots': ['.']}})
        self.assertEqual(DEFAULT_LIFECYCLES, ('draft', 'review', 'approved'), 'a created Node is a draft: it owes code too')
        self.assertEqual(managed_settings(config), {'roots': ['.'], 'lifecycles': ['draft', 'review', 'approved']})
        self.assertEqual(effective_config(config)['implementation']['managed'], managed_settings(config),
                         'config --effective shows the lifecycles in effect')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.apply(self.prepared(self.proposal_with([self.config_update([
            {'op': 'replace', 'path': '/implementation/managed/roots', 'value': ['src', 'packages/*/src']},
            {'op': 'add', 'path': '/implementation/managed/lifecycles', 'value': ['approved']},
            {'op': 'add', 'path': '/implementation/findings', 'value': 'warn'},
        ], revision=2)], 'narrow')))
        config = self.read('config.json')
        self.assertEqual(managed_settings(config), {'roots': ['src', 'packages/*/src'], 'lifecycles': ['approved']})
        self.assertEqual(config['implementation']['findings'], 'warn', 'the other implementation keys stay beside it')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.apply(self.prepared(self.proposal_with([self.config_update([
            {'op': 'remove', 'path': '/implementation/managed'}], revision=3)], 'unmanage')))
        config = self.read('config.json')
        self.assertEqual((config['implementation'], managed_settings(config)), ({'findings': 'warn'}, None))
        self.assertNotIn('managed', effective_config(config)['implementation'])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_an_invalid_implementation_managed_never_reaches_disk(self):
        for value in ({}, True, ['.'], {'roots': []}, {'roots': 'src'}, {'roots': ['']}, {'roots': ['  ']},
                      {'roots': ['src', 'src']}, {'roots': ['x' * 201]}, {'roots': [3]}, {'lifecycles': ['draft']},
                      {'roots': ['.'], 'lifecycles': []}, {'roots': ['.'], 'lifecycles': ['deprecated']},
                      {'roots': ['.'], 'lifecycles': ['draft', 'draft']}, {'roots': ['.'], 'lifecycles': 'draft'},
                      {'roots': ['.'], 'since': 'chg_later'}):
            with self.subTest(managed=value):
                self.assert_bad_patch([{'op': 'add', 'path': '/implementation', 'value': {'managed': value}}],
                                      'INVALID_ENTITY')

    def test_whole_sections_are_validated_and_noop_updates_increment_revision(self):
        config = self.read('config.json')
        proposal = self.proposal_for([
            {'op': 'replace', 'path': '/' + section, 'value': config[section]}
            for section in ('project', 'approval', 'ai')
        ])
        self.apply(self.prepared(proposal))
        config['revision'] += 1
        self.assertEqual(self.read('config.json'), config)

    def test_config_can_be_changed_in_an_empty_project(self):
        folder = Path(self.temp.name) / 'empty'
        folder.mkdir()
        init_project(folder)
        self.project = folder / '.inspan'
        prepared = self.prepared()
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], [])
        self.assertEqual(len(prepared['approvalRequirement']['layerModes']), 7)
        self.apply(prepared)
        self.assertEqual(ModelQuery(self.project).list_nodes(), [])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_managed_fields_and_unknown_top_level_settings_are_not_writable(self):
        for path, value in (('/revision', 100), ('/schemaVersion', '9.0.0'), ('/id', 'project'),
                            ('', {}), ('/projectName', 'Alias'), ('/nodes', {}), ('/layers', {})):
            with self.subTest(path=path):
                self.assert_bad_patch([{'op': 'add', 'path': path, 'value': value}], 'INVALID_PATCH')

    def test_invalid_config_never_reaches_disk_even_with_a_direct_changeset(self):
        for path, value in (
            ('/project/name', ''), ('/project/name', 3), ('/ai/adapter', ''), ('/ai/adapter', []),
            ('/approval/defaultMode', 'auto'), ('/approval/defaultMode', None),
            ('/approval/layerModes', {'L7': 'strict'}), ('/approval/layerModes', {'L0': 'off'}),
            ('/approval/requiresExplicitApprovalFor', ['invented_risk']),
            ('/approval/requiresExplicitApprovalFor', ['destructive_change', 'destructive_change']),
            ('/approval/operationModes', {}), ('/project/extra', True), ('/ai/token', 'not_supported'),
            ('/approval', {}), ('/project', []), ('/ai', 'codex'),
        ):
            with self.subTest(path=path, value=value):
                self.assert_bad_patch([{'op': 'add', 'path': path, 'value': value}], 'INVALID_ENTITY')
        for path in ('/project', '/project/name', '/approval', '/approval/defaultMode', '/ai', '/ai/adapter'):
            with self.subTest(required=path):
                self.assert_bad_patch([{'op': 'remove', 'path': path}], 'INVALID_ENTITY')

    def test_invalid_pointers_parent_paths_array_indices_and_unsupported_patch_ops_fail(self):
        for item in (
            {'op': 'replace', 'path': '/approval/missing', 'value': True},
            {'op': 'add', 'path': '/ai/missing/child', 'value': True},
            {'op': 'add', 'path': '/approval/layer~2Modes', 'value': {}},
            {'op': 'remove', 'path': '/approval/requiresExplicitApprovalFor/01'},
            {'op': 'remove', 'path': '/approval/requiresExplicitApprovalFor/-'},
            {'op': 'replace', 'path': '/approval/requiresExplicitApprovalFor/99', 'value': 'external_deploy'},
            {'op': 'test', 'path': '/approval/defaultMode', 'value': 'balanced'},
        ):
            with self.subTest(patch=item):
                self.assert_bad_patch([item], 'INVALID_PATCH')

    def test_config_update_requires_revision_and_nonempty_changes_not_a_caller_identity(self):
        for edits in ({'expectedRevision': 0}, {'changes': []}, {'configId': 'project'}, {'tempId': 'tmp:config'}):
            proposal = deepcopy(self.proposal)
            proposal['operations'][0].update(edits)
            self.assertTrue(validate_proposal(proposal, self.project))
            with self.assertRaises(CompileError):
                self.compile(proposal)
        proposal = deepcopy(self.proposal)
        del proposal['operations'][0]['expectedRevision']
        self.assertTrue(validate_proposal(proposal))

    def test_only_one_update_per_config_and_no_config_create_or_delete(self):
        proposal = deepcopy(self.proposal)
        second = deepcopy(proposal['operations'][0])
        second['opId'] = 'op_second'
        proposal['operations'].append(second)
        with self.assertRaisesRegex(CompileError, 'one update per Config'):
            self.compile(proposal)
        change = self.compile()
        extra = deepcopy(change['operations'][0])
        extra['id'] = 'op_second'
        change['operations'].append(extra)
        self.expect_error('DUPLICATE_OPERATION', prepare_apply, self.project, change)
        for action in ('create', 'delete'):
            change = self.compile()
            op = change['operations'][0]
            op['action'] = action
            if action == 'create':
                op['data'] = self.read('config.json')
            self.expect_error('UNSUPPORTED_OPERATION', prepare_apply, self.project, change)
        change = self.compile()
        change['operations'][0]['targetId'] = 'another_project'
        self.expect_error('MISSING_TARGET', prepare_apply, self.project, change)

    def test_stale_revision_and_before_hash_cannot_overwrite_current_settings(self):
        proposal = deepcopy(self.proposal)
        proposal['operations'][0]['expectedRevision'] = 2
        with self.assertRaisesRegex(CompileError, 'expectedRevision mismatch'):
            self.compile(proposal)
        for field, value in (('expectedRevision', 2), ('beforeHash', '0' * 64)):
            change = self.compile()
            change['operations'][0][field] = value
            self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, change)
        change = self.compile()
        del change['operations'][0]['beforeHash']
        self.expect_error('MISSING_PRECONDITION', prepare_apply, self.project, change)
        change = self.compile()
        config = self.read('config.json')
        config['project']['name'] = 'External edit without revision increase'
        self.write('config.json', config)
        self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, change)


class ConfigApprovalTests(ConfigProjectCase):
    def test_balanced_reviews_even_additive_settings_without_destructive_risk(self):
        self.policy('balanced', requiresExplicitApprovalFor=[])
        prepared = self.prepared(self.proposal_for([
            {'op': 'add', 'path': '/approval/layerModes', 'value': {'L0': 'strict'}},
        ]))
        requirement = prepared['approvalRequirement']
        self.assertEqual(requirement['effectiveMode'], 'balanced')
        self.assertEqual(requirement['balancedReviewReasons'], ['config_change'])
        self.assertEqual(requirement['riskFlags'], [])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_adding_empty_risk_list_cannot_silently_disable_default_protection(self):
        self.policy('autonomous')
        prepared = self.prepared(self.proposal_for([
            {'op': 'add', 'path': '/approval/requiresExplicitApprovalFor', 'value': []},
        ]))
        self.assertEqual(prepared['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_new_layer_override_that_weakens_the_default_is_a_policy_removal(self):
        self.policy('balanced')
        prepared = self.prepared(self.proposal_for([
            {'op': 'add', 'path': '/approval/layerModes', 'value': {'L3': 'autonomous'}},
        ]))
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], ['destructive_change'])
        self.assertEqual(prepared['approvalRequirement']['layerModes']['L3'], 'balanced')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_additive_stronger_layer_policy_needs_no_new_gate_under_old_autonomous(self):
        self.policy('autonomous')
        prepared = self.prepared(self.proposal_for([
            {'op': 'add', 'path': '/approval/layerModes', 'value': {'L3': 'strict'}},
        ]))
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
        self.assertFalse(prepared['approvalRequirement']['required'])
        apply_changeset(self.project, prepared)
        self.assertEqual(self.read('config.json')['approval']['layerModes']['L3'], 'strict')

    def test_strict_cannot_authorize_its_own_switch_to_autonomous(self):
        self.policy('strict', requiresExplicitApprovalFor=[])
        prepared = self.prepared(self.proposal_for([
            {'op': 'replace', 'path': '/approval/defaultMode', 'value': 'autonomous'},
        ]))
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_removing_a_strict_override_on_an_empty_layer_still_requires_approval(self):
        self.assertEqual(ModelQuery(self.project).list_nodes(layer='L3'), [])
        self.policy('autonomous', layerModes={'L3': 'strict'}, requiresExplicitApprovalFor=[])
        for changes in (
            [{'op': 'remove', 'path': '/approval/layerModes/L3'}],
            [{'op': 'replace', 'path': '/approval/layerModes', 'value': {}}],
            [{'op': 'replace', 'path': '/approval', 'value': {'defaultMode': 'autonomous', 'requiresExplicitApprovalFor': []}}],
        ):
            prepared = self.prepared(self.proposal_for(changes))
            self.assertEqual(prepared['approvalRequirement']['layerModes']['L3'], 'strict')
            self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
            self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_project_default_also_governs_config_when_every_layer_overrides_it(self):
        self.policy('strict', layerModes={f'L{i}': 'autonomous' for i in range(7)}, requiresExplicitApprovalFor=[])
        prepared = self.prepared()
        self.assertEqual(set(prepared['approvalRequirement']['layerModes'].values()), {'autonomous'})
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_existing_risk_policy_cannot_be_removed_to_allow_a_bundled_edge_deletion(self):
        self.policy('autonomous')  # Missing explicit-risk list means the existing safe defaults.
        proposal = self.proposal_with([
            self.config_update([{'op': 'add', 'path': '/approval/requiresExplicitApprovalFor', 'value': []}]),
            self.operation('unlink_nodes', edgeId='e_consumer', expectedRevision=1),
        ])
        prepared = self.prepared(proposal)
        self.assertEqual(prepared['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])
        self.assertEqual({item['nodeId'] for item in prepared['impacts']}, {'n_consumer'})
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_autonomous_config_edits_obey_current_risks_but_do_not_invent_a_new_manual_gate(self):
        # Weakening approval is destructive under the current risk policy; renaming the
        # project is an ordinary value edit and adds no manual gate in Autonomous.
        self.policy('autonomous')
        weaken = self.prepared(self.proposal_for([  # the default list applies until the key is set
            {'op': 'add', 'path': '/approval/requiresExplicitApprovalFor', 'value': []}]))
        self.assertEqual(weaken['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, weaken)
        prepared = self.prepared()
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
        self.assertFalse(prepared['approvalRequirement']['required'])
        result = apply_changeset(self.project, prepared)
        self.assertEqual(self.read(f'changes/{result["changeSetId"]}.json')['approval'], {'status': 'not_required'})

    def test_new_stricter_settings_take_effect_on_the_next_transaction(self):
        self.policy('autonomous', requiresExplicitApprovalFor=[])
        proposal = self.proposal_with([
            self.config_update([{'op': 'replace', 'path': '/approval/defaultMode', 'value': 'strict'}]),
            self.node_create(),
        ])
        prepared = self.prepared(proposal)
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'autonomous')
        apply_changeset(self.project, prepared)
        node = self.node_create()
        node['tempId'] = 'tmp:later_rule'
        following = self.prepared(self.proposal_with([node], 'following'))
        self.assertEqual(following['approvalRequirement']['effectiveMode'], 'strict')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, following)

    def test_new_looser_settings_only_apply_after_the_current_request_is_approved(self):
        self.policy('strict', requiresExplicitApprovalFor=[])
        proposal = self.proposal_for([{'op': 'replace', 'path': '/approval/defaultMode', 'value': 'autonomous'}])
        prepared = self.prepared(proposal)
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.apply(prepared)
        following = self.prepared(self.proposal_with([self.node_create()], 'following'))
        self.assertFalse(following['approvalRequirement']['required'])
        self.assertEqual(apply_changeset(self.project, following)['status'], 'applied')

    def test_new_explicit_risk_requirement_starts_with_the_next_transaction(self):
        self.policy('autonomous', requiresExplicitApprovalFor=[])
        prepared = self.prepared(self.proposal_for([
            {'op': 'replace', 'path': '/approval/requiresExplicitApprovalFor', 'value': ['destructive_change']},
        ]))
        self.assertEqual(prepared['approvalRequirement']['explicitRiskFlags'], [])
        apply_changeset(self.project, prepared)
        # Removing the requirement again weakens approval: the new rule already governs it.
        next_proposal = self.proposal_with([self.config_update(
            [{'op': 'replace', 'path': '/approval/requiresExplicitApprovalFor', 'value': []}], revision=2)], 'next_risk')
        following = self.prepared(next_proposal)
        self.assertEqual(following['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, following)

    def test_operation_order_and_temporary_policy_values_never_change_the_authorizer(self):
        self.policy('balanced', requiresExplicitApprovalFor=[])
        proposal = self.mixed_proposal()
        proposal['operations'][0]['changes'] = [
            {'op': 'replace', 'path': '/approval/defaultMode', 'value': 'autonomous'},
            {'op': 'replace', 'path': '/approval/defaultMode', 'value': 'strict'},
        ]
        change = self.compile(proposal)
        first = prepare_apply(self.project, change)
        change['operations'].reverse()
        last = prepare_apply(self.project, change)
        self.assertEqual(first['approvalRequirement'], last['approvalRequirement'])
        self.assertEqual(first['impacts'], last['impacts'])
        self.assertEqual(first['approvalRequirement']['effectiveMode'], 'balanced')
        self.assertIn('config_change', first['approvalRequirement']['balancedReviewReasons'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, last)

    def test_metadata_changes_also_use_project_scope_but_do_not_propagate_to_nodes(self):
        self.policy('autonomous', layerModes={'L3': 'strict'}, requiresExplicitApprovalFor=[])
        prepared = self.prepared()
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], [])
        self.assertEqual(prepared['impacts'], [])
        self.assertNotIn('lifecycleChanges', prepared)

    def test_normal_model_changes_keep_existing_layer_scope_and_do_not_inherit_all_layers(self):
        self.policy('strict', layerModes={'L1': 'autonomous', 'L3': 'strict'}, requiresExplicitApprovalFor=[])
        prepared = self.prepared(self.proposal_with([self.node_create()]))
        self.assertEqual(prepared['approvalRequirement']['layerModes'], {'L1': 'autonomous'})
        self.assertFalse(prepared['approvalRequirement']['required'])

    def test_forged_prepared_policy_and_approval_status_do_not_bypass_reconstruction(self):
        prepared = self.prepared()
        forged = deepcopy(prepared)
        forged['approvalRequirement']['required'] = False
        forged['requestHash'] = request_hash(forged)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, forged)
        change = self.compile()
        change['approval'] = {'status': 'not_required'}
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepare_apply(self.project, change))
        rejected = {'status': 'rejected', 'requestHash': prepared['requestHash']}
        self.expect_error('APPROVAL_REJECTED', apply_changeset, self.project, prepared, rejected)

    def test_a_setting_change_that_alters_a_prepared_request_invalidates_it_and_its_approval(self):
        model_plan = self.compile(self.proposal_with([self.node_create()], 'model'))
        old = prepare_apply(self.project, model_plan)
        old_approval = self.approve(old)
        self.apply(self.prepared(self.proposal_for([{'op': 'replace', 'path': '/approval/defaultMode', 'value': 'strict'}])))
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, old, old_approval)
        refreshed = prepare_apply(self.project, model_plan)
        self.assertNotEqual(old['requestHash'], refreshed['requestHash'])
        self.expect_error('APPROVAL_CONFLICT', apply_changeset, self.project, refreshed, old_approval)

    def test_an_external_config_change_invalidates_a_prepared_request_and_whitespace_does_not(self):
        prepared = self.prepared()
        path = self.project / 'config.json'
        original = path.read_bytes()
        config = self.read('config.json')
        config['project']['name'] = 'Edited outside Core'
        self.write('config.json', config)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))
        path.write_bytes(original + b'\n')
        self.assertEqual(self.apply(prepared)['status'], 'applied')


class ConfigRecoveryTests(ConfigProjectCase):
    def test_mixed_config_node_edge_view_change_preserves_dependency_analysis(self):
        before = self.snapshot()
        prepared = self.prepared(self.mixed_proposal())
        self.assertEqual({item['nodeId'] for item in prepared['impacts']}, {'n_consumer'})
        self.assertEqual(edge_ids(prepared, 'n_consumer'), ['e_consumer'])
        self.assertIn('impact_review', prepared['approvalRequirement']['balancedReviewReasons'])
        result = self.apply(prepared)
        self.assertEqual(result['status'], 'applied')
        query = ModelQuery(self.project)
        self.assertEqual(query.config['revision'], 2)
        self.assertEqual(query.get_node('n_foundation')['revision'], 2)
        self.assertEqual(query.get_node('n_consumer')['revision'], 1)
        new_node = next(op['targetId'] for op in prepared['changeSet']['operations']
                        if op['entity'] == 'node' and op['action'] == 'create')
        self.assertEqual(len(query.get_views(new_node)), 1)
        self.assertEqual(query.get_edges(new_node)[0]['to'], 'n_foundation')
        for path, data in before.items():
            if path not in ('config.json', 'model/nodes/n_foundation.json'):
                self.assertEqual((self.project / path).read_bytes(), data)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_history_and_journal_retain_old_policy_and_before_after_settings(self):
        before = self.read('config.json')
        prepared = self.prepared()
        result = self.apply(prepared)
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['trigger']['entity'], 'config')
        self.assertEqual(history['operations'], prepared['changeSet']['operations'])
        self.assertEqual(history['validation']['status'], 'unverified')
        journal = engine.load_manifest(self.project, result['transactionId'])
        entry = next(item for item in journal['files'] if item['path'] == 'config.json')
        self.assertEqual(decode_json(engine.unpack(entry['before'])), before)
        self.assertEqual(decode_json(engine.unpack(entry['after'])), self.read('config.json'))
        self.assertEqual(journal['request']['approvalRequirement'], prepared['approvalRequirement'])
        report = self.read(f'validations/{result["transactionId"]}.json')
        self.assertEqual(report['reviewNodeIds'], [])
        # A Config operation can move every Node's contract, so every live Node is listed.
        self.assertEqual(report['coverage']['listed'], 'all')
        self.assertEqual(len(report['nodes']), report['coverage']['liveNodes'])
        self.assertTrue(all(n['revision'] == 1 and n['semantic'] == 'unverified' for n in report['nodes']))
        committed = self.snapshot()
        self.assertEqual(recover_transaction(self.project, result['transactionId'])['status'], 'applied')
        self.assertEqual(self.snapshot(), committed)

    def test_replay_and_competing_prepared_config_edits_do_not_overwrite_settings(self):
        first = self.prepared()
        second_proposal = self.proposal_for([{'op': 'replace', 'path': '/ai/adapter', 'value': 'another-tool'}])
        second_proposal['proposalId'] += '_second'
        second = self.prepared(second_proposal)
        self.apply(first)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, first, self.approve(first))
        self.expect_error('DUPLICATE_CHANGESET', prepare_apply, self.project, first['changeSet'])
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, second, self.approve(second))
        self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, second['changeSet'])

    def test_config_write_failure_restores_previously_written_model_files(self):
        change = self.compile(self.mixed_proposal())
        change['operations'].append(change['operations'].pop(0))  # Config write last.
        prepared = prepare_apply(self.project, change)
        before = self.snapshot()
        write = engine.write_file
        failed = False

        def fail_config(project, relative, data):
            nonlocal failed
            if relative == 'config.json' and not failed:
                failed = True
                self.assertEqual(self.read('model/nodes/n_foundation.json')['revision'], 2)
                raise OSError('injected Config write failure')
            return write(project, relative, data)

        with patch.object(engine, 'write_file', fail_config):
            result = self.apply(prepared)
        self.assertTrue(failed)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)

    def test_crash_at_every_write_restores_policy_models_history_and_validation(self):
        # Config, two Nodes, Edge, View, history and validation: seven durable writes.
        for count in range(1, 8):
            with self.subTest(written_files=count):
                before = self.snapshot()
                transaction = self.crash_after(self.prepared(self.mixed_proposal()), count)
                with self.assertRaises(RecoveryRequiredError):
                    ModelQuery(self.project).get_config()
                self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
                self.assertEqual(self.snapshot(), before)
                self.assertFalse((self.project / f'validations/{transaction}.json').exists())
                self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_external_config_edit_blocks_all_recovery_writes(self):
        transaction = self.crash_after(self.prepared(self.mixed_proposal()), 5)
        config = self.read('config.json')
        config['approval']['defaultMode'] = 'strict'
        self.write('config.json', config)
        interrupted = self.snapshot()
        result = recover_transaction(self.project, transaction)
        self.assertEqual(result['status'], 'conflicted')
        self.assertEqual(result['conflicts'], ['config.json'])
        self.assertEqual(self.snapshot(), interrupted)

    def test_process_exit_after_config_write_releases_lock_but_requires_recovery(self):
        before = self.snapshot()
        prepared_path = Path(self.temp.name) / 'prepared.json'
        approval_path = Path(self.temp.name) / 'approval.json'
        prepared = self.prepared(self.mixed_proposal())
        prepared_path.write_bytes(encode_json(prepared))
        approval_path.write_bytes(encode_json(self.approve(prepared)))
        code = '''
import os, sys
sys.path.insert(0, sys.argv[1])
from inspan.core import apply_engine as engine
from inspan.core.query import load
write = engine.write_file
def stop_after_config(project, path, data):
    write(project, path, data)
    if path == 'config.json':
        os._exit(37)
engine.write_file = stop_after_config
engine.apply_changeset(sys.argv[2], load(sys.argv[3]), load(sys.argv[4]))
'''
        result = subprocess.run([
            sys.executable, '-c', code, str(Path(__file__).resolve().parents[1] / 'src'),
            str(self.project), str(prepared_path), str(approval_path),
        ], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 37, result.stdout + result.stderr)
        self.assertEqual(self.read('config.json')['revision'], 2)
        with self.assertRaises(RecoveryRequiredError):
            ModelQuery(self.project)
        transaction = pending_transactions(self.project)[0]
        self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(ModelQuery(self.project).get_config()['revision'], 1)

    def test_recovery_uses_the_journal_even_when_interrupted_config_is_invalid(self):
        transaction = self.crash_after(self.prepared(), 1)
        path = self.project / 'config.json'
        after = path.read_bytes()
        path.write_bytes(b'{invalid external edit')
        result = recover_transaction(self.project, transaction)
        self.assertEqual(result['status'], 'conflicted')
        self.assertEqual(path.read_bytes(), b'{invalid external edit')
        # An operator restores the exact journaled after bytes; recovery can now proceed.
        path.write_bytes(after)
        self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
        self.assertEqual(self.read('config.json')['revision'], 1)

    def test_failure_after_all_writes_restores_config_as_well_as_model(self):
        prepared = self.prepared(self.mixed_proposal())
        before = self.snapshot()
        write, failed = engine.write_file, []

        def fail_last_write(root, path, data):
            # The validation record is the last file written: config.json and the model are written already.
            if path.startswith('validations/') and data is not None and not failed:
                self.assertEqual(self.read('config.json')['revision'], 2)
                failed.append(True)
                raise OSError('injected failure at the last write')
            return write(root, path, data)

        with patch.object(engine, 'write_file', fail_last_write):
            result = self.apply(prepared)
        self.assertTrue(failed)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)
