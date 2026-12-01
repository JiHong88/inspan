"""Deferred review (config approval.deferReview, `init --preset loop`): a request the policy would stop for a person's
approval is applied at once and waits in the review queue (core.change_review), unless a block applies.

Journeys run the real CLI on temporary application directories (PresetJourney); the terminal-only steps
(`config loop-mode on|off`, a TTY accept) run in process with the terminal prompts patched.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import argparse
import io
import json
import unittest
import unittest.mock

from test_init_preset import GREENFIELD, PresetJourney
from inspan.cli import apply as cli_apply
from inspan.cli import loop_mode as cli_loop_mode
from inspan.cli.common import CLIError
from inspan.cli.main import main as cli_main
from inspan.core import approval as core_approval
from inspan.core.apply_engine import ApplyError, apply_changeset
from inspan.core.change_review import deferred_queue, record_change_review
from inspan.core.model_store import decode_json, encode_json, read_snapshot
from inspan.core.project import INIT_PRESETS, MANAGED_GATE, init_project
from inspan.core.query import ModelQuery
from inspan.gui import deferred as gui_deferred
from inspan.gui.api import GuiContext
from inspan.gui.pending import pending_payload
from inspan.gui.server import make_server


def requirement(**extra):
    """An approval requirement the policy requires (Balanced, one layer), as approval_requirement builds it."""
    return {'required': True, 'effectiveMode': 'balanced', 'layerModes': {'L1': 'balanced'}, 'riskFlags': [],
            'requiredBy': [{'rule': 'balanced_review', 'message': 'review'}], **extra}


NODE_OP = [{'entity': 'node', 'action': 'create'}]


class DeferralRuleTests(unittest.TestCase):
    """core.approval.deferral: deferred, or blocked and why, in DEFER_BLOCKS order."""

    config = {'approval': {'defaultMode': 'balanced', 'deferReview': {'maxOpen': 2}}}

    def decide(self, required=None, operations=NODE_OP, types=('node.create',), open_count=0, config=None):
        return core_approval.deferral(config or self.config, required or requirement(), operations, types, open_count)

    def test_a_balanced_request_is_deferred(self):
        self.assertEqual(self.decide(), {'status': 'deferred'})

    def test_nothing_without_defer_review_or_without_a_requirement(self):
        self.assertIsNone(self.decide(config={'approval': {'defaultMode': 'balanced'}}))
        self.assertIsNone(self.decide(required=requirement(required=False)))

    def test_each_block(self):
        cases = {
            'strict_mode': dict(required=requirement(layerModes={'L0': 'strict', 'L1': 'balanced'})),
            'operation_review': dict(required=requirement(operationReview={'matched': ['node.delete'], 'contextComplete': True})),
            'external_deploy': dict(required=requirement(riskFlags=['external_deploy'])),
            'schema_migration': dict(required=requirement(riskFlags=['schema_migration'])),
            'repair': dict(operations=[{'entity': 'node', 'action': 'repair'}]),
            'config_change': dict(operations=[{'entity': 'config', 'action': 'update'}]),
            'restructuring': dict(types=('node.split',)),
            'queue_full': dict(open_count=2),
        }
        for block, kwargs in cases.items():
            with self.subTest(block=block):
                self.assertEqual(self.decide(**kwargs), {'status': 'blocked', 'blockedBy': [block]})
        # Unclassified operations, an incomplete operation context and an always-explicit request are not deferred.
        self.assertEqual(self.decide(types=None)['blockedBy'], ['restructuring'])
        self.assertEqual(self.decide(required=requirement(
            operationReview={'matched': [], 'contextComplete': False}))['blockedBy'], ['operation_review'])
        self.assertEqual(self.decide(required=requirement(alwaysExplicit=True))['blockedBy'], ['repair'])

    def test_destructive_defers_unless_blocked_and_blocks_keep_their_order(self):
        destructive = requirement(riskFlags=['destructive_change'])
        self.assertEqual(self.decide(required=destructive), {'status': 'deferred'})
        block = {'approval': {'defaultMode': 'balanced', 'deferReview': {'maxOpen': 2, 'destructive': 'block'}}}
        self.assertEqual(self.decide(required=destructive, config=block, open_count=5),
                         {'status': 'blocked', 'blockedBy': ['destructive_change', 'queue_full']})
        self.assertEqual(tuple(core_approval.DEFER_BLOCKS)[-3:], ('queue_full', 'owner_human', 'last_verifies'))

    def test_closed_human_and_approval_block_sets(self):
        from inspan.core.ai_decisions import HUMAN_ONLY
        self.assertEqual(HUMAN_ONLY, (
            'important_change', 'config_change', 'repair', 'erasure', 'restructuring_proposal',
            'skeleton_change', 'audit', 'decisions_ack', 'owner_human_release', 'ledger_excluded', 'last_verifies'))
        self.assertEqual(core_approval.DEFER_BLOCKS, (
            'strict_mode', 'operation_review', 'external_deploy', 'schema_migration', 'destructive_change',
            'weakens_rule', 'important_change', 'skeleton_change', 'repair', 'config_change', 'restructuring',
            'queue_full', 'owner_human', 'last_verifies'))
        self.assertEqual(core_approval.NOT_DECIDABLE, (
            'config_change', 'repair', 'always_explicit', 'external_deploy', 'schema_migration', 'important_change',
            'incomplete_classification', 'erasure', 'skeleton_change', 'human_terminal', 'owner_human', 'last_verifies'))

    def test_turning_deferred_review_on_or_wider_weakens_approval(self):
        base = {'defaultMode': 'balanced'}

        def weakens(before, after):
            return core_approval.weakens_approval({'approval': {**base, **before}}, {'approval': {**base, **after}})
        on = {'deferReview': {'maxOpen': 25}}
        self.assertTrue(weakens({}, on))
        self.assertFalse(weakens(on, {}))
        self.assertTrue(weakens(on, {'deferReview': {'maxOpen': 26}}))
        self.assertTrue(weakens({'deferReview': {}}, {'deferReview': {'maxOpen': 26}}), 'a left-out maxOpen is 25')
        self.assertFalse(weakens(on, {'deferReview': {'maxOpen': 5}}))
        self.assertTrue(weakens({'deferReview': {'destructive': 'block'}}, {'deferReview': {}}))
        self.assertFalse(weakens({'deferReview': {}}, {'deferReview': {'destructive': 'block'}}))
        self.assertFalse(weakens({}, {}))


class LoopJourney(PresetJourney):
    preset = 'loop'

    def setUp(self):
        super().setUp()
        # Core init: the CLI's `init --preset loop` asks for a person's terminal (LoopInitTests).
        init_project(self.directory, preset=self.preset)
        self.term = self.created(self.node('term', 'L1', 'glossary', 'Task'))['tmp:term']
        self.proposals = 0

    def change(self, *operations, code=0):
        """`inspan change --format json` of one Proposal under design/; returns the result."""
        self.proposals += 1
        (self.directory / 'design').mkdir(exist_ok=True)
        path = self.save(f'design/c{self.proposals}.proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_loop_change_{self.proposals}',
            'status': 'ready', 'summary': f'Synthetic loop change {self.proposals}', 'questions': [],
            'operations': list(operations)})
        return json.loads(self.execute('change', path, '--format', 'json', code=code).stdout)

    def deferred_link(self, title='Export tasks', code=0):
        """A new L6 feature with a confirmed link to the L1 term: Balanced review, deferred under the loop preset."""
        temp = 'feat' + str(self.proposals + 1)
        return self.change(self.node(temp, 'L6', 'feature_specification', title), self.link('tmp:' + temp, self.term),
                           code=code)

    def review(self, *args, code=0):
        return json.loads(self.execute('change-review', *args, code=code).stdout)

    def set_defer_review(self, value):
        """Write approval.deferReview into config.json of the temporary project (a fixture shortcut, not a change)."""
        path = self.store / 'config.json'
        config = decode_json(path.read_bytes())
        config['approval']['deferReview'] = value
        path.write_bytes(encode_json(config))


class LoopInitTests(PresetJourney):
    def test_init_preset_loop_needs_the_persons_terminal(self):
        refused = self.execute('init', '--preset', 'loop', code=2)
        error = json.loads(refused.stderr)['error']
        self.assertEqual(error['code'], 'NON_INTERACTIVE_APPROVAL')
        self.assertIn('inspan init . --preset loop', error['message'])
        self.assertFalse(self.store.exists())
        with unittest.mock.patch.object(cli_apply, 'interactive', return_value=True), \
                unittest.mock.patch('sys.stdout', io.StringIO()):
            self.assertEqual(cli_main(['init', str(self.directory), '--preset', 'loop']), 0)
        self.assertEqual(ModelQuery(self.store).config['approval']['deferReview'], {'maxOpen': 25, 'destructive': 'block'})


class LoopPresetTests(LoopJourney):
    def test_the_preset_is_greenfield_plus_deferred_review(self):
        self.assertEqual(INIT_PRESETS['loop'], {**GREENFIELD, 'deferReview': {'maxOpen': 25, 'destructive': 'block'},
                                                'keyScheme': 'hashed', 'ai': {'adapter': 'auto', 'writeWait': 15},
                                                **{key: INIT_PRESETS['greenfield'][key] for key in ('implementation', 'gitignore')}})
        config = ModelQuery(self.store).config
        self.assertEqual(config['approval']['deferReview'], {'maxOpen': 25, 'destructive': 'block'})
        self.assertEqual((config['keyScheme'], config['ai']), ('hashed', {'adapter': 'auto', 'writeWait': 15}))
        self.assertEqual(config['approval']['layerModes'], GREENFIELD['layerModes'])

    def test_a_deferred_change_applies_exits_0_and_waits_in_the_queue(self):
        result = self.deferred_link()
        requirement = result['approvalRequirement']
        self.assertEqual((result['status'], requirement['required'], requirement['deferral']), ('applied', False, {'status': 'deferred'}))
        self.assertEqual([rule['reason'] for rule in requirement['requiredBy']], ['confirmed_relationship'])
        review = result['deferredReview']
        self.assertEqual((review['status'], review['open'], review['maxOpen']), ('deferred', 1, 25))
        self.assertTrue(review['reasons'])
        change_id = result['changeSetId']
        [entry] = [item for item in json.loads(self.execute('log').stdout)['items'] if item['changeSetId'] == change_id]
        self.assertEqual(entry['approval'], {'status': 'deferred'})
        self.assertEqual(entry['review']['state'], 'open')
        queue = self.review('list')
        self.assertEqual((queue['open'], [item['changeSetId'] for item in queue['items']]), (1, [change_id]))
        self.assertEqual(queue['items'][0]['rollback']['state'], 'available')
        # A change that needs no approval is not deferred: no review, no queue entry.
        plain = self.change(self.node('solo', 'L6', 'feature_specification', 'Print tasks'))
        self.assertNotIn('deferral', plain['approvalRequirement'])
        self.assertNotIn('deferredReview', plain)
        self.assertEqual(self.review('list')['open'], 1)

    def test_accept_closes_it_once_and_a_non_tty_accept_is_refused(self):
        change_id = self.deferred_link()['changeSetId']
        refused = self.execute('change-review', 'accept', change_id, '--by', 'reviewer', code=2)
        self.assertEqual(json.loads(refused.stderr)['error']['code'], 'NON_INTERACTIVE_REVIEW')
        accepted = self.review('accept', change_id, '--by', 'test-only-synthetic-human', '--non-interactive')
        self.assertEqual((accepted['status'], accepted['open']), ('accepted', 0))
        [record] = accepted['records']
        self.assertEqual((record['changeSetId'], record['reviewedVia'], record['decision']),
                         (change_id, 'non_interactive', 'accepted'))
        self.assertTrue((self.store / 'change-reviews' / change_id / (record['id'] + '.json')).is_file())
        again = self.execute('change-review', 'accept', change_id, '--by', 'x', '--non-interactive', code=2)
        self.assertEqual(json.loads(again.stderr)['error']['code'], 'ALREADY_REVIEWED')
        self.assertEqual(self.review('show', change_id)['review']['state'], 'accepted')
        self.assertEqual(self.review('list')['items'], [])
        self.assertEqual([item['changeSetId'] for item in self.review('list', '--all')['items']], [change_id])

    def test_a_change_that_was_not_deferred_cannot_be_accepted(self):
        plain = self.change(self.node('solo', 'L6', 'feature_specification', 'Print tasks'))['changeSetId']
        with self.assertRaises(ApplyError) as raised:
            record_change_review(self.store, [plain], by='x', via='non_interactive')
        self.assertEqual(raised.exception.code, 'NOT_DEFERRED')
        with self.assertRaises(ApplyError) as raised:
            record_change_review(self.store, ['chg_' + '0' * 32], by='x', via='non_interactive')
        self.assertEqual(raised.exception.code, 'UNKNOWN_CHANGESET')

    def test_a_tty_accept_asks_yes_and_the_count(self):
        from inspan.cli import history as cli_history
        change_id = self.deferred_link()['changeSetId']
        args = argparse.Namespace(change_review_command='accept', change_set_ids=[change_id], by='reviewer',
                                  reason=None, non_interactive=False, project=str(self.directory), format='json')
        with unittest.mock.patch.object(cli_apply, 'interactive', return_value=True), \
                unittest.mock.patch('sys.stdin', io.StringIO('yes 2\n')), unittest.mock.patch('sys.stderr', io.StringIO()):
            with self.assertRaises(CLIError) as raised:
                cli_history.run_change_review(args, self.store)
        self.assertEqual(raised.exception.code, 'REVIEW_NOT_CONFIRMED')
        with unittest.mock.patch.object(cli_apply, 'interactive', return_value=True), \
                unittest.mock.patch('sys.stdin', io.StringIO('yes 1\n')), unittest.mock.patch('sys.stderr', io.StringIO()):
            result = cli_history.run_change_review(args, self.store)
        result = result[0] if isinstance(result, tuple) else result
        self.assertEqual(result['records'][0]['reviewedVia'], 'interactive_tty')

    def test_a_strict_layer_still_stops_for_approval_with_why(self):
        result = self.change(self.node('goal', 'L0', 'principle', 'Keep data local'), code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual(result['status'], 'approval_required')
        self.assertEqual(result['approvalRequirement']['deferral'], {'status': 'blocked', 'blockedBy': ['strict_mode']})
        self.assertTrue(any('strict_mode' in note for note in result['notes']))
        self.assertEqual(self.review('list')['open'], 0)

    def test_a_full_queue_blocks_and_a_queue_filled_after_prepare_refuses_the_apply(self):
        self.set_defer_review({'maxOpen': 1})
        # Two links of existing Nodes (no new Node key): prepared side by side while the queue is empty.
        ids = self.created(self.node('aaa', 'L6', 'feature_specification', 'Export tasks'),
                           self.node('bbb', 'L6', 'feature_specification', 'Import tasks'))
        first_path, first, _ = self.prepare(self.link(ids['tmp:aaa'], self.term))
        second_path, second, _ = self.prepare(self.link(ids['tmp:bbb'], self.term))
        for request in (first, second):
            self.assertEqual(request['approvalRequirement']['deferral'], {'status': 'deferred'})
        self.apply(first_path)
        before = read_snapshot(self.store)
        refused = self.execute('apply', second_path, code=2)
        self.assertEqual(json.loads(refused.stderr)['error']['code'], 'PRECONDITION_CONFLICT')
        self.assertEqual(read_snapshot(self.store), before)
        blocked = self.deferred_link('Share tasks', code=cli_apply.CHANGE_APPROVAL)
        self.assertEqual(blocked['approvalRequirement']['deferral']['blockedBy'], ['queue_full'])

    def test_destructive_block_keeps_a_destructive_change_for_approval(self):
        feature = self.created(self.node('feature', 'L6', 'feature_specification', 'Export tasks',
                                         description='Export tasks', limit='At most 1000 rows'))['tmp:feature']
        trim = {'opId': 'op_trim', 'action': 'update_node', 'nodeId': feature, 'expectedRevision': 1,
                'basis': 'user_explicit', 'reason': 'Drop the row limit',
                'changes': [{'op': 'remove', 'path': '/content/limit'}]}
        _, request, _ = self.prepare(trim)  # the preset's destructive block
        self.assertEqual(request['approvalRequirement']['deferral'],
                         {'status': 'blocked', 'blockedBy': ['destructive_change']})
        self.set_defer_review({'maxOpen': 25, 'destructive': 'defer'})
        _, request, _ = self.prepare(trim)
        self.assertEqual(request['approvalRequirement']['deferral'], {'status': 'deferred'})

    def test_destructive_block_keeps_a_changed_rule_for_approval(self):
        rule = self.created(self.node('rule', 'L1', 'business_rule', 'Large orders',
                                      description='Orders above the threshold need a check',
                                      parameters=[{'name': 'threshold', 'value': 120}]))['tmp:rule']
        loosen = {'opId': 'op_loosen', 'action': 'update_node', 'nodeId': rule, 'expectedRevision': 1,
                  'basis': 'user_explicit', 'reason': 'Raise the threshold',
                  'changes': [{'op': 'replace', 'path': '/content/parameters/0/value', 'value': 500}]}
        _, request, _ = self.prepare(loosen)
        self.assertIn('weakens_rule', request['approvalRequirement']['riskFlags'])
        self.assertEqual(request['approvalRequirement']['deferral'], {'status': 'blocked', 'blockedBy': ['weakens_rule']})
        self.set_defer_review({'maxOpen': 25, 'destructive': 'defer'})
        _, request, _ = self.prepare(loosen)
        self.assertEqual(request['approvalRequirement']['deferral'], {'status': 'deferred'})

    def test_a_rollback_is_blocked_by_a_later_write_and_closes_the_item_once_applied(self):
        self.set_defer_review({'maxOpen': 25, 'destructive': 'defer'})  # the destructive trim is deferred
        feature = self.created(self.node('feature', 'L6', 'feature_specification', 'Export tasks',
                                         description='Export tasks', limit='At most 1000 rows'))['tmp:feature']
        deferred = self.change({'opId': 'op_trim', 'action': 'update_node', 'nodeId': feature, 'expectedRevision': 1,
                                'basis': 'user_explicit', 'reason': 'Drop the row limit',
                                'changes': [{'op': 'remove', 'path': '/content/limit'}]})
        change_id = deferred['changeSetId']
        self.assertEqual(deferred['approvalRequirement']['deferral'], {'status': 'deferred'})
        later = self.change({'opId': 'op_desc', 'action': 'update_node', 'nodeId': feature, 'expectedRevision': 2,
                             'basis': 'user_explicit', 'reason': 'Say more',
                             'changes': [{'op': 'replace', 'path': '/content/description', 'value': 'Export all tasks'}]})
        [item] = self.review('list')['items']
        self.assertEqual(item['rollback'], {'state': 'blocked', 'blockedBy': [later['changeSetId']]})
        # Without the later write, the rollback is prepared and, once applied, reverts the deferred change.
        other = self.deferred_link()['changeSetId']
        rollback = self.directory / 'rollback.prepared.json'
        self.execute('rollback', other, '--reason', 'wrong relation', '--out', rollback)
        request = json.loads(rollback.read_text(encoding='utf-8'))
        # Applied without an approval, the rollback (a destructive change) would itself be deferred: the person
        # approves it, as the pending card and `apply --approve` do.
        self.assertEqual(request['approvalRequirement']['deferral'], {'status': 'deferred'})
        applied = self.apply(rollback, request)
        [entry] = [item for item in json.loads(self.execute('log').stdout)['items']
                   if item['changeSetId'] == applied['changeSetId']]
        self.assertEqual(entry['approval']['status'], 'approved')
        self.assertNotIn('review', entry)
        self.assertEqual(self.review('show', other)['review']['state'], 'reverted')
        refused = self.execute('change-review', 'accept', other, '--by', 'x', '--non-interactive', code=2)
        self.assertEqual(json.loads(refused.stderr)['error']['code'], 'ALREADY_REVERTED')
        self.assertEqual([entry['changeSetId'] for entry in self.review('list')['items']], [change_id])

    def test_open_items_names_the_queue_for_a_person(self):
        change_id = self.deferred_link()['changeSetId']
        self.assertNotIn('deferred', MANAGED_GATE.split(','))
        found = self.execute('open-items', '--format', 'json', '--category', 'deferred', '--no-ledger')
        report = json.loads(found.stdout)
        deferred = report['categories']['deferred']
        self.assertEqual([item['changeSetId'] for item in deferred['items']], [change_id])
        self.assertEqual({item['owner'] for item in deferred['items']}, {'human'})
        self.execute('open-items', '--fail-on', 'deferred', '--no-ledger', code=1)
        self.review('accept', change_id, '--by', 'test-only-synthetic-human', '--non-interactive')
        self.execute('open-items', '--fail-on', 'deferred', '--no-ledger')


class NoDeferReviewTests(PresetJourney):
    def test_without_defer_review_a_request_carries_no_deferral(self):
        self.execute('init', '--preset', 'greenfield')
        term = self.created(self.node('term', 'L1', 'glossary', 'Task'))['tmp:term']
        _, request, _ = self.prepare(self.node('feature', 'L6', 'feature_specification', 'Export tasks'),
                                     self.link('tmp:feature', term))
        self.assertTrue(request['approvalRequirement']['required'])
        self.assertNotIn('deferral', request['approvalRequirement'])
        self.assertFalse(deferred_queue(self.store)['enabled'])
        self.assertEqual(json.loads(self.execute('config', 'loop-mode', 'status').stdout)['loopMode'], 'off')


class LoopModeTests(PresetJourney):
    def setUp(self):
        super().setUp()
        self.execute('init', '--preset', 'greenfield')

    def loop(self, state, **options):
        args = argparse.Namespace(loop_mode=state, max_open=options.get('max_open'), destructive=options.get('destructive'))
        with unittest.mock.patch.object(cli_apply, 'interactive', return_value=True), \
                unittest.mock.patch.object(cli_apply, 'ask_approver', return_value='test-only-synthetic-human'), \
                unittest.mock.patch.object(cli_apply, 'confirm_interactively'), \
                unittest.mock.patch('sys.stderr', io.StringIO()):
            return cli_loop_mode.run_loop_mode(args, self.store)

    def test_a_shell_that_is_not_a_terminal_is_refused(self):
        for state in ('on', 'off'):
            refused = self.execute('config', 'loop-mode', state, code=2)
            self.assertEqual(json.loads(refused.stderr)['error']['code'], 'NON_INTERACTIVE_APPROVAL')
        self.assertNotIn('deferReview', ModelQuery(self.store).config['approval'])

    def test_on_and_off_are_approved_changes(self):
        result = self.loop('on')
        self.assertEqual((result['status'], result['loopMode'], result['deferReview']), ('applied', 'on', {'maxOpen': 25, 'destructive': 'block'}))
        prepared = json.loads((self.directory / 'design' / 'loop-mode.prepared.json').read_text(encoding='utf-8'))
        self.assertTrue(prepared['approvalRequirement']['required'])
        self.assertIn('destructive_change', prepared['approvalRequirement']['riskFlags'])
        self.assertEqual(self.loop('on')['status'], 'unchanged')
        self.assertEqual(self.loop('on', max_open=5, destructive='block')['deferReview'], {'maxOpen': 5, 'destructive': 'block'})
        self.assertEqual(self.loop('off')['loopMode'], 'off')
        self.assertNotIn('deferReview', ModelQuery(self.store).config['approval'])
        self.assertEqual(self.loop('off')['status'], 'unchanged')
        with self.assertRaises(ValueError):
            self.loop('status', max_open=3)


class GuiDeferredTests(LoopJourney):
    def test_the_section_accept_and_rollback(self):
        first = self.deferred_link()['changeSetId']
        second = self.deferred_link('Import tasks')['changeSetId']
        ctx = GuiContext(self.store, edit=True)
        block = pending_payload(ctx)['result']['deferred']
        self.assertEqual((block['enabled'], block['open'], block['total']), (True, 2, 2))
        self.assertEqual([item['changeSetId'] for item in block['items']], [first, second])
        self.assertTrue(all(item['reasons'] for item in block['items']))
        accepted = gui_deferred.accept_deferred(ctx, {'changeSetIds': [first], 'reviewedBy': 'test-only-synthetic-human'})
        self.assertEqual(accepted['result']['records'][0]['reviewedVia'], 'gui')
        with self.assertRaises(CLIError):
            gui_deferred.rollback_deferred(ctx, {'changeSetId': second})
        prepared = gui_deferred.rollback_deferred(ctx, {'changeSetId': second, 'reason': 'wrong relation'})['result']
        self.assertEqual(prepared['name'], f'design/rollback-{second[4:12]}.prepared.json')
        pending = pending_payload(ctx)['result']
        self.assertIn(prepared['name'], [item['name'] for item in pending['items']])
        self.assertEqual(gui_deferred.deferred_payload(ctx)['result']['open'], 1)

    def test_the_write_routes_exist_only_on_an_editing_server(self):
        for edit in (True, False):
            server = make_server(self.store, 0, edit=edit)
            self.addCleanup(server.server_close)
            routes = [(method, pattern.pattern) for method, pattern, _ in server.app.table]
            self.assertIn(('GET', '/api/deferred'), routes)
            for path in ('/api/deferred/accept', '/api/deferred/rollback'):
                self.assertEqual(('POST', path) in routes, edit, (edit, path))


if __name__ == '__main__':
    unittest.main()
