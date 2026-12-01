"""The session-start bundle (`inspan context` without a Node): what a host session reads once before a ticket.

One read of the store gives the approval state (`config --summary`), the rule Nodes that declare a scope (key and
title), the Node and Edge type names, the model's size, a Node index (one line per Node: key, layer, type, title,
lifecycle and the values its `x-important` marks, path=value), the suggested Edges one line each, the values marked important that
were kept and wait for the person's decision (`importantKept`: the count and the newest KEPT_SHOWN, from the open-items
`important` category), the `open-items --summary` of the same report, its design lag (`designLag`: the Nodes that state
identifiers the code dropped, the first LAG_SHOWN with their terms, from the open-items `lag` category), the generated
documents when there are any (`generatedDocs`: renderings of a View, read freely and never edited, with those the
open-items `docs` category lists as not current), the prepared
requests nobody applied and the commands that read each part in full. Under the AI decider it adds `aiFirstCall` (the `change --ai-decide` and
`finish --ai` lines that carry the decision on the first call) and `decisionsReport` (the decisions category's
one-line `reportLine`). The index and the
Edges each fit a byte budget (INDEX_BYTES, EDGE_BYTES): a bigger model lists what fits (the scope's Nodes first) and
counts the rest with the command that lists them, so a session reads one Node by its key (`get`, `context KEY`) and
never dumps `list`/`edges --details` for the whole model. `paths` and `nodes` add the ticket's scope:
for each file the rules that govern it and the Nodes it is bound to (`rules --path`, `artifacts --path`), for each
Node its content schema as one line (`content-schemas --node`). A task's Nodes carry their lag terms and whether a
file bound to them as code changed since its last observation (`design_lag.bound_code_changed`: a signal, no gate). Nothing is judged here again: every part is the
answer of the Core function that owns it. Read-only.
"""
from collections import Counter
from ..core.inferred_record import standing, open_inferred
from ..core.draft_age import drafts_digest
import json
import re
import shlex

from ..code.drift import project_option
from ..core.apply_engine import check_documents
from ..core.content_validation import ContentValidator
from ..core.file_fingerprint import FingerprintError, relative_file_path
from ..core.important import important_entries
from ..core.model_store import decode_json, project_access, read_snapshot
from ..core.query import LAYERS, shape_line, artifact_path, schema_directory
from ..core.rule_scope import rules_for_path_query, scope_index
from ..code.design_lag import bound_code_changed
from .generated_docs import generated_artifacts
from .open_items import lag_names, open_items_from, summary_report, summary_text

PENDING_SHOWN = 5  # prepared requests listed; the rest are counted
KEPT_SHOWN = 3  # values marked important that were kept and wait for the person: the newest listed, the rest counted
# Text bytes of the Node index and of the suggested-Edge lines: a small or medium model fits whole; a bigger one lists
# what fits and counts the rest (`nodesMore`, `suggestedEdgesMore`).
INDEX_BYTES, EDGE_BYTES = 1700, 700
TITLE_CHARS, REASON_CHARS = 60, 70  # one line each: longer titles and Edge reasons are cut with …
VALUE_CHARS = 40  # an important value in the index (compact JSON), cut with …
LAG_SHOWN = 5  # Nodes with design lag the bundle names; the rest are counted
LAG_TERMS_SHOWN = 5  # terms the design-lag line names per Node; the rest are counted
DOCS_SHOWN = 5  # generated documents the bundle names, and those not current; the rest are counted
# The one line a task's Nodes come with (context --task and the prompt hook): a design change goes to the model too.
WRITE_DESIGN = ('If this request changes what one of these Nodes states, write that change as a Proposal along with '
                'the code.')


def approval_summary(config, effective, effective_scope='standard'):
    """`config --summary`: the project, its revision, the approval policy with the configured and effective decider
    (ai_decisions), deferReview (loop mode) and implementation.managed."""
    from ..core.ai_decisions import configured_decider
    approval = config.get('approval') or {}
    return {'project': config.get('project'), 'revision': config.get('revision'),
            'approval': {'defaultMode': approval.get('defaultMode'), 'layerModes': approval.get('layerModes') or {},
                         'decider': configured_decider(config), 'effective': effective,
                         'scope': approval.get('aiScope', 'standard'), 'effectiveScope': effective_scope,
                         'deferReview': approval.get('deferReview')},
            'implementation': {'managed': (config.get('implementation') or {}).get('managed')}}


def _command(args, project_arg):
    return shlex.join(['inspan', *map(str, args)]) + project_option(project_arg)


def _types(query):
    """Node type names per layer (the catalog's, then the ones in use outside it) and the Edge type names."""
    catalog = decode_json((schema_directory() / 'type-catalog.json').read_bytes())
    used = {(node['layer'], node['type']) for node in query.nodes.values()}
    bound = set(ContentValidator(query.config).bindings)
    layers = {}
    for layer in LAYERS:
        listed = list(catalog['layers'].get(layer, []))
        extra = sorted(kind for lay, kind in used | bound if lay == layer and kind not in listed)
        layers[layer] = listed + extra
    return layers, list(catalog.get('edgeTypes', {}))


def _rules(index):
    """Every live rule Node that declares a scope (content.appliesTo): its key (or ID) and title."""
    return [{'nodeId': node_id, 'key': node.get('key'), 'title': node.get('title')}
            for node_id, (node, _, _) in index.rules.items() if node.get('lifecycle') != 'deprecated']


def _path_scope(root, query, index, path):
    """One file of the ticket: whether it is registered, the Nodes it is bound to and the rules that govern it."""
    relative = artifact_path(root.parent, path)  # FingerprintError INVALID_FILE_PATH
    answer = rules_for_path_query(query, relative, index)
    artifact = index.by_path.get(relative) or {}
    keys = {node_id: node.get('key') or node_id for node_id, node in query.nodes.items()}
    return {'path': relative, 'registered': answer['registered'],
            'bindings': [{'node': keys.get(b['nodeId'], b['nodeId']), 'relation': b['relation'], 'status': b['status']}
                         for b in artifact.get('bindings', [])],
            'rules': [{'node': row['key'] or row['nodeId'], 'judgement': row['judgement']} for row in answer['rules']]}


_PATH_TOKEN = re.compile(r'[\w.@-]+(?:/[\w.@-]+)+|[\w-]+\.[A-Za-z]{1,5}\b')
TASK_PATHS = 5  # app files a task text names that the bundle scopes


def _task_paths(app_root, task):
    """Files under the app root a task text names that exist (absolute, first TASK_PATHS): the scope's paths.
    A name that is no application file (.inspan, .git, a reserved or non-portable name) is left out."""
    found = []
    root = app_root.resolve()
    for token in _PATH_TOKEN.findall(task):
        candidate = app_root / token.removeprefix('./')
        try:
            resolved = candidate.resolve()
            relative_file_path(resolved.relative_to(root).as_posix())
            path = str(resolved)
            if candidate.is_file() and path not in found:
                found.append(path)
        except (OSError, ValueError, FingerprintError):
            continue
        if len(found) >= TASK_PATHS:
            break
    return found


def _cut(text, limit):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


def _standing_note(item):
    state = item.get('standing', 'draft' if item.get('lifecycle') == 'draft' else 'confirmed')
    if state == 'draft':
        return 'draft'
    if state == 'estimate':
        ids = item.get('openInferred', [])
        return 'estimate ' + ', '.join(ids[:3]) + (f' (+{len(ids) - 3})' if len(ids) > 3 else '')
    return ''


def _index_line(item):
    note = _standing_note(item)
    notes = [note] if note else []
    if item.get('important'):
        values = item.get('importantValues') or [None] * len(item['important'])
        notes.append('important ' + ', '.join(path if value is None else f'{path}={value}'
                                              for path, value in zip(item['important'], values)))
    return (f"  {item['node']} {item['layer']} {item['type']} {item['title']}"
            + (f" ({'; '.join(notes)})" if notes else ''))


def _fit(items, line, budget, first=(), order=None):
    """The items whose lines fit `budget` text bytes, in their order: the indexes in `first` (a scope's Nodes) are
    taken first, then the others in `order` (default: their own) up to the first that does not fit."""
    kept, used = set(), 0

    def take(index):
        nonlocal used
        size = len(line(items[index]).encode('utf-8')) + 1
        if used + size > budget:
            return False
        kept.add(index)
        used += size
        return True
    for index in first:
        take(index)
    for index in range(len(items)) if order is None else order:
        if index not in kept and not take(index):
            break
    return [item for index, item in enumerate(items) if index in kept]


def _important(node):
    """{important: [path], importantValues: [the marked value as compact JSON, cut to VALUE_CHARS]} of a Node whose
    `x-important` marks values, else {}: the index shows each value beside its path."""
    entries = [entry for entry in important_entries(node) if isinstance(entry.get('path'), str)]
    if not entries:
        return {}
    return {'important': [entry['path'] for entry in entries],
            'importantValues': [_cut(json.dumps(entry.get('value'), ensure_ascii=False, separators=(',', ':')),
                                     VALUE_CHARS) for entry in entries]}


def _node_index(query, scope_ids):
    """Every live Node as one index row, in layer and key order; (rows that fit INDEX_BYTES, the usual lifecycle,
    {layer: Nodes left out}). A model too big for the budget keeps the scope's Nodes and then a share of each layer."""
    order = sorted((node for node in query.nodes.values() if node.get('lifecycle') != 'deprecated'), key=lambda node: (node['layer'], node.get('key') or '~', node['id']))
    rows = [{'node': node.get('key') or node['id'], 'layer': node['layer'], 'type': node['type'],
             'title': _cut(node.get('title'), TITLE_CHARS), 'lifecycle': node.get('lifecycle'),
             'standing': standing(node),
             **({'openInferred': [item['id'] for item in open_inferred(node)]} if standing(node) == 'estimate' else {}),
             **_important(node)}
            for node in order]
    first = [i for i, node in enumerate(order) if node['id'] in scope_ids]
    # Past the budget every layer keeps a share: one Node of each layer in turn, in key order.
    by_layer = {}
    for i, row in enumerate(rows):
        by_layer.setdefault(row['layer'], []).append(i)
    turns = [column[depth] for depth in range(max(map(len, by_layer.values()), default=0))
             for column in by_layer.values() if depth < len(column)]
    kept = _fit(rows, _index_line, INDEX_BYTES, first, turns)
    shown = {row['node'] for row in kept}
    left = Counter(row['layer'] for row in rows if row['node'] not in shown)
    return kept, {layer: left[layer] for layer in LAYERS if left[layer]}


def _edge_line(item):
    return (f"  {item['id']} {item['type']} {item['from']} -> {item['to']}"
            + (f": {item['reason']}" if item.get('reason') else ''))


def _suggested_edges(query):
    """The suggested Edges as rows (ends by key), the ones that fit EDGE_BYTES, and how many are left out."""
    keys = {node_id: node.get('key') or node_id for node_id, node in query.nodes.items()}
    rows = [{'id': edge['id'], 'type': edge['type'], 'from': keys.get(edge['from'], edge['from']),
             'to': keys.get(edge['to'], edge['to']), **({'reason': _cut(edge['reason'], REASON_CHARS)}
                                                         if edge.get('reason') else {})}
            for edge in sorted(query.edges.values(), key=lambda edge: edge['id']) if edge.get('status') == 'suggested']
    kept = _fit(rows, _edge_line, EDGE_BYTES)
    return kept, len(rows) - len(kept)


def _node_scope(query, validator, ref):
    """One Node of the ticket: identity, revision and the content schema bound to it as one line."""
    node = query.get_node(query.node_id(ref))  # NotFoundError for an unknown ID or key
    key = validator.bindings.get((node['layer'], node['type']))
    shape = None
    if key is not None:
        rule = validator.catalog[key]
        shape = shape_line(rule['schema'], [check['id'] for check in rule['checks']],
                            f'full rule: inspan content-schemas --node {node.get("key") or node["id"]}')
    return {'nodeId': node['id'], **{name: node.get(name) for name in ('key', 'title', 'layer', 'type', 'lifecycle',
                                                                          'revision')},
            'contentSchema': '@'.join(key) if key else None, 'shape': shape}


def session_start(project, *, paths=(), nodes=(), task=None, project_arg=None, cwd=None, questions=None):
    """The bundle `inspan context` prints without a Node (see the module). `questions` is the open-items questions
    answer (`ledger_sources.ledger_questions`; None: that category is off), `project_arg` the CLI's --project repeated
    in every printed command. `task` (a ticket's text) adds `scope.task`, the Nodes Core chose for it with their
    content (`ModelQuery.task_subgraph`); app files the text names that exist are added to `paths`."""
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        report = open_items_from(root, query, snapshot=snapshot, project_arg=project_arg, cwd=cwd,
                                 questions=questions)
        index = scope_index(query)
        validator = ContentValidator(query.config)
        if task is not None:
            paths = list(dict.fromkeys([*paths, *_task_paths(root.parent, task)]))
        scope = {'paths': [_path_scope(root, query, index, path) for path in paths],
                 'nodes': [_node_scope(query, validator, ref) for ref in nodes]} if paths or nodes or task else None
        scope_ids = {item['nodeId'] for item in (scope or {}).get('nodes', ())}
        if task is not None:
            scope['task'] = query.task_subgraph(task)
            keys = {node.get('key') or node_id: node_id for node_id, node in query.nodes.items()}
            chosen = {keys[item['node']] for item in scope['task']['nodes'] if item['node'] in keys}
            scope_ids |= chosen
            scope['task'].update(task_signals(report['categories']['lag'], chosen,
                                              bound_code_changed(root, query, chosen), query))
        for path in paths:
            relative = artifact_path(root.parent, path)
            scope_ids |= {b['nodeId'] for b in (index.by_path.get(relative) or {}).get('bindings', ())}
        node_index, nodes_more = _node_index(query, scope_ids)
        edges, edges_more = _suggested_edges(query)
        generated = [artifact['path'] for artifact in generated_artifacts(query)]
    settings = approval_summary(query.config, report['decider'], report.get('aiScope', 'standard'))
    layers, edge_types = _types(query)
    by_layer = Counter(node['layer'] for node in query.nodes.values())
    pending = report['categories']['pending']['items']
    kept = report['categories']['important']['items']
    summary = summary_report(report, project_arg=project_arg)
    return {
        'kind': 'session_start', **settings,
        'model': {'nodes': len(query.nodes), 'byLayer': {layer: by_layer[layer] for layer in LAYERS if by_layer[layer]},
                  'edges': len(query.edges), 'files': len(query.artifacts)},
        'rules': _rules(index), 'nodeTypes': layers, 'edgeTypes': edge_types,
        'nodeIndex': node_index, 'standingCounts': query.standing_counts(), 'nodesMore': nodes_more,
        'suggestedEdges': edges, 'suggestedEdgesMore': edges_more,
        'openItems': summary,
        'activity': summary['activity'], 'notifications': summary['notifications'],
        'drafts': {**drafts_digest(report['categories']['drafts']), 'total': len(report['categories']['drafts']['items']),
                   'details': _command(['open-items', '--category', 'drafts'], project_arg)},
        'designLag': design_lag_summary(report['categories']['lag'], project_arg),
        **({'generatedDocs': generated_docs_summary(generated, report['categories']['docs'], project_arg)}
           if generated else {}),
        'pending': [{key: item[key] for key in ('path', 'state', 'aiDecidable', 'summary', 'next', 'importantChanges',
                                                'staleReason', 'personArgv', 'applyArgv') if key in item}
                    for item in pending[:PENDING_SHOWN]],
        'pendingMore': max(0, len(pending) - PENDING_SHOWN),
        'importantKept': {'unresolved': sum(len(item['keptIds']) for item in kept), 'values': len(kept),
                          'recent': [{'key': item['key'], 'path': item['path'], 'choice': item['choice'],
                                      'keptBy': item['latest']['keptBy'], 'keptAt': item['latest']['keptAt'],
                                      'keep': item['next']} for item in kept[:KEPT_SHOWN]],
                          'details': _command(['important', '--unresolved', '--format', 'text'], project_arg)},
        **({'scope': scope} if scope is not None else {}),
        **({'aiFirstCall': ai_first_call(project_arg)} if report['decider'] == 'ai' else {}),
        **({'decisionsReport': report['categories']['decisions']['reportLine']}
           if report['categories']['decisions'].get('reportLine') else {}),
        'details': {
            'section': 'inspan agent show <role> --section <id>',
            'node': _command(['context', 'KEY'], project_arg),
            'document': _command(['get', 'KEY'], project_arg),
            'values': _command(['get', 'KEY', '--path', '/content/FIELD'], project_arg),
            'nodes': _command(['list', '--layer', 'LAYER'], project_arg),
            'edges': _command(['edges', '--status', 'suggested'], project_arg),
            'contentSchema': _command(['content-schemas', '--node', 'KEY'], project_arg),
            'typeShapes': _command(['types', '--content', 'TYPE'], project_arg),
            'proposalFormat': 'inspan schema proposal --example',
            'importantKeep': _command(['important', 'keep', 'KEY', '--path', 'PATH', '--asked', '<request>',
                                       '--reason', '<why>'], project_arg),
            'fileRules': _command(['rules', '--path', 'FILE'], project_arg),
            'files': _command(['artifacts', '--path', 'GLOB'], project_arg),
            'openItems': summary['details'],
            'scope': _command(['context', '--path', 'FILE', '--node', 'KEY'], project_arg),
        },
    }


def design_lag_summary(category, project_arg=None):
    """`designLag` of the bundle from the open-items `lag` category: {status[, reason], nodes, top, details}."""
    items = category['items']
    return {'status': category['status'], **({'reason': category['reason']} if category.get('reason') else {}),
            'nodes': len(items), 'top': [{'key': item['key'] or item['nodeId'], 'terms': lag_names(item)}
                                         for item in items[:LAG_SHOWN]],
            'details': _command(['open-items', '--category', 'lag'], project_arg)}


def lag_line(summary):
    """The one line of design lag (`designLag`), or None when no Node lags."""
    if not summary or not summary['nodes']:
        return None
    named = ', '.join(f"{row['key']} ({', '.join(row['terms'][:LAG_TERMS_SHOWN])}"
                      + (f", … (+{len(row['terms']) - LAG_TERMS_SHOWN})" if len(row['terms']) > LAG_TERMS_SHOWN else '')
                      + ')' for row in summary['top'])
    more = summary['nodes'] - len(summary['top'])
    return (f"Design lag: {summary['nodes']} Node(s) state identifiers the code dropped: {named}"
            + (f", … (+{more})" if more > 0 else '') + f": {summary['details']}")


def generated_docs_summary(paths, category, project_arg=None):
    """`generatedDocs` of the bundle: {documents, paths (the first DOCS_SHOWN), open (the first DOCS_SHOWN of the
    open-items `docs` category as {path, state}), openCount, details}."""
    items = category['items']
    return {'documents': len(paths), 'paths': paths[:DOCS_SHOWN],
            'open': [{'path': item['path'], 'state': item['state']} for item in items[:DOCS_SHOWN]],
            'openCount': len(items), 'details': _command(['open-items', '--category', 'docs'], project_arg)}


def generated_docs_line(summary):
    """The one line of generated documents (`generatedDocs`), or None when there is none."""
    if not summary or not summary['documents']:
        return None
    more = summary['documents'] - len(summary['paths'])
    line = (f"Generated docs (renderings of the model: read freely; change the Nodes by Proposal, never these files, "
            f"then inspan render --doc PATH): {', '.join(summary['paths'])}" + (f", … (+{more})" if more > 0 else '')
            + f" ({summary['documents']})")
    if summary['openCount']:
        rest = summary['openCount'] - len(summary['open'])
        line += ('; not current: ' + ', '.join(f"{item['path']} ({item['state']})" for item in summary['open'])
                 + (f", … (+{rest})" if rest > 0 else '') + f": {summary['details']}")
    return line


def task_signals(category, node_ids, changed, query):
    """{lag: {key: [terms]}, boundCodeChanged: [keys]} of a task's Nodes (`node_ids`): their items of the open-items
    `lag` category (or of design_lag.vanished) and those whose bound code changed (`changed`)."""
    key = lambda node_id: query.nodes[node_id].get('key') or node_id
    return {'lag': {key(item['nodeId']): lag_names(item) for item in category['items'] if item['nodeId'] in node_ids},
            'boundCodeChanged': sorted(key(node_id) for node_id in changed if node_id in query.nodes)}


def ai_first_call(project_arg=None):
    """Under AI decision mode, the decision goes on the first call: `change --ai-decide` decides and applies a
    decidable request at once, and a first `finish` with --ai, --reason and --evidence decides a bind Proposal that
    needs approval, applies it and observes. Each line with its placeholders."""
    words = ['--reason', '<why>', '--evidence', '<what you checked>', '<what it showed>']
    return {'change': _command(['change', '<proposal>', '--ai-decide', 'ai:<name>', *words], project_arg),
            'finish': _command(['finish', '<chg>', '--bind', '<PATH=KEY>', '--ai', 'ai:<name>', *words], project_arg)}


def _loop_mode(defer):
    if not isinstance(defer, dict):
        return 'off'
    told = ', '.join(f'{name} {defer[name]}' for name in ('maxOpen', 'destructive') if name in defer)
    return f'on ({told})' if told else 'on'


def task_text(task, document, lag=None, moved=None):
    """`scope.task` as lines: the Nodes Core chose for the task (WRITE_DESIGN after the heading), each with its content
    as compact JSON, the Edges between them, open conflicts and the Nodes whose content did not fit (`document`: the
    `get KEY` command). `lag` ({key: [terms]}) marks a Node's design lag and `moved` (keys) a Node whose bound code
    changed since its last observation; both default to the task's own `lag` and `boundCodeChanged`."""
    lag = task.get('lag') or {} if lag is None else lag
    moved = set(task.get('boundCodeChanged') or () if moved is None else moved)
    if not task['nodes']:
        return [f"Task model: no Node matches the task text (terms: {', '.join(task['terms'][:10]) or 'none'}); "
                "search with other words: inspan search WORDS"]
    lines = [f"Task model (Core chose these Nodes for the task; confirmed and [draft] Nodes are the design to follow, [estimate] Nodes are reference: when the code differs, do not edit the design, report the question; a repo doc that "
             f"differs is stale or an open conflict, never the authority):", f"  {WRITE_DESIGN}"]
    for item in task['nodes']:
        how = 'seed' if item['basis'] == 'seed' else f"via {item['via']}"
        head = (f"  {item['node']} {item['title']} ({item['layer']} {item['type']}, revision {item['revision']}"
                + f"; {how})"
                + (f" [{_standing_note(item)}]" if _standing_note(item) else '')
                + (f" [lag: {', '.join(lag[item['node']])} not in code]" if lag.get(item['node']) else '')
                + (' [bound code changed since last check]' if item['node'] in moved else ''))
        content = task['content'].get(item['node'])
        lines.append(head + (': ' + json.dumps(content, ensure_ascii=False, separators=(',', ':'))
                             if content is not None else ''))
    if task['edges']:
        lines.append('  Edges: ' + '; '.join(f"{e['from']} {e['type']} {e['to']}" for e in task['edges']))
    if task['conflicts']:
        lines.append('  Open conflicts: ' + ', '.join(f"{c['node']} {c['count']}" for c in task['conflicts']))
    if task['omitted']:
        lines.append(f"  Content not shown (budget): {', '.join(task['omitted'])}: {document}")
    return lines


def session_start_text(bundle, summary=False):
    """What `inspan context` prints without a Node: the bundle as short lines. `summary` (`context --summary`, a later
    session of the same work): the approval, AI first-call, model and Node index lines, the important-values line,
    the open-items counts and gates, the report line, the prepared requests and the scope; no rules, type names,
    suggested Edges, kept-value lines, open-item lines or details commands (each has its own command)."""
    approval = bundle['approval']
    name = (bundle.get('project') or {}).get('name') or 'project'
    modes = ', '.join(f'{layer} {mode}' for layer, mode in sorted(approval['layerModes'].items()))
    lines = [f"Inspan session start: {name} (config revision {bundle['revision']})",
             f"Approval: {approval['defaultMode']}" + (f' ({modes})' if modes else '')
             + f"; decider {approval['decider']} (effective {approval['effective']})"
             + f"; loop mode {_loop_mode(approval['deferReview'])}"
             + f"; AI scope {approval.get('effectiveScope', 'standard')}"]
    first = bundle.get('aiFirstCall')
    if first:
        lines.append(f"AI decision mode: give your decision on the first call: {first['change']}; "
                     f"{first['finish']} (--bind as needed); the --reason names the impact you expect (a weakened "
                     "rule, a strict layer); with --bind, finish's --ai decides the bind only")
    managed = bundle['implementation']['managed']
    if managed:
        roots = managed.get('roots') if isinstance(managed, dict) else None
        lines.append('Managed implementation' + (f": roots {', '.join(roots)}" if roots else ''))
    model = bundle['model']
    layers = ', '.join(f'{layer} {count}' for layer, count in model['byLayer'].items())
    lines.append(f"Model: {model['nodes']} Nodes" + (f' ({layers})' if layers else '')
                 + f", {model['edges']} Edges, {model['files']} registered files")
    rules = bundle['rules']
    if not summary or rules:
        lines.append(f'Rules with a file scope ({len(rules)}): ' + (
            '; '.join(f"{rule['key'] or rule['nodeId']} {rule['title']}" for rule in rules) if rules else 'none'))
    if not summary:
        lines.append('Node types: ' + '; '.join(f"{layer} {', '.join(names)}"
                                               for layer, names in bundle['nodeTypes'].items() if names))
        lines.append('Edge types: ' + ', '.join(bundle['edgeTypes']))
    details = bundle['details']
    index, more = bundle['nodeIndex'], bundle['nodesMore']
    counts = bundle['standingCounts']
    lines.append(f"Design standing: confirmed {counts['confirmed']} / draft {counts['draft']} / estimate {counts['estimate']}: "
                 'follow confirmed and draft; estimate is reference: when code differs, do not edit the design, report the question '
                 '(inspan open-items --category estimates).')
    lines.append(f"Nodes (key layer type title; confirmed unless (draft) or (estimate qi_…) is shown; "
                 f"Nodes: {details['document']} (several keys in one call, run alone, never beside cat; --brief: key, id, revision, layer, type, title, lifecycle; "
                 f"--path /content/FIELD: those values only) or "
                 f"{details['node']}):" if index else 'Nodes: none')
    lines += [_index_line(row) for row in index]
    if any(row.get('important') for row in index):
        if approval.get('effectiveScope') == 'all':
            lines.append('  important values require an explicit AI approval under full scope: inspect the before/after '
                         'and protection reason, then record your own AI actor, reason and evidence.')
        else:
            lines.append("  important values change only on the person's yes; a request against one: keep it, do the "
                         f"rest, record it before any Proposal: {details['importantKeep']}")
    if more:
        lines.append(f"  … {sum(more.values())} more ({', '.join(f'{layer} {count}' for layer, count in more.items())})"
                     f": {details['nodes']}")
    edges, more = bundle['suggestedEdges'], bundle['suggestedEdgesMore']
    if summary and (edges or more):
        lines.append(f"Suggested Edges: {len(edges) + more} (optional): {details['edges']}")
    elif edges or more:
        lines.append(f'Suggested Edges ({len(edges) + more}; deciding them is optional):')
        lines += [_edge_line(row) for row in edges]
        if more:
            lines.append(f"  … {more} more: {details['edges']}")
    kept = bundle['importantKept']
    if summary and kept['values']:
        lines.append(f"Important values kept, waiting for the person's decision: {kept['values']}: {kept['details']}")
    elif kept['values']:
        lines.append(f"Important values kept, waiting for the person's decision: {kept['values']} (only the person "
                     f"decides; ask them the choice; all: {kept['details']}):")
        for item in kept['recent']:
            lines.append(f"  - {item['choice']} [kept by {item['keptBy']} at {item['keptAt']}]")
        if kept['values'] > len(kept['recent']):
            lines.append(f"  … {kept['values'] - len(kept['recent'])} more")
    lines += summary_text(bundle['openItems'], compact=summary).rstrip('\n').split('\n')
    lagging = lag_line(bundle.get('designLag'))
    if lagging:
        lines.append(lagging)
    drafted = drafts_line(bundle.get('drafts'))
    if drafted:
        lines.append(drafted)
    documents = generated_docs_line(bundle.get('generatedDocs'))
    if documents:
        lines.append(documents)
    if bundle.get('decisionsReport'):
        lines.append(f"Report (one line, as is): {bundle['decisionsReport']}")
    if bundle['pending']:
        lines.append('Prepared requests not applied:')
        for item in bundle['pending']:
            important = ''.join(f", important {entry.get('key')} {entry.get('path')}"
                                for entry in item.get('importantChanges') or ())
            lines.append(f"  - {item['path']} ({item['state']}" + (', AI-decidable' if item['aiDecidable'] else '')
                         + f"{important}): {item['next']}")
            if item.get('personArgv'):
                lines.append("    the person decides it: ask them in the conversation; only on their yes, with their "
                             f"name and words: {shlex.join(item['personArgv'][:-4])} {' '.join(item['personArgv'][-4:])}"
                             f", then {shlex.join(item['applyArgv'])}")
        if bundle['pendingMore']:
            lines.append(f"  … {bundle['pendingMore']} more: {bundle['openItems']['details']} --category pending")
    scope = bundle.get('scope')
    if scope and (scope['paths'] or scope['nodes']):
        lines.append('Scope:')
        for item in scope['paths']:
            bound = ', '.join(f"{b['node']} {b['relation']}" + ('' if b['status'] == 'confirmed' else f" ({b['status']})")
                              for b in item['bindings'])
            ruled = ', '.join(f"{r['node']} {r['judgement']}" for r in item['rules'])
            lines.append(f"  {item['path']}: " + (f'bound {bound}' if bound else
                                                  'registered, unbound' if item['registered'] else 'not registered')
                         + f"; rules {ruled or 'none'}")
        for node in scope['nodes']:
            lines.append(f"  {node['key'] or node['nodeId']} {node['title']} ({node['layer']} {node['type']}, "
                         f"{node['lifecycle']}, revision {node['revision']}): "
                         + (f"{node['contentSchema']} {node['shape']}" if node['contentSchema'] else
                            'no content schema bound'))
    task = (scope or {}).get('task')
    if task is not None:
        lines += task_text(task, bundle['details']['document'])
    if summary:
        lines.append(f"Details: inspan context (without --summary); open items: {bundle['openItems']['details']}")
        return '\n'.join(lines) + '\n'
    lines.append('Details when needed: ' + '; '.join(f'{value}' for value in (
        f"Proposal format: {details['proposalFormat']}", f"a new Node's fields: {details['typeShapes']}",
        details['section'], details['node'], details['fileRules'], details['files'], details['scope'],
        details['contentSchema'])))
    return '\n'.join(lines) + '\n'


def drafts_line(summary):
    if not summary or not summary.get('total', sum(summary.get(key, 0) for key in ('due', 'estimate', 'held'))):
        return None
    return (f"Drafts: due {summary['due']} / estimate {summary['estimate']} / held {summary['held']} "
            f"(oldest {summary['oldest']} ChangeSets): {summary['details']}")
