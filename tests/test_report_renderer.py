"""design-status report: Core figures in both formats, one snapshot, escaped text, and the same CLI file rules."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import re
import subprocess
import unittest

from test_cli import CLI
from test_gui_api import GuiCase, TITLE_NODE
from inspan.core.query import ModelQuery
from inspan.report.design_quality import inspect_quality
from inspan.core.model_store import RecoveryRequiredError, StoreBusyError, snapshot_hash, read_snapshot
from inspan.report.renderer import SUMMARY_NODES, render_report
from inspan.code.test_runs import record_test_run

FIXED = '2026-10-27T00:00:00Z'
HEADINGS = ['개요', '전체 다이어그램', '레이어 구성', '관계 상태', '변경 파급 범위', '설계 품질', '구현 연결',
            '테스트 근거', '최근 변경', '남은 일', '확인되지 않은 것']
EN_HEADINGS = ['Overview', 'Diagram', 'Layers', 'Relations', 'Impact reach', 'Design quality', 'Code links',
               'Test evidence', 'Recent changes', 'Open items', 'Not verified']


def sections(markdown):
    return re.findall(r'^## \d+\. (.+)$', markdown, re.M)


def table_cells(markdown, label):
    """Cells of the two-column kv row whose first cell is `label` (labels are escaped)."""
    for line in markdown.splitlines():
        cells = [c.strip() for c in re.split(r'(?<!\\)\|', line)[1:-1]]
        if len(cells) == 2 and cells[0].replace('\\', '') == label:
            return cells[1].replace('\\', '')
    raise AssertionError(f'row not found: {label}')


class ReportTests(GuiCase):
    def render(self, format='markdown', **options):
        """Korean unless a test asks otherwise: the figure checks below read the Korean labels."""
        return render_report(self.project, format=format, options={'lang': 'ko', **options}, generated_at=FIXED)

    def test_english_is_the_default_and_languages_share_figures(self):
        english = render_report(self.project, generated_at=FIXED)
        self.assertEqual(english['options']['lang'], 'en')
        self.assertEqual(sections(english['content']), EN_HEADINGS)
        from inspan.report.text import TEXT
        self.assertEqual(set(TEXT['en']), set(TEXT['ko']), 'both languages define every word')
        self.assertIsNone(re.search('[가-힣]', repr(TEXT['en'])), 'English words hold no Korean (model text may)')
        self.assertIn('Design status report', english['content'])
        korean = self.render()
        self.assertEqual(korean['options']['lang'], 'ko')
        self.assertNotEqual(english['sourceHash'], korean['sourceHash'], 'the language is part of the document')
        figures = lambda content: re.findall(r'\| (\d+) \|', content)
        self.assertEqual(figures(english['content']), figures(korean['content']))
        page = render_report(self.project, format='html', generated_at=FIXED)['content']
        self.assertIn('<html lang="en">', page)
        self.assertIn('<html lang="ko">', self.render('html')['content'])
        with self.assertRaises(ValueError):
            render_report(self.project, options={'lang': 'fr'})

    def test_unit_check_line_and_missing_unit_rows_name_the_unit(self):
        from test_artifact_model import binding, create_op
        self.app_file('src/limits.py', b'MAX_TITLE = 160\n')
        op = create_op('src/limits.py', [{**binding('n_feat_012'), 'unitId': 'tmp:gone'}])
        op['artifact']['units'] = [{'tempId': 'tmp:gone', 'kind': 'symbol', 'name': 'LIMIT'}]
        self.commit_ops([op], 'limits')
        korean = self.render()['content']
        self.assertIn('못 찾음 1', table_cells(korean, '단위 확인 (소스 스캔)'))
        self.assertIn('symbol LIMIT', korean, 'the drift row names the missing unit')
        english = render_report(self.project, generated_at=FIXED)['content']
        self.assertIn('1 missing', table_cells(english, 'Unit check (source scan)'))
        off = render_report(self.project, options={'drift': False}, generated_at=FIXED)['content']
        self.assertEqual(table_cells(off, 'Unit check (source scan)'), 'not checked (disabled by option)')

    def test_sections_and_figures_match_core_in_both_formats(self):
        markdown, page = self.render(), self.render('html')
        self.assertEqual(sections(markdown['content']), HEADINGS)
        self.assertEqual(re.findall(r'<h2>\d+\. ([^<]+)</h2>', page['content']), HEADINGS)
        self.assertEqual(markdown['sourceHash'], page['sourceHash'])
        query = ModelQuery(self.project)
        counts = f'{len(query.nodes)} / {len(query.edges)} / {len(query.views)} / {len(query.artifacts)}'
        self.assertEqual(table_cells(markdown['content'], 'Node / Edge / View / Artifact'), counts)
        self.assertIn(f'<td>Node / Edge / View / Artifact</td><td>{counts}</td>', page['content'])
        self.assertEqual(markdown['snapshotHash'], snapshot_hash(read_snapshot(self.project)))
        quality = inspect_quality(self.project)
        warnings = sum(f['severity'] == 'warning' for f in quality['findings'])
        self.assertEqual(table_cells(markdown['content'], 'warning'), str(warnings))
        top = max(len(query.impact(nid)) for nid in query.nodes)
        self.assertRegex(markdown['content'], rf'\| {top} \| \d+ \|')
        self.assertIn('`session_reported`', markdown['content'])
        self.assertEqual(markdown['validation'], {'structural': 'passed', 'semantic': 'unverified',
                                                  'implementation': 'unverified'})

    def test_source_hash_follows_any_change_and_options(self):
        before = self.render()['sourceHash']
        self.assertEqual(self.render()['sourceHash'], before, 'generation time is not part of the hash')
        self.assertNotEqual(self.render(topImpact=3)['sourceHash'], before)
        self.retitle('n_dom_002', 'Unrelated domain rename')
        self.assertNotEqual(self.render()['sourceHash'], before)

    def test_a_project_that_is_not_managed_keeps_the_source_hash_of_its_saved_reports(self):
        # `coverage` is off there and the document leaves it out: the hash reads the data as it was before the
        # category existed, so the GUI does not call every saved report behind after an upgrade.
        from copy import deepcopy
        from inspan.report.design_overview import collect
        from inspan.core.model_store import document_hash, project_access
        from inspan.report.renderer import parse_options, report_identity
        opts, diagram, lang = parse_options('design-status', {})
        with project_access(self.project, mode='read') as root:
            data = collect(root, read_snapshot(root), opts, with_open_items=True)
        self.assertEqual(data['openItems']['categories']['coverage'], {'status': 'off', 'items': []})
        self.assertEqual(data['openItems']['counts']['coverage'], 0)
        before = deepcopy(data)
        # `rules` is off too without content.checks; every category that is off is left out the same way.
        self.assertEqual(data['openItems']['categories']['rules'], {'status': 'off', 'items': []})
        for name, value in data['openItems']['categories'].items():
            if value['status'] == 'off':
                del before['openItems']['categories'][name], before['openItems']['counts'][name]
        edges = list(ModelQuery(self.project).edges.values())
        source_hash, mode = report_identity('design-status', opts, diagram, data, edges, lang)[:2]
        self.assertEqual(source_hash, document_hash({'report': 'design-status', 'data': before,
                                                     'options': {**opts, 'diagram': mode, 'lang': lang}}))
        self.assertEqual(render_report(self.project, generated_at=FIXED)['sourceHash'], source_hash)
        # A managed project's coverage is part of the document, and of its hash.
        managed = deepcopy(data)
        managed['openItems']['categories']['coverage'] = {'status': 'checked', 'items': []}
        self.assertNotEqual(report_identity('design-status', opts, diagram, managed, edges, lang)[0], source_hash)

    def test_model_text_is_escaped(self):
        self.retitle(TITLE_NODE, '<script>alert(1)</script> | # [x](y)')
        page = self.render('html')['content']
        self.assertNotIn('<script>', page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)
        markdown = self.render()['content']
        row = next(line for line in markdown.splitlines() if 'alert' in line and line.startswith('| <a id='))
        self.assertEqual(len(re.split(r'(?<!\\)\|', row)) - 2, 6, row)
        self.assertNotIn('<script>', markdown)
        mermaid = re.search(r'```mermaid\n(.*?)```', markdown, re.S).group(1)
        self.assertIn('#lt;script#gt;', mermaid)

    def test_diagrams_share_coordinates_and_hold_no_color_literals(self):
        query = ModelQuery(self.project)
        page = self.render('html')
        svg = re.search(r'<svg.*?</svg>', page['content'], re.S).group(0)
        self.assertEqual(svg.count('<a href="#node-'), len(query.nodes))
        self.assertIsNone(re.search(r'#[0-9a-fA-F]{6}\b', svg))
        for nid in query.nodes:
            self.assertIn(f'id="node-{nid}"', page['content'])
        mermaid = re.search(r'```mermaid\n(.*?)```', self.render()['content'], re.S).group(1).splitlines()
        self.assertEqual(sum(1 for line in mermaid if line.startswith('    n_')), len(query.nodes))
        self.assertEqual(sum(1 for line in mermaid if re.match(r'  n_\S+ (-->|==>|-\.->|---)', line)), len(query.edges))
        summary = self.render('html', diagram='summary')
        self.assertEqual(summary['options']['diagram'], 'summary')
        self.assertNotIn('<a href="#node-', re.search(r'<svg.*?</svg>', summary['content'], re.S).group(0))
        self.assertIn('diagram: none', self.render(diagram='none')['content'])
        self.assertEqual(page['options']['diagram'], 'full')
        self.assertGreater(SUMMARY_NODES, len(query.nodes))

    def test_pipes_in_code_cells_stay_in_their_cell(self):
        from test_gui_api import run_report
        report = dict(run_report(self.tests), finishedAt='2026-10-27T10:00:05Z')
        report['command'] = {'argv': ['pytest', '-k', 'add or (edit|remove)'], 'cwd': '.'}
        record_test_run(self.project, report)
        markdown = self.render()['content']
        row = next(line for line in markdown.splitlines() if 'add or' in line)
        self.assertIn('`pytest -k add or (edit\\|remove)`', row)
        self.assertEqual(len(re.split(r'(?<!\\)\|', row)) - 2, 6, row)

    def test_auto_diagram_switches_to_the_summary_above_the_readable_size(self):
        """A full diagram is drawn only while it stays readable (SUMMARY_NODES); above that `auto` draws the layer summary."""
        import sys, tempfile
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from synthetic_graph import make_snapshot, write_store
        for size, expected in ((SUMMARY_NODES, 'full'), (SUMMARY_NODES + 1, 'summary')):
            with tempfile.TemporaryDirectory() as directory, self.subTest(size=size):
                store = write_store(directory, make_snapshot(size, 'chain'))
                result = render_report(store, format='html', options={'drift': False}, generated_at=FIXED)
                self.assertEqual(result['options']['diagram'], expected)
                svg = re.search(r'<svg.*?</svg>', result['content'], re.S).group(0)
                self.assertEqual(svg.count('<a href="#node-'), size if expected == 'full' else 0)

    def test_diagram_connectors_are_right_angled(self):
        """Both diagrams draw connectors as level and vertical runs with rounded corners: no curve or diagonal."""
        for mode in ('full', 'summary'):
            svg = re.search(r'<svg.*?</svg>', self.render('html', diagram=mode)['content'], re.S).group(0)
            paths = re.findall(r'<path class="e [^"]*"(?: style="[^"]*")? d="([^"]+)"', svg)
            self.assertTrue(paths, mode)
            for d in paths:
                self.assertNotRegex(d, r'[CSA]', (mode, d))
                points = [tuple(map(float, p)) for p in re.findall(r'[ML]([-0-9.]+) ([-0-9.]+)', d)]
                self.assertTrue(points, d)

    def test_the_summary_caption_names_the_gui_tab_that_shows_the_connections_of_a_node(self):
        """The summary leaves the Nodes out and says where they are: the GUI's first tab, by the name the GUI gives it."""
        static = Path(__file__).resolve().parents[1] / 'src/inspan/gui/static'
        count = len(ModelQuery(self.project).nodes)
        for lang, said in (('en', '{count} Nodes summarized; see the connections of each Node in the GUI {tab} tab.'),
                           ('ko', 'Node {count}개는 축약됨, Node별 연결은 GUI {tab} 탭에서 봅니다.')):
            tab = re.search(r"\n  views: \{ focus: '([^']+)',", (static / f'strings.{lang}.mjs').read_text(encoding='utf-8')).group(1)
            for format in ('markdown', 'html'):
                content = render_report(self.project, format=format, options={'lang': lang, 'diagram': 'summary'}, generated_at=FIXED)['content']
                self.assertIn(said.format(count=count, tab=tab), content, (lang, format))

    def test_open_items_section_lists_what_open_items_lists(self):
        """Section 10 shows `inspan open-items` of the same snapshot: its counts, every item and its next command."""
        from inspan.report.open_items import open_items
        self.retitle('n_dom_002', 'Domain rename with candidates')  # a committed change with impact candidates
        found = open_items(self.project)
        self.assertGreater(found['counts']['unreviewed'], 0)
        english = render_report(self.project, generated_at=FIXED)['content']
        body = english.split('## 10. Open items', 1)[1].split('## 11.', 1)[0]
        self.assertEqual(table_cells(body, 'Impact candidates without a review'), str(found['counts']['unreviewed']))
        self.assertEqual(table_cells(body, 'Suggested Edges'), str(found['counts']['edges']))
        self.assertEqual(table_cells(body, 'Total'), str(found['counts']['total']))
        for name in ('unreviewed', 'edges'):
            for item in found['categories'][name]['items']:
                self.assertIn(f"`{item['next']}`", body)
        self.assertIn('inspan open-items --fail-on any', body)
        korean = self.render()['content']
        self.assertIn('## 10. 남은 일', korean)
        self.assertEqual(table_cells(korean.split('## 10. 남은 일', 1)[1], '검토 기록이 없는 영향 후보'),
                         str(found['counts']['unreviewed']))
        off = render_report(self.project, options={'drift': False}, generated_at=FIXED)['content']
        self.assertEqual(table_cells(off.split('## 10. Open items', 1)[1],
                                     'Recent ChangeSets with an incomplete implementation check'), 'not checked (DISABLED)')

    def test_markdown_has_a_diagram_legend(self):
        self.assertIn('범례: `-->` depends\\_on, `==>` implements', self.render()['content'])

    def test_options_are_checked(self):
        for options in ({'topImpact': 0}, {'recentChanges': 101}, {'diagram': 'huge'}, {'drift': 'yes'}, {'extra': 1}):
            with self.assertRaises(ValueError):
                self.render(**options)
        with self.assertRaises(ValueError):
            render_report(self.project, kind='impact')

    def test_lock_and_recovery_gates(self):
        release = self.hold_write()
        with self.assertRaises(StoreBusyError):
            self.render()
        release()
        self.pending_journal()
        with self.assertRaises(RecoveryRequiredError):
            self.render()

    def test_cli_out_follows_render_rules(self):
        out = self.project.parent / 'status.md'
        run = lambda *args: subprocess.run([*CLI, 'report', 'design-status', *args, '--project', str(self.project)],
                                           capture_output=True, text=True, encoding='utf-8', timeout=120)
        done = run('--out', str(out), '--top-impact', '3', '--no-drift')
        self.assertEqual(done.returncode, 0, done.stderr)
        meta = json.loads(done.stdout)
        self.assertTrue(meta['contentOmitted'])
        self.assertEqual(meta['contentBytes'], len(out.read_bytes()))
        self.assertEqual(meta['options'], {'topImpact': 3, 'recentChanges': 20, 'drift': False, 'diagram': 'full', 'lang': 'en'})
        self.assertEqual(sections(out.read_text(encoding='utf-8')), EN_HEADINGS)
        korean = self.project.parent / 'status.ko.md'
        self.assertEqual(run('--lang', 'ko', '--out', str(korean)).returncode, 0)
        self.assertEqual(sections(korean.read_text(encoding='utf-8')), HEADINGS)
        again = run('--out', str(out))
        self.assertEqual((again.returncode, json.loads(again.stderr)['error']['code']), (2, 'OUTPUT_WRITE_FAILED'))
        managed = run('--out', str(self.project / 'status.md'))
        self.assertEqual(managed.returncode, 2)
        self.assertFalse((self.project / 'status.md').exists())
        html = run('--format', 'html')
        self.assertEqual(html.returncode, 0, html.stderr)
        self.assertTrue(json.loads(html.stdout)['content'].startswith('<!doctype html>'))


if __name__ == '__main__':
    unittest.main()
