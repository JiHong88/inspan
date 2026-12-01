"""The answers command writes one checked Proposal, never mutating the model or overwriting output."""
import _paths  # noqa: F401
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest

from inspan.cli.main import main
from inspan.core.project import init_project
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.apply_engine import prepare_apply, apply_changeset
from inspan.core.model_store import read_snapshot
from inspan.report.open_items import open_items
from inspan.code.scanner import inventory_index, scan_inventory
from inspan.intake.ledger_records import ledger_init
from test_node_deletion import DeletionCase


class AnswersCLITests(unittest.TestCase):
    def test_person_answer_can_be_reviewed_and_output_is_exclusive(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder); init_project(app); store = app / '.inspan'
            proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_question',
                        'status': 'ready', 'summary': 'Capture a window estimate', 'questions': [], 'operations': [
                {'opId': 'op_goal', 'action': 'create_node', 'basis': 'user_explicit', 'reason': 'Keep the question',
                 'tempId': 'tmp:goal', 'node': {'layer': 'L0', 'type': 'goal', 'title': 'Window', 'content': {
                    'description': 'Seven days', 'x-inferred': [{'id': 'qi_days', 'status': 'open', 'blocking': False,
                    'guess': 'Calendar days', 'question': 'Which days?'}]}}}]}
            change, _ = compile_proposal(proposal, store)
            request = prepare_apply(store, change)
            approval = {'status': 'approved', 'requestHash': request['requestHash'], 'approvedBy': 'test-only-person',
                        'approvedAt': '2026-12-01T00:00:00Z', 'approvedVia': 'interactive_tty'}
            apply_changeset(store, request, approval)
            row = open_items(store)['categories']['estimates']['items'][0]
            supplied = app / 'answers.json'; out = app / 'answers.proposal.json'
            supplied.write_text(json.dumps({'items': [{'itemKey': row['itemKey'], 'text': 'Business days',
                'reason': 'The owner confirmed the interpretation', 'evidence': [{'reference': 'person:owner',
                'description': 'The owner said business days'}]}]}))
            (app / 'app.py').write_text('def window_days():\n    return 7\n')
            inventory = scan_inventory(app)
            answer_document = json.loads(supplied.read_text())
            fact_id = next(item['id'] for item in inventory['facts'] if item['path'] == 'app.py')
            answer_document['items'][0]['evidence'].append({'reference': 'scan:' + fact_id,
                                                          'description': 'The current window function was checked'})
            supplied.write_text(json.dumps(answer_document))
            index = inventory_index(inventory)
            ledger = ledger_init(index, store, no_skeleton=True)
            paths = {name: app / (name + '.json') for name in ('inventory', 'index', 'ledger')}
            for name, value in (('inventory', inventory), ('index', index), ('ledger', ledger)):
                paths[name].write_text(json.dumps(value))
            before = read_snapshot(store)
            stdout, stderr = io.StringIO(), io.StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = main(['answers', str(supplied), '--project', str(app), '--out', str(out),
                             *[part for name, path in paths.items() for part in ('--' + name, str(path))]])
            self.assertEqual(code, 0, stderr.getvalue())
            result = json.loads(stdout.getvalue()); self.assertEqual(result['status'], 'written')
            self.assertEqual(result['counts']['answers'], 1)
            self.assertEqual(read_snapshot(store), before)
            self.assertEqual(json.loads(out.read_text())['kind'], 'modeling_proposal')
            self.assertEqual(result['next'], [['inspan', 'change', str(out), '--inventory', str(paths['inventory']),
                                               '--index', str(paths['index']), '--project', str(app)]])
            original = out.read_bytes()
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                code = main(['answers', str(supplied), '--project', str(app), '--no-ledger', '--out', str(out)])
            self.assertEqual(code, 2)
            self.assertEqual(out.read_bytes(), original)

    def test_conflicting_ledger_options_are_invalid_input_without_output(self):
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder); init_project(app)
            supplied, out = app / 'answers.json', app / 'proposal.json'
            supplied.write_text(json.dumps({'items': [{'itemKey': '1' * 16, 'text': 'A checked answer',
                'reason': 'The owner supplied it', 'evidence': [{'reference': 'person:owner', 'description': 'Confirmed'}]}]}))
            for options in (['--index', 'missing.json'], ['--no-ledger', '--ledger', 'missing.json'],
                            ['--no-ledger', '--index', 'missing.json']):
                with self.subTest(options=options):
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with redirect_stdout(stdout), redirect_stderr(stderr):
                        code = main(['answers', str(supplied), '--project', str(app), '--out', str(out), *options])
                    self.assertEqual(code, 2)
                    self.assertEqual(json.loads(stderr.getvalue())['error']['code'], 'INVALID_INPUT')
                    self.assertFalse(out.exists())


class SettleCLITests(DeletionCase):
    def test_next_command_keeps_an_explicit_project_outside_cwd(self):
        supplied, out = self.project.parent / 'settle.json', self.project.parent / 'settle.proposal.json'
        supplied.write_text(json.dumps({'settle': [{'nodeId': self.node, 'revision': 1, 'action': 'promote',
                                                   'reason': 'The documented responsibility is ready for review'}]}))
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = main(['answers', str(supplied), '--project', str(self.project), '--out', str(out)])
        self.assertEqual(code, 0, stderr.getvalue())
        result = json.loads(stdout.getvalue())
        self.assertEqual(result['status'], 'written')
        self.assertEqual(result['next'], [['inspan', 'change', str(out), '--project', str(self.project)]])
