"""The source map as a document: `inspan bulk map --format markdown|html` and the GUI's `source-map` report.

One file section per indexed document with its counted sections, the Nodes that came from it
(exact: cited by operation sourceRefs; approx: written by the batch without a citation, with the
closest heading as a hint) and the open questions copied into the ledger. The input is the
result of `ledger.source_map`; nothing here reads the model or the sources again.
"""
import html

from ..core.model_store import document_hash
from ..report.renderer import REPORT_STYLE
from ..report.view_renderer import html_page

LANGUAGES = ('en', 'ko')
FORMATS = ('markdown', 'html')
TEXT = {
    'en': {
        'title': 'Source map', 'eyebrow': 'Inspan · Report', 'generated': 'source-map · generated {at} · ledger revision {rev}',
        'root': 'root', 'project': 'project',
        'summary': 'files {files} · counted sections {sections} · Nodes {nodes} (exact {exact}, approx {approx}) · '
                   'open questions {questions} (blocking {blocking})',
        'fileLine': '{cls} · sections {sections} ({states}) · Nodes exact {exact}, approx {approx} · questions {questions}',
        'none': 'none', 'section': 'section', 'state': 'state', 'batch': 'batch', 'exactNodes': 'exact Nodes', 'dash': '—',
        'approxLine': 'Batch {batch} wrote {n} Nodes without citing a section (approx; ← the batch section sharing most '
                      'heading words, a hint):',
        'questions': 'Open questions', 'blocking': 'blocking', 'nodes': 'Nodes', 'preamble': '(preamble)', 'wholeFile': '(whole file)',
        'notes': 'Notes',
    },
    'ko': {
        'title': '문서 → 모델 대응표', 'eyebrow': 'Inspan · 보고서', 'generated': 'source-map · 생성 {at} · 장부 revision {rev}',
        'root': '원문 폴더', 'project': '프로젝트',
        'summary': '문서 {files} · 세는 구역 {sections} · Node {nodes}(정확 {exact}, 추정 {approx}) · '
                   '열린 질문 {questions}(차단 {blocking})',
        'fileLine': '{cls} · 구역 {sections}({states}) · Node 정확 {exact}, 추정 {approx} · 질문 {questions}',
        'none': '없음', 'section': '구역', 'state': '상태', 'batch': '묶음', 'exactNodes': '정확 Node', 'dash': '—',
        'approxLine': '묶음 {batch}이 구역 인용 없이 쓴 Node {n}개(추정; ← 제목 단어가 가장 겹치는 묶음 구역, 힌트):',
        'questions': '열린 질문', 'blocking': '차단', 'nodes': 'Node', 'preamble': '(서문)', 'wholeFile': '(파일 전체)',
        'notes': '주석',
    },
}
CLASS_NAMES = {'en': {'design': 'design', 'reference': 'reference'}, 'ko': {'design': '설계', 'reference': '참고'}}
# The map's notes (`ledger.source_map`) in other languages, keyed by the English note; a note not
# listed here (for example one added later) is shown as written.
NOTES = {'ko': {
    'exact: an operation of a live ChangeSet cites the section in its sourceRefs (its section ID, or for a scan index '
    'scan:f_<file> / scan:sf_<fact> inside it). approx: the batch\'s ChangeSet wrote the Node without citing any '
    'section (a Node exact only through a cited Artifact keeps it as its origin); bestSectionId is the batch section '
    'sharing most heading words with the Node title, a hint and not ownership.':
        'exact(정확): 살아 있는 ChangeSet의 operation이 sourceRefs로 그 구역을 인용했습니다(구역 ID, 또는 scan 색인이면 '
        '그 안의 scan:f_<파일>·scan:sf_<사실>). approx(추정): 묶음의 '
        'ChangeSet이 구역을 인용하지 않고 Node를 썼습니다(인용된 Artifact로만 exact인 Node도 이를 출처로 유지합니다). bestSectionId는 Node 제목과 제목 단어가 가장 많이 겹치는 묶음 '
        '구역으로, 힌트일 뿐 소유 관계가 아닙니다.',
    'A file\'s approxNodeIds are the uncited Nodes whose bestSectionId lies in the file, plus every uncited Node without '
    'a hint of every batch that touched the file.':
        '파일의 approxNodeIds는 bestSectionId가 그 파일에 있는 인용 없는 Node와, 그 파일을 다룬 모든 묶음에서 힌트가 없는 '
        '인용 없는 Node 전부입니다.',
    'questions are the batches\' copies of their Proposals (bulk link --proposal-file); relatedNodeIds come from the '
    'applied ChangeSet\'s operation IDs, sectionIds from section IDs written in the question text. An answer goes into a '
    'new Proposal; nothing here records it.':
        '질문은 각 묶음이 보관한 Proposal 사본(bulk link --proposal-file)에서 옵니다. relatedNodeIds는 반영된 ChangeSet의 '
        'operation ID에서, sectionIds는 질문 본문에 적힌 구역 ID에서 얻습니다. 답은 새 Proposal에 담으며 여기에는 '
        '기록되지 않습니다.',
}}


def source_identity(result, lang='en'):
    """sourceHash of the document: the map itself (ledger, index and model state) and the language."""
    return document_hash({'report': 'source-map', 'lang': lang, 'data': result})


def _timestamp():
    from ..core.apply_engine import timestamp
    return timestamp()


def _where(section, t, whole=frozenset()):
    """Heading path; a section without one is the whole file (code and other unsplit text) or a Markdown preamble."""
    return ' / '.join(section['headingPath']) or (t['wholeFile'] if section['fileId'] in whole else t['preamble'])


def _label(nodes, node_id):
    node = nodes.get(node_id)
    return f"{node['key']} {node['title']}" if node else node_id


def _blocks(result, t, lang):
    """The document as blocks shared by both formats: ('h2', text), ('p', text), ('table', headers, rows), ('list', items)."""
    nodes = result['nodes']
    sections = {section['id']: section for section in result['sections']}
    whole = {file['fileId'] for file in result['files'] if file.get('split') == 'whole'}
    counts = result['counts']
    blocks = [('p', t['summary'].format(files=counts['files'], sections=counts['sections'], nodes=counts['nodes']['total'],
                                       exact=counts['nodes']['exact'], approx=counts['nodes']['approx'],
                                       questions=counts['questions']['total'], blocking=counts['questions']['blocking']))]
    for file in result['files']:
        states = ', '.join(f'{state} {count}' for state, count in file['states'].items() if count) or t['none']
        blocks.append(('h2', file['path']))
        blocks.append(('p', t['fileLine'].format(cls=CLASS_NAMES[lang].get(file['classification'], file['classification']),
                                                 sections=file['sections'], states=states, exact=len(file['exactNodeIds']),
                                                 approx=len(file['approxNodeIds']), questions=file['questions'])))
        own = [section for section in result['sections'] if section['fileId'] == file['fileId']]
        if own:
            blocks.append(('table', [t['section'], t['state'], t['batch'], t['exactNodes']],
                           [[_where(section, t, whole), section['state'], ', '.join(section['batchIds']) or t['dash'],
                             '; '.join(_label(nodes, node_id) for node_id in section['exactNodeIds']) or t['dash']] for section in own]))
        if file['approxNodeIds']:
            by_batch = {}
            for node_id in file['approxNodeIds']:
                by_batch.setdefault(nodes[node_id]['approx']['batchId'], []).append(node_id)
            for batch_id, ids in sorted(by_batch.items()):
                ids.sort(key=lambda node_id: (nodes[node_id]['key'], node_id))
                blocks.append(('p', t['approxLine'].format(batch=batch_id, n=len(ids))))
                items = []
                for node_id in ids:
                    best = nodes[node_id]['approx']['bestSectionId']
                    hint = ''
                    if best in sections:
                        other = sections[best]['fileId'] != file['fileId']
                        hint = f" ← {_where(sections[best], t, whole)}" + (f" ({sections[best]['path']})" if other else '')
                    items.append(_label(nodes, node_id) + hint)
                blocks.append(('list', items))
    if result['questions']:
        blocks.append(('h2', t['questions']))
        items = []
        for question in result['questions']:
            paths = ', '.join(sorted({sections[s]['path'] for s in question['sectionIds'] if s in sections}))
            head = f"{question['id']} ({question['batchId']}{', ' + t['blocking'] if question['blocking'] else ''}{'; ' + paths if paths else ''})"
            related = '; '.join(_label(nodes, node_id) for node_id in question['relatedNodeIds'])
            items.append((head, question['text'], related))
        blocks.append(('questions', items))
    blocks.append(('h2', t['notes']))
    blocks.append(('list', [NOTES.get(lang, {}).get(note, note) for note in result['notes']]))
    return blocks


def _markdown(result, blocks, t, generated_at):
    lines = [f"# {t['title']}", '', f"- {t['root']}: `{result['root']}`", f"- {t['project']}: `{result['project']}`",
             f"- {t['generated'].format(at=generated_at, rev=result['ledgerRevision'])}", '']
    for block in blocks:
        kind = block[0]
        if kind == 'h2':
            lines += [f'## {block[1]}', '']
        elif kind == 'p':
            lines += [block[1], '']
        elif kind == 'table':
            lines.append('| ' + ' | '.join(block[1]) + ' |')
            lines.append('| ' + ' | '.join('---' for _ in block[1]) + ' |')
            lines += ['| ' + ' | '.join(cell.replace('|', '\\|') for cell in row) + ' |' for row in block[2]]
            lines.append('')
        elif kind == 'list':
            lines += [f'- {item}' for item in block[1]] + ['']
        elif kind == 'questions':
            for head, text, related in block[1]:
                lines.append(f'- **{head}**: {text}')
                if related:
                    lines.append(f"  - {t['nodes']}: {related}")
            lines.append('')
    return '\n'.join(lines).rstrip('\n') + '\n'


def _html(result, blocks, t, generated_at, lang, source_hash):
    esc = html.escape
    body = [f"<header><p class=\"eyebrow\">{esc(t['eyebrow'])}</p>", f"<h1>{esc(t['title'])}</h1>",
            f"<p class=\"meta\">{esc(t['generated'].format(at=generated_at, rev=result['ledgerRevision']))}</p>",
            f"<p class=\"meta\">{esc(t['root'])}: <code>{esc(result['root'])}</code> · {esc(t['project'])}: <code>{esc(result['project'])}</code>"
            f" · Source: <code>{source_hash}</code></p></header>"]
    number = 0
    for block in blocks:
        kind = block[0]
        if kind == 'h2':
            if number:
                body.append('</section>')
            number += 1
            body.append(f'<section id="s{number}"><h2>{number}. {esc(block[1])}</h2>')
        elif kind == 'p':
            body.append(f'<p>{esc(block[1])}</p>')
        elif kind == 'table':
            head = ''.join(f'<th>{esc(cell)}</th>' for cell in block[1])
            rows = ''.join('<tr>' + ''.join(f'<td>{esc(cell)}</td>' for cell in row) + '</tr>' for row in block[2])
            body.append(f'<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>')
        elif kind == 'list':
            body.append('<ul>' + ''.join(f'<li>{esc(item)}</li>' for item in block[1]) + '</ul>' if block[1]
                        else f"<p>{esc(t['none'])}</p>")
        elif kind == 'questions':
            items = []
            for head, text, related in block[1]:
                extra = f"<p class=\"note\">{esc(t['nodes'])}: {esc(related)}</p>" if related else ''
                items.append(f'<li><strong>{esc(head)}</strong><p>{esc(text)}</p>{extra}</li>')
            body.append('<ul>' + ''.join(items) + '</ul>')
    if number:
        body.append('</section>')
    return html_page(t['title'], '\n'.join(body), lang=lang, style=REPORT_STYLE)


def render_source_map(result, format='markdown', lang='en', *, generated_at=None):
    """The source-map document for one `ledger.source_map` result; the envelope matches `render_report`."""
    if format not in FORMATS:
        raise ValueError('format must be markdown or html')
    if lang not in LANGUAGES:
        raise ValueError(f'lang must be one of: {", ".join(LANGUAGES)}')
    t = TEXT[lang]
    generated_at = generated_at or _timestamp()
    source_hash = source_identity(result, lang)
    blocks = _blocks(result, t, lang)
    content = (_markdown(result, blocks, t, generated_at) if format == 'markdown'
               else _html(result, blocks, t, generated_at, lang, source_hash))
    return {'kind': 'design_report', 'report': 'source-map', 'format': format, 'generatedAt': generated_at,
            'ledgerHash': result['ledgerHash'], 'indexHash': result['indexHash'], 'sourceHash': source_hash,
            'options': {'lang': lang},
            'validation': {'structural': 'not_applicable', 'semantic': 'unverified', 'implementation': 'unverified'},
            'warnings': [], 'content': content}
