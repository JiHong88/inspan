"""History in Focus, read side: the ChangeSet that last wrote a Node, ChangeSet Focus and the list `changes`.

Three GET payloads and one list: `focus_change` (GET /api/focus/change/{id}: one history entry, who approved
it and how, its attempts with their requestHash, what it reverts and what reverts it, its operations by entity
and action with what each target is now, its warnings and the input batch that expected it), `focus_change_group`
(GET /api/focus/change/{id}/group: every row of one part of it), `last_write` (the card's last-ChangeSet line,
answered inside gui_source's GET /api/focus/node/{id}/source) and `changes_entries` (the rows of the list
`changes` of GET /api/find, gui_find). The ChangeSet records of a snapshot (`records`) also give the ChangeSet
that created each Node (the source line) and the search group `change` (gui_search).

What the numbers are is Core's: every entry, its order (occurredAt, then ID, newest first), its execution
state and its attempts are `HistoryQuery.list_changes`; the entries that name a Node in any role are
`list_changes(node_id=...)`, what `inspan log --node` prints; reverts and warnings are `HistoryQuery.trace`,
what `inspan trace` prints. Nothing here writes: the HistoryQuery is the one of gui_api's HistoryCache (it
keeps `cache/transactions-index.json` current, as GET /api/history does).

TIME. `HistoryTable` is built once per HistoryCache state (the snapshotHash and `history_signature`) from the
unfiltered pages of `list_changes`, which read no journal; it holds every entry, the newest committed write
of every Node and the default view of `changes`. The entries of one Node need Core's role pass over every
journal once per history state (`_relevance`, the cost the History tab pays today): the first `changes&node=`
of a state pays it, later ones of any Node read the kept roles; the table keeps each Node's rows. The trace
of a ChangeSet is read once per state on its first Focus and kept as the few fields shown.
"""
from contextlib import contextmanager
import time

from . import api as gui_api
from . import find as gui_find
from . import focus as gui_focus
from . import lens as gui_lens
from . import review as gui_review
from . import source as gui_source
from ..intake import ledger as ledger_module
from ..core.query import NotFoundError
from ..core.model_store import decode_json, project_access

WRITES = ('create', 'update', 'transition', 'restore', 'repair')  # the Node actions that write a Node's record file
ENTITIES = ('node', 'edge', 'artifact', 'view', 'config', 'trash')  # the order of the operation groups of ChangeSet Focus
ACTIONS = ('create', 'update', 'transition', 'restore', 'repair', 'delete', 'erased')
STEP = gui_api.HISTORY_LIMIT  # entries one list_changes call returns at most
FOCUS_BYTES = gui_focus.FOCUS_BYTES
GROUP_ROWS = gui_focus.GROUP_ROWS
GROUPS_MAX = 20  # operation groups ChangeSet Focus carries (the 20 lines of a Focus answer); the group route gives every one
ROW_STEPS = (GROUP_ROWS, 3, 1, 0)  # rows a group carries, tried in this order after the texts were cut
TEXT_CHARS = 240  # a reason or a warning, its start kept
ID_CHARS = 80  # an approver's name, its start kept (the schema sets no length)
ATTEMPTS, WARNINGS = 'attempts', 'warnings'
CHANGE_GROUP_ARGS = ('group', 'offset', 'limit')
CHANGE_TITLES = ('changes.records', 'changes.every', 'changes.node')


# --- the ChangeSet records of a snapshot ------------------------------------------------------------------

class Records:
    """The ChangeSet records of one snapshot, decoded once: `changes` {ID: record} and `creating` {Node ID: ChangeSet ID}.

    The ChangeSet that created a Node is the newest live record (applied or verified) with a `node.create`
    operation on it, newest by (appliedAt or createdAt, ID), as gui_review.creating_changesets finds the one
    that created an Edge. A record that cannot be decoded is passed over (`inspan validate` reports it).
    """

    def __init__(self, raw):
        self.changes = {}
        for data in raw.values():
            try:
                change = decode_json(data)
            except (ValueError, UnicodeError):
                continue
            if isinstance(change, dict) and isinstance(change.get('id'), str):
                self.changes.setdefault(change['id'], change)
        found = {}
        for change_id, change in self.changes.items():
            if change.get('status') not in ledger_module.LIVE_STATUSES or not isinstance(change.get('operations'), list):
                continue
            stamp = (str(change.get('appliedAt') or change.get('createdAt') or ''), change_id)
            for op in change['operations']:
                if not isinstance(op, dict) or op.get('entity') != 'node' or op.get('action') != 'create':
                    continue
                target = op.get('targetId')
                if isinstance(target, str) and (target not in found or found[target] < stamp):
                    found[target] = stamp
        self.creating = {node_id: stamp[1] for node_id, stamp in found.items()}


def records(ctx, cache):
    """(Records of the snapshot `cache` holds, built now). Read once per generation and snapshot hash."""
    stamp = (cache.generation, cache.snapshot_hash)
    kept = getattr(ctx, 'change_records', None)
    if kept is not None and kept[0] == stamp:
        return kept[1], False
    with project_access(ctx.store, mode='read') as root:
        raw = gui_review.read_changes(root)
    ctx.change_records = (stamp, Records(raw))
    return ctx.change_records[1], True


# --- the history table ------------------------------------------------------------------------------------

class HistoryTable:
    """What the routes read of one history state: every entry in Core's order, and what is counted from it."""

    def __init__(self, history):
        self.history = history
        self.items, offset = [], 0
        while True:
            page = history.list_changes(limit=STEP, offset=offset)
            self.items += page['items']
            if not page['hasMore']:
                break
            offset += STEP
        self.by_id = {item['changeSetId']: item for item in self.items}
        self.records = [item for item in self.items if item['source'] == 'changeset']
        # The newest committed write of each Node: its entry and, of that entry, the last operation that wrote it.
        self.writes = {}
        for item in self.items:
            if item['executionStatus'] != 'committed':
                continue
            wrote = {}
            for op in item['operations']:
                if op['entity'] == 'node' and op['action'] in WRITES:
                    wrote[op['targetId']] = op
            for node_id, op in wrote.items():
                self.writes.setdefault(node_id, (item, op))
        self.nodes = {}  # Node ID -> [(entry, roles)]: every entry that names the Node, as `inspan log --node` lists them (named ones only)
        self.traces = {}  # ChangeSet ID -> the fields of its trace that ChangeSet Focus shows

    def of_node(self, node_id):
        """[(entry, roles)] of every entry that names `node_id` in a role, in Core's order (Core's role pass, kept)."""
        if node_id in self.nodes:
            return self.nodes[node_id]
        found, offset = [], 0
        while True:
            page = self.history.list_changes(node_id=node_id, limit=STEP, offset=offset)
            found += [(self.by_id[item['changeSetId']], item['matches']) for item in page['items']]
            if not page['hasMore']:
                break
            offset += STEP
        if found:  # an ID no entry names keeps nothing: what a client asks for does not grow the table (Core keeps the roles)
            self.nodes[node_id] = found
        return found

    def trace(self, change_id):
        """{reverts: {to, by}, warnings} of one entry, from `inspan trace` (HistoryQuery.trace), read once."""
        if change_id not in self.traces:
            found = self.history.trace(change_id, summary=True)
            links = [link for link in found['relatedChangeSets'] if link['type'] == 'reverts']
            to = next(({'id': link['to'], 'available': link['targetAvailable']} for link in links if link['from'] == change_id), None)
            self.traces[change_id] = {'to': to, 'by': [link['from'] for link in links if link['to'] == change_id and link['from'] != change_id],
                                      'warnings': list(found['warnings'])}
        return self.traces[change_id]


@contextmanager
def table_of(ctx):
    """(HistoryTable of the current history state, built now) inside one read gate (gui_api._history)."""
    with gui_api._history(ctx) as history:
        table = getattr(ctx, 'history_table', None)
        built = table is None or table.history is not history
        if built:
            table = ctx.history_table = HistoryTable(history)
        yield table, built


def request_hash(item):
    """The requestHash of an entry: of its committed attempt, else of its newest one; None without a journal."""
    runs = item['transactions']
    run = next((run for run in runs if run['status'] == 'committed'), runs[0] if runs else None)
    return run['requestHash'] if run else None


def approval_of(item, chars=None):
    approval = item.get('approval') or {}
    approver = approval.get('approvedBy')
    return {'status': approval.get('status'), 'approvedBy': gui_focus._head(approver, gui_find._within(chars, ID_CHARS)) if approver else None,
            'approvedAt': approval.get('approvedAt'), 'approvedVia': approval.get('approvedVia')}


def _trigger(item, chars=None):
    trigger = item['trigger']
    return {'entity': trigger['entity'], 'targetId': gui_focus._head(trigger['targetId'], ID_CHARS),
            'reason': gui_focus._head(trigger['reason'], gui_find._within(chars, TEXT_CHARS))}


# --- the card's last-ChangeSet line -----------------------------------------------------------------------

def last_write(table, node_id):
    """{change, approval, error} of the line: the newest committed entry that wrote the Node's record (WRITES)."""
    found = table.writes.get(node_id)
    if found is None:
        return {'change': None, 'approval': None, 'error': None}
    item, op = found
    return {'change': {'id': item['changeSetId'], 'status': item['status'], 'executionStatus': item['executionStatus'],
                       'appliedAt': item.get('appliedAt'), 'occurredAt': item['occurredAt'], 'action': op['action']},
            'approval': approval_of(item), 'error': None}


# --- GET /api/focus/change/{id} ---------------------------------------------------------------------------

def _stamp(answer):
    return (answer['gui']['generation'], answer['gui']['snapshotHash'])


def _gui(cache, built, started):
    return {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cached': not built,
            'elapsedMs': round((time.perf_counter() - started) * 1000, 1)}


def _order(value, values):
    return (values.index(value), '') if value in values else (len(values), value)


def operation_groups(item):
    """[((entity, action), [operation])] of an entry, groups in ENTITIES and ACTIONS order, operations in the ChangeSet's order."""
    groups = {}
    for op in item['operations']:
        groups.setdefault((op['entity'], op['action']), []).append(op)
    return sorted(groups.items(), key=lambda pair: (_order(pair[0][0], ENTITIES), _order(pair[0][1], ACTIONS)))


def _end(query, node_id):
    node = query.nodes.get(node_id)
    return {'id': node_id, 'key': gui_focus._head(node['key'], gui_focus.KEY_CHARS) if node else None, 'layer': node['layer'] if node else None}


def target_row(query, op, chars=None):
    """What one operation's target is now: a readable Node, file or Edge, or `readable: false` (gone, or a view, config, trash)."""
    target = op['targetId']
    row = {'id': gui_focus._head(target, ID_CHARS), 'readable': False, 'node': None, 'edge': None, 'file': None}
    if op['entity'] == 'node' and target in query.nodes:
        node = query.nodes[target]
        row.update(readable=True, node={'key': gui_focus._head(node['key'], gui_focus.KEY_CHARS), 'title': gui_focus._head(node['title'], chars),
                                        'layer': node['layer']})
    elif op['entity'] == 'artifact' and target in query.artifacts:
        row.update(readable=True, file={'path': gui_focus._tail(query.artifacts[target]['path'], gui_find._within(chars, gui_find.PATH_CHARS))})
    elif op['entity'] == 'edge' and target in query.edges:
        edge = query.edges[target]
        row.update(readable=True, edge={'type': edge['type'], 'status': edge['status'], 'from': _end(query, edge['from']), 'to': _end(query, edge['to'])})
    return row


def _attempt(run, chars=None):
    error = run.get('error')
    return {'transactionId': run['transactionId'], 'status': run['status'], 'createdAt': run['createdAt'], 'requestHash': run['requestHash'],
            'error': gui_focus._head(str(error.get('code') if isinstance(error, dict) else error), gui_find._within(chars, ID_CHARS)) if error else None}


def _change_parts(ctx, change_id):
    """(cache, table, built, entry, trace): the entry of `change_id` and its trace; NotFoundError for an ID the history does not have."""
    cache = ctx.cache.current()
    with table_of(ctx) as (table, built):
        item = table.by_id.get(change_id)
        if item is None:
            raise NotFoundError(f'unknown ChangeSet {change_id}')
        trace = table.trace(change_id)
    return cache, table, built, item, trace


def focus_change(ctx, change_id):
    """GET /api/focus/change/{id}: {result: {target, trigger, approval, requestHash, attempts, reverts, operations, impacts, warnings, batch, cli, cut}, gui}.

    One history entry (a ChangeSet record, a committed journal's copy or a rolled-back attempt) as
    `inspan trace <id>` prints it. At most FOCUS_BYTES bytes: texts are cut first (gui_focus.CUT_CHARS),
    then the rows of every list (ROW_STEPS); counts are never cut and `cut` says what was. The operations carry
    GROUPS_MAX groups (the lines of a Focus answer); `groupsTotal` counts every group, `more` names each group left
    out with its total (the group route lists its rows) and `cut.groups` says how many groups were carried.
    """
    return gui_find._of_one_snapshot(ctx, _focus_change, change_id, stamp=_stamp)


def _focus_change(ctx, started, change_id):
    cache, _, built, item, trace = _change_parts(ctx, change_id)
    query = cache.query
    groups = operation_groups(item)
    shown, left = groups[:GROUPS_MAX], groups[GROUPS_MAX:]
    batch = gui_source.batch_of_change(ctx, cache, change_id)
    runs = item['transactions']
    gui = {**_gui(cache, built, started), 'elapsedMs': 0.0}

    def build(rows, chars):
        return {'result': {
            'target': {'id': change_id, 'status': item['status'], 'source': item['source'], 'executionStatus': item['executionStatus'],
                       'createdAt': item['createdAt'], 'appliedAt': item.get('appliedAt'), 'occurredAt': item['occurredAt']},
            'trigger': _trigger(item, chars), 'approval': approval_of(item, chars), 'requestHash': request_hash(item),
            'attempts': {'total': len(runs), 'rows': [_attempt(run, chars) for run in runs[:rows]]},
            'reverts': {'to': trace['to'], 'byTotal': len(trace['by']), 'by': trace['by'][:rows]},
            'operations': {'total': len(item['operations']), 'groupsTotal': len(groups), 'groups': [
                {'entity': entity, 'action': action, 'total': len(ops), 'rows': [target_row(query, op, chars) for op in ops[:rows]]}
                for (entity, action), ops in shown],
                'more': [{'entity': entity, 'action': action, 'total': len(ops)} for (entity, action), ops in left]},
            'impacts': len(item['impactNodeIds']),
            'warnings': {'total': len(trace['warnings']),
                         'rows': [gui_focus._head(text, gui_find._within(chars, TEXT_CHARS)) for text in trace['warnings'][:rows]]},
            'batch': batch, 'cli': ctx.cli('trace', change_id), 'cut': _cut(rows, chars, len(shown) if left else None)},
            'gui': gui}

    answer = gui_lens._fitted(build, gui_source.focus_steps(), FOCUS_BYTES, 'ChangeSet Focus')
    answer['gui'] = _gui(cache, built, started)
    return answer


def _cut(rows, chars, groups=None):
    """`cut` of ChangeSet Focus: gui_source.focus_cut, and `groups` (the operation groups carried) when groups were left out."""
    cut = gui_source.focus_cut(rows, chars)
    return cut if groups is None else {**(cut or {'rows': rows, 'chars': chars}), 'groups': groups}


def focus_change_group(ctx, change_id, group=None, offset=None, limit=None):
    """GET /api/focus/change/{id}/group: {result: {id, group, total, offset, limit, cut, rows}, gui}.

    `group` is `<entity>.<action>` (ENTITIES, ACTIONS), `attempts` or `warnings`; checked before the
    ChangeSet is looked up. A group the entry has nothing in answers with `total` 0.
    """
    allowed = [f'{entity}.{action}' for entity in ENTITIES for action in ACTIONS] + [ATTEMPTS, WARNINGS]
    group = gui_focus._required(group, allowed, 'group')
    offset = gui_api.integer(offset, 'offset', 0, 10 ** 9, 0)
    limit = gui_api.integer(limit, 'limit', 1, gui_focus.PAGE, gui_focus.PAGE)
    return gui_find._of_one_snapshot(ctx, _focus_change_group, change_id, group, offset, limit, stamp=_stamp)


def _focus_change_group(ctx, started, change_id, group, offset, limit):
    cache, _, built, item, trace = _change_parts(ctx, change_id)
    if group == ATTEMPTS:
        rows, row = item['transactions'], _attempt
    elif group == WARNINGS:
        rows, row = trace['warnings'], lambda text, chars: {'text': gui_focus._head(text, gui_find._within(chars, TEXT_CHARS))}  # noqa: E731
    else:
        entity, action = group.split('.')
        rows = [op for op in item['operations'] if (op['entity'], op['action']) == (entity, action)]
        row = lambda op, chars: target_row(cache.query, op, chars)  # noqa: E731
    return gui_source.page_answer({'id': change_id, 'group': group}, rows, row, offset, limit, _gui(cache, built, started),
                                  'a page of a ChangeSet group')


# --- the list `changes` -----------------------------------------------------------------------------------

def change_row(item, why, chars=None):
    """One row of the list `changes`: an entry as `inspan log` lists it, with the counts the page shows."""
    return {'id': item['changeSetId'], 'status': item['status'], 'source': item['source'], 'executionStatus': item['executionStatus'],
            'createdAt': item['createdAt'], 'appliedAt': item.get('appliedAt'), 'occurredAt': item['occurredAt'],
            'trigger': _trigger(item, chars), 'approval': approval_of(item, chars), 'operations': len(item['operations']),
            'impacts': len(item['impactNodeIds']), 'requestHash': request_hash(item), 'why': why}


def changes_entries(ctx, query):
    """(entries, command, field, built) of the list `changes`: an entry is (history entry, why).

    Default: the entries that have a ChangeSet record file (what Home's launcher counts); `every`: every
    entry; `node`: every entry that names the Node in a role (`inspan log --node`). `command` is the CLI
    whose `field` gives the list's total, or None when no CLI gives it.
    """
    with table_of(ctx) as (table, built):
        node_id = query['node']
        if node_id:
            entries = [(item, {'kind': 'roles', 'roles': list(roles)}) for item, roles in table.of_node(node_id)]
            command = ('log', '--node', node_id, '--summary', '--limit', 1)
        elif query['every']:
            entries = [(item, {'kind': 'entry', 'source': item['source']}) for item in table.items]
            command = ('log', '--summary', '--limit', 1)
        else:
            entries = [(item, {'kind': 'record'}) for item in table.records]
            # `inspan log` lists every entry: its total is this list's only while every entry has a record file.
            command = ('log', '--summary', '--limit', 1) if len(table.records) == len(table.items) else None
    return entries, command, 'total' if command else None, built


def changes_title(query):
    return CHANGE_TITLES[2] if query['node'] else CHANGE_TITLES[1] if query['every'] else CHANGE_TITLES[0]
