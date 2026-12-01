"""Artifact and trash-entry repair (journal restore only).

Each case copies tests/fixtures/minimal, journals an Artifact bound to n_prd_003 and a standalone
Node moved to the trash, breaks a file outside Core, and repairs it through the real prepare,
approve and apply. Only the journal restores these files (`inspan repair PATH`, `--all`, or a
Proposal's restore_journal_*); a duplicate Artifact or trash id stays out of scope, a gone
Artifact or trash file is never reported missing, and every repair is approved by a human.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import uuid

from test_repair_engine import BASELINE, RepairEngineCase, plain_names
from inspan.cli import main as cli
from inspan.gui import api as gui_api
from inspan.core.apply_engine import load_manifest, prepare_apply
from inspan.core.query import ModelQuery
from inspan.core.erasure import prepare_erasure
from inspan.core.history import HistoryQuery
from inspan.core.model_repair import JOURNAL_ONLY_REASON, check_repairs, prepared_file, record_key
from inspan.core.model_store import byte_hash
from inspan.core.node_trash import prepare_node_deletion, prepare_node_restore
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.repair_proposal import draft_repair_proposal
from inspan.core.repair_restore import RepairTargetError, prepare_restore
from inspan.core.rollback import prepare_rollback
from inspan.core.validate_proposal import check_proposal

SECRET = 'UNIQUE_trashed_payload_d8'


def run(store, *args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(['--project', str(store), *map(str, args)])
    return code, out.getvalue(), err.getvalue()


class ArtifactTrashCase(RepairEngineCase):
    def setUp(self):
        super().setUp()
        result = self.propose(
            {'opId': 'op_gone', 'action': 'create_node', 'tempId': 'tmp:gone',
             'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'Gone feature',
                      'content': {'description': SECRET}}},
            {'opId': 'op_file', 'action': 'create_artifact', 'tempId': 'tmp:file',
             'artifact': {'path': 'src/app.py', 'bindings': [
                 {'nodeId': BASELINE, 'relation': 'implements', 'status': 'confirmed', 'reason': 'Fixture'}]}})
        change = self.read(f'changes/{result["changeSetId"]}.json')
        ids = {op['entity']: op['targetId'] for op in change['operations']}
        self.node, self.artifact = ids['node'], ids['artifact']
        self.artifact_path = f'model/artifacts/{self.artifact}.json'
        self.artifact_tx = result['transactionId']
        deletion = prepare_node_deletion(self.project, self.node)
        deleted = self.apply(deletion)
        self.deletion_change, self.trash_tx = deleted['changeSetId'], deleted['transactionId']
        self.trash = ModelQuery(self.project).get_trash()[0]['id']
        self.trash_path = f'trash/nodes/{self.trash}.json'

    def restore(self, *targets, all_records=False):
        prepared = prepare_restore(self.project, targets, all_records=all_records)
        return prepared, self.apply(prepared)

    def refused_targets(self, function, *args, **kwargs):
        with self.assertRaises(RepairTargetError) as caught:
            function(*args, **kwargs)
        return {t['path']: t for t in caught.exception.targets}


class CheckTests(ArtifactTrashCase):
    def test_both_kinds_are_listed_with_the_journal_route_only(self):
        self.truncate(self.artifact_path)
        self.rewrite(self.trash_path, lambda d: d.update(extra=True))
        result = check_repairs(self.project)
        records = {item['path']: item for item in result['records']}
        self.assertEqual(set(records), {self.artifact_path, self.trash_path})
        for path, cause, head in ((self.artifact_path, 'invalid_json', self.artifact_tx),
                                  (self.trash_path, 'schema', self.trash_tx)):
            item = records[path]
            self.assertEqual((item['state'], item['cause'], item['headTransactionId']), ('edited', cause, head))
            self.assertEqual(item['routes'], {'journal': {'available': True, 'transactionId': head},
                                              'proposal': {'available': False, 'reason': JOURNAL_ONLY_REASON}})
            self.assertIn('(journal restore only)', item['hint'])
            self.assertEqual(plain_names(item['commands'][1]), f'inspan repair {path} --out repair.prepared.json')
        self.assertEqual(result['outOfScope'], [])
        self.assertEqual(plain_names(result['commands']), ['inspan repair --all --out repair.prepared.json',
                                              'inspan repair --draft-out repair.proposal.json --all'])

    def test_an_unrecorded_entry_has_no_route(self):
        path = 'model/artifacts/a_handmade_001.json'
        (self.project / path).write_text('{"id": "a_handmade_001"', encoding='utf-8')
        item = next(i for i in check_repairs(self.project)['records'] if i['path'] == path)
        self.assertEqual((item['state'], item['routes']['journal']), ('unrecorded', {'available': False,
                                                                                    'reason': 'no journaled write'}))
        self.assertIn('fix the file by hand', item['hint'])
        self.assertEqual(check_repairs(self.project)['commands'], [])
        self.assertEqual(self.refused_targets(prepare_restore, self.project, [path])[path]['problem'],
                         'no_journal_route')
        refused = self.refused_targets(draft_repair_proposal, self.project, [path])[path]
        self.assertEqual(refused['problem'], 'no_route')
        self.assertIn(JOURNAL_ONLY_REASON, refused['reason'])

    def test_a_hand_emptied_trash_blocks_nothing(self):
        entry = self.read(self.trash_path)
        (self.project / self.trash_path).unlink()
        op = {'id': 'op_repair_001', 'entity': 'trash', 'action': 'repair', 'targetId': self.trash,
              'path': self.trash_path, 'beforeFileHash': None, 'source': 'journal', 'sourceTransactionId': self.trash_tx,
              'replacesTransactionId': self.trash_tx, 'data': dict(entry, revision=2)}
        message = self.expect('INVALID_OPERATION', prepare_apply, self.project, self.changeset(op))
        self.assertIn('does not restore a missing trash file', message)
        self.truncate(self.artifact_path)
        result = check_repairs(self.project)
        self.assertEqual([item['path'] for item in result['records']], [self.artifact_path])  # never missing
        self.restore(self.artifact_path)
        self.assertEqual(check_repairs(self.project)['status'], 'ok')

    def test_a_duplicate_artifact_id_stays_out_of_scope(self):
        copy = 'model/artifacts/a_copy_0001.json'
        (self.project / copy).write_bytes((self.project / self.artifact_path).read_bytes())
        result = check_repairs(self.project)
        self.assertEqual(result['records'], [])
        self.assertEqual({(e['path'], e['cause']) for e in result['outOfScope']},
                         {(copy, 'duplicate_id'), (self.artifact_path, 'duplicate_id')})
        refused = self.refused_targets(prepare_restore, self.project, [copy])[copy]
        self.assertEqual(refused['problem'], 'out_of_scope')
        self.assertIn('not ChangeSet files', refused['reason'])
        op = {'id': 'op_repair_001', 'entity': 'artifact', 'action': 'repair', 'targetId': 'a_copy_0001',
              'path': copy, 'beforeFileHash': byte_hash((self.project / copy).read_bytes()), 'source': 'journal',
              'sourceTransactionId': self.artifact_tx, 'replacesTransactionId': self.artifact_tx,
              'data': dict(self.read(copy), id='a_copy_0001', revision=2)}
        message = self.expect('INVALID_MODEL', prepare_apply, self.project, self.changeset(op))
        self.assertIn('duplicate artifact id', message)


class RestoreTests(ArtifactTrashCase):
    def test_each_kind_and_break_is_restored_by_path_and_by_all(self):
        breaks = {'truncated': self.truncate, 'schema': lambda path: self.rewrite(path, lambda d: d.pop('revision'))}
        for kind, path, head in (('artifact', self.artifact_path, self.artifact_tx),
                                 ('trash', self.trash_path, self.trash_tx)):
            for name, damage in breaks.items():
                for all_records in (False, True):
                    with self.subTest(kind=kind, damage=name, all_records=all_records):
                        journaled = self.journal_value(path, head)
                        before = self.read(path) if (self.project / path).exists() else None
                        damage(path)
                        prepared, result = self.restore(*(() if all_records else (path,)), all_records=all_records)
                        change = prepared['changeSet']
                        self.assertEqual(change['schemaVersion'], '0.0.1')
                        [op] = change['operations']
                        self.assertEqual((op['entity'], op['source'], op['replacesTransactionId']),
                                         (kind, 'journal', head))
                        self.assertEqual(prepared['approvalRequirement']['alwaysExplicit'], [f'{kind}.repair'])
                        self.assertTrue(prepared['approvalRequirement']['required'])
                        restored = self.read(path)
                        self.assertEqual(restored, dict(journaled, revision=restored['revision']))
                        self.assertEqual(restored['revision'], max(journaled['revision'], before['revision']) + 1)
                        self.assertEqual(check_repairs(self.project)['status'], 'ok')
                        head = result['transactionId']  # the next case restores this repair

    def test_operation_types_name_both_repairs(self):
        from inspan.core.approval import OPERATION_TYPES, classify_operations
        self.assertLessEqual({'artifact.repair', 'trash.repair'}, OPERATION_TYPES)
        effects = [({'entity': kind, 'action': 'repair'}, None, None) for kind in ('artifact', 'trash')]
        self.assertEqual(classify_operations(effects), {'artifact.repair', 'trash.repair'})
        # An ordinary trash write stays part of its paired Node deletion or restoration.
        self.assertIsNone(classify_operations([({'entity': 'trash', 'action': 'create'}, None, None)]))

    def test_a_proposal_rewrite_of_an_artifact_is_refused(self):
        self.truncate(self.artifact_path)
        data = dict(self.journal_value(self.artifact_path, self.artifact_tx), revision=2)
        op = {'id': 'op_repair_001', 'entity': 'artifact', 'action': 'repair', 'targetId': self.artifact,
              'path': self.artifact_path, 'beforeFileHash': byte_hash((self.project / self.artifact_path).read_bytes()),
              'source': 'proposal', 'replacesTransactionId': self.artifact_tx, 'data': data}
        message = self.expect('INVALID_OPERATION', prepare_apply, self.project, self.changeset(op))
        self.assertIn(JOURNAL_ONLY_REASON, message)

    def test_the_trash_entry_restores_its_node_after_the_repair(self):
        self.rewrite(self.trash_path, lambda d: d['node'].update(title=''))
        _, result = self.restore(self.trash_path)
        tx = result['transactionId']
        HistoryQuery(self.project).verify()
        trace = HistoryQuery(self.project).trace(result['changeSetId'])
        self.assertFalse(trace['rollbackAvailable'])
        self.expect('UNSUPPORTED_OPERATION', prepare_rollback, self.project, result['changeSetId'], 'undo')
        # the deletion's own rollback no longer matches the repaired entry; inspan restore still works.
        self.expect('ROLLBACK_CONFLICT', prepare_rollback, self.project, self.deletion_change, 'undo')
        entry = self.read(self.trash_path)
        self.assertEqual(entry['revision'], 2)
        self.apply(prepare_node_restore(self.project, self.trash))
        node = self.read(f'model/nodes/{self.node}.json')
        self.assertEqual((node['title'], node['lifecycle']), ('Gone feature', 'draft'))
        self.assertFalse((self.project / self.trash_path).exists())
        self.assertEqual([i['path'] for i in load_manifest(self.project, tx)['files'] if i['path'] == self.trash_path],
                         [self.trash_path])

    def test_an_outside_edit_then_an_update_keeps_one_head(self):
        # A valid outside edit of an Artifact, then a Core update: the update is the last write,
        # so a later break still has a single journaled version to restore.
        self.rewrite(self.artifact_path, lambda d: d.update(description='edited outside Core'))
        artifact = self.read(self.artifact_path)
        update = self.propose({'opId': 'op_describe', 'action': 'update_artifact', 'artifactId': self.artifact,
                               'expectedRevision': artifact['revision'],
                               'changes': [{'op': 'replace', 'path': '/description', 'value': 'by Core'}]})
        self.truncate(self.artifact_path)
        record = self.record(self.artifact_path)
        self.assertEqual((record['state'], record['headTransactionId']), ('edited', update['transactionId']))
        self.restore(self.artifact_path)
        self.assertEqual(self.read(self.artifact_path)['description'], 'by Core')

    def test_the_cli_restores_by_path(self):
        self.truncate(self.artifact_path)
        code, out, err = run(self.project, 'repair', self.artifact_path, '--out', self.project.parent / 'r.json')
        self.assertEqual(code, 0, err)
        prepared = json.loads((self.project.parent / 'r.json').read_text(encoding='utf-8'))
        self.assertEqual(prepared['repairs'][0]['entity'], 'artifact')
        code, out, _ = run(self.project, 'repair', '--check')
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)['records'][0]['path'], self.artifact_path)


class ProposalTests(ArtifactTrashCase):
    def break_both(self):
        """A broken Artifact (route 1) next to a never-journaled Node only a rewrite repairs."""
        self.truncate(self.artifact_path)
        self.rewrite('model/nodes/n_ux_005.json', lambda d: d.update(title=''))

    def test_one_proposal_restores_the_artifact_and_rewrites_the_node(self):
        self.break_both()
        refused = self.refused_targets(prepare_restore, self.project, all_records=True)
        self.assertEqual(set(refused), {'model/nodes/n_ux_005.json'})
        self.assertEqual(check_repairs(self.project)['commands'], ['inspan repair --draft-out repair.proposal.json --all'])
        proposal, report = draft_repair_proposal(self.project, all_records=True)
        self.assertEqual(proposal['schemaVersion'], '0.0.1')
        ops = {op['path']: op for op in proposal['operations']}
        self.assertEqual(ops[self.artifact_path]['action'], 'restore_journal_artifact')
        self.assertEqual(ops[self.artifact_path]['basis'], 'source_explicit')
        self.assertEqual(ops['model/nodes/n_ux_005.json']['action'], 'replace_node')
        target = next(t for t in report['targets'] if t['path'] == self.artifact_path)
        self.assertEqual(target['filledFrom'], 'journal')
        node = ops['model/nodes/n_ux_005.json']
        node['node']['title'] = 'Status display'
        node.pop('blockedBy', None)
        proposal.update(status='ready', questions=[])
        self.assertEqual(check_proposal(proposal, self.project)['errors'], [])
        change, info = compile_proposal(proposal, self.project)
        self.assertEqual(change['schemaVersion'], '0.0.1')
        self.assertEqual({(op['entity'], op['source']) for op in change['operations']},
                         {('artifact', 'journal'), ('node', 'proposal')})
        self.assertEqual({r['path'] for r in info['repairs']}, set(ops))
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['approvalRequirement']['alwaysExplicit'], ['artifact.repair', 'node.repair'])
        self.apply(prepared)
        self.assertEqual(check_repairs(self.project)['status'], 'ok')

    def test_restore_journal_rules(self):
        self.truncate(self.artifact_path)
        proposal, _ = draft_repair_proposal(self.project, [self.artifact_path])
        [op] = proposal['operations']
        self.assertEqual(check_proposal(proposal, self.project)['errors'], [])
        cases = {
            "'0.0.1' was expected": dict(proposal, schemaVersion='0.9.0'),
            'changed since the Proposal was written': dict(proposal, operations=[dict(op, baseFileHash='0' * 64)]),
            "does not match '^model/artifacts/": dict(proposal, operations=[dict(op, path='model/nodes/n_ux_005.json')]),
            'only one replace_*, discard_*, restore_journal_* or rekey_node per file': dict(proposal, operations=[
                op, dict(op, opId='op_repair_009')]),
            'not repaired by this': proposal,  # n_ux_005 is broken too: one ChangeSet repairs both
        }
        for text, value in cases.items():
            if text == 'not repaired by this':
                self.rewrite('model/nodes/n_ux_005.json', lambda d: d.update(title=''))
            with self.subTest(text=text):
                errors = check_proposal(value, self.project)['errors']
                self.assertTrue(any(text in error for error in errors), errors)
                with self.assertRaises(CompileError):
                    compile_proposal(value, self.project)

    def test_an_unrecorded_trash_entry_cannot_be_restored_by_a_proposal(self):
        path = 'trash/nodes/t_handmade_001.json'
        (self.project / path).write_text('{', encoding='utf-8')
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                    'status': 'ready', 'summary': 'Restore', 'questions': [],
                    'operations': [{'opId': 'op_repair_001', 'action': 'restore_journal_trash', 'path': path,
                                    'baseFileHash': byte_hash(b'{'), 'basis': 'user_explicit', 'reason': 'x'}]}
        errors = check_proposal(proposal, self.project)['errors']
        self.assertTrue(any('cannot be restored from the journal: no journaled write' in e for e in errors), errors)


class ErasureTests(ArtifactTrashCase):
    def test_erasing_a_node_whose_trash_entry_was_repaired(self):
        self.truncate(self.trash_path)
        _, result = self.restore(self.trash_path)
        tx = result['transactionId']
        self.apply(prepare_erasure(self.project, self.node))
        HistoryQuery(self.project).verify()
        manifest = load_manifest(self.project, tx)
        [item] = [i for i in manifest['files'] if i['path'] == self.trash_path]
        self.assertEqual(item['erased'], {'entity': 'trash', 'targetId': self.trash, 'nodeId': self.node})
        self.assertIsNone(item['before'])
        self.assertNotIn('beforeOpaque', item)
        self.assertNotIn('repairs', manifest['request'])
        self.assertEqual([op['action'] for op in manifest['request']['changeSet']['operations']], ['erased'])
        stored = b''.join(p.read_bytes() for p in self.project.rglob('*') if p.is_file())
        self.assertNotIn(SECRET.encode(), stored)
        self.assertEqual(check_repairs(self.project)['status'], 'ok')

    def test_an_artifact_repair_keeps_its_bytes_when_another_node_is_erased(self):
        self.truncate(self.artifact_path)
        _, result = self.restore(self.artifact_path)
        tx = result['transactionId']
        before = load_manifest(self.project, tx)
        self.apply(prepare_erasure(self.project, self.node))  # the Artifact binds n_prd_003, not this Node
        self.assertEqual(load_manifest(self.project, tx)['files'], before['files'])


class DisplayTests(ArtifactTrashCase):
    def test_the_gui_offers_the_restore_command(self):
        self.truncate(self.artifact_path)
        ctx = gui_api.GuiContext(self.project)
        repair = gui_api.project_payload(ctx)['gui']['repair']
        [record] = check_repairs(self.project)['records']
        out = prepared_file([record_key(record)])  # one target: --all names the same file
        line = lambda *argv: gui_api.repair_line(ctx, ctx.cache.current(), ['repair', *argv, '--out', out])  # noqa: E731
        self.assertEqual(repair['byPath'][self.artifact_path], {'name': 'repair', 'command': line(self.artifact_path)})
        self.assertIn(' --approve ', repair['byPath'][self.artifact_path]['command'], 'prepared, approved and applied in one line')
        self.assertEqual(repair['all'], line('--all'))
        detail = gui_api.broken_payload(ctx, self.artifact_path)['gui']
        self.assertEqual(detail['cli']['repair'], repair['byPath'][self.artifact_path]['command'])

    def test_the_gui_offers_no_rewrite_that_would_drop_an_artifacts_outside_edits(self):
        # An edited Artifact: restoring drops the edit, and no Proposal rewrites an Artifact, so the GUI must not
        # offer `--draft-out` as the way to keep it (that draft is the same journal restore).
        self.rewrite(self.artifact_path, lambda d: d['bindings'][0].update(relation='obeys'))
        [record] = check_repairs(self.project)['records']
        self.assertEqual((record['droppedEdits'], record['routes']['proposal']['available']), (['/bindings'], False))
        ctx = gui_api.GuiContext(self.project)
        own = gui_api.project_payload(ctx)['gui']['repair']['byPath'][self.artifact_path]
        self.assertEqual(own, {'name': 'repair', 'droppedEdits': ['/bindings'],
                               'command': gui_api.repair_line(ctx, ctx.cache.current(), ['repair', self.artifact_path, '--out',
                                                                                        prepared_file([record_key(record)])])})
        detail = gui_api.broken_payload(ctx, self.artifact_path)['gui']
        self.assertNotIn('rewrite', detail['cli'])
        self.assertEqual(detail['repair']['droppedEdits'], ['/bindings'])

    def test_the_gui_names_why_an_unrecorded_entry_has_no_command(self):
        path = 'trash/nodes/t_handmade_001.json'
        (self.project / path).write_text('{', encoding='utf-8')
        ctx = gui_api.GuiContext(self.project)
        repair = gui_api.project_payload(ctx)['gui']['repair']
        self.assertEqual(repair['byPath'][path], {'reason': f'no journaled write; {JOURNAL_ONLY_REASON}'})
        self.assertIsNone(repair['all'])


if __name__ == '__main__':
    import unittest
    unittest.main()
