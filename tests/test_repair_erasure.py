"""Permanent erasure across repair journals.

Each case copies tests/fixtures/minimal, journals real writes, breaks files outside Core, repairs them
through the real prepare/approve/apply, then erases a Node. A repaired file's before is matched by
the repair operation's targetId, never decoded; the erased Node's own repair item goes entirely,
another record's repair keeps its bytes. When the Node's id or key survives in bytes another
record's repair replaced, erasure refuses rather than break that repair's history: a readable
record by its structure (its own or a wrapped Node's id and key), other bytes by a byte search.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json

from test_repair_engine import DOM, DOM_PATH, RepairEngineCase
from inspan.core.apply_engine import ApplyError, check_model, load_manifest
from inspan.core.erasure import prepare_erasure
from inspan.core.history import HistoryQuery
from inspan.core.model_repair import check_repairs
from inspan.core.model_store import byte_hash, read_snapshot, transaction_index
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.repair_proposal import draft_repair_proposal
from inspan.core.repair_restore import prepare_restore


class RepairErasureCase(RepairEngineCase):
    def standalone(self, name):
        """A Node nothing references, so erasure needs no reassignment."""
        result = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': f'tmp:{name}',
                               'node': {'layer': 'L6', 'type': 'feature_specification', 'title': f'secret {name}',
                                        'content': {'description': f'UNIQUE_{name}_payload'}}})
        change = self.read(f'changes/{result["changeSetId"]}.json')
        node_id = change['operations'][0]['targetId']
        return node_id, f'model/nodes/{node_id}.json'

    def restore(self, *targets):
        prepared = prepare_restore(self.project, targets)
        return prepared, self.apply(prepared)

    def item(self, transaction_id, path):
        return next(i for i in load_manifest(self.project, transaction_id)['files'] if i['path'] == path)

    def erase(self, node_id):
        prepared = prepare_erasure(self.project, node_id)
        self.apply(prepared)
        return prepared

    def assert_history_reads(self, transaction_id):
        HistoryQuery(self.project).verify()
        return load_manifest(self.project, transaction_id)

    def all_bytes(self):
        return b''.join(p.read_bytes() for p in self.project.rglob('*') if p.is_file())


class ErasedRepairTests(RepairErasureCase):
    def test_a_truncated_then_repaired_node_is_erased_with_its_opaque_before(self):
        node_id, path = self.standalone('opaque')
        self.truncate(path)
        _, result = self.restore(path)
        tx = result['transactionId']
        self.assertIs(self.item(tx, path).get('beforeOpaque'), True)
        self.erase(node_id)
        manifest = self.assert_history_reads(tx)
        [item] = [i for i in manifest['files'] if i['path'] == path]
        self.assertEqual(item['erased'], {'entity': 'node', 'targetId': node_id, 'nodeId': node_id})
        self.assertNotIn('beforeOpaque', item)
        self.assertIsNone(item['before'])
        self.assertNotIn('repairs', manifest['request'])  # its only summary held the Node's values
        self.assertEqual([op['action'] for op in manifest['request']['changeSet']['operations']], ['erased'])
        self.assertNotIn(b'UNIQUE_opaque_payload', self.all_bytes())
        self.assertFalse((self.project / path).exists())
        self.assertEqual(check_repairs(self.project)['status'], 'ok')  # an erased Node is not missing

    def test_a_readable_broken_before_without_an_id_is_erased_too(self):
        node_id, path = self.standalone('noid')
        self.rewrite(path, lambda d: d.pop('id'))
        _, result = self.restore(path)
        self.assertNotIn('beforeOpaque', self.item(result['transactionId'], path))
        self.erase(node_id)
        manifest = self.assert_history_reads(result['transactionId'])
        self.assertIn('erased', next(i for i in manifest['files'] if i['path'] == path))
        self.assertNotIn(b'UNIQUE_noid_payload', self.all_bytes())

    def test_another_record_in_the_same_repair_keeps_its_bytes_and_chain(self):
        node_id, path = self.standalone('shared')
        self.truncate(path)
        self.truncate(DOM_PATH)
        prepared, result = self.restore(path, DOM_PATH)
        tx = result['transactionId']
        kept = self.item(tx, DOM_PATH)
        diff = HistoryQuery(self.project).diff(result['changeSetId'], entity='node', target_id=DOM)
        self.erase(node_id)
        manifest = self.assert_history_reads(tx)
        self.assertEqual(next(i for i in manifest['files'] if i['path'] == DOM_PATH), kept)  # opaque bytes as they were
        [op] = [op for op in manifest['request']['changeSet']['operations'] if op['action'] == 'repair']
        self.assertEqual((op['targetId'], op['path']), (DOM, DOM_PATH))
        self.assertEqual([r['path'] for r in manifest['request']['repairs']], [DOM_PATH])
        self.assertEqual(manifest['request']['repairs'][0],
                         next(r for r in prepared['repairs'] if r['path'] == DOM_PATH))
        index = transaction_index(self.project)
        self.assertEqual(len(index[tx]['files'][DOM_PATH]), 2)  # the repair's [before, after] stays indexed
        self.assertNotIn(path, index[tx]['files'])
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        query = HistoryQuery(self.project)
        self.assertEqual(query.diff(result['changeSetId'], entity='node', target_id=DOM), diff)
        self.assertIn(node_id, query.trace(result['changeSetId'])['changeSet']['erasedNodeIds'])
        # DOM keeps working: a later update chains after its repair.
        self.retitle(DOM, 'After erasure')
        self.assertEqual(check_repairs(self.project)['status'], 'ok')

    def test_an_unrelated_repair_journal_keeps_its_repair(self):
        node_id, _ = self.standalone('unrelated')
        self.truncate(DOM_PATH)
        prepared, result = self.restore(DOM_PATH)
        tx = result['transactionId']
        before = load_manifest(self.project, tx)
        journal = f'transactions/{tx}/manifest.json'
        raw = (self.project / journal).read_bytes()
        # Prepare lists only warnings about records the repair touches, so the journal never names the Node
        # and erasure leaves it byte for byte (there is no redaction to verify).
        self.assertNotIn(node_id.encode(), raw)
        self.erase(node_id)
        HistoryQuery(self.project).verify()
        self.assertEqual((self.project / journal).read_bytes(), raw)
        after = load_manifest(self.project, tx)
        self.assertEqual(next(i for i in after['files'] if i['path'] == DOM_PATH),
                         next(i for i in before['files'] if i['path'] == DOM_PATH))
        self.assertEqual(after['request']['changeSet'], before['request']['changeSet'])
        self.assertEqual(after['request']['repairs'], prepared['repairs'])

    def test_an_invalid_model_still_refuses_erasure(self):
        node_id, _ = self.standalone('invalid')
        self.truncate(DOM_PATH)
        self.restore(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.expect('INVALID_MODEL', prepare_erasure, self.project, node_id)


class CopiedIdentityTests(RepairErasureCase):
    def copy_into(self, source, target, change):
        """Overwrite `target` with `source`'s document changed by `change`, written as text."""
        document = self.read(source)
        change(document)
        (self.project / target).write_text(json.dumps(document, ensure_ascii=False, indent=2)[:-1], encoding='utf-8')

    def test_the_node_id_in_another_nodes_opaque_before_refuses(self):
        node_id, path = self.standalone('copied')
        _, other = self.standalone('holder')
        self.copy_into(path, other, lambda d: None)  # the copy is truncated: opaque, and it names node_id
        self.restore(other)
        before = read_snapshot(self.project)
        message = self.expect('UNSUPPORTED_OPERATION', prepare_erasure, self.project, node_id)
        self.assertIn(other, message)
        self.assertEqual(read_snapshot(self.project), before)

    def broken_copy(self, source, target, change):
        """Write `source`'s document changed by `change` over `target`, readable but broken; restore `target`."""
        document = self.read(source)
        change(document)
        (self.project / target).write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')
        self.restore(target)

    def test_prose_naming_the_node_in_another_nodes_readable_before_is_erased(self):
        # a readable record is judged by its structure; prose is not scanned, as in ordinary history.
        node_id, path = self.standalone('keyed')
        _, other = self.standalone('keyholder')
        key = self.read(path)['key']
        self.broken_copy(other, other, lambda d: (d.pop('title'), d['content'].update(note=key, also=node_id)))
        self.erase(node_id)
        self.assertEqual(check_repairs(self.project)['status'], 'ok')

    def test_the_node_key_as_another_nodes_key_field_refuses(self):
        node_id, path = self.standalone('keyed')
        _, other = self.standalone('keyholder')
        key = self.read(path)['key']
        self.broken_copy(other, other, lambda d: (d.pop('title'), d.update(key=key)))
        message = self.expect('UNSUPPORTED_OPERATION', prepare_erasure, self.project, node_id)
        self.assertIn("this Node's id or key", message)

    def test_a_node_copied_into_an_edge_file_refuses(self):
        node_id, path = self.standalone('edged')
        edge = f'model/edges/{self.edge}.json'
        self.broken_copy(path, edge, lambda d: None)
        message = self.expect('UNSUPPORTED_OPERATION', prepare_erasure, self.project, node_id)
        self.assertIn(edge, message)

    def test_a_readable_before_without_a_string_id_keeps_the_byte_search(self):
        node_id, _ = self.standalone('idless')
        _, other = self.standalone('idlessholder')
        self.broken_copy(other, other, lambda d: (d.pop('id'), d['content'].update(note=node_id)))
        message = self.expect('UNSUPPORTED_OPERATION', prepare_erasure, self.project, node_id)
        self.assertIn(other, message)

    def test_a_view_before_naming_the_node_is_a_reference_not_a_copy(self):
        node_id, _ = self.standalone('viewed')
        view = 'model/views/v_case_overview.json'
        document = self.read(view)
        document['sections'][0]['nodeIds'].append(node_id)
        self.propose({'opId': 'op_view', 'action': 'update_view', 'viewId': document['id'],
                      'expectedRevision': document['revision'],
                      'changes': [{'op': 'replace', 'path': '/sections', 'value': document['sections']}]})
        self.truncate(view)
        self.restore(view)
        restored = self.read(view)
        restored['sections'][0]['nodeIds'].remove(node_id)
        self.propose({'opId': 'op_view', 'action': 'update_view', 'viewId': restored['id'],
                      'expectedRevision': restored['revision'],
                      'changes': [{'op': 'replace', 'path': '/sections', 'value': restored['sections']}]})
        self.erase(node_id)  # the View's opaque before names the id only as a member
        self.assertEqual(check_repairs(self.project)['status'], 'ok')


class ErasedNeverRepairedTests(RepairErasureCase):
    """After erasure no route brings the Node back, whichever stage is asked."""

    def setUp(self):
        super().setUp()
        self.node, self.path = self.standalone('gone')
        self.truncate(self.path)
        self.restore(self.path)
        self.erase(self.node)
        (self.project / self.path).write_text('{', encoding='utf-8')

    def test_check_lists_both_routes_unavailable(self):
        [record] = [r for r in check_repairs(self.project)['records'] if r['path'] == self.path]
        reason = 'the Node was permanently erased'
        self.assertEqual(record['routes'], {'journal': {'available': False, 'reason': reason},
                                            'proposal': {'available': False, 'reason': reason}})
        self.assertNotIn('inspan repair ' + self.path, record['commands'])

    def test_restore_draft_and_engine_refuse(self):
        with self.assertRaises(ApplyError) as caught:
            prepare_restore(self.project, [self.path])
        self.assertEqual({t['target']: t['problem'] for t in caught.exception.targets}, {self.path: 'erased'})
        with self.assertRaises(ApplyError):
            draft_repair_proposal(self.project, [self.path])
        data = {'schemaVersion': '0.0.1', 'id': self.node, 'key': 'FEAT-900', 'layer': 'L6',
                'type': 'feature_specification', 'title': 'back', 'lifecycle': 'draft', 'revision': 1,
                'content': {'description': 'back'}}
        op = {'id': 'op_repair_001', 'entity': 'node', 'action': 'repair', 'targetId': self.node, 'path': self.path,
              'beforeFileHash': byte_hash((self.project / self.path).read_bytes()), 'source': 'proposal',
              'replacesTransactionId': None, 'data': data}
        self.expect('PERMANENTLY_ERASED', self.prepare, op)

    def test_a_replace_proposal_is_refused(self):
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_erased_replace',
                    'status': 'ready', 'summary': 'Bring back an erased Node', 'questions': [],
                    'operations': [{'opId': 'op_replace', 'action': 'replace_node', 'path': self.path,
                                    'baseFileHash': byte_hash((self.project / self.path).read_bytes()),
                                    'basis': 'user_explicit', 'reason': 'test',
                                    'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'back',
                                             'content': {'description': 'back'}}}]}
        with self.assertRaises(CompileError) as caught:
            compile_proposal(proposal, self.project)
        self.assertIn('erased', str(caught.exception))

    def test_erasure_again_is_refused(self):
        (self.project / self.path).unlink()
        check_model(read_snapshot(self.project))
        self.expect('PERMANENTLY_ERASED', prepare_erasure, self.project, self.node)

