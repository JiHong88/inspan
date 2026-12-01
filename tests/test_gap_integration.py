"""Interactions between the design-gap groups: the Balanced Artifact policy (impact) meets the binding
relations and the file condition (relations)."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import unittest

from inspan.core.apply_engine import apply_changeset
from inspan.core.approval import artifact_review
import test_impact_hops  # module import: a TestCase bound by name here would be collected and run again


class BalancedRelationTests(test_impact_hops.HopProjectCase):
    def setUp(self):
        super().setUp()
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'balanced'}
        self.write('config.json', config)

    def register(self, relation, status, condition=None, suffix='rel'):
        artifact = {'path': f'src/{suffix}.py', 'bindings': [{
            'nodeId': 'n_product', 'relation': relation, 'status': status, 'reason': 'How the file relates'}]}
        if condition:
            artifact['condition'] = condition
        return self.proposal_with([self.operation('create_artifact',
                                                  basis='inferred' if status == 'suggested' else 'source_explicit', tempId='tmp:file',
                                                  artifact=artifact)], suffix)

    def test_a_suggested_new_relation_is_additive_and_a_confirmed_one_is_reviewed(self):
        prepared = self.prepared(self.register('follows', 'suggested'))
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.assertEqual(apply_changeset(self.project, prepared)['status'], 'applied')
        policy = self.prepared(self.register('deviates', 'confirmed', suffix='dev'))['approvalRequirement']
        self.assertEqual(policy['balancedReviewReasons'], ['artifact_change'])
        self.assertIn('adds a confirmed binding', policy['requiredBy'][0]['message'])

    def test_a_file_condition_is_reviewed_even_on_a_new_suggested_only_file(self):
        condition = {'state': 'stale', 'reason': 'Asserts the old status codes'}
        policy = self.prepared(self.register('verifies', 'suggested', condition))['approvalRequirement']
        self.assertTrue(policy['required'])
        self.assertIn('file condition', policy['requiredBy'][0]['message'])

    def test_artifact_review_of_conditions(self):
        base = {'id': 'a_x', 'path': 'src/a.py', 'revision': 1, 'bindings': []}
        dead = dict(base, revision=2, condition={'state': 'dead', 'reason': 'No caller left'})
        self.assertIn('condition', artifact_review(base, dead))
        self.assertIn('condition', artifact_review(dead, dict(base, revision=3)))
        self.assertIn('condition', artifact_review(None, dead))
        self.assertIsNone(artifact_review(dead, dict(dead, revision=3)))


if __name__ == '__main__':
    unittest.main()
