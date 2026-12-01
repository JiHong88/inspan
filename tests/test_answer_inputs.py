"""Working inputs preserve AI attribution and cannot silently drop carried questions."""
import _paths  # noqa: F401
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from inspan.core.bulk_input import BulkInputError, build_index, classify_by_rules, classify_files, scan_folder, replay_classification
from inspan.core.project import init_project
from inspan.core.resources import bundled_validator, schema_messages
from inspan.code.scanner import scan_inventory, inventory_index
from inspan.intake.ledger_records import (ledger_init, make_batch, decide_many, link_batch, question_drops,
                                         uncarried_decisions, proposal_plan)
from inspan.intake.ledger_sources import question_state, open_questions
from inspan.intake.ledger_core import question_refs, expected_change_set_id, counted_units

EVIDENCE = [{'reference': 'src/app.py@abcdef0', 'description': 'This is a reference utility'}]


class AnswerInputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(); self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.app = self.root / 'app'; self.app.mkdir(); init_project(self.app)
        source = self.root / 'inputs'; source.mkdir()
        (source / 'spec.md').write_text('# Specification\n\n## First\nfirst source\n\n## Second\nsecond source\n')
        self.catalog = scan_folder(source)
        self.index = build_index(classify_by_rules(self.catalog, ['**=design'], actor='human'))
        self.ledger = ledger_init(self.index, self.app)
        self.sections = list(counted_units(self.index))

    def test_ai_exclusion_refused_and_attribution_survives_replay(self):
        file_id = self.catalog['files'][0]['id']
        for callback in (lambda: classify_by_rules(self.catalog, ['**=exclude'], actor='ai:test', via='ai_decision', evidence=EVIDENCE),
                         lambda: classify_files(self.catalog, [file_id], 'exclude', actor='ai:test', via='ai_decision', evidence=EVIDENCE)):
            with self.assertRaises(BulkInputError) as caught:
                callback()
            self.assertEqual(caught.exception.code, 'AI_NOT_DECIDABLE')
        classified = classify_by_rules(self.catalog, ['**=design'], actor='ai:test', via='ai_decision', evidence=EVIDENCE)
        replayed = replay_classification(self.catalog, classified, actor='person')
        self.assertEqual(replayed['files'][0]['via'], 'ai_decision')
        self.assertEqual(replayed['files'][0]['actor'], 'ai:test')
        self.assertEqual(replayed['rules'][0]['evidence'], EVIDENCE)

    def test_next_batch_carries_ai_ledger_decisions_and_link_requires_record(self):
        ledger = decide_many(self.ledger, self.index, self.sections[:1], 'reference', actor='ai:test',
                             reason='Reference utility', via='ai_decision', evidence=EVIDENCE)
        self.assertEqual(uncarried_decisions(ledger)[0]['ledgerRevision'], 2)
        ledger, brief = make_batch(ledger, self.index, section_ids=self.sections[1:2], batch_id='b_answer')
        self.assertEqual(ledger['batches'][0]['carries'], [2])
        self.assertEqual(brief['aiDecisionsToCarry'][0]['decidedBy'], 'ai:test')
        self.assertEqual(uncarried_decisions(ledger), [])
        proposal = {'proposalId': 'prop_answer', 'questions': [], 'operations': []}
        with self.assertRaises(BulkInputError) as caught:
            link_batch(ledger, 'b_answer', 'prop_answer', proposal=proposal, decider='ai')
        self.assertEqual(caught.exception.code, 'LEDGER_DECISION_UNCARRIED')
        proposal['aiDecisions'] = [{'kind': 'ledger', 'batchId': 'b_answer', 'ledgerRevision': 2}]
        linked = link_batch(ledger, 'b_answer', 'prop_answer', proposal=proposal, decider='ai')
        self.assertEqual(linked['batches'][0]['proposalId'], 'prop_answer')

    def test_relink_keeps_question_annotation_or_requires_decision(self):
        ledger, _ = make_batch(self.ledger, self.index, section_ids=self.sections[:1], batch_id='b_answer')
        proposal = {'proposalId': 'prop_answer', 'questions': [{'id': 'q_one', 'text': 'Which window?', 'blocking': False}], 'operations': []}
        ledger = link_batch(ledger, 'b_answer', 'prop_answer', proposal=proposal)
        proposal['questions'] = []
        with self.assertRaises(BulkInputError) as caught:
            link_batch(ledger, 'b_answer', 'prop_answer', proposal=proposal, decider='ai')
        self.assertEqual(caught.exception.code, 'QUESTION_DROPPED_UNANSWERED')
        proposal['operations'] = [{'action': 'create_node', 'node': {'content': {'x-inferred': [
            {'source': {'kind': 'proposal', 'ref': 'prop_answer#q_one'}}]}}}]
        self.assertEqual(question_drops(ledger['batches'][0], proposal)['kept'], ['q_one'])
        link_batch(ledger, 'b_answer', 'prop_answer', proposal=proposal, decider='ai')

    def test_applied_question_states_and_batch_targets(self):
        ledger, _ = make_batch(self.ledger, self.index, section_ids=self.sections[:1], batch_id='b_answer')
        proposal = {'proposalId': 'prop_answer', 'questions': [{'id': 'q_one', 'text': 'Which window?', 'blocking': False}], 'operations': []}
        ledger = link_batch(ledger, 'b_answer', 'prop_answer', proposal=proposal)
        change_id = expected_change_set_id('prop_answer')
        changes = {change_id: {'id': change_id, 'status': 'applied', 'operations': [
            {'id': 'op_create', 'action': 'create', 'entity': 'node', 'targetId': 'n_answer'}]}}
        with patch('inspan.intake.ledger_core.project_records', return_value=(changes, {})):
            rows = open_questions(ledger, self.index)
        self.assertEqual(rows[0]['batchNodeIds'], ['n_answer'])
        for kept, expected in [('open', 'moved'), ('resolved', 'answered')]:
            self.assertEqual(question_state('reflected', False, kept), expected)
            nodes = {'n_answer': {'questionRefs': {'prop_answer#q_one': kept}}}
            with patch('inspan.intake.ledger_core.project_records', return_value=(changes, nodes)):
                self.assertEqual(open_questions(ledger, self.index), [])
        self.assertEqual(question_refs({'n_one': {'questionRefs': {'ref': 'resolved'}},
                                        'n_two': {'questionRefs': {'ref': 'open'}}}), {'ref': 'open'})

    def test_scan_ledger_requires_skeleton_or_explicit_optout(self):
        (self.app / 'app.py').write_text('def main():\n    return 1\n')
        index = inventory_index(scan_inventory(self.app))
        with self.assertRaises(BulkInputError) as caught:
            ledger_init(index, self.app)
        self.assertEqual(caught.exception.code, 'SKELETON_REQUIRED')
        ledger = ledger_init(index, self.app, no_skeleton=True)
        self.assertTrue(ledger['noSkeleton'])
        self.assertEqual(schema_messages(bundled_validator('bulk-input.schema.json', 'ledger'), ledger), [])
        with self.assertRaises(BulkInputError):
            ledger_init(self.index, self.app, no_skeleton=True)

    def test_planned_node_keeps_slot_and_basis(self):
        created, _ = proposal_plan({'operations': [{'opId': 'op_make', 'tempId': 'tmp_one', 'action': 'create_node',
             'node': {'title': 'Window'}, 'basis': 'inferred', 'sourceRefs': ['skeleton:sl_window']}]})
        self.assertEqual(created[0]['slot'], 'sl_window')
        self.assertEqual(created[0]['basis'], 'inferred')


    def test_batch_excerpt_retains_applied_slot_fills_from_compact_records(self):
        from test_skeleton import skeleton_nodes
        from inspan.core.skeleton import read_skeleton
        nodes = skeleton_nodes()
        domain = nodes['n_orders']['content']['x-skeleton']
        domain['modules'] = ['**']
        domain['plan'][0]['modules'] = ['**']
        nodes['n_fill'] = {'id': 'n_fill', 'key': 'ARC-001', 'title': 'Order', 'layer': 'L4',
                           'lifecycle': 'draft', 'content': {'x-slot': 'sl_order'}}
        skeleton = read_skeleton(nodes)
        summaries = {key: {'key': n['key'], 'title': n['title'], 'layer': n['layer'], 'status': n['lifecycle'],
                           'slot': n['content'].get('x-slot'), 'questionRefs': {}} for key, n in nodes.items()}
        with patch('inspan.intake.ledger_core.project_skeleton', return_value=skeleton), \
                patch('inspan.intake.ledger_core.project_records', return_value=({}, summaries)):
            ledger, brief = make_batch(self.ledger, self.index, section_ids=self.sections[:1])
        self.assertEqual(ledger['batches'][0]['skeletonHash'], skeleton.hash)
        plan = next(item for item in brief['skeleton']['plan'] if item['slot'] == 'sl_order')
        self.assertEqual([item['nodeId'] for item in plan['filled']], ['n_fill'])
        self.assertEqual(schema_messages(bundled_validator('bulk-input.schema.json', 'brief'), brief), [])
