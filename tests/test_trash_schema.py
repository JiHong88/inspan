"""The trash entry's embedded Node obeys the same size caps as a live Node.

node.schema.json caps title at 200 and summary at 2000 characters; a trashed Node
must not keep a larger body that restore would then reject inconsistently.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))

from test_node_deletion import DeletionCase
from inspan.core.query import BrokenRecordError
from inspan.core.node_trash import prepare_node_restore
from inspan.core.proposal_compiler import CompileError, validate_entity
from inspan.core.validate import validate_project


class TrashSizeCapTests(DeletionCase):
    def test_trash_entry_rejects_the_same_title_and_summary_caps_as_a_live_node(self):
        _, entry = self.trash()
        ok = {**entry, 'node': {**entry['node'], 'title': 'x' * 200, 'summary': 'y' * 2000}}
        self.assertIsNone(validate_entity(ok, 'trash.schema.json'))
        self.assertIsNone(validate_entity(ok['node'], 'node.schema.json'))
        for field, size in (('title', 201), ('summary', 2001)):
            with self.subTest(field=field):
                bad = {**entry, 'node': {**entry['node'], field: 'x' * size}}
                for value, schema in ((bad, 'trash.schema.json'), (bad['node'], 'node.schema.json')):
                    with self.assertRaises(CompileError) as caught:
                        validate_entity(value, schema)
                    self.assertIn(f"'{field}']", str(caught.exception))  # ['node', 'title'] or ['title']
                    self.assertIn('is too long', str(caught.exception))

    def test_an_oversized_trashed_title_fails_validate_and_blocks_restore(self):
        _, entry = self.trash()
        path = f"trash/nodes/{entry['id']}.json"
        stored = self.read(path)
        stored['node']['title'] = 'x' * 300
        self.write(path, stored)
        errors, _ = validate_project(self.project, quiet=True)
        self.assertTrue(any(path in message and 'title' in message and 'is too long' in message for message in errors), errors)
        # The entry fails its schema, so the read itself reports the broken record and nothing is compiled.
        with self.assertRaises(BrokenRecordError) as caught:
            prepare_node_restore(self.project, entry['id'])
        self.assertEqual(caught.exception.as_dict()['path'], path)


if __name__ == '__main__':
    unittest.main()
