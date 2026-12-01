"""Design lag: identifiers a Node states that the code once had and live code no longer has. Read-only.

A (Node, term) pair is lag when all of these hold:

1. the term is in the Node's vocabulary (core/not_in_code.vocabulary: identifier-shaped words of title, summary and
   content; x-* annotations left out, x-codeValues values in);
2. live code does not have it. Live code is the working tree's tracked and untracked-unignored files of the corpus:
   under the top-level folders that hold or held a registered Artifact (a path of the model now or of an Artifact a
   committed ChangeSet created or moved), of scanner role `source` or `config` (or an unrecognised file whose extension
   such an Artifact has), outside hidden, third-party and migration folders (scanner.MIGRATION_FOLDERS), regular files
   of at most MAX_FILE_BYTES, each read whole with its comments stripped (`strip_comments`). Tests, docs, migrations
   and comments keep nothing alive;
3. the same corpus rule found it at an anchor: HEAD, and the last commit before each committed ChangeSet (the code the
   design was written against). Every anchor is read, so lag never ages out. A name the code never had (a design not
   built yet) is not lag;
4. the Node's `content.x-notInCode` has no well-formed entry for it (core/not_in_code.read_acks).

Nothing else clears it: observations, bindings, test runs, impact reviews and Git links are not read, and deleting an
Artifact keeps its folder in the corpus. Revising the Node, the term coming back into live code, or an x-notInCode
entry written by Proposal do.

`git grep -w -F` finds the files that hold a term; only those are read whole and stripped, so the cost follows the
candidate terms, not the corpus size. An anchor after the first greps only the corpus files that changed since the
anchor read before it, and each blob is read once.

`vanished` checks the whole model (or some Nodes); `edit_vanished` checks one edit of one file: the identifiers the
edit removed that the rest of live code no longer has and a Node states. Both return `status` `checked`, `off` (no
signal: no Git worktree, no Git, no registered folder, or a shallow clone that lacks the commit before a ChangeSet)
or `partial` (the time budget ran out: the items found are lag, others may be missing). `budget_ms` bounds every Git
read and file read of the check. Nothing is written and no cache is kept.
"""
import bisect
from datetime import datetime
import os
from pathlib import Path, PurePosixPath
import re
import time

from ..core.model_store import decode_json, safe_path, transaction_index
from ..core.not_in_code import read_renames, CODE_WORD, read_acks, vocabulary
from .drift import app_repository, code_role, registered_suffixes
from .git_read import GitError, git_read
from .scanner import THIRD_PARTY_FOLDERS, in_migration_folder

MAX_FILE_BYTES = 2 * 1024 * 1024  # a larger file is a bundle or data, not code a person keeps names in
TERMS_PER_GREP = 400  # patterns per git grep call
PATHS_PER_GREP = 500  # pathspecs per git grep or ls-tree call; an anchor with more changed files greps every root
GIT_TIMEOUT = 30  # seconds of one Git read without a budget
CORPUS_ROLES = ('source', 'config')
REGULAR_MODES = ('100644', '100755')  # a symlink or submodule entry is not a corpus file

# Comment stripping by file syntax. A string is matched first, so a comment marker inside it is not a comment; an
# unterminated string ends at its line (a triple-quoted string or template literal at the end of the file) and an
# unterminated block comment at the end of the file, so no match rescans the text.
_QUOTED = (r'"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\\?\Z)'
           r"|'(?:\\.|[^'\\\n])*(?:'|(?=\n)|\\?\Z)")
_BLOCK = r'/\*(?:[^*]|\*(?!/))*(?:\*/|\Z)'
_TRIPLE = (r'"""(?:\\.|[^"\\]|"(?!""))*(?:"""|\\?\Z)'
           r"|'''(?:\\.|[^'\\]|'(?!''))*(?:'''|\\?\Z)")
_TOKENS = {
    'c': re.compile(rf'({_QUOTED}|`(?:\\.|[^`\\])*(?:`|\\?\Z))|{_BLOCK}|//[^\n]*', re.S),
    'css': re.compile(rf'({_QUOTED})|{_BLOCK}', re.S),
    'sql': re.compile(rf'({_QUOTED})|{_BLOCK}|--[^\n]*', re.S),
    'hash': re.compile(rf'({_TRIPLE}|{_QUOTED})|#[^\n]*', re.S),
    'shell': re.compile(rf'({_QUOTED})|(?<!\S)#[^\n]*', re.S),  # a # inside a word ($#, a#b) starts no comment
}
_SYNTAX = {
    **dict.fromkeys(('.js', '.mjs', '.cjs', '.jsx', '.ts', '.mts', '.cts', '.tsx', '.java', '.kt', '.kts', '.scala',
                     '.groovy', '.gradle', '.go', '.rs', '.swift', '.dart', '.c', '.h', '.cc', '.cpp', '.hpp', '.cs',
                     '.m', '.php', '.vue', '.svelte', '.scss', '.less', '.json', '.jsonc', '.json5', '.prisma',
                     '.proto'), 'c'),
    '.css': 'css', '.sql': 'sql',
    **dict.fromkeys(('.py', '.pyi', '.rb', '.toml'), 'hash'),
    **dict.fromkeys(('.sh', '.bash', '.zsh', '.yml', '.yaml', '.graphql', '.gql', '.properties', '.cfg', '.ini'),
                    'shell'),
    **dict.fromkeys(('dockerfile', 'makefile', 'gemfile', 'rakefile', 'procfile'), 'shell'),
}


def syntax(path):
    """The comment syntax of `path` (a key of _TOKENS), by extension or file name; None strips nothing."""
    name = PurePosixPath(path).name.casefold()
    return _SYNTAX.get(PurePosixPath(name).suffix) or _SYNTAX.get(name)


def strip_comments(path, text):
    """`text` without its comments, by the file's syntax: // and /* */ (C family, JSON, Prisma), /* */ (CSS), -- and
    /* */ (SQL), # (Python, Ruby, TOML; in shell, YAML and INI-like files only at the start of a word). Strings are
    kept whole. A file of another syntax is read as it is."""
    tokens = _TOKENS.get(syntax(path))
    return text if tokens is None else tokens.sub(r'\1 ', text)


def code_words(path, text):
    return set(CODE_WORD.findall(strip_comments(path, text)))


def artifact_paths(query, history):
    """The paths of the registered Artifacts and of every Artifact a committed ChangeSet of `history` created or moved
    (its record's create data and /path patches): a folder stays in the corpus after its Artifacts are deleted."""
    paths = {a['path'] for a in query.artifacts.values() if isinstance(a.get('path'), str)}
    for change in history.committed_changes():
        for operation in (change.get('record') or {}).get('operations') or ():
            if not isinstance(operation, dict) or operation.get('entity') != 'artifact':
                continue
            data = operation.get('data')
            if isinstance(data, dict) and isinstance(data.get('path'), str):
                paths.add(data['path'])
            for patch in operation.get('patch') or ():
                if isinstance(patch, dict) and patch.get('path') == '/path' and isinstance(patch.get('value'), str):
                    paths.add(patch['value'])
    return sorted(path for path in paths if path)


def corpus_file(path, roots, suffixes):
    """Whether `path` (relative to the project folder) is in the corpus by its path."""
    parts = PurePosixPath(path).parts
    if not parts or parts[0] not in roots or any(part.startswith('.') for part in parts) \
            or any(part.casefold() in THIRD_PARTY_FOLDERS for part in parts[:-1]) or in_migration_folder(path):
        return False
    role, code = code_role(path, suffixes)
    return role in CORPUS_ROLES or (role == 'asset' and code)


class _Late(Exception):
    """The time budget ran out."""


def _timeout(deadline):
    """Seconds a Git read may take: GIT_TIMEOUT, or what is left of the budget (_Late when nothing is)."""
    if deadline is None:
        return GIT_TIMEOUT
    left = deadline - time.monotonic()
    if left <= 0:
        raise _Late
    return min(GIT_TIMEOUT, left)


class _Scope:
    """The repository layout and corpus rule of one check, or why there is none (`off`)."""

    def __init__(self, root):
        self.root = root = Path(root).resolve()
        self.layout, self.prefix = app_repository(root)
        self.off = None if self.layout else self.prefix
        self.roots, self.suffixes, self.specs = [], set(), []

    def corpus(self, query, history):
        paths = artifact_paths(query, history)
        self.roots = sorted({PurePosixPath(path).parts[0] for path in paths})
        self.suffixes = registered_suffixes(paths)
        self.specs = [self.prefix + root for root in self.roots]
        if self.off is None and not self.roots:
            self.off = 'NO_REGISTERED_FOLDERS'

    def contains(self, path):
        return corpus_file(path, self.roots, self.suffixes)

    def git(self, *arguments, deadline, check=True, stdin=None):
        return git_read(self.layout['repo'], *arguments, check=check, timeout=_timeout(deadline), stdin=stdin)

    def relative(self, name):
        """The project-relative path of a repository path Git printed, or None outside the project."""
        path = os.fsdecode(name)
        return path[len(self.prefix):] if path.startswith(self.prefix) else None

    def read(self, path):
        """The working-tree text of `path`, or None when it is not a corpus file now (a symlink, not a file, past
        MAX_FILE_BYTES or unreadable)."""
        full = self.root.parent / path
        try:
            if full.is_symlink() or not full.is_file() or full.stat().st_size > MAX_FILE_BYTES:
                return None
            return full.read_bytes().decode('utf-8', errors='ignore')
        except OSError:
            return None


def _grep(scope, revision, terms, deadline, paths=None):
    """The paths of the files that hold one of `terms` as a word (comments not stripped yet), under the corpus roots
    (or `paths`): at commit `revision`, or in the working tree's tracked and untracked-unignored files when it is
    None. Paths are project-relative; the corpus rule is the caller's."""
    found = set()
    ordered = sorted(terms)
    specs = scope.specs if paths is None else [scope.prefix + path for path in paths]
    where = ['--untracked'] if revision is None else [revision]
    for start in range(0, len(ordered), TERMS_PER_GREP):
        patterns = [arg for term in ordered[start:start + TERMS_PER_GREP] for arg in ('-e', term)]
        for at in range(0, len(specs), PATHS_PER_GREP):
            result = scope.git('grep', '-z', '-l', '--full-name', '-I', '-w', '-F', '--no-color', *patterns, *where,
                               '--', *specs[at:at + PATHS_PER_GREP], deadline=deadline, check=False)
            if result.returncode not in (0, 1):
                raise GitError('GIT_READ_FAILED', 'local Git inspection failed')
            for name in result.stdout.split(b'\0'):
                path = scope.relative(name.partition(b':')[2] if revision is not None else name) if name else None
                if path is not None:
                    found.add(path)
    return found


def _live(scope, terms, deadline, skip=None):
    """The `terms` live code has (the working-tree corpus, `skip` left out). Reads only the files Git finds a term in,
    and stops once every term is found."""
    pending, found = set(terms), set()
    if not pending:
        return found
    for path in sorted(_grep(scope, None, pending, deadline)):
        if not pending:
            break
        if path == skip or not scope.contains(path):
            continue
        _timeout(deadline)
        text = scope.read(path)
        if text is not None:
            have = code_words(path, text) & pending
            found |= have
            pending -= have
    return found


def _blobs(scope, revision, paths, deadline, check=True):
    """{path: blob} of `paths` that are regular files at commit `revision`."""
    found = {}
    for at in range(0, len(paths), PATHS_PER_GREP):
        chunk = [scope.prefix + path for path in paths[at:at + PATHS_PER_GREP]]
        result = scope.git('ls-tree', '-z', '--full-name', revision, '--', *chunk, deadline=deadline, check=check)
        if result.returncode:
            return {}
        for entry in result.stdout.split(b'\0'):
            meta, _, name = entry.partition(b'\t')
            fields = meta.split(b' ')
            path = scope.relative(name) if len(fields) == 3 else None
            if path is not None and fields[0].decode() in REGULAR_MODES:
                found[path] = fields[2].decode()
    return found


def _texts(scope, blobs, deadline):
    """{blob: text} of `blobs` (one cat-file call); a blob past MAX_FILE_BYTES or missing is None."""
    unique = sorted(set(blobs))
    if not unique:
        return {}
    raw = scope.git('cat-file', '--batch', deadline=deadline, stdin=''.join(f'{b}\n' for b in unique).encode()).stdout
    texts, at = {}, 0
    for blob in unique:
        end = raw.index(b'\n', at)
        header = raw[at:end].split(b' ')
        at = end + 1
        if len(header) != 3:  # `<name> missing`
            texts[blob] = None
            continue
        size = int(header[2])
        body, at = raw[at:at + size], at + size + 1
        texts[blob] = None if size > MAX_FILE_BYTES else body.decode('utf-8', errors='ignore')
    return texts


def _changed(scope, newer, anchor, deadline):
    """{path: blob or None} of the corpus files that differ between commits `newer` and `anchor`: the blob `anchor`
    has, None where it has no regular file there."""
    result = scope.git('diff', '--raw', '-z', '--no-renames', '--no-abbrev', '--no-ext-diff', newer, anchor, '--',
                       *scope.specs, deadline=deadline)
    tokens = result.stdout.split(b'\0')
    found = {}
    for meta, name in zip(tokens[0::2], tokens[1::2]):
        fields = meta[1:].split(b' ') if meta.startswith(b':') else []
        path = scope.relative(name) if len(fields) == 5 else None
        if path is not None and scope.contains(path):
            found[path] = fields[3].decode() if fields[1].decode() in REGULAR_MODES else None
    return found


def _seen(scope, commits, terms, deadline, seen):
    """Fills `seen` {term: (anchor, paths)} with the newest anchor of `commits` whose corpus had each of `terms` (whole
    files, comments stripped) and every path that had it there. The first anchor greps every root; a later one only
    the corpus files that changed since the anchor read before it. Each blob is read once."""
    left = set(terms) - set(seen)
    held = {}  # path -> terms of `terms` its file has at the anchor being read (files with none are left out)
    known = {}  # (blob, syntax) -> terms of `terms` the blob has, comments stripped
    newer = None
    for anchor in commits:
        if not left:
            break
        if newer is None:
            blobs = _blobs(scope, anchor, sorted(p for p in _grep(scope, anchor, left, deadline) if scope.contains(p)),
                           deadline)
        else:
            changed = _changed(scope, newer, anchor, deadline)
            for path in changed:
                held.pop(path, None)
            blobs = {path: blob for path, blob in changed.items() if blob is not None}
            todo = sorted(path for path, blob in blobs.items() if (blob, syntax(path)) not in known)
            if todo:
                hit = _grep(scope, anchor, left, deadline, None if len(todo) > 4 * PATHS_PER_GREP else todo)
                for path in todo:
                    if path not in hit:
                        known[(blobs[path], syntax(path))] = frozenset()
        newer = anchor
        unread = {blob for path, blob in blobs.items() if (blob, syntax(path)) not in known}
        texts = _texts(scope, unread, deadline)
        for path, blob in blobs.items():
            key = (blob, syntax(path))
            if key not in known:
                text = texts.get(blob)
                known[key] = frozenset() if text is None else frozenset(code_words(path, text) & left)
            if known[key]:
                held[path] = known[key]
        found = {}
        for path, words in held.items():
            for term in words & left:
                found.setdefault(term, []).append(path)
        for term, paths in found.items():
            seen[term] = (anchor, sorted(paths))
        left -= set(found)


class JournalTimes:
    """The committed ChangeSets of the transaction index read without writing its cache, each with its committedAt and
    record (read from changes/, {} when it cannot be read): the `history` a caller that writes nothing (a host hook)
    gives `vanished` and `edit_vanished`. Read under the gate on `root`."""

    def __init__(self, root):
        self._changes = []
        for entry in transaction_index(root, write=False).values():
            if entry.get('status') == 'committed' and isinstance(entry.get('createdAt'), str):
                self._changes.append({'committedAt': entry['createdAt'],
                                      'record': _change_record(root, entry.get('changeSetId'))})

    def committed_changes(self):
        return list(self._changes)


def _change_record(root, change_id):
    if not isinstance(change_id, str):
        return {}
    try:
        record = decode_json(safe_path(root, f'changes/{change_id}.json').read_bytes())
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


# The relations whose file is the Node's code (not its test code): a byte change there may have moved the design.
CODE_RELATIONS = ('implements', 'consumes', 'follows', 'deviates')


def bound_code_changed(root, query, node_ids):
    """The IDs of `node_ids` with a file bound by CODE_RELATIONS whose bytes changed since its latest observation
    (artifact_observation.observation_status `file_changed`): a signal beside lag, never a gate. Reads the
    observation records and the files, writes nothing. Caller holds the read gate on `root`."""
    from ..core.artifact_observation import ArtifactObservationError, observation_records, observation_status
    wanted, changed, seen = set(node_ids), set(), {}
    for artifact in query.artifacts.values():
        nodes = {b['nodeId'] for b in artifact['bindings'] if b['relation'] in CODE_RELATIONS} & wanted
        if not nodes or nodes <= changed or 'condition' in artifact:
            continue
        if artifact['id'] not in seen:
            try:
                records = observation_records(root, artifact['id'])
                state = observation_status(root, query, artifact['id'], records[-1]) if records else None
            except (ArtifactObservationError, OSError, ValueError):
                state = None
            seen[artifact['id']] = bool(state and 'file_changed' in state['staleReasons'])
        if seen[artifact['id']]:
            changed |= nodes
    return changed


def _epoch(stamp):
    return datetime.fromisoformat(stamp.replace('Z', '+00:00')).timestamp()


def anchors(scope, history, deadline=None):
    """The anchor commits, newest first: HEAD, then the last commit before each committed ChangeSet (`history`: a
    HistoryQuery or anything with committed_changes()). [] when HEAD has no commit. A ChangeSet older than every
    commit has none, unless the clone is shallow: then GIT_SHALLOW (the commit before it is not in the clone)."""
    result = scope.git('rev-list', '--timestamp', 'HEAD', deadline=deadline, check=False)
    if result.returncode:
        return []
    commits = sorted((int(stamp), sha) for stamp, sha in (line.split() for line in result.stdout.decode().split('\n')
                                                          if line.strip()))
    if not commits:
        return []
    times = [stamp for stamp, _ in commits]
    found, older = [], False
    for at in sorted({change['committedAt'] for change in history.committed_changes()}):
        index = bisect.bisect_right(times, _epoch(at)) - 1
        older = older or index < 0
        if index >= 0 and commits[index][1] not in found:
            found.append(commits[index][1])
    if older and scope.git('rev-parse', '--is-shallow-repository', deadline=deadline).stdout.strip() == b'true':
        raise GitError('GIT_SHALLOW', 'the clone is shallow: the commit before a ChangeSet is not in it')
    head = scope.git('rev-parse', '--verify', 'HEAD^{commit}', deadline=deadline).stdout.decode().strip()
    return list(dict.fromkeys([head, *reversed(found)]))


def _vocabularies(query, node_ids):
    """({Node ID: unacknowledged vocabulary}, malformed items) of the live, non-deprecated Nodes of `node_ids`."""
    words, malformed = {}, []
    for node_id in sorted(node_ids):
        node = query.nodes.get(node_id)
        if node is None or node.get('lifecycle') == 'deprecated':
            continue
        acked, broken = read_acks(node)
        malformed += [{'nodeId': node_id, 'key': node.get('key'), 'index': index, 'problem': problem}
                      for index, problem in broken]
        words[node_id] = vocabulary(node) - acked
    return words, malformed


def _deadline(started, budget_ms):
    return None if budget_ms is None else started + budget_ms / 1000


def _history(root, history):
    if history is None:
        from ..core.history import HistoryQuery  # late: only a check without a given history reads it
        history = HistoryQuery(root)
    return history


def _order(query, node_ids):
    return sorted(node_ids, key=lambda n: (query.nodes[n].get('key') or n, n))


def vanished(root, query, *, nodes=None, history=None, budget_ms=None):
    """Design lag of the model, or of the Nodes of `nodes` (IDs): {status, reason?, anchors, items, malformed}.
    `items` is [{nodeId, key, terms: [{term, lastSeenAnchor, lastSeenPaths}]}] by key; `lastSeenAnchor` is the
    newest anchor that had the term and `lastSeenPaths` every corpus file that had it there. `history` defaults to
    HistoryQuery(root); `budget_ms` bounds the Git and file reads (status partial past it). `root` is the .inspan
    folder, `query` a ModelQuery of it. Renames whose replacement is absent have state now_missing;
    migration readers show them only once the Node is migrated."""
    deadline = _deadline(time.monotonic(), budget_ms)
    words, malformed = _vocabularies(query, query.nodes if nodes is None else nodes)
    renames = {key: read_renames(query.nodes[key]) for key in words}
    live = set()
    result = {'status': 'checked', 'anchors': [], 'items': [], 'malformed': malformed}
    candidates, seen = {}, {}
    try:
        scope = _Scope(root)
        if scope.off is None:
            history = _history(root, history)
            scope.corpus(query, history)
        if scope.off:
            return {**result, 'status': 'off', 'reason': scope.off}
        live = _live(scope, (set().union(*words.values()) if words else set()) | {now for values in renames.values() for now in values.values()}, deadline)
        candidates = {node_id: terms - live for node_id, terms in words.items()}
        result['anchors'] = commits = anchors(scope, history, deadline)
        wanted = set().union(*candidates.values()) if candidates else set()
        if wanted:
            _seen(scope, commits, wanted, deadline, seen)
    except _Late:
        result['status'] = 'partial'
    except GitError as error:
        if error.code != 'GIT_TIMEOUT':
            return {**result, 'status': 'off', 'reason': error.code, 'anchors': []}
        result['status'] = 'partial'
    for node_id in _order(query, candidates):
        terms = [{'term': term, 'state': 'vanished', 'lastSeenAnchor': seen[term][0], 'lastSeenPaths': seen[term][1]}
                 for term in sorted(candidates[node_id]) if term in seen]
        if result['status'] == 'checked':
            terms.extend({'term': term, 'now': now, 'state': 'now_missing'} for term, now in sorted(renames.get(node_id, {}).items()) if now not in live)
        if terms:
            result['items'].append({'nodeId': node_id, 'key': query.nodes[node_id].get('key'), 'terms': terms})
    return result


def edit_vanished(root, query, path, new_text=None, *, history=None, budget_ms=None):
    """The identifiers one edit of `path` removed from live code: in the file at HEAD, not in `new_text` (default:
    the file as it is now; '' when it is gone), not in any other live-code file, and stated by a Node that does not
    acknowledge them. {status, reason?, items: [{term, nodes: [{nodeId, key}]}]} by term. A file outside the corpus
    (at HEAD or now), or new since HEAD, has no items. `path` is relative to the project folder (the .inspan folder's
    parent) or absolute. `history` (for the corpus folders) defaults to HistoryQuery(root)."""
    deadline = _deadline(time.monotonic(), budget_ms)
    result = {'status': 'checked', 'items': []}
    try:
        scope = _Scope(root)
        if scope.off is None:
            scope.corpus(query, _history(root, history))
        if scope.off:
            return {**result, 'status': 'off', 'reason': scope.off}
        relative = PurePosixPath(os.path.relpath(os.path.realpath(path), os.path.realpath(scope.root.parent))
                                 if os.path.isabs(path) else path).as_posix()
        if relative.startswith('../') or not scope.contains(relative):
            return result
        blob = _blobs(scope, 'HEAD', [relative], deadline, check=False).get(relative)
        old = None if blob is None else _texts(scope, [blob], deadline)[blob]
        if old is None:  # new since HEAD, or not a corpus file there
            return result
        if new_text is None:
            new_text = scope.read(relative) if os.path.lexists(scope.root.parent / relative) else ''
            if new_text is None:  # not a corpus file now: a symlink, a folder or past MAX_FILE_BYTES
                return result
        removed = code_words(relative, old) - code_words(relative, new_text)
        if not removed:
            return result
        words, _ = _vocabularies(query, query.nodes)
        stated = {}
        for node_id, terms in words.items():
            for term in terms & removed:
                stated.setdefault(term, []).append(node_id)
        live = _live(scope, set(stated), deadline, skip=relative)
    except _Late:
        return {**result, 'status': 'partial'}
    except GitError as error:
        return {**result, 'status': 'partial'} if error.code == 'GIT_TIMEOUT' else \
            {**result, 'status': 'off', 'reason': error.code}
    for term in sorted(set(stated) - live):
        result['items'].append({'term': term, 'nodes': [{'nodeId': n, 'key': query.nodes[n].get('key')}
                                                        for n in _order(query, stated[term])]})
    return result
