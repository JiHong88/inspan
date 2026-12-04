"""Rendering is a checked snapshot, never a second editable design model."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import html
from html.parser import HTMLParser
import json
import re
import subprocess
import sys

from test_view_transactions import ViewProjectCase
from test_apply_engine import ROOT
from inspan.core.apply_engine import prepare_apply, recover_transaction
from inspan.core.model_store import RecoveryRequiredError, project_lock
from inspan.report.tokens import layer_names
from inspan.report.view_renderer import LANGUAGES, TEXT, html_content, humanize, markdown_content, markdown_text, render_view


class Tags(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.tags = []
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


class ViewRendererTests(ViewProjectCase):
    def test_formats_preserve_view_order_and_all_project_bytes(self):
        before = {p: p.read_bytes() for p in self.project.rglob('*') if p.is_file()}
        for format in ('markdown', 'html'):
            result = render_view(self.project, 'v_overview', format)
            content = result['content']
            self.assertLess(content.index('Intent'), content.index('Requirements'))
            self.assertLess(content.index('node-n_foundation'), content.index('node-n_product'))
            self.assertNotIn('n_unrelated', content)
            self.assertEqual(result['validation']['semantic'], 'unverified')
            self.assertEqual(result['validation']['implementation'], 'unverified')
            self.assertEqual(result, render_view(self.project, 'v_overview', format))
        self.assertEqual(before, {p: p.read_bytes() for p in self.project.rglob('*') if p.is_file()})

    def test_language_changes_fixed_words_only_and_not_the_source_hash(self):
        self.assertEqual(set(TEXT['en']), set(TEXT['ko']))
        self.assertFalse(any('\uac00' <= ch <= '\ud7a3' for text in TEXT['en'].values() for ch in text))
        for format in ('markdown', 'html'):
            english = render_view(self.project, 'v_overview', format)
            korean = render_view(self.project, 'v_overview', format, 'ko')
            self.assertEqual(english['options'], {'lang': 'en'})
            self.assertEqual(korean['options'], {'lang': 'ko'})
            # Like format, the language is not a model input.
            self.assertEqual(korean['sourceHash'], english['sourceHash'])
            self.assertIn(TEXT['ko']['notice'], korean['content'])
            self.assertNotIn(TEXT['en']['notice'], korean['content'])
            self.assertIn('Project overview', korean['content'])  # model text is never translated
        self.assertIn('<html lang="ko">', render_view(self.project, 'v_overview', 'html', 'ko')['content'])
        self.assertIn('<html lang="en">', render_view(self.project, 'v_overview', 'html')['content'])
        with self.assertRaisesRegex(ValueError, 'lang must be one of: en, ko'):
            render_view(self.project, 'v_overview', 'html', 'fr')

    def test_node_apply_refreshes_all_referencing_views_without_view_revision_change(self):
        first = [render_view(self.project, vid) for vid in ('v_overview', 'v_other')]
        proposal = self.proposal_with([self.operation('update_node', nodeId='n_foundation', expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/content/description', 'value': 'Revised shared intent'}])])
        self.apply(prepare_apply(self.project, self.compile(proposal)))
        for previous in first:
            current = render_view(self.project, previous['viewId'])
            self.assertIn('Revised shared intent', current['content'])
            self.assertNotEqual(current['sourceHash'], previous['sourceHash'])
            self.assertEqual(current['viewRevision'], previous['viewRevision'])
            self.assertIn({'id': 'n_foundation', 'revision': 2}, current['nodes'])

    def test_unrelated_change_does_not_change_document_or_source_identity(self):
        before = render_view(self.project, 'v_overview')
        node = self.read('model/nodes/n_unrelated.json')
        node['content']['description'] = 'Unrelated change'
        node['revision'] += 1
        self.write('model/nodes/n_unrelated.json', node)
        after = render_view(self.project, 'v_overview')
        self.assertEqual(after['content'], before['content'])
        self.assertEqual(after['sourceHash'], before['sourceHash'])

    def test_repeated_reference_has_one_body_and_a_working_internal_link(self):
        view = self.read('model/views/v_overview.json')
        view['sections'][1]['nodeIds'].append('n_foundation')
        self.write('model/views/v_overview.json', view)
        for format in ('markdown', 'html'):
            result = render_view(self.project, 'v_overview', format)
            content = result['content']
            self.assertEqual(content.count('id="node-n_foundation"'), 1)
            self.assertIn('#node-n_foundation', content)
            self.assertEqual(len(result['nodes']), 2)

    def test_html_never_interprets_title_summary_or_content_as_markup(self):
        payload = '<script>alert("fixture")</script><img src="https://example.invalid/pixel">'
        node = self.read('model/nodes/n_foundation.json')
        node.update(title=payload, summary=payload, content={'description': payload})
        self.write('model/nodes/n_foundation.json', node)
        view = self.read('model/views/v_overview.json')
        view.update(title=payload, description=payload)
        view['sections'][0]['title'] = payload
        self.write('model/views/v_overview.json', view)
        result = render_view(self.project, 'v_overview', 'html')['content']
        tags = Tags(result).tags
        self.assertNotIn('script', [tag for tag, _ in tags])
        self.assertNotIn('img', [tag for tag, _ in tags])
        self.assertFalse(any(any(key.startswith('on') or key == 'src' for key in attrs) for _, attrs in tags))
        self.assertIn('&lt;script&gt;', result)
        self.assertIn('Content-Security-Policy', result)

    def test_markdown_fences_and_heading_text_cannot_escape_their_context(self):
        node = self.read('model/nodes/n_foundation.json')
        node.update(title='Heading\n# injected [link](javascript:fixture)',
                    content={'description': '```\n<script>fixture</script>\n```````'})
        self.write('model/nodes/n_foundation.json', node)
        result = render_view(self.project, 'v_overview')['content']
        self.assertNotIn('\n# injected', result)
        self.assertNotIn('[link](javascript:', result)
        self.assertNotIn('\n```', result)  # content text is escaped prose, not a fence
        self.assertIn('\\`\\`\\` &lt;script&gt;fixture&lt;/script&gt;', result)
        self.assertIn('\\[link\\]', result)
        # A subtree past MAX_DEPTH falls back to a JSON block whose fence outgrows any backtick run.
        node['content'] = {'a': {'b': {'c': {'d': {'e': {'f': '```````'}}}}}}
        self.write('model/nodes/n_foundation.json', node)
        self.assertIn('````````json\n', render_view(self.project, 'v_overview')['content'])

    def test_unknown_view_and_invalid_format_are_errors_and_a_missing_reference_is_a_placeholder(self):
        with self.assertRaises(KeyError):
            render_view(self.project, 'v_missing')
        with self.assertRaises(ValueError):
            render_view(self.project, 'v_overview', 'pdf')
        (self.project / 'model/nodes/n_product.json').unlink()
        for lang in ('en', 'ko'):
            result = render_view(self.project, 'v_overview', 'markdown', lang)
            self.assertEqual(result['brokenReferences'], [{'nodeId': 'n_product', 'state': 'missing'}])
            self.assertEqual(result['validation']['structural'], 'failed')
            self.assertIn(TEXT[lang]['missing'], result['content'])
            self.assertIn(TEXT[lang]['noticeFailed'], result['content'])
            self.assertNotIn(TEXT[lang]['notice'], result['content'])
            self.assertNotIn('n_product', [n['id'] for n in result['nodes']])

    def test_invalid_node_or_graph_is_not_presented_as_valid_document(self):
        edge = self.read('model/edges/e_consumer.json')
        edge['to'] = 'n_missing'
        self.write('model/edges/e_consumer.json', edge)
        result = render_view(self.project, 'v_overview', 'html')
        self.assertEqual(result['validation']['structural'], 'failed')
        self.assertTrue(result['validation']['errors'])
        self.assertIn(TEXT['en']['noticeFailed'], result['content'])
        self.assertNotIn('brokenReferences', result)  # the View's own Nodes are all readable
        # A Node that fails its schema renders as a broken placeholder; its record path is named.
        node = self.read('model/nodes/n_product.json')
        del node['title']
        self.write('model/nodes/n_product.json', node)
        result = render_view(self.project, 'v_overview', 'html', 'ko')
        self.assertEqual(result['brokenReferences'], [{'nodeId': 'n_product', 'state': 'broken', 'cause': 'schema',
                                                       'path': 'model/nodes/n_product.json'}])
        self.assertIn('class="node broken"', result['content'])
        self.assertIn(TEXT['ko']['broken'], result['content'])

    def test_pending_transaction_and_shared_lock_block_render_then_recovery_restores_output(self):
        with project_lock(self.project):
            result = subprocess.run([sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan', 'render', 'v_overview',
                '--project', str(self.project), '--wait', '0'], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 75)
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'STORE_BUSY')
        before = render_view(self.project, 'v_overview')
        transaction = self.crash_after(self.prepared(), 1)
        with self.assertRaises(RecoveryRequiredError):
            render_view(self.project, 'v_overview')
        self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
        self.assertEqual(render_view(self.project, 'v_overview'), before)


class Text(HTMLParser):
    """Visible text of the structured content, without the raw JSON <details>."""
    def __init__(self, content):
        super().__init__()
        self.parts, self.hidden = [], 0
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in ('details', 'style')

    def handle_endtag(self, tag):
        self.hidden -= tag in ('details', 'style')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def leaves(value):
    """Every key and every scalar of a content value."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from leaves(item)
    elif isinstance(value, list):
        for item in value:
            yield from leaves(item)
    else:
        yield value if isinstance(value, str) else json.dumps(value)


NESTED = {
    'description': 'Lead sentence.',
    'zeta': {'inner': 'Inner value', 'count': 3, 'flag': False, 'nothing': None},
    'rows': [{'name': 'Alpha', 'size': 1}, {'name': 'Beta', 'extra': 'only here'}],
    'mixed': [{'deep': {'key': 'value'}}, 'loose text'],
    'tags': ['alpha', 'beta_2'],
    'steps': ['First step sentence.', 'Second step sentence.'],
    'prose': 'A long sentence that is clearly longer than eighty characters so that it is drawn as prose text.',
    'empty': [],
    'scalar': 'short',
}


# Same cases as HUMANIZE_CASES in gui/static/tests/content.test.mjs, so the GUI and the document agree.
HUMANIZE_CASES = [
    ('caseWorkFirstStep', 'Case work first step'), ('userConfirmed', 'User confirmed'), ('open', 'Open'),
    ('HTTPServer', 'HTTP server'), ('userID', 'User ID'), ('snake_case-key', 'Snake case key'), ('URL', 'URL'),
    ('v2Api', 'V2 api'), ('별일', '별일'), ('a.b', 'a.b'), ('<x>', '<x>'),
]


class ViewContentTests(ViewProjectCase):
    def set_content(self, content):
        node = self.read('model/nodes/n_foundation.json')
        node['content'] = content
        self.write('model/nodes/n_foundation.json', node)

    def body(self, format, lang='en'):
        content = render_view(self.project, 'v_overview', format, lang)['content']
        return content[content.index('id="node-n_foundation"'):content.index('id="node-n_product"')]

    def test_content_key_labels_match_the_gui_strings(self):
        static = ROOT / 'src/inspan/gui/static'
        for lang in LANGUAGES:
            source = (static / f'strings.{lang}.mjs').read_text(encoding='utf-8')
            block = re.search(r'contentKeys: \{(.*?)\n  \}', source, re.S).group(1)
            self.assertEqual(TEXT[lang]['contentKeys'], dict(re.findall(r"(\w+): '([^']*)'", block)))

    def test_unknown_keys_get_a_humanised_label_next_to_the_raw_key(self):
        static = (ROOT / 'src/inspan/gui/static/tests/content.test.mjs').read_text(encoding='utf-8')
        block = re.search(r'const HUMANIZE_CASES = \[(.*?)\];', static, re.S).group(1)
        self.assertEqual(HUMANIZE_CASES, re.findall(r"\['([^']*)', '([^']*)'\]", block))
        for key, label in HUMANIZE_CASES:
            self.assertEqual(humanize(key), label, key)
        self.set_content({'caseWorkFirstStep': 'a', 'URL': 'b', 'steps': ['c'], 'area': 'd'})
        html_body, markdown = self.body('html'), self.body('markdown')
        self.assertIn('Case work first step <code class="ck">caseWorkFirstStep</code>', html_body)
        self.assertIn('<code class="ck only">URL</code>', html_body)
        self.assertIn('<code class="ck only">area</code>', html_body, 'a one-word key is not repeated')
        self.assertIn('- `area`: d', markdown)
        self.assertIn('- **Case work first step** `caseWorkFirstStep`: a', markdown)
        self.assertIn('- `URL`: b', markdown)
        self.assertIn('**단계** `steps`', self.body('markdown', 'ko'))
        # humanize() writes English: a Korean document shows the raw key alone instead of an English label.
        self.assertIn('<code class="ck only">caseWorkFirstStep</code>', self.body('html', 'ko'))
        self.assertIn('- `caseWorkFirstStep`: a', self.body('markdown', 'ko'))
        compact = render_view(self.project, 'v_overview', lang='ko', compact=True)['content']
        self.assertIn('- `caseWorkFirstStep`: a', compact)
        self.assertNotIn('Case work first step', compact)

    def test_a_section_badge_takes_only_a_real_section_number(self):
        from inspan.report.view_renderer import _section_title
        badge = lambda title: re.match(r'<span class="num">([^<]*)</span>', _section_title(4, title)).group(1)
        self.assertEqual([badge(t) for t in ('1. Intro', '2-1. Lanes', '3) Rules', '1.2 Scope', '3 Months plan', 'Plan')],
                         ['1.', '2-1.', '3)', '1.2', '4', '4'])
        self.assertIn('3 Months plan', _section_title(4, '3 Months plan'))

    def test_nested_content_is_readable_and_lossless_in_both_formats(self):
        self.set_content(NESTED)
        html_body = self.body('html')
        text = ''.join(Text(html_body).parts)
        markdown = self.body('markdown')
        # The lead description is shown as the opening sentence, without its key (as in the GUI).
        self.assertIn('Lead sentence.', text)
        for leaf in leaves({k: v for k, v in NESTED.items() if k != 'description'}):
            self.assertIn(leaf, text)
            self.assertIn(leaf if leaf.isidentifier() else markdown_text(leaf), markdown)
        self.assertNotIn('```json', markdown)  # no raw JSON block within MAX_DEPTH
        self.assertIn('<table class="ctable">', html_body)
        self.assertIn('| `name` | `size` | `extra` |', markdown)
        self.assertIn('| Beta |  | only here |', markdown)
        self.assertIn('<ol class="clist"><li>First step sentence.</li>', html_body)  # steps are ordered
        self.assertIn('1. First step sentence\\.', markdown)
        self.assertIn('<p class="lead">Lead sentence.</p>', html_body)
        self.assertIn(f'<p class="note">{TEXT["en"]["none"]}</p>', html_body)
        self.assertIn('Steps <code class="ck">steps</code>', html_body)  # known keys get a label
        self.assertIn('**단계** `steps`', self.body('markdown', 'ko'))

    def test_empty_strings_and_empty_objects_stay_visible_items(self):
        t = TEXT['en']
        self.assertEqual(markdown_content({'steps': ['open', '', 'close']}, t)[-3:], ['1. open', '2.', '3. close'])
        self.assertEqual(markdown_content({'x': [1, '  ', 2]}, t)[-3:], ['1. `1`', '2.', '3. `2`'])
        none = f'*{markdown_text(t["none"])}*'
        self.assertEqual(markdown_content({'x': [{}, {}]}, t)[-2:], [f'1. {none}', f'2. {none}'])
        empty_rows = html_content({'x': [{}, {}]}, t)
        self.assertNotIn('<table', empty_rows)
        self.assertEqual(empty_rows.count(f'<p class="note">{t["none"]}</p>'), 2)

    def test_order_follows_the_gui_rank_and_keeps_model_order_within_a_rank(self):
        self.set_content(NESTED)
        for format in ('html', 'markdown'):
            body = self.body(format)
            order = ['scalar', 'prose', 'tags', 'steps', 'empty', 'rows', 'mixed', 'zeta']
            positions = [body.index(f'>{key}<' if format == 'html' else f'`{key}`') for key in order]
            self.assertEqual(positions, sorted(positions), format)
            self.assertLess(body.index('Lead sentence'), positions[0])

    def test_depth_fallback_and_raw_json_details(self):
        deep = {'l1': {'l2': {'l3': {'l4': {'l5': {'leaf': 'bottom'}}}}}, 'list': [[[[[['x']]]]]]}
        self.set_content(deep)
        html_body = self.body('html')
        structured = html_body[:html_body.index('<details')]
        self.assertIn('<pre class="json"><code>{\n  &quot;leaf&quot;: &quot;bottom&quot;\n}</code></pre>', structured)
        self.assertIn('<h6>', structured)
        raw = html_body[html_body.index('<details class="raw">'):]
        self.assertIn(f'<summary>{TEXT["en"]["rawJson"]}</summary>', raw)
        self.assertIn(html.escape(json.dumps(deep, ensure_ascii=False, indent=2)), raw)
        self.assertIn(f'<summary>{TEXT["ko"]["rawJson"]}</summary>', self.body('html', 'ko'))
        markdown = self.body('markdown')
        self.assertIn('```json\n', markdown)
        self.assertIn('"leaf": "bottom"', markdown)
        self.assertNotIn('<details', markdown)

    def test_state_machine_groups_transitions_by_start_state(self):
        self.set_content({'states': ['todo', 'done'], 'transitions': [
            {'from': 'todo', 'to': 'done', 'condition': 'checked'},
            {'from': 'done', 'to': 'todo', 'condition': 'unchecked'}, {'from': 'done', 'to': 'gone', 'condition': 'removed'}]})
        html_body = self.body('html')
        self.assertIn('<h4>Transitions <code class="ck">transitions</code> <span class="count">3</span></h4>', html_body)
        self.assertIn(f'<span class="chip unknown" title="{TEXT["en"]["unknownState"]}">gone</span>', html_body)
        self.assertEqual(html_body.count('<span class="edge">'), 2)
        markdown = self.body('markdown')
        self.assertIn('- `todo` → `done` — checked', markdown)
        self.assertIn(f'- `done` → `todo` — unchecked, `gone` ({TEXT["en"]["unknownState"]}) — removed', markdown)

    def test_toc_metadata_line_and_footer(self):
        for format in ('html', 'markdown'):
            for lang in LANGUAGES:
                result = render_view(self.project, 'v_overview', format, lang)
                content = result['content']
                toc = content.index(TEXT[lang]['contents'])
                first = content.index('#node-n_foundation')
                self.assertLess(toc, first)
                self.assertLess(first, content.index('id="node-n_foundation"'))
                self.assertLess(content.index('#section-2'), content.index('id="section-2"'))
                self.assertLess(content.index('id="node-n_product"'), content.index(result['sourceHash']))
                names = layer_names(lang)
                self.assertIn(f'L0 {names["L0"]}', content)
        self.assertIn('`L0-001` · L0 Foundation · design\\_rule · draft · revision 1', self.body('markdown'))
        self.assertIn('<span class="badge key">L0-001</span><span class="badge layer layer-0">L0 Foundation</span>', self.body('html'))

    def test_compact_markdown_keeps_content_and_drops_navigation_and_metadata(self):
        self.set_content(NESTED)
        view = self.read('model/views/v_overview.json')
        view['sections'][1]['nodeIds'].append('n_foundation')
        self.write('model/views/v_overview.json', view)
        before = {p: p.read_bytes() for p in self.project.rglob('*') if p.is_file()}
        for lang in LANGUAGES:
            normal = render_view(self.project, 'v_overview', lang=lang)
            result = render_view(self.project, 'v_overview', lang=lang, compact=True)
            self.assertEqual(result, render_view(self.project, 'v_overview', lang=lang, compact=True))  # deterministic
            content, t = result['content'], TEXT[lang]
            # Same model input, same source identity; only the form differs.
            self.assertEqual(result['sourceHash'], normal['sourceHash'])
            self.assertEqual(result['options'], {'lang': lang, 'compact': True})
            self.assertEqual({k: v for k, v in result.items() if k not in ('content', 'options')},
                             {k: v for k, v in normal.items() if k not in ('content', 'options')})
            for absent in ('<a id=', '#node-', '#section-', '<sub>', f'## {t["contents"]}', 'n_foundation', 'design_rule',
                           'draft', layer_names(lang)['L0']):  # no badge line
                self.assertNotIn(absent, content)
            self.assertTrue(content.startswith('# Project overview\n\n> '))
            self.assertIn('\n## Intent\n\n### L0-001 foundation\n\nLead sentence.\n', content)
            self.assertEqual(content.count('### L0-001 foundation'), 1)
            self.assertIn(f'\nL0-001 foundation — {t["shared"]}.\n', content)
            self.assertTrue(content.endswith(f'\n---\n\n{t["view"]} `v_overview` · {t["revision"]} 1 · '
                                             f'{t["source"]} `{result["sourceHash"]}`\n'))
            for leaf in leaves({k: v for k, v in NESTED.items() if k != 'description'}):
                self.assertIn(leaf, content)
            self.assertIn('1. First step sentence.', content)  # ordinary punctuation is not escaped
            self.assertLess(len(content.encode()), len(normal['content'].encode()))
        self.assertEqual(before, {p: p.read_bytes() for p in self.project.rglob('*') if p.is_file()})
        with self.assertRaisesRegex(ValueError, 'compact is a Markdown form'):
            render_view(self.project, 'v_overview', 'html', compact=True)
        # A missing Node is a placeholder headed by its ID.
        (self.project / 'model/nodes/n_product.json').unlink()
        result = render_view(self.project, 'v_overview', compact=True)
        self.assertIn(f'### n_product {TEXT["en"]["missing"]}\n\n{TEXT["en"]["missingBody"]}\n', result['content'])
        self.assertIn(TEXT['en']['noticeFailed'], result['content'])

    def test_compact_markdown_escapes_only_what_changes_the_structure(self):
        from inspan.report.view_renderer import compact_markdown_text as text
        self.assertEqual(text('Plain (text) with dots. snake_case, a*b and [x] stay.'),
                         'Plain (text) with dots. snake_case, a*b and [x] stay.')
        for raw, escaped in (('# heading', '\\# heading'), ('> quote', '\\> quote'), ('- item', '\\- item'),
                             ('* item', '\\* item'), ('+ item', '\\+ item'), ('12. item', '12\\. item'),
                             ('3) item', '3\\) item'), ('---', '\\---'), ('```x', '\\`\\`\\`x'), ('~~~', '\\~~~'),
                             ('| a | b |', '\\| a | b |'), ('[ref]: https://x', '\\[ref]: https://x'),
                             ('a <script>b</script> <!-- c', 'a &lt;script>b&lt;/script> &lt;!-- c'),
                             ('see ![pixel](https://x)', 'see !\\[pixel](https://x)'),
                             ('line one\n# two', 'line one # two'), ('a < b', 'a < b')):
            self.assertEqual(text(raw), escaped, raw)
        self.assertEqual(text('x|y', table=True), 'x\\|y')
        node = self.read('model/nodes/n_foundation.json')
        node.update(title='Ends with #', summary='# not a heading',
                    content={'description': '1. not a list', 'rows': [{'cell': 'x|y'}], 'notes': ['> not a quote']})
        self.write('model/nodes/n_foundation.json', node)
        content = render_view(self.project, 'v_overview', compact=True)['content']
        self.assertIn('\n### L0-001 Ends with \\#\n', content)
        self.assertIn('\n\\# not a heading\n', content)
        self.assertIn('\n1\\. not a list\n', content)
        self.assertIn('| x\\|y |', content)
        self.assertIn('- \\> not a quote', content)

    def test_compact_text_ends_outside_any_code_span_or_escape(self):
        from inspan.report.view_renderer import compact_markdown_text as text
        # A run the text does not close would pair with the next code span Inspan writes on the line.
        for raw, escaped in (('키 `a 누름', '키 \\`a 누름'), ("bob`s bot", 'bob\\`s bot'), ('a ``b` c', 'a \\`\\`b\\` c'),
                             ('ends\\', 'ends\\\\'), ('[a\\]b]: http://x', '\\[a\\]b]: http://x'),
                             ('[a\\]]: x', '\\[a\\]]: x')):
            self.assertEqual(text(raw), escaped, raw)
        for kept in ('`ok` fine', 'a ``x`y`` b', '`a\\`', 'not \\`code'):  # closed inside the text, or escaped already
            self.assertEqual(text(kept), kept, kept)
        self.set_content({'states': ['planned', 'done', 'x'], 'transitions': [
            {'from': 'planned', 'to': 'done', 'condition': '키 `a 누름', 'guard': 'x'}, {'from': 'planned', 'to': 'x'}]})
        content = render_view(self.project, 'v_overview', compact=True)['content']
        self.assertIn('- `planned` → `done` — 키 \\`a 누름 · `guard`: x, `x`', content)

    def test_nested_keys_values_and_cells_cannot_inject_markup(self):
        payload = '<script>alert(1)</script><img src=x onerror=fixture>'
        self.set_content({payload: payload, 'rows': [{payload: payload, 'a|b': 'x|y'}],
                          'nested': {payload: [payload, {payload: {payload: payload}}]},
                          'states': [payload], 'transitions': [{'from': payload, 'to': payload, payload: payload}]})
        content = render_view(self.project, 'v_overview', 'html')['content']
        tags = Tags(content).tags
        self.assertNotIn('script', [tag for tag, _ in tags])
        self.assertNotIn('img', [tag for tag, _ in tags])
        self.assertFalse(any(any(key.startswith('on') or key == 'src' for key in attrs) for _, attrs in tags))
        markdown = render_view(self.project, 'v_overview')['content']
        # Keys and state names are code spans (literal text); everything else is escaped.
        outside = re.sub(r'`[^`\n]*`', '', markdown)
        self.assertNotIn('<script', outside)
        self.assertNotIn('<img', outside)
        self.assertIn('`a\\|b`', markdown)  # a pipe in a table header cannot split the column
        self.assertIn('x\\|y', markdown)
