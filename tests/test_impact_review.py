"""Dispositions are attributed evidence, and rewiring must preserve real behavior."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
from fs_support import symlink_or_skip

import test_ai_decides  # the module, not its classes: their tests run there
from test_history import HistoryProjectCase
from test_edge_update import EdgeProjectCase
from test_apply_engine import ROOT, engine
from inspan.core.history import HistoryQuery
from inspan.core.impact_paths import edge_ids
from inspan.core import model_store
from inspan.core.impact_review import ImpactReviewError, get_impact_reviews, prepare_impact_review, record_impact_review
from inspan.core.history import HistoryError, HistoryQuery
from inspan.core.model_store import document_hash, encode_json, RecoveryRequiredError, StoreError
from inspan.core.query import ModelQuery
from inspan.core.ai_decisions import decision_feed
from inspan.core.apply_engine import recover_transaction


def assessment(disposition='no_change', follow_ups=()):
    return {
        'actor': {'kind': 'agent', 'name': 'test-only reviewer'},
        'disposition': disposition, 'reason': 'Inspected the synthetic design obligations',
        'evidence': [{'reference': 'test:design-review', 'description': 'Fixture-only review evidence'}],
        'followUpChangeSetIds': list(follow_ups),
        'validation': {scope: {'status': 'unverified', 'evidence': []}
                       for scope in ('semantic', 'implementation')},
    }


class ReviewProjectCase(HistoryProjectCase):
    def proposal_with(self, operations, suffix='edit'):
        return super().proposal_with(operations, suffix + '_' + document_hash(operations)[:12])

    def setUp(self):
        super().setUp()
        self.source_id, self.source_tx = self.record(self.node_edit('n_foundation', 'New obligation'))

    def node_edit(self, nid, title):
        node = ModelQuery(self.project).get_node(nid)
        return self.proposal_with([self.operation('update_node', nodeId=nid, expectedRevision=node['revision'],
                                  changes=[{'op': 'replace', 'path': '/title', 'value': title}])])

    def request(self, disposition='no_change', follow_ups=()):
        request = prepare_impact_review(self.project, self.source_id, 'n_consumer')
        request['assessment'] = assessment(disposition, follow_ups)
        return request

    def state(self):
        return get_impact_reviews(self.project, self.source_id)['items'][0]

    def save_review(self, request=None):
        return record_impact_review(self.project, request or self.request())['record']

    def review_path(self, record):
        return self.project / f'reviews/{self.source_id}/n_consumer/{record["id"]}.json'

    def reject(self, code, request):
        before = self.all_bytes()
        with self.assertRaises(ImpactReviewError) as caught:
            record_impact_review(self.project, request)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.all_bytes(), before)


class ReviewContractTests(ReviewProjectCase):
    def test_candidates_come_from_committed_history_and_prepare_is_read_only(self):
        before = self.all_bytes()
        item = self.state()
        self.assertEqual(item['state'], 'unreviewed')
        self.assertEqual(item['candidate']['nodeId'], 'n_consumer')
        self.assertNotIn('viaEdgeIds', item['candidate'])  # the route is the record's hop closure
        self.assertEqual(edge_ids(HistoryQuery(self.project).trace(self.source_id)['changeSet'], 'n_consumer'),
                         ['e_consumer'])
        baseline = prepare_impact_review(self.project, self.source_id, 'n_consumer')
        self.assertEqual(baseline['basis']['nodeRevision'], 1)
        self.assertIsNone(baseline['expectedPreviousRecordId'])
        self.assertNotIn('assessment', baseline)
        self.assertEqual(self.all_bytes(), before)

    def test_prepare_shares_the_read_gate_and_record_stays_exclusive(self):
        request = self.request()
        with model_store.project_access(self.project, mode='read'):
            self.assertEqual(prepare_impact_review(self.project, self.source_id, 'n_consumer')['basis'],
                             request['basis'])
            with self.assertRaisesRegex(StoreError, 'cannot be upgraded'):
                record_impact_review(self.project, request)
        self.assertEqual(record_impact_review(self.project, request)['status'], 'recorded')

    def test_no_change_never_edits_the_graph_lifecycle_approval_or_original_validation(self):
        before = self.all_bytes()
        report = self.save_review()
        item = self.state()
        self.assertEqual((item['state'], item['disposition']), ('current', 'no_change'))
        self.assertEqual(item['latestRecord'], report)
        after = self.all_bytes()
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertEqual(set(after) - set(before), {self.review_path(report).relative_to(self.project).as_posix()})
        validation = HistoryQuery(self.project).trace(self.source_id)['validationReport']
        self.assertEqual(validation['scope'], {'structural': 'passed', 'semantic': 'unverified', 'implementation': 'unverified'})

    def test_semantic_and_implementation_results_are_separate_attributed_reports(self):
        request = self.request()
        for scope, status in (('semantic', 'passed'), ('implementation', 'failed')):
            request['assessment']['validation'][scope] = {
                'status': status, 'evidence': [{'reference': f'test:{scope}', 'description': 'Synthetic result'}]}
        report = self.save_review(request)
        result = get_impact_reviews(self.project, self.source_id)
        self.assertEqual(result['validationAuthority'], 'reported_only')
        self.assertEqual(result['implementationFreshness'], 'untracked')
        self.assertEqual(report['request']['assessment']['validation']['implementation']['status'], 'failed')
        self.assertEqual(HistoryQuery(self.project).trace(self.source_id)['changeSet']['validation']['status'], 'unverified')
        self.assertEqual(self.state()['validation'], {'semantic': 'reported_passed', 'implementation': 'reported_failed'})
        self.record(self.node_edit('n_consumer', 'New consumer revision'))
        self.assertEqual(self.state()['validation'], {'semantic': 'unverified', 'implementation': 'unverified'})
        self.assertEqual(self.state()['latestRecord'], report)

    def test_disposition_does_not_relax_approval_or_invalidate_an_existing_apply_request(self):
        pending = self.prepared(self.node_edit('n_foundation', 'Next design edit'))
        self.save_review()
        # A review must leave this approved-plan candidate unchanged; recompiling
        # a new plan could differ only in its creation timestamp.
        self.assertEqual(pending, engine.prepare_apply(self.project, pending['changeSet']))
        with self.assertRaises(engine.ApplyError) as caught:
            engine.apply_changeset(self.project, pending)
        self.assertEqual(caught.exception.code, 'APPROVAL_REQUIRED')

    def test_append_order_follows_recorded_time_and_returns_isolated_copies(self):
        first = self.save_review(self.request('review_required'))
        before = self.review_path(first).read_bytes()
        second = self.save_review()
        self.assertEqual(second['request']['expectedPreviousRecordId'], first['id'])
        self.assertRegex(second['recordedAt'], r'\.\d{6}Z$')
        result = self.state()
        self.assertEqual([r['id'] for r in result['records']], [first['id'], second['id']])
        result['latestRecord']['request']['assessment']['reason'] = 'changed response'
        self.assertNotEqual(self.state()['latestRecord']['request']['assessment']['reason'], 'changed response')
        self.assertEqual(self.review_path(first).read_bytes(), before)

    def test_exact_retry_is_idempotent_even_after_later_records_and_design_drift(self):
        request = self.request('information_required')
        first = self.save_review(request)
        self.save_review()
        self.record(self.node_edit('n_foundation', 'Later change'))
        before = self.all_bytes()
        result = record_impact_review(self.project, request)
        self.assertEqual(result, {'status': 'already_recorded', 'record': first})
        self.assertEqual(self.all_bytes(), before)
        self.assertEqual(self.state()['state'], 'stale')

    def test_invalid_and_unattributed_reports_are_rejected_without_writes(self):
        for mutation in (
            lambda r: r.update(approval={'status': 'approved'}),
            lambda r: r['assessment'].update(reason='  '),
            lambda r: r['assessment'].update(evidence=[]),
            lambda r: r['assessment']['actor'].update(name=''),
            lambda r: r['assessment']['actor'].update(kind='core'),
            lambda r: r['assessment']['validation']['semantic'].update(status='passed'),
            lambda r: r['assessment']['validation'].update(structural={'status': 'passed', 'evidence': []}),
            lambda r: r['assessment'].update(disposition='addressed'),
            lambda r: r['basis'].update(nodeRevision=True),
        ):
            request = self.request()
            mutation(request)
            self.reject('INVALID_REVIEW', request)

    def test_source_and_candidate_must_be_known_committed_entities(self):
        for change_id, nid, error in (
            ('chg_unknown', 'n_consumer', HistoryError),
            (self.source_id, 'n_unrelated', ImpactReviewError),
            (self.source_id, '../../config', ImpactReviewError),
        ):
            with self.subTest(change=change_id, node=nid), self.assertRaises(error):
                prepare_impact_review(self.project, change_id, nid)
        plan = self.compile(self.next_config())
        self.write(f'changes/{plan["id"]}.json', plan)
        with self.assertRaises(HistoryError) as caught:
            get_impact_reviews(self.project, plan['id'])
        self.assertEqual(caught.exception.code, 'HISTORY_UNAVAILABLE')

    def test_source_without_candidates_is_not_expanded_to_the_entire_graph(self):
        change, _ = self.record(self.next_config())
        self.assertEqual(get_impact_reviews(self.project, change)['items'], [])


class ReviewFreshnessTests(ReviewProjectCase):
    def test_node_revision_change_requires_a_new_review_without_rewriting_old_evidence(self):
        request = self.request()
        record = self.save_review(request)
        before = self.review_path(record).read_bytes()
        self.record(self.node_edit('n_consumer', 'Reconciled consumer'))
        item = self.state()
        self.assertEqual(item['state'], 'stale')
        self.assertIn('design_context_changed', item['staleReasons'])
        self.assertEqual(item['latestRecord']['request']['basis']['nodeRevision'], 1)
        self.assertEqual(item['basis']['nodeRevision'], 2)
        self.assertEqual(self.review_path(record).read_bytes(), before)
        self.assertEqual(self.save_review()['request']['basis']['nodeRevision'], 2)
        self.assertEqual(self.state()['state'], 'current')

    def test_dependency_content_edit_invalidates_even_if_candidate_revision_is_unchanged(self):
        request = self.request()
        self.save_review(request)
        self.record(self.node_edit('n_foundation', 'Different obligation'))
        self.assertEqual(self.state()['state'], 'stale')
        self.assertEqual(self.state()['basis']['nodeRevision'], 1)
        pending = deepcopy(request)
        pending['expectedPreviousRecordId'] = self.state()['latestRecord']['id']
        self.reject('STALE_REVIEW', pending)

    def test_manual_edit_without_revision_increment_is_detected_by_hash(self):
        request = self.request()
        node = self.read('model/nodes/n_consumer.json')
        node['content']['description'] = 'external content edit'
        self.write('model/nodes/n_consumer.json', node)
        self.reject('STALE_REVIEW', request)

    def test_unrelated_component_changes_do_not_invalidate_this_review(self):
        self.save_review()
        self.record(self.node_edit('n_unrelated', 'Unrelated implementation rule'))
        self.assertEqual(self.state()['state'], 'current')
        self.assertNotIn('n_unrelated', {e['targetId'] for e in self.state()['latestRecord']['context']})

    def test_dependency_confirmation_and_new_paths_invalidate_without_node_edits(self):
        self.save_review()
        edge = {'schemaVersion': '0.0.1', 'id': 'e_additional', 'revision': 1,
                'from': 'n_consumer', 'to': 'n_product', 'type': 'depends_on',
                'status': 'suggested', 'origin': 'ai', 'reason': 'Candidate relationship'}
        self.write('model/edges/e_additional.json', edge)
        self.assertEqual(self.state()['state'], 'current')
        edge.update(status='confirmed', revision=2)
        self.write('model/edges/e_additional.json', edge)
        self.assertEqual(self.state()['state'], 'stale')
        self.assertEqual(self.state()['basis']['nodeRevision'], 1)

    def test_edge_watchpaths_status_and_direction_changes_reject_stale_requests(self):
        for updates in ({'watchPaths': ['/content/new']}, {'status': 'rejected'},
                        {'to': 'n_product'}, {'from': 'n_architecture'}):
            request = self.request()
            edge = self.read('model/edges/e_consumer.json')
            edge.update(updates)
            edge['revision'] += 1
            self.write('model/edges/e_consumer.json', edge)
            self.reject('STALE_REVIEW', request)

    def test_absent_candidate_stays_visible_and_cannot_be_called_unchanged(self):
        # External removal is structurally valid after removing its incident Edge.
        self.save_review()
        (self.project / 'model/edges/e_consumer.json').unlink()
        (self.project / 'model/nodes/n_consumer.json').unlink()
        item = self.state()
        self.assertFalse(item['nodeExists'])
        self.assertEqual(item['state'], 'stale')
        self.reject('INVALID_REVIEW', self.request())
        self.save_review(self.request('information_required'))
        self.assertEqual(self.state()['disposition'], 'information_required')


class ReviewFollowUpTests(ReviewProjectCase):
    def test_compensating_deletion_can_address_a_candidate_without_erasing_its_record(self):
        from inspan.core.rollback import prepare_rollback
        bootstrap, _ = self.record(self.proposal_with([
            self.operation('create_node', tempId='tmp:temporary', node={
                'layer': 'L6', 'type': 'feature_spec', 'title': 'Temporary consumer', 'content': {'rule': 'Use foundation'}}),
            self.operation('link_nodes', **{'from': 'tmp:temporary', 'to': 'n_foundation', 'type': 'depends_on'}),
        ]))
        candidate = next(n['id'] for n in ModelQuery(self.project).nodes.values() if n['title'] == 'Temporary consumer')
        source, _ = self.record(self.node_edit('n_foundation', 'Changed obligation'))
        request = prepare_impact_review(self.project, source, candidate)
        request['assessment'] = assessment('change_required')
        original = record_impact_review(self.project, request)['record']
        compensation = self.apply(prepare_rollback(self.project, bootstrap, 'Temporary responsibility removed'))
        request = prepare_impact_review(self.project, source, candidate)
        self.assertIsNone(request['basis']['nodeRevision'])
        request['assessment'] = assessment('addressed', [compensation['changeSetId']])
        record_impact_review(self.project, request)
        item = next(i for i in get_impact_reviews(self.project, source)['items'] if i['nodeId'] == candidate)
        self.assertEqual((item['state'], item['disposition'], item['nodeExists']), ('current', 'addressed', False))
        self.assertEqual(item['records'][0], original)

    def test_follow_up_apply_is_linked_but_does_not_complete_validation(self):
        self.save_review(self.request('change_required'))
        follow, tx = self.record(self.node_edit('n_consumer', 'Reconciled behavior'))
        record = self.save_review(self.request('addressed', [follow]))
        self.assertEqual(record['followUps'][0]['transactionId'], tx)
        self.assertEqual(record['followUps'][0]['targets'][0]['revision'], 2)
        self.assertEqual(self.state()['state'], 'current')
        self.assertEqual(record['request']['assessment']['validation']['semantic']['status'], 'unverified')

    def test_self_uncommitted_unknown_and_unrelated_links_cannot_claim_addressed(self):
        self.reject('INVALID_FOLLOW_UP', self.request('addressed', [self.source_id]))
        unrelated, _ = self.record(self.next_config())
        self.reject('INVALID_FOLLOW_UP', self.request('addressed', [unrelated]))
        plan = self.compile(self.node_edit('n_consumer', 'Planned only'))
        self.write(f'changes/{plan["id"]}.json', plan)
        for target in (plan['id'], 'chg_unknown'):
            before = self.all_bytes()
            with self.assertRaises(HistoryError):
                self.save_review(self.request('addressed', [target]))
            self.assertEqual(self.all_bytes(), before)

    def test_rolled_back_attempt_is_not_completed_follow_up(self):
        prepared = self.prepared(self.node_edit('n_consumer', 'Never committed'))
        tx = self.crash_after(prepared, 1)
        recover_transaction(self.project, tx)
        with self.assertRaises(HistoryError) as caught:
            self.save_review(self.request('addressed', [prepared['changeSet']['id']]))
        self.assertEqual(caught.exception.code, 'HISTORY_UNAVAILABLE')

    def test_edge_removal_can_be_a_follow_up_without_manufacturing_node_changes(self):
        deletion = self.proposal_with([self.operation('unlink_nodes', edgeId='e_consumer', expectedRevision=1)])
        before = self.design_bytes()
        follow, _ = self.record(deletion)
        record = self.save_review(self.request('addressed', [follow]))
        target = record['followUps'][0]['targets'][0]
        self.assertEqual((target['entity'], target['targetId'], target['hash']), ('edge', 'e_consumer', None))
        self.assertEqual(ModelQuery(self.project).get_node('n_consumer')['revision'], 1)
        self.assertEqual(self.state()['state'], 'current')
        for path, raw in before.items():
            if path.startswith('model/nodes/'):
                self.assertEqual((self.project / path).read_bytes(), raw)

    def test_all_related_follow_up_targets_must_match_and_chained_results_are_allowed(self):
        follow, _ = self.record(self.proposal_with([
            self.operation('update_node', nodeId='n_consumer', expectedRevision=1,
                           changes=[{'op': 'replace', 'path': '/title', 'value': 'Consumer fix'}]),
            {**self.operation('update_node', nodeId='n_foundation', expectedRevision=2,
                             changes=[{'op': 'replace', 'path': '/title', 'value': 'Rule fix'}]), 'opId': 'op_rule'},
        ]))
        later, _ = self.record(self.node_edit('n_consumer', 'Second fix'))
        self.reject('STALE_FOLLOW_UP', self.request('addressed', [follow]))
        self.save_review(self.request('addressed', [follow, later]))
        self.assertEqual(self.state()['state'], 'current')
        self.record(self.node_edit('n_foundation', 'Third unreported fix'))
        self.assertIn('follow_up_result_changed', self.state()['staleReasons'])


class ReviewStorageTests(ReviewProjectCase):
    def test_concurrent_stale_head_is_rejected_without_losing_either_report(self):
        first = self.request('review_required')
        second = self.request('change_required')
        record = self.save_review(first)
        self.reject('REVIEW_CONFLICT', second)
        self.assertEqual(self.state()['latestRecord']['id'], record['id'])

    def test_failure_before_publication_preserves_existing_reports_and_model(self):
        self.save_review()
        request = self.request('review_required')
        before = self.all_bytes()
        with patch.object(model_store.os, 'replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.save_review(request)
        self.assertEqual(self.all_bytes(), before)
        self.save_review(request)

    def test_directory_sync_failure_after_publication_is_confirmed_by_the_same_request(self):
        self.save_review()
        request = self.request('review_required')
        with patch.object(model_store, 'sync_directory', side_effect=OSError('sync failure')):
            with self.assertRaises(OSError):
                self.save_review(request)
        self.assertEqual(record_impact_review(self.project, request)['status'], 'already_recorded')
        self.assertEqual(len(self.state()['records']), 2)

    def test_real_process_exit_before_and_after_publication_does_not_leave_partial_records(self):
        for published in (False, True):
            request = self.request('review_required' if published else 'information_required')
            path = Path(self.temp.name) / f'request-{published}.json'
            path.write_bytes(encode_json(request))
            code = (
                f'import sys, os; sys.path.insert(0, {str(ROOT / "src")!r}); '
                'from inspan.core import model_store, impact_review; from pathlib import Path; '
                'original = model_store.os.replace; '
                f'model_store.os.replace = lambda *a: (original(*a), os._exit(73)) if {published!r} else os._exit(73); '
                f'impact_review.record_impact_review({str(self.project)!r}, model_store.decode_json(Path({str(path)!r}).read_bytes()))'
            )
            result = subprocess.run([sys.executable, '-c', code], timeout=30)
            self.assertEqual(result.returncode, 73)
            result = record_impact_review(self.project, request)
            self.assertEqual(result['status'], 'already_recorded' if published else 'recorded')
        self.assertEqual(len(self.state()['records']), 2)

    def test_a_record_that_does_not_validate_is_rejected_without_silent_repair(self):
        record = self.save_review()
        record['request']['assessment']['disposition'] = 'unrecorded'
        self.review_path(record).write_bytes(encode_json(record))
        before = self.all_bytes()
        with self.assertRaises(ImpactReviewError) as caught:
            self.state()
        self.assertEqual(caught.exception.code, 'INVALID_REVIEW')
        self.assertEqual(self.all_bytes(), before)

    def test_a_merged_fork_reads_and_accepts_the_next_record(self):
        first = self.save_review(self.request('review_required'))
        second = self.save_review(self.request('information_required'))
        # Another Git branch also recorded a review after `first`; its record is second-precise and later.
        branch = {**deepcopy(second), 'id': 'ir_' + 'b' * 32, 'recordedAt': '2999-01-01T00:00:00Z'}
        self.review_path(branch).write_bytes(encode_json(branch))
        self.assertEqual(branch['request']['expectedPreviousRecordId'], first['id'])
        self.assertEqual([r['id'] for r in self.state()['records']], [first['id'], second['id'], branch['id']])
        third = self.save_review()
        self.assertEqual(third['request']['expectedPreviousRecordId'], branch['id'])
        self.assertEqual(self.state()['latestRecord'], third)

    def test_symlink_review_directory_is_rejected_and_outside_data_preserved(self):
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        symlink_or_skip(self, self.project / 'reviews', outside, target_is_directory=True)
        with self.assertRaises(StoreError):
            self.request()
        self.assertEqual(list(outside.iterdir()), [])

    def test_pending_apply_blocks_prepare_record_and_queries_until_recovered(self):
        request = self.request()
        tx = self.crash_after(self.prepared(self.node_edit('n_foundation', 'Interrupted')), 1)
        for action in (self.request, self.state, lambda: self.save_review(request)):
            with self.assertRaises(RecoveryRequiredError):
                action()
        recover_transaction(self.project, tx)
        self.save_review(request)


class ConnectionRedistributionTests(EdgeProjectCase):
    def request(self, change, node):
        request = prepare_impact_review(self.project, change, node)
        request['assessment'] = assessment()
        return request

    def test_responsibility_transfer_updates_all_consumers_and_final_dependencies_together(self):
        proposal = self.rewire()
        proposal['operations'][0]['changes'].append({'op': 'replace', 'path': '/watchPaths', 'value': ['/content/new']})
        proposal['operations'].append({
            'opId': 'op_move_consumer', 'action': 'update_edge', 'edgeId': 'e_old_consumer',
            'expectedRevision': 1, 'basis': 'user_explicit', 'reason': 'Consumer follows transferred responsibility',
            'changes': [{'op': 'replace', 'path': '/to', 'value': 'n_new_source'}],
        })
        for name in ('old_source', 'new_source'):
            proposal['operations'].append({
                'opId': f'op_edit_{name}', 'action': 'update_node', 'nodeId': f'n_{name}',
                'expectedRevision': 1, 'basis': 'user_explicit', 'reason': 'Redistribute existing responsibility',
                'changes': [{'op': 'replace', 'path': '/content/new', 'value': 'retained scope' if name == 'old_source' else 'transferred scope'}],
            })
        before = self.snapshot()
        prepared = self.prepared(proposal)
        result = self.apply(prepared)
        query = ModelQuery(self.project)
        self.assertEqual({e['id']: (e['from'], e['to']) for e in query.edges.values()}, {
            'e_target': ('n_new_source', 'n_new_dependency'),
            'e_old_consumer': ('n_old_consumer', 'n_new_source'),
            'e_new_consumer': ('n_new_consumer', 'n_new_source'),
        })
        self.assertEqual(self.impact_ids('n_new_dependency', ['/content/new']),
                         {'n_new_source', 'n_old_consumer', 'n_new_consumer'})
        self.assertEqual(self.impact_ids('n_old_dependency'), set())
        self.assertEqual(self.impact_ids('n_old_source'), set())
        self.assertEqual(set(query.nodes), {'n_old_source', 'n_old_dependency', 'n_old_consumer',
                                         'n_new_source', 'n_new_dependency', 'n_new_consumer', 'n_unrelated'})
        for path, raw in before.items():
            if path in ('model/nodes/n_unrelated.json', 'model/edges/e_new_consumer.json'):
                self.assertEqual((self.project / path).read_bytes(), raw)
        canonical = self.snapshot()
        for nid in ('n_old_consumer', 'n_new_consumer'):
            record_impact_review(self.project, self.request(result['changeSetId'], nid))
        self.assertEqual(self.snapshot(), canonical)

    def test_rewiring_after_review_never_reuses_a_review_for_the_changed_dependency(self):
        initial = self.apply(self.prepared())['changeSetId']
        record_impact_review(self.project, self.request(initial, 'n_old_consumer'))
        before = self.node_bytes()
        self.apply(self.prepared(self.rewire()))
        item = next(i for i in get_impact_reviews(self.project, initial)['items'] if i['nodeId'] == 'n_old_consumer')
        self.assertEqual(item['state'], 'stale')
        self.assertEqual(self.node_bytes(), before)
        self.assertEqual(self.impact_ids('n_old_dependency'), set())
        self.assertEqual(self.impact_ids('n_new_dependency'), {'n_new_source', 'n_new_consumer'})

    def test_alternate_dependency_path_is_checked_even_when_not_in_recorded_via_edges(self):
        self.edge('e_alternate', 'old_consumer', 'new_source')
        self.edge('e_parallel', 'new_source', 'old_dependency')
        result = self.apply(self.prepared())
        request = self.request(result['changeSetId'], 'n_old_consumer')
        record_impact_review(self.project, request)
        # e_parallel is outside the original changed source's reverse path, but
        # still supplies an obligation of this consumer through e_alternate.
        original = next(i for i in get_impact_reviews(self.project, result['changeSetId'])['items']
                        if i['nodeId'] == 'n_old_consumer')
        self.assertNotIn('e_parallel', edge_ids(HistoryQuery(self.project).trace(result['changeSetId'])['changeSet'],
                                                 'n_old_consumer'))
        self.apply(self.prepared(self.proposal_for([
            {'op': 'replace', 'path': '/to', 'value': 'n_new_dependency'},
        ], edge_id='e_parallel')))
        current = next(i for i in get_impact_reviews(self.project, result['changeSetId'])['items']
                       if i['nodeId'] == 'n_old_consumer')
        self.assertEqual(current['state'], 'stale')
        self.assertEqual(self.impact_ids('n_new_dependency'), {'n_new_source', 'n_old_consumer', 'n_new_consumer'})

    def test_interrupted_multi_edge_transfer_recovers_the_whole_previous_graph(self):
        proposal = self.rewire()
        other = self.proposal_for([{'op': 'replace', 'path': '/to', 'value': 'n_new_source'}], 'e_old_consumer')
        proposal['operations'] += other['operations']
        prepared = self.prepared(proposal)
        before = self.snapshot()
        tx = self.crash_after(prepared, 2)
        with self.assertRaises(RecoveryRequiredError):
            ModelQuery(self.project)
        recover_transaction(self.project, tx)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.impact_ids('n_old_dependency'), {'n_old_source', 'n_old_consumer'})
        self.assertEqual(self.impact_ids('n_new_dependency'), set())

    def test_content_restructuring_moves_watchpaths_with_the_dependency_contract(self):
        proposal = self.proposal_for([{'op': 'replace', 'path': '/watchPaths', 'value': ['/content/new']}])
        proposal['operations'].append({
            'opId': 'op_restructure', 'action': 'update_node', 'nodeId': 'n_old_dependency',
            'expectedRevision': 1, 'basis': 'user_explicit', 'reason': 'Move the watched obligation',
            'changes': [{'op': 'replace', 'path': '/content/new', 'value': 'moved rule'},
                        {'op': 'remove', 'path': '/content/old'}],
        })
        before = self.read('model/edges/e_target.json')
        self.apply(self.prepared(proposal))
        after = self.read('model/edges/e_target.json')
        self.assertEqual(after, {**before, 'revision': 2, 'watchPaths': ['/content/new']})
        self.assertEqual(self.impact_ids('n_old_dependency', ['/content/new']), {'n_old_source', 'n_old_consumer'})
        self.assertEqual(self.impact_ids('n_old_dependency', ['/content/old']), set())
        self.assertEqual(ModelQuery(self.project).get_node('n_old_dependency')['content'], {'new': 'moved rule'})

    def test_detached_old_dependency_is_not_kept_as_a_current_review_obligation(self):
        source = self.apply(self.prepared(self.rewire()))['changeSetId']
        record_impact_review(self.project, self.request(source, 'n_new_consumer'))
        proposal = self.rewire()
        proposal['proposalId'] = 'prop_edit_detached_dependency'
        proposal['operations'] = [{
            'opId': 'op_update_detached', 'action': 'update_node', 'nodeId': 'n_old_dependency',
            'expectedRevision': 1, 'basis': 'user_explicit', 'reason': 'Unrelated former dependency evolves',
            'changes': [{'op': 'replace', 'path': '/content/old', 'value': 'new independent rule'}],
        }]
        self.apply(self.prepared(proposal))
        current = next(i for i in get_impact_reviews(self.project, source)['items'] if i['nodeId'] == 'n_new_consumer')
        self.assertEqual(current['state'], 'current')
        self.assertNotIn('n_old_dependency', {entry['targetId'] for entry in current['context']})
        self.assertEqual(self.impact_ids('n_old_dependency'), set())


class AiDeciderActorTests(test_ai_decides.AiDecidesJourney):
    """Under AI decision mode an agent's impact review is recorded under ai:<name> (a bare name is normalized), so
    `inspan decisions` lists it; under the person decider the actor stays as given."""

    def strict_candidate(self):
        first = self.created(self.node('goal', 'L0', 'principle', 'Keep data local'))['tmp:goal']
        self.created(self.node('second', 'L0', 'principle', 'Keep data private'), self.link('tmp:second', first))
        update = {'opId': 'op_goal', 'action': 'update_node', 'nodeId': first, 'expectedRevision': 1,
                  'basis': 'user_explicit', 'reason': 'Sharpen', 'changes': [
                      {'op': 'replace', 'path': '/content/description', 'value': 'Keep all data on the device'}]}
        path, request, _ = self.prepare(update)
        change_id = self.apply(path, request)['changeSetId']
        [item] = get_impact_reviews(self.store, change_id)['items']
        return change_id, item['nodeId']

    def record(self, change_id, node_id, *actor, code=0):
        return self.execute('impact-review', 'record', '--change-set', change_id, '--node', node_id,
                            '--disposition', 'no_change', '--reason', 'Still holds', *actor,
                            '--evidence', 'principle text', 'unchanged meaning', code=code)

    def recorded_actor(self, change_id):
        [item] = get_impact_reviews(self.store, change_id)['items']
        return item['latestRecord']['request']['assessment']['actor']

    def test_an_agent_is_recorded_under_its_ai_name_only_under_the_ai_decider(self):
        change_id, node_id = self.strict_candidate()
        self.record(change_id, node_id, '--actor', 'claude', '--actor-kind', 'agent')
        self.assertEqual(self.recorded_actor(change_id), {'kind': 'agent', 'name': 'claude'})
        self.decides('on')
        refused = self.record(change_id, node_id, '--actor', 'claude (t07 session)', '--actor-kind', 'agent', code=2)
        error = json.loads(refused.stderr)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('--actor ai:<name>', error['message'])
        self.record(change_id, node_id, '--actor', 'claude', '--actor-kind', 'agent')
        self.assertEqual(self.recorded_actor(change_id), {'kind': 'agent', 'name': 'ai:claude'})
        [entry] = [item for item in decision_feed(self.store)['items']
                   if item['kind'] == 'impact_review' and item['state'] == 'standing']
        self.assertEqual(entry['decidedBy'], 'ai:claude')
        # A person's review keeps their name.
        self.record(change_id, node_id, '--actor', 'test-only-synthetic-human', '--actor-kind', 'human')
        self.assertEqual(self.recorded_actor(change_id), {'kind': 'human', 'name': 'test-only-synthetic-human'})

    def test_an_ai_name_without_a_kind_is_an_agent(self):
        change_id, node_id = self.strict_candidate()
        self.record(change_id, node_id, '--actor', 'ai:loop')
        self.assertEqual(self.recorded_actor(change_id), {'kind': 'agent', 'name': 'ai:loop'})
