"""Views reference design content; editing a presentation never rewrites its Nodes.

Old and new references participate in approval without becoming dependency Edges.
New Nodes, Edges and Views must share the same validation and recovery boundary.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from pathlib import Path
import tempfile
from unittest.mock import patch

from test_apply_engine import ProjectCase, engine
from project_support import without_content_bindings
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction, request_hash
from inspan.core.query import ModelQuery
from inspan.core.model_store import decode_json
from inspan.core.project import init_project
from inspan.core.proposal_compiler import CompileError
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal


class ViewProjectCase(ProjectCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='inspan-view-contract-')
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name) / '.inspan'
        init_project(Path(self.temp.name))
        without_content_bindings(self.project)  # fixture Nodes change type freely (design_quality, content policy)
        for name, layer in (('foundation', 'L0'), ('product', 'L2'), ('architecture', 'L4'),
                            ('consumer', 'L6'), ('unrelated', 'L5')):
            self.write(f'model/nodes/n_{name}.json', {
                'schemaVersion': '0.0.1', 'id': f'n_{name}', 'key': f'{layer}-001',
                'revision': 1, 'layer': layer, 'type': 'design_rule', 'lifecycle': 'draft',
                'title': name, 'content': {'description': name},
            })
        self.write('model/edges/e_consumer.json', {
            'schemaVersion': '0.0.1', 'id': 'e_consumer', 'revision': 1,
            'from': 'n_consumer', 'to': 'n_foundation', 'type': 'depends_on',
            'status': 'confirmed', 'origin': 'human', 'reason': 'A real dependency',
        })
        self.write('model/views/v_overview.json', {
            'schemaVersion': '0.0.1', 'id': 'v_overview', 'revision': 1,
            'title': 'Project overview', 'sections': [
                {'title': 'Intent', 'nodeIds': ['n_foundation']},
                {'title': 'Requirements', 'nodeIds': ['n_product']},
            ],
        })
        self.write('model/views/v_other.json', {
            'schemaVersion': '0.0.1', 'id': 'v_other', 'revision': 1,
            'title': 'Another perspective', 'sections': [{'title': 'Intent', 'nodeIds': ['n_foundation']}],
        })
        self.proposal = self.proposal_for([{'op': 'replace', 'path': '/title', 'value': 'Revised overview'}])

    def proposal_with(self, operations, suffix='edit'):
        return {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_view_{suffix}',
            'status': 'ready', 'summary': 'Compose a presentation without copying the design',
            'questions': [], 'operations': operations,
        }

    def operation(self, action, **fields):
        return {'opId': f'op_{action}', 'action': action, 'reason': 'Present the selected designs',
                'basis': 'user_explicit', **fields}

    def proposal_for(self, changes):
        return self.proposal_with([self.operation('update_view', viewId='v_overview', expectedRevision=1, changes=changes)])

    def create(self, **fields):
        return self.operation('create_view', tempId='tmp:overview', view={
            'title': 'New perspective', 'sections': [{'title': 'Design', 'nodeIds': ['n_product']}], **fields,
        })

    def delete(self):
        return self.operation('delete_view', viewId='v_overview', expectedRevision=1)

    def node_create(self):
        return self.operation('create_node', tempId='tmp:new_rule', node={
            'layer': 'L1', 'type': 'design_rule', 'title': 'New rule', 'content': {'description': 'New intent'},
        })

    def prepared(self, proposal=None):
        return prepare_apply(self.project, self.compile(proposal))

    def design_bytes(self):
        return {p: raw for p, raw in self.snapshot().items() if p.startswith(('model/nodes/', 'model/edges/'))}

    def policy(self, mode, **fields):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': mode, **fields}
        self.write('config.json', config)

    def mixed_proposal(self):
        return self.proposal_with([
            self.create(sections=[{'title': 'New design', 'nodeIds': ['tmp:new_rule', 'n_product']}]),
            self.operation('link_nodes', **{'from': 'tmp:new_rule', 'to': 'n_foundation', 'type': 'depends_on'}),
            self.node_create(),
        ], 'mixed')

    def assert_bad_patch(self, changes, code):
        before = self.snapshot()
        with self.assertRaises(CompileError):
            self.compile(self.proposal_for(changes))
        change = self.compile()
        change['operations'][0]['patch'] = changes
        self.expect_error(code, prepare_apply, self.project, change)
        self.assertEqual(self.snapshot(), before)


class ViewReferenceTests(ViewProjectCase):
    def test_create_allocates_stable_identity_and_keeps_content_in_nodes(self):
        proposal = self.proposal_with([self.create()])
        before = self.snapshot()
        change = self.compile(proposal)
        again = self.compile(proposal)
        self.assertEqual(change['operations'], again['operations'])
        op = change['operations'][0]
        self.assertEqual((op['entity'], op['action']), ('view', 'create'))
        self.assertTrue(op['targetId'].startswith('v_'))
        prepared = prepare_apply(self.project, change)
        self.assertEqual(self.snapshot(), before)
        self.apply(prepared)
        view = self.read(f'model/views/{op["targetId"]}.json')
        self.assertEqual(view, op['data'])
        self.assertEqual(view['revision'], 1)
        self.assertEqual(set(view), {'schemaVersion', 'id', 'revision', 'title', 'sections'})
        self.assertEqual(self.design_bytes(), {p: raw for p, raw in before.items() if p.startswith(('model/nodes/', 'model/edges/'))})

    def test_new_node_can_be_referenced_before_its_creation_operation(self):
        proposal = self.proposal_with([
            self.create(title='tmp:new_rule', description='tmp:new_rule is explanatory text',
                        sections=[{'title': 'tmp:new_rule', 'nodeIds': ['tmp:new_rule', 'n_product']}]),
            self.node_create(),
        ])
        prepared = self.prepared(proposal)
        created_node = next(op['targetId'] for op in prepared['changeSet']['operations'] if op['entity'] == 'node')
        created_view = next(op['data'] for op in prepared['changeSet']['operations'] if op['entity'] == 'view')
        self.assertEqual(created_view['sections'][0]['nodeIds'], [created_node, 'n_product'])
        self.assertEqual(created_view['title'], 'tmp:new_rule')
        self.assertEqual(created_view['sections'][0]['title'], 'tmp:new_rule')
        self.assertEqual(created_view['description'], 'tmp:new_rule is explanatory text')
        self.apply(prepared)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_query_filters_by_node_without_turning_views_into_dependency_edges(self):
        before = self.snapshot()
        query = ModelQuery(self.project)
        self.assertEqual({v['id'] for v in query.get_views('n_foundation')}, {'v_overview', 'v_other'})
        self.assertEqual([v['id'] for v in query.get_views('n_product')], ['v_overview'])
        self.assertEqual(query.get_views('n_unrelated'), [])
        self.assertEqual(len(query.get_views()), 2)
        self.assertEqual(query.get_view('v_overview'), self.read('model/views/v_overview.json'))
        with self.assertRaises(KeyError):
            query.get_view('v_missing')
        with self.assertRaises(KeyError):
            query.get_views('n_missing')
        self.assertEqual(query.related('n_foundation')['nodes'],
                         [query.get_node('n_consumer'), query.get_node('n_foundation')])
        self.assertEqual(self.snapshot(), before)

    def test_reordering_and_retargeting_only_change_the_view(self):
        original = self.snapshot()
        prepared = self.prepared(self.proposal_for([{
            'op': 'replace', 'path': '/sections', 'value': [
                {'title': 'Architecture first', 'nodeIds': ['n_architecture']},
                {'title': 'Product', 'nodeIds': ['n_product']},
            ],
        }]))
        self.assertEqual(prepared['impacts'], [])
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], ['n_architecture', 'n_foundation', 'n_product'])
        self.assertNotIn('lifecycleChanges', prepared)
        self.apply(prepared)
        after = self.read('model/views/v_overview.json')
        self.assertEqual(after['revision'], 2)
        self.assertEqual(after['sections'][0]['nodeIds'], ['n_architecture'])
        for path, raw in original.items():
            if path != 'model/views/v_overview.json':
                self.assertEqual((self.project / path).read_bytes(), raw)
        self.assertEqual(ModelQuery(self.project).get_views('n_foundation')[0]['id'], 'v_other')

    def test_delete_removes_only_the_view_and_keeps_shared_nodes_and_other_views(self):
        before = self.snapshot()
        prepared = self.prepared(self.proposal_with([self.delete()]))
        self.assertEqual(prepared['impacts'], [])
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], ['n_foundation', 'n_product'])
        self.apply(prepared)
        self.assertFalse((self.project / 'model/views/v_overview.json').exists())
        for path, raw in before.items():
            if path != 'model/views/v_overview.json':
                self.assertEqual((self.project / path).read_bytes(), raw)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_existing_node_edit_keeps_reference_views_and_preserves_real_dependency_impact(self):
        proposal = self.proposal_with([self.operation(
            'update_node', nodeId='n_foundation', expectedRevision=1,
            changes=[{'op': 'add', 'path': '/content/new_rule', 'value': 'A new rule'}],
        )])
        views = {p: raw for p, raw in self.snapshot().items() if p.startswith('model/views/')}
        prepared = self.prepared(proposal)
        self.assertEqual([i['nodeId'] for i in prepared['impacts']], ['n_consumer'])
        self.apply(prepared)
        query = ModelQuery(self.project)
        self.assertEqual({v['id'] for v in query.get_views('n_foundation')}, {'v_overview', 'v_other'})
        self.assertEqual(query.get_node('n_foundation')['revision'], 2)
        self.assertEqual(views, {p: raw for p, raw in self.snapshot().items() if p.startswith('model/views/')})


    def test_nested_patch_forms_resolve_only_node_references(self):
        patches = [
            {'op': 'replace', 'path': '/sections', 'value': [{'title': 'tmp:new_rule', 'nodeIds': ['tmp:new_rule']}]},
            {'op': 'add', 'path': '/sections/-', 'value': {'title': 'tmp:new_rule', 'nodeIds': ['tmp:new_rule']}},
            {'op': 'replace', 'path': '/sections/0', 'value': {'title': 'tmp:new_rule', 'nodeIds': ['tmp:new_rule']}},
            {'op': 'replace', 'path': '/sections/0/nodeIds', 'value': ['tmp:new_rule']},
            {'op': 'add', 'path': '/sections/0/nodeIds/-', 'value': 'tmp:new_rule'},
            {'op': 'replace', 'path': '/sections/0/nodeIds/0', 'value': 'tmp:new_rule'},
        ]
        for item in patches:
            with self.subTest(path=item['path']):
                proposal = self.proposal_for([item])
                proposal['operations'].append(self.node_create())
                original = deepcopy(proposal)
                prepared = self.prepared(proposal)
                created = next(op['targetId'] for op in prepared['changeSet']['operations'] if op['entity'] == 'node')
                update = next(op for op in prepared['changeSet']['operations'] if op['entity'] == 'view')
                self.assertIn(created, str(update['patch']))
                self.assertEqual(proposal, original)
                self.assertIn(created, prepared['approvalRequirement']['nodeIds'])
                if isinstance(item['value'], dict):
                    self.assertEqual(update['patch'][0]['value']['title'], 'tmp:new_rule')
                elif item['path'] == '/sections':
                    self.assertEqual(update['patch'][0]['value'][0]['title'], 'tmp:new_rule')
        # Apply also accepts a valid final model when an incoming ChangeSet lists View before Node.
        prepared['changeSet']['operations'].reverse()
        prepared = prepare_apply(self.project, prepared['changeSet'])
        self.apply(prepared)
        self.assertEqual(self.read('model/views/v_overview.json')['sections'][0]['nodeIds'], [created])

    def test_node_edge_and_view_creation_share_one_valid_final_model(self):
        prepared = self.prepared(self.mixed_proposal())
        operations = prepared['changeSet']['operations']
        node_id = next(op['targetId'] for op in operations if op['entity'] == 'node')
        edge_id = next(op['targetId'] for op in operations if op['entity'] == 'edge')
        view_id = next(op['targetId'] for op in operations if op['entity'] == 'view')
        self.assertEqual(prepared['impacts'], [])
        self.apply(prepared)
        query = ModelQuery(self.project)
        self.assertEqual(query.get_views(node_id)[0]['id'], view_id)
        self.assertEqual(query.get_edges(node_id)[0]['id'], edge_id)
        self.assertEqual(query.get_view(view_id)['sections'][0]['nodeIds'], [node_id, 'n_product'])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_a_node_can_be_shown_in_multiple_sections_without_duplicating_design(self):
        before = self.design_bytes()
        prepared = self.prepared(self.proposal_for([{
            'op': 'add', 'path': '/sections/-',
            'value': {'title': 'Another context', 'nodeIds': ['n_foundation', 'n_product']},
        }]))
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], ['n_foundation', 'n_product'])
        self.apply(prepared)
        self.assertEqual(self.design_bytes(), before)
        self.assertEqual(len(ModelQuery(self.project).get_views('n_foundation')), 2)

    def test_array_insert_remove_and_description_edit_preserve_order(self):
        prepared = self.prepared(self.proposal_for([
            {'op': 'add', 'path': '/description', 'value': 'A reading guide'},
            {'op': 'add', 'path': '/sections/0/nodeIds/0', 'value': 'n_architecture'},
            {'op': 'remove', 'path': '/sections/1'},
            {'op': 'replace', 'path': '/sections/0/title', 'value': 'Architecture and intent'},
        ]))
        self.apply(prepared)
        view = self.read('model/views/v_overview.json')
        self.assertEqual(view['description'], 'A reading guide')
        self.assertEqual(view['sections'], [{'title': 'Architecture and intent',
                                            'nodeIds': ['n_architecture', 'n_foundation']}])

    def test_existing_filename_is_preserved_independently_of_view_id(self):
        old_path = self.project / 'model/views/v_overview.json'
        actual_path = old_path.with_name('design-overview.json')
        old_path.rename(actual_path)
        prepared = self.prepared()
        result = self.apply(prepared)
        self.assertFalse(old_path.exists())
        self.assertEqual(decode_json(actual_path.read_bytes())['revision'], 2)
        manifest = engine.load_manifest(self.project, result['transactionId'])
        self.assertIn('model/views/design-overview.json', [entry['path'] for entry in manifest['files']])


class ViewSafetyTests(ViewProjectCase):
    def test_removed_reference_cannot_remove_its_stricter_approval_policy(self):
        self.policy('autonomous', layerModes={'L0': 'strict'}, requiresExplicitApprovalFor=[])
        prepared = self.prepared(self.proposal_for([
            {'op': 'replace', 'path': '/sections/0/nodeIds/0', 'value': 'n_architecture'},
        ]))
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.assertEqual(prepared['impacts'], [])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_balanced_reviews_view_composition_even_with_only_draft_references(self):
        for proposal in (self.proposal_with([self.create()]), self.proposal,
                         self.proposal_with([self.delete()])):
            with self.subTest(action=proposal['operations'][0]['action']):
                prepared = self.prepared(proposal)
                self.assertIn('view_change', prepared['approvalRequirement']['balancedReviewReasons'])
                self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_revisions_hashes_and_reference_existence_are_rechecked(self):
        change = self.compile()
        for field, value, code in (('expectedRevision', 99, 'PRECONDITION_CONFLICT'),
                                   ('beforeHash', '0' * 64, 'PRECONDITION_CONFLICT')):
            bad = deepcopy(change)
            bad['operations'][0][field] = value
            self.expect_error(code, prepare_apply, self.project, bad)
        bad = deepcopy(change)
        del bad['operations'][0]['beforeHash']
        self.expect_error('MISSING_PRECONDITION', prepare_apply, self.project, bad)
        bad = deepcopy(change)
        bad['operations'][0]['patch'] = [{'op': 'replace', 'path': '/sections/0/nodeIds/0', 'value': 'n_missing'}]
        self.expect_error('INVALID_MODEL', prepare_apply, self.project, bad)
        with self.assertRaises(CompileError):
            self.compile(self.proposal_for(bad['operations'][0]['patch']))

    def test_view_cannot_hold_node_content_or_mutate_managed_fields(self):
        for field, value in (('id', 'v_other'), ('revision', 20), ('schemaVersion', '9.0'),
                             ('content', {'description': 'duplicated design'})):
            with self.subTest(field=field):
                self.assert_bad_patch([{'op': 'add', 'path': '/' + field, 'value': value}], 'INVALID_PATCH')
        self.assert_bad_patch([{'op': 'add', 'path': '/sections/0/content', 'value': {'text': 'copy'}}], 'INVALID_ENTITY')
        create = self.create(content={'text': 'not a reference'})
        with self.assertRaises(CompileError):
            self.compile(self.proposal_with([create]))

    def test_final_sections_and_node_lists_must_be_nonempty_and_well_formed(self):
        for item in (
            {'op': 'replace', 'path': '/sections', 'value': []},
            {'op': 'replace', 'path': '/sections', 'value': 'not an array'},
            {'op': 'replace', 'path': '/sections/0', 'value': 7},
            {'op': 'replace', 'path': '/sections/0/nodeIds', 'value': []},
            {'op': 'replace', 'path': '/sections/0/nodeIds', 'value': ['n_product', 'n_product']},
            {'op': 'replace', 'path': '/sections/0/nodeIds', 'value': {'id': 'n_product'}},
            {'op': 'replace', 'path': '/sections/0/nodeIds/0', 'value': 'v_other'},
            {'op': 'replace', 'path': '/sections/0/nodeIds/0', 'value': 7},
            {'op': 'remove', 'path': '/title'},
            {'op': 'remove', 'path': '/sections/0/title'},
        ):
            with self.subTest(patch=item):
                self.assert_bad_patch([item], 'INVALID_ENTITY')

    def test_bad_patch_paths_and_missing_array_positions_are_rejected(self):
        for item in (
            {'op': 'add', 'path': '/sections/01', 'value': {'title': 'Bad index', 'nodeIds': ['n_product']}},
            {'op': 'remove', 'path': '/sections/-'},
            {'op': 'replace', 'path': '/sections/9/title', 'value': 'Missing section'},
            {'op': 'replace', 'path': '/sections/0/nodeIds/9', 'value': 'n_product'},
            {'op': 'add', 'path': '/sections/0/bad~2key', 'value': 'Invalid escape'},
            {'op': 'test', 'path': '/title', 'value': 'Project overview'},
        ):
            with self.subTest(patch=item):
                self.assert_bad_patch([item], 'INVALID_PATCH')

    def test_temporary_view_identity_cannot_be_used_as_a_node_reference(self):
        for reference in ('tmp:missing_node', 'tmp:overview'):
            for op in (self.create(sections=[{'title': 'Bad reference', 'nodeIds': [reference]}]),
                       self.operation('update_view', viewId='v_overview', expectedRevision=1,
                                      changes=[{'op': 'replace', 'path': '/sections/0/nodeIds/0', 'value': reference}])):
                with self.subTest(reference=reference, action=op['action']):
                    proposal = self.proposal_with([op])
                    self.assertTrue(validate_proposal(proposal, self.project))
                    with self.assertRaises(CompileError):
                        self.compile(proposal)
        create = self.create()
        edge = self.operation('link_nodes', **{'from': 'tmp:overview', 'to': 'n_product', 'type': 'depends_on'})
        with self.assertRaises(CompileError):
            self.compile(self.proposal_with([create, edge]))
        node = self.node_create()
        node['tempId'] = create['tempId']
        with self.assertRaisesRegex(CompileError, 'duplicate tempId'):
            self.compile(self.proposal_with([node, create]))

    def test_unresolved_temporary_references_in_direct_changesets_fail_closed(self):
        direct = self.compile()
        direct['operations'][0]['patch'] = [{'op': 'replace', 'path': '/sections/0/nodeIds/0', 'value': 'tmp:new_rule'}]
        self.expect_error('INVALID_ENTITY', prepare_apply, self.project, direct)

    def test_same_view_cannot_be_updated_twice_or_updated_and_deleted(self):
        for second in (deepcopy(self.proposal['operations'][0]), self.delete()):
            second['opId'] = 'op_second'
            proposal = deepcopy(self.proposal)
            proposal['operations'].append(second)
            with self.assertRaisesRegex(CompileError, 'one update or delete per View'):
                self.compile(proposal)
            direct = self.compile()
            other = deepcopy(direct['operations'][0])
            other['id'] = 'op_second'
            direct['operations'].append(other)
            self.expect_error('DUPLICATE_OPERATION', prepare_apply, self.project, direct)

    def test_view_creation_requires_new_identity_and_revision_one(self):
        direct = self.compile(self.proposal_with([self.create()]))
        for field, value in (('id', 'v_other'), ('revision', 2)):
            bad = deepcopy(direct)
            bad['operations'][0]['data'][field] = value
            self.expect_error('INVALID_ENTITY', prepare_apply, self.project, bad)
        bad = deepcopy(direct)
        bad['operations'][0].update(targetId='v_overview', data=self.read('model/views/v_overview.json'))
        self.expect_error('TARGET_EXISTS', prepare_apply, self.project, bad)
        self.apply(prepare_apply(self.project, direct))
        # The same Proposal again is ALREADY_APPLIED before any id is allocated; a changed one under the same
        # proposalId would regenerate the applied View id, so it is PROPOSAL_ID_REUSED.
        with self.assertRaisesRegex(CompileError, 'already applied') as caught:
            self.compile(self.proposal_with([self.create()]))
        self.assertEqual(caught.exception.code, 'ALREADY_APPLIED')
        with self.assertRaises(CompileError) as caught:
            self.compile(self.proposal_with([self.create(title='Another perspective')]))
        self.assertEqual(caught.exception.code, 'PROPOSAL_ID_REUSED')

    def test_unknown_view_and_stale_proposal_revision_are_rejected(self):
        for field, value in (('viewId', 'v_missing'), ('expectedRevision', 9)):
            proposal = deepcopy(self.proposal)
            proposal['operations'][0][field] = value
            self.assertTrue(validate_proposal(proposal, self.project))
            with self.assertRaises(CompileError):
                self.compile(proposal)
        direct = self.compile()
        direct['operations'][0]['targetId'] = 'v_missing'
        self.expect_error('MISSING_TARGET', prepare_apply, self.project, direct)

    def test_view_only_change_does_not_inherit_a_dependency_consumers_policy(self):
        self.policy('autonomous', layerModes={'L6': 'strict', 'L5': 'strict'}, requiresExplicitApprovalFor=[])
        prepared = self.prepared()
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'autonomous')
        self.assertEqual(prepared['approvalRequirement']['nodeIds'], ['n_foundation', 'n_product'])
        self.assertFalse(prepared['approvalRequirement']['required'])
        result = apply_changeset(self.project, prepared)
        self.assertEqual(self.read(f'changes/{result["changeSetId"]}.json')['approval']['status'], 'not_required')

    def test_new_reference_and_non_draft_node_policies_are_not_ignored(self):
        self.policy('autonomous', layerModes={'L4': 'strict'}, requiresExplicitApprovalFor=[])
        prepared = self.prepared(self.proposal_for([{
            'op': 'add', 'path': '/sections/0/nodeIds/-', 'value': 'n_architecture',
        }]))
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.policy('balanced')
        node = self.read('model/nodes/n_product.json')
        node['lifecycle'] = 'approved'
        self.write('model/nodes/n_product.json', node)
        prepared = self.prepared(self.proposal_with([self.create()]))
        self.assertEqual(prepared['approvalRequirement']['balancedReviewReasons'], ['non_draft_node', 'view_change'])

    def test_autonomous_still_obeys_destructive_risks_and_explicit_rejection(self):
        self.policy('autonomous')
        create = self.prepared(self.proposal_with([self.create()]))
        self.assertFalse(create['approvalRequirement']['required'])
        # Views select and order existing Nodes; editing or deleting one loses no design
        # content, so Autonomous needs no separate risk gate (Balanced still reviews it).
        for proposal in (self.proposal, self.proposal_with([self.delete()])):
            prepared = self.prepared(proposal)
            self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
            self.assertFalse(prepared['approvalRequirement']['required'])
        rejected = {'status': 'rejected', 'requestHash': create['requestHash']}
        self.expect_error('APPROVAL_REJECTED', apply_changeset, self.project, create, rejected)

    def test_forged_policy_or_approval_cannot_hide_original_references(self):
        prepared = self.prepared()
        forged = deepcopy(prepared)
        forged['approvalRequirement']['nodeIds'] = []
        forged['approvalRequirement']['required'] = False
        forged['requestHash'] = request_hash(forged)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, forged)
        wrong = self.approve(prepared)
        wrong['requestHash'] = '0' * 64
        self.expect_error('APPROVAL_CONFLICT', apply_changeset, self.project, prepared, wrong)

    def test_changed_view_or_referenced_node_invalidates_the_prepared_snapshot(self):
        prepared = self.prepared()
        path = self.project / 'model/views/v_overview.json'
        original = path.read_bytes()
        view = self.read('model/views/v_overview.json')
        view['title'] = 'Edited outside Core'
        self.write('model/views/v_overview.json', view)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))
        path.write_bytes(original)
        # A referenced Node may change when the rebuilt request is the same.
        node = self.project / 'model/nodes/n_foundation.json'
        node.write_bytes(node.read_bytes() + b'\n')
        self.apply(prepared)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))
        self.expect_error('DUPLICATE_CHANGESET', prepare_apply, self.project, prepared['changeSet'])


class ViewRecoveryTests(ViewProjectCase):
    def test_history_records_view_change_without_promoting_node_validation(self):
        prepared = self.prepared()
        before = self.read('model/views/v_overview.json')
        result = self.apply(prepared)
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['trigger']['entity'], 'view')
        self.assertEqual(history['trigger']['targetId'], 'v_overview')
        self.assertEqual(history['operations'], prepared['changeSet']['operations'])
        self.assertEqual(history['impacts'], [])
        self.assertEqual(history['validation']['status'], 'unverified')
        manifest = engine.load_manifest(self.project, result['transactionId'])
        entry = next(item for item in manifest['files'] if item['path'] == 'model/views/v_overview.json')
        self.assertEqual(decode_json(engine.unpack(entry['before'])), before)
        self.assertEqual(decode_json(engine.unpack(entry['after'])), self.read('model/views/v_overview.json'))
        report = self.read(f'validations/{result["transactionId"]}.json')
        self.assertEqual(report['reviewNodeIds'], [])
        self.assertEqual((report['nodes'], report['coverage']['listed']), ([], 'written'))
        self.assertEqual(report['coverage']['liveNodes'], len(ModelQuery(self.project).nodes))
        self.assertEqual(recover_transaction(self.project, result['transactionId'])['status'], 'applied')
        self.assertEqual(self.read('model/views/v_overview.json')['revision'], 2)

    def test_view_write_failure_restores_previously_written_node_and_edge(self):
        prepared = self.prepared(self.mixed_proposal())
        before = self.snapshot()
        write = engine.write_file
        failed = False

        def fail_view(project, relative, data):
            nonlocal failed
            if relative.startswith('model/views/') and data is not None and not failed:
                failed = True
                for op in prepared['changeSet']['operations']:
                    if op['entity'] in ('node', 'edge'):
                        self.assertTrue((self.project / f'model/{op["entity"]}s/{op["targetId"]}.json').is_file())
                raise OSError('injected View write failure after Node and Edge')
            return write(project, relative, data)

        with patch.object(engine, 'write_file', fail_view):
            result = self.apply(prepared)
        self.assertTrue(failed)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)

    def test_crash_at_each_partial_stage_restores_node_edge_view_and_history(self):
        for count in range(1, 6):
            with self.subTest(written_files=count):
                prepared = self.prepared(self.mixed_proposal())
                before = self.snapshot()
                transaction = self.crash_after(prepared, count)
                result = recover_transaction(self.project, transaction)
                self.assertEqual(result['status'], 'rolled_back')
                self.assertEqual(self.snapshot(), before)
                self.assertFalse((self.project / f'validations/{transaction}.json').exists())
                self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_interrupted_view_deletion_restores_exact_original_bytes(self):
        prepared = self.prepared(self.proposal_with([self.delete()]))
        before = self.snapshot()
        transaction = self.crash_after(prepared, 1)
        self.assertFalse((self.project / 'model/views/v_overview.json').exists())
        self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)

    def test_foreign_view_edit_blocks_recovery_before_restoring_any_other_file(self):
        prepared = self.prepared(self.mixed_proposal())
        transaction = self.crash_after(prepared, 3)
        view_id = next(op['targetId'] for op in prepared['changeSet']['operations'] if op['entity'] == 'view')
        path = f'model/views/{view_id}.json'
        view = self.read(path)
        view['title'] = 'External edit after crash'
        self.write(path, view)
        interrupted = self.snapshot()
        result = recover_transaction(self.project, transaction)
        self.assertEqual(result['status'], 'conflicted')
        self.assertEqual(result['conflicts'], [path])
        self.assertEqual(self.snapshot(), interrupted)
