"""Rule checks: deterministic line patterns a rule Node declares in `content.checks`. Validation only; no file is read.

A rule (any Node, as for `appliesTo`) may list checks a machine can run over the files in its scope:

    "checks": [{"id": "hangul-literal", "pattern": "[가-힣]", "unless": "console\\.(log|warn)\\(",
                "ignore": ["comments"], "exclude": ["src/locales/**"], "message": "Use an i18n key",
                "severity": "error"}]

A line of a file in scope that matches `pattern` and does not match `unless` is a violation candidate: a pointer for
review, never a verdict, and a file without a hit is not compliant. Matching is per line (no multi-line pattern).

Keys: `id` (`^[A-Za-z0-9][A-Za-z0-9_.-]*$`, unique in the rule), `pattern` (a Python regular expression on one line,
1..MAX_PATTERN characters), `flags` (optional, `i` only), `unless` (optional, same rules as `pattern`), `ignore`
(optional, `["comments"]`: comments are blanked before matching, strings are kept), `appliesTo` (optional globs that
replace the rule's own appliesTo for this check, rule_scope's glob syntax), `exclude` (optional globs), `message`
(1..MAX_MESSAGE characters) and `severity` (`warning`, the default, or `error`; `error` counts only for a hit the
change introduced, in implementation-check). A pattern with a nested unbounded quantifier such as `(a+)+` is refused:
Python's re has no time limit and such a pattern can backtrack for a very long time.

`checks_errors` checks a value a Proposal writes (proposal_compiler.scope_errors). A value already stored is read
by `checks_of` as it is: a check that does not pass is a `checkIssues` entry and is skipped, never an error. Each
usable check carries `hash`, the sha256 of its canonical JSON and ENGINE_FORMAT: a cached result of a check stays
valid while the check does not change (code/rule_check).
"""
import hashlib
import json
import re

try:  # Python 3.11+
    from re import _parser as _sre_parse
except ImportError:  # pragma: no cover - Python 3.10
    import sre_parse as _sre_parse  # noqa: F401

FIELD = 'checks'
ENGINE_FORMAT = 1
MAX_CHECKS = 50
MAX_PATTERN = 500
MAX_MESSAGE = 300
KEYS = ('id', 'pattern', 'flags', 'unless', 'ignore', 'appliesTo', 'exclude', 'message', 'severity')
REQUIRED = ('id', 'pattern', 'message')
FLAGS = {'i': re.IGNORECASE}
IGNORE = ('comments',)
SEVERITIES = ('warning', 'error')
CHECK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*')
_REPEATS = ('MAX_REPEAT', 'MIN_REPEAT', 'POSSESSIVE_REPEAT')


def _nested(parsed, inside=False):
    """Whether a parsed pattern repeats, without a bound, something that itself repeats without a bound."""
    for op, value in parsed:
        name = str(op)
        if name in _REPEATS:
            low, high, body = value
            unbounded = high == _sre_parse.MAXREPEAT
            if inside and unbounded:
                return True
            if _nested(body, inside or unbounded):
                return True
        elif name == 'SUBPATTERN':
            if _nested(value[-1], inside):
                return True
        elif name == 'BRANCH':
            if any(_nested(branch, inside) for branch in value[1]):
                return True
        elif name == 'ATOMIC_GROUP':
            if _nested(value, inside):
                return True
        elif name in ('ASSERT', 'ASSERT_NOT'):
            if _nested(value[1], inside):
                return True
    return False


def compile_regex(text, flags=''):
    """One `pattern` or `unless` as a compiled regex, or ValueError naming what is wrong."""
    if not isinstance(text, str) or not text:
        raise ValueError('a pattern is a non-empty string')
    if len(text) > MAX_PATTERN:
        raise ValueError(f'a pattern is at most {MAX_PATTERN} characters')
    if '\n' in text or '\r' in text:
        raise ValueError('a pattern is one line: matching is per line')
    bits = 0
    for flag in flags or '':
        bits |= FLAGS.get(flag, 0)
    try:
        compiled = re.compile(text, bits)
    except re.error as exc:
        raise ValueError(f'not a valid regular expression: {exc}') from None
    try:
        parsed = _sre_parse.parse(text, bits)
    except Exception:  # noqa: BLE001 - compile accepted it; the heuristic below is advice only
        parsed = []
    if _nested(parsed):
        raise ValueError('a nested unbounded quantifier such as (a+)+ can backtrack for a very long time; '
                         'rewrite it without repeating a repeat')
    return compiled


def _glob_errors(value, pointer, glob_only):
    from .rule_scope import applies_to_errors  # late: rule_scope reads through the Apply Engine
    return [(pointer + sub, message) for sub, message in applies_to_errors(value, glob_only=glob_only)]


def check_errors(check, i, glob_only=False):
    """(pointer, message) for one check, the pointer under /content/checks ('/<i>' or '/<i>/<key>')."""
    at = f'/{i}'
    if not isinstance(check, dict):
        return [] if glob_only else [(at, 'a check is an object with id, pattern and message')]
    errors = []
    if not glob_only:
        for key in sorted(set(check) - set(KEYS)):
            errors.append((at, f'unknown key {key!r}; a check takes {", ".join(KEYS)}'))
        for key in REQUIRED:
            if key not in check:
                errors.append((at, f'{key!r} is required'))
        if 'id' in check and not (isinstance(check['id'], str) and CHECK_ID.fullmatch(check['id'])):
            errors.append((f'{at}/id', 'an id is letters, digits, _ . - and starts with a letter or digit'))
        if 'message' in check and not (isinstance(check['message'], str) and check['message'].strip()
                                       and len(check['message']) <= MAX_MESSAGE):
            errors.append((f'{at}/message', f'a message is 1..{MAX_MESSAGE} characters of text'))
        if 'severity' in check and check['severity'] not in SEVERITIES:
            errors.append((f'{at}/severity', f'severity is {" or ".join(SEVERITIES)}'))
        if 'ignore' in check and not (isinstance(check['ignore'], list) and check['ignore']
                                      and all(item in IGNORE for item in check['ignore'])
                                      and len(set(check['ignore'])) == len(check['ignore'])):
            errors.append((f'{at}/ignore', f'ignore is a list of {", ".join(IGNORE)}'))
    flags = check.get('flags', '')
    if not isinstance(flags, str) or any(flag not in FLAGS for flag in flags) or len(set(flags)) != len(flags):
        if not glob_only:
            errors.append((f'{at}/flags', f'flags is a string of {"".join(FLAGS)}'))
        flags = ''
    for key in ('pattern', 'unless'):
        if key in check and (not glob_only or isinstance(check[key], str)):
            try:
                compile_regex(check[key], flags)
            except ValueError as exc:
                errors.append((f'{at}/{key}', str(exc)))
    for key in ('appliesTo', 'exclude'):
        if key in check:
            errors += _glob_errors(check[key], f'{at}/{key}', glob_only)
    return errors


def checks_errors(value, glob_only=False, scoped=True):
    """(pointer, message) for each problem of a checks value a Proposal writes: a list of 1..MAX_CHECKS checks with
    distinct ids. `pointer` is under /content/checks. `scoped`: the rule declares its own appliesTo; without it every
    check needs an appliesTo of its own (a check with no scope would match nothing).

    With `glob_only` a content schema that defines checks reports the shape, and only what it cannot state is checked
    here: each regex compiles and has no nested unbounded quantifier, each glob's syntax, ids are distinct, and the
    scope exists."""
    if not isinstance(value, list) or not value:
        return [] if glob_only else [('', 'must be a non-empty list of checks such as '
                                          '[{"id": "no-console", "pattern": "console\\\\.log\\\\(", "message": "..."}]')]
    if len(value) > MAX_CHECKS:
        return [] if glob_only else [('', f'must hold at most {MAX_CHECKS} checks')]
    errors, first = [], {}
    for i, check in enumerate(value):
        errors += check_errors(check, i, glob_only)
        if not isinstance(check, dict):
            continue
        ident = check.get('id')
        if isinstance(ident, str):
            if ident in first:
                errors.append((f'/{i}/id', f'{ident!r} repeats /content/{FIELD}/{first[ident]}/id'))
            else:
                first[ident] = i
        if not scoped and 'appliesTo' not in check:
            errors.append((f'/{i}', 'no scope: the rule has no appliesTo, so this check needs an appliesTo of its own'))
    return errors


def check_hash(check):
    """sha256 of a check's canonical JSON and ENGINE_FORMAT: equal while the check and the engine do not change."""
    text = json.dumps([ENGINE_FORMAT, check], sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _globs(value):
    """[(text, regexes)] of a stored glob list; ValueError when one does not compile."""
    from .rule_scope import compile_pattern
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not items:
        raise ValueError('not a list of path globs')
    return [(item, compile_pattern(item)) for item in items]


def checks_of(node, rule_patterns=None):
    """(checks, issues) of one Node's stored content.checks, or None when it declares none.

    `rule_patterns` is the rule's own appliesTo as rule_scope.scope_of reads it ([(text, regexes)], or None when the
    Node declares none). Each usable check is {index, id, pattern, unless, ignoreComments, include, exclude, message,
    severity, hash, raw}: `include` is the check's own appliesTo or the rule's. A check that does not pass
    `check_errors`, repeats an earlier id or has no scope is an issue {index, checkId, problem} and is skipped."""
    content = node.get('content')
    if not isinstance(content, dict) or FIELD not in content:
        return None
    value = content[FIELD]
    if not isinstance(value, list):
        return [], [{'index': None, 'checkId': None, 'problem': f'{FIELD} is not a list of checks'}]
    checks, issues, seen = [], [], set()
    for i, raw in enumerate(value):
        ident = raw.get('id') if isinstance(raw, dict) else None
        ident = ident if isinstance(ident, str) else None
        problems = [message if pointer == f'/{i}' else f'{pointer[len(str(i)) + 2:]}: {message}'
                    for pointer, message in check_errors(raw, i)]
        if not problems and ident in seen:
            problems.append(f'id {ident!r} repeats an earlier check')
        include = None
        if not problems:
            try:
                include = _globs(raw['appliesTo']) if 'appliesTo' in raw else rule_patterns
            except ValueError as exc:
                problems.append(f'appliesTo: {exc}')
            if not problems and not include:
                problems.append('no scope: neither the rule nor the check has a usable appliesTo')
        if problems:
            issues.append({'index': i, 'checkId': ident, 'problem': '; '.join(problems)})
            continue
        seen.add(ident)
        flags = raw.get('flags', '')
        checks.append({
            'index': i, 'id': ident, 'pattern': compile_regex(raw['pattern'], flags),
            'unless': compile_regex(raw['unless'], flags) if 'unless' in raw else None,
            'ignoreComments': 'comments' in raw.get('ignore', ()), 'include': include,
            'exclude': _globs(raw['exclude']) if 'exclude' in raw else [],
            'message': raw['message'], 'severity': raw.get('severity', 'warning'), 'hash': check_hash(raw),
            'raw': raw})
    return checks, issues


def applies(check, path):
    """Whether a usable check (checks_of) covers one application-relative path."""
    if not any(r.match(path) for _, regexes in check['include'] for r in regexes):
        return False
    return not any(r.match(path) for _, regexes in check['exclude'] for r in regexes)


def check_summary(node):
    """{checks, checkIssues} of one Node for a rule row (`inspan rules` without --check: no file is read), or {} for a
    Node without content.checks, so rows of a project without checks stay as they were."""
    from .rule_scope import scope_of  # late: rule_scope reads through the Apply Engine
    content = node.get('content')
    if not isinstance(content, dict) or FIELD not in content:
        return {}
    scope = scope_of(node)
    checks, issues = checks_of(node, scope[0] if scope is not None and scope[0] else None)
    return {'checks': len(checks), 'checkIssues': [{'nodeId': node['id'], 'key': node.get('key'), **issue}
                                                   for issue in issues]}
