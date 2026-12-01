"""Settlement proposes one approval-homogeneous part and never writes the design itself."""
import _paths  # noqa: F401
from copy import deepcopy
from unittest.mock import patch

from inspan.core.draft_settle import DraftSettleError, item_operations, read_settle, settle_part
from inspan.core.query import ModelQuery
from inspan.core.apply_engine import prepare_apply
from inspan.core.proposal_compiler import compile_proposal
from test_node_deletion import DeletionCase
from test_artifact_model import binding, create_op


class SettleTests(DeletionCase):
    def decision(self, nid=None, action='promote', **extra):
        value = ModelQuery(self.project).get_node(nid or self.node)
        return {'nodeId': value['id'], 'revision': value['revision'], 'action': action,
                'reason': 'Checked the documented responsibility against the implementation', **extra}

    def settle(self, *items, **kwargs):
        return settle_part(self.project, {'settle': list(items)}, **kwargs)

    def test_promotion_returns_one_compilable_part_without_writing_model(self):
        before = self.snapshot()
        result = self.settle(self.decision(), self.decision(self.other))
        self.assertEqual(result['status'], 'written', result)
        self.assertEqual(result['part']['nodeIds'], [self.node, self.other])
        self.assertEqual(result['part']['operations'], 2)
        self.assertEqual(self.snapshot(), before)
        change, _ = compile_proposal(result['proposal'], self.project)
        self.apply(prepare_apply(self.project, change))
        self.assertEqual(ModelQuery(self.project).get_node(self.node)['lifecycle'], 'review')

    def test_never_confirmed_draft_cannot_be_deprecated(self):
        result = self.settle(self.decision(action='deprecate'))
        self.assertEqual(result['status'], 'refused')
        self.assertEqual(result['refused'][0]['code'], 'DEPRECATE_NEVER_CONFIRMED')
        self.assertIsNone(result['proposal'])

    def test_hold_uses_normal_compiler_stamps(self):
        result = self.settle(self.decision(action='hold', hold={'reason': 'Wait for the external contract'}))
        self.assertEqual(result['status'], 'written', result)
        change, _ = compile_proposal(result['proposal'], self.project)
        self.apply(prepare_apply(self.project, change))
        hold = ModelQuery(self.project).get_node(self.node)['content']['x-draftHold']
        self.assertEqual(hold['changeSetId'], change['id'])

    def test_stale_is_atomic_unless_explicitly_dropped(self):
        stale = dict(self.decision(), revision=999)
        result = self.settle(stale, self.decision(self.other))
        self.assertEqual(result['status'], 'refused')
        self.assertIsNone(result['proposal'])
        result = self.settle(stale, self.decision(self.other), drop_stale=True)
        self.assertEqual(result['part']['nodeIds'], [self.other])
        self.assertEqual(result['dropped'][0]['code'], 'SETTLE_STALE')

    def test_max_ops_leaves_remaining_decisions(self):
        result = self.settle(self.decision(), self.decision(self.other), max_ops=1)
        self.assertEqual((result['part']['operations'], result['remaining']), (1, 1))

    def test_merge_and_mixed_input_are_refused(self):
        with self.assertRaises(DraftSettleError) as caught:
            read_settle({'items': [], 'settle': [self.decision()]})
        self.assertEqual(caught.exception.code, 'SETTLE_MIXED')
        result = self.settle(self.decision(action='merge'))
        self.assertEqual(result['refused'][0]['code'], 'SETTLE_MERGE_SEPARATE')

    def test_trash_into_moves_edges_and_drops_self_reference(self):
        self.commit([self.operation('link_nodes', **{'from': self.node, 'to': self.other, 'type': 'depends_on'})])
        result = self.settle(self.decision(action='trash', into=self.other))
        self.assertEqual(result['status'], 'written', result)
        self.assertEqual({op['action'] for op in result['proposal']['operations']}, {'unlink_nodes', 'delete_node'})
        self.assertTrue(any('EDGE_DROPPED_ON_MOVE' in warning for warning in result['warnings']))
        change, _ = compile_proposal(result['proposal'], self.project)
        self.apply(prepare_apply(self.project, change))
        self.assertNotIn(self.node, ModelQuery(self.project).nodes)

    def test_ai_flag_needs_effective_ai_mode(self):
        with self.assertRaises(DraftSettleError) as caught:
            self.settle(self.decision(), ai='ai:tester')
        self.assertEqual(caught.exception.code, 'AI_DECIDES_OFF')

    def test_node_keys_are_resolved_before_a_part_is_named(self):
        decision = self.decision()
        decision['nodeId'] = ModelQuery(self.project).get_node(self.node)['key']
        result = self.settle(decision)
        self.assertEqual(result['status'], 'written', result)
        self.assertEqual(result['part']['nodeIds'], [self.node])

    def test_estimate_promotion_is_refused_with_the_question_kept(self):
        value = ModelQuery(self.project).get_node(self.node)
        value['content']['x-inferred'] = [{'id': 'qi_settle', 'status': 'open', 'blocking': False,
                                          'guess': 'An assumed responsibility', 'question': 'Does this responsibility belong here?'}]
        self.write(f'model/nodes/{self.node}.json', value)
        result = self.settle(self.decision())
        self.assertEqual(result['refused'][0]['code'], 'ESTIMATE_NOT_DRAFT')
        self.assertEqual(ModelQuery(self.project).get_node(self.node)['content']['x-inferred'], value['content']['x-inferred'])

    def test_different_layers_are_left_for_separate_parts(self):
        change = self.commit([self.operation('create_node', tempId='tmp:otherlayer', node={
            'layer': 'L4', 'type': 'service', 'title': 'Different layer', 'content': {'description': 'Different role'}})])
        fourth = change['operations'][0]['targetId']
        result = self.settle(self.decision(), self.decision(fourth))
        self.assertEqual(result['part']['nodeIds'], [self.node])
        self.assertEqual(result['remaining'], 1)

    def test_trash_into_moves_artifact_and_view_references(self):
        change = self.commit([create_op('src/settle.py', [binding(self.node)]),
                              self.operation('create_view', tempId='tmp:view', view={
                                  'title': 'A reading order', 'sections': [{'title': 'Feature', 'nodeIds': [self.node]}]})])
        ids = {op['entity']: op['targetId'] for op in change['operations']}
        result = self.settle(self.decision(action='trash', into=self.other))
        self.assertEqual(result['status'], 'written', result)
        changes, _ = compile_proposal(result['proposal'], self.project)
        self.apply(prepare_apply(self.project, changes))
        query = ModelQuery(self.project)
        self.assertEqual(query.artifacts[ids['artifact']]['bindings'][0]['nodeId'], self.other)
        self.assertEqual(query.views[ids['view']]['sections'][0]['nodeIds'], [self.other])

    def test_prepared_target_is_excluded_without_dropping_other_decisions(self):
        proposal = self.make_proposal([self.operation('transition_node', nodeId=self.node,
                                      expectedRevision=self.decision()['revision'], fromLifecycle='draft', toLifecycle='review')])
        prepared = prepare_apply(self.project, self.compile(proposal))
        folder = self.project.parent / 'design'
        folder.mkdir(exist_ok=True)
        from inspan.core.model_store import encode_json
        (folder / 'waiting.prepared.json').write_bytes(encode_json(prepared))
        result = self.settle(self.decision(), self.decision(self.other))
        self.assertEqual(result['part']['nodeIds'], [self.other])
        self.assertEqual(result['excluded'], [{'nodeId': self.node, 'code': 'SETTLE_PENDING_ELSEWHERE'}])

    def test_deferred_route_knows_when_the_queue_will_fill(self):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'balanced', 'deferReview': {'maxOpen': 1}}
        self.write('config.json', config)
        result = self.settle(self.decision())
        self.assertEqual(result['part']['route'], 'deferred', result)
        self.assertTrue(result['deferQueue']['fullAfter'])

    def test_hold_renewal_after_brief_reopen_keeps_original_start(self):
        first = self.settle(self.decision(action='hold', hold={'reason': 'Wait for the provider contract'}))
        change, _ = compile_proposal(first['proposal'], self.project)
        self.apply(prepare_apply(self.project, change))
        held_since = change['id']
        current = self.decision()
        self.commit([self.operation('transition_node', nodeId=self.node, expectedRevision=current['revision'],
                                    fromLifecycle='draft', toLifecycle='review')])
        current = self.decision()
        self.commit([self.operation('update_node', nodeId=self.node, expectedRevision=current['revision'],
                                    changes=[{'op': 'replace', 'path': '/content/description',
                                              'value': 'The provider requires another review'}])])
        renewed = self.settle(self.decision(action='hold', hold={'reason': 'Wait for the revised provider contract'}))
        self.assertEqual(renewed['status'], 'written', renewed)
        change, _ = compile_proposal(renewed['proposal'], self.project)
        self.apply(prepare_apply(self.project, change))
        hold = ModelQuery(self.project).get_node(self.node)['content']['x-draftHold']
        self.assertEqual(hold['heldSince'], held_since)
        self.assertNotEqual(hold['changeSetId'], held_since)

    def test_previously_confirmed_draft_can_be_deprecated(self):
        self.commit([self.operation('transition_node', nodeId=self.node, expectedRevision=self.decision()['revision'],
                                    fromLifecycle='draft', toLifecycle='review')])
        self.commit([self.operation('update_node', nodeId=self.node, expectedRevision=self.decision()['revision'],
                                    changes=[{'op': 'replace', 'path': '/content/description', 'value': 'Retired responsibility'}])])
        result = self.settle(self.decision(action='deprecate'))
        self.assertEqual(result['status'], 'written', result)

    def test_regular_group_is_preferred_when_an_important_group_comes_first(self):
        value = ModelQuery(self.project).get_node(self.node)
        value['content']['x-important'] = [{'path': '/content/description', 'value': value['content']['description'],
                                          'why': 'This responsibility must remain until the owner agrees'}]
        self.write(f'model/nodes/{self.node}.json', value)
        result = self.settle(self.decision(action='trash'), self.decision(self.other, action='trash'))
        self.assertEqual(result['status'], 'written', result)
        self.assertEqual(result['part']['nodeIds'], [self.other])
        self.assertEqual(result['separate'], [{'nodeId': self.node, 'why': 'important_change'}])

    def test_owner_human_question_removal_is_separate_and_warns_before_apply(self):
        value = ModelQuery(self.project).get_node(self.node)
        value['content']['x-inferred'] = [{'id': 'qi_owner', 'status': 'open', 'blocking': False,
                                          'owner': 'human', 'guess': 'The owner may want this responsibility',
                                          'question': 'Should this responsibility remain?'}]
        self.write(f'model/nodes/{self.node}.json', value)
        result = self.settle(self.decision(action='trash'))
        self.assertEqual(result['status'], 'written', result)
        self.assertEqual(result['part']['route'], 'human_terminal')
        self.assertEqual(result['separate'], [{'nodeId': self.node, 'why': 'human_terminal'}])
        self.assertTrue(any('SETTLE_CLOSES_RECORD' in warning and 'qi_owner' in warning
                            for warning in result['warnings']))
        self.assertIn(self.node, ModelQuery(self.project).nodes)

    def test_reference_operations_count_toward_the_part_limit(self):
        self.commit([create_op('src/settle.py', [binding(self.node)])])
        decision = self.decision(action='trash', into=self.other)
        result = self.settle(decision, max_ops=1)
        self.assertEqual(result['status'], 'refused')
        self.assertIsNone(result['proposal'])
        result = self.settle(decision, max_ops=2)
        self.assertEqual(result['part']['operations'], 2)

    def test_shared_view_moves_split_into_valid_parts(self):
        change = self.commit([self.operation('create_node', tempId='tmp:survivor', node={
            'layer': 'L6', 'type': 'feature_specification', 'title': 'Kept responsibility',
            'content': {'description': 'Keep the distinct responsibility'}}),
            self.operation('create_view', tempId='tmp:sharedview', view={
                'title': 'Shared references', 'sections': [{'title': 'Responsibilities',
                                                          'nodeIds': [self.node, self.other]}]})])
        survivor = next(op['targetId'] for op in change['operations'] if op['entity'] == 'node')
        result = self.settle(self.decision(action='trash', into=survivor),
                             self.decision(self.other, action='trash', into=survivor))
        self.assertEqual(result['status'], 'written', result)
        self.assertEqual(result['part']['nodeIds'], [self.node])
        self.assertEqual(result['remaining'], 1)
        change, _ = compile_proposal(result['proposal'], self.project)
        self.apply(prepare_apply(self.project, change))
        self.assertNotIn(self.node, ModelQuery(self.project).nodes)
        self.assertIn(self.other, ModelQuery(self.project).nodes)

    def test_combined_approval_change_reduces_the_part(self):
        original = prepare_apply
        def changed_requirement(project, change):
            prepared = original(project, change)
            if len(change['operations']) > 1:
                prepared['approvalRequirement']['required'] = not prepared['approvalRequirement']['required']
            return prepared
        with patch('inspan.core.apply_engine.prepare_apply', side_effect=changed_requirement):
            result = self.settle(self.decision(), self.decision(self.other))
        self.assertEqual(result['part']['nodeIds'], [self.node])
        self.assertEqual(result['remaining'], 1)

    def test_default_limit_is_reduced_by_deferred_review(self):
        operations = [dict(self.operation('create_node', tempId=f'tmp:part{i}', node={
            'layer': 'L6', 'type': 'feature_specification', 'title': f'Partition responsibility {i}',
            'content': {'description': f'Distinct partition responsibility {i}'}}), opId=f'op_part{i}')
            for i in range(19)]
        change = self.commit(operations)
        decisions = [self.decision(nid) for nid in [self.node, self.other,
                     *(op['targetId'] for op in change['operations'])]]
        self.assertEqual(self.settle(*decisions)['part']['operations'], 21)
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'balanced', 'deferReview': {'maxOpen': 25}}
        self.write('config.json', config)
        result = self.settle(*decisions)
        self.assertEqual(result['part']['operations'], 20)
        self.assertEqual(result['remaining'], 1)

    def test_key_and_id_cannot_settle_the_same_node_twice(self):
        first = self.decision()
        second = dict(first, nodeId=ModelQuery(self.project).get_node(self.node)['key'])
        with self.assertRaises(DraftSettleError) as caught:
            self.settle(first, second)
        self.assertEqual(caught.exception.code, 'SETTLE_DUPLICATE_NODE')
