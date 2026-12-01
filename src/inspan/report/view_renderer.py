"""Read-only derived documents. Views own references; Nodes own design content."""
from ..core.inferred_record import standing

import html
import json
import re

from ..core.query import ModelQuery
from ..core.rule_scope import scope_of
from ..code.git_integration import GitError, git_link_records
from .tokens import layer_names, render_css
from ..core.history import HistoryError, HistoryQuery
from ..core.model_store import document_hash, project_access, read_snapshot, safe_path
from ..core.validate import check_snapshot

FORMATS = ('markdown', 'html')
# Fixed words of a View document, one table per language with the same keys. Model text
# (titles, summaries, content) and enum values are never translated; warnings stay English.
TEXT = {
    'en': {
        'notice': 'Derived from the JSON model. Structural checks passed; semantics and implementation are unverified.',
        'linksNotice': 'Linked commits (recorded associations; not implementation proof)',
        'eyebrow': 'Inspan · View', 'view': 'View', 'revision': 'revision', 'source': 'Source',
        'node': 'Node', 'shared': 'shared Node', 'changeSet': 'ChangeSet',
        'noticeFailed': ('Derived from the JSON model. Structural checks failed (see inspan validate); records that cannot '
                         'be read are shown as placeholders. Semantics and implementation are unverified.'),
        'broken': 'Broken record', 'missing': 'Missing Node',
        'brokenBody': 'This Node record cannot be read ({cause}): {path}. Fix it, then render again.',
        'missingBody': 'The model has no Node with this ID.',
        'contents': 'Contents', 'rawJson': 'Original JSON', 'none': 'None', 'unknownState': 'Not one of the states',
        # Same labels as contentKeys in gui/static/strings.en.mjs (tests keep them equal).
        'contentKeys': {
            'description': 'Description', 'rules': 'Rules', 'states': 'States', 'transitions': 'Transitions',
            'condition': 'Condition', 'from': 'From', 'to': 'To', 'acceptanceCriteria': 'Acceptance criteria',
            'scenarios': 'Scenarios', 'tests': 'Tests', 'steps': 'Steps', 'flows': 'Flows', 'scope': 'Scope',
            'excluded': 'Excluded', 'accessibility': 'Accessibility', 'persistenceRules': 'Persistence rules',
            'allowedStatuses': 'Allowed statuses', 'defaultStatus': 'Default status', 'titleMaxLength': 'Max title length',
            'checkboxBehavior': 'Checkbox behavior', 'checked': 'Checked', 'unchecked': 'Unchecked', 'method': 'Method',
            'path': 'Path', 'request': 'Request', 'response': 'Response', 'status': 'Status', 'constraints': 'Constraints',
            'assumptions': 'Assumptions', 'risks': 'Risks', 'goals': 'Goals', 'nonGoals': 'Non-goals', 'examples': 'Examples',
        },
    },
    'ko': {
        'notice': 'JSON 모델에서 만든 문서입니다. 구조 검사는 통과했고 의미와 구현은 검증하지 않았습니다.',
        'linksNotice': '연결된 커밋(기록된 연결이며 구현 증거가 아닙니다)',
        'eyebrow': 'Inspan · View 문서', 'view': 'View', 'revision': 'revision', 'source': '출처 해시',
        'node': 'Node', 'shared': '공유 Node', 'changeSet': 'ChangeSet',
        'noticeFailed': ('JSON 모델에서 만든 문서입니다. 구조 검사에 실패했습니다(inspan validate 참고). 읽을 수 없는 레코드는 '
                         '자리표시로 보입니다. 의미와 구현은 검증하지 않았습니다.'),
        'broken': '깨진 레코드', 'missing': '없는 Node',
        'brokenBody': '이 Node 레코드를 읽을 수 없습니다({cause}): {path}. 고친 뒤 다시 만드세요.',
        'missingBody': '모델에 이 ID의 Node가 없습니다.',
        'contents': '목차', 'rawJson': '원본 JSON', 'none': '없음', 'unknownState': 'states에 없는 상태',
        # Same labels as contentKeys in gui/static/strings.ko.mjs (tests keep them equal).
        'contentKeys': {
            'description': '설명', 'rules': '규칙', 'states': '상태', 'transitions': '전이', 'condition': '조건',
            'from': '시작', 'to': '도착', 'acceptanceCriteria': '수용 기준', 'scenarios': '시나리오', 'tests': '테스트',
            'steps': '단계', 'flows': '흐름', 'scope': '범위', 'excluded': '제외', 'accessibility': '접근성',
            'persistenceRules': '저장 규칙', 'allowedStatuses': '허용 상태', 'defaultStatus': '기본 상태',
            'titleMaxLength': '제목 최대 길이', 'checkboxBehavior': '체크박스 동작', 'checked': '체크', 'unchecked': '체크 해제',
            'method': '메서드', 'path': '경로', 'request': '요청', 'response': '응답', 'status': '상태값',
            'constraints': '제약', 'assumptions': '가정', 'risks': '위험', 'goals': '목표', 'nonGoals': '비목표', 'examples': '예시',
        },
    },
}
LANGUAGES = tuple(TEXT)


DOCUMENT_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
# Shared by View documents and reports. Colors come only from the generated tokens.
DOCUMENT_STYLE = (
    ':root{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;line-height:1.6}'
    'body{background:var(--surface);color:var(--fg);max-width:56rem;margin:auto;padding:2rem 1.25rem;overflow-wrap:anywhere}'
    'h1,h2,h3{line-height:1.25}h1{font-size:2rem}h2{margin-top:2.5rem}'
    '.eyebrow,.meta{font-size:.85rem;color:var(--fg-2)}.notice{border-left:3px solid var(--line-2);padding-left:1rem}'
    'article{border-top:1px solid var(--line);padding-top:.75rem;margin:1.5rem 0}'
    'pre{padding:1rem;border-radius:.4rem;background:var(--surface-2);white-space:pre-wrap;overflow-wrap:anywhere}'
    'code{font-family:ui-monospace,monospace;font-size:.85rem}a{color:inherit}'
    '@media print{body{max-width:none;padding:0}pre{break-inside:avoid}}'
)


def html_page(title, body, *, lang='en', style=''):
    """A standalone document: no scripts, no external requests, tokens inlined."""
    return ('<!doctype html>\n<html lang="' + lang + '"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<meta http-equiv="Content-Security-Policy" content="{DOCUMENT_CSP}">'
            f'<title>{html.escape(title)}</title><style>\n' + render_css('document') + DOCUMENT_STYLE + style +
            '</style></head><body><main>\n' + body + '\n</main></body></html>\n')


def _linked_commits(root, ids, warnings):
    """Recorded Git links of committed ChangeSets that edited the rendered Nodes.

    Records are read as stored; Git is not run and `current` status is not
    shown. A project without git-links/ never loads history here.
    """
    links = {}
    if not safe_path(root, 'git-links').is_dir():
        return links
    try:
        history = HistoryQuery(root)
    except HistoryError as exc:
        warnings.append(f'Linked commits are not shown; history is unreadable ({exc.code})')
        return links
    offset = 0
    while True:
        page = history.list_changes(limit=100, offset=offset)
        for item in page['items']:
            targets = [nid for nid in ids if any(op['entity'] == 'node' and op['targetId'] == nid for op in item['operations'])]
            if item['executionStatus'] != 'committed' or not targets:
                continue
            try:
                records = git_link_records(root, item['changeSetId'])
            except GitError as exc:
                warnings.append(f'Linked commits of {item["changeSetId"]} are not shown ({exc.code})')
                continue
            for nid in targets:
                links.setdefault(nid, []).extend(
                    {'commitOid': r['request']['commitOid'], 'actor': r['request']['actor'],
                     'recordedAt': r['recordedAt'], 'changeSetId': item['changeSetId']} for r in records)
        if not page['hasMore']:
            return {nid: items for nid, items in links.items() if items}
        offset += page['limit']


def plain_text(value):
    return html.escape(' '.join(value.split()), quote=False)


def markdown_text(value, table=False):  # every Markdown character is escaped, so `table` changes nothing
    return re.sub(r'([\\`*_{}\[\]()#+.!|~>\-])', r'\\\1', plain_text(value))


# Compact Markdown escapes only what would change the document's structure: a block marker at the start of
# the text (heading, quote, list, rule, table, fence, link definition), raw HTML (a tag or comment would hide
# text), image syntax (it would load a URL), a backtick run the text does not close (it would pair with a code span
# Inspan writes after it on the line), a trailing backslash (it would escape what follows) and, in a table cell,
# `|`. Whitespace still collapses to one line. An open run of backticks at the start (a fence) is escaped that way.
BLOCK_START = re.compile(r'[#>+*=_|~-]|\[(?=(?:\\.|[^\\\]])*\]:)|(\d{1,9})[.)]')
RAW_HTML = re.compile(r'<(?=[A-Za-z/!?])')


def _close_code_spans(text):
    """`text` with every backtick run that opens no code span inside it escaped, and a trailing backslash doubled,
    so the text ends outside any code span or escape (CommonMark: a run closes at the next run of the same length;
    a backslash escape is not read inside a code span)."""
    out, i, end = [], 0, len(text)
    while i < end:
        if text[i] == '\\':
            out.append(text[i:i + 2] if i + 1 < end else '\\\\')
            i += 2
            continue
        if text[i] != '`':
            out.append(text[i])
            i += 1
            continue
        j = i
        while j < end and text[j] == '`':
            j += 1
        run = text[i:j]
        close = re.compile(f'(?<!`){run}(?!`)').search(text, j)
        if close:
            out.append(text[i:close.end()])
            i = close.end()
        else:
            out.append('\\`' * len(run))
            i = j
    return ''.join(out)


def compact_markdown_text(value, table=False):
    text = _close_code_spans(RAW_HTML.sub('&lt;', ' '.join(value.split())).replace('![', '!\\['))
    match = BLOCK_START.match(text)
    if match:
        cut = match.end(1) if match.group(1) else 0  # "1. x" -> "1\. x"; "# x" -> "\# x"
        text = text[:cut] + '\\' + text[cut:]
    return text.replace('|', '\\|') if table else text


def _compact_heading(value):
    # A trailing run of # after a space would be read as the heading's closing sequence and dropped.
    return re.sub(r'(?<= )(#+)$', r'\\\1', compact_markdown_text(value))


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


# Node content as readable structure. The rules mirror the GUI detail (gui/static/content.mjs):
# the same shapes, order, labels and depth limit, so the document and the GUI agree. Every key
# stays visible next to its label (only a lead `description` string is shown without one).
ORDERED = frozenset({'acceptanceCriteria', 'scenarios', 'steps', 'flows', 'tests'})
IDENTIFIER = re.compile(r'[A-Za-z][A-Za-z0-9_.:/{}-]*')
MAX_DEPTH = 4
# Lead sentence, scalars, prose, lists, then tables and nested groups.
RANK = {'scalar': 0, 'text': 1, 'tags': 2, 'list': 3, 'empty': 4, 'table': 5, 'items': 6, 'object': 7}


def _length(text):
    return len(text.encode('utf-16-le')) // 2  # JavaScript string length


def _is_scalar(value):
    return value is None or isinstance(value, (str, int, float, bool))


def shape(value):
    """What a value looks like, which decides how it is drawn (content.mjs shape())."""
    if isinstance(value, str):
        return 'text' if _length(value) > 80 else 'scalar'
    if _is_scalar(value):
        return 'scalar'
    if isinstance(value, list):
        if not value:
            return 'empty'
        if all(isinstance(item, str) and _length(item) <= 32 and IDENTIFIER.fullmatch(item) for item in value):
            return 'tags'
        if all(isinstance(item, str) for item in value):
            return 'list'
        if all(isinstance(item, dict) and all(_is_scalar(v) for v in item.values()) for item in value) and any(value):
            return 'table'  # empty objects only: items, so each shows as "none" instead of a blank table
        return 'items'
    if isinstance(value, dict):
        return 'object' if value else 'empty'
    return 'scalar'


def is_state_machine(content):
    return (isinstance(content, dict) and isinstance(content.get('states'), list)
            and all(isinstance(state, str) for state in content['states'])
            and isinstance(content.get('transitions'), list)
            and all(isinstance(t, dict) and 'from' in t and 'to' in t for t in content['transitions']))


def sorted_keys(content, skip=()):
    order = [(RANK[shape(content[key])], index, key) for index, key in enumerate(content) if key not in skip]
    return [key for _, _, key in sorted(order)]


def group_transitions(transitions):
    """Transitions grouped by start state; a detail shared by the whole group is kept once."""
    groups = {}
    for t in transitions:
        groups.setdefault(json.dumps(t['from']), (t['from'], []))[1].append(t)
    out = []
    for start, items in groups.values():
        details = [{k: v for k, v in t.items() if k not in ('from', 'to')} for t in items]
        same = all(json.dumps(d) == json.dumps(details[0]) for d in details)
        out.append({'from': start, 'targets': [{'to': t['to'], 'detail': None if same else details[i]}
                                               for i, t in enumerate(items)],
                    'shared': details[0] if same else None})
    return out


def _block(key, data, depth):
    kind = shape(data)
    if kind in ('scalar', 'text'):
        return ('text', data)
    if kind == 'tags':
        return ('tags', data)
    if kind == 'list':
        return ('list', data, key in ORDERED)
    if kind == 'table':
        return ('table', list(dict.fromkeys(k for item in data for k in item)), data)
    if kind == 'empty':
        return ('empty',)
    if kind == 'items':
        return ('items', [('json', item) if depth >= MAX_DEPTH else _block(key, item, depth + 1) for item in data])
    return ('json', data) if depth >= MAX_DEPTH else _group(data, depth + 1)


def _group(content, depth, skip=()):
    keys = sorted_keys(content, skip)
    plain = [key for key in keys if shape(content[key]) == 'scalar']
    return ('group', depth, [(key, content[key]) for key in plain],
            [(key, _block(key, content[key], depth)) for key in keys if key not in plain])


def content_tree(content):
    """Format-neutral blocks of one content value, drawn by the Markdown and HTML writers."""
    if not isinstance(content, dict):
        return [_block('', content, 0)]
    skip, parts = set(), []
    if isinstance(content.get('description'), str):
        skip.add('description')
        parts.append(('lead', content['description']))
    if is_state_machine(content):
        skip.update(('states', 'transitions'))
        parts.append(('machine', content['states'], group_transitions(content['transitions']), len(content['transitions'])))
    if any(key not in skip for key in content) or not parts:
        parts.append(_group(content, 0, skip))
    return parts


# Unknown ASCII keys get a readable label ("caseWorkFirstStep" -> "Case work first step"); the raw key stays
# next to it. Same rules as humanize() in gui/static/content.mjs (tests compare both).
HUMANIZABLE = re.compile(r'[A-Za-z][A-Za-z0-9_-]*')


def humanize(key):
    if not HUMANIZABLE.fullmatch(key):
        return key
    text = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\1 \2', re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', key))
    words = [w if len(w) > 1 and w.isupper() else w.lower() for w in re.split(r'[_-]+| ', text) if w]
    text = ' '.join(words)
    return text[:1].upper() + text[1:] if text else key


def key_label(key, t):
    """A known key's translation, else the humanised key; None when that only recases the key.

    humanize() writes English, so only an English document gets it: a Korean one shows the raw key alone
    instead of an English label."""
    name = t['contentKeys'].get(key)
    if name:
        return name
    if t is not TEXT['en']:
        return None
    name = humanize(key)
    return None if name.lower() == key.lower() else name


def _compact(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, allow_nan=False)


# --- HTML ---

def _h_label(key, t):
    name = key_label(key, t)
    if not name:
        return f'<code class="ck only">{html.escape(key)}</code>'
    return f'{html.escape(name)} <code class="ck">{html.escape(key)}</code>'


def _h_scalar(value):
    if isinstance(value, str):
        return html.escape(value)
    return f'<code class="cv">{html.escape(_compact(value))}</code>'


def _h_json(data):
    return f'<pre class="json"><code>{html.escape(_json(data))}</code></pre>'


def _h_chips(values, known=None, t=None):
    chips = []
    for value in values:
        text = html.escape(_compact(value))
        if known is not None and not (isinstance(value, str) and value in known):
            chips.append(f'<span class="chip unknown" title="{html.escape(t["unknownState"])}">{text}</span>')
        else:
            chips.append(f'<span class="chip">{text}</span>')
    return ''.join(chips)


def _h_detail(detail):
    if not detail:
        return ''
    parts = [('' if key == 'condition' else html.escape(key) + ': ') + _h_scalar(v if _is_scalar(v) else _compact(v))
             for key, v in detail.items()]
    return '<span class="cond">' + ' · '.join(parts) + '</span>'


def _h_block(block, t):
    kind = block[0]
    if kind == 'lead':
        return f'<p class="lead">{html.escape(block[1])}</p>'
    if kind == 'text':
        return f'<p class="ctext">{_h_scalar(block[1])}</p>'
    if kind == 'tags':
        return f'<p class="chips">{_h_chips(block[1])}</p>'
    if kind == 'list':
        tag = 'ol' if block[2] else 'ul'
        return f'<{tag} class="clist">' + ''.join(f'<li>{html.escape(v)}</li>' for v in block[1]) + f'</{tag}>'
    if kind == 'table':
        _, keys, rows = block
        head = ''.join(f'<th scope="col">{_h_label(key, t)}</th>' for key in keys)
        body = ''.join('<tr>' + ''.join(f'<td>{_h_scalar(row[key]) if key in row else ""}</td>' for key in keys) + '</tr>'
                       for row in rows)
        return f'<div class="tablewrap"><table class="ctable"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
    if kind == 'empty':
        return f'<p class="note">{html.escape(t["none"])}</p>'
    if kind == 'items':
        return '<ol class="clist items">' + ''.join(f'<li>{_h_block(item, t)}</li>' for item in block[1]) + '</ol>'
    if kind == 'json':
        return _h_json(block[1])
    if kind == 'machine':
        _, states, groups, count = block
        known = set(states)
        if groups:
            rows = ''.join(
                '<li><span class="edge">' + _h_chips([g['from']], known, t) + '<span class="arrow" aria-hidden="true">→</span>'
                + ''.join(f'<span class="target">{_h_chips([x["to"]], known, t)}{_h_detail(x["detail"])}</span>' for x in g['targets'])
                + '</span>' + _h_detail(g['shared']) + '</li>' for g in groups)
            transitions = f'<ul class="transitions">{rows}</ul>'
        else:
            transitions = f'<p class="note">{html.escape(t["none"])}</p>'
        return (f'<section class="csec machine"><h4>{_h_label("states", t)}</h4><p class="chips">{_h_chips(states)}</p>'
                f'<h4>{_h_label("transitions", t)} <span class="count">{count}</span></h4>{transitions}</section>')
    _, depth, plain, sections = block  # group
    out = ['<div class="cgroup">']
    if plain:
        out.append('<dl class="kv">' + ''.join(f'<dt>{_h_label(key, t)}</dt><dd>{_h_scalar(value)}</dd>' for key, value in plain) + '</dl>')
    level = min(4 + depth, 6)
    out.extend(f'<section class="csec"><h{level}>{_h_label(key, t)}</h{level}>{_h_block(child, t)}</section>'
               for key, child in sections)
    return ''.join(out) + '</div>'


def html_content(content, t):
    return '<div class="structured">' + ''.join(_h_block(block, t) for block in content_tree(content)) + '</div>'


# --- Markdown ---

def _md_code(value, table=False):
    text = ' '.join(_compact(value).split()) or ' '
    fence = '`' * (max((len(run) for run in re.findall(r'`+', text)), default=0) + 1)
    pad = ' ' if text.startswith('`') or text.endswith('`') else ''
    code = f'{fence}{pad}{text}{pad}{fence}'
    return code.replace('|', '\\|') if table else code


# `esc` writes model text: markdown_text (every Markdown character escaped) or compact_markdown_text.
def _md_label(key, t, table=False, esc=markdown_text):
    name = key_label(key, t)
    return f'**{esc(name)}** {_md_code(key, table)}' if name else _md_code(key, table)


def _md_scalar(value, table=False, esc=markdown_text):
    return esc(value, table) if isinstance(value, str) else _md_code(value, table)


def _md_fence(data):
    content = _json(data)
    fence = '`' * max(3, max((len(run) + 1 for run in re.findall(r'`+', content)), default=0))
    return [fence + 'json', *content.split('\n'), fence]


def _md_chips(values, known=None, t=None, esc=markdown_text):
    return ' · '.join(_md_code(v) + ('' if known is None or (isinstance(v, str) and v in known) else f' ({esc(t["unknownState"])})')
                      for v in values)


def _md_detail(detail, esc=markdown_text):
    if not detail:
        return ''
    return ' — ' + ' · '.join(('' if key == 'condition' else _md_code(key) + ': ')
                              + (_md_scalar(v, esc=esc) if _is_scalar(v) else _md_code(v)) for key, v in detail.items())


def _indent(lines, prefix):
    # The marker stays on an empty first line: an empty item is still an item.
    pad = ' ' * len(prefix)
    return [(prefix + line if line else prefix.rstrip()) if i == 0 else pad + line if line else ''
            for i, line in enumerate(lines)]


def _md_list(entries, ordered):
    """entries: list of line lists. Items with more than one line make a loose list."""
    loose = any(len(lines) > 1 for lines in entries)
    out = []
    for number, lines in enumerate(entries, 1):
        out.extend(_indent(lines, f'{number}. ' if ordered else '- '))
        if loose:
            out.append('')
    return out[:-1] if loose and out else out


def _md_block(block, t, esc=markdown_text):
    kind = block[0]
    if kind in ('lead', 'text'):
        return [_md_scalar(block[1], esc=esc)]
    if kind == 'tags':
        return [_md_chips(block[1])]
    if kind == 'list':
        return _md_list([[esc(v)] for v in block[1]], block[2])
    if kind == 'table':
        _, keys, rows = block
        return (['| ' + ' | '.join(_md_label(key, t, True, esc) for key in keys) + ' |', '|' + ' --- |' * len(keys)]
                + ['| ' + ' | '.join(_md_scalar(row[key], True, esc) if key in row else '' for key in keys) + ' |'
                   for row in rows])
    if kind == 'empty':
        return [f'*{esc(t["none"])}*']
    if kind == 'items':
        return _md_list([_md_block(item, t, esc) for item in block[1]], True)
    if kind == 'json':
        return _md_fence(block[1])
    if kind == 'machine':
        _, states, groups, count = block
        known = set(states)
        rows = [['' + _md_chips([g['from']], known, t, esc) + ' → '
                 + ', '.join(_md_chips([x['to']], known, t, esc) + _md_detail(x['detail'], esc) for x in g['targets'])
                 + _md_detail(g['shared'], esc)] for g in groups]
        return ([_md_label('states', t, esc=esc), '', _md_chips(states), '',
                 f'{_md_label("transitions", t, esc=esc)} ({count})', '']
                + (_md_list(rows, False) if rows else [f'*{esc(t["none"])}*']))
    _, depth, plain, sections = block  # group
    if depth == 0:
        out = [f'- {_md_label(key, t, esc=esc)}: {_md_scalar(value, esc=esc)}' for key, value in plain]
        for key, child in sections:
            out.extend([''] * bool(out) + [_md_label(key, t, esc=esc), ''] + _md_block(child, t, esc))
        return out
    entries = [[f'{_md_label(key, t, esc=esc)}: {_md_scalar(value, esc=esc)}'] for key, value in plain]
    entries += [[_md_label(key, t, esc=esc), ''] + _md_block(child, t, esc) for key, child in sections]
    return _md_list(entries, False)


def markdown_content(content, t, esc=markdown_text):
    lines = []
    for block in content_tree(content):
        if lines:
            lines.append('')
        lines.extend(_md_block(block, t, esc))
    return lines


# --- Document ---

def _badges(node, t, layers):
    layer = node['layer']
    name = layers.get(layer)
    return [node['key'], f'{layer} {name}' if name else layer, node['type'], node['lifecycle'],
            *(['estimate'] if standing(node) == 'estimate' else []), f'{t["revision"]} {node["revision"]}']


def _placeholder(ref, t):
    """(title, body) shown where a broken or missing Node would be."""
    if ref['state'] == 'broken':
        return t['broken'], t['brokenBody'].format(cause=ref['cause'], path=ref['path'])
    return t['missing'], t['missingBody']


def _toc(view, nodes, refs, t):
    """[(section number, section title, [(node id, title, key or None, layer or None, shared)])]."""
    seen, out = set(), []
    for number, section in enumerate(view['sections'], 1):
        entries = []
        for nid in section['nodeIds']:
            node = nodes.get(nid)
            entries.append((nid, node['title'] if node else _placeholder(refs[nid], t)[0],
                            node['key'] if node else None, node['layer'] if node else None, nid in seen))
            seen.add(nid)
        out.append((number, section['title'], entries))
    return out


def _markdown_document(view, nodes, source_hash, links, t, refs, notice, layers):
    lines = [f'# {markdown_text(view["title"])}', '']
    if view.get('description'):
        lines.extend([markdown_text(view['description']), ''])
    lines.extend([f'> {t[notice]}', '', f'## {t["contents"]}', ''])
    for number, title, entries in _toc(view, nodes, refs, t):
        lines.append(f'- [{markdown_text(title)}](#section-{number})')
        lines.extend(f'  - [{markdown_text(name)}](#node-{nid})' + (f' {_md_code(key)}' if key else '')
                     + (f' — {t["shared"]}' if shared else '') for nid, name, key, _, shared in entries)
    lines.append('')
    seen = set()
    for number, section in enumerate(view['sections'], 1):
        lines.extend(['---', '', f'<a id="section-{number}"></a>', '', f'## {markdown_text(section["title"])}', ''])
        for nid in section['nodeIds']:
            node = nodes.get(nid)
            title = node['title'] if node else _placeholder(refs[nid], t)[0]
            if nid in seen:
                lines.extend([f'[{markdown_text(title)}](#node-{nid}) — {t["shared"]}.', ''])
                continue
            seen.add(nid)
            lines.extend([f'<a id="node-{nid}"></a>', '', f'### {markdown_text(title)}', ''])
            if node is None:
                lines.extend([markdown_text(_placeholder(refs[nid], t)[1]), '', f'<sub>{t["node"]} `{nid}`</sub>', ''])
                continue
            lines.extend([' · '.join(_md_code(value) if i == 0 else markdown_text(value)
                                     for i, value in enumerate(_badges(node, t, layers))), ''])
            if node.get('summary'):
                lines.extend([f'*{markdown_text(node["summary"])}*', ''])
            lines.extend(markdown_content(node['content'], t) + [''])
            if links.get(nid):
                lines.extend([markdown_text(t['linksNotice']) + ':', ''] + [
                    f'- `{link["commitOid"]}` — {markdown_text(link["actor"])} · {markdown_text(link["recordedAt"])} · {t["changeSet"]} `{link["changeSetId"]}`'
                    for link in links[nid]] + [''])
            lines.extend([f'<sub>{t["node"]} `{nid}`</sub>', ''])
    lines.extend(['---', '', f'<sub>{t["view"]} `{view["id"]}` · {t["revision"]} {view["revision"]} · '
                             f'{t["source"]} `{source_hash}`</sub>', ''])
    return '\n'.join(lines)


def _compact_markdown_document(view, nodes, source_hash, links, t, refs, notice):
    """The same content without a table of contents, anchors, badge lines or Node ID footers.

    A Node is a heading with its key ("### DOM-015 Task states"); model text escapes only what would change the
    structure (compact_markdown_text). The View ID, revision and sourceHash close the document on one line.
    """
    esc = compact_markdown_text
    lines = [f'# {_compact_heading(view["title"])}', '']
    if view.get('description'):
        lines.extend([esc(view['description']), ''])
    lines.extend([f'> {t[notice]}', ''])
    seen = set()
    for section in view['sections']:
        lines.extend([f'## {_compact_heading(section["title"])}', ''])
        for nid in section['nodeIds']:
            node = nodes.get(nid)
            name = f'{node["key"]} {node["title"]}' if node else f'{nid} {_placeholder(refs[nid], t)[0]}'
            if nid in seen:
                lines.extend([f'{esc(name)} — {t["shared"]}.', ''])
                continue
            seen.add(nid)
            lines.extend([f'### {_compact_heading(name)}', ''])
            if node is None:
                lines.extend([esc(_placeholder(refs[nid], t)[1]), ''])
                continue
            if node.get('summary'):
                lines.extend([esc(node['summary']), ''])
            lines.extend(markdown_content(node['content'], t, esc) + [''])
            if links.get(nid):
                lines.extend([esc(t['linksNotice']) + ':', ''] + [
                    f'- `{link["commitOid"]}` — {esc(link["actor"])} · {esc(link["recordedAt"])} · {t["changeSet"]} `{link["changeSetId"]}`'
                    for link in links[nid]] + [''])
    lines.extend(['---', '', f'{t["view"]} `{view["id"]}` · {t["revision"]} {view["revision"]} · {t["source"]} `{source_hash}`', ''])
    return '\n'.join(lines)


# Layout of View documents on top of the shared DOCUMENT_STYLE; colors only from tokens.
# A `layer-N` class sets --lc (layer color), --lc-soft and --lc-text for everything inside it.
VIEW_STYLE = (
    ':root{--lc:var(--line-2);--lc-soft:var(--surface-2);--lc-text:var(--fg-2)}'
    + ''.join(f'.layer-{n}{{--lc:var(--layer-{n});--lc-soft:var(--layer-{n}-soft);--lc-text:var(--layer-{n}-text)}}'
              for n in range(7)) +
    'body{background:var(--bg);max-width:50rem;padding:2.5rem 1.25rem 4rem;line-height:1.7}[id]{scroll-margin-top:1rem}'
    'header{margin-bottom:2rem}h1{font-size:2.1rem;margin:.25rem 0 .75rem}.desc{font-size:1.1rem;color:var(--fg-2)}'
    '.notice{color:var(--fg-2);font-size:.9rem}'
    # contents: sections, then their Nodes with layer-colored keys
    '.toc{background:var(--surface);border:1px solid var(--line);border-radius:.75rem;padding:1.25rem 1.5rem;margin:2rem 0 1rem}'
    '.toc h2{margin:0 0 .75rem;font-size:.8rem;letter-spacing:.06em;color:var(--fg-3)}'
    '.toc ul{margin:0;padding:0;list-style:none}.toc>ul>li{margin:1rem 0 0}.toc>ul>li:first-child{margin:0}'
    '.toc>ul>li>a{font-weight:700}.toc .num{font-family:ui-monospace,monospace;color:var(--accent);margin-right:.4rem}'
    '.toc ul ul{margin:.3rem 0 0 .3rem;padding-left:1rem;border-left:2px solid var(--line)}'
    '.toc ul ul li{font-size:.9rem;margin:.2rem 0}'
    '.toc a{color:var(--fg);text-decoration:none}.toc a:hover{text-decoration:underline}'
    '.toc .key{font-family:ui-monospace,monospace;font-size:.72rem;font-weight:600;color:var(--lc-text);margin-left:.5rem}'
    '.toc .note{font-size:.75rem;color:var(--fg-3);margin-left:.35rem}'
    # sections and Node cards
    '.doc-section{margin-top:4rem}'
    '.doc-section>h2{display:flex;align-items:center;gap:.75rem;font-size:1.6rem;margin:0 0 1.25rem;'
    'padding-bottom:.6rem;border-bottom:2px solid var(--line-2)}'
    '.doc-section>h2 .num{flex:none;font-family:ui-monospace,monospace;font-size:.95rem;line-height:1;padding:.4rem .6rem;'
    'border-radius:.45rem;background:var(--accent);color:var(--on-accent)}'
    'article.node{background:var(--surface);border:1px solid var(--line);border-left:4px solid var(--lc);border-radius:.6rem;'
    'padding:1.25rem 1.5rem;margin:1.25rem 0}article.node.broken{border-left-color:var(--status-err)}'
    'article.node>h3{margin:0;font-size:1.35rem;line-height:1.35}'
    '.shared{background:var(--surface);border:1px dashed var(--line-2);border-left:4px solid var(--lc);border-radius:.6rem;'
    'padding:.6rem 1.25rem;margin:1rem 0;color:var(--fg-2)}.shared a{color:var(--fg);font-weight:600}'
    '.badges{display:flex;flex-wrap:wrap;gap:.35rem;margin:.5rem 0 1rem}'
    '.badge{font-size:.75rem;line-height:1.5;padding:.05rem .55rem;border-radius:999px;border:1px solid var(--line);'
    'background:var(--surface-2);color:var(--fg-2)}.badge.key{font-family:ui-monospace,monospace;color:var(--fg);font-weight:600}'
    '.badge.layer{background:var(--lc-soft);color:var(--lc-text);border-color:transparent;font-weight:600}'
    '.summary{font-size:1.05rem;color:var(--fg-2);margin:0 0 1.1rem;padding-bottom:1rem;border-bottom:1px solid var(--line)}'
    # content: labels apart from values, grouped sections, tables, lists and chips
    '.structured p,.structured li,.structured td,.structured dd{white-space:pre-line}'
    # Words, Korean ones too, stay whole: a wide table scrolls in its wrapper instead of splitting them.
    '.structured{word-break:keep-all}.ctable,.kv dt{overflow-wrap:break-word}'
    '.lead{margin:0 0 1rem}.ctext{margin:.25rem 0 .5rem}'
    'code.ck{font-size:.7rem;color:var(--fg-3);font-weight:400;margin-left:.15rem}'
    'code.ck.only{font-size:.85rem;color:var(--fg-2);font-weight:600;margin-left:0}'
    '.kv{display:grid;grid-template-columns:minmax(8rem,max-content) 1fr;margin:.5rem 0 1rem;border-top:1px solid var(--line)}'
    '.kv dt,.kv dd{padding:.45rem 0;border-bottom:1px solid var(--line)}'
    '.kv dt{font-weight:600;font-size:.88rem;color:var(--fg-2);padding-right:1rem}.kv dd{margin:0}'
    '.csec{margin:1.4rem 0}.csec:first-child{margin-top:.5rem}'
    '.structured h4{margin:0 0 .5rem;font-size:1.02rem}'
    '.structured h4::before{content:"";display:inline-block;width:.55rem;height:.55rem;border-radius:2px;background:var(--lc);'
    'margin-right:.5rem;vertical-align:.1em}'
    '.structured h5,.structured h6{margin:0 0 .4rem;font-size:.92rem;color:var(--fg-2)}'
    '.cgroup .cgroup{border-left:2px solid var(--line-2);padding-left:1rem;margin:.4rem 0 .4rem .2rem}'
    '.cgroup .csec{margin:1rem 0}'
    '.clist{margin:.25rem 0 .75rem;padding-left:1.5rem}.clist li{margin:.35rem 0;padding-left:.2rem}'
    '.clist li::marker{color:var(--lc-text);font-weight:700}'
    '.clist.items>li{background:var(--surface-2);border:1px solid var(--line);border-radius:.5rem;padding:.6rem .85rem;margin:.6rem 0}'
    '.clist.items>li>.cgroup{border-left:0;padding-left:0;margin:0}.clist.items>li .kv{border-top:0;margin:0}'
    '.clist.items>li>:first-child,.clist.items>li>.cgroup>:first-child{margin-top:0}'
    '.clist.items>li>:last-child,.clist.items>li>.cgroup>:last-child{margin-bottom:0}'
    '.chips{display:flex;flex-wrap:wrap;gap:.35rem;margin:.3rem 0 .75rem}'
    '.chip{font-family:ui-monospace,monospace;font-size:.8rem;line-height:1.6;padding:0 .55rem;border-radius:999px;'
    'border:1px solid var(--line);background:var(--accent-soft)}.chip.unknown{background:var(--status-warn-soft)}'
    '.transitions{list-style:none;padding:0;margin:.25rem 0 .75rem}.transitions li{padding:.4rem 0;border-bottom:1px solid var(--line)}'
    '.edge{display:inline-flex;flex-wrap:wrap;gap:.3rem;align-items:center}.arrow{color:var(--fg-3)}'
    '.cond{font-size:.85rem;color:var(--fg-2);margin-left:.35rem}.count{font-size:.8rem;color:var(--fg-3);font-weight:400}'
    '.note{color:var(--fg-3);font-style:italic}'
    '.tablewrap{overflow-x:auto;margin:.4rem 0 .9rem;border:1px solid var(--line);border-radius:.5rem}'
    '.ctable{border-collapse:collapse;font-size:.9rem;width:100%}'
    '.ctable th,.ctable td{text-align:left;vertical-align:top;padding:.5rem .75rem;border-bottom:1px solid var(--line)}'
    '.ctable th{font-size:.85rem;color:var(--fg-2);background:var(--surface-2);border-bottom:2px solid var(--line-2)}'
    '.ctable th code.ck{display:block;margin:0}.ctable tbody tr:nth-child(even){background:var(--surface-2)}'
    '.ctable tbody tr:last-child td{border-bottom:0}'
    'pre.json{font-size:.8rem;padding:.6rem .8rem}'
    # quiet Node footer: original JSON and ID
    'details.raw{margin-top:1.25rem;padding-top:.6rem;border-top:1px dashed var(--line)}'
    'details.raw summary{cursor:pointer;font-size:.75rem;color:var(--fg-3);width:max-content}details.raw summary:hover{color:var(--fg-2)}'
    '.links{font-size:.85rem;color:var(--fg-2)}'
    '.node-id,footer{font-size:.72rem;color:var(--fg-3)}.node-id{margin:.3rem 0 0}'
    'footer{margin-top:3rem;padding-top:1rem;border-top:1px solid var(--line)}footer p{margin:.2rem 0}'
    '@media (max-width:40rem){body{padding:1.5rem 1rem 3rem}h1{font-size:1.6rem}.toc{padding:1rem}'
    '.doc-section{margin-top:3rem}.doc-section>h2{font-size:1.3rem}article.node{padding:1rem}article.node>h3{font-size:1.2rem}'
    '.kv{grid-template-columns:1fr}.kv dt{border-bottom:0;padding-bottom:0}.kv dd{padding-top:.1rem}}'
    '@media print{body{background:var(--surface)}article.node,.shared{border:none;border-left:3px solid var(--lc);'
    'border-radius:0;padding:0 0 0 1rem}h2,h3,h4,h5{break-after:avoid}details.raw{display:none}}'
)


def _layer_class(layer):
    return f'layer-{layer[1]}' if isinstance(layer, str) and re.fullmatch(r'L[0-6]', layer) else ''


def _classes(*names):
    return ' '.join(name for name in names if name)


# A section title that starts with its own number ("2-1. Title") shows that number in the badge;
# other titles get their position. All title text stays visible.
# A title's own number: '1.', '2)', '2-1.' or '1.2'; a bare '3 months' is part of the title.
SECTION_NUMBER = re.compile(r'(\d{1,3}(?:[.-]\d{1,3})*[.)]|\d{1,3}(?:[.-]\d{1,3})+)\s+(\S.*)', re.S)


def _section_title(number, title):
    match = SECTION_NUMBER.fullmatch(title)
    num, text = (match.group(1), match.group(2)) if match else (str(number), title)
    return f'<span class="num">{html.escape(num)}</span>{html.escape(text)}'


def _html_document(view, nodes, source_hash, links, t, lang, refs, notice, layers):
    escape = html.escape
    body = [f'<header><p class="eyebrow">{escape(t["eyebrow"])}</p><h1>{escape(view["title"])}</h1>']
    if view.get('description'):
        body.append(f'<p class="desc">{escape(view["description"])}</p>')
    body.append(f'<p class="notice">{escape(t[notice])}</p></header>')
    toc = [f'<nav class="toc" aria-label="{escape(t["contents"])}"><h2>{escape(t["contents"])}</h2><ul>']
    for number, title, entries in _toc(view, nodes, refs, t):
        toc.append(f'<li><a href="#section-{number}">{_section_title(number, title)}</a>')
        if entries:
            toc.append('<ul>' + ''.join(
                f'<li class="{_classes("entry", _layer_class(layer))}"><a href="#node-{nid}">{escape(name)}</a>'
                + (f'<span class="key">{escape(key)}</span>' if key else '')
                + (f'<span class="note">{escape(t["shared"])}</span>' if shared else '') + '</li>'
                for nid, name, key, layer, shared in entries) + '</ul>')
        toc.append('</li>')
    body.append(''.join(toc) + '</ul></nav>')
    seen = set()
    for number, section in enumerate(view['sections'], 1):
        body.append(f'<section class="doc-section" id="section-{number}"><h2>{_section_title(number, section["title"])}</h2>')
        for nid in section['nodeIds']:
            node = nodes.get(nid)
            title = node['title'] if node else _placeholder(refs[nid], t)[0]
            if nid in seen:
                body.append(f'<p class="{_classes("shared", node and _layer_class(node["layer"]))}"><a href="#node-{nid}">{escape(title)}</a>'
                            f' — {escape(t["shared"])}.</p>')
                continue
            seen.add(nid)
            if node is None:
                body.append(f'<article id="node-{nid}" class="node broken"><h3>{escape(title)}</h3>'
                            f'<p class="notice">{escape(_placeholder(refs[nid], t)[1])}</p>'
                            f'<p class="node-id">{escape(t["node"])} <code>{nid}</code></p></article>')
                continue
            layer = _layer_class(node['layer'])
            classes = ['key', f'layer {layer}' if layer else 'layer', 'type', 'lifecycle', *(['estimate'] if standing(node) == 'estimate' else []), 'revision']
            badges = ''.join(f'<span class="badge {c}">{escape(value)}</span>' for c, value in zip(classes, _badges(node, t, layers)))
            body.extend([f'<article id="node-{nid}" class="{_classes("node", layer)}"><h3>{escape(node["title"])}</h3>',
                         f'<p class="badges">{badges}</p>'])
            if node.get('summary'):
                body.append(f'<p class="summary">{escape(node["summary"])}</p>')
            body.append(html_content(node['content'], t))
            if links.get(nid):
                body.append(f'<p class="links">{escape(t["linksNotice"])}:</p><ul class="links">' + ''.join(
                    f'<li><code>{link["commitOid"]}</code> — {escape(link["actor"])} · {escape(link["recordedAt"])}'
                    f' · {escape(t["changeSet"])} <code>{escape(link["changeSetId"])}</code></li>' for link in links[nid]) + '</ul>')
            body.append(f'<details class="raw"><summary>{escape(t["rawJson"])}</summary>{_h_json(node["content"])}</details>'
                        f'<p class="node-id">{escape(t["node"])} <code>{nid}</code></p></article>')
        body.append('</section>')
    body.append(f'<footer><p>{escape(t["view"])} <code>{escape(view["id"])}</code> · {escape(t["revision"])} {view["revision"]}</p>'
                f'<p>{escape(t["source"])} <code>{source_hash}</code></p></footer>')
    return html_page(view['title'], '\n'.join(body), lang=lang, style=VIEW_STYLE)


def _check_options(format, lang, compact):
    if format not in FORMATS:
        raise ValueError('format must be markdown or html')
    if compact and format != 'markdown':
        raise ValueError('compact is a Markdown form: use it with format markdown')
    if lang not in LANGUAGES:
        raise ValueError('lang must be one of: ' + ', '.join(LANGUAGES))


def render_view(project, view_id, format='markdown', lang='en', compact=False):
    """Render one snapshot; no source updates, execution or model copies.

    compact (Markdown only) leaves out the table of contents, anchors, badge lines and Node ID footers and
    escapes only what would change the Markdown structure; options then carry `compact: true`.

    A valid View renders even when the model has errors: a broken or missing Node
    becomes a placeholder, the result lists it in `brokenReferences`, and
    validation.structural is `failed` (the notice says so). A broken View record
    raises BrokenRecordError. Nothing is repaired.

    sourceHash identifies only this View and its referenced Node documents (and the
    placeholders, when there are any). It is not an approval, history record, or proof
    about unrelated model data. Like format, lang is left out of it: en and ko files of
    one View share the hash, and so do the normal and compact documents.
    """
    _check_options(format, lang, compact)
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        return render_snapshot(root, snapshot, check_snapshot(snapshot), view_id, format, lang, compact=compact)


# The first line of a generated document (after a .claude/rules frontmatter; in the head of an HTML one).
GENERATED_NOTICE = ('<!-- inspan:generated view={view} artifact={artifact} : rendering of the Inspan model, do not '
                    'edit; change the Nodes by Proposal, then run inspan render --doc {path} -->')


def rule_paths(view, nodes):
    """The `paths:` of a .claude/rules generated document: every usable content.appliesTo glob of the View's
    Nodes, in View order, each once. A stored value is read as rule_scope.scope_of reads it (a single string is one
    pattern; prose and invalid globs are skipped), so the file loads for the paths `inspan rules` matches. Empty
    when no Node declares a usable one (generated_docs calls the document invalid)."""
    found = []
    for section in view['sections']:
        for nid in section['nodeIds']:
            scope = scope_of(nodes.get(nid) or {})
            found.extend(text for text, _ in (scope[0] if scope else ()))
    return list(dict.fromkeys(found))


def _frontmatter(paths):
    # A JSON string is a YAML double-quoted scalar.
    return '---\npaths:\n' + ''.join(f'  - {json.dumps(glob, ensure_ascii=False)}\n' for glob in paths) + '---\n'


def render_snapshot(root, snapshot, checked, view_id, format='markdown', lang='en', *, compact=False, generated=None):
    """render_view over a snapshot the caller read under its gate on `root` (`checked`: check_snapshot of it).

    `generated` ({artifactId, path, paths}: report/generated_docs) renders the generated document of a registered
    file: compact Markdown (HTML stays the full document), a first line naming the View, the Artifact and how to
    change it (GENERATED_NOTICE; in the HTML head), a `paths:` frontmatter before it when `paths` is a list
    (.claude/rules), and no linked commits, so a Git link record alone never makes the file stale; sourceHash then
    leaves gitLinks out. Deterministic: the same snapshot gives the same bytes.
    """
    if generated is not None and format == 'markdown':
        compact = True
    _check_options(format, lang, compact)
    errors, warnings = checked.errors, list(checked.warnings)
    query = ModelQuery.from_snapshot(snapshot, checked)
    view = query.get_view(view_id)
    ids = list(dict.fromkeys(nid for section in view['sections'] for nid in section['nodeIds']))
    nodes = {nid: query.nodes[nid] for nid in ids if nid in query.nodes}
    refs = {}
    for nid in ids:
        if nid not in nodes:
            entry = checked.find('node', nid)
            refs[nid] = ({'nodeId': nid, 'state': 'broken', 'path': entry['path'], 'cause': entry['cause']}
                         if entry else {'nodeId': nid, 'state': 'missing'})
    links = _linked_commits(root, list(nodes), warnings) if generated is None else {}
    # Linked commits and placeholders are part of the document, so they join the hash only when shown.
    source_hash = document_hash({'view': view, 'nodes': nodes, **({'gitLinks': links} if links else {}),
                                 **({'brokenReferences': list(refs.values())} if refs else {})})
    t = TEXT[lang]
    notice = 'noticeFailed' if errors else 'notice'
    layers = layer_names(lang)
    if compact:
        content = _compact_markdown_document(view, nodes, source_hash, links, t, refs, notice)
    elif format == 'markdown':
        content = _markdown_document(view, nodes, source_hash, links, t, refs, notice, layers)
    else:
        content = _html_document(view, nodes, source_hash, links, t, lang, refs, notice, layers)
    options = {'lang': lang, **({'compact': True} if compact else {})}
    if generated is not None:
        line = GENERATED_NOTICE.format(view=view['id'], artifact=generated['artifactId'], path=generated['path'])
        if format == 'html':
            content = content.replace('<head>', '<head>' + line, 1)
        else:
            paths = generated.get('paths')
            content = (_frontmatter(paths) if paths is not None else '') + line + '\n\n' + content
        options['generated'] = generated['artifactId']
    validation = {'structural': 'failed' if errors else 'passed', 'semantic': 'unverified',
                  'implementation': 'unverified', 'warnings': warnings, **({'errors': errors} if errors else {})}
    return {'kind': 'rendered_view', 'format': format, 'viewId': view['id'], 'viewRevision': view['revision'],
            'sourceHash': source_hash, 'nodes': [{'id': nid, 'revision': nodes[nid]['revision']} for nid in ids if nid in nodes],
            **({'brokenReferences': list(refs.values())} if refs else {}),
            'validation': validation, 'options': options, 'content': content}
