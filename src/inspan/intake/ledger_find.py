"""Finding the ledger of a project (`inspan gui` without --ledger, `inspan open-items`): the newest ledger and the
index it was made for, or the pair a command names (`resolve_ledger`), the newest ledgers of a folder a command names
(`ledgers_in`), and the lines that say what was chosen."""
import os
from pathlib import Path
import shlex

from .ledger_core import checked_ledger, store_path
from ..core.bulk_input import BulkInputError, checked_index, index_content_hash
from ..core.model_store import StoreError, decode_json, document_hash


LEDGER_PLACES = ('design', '.')  # under the application folder; the folder the command runs in comes last
FIND_FILES = 200  # candidate JSON files read in one folder; more than this and nothing is chosen
FIND_BYTES = 64 * 1024 * 1024  # a larger JSON file is not read
FIND_DEPTH = 3  # folder levels below <app>/design (and below a folder --ledger names: 1) that are read
FIND_FOLDERS = 32  # folders below <app>/design that are read; more than this and nothing is chosen
# Working files `inspan change`, compile, prepare, approve, apply and review leave in design/ (agents/common.md,
# section 9): never a ledger or an index, so they are skipped by name before anything is counted or read.
WORKING_NAMES = ('proposal', 'plan', 'prepared', 'approval', 'review', 'result')


def absolute(path):
    """`path` made absolute, `~` expanded and `.`/`..` parts folded (as written, not through symbolic links)."""
    return Path(os.path.normpath(Path(path).expanduser().absolute()))


def _working_file(name):
    stem = name.casefold()[:-len('.json')]
    return stem in WORKING_NAMES or any(stem.endswith('.' + kind) for kind in WORKING_NAMES)


def _json_files(folder):
    """The candidate JSON files directly in `folder`, by name (working files skipped). OSError when unlisted."""
    return sorted(path for path in folder.iterdir() if path.suffix.casefold() == '.json' and not _working_file(path.name))


def _subfolders(folder, depth=FIND_DEPTH):
    """The folders below `folder` down to `depth` levels, breadth first and by name (hidden ones and symbolic links
    skipped), or None when there are more than FIND_FOLDERS."""
    found, queue = [], [(folder, 0)]
    while queue:
        current, level = queue.pop(0)
        if level >= depth:
            continue
        try:
            children = sorted(path for path in current.iterdir()
                              if not path.name.startswith('.') and not path.is_symlink() and path.is_dir())
        except OSError:
            continue
        for child in children:
            found.append(child)
            if len(found) > FIND_FOLDERS:
                return None
            queue.append((child, level + 1))
    return found


def ledger_places(project, cwd=None):
    """[(folder, candidate JSON files)] that find_ledger reads, in its order: `<app>/design/` and the folders below it
    (FIND_DEPTH levels, breadth first), `<app>/`, `cwd`. A folder that is not there, cannot be listed or was listed
    already (the same folder reached twice) is left out; working files (WORKING_NAMES) are skipped by name. More than
    FIND_FOLDERS folders below `<app>/design/` is the entry (`<app>/design`, None): nothing there is chosen."""
    store = store_path(project)
    design = store.parent / LEDGER_PLACES[0]
    below = _subfolders(design) if design.is_dir() else []
    places = [design, *(below or []), store.parent / LEDGER_PLACES[1]] + ([Path(cwd)] if cwd is not None else [])
    found, seen = [], set()
    if below is None:
        found.append((design, None))
    for folder in places:
        try:
            real = folder.resolve()
            if real in seen or not folder.is_dir():
                continue
            seen.add(real)
            files = _json_files(folder)
        except OSError:
            continue
        found.append((folder, files))
    return found


def _truncated(folder, files):
    """The `truncated` answer of a place: too many JSON files in it, or (files None) too many folders below it."""
    if files is None:
        return {'status': 'truncated', 'folder': str(folder), 'folders': FIND_FOLDERS + 1}
    return {'status': 'truncated', 'folder': str(folder), 'files': len(files)}


def places_stamp(project, cwd=None):
    """What find_ledger would read, without reading it: the name, mtime and size of each candidate file per folder
    (ledger_places). Two equal stamps give the same find_ledger answer; a new, rewritten or removed ledger or index
    changes it, a working file does not. A folder past FIND_FILES is ('truncated', folder, count)."""
    stamp = []
    for folder, files in ledger_places(project, cwd):
        if files is None:
            return ('truncated', str(folder), 'folders')
        if len(files) > FIND_FILES:
            return ('truncated', str(folder), len(files))
        rows = []
        for path in files:
            try:
                stat = path.stat()
            except OSError:
                continue
            rows.append((path.name, stat.st_mtime_ns, stat.st_size))
        stamp.append((str(folder), tuple(rows)))
    return tuple(stamp)


def find_ledger(project, cwd=None):
    """The newest ledger of `project` and the index it was made for, from the JSON files in `<app>/design/` and the
    folders below it (ledger_places), `<app>/` and `cwd` (no subfolders). Read only, never guesses.

    Working files (NAME.proposal.json, NAME.plan.json, … and proposal.json, plan.json, …: WORKING_NAMES) are
    skipped by name. A folder with more than FIND_FILES other JSON files is not read in part: the answer is
    `truncated`, so an older ledger is never taken for the newest; so is more than FIND_FOLDERS folders below
    `<app>/design/` (`truncated` with `folders`).

    A ledger counts when its `project` is this project's model folder. Ledgers form chains (each names the
    hash of the one it was made from, `previousHash`); the newest is the one no other ledger names. Its index
    is the `section_index` file among those read whose hash is the ledger's `indexHash`, else whose content hash
    (`index_content_hash`) is its `indexContentHash`; no other folder is read, so places_stamp covers the answer.
    A file found twice (a copy) counts once, at its first place.

    {'status': 'found', 'ledger', 'index', 'revision'} | {'status': 'none'} | {'status': 'ambiguous', 'ledgers',
    'missingRevisions'} (two or more newest ledgers: two chains, one chain forked, or a chain whose revisions
    `missingRevisions` are not found) | {'status': 'no_index', 'ledger'} | {'status': 'truncated', 'folder',
    'files'|'folders'} (`files` candidate JSON files in `folder`, or more than FIND_FOLDERS folders below it).
    """
    store = store_path(project)
    ledgers, indexes, contents = {}, {}, {}
    for folder, files in ledger_places(project, cwd):
        if files is None or len(files) > FIND_FILES:
            return _truncated(folder, files)
        for path in files:
            try:
                if not path.is_file() or path.stat().st_size > FIND_BYTES:
                    continue
                value = decode_json(path.read_bytes())
            except (OSError, ValueError, StoreError):
                continue
            if not isinstance(value, dict):
                continue
            if value.get('kind') == 'ledger' and isinstance(value.get('project'), str):
                try:
                    mine = Path(value['project']).expanduser().absolute().resolve() == store
                except (OSError, ValueError):
                    mine = False
                if mine:
                    ledgers.setdefault(document_hash(value), (path, value))
            elif value.get('kind') == 'section_index':
                indexes.setdefault(document_hash(value), path)
                contents.setdefault(index_content_hash(value), path)
    if not ledgers:
        return {'status': 'none'}
    named = {value.get('previousHash') for _, value in ledgers.values()}
    named |= {digest for _, value in ledgers.values() if isinstance(value.get('mergedHashes'), list)
              for digest in value['mergedHashes'] if isinstance(digest, str)}  # heads a bulk merge absorbed
    newest = [ledgers[digest] for digest in sorted(ledgers) if digest not in named]
    if len(newest) != 1:
        # A ledger made from one that is not found: the revision before it is missing (deleted or moved away).
        missing = sorted({value['revision'] - 1 for _, value in ledgers.values()
                          if value.get('previousHash') is not None and value['previousHash'] not in ledgers
                          and isinstance(value.get('revision'), int)})
        return {'status': 'ambiguous', 'ledgers': sorted(str(path) for path, _ in (newest or ledgers.values())),
                'missingRevisions': missing}
    (path, value), = newest
    # Only the files read above, so that equal places_stamp answers stay equal (the GUI's follow check): an index
    # elsewhere (beside the ledger's folder) is find_index's, for a ledger a command names.
    index = indexes.get(value.get('indexHash')) or (contents.get(value['indexContentHash'])
                                                    if value.get('indexContentHash') is not None else None)
    if index is None:
        return {'status': 'no_index', 'ledger': str(path)}
    return {'status': 'found', 'ledger': str(path), 'index': str(index), 'revision': value.get('revision')}


def found_lines(found, give='start with'):
    """The lines that say one find_ledger (or resolve_ledger) answer: the files chosen, or why none is and what to
    pass. `inspan gui` says them on stderr at start and the server again when it follows a newer ledger
    (gui.server.App.follow_ledger), `give` being 'start with'; open-items puts them in its `questions` category, `give`
    being 'pass', and there names every newest ledger as --ledger options (open-items merges their questions)."""
    if found['status'] in ('found', 'given'):
        how = 'auto' if found['status'] == 'found' else 'given'
        revision = f", revision {found['revision']}" if found.get('revision') is not None else ''
        return [f"ledger: {found['ledger']} ({how}{revision})", f"index: {found['index']} ({how})"]
    if found['status'] == 'ambiguous':
        shown = ', '.join(found['ledgers'][:3]) + (', …' if len(found['ledgers']) > 3 else '')
        missing = found.get('missingRevisions') or []
        why = (f"revision {', '.join(map(str, missing))} of the chain is missing" if missing
               else "two chains, or a fork")
        merged = (f"; or every one, their questions merged: "
                  + ' '.join(f'--ledger {shlex.quote(path)}' for path in found['ledgers'])) if give == 'pass' else ''
        return [f"ledger: not chosen: this project has {len(found['ledgers'])} newest ledgers ({why}) "
                f"({shown}); {give} --ledger <ledger> --index <index>{merged}"]
    if found['status'] == 'truncated':
        if 'folders' in found:
            return [f"ledger: not chosen: {found['folder']} has more than {FIND_FOLDERS} folders below it, more than "
                    f"are read to find a ledger; {give} --ledger <ledger> --index <index>"]
        return [f"ledger: not chosen: {found['folder']} has {found['files']} JSON files, more than are read to find "
                f"a ledger; {give} --ledger <ledger> --index <index>"]
    if found['status'] == 'no_index':
        return [f"ledger: not chosen: no section index matches {found['ledger']} (by its indexHash or "
                f"indexContentHash) in the folders read; {give} "
                f"--ledger {shlex.quote(found['ledger'])} --index <index>"]
    return []


# Why resolve_ledger names no readable ledger: the `reason` open-items gives its `questions` category.
NOT_CHOSEN = {'ambiguous': 'LEDGER_AMBIGUOUS', 'truncated': 'LEDGER_TRUNCATED', 'no_index': 'NO_INDEX',
              'unreadable': 'LEDGER_UNREADABLE'}


def _read_json(path):
    path = Path(path)
    if path.stat().st_size > FIND_BYTES:
        raise ValueError(f'larger than {FIND_BYTES} bytes')
    return decode_json(path.read_bytes())


def _unreadable(ledger, index, exc):
    return {'status': 'unreadable', 'reason': NOT_CHOSEN['unreadable'], 'ledger': str(ledger),
            'index': None if index is None else str(index), 'message': f'{ledger}: {exc}'}


def not_chosen(found):
    """A find answer that names no readable pair, with its `reason` and `message` (found_lines, `pass`)."""
    return {**found, 'reason': NOT_CHOSEN[found['status']], 'message': ' '.join(found_lines(found, 'pass'))}


def index_folders(ledger, project, cwd=None):
    """The folders `find_index` reads for a ledger file, in order: the ledger's folder, the folders beside it (the
    other subfolders of its parent, by name, FIND_FOLDERS at most), then the folders find_ledger reads
    (ledger_places: `<app>/design/` and below it, `<app>/`, `cwd`). Each folder once."""
    ledger = Path(ledger)
    parent = ledger.parent
    try:
        beside = sorted(path for path in parent.parent.iterdir()
                        if path.is_dir() and not path.name.startswith('.') and path != parent)[:FIND_FOLDERS]
    except OSError:
        beside = []
    places = [folder for folder, files in ledger_places(project, cwd) if files is not None]
    folders, seen = [], set()
    for folder in [parent, *beside, *places]:
        try:
            real = folder.resolve()
        except OSError:
            continue
        if real not in seen:
            seen.add(real)
            folders.append(folder)
    return folders


def find_index(ledger, value, project, cwd=None, cache=None):
    """The `section_index` file a ledger (`value`, read from the file `ledger`) was made for, or None: among the JSON
    files of `index_folders` (FIND_FILES a folder, by name), the first whose hash is the ledger's `indexHash`, else the
    first whose content hash (`index_content_hash`: the same files and sections read from another folder) is its
    `indexContentHash`. `cache` ({path: (hash, content hash) | None}) is shared by the calls of one command, so a file
    is read once. Read only."""
    cache = {} if cache is None else cache
    content = None
    for folder in index_folders(ledger, project, cwd):
        try:
            files = _json_files(folder)[:FIND_FILES]
        except OSError:
            continue
        for path in files:
            key = str(path.absolute())
            if key not in cache:
                try:
                    candidate = _read_json(path)
                except (OSError, ValueError, StoreError):
                    candidate = None
                cache[key] = ((document_hash(candidate), index_content_hash(candidate))
                              if isinstance(candidate, dict) and candidate.get('kind') == 'section_index' else None)
            hashes = cache[key]
            if hashes is None:
                continue
            if hashes[0] == value.get('indexHash'):
                return Path(key)
            if content is None and value.get('indexContentHash') is not None and hashes[1] == value['indexContentHash']:
                content = Path(key)
    return content


def ledgers_in(folder):
    """The newest ledgers in a folder a command names (`open-items --ledger FOLDER`): the `ledger` files in it and in
    the folders directly below it (by name, FIND_FOLDERS at most, FIND_FILES files each) that no other of them names
    (previousHash, mergedHashes), whatever project they name. A copy counts once. {'status': 'found', 'ledgers':
    [paths, sorted]} | {'status': 'none', 'folder'} | {'status': 'truncated', 'folder', 'files'|'folders'}."""
    folder = absolute(folder)
    below = _subfolders(folder, depth=1)
    if below is None:
        return _truncated(folder, None)
    ledgers = {}
    for place in [folder, *below]:
        try:
            files = _json_files(place)
        except OSError:
            continue
        if len(files) > FIND_FILES:
            return _truncated(place, files)
        for path in files:
            try:
                value = _read_json(path)
            except (OSError, ValueError, StoreError):
                continue
            if isinstance(value, dict) and value.get('kind') == 'ledger':
                ledgers.setdefault(document_hash(value), (path, value))
    named = {value.get('previousHash') for _, value in ledgers.values()}
    named |= {digest for _, value in ledgers.values() if isinstance(value.get('mergedHashes'), list)
              for digest in value['mergedHashes'] if isinstance(digest, str)}
    newest = sorted(str(path) for digest, (path, _) in ledgers.items() if digest not in named)
    return {'status': 'found', 'ledgers': newest} if newest else {'status': 'none', 'folder': str(folder)}


def resolve_ledger(project, ledger=None, index=None, cwd=None, cache=None):
    """The ledger and index of a command (`inspan open-items`): both given are taken as they are (`given`); a ledger
    given alone takes the index `find_index` finds for it (`given`, or `no_index`); nothing given is find_ledger from
    `cwd` (`found`, `none`, or the answers that choose nothing). An answer that chooses nothing also has `reason`
    (NOT_CHOSEN) and `message`. A ledger given alone that cannot be read is `unreadable`. Paths are absolute. `cache`
    is find_index's. Read only."""
    if index is not None and ledger is None:
        raise ValueError('--index needs --ledger')
    if ledger is None:
        found = find_ledger(project, cwd)
        return found if found['status'] in ('found', 'none') else not_chosen(found)
    ledger = absolute(ledger)
    if index is not None:
        return {'status': 'given', 'ledger': str(ledger), 'index': str(absolute(index)),
                'revision': None}
    try:
        value = _read_json(ledger)
        if not isinstance(value, dict) or value.get('kind') != 'ledger':
            raise ValueError('not a ledger')
    except (OSError, ValueError, StoreError) as exc:
        return _unreadable(ledger, None, exc)
    found = find_index(ledger, value, project, cwd, cache)
    if found is None:
        return not_chosen({'status': 'no_index', 'ledger': str(ledger)})
    return {'status': 'given', 'ledger': str(ledger), 'index': str(found), 'revision': value.get('revision')}


def read_resolved(found):
    """The two documents of a `found` or `given` resolve_ledger answer, checked as `inspan bulk` checks them:
    {status: read, ledgerDocument, indexDocument} or {status: unreadable, reason, message, ledger, index}."""
    try:
        ledger, index = _read_json(found['ledger']), _read_json(found['index'])
        if not isinstance(ledger, dict) or not isinstance(index, dict):
            raise ValueError('ledger and index must be JSON objects')
        checked_ledger(ledger)
        checked_index(index)
    except (OSError, ValueError, StoreError, BulkInputError) as exc:
        return _unreadable(found['ledger'], found['index'], exc)
    return {'status': 'read', 'ledgerDocument': ledger, 'indexDocument': index}
