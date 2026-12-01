"""The argument `reach` of GET /api/find?kind=suggested_edges (stage P3), and the answers without it.

`reach=<dir>.<target>.<node>` keeps the suggested Edges of the path of the reach of `target` to `node`,
nearest the target first; it is given alone. KeptBytesTests holds the answers without `reach` to those
saved before P3 built the argument: tests/fixtures/review-queue/answers.json was written by

    PYTHONPATH=<a tree of abc08ff>/src python3 tests/test_gui_review_reach.py --write

(this module imports nothing at its top that abc08ff lacks), and the same command on a later tree writes
what that tree answers, so `git diff` shows whether an answer moved. The later derived Node `standing`
field is excluded from this older-byte comparison and checked by the current review contract.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import sys
from urllib.parse import urlencode

from test_gui_review import DOM, FEAT, PRD, UX, ReviewCase, priority_fixture, without_standing
from inspan.gui import api as gui_api
from inspan.gui import review as gui_review
from inspan.core.query import ModelQuery, NotFoundError

SAVED = Path(__file__).resolve().parent / 'fixtures/review-queue/answers.json'
# Every view, each narrowing argument alone and together, paging, and blank values (the argument left out).
REQUESTS = [{}, {'view': 'queue'}, {'view': 'deferred'}, {'view': 'batched'}, {'view': 'rejected'}, {'pair': 'L3-L1'}, {'pair': 'L1-L2'},
            {'type': 'depends_on'}, {'type': 'related_to'}, {'node': 'n_hub_a'}, {'node': PRD},
            {'pair': 'L3-L1', 'type': 'depends_on', 'node': 'n_hub_b'}, {'view': 'rejected', 'pair': 'L3-L2'}, {'limit': '2', 'offset': '3'},
            {'limit': '0'}, {'offset': '100'}, {'view': '', 'pair': '', 'type': '', 'node': '', 'limit': '', 'offset': ''}]


def queue_answers(case):
    """[[arguments, the body of `result` as the server writes it]] of REQUESTS on the store of priority_fixture."""
    priority_fixture(case)
    case.reread()
    return [[arguments, gui_api.json_body(without_standing(gui_review.find_payload(case.ctx, 'suggested_edges', **arguments)['result'])).decode('utf-8')]
            for arguments in REQUESTS]


class KeptBytesTests(ReviewCase):
    def test_every_answer_without_reach_has_the_bytes_it_had_before_p3(self):
        saved = json.loads(SAVED.read_text(encoding='utf-8'))
        self.assertEqual(queue_answers(self), saved)
        self.serve()
        for arguments, body in saved:
            found = self.get('/api/find?' + urlencode({'kind': 'suggested_edges', **arguments}))
            self.assertEqual(gui_api.json_body(without_standing(found['result'])).decode('utf-8'), body, arguments)


class ReachArgumentTests(ReviewCase):
    """DOM <- PRD <- FEAT and DOM <- UX are the fixture's confirmed Edges; a chain of suggested and confirmed Edges hangs below PRD.

    n_ux_a rests on PRD by a suggested Edge, n_api_a on n_ux_a by a suggested Edge, n_eng_a on n_api_a by a confirmed one, and
    n_api_b on n_ux_a by a confirmed one. Read down from DOM the path to n_eng_a is e_001, e_s_one, e_s_two, e_c_two; read up from
    n_eng_a the path to DOM is e_c_two, e_s_two, e_s_one, e_001.
    """

    def setUp(self):
        super().setUp()
        for node_id, layer in (('n_ux_a', 'L3'), ('n_api_a', 'L4'), ('n_api_b', 'L4'), ('n_eng_a', 'L5'), ('n_lone', 'L5')):
            self.node(node_id, layer)
        self.edge('e_s_one', 'n_ux_a', PRD)
        self.edge('e_s_two', 'n_api_a', 'n_ux_a')
        self.edge('e_c_two', 'n_eng_a', 'n_api_a', status='confirmed')
        self.edge('e_c_one', 'n_api_b', 'n_ux_a', status='confirmed')
        self.edge('e_s_far', 'n_lone', UX)  # n_lone rests on UX, so it is below DOM and not below PRD
        self.reread()

    def reach(self, value, **arguments):
        return self.find(reach=value, **arguments)

    def test_the_rows_are_the_suggested_edges_of_the_path_nearest_the_target_first(self):
        down = self.reach(f'down.{DOM}.n_eng_a')
        self.assertEqual([row['id'] for row in down['items']], ['e_s_one', 'e_s_two'])
        self.assertEqual((down['total'], down['lanes']), (2, [{'id': 'L3-L2-depends_on', 'rows': 1}, {'id': 'L4-L3-depends_on', 'rows': 1}]))
        up = self.reach(f'up.n_eng_a.{DOM}')
        self.assertEqual([row['id'] for row in up['items']], ['e_s_two', 'e_s_one'], 'nearest n_eng_a first, not the queue order')
        self.assertEqual(self.ids(), [row for row in self.ids() if row in {'e_s_one', 'e_s_two', 'e_s_far'}])
        self.assertLess(self.ids().index('e_s_one'), self.ids().index('e_s_two'), 'the queue itself puts them the other way')
        # Core's own path of the downward reach (inspan impact --include-suggested), counted from its viaEdgeIds.
        query = ModelQuery(self.project)
        via = next(item['viaEdgeIds'] for item in query.impact(DOM, include_suggested=True) if item['nodeId'] == 'n_eng_a')
        self.assertEqual([edge_id for edge_id in via if query.edges[edge_id]['status'] == 'suggested'], ['e_s_one', 'e_s_two'])
        self.assertEqual(self.reach(f'down.{DOM}.n_api_b')['total'], 1, 'n_api_b hangs below n_ux_a by a confirmed Edge')

    def test_a_node_the_reach_does_not_hold_and_the_target_itself_give_an_empty_list(self):
        for value in (f'down.{PRD}.n_lone', f'up.{DOM}.n_eng_a', f'down.{DOM}.{DOM}', f'down.{FEAT}.{DOM}', f'down.{DOM}.{FEAT}'):
            found = self.reach(value)
            self.assertEqual((found['total'], found['items'], found['lanes']), (0, [], []), value)

    def test_the_view_and_the_paging_apply_as_without_reach(self):
        value = f'down.{DOM}.n_eng_a'
        self.assertEqual(self.reach(value, view='rejected')['total'], 0)
        page = self.reach(value, limit='1', offset='1')
        self.assertEqual(([row['id'] for row in page['items']], page['total'], page['offset']), (['e_s_two'], 2, 1))
        self.assertEqual(page['items'][0]['hubRows'], 1)

    def test_a_reach_of_another_form_or_beside_another_narrowing_is_refused(self):
        for value in ('', 'n_dom_002', f'down.{DOM}', f'sideways.{DOM}.{UX}', f'down.{DOM}.{UX}.x', f'down.n/x.{UX}', f'DOWN.{DOM}.{UX}',
                      f'down.{DOM}.{"n" * 81}', f'down..{UX}', f'down.{DOM}.{UX} '):
            with self.assertRaisesRegex(ValueError, r'reach must be <dir>\.<target Node ID>\.<Node ID>', msg=value):
                self.reach(value)
        for name, value in (('pair', 'L3-L2'), ('type', 'depends_on'), ('node', UX)):
            with self.assertRaisesRegex(ValueError, 'reach is given alone: not with pair, type or node', msg=name):
                self.reach(f'down.{DOM}.{UX}', **{name: value})
        for value in (f'down.n_nobody_here.{UX}', f'up.{DOM}.n_nobody_here'):
            with self.assertRaises(NotFoundError, msg=value):
                self.reach(value)
        self.serve()
        for query in ('reach=', f'reach=down.{DOM}', f'reach=down.{DOM}.{UX}&pair=L3-L1', f'reach=down.{DOM}.{UX}&node={UX}',
                      'reach=down.n_dom_002.n_ux_005%0A', f'reach=down.{DOM}.{UX}&type=depends_on'):
            self.assertEqual(self.get(f'/api/find?kind=suggested_edges&{query}', 400)['error']['code'], 'INVALID_INPUT', query)
        self.assertEqual(self.get(f'/api/find?kind=suggested_edges&reach=down.n_nobody_here.{UX}', 404)['error']['code'], 'NOT_FOUND')
        found = self.get(f'/api/find?kind=suggested_edges&reach=down.{DOM}.n_eng_a&view=queue&limit=50&offset=0')
        self.assertEqual([row['id'] for row in found['result']['items']], ['e_s_one', 'e_s_two'])
        self.assertEqual(found['gui']['cli'], self.ctx.cli('edges', '--status', 'suggested'))


if __name__ == '__main__':
    if sys.argv[1:] == ['--write']:
        case = ReviewCase('setUp')
        case.setUp()
        try:
            SAVED.parent.mkdir(parents=True, exist_ok=True)
            SAVED.write_text(json.dumps(queue_answers(case), ensure_ascii=False, indent=1) + '\n', encoding='utf-8', newline='\n')
        finally:
            case.doCleanups()
        print(SAVED)
    else:
        import unittest
        unittest.main()
