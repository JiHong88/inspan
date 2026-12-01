"""The scan category separates missing slots, unsettled fills and ledger information."""
import _paths  # noqa: F401
from types import SimpleNamespace
import unittest

from inspan.report.open_items import _scan, _unsettled_scan, fail_on_categories, item_key
from test_draft_age import node
from test_skeleton import skeleton_nodes


class ScanCategoryTests(unittest.TestCase):
    def query(self):
        return SimpleNamespace(nodes=skeleton_nodes())

    def test_missing_slots_and_uncovered_folder_are_different_items(self):
        category = _scan(self.query(), {'status': 'given', 'ledger': 'ledger.json', 'index': 'index.json',
                                       'scan': {'sourcePaths': ['outside/a.py'], 'rows': [], 'info': []}}, None)
        self.assertEqual({row['kind'] for row in category['items']}, {'slot_unfilled', 'folder_uncovered'})
        slots = [row for row in category['items'] if row['kind'] == 'slot_unfilled']
        self.assertEqual(len({item_key('scan', row) for row in slots}), 2)

    def test_held_fill_does_not_create_unsettled_slot(self):
        query = self.query()
        query.nodes['n_fill'] = node('n_fill', content={'x-slot': 'sl_order'})
        categories = {'scan': _scan(query, None, None), 'drafts': {'items': [{'nodeId': 'n_fill', 'state': 'held'}]}}
        _unsettled_scan(categories, query, None)
        self.assertNotIn('unsettled_slot', {row['kind'] for row in categories['scan']['items']})
        categories['drafts']['items'][0]['state'] = 'fresh'
        _unsettled_scan(categories, query, None)
        self.assertIn('unsettled_slot', {row['kind'] for row in categories['scan']['items']})
        unsettled = next(row for row in categories['scan']['items'] if row['kind'] == 'unsettled_slot')
        self.assertEqual((unsettled['count'], unsettled['nodeIds']), (1, ['n_fill']))

    def test_scan_alias_differs_from_single_category(self):
        self.assertEqual(fail_on_categories(['scan'], '--category'), ['scan'])
        self.assertEqual(fail_on_categories(['scan']), ['questions', 'scan', 'conflicts', 'drafts'])

    def test_no_skeleton_information_is_not_a_gate_item(self):
        query = SimpleNamespace(nodes={})
        self.assertEqual(_scan(query, None, None), {'status': 'off', 'items': []})
        category = _scan(query, {'status': 'given', 'scan': {'rows': [], 'info': [{'kind': 'no_skeleton'}]}}, None)
        self.assertEqual(category['items'], [])
        self.assertEqual(category['info'], [{'kind': 'no_skeleton'}])
