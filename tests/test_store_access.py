"""Shared read gate, bounded waits, and non-journal entries in transactions/ on real temporary stores.

Two readers may hold the gate together; a writer is exclusive. OS side files in
transactions/ never block access. A second real process competes for the gate.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch
from fs_support import symlink_or_skip

from test_apply_engine import ProjectCase, ROOT
from test_node_deletion import DeletionCase
from inspan.core import erasure
from inspan.core import model_store
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction
from inspan.report.design_quality import inspect_quality
from inspan.core.history import HistoryQuery
from inspan.core.validate_proposal import check_proposal
from inspan.core.query import ModelQuery
from inspan.core.model_store import (TX_NAME, RecoveryRequiredError, StoreBusyError, StoreError, encode_json,
                         pending_transactions, project_access, set_default_wait)
from inspan.core.validate import validate_project

CLI = [os.environ["INSPAN_TEST_CLI"]] if os.environ.get("INSPAN_TEST_CLI") else [
    sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan',
]
HOLDER = '''
import sys
sys.path.insert(0, sys.argv[1])
from inspan.core.model_store import project_access
with project_access(sys.argv[2], mode=sys.argv[3]):
    print("held", flush=True)
    sys.stdin.readline()
'''


class ForeignEntryTests(ProjectCase):
    def test_os_and_user_files_in_transactions_do_not_block_access(self):
        self.apply()
        committed = [p.name for p in (self.project / 'transactions').iterdir() if TX_NAME.fullmatch(p.name)]
        for name in ('.DS_Store', 'README.md', 'Thumbs.db'):
            (self.project / 'transactions' / name).write_bytes(b'not a journal')
        self.assertEqual(pending_transactions(self.project), [])
        self.assertEqual(len(ModelQuery(self.project).nodes), 6)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(recover_transaction(self.project, committed[0])['status'], 'applied')
        for name in ('.DS_Store', 'README.md', 'Thumbs.db'):
            self.assertEqual((self.project / 'transactions' / name).read_bytes(), b'not a journal')

    def test_transaction_named_file_or_symlink_still_requires_recovery(self):
        fake = 'tx_' + '0' * 32
        (self.project / 'transactions').mkdir()
        (self.project / 'transactions' / fake).write_bytes(b'')
        with self.assertRaisesRegex(RecoveryRequiredError, fake):
            ModelQuery(self.project)
        (self.project / 'transactions' / fake).unlink()
        symlink_or_skip(self, self.project / 'transactions' / fake, self.project / 'model', target_is_directory=True)
        with self.assertRaisesRegex(RecoveryRequiredError, fake):
            ModelQuery(self.project)


class SharedGateTests(ProjectCase):
    def hold(self, mode):
        """Hold the gate on another thread until the returned event is set."""
        entered, release, failure = threading.Event(), threading.Event(), []

        def run():
            try:
                with project_access(self.project, mode=mode):
                    entered.set()
                    release.wait(30)
            except Exception as exc:  # pragma: no cover - reported by the assertion below
                failure.append(exc)
                entered.set()
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 30)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(30))
        self.assertEqual(failure, [])
        return release

    def test_readers_share_the_gate_and_a_writer_waits_for_them(self):
        release = self.hold('read')
        with project_access(self.project, mode='read') as root:
            self.assertEqual(root, self.project.resolve())
        with self.assertRaises(StoreBusyError):
            with project_access(self.project):
                pass
        started = time.monotonic()
        with self.assertRaisesRegex(StoreBusyError, '--wait'):
            with project_access(self.project, wait=0.3):
                pass
        self.assertGreaterEqual(time.monotonic() - started, 0.25)
        threading.Timer(0.3, release.set).start()
        started = time.monotonic()
        with project_access(self.project, wait=10):
            self.assertGreaterEqual(time.monotonic() - started, 0.2)
        self.assertEqual(self.apply()['status'], 'applied')

    def test_query_apis_use_the_shared_gate_and_writes_stay_exclusive(self):
        # Every read-only Core API must run while another reader holds the gate (a GUI or a
        # second AI session querying in parallel); a write still reports STORE_BUSY.
        changeset = self.compile()
        nodes = len(ModelQuery(self.project).nodes)
        self.hold('read')
        self.assertEqual(len(ModelQuery(self.project).nodes), nodes)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertIn('chg_0042', [item['changeSetId'] for item in HistoryQuery(self.project).list_changes()['items']])
        self.assertEqual(inspect_quality(self.project)['status'], 'reported')
        self.assertEqual(check_proposal(self.proposal, self.project)['errors'], [])
        with self.assertRaises(StoreBusyError):
            prepare_apply(self.project, changeset)

    def test_writer_blocks_readers_and_the_process_default_wait_applies(self):
        release = self.hold('write')
        with self.assertRaises(StoreBusyError):
            with project_access(self.project, mode='read'):
                pass
        set_default_wait(10)
        self.addCleanup(set_default_wait, 0.0)
        threading.Timer(0.3, release.set).start()
        with project_access(self.project, mode='read') as root:
            self.assertEqual(root, self.project.resolve())

    def test_reentrancy_and_recovery_barrier(self):
        with project_access(self.project):
            with project_access(self.project, mode='read'):
                with project_access(self.project):
                    pass
        with project_access(self.project, mode='read'):
            with project_access(self.project, mode='read'):
                pass
            with self.assertRaisesRegex(StoreError, 'upgrade'):
                with project_access(self.project):
                    pass
        with self.assertRaisesRegex(StoreError, 'mode'):
            with project_access(self.project, mode='shared'):
                pass
        self.crash_after(self.prepare(), 1)
        with self.assertRaises(RecoveryRequiredError):
            with project_access(self.project, mode='read'):
                pass
        with project_access(self.project, mode='read', recovery=True):
            pass


class NestedBarrierTests(ProjectCase):
    def test_nested_access_reuses_the_barrier_its_enclosing_access_passed(self):
        self.apply()
        calls = []
        original = model_store.pending_transactions

        def count(*args, **kwargs):
            calls.append(1)
            return original(*args, **kwargs)
        with patch.object(model_store, 'pending_transactions', count):
            with project_access(self.project):
                for _ in range(5):
                    with project_access(self.project, mode='read'):
                        ModelQuery(self.project)
            self.assertEqual(len(calls), 1)
            # Leaving the gate forgets the barrier; the next access checks again.
            ModelQuery(self.project)
            self.assertEqual(len(calls), 2)

    def test_a_recovery_holder_does_not_let_nested_reads_past_the_barrier(self):
        self.crash_after(self.prepare(), 1)
        with project_access(self.project, recovery=True):
            with self.assertRaises(RecoveryRequiredError):
                ModelQuery(self.project)
        with self.assertRaises(RecoveryRequiredError):
            ModelQuery(self.project)


class PendingErasureCacheTests(DeletionCase):
    def test_committed_receipts_are_validated_once_per_byte_content(self):
        self.purge()
        erasure._verified_events.clear()
        with patch.object(erasure, '_load_event', wraps=erasure._load_event) as spy:
            self.assertEqual(erasure.pending_erasures(self.project), [])
            self.assertEqual(erasure.pending_erasures(self.project), [])
            self.assertEqual(spy.call_count, 1)
            path = next(self.project.glob('erasures/events/*.json'))
            event = json.loads(path.read_bytes())
            path.write_bytes((json.dumps(event, ensure_ascii=False, sort_keys=True, indent=4) + '\n').encode('utf-8'))
            self.assertEqual(erasure.pending_erasures(self.project), [])
            self.assertEqual(spy.call_count, 2)
            event['status'] = 'applying'
            path.write_bytes(encode_json(event))
            with self.assertRaises(ValueError):
                erasure.pending_erasures(self.project)  # Tampering is never trusted from the cache.
            self.assertEqual(spy.call_count, 3)


class TwoProcessTests(ProjectCase):
    def holder(self, mode='write'):
        process = subprocess.Popen([sys.executable, '-c', HOLDER, str(ROOT / 'src'), str(self.project), mode],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.wait, 30)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.stdin.close)
        self.assertEqual(process.stdout.readline().strip(), 'held')
        return process

    def test_real_apply_is_busy_then_succeeds_with_wait_after_release(self):
        prepared = self.prepare()
        prepared_path = Path(self.temp.name) / 'prepared.json'
        prepared_path.write_bytes(encode_json(prepared))
        approval_path = Path(self.temp.name) / 'approval.json'
        approval_path.write_bytes(encode_json(self.approve(prepared)))
        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        command = [*CLI, '--project', str(self.project), 'apply', str(prepared_path), '--approval', str(approval_path)]
        before, journals = self.snapshot(), set(self.project.glob('transactions/*'))
        holder = self.holder()
        busy = subprocess.run(command, env=env, capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(busy.returncode, 75, busy.stdout + busy.stderr)
        self.assertEqual(json.loads(busy.stderr)['error']['code'], 'STORE_BUSY')
        waiting = subprocess.Popen([*CLI, '--wait', '30', *command[len(CLI):]], env=env,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8')
        time.sleep(0.5)
        self.assertIsNone(waiting.poll())
        self.assertEqual(self.snapshot(), before)
        holder.stdin.write('\n')
        holder.stdin.flush()
        stdout, stderr = waiting.communicate(timeout=60)
        self.assertEqual(waiting.returncode, 0, stdout + stderr)
        self.assertEqual(json.loads(stdout)['status'], 'applied')
        self.assertEqual(len(set(self.project.glob('transactions/*')) - journals), 1)
        self.assertNotEqual(self.snapshot(), before)

    def test_two_real_readers_overlap_while_a_writer_is_refused(self):
        prepared = self.prepare()
        holder = self.holder('read')
        with project_access(self.project, mode='read') as root:
            self.assertEqual(root, self.project.resolve())
        with self.assertRaises(StoreBusyError):
            apply_changeset(self.project, prepared, self.approve(prepared))
        holder.stdin.write('\n')
        holder.stdin.flush()
        self.assertEqual(holder.wait(30), 0)
        self.assertEqual(self.apply(prepared)['status'], 'applied')


if __name__ == '__main__':
    import unittest
    unittest.main()
