"""Model questions share the answers route without turning advisory estimates into merge blockers."""
import _paths  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import unittest

from inspan.report.open_items import (CATEGORY_ROUTES, CATEGORIES, ROUTE_OF, _answer_categories,
                                      _append_model_questions, answer_rows, digest, gate, item_key,
                                      fold_cited_questions, open_items_text)
from test_draft_age import node
from test_open_items_questions import report_of


def question(blocking=False, owner=None):
    row = {'id': 'qi_example', 'status': 'open', 'blocking': blocking, 'guess': 'Refunds allow thirty days',
           'question': 'How long is the refund window?', 'source': {'kind': 'proposal', 'ref': 'scan:sf_example'}}
    if owner:
        row['owner'] = owner
    return row


def query(blocking=False, owner=None):
    value = node(content={'x-inferred': [question(blocking, owner)]})
    return SimpleNamespace(nodes={value['id']: value}, config={'approval': {'defaultMode': 'balanced'}}, edges={}, artifacts={})


class ModelQuestionTests(unittest.TestCase):
    def test_nonblocking_estimate_is_an_answer_with_stable_identity(self):
        rows = answer_rows(query(), 'ai', None)
        self.assertEqual(len(rows), 1)
        category, row = next(iter(rows.values()))
        self.assertEqual((category, row['owner'], row['route'], row['decideVia']), ('estimates', 'ai', 'answers', 'answers'))
        self.assertEqual(row['answerTemplate']['itemKey'], row['itemKey'])
        original = item_key(category, row)
        row['answerTemplate']['text'] = 'A filled-in answer'
        row['next'] = 'another presentation'
        self.assertEqual(item_key(category, row), original)

    def test_owner_human_is_never_ai_decidable(self):
        _, row = next(iter(answer_rows(query(owner='human'), 'ai', None).values()))
        self.assertEqual(row['owner'], 'human')
        self.assertNotIn('aiDecision', row)

    def test_model_question_keeps_unreadable_ledger_not_checked_and_still_fails(self):
        q = query(blocking=True)
        categories = _answer_categories(q, {'status': 'unreadable', 'reason': 'LEDGER_UNREADABLE', 'message': 'missing'}, None)
        fold_cited_questions(categories, None)
        _append_model_questions(categories, q, None)
        categories['questions']['items'][0]['owner'] = 'human'
        report = report_of(categories)
        self.assertEqual(gate(report, ['questions'])['status'], 'failed')
        for name, category in report['categories'].items():
            if name != 'questions':
                category['status'] = 'off'
        self.assertIn('How long is the refund window?', open_items_text(report))

    def test_model_estimate_does_not_fail_questions(self):
        q = query()
        categories = _answer_categories(q, None, None)
        for category in categories.values():
            for row in category['items']:
                row['owner'] = 'human'
        self.assertEqual(gate(report_of(categories), ['questions'])['status'], 'passed')
        self.assertEqual(gate(report_of(categories), ['estimates'])['status'], 'failed')


class CategoryRouteTests(unittest.TestCase):
    def test_routes_are_fixed(self):
        self.assertEqual(CATEGORY_ROUTES, {
            'answers': ('questions', 'estimates', 'conflicts', 'drafts'),
            'ai_decidable': ('unreviewed', 'stale', 'edges', 'deferred', 'pending'),
            'work': ('code', 'lag', 'docs', 'implementation', 'coverage', 'tests', 'rules', 'unguarded', 'scan'),
            'human_only': ('important', 'edits', 'decisions', 'migration'),
        })

    def test_every_category_has_exactly_one_route(self):
        names = [name for group in CATEGORY_ROUTES.values() for name in group]
        self.assertEqual(set(names), set(CATEGORIES))
        self.assertEqual(len(names), len(set(names)))
