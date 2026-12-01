"""Journal restore: `inspan repair <target>…` and `inspan repair --all`.

Each case copies tests/fixtures/minimal, journals real writes through compile -> prepare -> apply, breaks
files outside Core, then plans the restore with prepare_restore (or the CLI) and runs the real
approve/apply. A restore puts back each path's last journaled write one revision up, keeps its
lifecycle, and leaves a model that `inspan validate` passes. Refusals list every target at once.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

from project_support import MINIMAL, MINIMAL_PROPOSALS
from test_repair_engine import plain_names
from inspan.core import apply_engine as engine
from inspan.cli import main as cli
from inspan.cli import apply as cli_apply
from inspan.core import repair_restore
from inspan.core.apply_engine import ApplyError, apply_changeset, load_manifest, prepare_apply, repair_revision
from inspan.core.erasure import prepare_erasure
from inspan.core.model_repair import check_repairs, repair_records
from inspan.core.model_store import (INDEX_PATH, byte_hash, decode_json, encode_json, read_snapshot,
                                     transaction_index)
from inspan.core.node_trash import prepare_node_deletion
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.repair_restore import RepairTargetError, prepare_restore
from inspan.core.validate import validate_project

DOM = 'n_dom_002'                        # journaled by case-hold-resolved
DOM_PATH = f'model/nodes/{DOM}.json'
BASELINE = 'n_prd_003'                   # approved, never journaled
BASELINE_PATH = f'model/nodes/{BASELINE}.json'
VIEW = 'v_case_overview'
VIEW_PATH = f'model/views/{VIEW}.json'


class RestoreCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-repair-restore-')
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / '.inspan'
        shutil.copytree(MINIMAL, self.project)
        (self.project / 'cache').mkdir()
        proposal = decode_json((MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json').read_bytes())
        change, info = compile_proposal(proposal, self.project)
        self.first_tx = self.apply(prepare_apply(self.project, change))['transactionId']
        self.created = info['temporaryIds']['tmp:notify_requirement']
        self.edge = next(op['targetId'] for op in change['operations'] if op['entity'] == 'edge')
        self.edge_path = f'model/edges/{self.edge}.json'

    # -- helpers ---------------------------------------------------------------------------
    def apply(self, prepared):
        approval = {'status': 'approved', 'requestHash': prepared['requestHash'],
                    'approvedBy': 'test-human', 'approvedAt': '2026-11-03T00:00:00Z',
                    'approvedVia': 'interactive_tty'}
        result = apply_changeset(self.project, prepared, approval)
        self.assertEqual(result['status'], 'applied', result)
        return result

    def propose(self, *operations):
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                    'status': 'ready', 'summary': 'Repair restore fixture', 'questions': [],
                    'operations': [dict(op, basis='user_explicit', reason='Repair restore fixture') for op in operations]}
        change, info = compile_proposal(proposal, self.project)
        return self.apply(prepare_apply(self.project, change)), info

    def journal_view(self):
        result, _ = self.propose({'opId': 'op_view', 'action': 'update_view', 'viewId': VIEW, 'expectedRevision': 1,
                                  'changes': [{'op': 'replace', 'path': '/title', 'value': 'Renamed'}]})
        return result['transactionId']

    def read(self, path):
        return decode_json((self.project / path).read_bytes())

    def rewrite(self, path, change):
        document = self.read(path)
        change(document)
        (self.project / path).write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')

    def truncate(self, path):
        file = self.project / path
        file.write_bytes(file.read_bytes().rstrip()[:-1])

    def snapshot(self):
        return {path: raw for path, raw in read_snapshot(self.project).items() if not path.startswith('cache/')}

    def restore(self, *targets, **options):
        """Plan, approve and apply; then the model is valid and every restored file is its journal value one up."""
        prepared = prepare_restore(self.project, targets, **options)
        self.assertEqual(prepared['kind'], 'prepared_apply')
        self.apply(prepared)
        errors, _ = validate_project(self.project, quiet=True)
        self.assertEqual(errors, [])
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        for op in prepared['changeSet']['operations']:
            self.assertEqual((op['source'], op['action']), ('journal', 'repair'))
            self.assertEqual(op['sourceTransactionId'], op['replacesTransactionId'])
            self.assertEqual(self.read(op['path']), op['data'])
        return prepared

    def refuse(self, *targets, code='INVALID_INPUT', **options):
        before = self.snapshot()
        with self.assertRaises(ApplyError) as caught:
            prepare_restore(self.project, targets, **options)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(self.snapshot(), before)
        return caught.exception

    def problems(self, exc):
        return {item['target']: item['problem'] for item in exc.targets}


class BreakTests(RestoreCase):
    def test_deleted_title_comes_back_one_revision_up_with_its_lifecycle(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        prepared = self.restore(DOM_PATH)
        self.assertEqual(self.read(DOM_PATH), dict(journaled, revision=journaled['revision'] + 1))
        [op] = prepared['changeSet']['operations']
        self.assertEqual((op['id'], op['targetId'], op['sourceTransactionId']), ('op_repair_001', DOM, self.first_tx))
        change = prepared['changeSet']
        self.assertEqual((change['schemaVersion'], change['trigger']['entity'], change['trigger']['targetId']),
                         ('0.0.1', 'external', 'journal_restore'))
        self.assertEqual(change['trigger']['reason'], f'Restore the journaled version of 1 broken record(s): {DOM_PATH}')
        self.assertNotIn('droppedEdits', prepared['repairs'][0])  # only the broken field changed
        self.assertFalse(any('drops the outside edits' in w for w in prepared['warnings']))

    def test_broken_revision_by_id(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.update(revision='x'))
        self.restore(DOM)
        self.assertEqual(self.read(DOM_PATH)['revision'], journaled['revision'] + 1)

    def test_a_higher_outside_revision_counts(self):
        self.rewrite(DOM_PATH, lambda d: (d.pop('title'), d.update(revision=10)))
        self.restore(DOM_PATH)
        self.assertEqual(self.read(DOM_PATH)['revision'], 11)

    def test_truncated_json_is_journaled_opaque_and_listed_in_the_log(self):
        self.truncate(DOM_PATH)
        result = self.apply(prepare_restore(self.project, [DOM_PATH]))
        manifest = load_manifest(self.project, result['transactionId'])
        self.assertEqual(manifest['schemaVersion'], '0.0.1')
        item = next(i for i in manifest['files'] if i['path'] == DOM_PATH)
        self.assertTrue(item['beforeOpaque'])
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(['--project', str(self.project), 'log', '--entity', 'node', '--target', DOM])
        self.assertEqual(code, 0)
        self.assertIn(result['changeSetId'], [item['changeSetId'] for item in json.loads(out.getvalue())['items']])

    def test_deleted_id_resolves_by_file_name(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('id'))
        prepared = self.restore(DOM)
        self.assertEqual(prepared['changeSet']['operations'][0]['path'], DOM_PATH)
        self.assertEqual(self.read(DOM_PATH)['id'], DOM)

    def test_truncated_edge_by_id(self):
        self.truncate(self.edge_path)
        prepared = self.restore(self.edge)
        self.assertEqual(prepared['changeSet']['operations'][0]['entity'], 'edge')

    def test_outside_edits_beyond_the_broken_field_are_named(self):
        self.rewrite(DOM_PATH, lambda d: (d.pop('title'), d['content'].update(note='kept outside')))
        prepared = prepare_restore(self.project, [DOM_PATH])
        self.assertEqual(prepared['repairs'][0]['droppedEdits'], ['/content/note'])
        warning = next(w for w in prepared['warnings'] if 'drops the outside edits' in w)
        self.assertIn(f'Repair {DOM_PATH}: restoring the journaled version drops the outside edits to /content/note', warning)
        self.assertIn('rewrite it with a Proposal', warning)


class SelectionTests(RestoreCase):
    def test_several_targets_make_one_changeset_sorted_by_path(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.truncate(self.edge_path)
        prepared = self.restore(DOM_PATH, self.edge)
        self.assertEqual([(op['id'], op['path']) for op in prepared['changeSet']['operations']],
                         [('op_repair_001', self.edge_path), ('op_repair_002', DOM_PATH)])

    def test_all_restores_every_broken_record_at_once(self):
        self.journal_view()
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.truncate(self.edge_path)
        self.truncate(VIEW_PATH)
        self.assertEqual(plain_names(check_repairs(self.project)['commands']),
                         ['inspan repair --all --out repair.prepared.json', 'inspan repair --draft-out repair.proposal.json --all'])
        prepared = self.restore(all_records=True)
        self.assertEqual(sorted(op['path'] for op in prepared['changeSet']['operations']),
                         sorted([DOM_PATH, self.edge_path, VIEW_PATH]))

    def test_all_is_refused_when_one_record_has_no_journal_route(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.rewrite(BASELINE_PATH, lambda d: d.update(revision='x'))
        exc = self.refuse(all_records=True)
        self.assertEqual(self.problems(exc), {BASELINE_PATH: 'no_journal_route'})
        message = str(exc)
        self.assertIn('every broken record must be repaired in one ChangeSet, but 1 cannot be restored', message)
        self.assertIn(f'{BASELINE_PATH} (unrecorded: no journaled write; rewrite it with a Proposal', message)
        self.assertIn('rewrite them all with one Proposal (inspan repair --draft-out repair.proposal.json --all)', message)
        self.assertNotIn(DOM_PATH, message)
        self.assertEqual(plain_names(check_repairs(self.project)['commands']),
                         ['inspan repair --draft-out repair.proposal.json --all'])

    def test_named_targets_that_leave_another_broken_record_are_refused_by_apply(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.truncate(self.edge_path)
        message = str(self.refuse(DOM_PATH, code='INVALID_MODEL'))
        self.assertIn(f'1 broken record(s) are not repaired by this ChangeSet: {self.edge_path}', message)
        self.assertIn('inspan repair --all --out repair.prepared.json, or name every path', plain_names(message))
        # The same --all (and file name, from every target's record key) as `inspan repair --check` prints.
        self.assertIn(f"({check_repairs(self.project)['commands'][0]}, or name every path)", message)

    def test_key_and_duplicate_names_resolve_to_one_operation(self):
        key = self.read(DOM_PATH)['key']
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        prepared = prepare_restore(self.project, [key, DOM, DOM_PATH])
        self.assertEqual([op['path'] for op in prepared['changeSet']['operations']], [DOM_PATH])

    def test_all_picks_only_the_edited_holder_of_a_duplicate_key(self):
        key = self.read(BASELINE_PATH)['key']
        self.rewrite(DOM_PATH, lambda d: d.update(key=key))
        exc = self.refuse(BASELINE_PATH)
        self.assertEqual(self.problems(exc), {BASELINE_PATH: 'not_broken'})
        self.assertIn('the duplicate key comes from', str(exc))
        prepared = self.restore(all_records=True)
        self.assertEqual([op['path'] for op in prepared['changeSet']['operations']], [DOM_PATH])
        self.assertEqual(self.read(BASELINE_PATH)['key'], key)


class RefusalTests(RestoreCase):
    def test_unrecorded_record_points_to_a_proposal(self):
        self.rewrite(BASELINE_PATH, lambda d: d.update(revision='x'))
        exc = self.refuse(BASELINE)
        self.assertIsInstance(exc, RepairTargetError)
        [item] = exc.targets
        self.assertEqual((item['problem'], item['state'], item['path'], item['entity']),
                         ('no_journal_route', 'unrecorded', BASELINE_PATH, 'node'))
        self.assertIn(f'rewrite it with a Proposal (inspan repair --draft-out repair.proposal.json {BASELINE_PATH})',
                      item['reason'])
        self.assertEqual(exc.as_dict()['targets'], exc.targets)

    def test_a_duplicate_id_copy_is_discarded_only_by_name(self):
        copy = 'model/nodes/n_dom_002_copy.json'
        (self.project / copy).write_bytes((self.project / DOM_PATH).read_bytes())
        exc = self.refuse(DOM_PATH, copy)
        # The file at its own path is kept; the copy has no journal route and is never discarded implicitly.
        self.assertEqual(self.problems(exc), {DOM_PATH: 'not_broken', copy: 'no_journal_route'})
        reason = next(item['reason'] for item in exc.targets if item['path'] == copy)
        self.assertIn(f'discard it by name (inspan repair --discard {copy} --out repair.prepared.json', plain_names(reason))
        # Named after the record's key, as --check names its discard (model_repair.record_key).
        [line] = [c for r in check_repairs(self.project)['records'] if r['path'] == copy
                  for c in r['commands'] if '--discard' in c]
        self.assertIn(f'discard it by name ({line};', reason)
        exc = self.refuse(DOM)  # the id names both files
        self.assertEqual(self.problems(exc), {DOM: 'ambiguous_target'})
        self.assertIn('name a path', str(exc))

    def test_erased_node_by_file_and_by_id(self):
        result, info = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:erased',
                                     'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'erased',
                                              'content': {'description': 'erased'}}})
        node_id = info['temporaryIds']['tmp:erased']
        self.apply(prepare_erasure(self.project, node_id))
        self.assertEqual(self.problems(self.refuse(node_id)), {node_id: 'erased'})
        path = f'model/nodes/{node_id}.json'
        (self.project / path).write_text('{', encoding='utf-8')
        self.assertEqual(self.problems(self.refuse(path)), {path: 'erased'})

    def test_trashed_node_names_its_restore(self):
        _, info = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:trashed',
                                'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'trashed',
                                         'content': {'description': 'trashed'}}})
        node_id = info['temporaryIds']['tmp:trashed']
        self.apply(prepare_node_deletion(self.project, node_id))
        exc = self.refuse(node_id)
        self.assertEqual(self.problems(exc), {node_id: 'trashed'})
        self.assertIn('use inspan restore ', str(exc))

    def test_unknown_out_of_scope_and_valid_targets_are_listed_together(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        exc = self.refuse(DOM_PATH, 'n_nope', 'changes/chg_nope.json', BASELINE, 'model/nodes/n_nope.json')
        self.assertEqual(self.problems(exc), {'n_nope': 'unknown', 'changes/chg_nope.json': 'out_of_scope',
                                              BASELINE: 'not_broken', 'model/nodes/n_nope.json': 'unknown'})
        self.assertTrue(str(exc).startswith('cannot restore 4 target(s) from the journal: '))
        self.assertIn('drop it from the targets', str(exc))
        self.assertEqual(exc.as_dict()['code'], 'INVALID_INPUT')

    def test_ambiguous_key(self):
        key = self.read(BASELINE_PATH)['key']
        self.rewrite(DOM_PATH, lambda d: d.update(key=key, title=None))
        self.rewrite(BASELINE_PATH, lambda d: d.update(title=None))
        exc = self.refuse(key)
        self.assertEqual(self.problems(exc), {key: 'ambiguous_target'})
        self.assertIn(BASELINE_PATH, str(exc))

    def test_a_journal_that_differs_from_its_index_is_refused(self):
        # The cached index is never used (next test); an index that still disagrees with the
        # checked manifest, say from a race, refuses the target.
        self.truncate(DOM_PATH)
        original = engine.transaction_index

        def disagreeing(project, **options):
            index = original(project, **options)
            index[self.first_tx]['files'][DOM_PATH][1] = 'b' * 64
            return index
        with patch.object(engine, 'transaction_index', disagreeing):
            exc = self.refuse(DOM_PATH)
        self.assertEqual(self.problems(exc), {DOM_PATH: 'journal_invalid'})
        self.assertIn('differs from its index', str(exc))

    def test_a_stale_cached_index_never_picks_an_older_write(self):
        # Dropping a path from the derived index's newer write would make the older
        # write the head. Repairs rebuild the index from every manifest, so the newest title returns.
        newest, _ = self.propose({'opId': 'op_retitle', 'action': 'update_node', 'nodeId': DOM,
                                  'expectedRevision': self.read(DOM_PATH)['revision'],
                                  'changes': [{'op': 'replace', 'path': '/title', 'value': 'Newest title'}]})
        index = decode_json((self.project / INDEX_PATH).read_bytes())
        del index['transactions'][newest['transactionId']]['files'][DOM_PATH]
        (self.project / INDEX_PATH).write_bytes(encode_json(index))
        self.truncate(DOM_PATH)
        prepared = self.restore(DOM_PATH)
        [op] = prepared['changeSet']['operations']
        self.assertEqual(op['replacesTransactionId'], newest['transactionId'])
        self.assertEqual(self.read(DOM_PATH)['title'], 'Newest title')

    def test_a_journaled_version_that_fails_the_current_schema_is_refused(self):
        self.truncate(DOM_PATH)
        with patch.object(repair_restore, 'validate_entity', side_effect=CompileError('title: too short')):
            exc = self.refuse(DOM_PATH)
        self.assertEqual(self.problems(exc), {DOM_PATH: 'journal_invalid'})
        self.assertIn('fails the current schema (title: too short)', str(exc))

    def test_arguments(self):
        self.refuse()
        self.refuse(DOM_PATH, all_records=True)
        self.refuse(DOM_PATH, reason=' ')


class CommandLineTests(RestoreCase):
    def run_cli(self, *args, project=True):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([*(['--project', str(self.project)] if project else []), *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def test_round_trip_ends_valid_and_a_second_run_has_nothing_to_do(self):
        self.rewrite('config.json', lambda d: d['approval'].update(defaultMode='autonomous', layerModes={}))
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        work = self.project.parent
        prepared, approval = work / 'prepared.json', work / 'approval.json'
        code, out, err = self.run_cli('repair', DOM_PATH, '--out', prepared)
        self.assertEqual(code, 0, err)
        request = json.loads(prepared.read_bytes())
        self.assertEqual(request['kind'], 'prepared_apply')
        self.assertTrue(request['approvalRequirement']['required'])  # even when autonomous
        code, _, err = self.run_cli('approve', prepared, '--by', 'tester', '--non-interactive', project=False)
        self.assertEqual(code, 2)
        self.assertIn('NON_INTERACTIVE_APPROVAL', err)
        with patch.object(cli_apply, 'interactive', return_value=True), patch.object(cli_apply, 'confirm_interactively'):
            code, _, err = self.run_cli('approve', prepared, '--by', 'tester', '--out', approval, project=False)
        self.assertEqual(code, 0, err)
        code, out, err = self.run_cli('apply', prepared, '--approval', approval)
        self.assertEqual((code, json.loads(out)['status']), (0, 'applied'), err)
        self.assertEqual(self.run_cli('validate')[0], 0)
        self.assertEqual(self.run_cli('repair', '--check')[0], 0)
        unused = work / 'unused.json'
        for args in (('repair', '--all', '--out', unused), ('repair', DOM_PATH)):
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual((code, err), (0, ''))
                result = json.loads(out)
                self.assertEqual((result['kind'], result['status'], result['message']),
                                 ('repair_restore', 'ok', 'nothing to repair'))
        self.assertFalse(unused.exists())

    def test_refusal_envelope_lists_the_targets(self):
        self.rewrite(BASELINE_PATH, lambda d: d.update(revision='x'))
        code, out, err = self.run_cli('repair', BASELINE)
        self.assertEqual((code, out), (2, ''))
        error = json.loads(err)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertEqual([t['problem'] for t in error['targets']], ['no_journal_route'])


class HelperTests(RestoreCase):
    def test_repair_records_is_the_check_report(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        snapshot = read_snapshot(self.project)
        report, partition = repair_records(snapshot, transaction_index(self.project, write=False), self.project)
        self.assertEqual(report, check_repairs(self.project))
        self.assertEqual([e['path'] for e in partition.broken], [DOM_PATH])

    def test_repair_revision_ignores_unusable_values(self):
        items = [{'before': None, 'after': {'revision': 4}}, {'before': {'revision': True}, 'after': {'revision': 'x'}}]
        self.assertEqual(repair_revision(items, None), 5)
        self.assertEqual(repair_revision(items, {'revision': 9}), 10)
        self.assertEqual(repair_revision(items, {'revision': 2 ** 60}), 5)
        self.assertEqual(repair_revision([], {}), 1)
        self.assertEqual(byte_hash(None), None)


if __name__ == '__main__':
    unittest.main()
