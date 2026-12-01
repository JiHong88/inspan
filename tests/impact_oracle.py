"""A per-candidate impact computation, frozen as a test oracle.

It lists, per candidate, the sorted union of its shortest paths over every seed and both graphs
(`viaEdgeIds`). `proposal_compiler.compute_impacts` stores one hop table instead; tests compare
its candidates and routes with this function. Do not change it.
"""


def get_impacts(query, seeds, final_edges, touched, edge_changed_sources):
    """Union original/final dependency reachability; no AI impactHints trusted."""
    by_node = {}
    original_edges = list(query.edges.values())
    known_edges = set(query.edges) | {e['id'] for e in final_edges}
    for node, paths in seeds:
        for edge_set in (original_edges, final_edges):
            if node not in query.nodes:
                continue
            for impact in query.impact(node, paths, edges=edge_set):
                nid = impact['nodeId']
                if nid in touched:
                    continue
                item = by_node.setdefault(nid, {'nodeId': nid, 'viaEdgeIds': set(), 'decision': 'review',
                                                'reason': 'Confirmed dependency may require revalidation'})
                item['viaEdgeIds'].update(eid for eid in impact['viaEdgeIds'] if eid in known_edges)
    for nid in edge_changed_sources:
        if nid in query.nodes and nid not in touched:
            by_node.setdefault(nid, {'nodeId': nid, 'viaEdgeIds': [], 'decision': 'review',
                                     'reason': 'Outgoing dependency relation was changed'})
    for nid in by_node:
        by_node[nid]['viaEdgeIds'] = sorted(by_node[nid]['viaEdgeIds'])
    return [by_node[k] for k in sorted(by_node)]
