"""Repair execution: prepare/apply of `action: repair` ChangeSets.

Each case copies tests/fixtures/minimal, journals real writes through compile -> prepare -> apply, breaks
files outside Core, then runs the real prepare/approve/apply on a small repair ChangeSet. The start
check is relaxed only for the repair's own targets and their cascade; the final check is the full
check_model. A repair is always a human's explicit approval and is never rolled back.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import re
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

from project_support import MINIMAL, MINIMAL_PROPOSALS
from inspan.core import apply_engine as engine
from inspan.cli import main as cli
from inspan.cli import apply as cli_apply
from inspan.core.apply_engine import (ApplyError, apply_changeset, load_manifest, prepare_apply, recover_transaction,
                                      unpack)
from inspan.core.erasure import prepare_erasure
from inspan.core.history import HistoryQuery
from inspan.core.model_repair import check_repairs, journal_head, journal_writes
from inspan.core.model_store import (byte_hash, decode_json, pending_transactions, read_snapshot,
                                     transaction_index)
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import check_snapshot

DOM = 'n_dom_002'                        # journaled by case-hold-resolved: draft, revision 4
DOM_PATH = f'model/nodes/{DOM}.json'
BASELINE = 'n_prd_003'                   # approved, never journaled
BASELINE_PATH = f'model/nodes/{BASELINE}.json'
# A suggested repair file (validate.repair_files): <app>/design/repair-<hash>.<kind>.json, the hash of its targets,
# printed relative to the working directory or absolute (validate.printed_design_path).
REPAIR_FILE = re.compile(r'(?:.*[\\/])?design[\\/]repair-[0-9a-f]{12}\.(prepared|approval|plan)\.json')
SHELL_WORD = re.compile(r'''"[^"]*"|'[^']*'|[^\s'"();,]+''')


def plain_names(value):
    """A command (or a list of them) with each suggested repair file written repair.<kind>.json: for the tests
    that check what a command does, not its hashed file name (test_repair_check and test_rekey_merge check that)."""
    if isinstance(value, list):
        return [plain_names(item) for item in value]
    def plain_word(match):
        word = match.group()
        path = word[1:-1] if word[0] in "'\"" else word
        repair = REPAIR_FILE.fullmatch(path)
        return f'repair.{repair.group(1)}.json' if repair else word
    return SHELL_WORD.sub(plain_word, value)


class RepairNameTests(unittest.TestCase):
    def test_only_suggested_repair_files_are_normalized_in_commands_and_messages(self):
        for path in ('design/repair-0123456789ab.prepared.json',
                     "'/a folder/design/repair-0123456789ab.prepared.json'",
                     r"'C:\a folder\design\repair-0123456789ab.prepared.json'",
                     r"'..\design\repair-0123456789ab.prepared.json'"):
            with self.subTest(path=path):
                self.assertEqual(plain_names(f'discard (inspan repair --out {path}; continue)'),
                                 'discard (inspan repair --out repair.prepared.json; continue)')
        unchanged = "inspan repair --discard 'model/nodes/a file.json' --out 'design/user.prepared.json'"
        self.assertEqual(plain_names(unchanged), unchanged)


def fork(project, path, first, second):
    """Journal two writes of `path` from the same bytes, as a Git merge of two branches leaves them: run `first()`,
    put the file back as it was, then run `second()`. Returns both results."""
    before = (project / path).read_bytes()
    result = first()
    (project / path).write_bytes(before)
    return result, second()


class SimulatedCrash(BaseException):  # not an Exception, so apply cannot recover it on the spot
    pass


class RepairEngineCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-repair-engine-')
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / '.inspan'
        shutil.copytree(MINIMAL, self.project)
        (self.project / 'cache').mkdir()
        proposal = decode_json((MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json').read_bytes())
        change, info = compile_proposal(proposal, self.project)
        result = self.apply(prepare_apply(self.project, change))
        self.first_tx, self.first_change = result['transactionId'], result['changeSetId']
        self.created = info['temporaryIds']['tmp:notify_requirement']
        self.edge = next(op['targetId'] for op in change['operations'] if op['entity'] == 'edge')

    # -- helpers ---------------------------------------------------------------------------
    def approval(self, prepared):
        return {'status': 'approved', 'requestHash': prepared['requestHash'],
                'approvedBy': 'test-human', 'approvedAt': '2026-11-03T00:00:00Z',
                'approvedVia': 'interactive_tty'}

    def apply(self, prepared, approve=True):
        result = apply_changeset(self.project, prepared, self.approval(prepared) if approve else None)
        self.assertEqual(result['status'], 'applied', result)
        return result

    def propose(self, *operations):
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                    'status': 'ready', 'summary': 'Repair engine fixture', 'questions': [],
                    'operations': [dict(op, basis='user_explicit', reason='Repair engine fixture') for op in operations]}
        change, _ = compile_proposal(proposal, self.project)
        return self.apply(prepare_apply(self.project, change))

    def retitle(self, node_id, title):
        node = self.read(f'model/nodes/{node_id}.json')
        return self.propose({'opId': 'op_retitle', 'action': 'update_node', 'nodeId': node_id,
                             'expectedRevision': node['revision'],
                             'changes': [{'op': 'replace', 'path': '/title', 'value': title}]})

    def read(self, path):
        return decode_json((self.project / path).read_bytes())

    def rewrite(self, path, change):
        document = self.read(path)
        change(document)
        (self.project / path).write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')

    def truncate(self, path):
        file = self.project / path
        file.write_bytes(file.read_bytes().rstrip()[:-1])

    def journal_value(self, path, transaction_id):
        item = next(i for i in load_manifest(self.project, transaction_id)['files'] if i['path'] == path)
        return decode_json(unpack(item['after']))

    def record(self, path):
        return next(item for item in check_repairs(self.project)['records'] if item['path'] == path)

    def record_or_none(self, path):
        return next((item for item in check_repairs(self.project)['records'] if item['path'] == path), None)

    def repair_op(self, path, *, source='journal', data=None, revision=None, index=1, **fields):
        """A repair of `path` as `inspan repair` will plan it: the head from --check, the journal value one revision up."""
        record = self.record(path)
        head = record['headTransactionId']
        entity = next(kind for kind in ('node', 'edge', 'view') if path.startswith(f'model/{kind}s/'))
        if data is None:
            data = self.journal_value(path, head)
        data = deepcopy(data)
        data['revision'] = revision if revision is not None else data['revision'] + 1
        raw = (self.project / path).read_bytes() if (self.project / path).exists() else None
        op = {'id': f'op_repair_{index:03d}', 'entity': entity, 'action': 'repair', 'targetId': Path(path).stem,
              'path': path, 'beforeFileHash': byte_hash(raw), 'source': source, 'replacesTransactionId': head,
              'data': data}
        if source == 'journal':
            op['sourceTransactionId'] = head
        op.update(fields)
        return op

    def changeset(self, *operations, change_id=None):
        return {'schemaVersion': '0.0.1', 'id': change_id or 'chg_repair_' + uuid.uuid4().hex[:12], 'status': 'planned',
                'trigger': {'entity': 'external', 'targetId': 'repair', 'reason': 'repair broken records'},
                'operations': list(operations), 'impacts': [], 'approval': {'status': 'pending'},
                'validation': {'status': 'unverified'}, 'createdAt': '2026-11-03T00:00:00Z'}

    def prepare(self, *operations):
        return prepare_apply(self.project, self.changeset(*operations))

    def repair(self, *operations):
        prepared = self.prepare(*operations)
        return prepared, self.apply(prepared)

    def snapshot(self):
        return {path: raw for path, raw in read_snapshot(self.project).items() if not path.startswith('cache/')}

    def expect(self, code, function, *args):
        before = self.snapshot()
        with self.assertRaises(ApplyError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(self.snapshot(), before)
        return str(caught.exception)


class RelaxationTests(RepairEngineCase):
    def test_a_request_without_repairs_gets_no_relaxation(self):
        node = self.read(BASELINE_PATH)
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_plain', 'status': 'ready',
                    'summary': 'Plain update', 'questions': [],
                    'operations': [{'opId': 'op_retitle', 'action': 'update_node', 'nodeId': BASELINE,
                                    'expectedRevision': node['revision'], 'basis': 'user_explicit', 'reason': 'x',
                                    'changes': [{'op': 'replace', 'path': '/title', 'value': 'Reworded'}]}]}
        change, _ = compile_proposal(proposal, self.project)
        self.truncate(DOM_PATH)
        message = self.expect('INVALID_MODEL', prepare_apply, self.project, change)
        self.assertIn('1 broken model record(s): model/nodes/n_dom_002.json', message)
        self.assertIn('run inspan validate', message)  # the ordinary refusal text, not the repair one

    def test_another_broken_record_is_refused_and_named(self):
        self.truncate(DOM_PATH)
        op = self.repair_op(DOM_PATH)
        self.rewrite(BASELINE_PATH, lambda d: d.pop('title'))
        message = self.expect('INVALID_MODEL', self.prepare, op)
        self.assertIn('1 broken record(s) are not repaired by this ChangeSet: model/nodes/n_prd_003.json', message)
        self.assertIn('inspan repair --all', message)
        self.assertNotIn('model/nodes/n_dom_002.json (', message)  # the target itself is not listed
        # The start check refuses before any operation is looked at, also for a non-JSON record.
        self.truncate('model/views/v_case_overview.json')
        stale = dict(op, beforeFileHash='0' * 64)
        message = self.expect('INVALID_MODEL', self.prepare, stale)
        self.assertIn('2 broken record(s) are not repaired by this ChangeSet', message)
        self.assertIn('model/views/v_case_overview.json', message)

    def test_an_error_outside_the_targets_is_refused(self):
        self.truncate(DOM_PATH)
        op = self.repair_op(DOM_PATH)
        self.rewrite('model/edges/e_004.json', lambda d: d.update(to='n_doesnotexist'))
        message = self.expect('INVALID_MODEL', self.prepare, op)
        self.assertIn('e_004: dangling edge reference', message)

    def test_cascade_of_the_target_is_allowed(self):
        self.truncate(DOM_PATH)
        errors = check_snapshot(read_snapshot(self.project)).errors
        self.assertTrue(any('edge references broken node' in e for e in errors))
        self.assertTrue(any('view references broken node' in e for e in errors))
        prepared, result = self.repair(self.repair_op(DOM_PATH))
        self.assertEqual(check_snapshot(read_snapshot(self.project)).errors, [])
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        self.assertEqual(prepared['repairs'][0]['state'], 'edited')

    def test_a_missing_file_is_no_repair_target(self):
        path = f'model/nodes/{self.created}.json'
        writes, _ = journal_writes(transaction_index(self.project))
        head = writes[path][-1][0]
        data = dict(self.journal_value(path, head))
        data['revision'] += 1
        op = {'id': 'op_repair_001', 'entity': 'node', 'action': 'repair', 'targetId': self.created, 'path': path,
              'beforeFileHash': None, 'source': 'journal', 'sourceTransactionId': head, 'replacesTransactionId': head,
              'data': data}
        (self.project / path).unlink()
        self.assertIsNone(self.record_or_none(path))
        message = self.expect('INVALID_OPERATION', self.prepare, op)
        self.assertIn('repair does not restore a missing node file', message)

    def test_a_result_with_a_duplicate_key_fails_the_final_check(self):
        # Without a journal value nothing pins the key, so only the full final check catches the clash.
        self.rewrite(BASELINE_PATH, lambda d: d.pop('title'))
        data = dict(self.read(BASELINE_PATH), title='Restored', key=self.read(DOM_PATH)['key'], lifecycle='draft')
        message = self.expect('INVALID_MODEL', self.prepare, self.repair_op(BASELINE_PATH, source='proposal', data=data))
        self.assertIn('2 broken record(s) are not repaired', message)
        self.assertIn(DOM_PATH, message)
        self.assertIn(BASELINE_PATH, message)
        self.assertIn('duplicate node key', message)

    def test_mixed_changesets_and_valid_targets_are_refused(self):
        self.truncate(DOM_PATH)
        op = self.repair_op(DOM_PATH)
        node = self.read(BASELINE_PATH)
        update = {'id': 'op_update_001', 'entity': 'node', 'action': 'update', 'targetId': BASELINE,
                  'expectedRevision': node['revision'], 'beforeHash': engine.digest(node),
                  'patch': [{'op': 'replace', 'path': '/title', 'value': 'x'}]}
        message = self.expect('INVALID_OPERATION', self.prepare, op, update)
        self.assertIn('only repair operations', message)
        valid = self.repair_op(DOM_PATH, index=2)
        self.apply(self.prepare(op))
        valid['beforeFileHash'] = byte_hash((self.project / DOM_PATH).read_bytes())
        message = self.expect('INVALID_OPERATION', self.prepare, valid)
        self.assertIn('not broken', message)

    def test_only_the_edited_holder_of_a_duplicate_key_is_a_target(self):
        key = self.read(BASELINE_PATH)['key']
        self.rewrite(DOM_PATH, lambda d: d.update(key=key))
        partner = self.record(BASELINE_PATH)
        self.assertEqual((partner['cause'], partner['state']), ('duplicate_key', 'unrecorded'))
        self.assertTrue(partner['routes']['proposal']['reason'].startswith('not broken'))
        self.assertEqual(self.record(DOM_PATH)['routes']['journal']['available'], True)
        replace = self.repair_op(BASELINE_PATH, source='proposal', data=dict(self.read(BASELINE_PATH), lifecycle='draft'))
        message = self.expect('INVALID_OPERATION', self.prepare, replace)
        self.assertIn('not broken', message)
        self.repair(self.repair_op(DOM_PATH))  # the partner's clash passes the start check and clears
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        self.assertEqual(self.read(BASELINE_PATH)['lifecycle'], 'approved')


class PreconditionTests(RepairEngineCase):
    def test_file_bytes_are_the_precondition(self):
        self.truncate(DOM_PATH)
        op = self.repair_op(DOM_PATH, beforeFileHash='0' * 64)
        message = self.expect('PRECONDITION_CONFLICT', self.prepare, op)
        self.assertIn('file changed since the repair was planned', message)
        prepared = self.prepare(self.repair_op(DOM_PATH))
        (self.project / DOM_PATH).write_bytes(b'{')
        self.expect('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared, self.approval(prepared))

    def test_a_stale_head_is_a_conflict(self):
        self.truncate(DOM_PATH)
        stale = 'tx_' + '0' * 32
        message = self.expect('PRECONDITION_CONFLICT', self.prepare,
                              self.repair_op(DOM_PATH, replacesTransactionId=stale, sourceTransactionId=stale))
        self.assertIn('journal head changed', message)

    def test_a_journal_repair_restores_the_journal_value(self):
        self.truncate(DOM_PATH)
        data = dict(self.journal_value(DOM_PATH, self.first_tx), title='Guessed')
        message = self.expect('INVALID_OPERATION', self.prepare, self.repair_op(DOM_PATH, data=data))
        self.assertIn('restores the journaled version', message)

    def test_a_duplicate_id_copy_left_in_place_is_refused(self):
        copy = self.project / 'model/nodes/n_dom_002_copy.json'
        copy.write_bytes((self.project / DOM_PATH).read_bytes())
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        # Restoring the record keeps the id twice: the copy must be discarded in the same ChangeSet.
        message = self.expect('INVALID_MODEL', self.prepare, self.repair_op(DOM_PATH))
        self.assertIn('duplicate node id: n_dom_002', message)

    def test_an_erased_node_is_refused(self):
        node = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:erased',
                             'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'erased',
                                      'content': {'description': 'erased'}}})
        node_id = next(op['targetId'] for op in self.read(f'changes/{node["changeSetId"]}.json')['operations'])
        self.apply(prepare_erasure(self.project, node_id))
        path = f'model/nodes/{node_id}.json'
        (self.project / path).write_text('{', encoding='utf-8')
        data = {'schemaVersion': '0.0.1', 'id': node_id, 'key': 'FEAT-900', 'layer': 'L6', 'type': 'feature_specification',
                'title': 'back', 'lifecycle': 'draft', 'revision': 1, 'content': {'description': 'back'}}
        self.expect('PERMANENTLY_ERASED', self.prepare, self.repair_op(path, source='proposal', data=data, revision=1))


class RevisionTests(RepairEngineCase):
    def test_broken_revision_is_one_above_the_journal(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.update(revision='x'))
        prepared, _ = self.repair(self.repair_op(DOM_PATH))
        self.assertEqual(self.read(DOM_PATH)['revision'], journaled['revision'] + 1)
        self.assertEqual(prepared['repairs'][0]['revision'], {'from': None, 'to': journaled['revision'] + 1})

    def test_a_higher_outside_revision_counts_and_a_wrong_one_is_refused(self):
        self.rewrite(DOM_PATH, lambda d: (d.pop('title'), d.update(revision=10)))
        message = self.expect('INVALID_ENTITY', self.prepare, self.repair_op(DOM_PATH))
        self.assertIn('repair revision must be 11', message)
        prepared, _ = self.repair(self.repair_op(DOM_PATH, revision=11))
        self.assertEqual(prepared['repairs'][0]['revision'], {'from': 10, 'to': 11})

    def test_an_unusable_outside_revision_is_ignored(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: (d.pop('title'), d.update(revision=2 ** 60)))
        self.repair(self.repair_op(DOM_PATH))
        self.assertEqual(self.read(DOM_PATH)['revision'], journaled['revision'] + 1)

    def test_lifecycles_follow_the_route(self):
        node = self.read(DOM_PATH)
        self.propose({'opId': 'op_review', 'action': 'transition_node', 'nodeId': DOM, 'expectedRevision': node['revision'],
                      'fromLifecycle': 'draft', 'toLifecycle': 'review'})
        head = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        # Route 1 restores the journaled lifecycle (decision 2).
        message = self.expect('INVALID_OPERATION', self.prepare, self.repair_op(DOM_PATH, data=dict(head, lifecycle='draft')))
        self.assertIn('restores the journaled version', message)
        # Route 2 follows update rules: changed design content of a reviewed Node is draft again.
        changed = dict(head, title='Rewritten')
        message = self.expect('INVALID_ENTITY', self.prepare, self.repair_op(DOM_PATH, source='proposal', data=changed))
        self.assertIn('repair lifecycle must be draft', message)
        prepared, _ = self.repair(self.repair_op(DOM_PATH, source='proposal', data=dict(changed, lifecycle='draft')))
        self.assertEqual(prepared['lifecycleChanges'][0]['reason'], 'content_changed')
        self.assertEqual(prepared['repairs'][0]['journalChanges'][0]['path'], '/lifecycle')

    def test_route_1_keeps_an_approved_head(self):
        node = self.read(DOM_PATH)
        self.propose({'opId': 'op_review', 'action': 'transition_node', 'nodeId': DOM, 'expectedRevision': node['revision'],
                      'fromLifecycle': 'draft', 'toLifecycle': 'review'})
        self.truncate(DOM_PATH)
        self.repair(self.repair_op(DOM_PATH))
        self.assertEqual(self.read(DOM_PATH)['lifecycle'], 'review')

    def test_unrecorded_rewrite_starts_as_draft(self):
        original = self.read(BASELINE_PATH)
        self.rewrite(BASELINE_PATH, lambda d: d.pop('title'))
        message = self.expect('INVALID_ENTITY', self.prepare,
                              self.repair_op(BASELINE_PATH, source='proposal', data=original))
        self.assertIn('repair lifecycle must be draft', message)
        prepared, _ = self.repair(self.repair_op(BASELINE_PATH, source='proposal', data=dict(original, lifecycle='draft')))
        summary = prepared['repairs'][0]
        self.assertEqual((summary['state'], summary['headTransactionId'], summary['journalChanges']),
                         ('unrecorded', None, None))
        self.assertEqual(summary['changes'], [{'path': '/lifecycle', 'kind': 'changed', 'beforeExists': True,
                                               'afterExists': True, 'before': 'approved', 'after': 'draft'},
                                              {'path': '/revision', 'kind': 'changed', 'beforeExists': True,
                                               'afterExists': True, 'before': 1, 'after': 2},
                                              {'path': '/title', 'kind': 'added', 'beforeExists': False,
                                               'afterExists': True, 'after': original['title']}])


class JournalTests(RepairEngineCase):
    def test_truncated_before_is_journaled_opaque_and_readable_in_history(self):
        self.truncate(DOM_PATH)
        broken = (self.project / DOM_PATH).read_bytes()
        prepared, result = self.repair(self.repair_op(DOM_PATH))
        manifest = load_manifest(self.project, result['transactionId'])
        self.assertEqual(manifest['schemaVersion'], '0.0.1')
        item = next(i for i in manifest['files'] if i['path'] == DOM_PATH)
        self.assertEqual((item['beforeOpaque'], unpack(item['before'])), (True, broken))
        marker = {'opaque': True, 'byteHash': byte_hash(broken)}
        history = HistoryQuery(self.project)
        log = history.list_changes(node_id=DOM)
        self.assertEqual(log['items'][0]['changeSetId'], result['changeSetId'])
        self.assertEqual(history.trace(result['changeSetId'])['executionStatus'], 'committed')
        entry = history.diff(result['changeSetId'])['files'][0]
        self.assertEqual((entry['action'], entry['changes'][0]['before']), ('repair', marker))
        # The repair is now the path's last write.
        writes, _ = journal_writes(transaction_index(self.project))
        self.assertEqual(journal_head(writes[DOM_PATH])[1][0][0], result['transactionId'])
        self.assertEqual(check_repairs(self.project)['records'], [])
        summary = prepared['repairs'][0]
        self.assertEqual((summary['byteHash'], summary['size'], summary['cause']),
                         (byte_hash(broken), len(broken), 'invalid_json'))

    def test_schema_broken_before_is_journaled_plainly(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        _, result = self.repair(self.repair_op(DOM_PATH))
        manifest = load_manifest(self.project, result['transactionId'])
        self.assertEqual(manifest['schemaVersion'], '0.0.1')
        self.assertFalse(any('beforeOpaque' in item for item in manifest['files']))

    def test_the_last_write_is_the_head_whatever_its_before(self):
        node = self.read(DOM_PATH)
        (self.project / DOM_PATH).write_text(json.dumps(node), encoding='utf-8')  # reformatted outside Core
        second = self.retitle(DOM, 'Reworded')['transactionId']
        writes, _ = journal_writes(transaction_index(self.project))
        kind, heads = journal_head(writes[DOM_PATH])
        self.assertEqual((kind, [w[0] for w in heads]), ('head', [second]))


class ApprovalTests(RepairEngineCase):
    def autonomous(self):
        self.rewrite('config.json', lambda d: d['approval'].update(defaultMode='autonomous', layerModes={}))

    def test_a_repair_needs_explicit_approval_even_when_autonomous(self):
        self.autonomous()
        self.truncate(DOM_PATH)
        prepared = self.prepare(self.repair_op(DOM_PATH))
        requirement = prepared['approvalRequirement']
        self.assertEqual((requirement['effectiveMode'], requirement['required'], requirement['alwaysExplicit']),
                         ('autonomous', True, ['node.repair']))
        self.expect('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.apply(prepared)

    def test_balanced_review_names_the_repair(self):
        self.rewrite('config.json', lambda d: d['approval'].update(layerModes={}))
        self.truncate(DOM_PATH)
        requirement = self.prepare(self.repair_op(DOM_PATH))['approvalRequirement']
        self.assertIn('repair', requirement['balancedReviewReasons'])

    def test_approve_refuses_an_unattended_repair_approval(self):
        self.truncate(DOM_PATH)
        prepared = self.prepare(self.repair_op(DOM_PATH))
        source = Path(self.project).parent / 'prepared.json'
        source.write_text(json.dumps(prepared), encoding='utf-8')
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(['approve', str(source), '--by', 'agent', '--non-interactive'])
        self.assertNotEqual(code, 0)
        self.assertIn('NON_INTERACTIVE_APPROVAL', err.getvalue() + out.getvalue())
        self.assertIn('repair request is approved only by a human at a terminal', err.getvalue() + out.getvalue())
        with patch.object(cli_apply, 'interactive', return_value=True), self.assertRaises(cli.CLIError):
            cli.approve_request(prepared, source, by='agent', non_interactive=True)
        with patch.object(cli_apply, 'interactive', return_value=True), patch.object(cli_apply, 'confirm_interactively'):
            record = cli.approve_request(prepared, source, by='human', non_interactive=False)
        self.assertEqual(record['approvedVia'], 'interactive_tty')

    def test_the_prompt_lists_each_repair(self):
        self.truncate(DOM_PATH)
        lines = cli.describe_request(self.prepare(self.repair_op(DOM_PATH)))
        line = next(line for line in lines if DOM_PATH in line)
        self.assertIn('state=edited cause=invalid_json', line)
        self.assertIn('changed fields=-', line)


class RollbackTests(RepairEngineCase):
    def setUp(self):
        super().setUp()
        self.truncate(DOM_PATH)
        _, result = self.repair(self.repair_op(DOM_PATH))
        self.repair_change = result['changeSetId']

    def test_the_repair_itself_is_not_rolled_back(self):
        self.expect('UNSUPPORTED_OPERATION', prepare_rollback, self.project, self.repair_change, 'undo')
        self.assertFalse(HistoryQuery(self.project).trace(self.repair_change)['rollbackAvailable'])
        self.assertTrue(HistoryQuery(self.project).trace(self.first_change)['rollbackAvailable'])

    def test_a_changeset_before_the_repair_conflicts(self):
        self.expect('ROLLBACK_CONFLICT', prepare_rollback, self.project, self.first_change, 'undo')

    def test_a_later_changeset_rolls_back_across_the_repair(self):
        repaired = self.read(DOM_PATH)
        later = self.retitle(DOM, 'Reworded')
        prepared = prepare_rollback(self.project, later['changeSetId'], 'undo the retitle')
        self.apply(prepared)
        restored = self.read(DOM_PATH)
        self.assertEqual(restored['title'], repaired['title'])

    def test_an_unlinked_repair_starts_the_known_history(self):
        original = self.read(BASELINE_PATH)
        self.rewrite(BASELINE_PATH, lambda d: d.pop('title'))
        self.repair(self.repair_op(BASELINE_PATH, source='proposal', data=dict(original, lifecycle='draft')))
        later = self.retitle(BASELINE, 'Reworded')
        self.apply(prepare_rollback(self.project, later['changeSetId'], 'undo'))
        self.assertEqual(self.read(BASELINE_PATH)['title'], original['title'])

    def ambiguous_rewrite(self):
        """Two writes of DOM from the same bytes (a fork) leave it ambiguous; rewrite it (route 2)."""
        _, reworded = fork(self.project, DOM_PATH, lambda: self.retitle(DOM, 'Branch'), lambda: self.retitle(DOM, 'Reworded'))
        self.truncate(DOM_PATH)
        record = self.record(DOM_PATH)
        self.assertEqual((record['state'], record['headTransactionId']), ('ambiguous', None))
        data = max((self.journal_value(DOM_PATH, tx) for tx in record['candidateTransactionIds']),
                   key=lambda value: value['revision'])
        op = self.repair_op(DOM_PATH, source='proposal', data=dict(data, lifecycle='draft'),
                            revision=data['revision'] + 1)
        writes = sorted(tx for tx, entry in transaction_index(self.project).items() if DOM_PATH in entry['files'])
        self.assertIn(reworded['transactionId'], writes)
        return op, writes

    def test_a_repair_of_an_ambiguous_record_is_its_one_head(self):
        op, _ = self.ambiguous_rewrite()
        prepared, result = self.repair(op)
        self.assertEqual(self.record_or_none(DOM_PATH), None)  # journaled again: one head
        repaired = (self.project / DOM_PATH).read_bytes()
        self.truncate(DOM_PATH)
        record = self.record(DOM_PATH)
        self.assertEqual((record['state'], record['headTransactionId']), ('edited', result['transactionId']))
        (self.project / DOM_PATH).write_bytes(repaired)
        later = self.retitle(DOM, 'Again')
        self.apply(prepare_rollback(self.project, later['changeSetId'], 'undo'))


class RecoveryTests(RepairEngineCase):
    def test_an_interrupted_repair_recovers_the_broken_bytes(self):
        self.truncate(DOM_PATH)
        broken = (self.project / DOM_PATH).read_bytes()
        prepared = self.prepare(self.repair_op(DOM_PATH))
        write = engine.write_file

        def crash(*args):
            write(*args)
            raise SimulatedCrash()
        with patch.object(engine, 'write_file', crash), self.assertRaises(SimulatedCrash):
            apply_changeset(self.project, prepared, self.approval(prepared))
        self.assertNotEqual((self.project / DOM_PATH).read_bytes(), broken)
        transaction_id = pending_transactions(self.project)[0]
        result = recover_transaction(self.project, transaction_id)
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual((self.project / DOM_PATH).read_bytes(), broken)
        self.assertEqual(load_manifest(self.project, transaction_id)['schemaVersion'], '0.0.1')
        self.assertEqual(pending_transactions(self.project), [])


if __name__ == '__main__':
    unittest.main()
