"""`inspan export`: the model as JSON Lines with a cursor, through the real CLI on temporary copies of the minimal fixture.

A full export lists every live Node, Edge and View; `--since CURSOR` lists only what a later committed transaction
wrote, in its current state, with delete tombstones and erase lines; erased content never appears.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json

from test_cli_driver import APPROVAL, DriverCase, retry_proposal
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.export import encode_lines, export_events
from inspan.core.history import HistoryError
from inspan.core.node_trash import prepare_node_deletion
from inspan.core.proposal_compiler import compile_proposal

SECRET = 'Erased payload text 7f3a'


class ExportCase(DriverCase):
    def export(self, *args, code=0):
        output = self.run_cli('export', *args, code=code).stdout
        lines = [json.loads(line) for line in output.splitlines()]
        self.assertEqual(lines[-1]['kind'], 'cursor')
        self.assertEqual(lines[-1]['count'], len(lines) - 1)
        return lines[:-1], lines[-1]

    def apply(self, prepared):
        return apply_changeset(self.project, prepared, {**APPROVAL, 'requestHash': prepared['requestHash']})

    def change(self, proposal):
        """Compile, prepare and apply one Proposal; its ChangeSet ID."""
        changeset = compile_proposal(proposal, self.project)[0]
        self.assertEqual(self.apply(prepare_apply(self.project, changeset))['status'], 'applied')
        return changeset['id']

    def create_node(self, proposal_id='prop_export_new_001'):
        changeset_id = self.change({**retry_proposal(proposal_id), 'operations': [{
            'opId': 'op_new', 'action': 'create_node', 'tempId': 'tmp:new', 'basis': 'user_explicit',
            'reason': 'a Node with no references', 'node': {'layer': 'L6', 'type': 'feature_spec',
                                                          'title': SECRET, 'content': {'description': SECRET}}}]})
        return changeset_id, json.loads(self.run_cli('log', '--limit', '1').stdout)['items'][0]['operations'][0]['targetId']

    def model_ids(self, kind):
        return sorted(json.loads(path.read_text(encoding='utf-8'))['id']
                      for path in (self.project / 'model' / f'{kind}s').glob('*.json'))


class FullExportTests(ExportCase):
    def test_a_full_export_lists_every_node_edge_and_view_and_a_cursor(self):
        lines, cursor = self.export()
        for kind in ('node', 'edge', 'view'):
            self.assertEqual(sorted(line['id'] for line in lines if line['kind'] == kind), self.model_ids(kind))
        self.assertEqual({line['op'] for line in lines}, {'upsert'})
        node = next(line for line in lines if line['id'] == 'n_feat_012')
        self.assertEqual(list(node), ['kind', 'op', 'id', 'key', 'revision', 'hash', 'changeSetId', 'transactionId', 'doc'])
        self.assertEqual((node['key'], node['revision'], node['doc']['id']), ('FEAT-012', 1, 'n_feat_012'))
        self.assertIsNone(node['changeSetId'])  # the fixture's records were never written by a journal
        self.assertNotIn('key', next(line for line in lines if line['kind'] == 'edge'))
        self.assertEqual(cursor, {'kind': 'cursor', 'cursor': None, 'count': len(lines)})

    def test_entity_filter_and_out_file(self):
        lines, _ = self.export('--entity', 'edge')
        self.assertEqual({line['kind'] for line in lines}, {'edge'})
        out = self.app / 'feed.jsonl'
        printed = self.run_cli('export', '--entity', 'view,node', '--out', out).stdout.splitlines()
        self.assertEqual(len(printed), 1)
        cursor = json.loads(printed[0])
        self.assertEqual((cursor['kind'], cursor['outputPath']), ('cursor', str(out)))
        written = [json.loads(line) for line in out.read_text(encoding='utf-8').splitlines()]
        self.assertEqual({line['kind'] for line in written[:-1]}, {'node', 'view'})
        self.assertEqual(written[-1], {key: value for key, value in cursor.items() if key != 'outputPath'})
        error = self.error('export', '--out', out)  # never overwrites
        self.assertEqual(error['code'], 'OUTPUT_WRITE_FAILED')
        error = self.error('export', '--entity', 'node,trash')
        self.assertEqual((error['code'], error['action']), ('INVALID_QUERY', 'fix_input'))

    def test_export_is_read_only_and_carries_no_exit_code(self):
        self.run_cli('export')  # the first gate creates the lock file
        before = {path: (self.app / path).read_bytes() for path in self.files()}
        output = self.run_cli('export').stdout
        self.assertNotIn('exitCode', output)
        self.assertEqual({path: (self.app / path).read_bytes() for path in self.files()}, before)


class SinceExportTests(ExportCase):
    def test_since_a_cursor_lists_only_the_records_written_after_it(self):
        self.change(retry_proposal('prop_export_first_001', 'first text'))
        _, cursor = self.export()
        self.assertTrue(cursor['cursor'].startswith('tx_'))
        lines, after = self.export('--since', cursor['cursor'])
        self.assertEqual((lines, after['cursor']), ([], cursor['cursor']))
        second = retry_proposal('prop_export_second_001', 'second text')
        second['operations'][0]['expectedRevision'] = 2
        changeset_id = self.change(second)
        lines, after = self.export('--since', cursor['cursor'])
        self.assertEqual([(line['kind'], line['op'], line['id']) for line in lines], [('node', 'upsert', 'n_feat_012')])
        self.assertEqual(lines[0]['changeSetId'], changeset_id)
        self.assertEqual(lines[0]['transactionId'], after['cursor'])
        self.assertEqual(lines[0]['doc']['content']['description'], 'second text')
        self.assertNotEqual(after['cursor'], cursor['cursor'])
        self.assertEqual(self.export('--since', after['cursor'])[0], [])

    def test_deleting_a_node_emits_a_delete_tombstone(self):
        _, node = self.create_node()
        _, cursor = self.export()
        prepared = prepare_node_deletion(self.project, node)
        self.assertEqual(self.apply(prepared)['status'], 'applied')
        lines, _ = self.export('--since', cursor['cursor'])
        self.assertEqual(len(lines), 1)
        tombstone = lines[0]
        self.assertEqual((tombstone['kind'], tombstone['op'], tombstone['id']), ('node', 'delete', node))
        self.assertEqual(tombstone['changeSetId'], prepared['changeSet']['id'])
        self.assertTrue(tombstone['trashId'].startswith('t_'))
        self.assertTrue((self.project / 'trash' / 'nodes' / f"{tombstone['trashId']}.json").is_file())
        self.assertNotIn('doc', tombstone)
        self.assertNotIn(node, [line['id'] for line in self.export()[0]])

    def test_a_permanent_erasure_emits_an_erase_line_without_content(self):
        _, node = self.create_node()
        _, cursor = self.export()
        self.assertIn(SECRET, self.run_cli('export').stdout)
        prepared = prepare_node_deletion(self.project, node, permanent=True)
        self.assertEqual(self.apply(prepared)['status'], 'applied')
        output = self.run_cli('export', '--since', cursor['cursor']).stdout
        self.assertNotIn(SECRET, output)
        lines = [json.loads(line) for line in output.splitlines()]
        self.assertEqual(lines[:-1], [{'kind': 'node', 'op': 'erase', 'id': node, 'erasureId': prepared['erasureId']}])
        self.assertEqual(lines[-1]['cursor'], prepared['erasureId'])  # the newest journal event
        full = self.run_cli('export').stdout
        self.assertNotIn(SECRET, full)
        self.assertNotIn(node, [json.loads(line).get('id') for line in full.splitlines()])
        # an export since a cursor from before the Node existed shows its erasure, never its content
        self.assertNotIn(SECRET, self.run_cli('export', '--since', prepared['erasureId']).stdout)

    def test_an_unknown_cursor_is_refused(self):
        error = self.error('export', '--since', 'tx_' + '0' * 32)
        self.assertEqual((error['code'], error['action'], error['retryable']), ('UNKNOWN_CURSOR', 'fix_input', False))


class CoreExportTests(ExportCase):
    def test_core_api_and_encoding(self):
        lines = export_events(self.project, entities=('view',))
        self.assertEqual([line['kind'] for line in lines], ['view', 'cursor'])
        encoded = encode_lines(lines)
        self.assertTrue(encoded.endswith(b'\n'))
        self.assertEqual([json.loads(line) for line in encoded.decode('utf-8').splitlines()], lines)
        for bad in ((), ('node', 'node'), 'node', ('artifact',)):
            with self.subTest(entities=bad), self.assertRaises(HistoryError) as caught:
                export_events(self.project, entities=bad)
            self.assertEqual(caught.exception.code, 'INVALID_QUERY')
        with self.assertRaises(HistoryError) as caught:
            export_events(self.project, since='tx_missing')
        self.assertEqual(caught.exception.code, 'UNKNOWN_CURSOR')
