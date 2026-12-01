"""Reference inventory contracts needed before deletion or responsibility moves."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import unittest

from test_apply_engine import ProjectCase
from inspan.core.query import ModelQuery
from inspan.core.model_store import RecoveryRequiredError, document_hash, encode_json


NODE = 'n_dom_002'
OTHER = 'n_prd_003'


class NodeReferenceTests(ProjectCase):
    def setUp(self):
        super().setUp()
        # Use all relationship kinds/statuses: impact traversal alone would miss
        # references that still need an explicit decision in a removal plan.
        self.state = {path: raw for path, raw in self.snapshot().items()
                      if not path.startswith(('model/edges/', 'model/views/'))}
        for edge_id, source, target, kind, status in (
            ('e_consumer', OTHER, NODE, 'depends_on', 'confirmed'),
            ('e_constraint', NODE, 'n_arc_008', 'constrained_by', 'confirmed'),
            ('e_suggestion', 'n_feat_012', NODE, 'implements', 'suggested'),
            ('e_rejection', 'n_ux_005', NODE, 'verifies', 'rejected'),
            ('e_reference', 'n_feat_012', NODE, 'related_to', 'confirmed'),
            ('e_unrelated', 'n_ux_005', OTHER, 'depends_on', 'confirmed'),
        ):
            self.state[f'model/edges/{edge_id}.json'] = encode_json({
                'schemaVersion': '0.0.1', 'id': edge_id, 'revision': 1,
                'from': source, 'to': target, 'type': kind, 'status': status,
                'origin': 'human', 'reason': f'Fixture mentions {NODE}',
            })
        self.state['model/views/v_repeated.json'] = encode_json({
            'schemaVersion': '0.0.1', 'id': 'v_repeated', 'revision': 2,
            'title': 'Two distinct occurrences', 'sections': [
                {'title': 'First', 'nodeIds': [OTHER, NODE]},
                {'title': 'Second', 'nodeIds': [NODE]},
            ],
        })
        for artifact_id, bindings in (
            ('a_shared', [(NODE, 'implements', 'confirmed'), (NODE, 'verifies', 'suggested'),
                          (OTHER, 'implements', 'confirmed')]),
            ('a_unrelated', [(OTHER, 'implements', 'confirmed')]),
        ):
            self.state[f'model/artifacts/{artifact_id}.json'] = encode_json({
                'schemaVersion': '0.0.1', 'id': artifact_id, 'revision': 3,
                'path': f'{artifact_id}.py', 'description': f'Mentions {NODE}',
                'bindings': [{'nodeId': target, 'relation': relation, 'status': status,
                              'reason': 'Fixture'} for target, relation, status in bindings],
            })
        self.query = ModelQuery.from_snapshot(self.state)

    def inventory(self):
        return self.query.get_node_references(NODE)

    def test_all_formal_slots_in_both_directions_without_unrelated_entities(self):
        result = self.inventory()
        self.assertEqual((result['nodeId'], result['revision'], result['hash']),
                         (NODE, 3, document_hash(self.query.get_node(NODE))))
        self.assertEqual({(r['entity'], r['targetId'], r['path']) for r in result['references']}, {
            ('edge', 'e_consumer', '/to'), ('edge', 'e_constraint', '/from'),
            ('edge', 'e_suggestion', '/to'), ('edge', 'e_rejection', '/to'),
            ('edge', 'e_reference', '/to'),
            ('view', 'v_repeated', '/sections/0/nodeIds/1'),
            ('view', 'v_repeated', '/sections/1/nodeIds/0'),
            ('artifact', 'a_shared', '/bindings/0/nodeId'),
            ('artifact', 'a_shared', '/bindings/1/nodeId'),
        })
        self.assertEqual(len(result['references']), 9)

    def test_every_pointer_resolves_against_its_identified_document_version(self):
        tables = {'edge': self.query.edges, 'view': self.query.views, 'artifact': self.query.artifacts}
        for ref in self.inventory()['references']:
            with self.subTest(ref=ref):
                document = tables[ref['entity']][ref['targetId']]
                self.assertEqual(ref['revision'], document['revision'])
                self.assertEqual(ref['hash'], document_hash(document))
                target = document
                for part in ref['path'].split('/')[1:]:
                    target = target[int(part)] if isinstance(target, list) else target[part]
                self.assertEqual(target, NODE)

    def test_non_propagating_relations_are_inventoried_without_becoming_impacts(self):
        ids = {r['targetId'] for r in self.inventory()['references']}
        self.assertTrue({'e_suggestion', 'e_rejection', 'e_reference'} <= ids)
        self.assertNotIn('n_feat_012', {r['nodeId'] for r in self.query.impact(NODE)})

    def test_missing_node_is_an_error_instead_of_an_empty_inventory(self):
        with self.assertRaisesRegex(KeyError, 'unknown node'):
            self.query.get_node_references('n_missing')

    def test_unreferenced_node_returns_empty_even_when_mentioned_in_content(self):
        node = deepcopy(self.query.nodes[NODE])
        node.update(id='n_isolated', key='DOM-099')
        self.query.nodes[node['id']] = node
        self.query.nodes[NODE]['content']['description'] = 'See n_isolated'
        self.assertEqual(self.query.get_node_references(node['id'])['references'], [])

    def test_deprecated_node_still_requires_reference_decisions(self):
        before = self.inventory()['references']
        self.query.nodes[NODE]['lifecycle'] = 'deprecated'
        self.assertEqual(self.inventory()['references'], before)

    def test_node_edit_changes_its_version_without_inventing_new_references(self):
        before = self.inventory()
        self.query.nodes[NODE]['title'] = 'Revised responsibility'
        self.query.nodes[NODE]['revision'] += 1
        after = self.inventory()
        self.assertEqual(after['revision'], before['revision'] + 1)
        self.assertNotEqual(after['hash'], before['hash'])
        self.assertEqual(after['references'], before['references'])

    def test_rebinding_removes_only_the_moved_slots_and_keeps_other_consumers(self):
        before = self.inventory()['references']
        self.query.edges['e_consumer']['to'] = 'n_arc_008'
        self.query.views['v_repeated']['sections'][0]['nodeIds'].remove(NODE)
        self.query.artifacts['a_shared']['bindings'][0]['nodeId'] = 'n_feat_012'
        after = self.inventory()['references']
        removed = {('e_consumer', '/to'), ('v_repeated', '/sections/0/nodeIds/1'),
                   ('a_shared', '/bindings/0/nodeId')}
        self.assertEqual({(r['targetId'], r['path']) for r in after},
                         {(r['targetId'], r['path']) for r in before} - removed)
        for ref in after:
            previous = next(r for r in before if (r['targetId'], r['path']) == (ref['targetId'], ref['path']))
            if ref['entity'] == 'edge':
                self.assertEqual(ref, previous)
            else:
                self.assertNotEqual(ref['hash'], previous['hash'])

    def test_changed_relation_metadata_changes_hash_even_without_revision_bump(self):
        before = next(r for r in self.inventory()['references'] if r['targetId'] == 'e_consumer')
        self.query.edges['e_consumer']['watchPaths'] = ['/content/states']
        after = next(r for r in self.inventory()['references'] if r['targetId'] == 'e_consumer')
        self.assertEqual(before['revision'], after['revision'])
        self.assertNotEqual(before['hash'], after['hash'])

    def test_unrelated_edits_do_not_change_inventory(self):
        before = self.inventory()
        self.query.edges['e_unrelated']['revision'] += 1
        self.query.artifacts['a_unrelated']['description'] = 'Unrelated edit'
        self.query.nodes[OTHER]['title'] = 'Other responsibility'
        self.assertEqual(self.inventory(), before)

    def test_file_names_and_iteration_order_do_not_affect_result(self):
        renamed = {}
        for index, (path, raw) in enumerate(reversed(list(self.state.items()))):
            renamed[f'{path.rsplit("/", 1)[0]}/file-{index}.json' if path.startswith('model/') else path] = raw
        other = ModelQuery.from_snapshot(renamed)
        self.assertEqual(other.get_node_references(NODE), self.inventory())

    def test_returned_inventory_is_detached_and_query_does_not_modify_snapshot(self):
        original = dict(self.state)
        expected = self.inventory()
        changed = self.inventory()
        changed['references'][0]['targetId'] = 'corrupted'
        changed['references'].clear()
        self.assertEqual(self.inventory(), expected)
        self.assertEqual(self.state, original)

    def test_real_file_query_preserves_model_and_history(self):
        before = self.snapshot()
        result = ModelQuery(self.project).get_node_references(NODE)
        self.assertTrue(result['references'])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(list((self.project / 'transactions').glob('*')), [])

    def test_unfinished_transaction_blocks_reading_partial_references(self):
        self.crash_after(self.prepare(), 1)
        with self.assertRaises(RecoveryRequiredError):
            ModelQuery(self.project).get_node_references(NODE)


if __name__ == '__main__':
    unittest.main()
