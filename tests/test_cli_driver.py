"""What a driver (an orchestrator or a loop) branches on, through the real CLI on temporary copies of the minimal fixture.

The error envelope's `action` and `retryable`, the journals a recovery error names (`txIds`, `erasureIds`, `nextArgv`),
`exitCode` on driver results and on stderr (never on saved documents such as get or prepare), and the idempotent
retry of `change` (`already_applied`, PROPOSAL_ID_REUSED, the COMPILE_ERROR of a record without proposalHash).
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_apply_engine import ROOT, SimulatedCrash
from test_store_access import HOLDER
from inspan.core import apply_engine as engine
from inspan.core import erasure
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.model_store import decode_json, encode_json, pending_transactions
from inspan.core.node_trash import prepare_node_deletion
from inspan.core.proposal_compiler import compile_proposal
from project_support import MINIMAL_PROPOSALS, minimal_project

CLI = [os.environ["INSPAN_TEST_CLI"]] if os.environ.get("INSPAN_TEST_CLI") else [
    sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan',
]
APPROVAL = {'status': 'approved', 'approvedBy': 'test-human', 'approvedAt': '2026-10-20T12:00:00Z'}


def retry_proposal(proposal_id='prop_driver_retry_001', text='상태 전이를 검증하고 기록한다.'):
    """An L6 (autonomous) update that `change` applies without approval."""
    return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready',
            'summary': 'Describe the transition check.', 'sourceRefs': ['test'], 'assumptions': [], 'questions': [],
            'operations': [{'opId': 'op_desc', 'action': 'update_node', 'reason': 'clarify', 'basis': 'user_explicit',
                            'nodeId': 'n_feat_012', 'expectedRevision': 1,
                            'changes': [{'op': 'replace', 'path': '/content/description', 'value': text}]}]}


class DriverCase(unittest.TestCase):
    def setUp(self):
        self.project = minimal_project(self)
        self.app = self.project.parent

    def run_cli(self, *args, code=0, project=True):
        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        where = ['--project', str(self.project)] if project else []
        result = subprocess.run([*CLI, *where, *map(str, args)], cwd=self.app, env=env,
                                text=True, encoding='utf-8', capture_output=True, timeout=60)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return result

    def error(self, *args, code=2):
        result = self.run_cli(*args, code=code)
        lines = [line for line in result.stderr.splitlines() if line.startswith('{"error"')]
        self.assertEqual(len(lines), 1, result.stderr)
        envelope = json.loads(lines[0])
        self.assertEqual(envelope['exitCode'], code)
        self.assertEqual(list(envelope), ['error', 'exitCode'])
        self.assertEqual(list(envelope['error'])[:4], ['code', 'message', 'action', 'retryable'])
        return envelope['error']

    def save(self, name, value):
        path = self.app / name
        path.write_bytes(encode_json(value))
        return path

    def files(self):
        return sorted(p.relative_to(self.app).as_posix() for p in self.app.rglob('*') if p.is_file())


class ErrorEnvelopeTests(DriverCase):
    def test_a_busy_store_says_retry(self):
        process = subprocess.Popen([sys.executable, '-c', HOLDER, str(ROOT / 'src'), str(self.project), 'write'],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.wait, 30)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.stdin.close)
        self.assertEqual(process.stdout.readline().strip(), 'held')
        error = self.error('--wait', '0', 'validate', code=75)
        self.assertEqual((error['code'], error['action'], error['retryable']), ('STORE_BUSY', 'retry', True))

    def crash_prepared(self, root):
        """Leave a `prepared` transaction manifest (a crash at the write-ahead boundary); its ID."""
        changeset = compile_proposal(retry_proposal(), root)[0]
        prepared = prepare_apply(root, changeset)
        save = engine.save_manifest

        def crash(project, manifest):
            save(project, manifest)
            if manifest['status'] == 'prepared':
                raise SimulatedCrash()
        with patch.object(engine, 'save_manifest', crash), self.assertRaises(SimulatedCrash):
            apply_changeset(root, prepared, None)
        return pending_transactions(root)[0]

    def test_recovery_required_names_the_transaction_and_the_recover_line(self):
        tx = self.crash_prepared(self.project)
        error = self.error('validate')
        self.assertEqual((error['code'], error['action'], error['retryable']), ('RECOVERY_REQUIRED', 'recover', False))
        self.assertEqual((error['txIds'], error['erasureIds'], error['nextArgv']), ([tx], [], [['inspan', 'recover', tx]]))

    def test_recover_without_an_id_recovers_the_one_pending_transaction_or_says_nothing_is_pending(self):
        nothing = json.loads(self.run_cli('recover').stdout)
        self.assertEqual((nothing['status'], nothing['transactionIds'], nothing['exitCode']),
                         ('nothing_to_recover', [], 0))
        tx = self.crash_prepared(self.project)
        recovered = json.loads(self.run_cli('recover').stdout)
        self.assertEqual(recovered['transactionId'], tx)
        self.assertEqual(pending_transactions(self.project), [])
        self.run_cli('validate')

    def test_recover_without_an_id_reports_an_unreadable_journal_instead_of_nothing(self):
        manifest = self.project / 'transactions' / ('tx_' + '0' * 32) / 'manifest.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text('garbage', encoding='utf-8')
        self.assertEqual(self.error('list')['code'], 'RECOVERY_REQUIRED')
        error = self.error('recover')
        self.assertEqual((error['code'], error['action']), ('RECOVERY_REQUIRED', 'recover'))

    def test_an_incomplete_erasure_comes_first(self):
        created = compile_proposal({**retry_proposal('prop_driver_erase_001'), 'operations': [{
            'opId': 'op_new', 'action': 'create_node', 'tempId': 'tmp:new', 'basis': 'user_explicit',
            'reason': 'a Node with no references', 'node': {'layer': 'L6', 'type': 'feature_spec',
                                                          'title': 'Erased', 'content': {'description': 'x'}}}]},
            self.project)[0]
        request = prepare_apply(self.project, created)
        apply_changeset(self.project, request, {**APPROVAL, 'requestHash': request['requestHash']})
        node = created['operations'][0]['targetId']
        tx = self.crash_prepared(self.project)
        held = self.app / 'held-transactions'
        shutil.move(str(self.project / 'transactions'), held)  # out of the way while the erasure is planted
        prepared = prepare_node_deletion(self.project, node, permanent=True)
        original = erasure._save_event

        def crash(*args):
            original(*args)
            raise SimulatedCrash()
        with patch.object(erasure, '_save_event', crash), self.assertRaises(SimulatedCrash):
            apply_changeset(self.project, prepared, {**APPROVAL, 'requestHash': prepared['requestHash']})
        for item in held.iterdir():
            shutil.move(str(item), self.project / 'transactions' / item.name)
        er = prepared['erasureId']
        error = self.error('validate')
        self.assertEqual(error['code'], 'RECOVERY_REQUIRED')
        self.assertEqual((error['txIds'], error['erasureIds']), ([tx], [er]))
        self.assertEqual(error['nextArgv'], [['inspan', 'recover', er], ['inspan', 'recover', tx]])
        # recover of the transaction first is a RECOVERY_CONFLICT that names the same journals
        error = self.error('recover', tx)
        self.assertEqual((error['code'], error['action']), ('RECOVERY_CONFLICT', 'recover'))
        self.assertEqual(error['nextArgv'][0], ['inspan', 'recover', er])
        # recover without an ID names both, the erasure first
        error = self.error('recover')
        self.assertEqual((error['code'], error['nextArgv']),
                         ('RECOVERY_CONFLICT', [['inspan', 'recover', er], ['inspan', 'recover', tx]]))


class ExitCodeTests(DriverCase):
    def test_exit_code_is_the_process_status_on_stdout_and_stderr(self):
        applied = json.loads(self.run_cli('change', self.save('retry.proposal.json', retry_proposal()),
                                          '--format', 'json').stdout)
        self.assertEqual((applied['status'], list(applied)[-1], applied['exitCode']), ('applied', 'exitCode', 0))
        self.assertEqual(json.loads(self.run_cli('validate').stdout)['exitCode'], 0)
        stale = json.loads(self.run_cli('change', self.save('stale.proposal.json', retry_proposal('prop_driver_stale_001')),
                                        '--format', 'json', code=1).stdout)
        self.assertEqual((stale['status'], stale['exitCode']), ('invalid_proposal', 1))
        waiting = json.loads(self.run_cli('change', MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json',
                                          '--format', 'json', code=4).stdout)
        self.assertEqual((waiting['status'], waiting['exitCode']), ('approval_required', 4))
        # The request a person approved applies; its impacts are then unreviewed and the gate fails (exit 1).
        prepared = decode_json(Path(waiting['files']['prepared']).read_bytes())
        apply_changeset(self.project, prepared, {**APPROVAL, 'requestHash': prepared['requestHash']})
        gate = json.loads(self.run_cli('open-items', '--format', 'json', '--fail-on', 'unreviewed', code=1).stdout)
        self.assertEqual(gate['exitCode'], 1)
        error = self.error('change', self.app / 'absent.proposal.json')
        self.assertEqual((error['code'], error['action']), ('INVALID_INPUT', 'fix_input'))
        self.assertNotIn('exitCode', self.run_cli('change', self.save('x.proposal.json', retry_proposal('prop_x_001')),
                                                  code=1).stdout)  # text output carries none

    def test_documents_carry_no_exit_code_and_approve_still_reads_prepare_output(self):
        node = json.loads(self.run_cli('get', 'FEAT-012').stdout)
        self.assertNotIn('exitCode', node)
        proposal = self.save('doc.proposal.json', retry_proposal('prop_driver_doc_001'))
        plan = self.app / 'doc.plan.json'
        plan.write_text(self.run_cli('compile', proposal).stdout, encoding='utf-8')
        self.assertNotIn('exitCode', json.loads(plan.read_text(encoding='utf-8')))
        prepared = self.app / 'doc.prepared.json'
        prepared.write_text(self.run_cli('prepare', plan).stdout, encoding='utf-8')
        self.assertNotIn('exitCode', json.loads(prepared.read_text(encoding='utf-8')))
        approval = self.app / 'doc.approval.json'
        self.run_cli('approve', prepared, '--by', 'test-human', '--non-interactive', '--out', approval, project=False)
        self.assertEqual(json.loads(approval.read_text(encoding='utf-8'))['status'], 'approved')


class IdempotentChangeTests(DriverCase):
    def test_the_same_proposal_twice_is_already_applied_and_writes_nothing(self):
        proposal = self.save('retry.proposal.json', retry_proposal())
        first = json.loads(self.run_cli('change', proposal, '--format', 'json').stdout)
        self.assertEqual(first['status'], 'applied')
        record = decode_json((self.project / 'changes' / f"{first['changeSetId']}.json").read_bytes())
        self.assertRegex(record['proposalHash'], '^[a-f0-9]{64}$')
        before = self.files()
        again = json.loads(self.run_cli('change', proposal, '--format', 'json').stdout)
        self.assertEqual(again, {'kind': 'change_result', 'status': 'already_applied',
                                 'proposalId': 'prop_driver_retry_001', 'changeSetId': first['changeSetId'],
                                 'transactionId': first['apply']['transactionId'], 'appliedAt': record['appliedAt'],
                                 'reverted': False, 'exitCode': 0})
        self.assertEqual(self.files(), before)
        self.assertIn('already applied', self.run_cli('change', proposal).stdout)
        error = self.error('compile', proposal)
        self.assertEqual((error['code'], error['action'], error['changeSetId']),
                         ('ALREADY_APPLIED', 'none', first['changeSetId']))
        rollback = self.app / 'rollback.json'
        self.run_cli('rollback', first['changeSetId'], '--reason', 'undo the test change', '--out', rollback)
        self.run_cli('apply', rollback)
        self.assertTrue(json.loads(self.run_cli('change', proposal, '--format', 'json').stdout)['reverted'])

    def test_the_same_proposal_id_with_other_content_is_reused(self):
        self.run_cli('change', self.save('retry.proposal.json', retry_proposal()), '--format', 'json')
        other = self.save('other.proposal.json', retry_proposal(text='다른 내용'))
        error = self.error('change', other, '--format', 'json')
        self.assertEqual((error['code'], error['action'], error['retryable']), ('PROPOSAL_ID_REUSED', 'fix_input', False))

    def test_a_record_without_proposal_hash_keeps_the_old_compile_error(self):
        first = json.loads(self.run_cli('change', self.save('retry.proposal.json', retry_proposal()),
                                        '--format', 'json').stdout)
        path = self.project / 'changes' / f"{first['changeSetId']}.json"
        record = decode_json(path.read_bytes())
        del record['proposalHash']  # a record compiled before proposalHash existed
        path.write_bytes(encode_json(record))
        error = self.error('change', self.app / 'retry.proposal.json', '--format', 'json')
        self.assertEqual(error['code'], 'COMPILE_ERROR')
        self.assertIn('ChangeSet ID already exists', error['message'])


if __name__ == '__main__':
    unittest.main()
