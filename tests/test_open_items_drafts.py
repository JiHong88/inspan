"""The drafts gate distinguishes deadline transitions while keeping stable item identity."""
import _paths  # noqa: F401
from copy import deepcopy
import unittest

from inspan.report.open_items import digest, gate, item_key, item_keys
from test_open_items_questions import report_of


def report(state='fresh', age=0, entered='chg_first'):
    row = {'nodeId': 'n_example', 'key': 'EX-001', 'state': state, 'owner': 'ai', 'ageChangeSets': age,
           'enteredDraft': {'changeSetId': entered, 'origin': 'create'}}
    row['itemKey'] = item_key('drafts', row)
    result = report_of({'drafts': {'status': 'checked', 'items': [row]}})
    result['itemKeys'] = item_keys(result['categories'])
    return result


class DraftGateTests(unittest.TestCase):
    def test_fresh_and_held_are_visible_but_do_not_fail(self):
        for state in ('fresh', 'held', 'estimate'):
            self.assertEqual(gate(report(state), ['drafts'])['status'], 'passed')
        for state in ('due', 'estimate_due', 'hold_invalid', 'hold_expired', 'hold_exhausted'):
            self.assertEqual(gate(report(state), ['drafts'])['status'], 'failed')

    def test_age_is_not_identity_or_digest_but_crossing_deadline_is_new(self):
        early, later, due = report(age=1), report(age=20), report('due', age=21)
        self.assertEqual(early['itemKeys'], later['itemKeys'])
        self.assertEqual(early['digest'], later['digest'])
        self.assertEqual(gate(due, ['drafts'], baseline=early)['status'], 'failed')
        self.assertEqual(gate(report('due', 22), ['drafts'], baseline=due)['status'], 'passed')
        self.assertEqual(gate(report('due', 22, 'chg_reentered'), ['drafts'], baseline=due)['status'], 'failed')
