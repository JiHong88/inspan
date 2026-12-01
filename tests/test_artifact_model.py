"""Artifact connections participate in the same model transaction as their Nodes."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from unittest.mock import patch
import unittest

from test_apply_engine import ProjectCase, SimulatedCrash
from inspan.core import apply_engine as engine
from inspan.core.apply_engine import ApplyError, prepare_apply, recover_transaction
from inspan.core.query import ModelQuery
from inspan.core.history import HistoryQuery
from inspan.core.model_store import pending_transactions, RecoveryRequiredError
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal


def binding(node='n_prd_003', relation='implements', status='confirmed'):
    return {'nodeId': node, 'relation': relation, 'status': status, 'reason': 'Registered design responsibility'}


def create_op(path='src/app.py', bindings=None, name='file'):
    return {'opId': 'op_' + name, 'action': 'create_artifact', 'basis': 'user_explicit',
            'reason': 'Connect implementation', 'tempId': 'tmp:' + name,
            'artifact': {'path': path, 'bindings': [binding()] if bindings is None else bindings}}


class ArtifactCase(ProjectCase):
    def approve(self, prepared):
        approval = super().approve(prepared)
        if 'last_verifies' in prepared.get('approvalRequirement', {}).get('riskFlags', []):
            approval['approvedVia'] = 'interactive_tty'
        return approval

    def plan(self, operations, suffix='artifact'):
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + suffix,
                'status': 'ready', 'summary': 'Register implementation connections',
                'operations': operations, 'questions': []}

    def commit_ops(self, operations, suffix='artifact'):
        change, meta = compile_proposal(self.plan(operations, suffix), self.project)
        result = self.apply(prepare_apply(self.project, change))
        return change, meta, result

    def register(self, bindings=None, path='src/app.py', suffix='artifact'):
        change, meta, result = self.commit_ops([create_op(path, bindings)], suffix)
        return meta['temporaryIds']['tmp:file'], change, result

    def update_op(self, aid, changes):
        return {'opId': 'op_edit_artifact', 'action': 'update_artifact', 'basis': 'user_explicit',
                'reason': 'Reassign responsibility', 'artifactId': aid,
                'expectedRevision': ModelQuery(self.project).get_artifact(aid)['revision'], 'changes': changes}

    def delete_op(self, aid):
        op = self.update_op(aid, [])
        op['action'] = 'delete_artifact'
        del op['changes']
        return op

    def app_file(self, path='src/app.py', data=b'original implementation\n'):
        file = self.project.parent / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return file


class ArtifactModelTests(ArtifactCase):
    def test_old_store_without_artifacts_directory(self):
        self.assertEqual(ModelQuery(self.project).get_artifacts(), [])
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_shared_bindings_query_history_diff_and_unrelated_model_preserved(self):
        before = self.snapshot()
        file = self.app_file()
        aid, change, _ = self.register([binding(), binding('n_feat_012'), binding(relation='verifies')])
        query = ModelQuery(self.project)
        self.assertEqual(query.get_artifact(aid)['revision'], 1)
        self.assertEqual(len(query.get_artifacts(node_id='n_feat_012', path='src/app.py')), 1)
        for path, data in before.items(): self.assertEqual(self.snapshot()[path], data)
        self.assertEqual(file.read_bytes(), b'original implementation\n')
        history = HistoryQuery(self.project)
        self.assertEqual(len(history.diff(change['id'], entity='artifact')['files']), 1)
        self.assertTrue(history.list_changes(node_id='n_feat_012')['items'])
        self.assertEqual(history.committed_snapshot(change['id'])['files'][0]['entity'], 'artifact')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_new_node_temp_refs_are_order_independent_and_literal_text_is_not_resolved(self):
        node_op = deepcopy(self.proposal['operations'][1])
        artifact = create_op(bindings=[binding(node_op['tempId'])])
        artifact['artifact']['description'] = node_op['tempId']
        change, meta, _ = self.commit_ops([artifact, node_op])
        a = ModelQuery(self.project).get_artifact(meta['temporaryIds']['tmp:file'])
        self.assertEqual(a['bindings'][0]['nodeId'], meta['temporaryIds'][node_op['tempId']])
        self.assertEqual(a['description'], node_op['tempId'])
        self.assertEqual({op['entity'] for op in change['operations']}, {'artifact', 'node'})

    def test_inferred_create_does_not_confirm_binding(self):
        op = create_op(); op['basis'] = 'inferred'
        _, meta, _ = self.commit_ops([op])
        self.assertEqual(ModelQuery(self.project).get_artifact(meta['temporaryIds']['tmp:file'])['bindings'][0]['status'], 'suggested')

    def test_joint_node_edge_artifact_creation_has_final_connections_and_one_compensation(self):
        node_op = deepcopy(self.proposal['operations'][1])
        edge = deepcopy(self.proposal['operations'][2]); edge['basis'] = 'user_explicit'
        change, meta, _ = self.commit_ops([create_op(bindings=[binding(node_op['tempId'])]), edge, node_op])
        query = ModelQuery(self.project)
        nid = meta['temporaryIds'][node_op['tempId']]
        self.assertEqual(query.get_artifacts(node_id=nid)[0]['bindings'][0]['nodeId'], nid)
        self.assertEqual(query.get_edges(nid)[0]['to'], 'n_dom_002')
        self.assertEqual({f['entity'] for f in HistoryQuery(self.project).committed_snapshot(change['id'])['files']},
                         {'node', 'edge', 'artifact'})
        self.apply(prepare_rollback(self.project, change['id'], 'Undo connected creation'))
        self.assertEqual(ModelQuery(self.project).get_artifacts(), [])
        self.assertNotIn(nid, ModelQuery(self.project).nodes)

    def test_binding_patch_temp_references_resolve_at_all_supported_depths(self):
        aid, _, _ = self.register()
        node_op = deepcopy(self.proposal['operations'][1])
        b = binding(node_op['tempId']); b['reason'] = node_op['tempId']
        for path, value in [('/bindings', [b]), ('/bindings/0', b), ('/bindings/0/nodeId', node_op['tempId'])]:
            with self.subTest(path=path):
                op = self.update_op(aid, [{'op':'replace','path':path,'value':value}])
                change, meta = compile_proposal(self.plan([op, node_op], 'patch_refs'), self.project)
                prepared = prepare_apply(self.project, change)
                self.assertIn(meta['temporaryIds'][node_op['tempId']], prepared['approvalRequirement']['nodeIds'])
                patches = next(o['patch'] for o in change['operations'] if o['entity']=='artifact')
                if path == '/bindings/0':
                    self.assertEqual(patches[0]['value']['reason'], node_op['tempId'])

    def test_swap_paths_and_replace_registration_check_final_registry_not_intermediate(self):
        aid, _, _ = self.register()
        other, _, _ = self.register(path='src/other.py', suffix='other_file')
        ops = [self.update_op(aid,[{'op':'replace','path':'/path','value':'src/other.py'}]),
               self.update_op(other,[{'op':'replace','path':'/path','value':'src/app.py'}])]
        ops[1]['opId'] = 'op_other_edit'
        self.commit_ops(ops, 'swap_paths')
        self.assertEqual(ModelQuery(self.project).get_artifact(aid)['path'], 'src/other.py')
        self.assertEqual(ModelQuery(self.project).get_artifact(other)['path'], 'src/app.py')
        self.commit_ops([create_op(), self.delete_op(other)], 'replace_registration')
        self.assertEqual(len(ModelQuery(self.project).get_artifacts(path='src/app.py')), 1)

    def test_lost_binding_is_not_hidden_by_validity_and_stale_hash_is_rejected(self):
        aid, _, _ = self.register([binding(), binding('n_feat_012')])
        op = self.update_op(aid,[{'op':'remove','path':'/bindings/0'}])
        change = self.compile(self.plan([op], 'remove_one_binding'))
        before = ModelQuery(self.project).get_artifact(aid)
        before['description'] = 'External edit without revision change'
        self.write(f'model/artifacts/{aid}.json', before)
        self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, change)
        self.commit_ops([op], 'fresh_remove_one_binding')
        self.assertEqual(ModelQuery(self.project).get_artifact(aid)['bindings'], [binding('n_feat_012')])

    def test_invalid_connections_and_paths_rejected_without_mutation(self):
        bad = [create_op(bindings=[binding(), binding()]), create_op(bindings=[binding('n_missing')]),
               create_op(bindings=[binding('tmp:missing')])]
        bad += [create_op(path=p) for p in ['../outside.py', '/etc/passwd', '.git/config', '.inspan/config.json', 'src/*.py']]
        before = self.snapshot()
        for op in bad:
            with self.subTest(op=op), self.assertRaises(CompileError):
                compile_proposal(self.plan([op]), self.project)
            self.assertEqual(before, self.snapshot())

    def test_duplicate_path_and_cross_type_temp_reference_rejected(self):
        for second in [create_op(name='other'), create_op(path='SRC/App.PY', name='other')]:
            with self.assertRaisesRegex(CompileError, 'duplicate artifact path'):
                compile_proposal(self.plan([create_op(), second]), self.project)
        op = create_op(bindings=[binding('tmp:file')])
        self.assertTrue(validate_proposal(self.plan([op]), self.project))

    def test_reassign_one_binding_preserves_other_and_checks_old_and_new_layers(self):
        aid, _, _ = self.register([binding('n_dom_002'), binding('n_feat_012')])
        before = ModelQuery(self.project).nodes
        op = self.update_op(aid, [{'op': 'replace', 'path': '/bindings/0/nodeId', 'value': 'n_prd_003'}])
        prepared = prepare_apply(self.project, self.compile(self.plan([op], 'reassign')))
        policy = prepared['approvalRequirement']
        # A binding-only update: the old and new Node of the changed binding; the n_feat_012 binding it keeps is not
        # in the policy scope (artifact_policy_nodes).
        self.assertEqual(set(policy['nodeIds']), {'n_dom_002', 'n_prd_003'})
        self.assertTrue(policy['required'])
        self.assertEqual(policy['effectiveMode'], 'strict')
        self.apply(prepared)
        query = ModelQuery(self.project)
        self.assertEqual(before, query.nodes)
        a = query.get_artifact(aid)
        self.assertEqual(a['revision'], 2)
        self.assertEqual(a['bindings'], [binding('n_prd_003'), binding('n_feat_012')])
        self.assertEqual(query.get_artifacts(node_id='n_dom_002'), [])

    def test_balanced_explicit_review_autonomous_and_strict_policy(self):
        for mode, required in [('balanced', True), ('autonomous', False), ('strict', True)]:
            config = self.read('config.json'); config['approval'] = {'defaultMode': mode}; self.write('config.json', config)
            prepared = prepare_apply(self.project, self.compile(self.plan([create_op()])))
            self.assertEqual(prepared['approvalRequirement']['required'], required)
            if mode == 'balanced': self.assertIn('artifact_change', prepared['approvalRequirement']['balancedReviewReasons'])

    def test_raw_changeset_cannot_bypass_ref_path_or_duplicate_checks(self):
        change = self.compile(self.plan([create_op()]))
        for mutation in ['ref', 'path', 'binding']:
            bad = deepcopy(change); data = bad['operations'][0]['data']
            if mutation == 'ref': data['bindings'][0]['nodeId'] = 'n_absent'
            if mutation == 'path': data['path'] = '../outside.py'
            if mutation == 'binding': data['bindings'].append(deepcopy(data['bindings'][0]))
            self.expect_error('INVALID_ENTITY' if mutation == 'binding' else 'INVALID_MODEL', prepare_apply, self.project, bad)

    def test_approval_refusal_revision_conflict_and_duplicate_apply(self):
        prepared = prepare_apply(self.project, self.compile(self.plan([create_op()])))
        with self.assertRaises(ApplyError): engine.apply_changeset(self.project, prepared)
        result = self.apply(prepared)
        self.expect_error('DUPLICATE_CHANGESET', prepare_apply, self.project, prepared['changeSet'])
        aid = prepared['changeSet']['operations'][0]['targetId']
        change = self.compile(self.plan([self.update_op(aid, [{'op':'replace','path':'/path','value':'src/new.py'}])], 'move'))
        a = ModelQuery(self.project).get_artifact(aid); a['revision'] += 1
        self.write(f'model/artifacts/{aid}.json', a)
        self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, change)

    def test_metadata_move_delete_and_rollback_never_modify_source_bytes(self):
        file = self.app_file(); moved = self.app_file('src/moved.py', b'other implementation')
        aid, _, _ = self.register()
        change, _, _ = self.commit_ops([self.update_op(aid, [{'op':'replace','path':'/path','value':'src/moved.py'}])], 'move')
        self.apply(prepare_rollback(self.project, change['id'], reason='Undo metadata move'))
        self.assertEqual(ModelQuery(self.project).get_artifact(aid)['path'], 'src/app.py')
        deleted, _, _ = self.commit_ops([self.delete_op(aid)], 'delete')
        self.assertEqual(ModelQuery(self.project).get_artifacts(), [])
        self.apply(prepare_rollback(self.project, deleted['id'], reason='Restore registration'))
        self.assertEqual(ModelQuery(self.project).get_artifact(aid)['revision'], 4)
        self.assertEqual(file.read_bytes(), b'original implementation\n')
        self.assertEqual(moved.read_bytes(), b'other implementation')

    def test_node_compensation_cannot_leave_artifact_dangling(self):
        node_op = deepcopy(self.proposal['operations'][1])
        change, meta, _ = self.commit_ops([node_op], 'node_first')
        self.register([binding(meta['temporaryIds'][node_op['tempId']])])
        self.expect_error('INVALID_MODEL', prepare_rollback, self.project, change['id'], 'Undo creation')

    def test_joint_creation_compensation_removes_both_registrations(self):
        node_op = deepcopy(self.proposal['operations'][1])
        change, meta, _ = self.commit_ops([create_op(bindings=[binding(node_op['tempId'])]), node_op])
        file = self.app_file()
        self.apply(prepare_rollback(self.project, change['id'], reason='Undo joint creation'))
        self.assertEqual(ModelQuery(self.project).get_artifacts(), [])
        self.assertNotIn(meta['temporaryIds'][node_op['tempId']], ModelQuery(self.project).nodes)
        self.assertTrue(file.exists())

    def test_partial_apply_and_repeated_recovery_restore_all_metadata(self):
        aid, _, _ = self.register()
        ops = [deepcopy(self.proposal['operations'][0]), self.update_op(aid, [{'op':'replace','path':'/bindings/0/nodeId','value':'n_feat_012'}])]
        prepared = prepare_apply(self.project, self.compile(self.plan(ops, 'joint_edit')))
        before = self.snapshot(); file = self.app_file()
        tx = self.crash_after(prepared, 2)
        with self.assertRaises(RecoveryRequiredError): ModelQuery(self.project)
        write = engine.write_file
        def crash(*args):
            write(*args)
            raise SimulatedCrash()
        with patch.object(engine, 'write_file', crash), self.assertRaises(SimulatedCrash):
            recover_transaction(self.project, tx)
        recover_transaction(self.project, tx)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(file.read_bytes(), b'original implementation\n')
        self.assertEqual(pending_transactions(self.project), [])

    def test_write_failure_does_not_leave_partial_connections(self):
        prepared = prepare_apply(self.project, self.compile(self.plan([create_op()])))
        before = self.snapshot()
        write = engine.write_file
        calls = 0
        def fail_once(*args):
            nonlocal calls
            calls += 1
            if calls == 2: raise OSError('disk failure')
            return write(*args)
        with patch.object(engine, 'write_file', fail_once):
            result = self.apply(prepared)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual(before, self.snapshot())


if __name__ == '__main__': unittest.main()
