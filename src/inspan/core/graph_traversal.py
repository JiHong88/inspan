"""Iterative graph traversal shared by structural validation and compilation.

Callers retain their ordering and cycle policy. Traversal uses heap storage so
a long, otherwise valid dependency chain cannot exhaust Python's call stack.
"""
from collections import defaultdict


def confirmed_dependencies(edges):
    adjacency = defaultdict(list)
    for edge in edges:
        if edge['status'] == 'confirmed' and edge['type'] != 'related_to':
            adjacency[edge['from']].append(edge['to'])
    return adjacency


def cycle_trails(adjacency, roots):
    """Yield (DFS trail including back edge, cycle start offset), in input order.

Only a back edge to the active path forms a cycle. An edge to a completed
branch may be a shared dependency and must not be rejected as a cycle.
"""
    finished = set()
    for root in roots:
        if root in finished:
            continue
        path = [root]
        active = {root: 0}
        stack = [iter(adjacency.get(root, ()))]
        while stack:
            target = next(stack[-1], None)
            if target is None:
                finished.add(path[-1])
                del active[path.pop()]
                stack.pop()
            elif target in active:
                yield path + [target], active[target]
            elif target not in finished:
                active[target] = len(path)
                path.append(target)
                stack.append(iter(adjacency.get(target, ())))
