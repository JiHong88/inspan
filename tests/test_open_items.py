"""open-items: what a project still owes after its changes, each item decided by the Core rule that owns it.

Impact items are `get_impact_reviews` states, file items observation states, implementation items
`implementation_check` reports and Edge items suggested Edges; these tests hold the list to those functions,
the CI gate to its exit codes, and the command to reading only.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from project_support import MINIMAL
from test_apply_engine import engine
from test_artifact_model import binding
from test_artifact_observation import ObservationCase
from test_cli import CLI
from test_drift import DriftCase
from test_gui_api import GuiCase
from test_impact_review import ReviewProjectCase, assessment
from test_node_deletion import DeletionCase
from inspan.report import design_overview
from inspan.gui import api as gui_api
from inspan.gui import overview as gui_overview
from inspan.report import open_items as open_items_module
from inspan.core.artifact_observation import observation_records, record_artifact_observation
from inspan.core.query import ModelQuery
from inspan.code.git_read import GitError
from inspan.core.history import HistoryError, HistoryQuery
from inspan.core.impact_review import get_impact_reviews, prepare_impact_review, record_impact_review
from inspan.code.implementation_check import implementation_check
from inspan.core.model_store import project_access, read_snapshot
from inspan.report.open_items import CATEGORIES, fail_on_categories, gate, item_key, open_items, open_items_text
from inspan.core.rollback import prepare_rollback


def keyed(category, item):
    """`item` as the report lists it: with its `itemKey` (open_items.item_key of the category and its fields)."""
    return {**item, 'itemKey': item_key(category, item), 'route': open_items_module.ROUTE_OF[category]}


def pairs(report, name):
    return [(item['changeSetId'], item['nodeId']) for item in report['categories'][name]['items']]


def set_approval(project, **approval):
    """Write the project's approval policy straight into config.json (after the changes a test applies)."""
    path = Path(project) / 'config.json'
    config = json.loads(path.read_text(encoding='utf-8'))
    config['approval'] = approval
    path.write_text(json.dumps(config), encoding='utf-8')


def run_cli(project, *args):
    return subprocess.run([*CLI, 'open-items', *map(str, args), '--project', str(project)],
                          capture_output=True, text=True, encoding='utf-8', timeout=120)


def run_next(command, cwd):
    """Run a printed `next` command as a user would, in folder `cwd`."""
    words = shlex.split(command)
    assert words[0] == 'inspan', command
    return subprocess.run([*CLI, *words[1:]], cwd=cwd, capture_output=True, text=True, encoding='utf-8', timeout=120)


def tree_state(folder):
    """Every path under `folder` (app files, .inspan, .git) with its bytes and modification time."""
    state = {}
    for path in sorted(Path(folder).rglob('*')):
        if 'cache' in path.relative_to(folder).parts:
            continue  # derived caches may be populated by report readers
        info = path.lstat()
        state[path.relative_to(folder).as_posix()] = (path.read_bytes() if path.is_file() else None, info.st_mtime_ns)
    return state


class ImpactItemTests(ReviewProjectCase):
    """Candidates of completed ChangeSets as get_impact_reviews reports them (the source edits n_foundation)."""

    def test_unreviewed_candidates_are_the_review_states_of_every_completed_change(self):
        report = open_items(self.project)
        expected = {'unreviewed': [], 'stale': []}
        for entry in HistoryQuery(self.project).committed_changes():
            for item in get_impact_reviews(self.project, entry['changeSetId'])['items']:
                if item['state'] in expected:
                    expected[item['state']].append((entry['changeSetId'], item['nodeId']))
        self.assertEqual(pairs(report, 'unreviewed'), expected['unreviewed'])
        self.assertEqual(pairs(report, 'stale'), [])
        self.assertIn((self.source_id, 'n_consumer'), pairs(report, 'unreviewed'))
        row = next(i for i in report['categories']['unreviewed']['items'] if i['nodeId'] == 'n_consumer')
        node = ModelQuery(self.project).get_node('n_consumer')
        self.assertEqual(row, keyed('unreviewed', {
            'changeSetId': self.source_id, 'occurredAt': '2026-10-21T12:00:00Z', 'nodeId': 'n_consumer',
            'key': node['key'], 'nodeExists': True, 'state': 'unreviewed', 'staleReasons': [],
            'implementationFreshness': 'untracked', 'implementationStaleReasons': [], 'disposition': None,
            'latestRecordId': None,
            'next': f'inspan impact-review prepare {self.source_id} n_consumer --out review-{self.source_id}-n_consumer.json',
            'record': f'inspan impact-review record --change-set {self.source_id} --node n_consumer --disposition '
                      "'<disposition>' --reason '<why>' --actor '<your name>' --actor-kind '<human|agent>' "
                      "--evidence '<what you checked>' '<what it showed>'",
            # Whether it needs a change is a judgement: under the default balanced mode the AI judges it and asks
            # the person when it is unclear.
            'owner': 'ai', 'approvalMode': 'balanced', 'askWhenUnclear': True}))
        self.assertEqual(report['counts']['unreviewed'], len(expected['unreviewed']))
        self.assertEqual(report['scope']['impactCandidates'], len(expected['unreviewed']))
        self.assertEqual(report['status'], 'open')

    def test_who_judges_a_candidate_follows_the_approval_mode_of_its_layer(self):
        layer = ModelQuery(self.project).get_node('n_consumer')['layer']
        cases = (({'defaultMode': 'strict'}, ('human', 'strict', False), ' (for you to decide)'),
                 ({'defaultMode': 'autonomous'}, ('ai', 'autonomous', False), ' (the AI decides)'),
                 ({'defaultMode': 'strict', 'layerModes': {layer: 'balanced'}}, ('ai', 'balanced', True),
                  ' (the AI decides; it asks you when unclear)'))
        for approval, expected, said in cases:
            with self.subTest(approval=approval):
                set_approval(self.project, **approval)
                report = open_items(self.project)
                row = next(i for i in report['categories']['unreviewed']['items'] if i['nodeId'] == 'n_consumer')
                self.assertEqual((row['owner'], row['approvalMode'], row['askWhenUnclear']), expected)
                self.assertEqual(sum(report['owners'].values()), report['counts']['total'])
                line = next(text for text in open_items_text(report).splitlines()
                            if text.startswith(f'  - {self.source_id} ') and 'n_consumer' in text)
                self.assertTrue(line.endswith(said), line)

    def test_the_one_line_record_is_refused_until_every_placeholder_is_replaced(self):
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        row = next(i for i in open_items(self.project, project_arg=str(self.project))['categories']['unreviewed']['items']
                   if i['nodeId'] == 'n_consumer')
        filled = {'<disposition>': 'no_change', '<why>': 'the consumer already reads the new rule',
                  '<your name>': 'Reviewer', '<human|agent>': 'human', '<what you checked>': 'n_consumer content',
                  '<what it showed>': 'no change needed'}

        def line(*keep):
            text = row['record']
            for placeholder, value in filled.items():
                if placeholder not in keep:
                    text = text.replace(shlex.quote(placeholder), shlex.quote(value))
            return text

        for keep in (tuple(filled), ('<why>',), ('<your name>', '<what it showed>')):  # unedited, then forgotten parts
            with self.subTest(keep=keep):
                refused = run_next(line(*keep), work)
                self.assertEqual(refused.returncode, 64 if '<human|agent>' in keep else 2, refused.stderr)
                self.assertNotIn((self.source_id, 'n_consumer'), [(r['changeSetId'], r['nodeId']) for r in
                                  get_impact_reviews(self.project, self.source_id)['items'] if r['state'] != 'unreviewed'])
        self.assertIn('replace the placeholder <why>', json.loads(run_next(line('<why>'), work).stderr)['error']['message'])
        recorded = run_next(line(), work)
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.assertNotIn((self.source_id, 'n_consumer'), pairs(open_items(self.project), 'unreviewed'))
        self.assertEqual(list(work.iterdir()), [], 'no file to prepare or edit')

    def test_a_recorded_review_clears_the_item_and_a_later_design_change_makes_it_stale(self):
        record = record_impact_review(self.project, self.request())['record']
        report = open_items(self.project)
        self.assertNotIn((self.source_id, 'n_consumer'), pairs(report, 'unreviewed') + pairs(report, 'stale'))
        self.record(self.node_edit('n_consumer', 'Reconciled consumer'), at='2026-10-21T13:00:00Z')
        report = open_items(self.project)
        row = next(i for i in report['categories']['stale']['items'] if i['changeSetId'] == self.source_id)
        self.assertEqual((row['nodeId'], row['state'], row['latestRecordId'], row['disposition']),
                         ('n_consumer', 'stale', record['id'], 'no_change'))
        self.assertIn('design_context_changed', row['staleReasons'])
        self.assertTrue(row['next'].startswith(f'inspan impact-review prepare {self.source_id} n_consumer --out '))
        status = get_impact_reviews(self.project, self.source_id)['items'][0]
        self.assertEqual(status['state'], 'stale', 'the same state impact-review show reports')
        newest = HistoryQuery(self.project).committed_changes()[0]['changeSetId']
        self.assertNotEqual(newest, self.source_id)
        listed = [i['changeSetId'] for name in ('unreviewed', 'stale') for i in report['categories'][name]['items']]
        self.assertEqual(listed, sorted(listed, key=[newest, self.source_id].index), 'newest ChangeSet first')

    def test_each_round_of_review_commands_runs_in_the_folder_of_the_round_before(self):
        """The unreviewed item's prepare writes review-<chg>-<node>.json; once that review is stale, its item names a new
        file after the review it replaces, so the printed command works where the first one ran."""
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)

        def item(name):
            report = open_items(self.project, project_arg=str(self.project))
            return next(i for i in report['categories'][name]['items'] if (i['changeSetId'], i['nodeId']) == (self.source_id, 'n_consumer'))

        def review(row):
            prepared = run_next(row['next'], work)
            self.assertEqual(prepared.returncode, 0, prepared.stderr)
            out = work / shlex.split(row['next'])[shlex.split(row['next']).index('--out') + 1]
            request = json.loads(out.read_text(encoding='utf-8'))
            request['assessment'] = assessment()
            out.write_text(json.dumps(request), encoding='utf-8')
            recorded = subprocess.run([*CLI, 'impact-review', 'record', out.name, '--project', str(self.project)], cwd=work,
                                      capture_output=True, text=True, encoding='utf-8', timeout=120)
            self.assertEqual(recorded.returncode, 0, recorded.stderr)
            return json.loads(recorded.stdout)['record']['id']

        first = item('unreviewed')
        self.assertIn(f' --out review-{self.source_id}-n_consumer.json ', first['next'])
        record = review(first)
        self.record(self.node_edit('n_consumer', 'Reconciled consumer'), at='2026-10-21T13:00:00Z')
        stale = item('stale')
        self.assertIn(f' --out review-{self.source_id}-n_consumer-after-{record}.json ', stale['next'])
        second = review(stale)
        self.assertNotIn((self.source_id, 'n_consumer'), pairs(open_items(self.project), 'stale'))
        self.record(self.node_edit('n_consumer', 'Reconciled consumer again'), at='2026-10-21T14:00:00Z')
        self.assertIn(f'-after-{second}.json ', item('stale')['next'])
        self.assertEqual(sorted(p.name for p in work.iterdir()),
                         sorted([f'review-{self.source_id}-n_consumer.json', f'review-{self.source_id}-n_consumer-after-{record}.json']))

    def test_since_needs_a_committed_change_set(self):
        planned = self.project / 'changes/chg_0042.json'  # the example's ChangeSet awaiting approval, never applied
        planned.parent.mkdir(exist_ok=True)
        shutil.copyfile(MINIMAL / 'changes/chg_0042.json', planned)
        self.assertEqual(HistoryQuery(self.project).trace('chg_0042')['executionStatus'], 'not_recorded')
        with self.assertRaises(HistoryError) as caught:
            open_items(self.project, since='chg_0042')
        self.assertEqual(caught.exception.code, 'HISTORY_UNAVAILABLE')
        refused = run_cli(self.project, '--since', 'chg_0042')
        self.assertEqual((refused.returncode, json.loads(refused.stderr)['error']['code']), (2, 'HISTORY_UNAVAILABLE'))
        self.assertEqual(open_items(self.project, since=self.source_id)['categories']['implementation']['status'], 'not_checked',
                         'a committed ChangeSet is accepted (here without Git the category itself is not checked)')

    def test_rolled_back_changes_owe_nothing_until_the_rollback_is_itself_rolled_back(self):
        undo = self.apply(prepare_rollback(self.project, self.source_id, 'Undo the new obligation'))
        report = open_items(self.project)
        self.assertNotIn(self.source_id, {i['changeSetId'] for i in report['categories']['unreviewed']['items']})
        self.assertEqual(report['scope']['revertedChangeSets'], 1)
        self.apply(prepare_rollback(self.project, undo['changeSetId'], 'Restore the obligation'))
        report = open_items(self.project)
        self.assertIn((self.source_id, 'n_consumer'), pairs(report, 'unreviewed'))
        self.assertEqual(report['scope']['revertedChangeSets'], 1, 'now the first rollback is the reverted one')
        self.assertNotIn(undo['changeSetId'], {i['changeSetId'] for i in report['categories']['unreviewed']['items']})

    def test_an_unreadable_review_history_is_one_stale_item_and_the_rest_is_still_listed(self):
        folder = self.project / f'reviews/{self.source_id}/n_consumer'
        folder.mkdir(parents=True)
        (folder / 'rev_broken.json').write_bytes(b'{}')
        with self.assertRaises(Exception) as caught:
            get_impact_reviews(self.project, self.source_id)
        report = open_items(self.project)
        row, = [i for i in report['categories']['stale']['items'] if i['changeSetId'] == self.source_id]
        self.assertEqual((row['nodeId'], row['state'], row['error']['code']), (None, 'unreadable', caught.exception.code))
        self.assertEqual(row['next'], f'inspan impact-review show {self.source_id}')
        self.assertNotIn(self.source_id, {i['changeSetId'] for i in report['categories']['unreviewed']['items']})
        self.assertIn('[unreadable: INVALID_REVIEW]', open_items_text(report))
        self.assertEqual(row['owner'], 'ai', 'finding why a history cannot be read is no judgement of the design')

    def test_reading_writes_nothing_and_every_command_names_the_project(self):
        before = {path: raw for path, raw in self.all_bytes().items() if not path.startswith('cache/')}
        report = open_items(self.project, project_arg='my app')
        self.assertEqual({path: raw for path, raw in self.all_bytes().items() if not path.startswith('cache/')}, before)
        commands = [item['next'] for name in CATEGORIES for item in report['categories'][name]['items']]
        self.assertTrue(commands)
        for command in commands:
            self.assertTrue(command.endswith(" --project 'my app'"), command)

    def test_without_git_the_implementation_category_is_not_checked(self):
        report = open_items(self.project)
        implementation = report['categories']['implementation']
        self.assertEqual((implementation['status'], implementation['reason'], implementation['items']),
                         ('not_checked', 'NOT_GIT_WORKTREE', []))
        self.assertIsNone(report['counts']['implementation'])
        self.assertEqual(report['counts']['total'], sum(report['counts'][name] or 0 for name in CATEGORIES))
        self.assertIn('not checked (NOT_GIT_WORKTREE', open_items_text(report))
        # Not a managed project (no Config implementation.managed): coverage is off, which is a count of 0, not None.
        self.assertEqual((report['categories']['coverage'], report['counts']['coverage']), ({'status': 'off', 'items': []}, 0))
        explicit = open_items(self.project, changed_files=[])
        self.assertEqual(explicit['categories']['implementation']['status'], 'checked')
        self.assertEqual(explicit['categories']['implementation']['scope']['source'], 'explicit')


class TrackedReviewItemTests(ObservationCase):
    """A review recorded with --track-artifacts whose design still holds but whose registered files moved."""

    def setUp(self):
        super().setUp()
        prepared = self.prepare()
        self.apply(prepared)
        self.source = prepared['changeSet']['id']
        observation = self.observe()
        request = prepare_impact_review(self.project, self.source, 'n_prd_003', track_artifacts=True)
        request['assessment'] = assessment()
        request['artifactEvidence'] = [{'artifactId': self.aid, 'observationId': observation['id']}]
        self.review = record_impact_review(self.project, request)['record']

    def test_a_current_review_whose_tracked_files_changed_is_stale_and_its_next_tracks_them_again(self):
        listed = open_items(self.project)
        self.assertNotIn((self.source, 'n_prd_003'), pairs(listed, 'unreviewed') + pairs(listed, 'stale'))
        self.file.write_bytes(b'changed code')
        report = open_items(self.project)
        row = next(i for i in report['categories']['stale']['items'] if (i['changeSetId'], i['nodeId']) == (self.source, 'n_prd_003'))
        status = next(i for i in get_impact_reviews(self.project, self.source)['items'] if i['nodeId'] == 'n_prd_003')
        self.assertEqual((status['state'], status['implementationFreshness']), ('current', 'stale'))
        self.assertEqual((row['state'], row['implementationFreshness'], row['implementationStaleReasons'], row['latestRecordId']),
                         ('current', 'stale', status['implementationStaleReasons'], self.review['id']))
        self.assertIn(f'{self.aid}:changed', row['implementationStaleReasons'])
        self.assertEqual(row['next'], f'inspan impact-review prepare {self.source} n_prd_003 --track-artifacts '
                                      f'--out review-{self.source}-n_prd_003-after-{self.review["id"]}.json')
        self.assertIn(f'n_prd_003 [current: {self.aid}:changed]', open_items_text(report))
        self.assertEqual(row['owner'], 'ai', 'the review holds for the design: its files are observed and it is recorded again')


class ErasedEvidenceItemTests(DeletionCase):
    def test_a_review_removed_by_permanent_erasure_is_counted_not_listed(self):
        self.commit([self.operation('link_nodes', **{'from': self.other, 'to': self.node, 'type': 'depends_on'})])
        source = self.commit([self.operation('update_node', nodeId=self.node, expectedRevision=1,
                                             changes=[{'op': 'add', 'path': '/content/rule', 'value': 'A rule'}])])['id']
        request = prepare_impact_review(self.project, source, self.other)
        request['assessment'] = assessment()
        record_impact_review(self.project, request)
        self.assertEqual(open_items(self.project)['scope']['erasedEvidence'], 0)
        edge = ModelQuery(self.project).get_edges(self.node)[0]
        self.commit([self.operation('unlink_nodes', edgeId=edge['id'], expectedRevision=edge['revision'])])
        self.purge()
        self.assertEqual(get_impact_reviews(self.project, source)['items'][0]['state'], 'erased_evidence')
        report = open_items(self.project)
        self.assertEqual(report['scope']['erasedEvidence'], 1)
        listed = [(i['changeSetId'], i['nodeId']) for name in ('unreviewed', 'stale') for i in report['categories'][name]['items']]
        self.assertNotIn((source, self.other), listed)
        self.assertGreaterEqual(report['scope']['impactCandidates'], 1)


class GateTests(ReviewProjectCase):
    def test_fail_on_names_categories_and_any_means_every_one(self):
        self.assertEqual(fail_on_categories(['edges,stale', 'code']), ['stale', 'code', 'edges'])
        self.assertEqual(fail_on_categories(['coverage,implementation']), ['implementation', 'coverage'])
        self.assertEqual(CATEGORIES, ('important', 'questions', 'estimates', 'unreviewed', 'stale', 'code', 'lag', 'docs',
                                      'implementation',
                                      'coverage',
                                      'tests', 'rules', 'unguarded', 'scan', 'conflicts', 'drafts', 'edges', 'deferred', 'pending', 'edits',
                                      'decisions', 'migration'))
        self.assertEqual(fail_on_categories(['any']), list(CATEGORIES))
        self.assertEqual(fail_on_categories(['unreviewed', 'any']), list(CATEGORIES))
        for values in (['bogus'], ['stale,'], [''], ['stale,nope']):
            with self.subTest(values=values), self.assertRaises(ValueError):
                fail_on_categories(values)

    def test_a_confirmed_cycle_is_a_warning_for_reads_as_for_validate(self):
        edges = Path(self.project) / 'model/edges'
        edge = json.loads(next(edges.glob('*.json')).read_text(encoding='utf-8'))
        edge.update(id='e_cycle_back', **{'from': edge['to'], 'to': edge['from']}, status='confirmed', type='depends_on')
        edge.pop('watchPaths', None)
        (edges / 'e_cycle_back.json').write_text(json.dumps(edge), encoding='utf-8')
        self.assertIn('categories', open_items(self.project))  # read commands keep working; apply still refuses it
        result = run_cli(self.project)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_selected_category_fails_when_it_has_items_and_one_not_checked_leaves_a_draft(self):
        report = open_items(self.project)
        self.assertEqual(gate(report, ['stale']), {'failOn': ['stale'], 'failed': [], 'notChecked': [], 'status': 'passed'})
        self.assertEqual(gate(report, ['unreviewed', 'stale'])['failed'], ['unreviewed'])
        draft = gate(report, ['implementation'])
        self.assertEqual(draft, {'failOn': ['implementation'], 'failed': [], 'notChecked': ['implementation'],
                                 'status': 'draft'})
        self.assertEqual(gate(report, ['stale', 'implementation'])['status'], 'draft')
        # An item fails the gate whatever else was not checked.
        mixed = gate(report, list(CATEGORIES))
        self.assertEqual((mixed['status'], mixed['failed'], mixed['notChecked']),
                         ('failed', ['unreviewed', 'drafts'], ['implementation']))
        clear = gate(open_items(self.project, changed_files=[]), ['implementation'])
        self.assertEqual(clear['status'], 'passed')
        # coverage is off outside a managed project: it has no item and was not left unchecked, so it passes.
        self.assertEqual(gate(report, ['coverage']), {'failOn': ['coverage'], 'failed': [], 'notChecked': [], 'status': 'passed'})

    def test_cli_prints_text_or_the_json_report_and_exits_by_the_gate(self):
        before = {path: raw for path, raw in self.all_bytes().items() if not path.startswith('cache/')}
        text = run_cli(self.project)
        self.assertEqual(text.returncode, 0, text.stderr)
        self.assertTrue(text.stdout.startswith('Open items: '))
        self.assertIn(f'inspan impact-review prepare {self.source_id} n_consumer', text.stdout)
        owners = open_items(self.project)['owners']
        self.assertEqual(text.stdout.splitlines()[1], f"  for you to decide {owners['human']}, for the AI to do or prepare {owners['ai']}")
        shown = run_cli(self.project, '--format', 'json')
        self.assertEqual(shown.returncode, 0, shown.stderr)
        self.assertEqual(json.loads(shown.stdout),  # what fold_report prints of it (no category folds here)
                         {**open_items(self.project, project_arg=str(self.project)),
                          'shown': {'categories': list(CATEGORIES), 'owner': None, 'details': False},
                          'exitCode': 0})  # the process status, last (a driver result)
        failed = run_cli(self.project, '--format', 'json', '--fail-on', 'unreviewed,stale')
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertEqual(json.loads(failed.stdout)['gate'],
                         {'failOn': ['unreviewed', 'stale'], 'failed': ['unreviewed'], 'notChecked': [], 'status': 'failed'})
        passed = run_cli(self.project, '--fail-on', 'stale')
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertTrue(passed.stdout.rstrip().endswith('Gate --fail-on stale: passed'))
        draft = run_cli(self.project, '--fail-on', 'implementation')
        self.assertEqual(draft.returncode, 0, 'a category that was not checked is a draft, not a failure')
        self.assertTrue(draft.stdout.rstrip().endswith('Gate --fail-on implementation: draft (not checked: implementation)'))
        self.assertEqual(json.loads(run_cli(self.project, '--fail-on', 'implementation', '--format', 'json').stdout)['gate'],
                         {'failOn': ['implementation'], 'failed': [], 'notChecked': ['implementation'], 'status': 'draft'})
        mixed = run_cli(self.project, '--fail-on', 'any')
        self.assertEqual(mixed.returncode, 1, mixed.stderr)
        self.assertIn(f"Gate --fail-on {','.join(CATEGORIES)}: failed (unreviewed, drafts; not checked: implementation)",
                      mixed.stdout)
        self.assertEqual(run_cli(self.project, '--fail-on', 'coverage').returncode, 0, 'off: nothing to fail on')
        self.assertNotIn('coverage', text.stdout.splitlines()[0], 'the text form leaves out a category that is off')
        self.assertNotIn('without a confirmed link', text.stdout)
        self.assertEqual(run_cli(self.project, '--fail-on', 'implementation', '--changed-file', 'app.py').returncode, 0)
        for args, code in ((('--fail-on', 'bogus'), 'INVALID_INPUT'), (('--base', 'HEAD', '--changed-file', 'x'), 'INVALID_INPUT'),
                           (('--since', 'chg_unknown'), 'UNKNOWN_CHANGESET'), (('--base', 'HEAD'), 'NOT_GIT_WORKTREE')):
            with self.subTest(args=args):
                refused = run_cli(self.project, *args)
                self.assertEqual((refused.returncode, json.loads(refused.stderr)['error']['code']), (2, code), refused.stderr)
        self.assertEqual({path: raw for path, raw in self.all_bytes().items() if not path.startswith('cache/')}, before)


class SupersededReviewTests(unittest.TestCase):
    """A stale impact review is superseded when a newer review of the same Node holds: the newest judgement of a Node
    is the live one, so a review re-told for every ticket (round 5: eight stale ENG-002 reviews) stops piling up in
    `stale`. Only the live ones are listed; `supersededReviews` counts the rest, whose history stays readable."""

    @staticmethod
    def item(node_id, state, record_id, at, freshness='untracked'):
        return {'nodeId': node_id, 'state': state, 'implementationFreshness': freshness, 'nodeExists': True,
                'staleReasons': ['design_context_changed'] if state == 'stale' else [],
                'implementationStaleReasons': [], 'disposition': 'no_change',
                'latestRecord': {'id': record_id, 'recordedAt': at} if record_id else None}

    def impact(self, statuses):
        class Reader:
            def __init__(self, *args):
                pass

            def status(self, change_id):
                return {'items': statuses[change_id]}

        class Query:
            nodes = {'n_eng': {'key': 'ENG-002'}, 'n_other': {'key': 'DOM-001'}}

        completed = [{'changeSetId': change_id, 'occurredAt': '2026-11-26T00:00:00Z', 'record': {'impacts': [{}]}}
                     for change_id in statuses]
        with patch.object(open_items_module, 'ReviewStatus', Reader):
            return open_items_module._impact(None, None, Query(), completed, None)

    def test_a_newer_review_that_holds_supersedes_the_older_stale_ones_of_the_node(self):
        unreviewed, stale, scope = self.impact({
            'chg_new': [self.item('n_eng', 'current', 'ir_' + 'c' * 32, '2026-11-26T03:00:00Z')],
            'chg_mid': [self.item('n_eng', 'stale', 'ir_' + 'b' * 32, '2026-11-26T02:00:00Z'),
                        self.item('n_other', 'stale', 'ir_' + 'd' * 32, '2026-11-26T02:00:00Z')],
            'chg_old': [self.item('n_eng', 'stale', 'ir_' + 'a' * 32, '2026-11-26T01:00:00Z'),
                        self.item('n_eng', 'unreviewed', None, None)]})
        self.assertEqual([(row['changeSetId'], row['key']) for row in stale], [('chg_mid', 'DOM-001')])
        self.assertEqual(scope['supersededReviews'], 2)
        self.assertEqual([(row['changeSetId'], row['key']) for row in unreviewed], [('chg_old', 'ENG-002')],
                         'a candidate never reviewed is not superseded')

    def test_a_newer_stale_review_or_an_older_holding_one_supersedes_nothing(self):
        _, stale, scope = self.impact({
            'chg_new': [self.item('n_eng', 'stale', 'ir_' + 'c' * 32, '2026-11-26T03:00:00Z')],
            'chg_mid': [self.item('n_eng', 'current', 'ir_' + 'b' * 32, '2026-11-26T02:00:00Z', freshness='stale')],
            'chg_old': [self.item('n_eng', 'current', 'ir_' + 'a' * 32, '2026-11-26T01:00:00Z')]})
        self.assertEqual([row['changeSetId'] for row in stale], ['chg_new', 'chg_mid'])
        self.assertEqual(scope['supersededReviews'], 0)

    def test_a_review_whose_files_changed_is_superseded_only_by_a_newer_tracked_review(self):
        """A review whose registered files changed (implementationFreshness stale) asks to look at the files again:
        a newer untracked review never saw them, so it stays listed; a newer tracked one supersedes it."""
        old = self.item('n_eng', 'current', 'ir_' + 'a' * 32, '2026-11-26T01:00:00Z', freshness='stale')
        _, stale, scope = self.impact({
            'chg_old': [old],
            'chg_new': [self.item('n_eng', 'current', 'ir_' + 'b' * 32, '2026-11-26T02:00:00Z')]})
        self.assertEqual([row['changeSetId'] for row in stale], ['chg_old'])
        self.assertEqual(scope['supersededReviews'], 0)
        _, stale, scope = self.impact({
            'chg_old': [old],
            'chg_new': [self.item('n_eng', 'current', 'ir_' + 'b' * 32, '2026-11-26T02:00:00Z', freshness='current')]})
        self.assertEqual(stale, [])
        self.assertEqual(scope['supersededReviews'], 1)


class UnguardedTests(unittest.TestCase):
    def test_l0_and_l1_rule_nodes_owe_a_check_or_test_code(self):
        from types import SimpleNamespace

        def node(node_id, layer, node_type, **extra):
            return {'id': node_id, 'key': node_id.upper(), 'layer': layer, 'type': node_type, 'lifecycle': 'draft',
                    'content': {}, **extra}
        nodes = [node('n_policy', 'L0', 'policy'), node('n_goal', 'L0', 'principle'), node('n_rule', 'L1', 'business_rule'),
                 node('n_checked', 'L1', 'calculation', content={'checks': [{'id': 'c1'}]}),
                 node('n_tested', 'L1', 'permission'), node('n_old', 'L1', 'workflow', lifecycle='deprecated'),
                 node('n_api', 'L4', 'policy')]
        artifacts = {'a_test': {'id': 'a_test', 'bindings': [binding('n_tested', 'verifies', 'confirmed')]}}
        query = SimpleNamespace(nodes={n['id']: n for n in nodes}, artifacts=artifacts)
        found = open_items_module._unguarded(query, None)
        self.assertEqual([item['nodeId'] for item in found['items']], ['n_policy', 'n_rule'])


class CodeCase(DriftCase):
    """A project with one registered code file and one test file, both bound to the L6 Node n_feat_012 (confirmed)."""

    def setUp(self):
        super().setUp()
        self.app_file('src/feature.py', b'def add(): ...\n')
        self.app_file('tests/test_feature.py', b'def test_add(): ...\n')
        self.code, _, _ = self.register([binding('n_feat_012')], path='src/feature.py', suffix='code')
        self.tests, _, _ = self.register([binding('n_feat_012', relation='verifies')],
                                         path='tests/test_feature.py', suffix='tests')

    def change(self, node_id, suffix):
        """A committed title edit, applied one second after the previous one (after the registrations of setUp),
        so `inspan log` order is the order of the calls even within one wall-clock second."""
        self.applied = getattr(self, 'applied', 0) + 1
        node = ModelQuery(self.project).get_node(node_id)
        op = {'opId': 'op_change', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'design change',
              'nodeId': node_id, 'expectedRevision': node['revision'],
              'changes': [{'op': 'replace', 'path': '/title', 'value': f"{node['title']} ({suffix})"}]}
        with patch.object(engine, 'timestamp', return_value=f'2099-01-01T00:00:{self.applied:02d}Z'):
            change, _, _ = self.commit_ops([op], suffix)
        return change['id']

    def observe(self, *artifact_ids):
        for aid in artifact_ids:
            record_artifact_observation(self.project, aid, outside=None)

    def configure(self, suffix, **implementation):
        """Config `implementation` set through a committed update_config (None removes a key)."""
        self.applied = getattr(self, 'applied', 0) + 1
        config = ModelQuery(self.project).config
        value = {key: found for key, found in {**config.get('implementation', {}), **implementation}.items()
                 if found is not None}
        op = {'opId': 'op_configure', 'action': 'update_config', 'expectedRevision': config['revision'],
              'basis': 'user_explicit', 'reason': 'Implementation settings',
              'changes': [{'op': 'add', 'path': '/implementation', 'value': value}]}
        with patch.object(engine, 'timestamp', return_value=f'2099-01-01T00:00:{self.applied:02d}Z'):
            self.commit_ops([op], suffix)

    def manage(self, suffix='managed', **managed):
        """Makes the project a managed one (Config implementation.managed; roots default to the whole application)."""
        self.configure(suffix, managed={'roots': ['.'], **managed})


class CodeAndImplementationTests(CodeCase):
    """Registered files by observation state; implementation checks of recent ChangeSets against one changed-file scope."""

    def test_code_items_follow_the_observation_state_of_each_registered_file(self):
        report = open_items(self.project)
        items = report['categories']['code']['items']
        self.assertEqual([(i['path'], i['state']) for i in items],
                         [('src/feature.py', 'unobserved'), ('tests/test_feature.py', 'unobserved')])
        self.assertEqual(items[0]['next'], f'inspan artifact-observation record {self.code}')
        self.assertEqual(report['categories']['code']['next'],
                         ['inspan artifact-observation record --state unobserved --state changed'])
        self.observe(self.code, self.tests)
        cleared = open_items(self.project)['categories']['code']
        self.assertEqual((cleared['items'], 'next' in cleared), ([], False))
        self.app_file('src/feature.py', b'def add(): changed\n')
        (self.project.parent / 'tests/test_feature.py').unlink()
        report = open_items(self.project)
        changed, missing = report['categories']['code']['items']
        self.assertEqual((changed['path'], changed['state']), ('src/feature.py', 'changed'))
        self.assertIn('file_changed', changed['staleReasons'])
        self.assertEqual(changed['next'], f'inspan artifact-observation record {self.code}')
        self.assertEqual((missing['state'], missing['next']), ('missing', f'inspan artifact-observation show {self.tests}'))

    def test_each_round_of_observation_commands_runs_as_printed(self):
        """Every round's commands run as printed from another folder and write no file there."""
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)

        def code():
            return open_items(self.project, project_arg=str(self.project))['categories']['code']

        def run(command):
            result = run_next(command, work)
            self.assertEqual(result.returncode, 0, f'{command}\n{result.stderr}')

        for command in code()['next']:  # round 1: every file at once
            run(command)
        self.assertEqual(code()['items'], [])
        for round in range(2):  # then one file at a time, twice, and every file at once again
            self.app_file('src/feature.py', f'def add(): round {round}\n'.encode())
            item, = code()['items']
            run(item['next'])
            self.assertEqual(code()['items'], [])
        self.app_file('src/feature.py', b'def add(): again\n')
        self.app_file('tests/test_feature.py', b'def test_add(): again\n')
        for command in code()['next']:
            run(command)
        self.assertEqual(code()['items'], [])
        self.assertEqual(list(work.iterdir()), [])

    def test_a_design_only_file_is_recorded_with_a_reason_apart_from_the_plain_batch(self):
        """A file whose bytes are unchanged under a changed design needs --reason (or --impact-review) to be observed
        again: its own next and its own batch carry the placeholder, run with it replaced; the plain batch leaves it out."""
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        project = f' --project {shlex.quote(str(self.project))}'
        placeholder = shlex.quote('<what you inspected>')

        def code():
            return open_items(self.project, project_arg=str(self.project))['categories']['code']

        def run(command, code=0):
            result = run_next(command, work)
            self.assertEqual(result.returncode, code, f'{command}\n{result.stderr}')
            return result

        def reasoned(command):
            return command.replace(placeholder, shlex.quote('read the limit; the file does not use the rule text'))

        self.observe(self.code, self.tests)
        self.change('n_feat_012', 'design')  # both files bind the Node: their design context changed
        self.app_file('tests/test_feature.py', b'def test_add(): edited\n')
        category = code()
        design, edited = category['items']
        self.assertEqual((design['path'], design['state'], 'file_changed' in design['staleReasons']),
                         ('src/feature.py', 'changed', False))
        self.assertIn('design_context_changed', design['staleReasons'])
        self.assertIn('file_changed', edited['staleReasons'])
        self.assertEqual(design['next'], f'inspan artifact-observation record {self.code} --reason {placeholder}{project}')
        self.assertEqual(edited['next'], f'inspan artifact-observation record {self.tests}{project}', 'plain commands kept')
        plain, design_record = category['next']
        self.assertEqual(plain, f'inspan artifact-observation record {self.tests}{project}')
        self.assertEqual(design_record, design['next'])
        self.assertIn(f'    {design["next"]}\n', open_items_text(open_items(self.project, project_arg=str(self.project))))
        scoped = open_items(self.project, changed_files=['src/feature.py'], project_arg=str(self.project))
        stale, = [i for i in scoped['categories']['implementation']['items'] if i['kind'] == 'stale_observation']
        self.assertEqual(stale['next'], design['next'], 'the implementation item resolves the file as the code item does')

        run(plain)  # the plain batch, as printed
        self.assertEqual([i['path'] for i in code()['items']], ['src/feature.py'], 'the plain batch left the file out')
        refused = run(design['next'], code=2)  # the placeholder itself is not a reason
        self.assertEqual(json.loads(refused.stderr)['error']['code'], 'INVALID_OBSERVATION')
        run(reasoned(design['next']))
        self.assertEqual(code()['items'], [])
        self.assertIn('reason', observation_records(self.project, self.code)[-1]['designChange'])

        self.change('n_feat_012', 'again')  # every file design-only: the design batch alone, both files named
        category = code()
        self.assertEqual([(i['path'], placeholder in i['next']) for i in category['items']],
                         [('src/feature.py', True), ('tests/test_feature.py', True)])
        design_record, = category['next']
        self.assertEqual(design_record, f'inspan artifact-observation record {self.code} {self.tests} --reason '
                                        f'{placeholder}{project}')
        run(reasoned(design_record))
        self.assertEqual(code()['items'], [])
        self.assertEqual(list(work.iterdir()), [])

    def test_under_the_ai_decider_a_design_only_file_names_an_ai_decision(self):
        """Under AI decision mode the acknowledgement words are an AI decision (--ai --reason --evidence): the printed
        line, its placeholders replaced, records the file with designChange.aiDecision."""
        from test_ai_decides import turn_ai_decides
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        self.observe(self.code, self.tests)
        self.change('n_feat_012', 'design')
        self.app_file('tests/test_feature.py', b'def test_add(): edited\n')
        turn_ai_decides(self.project, 'on')
        category = open_items(self.project, project_arg=str(self.project))['categories']['code']
        design = next(item for item in category['items'] if item['path'] == 'src/feature.py')
        words = shlex.join(['--ai', 'ai:<name>', '--reason', '<what you compared>', '--evidence', '<commit>',
                            '<what it showed>'])
        self.assertIn(f'inspan artifact-observation record {self.code} {words}', design['next'])
        self.assertNotIn('--impact-review', design['next'])
        filled = design['next']
        for placeholder, value in (('ai:<name>', 'claude'), ('<what you compared>', 'the rule against add()'),
                                   ('<commit>', 'src/feature.py'), ('<what it showed>', 'add() already follows it')):
            filled = filled.replace(shlex.quote(placeholder), shlex.quote(value))
        result = run_next(filled, work)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(observation_records(self.project, self.code)[-1]['designChange']['aiDecision']['decidedBy'],
                         'ai:claude')

    def test_an_error_of_a_changed_file_is_one_item_however_many_checks_it_fails(self):
        """An untracked source file, or a changed file without a current observation, fails the check of every recent
        ChangeSet alike: it is one item, and the window still stops at the last implementation handoff."""
        self.init_git()
        self.git_commit()
        first = self.change('n_feat_012', 'first')
        second = self.change('n_feat_012', 'second')
        self.observe(self.code, self.tests)
        self.git_commit()
        clean = open_items(self.project)['categories']['implementation']
        self.assertEqual((clean['items'], clean['window']), ([], {'since': None, 'anchor': second, 'checked': 1}))
        self.app_file('src/feature.py', b'def add(): implemented\n')
        self.app_file('src/helper.py', b'def helper(): ...\n')  # untracked, never registered
        report = open_items(self.project)
        found = report['categories']['implementation']
        self.assertEqual(found['window'], {'since': None, 'anchor': second, 'checked': 1})
        self.assertEqual(found['scope'], {'source': 'git', 'base': found['scope']['base'], 'changedFiles': 2, 'ignoredFiles': 0})
        observed = next(i for i in report['categories']['code']['items'] if i['artifactId'] == self.code)
        self.assertEqual(found['items'], [keyed('implementation', item) for item in [
            {'path': 'src/feature.py', 'kind': 'stale_observation', 'artifactId': self.code, 'state': 'changed', 'role': None,
             'staleReasons': ['file_changed'], 'changeSetId': second, 'next': observed['next'], 'owner': 'ai'},
            {'path': 'src/helper.py', 'kind': 'unregistered_change', 'artifactId': None, 'state': None, 'role': 'source',
             'staleReasons': [], 'changeSetId': second, 'next': f'inspan implementation-check {second}', 'owner': 'ai'}]])
        check = implementation_check(self.project, second)
        self.assertEqual(sorted((i['kind'], i['path']) for i in check['items'] if i['severity'] == 'error'),
                         [('stale_observation', 'src/feature.py'), ('unregistered_change', 'src/helper.py')],
                         'the same errors implementation-check reports')
        self.assertEqual(report['counts']['implementation'], 2)
        text = open_items_text(report)
        self.assertIn(f'  checked 1 ChangeSet(s) down to {second}, the newest implementation-layer change whose check has '
                      'no error of its own; changed files from git since', text)
        self.assertIn('  - src/helper.py [unregistered_change]\n', text)
        self.assertIn(f'  - src/feature.py ({self.code}) [stale_observation: changed]\n', text)
        self.assertIn('  Register each unregistered file (a create_artifact Proposal) and observe each changed one; run the '
                      'check of each ChangeSet and resolve each error it lists.\n', text,
                      'not a managed project: the sentence it always had (no file owes a binding)')
        registration = HistoryQuery(self.project).committed_changes()[-1]['changeSetId']
        every = open_items(self.project, since=registration)['categories']['implementation']
        self.assertEqual(every['window'], {'since': registration, 'anchor': None, 'checked': 3})
        self.assertEqual(every['items'], found['items'], 'three checks fail on the two files: still two items')
        self.assertEqual(implementation_check(self.project, first)['status'], 'incomplete')

    def test_before_the_first_commit_the_implementation_category_is_checked(self):
        """A repository without a commit (unborn HEAD) is checked, not `not_checked`: every staged or untracked
        file Git does not ignore is a changed file, so the gate fails instead of leaving a draft."""
        self.init_git()
        chg = self.change('n_feat_012', 'unborn')
        self.app_file('src/helper.py', b'def helper(): ...\n')  # never registered
        report = open_items(self.project)
        found = report['categories']['implementation']
        self.assertEqual((found['status'], found['scope']),
                         ('checked', {'source': 'unborn', 'base': None, 'changedFiles': 3, 'ignoredFiles': 0}))
        self.assertEqual([(i['path'], i['kind'], i['changeSetId']) for i in found['items']],
                         [('src/feature.py', 'stale_observation', chg), ('src/helper.py', 'unregistered_change', chg),
                          ('tests/test_feature.py', 'stale_observation', chg)])
        self.assertEqual(found['items'][1]['next'], f'inspan implementation-check {chg}')
        self.assertEqual(report['counts']['implementation'], 3)
        self.assertEqual(gate(report, ['implementation']), {'failOn': ['implementation'], 'failed': ['implementation'],
                                                            'notChecked': [], 'status': 'failed'})
        self.assertIn('changed files from the working tree (no commit yet) (3)', open_items_text(report))
        with self.assertRaises(GitError) as named:
            open_items(self.project, base='HEAD')
        self.assertEqual(named.exception.code, 'INVALID_COMMIT', 'a base the caller named must resolve')

    def test_a_change_set_is_an_item_for_an_error_of_its_own(self):
        """A Node without code fails only the checks of the ChangeSets that changed it: each is listed, with its own
        error kinds and the number of changed-file errors listed once above. A design change outside the
        implementation layers owns its implementation-layer candidates (transitive check): it is listed with
        `unaddressed_impact` until their files change or their reviews settle them."""
        self.init_git()
        self.git_commit()
        feature = self.change('n_feat_012', 'first')
        architecture = self.change('n_arc_008', 'no_code')  # L4, bound to no file
        design = self.change('n_dom_002', 'design_only')  # changes no implementation-layer Node
        self.observe(self.code, self.tests)
        unsettled, own = open_items(self.project)['categories']['implementation']['items']
        check = implementation_check(self.project, design)
        self.assertEqual((unsettled['changeSetId'], unsettled['errorKinds'], unsettled['errors']),
                         (design, {'unaddressed_impact': check['summary']['errors']}, check['summary']['errors']))
        self.assertEqual(own['changeSetId'], architecture)
        for item in get_impact_reviews(self.project, design)['items']:  # no_change settles every candidate
            request = prepare_impact_review(self.project, design, item['nodeId'])
            request['assessment'] = assessment()
            record_impact_review(self.project, request)
        self.assertEqual(implementation_check(self.project, design)['status'], 'complete')
        report = open_items(self.project)['categories']['implementation']
        self.assertEqual(report['window'], {'since': None, 'anchor': feature, 'checked': 3})
        item, = report['items']
        check = implementation_check(self.project, architecture)
        self.assertEqual(item, keyed('implementation', {
            'changeSetId': architecture, 'occurredAt': item['occurredAt'], 'errors': check['summary']['errors'],
            'warnings': check['summary']['warnings'], 'errorKinds': {'node_without_code': 1}, 'changedFileErrors': 0,
            'changedNodes': 1, 'next': f'inspan implementation-check {architecture}', 'owner': 'ai'}))
        self.app_file('src/feature.py', b'def add(): implemented\n')
        report = open_items(self.project)['categories']['implementation']
        file, item = report['items']
        self.assertEqual((file['path'], file['kind'], file['changeSetId']), ('src/feature.py', 'stale_observation', design))
        self.assertEqual((item['changeSetId'], item['errorKinds'], item['changedFileErrors']),
                         (architecture, {'node_without_code': 1}, 1))
        self.assertEqual(item['errors'], implementation_check(self.project, architecture)['summary']['errors'])
        self.assertIn(f'  - {architecture} [incomplete: node_without_code 1]\n', open_items_text(open_items(self.project)))

    def test_errors_reported_as_warnings_under_lite_findings_are_still_items(self):
        """implementation.findings: warn (init --preset lite) makes the check complete, but each item keeps
        `ruleSeverity: error`: open-items still lists it, as the Implementation role must resolve it."""
        self.init_git()
        self.git_commit()
        self.change('n_feat_012', 'first')
        architecture = self.change('n_arc_008', 'no_code')  # L4, bound to no file
        self.observe(self.code, self.tests)
        config = ModelQuery(self.project).config
        op = {'opId': 'op_lite', 'action': 'update_config', 'expectedRevision': config['revision'],
              'basis': 'user_explicit', 'reason': 'Lite findings',
              'changes': [{'op': 'add', 'path': '/implementation', 'value': {'findings': 'warn'}}]}
        with patch.object(engine, 'timestamp', return_value='2099-01-01T00:00:09Z'):
            self.commit_ops([op], 'lite')
        check = implementation_check(self.project, architecture)
        self.assertEqual((check['status'], check['summary']['errors']), ('complete', 0))
        self.assertEqual([(i['kind'], i['severity'], i['ruleSeverity']) for i in check['items']],
                         [('node_without_code', 'warning', 'error')])
        item, = open_items(self.project)['categories']['implementation']['items']
        self.assertEqual((item['changeSetId'], item['errorKinds'], item['errors']),
                         (architecture, {'node_without_code': 1}, 0))

    def test_since_and_the_changed_file_options_choose_what_is_checked(self):
        self.init_git()
        self.git_commit()
        feature = self.change('n_feat_012', 'first')
        architecture = self.change('n_arc_008', 'no_code')
        self.observe(self.code, self.tests)
        since = open_items(self.project, since=feature)['categories']['implementation']
        self.assertEqual([i['changeSetId'] for i in since['items']], [architecture])
        self.assertEqual(since['window'], {'since': feature, 'anchor': None, 'checked': 1})
        self.assertIn(f'checked 1 ChangeSet(s) applied after {feature};',
                      open_items_text(open_items(self.project, since=feature)))
        explicit = open_items(self.project, changed_files=['src/feature.py', 'design/notes.md'])['categories']['implementation']
        self.assertEqual(explicit['scope'], {'source': 'explicit', 'base': None, 'changedFiles': 1, 'ignoredFiles': 1})
        self.assertEqual(explicit['items'][-1]['next'], f'inspan implementation-check {architecture} '
                                                        '--changed-file design/notes.md --changed-file src/feature.py')
        based = open_items(self.project, base='HEAD')['categories']['implementation']
        self.assertEqual(based['items'][-1]['next'], f"inspan implementation-check {architecture} --base {based['scope']['base']}")
        with self.assertRaises(GitError):
            open_items(self.project, base='no-such-commit')
        with self.assertRaises(HistoryError) as unknown:
            open_items(self.project, since='chg_unknown')
        self.assertEqual(unknown.exception.code, 'UNKNOWN_CHANGESET')

    def test_reading_a_git_project_writes_nothing_anywhere(self):
        """App files, .inspan and .git, with a modified tracked file and an untracked one, are the same after the
        command and the report: bytes, modification times and the set of paths."""
        self.init_git()
        self.git_commit()
        self.change('n_arc_008', 'no_code')
        self.app_file('src/feature.py', b'def add(): edited\n')
        self.app_file('src/helper.py', b'def helper(): ...\n')
        app = self.project.parent
        before = tree_state(app)
        report = open_items(self.project)
        self.assertGreater(report['counts']['implementation'], 0)
        self.assertEqual(run_cli(self.project, '--fail-on', 'any', '--format', 'json').returncode, 1)
        self.assertEqual(run_cli(self.project, '--base', 'HEAD').returncode, 0)
        from inspan.report.renderer import render_report
        render_report(self.project)
        self.assertEqual(tree_state(app), before)

    def test_suggested_edges_are_listed_with_the_command_that_shows_them(self):
        edge = {'schemaVersion': '0.0.1', 'id': 'e_suggested', 'revision': 1, 'from': 'n_ux_005', 'to': 'n_prd_003',
                'type': 'depends_on', 'status': 'suggested', 'origin': 'ai', 'reason': 'Screens follow the product rule'}
        (self.project / 'model/edges/e_suggested.json').write_text(json.dumps(edge), encoding='utf-8')
        query = ModelQuery(self.project)
        item, = open_items(self.project)['categories']['edges']['items']
        self.assertEqual(item, keyed('edges', {'edgeId': 'e_suggested', 'type': 'depends_on', 'from': 'n_ux_005', 'to': 'n_prd_003',
                                'fromKey': query.nodes['n_ux_005']['key'], 'toKey': query.nodes['n_prd_003']['key'],
                                'fromLayer': query.nodes['n_ux_005']['layer'], 'toLayer': query.nodes['n_prd_003']['layer'],
                                'origin': 'ai', 'next': 'inspan edge e_suggested', 'owner': 'ai',
                                'approvalMode': 'balanced', 'askWhenUnclear': True}))
        # The stricter layer of its two Nodes decides who judges it, as it decides the approval of an Edge change.
        layer = query.nodes['n_prd_003']['layer']
        set_approval(self.project, defaultMode='autonomous', layerModes={layer: 'strict'})
        item, = open_items(self.project)['categories']['edges']['items']
        self.assertEqual((item['owner'], item['approvalMode'], item['askWhenUnclear']), ('human', 'strict', False))


UX, ARC, FEAT = ('node_without_code', 'UX-005'), ('node_without_code', 'ARC-008'), ('spec_without_test_code', 'FEAT-012')
# The draft a coverage command writes, one per ChangeSet and round (implementation_check.binding_draft_path): the
# binding draft of a ChangeSet, and the drift draft that only registers files when no ChangeSet asks for code yet.
BIND = r'design/bind-[0-9a-f]{8}-\d+\.proposal\.json'
REGISTER = r'design/register-\d+\.proposal\.json'


class CoverageTests(CodeCase):
    """The coverage category: the standing state of a managed project (Config implementation.managed), read from the
    disk and the model whatever the ChangeSet window, Git or HEAD. The fixture's L3 and L4 Nodes (UX-005, ARC-008)
    have no code; FEAT-012 (L6) has confirmed code and test code."""

    def coverage(self, **kwargs):
        return open_items(self.project, **kwargs)['categories']['coverage']

    def shown(self, category=None):
        """(kind, path or Node key) of each coverage item, in the report's order."""
        return [(item['kind'], item.get('path') or item['key']) for item in (category or self.coverage())['items']]

    def transition(self, node_id, target):
        node = ModelQuery(self.project).get_node(node_id)
        self.commit_ops([{'opId': 'op_transition', 'action': 'transition_node', 'basis': 'user_explicit',
                          'reason': 'Explicit design state change', 'nodeId': node_id,
                          'expectedRevision': node['revision'], 'fromLifecycle': node['lifecycle'],
                          'toLifecycle': target}], f'{target}_{node["revision"]}')

    def test_without_the_managed_key_coverage_is_off_and_a_gate_on_any_passes(self):
        """A project that is not managed (a scanned one) owes no coverage: the category is off with a count of 0, so
        `--fail-on any` fails on nothing of it, and the text form does not name it. The fixture's L1 domain_rule
        DOM-002 has no check and no test code: it is the one item, in `unguarded`."""
        self.observe(self.code, self.tests)
        self.app_file('src/helper.py', b'def helper(): ...\n')  # unregistered, and two Nodes have no code
        report = open_items(self.project, changed_files=[])
        self.assertEqual(report['categories']['coverage'], {'status': 'off', 'items': []})
        self.assertEqual((report['counts']['coverage'], report['status'], report['counts']['total']), (0, 'open', 1))
        self.assertEqual([item['key'] for item in report['categories']['unguarded']['items']], ['DOM-002'])
        verdict = gate(report, fail_on_categories(['any']))
        self.assertEqual(verdict, {'failOn': list(CATEGORIES), 'failed': ['unguarded'], 'notChecked': [],
                                   'selected': {'drafts': list(open_items_module.DRAFT_FAIL_STATES)}, 'status': 'failed'})
        text = open_items_text(report, verdict)
        self.assertEqual(text.splitlines()[0], 'Open items: 1 (unreviewed 0, stale 0, code 0, implementation 0, '
                                               'unguarded 1, conflicts 0, edges 0)')
        self.assertNotIn('without a confirmed link', text)
        others = ','.join(name for name in CATEGORIES if name != 'unguarded')
        passed = run_cli(self.project, '--fail-on', others, '--changed-file', 'src/feature.py')
        self.assertEqual(passed.returncode, 0, passed.stdout + passed.stderr)

    def test_a_debt_an_earlier_change_left_is_listed_behind_the_anchor_of_a_later_one(self):
        """The implementation category stops at the newest change whose check holds (the anchor), which hides a Node
        an earlier change left without code. coverage reads the state: the Node is listed, with the check of the
        newest ChangeSet that changed it; a Node no ChangeSet changed is read instead."""
        self.init_git()
        self.git_commit()
        self.change('n_arc_008', 'earlier')
        first = self.change('n_arc_008', 'first')  # L4, bound to no file: the debt, as its newest change left it
        second = self.change('n_feat_012', 'second')  # its code and test code are confirmed and observed
        self.observe(self.code, self.tests)
        self.git_commit()
        before = open_items(self.project)
        self.assertEqual(before['categories']['implementation']['window']['anchor'], second)
        self.assertEqual(gate(before, ['implementation', 'coverage'])['status'], 'passed', 'the debt is behind the anchor')
        self.manage()
        self.git_commit()
        report = open_items(self.project)
        implementation, found = report['categories']['implementation'], report['categories']['coverage']
        self.assertEqual((implementation['items'], implementation['window']['anchor']), ([], second),
                         'the anchor of the implementation category is as it was')
        self.assertEqual(found['scope'], {'source': 'git', 'roots': ['.'], 'emptyRoots': [],
                                          'lifecycles': ['draft', 'review', 'approved'],
                                          'layers': ['L3', 'L4', 'L5', 'L6'], 'files': 2, 'nodes': 3})
        draft = re.fullmatch(rf'inspan implementation-check {first} --suggest-out ({BIND})', found['items'][1]['next']).group(1)
        self.assertEqual(found['items'], [keyed('coverage', item) for item in [
            {'kind': 'node_without_code', 'severity': 'error', 'ruleSeverity': 'error', 'nodeId': 'n_ux_005',
             'key': 'UX-005', 'layer': 'L3', 'lifecycle': 'approved', 'suggestedOnly': False, 'changeSetId': None,
             'next': 'inspan get n_ux_005', 'owner': 'ai'},
            {'kind': 'node_without_code', 'severity': 'error', 'ruleSeverity': 'error', 'nodeId': 'n_arc_008',
             'key': 'ARC-008', 'layer': 'L4', 'lifecycle': 'draft', 'suggestedOnly': False, 'changeSetId': first,
             'next': f'inspan implementation-check {first} --suggest-out {draft}', 'owner': 'ai'}]])
        self.assertEqual((report['counts']['coverage'], report['owners']['ai'] >= 2), (2, True))
        self.assertEqual(gate(report, ['implementation', 'coverage']),
                         {'failOn': ['implementation', 'coverage'], 'failed': ['coverage'], 'notChecked': [], 'status': 'failed'})
        text = open_items_text(open_items(self.project, project_arg='my app'))
        self.assertIn('\nManaged code files and Nodes without a confirmed link: 2\n'
                      '  checked 2 code file(s) under . from git and 3 Node(s) of L3, L4, L5, L6 (draft, review, approved); '
                      'confirmed bindings only\n', text)
        self.assertIn(f"  - ARC-008 n_arc_008 [node_without_code]\n    inspan implementation-check {first} --suggest-out "
                      f"{shlex.quote(str(Path('my app') / draft))} --project 'my app'\n", text,
                      'the draft lies below the application --project named')
        self.assertIn("  - UX-005 n_ux_005 [node_without_code]\n    inspan get n_ux_005 --project 'my app'\n", text)

    def test_coverage_is_checked_without_git_and_before_the_first_commit(self):
        """No Git worktree, then one without a commit: coverage is checked either way (never a draft), from the
        folders themselves or from Git's file list, and an unregistered code file and the Nodes without code fail
        the gate. A managed project's implementation category is checked without Git too."""
        self.manage()
        self.app_file('src/helper.py', b'def helper(): ...\n')
        for source, changed in (('filesystem', 'filesystem'), ('git', 'unborn')):
            with self.subTest(source=source):
                if source == 'git':
                    self.init_git()
                report = open_items(self.project)
                found = report['categories']['coverage']
                self.assertEqual((found['status'], found['scope']['source'], found['scope']['files']), ('checked', source, 3))
                self.assertEqual(self.shown(found), [('unmanaged_file', 'src/helper.py'), UX, ARC])
                register = found['items'][0]['next']
                # No ChangeSet changed an implementation-layer Node: a drift draft, which registers and binds nothing.
                self.assertRegex(register, rf'^inspan drift --suggest-out {REGISTER}$')
                self.assertEqual(found['items'][0], keyed('coverage', {
                    'kind': 'unmanaged_file', 'severity': 'error', 'ruleSeverity': 'error', 'path': 'src/helper.py',
                    'role': 'source', 'next': register, 'owner': 'ai'}))
                self.assertEqual(gate(report, ['coverage']),
                                 {'failOn': ['coverage'], 'failed': ['coverage'], 'notChecked': [], 'status': 'failed'})
                implementation = report['categories']['implementation']
                self.assertEqual((implementation['status'], implementation['scope']['source']), ('checked', changed))
                failed = run_cli(self.project, '--fail-on', 'coverage')
                self.assertEqual(failed.returncode, 1, failed.stderr)
                out = shlex.quote(str(self.project.parent / register.split()[-1]))
                self.assertIn(f'  - src/helper.py [unmanaged_file]\n    inspan drift --suggest-out {out} --project ',
                              failed.stdout)
                self.assertIn('then inspan change <draft> --observe --wait 30. Only a basis authored operation (with '
                              'forChangeSet) confirms a binding', failed.stdout)
                self.assertTrue(failed.stdout.rstrip().endswith('Gate --fail-on coverage: failed (coverage)'))
        # The drift command as printed with --project: the draft goes to <app>/design (created), registers the file
        # and says that it confirms no binding.
        printed = open_items(self.project, project_arg=str(self.project))['categories']['coverage']['items'][0]['next']
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        out = Path(shlex.split(printed)[3])
        self.assertEqual((out.parent, out.parent.exists()), (self.project.parent / 'design', False))
        ran = run_next(printed, work)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        draft = json.loads(out.read_text(encoding='utf-8'))
        self.assertEqual([(op['artifact']['path'], op['basis'], op['artifact']['bindings']) for op in draft['operations']
                          if op['action'] == 'create_artifact'], [('src/helper.py', 'inferred', [])])
        self.assertIn('This draft is basis inferred: a binding added to it is stored as suggested.', draft['summary'])
        self.assertIn('no changed file is known without Git', open_items_text(self.without_git()))

    def without_git(self):
        shutil.rmtree(self.repo / '.git')
        return open_items(self.project)

    def test_a_draft_is_named_after_the_round_so_the_command_of_the_next_round_writes_a_new_file(self):
        """--suggest-out refuses a file that exists. While the newest implementation ChangeSet alone owes code, every
        unregistered file shares the binding draft (basis authored) of that ChangeSet, with the Nodes it changed; the
        Nodes of another ChangeSet share another. While two or more owe code no command picks one for a file: the
        ChangeSets are listed (`owing`) and each file's command names the file (--file), writes a draft named after
        it and leaves the ChangeSet open. Once a draft is submitted (a ChangeSet is committed) the command names a
        new file: each round runs beside the files of the round before, in <app>/design."""
        self.init_git()
        self.manage()
        arc = self.change('n_arc_008', 'arc')
        ux = self.change('n_ux_005', 'flow')
        self.app_file('src/helper.py', b'def helper(): ...\n')
        self.app_file('src/other.py', b'def other(): ...\n')

        def commands(**kwargs):
            files, nodes = {}, {}
            for item in self.coverage(**kwargs)['items']:
                (files if 'path' in item else nodes)[item.get('path') or item['key']] = item['next']
            return files, nodes

        # Two completed ChangeSets owe code (UX-005, ARC-008): the newest one is not picked for a file.
        files, nodes = commands()
        round_ = re.fullmatch(r"inspan implementation-check '<chg>' --suggest-out design/bind-helper-(\d+)\.proposal\.json "
                              r'--file src/helper\.py', files['src/helper.py']).group(1)
        self.assertEqual(files, {f'src/{name}.py': f"inspan implementation-check '<chg>' --suggest-out "
                                                   f'design/bind-{name}-{round_}.proposal.json --file src/{name}.py'
                                 for name in ('helper', 'other')},
                         'the command form of each file: one placeholder to replace, the draft named after the file')
        title = lambda node_id: ModelQuery(self.project).get_node(node_id)['title']
        self.assertEqual(self.coverage()['owing'], {'total': 2, 'newest': ux, 'changeSets': [
            {'changeSetId': ux, 'nodes': [{'nodeId': 'n_ux_005', 'key': 'UX-005', 'title': title('n_ux_005')}]},
            {'changeSetId': arc, 'nodes': [{'nodeId': 'n_arc_008', 'key': 'ARC-008', 'title': title('n_arc_008')}]}]},
                         'newest first, each with the Nodes that still owe code')
        self.assertIn('  nothing says which ChangeSet an unregistered file was written for, so no command picks one '
                      f"(still owing code: {ux} (UX-005 {title('n_ux_005')}), {arc} (ARC-008 {title('n_arc_008')})). In a "
                      "file's command replace <chg> with the ChangeSet the file was written for; --file keeps the draft "
                      'to the files named (repeat it for the other files of that ChangeSet).\n',
                      open_items_text(open_items(self.project)))
        self.assertRegex(nodes['UX-005'], rf'^inspan implementation-check {ux} --suggest-out design/bind-{ux[4:12]}-\d+\.proposal\.json$')
        self.assertRegex(nodes['ARC-008'], rf'^inspan implementation-check {arc} --suggest-out design/bind-{arc[4:12]}-\d+\.proposal\.json$')
        # ARC-008 gets its code: the newest implementation ChangeSet alone owes code, and every unregistered file is
        # drafted for it.
        self.app_file('src/api.py', b'def api(): ...\n')
        self.applied += 1
        with patch.object(engine, 'timestamp', return_value=f'2099-01-01T00:00:{self.applied:02d}Z'):
            self.register([binding('n_arc_008')], path='src/api.py', suffix='api')
        self.assertNotIn('owing', self.coverage())
        files, nodes = commands()
        register = files['src/helper.py']
        self.assertEqual(files, {'src/helper.py': register, 'src/other.py': register}, 'one draft registers both')
        self.assertRegex(register, rf'^inspan implementation-check {ux} --suggest-out design/bind-{ux[4:12]}-\d+\.proposal\.json$')
        self.assertEqual(nodes, {'UX-005': register}, 'the files and the Nodes of the one owing change share one draft')
        self.assertEqual(commands(), (files, nodes), 'the same state names the same files')
        # As printed with --project, from any folder: the draft goes to <app>/design, which the command creates.
        work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        printed = commands(project_arg=str(self.project))[0]['src/helper.py']
        out = self.project.parent / register.split()[-1]
        self.assertEqual(printed, f'inspan implementation-check {ux} --suggest-out {shlex.quote(str(out))} '
                                  f'--project {shlex.quote(str(self.project))}')
        self.assertFalse(out.parent.exists())
        written = run_next(printed, work)
        self.assertEqual(written.returncode, 1, written.stderr)  # the check is incomplete until the draft is submitted
        draft = json.loads(out.read_text(encoding='utf-8'))
        self.assertEqual([(op['action'], op['basis'], op['forChangeSet'], op['artifact']['path'],
                           [(b['nodeId'], b['status']) for b in op['artifact']['bindings']]) for op in draft['operations']],
                         [('create_artifact', 'authored', ux, path, [('n_ux_005', 'confirmed')])
                          for path in ('src/helper.py', 'src/other.py')], 'an authored draft: its bindings stay confirmed')
        self.assertEqual(list(work.iterdir()), [], 'nothing is written where the command ran')
        again = run_next(printed, work)
        self.assertEqual((again.returncode, json.loads(again.stderr)['error']['code']), (2, 'OUTPUT_WRITE_FAILED'),
                         'the draft of this round is kept')
        self.applied += 1
        with patch.object(engine, 'timestamp', return_value=f'2099-01-01T00:00:{self.applied:02d}Z'):  # the newest ChangeSet
            self.register([binding('n_arc_008')], path='src/helper.py', suffix='helper')  # the round is submitted
        later, bound = commands(project_arg=str(self.project))
        self.assertEqual(list(later), ['src/other.py'])
        self.assertNotEqual(later['src/other.py'], printed)
        self.assertEqual(bound['UX-005'], later['src/other.py'], 'a committed ChangeSet starts a new round for every draft')
        self.assertEqual(run_next(later['src/other.py'], work).returncode, 1)
        self.assertEqual(len(list(out.parent.iterdir())), 2, 'the draft of the new round, beside the one before')

    def test_no_change_set_is_picked_for_an_unregistered_file_while_an_older_one_owes_code(self):
        """One completed ChangeSet owes code and a newer one that changed an implementation-layer Node does not. The
        file may be the code that is owed or one more file of the newest work, and an unfiltered draft of either
        would bind it to that ChangeSet's Node: neither is picked. The command names the file (--file) and leaves the
        ChangeSet open, `owing` lists the one that owes code and names the newest. With no ChangeSet owing code it is
        the newest one, as before."""
        self.manage(lifecycles=['draft'])  # the approved UX-005 and ARC-008 of the fixture owe nothing
        ux = self.change('n_ux_005', 'flow')  # a draft now, without code
        feat = self.change('n_feat_012', 'done')  # the newest change; its code and test code are confirmed
        self.app_file('src/helper.py', b'def helper(): ...\n')
        register = lambda: next(item['next'] for item in self.coverage()['items'] if item.get('path') == 'src/helper.py')
        self.assertRegex(register(), r"^inspan implementation-check '<chg>' --suggest-out design/bind-helper-\d+"
                                     r'\.proposal\.json --file src/helper\.py$')
        title = ModelQuery(self.project).get_node('n_ux_005')['title']
        self.assertEqual(self.coverage()['owing'], {'total': 1, 'newest': feat, 'changeSets': [
            {'changeSetId': ux, 'nodes': [{'nodeId': 'n_ux_005', 'key': 'UX-005', 'title': title}]}]})
        self.assertIn(f'so no command picks one (still owing code: {ux} (UX-005 {title}); the newest ChangeSet that '
                      f'changed an implementation-layer Node, {feat}, owes none). In a file\'s command replace <chg> ',
                      open_items_text(open_items(self.project)))
        # The command as printed is refused: the reader names the ChangeSet.
        refused = run_next(register(), self.project.parent)
        self.assertEqual((refused.returncode, json.loads(refused.stderr)['error']['code']), (2, 'UNKNOWN_CHANGESET'))
        self.assertIn('replace <chg> with the ChangeSet the file was written for', json.loads(refused.stderr)['error']['message'])
        self.app_file('src/flow.py', b'def flow(): ...\n')
        self.applied += 1
        with patch.object(engine, 'timestamp', return_value=f'2099-01-01T00:00:{self.applied:02d}Z'):
            self.register([binding('n_ux_005')], path='src/flow.py', suffix='flow_code')
        self.assertNotIn('owing', self.coverage())
        self.assertRegex(register(), rf'^inspan implementation-check {feat} --suggest-out design/bind-{feat[4:12]}-\d+\.proposal\.json$',
                         'nothing owes code: the newest implementation-layer change')

    def test_a_linked_worktree_without_the_design_change_names_the_likely_cause(self):
        """A linked Git worktree has its own checked-out copy of `.inspan`. A design change applied in the main
        checkout and not committed is not in it: unregistered code there has no ChangeSet to be drafted for, and the
        ChangeSet a task names is unknown. Both say the likely cause instead of leaving a dead end. Nothing changes in
        the main checkout. Once a change is committed and merged into the worktree its commands name that ChangeSet,
        and the note says when to link in this copy."""
        self.manage(lifecycles=['draft'])
        self.app_file('src/helper.py', b'def helper(): ...\n')
        self.init_git()
        start = self.git_commit()
        chg = self.change('n_ux_005', 'flow')  # applied in the main checkout, not committed
        outside = tempfile.TemporaryDirectory(prefix='inspan-worktree-')
        self.addCleanup(outside.cleanup)
        wt = Path(outside.name).resolve() / 'agent'
        self.git('worktree', 'add', '-q', '-b', 'agent', wt)
        here = open_items(self.project)
        self.assertNotIn('worktree', here['categories']['coverage'])
        self.assertNotIn('Git worktree', open_items_text(here))
        there = open_items(wt / '.inspan')
        coverage = there['categories']['coverage']
        note = (f'This application is in the Git worktree {wt} and its copy of .inspan holds no ChangeSet that changed '
                'an implementation-layer Node: the design change this code was written for is most likely not committed '
                'or merged here (a design change applied in another checkout or Git worktree is in this one only once '
                'it is committed there and merged here; `inspan log` lists the ChangeSets of this one).')
        self.assertEqual(coverage['worktree'], {'root': str(wt), 'note': note})
        self.assertRegex(next(item['next'] for item in coverage['items'] if item.get('path') == 'src/helper.py'),
                         r'^inspan drift --suggest-out design/register-\d+\.proposal\.json$')
        self.assertIn(f'\n  {note}\n', open_items_text(there))
        # The ChangeSet the main checkout printed is unknown here: the error says what that most likely means.
        refused = run_next(f'inspan implementation-check {chg} --suggest-out design/bind.proposal.json', wt)
        error = json.loads(refused.stderr)['error']
        self.assertEqual((refused.returncode, error['code']), (2, 'UNKNOWN_CHANGESET'))
        self.assertEqual(error['message'], f'unknown ChangeSet: {chg} (a design change applied in another checkout or '
                                           'Git worktree is in this one only once it is committed there and merged '
                                           'here; `inspan log` lists the ChangeSets of this one)')
        self.assertEqual(json.loads(run_next(f'inspan implementation-check {chg}', wt).stderr)['error'], error)
        # Committed and merged: the worktree drafts for the ChangeSet. It is a ChangeSet of this copy, which may
        # still lack the design change a file was written for, so the note says when to link here.
        self.git_commit()
        self.git('merge', '-q', 'main', cwd=wt)
        merged = open_items(wt / '.inspan')['categories']['coverage']
        copy = (f'This application is in the Git worktree {wt}, which has its own checked-out copy of .inspan: a design '
                'change that is not committed on its branch is not in this copy. Link code here only when the ChangeSet '
                'named in your task is in this copy (`inspan log` lists them); otherwise write code only and link it '
                'after the merge, in the main checkout.')
        self.assertEqual(merged['worktree'], {'root': str(wt), 'note': copy})
        self.assertIn(f'\n  {copy}\n', open_items_text(open_items(wt / '.inspan')))
        self.assertRegex(next(item['next'] for item in merged['items'] if item.get('path') == 'src/helper.py'),
                         rf'^inspan implementation-check {chg} --suggest-out ')
        outside = open_items(wt / '.inspan', project_arg=str(wt))['categories']['coverage']['worktree']['note']
        self.assertIn(f'(`inspan log --project {shlex.quote(str(wt))}` lists them)', outside)
        self.assertNotIn('worktree', open_items(self.project)['categories']['coverage'], 'the main checkout')
        # No unregistered file: nothing to explain, whatever the worktree holds.
        (wt / 'src' / 'helper.py').unlink()
        self.assertNotIn('worktree', open_items(wt / '.inspan')['categories']['coverage'])
        # A model Git does not track in the worktree is no checked-out copy: it is the only one.
        other = wt.parent / 'other'
        self.git('worktree', 'add', '-q', '-b', 'other', other, start)
        self.assertIn('worktree', open_items(other / '.inspan')['categories']['coverage'])
        self.git('rm', '-r', '-q', '--cached', '.inspan', cwd=other)
        self.assertNotIn('worktree', open_items(other / '.inspan')['categories']['coverage'])

    def test_an_unknown_change_set_of_a_project_that_is_not_managed_is_reported_as_before(self):
        refused = run_next('inspan implementation-check chg_nope', self.project.parent)
        self.assertEqual((refused.returncode, json.loads(refused.stderr)['error']),
                         (2, {'code': 'UNKNOWN_CHANGESET', 'message': 'unknown ChangeSet: chg_nope', 'action': 'inspect',
                              'retryable': False}))

    def test_the_cli_names_a_draft_so_that_it_reaches_the_design_folder_from_a_folder_below_the_application(self):
        """`inspan open-items` run in a folder below the application prints no --project, and `design/<name>` would
        name a folder there: the draft is then an absolute path (as `change` prints it), and the command runs as
        printed. From the application folder it stays `design/<name>`."""
        self.manage()
        ux = self.change('n_ux_005', 'flow')
        self.app_file('src/helper.py', b'def helper(): ...\n')
        app = self.project.parent.resolve()

        def printed(cwd):
            run = subprocess.run([*CLI, 'open-items', '--format', 'json'], cwd=cwd, capture_output=True, text=True,
                                 encoding='utf-8', timeout=120)
            self.assertEqual(run.returncode, 0, run.stderr)
            return next(item['next'] for item in json.loads(run.stdout)['categories']['coverage']['items']
                        if item.get('path') == 'src/helper.py')

        top = printed(app)
        self.assertRegex(top, rf'^inspan implementation-check {ux} --suggest-out {BIND}$')
        out = app / top.split()[-1]
        below = printed(app / 'src')
        self.assertEqual(below, f'inspan implementation-check {ux} --suggest-out {shlex.quote(str(out))}')
        self.assertEqual(run_next(below, app / 'src').returncode, 1)  # incomplete until the draft is submitted
        self.assertTrue(out.is_file(), 'written to <app>/design')
        self.assertFalse((app / 'src' / 'design').exists())

    def test_only_a_confirmed_binding_of_a_live_file_counts_and_suggested_only_is_said(self):
        """A suggested binding, a consumer and a file with a condition are not a Node's code or test code
        (node_coverage, confirmed only); a Node that has suggested bindings alone says so."""
        self.manage()
        self.app_file('src/draft.py', b'x = 1\n')
        draft, _, _ = self.register([binding('n_arc_008', status='suggested'), binding('n_ux_005', relation='consumes')],
                                    path='src/draft.py', suffix='draft')
        self.assertEqual([(item['key'], item['suggestedOnly']) for item in self.coverage()['items']],
                         [('UX-005', False), ('ARC-008', True)], 'consuming a contract is not building it')
        self.assertIn('  - ARC-008 n_arc_008 [node_without_code: suggested only]\n', open_items_text(open_items(self.project)))
        self.commit_ops([self.update_op(draft, [{'op': 'replace', 'path': '/bindings/0/status', 'value': 'confirmed'}])],
                        'confirm')
        self.assertEqual(self.shown(), [UX])
        self.commit_ops([self.update_op(self.tests, [{'op': 'add', 'path': '/condition',
                                                     'value': {'state': 'stale', 'reason': 'known outdated test'}}])],
                        'stale_test')
        spec = self.coverage()['items'][-1]
        self.assertEqual(self.shown(), [UX, FEAT], 'a stale file is bound, but is not test code')
        self.assertEqual((spec['layer'], spec['suggestedOnly']), ('L6', False))
        self.app_file('tests/test_more.py', b'def test_more(): ...\n')
        self.register([binding('n_feat_012', relation='verifies', status='suggested')], path='tests/test_more.py',
                      suffix='more')
        self.assertEqual([(item['key'], item['suggestedOnly']) for item in self.coverage()['items']],
                         [('UX-005', False), ('FEAT-012', True)])
        self.commit_ops([self.update_op(self.code, [{'op': 'add', 'path': '/condition',
                                                    'value': {'state': 'dead', 'reason': 'replaced'}}])], 'dead_code')
        self.assertEqual(self.shown(), [UX, ('node_without_code', 'FEAT-012'), FEAT],
                         'an L6 Node with neither owes both, each an item')

    def test_a_registered_file_without_a_binding_and_a_node_with_test_code_alone_are_listed(self):
        """Every code file under managed.roots is registered and bound: a registered code file that has no binding
        at all is an item (`unbound_file`: a dead file or a registered doc owes none) whose `next` reads the
        Artifact a Proposal then binds. And a Node's code is what builds it: one whose only confirmed binding is
        test code still has no code. The file is one item of the implementation category too, as an unregistered
        file is, and under lite findings both still count."""
        self.manage()
        for path in ('src/loose.py', 'src/dead.py', 'README.md', 'tests/test_flow.py'):
            self.app_file(path, b'x = 1\n')
        loose, _, _ = self.register([], path='src/loose.py', suffix='loose')
        dead, _, _ = self.register([], path='src/dead.py', suffix='dead')
        self.commit_ops([self.update_op(dead, [{'op': 'add', 'path': '/condition',
                                                'value': {'state': 'dead', 'reason': 'Unused'}}])], 'dead_code')
        self.register([], path='README.md', suffix='readme')
        self.register([binding('n_arc_008', relation='verifies')], path='tests/test_flow.py', suffix='flow')
        self.change('n_arc_008', 'arc')
        report = open_items(self.project, project_arg='my app')
        found = report['categories']['coverage']
        self.assertEqual(self.shown(found), [('unbound_file', 'src/loose.py'), UX, ARC], 'files by path, then the Nodes')
        self.assertEqual(found['items'][0], keyed('coverage', {
            'kind': 'unbound_file', 'severity': 'error', 'ruleSeverity': 'error', 'path': 'src/loose.py', 'role': 'source',
            'artifactId': loose, 'next': f"inspan artifact {loose} --project 'my app'", 'owner': 'ai'}))
        self.assertEqual(found['items'][-1]['suggestedOnly'], False, 'ARC-008 has test code, and no suggestion to confirm')
        self.assertEqual(gate(report, ['coverage'])['status'], 'failed')
        self.assertEqual([(item['path'], item['kind'], item['artifactId']) for item in report['categories']['implementation']['items']
                          if 'kind' in item], [('src/loose.py', 'unbound_file', loose)])
        text = open_items_text(report)
        self.assertIn(f"  - src/loose.py [unbound_file]\n    inspan artifact {loose} --project 'my app'\n", text)
        self.assertIn('Write the code a Node still lacks first.', text)
        self.assertIn('bind each registered file that has no binding (update_artifact) and observe', text,
                      'a managed project: the implementation category says how its unbound file is resolved')
        self.assertIn('A code file written for no Node (a build script) is bound to none: take it out of the draft and '
                      'add its path to implementation.ignore with an update_config Proposal', text)
        self.app_file('src/helper.py', b'def helper(): ...\n')
        self.assertEqual(self.shown()[:2], [('unmanaged_file', 'src/helper.py'), ('unbound_file', 'src/loose.py')])
        self.configure('lite', findings='warn')
        self.assertEqual([(item['kind'], item['severity'], item['ruleSeverity']) for item in self.coverage()['items'][:2]],
                         [('unmanaged_file', 'warning', 'error'), ('unbound_file', 'warning', 'error')])
        self.commit_ops([self.update_op(loose, [{'op': 'add', 'path': '/bindings/-', 'value': binding('n_arc_008')}])], 'bind')
        self.assertEqual(self.shown(), [('unmanaged_file', 'src/helper.py'), UX], 'bound, and ARC-008 is built')

    def test_lifecycles_choose_the_nodes_that_owe_code_and_a_deprecated_node_never_does(self):
        self.manage()
        self.assertEqual(self.shown(), [UX, ARC])
        self.transition('n_arc_008', 'deprecated')
        found = self.coverage()
        self.assertEqual((self.shown(found), found['scope']['nodes']), ([UX], 2))
        self.manage('drafts', lifecycles=['draft'])
        found = self.coverage()
        self.assertEqual((found['status'], found['items'], found['scope']['nodes'], found['scope']['lifecycles']),
                         ('checked', [], 0, ['draft']), 'the fixture has no draft')
        self.transition('n_ux_005', 'draft')
        item, = self.coverage()['items']
        self.assertEqual((item['key'], item['lifecycle']), ('UX-005', 'draft'))
        self.configure('layers', layers=['L6'])
        self.assertEqual(self.shown(), [], 'implementation.layers decides which layers owe code, as for the check')

    def test_an_unmanaged_file_is_code_under_the_roots_that_nothing_hides_or_ignores(self):
        """Code by drift's rule (source, test, or an asset with a registered extension) under managed.roots. Config,
        doc and generated files, third-party and hidden folders, managed data and implementation.ignore are left out,
        the same from Git's file list and from the folders themselves."""
        code = {'packages/api/src/index.ts': 'source', 'src/helper.py': 'source', 'tests/test_helper.py': 'test'}
        other = ('vite.config.js', 'package.json', 'README.md', 'src/data.bin', 'src/routeTree.gen.ts', 'dist/out.js',
                 'build/gen.py', 'node_modules/pkg/index.js', 'src/vendor/lib.py', '.cache/tool.py', 'src/.env',
                 'design/sketch.py', 'AGENTS.md')
        for path in (*code, *other):
            self.app_file(path, b'x = 1\n')
        self.manage()

        def files(category=None):
            return {item['path']: item['role'] for item in (category or self.coverage())['items'] if 'path' in item}

        for source in ('filesystem', 'git'):
            with self.subTest(source=source):
                if source == 'git':
                    self.init_git()
                found = self.coverage()
                self.assertEqual((found['scope']['source'], found['scope']['files']), (source, 5))
                self.assertEqual(files(found), code)
                self.assertEqual(self.shown(found)[:3], [('unmanaged_file', path) for path in sorted(code)],
                                 'files by path, before the Nodes')
        self.app_file('src/query.sqlx', b'select 1\n')
        self.assertNotIn('src/query.sqlx', files(), 'an unrecognised file is not code')
        self.app_file('db/schema.sqlx', b'select 1\n')
        self.register([binding('n_arc_008')], path='db/schema.sqlx', suffix='schema')
        self.assertEqual(files()['src/query.sqlx'], 'asset', 'unless a registered Artifact has its extension')
        (self.project.parent / 'src/query.sqlx').unlink()
        self.git('add', 'src/helper.py')
        (self.project.parent / 'src/helper.py').unlink()
        self.assertEqual(sorted(files()), ['packages/api/src/index.ts', 'tests/test_helper.py'],
                         'a file Git still lists but that is gone from disk is not there to register')
        self.configure('ignore', ignore=['design/**', 'packages/**'])  # a set list replaces the default one
        self.assertEqual(sorted(files()), ['tests/test_helper.py'])
        self.configure('ignore_default', ignore=None)
        for roots, expected in ((['src'], []), (['packages/*/src'], ['packages/api/src/index.ts']),
                                (['tests/', './packages'], ['packages/api/src/index.ts', 'tests/test_helper.py'])):
            with self.subTest(roots=roots):
                self.manage('roots_' + str(len(roots[0])), roots=roots)
                found = self.coverage()
                self.assertEqual((sorted(files(found)), found['scope']['roots']), (expected, roots))
                self.assertEqual([key for kind, key in self.shown(found) if kind != 'unmanaged_file'], ['UX-005'],
                                 'Node coverage is the whole project, whatever the roots')

    def test_a_root_that_matches_no_file_is_named_in_the_scope_and_the_text(self):
        """A root is matched by case, so a mistyped or wrongly cased one checks no file and would pass in silence:
        `scope.emptyRoots` names it and the text says so. It is a remark, not an item: counts and the gate stay."""
        self.manage()
        whole = open_items(self.project)
        self.assertEqual(whole['categories']['coverage']['scope']['emptyRoots'], [])
        self.assertNotIn('no file is under managed root', open_items_text(whole))
        self.app_file('src/helper.py', b'def helper(): ...\n')
        self.manage('typo', roots=['SRC', 'src', 'lib/', './pkgs/*/src'])
        report = open_items(self.project)
        found = report['categories']['coverage']
        self.assertEqual((found['scope']['roots'], found['scope']['emptyRoots']),
                         (['SRC', 'src', 'lib/', './pkgs/*/src'], ['SRC', 'lib/', './pkgs/*/src']))
        self.assertIn('\n  no file is under managed root(s) SRC, lib/, ./pkgs/*/src: nothing there is checked '
                      '(roots match by case; fix implementation.managed.roots if a folder was meant)\n',
                      open_items_text(report))
        self.assertEqual([path for _, path in self.shown(found)[:1]], ['src/helper.py'], 'the root that matches is checked')
        self.manage('none', roots=['SRC'])
        report = open_items(self.project)
        self.assertEqual((report['categories']['coverage']['scope']['emptyRoots'], report['categories']['coverage']['scope']['files'],
                          [kind for kind, _ in self.shown(report['categories']['coverage']) if kind == 'unmanaged_file']),
                         (['SRC'], 0, []))
        self.assertEqual(gate(report, ['coverage'])['status'], 'failed' if report['counts']['coverage'] else 'passed',
                         'no exit code of its own')

    def test_under_lite_findings_a_coverage_item_is_a_warning_that_still_counts(self):
        """implementation.findings: warn (init --preset lite) shows each item as a warning; its rule is an error
        (`ruleSeverity`), so open-items counts it and the gate fails on it."""
        self.configure('lite', findings='warn')
        self.manage()
        self.app_file('src/helper.py', b'def helper(): ...\n')
        report = open_items(self.project)
        found = report['categories']['coverage']
        self.assertEqual([(item['kind'], item['severity'], item['ruleSeverity']) for item in found['items']],
                         [('unmanaged_file', 'warning', 'error'), ('node_without_code', 'warning', 'error'),
                          ('node_without_code', 'warning', 'error')])
        self.assertEqual((report['counts']['coverage'], gate(report, ['coverage'])['status']), (3, 'failed'))

    def test_reading_coverage_writes_nothing_and_no_drift_leaves_it_not_checked(self):
        self.init_git()
        self.git_commit()
        self.manage()
        self.app_file('src/helper.py', b'def helper(): ...\n')
        app = self.project.parent
        before = tree_state(app)
        self.assertEqual(run_cli(self.project, '--fail-on', 'coverage', '--format', 'json').returncode, 1)
        from inspan.report.renderer import render_report
        body = render_report(self.project)['content']
        self.assertIn('Managed code files and Nodes without a confirmed link', body)
        self.assertRegex(body, rf'`inspan drift --suggest-out {REGISTER}`')
        self.assertIn('| unmanaged\\_file |', body)
        self.assertEqual(tree_state(app), before)
        with project_access(self.project, mode='read') as root:
            from inspan.core.apply_engine import check_documents
            query = check_documents(read_snapshot(root))[0]
            off = open_items_module.open_items_from(root, query, implementation=False)
        self.assertEqual((off['categories']['coverage']['status'], off['categories']['coverage']['reason'],
                          off['counts']['coverage']), ('not_checked', 'DISABLED', None), 'no file list was read')


class OpenItemsPayloadTests(GuiCase):
    def test_activity_history_stays_out_of_work_and_important_previews_remain_visible(self):
        report = open_items(self.project, project_arg=str(self.ctx.app))
        decisions = [{'decisionId': f'decision_{i}', 'kind': 'approval' if i == 0 else 'observation',
                      'decidedBy': 'ai:codex', 'state': 'standing', 'owner': 'human',
                      'notificationPriority': 'attention' if i == 0 else 'routine',
                      'reason': 'A checked reason ' * 100, 'important': i == 0,
                      'importantChanges': [{'key': 'DOM-001', 'path': '/content/minimum', 'value': 100000, 'newValue': 120000}] if i == 0 else [],
                      'details': self.ctx.cli('decisions', '--format', 'text'),
                      'next': self.ctx.cli('decisions', 'ack', '--through', f'decision_{i}', '--by', '<your name>')}
                     for i in range(15)]
        report['categories']['decisions'] = {'status': 'checked', 'items': decisions}
        report['notifications'] = {'status': 'checked', 'total': 15, 'attention': 1, 'routine': 14,
                                   'byKind': {'approval': 1, 'observation': 14}, 'byState': {'standing': 15}}
        before = tree_state(self.project)
        with patch.object(gui_api, 'open_items', return_value=report):
            payload = gui_api.open_items_payload(self.ctx)
            history = gui_api.open_items_payload(self.ctx, 'human', '0', 'decisions')['result']['work']['human']
        result = payload['result']
        self.assertFalse(any(row['category'] == 'decisions' for group in result['work'].values() for row in group['rows']))
        self.assertEqual(result['notifications'], report['notifications'])
        preview = result['notificationItems']['rows']
        self.assertEqual(len(preview), 1)
        self.assertTrue(preview[0]['important'])
        self.assertIn('100000', preview[0]['importantChangesPreview'])
        self.assertIn('120000', preview[0]['importantChangesPreview'])
        self.assertEqual(preview[0]['importantChangesPreview'], 'DOM-001 /content/minimum: 100000 → 120000')
        self.assertLessEqual(len(preview[0]['reasonPreview']), 300)
        self.assertEqual(preview[0]['command'], self.ctx.cli('decisions', '--format', 'text'))
        self.assertEqual(history['listed'], 15)
        self.assertEqual([row['decisionId'] for row in history['rows']], [row['decisionId'] for row in decisions])
        self.assertLessEqual(len(gui_api.json_body(payload)), gui_api.WORK_BYTES)
        self.assertEqual(tree_state(self.project), before)

    def test_the_gui_route_answers_the_cli_report_in_two_groups_with_project_commands(self):
        self.retitle('n_dom_002', 'Domain rename', 'one')  # committed changes with impact candidates: judgements
        self.retitle('n_prd_003', 'Product rename', 'two')
        set_approval(self.project, defaultMode='strict')  # judgements are the person's
        payload = gui_api.open_items_payload(self.ctx)
        report = open_items(self.project, project_arg=str(self.ctx.app))
        result = payload['result']
        self.assertEqual({key: value for key, value in result.items() if key not in ('categories', 'work', 'notificationItems')},
                         {key: value for key, value in report.items() if key != 'categories'}, 'counts, owners, scope: the report\'s')
        self.assertEqual(result['categories'], {name: {key: value for key, value in category.items() if key not in ('items', 'next')}
                                                for name, category in report['categories'].items()}, 'each category without its items')
        self.assertGreater(report['owners']['human'], 0)
        for who in ('human', 'ai'):
            found = open_items_module.work(report, who)
            group = result['work'][who]
            self.assertEqual((group['total'], group['offset']), (len(found), 0))
            self.assertEqual(group['total'], report['owners'][who])
            self.assertEqual(group['rows'], [gui_api.work_row(*entry) for entry in found[:gui_api.WORK_ROWS]])
            for row in group['rows']:
                self.assertNotIn('next', row)
                self.assertNotIn('record', row)
                self.assertEqual('command' in row, who == 'human', 'a judgement copies its command; the AI is handed a request')
        row = result['work']['human']['rows'][0]
        self.assertEqual(row['category'], 'unreviewed')
        item = next(i for i in report['categories']['unreviewed']['items'] if (i['changeSetId'], i['nodeId']) == (row['changeSetId'], row['nodeId']))
        self.assertEqual(row['command'], item['record'], 'an impact review copies its one-line record')
        self.assertTrue(row['command'].endswith(f"--project {shlex.quote(str(self.ctx.app))}"))
        self.assertEqual(payload['gui']['cli'], self.ctx.cli('open-items'))
        self.assertEqual(payload['gui']['failOnAny'], self.ctx.cli('open-items', '--fail-on', 'any'))
        self.assertNotIn('unavailable', payload['gui'])

    def test_the_coverage_of_a_managed_project_is_the_ai_s_work_and_off_is_not_left_unchecked(self):
        """Home's "for the AI" group carries coverage with no change of the route: the items are `ai` items. Outside
        a managed project the category is off with a count of 0, which the card does not show as not checked."""
        result = gui_api.open_items_payload(self.ctx)['result']
        self.assertEqual((result['categories']['coverage'], result['counts']['coverage']), ({'status': 'off'}, 0))
        config = ModelQuery(self.project).config
        self.commit_ops([{'opId': 'op_manage', 'action': 'update_config', 'expectedRevision': config['revision'],
                          'basis': 'user_explicit', 'reason': 'Managed from the start',
                          'changes': [{'op': 'add', 'path': '/implementation', 'value': {'managed': {'roots': ['.']}}}]}],
                        'managed')
        self.app_file('src/helper.py', b'def helper(): ...\n')
        result = gui_api.open_items_payload(self.ctx)['result']
        self.assertEqual((result['categories']['coverage']['status'], result['categories']['coverage']['scope']['source'],
                          result['counts']['coverage']), ('checked', 'filesystem', 3))
        rows = [row for row in result['work']['ai']['rows'] if row['category'] == 'coverage']
        self.assertEqual([(row['kind'], row.get('path') or row['key']) for row in rows],
                         [('unmanaged_file', 'src/helper.py'), ('node_without_code', 'UX-005'), ('node_without_code', 'ARC-008')])
        self.assertEqual([row for row in result['work']['human']['rows'] if row['category'] == 'coverage'], [])
        for row in rows:
            self.assertNotIn('command', row, 'the AI is handed a request, not a command')
            self.assertNotIn('next', row)

    def test_a_group_is_paged_with_who_and_offset(self):
        for number, name in enumerate(('n_dom_002', 'n_prd_003', 'n_ux_005')):
            self.retitle(name, f'{name} renamed', f'rename{number}')
        set_approval(self.project, defaultMode='strict')
        report = open_items(self.project, project_arg=str(self.ctx.app))
        found = open_items_module.work(report, 'human')
        self.assertGreater(len(found), 2)
        with patch.object(gui_api, 'WORK_PAGE', 2):
            first = gui_api.open_items_payload(self.ctx, 'human')['result']['work']
            later = gui_api.open_items_payload(self.ctx, 'human', '2')['result']['work']
        self.assertEqual(list(first), ['human'], 'the one group asked for')
        self.assertEqual(first['human']['rows'], [gui_api.work_row(*entry) for entry in found[:2]])
        self.assertEqual((later['human']['offset'], later['human']['total']), (2, len(found)))
        self.assertEqual(later['human']['rows'], [gui_api.work_row(*entry) for entry in found[2:4]])
        for who, offset, message in (('someone', None, 'who must be one of: human, ai'), (None, '3', 'offset needs who'),
                                     ('ai', '-1', 'offset must be an integer')):
            with self.subTest(who=who, offset=offset), self.assertRaises(ValueError) as caught:
                gui_api.open_items_payload(self.ctx, who, offset)
            self.assertIn(message, str(caught.exception))

    def test_the_answer_is_held_to_its_bytes_and_the_rows_left_out_come_on_the_next_page(self):
        for number, name in enumerate(('n_dom_002', 'n_prd_003', 'n_ux_005')):
            self.retitle(name, f'{name} renamed', f'rename{number}')
        set_approval(self.project, defaultMode='strict')
        found = open_items_module.work(open_items(self.project, project_arg=str(self.ctx.app)), 'human')
        self.assertGreater(len(found), 2)
        whole = gui_api.json_body(gui_api.open_items_payload(self.ctx, 'human'))
        self.assertLess(len(whole), gui_api.WORK_BYTES, 'a small project fits whole')
        one_row = len(gui_api.json_body(gui_api.work_row(*found[0])))
        with patch.object(gui_api, 'WORK_BYTES', len(whole) - one_row):
            cut = gui_api.open_items_payload(self.ctx, 'human')
            self.assertLessEqual(len(gui_api.json_body(cut)), gui_api.WORK_BYTES)
            rows = cut['result']['work']['human']['rows']
            self.assertEqual(rows, [gui_api.work_row(*entry) for entry in found[:len(rows)]], 'the first rows, in order')
            self.assertLess(len(rows), len(found))
            self.assertEqual(cut['result']['work']['human']['total'], len(found), 'the total still counts every row')
            later = gui_api.open_items_payload(self.ctx, 'human', str(len(rows)))['result']['work']['human']['rows']
            self.assertEqual(later[0], gui_api.work_row(*found[len(rows)]), 'the next page starts at the first row left out')
        with patch.object(gui_api, 'WORK_BYTES', 10):
            self.assertEqual(len(gui_api.open_items_payload(self.ctx, 'human')['result']['work']['human']['rows']), 1,
                             'a group keeps one row, so a page always moves on')

    def test_who_resolves_an_item_is_decided_by_its_kind_and_the_approval_mode(self):
        owner = open_items_module.owner
        judged = (('unreviewed', {'state': 'unreviewed'}), ('stale', {'state': 'stale'}), ('edges', {}))
        for category, item in judged:
            with self.subTest(category=category):
                self.assertEqual(owner(category, item, 'strict'), 'human', 'strict: the person judges')
                self.assertEqual(owner(category, item, 'balanced'), 'ai', 'balanced: the AI judges, asking when unclear')
                self.assertEqual(owner(category, item, 'autonomous'), 'ai')
        for category, item in (('stale', {'state': 'current'}), ('stale', {'state': 'unreadable'}),
                               ('code', {'state': 'changed'}), ('implementation', {'kind': 'unregistered_change'}),
                               ('implementation', {'changeSetId': 'chg_x'})):
            with self.subTest(category=category, item=item):
                self.assertFalse(open_items_module.needs_judgement(category, item))
                for mode in ('strict', 'balanced', 'autonomous'):
                    self.assertEqual(owner(category, item, mode), 'ai', 'no judgement: always the AI\'s')
        mode = open_items_module.approval_mode
        policy = {'approval': {'defaultMode': 'balanced', 'layerModes': {'L0': 'strict', 'L4': 'autonomous'}}}
        self.assertEqual(mode(policy, ['L0']), 'strict')
        self.assertEqual(mode(policy, ['L4']), 'autonomous')
        self.assertEqual(mode(policy, ['L2']), 'balanced', 'a layer without an override takes defaultMode')
        self.assertEqual(mode(policy, ['L4', 'L0']), 'strict', 'the strictest layer')
        self.assertEqual(mode(policy, []), 'balanced', 'no Node left: defaultMode')
        report = open_items(self.project)
        self.assertEqual(sum(report['owners'].values()), report['counts']['total'])
        self.assertEqual(gate(report, list(CATEGORIES)), gate({**report, 'owners': None}, list(CATEGORIES)), 'the gate reads no owner')

    def test_only_the_report_reads_open_items_and_the_overview_does_not(self):
        """The Overview tab (GET /api/overview) never shows open items, so it never reads them: its figures, cost and
        warnings are those without them. The report, and the GUI's currency of a saved report, read them."""
        self.retitle('n_dom_002', 'Domain rename')  # a committed change with impact candidates
        with patch.object(design_overview, 'open_items_from', side_effect=AssertionError('the Overview read open items')):
            page = gui_overview.overview_payload(self.ctx, gui_overview.OverviewCache())['result']
            with project_access(self.project, mode='read') as root:
                plain = design_overview.collect(root, read_snapshot(root))
        self.assertNotIn('openItems', plain)
        self.assertFalse([w for w in page.get('warnings', []) if 'open items' in w])
        data, _ = gui_overview.OverviewCache().get(self.ctx, design_overview.options(), with_open_items=True)
        self.assertEqual(data['openItems'], open_items(self.project), 'the report section is the CLI report of the same snapshot')
        with project_access(self.project, mode='read') as root:
            self.assertEqual(design_overview.collect(root, read_snapshot(root), with_open_items=True), data)

    def test_an_invalid_model_is_unavailable_not_an_error(self):
        edge = self.project / 'model/edges/e_001.json'
        data = json.loads(edge.read_text(encoding='utf-8'))
        data['to'] = 'n_missing'
        edge.write_text(json.dumps(data), encoding='utf-8')
        payload = gui_api.open_items_payload(self.ctx)
        self.assertIsNone(payload['result'])
        self.assertEqual(payload['gui']['unavailable']['code'], 'INVALID_MODEL')

    def test_a_new_review_record_moves_the_records_signature(self):
        change = self.retitle('n_dom_002', 'Domain rename')
        first = gui_api.records_signature(self.project)
        request = prepare_impact_review(self.project, change, 'n_prd_003')
        request['assessment'] = assessment()
        record_impact_review(self.project, request)
        second = gui_api.records_signature(self.project)
        self.assertNotEqual(first, second)
        request = prepare_impact_review(self.project, change, 'n_prd_003')
        request['assessment'] = assessment('review_required')
        record_impact_review(self.project, request)
        self.assertNotEqual(gui_api.records_signature(self.project), second, 'a second record of the same candidate')


if __name__ == '__main__':
    unittest.main()


from test_ai_decides import turn_ai_decides  # noqa: E402
from test_finish import FinishFixture  # noqa: E402


class PendingRequestTests(FinishFixture):
    """A change prepared and left waiting (change exit 4) is an open item until it is applied: the person's apply line,
    or under AI decision mode the AI's decide and apply lines."""

    def principle(self, name, title):
        path = self.directory / 'design' / f'{name}.proposal.json'
        path.write_bytes(json.dumps({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_{name}', 'status': 'ready',
            'summary': 'Synthetic pending fixture', 'questions': [],
            'operations': [self.node(name, 'L0', 'principle', title)]}).encode())
        return json.loads(self.execute('change', path, '--format', 'json', code=4).stdout)

    def pending(self):
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        return report, report['categories']['pending']

    def test_a_waiting_request_is_listed_until_it_is_applied(self):
        self.assertEqual(self.pending()[1], {'status': 'off', 'items': []})
        waiting = self.principle('local', 'Keep data local')
        report, category = self.pending()
        [item] = category['items']
        self.assertEqual((item['path'], item['changeSetId'], item['state'], item['owner']),
                         ('design/local.prepared.json', waiting['changeSetId'], 'approval_required', 'human'))
        self.assertEqual(item['next'], 'inspan apply design/local.prepared.json --approve --approval '
                                       'design/local.approval.json')
        self.assertNotIn('aiDecision', item)
        self.assertEqual(report['counts']['pending'], 1)
        text = self.execute('open-items', '--category', 'pending').stdout
        self.assertIn('Prepared changes nobody applied: 1', text)
        self.assertIn('design/local.prepared.json', text)
        # Neither gate waits on it; `--fail-on pending` does.
        self.execute('open-items', '--fail-on', 'pending', code=1)
        gates = json.loads(self.execute('open-items', '--summary', '--format', 'json').stdout)['gates']
        self.assertNotIn('pending', gates['loop']['failed'] + gates['merge']['failed'])
        # A person's approval next to it: the AI applies it, then it is gone.
        prepared = json.loads((self.directory / 'design' / 'local.prepared.json').read_bytes())
        (self.directory / 'design' / 'local.approval.json').write_bytes(json.dumps({
            'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-only-synthetic-human',
            'approvedAt': '2026-11-12T12:00:00Z'}).encode())
        [item] = self.pending()[1]['items']
        self.assertEqual((item['state'], item['owner']), ('approved', 'ai'))
        self.assertEqual(item['next'], 'inspan apply design/local.prepared.json --approval design/local.approval.json')
        self.execute(*shlex.split(item['next'])[1:])
        self.assertEqual(self.pending()[1]['status'], 'off')

    def test_a_rejected_or_edited_request_is_not_listed(self):
        self.principle('local', 'Keep data local')
        prepared = json.loads((self.directory / 'design' / 'local.prepared.json').read_bytes())
        (self.directory / 'design' / 'local.approval.json').write_bytes(json.dumps({
            'status': 'rejected', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-only-synthetic-human',
            'approvedAt': '2026-11-12T12:00:00Z', 'reason': 'Not now'}).encode())
        self.assertEqual(self.pending()[1]['status'], 'off')
        # A request edited after prepare no longer matches its requestHash: apply refuses it, the list leaves it out.
        self.principle('private', 'Keep data private')
        path = self.directory / 'design' / 'private.prepared.json'
        edited = json.loads(path.read_bytes())
        edited['changeSet']['trigger']['reason'] = 'Edited by hand'
        path.write_bytes(json.dumps(edited).encode())
        self.assertEqual(self.pending()[1]['status'], 'off')

    def test_under_ai_decision_mode_the_ai_decides_and_applies_it(self):
        turn_ai_decides(self.store, 'on')
        waiting = self.principle('local', 'Keep data local')
        [item] = self.pending()[1]['items']
        self.assertEqual((item['owner'], item['aiDecision'], item['state']), ('ai', True, 'approval_required'))
        self.assertEqual(item['decideArgv'][:5], ['inspan', 'approve', 'design/local.prepared.json', '--ai', 'ai:<name>'])
        self.assertEqual(item['applyArgv'], ['inspan', 'apply', 'design/local.prepared.json', '--approval',
                                             'design/local.approval.json'])
        self.assertEqual(item['decideArgv'][-2:], ['--out', 'design/local.approval.json'])
        text = self.execute('open-items', '--category', 'pending').stdout
        self.assertIn('(the AI decides: AI decision mode)', text)
        self.assertIn('    then apply: inspan apply design/local.prepared.json', text)
        argv = list(item['decideArgv'][1:])
        argv[argv.index('ai:<name>')] = 'claude'
        argv[argv.index('--reason'):argv.index('--out')] = ['--reason', 'The person asked for it', '--evidence',
                                                           'ticket', 'asks to keep data local']
        self.execute(*argv)
        self.execute(*item['applyArgv'][1:])
        self.assertEqual(self.pending()[1]['status'], 'off')
        self.assertTrue((self.store / 'changes' / f"{waiting['changeSetId']}.json").exists())


class StalePendingTests(FinishFixture):
    """A waiting request whose base moved is not dropped: it is `stale` (prepare it again from its Proposal), or
    `superseded` when Core can tell another ChangeSet already wrote its values."""

    principle = PendingRequestTests.principle
    pending = PendingRequestTests.pending

    def approve_apply(self, name):
        prepared = json.loads((self.directory / 'design' / f'{name}.prepared.json').read_bytes())
        (self.directory / 'design' / f'{name}.approval.json').write_bytes(json.dumps({
            'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-only-synthetic-human',
            'approvedAt': '2026-11-12T12:00:00Z'}).encode())
        self.execute('apply', f'design/{name}.prepared.json', '--approval', f'design/{name}.approval.json')

    def principle_node(self):
        self.principle('local', 'Keep data local')
        self.approve_apply('local')
        [found] = json.loads(self.execute('search', 'Keep data local').stdout)
        return json.loads(self.execute('get', found['id']).stdout)

    def update(self, name, node, text):
        path = self.directory / 'design' / f'{name}.proposal.json'
        path.write_bytes(json.dumps({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_{name}', 'status': 'ready',
            'summary': 'Synthetic pending fixture', 'questions': [], 'operations': [{
                'opId': 'op_' + name, 'action': 'update_node', 'nodeId': node['id'], 'expectedRevision':
                node['revision'], 'basis': 'user_explicit', 'reason': 'Synthetic update',
                'changes': [{'op': 'replace', 'path': '/content/description', 'value': text}]}]}).encode())
        return json.loads(self.execute('change', path, '--format', 'json', code=4).stdout)

    def test_a_request_whose_base_moved_is_stale_with_its_re_prepare_line(self):
        node = self.principle_node()
        waiting = self.update('wider', node, 'Keep all data local')
        self.update('other', node, 'Keep user data local')
        self.approve_apply('other')
        [item] = self.pending()[1]['items']
        self.assertEqual((item['changeSetId'], item['state'], item['owner'], item['aiDecidable']),
                         (waiting['changeSetId'], 'stale', 'ai', False))
        self.assertEqual(item['next'], 'inspan change design/wider.proposal.json --replace')
        self.assertTrue(item['staleReason'].startswith('PRECONDITION_CONFLICT: '), item['staleReason'])
        text = self.execute('open-items', '--category', 'pending').stdout
        self.assertIn('[stale: PRECONDITION_CONFLICT', text)
        self.assertIn('prepare it again from its Proposal', text)
        # The session-start bundle lists it too.
        bundle = json.loads(self.execute('context', '--format', 'json').stdout)
        self.assertEqual([entry['state'] for entry in bundle['pending']], ['stale'])

    def test_a_request_another_change_already_wrote_is_superseded(self):
        node = self.principle_node()
        waiting = self.update('first', node, 'Keep all data local')
        self.update('second', node, 'Keep all data local')
        self.approve_apply('second')
        [item] = self.pending()[1]['items']
        self.assertEqual((item['changeSetId'], item['state'], item['owner']),
                         (waiting['changeSetId'], 'superseded', 'ai'))
        self.assertEqual(item['next'], f"inspan log --entity node --target {node['id']}")
        self.assertNotIn('staleReason', item)


class SummaryTests(FinishFixture):
    def test_summary_counts_gates_and_one_line_items(self):
        result = self.execute('open-items', '--summary', '--format', 'json')
        summary = json.loads(result.stdout)
        full = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertEqual(summary['kind'], 'open_items_summary')
        self.assertEqual((summary['total'], summary['digest'], summary['owners']),
                         (full['counts']['total'], full['digest'], full['owners']))
        self.assertEqual(summary['counts'], {name: n for name, n in full['counts'].items() if name != 'total' and n != 0})
        self.assertEqual(set(summary['gates']), {'loop', 'merge', 'scan'})
        self.assertNotIn('itemKeys', summary)
        self.assertLessEqual(len(summary['first']), open_items_module.SUMMARY_ITEMS)
        self.assertEqual(summary['more'], full['counts']['total'] - len(summary['first']))
        # The first item of each category shows before a second one of another.
        categories = [row['category'] for row in summary['first']]
        listed = [name for name in CATEGORIES if full['counts'][name]]
        self.assertEqual(set(categories), set(listed[:open_items_module.SUMMARY_ITEMS]))
        text = self.execute('open-items', '--summary').stdout
        self.assertTrue(text.startswith(f"Open items: {full['counts']['total']} ("), text)
        self.assertIn('Gates: loop ', text)
        self.assertLessEqual(len(text.splitlines()), open_items_module.SUMMARY_ITEMS + 4)
        failed = self.execute('open-items', '--summary', '--fail-on', 'any', code=1).stdout
        self.assertIn('Gate --fail-on ', failed)
        error = json.loads(self.execute('open-items', '--summary', '--details', code=2).stderr)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
