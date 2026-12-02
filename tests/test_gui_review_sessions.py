"""Review queue, write side: POST /api/review/sessions, POST .../abandon and the two session reads.

With `inspan gui` (the review writes are on unless `--read-only`) the server checks the decisions of a batch, runs
Core's compile and prepare, and only then writes one session folder under the work folder; approval and apply stay
in a terminal. What is held here: the write surface is exactly three POST routes that `--read-only` leaves out; every blocked item comes
in one 409 and nothing is on disk; what the server prepares is what `inspan compile` and `inspan prepare` make;
the five session states are computed from the files; no model record is written.

Defers and the views of the queue are in tests/test_gui_review_defers.py.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import ast
import contextlib
from datetime import datetime, timedelta, timezone
import io
import itertools
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import threading
import types
import unicodedata
import unittest
from unittest.mock import patch

from test_gui_review import CONTRACT, DOM, FEAT, PRD, UX, ReviewCase, priority_fixture, shape
from inspan.cli import main as cli
from inspan.gui import api as gui_api
from inspan.gui import pending as gui_pending
from inspan.gui import review as gui_review
from inspan.gui import server as gui_server
from inspan.gui import sessions as gui_sessions
from inspan.core.apply_engine import ApplyError, apply_changeset
from inspan.core.query import ModelQuery, bundled_schema
from inspan.gui.server import make_server
from inspan.core.model_store import encode_json, manifest_checksum, project_access
from inspan.core.proposal_compiler import compile_proposal

START = datetime(2026, 11, 10, 1, 30, tzinfo=timezone.utc)
SOURCE = Path(__file__).resolve().parents[1] / 'src/inspan'
SESSIONS, DEFERS = '/api/review/sessions', '/api/review/defers'
WRITE_ROUTES = [('POST', '/api/export'), ('POST', '/api/pending/apply'), ('POST', '/api/pending/reject'), ('POST', '/api/review/defers'),
                ('POST', '/api/review/sessions'), ('POST', '/api/review/sessions/(?P<id>[A-Za-z0-9_-]{3,80})/abandon'),
                ('POST', '/api/deferred/accept'), ('POST', '/api/deferred/rollback')]
SESSION_FILES = ['draft.json', 'proposal.json', 'plan.json', 'prepared.json', 'session.json']
WINDOWS_DEVICES = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{n}' for n in range(1, 10)), *(f'LPT{n}' for n in range(1, 10))}


def decide(edge_id, decision='confirm', revision=1, **more):
    return {'edgeId': edge_id, 'decision': decision, 'revision': revision, **more}


def approval_of(prepared):
    """The approval record a test stands in for the human with (as tests/synthetic_graph.py `fixture_approval`)."""
    return {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-human',
            'approvedAt': '2026-11-10T00:00:00Z'}


class SessionCase(ReviewCase):
    """The priority fixture of the read side, served with the review writes (`serve(edit=True)` or `start()`).

    The clock and the random part of a name are the test's: the n-th record is made n seconds after START
    and its name ends in the n-th number, so nothing here depends on when or how fast a test runs. A test
    that changes model files by hand calls `changed()` (the server's own probe is one stat of each folder,
    held by tests/test_gui_api.py); `apply` goes through Core as a person's `inspan apply` does.
    """

    def setUp(self):
        super().setUp()
        priority_fixture(self)
        ticks, names = itertools.count(), itertools.count(1)
        for name, stand_in in (('utc_now', lambda: START + timedelta(seconds=next(ticks))),
                               ('new_token', lambda: f'{next(names):08x}')):
            patcher = patch.object(gui_sessions, name, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    @property
    def work(self):
        return self.app / 'design' / 'gui'  # the default work folder of the project a test serves now

    def prepare(self, *decisions, status=200, **more):
        answer = self.post(SESSIONS, {'decisions': list(decisions), **more}, status)
        return answer['result'] if status == 200 else answer['error']

    def keys_of(self, node_ids):
        """The keys of Nodes as the model files have them, in the order of the IDs."""
        return [json.loads((self.project / f'model/nodes/{node}.json').read_text(encoding='utf-8'))['key'] for node in node_ids]

    def card(self, session_id, status=200):
        answer = self.get(f'{SESSIONS}/{session_id}', status)
        return answer['result'] if status == 200 else answer['error']

    def abandon(self, session_id, status=200, body=None):
        answer = self.post(f'{SESSIONS}/{session_id}/abandon', {} if body is None else body, status)
        return answer['result'] if status == 200 else answer['error']

    def sessions(self):
        return self.get(SESSIONS)['result']

    def states(self):
        return {item['id']: item['state'] for item in self.sessions()['items']}

    def views(self):
        return self.get('/api/review/summary')['result']['views']

    def on_disk(self, root=None):
        """Every file and folder below the work folder, or None when it does not exist."""
        root = root or self.work
        return sorted(path.relative_to(root).as_posix() for path in root.rglob('*')) if root.exists() else None

    def store(self):
        """Every file below .inspan except the derived cache, with its bytes."""
        return {path.relative_to(self.project).as_posix(): path.read_bytes() for path in sorted(self.project.rglob('*'))
                if path.is_file() and path.relative_to(self.project).parts[0] != 'cache'}

    def document(self, session_id, name):
        return json.loads((self.work / session_id / name).read_text(encoding='utf-8'))

    def apply(self, session_id):
        """What a person does in a terminal: approve the prepared request and apply it (Core, never GUI code)."""
        prepared = self.document(session_id, 'prepared.json')
        return apply_changeset(self.project, prepared, approval_of(prepared) if prepared['approvalRequirement']['required'] else None)

    def changed(self):
        """The served model is read again, as after the page's "model changed" refresh."""
        self.server.app.ctx.cache.current(force=True)

    def rewrite(self, relative, change):
        """Change one record of the store by hand, then have the server read the model again."""
        path = self.project / relative
        document = json.loads(path.read_text(encoding='utf-8'))
        change(document)
        path.write_bytes(encode_json(document))
        self.changed()

    def bump(self, edge_id, file=None):
        self.rewrite(f'model/edges/{file or edge_id}.json', lambda edge: edge.update(revision=edge['revision'] + 1))

    def approval_mode(self, **approval):
        """Set Config `approval` before the server starts (written as the fixture's own files are)."""
        path = self.project / 'config.json'
        config = json.loads(path.read_text(encoding='utf-8'))
        config['approval'] = {'requiresExplicitApprovalFor': ['destructive_change'], **approval}
        path.write_bytes(encode_json(config))


class RouteTableTests(SessionCase):
    def posts(self):
        self.assertEqual({method for method, _, _ in self.server.app.table}, {'GET', 'POST'})
        return sorted((method, pattern.pattern) for method, pattern, _ in self.server.app.table if method != 'GET')

    def test_the_post_routes_are_export_alone_with_read_only_and_otherwise_exactly_seven_more(self):
        """The three review writes, the two decisions of the pending card's panel (tests/test_gui_approve.py) and the
        two of its deferred-review section (accept, rollback)."""
        self.start('--read-only')
        self.assertEqual(self.posts(), WRITE_ROUTES[:1])
        self.start()
        self.assertEqual(self.posts(), sorted(WRITE_ROUTES))
        self.serve()  # a server made in code asks for the writes or has none
        self.assertEqual(self.posts(), WRITE_ROUTES[:1])

    def test_with_read_only_the_write_paths_answer_405_and_404_and_the_project_says_the_mode(self):
        self.start('--read-only')
        project = self.get('/api/project')['gui']
        self.assertIs(project['edit'], False)
        self.assertEqual(project['workDir'], str(self.work))
        self.assertEqual(self.post(SESSIONS, {'decisions': [decide('e_x08')]}, 405)['error']['code'], 'METHOD_NOT_ALLOWED')
        self.assertEqual(self.post(DEFERS, {'items': [{'edgeId': 'e_x08', 'revision': 1, 'action': 'defer'}]}, 404)['error']['code'],
                         'NOT_FOUND')
        self.assertEqual(self.post(f'{SESSIONS}/20261110T013000Z-00000001/abandon', {}, 404)['error']['code'], 'NOT_FOUND')
        self.assertIsNone(self.on_disk())
        # The reads answer on every server.
        self.assertEqual(self.sessions()['total'], 0)
        self.assertEqual(self.get(f'{SESSIONS}/20261110T013000Z-00000001', 404)['error']['code'], 'NOT_FOUND')
        self.start()
        self.assertIs(self.get('/api/project')['gui']['edit'], True)
        self.assertEqual(self.prepare(decide('e_x08'))['state'], 'open')
        # A path keeps the methods it has: the reads of a write path, and any other method, are 405.
        self.assertEqual(self.get(DEFERS, 405)['error']['code'], 'METHOD_NOT_ALLOWED')
        for method in ('PUT', 'DELETE', 'PATCH'):
            self.assertEqual(self.get(SESSIONS, 405, method=method)['error']['code'], 'METHOD_NOT_ALLOWED')
        self.assertEqual(self.request(SESSIONS, method='HEAD'), (200, b''))

    def test_the_write_routes_refuse_what_post_export_refuses(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        before = self.on_disk()
        bodies = {'/api/export': {'kind': 'report', 'report': 'overview', 'format': 'markdown', 'path': 'overview.md'},
                  SESSIONS: {'decisions': [decide('e_x02', 'reject')]},
                  DEFERS: {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]},
                  f'{SESSIONS}/{session}/abandon': {}}
        refusals = {'no token': {'token': False},
                    'another token': {'headers': {'X-Inspan-Token': 'x' * 43}},
                    'a foreign Origin': {'headers': {'Origin': 'http://evil.example'}},
                    'a cross-site request': {'headers': {'Sec-Fetch-Site': 'cross-site'}},
                    'a same-site request': {'headers': {'Sec-Fetch-Site': 'same-site'}},
                    'a foreign Host': {'headers': {'Host': f'evil.example:{self.port}'}},
                    'a Host without the port': {'headers': {'Host': '127.0.0.1'}}}
        # Authorization must reject the headers before reading the declared body. Sending
        # no body also avoids racing an early response/close with http.client's second send.
        with patch.object(gui_server.Handler, '_body', side_effect=AssertionError('unauthorized body read')) as read_body:
            for name, options in refusals.items():
                expected = None
                for path, body in bodies.items():
                    with self.subTest(refusal=name, path=path):
                        headers = {'Content-Type': 'application/json',
                                   'Content-Length': str(len(json.dumps(body).encode('utf-8'))),
                                   **options.get('headers', {})}
                        answer = self.request(path, method='POST', token=options.get('token', True), headers=headers)
                        status, data = answer
                        self.assertEqual((status, json.loads(data)['error']['code']), (403, 'FORBIDDEN_ORIGIN'))
                        if expected is None:
                            expected = answer
                        self.assertEqual(answer, expected)
            read_body.assert_not_called()
        self.assertEqual(self.on_disk(), before)
        self.assertFalse((self.app / 'design' / 'docs').exists())
        self.assertEqual(self.card(session)['state'], 'open')
        # The same origin and the page's own headers are taken.
        own = {'Origin': f'http://127.0.0.1:{self.port}', 'Sec-Fetch-Site': 'same-origin'}
        self.assertEqual(self.post(f'{SESSIONS}/{session}/abandon', {}, headers=own)['result']['state'], 'abandoned')

    def test_the_gui_command_hands_edit_and_work_dir_to_the_server(self):
        def run(*options):
            with patch.object(gui_server, 'serve', return_value=None) as serve, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(['gui', '--project', str(self.app), '--no-browser', *options]), 0)
            return serve.call_args.kwargs

        self.assertEqual({key: run()[key] for key in ('edit', 'work_dir')}, {'edit': True, 'work_dir': None})
        elsewhere = self.app / 'elsewhere'
        self.assertEqual({key: run('--read-only', '--work-dir', str(elsewhere))[key] for key in ('edit', 'work_dir')},
                         {'edit': False, 'work_dir': elsewhere})
        self.assertEqual({key: run('--work-dir', str(elsewhere))[key] for key in ('edit', 'work_dir')},
                         {'edit': True, 'work_dir': elsewhere})

    def test_the_gui_command_has_the_review_writes_on_unless_read_only(self):
        """`inspan gui` serves the review writes; `--read-only` serves without them."""
        parse = cli.parser().parse_args
        for options, edit in (((), True), (('--read-only',), False)):
            self.assertIs(parse(['gui', *options]).edit, edit, options)
        # The help says it too: the command line in `inspan --help`, the two options in `inspan gui --help`.
        self.assertIn("review writes and the pending card's approve, apply and reject on; --read-only turns them off",
                      ' '.join(cli.parser().format_help().split()))
        with contextlib.redirect_stdout(io.StringIO()) as shown, self.assertRaises(SystemExit):
            cli.main(['gui', '--help'])
        words = ' '.join(shown.getvalue().split())
        self.assertIn('[--read-only]', words)
        self.assertIn('the pending card approves, applies and rejects nothing (default: writes on)', words)

    def test_a_work_dir_is_written_with_the_review_writes_and_read_with_read_only(self):
        elsewhere = self.app / 'review work'
        self.serve(edit=True, work_dir=elsewhere)
        made = self.prepare(decide('e_x08'))
        self.assertEqual(Path(made['folder']), elsewhere / made['id'])
        self.assertEqual(self.on_disk(elsewhere), [made['id'], *sorted(f'{made["id"]}/{name}' for name in SESSION_FILES)])
        self.assertIsNone(self.on_disk())  # the default folder was not made
        self.assertEqual(self.get('/api/project')['gui']['workDir'], str(elsewhere))
        self.start('--read-only', '--work-dir', str(elsewhere))
        listed = self.get(SESSIONS)
        self.assertEqual(([item['id'] for item in listed['result']['items']], listed['gui']['edit']), ([made['id']], False))
        self.assertEqual(self.views()['batched'], 1)
        self.serve()  # the default folder: that session is not there
        self.assertEqual((self.sessions()['total'], self.views()['batched']), (0, 0))

    def test_a_work_dir_under_the_home_folder_or_relative_to_the_start_folder_is_one_absolute_path(self):
        home = self.app / 'home'
        home.mkdir()
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.app)  # the folder the server is started in
        with patch.dict(os.environ, {'HOME': str(home), 'USERPROFILE': str(home)}):
            self.serve(edit=True, work_dir=Path('~') / 'inspan-work')
        self.assertEqual(self.get('/api/project')['gui']['workDir'], str(home / 'inspan-work'))
        made = self.prepare(decide('e_x08'))
        self.assertEqual((made['folder'], (home / 'inspan-work' / made['id'] / 'session.json').is_file()), (str(home / 'inspan-work' / made['id']), True))
        self.assertFalse((self.app / '~').exists())  # not a folder called ~ where the server started
        # A relative path is of the folder the server was started in, and stays there wherever the process goes.
        expected = Path.cwd() / 'rel' / 'gui'
        self.serve(edit=True, work_dir=Path('rel') / 'gui')
        os.chdir(home)
        made = self.prepare(decide('e_x02', 'reject'))
        self.assertEqual((made['folder'], self.sessions()['workDir']), (str(expected / made['id']), str(expected)))
        self.assertTrue((expected / made['id'] / 'session.json').is_file())
        self.assertFalse((home / 'rel').exists())
        for line in (made['commands']['run'], made['commands']['approve'], made['commands']['apply']):  # lines that work in any terminal
            self.assertTrue(Path(shlex.split(line)[2]).is_absolute(), line)

    def test_a_work_dir_inside_managed_data_is_refused_at_start_and_the_port_is_free_again(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        for folder in (self.project / 'gui', self.project, self.app / '.inspan.lock' / 'gui', self.app / '.git' / 'gui',
                       self.app / '.GIT' / 'gui', self.app / 'design' / '.Inspan' / 'gui'):
            for edit in (False, True):
                with self.subTest(folder=folder, edit=edit), self.assertRaisesRegex(ValueError, '--work-dir must be outside'):
                    make_server(self.project, port, edit=edit, work_dir=folder)
        self.assertFalse((self.project / 'gui').exists())
        make_server(self.project, port).server_close()

    @unittest.skipUnless(hasattr(os, 'symlink') and os.name != 'nt', 'needs symbolic links')
    def test_a_work_dir_that_became_a_link_into_the_store_is_not_written(self):
        self.serve(edit=True)
        self.work.parent.mkdir(parents=True)
        os.symlink(self.project / 'model', self.work)
        before, model = self.store(), sorted((self.project / 'model').iterdir())
        # The request is not at fault, so this is no 400: the folder the server writes to cannot be written.
        error = self.prepare(decide('e_x08'), status=500)
        self.assertEqual((error['code'], error['folder'], error['written']), ('WORK_WRITE_FAILED', str(self.work), []))
        self.assertIn('--work-dir must be outside', error['message'])
        self.assertEqual(self.post(DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]}, 500)['error']['code'],
                         'WORK_WRITE_FAILED')
        self.assertEqual((self.store(), sorted((self.project / 'model').iterdir())), (before, model))  # no folder made there either

    def test_a_work_dir_that_is_no_folder_and_cannot_become_one_is_refused_at_start_and_the_port_is_free_again(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        taken = self.app / 'notes.txt'
        taken.write_text('a file', encoding='utf-8')
        places = [taken, taken / 'gui', taken / 'deeper' / 'gui']
        if hasattr(os, 'symlink') and os.name != 'nt':
            os.symlink(self.app / 'not-there', self.app / 'dangling')
            places += [self.app / 'dangling', self.app / 'dangling' / 'gui']
        for folder in places:
            for edit in (False, True):
                with self.subTest(folder=folder, edit=edit), self.assertRaisesRegex(ValueError, '--work-dir must be a folder'):
                    make_server(self.project, port, edit=edit, work_dir=folder)
        make_server(self.project, port).server_close()
        # The command line: exit 2 and INVALID_INPUT, as for every other bad value.
        said = io.StringIO()
        with (contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said),
              patch.object(gui_server.Server, 'serve_forever', side_effect=AssertionError('the server started'))):
            code = cli.main(['gui', '--project', str(self.app), '--no-browser', '--port', str(port), '--work-dir', str(taken)])
        self.assertEqual((code, json.loads(said.getvalue())['error']['code']), (2, 'INVALID_INPUT'))
        self.assertEqual(taken.read_text(encoding='utf-8'), 'a file')
        self.assertFalse((self.app / 'not-there').exists())
        # A folder that is not there yet, below folders that are not there yet, is taken and not made at the start.
        fresh = self.app / 'one' / 'two' / 'gui'
        make_server(self.project, port, edit=True, work_dir=fresh).server_close()
        self.assertFalse((self.app / 'one').exists())


VALID = {'decisions': [decide('e_x08', note='checked')], 'supersedes': None}


class BodyTests(SessionCase):
    """Every field of a body is checked before anything is read from the model; a refused body writes nothing."""

    def refused(self, path, body, status=400, code='INVALID_INPUT', **options):
        found, data = self.request(path, method='POST', body=body, **options)
        self.assertEqual((found, json.loads(data)['error']['code']), (status, code), (path, str(body)[:200], data[:300]))

    def test_a_body_that_is_no_json_object_of_the_right_type_and_size_is_refused(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_i01'))['id']
        before = self.on_disk()
        json_type = {'Content-Type': 'application/json'}
        ran = AssertionError('a handler was handed a body that is no JSON object')
        for path in (SESSIONS, DEFERS, f'{SESSIONS}/{session}/abandon'):
            # The server refuses these itself: no handler runs (one that did would answer 500 here).
            with patch.object(gui_sessions, 'create_session', side_effect=ran), patch.object(gui_sessions, 'save_defers', side_effect=ran), \
                    patch.object(gui_sessions, 'abandon_session', side_effect=ran):
                for raw in (b'[]', b'"decisions"', b'7', b'null', b'true', b'[{"decisions": []}]', b'{', b'', b'\xff\xfe',
                            b'{"decisions": NaN', b'[' * 100000):
                    self.refused(path, raw, headers=json_type)
            good = json.dumps(VALID).encode('utf-8')
            for kind in ({'Content-Type': 'text/plain'}, {'Content-Type': 'application/x-www-form-urlencoded'},
                         {'Content-Type': 'multipart/form-data'}, {}):
                self.refused(path, good, headers=kind)
            # The declared length is refused before a byte of the body is read.
            self.refused(path, b'{}', 413, 'PAYLOAD_TOO_LARGE', headers={**json_type, 'Content-Length': str(4 * 1024 * 1024 + 1)})
            self.refused(path, b'{}', headers={**json_type, 'Content-Length': '-1'})
        self.assertEqual(self.on_disk(), before)

    def test_a_batch_with_a_field_of_another_type_or_an_unsafe_id_is_refused(self):
        self.serve(edit=True)
        one = decide('e_x08')
        bodies = [{}, {'decisions': None}, {'decisions': {}}, {'decisions': 'e_x08'}, {'decisions': [one], 'approve': True},
                  {'decisions': [one], 'by': 'someone'}, {'decisions': [one], 'approval': {'status': 'approved'}},
                  {'decisions': [[one]]}, {'decisions': ['e_x08']}, {'decisions': [None]}, {'decisions': [one, 7]},
                  {'decisions': [{**one, 'status': 'confirmed'}]}, {'decisions': [{**one, 'approvedBy': 'someone'}]}]
        for edge_id in (None, 7, '', 'ab', ['e_x08'], {'id': 'e_x08'}, '../../etc/passwd', 'e_x08/../e_x02', '..', 'e x08', 'e_x08\n',
                        'e_x08\x00', '%2e%2e%2fe_x08', 'C:\\e_x08', 'e_x08.json', 'x' * 81, 'x' * 5000, 'é_x08'):
            bodies.append({'decisions': [{**one, 'edgeId': edge_id}]})
        bodies.append({'decisions': [{key: value for key, value in one.items() if key != 'edgeId'}]})
        for decision in (None, 7, 'defer', 'undefer', 'approve', 'apply', 'confirmed', 'Confirm', ['confirm'], ''):
            bodies.append({'decisions': [{**one, 'decision': decision}]})
        for revision in (None, 0, -1, '1', 1.0, 1.5, True, [1], 2 ** 53 + 1, 10 ** 400):
            bodies.append({'decisions': [{**one, 'revision': revision}]})
        for note in (7, ['a'], {'text': 'a'}, True, 'x' * 491, '한' * 491, 'x' * 5000):
            bodies.append({'decisions': [{**one, 'note': note}]})
        for supersedes in (7, '', 'ab', '../x', 'x' * 58, ['20261110T013000Z-00000001'], 'a/b', 'defers/x'):
            bodies.append({'decisions': [one], 'supersedes': supersedes})
        for body in bodies:
            self.refused(SESSIONS, body)
        self.refused(SESSIONS, b'{"decisions": [{"edgeId": "e_x08", "decision": "confirm", "revision": 1, "note": "\\ud800"}]}',
                     headers={'Content-Type': 'application/json'})  # a lone surrogate cannot be stored as UTF-8
        self.assertIsNone(self.on_disk())
        self.assertEqual(self.prepare(*VALID['decisions'])['state'], 'open')  # the server still answers

    def test_a_note_that_cannot_be_stored_as_utf8_is_refused_with_the_body_before_anything_is_read(self):
        self.serve(edit=True)
        bodies = {SESSIONS: b'{"decisions": [{"edgeId": "e_x08", "decision": "confirm", "revision": 1, "note": "x\\ud800"}]}',
                  DEFERS: b'{"items": [{"edgeId": "e_x08", "revision": 1, "action": "defer", "note": "x\\ud800"}]}'}
        # The note is refused as a part of the body: the work folder is not looked at and nothing is compiled, so a
        # refused request cannot leave a folder (`defers/`, the work folder) behind.
        with (patch.object(gui_sessions, 'work_state', side_effect=AssertionError('the work folder was read')),
              patch.object(gui_sessions, 'compile_proposal', side_effect=AssertionError('compile ran'))):
            for path, body in bodies.items():
                status, data = self.request(path, method='POST', body=body, headers={'Content-Type': 'application/json'})
                error = json.loads(data)['error']
                self.assertEqual((status, error['code'], error['message']),
                                 (400, 'INVALID_INPUT', 'note must be text that can be stored as UTF-8'), path)
        self.assertIsNone(self.on_disk())

    def test_a_batch_holds_one_to_fifty_decisions(self):
        self.assertEqual(gui_sessions.REVIEW_BATCH_MAX, 50)
        for number in range(51):
            self.edge(f'e_many_{number:02d}', self.node(f'n_many_{number:02d}', 'L3'), 'n_hub_a')
        self.serve(edit=True)
        self.assertEqual(self.get('/api/review/summary')['result']['batchMax'], 50)
        many = [decide(f'e_many_{number:02d}', 'reject') for number in range(51)]
        for body in ({'decisions': []}, {'decisions': many}, {'decisions': many + many}):
            self.refused(SESSIONS, body)
        self.assertIsNone(self.on_disk())
        made = self.prepare(*many[:50])
        self.assertEqual((made['counts'], len(made['decisions'])), ({'confirm': 0, 'reject': 50, 'reopen': 0}, 50))
        self.assertEqual(len(self.document(made['id'], 'prepared.json')['changeSet']['operations']), 50)

    def test_a_note_of_490_characters_is_kept_whole_and_a_blank_one_is_none(self):
        self.serve(edit=True)
        long, korean = '😀' * 490, '  근거 문서 3.2절과 맞지 않음\n둘째 줄\t끝  '
        made = self.prepare(decide('e_x08', note=long), decide('e_x02', 'reject', note=korean), decide('e_x03', 'reject', note='  \n '),
                            decide('e_x09', 'reject', note=''), decide('e_x00', 'reject'))
        self.assertEqual([row['note'] for row in made['decisions']], [long, korean.strip(), None, None, None])
        refs = [op['sourceRefs'] for op in self.document(made['id'], 'proposal.json')['operations']]
        review = f'gui:review/{made["id"]}'
        self.assertEqual(refs, [[review, 'gui:note:' + long], [review, 'gui:note:' + korean.strip()], [review], [review], [review]])
        self.assertLessEqual(max(len(ref) for row in refs for ref in row), 500)  # the schema's limit of a sourceRefs item
        self.assertEqual([op['sourceRefs'] for op in self.document(made['id'], 'prepared.json')['changeSet']['operations']], refs)

    def test_a_refused_note_says_at_which_item_of_the_request_it_stands(self):
        self.serve(edit=True)
        for note, why in (('x' * 491, 'at most 490 characters'), (7, 'must be text')):
            error = self.post(SESSIONS, {'decisions': [decide('e_x08'), decide('e_x02', note='fine'), decide('e_x03', note=note)]}, 400)['error']
            self.assertEqual((error['code'], error['at']), ('INVALID_INPUT', {'list': 'decisions', 'index': 2, 'field': 'note'}))
            self.assertIn(why, error['message'])
            items = [{'edgeId': 'e_x08', 'revision': 1, 'action': 'defer', 'note': note}, {'edgeId': 'e_x02', 'revision': 1, 'action': 'defer'}]
            error = self.post(DEFERS, {'items': items}, 400)['error']
            self.assertEqual((error['code'], error['at']), ('INVALID_INPUT', {'list': 'items', 'index': 0, 'field': 'note'}))
        self.assertIsNone(self.on_disk())
        # The first refused note of the request is the one named; a request refused for anything else names no place.
        error = self.post(SESSIONS, {'decisions': [decide('e_x08', note='a' * 491), decide('e_x02', note='b' * 491)]}, 400)['error']
        self.assertEqual(error['at']['index'], 0)
        for path, body in ((SESSIONS, {'decisions': [decide('e_x08', revision=0)]}), (SESSIONS, {'decisions': []}),
                           (DEFERS, {'items': [{'edgeId': 'e_x08', 'revision': 1, 'action': 'later'}]})):
            self.assertEqual(set(self.post(path, body, 400)['error']), {'code', 'message', 'action', 'retryable'})

    def test_a_note_is_taken_whatever_characters_it_holds_and_stored_without_the_white_space_around_it(self):
        self.serve(edit=True)
        # A note is held to its length only: controls, bidirectional controls, joiners and separators are text.
        family, persian = '\U0001f468\u200d\U0001f469\u200d\U0001f467', '\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645'
        taken = [f'a family {family}', persian, 'bell \x07, right\u202eleft, soft\u00adhyphen', ' line\u2028end\n', 'a\tb\r\nc',
                 'no\u00a0break \x1b[2J', '\ufeffmark ']
        self.assertEqual({unicodedata.category(character) for character in '\u200d\u200c\u00ad\u202e\ufeff'}, {'Cf'})
        stored = [note.strip() for note in taken]
        made = self.prepare(*(decide(edge, 'reject', note=note) for edge, note in zip(('e_x08', 'e_x02', 'e_x03', 'e_x09'), taken)))
        self.assertEqual([row['note'] for row in made['decisions']], stored[:4])
        self.assertEqual([row['note'] for row in self.document(made['id'], 'session.json')['decisions']], stored[:4])
        self.post(DEFERS, {'items': [{'edgeId': edge, 'revision': 1, 'action': 'defer', 'note': note}
                                     for edge, note in zip(('e_x00', 'e_i01', 'e_c01'), taken[4:])]})
        deferred = self.get('/api/find?kind=suggested_edges&view=deferred')['result']['items']
        self.assertEqual(sorted(row['defer']['note'] for row in deferred), sorted(stored[4:]))

    def test_abandon_takes_an_empty_object_only_and_an_id_of_the_route_pattern(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        before = self.on_disk()
        for body in ({'reason': 'x'}, {'id': session}, {'decisions': []}):
            self.refused(f'{SESSIONS}/{session}/abandon', body)
        for name in ('..', '../' + session, 'a.b', 'x' * 81, 'ab', session + '%2Fdraft.json', '%2e%2e', 'defers'):
            status, data = self.request(f'{SESSIONS}/{name}/abandon', method='POST', body={})
            self.assertEqual((status, json.loads(data)['error']['code']), (404, 'NOT_FOUND'), name)
            self.assertEqual(self.request(f'{SESSIONS}/{name}')[0], 404, name)
        self.assertEqual(self.on_disk(), before)
        self.assertEqual(self.card(session)['state'], 'open')


class CheckTests(SessionCase):
    """The six item checks: every blocked item in one 409 REVIEW_BLOCKED, nothing on disk."""

    def test_every_blocked_item_comes_in_one_answer_and_nothing_is_written(self):
        self.edge('e_moved', 'n_src_c', 'n_hub_b', revision=2)
        self.serve(edit=True)
        held = self.prepare(decide('e_x08'))['id']
        before, store = self.on_disk(), self.store()
        error = self.prepare(decide('e_x08'), decide('e_nope'), decide('e_moved'), decide('e_x03', revision=2),
                             decide('e_x03', 'reject', revision=2), decide('e_b01'), decide('e_001', 'reject'),
                             decide('e_x02', 'reopen'), decide('e_j01', 'reject'), decide('e_i01'), status=409)
        self.assertEqual(error['code'], 'REVIEW_BLOCKED')
        self.assertEqual(error['message'], '8 of 10 decisions cannot be prepared; nothing was written')
        self.assertEqual(error['blocked'], [
            {'edgeId': 'e_x08', 'reason': 'overlap', 'sessionId': held, 'sessionState': 'open'},
            {'edgeId': 'e_nope', 'reason': 'missing'},
            {'edgeId': 'e_moved', 'reason': 'revision', 'revision': 1, 'currentRevision': 2},
            {'edgeId': 'e_x03', 'reason': 'duplicate'},
            {'edgeId': 'e_x03', 'reason': 'revision', 'revision': 2, 'currentRevision': 1},
            # DOM -> PRD would close a cycle with the fixture's confirmed e_001 (PRD -> DOM).
            {'edgeId': 'e_b01', 'reason': 'cycle', 'cycle': {'nodeIds': [DOM, PRD, DOM], 'nodeKeys': self.keys_of([DOM, PRD, DOM]), 'edgeIds': ['e_b01', 'e_001'], 'waiting': []}},
            {'edgeId': 'e_001', 'reason': 'status', 'decision': 'reject', 'currentStatus': 'confirmed'},
            {'edgeId': 'e_x02', 'reason': 'status', 'decision': 'reopen', 'currentStatus': 'suggested'},
            {'edgeId': 'e_j01', 'reason': 'status', 'decision': 'reject', 'currentStatus': 'rejected'}])
        # The order is the request's: an Edge with two reasons has them side by side, a cycle after the item checks.
        mixed = self.prepare(decide('e_w01', revision=3), decide('e_nope'), decide('e_x09'), status=409)['blocked']
        self.assertEqual([(item['edgeId'], item['reason']) for item in mixed],
                         [('e_w01', 'revision'), ('e_w01', 'cycle'), ('e_nope', 'missing'), ('e_x09', 'cycle')])
        self.assertIsNone(error['cycle'])
        self.assertEqual((self.on_disk(), self.store()), (before, store))
        self.assertEqual(self.sessions()['total'], 1)
        # The one item that was not blocked is prepared when it comes alone: nothing was held back for it.
        self.assertEqual(self.prepare(decide('e_i01'))['state'], 'open')

    def test_confirm_and_reject_start_from_suggested_and_reopen_from_rejected(self):
        self.serve(edit=True)
        made = self.prepare(decide('e_x08'), decide('e_x02', 'reject'), decide('e_j00', 'reopen'))
        self.assertEqual([(row['edgeId'], row['statusBefore'], row['statusAfter']) for row in made['decisions']],
                         [('e_x08', 'suggested', 'confirmed'), ('e_x02', 'suggested', 'rejected'), ('e_j00', 'rejected', 'suggested')])
        error = self.prepare(decide('e_j01', 'confirm'), decide('e_002', 'reopen'), decide('e_x03', 'reopen'), status=409)
        self.assertEqual([(item['edgeId'], item['reason'], item['currentStatus']) for item in error['blocked']],
                         [('e_j01', 'status', 'rejected'), ('e_002', 'status', 'confirmed'), ('e_x03', 'status', 'suggested')])

    def test_an_edge_is_held_by_an_open_batch_and_by_one_that_needs_re_prepare(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x08'), decide('e_x02', 'reject'))['id']
        blocked = lambda: self.prepare(decide('e_x02', 'reject'), decide('e_x03'), status=409)['blocked']  # noqa: E731
        self.assertEqual(blocked(), [{'edgeId': 'e_x02', 'reason': 'overlap', 'sessionId': first, 'sessionState': 'open'}])
        self.bump('e_x08')  # the batch's other target moved: it needs re-prepare and still holds both Edges
        self.assertEqual(self.card(first)['state'], 'needs_re_prepare')
        self.assertEqual(blocked(), [{'edgeId': 'e_x02', 'reason': 'overlap', 'sessionId': first, 'sessionState': 'needs_re_prepare'}])
        self.abandon(first)
        second = self.prepare(decide('e_x02', 'reject'), decide('e_x03'))
        self.assertEqual(second['state'], 'open')

    def test_two_decisions_of_one_batch_that_close_a_cycle_are_both_blocked(self):
        self.serve(edit=True)
        # e_x09: n_src_3 -> n_hub_a, e_w01: n_hub_a -> n_src_3 (another type: every type but related_to carries dependency).
        error = self.prepare(decide('e_x09'), decide('e_i01'), decide('e_w01'), status=409)
        self.assertEqual(error['blocked'], [
            {'edgeId': 'e_x09', 'reason': 'cycle', 'cycle': {'nodeIds': ['n_src_3', 'n_hub_a', 'n_src_3'], 'nodeKeys': self.keys_of(['n_src_3', 'n_hub_a', 'n_src_3']), 'edgeIds': ['e_x09', 'e_w01'],
                                                           'waiting': []}},
            {'edgeId': 'e_w01', 'reason': 'cycle', 'cycle': {'nodeIds': ['n_hub_a', 'n_src_3', 'n_hub_a'], 'nodeKeys': self.keys_of(['n_hub_a', 'n_src_3', 'n_hub_a']), 'edgeIds': ['e_w01', 'e_x09'],
                                                           'waiting': []}}])
        self.assertIsNone(self.on_disk())
        # Either alone, or one confirmed and the other rejected, closes nothing.
        self.assertEqual(self.prepare(decide('e_x09'), decide('e_w01', 'reject'))['state'], 'open')

    def test_a_cycle_that_closes_only_together_with_another_open_batch_is_blocked(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x09'))['id']
        before = self.on_disk()
        # The Edge of the cycle that another batch waits to confirm comes with that batch: the one to abandon or prepare again.
        cycle = lambda state: {'edgeId': 'e_w01', 'reason': 'cycle', 'cycle': {  # noqa: E731
            'nodeIds': ['n_hub_a', 'n_src_3', 'n_hub_a'], 'nodeKeys': self.keys_of(['n_hub_a', 'n_src_3', 'n_hub_a']), 'edgeIds': ['e_w01', 'e_x09'],
            'waiting': [{'edgeId': 'e_x09', 'sessionId': first, 'sessionState': state}]}}
        self.assertEqual(self.prepare(decide('e_w01'), decide('e_i01'), status=409)['blocked'], [cycle('open')])
        # A batch that needs re-prepare is counted like an open one (here the approval policy moved under it).
        self.rewrite('config.json', lambda config: config['approval'].update(defaultMode='strict', layerModes={}))
        self.assertEqual(self.card(first)['state'], 'needs_re_prepare')
        self.assertEqual(self.prepare(decide('e_w01'), status=409)['blocked'], [cycle('needs_re_prepare')])
        self.assertEqual(self.on_disk(), before)
        # A batch that was abandoned waits with nothing.
        self.abandon(first)
        self.assertEqual(self.prepare(decide('e_w01'))['state'], 'open')

    def test_a_confirmation_another_batch_waits_with_counts_only_while_its_edge_is_suggested(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x09'), decide('e_x08'))['id']  # waits to confirm n_src_3 -> n_hub_a
        self.assertEqual(self.prepare(decide('e_w01'), status=409)['blocked'][0]['reason'], 'cycle')
        # The Edge is rejected in a terminal meanwhile: that confirmation can never be applied, so it closes nothing.
        self.rewrite('model/edges/e_x09.json', lambda edge: edge.update(status='rejected', revision=2))
        self.assertEqual(self.card(first)['state'], 'needs_re_prepare')
        # The batch still holds the Edge until it is abandoned or prepared again: the Edge is listed under
        # `batched`, with its status of now, and not under `rejected`.
        find = lambda view: self.get(f'/api/find?kind=suggested_edges&view={view}')['result']['items']  # noqa: E731
        self.assertEqual([(row['id'], row['status'], row['session']['id'], row['session']['state']) for row in find('batched')
                          if row['id'] == 'e_x09'], [('e_x09', 'rejected', first, 'needs_re_prepare')])
        self.assertNotIn('e_x09', [row['id'] for row in find('rejected')])
        self.assertEqual(self.views(), {'queue': 11, 'deferred': 0, 'batched': 2, 'rejected': 2})
        second = self.prepare(decide('e_w01'))
        self.assertEqual(second['state'], 'open')
        # What the check let pass is what Core compiles: the files are there.
        self.assertEqual(self.document(second['id'], 'plan.json')['changeSet']['operations'][0]['targetId'], 'e_w01')
        # Abandoned, the first batch holds nothing: the Edge is a rejected Edge like any other.
        self.abandon(first)
        self.assertIn('e_x09', [row['id'] for row in find('rejected')])
        self.assertEqual(self.views(), {'queue': 11, 'deferred': 0, 'batched': 1, 'rejected': 3})

    def test_a_confirmation_of_this_batch_and_one_another_batch_waits_with_are_told_apart(self):
        for name in ('n_ring_a', 'n_ring_b', 'n_ring_c'):
            self.node(name, 'L3')
        self.edge('e_ring_ab', 'n_ring_a', 'n_ring_b')
        self.edge('e_ring_bc', 'n_ring_b', 'n_ring_c')
        self.edge('e_ring_ca', 'n_ring_c', 'n_ring_a')
        self.serve(edit=True)
        first = self.prepare(decide('e_ring_bc'))['id']
        blocked = self.prepare(decide('e_ring_ab'), decide('e_ring_ca'), status=409)['blocked']
        waits = [{'edgeId': 'e_ring_bc', 'sessionId': first, 'sessionState': 'open'}]
        self.assertEqual(blocked, [
            {'edgeId': 'e_ring_ab', 'reason': 'cycle', 'cycle': {'nodeIds': ['n_ring_a', 'n_ring_b', 'n_ring_c', 'n_ring_a'], 'nodeKeys': self.keys_of(['n_ring_a', 'n_ring_b', 'n_ring_c', 'n_ring_a']),
                                                               'edgeIds': ['e_ring_ab', 'e_ring_bc', 'e_ring_ca'], 'waiting': waits}},
            {'edgeId': 'e_ring_ca', 'reason': 'cycle', 'cycle': {'nodeIds': ['n_ring_c', 'n_ring_a', 'n_ring_b', 'n_ring_c'], 'nodeKeys': self.keys_of(['n_ring_c', 'n_ring_a', 'n_ring_b', 'n_ring_c']),
                                                               'edgeIds': ['e_ring_ca', 'e_ring_ab', 'e_ring_bc'], 'waiting': waits}}])
        # A batch that replaces the one that waits is not blocked by it.
        self.assertEqual(self.prepare(decide('e_ring_ab'), decide('e_ring_ca'), supersedes=first)['state'], 'open')

    def test_a_rejection_or_a_reopen_another_batch_waits_with_closes_no_cycle(self):
        self.serve(edit=True)
        self.prepare(decide('e_x09', 'reject'), decide('e_j01', 'reopen'))
        self.assertEqual(self.prepare(decide('e_w01'), decide('e_j02'))['state'], 'open')

    def test_related_to_closes_no_cycle(self):
        self.serve(edit=True)
        # e_r02: n_src_3 -> n_hub_a (related_to), e_w01: n_hub_a -> n_src_3.
        self.assertEqual(self.prepare(decide('e_r02'), decide('e_w01'))['state'], 'open')

    def test_a_cycle_names_its_nodes_in_order_and_every_edge_that_joins_a_pair(self):
        for name, layer in (('n_ring_a', 'L3'), ('n_ring_b', 'L3'), ('n_ring_c', 'L3')):
            self.node(name, layer)
        self.edge('e_ring_ab', 'n_ring_a', 'n_ring_b')
        self.edge('e_ring_bc', 'n_ring_b', 'n_ring_c', status='confirmed')
        self.edge('e_ring_ca', 'n_ring_c', 'n_ring_a')
        self.edge('e_ring_ca_too', 'n_ring_c', 'n_ring_a', type='implements')
        self.edge('e_ring_ca_related', 'n_ring_c', 'n_ring_a', type='related_to')
        self.serve(edit=True)
        error = self.prepare(decide('e_ring_ab'), decide('e_ring_ca'), decide('e_ring_ca_too'), decide('e_ring_ca_related'), status=409)
        self.assertEqual(error['blocked'], [
            {'edgeId': 'e_ring_ab', 'reason': 'cycle',
             'cycle': {'nodeIds': ['n_ring_a', 'n_ring_b', 'n_ring_c', 'n_ring_a'], 'nodeKeys': self.keys_of(['n_ring_a', 'n_ring_b', 'n_ring_c', 'n_ring_a']),
                       'edgeIds': ['e_ring_ab', 'e_ring_bc', 'e_ring_ca', 'e_ring_ca_too'], 'waiting': []}},
            {'edgeId': 'e_ring_ca', 'reason': 'cycle',
             'cycle': {'nodeIds': ['n_ring_c', 'n_ring_a', 'n_ring_b', 'n_ring_c'], 'nodeKeys': self.keys_of(['n_ring_c', 'n_ring_a', 'n_ring_b', 'n_ring_c']), 'edgeIds': ['e_ring_ca', 'e_ring_ab', 'e_ring_bc'],
                       'waiting': []}},
            {'edgeId': 'e_ring_ca_too', 'reason': 'cycle',
             'cycle': {'nodeIds': ['n_ring_c', 'n_ring_a', 'n_ring_b', 'n_ring_c'], 'nodeKeys': self.keys_of(['n_ring_c', 'n_ring_a', 'n_ring_b', 'n_ring_c']), 'edgeIds': ['e_ring_ca_too', 'e_ring_ab', 'e_ring_bc'],
                       'waiting': []}}])
        # What the check calls a cycle is what Core's compile refuses, and what it lets pass compiles.
        with self.assertRaisesRegex(Exception, 'cycle'):
            compile_proposal(gui_sessions.review_proposal('20261110T000000Z-aaaaaaaa', [decide('e_ring_ab', note=None),
                                                                                         decide('e_ring_ca', note=None)]), self.project)
        self.assertEqual(self.prepare(decide('e_ring_ab'), decide('e_ring_ca_related'))['state'], 'open')

    def test_a_model_that_holds_a_confirmed_cycle_refuses_every_batch_with_that_cycle(self):
        self.edge('e_loop', DOM, FEAT, status='confirmed')  # feat -> prd -> dom are confirmed in the fixture
        self.serve(edit=True)
        summary = self.get('/api/review/summary')['result']
        self.assertEqual((summary['canPrepare'], summary['prepareBlocked']['reason']), (False, 'confirmed_cycle'))
        for decisions in ([decide('e_x08')], [decide('e_x02', 'reject')], [decide('e_nope'), decide('e_x08', revision=7)]):
            error = self.prepare(*decisions, status=409)
            self.assertEqual((error['code'], error['blocked']), ('REVIEW_BLOCKED', []))
            self.assertEqual(error['cycle'], {key: summary['prepareBlocked'][key] for key in ('nodeIds', 'nodeKeys', 'edgeIds')})
            self.assertEqual(error['cycle']['nodeKeys'], self.keys_of(error['cycle']['nodeIds']))
            self.assertEqual(set(error['cycle']['edgeIds']), {'e_loop', 'e_001', 'e_004'})
        self.assertIsNone(self.on_disk())
        # Core says the same of any review Proposal on this model.
        with self.assertRaisesRegex(Exception, 'pre-existing confirmed dependency cycle'):
            compile_proposal(gui_sessions.review_proposal('20261110T000000Z-aaaaaaaa', [decide('e_x02', 'reject', note=None)]),
                             self.project)

    def test_the_keys_of_a_cycle_are_one_for_each_node_and_never_null(self):
        """`nodeKeys` is as long as `nodeIds`: the ID stands where a Node has no key and where the model holds no such Node.

        The model as this server reads it holds neither today (a Node file without a key is a broken record and an
        Edge to a Node that is not there is dangling: both stay out of the query, and the model is refused as invalid),
        so the rule is asked of the function that every cycle answer takes its keys from.
        """
        self.node('n_nokey', 'L2')
        document = json.loads((self.project / 'model/nodes/n_nokey.json').read_text(encoding='utf-8'))
        del document['key']
        (self.project / 'model/nodes/n_nokey.json').write_bytes(encode_json(document))
        self.edge('e_loop_a', DOM, 'n_nokey', status='confirmed')
        self.edge('e_loop_b', 'n_nokey', 'n_gone', status='confirmed')
        self.edge('e_loop_c', 'n_gone', DOM, status='confirmed')
        query = self.reread().cache.current().query
        self.assertEqual([name for name in ('n_nokey', 'n_gone') if name in query.nodes], [])
        self.assertEqual([edge for edge in query.edges if edge.startswith('e_loop_')], [])
        dom = self.keys_of([DOM])[0]
        held = types.SimpleNamespace(nodes={**query.nodes, 'n_nokey': document, 'n_null': {**document, 'key': None}})
        for known in (query, held):
            with self.subTest(nodes=len(known.nodes)):
                ids = [DOM, 'n_nokey', 'n_gone', 'n_null', DOM]
                self.assertEqual(gui_sessions.node_keys(known, ids), [dom, 'n_nokey', 'n_gone', 'n_null', dom])

    def test_a_cycle_of_confirmed_edges_and_another_batch_blocks_only_the_items_on_it(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x09'))['id']  # waits to confirm n_src_3 -> n_hub_a
        self.edge('e_back', 'n_hub_a', 'n_src_3', status='confirmed')  # confirmed since, outside the GUI
        self.changed()
        self.assertEqual(self.card(first)['state'], 'needs_re_prepare')  # its request would now close that cycle
        self.assertTrue(self.get('/api/review/summary')['result']['canPrepare'])  # the model itself holds no cycle
        # That cycle has no item of the next batch on it: the request ends and the batch is prepared.
        self.assertEqual(self.prepare(decide('e_i01'), decide('e_x08'))['state'], 'open')
        # An item is blocked by the cycle it is on, and only that item.
        self.edge('e_same_way', 'n_src_3', 'n_hub_a', type='implements')
        self.changed()
        error = self.prepare(decide('e_same_way'), decide('e_c01'), status=409)
        self.assertEqual(error['blocked'], [{'edgeId': 'e_same_way', 'reason': 'cycle', 'cycle': {
            'nodeIds': ['n_src_3', 'n_hub_a', 'n_src_3'], 'nodeKeys': self.keys_of(['n_src_3', 'n_hub_a', 'n_src_3']), 'edgeIds': ['e_same_way', 'e_back'], 'waiting': []}}])

    def test_the_checks_end_on_a_graph_of_many_cycles(self):
        nodes = [self.node(f'n_knot_{number}', 'L3') for number in range(6)]
        for at, source in enumerate(nodes):
            for to, target in enumerate(nodes):
                if at != to:
                    self.edge(f'e_knot_{at}{to}', source, target)
        self.serve(edit=True)
        decisions = [decide(f'e_knot_{at}{to}') for at in range(6) for to in range(6) if at != to]
        error = self.prepare(*decisions, status=409)
        self.assertEqual([item['edgeId'] for item in error['blocked']], [item['edgeId'] for item in decisions])
        self.assertEqual({item['reason'] for item in error['blocked']}, {'cycle'})
        forward = [decide(f'e_knot_{at}{to}') for at in range(6) for to in range(6) if at < to]
        self.assertEqual(self.prepare(*forward)['counts']['confirm'], 15)


class SessionFolderTests(SessionCase):
    def test_a_prepared_batch_is_one_folder_of_five_files_written_in_order(self):
        self.serve(edit=True)
        written, real = [], gui_sessions.write_output_bytes

        def recording(path, data, project):
            self.assertFalse(os.path.lexists(path), path)  # a new file every time
            written.append(Path(path).relative_to(self.work).as_posix())
            return real(path, data, project)

        with patch.object(gui_sessions, 'write_output_bytes', recording):
            made = self.prepare(decide('e_x08', note='checked against the spec'), decide('e_x02', 'reject'), decide('e_j00', 'reopen'))
        session = made['id']
        self.assertEqual(session, '20261110T013000Z-00000001')
        self.assertEqual(written, [f'{session}/{name}' for name in SESSION_FILES])
        self.assertEqual(self.on_disk(), [session, *sorted(f'{session}/{name}' for name in SESSION_FILES)])
        self.assertEqual(Path(made['folder']), self.work / session)
        self.assertEqual(self.document(session, 'draft.json'), {
            'schemaVersion': '0.0.1', 'kind': 'gui_review_draft', 'sessionId': session, 'supersedes': None,
            'decisions': [decide('e_x08', note='checked against the spec'), decide('e_x02', 'reject', note=None),
                          decide('e_j00', 'reopen', note=None)]})
        record = self.document(session, 'session.json')
        self.assertEqual((record['id'], record['createdAt'], record['supersedes'], record['kind']),
                         (session, '2026-11-10T01:30:00Z', None, 'gui_review_session'))
        self.assertEqual([(row['edgeId'], row['revision']) for row in record['decisions']], [('e_x08', 1), ('e_x02', 1), ('e_j00', 1)])
        self.assertEqual(record['requestHash'], self.document(session, 'prepared.json')['requestHash'])

    def test_the_review_proposal_is_the_one_of_the_plan(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08', note='checked'), decide('e_x02', 'reject'), decide('e_j00', 'reopen'))['id']
        operation = lambda number, edge, reason, value, *note: {  # noqa: E731
            'opId': f'op_r{number:03d}', 'action': 'update_edge', 'basis': 'user_explicit', 'reason': reason, 'edgeId': edge,
            'expectedRevision': 1, 'changes': [{'op': 'replace', 'path': '/status', 'value': value}],
            'sourceRefs': [f'gui:review/{session}', *note]}
        proposal = self.document(session, 'proposal.json')
        self.assertEqual(proposal, {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_guirev_{session}', 'status': 'ready',
            'summary': f'GUI 검토 {session}: 확정 1 · 거절 1 · 재개 1', 'questions': [],
            'operations': [operation(1, 'e_x08', 'GUI 검토 확정', 'confirmed', 'gui:note:checked'),
                           operation(2, 'e_x02', 'GUI 검토 거절', 'rejected'),
                           operation(3, 'e_j00', 'GUI 검토 재개', 'suggested')]})
        self.assertRegex(proposal['proposalId'], bundled_schema('proposal')['properties']['proposalId']['pattern'])
        change = self.document(session, 'plan.json')['changeSet']
        self.assertEqual(change['trigger']['reason'], proposal['summary'])  # what a ChangeSet keeps of the Proposal
        self.assertEqual([(op['targetId'], op['patch'], op['sourceRefs']) for op in change['operations']],
                         [(op['edgeId'], op['changes'], op['sourceRefs']) for op in proposal['operations']])
        # A defer is never an operation, and the Edge's reason is not touched.
        self.assertEqual({(op['action'], change_['path']) for op in proposal['operations'] for change_ in op['changes']},
                         {('update_edge', '/status')})

    def test_the_proposal_summary_counts_each_decision_under_its_own_word(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x08'), decide('e_x02', 'reject'), decide('e_x03', 'reject'))
        second = self.prepare(decide('e_j00', 'reopen'), decide('e_j01', 'reopen'), decide('e_x09', 'reject'))
        self.assertEqual([self.document(made['id'], 'proposal.json')['summary'] for made in (first, second)],
                         [f'GUI 검토 {first["id"]}: 확정 1 · 거절 2 · 재개 0', f'GUI 검토 {second["id"]}: 확정 0 · 거절 1 · 재개 2'])
        self.assertEqual([made['counts'] for made in (first, second)],
                         [{'confirm': 1, 'reject': 2, 'reopen': 0}, {'confirm': 0, 'reject': 1, 'reopen': 2}])

    def test_the_repairs_folder_of_a_copied_repair_line_is_no_session(self):
        self.serve(edit=True)
        made = self.prepare(decide('e_x08'))
        repairs = self.work / gui_api.REPAIR_FOLDER  # gui_api.repair_line's files, written by `inspan repair` and `apply --approve`
        repairs.mkdir()
        (repairs / 'repair-0123456789ab.prepared.json').write_bytes(b'{}\n')
        listed = self.sessions()
        self.assertEqual(([item['id'] for item in listed['items']], listed['total'], listed['ignored']), ([made['id']], 1, 0))

    def test_the_folder_is_made_only_after_compile_and_prepare_succeeded(self):
        self.serve(edit=True)
        steps, compile_, prepare_ = [], gui_sessions.compile_proposal, gui_sessions.prepare_apply

        def compiling(proposal, store):
            steps.append(('compile', self.on_disk()))
            return compile_(proposal, store)

        def preparing(store, change):
            steps.append(('prepare', self.on_disk()))
            return prepare_(store, change)

        with patch.object(gui_sessions, 'compile_proposal', compiling), patch.object(gui_sessions, 'prepare_apply', preparing):
            self.prepare(decide('e_x08'))
        self.assertEqual(steps, [('compile', None), ('prepare', None)])
        self.assertEqual(len(self.on_disk()), 6)

    def test_the_session_id_is_the_servers_and_a_name_on_every_system(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x08'))['id']
        second = self.prepare(decide('e_x02', 'reject'), supersedes=first)['id']
        self.abandon(second)
        self.post(DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer', 'note': 'CON: later?'}]})
        self.assertEqual((first, second), ('20261110T013000Z-00000001', '20261110T013001Z-00000002'))
        for session in (first, second):
            self.assertRegex(session, r'\A[A-Za-z0-9_-]{3,57}\Z')
            self.assertRegex(f'prop_guirev_{session}', r'\Aprop_[A-Za-z0-9_-]{3,64}\Z')
        names = self.on_disk()
        self.assertEqual(len(names), 2 + 5 + 5 + 1 + 2)
        for name in names:
            for part in name.split('/'):
                self.assertRegex(part, r'\A[A-Za-z0-9_-]+(\.json)?\Z', name)  # no colon, no space, no dot or space at the end
                self.assertNotIn(part.split('.')[0].upper(), WINDOWS_DEVICES, name)
                self.assertLessEqual(len(part), 64, name)
        # The names as the server makes them at the ends of what a clock and a token can be.
        for moment in (datetime(1970, 1, 1, tzinfo=timezone.utc), datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc)):
            self.assertRegex(gui_sessions.session_name(moment, 'ffffffff'), r'\A\d{8}T\d{6}Z-[0-9a-f]{8}\Z')
            self.assertRegex(gui_sessions.defer_name(moment, '00000000'), r'\A\d{8}T\d{12}Z-[0-9a-f]{8}\.json\Z')
        self.assertRegex(patch.stopall() or gui_sessions.new_token(), r'\A[0-9a-f]{8}\Z')  # the real token

    def test_a_folder_that_is_there_is_never_written_into(self):
        self.serve(edit=True)
        taken = self.work / '20261110T013000Z-00000001'
        taken.mkdir(parents=True)
        (taken / 'marker.txt').write_text('someone else', encoding='utf-8')
        made = self.prepare(decide('e_x08'))
        self.assertEqual(made['id'], '20261110T013000Z-00000002')  # the same moment, the next name
        self.assertEqual(sorted(path.name for path in taken.iterdir()), ['marker.txt'])
        # Every name the server tries is taken: nothing is written, and the request answers.
        moment = '20261110T013001Z'
        for number in range(3, 3 + gui_sessions.ID_ATTEMPTS):
            (self.work / f'{moment}-{number:08x}').mkdir()
        before = self.on_disk()
        self.assertEqual(self.prepare(decide('e_x02', 'reject'), status=409)['code'], 'OUTPUT_EXISTS')
        self.assertEqual(self.on_disk(), before)

    def test_a_folder_that_appears_while_the_batch_is_compiled_is_not_written_into(self):
        self.serve(edit=True)
        real = gui_sessions.compile_proposal

        def racing(proposal, store):
            folder = self.work / proposal['proposalId'][len('prop_guirev_'):]
            folder.mkdir(parents=True)
            (folder / 'session.json').write_text('{}', encoding='utf-8')
            return real(proposal, store)

        with patch.object(gui_sessions, 'compile_proposal', racing):
            self.assertEqual(self.prepare(decide('e_x08'), status=409)['code'], 'OUTPUT_EXISTS')
        self.assertEqual(self.on_disk(), ['20261110T013000Z-00000001', '20261110T013000Z-00000001/session.json'])
        self.assertEqual((self.work / '20261110T013000Z-00000001/session.json').read_text(encoding='utf-8'), '{}')
        self.assertEqual(self.prepare(decide('e_x08'))['state'], 'open')  # the Edge was not held by the refused request

    def test_a_folder_without_a_session_json_the_server_can_read_is_no_session(self):
        self.serve(edit=True)
        real = self.prepare(decide('e_x03'))['id']
        record = self.document(real, 'session.json')
        left = self.work / '20261109T000000Z-0000aaaa'  # what a write that failed half way leaves
        left.mkdir()
        for name in SESSION_FILES[:4]:
            shutil.copy(self.work / real / name, left / name)
        others = {'20261109T000000Z-0000bbbb': b'{"schemaVersion": "0.0.1"',  # cut short
                  '20261109T000000Z-0000cccc': encode_json(record),  # the record of another folder
                  '20261109T000000Z-0000dddd': encode_json({**record, 'id': '20261109T000000Z-0000dddd', 'kind': 'something else',
                                                            'proposalId': 'prop_guirev_20261109T000000Z-0000dddd'}),
                  '20261109T000000Z-0000eeee': encode_json([record]),
                  '20261109T000000Z-0000ffff': encode_json({**record, 'id': '20261109T000000Z-0000ffff',
                                                            'proposalId': 'prop_guirev_20261109T000000Z-0000ffff',
                                                            'requestHash': None}),
                  '20261109T000000Z-00001111': encode_json({**record, 'id': '20261109T000000Z-00001111',
                                                            'proposalId': 'prop_guirev_20261109T000000Z-00001111',
                                                            'decisions': [{**record['decisions'][0], 'edgeId': 7}]})}
        for name, data in others.items():
            (self.work / name).mkdir()
            (self.work / name / 'session.json').write_bytes(data)
        (self.work / '20261109T000000Z-00002222').mkdir()
        (self.work / '20261109T000000Z-00002222' / 'session.json').mkdir()  # not a file
        (self.work / 'notes.txt').write_text('not a folder', encoding='utf-8')
        (self.work / 'a folder of another name').mkdir()
        listed = self.sessions()
        self.assertEqual(([item['id'] for item in listed['items']], listed['total'], listed['ignored']), ([real], 1, 8))
        for name in (left.name, *others):
            self.assertEqual(self.card(name, 404)['code'], 'NOT_FOUND', name)
            self.assertEqual(self.abandon(name, 404)['code'], 'NOT_FOUND', name)
            self.assertEqual(self.prepare(decide('e_x02', 'reject'), supersedes=name, status=404)['code'], 'NOT_FOUND', name)
        # Such a folder holds no Edge: the queue keeps its rows, and the same decisions can be prepared.
        self.assertEqual(self.views(), {'queue': 12, 'deferred': 0, 'batched': 1, 'rejected': 2})
        copy = json.loads((left / 'draft.json').read_text(encoding='utf-8'))
        self.assertEqual([item['edgeId'] for item in copy['decisions']], ['e_x03'])
        self.abandon(real)
        self.assertEqual(self.prepare(decide('e_x03'))['state'], 'open')

    def test_a_record_behind_a_link_is_not_read(self):
        self.serve(edit=True)
        real = self.prepare(decide('e_x03'))['id']
        record = self.document(real, 'session.json')
        outside = self.app / 'elsewhere'
        outside.mkdir()
        linked = '20261109T000000Z-0000aaaa'  # a record that would be a session if it were a file of its folder
        (outside / 'session.json').write_bytes(encode_json({**record, 'id': linked, 'proposalId': f'prop_guirev_{linked}',
                                                            'decisions': [{**record['decisions'][0], 'edgeId': 'e_x02'}]}))
        whole = '20261109T000000Z-0000bbbb'  # and a whole session folder that is a link
        (outside / whole).mkdir()
        (outside / whole / 'session.json').write_bytes(encode_json({**record, 'id': whole, 'proposalId': f'prop_guirev_{whole}',
                                                                    'decisions': [{**record['decisions'][0], 'edgeId': 'e_x09'}]}))
        (outside / 'defers.json').write_bytes(encode_json({'schemaVersion': '0.0.1', 'recordedAt': '2026-11-10T02:00:00.000000Z',
                                                           'items': [{'edgeId': 'e_z01', 'revision': 1, 'action': 'defer', 'note': None}]}))
        (self.work / linked).mkdir()
        (self.work / 'defers').mkdir()
        try:
            os.symlink(outside / 'session.json', self.work / linked / 'session.json')
            os.symlink(outside / whole, self.work / whole, target_is_directory=True)
            os.symlink(outside / 'defers.json', self.work / 'defers' / '20261110T020000000000Z-aaaaaaaa.json')
        except (OSError, NotImplementedError) as exc:  # Windows without the right to make links
            self.skipTest(f'no symbolic links here: {exc}')
        listed = self.sessions()
        # The folder with a linked session.json and the linked defers file look like records and are none; a linked folder is not looked at.
        self.assertEqual(([item['id'] for item in listed['items']], listed['ignored']), ([real], 2))
        self.assertEqual(self.views(), {'queue': 12, 'deferred': 0, 'batched': 1, 'rejected': 2})
        for name in (linked, whole):
            self.assertEqual(self.card(name, 404)['code'], 'NOT_FOUND', name)
            self.assertEqual(self.abandon(name, 404)['code'], 'NOT_FOUND', name)
        self.assertEqual(sorted(path.name for path in outside.rglob('*')), ['20261109T000000Z-0000bbbb', 'defers.json', 'session.json', 'session.json'])
        self.assertEqual(self.prepare(decide('e_x02'), decide('e_x09', 'reject'))['state'], 'open')  # neither Edge was held

    def test_a_write_that_fails_half_way_answers_500_and_leaves_the_folder_as_it_is(self):
        self.serve(edit=True)
        real = gui_sessions.write_output_bytes

        def failing_at(number):
            calls = itertools.count(1)

            def write(path, data, project):
                if next(calls) == number:
                    raise OSError(28, 'No space left on device')
                return real(path, data, project)
            return write

        with patch.object(gui_sessions, 'write_output_bytes', failing_at(3)):
            error = self.prepare(decide('e_x08'), decide('e_x02', 'reject'), status=500)
        first = self.work / '20261110T013000Z-00000001'
        self.assertEqual((error['code'], error['folder'], error['written']), ('WORK_WRITE_FAILED', str(first), ['draft.json', 'proposal.json']))
        self.assertIn('No space left on device', error['message'])
        self.assertEqual(self.on_disk(), [first.name, f'{first.name}/draft.json', f'{first.name}/proposal.json'])
        listed = self.sessions()
        self.assertEqual((listed['total'], listed['ignored'], self.views()['batched']), (0, 1, 0))
        # The last file is the one that makes a folder a session: without it the four others are no session,
        # and its prepared.json is still a request Core takes in a terminal.
        with patch.object(gui_sessions, 'write_output_bytes', failing_at(5)):
            error = self.prepare(decide('e_x08'), decide('e_x02', 'reject'), status=500)
        second = self.work / '20261110T013001Z-00000002'
        self.assertEqual((error['folder'], error['written']), (str(second), SESSION_FILES[:4]))
        self.assertEqual(sorted(path.name for path in second.iterdir()), sorted(SESSION_FILES[:4]))
        self.assertEqual((self.sessions()['total'], self.sessions()['ignored'], self.views()['queue']), (0, 2, 13))
        left = sorted(self.on_disk())
        made = self.prepare(decide('e_x08'), decide('e_x02', 'reject'))  # the next request is not refused and finds the Edges free
        self.assertEqual(made['state'], 'open')
        self.assertEqual([name for name in self.on_disk() if not name.startswith(made['id'])], left)
        prepared = json.loads((second / 'prepared.json').read_text(encoding='utf-8'))
        self.assertEqual(apply_changeset(self.project, prepared, approval_of(prepared))['status'], 'applied')

    def test_a_work_folder_that_cannot_be_made_answers_500_and_writes_nothing(self):
        self.serve(edit=True)
        self.work.parent.mkdir(parents=True)
        self.work.write_text('a file where the folder belongs', encoding='utf-8')
        error = self.prepare(decide('e_x08'), status=500)
        self.assertEqual((error['code'], error['written']), ('WORK_WRITE_FAILED', []))
        self.assertEqual(self.post(DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]}, 500)['error']['code'],
                         'WORK_WRITE_FAILED')
        self.assertEqual(self.work.read_text(encoding='utf-8'), 'a file where the folder belongs')
        self.assertEqual(self.sessions()['total'], 0)

    def test_no_file_is_ever_written_twice(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x08'), decide('e_x02', 'reject'))['id']
        snapshot = lambda: {name: (self.work / name).read_bytes() for name in self.on_disk() if (self.work / name).is_file()}  # noqa: E731
        kept = snapshot()
        second = self.prepare(decide('e_x08'), supersedes=first)['id']
        self.abandon(second)
        self.assertEqual(self.abandon(second, 409)['code'], 'SESSION_CLOSED')
        self.post(DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]})
        self.post(DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'undefer'}]})
        self.apply(first)
        self.changed()
        self.assertEqual(self.states(), {first: 'applied', second: 'abandoned'})
        after = snapshot()
        self.assertEqual({name: after[name] for name in kept}, kept)
        self.assertEqual(len(after), 5 + 5 + 1 + 2)
        abandoned = self.document(second, 'abandon.json')
        self.assertEqual(abandoned, {'schemaVersion': '0.0.1', 'kind': 'gui_review_abandon', 'sessionId': second,
                                     'abandonedAt': '2026-11-10T01:30:02Z'})


def links(test):
    """Run `test` where symbolic links can be made; elsewhere it is skipped (Windows without the right, a file system without them)."""
    def run(self):
        probe = self.app / 'link-probe'
        try:
            os.symlink(self.app, probe, target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError) as exc:
            self.skipTest(f'no symbolic links here: {exc}')
        os.unlink(probe)
        return test(self)
    run.__name__, run.__doc__ = test.__name__, test.__doc__
    return run


class PlaceTests(SessionCase):
    """A session folder, `defers` or a record file that is a link is not read, and no defer is written through a `defers` link.

    A write the work folder cannot take answers 500 WORK_WRITE_FAILED and creates nothing anywhere.
    """
    DEFER = {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer', 'note': 'kept'}]}

    def setUp(self):
        super().setUp()
        self.root = self.app  # the folder of the test: the application with its store, and everything a test puts beside the work folder
        self.outside = self.root / 'elsewhere'  # outside the work folder
        self.outside.mkdir()

    def everything(self):
        """Every file, folder and link below the root with what it holds or leads to (the model's derived cache and lock left out)."""
        found = {}
        for path in sorted(self.root.rglob('*')):
            name = path.relative_to(self.root).as_posix()
            if '/.inspan/cache' in f'/{name}' or name == '.inspan.lock':  # what compile and prepare make for Core itself
                continue
            found[name] = (os.readlink(path) if path.is_symlink() else path.read_bytes() if path.is_file() else None)
        return found

    def refused(self, path, body, folder, core=False):
        """`path` answers 500 WORK_WRITE_FAILED naming `folder`, and nothing changed anywhere (nor did compile run, unless `core`)."""
        before = self.everything()
        with patch.object(gui_sessions, 'compile_proposal', side_effect=AssertionError('compile ran')) if not core else contextlib.nullcontext():
            error = self.post(path, body, 500)['error']
        self.assertEqual((error['code'], error['folder'], error['written']), ('WORK_WRITE_FAILED', str(folder), []), error)
        self.assertEqual(self.everything(), before)
        return error

    @links
    def test_a_defers_that_is_a_link_or_a_file_is_not_written_through(self):
        self.serve(edit=True)
        held = self.prepare(decide('e_x08'))['id']
        (self.app / 'docs').mkdir()
        (self.app / '.git').mkdir()
        (self.app / 'README.md').write_text('a file', encoding='utf-8')
        targets = {'a folder outside the work folder': self.outside,
                   'the export folder': self.app / 'design' / 'docs',
                   'a source folder of the application': self.app / 'docs',
                   'the application folder, by a relative link': Path('../..'),
                   'the Edges of the model': self.project / 'model' / 'edges',
                   "the model's cache": self.project / 'cache',
                   '.git': self.app / '.git',
                   'nothing (a dangling link)': self.outside / 'not-there',
                   'a file': self.app / 'README.md',
                   'a session folder of the same work folder': self.work / held}
        (self.app / 'design' / 'docs').mkdir()
        for name, target in targets.items():
            with self.subTest(name):
                os.symlink(target, self.work / 'defers')
                try:
                    self.refused(DEFERS, self.DEFER, self.work / 'defers')
                    self.assertEqual((self.sessions()['ignored'], self.views()['deferred']), (1, 0))
                finally:  # whether it held or not: the next target needs the place
                    os.unlink(self.work / 'defers')
        (self.work / 'defers').write_text('not a folder', encoding='utf-8')
        self.refused(DEFERS, self.DEFER, self.work / 'defers')
        self.assertEqual(self.sessions()['ignored'], 1)
        os.unlink(self.work / 'defers')
        # A batch does not need `defers`; and once a folder is there again the defer is saved.
        self.assertEqual((self.sessions()['ignored'], self.post(DEFERS, self.DEFER)['result']['defer']), (0, 1))
        self.assertEqual(self.views()['deferred'], 1)

    @links
    def test_records_behind_a_defers_link_are_not_read(self):
        self.serve(edit=True)
        self.work.mkdir(parents=True)
        (self.outside / '20261110T020000000000Z-0badc0de.json').write_bytes(encode_json(
            {'schemaVersion': '0.0.1', 'recordedAt': '2026-11-10T02:00:00.000000Z',
             'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer', 'note': 'from outside'}]}))
        os.symlink(self.outside, self.work / 'defers')
        self.assertEqual((self.views(), self.sessions()['ignored']), ({'queue': 13, 'deferred': 0, 'batched': 0, 'rejected': 2}, 1))
        # The same file in a real `defers` is a record: the link was the reason, not the file.
        os.unlink(self.work / 'defers')
        shutil.copytree(self.outside, self.work / 'defers')
        self.assertEqual((self.views()['deferred'], self.sessions()['ignored']), (1, 0))

    @links
    def test_a_link_inside_a_session_folder_or_in_its_place_is_neither_read_nor_written_through(self):
        self.serve(edit=True)
        first, second = (self.prepare(decide(edge))['id'] for edge in ('e_x08', 'e_x02'))
        # abandon.json is a link that leads outside: the batch reads abandoned (the name is there), nothing is written through it.
        os.symlink(self.outside / 'abandon-target.json', self.work / first / 'abandon.json')
        before = self.everything()
        self.assertEqual(self.abandon(first, 409)['code'], 'SESSION_CLOSED')
        self.assertEqual((self.card(first)['state'], self.card(first)['abandonedAt']), ('abandoned', None))
        self.assertEqual(self.everything(), before)
        # Nor is the time read through it when the link leads to a record the server would take as a file.
        (self.outside / 'abandon-target.json').write_bytes(encode_json(
            {'schemaVersion': '0.0.1', 'kind': 'gui_review_abandon', 'sessionId': first, 'abandonedAt': '1999-01-01T00:00:00Z'}))
        (self.work / first / 'draft.json').touch()  # nothing of the listing changed but the target: ask as a server that starts now
        self.server.app.ctx.work_folder = None
        self.assertEqual((self.card(first)['state'], self.card(first)['abandonedAt']), ('abandoned', None))
        before = self.everything()
        # The session folder is a link to a folder outside: it is no session, for a read and for a write.
        shutil.move(self.work / second, self.outside / second)
        os.symlink(self.outside / second, self.work / second, target_is_directory=True)
        before = self.everything()
        self.assertEqual(self.card(second, 404)['code'], 'NOT_FOUND')
        self.assertEqual(self.abandon(second, 404)['code'], 'NOT_FOUND')
        self.assertEqual((self.states(), self.views()['batched'], self.everything()), ({first: 'abandoned'}, 0, before))
        os.unlink(self.work / second)
        shutil.move(self.outside / second, self.work / second)
        self.assertEqual(self.states()[second], 'open')
        # session.json is a link to a file outside.
        shutil.move(self.work / second / 'session.json', self.outside / 'session.json')
        os.symlink(self.outside / 'session.json', self.work / second / 'session.json')
        before = self.everything()
        self.assertEqual(self.abandon(second, 404)['code'], 'NOT_FOUND')
        self.assertEqual((self.sessions()['ignored'], self.everything()), (1, before))

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs named pipes')
    def test_a_record_that_is_a_named_pipe_or_a_link_to_a_file_outside_is_not_opened(self):
        self.serve(edit=True)
        (self.work / 'defers').mkdir(parents=True)
        (self.work / '20261109T000000Z-0000aaaa').mkdir()
        os.mkfifo(self.work / '20261109T000000Z-0000aaaa' / 'session.json')
        os.mkfifo(self.work / 'defers' / '20261110T020000000000Z-0badc0de.json')
        os.symlink('/etc/passwd', self.work / 'defers' / '20261110T020000000000Z-0badc0df.json')
        self.assertEqual((self.sessions()['ignored'], self.views()['queue']), (3, 13))  # a read of a pipe would never come back

    @links
    def test_a_work_dir_that_is_a_link_at_the_start_is_the_persons_choice(self):
        (self.outside / 'real').mkdir()
        named = self.app / 'review'
        os.symlink(self.outside / 'real', named, target_is_directory=True)
        self.serve(edit=True, work_dir=named)
        made = self.prepare(decide('e_x08'))
        self.assertEqual((made['folder'], self.sessions()['total']), (str(named / made['id']), 1))
        self.assertTrue((self.outside / 'real' / made['id'] / 'session.json').is_file())
        self.assertEqual(self.post(DEFERS, self.DEFER)['result']['defer'], 1)
        self.assertEqual(self.views()['deferred'], 1)

    def test_a_work_folder_that_cannot_take_a_write_is_refused_and_nothing_is_made(self):
        self.serve(edit=True)
        self.work.parent.mkdir(parents=True)
        self.work.write_text('a file where the folder belongs', encoding='utf-8')
        for path, body, folder in ((SESSIONS, {'decisions': [decide('e_x08')]}, self.work), (DEFERS, self.DEFER, self.work / 'defers')):
            error = self.refused(path, body, folder, core=True)
            self.assertIn('the folder cannot be created', error['message'])
        self.work.unlink()
        self.work.parent.rmdir()
        (self.app / 'design').write_text('a file where a folder above belongs', encoding='utf-8')
        self.refused(SESSIONS, {'decisions': [decide('e_x08')]}, self.work, core=True)
        (self.app / 'design').unlink()
        # A request that is refused for another reason, or fails in compile, makes no work folder either.
        self.assertEqual(self.prepare(decide('e_x08', revision=2), status=409)['code'], 'REVIEW_BLOCKED')
        with patch.object(gui_sessions, 'compile_proposal', side_effect=gui_sessions.CompileError('does not compile')):
            self.assertEqual(self.prepare(decide('e_x08'), status=400)['code'], 'COMPILE_ERROR')
        self.assertEqual(self.post(DEFERS, {'items': [{'edgeId': 'e_x08', 'revision': 2, 'action': 'defer'}]}, 409)['error']['code'],
                         'REVIEW_BLOCKED')
        self.assertFalse((self.app / 'design').exists())
        self.assertEqual(self.prepare(decide('e_x08'))['state'], 'open')


class StoredRecordTests(SessionCase):
    """A record of the work folder is read for the types of the fields the card and the states read.

    A session.json that lacks a field the server writes, or holds one of another type, is no session: its
    folder is counted in `ignored`, and no review route fails over it. The same for abandon.json.
    """
    ODD = (None, True, 7, 1.5, 'x', [], {})
    # The odd values a field takes all the same, because they are of its type (`schemaVersion` is not read).
    TAKEN = {'schemaVersion': ODD, 'createdAt': ('x',), 'proposalId': ('x',), 'changeSetId': ('x',), 'requestHash': ('x',),
             'supersedes': (None, 'x'), 'impactCount': (7,)}
    ROW_TAKEN = {'edgeId': ('x',), 'revision': (7,), 'note': (None, 'x'), 'operationId': ('x',), 'type': ('x',), 'statusBefore': ('x',),
                 'statusAfter': ('x',)}
    VIEWS = ('queue', 'deferred', 'batched', 'rejected')

    def setUp(self):
        super().setUp()
        self.serve(edit=True)
        self.real = self.prepare(decide('e_x03', note='kept'))['id']
        self.record = self.document(self.real, 'session.json')
        self.planted = 0

    def plant(self, change=None, raw=None):
        """One more folder whose session.json is the real one, renamed for its folder and then changed: (name, document)."""
        self.planted += 1
        name = f'20261109T000000Z-{self.planted:08x}'
        document = json.loads(json.dumps({**self.record, 'id': name, 'proposalId': f'prop_guirev_{name}'}))
        if change is not None:
            change(document)
        (self.work / name).mkdir()
        (self.work / name / 'session.json').write_bytes(encode_json(document) if raw is None else raw(document))
        return name, document

    def answers(self, planted):
        """The status of every review route, read and write, asked once."""
        blocked = {'decisions': [decide('e_nope')]}
        asked = {'summary': self.request('/api/review/summary'),
                 **{f'view {view}': self.request(f'/api/find?kind=suggested_edges&view={view}') for view in self.VIEWS},
                 'evidence': self.request('/api/review/edges/e_x03'),
                 'sessions': self.request(SESSIONS), 'card': self.request(f'{SESSIONS}/{self.real}'),
                 'planted card': self.request(f'{SESSIONS}/{planted}'),
                 'abandon planted': self.request(f'{SESSIONS}/{planted}/abandon', method='POST', body={}),
                 'prepare': self.request(SESSIONS, method='POST', body=blocked),
                 'replace planted': self.request(SESSIONS, method='POST', body={**blocked, 'supersedes': planted}),
                 'defers': self.request(DEFERS, method='POST', body={'items': [{'edgeId': 'e_nope', 'revision': 1, 'action': 'defer'}]})}
        return {name: status for name, (status, _) in asked.items()}

    ANSWERS = {'summary': 200, 'view queue': 200, 'view deferred': 200, 'view batched': 200, 'view rejected': 200, 'evidence': 200,
               'sessions': 200, 'card': 200, 'planted card': 404, 'abandon planted': 404, 'prepare': 409, 'replace planted': 404,
               'defers': 409}

    def test_a_session_json_that_lacks_a_field_is_no_session_and_no_route_fails(self):
        row = self.record['decisions'][0]
        self.assertEqual(sorted(self.record), sorted(['schemaVersion', 'kind', 'id', 'createdAt', 'proposalId', 'changeSetId', 'requestHash',
                                                       'supersedes', 'decisions', 'approvalRequirement', 'impactCount']))
        self.assertEqual(sorted(row), sorted(['edgeId', 'decision', 'revision', 'note', 'operationId', 'type', 'from', 'to',
                                               'statusBefore', 'statusAfter']))
        self.assertEqual(sorted(row['from']), ['id', 'key', 'layer', 'title'])
        cases = [(f'without {key}', lambda document, key=key: document.pop(key)) for key in self.record]
        cases += [(f'a decision without {key}', lambda document, key=key: document['decisions'][0].pop(key)) for key in row]
        cases += [(f'a {side} Node without {key}', lambda document, side=side, key=key: document['decisions'][0][side].pop(key))
                  for side in ('from', 'to') for key in row[side]]
        cases.append(('an approval requirement without required', lambda document: document['approvalRequirement'].pop('required')))
        for number, (what, change) in enumerate(cases, 1):
            name, document = self.plant(change)
            self.assertIsNone(gui_sessions.session_record(name, document), what)
            # Each alone: every route answers as it does without that folder, and none with a 500.
            self.assertEqual(self.answers(name), self.ANSWERS, what)
            listed = self.sessions()
            self.assertEqual(([item['id'] for item in listed['items']], listed['ignored']), ([self.real], number), what)
        self.assertEqual(self.views(), {'queue': 12, 'deferred': 0, 'batched': 1, 'rejected': 2})
        self.assertEqual(self.card(self.real)['decisions'][0]['note'], 'kept')

    def test_a_session_json_with_a_field_of_another_type_is_no_session_and_no_route_fails(self):
        row = self.record['decisions'][0]
        wrong, right = [], []
        for key in self.record:
            for value in self.ODD:
                (right if value in self.TAKEN.get(key, ()) else wrong).append(
                    (f'{key}={value!r}', lambda document, key=key, value=value: document.update({key: value})))
        for key in row:
            for value in self.ODD:
                (right if value in self.ROW_TAKEN.get(key, ()) else wrong).append(
                    (f'a decision with {key}={value!r}', lambda document, key=key, value=value: document['decisions'][0].update({key: value})))
        for side in ('from', 'to'):
            for key in row[side]:
                for value in self.ODD:
                    (right if value == 'x' else wrong).append(
                        (f'a {side} Node with {key}={value!r}',
                         lambda document, side=side, key=key, value=value: document['decisions'][0][side].update({key: value})))
        wrong += [('required that is no boolean', lambda document: document['approvalRequirement'].update(required='yes')),
                  ('a decision that is no object', lambda document: document['decisions'].append('e_x08'))]
        ignored = []
        for what, change in wrong:
            name, document = self.plant(change)
            self.assertIsNone(gui_sessions.session_record(name, document), what)
            ignored.append(name)
        self.assertEqual(self.answers(ignored[0]), self.ANSWERS)
        listed = self.sessions()
        self.assertEqual(([item['id'] for item in listed['items']], listed['total'], listed['ignored']), ([self.real], 1, len(wrong)))
        for name in ignored[::7]:
            self.assertEqual((self.card(name, 404)['code'], self.abandon(name, 404)['code']), ('NOT_FOUND', 'NOT_FOUND'), name)
        # The table above is held too: a value of the field's own type is taken, and such a record is a session with a card.
        taken = [self.plant(change)[0] for _, change in right]
        self.assertEqual(len(right), 14 + 8 + 8)
        listed = self.get(f'{SESSIONS}?limit=50')['result']
        self.assertEqual((listed['total'], listed['ignored']), (1 + len(right), len(wrong)))
        for name in taken:
            self.assertEqual(self.card(name)['id'], name)

    def test_what_is_read_of_a_session_json_is_exactly_what_the_server_writes(self):
        name, document = self.plant(lambda document: (document.update(extra='field', approvalRequirement={
            **document['approvalRequirement'], 'more': {'of': ['Core']}}), document['decisions'][0].update(extra=1),
            document['decisions'][0]['from'].update(lifecycle='draft')))
        read = gui_sessions.session_record(name, document)
        self.assertEqual(list(read), list(gui_sessions.SESSION_KEYS))
        self.assertEqual(read, {**self.record, 'id': name, 'proposalId': f'prop_guirev_{name}',
                                'approvalRequirement': document['approvalRequirement']})
        self.assertEqual(self.card(name)['approvalRequirement']['more'], {'of': ['Core']})  # Core's object is passed on whole
        self.assertEqual(gui_sessions.session_record(self.real, self.record), self.record)  # what the server wrote is what it reads

    def test_a_number_that_is_no_json_never_reaches_an_answer(self):
        """NaN, Infinity and a number beyond a float are read by Python and by no browser: a session.json that hands one
        to the card (in Core's approval requirement) is no record, and one in a field nobody reads is passed over."""
        planted = {}
        for value in ('NaN', 'Infinity', '-Infinity', '1e999', '-1e999', '1.5'):
            raw = lambda document, value=value: encode_json(document).replace(  # noqa: E731
                b'"required": true', f'"required": true, "odd": {value}'.encode('ascii'), 1)
            planted[value] = self.plant(raw=raw)[0]
            self.assertIn(f'"odd": {value}'.encode('ascii'), (self.work / planted[value] / 'session.json').read_bytes())
        listed = self.sessions()
        self.assertEqual((sorted(item['id'] for item in listed['items']), listed['ignored']), (sorted([self.real, planted['1.5']]), 5))
        self.assertEqual(self.card(planted['1.5'])['approvalRequirement']['odd'], 1.5)  # a number that is JSON is Core's to keep
        for value, name in planted.items():
            if value != '1.5':
                self.assertEqual((self.card(name, 404)['code'], self.abandon(name, 404)['code']), ('NOT_FOUND', 'NOT_FOUND'), value)
                self.assertFalse((self.work / name / 'abandon.json').exists(), value)
        self.assertEqual(self.answers(planted['NaN']), self.ANSWERS)
        # An abandon.json or a defers file with such a number in a field that is not read is a record: the number is not sent.
        (self.work / self.real / 'abandon.json').write_bytes(
            b'{"schemaVersion": "0.0.1", "kind": "gui_review_abandon", "sessionId": "%s", "abandonedAt": "2026-11-10T03:00:00Z", "odd": NaN}'
            % self.real.encode('ascii'))
        (self.work / 'defers').mkdir()
        (self.work / 'defers' / '20261110T020000000000Z-aaaaaaaa.json').write_bytes(
            b'{"schemaVersion": "0.0.1", "recordedAt": "2026-11-10T02:00:00.000000Z", "odd": Infinity, '
            b'"items": [{"edgeId": "e_x08", "revision": 1, "action": "defer", "note": null}]}')
        card = self.card(self.real)
        self.assertEqual((card['state'], card['abandonedAt']), ('abandoned', '2026-11-10T03:00:00Z'))
        self.assertEqual((self.views()['deferred'], self.sessions()['ignored']), (1, 5))

    def test_a_record_file_nested_too_deep_or_over_four_mebibytes_is_no_record_and_fails_no_route(self):
        deep, _ = self.plant(raw=lambda document: b'[' * 100000)
        most = gui_sessions.RECORD_BYTES
        self.assertEqual(most, 4 * 1024 * 1024)
        padded = lambda size: lambda document: encode_json(document) + b' ' * (size - len(encode_json(document)))  # noqa: E731
        over, _ = self.plant(raw=padded(most + 1))  # a record the server would take, with white space up to one byte too many
        fits, _ = self.plant(raw=padded(most))
        (self.work / 'defers').mkdir()
        good = encode_json({'schemaVersion': '0.0.1', 'recordedAt': '2026-11-10T03:00:00.000000Z',
                            'items': [{'edgeId': 'e_x08', 'revision': 1, 'action': 'defer', 'note': None}]})
        for name, data in (('20261110T030000000000Z-00000001.json', b'[' * 100000),
                           ('20261110T030000000000Z-00000002.json', good + b' ' * (most + 1 - len(good))),
                           ('20261110T030000000000Z-00000003.json', good + b' ' * (most - len(good)))):
            (self.work / 'defers' / name).write_bytes(data)
        self.assertEqual(self.answers(deep), self.ANSWERS)
        self.assertEqual(self.answers(over), self.ANSWERS)
        listed = self.sessions()
        self.assertEqual((sorted(item['id'] for item in listed['items']), listed['ignored']), (sorted([self.real, fits]), 4))
        self.assertEqual(self.views()['deferred'], 1)  # the defers file of exactly the limit is a record

    def test_a_record_of_another_folder_or_without_a_decision_is_no_session(self):
        row = self.record['decisions'][0]
        rows = lambda count: [{**row, 'edgeId': f'e_many_{number:02d}', 'operationId': f'op_r{number + 1:03d}'}  # noqa: E731
                              for number in range(count)]
        forged = {
            'the id of another folder': lambda record: record.update(id=self.real),
            'no decision': lambda record: record.update(decisions=[]),
            'another kind': lambda record: record.update(kind='gui_review_abandon')}
        for what, change in forged.items():
            name, _ = self.plant(change)
            self.assertEqual(self.card(name, 404)['code'], 'NOT_FOUND', what)
        self.assertEqual(self.sessions()['ignored'], len(forged))
        # The other fields are read for their type: a record of 51 decisions or with a requestHash of any text is a session.
        name, _ = self.plant(lambda record: record.update(decisions=rows(51), requestHash='z' * 63))
        self.assertEqual((self.card(name)['counts'], self.sessions()['ignored']), ({'confirm': 51, 'reject': 0, 'reopen': 0}, len(forged)))

    def test_a_stored_note_is_read_as_it_is_and_a_note_that_is_no_text_makes_the_file_no_record(self):
        notes = ('right\u202eleft', 'bell \x07', '  not stripped ', '', 'x' * 491)
        (self.work / 'defers').mkdir()
        for number, note in enumerate((*notes, 7, ['x']), 1):
            name, _ = self.plant(lambda record, note=note: record['decisions'][0].update(note=note))
            if note in notes:
                self.assertEqual(self.card(name)['decisions'][0]['note'], note)
            else:
                self.assertEqual(self.card(name, 404)['code'], 'NOT_FOUND', repr(note))
            (self.work / 'defers' / f'20261110T030000000000Z-{number:08x}.json').write_bytes(encode_json(
                {'schemaVersion': '0.0.1', 'recordedAt': '2026-11-10T03:00:00.000000Z',
                 'items': [{'edgeId': 'e_x08', 'revision': 1, 'action': 'defer', 'note': note}]}))
        self.assertEqual(self.sessions()['ignored'], 4)
        self.assertEqual([row['defer']['note'] for row in self.get('/api/find?kind=suggested_edges&view=deferred')['result']['items']],
                         ['x' * 491])  # the latest record of the pair that is one

    def test_an_answer_that_holds_a_number_that_is_no_json_is_a_500_a_browser_can_parse(self):
        def browser(data):  # JSON.parse takes neither NaN nor Infinity
            def refuse(text):
                raise ValueError(text)
            return json.loads(data, parse_constant=refuse)

        # Core reads `1e999` in a record as a number beyond every float; the project route would send it as `Infinity`.
        path = self.project / 'config.json'
        text = path.read_text(encoding='utf-8')
        path.write_text(text.rstrip().rstrip('}').rstrip() + ',\n  "odd": 1e999\n}\n', encoding='utf-8')
        self.changed()
        status, data = self.request('/api/project')
        self.assertEqual((status, browser(data)['error']['code'], browser(data)['error']['type']), (500, 'INTERNAL_ERROR', 'ValueError'))
        self.assertIn('not JSON', browser(data)['error']['message'])
        for route in ('/api/review/summary', SESSIONS, '/api/find?kind=suggested_edges', '/api/status'):
            status, data = self.request(route)
            self.assertEqual((status, 'error' in browser(data)), (200, False), route)
        # The sender itself: whatever a handler returns, NaN and Infinity never leave the server.
        for odd in (float('nan'), float('inf'), float('-inf')):
            with patch.object(gui_sessions, 'sessions_payload', lambda *args, odd=odd: {'result': {'odd': odd}}):
                status, data = self.request(SESSIONS)
            self.assertEqual((status, browser(data)['error']['code']), (500, 'INTERNAL_ERROR'), odd)

    def test_an_abandon_json_of_another_shape_carries_no_time_and_no_route_fails(self):
        good = lambda name: {'schemaVersion': '0.0.1', 'kind': 'gui_review_abandon', 'sessionId': name, 'abandonedAt': '2026-11-10T03:00:00Z'}  # noqa: E731
        changes = [('as the server writes it', lambda document: None)]
        changes += [(f'without {key}', lambda document, key=key: document.pop(key)) for key in good('x')]
        changes += [(f'{key}={value!r}', lambda document, key=key, value=value: document.update({key: value}))
                    for key in good('x') for value in self.ODD if not (key == 'abandonedAt' and value == 'x')]
        changes.append(('of another session', lambda document: document.update(sessionId=self.real)))
        read = lambda what: what == 'as the server writes it' or 'schemaVersion' in what  # noqa: E731  (schemaVersion is not read)
        found = {}
        for what, change in changes:
            name, _ = self.plant()
            document = good(name)
            change(document)
            (self.work / name / 'abandon.json').write_bytes(encode_json(document))
            self.assertEqual(gui_sessions.abandon_record(name, document) is None, not read(what), what)
            found[what] = self.card(name)
        for name, data in (('a list', b'[1]'), ('cut short', b'{"schemaVersion": "0.0.1"'), ('not UTF-8', b'\xff\xfe')):
            session, _ = self.plant()
            (self.work / session / 'abandon.json').write_bytes(data)
            found[name] = self.card(session)
        # The file is there, so the batch is abandoned and holds no Edge; its time is told only by a record the server could have written.
        self.assertEqual({card['state'] for card in found.values()}, {'abandoned'})
        self.assertEqual({what: card['abandonedAt'] for what, card in found.items() if card['abandonedAt'] is not None},
                         {what: '2026-11-10T03:00:00Z' for what in found if read(what)})
        self.assertEqual(self.answers('20261109T000000Z-0000ffff'), self.ANSWERS)
        self.assertEqual((self.sessions()['states']['abandoned'], self.sessions()['ignored']), (len(found), 0))
        for card in list(found.values())[:3]:
            self.assertEqual(self.abandon(card['id'], 409)['code'], 'SESSION_CLOSED')


class StateTests(SessionCase):
    """The five states, computed from the files on every read, the first that fits."""

    def test_the_five_states_and_the_order_of_the_list(self):
        self.serve(edit=True)
        applied = self.prepare(decide('e_x00'))['id']
        abandoned = self.prepare(decide('e_i01'))['id']
        replaced = self.prepare(decide('e_x09'))['id']
        stale = self.prepare(decide('e_c01', 'reject'))['id']
        fresh = self.prepare(decide('e_x09'), decide('e_x08'), supersedes=replaced)['id']
        self.assertEqual(self.states(), dict.fromkeys([fresh, stale, replaced, abandoned, applied], 'open') | {replaced: 'superseded'})
        self.abandon(abandoned)
        self.apply(applied)
        self.bump('e_c01')
        listed = self.sessions()
        # The batches that hold Edges first, then the others; in each group the newest first.
        self.assertEqual([(item['id'], item['state']) for item in listed['items']],
                         [(fresh, 'open'), (stale, 'needs_re_prepare'), (replaced, 'superseded'), (abandoned, 'abandoned'),
                          (applied, 'applied')])
        self.assertEqual(listed['states'], {'open': 1, 'needs_re_prepare': 1, 'applied': 1, 'abandoned': 1, 'superseded': 1})
        self.assertEqual((listed['total'], listed['limit'], listed['offset'], listed['workDir'], listed['workDirExists'], listed['ignored']),
                         (5, 50, 0, str(self.work), True, 0))
        cards = {item['id']: self.card(item['id']) for item in listed['items']}
        for item in listed['items']:
            card = cards[item['id']]
            self.assertEqual({key: card[key] for key in item}, item)  # a list item is the card without its two long parts
            self.assertEqual(set(card) - set(item), {'decisions', 'approvalRequirement'})
            holding = item['state'] in ('open', 'needs_re_prepare')
            self.assertEqual((item['canPrepareAgain'], item['canAbandon']), (holding, holding), item['state'])
        self.assertEqual((cards[fresh]['supersedes'], cards[replaced]['supersededBy'], cards[replaced]['supersedes']), (replaced, fresh, None))
        self.assertEqual((cards[abandoned]['abandonedAt'], cards[applied]['abandonedAt']), ('2026-11-10T01:30:05Z', None))
        self.assertEqual([item['id'] for item in self.get(f'{SESSIONS}?limit=2&offset=1')['result']['items']], [stale, replaced])
        self.assertEqual(self.get(f'{SESSIONS}?limit=0')['result']['items'], [])
        for query in ('limit=51', 'limit=-1', 'offset=-1', 'limit=x'):
            self.assertEqual(self.get(f'{SESSIONS}?{query}', 400)['error']['code'], 'INVALID_INPUT')
        # A newer batch that holds nothing comes after the older ones that do.
        newest = self.prepare(decide('e_z01', 'reject'))['id']
        self.abandon(newest)
        self.assertEqual([item['id'] for item in self.sessions()['items']], [fresh, stale, newest, replaced, abandoned, applied])

    def copy_of(self, session, name, created, **change):
        """A session folder made by hand: the files of `session`, its record under another name and time (and with `change`)."""
        record = self.document(session, 'session.json')
        shutil.copytree(self.work / session, self.work / name)
        (self.work / name / 'session.json').write_bytes(encode_json({**record, 'id': name, 'proposalId': f'prop_guirev_{name}',
                                                                      'createdAt': created, **change}))
        return name

    def test_of_two_sessions_that_name_the_same_session_the_earliest_replaced_it(self):
        self.serve(edit=True)
        old = self.prepare(decide('e_x08'))['id']
        new = self.prepare(decide('e_x08'), supersedes=old)['id']
        # The server takes no second batch for a session that is replaced; a record made elsewhere can still name it.
        later = self.copy_of(new, '20261110T020000Z-0000aaaa', '2026-11-10T02:00:00Z')
        self.assertEqual((self.card(old)['state'], self.card(old)['supersededBy']), ('superseded', new))
        earlier = self.copy_of(new, '20261109T000000Z-0000bbbb', '2026-11-09T00:00:00Z')
        self.assertEqual(self.card(old)['supersededBy'], earlier)
        self.assertEqual({self.card(name)['supersedes'] for name in (new, later, earlier)}, {old})

    def test_of_two_sessions_that_hold_the_same_edge_the_earliest_is_its_holder(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x08'))['id']
        later = self.copy_of(first, '20261110T020000Z-0000aaaa', '2026-11-10T02:00:00Z')
        self.assertEqual(self.states(), {first: 'open', later: 'open'})
        holder = lambda: [row['session']['id'] for row in  # noqa: E731
                          self.get('/api/find?kind=suggested_edges&view=batched')['result']['items'] if row['id'] == 'e_x08']
        overlap = lambda: [item['sessionId'] for item in self.prepare(decide('e_x08'), status=409)['blocked']]  # noqa: E731
        self.assertEqual((holder(), overlap(), self.views()['batched']), ([first], [first], 1))
        self.abandon(first)  # the other one holds the Edge from now on
        self.assertEqual((holder(), overlap()), ([later], [later]))

    def test_the_states_of_the_list_count_every_session_whatever_the_page(self):
        self.serve(edit=True)
        made = [self.prepare(decide(edge))['id'] for edge in ('e_x08', 'e_x02', 'e_x03')]
        self.abandon(made[0])
        counts = {'open': 2, 'needs_re_prepare': 0, 'applied': 0, 'abandoned': 1, 'superseded': 0}
        for query, items in (('?limit=1', 1), ('?limit=1&offset=2', 1), ('?limit=0', 0), ('?offset=7', 0), ('', 3)):
            listed = self.get(SESSIONS + query)['result']
            self.assertEqual((len(listed['items']), listed['total'], listed['states']), (items, 3, counts), query)

    def test_the_list_says_whether_the_work_folder_is_there(self):
        self.serve(edit=True)
        self.assertEqual((self.sessions()['workDirExists'], self.on_disk()), (False, None))
        self.prepare(decide('e_x08'))
        self.assertIs(self.sessions()['workDirExists'], True)
        shutil.rmtree(self.work)
        self.assertEqual((self.sessions()['workDirExists'], self.sessions()['total']), (False, 0))
        self.work.write_text('a file is not a folder', encoding='utf-8')
        self.assertIs(self.sessions()['workDirExists'], False)

    def test_a_batch_whose_change_set_file_is_gone_again_no_longer_reads_applied(self):
        self.serve(edit=True)
        made = self.prepare(decide('e_x08'))
        self.apply(made['id'])
        self.changed()
        self.assertEqual(self.states(), {made['id']: 'applied'})
        # What counts is the history of the model as it is now, not one the server saw earlier.
        (self.project / 'changes' / f'{made["changeSetId"]}.json').unlink()
        self.changed()
        self.assertEqual(self.states(), {made['id']: 'needs_re_prepare'})  # its target has other bytes than it prepared against

    def test_an_applied_batch_is_applied_though_its_targets_moved_and_though_it_was_abandoned(self):
        self.serve(edit=True)
        plain = self.prepare(decide('e_x08'), decide('e_x02', 'reject'))['id']
        given_up = self.prepare(decide('e_i01'))['id']
        self.abandon(given_up)
        self.apply(plain)
        self.apply(given_up)  # an abandoned batch's prepared.json is still a request Core takes
        self.changed()
        card = self.card(plain)
        self.assertEqual(card['state'], 'applied')
        # Its own apply raised the revision of its targets and created its ChangeSet file: both would read "changed".
        self.assertEqual([row['current'] for row in card['decisions']],
                         [{'revision': 2, 'status': 'confirmed'}, {'revision': 2, 'status': 'rejected'}])
        self.assertIn(f'changes/{card["changeSetId"]}.json', self.store())
        self.assertEqual((card['canPrepareAgain'], card['canAbandon'], card['notes']), (False, False, []))
        self.assertEqual((self.card(given_up)['state'], self.card(given_up)['abandonedAt']), ('applied', '2026-11-10T01:30:02Z'))
        self.bump('e_x08')  # and later changes of a target leave it applied
        self.assertEqual(self.card(plain)['state'], 'applied')
        for session in (plain, given_up):
            error = self.abandon(session, 409)
            self.assertEqual((error['code'], error['sessionId'], error['state']), ('SESSION_CLOSED', session, 'applied'))

    def test_an_abandoned_batch_is_abandoned_though_its_targets_moved(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        self.assertEqual(self.abandon(session)['state'], 'abandoned')
        self.bump('e_x08')
        card = self.card(session)
        self.assertEqual((card['state'], card['decisions'][0]['current']), ('abandoned', {'revision': 2, 'status': 'suggested'}))
        self.assertEqual(self.views()['batched'], 0)

    def test_a_batch_needs_re_prepare_when_its_request_rebuilds_otherwise(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'), decide('e_x02', 'reject'))['id']
        config = (self.project / 'config.json').read_bytes()
        edge = (self.project / 'model/edges/e_x08.json').read_bytes()
        state = lambda: self.card(session)['state']  # noqa: E731
        self.assertEqual(state(), 'open')
        self.bump('e_x08')
        self.assertEqual(state(), 'needs_re_prepare')
        card = self.card(session)
        self.assertEqual([row['current'] for row in card['decisions']],
                         [{'revision': 2, 'status': 'suggested'}, {'revision': 1, 'status': 'suggested'}])
        self.assertEqual((card['notes'], card['canPrepareAgain'], card['canAbandon']), ([], True, True))
        (self.project / 'model/edges/e_x08.json').write_bytes(edge)
        self.changed()
        self.assertEqual(state(), 'open')  # the request rebuilds to itself again
        self.rewrite('config.json', lambda document: document['project'].update(name='Another name'))
        self.assertEqual(state(), 'open')  # a setting the request does not read
        self.rewrite('config.json', lambda document: document['approval'].update(defaultMode='strict', layerModes={}))
        self.assertEqual(state(), 'needs_re_prepare')
        (self.project / 'config.json').write_bytes(config)
        self.changed()
        self.assertEqual(state(), 'open')
        (self.project / 'model/edges/e_x99_holds_x02.json').unlink()  # a target that is gone
        self.changed()
        card = self.card(session)
        self.assertEqual((card['state'], [row['current'] for row in card['decisions']]),
                         ('needs_re_prepare', [{'revision': 1, 'status': 'suggested'}, None]))
        # Another Edge and a Node title the request does not read change nothing here.
        (self.project / 'model/edges/e_x99_holds_x02.json').write_bytes(
            encode_json({'schemaVersion': '0.0.1', 'id': 'e_x02', 'revision': 1, 'from': 'n_src_1', 'to': 'n_hub_b',
                         'type': 'depends_on', 'status': 'suggested', 'origin': 'ai', 'reason': 'n_src_1 to n_hub_b'}))
        self.bump('e_x03', file='e_x00_holds_x03')
        self.rewrite('model/nodes/n_hub_b.json', lambda node: node.update(title='Another title', revision=2))
        self.assertEqual(state(), 'open')

    def test_a_prepared_json_of_its_request_hash_but_no_prepared_request_needs_re_prepare(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        path = self.work / session / 'prepared.json'
        prepared = json.loads(path.read_text(encoding='utf-8'))
        for broken in ({'requestHash': prepared['requestHash']}, {**prepared, 'changeSet': 7}):
            path.write_bytes(encode_json(broken))
            self.assertEqual(self.states(), {session: 'needs_re_prepare'}, broken)  # never a 500 on the list

    def test_prepare_again_replaces_a_batch_and_leaves_it_out_of_the_checks(self):
        self.serve(edit=True)
        old = self.prepare(decide('e_x09'), decide('e_x02', 'reject'))['id']
        self.bump('e_x02', file='e_x99_holds_x02')
        self.assertEqual(self.card(old)['state'], 'needs_re_prepare')
        # Without `supersedes` the old batch still holds e_x09, and e_w01 would close a cycle with what it waits to confirm.
        self.assertEqual([item['reason'] for item in self.prepare(decide('e_x09'), status=409)['blocked']], ['overlap'])
        self.assertEqual([item['reason'] for item in self.prepare(decide('e_w01'), status=409)['blocked']], ['cycle'])
        new = self.prepare(decide('e_x09'), decide('e_x02', 'reject', revision=2), supersedes=old)
        self.assertEqual((new['state'], new['supersedes'], new['supersededBy']), ('open', old, None))
        self.assertEqual(self.document(new['id'], 'draft.json')['supersedes'], old)
        self.assertNotEqual(new['proposalId'], self.card(old)['proposalId'])  # a new Proposal ID, so another ChangeSet ID
        self.assertNotEqual(new['changeSetId'], self.card(old)['changeSetId'])
        replaced = self.card(old)
        self.assertEqual((replaced['state'], replaced['supersededBy'], replaced['canPrepareAgain'], replaced['canAbandon']),
                         ('superseded', new['id'], False, False))
        self.assertEqual(self.views()['batched'], 2)
        # A batch that is closed cannot be replaced or abandoned; one that does not exist is not found.
        for decisions in ([decide('e_i01')], [decide('e_nope')]):
            error = self.prepare(*decisions, supersedes=old, status=409)
            self.assertEqual((error['code'], error['sessionId'], error['state']), ('SESSION_CLOSED', old, 'superseded'))
        self.assertEqual(self.abandon(old, 409)['code'], 'SESSION_CLOSED')
        self.assertEqual(self.prepare(decide('e_i01'), supersedes='20261110T999999Z-00000000', status=404)['code'], 'NOT_FOUND')
        # The decisions of the new batch need not be those of the old one: what it no longer names is free again.
        third = self.prepare(decide('e_i01'), supersedes=new['id'])
        self.assertEqual((self.card(new['id'])['state'], third['state']), ('superseded', 'open'))
        self.assertEqual(self.prepare(decide('e_x09'))['state'], 'open')

    def test_abandon_is_taken_while_a_batch_holds_its_edges_and_writes_one_file(self):
        self.serve(edit=True)
        open_, stale = self.prepare(decide('e_x08'))['id'], self.prepare(decide('e_x02', 'reject'))['id']
        self.bump('e_x02', file='e_x99_holds_x02')
        self.assertEqual(self.states(), {open_: 'open', stale: 'needs_re_prepare'})
        for session in (open_, stale):
            card = self.abandon(session)
            self.assertEqual((card['state'], card['id'], card['canAbandon'], card['canPrepareAgain'], card['notes']),
                             ('abandoned', session, False, False, []))
            self.assertEqual(card, self.card(session))
            self.assertEqual(sorted(path.name for path in (self.work / session).iterdir()), sorted([*SESSION_FILES, 'abandon.json']))
        self.assertEqual(self.views(), {'queue': 13, 'deferred': 0, 'batched': 0, 'rejected': 2})
        self.assertEqual(self.abandon('20261110T999999Z-00000000', 404)['code'], 'NOT_FOUND')

    def test_two_open_batches_of_which_one_is_applied_leave_the_other_open_with_its_note(self):
        """Batch A confirms X -> Y, batch B confirms Y -> Z. A confirmation reaches only its own source (Y for B), so
        applying A leaves B's request as it was and B stays open. Once a setting B's request reads changes, B no longer
        rebuilds to itself: it needs re-prepare and Core refuses it. Every open card carries the note and the action."""
        for name in ('n_chain_x', 'n_chain_y', 'n_chain_z'):
            self.node(name, 'L3')
        self.edge('e_chain_xy', 'n_chain_x', 'n_chain_y')
        self.edge('e_chain_yz', 'n_chain_y', 'n_chain_z')
        self.serve(edit=True)
        first, second = self.prepare(decide('e_chain_xy'))['id'], self.prepare(decide('e_chain_yz'))['id']
        self.assertEqual(self.apply(first)['status'], 'applied')
        self.changed()
        self.assertEqual((self.card(first)['state'], self.card(second)['state']), ('applied', 'open'))
        self.rewrite('config.json', lambda document: document['approval'].update(defaultMode='strict', layerModes={}))
        card = self.card(second)
        self.assertEqual((self.card(first)['state'], card['state']), ('applied', 'needs_re_prepare'))
        self.assertEqual((card['notes'], card['canPrepareAgain']), ([], True))
        with self.assertRaises(ApplyError) as refused:
            self.apply(second)
        self.assertEqual(refused.exception.code, 'PRECONDITION_CONFLICT')
        self.changed()
        self.assertEqual(self.card(second)['state'], 'needs_re_prepare')
        # Prepare again makes a request Core takes.
        again = self.prepare(decide('e_chain_yz'), supersedes=second)['id']
        self.assertEqual(self.apply(again)['status'], 'applied')
        self.changed()
        self.assertEqual(self.states(), {first: 'applied', second: 'superseded', again: 'applied'})

    def test_a_batch_applied_in_a_terminal_reads_applied_on_the_next_request_of_the_same_server(self):
        # The store's folders are given an old time first, so that the server's probe (one stat of each) sees
        # the apply whatever the clock's step is; `changed()` is not called in this test.
        for name in gui_api.WATCHED:
            if (self.project / name).exists():
                os.utime(self.project / name, (1_000_000_000, 1_000_000_000))
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'), decide('e_x02', 'reject'))['id']
        self.assertEqual((self.card(session)['state'], self.views()), ('open', {'queue': 11, 'deferred': 0, 'batched': 2, 'rejected': 2}))
        generation = self.get(f'{SESSIONS}/{session}')['gui']['generation']
        self.assertEqual(self.apply(session)['status'], 'applied')
        answer = self.get(f'{SESSIONS}/{session}')
        self.assertEqual((answer['result']['state'], answer['gui']['generation']), ('applied', generation + 1))
        self.assertEqual(self.views(), {'queue': 11, 'deferred': 0, 'batched': 0, 'rejected': 3})
        self.assertEqual(self.sessions()['states']['applied'], 1)

    def test_a_session_another_process_wrote_is_seen_by_the_next_request(self):
        self.serve(edit=True)
        self.assertEqual((self.sessions()['total'], self.views()['queue']), (0, 13))
        other = gui_api.GuiContext(self.project, None, None, True)  # another server on the same project and work folder
        made = gui_sessions.create_session(other, {'decisions': [decide('e_x08')]})['result']['id']
        self.assertEqual((self.states(), self.views()['queue'], self.views()['batched']), ({made: 'open'}, 12, 1))
        self.assertEqual(self.prepare(decide('e_x08'), status=409)['blocked'][0]['sessionId'], made)
        gui_sessions.abandon_session(other, made, {})
        self.assertEqual((self.states(), self.views()['queue']), ({made: 'abandoned'}, 13))
        shutil.rmtree(self.work / made)  # and a folder that is taken away is gone from the list
        self.assertEqual(self.sessions()['total'], 0)

    def test_the_server_never_looks_at_an_approval(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        (self.work / session / 'approval.json').mkdir()  # whoever opened it as a file would fail
        card = self.card(session)
        self.assertEqual((card['state'], self.sessions()['items'][0]['state']), ('open', 'open'))
        self.assertNotIn('approval', {key.lower() for key in card} - {'approvalrequired', 'approvalrequirement', 'explicitapproval'})
        self.assertEqual(self.abandon(session)['state'], 'abandoned')
        self.assertEqual(list((self.work / session / 'approval.json').iterdir()), [])


class CardTests(SessionCase):
    def test_the_answer_of_a_post_is_the_card_the_read_gives(self):
        self.serve(edit=True)
        posted = self.post(SESSIONS, {'decisions': [decide('e_x08', note='checked'), decide('e_x02', 'reject'), decide('e_j00', 'reopen')]})
        session = posted['result']['id']
        read = self.get(f'{SESSIONS}/{session}')
        self.assertEqual(posted, read)
        card, prepared = read['result'], self.document(session, 'prepared.json')
        self.assertEqual(read['gui'], {'edit': True, 'workDir': str(self.work), 'snapshotHash': self.server.app.ctx.cache.snapshot_hash,
                                       'generation': self.server.app.ctx.cache.generation})
        self.assertEqual((card['requestHash'], card['hash8'], card['changeSetId'], card['proposalId']),
                         (prepared['requestHash'], prepared['requestHash'][:8], prepared['changeSet']['id'], f'prop_guirev_{session}'))
        self.assertEqual(card['approvalRequirement'], prepared['approvalRequirement'])
        self.assertEqual((card['approvalRequired'], card['impactCount']), (prepared['approvalRequirement']['required'], len(prepared['impacts'])))
        self.assertGreater(card['impactCount'], 0)
        self.assertEqual(card['counts'], {'confirm': 1, 'reject': 1, 'reopen': 1})
        query = ModelQuery(self.project)
        node = lambda node_id: {key: query.nodes[node_id][key] for key in ('id', 'key', 'title', 'layer')}  # noqa: E731
        self.assertEqual(card['decisions'], [
            {'edgeId': 'e_x08', 'operationId': 'op_r001', 'decision': 'confirm', 'revision': 1, 'note': 'checked', 'type': 'depends_on',
             'from': node('n_src_5'), 'to': node('n_hub_b'), 'statusBefore': 'suggested', 'statusAfter': 'confirmed',
             'current': {'revision': 1, 'status': 'suggested'}},
            {'edgeId': 'e_x02', 'operationId': 'op_r002', 'decision': 'reject', 'revision': 1, 'note': None, 'type': 'depends_on',
             'from': node('n_src_1'), 'to': node('n_hub_b'), 'statusBefore': 'suggested', 'statusAfter': 'rejected',
             'current': {'revision': 1, 'status': 'suggested'}},
            {'edgeId': 'e_j00', 'operationId': 'op_r003', 'decision': 'reopen', 'revision': 1, 'note': None, 'type': 'depends_on',
             'from': node('n_six'), 'to': node('n_hub_a'), 'statusBefore': 'rejected', 'statusAfter': 'suggested',
             'current': {'revision': 1, 'status': 'rejected'}}])
        # The row's "after" is the patch of that operation in prepared.json.
        patches = {op['id']: (op['targetId'], op['patch']) for op in prepared['changeSet']['operations']}
        for row in card['decisions']:
            self.assertEqual(patches[row['operationId']], (row['edgeId'], [{'op': 'replace', 'path': '/status', 'value': row['statusAfter']}]))

    def test_the_two_commands_quote_the_folder_and_name_no_approver(self):
        elsewhere = self.app / "it's a folder; $(touch x)"
        self.serve(edit=True, work_dir=elsewhere)
        card = self.prepare(decide('e_x08'))
        folder = elsewhere / card['id']
        self.assertEqual(card['folder'], str(folder))
        # The placeholder is the last word: unedited, the line ends in a redirection without a target, which a
        # shell refuses before it runs anything (ShellTests).
        self.assertEqual(shlex.split(card['commands']['approve']),
                         ['inspan', 'approve', str(folder / 'prepared.json'), '--out', str(folder / 'approval.json'), '--by', '<name>'])
        self.assertTrue(card['commands']['approve'].endswith(' --by <name>'))
        self.assertEqual(shlex.split(card['commands']['apply']),
                         ['inspan', 'apply', str(folder / 'prepared.json'), '--approval', str(folder / 'approval.json'),
                          '--project', str(self.app)])
        self.assertEqual((card['commands']['approverPlaceholder'], gui_sessions.APPROVER_PLACEHOLDER), ('<name>', '<name>'))
        self.assertEqual(card['commands']['approve'].count('<name>'), 1)
        # `inspan approve` takes no --project; `inspan apply` takes both files the lines name.
        parser = cli.parser()
        approve = parser.parse_args(shlex.split(card['commands']['approve'].replace('<name>', 'someone'))[1:])
        apply_ = parser.parse_args(shlex.split(card['commands']['apply'])[1:])
        self.assertEqual((approve.prepared, approve.by, approve.out, approve.non_interactive),
                         (folder / 'prepared.json', 'someone', folder / 'approval.json', False))
        self.assertEqual((apply_.prepared, apply_.approval, apply_.subproject), (folder / 'prepared.json', folder / 'approval.json', self.app))
        self.assertNotIn('--project', card['commands']['approve'])
        self.assertNotIn('non-interactive', card['commands']['approve'])

    def test_the_one_line_approves_and_applies_in_the_terminal_and_names_no_approver(self):
        elsewhere = self.app / "it's a folder; $(touch x)"
        self.serve(edit=True, work_dir=elsewhere)
        card = self.prepare(decide('e_x08'))
        folder = elsewhere / card['id']
        line = card['commands']['run']
        # apply --approve asks the name and `yes <hash8>` itself and writes approval.json next to prepared.json.
        self.assertEqual(shlex.split(line), ['inspan', 'apply', str(folder / 'prepared.json'), '--approve', '--project', str(self.app)])
        self.assertNotIn('<name>', line)
        self.assertNotIn('non-interactive', line)
        parsed = cli.parser().parse_args(shlex.split(line)[1:])
        self.assertEqual((parsed.command, parsed.prepared, parsed.approve, parsed.approval, parsed.subproject),
                         ('apply', folder / 'prepared.json', True, None, self.app))
        self.assertEqual(folder / 'approval.json', parsed.prepared.parent / 'approval.json', 'the file the two steps name')


class ShellTests(SessionCase):
    """The approve line names no approver. Pasted as it is, it must run nothing, in any folder."""
    SHELLS = [name for name in ('bash', 'dash', 'zsh', 'ksh', 'sh') if shutil.which(name)]

    def stage(self):
        """(a folder with a file called `name` and a stand-in `inspan` on the PATH that leaves a mark when it runs, its environment)."""
        folder = self.app / 'terminal'
        (folder / 'bin').mkdir(parents=True)
        (folder / 'name').write_text('a file that happens to be called name\n', encoding='utf-8')
        fake = folder / 'bin' / 'inspan'
        fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$INSPAN_RAN"\n', encoding='utf-8')
        fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
        return folder, {**os.environ, 'PATH': f'{folder / "bin"}{os.pathsep}{os.environ["PATH"]}', 'INSPAN_RAN': str(folder / 'ran')}

    @unittest.skipUnless(SHELLS and os.name != 'nt', 'needs a POSIX shell')
    def test_the_approve_line_pasted_unedited_is_a_syntax_error_that_runs_nothing_and_makes_no_file(self):
        self.serve(edit=True, work_dir=self.app / "it's a folder; $(touch x)")
        line = self.prepare(decide('e_x08'))['commands']['approve']
        folder, environment = self.stage()
        listing = lambda: sorted(path.relative_to(self.app).as_posix() for path in self.app.rglob('*')  # noqa: E731
                                 if '.inspan' not in path.parts)
        before = listing()
        for shell in self.SHELLS:
            for text in (line, line + '\n', f'{line}\necho after > after.txt\n'):  # typed, pasted with its line end, pasted with more
                done = subprocess.run([shell, '-c', text], cwd=folder, env=environment, stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True, timeout=60)
                self.assertNotEqual(done.returncode, 0, (shell, text, done.stderr))
                self.assertRegex(done.stderr.lower(), 'syntax error|parse error|unexpected', (shell, done.stderr))
                self.assertEqual(listing(), before, (shell, text))  # no mark of a run, no file called --out, no approval.json
            # The same line read from a script file or typed at a prompt (standard input) is refused the same way.
            done = subprocess.run([shell], input=line + '\n', cwd=folder, env=environment, capture_output=True, text=True, timeout=60)
            self.assertNotEqual(done.returncode, 0, (shell, done.stderr))
            self.assertEqual(listing(), before, shell)
        # The stand-in does leave its mark when a line runs: with the name filled in, the same line calls `inspan approve`.
        done = subprocess.run([self.SHELLS[0], '-c', line.replace('<name>', 'kim')], cwd=folder, env=environment,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        ran = (folder / 'ran').read_text(encoding='utf-8').splitlines()
        self.assertEqual((ran[0], ran[2:]), ('approve', ['--out', str(Path(ran[1]).parent / 'approval.json'), '--by', 'kim']))
        self.assertEqual(listing(), sorted(before + ['terminal/ran']))

    def test_the_apply_line_quotes_the_project_folder(self):
        odd = self.app / "s p'x; $(touch y)"
        shutil.copytree(self.project, odd / '.inspan')
        self.project, self.app = odd / '.inspan', odd
        self.serve(edit=True)
        card = self.prepare(decide('e_x08'))
        folder = odd / 'design' / 'gui' / card['id']
        self.assertEqual(shlex.split(card['commands']['apply']),
                         ['inspan', 'apply', str(folder / 'prepared.json'), '--approval', str(folder / 'approval.json'), '--project', str(odd)])
        self.assertEqual(cli.parser().parse_args(shlex.split(card['commands']['apply'])[1:]).subproject, odd)
        if not self.SHELLS or os.name == 'nt':
            return
        terminal, environment = self.stage()
        for shell in self.SHELLS:  # the folder's name reaches the command as one word and nothing in it is run
            done = subprocess.run([shell, '-c', card['commands']['apply']], cwd=terminal, env=environment, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, (terminal / 'ran').read_text(encoding='utf-8').splitlines()[-2:]),
                             (0, ['--project', str(odd)]), (shell, done.stderr))
            self.assertEqual(sorted(path.name for path in terminal.iterdir()), ['bin', 'name', 'ran'])

    @unittest.skipUnless(SHELLS and os.name != 'nt', 'needs a POSIX shell')
    def test_the_one_line_is_a_single_simple_command_with_no_placeholder(self):
        self.serve(edit=True, work_dir=self.app / "it's a folder; $(touch x) && echo y")
        card = self.prepare(decide('e_x08'))
        line = card['commands']['run']
        folder, environment = self.stage()
        expected = ['apply', str(Path(card['folder']) / 'prepared.json'), '--approve', '--project', str(self.app)]
        for shell in self.SHELLS:
            for text in (line, line + '\n'):  # typed, or pasted with its line end
                (folder / 'ran').unlink(missing_ok=True)
                done = subprocess.run([shell, '-c', text], cwd=folder, env=environment, stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True, timeout=60)
                # One run of `inspan` with every word as the server wrote it: nothing else runs, no file is made.
                self.assertEqual((done.returncode, done.stdout), (0, ''), (shell, done.stderr))
                self.assertEqual((folder / 'ran').read_text(encoding='utf-8').splitlines(), expected, shell)
                self.assertEqual(sorted(path.name for path in folder.iterdir()), ['bin', 'name', 'ran'])

    @unittest.skipUnless(SHELLS and os.name != 'nt', 'needs a POSIX shell')
    def test_with_the_placeholder_in_the_middle_the_same_shells_would_run_the_command(self):
        """Why the placeholder is last: `--by <name> --out FILE` reads a file `name` and writes one called `--out`."""
        folder, environment = self.stage()
        done = subprocess.run([self.SHELLS[0], '-c', 'inspan approve prepared.json --by <name> --out approval.json'], cwd=folder,
                              env=environment, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, (folder / 'ran').read_text(encoding='utf-8').split()),
                         (0, ['approve', 'prepared.json', '--by', 'approval.json']))
        self.assertTrue((folder / '--out').is_file())


class AnswerTests(SessionCase):
    """A write that is on disk answers 200: the answer is made before the first file and nothing is read again after the last.

    (All or nothing in both directions: an answer other than 200 means nothing was written, 500 WORK_WRITE_FAILED excepted.)
    """

    def failing_after(self, target, name, failure, calls=1):
        """`target.name` works `calls` times and then raises `failure`, as a store or a folder that turns bad during a request."""
        real, count = getattr(target, name), itertools.count(1)

        def stand_in(*args, **kwargs):
            if next(count) > calls:
                raise failure
            return real(*args, **kwargs)
        return patch.object(target, name, stand_in)

    def test_a_store_that_turns_busy_or_bad_after_the_write_does_not_turn_the_answer_into_an_error(self):
        from inspan.core.model_store import StoreBusyError
        self.serve(edit=True)
        cache = self.server.app.ctx.cache
        edges = iter(('e_x08', 'e_x02', 'e_x03', 'e_x09', 'e_x00', 'e_i01'))
        failures = (StoreBusyError('project is busy with another Core operation'), RuntimeError('unexpected'))
        for failure in failures:
            # The handler reads the model once, before it checks anything; a second read is the one that fails.
            with self.failing_after(cache, 'current', failure):
                made = self.prepare(decide(next(edges), note='kept'))
            self.assertEqual((made['state'], made['decisions'][0]['note'], made['canAbandon']), ('open', 'kept', True))
            self.assertEqual(self.on_disk().count(f'{made["id"]}/session.json'), 1)
            self.assertEqual(self.card(made['id']), made)  # the answer was the card a read gives
            self.assertEqual(self.states()[made['id']], 'open')  # and the list shows that session
            with self.failing_after(cache, 'current', failure):
                gone = self.abandon(made['id'])
            self.assertEqual((gone['state'], gone['abandonedAt'], gone['canAbandon'], gone['notes']),
                             ('abandoned', self.document(made['id'], 'abandon.json')['abandonedAt'], False, []))
            self.assertEqual(self.card(made['id']), gone)
            with self.failing_after(cache, 'current', failure):
                saved = self.post(DEFERS, {'items': [{'edgeId': next(edges), 'revision': 1, 'action': 'defer'}]})['result']
            self.assertIn(f'defers/{saved["file"]}', self.on_disk())
        self.assertEqual((self.sessions()['states']['abandoned'], self.views()['deferred']), (2, 2))

    def test_a_work_folder_that_cannot_be_read_after_the_write_does_not_turn_the_answer_into_an_error(self):
        self.serve(edit=True)
        first = self.prepare(decide('e_x02', 'reject'))['id']
        with self.failing_after(gui_sessions, 'work_state', OSError(5, 'Input/output error')):
            made = self.prepare(decide('e_x08'))
            self.assertEqual(made['state'], 'open')
        with self.failing_after(gui_sessions, 'work_state', OSError(5, 'Input/output error')):
            self.assertEqual(self.abandon(first)['state'], 'abandoned')
        with self.failing_after(gui_sessions, 'work_state', OSError(5, 'Input/output error')):
            self.post(DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]})
        self.assertEqual((self.states(), self.views()['deferred']), ({made['id']: 'open', first: 'abandoned'}, 1))

    def test_an_answer_that_cannot_be_made_fails_before_anything_is_written(self):
        self.serve(edit=True)
        held = self.prepare(decide('e_x02', 'reject'))['id']
        before = self.on_disk()
        with patch.object(gui_sessions, 'card', side_effect=KeyError('note')):
            self.assertEqual(self.prepare(decide('e_x08'), status=500)['code'], 'INTERNAL_ERROR')
            self.assertEqual(self.abandon(held, status=500)['code'], 'INTERNAL_ERROR')
        self.assertEqual(self.on_disk(), before)
        self.assertEqual(self.card(held)['state'], 'open')
        self.assertEqual(self.abandon(held)['state'], 'abandoned')  # the server still answers


class GateTests(SessionCase):
    """The write gate: taken first and never waited for, outside CORE_GATE, released before the answer is sent."""

    def writes(self, session):
        return [(SESSIONS, {'decisions': [decide('e_x02', 'reject')]}),
                (DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]}),
                (f'{SESSIONS}/{session}/abandon', {})]

    def test_a_held_write_gate_answers_gui_busy_at_once_and_only_the_review_writes(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        before = self.on_disk()
        self.assertTrue(gui_server.WRITE_GATE.acquire(blocking=False))
        try:
            for path, body in self.writes(session):
                self.assertEqual(self.post(path, body, 423)['error']['code'], 'GUI_BUSY', path)  # it would wait for ever otherwise
            self.assertEqual(self.on_disk(), before)
            # Reads and the export do not take this gate.
            self.assertEqual(self.card(session)['state'], 'open')
            self.assertEqual(self.post('/api/export', {'format': 'docx'}, 400)['error']['code'], 'INVALID_INPUT')
        finally:
            gui_server.WRITE_GATE.release()
        for path, body in self.writes(session):
            self.post(path, body)

    def test_a_body_is_read_and_refused_before_the_write_gate_is_asked(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        self.assertTrue(gui_server.WRITE_GATE.acquire(blocking=False))
        try:
            for path, body in self.writes(session):
                # A body that is no object is the request's fault whatever the server is doing: 400, not "busy".
                self.assertEqual(self.post(path, [body], 400)['error']['code'], 'INVALID_INPUT', path)
                status, data = self.request(path, method='POST', body=b'{"decisions": [', headers={'Content-Type': 'application/json'})
                self.assertEqual((status, json.loads(data)['error']['code']), (400, 'INVALID_INPUT'), path)
                self.assertEqual(self.post(path, body, 423)['error']['code'], 'GUI_BUSY', path)  # a body the server takes waits its turn
        finally:
            gui_server.WRITE_GATE.release()

    def test_the_work_state_is_made_once_for_the_requests_of_an_unchanged_model_and_folder(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        self.post(DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]})
        self.sessions()
        made, real = [], gui_sessions.WorkState

        class Counting(real):
            def __init__(self, cache, folder):
                made.append(folder.version)
                super().__init__(cache, folder)

        reads = ('/api/review/summary', SESSIONS, f'{SESSIONS}/{session}', '/api/find?kind=suggested_edges',
                 '/api/find?kind=suggested_edges&view=batched', '/api/find?kind=suggested_edges&view=deferred', '/api/review/edges/e_x08')
        with patch.object(gui_sessions, 'WorkState', Counting):
            for path in reads + reads:
                self.get(path)
            self.assertEqual(made, [])  # what the records mean was worked out before and is kept
            self.post(DEFERS, {'items': [{'edgeId': 'e_x02', 'revision': 1, 'action': 'defer'}]})
            for path in reads:
                self.get(path)
            self.assertEqual(len(made), 1)  # once more for the folder with one record more
            self.bump('e_x09')
            for path in reads:
                self.get(path)
            self.assertEqual(len(made), 2)  # and once for the model that moved

    def test_a_core_gate_held_longer_than_the_wait_answers_gui_busy_and_frees_the_write_gate(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        before = self.on_disk()
        with patch.object(gui_server, 'GATE_TIMEOUT', 0.05):
            self.assertTrue(gui_server.CORE_GATE.acquire(blocking=False))
            try:
                for path, body in self.writes(session):
                    self.assertEqual(self.post(path, body, 423)['error']['code'], 'GUI_BUSY', path)
                    self.assertFalse(gui_server.WRITE_GATE.locked(), path)
            finally:
                gui_server.CORE_GATE.release()
        self.assertEqual(self.on_disk(), before)
        for path, body in self.writes(session):
            self.post(path, body)

    def test_the_write_gate_is_asked_without_waiting_and_before_the_core_gate(self):
        self.serve(edit=True)
        session = self.prepare(decide('e_x08'))['id']
        seen = []

        class Recording:
            """A gate that notes how it is asked; `taken` makes it answer as a gate somebody else holds."""

            def __init__(self, name, gate, taken=False):
                self.name, self.gate, self.taken = name, gate, taken

            def acquire(self, blocking=True, timeout=-1):
                seen.append((self.name, 'acquire', blocking, timeout))
                return False if self.taken else self.gate.acquire(blocking, timeout)

            def release(self):
                seen.append((self.name, 'release'))
                self.gate.release()

            def locked(self):
                return self.gate.locked()

        core = ('core', 'acquire', True, gui_server.GATE_TIMEOUT)
        with patch.object(gui_server, 'WRITE_GATE', Recording('write', threading.Lock())), \
                patch.object(gui_server, 'CORE_GATE', Recording('core', threading.Lock())):
            for path, body in self.writes(session):
                del seen[:]
                self.post(path, body)
                # Outside first and without waiting, then the gate every Core call takes; freed in the reverse order.
                self.assertEqual(seen, [('write', 'acquire', False, -1), core, ('core', 'release'), ('write', 'release')], path)
            del seen[:]
            self.card(session)
            self.post('/api/export', {'format': 'docx'}, 400)
            self.assertEqual(seen, [core, ('core', 'release')] * 2)  # a read and the export never ask for the write gate
        before = self.on_disk()
        with patch.object(gui_server, 'WRITE_GATE', Recording('write', threading.Lock(), taken=True)), \
                patch.object(gui_server, 'CORE_GATE', Recording('core', threading.Lock())):
            for path, body in self.writes(session):
                del seen[:]
                self.assertEqual(self.post(path, body, 423)['error']['code'], 'GUI_BUSY', path)
                self.assertEqual(seen, [('write', 'acquire', False, -1)], path)  # refused at once: no wait, no Core gate, nothing to free
        self.assertEqual(self.on_disk(), before)

    def test_the_wait_for_the_core_gate_is_ten_seconds(self):
        self.assertEqual(gui_server.GATE_TIMEOUT, 10.0)

    def test_core_runs_inside_the_core_gate_and_the_write_gate_is_free_before_the_answer_goes_out(self):
        self.serve(edit=True)
        seen, compile_, send = [], gui_sessions.compile_proposal, gui_server.Handler._json

        def compiling(proposal, store):
            seen.append(('compile', gui_server.WRITE_GATE.locked(), gui_server.CORE_GATE.locked()))
            return compile_(proposal, store)

        def sending(handler, status, value):
            if handler.command == 'POST':
                seen.append(('answer', status, gui_server.WRITE_GATE.locked(), gui_server.CORE_GATE.locked(), self.on_disk() is not None))
            return send(handler, status, value)

        with patch.object(gui_sessions, 'compile_proposal', compiling), patch.object(gui_server.Handler, '_json', sending):
            self.prepare(decide('e_x08'))
            self.prepare(decide('e_x08'), status=409)
            self.prepare(status=400)
        self.assertEqual(seen, [('compile', True, True), ('answer', 200, False, False, True), ('answer', 409, False, False, True),
                                ('answer', 400, False, False, True)])

    def test_of_two_posts_at_the_same_time_one_is_busy_and_nothing_is_half_written(self):
        self.serve(edit=True)
        inside, let_go, compile_ = threading.Event(), threading.Event(), gui_sessions.compile_proposal

        def waiting(proposal, store):
            inside.set()
            self.assertTrue(let_go.wait(60))
            return compile_(proposal, store)

        answers = {}

        def first():
            answers['first'] = self.request(SESSIONS, method='POST', body={'decisions': [decide('e_x08')]})

        with patch.object(gui_sessions, 'compile_proposal', waiting):
            thread = threading.Thread(target=first)
            thread.start()
            try:
                self.assertTrue(inside.wait(60))  # the first POST holds both gates and is inside Core
                for path, body in self.writes('20261110T013000Z-00000001'):
                    self.assertEqual(self.post(path, body, 423)['error']['code'], 'GUI_BUSY', path)
                self.assertIsNone(self.on_disk())
            finally:
                let_go.set()
                thread.join(60)
        status, data = answers['first']
        self.assertEqual((status, json.loads(data)['result']['state']), (200, 'open'))
        self.assertEqual(len(self.on_disk()), 6)
        self.assertEqual((self.sessions()['total'], self.sessions()['ignored']), (1, 0))

    def test_a_refused_or_failed_write_leaves_both_gates_free(self):
        self.serve(edit=True)
        self.prepare(decide('e_nope'), status=409)
        self.prepare(status=400)
        with patch.object(gui_sessions, 'write_output_bytes', side_effect=OSError(28, 'No space left on device')):
            self.prepare(decide('e_x08'), status=500)
        with patch.object(gui_sessions, 'prepare_apply', side_effect=RuntimeError('unexpected')):
            self.assertEqual(self.prepare(decide('e_x08'), status=500)['code'], 'INTERNAL_ERROR')
        self.assertEqual((gui_server.WRITE_GATE.locked(), gui_server.CORE_GATE.locked()), (False, False))
        self.assertEqual(self.prepare(decide('e_x08'))['state'], 'open')


class CoreFailureTests(SessionCase):
    """A failed compile or prepare gives Core's error and no folder."""

    def test_a_target_that_moved_after_the_checks_is_stale_revision_409_with_what_changed(self):
        self.serve(edit=True)
        real, history = gui_sessions.compile_proposal, set(self.store())

        def moved(proposal, store):  # between the item checks and Core's compile, someone applies a change and edits a file
            self.commit([{'opId': 'op_outside', 'action': 'update_edge', 'basis': 'user_explicit', 'reason': 'Reworded',
                          'edgeId': 'e_x08', 'expectedRevision': 1,
                          'changes': [{'op': 'replace', 'path': '/reason', 'value': 'another reason'}]}], 'prop_outside_change')
            path = self.project / 'model/edges/e_x09.json'
            path.write_bytes(encode_json({**json.loads(path.read_text(encoding='utf-8')), 'revision': 3}))
            return real(proposal, store)

        with patch.object(gui_sessions, 'compile_proposal', moved):
            status, data = self.request(SESSIONS, method='POST', body={'decisions': [decide('e_x08'), decide('e_x09'), decide('e_i01')]})
        error = json.loads(data)['error']
        self.assertEqual((status, error['code']), (409, 'STALE_REVISION'))
        outside, = [path[len('changes/'):-len('.json')] for path in set(self.store()) - history if path.startswith('changes/')]
        self.assertEqual([{key: entry[key] for key in ('opId', 'targetId', 'currentRevision')} for entry in error['staleRevisions']],
                         [{'opId': 'op_r001', 'targetId': 'e_x08', 'currentRevision': 2},
                          {'opId': 'op_r002', 'targetId': 'e_x09', 'currentRevision': 3}])
        self.assertEqual(error['staleRevisions'][0]['changedBy']['changeSetId'], outside)  # who moved it, as `inspan compile` says
        self.assertNotIn('changedBy', error['staleRevisions'][1])
        self.assertIsNone(self.on_disk())
        self.assertEqual(gui_server.http_status('STALE_REVISION'), 409)

    def test_a_model_that_does_not_validate_is_cores_compile_error_and_no_folder(self):
        self.edge('e_self', UX, UX)
        self.serve(edit=True)
        self.assertEqual(self.get('/api/review/summary')['result']['prepareBlocked']['reason'], 'invalid_model')
        error = self.prepare(decide('e_x08'), status=400)
        self.assertEqual(error['code'], 'COMPILE_ERROR')
        self.assertIn('project model is invalid', error['message'])
        self.assertIsNone(self.on_disk())

    def test_an_edge_removed_after_the_checks_is_cores_compile_error_and_no_folder(self):
        self.serve(edit=True)
        real = gui_sessions.compile_proposal

        def removed(proposal, store):
            (self.project / 'model/edges/e_x08.json').unlink()
            return real(proposal, store)

        with patch.object(gui_sessions, 'compile_proposal', removed):
            error = self.prepare(decide('e_x08'), status=400)
        self.assertEqual(error['code'], 'COMPILE_ERROR')
        self.assertIsNone(self.on_disk())

    def test_a_failed_prepare_is_cores_error_and_no_folder(self):
        self.serve(edit=True)
        refusal = ApplyError('PRECONDITION_CONFLICT', 'project changed after the plan was compiled')
        with patch.object(gui_sessions, 'prepare_apply', side_effect=refusal):
            error = self.prepare(decide('e_x08'), status=409)
        self.assertEqual((error['code'], error['message']), ('PRECONDITION_CONFLICT', 'project changed after the plan was compiled'))
        self.assertIsNone(self.on_disk())
        self.assertEqual(self.prepare(decide('e_x08'))['state'], 'open')

    def test_a_store_a_terminal_command_holds_is_store_busy_423_and_no_folder(self):
        self.serve(edit=True)
        self.get('/api/review/summary')
        held, let_go = threading.Event(), threading.Event()

        def writer():
            with project_access(self.project, mode='write'):
                held.set()
                let_go.wait(60)

        thread = threading.Thread(target=writer)
        thread.start()
        try:
            self.assertTrue(held.wait(60))
            self.assertEqual(self.prepare(decide('e_x08'), status=423)['code'], 'STORE_BUSY')
        finally:
            let_go.set()
            thread.join(60)
        self.assertIsNone(self.on_disk())
        self.assertEqual(self.prepare(decide('e_x08'))['state'], 'open')

    def test_an_interrupted_transaction_is_recovery_required_409_and_no_folder(self):
        self.serve(edit=True)
        transaction = 'tx_' + 'a' * 32
        manifest = {'transactionId': transaction, 'status': 'prepared', 'changeSetId': 'chg_pending_fixture'}
        manifest['manifestHash'] = manifest_checksum(manifest)
        (self.project / 'transactions' / transaction).mkdir(parents=True)
        (self.project / 'transactions' / transaction / 'manifest.json').write_bytes(encode_json(manifest))
        self.assertEqual(self.prepare(decide('e_x08'), status=409)['code'], 'RECOVERY_REQUIRED')
        self.assertIsNone(self.on_disk())


class ModeTests(SessionCase):
    """The card carries Core's approval requirement as prepared.json has it, in every approval mode."""

    def requirement(self, *decisions):
        card = self.prepare(*decisions)
        self.assertEqual(card['approvalRequirement'], self.document(card['id'], 'prepared.json')['approvalRequirement'])
        self.assertEqual(card['approvalRequirement'], self.card(card['id'])['approvalRequirement'])
        self.assertEqual(card['approvalRequired'], card['approvalRequirement']['required'])
        return card, card['approvalRequirement']

    def reasons(self, requirement):
        return [(item['rule'], item.get('reason')) for item in requirement['requiredBy']]

    def test_balanced_names_the_reasons_of_the_batch(self):
        self.approval_mode(defaultMode='balanced')
        self.serve(edit=True)
        # Only Nodes that are draft, and nothing confirmed: an Edge is changed, no more.
        card, requirement = self.requirement(decide('e_x02', 'reject'), decide('e_j00', 'reopen'))
        self.assertEqual((requirement['required'], requirement['effectiveMode']), (True, 'balanced'))
        self.assertEqual(self.reasons(requirement), [('balanced_review', 'relationship_update')])
        self.assertEqual(requirement['requiredBy'][0]['operationIds'], ['op_r001', 'op_r002'])
        self.assertEqual((card['notes'], card['commands']['approve'] is None), (['precondition_conflict'], False))
        # A confirmation, with impact candidates left to review.
        _, requirement = self.requirement(decide('e_x08'), decide('e_x03', 'reject'))
        self.assertEqual(self.reasons(requirement), [('balanced_review', 'confirmed_relationship'), ('balanced_review', 'impact_review'),
                                                     ('balanced_review', 'relationship_update')])
        self.assertEqual(requirement['requiredBy'][0]['operationIds'], ['op_r001'])
        # An Edge of a Node that is not draft (the fixture's PRD and UX are approved).
        _, requirement = self.requirement(decide('e_j02', 'reject'))
        self.assertEqual(self.reasons(requirement), [('balanced_review', 'non_draft_node'), ('balanced_review', 'relationship_update')])
        self.assertEqual(sorted(requirement['requiredBy'][0]['nodeIds']), sorted([PRD, UX]))

    def test_autonomous_needs_no_approval_and_the_card_names_the_explicit_list(self):
        self.approval_mode(defaultMode='autonomous')
        self.serve(edit=True)
        card, requirement = self.requirement(decide('e_x08'), decide('e_x02', 'reject'))
        self.assertEqual((requirement['required'], requirement['effectiveMode'], requirement['requiredBy']), (False, 'autonomous', []))
        self.assertEqual(card['notes'], ['precondition_conflict', 'no_approval_required'])
        self.assertIsNone(card['commands']['approve'])
        folder = self.work / card['id']
        self.assertEqual(card['commands']['apply'], shlex.join(['inspan', 'apply', str(folder / 'prepared.json'), '--project', str(self.app)]))
        self.assertEqual(card['commands']['run'], card['commands']['apply'], 'nothing to approve: the one line is the plain apply')
        self.assertEqual(card['explicitApproval'], {'configKey': 'approval.requiresExplicitApprovalForOperations',
                                                    'operationTypes': ['edge.confirm', 'edge.update']})
        listed = self.sessions()['items'][0]
        self.assertEqual((listed['approvalRequired'], listed['notes'], listed['commands']), (False, card['notes'], card['commands']))
        self.assertEqual(self.apply(card['id'])['status'], 'applied')  # Core takes it without an approval

    def test_the_operation_types_the_card_names_are_the_ones_that_make_core_ask_again(self):
        operations = gui_sessions.EXPLICIT_APPROVAL['operationTypes']
        for listed, expected in ((operations, [True, True, True]), (['edge.confirm'], [True, False, False]),
                                 (['edge.update'], [True, True, True]), ([], [False, False, False])):
            ReviewCase.setUp(self)
            priority_fixture(self)
            self.approval_mode(defaultMode='autonomous', requiresExplicitApprovalForOperations=listed)
            self.serve(edit=True)
            found = [self.requirement(decision)[1] for decision in (decide('e_x08'), decide('e_x02', 'reject'), decide('e_j00', 'reopen'))]
            self.assertEqual([requirement['required'] for requirement in found], expected, listed)
            for requirement in found:
                self.assertEqual(self.reasons(requirement), [('operation_review', None)] if requirement['required'] else [], listed)

    def test_layer_modes_give_the_strictest_mode_of_the_layers_a_batch_touches(self):
        self.approval_mode(defaultMode='autonomous', layerModes={'L1': 'balanced', 'L0': 'strict'})
        self.serve(edit=True)
        # e_x02: L3 -> L1.
        _, requirement = self.requirement(decide('e_x02', 'reject'))
        self.assertEqual((requirement['effectiveMode'], requirement['layerModes'], requirement['required']),
                         ('balanced', {'L1': 'balanced', 'L3': 'autonomous'}, True))
        # e_z01: L6 -> L0.
        card, requirement = self.requirement(decide('e_z01', 'reject'))
        self.assertEqual((requirement['effectiveMode'], requirement['layerModes']['L0'], requirement['required']), ('strict', 'strict', True))
        self.assertEqual(self.reasons(requirement), [('strict_mode', None)])
        self.assertIsNotNone(card['commands']['approve'])
        # e_j02: L2 -> L3, neither named.
        card, requirement = self.requirement(decide('e_j02', 'reject'))
        self.assertEqual((requirement['effectiveMode'], requirement['required'], card['notes']),
                         ('autonomous', False, ['precondition_conflict', 'no_approval_required']))


class CliEquivalenceTests(SessionCase):
    """What the GUI prepares is what the CLI prepares from the same files."""

    def inspan(self, *arguments):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = cli.main([*map(str, arguments), '--project', str(self.app)])
        self.assertEqual(status, 0, err.getvalue())
        return json.loads(out.getvalue())

    def prepared_batch(self):
        self.serve(edit=True)
        return self.work / self.prepare(decide('e_x08', note='확인함'), decide('e_x02', 'reject', note='the other way round'),
                                        decide('e_j00', 'reopen'), decide('e_r01'))['id']

    def test_inspan_compile_of_the_sessions_proposal_gives_the_change_set_of_plan_json(self):
        folder = self.prepared_batch()
        plan = json.loads((folder / 'plan.json').read_text(encoding='utf-8'))
        compiled = self.inspan('compile', folder / 'proposal.json')
        self.assertEqual(set(compiled), {'changeSet', 'compileInfo'})
        self.assertNotEqual(plan['changeSet'].get('createdAt'), None)
        without_time = lambda change: {key: value for key, value in change.items() if key != 'createdAt'}  # noqa: E731
        self.assertEqual(without_time(compiled['changeSet']), without_time(plan['changeSet']))
        self.assertEqual(compiled['compileInfo'], plan['compileInfo'])
        # With the clock held, the file is byte for byte what `inspan compile --out` writes.
        moment = datetime.fromisoformat(plan['changeSet']['createdAt'].replace('Z', '+00:00'))
        change, info = compile_proposal(json.loads((folder / 'proposal.json').read_text(encoding='utf-8')), self.project, now=moment)
        self.assertEqual(cli.encode_json({'changeSet': change, 'compileInfo': info}), (folder / 'plan.json').read_bytes())

    def test_inspan_prepare_of_the_sessions_plan_writes_the_bytes_of_prepared_json(self):
        folder = self.prepared_batch()
        out = self.app / 'prepared-by-cli.json'
        self.inspan('prepare', folder / 'plan.json', '--out', out)
        self.assertEqual(out.read_bytes(), (folder / 'prepared.json').read_bytes())
        # And `inspan compile --out` then `inspan prepare --out` on the Proposal alone end in the same request.
        plan = self.app / 'plan-by-cli.json'
        self.inspan('compile', folder / 'proposal.json', '--out', plan)
        again = self.app / 'prepared-again.json'
        self.inspan('prepare', plan, '--out', again)
        ours, theirs = json.loads((folder / 'prepared.json').read_text(encoding='utf-8')), json.loads(again.read_text(encoding='utf-8'))
        for document in (ours, theirs):
            document['changeSet'].pop('createdAt')
        differing = {key for key in ours if ours[key] != theirs[key]}
        self.assertLessEqual(differing, {'requestHash'})  # the hash that is made of createdAt too
        self.assertEqual((ours['approvalRequirement'], ours['impacts']), (theirs['approvalRequirement'], theirs['impacts']))


class CompletionTests(SessionCase):
    def test_a_prepared_batch_approved_and_applied_through_core_is_applied_and_the_queue_is_shorter(self):
        self.serve(edit=True)
        before = self.get('/api/review/summary')['result']
        left = lambda summary: {lane['id']: lane['remaining'] for lane in summary['lanes']}  # noqa: E731
        decisions = [decide('e_x08', note='checked against the spec'), decide('e_i01'), decide('e_x02', 'reject', note='wrong direction'),
                     decide('e_c01', 'reject')]
        session = self.prepare(*decisions)['id']
        prepared = self.get('/api/review/summary')['result']
        self.assertEqual((prepared['total'], prepared['views']['batched']), (before['total'] - 4, 4))  # the queue shrinks at prepare
        approval = approval_of(self.document(session, 'prepared.json'))
        self.assertEqual(apply_changeset(self.project, self.document(session, 'prepared.json'), approval)['status'], 'applied')
        self.changed()
        self.assertEqual(self.card(session)['state'], 'applied')
        after = self.get('/api/review/summary')['result']
        self.assertEqual(after['total'], before['total'] - 4)
        self.assertEqual(after['views'], {'queue': before['views']['queue'] - 4, 'deferred': 0, 'batched': 0,
                                          'rejected': before['views']['rejected'] + 2})
        self.assertEqual(sum(left(before).values()) - sum(left(after).values()), 4)
        self.assertEqual({lane: left(before)[lane] - count for lane, count in left(after).items() if left(before)[lane] != count},
                         {'L3-L1-depends_on': 2, 'L2-L1-implements': 1, 'L3-L1-constrained_by': 1})
        query = ModelQuery(self.project)
        self.assertEqual({edge: (query.edges[edge]['status'], query.edges[edge]['revision']) for edge in ('e_x08', 'e_i01', 'e_x02', 'e_c01')},
                         {'e_x08': ('confirmed', 2), 'e_i01': ('confirmed', 2), 'e_x02': ('rejected', 2), 'e_c01': ('rejected', 2)})
        self.assertEqual(self.get('/api/find?kind=suggested_edges&view=batched')['result']['total'], 0)
        # The ChangeSet in the model's history is the session's, with the notes where a later reader finds them.
        change = json.loads((self.project / f'changes/{self.card(session)["changeSetId"]}.json').read_text(encoding='utf-8'))
        self.assertEqual([op['sourceRefs'] for op in change['operations']],
                         [[f'gui:review/{session}', 'gui:note:checked against the spec'], [f'gui:review/{session}'],
                          [f'gui:review/{session}', 'gui:note:wrong direction'], [f'gui:review/{session}']])
        self.assertEqual(change['approval']['approvedBy'], 'test-human')


class SafetyTests(SessionCase):
    FORBIDDEN = {'apply_changeset', 'apply_erasure', 'approve_request', 'recover_transaction', 'recover_erasure'}

    def test_no_gui_module_names_a_function_that_applies_approves_or_recovers(self):
        modules = sorted(SOURCE.glob('gui/*.py'))
        self.assertIn('sessions.py', [path.name for path in modules])
        self.assertLessEqual({'source.py', 'history.py'}, {path.name for path in modules}, 'the modules of stage P4 are walked too')
        self.assertGreaterEqual(len(modules), 10)
        for path in modules:
            names = set()
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'), filename=str(path))):
                if isinstance(node, ast.Name):
                    names.add(node.id)
                elif isinstance(node, ast.Attribute):
                    names.add(node.attr)
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    names.update(part for alias in node.names for name in (alias.name, alias.asname or '') for part in name.split('.'))
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(node.name)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in self.FORBIDDEN:
                    names.add(node.value)  # getattr(module, 'apply_changeset') is a name too
            # gui_approve applies the request a person decides in the pending card's panel (docs/gui.md), and nothing else.
            allowed = {'apply_changeset'} if path.name == 'approve.py' else set()
            self.assertEqual(names & self.FORBIDDEN, allowed, path.name)
        # The walk sees what it is meant to see.
        sample = ast.parse('from .apply_engine import prepare_apply as p, apply_changeset as q\nx = engine.approve_request')
        found = {part for node in ast.walk(sample) if isinstance(node, ast.ImportFrom) for alias in node.names
                 for part in alias.name.split('.')} | {node.attr for node in ast.walk(sample) if isinstance(node, ast.Attribute)}
        self.assertEqual(found & self.FORBIDDEN, {'apply_changeset', 'approve_request'})

    def test_the_file_name_of_an_approval_is_only_in_the_lines_to_copy(self):
        """approval.json is the person's file. No GUI module spells its name where it could be opened: the pending card
        reaches it only through gui_pending.approval_path, which is the terminal's rule (cli_apply.decision_path), and
        the panel reads a decision there and writes one there (gui_approve)."""
        found = []
        for path in sorted(SOURCE.glob('gui/*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
            docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                          if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body
                          and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}

            def visit(node, unit):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    unit = node.name
                if (isinstance(node, ast.Constant) and isinstance(node.value, str) and 'approval.json' in node.value.lower()
                        and id(node) not in docstrings):
                    found.append((path.name, unit))
                for child in ast.iter_child_nodes(node):
                    visit(child, unit)
            visit(tree, None)
        # Where the name is put into the lines a person copies: a batch's two lines. A pending request's approval file
        # is named by cli_apply.decision_path (through gui_pending.approval_path), the same place `apply` and `change` use.
        self.assertEqual(found, [('sessions.py', 'commands')])
        self.assertIn('decision_path', gui_pending.approval_path.__code__.co_names)

    def everything(self):
        """Every file of the application folder outside the work folder, the derived cache and the lock, with its bytes."""
        skipped = lambda path: (path.parts[:2] == ('.inspan', 'cache') or path.parts[:2] == ('design', 'gui')  # noqa: E731
                                or path.parts[0] == '.inspan.lock')
        return {path.relative_to(self.app).as_posix(): path.read_bytes() for path in sorted(self.app.rglob('*'))
                if path.is_file() and not skipped(path.relative_to(self.app))}

    def test_the_write_routes_write_under_the_work_folder_and_no_model_record(self):
        self.serve(edit=True)
        self.get('/api/review/summary')
        store, around = self.store(), self.everything()
        self.assertGreater(len(store), 40)
        first = self.prepare(decide('e_x08', note='checked'), decide('e_x02', 'reject'), decide('e_j00', 'reopen'))['id']
        self.prepare(decide('e_x08'), decide('e_nope'), status=409)
        self.prepare(status=400)
        second = self.prepare(decide('e_x08'), supersedes=first)['id']
        self.abandon(second)
        self.post(DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer', 'note': 'later'}]})
        self.post(DEFERS, {'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'undefer'}]})
        self.post(DEFERS, {'items': [{'edgeId': 'e_001', 'revision': 1, 'action': 'defer'}]}, 409)
        for view in ('queue', 'deferred', 'batched', 'rejected'):
            self.get(f'/api/find?kind=suggested_edges&view={view}')
        self.get(SESSIONS)
        self.card(first)
        self.assertEqual(self.store(), store)
        self.assertEqual(self.everything(), around)
        self.assertEqual(len(self.on_disk()), 2 + 5 + 5 + 1 + 1 + 2)
        self.assertFalse(any(path.name == 'approval.json' for path in self.app.rglob('*')))


def sessions_fixture(case):
    """A work folder that holds a session of every state, for the samples of the contract (returns the IDs by state)."""
    found = {}
    found['open'] = case.prepare(decide('e_x08', note='checked'), decide('e_x02', 'reject'), decide('e_j00', 'reopen'))['id']
    found['superseded'] = case.prepare(decide('e_x09'))['id']
    found['needs_re_prepare'] = case.prepare(decide('e_x09'), decide('e_c01', 'reject'), supersedes=found['superseded'])['id']
    found['abandoned'] = case.prepare(decide('e_i01'))['id']
    found['applied'] = case.prepare(decide('e_x00'), decide('e_x03', 'reject'))['id']
    case.abandon(found['abandoned'])
    case.apply(found['applied'])
    (case.project / 'model/edges/e_x00_holds_x03.json').unlink()  # an Edge of the applied batch is gone since
    case.bump('e_c01')
    (case.work / '20261109T000000Z-0000aaaa').mkdir()  # a folder without session.json
    return found


class ContractTests(SessionCase):
    """The session and defer routes held to review-contract.json, as tests/test_gui_review.py holds the three reads.

    Every answer and every error body with more than a code and a message has the fields and JSON types of
    its samples and no field more; the request samples are bodies the server takes; the values are the
    server's constants. Between them the two classes hold every route of the file.
    """
    maxDiff = None
    ROUTES = ('sessions', 'session', 'prepare', 'abandon', 'defers')

    def setUp(self):
        super().setUp()
        self.contract = json.loads(CONTRACT.read_text(encoding='utf-8'))
        self.routes = self.contract['routes']

    def test_every_route_of_the_file_is_held_by_a_test(self):
        from test_gui_review import ContractTests as ReadContractTests
        self.assertEqual(sorted(self.routes), sorted(ReadContractTests.ROUTES + self.ROUTES))
        table = {(route.get('method', 'GET'), route['path']) for route in self.routes.values()}
        self.serve(edit=True)
        served = {(method, re.sub(r'\(\?P<id>[^)]*\)', '{id}', pattern.pattern)) for method, pattern, _ in self.server.app.table}
        self.assertLessEqual(table, served)
        self.assertEqual({path for method, path in served if path.startswith('/api/review/')} | {'/api/find'},
                         {path for _, path in table})
        writes = {name for name, route in self.routes.items() if route.get('method') == 'POST'}
        self.assertEqual(writes, {'prepare', 'abandon', 'defers'})
        self.assertEqual({name for name in writes if self.routes[name].get('edit')}, writes)

    def test_the_values_are_the_servers(self):
        values = self.contract['values']
        self.assertEqual({name: values[name] for name in ('sessionStates', 'holdingStates', 'decisions', 'deferActions', 'sessionNotes',
                                                           'noteChars', 'deferMax', 'deferFilesMax', 'sessionPage', 'approverPlaceholder',
                                                           'batchMax')},
                         {'sessionStates': list(gui_sessions.SESSION_STATES), 'holdingStates': list(gui_sessions.HOLDING_STATES),
                          'decisions': list(gui_sessions.BATCH_DECISIONS), 'deferActions': list(gui_sessions.DEFER_ACTIONS),
                          'sessionNotes': ['precondition_conflict', 'no_approval_required'], 'noteChars': gui_sessions.NOTE_CHARS,
                          'deferMax': gui_sessions.DEFER_MAX, 'deferFilesMax': gui_sessions.DEFER_FILES_MAX,
                          'sessionPage': gui_sessions.SESSION_PAGE,
                          'approverPlaceholder': gui_sessions.APPROVER_PLACEHOLDER, 'batchMax': gui_sessions.REVIEW_BATCH_MAX})
        self.assertEqual(gui_review.REVIEW_BATCH_MAX, gui_sessions.REVIEW_BATCH_MAX)
        self.assertEqual(self.routes['sessions']['arguments'], {'accepted': ['limit', 'offset'], 'refused': []})

    def test_the_request_samples_are_bodies_the_server_takes(self):
        for body in self.routes['prepare']['request']['samples'].values():
            decisions, supersedes = gui_sessions.parse_batch(body)
            self.assertEqual(([item['edgeId'] for item in decisions], supersedes),
                             ([item['edgeId'] for item in body['decisions']], body.get('supersedes')))
        for body in self.routes['defers']['request']['samples'].values():
            self.assertEqual([item['edgeId'] for item in gui_sessions.parse_defers(body)], [item['edgeId'] for item in body['items']])
        self.assertEqual(self.routes['abandon']['request']['samples'], {'no field': {}})
        self.assertEqual((self.routes['prepare']['answer'], self.routes['abandon']['answer']), ('session', 'session'))

    def collect(self):
        answers = {'sessions': [], 'session': [], 'defers': []}
        # 1. A server started with --read-only and without a work folder.
        self.start('--read-only')
        answers['sessions'].append(self.get(SESSIONS))
        # 2. A session of every state; the answers of the two POST routes are cards too.
        self.serve(edit=True)
        posted = []
        real = self.post

        def recording(path, body, status=200, **options):
            answer = real(path, body, status, **options)
            if status == 200 and path != DEFERS:
                posted.append(answer)
            return answer

        self.post = recording
        found = sessions_fixture(self)
        self.post = real
        self.assertEqual(self.states(), {session: state for state, session in found.items()})
        answers['sessions'].append(self.get(SESSIONS))
        answers['session'] += posted + [self.get(f'{SESSIONS}/{session}') for session in found.values()]
        answers['defers'].append(self.post(DEFERS, {'items': [{'edgeId': 'e_z01', 'revision': 1, 'action': 'defer', 'note': 'ask'},
                                                              {'edgeId': 'e_r01', 'revision': 1, 'action': 'undefer'}]}))
        # 3. A project whose mode asks for no approval.
        ReviewCase.setUp(self)
        priority_fixture(self)
        self.approval_mode(defaultMode='autonomous')
        self.serve(edit=True)
        answers['session'].append(self.post(SESSIONS, {'decisions': [decide('e_x02', 'reject')]}))
        answers['sessions'].append(self.get(SESSIONS))
        return answers

    def test_the_real_routes_answer_in_the_shape_of_the_samples(self):
        answers = self.collect()
        for name in ('sessions', 'session', 'defers'):
            route = self.routes[name]
            opaque = set(route.get('opaque', ()))
            self.assertEqual(shape(answers[name], opaque), shape(route['samples'].values(), opaque),
                             f'{route["path"]}: the answers of the real route (first) and the samples of {CONTRACT.name} (second) differ')
        values = self.contract['values']
        cards = [answer['result'] for answer in answers['session']]
        self.assertEqual({card['state'] for card in cards}, set(values['sessionStates']))
        self.assertEqual({note for card in cards for note in card['notes']}, set(values['sessionNotes']))
        self.assertEqual({row['decision'] for card in cards for row in card['decisions']}, set(values['decisions']))
        self.assertEqual({card['commands']['approverPlaceholder'] for card in cards}, {values['approverPlaceholder']})

    def errors(self):
        """{name of the sample: (status, body)} from the real routes."""
        found = {}
        self.edge('e_moved', 'n_src_c', 'n_hub_b', revision=2)
        self.serve(edit=True)
        held = self.prepare(decide('e_x08'))['id']
        waits = self.prepare(decide('e_x09'))['id']
        found['decisions that cannot be prepared'] = self.request(SESSIONS, method='POST', body={'decisions': [
            decide('e_nope'), decide('e_x03'), decide('e_x03'), decide('e_moved'), decide('e_001'), decide('e_x08'), decide('e_b01'),
            decide('e_w01'), decide('e_i01')]})  # e_b01 closes a cycle with a confirmed Edge, e_w01 with the e_x09 another batch waits with
        self.abandon(waits)
        found['defers that cannot be saved'] = self.request(DEFERS, method='POST', body={'items': [
            {'edgeId': 'e_001', 'revision': 1, 'action': 'defer'}, {'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]})
        self.apply(held)
        self.changed()
        found['a session that is closed'] = self.request(f'{SESSIONS}/{held}/abandon', method='POST', body={})
        with patch.object(gui_sessions, 'write_output_bytes', side_effect=[None, None, OSError(28, 'No space left on device')]):
            found['a write that failed half way'] = self.request(SESSIONS, method='POST', body={'decisions': [decide('e_i01')]})
        (self.work / 'defers').write_text('a file where the folder belongs', encoding='utf-8')
        found['a work folder that cannot be written'] = self.request(DEFERS, method='POST', body={'items': [
            {'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]})
        (self.work / 'defers').unlink()
        found['a note that is refused'] = self.request(SESSIONS, method='POST', body={'decisions': [
            decide('e_i01'), decide('e_x03', note='x' * 491)]})
        found['a request that is not valid in another way'] = self.request(SESSIONS, method='POST', body={'decisions': []})
        with patch.object(gui_sessions, 'DEFER_FILES_MAX', 0):
            found['defers that cannot be saved because the folder holds too many records'] = self.request(DEFERS, method='POST', body={
                'items': [{'edgeId': 'e_x03', 'revision': 1, 'action': 'defer'}]})
        compile_, describe = gui_sessions.compile_proposal, gui_sessions.describe_stale

        def moved(proposal, store):
            self.commit([{'opId': 'op_outside', 'action': 'update_edge', 'basis': 'user_explicit', 'reason': 'Reworded',
                          'edgeId': 'e_x09', 'expectedRevision': 1,
                          'changes': [{'op': 'replace', 'path': '/reason', 'value': 'another reason'}]}], 'prop_outside_change')
            for edge in ('e_i01', 'e_c01'):
                path = self.project / f'model/edges/{edge}.json'
                path.write_bytes(encode_json({**json.loads(path.read_text(encoding='utf-8')), 'revision': 3}))
            return compile_(proposal, store)

        def gone(store, stale):  # one of the targets is removed before Core can say what it is now
            (self.project / 'model/edges/e_c01.json').unlink()
            return describe(store, stale)

        with patch.object(gui_sessions, 'compile_proposal', moved), patch.object(gui_sessions, 'describe_stale', gone):
            found['a target changed between the checks and the compile'] = self.request(SESSIONS, method='POST', body={
                'decisions': [decide('e_x09'), decide('e_i01'), decide('e_c01')]})
        ReviewCase.setUp(self)
        self.edge('e_loop', DOM, FEAT, status='confirmed')
        self.edge('e_other', UX, PRD)
        self.serve(edit=True)
        found['confirmed Edges of the model hold a cycle'] = self.request(SESSIONS, method='POST', body={'decisions': [decide('e_other')]})
        return {name: (status, json.loads(data)) for name, (status, data) in found.items()}

    def test_the_error_bodies_that_carry_more_are_the_samples(self):
        found, samples = self.errors(), self.contract['errors']
        self.assertEqual(sorted(found), sorted(samples))
        for name, sample in samples.items():
            status, body = found[name]
            self.assertEqual(status, sample['status'], name)
            self.assertEqual(body['error']['code'], sample['body']['error']['code'], name)
            self.assertEqual(shape([body]), shape([sample['body']]), name)
        reasons = {item['reason'] for name in ('decisions that cannot be prepared', 'defers that cannot be saved')
                   for item in found[name][1]['error']['blocked']}
        self.assertEqual(reasons, set(self.contract['values']['blockedReasons']))
        waits = [item['cycle']['waiting'] for item in found['decisions that cannot be prepared'][1]['error']['blocked'] if 'cycle' in item]
        self.assertEqual([[wait['edgeId'] for wait in item] for item in waits], [[], ['e_x09']])
        # Every other error of these routes is the plain envelope of the file.
        self.serve(edit=True)
        plain = [self.post(SESSIONS, {}, 400), self.post(DEFERS, {'items': []}, 400), self.get(f'{SESSIONS}/20261110T000000Z-00000000', 404),
                 self.post(f'{SESSIONS}/20261110T000000Z-00000000/abandon', {}, 404), self.get(DEFERS, 405),
                 self.get(SESSIONS, 403, token=False)]
        self.assertEqual(shape(plain), shape([self.contract['error']]))


if __name__ == '__main__':
    unittest.main()
