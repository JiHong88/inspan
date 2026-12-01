"""Saving documents from the GUI: POST /api/export, the one disk write every `inspan gui` server has.

`inspan gui` (unless `--read-only`) adds the review writes of gui_sessions, which go to another folder
(the work folder), and the pending card's approve, apply and reject (gui_approve), which write next to the prepared
files under design/; neither touches what is saved here.

A save renders with the same Core function as `inspan render` / `inspan report` and writes
with the CLI's exclusive-create rule (`cli.main.write_output_bytes`): existing files are
never replaced and managed paths are refused. Paths are relative to the export folder
(default `<app>/design/docs/`). `.exports.json` in that folder records what was saved
and from which sourceHash, so the GUI can say when a saved file is behind the model;
saved files are never edited afterwards.

An index that cannot be read (cut short, edited into another shape, not a regular file)
is never taken for an empty one: the list reports it, a save writes the document but
leaves the index byte for byte as found (`indexed: false` and a warning in the answer)
until a person restores it or moves it away.
"""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import time

from ..cli.main import CLIError, write_output_bytes
from .api import MAX_AGE, records_signature
from ..core.model_store import RecoveryRequiredError, StoreBusyError, StoreError, atomic_write, encode_json
from ..report.renderer import KINDS, parse_options, render_report, report_identity
from ..intake.source_report import LANGUAGES as SOURCE_LANGUAGES, render_source_map
from ..report.view_renderer import FORMATS, LANGUAGES as VIEW_LANGUAGES, render_view

INDEX = '.exports.json'
EXTENSIONS = {'markdown': ('.md', '.markdown'), 'html': ('.html', '.htm')}
CURRENCY_LIMIT = 256  # computed sourceHash values kept (one per View, per report option set)
SOURCE_MAP = 'source-map'


def _timestamp():
    from ..core.apply_engine import timestamp
    return timestamp()


def target_path(ctx, relative, format):
    """Resolve a GUI-supplied path inside the export folder; refuse anything else."""
    if not isinstance(relative, str) or not relative.strip():
        raise ValueError('path must be a file name inside the export folder')
    pure = PurePosixPath(relative.replace('\\', '/'))
    if pure.is_absolute() or any(part in ('', '.', '..') for part in pure.parts) or ':' in relative:
        raise ValueError('path must be relative to the export folder without . or .. parts')
    if any(part.startswith('.') for part in pure.parts):
        raise ValueError('hidden names are not allowed in export paths')
    if pure.suffix.lower() not in EXTENSIONS[format]:
        raise ValueError(f'a {format} file name must end with {" or ".join(EXTENSIONS[format])}')
    base = ctx.export_dir
    target = base.joinpath(*pure.parts)
    if base.resolve() not in target.parent.resolve().parents and target.parent.resolve() != base.resolve():
        raise ValueError('path leaves the export folder')
    if target.parent != base and not target.parent.is_dir():
        raise ValueError(f'folder does not exist in the export folder: {pure.parent.as_posix()}')
    return target


def _render(ctx, request):
    kind = request.get('kind')
    format = request.get('format')
    if format not in FORMATS:
        raise ValueError('format must be markdown or html')
    if kind == 'view':
        view_id = request.get('id')
        if not isinstance(view_id, str):
            raise ValueError('id must name a View')
        opts = request.get('options') or {}
        if not isinstance(opts, dict):
            raise ValueError('options must be an object')
        lang = opts.get('lang', 'en')
        if set(opts) - {'lang'} or lang not in VIEW_LANGUAGES:
            raise ValueError('a View document takes only lang: ' + ' or '.join(VIEW_LANGUAGES))
        args = ['render', view_id, '--format', format] + (['--lang', lang] if lang != 'en' else [])
        return render_view(ctx.store, view_id, format, lang), view_id, args
    if kind == 'report':
        report = request.get('report', 'design-status')
        opts = request.get('options') or {}
        if not isinstance(opts, dict):
            raise ValueError('options must be an object')
        if report == SOURCE_MAP:
            lang = opts.get('lang', 'en')
            if set(opts) - {'lang'} or lang not in SOURCE_LANGUAGES:
                raise ValueError('the source-map report takes only lang: en or ko')
            data = _source_data(ctx)
            return (render_source_map(data, format, lang), report,
                    ['bulk', 'map', str(ctx.bulk[0]), '--index', str(ctx.bulk[1]), '--format', format, '--lang', lang])
        if report not in KINDS:
            raise ValueError(f'unknown report: {report}')
        args = ['report', report, '--format', format]
        for key, flag in (('topImpact', '--top-impact'), ('recentChanges', '--recent'), ('diagram', '--diagram'),
                          ('lang', '--lang')):
            if key in opts:
                args += [flag, opts[key]]
        if opts.get('drift') is False:
            args.append('--no-drift')
        return render_report(ctx.store, report, format, opts), report, args
    raise ValueError('kind must be view or report')


def _source_data(ctx):
    """The server's cached source map; the report needs inspan gui --ledger --index."""
    from .overview import bulk_source_map
    bulk = getattr(ctx, 'bulk', None)
    if bulk is None:
        raise ValueError('the source-map report needs inspan gui --ledger <ledger> --index <index>')
    return bulk_source_map(ctx, bulk, ctx.bulk_cache)[0]


def load_index(ctx):
    """(entries, problem) of the export index; `problem` is None for a missing or a well-formed file.

    A file that is there but is not a regular file holding `{"exports": [object, …]}` gets a problem
    text. The entries that can still be read are returned for the list, and nothing may replace the
    file. A UTF-8 byte order mark is accepted.
    """
    path = ctx.export_dir / INDEX
    if not os.path.lexists(path):
        return [], None
    if not path.is_file():
        return [], 'it is not a regular file'
    try:
        value = json.loads(path.read_bytes().decode('utf-8-sig'))
    except OSError as exc:
        return [], f'the file cannot be opened ({exc.strerror or exc})'
    except (ValueError, RecursionError) as exc:  # cut short, not JSON, not UTF-8, nested too deep
        return [], f'it is not valid JSON ({exc})'
    items = value.get('exports') if isinstance(value, dict) else None
    if not isinstance(items, list):
        return [], 'it is not an export index (an object with an "exports" list)'
    entries = [item for item in items if isinstance(item, dict)]
    if len(entries) != len(items):
        return entries, f'{len(items) - len(entries)} of its {len(items)} entries are not objects'
    if path.is_symlink():  # readable, but the index is only ever replaced as a regular file (model_store.atomic_write)
        return entries, 'it is a symbolic link'
    return entries, None


def export_document(ctx, request):
    if not isinstance(request, dict):
        raise ValueError('export request must be a JSON object')
    unknown = set(request) - {'kind', 'id', 'report', 'format', 'path', 'options'}
    if unknown:
        raise ValueError(f'unknown export fields: {", ".join(sorted(unknown))}')
    format = request.get('format')
    if format not in FORMATS:
        raise ValueError('format must be markdown or html')
    target = target_path(ctx, request.get('path'), format)
    if os.path.lexists(target):  # write_output_bytes refuses too; this names the conflict
        raise CLIError('OUTPUT_EXISTS', f'output already exists; saved files are never replaced: {target}')
    currency = getattr(ctx, 'currency', None)
    before = currency.state(ctx) if currency is not None else None
    result, identity, args = _render(ctx, request)
    if request['kind'] == 'view' and result['validation']['structural'] == 'failed':
        raise CLIError('INVALID_MODEL', 'the model has structural errors, so this View document (with placeholders '
                                        'for broken or missing Nodes) is not saved; run inspan validate')
    data = result['content'].encode('utf-8')
    try:
        ctx.export_dir.mkdir(parents=True, exist_ok=True)  # the GUI's own folder; subfolders must exist
        write_output_bytes(target, data, ctx.store)
    except FileExistsError as exc:  # created by someone else since the check above
        raise CLIError('OUTPUT_EXISTS', f'output already exists; saved files are never replaced: {target}') from exc
    except (OSError, StoreError) as exc:
        # The store is fine; only this file could not be written (name too long, no permission, disk full).
        # Same code as `inspan render --out` / `inspan report --out`.
        raise CLIError('OUTPUT_WRITE_FAILED', str(exc)) from exc
    relative = target.relative_to(ctx.app).as_posix() if ctx.app in target.parents else str(target)
    entry = {'path': relative, 'kind': request['kind'], 'id': identity, 'format': format,
             'options': result.get('options'), 'sourceHash': result['sourceHash'], 'exportedAt': _timestamp()}
    warnings = result['validation'].get('warnings', []) if request['kind'] == 'view' else result['warnings']
    entries, problem = load_index(ctx)  # read right before the write: an index that cannot be read is never replaced
    if problem is None:
        atomic_write(ctx.export_dir / INDEX, encode_json({'kind': 'gui_exports', 'exports': entries + [entry]}))
    else:
        warnings = [*warnings, f'{target} was saved but is not recorded: the saved-files index {ctx.export_dir / INDEX} '
                    f'cannot be used ({problem}) and was left as it is; restore it, or move it away to start a new index']
    try:
        if currency is not None and currency.state(ctx) == before:
            currency.remember(ctx, entry, result['sourceHash'], before)  # the save just computed it for this snapshot
    except Exception:  # noqa: BLE001
        # The document and its record are on disk: keeping the value is a saving only. A writer that started
        # during the render (busy store, recovery barrier) must not turn a finished save into an error.
        pass
    return {'result': {'outputPath': str(target), 'sourceHash': result['sourceHash'], 'contentBytes': len(data),
                       'entry': entry, 'indexed': problem is None, 'warnings': warnings},
            'gui': {'cli': ctx.cli(*args, '--out', target)}}


def _digest(path):
    """sha256 of a working document's bytes (None when it cannot be read; the computation then says why)."""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


class Currency:
    """Current sourceHash of each saved document, computed once per model state.

    A value is kept under (snapshotHash, record folders, document), so listing the saved files again
    costs nothing until the model or its records change. One View has one value (formats and languages
    share the sourceHash); one report has one per option set. Reports reuse the overview cache (the same
    collected figures, with the open items the report shows and the Overview does not: an entry of its own)
    and only hash them, so the list never re-renders a report.

    Report and source-map values also depend on application files the key cannot see (drift, observation
    states, the ledger's sources), so they are computed again after MAX_AGE like the overview itself;
    until then the last value is still answered and marked as not fresh. A View's value depends on the
    model and its records only and stays until they change.
    """

    def __init__(self, overview, clock=time.monotonic):
        self.overview = overview
        self.clock = clock
        self.entries = {}  # key -> (computed at, sourceHash or None, error text or None)

    def state(self, ctx):
        """What every cached value is valid for: the snapshot and the record folders."""
        return (ctx.cache.current().snapshot_hash, records_signature(ctx.store))

    def _plan(self, ctx, entry, state):
        """(cache key, seconds the value stays fresh or None, function computing the sourceHash) of an index entry."""
        kind, identity = entry['kind'], entry['id']
        options = entry.get('options') or {}
        if not isinstance(options, dict):
            raise ValueError('options must be an object')
        if kind == 'report' and identity == SOURCE_MAP:
            from ..intake.source_report import source_identity
            lang = options.get('lang', 'en')
            bulk = getattr(ctx, 'bulk', None) or ()
            files = tuple(_digest(path) for path in bulk[:2])  # the ledger and the index, as the source-map cache keys them
            return ((kind, identity, lang, files, state), MAX_AGE,
                    lambda: source_identity(_source_data(ctx), lang))
        if kind == 'report':
            opts, diagram, lang = parse_options(identity, options)

            def report_hash():
                data, _ = self.overview.get(ctx, opts, with_open_items=True)
                return report_identity(identity, opts, diagram, data, ctx.query().edges.values(), lang)[0]
            return (kind, identity, tuple(sorted(opts.items())), diagram, lang, state), MAX_AGE, report_hash
        if kind == 'view':
            # Any format and language give the same sourceHash; Markdown is the cheaper render.
            return ((kind, identity, state), None,
                    lambda: _render(ctx, {'kind': 'view', 'format': 'markdown', 'id': identity})[0]['sourceHash'])
        raise ValueError(f'unknown export kind: {kind}')

    def lookup(self, ctx, entry, state=None, compute=True):
        """(sourceHash or None, error text or None, fresh) for one index entry.

        A fresh cached value is answered as it is. Otherwise the value is computed when `compute` is true;
        when it is not, the last known value (or nothing) comes back with fresh False. A busy or
        recovery-blocked store raises instead of being remembered as this document's error.
        """
        state = self.state(ctx) if state is None else state
        key, max_age, function = self._plan(ctx, entry, state)
        hit = self.entries.get(key)
        if hit and (max_age is None or self.clock() - hit[0] < max_age):
            return hit[1], hit[2], True
        if not compute:
            return (hit[1], hit[2], False) if hit else (None, None, False)
        try:
            value, error = function(), None
        except (StoreBusyError, RecoveryRequiredError):
            raise
        except (ValueError, KeyError, TypeError, OSError) as exc:
            value, error = None, _message(exc)
        self._store(key, value, error)
        return value, error, True

    def remember(self, ctx, entry, source_hash, state=None):
        """Keep a sourceHash a save has just computed for `state`, so the list does not compute it again."""
        try:
            key = self._plan(ctx, entry, self.state(ctx) if state is None else state)[0]
        except (ValueError, KeyError, TypeError):
            return
        self._store(key, source_hash, None)

    def _store(self, key, value, error):
        if len(self.entries) >= CURRENCY_LIMIT:
            self.entries.clear()
        self.entries[key] = (self.clock(), value, error)

    def source_hash(self, ctx, entry):
        """The current sourceHash of one index entry (cached); raises ValueError when it cannot be computed."""
        value, error, _ = self.lookup(ctx, entry)
        if error is not None:
            raise ValueError(error)
        return value


def _message(exc):
    # str(KeyError('x')) is "'x'"; report the message itself (as cli.error_envelope does).
    return exc.args[0] if isinstance(exc, KeyError) and exc.args and isinstance(exc.args[0], str) else str(exc)


def exports_payload(ctx, currency, budget=None):
    """The saved files, newest first, each with whether it is still current.

    `budget` (seconds) bounds the time this call spends computing sourceHash values: values already known
    for the model state are always answered, and what is left when the budget is used up comes back with
    `pending: true` (plus the last known `current`, when there is one) for the caller to ask again. Each call
    with a budget above 0 computes at least one value, so repeated calls finish. None computes everything.

    `index.state` is `unreadable` when `.exports.json` cannot be used as the index; `warnings` says so, and
    a save then writes its document without recording it until the file is restored or moved away (the file
    is never rewritten).
    `exportDirExists` is false until the folder is there: the first save creates it, `inspan … --out` does not,
    so the page says so next to the command it offers.
    `gui.sourceMap` names the ledger and index the server follows now (`ctx.bulk`): the ones of `inspan gui --ledger
    --index`, or the edition it found by itself, which changes as the followed edition changes (none: no field).
    """
    entries, problem = load_index(ctx)
    index_path = ctx.export_dir / INDEX
    state = currency.state(ctx) if entries else None
    started = currency.clock()
    items, pending = [], 0
    for entry in entries:
        item = dict(entry)
        path = Path(entry.get('path', '')) if isinstance(entry.get('path', ''), str) else Path('')
        target = path if path.is_absolute() else ctx.app / path
        item['exists'] = target.is_file()
        # The list shows the name inside the export folder; `path` stays as recorded (app-relative or absolute).
        item['name'] = target.relative_to(ctx.export_dir).as_posix() if ctx.export_dir in target.parents else str(path)
        try:
            compute = budget is None or (budget > 0 and currency.clock() - started < budget)
            current, error, fresh = currency.lookup(ctx, entry, state, compute)
        except (StoreBusyError, RecoveryRequiredError):
            raise
        except (ValueError, KeyError, TypeError, OSError) as exc:  # an entry that names nothing computable
            current, error, fresh = None, _message(exc), True
        if error is not None:
            item['current'] = None
            item['error'] = error
        elif current is not None:
            item['currentSourceHash'] = current
            item['current'] = current == entry.get('sourceHash')
        else:
            item['current'] = None
        if not fresh:
            item['pending'] = True
            pending += 1
        items.append(item)
    items.reverse()  # newest first
    index = {'path': str(index_path), 'state': 'unreadable' if problem else 'ok' if os.path.lexists(index_path) else 'missing',
             **({'problem': problem} if problem else {})}
    warnings = ([f'{index_path} cannot be used as the saved-files index: {problem}. Records that cannot be read are not '
                 'listed and a save is not recorded until the file is restored or moved away; the file and the saved '
                 'documents are left as they are.'] if problem else [])
    bulk = getattr(ctx, 'bulk', None)
    return {'result': {'exportDir': str(ctx.export_dir), 'exportDirExists': ctx.export_dir.is_dir(), 'items': items,
                       'pending': pending, 'index': index, 'warnings': warnings},
            'gui': {'note': 'Saved files are never edited; currency compares the saved sourceHash with the current one.',
                    # The Documents tab lists the source-map report and builds its command from these, without /api/bulk.
                    **({'sourceMap': {'ledgerPath': str(Path(bulk[0])), 'indexPath': str(Path(bulk[1]))}} if bulk else {})}}
