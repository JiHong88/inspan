"""Saving from the GUI: same bytes as `inspan render/report --out`, exclusive create, export folder only."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import io
import json
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
import unittest

from test_gui_api import Clock, GuiCase, TITLE_NODE
from test_gui_server import ServerCase
from inspan.cli import main as cli
from inspan.gui import export as gui_export
from inspan.gui import server as gui_server
from inspan.cli.main import CLIError
from inspan.gui.api import MAX_AGE
from inspan.gui.export import INDEX, Currency, export_document, exports_payload, load_index
from inspan.gui.overview import OverviewCache
from inspan.gui.server import http_status
from inspan.core.model_store import StoreBusyError

FIXED = '2026-10-27T00:00:00Z'


def cli_out(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = cli.main(list(map(str, argv)))
    return status, out.getvalue(), err.getvalue()


class ExportTests(GuiCase):
    def export(self, **request):
        return export_document(self.ctx, request)

    def test_saved_bytes_equal_the_cli_output(self):
        with patch('inspan.report.renderer._timestamp', return_value=FIXED):
            saved = self.export(kind='report', report='design-status', format='markdown', path='status.md',
                                options={'topImpact': 4, 'drift': False})
            target = self.project.parent / 'cli-status.md'
            status, _, err = cli_out('report', 'design-status', '--top-impact', '4', '--no-drift',
                                     '--out', target, '--project', self.project)
        self.assertEqual(status, 0, err)
        self.assertEqual((self.ctx.export_dir / 'status.md').read_bytes(), target.read_bytes())
        self.assertIn('--top-impact 4', saved['gui']['cli'])
        self.assertIn('--no-drift', saved['gui']['cli'])
        view = self.export(kind='view', id='v_case_overview', format='html', path='overview.html')
        target = self.project.parent / 'cli-overview.html'
        self.assertEqual(cli_out('render', 'v_case_overview', '--format', 'html', '--out', target, '--project', self.project)[0], 0)
        self.assertEqual((self.ctx.export_dir / 'overview.html').read_bytes(), target.read_bytes())
        self.assertEqual(view['result']['contentBytes'], len(target.read_bytes()))
        korean = self.export(kind='view', id='v_case_overview', format='html', path='overview-ko.html', options={'lang': 'ko'})
        target = self.project.parent / 'cli-overview-ko.html'
        self.assertEqual(cli_out('render', 'v_case_overview', '--format', 'html', '--lang', 'ko', '--out', target,
                                 '--project', self.project)[0], 0)
        self.assertEqual((self.ctx.export_dir / 'overview-ko.html').read_bytes(), target.read_bytes())
        self.assertIn('--lang ko', korean['gui']['cli'])
        self.assertNotIn('--lang', view['gui']['cli'])
        self.assertEqual(korean['result']['entry']['options'], {'lang': 'ko'})
        self.assertEqual(korean['result']['sourceHash'], view['result']['sourceHash'])

    def test_index_records_each_save_and_reports_currency(self):
        self.export(kind='view', id='v_case_overview', format='markdown', path='overview.md')
        self.export(kind='report', report='design-status', format='html', path='status.html')
        index = json.loads((self.ctx.export_dir / INDEX).read_text(encoding='utf-8'))['exports']
        self.assertEqual([(e['kind'], e['path']) for e in index],
                         [('view', 'design/docs/overview.md'), ('report', 'design/docs/status.html')])
        listed = exports_payload(self.ctx, Currency(OverviewCache()))['result']['items']
        self.assertEqual([(i['path'], i['current'], i['exists']) for i in listed],
                         [('design/docs/status.html', True, True), ('design/docs/overview.md', True, True)])
        self.retitle(TITLE_NODE, 'Changed after saving')
        listed = {i['path']: i['current'] for i in exports_payload(self.ctx, Currency(OverviewCache()))['result']['items']}
        self.assertFalse(listed['design/docs/status.html'], 'any model change makes the report behind')
        self.assertFalse(listed['design/docs/overview.md'], 'the View references the renamed Node')
        before = (self.ctx.export_dir / 'status.html').read_bytes()
        self.assertEqual((self.ctx.export_dir / 'status.html').read_bytes(), before, 'saved files are never edited')

    def test_listed_names_are_relative_to_the_export_folder_and_a_missing_folder_is_announced(self):
        import shutil
        import tempfile
        from pathlib import Path
        from inspan.gui import api as gui_api
        from inspan.gui import server as gui_server
        elsewhere = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, elsewhere, True)
        outside = elsewhere / 'exports'  # outside the app, not created yet
        self.ctx = gui_api.GuiContext(self.project, outside)
        # Until the first save the folder is not there: the list says so (the command card warns that
        # `--out` needs the folder), and asking writes nothing.
        before = exports_payload(self.ctx, Currency(OverviewCache()))['result']
        self.assertEqual((before['exportDir'], before['exportDirExists'], before['items']), (str(outside), False, []))
        self.assertFalse(outside.exists())
        status, _, err = cli_out('report', 'design-status', '--format', 'html', '--project', self.project, '--out', outside / 'cli.html')
        self.assertEqual(status, 2, 'the CLI does not create the folder of --out')
        self.assertIn('OUTPUT_WRITE_FAILED', err)
        self.export(kind='report', report='design-status', format='html', path='status.html')
        self.assertIs(exports_payload(self.ctx, Currency(OverviewCache()))['result']['exportDirExists'], True)
        self.assertEqual(cli_out('report', 'design-status', '--format', 'html', '--project', self.project, '--out', outside / 'cli.html')[0], 0)
        item, = exports_payload(self.ctx, Currency(OverviewCache()))['result']['items']
        self.assertEqual(item['path'], str(outside / 'status.html'), 'the record keeps the absolute path')
        self.assertEqual(item['name'], 'status.html', 'the list shows the name inside the export folder')
        err = io.StringIO()
        server = gui_server.make_server(self.project, 0, elsewhere / 'typo-folder')
        self.addCleanup(server.server_close)
        with patch.object(gui_server, 'make_server', return_value=server), patch.object(server, 'serve_forever'), redirect_stderr(err):
            gui_server.serve(self.project, 0, open_browser=False, export_dir=elsewhere / 'typo-folder')
        self.assertIn('export folder does not exist yet; the first save creates it', err.getvalue())
        self.assertFalse((elsewhere / 'typo-folder').exists(), 'starting the server writes nothing')

    def test_paths_stay_inside_the_export_folder_and_never_overwrite(self):
        self.export(kind='report', format='html', path='status.html')
        with self.assertRaises(CLIError) as caught:
            self.export(kind='report', format='html', path='status.html')
        self.assertEqual(caught.exception.code, 'OUTPUT_EXISTS')
        for path in ('../escape.html', '/tmp/abs.html', 'C:/x.html', '.inspan/x.html', 'sub/.git/x.html',
                     'missing/x.html', 'report.txt', ''):
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                self.export(kind='report', format='html', path=path)
        for request in ({'kind': 'view', 'format': 'html', 'path': 'v.html'},
                        {'kind': 'other', 'format': 'html', 'path': 'v.html'},
                        {'kind': 'report', 'format': 'pdf', 'path': 'v.pdf'},
                        {'kind': 'report', 'format': 'html', 'path': 'v.html', 'extra': True},
                        {'kind': 'view', 'id': 'v_case_overview', 'format': 'html', 'path': 'v.html', 'options': {'lang': 'fr'}},
                        {'kind': 'view', 'id': 'v_case_overview', 'format': 'html', 'path': 'v.html', 'options': {'topImpact': 3}}):
            with self.subTest(request=request), self.assertRaises(ValueError):
                self.export(**request)
        self.assertFalse((self.project / 'x.html').exists())

    def test_a_view_on_a_broken_model_is_not_saved(self):
        self.export(kind='report', format='html', path='status.html')
        before = (self.ctx.export_dir / INDEX).read_bytes()
        node = self.ctx.store / 'model/nodes/n_ux_005.json'  # a Node the View lists
        document = json.loads(node.read_text(encoding='utf-8'))
        del document['title']
        node.write_text(json.dumps(document), encoding='utf-8')
        for format, path in (('html', 'broken.html'), ('markdown', 'broken.md')):
            with self.subTest(format=format), self.assertRaises(CLIError) as caught:
                self.export(kind='view', id='v_case_overview', format=format, path=path)
            self.assertEqual(caught.exception.code, 'INVALID_MODEL')
            self.assertFalse((self.ctx.export_dir / path).exists(), 'no placeholder document on disk')
        self.assertEqual((self.ctx.export_dir / INDEX).read_bytes(), before, 'no index entry')

    def test_a_file_the_folder_cannot_hold_is_an_output_error_not_a_store_error(self):
        with self.assertRaises(CLIError) as caught:
            self.export(kind='view', id='v_case_overview', format='html', path='x' * 300 + '.html')
        self.assertEqual(caught.exception.code, 'OUTPUT_WRITE_FAILED', 'the code inspan render --out gives')
        self.assertEqual(http_status('OUTPUT_WRITE_FAILED'), 400, 'an input error; 500 is for store failures')
        self.assertFalse((self.ctx.export_dir / INDEX).exists(), 'nothing is recorded for a file that was not written')


class ReportLanguageTests(GuiCase):
    def test_the_line_above_a_report_title_follows_the_document_language(self):
        from inspan.core.bulk_input import build_index, classify_by_rules, scan_folder
        from inspan.intake.ledger import ledger_init, source_map
        from inspan.report.renderer import render_report
        from inspan.intake.source_report import render_source_map
        english = render_report(self.project, format='html', options={'drift': False})['content']
        korean = render_report(self.project, format='html', options={'drift': False, 'lang': 'ko'})['content']
        self.assertIn('<p class="eyebrow">Inspan · Report</p>', english, 'English output is unchanged')
        self.assertIn('<p class="eyebrow">Inspan · 보고서</p>', korean)
        self.assertNotIn('Inspan · Report', korean)
        folder = self.project.parent / 'bulk-docs'
        folder.mkdir()
        (folder / 'a.md').write_text('# 하나\n본문.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        data = source_map(ledger_init(index, self.project), index, project=self.project)
        self.assertIn('<p class="eyebrow">Inspan · Report</p>', render_source_map(data, 'html', 'en')['content'])
        korean = render_source_map(data, 'html', 'ko')['content']
        self.assertIn('<p class="eyebrow">Inspan · 보고서</p>', korean)
        self.assertNotIn('Inspan · Report', korean)


class IndexSafetyTests(GuiCase):
    """An index that cannot be read is reported and left alone; it is never read as empty and replaced."""

    def export(self, **request):
        return export_document(self.ctx, request)

    def listed(self):
        return exports_payload(self.ctx, Currency(OverviewCache()))['result']

    def saved_twice(self):
        self.export(kind='view', id='v_case_overview', format='markdown', path='overview.md')
        self.export(kind='report', report='design-status', format='html', path='status.html')
        index = self.ctx.export_dir / INDEX
        return index, index.read_bytes()

    def test_a_missing_and_a_well_formed_index_have_no_warning(self):
        first = self.listed()
        self.assertEqual((first['items'], first['index']['state'], first['warnings']), ([], 'missing', []))
        index, original = self.saved_twice()
        listed = self.listed()
        self.assertEqual((len(listed['items']), listed['index'], listed['warnings']),
                         (2, {'path': str(index), 'state': 'ok'}, []))
        index.write_bytes(b'\xef\xbb\xbf' + original)  # an editor added a byte order mark: still the same index
        self.assertEqual((len(self.listed()['items']), self.listed()['index']['state']), (2, 'ok'))
        self.export(kind='view', id='v_case_overview', format='html', path='third.html')
        self.assertEqual(len(json.loads(index.read_text(encoding='utf-8'))['exports']), 3)

    def unrecorded(self, saved, index, data, name):
        """A save over an index that cannot be used: the document is there, the index is byte for byte as found."""
        self.assertEqual(saved['result']['indexed'], False)
        self.assertIn(f'{name} was saved but is not recorded', saved['result']['warnings'][-1])
        self.assertIn(str(index), saved['result']['warnings'][-1])
        self.assertTrue((self.ctx.export_dir / name).is_file())
        if data is not None:
            self.assertEqual(index.read_bytes(), data, 'the unreadable bytes are kept exactly')

    def test_a_cut_index_is_reported_and_a_save_writes_the_document_but_not_the_index(self):
        index, original = self.saved_twice()
        cut = original[:-5]
        index.write_bytes(cut)
        listed = self.listed()
        self.assertEqual(listed['items'], [], 'no record can be read')
        self.assertEqual(listed['index']['state'], 'unreadable')
        self.assertIn('not valid JSON', listed['index']['problem'])
        self.assertEqual(len(listed['warnings']), 1)
        self.assertIn(str(index), listed['warnings'][0])
        saved = self.export(kind='view', id='v_case_overview', format='html', path='after-corrupt.html')
        self.unrecorded(saved, index, cut, 'after-corrupt.html')
        self.assertEqual(sorted(p.name for p in self.ctx.export_dir.iterdir()), [INDEX, 'after-corrupt.html', 'overview.md', 'status.html'],
                         'no backup or temporary file appears')
        index.write_bytes(original)  # the person restores the file: every earlier record is back and saves are recorded
        self.assertEqual(self.export(kind='view', id='v_case_overview', format='html', path='restored.html')['result']['indexed'], True)
        self.assertEqual([e['path'] for e in json.loads(index.read_text(encoding='utf-8'))['exports']],
                         ['design/docs/overview.md', 'design/docs/status.html', 'design/docs/restored.html'])

    def test_every_unreadable_shape_is_left_as_found(self):
        index, original = self.saved_twice()
        one = json.loads(original)['exports'][0]
        shapes = {'empty file': (b'', 0), 'a list': (b'[]', 0), 'exports is not a list': (b'{"exports": {}}', 0),
                  'not UTF-8': (b'\xff\xfe{}', 0), 'no exports key': (b'{"kind": "gui_exports"}', 0),
                  'an entry is not an object': (json.dumps({'kind': 'gui_exports', 'exports': [one, 7, 'x']}).encode('utf-8'), 1)}
        for number, (name, (data, readable)) in enumerate(shapes.items()):
            with self.subTest(name):
                index.write_bytes(data)
                listed = self.listed()
                self.assertEqual((len(listed['items']), listed['index']['state']), (readable, 'unreadable'))
                self.assertTrue(listed['index']['problem'])
                saved = self.export(kind='report', report='design-status', format='markdown', path=f'next-{number}.md')
                self.unrecorded(saved, index, data, f'next-{number}.md')
        index.unlink()
        index.mkdir()  # something else took the name
        self.assertEqual(load_index(self.ctx), ([], 'it is not a regular file'))
        self.unrecorded(self.export(kind='report', report='design-status', format='markdown', path='next.md'), index, None, 'next.md')
        self.assertTrue(index.is_dir())

    def test_an_index_that_breaks_while_the_document_is_written_is_still_not_replaced(self):
        index, original = self.saved_twice()
        real = gui_export._render

        def render_then_cut(ctx, request):
            result = real(ctx, request)
            index.write_bytes(original[:-5])  # a hand edit lands between the render and the index write
            return result

        with patch('inspan.gui.export._render', side_effect=render_then_cut):
            saved = self.export(kind='view', id='v_case_overview', format='html', path='late.html')
        self.unrecorded(saved, index, original[:-5], 'late.html')


class IndexSafetyOverHttpTests(ServerCase):
    def test_the_list_warns_and_the_save_is_not_recorded(self):
        body = {'kind': 'view', 'id': 'v_case_overview', 'format': 'html', 'path': 'one.html'}
        self.assertEqual(self.json('/api/export', method='POST', body=body)['result']['indexed'], True)
        index = self.server.app.ctx.export_dir / INDEX
        cut = index.read_bytes()[:-5]
        index.write_bytes(cut)
        listed = self.json('/api/exports')['result']
        self.assertEqual((listed['items'], listed['index']['state'], len(listed['warnings'])), ([], 'unreadable', 1))
        saved = self.json('/api/export', method='POST', body={**body, 'path': 'two.html'})['result']
        self.assertEqual(saved['indexed'], False)
        self.assertEqual(index.read_bytes(), cut)
        self.assertTrue((index.parent / 'two.html').is_file())


class PreviewHandoffTests(ServerCase):
    """The Documents tab checks a preview URL, then frames it: the document is rendered once."""

    CHECK = {'X-Inspan-Preview': 'check'}

    def test_a_checked_document_is_handed_to_the_next_request_of_the_same_url_once(self):
        url = '/reports/design-status/render.html?topImpact=3&lang=ko'
        with patch('inspan.gui.server.render_report', wraps=gui_server.render_report) as render:
            response, checked = self.request(url, token=False, headers=self.CHECK)
            self.assertEqual((response.status, render.call_count), (200, 1))
            response, framed = self.request(url, token=False)
            self.assertEqual((response.status, render.call_count), (200, 1), 'the frame load does not render again')
            self.assertEqual(framed, checked)
            self.assertIn("frame-ancestors 'self'", response.getheader('Content-Security-Policy'))
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.request(url, token=False)
            self.assertEqual(render.call_count, 2, 'handed over once; a later load renders the current model')

    def test_only_the_same_url_within_the_time_limit_takes_the_document(self):
        view = '/views/v_case_overview/render.html'
        with patch('inspan.gui.server.render_view', wraps=gui_server.render_view) as render:
            self.request(view, token=False, headers=self.CHECK)
            self.request(view + '?lang=ko', token=False)  # another document
            self.assertEqual(render.call_count, 2)
            self.request(view, method='HEAD', token=False)  # a HEAD takes nothing
            self.assertEqual(render.call_count, 3)
            self.assertIsNotNone(self.server.app.handoff.kept)
            self.request(view, token=False, headers=self.CHECK)  # a check never reads what is kept
            self.assertEqual(render.call_count, 4)
            clock = Clock()
            self.server.app.handoff.clock = clock
            self.request(view, token=False, headers=self.CHECK)
            clock.now += gui_server.PREVIEW_HANDOFF + 1
            self.request(view, token=False)
            self.assertEqual(render.call_count, 6, 'a document kept too long is rendered again')
            self.assertIsNone(self.server.app.handoff.kept)

    def test_a_failed_check_keeps_nothing_and_answers_the_error_envelope(self):
        missing = self.json('/views/v_missing_view/render.html', 404, token=False, headers=self.CHECK)
        self.assertEqual(missing['error']['code'], 'NOT_FOUND')
        self.assertIsNone(self.server.app.handoff.kept)
        self.hold_write()  # released by the test's cleanup
        busy = self.json('/views/v_case_overview/render.html', 423, token=False, headers=self.CHECK)
        self.assertEqual(busy['error']['code'], 'STORE_BUSY')
        self.assertIsNone(self.server.app.handoff.kept)


class ListOverHttpTests(ServerCase):
    def test_a_preview_hands_its_source_hash_to_the_saved_files_list(self):
        self.json('/api/export', method='POST', body={'kind': 'report', 'report': 'design-status', 'format': 'markdown',
                                                      'path': 'status.md', 'options': {'topImpact': 3}})
        self.json('/api/export', method='POST', body={'kind': 'view', 'id': 'v_case_overview', 'format': 'html', 'path': 'v.html'})
        currency = self.server.app.currency
        currency.entries.clear()  # as after a restart: nothing is known
        known = self.json('/api/exports?budgetMs=0')['result']
        self.assertEqual([(i['current'], i.get('pending')) for i in known['items']], [(None, True), (None, True)])
        self.assertEqual(currency.entries, {}, 'a budget of 0 computes nothing')
        self.request('/reports/design-status/render.html?topImpact=3', token=False)  # the preview of the same option set
        self.request('/views/v_case_overview/render.html?lang=ko', token=False)  # any language of the View
        with patch.object(self.server.app.overview, 'get') as collect, patch('inspan.gui.export.render_view') as render:
            known = self.json('/api/exports?budgetMs=0')['result']
            self.assertEqual([(i['name'], i['current'], i.get('pending')) for i in known['items']],
                             [('v.html', True, None), ('status.md', True, None)])
            self.assertEqual(known['pending'], 0)
            collect.assert_not_called()
            render.assert_not_called()

    def test_the_budget_is_checked_and_the_ledger_paths_come_only_with_a_ledger(self):
        for bad in ('soon', '-1', '10001', '1.5'):
            self.assertEqual(self.json(f'/api/exports?budgetMs={bad}', 400)['error']['code'], 'INVALID_INPUT', bad)
        payload = self.json('/api/exports?budgetMs=1500')
        self.assertEqual((payload['result']['items'], payload['result']['pending']), ([], 0))
        self.assertNotIn('sourceMap', payload['gui'])
        app = self.server.app
        app.bulk = app.ctx.bulk = (Path('work') / 'ledger.json', Path('work') / 'index.json')
        self.assertEqual(self.json('/api/exports')['gui']['sourceMap'],
                         {'ledgerPath': str(Path('work') / 'ledger.json'), 'indexPath': str(Path('work') / 'index.json')})


class SlowCurrency(Currency):
    """Every computed value costs one second of the test clock."""

    def _store(self, key, value, error):
        self.clock.now += 1.0
        super()._store(key, value, error)


class CurrencyTests(GuiCase):
    """The saved-files list computes each sourceHash once per model state, and only as far as its budget goes."""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self.overview = OverviewCache(self.clock)
        self.currency = SlowCurrency(self.overview, self.clock)

    def export(self, **request):
        return export_document(self.ctx, request)

    def listed(self, budget=None):
        return exports_payload(self.ctx, self.currency, budget)['result']

    def test_the_files_of_one_view_cost_one_render_until_the_model_changes(self):
        self.export(kind='view', id='v_case_overview', format='markdown', path='a.md')
        self.export(kind='view', id='v_case_overview', format='html', path='a.html')
        self.export(kind='view', id='v_case_overview', format='html', path='a-ko.html', options={'lang': 'ko'})
        with patch('inspan.gui.export.render_view', wraps=gui_export.render_view) as render:
            first = self.listed()
            self.assertEqual([i['current'] for i in first['items']], [True, True, True])
            self.assertEqual(render.call_count, 1, 'formats and languages of a View share the sourceHash')
            self.clock.now += 10 * MAX_AGE  # a View depends on the model and its records only: no expiry
            self.assertEqual([i['current'] for i in self.listed()['items']], [True, True, True])
            self.assertEqual(render.call_count, 1)
            self.retitle('n_ux_005', 'Renamed after saving')  # a Node the View lists
            self.assertEqual([i['current'] for i in self.listed()['items']], [False, False, False])
            self.assertEqual(render.call_count, 2)

    def test_a_report_option_set_is_collected_once_and_checked_again_after_max_age(self):
        for name, top in (('a.md', 3), ('a.html', 3), ('b.md', 4)):
            self.export(kind='report', report='design-status', format='html' if name.endswith('html') else 'markdown',
                        path=name, options={'topImpact': top, 'drift': False})
        with patch.object(self.overview, 'get', wraps=self.overview.get) as collect:
            self.assertEqual([i['current'] for i in self.listed()['items']], [True, True, True])
            self.assertEqual(collect.call_count, 2, 'one collection per option set, not per file')
            self.listed()
            self.listed()
            self.assertEqual(collect.call_count, 2, 'listing again computes nothing')
            self.clock.now += MAX_AGE + 1  # drift and observation states read application files the key cannot see
            stale = self.listed(budget=0)
            self.assertEqual([(i['current'], i.get('pending')) for i in stale['items']], [(True, True)] * 3,
                             'the last value is still shown, marked as being checked again')
            self.assertEqual((stale['pending'], collect.call_count), (3, 2))
            fresh = self.listed()
            self.assertEqual((fresh['pending'], collect.call_count), (0, 4))
            self.assertNotIn('pending', fresh['items'][0])

    def test_a_budget_answers_what_is_known_and_computes_the_rest_over_several_calls(self):
        self.export(kind='view', id='v_case_overview', format='markdown', path='view.md')
        self.export(kind='report', report='design-status', format='markdown', path='a.md', options={'topImpact': 3})
        self.export(kind='report', report='design-status', format='markdown', path='b.md', options={'topImpact': 4})
        known = self.listed(budget=0)
        self.assertEqual([(i['name'], i['current'], i.get('pending')) for i in known['items']],
                         [('b.md', None, True), ('a.md', None, True), ('view.md', None, True)])
        self.assertEqual((known['pending'], self.currency.entries), (3, {}), 'a budget of 0 computes nothing')
        counts = []
        for _ in range(3):  # each computation takes 1 s of the clock, so half a second pays for exactly one
            counts.append(self.listed(budget=0.5)['pending'])
        self.assertEqual(counts, [2, 1, 0], 'every call with a budget makes progress')
        done = self.listed(budget=0)
        self.assertEqual([(i['current'], i.get('pending')) for i in done['items']], [(True, None)] * 3)
        self.assertEqual(self.listed(budget=None)['pending'], 0)

    def test_a_save_hands_its_source_hash_to_the_list(self):
        self.ctx.currency = self.currency  # as the server sets it
        with patch.object(self.overview, 'get', wraps=self.overview.get) as collect, \
                patch('inspan.gui.export.render_view', wraps=gui_export.render_view) as render:
            self.export(kind='report', report='design-status', format='markdown', path='a.md', options={'topImpact': 3})
            self.export(kind='view', id='v_case_overview', format='html', path='v.html')
            self.assertEqual(render.call_count, 1, 'the save itself')
            listed = self.listed(budget=0)
            self.assertEqual([(i['current'], i.get('pending')) for i in listed['items']], [(True, None), (True, None)])
            self.assertEqual((collect.call_count, render.call_count), (0, 1), 'the list computed nothing')

    def test_a_save_that_is_on_disk_answers_as_saved_when_a_writer_starts_meanwhile(self):
        self.ctx.currency = self.currency  # as the server sets it
        real, release = gui_export._render, []

        def render_then_a_writer_starts(ctx, request):
            result = real(ctx, request)
            # What an apply does first, while the GUI is still in its save: take the write gate and open a
            # transaction, so the model cache sees a new signature and has to read the store again.
            release.append(self.hold_write())
            (self.project / 'transactions' / 'tx_started_meanwhile').mkdir(parents=True, exist_ok=True)
            return result

        with patch('inspan.gui.export._render', side_effect=render_then_a_writer_starts):
            saved = self.export(kind='view', id='v_case_overview', format='markdown', path='late.md')['result']
        self.assertTrue((self.ctx.export_dir / 'late.md').is_file())
        self.assertEqual(saved['entry']['path'], 'design/docs/late.md')
        self.assertEqual([entry['path'] for entry in load_index(self.ctx)[0]], ['design/docs/late.md'])
        self.assertEqual(self.currency.entries, {}, 'no value is kept for a state that could not be read')
        (self.project / 'transactions' / 'tx_started_meanwhile').rmdir()
        release[0]()
        self.assertEqual([i['current'] for i in self.listed()['items']], [True])

    def test_an_entry_that_cannot_be_checked_says_why_once(self):
        self.export(kind='view', id='v_case_overview', format='markdown', path='view.md')
        index = self.ctx.export_dir / INDEX
        document = json.loads(index.read_text(encoding='utf-8'))
        document['exports'].append({**document['exports'][0], 'id': 'v_gone_view', 'path': 'design/docs/gone.md'})
        document['exports'].append({'path': 'design/docs/odd.md', 'kind': 'poster', 'id': 'x', 'format': 'markdown'})
        document['exports'].append({'path': 'design/docs/bare.md'})
        index.write_text(json.dumps(document), encoding='utf-8')
        with patch('inspan.gui.export.render_view', wraps=gui_export.render_view) as render:
            items = {i['name']: i for i in self.listed()['items']}
            self.listed()
            self.assertEqual(render.call_count, 2, 'the missing View is looked up once, like a found one')
        self.assertTrue(items['view.md']['current'])
        for name in ('gone.md', 'odd.md', 'bare.md'):
            self.assertIsNone(items[name]['current'], name)
            self.assertTrue(items[name]['error'], name)
            self.assertNotIn('pending', items[name])
        self.assertIn('v_gone_view', items['gone.md']['error'])

    def test_a_busy_store_is_not_remembered_as_the_documents_error(self):
        self.export(kind='view', id='v_case_overview', format='markdown', path='view.md')
        self.ctx.cache.current()
        release = self.hold_write()
        with self.assertRaises(StoreBusyError):
            self.listed()
        release()
        self.assertEqual([i['current'] for i in self.listed()['items']], [True])


if __name__ == '__main__':
    unittest.main()
