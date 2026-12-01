"""Edge cases of repair execution, restore and rewrite.

Each case uses the real prepare/approve/apply on tests/fixtures/minimal with files broken outside Core:
a rewrite keeps the fields an update keeps,
approval of a repair is a terminal record of the exact request, the journal head never comes from
the cached index, and bytes Core cannot write back (deep nesting, a lone surrogate) are invalid JSON.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from unittest.mock import patch
import unittest

from test_repair_engine import BASELINE_PATH, DOM, DOM_PATH, RepairEngineCase
from inspan.cli import main as cli
from inspan.cli import apply as cli_apply
from inspan.gui import api as gui_api
from inspan.core import model_repair
from inspan.core import repair_proposal as repair_proposal_module
from inspan.core.apply_engine import apply_changeset, load_manifest, prepare_apply
from inspan.core.history import HistoryQuery
from inspan.core.model_repair import check_repairs
from inspan.core.model_store import INDEX_PATH, decode_json, encode_json, read_snapshot
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.repair_proposal import draft_repair_proposal
from inspan.core.repair_restore import prepare_restore
from inspan.core.validate import check_snapshot, repair_incomplete_message
from inspan.core.validate_proposal import check_proposal

VIEW = 'v_case_overview'
VIEW_PATH = f'model/views/{VIEW}.json'


def run(store, *args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(['--project', str(store), *map(str, args)])
    return code, out.getvalue() + err.getvalue()


class ReviewCase(RepairEngineCase):
    def journal_view(self):
        self.propose({'opId': 'op_view', 'action': 'update_view', 'viewId': VIEW, 'expectedRevision': 1,
                      'changes': [{'op': 'replace', 'path': '/title', 'value': 'Renamed'}]})

    def replace_proposal(self, path, node):
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_review_replace',
                'status': 'ready', 'summary': 'Rewrite a broken Node', 'questions': [],
                'operations': [{'opId': 'op_replace_001', 'action': 'replace_node', 'path': path,
                                'baseFileHash': model_repair.byte_hash((self.project / path).read_bytes()),
                                'basis': 'user_explicit', 'reason': 'Rewrite', 'node': node}]}


class KeptFieldTests(ReviewCase):
    """Apply itself keeps the fields an update keeps on a hand-built rewrite."""

    def test_a_rewrite_cannot_change_what_an_update_cannot(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        journaled = self.journal_value(DOM_PATH, self.first_tx)
        for field, value in (('key', 'DOM-777'), ('layer', 'L3'), ('type', 'other'),
                             ('createdAt', '2001-01-01T00:00:00Z'), ('updatedAt', '2001-01-01T00:00:00Z')):
            with self.subTest(field=field):
                op = self.repair_op(DOM_PATH, source='proposal', data=dict(journaled, **{field: value}))
                message = self.expect('INVALID_ENTITY', self.prepare, op)
                self.assertIn(f'keeps {field} as journaled', message)
        self.repair(self.repair_op(DOM_PATH, source='proposal', data=dict(journaled, title='Rewritten')))
        self.assertEqual(self.read(DOM_PATH)['key'], journaled['key'])

    def test_an_edge_rewrite_keeps_its_origin(self):
        path = f'model/edges/{self.edge}.json'
        self.rewrite(path, lambda d: d.update(status='maybe'))
        journaled = self.journal_value(path, self.first_tx)
        other = 'human' if journaled['origin'] != 'human' else 'ai'
        message = self.expect('INVALID_ENTITY', self.prepare,
                              self.repair_op(path, source='proposal', data=dict(journaled, origin=other)))
        self.assertIn('keeps origin as journaled', message)

    def test_a_record_must_keep_its_target_id(self):
        # The file name and the id are not checked against each other anywhere else (review M06).
        self.journal_view()
        self.truncate(VIEW_PATH)
        journaled = decode_json(encode_json(self.read_journal_view()))
        message = self.expect('INVALID_ENTITY', self.prepare,
                              self.repair_op(VIEW_PATH, source='proposal', data=dict(journaled, id='v_renamed_view')))
        self.assertIn('must keep the target id', message)

    def read_journal_view(self):
        head = self.record(VIEW_PATH)['headTransactionId']
        return self.journal_value(VIEW_PATH, head)


class StartCheckTests(ReviewCase):
    """The start check itself, told apart from the final one by a stale byte hash (review M03, M11)."""

    def test_a_key_clash_between_two_other_records_blocks_the_start(self):
        self.truncate(DOM_PATH)
        nodes = sorted(p.name for p in (self.project / 'model/nodes').iterdir() if p.name != f'{DOM}.json')
        first, second = (f'model/nodes/{name}' for name in nodes[:2])
        self.rewrite(second, lambda d: d.update(key=self.read(first)['key']))
        stale = dict(self.repair_op(DOM_PATH), beforeFileHash='0' * 64)
        message = self.expect('INVALID_MODEL', self.prepare, stale)  # not PRECONDITION_CONFLICT
        self.assertIn('duplicate node key', message)

    def test_a_rollback_repair_is_refused(self):
        self.truncate(DOM_PATH)
        change = dict(self.changeset(self.repair_op(DOM_PATH)), reverts=self.first_change)
        message = self.expect('INVALID_OPERATION', prepare_apply, self.project, change)
        self.assertIn('cannot be a rollback', message)

    def test_a_refusal_names_each_left_record_once(self):
        self.truncate(DOM_PATH)
        self.rewrite(BASELINE_PATH, lambda d: d.pop('title'))
        message = self.expect('INVALID_MODEL', self.prepare, self.repair_op(DOM_PATH))
        self.assertEqual(message.count(f'{BASELINE_PATH} (/: '), 1, message)
        self.assertNotIn(f'{BASELINE_PATH}: /: ', message)  # its own error is not listed again
        text = repair_incomplete_message([{'entity': 'node', 'id': 'n_a', 'path': 'model/nodes/n_a.json', 'cause': 'schema',
                                           'errors': [{'pointer': '/', 'message': 'x'}]}],
                                         ['model/nodes/n_a.json: /: x', 'e_9: dangling edge reference n_a -> n_b'])
        self.assertNotIn('model/nodes/n_a.json: /: x', text)
        self.assertIn('e_9: dangling edge reference', text)


class ApprovalTests(ReviewCase):
    """A repair's approval is a terminal record of the exact request shown."""

    def prepared_file(self, prepared):
        path = Path(self.project).parent / 'prepared.json'
        path.write_text(json.dumps(prepared), encoding='utf-8')
        return path

    def test_approve_refuses_a_request_that_differs_from_its_hash(self):
        self.truncate(DOM_PATH)
        prepared = self.prepare(self.repair_op(DOM_PATH))
        stripped = {'kind': 'prepared_apply', 'requestHash': prepared['requestHash']}
        with self.assertRaises(ValueError) as caught:
            cli.approve_request(stripped, 'f.json', by='agent', non_interactive=True)
        self.assertIn('does not match its requestHash', str(caught.exception))
        path = self.prepared_file(stripped)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(['approve', str(path), '--by', 'agent', '--non-interactive'])
        self.assertEqual(code, 2)
        self.assertIn('INVALID_INPUT', out.getvalue() + err.getvalue())
        # An unchanged request still records the decision.
        with patch.object(cli_apply, 'interactive', return_value=True), patch.object(cli_apply, 'confirm_interactively'):
            self.assertEqual(cli.approve_request(prepared, path, by='human', non_interactive=False)['approvedVia'],
                             'interactive_tty')

    def test_apply_refuses_an_unattended_repair_approval(self):
        self.truncate(DOM_PATH)
        prepared = self.prepare(self.repair_op(DOM_PATH))
        for via in ('non_interactive', None):
            with self.subTest(via=via):
                approval = {key: value for key, value in dict(self.approval(prepared), approvedVia=via).items()
                            if value is not None}
                message = self.expect('APPROVAL_REQUIRED', apply_changeset, self.project, prepared, approval)
                self.assertIn('approved by a human at a terminal', message)
        message = self.expect('APPROVAL_REQUIRED', apply_changeset, self.project, prepared)
        self.assertIn('a repair is approved by a human at a terminal (inspan approve', message)
        self.apply(prepared)

    def test_an_ordinary_unattended_approval_still_applies(self):
        node = self.read(BASELINE_PATH)
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_plain', 'status': 'ready',
                    'summary': 'Plain update', 'questions': [],
                    'operations': [{'opId': 'op_retitle', 'action': 'update_node', 'nodeId': node['id'],
                                    'expectedRevision': node['revision'], 'basis': 'user_explicit', 'reason': 'x',
                                    'changes': [{'op': 'replace', 'path': '/title', 'value': 'Reworded'}]}]}
        prepared = prepare_apply(self.project, compile_proposal(proposal, self.project)[0])
        approval = dict(self.approval(prepared), approvedVia='non_interactive')
        self.assertEqual(apply_changeset(self.project, prepared, approval)['status'], 'applied')


class DroppedEditTests(ReviewCase):
    """What a restore overwrites is shown where the human decides."""

    def setUp(self):
        super().setUp()
        self.rewrite(DOM_PATH, lambda d: d.update(title='Outside title', lifecycle=7))

    def test_check_names_the_edits_a_restore_drops(self):
        record = self.record(DOM_PATH)
        self.assertEqual(record['droppedEdits'], ['/title'])
        self.assertIn('restoring drops the outside edits to /title (a Proposal rewrite keeps them)', record['hint'])
        self.assertIn(f'inspan repair --draft-out repair.proposal.json {DOM_PATH}', record['commands'])

    def test_the_prompt_shows_both_diffs_and_the_dropped_edits(self):
        prepared = prepare_restore(self.project, [DOM_PATH])
        lines = cli.describe_request(prepared)
        text = '\n'.join(lines)
        self.assertIn('    vs file: /lifecycle 7 -> "draft", /revision, /title "Outside title" -> ', text)
        self.assertIn('    vs journal: /revision', text)
        self.assertIn('    drops outside edits: /title', text)

    def test_the_prompt_names_a_status_change_of_a_rewrite(self):
        path = f'model/edges/{self.edge}.json'
        self.rewrite(path, lambda d: d.update(status='maybe'))
        journaled = self.journal_value(path, self.first_tx)
        self.assertEqual(journaled['status'], 'suggested')
        prepared = self.prepare(self.repair_op(DOM_PATH),
                                self.repair_op(path, source='proposal', data=dict(journaled, status='confirmed'), index=2))
        text = '\n'.join(cli.describe_request(prepared))
        self.assertIn('vs journal: /revision, /status "suggested" -> "confirmed"', text)

    def test_the_gui_offers_the_rewrite_beside_the_restore(self):
        ctx = gui_api.GuiContext(self.project)
        repair = gui_api.project_payload(ctx)['gui']['repair']
        own = repair['byPath'][DOM_PATH]
        self.assertEqual((own['name'], own['droppedEdits']), ('repair', ['/title']))
        self.assertEqual(own['rewrite'], ctx.cli('repair', '--draft-out', 'repair.proposal.json', DOM_PATH))
        detail = gui_api.broken_payload(ctx, DOM_PATH)['gui']
        self.assertEqual(list(detail['cli'])[:2], ['repair', 'rewrite'])
        self.assertEqual(detail['repair']['droppedEdits'], ['/title'])

    def test_an_error_at_a_field_is_not_a_dropped_edit(self):
        # Review M28: `title: 5` is the record's error; restoring it is the repair, not a lost edit.
        self.rewrite(DOM_PATH, lambda d: d.update(title=5, lifecycle='draft', summary='Outside summary'))
        [summary] = prepare_restore(self.project, [DOM_PATH])['repairs']
        self.assertEqual(summary['droppedEdits'], ['/summary'])

    def test_trace_lists_the_repairs_of_each_attempt(self):
        prepared = prepare_restore(self.project, [DOM_PATH])
        result = self.apply(prepared)
        [attempt] = HistoryQuery(self.project).trace(result['changeSetId'])['transactions']
        self.assertEqual(attempt['repairs'], prepared['repairs'])


class ReadOnlyJournalTests(ReviewCase):
    """Review M22-M25: readers never save the journal index they rebuild or read."""

    def tamper_index(self):
        # A usable cached entry is reused by the gate but never by a repair, which rebuilds it.
        index = decode_json((self.project / INDEX_PATH).read_bytes())
        index['transactions'][self.first_tx]['files'].pop(DOM_PATH)
        (self.project / INDEX_PATH).write_bytes(encode_json(index))
        return (self.project / INDEX_PATH).read_bytes()

    def test_draft_and_validate_proposal_leave_the_cached_index(self):
        self.truncate(DOM_PATH)
        tampered = self.tamper_index()
        proposal, _ = draft_repair_proposal(self.project, [DOM_PATH])
        self.assertEqual((self.project / INDEX_PATH).read_bytes(), tampered)
        check_proposal(proposal, self.project)
        self.assertEqual((self.project / INDEX_PATH).read_bytes(), tampered)
        # Prepare saves the rebuilt index (it holds the write gate).
        prepare_restore(self.project, [DOM_PATH])
        self.assertNotEqual((self.project / INDEX_PATH).read_bytes(), tampered)

    def test_check_and_the_gui_read_the_index_without_saving(self):
        self.truncate(DOM_PATH)
        calls = []
        original = model_repair.transaction_index

        def recording(project, **options):
            calls.append(options.get('write', True))
            return original(project, **options)
        with patch.object(model_repair, 'transaction_index', recording), \
                patch.object(gui_api, 'transaction_index', recording):
            check_repairs(self.project)
            gui_api.project_payload(gui_api.GuiContext(self.project))
        self.assertEqual(calls, [False, False])


class UnwritableBytesTests(ReviewCase):
    """Bytes Core cannot write back are invalid JSON, so route 1 restores them."""

    def restore_bytes(self, raw):
        (self.project / DOM_PATH).write_bytes(raw)
        errors = check_snapshot(read_snapshot(self.project)).errors
        self.assertTrue(errors[0].startswith(f'{DOM_PATH}: invalid JSON: '), errors)
        self.assertEqual(self.record(DOM_PATH)['cause'], 'invalid_json')
        code, out = run(self.project, 'repair', '--check')
        self.assertEqual(code, 1, out)
        result = self.apply(prepare_restore(self.project, [DOM_PATH]))
        item = next(i for i in load_manifest(self.project, result['transactionId'])['files'] if i['path'] == DOM_PATH)
        self.assertTrue(item['beforeOpaque'])
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        return errors[0]

    def test_deep_nesting_is_invalid_json(self):
        (self.project / DOM_PATH).write_bytes(b'[' * 200000)
        proposal, _ = draft_repair_proposal(self.project, [DOM_PATH])  # shows an excerpt of the deep bytes
        self.assertEqual(proposal['operations'][0]['path'], DOM_PATH)
        self.assertIn('JSON nesting too deep', self.restore_bytes(b'[' * 200000))

    def test_a_lone_surrogate_is_invalid_json(self):
        self.assertIn('lone surrogate', self.restore_bytes(b'{"id": "\\ud800"}'))
        # Also inside a field that passes its schema: validate used to pass it, and every write then failed.
        self.rewrite(BASELINE_PATH, lambda d: d.update(title='ok'))
        raw = (self.project / BASELINE_PATH).read_bytes().replace(b'"ok"', b'"\\udfff"')
        (self.project / BASELINE_PATH).write_bytes(raw)
        self.assertTrue(any('lone surrogate' in e for e in check_snapshot(read_snapshot(self.project)).errors))
        self.assertEqual(decode_json(b'{"a": "\\ud83d\\ude00", "b": "\\\\ud800"}'), {'a': '\U0001f600', 'b': '\\ud800'})


if __name__ == '__main__':
    unittest.main()
