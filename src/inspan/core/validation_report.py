"""The validation report an Apply journals.

Rows name only the live Nodes this transaction wrote (`listed: written`), or every live Node
when the ChangeSet has a Config operation (`listed: all`), because a Config change can move
every Node's content contract. `coverage` counts every live Node by content contract from the
same validator pass, so the report still says what the whole final model was checked against
without naming Nodes it did not touch. Unchanged Nodes' rows live in the report that wrote them.
"""
from copy import deepcopy

from .resources import SCHEMA_VERSION
from .model_store import decode_json, document_hash


def written_node_ids(updates):
    """IDs of the Node files this transaction writes (deleted ones excluded)."""
    return {decode_json(raw)['id'] for path, raw in updates.items()
            if raw is not None and path.startswith('model/nodes/')}


def build_report(final_query, content_validator, updates, *, config_changed, transaction_id, change_set_id,
                 checked_at, scope, review_node_ids, warnings):
    listed = set(final_query.nodes) if config_changed else written_node_ids(updates)
    rows, groups = [], {}
    checked = final_query.partition.content  # the results of the check that built final_query, when it ran one
    for node_id, node in sorted(final_query.nodes.items()):
        result = checked[node_id] if node_id in checked else content_validator.validate(node)[0]
        group = groups.setdefault(document_hash(result), dict(deepcopy(result), nodeCount=0))
        group['nodeCount'] += 1
        if node_id in listed:
            rows.append({'nodeId': node_id, 'revision': node['revision'], 'structural': 'passed',
                         'semantic': 'unverified', 'contentValidation': result})
    return {
        'schemaVersion': SCHEMA_VERSION, 'transactionId': transaction_id, 'changeSetId': change_set_id,
        'checkedAt': checked_at, 'scope': dict(scope), 'nodes': rows,
        'coverage': {'listed': 'all' if config_changed else 'written', 'liveNodes': len(final_query.nodes),
                     'contentValidation': [groups[key] for key in sorted(groups)]},
        'reviewNodeIds': sorted(review_node_ids), 'warnings': list(warnings),
    }
