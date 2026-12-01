"""Discarding duplicate-id copies.

Each case copies tests/fixtures/minimal, journals real writes, then copies a record's file under
another name outside Core. The file at its own path is kept; a copy no journaled write left is
removed only when named (`inspan repair --discard`, `discard_*`), in the same ChangeSet as every
other repair, approved by a human, and kept byte-exact in the journal.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

from project_support import MINIMAL, MINIMAL_PROPOSALS
from test_repair_engine import plain_names
from inspan.core import apply_engine as engine
from inspan.cli import main as cli
from inspan.core.apply_engine import (ApplyError, apply_changeset, load_manifest, prepare_apply, recover_transaction,
                                   unpack)
from inspan.core.erasure import prepare_erasure
from inspan.core.history import HistoryQuery
from inspan.core.model_repair import check_repairs, journal_head, journal_writes
from inspan.core.model_store import byte_hash, decode_json, pending_transactions, transaction_index
from inspan.core.node_trash import prepare_node_deletion
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.repair_proposal import draft_repair_proposal
from inspan.core.repair_restore import RepairTargetError, prepare_restore
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import check_proposal

DOM = 'n_dom_002'
DOM_PATH = f'model/nodes/{DOM}.json'
COPY = 'model/nodes/copy of n_dom_002.json'  # no valid id: only a discard can remove it
BASELINE_PATH = 'model/nodes/n_prd_003.json'  # approved, never journaled


class SimulatedCrash(BaseException):
    pass


class DiscardCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-discard-')
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / '.inspan'
        shutil.copytree(MINIMAL, self.project)
        (self.project / 'cache').mkdir()
        proposal = decode_json((MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json').read_bytes())
        change, _ = compile_proposal(proposal, self.project)
        self.first_tx = self.apply(prepare_apply(self.project, change))['transactionId']

    def approval(self, prepared):
        return {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-human',
                'approvedAt': '2026-11-07T00:00:00Z', 'approvedVia': 'interactive_tty'}

    def apply(self, prepared):
        result = apply_changeset(self.project, prepared, self.approval(prepared))
        self.assertEqual(result['status'], 'applied', result)
        return result

    def propose(self, *operations):
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                    'status': 'ready', 'summary': 'Discard fixture', 'questions': [],
                    'operations': [dict(op, basis='user_explicit', reason='Discard fixture') for op in operations]}
        change, info = compile_proposal(proposal, self.project)
        return self.apply(prepare_apply(self.project, change)), info

    def read(self, path):
        return decode_json((self.project / path).read_bytes())

    def write(self, path, document):
        (self.project / path).write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')

    def copy(self, source=DOM_PATH, target=COPY, **changes):
        self.write(target, dict(self.read(source), **changes))

    def records(self):
        return {item['path']: item for item in check_repairs(self.project)['records']}

    def snapshot(self):
        return {p.relative_to(self.project).as_posix(): p.read_bytes() for p in self.project.rglob('*')
                if p.is_file() and 'cache' not in p.parts}

    def expect(self, code, function, *args, **kwargs):
        before = self.snapshot()
        with self.assertRaises(ApplyError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertEqual(self.snapshot(), before)
        return str(caught.exception)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(['--project', str(self.project), *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def assert_repaired(self):
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(check_repairs(self.project)['status'], 'ok')


class CheckTests(DiscardCase):
    def test_the_copy_is_discardable_and_the_record_at_its_own_path_is_kept(self):
        self.copy()
        records = self.records()
        self.assertEqual(set(records), {DOM_PATH, COPY})
        copy = records[COPY]
        self.assertEqual((copy['cause'], copy['state'], copy['id']), ('duplicate_id', 'unrecorded', DOM))
        self.assertEqual(copy['routes']['discard'], {'available': True, 'keptPaths': [DOM_PATH]})
        self.assertEqual(copy['routes']['proposal'], {'available': False, 'reason': 'the file name is not a valid id'})
        self.assertTrue(records[DOM_PATH]['routes']['journal']['reason'].startswith('not broken: '))
        code, out, _ = self.run_cli('repair', '--check')
        self.assertEqual(code, 1)
        self.assertEqual(plain_names(json.loads(out)['commands']),
                         [f"inspan repair --discard '{COPY}' --out repair.prepared.json"])

    def test_a_journaled_copy_whose_head_is_present_is_restored_not_discarded(self):
        # a record Core wrote at its own path, edited outside Core into a copy of another record.
        result, info = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:other',
                                     'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'other',
                                              'content': {'description': 'other'}}})
        other = f'model/nodes/{info["temporaryIds"]["tmp:other"]}.json'
        self.copy(target=other)
        item = self.records()[other]
        self.assertEqual((item['state'], item['routes']['discard']['available']), ('edited', False))
        self.assertIn('restore or rewrite it instead', item['routes']['discard']['reason'])
        self.expect('INVALID_INPUT', prepare_restore, self.project, discards=[other])
        self.apply(prepare_restore(self.project, [other]))
        self.assert_repaired()
        self.assertEqual(self.read(other)['title'], 'other')

    def test_without_a_kept_holder_the_choice_is_the_users(self):
        self.copy()
        self.copy(target='model/nodes/second copy.json')
        (self.project / DOM_PATH).unlink()
        result = check_repairs(self.project)
        self.assertEqual(result['commands'], [])  # never picks which copy stays
        records = {item['path']: item for item in result['records']}
        self.assertEqual(records[COPY]['routes']['discard'],
                         {'available': True, 'keptPaths': ['model/nodes/second copy.json']})


class DiscardTests(DiscardCase):
    def test_a_discard_removes_the_copy_and_keeps_its_bytes_in_the_journal(self):
        self.copy()
        raw = (self.project / COPY).read_bytes()
        prepared = prepare_restore(self.project, discards=[COPY])
        [op] = prepared['changeSet']['operations']
        self.assertEqual(op, {'id': 'op_discard_001', 'entity': 'node', 'action': 'repair', 'targetId': 'copy of n_dom_002',
                              'path': COPY, 'beforeFileHash': byte_hash(raw), 'source': 'discard',
                              'replacesTransactionId': None})
        self.assertEqual(prepared['changeSet']['schemaVersion'], '0.0.1')
        [summary] = prepared['repairs']
        self.assertEqual((summary['recordId'], summary['keptPaths'], summary['changes'], summary['revision']['to']),
                         (DOM, [DOM_PATH], [], None))
        requirement = prepared['approvalRequirement']
        self.assertEqual((requirement['required'], requirement['alwaysExplicit']), (True, ['node.repair']))
        self.assertNotIn('destructive_change', requirement['riskFlags'])
        result = self.apply(prepared)
        self.assertFalse((self.project / COPY).exists())
        self.assert_repaired()
        manifest = load_manifest(self.project, result['transactionId'])
        item = next(i for i in manifest['files'] if i['path'] == COPY)
        self.assertEqual((unpack(item['before']), item['after'], item['afterHash']), (raw, None, None))
        writes, _ = journal_writes(transaction_index(self.project, fresh=True))
        self.assertEqual(journal_head(writes[COPY])[0], 'absent')  # not reported missing
        history = HistoryQuery(self.project)
        [diff] = history.diff(result['changeSetId'])['files']
        self.assertEqual((diff['targetId'], diff['changes'][0]['kind'], diff['afterRevision']),
                         ('copy of n_dom_002', 'removed', None))
        log = history.list_changes(entity='node', target_id=DOM)
        self.assertIn('operation', next(i for i in log['items'] if i['changeSetId'] == result['changeSetId'])['matches'])
        message = self.expect('UNSUPPORTED_OPERATION', prepare_rollback, self.project, result['changeSetId'], 'undo')
        self.assertIn('cannot be rolled back', message)

    def test_both_copies_of_three_holders_go_in_one_changeset(self):
        self.copy()
        self.copy(target='model/nodes/n_dom_002_second.json')
        records = self.records()
        self.assertTrue(records['model/nodes/n_dom_002_second.json']['routes']['proposal']['available'])
        combined = check_repairs(self.project)['commands']
        self.assertEqual(plain_names(combined[0]), "inspan repair --discard 'model/nodes/copy of n_dom_002.json' --discard "
                                      'model/nodes/n_dom_002_second.json --out repair.prepared.json')
        message = self.expect('INVALID_MODEL', prepare_restore, self.project, discards=[COPY])
        self.assertIn('n_dom_002_second.json', message)  # decision 1: every copy in one ChangeSet
        self.apply(prepare_restore(self.project, discards=[COPY, 'model/nodes/n_dom_002_second.json']))
        self.assert_repaired()

    def test_discarding_every_holder_is_refused(self):
        self.copy()
        self.copy(target='model/nodes/second copy.json')
        (self.project / DOM_PATH).unlink()
        message = self.expect('INVALID_OPERATION', prepare_restore, self.project,
                              discards=[COPY, 'model/nodes/second copy.json'])
        self.assertIn('a discard keeps one holder of the id', message)

    def test_the_kept_holder_and_valid_files_are_not_discarded(self):
        self.copy()
        exc = self.expect('INVALID_INPUT', prepare_restore, self.project, discards=[DOM_PATH])
        self.assertIn('not broken: the duplicate id comes from', exc)
        (self.project / COPY).unlink()
        self.assertEqual(prepare_restore(self.project, discards=[BASELINE_PATH])['status'], 'ok')  # nothing broken

    def test_a_hand_built_discard_is_checked_like_inspan_repair(self):
        self.copy()
        raw = (self.project / COPY).read_bytes()
        op = {'id': 'op_discard_001', 'entity': 'node', 'action': 'repair', 'targetId': 'copy of n_dom_002',
              'path': COPY, 'beforeFileHash': byte_hash(raw), 'source': 'discard', 'replacesTransactionId': None}
        change = {'schemaVersion': '0.0.1', 'id': 'chg_discard_' + uuid.uuid4().hex[:12], 'status': 'planned',
                  'trigger': {'entity': 'external', 'targetId': 'repair', 'reason': 'discard'}, 'operations': [op],
                  'impacts': [], 'approval': {'status': 'pending'}, 'validation': {'status': 'unverified'},
                  'createdAt': '2026-11-07T00:00:00Z'}
        self.expect('PRECONDITION_CONFLICT', prepare_apply, self.project,
                    dict(change, operations=[dict(op, beforeFileHash='0' * 64)]))
        self.expect('PRECONDITION_CONFLICT', prepare_apply, self.project,
                    dict(change, operations=[dict(op, replacesTransactionId=self.first_tx)]))
        kept = dict(op, targetId=DOM, path=DOM_PATH, beforeFileHash=byte_hash((self.project / DOM_PATH).read_bytes()))
        self.expect('INVALID_OPERATION', prepare_apply, self.project, dict(change, operations=[kept]))
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['repairs'][0]['keptPaths'], [DOM_PATH])

    def test_a_copy_that_differs_warns_and_shows_what_leaves(self):
        self.copy(title='Copied and edited')
        prepared = prepare_restore(self.project, discards=[COPY])
        [summary] = prepared['repairs']
        self.assertEqual([c['path'] for c in summary['changes']], ['/title'])
        self.assertIn('destructive_change', prepared['approvalRequirement']['riskFlags'])
        self.assertTrue(any(w.startswith(f'Discard {COPY}: its content differs from the kept {DOM_PATH} at /title')
                            for w in prepared['warnings']))
        lines = cli.describe_request(prepared)
        self.assertIn(f'  {COPY} DISCARD copy of node {DOM} kept in {DOM_PATH}', ' '.join(lines))
        self.assertTrue(any('vs kept: /title' in line for line in lines))
        with self.assertRaises(cli.CLIError):
            cli.approve_request(prepared, Path('x'), by='agent', non_interactive=True)

    def test_a_copy_after_a_journaled_deletion_is_discarded_and_follows_it(self):
        # e_002 is deleted through Core; a file written there again outside Core copies e_001.
        result, _ = self.propose({'opId': 'op_unlink', 'action': 'unlink_nodes', 'edgeId': 'e_002',
                                  'expectedRevision': self.read('model/edges/e_002.json')['revision']})
        deletion = result['transactionId']
        self.copy('model/edges/e_001.json', 'model/edges/e_002.json')
        item = self.records()['model/edges/e_002.json']
        self.assertEqual((item['state'], item['headTransactionId'], item['routes']['discard']['available']),
                         ('edited', deletion, True))
        prepared = prepare_restore(self.project, discards=['model/edges/e_002.json'])
        self.assertEqual(prepared['changeSet']['operations'][0]['replacesTransactionId'], deletion)
        self.apply(prepared)
        self.assert_repaired()
        writes, _ = journal_writes(transaction_index(self.project, fresh=True))
        kind, heads = journal_head(writes['model/edges/e_002.json'])
        self.assertEqual(kind, 'absent')
        self.assertNotEqual(heads[0][0], deletion)

    def test_all_never_discards_and_names_the_command(self):
        self.copy()
        self.write(BASELINE_PATH, {k: v for k, v in self.read(BASELINE_PATH).items() if k != 'title'})
        before = self.snapshot()
        with self.assertRaises(ApplyError) as caught:
            prepare_restore(self.project, all_records=True)
        self.assertEqual(self.snapshot(), before)
        self.assertIn(f"discard it by name (inspan repair --discard '{COPY}' --out repair.prepared.json",
                      plain_names(str(caught.exception)))
        code, _, err = self.run_cli('repair', '--check', '--discard', COPY)
        self.assertEqual(code, 2)
        self.assertIn('--discard', err)

    def test_an_erased_node_copy_is_refused(self):
        result, info = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:gone',
                                     'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'gone',
                                              'content': {'description': 'gone'}}})
        node_id = info['temporaryIds']['tmp:gone']
        node = self.read(f'model/nodes/{node_id}.json')
        self.apply(prepare_erasure(self.project, node_id))
        self.write('model/nodes/one copy.json', node)
        self.write('model/nodes/two copy.json', node)
        item = self.records()['model/nodes/one copy.json']
        self.assertEqual(item['routes']['discard'], {'available': False, 'reason': 'the Node was permanently erased'})
        self.expect('INVALID_INPUT', prepare_restore, self.project, discards=['model/nodes/one copy.json'])


class PrintedPathTests(DiscardCase):
    """A printed repair command names <app>/design/ so it runs from where it is printed (validate.printed_design_path),
    and its file is named after the record's key, so the refusal hint, --check and the next repair agree."""

    def in_folder(self, folder):
        before = os.getcwd()
        os.chdir(folder)
        self.addCleanup(os.chdir, before)

    def cli_here(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def discard_line(self):
        code, out, err = self.cli_here('repair', '--check')
        self.assertEqual(code, 1, err)
        [record] = [r for r in json.loads(out)['records'] if r['path'] == COPY]
        [line] = [c for c in record['commands'] if '--discard' in c]
        return line

    def refused_hint(self):
        with self.assertRaises(RepairTargetError) as caught:
            prepare_restore(self.project, [COPY])
        return next(t['reason'] for t in caught.exception.targets if t['path'] == COPY)

    def test_a_printed_discard_runs_from_a_subfolder_and_the_next_one_gets_a_new_name(self):
        app = self.project.parent
        self.copy()
        sub = app / 'src'
        sub.mkdir()
        self.in_folder(sub)
        line = self.discard_line()
        out = shlex.split(line)[-1]
        self.assertEqual(Path(out).parent, Path('../design'), line)
        self.assertRegex(Path(out).name, r'^repair-[0-9a-f]{12}\.prepared\.json$', line)
        self.assertIn(f'discard it by name ({line};', self.refused_hint())  # the same name as --check
        self.assertFalse((app / 'design').exists())
        code, _, err = self.cli_here(*shlex.split(line)[1:])  # as printed, from the subfolder
        self.assertEqual(code, 0, err)
        prepared = app / 'design' / Path(out).name
        self.assertTrue(prepared.is_file())
        self.apply(decode_json(prepared.read_bytes()))
        self.assert_repaired()
        self.copy()  # the same copy again: the discard left a journaled write, so the next file is another one
        again = self.discard_line()
        self.assertNotEqual(shlex.split(again)[-1], out)
        self.assertIn(f'discard it by name ({again};', self.refused_hint())
        code, _, err = self.cli_here(*shlex.split(again)[1:])
        self.assertEqual(code, 0, err)

    def test_outside_the_app_the_printed_file_is_absolute(self):
        self.copy()
        outside = tempfile.TemporaryDirectory(prefix='inspan-elsewhere-')
        self.addCleanup(outside.cleanup)
        self.in_folder(outside.name)
        code, out, err = self.cli_here('--project', str(self.project), 'repair', '--check')
        self.assertEqual(code, 1, err)
        [line] = [c for r in json.loads(out)['records'] for c in r['commands'] if '--discard' in c]
        printed = Path(shlex.split(line)[-1])
        self.assertEqual(printed.parent, self.project.parent.resolve() / 'design')


class ProposalTests(DiscardCase):
    def test_a_discard_and_a_rewrite_share_one_proposal(self):
        self.copy()
        baseline = self.read(BASELINE_PATH)
        self.write(BASELINE_PATH, {k: v for k, v in baseline.items() if k != 'title'})
        raw = (self.project / COPY).read_bytes()
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                    'status': 'ready', 'summary': 'Repair', 'questions': [], 'operations': [
                        {'opId': 'op_fix_001', 'action': 'replace_node', 'reason': 'r', 'basis': 'user_explicit',
                         'path': BASELINE_PATH, 'baseFileHash': byte_hash((self.project / BASELINE_PATH).read_bytes()),
                         'node': {k: baseline[k] for k in ('layer', 'type', 'title', 'content')}},
                        {'opId': 'op_fix_002', 'action': 'discard_node', 'reason': 'r', 'basis': 'user_explicit',
                         'path': COPY, 'baseFileHash': byte_hash(raw)}]}
        self.assertEqual(check_proposal(proposal, self.project)['errors'], [])
        change, info = compile_proposal(proposal, self.project)
        self.assertEqual(change['schemaVersion'], '0.0.1')
        self.assertEqual([(op['source'], op['path']) for op in change['operations']],
                         [('proposal', BASELINE_PATH), ('discard', COPY)])
        self.assertEqual([r['opId'] for r in info['repairs']], ['op_fix_001', 'op_fix_002'])
        self.apply(prepare_apply(self.project, change))
        self.assert_repaired()
        self.assertEqual(self.read(BASELINE_PATH)['title'], baseline['title'])
        # Applied: the same Proposal is now stale.
        stale = dict(proposal, proposalId='prop_' + uuid.uuid4().hex)
        self.assertTrue(check_proposal(stale, self.project)['errors'])

    def test_the_draft_names_the_discard_and_compiles(self):
        self.copy(title='Copied and edited')
        code, out, err = self.run_cli('repair', '--draft-out', self.project.parent / 'repair.proposal.json',
                                      '--discard', COPY)
        self.assertEqual(code, 0, err)
        proposal = decode_json((self.project.parent / 'repair.proposal.json').read_bytes())
        self.assertEqual(proposal['schemaVersion'], '0.0.1')
        [op] = proposal['operations']
        self.assertEqual((op['action'], op['path'], op['basis']), ('discard_node', COPY, 'user_explicit'))
        [question] = proposal['questions']
        self.assertFalse(question['blocking'])
        self.assertIn('/title', question['text'])
        report = json.loads(out)
        self.assertEqual(report['targets'][0]['keptPaths'], [DOM_PATH])
        change, _ = compile_proposal(proposal, self.project)
        self.apply(prepare_apply(self.project, change))
        self.assert_repaired()

    def test_discard_rules_in_a_proposal(self):
        self.copy()
        discard = {'opId': 'op_fix_001', 'action': 'discard_node', 'reason': 'r', 'basis': 'user_explicit',
                   'path': COPY, 'baseFileHash': byte_hash((self.project / COPY).read_bytes())}
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                    'status': 'ready', 'summary': 'Repair', 'questions': [], 'operations': [discard]}
        cases = {
            "'0.0.1' was expected": dict(proposal, schemaVersion='0.9.0'),
            'only one replace_*, discard_*, restore_journal_* or rekey_node per file is supported':
                dict(proposal, operations=[discard, dict(discard, opId='op_fix_002')]),
            'changed since the Proposal was written': dict(proposal, operations=[dict(discard, baseFileHash='0' * 64)]),
            'cannot be discarded: not broken': dict(proposal, operations=[dict(
                discard, path=DOM_PATH, baseFileHash=byte_hash((self.project / DOM_PATH).read_bytes()))]),
        }
        for text, case in cases.items():
            with self.subTest(text=text):
                errors = check_proposal(case, self.project)['errors']
                self.assertTrue(any(text in error for error in errors), errors)
                with self.assertRaises(CompileError):
                    compile_proposal(case, self.project)


class JournalTests(DiscardCase):
    def test_an_interrupted_discard_brings_the_copy_back(self):
        self.copy()
        raw = (self.project / COPY).read_bytes()
        prepared = prepare_restore(self.project, discards=[COPY])
        write = engine.write_file

        def crash(*args):
            write(*args)
            raise SimulatedCrash()
        with patch.object(engine, 'write_file', crash), self.assertRaises(SimulatedCrash):
            apply_changeset(self.project, prepared, self.approval(prepared))
        self.assertFalse((self.project / COPY).exists())
        [transaction_id] = pending_transactions(self.project)
        self.assertEqual(recover_transaction(self.project, transaction_id)['status'], 'rolled_back')
        self.assertEqual((self.project / COPY).read_bytes(), raw)

    def test_a_later_update_of_the_kept_record_still_rolls_back(self):
        self.copy()
        self.apply(prepare_restore(self.project, discards=[COPY]))
        node = self.read(DOM_PATH)
        later, _ = self.propose({'opId': 'op_retitle', 'action': 'update_node', 'nodeId': DOM,
                                 'expectedRevision': node['revision'],
                                 'changes': [{'op': 'replace', 'path': '/title', 'value': 'Later'}]})
        self.apply(prepare_rollback(self.project, later['changeSetId'], 'undo'))
        self.assertEqual(self.read(DOM_PATH)['title'], node['title'])

    def test_erasing_the_node_blanks_its_discarded_copy(self):
        result, info = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:gone',
                                     'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'gone',
                                              'content': {'description': 'gone'}}})
        node_id = info['temporaryIds']['tmp:gone']
        self.copy(f'model/nodes/{node_id}.json', 'model/nodes/gone copy.json')
        packed = base64.b64encode((self.project / 'model/nodes/gone copy.json').read_bytes())
        discard = self.apply(prepare_restore(self.project, discards=['model/nodes/gone copy.json']))
        path = self.project / f'transactions/{discard["transactionId"]}/manifest.json'
        self.assertIn(packed, path.read_bytes())
        self.apply(prepare_erasure(self.project, node_id))
        manifest = load_manifest(self.project, discard['transactionId'])
        item = next(i for i in manifest['files'] if i['path'] == 'model/nodes/gone copy.json')
        self.assertEqual(item['erased'], {'entity': 'node', 'targetId': 'gone copy', 'nodeId': node_id})
        self.assertNotIn('repairs', manifest['request'])
        self.assertNotIn(packed, path.read_bytes())  # the copy's bytes are gone with the Node
        HistoryQuery(self.project).verify()
        self.assert_repaired()

    def test_erasing_another_node_keeps_a_discarded_copy(self):
        self.copy()
        discard = self.apply(prepare_restore(self.project, discards=[COPY]))
        before = (self.project / f'transactions/{discard["transactionId"]}/manifest.json').read_bytes()
        result, info = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:gone',
                                     'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'gone',
                                              'content': {'description': 'gone'}}})
        self.apply(prepare_erasure(self.project, info['temporaryIds']['tmp:gone']))
        self.assertEqual((self.project / f'transactions/{discard["transactionId"]}/manifest.json').read_bytes(), before)

    def test_erasing_a_node_whose_file_name_a_discarded_copy_reused(self):
        # The discard's targetId (file stem) equals the erased Node's id, but the copy held n_dom_002.
        result, info = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:gone',
                                     'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'gone',
                                              'content': {'description': 'gone'}}})
        node_id = info['temporaryIds']['tmp:gone']
        path = f'model/nodes/{node_id}.json'
        self.apply(prepare_node_deletion(self.project, node_id))
        self.copy(DOM_PATH, path)
        raw = (self.project / path).read_bytes()
        discard = self.apply(prepare_restore(self.project, discards=[path]))
        self.apply(prepare_erasure(self.project, node_id))
        manifest = load_manifest(self.project, discard['transactionId'])
        item = next(i for i in manifest['files'] if i['path'] == path)
        self.assertNotIn('erased', item)
        self.assertEqual(unpack(item['before']), raw)  # n_dom_002's copy is not the erased Node's bytes
        [summary] = manifest['request']['repairs']
        self.assertEqual((summary['source'], summary['recordId']), ('discard', DOM))
        history = HistoryQuery(self.project)
        history.verify()
        [entry] = history.diff(discard['changeSetId'], entity='node', target_id=DOM)['files']
        self.assertEqual((entry['targetId'], entry['recordId']), (node_id, DOM))
        self.assert_repaired()

    def test_diff_by_the_id_the_discarded_copy_held(self):
        self.copy()
        result = self.apply(prepare_restore(self.project, discards=[COPY]))
        history = HistoryQuery(self.project)
        [entry] = history.diff(result['changeSetId'], entity='node', target_id=DOM)['files']
        self.assertEqual((entry['targetId'], entry['recordId'], entry['changes'][0]['kind']),
                         ('copy of n_dom_002', DOM, 'removed'))
        self.assertEqual(len(history.diff(result['changeSetId'], entity='node',
                                          target_id='copy of n_dom_002')['files']), 1)
        self.assertEqual(history.diff(result['changeSetId'], entity='node', target_id='n_prd_003')['files'], [])


if __name__ == '__main__':
    unittest.main()
