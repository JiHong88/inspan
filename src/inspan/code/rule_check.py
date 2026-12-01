"""Rule checks run over files: the line patterns rule Nodes declare in `content.checks` (core/rule_checks). Read-only.

A hit is a line of a file in a check's scope that matches its `pattern` and not its `unless`: a violation candidate,
never a verdict, and a file without a hit is not compliant. Judgements stay bindings (`follows`/`deviates`) a host AI
or a person writes; nothing here creates or removes one. A project without checks reads exactly as before.

What a check reads: the Nodes with content.checks that are not deprecated (`rule_checks.checks_of`; a check that does
not pass its rules is a `checkIssues` entry and skipped). Files are read with the Core's safe reader
(`file_fingerprint.read_application_file`, at most `source_scan.MAX_SOURCE_BYTES`): a missing, unsafe or larger file,
or one holding a NUL byte (binary), is counted under `skipped`, never matched. Text is UTF-8 (a BOM dropped, bad bytes
replaced). `ignore: ["comments"]` blanks comments first (`source_scan.blank_comments`: JavaScript/TypeScript, Java,
Python, CSS/SCSS/Less, SQL, shell; strings are kept); another language is matched as it is and its result says
`commentsIgnored: false`. A line over MAX_LINE characters is skipped (`skippedLongLines`); a file keeps its first
MAX_HITS hits per check (`moreHits` counts the rest).

Known deviations (`classify`): a confirmed `deviates` binding of the file to the rule makes its hits `known`, for every
check of the rule, or for one check when its nodePath is `/content/checks/<i>` (a unit-scoped binding counts for the
whole file: unit line ranges are not read). Known hits are counted, not listed. A suggested `deviates` keeps the item,
with `deviation: suggested` and severity info. A confirmed `follows` with hits is `contradicts: follows` (a warning). A
confirmed `/content/checks/<i>` deviation whose check now has no hit in the file is `cleared` (info: review the
binding).

Introduced hits (`introduced`): against a base commit each file's base text is read from Git (`ls-tree`, `cat-file`)
and scanned with the same checks; hits are compared as a multiset of (check, normalized line text), so a moved line is
not new. Only the hits beyond the base are `introduced: true`. Without a base commit (an explicit file list, an unborn
HEAD, a project outside Git) `baseline` is `none` and `introduced` is None.

Cache: `.inspan/cache/rule-checks.json` keeps per file its size, mtime and sha256 and per check hash
(`rule_checks.check_hash`) the result, and per base blob ID the same. A file whose stat is unchanged is not read; one
whose bytes are unchanged is not scanned again; changing one check invalidates only its results. It is written like the
transaction index: only when `cache/` exists, never failing the read, under the read gate (which a pending recovery or
erasure refuses); the edit hook only reads it.
"""
from collections import Counter
from ..core.inferred_record import standing

import hashlib
import os
from pathlib import PurePosixPath
import re
import shlex
import stat as stat_module

from ..core.artifact_model import JUDGED
from ..core.file_fingerprint import FingerprintError, read_application_file
from ..core.model_store import StoreError, atomic_write, decode_json, document_hash, encode_json, safe_path
from ..core.rule_checks import ENGINE_FORMAT, FIELD, applies, checks_of
from ..core.rule_scope import judgement, scope_of
from .drift import app_repository, application_files, changed_app_files, path_key, project_option, proposal_draft
from .git_read import GitError, git_read
from .scanner import GENERATED_FOLDERS, THIRD_PARTY_FOLDERS, hidden_path, opened_folders
from .source_scan import MAX_SOURCE_BYTES, blank_comments

CACHE_PATH = 'cache/rule-checks.json'
CACHE_KIND = 'rule_check_cache'
MAX_LINE = 4000
MAX_HITS = 200
MAX_EXCERPT = 160
MAX_FILES = 5000
MAX_BLOBS = 2000
ITEM_HITS = 20  # hits an item lists unless details are asked for
HOOK_LINES = 5  # hits the edit hook names
NOTE = 'A match is a violation candidate, not a verdict; no hit is not compliance.'
MESSAGE = 'Rule check hit: lines match a check of a rule that governs this file (a violation candidate).'
CLEARED = ('A confirmed deviation names this check, and the file has no hit of it now: the violation may be fixed; '
           'review whether the binding still holds.')
_CHECK_PATH = re.compile(r'/content/checks/(\d+)(?:/|$)')
_SPACE = re.compile(r'\s+')


# --- rules and their checks ----------------------------------------------------------------------------------------

def rule_checks(query, node_ids=None):
    """(rules, issues): rules is [(Node, usable checks)] of every Node with content.checks that is not deprecated (only
    `node_ids` when given), by Node ID; issues are the `checkIssues` of every Node with content.checks."""
    rules, issues = [], []
    for node_id, node in sorted(query.nodes.items()):
        content = node.get('content')
        if not isinstance(content, dict) or FIELD not in content:
            continue
        if node_ids is not None and node_id not in node_ids:
            continue
        scope = scope_of(node)
        patterns = scope[0] if scope is not None and scope[0] else None
        checks, problems = checks_of(node, patterns)
        issues += [{'nodeId': node_id, 'key': node.get('key'), **problem} for problem in problems]
        if node.get('lifecycle') != 'deprecated' and checks:
            rules.append((node, checks))
    return rules, issues


def has_checks(query):
    """Whether any Node declares content.checks (a project without them reads as before)."""
    return any(isinstance(n.get('content'), dict) and FIELD in n['content'] for n in query.nodes.values())


# --- scanning --------------------------------------------------------------------------------------------------

def _normal(line):
    return _SPACE.sub(' ', line.strip())


def scan_text(path, text, checks):
    """{check hash: result} of one file's text for each check: {hits, moreHits, skippedLongLines, commentsIgnored}.
    A hit is {line, col, excerpt, text}: `text` is the line's normalized text (whitespace collapsed), which
    `introduced` compares."""
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    lines = text.split('\n')
    blanked = None
    results = {}
    for check in checks:
        source, ignored = lines, None
        if check['ignoreComments']:
            if blanked is None:
                done = blank_comments(path, text)
                blanked = done.split('\n') if done is not None else False
            source, ignored = (blanked, True) if blanked else (lines, False)
        hits, more, long_lines = [], 0, 0
        for number, line in enumerate(source, 1):
            if len(line) > MAX_LINE:
                long_lines += 1
                continue
            match = check['pattern'].search(line)
            if match is None or (check['unless'] is not None and check['unless'].search(line)):
                continue
            if len(hits) >= MAX_HITS:
                more += 1
                continue
            original = lines[number - 1]
            hits.append({'line': number, 'col': match.start() + 1, 'excerpt': original.strip()[:MAX_EXCERPT],
                         'text': _normal(original)})
        results[check['hash']] = {'hits': hits, 'moreHits': more, 'skippedLongLines': long_lines,
                                  'commentsIgnored': ignored}
    return results


def _decode(data):
    if b'\0' in data:
        return None
    return data.decode('utf-8-sig', errors='replace')


class Cache:
    """The derived cache of one store (`CACHE_PATH`), read once; `save` writes it back when it changed."""

    def __init__(self, root, enabled=True, write=True):
        self.root, self.enabled, self.write = root, enabled, write
        self.files, self.blobs, self.changed = {}, {}, False
        self.reused = self.scanned = 0
        if not enabled:
            return
        try:
            doc = decode_json(safe_path(root, CACHE_PATH).read_bytes())
        except (OSError, ValueError, StoreError):
            return
        if isinstance(doc, dict) and doc.get('kind') == CACHE_KIND and doc.get('format') == ENGINE_FORMAT:
            self.files = doc.get('files') if isinstance(doc.get('files'), dict) else {}
            self.blobs = doc.get('blobs') if isinstance(doc.get('blobs'), dict) else {}

    def save(self, hashes):
        """Write the cache when something changed, keeping only results of the checks in `hashes`."""
        if not (self.enabled and self.write and self.changed):
            return
        keep = set(hashes)
        files = {path: {**entry, 'results': {h: r for h, r in entry['results'].items() if h in keep}}
                 for path, entry in self.files.items() if isinstance(entry, dict) and isinstance(entry.get('results'), dict)}
        blobs = {oid: {h: r for h, r in results.items() if h in keep}
                 for oid, results in list(self.blobs.items())[-MAX_BLOBS:] if isinstance(results, dict)}
        try:
            if not safe_path(self.root, 'cache').is_dir():
                return  # only a store with a cache/ area (as init creates) keeps derived files
            atomic_write(safe_path(self.root, CACHE_PATH), encode_json(
                {'kind': CACHE_KIND, 'format': ENGINE_FORMAT, 'files': files, 'blobs': blobs}))
        except (OSError, StoreError):
            pass  # a derived cache never fails the read; the next run scans again


def _stat(app, path):
    try:
        found = os.lstat(os.path.join(app, *PurePosixPath(path).parts))
    except OSError:
        return None
    return found if stat_module.S_ISREG(found.st_mode) else None


def scan_file(app, path, checks, cache):
    """({check hash: result}, skipped reason or None) of one application file, through the cache."""
    if not checks:
        return {}, None
    needed = {check['hash'] for check in checks}
    entry = cache.files.get(path) if cache.enabled else None
    entry = entry if isinstance(entry, dict) and isinstance(entry.get('results'), dict) else None
    found = _stat(app, path)
    if (entry is not None and found is not None and entry.get('size') == found.st_size
            and entry.get('mtime_ns') == found.st_mtime_ns and needed <= set(entry['results'])):
        cache.reused += 1
        return {h: entry['results'][h] for h in needed}, None
    try:
        data = read_application_file(app, path, max_bytes=MAX_SOURCE_BYTES)
    except FingerprintError as exc:
        return {}, exc.code
    text = _decode(data)
    if text is None:
        return {}, 'BINARY_FILE'
    sha = hashlib.sha256(data).hexdigest()
    results = dict(entry['results']) if entry is not None and entry.get('sha256') == sha else {}
    missing = [check for check in checks if check['hash'] not in results]
    if missing:
        results.update(scan_text(path, text, missing))
        cache.scanned += 1
    else:
        cache.reused += 1
    if cache.enabled and found is not None:
        cache.files[path] = {'size': found.st_size, 'mtime_ns': found.st_mtime_ns, 'sha256': sha, 'results': results}
        cache.changed = True
    return {h: results[h] for h in needed}, None


# --- base texts and introduced hits --------------------------------------------------------------------------------

def base_blobs(root, base, paths):
    """{path: blob ID or None} of application files at commit `base` (None: not in that commit)."""
    layout, prefix = app_repository(root)
    if layout is None or not paths:
        return {}
    found = dict.fromkeys(paths)
    names = {prefix + path: path for path in paths}
    listed = list(names)
    for start in range(0, len(listed), 200):
        raw = git_read(layout['repo'], 'ls-tree', '-z', base, '--', *listed[start:start + 200]).stdout
        for entry in raw.split(b'\0'):
            if not entry or b'\t' not in entry:
                continue
            head, name = entry.split(b'\t', 1)
            parts = head.split()
            name = os.fsdecode(name)
            if len(parts) == 3 and parts[1] == b'blob' and name in names:
                found[names[name]] = parts[2].decode('ascii')
    return found


def scan_blob(root, oid, path, checks, cache):
    """{check hash: result} of one base blob, through the cache (keyed by blob ID: the content's own hash)."""
    needed = {check['hash'] for check in checks}
    results = cache.blobs.get(oid) if cache.enabled else None
    results = dict(results) if isinstance(results, dict) else {}
    missing = [check for check in checks if check['hash'] not in results]
    if missing:
        layout, _ = app_repository(root)
        data = git_read(layout['repo'], 'cat-file', 'blob', oid).stdout
        text = _decode(data) if len(data) <= MAX_SOURCE_BYTES else None
        if text is None:
            return None
        results.update(scan_text(path, text, missing))
        if cache.enabled:
            cache.blobs.pop(oid, None)
            cache.blobs[oid] = results
            cache.changed = True
    return {h: results[h] for h in needed}


def mark_introduced(current, base):
    """Set `introduced` on each hit of `current` ({hash: result}) against `base` ({hash: result}, or {} for a file the
    base commit lacks): a hit whose (check, line text) the base holds fewer times is introduced."""
    for digest, result in current.items():
        seen = Counter(hit['text'] for hit in (base.get(digest) or {}).get('hits', []))
        for hit in result['hits']:
            if seen[hit['text']] > 0:
                seen[hit['text']] -= 1
                hit['introduced'] = False
            else:
                hit['introduced'] = True


# --- classification --------------------------------------------------------------------------------------------

def _deviations(artifact, node_id):
    """(all checks known, {check index: status}, suggested for all, follows confirmed) of one file's bindings to a rule."""
    known_all, by_check, suggested_all, follows = False, {}, False, False
    for binding in (artifact or {}).get('bindings', ()):
        if binding['nodeId'] != node_id:
            continue
        status = binding.get('status')
        if binding['relation'] == 'follows' and status == 'confirmed':
            follows = True
        if binding['relation'] != 'deviates':
            continue
        match = _CHECK_PATH.match(binding.get('nodePath') or '')
        if match:
            index = int(match.group(1))
            if status == 'confirmed' or by_check.get(index) != 'confirmed':
                by_check[index] = status
        elif status == 'confirmed':
            known_all = True
        else:
            suggested_all = True
    return known_all, by_check, suggested_all, follows


def _hit_rows(result, details):
    hits = [{key: hit[key] for key in ('line', 'col', 'excerpt', 'introduced') if key in hit} for hit in result['hits']]
    shown = hits if details else hits[:ITEM_HITS]
    return shown, result['moreHits'] + len(hits) - len(shown)


# --- the run ---------------------------------------------------------------------------------------------------

def _skippable(path, opened):
    parts = PurePosixPath(path).parts
    return (hidden_path(path, opened) or any(part in THIRD_PARTY_FOLDERS or part in GENERATED_FOLDERS for part in parts[:-1])
            or parts[0] in ('.inspan', '.git'))


def _all_files(root, query):
    """{path: tracked} of every application file a full sweep reads: Git's list (tracked and untracked-unignored), or
    outside Git the folders themselves; hidden, third-party and generated folders left out."""
    opened = opened_folders(a['path'] for a in query.artifacts.values())
    layout, prefix = app_repository(root)
    if layout is not None:
        listed = application_files(layout, prefix, ['.'], True)
    else:
        listed, app = {}, root.parent
        for folder, dirs, files in os.walk(app):
            relative = PurePosixPath(os.path.relpath(folder, app)).as_posix()
            relative = '' if relative == '.' else relative + '/'
            dirs[:] = sorted(d for d in dirs if not _skippable(relative + d + '/x', opened))
            for name in sorted(files):
                listed[relative + name] = False
    return {path: tracked for path, tracked in listed.items() if not _skippable(path, opened)}


def run_checks(root, query, *, node_ids=None, paths=None, include_unregistered=False, base=None, changed=False,
               details=False, use_cache=True, write_cache=True):
    """The `rule_check` report. The caller holds the read gate on `root`; `query` is check_documents' result.

    Files: the registered files in each check's scope, plus with `include_unregistered` every application file
    (`_all_files`, at most MAX_FILES: `truncated`). `paths` keeps the run to those application-relative files,
    registered or not; `changed` takes the files changed since `base` (None: HEAD) and the working tree
    (`drift.changed_app_files`) and marks which hits each introduced. `node_ids` keeps it to those rules."""
    rules, issues = rule_checks(query, None if node_ids is None else set(node_ids))
    by_path = {path_key(a['path']): a for a in query.artifacts.values()}
    origin = None
    if changed:
        layout, prefix = app_repository(root)
        if layout is None:
            if base is not None:
                raise GitError('NOT_GIT_WORKTREE', '--base needs the project to be in a Git worktree')
            raise GitError('NOT_GIT_WORKTREE', '--changed needs the project to be in a Git worktree')
        oid, found = changed_app_files(layout, prefix, base)
        opened = opened_folders(a['path'] for a in query.artifacts.values())
        paths = sorted(p for p in found if not _skippable(p, opened) and (root.parent / p).is_file())
        origin = {'source': 'git' if oid else 'unborn', 'base': oid}
    truncated = False
    if paths is not None:
        candidates = {p: path_key(p) in by_path for p in dict.fromkeys(paths)}
    else:
        candidates = {a['path']: True for a in query.artifacts.values()}
        if include_unregistered:
            for path in _all_files(root, query):
                candidates.setdefault(path, path_key(path) in by_path)
        if len(candidates) > MAX_FILES:
            truncated = True
            candidates = dict(sorted(candidates.items())[:MAX_FILES])
    cache = Cache(root, enabled=use_cache, write=write_cache)
    plan = {}
    for path in sorted(candidates):
        wanted = [(node, check) for node, checks in rules for check in checks if applies(check, path)]
        if wanted:
            plan[path] = wanted
    report = report_from(root, query, rules, issues, plan, by_path, cache, origin=origin, details=details)
    report['scope'].update(registeredOnly=paths is None and not include_unregistered, truncated=truncated)
    cache.save({check['hash'] for _, checks in rules for check in checks})
    return report


def report_from(root, query, rules, issues, plan, by_path, cache, *, origin=None, details=False):
    """The report of a `plan` ({path: [(rule Node, check)]}) read through `cache`; with `origin` ({source, base}) each
    hit says whether it was introduced since `origin['base']`."""
    app = root.parent
    results, skipped = {}, {}
    for path, wanted in plan.items():
        found, reason = scan_file(app, path, [check for _, check in wanted], cache)
        if reason is not None:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        results[path] = found
    baseline = None
    if origin is not None:
        baseline = 'commit' if origin.get('source') == 'git' and origin.get('base') else 'none'
        if baseline == 'commit':
            hitting = [p for p, found in results.items() if any(r['hits'] for r in found.values())]
            try:
                blobs = base_blobs(root, origin['base'], hitting)
                for path in hitting:
                    checks = [check for _, check in plan[path]]
                    base = scan_blob(root, blobs[path], path, checks, cache) if blobs.get(path) else {}
                    mark_introduced(results[path], base or {})
            except GitError:
                baseline = 'unavailable'
    rows = {node['id']: {'nodeId': node['id'], 'key': node.get('key'), 'title': node.get('title'),
                         'checks': [{'id': c['id'], 'message': c['message'], 'severity': c['severity'], 'files': 0,
                                     'hits': 0, 'known': 0} for c in checks]} for node, checks in rules}
    position = {(node['id'], c['hash']): i for node, checks in rules for i, c in enumerate(checks)}
    items, cleared, known_items = [], [], []
    summary = {'files': len(results), 'filesWithHits': 0, 'hits': 0, 'unknown': 0, 'known': 0, 'contradicts': 0,
               'introduced': 0 if baseline == 'commit' else None, 'advisory': 0}
    for path, found in results.items():
        artifact = by_path.get(path_key(path))
        any_hit = False
        for node, check in plan[path]:
            result = found[check['hash']]
            count = len(result['hits']) + result['moreHits']
            row = rows[node['id']]['checks'][position[(node['id'], check['hash'])]]
            known_all, by_check, suggested_all, follows = _deviations(artifact, node['id'])
            status = by_check.get(check['index'])
            if not count:
                if status == 'confirmed':
                    cleared.append({'kind': 'rule_cleared', 'severity': 'info', 'nodeId': node['id'],
                                    'key': node.get('key'), 'checkId': check['id'], 'path': path,
                                    'artifactId': artifact['id'] if artifact else None,
                                    'nodePath': f"/content/{FIELD}/{check['index']}", 'message': CLEARED})
                continue
            any_hit = True
            row['files'] += 1
            row['hits'] += count
            summary['hits'] += count
            introduced = sum(bool(hit.get('introduced')) for hit in result['hits'])
            if summary['introduced'] is not None:
                summary['introduced'] += introduced
            shown, more = _hit_rows(result, details)
            bound = [b for b in (artifact or {}).get('bindings', ()) if b['nodeId'] == node['id']]
            item = {'kind': 'rule_hit', 'severity': 'warning', 'message': MESSAGE, 'nodeId': node['id'],
                    'key': node.get('key'), 'checkId': check['id'], 'checkMessage': check['message'],
                    'checkSeverity': check['severity'], 'path': path,
                    'artifactId': artifact['id'] if artifact else None, 'registered': artifact is not None,
                    'hitCount': count, 'hits': shown, 'moreHits': more,
                    'judgement': judgement([b for b in bound if b['relation'] in JUDGED]) if bound else 'unjudged'}
            if standing(node) == 'estimate':
                item.update(standing='estimate', advisory=True, severity='info')
                summary['advisory'] += 1
            if result.get('commentsIgnored') is False:
                item['commentsIgnored'] = False
            if baseline is not None:
                item['introduced'] = introduced if baseline == 'commit' else None
            if known_all or status == 'confirmed':
                row['known'] += count
                summary['known'] += count
                item['known'] = True
                if details:
                    known_items.append(item)
                continue
            item['known'] = False
            if status == 'suggested' or suggested_all:
                item.update(deviation='suggested', severity='info')
            elif follows:
                item['contradicts'] = 'follows'
                summary['contradicts'] += 1
            summary['unknown'] += 1
            items.append(item)
        summary['filesWithHits'] += any_hit
    report = {'kind': 'rule_check',
              'scope': {'rules': len(rules), 'checks': sum(len(checks) for _, checks in rules), 'files': len(plan),
                        'base': origin.get('base') if origin else None, 'baseline': baseline,
                        'cache': {'reused': cache.reused, 'scanned': cache.scanned},
                        **({'source': origin['source']} if origin else {}),
                        **({'skipped': dict(sorted(skipped.items()))} if skipped else {})},
              'rules': list(rows.values()), 'items': items, 'cleared': cleared, 'checkIssues': issues,
              'summary': summary, 'authority': 'pointer_only', 'note': NOTE}
    if details:
        report['known'] = known_items
    return report


# --- surfaces ----------------------------------------------------------------------------------------------------

def suggestion(query, report):
    """A draft Proposal that records each listed hit of a registered file as a suggested `deviates` binding to the rule
    with nodePath `/content/checks/<i>` (one update_artifact per file), or None. Items already carrying a suggested
    deviation are left out. Only a draft: a person or the host AI confirms or drops each binding."""
    indexes = {}
    for node_id, node in query.nodes.items():
        content = node.get('content')
        if isinstance(content, dict) and isinstance(content.get(FIELD), list):
            for i, check in enumerate(content[FIELD]):
                if isinstance(check, dict) and isinstance(check.get('id'), str):
                    indexes.setdefault((node_id, check['id']), i)
    by_file = {}
    for item in report['items']:
        if not item['registered'] or item.get('deviation') == 'suggested':
            continue
        by_file.setdefault(item['artifactId'], []).append(item)
    operations = []
    for artifact_id in sorted(by_file):
        artifact = query.artifacts[artifact_id]
        changes = []
        for item in by_file[artifact_id]:
            lines = ', '.join(str(hit['line']) for hit in item['hits'][:10])
            more = ' …' if item['hitCount'] > min(len(item['hits']), 10) else ''
            changes.append({'op': 'add', 'path': '/bindings/-', 'value': {
                'nodeId': item['nodeId'], 'relation': 'deviates', 'status': 'suggested',
                'nodePath': f"/content/{FIELD}/{indexes[(item['nodeId'], item['checkId'])]}",
                'reason': f"rule check {item['checkId']}: {item['hitCount']} hit(s) (lines {lines}{more})"}})
        operations.append({'opId': f'op_rule_check_{len(operations) + 1:03d}', 'action': 'update_artifact',
                           'basis': 'inferred', 'reason': f"rule check: {len(changes)} check(s) with hits in "
                                                          f"{artifact['path']}",
                           'artifactId': artifact_id, 'expectedRevision': artifact['revision'], 'changes': changes})
    if not operations:
        return None
    summary = ('Record rule check hits as suggested deviations. A hit is a violation candidate: fix the code instead '
               'where it is a real violation, drop the binding where the check is wrong (and fix the check), and keep '
               'and confirm it only where the file deviates on purpose.')
    return proposal_draft(f'prop_rule_check_{document_hash(operations)[:12]}', summary, operations)


def drift_section(root, query, details=False):
    """(section, items) of drift: the registered files only, through the cache. Unknown hits are `rule_hit` items
    (warning; a suggested deviation info), cleared deviations info items; known hits are counted."""
    report = run_checks(root, query, details=details)
    section = {'status': 'checked', 'rules': report['scope']['rules'], 'checks': report['scope']['checks'],
               'files': report['scope']['files'], 'cache': report['scope']['cache'], 'summary': report['summary'],
               'checkIssues': report['checkIssues'], 'cleared': len(report['cleared'])}
    if 'skipped' in report['scope']:
        section['skipped'] = report['scope']['skipped']
    return section, report['items'] + report['cleared']


def changed_violations(root, query, artifacts, origin):
    """implementation-check's `rule_violation` items: the registered changed `artifacts`, each hit introduced since
    `origin['base']` (all hits when there is no base commit). A known deviation does not hide an introduced hit; the
    item then says `knownDeviation`. Severity is the check's own."""
    if not has_checks(query) or not artifacts:
        return []
    rules, _ = rule_checks(query)
    plan = {}
    for artifact in artifacts:
        wanted = [(node, check) for node, checks in rules for check in checks if applies(check, artifact['path'])]
        if wanted:
            plan[artifact['path']] = wanted
    if not plan:
        return []
    cache = Cache(root)
    report = report_from(root, query, rules, [], plan, {path_key(a['path']): a for a in artifacts}, cache,
                         origin=origin, details=True)
    cache.save({check['hash'] for _, checks in rules for check in checks})
    items = []
    for item in report['items'] + report.get('known', []):
        hits = item['hits'] if report['scope']['baseline'] != 'commit' else [h for h in item['hits'] if h.get('introduced')]
        if not hits:
            continue
        items.append({'kind': 'rule_violation', 'severity': item['checkSeverity'], 'path': item['path'],
                      'artifactId': item['artifactId'], 'nodeId': item['nodeId'], 'key': item['key'],
                      'checkId': item['checkId'], 'checkMessage': item['checkMessage'],
                      'baseline': report['scope']['baseline'], 'hits': hits[:ITEM_HITS],
                      'introduced': len(hits) if report['scope']['baseline'] == 'commit' else None,
                      **({'knownDeviation': True} if item['known'] else {}),
                      **({'standing': 'estimate', 'advisory': True, 'severity': 'info'} if item.get('advisory') else {})})
    return sorted(items, key=lambda i: (i['path'], i['key'] or '', i['checkId']))


def edit_hits(root, query, rel):
    """(rules and checks that govern one file, {hash: result}) for the edit hook: registered or not, no cache write."""
    rules, _ = rule_checks(query)
    wanted = [(node, check) for node, checks in rules for check in checks if applies(check, rel)]
    if not wanted:
        return [], {}
    found, reason = scan_file(root.parent, rel, [check for _, check in wanted], Cache(root, write=False))
    return (wanted, found) if reason is None else ([], {})


def edit_lines(root, rel, wanted, found):
    """The edit hook's lines for one file: the hits introduced since HEAD (all hits for a file HEAD lacks or outside
    Git), at most HOOK_LINES, or []. Runs Git; called after the read gate is released."""
    if not any(r['hits'] for r in found.values()):
        return []
    base = None
    layout, _ = app_repository(root)
    if layout is not None:
        try:
            blob = base_blobs(root, 'HEAD', [rel]).get(rel)
            base = scan_blob(root, blob, rel, [check for _, check in wanted], Cache(root, write=False)) if blob else {}
        except GitError:
            base = None
    if base is not None:
        mark_introduced(found, base)
    rows = []
    for node, check in wanted:
        for hit in found[check['hash']]['hits']:
            if base is None or hit.get('introduced'):
                rows.append((node, check, hit))
    if not rows:
        return []
    lines = [f"- {node.get('key') or node['id']} {check['id']} L{hit['line']}: {hit['excerpt'][:80]} ({check['message']})"
             for node, check, hit in rows[:HOOK_LINES]]
    if len(rows) > HOOK_LINES:
        lines.append(f'- and {len(rows) - HOOK_LINES} more')
    head = ('Rule check hits this edit introduced (violation candidates)' if base is not None else
            'Rule check hits in this file (violation candidates; no Git base to compare with)')
    return [f'- {head}: fix the line, or, if the deviation is intended, propose a deviates binding '
            f'(nodePath /content/checks/<i>). `inspan rules --check --changed` lists them all.', *lines]


def next_command(item, project_arg=None):
    """The command an open item names: the rule's check of that one file."""
    return shlex.join(['inspan', 'rules', '--check', item['key'] or item['nodeId'], '--path', item['path']]) + \
        project_option(project_arg)


def check_rules(project, *, node_id=None, path=None, changed=False, base=None, all_files=False, details=False,
                suggest=False):
    """`inspan rules --check`: run the checks of every rule (or of `node_id`) over the registered files in scope, one
    file (`path`, registered or not), the changed files (`changed`, since `base`: introduced hits) or every
    application file (`all_files`). `suggest` adds `suggestedProposal` (`suggestion`). Read-only but for the cache."""
    from ..core.apply_engine import check_documents  # late: the Core read path
    from ..core.model_store import project_access, read_snapshot
    from ..core.query import artifact_path
    if path is not None and (changed or all_files):
        raise ValueError('--path names one file; it does not go with --changed or --all-files')
    if base is not None and not changed:
        raise ValueError('--base goes with --changed')
    if changed and all_files:
        raise ValueError('--changed and --all-files choose different files; give one')
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        paths = None
        if path is not None:
            relative = artifact_path(root.parent, path)  # FingerprintError INVALID_FILE_PATH
            if not relative:
                raise FingerprintError('INVALID_FILE_PATH', 'rules --path names one file, not the application root')
            paths = [relative]
        report = run_checks(root, query, node_ids=None if node_id is None else [node_id], paths=paths,
                            include_unregistered=all_files, base=base, changed=changed, details=details)
        if suggest:
            report['suggestedProposal'] = suggestion(query, report)
    return report
