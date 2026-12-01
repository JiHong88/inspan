"""The open items of one piece of work (an `inspan finish` or `inspan fix`) apart from the rest of the project.

A handoff gate that reads the whole project can never pass in a project that started with debt (files never
observed since a scan, suggested Edges from modeling): the work is judged by the items it owns, and the project's
own verdict is reported beside it. Nothing here changes what open-items reports or what `--fail-on` decides.
"""

from .open_items import CATEGORIES

REVIEW_CATEGORIES = ('unreviewed', 'stale')  # owned by the ChangeSet whose impact candidate they judge
# The ledger's questions are the person's; suggested Edges are deferred decisions; an unguarded rule Node is advice;
# an AI decision is a notification for the person (open-items `decisions`).
UNSCOPED = ('questions', 'estimates', 'scan', 'drafts', 'migration', 'edges', 'unguarded', 'decisions')
FILE_CATEGORIES = ('code', 'implementation', 'coverage')  # an item with a path there is a file's (conflicts': a field's)


def work_scope(change_set_ids=(), artifact_ids=(), paths=(), node_ids=(), bound_node_ids=()):
    """The scope `attribute` reads: the work's ChangeSets (the finished one, its bind and Edge ChangeSets), the
    files it observed or bound, the Nodes it changed or bound files to, and the Nodes its files are bound to
    (`boundNodeIds`: they own design lag only, `lag_bound` fills them in)."""
    return {'changeSetIds': set(change_set_ids) - {None}, 'artifactIds': set(artifact_ids) - {None},
            'paths': set(paths) - {None}, 'nodeIds': set(node_ids) - {None},
            'boundNodeIds': set(bound_node_ids) - {None}}


def lag_bound(scope, query):
    """`scope` with `boundNodeIds`: every Node a binding of one of its files (by Artifact ID or path) names."""
    bound = {b['nodeId'] for artifact in query.artifacts.values()
             if artifact['id'] in scope['artifactIds'] or artifact['path'] in scope['paths']
             for b in artifact['bindings']}
    return {**scope, 'boundNodeIds': scope.get('boundNodeIds', set()) | bound}


def owned(category, item, scope):
    """Whether an open item belongs to the work: an impact-review item of one of its ChangeSets; an item of a file
    (code, implementation, coverage) when the file is one of its files, whichever check found it; any other item
    (a Node's, a ChangeSet's: implementation, coverage, tests, conflicts, deferred) of one of its ChangeSets or Nodes.
    A Node's design lag belongs to work that changed the Node, observed or bound a file bound to it, or observed or
    bound a file where the code last had one of its terms (`lastSeenPaths`): a fix that keeps the design cannot leave
    its Nodes behind. A generated document (`docs`) belongs to work that changed one of its View's Nodes or whose files
    include it: the work is not done until the document is the rendering of what it changed. Questions, suggested Edges, unguarded rule Nodes and AI decisions never do: they are counted
    elsewhere."""
    if category in UNSCOPED:
        return False
    if category == 'lag':
        return (item.get('nodeId') in scope['nodeIds'] | scope.get('boundNodeIds', set())
                or any(path in scope['paths'] for term in item.get('terms', ()) for path in term.get('lastSeenPaths', ())))
    if category == 'docs':
        return (bool(set(item.get('nodeIds') or ()) & scope['nodeIds']) or item.get('path') in scope['paths']
                or item.get('artifactId') in scope['artifactIds'])
    if category in REVIEW_CATEGORIES:
        return item.get('changeSetId') in scope['changeSetIds']
    if category in FILE_CATEGORIES and (item.get('path') is not None or item.get('artifactId') is not None):
        return item.get('artifactId') in scope['artifactIds'] or item.get('path') in scope['paths']
    return item.get('changeSetId') in scope['changeSetIds'] or item.get('nodeId') in scope['nodeIds']


def attribute(report, scope):
    """([(category, item)] the work owns, in report order; {category: count} of the open items elsewhere, the
    questions left out)."""
    mine, elsewhere = [], {}
    for name in CATEGORIES:
        category = report['categories'].get(name)
        if category is None or name == 'questions':
            continue
        for item in category['items']:
            if owned(name, item, scope):
                mine.append((name, item))
            else:
                elsewhere[name] = elsewhere.get(name, 0) + 1
    return mine, elsewhere


def scope_gate(mine, categories):
    """{failOn, failed, status} over the work's own items: a selected category fails when the work owns an item of
    it, whoever resolves it."""
    failed = [name for name in categories if any(category == name for category, _ in mine)]
    return {'failOn': list(categories), 'failed': failed, 'status': 'failed' if failed else 'passed'}
