"""Deterministic stratified samples, append-only verdicts and invalidation by design edits."""
import _paths  # noqa: F401
import argparse
from copy import deepcopy
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from inspan.core import migration, migration_audit as audit
from inspan.core.apply_engine import ApplyError
from inspan.core.erasure import apply_erasure, prepare_erasure
from inspan.core.model_store import decode_json, encode_json, read_snapshot, snapshot_hash
from inspan.core.resources import bundled_validator
from inspan.core.query import ModelQuery
from inspan.core.history import HistoryQuery
from inspan.cli import apply as cli_apply, audit as cli_audit
from inspan.cli.common import CLIError
from test_deferred_review import LoopJourney
from test_migration import History


def people(size=80):
    return [{'nodeId': f'n_item_{i:03}', 'layer': f'L{i % 7}', 'basis': 'inferred' if i % 2 else 'source_explicit',
             'stratum': f'L{i % 7}/' + ('inferred' if i % 2 else 'source_explicit'),
             'flags': ['estimate'] if i % 3 == 0 else []} for i in range(size)]


class DrawTests(unittest.TestCase):
    def test_weighted_draw_is_deterministic_unique_and_covers_strata(self):
        population = people()
        one, two = audit.draw(population, 'one', 30), audit.draw(population, 'two', 30)
        self.assertEqual(one, audit.draw(list(reversed(population)), 'one', 30))
        self.assertNotEqual(one, two)
        self.assertEqual(len({item['nodeId'] for item in one}), 30)
        self.assertEqual({item['stratum'] for item in one}, {item['stratum'] for item in population})
        self.assertEqual(len(audit.tickets('n_one', 'seed', False)), 1)
        self.assertEqual(len(audit.tickets('n_one', 'seed', True)), 2)
        self.assertEqual(len(audit.draw(population, 'one', 500)), len(population))

    def test_small_stratum_redistributes_unused_weighted_quota(self):
        population = people(3)
        population[0]['flags'] = ['estimate']
        self.assertEqual(len(audit.draw(population, 'seed', 3)), 3)
        self.assertEqual(audit.draw(population, 'seed', 0), [])

    def test_hash_ignores_annotations_and_lifecycle_but_tracks_design(self):
        node = {'layer': 'L4', 'type': 'service', 'title': 'Orders', 'content': {'description': 'Accept orders'}}
        annotated = deepcopy(node)
        annotated['content']['x-note'] = 'reviewed'
        annotated['lifecycle'] = 'active'
        self.assertEqual(audit.design_hash(node), audit.design_hash(annotated))
        annotated['title'] = 'Changed orders'
        self.assertNotEqual(audit.design_hash(node), audit.design_hash(annotated))


class AuditJourney(LoopJourney):
    def setUp(self):
        super().setUp()
        op = self.node('feature', 'L6', 'feature_specification', 'Checkout', description='The user submits an order')
        op['sourceRefs'] = ['skeleton:outside']
        self.node_id = self.created(op)['tmp:feature']
        self.settings = {'legacyRoots': ['legacy/'], 'gate': deepcopy(migration.DEFAULT_GATE)}
        self.effective_patch = patch('inspan.core.migration.effective', return_value=self.settings)
        self.effective_patch.start()
        self.addCleanup(self.effective_patch.stop)

    def start(self):
        preview = audit.preview(self.store, 'sample')
        return audit.start(self.store, 'sample', by='test-only-human', expect=[item['nodeId'] for item in preview['sample']])

    def state(self, query=None, history=None):
        return audit.state(self.store, query or ModelQuery(self.store), history or HistoryQuery(self.store), self.settings)

    def test_sample_and_verdicts_leave_the_snapshot_unchanged(self):
        before = snapshot_hash(read_snapshot(self.store))
        start = self.start()
        folder = self.store / 'audits'
        original_start = (folder / (start['id'] + '.json')).read_bytes()
        self.assertEqual(start['weights']['explicitUnsupported'], 'not_checked')
        self.assertEqual(self.state()['unjudged'][0]['nodeId'], self.node_id)
        failed = audit.record(self.store, self.node_id, 'fail', by='test-only-human')
        original_fail = (folder / (failed['id'] + '.json')).read_bytes()
        self.assertEqual(self.state()['fails'], 1)
        audit.record(self.store, self.node_id, 'pass', by='test-only-human')
        self.assertEqual(self.state()['fails'], 0)
        self.assertEqual(self.state()['judged'], 1)
        self.assertEqual(snapshot_hash(read_snapshot(self.store)), before)
        self.start()
        self.assertEqual(self.state()['previous'], 1)
        self.assertEqual(self.state()['judged'], 0)
        self.assertEqual((folder / (start['id'] + '.json')).read_bytes(), original_start)
        self.assertEqual((folder / (failed['id'] + '.json')).read_bytes(), original_fail)
        self.assertEqual(len(audit.records(self.store)), 4, 'each verdict and subsequent start is a new record')

    def test_malformed_and_unreadable_records_fail_closed(self):
        start = self.start()
        path = self.store / 'audits' / (start['id'] + '.json')
        original = path.read_bytes()
        for data in (b'{invalid', b'{}'):
            with self.subTest(data=data):
                path.write_bytes(data)
                with self.assertRaises(ApplyError) as error:
                    audit.records(self.store)
                self.assertEqual(error.exception.code, 'INVALID_AUDIT')
        path.write_bytes(original)
        with patch.object(Path, 'read_bytes', side_effect=PermissionError('unreadable audit record')):
            with self.assertRaises(ApplyError) as error:
                audit.records(self.store)
        self.assertEqual(error.exception.code, 'INVALID_AUDIT')
        self.assertIn('unreadable audit record', str(error.exception))

    def test_edited_deleted_and_erased_samples_fail_even_after_pass(self):
        start = self.start()
        audit.record(self.store, self.node_id, 'pass', by='test-only-human')
        q = ModelQuery(self.store)
        q.nodes[self.node_id]['title'] = 'Changed'
        self.assertEqual(self.state(q)['failed'][0]['reason'], 'edited')
        q = ModelQuery(self.store)
        q.nodes[self.node_id]['content']['x-note'] = 'reviewed'
        self.assertEqual(self.state(q)['fails'], 0)
        q.nodes.pop(self.node_id)
        self.assertEqual(self.state(q)['failed'][0]['reason'], 'deleted')
        start['sample'][0] = {'erased': True, 'stratum': start['sample'][0]['stratum']}
        (self.store / 'audits' / (start['id'] + '.json')).write_bytes(encode_json(start))
        self.assertEqual(self.state()['failed'][0]['reason'], 'deleted')

    def test_real_erasure_removes_verdicts_and_redacts_only_the_sample_identity(self):
        other = self.node('other', 'L6', 'feature_specification', 'Receipt', description='Show the order receipt')
        other['sourceRefs'] = ['skeleton:outside']
        other_id = self.created(other)['tmp:other']
        started = self.start()
        verdict = audit.record(self.store, self.node_id, 'pass', by='test-only-human', note='Checked checkout')
        other_verdict = audit.record(self.store, other_id, 'pass', by='test-only-human')
        self.assertEqual(self.state()['fails'], 0)
        directory = self.store / 'audits'
        other_path = directory / (other_verdict['id'] + '.json')
        kept_bytes = other_path.read_bytes()
        sample = next(item for item in started['sample'] if item['nodeId'] == self.node_id)
        kept_sample = next(item for item in started['sample'] if item['nodeId'] == other_id)

        prepared = prepare_erasure(self.store, self.node_id)
        paths = {item['path'] for item in prepared['files']}
        self.assertIn(f'audits/{started["id"]}.json', paths)
        self.assertIn(f'audits/{verdict["id"]}.json', paths)
        self.assertNotIn(f'audits/{other_verdict["id"]}.json', paths)
        result = apply_erasure(self.store, prepared, {
            'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-only-human',
            'approvedAt': '2026-12-01T00:00:00Z', 'approvedVia': 'interactive_tty'})
        self.assertEqual(result['status'], 'applied', result)
        self.assertNotIn(self.node_id, ModelQuery(self.store).nodes)
        self.assertFalse((directory / (verdict['id'] + '.json')).exists())
        self.assertEqual(other_path.read_bytes(), kept_bytes)
        redacted = decode_json((directory / (started['id'] + '.json')).read_bytes())
        self.assertCountEqual(redacted['sample'], [{'erased': True, 'stratum': sample['stratum']}, kept_sample])
        self.assertEqual({key: value for key, value in redacted.items() if key != 'sample'},
                         {key: value for key, value in started.items() if key != 'sample'})
        self.assertEqual(len(audit.records(self.store)), 2, 'the redacted start and unrelated verdict stay valid')
        state = self.state()
        self.assertEqual((state['size'], state['judged'], state['fails']), (2, 2, 1))
        self.assertEqual(state['failed'], [{'nodeId': None, 'key': None, 'reason': 'deleted'}])
        HistoryQuery(self.store).verify()

    def test_sample_movement_bad_person_and_unsampled_verdict_are_refused(self):
        with self.assertRaises(ApplyError) as error:
            audit.record(self.store, self.node_id, 'pass', by='test-only-human')
        self.assertEqual(error.exception.code, 'AUDIT_NOT_STARTED')
        with self.assertRaises(ApplyError) as error:
            audit.start(self.store, 'sample', by='test-only-human', expect=[])
        self.assertEqual(error.exception.code, 'AUDIT_SAMPLE_MOVED')
        self.assertFalse((self.store / 'audits').exists())
        for person in ('ai:scanner', ' AI:scanner ', ''):
            with self.assertRaises(ApplyError):
                audit.start(self.store, 'sample', by=person, expect=[self.node_id])
        self.start()
        with self.assertRaises(ApplyError) as error:
            audit.record(self.store, 'n_unsampled', 'pass', by='test-only-human')
        self.assertEqual(error.exception.code, 'AUDIT_NOT_SAMPLED')

    def test_schema_refuses_ai_and_nonterminal_records_and_bad_file_id(self):
        start = self.start()
        validator = bundled_validator(audit.SCHEMA)
        for update in ({'startedBy': 'ai:scanner'}, {'startedVia': 'non_interactive'}):
            self.assertTrue(list(validator.iter_errors({**start, **update})))
        path = self.store / 'audits' / (start['id'] + '.json')
        path.rename(path.with_name('wrong.json'))
        with self.assertRaises(ApplyError) as error:
            audit.records(self.store)
        self.assertEqual(error.exception.code, 'INVALID_AUDIT')

    def test_cli_requires_terminal_and_exact_confirmation(self):
        args = argparse.Namespace(command='audit', audit_command='start', project=self.store, seed='sample', by='test-only-human', inventory=None)
        with patch.object(cli_apply, 'interactive', return_value=False), self.assertRaises(CLIError) as error:
            cli_audit.run(args)
        self.assertEqual(error.exception.code, 'NON_INTERACTIVE_REVIEW')
        with patch.object(cli_apply, 'interactive', return_value=True), patch('sys.stdin', io.StringIO('no\n')), patch('sys.stderr', io.StringIO()), self.assertRaises(CLIError) as error:
            cli_audit.run(args)
        self.assertEqual(error.exception.code, 'REVIEW_NOT_CONFIRMED')
        with patch.object(cli_apply, 'interactive', return_value=True), patch('sys.stdin', io.StringIO('yes 1\n')), patch('sys.stderr', io.StringIO()):
            result, status = cli_audit.run(args)
        self.assertEqual(status, 0)
        self.assertEqual(result['kind'], 'audit_start_result')
        self.assertEqual(result['warnings'][0]['code'], 'AUDIT_WEIGHT_UNCHECKED')
