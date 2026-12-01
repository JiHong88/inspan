"""Bulk workflow gaps found by an E2E run on a large real project.

Parallel batches see each other's in-flight work (`bulk inflight`, brief `inflight`, planned Nodes copied by
`bulk link --proposal-file`); byte-identical files and empty headings are named instead of hidden; the
`decision_after_batch` warning shows only while the batch is not applied; a brief section ID counts as a citation of
its file in `validate-proposal --inventory`; briefs name each inventory fact.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import sys
import unittest


from inspan.core.bulk_input import BulkInputError, list_sections
from inspan.intake.ledger import decide, inflight_batches, ledger_init, ledger_status, link_batch, make_batch
from inspan.core.model_store import document_hash, encode_json
from inspan.core.project import init_project
from inspan.code.scanner import check_scan_refs, inventory_index, scan_inventory
from test_bulk_scan_flow import ScanAppCase


def draft(proposal_id, *titles, updates=()):
    # The fixture explicitly requests these titles; this suite tests coordination, not uncertain extraction.
    operations = [{'opId': f'op_{n:03d}', 'action': 'create_node', 'tempId': f'tmp:node{n}', 'basis': 'user_explicit', 'reason': 'r',
                   'node': {'layer': 'L0', 'type': 'goal', 'title': title, 'content': {'description': title}}}
                  for n, title in enumerate(titles, start=1)]
    operations += [{'opId': f'op_u{n:03d}', 'action': 'update_node', 'nodeId': node_id, 'expectedRevision': 1, 'basis': 'user_explicit',
                    'reason': 'r', 'changes': [{'op': 'replace', 'path': '/title', 'value': 'x'}]}
                   for n, node_id in enumerate(updates, start=1)]
    return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready',
            'summary': 's', 'questions': [], 'assumptions': ['a'], 'operations': operations}


class GapCase(ScanAppCase):
    def apply(self, proposal):
        """compile → prepare → (test) approval → apply in the scanned app."""
        path = self.save(f"{proposal['proposalId']}.json", proposal)
        plan, prepared, approval = (self.root / f"{proposal['proposalId']}.{name}.json" for name in ('plan', 'prep', 'ok'))
        self.json_of('--project', self.app, 'compile', path, '--out', plan)
        request = self.json_of('--project', self.app, 'prepare', plan, '--out', prepared)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-09T10:00:00Z'}))
        self.json_of('--project', self.app, 'apply', prepared, '--approval', approval)


class InflightTests(GapCase):
    def test_parallel_batches_see_each_others_unapplied_drafts_until_they_apply(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_cart1')
        ledger, _ = make_batch(ledger, self.index, paths=['src/user/**'], batch_id='b_user')
        proposal = draft('prop_gap_cart1', 'Cart checkout', updates=['n_' + '0' * 32])
        linked = link_batch(ledger, 'b_cart1', 'prop_gap_cart1', proposal=proposal)
        self.assertEqual((linked['revision'], linked['previousHash']), (ledger['revision'] + 1, document_hash(ledger)))
        cart = linked['batches'][0]
        self.assertEqual(cart['plannedNodes'], [{'opId': 'op_001', 'tempId': 'tmp:node1', 'layer': 'L0', 'type': 'goal',
                                                 'title': 'Cart checkout', 'basis': 'user_explicit'}])
        self.assertEqual(cart['plannedUpdates'], ['n_' + '0' * 32])

        found = inflight_batches(linked, self.index)
        self.assertEqual([(b['batchId'], b['state'], b['draftLinked']) for b in found['batches']],
                         [('b_cart1', 'not_applied', True), ('b_user', 'unlinked', False)])
        self.assertEqual(found['batches'][0]['files'], [{'path': 'src/cart/cart.ts', 'fileId': self.file['src/cart/cart.ts'],
                                                         'sections': 1}])
        self.assertEqual([b['batchId'] for b in inflight_batches(linked, self.index, paths=['src/cart/**'])['batches']], ['b_cart1'])

        # The next brief of the same folder lists its siblings, closest folder first, with the planned Node.
        _, brief = make_batch(linked, self.index, paths=['src/cart/total.ts'], batch_id='b_cart2')
        self.assertEqual([(b['batchId'], b['sharedFolder']) for b in brief['inflight']], [('b_cart1', 'src/cart/'), ('b_user', 'src/')])
        self.assertEqual(brief['inflight'][0]['plannedNodes'][0]['title'], 'Cart checkout')
        self.assertTrue(any(note.startswith('inflight lists') for note in brief['notes']))

        # A link by another proposalId drops the copied plan; relinking the file brings it back.
        self.assertNotIn('plannedNodes', link_batch(linked, 'b_cart1', 'prop_gap_other')['batches'][0])
        self.assertIn('plannedNodes', link_batch(linked, 'b_cart1', 'prop_gap_cart1')['batches'][0])

        # Once applied, the batch is reflected and no longer in flight; status counts its planned Nodes.
        applied = draft('prop_gap_cart1', 'Cart checkout')
        linked = link_batch(ledger, 'b_cart1', 'prop_gap_cart1', proposal=applied)
        self.apply(applied)
        self.assertEqual([b['batchId'] for b in inflight_batches(linked, self.index)['batches']], ['b_user'])
        self.assertEqual(ledger_status(linked, self.index, summary=True)['batches'][0]['plannedNodes'], 1)

    def test_cli_inflight_reads_the_ledger_and_writes_nothing(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/**'], batch_id='b_cart')
        path, index = self.save('ledger.json', ledger), self.save('index.json', self.index)
        before = path.read_bytes()
        result = self.json_of('bulk', 'inflight', path, '--index', index, '--path', 'src/**')
        self.assertEqual((result['kind'], result['count'], result['batches'][0]['batchId']), ('bulk_inflight', 1, 'b_cart'))
        self.assertEqual(path.read_bytes(), before)


class IndexHygieneTests(GapCase):
    def setUp(self):
        super().setUp()
        # Long enough to be a copy (files under bulk_input.MIN_COPY_BYTES of text are boilerplate, not copies).
        text = '# Guide\n\n## Steps\n### One\nfirst step of the guide, written out\n\n### Two\nsecond step of the guide, also written out\n'
        self.write('app/docs/guide.md', text)
        self.write('app/copy/guide.md', text)
        self.inventory = scan_inventory(self.app)
        self.index = inventory_index(self.inventory)
        self.ledger = ledger_init(self.index, self.app, no_skeleton=True)  # small fixture intentionally has no skeleton
        self.ids = {(s['path'], tuple(s['headingPath'])): s['id'] for s in self.index['sections']}

    def test_byte_identical_files_are_flagged_as_copies(self):
        original, copy = self.ids[('copy/guide.md', ('Guide', 'Steps', 'One'))], self.ids[('docs/guide.md', ('Guide', 'Steps', 'One'))]
        listed = {s['id']: s for s in list_sections(self.index, paths=['docs/**'])['sections']}
        self.assertEqual(listed[copy]['copyOf'], original)
        status = ledger_status(self.ledger, self.index, summary=True)
        self.assertEqual([(d['path'], d['copyOf']['path']) for d in status['duplicateFiles']], [('docs/guide.md', 'copy/guide.md')])
        _, brief = make_batch(self.ledger, self.index, paths=['docs/**'], batch_id='b_docs')
        first = next(s for s in brief['sections'] if s['id'] == copy)
        self.assertEqual(first['copyOf'], {'sectionId': original, 'fileId': self.index['sections'][[s['id'] for s in self.index['sections']].index(original)]['fileId'],
                                           'path': 'copy/guide.md', 'state': 'pending'})
        self.assertTrue(any('copyOf' in note for note in brief['notes']))

    def test_empty_headings_are_listed_not_dropped(self):
        listed = list_sections(self.index, paths=['docs/**'])
        steps = self.ids[('docs/guide.md', ('Guide', 'Steps'))]
        self.assertEqual((listed['count'], listed['counted']), (4, 2))
        self.assertFalse(next(s for s in listed['sections'] if s['id'] == steps)['counted'])
        _, brief = make_batch(self.ledger, self.index, paths=['docs/**'], batch_id='b_docs')
        self.assertEqual(len(brief['sections']), 2)
        self.assertEqual([h['id'] for h in brief['emptyHeadings']],
                         [self.ids[('docs/guide.md', ('Guide',))], steps])
        self.assertEqual(len(brief['sections']) + len(brief['emptyHeadings']), listed['count'])


class DecisionAfterBatchTests(GapCase):
    def test_warning_only_while_the_batch_is_not_applied(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/**'], batch_id='b_cart')
        total = self.sections[('src/cart/total.ts', ())]['id']
        proposal = draft('prop_gap_decide', 'Cart')
        ledger = decide(link_batch(ledger, 'b_cart', 'prop_gap_decide', proposal=proposal), self.index, total, 'reference',
                        reason='helper only', actor='u')
        status = ledger_status(ledger, self.index, summary=True)
        self.assertEqual([(w['code'], w['batchIds']) for w in status['warnings']], [('decision_after_batch', ['b_cart'])])
        self.assertEqual(status['decidedAfterBatch'], [])
        self.apply(proposal)
        status = ledger_status(ledger, self.index, summary=True)
        self.assertEqual(status['warnings'], [])
        self.assertEqual(status['decidedAfterBatch'], [total])
        self.assertEqual((status['progress']['reflected'], status['progress']['reference']), (1, 1))


class CitationTests(GapCase):
    def proposal(self, *refs):
        node = {'layer': 'L0', 'type': 'goal', 'title': 'Cart', 'content': {'description': 'd'}}
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_gap_cite', 'status': 'ready',
                'summary': 's', 'questions': [], 'operations': [
                    {'opId': 'op_001', 'action': 'create_node', 'basis': 'source_explicit', 'reason': 'r', 'tempId': 'tmp:cart',
                     'node': node, 'sourceRefs': list(refs)}]}

    def test_a_brief_section_id_counts_as_its_file(self):
        code = self.sections[('src/cart/cart.ts', ())]['id']
        heading = self.sections[('README.md', ('Shop', 'Install'))]['id']
        self.assertEqual(check_scan_refs(self.proposal(f'{code} cart file'), self.inventory)[0], [])
        self.assertEqual(len(check_scan_refs(self.proposal(heading), self.inventory)[0]), 1)  # a Markdown section needs the index
        self.assertEqual(check_scan_refs(self.proposal(heading), self.inventory, self.index)[0], [])
        self.assertEqual(len(check_scan_refs(self.proposal('sec_0000000000000000'), self.inventory, self.index)[0]), 1)
        other = scan_inventory(self.app / 'src')
        with self.assertRaises(BulkInputError) as caught:
            check_scan_refs(self.proposal(heading), other, self.index)
        self.assertEqual(caught.exception.code, 'INDEX_MISMATCH')

    def test_cli_validate_proposal_takes_the_scan_index(self):
        heading = self.sections[('README.md', ('Shop', 'Install'))]['id']
        paths = [self.save(name, value) for name, value in (('p.json', self.proposal(heading)), ('inv.json', self.inventory),
                                                             ('index.json', self.index))]
        result = self.json_of('--project', self.app, 'validate-proposal', paths[0], '--inventory', paths[1], '--index', paths[2])
        self.assertNotIn('op_001: source_explicit needs', ' '.join(result['errors']))
        # Without --inventory the index only feeds the copied-text check: the section is not a citation of a file.
        alone = self.json_of('--project', self.app, 'validate-proposal', paths[0], '--index', paths[2])
        self.assertEqual(alone['errors'], [])
        self.assertNotIn('inventory', alone)


class FactLabelTests(GapCase):
    def test_brief_names_each_fact_with_the_inventory(self):
        _, brief = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_cart', inventory=self.inventory)
        self.assertEqual(brief['sections'][0]['facts'], [{'id': self.fact[('unit', 'addItem')], 'kind': 'unit',
                                                          'label': 'function addItem', 'line': 1}])
        _, plain = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_cart')
        self.assertNotIn('facts', plain['sections'][0])
        self.assertTrue(any('--inventory' in note for note in plain['notes']))
        with self.assertRaises(BulkInputError) as caught:
            make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], inventory=scan_inventory(self.app / 'src'))
        self.assertEqual(caught.exception.code, 'INVENTORY_MISMATCH')

    def test_cli_batch_inventory(self):
        ledger, index, inventory = (self.save(name, value) for name, value in (('l.json', self.ledger), ('i.json', self.index),
                                                                               ('inv.json', self.inventory)))
        self.json_of('bulk', 'batch', ledger, '--index', index, '--path', 'src/cart/**', '--inventory', inventory,
                     '--brief-out', self.root / 'brief.json', '--out', self.root / 'l2.json')
        brief = json.loads((self.root / 'brief.json').read_text(encoding='utf-8'))
        self.assertEqual(brief['sections'][0]['facts'][0]['label'], 'function addItem')


if __name__ == '__main__':
    unittest.main()
