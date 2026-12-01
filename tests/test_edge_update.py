"""Executable relationship contracts, not just successful JSON writes.

A -> B means A depends on B. Rewiring A -> B to C -> D must review A/C
and their consumers, honor policies on all old/new endpoints, and never
rewrite Node content. Only the final graph must be valid; incomplete writes
must recover both the model and its explanation/history.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from pathlib import Path
import tempfile
from unittest.mock import patch

from test_apply_engine import ProjectCase, engine
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction, request_hash
from inspan.core.impact_paths import edge_ids
from inspan.core.query import ModelQuery
from inspan.core.model_store import decode_json
from inspan.core.project import init_project
from inspan.core.proposal_compiler import CompileError, digest
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal


class EdgeProjectCase(ProjectCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='inspan-edge-contract-')
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name) / '.inspan'
        init_project(Path(self.temp.name))
        for name, layer in (
            ('old_source', 'L2'), ('old_dependency', 'L0'), ('old_consumer', 'L6'),
            ('new_source', 'L3'), ('new_dependency', 'L1'), ('new_consumer', 'L5'),
            ('unrelated', 'L4'),
        ):
            self.write(f'model/nodes/n_{name}.json', {
                'schemaVersion': '0.0.1', 'id': f'n_{name}', 'key': f'{layer}-001',
                'revision': 1, 'layer': layer, 'type': 'design_rule', 'lifecycle': 'draft',
                'title': name, 'content': {'old': 'baseline', 'new': 'replacement'},
            })
        self.edge('e_target', 'old_source', 'old_dependency', watchPaths=['/content/old'])
        self.edge('e_old_consumer', 'old_consumer', 'old_source', watchPaths=['/content/other'])
        self.edge('e_new_consumer', 'new_consumer', 'new_source')
        self.proposal = self.proposal_for([{'op': 'replace', 'path': '/reason', 'value': 'Clarified rationale'}])

    def edge(self, edge_id, source, dependency, **fields):
        value = {
            'schemaVersion': '0.0.1', 'id': edge_id, 'revision': 1,
            'from': f'n_{source}', 'to': f'n_{dependency}', 'type': 'depends_on',
            'status': 'confirmed', 'origin': 'ai', 'reason': 'Fixture dependency',
            **fields,
        }
        self.write(f'model/edges/{edge_id}.json', value)
        return value

    def policy(self, mode, **overrides):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': mode, **overrides}
        self.write('config.json', config)

    def proposal_for(self, patches, edge_id='e_target'):
        edge = self.read(f'model/edges/{edge_id}.json')
        return {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
            'proposalId': f'prop_update_{edge_id}_{edge["revision"]}', 'status': 'ready',
            'summary': 'Revise the relationship while preserving its identity', 'questions': [],
            'operations': [{
                'opId': f'op_update_{edge_id}', 'action': 'update_edge',
                'edgeId': edge_id, 'expectedRevision': edge['revision'],
                'basis': 'user_explicit', 'reason': 'Changed relationship intent', 'changes': patches,
            }],
        }

    def rewire(self):
        return self.proposal_for([
            {'op': 'replace', 'path': '/from', 'value': 'n_new_source'},
            {'op': 'replace', 'path': '/to', 'value': 'n_new_dependency'},
        ])

    def prepared(self, proposal=None):
        return prepare_apply(self.project, self.compile(proposal))

    def impact_ids(self, root, paths=None):
        return {item['nodeId'] for item in ModelQuery(self.project).impact(root, paths)}

    def node_bytes(self):
        return {path: raw for path, raw in self.snapshot().items() if path.startswith('model/nodes/')}

    def add_node_operation(self):
        return {
            'opId': 'op_create_dependency', 'action': 'create_node', 'tempId': 'tmp:new_dependency',
            'basis': 'user_explicit', 'reason': 'A separate design responsibility',
            'node': {'layer': 'L4', 'type': 'design_rule', 'title': 'New dependency',
                     'content': {'rule': 'Newly introduced requirement'}},
        }


class EdgeConnectionTests(EdgeProjectCase):
    def test_compile_and_prepare_describe_an_update_without_changing_the_model(self):
        before = self.snapshot()
        edge = self.read('model/edges/e_target.json')
        proposal = deepcopy(self.proposal)
        change = self.compile(proposal)
        operation = change['operations'][0]
        self.assertEqual(operation, {
            'id': 'op_update_e_target', 'entity': 'edge', 'action': 'update', 'targetId': 'e_target',
            'expectedRevision': 1, 'beforeHash': digest(edge), 'patch': proposal['operations'][0]['changes'],
        })
        self.assertEqual(change['trigger']['entity'], 'edge')
        self.assertEqual(change['trigger']['targetId'], 'e_target')
        prepare_apply(self.project, change)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(proposal, self.proposal)

    def test_rewiring_reviews_old_and_new_consumers_and_preserves_nodes(self):
        self.assertEqual(self.impact_ids('n_old_dependency', ['/content/old']),
                         {'n_old_source', 'n_old_consumer'})
        self.assertEqual(self.impact_ids('n_new_dependency'), set())
        nodes = self.node_bytes()
        before = self.read('model/edges/e_target.json')
        prepared = self.prepared(self.rewire())
        self.assertEqual({item['nodeId'] for item in prepared['impacts']},
                         {'n_old_source', 'n_old_consumer', 'n_new_source', 'n_new_consumer'})
        routes = {item['nodeId']: set(edge_ids(prepared, item['nodeId'])) for item in prepared['impacts']}
        self.assertEqual(routes['n_old_consumer'], {'e_old_consumer'})
        self.assertEqual(routes['n_new_consumer'], {'e_new_consumer'})
        self.assertEqual(set(prepared['approvalRequirement']['nodeIds']), {
            'n_old_source', 'n_old_dependency', 'n_old_consumer',
            'n_new_source', 'n_new_dependency', 'n_new_consumer',
        })
        result = self.apply(prepared)
        self.assertEqual(result['status'], 'applied')
        after = self.read('model/edges/e_target.json')
        self.assertEqual(after, {**before, 'from': 'n_new_source', 'to': 'n_new_dependency', 'revision': 2})
        self.assertEqual(self.impact_ids('n_old_dependency'), set())
        self.assertEqual(self.impact_ids('n_new_dependency', ['/content/old']),
                         {'n_new_source', 'n_new_consumer'})
        self.assertEqual(self.impact_ids('n_new_source'), {'n_new_consumer'})
        self.assertEqual(self.node_bytes(), nodes)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_influence_follows_dependency_direction_for_each_propagating_type(self):
        for relation in ('depends_on', 'implements', 'verifies', 'constrained_by'):
            with self.subTest(relation=relation):
                proposal = self.proposal_for([{'op': 'replace', 'path': '/type', 'value': relation}])
                self.apply(self.prepared(proposal))
                self.assertEqual(self.impact_ids('n_old_dependency', ['/content/old']),
                                 {'n_old_source', 'n_old_consumer'})
                self.assertEqual(self.impact_ids('n_old_source', ['/content/other']), {'n_old_consumer'})
                self.assertEqual(self.impact_ids('n_old_consumer'), set())

    def test_reference_relation_is_browsable_but_stops_automatic_propagation(self):
        prepared = self.prepared(self.proposal_for([{'op': 'replace', 'path': '/type', 'value': 'related_to'}]))
        self.assertEqual({item['nodeId'] for item in prepared['impacts']}, {'n_old_source', 'n_old_consumer'})
        self.apply(prepared)
        self.assertEqual(self.impact_ids('n_old_dependency'), set())
        query = ModelQuery(self.project)
        self.assertIn('n_old_source', {n['id'] for n in query.related('n_old_dependency')['nodes']})
        self.assertIn('n_old_dependency', {n['id'] for n in query.related('n_old_source')['nodes']})

    def test_suggested_and_rejected_links_activate_only_after_confirmation(self):
        previous = 'confirmed'
        for status in ('suggested', 'confirmed', 'rejected', 'suggested', 'confirmed'):
            with self.subTest(status=status):
                prepared = self.prepared(self.proposal_for([{'op': 'replace', 'path': '/status', 'value': status}]))
                # Only a change with a confirmed side moves dependency ground (rejected -> suggested does not).
                # Confirming the same relation (confirmation_only) reviews its source and propagates no further.
                moved = 'confirmed' in (previous, status)
                expected = ({'n_old_source'} if status == 'confirmed' else {'n_old_source', 'n_old_consumer'}
                            if moved else set())
                self.assertEqual({item['nodeId'] for item in prepared['impacts']}, expected)
                previous = status
                self.apply(prepared)
                expected = {'n_old_source', 'n_old_consumer'} if status == 'confirmed' else set()
                self.assertEqual(self.impact_ids('n_old_dependency'), expected)

    def test_unrelated_suggested_and_rejected_consumers_are_not_propagated(self):
        self.edge('e_reference', 'unrelated', 'old_source', type='related_to')
        self.edge('e_suggestion', 'unrelated', 'old_source', status='suggested')
        self.edge('e_rejection', 'unrelated', 'old_source', type='verifies', status='rejected')
        prepared = self.prepared(self.rewire())
        self.assertNotIn('n_unrelated', prepared['approvalRequirement']['nodeIds'])
        self.assertNotIn('n_unrelated', {item['nodeId'] for item in prepared['impacts']})
        self.assertEqual(self.impact_ids('n_old_dependency'), {'n_old_source', 'n_old_consumer'})

    def test_watch_changes_retain_old_review_but_filter_future_content_changes(self):
        prepared = self.prepared(self.proposal_for([
            {'op': 'replace', 'path': '/watchPaths', 'value': ['/content/new']},
        ]))
        self.assertEqual({item['nodeId'] for item in prepared['impacts']}, {'n_old_source', 'n_old_consumer'})
        self.apply(prepared)
        self.assertEqual(self.impact_ids('n_old_dependency', ['/content/old']), set())
        for path in ('/content', '/content/new', '/content/new/detail'):
            self.assertEqual(self.impact_ids('n_old_dependency', [path]), {'n_old_source', 'n_old_consumer'})
        self.assertEqual(self.impact_ids('n_old_dependency', ['/content/newSibling']), set())
        # A downstream Edge's watch is not applied to the initiating Node's path.
        self.assertEqual(self.impact_ids('n_old_source', ['/content/new']), set())
        self.apply(self.prepared(self.proposal_for([{'op': 'remove', 'path': '/watchPaths'}])))
        self.assertEqual(self.impact_ids('n_old_dependency', ['/title']), {'n_old_source', 'n_old_consumer'})

    def test_watch_array_edits_root_pointer_and_escaped_tokens(self):
        self.apply(self.prepared(self.proposal_for([
            {'op': 'add', 'path': '/watchPaths/-', 'value': '/content/a~1b/~0flag'},
            {'op': 'remove', 'path': '/watchPaths/0'},
        ])))
        self.assertEqual(self.impact_ids('n_old_dependency', ['/content/a~1b/~0flag/detail']),
                         {'n_old_source', 'n_old_consumer'})
        self.assertEqual(self.impact_ids('n_old_dependency', ['/content/a/b/~0flag']), set())
        root_watch = self.proposal_for([{'op': 'replace', 'path': '/watchPaths', 'value': ['']}])
        self.apply(self.prepared(root_watch))
        self.assertEqual(self.impact_ids('n_old_dependency', ['/summary']), {'n_old_source', 'n_old_consumer'})

    def test_repointing_to_a_new_node_resolves_temp_ids_before_final_validation(self):
        proposal = self.proposal_for([
            {'op': 'replace', 'path': '/to', 'value': 'tmp:new_dependency'},
            {'op': 'replace', 'path': '/reason', 'value': 'tmp:new_dependency is source evidence'},
        ])
        proposal['operations'].append(self.add_node_operation())  # Create deliberately follows update.
        prepared = self.prepared(proposal)
        created = next(op for op in prepared['changeSet']['operations'] if op['action'] == 'create')
        update = next(op for op in prepared['changeSet']['operations'] if op['action'] == 'update')
        self.assertEqual(update['patch'][0]['value'], created['targetId'])
        self.assertEqual(update['patch'][1]['value'], 'tmp:new_dependency is source evidence')
        self.apply(prepared)
        self.assertEqual(self.impact_ids(created['targetId'], ['/content/old']), {'n_old_source', 'n_old_consumer'})

    def test_final_graph_allows_coordinated_rewiring_without_accepting_a_transient_cycle(self):
        proposal = self.proposal_for([{'op': 'replace', 'path': '/to', 'value': 'n_old_consumer'}])
        with self.assertRaisesRegex(CompileError, 'cycle'):
            self.compile(proposal)
        proposal['operations'] += self.proposal_for([
            {'op': 'replace', 'path': '/to', 'value': 'n_old_dependency'},
        ], 'e_old_consumer')['operations']
        first = self.prepared(proposal)
        proposal['operations'].reverse()
        second = self.prepared(proposal)
        self.assertEqual(first['impacts'], second['impacts'])
        self.assertEqual(first['approvalRequirement'], second['approvalRequirement'])
        self.apply(second)
        self.assertEqual(self.impact_ids('n_old_dependency'), {'n_old_source', 'n_old_consumer'})

    def test_new_link_can_reuse_a_relationship_key_freed_by_an_update(self):
        proposal = self.proposal_for([{'op': 'replace', 'path': '/to', 'value': 'n_new_dependency'}])
        proposal['operations'].insert(0, {
            'opId': 'op_replace_link', 'action': 'link_nodes', 'basis': 'user_explicit',
            'reason': 'Keep the old dependency as a separately identified relationship',
            'from': 'n_old_source', 'to': 'n_old_dependency', 'type': 'depends_on',
        })
        self.apply(self.prepared(proposal))
        self.assertEqual(self.impact_ids('n_old_dependency'), {'n_old_source', 'n_old_consumer'})
        self.assertEqual(self.impact_ids('n_new_dependency'), {'n_old_source', 'n_old_consumer'})
        self.assertEqual(len(ModelQuery(self.project).get_edges('n_old_source', 'outgoing')), 2)

    def test_reversing_a_relationship_reverses_impact_without_changing_its_id(self):
        proposal = self.proposal_for([
            {'op': 'replace', 'path': '/from', 'value': 'n_old_dependency'},
            {'op': 'replace', 'path': '/to', 'value': 'n_old_source'},
        ])
        self.apply(self.prepared(proposal))
        self.assertEqual(self.impact_ids('n_old_dependency'), set())
        self.assertEqual(self.impact_ids('n_old_source'), {'n_old_dependency', 'n_old_consumer'})
        self.assertEqual(self.read('model/edges/e_target.json')['id'], 'e_target')

    def test_content_edit_and_dependency_removal_still_review_the_previous_path(self):
        proposal = self.proposal_for([{'op': 'replace', 'path': '/status', 'value': 'rejected'}])
        proposal['operations'].append({
            'opId': 'op_edit_dependency', 'action': 'update_node', 'nodeId': 'n_old_dependency',
            'expectedRevision': 1, 'basis': 'user_explicit', 'reason': 'Change the depended-on rule',
            'changes': [{'op': 'replace', 'path': '/content/old', 'value': 'Changed design'}],
        })
        change = self.compile(proposal)
        self.assertEqual({item['nodeId'] for item in change['impacts']}, {'n_old_source', 'n_old_consumer'})
        change['impacts'] = []  # A caller cannot hide the old path by removing candidates.
        prepared = prepare_apply(self.project, change)
        self.assertEqual({item['nodeId'] for item in prepared['impacts']}, {'n_old_source', 'n_old_consumer'})
        routes = {item['nodeId']: set(edge_ids(prepared, item['nodeId'])) for item in prepared['impacts']}
        self.assertEqual(routes['n_old_source'], {'e_target'})
        self.assertEqual(routes['n_old_consumer'], {'e_target', 'e_old_consumer'})
        self.apply(prepared)
        self.assertEqual(self.impact_ids('n_old_dependency'), set())

    def test_two_edges_can_swap_keys_when_the_final_graph_is_valid(self):
        self.edge('e_second', 'old_source', 'new_dependency')
        proposal = self.proposal_for([{'op': 'replace', 'path': '/to', 'value': 'n_new_dependency'}])
        proposal['operations'] += self.proposal_for([
            {'op': 'replace', 'path': '/to', 'value': 'n_old_dependency'},
        ], 'e_second')['operations']
        first = self.prepared(proposal)
        proposal['operations'].reverse()
        self.assertEqual(first['impacts'], self.prepared(proposal)['impacts'])
        self.apply(first)
        self.assertEqual(self.read('model/edges/e_target.json')['to'], 'n_new_dependency')
        self.assertEqual(self.read('model/edges/e_second.json')['to'], 'n_old_dependency')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_new_source_and_existing_consumer_can_be_connected_in_one_transaction(self):
        proposal = self.proposal_for([{'op': 'replace', 'path': '/from', 'value': 'tmp:new_dependency'}])
        proposal['operations'] += self.proposal_for([
            {'op': 'replace', 'path': '/to', 'value': 'tmp:new_dependency'},
        ], 'e_old_consumer')['operations']
        proposal['operations'].append(self.add_node_operation())
        prepared = self.prepared(proposal)
        created = next(op['targetId'] for op in prepared['changeSet']['operations'] if op['action'] == 'create')
        self.assertEqual({item['nodeId'] for item in prepared['impacts']}, {'n_old_source', 'n_old_consumer'})
        self.assertEqual(set(prepared['approvalRequirement']['nodeIds']),
                         {'n_old_source', 'n_old_dependency', 'n_old_consumer', created})
        self.apply(prepared)
        self.assertEqual(self.impact_ids('n_old_dependency', ['/content/old']), {created, 'n_old_consumer'})
        self.assertEqual(self.impact_ids('n_old_source'), set())


class EdgeIntegrityTests(EdgeProjectCase):
    def assert_rejected_patch(self, patches, code):
        before = self.snapshot()
        with self.assertRaises(CompileError):
            self.compile(self.proposal_for(patches))
        change = self.compile()
        change['operations'][0]['patch'] = patches
        self.expect_error(code, prepare_apply, self.project, change)
        self.assertEqual(self.snapshot(), before)

    def test_dangling_self_and_duplicate_links_are_rejected_even_in_direct_changesets(self):
        self.assert_rejected_patch([{'op': 'replace', 'path': '/to', 'value': 'n_missing'}], 'INVALID_MODEL')
        self.assert_rejected_patch([{'op': 'replace', 'path': '/to', 'value': 'n_old_source'}], 'INVALID_MODEL')
        self.assert_rejected_patch([
            {'op': 'replace', 'path': '/from', 'value': 'n_old_consumer'},
            {'op': 'replace', 'path': '/to', 'value': 'n_old_source'},
        ], 'INVALID_MODEL')

    def test_related_to_duplicates_are_symmetric_even_with_a_different_status(self):
        self.edge('e_reference', 'old_dependency', 'old_source', type='related_to', status='rejected')
        self.assert_rejected_patch([{'op': 'replace', 'path': '/type', 'value': 'related_to'}], 'INVALID_MODEL')

    def test_updating_metadata_does_not_free_the_relationship_key_for_a_duplicate_link(self):
        proposal = deepcopy(self.proposal)
        proposal['operations'].append({
            'opId': 'op_duplicate', 'action': 'link_nodes', 'basis': 'inferred',
            'reason': 'A different reason is not a different dependency',
            'from': 'n_old_source', 'to': 'n_old_dependency', 'type': 'depends_on',
        })
        with self.assertRaisesRegex(CompileError, 'duplicate'):
            self.compile(proposal)
        direct = self.compile()
        duplicate = self.read('model/edges/e_target.json')
        duplicate.update(id='e_duplicate', status='suggested')
        direct['operations'].append({
            'id': 'op_duplicate', 'entity': 'edge', 'action': 'create', 'targetId': 'e_duplicate', 'data': duplicate,
        })
        self.expect_error('INVALID_MODEL', prepare_apply, self.project, direct)

    def test_confirmation_or_type_change_cannot_activate_a_dependency_cycle(self):
        self.edge('e_reverse', 'old_dependency', 'old_source', status='suggested')
        proposal = self.proposal_for([{'op': 'replace', 'path': '/status', 'value': 'confirmed'}], 'e_reverse')
        with self.assertRaisesRegex(CompileError, 'cycle'):
            self.compile(proposal)
        edge = self.read('model/edges/e_reverse.json')
        direct = self.compile()
        direct['operations'] = [{
            'id': 'op_confirm', 'entity': 'edge', 'action': 'update', 'targetId': edge['id'],
            'expectedRevision': 1, 'beforeHash': digest(edge),
            'patch': proposal['operations'][0]['changes'],
        }]
        self.expect_error('DEPENDENCY_CYCLE', prepare_apply, self.project, direct)
        edge.update(type='related_to', status='confirmed')
        self.write('model/edges/e_reverse.json', edge)
        proposal = self.proposal_for([{'op': 'replace', 'path': '/type', 'value': 'verifies'}], 'e_reverse')
        with self.assertRaisesRegex(CompileError, 'cycle'):
            self.compile(proposal)
        direct['operations'][0].update(beforeHash=digest(edge), patch=proposal['operations'][0]['changes'])
        self.expect_error('DEPENDENCY_CYCLE', prepare_apply, self.project, direct)

    def test_jointly_created_cycle_is_rejected_even_when_each_edit_alone_is_valid(self):
        self.edge('e_second', 'new_source', 'new_dependency')
        left = self.proposal_for([{'op': 'replace', 'path': '/to', 'value': 'n_new_source'}])
        right = self.proposal_for([{'op': 'replace', 'path': '/to', 'value': 'n_old_source'}], 'e_second')
        left_change, right_change = self.compile(left), self.compile(right)
        self.prepared(left)
        self.prepared(right)
        left['operations'] += right['operations']
        with self.assertRaisesRegex(CompileError, 'cycle'):
            self.compile(left)
        left_change['operations'] += right_change['operations']
        self.expect_error('DEPENDENCY_CYCLE', prepare_apply, self.project, left_change)

    def test_identity_provenance_and_managed_metadata_cannot_be_patched(self):
        for field, value in (('id', 'e_other'), ('schemaVersion', '9.0'), ('revision', 99),
                             ('origin', 'human'), ('createdAt', '2026-10-21T12:00:00Z'),
                             ('updatedAt', '2026-10-21T12:00:00Z'), ('content', {})):
            with self.subTest(field=field):
                self.assert_rejected_patch([{'op': 'add', 'path': '/' + field, 'value': value}], 'INVALID_PATCH')
        direct = self.compile()
        node = self.read('model/nodes/n_old_source.json')
        direct['operations'][0].update(entity='node', targetId=node['id'], beforeHash=digest(node),
                                      patch=[{'op': 'add', 'path': '/from', 'value': 'n_new_source'}])
        self.expect_error('INVALID_PATCH', prepare_apply, self.project, direct)

    def test_invalid_watch_pointers_and_empty_or_duplicate_watches_are_rejected(self):
        for value in ([], ['content/old'], ['\n'], ['/content/a~2b'], ['/content/end~'],
                      ['/content/old', '/content/old'], [None]):
            with self.subTest(value=value):
                self.assert_rejected_patch([{'op': 'replace', 'path': '/watchPaths', 'value': value}], 'INVALID_ENTITY')
        self.assert_rejected_patch([{'op': 'remove', 'path': '/watchPaths/0'}], 'INVALID_ENTITY')
        self.assert_rejected_patch([{'op': 'add', 'path': '/watchPaths/01', 'value': '/title'}], 'INVALID_PATCH')
        self.assert_rejected_patch([{'op': 'replace', 'path': '/watchPaths/9', 'value': '/title'}], 'INVALID_PATCH')

    def test_required_edge_fields_and_values_stay_schema_valid(self):
        for field, value in (('status', 'approved'), ('type', 'unknown'), ('reason', ''), ('from', 7)):
            with self.subTest(field=field):
                self.assert_rejected_patch([{'op': 'replace', 'path': '/' + field, 'value': value}], 'INVALID_ENTITY')
        self.assert_rejected_patch([{'op': 'remove', 'path': '/to'}], 'INVALID_ENTITY')

    def test_unknown_temporary_endpoint_and_temporary_self_edge_never_reach_disk(self):
        proposal = self.proposal_for([{'op': 'replace', 'path': '/to', 'value': 'tmp:missing_node'}])
        self.assertTrue(validate_proposal(proposal, self.project))
        with self.assertRaises(CompileError):
            self.compile(proposal)
        proposal = self.proposal_for([
            {'op': 'replace', 'path': '/from', 'value': 'tmp:new_dependency'},
            {'op': 'replace', 'path': '/to', 'value': 'tmp:new_dependency'},
        ])
        proposal['operations'].append(self.add_node_operation())
        with self.assertRaisesRegex(CompileError, 'self relationship'):
            self.compile(proposal)
        direct = self.compile()
        direct['operations'][0]['patch'] = [{'op': 'replace', 'path': '/to', 'value': 'tmp:new_dependency'}]
        self.expect_error('INVALID_ENTITY', prepare_apply, self.project, direct)

    def test_two_updates_or_update_and_delete_cannot_target_the_same_edge(self):
        for action in ('update_edge', 'unlink_nodes'):
            with self.subTest(action=action):
                proposal = deepcopy(self.proposal)
                other = deepcopy(proposal['operations'][0])
                other.update(opId='op_second', action=action)
                if action == 'unlink_nodes':
                    other.pop('changes')
                proposal['operations'].append(other)
                with self.assertRaisesRegex(CompileError, 'one update or unlink per Edge'):
                    self.compile(proposal)
                change = self.compile()
                other = deepcopy(change['operations'][0])
                other['id'] = 'op_second'
                if action == 'unlink_nodes':
                    other['action'] = 'delete'
                    other.pop('patch')
                change['operations'].append(other)
                self.expect_error('DUPLICATE_OPERATION', prepare_apply, self.project, change)

    def test_revision_hash_and_actual_filename_are_preserved_as_preconditions(self):
        proposal = deepcopy(self.proposal)
        proposal['operations'][0]['expectedRevision'] = 99
        with self.assertRaisesRegex(CompileError, 'expectedRevision'):
            self.compile(proposal)
        original = self.compile()
        for field, value in (('expectedRevision', 99), ('beforeHash', '0' * 64)):
            change = deepcopy(original)
            change['operations'][0][field] = value
            self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, change)
        change = deepcopy(original)
        del change['operations'][0]['beforeHash']
        self.expect_error('MISSING_PRECONDITION', prepare_apply, self.project, change)
        old_path = self.project / 'model/edges/e_target.json'
        old_path.rename(old_path.with_name('dependency.json'))
        result = self.apply(prepare_apply(self.project, original))
        self.assertIn('model/edges/dependency.json', result['paths'])
        self.assertFalse(old_path.exists())
        self.assertEqual(self.read('model/edges/dependency.json')['revision'], 2)


class EdgePolicyAndRecoveryTests(EdgeProjectCase):
    def test_strict_policy_on_any_old_new_endpoint_or_consumer_cannot_be_detached(self):
        for layer in ('L0', 'L1', 'L2', 'L3', 'L5', 'L6'):
            with self.subTest(strict_layer=layer):
                self.policy('autonomous', layerModes={layer: 'strict'}, requiresExplicitApprovalFor=[])
                prepared = self.prepared(self.rewire())
                self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
                self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.policy('autonomous', layerModes={'L4': 'strict'}, requiresExplicitApprovalFor=[])
        self.assertFalse(self.prepared(self.rewire())['approvalRequirement']['required'])

    def test_balanced_requires_relationship_review_even_when_every_node_is_touched_draft(self):
        proposal = self.proposal_for([
            {'op': 'add', 'path': '/watchPaths', 'value': ['/content/new']},
        ], 'e_new_consumer')
        for node_id in ('n_new_source', 'n_new_consumer'):
            proposal['operations'].append({
                'opId': f'op_{node_id}', 'action': 'update_node', 'nodeId': node_id, 'expectedRevision': 1,
                'basis': 'user_explicit', 'reason': 'Supplement the draft',
                'changes': [{'op': 'add', 'path': '/summary', 'value': 'Supplemental context'}],
            })
        self.policy('balanced', requiresExplicitApprovalFor=[])
        prepared = self.prepared(proposal)
        self.assertEqual(prepared['impacts'], [])
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
        self.assertEqual(prepared['approvalRequirement']['balancedReviewReasons'], ['relationship_update'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_autonomous_retains_the_separate_destructive_patch_policy(self):
        self.policy('autonomous')
        prepared = self.prepared(self.rewire())
        self.assertEqual(prepared['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.policy('autonomous', requiresExplicitApprovalFor=[])
        prepared = self.prepared(self.rewire())
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.expect_error('APPROVAL_REJECTED', apply_changeset, self.project, prepared,
                          {'status': 'rejected', 'requestHash': prepared['requestHash']})
        result = apply_changeset(self.project, prepared)
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(self.read(f'changes/{result["changeSetId"]}.json')['approval'], {'status': 'not_required'})

    def test_confirming_a_relation_is_not_destructive_but_rejecting_or_rewiring_still_is(self):
        # `edge.confirm` (suggested/rejected -> confirmed) replaces /status by design;
        # it is a confirmed relation, not data loss. Every other replace/remove keeps
        # the separate destructive-change policy.
        self.policy('autonomous')
        confirm = [{'op': 'replace', 'path': '/status', 'value': 'confirmed'}]
        attempts = 0

        def proposal(patches):
            nonlocal attempts
            attempts += 1
            return {**self.proposal_for(patches), 'proposalId': f'prop_confirm_{attempts}'}
        for status in ('suggested', 'rejected'):
            with self.subTest(status=status):
                edge = self.edge('e_target', 'old_source', 'old_dependency', status=status, watchPaths=['/content/old'])
                for patches in (confirm, [{'op': 'remove', 'path': '/status'}, {'op': 'add', 'path': '/status', 'value': 'confirmed'}]):
                    prepared = self.prepared(proposal(patches))
                    self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
                    self.assertFalse(prepared['approvalRequirement']['required'])
                result = apply_changeset(self.project, prepared)
                self.assertEqual(result['status'], 'applied')
                after = self.read('model/edges/e_target.json')
                self.assertEqual((after['status'], after['revision'], after['watchPaths']),
                                 ('confirmed', edge['revision'] + 1, ['/content/old']))
                self.write('model/edges/e_target.json', edge)
        self.edge('e_target', 'old_source', 'old_dependency', status='suggested')
        # A suggestion was never propagation ground: rejecting it, rewording the reason or a
        # net-unchanged status is not data loss. Re-pointing the relation is.
        for patches, destructive in (
            ([{'op': 'replace', 'path': '/status', 'value': 'rejected'}], False),
            (confirm + [{'op': 'replace', 'path': '/reason', 'value': 'Rewritten'}], False),
            ([{'op': 'replace', 'path': '/status', 'value': 'confirmed'},
              {'op': 'replace', 'path': '/status', 'value': 'suggested'}], False),
            ([{'op': 'replace', 'path': '/from', 'value': 'n_new_source'}], True),
        ):
            with self.subTest(patches=patches):
                prepared = self.prepared(proposal(patches))
                if destructive:
                    self.assertEqual(prepared['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])
                    self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
                else:
                    self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
        # Un-confirming a confirmed relation removes dependency ground.
        self.edge('e_target', 'old_source', 'old_dependency', status='confirmed')
        for status in ('suggested', 'rejected'):
            with self.subTest(unconfirm=status):
                prepared = self.prepared(proposal([{'op': 'replace', 'path': '/status', 'value': status}]))
                self.assertEqual(prepared['approvalRequirement']['explicitRiskFlags'], ['destructive_change'])
                self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_agent_supplied_none_impacts_and_forged_policy_cannot_hide_old_connections(self):
        change = self.compile(self.rewire())
        change['impacts'] = [{**item, 'decision': 'none'} for item in change['impacts']]
        prepared = prepare_apply(self.project, change)
        self.assertTrue(all(item['decision'] == 'review' for item in prepared['impacts']))
        original = deepcopy(prepared)
        prepared['approvalRequirement'].update(required=False, nodeIds=['n_new_source'], balancedReviewReasons=[])
        prepared['requestHash'] = request_hash(prepared)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared)
        approval = self.approve(original)
        approval['requestHash'] = '0' * 64
        self.expect_error('APPROVAL_CONFLICT', apply_changeset, self.project, original, approval)

    def test_history_and_validation_capture_edge_change_without_approving_nodes(self):
        node = self.read('model/nodes/n_old_source.json')
        node['lifecycle'] = 'approved'
        self.write('model/nodes/n_old_source.json', node)
        before = self.read('model/edges/e_target.json')
        nodes = self.node_bytes()
        prepared = self.prepared(self.rewire())
        result = self.apply(prepared)
        self.assertEqual(self.node_bytes(), nodes)
        self.assertNotIn('lifecycleChanges', prepared)
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['operations'], prepared['changeSet']['operations'])
        self.assertEqual(history['trigger']['targetId'], 'e_target')
        self.assertEqual(history['validation']['status'], 'unverified')
        report = self.read(f'validations/{result["transactionId"]}.json')
        self.assertEqual(set(report['reviewNodeIds']), {'n_old_source', 'n_old_consumer', 'n_new_source', 'n_new_consumer'})
        # An Edge-only change writes no Node file: no rows, and coverage still counts every live Node.
        self.assertEqual((report['nodes'], report['coverage']['listed']), ([], 'written'))
        self.assertEqual(report['coverage']['liveNodes'], len(ModelQuery(self.project).nodes))
        self.assertEqual(sum(g['nodeCount'] for g in report['coverage']['contentValidation']), report['coverage']['liveNodes'])
        manifest = engine.load_manifest(self.project, result['transactionId'])
        entry = next(item for item in manifest['files'] if item['path'] == 'model/edges/e_target.json')
        self.assertEqual(decode_json(engine.unpack(entry['before'])), before)
        self.assertEqual(decode_json(engine.unpack(entry['after'])), self.read('model/edges/e_target.json'))

    def test_external_edits_and_replay_cannot_overwrite_or_apply_twice(self):
        prepared = self.prepared(self.rewire())
        edge = self.read('model/edges/e_target.json')
        edge['reason'] = 'External edit without revision bump'
        self.write('model/edges/e_target.json', edge)
        self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, prepared['changeSet'])
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))
        fresh = self.prepared(self.rewire())
        self.apply(fresh)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, fresh, self.approve(fresh))
        self.expect_error('DUPLICATE_CHANGESET', prepare_apply, self.project, fresh['changeSet'])

    def mixed_proposal(self):
        proposal = self.proposal_for([{'op': 'replace', 'path': '/to', 'value': 'tmp:new_dependency'}])
        proposal['operations'].append(self.add_node_operation())
        return proposal

    def test_history_write_failure_restores_both_new_node_and_updated_edge(self):
        prepared = self.prepared(self.mixed_proposal())
        before = self.snapshot()
        original_write = engine.write_file
        created_id = next(op['targetId'] for op in prepared['changeSet']['operations'] if op['action'] == 'create')
        failed = False

        def fail_history(project, relative, data):
            nonlocal failed
            if relative.startswith('changes/') and data is not None and not failed:
                failed = True
                self.assertEqual(self.read('model/edges/e_target.json')['to'], created_id)
                self.assertTrue((self.project / f'model/nodes/{created_id}.json').is_file())
                raise OSError('injected history write failure after Node and Edge writes')
            return original_write(project, relative, data)

        with patch.object(engine, 'write_file', fail_history):
            result = self.apply(prepared)
        self.assertTrue(failed)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)

    def test_crash_after_each_partial_stage_restores_connections_and_history(self):
        for count in (1, 2, 3):
            with self.subTest(written_files=count):
                prepared = self.prepared(self.mixed_proposal())
                before = self.snapshot()
                transaction = self.crash_after(prepared, count)
                result = recover_transaction(self.project, transaction)
                self.assertEqual(result['status'], 'rolled_back')
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.impact_ids('n_old_dependency'), {'n_old_source', 'n_old_consumer'})

    def test_recovery_detects_foreign_edge_edit_before_restoring_any_other_file(self):
        prepared = self.prepared(self.mixed_proposal())
        transaction = self.crash_after(prepared, 2)
        edge = self.read('model/edges/e_target.json')
        edge['reason'] = 'External edit after the interruption'
        self.write('model/edges/e_target.json', edge)
        interrupted = self.snapshot()
        result = recover_transaction(self.project, transaction)
        self.assertEqual(result['status'], 'conflicted')
        self.assertEqual(result['conflicts'], ['model/edges/e_target.json'])
        self.assertEqual(self.snapshot(), interrupted)
