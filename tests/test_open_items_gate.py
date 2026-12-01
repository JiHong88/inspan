"""open-items gates for a loop: `itemKey`/`itemKeys`, `--baseline`, and the `loop` and `merge` aliases.

A loop that starts in a project with debt judges its own work: a gate given an earlier report as its baseline fails
only on items whose key is not in it. Every journey runs the real CLI on a temporary copy of the minimal fixture in a
temporary Git repository (so the implementation check is checked); the suggested Edges are synthetic fixture files.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import copy
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from git_support import GitFixture
from project_support import MINIMAL
from test_cli import CLI
from inspan.core.project import MANAGED_GATE, MERGE_GATE, SCAN_GATE, CUTOVER_GATE
from inspan.core.draft_age import DRAFT_FAIL_STATES
from inspan.report.open_items import (CATEGORIES, FAIL_ON, GATE_ALIASES, ITEM_KEY_FIELDS, digest, fail_on_categories,
                                      fold_report, item_key, open_items)

# (type, from, to) of the synthetic suggested Edges: one logical Edge each, all between Nodes of non-strict layers
# (L2-L6 of the fixture), so every one is the AI's to judge.
SUGGESTED = [('related_to', 'n_prd_003', 'n_ux_005'), ('related_to', 'n_prd_003', 'n_arc_008'),
             ('related_to', 'n_prd_003', 'n_feat_012'), ('related_to', 'n_ux_005', 'n_arc_008'),
             ('related_to', 'n_ux_005', 'n_feat_012'), ('related_to', 'n_arc_008', 'n_feat_012'),
             ('depends_on', 'n_ux_005', 'n_prd_003'), ('depends_on', 'n_arc_008', 'n_prd_003'),
             ('depends_on', 'n_arc_008', 'n_ux_005'), ('depends_on', 'n_feat_012', 'n_ux_005'),
             ('depends_on', 'n_feat_012', 'n_arc_008'), ('constrained_by', 'n_arc_008', 'n_prd_003'),
             ('constrained_by', 'n_feat_012', 'n_prd_003')]


class GateCase(GitFixture, unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-gate-')
        self.addCleanup(temp.cleanup)
        self.app = Path(temp.name) / 'app'
        self.app.mkdir()
        self.project = self.app / '.inspan'
        shutil.copytree(MINIMAL, self.project)
        self.edges = 0
        self.add_edges(9)
        self.init_git(self.app)
        self.git_commit()
        self.folder = Path(temp.name)

    def add_edges(self, count):
        """`count` more suggested Edges between the fixture's non-strict Nodes (owner ai)."""
        for _ in range(count):
            kind, source, target = SUGGESTED[self.edges]
            self.edges += 1
            edge = {'schemaVersion': '0.0.1', 'id': f'e_suggested_{self.edges:02d}', 'revision': 1, 'from': source,
                    'to': target, 'type': kind, 'status': 'suggested', 'origin': 'ai',
                    'reason': 'Synthetic suggested Edge fixture'}
            (self.project / f'model/edges/{edge["id"]}.json').write_text(json.dumps(edge), encoding='utf-8')

    def run_cli(self, *args):
        return subprocess.run([*CLI, 'open-items', '--project', str(self.app), '--no-ledger', *map(str, args)],
                              capture_output=True, text=True, encoding='utf-8', timeout=120)

    def report(self, *args):
        found = self.run_cli('--format', 'json', *args)
        self.assertEqual(found.returncode, 0, found.stderr)
        return json.loads(found.stdout)

    def baseline(self, report, name='baseline.json'):
        path = self.folder / name
        path.write_text(json.dumps(report), encoding='utf-8')
        return path


class ItemKeyTests(GateCase):
    def test_every_item_has_a_key_and_the_report_lists_them_all(self):
        report = open_items(self.project)
        keys = [item['itemKey'] for category in report['categories'].values() for item in category['items']]
        self.assertEqual(len(report['categories']['edges']['items']), 9)
        self.assertTrue(all(isinstance(key, str) and len(key) == 16 for key in keys))
        self.assertEqual(report['itemKeys'], sorted(set(keys)))
        self.assertEqual(len(set(keys)), len(keys), 'no two items share a key')

    def test_an_item_that_changes_state_keeps_its_key_and_digest_does_not_change(self):
        report = open_items(self.project)
        item = report['categories']['edges']['items'][0]
        progressed = {**item, 'state': 'stale', 'errors': [{'code': 'X'}], 'errorKinds': ['x'], 'hitCount': 3,
                      'implementationFreshness': 'stale', 'regression': True, 'next': 'inspan something else'}
        self.assertEqual(item_key('edges', progressed), item['itemKey'])
        self.assertNotEqual(item_key('edges', {**item, 'edgeId': 'e_other'}), item['itemKey'])
        self.assertNotEqual(item_key('code', item), item['itemKey'], 'the category is part of the key')
        self.assertEqual(ITEM_KEY_FIELDS[-1], 'decisionId')
        # digest reads its own identity fields: itemKey is not one of them.
        bare = copy.deepcopy(report['categories'])
        for category in bare.values():
            for entry in category['items']:
                entry.pop('itemKey')
        self.assertEqual(digest(bare), report['digest'])

    def test_a_folded_output_keeps_every_item_key(self):
        self.add_edges(3)  # 12 suggested Edges: more than FOLD_AT, so the text and JSON fold them to 5
        folded = self.report()
        self.assertEqual(len(folded['categories']['edges']['items']), 5)
        self.assertEqual(folded['categories']['edges']['folded']['total'], 12)
        full = self.report('--details')
        keys = sorted({item['itemKey'] for category in full['categories'].values() for item in category['items']})
        self.assertEqual(folded['itemKeys'], keys)
        self.assertEqual(fold_report(open_items(self.project))['itemKeys'], keys)
        # The folded output is a complete baseline.
        gated = self.run_cli('--owner', 'ai', '--fail-on', 'any', '--baseline', self.baseline(folded), '--format', 'json')
        self.assertEqual(gated.returncode, 0, gated.stderr)
        self.assertEqual(json.loads(gated.stdout)['gate']['status'], 'passed')


class BaselineTests(GateCase):
    def test_a_baseline_passes_the_items_it_knows_and_fails_a_new_one(self):
        before = self.report()
        ai_items = sum(item['owner'] == 'ai' for category in before['categories'].values() for item in category['items'])
        path = self.baseline(before)
        unguarded = self.run_cli('--owner', 'ai', '--fail-on', 'any', '--format', 'json')
        self.assertEqual(unguarded.returncode, 1, 'without a baseline the debt fails the gate')
        self.assertIn('edges', json.loads(unguarded.stdout)['gate']['failed'])
        passed = self.run_cli('--owner', 'ai', '--fail-on', 'any', '--baseline', path, '--format', 'json')
        self.assertEqual(passed.returncode, 0, passed.stderr)
        verdict = json.loads(passed.stdout)['gate']
        self.assertEqual(verdict, {'failOn': list(CATEGORIES), 'failed': [], 'notChecked': [], 'owner': 'ai',
                                   'baseline': {'digest': before['digest'], 'known': ai_items, 'new': 0},
                                   'selected': {'drafts': list(DRAFT_FAIL_STATES)}, 'status': 'passed'})
        self.add_edges(1)
        failed = self.run_cli('--owner', 'ai', '--fail-on', 'any', '--baseline', path, '--format', 'json')
        self.assertEqual(failed.returncode, 1, failed.stderr)
        verdict = json.loads(failed.stdout)['gate']
        self.assertEqual((verdict['status'], verdict['failed'], verdict['baseline']),
                         ('failed', ['edges'], {'digest': before['digest'], 'known': ai_items, 'new': 1}))
        text = self.run_cli('--owner', 'ai', '--fail-on', 'any', '--baseline', path)
        self.assertEqual(text.returncode, 1)
        self.assertIn(f"failed (edges; baseline {before['digest']}: {ai_items} known, 1 new)", text.stdout)

    def test_an_unreadable_baseline_is_refused_before_the_work(self):
        missing = self.folder / 'missing.json'
        keyless = self.baseline({'kind': 'open_items', 'digest': 'abc'}, 'keyless.json')
        broken = self.folder / 'broken.json'
        broken.write_text('{not json', encoding='utf-8')
        wrong = self.baseline({'itemKeys': [1, 2]}, 'wrong.json')
        for path in (missing, keyless, broken, wrong, self.folder):
            with self.subTest(path=path.name):
                refused = self.run_cli('--fail-on', 'any', '--baseline', path)
                self.assertEqual(refused.returncode, 2, refused.stderr)
                error = json.loads(refused.stderr)['error']
                self.assertEqual((error['code'], error['action'], error['retryable']),
                                 ('BASELINE_UNREADABLE', 'fix_input', False))
                self.assertEqual(refused.stdout, '')
        alone = self.run_cli('--baseline', self.baseline(self.report()))
        self.assertEqual((alone.returncode, json.loads(alone.stderr)['error']['code']), (2, 'INVALID_INPUT'))


class GateAliasTests(unittest.TestCase):
    def test_loop_and_merge_expand_to_the_two_gates(self):
        self.assertEqual(MANAGED_GATE, 'code,implementation,coverage,tests,edits,lag,docs')
        self.assertEqual(MERGE_GATE, MANAGED_GATE + ',questions,conflicts,deferred,rules,drafts')
        self.assertEqual(GATE_ALIASES, {'loop': MANAGED_GATE, 'merge': MERGE_GATE, 'scan': SCAN_GATE, 'cutover': CUTOVER_GATE})
        self.assertEqual(FAIL_ON[-4:], ('loop', 'merge', 'cutover', 'any'))
        self.assertEqual(fail_on_categories(['loop']), ['code', 'lag', 'docs', 'implementation', 'coverage', 'tests',
                                                        'edits'])
        self.assertEqual(fail_on_categories(['merge']), ['questions', 'code', 'lag', 'docs', 'implementation', 'coverage',
                                                         'tests', 'rules', 'conflicts', 'drafts', 'deferred', 'edits'])
        self.assertEqual(fail_on_categories(['loop,conflicts']), fail_on_categories([MANAGED_GATE + ',conflicts']))
        self.assertEqual(fail_on_categories(['merge', 'any']), list(CATEGORIES))
        for name in ('unguarded', 'edges', 'unreviewed', 'stale'):
            self.assertNotIn(name, fail_on_categories(['merge']), 'in neither gate, only in any')


if __name__ == '__main__':
    unittest.main()
