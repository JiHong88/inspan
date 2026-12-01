"""Overview figures equal individual Core calls; the cache follows snapshots and record folders."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import shutil
import unittest

from pathlib import Path
from unittest.mock import patch

from test_gui_api import GuiCase, TITLE_NODE
from test_gui_server import ServerCase
from inspan.gui import api as gui_api
from inspan.gui import overview as gui_overview
from inspan.core.artifact_observation import record_artifact_observation
from inspan.core.query import ModelQuery
from inspan.report.design_overview import options
from inspan.report.design_quality import inspect_quality
from inspan.code.drift import drift_report
from inspan.gui.overview import BulkCache, OverviewCache, bulk_payload, bulk_source_map, overview_payload
from inspan.code.test_runs import list_test_runs
from inspan.core.validate import validate_documents
from inspan.gui.api import GuiContext as gui_api_context
from inspan.core.model_store import encode_json, read_snapshot, snapshot_hash


class Clock:
    def __init__(self):
        self.now = 50.0

    def __call__(self):
        return self.now


class OverviewTests(GuiCase):
    def test_figures_match_core_calls(self):
        data = overview_payload(self.ctx, OverviewCache())['result']
        query = ModelQuery(self.project)
        self.assertEqual(data['counts']['nodes'], len(query.nodes))
        self.assertEqual(sum(l['count'] for l in data['layers']), len(query.nodes))
        totals = data['relations']['totals']
        for status in ('confirmed', 'suggested', 'rejected'):
            self.assertEqual(totals[status], len(query.get_edges(status=status)))
        impact = {n['id']: n['candidates'] for n in data['impact']['items']}
        for nid, count in impact.items():
            self.assertEqual(count, len(query.impact(nid)))
        quality = inspect_quality(self.project)
        self.assertEqual(sum(data['checks']['qualityFindings'].values()), len(quality['findings']))
        errors, warnings = validate_documents(read_snapshot(self.project))
        self.assertEqual(data['checks']['validationErrors'], len(errors))
        self.assertEqual(data['implementation']['artifacts']['files'], len(query.artifacts))
        observations = data['implementation']['observations']['counts']
        self.assertEqual(observations, {'current': 1, 'unobserved': 1})
        self.assertEqual(data['implementation']['drift']['status'], drift_report(self.project)['status'])
        latest = next(n for n in data['implementation']['nodes'] if n['id'] == 'n_feat_012')['latestTestRun']
        self.assertEqual(latest['runId'], list_test_runs(self.project, node_id='n_feat_012')['items'][0]['record']['id'])
        self.assertNotIn('recentChanges', data, 'the recent changes card reads the list `changes` (overview.mjs)')
        self.assertFalse(any('nodes' in layer for layer in data['layers']), 'the ladder counts: no Node is listed')
        self.assertEqual(sum(layer['count'] for layer in data['layers']), len(query.nodes))
        units = data['implementation']['units']
        self.assertEqual((units['status'], units['basis'], units['scan']['scanned']), ('checked', 'source_scan', 2))
        self.assertEqual(units['candidates'], drift_report(self.project)['units']['candidates'])
        self.assertNotIn('files', units, 'per-file detail stays in the drift report')
        self.assertNotIn('units', data['implementation']['drift'])
        disabled = overview_payload(self.ctx, OverviewCache(), drift=False)['result']['implementation']['units']
        self.assertEqual(disabled, {'status': 'not_checked', 'reason': 'disabled by option'})

    def test_feature_traces_follow_confirmed_edges_down_to_code_and_tests(self):
        # The full figures (display) keep the upstream IDs; the answer of /api/overview counts them per layer.
        traces = OverviewCache().display(self.ctx, options())[0]['traces']
        feature, = traces['features']
        self.assertEqual(feature['key'], 'FEAT-012')
        self.assertEqual(feature['upstream'], {'L2': ['n_prd_003'], 'L1': ['n_dom_002']})
        self.assertEqual((feature['implements'], feature['verifies']), (['src/feature.py'], ['tests/test_feature.py']))
        self.assertEqual(feature['latestTestRun']['outcome'], 'passed')
        self.assertEqual(set(traces['nodes']), {'n_prd_003', 'n_dom_002'})
        row, = overview_payload(self.ctx, OverviewCache())['result']['traces']['features']
        self.assertEqual((row['key'], row['counts'], row['gaps']), ('FEAT-012', {'L1': 1, 'L2': 1}, ['L3', 'L4']),
                         'L3 and L4 hold Nodes the feature rests on none of; it has confirmed code and tests')
        self.assertNotIn('upstream', row)
        edge = next(e for e in ModelQuery(self.project).edges.values() if (e['from'], e['to']) == ('n_feat_012', 'n_prd_003'))
        stored = self.read(f'model/edges/{edge["id"]}.json')
        stored['status'] = 'suggested'
        self.write(f'model/edges/{edge["id"]}.json', stored)
        traces = overview_payload(gui_api_context(self.project), OverviewCache())['result']['traces']
        self.assertEqual(traces['features'][0]['counts'], {}, 'suggested Edges are not followed')
        self.assertEqual(traces['features'][0]['gaps'], ['L1', 'L2', 'L3', 'L4'])

    def test_suggested_bindings_are_named_and_counted_apart_from_confirmed_ones(self):
        from test_artifact_model import binding
        self.app_file('src/draft.py', b'def draft(): ...\n')
        self.register([binding('n_prd_003', status='suggested')], path='src/draft.py', suffix='draft')
        im = overview_payload(gui_api_context(self.project), OverviewCache())['result']['implementation']
        rows = {n['id']: n for n in im['nodes']}
        self.assertEqual((rows['n_prd_003']['implements'], rows['n_prd_003']['suggestedImplements']), (['src/draft.py'], ['src/draft.py']))
        self.assertEqual((rows['n_feat_012']['suggestedImplements'], rows['n_feat_012']['suggestedVerifies']), ([], []))
        cov = im['coverage']
        in_layers = [n for n in im['nodes'] if n['implementationLayer']]
        self.assertEqual(cov['withImplements'], sum(bool(n['implements']) for n in in_layers), 'every bound file still counts here')
        self.assertEqual(cov['withConfirmedImplements'],
                         sum(bool(set(n['implements']) - set(n['suggestedImplements'])) for n in in_layers))
        self.assertEqual(cov['specsWithConfirmedVerifies'], cov['specsWithVerifies'])
        if 'L2' in im['layers']:
            self.assertEqual(cov['withConfirmedImplements'], cov['withImplements'] - 1)

    def test_suggested_binding_fields_stay_out_of_the_report_figures_and_their_source_hash(self):
        from test_artifact_model import binding
        from inspan.report.design_overview import collect
        from inspan.core.model_store import project_access
        from inspan.report.renderer import parse_options, render_report, report_identity
        self.app_file('src/draft.py', b'def draft(): ...\n')
        self.register([binding('n_prd_003', status='suggested')], path='src/draft.py', suffix='draft')
        ctx = gui_api_context(self.project)
        opts, diagram, lang = parse_options('design-status', {})
        cache = OverviewCache()
        data, _ = cache.get(ctx, opts, with_open_items=True)  # the figures of the report, as gui_export.Currency reads them
        with project_access(self.project, mode='read') as root:
            self.assertEqual(data, collect(root, read_snapshot(root), opts, with_open_items=True),
                             'get() is the plain collect figures')
            self.assertEqual(cache.get(ctx, opts)[0], collect(root, read_snapshot(root), opts),
                             'without open items: the figures the Overview tab draws')
        self.assertNotIn('openItems', cache.get(ctx, opts)[0])
        self.assertNotIn('suggestedImplements', data['implementation']['nodes'][0])
        self.assertNotIn('withConfirmedImplements', data['implementation']['coverage'])
        self.assertIn('suggestedImplements', cache.display(ctx, opts)[0]['implementation']['nodes'][0])
        rendered = render_report(self.project, options={})
        self.assertEqual(report_identity('design-status', opts, diagram, data, ctx.query().edges.values(), lang)[0],
                         rendered['sourceHash'], 'a saved report stays current: the GUI fields are not hashed')

    def test_cache_hits_until_snapshot_records_or_age_change(self):
        clock = Clock()
        cache = OverviewCache(clock)
        opts = options()
        first, cached = cache.get(self.ctx, opts)
        self.assertFalse(cached)
        self.assertTrue(cache.get(self.ctx, opts)[1])
        self.assertFalse(cache.get(self.ctx, options(top_impact=3))[1], 'options are part of the key')
        record_artifact_observation(self.project, self.code, outside=None)
        data, cached = cache.get(self.ctx, opts)
        self.assertFalse(cached, 'a new observation record changes the key')
        self.assertEqual(data['implementation']['observations']['counts'], {'current': 2})
        self.assertTrue(cache.get(self.ctx, opts)[1])
        self.app_file('src/feature.py', b'def add(): changed\n')
        record_artifact_observation(self.project, self.code, outside=None)
        data, cached = cache.get(self.ctx, opts)
        self.assertFalse(cached, 'a second record of an already observed Artifact changes the key')
        self.assertEqual(data['implementation']['observations']['counts'], {'current': 2})
        self.assertTrue(cache.get(self.ctx, opts)[1])
        clock.now += 61
        self.assertFalse(cache.get(self.ctx, opts)[1], 'entries expire for application file states')
        self.retitle(TITLE_NODE, 'Renamed for overview')
        self.assertFalse(cache.get(self.ctx, opts)[1])

    def test_options_are_validated(self):
        for call in (lambda: options(top_impact=0), lambda: options(recent_changes='5'), lambda: options(drift=1)):
            with self.assertRaises(ValueError):
                call()


class SuggestedEdgeListTests(ServerCase):
    """More suggested Edges than one listing carries: group counts cover every Edge and the rows are paged."""

    WITHIN, DOWN = 520, 26  # suggested Edges L4 -> L4 and L4 -> L1; together more than gui_api.EDGE_LIST

    def setUp(self):
        super().setUp()
        template = self.read('model/nodes/n_arc_008.json')
        added = [f'n_arc_{100 + i}' for i in range(self.DOWN)]
        for i, node_id in enumerate(added):
            self.write(f'model/nodes/{node_id}.json', {**template, 'id': node_id, 'key': f'ARC-{100 + i}', 'title': f'API {i}'})
        pairs = [(a, b) for a in added for b in added if a != b][:self.WITHIN]
        pairs += [(a, 'n_dom_002') for a in added]
        # File order is not group order: the first EDGE_LIST Edges by id hold both pairs.
        for i, (a, b) in enumerate(pairs):
            edge_id = f"e_s_{(i * 5) % len(pairs):04d}"  # 5 and 546 share no factor: every id is used once
            self.write(f'model/edges/{edge_id}.json', {
                'schemaVersion': '0.0.1', 'id': edge_id, 'revision': 1, 'from': a, 'to': b, 'type': 'depends_on',
                'status': 'suggested', 'origin': 'ai', 'reason': f'Suggested link {i}. Not confirmed.'})
        self.total = len(pairs)
        self.groups = [{'from': 'L4', 'to': 'L4', 'count': self.WITHIN}, {'from': 'L4', 'to': 'L1', 'count': self.DOWN}]

    def test_group_counts_cover_every_suggested_edge_beyond_the_listing_cap(self):
        self.assertGreater(self.total, gui_api.EDGE_LIST)
        self.assertEqual(self.json('/api/project')['result']['validation']['status'], 'passed')
        payload = self.json('/api/edges?status=suggested')
        self.assertEqual(len(payload['result']['edges']), gui_api.EDGE_LIST, 'one listing still carries at most EDGE_LIST rows')
        self.assertEqual(payload['result']['total'], self.total)
        self.assertEqual(payload['gui']['groups'], self.groups, 'counted over all Edges, largest pair first')
        capped = sum(1 for edge in payload['result']['edges'] if edge['to'] != 'n_dom_002')
        self.assertLess(capped, self.WITHIN, 'counting the listed rows would undercount the pair')
        overview = self.json('/api/overview')['result']['relations']
        self.assertEqual(sum(group['count'] for group in payload['gui']['groups']), overview['totals']['suggested'])
        # The Overview's bars are counted on the server over every suggested Edge, pair by pair the numbers of
        # gui.groups; the answer carries the counts, not the Edges.
        self.assertNotIn('suggested', overview)
        self.assertEqual(overview['suggestedPairs'], {'pairs': self.groups, 'morePairs': 0, 'moreEdges': 0})
        counts_only = self.json('/api/edges?status=suggested&limit=0')
        self.assertEqual((counts_only['result'], counts_only['gui']['groups'], counts_only['gui']['nodes']),
                         ({'edges': [], 'total': self.total}, self.groups, {}))

    def test_one_layer_pair_is_paged_to_its_last_edge(self):
        seen = []
        for offset in range(0, self.WITHIN + 100, 100):
            page = self.json(f'/api/edges?status=suggested&from=L4&to=L4&limit=100&offset={offset}')
            self.assertEqual(page['result']['total'], self.WITHIN, 'total is the pair, not the page')
            self.assertEqual(page['gui']['groups'], self.groups, 'group counts do not depend on the page')
            for edge in page['result']['edges']:
                self.assertEqual((edge['status'], edge['to'] == 'n_dom_002'), ('suggested', False))
                self.assertLessEqual({edge['from'], edge['to']}, set(page['gui']['nodes']), 'every row is labelled')
            seen += [edge['id'] for edge in page['result']['edges']]
        self.assertEqual((len(seen), len(set(seen))), (self.WITHIN, self.WITHIN))
        self.assertEqual(seen, sorted(seen), 'pages follow one stable order')
        down = self.json('/api/edges?status=suggested&from=L4&to=L1')['result']
        self.assertEqual((down['total'], len(down['edges'])), (self.DOWN, self.DOWN))
        self.assertEqual(self.json('/api/edges?status=suggested&from=L6')['result'], {'edges': [], 'total': 0})
        self.assertEqual(self.json('/api/edges?status=suggested&to=L1')['result']['total'], self.DOWN)

    def test_layer_and_page_parameters_are_validated(self):
        for query in ('from=L9', 'to=l4', 'limit=501', 'limit=-1', 'limit=x', 'offset=-1', 'offset=1.5'):
            self.assertEqual(self.json(f'/api/edges?{query}', 400)['error']['code'], 'INVALID_INPUT', query)
        self.assertEqual(self.json('/api/edges?from=&to=&limit=&offset=')['result']['total'],
                         self.json('/api/edges')['result']['total'], 'blank parameters are the defaults')


class BulkSnapshotTests(GuiCase):
    """/api/bulk names the snapshot it was computed on: the page keeps one answer per snapshot (bulk.mjs)."""

    def test_bulk_answer_carries_the_snapshot_it_was_computed_on(self):
        from inspan.core.bulk_input import build_index, classify_by_rules, scan_folder
        from inspan.intake.ledger import ledger_init
        folder = Path(self.project).parent / 'bulk-docs'
        folder.mkdir()
        (folder / 'a.md').write_text('# One\n\nText.\n', encoding='utf-8')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        work = Path(self.project).parent / 'bulk-work'
        work.mkdir()
        bulk = (work / 'ledger.json', work / 'index.json')
        bulk[0].write_bytes(encode_json(ledger_init(index, self.project)))
        bulk[1].write_bytes(encode_json(index))
        first = bulk_payload(self.ctx, bulk)['gui']['snapshotHash']
        self.assertEqual(first, snapshot_hash(read_snapshot(self.project)))
        self.assertEqual(first, overview_payload(self.ctx, OverviewCache())['result']['snapshotHash'],
                         'the overview and its ledger card are matched by this hash')
        self.retitle(TITLE_NODE, 'Renamed')
        second = bulk_payload(self.ctx, bulk)['gui']['snapshotHash']
        self.assertNotEqual(second, first, 'a kept answer of the old snapshot is not taken for the new one')
        self.assertEqual(second, snapshot_hash(read_snapshot(self.project)))
        self.assertNotIn('snapshotHash', bulk_payload(self.ctx, None)['gui'], 'no ledger: nothing was computed')


class BulkCacheTests(GuiCase):
    """/api/bulk keeps the ledger status beside the source map: a call that finds both computes nothing."""

    def setUp(self):
        super().setUp()
        from inspan.core.bulk_input import build_index, classify_by_rules, scan_folder
        from inspan.intake.ledger import ledger_init
        self.docs = Path(self.project).parent / 'bulk-docs'
        self.docs.mkdir()
        (self.docs / 'a.md').write_text('# One\n\nText.\n\n## Two\n\nMore.\n', encoding='utf-8')
        self.index = build_index(classify_by_rules(scan_folder(self.docs), ['**=design'], actor='u'))
        self.ledger = ledger_init(self.index, self.project)
        work = Path(self.project).parent / 'bulk-work'
        work.mkdir()
        self.bulk = (work / 'ledger.json', work / 'index.json')
        self.bulk[0].write_bytes(encode_json(self.ledger))
        self.bulk[1].write_bytes(encode_json(self.index))
        self.clock = Clock()
        self.cache = BulkCache(self.clock)
        # Core's two functions, counted: what a call computed is what it called.
        self.core = {}
        for name in ('ledger_status', 'source_map'):
            patcher = patch.object(gui_overview, name, wraps=getattr(gui_overview, name))
            self.core[name] = patcher.start()
            self.addCleanup(patcher.stop)

    def computed(self):
        """(calls of ledger_status, calls of source_map) so far."""
        return self.core['ledger_status'].call_count, self.core['source_map'].call_count

    def answer(self):
        return bulk_payload(self.ctx, self.bulk, self.cache)

    def test_a_second_call_computes_nothing_and_answers_the_same_bytes(self):
        first = self.answer()
        self.assertEqual((self.computed(), first['gui']['cached']), ((1, 1), False))
        second = self.answer()
        self.assertEqual(self.computed(), (1, 1), 'neither the status nor the map was computed again')
        self.assertTrue(second['gui']['cached'])
        self.assertEqual(gui_api.json_body(second['result']), gui_api.json_body(first['result']))
        self.assertEqual({**second['gui'], 'cached': False}, first['gui'])
        self.assertEqual(first['result']['progress']['total'], 2, 'the two parts of the document')
        fresh = bulk_payload(self.ctx, self.bulk, BulkCache())  # another cache: what Core answers now
        self.assertEqual(gui_api.json_body(fresh['result']), gui_api.json_body(second['result']))

    def test_a_changed_ledger_index_or_snapshot_computes_both_again(self):
        from inspan.intake.ledger import decide
        first = self.answer()
        self.assertEqual((first['result']['progress']['reference'], first['result']['warnings']), (0, 0))
        section = self.index['sections'][-1]['id']
        ledger = decide(self.ledger, self.index, section, 'reference', reason='not design', actor='test-human')
        self.bulk[0].write_bytes(encode_json(ledger))
        changed = self.answer()
        self.assertEqual((self.computed(), changed['gui']['cached']), ((2, 2), False), 'a changed ledger')
        self.assertEqual((changed['result']['progress']['reference'], changed['result']['ledgerRevision']), (1, ledger['revision']))
        self.assertTrue(self.answer()['gui']['cached'])
        # The same index read from a folder the sources were copied to: other bytes, one more warning.
        moved = self.docs.with_name('bulk-docs-copy')
        shutil.copytree(self.docs, moved)
        self.bulk[1].write_bytes(encode_json({**self.index, 'root': str(moved)}))
        changed = self.answer()
        self.assertEqual((self.computed(), changed['gui']['cached']), ((3, 3), False), 'a changed index')
        self.assertEqual(changed['result']['warnings'], 1, 'index_root_changed')
        self.assertTrue(self.answer()['gui']['cached'])
        self.retitle(TITLE_NODE, 'Renamed')
        changed = self.answer()
        self.assertEqual((self.computed(), changed['gui']['cached']), ((4, 4), False), 'a changed snapshot')
        self.assertEqual(changed['gui']['snapshotHash'], snapshot_hash(read_snapshot(self.project)))
        self.assertNotEqual(changed['gui']['snapshotHash'], first['gui']['snapshotHash'])
        self.assertEqual((self.answer()['gui']['cached'], self.computed()), (True, (4, 4)))

    def test_the_age_limit_computes_both_again(self):
        self.answer()
        self.clock.now += gui_api.MAX_AGE - 1
        self.assertEqual((self.answer()['gui']['cached'], self.computed()), (True, (1, 1)))
        self.clock.now += 1
        self.assertEqual((self.answer()['gui']['cached'], self.computed()), (False, (2, 2)))
        self.assertEqual((self.answer()['gui']['cached'], self.computed()), (True, (2, 2)))

    def test_a_map_another_route_computed_gets_its_status_once_and_cached_says_so(self):
        bulk_source_map(self.ctx, self.bulk, self.cache)  # as Home's documents launcher and the search read it
        self.assertEqual(self.computed(), (0, 1))
        self.clock.now += 30
        first = self.answer()
        self.assertEqual(self.computed(), (1, 1), 'the status is computed, the map is not computed again')
        self.assertFalse(first['gui']['cached'], 'this call computed the status')
        self.assertEqual((self.answer()['gui']['cached'], self.computed()), (True, (1, 1)))
        self.assertTrue(bulk_source_map(self.ctx, self.bulk, self.cache)[1])
        # The status has the age of the map it stands beside: the two expire together.
        self.clock.now += gui_api.MAX_AGE - 31
        self.assertEqual((self.answer()['gui']['cached'], self.computed()), (True, (1, 1)))
        self.clock.now += 1
        self.assertEqual((self.answer()['gui']['cached'], self.computed()), (False, (2, 2)))

    def test_a_changed_source_file_is_counted_when_the_entry_expires(self):
        # The key covers the two documents and the snapshot, not the indexed sources ledger_status hashes
        # for its `sources_changed` warning: that count is at most MAX_AGE old (docs/gui.md).
        self.assertEqual(self.answer()['result']['warnings'], 0)
        (self.docs / 'a.md').write_text('# One\n\nAnother text.\n', encoding='utf-8')
        self.assertEqual((self.answer()['result']['warnings'], self.computed()), (0, (1, 1)), 'the kept count')
        self.clock.now += gui_api.MAX_AGE
        self.assertEqual((self.answer()['result']['warnings'], self.computed()), (1, (2, 2)), 'sources_changed')


if __name__ == '__main__':
    unittest.main()
