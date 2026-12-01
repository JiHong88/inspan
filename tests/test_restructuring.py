"""Responsibility boundaries must account for every reference, not just dangling IDs.

Fixtures declare independent expected assignments. All approvals are synthetic.
Split: C -> A.notify becomes C -> B.notification, while A.task survives.
Merge: C -> A and C -> B become one explicit C -> A relationship.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import base64
from copy import deepcopy
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

from test_apply_engine import ProjectCase, SimulatedCrash, engine, ROOT
from inspan.core.apply_engine import ApplyError, apply_changeset, prepare_apply, recover_transaction
from inspan.core.query import ModelQuery
from inspan.core.erasure import prepare_erasure
from inspan.core.history import HistoryQuery
from inspan.core.model_store import RecoveryRequiredError, decode_json, encode_json, pending_transactions
from inspan.core.node_trash import prepare_node_restore
from inspan.core.project import init_project
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.restructuring import get_restructuring_context
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_project


class RestructuringCase(ProjectCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='inspan-restructuring-')
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name)
        self.project = self.app / '.inspan'
        init_project(self.app)
        self.sequence = 0
        for index, (name, content) in enumerate((
            ('alpha', {'task': {'rule': 'Retained task responsibility'}, 'notify': {'rule': 'Old notification'}}),
            ('beta', {'notify': {'rule': 'Adopted notification'}}),
            ('consumer', {'description': 'Notification consumer'}),
            ('unrelated', {'description': 'Independent design'}),
        ), 1):
            self.write(f'model/nodes/n_{name}.json', {
                'schemaVersion': '0.0.1', 'id': 'n_' + name, 'key': f'DOM-{index:03d}',
                'layer': 'L1' if name in ('alpha', 'beta') else 'L3', 'type': 'design_rule',
                'title': name, 'revision': 1, 'lifecycle': 'draft', 'content': content,
            })
        self.edge('e_consumer', 'n_consumer', 'n_alpha', watchPaths=['/content/notify'])
        self.edge('e_related', 'n_alpha', 'n_unrelated', type='related_to', status='rejected')
        self.write('model/views/v_shared.json', {'schemaVersion': '0.0.1', 'id': 'v_shared', 'revision': 1,
            'title': 'Shared document', 'sections': [
                {'title': 'First', 'nodeIds': ['n_alpha', 'n_unrelated']},
                {'title': 'Second', 'nodeIds': ['n_alpha']} ]})
        self.write('model/artifacts/a_shared.json', {'schemaVersion': '0.0.1', 'id': 'a_shared', 'revision': 1,
            'path': 'source.py', 'bindings': [self.binding('n_alpha'), self.binding('n_unrelated', 'verifies')]})
        (self.app / 'source.py').write_text('# unrelated application source\n')

    def binding(self, nid, relation='implements'):
        return {'nodeId': nid, 'relation': relation, 'status': 'confirmed', 'reason': 'Synthetic binding'}

    def edge(self, identifier, source, target, **values):
        self.write(f'model/edges/{identifier}.json', {'schemaVersion': '0.0.1', 'id': identifier,
            'revision': 1, 'from': source, 'to': target, 'type': 'depends_on', 'status': 'confirmed',
            'origin': 'human', 'reason': 'Synthetic reference', **values})

    def op(self, identifier, action, **values):
        return {'opId': 'op_' + identifier, 'action': action, 'basis': 'user_explicit', 'reason': 'Fixture decision', **values}

    def proposal_with(self, operations, structure):
        self.sequence += 1
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
            'proposalId': f'prop_restructure_{self.sequence}', 'status': 'ready',
            'summary': 'Explicit responsibility reassignment', 'questions': [],
            'operations': operations, 'restructuring': structure}

    @staticmethod
    def after(reference, **changes):
        return {**{k: v for k, v in reference.items() if k not in ('revision', 'hash')}, **changes}

    @staticmethod
    def decision(old, new, kind='keep'):
        return {'decision': kind, 'before': old, 'after': new, 'reason': 'Reviewed fixture reference'}

    @staticmethod
    def responsibility(old, new):
        return {'before': [{'nodeId': n, 'path': p} for n, p in old],
                'after': [{'nodeId': n, 'path': p} for n, p in new], 'reason': 'Reviewed fixture ownership'}

    def split(self):
        context = get_restructuring_context(self.project, ['n_alpha'])
        decisions = []
        moved = {('edge', 'e_consumer', '/to'), ('view', 'v_shared', '/sections/1/nodeIds/0'),
                 ('artifact', 'a_shared', '/bindings/0/nodeId')}
        for ref in context['references']:
            move = (ref['entity'], ref['targetId'], ref['path']) in moved
            decisions.append(self.decision([ref], [self.after(ref, nodeId='tmp:notification') if move else self.after(ref)],
                                           'move' if move else 'keep'))
        edges = deepcopy(context['edges'])
        for edge in edges:
            if edge['edgeId'] == 'e_consumer':
                edge.update(to='tmp:notification', watchPaths=['/content/notification'])
        structure = {'schemaVersion': '0.0.1', 'kind': 'split', 'retainedNodeId': 'n_alpha',
            'sources': context['sources'], 'targetNodeIds': ['n_alpha', 'tmp:notification'],
            'responsibilities': [
                self.responsibility([('n_alpha', '/content/task')], [('n_alpha', '/content/task')]),
                self.responsibility([('n_alpha', '/content/notify')], [('tmp:notification', '/content/notification')])],
            'references': decisions, 'edges': edges}
        return self.proposal_with([
            self.op('retain', 'update_node', nodeId='n_alpha', expectedRevision=1,
                    changes=[{'op': 'remove', 'path': '/content/notify'}]),
            self.op('notification', 'create_node', tempId='tmp:notification', node={
                'layer': 'L1', 'type': 'design_rule', 'title': 'Notification',
                'content': {'notification': {'rule': 'Extracted notification'}}}),
            self.op('consumer', 'update_edge', edgeId='e_consumer', expectedRevision=1, changes=[
                {'op': 'replace', 'path': '/to', 'value': 'tmp:notification'},
                {'op': 'replace', 'path': '/watchPaths', 'value': ['/content/notification']}]),
            self.op('view', 'update_view', viewId='v_shared', expectedRevision=1, changes=[
                {'op': 'replace', 'path': '/sections/1/nodeIds/0', 'value': 'tmp:notification'}]),
            self.op('artifact', 'update_artifact', artifactId='a_shared', expectedRevision=1, changes=[
                {'op': 'replace', 'path': '/bindings/0/nodeId', 'value': 'tmp:notification'}]),
        ], structure)

    def merge(self):
        self.edge('e_beta', 'n_consumer', 'n_beta', watchPaths=['/content/notify'])
        view = self.read('model/views/v_shared.json'); view['sections'][0]['nodeIds'].append('n_beta')
        self.write('model/views/v_shared.json', view)
        artifact = self.read('model/artifacts/a_shared.json'); artifact['bindings'].append(self.binding('n_beta'))
        self.write('model/artifacts/a_shared.json', artifact)
        context = get_restructuring_context(self.project, ['n_alpha', 'n_beta'])
        refs = {(r['targetId'], r['path']): r for r in context['references']}
        pairs = [(('e_consumer', '/from'), ('e_beta', '/from')),
                 (('e_consumer', '/to'), ('e_beta', '/to')),
                 (('v_shared', '/sections/0/nodeIds/0'), ('v_shared', '/sections/0/nodeIds/2')),
                 (('a_shared', '/bindings/0/nodeId'), ('a_shared', '/bindings/2/nodeId'))]
        decisions, consumed = [], set()
        for first, second in pairs:
            decisions.append(self.decision([refs[first], refs[second]], [self.after(refs[first])], 'combine'))
            consumed.update((first, second))
        decisions.extend(self.decision([r], [self.after(r)]) for key, r in refs.items() if key not in consumed)
        structure = {'schemaVersion': '0.0.1', 'kind': 'merge', 'retainedNodeId': 'n_alpha',
            'sources': context['sources'], 'targetNodeIds': ['n_alpha'], 'references': decisions,
            'edges': [e for e in context['edges'] if e['edgeId'] != 'e_beta'], 'responsibilities': [
                self.responsibility([('n_alpha', '/content/task')], [('n_alpha', '/content/task')]),
                self.responsibility([('n_alpha', '/content/notify'), ('n_beta', '/content/notify')],
                                    [('n_alpha', '/content/notify')])]}
        return self.proposal_with([
            self.op('retain', 'update_node', nodeId='n_alpha', expectedRevision=1,
                    changes=[{'op': 'replace', 'path': '/content/notify', 'value': {'rule': 'Adopted notification'}}]),
            self.op('retire', 'delete_node', nodeId='n_beta', expectedRevision=1),
            self.op('edge', 'unlink_nodes', edgeId='e_beta', expectedRevision=1),
            self.op('view', 'update_view', viewId='v_shared', expectedRevision=1,
                    changes=[{'op': 'remove', 'path': '/sections/0/nodeIds/2'}]),
            self.op('artifact', 'update_artifact', artifactId='a_shared', expectedRevision=1,
                    changes=[{'op': 'remove', 'path': '/bindings/2'}]),
        ], structure)

    def compiled(self, proposal):
        return compile_proposal(proposal, self.project)[0]

    def assert_compile_rejected(self, proposal, text=None):
        before = self.snapshot()
        with self.assertRaises(CompileError) as caught:
            self.compiled(proposal)
        if text: self.assertIn(text, str(caught.exception))
        self.assertEqual(before, self.snapshot())


class RestructuringTests(RestructuringCase):
    def test_context_is_read_only_complete_and_includes_shared_nonparticipants(self):
        before = self.snapshot()
        context = get_restructuring_context(self.project, ['n_alpha'])
        self.assertEqual(len(context['references']), 9)
        self.assertIn('n_unrelated', {r['nodeId'] for r in context['references']})
        self.assertIn('rejected', {e['status'] for e in context['edges']})
        self.assertEqual(before, self.snapshot())
        context['sources'].clear()
        self.assertEqual(len(get_restructuring_context(self.project, ['n_alpha'])['sources']), 1)

    def test_split_moves_all_declared_connections_and_preserves_unrelated_data(self):
        proposal = self.split(); before = self.snapshot()
        change = self.compiled(proposal)
        self.assertEqual(before, self.snapshot())
        new_id = next(op['targetId'] for op in change['operations'] if op['action'] == 'create' and op['entity'] == 'node')
        self.assertNotIn('tmp:', str(change['restructuring']))
        prepared = prepare_apply(self.project, change)
        self.assertIn('destructive_change', prepared['approvalRequirement']['riskFlags'])
        self.assertTrue(prepared['approvalRequirement']['required'])
        self.apply(prepared)
        query = ModelQuery(self.project)
        self.assertEqual(query.nodes['n_alpha']['content'], {'task': {'rule': 'Retained task responsibility'}})
        self.assertEqual(query.edges['e_consumer']['to'], new_id)
        self.assertEqual(query.edges['e_consumer']['watchPaths'], ['/content/notification'])
        self.assertEqual(query.views['v_shared']['sections'][1]['nodeIds'], [new_id])
        self.assertEqual(query.artifacts['a_shared']['bindings'][0]['nodeId'], new_id)
        for path in ('model/nodes/n_unrelated.json', 'model/nodes/n_beta.json', 'model/edges/e_related.json'):
            self.assertEqual(self.snapshot()[path], before[path])
        self.assertEqual((self.app / 'source.py').read_text(), '# unrelated application source\n')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(HistoryQuery(self.project).trace(change['id'])['changeSet']['restructuring'], change['restructuring'])

    def test_merge_combines_duplicate_references_and_trashes_only_absorbed_node(self):
        proposal = self.merge(); before = self.snapshot()
        self.apply(prepare_apply(self.project, self.compiled(proposal)))
        query = ModelQuery(self.project)
        self.assertNotIn('n_beta', query.nodes)
        self.assertEqual(query.get_trash()[0]['node'], decode_json(before['model/nodes/n_beta.json']))
        self.assertNotIn('e_beta', query.edges)
        self.assertEqual(query.views['v_shared']['sections'][0]['nodeIds'], ['n_alpha', 'n_unrelated'])
        self.assertEqual(len(query.artifacts['a_shared']['bindings']), 2)
        self.assertEqual(query.nodes['n_alpha']['revision'], 2)

    def test_split_can_branch_an_existing_dependency_into_two_explicit_edges(self):
        proposal = self.split()
        proposal['operations'].append(self.op('task_link', 'link_nodes', **{
            'from': 'n_consumer', 'to': 'n_alpha', 'type': 'depends_on'}))
        for mapping in proposal['restructuring']['references']:
            old = mapping['before'][0]
            if old['targetId'] == 'e_consumer':
                mapping['decision'] = 'branch'
                mapping['after'].append(self.after(old, targetId='op:op_task_link'))
        proposal['restructuring']['edges'].append({'edgeId': 'op:op_task_link',
            'from': 'n_consumer', 'to': 'n_alpha', 'type': 'depends_on', 'status': 'confirmed', 'watchPaths': []})
        change = self.compiled(proposal); self.apply(prepare_apply(self.project, change))
        edges = ModelQuery(self.project).get_edges('n_consumer', 'outgoing')
        self.assertEqual(len(edges), 2)
        self.assertEqual({e['to'] for e in edges}, set(change['restructuring']['targetNodeIds']))
        self.assertNotIn('op:op_task_link', str(change['restructuring']))

    def test_new_view_references_are_explicit_additions_with_resolved_owner_id(self):
        proposal = self.split()
        proposal['operations'].append(self.op('new_view', 'create_view', tempId='tmp:new_view', view={
            'title': 'Extracted responsibility', 'sections': [{'title': 'Shared', 'nodeIds': ['tmp:notification', 'n_beta']}]}))
        proposal['restructuring']['references'].append(self.decision([], [
            {'entity': 'view', 'targetId': 'tmp:new_view', 'path': f'/sections/0/nodeIds/{i}', 'nodeId': nid}
            for i, nid in enumerate(('tmp:notification', 'n_beta'))], 'add'))
        change = self.compiled(proposal); self.apply(prepare_apply(self.project, change))
        query = ModelQuery(self.project)
        added_view = next(v for key, v in query.views.items() if key != 'v_shared')
        self.assertEqual(added_view['sections'][0]['nodeIds'][1], 'n_beta')
        self.assertEqual(len(query.views), 2)

    def test_merge_can_shift_shared_array_positions_without_losing_kept_bindings(self):
        proposal = self.merge()
        for op in proposal['operations']:
            if op['opId'] == 'op_view':
                op['changes'] = [{'op': 'remove', 'path': '/sections/0/nodeIds/0'},
                                 {'op': 'replace', 'path': '/sections/0/nodeIds/1', 'value': 'n_alpha'}]
            elif op['opId'] == 'op_artifact':
                op['changes'] = [{'op': 'remove', 'path': '/bindings/0'},
                                 {'op': 'replace', 'path': '/bindings/1/nodeId', 'value': 'n_alpha'}]
        for mapping in proposal['restructuring']['references']:
            for ref in mapping['after']:
                if ref['targetId'] == 'v_shared' and ref['path'].startswith('/sections/0/'):
                    ref['path'] = '/sections/0/nodeIds/' + ('1' if ref['nodeId'] == 'n_alpha' else '0')
                elif ref['targetId'] == 'a_shared':
                    ref['path'] = '/bindings/' + ('1' if ref['nodeId'] == 'n_alpha' else '0') + '/nodeId'
        self.apply(prepare_apply(self.project, self.compiled(proposal)))
        query = ModelQuery(self.project)
        self.assertEqual(query.views['v_shared']['sections'][0]['nodeIds'], ['n_unrelated', 'n_alpha'])
        self.assertEqual(query.artifacts['a_shared']['bindings'][0], self.binding('n_unrelated', 'verifies'))

    def test_an_inferred_rewire_moves_a_confirmed_binding_without_downgrading_it(self):
        # The moved binding is the one that was confirmed, not a new inferred claim: the split compiles as it did
        # before an inferred update_artifact stopped confirming bindings (the plan's references judge the move).
        from inspan.core.proposal_compiler import unconfirm_inferred
        proposal = self.split()
        rewire = next(op for op in proposal['operations'] if op['opId'] == 'op_artifact')
        rewire['basis'] = 'inferred'
        change, meta = compile_proposal(proposal, self.project)
        self.assertFalse([line for line in meta['warnings'] if 'inferred_binding_downgraded' in line])
        new_id = meta['temporaryIds']['tmp:notification']
        [patch_] = next(op['patch'] for op in change['operations'] if op['entity'] == 'artifact')
        self.assertEqual(patch_, {'op': 'replace', 'path': '/bindings/0/nodeId', 'value': new_id})
        self.apply(prepare_apply(self.project, change))
        self.assertEqual(ModelQuery(self.project).artifacts['a_shared']['bindings'][0],
                         {**self.binding('n_alpha'), 'nodeId': new_id})
        # Only a move is exempt: a copy (the source keeps its binding), another relation, a Node outside the plan
        # and the same update without a plan are still new claims, and stay suggested.
        before = {'bindings': [self.binding('n_alpha'), self.binding('n_unrelated', 'verifies')]}
        plan = ({'n_alpha'}, {'n_alpha', 'n_new'})
        for label, bindings, moved, downgraded in (
            ('move', [self.binding('n_new'), before['bindings'][1]], plan, []),
            ('no plan', [self.binding('n_new'), before['bindings'][1]], None, [0]),
            ('copy', [*before['bindings'], self.binding('n_new')], plan, [2]),
            ('another relation', [self.binding('n_new', 'verifies'), before['bindings'][1]], plan, [0]),
            ('outside the plan', [self.binding('n_beta'), before['bindings'][1]], plan, [0]),
        ):
            with self.subTest(label):
                after = {'bindings': deepcopy(bindings)}
                patches = unconfirm_inferred(before, after, moved)
                self.assertEqual([item['path'] for item in patches], [f'/bindings/{i}/status' for i in downgraded])
                self.assertEqual([b['status'] for b in after['bindings']],
                                 ['suggested' if i in downgraded else 'confirmed' for i in range(len(bindings))])

    def test_shared_artifact_relation_status_and_file_cannot_change_undeclared(self):
        for path, value in (('/bindings/1/relation', 'implements'), ('/bindings/1/status', 'suggested'),
                            ('/path', 'another.py')):
            with self.subTest(path=path):
                proposal = self.split()
                next(op for op in proposal['operations'] if op['opId'] == 'op_artifact')['changes'].append(
                    {'op': 'replace', 'path': path, 'value': value})
                self.assert_compile_rejected(proposal, 'REFERENCE_COVERAGE')

    def test_unassigned_content_cannot_silently_disappear_or_appear(self):
        node = self.read('model/nodes/n_alpha.json')
        node['content']['exceptions'] = []
        self.write('model/nodes/n_alpha.json', node)
        proposal = self.split()
        # Even an empty responsibility needs a decision; graph validity cannot catch this loss.
        proposal['operations'][0]['changes'].append({'op': 'remove', 'path': '/content/exceptions'})
        self.assert_compile_rejected(proposal, 'RESPONSIBILITY_COVERAGE')
        del node['content']['exceptions']; self.write('model/nodes/n_alpha.json', node)
        proposal = self.split()
        proposal['operations'][1]['node']['content']['new_unexplained_rule'] = 'Undeclared responsibility'
        self.assert_compile_rejected(proposal, 'RESPONSIBILITY_COVERAGE')

    def test_invalid_reference_cardinality_and_operation_alias_are_rejected(self):
        for mode in ('branch', 'keep_move', 'unknown_op'):
            with self.subTest(mode=mode):
                proposal = self.split()
                mapping = next(m for m in proposal['restructuring']['references'] if m['decision'] == 'move')
                if mode == 'branch': mapping['decision'] = 'branch'
                elif mode == 'keep_move': mapping['decision'] = 'keep'
                else: mapping['after'][0]['targetId'] = 'op:op_missing'
                self.assert_compile_rejected(proposal)

    def test_merge_removes_internal_relation_without_preserving_obsolete_live_influence(self):
        self.edge('e_internal', 'n_beta', 'n_alpha', type='constrained_by')
        proposal = self.merge()
        proposal['operations'].append(self.op('internal', 'unlink_nodes', edgeId='e_internal', expectedRevision=1))
        structure = proposal['restructuring']
        structure['edges'] = [e for e in structure['edges'] if e['edgeId'] != 'e_internal']
        for mapping in structure['references']:
            if mapping['before'][0]['targetId'] == 'e_internal':
                mapping.update(decision='remove', after=[])
        self.apply(prepare_apply(self.project, self.compiled(proposal)))
        self.assertNotIn('e_internal', ModelQuery(self.project).edges)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_merge_cannot_repoint_an_internal_relation_into_a_self_edge(self):
        self.edge('e_internal', 'n_beta', 'n_alpha', type='constrained_by')
        proposal = self.merge()
        proposal['operations'].append(self.op('internal', 'update_edge', edgeId='e_internal', expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/from', 'value': 'n_alpha'}]))
        self.assert_compile_rejected(proposal, 'self relationship')

    def test_restructuring_still_rejects_duplicate_edges_and_cycles(self):
        for source, target, message in (('n_consumer', 'tmp:notification', 'duplicate logical edge'),
                                        ('tmp:notification', 'n_consumer', 'cycle')):
            with self.subTest(message=message):
                proposal = self.split()
                proposal['operations'].append(self.op('invalid', 'link_nodes', **{
                    'from': source, 'to': target, 'type': 'depends_on'}))
                self.assert_compile_rejected(proposal, message)

    def test_missing_decision_is_rejected_even_when_old_source_still_exists(self):
        proposal = self.split()
        proposal['restructuring']['references'] = [m for m in proposal['restructuring']['references']
            if not any(r['targetId'] == 'e_related' for r in m['before'])]
        self.assert_compile_rejected(proposal, 'REFERENCE_COVERAGE')

    def test_structurally_valid_but_unperformed_move_is_rejected(self):
        proposal = self.split()
        proposal['operations'] = [op for op in proposal['operations'] if op['opId'] != 'op_view']
        self.assert_compile_rejected(proposal, 'REFERENCE_COVERAGE')

    def test_shared_unrelated_binding_cannot_silently_disappear(self):
        proposal = self.split()
        next(op for op in proposal['operations'] if op['opId'] == 'op_artifact')['changes'].append(
            {'op': 'remove', 'path': '/bindings/1'})
        self.assert_compile_rejected(proposal, 'REFERENCE_COVERAGE')

    def test_duplicate_or_fabricated_reference_decisions_are_rejected(self):
        for mutation in ('duplicate', 'fake_hash', 'fake_slot'):
            with self.subTest(mutation=mutation):
                proposal = self.split(); refs = proposal['restructuring']['references']
                if mutation == 'duplicate': refs.append(deepcopy(refs[0]))
                elif mutation == 'fake_hash': refs[0]['before'][0]['hash'] = '0' * 64
                else: refs[0]['before'][0]['path'] = '/missing'
                self.assert_compile_rejected(proposal, 'REFERENCE_COVERAGE')

    def test_new_reference_after_context_requires_replanning(self):
        proposal = self.split()
        self.edge('e_late', 'n_beta', 'n_alpha')
        self.assert_compile_rejected(proposal, 'REFERENCE_COVERAGE')

    def test_same_revision_edit_of_source_or_reference_owner_is_stale(self):
        for path in ('model/nodes/n_alpha.json', 'model/views/v_shared.json'):
            with self.subTest(path=path):
                proposal = self.split(); original = self.read(path)
                value = deepcopy(original); value['title'] = 'External edit'
                self.write(path, value)
                self.assert_compile_rejected(proposal)
                self.write(path, original)

    def test_responsibility_coverage_paths_and_anchors_are_required(self):
        for mode in ('missing_target', 'missing_source', 'bad_path', 'overlap'):
            with self.subTest(mode=mode):
                proposal = self.split(); maps = proposal['restructuring']['responsibilities']
                if mode == 'missing_target': maps.pop()
                elif mode == 'missing_source': maps[0]['before'][0]['nodeId'] = 'n_beta'
                elif mode == 'bad_path': maps[1]['after'][0]['path'] = '/content/does_not_exist'
                else: maps[0]['before'][0]['path'] = '/content'
                self.assert_compile_rejected(proposal)

    def test_edge_metadata_and_watch_paths_must_match_declared_final_state(self):
        for field, value in (('type', 'verifies'), ('status', 'suggested'), ('watchPaths', [])):
            with self.subTest(field=field):
                proposal = self.split()
                proposal['restructuring']['edges'][0][field] = value
                self.assert_compile_rejected(proposal, 'REFERENCE_RESULT_MISMATCH')

    def test_agreed_but_absent_watch_path_is_rejected(self):
        proposal = self.split()
        next(op for op in proposal['operations'] if op['opId'] == 'op_consumer')['changes'][1]['value'] = ['/content/notify']
        proposal['restructuring']['edges'][0]['watchPaths'] = ['/content/notify']
        self.assert_compile_rejected(proposal, 'absent content/watch path')

    def test_apply_rechecks_assignments_without_trusting_compiler(self):
        change = self.compiled(self.split())
        change['restructuring']['references'].pop()
        self.expect_error('REFERENCE_COVERAGE', prepare_apply, self.project, change)

    def test_denied_approval_stale_prepared_request_and_tampering_do_not_write(self):
        prepared = prepare_apply(self.project, self.compiled(self.split()))
        before = self.snapshot()
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        tampered = deepcopy(prepared); tampered['changeSet']['restructuring']['references'].pop()
        with self.assertRaises(ApplyError): self.apply(tampered)
        self.assertEqual(before, self.snapshot())
        self.edge('e_new', 'n_beta', 'n_alpha')
        with self.assertRaises(ApplyError): self.apply(prepared)

    def test_shared_strict_policy_is_not_lost_and_autonomous_still_checks_structure(self):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'autonomous', 'requiresExplicitApprovalFor': [], 'layerModes': {'L3': 'strict'}}
        self.write('config.json', config)
        prepared = prepare_apply(self.project, self.compiled(self.split()))
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.assertIn('n_unrelated', prepared['approvalRequirement']['nodeIds'])
        config['approval']['layerModes'] = {}; self.write('config.json', config)
        prepared = prepare_apply(self.project, self.compiled(self.split()))
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.assertEqual(apply_changeset(self.project, prepared)['status'], 'applied')

    def test_unreviewed_suggestions_are_still_not_executable(self):
        proposal = self.split()
        proposal['structuralSuggestions'] = [{'kind': 'split', 'nodeIds': ['n_alpha'],
            'reason': 'Unresolved responsibility', 'requiresReview': True}]
        self.assert_compile_rejected(proposal, 'separate complete restructuring Proposal')

    def test_invalid_shape_and_retained_identity_are_rejected(self):
        for mode in ('unknown', 'retained', 'new_target'):
            with self.subTest(mode=mode):
                proposal = self.split()
                if mode == 'unknown': proposal['restructuring']['unknown'] = True
                elif mode == 'retained': proposal['restructuring']['retainedNodeId'] = 'n_beta'
                else: proposal['restructuring']['targetNodeIds'][1] = 'n_beta'
                self.assert_compile_rejected(proposal)

    def test_completed_merge_can_be_wholly_rolled_back(self):
        change = self.compiled(self.merge()); self.apply(prepare_apply(self.project, change))
        inverse = prepare_rollback(self.project, change['id'], 'Undo whole merge')
        self.assertNotIn('restructuring', inverse['changeSet'])
        self.apply(inverse)
        query = ModelQuery(self.project)
        self.assertEqual(query.nodes['n_beta']['lifecycle'], 'draft')
        self.assertEqual(query.nodes['n_beta']['revision'], 2)
        self.assertEqual(query.edges['e_beta']['to'], 'n_beta')
        self.assertEqual(query.get_trash(), [])

    def test_completed_split_and_its_compensation_can_be_rolled_back(self):
        original = ModelQuery(self.project)
        change = self.compiled(self.split()); self.apply(prepare_apply(self.project, change))
        target = next(n for n in change['restructuring']['targetNodeIds'] if n != 'n_alpha')
        inverse = prepare_rollback(self.project, change['id'], 'Undo whole split'); self.apply(inverse)
        query = ModelQuery(self.project)
        self.assertNotIn(target, query.nodes)
        self.assertEqual(query.nodes['n_alpha']['content'], original.nodes['n_alpha']['content'])
        self.assertEqual(query.edges['e_consumer']['to'], 'n_alpha')
        self.assertEqual(query.views['v_shared']['sections'], original.views['v_shared']['sections'])
        self.assertEqual(query.artifacts['a_shared']['bindings'], original.artifacts['a_shared']['bindings'])
        redo = prepare_rollback(self.project, inverse['changeSet']['id'], 'Redo checked split'); self.apply(redo)
        query = ModelQuery(self.project)
        self.assertEqual(query.edges['e_consumer']['to'], target)
        self.assertEqual(query.nodes[target]['lifecycle'], 'draft')

    def test_selected_restore_does_not_undo_survivor_or_recreate_old_connections(self):
        self.apply(prepare_apply(self.project, self.compiled(self.merge())))
        query = ModelQuery(self.project); survivor = deepcopy(query.nodes['n_alpha'])
        self.apply(prepare_node_restore(self.project, query.get_trash()[0]['id']))
        query = ModelQuery(self.project)
        self.assertEqual(query.nodes['n_alpha'], survivor)
        self.assertEqual(query.get_node_references('n_beta')['references'], [])

    def test_split_rollback_rejects_later_consumers_of_new_responsibility(self):
        change = self.compiled(self.split()); self.apply(prepare_apply(self.project, change))
        target = next(n for n in change['restructuring']['targetNodeIds'] if n != 'n_alpha')
        self.edge('e_later', 'n_beta', target)
        with self.assertRaises(ApplyError): prepare_rollback(self.project, change['id'], 'Do not orphan later consumers')

    def test_erasure_removes_restructuring_prose_but_keeps_current_adopted_content(self):
        proposal = self.merge()
        secret = 'ERASE_THIS_OLD_BOUNDARY_EXPLANATION_72f934'
        proposal['restructuring']['responsibilities'][1]['reason'] = secret
        proposal['restructuring']['references'][0]['reason'] = secret
        change = self.compiled(proposal); self.apply(prepare_apply(self.project, change))
        survivor = self.read('model/nodes/n_alpha.json')
        self.apply(prepare_erasure(self.project, 'n_beta'))
        self.assertEqual(self.read('model/nodes/n_alpha.json'), survivor)
        structure = HistoryQuery(self.project).trace(change['id'])['changeSet']['restructuring']
        self.assertTrue(structure['erased']); self.assertNotIn('responsibilities', structure)
        for path in self.project.rglob('*.json'):
            raw = path.read_bytes(); self.assertNotIn(secret.encode(), raw)
            if 'transactions' in path.parts:
                for item in decode_json(raw)['files']:
                    for side in ('before', 'after'):
                        if item[side]: self.assertNotIn(secret.encode(), base64.b64decode(item[side]))
        self.expect_error('PERMANENTLY_ERASED', prepare_rollback, self.project, change['id'], 'Cannot restore erased source')

    def test_erasure_of_unchanged_context_node_redacts_metadata_and_survives_second_erasure(self):
        proposal = self.merge(); change = self.compiled(proposal)
        self.apply(prepare_apply(self.project, change))
        self.assertNotIn('n_unrelated', {o['targetId'] for o in change['operations']})
        cleanup = self.proposal_with([
            self.op('unlink_unrelated', 'unlink_nodes', edgeId='e_related', expectedRevision=1),
            self.op('remove_view_ref', 'update_view', viewId='v_shared', expectedRevision=2,
                    changes=[{'op': 'remove', 'path': '/sections/0/nodeIds/1'}]),
            self.op('remove_binding', 'update_artifact', artifactId='a_shared', expectedRevision=2,
                    changes=[{'op': 'remove', 'path': '/bindings/1'}]),
            self.op('trash_unrelated', 'delete_node', nodeId='n_unrelated', expectedRevision=1),
        ], None)
        cleanup.pop('restructuring')
        self.apply(prepare_apply(self.project, self.compiled(cleanup)))
        self.apply(prepare_erasure(self.project, 'n_unrelated'))
        structure = HistoryQuery(self.project).trace(change['id'])['changeSet']['restructuring']
        self.assertTrue(structure['erased'])
        self.apply(prepare_erasure(self.project, 'n_beta'))
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertTrue(HistoryQuery(self.project).trace(change['id'])['changeSet']['restructuring']['erased'])

    def test_unchanged_survivor_is_still_discoverable_in_history(self):
        proposal = self.merge()
        proposal['operations'] = [op for op in proposal['operations'] if op['opId'] != 'op_retain']
        change = self.compiled(proposal); self.apply(prepare_apply(self.project, change))
        result = HistoryQuery(self.project).list_changes(node_id='n_alpha')
        self.assertIn('restructuring_context', str(result))
        self.assertIn(change['id'], str(result))

    def test_real_process_death_recovers_and_foreign_edits_are_not_overwritten(self):
        change = self.compiled(self.merge()); prepared = prepare_apply(self.project, change)
        before = self.snapshot()
        prepared_file = self.app / 'prepared.json'; prepared_file.write_bytes(encode_json(prepared))
        approval_file = self.app / 'approval.json'; approval_file.write_bytes(encode_json(self.approve(prepared)))
        code = f'''
import os, sys
from pathlib import Path
sys.path.insert(0, {str(ROOT / 'src')!r})
from inspan.core import apply_engine as engine
from inspan.core.model_store import decode_json
original = engine.write_file
count = 0
def stop(*args):
    global count
    original(*args)
    count += 1
    if count == 3: os._exit(73)
engine.write_file = stop
engine.apply_changeset({str(self.project)!r}, decode_json(Path({str(prepared_file)!r}).read_bytes()),
    decode_json(Path({str(approval_file)!r}).read_bytes()))
'''
        process = subprocess.run([sys.executable, '-c', code], capture_output=True, timeout=30)
        self.assertEqual(process.returncode, 73, process.stderr.decode())
        tx = pending_transactions(self.project)[0]
        path = self.project / 'model/nodes/n_alpha.json'; interrupted = path.read_bytes()
        changed = decode_json(interrupted); changed['title'] = 'Foreign edit'
        path.write_bytes(encode_json(changed))
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'conflicted')
        self.assertEqual(decode_json(path.read_bytes())['title'], 'Foreign edit')
        path.write_bytes(interrupted)
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')
        self.assertEqual(self.snapshot(), before)

    def test_failure_at_each_file_boundary_recovers_model_references_and_explanation(self):
        proposal = self.merge(); baseline = self.snapshot()
        # Every model operation plus the committed ChangeSet and validation report.
        file_count = len(self.compiled(proposal)['operations']) + 2
        for boundary in range(1, file_count + 1):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as folder:
                root = Path(folder) / '.inspan'; shutil.copytree(self.project, root)
                change = compile_proposal(proposal, root)[0]
                prepared = prepare_apply(root, change)
                original = engine.write_file; calls = []
                def crash(*args):
                    original(*args); calls.append(args[1])
                    if len(calls) == boundary: raise SimulatedCrash()
                with patch.object(engine, 'write_file', side_effect=crash):
                    with self.assertRaises(SimulatedCrash):
                        apply_changeset(root, prepared, self.approve(prepared))
                with self.assertRaises(RecoveryRequiredError): ModelQuery(root)
                tx = pending_transactions(root)[0]
                self.assertEqual(recover_transaction(root, tx)['status'], 'rolled_back')
                self.assertEqual(engine.read_snapshot(root), baseline)
                self.assertEqual(validate_project(root, quiet=True)[0], [])
