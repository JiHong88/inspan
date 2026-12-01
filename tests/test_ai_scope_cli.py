"""Explicit full AI approval scope across CLI, answers, audit and source decisions."""
import _paths  # noqa: F401
import argparse
from copy import deepcopy
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from test_ai_decides import AiDecidesJourney, AI, WHY
from test_answers import entries, node
from inspan.cli import apply as cli_apply, audit as cli_audit, loop_mode
from inspan.cli.main import parser
from inspan.core.ai_decisions import decision_feed, project_ai_scope, record_ack
from inspan.core.answers import AnswerError, assemble
from inspan.core.apply_engine import ApplyError
from inspan.core.bulk_input import (BulkInputError, build_index, classify_by_rules, classify_files,
                                    replay_classification, scan_folder)
from inspan.core import migration, migration_audit
from inspan.core.model_store import read_snapshot
from inspan.core.query import ModelQuery
from inspan.intake.ledger_records import decide_many, ledger_init

EVIDENCE = [{'reference': 'design/policy.md', 'description': 'The isolated fixture states the decision basis'}]


class FullScopeCLI(AiDecidesJourney):
    def scope(self, value='all', state='on'):
        args = argparse.Namespace(setting='ai-decides', loop_mode=state, scope=value,
                                  max_open=None, destructive=None)
        with patch.object(cli_apply, 'interactive', return_value=True), \
             patch.object(cli_apply, 'ask_approver', return_value='test-only-human'), \
             patch.object(cli_apply, 'confirm_interactively'), patch('sys.stderr', io.StringIO()):
            return loop_mode.run_loop_mode(args, self.store)

    def protected_rule(self):
        op = self.node('protected', 'L1', 'business_rule', 'Rounding', description='Round down',
                       parameters=[{'name': 'rounding', 'value': 'floor'}],
                       **{'x-important': [{'path': '/content/parameters/0/value', 'value': 'floor',
                                         'why': 'Keep rounding stable'}]})
        key = self.created(op)['tmp:protected']
        return key, {'opId': 'op_round', 'action': 'update_node', 'nodeId': key, 'expectedRevision': 1,
                     'basis': 'user_explicit', 'reason': 'Round using the reviewed policy',
                     'changes': [{'op': 'replace', 'path': '/content/parameters/0/value', 'value': 'ceil'}]}

    def test_scope_option_only_on_and_never_activates_without_terminal(self):
        before = read_snapshot(self.store)
        self.assertEqual(self.error('config', 'ai-decides', 'on', '--scope', 'all'), 'NON_INTERACTIVE_APPROVAL')
        for args in [('config', '--scope', 'all'), ('config', 'ai-decides', 'status', '--scope', 'all'),
                     ('config', 'ai-decides', 'off', '--scope', 'all'), ('config', 'loop-mode', 'on', '--scope', 'all')]:
            with self.subTest(args=args):
                self.execute(*args, code=2)
        self.assertEqual(read_snapshot(self.store), before)

    def test_activation_atomic_plain_on_retains_all_and_off_clears_scope(self):
        revision = ModelQuery(self.store).config['revision']
        result = self.scope()
        self.assertEqual((result['effective'], result['effectiveScope']), ('ai', 'all'))
        self.assertEqual(ModelQuery(self.store).config['revision'], revision + 1)
        self.assertEqual(self.scope(None)['status'], 'unchanged')
        self.assertEqual(project_ai_scope(self.store), 'all')
        summary = json.loads(self.execute('config', '--summary').stdout)['approval']
        self.assertEqual((summary['scope'], summary['effectiveScope']), ('all', 'all'))
        self.scope('standard')
        self.assertEqual(project_ai_scope(self.store), 'standard')
        self.scope()
        self.scope(None, state='off')
        self.assertNotIn('aiScope', ModelQuery(self.store).config['approval'])

    def test_important_pending_routes_to_ai_then_applies_with_explicit_scope(self):
        key, operation = self.protected_rule()
        self.scope()
        proposal = self.proposal(operation)
        first = self.change_args(proposal, code=cli_apply.CHANGE_APPROVAL)
        self.assertTrue(first['aiDecidable'])
        self.assertNotIn('personArgv', first)
        self.assertNotIn('importantKept', first)
        self.assertEqual(first['blockedOn'], ['ai_decision'])
        text = self.execute('change', proposal, '--replace', code=cli_apply.CHANGE_APPROVAL).stdout
        self.assertIn('AI decision mode: an AI may decide', text)
        context = self.execute('context').stdout
        self.assertIn('important values require an explicit AI approval under full scope', context)
        self.assertNotIn("important values change only on the person's yes", context)
        applied = self.change_args(proposal, '--replace', '--ai-decide', AI, *WHY)
        record = json.loads(Path(applied['files']['approval']).read_text())
        self.assertEqual((record['scope'], record['approvedVia'], record['approvedBy']), ('all', 'ai_decision', AI))
        self.assertEqual(ModelQuery(self.store).nodes[key]['content']['parameters'][0]['value'], 'ceil')

    def test_standard_scope_still_refuses_important_approval(self):
        _, operation = self.protected_rule()
        self.scope('standard')
        stopped = self.change_args(self.proposal(operation), '--ai-decide', AI, *WHY, code=cli_apply.CHANGE_APPROVAL)
        self.assertFalse(stopped['aiDecidable'])
        self.assertIn('personArgv', stopped)

    def test_outside_edit_routes_to_ai_repair_only_while_scope_is_trusted_all(self):
        from inspan.report.open_items import open_items
        self.scope()
        path = self.store / next(path for path, raw in read_snapshot(self.store).items()
                                 if path.endswith('.json') and json.loads(raw).get('id') == self.term)
        changed = json.loads(path.read_text())
        changed['title'] = 'Changed outside Core'
        path.write_text(json.dumps(changed))
        [row] = open_items(self.store)['categories']['edits']['items']
        self.assertEqual((row['owner'], row['decideVia']), ('ai', 'repair'))
        self.assertEqual(row['prepareArgv'][:3], ['inspan', 'repair', row['path']])
        self.assertIn('--out', row['prepareArgv'])
        self.assertIn('--ai', row['decideArgv'])
        self.assertIn('repair', row['next'])
        # A hand-edited config is never authority to delegate the repair.
        config_path = self.store / 'config.json'
        config = json.loads(config_path.read_text())
        config['project']['name'] = 'Unjournaled config'
        config_path.write_text(json.dumps(config))
        report = open_items(self.store)
        self.assertEqual(report['aiScope'], 'standard')
        self.assertTrue(all(item['owner'] == 'human' for item in report['categories']['edits']['items']))

    def test_owned_question_cli_answer_applies_as_ai_under_all(self):
        from inspan.code.scanner import scan_inventory
        from inspan.report.open_items import open_items
        op = self.node('owned', 'L1', 'glossary', 'Window', description='Seven calendar days',
                       **{'x-inferred': [{'id': 'qi_window', 'status': 'open', 'blocking': False, 'owner': 'human',
                                         'guess': 'Calendar days', 'question': 'Which days?'}]})
        node_id = self.created(op)['tmp:owned']
        self.scope()
        row = next(item for item in open_items(self.store)['categories']['estimates']['items']
                   if item['nodeId'] == node_id)
        self.assertEqual(row['owner'], 'ai')
        (self.directory / 'app.py').write_text('def window_days():\n    return 7\n')
        inventory = scan_inventory(self.directory)
        fact = next(f for f in inventory['facts'] if f['path'] == 'app.py')
        scan = self.save('inventory.json', inventory)
        supplied = self.save('owned.answers.json', {'items': [{'itemKey': row['itemKey'], 'text': 'Business days',
            'reason': 'The implementation and policy use business days',
            'evidence': [{'reference': 'scan:' + fact['id'], 'description': 'Inspected the current window function'}]}]})
        output = self.directory / 'owned.proposal.json'
        self.execute('answers', supplied, '--ai', AI, '--no-ledger', '--inventory', scan, '--out', output)
        applied = self.change_args(output, '--inventory', scan, '--ai-decide', AI, *WHY)
        self.assertEqual(applied['status'], 'applied')
        answer = ModelQuery(self.store).nodes[node_id]['content']['x-inferred'][0]
        self.assertEqual((answer['status'], answer['resolution']['decidedBy']), ('resolved', AI))

    def source_catalog(self):
        folder = self.directory / 'input'
        folder.mkdir()
        (folder / 'legacy.md').write_text('# Legacy\nObsolete requirements.\n')
        return scan_folder(folder)

    def test_source_exclusion_requires_trusted_all_and_records_reason_evidence(self):
        catalog = self.source_catalog()
        ids = [item['id'] for item in catalog['files']]
        self.scope('standard')
        args = dict(actor=AI, via='ai_decision', evidence=EVIDENCE, project=self.store)
        with self.assertRaises(BulkInputError):
            classify_files(catalog, ids, 'exclude', note='Superseded source', **args)
        self.scope()
        result = classify_files(catalog, ids, 'exclude', note='Superseded source', **args)
        self.assertEqual(result['files'][0]['scope'], 'all')
        self.assertEqual(result['files'][0]['via'], 'ai_decision')
        rules = classify_by_rules(catalog, ['**/*.md=exclude'], reason='Superseded source', **args)
        self.assertEqual(rules['rules'][0]['reason'], 'Superseded source')
        self.scope('standard')
        with self.assertRaises(BulkInputError):
            replay_classification(catalog, result, actor='human', project=self.store)

    def test_ledger_excluded_records_ai_scope_and_mode_off_refuses(self):
        catalog = self.source_catalog()
        catalog = classify_files(catalog, [f['id'] for f in catalog['files']], 'design', actor='test-only-human')
        index = build_index(catalog)
        ledger = ledger_init(index, self.store)
        sections = [section['id'] for section in index['sections'] if section['leaf']]
        args = dict(reason='Superseded requirements', actor=AI, via='ai_decision', evidence=EVIDENCE)
        with self.assertRaises(BulkInputError):
            decide_many(ledger, index, sections, 'excluded', **args)
        self.scope()
        decision = decide_many(ledger, index, sections, 'excluded', **args)['decisions'][0]
        self.assertEqual((decision['scope'], decision['actor'], decision['via']), ('all', AI, 'ai_decision'))
        self.scope(None, state='off')
        with self.assertRaises(BulkInputError):
            decide_many(ledger, index, sections, 'excluded', **args)

    def test_audit_ai_records_never_claim_human_terminal(self):
        op = self.node('scan', 'L6', 'feature_specification', 'Checkout', description='Submit an order')
        op['sourceRefs'] = ['skeleton:outside']
        node_id = self.created(op)['tmp:scan']
        settings = {'legacyRoots': ['legacy/'], 'gate': deepcopy(migration.DEFAULT_GATE)}
        with patch('inspan.core.migration.effective', return_value=settings):
            self.scope('standard')
            with self.assertRaises(ApplyError):
                migration_audit.start(self.store, 'sample', ai=AI, reason='Inspect sample', evidence=EVIDENCE, expect=[node_id])
            self.scope()
            # Parser and CLI handler share the fixture's synthetic migration setting.
            def audit_cli(*args):
                parsed = parser().parse_args(['--project', str(self.store), 'audit', *args])
                with patch.object(cli_apply, 'interactive', return_value=False):
                    result, status = cli_audit.run(parsed)
                self.assertEqual(status, 0)
                return result
            start = audit_cli('start', '--seed', 'sample', '--ai', AI, *WHY)
            self.assertEqual(start['status'], 'started')
            recorded = audit_cli('record', node_id, '--verdict', 'pass', '--ai', AI, *WHY)
            record = recorded['record']
            self.assertEqual((record['recordedVia'], record['recordedBy'], record['scope']), ('ai_decision', AI, 'all'))
            self.assertEqual(migration_audit.records(self.store)[0]['scope'], 'all')
            feed = decision_feed(self.store)
            self.assertEqual({row['decisionId'] for row in feed['items'] if row['kind'] == 'audit'},
                             {start['audit']['id'], record['id']})
            ack = record_ack(self.store, record['id'], by='test-only-human', via='interactive_tty')
            self.assertEqual(ack['status'], 'acknowledged')


class FullScopeAnswerAssembly(unittest.TestCase):
    def test_owned_question_uses_ai_resolution_without_claiming_human_evidence(self):
        nodes = {'n_answer': node()}
        rows, items = entries(nodes)
        rows[items[0]['itemKey']][1]['ownerHuman'] = True
        with self.assertRaises(AnswerError):
            assemble(rows, items, nodes, decider='ai', ai=AI)
        built = assemble(rows, items, nodes, decider='ai', ai=AI, ai_scope='all')
        self.assertEqual(built['proposal']['aiDecisions'][0]['decidedBy'], AI)
        self.assertNotEqual(built['proposal']['operations'][0]['basis'], 'user_explicit')


if __name__ == '__main__':
    unittest.main()
