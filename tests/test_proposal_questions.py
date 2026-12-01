"""Nonblocking questions remain inspectable on written Nodes after a Proposal is applied."""
import _paths  # noqa: F401
import unittest
from copy import deepcopy
from inspan.core.proposal_questions import unkept_questions


class ProposalQuestionTests(unittest.TestCase):
    def test_only_nonblocking_questions_need_wellformed_linked_records(self):
        proposal = {'proposalId': 'prop_question', 'questions': [
            {'id': 'q_one', 'blocking': False}, {'id': 'q_two', 'blocking': True}]}
        node = {'content': {'x-inferred': [{'id': 'qi_one', 'status': 'open', 'blocking': False,
                 'guess': 'One', 'question': 'Which?', 'source': {'kind': 'proposal', 'ref': 'prop_question#q_one'}}]}}
        self.assertEqual(unkept_questions(proposal, []), ['q_one'])
        self.assertEqual(unkept_questions(proposal, [node]), [])
        wrong = deepcopy(node); wrong['content']['x-inferred'][0]['source']['ref'] = 'prop_other#q_one'
        self.assertEqual(unkept_questions(proposal, [wrong]), ['q_one'])
        malformed = deepcopy(node); del malformed['content']['x-inferred'][0]['guess']
        self.assertEqual(unkept_questions(proposal, [malformed]), ['q_one'])

    def test_resolved_record_also_keeps_question(self):
        proposal = {'proposalId': 'prop_question', 'questions': [{'id': 'q_one', 'blocking': False}]}
        node = {'content': {'x-inferred': [{'id': 'qi_one', 'status': 'resolved', 'blocking': False,
                 'guess': 'One', 'question': 'Which?', 'source': {'kind': 'proposal', 'ref': 'prop_question#q_one'},
                 'resolution': {'text': 'One', 'sources': ['person:owner']}}]}}
        self.assertEqual(unkept_questions(proposal, {'n_one': node}), [])
