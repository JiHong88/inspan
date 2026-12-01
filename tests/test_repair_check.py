"""Repair detection: the journal index and `inspan repair --check`.

Each case copies tests/fixtures/minimal, journals real writes through compile -> prepare -> apply, then
breaks files outside Core. The check reads the derived index and current bytes only; it never
writes model data and never decodes a manifest.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import hashlib
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import shlex
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

from project_support import BREAKS, MINIMAL, MINIMAL_PROPOSALS
from inspan.cli import main as cli
from inspan.core import history
from inspan.core.apply_engine import apply_changeset, load_manifest, prepare_apply
from inspan.core.erasure import prepare_erasure
from inspan.core import model_repair
from inspan.core.model_repair import DUPLICATE_ID, _record, check_repairs, journal_head, journal_writes
from inspan.core.validate import naming_repairs, printed_design_path
from inspan.core.model_store import (INDEX_FORMAT, INDEX_PATH, decode_json, encode_json, manifest_checksum,
                                     project_access, _index_entry)
from inspan.core.node_trash import prepare_node_deletion, prepare_node_restore
from inspan.core.proposal_compiler import compile_proposal

DOM = 'n_dom_002'                 # baseline Node; case-hold-resolved journals an update
DOM_PATH = f'model/nodes/{DOM}.json'
BASELINE = 'model/nodes/n_prd_003.json'  # never journaled
VIEW = 'v_case_overview'


def run(store, *args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(['--project', str(store), *map(str, args)])
    return code, out.getvalue(), err.getvalue()


class RepairCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-repair-')
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / '.inspan'
        shutil.copytree(MINIMAL, self.project)
        (self.project / 'cache').mkdir()  # `inspan init` creates it; the index is only kept there
        proposal = decode_json((MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json').read_bytes())
        change, info = compile_proposal(proposal, self.project)
        self.first_tx = self.apply(change)
        self.created = info['temporaryIds']['tmp:notify_requirement']
        self.edge = next(op['targetId'] for op in change['operations'] if op['entity'] == 'edge')

    def apply(self, change):
        prepared = change if change.get('kind') in ('prepared_apply', 'prepared_erasure') else prepare_apply(self.project, change)
        approval = {'status': 'approved', 'requestHash': prepared['requestHash'],
                    'approvedBy': 'test-human', 'approvedAt': '2026-11-03T00:00:00Z',
                    'approvedVia': 'interactive_tty'}
        result = apply_changeset(self.project, prepared, approval)
        self.assertEqual(result['status'], 'applied', result)
        return result.get('transactionId')

    def propose(self, *operations):
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                    'status': 'ready', 'summary': 'Repair check fixture', 'questions': [],
                    'operations': [dict(op, basis='user_explicit', reason='Repair check fixture') for op in operations]}
        change, info = compile_proposal(proposal, self.project)
        return self.apply(change), info

    def standalone_node(self, name):
        _, info = self.propose({'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:' + name,
                                'node': {'layer': 'L6', 'type': 'feature_specification', 'title': name,
                                         'content': {'description': name}}})
        return info['temporaryIds']['tmp:' + name]

    def rewrite(self, path, change):
        document = decode_json((self.project / path).read_bytes())
        change(document)
        (self.project / path).write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')

    def truncate(self, path):
        file = self.project / path
        file.write_bytes(file.read_bytes().rstrip()[:-1])

    def records(self):
        return {item['path']: item for item in check_repairs(self.project)['records']}


class IndexFormatTests(RepairCase):
    def index_doc(self):
        return decode_json((self.project / INDEX_PATH).read_bytes())

    def test_index_lists_each_journal_path_with_its_before_and_after_hash(self):
        doc = self.index_doc()
        self.assertEqual(doc['format'], INDEX_FORMAT)
        manifest = load_manifest(self.project, self.first_tx)
        self.assertEqual(doc['transactions'][self.first_tx]['files'],
                         {item['path']: [item['beforeHash'], item['afterHash']] for item in manifest['files']})
        self.assertEqual(doc['transactions'][self.first_tx]['createdAt'], manifest['createdAt'])
        self.assertRegex(manifest['createdAt'], r'\.\d{6}Z$')  # microsecond-precise: the journal order
        self.assertIsNone(doc['transactions'][self.first_tx]['files'][f'model/nodes/{self.created}.json'][0])

    def test_other_format_or_damaged_files_are_rebuilt_at_the_gate(self):
        expected = self.index_doc()
        other = json.loads(json.dumps(expected))
        other['format'] = INDEX_FORMAT + 1
        unformatted = json.loads(json.dumps(expected))
        del unformatted['format']
        damaged = json.loads(json.dumps(expected))  # an entry is checked for its keys, size and mtime only
        del damaged['transactions'][self.first_tx]['files']
        for number, stale in enumerate((other, unformatted, damaged)):
            with self.subTest(case=number):
                (self.project / INDEX_PATH).write_bytes(encode_json(stale))
                with project_access(self.project, mode='read'):
                    pass
                self.assertEqual(self.index_doc(), expected)

    def test_erased_items_carry_no_hashes_and_are_left_out(self):
        path = self.project / f'transactions/{self.first_tx}/manifest.json'
        doc = load_manifest(self.project, self.first_tx)
        item = next(i for i in doc['files'] if i['path'] == DOM_PATH)
        item.update(before=None, after=None, beforeHash=None, afterHash=None,
                    erased={'entity': 'node', 'targetId': DOM, 'nodeId': DOM})
        entry = _index_entry(doc, path.stat())
        self.assertNotIn(DOM_PATH, entry['files'])
        self.assertIn('changes/', ' '.join(entry['files']))
        self.assertNotIn('partial', entry)


class JournalHeadTests(unittest.TestCase):
    def test_the_last_write_in_journal_order_is_the_head(self):
        cases = {
            'create, update': ([('tx_a', None, 'a'), ('tx_b', 'a', 'b')], ('head', ['tx_b'])),
            'baseline, update': ([('tx_a', 'base', 'a')], ('head', ['tx_a'])),
            'create, delete': ([('tx_a', None, 'a'), ('tx_d', 'a', None)], ('absent', ['tx_d'])),
            'trash, restore': ([('tx_a', None, 'a'), ('tx_d', 'a', None), ('tx_r', None, 'r')], ('head', ['tx_r'])),
            'trash twice': ([('tx_a', None, 'a'), ('tx_d', 'a', None), ('tx_r', None, 'r'), ('tx_e', 'r', None)],
                            ('absent', ['tx_e'])),
            'create, outside edit, update': ([('tx_a', None, 'a'), ('tx_b', 'edited', 'b')], ('head', ['tx_b'])),
            'baseline, outside edit, update': ([('tx_a', 'base', 'a'), ('tx_b', 'edited', 'b')], ('head', ['tx_b'])),
            'repair after an update': ([('tx_a', None, 'a'), ('tx_r', 'broken', 'r')], ('head', ['tx_r'])),
            'fork': ([('tx_a', None, 'a'), ('tx_c', 'a', 'c'), ('tx_b', 'a', 'b')], ('ambiguous', ['tx_b', 'tx_c'])),
            'fork, then a write': ([('tx_a', None, 'a'), ('tx_b', 'a', 'b'), ('tx_c', 'a', 'c'), ('tx_d', 'c', 'd')],
                                   ('head', ['tx_d'])),
            'fork, one side writes twice': ([('tx_a', None, 'a'), ('tx_b', 'a', 'b'), ('tx_c', 'a', 'c'),
                                             ('tx_e', 'b', 'e')], ('ambiguous', ['tx_c', 'tx_e'])),
            'fork from a baseline': ([('tx_b', 'base', 'b'), ('tx_c', 'base', 'c')], ('ambiguous', ['tx_b', 'tx_c'])),
            'earlier bytes written back, then a write': ([('tx_a', None, 'a'), ('tx_b', 'a', 'b'), ('tx_r', 'b', 'a'),
                                                          ('tx_c', 'a', 'c')], ('head', ['tx_c'])),
            'fork of two deletions': ([('tx_a', None, 'a'), ('tx_b', 'a', None), ('tx_c', 'a', None)],
                                      ('absent', ['tx_b', 'tx_c'])),
            'none': ([], (None, [])),
        }
        for name, (writes, (kind, ids)) in cases.items():
            with self.subTest(name):
                found, heads = journal_head(writes)
                self.assertEqual((found, [w[0] for w in heads]), (kind, ids))

    def heads(self, files_by_tx, **statuses):
        index = {tx: {'status': statuses.get(tx, 'committed'), 'files': {'p': hashes}}
                 for tx, hashes in files_by_tx.items()}
        writes, unindexed = journal_writes(index)
        found, heads = journal_head(writes.get('p', []))
        return found, [w[0] for w in heads], unindexed

    def test_journal_order_is_created_at_then_transaction_id(self):
        # createdAt of any precision reads as a time; one that does not parse comes first.
        created = {'tx_a': '2026-11-01T00:00:01Z', 'tx_b': '2026-11-01T00:00:00.500000Z',
                   'tx_c': '2026-11-01T00:00:01Z', 'tx_d': 'not a time'}
        index = {tx: {'status': 'committed', 'createdAt': at, 'files': {'p': [None, tx]}} for tx, at in created.items()}
        writes, _ = journal_writes(index)
        self.assertEqual([w[0] for w in writes['p']], ['tx_d', 'tx_b', 'tx_a', 'tx_c'])
        self.assertEqual(journal_head(writes['p']), ('head', [('tx_c', None, 'tx_c')]))

    def test_only_committed_summarized_journals_count(self):
        found, ids, unindexed = self.heads({'tx_a': [None, 'a'], 'tx_b': ['a', 'b'], 'tx_c': ['b', 'c']},
                                           tx_b='committed', tx_c='rolled_back')
        self.assertEqual((found, ids, unindexed), ('head', ['tx_b'], []))
        writes, unindexed = journal_writes({'tx_a': {'status': 'committed', 'files': {'p': [None, 'a']}},
                                            'tx_p': {'status': 'committed', 'partial': True},
                                            'tx_f': {'status': 'failed', 'partial': True}})
        self.assertEqual((writes, unindexed), ({'p': [('tx_a', None, 'a')]}, ['tx_p']))


class CheckTests(RepairCase):
    def test_healthy_store_prints_an_empty_list_and_exits_0(self):
        code, out, err = run(self.project, 'repair', '--check')
        self.assertEqual((code, err), (0, ''))
        result = json.loads(out)
        self.assertEqual((result['kind'], result['status'], result['records'], result['outOfScope']),
                         ('repair_check', 'ok', [], []))
        self.assertEqual(result['journal'], {'source': 'transaction_index', 'unindexedTransactionIds': []})
        self.assertEqual(result['commands'], [])

    def test_check_or_all_cannot_be_combined_with_targets_and_one_is_required(self):
        for args, text in ((('repair',), 'name the records to restore'),
                           (('repair', '--check', DOM_PATH), '--check only reports'),
                           (('repair', '--check', '--all'), '--check only reports'),
                           (('repair', '--check', '--reason', 'x'), '--check only reports'),
                           (('repair', '--all', DOM_PATH), 'do not name targets as well')):
            with self.subTest(args=args):
                code, out, err = run(self.project, *args)
                self.assertEqual((code, out), (2, ''))
                error = json.loads(err)['error']
                self.assertEqual(error['code'], 'INVALID_INPUT')
                self.assertIn(text, error['message'])

    def test_edited_node_names_its_head_and_both_routes(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        code, out, _ = run(self.project, 'repair', '--check')
        self.assertEqual(code, 1)
        [item] = json.loads(out)['records']
        self.assertEqual((item['entity'], item['id'], item['idSource'], item['cause'], item['state']),
                         ('node', DOM, 'document', 'schema', 'edited'))
        self.assertEqual(item['headTransactionId'], self.first_tx)
        self.assertEqual(item['routes'], {'journal': {'available': True, 'transactionId': self.first_tx},
                                          'proposal': {'available': True}})
        self.assertEqual(item['errors'], [{'pointer': '/', 'message': "'title' is a required property"}])
        draft = f'inspan repair --draft-out repair.proposal.json {DOM_PATH}'
        # The suggested --out lies in design/, named after the record's path, state and last journaled write.
        name = 'repair-' + hashlib.sha256(f'{DOM_PATH} edited {self.first_tx}'.encode()).hexdigest()[:12] + '.prepared.json'
        self.assertEqual(model_repair.prepared_file([model_repair.record_key(item)]), 'design/' + name)
        # Printed under this app's design/, from the working directory (validate.printed_design_path).
        out_file = printed_design_path(self.project, name)
        self.assertIn(f'restore the journaled version with inspan repair {DOM_PATH} --out {shlex.quote(out_file)} or rewrite '
                      f'it with a Proposal ({draft})', item['hint'])
        self.assertEqual(item['commands'], [f'inspan log --entity node --target {DOM}',
                                            f'inspan repair {DOM_PATH} --out {shlex.quote(out_file)}', draft])
        self.assertEqual(json.loads(out)['commands'],
                         [f'inspan repair --all --out {shlex.quote(out_file)}', 'inspan repair --draft-out repair.proposal.json --all'])

    def test_commands_use_the_file_stem_and_are_shell_quoted(self):
        # The id comes from the broken file, so an outside edit can put shell syntax in it. The
        # journal knows the record by its file, which Core always names after the id it wrote.
        self.rewrite(DOM_PATH, lambda d: d.update(id='n_x; touch pwned #', title=None))
        item = self.records()[DOM_PATH]
        self.assertEqual(item['id'], 'n_x; touch pwned #')
        draft = f'inspan repair --draft-out repair.proposal.json {DOM_PATH}'
        with naming_repairs(self.project):
            out_file = model_repair.prepared_file([model_repair.record_key(item)])
        self.assertEqual(item['commands'], [f'inspan log --entity node --target {DOM}',
                                            f'inspan repair {DOM_PATH} --out {shlex.quote(out_file)}', draft])
        self.assertIn(f'inspan repair {DOM_PATH} --out {shlex.quote(out_file)} or rewrite it with a Proposal ({draft})', item['hint'])
        entry = {'id': 'n_x', 'idSource': 'document', 'cause': 'schema', 'errors': []}
        item = _record('node', "model/nodes/n_y $(touch pwned).json", entry, 'edited', 'head', [('tx_a', None, 'a')])
        out_file = model_repair.prepared_file(["model/nodes/n_y $(touch pwned).json edited tx_a"])
        # A file name that is no valid id cannot be rewritten (a rewrite writes the id its name gives).
        self.assertEqual(item['commands'], ["inspan log --entity node --target 'n_y $(touch pwned)'",
                                            f"inspan repair 'model/nodes/n_y $(touch pwned).json' --out {shlex.quote(out_file)}"])
        self.assertEqual(item['routes']['proposal'], {'available': False, 'reason': 'the file name is not a valid id'})
        self.assertIn(f"inspan repair 'model/nodes/n_y $(touch pwned).json' --out {shlex.quote(out_file)} (the file name",
                      item['hint'])

    def test_only_the_first_errors_are_listed_with_the_full_count(self):
        self.rewrite(DOM_PATH, lambda d: d.update(title=1, layer=7, revision='x', lifecycle='gone'))
        item = self.records()[DOM_PATH]
        self.assertEqual(len(item['errors']), 3)  # FIRST_ERRORS
        self.assertGreaterEqual(item['errorCount'], 4)

    def test_truncated_edge_is_edited_and_named_by_its_file(self):
        path = f'model/edges/{self.edge}.json'
        self.truncate(path)
        item = self.records()[path]
        self.assertEqual((item['entity'], item['id'], item['idSource'], item['cause'], item['state']),
                         ('edge', self.edge, 'filename', 'invalid_json', 'edited'))
        self.assertTrue(item['routes']['journal']['available'])

    def test_edited_view(self):
        tx, _ = self.propose({'opId': 'op_view', 'action': 'update_view', 'viewId': VIEW, 'expectedRevision': 1,
                              'changes': [{'op': 'replace', 'path': '/title', 'value': 'Renamed'}]})
        path = f'model/views/{VIEW}.json'
        self.rewrite(path, lambda d: d.pop('sections'))
        item = self.records()[path]
        self.assertEqual((item['entity'], item['state'], item['headTransactionId']), ('view', 'edited', tx))

    def test_duplicate_id_keeps_the_journaled_file_and_offers_to_discard_the_unrecorded_copy(self):
        source = self.project / DOM_PATH
        copy = 'model/nodes/n_dom_002_copy.json'
        (self.project / copy).write_bytes(source.read_bytes())
        records = self.records()
        self.assertEqual({p: (r['cause'], r['state']) for p, r in records.items()},
                         {DOM_PATH: ('duplicate_id', 'journaled'), copy: ('duplicate_id', 'unrecorded')})
        # The file at its own path stays; the copy no journaled write left can be discarded.
        kept = {'available': False, 'reason': f'not broken: the duplicate id comes from {copy}; discard or repair that'}
        self.assertEqual(records[DOM_PATH]['routes'], {'journal': kept, 'proposal': kept, 'discard': kept})
        self.assertIn(DUPLICATE_ID, records[DOM_PATH]['hint'])
        item = records[copy]
        self.assertEqual(item['routes']['discard'], {'available': True, 'keptPaths': [DOM_PATH]})
        self.assertEqual(item['routes']['journal'], {'available': False, 'reason': 'no journaled write'})
        self.assertTrue(item['routes']['proposal']['available'])  # n_dom_002_copy is a valid Node id
        with naming_repairs(self.project):
            out_file = model_repair.prepared_file([model_repair.record_key(item)])
        self.assertIn(f'inspan repair --discard {copy} --out {shlex.quote(out_file)}', item['commands'])
        self.assertIn('discard this copy with', item['hint'])
        result = check_repairs(self.project)
        self.assertEqual(result['commands'], [f'inspan repair --discard {copy} --out {shlex.quote(out_file)}'])

    def test_a_file_equal_to_its_journal_is_explained_by_its_cause(self):
        # A newer schema can reject a file Core wrote: the record itself is the cause, not a duplicate.
        entry = {'id': DOM, 'idSource': 'document', 'cause': 'schema', 'errors': [{'pointer': '/', 'message': 'x'}]}
        head = [('tx_a', None, 'a')]
        item = _record('node', DOM_PATH, entry, 'journaled', 'head', head)
        self.assertEqual(item['hint'], 'the file equals its last journaled write; the journaled version itself fails '
                                       f'the current schema; rewrite it with a Proposal (inspan repair --draft-out '
                                       f'repair.proposal.json {DOM_PATH})')
        self.assertEqual(item['routes']['proposal'], {'available': True})
        item = _record('node', DOM_PATH, dict(entry, cause='duplicate_key'), 'journaled', 'head', head)
        self.assertIn('another Node has the same key; rewrite it with a Proposal', item['hint'])

    def test_reformatted_valid_file_is_not_reported(self):
        source = self.project / DOM_PATH
        source.write_text(json.dumps(decode_json(source.read_bytes())), encoding='utf-8')
        self.assertEqual(check_repairs(self.project)['records'], [])

    def test_unrecorded_baseline_offers_only_a_proposal(self):
        self.rewrite(BASELINE, lambda d: d.update(revision='x'))
        item = self.records()[BASELINE]
        draft = f'inspan repair --draft-out repair.proposal.json {BASELINE}'
        self.assertEqual((item['state'], item['headTransactionId'], item['commands']), ('unrecorded', None, [draft]))
        # --all cannot restore it; one Proposal can rewrite it
        self.assertEqual(check_repairs(self.project)['commands'], ['inspan repair --draft-out repair.proposal.json --all'])
        self.assertEqual(item['routes'], {'journal': {'available': False, 'reason': 'no journaled write'},
                                          'proposal': {'available': True}})

    def test_a_deleted_node_is_no_record_and_its_edge_is_detached(self):
        (self.project / f'model/nodes/{self.created}.json').unlink()
        result = check_repairs(self.project)
        self.assertEqual(result['records'], [])
        self.assertEqual([d['id'] for d in result['detachedEdges']], [self.edge])

    def test_a_moved_readable_file_is_not_broken(self):
        # validate passes for a record under another file name, so the check does too.
        (self.project / DOM_PATH).rename(self.project / 'model/nodes/renamed.json')
        result = check_repairs(self.project)
        self.assertEqual((result['status'], result['records']), ('ok', []))

    def test_a_moved_broken_file_is_its_own_record(self):
        (self.project / DOM_PATH).rename(self.project / 'model/nodes/other.json')
        self.rewrite('model/nodes/other.json', lambda d: d.pop('title'))
        records = self.records()
        self.assertEqual(list(records), ['model/nodes/other.json'])
        self.assertEqual(records['model/nodes/other.json']['state'], 'unrecorded')

    def test_file_written_again_after_core_deleted_it(self):
        path = f'model/edges/{self.edge}.json'
        unlink, _ = self.propose({'opId': 'op_unlink', 'action': 'unlink_nodes', 'edgeId': self.edge,
                                  'expectedRevision': 1})
        (self.project / path).write_text('{', encoding='utf-8')
        item = self.records()[path]
        self.assertEqual((item['cause'], item['state'], item['headTransactionId']), ('invalid_json', 'edited', unlink))
        self.assertEqual(item['routes']['journal'],
                         {'available': False, 'reason': 'the last journaled write deleted this file'})
        self.assertEqual(item['hint'], 'the last journaled write deleted this file; it was written again outside Core; '
                                       f'rewrite it with a Proposal (inspan repair --draft-out repair.proposal.json {path})')

    def test_unsummarized_committed_journal_is_named(self):
        file = self.project / f'transactions/{self.first_tx}/manifest.json'
        doc = decode_json(file.read_bytes())
        del doc['request']['changeSet']['operations'][0]['targetId']  # header stays valid, body cannot be indexed
        doc['manifestHash'] = manifest_checksum(doc)
        file.write_bytes(encode_json(doc))
        journal = check_repairs(self.project)['journal']
        self.assertEqual(journal['unindexedTransactionIds'], [self.first_tx])
        self.assertIn('inspan log', journal['warning'])

    def test_core_deletes_are_not_missing(self):
        self.propose({'opId': 'op_unlink', 'action': 'unlink_nodes', 'edgeId': self.edge, 'expectedRevision': 1})
        node = self.standalone_node('trashed')
        self.apply(prepare_node_deletion(self.project, node))
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        trash_id = next(p.stem for p in (self.project / 'trash/nodes').glob('*.json'))
        restore_tx = self.apply(prepare_node_restore(self.project, trash_id))
        self.truncate(f'model/nodes/{node}.json')
        item = self.records()[f'model/nodes/{node}.json']
        self.assertEqual((item['state'], item['headTransactionId']), ('edited', restore_tx))

    def test_erased_node_is_not_missing_and_cannot_be_repaired(self):
        node = self.standalone_node('erased')
        self.apply(prepare_erasure(self.project, node))
        path = f'model/nodes/{node}.json'
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        index = decode_json((self.project / INDEX_PATH).read_bytes())['transactions']
        self.assertFalse([tx for tx, entry in index.items() if path in entry['files']])
        (self.project / path).write_text('{', encoding='utf-8')
        item = self.records()[path]
        self.assertEqual(item['state'], 'unrecorded')
        self.assertEqual(item['routes'], {'journal': {'available': False, 'reason': 'the Node was permanently erased'},
                                          'proposal': {'available': False, 'reason': 'the Node was permanently erased'}})

    def update_dom(self, title):
        node = decode_json((self.project / DOM_PATH).read_bytes())
        return self.propose({'opId': 'op_update', 'action': 'update_node', 'nodeId': DOM,
                             'expectedRevision': node['revision'],
                             'changes': [{'op': 'replace', 'path': '/title', 'value': title}]})[0]

    def test_a_write_over_an_outside_edit_is_the_head(self):
        first = decode_json((self.project / DOM_PATH).read_bytes())
        (self.project / DOM_PATH).write_text(json.dumps(dict(first, title='Edited outside Core')), encoding='utf-8')
        second = self.update_dom('Reworded')
        manifest = load_manifest(self.project, second)
        self.assertFalse(any('outside Core' in warning for warning in manifest['request']['warnings']))
        self.truncate(DOM_PATH)
        item = self.records()[DOM_PATH]
        self.assertEqual((item['state'], item['headTransactionId']), ('edited', second))
        self.assertEqual(item['routes']['journal'], {'available': True, 'transactionId': second})

    def test_two_writes_from_the_same_bytes_are_ambiguous_until_a_later_write(self):
        # A fork, as a Git merge of two branches leaves it: neither write saw the other.
        start = (self.project / DOM_PATH).read_bytes()
        branch = self.update_dom('Branch')
        (self.project / DOM_PATH).write_bytes(start)
        other = self.update_dom('Other branch')
        merged = (self.project / DOM_PATH).read_bytes()
        self.truncate(DOM_PATH)
        item = self.records()[DOM_PATH]
        self.assertEqual((item['state'], item['headTransactionId']), ('ambiguous', None))
        self.assertEqual(item['candidateTransactionIds'], sorted([branch, other]))
        self.assertEqual(item['routes']['journal'], {'available': False, 'reason': 'no single journaled write to restore'})
        (self.project / DOM_PATH).write_bytes(merged)
        later = self.update_dom('After the merge')
        self.truncate(DOM_PATH)
        item = self.records()[DOM_PATH]
        self.assertEqual((item['state'], item['headTransactionId']), ('edited', later))

    def test_artifact_trash_and_config_files_are_repair_records(self):
        BREAKS['broken_trash'](self.project)
        (self.project / 'model/artifacts').mkdir(exist_ok=True)
        (self.project / 'model/artifacts/a_bad.json').write_text('{}', encoding='utf-8')
        config = self.project / 'config.json'
        config.write_text(config.read_text(encoding='utf-8').replace('"revision": 1', '"revision": "x"'), encoding='utf-8')
        code, out, _ = run(self.project, 'repair', '--check')
        result = json.loads(out)
        self.assertEqual((code, result['status']), (1, 'broken'))
        # Artifacts and trash entries are records now (route 1 only); never journaled, they have no route.
        # config.json is a record too: never journaled, only a rewrite can fix it.
        self.assertEqual({(i['entity'], i['path'], i['cause'], i['state']) for i in result['records']},
                         {('trash', 'trash/nodes/t_bad.json', 'invalid_json', 'unrecorded'),
                          ('artifact', 'model/artifacts/a_bad.json', 'schema', 'unrecorded'),
                          ('config', 'config.json', 'schema', 'unrecorded')})
        self.assertEqual(result['outOfScope'], [])

    def test_config_implementation_managed_is_held_to_the_config_schema(self):
        managed = {'roots': ['src', 'packages/*/src'], 'lifecycles': ['draft', 'approved']}
        self.rewrite('config.json', lambda d: d.update(implementation={'managed': managed}))
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        self.rewrite('config.json', lambda d: d.update(implementation={'managed': {'roots': ['.']}, 'findings': 'warn'}))
        self.assertEqual(check_repairs(self.project)['status'], 'ok', 'lifecycles is optional')
        for broken in ({}, {'roots': []}, {'lifecycles': ['draft']}, {'roots': ['src'], 'lifecycles': ['deprecated']},
                       {'roots': ['src'], 'lifecycles': []}, {'roots': ['src'], 'since': 'chg_later'}, {'roots': [' ']}):
            with self.subTest(managed=broken):
                self.rewrite('config.json', lambda d: d.update(implementation={'managed': broken}))
                [item] = check_repairs(self.project)['records']
                self.assertEqual((item['entity'], item['path'], item['cause']), ('config', 'config.json', 'schema'))

    def test_a_record_of_another_version_is_named_as_unsupported(self):
        for path in (BASELINE, 'config.json'):
            self.rewrite(path, lambda d: d.update(schemaVersion='0.1.0'))
        expected = "'0.0.1' was expected"
        code, out, _ = run(self.project, 'validate')
        self.assertEqual(code, 1)
        for path in (BASELINE, 'config.json'):
            self.assertIn(f'{path}: schemaVersion: {expected}', out)
        records = self.records()
        for path in (BASELINE, 'config.json'):
            self.assertEqual((records[path]['cause'], records[path]['errors']),
                             ('schema', [{'pointer': '/schemaVersion', 'message': expected}]))

    def test_check_writes_nothing_but_the_derived_index_and_decodes_only_restorable_heads(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        (self.project / f'model/nodes/{self.created}.json').unlink()
        (self.project / INDEX_PATH).unlink()  # the gate may write it again; nothing else may change

        def tree():
            return {p.relative_to(self.project).as_posix(): p.read_bytes()
                    for p in sorted(self.project.rglob('*')) if p.is_file()}
        before = tree()
        reads, decoded = [], []
        original, load = Path.read_bytes, history.load_manifest

        def counting(path):
            if path.name == 'manifest.json':
                reads.append(path.parent.name)
            return original(path)

        def loading(root, transaction_id):
            decoded.append(transaction_id)
            return load(root, transaction_id)
        with patch.object(Path, 'read_bytes', counting), patch.object(history, 'load_manifest', loading), \
                patch('inspan.core.apply_engine.load_manifest', side_effect=AssertionError('manifest decoded')):
            code, _, _ = run(self.project, 'repair', '--check')
        self.assertEqual(code, 1)
        after = tree()
        self.assertEqual({k: v for k, v in after.items() if k != INDEX_PATH}, before)
        self.assertEqual(sorted(set(reads)), sorted(p.name for p in (self.project / 'transactions').iterdir()))
        # Only the readable edited Node's head is decoded, to name the outside edits a restore drops
        # (the missing file has none); a second check reads no other manifest.
        self.assertEqual(decoded, [self.first_tx])
        reads.clear()
        with patch.object(Path, 'read_bytes', counting):
            check_repairs(self.project)
        self.assertEqual(set(reads), {self.first_tx})


if __name__ == '__main__':
    unittest.main()
