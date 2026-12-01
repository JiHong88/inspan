"""Per-operation sourceRefs: schema bounds, carried onto ChangeSet operations, and read by bulk where."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import unittest

from test_apply_engine import ProjectCase
import test_bulk_where_decide as where_case
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.query import ModelQuery
from inspan.core.model_store import encode_json
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.rollback import prepare_rollback
from inspan.core.validate_proposal import validate_proposal



def operation(action, **values):
    return {'opId': 'op_' + action, 'action': action, 'basis': 'user_explicit', 'reason': 'Synthetic fixture', **values}


def proposal(*operations, proposal_id='prop_op_refs'):
    return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready',
            'summary': 'Operation sourceRefs fixture', 'questions': [], 'operations': list(operations)}


def create(name, refs=None):
    op = operation('create_node', opId='op_create_' + name, tempId='tmp:' + name,
                   node={'layer': 'L6', 'type': 'feature_specification', 'title': name, 'content': {'description': name}})
    if refs is not None:
        op['sourceRefs'] = refs
    return op


def without_refs(value):
    value = deepcopy(value)
    for op in value['operations']:
        op.pop('sourceRefs', None)
    return value


class OperationSourceRefsSchemaTests(ProjectCase):
    def errors(self, op):
        return validate_proposal(proposal(op), self.project)

    def test_node_and_edge_operations_accept_bounded_source_refs(self):
        refs = ['sec_0123456789abcdef', 'sec_0123456789abcdef 접근 권한', 'docs/a.md#access']
        accepted = [
            create('fresh', refs),
            operation('update_node', nodeId='n_feat_012', expectedRevision=1, sourceRefs=refs,
                      changes=[{'op': 'replace', 'path': '/content/description', 'value': 'Revised'}]),
            operation('transition_node', nodeId='n_feat_012', expectedRevision=1, fromLifecycle='draft',
                      toLifecycle='review', sourceRefs=refs),
            operation('delete_node', nodeId='n_feat_012', expectedRevision=1, sourceRefs=refs),
            operation('restore_node', trashId='t_abc', expectedRevision=1, sourceRefs=refs),
            operation('link_nodes', **{'from': 'n_feat_012', 'to': 'n_ux_005', 'type': 'related_to'}, sourceRefs=refs),
            operation('unlink_nodes', edgeId='e_004', expectedRevision=1, sourceRefs=refs),
            operation('update_edge', edgeId='e_004', expectedRevision=1, sourceRefs=refs,
                      changes=[{'op': 'replace', 'path': '/reason', 'value': 'Revised'}]),
            create('bounded', ['x' * 500] + [f'sec_{i:016x}' for i in range(49)]),
        ]
        for op in accepted:
            with self.subTest(action=op['action']):
                self.assertFalse([e for e in self.errors(op) if 'sourceRefs' in e])

    def test_malformed_or_misplaced_source_refs_are_rejected(self):
        rejected = {
            'empty item': create('x1', ['']),
            'duplicate': create('x2', ['sec_a', 'sec_a']),
            'too many': create('x3', [f'sec_{i}' for i in range(51)]),
            'too long': create('x4', ['x' * 501]),
            'not a string': create('x5', [7]),
            'not an array': create('x6', 'sec_a'),
            'view operation': operation('delete_view', viewId='v_overview', expectedRevision=1, sourceRefs=['sec_a']),
        }
        for label, op in rejected.items():
            with self.subTest(label):
                errors = self.errors(op)
                self.assertTrue(errors and any('sourceRefs' in e or "'sourceRefs'" in e for e in errors), errors)


class OperationSourceRefsCompileTests(ProjectCase):
    def test_changeset_carries_operation_source_refs_and_omits_absent_ones(self):
        node = self.read('model/nodes/n_feat_012.json')
        ops = [create('cited', ['sec_aaaaaaaaaaaaaaaa']), create('plain'),
               operation('update_node', nodeId='n_feat_012', expectedRevision=node['revision'],
                         sourceRefs=['sec_bbbbbbbbbbbbbbbb label'],
                         changes=[{'op': 'replace', 'path': '/content/description', 'value': 'Revised'}]),
               operation('link_nodes', **{'from': 'tmp:cited', 'to': 'tmp:plain', 'type': 'related_to'},
                         sourceRefs=['sec_aaaaaaaaaaaaaaaa'])]
        change, meta = compile_proposal(proposal(*ops), self.project)
        by_op = {op['id']: op for op in change['operations']}
        self.assertEqual(by_op['op_create_cited']['sourceRefs'], ['sec_aaaaaaaaaaaaaaaa'])
        self.assertNotIn('sourceRefs', by_op['op_create_plain'])
        self.assertEqual(by_op['op_update_node']['sourceRefs'], ['sec_bbbbbbbbbbbbbbbb label'])
        self.assertEqual((by_op['op_link_nodes']['entity'], by_op['op_link_nodes']['sourceRefs']),
                         ('edge', ['sec_aaaaaaaaaaaaaaaa']))
        # Without operation sourceRefs the ChangeSet is exactly the one compiled before this field existed (but for
        # proposalHash, the hash of a Proposal that differs by those refs).
        plain, _ = compile_proposal(without_refs(proposal(*ops)), self.project)
        self.assertNotEqual(change['proposalHash'], plain['proposalHash'])
        self.assertEqual(encode_json(without_refs(change) | {'createdAt': '', 'proposalHash': ''}),
                         encode_json(plain | {'createdAt': '', 'proposalHash': ''}))
        self.assertFalse(any('sourceRefs' in op for op in plain['operations']))

        # The extra key survives prepare, approval, apply, history and rollback.
        prepared = prepare_apply(self.project, change)
        result = apply_changeset(self.project, prepared, self.approve(prepared))
        self.assertEqual(result['status'], 'applied')
        stored = self.read(f'changes/{change["id"]}.json')
        self.assertEqual({op['id']: op.get('sourceRefs') for op in stored['operations']},
                         {op['id']: op.get('sourceRefs') for op in change['operations']})
        rollback = prepare_rollback(self.project, change['id'], 'undo fixture')
        self.assertEqual(apply_changeset(self.project, rollback, self.approve(rollback))['status'], 'applied')

    def test_delete_node_carries_source_refs_on_both_operations(self):
        # n_arc_008 is referenced only by e_003 and the overview View; drop both so it can be deleted.
        for path in ('model/edges/e_003.json', 'model/views/v_case_overview.json'):
            (self.project / path).unlink()
        node = self.read('model/nodes/n_arc_008.json')
        delete = operation('delete_node', nodeId='n_arc_008', expectedRevision=node['revision'], sourceRefs=['sec_d'])
        change, _ = compile_proposal(proposal(delete, proposal_id='prop_op_refs_delete'), self.project)
        self.assertEqual([(op['entity'], op['action'], op['sourceRefs']) for op in change['operations']],
                         [('node', 'delete', ['sec_d']), ('trash', 'create', ['sec_d'])])


    def test_transition_unlink_update_edge_and_restore_carry_source_refs(self):
        refs = ['sec_eeeeeeeeeeeeeeee']
        single = {
            ('node', 'transition'): operation('transition_node', nodeId='n_feat_012', expectedRevision=1,
                                              fromLifecycle='approved', toLifecycle='review', sourceRefs=refs),
            ('edge', 'delete'): operation('unlink_nodes', edgeId='e_004', expectedRevision=1, sourceRefs=refs),
            ('edge', 'update'): operation('update_edge', edgeId='e_004', expectedRevision=1, sourceRefs=refs,
                                          changes=[{'op': 'replace', 'path': '/reason', 'value': 'Revised'}]),
        }
        for (entity, action), op in single.items():
            with self.subTest(action=op['action']):
                change, _ = compile_proposal(proposal(op, proposal_id='prop_op_refs_' + op['action']), self.project)
                found = [o for o in change['operations'] if (o['entity'], o['action']) == (entity, action)]
                self.assertEqual([o.get('sourceRefs') for o in found], [refs])

        # Restore needs a trash entry: delete n_arc_008 first (see the delete test for why e_003 and the View go).
        for path in ('model/edges/e_003.json', 'model/views/v_case_overview.json'):
            (self.project / path).unlink()
        node = self.read('model/nodes/n_arc_008.json')
        delete = operation('delete_node', nodeId='n_arc_008', expectedRevision=node['revision'])
        prepared = prepare_apply(self.project, compile_proposal(proposal(delete, proposal_id='prop_op_refs_del'),
                                                                self.project)[0])
        self.assertEqual(apply_changeset(self.project, prepared, self.approve(prepared))['status'], 'applied')
        [entry] = ModelQuery(self.project).get_trash()
        restore = operation('restore_node', trashId=entry['id'], expectedRevision=entry['revision'], sourceRefs=refs)
        change, _ = compile_proposal(proposal(restore, proposal_id='prop_op_refs_restore'), self.project)
        self.assertEqual([(op['entity'], op['action'], op.get('sourceRefs')) for op in change['operations']],
                         [('node', 'restore', refs), ('trash', 'delete', refs)])


class WhereSourceRefTests(unittest.TestCase):
    """bulk where lists Nodes and Edges an operation cites first; old ChangeSets fall back to text ranking."""
    # Borrow the fixture as plain functions; binding the TestCase class here would rerun its tests.
    setUp = where_case.BulkWhereDecideTests.setUp
    save = where_case.BulkWhereDecideTests.save
    json_of = where_case.BulkWhereDecideTests.json_of
    reflect_access_batch = where_case.BulkWhereDecideTests.reflect_access_batch

    def reflect_with_refs(self):
        p = self.paths
        access, admin = self.access['id'], self.admin['id']
        self.json_of('bulk', 'batch', p['l1'], '--index', p['index'], '--group', access, '--id', 'b_access',
                     '--brief-out', p['brief'], '--out', p['l2'])
        ops = [{'opId': f'op_{n}', 'action': 'create_node', 'tempId': f'tmp:{n}', 'basis': 'source_explicit',
                'reason': 'batch', 'sourceRefs': refs,
                'node': {'layer': 'L0', 'type': 'goal', 'title': title, 'content': {'description': title}}}
               for n, title, refs in (('goal_a', '기록 정리', [admin]),
                                      ('goal_b', '관리자 권한 삭제', [f'{access} 접근 권한', admin + 'x']))]
        ops.append({'opId': 'op_link', 'action': 'link_nodes', 'from': 'tmp:goal_a', 'to': 'tmp:goal_b',
                    'type': 'related_to', 'basis': 'source_explicit', 'reason': 'batch', 'sourceRefs': [admin]})
        self.save('proposal', {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_where_refs',
                               'status': 'ready', 'summary': 'Access', 'questions': [], 'operations': ops})
        self.json_of('bulk', 'link', p['l2'], 'b_access', '--proposal-file', p['proposal'], '--out', p['l3'])
        plan, prepared, approval = self.root / 'plan.json', self.root / 'prepared.json', self.root / 'approval.json'
        self.json_of('--project', self.app, 'compile', p['proposal'], '--out', plan)
        request = self.json_of('--project', self.app, 'prepare', plan, '--out', prepared)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:00:00Z'}))
        self.json_of('--project', self.app, 'apply', prepared, '--approval', approval)
        return {n['title']: n['id'] for n in self.json_of('--project', self.app, 'list')}

    def where(self, ref):
        return self.json_of('bulk', 'where', ref, '--index', self.paths['index'], '--ledger', self.paths['l3'])

    def test_cited_nodes_come_first_and_cited_edges_are_listed(self):
        nodes = self.reflect_with_refs()
        a, b = nodes['기록 정리'], nodes['관리자 권한 삭제']
        found = self.where(self.access['id'])
        access, admin = found['sections']
        # The ID followed by whitespace and a label cites the section.
        self.assertEqual([(c['id'], c['match']) for c in access['candidates']], [(b, 'sourceRef'), (a, 'text')])
        self.assertEqual(access['edges'], [])
        # An exact citation outranks a higher text score; an ID followed by other characters does not cite.
        self.assertEqual([(c['id'], c['match']) for c in admin['candidates']], [(a, 'sourceRef'), (b, 'text')])
        self.assertEqual(admin['candidates'][0]['score'], 0)
        self.assertGreater(admin['candidates'][1]['score'], 0)
        self.assertEqual(len(admin['edges']), 1)
        self.assertEqual({k: admin['edges'][0][k] for k in ('from', 'to', 'type')},
                         {'from': a, 'to': b, 'type': 'related_to'})
        self.assertEqual(set(admin['edges'][0]), {'id', 'from', 'to', 'type', 'changeSetIds'})
        self.assertEqual(admin['missingEdgeIds'], [])
        self.assertIn('match: sourceRef', ' '.join(found['notes']))

    def test_changeset_without_operation_source_refs_ranks_by_text_only(self):
        nodes = self.reflect_access_batch()
        admin = self.where(self.admin['id'])['sections'][0]
        self.assertEqual([(c['id'], c['match']) for c in admin['candidates']],
                         [(nodes['관리자 권한 삭제'], 'text'), (nodes['기록 정리'], 'text')])
        self.assertEqual((admin['edges'], admin['missingEdgeIds']), ([], []))


    def apply_proposal(self, ops, proposal_id, *, link=None):
        """Compile, prepare, approve and apply a Proposal; `link` = (ledger in, batch ID, ledger out) links it first."""
        path = self.root / f'{proposal_id}.json'
        path.write_bytes(encode_json({'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id,
                                      'status': 'ready', 'summary': 'Where', 'questions': [], 'operations': ops}))
        if link:
            self.json_of('bulk', 'link', link[0], link[1], '--proposal-file', path, '--out', link[2])
        plan, prepared, approval = (self.root / f'{proposal_id}-{name}.json' for name in ('plan', 'prepared', 'approval'))
        self.json_of('--project', self.app, 'compile', path, '--out', plan)
        request = self.json_of('--project', self.app, 'prepare', plan, '--out', prepared)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:00:00Z'}))
        self.json_of('--project', self.app, 'apply', prepared, '--approval', approval)

    def batch(self, ledger_in, ledger_out, batch_id, *args):
        self.json_of('bulk', 'batch', ledger_in, '--index', self.paths['index'], *args, '--id', batch_id,
                     '--brief-out', self.root / f'{batch_id}.txt', '--out', ledger_out)

    def goal(self, name, refs=None):
        op = {'opId': f'op_{name}', 'action': 'create_node', 'tempId': f'tmp:{name}', 'basis': 'source_explicit',
              'reason': 'batch', 'node': {'layer': 'L0', 'type': 'goal', 'title': name, 'content': {'description': name}}}
        return op | ({'sourceRefs': refs} if refs else {})

    def titled(self):
        return {n['title']: n['id'] for n in self.json_of('--project', self.app, 'list')}

    def where_in(self, ledger, ref):
        return self.json_of('bulk', 'where', ref, '--index', self.paths['index'], '--ledger', ledger)

    def test_a_later_batch_citing_a_priority_reference_is_a_source_ref_match(self):
        p, admin = self.paths, self.admin['id']
        self.batch(p['l1'], p['l2'], 'b_admin', '--section', admin)
        self.apply_proposal([self.goal('first')], 'prop_where_first', link=(p['l2'], 'b_admin', p['l3']))
        later = self.root / 'l4.json'
        self.batch(p['l3'], later, 'b_archive', '--section', self.archive['id'], '--priority', admin)
        final = self.root / 'l5.json'
        self.apply_proposal([self.goal('later', [admin])], 'prop_where_later', link=(later, 'b_archive', final))
        nodes = self.titled()
        [section] = self.where_in(final, admin)['sections']
        first_change = section['changeSetId']
        self.assertEqual(section['batchIds'], ['b_admin'])
        self.assertEqual([(c['id'], c['match']) for c in section['candidates']],
                         [(nodes['later'], 'sourceRef'), (nodes['first'], 'text')])
        later_ids = section['candidates'][0]['changeSetIds']
        self.assertEqual(len(later_ids), 1)
        self.assertNotEqual(later_ids, [first_change])
        self.assertEqual(section['candidates'][1]['changeSetIds'], [first_change])

    def test_a_rebatched_section_keeps_the_citations_of_every_batch(self):
        p, admin = self.paths, self.admin['id']
        self.batch(p['l1'], p['l2'], 'b_one', '--section', admin)
        self.apply_proposal([self.goal('one', [admin])], 'prop_where_one', link=(p['l2'], 'b_one', p['l3']))
        again, final = self.root / 'l4.json', self.root / 'l5.json'
        self.batch(p['l3'], again, 'b_two', '--section', admin, '--allow-rebatch')
        self.apply_proposal([self.goal('two', [admin])], 'prop_where_two', link=(again, 'b_two', final))
        nodes = self.titled()
        [section] = self.where_in(final, admin)['sections']
        self.assertEqual(section['batchIds'], ['b_one', 'b_two'])
        self.assertEqual({c['id']: c['match'] for c in section['candidates']},
                         {nodes['one']: 'sourceRef', nodes['two']: 'sourceRef'})
        by_id = {c['id']: c['changeSetIds'] for c in section['candidates']}
        self.assertEqual(by_id[nodes['two']], [section['changeSetId']])  # the newest batch reflects the section
        self.assertNotEqual(by_id[nodes['one']], by_id[nodes['two']])

    def test_a_cited_node_removed_later_is_reported_as_a_missing_source_ref(self):
        p, admin = self.paths, self.admin['id']
        self.batch(p['l1'], p['l2'], 'b_admin', '--section', admin)
        self.apply_proposal([self.goal('cited', [admin]), self.goal('plain')], 'prop_where_gone',
                            link=(p['l2'], 'b_admin', p['l3']))
        nodes = self.titled()
        prepared, approval = self.root / 'delete-prepared.json', self.root / 'delete-approval.json'
        request = self.json_of('--project', self.app, 'delete', nodes['cited'], '--out', prepared)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T11:00:00Z'}))
        self.json_of('--project', self.app, 'apply', prepared, '--approval', approval)
        [section] = self.where_in(p['l3'], admin)['sections']
        self.assertEqual([(c['id'], c['match']) for c in section['candidates']], [(nodes['plain'], 'text')])
        self.assertEqual(section['missingNodeIds'], [nodes['cited']])
        self.assertEqual(section['missingSourceRefNodeIds'], [nodes['cited']])

    def test_a_cited_edge_deletion_is_neither_listed_nor_missing(self):
        p, admin = self.paths, self.admin['id']
        seed = [self.goal('source'), self.goal('target'),
                {'opId': 'op_link', 'action': 'link_nodes', 'from': 'tmp:source', 'to': 'tmp:target', 'type': 'related_to',
                 'basis': 'source_explicit', 'reason': 'seed'}]
        self.apply_proposal(seed, 'prop_where_seed')  # not a batch
        [edge_id] = ModelQuery(self.app / '.inspan').edges
        self.batch(p['l1'], p['l2'], 'b_access', '--group', self.access['id'])
        unlink = {'opId': 'op_unlink', 'action': 'unlink_nodes', 'edgeId': edge_id, 'expectedRevision': 1,
                  'basis': 'source_explicit', 'reason': 'batch', 'sourceRefs': [admin]}
        self.apply_proposal([unlink], 'prop_where_unlink', link=(p['l2'], 'b_access', p['l3']))
        [section] = self.where_in(p['l3'], admin)['sections']
        self.assertEqual(section['state'], 'reflected')
        self.assertEqual((section['edges'], section['missingEdgeIds']), ([], []))


if __name__ == '__main__':
    unittest.main()
