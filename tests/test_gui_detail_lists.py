"""The detail answer's lists: DETAIL_ROWS rows each, true totals, and GET /api/nodes/{id}/list for the rest.

The hub is the generated Node of tests/test_gui_focus.py (GeneratedCase.long): 851 Edges, 280 impact
candidates, 1,203 reference slots, 320 files and 285 suggested-only neighbours.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from unittest.mock import patch
from urllib.parse import urlencode

from project_support import BROKEN_NODE, broken_project
import test_gui_focus
from test_gui_review import PRD, ReviewCase
from inspan.gui import api as gui_api
from inspan.core.query import ModelQuery
from inspan.core.model_store import encode_json

CHANGED = ['/content']


class HubCase(test_gui_focus.GeneratedCase):
    def whole(self, kind, paths=None):
        return gui_api._detail_list(ModelQuery(self.project), self.long, kind, paths)

    def list_path(self, node_id=None, **arguments):
        query = urlencode([(key, item) for key, value in arguments.items() for item in (value if isinstance(value, list) else [value])])
        return f'/api/nodes/{node_id or self.long}/list?{query}'

    def pages(self, kind, limit, paths=None):
        rows, offset = [], 0
        while True:
            page = self.get(self.list_path(kind=kind, offset=offset, limit=limit, **({'changedPath': paths} if paths else {})))['result']
            self.assertEqual((page['kind'], page['offset'], page['limit']), (kind, offset, limit))
            self.assertLessEqual(len(page['rows']), limit)
            rows += page['rows']
            offset += limit
            if offset >= page['total']:
                return rows, page['total']


class DetailListTests(HubCase):
    def test_each_list_carries_its_first_rows_and_counts_every_row(self):
        detail = self.get(f'/api/nodes/{self.long}')
        result, gui = detail['result'], detail['gui']
        carried = {'edges': result['edges'], 'impact': result['impact'], 'references': result['references']['references'],
                   'views': result['views'], 'artifacts': result['artifacts'], 'suggestedNeighbors': gui['suggestedNeighbors']}
        self.assertEqual(set(gui['lists']), set(gui_api.DETAIL_LISTS))
        totals = {}
        for kind in gui_api.DETAIL_LISTS:
            whole = self.whole(kind)
            self.assertEqual(carried[kind], whole[:gui_api.DETAIL_ROWS], kind)
            self.assertEqual((gui['lists'][kind]['total'], gui['lists'][kind]['shown']), (len(whole), len(carried[kind])), kind)
            totals[kind] = len(whole)
        self.assertEqual(totals, {'edges': 851, 'impact': 280, 'references': 1203, 'views': 0, 'artifacts': 320, 'suggestedNeighbors': 285})
        self.assertEqual(gui_api.DETAIL_ROWS, 200)
        # What a tab counts over the whole list, not over the rows carried.
        query = ModelQuery(self.project)
        edges = query.get_edges(self.long, 'both')
        for side, end in (('in', 'to'), ('out', 'from')):
            mine = [edge for edge in edges if edge[end] == self.long]
            self.assertEqual(gui['lists']['edges'][side]['total'], len(mine), side)
            self.assertEqual(sum(gui['lists']['edges'][side]['types'].values()), len(mine), side)
        slots = query.get_node_references(self.long)['references']
        self.assertEqual(gui['lists']['references']['byEntity'],
                         {entity: sum(1 for slot in slots if slot['entity'] == entity) for entity in ('edge', 'view', 'artifact')})
        self.assertEqual(gui['lists']['artifacts']['bindings'],
                         sum(1 for item in query.get_artifacts(self.long) for b in item['bindings'] if b['nodeId'] == self.long))
        self.assertEqual(result['references']['nodeId'], self.long)
        # Labels and briefs name the Nodes of the rows carried, and no other.
        ends = {edge['to'] if edge['from'] == self.long else edge['from'] for edge in result['edges']}
        self.assertEqual(set(gui['neighbors']), ends | {item['nodeId'] for item in result['impact']})
        self.assertLessEqual(set(gui['neighborSummaries']), ends)

    def test_edges_come_confirmed_first_then_by_the_neighbours_key_as_on_the_connections_tab(self):
        edges = self.get(f'/api/nodes/{self.long}')['result']['edges']
        nodes = ModelQuery(self.project).nodes
        rank = {'confirmed': 0, 'suggested': 1}
        order = [(rank.get(e['status'], 2), nodes[e['to'] if e['from'] == self.long else e['from']]['key']) for e in edges]
        self.assertEqual(order, sorted(order))
        self.assertTrue(all(edge['status'] == 'confirmed' for edge in edges), 'the first page of a hub is its confirmed links')
        whole = self.whole('edges')
        self.assertEqual([edge['status'] for edge in whole[-3:]], ['rejected'] * 3)

    def test_the_pages_one_after_another_give_each_whole_list_once(self):
        for kind in gui_api.DETAIL_LISTS:
            for limit in (gui_api.DETAIL_ROWS, 37):
                rows, total = self.pages(kind, limit)
                self.assertEqual(rows, self.whole(kind), (kind, limit))
                self.assertEqual(total, len(rows))
        first = self.get(self.list_path(kind='edges'))
        self.assertEqual(first['result']['rows'], self.get(f'/api/nodes/{self.long}')['result']['edges'])
        ends = {edge['to'] if edge['from'] == self.long else edge['from'] for edge in first['result']['rows']}
        self.assertEqual(set(first['gui']['neighbors']), ends)
        self.assertLessEqual(set(first['gui']['neighborSummaries']), ends)
        self.assertEqual(first['gui']['snapshotHash'], self.get('/api/project')['result']['snapshotHash'])
        self.assertEqual(first['gui']['cli'], self.ctx.cli('edges', '--node', self.long))
        far = self.get(self.list_path(kind='edges', offset=851))['result']
        self.assertEqual((far['total'], far['rows']), (851, []), 'past the end: no rows')

    def test_the_impact_narrowed_by_a_changed_path_is_capped_and_paged_the_same_way(self):
        whole = ModelQuery(self.project).impact(self.long, CHANGED)
        self.assertGreater(len(whole), gui_api.DETAIL_ROWS)
        narrowed = self.get(f'/api/nodes/{self.long}/impact?changedPath=/content')
        self.assertEqual(narrowed['result'], whole[:gui_api.DETAIL_ROWS])
        self.assertEqual(narrowed['gui']['lists'], {'impact': {'total': len(whole), 'shown': gui_api.DETAIL_ROWS}})
        self.assertEqual(set(narrowed['gui']['neighbors']), {item['nodeId'] for item in narrowed['result']})
        rows, total = self.pages('impact', 90, CHANGED)
        self.assertEqual((rows, total), (whole, len(whole)))
        page = self.get(self.list_path(kind='impact', offset=200, changedPath=CHANGED))
        self.assertEqual(page['gui']['cli'], self.ctx.cli('impact', self.long, '--changed-path', '/content'))

    def test_the_detail_answer_of_a_hub_is_bounded_by_its_rows(self):
        status, body = self.request(f'/api/nodes/{self.long}')
        self.assertEqual(status, 200)
        with patch.object(gui_api, 'DETAIL_ROWS', 10 ** 9):
            uncapped = len(gui_api.json_body(gui_api.node_detail(self.ctx, self.long)))
        self.assertGreater(uncapped, 900_000, 'the hub is one the cap matters for')
        self.assertLess(len(body), 400_000)
        self.assertLess(len(body) * 2, uncapped)

    def test_arguments_outside_the_contract_are_refused_before_the_node_is_looked_up(self):
        for query in ('', 'kind=nodes', 'kind=Edges', 'kind=edges&offset=-1', 'kind=edges&offset=two', 'kind=edges&limit=0',
                      'kind=edges&limit=201', 'kind=edges&limit=ten', 'kind=edges&changedPath=/content', 'kind=impact&changedPath=content'):
            for node_id in (self.long, 'n_nobody_here'):
                self.assertEqual(self.get(f'/api/nodes/{node_id}/list?{query}', 400)['error']['code'], 'INVALID_INPUT', query)
        self.assertEqual(self.get(self.list_path('n_nobody_here', kind='edges'), 404)['error']['code'], 'NOT_FOUND')

    def test_the_list_route_writes_nothing(self):
        files = lambda: {path: path.read_bytes() for path in sorted(self.project.rglob('*'))  # noqa: E731
                         if path.is_file() and path.relative_to(self.project).parts[0] != 'cache'}
        before = files()
        for kind in gui_api.DETAIL_LISTS:
            self.get(self.list_path(kind=kind, offset=5))
        self.get(self.list_path(kind='impact', changedPath=CHANGED))
        self.assertEqual(files(), before)
        for method in ('POST', 'PUT', 'DELETE'):
            status, _ = self.request(self.list_path(kind='edges'), method=method, body={} if method == 'POST' else None)
            self.assertIn(status, (404, 405), method)


class SmallNodeTests(ReviewCase):
    def test_a_short_list_is_whole_and_says_so(self):
        detail = gui_api.node_detail(self.ctx, PRD)
        for kind, facts in detail['gui']['lists'].items():
            self.assertEqual(facts['total'], facts['shown'], kind)
        page = gui_api.node_list(self.ctx, PRD, 'references')['result']
        self.assertEqual(page['rows'], detail['result']['references']['references'])

    def test_views_are_capped_and_paged_like_the_other_lists(self):
        """The generated hub has no View: three more Views of PRD and a cap of one row run the views list through both."""
        (self.project / 'model/views').mkdir(exist_ok=True)
        for number in range(3):
            view = {'schemaVersion': '0.0.1', 'id': f'v_page_{number}', 'title': f'Page {number}', 'revision': 1,
                    'sections': [{'title': 'All', 'nodeIds': [PRD]}]}
            (self.project / f'model/views/v_page_{number}.json').write_bytes(encode_json(view))
        whole = ModelQuery(self.project).get_views(PRD)
        self.assertEqual(len(whole), 4, "the fixture's View and three more")
        with patch.object(gui_api, 'DETAIL_ROWS', 1):
            detail = gui_api.node_detail(self.ctx, PRD)
            self.assertEqual(detail['result']['views'], whole[:1])
            self.assertEqual(detail['gui']['lists']['views'], {'total': 4, 'shown': 1})
            pages = [gui_api.node_list(self.ctx, PRD, 'views', offset=offset)['result'] for offset in range(5)]
        self.assertEqual([(page['total'], page['limit'], len(page['rows'])) for page in pages], [(4, 1, 1)] * 4 + [(4, 1, 0)])
        self.assertEqual([row for page in pages for row in page['rows']], whole, 'the pages one after another give the list once')
        self.assertEqual(pages[0]['rows'], detail['result']['views'])

    def test_a_broken_node_answers_as_the_detail_route_does(self):
        self.project = broken_project(self, 'missing_title')
        self.serve()
        reference = self.get(f'/api/nodes/{BROKEN_NODE}')
        self.assertIn('broken', reference['result'])
        for kind in gui_api.DETAIL_LISTS:
            self.assertEqual(self.get(f'/api/nodes/{BROKEN_NODE}/list?kind={kind}'), reference, kind)
