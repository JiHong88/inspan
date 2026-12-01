"""Color tokens from one source, `gui/palette.json`, for the GUI and rendered documents.

No CSS, JS or Python file holds a color literal: the GUI loads the generated
`gui/static/tokens.css` (committed; `tools/build_tokens.py` writes it and a test
compares it), documents inline `render_css(scope='document')`, and the GUI canvas
reads the same custom properties at runtime.

Theme structure (fixed): every token is first defined on a bare `:root` (light);
`prefers-color-scheme: dark` redefines them unless `data-theme="light"` is set;
`data-theme="dark"` redefines them explicitly. Documents add a print block that
pins the light values.
"""
import json
import re
from pathlib import Path

PALETTE = Path(__file__).resolve().parents[1] / 'gui' / 'palette.json'
SCOPES = ('app', 'document')
LAYER_SOFT = 14   # percent of the layer color mixed into the surface
STATUS_SOFT = 16
LAYER_FILL = 72   # percent of the layer color kept (the rest is fg) in a bar that carries an on-accent number
GRAPHIC_CONTRAST = 3.0
TEXT_CONTRAST = 4.5
HEX = re.compile(r'#[0-9a-f]{6}')


def load_palette(path=PALETTE):
    palette = json.loads(Path(path).read_text(encoding='utf-8'))
    # The bundled contracts' version (core.resources.SCHEMA_VERSION); this module imports no package module.
    if palette.get('schemaVersion') != '0.0.1':
        raise ValueError('unsupported palette schemaVersion')
    return palette


LANGUAGES = ('en', 'ko')


def layer_names(lang='en', palette=None):
    """Display names of L0..L6 in one UI language (palette.json holds every language)."""
    if lang not in LANGUAGES:
        raise ValueError(f'language must be one of: {", ".join(LANGUAGES)}')
    palette = palette or load_palette()
    return {layer: item['name'][lang] for layer, item in palette['layers'].items()}


def _tokens(palette, theme, scope):
    """(name, value) pairs for one theme; soft tints are derived, never stored."""
    out = []
    for layer, item in palette['layers'].items():
        index = layer[1:]
        out.append((f'layer-{index}', item[theme]))
        out.append((f'layer-{index}-text', item['text'][theme]))
    for name, item in palette['status'].items():
        out.append((f'status-{name}', item[theme]))
        out.append((f'status-{name}-text', item['text'][theme]))
    out.append(('accent', palette['accent'][theme]))
    out.append(('on-accent', palette['onAccent'][theme]))
    for name, item in palette['neutral'].items():
        out.append((re.sub(r'(\d)$', r'-\1', name), item[theme]))
    # Iridescent stops for the two signature marks (report cover rule, applied receipt): graphics, >= 3:1 on surface.
    for name, item in palette['holo'].items():
        out.append((f'holo-{name}', item[theme]))
    if scope == 'app':
        # links and other words in the accent color: its 4.5:1 text variant (bg, surface, surface2, accent-soft)
        out.append(('accent-text', palette['accentText'][theme]))
        # The 10% colour (the blue accent's complement): primary actions, the brand key, counts that need the reader.
        out.append(('action', palette['action'][theme]))
        out.append(('on-action', palette['onAction'][theme]))
        out.append(('action-text', palette['actionText'][theme]))  # words in the action colour, 4.5:1 like accent-text
        for name, item in palette['glass'].items():
            out.append((f'glass-{name}', item[theme]))
    return out


def _derived(palette, scope='app'):
    """Tints mixed from tokens; the same expressions hold in every theme because only `surface` changes."""
    out = [(f'layer-{layer[1:]}-soft', f'color-mix(in srgb, var(--layer-{layer[1:]}) {LAYER_SOFT}%, var(--surface))')
           for layer in palette['layers']]
    out += [(f'status-{name}-soft', f'color-mix(in srgb, var(--status-{name}) {STATUS_SOFT}%, var(--surface))')
            for name in palette['status']]
    out.append(('accent-soft', f'color-mix(in srgb, var(--accent) {STATUS_SOFT}%, var(--surface))'))
    if scope == 'app':
        # A bar in a layer color that carries a number: color-mix(in srgb, <layer> var(--layer-fill-mix), var(--fg)).
        out.append(('layer-fill-mix', f'{LAYER_FILL}%'))
        out.append(('action-soft', f'color-mix(in srgb, var(--action) {STATUS_SOFT}%, var(--surface))'))
    return out


def _block(selector, pairs, scheme, indent='  '):
    body = [f'{indent}color-scheme: {scheme};'] + [f'{indent}--{name}: {value};' for name, value in pairs]
    return selector + ' {\n' + '\n'.join(body) + '\n' + indent[:-2] + '}'


def render_css(scope='app', palette=None):
    """The three-state theme blocks; documents also pin light tokens for print."""
    if scope not in SCOPES:
        raise ValueError('scope must be app or document')
    palette = palette or load_palette()
    check_contrast(palette)
    light, dark = _tokens(palette, 'light', scope), _tokens(palette, 'dark', scope)
    parts = ['/* generated from inspan/gui/palette.json by tools/build_tokens.py - do not edit */']
    parts.append(_block(':root', light + _derived(palette, scope), 'light'))
    parts.append('@media (prefers-color-scheme: dark) {\n' +
                 _block('  :root:not([data-theme="light"])', dark, 'dark', '    ') + '\n}')
    parts.append(_block(':root[data-theme="dark"]', dark, 'dark'))
    if scope == 'document':
        parts.append('@media print {\n' + _block(
            '  :root, :root:not([data-theme="light"]), :root[data-theme="dark"]', light, 'light', '    ') + '\n}')
    return '\n'.join(parts) + '\n'


def _luminance(color):
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a, b):
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def mix(color, ground, percent):
    """CSS `color-mix(in srgb, color percent%, ground)` for opaque #rrggbb colors."""
    a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(ground[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x * percent / 100 + y * (1 - percent / 100)):02x}' for x, y in zip(a, b))


def contrast_failures(palette):
    """Marks (layer, status, accent and the holo stops) >= 3:1 on surface; text >= 4.5:1: body text on
    bg/surface, and the `text` variants of layer and status colors on surface, surface2 and their own
    soft tint (badges, pills, chips). The accent's text variant holds 4.5:1 on bg, surface, surface2 and
    accent-soft; secondary text (fg2) holds it on accent-soft (selected rows). The on-accent color holds
    4.5:1 on what carries it: the accent, a status text variant (a filled bar with a label) and a layer
    color deepened by LAYER_FILL (a layer bar with a number)."""
    failures = []
    for theme in ('light', 'dark'):
        neutral = {name: item[theme] for name, item in palette['neutral'].items()}
        on_accent = palette['onAccent'][theme]
        accent_soft = mix(palette['accent'][theme], neutral['surface'], STATUS_SOFT)
        accent_text = palette['accentText'][theme]
        for ground, value in (('bg', neutral['bg']), ('surface', neutral['surface']), ('surface2', neutral['surface2']),
                              ('accent-soft', accent_soft)):
            ratio = contrast(accent_text, value)
            if ratio < TEXT_CONTRAST:
                failures.append(f'{theme}: accentText {accent_text} on {ground} is {ratio:.2f}:1 (< {TEXT_CONTRAST})')
        action, action_text = palette['action'][theme], palette['actionText'][theme]
        action_soft = mix(action, neutral['surface'], STATUS_SOFT)
        for ground, value in (('bg', neutral['bg']), ('surface', neutral['surface']), ('surface2', neutral['surface2']),
                              ('action-soft', action_soft)):
            ratio = contrast(action_text, value)
            if ratio < TEXT_CONTRAST:
                failures.append(f'{theme}: actionText {action_text} on {ground} is {ratio:.2f}:1 (< {TEXT_CONTRAST})')
        ratio = contrast(palette['onAction'][theme], action)
        if ratio < TEXT_CONTRAST:
            failures.append(f'{theme}: onAction on action is {ratio:.2f}:1 (< {TEXT_CONTRAST})')
        ratio = contrast(neutral['fg2'], accent_soft)
        if ratio < TEXT_CONTRAST:
            failures.append(f'{theme}: fg2 on accent-soft is {ratio:.2f}:1 (< {TEXT_CONTRAST})')
        for layer, item in palette['layers'].items():
            ratio = contrast(on_accent, mix(item[theme], neutral['fg'], LAYER_FILL))
            if ratio < TEXT_CONTRAST:
                failures.append(f'{theme}: onAccent on the layer {layer} fill is {ratio:.2f}:1 (< {TEXT_CONTRAST})')
        for name, item in palette['status'].items():
            ratio = contrast(on_accent, item['text'][theme])
            if ratio < TEXT_CONTRAST:
                failures.append(f'{theme}: onAccent on status {name} text is {ratio:.2f}:1 (< {TEXT_CONTRAST})')
        for group, percent in (('layers', LAYER_SOFT), ('status', STATUS_SOFT)):
            for name, item in palette[group].items():
                text = item['text'][theme]
                grounds = {'surface': neutral['surface'], 'surface2': neutral['surface2'],
                           'its soft tint': mix(item[theme], neutral['surface'], percent)}
                for ground, value in grounds.items():
                    ratio = contrast(text, value)
                    if ratio < TEXT_CONTRAST:
                        failures.append(f'{theme}: {group} {name} text {text} on {ground} is {ratio:.2f}:1 (< {TEXT_CONTRAST})')
        marks = [(f'layer {layer}', item[theme]) for layer, item in palette['layers'].items()]
        marks += [(f'status {name}', item[theme]) for name, item in palette['status'].items()]
        marks.append(('accent', palette['accent'][theme]))
        marks.append(('action', palette['action'][theme]))
        marks += [(f'holo {name}', item[theme]) for name, item in palette['holo'].items()]
        for label, color in marks:
            ratio = contrast(color, neutral['surface'])
            if ratio < GRAPHIC_CONTRAST:
                failures.append(f'{theme}: {label} {color} on surface is {ratio:.2f}:1 (< {GRAPHIC_CONTRAST})')
        for text in ('fg', 'fg2', 'fg3'):
            for ground in ('bg', 'surface'):
                ratio = contrast(neutral[text], neutral[ground])
                if ratio < TEXT_CONTRAST:
                    failures.append(f'{theme}: {text} on {ground} is {ratio:.2f}:1 (< {TEXT_CONTRAST})')
        ratio = contrast(palette['onAccent'][theme], palette['accent'][theme])
        if ratio < TEXT_CONTRAST:
            failures.append(f'{theme}: onAccent on accent is {ratio:.2f}:1 (< {TEXT_CONTRAST})')
    return failures


def check_contrast(palette):
    for theme in ('light', 'dark'):
        for group in ('layers', 'status'):
            for item in palette[group].values():
                for color in (item[theme], item['text'][theme]):
                    if not HEX.fullmatch(color):
                        raise ValueError(f'palette colors must be lowercase #rrggbb: {color}')
        for item in palette['holo'].values():
            if not HEX.fullmatch(item[theme]):
                raise ValueError(f'palette colors must be lowercase #rrggbb: {item[theme]}')
        for key in ('accent', 'accentText', 'onAccent', 'action', 'actionText', 'onAction'):
            if not HEX.fullmatch(palette[key][theme]):
                raise ValueError(f'palette colors must be lowercase #rrggbb: {palette[key][theme]}')
        for item in palette['neutral'].values():
            if not HEX.fullmatch(item[theme]):
                raise ValueError(f'palette colors must be lowercase #rrggbb: {item[theme]}')
    failures = contrast_failures(palette)
    if failures:
        raise ValueError('palette contrast check failed: ' + '; '.join(failures))
