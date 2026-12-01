"""Sources in Focus, read side: where a Node came from, document Focus, input batch Focus and three lists.

GET payloads: `focus_source` (GET /api/focus/node/{id}/source: the card's source line and last-ChangeSet line
and the Source lens of one Node) and `focus_source_group` (its group route); `focus_doc` and `focus_doc_group`
(GET /api/focus/doc/{id}: one indexed document of the server's ledger); `focus_batch` and `focus_batch_group`
(GET /api/focus/batch/{id}: one input batch); `focus_file_doc` (GET /api/focus/file/{id}/doc: the document
whose path is a registered file's). The rows of the lists `documents`, `batches` and `questions` of GET
/api/find (gui_find) and the number of Home's launcher `documents` are counted here too, from the same tables.

What the numbers are is Core's: every section state, batch state, exact and approximate citation and
question is `ledger.source_map` of the ledger and index the server was started with (`inspan bulk map`);
the batch of a ChangeSet is the one `ledger.expected_change_set_id` ties to it (gui_review.change_batches);
the ChangeSet that created a Node is read from the ChangeSet records (gui_history.Records). A document and a
registered file are the same file when the index file's path, read from the index root (`--root` applied)
as Core reads it (`ledger._app_path`), equals the Artifact's path (both NFC, case kept: `ledger._artifacts_by_path`).

TIME. `SourceIndex` keeps the parsed ledger and index, the source map and every table below, keyed as
gui_review.ReviewIndex.source_tables keys its tables: the model snapshot, the server's two paths and the
stat (modification time and size) of the two files. The first request of a key reads the source map; every
later one reads the tables. The map itself is the server's one map of those bytes and that snapshot
(gui_overview.BulkCache.get, which `/api/bulk`, `/api/bulk/nodes` and the section search read): whichever of
them comes first computes it, once. The tables keep their own reference to it, so no answer here depends on
that cache's 60-second expiry. A ledger or index whose content cannot be read is remembered under its key;
any other failure is not (its cause may lie outside the two files). Nothing here writes.

Bytes. A Focus answer is at most gui_focus.FOCUS_BYTES as the server sends it, with at most GROUPS_MAX
groups of document sections (the 20 lines of a Focus answer); a page of a group route at most
gui_find.LIST_BYTES. Texts keep their own limits always; when an answer is still too large its texts are
cut to the steps of gui_focus.CUT_CHARS and then its lists to the steps of ROW_STEPS. Counts are never cut.
"""
from pathlib import Path
import time

from . import api as gui_api
from . import find as gui_find
from . import focus as gui_focus
from . import lens as gui_lens
from . import overview as gui_overview
from . import review as gui_review
from . import search as gui_search
from ..intake import ledger as ledger_module
from ..core.bulk_input import whole_file_ids
from ..core.query import LAYERS, NotFoundError
from ..core.history import HistoryError
from ..core.model_store import StoreError

FOCUS_BYTES = gui_focus.FOCUS_BYTES
GROUP_ROWS = gui_focus.GROUP_ROWS
ROW_STEPS = (GROUP_ROWS, 3, 1, 0)  # rows each list of a Focus answer carries at most, tried in this order after the texts
GROUPS_MAX = 20  # document groups the Source lens carries (the 20 lines of a Focus answer); its group route gives every row
BATCH_GROUPS = 12  # document groups of the sections of batch Focus
TEXT_CHARS = 240  # a question, an assumption, a heading path or an error message (a heading path keeps its end)
STATES = ledger_module.STATES  # the six section states, in Core's order
# The states of an input batch (`ledger.source_map`, `inspan bulk status`): reflected, or why not. A ChangeSet of a
# status that is not live gives `status_<status>`.
CHANGE_STATUSES = ('planned', 'awaiting_approval', 'approved', 'applying', 'failed', 'conflicted', 'reverted')
BATCH_STATES = ('reflected', 'not_applied', 'unlinked', 'withdrawn', 'reverted', *(f'status_{status}' for status in CHANGE_STATUSES))
PARTS = ('own', 'file', 'approximate')  # the parts of the Source lens, in their order
SOURCE_GROUP_ARGS = ('part', 'document', 'offset', 'limit')
DOC_GROUPS = (*LAYERS, 'open', *STATES, 'batches', 'questions')
DOC_GROUP_ARGS = ('group', 'offset', 'limit')
BATCH_PARTS = ('sections', 'nodes', 'questions', 'assumptions')
BATCH_GROUP_ARGS = ('group', 'document', 'offset', 'limit')
UNKNOWN = gui_find.UNKNOWN  # (no_ledger, ledger_unreadable): why a ledger answer has none
TRUE = ('true',)
BLOCKING = ('true', 'false')
DOCUMENT_TITLES = ('documents.open', 'documents.every')


# --- the ledger cache -------------------------------------------------------------------------------------

def _by_path(files, ids):
    """`ids` of files in path order (code point), then ID."""
    return sorted(ids, key=lambda file_id: (files[file_id]['path'], file_id))


class Tables:
    """What every answer of this module reads of one ledger, index and model snapshot."""

    def __init__(self, bulk, ledger, index, data, query):
        self.ledger_path, self.revision = str(bulk[0]), ledger['revision']
        self.index_path = str(bulk[1])
        self.data = data
        self.position = {section['id']: number for number, section in enumerate(index['sections'])}
        self.sections = {section['id']: section for section in data['sections']}  # the counted sections
        self.files = {item['fileId']: item for item in data['files']}
        self.whole = whole_file_ids(index)
        self.batches = {batch['batchId']: batch for batch in data['batches']}
        self.records = {batch['batchId']: batch for batch in ledger['batches']}
        self.ledger_order = {batch['batchId']: number for number, batch in enumerate(ledger['batches'])}
        self.of_change = {change_id: batch['batchId'] for change_id, batch in gui_review.change_batches(ledger).items()}
        self.questions = data['questions']
        self._paths = (index, Path(data['project']), query)  # D6, made on first use (`registered`, `at_path`): Home needs none of it
        self._registered = self._at_path = None
        self._citing, self._node_cited = (index, ledger), None  # the Source lens's own part, made on first use (`node_cited`)
        # Lists: batches newest first (the ledger revision they were made in, then the later in the ledger first);
        # questions blocking first, then in the source map's order; documents by their open sections, then path.
        self.batch_order = sorted(self.batches, key=lambda batch_id: (-self.records[batch_id]['revision'], -self.ledger_order[batch_id]))
        self.question_order = sorted(range(len(self.questions)), key=lambda number: (not self.questions[number]['blocking'], number))
        self.doc_batches = {file_id: [] for file_id in self.files}
        for batch_id in self.batch_order:
            for file_id in self.batches[batch_id]['fileIds']:
                if file_id in self.doc_batches:
                    self.doc_batches[file_id].append(batch_id)
        self.doc_questions = {file_id: [] for file_id in self.files}
        for number in self.question_order:
            for file_id in self.questions[number]['fileIds']:
                if file_id in self.doc_questions:
                    self.doc_questions[file_id].append(number)
        self.open = {file_id: sum(item['states'][state] for state in gui_find.OPEN_SECTION_STATES) for file_id, item in self.files.items()}
        self.documents = sorted(self.files, key=lambda file_id: (-self.open[file_id], self.files[file_id]['path'], file_id))
        self.node_counts = {}
        for file_id, item in self.files.items():
            found = [exact for node_id, exact in gui_find.document_nodes(item, data['nodes']) if node_id in query.nodes]
            self.node_counts[file_id] = {'exact': sum(found), 'approximate': len(found) - sum(found)}

    def _match_paths(self):
        # the registered file at each document's path, and the document at each registered file's path, by Core's
        # own rule (ledger._app_path: the index root, --root applied, made relative to the application folder).
        index, store, query = self._paths
        registered = ledger_module._artifacts_by_path(query)

        def app_path(path):
            try:
                return ledger_module._app_path(index, store, path)
            except (OSError, RuntimeError):  # a root that cannot be resolved (a loop of links): no file at that path
                return None
        app_paths = {file_id: app_path(item['path']) for file_id, item in self.files.items()}
        self._registered = {file_id: registered[path]['id'] for file_id, path in app_paths.items() if path in registered}
        self._at_path = {}
        for file_id in _by_path(self.files, self.files):
            if app_paths[file_id] is not None:
                self._at_path.setdefault(app_paths[file_id], file_id)

    @property
    def registered(self):
        """{document ID: the ID of the registered file at its path}."""
        if self._registered is None:
            self._match_paths()
        return self._registered

    @property
    def at_path(self):
        """{application path: the first document (path order) at it}."""
        if self._at_path is None:
            self._match_paths()
        return self._at_path

    def node_cited(self, changes):
        """{Node ID: {section ID}} that a Node operation of the Node cites, of the snapshot's ChangeSet records `changes`.

        Core's own rule, the one `ledger.source_map` makes a Node exact for a section with (the live, non-reverted
        ChangeSets of `ledger._citing_changes`, their Node operations of the actions gui_overview.NODE_ACTIONS, the
        sections `ledger._cited` reads from their sourceRefs through `ledger.citation_targets`). The source map keeps
        one exact entry per section and Node and adds `artifactIds` to it when a bound Artifact's operation cites the
        section as well, so the entry alone cannot tell whether the Node's own operation cites it. Made once a key.
        """
        if self._node_cited is None:
            index, ledger = self._citing
            targets = ledger_module.citation_targets(index, ledger)
            found = {}
            for change in ledger_module._citing_changes(changes):
                for op in change['operations']:
                    if op.get('entity') == 'node' and op.get('action') in gui_overview.NODE_ACTIONS and 'targetId' in op:
                        found.setdefault(op['targetId'], set()).update(ledger_module._cited(op.get('sourceRefs', ()), targets))
            self._node_cited = found
        return self._node_cited

    def sections_of(self, file_id, section_ids):
        return [section_id for section_id in section_ids if self.sections.get(section_id, {}).get('fileId') == file_id]

    def in_index_order(self, section_ids):
        return sorted(section_ids, key=lambda section_id: self.position[section_id])


class SourceIndex:
    """The ledger cache of one server: (key, Tables or None, error or None)."""

    def __init__(self):
        self.entry = None
        self.built = False

    def current(self, ctx, cache, bulk):
        """(Tables, error) of the snapshot `cache` holds and the two files as they are now; `built` says whether this call read them."""
        self.built = False
        key = ((cache.generation, cache.snapshot_hash), tuple(str(item) for item in bulk), gui_search._stat(bulk[0]), gui_search._stat(bulk[1]))
        if self.entry is None or self.entry[0] != key:
            self.entry = None
            self.built = True
            try:
                _, _, ledger, index, raw = gui_overview._bulk_documents(bulk)
                shared = getattr(ctx, 'bulk_cache', None)  # the server's BulkCache (gui_server.App); a bare context has none
                data = (shared.get(ctx, ledger, index, raw, cache.snapshot_hash)[0] if shared is not None
                        else ledger_module.source_map(ledger, index, project=ctx.store))
                tables = Tables(bulk, ledger, index, data, cache.query)
            except StoreError:
                raise  # busy or recovery: the whole request answers as any other read, and nothing is remembered
            except (ValueError, OSError, KeyError, TypeError) as exc:  # a moved or invalid ledger: the answer says so
                error = {'code': getattr(exc, 'code', 'INVALID_INPUT'), 'message': gui_focus._head(str(exc), TEXT_CHARS)}
                if not gui_review.content_error(exc):
                    return None, error
                self.entry = (key, None, error)
            else:
                self.entry = (key, tables, None)
        return self.entry[1], self.entry[2]


def source_index(ctx):
    index = getattr(ctx, 'source_index', None)
    if index is None:
        index = ctx.source_index = SourceIndex()
    return index


FOUND_SECONDS = 60  # how long one look for a ledger (ledger.find_ledger) answers `unavailable`


def found_ledger(ctx):
    """ledger.find_ledger of the server's project from the folder it runs in, looked up at most once a minute.
    A found ledger this server could not read at start (`ledger_left_out`) is not offered again. A server that
    follows its auto-found ledger (gui_server.App.follow_ledger) refreshes `ledger_seen` on each look it makes."""
    if getattr(ctx, 'ledger_left_out', False):
        return {'status': 'left_out'}
    seen = getattr(ctx, 'ledger_seen', None)
    if seen is None or time.monotonic() - seen[0] >= FOUND_SECONDS:
        seen = ctx.ledger_seen = (time.monotonic(), ledger_module.find_ledger(ctx.store, Path.cwd()))
    return seen[1]


def unavailable(ctx, error):
    """Why there is no ledger answer: {state, cli, error}. Without a ledger `cli.main` is the start line that gives one,
    run once this server is stopped: this server's own options (GuiContext.gui_options), and the ledger and index
    only when `inspan gui` would not find them by itself (ledger.find_ledger)."""
    if error is None:
        files = () if found_ledger(ctx)['status'] == 'found' else ('--ledger', '<ledger>', '--index', '<index>')
        return {'state': UNKNOWN[0], 'cli': ctx.cli('gui', *ctx.gui_options(), *files), 'error': None}
    return {'state': UNKNOWN[1], 'cli': None, 'error': error}


def tables_of(ctx, cache, bulk):
    """(Tables or None, why there are none or None, built): the server's ledger tables of this snapshot."""
    if bulk is None:
        return None, unavailable(ctx, None), False
    index = source_index(ctx)
    tables, error = index.current(ctx, cache, bulk)
    return tables, None if tables is not None else unavailable(ctx, error), index.built


def _bulk(ctx):
    return getattr(ctx, 'bulk', None)


# --- shared pieces ----------------------------------------------------------------------------------------

def focus_steps():
    """(rows, chars) in the order they are tried: whole, then the texts cut, then the lists cut with the texts at their shortest."""
    return [(ROW_STEPS[0], None), *((ROW_STEPS[0], chars) for chars in gui_focus.CUT_CHARS),
            *((rows, gui_focus.CUT_CHARS[-1]) for rows in ROW_STEPS[1:])]


def focus_cut(rows, chars):
    return None if (rows, chars) == (ROW_STEPS[0], None) else {'rows': rows, 'chars': chars}


def page_answer(head, rows, row, offset, limit, gui, what):
    """One page of a group route: `limit` rows from `offset`, its texts cut to stay within gui_find.LIST_BYTES."""
    chosen = rows[offset:offset + limit]
    sized = {**gui, 'elapsedMs': 0.0}

    def build(chars):
        return {'result': {**head, 'total': len(rows), 'offset': offset, 'limit': limit, 'cut': gui_find.list_cut(chars),
                           'rows': [row(entry, chars) for entry in chosen]}, 'gui': sized}

    answer = gui_lens._fitted(build, [(None,), *((chars,) for chars in gui_focus.CUT_CHARS)], gui_find.LIST_BYTES, what)
    answer['gui'] = gui
    return answer


def _gui(cache, built, started):
    return {'snapshotHash': cache.snapshot_hash, 'generation': cache.generation, 'cached': not built,
            'elapsedMs': round((time.perf_counter() - started) * 1000, 1)}


def _stamp(answer):
    return (answer['gui']['generation'], answer['gui']['snapshotHash'])


def _text(text, chars):
    return gui_focus._head(text, gui_find._within(chars, TEXT_CHARS))


def _path(path, chars):
    return gui_focus._tail(path, gui_find._within(chars, gui_find.PATH_CHARS))


def _ledger(tables):
    return {'revision': tables.revision, 'path': gui_focus._tail(tables.ledger_path, gui_find.PATH_CHARS)}


def _document(tables, file_id, chars=None):
    item = tables.files[file_id]
    return {'id': file_id, 'path': _path(item['path'], chars), 'classification': item['classification']}


def _short_document(tables, file_id, chars=None):
    return {'id': file_id, 'path': _path(tables.files[file_id]['path'], chars)}


def section_row(tables, section_id, chars=None, node_id=None):
    """A section as a row: {id, heading, wholeFile, state} and `nodes` (its exact Nodes), or `others` (those but `node_id`)."""
    section = tables.sections[section_id]
    row = {'id': section_id, 'heading': gui_focus._tail(' / '.join(section['headingPath']), gui_find._within(chars, TEXT_CHARS)),
           'wholeFile': section['fileId'] in tables.whole, 'state': section['state']}
    exact = section['exactNodeIds']
    if node_id is None:
        row['nodes'] = len(exact)
    else:
        row['others'] = len(exact) - (node_id in exact)
    return row


def node_row(node, exact, chars=None):
    return {**gui_lens._target(node), 'title': gui_focus._head(node['title'], chars), 'exact': exact}


def question_row(question, chars=None):
    return {'id': question['id'], 'batchId': question['batchId'], 'blocking': question['blocking'], 'text': _text(question['text'], chars),
            'batchState': question['batchState'], 'state': question['state']}


def batch_row(tables, batch_id, file_id=None):
    batch = tables.batches[batch_id]
    return {'id': batch_id, 'state': batch['state'], 'proposalId': batch['proposalId'], 'changeSetId': batch['changeSetId'],
            'sections': len(tables.sections_of(file_id, batch['sectionIds']) if file_id else batch['sectionIds'])}


def document_groups(tables, section_ids):
    """[(document ID, [section ID])] of sections: documents in path order, sections in index order."""
    by_file = {}
    for section_id in tables.in_index_order(section_ids):
        by_file.setdefault(tables.sections[section_id]['fileId'], []).append(section_id)
    return [(file_id, by_file[file_id]) for file_id in _by_path(tables.files, by_file)]


# --- the source line and the Source lens of one Node ------------------------------------------------------

def _citation(tables, node_id, file_id=None):
    """How the source map cites the Node: `exact`, `approximate` or `none`; of the one document `file_id` when it is given.

    Of a document: `exact` when a section of it is one of the Node's exact entries (its own citation or one through a
    file), `approximate` when it is one of the Node's other documents (`nodes[id].fileIds`: those of its approximate
    origin, the documents the Source lens draws dashed), `none` when the Node cites none of it.
    """
    entry = tables.data['nodes'].get(node_id)
    if file_id is None:
        return 'exact' if entry and entry['exact'] else 'approximate' if entry and entry['approx'] else 'none'
    if entry is None:
        return 'none'
    if any(tables.sections[item['sectionId']]['fileId'] == file_id for item in entry['exact'] if item['sectionId'] in tables.sections):
        return 'exact'
    return 'approximate' if file_id in entry['fileIds'] else 'none'


def source_parts(tables, node_id, cited=()):
    """{part: [section ID]} of the Source lens: own citations, citations through a file, the approximate origin (or None).

    `cited` holds the sections a Node operation of the Node cites (Tables.node_cited). An exact entry is the Node's own
    when it names no Artifact or when the Node's own operation cites its section too (a section in both is in `own`
    only); the other exact entries are reached through a cited file.
    """
    entry = tables.data['nodes'].get(node_id)
    if entry is None:
        return {'own': [], 'file': [], 'approximate': None}
    own = [item['sectionId'] for item in entry['exact'] if 'artifactIds' not in item or item['sectionId'] in cited]
    mine = set(own)
    through = [item['sectionId'] for item in entry['exact'] if item['sectionId'] not in mine]
    approx = None
    if entry['approx']:
        origin = entry['approx']
        best = origin['bestSectionId']
        batch = tables.batches[origin['batchId']]
        homes = {tables.sections[best]['fileId']} if best else set(batch['fileIds'])
        approx = [section_id for section_id in batch['sectionIds'] if section_id in tables.sections and tables.sections[section_id]['fileId'] in homes]
    return {'own': own, 'file': through, 'approximate': approx}


def creating_batch(tables, change_id):
    """The batch that expected the ChangeSet `change_id`, or None."""
    return tables.of_change.get(change_id) if change_id else None


def line_documents(tables, node_id, file_ids, cited=()):
    """The creating batch's documents `file_ids` in the order the source line names them (contract 3.1).

    First the documents of the sections the Node's own operation cites (the Source lens's part `own`), then the Node's
    other documents of the source map (`nodes[id].fileIds`: those reached through a cited file and those of its
    approximate origin), then the rest of the batch; each in path order. Path order alone when the Node names none of
    them. So the first document is one the Node was made from whenever the batch holds one.
    """
    entry = tables.data['nodes'].get(node_id)
    own = {tables.sections[section_id]['fileId'] for section_id in source_parts(tables, node_id, cited)['own'] if section_id in tables.sections}
    named = set(entry['fileIds']) if entry else set()
    return sorted(file_ids, key=lambda file_id: (file_id not in own, file_id not in named, tables.files[file_id]['path'], file_id))


def source_line(ctx, tables, why, creating, node_id=None, cited=()):
    """{state, batch, documents, citation, change, cli, error} of the card's source line (contract 3.1).

    `citation` says how the Node cites `documents.first` when the line names one (so the word beside the document is
    true of it), and how the Node is cited at all otherwise; null without a readable ledger.
    """
    change = {'id': creating['id'], 'appliedAt': creating.get('appliedAt')} if creating else None
    line = {'state': None, 'batch': None, 'documents': {'total': 0, 'first': None}, 'citation': None, 'change': change, 'cli': None, 'error': None}
    if tables is None:
        return {**line, 'state': why['state'], 'cli': why['cli'], 'error': why['error']}
    batch_id = creating_batch(tables, creating['id'] if creating else None)
    if batch_id is None:
        return {**line, 'state': 'not_from_ledger', 'citation': _citation(tables, node_id)}
    files = line_documents(tables, node_id, tables.batches[batch_id]['fileIds'], cited)
    return {**line, 'state': 'source', 'batch': {'id': batch_id, 'state': tables.batches[batch_id]['state']},
            'documents': {'total': len(files), 'first': _short_document(tables, files[0]) if files else None},
            'citation': _citation(tables, node_id, files[0] if files else None)}


def _part(tables, section_ids, rows, chars, room, node_id, origin=None):
    """{sections, documents, groups} of one part of the lens, at most `room` groups.

    `origin` is the approximate origin for the part `approximate`: each of its rows says whether it is the origin's
    best section (`best`, false for every row when the origin has none), as the rows of its group route do.
    """
    groups = document_groups(tables, section_ids)

    def row(section_id):
        found = section_row(tables, section_id, chars, node_id)
        if origin is not None:
            found['best'] = section_id == origin['bestSectionId']
        return found
    return {'sections': len(section_ids), 'documents': len(groups),
            'groups': [{'document': _document(tables, file_id, chars), 'total': len(ids), 'rows': [row(section_id) for section_id in ids[:rows]]}
                       for file_id, ids in groups[:room]]}


def source_lens(tables, node_id, batch_id, rows, chars, cited=()):
    """The body of the Source lens: own, file, approximate (contract 3.5), the Node's batches and the creating batch's questions."""
    parts = source_parts(tables, node_id, cited)
    room = GROUPS_MAX
    found = {}
    for name in ('own', 'file'):
        found[name] = _part(tables, parts[name], rows, chars, room, node_id)
        room -= len(found[name]['groups'])
    found['approximate'] = None
    if parts['approximate'] is not None:
        origin = tables.data['nodes'][node_id]['approx']
        found['approximate'] = {**_part(tables, parts['approximate'], rows, chars, room, node_id, origin),
                                'batch': origin['batchId'], 'best': origin['bestSectionId'], 'score': origin['score']}
    entry = tables.data['nodes'].get(node_id)
    named = list(dict.fromkeys([*([batch_id] if batch_id else []),
                                *sorted(entry['batchIds'] if entry else (), key=lambda found_id: tables.ledger_order.get(found_id, 0))]))
    found['batches'] = {'total': len(named), 'rows': [{'id': found_id, 'state': tables.batches[found_id]['state'], 'creating': found_id == batch_id}
                                                       for found_id in named[:rows]]}
    asked = [question for question in tables.questions if batch_id and question['batchId'] == batch_id]
    found['questions'] = {'total': len(asked), 'blocking': sum(question['blocking'] for question in asked),
                          'rows': [{key: value for key, value in question_row(question, chars).items() if key not in ('batchState', 'state')}
                                   for question in asked[:rows]]}
    return found


def _last(ctx, node_id):
    from . import history as gui_history
    try:
        with gui_history.table_of(ctx) as (table, built):
            return gui_history.last_write(table, node_id), built
    except HistoryError as exc:
        return {'change': None, 'approval': None, 'error': {'code': exc.code, 'message': _text(str(exc), None)}}, False


def focus_source(ctx, node_id):
    """GET /api/focus/node/{id}/source: {result: {target, line, last, ledger, lens, cut}, gui}.

    The card's source line (the batch whose expected ChangeSet created the Node) and its last-ChangeSet
    line (the newest committed ChangeSet that wrote the Node's record), and the body of the Source lens
    (null without a readable ledger). An unknown ID is NotFoundError, a broken record BrokenRecordError.
    """
    return gui_find._of_one_snapshot(ctx, _focus_source, node_id, stamp=_stamp)


def _focus_source(ctx, started, node_id):
    from . import history as gui_history
    cache = ctx.cache.current()
    node = cache.query.get_node(node_id)
    tables, why, built = tables_of(ctx, cache, _bulk(ctx))
    found, read = gui_history.records(ctx, cache)
    creating_id = found.creating.get(node_id)
    creating = found.changes[creating_id] if creating_id else None
    last, history_built = _last(ctx, node_id)
    cited = tables.node_cited(found.changes).get(node_id, ()) if tables is not None else ()
    line = source_line(ctx, tables, why, creating, node_id, cited)
    batch_id = line['batch']['id'] if line['batch'] else None
    gui = {**_gui(cache, built or read or history_built, started), 'elapsedMs': 0.0}

    def build(rows, chars):
        return {'result': {'target': {**gui_lens._target(node), 'title': gui_focus._head(node['title'], chars)}, 'line': line, 'last': last,
                           'ledger': _ledger(tables) if tables else None,
                           'lens': source_lens(tables, node_id, batch_id, rows, chars, cited) if tables else None, 'cut': focus_cut(rows, chars)},
                'gui': gui}

    answer = gui_lens._fitted(build, focus_steps(), FOCUS_BYTES, 'the source of a Node')
    answer['gui'] = _gui(cache, built or read or history_built, started)
    return answer


def _needs(tables, why):
    if tables is None:
        raise ValueError('this answer needs a server started with --ledger and --index' if why['error'] is None
                         else f'the ledger or the index cannot be read: {why["error"]["message"]}')


def _document_id(value, name='document'):
    if value in (None, ''):
        return None
    if not gui_find.FILE_ID.fullmatch(value):
        raise ValueError(f'{name} must be a document ID of the source map')
    return value


def focus_source_group(ctx, node_id, part=None, document=None, offset=None, limit=None):
    """GET /api/focus/node/{id}/source/group: every section of one part of the Source lens (of one document of it), in its order."""
    part = gui_focus._required(part, PARTS, 'part')
    document = _document_id(document)
    offset = gui_api.integer(offset, 'offset', 0, 10 ** 9, 0)
    limit = gui_api.integer(limit, 'limit', 1, gui_focus.PAGE, gui_focus.PAGE)
    return gui_find._of_one_snapshot(ctx, _focus_source_group, node_id, part, document, offset, limit, stamp=_stamp)


def _focus_source_group(ctx, started, node_id, part, document, offset, limit):
    cache = ctx.cache.current()
    cache.query.get_node(node_id)
    tables, why, built = tables_of(ctx, cache, _bulk(ctx))
    _needs(tables, why)
    from . import history as gui_history
    records, read = gui_history.records(ctx, cache)
    parts = source_parts(tables, node_id, tables.node_cited(records.changes).get(node_id, ()))
    best = tables.data['nodes'][node_id]['approx']['bestSectionId'] if parts['approximate'] is not None else None
    ids = [section_id for file_id, group in document_groups(tables, parts[part] or []) for section_id in group
           if document in (None, file_id)]

    def row(section_id, chars):
        found = section_row(tables, section_id, chars, node_id)
        if part == 'approximate':
            found['best'] = section_id == best
        if document is None:
            found['document'] = _short_document(tables, tables.sections[section_id]['fileId'], chars)
        return found
    head = {'id': node_id, 'part': part, 'document': _short_document(tables, document) if document in tables.files else None}
    return page_answer(head, ids, row, offset, limit, _gui(cache, built or read, started), 'a page of the Source lens')


# --- document Focus ---------------------------------------------------------------------------------------

def _file_of(tables, file_id):
    if file_id not in tables.files:
        raise NotFoundError(f'unknown document {file_id}')
    return tables.files[file_id]


def _unavailable_answer(cache, why, built, started):
    return {'result': None, 'gui': {**_gui(cache, built, started), 'unavailable': why}}


def doc_layers(tables, item, nodes):
    """{layer: [(Node, exact)]} of a document: gui_find.document_nodes (the Nodes of `ids&item=document`), exact first, then key and ID."""
    found = {}
    for node_id, exact in gui_find.document_nodes(item, tables.data['nodes']):
        if node_id in nodes:
            found.setdefault(nodes[node_id]['layer'], []).append((nodes[node_id], exact))
    return {layer: sorted(found[layer], key=lambda pair: (not pair[1], pair[0]['key'], pair[0]['id'])) for layer in LAYERS if layer in found}


def doc_sections(tables, file_id, states):
    return tables.in_index_order([section_id for section_id, section in tables.sections.items()
                                  if section['fileId'] == file_id and section['state'] in states])


def focus_doc(ctx, file_id):
    """GET /api/focus/doc/{id}: {result: {target, ledger, states, open, nodes, batches, questions, file, cli, field, cut}, gui}.

    One indexed document of the server's ledger: its section states (`inspan bulk map --file <id>`), its
    open sections, its Nodes by layer, the batches and the questions that hold it, and the registered file at
    its path. Without a readable ledger `result` is null and `gui.unavailable` says why.
    """
    return gui_find._of_one_snapshot(ctx, _focus_doc, file_id, stamp=_stamp)


def _focus_doc(ctx, started, file_id):
    cache = ctx.cache.current()
    tables, why, built = tables_of(ctx, cache, _bulk(ctx))
    if tables is None:
        return _unavailable_answer(cache, why, built, started)
    item = _file_of(tables, file_id)
    layers = doc_layers(tables, item, cache.query.nodes)
    opened = doc_sections(tables, file_id, gui_find.OPEN_SECTION_STATES)
    batches, questions = tables.doc_batches[file_id], [tables.questions[number] for number in tables.doc_questions[file_id]]
    artifact = tables.registered.get(file_id)
    every = [pair for found in layers.values() for pair in found]
    gui = {**_gui(cache, built, started), 'elapsedMs': 0.0}

    def build(rows, chars):
        return {'result': {
            'target': {'id': file_id, 'path': _path(item['path'], chars), 'classification': item['classification'], 'split': item['split'],
                       'sections': item['sections']},
            'ledger': _ledger(tables), 'states': dict(item['states']),
            'open': {'total': len(opened), 'rows': [section_row(tables, section_id, chars) for section_id in opened[:rows]]},
            'nodes': {'total': len(every), 'exact': sum(exact for _, exact in every), 'approximate': sum(not exact for _, exact in every),
                      'layers': [{'layer': layer, 'total': len(found), 'exact': sum(exact for _, exact in found),
                                  'approximate': sum(not exact for _, exact in found),
                                  'line': 'solid' if any(exact for _, exact in found) else 'dashed',
                                  'rows': [node_row(node, exact, chars) for node, exact in found[:rows]]} for layer, found in layers.items()]},
            'batches': {'total': len(batches), 'rows': [batch_row(tables, batch_id, file_id) for batch_id in batches[:rows]]},
            'questions': {'total': len(questions), 'blocking': sum(question['blocking'] for question in questions),
                          'rows': [question_row(question, chars) for question in questions[:rows]]},
            'file': {'id': artifact, 'path': _path(cache.query.artifacts[artifact]['path'], chars)} if artifact else None,
            'cli': ctx.cli('bulk', 'map', tables.ledger_path, '--index', tables.index_path, '--file', file_id), 'field': 'counts.sections',
            'cut': focus_cut(rows, chars)}, 'gui': gui}

    answer = gui_lens._fitted(build, focus_steps(), FOCUS_BYTES, 'document Focus')
    answer['gui'] = _gui(cache, built, started)
    return answer


def focus_doc_group(ctx, file_id, group=None, offset=None, limit=None):
    """GET /api/focus/doc/{id}/group: every row of one part of document Focus: a layer, the open sections, one state, the batches or the questions."""
    group = gui_focus._required(group, DOC_GROUPS, 'group')
    offset = gui_api.integer(offset, 'offset', 0, 10 ** 9, 0)
    limit = gui_api.integer(limit, 'limit', 1, gui_focus.PAGE, gui_focus.PAGE)
    return gui_find._of_one_snapshot(ctx, _focus_doc_group, file_id, group, offset, limit, stamp=_stamp)


def _focus_doc_group(ctx, started, file_id, group, offset, limit):
    cache = ctx.cache.current()
    tables, why, built = tables_of(ctx, cache, _bulk(ctx))
    _needs(tables, why)
    item = _file_of(tables, file_id)
    if group in LAYERS:
        rows, row = doc_layers(tables, item, cache.query.nodes).get(group, []), lambda pair, chars: node_row(*pair, chars)  # noqa: E731
    elif group == 'batches':
        rows, row = tables.doc_batches[file_id], lambda batch_id, chars: batch_row(tables, batch_id, file_id)  # noqa: E731
    elif group == 'questions':
        rows, row = [tables.questions[number] for number in tables.doc_questions[file_id]], question_row
    else:
        rows = doc_sections(tables, file_id, gui_find.OPEN_SECTION_STATES if group == 'open' else (group,))
        row = lambda section_id, chars: section_row(tables, section_id, chars)  # noqa: E731
    return page_answer({'id': file_id, 'group': group}, rows, row, offset, limit, _gui(cache, built, started), 'a page of document Focus')


# --- input batch Focus ------------------------------------------------------------------------------------

def _batch_of(tables, batch_id):
    if batch_id not in tables.batches:
        raise NotFoundError(f'unknown batch {batch_id}')
    return tables.batches[batch_id]


def _execution(ctx, change_id):
    """{id, executionStatus, status, appliedAt} of a ChangeSet as the history has it (all but `id` None when it has none)."""
    from . import history as gui_history
    with gui_history.table_of(ctx) as (table, _):
        item = table.by_id.get(change_id)
    return {'id': change_id, 'executionStatus': item['executionStatus'] if item else None, 'status': item['status'] if item else None,
            'appliedAt': item.get('appliedAt') if item else None}


def batch_nodes(tables, batch, nodes):
    """[(Node, exact)] of the Nodes a batch's ChangeSet created that the model has: layer, key, ID."""
    entries = tables.data['nodes']
    found = [(nodes[node_id], bool(entries.get(node_id, {}).get('exact'))) for node_id in batch['createdNodeIds'] if node_id in nodes]
    return sorted(found, key=lambda pair: (pair[0]['layer'], pair[0]['key'], pair[0]['id']))


def focus_batch(ctx, batch_id):
    """GET /api/focus/batch/{id}: {result: {target, ledger, change, retired, historyError, sections, nodes, questions, assumptions, cli, field, cut}, gui}.

    One input batch of the server's ledger as `inspan bulk status` and `bulk map` know it. Without a
    readable ledger `result` is null and `gui.unavailable` says why. The execution states of its ChangeSets are
    the history's: when the history cannot be read they are null and `historyError` says why; the rest is the
    ledger's and is answered all the same.
    """
    return gui_find._of_one_snapshot(ctx, _focus_batch, batch_id, stamp=_stamp)


def _focus_batch(ctx, started, batch_id):
    cache = ctx.cache.current()
    tables, why, built = tables_of(ctx, cache, _bulk(ctx))
    if tables is None:
        return _unavailable_answer(cache, why, built, started)
    batch = _batch_of(tables, batch_id)
    record = tables.records[batch_id]
    proposals = list(record.get('retiredProposalIds', ()))
    try:
        change = _execution(ctx, batch['changeSetId']) if batch['changeSetId'] else None
        retired = [{**_execution(ctx, ledger_module.expected_change_set_id(proposal_id)), 'proposalId': proposal_id} for proposal_id in proposals]
        history_error = None
    except HistoryError as exc:  # a history Core refuses: the ledger's part is answered, the execution states are unknown
        history_error = {'code': exc.code, 'message': _text(str(exc), None)}
        unknown = lambda change_id: {'id': change_id, 'executionStatus': None, 'status': None, 'appliedAt': None}  # noqa: E731
        change = unknown(batch['changeSetId']) if batch['changeSetId'] else None
        retired = [{**unknown(ledger_module.expected_change_set_id(proposal_id)), 'proposalId': proposal_id} for proposal_id in proposals]
    retired = [{'proposalId': found['proposalId'], 'changeSetId': found['id'], 'executionStatus': found['executionStatus']} for found in retired]
    groups = document_groups(tables, batch['sectionIds'])
    created = batch_nodes(tables, batch, cache.query.nodes)
    asked = [question for question in tables.questions if question['batchId'] == batch_id]
    bulk = _bulk(ctx)
    # The command that prints the number of the batch's sections: its row of `bulk status --summary`, which
    # counts the ledger record's sections; when the record names sections the index no longer has, that count is not the
    # screen's, and `bulk map` (the source map, which counts the sections the index has, as this answer does) names it.
    if len(record['sectionIds']) == len(batch['sectionIds']):
        cli = ctx.cli('bulk', 'status', tables.ledger_path, '--index', tables.index_path, *_root(bulk), '--summary')
        field = f'batches[batchId={batch_id}].sections'
    else:
        cli, field = ctx.cli('bulk', 'map', tables.ledger_path, '--index', tables.index_path), f'batches[batchId={batch_id}].sectionIds'
    gui = {**_gui(cache, built, started), 'elapsedMs': 0.0}

    def build(rows, chars):
        return {'result': {
            'target': {'id': batch_id, 'state': batch['state'], 'proposalId': batch['proposalId'], 'revision': record['revision'],
                       'withdrawn': bool(record.get('withdrawn'))},
            'ledger': _ledger(tables), 'change': change, 'retired': {'total': len(retired), 'rows': retired[:rows]}, 'historyError': history_error,
            'sections': {'total': len(batch['sectionIds']), 'documents': len(groups), 'groups': [
                {'document': _document(tables, file_id, chars), 'total': len(ids), 'rows': [section_row(tables, section_id, chars) for section_id in ids[:rows]]}
                for file_id, ids in groups[:BATCH_GROUPS]]},
            'nodes': {'created': len(batch['createdNodeIds']), 'written': len(batch['nodeIds']), 'linked': len(batch['linkedNodeIds']),
                      'total': len(created), 'rows': [node_row(node, exact, chars) for node, exact in created[:rows]]},
            'questions': {'total': len(asked), 'blocking': sum(question['blocking'] for question in asked),
                          'rows': [question_row(question, chars) for question in asked[:rows]]},
            'assumptions': {'total': len(batch['assumptions']), 'rows': [_text(text, chars) for text in batch['assumptions'][:rows]]},
            'cli': cli, 'field': field, 'cut': focus_cut(rows, chars)}, 'gui': gui}

    answer = gui_lens._fitted(build, focus_steps(), FOCUS_BYTES, 'batch Focus')
    answer['gui'] = _gui(cache, built, started)
    return answer


def focus_batch_group(ctx, batch_id, group=None, document=None, offset=None, limit=None):
    """GET /api/focus/batch/{id}/group: every row of one part of batch Focus (the sections of one document with `document`)."""
    group = gui_focus._required(group, BATCH_PARTS, 'group')
    document = _document_id(document)
    if document and group != 'sections':
        raise ValueError('document narrows group sections only')
    offset = gui_api.integer(offset, 'offset', 0, 10 ** 9, 0)
    limit = gui_api.integer(limit, 'limit', 1, gui_focus.PAGE, gui_focus.PAGE)
    return gui_find._of_one_snapshot(ctx, _focus_batch_group, batch_id, group, document, offset, limit, stamp=_stamp)


def _focus_batch_group(ctx, started, batch_id, group, document, offset, limit):
    cache = ctx.cache.current()
    tables, why, built = tables_of(ctx, cache, _bulk(ctx))
    _needs(tables, why)
    batch = _batch_of(tables, batch_id)
    head = {'id': batch_id, 'group': group}
    if group == 'sections':
        rows = [section_id for file_id, ids in document_groups(tables, batch['sectionIds']) for section_id in ids if document in (None, file_id)]
        head['document'] = _short_document(tables, document) if document in tables.files else None

        def row(section_id, chars):
            found = section_row(tables, section_id, chars)
            if document is None:
                found['document'] = _short_document(tables, tables.sections[section_id]['fileId'], chars)
            return found
    elif group == 'nodes':
        rows, row = batch_nodes(tables, batch, cache.query.nodes), lambda pair, chars: node_row(*pair, chars)  # noqa: E731
    elif group == 'questions':
        rows, row = [question for question in tables.questions if question['batchId'] == batch_id], question_row
    else:
        rows, row = batch['assumptions'], lambda text, chars: {'text': _text(text, chars)}  # noqa: E731
    return page_answer(head, rows, row, offset, limit, _gui(cache, built, started), 'a page of batch Focus')


# --- the way back from file Focus, and the batch of a ChangeSet --------------------------------------------

def focus_file_doc(ctx, artifact_id):
    """GET /api/focus/file/{id}/doc: {result: {id, document} | null, gui}: the indexed document at a registered file's path."""
    return gui_find._of_one_snapshot(ctx, _focus_file_doc, artifact_id, stamp=_stamp)


def _focus_file_doc(ctx, started, artifact_id):
    cache = ctx.cache.current()
    artifact = cache.query.get_artifact(artifact_id)
    tables, why, built = tables_of(ctx, cache, _bulk(ctx))
    if tables is None:
        return _unavailable_answer(cache, why, built, started)
    file_id = tables.at_path.get(ledger_module.nfc(artifact['path']))
    return {'result': {'id': artifact_id, 'document': _document(tables, file_id) if file_id else None}, 'gui': _gui(cache, built, started)}


def batch_of_change(ctx, cache, change_id):
    """{state, id, batchState, cli} of the batch that expected a ChangeSet (gui_review.change_batches): batch, none, or why there is no ledger."""
    tables, why, _ = tables_of(ctx, cache, _bulk(ctx))
    if tables is None:
        return {'state': why['state'], 'id': None, 'batchState': None, 'cli': why['cli']}
    batch_id = creating_batch(tables, change_id)
    return {'state': 'batch' if batch_id else 'none', 'id': batch_id, 'batchState': tables.batches[batch_id]['state'] if batch_id else None, 'cli': None}


# --- the lists documents, batches, questions and Home's launcher ------------------------------------------

def documents_numbers(ctx, cache, bulk):
    """(documents with an open section, every document, unknown) of Home's launcher `documents`: the totals of its two lists."""
    tables, why, _ = tables_of(ctx, cache, bulk)
    if tables is None:
        return None, None, why['state']
    return sum(1 for file_id in tables.files if tables.open[file_id]), len(tables.files), None


def document_list_row(tables, file_id, why, chars=None):
    item = tables.files[file_id]
    artifact = tables.registered.get(file_id)
    return {'id': file_id, 'path': _path(item['path'], chars), 'classification': item['classification'], 'split': item['split'],
            'sections': item['sections'], 'states': dict(item['states']), 'open': tables.open[file_id], 'nodes': dict(tables.node_counts[file_id]),
            'batches': len(tables.doc_batches[file_id]), 'questions': item['questions'], 'blocking': item['blockingQuestions'],
            'file': {'id': artifact} if artifact else None, 'why': why}


def batch_list_row(tables, batch_id, why, chars=None):
    batch, record = tables.batches[batch_id], tables.records[batch_id]
    files = _by_path(tables.files, batch['fileIds'])
    asked = [question for question in tables.questions if question['batchId'] == batch_id]
    return {'id': batch_id, 'state': batch['state'], 'proposalId': batch['proposalId'], 'changeSetId': batch['changeSetId'],
            'revision': record['revision'], 'sections': len(batch['sectionIds']), 'documents': len(files),
            'first': _short_document(tables, files[0], chars) if files else None, 'nodes': len(batch['createdNodeIds']),
            'questions': len(asked), 'blocking': sum(question['blocking'] for question in asked), 'assumptions': len(batch['assumptions']),
            'why': why}


def question_list_row(tables, question, why, chars=None):
    files = _by_path(tables.files, [file_id for file_id in question['fileIds'] if file_id in tables.files])
    return {'id': question['id'], 'batchId': question['batchId'], 'proposalId': question['proposalId'], 'blocking': question['blocking'],
            'text': _text(question['text'], chars), 'batchState': question['batchState'], 'state': question['state'],
            'documents': len(files),
            'first': _short_document(tables, files[0], chars) if files else None, 'nodes': len(question['relatedNodeIds']), 'why': why}


def assumptions_head(ctx, bulk, limit):
    """({total, rows}, (generation, snapshotHash)) of the assumptions the ledger's batches hold (copied by
    bulk link --proposal-file): the first `limit` in the order of the list `batches` (newest first), each batch's in
    its own order. A row is {batchId, batchState, number (from 1 within its batch), text, documents, first}. Without a
    readable ledger the head is None. Read for the Overview's questions-and-assumptions card (gui_overview.bulk_lists)."""
    cache = ctx.cache.current()
    tables, _, _ = tables_of(ctx, cache, bulk)
    stamp = (cache.generation, cache.snapshot_hash)
    if tables is None:
        return None, stamp
    found = [(batch_id, number, text) for batch_id in tables.batch_order
             for number, text in enumerate(tables.batches[batch_id]['assumptions'], 1)]
    rows = []
    for batch_id, number, text in found[:limit]:
        files = _by_path(tables.files, [file_id for file_id in tables.batches[batch_id]['fileIds'] if file_id in tables.files])
        rows.append({'batchId': batch_id, 'batchState': tables.batches[batch_id]['state'], 'number': number, 'text': _text(text, None),
                     'documents': len(files), 'first': _short_document(tables, files[0]) if files else None})
    return {'total': len(found), 'rows': rows}, stamp


def list_entries(ctx, cache, bulk, kind, query):
    """(entries, build(entry, chars), command, field, subject(chars) or None, unavailable, built) of the list `kind` (documents, batches, questions).

    Without a readable ledger the list has no rows and `unavailable` says why; its total is then None.
    """
    tables, why, built = tables_of(ctx, cache, bulk)
    if tables is None:
        return None, None, None, None, None, why, built
    command = field = subject = None
    if kind == 'documents':
        every = bool(query['every'])
        ids = tables.documents if every else [file_id for file_id in tables.documents if tables.open[file_id]]
        entries = [(file_id, {'kind': 'indexed', 'open': tables.open[file_id]} if every else {'kind': 'open', 'sections': tables.open[file_id]})
                   for file_id in ids]
        if every:
            command, field = ('bulk', 'map', tables.ledger_path, '--index', tables.index_path), 'counts.files'
        build = lambda entry, chars: document_list_row(tables, *entry, chars)  # noqa: E731
        return entries, build, command, field, None, None, built
    document = query['document']
    if document is not None:
        _file_of(tables, document)
        subject = lambda chars: {'kind': 'document', 'id': document, 'path': _path(tables.files[document]['path'], chars)}  # noqa: E731
    if kind == 'batches':
        ids = [batch_id for batch_id in tables.batch_order if query['state'] in (None, tables.batches[batch_id]['state'])
               and (document is None or document in tables.batches[batch_id]['fileIds'])]
        entries = [(batch_id, {'kind': 'document', 'sections': len(tables.sections_of(document, tables.batches[batch_id]['sectionIds']))}
                    if document else {'kind': 'state'} if query['state'] else {'kind': 'ledger'}) for batch_id in ids]
        if query['state'] is None and document is None:
            command, field = ('bulk', 'status', tables.ledger_path, '--index', tables.index_path, *_root(bulk), '--summary'), 'batches'
        build = lambda entry, chars: batch_list_row(tables, *entry, chars)  # noqa: E731
        return entries, build, command, field, subject, None, built
    batch_id = query['batch']
    if batch_id is not None:
        _batch_of(tables, batch_id)
        subject = lambda chars: {'kind': 'batch', 'id': batch_id, 'state': tables.batches[batch_id]['state']}  # noqa: E731
    blocking = {None: None, 'true': True, 'false': False}[query['blocking']]
    numbers = [number for number in tables.question_order
               if blocking in (None, tables.questions[number]['blocking']) and batch_id in (None, tables.questions[number]['batchId'])
               and (document is None or document in tables.questions[number]['fileIds'])]
    entries = [(tables.questions[number], {'kind': 'recorded', 'batchState': tables.questions[number]['batchState']}) for number in numbers]
    if batch_id is None and blocking is not False:
        command = ('bulk', 'map', tables.ledger_path, '--index', tables.index_path, *(('--file', document) if document else ()))
        field = 'counts.questions.blocking' if blocking else 'counts.questions.total'
    elif document is None and blocking is not False:  # one batch: its row of `bulk status --summary` counts its questions
        command = ('bulk', 'status', tables.ledger_path, '--index', tables.index_path, *_root(bulk), '--summary')
        field = f'batches[batchId={batch_id}].{"blockingQuestions" if blocking else "questions"}'
    build = lambda entry, chars: question_list_row(tables, *entry, chars)  # noqa: E731
    return entries, build, command, field, subject, None, built


def _root(bulk):
    return gui_overview._root_args(bulk)


def list_title(kind, query):
    if kind == 'documents':
        return DOCUMENT_TITLES[bool(query['every'])]
    if kind == 'batches':
        parts = [name for name in ('state', 'document') if query[name]]
    else:
        parts = [*(('blocking' if query['blocking'] == 'true' else 'nonblocking',) if query['blocking'] else ()),
                 *(name for name in ('batch', 'document') if query[name])]
    return f'{kind}.{".".join(parts) or "all"}'


def checked(kind, query):
    """The arguments of the lists documents, batches and questions, each of its fixed list or pattern."""
    choice = gui_api._choice
    if 'every' in query:
        choice(query['every'], TRUE, 'every')
    if kind == 'batches':
        choice(query['state'], BATCH_STATES, 'state')
    if kind == 'questions':
        choice(query['blocking'], BLOCKING, 'blocking')
        if query['batch'] and not gui_find.NODE_ID.fullmatch(query['batch']):
            raise ValueError('batch must be a batch ID')
    if 'document' in query and query['document'] and not gui_find.FILE_ID.fullmatch(query['document']):
        raise ValueError('document must be a document ID of the source map')
    return query
