"""One color source: palette.json -> tokens.css (GUI) and inline document styles (reports, Views)."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from inspan.report import tokens as gui_tokens
from inspan.core.resources import SCHEMA_VERSION
from inspan.report.tokens import contrast_failures, load_palette, render_css

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'src/inspan/gui/static'
COLOR = re.compile(r'#[0-9a-fA-F]{3,8}\b|\brgba?\(|\bhsla?\(')


def declared(block):
    return re.findall(r'--([a-z0-9-]+):', block)


def narrow_rules(css):
    """The declarations a selector has in the narrow centre of Home and the lists (the last container rule of 719 px)."""
    start = css.rindex('@container (max-width: 719px) {')
    block = re.sub(r'/\*.*?\*/', '', css[start:css.index('\n}', start)], flags=re.S)
    rules = [([part.strip() for part in selectors.split(',')], body) for selectors, body in re.findall(r'^  ([^{}\n]+) \{([^}]*)\}', block, re.M)]
    return lambda selector: ' '.join(body for selectors, body in rules if selector in selectors)


class TokenTests(unittest.TestCase):
    def test_committed_tokens_css_is_the_generated_output(self):
        self.assertEqual((STATIC / 'tokens.css').read_text(encoding='utf-8'), render_css('app'),
                         'run tools/build_tokens.py after editing palette.json')

    def test_palette_has_the_contracts_version_and_another_is_refused(self):
        palette = load_palette()
        self.assertEqual(palette['schemaVersion'], SCHEMA_VERSION)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'palette.json'
            for other in (1, '0.0.2', None):
                path.write_text(json.dumps({**palette, 'schemaVersion': other}), encoding='utf-8')
                with self.subTest(other=other), self.assertRaisesRegex(ValueError, 'unsupported palette schemaVersion'):
                    load_palette(path)

    def test_palette_passes_contrast_and_failures_are_reported(self):
        palette = load_palette()
        self.assertEqual(contrast_failures(palette), [])
        weak = deepcopy(palette)
        weak['layers']['L3']['light'] = '#8aa800'  # 2.7:1 on white
        self.assertTrue(any('layer L3' in f for f in contrast_failures(weak)))
        with self.assertRaises(ValueError):
            render_css('app', weak)
        # The holo stops are graphics (the report cover rule, the applied receipt): 3:1 on surface too.
        faint = deepcopy(palette)
        faint['holo']['c']['light'] = '#7fd0c8'
        self.assertTrue(any('holo c' in f for f in contrast_failures(faint)))

    def test_text_on_colored_grounds_is_checked_and_documents_keep_their_tokens(self):
        """Light-mode pairs that measured under 4.5:1: accent words on bg and surface2, secondary text
        on a selected row, on-accent numbers on layer bars and on the reflected bar."""
        palette = load_palette()
        app, document = render_css('app'), render_css('document')
        self.assertEqual(app.count('--accent-text:'), 3, 'light, prefers dark and explicit dark')
        self.assertEqual(app.count(f'--layer-fill-mix: {gui_tokens.LAYER_FILL}%;'), 1, 'one ratio for every theme')
        self.assertEqual(app.count('--action-text:'), 3)
        for token in ('--accent-text', '--layer-fill-mix', '--action:', '--action-text', '--action-soft'):
            self.assertNotIn(token, document, 'rendered documents are not changed by GUI-only tokens')
        plain = deepcopy(palette)
        plain['accentText'] = dict(palette['accent'])  # the mark color as text: 4.19:1 on the light selected tint
        self.assertTrue(any('accentText' in f and 'on accent-soft' in f for f in contrast_failures(plain)))
        # The orange action (the 10% colour) has the same pairs: its mark as text is 3.74:1 on its tint, 4.26:1 on bg.
        loud = deepcopy(palette)
        loud['actionText'] = dict(palette['action'])
        self.assertTrue(any('actionText' in f and 'on action-soft' in f for f in contrast_failures(loud)))
        dim = deepcopy(palette)
        dim['onAction']['light'] = palette['neutral']['fg3']['light']
        self.assertTrue(any('onAction on action' in f for f in contrast_failures(dim)))
        with patch.object(gui_tokens, 'LAYER_FILL', 100):  # the bare layer color under a white number: 3.39:1 on L1
            failures = contrast_failures(palette)
        self.assertTrue(any('layer L1 fill' in f for f in failures), failures)
        pale = deepcopy(palette)
        pale['status']['ok']['text']['light'] = palette['status']['ok']['light']  # 3.90:1 under a white label
        self.assertTrue(any('onAccent on status ok text' in f for f in contrast_failures(pale)))
        grey = deepcopy(palette)
        grey['neutral']['fg2']['light'] = palette['neutral']['fg3']['light']  # 4.20:1 on a selected row
        self.assertTrue(any('fg2 on accent-soft' in f for f in contrast_failures(grey)))
        bad = deepcopy(palette)
        bad['accentText']['light'] = 'blue'
        with self.assertRaises(ValueError):
            render_css('app', bad)

    def test_components_use_the_checked_text_pairs(self):
        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        rule = lambda selector: re.search(r'^' + re.escape(selector) + r' \{([^}]*)\}', css, re.M).group(1)
        self.assertIn('color: var(--accent-text)', rule('a'))
        self.assertIn('color-mix(in srgb, var(--c) var(--layer-fill-mix), var(--fg))', rule('.ladder .segs .lseg'))
        self.assertIn('background: var(--status-ok-text)', rule('.secbar span.ok'))
        self.assertIn('color: var(--accent-text)', rule('span.actor.human'))
        self.assertIn('color: var(--fg-2)', rule('.list li[aria-selected=true] small'))

    def test_keyboard_focus_never_looks_like_hover(self):
        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        ring = re.search(r'^button\.link:focus-visible, [^{]*\{([^}]*)\}', css, re.M)
        self.assertIsNotNone(ring, 'document names, batches and ChangeSets (button.link: the Overview cards, the lists) get the 2px focus ring')
        self.assertIn('outline: 2px solid var(--accent)', ring.group(1))
        self.assertIn('outline: 2px solid var(--accent)', re.search(r'^\.splitter:focus-visible \{([^}]*)\}', css, re.M).group(1))

    def test_the_centre_column_floor_is_the_one_panels_fit_to(self):
        # panels.mjs fits the side panels to the window; the grid tracks hold the same floor without it.
        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        panels = (STATIC / 'panels.mjs').read_text(encoding='utf-8')
        floor = re.search(r'^export const CENTER_MIN = (\d+);', panels, re.M).group(1)
        gutter = re.search(r'^export const GUTTER = (\d+);', panels, re.M).group(1)
        panes = re.search(r'^\.main\.panes \{([^}]*)\}', css, re.M).group(1)
        self.assertIn(f'--center-min: {floor}px', panes)
        # The centre and one side panel on its right (the list on the left of the first tab is gone).
        track = f'minmax(var(--center-min), 1fr) {gutter}px minmax(0, var(--right-w))'
        self.assertIn(f'grid-template-columns: {track}', panes)
        hidden = re.search(r'^\.main\.panes\.right-hidden \{([^}]*)\}', css, re.M).group(1)
        self.assertIn('minmax(var(--center-min), 1fr)', hidden)
        self.assertNotIn('left', panes + hidden)

    def test_a_narrow_centre_has_no_control_of_home_or_of_a_list_under_24_px(self):
        # A number that opens a list is a box of its own there (an inline button takes no minimum size), one digit as
        # wide as it is high; the way back, the command and the button of an empty page are 24 px high as well.
        narrow = narrow_rules((STATIC / 'app.css').read_text(encoding='utf-8'))
        for selector in ('.hm-matrix button.link.hm-n', 'button.link.hm-ln', '.fl-cnum button.link'):
            with self.subTest(selector=selector):
                rule = narrow(selector)
                for declaration in ('display: inline-block', 'min-width: 24px', 'min-height: 24px', 'text-align: center'):
                    self.assertIn(declaration, rule)
                self.assertIn('line-height: 24px', rule)  # its text in the middle; two lines of a rule's numbers 24 px apart
        self.assertIn('box-sizing: border-box', narrow('.hm-matrix button.link.hm-n'), 'its padding is inside the 24 px')
        self.assertIn('padding: 0 3px', narrow('.hm-matrix button.link.hm-n'), 'the line gives the height, not a padding above and below')
        # A line of numbers is as high with a 0 (text) as with a button, and the parts of one line share a baseline:
        # the numbers of a row of cells, of a row head and of a rule stand on one line.
        for selector in ('.hm-nums', '.hm-barnums'):
            self.assertIn('line-height: 24px', narrow(selector), selector)
        for selector in ('.hm-barnums', '.fl-cover'):
            self.assertIn('align-items: baseline', narrow(selector), selector)
        self.assertIn('line-height: 24px', narrow('.fl-back button.link'))
        self.assertIn('display: inline-block', narrow('.fl-back button.link'))
        for selector in ('.fl-cli .cli', '.fl-empty button'):
            self.assertIn('min-height: 24px', narrow(selector), selector)
        # The count of the tab's bar stands outside that container: it is 24 px high where the bar gives it a row of its own.
        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        bar = re.search(r'^  \.modelcount \{ flex-basis: 100%; \}[^\n]*\n  \.modelcount button\.link \{([^}]*)\}', css, re.M)
        self.assertIsNotNone(bar)
        self.assertIn('display: inline-block', bar.group(1))
        self.assertIn('line-height: 24px', bar.group(1))

    def test_a_narrow_window_with_a_wide_centre_and_the_path_have_no_control_under_24_px(self):
        # Under 1024 px one pane shows at a time and the centre can be wider than 719 px (820x1180): the controls
        # the narrow centre makes 24 px high are 24 px high there too. The steps of the path are 24 px high under 1024 px.
        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        at = css.index('@media (max-width: 1023px) {', css.rindex('@container (max-width: 719px) {'))
        block = css[at:css.index('\n}', at)]
        wide = lambda selector: ' '.join(body for selectors, body in re.findall(r'^  ([^{}\n]+) \{([^}]*)\}', block, re.M)
                                         if selector in [part.strip() for part in selectors.split(',')])
        narrow = narrow_rules(css)
        for selector in ('.hm-matrix button.link.hm-n', 'button.link.hm-ln', '.fl-cnum button.link', '.fl-back button.link', '.fl-row button.link',
                         '.fl-cli .cli', '.fl-empty button', '.fl-choices button', '.fl-pager button', 'button.fl-review', 'button.hm-review'):
            with self.subTest(selector=selector):
                self.assertEqual(wide(selector), narrow(selector))
        self.assertIn('padding: 4px 0', wide('button.fl-open'), 'a row of a list: 24 px with its text')
        for selector in ('button.link.fx-lnum', '.fx-src button.link', '.fx-odoc'):
            self.assertIn('24px', wide(selector), selector)
        steps = re.search(r'^  \.fx-crumbs button\.link \{([^}]*)\}', css, re.M)
        self.assertIsNotNone(steps)
        self.assertIn('display: inline-block', steps.group(1))
        self.assertIn('line-height: 24px', steps.group(1))
        self.assertIn('min-height: 24px', re.search(r'^  \.fx-crumbs \.fx-fold \{([^}]*)\}', css, re.M).group(1))
        self.assertEqual(re.findall(r'^@[^\n]*\{', css[:steps.start()], re.M)[-1], '@media (max-width: 1023px) {', 'under 1024 px, outside every container rule')

    def test_the_ways_back_from_the_review_entry_of_a_break_are_24_px_high_at_every_width(self):
        # The head of #review/reach/...: the way back to the reach and the way to the whole queue are small buttons,
        # which are under 24 px by their padding alone; the rule stands outside every container rule.
        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        found = re.search(r'^\.rv-reachback, \.rv-wholequeue \{([^}]*)\}', css, re.M)
        self.assertIsNotNone(found)
        self.assertIn('min-height: 24px', found.group(1))
        for block in re.findall(r'^\s*([^{}\n]*\.rv-(?:reachback|wholequeue)\b[^{}\n]*) \{([^}]*)\}', css, re.M):
            self.assertNotIn('height', block[1].replace('min-height: 24px', ''), block[0])

    def test_the_file_screen_and_the_rule_scope_are_set_as_the_connections_and_reach_lenses(self):
        # A file's lists are boxes with a border tinted by the layer's colour (no one-sided bar), as a group of the Connections lens; each
        # layer's line is placed against its own group on the rail of the Nodes bound (a group is positioned), never
        # against the centre. The Rule scope stands in the reach lens's place of the grid with its padding and width.
        css = (STATIC / 'app.css').read_text(encoding='utf-8')

        def rule(selector, text=css):
            found = re.search(r'^\s*' + re.escape(selector) + r' \{([^}]*)\}', text, re.M)
            self.assertIsNotNone(found, selector)
            return found.group(1)

        group = rule('.fx-group, .fx-fgroup')
        for declaration in ('position: relative', 'border: 1px solid var(--line)', 'border-color: color-mix(in srgb, var(--lc, var(--fg-3)) 50%, var(--line-2))', 'border-radius: 8px'):
            self.assertIn(declaration, group)
        self.assertIn('border-left: 1px solid var(--line-2)', rule('.fx-fbound'), 'the rail')
        self.assertIn('left: -17px', rule('.fx-fbound .fx-line'), 'a line beside its group')
        self.assertIn('content: none', rule('.fx-fbound .fx-line::before'))
        lens = rule('.fx-reach, .fx-scope')
        for declaration in ('grid-area: reach', 'max-width: 760px', 'padding-left: 18px'):
            self.assertIn(declaration, lens)
        narrow = css[css.index('.fx-reach, .fx-scope { grid-area'):]
        self.assertIn('padding-left: 0', rule('.fx-reach, .fx-scope', narrow[narrow.index('@container'):]))

    def test_a_long_key_leaves_the_title_of_a_list_row_its_width_in_a_narrow_centre(self):
        # The key keeps its line and the title takes the next one; a key longer than the row breaks.
        narrow = narrow_rules((STATIC / 'app.css').read_text(encoding='utf-8'))
        self.assertIn('flex-wrap: wrap', narrow('button.fl-open'))
        self.assertIn('flex-basis: 160px', narrow('.fl-open .fl-title'))
        self.assertIn('overflow-wrap: anywhere', narrow('.fl-open .key'))
        self.assertIn('white-space: normal', narrow('.fl-open .key'))

    def test_a_long_key_of_the_review_queue_breaks_inside_its_row(self):
        # A key is a box that goes to the next line whole and is never wider than the row; nothing of the queue's
        # head, of a hub's head or of a row keeps a long key on one line, which would widen the page.
        css = (STATIC / 'app.css').read_text(encoding='utf-8')

        def rule(selector):
            found = re.search(r'^' + re.escape(selector) + r' \{([^}]*)\}', css, re.M)
            self.assertIsNotNone(found, selector)
            return found.group(1)

        keys = rule('.rv-nkey, .rv-to')
        self.assertIn('display: inline-block', keys)
        self.assertIn('max-width: 100%', keys)
        for block in re.findall(r'^([^{}\n]*\.rv-(?:nkey|to)\b[^{}\n]*) \{([^}]*)\}', css, re.M):
            self.assertNotIn('nowrap', block[1], block[0])
        self.assertIn('overflow-wrap: anywhere', rule('.rv-open'))
        self.assertIn('overflow-wrap: anywhere', rule('.rv-listhead h3'))
        self.assertIn('overflow-wrap: anywhere', rule('.rv-hubtitle, .rv-hubhead .key'))

    def test_three_state_theme_structure(self):
        css = render_css('app')
        light = re.search(r'^:root \{(.*?)^\}', css, re.S | re.M).group(1)
        media = re.search(r'@media \(prefers-color-scheme: dark\) \{\s*:root:not\(\[data-theme="light"\]\) \{(.*?)\}', css, re.S).group(1)
        explicit = re.search(r':root\[data-theme="dark"\] \{(.*?)\}', css, re.S).group(1)
        self.assertEqual(declared(media), declared(explicit))
        self.assertLessEqual(set(declared(media)), set(declared(light)), 'dark blocks only redefine tokens')
        self.assertIn('layer-0-soft', declared(light))
        self.assertIn('color-mix(in srgb, var(--layer-0) 14%, var(--surface))', light)
        document = render_css('document')
        self.assertNotIn('glass-bg', document)
        self.assertIn('--holo-a:', document, 'the report cover rule needs the holo stops')
        self.assertIn('--holo-a:', light)
        self.assertIn('@media print', document)

    def test_components_hold_no_color_literals(self):
        for path in [STATIC / 'app.css', *STATIC.glob('*.mjs'), STATIC / 'index.html']:
            with self.subTest(path=path.name):
                self.assertIsNone(COLOR.search(path.read_text(encoding='utf-8')))

    def test_maps_are_not_text_selectable(self):
        # A drag that misses a panel separator must not paint the stations of the lanes as selected text.
        css = (STATIC / 'app.css').read_text(encoding='utf-8')
        rule = re.search(r'^\.fmapwrap, \.sflow \{([^}]*)\}', css, re.M)  # .fmapwrap holds the lanes of the Business steps tab
        self.assertIsNotNone(rule)
        self.assertIn('-webkit-user-select: none', rule.group(1))
        self.assertIn(' user-select: none', rule.group(1))
        self.assertIn('-webkit-user-select: none', re.search(r'^body\.resizing \{([^}]*)\}', css, re.M).group(1))

    def test_model_text_is_never_inserted_as_html(self):
        unsafe = re.compile(r'innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function')
        for path in STATIC.glob('*.mjs'):
            with self.subTest(path=path.name):
                self.assertIsNone(unsafe.search(path.read_text(encoding='utf-8')))


if __name__ == '__main__':
    unittest.main()
