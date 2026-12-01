"""Direct edits of model JSON: a valid Node, Edge, View, Artifact or config.json file whose bytes differ from its
last journaled write (model_repair.outside_edits).

validate warns (edited_outside_core), open-items lists them under `edits` for a person, and either repair route
clears them: a journal restore (`inspan repair <path>`) or a replace_* Proposal that keeps the edit
(`inspan repair --draft-out`). A file the journal head wrote and that is gone is listed as `deleted` until it is put
back. Unrecorded, erased and ambiguous paths are not judged.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from project_support import MINIMAL
from test_repair_proposal import DOM_PATH, BASELINE_PATH, ReplaceCase
from inspan.cli.check import edited_warnings
from inspan.core.erasure import prepare_erasure
from inspan.core.model_repair import outside_edits
from inspan.core.model_store import project_access, read_snapshot, transaction_index
from inspan.core.project import init_project
from inspan.core.repair_proposal import draft_repair_proposal
from inspan.core.repair_restore import prepare_restore
from inspan.report.open_items import open_items


def edits(project):
    with project_access(project, mode='read') as root:
        return outside_edits(read_snapshot(root), transaction_index(root, write=False))


class OutsideEditTests(ReplaceCase):
    def edit_all(self):
        self.rewrite(DOM_PATH, lambda d: d.update(title='Edited by hand'))
        self.rewrite(self.edge_path, lambda d: d.update(reason='Edited by hand'))
        self.propose({'opId': 'op_config', 'action': 'update_config', 'expectedRevision': self.read('config.json')['revision'],
                      'changes': [{'op': 'replace', 'path': '/project/name', 'value': 'Journaled name'}]})
        self.rewrite('config.json', lambda d: d['project'].update(name='Edited by hand'))

    def paths(self):
        return sorted(item['path'] for item in edits(self.project))

    def test_validate_warns_and_open_items_lists_them_for_a_person(self):
        self.edit_all()
        self.assertEqual(self.paths(), sorted(['config.json', DOM_PATH, self.edge_path]))
        dom = next(item for item in edits(self.project) if item['path'] == DOM_PATH)
        self.assertEqual((dom['entity'], dom['nodeId'], dom['state']), ('node', 'n_dom_002', 'edited'))
        self.assertIn('key', dom)
        warnings = edited_warnings(self.project)
        self.assertEqual(len(warnings), 3)
        self.assertTrue(all(w.startswith('edited_outside_core: ') for w in warnings))
        category = open_items(self.project)['categories']['edits']
        self.assertEqual(sorted(item['path'] for item in category['items']), self.paths())
        self.assertEqual({item['owner'] for item in category['items']}, {'human'})
        self.assertTrue(all(item['next'].startswith('inspan repair ') for item in category['items']))

    def test_a_journal_restore_clears_the_edit(self):
        self.edit_all()
        prepared = prepare_restore(self.project, [DOM_PATH])
        self.apply(prepared)
        self.assertNotIn(DOM_PATH, self.paths())
        self.assertNotEqual(self.read(DOM_PATH)['title'], 'Edited by hand')

    def test_a_drafted_replace_keeps_the_edit_and_clears_it(self):
        self.edit_all()
        proposal, _ = draft_repair_proposal(self.project, [DOM_PATH, 'config.json'])
        self.assertTrue(all(op['basis'] == 'source_explicit' for op in proposal['operations']))
        self.assertFalse(any(q.get('blocking') for q in proposal['questions']))
        self.repair(proposal)
        self.assertEqual(self.read(DOM_PATH)['title'], 'Edited by hand')
        self.assertEqual(self.read('config.json')['project']['name'], 'Edited by hand')
        self.assertEqual(self.paths(), [self.edge_path])

    def test_an_unrecorded_file_and_an_erased_node_are_not_listed(self):
        self.rewrite(BASELINE_PATH, lambda d: d.update(title='Edited by hand'))  # never journaled
        self.assertEqual(self.paths(), [])
        result = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:secret',
                               'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'secret',
                                        'content': {'description': 'UNIQUE_secret_payload'}}})
        node_id = self.read(f'changes/{result["changeSetId"]}.json')['operations'][0]['targetId']
        self.apply(prepare_erasure(self.project, node_id))
        self.assertEqual(self.paths(), [])

    def test_a_file_deleted_by_hand_is_listed_and_clears_when_put_back(self):
        result = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:rule',
                               'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'Deleted by hand',
                                        'content': {'description': 'Gone without a ChangeSet'}}})
        node_id = self.read(f'changes/{result["changeSetId"]}.json')['operations'][0]['targetId']
        path = f'model/nodes/{node_id}.json'
        kept = (self.project / path).read_bytes()
        (self.project / path).unlink()
        [item] = edits(self.project)
        self.assertEqual(item, {'path': path, 'entity': 'node', 'targetId': node_id, 'nodeId': node_id,
                                'state': 'deleted', 'changeSetId': result['changeSetId']})
        [warning] = edited_warnings(self.project)
        self.assertTrue(warning.startswith('deleted_outside_core: ' + path))
        self.assertIn(f"inspan diff {result['changeSetId']} --entity node --target {node_id}", warning)
        [row] = open_items(self.project)['categories']['edits']['items']
        self.assertEqual((row['state'], row['owner']), ('deleted', 'human'))
        self.assertTrue(row['next'].startswith(f"inspan diff {result['changeSetId']} --entity node"))
        (self.project / path).write_bytes(kept)
        self.assertEqual(edits(self.project), [])

    def test_a_fresh_project_and_the_minimal_fixture_list_nothing(self):
        with tempfile.TemporaryDirectory(prefix='inspan-outside-edits-') as temp:
            init_project(Path(temp))
            self.assertEqual(edits(Path(temp) / '.inspan'), [])
            fixture = Path(temp) / 'minimal' / '.inspan'
            shutil.copytree(MINIMAL, fixture)
            self.assertEqual(edits(fixture), [])


if __name__ == '__main__':
    unittest.main()
