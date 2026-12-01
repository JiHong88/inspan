"""The answer of GET /api/overview cut to what the Overview tab draws (stage P4).

OverviewCache keeps three things in one entry: the figures of `collect()` (`get`: the design-status report's
sourceHash input), those figures with the GUI's binding fields (`display`: what the lists of kind `ids` are
made from) and `overview_view` of them (`page`: the answer). No card draws more than CARD_ROWS rows, so the
answer carries no more of any list; a number a card shows beside its rows is the `total` of the list its
"All N" opens, counted by the function that list is made with. These tests hold each cut, the order of
the rows that stay, every number against GET /api/find, and that `get` and `display` did not move.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import copy
import tempfile
import unittest

from test_design_overview_reach import SAVED, _node, _record, text, traces_store
from test_gui_home import HomeCase
from inspan.cli import main as cli
from inspan.gui import api as gui_api
from inspan.gui import find as gui_find
from inspan.gui import overview as gui_overview
from inspan.core.query import ModelQuery
from inspan.report.design_overview import collect, options
from inspan.gui.overview import CARD_ROWS, ERRORS_SHOWN, OverviewCache, binding_display, folded_warnings, overview_payload, overview_view
from inspan.core.model_store import project_access, read_snapshot

EXTRA = 4  # features without an Edge added to the store of traces_store: 11 features, all with a gap


def ids(rows):
    return [row['id'] for row in rows]


class TraceTests(unittest.TestCase):
    """The feature-traces card on the store of test_design_overview_reach (every kind of gap) and four more features."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-cut-')
        self.addCleanup(temp.cleanup)
        self.store = traces_store(temp.name)
        self.ctx = gui_api.GuiContext(self.store)

    def more_features(self):
        for number in range(EXTRA):
            _record(self.store, _node(f'n_feat_x{number:02d}', f'FEAT-{40 + number:03d}', 'L6'))
        self.ctx = gui_api.GuiContext(self.store)

    def test_rows_are_the_features_with_a_gap_most_gaps_first_then_by_node_id(self):
        self.more_features()
        traces = OverviewCache().page(self.ctx, options(drift=False))[0]['traces']
        seven = ['L1', 'L2', 'L3', 'L4', 'L5', 'code', 'tests']
        self.assertEqual([(row['id'], row['gaps']) for row in traces['features']], [
            ('n_feat_alone', seven), ('n_feat_hint', seven), ('n_feat_self', seven),
            *((f'n_feat_x{number:02d}', seven) for number in range(EXTRA)),
            ('n_feat_far', ['L3', 'L4', 'L5', 'code', 'tests']),  # code and tests: none bound at all
            ('n_feat_loop', ['L2', 'L5', 'code', 'tests']),  # code: only a suggested binding is no confirmed code
            ('n_feat_012', ['L3', 'L4', 'L5'])])
        self.assertEqual((traces['total'], traces['gapped'], len(traces['features'])), (11, 11, CARD_ROWS),
                         'n_feat_old has three gaps as n_feat_012 has, and comes after it by its ID: it is the 11th')

    def test_a_row_counts_the_nodes_a_feature_rests_on_per_layer_and_names_none(self):
        view = OverviewCache().page(self.ctx, options(drift=False))[0]
        rows = {row['id']: row for row in view['traces']['features']}
        self.assertEqual(rows['n_feat_far']['counts'], {'L1': 1, 'L2': 1, 'L6': 1})
        self.assertEqual(rows['n_feat_old']['counts'], {'L1': 1, 'L4': 1, 'L5': 1})
        self.assertEqual(rows['n_feat_old']['gaps'], ['L2', 'L3', 'code'], 'a suggested test binding still counts as tests (the rule of noTests)')
        self.assertNotIn('nodes', view['traces'])
        self.assertTrue(all('upstream' not in row for row in view['traces']['features']))
        shown = OverviewCache().display(self.ctx, options(drift=False))[0]['traces']['features']
        self.assertEqual({row['id']: row['counts'] for row in view['traces']['features']},
                         {feature['id']: {layer: len(found) for layer, found in feature['upstream'].items()} for feature in shown})

    def test_a_layer_without_nodes_is_no_gap_and_a_feature_without_a_gap_is_not_listed(self):
        layers = [{'layer': layer, 'count': count} for layer, count in (('L0', 0), ('L1', 2), ('L2', 1), ('L6', 2))]
        whole = {'id': 'n_whole', 'upstream': {'L1': ['n_a'], 'L2': ['n_b']}, 'implements': ['src/a.py'], 'suggestedImplements': [], 'verifies': ['t.py']}
        hinted = {**whole, 'id': 'n_hinted', 'upstream': {'L1': ['n_a']}, 'suggestedImplements': ['src/a.py'], 'verifies': []}
        filler = dict.fromkeys(('key', 'layer', 'type', 'title', 'revision', 'lifecycle', 'suggestedVerifies', 'latestTestRun'))
        shown = {'layers': layers, 'traces': {'features': [{**filler, **whole}, {**filler, **hinted}]}}
        rows, gapped = gui_overview.trace_rows(shown)
        self.assertEqual([(row['id'], row['gaps']) for row in rows], [('n_hinted', ['L2', 'code', 'tests'])])
        self.assertEqual(gapped, 1)

    def test_get_keeps_the_bytes_of_collect_and_display_is_not_changed_by_the_page(self):
        cache = OverviewCache()
        view = copy.deepcopy(cache.page(self.ctx, options(drift=False))[0])
        self.assertEqual(text(cache.get(self.ctx, options(drift=False))[0]), SAVED.read_text(encoding='utf-8'),
                         'the figures of the report are the bytes saved before P3 and P4')
        with project_access(self.store, mode='read') as root:
            data = collect(root, read_snapshot(root), options(drift=False))
        self.assertEqual(cache.display(self.ctx, options(drift=False))[0], binding_display(data, ModelQuery(self.store)))
        self.assertEqual(cache.page(self.ctx, options(drift=False)), (view, True), 'one entry holds all three')


class CardRowsTests(unittest.TestCase):
    """The rows a card of the Overview draws, pinned as a number on both sides (docs/gui.md: "카드마다 10행").

    The other tests read CARD_ROWS from the module, so a change of it, here and in overview.mjs together, would
    leave them passing; this one and its twin in overview-cut.test.mjs name the number itself.
    """

    def test_a_card_draws_10_rows_at_most(self):
        self.assertEqual(CARD_ROWS, 10)

class CutTests(HomeCase):
    """More of every list than a card draws: features, broken records, implementation rows, layer pairs of suggested Edges."""

    MORE = CARD_ROWS + 2

    def setUp(self):
        super().setUp()
        self.grow(self.MORE)
        self.reread()

    def grow(self, count, start=0):
        """`count` features without an Edge, broken Edge records, L4 Nodes, and suggested Edges spread over layer pairs."""
        for number in range(start, start + count):
            self.node(f'n_feat_c{number:03d}', 'L6')
            self.node(f'n_arc_c{number:03d}', 'L4')
            (self.project / f'model/edges/e_bad_{number:03d}.json').write_text('{"id": ', encoding='utf-8')
        ends = {layer: self.node(f'n_end_{layer.lower()}_{start}', layer) for layer in ('L0', 'L1', 'L2', 'L3', 'L5')}
        pairs = [(a, b) for a in ends for b in ends if a != b][:count]
        for number, (a, b) in enumerate(pairs):
            for copy_number in range(1 + number % 3):  # pairs of 1, 2 and 3 Edges: ties are ordered by the pair
                self.edge(f'e_sug_{start}_{number:02d}_{copy_number}', ends[a], ends[b])

    def view(self):
        return overview_payload(self.ctx, self.overview)

    def test_no_card_gets_more_than_card_rows(self):
        answer = self.view()
        data = answer['result']
        self.assertEqual(len(data['traces']['features']), CARD_ROWS)
        self.assertGreater(data['traces']['total'], CARD_ROWS)
        self.assertEqual(len(data['broken']['items']), CARD_ROWS)
        self.assertEqual(data['broken']['count'], self.MORE)
        self.assertEqual(len(data['implementation']['nodes']), CARD_ROWS)
        self.assertGreater(data['implementation']['tableRows'], CARD_ROWS)
        pairs = data['relations']['suggestedPairs']
        self.assertEqual((len(pairs['pairs']), pairs['morePairs']), (CARD_ROWS, self.MORE - CARD_ROWS))
        self.assertLessEqual(len(data['warnings']), CARD_ROWS)
        self.assertLessEqual(len(answer['gui']['repair']['byPath']), CARD_ROWS)
        for gone in (('relations', 'suggested'), ('relations', 'isolated'), ('contentSchemas', 'nodes'), ('quality', 'findings'),
                     ('validation', 'warnings'), ('traces', 'nodes'), ('broken', 'detached'), ('implementation', 'observations', 'files'),
                     ('implementation', 'drift', 'items')):
            found = data
            for name in gone[:-1]:
                found = found[name]
            self.assertNotIn(gone[-1], found, '.'.join(gone))

    def test_each_number_is_the_total_of_the_list_it_opens(self):
        data = self.view()['result']
        self.assertEqual(data['traces']['total'], self.list_of(kind='features')['total'])
        self.assertEqual(data['broken']['count'], self.list_of(kind='broken')['total'])
        self.assertEqual(sorted(data['items']), sorted(item for item in gui_find.ITEMS if item not in gui_find.ITEM_ARGS))
        for item, number in data['items'].items():
            self.assertEqual(number, self.list_of(kind='ids', item=item)['total'], item)
        self.assertGreater(data['items']['noTests'], CARD_ROWS)

    def test_broken_rows_are_the_first_of_the_broken_list_and_repairs_are_theirs(self):
        answer = self.view()
        rows = answer['result']['broken']['items']
        self.assertEqual([row['path'] for row in rows], [row['path'] for row in self.list_of(kind='broken')['rows'][:CARD_ROWS]])
        repair = answer['gui']['repair']
        self.assertEqual(set(repair['byPath']), {row['path'] for row in rows})
        self.assertEqual(set(repair['states']), {row['path'] for row in rows})

    def test_the_pairs_are_the_groups_of_the_edge_listing_largest_first(self):
        pairs = self.view()['result']['relations']['suggestedPairs']
        groups = gui_api.edges_payload(self.ctx, status='suggested', limit=0)['gui']['groups']
        self.assertEqual(pairs['pairs'], groups[:CARD_ROWS])
        self.assertEqual((pairs['morePairs'], pairs['moreEdges']), (len(groups) - CARD_ROWS, sum(group['count'] for group in groups[CARD_ROWS:])))
        counts = [pair['count'] for pair in pairs['pairs']]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_the_implementation_table_keeps_its_first_rows_in_their_order(self):
        data = self.view()['result']['implementation']
        shown = self.overview.display(self.ctx, options())[0]['implementation']['nodes']
        table = [node for node in shown if node['implementationLayer'] or node['implements'] or node['verifies']]
        self.assertEqual((data['nodes'], data['tableRows']), (table[:CARD_ROWS], len(table)))

    def test_the_answer_does_not_grow_with_the_lists_it_cuts(self):
        size = lambda data: len(gui_api.json_body(data))  # noqa: E731
        before, figures = size(self.view()['result']), size(self.overview.display(self.ctx, options())[0])
        self.grow(30, start=self.MORE)
        self.reread()
        after, grown = size(self.view()['result']), size(self.overview.display(self.ctx, options())[0])
        self.assertGreater(grown - figures, 20000, 'the figures hold every one of the 30 more of each')
        self.assertLess(after - before, 600, 'the answer only counts them')

    def test_the_cut_leaves_the_figures_of_display_as_they_were(self):
        shown = copy.deepcopy(self.overview.display(self.ctx, options())[0])
        self.view()
        self.assertEqual(self.overview.display(self.ctx, options())[0], shown)


class FoldTests(unittest.TestCase):
    """The cuts that a fixture store makes hard to reach: they are made on the figures of a small store."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-cut-')
        self.addCleanup(temp.cleanup)
        self.store = traces_store(temp.name)
        self.shown = OverviewCache().display(gui_api.GuiContext(self.store), options(drift=False))[0]
        self.query = ModelQuery(self.store)

    def test_warnings_and_validation_errors_are_cut_and_counted(self):
        shown = copy.deepcopy(self.shown)
        shown['warnings'] = [f'warning {number:02d}' for number in range(30)]
        shown['validation'] = {**shown['validation'], 'errors': [f'error {number:02d}' for number in range(30)]}
        view = overview_view(shown, self.query)
        self.assertEqual((view['warnings'], view['warningCount']), (shown['warnings'][:CARD_ROWS], 30))
        self.assertEqual(view['validation']['errors'], shown['validation']['errors'][:ERRORS_SHOWN])
        self.assertEqual(view['checks'], self.shown['checks'], 'checks.validationErrors counts every error')

    def test_folded_warnings_count_the_lines_inspan_validate_prints(self):
        unmapped = [f'n_node_{number:03d}: content schema unavailable; semantic content unverified' for number in range(20)]
        warnings = ['first other warning', *unmapped, 'second other warning']
        self.assertEqual(folded_warnings(warnings), len(cli.summarize_unmapped(warnings, self.store)[0]))
        self.assertEqual(folded_warnings(warnings), 3)
        self.assertEqual(folded_warnings(unmapped[:1]), 1)
        self.assertEqual(folded_warnings([]), 0)
        self.assertIs(gui_overview.UNMAPPED, cli.UNMAPPED, 'one pattern')

    def test_repairs_are_those_of_the_rows_the_card_draws(self):
        every = [{'path': f'model/edges/e_{number:02d}.json'} for number in range(13)]
        broken = {'items': every[:7]}
        repair = {'check': 'c', 'all': 'a', 'targets': 13, 'byPath': {entry['path']: {'name': 'repair', 'command': 'x'} for entry in every},
                  'states': {entry['path']: 'edited' for entry in every}}
        cut = gui_overview.repair_view(repair, broken)
        kept = {entry['path'] for entry in broken['items']}
        self.assertEqual((set(cut['byPath']), set(cut['states'])), (kept, kept))
        self.assertEqual({key: cut[key] for key in ('check', 'all', 'targets')}, {'check': 'c', 'all': 'a', 'targets': 13})
        self.assertEqual(gui_overview.repair_view(repair, None)['byPath'], {}, 'no broken record: no row and no command')


if __name__ == '__main__':
    unittest.main()
