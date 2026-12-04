"""Quality observations must not become design truth or a hidden approval gate.

Confirmed graph + Artifact bindings -> active connectivity (Views are presentation).
Consumer --watchPaths--> dependency -> inspect the dependency's actual JSON values.
Whole snapshot first, output filter last: a selected Node retains outside context.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
import subprocess
import sys

from jsonschema import Draft202012Validator
from test_view_transactions import ViewProjectCase
from test_apply_engine import ROOT
from inspan.core.apply_engine import apply_changeset, prepare_apply, recover_transaction
from inspan.core.query import ModelQuery
from inspan.core.resources import schema_directory
from inspan.report.design_quality import inspect_quality, quality_documents
from inspan.core.model_store import decode_json, project_lock, RecoveryRequiredError
from inspan.core.node_trash import prepare_node_deletion, prepare_node_restore
from inspan.core.rollback import prepare_rollback


class QualityCase(ViewProjectCase):
    def check(self, node_id=None):
        result = inspect_quality(self.project, node_id)
        schema = decode_json((schema_directory() / 'quality-report.schema.json').read_bytes())
        Draft202012Validator(schema).validate(result)
        return result

    def findings(self, rule, node_id=None):
        return [f for f in self.check(node_id)['findings'] if f['ruleId'] == rule]

    def edit(self, path, **values):
        obj = self.read(path)
        obj.update(values)
        self.write(path, obj)

    def artifact(self, status):
        self.write('model/artifacts/a_code.json', {
            'schemaVersion': '0.0.1', 'id': 'a_code', 'revision': 1, 'path': 'unread-application.py',
            'bindings': [{'nodeId': 'n_product', 'relation': 'implements', 'status': status, 'reason': 'Implementation binding'}],
        })

    def all_bytes(self):
        return {p.relative_to(self.project).as_posix(): p.read_bytes()
                for p in self.project.rglob('*') if p.is_file()}


class QualityRulesTests(QualityCase):
    def test_empty_model_is_reported_without_quality_pass_or_invented_layers(self):
        snapshot = {'config.json': self.snapshot()['config.json']}
        report = quality_documents(snapshot)
        self.assertEqual(report['status'], 'reported')
        self.assertEqual(report['scope']['checkedNodeIds'], [])
        self.assertEqual(report['scope']['semantic'], 'unverified')
        self.assertEqual(report['scope']['implementation'], 'unverified')
        self.assertEqual(report['findings'], [])
        self.assertNotIn('score', report)

    def test_both_edge_ends_are_connected_and_views_do_not_hide_unconnected_design(self):
        self.assertEqual({f['targetId'] for f in self.findings('node.unconnected')},
                         {'n_product', 'n_architecture', 'n_unrelated'})
        self.assertEqual(ModelQuery(self.project).get_views('n_product')[0]['id'], 'v_overview')

    def test_node_filter_preserves_whole_graph_context_and_incident_findings(self):
        self.edit('model/edges/e_consumer.json', reason=' \n ')
        result = self.check('n_foundation')
        self.assertEqual(result['scope']['checkedNodeIds'], ['n_foundation'])
        self.assertEqual([f['ruleId'] for f in result['findings']], ['edge.reason_blank', 'node.unknown_type'])
        self.assertEqual(result['findings'][0]['nodeIds'], ['n_consumer', 'n_foundation'])
        self.assertEqual(self.findings('edge.reason_blank', 'n_unrelated'), [])

    def test_suggested_and_rejected_edges_do_not_count_as_confirmed_connections(self):
        self.edit('model/edges/e_consumer.json', status='rejected')
        self.assertEqual(len(self.findings('node.unconnected')), 5)
        self.assertEqual(self.findings('node.suggested_only'), [])
        self.assertEqual(self.check()['summary'], {'confirmedEdgeCount': 0, 'suggestedEdgeCount': 0,
                                                   'findingCounts': {'warning': 10, 'info': 0}})

    def test_suggested_only_nodes_are_info_level_and_counted_separately_from_unconnected(self):
        self.edit('model/edges/e_consumer.json', status='suggested')
        report = self.check()
        self.assertEqual({f['targetId'] for f in self.findings('node.unconnected')},
                         {'n_product', 'n_architecture', 'n_unrelated'})
        pending = self.findings('node.suggested_only')
        self.assertEqual([(f['targetId'], f['severity'], f['path']) for f in pending],
                         [('n_consumer', 'info', ''), ('n_foundation', 'info', '')])
        self.assertEqual(report['summary'], {'confirmedEdgeCount': 0, 'suggestedEdgeCount': 1,
                                             'findingCounts': {'warning': 8, 'info': 2}})
        self.assertEqual(report['ruleSetVersion'], '0.0.1')
        # Suggested Artifact bindings are not Edges: they neither connect nor count as pending.
        self.artifact('suggested')
        self.assertEqual(len(self.findings('node.unconnected', 'n_product')), 1)
        self.assertEqual(self.findings('node.suggested_only', 'n_product'), [])
        self.edit('model/edges/e_consumer.json', status='confirmed')
        self.assertEqual(self.findings('node.suggested_only'), [])
        self.assertEqual(self.check()['summary']['confirmedEdgeCount'], 1)

    def test_unknown_type_is_an_advisory_warning_from_the_bundled_catalog(self):
        catalog = decode_json((schema_directory() / 'type-catalog.json').read_bytes())
        self.assertEqual(sorted(catalog['layers']), [f'L{i}' for i in range(7)])
        for layer, kind, expected in (
            ('L1', 'domain_rule', False), ('L2', 'requirement', False), ('L6', 'feature_spec', False),
            ('L1', 'requirement', True), ('L2', 'custom_type', True), ('L0', 'design_rule', True),
        ):
            with self.subTest(layer=layer, kind=kind):
                self.edit('model/nodes/n_product.json', layer=layer, type=kind)
                results = self.findings('node.unknown_type', 'n_product')
                self.assertEqual(bool(results), expected)
                if results:
                    self.assertEqual((results[0]['severity'], results[0]['path']), ('warning', '/type'))
                    self.assertIn(repr(kind), results[0]['message'])
        # The catalog is advisory: validation still passes and the report stays `reported`.
        self.assertEqual(self.check()['status'], 'reported')
        self.assertEqual(self.check()['validation']['errors'], [])

    def test_confirmed_related_to_counts_as_connection_without_propagation(self):
        self.edit('model/edges/e_consumer.json', type='related_to')
        self.assertEqual(self.findings('node.unconnected', 'n_foundation'), [])
        self.assertEqual(ModelQuery(self.project).impact('n_foundation'), [])

    def test_artifact_connection_uses_confirmed_binding_without_reading_application_files(self):
        self.artifact('suggested')
        self.assertEqual(len(self.findings('node.unconnected', 'n_product')), 1)
        self.artifact('confirmed')
        self.assertEqual(self.findings('node.unconnected', 'n_product'), [])
        self.assertFalse((self.project.parent / 'unread-application.py').exists())
        self.assertEqual(self.check()['scope']['implementation'], 'unverified')

    def test_deprecated_nodes_and_their_edges_are_excluded_but_live_consumer_is_checked(self):
        self.edit('model/nodes/n_foundation.json', lifecycle='deprecated')
        self.edit('model/edges/e_consumer.json', reason=' ', watchPaths=['/missing'])
        report = self.check()
        self.assertEqual(report['scope']['excludedDeprecatedNodeIds'], ['n_foundation'])
        self.assertEqual(len(self.findings('node.unconnected', 'n_consumer')), 1)
        self.assertFalse(any(f['entity'] == 'edge' for f in report['findings']))
        self.assertEqual(self.check('n_foundation')['findings'], [])
        self.assertEqual(self.check('n_foundation')['scope']['checkedNodeIds'], [])

    def test_reason_blank_warns_for_active_non_rejected_edges_and_not_short_reasons(self):
        for status, count in (('confirmed', 1), ('suggested', 1), ('rejected', 0)):
            with self.subTest(status=status):
                self.edit('model/edges/e_consumer.json', status=status, reason=' \n\t　')
                results = self.findings('edge.reason_blank')
                self.assertEqual(len(results), count)
                if results:
                    self.assertEqual((results[0]['targetId'], results[0]['path'], results[0]['revision']),
                                     ('e_consumer', '/reason', 1))
        self.edit('model/edges/e_consumer.json', status='confirmed', reason='규칙')
        self.assertEqual(self.findings('edge.reason_blank'), [])

    def test_watch_paths_resolve_to_dependency_not_consumer(self):
        self.edit('model/nodes/n_consumer.json', content={'consumerOnly': 'present'})
        self.edit('model/edges/e_consumer.json', watchPaths=['/content/consumerOnly', '/content/description'])
        results = self.findings('edge.watch_path_missing')
        self.assertEqual([f['path'] for f in results], ['/watchPaths/0'])
        self.assertIn('n_foundation', results[0]['message'])

    def test_watch_pointer_root_escaping_arrays_null_false_and_zero_are_present(self):
        self.edit('model/nodes/n_foundation.json', content={
            'a/b': {'~key': [None, False, 0, '']}, '': {'01': 'dictionary keys may have leading zeros'},
        })
        pointers = ['', '/content', '/content/a~1b/~0key/0', '/content/a~1b/~0key/1',
                    '/content/a~1b/~0key/2', '/content/a~1b/~0key/3', '/content//01']
        self.edit('model/edges/e_consumer.json', watchPaths=pointers)
        self.assertEqual(self.findings('edge.watch_path_missing'), [])

    def test_watch_pointer_rejects_absent_values_bad_array_indices_and_primitive_children(self):
        self.edit('model/nodes/n_foundation.json', content={'values': [0]})
        pointers = ['/absent', '/content/values/1', '/content/values/-', '/content/values/01',
                    '/content/values/-1', '/content/values/０', '/content/values/',
                    '/content/values/0/child', '/content/values/' + '9' * 5000]
        self.edit('model/edges/e_consumer.json', watchPaths=pointers)
        self.assertEqual([f['path'] for f in self.findings('edge.watch_path_missing')],
                         [f'/watchPaths/{i}' for i in range(len(pointers))])

    def test_suggested_watch_paths_are_checked_but_rejected_paths_are_not(self):
        for status, expected in (('suggested', 1), ('rejected', 0)):
            with self.subTest(status=status):
                self.edit('model/edges/e_consumer.json', status=status, watchPaths=['/future'])
                self.assertEqual(len(self.findings('edge.watch_path_missing')), expected)

    def test_invalid_schema_or_reference_stops_quality_without_downgrading_errors(self):
        before = self.snapshot()
        self.edit('model/edges/e_consumer.json', to='n_absent')
        report = self.check()
        self.assertEqual(report['status'], 'not_checked')
        self.assertEqual(report['findings'], [])
        self.assertTrue(report['validation']['errors'])
        self.assertEqual(report['scope']['checkedNodeIds'], [])
        self.write('model/edges/e_consumer.json', decode_json(before['model/edges/e_consumer.json']))
        self.artifact('confirmed')
        artifact = self.read('model/artifacts/a_code.json')
        artifact['bindings'][0]['reason'] = ' '
        self.write('model/artifacts/a_code.json', artifact)
        self.assertEqual(self.check()['status'], 'not_checked')

    def test_selected_content_schema_error_is_not_reclassified_as_advisory(self):
        self.edit('model/nodes/n_product.json', type='requirement')
        config = self.read('config.json')
        config['validation'] = {'contentSchemas': [dict(layer='L2', type='requirement',
            schemaId='core.acceptance-criteria', version='0.0.1')]}
        self.write('config.json', config)
        report = self.check()
        self.assertEqual(report['status'], 'not_checked')
        self.assertIn('acceptanceCriteria', ' '.join(report['validation']['errors']))
        self.assertEqual(report['findings'], [])

    def test_invalid_json_is_reported_as_structure_error(self):
        (self.project / 'model/nodes/n_product.json').write_bytes(b'{broken')
        report = self.check()
        self.assertEqual(report['status'], 'not_checked')
        self.assertTrue(report['validation']['errors'])

    def test_unknown_or_invalid_node_filter_is_an_input_error(self):
        for node_id in ('n_absent', '', '#', 'n_x', 'n_' + 'a' * 65, 1, []):
            with self.subTest(node_id=node_id), self.assertRaises((KeyError, ValueError)):
                inspect_quality(self.project, node_id)

    def test_reports_are_stable_isolated_and_do_not_mutate_input(self):
        snapshot = self.snapshot()
        before = deepcopy(snapshot)
        first = quality_documents(snapshot)
        self.assertEqual(first, quality_documents(dict(reversed(list(snapshot.items())))))
        first['findings'].clear()
        self.assertTrue(quality_documents(snapshot)['findings'])
        self.assertEqual(snapshot, before)

    def test_validation_precedes_unknown_node_lookup_but_not_malformed_filter_rejection(self):
        (self.project / 'model/nodes/n_product.json').write_bytes(b'{broken')
        self.assertEqual(self.check('n_absent')['status'], 'not_checked')
        with self.assertRaises(ValueError):
            inspect_quality(self.project, '#')

    def test_determinism_includes_cycle_warnings_and_structural_errors(self):
        self.write('model/edges/e_cycle.json', {
            **self.read('model/edges/e_consumer.json'), 'id': 'e_cycle',
            'from': 'n_foundation', 'to': 'n_consumer',
        })
        snapshot = self.snapshot()
        report = quality_documents(snapshot)
        self.assertTrue(any('cyclic' in w for w in report['validation']['warnings']))
        self.assertEqual(report, quality_documents(dict(reversed(list(snapshot.items())))))
        self.edit('model/nodes/n_product.json', content={})
        self.edit('model/nodes/n_unrelated.json', layer='L9')
        snapshot = self.snapshot()
        self.assertEqual(quality_documents(snapshot), quality_documents(dict(reversed(list(snapshot.items())))))


class QualityConnectionsTests(QualityCase):
    def test_read_preserves_every_file_and_a_prepared_approval_request(self):
        prepared = self.prepared()
        before = self.all_bytes()
        self.assertTrue(self.check()['findings'])
        self.assertEqual(self.all_bytes(), before)
        self.assertEqual(prepare_apply(self.project, prepared['changeSet']), prepared)
        self.assertEqual(self.apply(prepared)['status'], 'applied')

    def test_warnings_never_add_an_approval_requirement_in_autonomous_mode(self):
        self.policy('autonomous', requiresExplicitApprovalFor=[])
        proposal = self.proposal_with([self.node_create()])
        prepared = self.prepared(proposal)
        self.assertTrue(self.check()['findings'])
        self.assertFalse(prepared['approvalRequirement']['required'])
        self.assertEqual(apply_changeset(self.project, prepared)['status'], 'applied')

    def test_field_and_watch_updates_then_rollback_recompute_without_storing_quality(self):
        before = self.check()
        proposal = self.proposal_with([self.operation('update_edge', edgeId='e_consumer', expectedRevision=1,
            changes=[{'op': 'add', 'path': '/watchPaths', 'value': ['/content/future']}])])
        source = self.apply(self.prepared(proposal))
        self.assertEqual(len(self.findings('edge.watch_path_missing')), 1)
        self.assertNotEqual(self.check()['basisHash'], before['basisHash'])
        self.apply(prepare_rollback(self.project, source['changeSetId'], 'Restore the observed connection'))
        self.assertEqual(self.findings('edge.watch_path_missing'), [])
        self.assertEqual(self.check()['findings'], before['findings'])
        self.assertFalse((self.project / 'quality').exists())

    def test_explicit_link_fix_removes_only_the_affected_isolation_findings(self):
        before = self.findings('node.unconnected')
        proposal = self.proposal_with([self.operation('link_nodes', **{
            'from': 'n_product', 'to': 'n_architecture', 'type': 'depends_on'})])
        self.apply(self.prepared(proposal))
        self.assertEqual({f['targetId'] for f in before}, {'n_product', 'n_architecture', 'n_unrelated'})
        self.assertEqual([f['targetId'] for f in self.findings('node.unconnected')], ['n_unrelated'])

    def test_trash_restore_and_permanent_erasure_follow_live_scope(self):
        self.apply(prepare_node_deletion(self.project, 'n_unrelated'))
        self.assertNotIn('n_unrelated', self.check()['scope']['checkedNodeIds'])
        entry = ModelQuery(self.project).get_trash()[0]
        self.apply(prepare_node_restore(self.project, entry['id']))
        self.assertEqual(self.findings('node.unconnected', 'n_unrelated')[0]['revision'], 2)
        self.apply(prepare_node_deletion(self.project, 'n_unrelated', permanent=True))
        self.assertNotIn('n_unrelated', self.check()['scope']['checkedNodeIds'])
        with self.assertRaises(KeyError):
            self.check('n_unrelated')

    def test_pending_transactions_and_store_lock_block_quality_like_other_core_reads(self):
        with project_lock(self.project):
            result = subprocess.run([sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan', 'quality',
                '--project', str(self.project), '--wait', '0'], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 75)
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'STORE_BUSY')
        before = self.check()
        transaction = self.crash_after(self.prepared(), 1)
        with self.assertRaises(RecoveryRequiredError):
            inspect_quality(self.project)
        self.assertEqual(recover_transaction(self.project, transaction)['status'], 'rolled_back')
        self.assertEqual(self.check(), before)

    def test_todolist_is_reported_without_editing_the_example(self):
        example = ROOT / 'tests/fixtures/todolist/.inspan'
        before = {p.relative_to(example): p.read_bytes() for p in example.rglob('*') if p.is_file()}
        report = inspect_quality(example)
        self.assertEqual(report['status'], 'reported')
        self.assertEqual(before, {p.relative_to(example): p.read_bytes() for p in example.rglob('*') if p.is_file()})
