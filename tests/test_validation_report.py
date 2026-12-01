"""Validation report: rows for written live Nodes, coverage for every live Node.

A Config operation lists every live Node. Erasing a Node no report names leaves new journals
byte-identical; erasing a listed Node drops its row and keeps the coverage counts.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy

from test_rollback import RollbackProjectCase
from test_content_validation import binding, settings
from inspan.core.apply_engine import ApplyError, load_manifest, validate_contract
from inspan.core.query import ModelQuery
from inspan.core.resources import SCHEMA_VERSION, schema_directory
from inspan.core.erasure import prepare_erasure
from inspan.core.history import HistoryQuery
from inspan.core.model_store import decode_json
from inspan.core.node_trash import prepare_node_deletion, prepare_node_restore
from inspan.core.validate import validate_project


class ReportCase(RollbackProjectCase):
    def report(self, result):
        return self.read(f'validations/{result["transactionId"]}.json')

    def listed(self, result):
        return [row['nodeId'] for row in self.report(result)['nodes']]

    def assert_coverage(self, report, listed='written'):
        coverage = report['coverage']
        self.assertEqual(report['schemaVersion'], '0.0.1')
        self.assertEqual(coverage['listed'], listed)
        self.assertEqual(coverage['liveNodes'], len(ModelQuery(self.project).nodes))
        self.assertEqual(sum(group['nodeCount'] for group in coverage['contentValidation']), coverage['liveNodes'])
        keys = [(g['status'], sorted(g['contract'].items())) for g in coverage['contentValidation']]
        self.assertEqual(len(keys), len({repr(key) for key in keys}))

    def journal_bytes(self, result):
        return {path: (self.project / path).read_bytes() for path in (
            f'transactions/{result["transactionId"]}/manifest.json', f'validations/{result["transactionId"]}.json',
            f'changes/{result["changeSetId"]}.json')}


class ListingTests(ReportCase):
    def test_update_lists_only_the_written_node(self):
        result = self.record(self.node_edit())
        self.assertEqual(self.listed(result), ['n_foundation'])
        report = self.report(result)
        self.assert_coverage(report)
        self.assertEqual(report['reviewNodeIds'], ['n_consumer'])  # the candidate is reviewed, not listed
        row, = report['nodes']
        self.assertEqual((row['revision'], row['structural'], row['semantic']), (2, 'passed', 'unverified'))

    def test_create_transition_delete_and_restore_list_their_live_nodes(self):
        created = self.record(self.proposal_with([self.node_create()], 'create'))
        new_id = next(nid for nid in ModelQuery(self.project).nodes if nid.startswith('n_') and
                      nid not in ('n_foundation', 'n_product', 'n_architecture', 'n_consumer', 'n_unrelated'))
        self.assertEqual(self.listed(created), [new_id])
        node = self.read('model/nodes/n_product.json')
        transition = self.record(self.proposal_with([self.operation(
            'transition_node', nodeId='n_product', expectedRevision=node['revision'],
            fromLifecycle='draft', toLifecycle='review')], 'transition'))
        self.assertEqual(self.listed(transition), ['n_product'])
        deletion = self.apply(prepare_node_deletion(self.project, 'n_unrelated'))
        self.assertEqual(self.listed(deletion), [])
        self.assert_coverage(self.report(deletion))
        entry = ModelQuery(self.project).get_trash()[0]
        restore = self.apply(prepare_node_restore(self.project, entry['id']))
        self.assertEqual(self.listed(restore), ['n_unrelated'])
        self.assert_coverage(self.report(restore))

    def test_rollback_lists_the_nodes_it_writes_back(self):
        source = self.record(self.node_edit())
        result = self.apply(self.rollback(source))
        self.assertEqual(self.listed(result), ['n_foundation'])
        self.assert_coverage(self.report(result))

    def test_config_operation_lists_every_live_node(self):
        result = self.record(self.proposal_with([self.config_update([
            {'op': 'add', 'path': '/validation', 'value': settings(binding('L5'))['validation']}])], 'policy'))
        report = self.report(result)
        self.assert_coverage(report, 'all')
        self.assertEqual(self.listed(result), sorted(ModelQuery(self.project).nodes))
        groups = {g['contract'].get('schemaId', 'unmapped'): g['nodeCount'] for g in report['coverage']['contentValidation']}
        self.assertEqual(groups, {'core.description': 1, 'unmapped': 4})

    def test_trace_returns_the_journaled_report(self):
        result = self.record(self.node_edit())
        trace = HistoryQuery(self.project).trace(result['changeSetId'])
        self.assertEqual(trace['validationReport'], self.report(result))


class ErasureTests(ReportCase):
    def test_erasing_an_unnamed_node_keeps_new_journals_byte_identical(self):
        # Every Node is mapped, so no request warning names an unrelated Node ("content schema unavailable").
        config = self.read('config.json')
        config.update(settings(*(binding(layer) for layer in ('L0', 'L2', 'L4', 'L5', 'L6'))))
        self.write('config.json', config)
        result = self.record(self.node_edit())
        self.assertEqual(self.report(result)['warnings'], [])
        before = self.journal_bytes(result)
        request = prepare_erasure(self.project, 'n_unrelated')
        self.assertEqual(self.apply(request)['status'], 'applied')
        self.assertEqual(self.journal_bytes(result), before)
        HistoryQuery(self.project).verify()
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])

    def test_erasing_a_listed_node_drops_its_row_and_keeps_the_counts(self):
        result = self.record(self.proposal_with([self.config_update([
            {'op': 'replace', 'path': '/project/name', 'value': 'Listed everywhere'}])], 'rename'))
        coverage = self.report(result)['coverage']
        self.assertIn('n_unrelated', self.listed(result))
        self.assertEqual(self.apply(prepare_erasure(self.project, 'n_unrelated'))['status'], 'applied')
        report = self.report(result)
        self.assertNotIn('n_unrelated', self.listed(result))
        self.assertEqual(report['coverage'], coverage)
        self.assertEqual(load_manifest(self.project, result['transactionId'])['erasedNodeIds'], ['n_unrelated'])
        HistoryQuery(self.project).verify()

    def test_erasing_a_candidate_drops_it_from_review_ids(self):
        result = self.record(self.node_edit())
        self.assertEqual(self.report(result)['reviewNodeIds'], ['n_consumer'])
        self.record(self.proposal_with([self.operation('unlink_nodes', edgeId='e_consumer', expectedRevision=1)], 'unlink'))
        self.assertEqual(self.apply(prepare_erasure(self.project, 'n_consumer'))['status'], 'applied')
        report = self.report(result)
        self.assertEqual((report['reviewNodeIds'], self.listed(result)), ([], ['n_foundation']))
        HistoryQuery(self.project).verify()


class ContractTests(ReportCase):
    def test_the_bundled_schema_names_the_one_version(self):
        self.assertEqual(SCHEMA_VERSION, '0.0.1')
        schema = decode_json((schema_directory() / 'validation.schema.json').read_bytes())
        self.assertEqual(schema['properties']['schemaVersion']['const'], SCHEMA_VERSION)

    def test_the_report_shape_is_checked(self):
        report = self.report(self.record(self.node_edit()))
        validate_contract(report, 'validation.schema.json')
        cases = {
            'missing coverage': {k: v for k, v in report.items() if k != 'coverage'},
            'unknown version': dict(report, schemaVersion='0.10.0'),
            'zero count': deepcopy(report),
            'unknown listing': deepcopy(report),
        }
        cases['zero count']['coverage']['contentValidation'][0]['nodeCount'] = 0
        cases['unknown listing']['coverage']['listed'] = 'candidates'
        for name, value in cases.items():
            with self.subTest(name), self.assertRaises(ApplyError) as caught:
                validate_contract(value, 'validation.schema.json')
            self.assertEqual(caught.exception.code, 'INVALID_CONTRACT')
        with self.assertRaises(ApplyError) as caught:
            validate_contract(cases['unknown version'], 'validation.schema.json')
        self.assertIn("'0.0.1' was expected", str(caught.exception))


if __name__ == '__main__':
    import unittest
    unittest.main()
