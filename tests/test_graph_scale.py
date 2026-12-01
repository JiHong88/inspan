"""Large graphs must keep the same dependency, rejection and Apply contracts.

No timing assertions: these tests specify correctness beyond Python's normal
recursion limit.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from synthetic_graph import make_snapshot, node_id, update_proposal, fixture_approval
from inspan.core.apply_engine import ApplyError, apply_changeset, check_model, prepare_apply
from inspan.core.query import ModelQuery
from inspan.core.model_store import decode_json, encode_json, read_snapshot
from inspan.core.impact_paths import edge_ids, set_impacts
from inspan.core.proposal_compiler import CompileError, compile_proposal, compute_impacts, cycle_path
from inspan.core import validate


class LargeGraphTests(unittest.TestCase):
    def test_deep_valid_graph_validates_and_reverse_impact_keeps_every_consumer(self):
        size = 1500
        snapshot = make_snapshot(size)
        before = dict(snapshot)
        self.assertEqual(validate.validate_documents(snapshot), ([], []))
        query, warnings = check_model(snapshot)
        self.assertEqual(warnings, [])
        found = query.impact(node_id(size - 1))
        self.assertEqual([item['nodeId'] for item in found], [node_id(i) for i in reversed(range(size - 1))])
        self.assertEqual(found[-1]['depth'], size - 1)
        self.assertEqual(len(found[-1]['viaEdgeIds']), size - 1)
        self.assertEqual(query.impact(node_id(size - 1), ['/content/other']), [])
        self.assertEqual(snapshot, before)

    def test_deep_cycle_is_reported_and_apply_rejects_it_without_recursion_failure(self):
        snapshot = make_snapshot(1500)
        edge = decode_json(snapshot['model/edges/e_scale_000000.json'])
        edge.update(id='e_cycle', **{'from': node_id(1499), 'to': node_id(1400)})
        snapshot['model/edges/e_cycle.json'] = encode_json(edge)
        errors, warnings = validate.validate_documents(snapshot)
        self.assertEqual(errors, [])  # Existing structural warning policy remains.
        self.assertEqual(len(warnings), 1)
        self.assertTrue(warnings[0].endswith(node_id(1499) + ' -> ' + node_id(1400)))
        query = ModelQuery.from_snapshot(snapshot)
        self.assertEqual(cycle_path(query.edges.values()), [node_id(i) for i in range(1400, 1500)] + [node_id(1400)])
        with self.assertRaises(ApplyError) as caught:
            check_model(snapshot)
        self.assertEqual(caught.exception.code, 'DEPENDENCY_CYCLE')

    def test_shared_dependencies_and_non_propagating_links_do_not_create_false_cycles(self):
        edge = {'status': 'confirmed', 'type': 'depends_on'}
        edges = [{**edge, 'from': source, 'to': target} for source, target in
                 [('a', 'b'), ('a', 'c'), ('b', 'd'), ('c', 'd')]]
        for fields in ({'status': 'suggested'}, {'status': 'rejected'}, {'type': 'related_to'}):
            with self.subTest(fields=fields):
                candidate = edges + [{**edge, 'from': 'd', 'to': 'a', **fields}]
                self.assertIsNone(cycle_path(candidate))
        candidate = edges + [{**edge, 'from': 'd', 'to': 'b'}]
        self.assertEqual(cycle_path(candidate), ['b', 'd', 'b'])
        self.assertEqual(cycle_path(reversed(candidate)), ['b', 'd', 'b'])

    def test_broad_impact_preserves_every_consumer_and_one_edge_per_path(self):
        query = ModelQuery.from_snapshot(make_snapshot(5000, 'fanout'))
        impacts = query.impact(node_id(4999))
        self.assertEqual({item['nodeId'] for item in impacts}, {node_id(i) for i in range(4999)})
        self.assertTrue(all(item['depth'] == 1 and len(item['viaEdgeIds']) == 1 for item in impacts))

    def test_overlapping_seeds_keep_sorted_unique_existing_paths_and_exclude_touched_nodes(self):
        query = ModelQuery.from_snapshot(make_snapshot(100))
        items, hops = compute_impacts(query, [(node_id(99), None), (node_id(50), None), (node_id(99), None)],
                                      list(query.edges.values()), {node_id(10)}, {node_id(70)})
        record = set_impacts({}, items, hops)
        self.assertEqual([item['nodeId'] for item in record['impacts']], [node_id(i) for i in range(99) if i != 10])
        self.assertEqual(len(record['impactHops']), 99)  # one hop per chain Edge, the touched n_10 included
        for item in record['impacts']:
            index = int(item['nodeId'].rsplit('_', 1)[1])
            self.assertEqual(edge_ids(record, item['nodeId']), [f'e_scale_{i:06d}' for i in range(index, 99)])
            self.assertEqual(item['decision'], 'review')

    def test_root_edit_of_a_deep_chain_journals_linear_routes(self):
        # Each of the 1,199 candidates stores one hop per chain Edge (about 0.2 KB each in a manifest copy),
        # not its whole path (about 720,000 Edge IDs in all, tens of MB per copy).
        size = 1200
        with tempfile.TemporaryDirectory(prefix='inspan-deep-root-') as directory:
            project = Path(directory) / '.inspan'
            for relative, data in make_snapshot(size).items():
                path = project / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            change, _ = compile_proposal(update_proposal(size - 1), project)
            self.assertEqual((change['schemaVersion'], len(change['impacts']), len(change['impactHops'])),
                             ('0.0.1', size - 1, size - 1))
            self.assertEqual(len(edge_ids(change, node_id(0))), size - 1)
            prepared = prepare_apply(project, change)
            result = apply_changeset(project, prepared, fixture_approval(prepared))
            self.assertEqual(result['status'], 'applied')
            manifest = project / f'transactions/{result["transactionId"]}/manifest.json'
            self.assertLess(manifest.stat().st_size, 3_000_000)
            self.assertLess((project / f'changes/{result["changeSetId"]}.json').stat().st_size, 600_000)

    def test_validator_reuse_never_reuses_documents_or_policy_between_snapshots(self):
        snapshot = make_snapshot(100)
        self.assertEqual(validate.validate_documents(snapshot), ([], []))
        changed = dict(snapshot)
        node = decode_json(changed[f'model/nodes/{node_id(0)}.json'])
        node['revision'] = 0
        node['content'] = {}
        changed[f'model/nodes/{node_id(0)}.json'] = encode_json(node)
        self.assertTrue(validate.validate_documents(changed)[0])
        node['revision'] = 1
        changed[f'model/nodes/{node_id(0)}.json'] = encode_json(node)
        self.assertTrue(validate.validate_documents(changed)[0])  # Content policy still enforced.
        self.assertEqual(validate.validate_documents(snapshot), ([], []))

    def test_deep_graph_compiles_applies_preserves_unrelated_bytes_and_rejects_new_cycle(self):
        snapshot = make_snapshot(1200)
        with tempfile.TemporaryDirectory(prefix='inspan-deep-apply-') as directory:
            project = Path(directory) / '.inspan'
            for relative, data in snapshot.items():
                path = project / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            proposal = update_proposal(0)  # Leaf consumer: deep graph, no downstream changes.
            change, _ = compile_proposal(proposal, project)
            self.assertEqual(change['impacts'], [])
            prepared = prepare_apply(project, change)
            # A value edit in the Autonomous fixture is a revision, not an explicit risk.
            self.assertEqual(prepared['approvalRequirement']['riskFlags'], [])
            self.assertFalse(prepared['approvalRequirement']['required'])
            self.assertEqual(read_snapshot(project), snapshot)
            result = apply_changeset(project, prepared)
            self.assertEqual(result['status'], 'applied')
            after = read_snapshot(project)
            # The report lists the one written Node and counts the other 1,199 in coverage.
            raw = (project / f'validations/{result["transactionId"]}.json').read_bytes()
            report = decode_json(raw)
            self.assertEqual([row['nodeId'] for row in report['nodes']], [node_id(0)])
            self.assertEqual(report['coverage']['liveNodes'], 1200)
            self.assertLess(len(raw), 2000)
            for relative, data in snapshot.items():
                if relative != f'model/nodes/{node_id(0)}.json':
                    self.assertEqual(after[relative], data, relative)
            self.assertEqual(decode_json(after[f'model/nodes/{node_id(0)}.json'])['revision'], 2)
            self.assertEqual(decode_json(after[f'model/nodes/{node_id(0)}.json'])['content']['description'], 'Revised rule')
            self.assertEqual(validate.validate_documents(after), ([], []))
            proposal['proposalId'] = 'prop_scale_cycle'
            proposal['operations'] = [{
                'opId': 'op_cycle', 'action': 'link_nodes', 'from': node_id(1199), 'to': node_id(0),
                'type': 'depends_on', 'basis': 'user_explicit', 'reason': 'Synthetic invalid cycle',
            }]
            with self.assertRaisesRegex(CompileError, 'cycle'):
                compile_proposal(proposal, project)
            self.assertEqual(read_snapshot(project), after)
