"""The pending card's decision (gui_approve): GET /api/pending/item, POST /api/pending/apply and /api/pending/reject."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import http.client
import io
import json
import shlex
import threading
import unittest
from unittest.mock import patch

from project_support import MINIMAL_PROPOSALS, minimal_project
from inspan.cli import main as cli
from inspan.gui import approve as gui_approve
from inspan.gui import pending as gui_pending
from inspan.gui import server as gui_server
from inspan.core.apply_engine import apply_changeset, prepare_apply, validate_contract
from inspan.gui.server import make_server
from inspan.core.model_store import encode_json
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.repair_restore import prepare_restore

HOLD = MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json'  # needs approval (L1 strict)
L6_NOTE = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_l6_note', 'status': 'ready',
           'summary': 'Add an L6 draft feature', 'sourceRefs': ['test'], 'assumptions': [], 'questions': [],
           'operations': [{'opId': 'op_note', 'action': 'create_node', 'tempId': 'tmp:note', 'basis': 'user_explicit',
                           'reason': 'An L6 draft only', 'node': {
                               'layer': 'L6', 'type': 'feature_spec', 'title': 'Export notes', 'summary': 'Export notes',
                               'content': {'description': 'Export notes', 'acceptanceCriteria': ['works']}}}]}
DEFAULT_NAME = 'Default Person'


def prepared_of(store, proposal):
    changeset, _ = compile_proposal(proposal, store)
    return prepare_apply(store, changeset)


class DecisionCase(unittest.TestCase):
    edit = True

    def setUp(self):
        self.store = minimal_project(self).resolve()  # the server names the project by its resolved path
        self.app = self.store.parent
        self.design = self.app / 'design'
        self.design.mkdir()
        self.prepared = prepared_of(self.store, json.loads(HOLD.read_text(encoding='utf-8')))
        self.path = self.design / 'hold.prepared.json'
        self.path.write_bytes(encode_json(self.prepared))
        self.approval = self.design / 'hold.approval.json'
        git = patch.object(gui_approve, 'git_user_name', lambda folder: DEFAULT_NAME)
        git.start()
        self.addCleanup(git.stop)
        self.server = make_server(self.store, 0, edit=self.edit)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method='GET', body=None, headers=None, token=True):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        self.addCleanup(connection.close)
        sent = {'Host': f'127.0.0.1:{self.port}'}
        if token:
            sent['X-Inspan-Token'] = self.server.app.token
        if body is not None:
            sent['Content-Type'] = 'application/json'
            body = json.dumps(body).encode('utf-8')
        sent.update(headers or {})
        connection.request(method, path, body=body, headers=sent)
        response = connection.getresponse()
        return response.status, json.loads(response.read() or b'null')

    def json(self, path, status=200, **kwargs):
        got, data = self.request(path, **kwargs)
        self.assertEqual(got, status, data)
        return data

    def item(self, name='design/hold.prepared.json', status=200, lang='en'):
        return self.json(f'/api/pending/item?path={name}&lang={lang}', status)

    def post(self, action, status=200, **body):
        body.setdefault('path', 'design/hold.prepared.json')
        body.setdefault('requestHash', self.prepared['requestHash'])
        return self.json(f'/api/pending/{action}', status, method='POST', body=body)

    def pending(self):
        return self.json('/api/pending')['result']

    def changes(self):
        return sorted(path.name for path in (self.store / 'changes').glob('*.json'))


class ItemTests(DecisionCase):
    def test_the_item_says_what_is_decided_and_who_would_approve(self):
        answer = self.item()
        result = answer['result']
        self.assertEqual((result['name'], result['path'], result['requestHash'], result['hash8']),
                         ('design/hold.prepared.json', str(self.path), self.prepared['requestHash'], self.prepared['requestHash'][:8]))
        self.assertEqual(result['changeSetId'], self.prepared['changeSet']['id'])
        self.assertEqual(result['summary'], self.prepared['changeSet']['trigger']['reason'])
        self.assertTrue(result['approval']['required'])
        self.assertTrue(result['approval']['reasons'], 'the rules that ask for approval, in words')
        self.assertEqual(result['operationCount'], len(result['operations']))
        self.assertEqual(result['impactCount'], len(self.prepared['impacts']))
        self.assertEqual(result['lines'][0], 'What you approve:', 'the plain summary a terminal shows')
        self.assertEqual(self.item(lang='ko')['result']['lines'][0], '무엇을 승인하나요:')
        self.assertEqual(result['approvalFile'], {'path': str(self.approval), 'state': 'absent', 'reusable': False})
        self.assertEqual((result['canAct'], result['blockedBy'], result['approver']), (True, None, DEFAULT_NAME))
        self.assertIs(result['canReject'], True, 'the approval file place is empty: a rejection can be recorded')
        self.assertEqual(result['command'], gui_pending.command(self.server.app.ctx, self.path, True))
        self.assertIs(answer['gui']['edit'], True)
        self.assertIs(self.json('/api/pending')['gui']['edit'], True)
        self.assertFalse(self.approval.exists(), 'reading writes nothing')

    def test_names_that_are_not_a_listed_request_are_refused(self):
        for name in ('hold.prepared.json', '../hold.prepared.json', 'design/../design/hold.prepared.json', 'design/a/b/x.prepared.json',
                     'design/notes.json', 'design/.hidden/x.prepared.json', 'design/gui/x.prepared.json', '/etc/passwd'):
            with self.subTest(name=name):
                self.assertEqual(self.item(name, 400)['error']['code'], 'INVALID_INPUT')
        self.assertEqual(self.item('design/none.prepared.json', 404)['error']['code'], 'NOT_FOUND')
        (self.design / 'link.prepared.json').symlink_to(self.path)
        self.assertEqual(self.item('design/link.prepared.json', 404)['error']['code'], 'NOT_FOUND')
        self.assertEqual(self.json('/api/pending/item?path=design/hold.prepared.json&lang=fr', 400)['error']['code'], 'INVALID_INPUT')


class ApplyTests(DecisionCase):
    def test_approve_and_apply_records_a_gui_approval_and_applies_it(self):
        before = self.json('/api/pending')['gui']['snapshotHash']
        answer = self.post('apply', approvedBy='  Kim Approver ')
        result = answer['result']
        self.assertEqual((result['status'], result['changeSetId'], result['approvalPath'], result['approvedBy'], result['approvalReused']),
                         ('applied', self.prepared['changeSet']['id'], str(self.approval), 'Kim Approver', False))
        record = json.loads(self.approval.read_text(encoding='utf-8'))
        validate_contract(record, 'approval.schema.json')
        self.assertEqual({key: record[key] for key in ('status', 'requestHash', 'approvedBy', 'approvedVia')},
                         {'status': 'approved', 'requestHash': self.prepared['requestHash'], 'approvedBy': 'Kim Approver',
                          'approvedVia': 'gui'})
        history = json.loads((self.store / 'changes' / f'{result["changeSetId"]}.json').read_text(encoding='utf-8'))
        self.assertEqual((history['status'], history['approval']['approvedVia'], history['approval']['approvedBy']),
                         ('applied', 'gui', 'Kim Approver'))
        self.assertNotEqual(answer['gui']['snapshotHash'], before, 'the answer names the snapshot the apply made')
        listed = self.pending()
        self.assertEqual((listed['total'], listed['skippedCounts']['applied']), (0, 1))

    def test_the_default_approver_is_the_git_name_and_an_empty_one_is_refused(self):
        self.assertEqual(self.post('apply', 400, approvedBy='   ')['error']['code'], 'INVALID_INPUT')
        self.assertEqual(self.post('apply', 400, approvedBy='two\nlines')['error']['code'], 'INVALID_INPUT')
        with patch.object(gui_approve, 'git_user_name', lambda folder: None):
            self.assertEqual(self.post('apply', 400)['error']['code'], 'INVALID_INPUT')
        self.assertFalse(self.approval.exists())
        self.assertEqual(self.post('apply')['result']['approvedBy'], DEFAULT_NAME)

    def test_a_request_without_required_approval_is_applied_with_no_approval_file(self):
        prepared = prepared_of(self.store, L6_NOTE)
        self.assertFalse(prepared['approvalRequirement']['required'])
        (self.design / 'note.prepared.json').write_bytes(encode_json(prepared))
        self.assertEqual(self.item('design/note.prepared.json')['result']['approver'], DEFAULT_NAME, 'a rejection records it')
        result = self.post('apply', path='design/note.prepared.json', requestHash=prepared['requestHash'])['result']
        self.assertEqual((result['status'], result['approvalPath'], result['approvalRequired']), ('applied', None, False))
        self.assertFalse((self.design / 'note.approval.json').exists())
        history = json.loads((self.store / 'changes' / f'{result["changeSetId"]}.json').read_text(encoding='utf-8'))
        self.assertEqual(history['approval'], {'status': 'not_required'})

    def test_a_request_hash_the_person_did_not_see_is_refused(self):
        error = self.post('apply', 409, requestHash='0' * 64)['error']
        self.assertEqual((error['code'], error['requestHash']), ('REQUEST_CHANGED', self.prepared['requestHash']))
        self.assertEqual(self.post('apply', 400, requestHash='abc')['error']['code'], 'INVALID_INPUT')
        self.assertFalse(self.approval.exists())
        self.assertEqual(len(self.changes()), len(list((self.store / 'changes').glob('*.json'))))

    def test_a_request_that_no_longer_waits_is_refused(self):
        changes = self.changes()
        node = self.store / 'model/nodes/n_dom_002.json'
        record = json.loads(node.read_text(encoding='utf-8'))
        node.write_bytes(encode_json({**record, 'title': record['title'] + ' (edited)'}))
        for action in ('apply', 'reject'):
            error = self.post(action, 409)['error']
            self.assertEqual((error['code'], error['reason']), ('NOT_PENDING', 'stale'), action)
        self.assertEqual(self.item(status=409)['error']['reason'], 'stale')
        self.assertFalse(self.approval.exists())
        self.assertEqual(self.changes(), changes)

    def test_an_applied_request_is_refused(self):
        apply_changeset(self.store, self.prepared, {'status': 'approved', 'requestHash': self.prepared['requestHash'],
                                                    'approvedBy': 'terminal', 'approvedAt': '2026-11-18T00:00:00Z'})
        error = self.post('apply', 409)['error']
        self.assertEqual((error['code'], error['reason']), ('NOT_PENDING', 'applied'))
        self.assertFalse(self.approval.exists())

    def test_an_approval_file_there_is_never_overwritten_and_a_persons_one_is_used(self):
        other = {'status': 'approved', 'requestHash': self.prepared['requestHash'], 'approvedBy': 'agent',
                 'approvedAt': '2026-11-18T00:00:00Z', 'approvedVia': 'non_interactive'}
        self.approval.write_bytes(encode_json(other))
        found = self.item()['result']
        self.assertEqual((found['canAct'], found['blockedBy'], found['approvalFile']['state']), (False, 'approval_file', 'approved'))
        error = self.post('apply', 409)['error']
        self.assertEqual((error['code'], error['approvalPath']), ('APPROVAL_EXISTS', str(self.approval)))
        self.assertEqual(json.loads(self.approval.read_text(encoding='utf-8')), other)
        self.assertEqual(self.pending()['total'], 1)
        # One a person left at a terminal for this request is what apply uses; nothing is written over it.
        typed = {**other, 'approvedBy': 'Lee', 'approvedVia': 'interactive_tty'}
        self.approval.write_bytes(encode_json(typed))
        found = self.item()['result']
        self.assertTrue(found['approvalFile']['reusable'])
        self.assertEqual((found['canAct'], found['canReject']), (True, False), 'a file there is never overwritten by [Reject]')
        result = self.post('apply', approvedBy='Someone Else')['result']
        self.assertEqual((result['status'], result['approvalReused'], result['approvedBy']), ('applied', True, 'Lee'))
        self.assertEqual(json.loads(self.approval.read_text(encoding='utf-8')), typed)

    def test_a_failed_apply_keeps_the_approval_and_a_retry_uses_it(self):
        with patch.object(gui_approve, 'apply_changeset', side_effect=gui_approve.CLIError('STORE_BUSY', 'held')):
            error = self.post('apply', 423, approvedBy='Kim')['error']
        self.assertEqual((error['code'], error['approvalPath']), ('STORE_BUSY', str(self.approval)))
        self.assertEqual(json.loads(self.approval.read_text(encoding='utf-8'))['approvedVia'], 'gui')
        # The line to copy applies with that approval: apply --approve takes only one typed at a terminal.
        line = ' '.join(['inspan', 'apply', shlex.quote(str(self.path)), '--approval', shlex.quote(str(self.approval)),
                         '--project', shlex.quote(str(self.app))])
        self.assertEqual(self.item()['result']['command'], line)
        self.assertEqual(self.pending()['items'][0]['command'], line)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(shlex.split(line)[1:])
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())['status'], 'applied')

    def test_a_retry_in_the_gui_uses_the_approval_a_failed_apply_left(self):
        with patch.object(gui_approve, 'apply_changeset', side_effect=gui_approve.CLIError('STORE_BUSY', 'held')):
            self.post('apply', 423, approvedBy='Kim')
        result = self.post('apply', approvedBy='Park')['result']
        self.assertEqual((result['status'], result['approvalReused'], result['approvedBy']), ('applied', True, 'Kim'))


class RejectTests(DecisionCase):
    def test_reject_records_the_decision_and_the_card_skips_the_request(self):
        snapshot = self.json('/api/pending')['gui']['snapshotHash']
        result = self.post('reject', rejectedBy='Kim', reason='Not this quarter')['result']
        self.assertEqual((result['status'], result['approvalPath'], result['rejectedBy']), ('rejected', str(self.approval), 'Kim'))
        record = json.loads(self.approval.read_text(encoding='utf-8'))
        validate_contract(record, 'approval.schema.json')
        self.assertEqual({key: record[key] for key in ('status', 'requestHash', 'approvedBy', 'approvedVia', 'reason')},
                         {'status': 'rejected', 'requestHash': self.prepared['requestHash'], 'approvedBy': 'Kim',
                          'approvedVia': 'gui', 'reason': 'Not this quarter'})
        listed = self.json('/api/pending')
        self.assertEqual((listed['result']['total'], listed['result']['skippedCounts']['rejected']), (0, 1))
        self.assertEqual(listed['result']['skipped'], [{'path': str(self.path), 'reason': 'rejected'}])
        self.assertEqual(listed['gui']['snapshotHash'], snapshot, 'the model is not touched')
        self.assertEqual(self.post('reject', 409)['error']['reason'], 'rejected')
        self.assertEqual(self.post('apply', 409)['error']['reason'], 'rejected')
        # A rejection in this request's own place stops it whichever requestHash it names: the change prepared
        # again under that name is still the rejected change (cli_apply.rejection_of).
        self.approval.write_bytes(encode_json({**record, 'requestHash': '1' * 64}))
        self.assertEqual(self.pending()['total'], 0)
        self.assertEqual(self.post('apply', 409)['error']['reason'], 'rejected')

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([*args, '--project', str(self.app)])
        return code, out.getvalue() + err.getvalue()

    def test_a_rejection_stops_every_apply_even_without_required_approval(self):
        prepared = prepared_of(self.store, L6_NOTE)
        self.assertFalse(prepared['approvalRequirement']['required'])
        note, decision = self.design / 'note.prepared.json', self.design / 'note.approval.json'
        note.write_bytes(encode_json(prepared))
        self.assertIs(self.item('design/note.prepared.json')['result']['canReject'], True)
        self.post('reject', path='design/note.prepared.json', requestHash=prepared['requestHash'], reason='No')
        changes = self.changes()
        # The terminal's apply (no approval needed) refuses it too: the person's rejection is next to the file.
        code, said = self.cli('apply', str(note))
        self.assertNotEqual(code, 0)
        self.assertIn('APPROVAL_REJECTED', said)
        self.assertIn(str(decision.name), said)
        # The change prepared again under the same name (another requestHash) is still the rejected change.
        again = prepared_of(self.store, {**L6_NOTE, 'summary': 'Add an L6 draft feature, again'})
        self.assertNotEqual(again['requestHash'], prepared['requestHash'])
        note.write_bytes(encode_json(again))
        self.assertEqual(self.item('design/note.prepared.json', 409)['error']['reason'], 'rejected', 'off the card')
        error = self.post('apply', 409, path='design/note.prepared.json', requestHash=again['requestHash'])['error']
        self.assertEqual((error['code'], error['reason']), ('NOT_PENDING', 'rejected'))
        code, said = self.cli('apply', str(note))
        self.assertIn('APPROVAL_REJECTED', said)
        # `inspan change` of a Proposal under that name writes the plan and prepared files and stops before apply.
        proposal = self.design / 'note.proposal.json'
        proposal.write_bytes(encode_json({**L6_NOTE, 'summary': 'Add an L6 draft feature, once more'}))
        code, said = self.cli('change', str(proposal), '--replace', '--format', 'json')
        self.assertEqual(code, 2, said)
        self.assertIn('APPROVAL_REJECTED', said)
        self.assertIn('records a person', said)
        self.assertEqual(self.changes(), changes, 'nothing was applied')
        self.assertEqual(json.loads(decision.read_text(encoding='utf-8'))['reason'], 'No', 'the record is never moved')

    def test_a_rejection_without_a_name_stops_the_apply_in_words(self):
        prepared = prepared_of(self.store, L6_NOTE)
        note = self.design / 'note.prepared.json'
        note.write_bytes(encode_json(prepared))
        (self.design / 'note.approval.json').write_bytes(encode_json({'status': 'rejected', 'requestHash': 'a' * 64}))
        code, said = self.cli('apply', str(note))
        self.assertEqual(code, 2, said)
        self.assertIn('APPROVAL_REJECTED', said)
        self.assertNotIn('INTERNAL_ERROR', said)

    def test_the_shared_approval_json_stops_only_the_request_it_names(self):
        # approval.json is the place of every prepared file not named NAME.prepared.json (prepared.json,
        # rollback-prepared.json, ...): one request's rejection there does not stop another file.
        prepared = prepared_of(self.store, L6_NOTE)
        other = self.design / 'rollback-prepared.json'
        other.write_bytes(encode_json(prepared))
        shared = self.design / 'approval.json'
        shared.write_bytes(encode_json({'status': 'rejected', 'requestHash': 'b' * 64, 'approvedBy': 'Kim',
                                        'approvedAt': '2026-11-18T00:00:00Z', 'approvedVia': 'gui'}))
        code, said = self.cli('apply', str(other))
        self.assertEqual(code, 0, said)
        # A rejection of that very request there stops it.
        again = prepared_of(self.store, {**L6_NOTE, 'proposalId': 'prop_l6_note_2', 'summary': 'Add an L6 draft feature, again'})
        other.write_bytes(encode_json(again))
        shared.write_bytes(encode_json({'status': 'rejected', 'requestHash': again['requestHash']}))
        code, said = self.cli('apply', str(other))
        self.assertEqual(code, 2, said)
        self.assertIn('APPROVAL_REJECTED', said)

    def test_a_reject_without_a_reason_and_a_bad_reason(self):
        self.assertEqual(self.post('reject', 400, reason='a\x00b')['error']['code'], 'INVALID_INPUT')
        record = self.post('reject')['result']
        self.assertEqual(record['rejectedBy'], DEFAULT_NAME)
        self.assertNotIn('reason', json.loads(self.approval.read_text(encoding='utf-8')))


class TerminalOnlyTests(DecisionCase):
    def test_a_repair_request_is_shown_but_stays_in_the_terminal(self):
        apply_changeset(self.store, self.prepared, {'status': 'approved', 'requestHash': self.prepared['requestHash'],
                        'approvedBy': 'Kim', 'approvedAt': '2026-11-18T00:00:00Z', 'approvedVia': 'interactive_tty'})
        broken = self.store / 'model/nodes/n_dom_002.json'
        broken.write_bytes(broken.read_bytes().rstrip()[:-1])
        repair = prepare_restore(self.store, ['model/nodes/n_dom_002.json'])
        self.path.write_bytes(encode_json(repair))
        found = self.item()['result']
        self.assertEqual((found['canAct'], found['blockedBy'], found['approver']), (False, 'repair', None))
        self.assertIn('--approve', found['command'], 'the line to copy stays')
        for action in ('apply', 'reject'):
            error = self.post(action, 409, requestHash=repair['requestHash'])['error']
            self.assertEqual((error['code'], error['terminalOnly']), ('TERMINAL_ONLY', 'repair'), action)
        self.assertFalse(self.approval.exists())

    def test_an_erasure_stays_in_the_terminal(self):
        erasure = {'kind': 'prepared_erasure', 'nodeId': 'n_dom_002', 'requestHash': '2' * 64}
        (self.design / 'erase.prepared.json').write_bytes(encode_json(erasure))
        self.assertEqual(self.item('design/erase.prepared.json', 409)['error']['terminalOnly'], 'erasure')
        error = self.post('apply', 409, path='design/erase.prepared.json', requestHash='2' * 64)['error']
        self.assertEqual(error['code'], 'TERMINAL_ONLY')
        self.assertFalse((self.design / 'erase.approval.json').exists())


class GuardTests(DecisionCase):
    def test_the_browser_checks_hold_for_the_decisions(self):
        body = {'path': 'design/hold.prepared.json', 'requestHash': self.prepared['requestHash']}
        for headers, token in (({}, False), ({'X-Inspan-Token': 'wrong'}, True), ({'Origin': 'http://evil.example'}, True),
                               ({'Sec-Fetch-Site': 'cross-site'}, True)):
            for action in ('apply', 'reject'):
                status, data = self.request(f'/api/pending/{action}', 'POST', body, headers, token)
                self.assertEqual((status, data['error']['code']), (403, 'FORBIDDEN_ORIGIN'), (action, headers))
        self.assertFalse(self.approval.exists())

    def test_a_second_write_is_busy_at_once(self):
        self.assertTrue(gui_server.WRITE_GATE.acquire(timeout=5))
        try:
            self.assertEqual(self.post('apply', 423)['error']['code'], 'GUI_BUSY')
            self.assertEqual(self.post('reject', 423)['error']['code'], 'GUI_BUSY')
        finally:
            gui_server.WRITE_GATE.release()
        self.assertFalse(self.approval.exists())

    def test_the_routes_are_written_in_the_table(self):
        routes = sorted(pattern.pattern for method, pattern, _ in self.server.app.table if method == 'POST')
        self.assertIn('/api/pending/apply', routes)
        self.assertIn('/api/pending/reject', routes)


class ReadOnlyTests(DecisionCase):
    edit = False

    def test_a_read_only_server_shows_the_item_and_has_no_decision_route(self):
        found = self.item()
        self.assertIs(found['gui']['edit'], False)
        self.assertTrue(found['result']['canAct'], 'the request could be decided; this server does not')
        for action in ('apply', 'reject'):
            self.assertEqual(self.post(action, 404)['error']['code'], 'NOT_FOUND')
        self.assertFalse(self.approval.exists())
        self.assertNotIn('/api/pending/apply', [pattern.pattern for _, pattern, _ in self.server.app.table])


if __name__ == '__main__':
    unittest.main()
