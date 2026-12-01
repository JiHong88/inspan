"""Draft holds follow ordinary policy and keep compiler stamps through Apply."""
import _paths  # noqa: F401
from copy import deepcopy

from inspan.core.apply_engine import ApplyError, prepare_apply
from inspan.core.approval import classify_operations, terminal_settings, weakens_drafts
from inspan.core.draft_age import draft_rows
from inspan.core.history import HistoryQuery
from inspan.core.query import ModelQuery
from test_node_lifecycle import LifecycleCase


class DraftApprovalTests(LifecycleCase):
    node_id = 'n_feat_012'
    node_path = 'model/nodes/n_feat_012.json'

    def hold_proposal(self, reason='Wait for the provider contract'):
        return self.update_proposal([{'op': 'add', 'path': '/content/x-draftHold', 'value': {'reason': reason}}])

    def test_hold_is_balanced_review_but_autonomous_can_apply_without_approval(self):
        self.set_lifecycle('draft')
        for mode, required in [('strict', True), ('balanced', True), ('autonomous', False)]:
            with self.subTest(mode=mode):
                self.policy(mode)
                prepared = self.prepare_proposal(self.hold_proposal())
                self.assertEqual(prepared['approvalRequirement']['required'], required)
                if mode == 'balanced':
                    self.assertTrue(any(rule.get('reason') == 'draft_hold'
                                        for rule in prepared['approvalRequirement']['requiredBy']))
        self.apply(prepared)
        hold = self.read(self.node_path)['content']['x-draftHold']
        self.assertEqual(hold['changeSetId'], prepared['changeSet']['id'])
        self.assertEqual(hold['heldSince'], hold['changeSetId'])

    def test_hold_stamps_cannot_be_forged_in_a_compiled_changeset(self):
        self.set_lifecycle('draft')
        change = self.compile(self.hold_proposal())
        patch = change['operations'][0]['patch']
        patch[-1]['value']['changeSetId'] = 'chg_forged'
        with self.assertRaises(ApplyError) as caught:
            prepare_apply(self.project, change)
        self.assertEqual(caught.exception.code, 'HOLD_STAMP_MISMATCH')

    def test_removing_a_hold_is_classified_even_from_a_settled_node(self):
        before = self.read(self.node_path)
        before['content']['x-draftHold'] = {'reason': 'Pending review', 'changeSetId': 'chg_before', 'heldSince': 'chg_before'}
        after = deepcopy(before)
        del after['content']['x-draftHold']
        types = classify_operations([({'entity': 'node', 'action': 'update'}, before, after)])
        self.assertIn('node.hold', types)

    def test_widening_draft_limits_is_a_terminal_setting_including_default_restoration(self):
        self.assertTrue(weakens_drafts({'graceChangeSets': 1}, None))
        self.assertFalse(weakens_drafts({'graceChangeSets': 30}, None))
        self.assertIn('approval.drafts', terminal_settings({'defaultMode': 'balanced'},
                                                         {'defaultMode': 'balanced', 'drafts': {'maxHoldChangeSets': 101}}))

    def test_history_without_index_keeps_derived_files_untouched(self):
        self.set_lifecycle('draft')
        self.apply(self.prepare_proposal(self.hold_proposal()))
        before = {path.relative_to(self.project): path.read_bytes() for path in self.project.rglob('*') if path.is_file()}
        history = HistoryQuery(self.project, index=False)
        history.node_sides(history.committed_changes()[0]['changeSetId'], [self.node_id])
        draft_rows(self.project, ModelQuery(self.project), history, write_cache=False)
        after = {path.relative_to(self.project): path.read_bytes() for path in self.project.rglob('*') if path.is_file()}
        self.assertEqual(before, after)
