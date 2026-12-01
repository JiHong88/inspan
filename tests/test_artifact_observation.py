"""Observed bytes never imply approval or correctness; stale evidence fails closed."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from functools import partial
from copy import deepcopy
import os
import unittest
from unittest.mock import patch
from fs_support import symlink_or_skip

from test_artifact_model import ArtifactCase, binding, create_op
from test_impact_review import assessment
from inspan.core import artifact_observation as observe
from inspan.core.artifact_observation import (
    ArtifactObservationError, record_artifact_observation, get_artifact_status,
)
from inspan.core.apply_engine import prepare_apply, recover_transaction
from inspan.core.query import ModelQuery
from inspan.core.file_fingerprint import FingerprintError
from inspan.core.impact_review import ImpactReviewError, prepare_impact_review, record_impact_review, get_impact_reviews
from inspan.core.model_store import encode_json, project_access, RecoveryRequiredError, StoreError
from inspan.core.rollback import prepare_rollback


class ObservationCase(ArtifactCase):
    def setUp(self):
        super().setUp()
        self.file = self.app_file()
        self.aid, _, _ = self.register()

    def observe(self, **why):
        return record_artifact_observation(self.project, self.aid, **why, outside=None)['record']

    def status(self):
        return get_artifact_status(self.project, self.aid)

    def edit_node(self, node_id, suffix):
        op = {'opId': 'op_edit_node', 'action': 'update_node', 'basis': 'user_explicit',
              'reason': 'Change design', 'nodeId': node_id,
              'expectedRevision': ModelQuery(self.project).get_node(node_id)['revision'],
              'changes': [{'op': 'replace', 'path': '/title', 'value': 'Changed ' + suffix}]}
        self.commit_ops([op], suffix)

    def record_path(self, record):
        return self.project / f'artifact-observations/{self.aid}/{record["id"]}.json'


class ArtifactObservationTests(ObservationCase):
    def test_record_needs_the_write_gate(self):
        with project_access(self.project, mode='read'):
            with self.assertRaisesRegex(StoreError, 'cannot be upgraded'):
                record_artifact_observation(self.project, self.aid, outside=None)
        self.assertFalse((self.project / 'artifact-observations').exists())
        self.assertEqual(record_artifact_observation(self.project, self.aid, outside=None)['status'], 'recorded')

    def test_record_does_not_change_the_design_or_approve_or_verify(self):
        before = self.snapshot()
        self.assertEqual(self.status()['state'], 'unobserved')
        change = self.compile()
        prepared = prepare_apply(self.project, change)
        record = record_artifact_observation(self.project, self.aid, outside=None)['record']
        self.assertEqual(before, self.snapshot())
        # Compare the same plan: a fresh compilation has its own createdAt.
        self.assertEqual(prepared, prepare_apply(self.project, change))
        result = self.status()
        self.assertEqual(result['state'], 'current')
        self.assertEqual(result['validationAuthority'], 'bytes_only')
        self.assertEqual(result['latestRecord'], record)
        self.assertNotIn('original implementation', self.record_path(record).read_text())
        self.assertEqual(self.file.read_bytes(), b'original implementation\n')

    def test_same_mtime_size_different_content_and_returning_bytes(self):
        self.observe(); stat = self.file.stat()
        self.file.write_bytes(b'different implementation')
        os.utime(self.file, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual(self.status()['state'], 'changed')
        self.file.write_bytes(b'original implementation\n')
        self.assertEqual(self.status()['state'], 'current')

    def test_missing_unreadable_and_unsafe_file_are_not_current(self):
        self.observe(); self.file.unlink()
        self.assertEqual(self.status()['state'], 'missing')
        with self.assertRaises(FingerprintError): record_artifact_observation(self.project, self.aid, outside=None)
        self.file.mkdir()
        self.assertEqual(self.status()['state'], 'unreadable')
        self.file.rmdir()
        target = self.app_file('other.py')
        symlink_or_skip(self, self.file, target)
        self.assertEqual(self.status()['error']['code'], 'UNSAFE_FILE')

    def test_read_error_does_not_publish_an_observation(self):
        with patch.object(observe, 'fingerprint_file', side_effect=FingerprintError('FILE_UNREADABLE','denied')):
            with self.assertRaises(FingerprintError): record_artifact_observation(self.project, self.aid, outside=None)
            self.assertEqual(self.status()['state'], 'unreadable')
        self.assertFalse((self.project / 'artifact-observations').exists())

    def test_mapping_and_dependency_edits_invalidate_observation(self):
        self.observe()
        self.edit_node('n_dom_002', 'upstream')
        self.assertIn('design_context_changed', self.status()['staleReasons'])
        # The bytes and registration are unchanged: a new baseline names why (DesignChangeAcknowledgementTests).
        self.observe(reason='The renamed rule does not change what this file does')
        op = self.update_op(self.aid, [{'op':'replace','path':'/bindings/0/nodeId','value':'n_ux_005'}])
        self.commit_ops([op], 'rebind')
        self.assertIn('artifact_changed', self.status()['staleReasons'])

    def test_unrelated_branch_does_not_invalidate_file_evidence(self):
        self.observe()
        self.edit_node('n_ux_005', 'unrelated')
        self.assertEqual(self.status()['state'], 'current')

    def test_detached_dependency_no_longer_invalidates_new_observation(self):
        unlink = {'opId':'op_unlink','action':'unlink_nodes','edgeId':'e_001','expectedRevision':1,
                  'basis':'user_explicit','reason':'Product no longer depends on this rule'}
        self.commit_ops([unlink], 'detach')
        self.observe()
        self.edit_node('n_dom_002', 'old_dependency')
        self.assertEqual(self.status()['state'], 'current')

    def test_new_dependency_invalidates_without_changing_node_revision(self):
        self.observe()
        op = {'opId':'op_link','action':'link_nodes','from':'n_prd_003','to':'n_ux_005',
              'type':'depends_on','basis':'user_explicit','reason':'New dependency'}
        self.commit_ops([op], 'attach')
        self.assertIn('design_context_changed', self.status()['staleReasons'])

    def test_deleted_registration_keeps_observations_and_source(self):
        record = self.observe(); before = self.record_path(record).read_bytes()
        self.commit_ops([self.delete_op(self.aid)], 'remove_registry')
        self.assertEqual(self.status()['state'], 'unregistered')
        self.assertEqual(self.record_path(record).read_bytes(), before)
        self.assertTrue(self.file.exists())

    def test_metadata_rollback_preserves_observation_but_requires_new_revision_review(self):
        record = self.observe(); original = self.record_path(record).read_bytes()
        change, _, _ = self.commit_ops([self.update_op(self.aid,[{'op':'replace','path':'/bindings/0/nodeId','value':'n_ux_005'}])], 'move_responsibility')
        self.apply(prepare_rollback(self.project, change['id'], 'Restore original responsibility'))
        self.assertEqual(ModelQuery(self.project).get_artifact(self.aid)['bindings'], [binding()])
        self.assertEqual(self.status()['state'], 'changed')
        self.assertIn('artifact_changed', self.status()['staleReasons'])
        self.assertEqual(self.record_path(record).read_bytes(), original)
        self.observe()
        self.assertEqual(self.status()['state'], 'current')

    def test_suggested_and_related_edges_do_not_create_dependency_obligations(self):
        self.observe()
        for suffix, kind, basis in [('suggestion','depends_on','inferred'), ('reference','related_to','user_explicit')]:
            self.commit_ops([{'opId':'op_'+suffix,'action':'link_nodes','from':'n_prd_003','to':'n_ux_005',
                              'type':kind,'basis':basis,'reason':'Context only'}], suffix)
        self.edit_node('n_ux_005', 'reference_edited')
        self.assertEqual(self.status()['state'], 'current')

    def test_a_current_file_is_left_as_it_is(self):
        first = self.observe()
        again = record_artifact_observation(self.project, self.aid, outside=None)
        self.assertEqual((again['status'], again['record']), ('current', first))
        self.file.write_bytes(b'new code')
        second = record_artifact_observation(self.project, self.aid, outside=None)
        self.assertEqual(second['status'], 'recorded')
        self.assertEqual(second['record']['request']['expectedPreviousRecordId'], first['id'])
        self.assertEqual([r['id'] for r in self.status()['records']], [first['id'], second['record']['id']])

    def test_history_reads_in_recorded_order_and_leaves_earlier_records_as_written(self):
        first = self.observe(); original = self.record_path(first).read_bytes()
        self.file.write_bytes(b'second version\n')
        second = self.observe()
        self.assertLess(first['recordedAt'], second['recordedAt'])
        self.assertRegex(second['recordedAt'], r'\.\d{6}Z$')
        self.assertEqual([r['id'] for r in self.status()['records']], [first['id'], second['id']])
        self.assertEqual(self.record_path(first).read_bytes(), original)

    def test_a_merged_fork_reads_and_accepts_the_next_record(self):
        first = self.observe()
        self.file.write_bytes(b'second version\n')
        second = self.observe()
        # Another Git branch also extended the history from `first`; its record is second-precise and later.
        branch = {**deepcopy(second), 'id': 'ao_' + 'b' * 32, 'recordedAt': '2999-01-01T00:00:00Z'}
        self.record_path(branch).write_bytes(encode_json(branch))
        self.assertEqual(branch['request']['expectedPreviousRecordId'], first['id'])
        self.assertEqual([r['id'] for r in self.status()['records']], [first['id'], second['id'], branch['id']])
        self.file.write_bytes(b'third version\n')
        third = self.observe()
        self.assertEqual(third['request']['expectedPreviousRecordId'], branch['id'])
        self.assertGreater(third['recordedAt'], branch['recordedAt'].replace('Z', '.000000Z'))
        self.assertEqual(self.status()['latestRecord'], third)

    def test_failure_before_publication_can_retry(self):
        with patch.object(observe, 'atomic_write', side_effect=OSError('no space')), self.assertRaises(OSError):
            record_artifact_observation(self.project, self.aid, outside=None)
        self.assertFalse((self.project / 'artifact-observations').exists())
        self.assertEqual(record_artifact_observation(self.project, self.aid, outside=None)['status'], 'recorded')

    def test_pending_transaction_blocks_observation_record_and_status(self):
        tx = self.crash_after(self.prepare(), 1)
        for function in (partial(record_artifact_observation, outside=None), get_artifact_status):
            with self.subTest(function=function), self.assertRaises(RecoveryRequiredError): function(self.project, self.aid)
        recover_transaction(self.project, tx)
        self.assertEqual(record_artifact_observation(self.project, self.aid, outside=None)['status'], 'recorded')

    def test_history_symlink_and_invalid_id_cannot_escape_project(self):
        folder = self.project / 'artifact-observations'
        symlink_or_skip(self, folder, self.project.parent, target_is_directory=True)
        with self.assertRaises(StoreError): self.status()
        with self.assertRaises(ArtifactObservationError): get_artifact_status(self.project, '../escape')


class ArtifactReviewTests(ObservationCase):
    def setUp(self):
        super().setUp()
        prepared = self.prepare()
        self.apply(prepared)
        self.source = prepared['changeSet']['id']
        self.observation = self.observe()

    def request(self, track=True):
        request = prepare_impact_review(self.project, self.source, 'n_prd_003', track_artifacts=track)
        request['assessment'] = assessment()
        for scope in ['semantic', 'implementation']:
            request['assessment']['validation'][scope] = {'status':'passed','evidence':[{'reference':'test:fixture','description':'Attributed fixture result, no tests run by Core'}]}
        if track:
            request['artifactEvidence'] = [{'artifactId':self.aid, 'observationId':self.observation['id']}]
        return request

    def item(self):
        return next(i for i in get_impact_reviews(self.project, self.source)['items'] if i['nodeId']=='n_prd_003')

    def save(self, request=None):
        return record_impact_review(self.project, request or self.request())['record']

    def test_observation_bound_review_is_explicitly_reported_not_executed(self):
        record = self.save()
        item = self.item()
        self.assertEqual(item['implementationFreshness'], 'current')
        self.assertEqual(item['validation']['implementation'], 'reported_passed')
        self.assertEqual(get_impact_reviews(self.project,self.source)['validationAuthority'], 'reported_only')

    def test_file_only_drift_clears_implementation_result_but_keeps_semantic_report(self):
        record = self.save(); self.file.write_bytes(b'changed code')
        item = self.item()
        self.assertEqual(item['implementationFreshness'], 'stale')
        self.assertEqual(item['validation'], {'semantic':'reported_passed','implementation':'unverified'})
        self.assertEqual(item['latestRecord'], record)
        self.observe()  # A new observation must not silently rebind the old review.
        self.assertEqual(self.item()['implementationFreshness'], 'stale')

    def test_missing_or_unsafe_file_cannot_retain_implementation_pass(self):
        self.save(); self.file.unlink()
        self.assertEqual(self.item()['validation']['implementation'], 'unverified')
        self.file.mkdir()
        self.assertIn(self.aid+':unreadable', self.item()['implementationStaleReasons'])

    def test_new_related_artifact_invalidates_even_if_old_file_and_design_match(self):
        self.save()
        self.commit_ops([create_op('src/extra.py', name='extra')], 'new_file')
        self.assertIn('artifact_scope_changed', self.item()['implementationStaleReasons'])
        self.assertEqual(self.item()['validation']['implementation'], 'unverified')

    def test_unrelated_artifact_does_not_expand_report_scope(self):
        self.save()
        self.commit_ops([create_op('src/unrelated.py', [binding('n_ux_005')], name='other')], 'unrelated_file')
        self.assertEqual(self.item()['implementationFreshness'], 'current')

    def test_remapping_or_deleting_artifact_invalidates_old_proof(self):
        self.save()
        self.commit_ops([self.update_op(self.aid,[{'op':'replace','path':'/bindings/0/nodeId','value':'n_ux_005'}])], 'remap_file')
        self.assertEqual(self.item()['implementationFreshness'], 'stale')
        self.commit_ops([self.delete_op(self.aid)], 'delete_file')
        self.assertEqual(self.item()['validation']['implementation'], 'unverified')

    def test_design_drift_invalidates_both_reports_even_with_identical_bytes(self):
        self.save(); self.edit_node('n_dom_002', 'new_rule')
        self.assertEqual(self.item()['state'], 'stale')
        self.assertEqual(self.item()['validation'], {'semantic':'unverified','implementation':'unverified'})

    def test_prepare_record_gap_requires_current_scope_and_observations(self):
        request = self.request()
        self.file.write_bytes(b'edited in gap')
        with self.assertRaises(ImpactReviewError) as caught: self.save(request)
        self.assertEqual(caught.exception.code, 'STALE_REVIEW')
        self.assertEqual(self.item()['state'], 'unreviewed')

    def test_partial_duplicate_unknown_and_mismatched_evidence_rejected(self):
        for evidence in [[], [{'artifactId':self.aid,'observationId':'ao_'+'0'*32}],
                         [{'artifactId':self.aid,'observationId':self.observation['id']}]*2]:
            request = self.request(); request['artifactEvidence'] = evidence
            with self.subTest(evidence=evidence), self.assertRaises(ImpactReviewError): self.save(request)
        request = self.request(); del request['artifactScope']
        with self.assertRaises(ImpactReviewError): self.save(request)

    def test_a_review_prepared_without_artifact_tracking_is_untracked(self):
        record = self.save(self.request(track=False))
        self.file.write_bytes(b'drift')
        self.assertEqual(self.item()['implementationFreshness'], 'untracked')
        self.assertNotIn('artifactProofs', record)
        self.assertEqual(get_impact_reviews(self.project,self.source)['implementationFreshness'], 'untracked')

    def test_empty_scope_does_not_claim_implementation_freshness_or_pass(self):
        self.commit_ops([self.delete_op(self.aid)], 'remove_before_review')
        request = self.request(); request['artifactEvidence'] = []
        self.save(request)
        self.assertEqual(self.item()['implementationFreshness'], 'untracked')
        self.assertEqual(self.item()['validation']['implementation'], 'unverified')
        self.commit_ops([create_op()], 'registered_after_report')
        self.assertEqual(self.item()['implementationFreshness'], 'stale')

    def test_artifact_followup_can_be_reported_addressed_but_not_unrelated_change(self):
        op = self.update_op(self.aid,[{'op':'add','path':'/bindings/-','value':binding('n_feat_012')}])
        change, _, _ = self.commit_ops([op], 'connection_followup')
        # A new binding widens the design context of unedited bytes: the new baseline says why.
        self.observation = self.observe(reason='The file already implements the follow-up Node')
        request = self.request(); request['assessment'] = assessment('addressed', [change['id']])
        self.save(request)
        self.assertEqual(self.item()['disposition'], 'addressed')
        self.assertEqual(self.item()['state'], 'current')


class DesignChangeAcknowledgementTests(ObservationCase):
    """Re-observing unchanged bytes after only the design around them changed names why: a review or a reason."""

    def setUp(self):
        super().setUp()  # src/app.py implements n_prd_003, which depends on n_dom_002
        self.first = self.observe()
        node = ModelQuery(self.project).get_node('n_dom_002')
        change, _, _ = self.commit_ops([{
            'opId': 'op_edit_node', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Change design',
            'nodeId': 'n_dom_002', 'expectedRevision': node['revision'],
            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Changed rule'}]}], 'rule_edit')
        self.chg = change['id']

    def review(self, node_id='n_prd_003', disposition='no_change'):
        request = prepare_impact_review(self.project, self.chg, node_id)
        request['assessment'] = assessment(disposition)
        return record_impact_review(self.project, request)['record']

    def refuse(self, code, **why):
        before = {str(p): p.read_bytes() for p in self.project.rglob('*.json')}
        with self.assertRaises(ArtifactObservationError) as caught:
            record_artifact_observation(self.project, self.aid, **why, outside=None)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.project.rglob('*.json')})
        return caught.exception

    def test_a_design_only_change_needs_a_review_or_a_reason(self):
        self.assertEqual(self.status()['staleReasons'], ['design_context_changed'])
        error = self.refuse('DESIGN_CHANGE_UNACKNOWLEDGED')
        self.assertIn(self.aid, str(error))
        self.assertIn('--impact-review', str(error))
        self.assertIn('--reason', str(error))
        record = self.observe(reason='Only the rule title changed; the code reads no title.')
        self.assertEqual(record['designChange'], {'reason': 'Only the rule title changed; the code reads no title.'})
        self.assertEqual(self.status()['state'], 'current')
        self.assertEqual(self.status()['latestRecord'], record)
        self.assertEqual(record_artifact_observation(self.project, self.aid, outside=None)['status'], 'current',
                         'a current file needs no justification again')

    def test_a_stored_review_justifies_it(self):
        review = self.review(disposition='review_required')
        record = self.observe(impact_review=review['id'])
        self.assertEqual(record['designChange'], {'impactReview': {'id': review['id'], 'changeSetId': self.chg,
                                                                   'nodeId': 'n_prd_003'}})
        self.assertEqual(self.status()['state'], 'current')

    def test_a_cited_review_must_be_stored(self):
        self.refuse('UNKNOWN_IMPACT_REVIEW', impact_review='ir_' + '0' * 32)

    def test_malformed_justifications_are_refused_before_any_read(self):
        review = self.review()
        for why in ({'impact_review': review['id'], 'reason': 'both'}, {'reason': '  '}, {'reason': 'x' * 4001},
                    {'impact_review': 'ir_short'}, {'impact_review': review['id'] + '\n'},
                    {'reason': '<what you inspected>'}):  # implementation-check's printed placeholder
            with self.subTest(why=why):
                self.refuse('INVALID_OBSERVATION', **why)

    def test_changed_bytes_need_no_justification(self):
        self.file.write_bytes(b'edited for the new rule\n')
        self.assertEqual(self.status()['staleReasons'], ['design_context_changed', 'file_changed'])
        self.assertNotIn('designChange', self.observe())
        self.edit_node('n_dom_002', 'second_rule_edit')
        op = self.update_op(self.aid, [{'op': 'add', 'path': '/bindings/-', 'value': binding('n_feat_012')}])
        self.commit_ops([op], 'rebind')
        self.file.write_bytes(b'edited for the new binding\n')
        self.assertEqual(self.status()['staleReasons'], ['artifact_changed', 'design_context_changed', 'file_changed'])
        self.assertNotIn('designChange', self.observe())
        self.assertNotIn('designChange', self.first, 'a first observation has nothing to acknowledge')

    def test_a_registration_edit_does_not_stand_in_for_a_justification(self):
        artifact = ModelQuery(self.project).get_artifact(self.aid)
        op = self.update_op(self.aid, [{'op': 'replace', 'path': '/bindings/0/reason', 'value': 'Reworded binding reason'}])
        self.commit_ops([op], 'reword')
        self.assertNotEqual(ModelQuery(self.project).get_artifact(self.aid)['revision'], artifact['revision'])
        self.assertEqual(self.status()['staleReasons'], ['artifact_changed', 'design_context_changed'])
        self.refuse('DESIGN_CHANGE_UNACKNOWLEDGED')
        self.observe(reason='Checked the file against the changed rule')
        op = self.update_op(self.aid, [{'op': 'add', 'path': '/bindings/-', 'value': binding('n_feat_012')}])
        self.commit_ops([op], 'widen')
        self.assertEqual(self.status()['staleReasons'], ['artifact_changed', 'design_context_changed'])
        self.refuse('DESIGN_CHANGE_UNACKNOWLEDGED')
        self.assertEqual(self.observe(reason='The file already implements the feature')['designChange'],
                         {'reason': 'The file already implements the feature'})

    def test_a_justification_given_without_need_is_still_stored_and_checked(self):
        self.file.write_bytes(b'edited for the new rule\n')
        self.assertEqual(self.observe(reason='Raised the limit')['designChange'], {'reason': 'Raised the limit'})
        self.file.write_bytes(b'edited again\n')
        self.refuse('UNKNOWN_IMPACT_REVIEW', impact_review='ir_' + '0' * 32)

    def test_the_record_follows_the_record_definition_of_the_schema(self):
        from jsonschema import Draft202012Validator
        from inspan.core.resources import schema_directory
        from inspan.core.model_store import decode_json
        schema = decode_json((schema_directory() / 'artifact-observation.schema.json').read_bytes())
        validator = Draft202012Validator(schema)
        record = self.observe(impact_review=self.review()['id'])
        self.assertEqual(list(validator.iter_errors(record)), [])
        for broken in ({}, {'reason': 'a', 'impactReview': record['designChange']['impactReview']}, {'reason': ' '},
                       {'impactReview': {**record['designChange']['impactReview'], 'id': 'ir_x'}}):
            with self.subTest(broken=broken):
                self.assertTrue(list(validator.iter_errors({**record, 'designChange': broken})))
        decision = {'decidedBy': 'ai:loop', 'reason': 'Compared the file with the changed rule',
                    'evidence': [{'reference': 'app.py', 'description': 'already applies the rule'}]}
        self.assertEqual(list(validator.iter_errors({**record, 'designChange': {'aiDecision': decision}})), [])
        for broken in ({'aiDecision': {**decision, 'decidedBy': 'Jane'}}, {'aiDecision': {**decision, 'evidence': []}},
                       {'aiDecision': decision, 'reason': 'a'}):
            with self.subTest(broken=broken):
                self.assertTrue(list(validator.iter_errors({**record, 'designChange': broken})))

    def test_the_four_acknowledgements_are_exclusive_and_an_ai_decision_is_checked(self):
        decision = {'decidedBy': 'ai:loop', 'reason': 'Compared', 'evidence': [{'reference': 'r', 'description': 'd'}]}
        run = lambda root, query: {}  # noqa: E731  (never read: the arguments are refused first)
        for given in ({'reason': 'x', 'ai_decision': decision}, {'impact_review': 'ir_' + '0' * 32, 'ai_decision': decision},
                      {'test_run': run, 'ai_decision': decision}, {'reason': 'x', 'test_run': run}):
            with self.subTest(given=sorted(given)):
                self.refuse('INVALID_OBSERVATION', **given)
        for broken in ({**decision, 'decidedBy': 'loop'}, {**decision, 'evidence': []},
                       {**decision, 'reason': '<what you compared>'}):
            with self.subTest(broken=broken):
                self.refuse('INVALID_OBSERVATION', ai_decision=broken)
        self.refuse('AI_DECIDES_OFF', ai_decision=decision)  # well formed, under the person decider


if __name__ == '__main__': unittest.main()
