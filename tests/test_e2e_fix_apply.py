"""E2E fixes from a large real project for prepare/apply: scoped warnings, Node key conflicts, settled status."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_apply_engine import ProjectCase  # also puts src on the path
from inspan.core import apply_engine as engine
from inspan.core.apply_engine import apply_changeset, prepare_apply

ROUTINE = ('n_arc_008', 'n_prd_003', 'n_ux_005')  # Nodes without a content schema that B neither writes nor reviews


class ApplyFixCase(ProjectCase):
    def retitle_feature(self):
        """B: an L6 edit independent of the fixture Proposal A (no shared written file, no dependents)."""
        proposal = deepcopy(self.proposal)
        proposal['proposalId'] = 'prop_e2e_fix_retitle_001'
        proposal['operations'] = [{
            'opId': 'op_retitle', 'action': 'update_node', 'reason': 'Clearer feature title.',
            'basis': 'user_explicit', 'nodeId': 'n_feat_012', 'expectedRevision': 1,
            'changes': [{'op': 'replace', 'path': '/title', 'value': '사건 상태 전이 기능 (보류 포함)'}],
        }]
        proposal['impactHints'] = []
        return self.compile(proposal)

    def create_requirement(self, proposal_id):
        proposal = deepcopy(self.proposal)
        proposal['proposalId'] = proposal_id
        proposal['operations'] = [deepcopy(next(op for op in self.proposal['operations'] if op['opId'] == 'op_notify'))]
        proposal['impactHints'] = []
        return self.compile(proposal)

    def approval(self, prepared):
        return self.approve(prepared) if prepared['approvalRequirement']['required'] else None

    def created_key(self, change):
        return next(op['data']['key'] for op in change['operations'] if op['action'] == 'create')


class ScopedWarningTests(ApplyFixCase):
    def test_prepare_lists_only_warnings_about_records_it_writes_or_reviews(self):
        prepared = prepare_apply(self.project, self.retitle_feature())
        self.assertIn('n_feat_012: content schema unavailable; semantic content unverified', prepared['warnings'])
        for node in ROUTINE:
            self.assertFalse(any(line.startswith(node) for line in prepared['warnings']), prepared['warnings'])
        self.assertIn('3 model warnings about records this ChangeSet neither writes nor reviews not listed '
                      '(inspan validate lists them)', prepared['warnings'])
        # A's own new Node and suggested Edge, and the Nodes it reviews, stay listed.
        a = self.compile()
        prepared = prepare_apply(self.project, a)
        created = {op['targetId'] for op in a['operations'] if op['action'] == 'create'}
        for record in created | set(ROUTINE):
            self.assertTrue(any(line.startswith(record + ': ') for line in prepared['warnings']), record)

    def test_an_independent_changeset_still_applies_after_another_one_changes_the_model_warnings(self):
        a, b = self.compile(), self.retitle_feature()
        prepared_a, prepared_b = prepare_apply(self.project, a), prepare_apply(self.project, b)
        self.assertEqual(apply_changeset(self.project, prepared_a, self.approval(prepared_a))['status'], 'applied')
        # A request's own warnings (here a forced extra line) are still compared with the approved ones.
        own = engine._request_warnings
        with patch.object(engine, '_request_warnings', lambda *args: own(*args) + ['forced request warning']):
            error = self.expect_error('PRECONDITION_CONFLICT', apply_changeset, self.project, prepared_b,
                                      self.approval(prepared_b))
        self.assertIn('first difference at /warnings', str(error))
        result = apply_changeset(self.project, prepared_b, self.approval(prepared_b))
        self.assertEqual(result['status'], 'applied', result)
        manifest = self.read(f'transactions/{result["transactionId"]}/manifest.json')
        self.assertEqual(manifest['request'], prepared_b)  # the approved request, warnings included
        report = self.read(f'validations/{result["transactionId"]}.json')
        self.assertIn('n_feat_012: content schema unavailable; semantic content unverified', report['warnings'])


class KeyConflictTests(ApplyFixCase):
    def test_a_key_taken_by_a_concurrent_change_is_named_as_a_key_conflict(self):
        first, second = self.create_requirement('prop_e2e_fix_key_001'), self.create_requirement('prop_e2e_fix_key_002')
        key = self.created_key(first)
        self.assertEqual(key, self.created_key(second))  # both compiled on the same base
        prepared_first, prepared_second = prepare_apply(self.project, first), prepare_apply(self.project, second)
        self.assertEqual(apply_changeset(self.project, prepared_first, self.approval(prepared_first))['status'], 'applied')
        for function, args in ((prepare_apply, (self.project, second)),
                               (apply_changeset, (self.project, prepared_second, self.approve(prepared_second)))):
            with self.subTest(function=function.__name__):
                message = str(self.expect_error('KEY_CONFLICT', function, *args))
                self.assertIn(f'Node key {key}', message)
                self.assertIn('Compile the Proposal again', message)
                self.assertNotIn('INVALID_MODEL', message)
        from inspan.gui.server import http_status
        self.assertEqual(http_status('KEY_CONFLICT'), 409)  # a conflict for the GUI too, like TARGET_EXISTS
        again = self.create_requirement('prop_e2e_fix_key_002')
        self.assertNotEqual(self.created_key(again), key)
        prepared = prepare_apply(self.project, again)
        self.assertEqual(apply_changeset(self.project, prepared, self.approval(prepared))['status'], 'applied')


class SettledStatusTests(ApplyFixCase):
    def test_a_request_that_needs_no_approval_is_not_awaiting_approval(self):
        change = self.retitle_feature()
        self.assertEqual(change['status'], 'awaiting_approval')  # compile cannot know the requirement
        self.write(f'changes/{change["id"]}.json', change)  # a stored copy of the plan stays the same plan
        prepared = prepare_apply(self.project, change)
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.assertEqual(prepared['changeSet']['status'], 'planned')
        required = prepare_apply(self.project, self.compile())
        self.assertTrue(required['approvalRequirement']['required'])
        self.assertEqual(required['changeSet']['status'], 'awaiting_approval')
        # A request prepared before the fix (awaiting_approval, no approval needed) still applies.
        older = deepcopy(prepared)
        older['changeSet']['status'] = 'awaiting_approval'
        older['requestHash'] = engine.request_hash(older)
        result = apply_changeset(self.project, older)
        self.assertEqual(result['status'], 'applied', result)
        self.assertEqual(self.read(f'changes/{change["id"]}.json')['status'], 'applied')

    def test_a_settled_request_applies_without_approval(self):
        prepared = prepare_apply(self.project, self.retitle_feature())
        self.assertEqual(prepared['changeSet']['status'], 'planned')
        result = apply_changeset(self.project, prepared)
        self.assertEqual(result['status'], 'applied', result)
        self.assertEqual(self.read(f'transactions/{result["transactionId"]}/manifest.json')['request'], prepared)


if __name__ == '__main__':
    unittest.main()
