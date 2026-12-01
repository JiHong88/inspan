"""The lenses of Focus, read side: the reach ladder of one Node, rule Focus and file Focus.

Four GET payloads: `focus_reach` (GET /api/focus/node/{id}/reach: the ladder of one direction and its
first breaks, gui_reach), `focus_rule` (GET /api/focus/rule/{id}: the scope of one rule as Core's
rule_scope judges it), `focus_file` (GET /api/focus/file/{id}: one registered file, the Nodes bound to it
by layer and the rules of its path) and `focus_file_group` (GET /api/focus/file/{id}/group: every row of
one part of that answer, PAGE rows a page). Nothing here writes, and nothing is read but the snapshot the
server's ModelCache holds; every payload reads that snapshot once.

What the numbers are is Core's: the ladder is gui_reach's (Core's impact_tree and design_overview's
rests_on_reach); rule Focus is `rule_scope.files_for_rule_query` on gui_find's HomeIndex (`rule_files`, the
answer the rules list and the list `files` read); the rules of a file are `rule_scope.rules_for_path_query`,
what `inspan rules --path <path>` prints. The rows of the deviates of a rule are the rows of the list
`files` (gui_find._file_row) and the folder rows of its unjudged files are gui_focus.folder_groups (one
tree a request, `folder_tree`, which each number of rows tried picks its rows from: `tree_rows`).

Bytes. Each Focus answer is at most gui_focus.FOCUS_BYTES as the server sends it. Texts keep their own
limits always (gui_find's PATH_CHARS, UNIT_CHARS, PATTERN_CHARS, PROBLEM_CHARS); when the answer is
still too large its texts are cut to the steps of gui_focus.CUT_CHARS and after that its lists to the
steps of ROW_STEPS. A page of the group route is at most gui_find.LIST_BYTES: its texts are cut the same
way, and a page of the rules of a file then carries fewer bindings a row (gui_find.BINDING_STEPS). `cut`
says what was cut; counts are never cut. Code is named by path and unit name only: never a line, a
unit's locator or file content.
"""
import time

from . import api as gui_api
from . import find as gui_find
from . import focus as gui_focus
from . import reach as gui_reach
from ..core import rule_scope
from ..core.artifact_model import JUDGED
from ..core.query import LAYERS

FOCUS_BYTES = gui_focus.FOCUS_BYTES
PAGE = gui_focus.PAGE
ROW_STEPS = (20, 12, 6, 3, 0)  # rows each list of rule Focus and file Focus carries at most, tried in this order
DEVIATES_ROWS = 20  # files that deviate from a rule the first answer carries; the list `files` gives the rest
PATTERNS_MAX = 20  # globs of a rule the answer carries; `inspan rules <id>` prints all
ISSUES_MAX = 10  # scope issues of a rule the answer carries
FOLDERS_MAX = gui_focus.GROUP_ROWS  # folder rows of the unjudged files of a rule
UNITS_MAX = 20  # unit names of a file the first answer carries; the group route gives the rest
RULES_MAX = 20  # rules of a file's path the first answer carries
GROUP_ROWS = gui_focus.GROUP_ROWS  # rows of one layer of a file the first answer carries
PROBLEM_CHARS = 240  # characters of a scope issue's problem
UNITS, RULES = 'units', 'rules'
FILE_GROUPS = (*LAYERS, UNITS, RULES)  # the groups of the file group route
FILE_GROUP_ARGS = ('group', 'offset', 'limit')


def _gui(cache, built, started):
    return {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cached': not built,
            'elapsedMs': round((time.perf_counter() - started) * 1000, 1)}


def _within(chars, most):
    return gui_find._within(chars, most)


def _target(node):
    from ..core.inferred_record import standing
    return {'standing': standing(node), **{key: node[key] for key in gui_focus.TARGET}, 'key': gui_focus._head(node['key'], gui_focus.KEY_CHARS),
            'type': gui_focus._head(node['type'], gui_focus.KEY_CHARS)}


def _fitted(build, steps, most, what):
    """The first answer `build(*step)` gives that is within `most` bytes as the server sends it, its time left out."""
    for step in steps:
        answer = build(*step)
        if len(gui_api.json_body(answer)) + gui_focus.ELAPSED_ROOM <= most:
            return answer
    raise RuntimeError(f'{what} with every text and list cut is over {most} bytes')


def _steps():
    """(rows, chars) in the order they are tried: whole, then the texts cut, then the lists cut with the texts at their shortest."""
    return [(ROW_STEPS[0], None), *((ROW_STEPS[0], chars) for chars in gui_focus.CUT_CHARS),
            *((rows, gui_focus.CUT_CHARS[-1]) for rows in ROW_STEPS[1:])]


def _cut(rows, chars):
    return None if (rows, chars) == (ROW_STEPS[0], None) else {'rows': rows, 'chars': chars}


# --- GET /api/focus/node/{id}/reach ---------------------------------------------------------------------

def focus_reach(ctx, node_id, dir=None):
    """GET /api/focus/node/{id}/reach: {result: {target, rule, dir, steps, total, breaks: {total, rows}, cut}, gui}.

    `steps` are the seven layers, each {layer, confirmed, suggested, files} as gui_reach.Reach.numbers
    counts them, and `total` {confirmed, suggested, files, nodes} the whole reach (`nodes`: the total of the
    list kind=reach with no mark); `breaks.rows` the first BREAKS_MAX rows of the list kind=reach&mark=breaks of the same
    Node and direction, in its order; `rule` whether the Node declares appliesTo (the Rule scope lens).
    `cut` is None or {chars}: the titles of the break rows were cut to stay within FOCUS_BYTES. The
    direction is checked before the Node is looked up; an unknown ID is NotFoundError, a broken record
    BrokenRecordError.
    """
    direction = gui_focus._required(dir, gui_reach.DIRS, 'dir')
    started = time.perf_counter()
    cache = ctx.cache.current()
    node = cache.query.get_node(node_id)
    index = gui_reach.reach_index(ctx).current(ctx, cache)
    reach = index.reach(node_id, direction)
    steps, total = reach.numbers()
    breaks = reach.members(None, 'breaks')
    fixed = {'target': _target(node), 'rule': rule_scope.scope_of(node) is not None, 'dir': direction, 'steps': steps, 'total': total}
    gui = {**_gui(cache, index.built, started), 'elapsedMs': 0.0}

    def build(chars):
        return {'result': {**fixed, 'breaks': {'total': len(breaks), 'rows': [gui_reach.break_row(reach, entry, chars)
                                                                             for entry in breaks[:gui_reach.BREAKS_MAX]]},
                           'cut': None if chars is None else {'chars': chars}},
                'gui': gui}

    answer = _fitted(build, [(None,), *((chars,) for chars in gui_focus.CUT_CHARS)], FOCUS_BYTES, 'a ladder')
    answer['gui'] = _gui(cache, index.built, started)
    return answer


# --- GET /api/focus/rule/{id} ---------------------------------------------------------------------------

def focus_rule(ctx, node_id):
    """GET /api/focus/rule/{id}: {result: {target, status, patterns, issues, coverage, deviates, unjudged, cli, cut}, gui}.

    `status`, `coverage`, the globs (`patterns.rows`) and the issues are `inspan rules <id>`'s, for any
    Node: one that declares no appliesTo has status `unscoped` and the files bound to it outside a scope.
    `deviates.rows` are the first rows of the list kind=files&rule=<id>&judgement=deviates;
    `unjudged.folders` hold every unjudged file in folder rows {path, files, rest}. `cli.main` is the command
    that prints all of it, None when Core refuses the model. An unknown ID is NotFoundError, a broken
    record BrokenRecordError.
    """
    started = time.perf_counter()
    cache = ctx.cache.current()
    node = cache.query.get_node(node_id)
    index = gui_find.home_index(ctx).current(ctx, cache)
    built = index.built
    found = index.rule_files(node_id)
    deviates = [entry for entry in found['files'] if entry['judgement'] == 'deviates']
    unjudged = [(entry['path'], 'confirmed') for entry in found['files'] if entry['judgement'] == 'unjudged']
    folders = {}  # the folder rows for a number of rows, made once however many lengths of text are tried
    tree = []  # the folder tree of the unjudged files, built once however many numbers of rows are tried
    cli = None if index.refused else ctx.cli('rules', node_id)
    gui = {**_gui(cache, built, started), 'elapsedMs': 0.0}

    def folder_rows(most):
        if most not in folders:
            if not tree:
                tree.append(gui_focus.folder_tree(unjudged))
            folders[most] = gui_focus.tree_rows(tree[0], most)
        return folders[most]

    def build(rows, chars):
        pattern = lambda text: gui_focus._head(text, _within(chars, gui_find.PATTERN_CHARS))  # noqa: E731
        return {'result': {
            'target': _target(node), 'status': found['status'],
            'patterns': {'total': len(found['patterns']), 'rows': [pattern(text) for text in found['patterns'][:min(rows, PATTERNS_MAX)]]},
            'issues': {'total': len(found['scopeIssues']),
                       'rows': [{'pattern': None if issue['pattern'] is None else pattern(issue['pattern']),
                                 'problem': gui_focus._head(issue['problem'], _within(chars, PROBLEM_CHARS))}
                                for issue in found['scopeIssues'][:min(rows, ISSUES_MAX)]]},
            'coverage': found['coverage'],
            'deviates': {'total': found['coverage']['deviates'],
                         'rows': [gui_find._file_row(index, node_id, entry, chars) for entry in deviates[:min(rows, DEVIATES_ROWS)]]},
            'unjudged': {'total': found['coverage']['unjudged'],
                         'folders': [{'path': gui_focus._tail(row['path'], _within(chars, gui_find.PATH_CHARS)), 'files': row['files'], 'rest': row['rest']}
                                     for row in folder_rows(min(rows, FOLDERS_MAX))]},
            'cli': cli, 'cut': _cut(rows, chars)}, 'gui': gui}

    answer = _fitted(build, _steps(), FOCUS_BYTES, 'rule Focus')
    answer['gui'] = _gui(cache, built, started)
    return answer


# --- GET /api/focus/file/{id} ---------------------------------------------------------------------------

def _units(artifact):
    """The names of a file's units, by name and then by their place in the record (names only: never a locator)."""
    return [name for name, _ in sorted((unit['name'], at) for at, unit in enumerate(artifact.get('units', ())))]


def _bound(query, artifact):
    """({layer: [(Node, binding, unit name or None)] in row order}, bindings whose Node the snapshot cannot read)."""
    units = {unit['id']: unit['name'] for unit in artifact.get('units', ())}
    relations = gui_focus.CODE_RELATIONS
    found, unreadable = {}, 0
    for at, binding in enumerate(artifact['bindings']):
        node = query.nodes.get(binding['nodeId'])
        if node is None:
            unreadable += 1
            continue
        found.setdefault(node['layer'], []).append((node, binding, units.get(binding.get('unitId')), at))
    for rows in found.values():
        rows.sort(key=lambda row: (row[1]['status'] != 'confirmed', row[0]['key'], row[0]['id'],
                                   relations.index(row[1]['relation']) if row[1]['relation'] in relations else len(relations),
                                   row[2] is not None, row[2] or '', 'nodePath' in row[1], row[1].get('nodePath', ''), row[3]))
    return {layer: [row[:3] for row in found[layer]] for layer in LAYERS if layer in found}, unreadable


def _binding_row(node, binding, unit, chars):
    node_path = binding.get('nodePath')
    return {'id': node['id'], 'key': gui_focus._head(node['key'], gui_focus.KEY_CHARS), 'title': gui_focus._head(node['title'], chars),
            'layer': node['layer'], 'relation': binding['relation'], 'status': binding['status'],
            'unit': None if unit is None else gui_focus._head(unit, _within(chars, gui_find.UNIT_CHARS)),
            'nodePath': None if node_path is None else gui_focus._tail(node_path, gui_focus.NODE_PATH_CHARS)}


def _layer_group(key, rows, most, chars):
    counts = gui_focus._counts(binding['status'] for _, binding, _ in rows)
    relations = {}
    for relation in gui_focus.CODE_RELATIONS:
        number = sum(binding['relation'] == relation for _, binding, _ in rows)
        if number:
            relations[relation] = number
    return {'key': key, 'total': len(rows), 'nodes': len({node['id'] for node, _, _ in rows}), **counts,
            'line': 'solid' if counts['confirmed'] else 'dotted', 'relations': relations,
            'rows': [_binding_row(node, binding, unit, chars) for node, binding, unit in rows[:most]]}


def _rule_row(artifact, row, chars, most=gui_find.BINDINGS_MAX):
    """One rule of a file's path as `rules_for_path` gives it: the Node, the file's judgement, the globs that matched, its first `most` bindings."""
    units = {unit['id']: unit['name'] for unit in artifact.get('units', ())} if artifact else {}
    matched = (row['scope'] or {}).get('matched')
    bindings = row['bindings']
    return {'id': row['nodeId'], 'key': gui_focus._head(row['key'], gui_focus.KEY_CHARS), 'title': gui_focus._head(row['title'], chars),
            'layer': row['layer'], 'type': gui_focus._head(row['type'], gui_focus.KEY_CHARS), 'lifecycle': row['lifecycle'],
            'judgement': row['judgement'],
            'scope': None if matched is None else {'matched': [gui_focus._head(text, _within(chars, gui_find.PATTERN_CHARS))
                                                               for text in matched[:gui_find.MATCHED_MAX]], 'matchedTotal': len(matched)},
            'bindings': [{'relation': binding['relation'], 'status': binding['status'],
                          'unit': gui_focus._head(units[binding['unitId']], _within(chars, gui_find.UNIT_CHARS)) if binding.get('unitId') in units else None}
                         for binding in bindings[:most]],
            'bindingTotal': len(bindings)}


def _file_parts(ctx, artifact_id):
    """(cache, built, the HomeIndex, the file's record, its groups, its unreadable bindings, Core's rules of its path or None).

    Core judges a binding of a judged relation (follows, deviates) against the Node it names; when that
    Node is one the snapshot cannot read, Core has no answer for the path (`inspan rules --path` refuses the
    model), so neither has this: the rules are None, never a count of the rules Core could have read.
    """
    cache = ctx.cache.current()
    query = cache.query
    artifact = query.get_artifact(artifact_id)  # an unknown ID is NotFoundError, a broken record BrokenRecordError
    index = gui_find.home_index(ctx).current(ctx, cache)
    groups, unreadable = _bound(query, artifact)
    judged = all(binding['nodeId'] in query.nodes for binding in artifact['bindings'] if binding['relation'] in JUDGED)
    rules = rule_scope.rules_for_path_query(query, artifact['path'], index.scope) if judged else None
    return cache, index.built, index, artifact, groups, unreadable, rules


def focus_file(ctx, artifact_id):
    """GET /api/focus/file/{id}: {result: {target, units, groups, rules, left, cli, field, cut}, gui}.

    `target` is the file ({id, path, condition}); `units` the names of its units; `groups` the Nodes bound
    to it, one group a layer with a binding, L0 to L6 ({key, total, nodes, confirmed, suggested, line,
    relations, rows}: a row is one binding); `rules` what `inspan rules --path <path>` prints for its path
    ({total, summary, rows}), None when Core cannot judge the file (_file_parts); `left.unreadableNodes`
    the bindings whose Node the snapshot cannot read. An unknown ID (a Node's too) is NotFoundError, a
    broken file record BrokenRecordError.
    """
    started = time.perf_counter()
    cache, built, index, artifact, groups, unreadable, rules = _file_parts(ctx, artifact_id)
    path = artifact['path']
    command = rules is not None and not index.refused and len(path) <= gui_find.PATH_CHARS  # a cut path would name another file
    cli = ctx.cli('rules', '--path', path) if command else None
    names = _units(artifact)
    gui = {**_gui(cache, built, started), 'elapsedMs': 0.0}

    def build(rows, chars):
        return {'result': {
            'target': {'id': artifact['id'], 'path': gui_focus._tail(path, gui_find.PATH_CHARS), 'condition': artifact.get('condition', {}).get('state')},
            'units': {'total': len(names), 'rows': [gui_focus._head(name, _within(chars, gui_find.UNIT_CHARS)) for name in names[:min(rows, UNITS_MAX)]]},
            'groups': [_layer_group(key, found, min(rows, GROUP_ROWS), chars) for key, found in groups.items()],
            'rules': None if rules is None else {'total': rules['summary']['rules'], 'summary': rules['summary'],
                                                 'rows': [_rule_row(artifact, row, chars) for row in rules['rules'][:min(rows, RULES_MAX)]]},
            'left': {'unreadableNodes': unreadable},
            'cli': cli, 'field': 'summary.rules' if cli else None, 'cut': _cut(rows, chars)}, 'gui': gui}

    answer = _fitted(build, _steps(), FOCUS_BYTES, 'file Focus')
    answer['gui'] = _gui(cache, built, started)
    return answer


def focus_file_group(ctx, artifact_id, group=None, offset=None, limit=None):
    """GET /api/focus/file/{id}/group: {result: {id, group, total, offset, limit, cut, rows}, gui}.

    Every row of one part of `focus_file`, in the same order, `limit` rows (PAGE at most) from `offset`:
    the bindings of one layer, the unit names ({name}) or the rules of the path. The arguments are
    checked before the file is looked up; a layer the file has no binding in answers with `total` 0.
    `cut` is None, {chars}: texts were cut to stay within gui_find.LIST_BYTES, or for the rules {chars,
    bindings}: a row carries at most that many of its bindings too (gui_find.BINDING_STEPS, after the
    texts). The rules of a file Core cannot judge (`rules` None in the first answer) are refused as an
    argument that has no answer.
    """
    group = gui_focus._required(group, FILE_GROUPS, 'group')
    offset = gui_api.integer(offset, 'offset', 0, 10 ** 9, 0)
    limit = gui_api.integer(limit, 'limit', 1, PAGE, PAGE)
    started = time.perf_counter()
    cache, built, index, artifact, groups, _, rules = _file_parts(ctx, artifact_id)
    if group == UNITS:
        rows = _units(artifact)
        row = lambda name, chars: {'name': gui_focus._head(name, _within(chars, gui_find.UNIT_CHARS))}  # noqa: E731
    elif group == RULES:
        if rules is None:
            raise ValueError('group rules has no answer: the file binds a Node the model cannot read, so Core cannot judge it')
        rows = rules['rules']
        row = lambda found, chars, most=gui_find.BINDINGS_MAX: _rule_row(artifact, found, chars, most)  # noqa: E731
    else:
        rows = groups.get(group, [])
        row = lambda found, chars: _binding_row(*found, chars)  # noqa: E731
    chosen = rows[offset:offset + limit]
    gui = {**_gui(cache, built, started), 'elapsedMs': 0.0}

    def build(chars, most=None):
        return {'result': {'id': artifact['id'], 'group': group, 'total': len(rows), 'offset': offset, 'limit': limit,
                           'cut': gui_find.list_cut(chars, most),
                           'rows': [row(found, chars) if most is None else row(found, chars, most) for found in chosen]},
                'gui': gui}

    # A rule row names its bindings: after the texts the rows carry fewer of them, as the files of a reach do.
    fewer = gui_find.BINDING_STEPS if group == RULES else ()
    steps = [(None,), *((chars,) for chars in gui_focus.CUT_CHARS), *((gui_focus.CUT_CHARS[-1], most) for most in fewer)]
    answer = _fitted(build, steps, gui_find.LIST_BYTES, 'a page of a file group')
    answer['gui'] = _gui(cache, built, started)
    return answer
