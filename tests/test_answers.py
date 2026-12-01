"""Answer assembly is deterministic, bounded and cannot bypass human-owned annotations."""
import _paths  # noqa: F401
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from inspan.core.answers import AnswerError, answer_template, assemble, check_items
from inspan.core.resources import bundled_validator, schema_messages
from inspan.cli.answers import check_evidence_refs
from inspan.intake.intake import start_interview, add_question, answer_question


def node(node_id='n_answer', count=1):
    return {'id': node_id, 'revision': 3, 'lifecycle': 'draft', 'content': {'x-inferred': [
        {'id': f'qi_{i}', 'status': 'open', 'blocking': False, 'guess': 'Seven calendar days',
         'question': 'Which days?'} for i in range(count)]}}


def entries(nodes):
    rows, items = {}, []
    for n in nodes.values():
        for index, question in enumerate(n['content']['x-inferred']):
            key = f'{len(items) + 1:016x}'
            rows[key] = ('estimates', {'kind': 'inferred_question', 'itemKey': key, 'nodeId': n['id'],
                                     'questionId': question['id'], 'ownerHuman': False})
            items.append({'itemKey': key, 'text': 'Seven business days', 'reason': 'The committed source specifies business days',
                          'evidence': [{'reference': 'src/rule.py@abcdef0', 'description': 'Counts business days'}]})
    return rows, items


class AnswersTests(unittest.TestCase):
    def test_groups_updates_deterministically_and_preserves_inputs(self):
        nodes = {'n_answer': node(count=3)}
        rows, items = entries(nodes)
        before = deepcopy((nodes, rows, items))
        result = assemble(rows, items, nodes, decider='ai', ai='ai:test')
        self.assertEqual(result, assemble(rows, items, nodes, decider='ai', ai='ai:test'))
        self.assertEqual((nodes, rows, items), before)
        self.assertEqual(result['counts']['aiDecisions'], 3)
        operations = result['proposal']['operations']
        self.assertEqual(len(operations), 1)
        self.assertEqual(operations[0]['expectedRevision'], 3)
        self.assertEqual(len(operations[0]['changes']), 6)
        self.assertEqual(schema_messages(bundled_validator('proposal.schema.json'), result['proposal']), [])

    def test_group_limit_keeps_node_together_and_never_starves_large_first_group(self):
        nodes = {f'n_node{i}': node(f'n_node{i}', count=count) for i, count in enumerate((3, 2, 1))}
        rows, items = entries(nodes)
        result = assemble(rows, items, nodes, decider='person', ai=None, max_answers=4)
        self.assertEqual(result['counts']['answers'], 3)
        self.assertEqual(len(result['remaining']), 3)
        result = assemble(rows, items, nodes, decider='person', ai=None, max_answers=2)
        self.assertEqual(result['counts']['answers'], 2)
        self.assertEqual(len(result['remaining']), 4)

    def test_placeholder_is_reported_before_reading_schema_error(self):
        row = {'itemKey': '1' * 16, 'state': 'open'}
        with self.assertRaises(AnswerError) as caught:
            check_items({'items': [answer_template('conflicts', row)]})
        self.assertEqual(caught.exception.code, 'ANSWER_PLACEHOLDER')
        self.assertTrue(caught.exception.problems)

    def test_human_only_and_annotation_bypasses_are_refused(self):
        nodes = {'n_answer': node()}; rows, items = entries(nodes)
        for change, code in [({'op': 'add', 'path': '/content/x-important', 'value': True}, 'ANSWER_HUMAN_ONLY'),
                              ({'op': 'replace', 'path': '/content', 'value': {}}, 'ANSWER_INVALID'),
                              ({'op': 'add', 'path': '/content/x-inferred/0/resolution', 'value': {}}, 'ANSWER_INVALID')]:
            with self.subTest(change=change):
                supplied = deepcopy(items); supplied[0]['changes'] = [change]
                with self.assertRaises(AnswerError) as caught:
                    assemble(rows, supplied, nodes, decider='ai', ai='ai:test')
                self.assertEqual(caught.exception.code, code)
        rows[items[0]['itemKey']][1]['ownerHuman'] = True
        with self.assertRaises(AnswerError) as caught:
            assemble(rows, items, nodes, decider='person', ai=None)
        self.assertEqual(caught.exception.code, 'ANSWER_HUMAN_ONLY')

    def test_move_ledger_question_records_stable_source_without_ai_decision(self):
        key = '1' * 16; nodes = {'n_answer': node(count=0)}
        rows = {key: ('questions', {'state': 'carried', 'proposalId': 'prop_original', 'questionId': 'q_old',
                                  'batchId': 'b_01', 'batchNodeIds': ['n_answer'], 'text': 'Which days?', 'blocking': False})}
        item = {'itemKey': key, 'action': 'move', 'nodeId': 'n_answer', 'guess': 'Calendar days', 'reason': 'Keep the question'}
        result = assemble(rows, [item], nodes, decider='ai', ai='ai:test')
        entry = result['proposal']['operations'][0]['changes'][0]['value']
        self.assertEqual(entry['source']['ref'], 'prop_original#q_old')
        self.assertEqual(entry['status'], 'open')
        self.assertNotIn('aiDecisions', result['proposal'])
        self.assertEqual(result['counts']['moved'], 1)

    def test_all_missing_rows_are_a_noop(self):
        nodes = {'n_answer': node()}; rows, items = entries(nodes)
        result = assemble({}, items, nodes, decider='person', ai=None)
        self.assertIsNone(result['proposal'])
        self.assertEqual(result['skipped'][0]['reason'], 'not_open')

    def test_extra_operation_collision_and_relink_fail_before_proposal(self):
        nodes = {'n_answer': node()}; rows, items = entries(nodes)
        items[0]['operations'] = [{'opId': 'op_extra', 'action': 'delete_node', 'nodeId': 'n_answer'}]
        with self.assertRaises(AnswerError) as caught:
            assemble(rows, items, nodes, decider='person', ai=None)
        self.assertEqual(caught.exception.code, 'ANSWER_OPERATION_CONFLICT')
        rows[items[0]['itemKey']] = ('questions', {'state': 'open', 'batchId': 'b_one'})
        with self.assertRaises(AnswerError) as caught:
            assemble(rows, items, nodes, decider='person', ai=None)
        self.assertEqual(caught.exception.code, 'ANSWER_VIA_RELINK')

    def test_evidence_latest_answer_and_path_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            brief = add_question(start_interview(prompt='App'), {'prompt': 'Days?', 'why': 'Choose a window',
                    'mode': 'single', 'blocking': True, 'options': [
                    {'id': 'one', 'label': 'One', 'consequence': 'One day'},
                    {'id': 'two', 'label': 'Two', 'consequence': 'Two days'}]})
            qid = brief['questions'][0]['id']
            brief = answer_question(brief, qid, choices=['one'], actor='human')
            path = root / 'brief.json'; path.write_text(json.dumps(brief))
            ref = f'intake:brief.json#{qid}'
            self.assertEqual(check_evidence_refs(root, [ref]), [])
            brief = answer_question(brief, qid, choices=['two'], actor='ai:test', via='ai_decision', reason='Evidence',
                                    evidence=[{'reference': 'spec', 'description': 'two'}])
            path.write_text(json.dumps(brief))
            self.assertEqual(check_evidence_refs(root, [ref])[0]['code'], 'EVIDENCE_UNVERIFIABLE')
            self.assertEqual(check_evidence_refs(root, ['../outside.py@abcdef0'])[0]['code'], 'EVIDENCE_UNVERIFIABLE')


if __name__ == '__main__':
    unittest.main()
