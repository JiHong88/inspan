"""Read a selected View's current design evidence for any host AI role.

Nodes own the text, Views select it. Neither grants authority or creates Edges.
No project settings, prompt copies, automatic selection, or model writes.
"""
from copy import deepcopy
from ..core.inferred_record import standing
import json
import re

from ..core.conflict_record import bounded as bounded_conflicts, notice_entries
from ..core.query import ModelQuery
from ..core.model_store import document_hash, project_access, read_snapshot
from ..core.validate import validate_documents


def get_agent_context(project, view_id, max_chars=5000):
    """Return bounded JSON evidence from one validated, locked store snapshot.

    max_chars measures json.dumps(result, ensure_ascii=False), as Node context
    does. Whole Node bodies may be omitted; reference/version metadata may not, and neither may `conflicts` (the
    open conflict records that name a selected Node: conflict_record.notice_entries, present only when there are any;
    conflict_record.bounded cuts their texts, then their entries to counts, naming the step in `conflictsCut`).
    The hash identifies the selected View and referenced Nodes, not approval,
    the whole project, graph completeness, or an assessment of their meaning.
    """
    if not isinstance(view_id, str) or not re.fullmatch(r'v_[A-Za-z0-9_-]{3,64}', view_id):
        raise ValueError('view_id must be a valid View ID')
    if type(max_chars) is not int or max_chars < 1:
        raise ValueError('max_chars must be a positive integer')
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        errors, _ = validate_documents(snapshot)
        if errors:
            raise ValueError('Invalid model; inspect inspan validate before reading agent context: ' + errors[0])
        query = ModelQuery.from_snapshot(snapshot)
        view = deepcopy(query.get_view(view_id))
        # Preserve section order and repeat appearances, but read each body once.
        ids = list(dict.fromkeys(nid for section in view['sections'] for nid in section['nodeIds']))
        nodes = [query.get_node(nid) for nid in ids]
        active = [n for n in nodes if n['lifecycle'] != 'deprecated']
        result = {
            'kind': 'agent_context', 'view': view,
            'contextHash': document_hash({'view': view, 'nodes': nodes}),
            'nodes': [{**{key: deepcopy(value) for key, value in n.items() if key != 'content'},
                       'hash': document_hash(n)} for n in nodes],
            'content': {}, 'omittedContentIds': [n['id'] for n in active],
            'draftNodeIds': [n['id'] for n in active if standing(n) == 'draft'],
            'estimateNodeIds': [n['id'] for n in active if standing(n) == 'estimate'],
            'excludedDeprecatedNodeIds': [n['id'] for n in nodes if n['lifecycle'] == 'deprecated'],
        }
        # Open conflict records are required metadata: they stay when a Node body is omitted, cut to counts if they
        # must be (conflictsCut) rather than failing the read.
        result = bounded_conflicts(result, notice_entries(query.nodes, ids), max_chars)
        if len(json.dumps(result, ensure_ascii=False)) > max_chars:
            raise ValueError('max_chars too small for required View and Node metadata')
        for node in active:
            candidate = deepcopy(result)
            candidate['content'][node['id']] = deepcopy(node['content'])
            candidate['omittedContentIds'].remove(node['id'])
            if len(json.dumps(candidate, ensure_ascii=False)) <= max_chars:
                result = candidate
        return result
