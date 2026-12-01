"""Rewriting a record with no single last journaled write.

Each case copies tests/fixtures/minimal and journals real writes; a second write of n_dom_002 starts from the
bytes the first one started from (a fork, as a Git merge of two branches leaves it), so the journal shows two
candidate last writes. A route-2 rewrite keeps the managed fields (key, layer, type, timestamps) of one candidate:
the one the Proposal names (basisTransactionId, `inspan repair --draft-out FILE --from TX PATH`), else the
values every candidate agrees on. The repair is the path's last write, so the record has one journaled head again.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import io
from unittest.mock import patch

from test_repair_proposal import DOM, DOM_PATH, ReplaceCase
from inspan.core import apply_engine as engine
from inspan.cli import main as cli
from inspan.core.apply_engine import (ApplyError, apply_changeset, check_repair_operation, load_manifest, pack,
                                 prepare_apply, unpack)
from inspan.core.model_repair import check_repairs, journal_head, journal_writes
from inspan.core.model_store import (byte_hash, decode_json, encode_json, manifest_checksum, read_snapshot,
                                transaction_index)
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.repair_proposal import draft_repair_proposal
from inspan.core.repair_restore import prepare_restore
from inspan.core.validate import check_snapshot
from inspan.core.validate_proposal import check_proposal


class AmbiguousCase(ReplaceCase):
    def setUp(self):
        super().setUp()
        self.journaled = self.read(DOM_PATH)

    def make_ambiguous(self, key=None):
        """A retitle of DOM from the bytes the first write started from: two candidate last writes (a fork).

        `key` gives the retitle's journaled version another key, as rekeys on two branches can.
        """
        item = next(i for i in load_manifest(self.project, self.first_tx)['files'] if i['path'] == DOM_PATH)
        (self.project / DOM_PATH).write_bytes(unpack(item['before']))
        node = self.read(DOM_PATH)
        second = self.propose({'opId': 'op_retitle', 'action': 'update_node', 'nodeId': DOM,
                               'expectedRevision': node['revision'],
                               'changes': [{'op': 'replace', 'path': '/title', 'value': 'Reworded'}]})
        self.second_tx = second['transactionId']
        self.candidates = sorted([self.first_tx, self.second_tx])
        if key is not None:
            path = self.project / f'transactions/{self.second_tx}/manifest.json'
            manifest = decode_json(path.read_bytes())
            written = next(i for i in manifest['files'] if i['path'] == DOM_PATH)
            after = encode_json(dict(decode_json(unpack(written['after'])), key=key))
            written.update(after=pack(after), afterHash=byte_hash(after))
            manifest['manifestHash'] = manifest_checksum(manifest)
            path.write_bytes(encode_json(manifest))
        return self.read(DOM_PATH)

    def record_of(self, path):
        return next((item for item in check_repairs(self.project)['records'] if item['path'] == path), None)

    def head(self, path):
        return journal_head(journal_writes(transaction_index(self.project))[0][path])

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(['--project', str(self.project), *map(str, args)])
        return code, out.getvalue(), err.getvalue()


class AgreedCandidateTests(AmbiguousCase):
    def test_a_rewrite_keeps_the_agreed_fields_and_has_one_head_again(self):
        reworded = self.make_ambiguous()
        self.truncate(DOM_PATH)
        record = self.record_of(DOM_PATH)
        self.assertEqual((record['state'], record['candidateTransactionIds']), ('ambiguous', self.candidates))
        change, info, prepared = self.repair(self.proposal(self.replace(DOM_PATH, self.record(reworded))))
        data = change['operations'][0]['data']
        self.assertEqual((data['key'], data['layer'], data['type'], data['lifecycle']),
                         (self.journaled['key'], 'L1', 'domain_rule', 'draft'))
        for field in ('createdAt', 'updatedAt'):
            self.assertEqual(data.get(field), reworded.get(field))
        [summary] = prepared['repairs']
        self.assertEqual(summary['basisTransactionId'], self.candidates[0])
        self.assertEqual(info['repairs'][0]['basisTransactionId'], self.candidates[0])
        self.assertIsNotNone(summary['journalChanges'])
        repair_tx = next(tx for tx, entry in transaction_index(self.project).items()
                         if entry['changeSetId'] == change['id'])
        kind, heads = self.head(DOM_PATH)
        self.assertEqual((kind, heads[0][0]), ('head', repair_tx))  # journaled: one head again
        # Route 1 now restores the rewrite.
        rewritten = self.read(DOM_PATH)
        self.truncate(DOM_PATH)
        record = self.record_of(DOM_PATH)
        self.assertEqual((record['state'], record['headTransactionId']), ('edited', repair_tx))
        self.apply(prepare_restore(self.project, [DOM_PATH]))
        self.assertEqual(self.read(DOM_PATH), dict(rewritten, revision=rewritten['revision'] + 1))

    def test_a_hand_built_operation_keeps_one_candidates_managed_fields(self):
        reworded = self.make_ambiguous()
        self.truncate(DOM_PATH)
        snapshot = read_snapshot(self.project)
        partition = check_snapshot(snapshot)
        journal = engine.repair_journal(self.project, write=False)
        base = dict(reworded, revision=reworded['revision'] + 1, lifecycle='draft')
        op = {'id': 'op_fix', 'entity': 'node', 'action': 'repair', 'targetId': DOM, 'path': DOM_PATH,
              'beforeFileHash': self.current_hash(DOM_PATH), 'source': 'proposal', 'replacesTransactionId': None}
        _, _, summary = check_repair_operation(dict(op, data=base), snapshot, partition, journal)
        self.assertEqual(summary['basisTransactionId'], self.candidates[0])
        for field, value in (('key', 'DOM-777'), ('layer', 'L2'), ('type', 'other_rule')):
            with self.subTest(field=field), self.assertRaises(ApplyError) as caught:
                check_repair_operation(dict(op, data=dict(base, **{field: value})), snapshot, partition, journal)
            self.assertEqual(caught.exception.code, 'INVALID_ENTITY')
            self.assertIn(f'a rewrite keeps {field} as one journaled version', str(caught.exception))
        with self.assertRaises(ApplyError) as caught:
            check_repair_operation(dict(op, data=dict(base, lifecycle='approved')), snapshot, partition, journal)
        self.assertIn('repair lifecycle must be draft', str(caught.exception))

    def test_a_different_basis_at_apply_is_a_precondition_conflict(self):
        reworded = self.make_ambiguous()
        self.truncate(DOM_PATH)
        change, _ = self.compile(self.proposal(self.replace(DOM_PATH, self.record(reworded))))
        prepared = prepare_apply(self.project, change)
        real = engine.repair_target

        def reordered(*args):  # the journal Apply reads now yields another first candidate
            record = real(*args)
            return dict(record, candidateTransactionIds=self.candidates[::-1])
        approval = {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-human',
                    'approvedAt': '2026-11-07T00:00:00Z', 'approvedVia': 'interactive_tty'}
        with patch.object(engine, 'repair_target', reordered), self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, prepared, approval)
        self.assertEqual(caught.exception.code, 'PRECONDITION_CONFLICT')
        self.assertIn('/repairs/0/basisTransactionId', str(caught.exception))


class BasisTests(AmbiguousCase):
    def test_disagreeing_candidates_need_a_basis(self):
        self.make_ambiguous(key='DOM-099')
        self.truncate(DOM_PATH)
        record = self.record(self.journaled)
        message = self.refused(self.proposal(self.replace(DOM_PATH, record)), 'disagree on key')
        self.assertIn('basisTransactionId', message)
        self.assertIn('--from TX', message)
        for basis, key in ((self.first_tx, 'DOM-002'), (self.second_tx, 'DOM-099')):
            with self.subTest(basis=basis):
                change, info = self.compile(self.proposal(self.replace(DOM_PATH, record, basisTransactionId=basis)))
                self.assertEqual(change['operations'][0]['data']['key'], key)
                self.assertNotIn('basisTransactionId', change['operations'][0])  # the ChangeSet carries no new field
                self.assertEqual(change['schemaVersion'], '0.0.1')
        self.repair(self.proposal(self.replace(DOM_PATH, record, basisTransactionId=self.first_tx)))
        self.assertEqual(self.read(DOM_PATH)['key'], 'DOM-002')

    def test_a_draft_without_from_lists_one_command_per_candidate(self):
        self.make_ambiguous(key='DOM-099')
        self.truncate(DOM_PATH)
        proposal, _ = draft_repair_proposal(self.project, [DOM_PATH])
        [question] = proposal['questions']
        self.assertEqual((proposal['schemaVersion'], proposal['status'], question['blocking']),
                         ('0.0.1', 'needs_clarification', True))
        self.assertIn('disagree on key', question['text'])
        for tx in self.candidates:
            self.assertIn(f'--from {tx} {DOM_PATH}', question['text'])
        self.assertIn('inspan diff chg_', question['text'])

    def test_basis_rules(self):
        reworded = self.make_ambiguous()
        self.truncate(DOM_PATH)
        record = self.record(reworded)
        self.refused(self.proposal(self.replace(DOM_PATH, record, basisTransactionId='tx_' + 'a' * 32)),
                     'is not a candidate write')
        # A candidate write is a basis any repair Proposal may name.
        self.assertEqual(check_proposal(self.proposal(
            self.replace(DOM_PATH, record, basisTransactionId=self.first_tx)))['errors'], [])

    def test_a_basis_on_a_record_with_one_head_is_refused(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        op = self.replace(DOM_PATH, self.record(self.journaled), basisTransactionId=self.first_tx)
        self.refused(self.proposal(op), 'basisTransactionId is only for a record with no single last journaled write')


class FromDraftTests(AmbiguousCase):
    def test_from_argument_errors(self):
        self.make_ambiguous()
        self.truncate(DOM_PATH)
        draft = self.project.parent / 'draft.json'
        cases = [(('--from', self.first_tx, DOM_PATH), 'a restore takes only a single last journaled write'),
                 (('--check', '--from', self.first_tx), '--from'),
                 (('--draft-out', draft, '--from', self.first_tx, '--all'), 'name exactly one target'),
                 (('--draft-out', draft, '--from', 'tx_' + 'b' * 32, DOM_PATH), 'is not a candidate write'),
                 (('--draft-out', draft, '--from', self.first_tx, self.edge_path), 'the file is valid')]
        for args, text in cases:
            with self.subTest(args=args):
                code, out, err = self.run_cli('repair', *args)
                self.assertEqual(code, 2, out)
                self.assertIn(text, err)
        self.assertFalse(draft.exists())

    def test_from_on_a_valid_model_is_refused(self):
        draft = self.project.parent / 'draft.json'
        code, _, err = self.run_cli('repair', '--draft-out', draft, '--from', self.first_tx, DOM_PATH)
        self.assertEqual(code, 2)
        self.assertIn('is not broken', err)
        self.assertFalse(draft.exists())


if __name__ == '__main__':
    import unittest
    unittest.main()
