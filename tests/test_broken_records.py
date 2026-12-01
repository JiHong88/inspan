"""Broken model records: reads keep working and show them as broken; writes still refuse the model.

Each case copies tests/fixtures/todolist (project_support.broken_project) and breaks records one way.
Healthy-store outputs stay byte-identical; the other test modules pin those.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import html
import http.client
import io
import json
import threading
import unittest
from unittest.mock import patch

from project_support import (BREAKS, BROKEN_NODE, FIXTURE_VIEW, HEALTHY_NODE, MISSING_NODE, TODOLIST, broken_project,
                             example_copy)
from inspan.cli import main as cli
from inspan.gui import api as gui_api
from inspan.core.apply_engine import ApplyError, check_model
from inspan.core.query import BrokenRecordError, ModelQuery
from inspan.report.design_overview import collect
from inspan.gui.server import make_server
from inspan.core.model_store import project_access, read_snapshot
from inspan.report.renderer import render_report
from inspan.report.text import TEXT as REPORT_TEXT
from inspan.core.validate import check_snapshot, partition_snapshot, validate_documents
from inspan.report.view_renderer import TEXT as VIEW_TEXT, render_view

NODE_BREAKS = ('invalid_json', 'missing_id', 'missing_title', 'wrong_types')
EDGES_TO_BROKEN = ['e_1172edc336e15359af3fe06bf836e7b8', 'e_595ea09a512951a6b39eb3615302f2c1',
                   'e_b19d691866ec5c2a9d9e6f1fd3f5ac07']


def run(store, *args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(['--project', str(store), *map(str, args)])
    return code, out.getvalue(), err.getvalue()


class PartitionTests(unittest.TestCase):
    def partition(self, *breaks):
        store = broken_project(self, *breaks)
        with project_access(store, mode='read') as root:
            return check_snapshot(read_snapshot(root))

    def test_each_node_break_is_one_broken_entry_and_its_edges_are_detached(self):
        for name in NODE_BREAKS:
            with self.subTest(name=name):
                checked = self.partition(name)
                [entry] = checked.broken
                self.assertEqual((entry['entity'], entry['id'], entry['path']),
                                 ('node', BROKEN_NODE, f'model/nodes/{BROKEN_NODE}.json'))
                self.assertEqual(entry['cause'], 'invalid_json' if name == 'invalid_json' else 'schema')
                self.assertEqual(entry['idSource'], 'filename' if name in ('invalid_json', 'missing_id') else 'document')
                self.assertTrue(all(set(e) == {'pointer', 'message'} for e in entry['errors']))
                self.assertNotIn(BROKEN_NODE, checked.tables['node'])
                self.assertEqual(sorted(checked.detached), EDGES_TO_BROKEN)
                self.assertEqual({d['reason'] for d in checked.detached.values()}, {'broken_endpoint'})
                self.assertFalse(set(checked.detached) & set(checked.tables['edge']))
                self.assertEqual(checked.reference(BROKEN_NODE), 'broken')
                if name in ('missing_title', 'wrong_types'):  # readable fields place the record
                    self.assertEqual(entry['hint']['key'], 'ARC-001')
        self.assertEqual(self.partition('wrong_types').broken[0]['hint'].get('layer'), None)  # layer 3 is unreadable

    def test_validate_names_the_broken_node_instead_of_calling_it_missing(self):
        store = broken_project(self, 'missing_title')
        with project_access(store, mode='read') as root:
            errors, _ = validate_documents(read_snapshot(root))
        for edge in EDGES_TO_BROKEN:
            self.assertIn(f'{edge}: edge references broken node {BROKEN_NODE} (model/nodes/{BROKEN_NODE}.json); '
                          'fix that record first', errors)
        self.assertIn(f'{FIXTURE_VIEW}: view references broken node {BROKEN_NODE} (model/nodes/{BROKEN_NODE}.json)', errors)
        self.assertFalse([e for e in errors if 'dangling' in e or 'missing node' in e])
        # A really missing Node keeps the old wording.
        store = broken_project(self, 'edge_missing_node')
        with project_access(store, mode='read') as root:
            checked = check_snapshot(read_snapshot(root))
        self.assertIn(f'e_1bbc69209adc5c9c94d181d803d1fb17: dangling edge reference '
                      f'n_f765ae6f0bcd5f2eb2962b8a6b6ce796 -> {MISSING_NODE}', checked.errors)
        self.assertEqual(checked.detached['e_1bbc69209adc5c9c94d181d803d1fb17']['reason'], 'missing_endpoint')
        self.assertEqual(checked.broken, [])

    def test_duplicates_break_every_record_involved(self):
        checked = self.partition('duplicate_key')
        self.assertEqual(sorted((e['id'], e['cause']) for e in checked.broken),
                         [('n_1b37e9281997558eba7bd6c20ff49f0c', 'duplicate_key'),
                          ('n_2af297142c2a5d8ca69a771cbe7377bb', 'duplicate_key')])
        self.assertIn('duplicate node key: DOM-001', checked.errors)
        store = broken_project(self)
        copy = json.loads((store / f'model/nodes/{HEALTHY_NODE}.json').read_text(encoding='utf-8'))
        (store / 'model/nodes/n_copy.json').write_text(json.dumps({**copy, 'key': 'DOM-901'}), encoding='utf-8')
        with project_access(store, mode='read') as root:
            checked = partition_snapshot(read_snapshot(root))
        self.assertEqual(sorted(e['path'] for e in checked.broken if e['cause'] == 'duplicate_id'),
                         [f'model/nodes/{HEALTHY_NODE}.json', 'model/nodes/n_copy.json'])
        self.assertIsNone(checked.errors)  # the record pass alone does not run the full validation

    def test_partition_matches_full_check_and_healthy_store_has_nothing_broken(self):
        store = example_copy(self, TODOLIST)
        with project_access(store, mode='read') as root:
            snapshot = read_snapshot(root)
        quick, full = partition_snapshot(snapshot), check_snapshot(snapshot)
        self.assertEqual((quick.broken, quick.detached, full.broken, full.errors), ([], {}, [], []))
        self.assertEqual(quick.tables, full.tables)


class CLIReadTests(unittest.TestCase):
    def test_list_style_reads_carry_broken_records_for_every_break(self):
        for name in BREAKS:
            with self.subTest(name=name):
                store = broken_project(self, name)
                for args in (('list',), ('list', '--summary', '--limit', '5'), ('edges',), ('views',),
                             ('search', 'todo'), ('types',), ('artifacts',), ('trash',), ('content-schemas',)):
                    code, out, err = run(store, *args)
                    self.assertEqual((code, err), (0, ''), args)
                    result = json.loads(out)
                    self.assertTrue('brokenRecords' in result or 'detachedEdges' in result, args)
                    self.assertTrue(all(set(r) == {'entity', 'id', 'path', 'cause', 'error'}
                                        for r in result.get('brokenRecords', [])))

    def test_get_on_a_broken_id_is_broken_record_and_unknown_ids_stay_not_found(self):
        store = broken_project(self, 'missing_title', 'broken_edge', 'broken_view')
        for args, entity in ((('get', BROKEN_NODE), 'node'), (('edge', 'e_092a1424d19353e4886c2db622d8a626'), 'edge'),
                             (('view', 'v_broken_record'), 'view')):
            code, out, err = run(store, *args)
            self.assertEqual((code, out), (2, ''))
            error = json.loads(err)['error']
            self.assertEqual((error['code'], error['entity']), ('BROKEN_RECORD', entity))
            self.assertIn(error['path'], error['message'])
            self.assertIn('inspan validate', error['message'])
            self.assertTrue(error['errors'])
        code, _, err = run(store, 'get', 'n_unknown_000')
        self.assertEqual((code, json.loads(err)['error']), (2, {'code': 'INVALID_INPUT', 'message': 'unknown node n_unknown_000',
                                                           'action': 'fix_input', 'retryable': False}))
        # A detached Edge is readable; it is only left out of traversal.
        code, out, _ = run(store, 'edge', EDGES_TO_BROKEN[0])
        self.assertEqual((code, json.loads(out)['to']), (0, BROKEN_NODE))

    def test_traversals_declare_what_they_could_not_follow(self):
        store = broken_project(self, 'missing_title')
        for args in (('impact', HEALTHY_NODE), ('related', HEALTHY_NODE), ('context', HEALTHY_NODE)):
            code, out, _ = run(store, *args)
            self.assertEqual(code, 0)
            incomplete = json.loads(out)['incomplete']
            self.assertEqual((incomplete['brokenNodeIds'], incomplete['brokenEdgeIds']), ([BROKEN_NODE], []), args)
            # The Edge from the broken Node into DOM-001 is the first one the traversal could not follow.
            self.assertIn('e_595ea09a512951a6b39eb3615302f2c1', incomplete['detachedEdgeIds'])
            self.assertLessEqual(set(incomplete['detachedEdgeIds']), set(EDGES_TO_BROKEN))
        self.assertEqual(json.loads(run(store, 'impact', HEALTHY_NODE)[1])['incomplete']['detachedEdgeIds'], EDGES_TO_BROKEN)
        self.assertNotIn(BROKEN_NODE, [n['id'] for n in json.loads(run(store, 'related', HEALTHY_NODE, '--depth', '3')[1])['nodes']])
        # References still list the detached Edge's slot; it names this Node.
        refs = json.loads(run(store, 'references', HEALTHY_NODE)[1])
        self.assertIn('e_595ea09a512951a6b39eb3615302f2c1', [r['targetId'] for r in refs['references']])
        # A broken Edge record whose endpoints are known is named when the traversal touches them.
        store = broken_project(self, 'broken_edge')
        found = json.loads(run(store, 'impact', HEALTHY_NODE)[1])
        self.assertEqual(found['incomplete']['brokenEdgeIds'], ['e_092a1424d19353e4886c2db622d8a626'])

    def test_quality_report_and_render_read_a_broken_store(self):
        store = broken_project(self, 'missing_title')
        code, out, _ = run(store, 'quality')
        self.assertEqual((code, json.loads(out)['status']), (1, 'not_checked'))
        for lang in ('en', 'ko'):
            for format in ('markdown', 'html'):
                report = render_report(store, 'design-status', format, {'lang': lang})
                self.assertEqual(report['validation']['structural'], 'failed')
                self.assertIn(REPORT_TEXT[lang]['brokenHeading'], report['content'])
                if format == 'html':
                    self.assertIn(html.escape(REPORT_TEXT[lang]['noticeFailed']), report['content'])
                    self.assertNotIn(html.escape(REPORT_TEXT[lang]['notice']), report['content'])
                document = render_view(store, FIXTURE_VIEW, format, lang)
                self.assertEqual(document['validation']['structural'], 'failed')
                self.assertEqual([r['nodeId'] for r in document['brokenReferences']], [BROKEN_NODE])
                self.assertIn(VIEW_TEXT[lang]['broken'], document['content'])
                self.assertNotIn(VIEW_TEXT[lang]['notice'], document['content'])
        code, out, _ = run(store, 'report', 'design-status', '--format', 'html')
        self.assertEqual(code, 0)
        code, _, err = run(store, 'render', 'v_broken_record')
        self.assertEqual(code, 2)  # unknown View
        with project_access(store, mode='read') as root:
            data = collect(root, read_snapshot(root))
        self.assertEqual((data['broken']['count'], data['quality']['status']), (1, 'not_checked'))
        self.assertEqual(data['counts']['nodes'], 7)

    def test_a_broken_view_record_raises_broken_record_on_render(self):
        store = broken_project(self, 'broken_view')
        with self.assertRaises(BrokenRecordError):
            render_view(store, 'v_broken_record')

    def test_writes_refuse_and_name_the_broken_record(self):
        store = broken_project(self, 'missing_title')
        code, _, err = run(store, 'delete', HEALTHY_NODE)  # compile refuses the current model
        error = json.loads(err)['error']
        self.assertEqual(code, 2)
        self.assertIn(f'model/nodes/{BROKEN_NODE}.json', error['message'])
        self.assertIn("'title' is a required property", error['message'])
        self.assertIn('inspan validate', error['message'])
        with project_access(store, mode='read') as root, self.assertRaises(ApplyError) as raised:
            check_model(read_snapshot(root))
        self.assertEqual(raised.exception.code, 'INVALID_MODEL')
        self.assertTrue(str(raised.exception).startswith(f'1 broken model record(s): model/nodes/{BROKEN_NODE}.json'))

    def test_proposal_checks_report_every_kind_of_broken_node(self):
        # validate-proposal and compile used to read model files themselves: a truncated Node gave a
        # bare decoder message, a Node without id an INTERNAL_ERROR, one without title a pass.
        for name in ('invalid_json', 'missing_id', 'missing_title'):
            with self.subTest(name):
                store = broken_project(self, name)
                node = json.loads((store / f'model/nodes/{HEALTHY_NODE}.json').read_text(encoding='utf-8'))
                proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_broken_check_001',
                            'status': 'ready', 'summary': 'Rename one Node', 'sourceRefs': [], 'assumptions': [],
                            'operations': [{'opId': 'op_rename', 'action': 'update_node', 'reason': 'Clearer name',
                                            'basis': 'user_explicit', 'nodeId': HEALTHY_NODE,
                                            'expectedRevision': node['revision'],
                                            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Renamed'}]}],
                            'questions': [], 'impactHints': []}
                path = store.parent / 'proposal.json'
                path.write_text(json.dumps(proposal), encoding='utf-8')
                code, out, _ = run(store, 'validate-proposal', path)
                errors = json.loads(out)['errors']
                self.assertEqual(code, 1)
                self.assertEqual(errors, [e for e in errors if 'is broken' in e or 'document is invalid' in e])
                self.assertIn(f'(model/nodes/{BROKEN_NODE}.json); run inspan repair --check', errors[0])
                code, _, err = run(store, 'compile', path)
                error = json.loads(err)['error']
                self.assertEqual((code, error['code']), (2, 'COMPILE_ERROR'))
                self.assertIn(f'1 broken model record(s): model/nodes/{BROKEN_NODE}.json', error['message'])
                self.assertIn('inspan validate', error['message'])

    def test_a_genuine_key_error_is_an_internal_error(self):
        store = example_copy(self, TODOLIST)
        with patch.object(ModelQuery, 'list_nodes', side_effect=KeyError('layer')):
            code, out, err = run(store, 'list')
        self.assertEqual((code, json.loads(err)['error']['code']), (3, 'INTERNAL_ERROR'))
        with patch.object(ModelQuery, 'list_nodes', side_effect=TypeError('bad sort')):
            self.assertEqual(run(store, 'list')[0], 3)

    def test_healthy_list_stays_a_bare_array(self):
        store = example_copy(self, TODOLIST)
        self.assertIsInstance(json.loads(run(store, 'list')[1]), list)
        self.assertNotIn('incomplete', json.loads(run(store, 'related', HEALTHY_NODE)[1]))


class GuiBrokenTests(unittest.TestCase):
    def serve(self, *breaks):
        store = broken_project(self, *breaks)
        server = make_server(store, 0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def get(self, server, path, status=200):
        connection = http.client.HTTPConnection('127.0.0.1', server.server_address[1], timeout=30)
        self.addCleanup(connection.close)
        connection.request('GET', path, headers={'Host': f'127.0.0.1:{server.server_address[1]}',
                                                 'X-Inspan-Token': server.app.token})
        response = connection.getresponse()
        data = response.read()
        self.assertEqual(response.status, status, (path, data[:300]))
        return json.loads(data) if data.startswith(b'{') else data

    ROUTES = ('/api/project', '/api/status', '/api/search?q=todo', '/api/edges',
              f'/api/nodes/{BROKEN_NODE}', f'/api/nodes/{HEALTHY_NODE}', f'/api/nodes/n_672d79b7327c50b299fde9d5fb28ab39/impact',
              '/api/nodes/n_672d79b7327c50b299fde9d5fb28ab39/related', '/api/nodes/n_672d79b7327c50b299fde9d5fb28ab39/code-targets',
              '/api/history', '/api/quality', '/api/views', f'/api/views/{FIXTURE_VIEW}', '/api/artifacts', '/api/overview',
              '/api/drift', '/api/open-items', '/api/steps', '/api/reports/design-status', '/api/exports', f'/views/{FIXTURE_VIEW}/render.html',
              '/reports/design-status/render.html')

    def test_every_get_route_answers_200_for_every_break(self):
        for name in BREAKS:
            with self.subTest(name=name):
                server = self.serve(name)
                for route in self.ROUTES:
                    if name == 'duplicate_key' and route == f'/api/nodes/{HEALTHY_NODE}':
                        continue  # covered below: HEALTHY_NODE is one of the duplicates there
                    self.get(server, route)
                project = self.get(server, '/api/project')['result']
                self.assertEqual(set(project['broken']), {'count', 'byKind', 'items', 'detached'})
                self.assertEqual(project['validation']['status'], 'failed')

    def test_broken_payloads(self):
        server = self.serve('missing_title', 'broken_edge', 'broken_view')
        project = self.get(server, '/api/project')['result']['broken']
        self.assertEqual((project['count'], project['byKind']), (3, {'edge': 1, 'node': 1, 'view': 1}))
        detail = self.get(server, f'/api/nodes/{BROKEN_NODE}')
        self.assertEqual(detail['result']['broken']['cause'], 'schema')
        self.assertIsNotNone(detail['result']['parsed'])
        self.assertIn('ARC-001', detail['result']['raw'])
        self.assertEqual(sorted(e['id'] for e in detail['result']['edges']), EDGES_TO_BROKEN)
        self.assertIn('inspan validate', detail['gui']['cli']['validate'])
        self.assertIn(f'log --node {BROKEN_NODE}', detail['gui']['cli']['history'])
        for path, entity in (('model/edges/e_092a1424d19353e4886c2db622d8a626.json', 'edge'),
                             ('model/views/v_broken_record.json', 'view')):
            found = self.get(server, '/api/broken?path=' + path)
            self.assertEqual(found['result']['broken']['path'], path)
            # The copied history command must run: a target needs its entity.
            self.assertIn(f"log --entity {entity} --target {found['result']['broken']['id']}", found['gui']['cli']['history'])
        self.get(server, '/api/broken?path=model/edges/e_0bd56a7c77be5b43837bcb42d6dcc9a8.json', 404)  # a healthy record
        for bad in ('config.json', 'model/nodes/../config.json', 'changes/x.json', ''):
            self.get(server, '/api/broken?path=' + bad, 400)
        self.get(server, '/api/nodes/n_unknown_000', 404)
        views = self.get(server, '/api/views')['gui']['brokenReferences']
        self.assertEqual(views, {FIXTURE_VIEW: [{'nodeId': BROKEN_NODE, 'state': 'broken'}]})
        overview = self.get(server, '/api/overview')['result']
        self.assertEqual((overview['broken']['count'], overview['quality']['status']), (3, 'not_checked'))
        self.assertEqual(self.get(server, '/api/drift')['gui']['unavailable']['code'], 'INVALID_MODEL')
        self.assertEqual(self.get(server, '/api/open-items')['gui']['unavailable']['code'], 'INVALID_MODEL')
        code = self.get(server, f'/api/nodes/{HEALTHY_NODE}/code-targets')
        self.assertEqual((code['result'], code['gui']['unavailable']['code']),
                         ({'codeTargets': None, 'testRuns': None}, 'INVALID_MODEL'))
        self.assertIn('inspan validate', code['gui']['cli']['validate'])

    def test_a_broken_trash_entry_is_listed_and_opens(self):
        server = self.serve('broken_trash')
        project = self.get(server, '/api/project')['result']['broken']
        self.assertEqual(project['byKind'], {'trash': 1})
        [entry] = project['items']
        found = self.get(server, '/api/broken?path=' + entry['path'])
        self.assertEqual((found['result']['broken']['entity'], found['result']['raw']), ('trash', '{'))
        self.assertIn('log --entity trash --target t_bad', found['gui']['cli']['history'])

    def test_invalid_json_record_is_reachable_and_project_needs_one_validation(self):
        server = self.serve('invalid_json')
        ctx = server.app.ctx
        with patch('inspan.gui.api.check_snapshot', wraps=gui_api.check_snapshot) as checks, \
                patch('inspan.report.design_overview.check_snapshot') as overview_checks:
            ctx.cache.snapshot_hash = None  # force one re-read
            self.get(server, '/api/project')
            self.get(server, '/api/overview')
        self.assertEqual(checks.call_count, 1)
        overview_checks.assert_not_called()
        detail = self.get(server, f'/api/nodes/{BROKEN_NODE}')['result']
        self.assertIsNone(detail['parsed'])
        self.assertEqual(detail['broken']['idSource'], 'filename')

    def test_an_unexpected_key_error_is_http_500(self):
        server = self.serve()
        with patch.object(ModelQuery, 'get_edges', side_effect=KeyError('status')):
            body = self.get(server, '/api/edges', 500)
        self.assertEqual(body['error']['code'], 'INTERNAL_ERROR')


if __name__ == '__main__':
    unittest.main()
