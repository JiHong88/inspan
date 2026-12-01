"""Lifecycle proposals, approval boundaries, and real-filesystem transactions."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from unittest.mock import patch

from test_apply_engine import ProjectCase, engine
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction, request_hash
from inspan.core.model_store import decode_json
from inspan.core.proposal_compiler import CompileError, digest
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal


class LifecycleCase(ProjectCase):
    node_id = 'n_dom_002'
    node_path = 'model/nodes/n_dom_002.json'

    def set_lifecycle(self, lifecycle):
        node = self.read(self.node_path)
        node['lifecycle'] = lifecycle
        self.write(self.node_path, node)

    def proposal_for(self, target):
        node = self.read(self.node_path)
        return {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
            'proposalId': f'prop_lifecycle_{node["revision"]}_{target}',
            'status': 'ready', 'summary': f'Transition design to {target}',
            'questions': [], 'operations': [{
                'opId': 'op_transition', 'action': 'transition_node',
                'basis': 'user_explicit', 'reason': 'Explicit design state change',
                'nodeId': node['id'], 'expectedRevision': node['revision'],
                'fromLifecycle': node['lifecycle'], 'toLifecycle': target,
            }],
        }

    def update_proposal(self, changes):
        node = self.read(self.node_path)
        proposal = deepcopy(self.proposal)
        proposal['proposalId'] = f'prop_edit_{node["revision"]}'
        proposal['operations'] = [{
            'opId': 'op_edit', 'action': 'update_node',
            'nodeId': node['id'], 'expectedRevision': node['revision'],
            'changes': changes, 'basis': 'user_explicit', 'reason': 'Revise this design',
        }]
        return proposal

    def prepare_proposal(self, proposal):
        return prepare_apply(self.project, self.compile(proposal))

    def policy(self, mode, **overrides):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': mode, **overrides}
        self.write('config.json', config)


class LifecycleCompilerTests(LifecycleCase):
    def test_transition_is_a_read_only_plan_bound_to_the_existing_node(self):
        self.set_lifecycle('draft')
        before = self.snapshot()
        node = self.read(self.node_path)
        proposal = self.proposal_for('review')
        original = deepcopy(proposal)
        self.assertEqual(validate_proposal(proposal, self.project), [])
        change = self.compile(proposal)
        operation = change['operations'][0]
        self.assertEqual(operation, {
            'id': 'op_transition', 'entity': 'node', 'action': 'transition',
            'targetId': node['id'], 'expectedRevision': node['revision'],
            'beforeHash': digest(node), 'transition': {'from': 'draft', 'to': 'review'},
            'basis': 'user_explicit',
        })
        self.assertEqual(change['trigger']['targetId'], node['id'])
        self.assertEqual(change['approval']['status'], 'pending')
        self.assertEqual(change['validation']['status'], 'unverified')
        self.assertIn('n_ux_005', {item['nodeId'] for item in change['impacts']})
        self.assertEqual(proposal, original)
        self.assertEqual(self.snapshot(), before)

    def test_invalid_jumps_and_same_state_are_rejected_before_execution(self):
        for source, target in (
            ('draft', 'approved'), ('deprecated', 'approved'), ('deprecated', 'review'),
            ('draft', 'draft'), ('review', 'review'), ('approved', 'approved'),
            ('deprecated', 'deprecated'),
        ):
            with self.subTest(source=source, target=target):
                self.set_lifecycle(source)
                before = self.snapshot()
                proposal = self.proposal_for(target)
                self.assertTrue(validate_proposal(proposal))
                with self.assertRaisesRegex(CompileError, 'unsupported lifecycle transition'):
                    self.compile(proposal)
                self.assertEqual(self.snapshot(), before)

    def test_transition_checks_source_state_revision_and_existing_id(self):
        self.set_lifecycle('review')
        for field, value in (('fromLifecycle', 'approved'), ('expectedRevision', 99),
                             ('nodeId', 'n_missing')):
            with self.subTest(field=field):
                proposal = self.proposal_for('draft')
                proposal['operations'][0][field] = value
                self.assertTrue(validate_proposal(proposal, self.project))
                with self.assertRaises(CompileError):
                    self.compile(proposal)

    def test_content_update_and_transition_cannot_share_a_revision(self):
        self.set_lifecycle('review')
        proposal = self.proposal_for('approved')
        proposal['operations'].append(deepcopy(self.proposal['operations'][0]))
        for operations in (proposal['operations'], list(reversed(proposal['operations']))):
            proposal['operations'] = operations
            with self.assertRaisesRegex(CompileError, 'one update or transition per Node'):
                self.compile(proposal)

    def test_transition_requires_its_contract_and_never_opens_generic_patching(self):
        self.set_lifecycle('review')
        for field in ('expectedRevision', 'fromLifecycle', 'toLifecycle'):
            proposal = self.proposal_for('approved')
            del proposal['operations'][0][field]
            self.assertTrue(validate_proposal(proposal))
        proposal = self.proposal_for('approved')
        proposal['operations'][0]['nodeId'] = 'tmp:new_design'
        self.assertTrue(validate_proposal(proposal))
        proposal = deepcopy(self.proposal)
        proposal['operations'] = [proposal['operations'][0]]
        proposal['operations'][0]['changes'] = [
            {'op': 'replace', 'path': '/lifecycle', 'value': 'approved'},
        ]
        self.assertTrue(validate_proposal(proposal))
        with self.assertRaises(CompileError):
            self.compile(proposal)


class LifecycleApplyTests(LifecycleCase):
    def test_complete_lifecycle_round_trip_keeps_identity_content_and_history(self):
        self.autonomous()
        self.set_lifecycle('draft')
        initial = self.read(self.node_path)
        unrelated = self.snapshot()
        unrelated.pop(self.node_path)
        for target in ('review', 'approved', 'review', 'draft', 'deprecated', 'draft',
                       'review', 'deprecated', 'draft', 'review', 'approved', 'draft',
                       'review', 'approved', 'deprecated', 'draft'):
            with self.subTest(target=target):
                before = self.read(self.node_path)
                prepared = self.prepare_proposal(self.proposal_for(target))
                self.assertFalse(prepared['approvalRequirement']['required'])
                # Deprecating an L1 rule (DOM-002 is a domain_rule) is a weakens_rule risk; autonomous asks no approval.
                self.assertEqual(prepared['approvalRequirement']['riskFlags'],
                                 ['weakens_rule'] if target == 'deprecated' else [])
                self.assertEqual(prepared['lifecycleChanges'], [{
                    'nodeId': self.node_id, 'from': before['lifecycle'], 'to': target,
                    'fromRevision': before['revision'], 'toRevision': before['revision'] + 1,
                    'reason': 'explicit_transition',
                }])
                result = apply_changeset(self.project, prepared)
                self.assertEqual(result['status'], 'applied')
                after = self.read(self.node_path)
                self.assertEqual(after['lifecycle'], target)
                self.assertEqual(after['revision'], before['revision'] + 1)
                for key in ('id', 'key', 'layer', 'type', 'title', 'content'):
                    self.assertEqual(after[key], initial[key])
                history = self.read(f'changes/{result["changeSetId"]}.json')
                self.assertEqual(history['operations'], prepared['changeSet']['operations'])
                self.assertEqual(history['approval'], {'status': 'not_required'})
                self.assertEqual(history['validation']['status'], 'unverified')
                self.assertEqual(result['validation']['semantic'], 'unverified')
                manifest = engine.load_manifest(self.project, result['transactionId'])
                self.assertEqual(manifest['request']['lifecycleChanges'], prepared['lifecycleChanges'])
                for path, raw in unrelated.items():
                    self.assertEqual((self.project / path).read_bytes(), raw)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_strict_and_balanced_require_matching_approval_even_with_explicit_basis(self):
        for mode in ('strict', 'balanced'):
            with self.subTest(mode=mode):
                self.policy(mode)
                self.set_lifecycle('review')
                prepared = self.prepare_proposal(self.proposal_for('approved'))
                self.assertTrue(prepared['approvalRequirement']['required'])
                if mode == 'balanced':
                    self.assertIn('lifecycle_transition', prepared['approvalRequirement']['balancedReviewReasons'])
                self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
                denied = {'status': 'rejected', 'requestHash': prepared['requestHash']}
                self.expect_error('APPROVAL_REJECTED', apply_changeset, self.project, prepared, denied)
                wrong = {**self.approve(prepared), 'requestHash': '0' * 64}
                self.expect_error('APPROVAL_CONFLICT', apply_changeset, self.project, prepared, wrong)
                self.assertEqual(self.apply(prepared)['status'], 'applied')
                self.assertEqual(self.read(self.node_path)['lifecycle'], 'approved')

    def test_impacted_layer_override_and_explicit_denial_still_apply_in_autonomous(self):
        self.policy('autonomous', layerModes={'L3': 'strict'})
        prepared = self.prepare_proposal(self.proposal_for('draft'))
        self.assertIn('n_ux_005', prepared['approvalRequirement']['nodeIds'])
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.autonomous()
        prepared = self.prepare_proposal(self.proposal_for('draft'))
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.expect_error('APPROVAL_REJECTED', apply_changeset, self.project, prepared,
                          {'status': 'rejected', 'requestHash': prepared['requestHash']})

    def test_each_changed_design_field_resets_review_or_approval_to_draft(self):
        for state in ('review', 'approved'):
            for field in ('title', 'summary', 'content'):
                with self.subTest(state=state, field=field):
                    self.set_lifecycle(state)
                    before = self.read(self.node_path)
                    path = '/content/rules/-' if field == 'content' else '/' + field
                    proposal = self.update_proposal([
                        {'op': 'add', 'path': path, 'value': f'Revised design {before["revision"]}'},
                    ])
                    prepared = self.prepare_proposal(proposal)
                    self.assertEqual(prepared['lifecycleChanges'][0]['reason'], 'content_changed')
                    self.assertEqual(prepared['lifecycleChanges'][0]['to'], 'draft')
                    # Lifecycle invalidation propagates even when the edit is outside watchPaths.
                    self.assertIn('n_ux_005', {item['nodeId'] for item in prepared['impacts']})
                    result = self.apply(prepared)
                    after = self.read(self.node_path)
                    self.assertEqual(after['lifecycle'], 'draft')
                    self.assertEqual(after['revision'], before['revision'] + 1)
                    manifest = engine.load_manifest(self.project, result['transactionId'])
                    entry = next(item for item in manifest['files'] if item['path'] == self.node_path)
                    self.assertEqual(decode_json(engine.unpack(entry['before'])), before)
                    self.assertEqual(decode_json(engine.unpack(entry['after'])), after)
                    self.assertEqual(manifest['request']['lifecycleChanges'], prepared['lifecycleChanges'])

    def test_balanced_evaluates_original_state_even_when_only_target_becomes_draft(self):
        self.node_id, self.node_path = 'n_arc_008', 'model/nodes/n_arc_008.json'
        self.policy('balanced')
        prepared = self.prepare_proposal(self.update_proposal([
            {'op': 'add', 'path': '/summary', 'value': 'Additional explanation'},
        ]))
        self.assertEqual(prepared['impacts'], [])
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], [self.node_id])
        self.assertEqual(prepared['lifecycleChanges'][0]['to'], 'draft')
        self.assertIn('non_draft_node', prepared['approvalRequirement']['balancedReviewReasons'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.assertEqual(self.apply(prepared)['status'], 'applied')
        self.assertEqual(self.read(self.node_path)['lifecycle'], 'draft')

    def test_no_op_edits_preserve_lifecycle_and_deprecated_edits_never_reopen_design(self):
        for state in ('draft', 'review', 'approved', 'deprecated'):
            with self.subTest(state=state):
                self.set_lifecycle(state)
                before = self.read(self.node_path)
                value = before['title'] if state in ('review', 'approved') else 'Edited ' + state
                prepared = self.prepare_proposal(self.update_proposal([
                    {'op': 'replace', 'path': '/title', 'value': value},
                ]))
                self.assertNotIn('lifecycleChanges', prepared)
                self.apply(prepared)
                self.assertEqual(self.read(self.node_path)['lifecycle'], state)
                self.assertEqual(self.read(self.node_path)['revision'], before['revision'] + 1)

    def test_json_type_changes_do_not_retain_approval(self):
        self.node_id, self.node_path = 'n_arc_008', 'model/nodes/n_arc_008.json'
        node = self.read(self.node_path)
        node['content']['flag'] = True
        self.write(self.node_path, node)
        prepared = self.prepare_proposal(self.update_proposal([
            {'op': 'replace', 'path': '/content/flag', 'value': 1},
        ]))
        self.assertEqual(prepared['lifecycleChanges'][0]['to'], 'draft')
        self.apply(prepared)
        self.assertEqual(self.read(self.node_path)['lifecycle'], 'draft')

    def test_direct_changesets_cannot_bypass_transition_rules_or_preconditions(self):
        self.set_lifecycle('draft')
        original = self.compile(self.proposal_for('review'))
        for field, value, code in (
            ('transition', {'from': 'draft', 'to': 'approved'}, 'INVALID_TRANSITION'),
            ('transition', {'from': 'draft', 'to': 'draft'}, 'INVALID_TRANSITION'),
            ('transition', {'from': 'review', 'to': 'approved'}, 'PRECONDITION_CONFLICT'),
            ('expectedRevision', 99, 'PRECONDITION_CONFLICT'),
            ('beforeHash', '0' * 64, 'PRECONDITION_CONFLICT'),
            ('data', {'lifecycle': 'approved'}, 'INVALID_CHANGESET'),
            ('patch', [{'op': 'replace', 'path': '/lifecycle', 'value': 'approved'}], 'INVALID_CHANGESET'),
            ('entity', 'edge', 'INVALID_CHANGESET'),
            ('targetId', 'n_missing', 'MISSING_TARGET'),
        ):
            with self.subTest(field=field, value=value):
                change = deepcopy(original)
                change['operations'][0][field] = value
                self.expect_error(code, prepare_apply, self.project, change)
        for field in ('beforeHash', 'expectedRevision', 'transition'):
            change = deepcopy(original)
            del change['operations'][0][field]
            self.expect_error('INVALID_CHANGESET', prepare_apply, self.project, change)
        change = deepcopy(original)
        operation = change['operations'][0]
        operation.pop('transition')
        operation.update(action='update', patch=[{'op': 'replace', 'path': '/lifecycle', 'value': 'approved'}])
        self.expect_error('INVALID_PATCH', prepare_apply, self.project, change)

    def test_direct_combined_update_and_transition_is_rejected(self):
        self.set_lifecycle('review')
        change = self.compile(self.proposal_for('approved'))
        update = self.compile(self.update_proposal([
            {'op': 'add', 'path': '/summary', 'value': 'Changed during review'},
        ]))['operations'][0]
        change['operations'].append(update)
        for operations in (change['operations'], list(reversed(change['operations']))):
            change['operations'] = operations
            self.expect_error('DUPLICATE_OPERATION', prepare_apply, self.project, change)

    def test_forged_effects_or_hidden_impacts_cannot_change_the_plan(self):
        prepared = self.prepare_proposal(self.update_proposal([
            {'op': 'add', 'path': '/summary', 'value': 'Revised explanation'},
        ]))
        for mutation in ('remove', 'modify'):
            tampered = deepcopy(prepared)
            if mutation == 'remove':
                del tampered['lifecycleChanges']
            else:
                tampered['lifecycleChanges'][0]['to'] = 'approved'
            tampered['requestHash'] = request_hash(tampered)
            self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, tampered, self.approve(tampered))
        change = deepcopy(prepared['changeSet'])
        change['impacts'] = []
        current = prepare_apply(self.project, change)
        self.assertEqual(current['impacts'], prepared['impacts'])

    def test_a_request_missing_its_lifecycle_changes_is_refused_until_prepared_again(self):
        current = self.prepare_proposal(self.update_proposal([
            {'op': 'add', 'path': '/summary', 'value': 'Revised explanation'},
        ]))
        bare = deepcopy(current)
        del bare['lifecycleChanges']
        bare['requestHash'] = request_hash(bare)
        # The contract allows a request without lifecycle effects; Apply recomputes them and refuses this one.
        engine.validate_contract(bare, 'prepared-apply.schema.json')
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, bare, self.approve(bare))
        refreshed = prepare_apply(self.project, bare['changeSet'])
        self.assertNotEqual(refreshed['requestHash'], bare['requestHash'])
        self.assertEqual(self.apply(refreshed)['status'], 'applied')

    def test_transition_request_detects_external_edits_and_duplicate_application(self):
        self.set_lifecycle('review')
        prepared = self.prepare_proposal(self.proposal_for('approved'))
        node = self.read(self.node_path)
        node['content']['description'] = 'changed without revision bump'
        self.write(self.node_path, node)
        self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, prepared['changeSet'])
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))
        fresh = self.prepare_proposal(self.proposal_for('approved'))
        self.apply(fresh)
        self.expect_error('DUPLICATE_CHANGESET', prepare_apply, self.project, fresh['changeSet'])

    def test_failed_history_write_restores_original_approval_and_revision(self):
        prepared = self.prepare_proposal(self.update_proposal([
            {'op': 'add', 'path': '/summary', 'value': 'Invalidates approval'},
        ]))
        before = self.snapshot()
        original_write = engine.write_file
        calls = 0

        def fail_history(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError('injected history write failure')
            return original_write(*args)

        with patch.object(engine, 'write_file', fail_history):
            result = self.apply(prepared)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.read(self.node_path)['lifecycle'], 'approved')

    def test_interrupted_transitions_and_invalidations_restore_model_and_history(self):
        for operation in ('transition', 'edit'):
            for count in (1, 2):
                with self.subTest(operation=operation, written_files=count):
                    proposal = self.proposal_for('draft') if operation == 'transition' else self.update_proposal([
                        {'op': 'add', 'path': '/summary', 'value': 'Invalidates approval'},
                    ])
                    prepared = self.prepare_proposal(proposal)
                    before = self.snapshot()
                    transaction = self.crash_after(prepared, count)
                    self.assertEqual(self.read(self.node_path)['lifecycle'], 'draft')
                    result = recover_transaction(self.project, transaction)
                    self.assertEqual(result['status'], 'rolled_back')
                    self.assertEqual(self.snapshot(), before)
                    self.assertEqual(self.read(self.node_path)['lifecycle'], 'approved')

    def test_a_journal_whose_request_lacks_lifecycle_changes_recovers_from_its_bytes(self):
        proposal = self.update_proposal([
            {'op': 'add', 'path': '/content/states/-', 'value': 'on_hold'},
        ])
        before = self.snapshot()

        def revision_only(original, patched):
            after = deepcopy(patched)
            after['revision'] = original['revision'] + 1
            return after

        # Recovery restores the journaled bytes; it does not recompute lifecycle effects.
        with patch.object(engine, 'revise_node', revision_only):
            prepared = self.prepare_proposal(proposal)
            self.assertNotIn('lifecycleChanges', prepared)
            transaction = self.crash_after(prepared, 1)
        self.assertEqual(self.read(self.node_path)['lifecycle'], 'approved')
        self.assertIn('on_hold', self.read(self.node_path)['content']['states'])
        self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)
