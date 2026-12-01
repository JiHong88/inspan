"""History is recorded evidence, never a reconstruction from the current graph."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from unittest.mock import patch

from test_config_transactions import ConfigProjectCase
from test_edge_update import EdgeProjectCase
from test_apply_engine import engine
from inspan.cli.main import main as cli_main
from inspan.core.apply_engine import prepare_apply, recover_transaction
from inspan.core.history import HistoryError, HistoryQuery
from inspan.core.model_store import decode_json, encode_json, RecoveryRequiredError


class HistoryProjectCase(ConfigProjectCase):
    def history(self):
        return HistoryQuery(self.project)

    def record(self, proposal=None, at='2026-10-21T12:00:00Z'):
        prepared = self.prepared(proposal)
        with patch.object(engine, 'timestamp', return_value=at):
            result = self.apply(prepared)
        self.assertEqual(result['status'], 'applied')
        return result['changeSetId'], result['transactionId']

    def all_bytes(self):
        return {p.relative_to(self.project).as_posix(): p.read_bytes()
                for p in self.project.rglob('*') if p.is_file()}

    def next_config(self, value='Later project', suffix='later'):
        return self.proposal_with([self.config_update([
            {'op': 'replace', 'path': '/project/name', 'value': value},
        ], revision=self.read('config.json')['revision'])], suffix)


class HistoryReadTests(HistoryProjectCase):
    def test_empty_history_and_unknown_change_are_distinct(self):
        query = self.history()
        self.assertEqual(query.list_changes(), {'items': [], 'total': 0, 'offset': 0, 'limit': 20, 'hasMore': False})
        for method in (query.trace, query.diff):
            with self.assertRaises(HistoryError) as caught:
                method('chg_missing')
            self.assertEqual(caught.exception.code, 'UNKNOWN_CHANGESET')

    def test_queries_are_read_only_and_do_not_expose_mutable_internal_records(self):
        change_id, _ = self.record(self.mixed_proposal())
        query = self.history()  # The gate re-indexes the rewritten manifest header first.
        before = self.all_bytes()
        listing = query.list_changes()
        listing['items'][0]['trigger']['reason'] = 'tampered response'
        trace = query.trace(change_id)
        trace['changeSet']['operations'].clear()
        diff = query.diff(change_id)
        diff['files'][0]['changes'].clear()
        self.assertEqual(len(query.trace(change_id)['changeSet']['operations']), 5)
        self.assertNotEqual(query.list_changes()['items'][0]['trigger']['reason'], 'tampered response')
        self.assertTrue(query.diff(change_id)['files'][0]['changes'])
        self.assertEqual(self.all_bytes(), before)
        self.assertEqual(self.app.read_bytes(), b'# unrelated application\n')

    def test_list_orders_by_execution_time_with_timezone_normalization_and_stable_id_ties(self):
        first, _ = self.record(at='2026-10-21T13:00:00+09:00')  # 04:00 UTC.
        second, _ = self.record(self.next_config(), at='2026-10-21T05:00:00Z')
        third, _ = self.record(self.next_config('Third', 'third'), at='2026-10-21T05:00:00Z')
        query = self.history()
        expected = sorted([second, third], reverse=True) + [first]
        self.assertEqual([item['changeSetId'] for item in query.list_changes()['items']], expected)
        page = query.list_changes(limit=1, offset=1)
        self.assertEqual([item['changeSetId'] for item in page['items']], expected[1:2])
        self.assertEqual(page['total'], 3)
        self.assertTrue(page['hasMore'])
        self.assertFalse(query.list_changes(limit=2, offset=2)['hasMore'])
        self.assertEqual(query.list_changes(offset=10)['items'], [])

    def test_invalid_pagination_and_ambiguous_filters_are_rejected(self):
        query = self.history()
        for kwargs in ({'limit': 0}, {'limit': 101}, {'limit': True}, {'limit': 1.5},
                       {'offset': -1}, {'offset': False}, {'target_id': 'project'},
                       {'entity': 'unknown'}, {'node_id': 'n_foundation', 'entity': 'node'},
                       {'entity': 'config', 'target_id': ''}):
            with self.subTest(kwargs=kwargs), self.assertRaises(HistoryError) as caught:
                query.list_changes(**kwargs)
            self.assertEqual(caught.exception.code, 'INVALID_QUERY')

    def test_ref_filter_keeps_the_changesets_that_carry_the_ticket(self):
        ticket = {**self.proposal, 'proposalId': 'prop_JIRA-123-1', 'externalRefs': ['JIRA-123', 'gh:org/repo#12']}
        ticketed, _ = self.record(ticket)
        plain, _ = self.record(self.next_config())
        query = self.history()
        items = {item['changeSetId']: item for item in query.list_changes()['items']}
        self.assertEqual((items[ticketed]['externalRefs'], items[plain]['externalRefs']),
                         (['JIRA-123', 'gh:org/repo#12'], []))
        for ref in ('JIRA-123', 'gh:org/repo#12'):
            self.assertEqual([item['changeSetId'] for item in query.list_changes(ref=ref)['items']], [ticketed])
        self.assertEqual(query.list_changes(ref='JIRA-12')['total'], 0)  # exact membership, not a prefix
        self.assertEqual(query.list_changes(ref='JIRA-123', entity='config')['total'], 1)
        self.assertEqual(query.list_changes(ref='JIRA-123', node_id='n_foundation')['total'], 0)
        self.assertEqual(query.list_changes(ref='JIRA-123', summary=True)['items'][0]['externalRefs'],
                         ['JIRA-123', 'gh:org/repo#12'])
        for bad in ('', 7):
            with self.subTest(ref=bad), self.assertRaises(HistoryError) as caught:
                query.list_changes(ref=bad)
            self.assertEqual(caught.exception.code, 'INVALID_QUERY')
        output = io.StringIO()
        with redirect_stdout(output):
            status = cli_main(['--project', str(self.project), 'log', '--ref', 'JIRA-123', '--summary'])
        listing = json.loads(output.getvalue())
        self.assertEqual((status, listing['total'], listing['items'][0]['changeSetId']), (0, 1, ticketed))
        self.assertEqual(listing['items'][0]['externalRefs'], ['JIRA-123', 'gh:org/repo#12'])

    def test_entity_filters_and_config_change_do_not_invent_node_associations(self):
        change_id, _ = self.record()
        query = self.history()
        self.assertEqual(query.list_changes(node_id='n_foundation')['items'], [])
        self.assertEqual(query.list_changes(node_id='n_missing')['items'], [])
        item = query.list_changes(entity='config', target_id='project')['items'][0]
        self.assertEqual(item['changeSetId'], change_id)
        self.assertIn('operation', item['matches'])
        self.assertEqual(query.list_changes(entity='edge')['items'], [])
        self.assertEqual(query.diff(change_id, entity='node')['files'], [])

    def test_node_history_includes_impacts_without_claiming_the_node_was_modified(self):
        change_id, _ = self.record(self.mixed_proposal())
        item = self.history().list_changes(node_id='n_consumer')['items'][0]
        self.assertEqual(item['changeSetId'], change_id)
        self.assertIn('impact', item['matches'])
        self.assertNotIn('operation', item['matches'])
        self.assertNotIn('n_consumer', [op['targetId'] for op in item['operations']])
        self.assertEqual(self.history().diff(change_id, entity='node', target_id='n_consumer')['files'], [])

    def test_deleted_view_is_still_queryable_and_remembers_its_node_references(self):
        proposal = self.proposal_with([self.delete()])
        change_id, _ = self.record(proposal)
        self.assertFalse((self.project / 'model/views/v_overview.json').exists())
        query = self.history()
        self.assertEqual(query.list_changes(entity='view', target_id='v_overview')['total'], 1)
        item = query.list_changes(node_id='n_foundation')['items'][0]
        self.assertIn('view_reference', item['matches'])
        self.assertEqual(query.trace(change_id)['changeSet']['operations'][0]['action'], 'delete')

    def test_history_does_not_require_the_current_model_to_be_valid_or_entities_to_exist(self):
        change_id, _ = self.record(self.mixed_proposal())
        (self.project / 'model/nodes/n_foundation.json').write_bytes(b'{broken current JSON')
        (self.project / 'model/nodes/n_consumer.json').unlink()
        query = self.history()
        self.assertEqual(query.list_changes(node_id='n_consumer')['total'], 1)
        self.assertTrue(query.diff(change_id)['available'])
        self.assertEqual(query.trace(change_id)['changeSet']['status'], 'applied')

    def test_query_instance_is_a_snapshot_and_a_new_instance_sees_later_commits(self):
        change_id, _ = self.record()
        query = self.history()
        self.record(self.next_config())
        self.assertEqual(query.list_changes()['total'], 1)
        self.assertEqual(self.history().list_changes()['total'], 2)
        self.assertEqual(query.diff(change_id), self.history().diff(change_id))

    def test_actual_history_filenames_are_independent_of_change_ids(self):
        change_id, _ = self.record()
        path = self.project / f'changes/{change_id}.json'
        path.rename(path.with_name('renamed-history.json'))
        self.assertEqual(self.history().trace(change_id)['source'], 'changeset')
        self.assertTrue(self.history().diff(change_id)['available'])


class HistoryDiffTests(HistoryProjectCase):
    def test_committed_snapshot_returns_only_checked_model_data_and_is_isolated(self):
        change_id, transaction = self.record(self.mixed_proposal())
        query = self.history()
        evidence = query.committed_snapshot(change_id)
        self.assertEqual(evidence['transactionId'], transaction)
        self.assertEqual(len(evidence['files']), 5)
        self.assertEqual({f['entity'] for f in evidence['files']}, {'node', 'edge', 'view', 'config'})
        self.assertTrue(all(f['path'] == 'config.json' or f['path'].startswith('model/') for f in evidence['files']))
        evidence['files'][0]['after'].clear()
        self.assertTrue(query.committed_snapshot(change_id)['files'][0]['after'])

    def test_uncommitted_records_cannot_supply_restoration_snapshots(self):
        plan = self.compile()
        self.write(f'changes/{plan["id"]}.json', plan)
        with self.assertRaises(HistoryError) as caught:
            self.history().committed_snapshot(plan['id'])
        self.assertEqual(caught.exception.code, 'HISTORY_UNAVAILABLE')

    def test_diff_uses_recorded_bytes_after_later_changes_and_reports_revision_hashes(self):
        change_id, transaction = self.record()
        diff = self.history().diff(change_id)
        self.record(self.next_config())
        self.assertEqual(self.history().diff(change_id), diff)
        item = diff['files'][0]
        self.assertEqual(item['path'], 'config.json')
        self.assertEqual((item['beforeRevision'], item['afterRevision']), (1, 2))
        self.assertEqual({c['path'] for c in item['changes']}, {'/project/name', '/revision'})
        name = next(c for c in item['changes'] if c['path'] == '/project/name')
        self.assertEqual(name['after'], 'Renamed project')
        manifest = engine.load_manifest(self.project, transaction)
        raw = next(f for f in manifest['files'] if f['path'] == 'config.json')
        self.assertEqual(item['beforeHash'], raw['beforeHash'])
        self.assertEqual(item['afterHash'], raw['afterHash'])

    def test_create_delete_root_diffs_and_entity_filter_preserve_absence(self):
        created, _ = self.record(self.mixed_proposal())
        diff = self.history().diff(created, entity='node')
        new = next(f for f in diff['files'] if f['action'] == 'create')
        self.assertIsNone(new['beforeRevision'])
        self.assertIsNone(new['beforeHash'])
        self.assertEqual(new['changes'][0]['path'], '')
        self.assertFalse(new['changes'][0]['beforeExists'])
        self.assertNotIn('before', new['changes'][0])
        self.assertEqual(new['changes'][0]['after']['id'], new['targetId'])
        deletion = self.proposal_with([self.delete()], 'delete_view')
        deleted, _ = self.record(deletion)
        item = self.history().diff(deleted, entity='view', target_id='v_overview')['files'][0]
        self.assertIsNone(item['afterHash'])
        self.assertIsNone(item['afterRevision'])
        self.assertEqual(item['changes'][0]['kind'], 'removed')
        self.assertFalse(item['changes'][0]['afterExists'])
        self.assertEqual(item['changes'][0]['before']['id'], 'v_overview')

    def test_diff_distinguishes_null_absence_boolean_numbers_and_escaped_pointers(self):
        path = 'model/nodes/n_foundation.json'
        node = self.read(path)
        node['content'] = {'flag': True, 'nothing': None, 'slash/~': 'old', 'list': [0, 1]}
        self.write(path, node)
        proposal = self.proposal_with([self.operation('update_node', nodeId='n_foundation', expectedRevision=1, changes=[
            {'op': 'replace', 'path': '/content/flag', 'value': 1},
            {'op': 'remove', 'path': '/content/nothing'},
            {'op': 'add', 'path': '/content/added', 'value': None},
            {'op': 'replace', 'path': '/content/slash~1~0', 'value': 'new'},
            {'op': 'add', 'path': '/content/list/0', 'value': 9},
        ])])
        change_id, _ = self.record(proposal)
        changes = {c['path']: c for c in self.history().diff(change_id)['files'][0]['changes']}
        self.assertIs(changes['/content/flag']['before'], True)
        self.assertIs(type(changes['/content/flag']['after']), int)
        self.assertTrue(changes['/content/nothing']['beforeExists'])
        self.assertFalse(changes['/content/nothing']['afterExists'])
        self.assertIsNone(changes['/content/added']['after'])
        self.assertFalse(changes['/content/added']['beforeExists'])
        self.assertEqual(changes['/content/slash~1~0']['after'], 'new')
        self.assertEqual(changes['/content/list']['before'], [0, 1])
        self.assertEqual(changes['/content/list']['after'], [9, 0, 1])
        self.assertNotIn('/content/list/0', changes)

    def test_noop_content_edit_diff_only_reports_core_revision_change(self):
        node = self.read('model/nodes/n_foundation.json')
        proposal = self.proposal_with([self.operation('update_node', nodeId=node['id'], expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/content', 'value': node['content']}])])
        change_id, _ = self.record(proposal)
        self.assertEqual([c['path'] for c in self.history().diff(change_id)['files'][0]['changes']], ['/revision'])

    def test_lifecycle_side_effect_is_in_diff_and_trace_without_semantic_verification(self):
        path = 'model/nodes/n_foundation.json'
        node = self.read(path)
        node['lifecycle'] = 'approved'
        self.write(path, node)
        change_id, _ = self.record(self.mixed_proposal())
        query = self.history()
        item = query.diff(change_id, entity='node', target_id='n_foundation')['files'][0]
        state = next(c for c in item['changes'] if c['path'] == '/lifecycle')
        self.assertEqual((state['before'], state['after']), ('approved', 'draft'))
        trace = query.trace(change_id)
        self.assertEqual(trace['lifecycleChanges'][0]['reason'], 'content_changed')
        self.assertEqual(trace['validationReport']['scope'], {
            'structural': 'passed', 'semantic': 'unverified', 'implementation': 'unverified',
        })

    def test_planned_and_unjournaled_applied_records_do_not_have_invented_diffs(self):
        for status in ('awaiting_approval', 'applied'):
            with self.subTest(status=status):
                plan = self.compile()
                plan['id'] = f'chg_unjournaled_{status}'
                plan['status'] = status
                self.write(f'changes/{plan["id"]}.json', plan)
                query = self.history()
                diff = query.diff(plan['id'])
                self.assertFalse(diff['available'])
                self.assertEqual(diff['files'], [])
                trace = query.trace(plan['id'])
                self.assertEqual(trace['changeSet']['status'], status)
                self.assertEqual(trace['executionStatus'], 'not_recorded')
                self.assertIsNone(trace['validationReport'])
                self.assertIsNone(trace['approvalRequirement'])
                self.assertTrue(trace['warnings'])


class HistoryTraceTests(HistoryProjectCase):
    def test_trace_keeps_approval_reason_and_operation_causality_exactly_as_recorded(self):
        change = self.compile(self.mixed_proposal())
        node = next(op for op in change['operations'] if op['entity'] == 'node' and op['action'] == 'create')
        edge = next(op for op in change['operations'] if op['entity'] == 'edge')
        edge['causedByOperationId'] = node['id']
        change['gitCommits'] = ['a' * 40]
        prepared = prepare_apply(self.project, change)
        result = self.apply(prepared)
        trace = self.history().trace(change['id'])
        self.assertEqual(trace['operationLinks'], [{'from': node['id'], 'to': edge['id']}])
        self.assertEqual(trace['approvalRequirement'], prepared['approvalRequirement'])
        self.assertEqual(trace['changeSet']['trigger'], change['trigger'])
        self.assertEqual(trace['changeSet']['approval']['approvedBy'], 'test-human')
        self.assertEqual(trace['changeSet']['gitCommits'], ['a' * 40])
        self.assertEqual(trace['transactions'][0]['transactionId'], result['transactionId'])
        self.assertEqual(trace['transactions'][0]['requestHash'], prepared['requestHash'])

    def test_shared_target_or_chronology_does_not_create_cross_changeset_causal_links(self):
        first, _ = self.record()
        second, _ = self.record(self.next_config())
        self.assertEqual(self.history().trace(first)['relatedChangeSets'], [])
        self.assertEqual(self.history().trace(second)['relatedChangeSets'], [])

    def test_explicit_reverts_links_are_read_without_executing_or_inventing_targets(self):
        change_id, _ = self.record()
        recorded = self.compile(self.next_config())
        recorded['reverts'] = change_id
        self.write(f'changes/{recorded["id"]}.json', recorded)
        query = self.history()
        link = {'type': 'reverts', 'from': recorded['id'], 'to': change_id, 'targetAvailable': True}
        self.assertEqual(query.trace(change_id)['relatedChangeSets'], [link])
        self.assertEqual(query.trace(recorded['id'])['relatedChangeSets'], [link])
        recorded['reverts'] = 'chg_missing'
        self.write(f'changes/{recorded["id"]}.json', recorded)
        self.assertFalse(self.history().trace(recorded['id'])['relatedChangeSets'][0]['targetAvailable'])

    def test_unmodified_historical_edge_version_is_explicitly_unavailable(self):
        change_id, _ = self.record(self.mixed_proposal())
        edge = self.read('model/edges/e_consumer.json')
        edge.update(revision=9, status='rejected', reason='A later external change')
        self.write('model/edges/e_consumer.json', edge)
        impact = self.history().trace(change_id)['impactEvidence'][0]
        self.assertEqual(impact['nodeId'], 'n_consumer')
        self.assertEqual(impact['decision'], 'review')
        evidence = impact['edgeEvidence'][0]
        self.assertEqual(evidence['edgeId'], 'e_consumer')
        self.assertFalse(evidence['snapshotAvailable'])
        self.assertNotIn('after', evidence)


class HistoryEdgeTests(EdgeProjectCase):
    def test_rewired_then_deleted_edge_keeps_old_and_new_endpoints_and_historical_versions(self):
        proposal = self.rewire()
        proposal['operations'].append({
            'opId': 'op_change_dependency', 'action': 'update_node', 'nodeId': 'n_old_dependency',
            'expectedRevision': 1, 'reason': 'Change the old dependency too', 'basis': 'user_explicit',
            'changes': [{'op': 'replace', 'path': '/content/old', 'value': 'Changed intent'}],
        })
        prepared = self.prepared(proposal)
        result = self.apply(prepared)
        change_id = result['changeSetId']
        original_diff = HistoryQuery(self.project).diff(change_id)
        deletion = deepcopy(proposal)
        deletion['proposalId'] = 'prop_delete_edge'
        deletion['operations'] = [{
            'opId': 'op_unlink', 'action': 'unlink_nodes', 'edgeId': 'e_target', 'expectedRevision': 2,
            'basis': 'user_explicit', 'reason': 'Remove the relation',
        }]
        self.apply(self.prepared(deletion))
        query = HistoryQuery(self.project)
        self.assertEqual(query.diff(change_id), original_diff)
        self.assertEqual(query.list_changes(entity='edge', target_id='e_target')['total'], 2)
        for nid in ('n_old_source', 'n_old_dependency', 'n_new_source', 'n_new_dependency'):
            self.assertIn(change_id, [item['changeSetId'] for item in query.list_changes(node_id=nid)['items']])
        trace = query.trace(change_id)
        impacted = next(item for item in trace['impactEvidence'] if item['nodeId'] == 'n_old_source')
        evidence = next(item for item in impacted['edgeEvidence'] if item['edgeId'] == 'e_target')
        self.assertTrue(evidence['snapshotAvailable'])
        self.assertEqual((evidence['before']['from'], evidence['before']['to']), ('n_old_source', 'n_old_dependency'))
        self.assertEqual((evidence['after']['from'], evidence['after']['to']), ('n_new_source', 'n_new_dependency'))


class HistoryIntegrityTests(HistoryProjectCase):
    def test_rolled_back_attempt_is_visible_but_has_no_committed_diff(self):
        prepared = self.prepared(self.mixed_proposal())
        transaction = self.crash_after(prepared, 3)
        self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
        query = self.history()
        row = query.list_changes()['items'][0]
        self.assertEqual(row['source'], 'attempt')
        self.assertEqual(row['executionStatus'], 'rolled_back')
        self.assertEqual(row['transactions'][0]['status'], 'rolled_back')
        self.assertFalse(query.diff(row['changeSetId'])['available'])
        trace = query.trace(row['changeSetId'])
        self.assertIsNone(trace['validationReport'])
        self.assertEqual(trace['transactions'][0]['approvalRequirement'], prepared['approvalRequirement'])
        self.assertEqual(trace['transactions'][0]['preparedImpacts'], prepared['impacts'])

    def test_retry_groups_attempts_and_uses_only_the_committed_snapshot_for_diff(self):
        prepared = self.prepared()
        old = self.crash_after(prepared, 1)
        recover_transaction(self.project, old)
        new = deepcopy(prepared['changeSet'])
        new['operations'][0]['patch'][0]['value'] = 'Successful retry'
        result = self.apply(prepare_apply(self.project, new))
        query = self.history()
        self.assertEqual(query.list_changes()['total'], 1)
        trace = query.trace(result['changeSetId'])
        self.assertEqual({run['status'] for run in trace['transactions']}, {'committed', 'rolled_back'})
        self.assertEqual(len({run['requestHash'] for run in trace['transactions']}), 2)
        self.assertEqual(trace['executionStatus'], 'committed')
        diff = query.diff(result['changeSetId'])
        self.assertEqual(diff['transactionId'], result['transactionId'])
        self.assertEqual(next(c['after'] for c in diff['files'][0]['changes'] if c['path'] == '/project/name'), 'Successful retry')

    def test_node_touched_only_in_a_failed_attempt_is_not_labeled_as_a_committed_edit(self):
        prepared = self.prepared(self.mixed_proposal())
        transaction = self.crash_after(prepared, 3)
        recover_transaction(self.project, transaction)
        retry = self.compile()
        retry['id'] = prepared['changeSet']['id']
        self.apply(prepare_apply(self.project, retry))
        query = self.history()
        row = query.list_changes(node_id='n_foundation')['items'][0]
        self.assertEqual(row['executionStatus'], 'committed')
        self.assertIn('attempt_operation', row['matches'])
        self.assertNotIn('operation', row['matches'])
        self.assertEqual(query.diff(retry['id'], entity='node')['files'], [])

    def test_failed_write_error_is_retained_without_claiming_success_or_validation(self):
        prepared = self.prepared()
        with patch.object(engine, 'write_file', side_effect=OSError('injected disk failure')):
            result = self.apply(prepared)
        self.assertEqual(result['status'], 'rolled_back')
        trace = self.history().trace(result['changeSetId'])
        self.assertEqual(trace['transactions'][0]['error']['message'], 'injected disk failure')
        self.assertEqual(trace['executionStatus'], 'rolled_back')
        self.assertIsNone(trace['validationReport'])

    def test_incomplete_transaction_blocks_history_until_recovery(self):
        prepared = self.prepared()
        transaction = self.crash_after(prepared, 2)
        with self.assertRaises(RecoveryRequiredError):
            self.history()
        recover_transaction(self.project, transaction)
        self.assertEqual(self.history().list_changes()['items'][0]['executionStatus'], 'rolled_back')

    def test_missing_canonical_history_uses_journal_evidence_without_repairing_files(self):
        change_id, _ = self.record()
        path = self.project / f'changes/{change_id}.json'
        path.unlink()
        before = self.all_bytes()
        trace = self.history().trace(change_id)
        self.assertEqual(trace['source'], 'journal')
        self.assertEqual(trace['changeSet']['status'], 'applied')
        self.assertTrue(trace['warnings'])
        self.assertTrue(self.history().diff(change_id)['available'])
        self.assertEqual(self.all_bytes(), before)

    def test_missing_or_changed_validation_file_does_not_replace_its_historical_snapshot(self):
        change_id, transaction = self.record()
        path = self.project / f'validations/{transaction}.json'
        expected = self.read(f'validations/{transaction}.json')
        for data in (None, b'{broken or external report'):
            if data is None:
                path.unlink()
            else:
                path.write_bytes(data)
            trace = self.history().trace(change_id)
            self.assertEqual(trace['validationReport'], expected)
            self.assertEqual(any('Validation file is missing' in w for w in trace['warnings']), data is None)

    def test_the_change_set_file_is_the_record_when_it_exists(self):
        change_id, _ = self.record()
        history = self.read(f'changes/{change_id}.json')
        history['trigger']['reason'] = 'Externally rewritten reason'
        self.write(f'changes/{change_id}.json', history)
        before = self.all_bytes()
        trace = self.history().trace(change_id)
        self.assertEqual((trace['source'], trace['changeSet']['trigger']['reason']),
                         ('changeset', 'Externally rewritten reason'))
        self.assertTrue(self.history().diff(change_id)['available'])
        self.assertEqual(self.all_bytes(), before)

    def test_duplicate_history_ids_and_malformed_json_are_rejected(self):
        change_id, _ = self.record()
        history = self.read(f'changes/{change_id}.json')
        self.write('changes/duplicate.json', history)
        with self.assertRaises(HistoryError):
            self.history()
        (self.project / 'changes/duplicate.json').write_bytes(b'{invalid JSON')
        with self.assertRaises(HistoryError):
            self.history()

    def test_corrupt_manifest_checksum_is_refused_where_the_manifest_is_loaded(self):
        # The read gate checks only status and transactionId; manifestHash is load_manifest's check.
        change_id, transaction = self.record()
        path = f'transactions/{transaction}/manifest.json'
        manifest = self.read(path)
        manifest['createdAt'] = '2026-10-21T00:00:00Z'
        self.write(path, manifest)
        self.assert_evidence_rejected(change_id, transaction, 'manifest checksum mismatch')

    def assert_evidence_rejected(self, change_id, transaction, pattern='.'):
        """A corrupt committed journal is refused wherever its snapshots are used.

        Listing reads the derived index and the recorded ChangeSet file, so the
        journal's byte snapshots are checked on first use (trace/diff/committed
        snapshot/verify), never silently repaired or shown as a diff.
        """
        query = self.history()  # The gate re-indexes the rewritten manifest header first.
        before = self.all_bytes()
        listing = query.list_changes()
        self.assertEqual(listing['items'][0]['transactions'][0]['transactionId'], transaction)
        for method in (query.trace, query.diff, query.committed_snapshot, lambda _: query.verify(),
                       lambda _: query.list_changes(node_id='n_foundation'),
                       lambda _: self.history().verify()):
            with self.assertRaisesRegex(HistoryError, pattern) as caught:
                method(change_id)
            self.assertEqual(caught.exception.code, 'INVALID_HISTORY')
        self.assertEqual(self.all_bytes(), before)

    def test_listing_does_not_decode_journal_snapshots_and_lists_from_the_index(self):
        change_id, transaction = self.record()
        unpacks, loads = [], []
        original_unpack, original_load = engine.unpack, engine.load_manifest

        def counting_unpack(data):
            unpacks.append(data)
            return original_unpack(data)

        def counting_load(project, tx):
            loads.append(tx)
            return original_load(project, tx)
        with patch('inspan.core.history.unpack', counting_unpack), patch('inspan.core.history.load_manifest', counting_load):
            query = self.history()
            item = query.list_changes()['items'][0]
            self.assertEqual((loads, unpacks), ([], []))
            self.assertEqual(item['changeSetId'], change_id)
            self.assertEqual(item['transactions'][0]['transactionId'], transaction)
            self.assertTrue(item['snapshotsAvailable'])
            self.assertEqual(query.trace(change_id)['transactions'][0]['transactionId'], transaction)
            self.assertEqual(loads, [transaction])
            self.assertTrue(unpacks)
            query.diff(change_id)
            self.assertEqual(loads, [transaction])  # evidence is loaded and checked once per query

    def test_an_evidence_limit_bounds_what_is_kept_and_changes_no_answer(self):
        prepared = self.prepared(self.next_config('Crashed', 'crashed'))
        recover_transaction(self.project, self.crash_after(prepared, 1))  # an attempt that was rolled back
        made = [self.record(self.mixed_proposal(), at='2026-10-21T12:00:00Z')[0]]
        made += [self.record(self.next_config(f'Project {n}', f'limit{n}'), at=f'2026-10-21T13:0{n}:00Z')[0] for n in range(3)]
        whole, bounded = self.history(), HistoryQuery(self.project, evidence_limit=1)
        filters = [{'node_id': 'n_foundation'}, {'node_id': 'n_consumer'}, {'node_id': 'n_missing'}, {'entity': 'node'},
                   {'entity': 'edge'}, {'entity': 'view'}, {'entity': 'config', 'target_id': 'project'}]
        ids = [item['changeSetId'] for item in whole.list_changes()['items']]
        self.assertEqual(len(ids), 5)
        self.assertLessEqual(set(made), set(ids))
        for _ in range(2):  # the second round answers from what the first kept
            for query in filters:
                self.assertEqual(bounded.list_changes(**query), whole.list_changes(**query), query)
            self.assertTrue(any(item['matches'] for item in bounded.list_changes(node_id='n_foundation')['items']))
            for change_id in ids:
                self.assertEqual(bounded.trace(change_id), whole.trace(change_id))
                self.assertEqual(bounded.diff(change_id), whole.diff(change_id))
                self.assertLessEqual(len(bounded._evidence), 1)
                self.assertLessEqual(set(bounded._manifests),
                                     {run['transactionId'] for run in bounded._entries[change_id]['runs']})
        self.assertEqual(bounded.committed_snapshot(made[0]), whole.committed_snapshot(made[0]))
        self.assertEqual(len(whole._evidence), 4, 'without a limit every journal that was read is kept')
        with patch('inspan.core.history.load_manifest', side_effect=AssertionError('a journal was read again')):
            for query in filters:  # a filter needs each journal once per HistoryQuery, whatever was dropped since
                self.assertEqual(bounded.list_changes(**query), whole.list_changes(**query), query)
        for limit in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                HistoryQuery(self.project, evidence_limit=limit)

    def test_missing_index_is_rebuilt_and_a_tampered_index_cannot_hide_a_committed_journal(self):
        (self.project / 'cache').mkdir(exist_ok=True)  # init creates it; the derived index lives there
        change_id, transaction = self.record()
        index_path = self.project / 'cache/transactions-index.json'
        self.assertTrue(index_path.exists())
        index_path.unlink()
        self.assertEqual(self.history().list_changes()['items'][0]['executionStatus'], 'committed')
        self.assertIn(transaction, decode_json(index_path.read_bytes())['transactions'])
        index_path.write_bytes(b'{not an index')
        self.assertEqual(self.history().list_changes()['items'][0]['executionStatus'], 'committed')
        index = decode_json(index_path.read_bytes())
        index['transactions'][transaction]['status'] = 'rolled_back'
        index['transactions'][transaction]['mtime_ns'] = 0
        index_path.write_bytes(encode_json(index))
        self.assertEqual(self.history().list_changes()['items'][0]['executionStatus'], 'committed')

    def test_multiple_commits_for_one_changeset_are_ambiguous_and_rejected(self):
        _, transaction = self.record()
        manifest = engine.load_manifest(self.project, transaction)
        duplicate = deepcopy(manifest)
        duplicate['transactionId'] = 'tx_' + 'f' * 32
        engine.save_manifest(self.project, duplicate)
        with self.assertRaisesRegex(HistoryError, 'multiple committed transactions'):
            self.history()
