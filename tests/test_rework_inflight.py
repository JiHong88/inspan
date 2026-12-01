"""Rework batches stay in flight (`bulk inflight`, brief `inflight`).

A batch made with --allow-rebatch over sections another batch already applied used to read `reflected` and drop out of
the list, so two rework batches could not see each other. In flight is now decided per batch; rework is marked.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from pathlib import Path
import sys
import unittest


from inspan.core.bulk_input import BulkInputError
from inspan.cli.main import parser
from inspan.intake.ledger import (decide, decide_many, inflight_batches, ledger_status, link_batch, make_batch,
                             rebase_ledger, withdraw_batch)
from inspan.core.model_store import encode_json
from inspan.code.scanner import inventory_index, scan_inventory
from test_gap_bulk import GapCase, draft


class ReworkInflightTests(GapCase):
    def applied_first(self):
        """b_a creates 'Cart checkout' from cart.ts and is applied."""
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_a')
        proposal = draft('prop_rw_a', 'Cart checkout')
        ledger = link_batch(ledger, 'b_a', 'prop_rw_a', proposal=proposal)
        self.apply(proposal)
        node_id = ledger_status(ledger, self.index, summary=True)['batches'][0]['nodeIds'][0]
        return ledger, node_id

    def test_a_deprecated_node_is_marked_in_already_created(self):
        """project_records reads the Node's lifecycle (a string), so a deprecated Node is flagged `deprecated`."""
        ledger, node_id = self.applied_first()
        turn = deepcopy(draft('prop_rw_dep'))
        turn['operations'] = [{'opId': 'op_dep', 'action': 'transition_node', 'nodeId': node_id, 'expectedRevision': 1,
                               'fromLifecycle': 'draft', 'toLifecycle': 'deprecated', 'basis': 'user_explicit',
                               'reason': 'Retire it'}]
        self.apply(turn)
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_c', allow_rebatch=True)
        ledger = link_batch(ledger, 'b_c', 'prop_rw_c', proposal=draft('prop_rw_c', 'Cart checkout'))
        found = {b['batchId']: b for b in inflight_batches(ledger, self.index)['batches']}
        self.assertEqual([(x['nodeId'], x.get('deprecated')) for x in found['b_c']['alreadyCreated']], [(node_id, True)])

    def test_two_rework_batches_see_each_other_until_they_apply_or_are_decided(self):
        ledger, node_id = self.applied_first()
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_c', allow_rebatch=True)
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/**'], batch_id='b_d', allow_rebatch=True)
        ledger = link_batch(ledger, 'b_c', 'prop_rw_c', proposal=draft('prop_rw_c', 'Shared Rework', 'cart  CHECKOUT'))
        ledger = link_batch(ledger, 'b_d', 'prop_rw_d', proposal=draft('prop_rw_d', 'shared rework'))

        found = {b['batchId']: b for b in inflight_batches(ledger, self.index)['batches']}
        self.assertEqual(sorted(found), ['b_c', 'b_d'])
        c, d = found['b_c'], found['b_d']
        self.assertEqual((c['rework'], c['reworkSections'], c['sections']), (True, 1, 1))
        self.assertEqual((d['rework'], d['reworkSections'], d['sections'], d['fileCount']), (True, 1, 2, 2))
        self.assertEqual([r['batchId'] for r in c['reflectedBy']], ['b_a'])
        self.assertEqual(c['alreadyCreated'], [{'tempId': 'tmp:node2', 'title': 'cart  CHECKOUT', 'nodeId': node_id,
                                                'key': 'FND-001', 'changeSetId': c['reflectedBy'][0]['changeSetId'],
                                                'batchId': 'b_a'}])
        self.assertNotIn('alreadyCreated', d)
        self.assertEqual([(x['title'], x['owner']) for x in d['contested']], [('shared rework', 'b_c')])

        # Each rework batch sees the other with --batch; its own plan still counts for contested.
        mine = inflight_batches(ledger, self.index, exclude='b_d')['batches']
        self.assertEqual([b['batchId'] for b in mine], ['b_c'])
        self.assertEqual(mine[0]['contested'][0]['batchIds'], ['b_c', 'b_d'])
        _, brief = make_batch(ledger, self.index, paths=['src/user/**'], batch_id='b_e')
        self.assertEqual(sorted(b['batchId'] for b in brief['inflight']), ['b_c', 'b_d'])
        self.assertTrue(any(note.startswith('inflight[].rework') for note in brief['notes']))

        # The applied rework drops out; the other now names both reflecting batches.
        applied = draft('prop_rw_c', 'Shared Rework')
        ledger = link_batch(ledger, 'b_c', 'prop_rw_c', proposal=applied)
        self.apply(applied)
        left = inflight_batches(ledger, self.index)['batches']
        self.assertEqual([b['batchId'] for b in left], ['b_d'])
        self.assertEqual([r['batchId'] for r in left[0]['reflectedBy']], ['b_a', 'b_c'])
        self.assertNotIn('contested', left[0])
        self.assertEqual([(x['title'], x['batchId']) for x in left[0]['alreadyCreated']], [('shared rework', 'b_c')])

        # Sections decided after the batch drop out; with none open the batch is gone.
        total = next(s for s in ledger['batches'][-1]['sectionIds'] if s not in ledger['batches'][0]['sectionIds'])
        ledger = decide(ledger, self.index, total, 'reference', reason='r', actor='test')
        self.assertEqual(inflight_batches(ledger, self.index)['batches'][0]['sections'], 1)
        cart = ledger['batches'][0]['sectionIds'][0]
        ledger = decide(ledger, self.index, cart, 'reference', reason='r', actor='test')
        self.assertEqual(inflight_batches(ledger, self.index)['count'], 0)

    def test_rebatch_made_while_the_first_was_batched_stays_after_the_first_applies(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_a')
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_b', allow_rebatch=True)
        proposal = draft('prop_rw_a2', 'Cart checkout')
        ledger = link_batch(ledger, 'b_a', 'prop_rw_a2', proposal=proposal)
        self.assertEqual([b['rework'] for b in inflight_batches(ledger, self.index)['batches']], [False, False])
        self.apply(proposal)
        found = inflight_batches(ledger, self.index)['batches']
        self.assertEqual([(b['batchId'], b['rework'], b['state']) for b in found], [('b_b', True, 'unlinked')])

    def test_an_unlinked_batch_redone_by_a_later_applied_batch_is_superseded_not_hidden(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_old')
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_new', allow_rebatch=True)
        proposal = draft('prop_rw_new', 'Cart checkout')
        ledger = link_batch(ledger, 'b_new', 'prop_rw_new', proposal=proposal)
        self.apply(proposal)
        result = inflight_batches(ledger, self.index)
        self.assertEqual((result['count'], result['superseded']), (0, [{'batchId': 'b_old', 'redoneBy': ['b_new']}]))
        self.assertTrue(any(note.startswith('superseded') for note in result['notes']))
        # A linked draft is real work: never superseded, listed as rework.
        ledger = link_batch(ledger, 'b_old', 'prop_rw_old', proposal=draft('prop_rw_old', 'Old plan'))
        result = inflight_batches(ledger, self.index)
        self.assertEqual([(b['batchId'], b['rework']) for b in result['batches']], [('b_old', True)])
        self.assertNotIn('superseded', result)

    def test_superseded_and_orphaned_batches_are_named_in_the_brief(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_old')
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_new', allow_rebatch=True)
        proposal = draft('prop_rw_nw', 'Cart checkout')
        ledger = link_batch(ledger, 'b_new', 'prop_rw_nw', proposal=proposal)
        self.apply(proposal)
        _, brief = make_batch(ledger, self.index, paths=['src/user/**'], batch_id='b_u')
        self.assertEqual((brief['inflight'], brief['inflightSuperseded']), ([], [{'batchId': 'b_old', 'redoneBy': ['b_new']}]))
        self.assertTrue(any(note.startswith('inflightSuperseded names') for note in brief['notes']))

    def test_contested_node_that_already_exists_has_no_owner(self):
        ledger, node_id = self.applied_first()
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_c', allow_rebatch=True)
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_d', allow_rebatch=True)
        ledger = link_batch(ledger, 'b_c', 'prop_rw_cc', proposal=draft('prop_rw_cc', 'Cart checkout'))
        ledger = link_batch(ledger, 'b_d', 'prop_rw_dd', proposal=draft('prop_rw_dd', 'Cart checkout'))
        for item in inflight_batches(ledger, self.index)['batches']:
            self.assertEqual(item['contested'], [{'tempId': 'tmp:node1', 'title': 'Cart checkout', 'batchIds': ['b_c', 'b_d'],
                                                  'owner': None, 'nodeId': node_id}])
            self.assertEqual(item['alreadyCreated'][0]['nodeId'], node_id)
        _, brief = make_batch(ledger, self.index, paths=['src/user/**'], batch_id='b_u')  # the brief schema accepts it
        self.assertIsNone(brief['inflight'][0]['contested'][0]['owner'])

    def test_an_abandoned_linked_batch_stays_listed_never_owns_and_can_be_unlinked(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_a')
        ledger = link_batch(ledger, 'b_a', 'prop_rw_ab', proposal=draft('prop_rw_ab', 'Cart checkout', 'Old idea'))
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_b', allow_rebatch=True)
        applied = draft('prop_rw_bb', 'Cart checkout')
        ledger = link_batch(ledger, 'b_b', 'prop_rw_bb', proposal=applied)
        self.apply(applied)
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_c', allow_rebatch=True)
        ledger = link_batch(ledger, 'b_c', 'prop_rw_cb', proposal=draft('prop_rw_cb', 'Cart checkout', 'old  IDEA'))
        found = {b['batchId']: b for b in inflight_batches(ledger, self.index, exclude='b_c')['batches']}
        stale = found['b_a']
        self.assertEqual((stale['superseded'], stale['redoneBy'], stale['rework']), (True, ['b_b'], True))
        contested = {item['title'].casefold(): item for item in stale['contested']}
        self.assertEqual((contested['old idea']['batchIds'], contested['old idea']['owner']), (['b_a', 'b_c'], 'b_c'))
        self.assertIsNone(contested['cart checkout']['owner'])

        # Retiring the abandoned draft keeps the reflected progress and names it in superseded.
        before = ledger_status(ledger, self.index, summary=True)['progress']
        path = self.save('ledger.json', ledger)
        unlinked = self.json_of('bulk', 'link', path, 'b_a', '--unlink')
        self.assertIsNone(unlinked['batches'][0]['proposalId'])
        self.assertNotIn('plannedNodes', unlinked['batches'][0])
        self.assertEqual(ledger_status(unlinked, self.index, summary=True)['progress'], before)
        result = inflight_batches(unlinked, self.index)
        self.assertEqual(([b['batchId'] for b in result['batches']], result['superseded']),
                         (['b_c'], [{'batchId': 'b_a', 'redoneBy': ['b_b']}]))
        self.assertNotIn('contested', result['batches'][0])
        with self.assertRaises(BulkInputError) as caught:
            link_batch(ledger, 'b_b', None)
        self.assertEqual(caught.exception.code, 'BATCH_APPLIED')

    def test_the_owners_node_reaches_the_waiting_batch_after_the_owner_applies(self):
        """C owns a contested Node; D waits. Once C applies, D is no longer contested but finds the Node."""
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_c')
        ledger, _ = make_batch(ledger, self.index, paths=['src/user/**'], batch_id='b_d')
        owner = draft('prop_rw_own', 'Order flow')
        ledger = link_batch(ledger, 'b_c', 'prop_rw_own', proposal=owner)
        ledger = link_batch(ledger, 'b_d', 'prop_rw_wait', proposal=draft('prop_rw_wait', 'ORDER  flow', 'User login'))
        before = {b['batchId']: b for b in inflight_batches(ledger, self.index)['batches']}
        self.assertEqual(before['b_d']['contested'][0]['owner'], 'b_c')
        self.assertNotIn('alreadyCreated', before['b_d'])
        self.apply(owner)
        node_id = ledger_status(ledger, self.index, summary=True)['batches'][0]['nodeIds'][0]
        d = inflight_batches(ledger, self.index)['batches'][0]
        self.assertEqual(d['batchId'], 'b_d')
        self.assertNotIn('contested', d)
        self.assertEqual(d['alreadyCreated'], [{'tempId': 'tmp:node1', 'title': 'ORDER  flow', 'nodeId': node_id,
                                                'key': 'FND-001', 'changeSetId': d['alreadyCreated'][0]['changeSetId'],
                                                'batchId': 'b_c'}])
        self.assertTrue(any(note.startswith('alreadyCreated') for note in inflight_batches(ledger, self.index)['notes']))
        _, brief = make_batch(ledger, self.index, paths=['src/cart/total.ts'], batch_id='b_e')  # the brief schema accepts it
        self.assertEqual(brief['inflight'][0]['alreadyCreated'][0]['nodeId'], node_id)
        self.assertTrue(any(note.startswith('inflight[].alreadyCreated') for note in brief['notes']))

    def test_a_node_renamed_after_creation_still_matches_both_titles(self):
        ledger, node_id = self.applied_first()
        rename = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_rw_ren', 'status': 'ready',
                  'summary': 's', 'questions': [], 'assumptions': [],
                  'operations': [{'opId': 'op_001', 'action': 'update_node', 'nodeId': node_id, 'expectedRevision': 1,
                                  'basis': 'user_explicit', 'reason': 'Fixture requests the new title',
                                  'changes': [{'op': 'replace', 'path': '/title', 'value': 'Basket checkout'}]}]}
        self.apply(rename)  # outside the ledger: another source
        ledger, _ = make_batch(ledger, self.index, paths=['src/user/**'], batch_id='b_x')
        ledger = link_batch(ledger, 'b_x', 'prop_rw_x', proposal=draft('prop_rw_x', 'basket checkout', 'Cart Checkout', 'New'))
        found = inflight_batches(ledger, self.index)['batches'][0]['alreadyCreated']
        self.assertEqual([(x['title'], x['nodeId'], x['batchId']) for x in found],
                         [('basket checkout', node_id, 'b_a'), ('Cart Checkout', node_id, 'b_a')])

    def test_withdraw_cancels_a_rework_batch_without_touching_progress(self):
        ledger, node_id = self.applied_first()
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_c', allow_rebatch=True)
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_d', allow_rebatch=True)
        # A fresh unlinked rework batch with no draft is never taken as withdrawn.
        self.assertEqual([b['batchId'] for b in inflight_batches(ledger, self.index)['batches']], ['b_c', 'b_d'])
        ledger = link_batch(ledger, 'b_c', 'prop_rw_wc', proposal=draft('prop_rw_wc', 'Shared'))
        ledger = link_batch(ledger, 'b_d', 'prop_rw_wd', proposal=draft('prop_rw_wd', 'Shared'))
        self.assertEqual(inflight_batches(ledger, self.index, exclude='b_d')['batches'][0]['contested'][0]['owner'], 'b_c')
        before = ledger_status(ledger, self.index, summary=True)

        path = self.save('ledger.json', ledger)
        withdrawn = self.json_of('bulk', 'link', path, 'b_c', '--withdraw', '--reason', 'redo in b_d')
        batch = withdrawn['batches'][1]
        self.assertEqual((batch['withdrawn'], batch['withdrawReason'], batch['proposalId']), (True, 'redo in b_d', None))
        self.assertNotIn('plannedNodes', batch)
        self.assertEqual(withdrawn['revision'], ledger['revision'] + 1)
        written = self.json_of('bulk', 'link', path, 'b_c', '--withdraw', '--out', self.root / 'ledger-w.json')
        self.assertEqual((written['batch']['withdrawn'], written['batch']['proposalId']), (True, None))
        self.assertEqual(self.error_of('bulk', 'link', path, 'b_c', '--proposal', 'prop_rw_wc', '--reason', 'x')['code'],
                         'INVALID_ARGUMENT')
        status = ledger_status(withdrawn, self.index, summary=True)
        self.assertEqual(status['progress'], before['progress'])
        self.assertEqual(status['batches'][1]['state'], 'withdrawn')
        result = inflight_batches(withdrawn, self.index)
        self.assertEqual([b['batchId'] for b in result['batches']], ['b_d'])
        self.assertEqual(result['withdrawn'], [{'batchId': 'b_c', 'withdrawnAt': batch['withdrawnAt'], 'reason': 'redo in b_d'}])
        self.assertNotIn('contested', result['batches'][0])  # a withdrawn batch never owns a Node
        self.assertTrue(any(note.startswith('withdrawn names') for note in result['notes']))
        _, brief = make_batch(withdrawn, self.index, paths=['src/user/**'], batch_id='b_u')
        self.assertEqual(brief['inflightWithdrawn'][0]['batchId'], 'b_c')
        self.assertTrue(any(note.startswith('inflightWithdrawn names') for note in brief['notes']))

        # Refusals: twice, unknown, and once applied.
        with self.assertRaises(BulkInputError) as caught:
            withdraw_batch(withdrawn, 'b_c')
        self.assertEqual(caught.exception.code, 'BATCH_WITHDRAWN')
        with self.assertRaises(BulkInputError) as caught:
            withdraw_batch(withdrawn, 'b_zz')
        self.assertEqual(caught.exception.code, 'UNKNOWN_BATCH')
        with self.assertRaises(BulkInputError) as caught:
            withdraw_batch(withdrawn, 'b_a')
        self.assertEqual(caught.exception.code, 'BATCH_APPLIED')

        # Withdrawal is final: the batch is never reinstated; a new batch takes its sections and its Proposal.
        self.assertEqual(batch['retiredProposalIds'], ['prop_rw_wc'])
        with self.assertRaises(BulkInputError) as caught:
            link_batch(withdrawn, 'b_c', 'prop_rw_wc', proposal=draft('prop_rw_wc', 'Shared'))
        self.assertEqual(caught.exception.code, 'BATCH_WITHDRAWN')
        self.assertIn('inspan bulk batch', str(caught.exception))
        again, _ = make_batch(withdrawn, self.index, paths=['src/cart/cart.ts'], batch_id='b_c2', allow_rebatch=True)
        again = link_batch(again, 'b_c2', 'prop_rw_wc', proposal=draft('prop_rw_wc', 'Shared'))
        self.assertEqual([b['batchId'] for b in inflight_batches(again, self.index)['batches']], ['b_d', 'b_c2'])

    def test_withdraw_and_unlink_check_the_project_passed_with_project(self):
        """A ledger whose stored project is a copy elsewhere: --project decides whether the batch is applied."""
        import shutil
        store = Path(self.ledger['project'])
        shutil.copytree(store, self.root / 'elsewhere' / store.name)  # the project before b_a applies
        ledger, _ = self.applied_first()
        moved = deepcopy(ledger)
        moved['project'] = str(self.root / 'elsewhere' / store.name)  # no ChangeSet of b_a there
        for call in (lambda **kw: withdraw_batch(moved, 'b_a', **kw), lambda **kw: link_batch(moved, 'b_a', None, **kw)):
            with self.assertRaises(BulkInputError) as caught:
                call(project=self.app)
            self.assertEqual(caught.exception.code, 'BATCH_APPLIED')
        self.assertEqual(withdraw_batch(moved, 'b_a')['batches'][0]['withdrawn'], True)  # the stored path sees nothing
        args = parser().parse_args(['bulk', 'link', 'l.json', 'b_a', '--withdraw', '--project', 'app'])
        self.assertEqual(args.ledger_project, Path('app'))

    def test_withdrawn_batch_frees_sections_only_it_held(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/user/**'], batch_id='b_u')
        ledger = withdraw_batch(ledger, 'b_u')
        status = ledger_status(ledger, self.index, summary=True)
        self.assertEqual((status['progress']['batched'], status['warnings']), (0, []))
        ledger, _ = make_batch(ledger, self.index, paths=['src/user/**'], batch_id='b_u2')  # no --allow-rebatch needed
        self.assertEqual(ledger_status(ledger, self.index, summary=True)['progress']['batched'],
                         len(ledger['batches'][1]['sectionIds']))
        with self.assertRaises(BulkInputError) as caught:
            link_batch(ledger, 'b_u', None)
        self.assertEqual(caught.exception.code, 'NOT_LINKED')

    def test_decision_after_batch_clears_once_the_batch_is_withdrawn_or_fully_decided(self):
        ledger, _ = self.applied_first()
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/**'], batch_id='b_d', allow_rebatch=True)
        ledger = link_batch(ledger, 'b_d', 'prop_rw_dd2', proposal=draft('prop_rw_dd2', 'Rework'))
        sections = ledger['batches'][1]['sectionIds']
        total = [s for s in sections if s not in ledger['batches'][0]['sectionIds']]
        decided = decide_many(ledger, self.index, total, 'reference', reason='helper', actor='test')
        codes = lambda led: [w['code'] for w in ledger_status(led, self.index, summary=True)['warnings']]
        self.assertIn('decision_after_batch', codes(decided))
        withdrawn = withdraw_batch(decided, 'b_d')
        status = ledger_status(withdrawn, self.index, summary=True)
        self.assertEqual(status['warnings'], [])  # neither decision_after_batch nor section_in_several_batches
        self.assertEqual(status['decidedAfterBatch'], [])  # the decided section was held only by the withdrawn batch
        self.assertEqual(status['progress']['reference'], len(total))

        # An unlinked batch whose every section is decided after it: the decisions are the record, no warning.
        unlinked = link_batch(ledger, 'b_d', None)
        unlinked = decide_many(unlinked, self.index, sections, 'excluded', reason='not design', actor='test')
        status = ledger_status(unlinked, self.index, summary=True)
        self.assertNotIn('decision_after_batch', [w['code'] for w in status['warnings']])
        self.assertEqual(sorted(status['decidedAfterBatch']), sorted(sections))
        self.assertEqual(inflight_batches(unlinked, self.index)['count'], 0)
        # Linked, the same decisions still warn (the draft may be applied) and name the way out.
        linked = decide_many(ledger, self.index, sections, 'excluded', reason='not design', actor='test')
        warning = next(w for w in ledger_status(linked, self.index, summary=True)['warnings']
                       if w['code'] == 'decision_after_batch')
        self.assertIn('--withdraw', warning['message'])

    def rollback(self, change_id):
        rolled, approval = self.root / f'{change_id}.rb.json', self.root / f'{change_id}.rb-ok.json'
        request = self.json_of('--project', self.app, 'rollback', change_id, '--reason', 'r', '--out', rolled)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-09T10:00:00Z'}))
        self.json_of('--project', self.app, 'apply', rolled, '--approval', approval)

    def waiting_pair(self):
        """b_c owns 'Order flow' (cart.ts); b_d (user/**) plans 'ORDER  flow' and waits for it."""
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_c')
        ledger, _ = make_batch(ledger, self.index, paths=['src/user/**'], batch_id='b_d')
        owner = draft('prop_rw2_own', 'Order flow')
        ledger = link_batch(ledger, 'b_c', 'prop_rw2_own', proposal=owner)
        ledger = link_batch(ledger, 'b_d', 'prop_rw2_wait', proposal=draft('prop_rw2_wait', 'ORDER  flow'))
        return ledger, owner

    def test_the_waiting_batch_finds_the_owners_node_with_its_own_batch_excluded(self):
        """Review: `bulk inflight --batch <mine>` dropped the caller's batch before alreadyCreated, so the batch told
        to wait saw nothing once the owner applied."""
        ledger, owner = self.waiting_pair()
        mine = inflight_batches(ledger, self.index, exclude='b_d')['mine']
        self.assertEqual((mine['batchId'], mine['inFlight'], mine['contested'][0]['owner']), ('b_d', True, 'b_c'))
        self.apply(owner)
        node_id = ledger_status(ledger, self.index, summary=True)['batches'][0]['nodeIds'][0]
        path = self.save('ledger.json', ledger)
        for args in ((), ('--path', 'src/cart/**')):  # a --path filter that hides the own batch does not hide mine
            result = self.json_of('bulk', 'inflight', path, '--index', self.save('index.json', self.index),
                                  '--batch', 'b_d', *args)
            self.assertEqual((result['count'], result['batches']), (0, []))
            mine = result['mine']
            self.assertNotIn('contested', mine)
            self.assertEqual([(x['title'], x['nodeId'], x['batchId']) for x in mine['alreadyCreated']],
                             [('ORDER  flow', node_id, 'b_c')])
            self.assertTrue(any(note.startswith('mine is your own batch') for note in result['notes']))
            self.assertTrue(any(note.startswith('alreadyCreated') for note in result['notes']))
        self.assertEqual(inflight_batches(ledger, self.index, exclude='b_c')['mine'],
                         {'batchId': 'b_c', 'inFlight': False, 'state': 'reflected'})
        withdrawn = withdraw_batch(ledger, 'b_d')
        self.assertEqual(inflight_batches(withdrawn, self.index, exclude='b_d')['mine']['state'], 'withdrawn')
        self.assertNotIn('mine', inflight_batches(ledger, self.index))

    def test_a_withdrawn_batch_is_never_reinstated_behind_a_siblings_back(self):
        """Review: relinking a withdrawn batch reinstated it with its old revision (decisions made meanwhile hid it)
        and without the already-batched check (a replacement batch silently lost ownership)."""
        ledger, _ = self.waiting_pair()
        ledger = withdraw_batch(ledger, 'b_c')
        sections = ledger['batches'][0]['sectionIds']
        decided = decide_many(ledger, self.index, sections, 'deferred', reason='later', actor='test')
        for target in (ledger, decided):
            with self.assertRaises(BulkInputError) as caught:
                link_batch(target, 'b_c', 'prop_rw2_own', proposal=draft('prop_rw2_own', 'Order flow'))
            self.assertEqual(caught.exception.code, 'BATCH_WITHDRAWN')
        # The way back is a new batch, which runs the usual checks.
        with self.assertRaises(BulkInputError) as caught:
            make_batch(decided, self.index, section_ids=sections, batch_id='b_c2')
        self.assertEqual(caught.exception.code, 'ALREADY_DECIDED')
        replaced, _ = make_batch(ledger, self.index, section_ids=sections, batch_id='b_c2')
        replaced = link_batch(replaced, 'b_c2', 'prop_rw2_new', proposal=draft('prop_rw2_new', 'Order flow'))
        with self.assertRaises(BulkInputError) as caught:
            link_batch(replaced, 'b_c', 'prop_rw2_own', proposal=draft('prop_rw2_own', 'Order flow'))
        self.assertEqual(caught.exception.code, 'BATCH_WITHDRAWN')
        mine = inflight_batches(replaced, self.index, exclude='b_c2')['mine']
        self.assertEqual(mine['contested'][0]['owner'], 'b_d')  # b_c2 came after b_d
        self.assertNotIn('section_in_several_batches',
                         [w['code'] for w in ledger_status(replaced, self.index, summary=True)['warnings']])

    def test_a_dropped_proposal_applied_anyway_is_tied_back_to_its_batch(self):
        """Review: withdraw (and unlink) erased the proposalId, so a draft applied afterwards left the sections pending
        with no warning and its Node attributed to no batch."""
        ledger, owner = self.waiting_pair()
        ledger = withdraw_batch(ledger, 'b_c')
        self.apply(owner)  # a parallel agent still held the draft
        status = ledger_status(ledger, self.index, summary=True)
        warning = next(w for w in status['warnings'] if w['code'] == 'retired_proposal_applied')
        change_id = warning['changeSetId']
        self.assertEqual((warning['batchId'], warning['proposalId']), ('b_c', 'prop_rw2_own'))
        self.assertIn('inspan bulk batch', warning['message'])
        self.assertEqual(status['batches'][0]['retiredApplied'], [{'proposalId': 'prop_rw2_own', 'changeSetId': change_id}])
        result = inflight_batches(ledger, self.index)
        self.assertEqual(result['withdrawn'][0]['retiredApplied'][0]['changeSetId'], change_id)
        self.assertEqual(result['batches'][0]['alreadyCreated'][0]['batchId'], 'b_c')
        self.assertTrue(any(note.startswith('retiredApplied') for note in result['notes']))
        _, brief = make_batch(ledger, self.index, paths=['src/cart/total.ts'], batch_id='b_e')  # the brief schema accepts it
        self.assertEqual(brief['inflightWithdrawn'][0]['retiredApplied'][0]['proposalId'], 'prop_rw2_own')
        # The remedy: a new batch over its sections linked to the applied Proposal counts them as reflected.
        fixed, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_c2')
        fixed = link_batch(fixed, 'b_c2', 'prop_rw2_own')
        status = ledger_status(fixed, self.index, summary=True)
        self.assertEqual((status['progress']['reflected'], status['warnings']), (1, []))

        # The same holds for an unlinked draft: link it again to the same batch.
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/user/**'], batch_id='b_u')
        proposal = draft('prop_rw2_un', 'User login')
        ledger = link_batch(link_batch(ledger, 'b_u', 'prop_rw2_un', proposal=proposal), 'b_u', None)
        self.assertEqual(ledger['batches'][0]['retiredProposalIds'], ['prop_rw2_un'])
        self.apply(proposal)
        warning = next(w for w in ledger_status(ledger, self.index, summary=True)['warnings']
                       if w['code'] == 'retired_proposal_applied')
        self.assertIn('inspan bulk link <ledger> b_u --proposal prop_rw2_un', warning['message'])
        self.assertEqual(inflight_batches(ledger, self.index)['batches'][0]['retiredApplied'][0]['proposalId'], 'prop_rw2_un')
        relinked = link_batch(ledger, 'b_u', 'prop_rw2_un')
        self.assertNotIn('retiredProposalIds', relinked['batches'][0])
        self.assertEqual(ledger_status(relinked, self.index, summary=True)['warnings'], [])

    def test_a_rolled_back_batch_can_be_withdrawn(self):
        ledger, _ = self.applied_first()
        change_id = ledger_status(ledger, self.index, summary=True)['batches'][0]['changeSetId']
        self.rollback(change_id)
        status = ledger_status(ledger, self.index, summary=True)
        self.assertEqual(([w['code'] for w in status['warnings']], status['progress']['batched']), (['batch_not_live'], 1))
        withdrawn = withdraw_batch(ledger, 'b_a')
        status = ledger_status(withdrawn, self.index, summary=True)
        self.assertEqual((status['warnings'], status['progress']['batched'], status['batches'][0]['state']),
                         ([], 0, 'withdrawn'))
        self.assertEqual(withdrawn['batches'][0]['retiredProposalIds'], ['prop_rw_a'])

    def test_withdrawn_needs_withdrawn_at_in_the_ledger_schema(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/user/**'], batch_id='b_u')
        broken = deepcopy(ledger)
        broken['batches'][0]['withdrawn'] = True
        for call in (lambda: inflight_batches(broken, self.index), lambda: ledger_status(broken, self.index, summary=True)):
            with self.assertRaises(BulkInputError) as caught:
                call()
            self.assertEqual(caught.exception.code, 'INVALID_LEDGER')
        orphan_reason = deepcopy(ledger)
        orphan_reason['batches'][0]['withdrawReason'] = 'x'
        with self.assertRaises(BulkInputError):
            inflight_batches(orphan_reason, self.index)

    def test_withdraw_wording_says_what_happens_to_batched_sections(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/user/**'], batch_id='b_u')
        result = inflight_batches(withdraw_batch(ledger, 'b_u'), self.index)
        note = next(note for note in result['notes'] if note.startswith('withdrawn names'))
        self.assertIn('a section only they held is pending again', note)
        self.assertNotIn('progress is unchanged', ' '.join(result['notes']))
        link = next(action for action in parser()._subparsers._group_actions[0].choices['bulk']._subparsers
                    ._group_actions[0].choices['link']._actions if '--withdraw' in action.option_strings)
        self.assertIn('batched back to pending', link.help)
        self.assertNotIn('progress is unchanged', link.help)

    def renamed(self):
        old = self.app / 'src/cart/cart.ts'
        (self.app / 'src/cart/basket.ts').write_bytes(old.read_bytes())
        old.unlink()
        return inventory_index(scan_inventory(self.app))

    def test_inflight_refuses_an_index_the_ledger_was_not_made_for(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_x')
        with self.assertRaises(BulkInputError) as caught:
            inflight_batches(ledger, self.renamed())
        self.assertEqual(caught.exception.code, 'INDEX_MISMATCH')

    def test_sections_dropped_by_rebase_keep_a_linked_batch_listed(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_x')
        ledger = link_batch(ledger, 'b_x', 'prop_rw_xx', proposal=draft('prop_rw_xx', 'Cart checkout'))
        ledger, _ = make_batch(ledger, self.index, paths=['src/cart/cart.ts'], batch_id='b_y', allow_rebatch=True)
        dropped = ledger['batches'][0]['sectionIds']
        new_index = self.renamed()
        rebased = rebase_ledger(ledger, self.index, new_index)
        self.assertEqual(rebased['droppedSectionIds'], dropped)
        result = inflight_batches(rebased['ledger'], new_index, paths=['src/user/**'])
        item = result['batches'][0]
        self.assertEqual((item['batchId'], item['sections'], item['fileCount'], item['missingSectionIds']),
                         ('b_x', 1, 0, dropped))
        self.assertEqual(result['orphaned'], [{'batchId': 'b_y', 'missingSectionIds': dropped}])
        _, brief = make_batch(rebased['ledger'], new_index, paths=['src/user/**'], batch_id='b_u')
        self.assertEqual(([b['batchId'] for b in brief['inflight']], brief['inflightOrphaned'][0]['batchId']), (['b_x'], 'b_y'))
        self.assertTrue(any(note.startswith('inflight[].missingSectionIds') for note in brief['notes']))


if __name__ == '__main__':
    unittest.main()
