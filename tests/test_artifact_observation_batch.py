"""Observation batches: many baselines under one read of the design, each still its own record."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import subprocess
import unittest

from test_artifact_model import binding
from test_artifact_observation import ObservationCase
from test_cli import CLI
from test_impact_review import assessment
from inspan.core.artifact_observation import ArtifactObservationError, get_artifact_status, record_artifact_observations
from inspan.core.query import ModelQuery
from inspan.code.drift import drift_report
from inspan.core.impact_review import prepare_impact_review, record_impact_review


class ObservationBatchTests(ObservationCase):
    def setUp(self):
        super().setUp()  # src/app.py registered as self.aid
        self.app_file('src/lib/util.py', b'def util(): ...\n')
        self.util, _, _ = self.register([binding()], path='src/lib/util.py', suffix='util')
        self.app_file('docs/readme.md', b'# readme\n')
        self.docs, _, _ = self.register([binding()], path='docs/readme.md', suffix='docs')

    def states(self):
        return {aid: get_artifact_status(self.project, aid)['state'] for aid in (self.aid, self.util, self.docs)}

    def test_baseline_of_every_unobserved_file_in_one_call(self):
        self.observe()  # src/app.py is current and is left alone
        receipt = record_artifact_observations(self.project, states=['unobserved'], outside=None)
        self.assertEqual((receipt['kind'], receipt['status'], receipt['validationAuthority']),
                         ('artifact_observation_batch_receipt', 'recorded', 'bytes_only'))
        self.assertEqual(sorted(r['artifactId'] for r in receipt['results']), sorted([self.util, self.docs]))
        self.assertEqual(receipt['counts'], {'recorded': 2, 'current': 0, 'error': 0, 'skipped': 0})
        self.assertEqual(set(self.states().values()), {'current'})
        self.assertNotIn('folded', drift_report(self.project))
        again = record_artifact_observations(self.project, states=['unobserved'], outside=None)
        self.assertEqual((again['status'], again['results']), ('recorded', []), 'nothing is left to record')

    def test_paths_ids_and_states_select_and_unreadable_files_are_skipped(self):
        by_path = record_artifact_observations(self.project, paths=['src/**'], outside=None)
        self.assertEqual(sorted(r['artifactId'] for r in by_path['results']), sorted([self.aid, self.util]))
        self.assertEqual(self.states()[self.docs], 'unobserved')
        named = record_artifact_observations(self.project, [self.docs, self.docs], outside=None)
        self.assertEqual([(r['artifactId'], r['status']) for r in named['results']], [(self.docs, 'recorded')])
        current = record_artifact_observations(self.project, [self.util], outside=None)
        self.assertEqual([(r['artifactId'], r['status']) for r in current['results']], [(self.util, 'current')])
        (self.project.parent / 'docs/readme.md').unlink()
        self.file.write_bytes(b'edited after the baseline\n')
        changed = record_artifact_observations(self.project, states=['changed'], outside=None)
        self.assertEqual([r['artifactId'] for r in changed['results']], [self.aid])
        self.assertEqual([(s['artifactId'], s['state']) for s in changed['skipped']], [(self.docs, 'missing')])
        for bad, code in (({}, 'INVALID_OBSERVATION'), ({'states': ['current']}, 'INVALID_OBSERVATION'),
                          ({'paths': ['/abs/**']}, 'INVALID_OBSERVATION'),
                          ({'artifact_ids': ['a_unknown_file']}, 'MISSING_ARTIFACT')):
            with self.assertRaises(ArtifactObservationError) as caught:
                record_artifact_observations(self.project, **bad, outside=None)
            self.assertEqual(caught.exception.code, code, bad)

    def test_one_unreadable_history_is_skipped_and_the_rest_of_the_batch_is_recorded(self):
        record_artifact_observations(self.project, states=['unobserved'], outside=None)
        broken, = (self.project / f'artifact-observations/{self.util}').glob('*.json')
        broken.write_text('{"x": 1}', encoding='utf-8')
        self.file.write_bytes(b'edited after the baseline\n')
        receipt = record_artifact_observations(self.project, states=['changed'], outside=None)
        self.assertEqual([(r['artifactId'], r['status']) for r in receipt['results']], [(self.aid, 'recorded')])
        skipped, = receipt['skipped']
        self.assertEqual((skipped['artifactId'], skipped['path'], skipped['state']),
                         (self.util, 'src/lib/util.py', 'unreadable_history'))
        self.assertTrue(skipped['reason'].startswith('INVALID_OBSERVATION: '), skipped['reason'])
        self.file.write_bytes(b'edited again\n')
        with self.assertRaises(ArtifactObservationError) as caught:  # a named ID still fails, naming the Artifact
            record_artifact_observations(self.project, [self.util, self.aid], outside=None)
        self.assertEqual(caught.exception.code, 'INVALID_OBSERVATION')
        self.assertIn(f'{self.util} (src/lib/util.py): ', str(caught.exception))
        self.assertEqual(get_artifact_status(self.project, self.aid)['state'], 'changed', 'a refused batch records nothing')

    def test_cli_records_one_file_or_a_batch(self):
        run = lambda *args: subprocess.run([*CLI, 'artifact-observation', *args, '--project', str(self.project)],
                                           capture_output=True, text=True, encoding='utf-8', timeout=60)
        single = json.loads(run('record', self.aid).stdout)
        self.assertEqual((single['status'], single['record']['request']['artifactId']), ('recorded', self.aid),
                         'one ID without a filter records that file')
        batch = run('record', self.aid, self.util)
        self.assertEqual(batch.returncode, 0, batch.stderr)
        self.assertEqual(json.loads(batch.stdout)['counts'], {'recorded': 1, 'current': 1, 'error': 0, 'skipped': 0})
        filtered = json.loads(run('record', '--state', 'unobserved').stdout)
        self.assertEqual([r['artifactId'] for r in filtered['results']], [self.docs])
        self.assertEqual(run('record').returncode, 2, 'nothing selected is an input error')

    def design_change(self):
        """Every file current, then a rule change only src/app.py and src/lib/util.py depend on; util is edited."""
        record_artifact_observations(self.project, states=['unobserved'], outside=None)
        node = ModelQuery(self.project).get_node('n_dom_002')
        change, _, _ = self.commit_ops([{
            'opId': 'op_edit_node', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Change design',
            'nodeId': 'n_dom_002', 'expectedRevision': node['revision'],
            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Changed rule'}]}], 'rule_edit')
        (self.project.parent / 'src/lib/util.py').write_bytes(b'def util(): edited\n')
        return change['id']

    def test_a_design_only_file_needs_a_review_or_reason_and_the_rest_are_recorded(self):
        self.design_change()
        receipt = record_artifact_observations(self.project, paths=['src/**'], outside=None)
        self.assertEqual(receipt['status'], 'partial')
        failed, = [r for r in receipt['results'] if r['status'] == 'error']
        self.assertEqual((failed['artifactId'], failed['error']['code']), (self.aid, 'DESIGN_CHANGE_UNACKNOWLEDGED'))
        self.assertEqual(get_artifact_status(self.project, self.util)['state'], 'current', 'the edited file needs none')
        again = record_artifact_observations(self.project, paths=['src/**'], reason='The rule title is not used by this code', outside=None)
        self.assertEqual((again['status'], again['counts']), ('recorded', {'recorded': 1, 'current': 0, 'error': 0, 'skipped': 0}))
        record = get_artifact_status(self.project, self.aid)['latestRecord']
        self.assertEqual(record['designChange'], {'reason': 'The rule title is not used by this code'})

    def test_a_batch_review_is_checked_once_and_stored_on_every_file_it_records(self):
        chg = self.design_change()
        self.app_file('src/ui.py', b'def ui(): ...\n')
        ui, _, _ = self.register([binding('n_ux_005')], path='src/ui.py', suffix='ui_file')
        request = prepare_impact_review(self.project, chg, 'n_prd_003')
        request['assessment'] = assessment()
        review = record_impact_review(self.project, request)['record']
        with self.assertRaises(ArtifactObservationError) as caught:  # an unknown review refuses the whole batch
            record_artifact_observations(self.project, [self.aid, ui], impact_review='ir_' + 'f' * 32, outside=None)
        self.assertEqual(caught.exception.code, 'UNKNOWN_IMPACT_REVIEW')
        with self.assertRaises(ArtifactObservationError) as caught:
            record_artifact_observations(self.project, [self.aid, ui], impact_review=review['id'], reason='both', outside=None)
        self.assertEqual(caught.exception.code, 'INVALID_OBSERVATION')
        receipt = record_artifact_observations(self.project, [self.aid, ui], impact_review=review['id'], outside=None)
        self.assertEqual([r['status'] for r in receipt['results']], ['recorded', 'recorded'])
        for aid in (self.aid, ui):
            self.assertEqual(get_artifact_status(self.project, aid)['latestRecord']['designChange']['impactReview']['id'],
                             review['id'])

    def test_a_cited_review_is_checked_only_when_a_file_is_to_be_recorded(self):
        self.design_change()
        unknown = 'ir_' + 'f' * 32
        record_artifact_observations(self.project, [self.util], outside=None)
        self.assertEqual(record_artifact_observations(self.project, [self.aid], reason='Checked the rule', outside=None)['status'],
                         'recorded')
        self.assertEqual(record_artifact_observations(self.project, [self.aid], impact_review=unknown, outside=None)['counts'],
                         {'recorded': 0, 'current': 1, 'error': 0, 'skipped': 0}, 'a current file: nothing to justify')
        self.file.write_bytes(b'edited after the review\n')
        with self.assertRaises(ArtifactObservationError) as caught:
            record_artifact_observations(self.project, [self.aid], impact_review=unknown, outside=None)
        self.assertEqual(caught.exception.code, 'UNKNOWN_IMPACT_REVIEW')

    def test_cli_record_takes_an_impact_review_or_a_reason(self):
        chg = self.design_change()
        run = lambda *args: subprocess.run([*CLI, 'artifact-observation', *args, '--project', str(self.project)],
                                           capture_output=True, text=True, encoding='utf-8', timeout=60)
        refused = run('record', self.aid)
        self.assertEqual((refused.returncode, json.loads(refused.stderr)['error']['code']), (2, 'DESIGN_CHANGE_UNACKNOWLEDGED'))
        self.assertEqual(run('record', self.aid, '--impact-review', 'ir_' + 'a' * 32, '--reason', 'x').returncode, 64,
                         'the two flags are exclusive')
        unknown = run('record', self.aid, '--impact-review', 'ir_' + 'a' * 32)
        self.assertEqual((unknown.returncode, json.loads(unknown.stderr)['error']['code']), (2, 'UNKNOWN_IMPACT_REVIEW'))
        failed = run('record', self.aid, self.docs)
        self.assertEqual((failed.returncode, json.loads(failed.stdout)['status']), (1, 'failed'),
                         'a batch that recorded none of the files it selected exits 1')
        request = prepare_impact_review(self.project, chg, 'n_prd_003')
        request['assessment'] = assessment()
        review = record_impact_review(self.project, request)['record']
        recorded = run('record', self.aid, '--impact-review', review['id'])
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.assertEqual(json.loads(recorded.stdout)['record']['designChange']['impactReview']['id'], review['id'])
        reasoned = run('record', '--path', 'src/lib/**', '--reason', 'Edited for the rule change')
        self.assertEqual(reasoned.returncode, 0, reasoned.stderr)
        self.assertEqual(get_artifact_status(self.project, self.util)['latestRecord']['designChange'],
                         {'reason': 'Edited for the rule change'})


if __name__ == '__main__':
    unittest.main()
