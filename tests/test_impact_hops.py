"""Impact routes: one shared hop table (impactHops) instead of per-candidate viaEdgeIds lists.

compute_impacts must find the same candidates as the frozen per-candidate oracle; the hop union must
equal the oracle's Edge union and each candidate's closure must contain the oracle's list (equal on
chains and fanouts). Only Core-computed hops are stored as a hop table; a candidate without hops keeps
an explicit viaEdgeIds list. Apply, history, trace, log, erasure, rollback and validate read both forms.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import io
import json
from contextlib import redirect_stdout
import random
import unittest

from impact_oracle import get_impacts
from test_rollback import RollbackProjectCase
from inspan.cli import main as cli
from inspan.core.apply_engine import ApplyError, apply_changeset, prepare_apply, request_hash
from inspan.core.query import ModelQuery
from inspan.core.erasure import _redact_change, prepare_erasure
from inspan.core.history import HistoryError, HistoryQuery
from inspan.core.impact_paths import all_edge_ids, check_hops, edge_ids, route_hops, set_impacts
from inspan.core.impact_review import get_impact_reviews
from inspan.core.proposal_compiler import compute_impacts
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_project


class Graph:
    """The two methods compute_impacts and the oracle read, over plain dicts."""
    impact = ModelQuery.impact
    impact_tree = ModelQuery.impact_tree

    def __init__(self, nodes, edges):
        self.nodes = {nid: {} for nid in nodes}
        self.edges = {e['id']: e for e in edges}

    def get_node(self, node_id):
        return self.nodes[node_id]


def edge(index, source, target, watch=None):
    value = {'id': f'e_{index:05d}', 'from': source, 'to': target, 'type': 'depends_on', 'status': 'confirmed'}
    if watch:
        value['watchPaths'] = watch
    return value


def record(query, seeds, final_edges, touched, sources):
    items, hops = compute_impacts(query, seeds, final_edges, touched, sources)
    return set_impacts({}, deepcopy(items), hops), items


class PropertyTests(unittest.TestCase):
    def compare(self, query, seeds, final_edges, touched, sources, exact=False):
        oracle = get_impacts(query, seeds, final_edges, touched, sources)
        stored, items = record(query, seeds, final_edges, touched, sources)
        self.assertEqual([{k: v for k, v in i.items() if k != 'viaEdgeIds'} for i in oracle],
                         [{k: v for k, v in i.items() if k != 'viaEdgeIds'} for i in items])
        self.assertEqual(all_edge_ids(stored), {eid for i in oracle for eid in i['viaEdgeIds']})
        for item in oracle:
            route = set(edge_ids(stored, item['nodeId']))
            self.assertLessEqual(set(item['viaEdgeIds']), route, item['nodeId'])
            if exact:
                self.assertEqual(sorted(route), item['viaEdgeIds'], item['nodeId'])
        hops = stored.get('impactHops', [])
        final = {e['id']: e for e in final_edges}
        self.assertIsNone(check_hops(hops, query.edges, final))
        self.assertLessEqual(len(hops), 2 * len(query.edges.keys() | final.keys()))
        if not hops:
            self.assertEqual(stored['impacts'], oracle)  # no hops: the oracle's explicit lists
        return stored, oracle

    def test_random_graphs_match_the_oracle(self):
        rng = random.Random(7)
        for trial in range(250):
            with self.subTest(trial=trial):
                size = rng.randint(2, 18)
                nodes = [f'n_{i:04d}' for i in range(size)]
                edges = []
                for i in range(size):
                    for j in range(size):
                        # Mostly a DAG, sometimes a cycle in the start graph.
                        if i != j and rng.random() < (0.18 if j < i else 0.03):
                            watch = rng.choice([None, None, ['/content/a'], ['/content/b']])
                            edges.append(edge(len(edges), nodes[i], nodes[j], watch))
                final = []
                for e in edges:
                    roll = rng.random()
                    if roll < 0.1:
                        continue  # removed
                    if roll < 0.2:
                        e = dict(e, to=rng.choice([n for n in nodes if n != e['from']]))  # re-pointed
                    final.append(e)
                if rng.random() < 0.3:
                    final.append(edge(900 + trial % 50, nodes[-1], nodes[0]))  # planned Edge
                query = Graph(nodes, edges)
                touched = set(rng.sample(nodes, rng.randint(1, max(1, size // 3))))
                seeds = [(nid, rng.choice([None, ['/content/a']])) for nid in sorted(touched)]
                sources = set()
                for e in rng.sample(edges, min(len(edges), rng.randint(0, 2))):
                    seeds.append((e['from'], None))
                    sources.add(e['from'])
                self.compare(query, seeds, final, touched, sources)

    def test_chain_and_fanout_routes_equal_the_old_lists(self):
        nodes = [f'n_{i:04d}' for i in range(30)]
        chain = [edge(i, nodes[i], nodes[i + 1]) for i in range(29)]
        stored, _ = self.compare(Graph(nodes, chain), [(nodes[-1], None)], chain, {nodes[-1]}, set(), exact=True)
        self.assertEqual(len(stored['impactHops']), 29)
        fanout = [edge(i, nodes[i], nodes[-1]) for i in range(29)]
        stored, _ = self.compare(Graph(nodes, fanout), [(nodes[-1], None)], fanout, {nodes[-1]}, set(), exact=True)
        self.assertEqual(len(stored['impactHops']), 29)

    def test_comb_is_linear(self):
        # A touched chain t0 <- t1 <- ... with one untouched dependent per step: a bulk-input batch.
        m = 100
        touched = [f'n_t{i:04d}' for i in range(m)]
        nodes = touched + [f'n_c{i:04d}' for i in range(m)]
        edges = [edge(i, touched[i], touched[i - 1]) for i in range(1, m)]
        edges += [edge(m + i, f'n_c{i:04d}', touched[i]) for i in range(m)]
        stored, oracle = self.compare(Graph(nodes, edges), [(t, None) for t in touched], edges, set(touched), set())
        self.assertEqual(sum(len(i['viaEdgeIds']) for i in oracle), m * (m + 1) // 2)
        self.assertEqual(len(stored['impactHops']), 2 * m - 1)

    def test_closure_stops_on_a_cycle_of_hops(self):
        hops = [{'nodeId': 'n_aaa', 'edgeId': 'e_ab', 'toNodeId': 'n_bbb'},
                {'nodeId': 'n_bbb', 'edgeId': 'e_ba', 'toNodeId': 'n_aaa'}]
        self.assertEqual([h['edgeId'] for h in route_hops(hops, 'n_aaa')], ['e_ab', 'e_ba'])
        stored = {'impacts': [{'nodeId': 'n_aaa', 'decision': 'review'},
                              {'nodeId': 'n_ccc', 'viaEdgeIds': ['e_x'], 'decision': 'review'}], 'impactHops': hops}
        self.assertEqual(edge_ids(stored, 'n_aaa'), ['e_ab', 'e_ba'])
        self.assertEqual(edge_ids(stored, 'n_ccc'), ['e_x'])  # an explicit list wins
        self.assertEqual(all_edge_ids(stored), {'e_ab', 'e_ba', 'e_x'})


class HopProjectCase(RollbackProjectCase):
    """n_product -> n_consumer -> n_foundation <- n_architecture: editing n_foundation reaches all three."""

    def setUp(self):
        super().setUp()
        for eid, source, target in (('e_product', 'n_product', 'n_consumer'),
                                    ('e_architecture', 'n_architecture', 'n_foundation')):
            self.write(f'model/edges/{eid}.json', {
                'schemaVersion': '0.0.1', 'id': eid, 'revision': 1, 'from': source, 'to': target,
                'type': 'depends_on', 'status': 'confirmed', 'origin': 'human', 'reason': 'A real dependency'})

    HOPS = [{'nodeId': 'n_architecture', 'edgeId': 'e_architecture', 'toNodeId': 'n_foundation'},
            {'nodeId': 'n_consumer', 'edgeId': 'e_consumer', 'toNodeId': 'n_foundation'},
            {'nodeId': 'n_product', 'edgeId': 'e_product', 'toNodeId': 'n_consumer'}]

    def listed(self, prepared):
        """The same request with each candidate's route as its own viaEdgeIds list and no hop table."""
        listed = deepcopy(prepared)
        for value in (listed['changeSet'], listed):
            for item in value['impacts']:
                item['viaEdgeIds'] = edge_ids(prepared, item['nodeId'])
            value.pop('impactHops')
        listed['requestHash'] = request_hash(listed)
        return listed


class HopRecordTests(HopProjectCase):
    def test_candidates_store_hops_in_the_plan_request_and_record(self):
        change = self.compile(self.node_edit())
        self.assertEqual((change['schemaVersion'], change['impactHops']), ('0.0.1', self.HOPS))
        self.assertTrue(all('viaEdgeIds' not in item for item in change['impacts']))
        prepared = prepare_apply(self.project, change)
        self.assertEqual((prepared['schemaVersion'], prepared['impactHops']), ('0.0.1', self.HOPS))
        self.assertEqual(edge_ids(prepared, 'n_product'), ['e_consumer', 'e_product'])
        result = self.apply(prepared)
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual((history['schemaVersion'], history['impactHops']), ('0.0.1', self.HOPS))
        HistoryQuery(self.project).verify()
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_no_candidates_store_no_hops(self):
        change = self.compile(self.node_edit('n_product', suffix='leaf'))
        self.assertEqual((change['schemaVersion'], change['impacts']), ('0.0.1', []))
        self.assertNotIn('impactHops', change)
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['schemaVersion'], '0.0.1')  # impactAnalysis; hops only when computed
        self.assertNotIn('impactHops', prepared)
        # An edge-change source reached by no search keeps its empty list.
        unlink = self.compile(self.proposal_with([self.operation('unlink_nodes', edgeId='e_architecture',
                                                                 expectedRevision=1)], 'unlink'))
        self.assertEqual((unlink['schemaVersion'], unlink['impacts']), ('0.0.1', [
            {'nodeId': 'n_architecture', 'viaEdgeIds': [], 'decision': 'review',
             'reason': 'Outgoing dependency relation was changed'}]))
        self.assertNotIn('impactHops', unlink)
        result = self.apply(prepare_apply(self.project, unlink))
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['schemaVersion'], '0.0.1')
        self.assertNotIn('impactHops', history)

    def test_a_rollback_record_gains_the_hops_its_request_found(self):
        source = self.record(self.node_edit())
        prepared = self.rollback(source)
        self.assertEqual((prepared['changeSet']['schemaVersion'], prepared['schemaVersion']), ('0.0.1', '0.0.1'))
        self.assertNotIn('impactHops', prepared['changeSet'])
        result = self.apply(prepared)
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual((history['schemaVersion'], history['impactHops']), ('0.0.1', self.HOPS))
        HistoryQuery(self.project).verify()

    def test_a_plan_whose_hops_are_gone_records_an_explicit_list(self):
        change = self.compile(self.node_edit('n_product', suffix='leaf'))
        # A caller-listed candidate with a valid hop: Core does not recompute it, so it keeps
        # its route as an explicit list and the request has no hops of its own.
        change.update(impactHops=[self.HOPS[1]])
        change['impacts'] = [{'nodeId': 'n_consumer', 'decision': 'review', 'reason': 'Caller listed'}]
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['schemaVersion'], '0.0.1')
        self.assertNotIn('impactHops', prepared)
        self.assertEqual(prepared['impactAnalysis']['causes'], {'n_consumer': [{'kind': 'plan_listed'}]})
        self.assertEqual(prepared['impacts'], [{'nodeId': 'n_consumer', 'decision': 'review',
                                                'reason': 'Caller listed', 'viaEdgeIds': ['e_consumer']}])
        result = self.apply(prepared)
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['schemaVersion'], '0.0.1')
        self.assertNotIn('impactHops', history)
        HistoryQuery(self.project).verify()


class ApprovalTests(HopProjectCase):
    def test_a_request_whose_hops_became_lists_must_be_prepared_again(self):
        prepared = self.prepared(self.node_edit())
        listed = self.listed(prepared)
        with self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, listed, self.approve(listed))
        self.assertEqual(caught.exception.code, 'PRECONDITION_CONFLICT')
        self.assertIn('first difference at /impactHops', str(caught.exception))
        # The listed plan itself still prepares, now with hops.
        self.assertEqual(prepare_apply(self.project, listed['changeSet'])['impactHops'], self.HOPS)

    def test_edited_or_forged_hops_are_refused(self):
        prepared = self.prepared(self.node_edit())
        edited = deepcopy(prepared)
        edited['impactHops'].pop()
        edited['requestHash'] = request_hash(edited)
        with self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, edited, self.approve(edited))
        self.assertEqual(caught.exception.code, 'PRECONDITION_CONFLICT')
        forged = deepcopy(prepared['changeSet'])
        forged['impactHops'][0]['toNodeId'] = 'n_product'
        self.expect_error('INVALID_REFERENCE', prepare_apply, self.project, forged)
        missing = deepcopy(prepared['changeSet'])
        missing['impactHops'][0]['edgeId'] = 'e_missing'
        self.expect_error('INVALID_REFERENCE', prepare_apply, self.project, missing)
        unsorted = deepcopy(prepared['changeSet'])
        unsorted['impactHops'].reverse()
        error = self.expect_error('INVALID_REFERENCE', prepare_apply, self.project, unsorted)
        self.assertIn('without duplicates', str(error))

    def test_policy_reads_the_same_decisions(self):
        prepared = self.prepared(self.node_edit())
        listed = self.listed(prepared)
        self.assertEqual(prepare_apply(self.project, listed['changeSet'])['approvalRequirement'],
                         prepared['approvalRequirement'])

    def test_a_rollback_plan_cannot_carry_hops(self):
        source = self.record(self.node_edit())
        change = self.rollback(source)['changeSet']
        change.update(impactHops=self.HOPS)
        self.expect_error('INVALID_ROLLBACK', prepare_apply, self.project, change)


class ReaderTests(HopProjectCase):
    def test_trace_gives_each_hop_once_and_a_route_on_request(self):
        result = self.record(self.node_edit())
        history = HistoryQuery(self.project)
        trace = history.trace(result['changeSetId'])
        self.assertEqual([(h['nodeId'], h['edgeId'], h['toNodeId']) for h in trace['impactHopEvidence']],
                         [(h['nodeId'], h['edgeId'], h['toNodeId']) for h in self.HOPS])
        own = {item['nodeId']: [e['edgeId'] for e in item['edgeEvidence']] for item in trace['impactEvidence']}
        self.assertEqual(own, {'n_architecture': ['e_architecture'], 'n_consumer': ['e_consumer'],
                               'n_product': ['e_product']})
        self.assertNotIn('route', trace)
        route = history.trace(result['changeSetId'], route='n_product')['route']
        self.assertEqual(route, {'nodeId': 'n_product', 'source': 'impactHops', 'hops': self.HOPS[1:],
                                 'edgeIds': ['e_consumer', 'e_product']})
        with self.assertRaises(HistoryError) as caught:
            history.trace(result['changeSetId'], route='n_unrelated')
        self.assertEqual(caught.exception.code, 'NOT_IMPACT_CANDIDATE')
        output = io.StringIO()
        with redirect_stdout(output):
            code = cli.main(['trace', '--project', str(self.project), result['changeSetId'], '--route', 'n_product'])
        self.assertEqual(code or 0, 0)
        self.assertEqual(json.loads(output.getvalue())['route'], route)

    def test_review_candidates_of_records_with_hops_have_no_list(self):
        hopped = self.record(self.node_edit())
        plain = self.record(self.proposal_with([self.operation('unlink_nodes', edgeId='e_architecture',
                                                               expectedRevision=1)], 'unlink'))
        items = get_impact_reviews(self.project, hopped['changeSetId'])['items']
        self.assertEqual([i['candidate']['nodeId'] for i in items], ['n_architecture', 'n_consumer', 'n_product'])
        self.assertTrue(all('viaEdgeIds' not in i['candidate'] for i in items))
        # Own hops in edgeEvidence, the whole route only through --route.
        trace = HistoryQuery(self.project).trace(hopped['changeSetId'], route='n_product')
        product = next(i for i in trace['impactEvidence'] if i['nodeId'] == 'n_product')
        self.assertEqual([e['edgeId'] for e in product['edgeEvidence']], ['e_product'])
        self.assertEqual(trace['route']['edgeIds'], ['e_consumer', 'e_product'])
        # A record without hops keeps its explicit list, and its route is that list.
        self.assertEqual([i['candidate'].get('viaEdgeIds') for i in
                          get_impact_reviews(self.project, plain['changeSetId'])['items']], [[]])
        self.assertEqual(HistoryQuery(self.project).trace(plain['changeSetId'], route='n_architecture')['route'],
                         {'nodeId': 'n_architecture', 'source': 'viaEdgeIds', 'hops': [], 'edgeIds': []})

    def test_log_finds_every_hop_edge(self):
        result = self.record(self.node_edit())
        history = HistoryQuery(self.project)
        for edge_id in ('e_product', 'e_consumer', 'e_architecture'):
            items = history.list_changes(entity='edge', target_id=edge_id)['items']
            match = next(i for i in items if i['changeSetId'] == result['changeSetId'])
            self.assertIn('impact_reference', match['matches'], edge_id)

    def test_erasing_a_candidate_keeps_hop_ids_and_verifies(self):
        result = self.record(self.node_edit())
        self.record(self.proposal_with([self.operation('unlink_nodes', edgeId='e_architecture', expectedRevision=1)],
                                       'unlink'))
        self.assertEqual(self.apply(prepare_erasure(self.project, 'n_architecture'))['status'], 'applied')
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(history['impactHops'], self.HOPS)
        self.assertEqual(history['erasedNodeIds'], ['n_architecture'])
        self.assertEqual(HistoryQuery(self.project).trace(result['changeSetId'], route='n_product')['route']['edgeIds'],
                         ['e_consumer', 'e_product'])
        HistoryQuery(self.project).verify()
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_a_node_named_only_by_a_hop_makes_the_record_relevant(self):
        change = {'operations': [], 'trigger': {'targetId': 'n_other', 'reason': 'r'}, 'validation': {},
                  'impacts': [], 'impactHops': [{'nodeId': 'n_aaa', 'edgeId': 'e_x', 'toNodeId': 'n_hop_only'}]}
        self.assertEqual(_redact_change(change, 'n_hop_only', set())['erasedNodeIds'], ['n_hop_only'])
        self.assertNotIn('erasedNodeIds', _redact_change(change, 'n_none', set()))


if __name__ == '__main__':
    unittest.main()
