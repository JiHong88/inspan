"""GUI read API: the same Core results as direct calls, a snapshot cache, and no held locks."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import inspect
import os
from pathlib import Path
import re
import shlex
import threading
import unittest
from unittest.mock import patch

from project_support import BROKEN_NODE, HEALTHY_NODE, broken_project
from test_artifact_model import ArtifactCase, binding
from inspan.core import approval
from inspan.gui import api as gui_api
from inspan.core import model_store
from inspan.core.artifact_observation import record_artifact_observation
from inspan.code.code_targets import code_targets
from inspan.core.query import ModelQuery
from inspan.report.design_quality import inspect_quality
from inspan.core.apply_engine import check_model
from inspan.core.history import HistoryError, HistoryQuery
from inspan.code.implementation_check import node_verification
from inspan.core.model_store import (StoreBusyError, document_hash, encode_json, manifest_checksum, project_access,
                                     snapshot_hash, read_snapshot)
from inspan.code.test_runs import list_test_runs, record_test_run

TITLE_NODE = 'n_prd_003'


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def run_report(artifact_id, node='n_feat_012'):
    return {'nodeIds': [node], 'artifactIds': [artifact_id],
            'command': {'argv': ['pytest', 'tests/test_feature.py'], 'cwd': '.'},
            'startedAt': '2026-10-27T10:00:00Z', 'finishedAt': '2026-10-27T10:00:04Z',
            'exitCode': 0, 'summary': {'passed': 3, 'failed': 0, 'skipped': 0}}


class GuiCase(ArtifactCase):
    """tests/fixtures/minimal copy with one implementation file, one observed test file and one test run."""

    def setUp(self):
        super().setUp()
        self.app_file('src/feature.py', b'def add(): ...\n')
        self.code, _, _ = self.register([binding('n_feat_012')], path='src/feature.py', suffix='code')
        self.app_file('tests/test_feature.py', b'def test_add(): ...\n')
        self.tests, _, _ = self.register([binding('n_feat_012', relation='verifies')],
                                         path='tests/test_feature.py', suffix='tests')
        record_artifact_observation(self.project, self.tests, outside=None)
        self.run = record_test_run(self.project, run_report(self.tests))['record']
        self.ctx = gui_api.GuiContext(self.project)

    def retitle(self, node_id, title, suffix='retitle'):
        node = ModelQuery(self.project).get_node(node_id)
        op = {'opId': 'op_retitle', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'rename',
              'nodeId': node_id, 'expectedRevision': node['revision'],
              'changes': [{'op': 'replace', 'path': '/title', 'value': title}]}
        return self.commit_ops([op], suffix)[0]['id']

    def pending_journal(self):
        """A non-terminal journal header: the recovery barrier must report it."""
        tx = 'tx_' + 'a' * 32
        manifest = {'transactionId': tx, 'status': 'prepared', 'changeSetId': 'chg_pending_fixture'}
        manifest['manifestHash'] = manifest_checksum(manifest)
        folder = self.project / 'transactions' / tx
        folder.mkdir(parents=True)
        (folder / 'manifest.json').write_bytes(encode_json(manifest))
        return tx

    def hold_write(self):
        """Hold the Core write gate from another thread until the returned `release()` is called.

        `release()` lets the writer go and waits until its thread has ended, so the gate is free when it
        returns. Setting an event alone would leave that to thread scheduling: on a loaded machine the
        caller's next read could still meet the writer (STORE_BUSY, status `busy`). The test's cleanup
        releases as well, so a test may ignore the return value.
        """
        held, let_go = threading.Event(), threading.Event()

        def worker():
            with project_access(self.project, mode='write'):
                held.set()
                let_go.wait(60)

        thread = threading.Thread(target=worker)

        def release():
            let_go.set()
            thread.join(60)
            self.assertFalse(thread.is_alive(), 'the writer thread did not leave the write gate')

        thread.start()
        self.addCleanup(release)
        self.assertTrue(held.wait(60), 'the writer thread did not get the write gate')
        return release


class ReadPayloadTests(GuiCase):
    def test_payloads_match_direct_core_calls(self):
        query = ModelQuery(self.project)
        project = gui_api.project_payload(self.ctx)['result']
        self.assertEqual(project['counts'], {'nodes': len(query.nodes), 'edges': len(query.edges), 'views': 1,
                                             'artifacts': 2, 'trash': 0})
        self.assertEqual(project['snapshotHash'], snapshot_hash(read_snapshot(self.project)))
        detail = gui_api.node_detail(self.ctx, TITLE_NODE)['result']
        self.assertEqual(detail['node']['hash'], document_hash(query.get_node(TITLE_NODE)))
        # The links tab's order (confirmed first, then the neighbour's key): the same Edges, sorted.
        self.assertEqual(sorted(detail['edges'], key=lambda e: e['id']), sorted(query.get_edges(TITLE_NODE, 'both'), key=lambda e: e['id']))
        self.assertEqual(detail['impact'], query.impact(TITLE_NODE))
        self.assertEqual(detail['references'], query.get_node_references(TITLE_NODE))
        self.assertEqual(detail['artifacts'], query.get_artifacts(TITLE_NODE))
        self.assertEqual(gui_api.impact_payload(self.ctx, TITLE_NODE, ['/content'])['result'],
                         query.impact(TITLE_NODE, ['/content']))
        related = gui_api.related_payload(self.ctx, TITLE_NODE, '2')
        self.assertEqual(related['result'], query.related(TITLE_NODE, 2))
        positions = related['gui']['layout']['positions']
        self.assertEqual(set(positions), {n['id'] for n in related['gui']['nodes']})
        self.assertTrue(all(len(xy) == 2 and all(isinstance(v, (int, float)) for v in xy) for xy in positions.values()))
        targets = gui_api.code_targets_payload(self.ctx, 'n_feat_012')['result']
        self.assertEqual(targets['codeTargets'], code_targets(self.project, 'n_feat_012'))
        self.assertEqual(targets['testRuns'], list_test_runs(self.project, node_id='n_feat_012'))
        self.assertEqual(gui_api.quality_payload(self.ctx)['result'], inspect_quality(self.project))
        self.assertEqual(gui_api.history_list(self.ctx, limit='5')['result'],
                         HistoryQuery(self.project).list_changes(limit=5))
        self.assertEqual(gui_api.views_payload(self.ctx)['result'], query.get_views())

    def test_code_overlay_adds_bound_files_only_when_asked(self):
        self.assertNotIn('code', gui_api.related_payload(self.ctx, 'n_feat_012', '1')['gui']['layout'])
        focus = gui_api.related_payload(self.ctx, 'n_feat_012', '1', code=True)['gui']['layout']['code']
        self.assertEqual(sorted(f['path'] for f in focus['files']), ['src/feature.py', 'tests/test_feature.py'])
        self.assertEqual(sorted((l['to'], l['relation']) for l in focus['links']),
                         [('n_feat_012', 'implements'), ('n_feat_012', 'verifies')])
        with self.assertRaises(ValueError):
            gui_api.flag('maybe', 'code')
        self.assertEqual([gui_api.flag(value, 'code') for value in (None, '', '0', 'false', '1', 'true')],
                         [False, False, False, False, True, True])

    def test_node_detail_carries_the_recorded_checks_of_its_two_badges(self):
        with project_access(self.project, mode='read') as root:
            query = check_model(read_snapshot(root))[0]
            for node_id in (TITLE_NODE, 'n_feat_012'):
                self.assertEqual(gui_api.node_detail(self.ctx, node_id)['gui']['verification'],
                                 node_verification(root, query, node_id))
        found = gui_api.node_detail(self.ctx, 'n_feat_012')['gui']['verification']
        self.assertEqual((found['content'], found['implementation']['state']), ({'state': 'none'}, 'stale_observation'))

    def test_cli_strings(self):
        detail = gui_api.node_detail(self.ctx, TITLE_NODE)
        self.assertTrue(detail['gui']['cli']['impact'].startswith(f'inspan impact {TITLE_NODE} --project '))

    def test_invalid_input_is_rejected_before_core(self):
        for call in (lambda: gui_api.search_payload(self.ctx, '  '),
                     lambda: gui_api.search_payload(self.ctx, 'rule', '0'),
                     lambda: gui_api.search_payload(self.ctx, 'rule', 'ten'),
                     lambda: gui_api.related_payload(self.ctx, TITLE_NODE, '7'),
                     lambda: gui_api.impact_payload(self.ctx, TITLE_NODE, ['content']),
                     lambda: gui_api.edges_payload(self.ctx, status='maybe')):
            with self.assertRaises(ValueError):
                call()
        with self.assertRaises(KeyError):
            gui_api.node_detail(self.ctx, 'n_missing_node')
        with self.assertRaises(HistoryError):
            gui_api.history_trace(self.ctx, 'chg_missing_fixture')

    def test_suggested_only_neighbours_are_marked(self):
        query = ModelQuery(self.project)
        edge = next(e for e in query.edges.values() if TITLE_NODE in (e['from'], e['to']))
        stored = self.read(f'model/edges/{edge["id"]}.json')
        stored['status'] = 'suggested'
        self.write(f'model/edges/{edge["id"]}.json', stored)
        other = edge['to'] if edge['from'] == TITLE_NODE else edge['from']
        neighbours = gui_api.node_detail(gui_api.GuiContext(self.project), TITLE_NODE)['gui']['suggestedNeighbors']
        self.assertIn(other, [n['id'] for n in neighbours])

    def test_link_neighbours_carry_a_brief_and_compact_labels_stay_as_they_are(self):
        query = ModelQuery(self.project)
        gui = gui_api.node_detail(self.ctx, TITLE_NODE)['gui']
        linked = {e['to'] if e['from'] == TITLE_NODE else e['from'] for e in query.get_edges(TITLE_NODE, 'both')}
        briefs = gui['neighborSummaries']
        self.assertTrue(briefs)
        self.assertLessEqual(set(briefs), linked, 'Edge neighbours only, not the impact list')
        for nid, text in briefs.items():
            self.assertEqual(text, gui_api.brief(query.nodes[nid]))
            self.assertLessEqual(len(text), gui_api.BRIEF_LIMIT)
        self.assertTrue(all(set(label) == set(gui_api.COMPACT) | {'standing'} for label in gui['neighbors'].values()))

    def test_brief_is_the_summary_else_the_first_sentence_of_the_description(self):
        # Same cases as BRIEF_CASES in gui/static/tests/detail.test.mjs.
        cases = [
            ('첫 문장이다. 둘째 문장이다.', 160, '첫 문장이다.'),
            ('Ends here!  Next one', 160, 'Ends here!'),
            ('v1.2 keeps   its\nwords. Then more', 160, 'v1.2 keeps its words.'),
            ('목록。다음', 160, '목록。'),
            ('no full stop at all', 160, 'no full stop at all'),
            ('x' * 30, 10, 'x' * 9 + '…'),
            ('\U0001F600' * 12, 10, '\U0001F600' * 9 + '…'),
        ]
        for description, limit, expected in cases:
            self.assertEqual(gui_api.brief({'content': {'description': description}}, limit), expected, description)
        self.assertEqual(gui_api.brief({'summary': ' 요약\n한 줄 ', 'content': {'description': '설명.'}}), '요약 한 줄')
        self.assertEqual(gui_api.brief({'summary': 's' * 200}), 's' * 159 + '…')
        for node in ({}, {'summary': '  ', 'content': {'states': []}}, {'content': {'description': 3}}):
            self.assertEqual(gui_api.brief(node), '')


class MorePayloadTests(GuiCase):
    def test_remaining_payloads_match_core(self):
        from inspan.core.artifact_observation import get_artifact_status
        from inspan.code.drift import drift_report
        query = ModelQuery(self.project)
        view_id = next(iter(query.views))
        view = gui_api.view_payload(self.ctx, view_id)
        self.assertEqual(view['result'], query.get_view(view_id))
        self.assertTrue(set(view['gui']['neighbors']) <= set(query.nodes))
        self.assertEqual(gui_api.artifact_payload(self.ctx, self.tests)['result'], get_artifact_status(self.project, self.tests))
        self.assertEqual(gui_api.artifacts_payload(self.ctx)['result'], query.get_artifacts())
        self.assertEqual(gui_api.drift_payload(self.ctx)['result']['status'], drift_report(self.project)['status'])
        self.assertEqual(gui_api.quality_payload(self.ctx, 'n_feat_012')['result'], inspect_quality(self.project, 'n_feat_012'))
        change = gui_api.history_list(self.ctx)['result']['items'][0]['changeSetId']
        self.assertEqual(gui_api.history_diff(self.ctx, change, 'artifact')['result'],
                         HistoryQuery(self.project).diff(change, entity='artifact'))
        self.assertEqual(gui_api.history_trace(self.ctx, change)['result'], HistoryQuery(self.project).trace(change))

    def test_pending_reports_unreadable_journals_and_erasures(self):
        from inspan.core.model_store import inspect_pending
        (self.project / 'transactions' / ('tx_' + 'b' * 32)).write_bytes(b'not a directory')
        events = self.project / 'erasures' / 'events'
        events.mkdir(parents=True, exist_ok=True)
        (events / 'er_broken_fixture.json').write_bytes(b'{}')
        pending = inspect_pending(self.project)
        self.assertEqual(pending['state'], 'recovery_required')
        self.assertEqual(sorted(u['kind'] for u in pending['unreadable']), ['erasure', 'transaction'])
        status = gui_api.status_payload(self.ctx)['result']
        self.assertEqual(status['state'], 'recovery_required')


class CacheAndStatusTests(GuiCase):
    def test_cache_reuses_the_query_until_a_probe_sees_a_change(self):
        clock = Clock()
        cache = gui_api.ModelCache(self.project, clock)
        first = cache.current().query
        self.assertIs(cache.current().query, first)
        self.assertEqual(cache.generation, 1)
        self.retitle(TITLE_NODE, 'Retitled for the cache test')
        self.assertIsNot(cache.current().query, first)
        self.assertEqual(cache.generation, 2)
        self.assertEqual(cache.query.get_node(TITLE_NODE)['title'], 'Retitled for the cache test')

    def test_max_age_rereads_even_without_a_visible_change(self):
        clock = Clock()
        cache = gui_api.ModelCache(self.project, clock)
        cache.current()
        verified = cache.verified_at
        clock.now += gui_api.MAX_AGE - 1
        cache.current()
        self.assertEqual(cache.verified_at, verified)
        clock.now += 2
        cache.current()
        self.assertGreater(cache.verified_at, verified)
        self.assertEqual(cache.generation, 1, 'same bytes keep the same generation')

    def test_no_lock_is_held_between_requests(self):
        gui_api.project_payload(self.ctx)
        gui_api.node_detail(self.ctx, TITLE_NODE)
        with project_access(self.project, mode='write', wait=0):
            pass

    def test_status_reports_ok_busy_and_recovery(self):
        ok = gui_api.status_payload(self.ctx)['result']
        self.assertEqual((ok['state'], ok['snapshotHash']), ('ok', snapshot_hash(read_snapshot(self.project))))
        release = self.hold_write()
        self.assertEqual(gui_api.status_payload(gui_api.GuiContext(self.project))['result']['state'], 'busy')
        with self.assertRaises(StoreBusyError):
            gui_api.project_payload(gui_api.GuiContext(self.project))
        release()
        tx = self.pending_journal()
        status = gui_api.status_payload(self.ctx)
        self.assertEqual(status['result']['state'], 'recovery_required')
        self.assertEqual([(p['id'], p['kind'], p['status']) for p in status['result']['pending']], [(tx, 'tx', 'prepared')])
        self.assertTrue(status['gui']['commands'][0].startswith(f'inspan recover {tx} --project '))
        self.assertIsNone(status['gui']['all'], 'one line: nothing to join')

    def test_several_recoveries_are_also_one_line_in_the_server_order(self):
        pending = {'state': 'recovery_required', 'unreadable': [],
                   'transactions': [{'id': 'tx_a', 'status': 'prepared'}, {'id': 'tx_b', 'status': 'prepared'}],
                   'erasures': [{'id': 'er_c'}]}
        with patch('inspan.gui.api.inspect_pending', return_value=pending):
            gui = gui_api.status_payload(self.ctx)['gui']
        project = shlex.quote(str(self.ctx.app))
        self.assertEqual(gui['commands'], [f'inspan recover {i} --project {project}' for i in ('er_c', 'tx_a', 'tx_b')],
                         'erasures resume first')
        self.assertEqual(gui['all'], ' && '.join(gui['commands']))


class HistoryCacheTests(GuiCase):
    """History-tab reads: one HistoryQuery per history state, every page reachable, one recovery-barrier check."""

    def test_one_history_query_serves_lists_pages_trace_and_diff_until_the_history_changes(self):
        first = self.retitle(TITLE_NODE, 'First title', 'first')
        with patch('inspan.gui.api.HistoryQuery', wraps=HistoryQuery) as built:
            page = gui_api.history_list(self.ctx, node=TITLE_NODE, limit='1')
            gui_api.history_list(self.ctx, node=TITLE_NODE, limit='1', offset='1')
            gui_api.history_list(self.ctx, node='n_feat_012')
            trace = gui_api.history_trace(self.ctx, first)
            diff = gui_api.history_diff(self.ctx, first, 'node', TITLE_NODE)
            self.assertEqual(built.call_count, 1, 'paging, another Node, trace and diff re-read no journal')
            fresh = HistoryQuery(self.project)
            self.assertEqual(page['result'], fresh.list_changes(node_id=TITLE_NODE, limit=1))
            self.assertEqual(trace['result'], fresh.trace(first))
            self.assertEqual(diff['result'], fresh.diff(first, entity='node', target_id=TITLE_NODE))
            built.reset_mock()
            second = self.retitle(TITLE_NODE, 'Second title', 'second')
            after = gui_api.history_list(self.ctx, node=TITLE_NODE, limit='1')
            self.assertEqual(built.call_count, 1, 'a new ChangeSet is a new history state')
        listed = gui_api.history_list(self.ctx, node=TITLE_NODE)['result']['items']
        self.assertIn(second, [item['changeSetId'] for item in listed])  # same-second ChangeSets sort by id
        self.assertEqual(after['result']['total'], page['result']['total'] + 1)
        self.assertEqual(after['gui']['counts']['total'], after['result']['total'])

    def test_every_change_of_a_node_is_reachable_page_by_page_with_the_same_totals(self):
        made = [self.retitle(TITLE_NODE, f'Title {n}', f'page{n}') for n in range(3)]
        whole = HistoryQuery(self.project).list_changes(node_id=TITLE_NODE, limit=100)
        self.assertGreaterEqual(whole['total'], 3)
        seen, offset = [], 0
        with patch('inspan.gui.api.history_counts', wraps=gui_api.history_counts) as counted:
            while True:
                page = gui_api.history_list(self.ctx, node=TITLE_NODE, limit='2', offset=str(offset))
                self.assertEqual(page['gui']['counts']['total'], whole['total'])
                self.assertIn(f'--limit 2 --offset {offset}', page['gui']['cli'])
                seen += [item['changeSetId'] for item in page['result']['items']]
                # The card that appended this page shows `seen`: its command prints exactly those rows.
                shown = page['gui']['shown']
                self.assertEqual(shown, {'cli': page['gui']['cli'].replace(f'--limit 2 --offset {offset}', f'--limit {len(seen)} --offset 0'),
                                         'rows': len(seen)})
                self.assertEqual([item['changeSetId'] for item in
                                  HistoryQuery(self.project).list_changes(node_id=TITLE_NODE, limit=shown['rows'])['items']], seen)
                offset += 2
                if not page['result']['hasMore']:
                    break
            self.assertEqual(counted.call_count, 1, 'the totals of one filter are counted once, not on every page')
        self.assertEqual(seen, [item['changeSetId'] for item in whole['items']])
        self.assertLessEqual(set(made), set(seen))
        self.assertEqual(len(seen), whole['total'], 'the oldest ChangeSet is on the last page')
        # One `inspan log` call prints at most HISTORY_LIMIT ChangeSets: a longer card is told how many its command prints.
        self.assertEqual(gui_api.HISTORY_LIMIT, 100)
        with patch('inspan.gui.api.HISTORY_LIMIT', 2):
            capped = gui_api.history_list(self.ctx, node=TITLE_NODE, limit='2', offset='2')
        self.assertEqual(capped['gui']['shown']['rows'], 2)
        self.assertIn('--limit 2 --offset 0', capped['gui']['shown']['cli'])
        self.assertIn('--limit 2 --offset 2', capped['gui']['cli'])
        beyond = gui_api.history_list(self.ctx, node=TITLE_NODE, limit='2', offset=str(whole['total']))
        self.assertEqual(beyond['result']['items'], [])
        self.assertNotIn('shown', beyond['gui'], 'an empty page shows nothing to print')

    def test_the_cache_keeps_the_journal_data_of_a_few_changesets_and_every_answer(self):
        kept = gui_api.HISTORY_EVIDENCE_KEPT
        made = [self.retitle(TITLE_NODE, f'Title {n}', f'kept{n}') for n in range(kept + 2)]
        fresh = HistoryQuery(self.project)
        expected = {node: fresh.list_changes(node_id=node, limit=100) for node in (TITLE_NODE, 'n_feat_012', 'n_ux_005')}
        page = gui_api.history_list(self.ctx, node=TITLE_NODE, limit='100')
        history = self.ctx.history.history
        self.assertGreater(page['result']['total'], kept)
        self.assertEqual(page['result'], expected[TITLE_NODE])
        self.assertLessEqual(len(history._evidence), kept, 'a Node listing reads every journal but keeps a few')
        self.assertLessEqual(len(history._manifests), kept)
        with patch('inspan.core.history.load_manifest', side_effect=AssertionError('a journal was read again')):
            for node in ('n_feat_012', 'n_ux_005', TITLE_NODE):  # what a listing needs of the journals is kept
                self.assertEqual(gui_api.history_list(self.ctx, node=node, limit='100')['result'], expected[node])
        for change_id in made:  # a trace or diff of a ChangeSet whose journal was dropped reads it again
            self.assertEqual(gui_api.history_trace(self.ctx, change_id)['result'], fresh.trace(change_id))
            self.assertEqual(gui_api.history_diff(self.ctx, change_id)['result'], fresh.diff(change_id))
            self.assertLessEqual(len(history._evidence), kept)
        self.assertIs(self.ctx.history.history, history, 'all of it from one HistoryQuery')

    def test_a_node_listing_checks_the_recovery_barrier_once_not_once_per_changeset(self):
        for n in range(3):
            self.retitle(TITLE_NODE, f'Title {n}', f'gate{n}')
        self.ctx.cache.current()
        with patch.object(model_store, 'pending_transactions', wraps=model_store.pending_transactions) as barrier:
            page = gui_api.history_list(self.ctx, node=TITLE_NODE)
        self.assertGreater(page['result']['total'], 2)
        self.assertEqual(barrier.call_count, 1)
        with project_access(self.project, mode='write', wait=0):
            pass  # the read gate is released when the request ends

    def test_the_history_probe_sees_a_manifest_rewritten_in_place_and_skips_what_it_cannot_stat(self):
        change = self.retitle(TITLE_NODE, 'Probe title', 'probe')
        before = gui_api.history_signature(self.project)
        self.assertEqual(before, gui_api.history_signature(self.project))
        tx = HistoryQuery(self.project).list_changes(limit=1)['items'][0]['transactions'][0]['transactionId']
        manifest = self.project / 'transactions' / tx / 'manifest.json'
        info = manifest.stat()
        os.utime(manifest, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))  # the folder mtime stays
        self.assertNotEqual(gui_api.history_signature(self.project), before)
        (self.project / 'transactions' / ('tx_' + 'b' * 32)).write_bytes(b'not a directory')
        names = [name for name, _ in gui_api.history_signature(self.project)]
        self.assertIn('transactions/tx_' + 'b' * 32, names)
        self.assertIn(f'changes/{change}.json', names)

    def test_a_failed_read_is_not_cached(self):
        self.pending_journal()
        with self.assertRaises(model_store.RecoveryRequiredError):
            gui_api.history_list(self.ctx)
        self.assertIsNone(self.ctx.history.history)


class IncompleteAndBrokenTests(unittest.TestCase):
    """What the detail tabs need to say a list is incomplete, and to name a broken Edge by its ends."""

    def test_node_detail_names_what_its_impact_list_could_not_follow(self):
        store = broken_project(self, 'missing_title', 'broken_edge')
        ctx = gui_api.GuiContext(store)
        query = ctx.query()
        detail = gui_api.node_detail(ctx, HEALTHY_NODE)
        expected = query.incomplete([HEALTHY_NODE, *(i['nodeId'] for i in detail['result']['impact'])])
        self.assertEqual(detail['gui']['incomplete'], expected)
        self.assertEqual(expected['brokenNodeIds'], [BROKEN_NODE])
        self.assertEqual({part['state'] for part in (detail['gui']['verification']['content'],
                                                     detail['gui']['verification']['implementation'])},
                         {'unavailable'}, 'an invalid model has no baselines to check against')
        self.assertEqual(detail['gui']['incomplete'], gui_api.impact_payload(ctx, HEALTHY_NODE)['gui']['incomplete'])
        records = detail['gui']['incompleteRecords']
        self.assertEqual(records, gui_api.impact_payload(ctx, HEALTHY_NODE)['gui']['incompleteRecords'])
        self.assertEqual(records['nodes'], [{'id': BROKEN_NODE, 'key': 'ARC-001', 'layer': 'L4'}])  # the title is what broke
        by_state = {}
        for edge in records['edges']:
            by_state.setdefault(edge['state'], []).append(edge)
        self.assertEqual([e['id'] for e in by_state['detached']], expected['detachedEdgeIds'])
        self.assertEqual({e['reason'] for e in by_state['detached']}, {'broken_endpoint'})
        [broken] = by_state['broken']
        self.assertEqual((broken['id'], broken['path']), ('e_092a1424d19353e4886c2db622d8a626',
                                                          'model/edges/e_092a1424d19353e4886c2db622d8a626.json'))
        # Every readable end of those Edges has a label, so the tab can name it.
        ends = {edge[side] for edge in records['edges'] for side in ('from', 'to') if side in edge} - {BROKEN_NODE}
        self.assertTrue(ends)
        self.assertLessEqual(ends, set(detail['gui']['neighbors']))

    def test_a_healthy_store_has_no_incomplete_keys(self):
        ctx = gui_api.GuiContext(broken_project(self))
        for gui in (gui_api.node_detail(ctx, HEALTHY_NODE)['gui'], gui_api.impact_payload(ctx, HEALTHY_NODE)['gui']):
            self.assertFalse({'incomplete', 'incompleteRecords'} & gui.keys())

    def test_a_broken_edge_record_carries_the_labels_of_its_ends(self):
        ctx = gui_api.GuiContext(broken_project(self, 'broken_edge'))
        found = gui_api.broken_payload(ctx, 'model/edges/e_092a1424d19353e4886c2db622d8a626.json')
        hint = found['result']['broken']['hint']
        self.assertEqual(set(found['gui']['neighbors']), {hint['from'], hint['to']})
        self.assertEqual(set(found['gui']['neighbors'][hint['from']]), set(gui_api.COMPACT) | {'standing'})

    def test_quality_points_at_validate_whenever_it_is_not_checked(self):
        ctx = gui_api.GuiContext(broken_project(self, 'edge_missing_node'))  # invalid, yet no record is broken
        payload = gui_api.quality_payload(ctx, HEALTHY_NODE)
        self.assertEqual((payload['result']['status'], payload['result']['brokenRecordCount']), ('not_checked', 0))
        self.assertEqual(payload['gui']['validate'], ctx.cli('validate'))
        self.assertNotIn('validate', gui_api.quality_payload(gui_api.GuiContext(broken_project(self)))['gui'])

    def test_a_command_without_project_can_be_printed(self):
        ctx = gui_api.GuiContext(broken_project(self))
        self.assertEqual(ctx.cli('bulk', 'section', 'index.json', 'sec_1', project=False), 'inspan bulk section index.json sec_1')
        self.assertTrue(ctx.cli('validate').startswith('inspan validate --project '))


class ApprovalReasonLabelTests(unittest.TestCase):
    """The history tab names why approval was required in the UI language (detail.mjs reasonLabel)."""

    STATIC = Path(__file__).resolve().parents[1] / 'src/inspan/gui/static'

    def labels(self, language, table):
        # The keys of `hist.<table>: {...}` in a strings file, as the page reads them.
        source = (self.STATIC / f'strings.{language}.mjs').read_text(encoding='utf-8')
        hist = source[source.index('\n  hist: {'):]
        block = re.search(r'\n    %s: \{\n(.*?)\n    \},' % table, hist, re.S).group(1)
        return set(re.findall(r'^      (\w+): \'[^\n]+\',$', block, re.M))

    def test_every_rule_and_reason_core_can_give_has_a_label_in_both_languages(self):
        # A rule or reason Core gains shows as an English sentence in the Korean page until it has a label here.
        rules = set(re.findall(r"'rule': '(\w+)'", inspect.getsource(approval._required_by)))
        self.assertEqual(rules, {'strict_mode', 'balanced_review', 'explicit_risk', 'operation_review', 'always_explicit',
                                 'human_terminal', 'important_change', 'owner_human', 'skeleton_change', 'last_verifies'})
        for language in ('en', 'ko'):
            self.assertEqual(self.labels(language, 'rule'), rules - {'balanced_review'}, language)
            self.assertEqual(self.labels(language, 'balanced'), set(approval.REASON_TEXT), language)

    def test_core_s_sentence_goes_on_from_the_english_label_where_the_label_copies_it(self):
        # In English the card then shows Core's sentence alone (approvalReason), with the Nodes Core adds to it.
        source = (self.STATIC / 'strings.en.mjs').read_text(encoding='utf-8')
        for reason, text in approval.REASON_TEXT.items():
            self.assertIn(f"      {reason}: '{text}',\n", source)
        self.assertIn("    balancedRule: (text) => `Balanced: ${text}`,\n", source)
        requirement = {'explicitRiskFlags': [], 'alwaysExplicit': ['repair.record']}
        details = {'rollback': {'operationIds': set(), 'nodeIds': set(), 'why': {'op_1 compensates chg_1'}}}
        said = {rule['rule']: rule['message'] for rule in approval._required_by(requirement, details, ['L1'])}
        self.assertEqual(said['balanced_review'], 'Balanced: compensates a committed change (op_1 compensates chg_1)')
        self.assertTrue(said['strict_mode'].startswith('Strict mode always requires approval'))
        self.assertIn("      strict_mode: 'Strict mode always requires approval',\n", source)
        self.assertIn(f"      always_explicit: '{said['always_explicit'].capitalize()}',\n", source)


if __name__ == '__main__':
    unittest.main()


class EstimatePayloadTests(GuiCase):
    def test_node_detail_exposes_derived_standing_and_question_ids(self):
        path = f'model/nodes/{TITLE_NODE}.json'
        node = self.read(path)
        node['lifecycle'] = 'draft'
        node['content']['x-inferred'] = [{'id': 'qi_gui', 'status': 'open', 'blocking': False,
            'guess': 'The current design', 'question': 'Is this confirmed?'}]
        self.write(path, node)
        result = gui_api.node_detail(gui_api.GuiContext(self.project), TITLE_NODE)
        self.assertEqual(result['gui']['standing'], 'estimate')
        self.assertEqual(result['gui']['openInferred'], ['qi_gui'])
