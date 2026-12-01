"""GET /api/pending (gui_pending): prepared requests in <app>/design/ that wait for a person, read-only."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
import shlex
import unittest
import unittest.mock

from project_support import MINIMAL_PROPOSALS, minimal_project
from test_gui_server import ServerCase
from inspan.gui import pending as gui_pending
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.gui.api import GuiContext, json_body
from inspan.gui.pending import PENDING_BYTES, SHOWN, SKIPPED_SHOWN, pending_payload
from inspan.core.model_store import document_hash, encode_json
from inspan.core.proposal_compiler import compile_proposal

HOLD = MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json'


def prepared_for(store):
    changeset, _ = compile_proposal(json.loads(HOLD.read_text(encoding='utf-8')), store)
    return prepare_apply(store, changeset)


def rehash(prepared):
    body = {key: value for key, value in prepared.items() if key != 'requestHash'}
    return {**body, 'requestHash': document_hash(body)}


class PendingTests(unittest.TestCase):
    def setUp(self):
        self.store = minimal_project(self)
        self.app = self.store.parent
        self.design = self.app / 'design'
        self.design.mkdir()
        self.prepared = prepared_for(self.store)
        self.path = self.design / 'hold.prepared.json'
        self.path.write_bytes(encode_json(self.prepared))

    def pending(self):
        return pending_payload(GuiContext(self.store))['result']

    def test_a_prepared_request_is_listed_with_its_words_and_the_one_line_to_copy(self):
        result = self.pending()
        self.assertEqual(result['total'], 1)
        item = result['items'][0]
        self.assertEqual(item['path'], str(self.path))
        self.assertEqual(item['name'], 'design/hold.prepared.json')
        self.assertEqual(item['summary'], self.prepared['changeSet']['trigger']['reason'])
        self.assertEqual(item['counts'], {'node.create': 1, 'node.update': 1, 'edge.create': 1})
        self.assertEqual((item['approvalRequired'], item['hash8'], item['changeSetId']),
                         (True, self.prepared['requestHash'][:8], self.prepared['changeSet']['id']))
        self.assertEqual(item['impactCount'], len(self.prepared['impacts']))
        self.assertRegex(item['preparedAt'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
        # The approval file `inspan change` names: NAME.approval.json next to NAME.prepared.json.
        self.assertEqual(item['command'], ' '.join(['inspan', 'apply', shlex.quote(str(self.path)), '--approve', '--approval',
                                                    shlex.quote(str(self.design / 'hold.approval.json')),
                                                    '--project', shlex.quote(str(self.app))]))
        self.assertEqual(result['skippedCounts'], dict.fromkeys(gui_pending.REASONS, 0))
        self.assertEqual(result['reviewOpen'], 0, 'no review batch waits')

    def test_a_request_without_required_approval_gets_the_plain_apply_line_and_prepared_json_its_default_approval(self):
        self.assertEqual(gui_pending.command(GuiContext(self.store), self.design / 'prepared.json', True),
                         f"inspan apply {shlex.quote(str(self.design / 'prepared.json'))} --approve --project {shlex.quote(str(self.app))}")
        self.assertEqual(gui_pending.command(GuiContext(self.store), self.path, False),
                         f'inspan apply {shlex.quote(str(self.path))} --project {shlex.quote(str(self.app))}')

    def test_an_applied_request_leaves_the_list_and_is_only_counted(self):
        apply_changeset(self.store, self.prepared, {'status': 'approved', 'requestHash': self.prepared['requestHash'],
                                                    'approvedBy': 'test', 'approvedAt': '2026-11-17T00:00:00Z'})
        result = self.pending()
        self.assertEqual((result['total'], result['items'], result['skipped']), (0, [], []))
        self.assertEqual(result['skippedCounts']['applied'], 1)

    def test_files_that_cannot_be_listed_are_counted_and_named_by_reason(self):
        sub = self.design / 'sub'
        sub.mkdir()
        (sub / 'edited.prepared.json').write_bytes(encode_json({**self.prepared, 'warnings': ['edited']}))
        (sub / 'other.prepared.json').write_bytes(encode_json(rehash({**self.prepared, 'projectRoot': '/elsewhere/.inspan'})))
        (self.design / 'erase.prepared.json').write_bytes(encode_json({'kind': 'prepared_erasure', 'nodeId': 'n_dom_002'}))
        (self.design / 'prepared.json').write_text('{not json', encoding='utf-8')
        (self.design / 'notes.json').write_text('{}', encoding='utf-8')  # another name: never read
        result = self.pending()
        self.assertEqual(result['total'], 1)
        counts = {reason: n for reason, n in result['skippedCounts'].items() if n}
        self.assertEqual(counts, {'changed': 1, 'other_project': 1, 'other_kind': 1, 'unreadable': 1})
        self.assertEqual({(os.path.basename(item['path']), item['reason']) for item in result['skipped']},
                         {('edited.prepared.json', 'changed'), ('other.prepared.json', 'other_project'),
                          ('erase.prepared.json', 'other_kind'), ('prepared.json', 'unreadable')})

    def test_a_request_whose_target_moved_no_longer_rebuilds_and_is_stale(self):
        node = self.store / 'model/nodes/n_dom_002.json'
        record = json.loads(node.read_text(encoding='utf-8'))
        node.write_bytes(encode_json({**record, 'title': record['title'] + ' (edited)'}))
        result = self.pending()
        self.assertEqual(result['total'], 0)
        self.assertEqual(result['skipped'], [{'path': str(self.path), 'reason': 'stale'}])

    def test_stale_is_exactly_when_apply_refuses_with_precondition_conflict(self):
        from inspan.core.apply_engine import ApplyError
        approval = {'status': 'approved', 'requestHash': self.prepared['requestHash'], 'approvedBy': 'test',
                    'approvedAt': '2026-11-17T00:00:00Z'}
        node = self.store / 'model/nodes/n_dom_002.json'
        node.write_bytes(node.read_bytes().rstrip() + b'\n\n')  # bytes only: the request rebuilds as it was
        self.assertEqual((self.pending()['total'], self.pending()['skipped']), (1, []))
        config_path = self.store / 'config.json'
        original = config_path.read_bytes()
        config = json.loads(original)
        config['approval']['defaultMode'] = 'strict' if config['approval']['defaultMode'] != 'strict' else 'balanced'
        config_path.write_bytes(encode_json(config))
        self.assertEqual(self.pending()['skipped'], [{'path': str(self.path), 'reason': 'stale'}])
        with self.assertRaises(ApplyError) as refused:
            apply_changeset(self.store, self.prepared, approval)
        self.assertEqual(refused.exception.code, 'PRECONDITION_CONFLICT')
        config_path.write_bytes(original)
        self.assertEqual(self.pending()['total'], 1)
        self.assertEqual(apply_changeset(self.store, self.prepared, approval)['status'], 'applied')

    def test_the_scan_stays_in_design_and_one_folder_below_and_follows_no_link(self):
        work = self.design / 'gui'
        (work / 'sess').mkdir(parents=True)
        (work / 'x.prepared.json').write_bytes(encode_json(self.prepared))  # the work folder: the Review tab's
        (work / 'sess' / 'prepared.json').write_bytes(encode_json(self.prepared))
        deep = self.design / 'a' / 'b'
        deep.mkdir(parents=True)
        (deep / 'deep.prepared.json').write_bytes(encode_json(self.prepared))
        (self.design / 'link.prepared.json').symlink_to(self.path)
        (self.design / 'linked').symlink_to(deep, target_is_directory=True)
        (self.design / '.hidden').mkdir()
        (self.design / '.hidden' / 'h.prepared.json').write_bytes(encode_json(self.prepared))
        self.assertEqual([item['path'] for item in self.pending()['items']], [str(self.path)])

    def test_no_design_folder_lists_nothing_and_the_answer_is_bounded(self):
        for at in range(SHOWN + 5):
            (self.design / f'copy{at:02d}-{"x" * 120}.prepared.json').write_bytes(encode_json(self.prepared))
        answer = pending_payload(GuiContext(self.store))
        self.assertEqual(answer['result']['total'], SHOWN + 6)
        self.assertLessEqual(len(answer['result']['items']), SHOWN)
        self.assertLessEqual(len(json_body(answer)), PENDING_BYTES)
        self.assertLessEqual(len(answer['result']['skipped']), SKIPPED_SHOWN)
        for path in self.design.iterdir():
            path.unlink()
        self.design.rmdir()
        self.assertEqual(self.pending()['items'], [])

    def applied_copies(self, n):
        """n prepared files, newer than the waiting one, whose ChangeSet (chg_0042) is in the model's history: applied."""
        applied = rehash({**self.prepared, 'changeSet': {**self.prepared['changeSet'], 'id': 'chg_0042'}})
        when = os.stat(self.path).st_mtime + 10
        for at in range(n):
            path = self.design / f'old{at:03d}.prepared.json'
            path.write_bytes(encode_json(applied))
            os.utime(path, (when + at, when + at))

    def test_applied_files_do_not_push_an_older_waiting_request_out(self):
        self.applied_copies(gui_pending.READ_FILES + 1)
        result = self.pending()
        self.assertEqual(result['total'], 1, 'the older request still waits and is listed')
        self.assertEqual(result['items'][0]['path'], str(self.path))
        self.assertEqual(result['skippedCounts']['applied'], gui_pending.READ_FILES + 1)
        self.assertFalse(result['cut'])

    def test_files_that_are_not_applied_count_toward_the_cap_and_a_cut_scan_says_so(self):
        for at in range(gui_pending.READ_FILES):
            path = self.design / f'edited{at:03d}.prepared.json'
            path.write_bytes(encode_json({**self.prepared, 'warnings': ['edited']}))
            os.utime(path, (os.stat(self.path).st_mtime + 10 + at,) * 2)
        result = self.pending()
        self.assertEqual((result['total'], result['skippedCounts']['changed'], result['cut']), (0, gui_pending.READ_FILES, True),
                         'the cap counts files that are not applied; the waiting request is past it, and the answer says it was cut')

    def test_bytes_read_at_once_are_bounded_and_the_next_answer_goes_on(self):
        self.applied_copies(30)
        size = self.path.stat().st_size
        with unittest.mock.patch.object(gui_pending, 'READ_BYTES', size * 10):
            ctx = GuiContext(self.store)
            first = pending_payload(ctx)['result']
            self.assertEqual((first['total'], first['cut'], first['skippedCounts']['applied']), (0, True, 10))
            for _ in range(3):
                result = pending_payload(ctx)['result']
            self.assertEqual((result['total'], result['cut'], result['skippedCounts']['applied']), (1, False, 30),
                             'files read before are not read again, so each answer reads further')

    def test_nothing_is_written(self):
        before = {path: path.read_bytes() for path in self.app.rglob('*') if path.is_file() and 'cache' not in path.parts
                  and path.name != '.inspan.lock'}
        self.pending()
        after = {path: path.read_bytes() for path in self.app.rglob('*') if path.is_file() and 'cache' not in path.parts
                 and path.name != '.inspan.lock'}
        self.assertEqual(before, after)


class PendingRouteTests(ServerCase):
    def test_the_route_answers_the_list(self):
        design = self.project.parent / 'design'
        design.mkdir(exist_ok=True)
        (design / 'hold.prepared.json').write_bytes(encode_json(prepared_for(self.project)))
        found = self.json('/api/pending')
        self.assertEqual(found['result']['total'], 1)
        self.assertIn('--approve', found['result']['items'][0]['command'])


if __name__ == '__main__':
    unittest.main()
