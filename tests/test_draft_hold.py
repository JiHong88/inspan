"""Hold inputs cannot forge stamps, bypass estimate questions or extend a hold's age."""
import _paths  # noqa: F401
from copy import deepcopy
import unittest

from inspan.core.draft_hold import check_holds, hold_changed, read_hold, stamp_errors, stamped, write_errors
from test_draft_age import node


class DraftHoldTests(unittest.TestCase):
    def hold(self, **extra):
        return node(content={'x-draftHold': {'reason': 'Wait for the provider contract', **extra}})

    def test_writes_reject_create_estimate_and_settled_nodes(self):
        held = self.hold()
        self.assertEqual(write_errors(None, held, estimate=False)[0][0], 'HOLD_ON_CREATE')
        self.assertEqual(write_errors(node(), held, estimate=True)[0][0], 'HOLD_ON_ESTIMATE')
        held['lifecycle'] = 'review'
        self.assertEqual(write_errors(node(), held, estimate=False)[0][0], 'HOLD_ON_SETTLED')

    def test_shape_placeholder_length_and_reference_checks(self):
        for value, code in [({'reason': '<why>'}, 'HOLD_MALFORMED'), ({'reason': 'x' * 501}, 'HOLD_TOO_LONG'),
                            ({'reason': 'pending', 'until': {'kind': 'question', 'ref': 'q_ledger'}}, 'HOLD_MALFORMED'),
                            ({'reason': 'pending', 'until': {'kind': 'implementation', 'ref': 'n_missing'}}, 'HOLD_MALFORMED')]:
            with self.subTest(value=value):
                after = node(content={'x-draftHold': value})
                self.assertEqual(write_errors(node(), after, estimate=False, nodes={})[0][0], code)

    def test_host_stamps_are_overwritten_and_applied_stamps_are_checked(self):
        after = self.hold(changeSetId='forged', heldSince='forged')
        self.assertEqual(write_errors(node(), after, estimate=False), [])
        after['content']['x-draftHold'] = stamped(node(), after, 'chg_current', 'chg_current')
        self.assertEqual(stamp_errors('chg_current', node(), after), [])
        self.assertTrue(stamp_errors('chg_other', node(), after))
        self.assertEqual(read_hold(after)['changeSetId'], 'chg_current')

    def test_deletion_is_not_hold_change_removal_is_allowed(self):
        held = self.hold(changeSetId='chg_current', heldSince='chg_current')
        self.assertFalse(hold_changed(held, None))
        self.assertTrue(hold_changed(held, node()))
        self.assertEqual(write_errors(held, node(lifecycle='review'), estimate=False), [])

    def test_null_annotation_is_malformed_not_an_absent_hold(self):
        after = node(content={'x-draftHold': None})
        self.assertIn('problem', read_hold(after))
        self.assertEqual(write_errors(node(), after, estimate=False)[0][0], 'HOLD_MALFORMED')
        self.assertTrue(hold_changed(node(), after))
        self.assertTrue(stamp_errors('chg_current', node(), after))

    def test_changing_only_stamps_restores_original_value(self):
        before = self.hold(changeSetId='chg_first', heldSince='chg_first')
        after = self.hold(changeSetId='chg_forged', heldSince='chg_forged')
        operations = [{'id': 'op_hold', 'patch': []}]
        live = {'n_example': deepcopy(after)}
        check_holds([('op_hold', before, after, [])], live, operations, 'chg_current', None)
        self.assertEqual(live['n_example'], before)
        self.assertEqual(operations[0]['patch'][-1]['value'], before['content']['x-draftHold'])
