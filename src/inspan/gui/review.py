"""The review queue, read side: suggested Edges in priority order, lane progress and one Edge's evidence.

Three GET payloads: `find_payload` (GET /api/find?kind=suggested_edges), `summary_payload`
(GET /api/review/summary) and `edge_payload` (GET /api/review/edges/{id}). Nothing here writes. The
queue is read from the snapshot the server's ModelCache holds and from the records of the work folder
(gui_sessions): an Edge that a prepared batch holds is in the `batched` view, a suggested Edge with a
defer in force is in `deferred`, and neither is in the queue, in the number on the tab or in what is
left of a lane.

Words: a lane is (from layer, to layer, Edge type), a hub is the `to` Node of a row. Only readable
Edges between two readable Nodes are rows; broken Edge records, detached Edges and Artifact bindings
are not.

The order is the server's and is the same for one snapshot whatever the page or the narrowing:
`related_to` last, to layer, from layer, type name, the hub's largest gain, the row's gain, Edge ID.
The gain of an Edge is counted by Core's own impact search (`ModelQuery.impact` with its `edges`
argument), whether confirming it alone would close a cycle is read from the same search (`closesCycle`),
and a cycle among given Edges is found by Core's own check (`proposal_compiler.cycle_path`): no
propagation or cycle rule is repeated here. Everything is computed once per model snapshot generation (`ReviewIndex`),
in two parts: the lane counts and whether a batch could be prepared when the snapshot is first asked
about (no impact search: the summary is read on every page load), the gains and the orders on the
first list or evidence request. What depends on the work folder (which Edge is in which view, what is
left of a lane, the orders) is computed again when a record there came, went or changed; the gains are
not. The server serializes requests with CORE_GATE, so the index needs no lock.
"""
import re
import time

from ..core.inferred_record import standing, open_inferred

from . import api as gui_api
from . import overview as gui_overview
from . import reach as gui_reach
from . import search as gui_search
from . import sessions as gui_sessions
from ..intake import ledger as ledger_module
from ..core.bulk_input import whole_file_ids
from ..core.query import InputFileError, NotFoundError
from ..core.model_store import StoreError, decode_json, project_access, safe_path
from ..core.proposal_compiler import cycle_edges, cycle_path

REVIEW_BATCH_MAX = gui_sessions.REVIEW_BATCH_MAX  # decisions one prepared batch may hold; the summary carries it to the page
PAGE = 50  # rows one page carries at most
REASON_CHARS = 240  # characters of an Edge's reason a list row carries
SECTION_LIMIT = 100  # evidence sections one answer carries
UNIT_LIMIT = 50  # unit names one evidence file carries
KINDS = ('suggested_edges',)
VIEWS = ('queue', 'deferred', 'batched', 'rejected')
VIEW_STATUS = {'queue': 'suggested', 'rejected': 'rejected'}  # the status `inspan edges` lists for a view (the two others: suggested)
EDGE_TYPES = ('depends_on', 'implements', 'verifies', 'constrained_by', 'related_to')
RELATED = 'related_to'  # confirming it changes no impact, so its lanes come last
FIND_ARGS = ('kind', 'view', 'pair', 'type', 'node', 'limit', 'offset', 'reach')
NODE_SUMMARY = ('id', 'key', 'title', 'layer', 'type', 'lifecycle')
NODE_ID = re.compile(r'[A-Za-z0-9_-]{3,80}')  # as gui_server.ID
PAIR = re.compile(r'(L[0-6])-(L[0-6])')
# The argument `reach`: <dir>.<target Node ID>.<Node ID>, the path of the reach of `target` to the Node (gui_reach).
REACH = re.compile(r'(down|up)\.([A-Za-z0-9_-]{3,80})\.([A-Za-z0-9_-]{3,80})')
REACH_ALONE = ('pair', 'type', 'node')  # what `reach` is never given with
STATUSES = ('suggested', 'confirmed', 'rejected')
SECTION_FIELDS = ('id', 'fileId', 'path', 'anchor', 'headingPath')  # what an evidence section keeps of an index section
CONTENT_CODES = ('INVALID_INDEX', 'INVALID_LEDGER')  # coded refusals that speak of what the index or the ledger holds


def impact_ids(query, node_id, edges=None):
    """Node IDs `ModelQuery.impact` lists for a change of `node_id`, over `edges` instead of the model's when given."""
    return {item['nodeId'] for item in query.impact(node_id, include_edge_ids=False, edges=edges)}


def lane_of(query, edge):
    """(from layer, to layer, type) of an Edge."""
    return (*gui_api._edge_layers(query, edge), edge['type'])


def lane_id(lane):
    return '-'.join(lane)


def lane_key(lane):
    """Sort keys 1 to 4: `related_to` last, to layer, from layer, type name."""
    source, target, kind = lane
    return (kind == RELATED, gui_api.EDGE_LAYERS.index(target), gui_api.EDGE_LAYERS.index(source), kind)


def _node(node):
    return {**{key: node[key] for key in NODE_SUMMARY}, 'standing': standing(node)}


def _confirmed(edge):
    return {**edge, 'status': 'confirmed'}


def read_changes(root):
    """{path: bytes} of the ChangeSet records: the `changes/` part of `model_store.read_snapshot`, read the same way.

    The caller holds the read gate. The model records are not read again: with them this read grows with the
    whole model, and only the ChangeSets are needed here.
    """
    found = {}
    for path in sorted(safe_path(root, 'changes').glob('*.json')):
        relative = path.relative_to(root).as_posix()
        found[relative] = safe_path(root, relative).read_bytes()
    return found


def content_error(exc):
    """Whether a failed read of the ledger and the index is a matter of what the two files hold.

    True for text that is no JSON, a document of another shape, a field that is missing. False when the
    cause may lie outside the two files' content: a file or the `--root` folder that is away or cannot be
    opened (any OSError, a missing input file, FOLDER_MISSING), and any coded refusal not known to be
    about the content.
    """
    if isinstance(exc, (OSError, InputFileError)):
        return False
    code = getattr(exc, 'code', None)
    return code is None or code in CONTENT_CODES


def creating_changesets(snapshot):
    """{Edge ID: {id, appliedAt, createdAt, summary, operationId, sourceRefs}} of the ChangeSets that created Edges.

    Read from the live ChangeSet records among `snapshot` ({path: bytes}; other paths are passed over). An
    Edge created more than once (deleted and created again) is given to the latest applied one. A ChangeSet
    file that cannot be read is skipped: `inspan validate` reports it, and its Edges answer without a ChangeSet.
    """
    found = {}
    for path, raw in snapshot.items():
        if not path.startswith('changes/'):
            continue
        try:
            change = decode_json(raw)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(change, dict) or change.get('status') not in ledger_module.LIVE_STATUSES:
            continue
        stamp = (str(change.get('appliedAt') or change.get('createdAt') or ''), str(change.get('id')))
        for op in change.get('operations') or ():
            if not isinstance(op, dict) or op.get('entity') != 'edge' or op.get('action') != 'create':
                continue
            target = op.get('targetId')
            if not isinstance(target, str) or (target in found and found[target][0] > stamp):
                continue
            refs = op.get('sourceRefs')
            found[target] = (stamp, {
                'id': change.get('id'), 'appliedAt': change.get('appliedAt'), 'createdAt': change.get('createdAt'),
                'summary': (change.get('trigger') or {}).get('reason'), 'operationId': op.get('id'),
                'sourceRefs': [ref for ref in refs if isinstance(ref, str)] if isinstance(refs, list) else []})
    return {target: entry for target, (_, entry) in found.items()}


def change_batches(ledger):
    """{ChangeSet ID: the ledger's batch record that made it}, by `ledger.expected_change_set_id`: the one rule of the GUI.

    A batch made the ChangeSet of the Proposal it links, and of each Proposal it dropped (`retiredProposalIds`:
    dropped, yet that ChangeSet may be applied). The batch that links a Proposal now wins over one that dropped
    it; of two that dropped it, the first in the ledger; of two that link it, the later in the ledger.
    """
    found = {}
    for batch in ledger['batches']:
        for proposal_id in batch.get('retiredProposalIds', ()):
            found.setdefault(ledger_module.expected_change_set_id(proposal_id), batch)
        if batch.get('proposalId'):
            found[ledger_module.expected_change_set_id(batch['proposalId'])] = batch
    return found


class ReviewIndex:
    """What the review routes read of one model snapshot, each part computed once per generation (as gui_search.SearchIndex).

    `current` counts at once what the summary shows: `listed` holds the Edges of each view and `summary`
    the lane counts and whether a batch could be prepared. No impact search runs for it. `ranked` computes
    the rest on the first list or evidence request of the snapshot: `facts` holds (gain, fillsEmpty) of
    every Edge of a view, `now` the impact of each Node asked about (the `to` Node of a row
    for its gain, the `from` Node for `closesCycle`), `orders` the rows of each view in priority order.
    The creating ChangeSets are read on the first evidence request of a generation, the ledger tables on
    the first one that has a ledger; a list request reads neither.

    The views also depend on the work folder (`work`, a gui_sessions.WorkState): `listed`, `summary` and
    `orders` are of one snapshot and one state of that folder, and are made again when either moved.
    `facts` and `now` are of the snapshot alone, so a new session or defer costs no impact search.
    """

    def __init__(self):
        self.stamp = None
        self.work = None  # the stamp of the WorkState the views were split for
        self.built = False  # whether this request computed a part of the snapshot's tables (`gui.cached` is its opposite)
        self.query = None
        self.edges, self.position, self.pairs, self.listed = [], {}, {}, {}
        self.now, self.facts, self.orders, self.summary = {}, {}, None, None
        self.counts, self.validation, self.blocked = {}, None, None
        self.creators = None
        self.sources = None  # (key, tables, error) of the server's ledger and index, once they were read

    def current(self, cache, work):
        stamp = (cache.generation, cache.snapshot_hash)
        self.built = False
        if self.stamp != stamp:
            self.stamp = self.work = None  # a build that fails half way leaves no table behind
            self._build(cache)
            self.stamp, self.built = stamp, True
        if self.work != work.stamp:
            self.work = None
            self._split(work)
            self.work = work.stamp
        return self

    def _build(self, cache):
        """What the summary needs of a new snapshot alone. Every table of the snapshot before is dropped."""
        query = self.query = cache.query
        self.edges = list(query.edges.values())
        self.position = {edge['id']: at for at, edge in enumerate(self.edges)}
        self.pairs, self.now, self.facts, self.orders, self.creators, self.sources = {}, {}, {}, None, None, None
        for edge in self.edges:
            self.pairs.setdefault((edge['from'], edge['to']), []).append(edge)
        self.counts = {}
        for edge in self.edges:
            if edge['status'] in STATUSES:
                self.counts.setdefault(lane_of(query, edge), dict.fromkeys(STATUSES, 0))[edge['status']] += 1
        self.validation = gui_api.validation_status(cache)
        self.blocked = None
        if self.validation == 'failed':
            self.blocked = {'reason': 'invalid_model', 'errors': len(cache.checked.errors)}
        else:
            cycle = cycle_path(self.edges)
            if cycle is not None:
                self.blocked = {'reason': 'confirmed_cycle', 'nodeIds': cycle, 'nodeKeys': gui_sessions.node_keys(query, cycle),
                                'edgeIds': [edge['id'] for edge in cycle_edges(cycle, self.edges)]}

    def _split(self, work):
        """The Edges of each view, and the summary, for the work folder as `work` read it.

        An Edge a session holds is in `batched`, whatever its status. Of the others a suggested Edge is in
        `deferred` when a defer is in force for it, else in `queue`, and a rejected one is in `rejected`.
        """
        self.listed = {view: [] for view in VIEWS}
        for edge in self.edges:
            if edge['id'] in work.held:
                self.listed['batched'].append(edge)
            elif edge['status'] == 'suggested':
                self.listed['deferred' if edge['id'] in work.deferred else 'queue'].append(edge)
            elif edge['status'] == 'rejected':
                self.listed['rejected'].append(edge)
        self.orders = None
        self.summary = self._summary()

    def ranked(self):
        """{view: its rows in priority order}. The first call of a snapshot computes every gain; every order is made
        again when the work folder moved."""
        if self.orders is None:
            self.orders = {view: self.ordered(edges) if edges else [] for view, edges in self.listed.items()}
            self.built = True
        return self.orders

    def impact_now(self, node_id):
        """`impact(node_id)` on the model as it is: one search per Node and snapshot."""
        if node_id not in self.now:
            self.now[node_id] = impact_ids(self.query, node_id)
        return self.now[node_id]

    def gain(self, edge):
        """(gain, fillsEmpty) of one Edge.

        gain: the Nodes `impact(to)` lists with this Edge alone turned confirmed that it does not list now.
        fillsEmpty: `impact(to)` is empty now and the Edge would add to it.
        """
        if edge['id'] not in self.facts:
            target = edge['to']
            now, at = self.impact_now(target), self.position[edge['id']]
            self.edges[at] = _confirmed(edge)  # this Edge alone: every other Edge stays as the model has it
            try:
                gained = len(impact_ids(self.query, target, self.edges) - now)
            finally:
                self.edges[at] = edge
            self.facts[edge['id']] = (gained, bool(gained) and not now)
        return self.facts[edge['id']]

    def reverses(self, edge):
        """The Edges that run the other way between the same two Nodes: [{id, type, status, cycle}].

        `cycle`: the two Edges, both confirmed, are a confirmed dependency cycle by Core's own check.
        Those first, then by Edge ID.
        """
        found = [{'id': other['id'], 'type': other['type'], 'status': other['status'],
                  'cycle': cycle_path([_confirmed(edge), _confirmed(other)]) is not None}
                 for other in self.pairs.get((edge['to'], edge['from']), ()) if other['id'] != edge['id']]
        return sorted(found, key=lambda item: (not item['cycle'], item['id']))

    def closes_cycle(self, edge):
        """Whether confirming this Edge alone would close a dependency cycle through the Edges that are confirmed now.

        True when the Edge carries impact (it is not `related_to`) and its `to` Node already depends on its
        `from` Node over confirmed Edges, a confirmed Edge straight back included: `to` is then among
        `impact(from)`, and Core's compile refuses the confirmation as a new confirmed dependency cycle.
        For an Edge that is confirmed already it says that the Edge lies on a confirmed cycle.
        """
        return edge['type'] != RELATED and edge['to'] in self.impact_now(edge['from'])

    def row(self, edge):
        """One Edge as a list row, without the fields that belong to an order (hubGain, hubRows, why)."""
        query = self.query
        gained, fills = self.gain(edge)
        reverses = self.reverses(edge)
        reason = edge['reason']
        return {'id': edge['id'], 'revision': edge['revision'], 'type': edge['type'], 'status': edge['status'],
                'from': _node(query.nodes[edge['from']]), 'to': _node(query.nodes[edge['to']]),
                'reason': reason[:REASON_CHARS], 'reasonTruncated': len(reason) > REASON_CHARS,
                'gain': gained, 'fillsEmpty': fills, 'closesCycle': self.closes_cycle(edge),
                'reverse': reverses[0] if reverses else None, 'reverseOthers': reverses[1:],
                'hub': edge['to'], 'lane': lane_id(lane_of(query, edge))}

    def ordered(self, edges):
        """Rows of these Edges in priority order (the seven sort keys), each with `hubGain` and `why`.

        `hubGain` is the largest gain among the given Edges of the same lane and hub, so the rows of one
        hub stay together inside their lane and the hub with the most to gain comes first.
        """
        rows = [(lane_of(self.query, edge), self.row(edge)) for edge in edges]
        hub_gain = {}
        for lane, row in rows:
            key = (lane, row['hub'])
            hub_gain[key] = max(hub_gain.get(key, 0), row['gain'])
        for lane, row in rows:
            row['hubGain'] = hub_gain[(lane, row['hub'])]
            row['why'] = (['related_last' if lane[2] == RELATED else 'propagates'] +
                          (['hub_gain'] if row['hubGain'] > 0 else []) + (['gain'] if row['gain'] > 0 else []))
        rows.sort(key=lambda item: (lane_key(item[0]), -item[1]['hubGain'], item[1]['hub'], -item[1]['gain'],
                                    item[1]['id']))
        return [row for _, row in rows]

    def _summary(self):
        """Lane counts in priority order, per-view totals, and whether a batch could be prepared on this model.

        Counted from the Edges and the views alone: no gain and no order is needed, so no impact search runs
        here. `total` and a lane's `remaining` count the queue: suggested Edges that no session holds and
        that are not deferred. A lane's other numbers are the model's.
        """
        counts = self.counts
        remaining = {}
        for edge in self.listed['queue']:
            lane = lane_of(self.query, edge)
            remaining[lane] = remaining.get(lane, 0) + 1
        lanes, place = [], 0
        for lane in sorted(counts, key=lane_key):
            found = counts[lane]
            left = remaining.get(lane, 0)
            place += bool(left)
            lanes.append({'id': lane_id(lane), 'from': lane[0], 'to': lane[1], 'type': lane[2], **found,
                          'remaining': left,
                          'progress': round((found['confirmed'] + found['rejected']) / sum(found.values()), 4),
                          'place': place if left else None})
        views = {view: len(self.listed[view]) for view in VIEWS}
        return {'total': views['queue'], 'batchMax': REVIEW_BATCH_MAX, 'views': views, 'canPrepare': self.blocked is None,
                'prepareBlocked': self.blocked, 'validation': self.validation, 'lanes': lanes}

    def creator(self, ctx, cache, edge_id):
        """The ChangeSet that created an Edge (`creating_changesets`), or None; the table is read once per generation.

        The table is kept only when the store still shows the stat signature the model cache read its snapshot
        with (the probe that cache trusts); otherwise this request is answered and the next one reads again.
        """
        if self.creators is None:
            with project_access(ctx.store, mode='read') as root:
                unmoved = gui_api.signature(root) == cache.signature
                table = creating_changesets(read_changes(root))
            if not unmoved:
                return table.get(edge_id)
            self.creators = table
        return self.creators.get(edge_id)

    def source_tables(self, bulk):
        """(tables, error) of the server's ledger and index, read once per model snapshot and again when one of the two files changed.

        tables: `targets` (sourceRefs token to cited section IDs, `ledger.citation_targets`), `sections`
        ({id: {id, fileId, path, anchor, headingPath}}), `whole` (file IDs held as one section), `batches`
        (ChangeSet ID to {batchId, sectionIds} of the batch that made it, by `ledger.expected_change_set_id`: the
        batch that links the Proposal, else the first that dropped it, as the ledger itself ties them),
        `root` (the index root, which says where a file lies) and `files` (registered Artifacts by path).
        A ledger or index that cannot be read is an error in the answer, not a failed request. An error of
        the content of the two files (`content_error`) is kept under the same key as tables that were read:
        it cannot change while the model and the two files do not, and the files are not parsed again for
        every request. Any other error is not kept: its cause may lie outside the two files (the `--root`
        folder away for a moment), so the next request reads again.
        """
        key = (self.stamp, tuple(str(item) for item in bulk), gui_search._stat(bulk[0]), gui_search._stat(bulk[1]))
        if self.sources is None or self.sources[0] != key:
            self.sources = None
            try:
                _, _, ledger, index, _ = gui_overview._bulk_documents(bulk)
                batches = {change_id: {'batchId': batch['batchId'], 'sectionIds': list(batch.get('sectionIds', ()))}
                           for change_id, batch in change_batches(ledger).items()}
                tables = {'targets': ledger_module.citation_targets(index, ledger), 'root': {'root': index['root']},
                          'sections': {section['id']: {key: section[key] for key in SECTION_FIELDS}
                                       for section in index['sections']},
                          'whole': whole_file_ids(index), 'batches': batches,
                          'files': ledger_module._artifacts_by_path(self.query)}
            except StoreError:
                raise  # busy or recovery: the whole request answers as any other read, and nothing is remembered
            except (ValueError, OSError, KeyError, TypeError) as exc:  # a moved or invalid ledger: the Edge still answers
                error = {'code': getattr(exc, 'code', 'INVALID_INPUT'), 'message': str(exc)}
                if not content_error(exc):
                    return None, error
                self.sources = (key, None, error)
            else:
                self.sources = (key, tables, None)
        return self.sources[1], self.sources[2]


def review_index(ctx):
    index = getattr(ctx, 'review_index', None)
    if index is None:
        index = ctx.review_index = ReviewIndex()
    return index


def current_index(ctx, cache, work=None):
    """The index of this snapshot, split by what the work folder holds now (sessions and defers)."""
    return review_index(ctx).current(cache, work or gui_sessions.work_state(ctx, cache))


def _gui(cache, index, started):
    return {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cached': not index.built,
            'elapsedMs': round((time.perf_counter() - started) * 1000, 1)}


def find_payload(ctx, kind=None, view=None, pair=None, type=None, node=None, limit=None, offset=None, reach=None):
    """GET /api/find: one page of a list. Its one kind so far is `suggested_edges`, the review queue.

    `view` picks the list: `queue` (suggested Edges to decide), `deferred` (suggested Edges with a defer in
    force; a row carries `defer`: its note and time), `batched` (Edges a session holds; a row carries
    `session`: its ID, state and decision), `rejected` (rejected Edges). `pair` (Lx-Ly, from layer and to
    layer), `type` and `node` (an end Node) leave rows out of the view's fixed order; they never change it.
    `reach` (<dir>.<target>.<node>, given alone) keeps the rows whose Edge is a suggested Edge of the path of
    the reach of `target` in direction `dir` to `node` (gui_reach.Reach.path), in the order of that path:
    nearest the target first. A Node the reach does not hold has no path, so its list is empty.
    """
    if kind not in KINDS:
        raise ValueError(f'kind must be one of: {", ".join(KINDS)}')
    path = None
    if reach is not None:  # an empty value too: the argument is never blank
        path = REACH.fullmatch(reach)
        if not path:
            raise ValueError('reach must be <dir>.<target Node ID>.<Node ID> with dir one of: down, up')
        if pair or type or node:
            raise ValueError(f'reach is given alone: not with {", ".join(REACH_ALONE[:-1])} or {REACH_ALONE[-1]}')
    view = gui_api._choice(view or None, VIEWS, 'view') or VIEWS[0]
    kind_of_edge = gui_api._choice(type or None, EDGE_TYPES, 'type')
    layers = None
    if pair:
        match = PAIR.fullmatch(pair)
        if not match:
            raise ValueError('pair must be Lx-Ly with layers L0..L6, from layer first')
        layers = match.groups()
    if node and not NODE_ID.fullmatch(node):
        raise ValueError('node must be a Node ID')
    limit = gui_api.integer(limit, 'limit', 0, PAGE, PAGE)
    offset = gui_api.integer(offset, 'offset', 0, 10 ** 9, 0)
    started = time.perf_counter()
    cache = ctx.cache.current()
    if node:
        cache.query.get_node(node)  # an unknown ID is NOT_FOUND, not an empty list
    wanted = None
    if path:
        direction, target, end = path.groups()
        cache.query.get_node(end)
        found = gui_reach.reach_index(ctx).current(ctx, cache).reach(target, direction).path(end)
        wanted = {edge['id']: at for at, edge in enumerate(found) if edge['status'] == 'suggested'}
    work = gui_sessions.work_state(ctx, cache)
    index = current_index(ctx, cache, work)
    rows = [row for row in index.ranked().get(view, ())
            if (not layers or (row['from']['layer'], row['to']['layer']) == layers)
            and (not kind_of_edge or row['type'] == kind_of_edge)
            and (not node or node in (row['from']['id'], row['to']['id']))]
    if wanted is not None:
        rows = sorted((row for row in rows if row['id'] in wanted), key=lambda row: wanted[row['id']])
    groups, lanes = {}, {}
    for row in rows:
        key = (row['lane'], row['hub'])
        groups[key] = groups.get(key, 0) + 1
        lanes[row['lane']] = lanes.get(row['lane'], 0) + 1
    items = [{**row, 'hubRows': groups[(row['lane'], row['hub'])]} for row in rows[offset:offset + limit]]
    for row in items:
        if view == 'batched':
            row['session'] = {key: work.held[row['id']][key] for key in ('id', 'state', 'decision')}
        elif view == 'deferred':
            row['defer'] = dict(work.deferred[row['id']])
    status = VIEW_STATUS.get(view, VIEW_STATUS['queue'])
    return {'result': {'kind': kind, 'view': view, 'items': items, 'total': len(rows), 'limit': limit, 'offset': offset,
                       'lanes': [{'id': lane, 'rows': count} for lane, count in lanes.items()]},
            'gui': {**_gui(cache, index, started), 'cli': ctx.cli('edges', '--status', status)}}


def summary_payload(ctx):
    """GET /api/review/summary: the badge number, the lanes with their progress, and whether a batch could be prepared."""
    started = time.perf_counter()
    cache = ctx.cache.current()
    index = current_index(ctx, cache)
    return {'result': index.summary,
            'gui': {**_gui(cache, index, started),
                    'cli': {'validate': ctx.cli('validate'), 'edges': ctx.cli('edges', '--status', 'suggested')}}}


def _section(tables, store, section):
    """One evidence section. A file held as one section is named by its path and its unit names only."""
    whole = section['fileId'] in tables['whole']
    artifact = tables['files'].get(ledger_module._app_path(tables['root'], store, section['path']))
    names = [unit['name'] for unit in (artifact or {}).get('units', ()) if unit.get('name')]
    return {'id': section['id'], 'path': section['path'], 'anchor': section['anchor'],
            'headingPath': section['headingPath'], 'wholeFile': whole,
            'artifactId': artifact['id'] if artifact else None, 'units': names[:UNIT_LIMIT], 'unitTotal': len(names)}


def evidence(ctx, index, creator, bulk=None):
    """Where the creating operation's `sourceRefs` point, or, when it has none, the sections of the batch that made the ChangeSet.

    Sections can be named only with the server's ledger and index (`bulk`, from `inspan gui --ledger --index`).
    Without them every `sourceRefs` item is listed as written and there is no fallback.
    """
    refs = creator['sourceRefs'] if creator else []
    found = {'ledger': bulk is not None, 'fallback': False, 'batchId': None, 'sections': [],
             'sectionTotal': 0, 'unresolved': list(refs), 'error': None}
    if bulk is None:
        return found
    tables, error = index.source_tables(bulk)
    if tables is None:
        found['error'] = error
        return found
    targets, sections = tables['targets'], tables['sections']
    batch = tables['batches'].get(creator['id']) if creator else None
    if batch is not None:
        found['batchId'] = batch['batchId']
    ids = {}
    if refs:
        found['unresolved'] = []
        for ref in refs:
            # An item of white space only has no token to look up (Core takes such an item): it names nothing.
            cited = targets.get(ledger_module._cited_section(ref), ()) if ref.strip() else ()
            ids.update(dict.fromkeys(cited))
            if not cited:
                found['unresolved'].append(ref)
    elif batch is not None:
        found['fallback'] = True
        for section_id in batch['sectionIds']:
            ids.update(dict.fromkeys(targets.get(section_id, ())))
    known = [sections[section_id] for section_id in ids if section_id in sections]
    found.update(sections=[_section(tables, ctx.store, section) for section in known[:SECTION_LIMIT]],
                 sectionTotal=len(known))
    return found


def edge_payload(ctx, edge_id, bulk=None):
    """GET /api/review/edges/{id}: both Nodes, the whole reason, the ChangeSet that created the Edge and its evidence.

    Any readable Edge between two readable Nodes answers, whatever its status. An unknown ID is NOT_FOUND
    (an Artifact binding is not an Edge), and so is an Edge whose end Node is broken or missing.
    `bulk` is the server's (ledger path, index path[, --root folder]) or None.
    """
    cache = ctx.cache.current()
    query = cache.query
    if edge_id in query.detached:
        raise NotFoundError(f'edge {edge_id} is not in the review queue: {query.detached[edge_id]["reason"]}')
    edge = query.get_edge(edge_id)
    index = current_index(ctx, cache)
    index.ranked()  # the gains of a snapshot are computed together, by its first list or evidence request
    row = index.row(edge)
    for side in ('from', 'to'):
        node = query.nodes[edge[side]]
        row[side] = {**row[side], 'revision': node['revision'], 'summary': node.get('summary'), 'content': node['content']}
    row.update(reason=edge['reason'], reasonTruncated=False, origin=edge.get('origin'))
    creator = index.creator(ctx, cache, edge_id)
    change = {key: creator[key] for key in ('id', 'appliedAt', 'createdAt', 'summary', 'operationId')} if creator else None
    cli = {'history': ctx.cli('log', '--entity', 'edge', '--target', edge_id)}
    if change:
        cli['changeSet'] = ctx.cli('trace', change['id'])
    return {'result': {'edge': row, 'changeSet': change, 'sourceRefs': list(creator['sourceRefs']) if creator else [],
                       'evidence': evidence(ctx, index, creator, bulk)},
            'gui': {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cli': cli}}
