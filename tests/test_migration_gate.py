"""Cutover keeps explicit category requests strict and requires complete migration measurements."""
import _paths  # noqa: F401
from copy import deepcopy
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from inspan.core.migration import DEFAULT_GATE, metrics, threshold_rows
from inspan.core.project import CUTOVER_GATE
from inspan.report.open_items import (_label, _migration, _stamp, fail_on_categories, gate, named_aliases,
                                      named_categories, item_key, digest)
from test_draft_age import History, node
from test_open_items_questions import report_of


class MigrationGateTests(unittest.TestCase):
    def test_cutover_alias_is_the_fixed_category_set(self):
        self.assertEqual(CUTOVER_GATE, 'questions,estimates,conflicts,important,decisions,scan,migration,drafts')
        self.assertEqual(fail_on_categories(['cutover']), ['important', 'questions', 'estimates', 'scan', 'conflicts',
                                                          'drafts', 'decisions', 'migration'])
        self.assertEqual(named_aliases(['cutover,estimates']), {'cutover'})
        self.assertEqual(named_categories(['cutover,estimates']), {'estimates'})

    def test_cutover_estimate_limits_do_not_override_direct_request(self):
        report = report_of({'estimates': {'status': 'checked', 'items': [{'owner': 'human'}]},
                            'migration': {'status': 'checked', 'items': [], 'estimatesWithinLimits': True}})
        self.assertEqual(gate(report, ['estimates', 'migration'], aliases=('cutover',))['status'], 'passed')
        self.assertEqual(gate(report, ['estimates'], aliases=('cutover',), named=('estimates',))['status'], 'failed')
        report['categories']['migration']['partial'] = ['fileCoverage']
        self.assertEqual(gate(report, ['migration'], aliases=('cutover',))['status'], 'draft')

    def test_migration_without_file_measurement_is_partial_and_audit_is_explicit(self):
        with tempfile.TemporaryDirectory() as folder:
            value = node(lifecycle='review')
            query = SimpleNamespace(nodes={value['id']: value}, artifacts={}, edges={}, views={})
            settings = {'legacyRoots': ['legacy/'], 'gate': deepcopy(DEFAULT_GATE)}
            categories = {'lag': {'status': 'off', 'items': []}, 'questions': {'items': []}, 'estimates': {'items': []}}
            with patch('inspan.report.design_quality.quality_documents', return_value={'status': 'reported', 'findings': []}):
                category = _migration(Path(folder), query, {}, History(), categories, None, None, False, settings=settings)
            self.assertEqual(category['partial'], ['fileCoverage'])
            self.assertEqual(category['metrics']['fileCoverage']['status'], 'skipped')
            self.assertIn('audit_not_started', {row['kind'] for row in category['items']})
            self.assertEqual(category['legacyLag'], 'off')

    def test_disabled_migration_is_off(self):
        self.assertEqual(_migration(None, None, None, None, {}, None, None, False), {'status': 'off', 'items': []})

    def test_cutover_refuses_owner_baseline_and_no_ledger_before_reading_evidence(self):
        from inspan.cli.main import main
        from inspan.core.project import init_project
        with tempfile.TemporaryDirectory() as folder:
            init_project(Path(folder))
            for options, expected in ((['--owner', 'ai'], 'INVALID_INPUT'),
                                      (['--baseline', 'does-not-exist.json'], 'INVALID_INPUT'),
                                      (['--no-ledger'], 'LEDGER_REQUIRED')):
                with self.subTest(options=options):
                    out, error = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(error):
                        status = main(['open-items', '--project', folder, '--fail-on', 'cutover', *options])
                    self.assertEqual(status, 2)
                    self.assertEqual(json.loads(error.getvalue())['error']['code'], expected)

    def test_all_metric_limits_are_inclusive_and_each_excess_has_a_row(self):
        from test_migration import History as MigrationHistory
        from test_skeleton import skeleton_nodes
        nodes = skeleton_nodes()
        nodes['n_fill'] = node('n_fill', layer='L4', lifecycle='review', content={'x-slot': 'sl_order'})
        nodes['n_estimate'] = node('n_estimate', content={'x-inferred': [{
            'id': 'qi_limit', 'status': 'open', 'blocking': False, 'guess': 'One responsibility',
            'question': 'Is this the intended responsibility?'}]})
        query = SimpleNamespace(nodes=nodes, artifacts={})
        history = MigrationHistory([{'changeSetId': 'chg_origin', 'record': {'id': 'chg_origin', 'operations': [
            {'entity': 'node', 'action': 'create', 'targetId': nid, 'sourceRefs': ['scan:sf_example']}
            for nid in ('n_fill', 'n_estimate')]}}])
        settings = {'gate': deepcopy(DEFAULT_GATE)}
        settings['gate'].update(maxEstimateRatio=.25, maxEstimateRatioL0L2=1 / 3,
                                maxOutsideSkeletonRatio=.5, minFileCoverage=.5, minSlotFill=.5,
                                maxNonBlockingQuestions=1)
        settings['gate']['maxQualityWarnings'] = {'node.duplicate_title': 2, 'node.term_avoided': 1,
                                                  'skeleton.slot_overfilled': 1}
        findings = [{'ruleId': rule} for rule, count in settings['gate']['maxQualityWarnings'].items()
                    for _ in range(count)]
        def measured(value):
            return metrics(query, history, value, report_categories={}, quality_findings=findings,
                           coverage=['src/main.py', 'unowned/main.py'])
        self.assertEqual(threshold_rows(measured(settings), settings), [])
        for metric, field, limit in (('estimateRatio', 'maxEstimateRatio', .24),
                                     ('estimateRatioL0L2', 'maxEstimateRatioL0L2', .32),
                                     ('outsideSkeletonRatio', 'maxOutsideSkeletonRatio', .49),
                                     ('fileCoverage', 'minFileCoverage', .51),
                                     ('slotFill', 'minSlotFill', .51),
                                     ('nonBlockingQuestions', 'maxNonBlockingQuestions', 0)):
            with self.subTest(metric=metric):
                changed = deepcopy(settings)
                changed['gate'][field] = limit
                self.assertEqual([row['metric'] for row in threshold_rows(measured(changed), changed)], [metric])
        for rule in settings['gate']['maxQualityWarnings']:
            with self.subTest(rule=rule):
                changed = deepcopy(settings)
                changed['gate']['maxQualityWarnings'][rule] -= 1
                self.assertEqual([row['metric'] for row in threshold_rows(measured(changed), changed)], ['quality:' + rule])

    def test_quality_or_missing_file_evidence_cannot_pass_cutover(self):
        with tempfile.TemporaryDirectory() as folder:
            value = node(lifecycle='review')
            query = SimpleNamespace(nodes={value['id']: value}, artifacts={})
            settings = {'legacyRoots': ['legacy/'], 'gate': deepcopy(DEFAULT_GATE)}
            categories = {'lag': {'status': 'off', 'items': []}, 'questions': {'items': []}}
            with patch('inspan.report.design_quality.quality_documents', return_value={'status': 'not_checked'}):
                category = _migration(Path(folder), query, {}, History(), categories, None, None, True, settings=settings)
            self.assertEqual(category['status'], 'not_checked')
            self.assertEqual(category['reason'], 'QUALITY_NOT_CHECKED')
            with patch('inspan.report.design_quality.quality_documents', return_value={'status': 'reported', 'findings': []}):
                category = _migration(Path(folder), query, {}, History(), categories, None, None, True, settings=settings)
            self.assertTrue(any(row['kind'] == 'metric_not_checked' and row['metric'] == 'fileCoverage'
                                for row in category['items']))

    def test_migration_routes_stay_human_and_metric_changes_affect_digest(self):
        query = SimpleNamespace(config={'approval': {'defaultMode': 'autonomous'}})
        first = {'kind': 'threshold', 'metric': 'estimateRatio', 'value': .2, 'limit': .1}
        _stamp('migration', first, query, 'ai', None)
        self.assertEqual((first['owner'], first['route']), ('human', 'human_only'))
        self.assertNotIn('aiDecision', first)
        second = {**first, 'metric': 'slotFill'}
        self.assertNotEqual(item_key('migration', first), item_key('migration', second))
        before = {'migration': {'status': 'checked', 'items': [first]}}
        after = deepcopy(before)
        after['migration']['items'][0]['value'] = .3
        self.assertNotEqual(digest(before), digest(after))

    def test_increasing_audit_size_invalidates_a_smaller_completed_sample(self):
        from inspan.core import migration_audit as audit
        nodes = {value['id']: value for value in (node('n_first'), node('n_second'))}
        query = SimpleNamespace(nodes=nodes)
        start = {'id': 'aud_test', 'kind': 'audit_start', 'startedAt': '2026-12-01T00:00:00Z',
                 'headChangeSetId': None, 'population': 2, 'sample': [
                     {'nodeId': 'n_first', 'stratum': 'L2/inferred', 'designHash': audit.design_hash(nodes['n_first'])}]}
        verdict = {'id': 'av_test', 'kind': 'audit_verdict', 'auditId': start['id'], 'nodeId': 'n_first',
                   'verdict': 'pass', 'recordedAt': '2026-12-01T00:00:01Z'}
        settings = {'gate': deepcopy(DEFAULT_GATE)}
        with patch.object(audit, 'records', return_value=[start, verdict]), \
             patch('inspan.core.migration.scan_origin_ids', return_value=nodes):
            settings['gate']['auditSize'] = 1
            self.assertFalse(audit.state(None, query, History(), settings)['outdated'])
            settings['gate']['auditSize'] = 2
            self.assertTrue(audit.state(None, query, History(), settings)['outdated'])
            settings['gate']['auditSize'] = 0
            self.assertFalse(audit.state(None, query, History(), settings)['outdated'])
            start['sample'].append({'nodeId': 'n_second', 'stratum': 'L2/inferred',
                                    'designHash': audit.design_hash(nodes['n_second'])})
            settings['gate']['auditSize'] = 30
            self.assertFalse(audit.state(None, query, History(), settings)['outdated'])

    def test_audit_population_growth_allows_exactly_ten_percent(self):
        from inspan.core import migration_audit as audit
        value = node()
        query = SimpleNamespace(nodes={value['id']: value})
        start = {'id': 'aud_test', 'kind': 'audit_start', 'startedAt': '2026-12-01T00:00:00Z',
                 'headChangeSetId': None, 'population': 10, 'sample': [{'nodeId': value['id'],
                     'stratum': 'L2/inferred', 'designHash': audit.design_hash(value)}]}
        settings = {'gate': {**DEFAULT_GATE, 'auditSize': 1}}
        with patch.object(audit, 'records', return_value=[start]):
            for count, outdated in ((10, False), (11, False), (12, True)):
                with self.subTest(count=count), patch('inspan.core.migration.scan_origin_ids',
                                                       return_value={f'n_{i}': {} for i in range(count)}):
                    self.assertEqual(audit.state(None, query, History(), settings)['outdated'], outdated)

    def test_missing_rename_text_does_not_require_a_historical_anchor(self):
        row = {'nodeId': 'n_example', 'key': 'EX-001', 'terms': [
            {'term': 'oldName', 'now': 'newName', 'state': 'now_missing'}]}
        self.assertEqual(_label('lag', row), 'EX-001 n_example: replacement newName is missing from live code')
        row['terms'].insert(0, {'term': 'oldOtherName', 'state': 'vanished', 'lastSeenAnchor': 'a' * 40})
        text = _label('lag', row)
        self.assertIn('oldOtherName', text)
        self.assertIn('a' * 12, text)
        self.assertIn('newName', text)
