"""The derived transaction index: regenerable, never the only source, never a failure cause.

`cache/transactions-index.json` lets the gate, prepare, ID reservation and history
listing skip re-reading terminal journals whose size and mtime are unchanged. The
contracts stay: a corrupt or missing index falls back to the full scan, a journal that
an operation actually uses is still loaded and checked in full, and journal headers
are re-read whenever their bytes changed. All stores are temporary copies.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from test_apply_engine import ProjectCase, ROOT, engine
from inspan.core import model_store
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction
from inspan.core.query import ModelQuery
from inspan.core.history import HistoryQuery
from inspan.core.model_store import (
    INDEX_PATH, RecoveryRequiredError, StoreError, decode_json, encode_json, pending_transactions, transaction_index,
)
from inspan.core.node_trash import reserved_node_ids
from inspan.core.proposal_compiler import compile_proposal



class IndexCase(ProjectCase):
    def setUp(self):
        super().setUp()
        (self.project / 'cache').mkdir()  # `inspan init` creates it; the index is only kept there
        self.index_path = self.project / INDEX_PATH

    def index(self):
        return decode_json(self.index_path.read_bytes())['transactions']

    def create_proposal(self, name):
        return {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_index_{name}',
            'status': 'ready', 'summary': 'Index fixture', 'questions': [],
            'operations': [{'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:' + name,
                            'basis': 'user_explicit', 'reason': 'Index fixture',
                            'node': {'layer': 'L6', 'type': 'feature_specification', 'title': name,
                                     'content': {'description': name}}}],
        }

    def record(self, name):
        self.autonomous()
        change, _ = compile_proposal(self.create_proposal(name), self.project)
        result = apply_changeset(self.project, prepare_apply(self.project, change))
        self.assertEqual(result['status'], 'applied')
        return result['transactionId'], change

    def committed(self):
        items = HistoryQuery(self.project).list_changes()['items']
        return sum(item['executionStatus'] == 'committed' for item in items)

    def manifest_reads(self, function):
        """Manifest files read in full while `function` runs."""
        reads = []
        original = Path.read_bytes

        def counting(path):
            if path.name == 'manifest.json':
                reads.append(path.parent.name)
            return original(path)
        with patch.object(Path, 'read_bytes', counting):
            result = function()
        return reads, result


class IndexContractTests(IndexCase):
    def test_commit_refreshes_the_index_and_later_gates_read_no_terminal_manifest(self):
        tx, change = self.record('one')
        entry = self.index()[tx]
        self.assertEqual((entry['status'], entry['changeSetId']), ('committed', change['id']))
        self.assertEqual(set(entry) >= {'createdAt', 'requestHash', 'targetIds', 'size', 'mtime_ns', 'files'}, True)
        self.assertEqual(entry['targetIds'], {'node': [change['operations'][0]['targetId']]})
        reads, _ = self.manifest_reads(lambda: ModelQuery(self.project))
        self.assertEqual(reads, [])
        reads, reserved = self.manifest_reads(lambda: reserved_node_ids(self.project))
        self.assertEqual(reads, [])
        self.assertIn(change['operations'][0]['targetId'], reserved)
        reads, listing = self.manifest_reads(lambda: HistoryQuery(self.project).list_changes())
        self.assertEqual(reads, [])
        self.assertEqual(listing['items'][0]['transactions'][0]['transactionId'], tx)
        # The committed journal still blocks a replay of the same ChangeSet.
        self.expect_error('DUPLICATE_CHANGESET', prepare_apply, self.project, change)

    def test_deleted_or_corrupt_index_is_rebuilt_from_the_journals(self):
        tx, change = self.record('one')
        for damage in (lambda: self.index_path.unlink(), lambda: self.index_path.write_bytes(b'{"kind": "other"}'),
                       lambda: self.index_path.write_bytes(b'not json')):
            with self.subTest(damage=damage.__code__.co_firstlineno):
                damage()
                reads, pending = self.manifest_reads(lambda: pending_transactions(self.project))
                self.assertEqual((reads, pending), ([tx], []))  # no gate: pending_transactions never writes
                self.assertFalse(self.index_path.exists() and b'"transactions"' in self.index_path.read_bytes()
                                 and tx in self.index())
                with model_store.project_access(self.project):
                    pass
                self.assertIn(tx, self.index())
                self.assertIn(change['operations'][0]['targetId'], reserved_node_ids(self.project))

    def test_changed_manifest_bytes_are_re_read_and_a_bad_header_still_blocks_the_gate(self):
        tx, _ = self.record('one')
        path = self.project / f'transactions/{tx}/manifest.json'
        manifest = decode_json(path.read_bytes())
        stamp = manifest['createdAt']
        manifest['createdAt'] = stamp[:-2] + ('1' if stamp[-2] == '0' else '0') + 'Z'  # same size, no checksum update
        path.write_bytes(encode_json(manifest))
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))  # 1 s resolution filesystems
        # The gate reads status and transactionId only; the checksum is checked where the journal is used.
        ModelQuery(self.project)
        entry = decode_json(self.index_path.read_bytes())['transactions'][tx]
        self.assertEqual((entry['createdAt'], entry['mtime_ns']), (manifest['createdAt'], path.stat().st_mtime_ns))
        with self.assertRaisesRegex(engine.ApplyError, 'manifest checksum mismatch'):
            engine.load_manifest(self.project, tx)
        for field, value in (('status', 'unknown'), ('transactionId', 'tx_' + 'f' * 32)):
            with self.subTest(field=field):
                path.write_bytes(encode_json(dict(manifest, **{field: value})))
                with self.assertRaisesRegex(RecoveryRequiredError, tx):
                    ModelQuery(self.project)

    def test_index_entry_missing_a_key_is_re_read_instead_of_being_served(self):
        tx, change = self.record('one')
        index = decode_json(self.index_path.read_bytes())
        for key in ('changeSetId', 'targetIds', 'requestHash', 'files', 'size'):
            broken = decode_json(self.index_path.read_bytes())
            broken['transactions'][tx] = {k: v for k, v in index['transactions'][tx].items() if k != key}
            self.index_path.write_bytes(encode_json(broken))
            self.assertEqual(HistoryQuery(self.project).list_changes()['items'][0]['changeSetId'], change['id'])
            node_ids = {op['targetId'] for op in change['operations'] if op['entity'] == 'node'}
            self.assertTrue(node_ids and node_ids <= reserved_node_ids(self.project))
            repaired = decode_json(self.index_path.read_bytes())
            self.assertEqual(repaired['transactions'][tx]['changeSetId'], change['id'])

    def test_tampered_committed_manifest_is_still_caught_where_it_is_used(self):
        tx, change = self.record('one')
        path = self.project / f'transactions/{tx}/manifest.json'
        manifest = decode_json(path.read_bytes())
        manifest['files'][0]['afterHash'] = '0' * 64
        path.write_bytes(encode_json(manifest))
        self.assertEqual(pending_transactions(self.project), [])  # the header is valid
        query = HistoryQuery(self.project)
        self.assertEqual(query.list_changes()['items'][0]['executionStatus'], 'committed')
        with self.assertRaisesRegex(ValueError, f'manifest checksum mismatch.*{tx}/manifest.json'):
            query.committed_snapshot(change['id'])
        # Preparing unrelated work no longer depends on every old journal validating...
        self.autonomous()
        other, _ = compile_proposal(self.create_proposal('two'), self.project)
        self.assertEqual(prepare_apply(self.project, other)['changeSet']['id'], other['id'])
        # ...but a manifest the index cannot summarize is loaded in full and named.
        manifest['request'].pop('changeSet')
        manifest['manifestHash'] = model_store.manifest_checksum(manifest)
        path.write_bytes(encode_json(manifest))
        error = self.expect_error('INVALID_TRANSACTION', prepare_apply, self.project, other)
        self.assertIn(f'transactions/{tx}/manifest.json', str(error))

    def test_unwritable_index_never_fails_the_operation(self):
        tx, change = self.record('one')
        self.index_path.unlink()
        original = model_store.atomic_write

        def refuse_index(path, data):
            if Path(path).name == self.index_path.name:
                raise OSError('read-only cache')
            return original(path, data)
        with patch.object(model_store, 'atomic_write', refuse_index):
            with self.assertLogs('inspan.core.model_store', level='WARNING') as logs:
                with model_store.project_access(self.project):
                    pass
            self.assertTrue(any('transaction index was not written' in line for line in logs.output))
            self.assertIn(change['operations'][0]['targetId'], reserved_node_ids(self.project))
            self.record('two')  # commits still succeed; only the derived file is skipped
            self.assertEqual(self.committed(), 2)
            self.assertFalse(self.index_path.exists())
        for derived in (self.project / 'cache').iterdir():
            derived.unlink()
        (self.project / 'cache').rmdir()
        with model_store.project_access(self.project):
            pass
        self.assertFalse(self.index_path.exists())  # no cache/ area: nothing is kept, nothing is logged
        self.assertEqual(self.committed(), 2)

    def test_recovery_refreshes_the_index_and_interrupted_journals_are_always_re_read(self):
        tx = self.crash_after(self.prepare(), 2)
        self.assertEqual(pending_transactions(self.project), [tx])
        with self.assertRaises(RecoveryRequiredError):
            ModelQuery(self.project)
        self.assertEqual(self.index()[tx]['status'], 'applying')
        self.assertEqual(recover_transaction(self.project, tx)['status'], 'rolled_back')
        self.assertEqual(self.index()[tx]['status'], 'rolled_back')
        reads, _ = self.manifest_reads(lambda: ModelQuery(self.project))
        self.assertEqual(reads, [])


if __name__ == '__main__':
    unittest.main()
