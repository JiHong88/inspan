"""Ledger regressions: revert chains, one Proposal per batch, brief states, priority refs, drift IDs and byte-only edits;
old scan fact IDs and reused duplicate file IDs after rebase; a safe source check in status."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
import signal
import tempfile
from pathlib import Path
import re
import sys
import unittest
from unittest import mock


from inspan.intake import ledger_core
from inspan.core.bulk_input import BulkInputError, scan_folder, classify_by_rules, build_index
from inspan.intake.ledger import (ledger_init, make_batch, link_batch, ledger_status, bulk_drift, expected_change_set_id,
                                _change_state)
from inspan.intake.ledger import _source_warnings, citation_targets, rebase_ledger
from inspan.core.project import init_project
from inspan.code.scanner import inventory_index, scan_inventory
from test_cli import TemporaryProject


def change(change_id, status='applied', reverts=None, nodes=()):
    return {'id': change_id, 'status': status, 'reverts': reverts,
            'operations': [{'entity': 'node', 'action': 'create', 'targetId': node} for node in nodes]}


class RevertChainTests(unittest.TestCase):
    def test_rollback_of_a_rollback_makes_the_batch_live_again(self):
        source = expected_change_set_id('prop_chain_test')
        changes = {source: change(source, nodes=['n_a'])}
        self.assertEqual(_change_state(changes, 'prop_chain_test')[4], 'applied')
        changes['chg_r1'] = change('chg_r1', reverts=source)
        self.assertEqual(_change_state(changes, 'prop_chain_test')[4], 'reverted')
        changes['chg_r2'] = change('chg_r2', reverts='chg_r1')
        self.assertEqual(_change_state(changes, 'prop_chain_test')[:1], (True,))
        changes['chg_r3'] = change('chg_r3', reverts='chg_r2')
        self.assertEqual(_change_state(changes, 'prop_chain_test')[4], 'reverted')
        changes['chg_r3']['status'] = 'failed'  # a reverter that never went live does not count
        self.assertEqual(_change_state(changes, 'prop_chain_test')[4], 'applied')


class LedgerFixTests(TemporaryProject):
    def setUp(self):
        super().setUp()
        self.folder = self.directory / 'inputs'
        self.folder.mkdir()
        self.doc = self.folder / 'doc.md'
        self.doc.write_text('# 제목\n\n## 하나\n잎 하나.\n\n## 둘\n잎 둘.\n', encoding='utf-8', newline='')
        self.execute('init')
        self.index = build_index(classify_by_rules(scan_folder(self.folder), ['**=design'], actor='u'))
        self.ids = {tuple(s['headingPath']): s['id'] for s in self.index['sections']}
        self.one, self.two = self.ids[('제목', '하나')], self.ids[('제목', '둘')]
        self.ledger = ledger_init(self.index, self.directory)

    def applied(self, *proposal_ids):
        changes = {}
        for proposal_id in proposal_ids:
            change_id = expected_change_set_id(proposal_id)
            changes[change_id] = change(change_id, nodes=['n_' + proposal_id])
        # project_changes reads through project_records (ChangeSets and the model's Nodes of one snapshot); no Node
        # exists here. Every ledger module reads it through ledger_core, so this one patch reaches them all.
        return mock.patch.object(ledger_core, 'project_records', return_value=(changes, {}))

    def test_one_proposal_cannot_be_linked_to_two_batches(self):
        ledger, _ = make_batch(self.ledger, self.index, section_ids=[self.one], batch_id='b_01')
        ledger, _ = make_batch(ledger, self.index, section_ids=[self.two], batch_id='b_02')
        ledger = link_batch(ledger, 'b_01', 'prop_same')
        ledger = link_batch(ledger, 'b_01', 'prop_same')  # re-linking the same batch is fine
        with self.assertRaises(BulkInputError) as caught:
            link_batch(ledger, 'b_02', 'prop_same')
        self.assertEqual(caught.exception.code, 'PROPOSAL_ALREADY_LINKED')
        edited = json.loads(json.dumps(ledger))
        edited['batches'][1]['proposalId'] = 'prop_same'  # a hand-edited ledger is still reported
        with self.applied('prop_same'):
            status = ledger_status(edited, self.index)
        warning = next(w for w in status['warnings'] if w['code'] == 'proposal_in_several_batches')
        self.assertEqual(warning['batchIds'], ['b_01', 'b_02'])

    def test_brief_shows_reflected_for_a_rebatched_or_priority_section(self):
        ledger, _ = make_batch(self.ledger, self.index, section_ids=[self.one, self.two], batch_id='b_01')
        ledger = link_batch(ledger, 'b_01', 'prop_first_batch')
        with self.applied('prop_first_batch'):
            _, brief = make_batch(ledger, self.index, section_ids=[self.one], priority_refs=[self.two],
                                  batch_id='b_02', allow_rebatch=True)
        self.assertEqual([s['state'] for s in brief['sections']], ['reflected'])
        self.assertEqual([s['state'] for s in brief['priorityRefs']], ['reflected'])
        _, brief = make_batch(ledger, self.index, section_ids=[self.one], batch_id='b_02', allow_rebatch=True)
        self.assertEqual(brief['sections'][0]['state'], 'batched')  # nothing applied in the real project

    def test_priority_reference_cannot_be_in_the_batch(self):
        with self.assertRaises(BulkInputError) as caught:
            make_batch(self.ledger, self.index, groups=[self.ids[('제목',)]], priority_refs=[self.one])
        self.assertEqual(caught.exception.code, 'INVALID_BATCH')
        _, brief = make_batch(self.ledger, self.index, section_ids=[self.one], priority_refs=[self.two])
        self.assertEqual([s['id'] for s in brief['priorityRefs']], [self.two])

    def test_drift_draft_gets_a_fresh_proposal_id_per_report(self):
        ledger, _ = make_batch(self.ledger, self.index, section_ids=[self.one], batch_id='b_01')
        ledger = link_batch(ledger, 'b_01', 'prop_drift_batch')
        self.doc.write_text('# 제목\n\n## 하나\n잎 하나 바뀜.\n\n## 둘\n잎 둘.\n', encoding='utf-8', newline='')
        with self.applied('prop_drift_batch'):
            first = bulk_drift(ledger, self.index)['suggestedProposal']
            again = bulk_drift(ledger, self.index)['suggestedProposal']
            self.doc.write_text('# 제목\n\n## 하나\n잎 하나 또 바뀜.\n\n## 둘\n잎 둘.\n', encoding='utf-8', newline='')
            second = bulk_drift(ledger, self.index)['suggestedProposal']
            relinked = bulk_drift(link_batch(ledger, 'b_01', 'prop_drift_batch'), self.index)['suggestedProposal']
        self.assertRegex(first['proposalId'], r'^prop_bulk_drift_[0-9a-f]{16}$')
        self.assertEqual(first['proposalId'], again['proposalId'])  # deterministic for the same inputs
        self.assertNotEqual(first['proposalId'], second['proposalId'])
        self.assertNotEqual(second['proposalId'], relinked['proposalId'])

    def test_byte_only_edit_is_not_reported_as_current(self):
        ledger, _ = make_batch(self.ledger, self.index, section_ids=[self.one], batch_id='b_01')
        ledger = link_batch(ledger, 'b_01', 'prop_crlf_batch')
        self.doc.write_bytes(self.doc.read_bytes().replace(b'\n', b'\r\n'))
        with self.applied('prop_crlf_batch'):
            report = bulk_drift(ledger, self.index)
        self.assertFalse(report['indexCurrent'])
        self.assertEqual([f['state'] for f in report['files']], ['changed'])
        item, = report['items']
        self.assertEqual((item['kind'], item['severity'], item['path'], item['nodeIds']),
                         ('file_changed', 'warning', 'doc.md', ['n_prop_crlf_batch']))
        self.assertEqual((report['counts']['file_changed'], report['counts']['warning'], report['counts']['changed']), (1, 1, 0))
        self.assertIsNone(report['suggestedProposal'])
        with self.assertRaises(BulkInputError) as caught:  # the refusal drift now explains
            make_batch(ledger, self.index, section_ids=[self.two])
        self.assertEqual(caught.exception.code, 'SOURCE_CHANGED')
        self.doc.write_bytes(b'\xef\xbb\xbf' + self.doc.read_bytes().replace(b'\r\n', b'\n'))  # BOM only
        with self.applied('prop_crlf_batch'):
            self.assertEqual([i['kind'] for i in bulk_drift(ledger, self.index)['items']], ['file_changed'])


class RevertChainCLITests(TemporaryProject):
    """The real rollback flow: rolling back the rollback puts the batch back to reflected."""

    def json_of(self, *args, code=0):
        return json.loads(self.execute(*args, code=code).stdout)

    def apply(self, prepared, request, name):
        approval = self.save(name, {'status': 'approved', 'requestHash': request['requestHash'],
                                    'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:00:00Z'})
        return self.json_of('apply', prepared, '--approval', approval)

    def test_rollback_of_rollback(self):
        folder = self.directory / 'inputs'
        folder.mkdir()
        (folder / 'doc.md').write_text('# 규칙\n완료 항목만 보관한다.\n', encoding='utf-8', newline='')
        P = {name: self.directory / f'{name}.json' for name in ('c1', 'c2', 'index', 'l1', 'l2', 'l3', 'brief')}
        self.execute('init')
        self.execute('bulk', 'scan', folder, '--out', P['c1'])
        self.execute('bulk', 'classify', P['c1'], '--actor', 'u', '--rule', '**=design', '--out', P['c2'])
        self.execute('bulk', 'index', P['c2'], '--out', P['index'])
        index = json.loads(P['index'].read_text(encoding='utf-8'))  # --out prints a summary, the file holds the index
        self.execute('bulk', 'ledger', 'init', P['index'], '--project', self.directory, '--out', P['l1'])
        self.execute('bulk', 'batch', P['l1'], '--index', P['index'], '--section', index['sections'][0]['id'],
                     '--id', 'b_rule', '--brief-out', P['brief'], '--out', P['l2'])
        proposal = self.save('proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_chain_rule', 'status': 'ready',
            'summary': 'Rule', 'questions': [], 'operations': [
                {'opId': 'op_rule', 'action': 'create_node', 'tempId': 'tmp:rule', 'basis': 'source_explicit', 'reason': 'batch',
                 'node': {'layer': 'L0', 'type': 'goal', 'title': '보관 규칙', 'content': {'description': '완료 항목만 보관한다.'}}}]})
        self.execute('bulk', 'link', P['l2'], 'b_rule', '--proposal-file', proposal, '--out', P['l3'])
        plan, prepared = self.directory / 'plan.json', self.directory / 'prepared.json'
        self.execute('compile', proposal, '--out', plan)
        self.apply(prepared, self.json_of('prepare', plan, '--out', prepared), 'a0.json')
        state = lambda: self.json_of('bulk', 'status', P['l3'], '--index', P['index'])
        target = expected_change_set_id('prop_chain_rule')
        for step, expected in enumerate(('reverted', 'reflected', 'reverted'), 1):
            rolled = self.directory / f'rollback{step}.json'
            self.apply(rolled, self.json_of('rollback', target, '--reason', 'chain', '--out', rolled), f'a{step}.json')
            target, = [path.stem for path in (self.store / 'changes').glob('chg_*.json')
                       if json.loads(path.read_text(encoding='utf-8')).get('reverts') == target]
            status = state()
            self.assertEqual(status['batches'][0]['state'], expected, step)
            self.assertEqual(status['progress']['reflected'], int(expected == 'reflected'))
            self.assertEqual('batch_not_live' in [w['code'] for w in status['warnings']], expected == 'reverted')
            self.assertEqual(len(self.json_of('list')), int(expected == 'reflected'))


class ScanRebaseCitationTests(unittest.TestCase):
    """`bulk rebase` keeps scan IDs citable: moved fact lines and a duplicate copy's reused file ID."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app = Path(temp.name).resolve() / 'app'
        self.write('README.md', '# Shop\n\nSell things.\n\n## Install\nnpm i\n')
        self.write('backend/reset.sh', 'echo reset\n' + '# filler\n' * 30)
        self.write('scripts/reset.sh', 'echo reset\n' + '# filler\n' * 30)
        init_project(self.app)
        self.inventory = scan_inventory(self.app)
        self.index = inventory_index(self.inventory)
        self.ledger = ledger_init(self.index, self.app, no_skeleton=True)

    def write(self, relative, content):
        path = self.app / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def rebased(self):
        new_index = inventory_index(scan_inventory(self.app))
        return rebase_ledger(self.ledger, self.index, new_index), new_index

    def sections_of(self, index, path):
        return [s['id'] for s in index['sections'] if s['path'] == path and (s['leaf'] or s['bytes'] > 0)]

    def test_a_fact_id_whose_line_moved_still_cites_its_file(self):
        install = next(f['id'] for f in self.inventory['facts'] if f['kind'] == 'heading' and f.get('title') == 'Install')
        self.assertTrue(citation_targets(self.index, self.ledger)['scan:' + install])
        self.write('README.md', 'Intro line.\n\n# Shop\n\nSell things.\n\n## Install\nnpm i\n')
        rebased, new_index = self.rebased()
        self.assertNotIn(install, {f for s in new_index['sections'] for f in s.get('factIds', ())})  # the line moved
        self.assertEqual(rebased['ledger']['previousFileIds'][install], 'README.md')
        self.assertEqual(citation_targets(new_index, rebased['ledger'])['scan:' + install],
                         self.sections_of(new_index, 'README.md'))
        self.assertNotIn('scan:' + install, citation_targets(new_index))

    def test_a_reused_duplicate_file_id_keeps_citing_its_old_path(self):
        first = next(f['id'] for f in self.inventory['files'] if f['path'] == 'backend/reset.sh')
        self.assertEqual(next(f['id'] for f in self.inventory['files'] if f['path'] == 'scripts/reset.sh'), first + '.2')
        self.assertEqual(citation_targets(self.index, self.ledger)['scan:' + first], self.sections_of(self.index, 'backend/reset.sh'))
        self.write('backend/reset.sh', 'echo reset\n' + '# filler\n' * 30 + 'echo done\n')
        rebased, new_index = self.rebased()
        self.assertEqual(next(f['fileId'] for f in new_index['files'] if f['path'] == 'scripts/reset.sh'), first)
        self.assertEqual(rebased['ledger']['previousFileIds'][first], 'backend/reset.sh')
        targets = citation_targets(new_index, rebased['ledger'])
        self.assertEqual(targets['scan:' + first], self.sections_of(new_index, 'backend/reset.sh'))
        self.assertEqual(targets['scan:' + first + '.2'], self.sections_of(new_index, 'scripts/reset.sh'))
        warning, = [w for w in rebased['warnings'] if w['code'] == 'reused_file_ids']
        self.assertEqual(warning['files'], [{'id': first, 'previousPath': 'backend/reset.sh', 'path': 'scripts/reset.sh'}])

    def test_old_ids_of_a_deleted_file_are_dropped(self):
        install = next(f['id'] for f in self.inventory['facts'] if f['kind'] == 'heading' and f.get('title') == 'Install')
        self.write('README.md', 'Intro line.\n\n# Shop\n\nSell things.\n\n## Install\nnpm i\n')
        rebased, new_index = self.rebased()
        self.assertIn(install, rebased['ledger']['previousFileIds'])
        (self.app / 'README.md').unlink()
        final_index = inventory_index(scan_inventory(self.app))
        final = rebase_ledger(rebased['ledger'], new_index, final_index)
        self.assertFalse(any(path == 'README.md' for path in final['ledger'].get('previousFileIds', {}).values()))


@unittest.skipUnless(hasattr(os, 'mkfifo') and Path('/dev/zero').exists(), 'needs FIFOs and /dev/zero')
class SourceCheckTests(unittest.TestCase):
    """status hashes indexed files with the safe reader: a FIFO or a symlink to /dev/zero counts as missing."""

    def test_a_fifo_and_an_endless_symlink_count_as_missing_without_blocking(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        app = Path(temp.name).resolve() / 'app'
        (app / 'src').mkdir(parents=True)
        for name in ('a.ts', 'b.ts', 'z.ts'):
            (app / 'src' / name).write_text(f'export const {name[0]} = 1\n' + '// filler\n' * 30, encoding='utf-8')
        index = inventory_index(scan_inventory(app))
        (app / 'src' / 'a.ts').unlink()
        os.mkfifo(app / 'src' / 'a.ts')
        (app / 'src' / 'z.ts').unlink()
        (app / 'src' / 'z.ts').symlink_to('/dev/zero')
        (app / 'src' / 'b.ts').write_text('changed\n', encoding='utf-8')

        def timeout(*_):
            raise AssertionError('the source check blocked')
        previous = signal.signal(signal.SIGALRM, timeout)
        self.addCleanup(signal.signal, signal.SIGALRM, previous)
        signal.alarm(10)
        try:
            warning, = _source_warnings(index)
        finally:
            signal.alarm(0)
        self.assertEqual((warning['changedFiles'], warning['missingFiles']), (1, 2))
        self.assertEqual(sorted(warning['paths']), ['src/a.ts', 'src/b.ts', 'src/z.ts'])


if __name__ == '__main__':
    unittest.main()
