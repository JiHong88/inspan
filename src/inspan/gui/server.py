"""Local GUI server: `inspan gui`. It reads the model; what it may write is listed below.

Standard-library HTTP on 127.0.0.1 only. The project is fixed at start, so no request
can point the server at another store. Browser-side defences: Host must be this
loopback address (DNS rebinding), cross-site Origin/Sec-Fetch-Site is refused on
/api/*, and every /api/* request carries the per-start token from index.html in
X-Inspan-Token (CSRF). Static files come from an allow list; responses send CSP,
nosniff, no-referrer and no-store. Another local process of the same user can read
the token from index.html; that is the same trust as running `inspan` directly.

Disk writes: POST /api/export (exclusive create under the export folder), always. Unless
`inspan gui --read-only`, seven more POST routes are in the route table: three prepare a review batch, abandon one,
and record defers, each by exclusive creation of new files under the work folder (gui_sessions); two are the
pending card's decision on a prepared request in design/ (gui_approve): POST /api/pending/apply records the
person's approval next to it (a new file, `approvedVia: gui`) when one is required and applies it with Core's
apply_changeset, and POST /api/pending/reject records a rejection there; two are the person's review of a change
applied under deferred review (gui_deferred): POST /api/deferred/accept appends a change-review record
(`reviewedVia: gui`) and POST /api/deferred/rollback writes a prepared rollback into design/ for the pending card.
Those are the person's own action, as in their terminal; the browser checks above are the only guard, and the
record says the GUI took the decision. No route recovers, approves an erasure or a repair, or writes a model record
by any other way than Core's apply.

All Core calls are serialized by CORE_GATE so this process never reports STORE_BUSY
against itself; Core's read gate is shared with CLI readers and blocked by writers.
The seven write POST routes take WRITE_GATE first, without waiting, and CORE_GATE
inside it: a second one answers 423 GUI_BUSY at once instead of queueing behind a
compile and prepare or an apply.
"""
import errno
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from urllib.parse import parse_qs, unquote, urlsplit
import webbrowser

from . import api as gui_api
from . import find as gui_find
from . import focus as gui_focus
from . import history as gui_history
from . import lens as gui_lens
from . import review as gui_review
from . import sessions as gui_sessions
from . import source as gui_source
from . import structure as gui_structure
from . import approve as gui_approve
from . import pending as gui_pending
from . import deferred as gui_deferred
from ..intake import ledger_find
from ..cli.main import CLIError, HANDLED_ERRORS, error_envelope
from ..cli.common import with_action
from ..cli.setup import found_lines
from ..core.query import NotFoundError
from ..core.resources import resource_directory
from .export import Currency, export_document, exports_payload
from .overview import (BulkCache, OverviewCache, overview_payload, bulk_answer, bulk_read, bulk_node_payload,
                           bulk_section_payload, source_report_payload)
from .steps import steps_payload
from ..core.project import find_project
from ..report.renderer import render_report
from ..report.view_renderer import DOCUMENT_CSP, render_view

CORE_GATE = threading.Lock()
WRITE_GATE = threading.Lock()  # one write (review, pending decision) at a time; never waited for, and taken outside CORE_GATE
GATE_TIMEOUT = 10.0
FOLLOW_SECONDS = 2.0  # an auto-found ledger: the folders it was found in are looked at no more often than this
STATUS_GATE_TIMEOUT = 1.0  # /api/status answers `busy` instead of waiting behind a long request
MAX_BODY = 4 * 1024 * 1024
TOKEN_META = '{{INSPAN_TOKEN}}'
LANDING_META = '{{INSPAN_LANDING}}'
SOURCE_MAP = 'source-map'  # the report kind that reads the server's ledger instead of the model alone
PREVIEW_HEADER = 'X-Inspan-Preview'  # `check`: the Documents tab asks whether a document renders before framing it
PREVIEW_HANDOFF = 10.0  # seconds a checked document waits for the frame that loads the same URL
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "frame-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
# Rendered documents carry inline <style>; the GUI frames them sandboxed from the same origin.
DOCUMENT_HEADER_CSP = DOCUMENT_CSP + "; frame-ancestors 'self'; sandbox"
STATIC = {
    'index.html': 'text/html; charset=utf-8',
    'favicon.svg': 'image/svg+xml',
    'symbol.svg': 'image/svg+xml',
    'tokens.css': 'text/css; charset=utf-8',
    'app.css': 'text/css; charset=utf-8',
    'app.mjs': 'text/javascript; charset=utf-8',
    'api.mjs': 'text/javascript; charset=utf-8',
    'dom.mjs': 'text/javascript; charset=utf-8',
    'detail.mjs': 'text/javascript; charset=utf-8',
    'overview.mjs': 'text/javascript; charset=utf-8',
    'bulk.mjs': 'text/javascript; charset=utf-8',
    'focus.mjs': 'text/javascript; charset=utf-8',
    'focus-rules.mjs': 'text/javascript; charset=utf-8',
    'focus-reach.mjs': 'text/javascript; charset=utf-8',
    'focus-scope.mjs': 'text/javascript; charset=utf-8',
    'focus-source.mjs': 'text/javascript; charset=utf-8',
    'focus-ledger.mjs': 'text/javascript; charset=utf-8',
    'find.mjs': 'text/javascript; charset=utf-8',
    'open-items.mjs': 'text/javascript; charset=utf-8',
    'groups.mjs': 'text/javascript; charset=utf-8',
    'search.mjs': 'text/javascript; charset=utf-8',
    'harness.mjs': 'text/javascript; charset=utf-8',
    'pending.mjs': 'text/javascript; charset=utf-8',
    'pending-review.mjs': 'text/javascript; charset=utf-8',
    'steps.mjs': 'text/javascript; charset=utf-8',
    'structure.mjs': 'text/javascript; charset=utf-8',
    'review.mjs': 'text/javascript; charset=utf-8',
    'review-batch.mjs': 'text/javascript; charset=utf-8',
    'review-rules.mjs': 'text/javascript; charset=utf-8',
    'review-decisions.mjs': 'text/javascript; charset=utf-8',
    'review-evidence.mjs': 'text/javascript; charset=utf-8',
    'review-tray.mjs': 'text/javascript; charset=utf-8',
    'review-sessions.mjs': 'text/javascript; charset=utf-8',
    'review-writes.mjs': 'text/javascript; charset=utf-8',
    'panels.mjs': 'text/javascript; charset=utf-8',
    'content.mjs': 'text/javascript; charset=utf-8',
    'docs.mjs': 'text/javascript; charset=utf-8',
    'source.mjs': 'text/javascript; charset=utf-8',
    'status.mjs': 'text/javascript; charset=utf-8',
    'wiring.mjs': 'text/javascript; charset=utf-8',
    'broken.mjs': 'text/javascript; charset=utf-8',
    'strings.ko.mjs': 'text/javascript; charset=utf-8',
    'strings.en.mjs': 'text/javascript; charset=utf-8',
    'i18n.mjs': 'text/javascript; charset=utf-8',
}
CONFLICT_CODES = {'PRECONDITION_CONFLICT', 'APPROVAL_REQUIRED', 'APPROVAL_REJECTED',
                  'APPROVAL_CONFLICT', 'DUPLICATE_CHANGESET', 'CHANGESET_CONFLICT', 'TARGET_EXISTS',
                  'RECOVERY_CONFLICT', 'RECOVERY_REQUIRED', 'OUTPUT_EXISTS', 'KEY_CONFLICT',
                  # The review writes: a target that moved under a batch, decisions that cannot be prepared, a closed session,
                  # a defers folder that holds as many records as the server takes.
                  'STALE_REVISION', 'REVIEW_BLOCKED', 'SESSION_CLOSED', 'DEFERS_FULL',
                  # The pending card's decision (gui_approve): the request moved, left the list, or stays in the terminal;
                  # an approval file the GUI does not use is in the way.
                  'NOT_PENDING', 'REQUEST_CHANGED', 'TERMINAL_ONLY', 'APPROVAL_EXISTS',
                  # The deferred-review section (gui_deferred): reviewed or rolled back meanwhile, or no longer deferred.
                  'ALREADY_REVIEWED', 'ALREADY_REVERTED', 'NOT_DEFERRED', 'ROLLBACK_CONFLICT'}
HTTP_STATUS = {'STORE_BUSY': 423, 'GUI_BUSY': 423, 'NOT_FOUND': 404, 'FORBIDDEN_ORIGIN': 403,
               'PAYLOAD_TOO_LARGE': 413, 'STORE_ERROR': 500, 'INTERNAL_ERROR': 500, 'METHOD_NOT_ALLOWED': 405,
               'WORK_WRITE_FAILED': 500}
ID = r'[A-Za-z0-9_-]{3,80}'
SECTION_ID = r'[A-Za-z0-9_.-]{3,80}'  # section IDs may end in .2, .3 for repeated headings
DOCUMENT_ID = gui_find.FILE_ID.pattern  # a file ID of the source map (an index file), which may end in .2 as well


def http_status(code):
    """One table from error code to HTTP status; unknown codes are client errors."""
    if code in HTTP_STATUS:
        return HTTP_STATUS[code]
    return 409 if code in CONFLICT_CODES else 400


def error_for(exc):
    """The CLI's error envelope, except an unknown ID (NotFoundError) which is 404 NOT_FOUND here.

    Any other KeyError is not a missing ID, so it keeps the CLI envelope instead of looking like one.
    """
    if isinstance(exc, NotFoundError):
        error = with_action({'code': 'NOT_FOUND', 'message': str(exc)})
    else:
        error = error_envelope(exc)
    return http_status(error['code']), {'error': error}


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status, self.code = status, code


class WriteRoute:
    """The handler of a POST route that writes (the work folder, a decision next to a prepared request): the
    dispatcher runs it inside WRITE_GATE."""

    def __init__(self, handler):
        self.handler = handler

    def __call__(self, body, **groups):
        return self.handler(body, **groups)


def static_directory():
    return resource_directory('gui') / 'static'


class PreviewHandoff:
    """One rendered document, passed from the preview check to the frame that loads the same URL.

    An error response cannot be shown in the sandboxed preview frame (the browser blocks it and the page
    cannot look inside), so the Documents tab first fetches the document URL with `X-Inspan-Preview: check`
    and frames it only when that worked. The checked bytes are kept here for the next plain GET of exactly
    that URL, once and for at most PREVIEW_HANDOFF seconds, so a preview is rendered once, not twice.
    Any other request renders as before.
    """

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.kept = None  # (request target, body, kept at)

    def put(self, target, body):
        with self.lock:
            self.kept = (target, body, self.clock())

    def take(self, target):
        with self.lock:
            kept = self.kept
            if kept is None or kept[0] != target:
                return None
            self.kept = None
            return kept[1] if self.clock() - kept[2] < PREVIEW_HANDOFF else None


class App:
    """Server state shared by request threads."""

    def __init__(self, store, port, export_dir=None, bulk=None, edit=False, work_dir=None, bulk_auto=False):
        self.ctx = gui_api.GuiContext(store, export_dir, work_dir, edit)
        self.port = self.ctx.port = port
        # `bulk_auto` (`inspan gui` found the ledger itself): follow_ledger swaps in a newer edition while running.
        self.follow = bool(bulk_auto)
        self.follow_lock = threading.Lock()
        self.follow_seen = None  # (monotonic time, ledger_find.places_stamp) of the last look
        self.follow_cwd = _cwd()  # the folder the CLI looked in at start; the server never changes it
        self.left_out = None  # (ledger, index, their stats): the found pair make_server could not read
        self.left_out_line = None  # what make_server said of it on stderr
        self.token = secrets.token_urlsafe(32)
        self.overview = OverviewCache()
        self.bulk_cache = BulkCache()
        # The export module and the report routes read the ledger through the context, like the project.
        # (ledger path, index path[, --root folder]) or None; checked at startup, re-read on every request, never written.
        self.ctx.bulk, self.ctx.bulk_cache = bulk, self.bulk_cache
        self.currency = Currency(self.overview)
        self.ctx.currency = self.currency  # a save hands the sourceHash it computed to the saved-files list
        self.handoff = PreviewHandoff()
        self.root = static_directory()
        # With a ledger the first screen is the overview, where the document card is; otherwise the Connections tab.
        self.index = (self.root / 'index.html').read_text(encoding='utf-8').replace(TOKEN_META, self.token) \
            .replace(LANDING_META, 'overview' if bulk is not None else 'focus')
        self.table = [(method, re.compile(pattern), handler) for method, pattern, handler in self.routes()]

    @property
    def bulk(self):
        """The server's ledger and index now (`ctx.bulk`): fixed with --ledger, the newest found one otherwise."""
        return self.ctx.bulk

    @bulk.setter
    def bulk(self, bulk):
        self.ctx.bulk = bulk

    def follow_ledger(self):
        """With an auto-found ledger (`follow`): when the JSON files where it is looked for changed (name, mtime,
        size: ledger_find.places_stamp), look again (find_ledger) and serve what it finds, at most every
        FOLLOW_SECONDS. A look that picks nothing (two newest ledgers, no index, too many files, none) serves
        no ledger, as at start; the pair make_server left out is not taken again while its files are unchanged
        (picked again, it is said left out as at start, and the restart line names --ledger again: `ledger_left_out`).
        Called before each request but the status poll, under CORE_GATE, so no request sees the ledger change
        midway. A failed look keeps what is served."""
        if not self.follow:
            return
        with self.follow_lock:
            now = time.monotonic()
            seen = self.follow_seen
            if seen is not None and now - seen[0] < FOLLOW_SECONDS:
                return
            try:
                stamp = ledger_find.places_stamp(self.ctx.store, self.follow_cwd)
                if seen is not None and stamp == seen[1]:
                    self.follow_seen = (now, stamp)
                    return
                found = ledger_find.find_ledger(self.ctx.store, self.follow_cwd)
            except Exception:  # noqa: BLE001 - a look that fails keeps the ledger served; the next one tries again
                self.follow_seen = (now, None)
                return
            self.follow_seen = (now, stamp)
            self.ctx.ledger_seen = (now, found)  # the restart line (gui_source.found_ledger) answers from this look
            new = (Path(found['ledger']), Path(found['index']), None) if found['status'] == 'found' else None
            left_out = new is not None and self.left_out == (*new[:2], pair_stats(new))
            if left_out:
                new = None  # still the pair that could not be read at start: no ledger, and the restart line names one
            self.ctx.ledger_left_out = left_out
            if new == self.ctx.bulk:
                return
            self.ctx.bulk = new
            for line in [self.left_out_line] if left_out else found_lines(found) or ['ledger: none found any more']:
                print(line, file=sys.stderr, flush=True)

    def routes(self):
        """(method, path pattern, handler). A GET handler takes the query, a POST handler the body (a JSON object).

        One path may have a GET and a POST. The three review writes, the two pending decisions and the two
        deferred-review writes are in the table
        only with `ctx.edit` (`inspan gui` without `--read-only`): without them their paths answer as any path that
        has no such method (405) or no route at all (404).
        """
        ctx = self.ctx
        one = lambda q, name: (q.get(name) or [None])[0]
        writes = [
            ('POST', r'/api/review/sessions', WriteRoute(lambda body: gui_sessions.create_session(ctx, body))),
            ('POST', r'/api/review/defers', WriteRoute(lambda body: gui_sessions.save_defers(ctx, body))),
            ('POST', rf'/api/review/sessions/(?P<id>{ID})/abandon',
             WriteRoute(lambda body, id: gui_sessions.abandon_session(ctx, id, body))),
            # The person's decision on a prepared request of the pending card: approve and apply, or reject.
            ('POST', r'/api/pending/apply', WriteRoute(lambda body: gui_approve.apply_pending(ctx, body))),
            ('POST', r'/api/pending/reject', WriteRoute(lambda body: gui_approve.reject_pending(ctx, body))),
            # The person's review of a change applied under deferred review: accept it, or prepare its rollback.
            ('POST', r'/api/deferred/accept', WriteRoute(lambda body: gui_deferred.accept_deferred(ctx, body))),
            ('POST', r'/api/deferred/rollback', WriteRoute(lambda body: gui_deferred.rollback_deferred(ctx, body))),
        ] if ctx.edit else []
        return [
            ('GET', r'/api/project', lambda q: gui_api.project_payload(ctx)),
            ('GET', r'/api/status', lambda q: gui_api.status_payload(ctx)),
            ('GET', r'/api/search', lambda q: gui_api.search_payload(ctx, *(one(q, name) for name in ('q', 'limit', 'kind', 'layer', 'offset')))),
            ('GET', r'/api/edges', lambda q: gui_api.edges_payload(
                ctx, one(q, 'status'), one(q, 'from'), one(q, 'to'), one(q, 'limit'), one(q, 'offset'))),
            ('GET', rf'/api/nodes/(?P<id>{ID})', lambda q, id: gui_api.node_detail(ctx, id)),
            ('GET', r'/api/broken', lambda q: gui_api.broken_payload(ctx, one(q, 'path'))),
            ('GET', rf'/api/nodes/(?P<id>{ID})/impact',
             lambda q, id: gui_api.impact_payload(ctx, id, q.get('changedPath'))),
            # One page of one list of the detail answer (its rows past the first DETAIL_ROWS).
            ('GET', rf'/api/nodes/(?P<id>{ID})/list', lambda q, id: gui_api.node_list(
                ctx, id, one(q, 'kind'), one(q, 'offset'), one(q, 'limit'), q.get('changedPath'))),
            ('GET', rf'/api/nodes/(?P<id>{ID})/related',
             lambda q, id: gui_api.related_payload(ctx, id, one(q, 'depth'), gui_api.flag(one(q, 'code'), 'code'))),
            ('GET', rf'/api/nodes/(?P<id>{ID})/code-targets',
             lambda q, id: gui_api.code_targets_payload(ctx, id, q.get('changedPath'))),
            ('GET', r'/api/history', lambda q: gui_api.history_list(
                ctx, one(q, 'node'), one(q, 'entity'), one(q, 'target'), one(q, 'limit'), one(q, 'offset'))),
            ('GET', rf'/api/history/(?P<id>{ID})', lambda q, id: gui_api.history_trace(ctx, id)),
            ('GET', rf'/api/history/(?P<id>{ID})/diff',
             lambda q, id: gui_api.history_diff(ctx, id, one(q, 'entity'), one(q, 'target'))),
            ('GET', r'/api/quality', lambda q: gui_api.quality_payload(ctx, one(q, 'node'))),
            ('GET', r'/api/views', lambda q: gui_api.views_payload(ctx)),
            ('GET', rf'/api/views/(?P<id>{ID})', lambda q, id: gui_api.view_payload(ctx, id)),
            ('GET', r'/api/artifacts', lambda q: gui_api.artifacts_payload(ctx)),
            ('GET', rf'/api/artifacts/(?P<id>{ID})', lambda q, id: gui_api.artifact_payload(ctx, id)),
            ('GET', r'/api/overview', lambda q: overview_payload(
                ctx, self.overview, _int(one(q, 'topImpact'), 'topImpact'), _int(one(q, 'recent'), 'recent'),
                _flag(one(q, 'drift')))),
            ('GET', r'/api/drift', lambda q: gui_api.drift_payload(ctx)),
            ('GET', r'/api/open-items', lambda q: gui_api.open_items_payload(ctx, one(q, 'who'), one(q, 'offset'),
                                                                             one(q, 'category'))),
            ('GET', r'/api/pending', lambda q: gui_pending.pending_payload(ctx)),  # prepared requests awaiting a person
            ('GET', r'/api/pending/item', lambda q: gui_approve.item_payload(ctx, one(q, 'path'), one(q, 'lang'))),
            ('GET', r'/api/deferred', lambda q: gui_deferred.deferred_payload(ctx)),  # applied, awaiting review
            ('GET', r'/api/steps', lambda q: steps_payload(ctx)),
            # The Structure tab: the business flows, one flow, the Nodes on no flow; the layers and their types,
            # one layer's types, one type's Nodes, one Node's steps.
            ('GET', r'/api/structure', lambda q: gui_structure.structure_flows(ctx, one(q, 'offset'))),
            ('GET', rf'/api/structure/flow/(?P<id>{ID})', lambda q, id: gui_structure.structure_flow(ctx, id, one(q, 'offset'))),
            ('GET', rf'/api/structure/flow/(?P<id>{ID})/rests',
             lambda q, id: gui_structure.structure_rests(ctx, id, one(q, 'at'), one(q, 'box'), one(q, 'offset'))),
            ('GET', r'/api/structure/unassigned', lambda q: gui_structure.structure_unassigned(ctx, one(q, 'offset'))),
            ('GET', r'/api/structure/layers', lambda q: gui_structure.structure_layers(ctx)),
            ('GET', r'/api/structure/layer/(?P<layer>[A-Za-z0-9]{1,8})',
             lambda q, layer: gui_structure.structure_layer(ctx, layer, one(q, 'offset'))),
            ('GET', r'/api/structure/area',
             lambda q: gui_structure.structure_area(ctx, one(q, 'layer'), one(q, 'area'), one(q, 'offset'))),
            ('GET', rf'/api/structure/node/(?P<id>{ID})', lambda q, id: gui_structure.structure_node(ctx, id)),
            ('GET', r'/api/bulk', lambda q: bulk_answer(ctx, self.bulk, self.bulk_cache)),
            ('GET', rf'/api/bulk/nodes/(?P<id>{ID})', lambda q, id: bulk_node_payload(ctx, self.bulk, self.bulk_cache, id)),
            ('GET', rf'/api/bulk/sections/(?P<id>{SECTION_ID})', lambda q, id: bulk_section_payload(ctx, self.bulk, id)),
            ('GET', rf'/api/reports/(?P<id>{ID})', lambda q, id: self.report_payload(id, q)),
            ('GET', r'/api/exports', lambda q: exports_payload(ctx, self.currency, _budget(one(q, 'budgetMs')))),
            ('GET', r'/api/home', lambda q: gui_find.home_payload(ctx, self.bulk, self.bulk_cache)),
            ('GET', r'/api/find', lambda q: gui_find.find_list(ctx, {name: one(q, name) for name in gui_find.FIND_ARGS},
                                                              self.overview, self.bulk, self.bulk_cache)),
            ('GET', r'/api/review/summary', lambda q: gui_review.summary_payload(ctx)),
            ('GET', rf'/api/review/edges/(?P<id>{ID})', lambda q, id: gui_review.edge_payload(ctx, id, self.bulk)),
            ('GET', r'/api/review/sessions', lambda q: gui_sessions.sessions_payload(ctx, one(q, 'limit'), one(q, 'offset'))),
            ('GET', rf'/api/review/sessions/(?P<id>{ID})', lambda q, id: gui_sessions.session_payload(ctx, id)),
            ('GET', rf'/api/focus/node/(?P<id>{ID})', lambda q, id: gui_focus.focus_node(ctx, id)),
            ('GET', rf'/api/focus/node/(?P<id>{ID})/group',
             lambda q, id: gui_focus.focus_group(ctx, id, *(one(q, name) for name in gui_focus.GROUP_ARGS))),
            ('GET', rf'/api/focus/node/(?P<id>{ID})/reach', lambda q, id: gui_lens.focus_reach(ctx, id, one(q, 'dir'))),
            ('GET', rf'/api/focus/rule/(?P<id>{ID})', lambda q, id: gui_lens.focus_rule(ctx, id)),
            ('GET', rf'/api/focus/file/(?P<id>{ID})', lambda q, id: gui_lens.focus_file(ctx, id)),
            ('GET', rf'/api/focus/file/(?P<id>{ID})/group',
             lambda q, id: gui_lens.focus_file_group(ctx, id, *(one(q, name) for name in gui_lens.FILE_GROUP_ARGS))),
            # Where a Node came from, document, input batch and ChangeSet Focus, and file Focus's way back to its document.
            ('GET', rf'/api/focus/node/(?P<id>{ID})/source', lambda q, id: gui_source.focus_source(ctx, id)),
            ('GET', rf'/api/focus/node/(?P<id>{ID})/source/group',
             lambda q, id: gui_source.focus_source_group(ctx, id, *(one(q, name) for name in gui_source.SOURCE_GROUP_ARGS))),
            ('GET', rf'/api/focus/doc/(?P<id>{DOCUMENT_ID})', lambda q, id: gui_source.focus_doc(ctx, id)),
            ('GET', rf'/api/focus/doc/(?P<id>{DOCUMENT_ID})/group',
             lambda q, id: gui_source.focus_doc_group(ctx, id, *(one(q, name) for name in gui_source.DOC_GROUP_ARGS))),
            ('GET', rf'/api/focus/batch/(?P<id>{ID})', lambda q, id: gui_source.focus_batch(ctx, id)),
            ('GET', rf'/api/focus/batch/(?P<id>{ID})/group',
             lambda q, id: gui_source.focus_batch_group(ctx, id, *(one(q, name) for name in gui_source.BATCH_GROUP_ARGS))),
            ('GET', rf'/api/focus/change/(?P<id>{ID})', lambda q, id: gui_history.focus_change(ctx, id)),
            ('GET', rf'/api/focus/change/(?P<id>{ID})/group',
             lambda q, id: gui_history.focus_change_group(ctx, id, *(one(q, name) for name in gui_history.CHANGE_GROUP_ARGS))),
            ('GET', rf'/api/focus/file/(?P<id>{ID})/doc', lambda q, id: gui_source.focus_file_doc(ctx, id)),
            ('POST', r'/api/export', lambda body: export_document(ctx, body)),
            *writes,
        ]

    def rendered(self, kind, identity, render):
        """Render a document and keep its sourceHash for the saved-files list (called inside CORE_GATE).

        A preview computes exactly what the list would compute for a saved file of the same document and
        options, so the list need not compute it again. Kept only when the model state did not move meanwhile.
        Keeping the value is a saving only: whatever goes wrong with it, the render and its errors stay as they are.
        """
        try:
            before = self.currency.state(self.ctx)
        except Exception:  # noqa: BLE001 - the render below reports the store's state itself
            before = None
        result = render()
        try:
            if before is not None and self.currency.state(self.ctx) == before:
                self.currency.remember(self.ctx, {'kind': kind, 'id': identity, 'options': result.get('options')},
                                       result['sourceHash'], before)
        except Exception:  # noqa: BLE001
            pass
        return result

    def report_options(self, query):
        opts = {}
        for key, name in (('topImpact', 'topImpact'), ('recentChanges', 'recent')):
            value = _int((query.get(name) or [None])[0], name)
            if value is not None:
                opts[key] = value
        drift = _flag((query.get('drift') or [None])[0])
        if drift is not None:
            opts['drift'] = drift
        for key in ('diagram', 'lang'):
            value = (query.get(key) or [None])[0]
            if value:
                opts[key] = value
        return opts

    def report_payload(self, kind, query):
        format = (query.get('format') or ['markdown'])[0]
        if kind == SOURCE_MAP:
            lang = (query.get('lang') or ['en'])[0]
            payload = source_report_payload(self.ctx, self.bulk, self.bulk_cache, format, lang)
            return payload
        result = render_report(self.ctx.store, kind, format, self.report_options(query))
        args = ['report', kind, '--format', format]
        return {'result': result, 'gui': {'cli': self.ctx.cli(*args)}}


def _int(value, name):
    return None if value in (None, '') else gui_api.integer(value, name, 1, 100, None)


def _budget(value):
    """`budgetMs` of /api/exports in seconds (None: compute every sourceHash in this request)."""
    number = gui_api.integer(value, 'budgetMs', 0, 10000, None)
    return None if number is None else number / 1000


def _flag(value):
    if value in (None, ''):
        return None
    if value not in ('true', 'false', '1', '0'):
        raise ValueError('flags must be true or false')
    return value in ('true', '1')


class Handler(BaseHTTPRequestHandler):
    server_version = 'InspanGUI'
    sys_version = ''
    app = None  # set by serve()

    def log_message(self, format, *args):
        if os.environ.get('INSPAN_DEBUG'):
            super().log_message(format, *args)

    # --- responses ---------------------------------------------------------------------------
    def _send(self, status, body, content_type, csp=CSP):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', csp)
        try:
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)
        except ConnectionError:
            # The browser closed the tab or left the screen before a slow answer was ready (broken pipe,
            # reset, abort). Nobody is left to answer, so no error answer is tried on the same socket.
            self.close_connection = True
            self.log_message('client closed the connection before the answer: %s', self.requestline)

    def _json(self, status, value):
        """Send `value` as JSON. NaN and Infinity are not JSON (a browser cannot parse them): an answer that
        holds one, taken from a record on disk, is not sent; the request answers 500 with a body that parses."""
        try:
            body = gui_api.json_body(value)
        except ValueError as exc:
            status = 500
            body = gui_api.json_body({'error': with_action({
                'code': 'INTERNAL_ERROR', 'message': f'the answer holds a value that is not JSON (a record with NaN, '
                                                     f'Infinity or a number beyond a float?), so it was not sent: {exc}',
                'type': 'ValueError'})})
        self._send(status, body, 'application/json; charset=utf-8')

    def _error(self, status, code, message):
        self._json(status, {'error': with_action({'code': code, 'message': message})})

    # Errors the standard library raises before dispatch (a request line with unencoded non-ASCII
    # bytes or spaces, an oversized line or header, an unknown method) answer in the same JSON shape.
    STDLIB_ERROR_CODES = {501: 'METHOD_NOT_ALLOWED'}

    def send_error(self, code, message=None, explain=None):
        self.close_connection = True
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = 'error'
        text = message or phrase
        if code == 400:
            text += '; percent-encode non-ASCII characters and spaces in the URL'
        self._error(code, self.STDLIB_ERROR_CODES.get(code, 'INVALID_INPUT' if code < 500 else 'INTERNAL_ERROR'), text)

    # --- request checks ----------------------------------------------------------------------
    def _hosts(self):
        """Host values a browser sends for this server; port 80 is sent without the port."""
        port = self.server.server_address[1]
        hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
        return hosts | {'127.0.0.1', 'localhost'} if port == 80 else hosts

    def _host_ok(self):
        return self.headers.get('Host') in self._hosts()

    def _api_allowed(self):
        origin = self.headers.get('Origin')
        if origin is not None and origin not in {f'http://{host}' for host in self._hosts()}:
            return False
        site = self.headers.get('Sec-Fetch-Site')
        if site is not None and site != 'same-origin':
            return False
        token = self.headers.get('X-Inspan-Token') or ''
        return secrets.compare_digest(token.encode('utf-8', 'replace'), self.app.token.encode('ascii'))

    def _document_allowed(self):
        """A rendered document is opened by the page's frame (same-origin) or typed into the address bar (none); a
        browser that says another site asked is refused before anything is rendered. No Sec-Fetch-Site: allowed."""
        return self.headers.get('Sec-Fetch-Site') in (None, 'same-origin', 'none')

    # --- dispatch -----------------------------------------------------------------------------
    def do_GET(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch()

    def _not_allowed(self):
        self._error(405, 'METHOD_NOT_ALLOWED', 'method not allowed')

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _not_allowed

    def _dispatch(self):
        if not self._host_ok():
            return self._error(403, 'FORBIDDEN_ORIGIN', 'unexpected Host header')
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        if path.startswith('/api/'):
            if not self._api_allowed():
                return self._error(403, 'FORBIDDEN_ORIGIN', 'cross-site request or missing GUI token')
            return self._api(path, parse_qs(parts.query, keep_blank_values=True))
        if self.command == 'POST':
            return self._not_allowed()
        document = re.fullmatch(rf'/(views|reports)/({ID})/render\.html', path)
        if document:
            if not self._document_allowed():
                return self._error(403, 'FORBIDDEN_ORIGIN', 'cross-site request')
            return self._document(document.group(1), document.group(2), parse_qs(parts.query))
        return self._static(path)

    def _static(self, path):
        if path == '/favicon.ico':
            return self._send(204, b'', 'image/x-icon')
        name = 'index.html' if path in ('/', '/index.html') else path.lstrip('/')
        if name not in STATIC:
            return self._error(404, 'NOT_FOUND', 'not found')
        if name == 'index.html':
            body = self.app.index.encode('utf-8')
        else:
            file = self.app.root / name
            # A symlink anywhere below the static folder (vendor/ included) changes the resolved path.
            if file.resolve() != self.app.root.resolve() / name or not file.is_file():
                return self._error(404, 'NOT_FOUND', 'not found')
            body = file.read_bytes()
        self._send(200, body, STATIC[name])

    def _gate(self, function, *args, timeout=None, follow=True):
        if not CORE_GATE.acquire(timeout=GATE_TIMEOUT if timeout is None else timeout):
            raise ApiError(423, 'GUI_BUSY', 'another GUI request is still using the project; retry')
        try:
            if follow:  # every request but the status poll: an auto-found ledger follows its newest edition
                self.app.follow_ledger()
            return function(*args)
        finally:
            CORE_GATE.release()

    def _write(self, function):
        """Run a write route: WRITE_GATE first and without waiting, then CORE_GATE as every Core call.

        A second write answers GUI_BUSY at once. The gate is released when the files are written, before
        the answer is sent, so the POST a page sends right after its answer is not refused.
        """
        if not WRITE_GATE.acquire(blocking=False):
            raise ApiError(423, 'GUI_BUSY', 'another change is being prepared or applied; nothing was written, try again when it is done')
        try:
            return self._gate(function)
        finally:
            WRITE_GATE.release()

    def _internal(self, exc):
        """Unexpected failure: a JSON 500, never a dropped connection or a traceback page."""
        if os.environ.get('INSPAN_DEBUG'):
            import traceback
            traceback.print_exc()
        self._json(500, {'error': with_action({'code': 'INTERNAL_ERROR', 'message': str(exc), 'type': type(exc).__name__})})

    def _api(self, path, query):
        if path == '/api/status' and self.command in ('GET', 'HEAD'):
            # The status poll must not queue behind a long report: a held gate means busy.
            try:
                return self._json(200, self._gate(gui_api.status_payload, self.app.ctx, timeout=STATUS_GATE_TIMEOUT,
                                                  follow=False))
            except ApiError:
                # `source` tells the badge this is the GUI's own request, not another Core operation writing.
                return self._json(200, {'result': {'state': 'busy', 'source': 'gui', 'pending': [],
                                                   'message': 'the GUI is computing another request'}, 'gui': {}})
            except HANDLED_ERRORS as exc:
                status, body = error_for(exc)
                return self._json(status, body)
            except Exception as exc:
                return self._internal(exc)
        try:
            accepted = []  # the methods of the routes this path has, when none of them is the request's
            for method, pattern, handler in self.app.table:
                match = pattern.fullmatch(path)
                if not match:
                    continue
                if self.command not in (method, 'HEAD' if method == 'GET' else method):
                    accepted.append(method)
                    continue
                groups = match.groupdict()
                if method == 'GET':
                    payload = self._gate(lambda: handler(query, **groups))
                else:
                    body = self._body()  # read and checked before any gate: a slow or refused body holds nothing
                    run = self._write if isinstance(handler, WriteRoute) else self._gate
                    payload = run(lambda: handler(body, **groups))
                return self._json(200, payload)
            if accepted:
                raise ApiError(405, 'METHOD_NOT_ALLOWED', f'{path} accepts {" and ".join(accepted)}')
            raise ApiError(404, 'NOT_FOUND', f'no API route {path}')
        except ApiError as exc:
            self._error(exc.status, exc.code, str(exc))
        except HANDLED_ERRORS as exc:
            status, body = error_for(exc)
            self._json(status, body)
        except Exception as exc:  # unexpected: report, never a traceback page
            self._internal(exc)

    def _body(self):
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            raise ApiError(400, 'INVALID_INPUT', 'invalid Content-Length') from None
        if length < 0:  # rfile.read(-1) would wait for the client to close
            raise ApiError(400, 'INVALID_INPUT', 'invalid Content-Length')
        if length > MAX_BODY:
            raise ApiError(413, 'PAYLOAD_TOO_LARGE', f'request body exceeds {MAX_BODY} bytes')
        if not (self.headers.get('Content-Type') or '').startswith('application/json'):
            raise ApiError(400, 'INVALID_INPUT', 'request body must be application/json')
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8'))
        except (UnicodeDecodeError, ValueError, RecursionError):  # not UTF-8, not JSON, nested too deep
            raise ApiError(400, 'INVALID_INPUT', 'request body is not valid JSON') from None
        if not isinstance(body, dict):
            raise ApiError(400, 'INVALID_INPUT', 'request body must be a JSON object')
        return body

    def _document(self, kind, identity, query):
        checking = self.command == 'GET' and self.headers.get(PREVIEW_HEADER) == 'check'
        if self.command == 'GET' and not checking:
            kept = self.app.handoff.take(self.path)  # the frame loading what the page has just checked
            if kept is not None:
                return self._send(200, kept, 'text/html; charset=utf-8', DOCUMENT_HEADER_CSP)
        try:
            if kind == 'views':
                lang = (query.get('lang') or ['en'])[0]
                render = lambda: render_view(self.app.ctx.store, identity, 'html', lang)  # noqa: E731
            elif identity == SOURCE_MAP:
                lang = (query.get('lang') or ['en'])[0]
                render = lambda: source_report_payload(  # noqa: E731
                    self.app.ctx, self.app.bulk, self.app.bulk_cache, 'html', lang)['result']
            else:
                opts = self.app.report_options(query)
                render = lambda: render_report(self.app.ctx.store, identity, 'html', opts)  # noqa: E731
            result = self._gate(self.app.rendered, 'view' if kind == 'views' else 'report', identity, render)
        except ApiError as exc:
            return self._error(exc.status, exc.code, str(exc))
        except HANDLED_ERRORS as exc:
            status, body = error_for(exc)
            return self._json(status, body)
        except Exception as exc:
            return self._internal(exc)
        body = result['content'].encode('utf-8')
        if checking:
            self.app.handoff.put(self.path, body)
        self._send(200, body, 'text/html; charset=utf-8', DOCUMENT_HEADER_CSP)


def _cwd():
    try:
        return Path.cwd()
    except OSError:  # a removed folder: only <app>/design/ and <app>/ are looked in
        return None


def pair_stats(bulk):
    """(mtime_ns, size) of a ledger and an index, None for a file that cannot be read: has the pair changed."""
    stats = []
    for path in bulk[:2]:
        try:
            stat = Path(path).stat()
            stats.append((stat.st_mtime_ns, stat.st_size))
        except OSError:
            stats.append(None)
    return tuple(stats)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # A page opens several API and module connections before the accept loop can
    # service them. Keep the listening queue large enough for that startup burst.
    request_queue_size = 128
    # POSIX: rebind right after a restart (TIME_WAIT). Windows SO_REUSEADDR would let
    # another process bind the same port, so it stays off there.
    allow_reuse_address = os.name != 'nt'

    def handle_error(self, request, client_address):
        """A client that went away mid-request is not a server fault: no traceback on stderr."""
        if isinstance(sys.exc_info()[1], ConnectionError) and not os.environ.get('INSPAN_DEBUG'):
            return
        super().handle_error(request, client_address)


def left_out_line(exc):
    """The stderr line of a found ledger that cannot be read (make_server, and follow_ledger when it is picked again)."""
    return f'ledger: left out, it cannot be read ({exc}); start with --ledger <ledger> --index <index>'


def make_server(project=None, port=0, export_dir=None, bulk=None, edit=False, work_dir=None, bulk_auto=False):
    """Bind 127.0.0.1:port for the project. Raises CLIError GUI_PORT_IN_USE when taken.

    `edit` puts the three review write routes and the two pending decisions into the route table; `work_dir` is where sessions and defers
    are read and, with `edit`, written (default `<app>/design/gui`), refused inside managed data like `export_dir`.
    `edit` is False here, so a server made in code (a test, an embedding tool) writes no review file and applies
    nothing unless it asks; `inspan gui` passes True unless `--read-only`.
    """
    store = find_project(project)
    if not (static_directory() / 'index.html').is_file():
        raise FileNotFoundError('bundled GUI files are missing; reinstall inspan')
    try:
        server = Server(('127.0.0.1', port), Handler)
    except OSError as exc:
        if exc.errno in (errno.EADDRINUSE, getattr(errno, 'WSAEADDRINUSE', -1)):
            raise CLIError('GUI_PORT_IN_USE', f'port {port} is already in use; pick another --port or 0') from exc
        raise
    try:
        app = App(store, server.server_address[1], export_dir, bulk, edit, work_dir, bulk_auto)
        if bulk is not None:
            # A wrong --ledger/--index/--root fails at startup, not as a missing card. What counts as a ledger that
            # cannot be read is what /api/bulk answers as ledger_unreadable (bulk_read); any other error fails the start.
            _, exc = bulk_read(app.ctx, bulk)
            if exc is not None:
                if not bulk_auto:
                    raise exc
                # A ledger the CLI found by itself (`bulk_auto`) that cannot be read is left out, not a failed start.
                line = left_out_line(exc)
                print(line, file=sys.stderr, flush=True)
                app = App(store, server.server_address[1], export_dir, None, edit, work_dir, bulk_auto)
                app.ctx.ledger_left_out = True  # its restart line names --ledger/--index again (gui_source.found_ledger)
                app.left_out = (Path(bulk[0]), Path(bulk[1]), pair_stats(bulk))  # follow_ledger skips it while unchanged
                app.left_out_line = line  # and says it again when it picks it once more
    except BaseException:
        server.server_close()  # a refused --export-dir or --work-dir must not leave the port bound
        raise
    server.RequestHandlerClass = type('BoundHandler', (Handler,), {'app': app})
    server.app = app
    return server


def serve(project=None, port=0, open_browser=True, export_dir=None, bulk=None, edit=False, work_dir=None, bulk_auto=False):
    server = make_server(project, port, export_dir, bulk, edit, work_dir, bulk_auto)
    url = f'http://127.0.0.1:{server.server_address[1]}/'
    print(f'Inspan GUI: {url}  (Ctrl+C to stop)', file=sys.stderr, flush=True)
    print(f'project: {server.app.ctx.app}  export folder: {server.app.ctx.export_dir}', file=sys.stderr, flush=True)
    review = ('batches can be prepared, and the pending card approves, applies or rejects what you review there; erasures '
              'and repairs stay in your terminal (--read-only turns this off)' if edit
              else '--read-only: nothing is prepared, approved or applied (start without --read-only to do it in the page)')
    print(f'review: {review}  work folder: {server.app.ctx.work_dir}', file=sys.stderr, flush=True)
    if not server.app.ctx.export_dir.is_dir():  # a mistyped --export-dir shows here, not at the first save
        print('note: the export folder does not exist yet; the first save creates it (subfolders must already exist)',
              file=sys.stderr, flush=True)
    if open_browser:
        threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return {'status': 'stopped', 'url': url, 'project': str(server.app.ctx.app)}
