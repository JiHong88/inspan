"""Trash, selective restoration and irreversible erasure on real temporary stores.

Approvals are synthetic fixture evidence, never real user authorization.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch
from fs_support import symlink_or_skip

from test_apply_engine import ProjectCase, SimulatedCrash
from inspan.core import apply_engine as engine
from inspan.core import erasure
from inspan.core.apply_engine import ApplyError, apply_changeset, prepare_apply, recover_transaction
from inspan.core.query import ModelQuery
from inspan.core.history import HistoryQuery
from inspan.core.impact_review import get_impact_reviews, prepare_impact_review, record_impact_review
from inspan.core.model_store import (RecoveryRequiredError, decode_json, encode_json, manifest_checksum,
                         pending_transactions, project_access, read_snapshot)
from inspan.core.node_trash import prepare_node_deletion, prepare_node_restore
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_documents, validate_project

SECRET = 'UNIQUE_NODE_PAYLOAD_7f5623_delete_all_versions'


class DeletionCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.counter = 0
        self.initial = self.commit([
            {'opId': 'op_' + name, 'action': 'create_node', 'tempId': 'tmp:' + name,
             'basis': 'user_explicit', 'reason': 'Fixture creation',
             'node': {'layer': 'L6', 'type': 'feature_specification', 'title': title,
                      'content': {'description': title}}}
            for name, title in [('target', SECRET), ('other', 'Unrelated responsibility')]
        ])
        self.node, self.other = [op['targetId'] for op in self.initial['operations']]

    def make_proposal(self, operations):
        self.counter += 1
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
                'proposalId': f'prop_deletion_{self.counter}', 'status': 'ready',
                'summary': 'Synthetic fixture', 'operations': operations, 'questions': []}

    def compile_ops(self, operations):
        return compile_proposal(self.make_proposal(operations), self.project)[0]

    def commit(self, operations):
        change = self.compile_ops(operations)
        self.apply(prepare_apply(self.project, change))
        return change

    def operation(self, action, **values):
        return {'opId': 'op_' + action, 'action': action, 'basis': 'user_explicit',
                'reason': 'Synthetic fixture', **values}

    def trash(self):
        prepared = prepare_node_deletion(self.project, self.node)
        result = self.apply(prepared)
        self.assertEqual(result['status'], 'applied')
        return prepared, ModelQuery(self.project).get_trash()[0]

    def purge(self):
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        result = self.apply(prepared)
        self.assertEqual(result['status'], 'applied')
        return prepared, result

    def owned_bytes(self):
        return {p.relative_to(self.project).as_posix(): p.read_bytes()
                for p in self.project.rglob('*') if p.is_file()}

    def assert_no_payload(self):
        def inspect(value):
            if isinstance(value, dict):
                for v in value.values(): inspect(v)
            elif isinstance(value, list):
                for v in value: inspect(v)
            elif isinstance(value, str):
                self.assertNotIn(SECRET, value)
                try:
                    decoded = base64.b64decode(value, validate=True)
                except (ValueError, TypeError):
                    return
                self.assertNotIn(SECRET.encode(), decoded)
        for name, raw in self.owned_bytes().items():
            self.assertNotIn(SECRET.encode(), raw, name)
            if name.endswith('.json'):
                inspect(decode_json(raw))


class NodeTrashTests(DeletionCase):
    def test_delete_moves_exact_node_to_trash_and_removes_live_visibility(self):
        before = deepcopy(ModelQuery(self.project).get_node(self.node))
        other = (self.project / f'model/nodes/{self.other}.json').read_bytes()
        prepared, entry = self.trash()
        query = ModelQuery(self.project)
        self.assertNotIn(self.node, query.nodes)
        self.assertEqual(query.search_nodes(SECRET), [])
        self.assertEqual(entry['node'], before)
        self.assertEqual(entry['deletedBy'], prepared['changeSet']['id'])
        self.assertEqual((self.project / f'model/nodes/{self.other}.json').read_bytes(), other)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        diff = HistoryQuery(self.project).diff(prepared['changeSet']['id'])
        self.assertEqual({f['entity'] for f in diff['files']}, {'node', 'trash'})

    def test_restore_same_id_as_new_draft_without_recreating_connections(self):
        _, entry = self.trash()
        prepared = prepare_node_restore(self.project, entry['id'])
        self.apply(prepared)
        query = ModelQuery(self.project)
        restored = query.get_node(self.node)
        self.assertEqual(restored['revision'], entry['node']['revision'] + 1)
        self.assertEqual(restored['lifecycle'], 'draft')
        self.assertEqual(query.get_node_references(self.node)['references'], [])
        self.assertEqual(query.get_trash(), [])
        HistoryQuery(self.project).trace(prepared['changeSet']['id'])

    def test_restore_can_add_explicit_connections_in_same_proposal(self):
        _, entry = self.trash()
        change = self.commit([
            self.operation('restore_node', trashId=entry['id'], expectedRevision=entry['revision']),
            self.operation('link_nodes', **{'from': self.other, 'to': self.node, 'type': 'depends_on'}),
        ])
        self.assertEqual(len(ModelQuery(self.project).get_node_references(self.node)['references']), 1)
        self.assertTrue(HistoryQuery(self.project).trace(change['id'])['rollbackAvailable'])

    def test_all_reference_types_require_explicit_reassignment(self):
        change = self.commit([
            self.operation('link_nodes', **{'from': self.other, 'to': self.node, 'type': 'related_to'}),
            self.operation('create_view', tempId='tmp:view', view={'title': 'Repeated', 'sections': [
                {'title': 'One', 'nodeIds': [self.node]}, {'title': 'Two', 'nodeIds': [self.node, self.other]}]}),
            self.operation('create_artifact', tempId='tmp:artifact', artifact={'path': 'source.py', 'bindings': [
                {'nodeId': self.node, 'relation': 'implements', 'status': 'suggested', 'reason': 'Fixture'},
                {'nodeId': self.other, 'relation': 'verifies', 'status': 'confirmed', 'reason': 'Keep'}]}),
        ])
        ids = {op['entity']: op['targetId'] for op in change['operations']}
        baseline = self.snapshot()
        with self.assertRaises(ApplyError) as caught:
            prepare_node_deletion(self.project, self.node)
        # The ordinary delete names every blocking slot and the way out instead of a compile error.
        self.assertEqual(caught.exception.code, 'REFERENCES_REMAIN')
        message = str(caught.exception)
        self.assertIn(f'{self.node} is still referenced (4: ', message)
        self.assertIn(f"edge {ids['edge']} /to", message)
        self.assertIn(f"view {ids['view']} /sections/0/nodeIds/0", message)
        self.assertIn(f"artifact {ids['artifact']} /bindings/0/nodeId", message)
        self.assertIn(f'inspan references {self.node}', message)
        self.assertIn('unlink_nodes, update_view, update_artifact', message)
        with self.assertRaises(ApplyError) as caught:
            prepare_node_deletion(self.project, self.node, permanent=True)
        self.assertEqual(caught.exception.code, 'REFERENCES_REMAIN')
        self.assertEqual(self.snapshot(), baseline)
        operations = [
            self.operation('delete_node', nodeId=self.node, expectedRevision=1),
            self.operation('unlink_nodes', edgeId=ids['edge'], expectedRevision=1),
            self.operation('update_view', viewId=ids['view'], expectedRevision=1, changes=[
                {'op': 'replace', 'path': '/sections/0/nodeIds/0', 'value': self.other},
                {'op': 'remove', 'path': '/sections/1/nodeIds/0'}]),
            self.operation('update_artifact', artifactId=ids['artifact'], expectedRevision=1,
                           changes=[{'op': 'remove', 'path': '/bindings/0'}]),
        ]
        for missing in range(1, 4):
            with self.subTest(missing=missing), self.assertRaises(CompileError):
                self.compile_ops(operations[:missing] + operations[missing + 1:])
        self.commit(operations)
        query = ModelQuery(self.project)
        self.assertEqual(query.get_artifact(ids['artifact'])['bindings'][0]['nodeId'], self.other)
        self.assertEqual(query.get_view(ids['view'])['sections'][1]['nodeIds'], [self.other])
        self.assertNotIn(self.node, query.nodes)

    def test_trash_restore_and_rollback_keep_monotonic_node_revisions(self):
        deletion, entry = self.trash()
        restored = prepare_node_restore(self.project, entry['id'])
        self.apply(restored)
        self.apply(prepare_rollback(self.project, restored['changeSet']['id'], 'Undo fixture restore'))
        query = ModelQuery(self.project)
        self.assertNotIn(self.node, query.nodes)
        entry = query.get_trash()[0]
        second = prepare_node_restore(self.project, entry['id'])
        self.apply(second)
        self.assertEqual(ModelQuery(self.project).get_node(self.node)['revision'], 3)
        self.apply(prepare_rollback(self.project, second['changeSet']['id'], 'Undo the second restore'))
        self.assertNotIn(self.node, ModelQuery(self.project).nodes)
        with self.assertRaises(ApplyError):
            prepare_rollback(self.project, deletion['changeSet']['id'], 'Old deletion is no longer current')

    def test_whole_delete_rollback_restores_node_and_removes_trash(self):
        deletion, _ = self.trash()
        undo = prepare_rollback(self.project, deletion['changeSet']['id'], 'Undo fixture deletion')
        self.apply(undo)
        query = ModelQuery(self.project)
        self.assertEqual(query.get_trash(), [])
        self.assertEqual(query.get_node(self.node)['revision'], 2)
        self.apply(prepare_rollback(self.project, undo['changeSet']['id'], 'Undo fixture compensation'))
        self.assertNotIn(self.node, ModelQuery(self.project).nodes)
        self.assertEqual(len(ModelQuery(self.project).get_trash()), 1)

    def test_replacement_after_delete_keeps_the_trashed_key_reserved_for_restore_and_rollback(self):
        deleted_key = ModelQuery(self.project).get_node(self.node)['key']
        _, entry = self.trash()
        replacement = self.commit([self.operation('create_node', tempId='tmp:replacement', node={
            'layer': 'L6', 'type': 'feature_specification', 'title': 'Replacement',
            'content': {'description': 'Replacement'}})])
        self.assertNotEqual(replacement['operations'][0]['data']['key'], deleted_key)
        errors, warnings = validate_project(self.project, quiet=True)
        self.assertEqual(errors, [])
        self.assertFalse(any('key collision' in w for w in warnings), warnings)
        self.apply(prepare_node_restore(self.project, entry['id']))
        restored = ModelQuery(self.project).get_node(self.node)
        self.assertEqual((restored['key'], restored['revision'], restored['lifecycle']), (deleted_key, 2, 'draft'))
        deletion, _ = self.trash()
        self.commit([self.operation('create_node', tempId='tmp:second', node={
            'layer': 'L6', 'type': 'feature_specification', 'title': 'Second replacement',
            'content': {'description': 'Second replacement'}})])
        self.apply(prepare_rollback(self.project, deletion['changeSet']['id'], 'Undo the second deletion'))
        nodes = ModelQuery(self.project).nodes
        self.assertEqual(nodes[self.node]['key'], deleted_key)
        self.assertEqual(len({n['key'] for n in nodes.values()}), len(nodes))
        self.assertEqual(len(nodes), 9)

    def test_live_trash_key_collision_is_reported_without_invalidating_the_model(self):
        _, entry = self.trash()
        other = self.read(f'model/nodes/{self.other}.json')
        other['key'] = entry['node']['key']
        self.write(f'model/nodes/{self.other}.json', other)
        errors, warnings = validate_project(self.project, quiet=True)
        self.assertEqual(errors, [])
        self.assertIn(f'{entry["id"]}: live/trash key collision: {entry["node"]["key"]} is held by a live Node;'
                      ' restore and deletion rollback are blocked until that Node is deleted', warnings)

    def test_stale_restore_and_occupied_key_do_not_overwrite(self):
        _, entry = self.trash()
        prepared = prepare_node_restore(self.project, entry['id'])
        path = f'model/nodes/{self.other}.json'
        other = self.read(path); other['key'] = entry['node']['key']; self.write(path, other)
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))
        with self.assertRaises(CompileError):
            prepare_node_restore(self.project, entry['id'])

    def test_references_added_after_prepare_and_denied_approval_preserve_data(self):
        prepared = prepare_node_deletion(self.project, self.node)
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.commit([self.operation('link_nodes', **{'from': self.other, 'to': self.node, 'type': 'depends_on'})])
        self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approve(prepared))

    def test_raw_unpaired_trash_and_resurrection_are_rejected(self):
        deletion, entry = self.trash()
        change = deepcopy(self.initial)
        change['id'] = 'chg_forged_resurrection'
        change['operations'] = [change['operations'][0]]
        self.expect_error('RETIRED_ID', prepare_apply, self.project, change)
        change = deepcopy(deletion['changeSet']); change['id'] = 'chg_forged_trash_delete'
        change['operations'] = [{'id': 'op_drop_trash', 'entity': 'trash', 'action': 'delete',
                                 'targetId': entry['id'], 'expectedRevision': entry['revision']}]
        self.expect_error('INVALID_TRASH', prepare_apply, self.project, change)

    def test_crash_at_each_delete_write_recovers_both_node_and_trash(self):
        baseline = self.snapshot()
        for boundary in range(1, 5):
            with self.subTest(boundary=boundary):
                root = self.project.parent / f'crash-{boundary}'
                shutil.copytree(self.project, root)
                prepared = prepare_node_deletion(root, self.node)
                calls = 0
                original = engine.write_file
                def crashing(*args):
                    nonlocal calls
                    original(*args); calls += 1
                    if calls == boundary: raise SimulatedCrash()
                with patch.object(engine, 'write_file', crashing), self.assertRaises(SimulatedCrash):
                    apply_changeset(root, prepared, self.approve(prepared))
                with self.assertRaises(RecoveryRequiredError): ModelQuery(root)
                transaction_id = pending_transactions(root)[0]
                self.assertEqual(recover_transaction(root, transaction_id)['status'], 'rolled_back')
                self.assertEqual(read_snapshot(root), baseline)
                self.assertEqual(ModelQuery(root).get_trash(), [])


class PermanentErasureTests(DeletionCase):
    def test_erasure_identity_and_completion_evidence_are_validated(self):
        prepared, result = self.purge()
        snapshot = read_snapshot(self.project)
        path = f'erasures/nodes/{self.node}.json'
        identity = decode_json(snapshot[path])
        for fields in ({'nodeId': 'invalid'}, {'erasureId': 7}, {'erasureId': 'er_invalid'},
                       {'nodeId': self.other}, {'content': SECRET}):
            with self.subTest(fields=fields):
                edited = {**snapshot, path: encode_json({**identity, **fields})}
                self.assertTrue(validate_documents(edited)[0])
        receipt_path = self.project / f'erasures/events/{result["erasureId"]}.json'
        receipt = decode_json(receipt_path.read_bytes())
        del receipt['completedAt']
        receipt['manifestHash'] = manifest_checksum(receipt)
        receipt_path.write_bytes(encode_json(receipt))
        with self.assertRaisesRegex(ApplyError, 'completedAt'):
            erasure.get_erasure_status(self.project, prepared['erasureId'])

    def test_affected_review_prose_is_erased_and_reported_as_unavailable(self):
        self.commit([self.operation('link_nodes', **{'from': self.other, 'to': self.node, 'type': 'depends_on'})])
        source = self.commit([self.operation('update_node', nodeId=self.node, expectedRevision=1,
                                             changes=[{'op': 'add', 'path': '/content/rule', 'value': SECRET}])])
        request = prepare_impact_review(self.project, source['id'], self.other)
        request['assessment'] = {
            'actor': {'kind': 'human', 'name': 'synthetic-test-human'}, 'disposition': 'change_required',
            'reason': SECRET, 'evidence': [{'reference': 'test:fixture', 'description': SECRET}], 'followUpChangeSetIds': [],
            'validation': {'semantic': {'status': 'unverified', 'evidence': []},
                           'implementation': {'status': 'unverified', 'evidence': []}},
        }
        record_impact_review(self.project, request)
        edge = ModelQuery(self.project).get_edges(self.node)[0]
        self.commit([self.operation('unlink_nodes', edgeId=edge['id'], expectedRevision=edge['revision'])])
        self.purge()
        self.assert_no_payload()
        item = get_impact_reviews(self.project, source['id'])['items'][0]
        self.assertEqual(item['state'], 'erased_evidence')
        self.assertEqual(item['records'], [])
        self.assertEqual(item['validation']['semantic'], 'unverified')

    def test_trashed_node_retains_stricter_layer_approval_for_permanent_erasure(self):
        self.trash()
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'autonomous', 'requiresExplicitApprovalFor': [], 'layerModes': {'L6': 'strict'}}
        self.write('config.json', config)
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        self.assertTrue(prepared['approvalRequirement']['required'])
        self.assertEqual(prepared['approvalRequirement']['effectiveMode'], 'strict')
        self.expect_error('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)

    def test_permanent_removes_live_old_versions_patches_trash_and_recovery_bodies(self):
        self.commit([self.operation('update_node', nodeId=self.node, expectedRevision=1,
                                    changes=[{'op': 'replace', 'path': '/content/description', 'value': SECRET + '_v2'}])])
        _, entry = self.trash()
        other_before = HistoryQuery(self.project).diff(self.initial['id'], entity='node', target_id=self.other)
        manifest_path = next(self.project.glob('transactions/*/manifest.json'))
        original_approval = decode_json(manifest_path.read_bytes())['approval']
        prepared, result = self.purge()
        self.assert_no_payload()
        self.assertNotIn(self.node, ModelQuery(self.project).nodes)
        self.assertEqual(ModelQuery(self.project).get_trash(), [])
        self.assertEqual(HistoryQuery(self.project).diff(self.initial['id'], entity='node', target_id=self.other), other_before)
        erased_diff = HistoryQuery(self.project).diff(self.initial['id'], entity='node', target_id=self.node)
        self.assertEqual(erased_diff['files'][0]['reason'], 'permanently_deleted')
        self.assertEqual(decode_json(manifest_path.read_bytes())['approval'], original_approval)
        with self.assertRaises(ApplyError) as caught:
            prepare_rollback(self.project, self.initial['id'], 'Cannot resurrect erased payload')
        self.assertEqual(caught.exception.code, 'PERMANENTLY_ERASED')
        with self.assertRaises(KeyError): prepare_node_restore(self.project, entry['id'])
        receipt = self.read(f'erasures/events/{result["erasureId"]}.json')
        self.assertTrue(all('after' not in f and 'before' not in f for f in receipt['files']))
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(self.apply(prepared)['status'], 'applied')

    def test_direct_live_erasure_and_reserved_identity(self):
        self.purge()
        self.assert_no_payload()
        change = deepcopy(self.initial); change['id'] = 'chg_reuse_erased_id'; change['operations'] = [change['operations'][0]]
        self.expect_error('RETIRED_ID', prepare_apply, self.project, change)
        # New, unrelated Core operations remain usable after redaction.
        self.commit([self.operation('update_node', nodeId=self.other, expectedRevision=1,
                                    changes=[{'op': 'add', 'path': '/content/new', 'value': True}])])

    def test_unrelated_changeset_remains_diffable_and_can_be_rolled_back(self):
        change = self.commit([self.operation('update_node', nodeId=self.other, expectedRevision=1,
                                             changes=[{'op': 'add', 'path': '/content/new', 'value': 42}])])
        before = HistoryQuery(self.project).diff(change['id'])
        self.purge()
        self.assertEqual(HistoryQuery(self.project).diff(change['id']), before)
        self.apply(prepare_rollback(self.project, change['id'], 'Undo unrelated fixture change'))
        self.assertNotIn('new', ModelQuery(self.project).get_node(self.other)['content'])

    def test_two_erased_nodes_in_shared_history_preserve_receipt_chain(self):
        self.purge()
        prepared = prepare_node_deletion(self.project, self.other, permanent=True)
        self.assertEqual(self.apply(prepared)['status'], 'applied')
        diff = HistoryQuery(self.project).diff(self.initial['id'])
        self.assertTrue(all(f['action'] == 'erased' for f in diff['files']))
        self.assert_no_payload()

    def test_stale_hash_and_denied_approval_make_no_writes(self):
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        before = self.owned_bytes()
        with self.assertRaises(ApplyError) as caught: apply_changeset(self.project, prepared)
        self.assertEqual(caught.exception.code, 'APPROVAL_REQUIRED')
        self.assertEqual(self.owned_bytes(), before)
        self.commit([self.operation('update_node', nodeId=self.other, expectedRevision=1,
                                    changes=[{'op': 'add', 'path': '/content/new', 'value': True}])])
        before = self.owned_bytes()
        with self.assertRaises(ApplyError) as caught: self.apply(prepared)
        self.assertEqual(caught.exception.code, 'PRECONDITION_CONFLICT')
        self.assertEqual(self.owned_bytes(), before)

    def test_every_write_failure_resumes_forward_without_retaining_originals(self):
        preview = prepare_node_deletion(self.project, self.node, permanent=True)
        for boundary in range(1, len(preview['files']) + 1):
            with self.subTest(boundary=boundary):
                root = self.project.parent / f'purge-{boundary}'
                shutil.copytree(self.project, root)
                prepared = prepare_node_deletion(root, self.node, permanent=True)
                original, calls = erasure.write_file, 0
                def failing(*args):
                    nonlocal calls
                    calls += 1
                    if calls == boundary: raise OSError('injected erasure write failure')
                    return original(*args)
                with patch.object(erasure, 'write_file', failing):
                    result = apply_changeset(root, prepared, self.approve(prepared))
                self.assertEqual(result['status'], 'recovery_required')
                with self.assertRaises(RecoveryRequiredError): ModelQuery(root)
                self.assertEqual(recover_transaction(root, prepared['erasureId'])['status'], 'applied')
                HistoryQuery(root).trace(self.initial['id'])
                self.assertNotIn(self.node, ModelQuery(root).nodes)
                receipt = decode_json((root / f'erasures/events/{prepared["erasureId"]}.json').read_bytes())
                self.assertTrue(all('after' not in f for f in receipt['files']))

    def test_crash_at_write_ahead_boundary_and_recovery_restart(self):
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        original = erasure._save_event
        def crash(*args): original(*args); raise SimulatedCrash()
        with patch.object(erasure, '_save_event', crash), self.assertRaises(SimulatedCrash): self.apply(prepared)
        with self.assertRaises(RecoveryRequiredError): ModelQuery(self.project)
        original_write = erasure.write_file
        def crash_write(*args): original_write(*args); raise SimulatedCrash()
        with patch.object(erasure, 'write_file', crash_write), self.assertRaises(SimulatedCrash):
            recover_transaction(self.project, prepared['erasureId'])
        self.assertEqual(recover_transaction(self.project, prepared['erasureId'])['status'], 'applied')
        self.assert_no_payload()

    def test_an_incomplete_receipt_with_a_corrupt_output_is_not_resumed(self):
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        original = erasure._save_event
        def crash(*args): original(*args); raise SimulatedCrash()
        with patch.object(erasure, '_save_event', crash), self.assertRaises(SimulatedCrash): self.apply(prepared)
        path = self.project / f'erasures/events/{prepared["erasureId"]}.json'
        receipt = decode_json(path.read_bytes())
        item = next(f for f in receipt['files'] if f['afterHash'] is not None)
        item['after'] = base64.b64encode(b'corrupt output').decode('ascii')
        receipt['manifestHash'] = manifest_checksum(receipt)
        path.write_bytes(encode_json(receipt))
        before = self.owned_bytes()
        with self.assertRaises(ApplyError) as caught: recover_transaction(self.project, prepared['erasureId'])
        self.assertEqual(caught.exception.code, 'INVALID_ERASURE')
        self.assertIn('missing or corrupt', str(caught.exception))
        self.assertEqual(self.owned_bytes(), before)

    def test_foreign_changes_during_erasure_are_not_overwritten(self):
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        original = erasure._save_event
        def crash(*args): original(*args); raise SimulatedCrash()
        with patch.object(erasure, '_save_event', crash), self.assertRaises(SimulatedCrash): self.apply(prepared)
        other_path = f'model/nodes/{self.other}.json'
        original_other = self.read(other_path)
        other = deepcopy(original_other); other['title'] = 'External edit'; self.write(other_path, other)
        result = recover_transaction(self.project, prepared['erasureId'])
        self.assertEqual(result['status'], 'conflicted')
        self.assertEqual(self.read(other_path)['title'], 'External edit')
        self.write(other_path, original_other)
        self.assertEqual(recover_transaction(self.project, prepared['erasureId'])['status'], 'applied')

    def test_cache_and_orphan_core_writes_are_removed_but_input_material_is_preserved(self):
        for folder in ('cache', 'inputs/inbox'):
            (self.project / folder).mkdir(parents=True, exist_ok=True)
        (self.project / 'cache/rendered.md').write_text(SECRET)
        (self.project / 'model/nodes/.inspan-interrupted.tmp').write_text(SECRET)
        original_input = self.project / 'inputs/inbox/original.md'
        original_input.write_text('Original source material is user owned')
        self.purge()
        self.assertFalse((self.project / 'cache/rendered.md').exists())
        self.assertFalse((self.project / 'model/nodes/.inspan-interrupted.tmp').exists())
        self.assertEqual(original_input.read_text(), 'Original source material is user owned')
        self.assert_no_payload()

    def test_symlinks_in_managed_scope_are_rejected_without_touching_target(self):
        outside = self.project.parent / 'outside.json'; outside.write_text(SECRET)
        (self.project / 'cache').mkdir(exist_ok=True)
        symlink_or_skip(self, self.project / 'cache/link.json', outside)
        before = outside.read_bytes()
        with self.assertRaises(ValueError): prepare_node_deletion(self.project, self.node, permanent=True)
        self.assertEqual(outside.read_bytes(), before)

    def test_actual_process_exit_releases_gate_and_resumes_erasure(self):
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        request = self.project.parent / 'erase-request.json'
        request.write_bytes(encode_json({'prepared': prepared, 'approval': self.approve(prepared)}))
        script = '''
import json, os, sys
sys.path.insert(0, sys.argv[1])
from inspan.core import erasure
from inspan.core.apply_engine import apply_changeset
original = erasure.write_file
def die(*args):
    original(*args)
    os._exit(79)
erasure.write_file = die
with open(sys.argv[3]) as stream:
    request = json.load(stream)
apply_changeset(sys.argv[2], request['prepared'], request['approval'])
'''
        result = subprocess.run([sys.executable, '-c', script, str(Path(engine.__file__).parents[1]),
                                 str(self.project), str(request)], capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 79, result.stderr.decode())
        self.assertEqual(erasure.get_erasure_status(self.project, prepared['erasureId'])['status'], 'applying')
        self.assertEqual(recover_transaction(self.project, prepared['erasureId'])['status'], 'applied')
        self.assert_no_payload()

    def test_failure_before_journal_publication_has_no_side_effects(self):
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        before = self.owned_bytes()
        with patch.object(erasure, '_save_event', side_effect=OSError('no journal')), self.assertRaises(OSError):
            self.apply(prepared)
        self.assertEqual(self.owned_bytes(), before)

    def test_error_after_committed_marker_does_not_report_an_incomplete_erasure(self):
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        original = erasure._save_event
        def fail_after_commit(root, event):
            original(root, event)
            if event['status'] == 'committed': raise OSError('directory fsync failed after publish')
        with patch.object(erasure, '_save_event', fail_after_commit):
            self.assertEqual(self.apply(prepared)['status'], 'applied')
        self.assert_no_payload()

    def test_failed_apply_attempts_are_scrubbed_too(self):
        change = self.compile_ops([self.operation('update_node', nodeId=self.node, expectedRevision=1,
                                                  changes=[{'op': 'replace', 'path': '/title', 'value': SECRET + '_failed'}])])
        prepared = prepare_apply(self.project, change)
        with patch.object(engine, 'write_file', side_effect=OSError('fixture failure')):
            result = self.apply(prepared)
        self.assertEqual(result['status'], 'rolled_back')
        self.purge()
        self.assert_no_payload()
        self.assertEqual(HistoryQuery(self.project).trace(change['id'])['executionStatus'], 'rolled_back')

    def test_os_metadata_files_are_ignored_but_unknown_files_name_the_path(self):
        for relative in ('model/nodes/.DS_Store', 'changes/Thumbs.db', 'transactions/desktop.ini',
                         'model/edges/._AppleDouble'):
            (self.project / relative).write_bytes(b'\x00\x01side file')
        self.purge()
        self.assert_no_payload()
        for relative in ('model/nodes/.DS_Store', 'changes/Thumbs.db', 'transactions/desktop.ini',
                         'model/edges/._AppleDouble'):
            self.assertEqual((self.project / relative).read_bytes(), b'\x00\x01side file', relative)
        (self.project / 'model/nodes/notes.txt').write_text('unknown')
        with self.assertRaises(ApplyError) as caught:
            prepare_node_deletion(self.project, self.other, permanent=True)
        self.assertEqual(caught.exception.code, 'INVALID_ERASURE')
        self.assertIn('model/nodes/notes.txt', str(caught.exception))
        self.assertIn('remove it', str(caught.exception))

    def test_unrelated_rollback_keeps_its_warnings_and_exact_journal_bytes(self):
        self.trash()  # Later journals never list the Node, so nothing in them names it.
        change = self.commit([self.operation('update_node', nodeId=self.other, expectedRevision=1,
                                             changes=[{'op': 'add', 'path': '/content/new', 'value': 42}])])
        rollback = prepare_rollback(self.project, change['id'], 'Undo unrelated fixture change')
        self.assertTrue(rollback['warnings'])
        self.apply(rollback)
        journals = {p.relative_to(self.project).as_posix(): p.read_bytes()
                    for p in list(self.project.glob('transactions/*/manifest.json')) +
                    list(self.project.glob('validations/*.json'))}
        rollback_journals = {k: v for k, v in journals.items()
                             if decode_json(v).get('changeSetId') == rollback['changeSet']['id']}
        self.assertEqual(len(rollback_journals), 2)
        prepared, _ = self.purge()
        touched = {f['path'] for f in prepared['files']}
        self.assertFalse(touched & set(rollback_journals))
        for path, raw in rollback_journals.items():
            self.assertEqual((self.project / path).read_bytes(), raw, path)
        trace = HistoryQuery(self.project).trace(rollback['changeSet']['id'])
        self.assertEqual(trace['transactions'][0]['warnings'], rollback['warnings'])
        self.assertNotIn('erasedNodeIds', self.read(next(k for k in rollback_journals if k.startswith('transactions/'))))
        # The erased Node's own creation transaction loses its prose; its warnings are gone.
        initial_manifest = next(self.read(p.relative_to(self.project).as_posix()) for p in self.project.glob('transactions/*/manifest.json')
                                if decode_json(p.read_bytes())['changeSetId'] == self.initial['id'])
        self.assertEqual(initial_manifest['erasedNodeIds'], [self.node])
        self.assertEqual(initial_manifest['request']['warnings'], [])
        # A live journal keeps every warning except the lines that name the erased Node.
        update_tx = next(p for p in self.project.glob('transactions/*/manifest.json')
                         if decode_json(p.read_bytes())['changeSetId'] == change['id'])
        kept = decode_json(update_tx.read_bytes())['request']['warnings']
        self.assertTrue(kept)
        self.assertFalse([w for w in kept if self.node in w])
        self.assert_no_payload()

    def test_context_only_reviews_survive_erasure_and_prepare_reports_the_blast_radius(self):
        created = self.commit([{'opId': 'op_hub', 'action': 'create_node', 'tempId': 'tmp:hub', 'basis': 'user_explicit',
                                'reason': 'Fixture creation',
                                'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'Hub',
                                         'content': {'description': 'Hub'}}}])
        hub = created['operations'][0]['targetId']
        self.commit([self.operation('link_nodes', **{'from': self.other, 'to': hub, 'type': 'depends_on'}),
                     {**self.operation('link_nodes', **{'from': self.other, 'to': self.node, 'type': 'depends_on'}),
                      'opId': 'op_link_target'}])
        source = self.commit([self.operation('update_node', nodeId=hub, expectedRevision=1,
                                             changes=[{'op': 'add', 'path': '/content/rule', 'value': 'hub rule'}])])

        def review(reason, previous=None):
            request = prepare_impact_review(self.project, source['id'], self.other)
            request['assessment'] = {
                'actor': {'kind': 'human', 'name': 'synthetic-test-human'}, 'disposition': 'no_change',
                'reason': reason, 'evidence': [{'reference': 'test:fixture', 'description': reason}],
                'followUpChangeSetIds': [],
                'validation': {'semantic': {'status': 'unverified', 'evidence': []},
                               'implementation': {'status': 'unverified', 'evidence': []}}}
            return record_impact_review(self.project, request)['record']
        first = review('Candidate keeps its responsibility')
        self.assertIn(self.node, [c['targetId'] for c in first['context'] if c['entity'] == 'node'])
        second = review(f'Checked against {self.node} wording: ' + SECRET)
        edge = next(e for e in ModelQuery(self.project).get_edges(self.node) if e['to'] == self.node)
        self.commit([self.operation('unlink_nodes', edgeId=edge['id'], expectedRevision=edge['revision'])])
        prepared = prepare_node_deletion(self.project, self.node, permanent=True)
        self.assertEqual(prepared['reviews'], {
            'deletedRecords': 1, 'retainedContextRecords': 1,
            'deletedScopes': [{'changeSetId': source['id'], 'nodeId': self.other}]})
        record_path = f"reviews/{source['id']}/{self.other}/{first['id']}.json"
        kept = (self.project / record_path).read_bytes()
        self.assertEqual(self.apply(prepared)['status'], 'applied')
        self.assert_no_payload()
        self.assertEqual((self.project / record_path).read_bytes(), kept)
        self.assertFalse((self.project / f"reviews/{source['id']}/{self.other}/{second['id']}.json").exists())
        item = get_impact_reviews(self.project, source['id'])['items'][0]
        self.assertEqual([r['id'] for r in item['records']], [first['id']])
        self.assertNotEqual(item['state'], 'erased_evidence')
        self.assertNotIn('permanent_erasure_removed_source_evidence', item['staleReasons'])
