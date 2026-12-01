"""Repair storage contracts: the ChangeSet/transaction schemas and opaque befores.

A committed repair transaction is built by hand here: a normal apply first journals n_dom_002, the
file is then broken outside Core, and a ChangeSet with one repair operation replaces it. Earlier
records keep reading byte for byte. A repair is indexed with the write it replaces, so
`inspan repair --check` keeps finding a single last write.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
import tempfile
import shutil
import unittest
import unittest.mock
import uuid

ROOT = Path(__file__).resolve().parents[1]
from inspan.gui import api as gui_api
from inspan.core.apply_engine import (
    ApplyError, VALIDATION_SCOPE, apply_changeset, load_manifest, pack, prepare_apply, recover_transaction,
    request_hash, save_manifest, timestamp, unpack, validate_contract,
)
from inspan.core.resources import SCHEMA_VERSION, schema_directory
from inspan.core.erasure import prepare_erasure
from inspan.core.history import HistoryError, HistoryQuery
from inspan.core.impact_paths import ImpactAnalysis
from inspan.core.impact_review import _follow_ups
from inspan.core.model_repair import check_repairs
from inspan.core.model_store import (byte_hash, decode_json, encode_json, manifest_checksum, pending_transactions,
                                     read_snapshot, refresh_transaction_index, transaction_index)
from inspan.core.proposal_compiler import CompileError, compile_proposal, validate_entity
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import check_snapshot

EXAMPLE = ROOT / 'tests/fixtures/minimal/.inspan'
PROPOSAL = ROOT / 'tests/fixtures/minimal/proposals/case-hold-resolved.proposal.json'
NODE = 'n_dom_002'
NODE_PATH = f'model/nodes/{NODE}.json'
REPAIR_ID = 'chg_repair_fixture'


def repair_op(**changes):
    op = {'id': 'op_repair_001', 'entity': 'node', 'action': 'repair', 'targetId': NODE, 'path': NODE_PATH,
          'beforeFileHash': 'a' * 64, 'source': 'journal', 'sourceTransactionId': 'tx_' + 'b' * 32,
          'replacesTransactionId': 'tx_' + 'b' * 32, 'data': {'id': NODE}}
    op.update(changes)
    return {key: value for key, value in op.items() if value is not ...}


def repair_changeset(*operations, version='0.0.1', change_id=REPAIR_ID):
    return {'schemaVersion': version, 'id': change_id, 'status': 'planned',
            'trigger': {'entity': 'node', 'targetId': NODE, 'reason': 'restore the journaled version'},
            'operations': list(operations) or [repair_op()], 'impacts': [], 'approval': {'status': 'pending'},
            'validation': {'status': 'unverified'}, 'createdAt': '2026-11-03T00:00:00Z'}


class RepairStore(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / '.inspan'
        shutil.copytree(EXAMPLE, self.project)
        change = compile_proposal(decode_json(PROPOSAL.read_bytes()), self.project)[0]
        prepared = prepare_apply(self.project, change)
        result = apply_changeset(self.project, prepared, self.approval(prepared))
        self.source_tx = result['transactionId']
        self.source_change = result['changeSetId']
        self.source_bytes = (self.project / f'transactions/{self.source_tx}/manifest.json').read_bytes()

    def approval(self, prepared):
        return {'status': 'approved', 'requestHash': prepared['requestHash'],
                'approvedBy': 'test-human', 'approvedAt': '2026-11-03T00:00:00Z'}

    def journaled(self):
        return decode_json((self.project / NODE_PATH).read_bytes())

    def build(self, broken, *, path=NODE_PATH, opaque=True, status='committed', write=True, change_id=REPAIR_ID,
              **op):
        """Journal one repair of `path` from `broken` bytes the way the Engine does; returns the manifest.

        The repaired value is the file as it stands, one revision up. By default it restores the
        source apply (a journal repair of the write it replaces); `op` overrides operation fields.
        """
        node = decode_json((self.project / path).read_bytes())
        (self.project / path).write_bytes(broken)
        source = load_manifest(self.project, self.source_tx)
        data = dict(node, revision=node['revision'] + 1)
        entity = next(kind for kind in ('node', 'edge', 'view') if path.startswith(f'model/{kind}s/'))
        fields = dict(entity=entity, targetId=node['id'], path=path, beforeFileHash=byte_hash(broken),
                      sourceTransactionId=self.source_tx, replacesTransactionId=self.source_tx, data=data)
        fields.update(op)
        plan = repair_changeset(repair_op(**fields), change_id=change_id)
        plan['status'] = 'approved'
        request = {'schemaVersion': '0.0.1', 'kind': 'prepared_apply', 'changeSet': plan, 'impacts': [],
                   'impactAnalysis': ImpactAnalysis().report([]),  # explains the empty impacts list
                   'approvalRequirement': deepcopy(source['request']['approvalRequirement']),
                   'warnings': [],
                   'projectRoot': source['request']['projectRoot']}
        request['requestHash'] = request_hash(request)
        approval = self.approval(request)
        transaction_id = 'tx_' + uuid.uuid4().hex
        now = timestamp()
        history = dict(deepcopy(plan), status='applied', appliedAt=now, impacts=[],
                       approval={k: approval[k] for k in ('status', 'approvedBy', 'approvedAt')},
                       validation={'status': 'unverified', 'checkedAt': now})
        report = next(decode_json(unpack(item['after'])) for item in source['files']
                      if item['path'].startswith('validations/'))
        report.update(transactionId=transaction_id, changeSetId=change_id, checkedAt=now, reviewNodeIds=[],
                      warnings=[], scope=dict(VALIDATION_SCOPE))
        outputs = {path: (broken, encode_json(data)),
                   f'changes/{change_id}.json': (None, encode_json(history)),
                   f'validations/{transaction_id}.json': (None, encode_json(report))}
        files = []
        for file, (before, after) in outputs.items():
            item = {'path': file, 'before': pack(before), 'after': pack(after),
                    'beforeHash': byte_hash(before), 'afterHash': byte_hash(after)}
            if opaque and file == path:
                item['beforeOpaque'] = True
            files.append(item)
        manifest = {'schemaVersion': '0.0.1', 'transactionId': transaction_id, 'changeSetId': change_id,
                    'status': status, 'createdAt': timestamp('microseconds'), 'request': request, 'approval': approval,
                    'files': files}
        save_manifest(self.project, manifest)
        if write:
            for file, (_, after) in outputs.items():
                (self.project / file).parent.mkdir(parents=True, exist_ok=True)
                (self.project / file).write_bytes(after)
        refresh_transaction_index(self.project)
        self.broken = broken
        return manifest

    def manifest_file(self, manifest):
        return self.project / f'transactions/{manifest["transactionId"]}/manifest.json'

    def rewrite(self, manifest, change):
        """Edit a stored manifest by hand and keep every hash consistent, so only the rule under test fails."""
        value = deepcopy(manifest)
        change(value)
        request = value['request']
        request['requestHash'] = request_hash(request)
        value['manifestHash'] = manifest_checksum(value)
        self.manifest_file(manifest).write_bytes(encode_json(value))

    def expect(self, code, function, *args):
        with self.assertRaises(ApplyError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        return str(caught.exception)

    def truncated(self):
        return (self.project / NODE_PATH).read_bytes().rstrip()[:-1]


class SchemaVersionTests(unittest.TestCase):
    def test_repair_changeset_validates_only_under_the_one_version(self):
        self.assertIsNone(validate_entity(repair_changeset(), 'changeset.schema.json'))
        proposal_op = repair_op(source='proposal', sourceTransactionId=..., beforeFileHash=None)
        self.assertIsNone(validate_entity(repair_changeset(proposal_op), 'changeset.schema.json'))
        with self.assertRaises(CompileError):
            validate_entity(repair_changeset(version='0.0.2'), 'changeset.schema.json')

    def test_malformed_repair_operations_fail(self):
        cases = {
            'missing path': repair_op(path=...),
            'missing data': repair_op(data=...),
            'missing beforeFileHash': repair_op(beforeFileHash=...),
            'prefixed hash': repair_op(beforeFileHash='sha256:' + 'a' * 64),
            'journal without transaction': repair_op(sourceTransactionId=...),
            'proposal with transaction': repair_op(source='proposal'),
            'unknown source': repair_op(source='guess'),
            'revision precondition': repair_op(expectedRevision=3),
            'document hash precondition': repair_op(beforeHash='a' * 64),
            'patch': repair_op(patch=[{'op': 'remove', 'path': '/title'}]),
            'config entity': repair_op(entity='config', path='config.json'),
            'artifact entity': repair_op(entity='artifact', path='model/artifacts/a_one.json'),
            'path of another folder': repair_op(entity='edge'),
            'nested path': repair_op(path='model/nodes/sub/n_dom_002.json'),
        }
        for name, op in cases.items():
            with self.subTest(name), self.assertRaises(CompileError):
                validate_entity(repair_changeset(op), 'changeset.schema.json')

    def test_repair_target_ids_follow_the_record_id_pattern(self):
        # The engine writes the file the target names, so the id rules of the record apply: no
        # traversal, control or non-ASCII characters (one name could map to two files on disk).
        for target in ('X_bad', 'n_été', '..', 'n_abc\x00', ' n_abc', 'n_ab', 'e_dom_002'):
            with self.subTest(target), self.assertRaises(CompileError):
                validate_entity(repair_changeset(repair_op(targetId=target, path=f'model/nodes/{target}.json')),
                                'changeset.schema.json')
        edge = repair_op(entity='edge', targetId='n_dom_002', path='model/edges/n_dom_002.json')
        with self.assertRaises(CompileError):
            validate_entity(repair_changeset(edge), 'changeset.schema.json')
        edge.update(targetId='e_dom_002', path='model/edges/e_dom_002.json')
        self.assertIsNone(validate_entity(repair_changeset(edge), 'changeset.schema.json'))

    def test_repair_fields_belong_to_repair_only(self):
        update = {'id': 'op_update_001', 'entity': 'node', 'action': 'update', 'targetId': 'n_arc_008',
                  'expectedRevision': 3, 'patch': [{'op': 'replace', 'path': '/title', 'value': 'x'}]}
        self.assertIsNone(validate_entity(repair_changeset(repair_op(), update), 'changeset.schema.json'))
        for field, value in (('path', NODE_PATH), ('beforeFileHash', None), ('source', 'journal'),
                             ('replacesTransactionId', None)):
            with self.subTest(field), self.assertRaises(CompileError):
                validate_entity(repair_changeset(repair_op(), dict(update, **{field: value})), 'changeset.schema.json')

    def test_unknown_versions_fail(self):
        for version in ('0.0.0', '0.0.2', '0.1.0', '0.9.0', '1.0.0', None):
            change = repair_changeset(version=version)
            with self.subTest(version), self.assertRaises(CompileError):
                validate_entity(change, 'changeset.schema.json')
            with self.subTest(version), self.assertRaises(ApplyError):
                validate_contract({'schemaVersion': version}, 'transaction.schema.json')

    def test_relabelled_plain_changeset_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / '.inspan'
            shutil.copytree(EXAMPLE, project)
            change = compile_proposal(decode_json(PROPOSAL.read_bytes()), project)[0]
            self.assertEqual(change['schemaVersion'], '0.0.1')
            change['schemaVersion'] = '0.9.0'
            with self.assertRaises(ApplyError) as caught:
                prepare_apply(project, change)
            self.assertEqual(caught.exception.code, 'INVALID_CHANGESET')
            self.assertIn("'0.0.1' was expected", str(caught.exception))
            # A ChangeSet file of another version is history that does not read (HistoryQuery checks changes/).
            (project / f'changes/{change["id"]}.json').write_bytes(encode_json(change))
            with self.assertRaises(HistoryError) as caught:
                HistoryQuery(project)
            self.assertEqual(caught.exception.code, 'INVALID_HISTORY')
            self.assertIn("'0.0.1' was expected", str(caught.exception))

    def test_repair_path_is_the_target_file(self):
        cases = {
            'another record': repair_op(path='model/nodes/n_arc_008.json'),
            'case variant': repair_op(path='model/nodes/N_DOM_002.json'),
            'journal source replaces another write': repair_op(replacesTransactionId='tx_' + 'c' * 32),
        }
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / '.inspan'
            shutil.copytree(EXAMPLE, project)
            for name, op in cases.items():
                with self.subTest(name), self.assertRaises(CompileError):
                    validate_entity(repair_changeset(op), 'changeset.schema.json')
                with self.subTest(name, route='prepare'), self.assertRaises(ApplyError) as caught:
                    prepare_apply(project, repair_changeset(op))
                self.assertEqual(caught.exception.code, 'INVALID_CHANGESET')
        proposal_op = repair_op(source='proposal', sourceTransactionId=..., replacesTransactionId=None)
        self.assertIsNone(validate_entity(repair_changeset(proposal_op), 'changeset.schema.json'))

    def test_version_map_names_the_bundled_folder(self):
        self.assertEqual(SCHEMA_VERSION, '0.0.1')
        self.assertEqual(schema_directory(), ROOT / 'schemas/v0.0.1')
        for name in ('changeset.schema.json', 'transaction.schema.json'):
            schema = decode_json((schema_directory() / name).read_bytes())
            self.assertEqual(schema['properties']['schemaVersion']['const'], SCHEMA_VERSION)

    def test_wheel_package_data_lists_every_schema_folder(self):
        # A folder missing from package-data is absent from installed wheels (core_resources reads it there first).
        text = (ROOT / 'pyproject.toml').read_text(encoding='utf-8')
        listed = set(re.findall(r'"(v\d+\.\d+\.\d+)/\*\.json"', text))
        folders = {path.name for path in (ROOT / 'schemas').iterdir() if path.is_dir()}
        self.assertEqual(folders, {'v0.0.1'})
        self.assertEqual(listed, folders)


class OpaqueManifestTests(RepairStore):
    def test_earlier_records_still_read_unchanged(self):
        manifest = load_manifest(self.project, self.source_tx)
        self.assertEqual(manifest['schemaVersion'], '0.0.1')
        self.assertEqual(manifest['request']['changeSet']['schemaVersion'], '0.0.1')
        self.build(self.truncated())
        HistoryQuery(self.project).verify()
        self.assertEqual((self.project / f'transactions/{self.source_tx}/manifest.json').read_bytes(), self.source_bytes)
        self.assertEqual(check_snapshot(read_snapshot(self.project)).errors, [])

    def test_opaque_before_loads_without_decoding(self):
        broken = self.truncated()
        written = self.build(broken)
        self.assertEqual(written['schemaVersion'], '0.0.1')
        manifest = load_manifest(self.project, written['transactionId'])
        item = next(item for item in manifest['files'] if item['path'] == NODE_PATH)
        self.assertIs(item['beforeOpaque'], True)
        self.assertEqual(unpack(item['before']), broken)
        self.assertEqual(item['beforeHash'], byte_hash(broken))
        with self.assertRaises(ValueError):
            decode_json(broken)

    def test_a_manifest_of_another_version_is_refused(self):
        manifest = self.build(self.truncated())
        for version in ('0.4.0', '0.9.0', '0.0.2'):
            with self.subTest(version):
                self.rewrite(manifest, lambda value: value.update(schemaVersion=version))
                message = self.expect('INVALID_TRANSACTION', load_manifest, self.project, manifest['transactionId'])
                self.assertIn(f"'0.0.1' was expected", message)

    def test_readable_but_broken_before_is_recorded_plainly(self):
        node = self.journaled()
        node.pop('title')
        node['revision'] = 'x'
        broken = encode_json(node)
        manifest = self.build(broken, opaque=False)
        self.assertEqual(manifest['schemaVersion'], '0.0.1')
        item = next(item for item in load_manifest(self.project, manifest['transactionId'])['files']
                     if item['path'] == NODE_PATH)
        self.assertNotIn('beforeOpaque', item)
        diff = HistoryQuery(self.project).diff(REPAIR_ID)
        entry = diff['files'][0]
        self.assertEqual(entry['action'], 'repair')
        self.assertIsNone(entry['beforeRevision'])
        self.assertEqual(entry['changes'][0]['before'], node)

    def test_a_repair_changeset_prepares(self):
        # Stage 3 executes repairs (tests/test_repair_engine.py); a journal repair of the source write prepares.
        journaled, broken = self.journaled(), self.truncated()
        (self.project / NODE_PATH).write_bytes(broken)
        plan = repair_changeset(repair_op(beforeFileHash=byte_hash(broken), sourceTransactionId=self.source_tx,
                                          replacesTransactionId=self.source_tx,
                                          data=dict(journaled, revision=journaled['revision'] + 1)))
        prepared = prepare_apply(self.project, plan)
        self.assertEqual([(r['path'], r['state']) for r in prepared['repairs']], [(NODE_PATH, 'edited')])
        self.assertEqual(prepared['approvalRequirement']['alwaysExplicit'], ['node.repair'])


class OpaqueHistoryTests(RepairStore):
    def setUp(self):
        super().setUp()
        self.manifest = self.build(self.truncated())
        self.marker = {'opaque': True, 'byteHash': byte_hash(self.broken)}

    def test_log_trace_diff_and_snapshot_show_the_opaque_marker(self):
        history = HistoryQuery(self.project)
        log = history.list_changes(node_id=NODE)
        self.assertEqual([item['changeSetId'] for item in log['items']][:2], [REPAIR_ID, self.source_change])
        self.assertEqual(log['items'][0]['operations'][0]['action'], 'repair')
        trace = history.trace(REPAIR_ID)
        self.assertEqual(trace['executionStatus'], 'committed')
        self.assertEqual(trace['changeSet']['schemaVersion'], '0.0.1')
        diff = history.diff(REPAIR_ID)
        self.assertEqual(len(diff['files']), 1)
        entry = diff['files'][0]
        self.assertEqual((entry['action'], entry['path'], entry['beforeHash']), ('repair', NODE_PATH, byte_hash(self.broken)))
        self.assertIsNone(entry['beforeRevision'])
        self.assertEqual(entry['afterRevision'], self.journaled()['revision'])
        self.assertEqual(entry['changes'], [{'path': '', 'kind': 'changed', 'beforeExists': True, 'afterExists': True,
                                             'before': self.marker, 'after': self.journaled()}])
        files = history.committed_snapshot(REPAIR_ID)['files']
        self.assertEqual([(f['entity'], f['targetId'], f['before']) for f in files], [('node', NODE, self.marker)])

    def test_gui_history_payloads_carry_the_marker(self):
        ctx = gui_api.GuiContext(self.project)
        diff = gui_api.history_diff(ctx, REPAIR_ID)['result']
        self.assertEqual(diff['files'][0]['changes'][0]['before'], self.marker)
        trace = gui_api.history_trace(ctx, REPAIR_ID)['result']
        self.assertEqual(trace['changeSet']['operations'][0]['action'], 'repair')

    def test_validate_and_history_read_the_repair_changeset(self):
        self.assertEqual(check_snapshot(read_snapshot(self.project)).errors, [])
        self.assertTrue(HistoryQuery(self.project).has_change_set(REPAIR_ID))

    def test_rollback_refuses_a_repair(self):
        message = self.expect('UNSUPPORTED_OPERATION', prepare_rollback, self.project, REPAIR_ID, 'undo')
        self.assertIn('repair', message)

    def test_erasure_reads_repair_journals_without_decoding_the_opaque_before(self):
        # Stage 6: the opaque before is matched by its repair's targetId (tests/test_repair_erasure.py).
        before = read_snapshot(self.project)
        message = self.expect('MISSING_TARGET', prepare_erasure, self.project, 'n_absent_001')
        self.assertIn('no live, trashed, or recorded Node payload', message)
        self.assertEqual(read_snapshot(self.project), before)


class RepairEvidenceTests(RepairStore):
    """History identifies a repair by its after and its operation; the broken before proves nothing."""
    EDGE_PATH = 'model/edges/e_001.json'  # n_prd_003 -> n_dom_002, never journaled
    VIEW_PATH = 'model/views/v_case_overview.json'
    PROPOSAL_SOURCE = {'source': 'proposal', 'sourceTransactionId': ..., 'replacesTransactionId': None}

    def broken_copy(self, path, change):
        value = decode_json((self.project / path).read_bytes())
        change(value)
        return encode_json(value)

    def readable_broken_node(self):
        return self.broken_copy(NODE_PATH, lambda node: (node.pop('title'), node.update(revision='x')))

    def test_repaired_edge_before_is_not_an_old_endpoint(self):
        broken = self.broken_copy(self.EDGE_PATH, lambda edge: (edge.update({'from': 'n_ux_005'}), edge.pop('type')))
        self.build(broken, path=self.EDGE_PATH, opaque=False, **self.PROPOSAL_SOURCE)
        history = HistoryQuery(self.project)

        def roles(node_id):
            return next(i['matches'] for i in history.list_changes(node_id=node_id)['items']
                        if i['changeSetId'] == REPAIR_ID)
        self.assertNotIn('edge_endpoint', roles('n_ux_005'))  # still listed by the copied approval scope
        self.assertIn('edge_endpoint', roles('n_prd_003'))
        self.assertEqual(history.list_changes(entity='edge', target_id='e_001')['items'][0]['changeSetId'], REPAIR_ID)

    def test_repaired_view_before_is_not_read_for_membership(self):
        broken = self.broken_copy(self.VIEW_PATH, lambda view: view.update(sections='x'))
        self.build(broken, path=self.VIEW_PATH, opaque=False, **self.PROPOSAL_SOURCE)
        items = HistoryQuery(self.project).list_changes(node_id='n_ux_005')['items']
        self.assertIn('view_reference', next(i['matches'] for i in items if i['changeSetId'] == REPAIR_ID))

    def test_follow_up_proof_reads_a_repaired_edge_by_its_after(self):
        broken = (self.project / self.EDGE_PATH).read_bytes()[:-3]
        self.build(broken, path=self.EDGE_PATH, **self.PROPOSAL_SOURCE)
        proofs = _follow_ups(HistoryQuery(self.project), 'chg_initiating', [REPAIR_ID],
                             [{'entity': 'node', 'targetId': 'n_prd_003'}])
        self.assertEqual([(t['entity'], t['targetId']) for t in proofs[0]['targets']], [('edge', 'e_001')])


class RepairChainTests(RepairStore):
    """A repair is the last write of its path in journal order, so later checks still find one last write."""

    def check(self):
        [item] = check_repairs(self.project)['records']
        return item['state'], item['headTransactionId'], item['routes']['journal']

    def test_index_carries_the_repair_write(self):
        manifest = self.build(self.truncated())
        index = transaction_index(self.project, write=False)
        item = next(item for item in manifest['files'] if item['path'] == NODE_PATH)
        self.assertEqual(index[manifest['transactionId']]['files'][NODE_PATH], [item['beforeHash'], item['afterHash']])
        self.assertEqual(check_repairs(self.project)['records'], [])

    def test_repair_index_entries_are_reused(self):
        manifest = self.build(self.truncated())
        (self.project / 'cache').mkdir()  # the index is only kept there
        refresh_transaction_index(self.project)
        reads, original = [], Path.read_bytes

        def counting(path):
            if path.name == 'manifest.json':
                reads.append(path.parent.name)
            return original(path)
        with unittest.mock.patch.object(Path, 'read_bytes', counting):
            transaction_index(self.project, write=False)
        self.assertNotIn(manifest['transactionId'], reads)

    def test_repairing_twice_keeps_one_head(self):
        first = self.build(self.truncated())['transactionId']
        repaired = (self.project / NODE_PATH).read_bytes()
        self.truncate_again()
        self.assertEqual(self.check(), ('edited', first, {'available': True, 'transactionId': first}))
        (self.project / NODE_PATH).write_bytes(repaired)  # build breaks the file itself
        second = self.build(self.truncated(), change_id='chg_repair_second', sourceTransactionId=first,
                            replacesTransactionId=first)['transactionId']
        self.truncate_again()
        self.assertEqual(self.check(), ('edited', second, {'available': True, 'transactionId': second}))

    def test_update_after_a_repair_of_a_baseline_record(self):
        # n_dom_002 starts as a baseline file, so its first write starts from bytes no write produced.
        self.build(self.truncated())
        node = self.journaled()
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_after_repair',
                    'status': 'ready', 'summary': 'Update after a repair', 'questions': [],
                    'operations': [{'opId': 'op_update', 'action': 'update_node', 'nodeId': NODE,
                                    'expectedRevision': node['revision'], 'basis': 'user_explicit',
                                    'reason': 'Update after a repair',
                                    'changes': [{'op': 'replace', 'path': '/title', 'value': 'Reworded'}]}]}
        prepared = prepare_apply(self.project, compile_proposal(proposal, self.project)[0])
        update = apply_changeset(self.project, prepared, self.approval(prepared))['transactionId']
        self.truncate_again()
        self.assertEqual(self.check()[:2], ('edited', update))

    def truncate_again(self):
        (self.project / NODE_PATH).write_bytes(self.truncated())


class OpaqueRecoveryTests(RepairStore):
    def test_recover_restores_the_broken_bytes_exactly(self):
        broken = self.truncated()
        manifest = self.build(broken, status='applying', write=False)
        item = next(item for item in manifest['files'] if item['path'] == NODE_PATH)
        (self.project / NODE_PATH).write_bytes(unpack(item['after']))  # interrupted after the first write
        self.assertEqual(pending_transactions(self.project), [manifest['transactionId']])
        result = recover_transaction(self.project, manifest['transactionId'])
        self.assertEqual(result['status'], 'rolled_back')
        self.assertEqual((self.project / NODE_PATH).read_bytes(), broken)
        self.assertFalse((self.project / f'changes/{REPAIR_ID}.json').exists())
        stored = load_manifest(self.project, manifest['transactionId'])
        self.assertEqual((stored['schemaVersion'], stored['status']), ('0.0.1', 'rolled_back'))
        self.assertEqual(pending_transactions(self.project), [])


if __name__ == '__main__':
    unittest.main()
