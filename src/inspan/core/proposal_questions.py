"""Check that nonblocking Proposal questions survive on the Nodes a Proposal writes."""
from .inferred_record import read_inferred


def unkept_questions(proposal, written_nodes):
    """Return nonblocking question IDs without a well-formed, source-linked Node record."""
    nodes = written_nodes.values() if isinstance(written_nodes, dict) else written_nodes
    kept = {record['source']['ref'] for node in nodes for record in read_inferred(node)
            if record['state'] in ('open', 'resolved') and isinstance(record.get('source'), dict)
            and record['source'].get('kind') == 'proposal'}
    return [question['id'] for question in proposal.get('questions', [])
            if question.get('blocking') is False
            and f"{proposal.get('proposalId')}#{question['id']}" not in kept]


def unkept_question_messages(proposal, question_ids):
    """Actionable diagnostics; the compiler chooses warning versus refusal by decider."""
    return [f'QUESTION_NOT_KEPT: {question_id}: preserve this nonblocking question on a written Node as '
            f'content.x-inferred with source {{kind: proposal, ref: {proposal.get("proposalId")}#{question_id}}}'
            for question_id in question_ids]
