"""Code migration counts only journaled settings and preserves slot-level legacy progress."""
import _paths  # noqa: F401
import argparse
from copy import deepcopy
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from inspan.core import migration
from inspan.core.model_store import encode_json, read_snapshot
from inspan.core.query import ModelQuery
from inspan.code.design_lag import CODE_RELATIONS
from inspan.cli import apply as cli_apply, loop_mode
from inspan.cli.common import CLIError
from test_deferred_review import LoopJourney
from test_skeleton import skeleton_nodes


class History:
    def __init__(self, changes=()):
        self.changes = list(changes)
    def committed_changes(self):
        return self.changes


def query():
    nodes = skeleton_nodes()
    for name in ('old', 'new', 'both', 'empty'):
        nodes['n_' + name] = {'id': 'n_' + name, 'layer': 'L4', 'type': 'service', 'title': name,
                             'lifecycle': 'draft', 'content': {'x-slot': 'sl_order'}}
    return SimpleNamespace(nodes=nodes, artifacts={
        'a_old': {'path': 'legacy/app.py', 'bindings': [{'nodeId': 'n_old', 'relation': 'implements', 'status': 'suggested'}, {'nodeId': 'n_both', 'relation': 'follows', 'status': 'confirmed'}]},
        'a_new': {'path': 'src/app.py', 'bindings': [{'nodeId': 'n_new', 'relation': 'implements'}, {'nodeId': 'n_both', 'relation': 'implements'}]},
    })


class MigrationPureTests(unittest.TestCase):
    def test_normalize_roots_and_progress_relations(self):
        self.assertEqual(migration.normalize_root('./old\\app'), 'old/app/')
        for value in ('/absolute', '../old', 'a//b', 'a//', '.inspan', '', 'C:\\app'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                migration.normalize_root(value)
        self.assertEqual(migration.PROGRESS_RELATIONS, CODE_RELATIONS)

    def test_node_and_slot_progress_use_all_binding_locations(self):
        q = query()
        progress = migration.node_progress(q, ['legacy/'])
        self.assertEqual({key: progress['n_' + key] for key in ('old', 'new', 'both', 'empty')},
                         {'old': 'legacy', 'new': 'migrated', 'both': 'in_progress', 'empty': 'unbound'})
        self.assertEqual(migration.slot_progress(q, ['legacy/'])['sl_order']['progress'], 'in_progress')

    def test_legacy_only_and_missing_renames_wait_until_migrated(self):
        q = query()
        terms = [{'term': 'oldName', 'state': 'vanished', 'lastSeenPaths': ['legacy/app.py']},
                 {'term': 'bothName', 'state': 'vanished', 'lastSeenPaths': ['legacy/app.py', 'src/app.py']},
                 {'term': 'renamed', 'now': 'newName', 'state': 'now_missing'}]
        ordinary, legacy = migration.split_lag([{'nodeId': 'n_old', 'terms': terms}], q, {'legacyRoots': ['legacy/']})
        self.assertEqual([item['term'] for item in ordinary[0]['terms']], ['bothName'])
        self.assertEqual(legacy['sl_order'][0][1]['term'], 'oldName')
        ordinary, legacy = migration.split_lag([{'nodeId': 'n_new', 'terms': terms}], q, {'legacyRoots': ['legacy/']})
        self.assertEqual(len(ordinary[0]['terms']), 3)
        self.assertEqual(legacy, {})

    def test_thresholds_are_inclusive_and_missing_coverage_fails(self):
        q, gate = query(), deepcopy(migration.DEFAULT_GATE)
        measured = migration.metrics(q, History(), {'gate': gate}, report_categories={}, quality_findings=[], coverage=None)
        self.assertEqual(measured['fileCoverage'], {'status': 'skipped'})
        self.assertFalse(any(row['metric'] == 'estimateRatio' for row in migration.threshold_rows(measured, {'gate': gate})))
        measured['fileCoverage'] = {'status': 'not_checked', 'reason': 'no scan index'}
        self.assertTrue(any(row['kind'] == 'metric_not_checked' for row in migration.threshold_rows(measured, {'gate': gate})))
        for name, maximum in [('estimateRatio', 'maxEstimateRatio'), ('estimateRatioL0L2', 'maxEstimateRatioL0L2')]:
            self.assertEqual(measured[name]['status'], 'within')

    def test_scan_population_requires_committed_operation_references_and_skips_reverted(self):
        q = query()
        def change(key, refs):
            return {'changeSetId': key, 'record': {'id': key, 'status': 'applied', 'operations': [
                {'id': 'op_' + key, 'entity': 'node', 'action': 'create', 'targetId': 'n_old', 'sourceRefs': refs}]}}
        self.assertEqual(set(migration.scan_origin_ids(q, History([change('chg_one', ['scan:f_one file'])]))), {'n_old'})
        self.assertEqual(migration.scan_origin_ids(q, History([change('chg_one', ['sec_one'])])), {})
        reverted = {'changeSetId': 'chg_undo', 'record': {'id': 'chg_undo', 'status': 'applied', 'reverts': 'chg_one', 'operations': []}}
        self.assertEqual(migration.scan_origin_ids(q, History([reverted, change('chg_one', ['skeleton:outside'])])), {})


class MigrationJourney(LoopJourney):
    def turn(self, state, roots=None):
        args = argparse.Namespace(setting='migration', loop_mode=state, legacy_roots=roots, max_open=None, destructive=None)
        with patch.object(cli_apply, 'interactive', return_value=True), patch.object(cli_apply, 'ask_approver', return_value='test-only-person'), patch.object(cli_apply, 'confirm_interactively'), patch('sys.stderr', io.StringIO()):
            return loop_mode.run_loop_mode(args, self.store)

    def test_terminal_enable_disable_and_hand_edit_is_not_effective(self):
        (self.directory / 'legacy').mkdir()
        result = self.turn('on', ['legacy'])
        self.assertEqual(result['status'], 'applied')
        from inspan.core.apply_engine import ApplyError, approval_for
        prepared = json.loads(Path(result['files']['prepared']).read_text())
        with self.assertRaises(ApplyError) as error:
            approval_for(prepared, {'status': 'approved', 'requestHash': prepared['requestHash'],
                                   'approvedBy': 'ai:scanner', 'approvedAt': '2026-11-12T12:00:00Z',
                                   'approvedVia': 'interactive_tty'})
        self.assertEqual(error.exception.code, 'APPROVAL_REQUIRED')
        config = ModelQuery(self.store).config
        self.assertEqual(config['migration']['gate'], migration.DEFAULT_GATE)
        self.assertTrue(loop_mode.migration_status(self.store)['effective'])
        config['migration']['legacyRoots'] = ['another/']
        (self.store / 'config.json').write_bytes(encode_json(config))
        self.assertIsNone(migration.effective(self.store, read_snapshot(self.store)))
        # Restore exact journaled bytes before exercising the normal off flow.
        config['migration']['legacyRoots'] = ['legacy/']
        (self.store / 'config.json').write_bytes(encode_json(config))
        self.assertEqual(self.turn('off')['status'], 'applied')
        self.assertNotIn('migration', ModelQuery(self.store).config)

    def test_nonterminal_refuses_on_and_off_and_excluded_roots_warn(self):
        for state in ('on', 'off'):
            args = argparse.Namespace(setting='migration', loop_mode=state, legacy_roots=None, max_open=None, destructive=None)
            with patch.object(cli_apply, 'interactive', return_value=False), self.assertRaises(CLIError) as error:
                loop_mode.run_loop_mode(args, self.store)
            self.assertEqual(error.exception.code, 'NON_INTERACTIVE_APPROVAL')
        (self.directory / 'migrations').mkdir()
        errors, warnings = loop_mode.root_problems(self.directory, ['migrations/'])
        self.assertEqual(errors, [])
        self.assertEqual(warnings[0]['code'], 'MIGRATION_ROOT_EXCLUDED')
