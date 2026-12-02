"""Local GUI server: loopback-only surface, token/Origin checks, headers, and the CLI's error codes."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import socket
import struct
import threading
import unittest
from unittest.mock import patch

from http_support import CoalescedHTTPConnection
from test_gui_api import GuiCase, TITLE_NODE
from inspan.cli import main as cli
from inspan.gui import server as gui_server
from inspan.core.bulk_input import BulkInputError
from inspan.core.query import ModelQuery
from inspan.core.query import NotFoundError
from inspan.gui.server import CSP, HTTP_STATUS, STATIC, error_for, http_status, make_server
from inspan.core.model_store import RecoveryRequiredError, StoreBusyError

# The write surface is an allow list. A route that is not GET and is not named here fails these tests,
# and so does a review write or a pending decision that is in the table of a server started with --read-only.
EXPORT_ROUTE = ('POST', '/api/export')
EDIT_ROUTES = [('POST', '/api/deferred/accept'), ('POST', '/api/deferred/rollback'),  # the deferred-review section
               ('POST', '/api/pending/apply'), ('POST', '/api/pending/reject'), ('POST', '/api/review/defers'),
               ('POST', '/api/review/sessions'), ('POST', '/api/review/sessions/(?P<id>[A-Za-z0-9_-]{3,80})/abandon')]


def write_routes(server):
    return sorted((method, pattern.pattern) for method, pattern, _ in server.app.table if method != 'GET')


class ServerCase(GuiCase):
    def setUp(self):
        super().setUp()
        self.server = make_server(self.project, 0)
        self.port = self.server.server_address[1]
        # Keep fixture teardown from waiting for the production server's 0.5s poll.
        thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.token = self.server.app.token

    def request(self, path, method='GET', headers=None, body=None, host=None, token=True):
        connection = CoalescedHTTPConnection('127.0.0.1', self.port, timeout=30)
        self.addCleanup(connection.close)
        sent = {'Host': host or f'127.0.0.1:{self.port}'}
        if token:
            sent['X-Inspan-Token'] = self.token
        if body is not None:
            sent['Content-Type'] = 'application/json'
            body = json.dumps(body).encode('utf-8')
        sent.update(headers or {})
        connection.request(method, path, body=body, headers=sent)
        response = connection.getresponse()
        data = response.read()
        return response, data

    def json(self, path, status=200, **kwargs):
        response, data = self.request(path, **kwargs)
        self.assertEqual(response.status, status, data[:400])
        return json.loads(data)


class StartupBurstTests(GuiCase):
    def test_requests_queued_before_the_accept_loop_all_receive_a_response(self):
        server = make_server(self.project, 0)
        clients, thread = [], None
        try:
            # Delay accepting until the entire page-load burst has reached the
            # listener: this exercises the socket queue, independently of locks
            # and of how fast the test machine schedules handler threads.
            for _ in range(12):
                client = http.client.HTTPConnection(*server.server_address, timeout=5)
                clients.append(client)
                client.request('GET', '/', headers={'Host': f'127.0.0.1:{server.server_address[1]}'})
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            for client in clients:
                response = client.getresponse()
                body = response.read()
                self.assertEqual(response.status, 200)
                self.assertIn(server.app.token.encode(), body)
        finally:
            for client in clients:
                client.close()
            if thread is not None:
                server.shutdown()
                thread.join(timeout=5)
            server.server_close()


class SurfaceTests(ServerCase):
    def test_index_carries_the_token_and_security_headers(self):
        response, data = self.request('/', token=False)
        self.assertEqual(response.status, 200)
        page = data.decode('utf-8')
        self.assertIn(f'name="inspan-token" content="{self.token}"', page)
        self.assertNotIn('{{INSPAN_TOKEN}}', page)
        self.assertIn('name="inspan-landing" content="focus"', page)  # no --ledger: the Connections tab first
        self.assertNotIn('{{INSPAN_LANDING}}', page)
        self.assertEqual(response.getheader('Content-Security-Policy'), CSP)
        self.assertEqual(response.getheader('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(response.getheader('Referrer-Policy'), 'no-referrer')
        self.assertEqual(response.getheader('Cache-Control'), 'no-store')
        for path in re.findall(r'(?:src|href)="(/[^"]+)"', page):
            self.assertEqual(self.request(path, token=False)[0].status, 200, path)

    def test_every_shipped_module_is_served(self):
        static = Path(__file__).resolve().parents[1] / 'src/inspan/gui/static'
        for path in static.glob('*.*'):
            self.assertIn(path.name, STATIC, f'{path.name} is not in the server allow list')

    def test_static_files_come_from_the_allow_list_only(self):
        self.assertEqual(self.request('/harness.mjs', token=False)[0].status, 200)
        for path in ('/gui_server.py', '/../palette.json', '/vendor/', '/vendor/cytoscape.esm.min.mjs', '/graph.mjs',
                     '/tests/api.test.mjs', '/%2e%2e/palette.json'):
            self.assertEqual(self.request(path, token=False)[0].status, 404, path)

    def test_the_file_route_of_the_page_asks_only_for_ids_the_server_reads(self):
        # #focus/file/<id> asks /api/focus/file/<id> (focus.mjs readFile). The page holds every id of an address
        # to its ID rule (focus.mjs NODE_ID, parseFocusRoute) before anything is asked, and that rule is the
        # pattern of the server's routes (gui_server.ID): an id the page asks for is answered in words (404
        # NOT_FOUND for a file the model does not have, which the screen says), never refused by the router;
        # an id beyond the rule is never asked.
        from inspan.gui import server as gui_server
        static = Path(__file__).resolve().parents[1] / 'src/inspan/gui/static'
        source = (static / 'focus.mjs').read_text(encoding='utf-8')
        rule = re.search(r'^const NODE_ID = /\^(.+?)\$/;', source, re.M).group(1)
        self.assertEqual(rule, gui_server.ID)
        self.assertIn("NODE_ID.test(given[1] || '')", source)
        for artifact_id in ('a_x', 'a_xy', 'a_' + '0' * 32, 'a_' + '0' * 78):
            self.assertIsNotNone(re.fullmatch(rule, artifact_id), artifact_id)
            error = self.json(f'/api/focus/file/{artifact_id}', 404)['error']
            self.assertEqual((error['code'], error['message']), ('NOT_FOUND', f'unknown artifact {artifact_id}'))
        for artifact_id in ('a_' + '0' * 79, 'a_x.y', 'a x'):
            self.assertIsNone(re.fullmatch(rule, artifact_id), artifact_id)
        # The Artifact reader's own rule (artifact_observation._identifier) is no longer the page's business:
        # no module of the page asks /api/artifacts (first-load.test.mjs).
        self.assertNotIn('/api/artifacts', '\n'.join(path.read_text(encoding='utf-8') for path in static.glob('*.mjs')))

    def test_host_origin_and_token_are_checked(self):
        self.assertEqual(self.json('/api/project', 403, host=f'evil.example:{self.port}')['error']['code'], 'FORBIDDEN_ORIGIN')
        self.assertEqual(self.request('/', token=False, host='attacker.test')[0].status, 403)
        self.json('/api/project', 403, token=False)
        self.json('/api/project', 403, headers={'X-Inspan-Token': 'wrong'})
        self.json('/api/project', 403, headers={'Origin': 'http://evil.example'})
        self.json('/api/project', 403, headers={'Sec-Fetch-Site': 'cross-site'})
        self.json('/api/project', 200, headers={'Origin': f'http://127.0.0.1:{self.port}', 'Sec-Fetch-Site': 'same-origin'})
        self.json('/api/project', 200, host=f'localhost:{self.port}')

    def test_methods_and_bodies(self):
        self.assertEqual(self.json('/api/project', 405, method='PUT')['error']['code'], 'METHOD_NOT_ALLOWED')
        self.assertEqual(self.json('/api/project', 405, method='POST', body={})['error']['code'], 'METHOD_NOT_ALLOWED')
        self.assertEqual(self.json('/api/export', 405)['error']['code'], 'METHOD_NOT_ALLOWED')
        response, data = self.request('/api/export', method='POST', headers={'Content-Type': 'text/plain'}, body='x')
        self.assertEqual(response.status, 400)
        # The declared length is refused before the body is read.
        declared = {'Content-Length': str(4 * 1024 * 1024 + 1)}
        self.assertEqual(self.json('/api/export', 413, method='POST', body={}, headers=declared)['error']['code'],
                         'PAYLOAD_TOO_LARGE')

    def started(self, *options):
        """The server `inspan gui --project <this project> --no-browser <options>` makes, and what it says at the start.

        The command's own parse and serve() run; only serve_forever returns at once, so the server is made,
        announced on stderr and closed. Its route table is what that command line serves.
        """
        made, said, real = [], io.StringIO(), gui_server.make_server

        def keep(*args, **kwargs):
            made.append(real(*args, **kwargs))
            return made[-1]

        with patch.object(gui_server, 'make_server', keep), patch.object(gui_server.Server, 'serve_forever', lambda server: None), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(said):
            self.assertEqual(cli.main(['gui', '--project', str(self.project), '--no-browser', *options]), 0)
        self.assertEqual(len(made), 1, options)
        return made[0], said.getvalue()

    def test_the_write_routes_are_the_allow_list(self):
        """`inspan gui` has the export, the three review writes, the pending card's two decisions (approve and
        apply, reject) and the two of its deferred-review section (accept, prepare a rollback) and nothing else; `--read-only` has the export alone.

        A server made in code (make_server) has no write but the export unless it asks for them. Recovery, a
        repair and an erasure have no route in any mode: they stay in the terminal (gui_approve refuses the last two).
        """
        servers = {options: self.started(*options) for options in ((), ('--read-only',))}
        for options, (server, said) in servers.items():
            with self.subTest(options=options):
                edit = options != ('--read-only',)
                self.assertEqual(write_routes(server), sorted([EXPORT_ROUTE, *EDIT_ROUTES]) if edit else [EXPORT_ROUTE])
                self.assertIs(server.app.ctx.edit, edit)
                review = next(line for line in said.splitlines() if line.startswith('review: '))
                self.assertIn('batches can be prepared' if edit else '--read-only: nothing is prepared, approved or applied', review)
                self.assertIn('erasures and repairs stay in your terminal' if edit else 'start without --read-only', review)
        self.assertEqual(write_routes(self.server), [EXPORT_ROUTE])
        self.assertIs(self.json('/api/project')['gui']['edit'], False)
        for server in (self.server, *(server for server, _ in servers.values())):
            for method, pattern, _ in server.app.table:
                self.assertIn(method, ('GET', 'POST'), pattern.pattern)
                self.assertNotRegex(pattern.pattern, r'approv|recover|repair|erase', method)
                if 'apply' in pattern.pattern:
                    self.assertEqual((method, pattern.pattern), ('POST', '/api/pending/apply'))


class ApiTests(ServerCase):
    def test_reads_return_result_and_gui_parts(self):
        project = self.json('/api/project')
        self.assertEqual(set(project), {'result', 'gui'})
        self.assertEqual(project['result']['counts']['artifacts'], 2)
        detail = self.json(f'/api/nodes/{TITLE_NODE}')
        self.assertEqual(detail['result']['node']['id'], TITLE_NODE)
        self.assertEqual(len(self.json(f'/api/nodes/{TITLE_NODE}/impact?changedPath=/content')['result']),
                         len(detail['result']['impact']))
        self.assertEqual(self.json('/api/nodes/n_feat_012/code-targets')['result']['codeTargets']['status'], 'linked')
        self.assertIn('items', self.json('/api/history?limit=2')['result'])
        self.assertEqual(self.json('/api/overview')['result']['counts']['artifacts'], 2)
        # The unified search is the GUI's own (files and sections too, all-term rows first): no `inspan search` twin.
        search = self.json('/api/search?q=feature.py')
        self.assertNotIn('cli', search['gui'])
        self.assertEqual([(g['kind'], g['available'], g['total']) for g in search['result']['groups']],
                         [('node', True, 0), ('file', True, 2), ('section', False, 0), ('change', True, 0), ('edge', True, 0)])
        paged = self.json('/api/search?q=%EC%82%AC%EA%B1%B4&kind=node&layer=L2&limit=1&offset=0')['result']
        self.assertEqual([(g['kind'], [row['id'] for row in g['rows']]) for g in paged['groups']], [('node', [TITLE_NODE])])
        self.assertEqual(len(self.json('/api/nodes/n_feat_012/related?code=1')['gui']['layout']['code']['files']), 2)
        self.assertEqual(self.json('/api/nodes/n_feat_012/related?code=yes', 400)['error']['code'], 'INVALID_INPUT')
        steps = self.json('/api/steps')['result']
        self.assertEqual([(f['key'], f['source']) for f in steps['flows']], [('DOM-002', 'transitions')])

    def test_error_codes_map_to_http_status(self):
        self.assertEqual(self.json('/api/nodes/n_missing_node', 404)['error']['code'], 'NOT_FOUND')
        self.assertEqual(self.json('/api/nothing', 404)['error']['code'], 'NOT_FOUND')
        self.assertEqual(self.json('/api/search?q=x&limit=500', 400)['error']['code'], 'INVALID_INPUT')
        for query in ('q=x&kind=edges', 'q=x&layer=L7', 'q=x&offset=-1', 'q=', 'kind=node'):
            self.assertEqual(self.json(f'/api/search?{query}', 400)['error']['code'], 'INVALID_INPUT', query)
        self.assertEqual(self.json('/api/history/chg_missing_fixture', 400)['error']['code'], 'UNKNOWN_CHANGESET')
        release = self.hold_write()
        self.server.app.ctx.cache.query = None  # force a re-read under the held writer
        self.assertEqual(self.json('/api/edges', 423)['error']['code'], 'STORE_BUSY')
        busy = self.json('/api/status')['result']
        self.assertEqual(busy['state'], 'busy')
        self.assertNotIn('source', busy, 'another Core operation holds the lock: not the GUI itself')
        release()
        self.pending_journal()
        self.server.app.ctx.cache.query = None
        self.assertEqual(self.json('/api/edges', 409)['error']['code'], 'RECOVERY_REQUIRED')
        self.assertEqual(self.json('/api/status')['result']['state'], 'recovery_required')

    def test_documents_use_their_own_policy_without_token(self):
        response, data = self.request('/reports/design-status/render.html?topImpact=3', token=False)
        self.assertEqual(response.status, 200)
        policy = response.getheader('Content-Security-Policy')
        self.assertIn("style-src 'unsafe-inline'", policy)
        self.assertIn('sandbox', policy)
        self.assertIn("frame-ancestors 'self'", policy)
        self.assertIn('Design status report', data.decode('utf-8'))
        response, data = self.request('/reports/design-status/render.html?lang=ko', token=False)
        self.assertIn('설계 점검 보고서', data.decode('utf-8'))
        response, data = self.request('/views/v_case_overview/render.html', token=False)
        self.assertEqual(response.status, 200)
        self.assertNotIn('<script', data.decode('utf-8').lower())
        self.assertEqual(self.request('/views/v_missing_view/render.html', token=False)[0].status, 404)
        response, data = self.request('/views/v_case_overview/render.html?lang=ko', token=False)
        self.assertIn('<html lang="ko">', data.decode('utf-8'))
        self.assertIn('Inspan · View 문서', data.decode('utf-8'))
        self.assertEqual(self.request('/views/v_case_overview/render.html?lang=fr', token=False)[0].status, 400)

    def test_a_document_asked_by_another_site_is_refused_before_it_is_rendered(self):
        rendered = []
        original = self.server.app.rendered
        self.server.app.rendered = lambda *args, **kwargs: rendered.append(args) or original(*args, **kwargs)
        self.addCleanup(setattr, self.server.app, 'rendered', original)
        for site in ('cross-site', 'same-site'):
            for path in ('/reports/design-status/render.html', '/views/v_case_overview/render.html'):
                response, data = self.request(path, token=False, headers={'Sec-Fetch-Site': site})
                self.assertEqual(response.status, 403, (site, path))
                self.assertEqual(json.loads(data)['error']['code'], 'FORBIDDEN_ORIGIN')
        self.assertEqual(rendered, [], 'nothing was rendered for another site')
        # The page's frame (same-origin) and the address bar (none) still open it.
        for site in ('same-origin', 'none'):
            self.assertEqual(self.request('/views/v_case_overview/render.html', token=False, headers={'Sec-Fetch-Site': site})[0].status, 200, site)


class WriteAndGateTests(ServerCase):
    def test_export_over_http_then_listed_as_current(self):
        saved = self.json('/api/export', method='POST',
                          body={'kind': 'report', 'report': 'design-status', 'format': 'markdown', 'path': 'status.md'})
        self.assertTrue((self.server.app.ctx.export_dir / 'status.md').is_file())
        self.assertEqual(saved['result']['entry']['path'], 'design/docs/status.md')
        listed = self.json('/api/exports')['result']['items']
        self.assertEqual([(i['path'], i['current']) for i in listed], [('design/docs/status.md', True)])
        again = self.json('/api/export', 409, method='POST',
                          body={'kind': 'report', 'report': 'design-status', 'format': 'markdown', 'path': 'status.md'})
        self.assertEqual(again['error']['code'], 'OUTPUT_EXISTS')
        missing = self.json('/api/export', 400, method='POST',
                            body={'kind': 'report', 'format': 'markdown', 'path': 'missing/status.md'})
        self.assertEqual(missing['error']['code'], 'INVALID_INPUT')

    def test_a_held_gate_is_gui_busy_and_status_answers_busy(self):
        from inspan.gui import server as gui_server
        with patch.object(gui_server, 'GATE_TIMEOUT', 0.2), patch.object(gui_server, 'STATUS_GATE_TIMEOUT', 0.2):
            self.assertTrue(gui_server.CORE_GATE.acquire(timeout=5))
            try:
                self.assertEqual(self.json('/api/edges', 423)['error']['code'], 'GUI_BUSY')
                status = self.json('/api/status')['result']
                # The badge must not blame a CLI or AI session for the GUI's own long request.
                self.assertEqual((status['state'], status['source']), ('busy', 'gui'))
            finally:
                gui_server.CORE_GATE.release()
        self.assertEqual(self.json('/api/status')['result']['state'], 'ok')

    def test_head_has_headers_without_a_body_and_bad_lengths_are_refused(self):
        response, data = self.request('/api/project', method='HEAD')
        self.assertEqual((response.status, data), (200, b''))
        self.assertEqual(response.getheader('Content-Type'), 'application/json; charset=utf-8')
        bad = self.json('/api/export', 400, method='POST', body={}, headers={'Content-Length': '-1'})
        self.assertEqual(bad['error']['code'], 'INVALID_INPUT')

    def test_export_folder_inside_the_store_is_refused_at_start(self):
        for folder in (self.project / 'docs', self.project.parent / '.git' / 'docs'):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                make_server(self.project, 0, folder)
        self.assertFalse((self.project / 'docs').exists())


class DroppedClientTests(ServerCase):
    """A browser that closes the tab or leaves a screen drops its slow requests: nothing goes to stderr."""

    def drop(self, sent, wait_for=None, release=None):
        """Send bytes, reset the connection, let the handler go on, and return what reached stderr."""
        done = threading.Event()
        shutdown_request = self.server.shutdown_request

        def finished(request):  # runs after the handler, and after handle_error when it raised
            shutdown_request(request)
            done.set()

        errors = io.StringIO()
        environment = {k: v for k, v in os.environ.items() if k != 'INSPAN_DEBUG'}
        with patch.object(self.server, 'shutdown_request', finished), patch.dict(os.environ, environment, clear=True), \
                contextlib.redirect_stderr(errors):
            client = socket.create_connection(('127.0.0.1', self.port), timeout=10)
            try:
                client.sendall(sent)
                if wait_for is not None:
                    self.assertTrue(wait_for.wait(10), 'the request reached its handler')
                linger = struct.pack('hh' if os.name == 'nt' else 'ii', 1, 0)  # on, 0 s: close sends a reset
                client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
            finally:
                client.close()
            if release is not None:
                release.set()
            self.assertTrue(done.wait(10), 'the handler thread ended')
        return errors.getvalue()

    def test_a_client_that_leaves_before_a_slow_answer_prints_no_traceback(self):
        from inspan.gui import api as gui_api
        entered, release = threading.Event(), threading.Event()

        def slow(ctx):
            entered.set()
            release.wait(10)
            return {'result': {'state': 'ok', 'pending': []}, 'gui': {}}

        request = (f'GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n'
                   f'X-Inspan-Token: {self.token}\r\n\r\n').encode('ascii')
        with patch.object(gui_api, 'status_payload', slow):
            self.assertEqual(self.drop(request, entered, release), '')
        self.assertEqual(self.json('/api/status')['result']['state'], 'ok', 'the server keeps answering')

    def test_a_connection_reset_in_the_middle_of_a_request_line_prints_no_traceback(self):
        self.assertEqual(self.drop(b'GET /api/st'), '')
        self.assertEqual(self.json('/api/status')['result']['state'], 'ok')


class ErrorMappingTests(unittest.TestCase):
    def test_only_an_unknown_id_differs_from_the_cli_envelope(self):
        for exc in (StoreBusyError('busy'), RecoveryRequiredError('recover'), ValueError('bad'), OSError('disk')):
            status, body = error_for(exc)
            self.assertEqual(body['error'], cli.error_envelope(exc))
            self.assertEqual(status, http_status(body['error']['code']))
        from inspan.core.apply_engine import ApplyError
        from inspan.core.history import HistoryError
        from inspan.code.test_runs import TestRunError
        for exc, status in ((ApplyError('PRECONDITION_CONFLICT', 'stale'), 409), (HistoryError('INVALID_HISTORY', 'x'), 400),
                            (TestRunError('STALE_OBSERVATION', 'x'), 400), (cli.CLIError('OUTPUT_EXISTS', 'x'), 409)):
            self.assertEqual(error_for(exc), (status, {'error': cli.error_envelope(exc)}))
        self.assertEqual(cli.error_envelope(NotFoundError('unknown node x')),
                         {'code': 'INVALID_INPUT', 'message': 'unknown node x', 'action': 'fix_input', 'retryable': False})
        self.assertEqual(error_for(NotFoundError('unknown node x')),
                         (404, {'error': {'code': 'NOT_FOUND', 'message': 'unknown node x', 'action': 'inspect',
                                          'retryable': False}}))
        # Every error body carries the driver's next step (ERROR_ACTIONS), the GUI's as the CLI's.
        self.assertEqual({key: cli.error_envelope(StoreBusyError('busy'))[key] for key in ('action', 'retryable')},
                         {'action': 'retry', 'retryable': True})
        # Any other KeyError or TypeError is a Core bug: not handled, so the server answers 500 INTERNAL_ERROR.
        self.assertFalse(isinstance(KeyError('content'), cli.HANDLED_ERRORS))
        self.assertFalse(isinstance(TypeError('sort'), cli.HANDLED_ERRORS))
        from inspan.core.query import BrokenRecordError
        broken = BrokenRecordError({'entity': 'node', 'id': 'n_x', 'path': 'model/nodes/n_x.json', 'cause': 'schema',
                                    'errors': [{'pointer': '/title', 'message': 'required'}]})
        self.assertEqual(error_for(broken)[0], 400)
        self.assertEqual(error_for(broken)[1]['error']['code'], 'BROKEN_RECORD')
        self.assertEqual((http_status('STORE_BUSY'), http_status('RECOVERY_REQUIRED'), http_status('PRECONDITION_CONFLICT'),
                          http_status('INVALID_HISTORY'), http_status('STORE_ERROR')), (423, 409, 409, 400, 500))
        self.assertEqual(HTTP_STATUS['GUI_BUSY'], 423)


class BulkCardTests(ServerCase):
    """`inspan gui --ledger --index` adds one read-only route; without the options it answers null."""

    def test_api_bulk_is_null_without_the_options(self):
        payload = self.json('/api/bulk')
        self.assertIsNone(payload['result'])
        self.assertIn('bulk status', payload['gui']['cli'])

    def test_api_bulk_reports_ledger_progress_read_only(self):
        from inspan.core.bulk_input import scan_folder, classify_by_rules, build_index
        from inspan.intake.ledger import ledger_init, make_batch
        from inspan.core.model_store import encode_json
        folder = Path(self.project).parent / 'bulk-docs'
        (folder / 'arc').mkdir(parents=True)
        (folder / 'arc' / 'a.md').write_text('# 비전\n\n## 하나\n본문.\n\n## 둘\n본문.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        ledger = ledger_init(index, self.project)
        title = next(s for s in index['sections'] if s['headingPath'] == ['비전'])
        ledger, _ = make_batch(ledger, index, groups=[title['id']], batch_id='b_one')
        work = Path(self.project).parent / 'bulk-work'
        work.mkdir()
        ledger_path, index_path = work / 'ledger.json', work / 'index.json'
        ledger_path.write_bytes(encode_json(ledger)); index_path.write_bytes(encode_json(index))
        before = ledger_path.read_bytes(), index_path.read_bytes()
        server = make_server(self.project, 0, bulk=(ledger_path, index_path))
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.server, self.port, self.token = server, server.server_address[1], server.app.token
        payload = self.json('/api/bulk')
        result = payload['result']
        self.assertEqual(result['progress'], {'total': 2, 'pending': 0, 'batched': 2, 'reflected': 0,
                                              'reference': 0, 'excluded': 0, 'deferred': 0})
        # The ledger cards: the first rows and totals of the lists documents and questions (no source map is sent).
        self.assertEqual((result['batchCount'], result['indexedDocuments'], result['blockingQuestions']), (1, 1, 0))
        self.assertFalse({'map', 'batches'} & set(result))
        self.assertFalse(payload['gui']['cached'])
        self.assertTrue(self.json('/api/bulk')['gui']['cached'])
        documents = result['documents']
        self.assertEqual(documents, self.json('/api/find?kind=documents&limit=10')['result'])
        self.assertEqual(documents['total'], 1)
        self.assertEqual({k: documents['rows'][0][k] for k in ('path', 'classification', 'sections', 'open', 'batches', 'questions')},
                         {'path': 'arc/a.md', 'classification': 'design', 'sections': 2, 'open': 2, 'batches': 1, 'questions': 0})
        self.assertEqual(documents['rows'][0]['states']['batched'], 2)
        self.assertEqual((result['questions']['total'], result['questions']['rows']), (0, []))
        self.assertEqual((ledger_path.read_bytes(), index_path.read_bytes()), before)
        page = self.request('/', token=False)[1].decode('utf-8')
        self.assertIn('name="inspan-landing" content="overview"', page)  # a ledger lands on the overview
        self.assertEqual(write_routes(server), [EXPORT_ROUTE])  # a ledger adds no write
        with_edit = make_server(self.project, 0, bulk=(ledger_path, index_path), edit=True)
        self.addCleanup(with_edit.server_close)
        self.assertEqual(write_routes(with_edit), sorted([EXPORT_ROUTE, *EDIT_ROUTES]))
        self.assertFalse(self.json('/api/bulk')['result']['projectMismatch'])
        # A ledger moved away while the server runs: a 200 with result null and gui.unavailable (the lists' shape),
        # whose error is INVALID_INPUT naming the file, not STORE_ERROR "[Errno 2]".
        moved = ledger_path.with_name('ledger.moved.json')
        ledger_path.rename(moved)
        payload = self.json('/api/bulk')
        self.assertIsNone(payload['result'])
        self.assertEqual(payload['gui']['unavailable'], {'state': 'ledger_unreadable', 'cli': None, 'error': {
            'code': 'INVALID_INPUT', 'message': f'input file not found: {ledger_path}', 'action': 'fix_input',
            'retryable': False}})
        self.assertIn('bulk status', payload['gui']['cli'])
        moved.rename(ledger_path)
        ledger_path.write_text('{"kind": "ledger"}', encoding='utf-8')
        self.assertEqual(self.json('/api/bulk')['gui']['unavailable']['error']['code'], 'INVALID_LEDGER')
        with self.assertRaises(BulkInputError):  # checked at startup, not left to a missing card
            make_server(self.project, 0, bulk=(ledger_path, index_path))
        # A missing --ledger is the caller's input (INVALID_INPUT, HTTP 400), not a store error.
        with self.assertRaisesRegex(ValueError, 'input file not found: .*typo.json'):
            make_server(self.project, 0, bulk=(work / 'typo.json', index_path))

    def test_api_bulk_nodes_and_sections_read_the_ledger_and_the_source(self):
        from inspan.core.bulk_input import scan_folder, classify_by_rules, build_index
        from inspan.intake.ledger import ledger_init
        from inspan.core.model_store import encode_json
        self.assertIsNone(self.json(f'/api/bulk/nodes/{TITLE_NODE}')['result'])
        self.assertIsNone(self.json('/api/bulk/sections/sec_0123456789abcdef')['result'])
        folder = Path(self.project).parent / 'bulk-docs'
        folder.mkdir()
        source = folder / 'a.md'
        source.write_text('# 하나\n본문.\n\n## 둘\n둘째 본문.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        work = Path(self.project).parent / 'bulk-work'
        work.mkdir()
        ledger_path, index_path = work / 'ledger.json', work / 'index.json'
        ledger_path.write_bytes(encode_json(ledger_init(index, self.project)))
        index_path.write_bytes(encode_json(index))
        self.server.app.bulk = (ledger_path, index_path)
        node = self.json(f'/api/bulk/nodes/{TITLE_NODE}')
        self.assertEqual(node['result'], {'nodeId': TITLE_NODE, 'known': False, 'exact': [], 'approx': None,
                                          'questions': [], 'files': [], 'batchIds': [], 'citedRefs': []})
        self.assertIn('bulk map', node['gui']['cli'])
        second = next(s for s in index['sections'] if s['headingPath'] == ['하나', '둘'])
        section = self.json(f"/api/bulk/sections/{second['id']}")
        self.assertEqual(section['result']['text'], '## 둘\n둘째 본문.\n')
        self.assertIn('bulk section', section['gui']['cli'])
        # The printed command runs as it is: `inspan bulk section` takes no --project.
        import contextlib, io, shlex
        argv = shlex.split(section['gui']['cli'])
        self.assertNotIn('--project', argv)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(argv[1:]), 0)
        self.assertEqual(out.getvalue(), '## 둘\n둘째 본문.\n')
        self.assertEqual(self.json('/api/bulk/sections/sec_0123456789abcdef', 400)['error']['code'], 'UNKNOWN_SECTION')
        source.write_text('# 하나\n바뀐 본문.\n\n## 둘\n둘째 본문.\n', encoding='utf-8')
        self.assertEqual(self.json(f"/api/bulk/sections/{second['id']}", 400)['error']['code'], 'SOURCE_CHANGED')
        self.assertEqual(self.json('/api/bulk/nodes/x', 404)['error']['code'], 'NOT_FOUND')

    def test_api_bulk_reads_moved_sources_below_the_gui_root(self):
        # inspan gui --root: after the source folder moved, the section text and the card read the new folder
        # (bulk_input.with_root, as inspan bulk section --root), instead of FOLDER_MISSING with a flag the GUI lacked.
        from inspan.core.bulk_input import scan_folder, classify_by_rules, build_index
        from inspan.intake.ledger import ledger_init
        from inspan.core.model_store import encode_json
        folder = Path(self.project).parent / 'bulk-docs'
        folder.mkdir()
        (folder / 'a.md').write_text('# 하나\n본문.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        work = Path(self.project).parent / 'bulk-work'
        work.mkdir()
        ledger_path, index_path = work / 'ledger.json', work / 'index.json'
        ledger_path.write_bytes(encode_json(ledger_init(index, self.project)))
        index_path.write_bytes(encode_json(index))
        moved = folder.with_name('bulk-docs-moved')
        folder.rename(moved)
        section_id = index['sections'][0]['id']
        self.server.app.bulk = (ledger_path, index_path)
        self.assertEqual(self.json(f'/api/bulk/sections/{section_id}', 400)['error']['code'], 'FOLDER_MISSING')
        self.server.app.bulk = (ledger_path, index_path, moved)
        section = self.json(f'/api/bulk/sections/{section_id}')
        self.assertEqual(section['result']['text'], '# 하나\n본문.\n')
        self.assertIn('--root', section['gui']['cli'])
        card = self.json('/api/bulk')
        self.assertIn('--root', card['gui']['cli'])
        with self.assertRaisesRegex(BulkInputError, 'cannot open folder'):  # a wrong --root fails at startup
            make_server(self.project, 0, bulk=(ledger_path, index_path, work / 'nowhere'))
        with self.assertRaisesRegex(ValueError, '--root reads the sources'):
            cli.run(cli.parser().parse_args(['gui', '--project', str(self.project), '--root', str(moved), '--no-browser']))

    def test_api_bulk_nodes_lists_cited_references_that_are_not_section_ids(self):
        # A Scanner Proposal cites scan:<id> inventory facts; the Source tab shows them instead of "cited no section".
        from inspan.core.bulk_input import scan_folder, classify_by_rules, build_index
        from inspan.intake.ledger import ledger_init
        from inspan.core.model_store import encode_json
        folder = Path(self.project).parent / 'bulk-docs'
        folder.mkdir()
        (folder / 'a.md').write_text('# 하나\n본문.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        section = index['sections'][0]['id']
        work = Path(self.project).parent / 'bulk-work'
        work.mkdir()
        ledger_path, index_path = work / 'ledger.json', work / 'index.json'
        ledger_path.write_bytes(encode_json(ledger_init(index, self.project)))
        index_path.write_bytes(encode_json(index))
        node = ModelQuery(self.project).get_node(TITLE_NODE)
        refs = ['scan:sf_9e6ea9fb4ca15909 FLOW-1 전제 조건', f'{section} 하나']
        self.commit_ops([{'opId': 'op_cite', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'cite scan facts',
                          'nodeId': TITLE_NODE, 'expectedRevision': node['revision'], 'sourceRefs': refs,
                          'changes': [{'op': 'replace', 'path': '/title', 'value': 'Cited title'}]}], 'cite')
        self.server.app.bulk = (ledger_path, index_path)
        result = self.json(f'/api/bulk/nodes/{TITLE_NODE}')['result']
        self.assertEqual(result['citedRefs'], ['scan:sf_9e6ea9fb4ca15909 FLOW-1 전제 조건'], 'section IDs are left out')
        self.assertEqual([item['id'] for item in result['exact']], [section])
        other = next(nid for nid in ModelQuery(self.project).nodes if nid != TITLE_NODE)
        self.assertEqual(self.json(f'/api/bulk/nodes/{other}')['result']['citedRefs'], [])
        # A ledger module that resolves scan: refs to sections (citation_targets) counts them as exact sources,
        # so they are not listed twice; a ref that resolves to nothing stays listed.
        from inspan.gui import overview as gui_overview
        ledger = json.loads(ledger_path.read_text(encoding='utf-8'))
        store = self.server.app.ctx.store
        resolved = {'scan:sf_9e6ea9fb4ca15909': [section]}
        with patch.object(gui_overview.ledger_module, 'citation_targets', lambda index, ledger=None: resolved, create=True):
            self.assertEqual(gui_overview.cited_refs(store, index, ledger), {})
        with patch.object(gui_overview.ledger_module, 'citation_targets', lambda index, ledger=None: {}, create=True):
            self.assertEqual(gui_overview.cited_refs(store, index, ledger), {TITLE_NODE: refs[:1]})

    def test_api_bulk_labels_a_cited_code_section_whole_file_and_a_markdown_preamble_preamble(self):
        # bulk map and briefs say '(whole file)' for a code file's one section; the Source tab gets wholeFile to match.
        from inspan.intake.ledger import ledger_init
        from inspan.core.model_store import encode_json
        from inspan.code.scanner import inventory_index, scan_inventory
        folder = Path(self.project).parent / 'bulk-app'
        (folder / 'src').mkdir(parents=True)
        (folder / 'src' / 'cart.ts').write_text('export function addItem() {}\n' + '// filler\n' * 30, encoding='utf-8')
        (folder / 'NOTES.md').write_text('Intro.\n\n# Notes\nbody\n', encoding='utf-8')
        index = inventory_index(scan_inventory(folder))
        code = next(s for s in index['sections'] if s['path'] == 'src/cart.ts')
        intro = next(s for s in index['sections'] if s['path'] == 'NOTES.md' and not s['headingPath'])
        work = Path(self.project).parent / 'bulk-work'
        work.mkdir()
        ledger_path, index_path = work / 'ledger.json', work / 'index.json'
        ledger_path.write_bytes(encode_json(ledger_init(index, self.project, no_skeleton=True)))
        index_path.write_bytes(encode_json(index))
        node = ModelQuery(self.project).get_node(TITLE_NODE)
        self.commit_ops([{'opId': 'op_cite', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'cite code',
                          'nodeId': TITLE_NODE, 'expectedRevision': node['revision'], 'sourceRefs': [code['id'], intro['id']],
                          'changes': [{'op': 'replace', 'path': '/title', 'value': 'Cited title'}]}], 'cite')
        self.server.app.bulk = (ledger_path, index_path)
        exact = self.json(f'/api/bulk/nodes/{TITLE_NODE}')['result']['exact']
        self.assertEqual({item['id']: (item['headingPath'], item['wholeFile']) for item in exact},
                         {code['id']: ([], True), intro['id']: ([], False)})

    def test_request_line_errors_answer_in_the_json_error_shape(self):
        import socket
        raw = 'GET /api/search?q=입고 HTTP/1.1\r\nHost: 127.0.0.1:{}\r\n\r\n'.format(self.port).encode('utf-8')
        with socket.create_connection(('127.0.0.1', self.port), timeout=10) as sock:
            sock.sendall(raw)
            data = b''
            while chunk := sock.recv(65536):
                data += chunk
        head, _, body = data.partition(b'\r\n\r\n')
        self.assertIn(b' 400 ', head.split(b'\r\n')[0])
        self.assertIn(b'Content-Type: application/json', head)
        self.assertIn(b'nosniff', head)
        error = json.loads(body)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('percent-encode', error['message'])
        encoded = self.json('/api/search?q=%EC%9E%85%EA%B3%A0')
        self.assertIn('result', encoded)

    def test_source_map_report_previews_saves_and_tracks_currency(self):
        from inspan.core.bulk_input import scan_folder, classify_by_rules, build_index
        from inspan.intake.ledger import ledger_init, make_batch
        from inspan.core.model_store import encode_json
        self.assertEqual(self.json('/api/reports/source-map?format=markdown', 400)['error']['code'], 'INVALID_INPUT')
        folder = Path(self.project).parent / 'bulk-docs'
        folder.mkdir()
        (folder / 'a.md').write_text('# 하나\n본문.\n\n## 둘\n둘째 본문.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        ledger = ledger_init(index, self.project)
        work = Path(self.project).parent / 'bulk-work'
        work.mkdir()
        ledger_path, index_path = work / 'ledger.json', work / 'index.json'
        ledger_path.write_bytes(encode_json(ledger)); index_path.write_bytes(encode_json(index))
        app = self.server.app
        app.bulk = app.ctx.bulk = (ledger_path, index_path)
        page = self.request('/reports/source-map/render.html?lang=ko', token=False)[1].decode('utf-8')
        self.assertIn('<h1>문서 → 모델 대응표</h1>', page)
        self.assertIn('a.md', page)
        payload = self.json('/api/reports/source-map?format=markdown&lang=en')
        self.assertEqual((payload['result']['report'], payload['result']['format']), ('source-map', 'markdown'))
        self.assertIn('# Source map', payload['result']['content'])
        self.assertIn('bulk map', payload['gui']['cli'])
        saved = self.json('/api/export', method='POST', body={'kind': 'report', 'report': 'source-map', 'format': 'markdown',
                                                              'path': 'map.md', 'options': {'lang': 'ko'}})
        self.assertEqual(saved['result']['entry']['options'], {'lang': 'ko'})
        self.assertIn('--lang ko', saved['gui']['cli'])
        self.assertIn('# 문서 → 모델 대응표', (app.ctx.export_dir / 'map.md').read_text(encoding='utf-8'))
        listed = self.json('/api/exports')['result']['items']
        self.assertEqual([(i['id'], i['current']) for i in listed], [('source-map', True)])
        bad = self.json('/api/export', 400, method='POST', body={'kind': 'report', 'report': 'source-map', 'format': 'markdown',
                                                                 'path': 'map2.md', 'options': {'topImpact': 3}})
        self.assertEqual(bad['error']['code'], 'INVALID_INPUT')
        # A new ledger revision changes the document: the saved file is no longer current.
        title = next(s for s in index['sections'] if s['headingPath'] == ['하나'])
        ledger, _ = make_batch(ledger, index, groups=[title['id']], batch_id='b_one')
        ledger_path.write_bytes(encode_json(ledger))
        self.assertEqual([i['current'] for i in self.json('/api/exports')['result']['items']], [False])

    def test_api_edges_lists_reasons_with_node_labels(self):
        payload = self.json('/api/edges?status=suggested')
        self.assertEqual(set(payload['result']), {'edges', 'total'})
        self.assertEqual(payload['result']['total'], len(payload['result']['edges']))
        for edge in payload['result']['edges']:
            self.assertEqual(edge['status'], 'suggested')
            self.assertEqual(set(edge), {'id', 'from', 'to', 'type', 'status', 'revision', 'reason', 'origin'})
            self.assertIn(edge['from'], payload['gui']['nodes'])
        self.assertIn('edges --status suggested', payload['gui']['cli'])
        everything = self.json('/api/edges')
        self.assertGreaterEqual(everything['result']['total'], payload['result']['total'])
        self.assertEqual(self.json('/api/edges?status=odd', 400)['error']['code'], 'INVALID_INPUT')

    def test_api_bulk_flags_a_ledger_made_for_another_project(self):
        import shutil
        from inspan.core.bulk_input import scan_folder, classify_by_rules, build_index
        from inspan.intake.ledger import ledger_init
        from inspan.core.model_store import encode_json
        other = Path(self.project).parent / 'other-app'
        shutil.copytree(self.project, other / '.inspan')
        folder = Path(self.project).parent / 'bulk-docs'
        folder.mkdir()
        (folder / 'a.md').write_text('# 하나\n본문.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        work = Path(self.project).parent / 'bulk-work'
        work.mkdir()
        ledger_path, index_path = work / 'ledger.json', work / 'index.json'
        ledger_path.write_bytes(encode_json(ledger_init(index, other)))
        index_path.write_bytes(encode_json(index))
        self.server.app.bulk = (ledger_path, index_path)
        result = self.json('/api/bulk')['result']
        self.assertTrue(result['projectMismatch'])
        self.assertEqual(Path(result['ledgerProject']), (other / '.inspan').resolve())
        self.assertEqual(Path(result['project']), Path(self.project).resolve())


if __name__ == '__main__':
    unittest.main()
