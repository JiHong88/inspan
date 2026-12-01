"""Rule scope: which rule Nodes govern a file, and which registered files a rule governs. Read-only.

A rule Node (an L5 coding rule, an L3 design principle, any Node a project treats as a rule)
declares the files it governs in `content.appliesTo`: a list of relative POSIX path globs such as
`frontend/src/**/{api,hooks}/**`. That scope is *derived*: it says the rule applies, not that the
file complies. A file's judgement is a binding: `follows` (complies) or `deviates` (knowingly
breaks it, the reason says how). Answers keep the two apart, so a rule a file breaks still shows
up as governing it even when nobody bound the file.

Glob syntax: `*` and `?` stay inside one path segment, `**` crosses segments (as for `bulk` rules
and `--path`), and `{a,b}` lists alternatives. No leading `/`, no `.`/`..` segments, no whitespace.
`[` `]` `(` `)` are literal path characters (Next.js `app/[id]/**`, `app/(auth)/**`). Syntax from
other glob or regex dialects that would silently match nothing is refused: a character class
(`[a-z]`, `[!x]`, `[^x]`), a leading `!`, extglob `@(..)`/`+(..)`/`!(..)`, `|`, and the regex
optional `.tsx?` (write `.{ts,tsx}`). Inspan checks `appliesTo` when a Proposal writes it;
values already stored (such as prose) are read as `scopeIssues`, never as errors.
A deprecated rule governs nothing by scope in every mode; its bindings still show.
A rule may also declare `content.checks`, line patterns `inspan rules --check` runs over its files (rule_checks,
code/rule_check): a rule row of such a Node carries `checks` (how many are usable) and `checkIssues`; a row of a Node
without them is unchanged.

`rules_for_path`, `files_for_rule` and `list_rules` each read the model from disk and check it. Their
answers are made by `rules_for_path_query` and `files_for_rule_query`, which work on a model that was
read already, with a `scope_index` of it: the compiled globs of every rule and, for the registered
files, which rules govern which path. A caller that holds a read model (the GUI) builds the index once
and asks as often as it likes; nothing is compiled or matched twice.
"""
import re

from .apply_engine import check_documents
from .artifact_model import JUDGED
from .bulk_input import BulkInputError, glob_regex
from .conflict_record import conflict_index, open_count
from .query import artifact_path
from .rule_checks import check_summary
from .file_fingerprint import FingerprintError
from .model_store import project_access, read_snapshot

FIELD = 'appliesTo'
MAX_PATTERNS = 100
MAX_EXPANSION = 64
NOTE = ('Scope is derived from each rule\'s content.appliesTo globs: it says the rule applies, not that the file '
        'complies. Judgements are follows/deviates bindings; `linked` means only implements/verifies/consumes '
        'bindings. A file in scope with no judgement is unjudged, not compliant. A pointer for review, never proof.')
_BRACES = re.compile(r'\{([^{}]*)\}')
# Other dialects' operators that glob_regex would read as literals, so the pattern would match nothing.
_FOREIGN = (
    (re.compile(r'^!'), 'a leading ! (negation) is not supported; list only the paths the rule covers'),
    (re.compile(r'[@+!?*]\('), 'extglob such as @(a|b) is not supported; write {a,b}'),
    (re.compile(r'\|'), '| is not supported; write alternatives as {a,b}'),
    (re.compile(r'\[[!^]|\[[^\]/]*[A-Za-z0-9]-[A-Za-z0-9][^\]/]*\]'),
     'a character class such as [a-z] is not supported; [ ] are literal path characters'),
    (re.compile(r'\.[A-Za-z0-9]+\?(?=$|[/},])'), 'x? is a regex optional, not a glob; write *.{ts,tsx}'),
)


def expand_braces(pattern):
    """`a/{b,c}/**` → [`a/b/**`, `a/c/**`]; nested braces expand innermost first. Raises ValueError."""
    found, pending = [], [pattern]
    while pending:
        item = pending.pop(0)
        match = _BRACES.search(item)
        if not match:
            if '{' in item or '}' in item:
                raise ValueError('unbalanced { }')
            found.append(item)
        else:
            pending += [item[:match.start()] + choice + item[match.end():] for choice in match.group(1).split(',')]
        if len(found) + len(pending) > MAX_EXPANSION:
            raise ValueError(f'more than {MAX_EXPANSION} alternatives')
    return list(dict.fromkeys(found))


def compile_pattern(pattern):
    """One appliesTo glob as a list of regexes, or ValueError naming what is wrong."""
    if not isinstance(pattern, str) or not pattern.strip():
        raise ValueError('a pattern is a non-blank string')
    if re.search(r'\s', pattern):
        raise ValueError('a pattern contains whitespace, so it is prose, not a glob (put prose in another content field)')
    for regex, problem in _FOREIGN:
        if regex.search(pattern):
            raise ValueError(problem)
    try:
        return [glob_regex(item) for item in expand_braces(pattern)]
    except BulkInputError:
        raise ValueError('a pattern is a relative POSIX glob such as src/**/*.ts '
                         '(no leading /, no . or .. segments, no backslash)') from None


def applies_to_errors(value, glob_only=False):
    """(pointer, message) for each problem of an appliesTo value a Proposal writes: a list of 1..100 distinct valid
    globs. `pointer` is under /content/appliesTo: '' for the list, '/<i>' for one pattern.

    With `glob_only` the list's shape (a list of 1..100 distinct strings without whitespace) is left to a content
    schema that defines appliesTo, and only the glob syntax of each such string is checked.
    """
    if not isinstance(value, list) or not value:
        return [] if glob_only else [('', 'must be a non-empty list of path globs such as ["src/**/*.ts"]')]
    if len(value) > MAX_PATTERNS:
        return [] if glob_only else [('', f'must hold at most {MAX_PATTERNS} patterns')]
    errors, first = [], {}
    for i, pattern in enumerate(value):
        text = isinstance(pattern, str)
        if text and pattern in first:
            if not glob_only:
                errors.append((f'/{i}', f'{pattern!r} repeats /content/{FIELD}/{first[pattern]}'))
            continue
        if text:
            first[pattern] = i
        if glob_only and not (text and re.fullmatch(r'\S+', pattern)):
            continue  # the schema's item type and no-whitespace pattern report it
        try:
            compile_pattern(pattern)
        except ValueError as exc:
            errors.append((f'/{i}', f'{pattern!r}: {exc}'))
    return errors


def scope_of(node):
    """(patterns, issues) for one Node's stored appliesTo; None when the Node declares no scope.

    `patterns` is a list of (text, regexes). A single string is read as one pattern. Unusable
    entries become issues and are skipped, so prose never matches by accident.
    """
    content = node.get('content')
    if not isinstance(content, dict) or FIELD not in content:
        return None
    value = content[FIELD]
    items = [value] if isinstance(value, str) else value if isinstance(value, list) else None
    if items is None:
        return [], [{'pattern': None, 'problem': f'{FIELD} is not a list of path globs'}]
    patterns, issues = [], []
    for item in items:
        try:
            patterns.append((item, compile_pattern(item)))
        except ValueError as exc:
            issues.append({'pattern': item if isinstance(item, str) else None, 'problem': str(exc)})
    return patterns, issues


def matched(patterns, path):
    return [text for text, regexes in patterns if any(r.match(path) for r in regexes)]


def judgement(bindings):
    relations = {b['relation'] for b in bindings}
    if {'follows', 'deviates'} <= relations:
        return 'mixed'
    if relations & set(JUDGED):
        return next(r for r in JUDGED if r in relations)
    return 'linked' if relations else 'unjudged'


def _binding(binding):
    return {key: binding[key] for key in ('relation', 'status', 'reason', 'unitId', 'nodePath') if key in binding}


def _node(node, index=None):
    """A Node's identity in an answer, with `openConflicts` (open conflict records that name it) when above 0."""
    disputed = index.open_conflicts(node['id']) if index is not None else 0
    return {'nodeId': node['id'], **{key: node.get(key) for key in ('key', 'title', 'layer', 'type', 'lifecycle')},
            **({'openConflicts': disputed} if disputed else {})}


def _rules(query):
    """Every Node that declares appliesTo: {id: (node, patterns, issues)}."""
    found = {}
    for node_id, node in sorted(query.nodes.items()):
        scope = scope_of(node)
        if scope is not None:
            found[node_id] = (node, *scope)
    return found


def _issues(node, issues):
    return [{'nodeId': node['id'], 'key': node.get('key'), **issue} for issue in issues]


class ScopeIndex:
    """What `scope_index` keeps of one read model.

    `rules` is {Node ID: (Node, patterns, issues)} for every Node that declares appliesTo, each glob
    compiled once. `files` are the registered files by path and `by_path` finds one. Which rule governs
    which file is matched on the first question that needs it (`inside`, `governing`) and kept: a
    deprecated rule governs nothing. `bound` gives the files that carry a binding to a Node.
    """

    def __init__(self, query):
        self.rules = _rules(query)
        self.files = sorted(query.artifacts.values(), key=lambda a: a['path'])
        self.by_path = {}
        for artifact in query.artifacts.values():
            self.by_path.setdefault(artifact['path'], artifact)
        self._nodes = query.nodes
        self._inside = self._governing = self._bound = self._conflicts = None

    def open_conflicts(self, node_id):
        """How many open conflict records name one Node (conflict_record.conflict_index, built on first use)."""
        if self._conflicts is None:
            self._conflicts = conflict_index(self._nodes)
        return open_count(self._conflicts, node_id)

    def _match(self):
        live = [(node_id, patterns) for node_id, (node, patterns, _) in self.rules.items()
                if patterns and node.get('lifecycle') != 'deprecated']
        self._inside, self._governing = {}, {}
        for artifact in self.files:
            for node_id, patterns in live:
                hits = matched(patterns, artifact['path'])
                if hits:
                    self._inside.setdefault(node_id, []).append((artifact, hits))
                    self._governing.setdefault(artifact['id'], {})[node_id] = hits

    def inside(self, node_id):
        """[(file, the globs that matched)] of the registered files in one rule's scope, by path."""
        if self._inside is None:
            self._match()
        return self._inside.get(node_id, [])

    def governing(self, artifact):
        """{rule Node ID: the globs that matched} for one registered file."""
        if self._governing is None:
            self._match()
        return self._governing.get(artifact['id'], {})

    def bound(self, node_id):
        """The registered files that carry a binding to one Node, by path."""
        if self._bound is None:
            self._bound = {}
            for artifact in self.files:
                for bound_id in dict.fromkeys(b['nodeId'] for b in artifact['bindings']):
                    self._bound.setdefault(bound_id, []).append(artifact)
        return self._bound.get(node_id, [])


def scope_index(query):
    """The rules of a read model and which registered file each governs, built once (see ScopeIndex)."""
    return ScopeIndex(query)


def rules_for_path_query(query, relative, index=None):
    """`rules_for_path` on a model that was read already.

    `relative` is the file's path below the application root, as the model holds paths; `index` is the
    `scope_index` of `query` when the caller has one.
    """
    index = index or scope_index(query)
    rules = index.rules
    artifact = index.by_path.get(relative)
    governing = index.governing(artifact) if artifact else None
    bound = {}
    for binding in (artifact or {}).get('bindings', []):
        if binding['nodeId'] in rules or binding['relation'] in JUDGED:
            bound.setdefault(binding['nodeId'], []).append(_binding(binding))
    rows, issues = [], []
    for node_id, (node, patterns, node_issues) in rules.items():
        issues += _issues(node, node_issues)
        if governing is not None:
            hits = governing.get(node_id, [])
        else:  # a file the model does not register: its path is matched here
            hits = matched(patterns, relative) if node.get('lifecycle') != 'deprecated' else []
        if hits or node_id in bound:
            rows.append({**_node(node, index), 'scope': {'matched': hits} if hits else None,
                         'bindings': bound.get(node_id, []), 'judgement': judgement(bound.get(node_id, []))})
    for node_id in sorted(set(bound) - set(rules)):
        node = query.nodes[node_id]
        rows.append({**_node(node, index), 'scope': None, 'bindings': bound[node_id], 'judgement': judgement(bound[node_id])})
    rows.sort(key=lambda r: (r['scope'] is None, r['layer'] or '', r['key'] or '', r['nodeId']))
    scoped = [r for r in rows if r['scope']]
    return {
        'kind': 'rule_scope', 'mode': 'path', 'path': relative, 'registered': artifact is not None,
        'artifactId': artifact['id'] if artifact else None,
        **({'condition': artifact['condition']} if artifact and 'condition' in artifact else {}),
        'rules': rows,
        'summary': {'rules': len(rows), 'scoped': len(scoped),
                    'judged': sum(r['judgement'] in ('follows', 'deviates', 'mixed') for r in rows),
                    'follows': sum(r['judgement'] == 'follows' for r in rows),
                    'deviates': sum(r['judgement'] in ('deviates', 'mixed') for r in rows),
                    'unjudged': sum(r['judgement'] in ('unjudged', 'linked') for r in scoped),
                    'boundOutsideScope': sum(r['scope'] is None for r in rows)},
        'scopeIssues': issues, 'authority': 'pointer_only', 'note': NOTE,
    }


def rules_for_path(project, path):
    """Which rules govern one file: scope-derived (appliesTo matches) and judged (follows/deviates bindings).

    The file need not be registered. A deprecated rule is not derived from scope; a binding to it still shows.
    """
    with project_access(project, mode='read') as root:
        relative = artifact_path(root.parent, path)  # FingerprintError INVALID_FILE_PATH
        if not relative:
            raise FingerprintError('INVALID_FILE_PATH', 'rules --path names one file, not the application root')
        query, _ = check_documents(read_snapshot(root))
    return rules_for_path_query(query, relative)


def _coverage(files):
    count = lambda *kinds: sum(f['judgement'] in kinds for f in files)  # noqa: E731
    return {'inScope': len(files), 'judged': count('follows', 'deviates', 'mixed'), 'follows': count('follows'),
            'deviates': count('deviates'), 'mixed': count('mixed'), 'linked': count('linked'),
            'unjudged': count('unjudged')}


def _files(index, node):
    """Registered files in a rule's scope, and files bound to it outside that scope.

    A deprecated rule has no scope (as in `rules_for_path`): its bound files are all outside.
    """
    inside, outside = [], []
    scoped = {artifact['id']: hits for artifact, hits in index.inside(node['id'])}
    listed = {artifact['id'] for artifact in index.bound(node['id'])} | set(scoped)
    for artifact in index.files:
        if artifact['id'] not in listed:
            continue
        bindings = [_binding(b) for b in artifact['bindings'] if b['nodeId'] == node['id']]
        hits = scoped.get(artifact['id'], [])
        row = {'path': artifact['path'], 'artifactId': artifact['id'], 'bindings': bindings,
               'judgement': judgement(bindings),
               **({'condition': artifact['condition']} if 'condition' in artifact else {})}
        (inside if hits else outside).append({**row, 'matched': hits} if hits else row)
    return inside, outside


def files_for_rule_query(query, node_id, index=None):
    """`files_for_rule` on a model that was read already; `index` is the `scope_index` of `query` when the caller has one."""
    index = index or scope_index(query)
    node = query.get_node(node_id)
    scope = index.rules[node_id][1:] if node_id in index.rules else None
    patterns, issues = scope if scope is not None else ([], [])
    inside, outside = _files(index, node)
    return {
        'kind': 'rule_scope', 'mode': 'rule', **_node(node, index),
        'status': 'scoped' if patterns else 'unscoped' if scope is None else 'invalid_scope',
        'appliesTo': node['content'].get(FIELD) if scope is not None else None,
        'patterns': [text for text, _ in patterns], 'scopeIssues': _issues(node, issues),
        'files': inside, 'boundOutsideScope': outside,
        'coverage': {**_coverage(inside), 'boundOutsideScope': len(outside)},
        **check_summary(node), 'authority': 'pointer_only', 'note': NOTE,
    }


def files_for_rule(project, node_id):
    """Which registered files one rule governs (its appliesTo), with how many carry a judgement."""
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    return files_for_rule_query(query, node_id)


def list_rules(project):
    """Every Node that declares appliesTo, with its patterns, issues and coverage over registered files."""
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    index = scope_index(query)
    items = []
    for node_id, (node, patterns, issues) in index.rules.items():
        inside, outside = _files(index, node)
        items.append({**_node(node, index), 'patterns': [text for text, _ in patterns], 'scopeIssues': _issues(node, issues),
                      'coverage': {**_coverage(inside), 'boundOutsideScope': len(outside)}, **check_summary(node)})
    return {'kind': 'rule_scope', 'mode': 'list', 'rules': items,
            'summary': {'rules': len(items), 'withIssues': sum(bool(i['scopeIssues']) for i in items),
                        'inScopeLinks': sum(i['coverage']['inScope'] for i in items),
                        'deviates': sum(i['coverage']['deviates'] + i['coverage']['mixed'] for i in items)},
            'authority': 'pointer_only', 'note': NOTE}
