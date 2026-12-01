"""GUI unified search (GET /api/search): Nodes, registered files and document sections in one answer.

Terms are NFC-normalised, casefolded substrings; rows holding every term come before partial rows;
`content` is searched by its values, never its keys; a file row carries its bound Nodes; each row
has one snippet whose ranges point at the matches; the tables are rebuilt only when the model changes.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import shutil
import tempfile
import unicodedata
import unittest

from test_gui_api import GuiCase, TITLE_NODE
from inspan.gui import api as gui_api
from inspan.gui import overview as gui_overview
from inspan.gui import search as gui_search
from inspan.gui.overview import BulkCache
from inspan.core.model_store import encode_json


def node(nid, key, title, content=None, layer='L2', summary=None, type='requirement'):
    value = {'id': nid, 'key': key, 'layer': layer, 'type': type, 'title': title, 'revision': 1, 'lifecycle': 'draft',
             'content': content or {}}
    if summary is not None:
        value['summary'] = summary
    return value


def edge(eid, source, target, status='confirmed'):
    return {'id': eid, 'from': source, 'to': target, 'type': 'depends_on', 'status': status, 'revision': 1}


def artifact(aid, path, bindings=(), units=()):
    return {'id': aid, 'path': path, 'revision': 1,
            'bindings': [{'nodeId': nid, 'relation': relation, 'status': status, 'reason': 'fixture'}
                         for nid, relation, status in bindings],
            'units': [{'id': f'u_{aid}_{index}', 'kind': 'symbol', 'name': name} for index, name in enumerate(units)]}


def model(nodes=(), edges=(), artifacts=()):
    return SimpleNamespace(nodes={n['id']: n for n in nodes}, edges={e['id']: e for e in edges},
                           artifacts={a['id']: a for a in artifacts})


def tables(query):
    return {'node': gui_search.node_entries(query), 'file': gui_search.file_entries(query)}


def find(query, text, **options):
    return gui_search.search(tables(query), {}, text, **options)


def group(result, kind):
    return next(g for g in result['groups'] if g['kind'] == kind)


def keys(result, kind='node'):
    return [row.get('key') or row.get('path') for row in group(result, kind)['rows']]


class TermTests(unittest.TestCase):
    def test_terms_are_nfc_casefolded_distinct_and_capped(self):
        nfd = unicodedata.normalize('NFD', '출고')
        self.assertNotEqual(nfd, '출고')
        self.assertEqual(gui_search.query_terms(f'  {nfd}\tOutBound 출고 outbound '), ['출고', 'outbound'])
        self.assertEqual(len(gui_search.query_terms(' '.join(f't{i}' for i in range(30)))), gui_search.MAX_TERMS)

    def test_content_leaves_are_values_only(self):
        content = {'status': 'open', 'rules': ['하나', {'max/size': 12, 'note': None, 'ok': True}], 'ratio': 0.5, 'blank': ' '}
        self.assertEqual(gui_search.content_leaves(content),
                         [('/status', 'open'), ('/rules/0', '하나'), ('/rules/1/max~1size', '12'), ('/ratio', '0.5')])


class NodeSearchTests(unittest.TestCase):
    def setUp(self):
        self.query = model(
            nodes=[node('n_a', 'FEAT-001', '출고 지시 생성', {'status': '대기', 'steps': ['피킹 지시', 12]}),
                   node('n_b', 'FEAT-002', '출고 확정', {'description': '지시 없이 확정한다'}, layer='L6'),
                   node('n_c', 'DOM-001', '입고 검수', {'status': 'open', 'rules': ['출고 불가 상태']}, summary='검수 규칙 요약'),
                   node('n_d', 'ARC-001', 'Status API', {'path': '/api/status'}, layer='L4'),
                   node('n_e', 'OUT-001', '재고 이동', {'note': 'FEAT-001 다음 단계'})],
            edges=[edge('e_1', 'n_a', 'n_b'), edge('e_2', 'n_c', 'n_a', 'suggested'), edge('e_3', 'n_a', 'n_d', 'rejected')])

    def test_json_keys_of_content_are_not_searched(self):
        # 'status' is a key of two contents and 'description' of one: only values and labels answer.
        self.assertEqual(keys(find(self.query, 'status')), ['ARC-001'])
        self.assertEqual(group(find(self.query, 'description'), 'node')['total'], 0)
        self.assertEqual(keys(find(self.query, 'open')), ['DOM-001'])
        self.assertEqual(keys(find(self.query, '12')), ['FEAT-001'], 'number leaves are searched')

    def test_all_term_rows_come_before_partial_rows(self):
        result = find(self.query, '출고 지시')
        rows = group(result, 'node')
        self.assertEqual((rows['total'], rows['partialTotal'], rows['more']), (2, 1, 0))
        self.assertEqual(keys(result), ['FEAT-001', 'FEAT-002', 'DOM-001'])
        self.assertEqual([row.get('partial', False) for row in rows['rows']], [False, False, True])
        self.assertEqual(group(find(self.query, '출고'), 'node')['partialTotal'], 0, 'one term has no partial matches')

    def test_ranking_weights_and_stable_order(self):
        # key equal to a term 8; title 5; summary 3; a content value 1 per term.
        result = find(self.query, 'feat-001')
        self.assertEqual([(row['key'], row['score']) for row in group(result, 'node')['rows']], [('FEAT-001', 8), ('OUT-001', 1)])
        self.assertEqual([(row['key'], row['score']) for row in group(find(self.query, '검수'), 'node')['rows']], [('DOM-001', 8)])
        self.assertEqual([(row['key'], row['score']) for row in group(find(self.query, 'feat'), 'node')['rows']],
                         [('FEAT-001', 5), ('FEAT-002', 5), ('OUT-001', 1)], 'equal scores keep key order')

    def test_rows_carry_labels_edge_counts_and_one_snippet(self):
        row = group(find(self.query, '피킹'), 'node')['rows'][0]
        self.assertEqual({k: row[k] for k in ('kind', 'id', 'key', 'title', 'layer', 'type', 'lifecycle')},
                         {'kind': 'node', 'id': 'n_a', 'key': 'FEAT-001', 'title': '출고 지시 생성', 'layer': 'L2',
                          'type': 'requirement', 'lifecycle': 'draft'})
        self.assertEqual(row['edges'], {'confirmed': 1, 'suggested': 1}, 'rejected Edges are not counted')
        self.assertEqual(row['snippet'], {'field': 'content', 'pointer': '/steps/0', 'text': '피킹 지시', 'ranges': [[0, 2]]})
        title = group(find(self.query, '지시 출고'), 'node')['rows'][0]['snippet']
        self.assertEqual((title['field'], title['ranges']), ('title', [[0, 2], [3, 5]]), 'the field holding most terms explains the row')

    def test_layer_filter(self):
        self.assertEqual(keys(find(self.query, '출고', layer='L6')), ['FEAT-002'])

    def test_kind_pages_one_group(self):
        many = model(nodes=[node(f'n_{i:03}', f'K-{i:03}', f'출고 {i}') for i in range(30)] + [node('n_x', 'K-900', '지시')])
        top = find(many, '출고 지시')
        self.assertEqual([(g['kind'], g['available']) for g in top['groups']],
                         [('node', True), ('file', True), ('section', False), ('change', False), ('edge', False)])
        first = group(top, 'node')
        self.assertEqual((first['total'], first['partialTotal'], len(first['rows']), first['more']), (0, 31, 8, 23))
        page = gui_search.search(tables(many), {}, '출고', kind='node', limit=10, offset=25)
        self.assertEqual([g['kind'] for g in page['groups']], ['node'])
        only = page['groups'][0]
        self.assertEqual((only['total'], only['offset'], len(only['rows']), only['more']), (30, 25, 5, 0))
        self.assertEqual(only['rows'][0]['key'], 'K-025')
        # A page that starts in the all-term rows continues into the partial rows.
        mixed = model(nodes=[node('n_1', 'K-1', '출고 지시'), node('n_2', 'K-2', '출고'), node('n_3', 'K-3', '지시')])
        rows = gui_search.search(tables(mixed), {}, '출고 지시', kind='node', limit=2, offset=0)['groups'][0]
        self.assertEqual(([row['key'] for row in rows['rows']], [row.get('partial', False) for row in rows['rows']], rows['more']),
                         (['K-1', 'K-2'], [False, True], 1))
        rest = gui_search.search(tables(mixed), {}, '출고 지시', kind='node', limit=2, offset=2)['groups'][0]
        self.assertEqual(([row['key'] for row in rest['rows']], rest['more']), (['K-3'], 0))


class SnippetTests(unittest.TestCase):
    def test_long_text_is_cut_around_the_first_match_with_moved_ranges(self):
        text = '가' * 200 + ' 출고 지시 ' + '나' * 200
        query = model(nodes=[node('n_a', 'K-1', '제목', {'body': text})])
        found = group(find(query, '출고'), 'node')['rows'][0]['snippet']
        self.assertLessEqual(len(found['text']), gui_search.SNIPPET)
        self.assertTrue(found['text'].startswith('…') and found['text'].endswith('…'))
        self.assertEqual([found['text'][a:b] for a, b in found['ranges']], ['출고'])
        head = group(find(model(nodes=[node('n_a', 'K-1', '제목', {'body': '출고 ' + '나' * 300})]), '출고'), 'node')['rows'][0]['snippet']
        self.assertEqual((head['text'][:2], head['ranges'], head['text'][-1], len(head['text'])), ('출고', [[0, 2]], '…', 119))

    def test_ranges_follow_case_folding_and_line_breaks(self):
        query = model(nodes=[node('n_a', 'K-1', 'Straße Maßstab', {'body': 'line one\nOutBound\tflow'})])
        title = group(find(query, 'strasse'), 'node')['rows'][0]['snippet']
        self.assertEqual((title['text'], title['ranges']), ('Straße Maßstab', [[0, 6]]), 'ß folds to ss: ranges map back to the shown text')
        self.assertEqual(group(find(query, 'ss'), 'node')['rows'][0]['snippet']['ranges'], [[4, 5], [9, 11]], 'ßs folds to sss')
        body = group(find(query, 'outbound'), 'node')['rows'][0]['snippet']
        self.assertEqual((body['text'], body['ranges']), ('line one OutBound flow', [[9, 17]]))

    def test_overlapping_terms_merge_into_one_range(self):
        query = model(nodes=[node('n_a', 'K-1', '출고지시서')])
        self.assertEqual(group(find(query, '출고지 고지시'), 'node')['rows'][0]['snippet']['ranges'], [[0, 4]])


class FileSearchTests(unittest.TestCase):
    def setUp(self):
        nfd_path = unicodedata.normalize('NFD', 'docs/출고/출고명세.md')
        self.query = model(
            nodes=[node('n_a', 'FEAT-001', '출고 지시 생성'), node('n_b', 'ENG-001', '테스트 규칙', layer='L5'),
                   node('n_c', 'ARC-001', '출고 API', layer='L4')],
            artifacts=[artifact('a_1', 'backend/src/outbound/OutboundService.java',
                                [('n_a', 'implements', 'suggested'), ('n_a', 'implements', 'confirmed'), ('n_a', 'verifies', 'suggested'),
                                 ('n_b', 'follows', 'suggested'), ('n_gone', 'implements', 'confirmed')],
                                units=['createOrder', 'cancelOrder', 'OutboundService']),
                       artifact('a_2', 'backend/src/outbound/OutboundController.java', [('n_c', 'implements', 'confirmed')]),
                       artifact('a_3', 'backend/src/inbound/Receiving.java', units=['outboundHint']),
                       artifact('a_4', nfd_path)])

    def test_a_class_name_finds_its_file_and_the_bound_nodes(self):
        result = find(self.query, 'OutboundService')
        self.assertEqual(group(result, 'node')['total'], 0, 'no Node text mentions the class')
        rows = group(result, 'file')['rows']
        self.assertEqual([row['path'] for row in rows], ['backend/src/outbound/OutboundService.java'])
        row = rows[0]
        self.assertEqual((row['name'], row['nodeTotal'], row['nodeCounts']), ('OutboundService.java', 2, {'confirmed': 1, 'suggested': 1}))
        self.assertEqual(row['nodes'], [
            {'id': 'n_a', 'key': 'FEAT-001', 'title': '출고 지시 생성', 'layer': 'L2', 'type': 'requirement',
             'bindings': [{'relation': 'implements', 'status': 'confirmed'}, {'relation': 'verifies', 'status': 'suggested'}]},
            {'id': 'n_b', 'key': 'ENG-001', 'title': '테스트 규칙', 'layer': 'L5', 'type': 'requirement',
             'bindings': [{'relation': 'follows', 'status': 'suggested'}]}])
        self.assertEqual(row['snippet'], {'field': 'path', 'text': 'backend/src/outbound/OutboundService.java', 'ranges': [[21, 36]]})
        self.assertEqual((row['units'], row['unitMatches'], row['unitTotal']), (['OutboundService'], 1, 3))

    def test_file_name_unit_name_and_path_weights(self):
        # file name 5 (+ unit name 4), unit name 4, path 3 only when the name does not hold the term.
        result = find(self.query, 'outbound')
        self.assertEqual([(row['name'], row['score']) for row in group(result, 'file')['rows']],
                         [('OutboundService.java', 9), ('OutboundController.java', 5), ('Receiving.java', 4)])
        self.assertEqual([(row['name'], row['score']) for row in group(find(self.query, 'backend/src/in'), 'file')['rows']],
                         [('Receiving.java', 3)])
        unit = group(find(self.query, 'cancel'), 'file')['rows'][0]
        self.assertEqual((unit['units'], unit['snippet']), (['cancelOrder'], {'field': 'unit', 'text': 'cancelOrder', 'ranges': [[0, 6]]}))

    def test_nfd_paths_and_nfd_queries_match(self):
        nfc, nfd = '출고명세', unicodedata.normalize('NFD', '출고명세')
        for typed in (nfc, nfd):
            rows = group(find(self.query, typed), 'file')['rows']
            self.assertEqual([row['path'] for row in rows], ['docs/출고/출고명세.md'], 'the row shows the NFC path')
            self.assertEqual(rows[0]['snippet']['ranges'], [[8, 12]])

    def test_a_file_without_nodes_and_the_layer_filter(self):
        row = group(find(self.query, 'receiving'), 'file')['rows'][0]
        self.assertEqual((row['nodeTotal'], row['nodes']), (0, []))
        self.assertEqual([row['name'] for row in group(find(self.query, 'outbound', layer='L5'), 'file')['rows']], ['OutboundService.java'])
        self.assertEqual(group(find(self.query, 'outbound', layer='L5'), 'file')['rows'][0]['nodes'][0]['key'], 'ENG-001',
                         'Nodes of the asked layer lead the short list')

    def test_only_the_short_node_list_travels(self):
        nodes = [node(f'n_{i}', f'K-{i:02}', f'Node {i}') for i in range(9)]
        query = model(nodes=nodes, artifacts=[artifact('a_1', 'src/big.py', [(n['id'], 'implements', 'confirmed') for n in nodes])])
        row = group(find(query, 'big.py'), 'file')['rows'][0]
        self.assertEqual((row['nodeTotal'], len(row['nodes'])), (9, gui_search.LABELS))


class SectionEntryTests(unittest.TestCase):
    def test_sections_match_heading_and_path_and_list_reflected_nodes(self):
        query = model(nodes=[node('n_a', 'FEAT-001', '출고 지시 생성')], artifacts=[artifact('a_1', 'src/Outbound.java')])
        source_map = {'files': [{'fileId': 'f_doc', 'split': 'headings'}, {'fileId': 'f_code', 'split': 'whole'},
                                {'fileId': 'f_note', 'split': 'whole'}],
                      'sections': [
                          {'id': 'sec_1', 'fileId': 'f_doc', 'path': 'docs/출고.md', 'headingPath': ['출고 규칙', '지시 수신'],
                           'state': 'reflected', 'exactNodeIds': ['n_a', 'n_gone']},
                          {'id': 'sec_2', 'fileId': 'f_doc', 'path': 'docs/출고.md', 'headingPath': ['출고 규칙', '확정'],
                           'state': 'pending', 'exactNodeIds': []},
                          {'id': 'sec_3', 'fileId': 'f_code', 'path': 'src/Outbound.java', 'headingPath': [], 'state': 'reflected',
                           'exactNodeIds': ['n_a']},
                          {'id': 'sec_4', 'fileId': 'f_note', 'path': 'notes/outbound.txt', 'headingPath': [], 'state': 'pending',
                           'exactNodeIds': []}]}
        entries = gui_search.section_entries(query, source_map)
        self.assertEqual([entry.row['id'] for entry in entries], ['sec_1', 'sec_2', 'sec_4'],
                         'a whole-file section of a registered file is left to the file group')
        result = gui_search.search({'section': entries}, {}, '지시', kind='section')
        row = result['groups'][0]['rows'][0]
        self.assertEqual({k: row[k] for k in ('kind', 'id', 'path', 'heading', 'wholeFile', 'state', 'nodeTotal', 'score')},
                         {'kind': 'section', 'id': 'sec_1', 'path': 'docs/출고.md', 'heading': '출고 규칙 / 지시 수신',
                          'wholeFile': False, 'state': 'reflected', 'nodeTotal': 1, 'score': 5})
        self.assertEqual(row['nodes'], [{'id': 'n_a', 'key': 'FEAT-001', 'title': '출고 지시 생성', 'layer': 'L2', 'type': 'requirement'}])
        self.assertEqual(row['snippet'], {'field': 'heading', 'text': '출고 규칙 / 지시 수신', 'ranges': [[8, 10]]})
        # A parent heading or the document path scores like a path (3); the own heading 5.
        ranked = gui_search.search({'section': entries}, {}, '출고', kind='section')['groups'][0]['rows']
        self.assertEqual([(r['id'], r['score']) for r in ranked], [('sec_1', 3), ('sec_2', 3)])
        whole = gui_search.search({'section': entries}, {}, 'outbound', kind='section')['groups'][0]['rows']
        self.assertEqual([(r['id'], r['wholeFile'], r['heading'], r['snippet']['field']) for r in whole], [('sec_4', True, '', 'path')])

    def test_a_whole_file_is_the_registered_file_by_where_it_lies_not_by_how_the_index_spells_it(self):
        query = model(artifacts=[artifact('a_1', 'src/Outbound.java'), artifact('a_2', 'docs/guide.txt')])
        source_map = {'files': [{'fileId': 'f_sub', 'split': 'whole'}, {'fileId': 'f_out', 'split': 'whole'},
                                {'fileId': 'f_doc', 'split': 'headings'}],
                      'sections': [
                          # The index was scanned from <app>/src: it names the registered file by a shorter path.
                          {'id': 'sec_sub', 'fileId': 'f_sub', 'path': 'Outbound.java', 'headingPath': [], 'state': 'pending',
                           'exactNodeIds': []},
                          # A folder elsewhere holds its own docs/guide.txt: the same spelling, another file.
                          {'id': 'sec_out', 'fileId': 'f_out', 'path': 'docs/guide.txt', 'headingPath': [], 'state': 'pending',
                           'exactNodeIds': []},
                          # A document cut by headings is never taken for the registered file, wherever it lies.
                          {'id': 'sec_doc', 'fileId': 'f_doc', 'path': 'src/Outbound.java', 'headingPath': ['H'], 'state': 'pending',
                           'exactNodeIds': []}]}
        places = {'f_sub': 'src/Outbound.java', 'f_out': None}
        self.assertEqual([entry.row['id'] for entry in gui_search.section_entries(query, source_map, places)],
                         ['sec_out', 'sec_doc'])
        self.assertEqual([entry.row['id'] for entry in gui_search.section_entries(query, source_map)],
                         ['sec_sub', 'sec_doc'], 'without the places the index root is taken for the application folder')


class SearchPayloadTests(GuiCase):
    """The fixture project: five Nodes about 사건 상태, src/feature.py and tests/test_feature.py bound to FEAT-012."""

    def test_groups_rows_and_no_cli_twin(self):
        payload = gui_api.search_payload(self.ctx, '사건 관리')
        self.assertNotIn('cli', payload['gui'], 'the unified search is not inspan search')
        self.assertEqual(payload['gui']['snapshotHash'], self.ctx.cache.snapshot_hash)
        result = payload['result']
        self.assertEqual((result['terms'], result['kind'], [g['kind'] for g in result['groups']]),
                         (['사건', '관리'], None, ['node', 'file', 'section', 'change', 'edge']))  # change and edge from P4: tests/test_gui_history.py
        nodes = group(result, 'node')
        self.assertEqual((nodes['total'], nodes['partialTotal']), (1, 4))
        self.assertEqual(nodes['rows'][0]['id'], TITLE_NODE)
        self.assertEqual(group(result, 'section'), {'kind': 'section', 'available': False, 'total': 0, 'partialTotal': 0, 'offset': 0,
                                                    'rows': [], 'more': 0})
        files = group(gui_api.search_payload(self.ctx, 'FEATURE.py')['result'], 'file')
        self.assertEqual([(row['path'], [n['key'] for n in row['nodes']], row['nodes'][0]['bindings']) for row in files['rows']],
                         [('src/feature.py', ['FEAT-012'], [{'relation': 'implements', 'status': 'confirmed'}]),
                          ('tests/test_feature.py', ['FEAT-012'], [{'relation': 'verifies', 'status': 'confirmed'}])])
        # The old search matched JSON keys of content: every Node with a `description` answered.
        self.assertEqual(group(gui_api.search_payload(self.ctx, 'description')['result'], 'node')['total'], 0)

    def test_parameters_are_validated(self):
        for call in (lambda: gui_api.search_payload(self.ctx, ''),
                     lambda: gui_api.search_payload(self.ctx, None),
                     lambda: gui_api.search_payload(self.ctx, '사건', kind='edges'),
                     lambda: gui_api.search_payload(self.ctx, '사건', layer='L9'),
                     lambda: gui_api.search_payload(self.ctx, '사건', '51'),
                     lambda: gui_api.search_payload(self.ctx, '사건', offset='-1'),
                     lambda: gui_api.search_payload(self.ctx, '사건', offset='x')):
            with self.assertRaises(ValueError):
                call()
        page = gui_api.search_payload(self.ctx, '사건', '2', 'node', None, '1')['result']
        self.assertEqual(([g['kind'] for g in page['groups']], page['groups'][0]['offset'], len(page['groups'][0]['rows'])),
                         (['node'], 1, 2))
        self.assertEqual([row['layer'] for row in gui_api.search_payload(self.ctx, '사건', layer='L4')['result']['groups'][0]['rows']], ['L4'])
        self.assertFalse(gui_api.search_payload(self.ctx, '사건', kind='section')['result']['groups'][0]['available'])

    def test_tables_are_built_once_per_model_generation(self):
        first = gui_api.search_payload(self.ctx, '사건')
        self.assertFalse(first['gui']['cached'])
        nodes = self.ctx.search_index.model[1]['node']
        again = gui_api.search_payload(self.ctx, '상태')
        self.assertTrue(again['gui']['cached'])
        self.assertIs(self.ctx.search_index.model[1]['node'], nodes, 'a keystroke scans the same tables')
        self.assertEqual(group(gui_api.search_payload(self.ctx, '접수창구')['result'], 'node')['total'], 0)
        self.retitle(TITLE_NODE, '접수창구 관리')
        self.ctx.cache.current(force=True)
        changed = gui_api.search_payload(self.ctx, '접수창구')
        self.assertFalse(changed['gui']['cached'], 'a new model generation rebuilds the tables')
        self.assertEqual([row['id'] for row in group(changed['result'], 'node')['rows']], [TITLE_NODE])
        self.assertEqual(changed['gui']['generation'], first['gui']['generation'] + 1)

    def bulk(self, folder=None, work='bulk-work'):
        from inspan.core.bulk_input import scan_folder, classify_by_rules, build_index
        from inspan.intake.ledger import ledger_init
        if folder is None:
            folder = Path(self.project).parent / 'bulk-docs'
            folder.mkdir()
            (folder / 'a.md').write_text('# 사건 접수\n본문.\n\n## 접수 창구\n둘째 본문.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        work = Path(self.project).parent / work
        work.mkdir()
        ledger_path, index_path = work / 'ledger.json', work / 'index.json'
        ledger_path.write_bytes(encode_json(ledger_init(index, self.project)))
        index_path.write_bytes(encode_json(index))
        self.ctx.bulk, self.ctx.bulk_cache = (ledger_path, index_path), BulkCache()
        return ledger_path, index_path

    def test_sections_answer_only_with_a_ledger_and_follow_its_files(self):
        ledger_path, index_path = self.bulk()
        payload = gui_api.search_payload(self.ctx, '창구')
        sections = group(payload['result'], 'section')
        self.assertTrue(sections['available'])
        self.assertEqual([(row['path'], row['heading'], row['nodeTotal'], row['snippet']['ranges']) for row in sections['rows']],
                         [('a.md', '사건 접수 / 접수 창구', 0, [[11, 13]])])
        entries = self.ctx.search_index.sections[1]
        self.assertTrue(gui_api.search_payload(self.ctx, '접수')['gui']['cached'])
        self.assertIs(self.ctx.search_index.sections[1], entries, 'the ledger and index are not read again per keystroke')
        # A ledger moved away: Nodes and files still answer, the section group says why it cannot.
        moved = ledger_path.with_name('ledger.moved.json')
        ledger_path.rename(moved)
        broken = gui_api.search_payload(self.ctx, '사건')['result']
        self.assertEqual(group(broken, 'node')['total'], 5)
        lost = group(broken, 'section')
        self.assertEqual((lost['available'], lost['rows'], lost['error']['code']), (False, [], 'INVALID_INPUT'))
        self.assertIn('input file not found', lost['error']['message'])
        moved.rename(ledger_path)
        self.assertTrue(group(gui_api.search_payload(self.ctx, '창구')['result'], 'section')['available'])

    def found(self, text):
        result = gui_api.search_payload(self.ctx, text)['result']
        return {kind: [(row['path'], row.get('wholeFile')) for row in group(result, kind)['rows']] for kind in ('file', 'section')}

    def test_a_registered_file_answers_once_wherever_the_index_was_scanned_from(self):
        # src/feature.py and tests/test_feature.py are registered Artifacts (GuiCase). The index root is the application folder.
        self.bulk(Path(self.project).parent, 'work-app')
        self.assertEqual(self.found('feature'), {'file': [('src/feature.py', None), ('tests/test_feature.py', None)], 'section': []})
        # The same files indexed from <app>/src: the index calls the registered file `feature.py`.
        self.bulk(Path(self.project).parent / 'src', 'work-src')
        self.assertEqual(self.found('feature'), {'file': [('src/feature.py', None), ('tests/test_feature.py', None)], 'section': []})

    def test_a_document_elsewhere_is_found_although_a_registered_file_has_its_path(self):
        outside = Path(tempfile.mkdtemp())  # a design folder kept outside the application
        self.addCleanup(shutil.rmtree, outside, True)
        (outside / 'src').mkdir()
        (outside / 'src' / 'feature.py').write_text('legacy note without headings\n', encoding='utf-8')
        self.bulk(outside, 'work-outside')
        self.assertEqual(self.found('feature')['section'], [('src/feature.py', True)])

    def test_the_source_map_is_read_only_for_the_section_group_and_a_failed_read_is_remembered(self):
        ledger_path, _ = self.bulk()
        with patch('inspan.gui.overview.bulk_search_sources', wraps=gui_overview.bulk_search_sources) as read:
            for kind in ('node', 'file'):
                page = gui_api.search_payload(self.ctx, '사건', kind=kind)['result']
                self.assertEqual([g['kind'] for g in page['groups']], [kind])
            self.assertEqual(read.call_count, 0, 'a Node or file page never pays for the source map')
            self.assertIsNone(self.ctx.search_index.sections)
            self.assertTrue(group(gui_api.search_payload(self.ctx, '창구')['result'], 'section')['available'])
            self.assertTrue(group(gui_api.search_payload(self.ctx, '창구', kind='section')['result'], 'section')['rows'])
            self.assertEqual(read.call_count, 1)
            moved = ledger_path.with_name('ledger.moved.json')
            ledger_path.rename(moved)
            for _ in range(3):  # a ledger that cannot be read is not tried again on every keystroke
                lost = group(gui_api.search_payload(self.ctx, '사건')['result'], 'section')
                self.assertEqual((lost['available'], lost['error']['code']), (False, 'INVALID_INPUT'))
            self.assertEqual(read.call_count, 2)
            self.assertTrue(gui_api.search_payload(self.ctx, '사건')['gui']['cached'])
            moved.rename(ledger_path)  # the file is back: its stat differs from "missing", so it is read again
            self.assertTrue(group(gui_api.search_payload(self.ctx, '창구')['result'], 'section')['available'])
            self.assertEqual(read.call_count, 3)


if __name__ == '__main__':
    unittest.main()
