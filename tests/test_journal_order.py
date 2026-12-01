"""Journal order: which committed write of a path is its last. See docs/repair.md.

Each case copies tests/fixtures/minimal and journals real writes. Committed writes are ordered by the
manifest createdAt (microsecond-precise), then the transaction id; a write records no predecessor, so an
edit outside Core changes nothing in the journal. Two writes from the same bytes (a fork) leave the path
ambiguous until a later write.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from project_support import MINIMAL
from test_repair_engine import DOM, DOM_PATH, RepairEngineCase, SimulatedCrash, fork
from inspan.core import apply_engine as engine
from inspan.core import model_repair
from inspan.core.apply_engine import ApplyError, apply_changeset, load_manifest, recover_transaction, validate_contract
from inspan.core.history import HistoryQuery
from inspan.core.model_store import pending_transactions, time_order, transaction_index
from inspan.core.rollback import prepare_rollback


class OrderCase(RepairEngineCase):
    def edit_outside(self, path, title='Edited outside Core'):
        self.rewrite(path, lambda d: d.update(title=title))

    def manifest_item(self, transaction_id, path):
        manifest = load_manifest(self.project, transaction_id)
        return manifest, next(i for i in manifest['files'] if i['path'] == path)

    def head(self, path):
        writes, _ = model_repair.journal_writes(transaction_index(self.project))
        return model_repair.journal_head(writes[path])

    def prepare_retitle(self, node_id, title):
        from inspan.core.proposal_compiler import compile_proposal
        import uuid
        node = self.read(f'model/nodes/{node_id}.json')
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                    'status': 'ready', 'summary': 'Order fixture', 'questions': [],
                    'operations': [{'opId': 'op_retitle', 'action': 'update_node', 'nodeId': node_id,
                                    'expectedRevision': node['revision'], 'basis': 'user_explicit', 'reason': 'Order fixture',
                                    'changes': [{'op': 'replace', 'path': '/title', 'value': title}]}]}
        change, _ = compile_proposal(proposal, self.project)
        return engine.prepare_apply(self.project, change)


class OrderTests(OrderCase):
    def test_writes_within_one_second_keep_their_order(self):
        results = [self.retitle(DOM, f'Title {n}') for n in range(3)]
        created = [load_manifest(self.project, r['transactionId'])['createdAt'] for r in results]
        self.assertEqual(sorted(created, key=lambda at: time_order(at, '')), created)
        kind, heads = self.head(DOM_PATH)
        self.assertEqual((kind, heads[0][0]), ('head', results[-1]['transactionId']))

    def test_a_write_over_an_outside_edit_records_nothing_of_it(self):
        self.edit_outside(DOM_PATH)
        result = self.retitle(DOM, 'Reworded')
        manifest, item = self.manifest_item(result['transactionId'], DOM_PATH)
        self.assertNotIn('follows', item)
        self.assertFalse(any('outside Core' in w for w in manifest['request']['warnings']))
        self.assertEqual(self.head(DOM_PATH)[1][0][0], result['transactionId'])

    def test_an_older_version_put_back_by_hand_then_written_reads_as_a_fork(self):
        _, third = fork(self.project, DOM_PATH, lambda: self.retitle(DOM, 'Reworded'), lambda: self.retitle(DOM, 'Third'))
        kind, heads = self.head(DOM_PATH)
        self.assertEqual(kind, 'ambiguous')
        self.assertIn(third['transactionId'], [w[0] for w in heads])
        later = self.retitle(DOM, 'Later')
        kind, heads = self.head(DOM_PATH)
        self.assertEqual((kind, heads[0][0]), ('head', later['transactionId']))

    def test_an_interrupted_write_recovers_and_only_committed_writes_count(self):
        self.edit_outside(DOM_PATH)
        edited = (self.project / DOM_PATH).read_bytes()
        prepared = self.prepare_retitle(DOM, 'Reworded')
        write = engine.write_file

        def crash(*args):
            write(*args)
            raise SimulatedCrash()
        with patch.object(engine, 'write_file', crash), self.assertRaises(SimulatedCrash):
            apply_changeset(self.project, prepared, self.approval(prepared))
        transaction_id = pending_transactions(self.project)[0]
        self.assertEqual(recover_transaction(self.project, transaction_id)['status'], 'rolled_back')
        self.assertEqual((self.project / DOM_PATH).read_bytes(), edited)
        self.assertEqual(self.head(DOM_PATH)[1][0][0], self.first_tx)

    def test_a_manifest_item_names_no_predecessor(self):
        result = self.retitle(DOM, 'Reworded')
        manifest = load_manifest(self.project, result['transactionId'])
        linked = deepcopy(manifest)
        next(i for i in linked['files'] if i['path'] == DOM_PATH)['follows'] = [self.first_tx]
        with self.assertRaises(ApplyError):
            validate_contract(linked, 'transaction.schema.json')


class RollbackOrderTests(OrderCase):
    def test_a_write_over_an_outside_edit_rolls_back_to_the_edited_bytes(self):
        self.edit_outside(DOM_PATH)
        edited = self.read(DOM_PATH)
        result = self.retitle(DOM, 'Reworded')
        self.assertTrue(HistoryQuery(self.project).trace(result['changeSetId'])['rollbackAvailable'])
        self.apply(prepare_rollback(self.project, result['changeSetId'], 'undo the retitle'))
        self.assertEqual(self.read(DOM_PATH)['title'], edited['title'])


class RepairShapeTests(unittest.TestCase):
    def test_repair_operations_in_a_changeset_keep_their_shapes(self):
        from inspan.core.proposal_compiler import CompileError, validate_entity
        base = {'schemaVersion': '0.0.1', 'id': 'chg_links_001', 'status': 'planned',
                'trigger': {'entity': 'external', 'targetId': 'repair', 'reason': 'repair'},
                'impacts': [], 'approval': {'status': 'pending'}, 'validation': {'status': 'unverified'},
                'createdAt': '2026-11-07T00:00:00Z'}
        discard = {'id': 'op_discard', 'entity': 'node', 'action': 'repair', 'targetId': 'copy of n_dom_002',
                   'path': 'model/nodes/copy of n_dom_002.json', 'beforeFileHash': 'a' * 64, 'source': 'discard',
                   'replacesTransactionId': None}
        trash = {'id': 'op_trash', 'entity': 'trash', 'action': 'repair', 'targetId': 't_entry_001',
                 'path': 'trash/nodes/t_entry_001.json', 'beforeFileHash': 'a' * 64, 'source': 'journal',
                 'sourceTransactionId': 'tx_' + 'a' * 32, 'replacesTransactionId': 'tx_' + 'a' * 32, 'data': {}}
        node = {'id': 'op_node', 'entity': 'node', 'action': 'repair', 'targetId': 'n_dom_002',
                'path': 'model/nodes/n_dom_002.json', 'beforeFileHash': 'a' * 64, 'source': 'proposal',
                'replacesTransactionId': None, 'data': {}}
        for op in (discard, trash, node):
            validate_entity(dict(base, operations=[op]), 'changeset.schema.json')
        refused = [[dict(discard, data={})], [dict(trash, path='trash/nodes/x.json')],
                   [dict(discard, path='model/artifacts/a_x.json', entity='artifact')]]
        for operations in refused:
            with self.subTest(operations=operations), self.assertRaises(CompileError):
                validate_entity(dict(base, operations=operations), 'changeset.schema.json')

    def test_the_engine_judges_artifact_repairs(self):
        project = Path(tempfile.mkdtemp(prefix='inspan-links-'))
        self.addCleanup(shutil.rmtree, project)
        shutil.copytree(MINIMAL, project / '.inspan')
        change = {'schemaVersion': '0.0.1', 'id': 'chg_links_002', 'status': 'planned',
                  'trigger': {'entity': 'external', 'targetId': 'repair', 'reason': 'repair'},
                  'operations': [{'id': 'op_artifact', 'entity': 'artifact', 'action': 'repair', 'targetId': 'a_x_001',
                                  'path': 'model/artifacts/a_x_001.json', 'beforeFileHash': 'a' * 64,
                                  'source': 'journal', 'sourceTransactionId': 'tx_' + 'a' * 32,
                                  'replacesTransactionId': 'tx_' + 'a' * 32, 'data': {}}],
                  'impacts': [], 'approval': {'status': 'pending'}, 'validation': {'status': 'unverified'},
                  'createdAt': '2026-11-07T00:00:00Z'}
        with self.assertRaises(ApplyError) as caught:
            engine.prepare_apply(project / '.inspan', change)
        self.assertEqual(caught.exception.code, 'PRECONDITION_CONFLICT')  # supported since limit (d): the file is absent

    def test_a_discard_proposal_is_valid_and_another_version_is_not(self):
        from inspan.core.query import bundled_schema
        from inspan.core.validate_proposal import validate_proposal
        schema = bundled_schema('proposal')
        self.assertIn('discardNode', schema['$defs'])
        discard = {'opId': 'op_discard', 'action': 'discard_node', 'reason': 'r', 'basis': 'user_explicit',
                   'path': 'model/nodes/copy.json', 'baseFileHash': 'a' * 64}
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_xyz',
                    'status': 'ready', 'summary': 's', 'questions': [], 'operations': [discard]}
        self.assertEqual(validate_proposal(proposal), [])
        errors = validate_proposal(dict(proposal, schemaVersion='0.11.0'))
        self.assertEqual(errors, ["schema ['schemaVersion']: '0.0.1' was expected"])


if __name__ == '__main__':
    unittest.main()
