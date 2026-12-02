"""Built-in source scan: declared units found in a file, undeclared candidates and imports.

A deliberately small, deterministic reader of Python, JavaScript/TypeScript and Java text. It
knows top-level definitions, exported names (re-exports and the default export included), test
cases (`def test_*`, `test("…")`/`it("…")` with the titles of the `describe` calls around them,
JUnit `@Test` methods), Java packages and top-level type names, and import specifiers. It also
lists members (`members`): the methods, constructors, fields and nested types declared directly in
a Java type (nested types included), the members of a top-level JavaScript/TypeScript class, and
the keys of an object literal assigned to a top-level `const`. A member is named `Owner.member`
(`Outer.Inner.member` for a nested type). It is not
a parser: a name inside a conditional block counts, a template-literal test title is kept as its
raw text (a loop that builds titles gives one test named with the `${…}` placeholder),
`test.each`/`describe.each` titles and `export default` of an anonymous value are invisible, and
strings are only recognised well enough to keep comment markers and brackets inside them from
hiding code. Results therefore say "declared unit found / not found in text" and "candidate",
never that code is correct. Method bodies, call graphs and values are never read: a call or a
local variable inside a body is never a member.

`kind: test | symbol` units are checked; `api | component | store` need knowledge this scan
does not have and stay `not_checked`. Every pass is linear in the file size.
"""
from bisect import bisect_right
import hashlib
import json
import posixpath
import re

from .text_scan import blank_text_comments, unit_key

LANGUAGES = {'.py': 'python', '.pyi': 'python',
             '.js': 'javascript', '.mjs': 'javascript', '.cjs': 'javascript', '.jsx': 'javascript',
             '.ts': 'typescript', '.mts': 'typescript', '.cts': 'typescript', '.tsx': 'typescript',
             '.java': 'java'}
CODE_LANGUAGES = frozenset(LANGUAGES.values())
JS_EXTENSIONS = ('.js', '.mjs', '.cjs', '.jsx', '.ts', '.mts', '.cts', '.tsx')
CHECKED_KINDS = ('test', 'symbol')
MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_UNIT_NAME = 400  # the Artifact unit name limit; outer describe titles are dropped to stay within it
NAME = r'(?:[^\W\d]|\$)(?:\w|\$)*'  # Unicode letters, digits after the first character, _ and $
PY_NAME = r'[^\W\d]\w*'
_JS_FORMS = r'(?:async\s+)?function\s*\*?|abstract\s+class|class|const\s+enum|const|let|var|enum|interface|type'
_STRING = r'"((?:\\.|[^"\\\n])*)"|\'((?:\\.|[^\'\\\n])*)\'|`((?:\\.|[^`\\])*)`'

# Strings and template literals are matched so that comment markers inside them are not
# comments; an unterminated comment, string or template runs to the end of the file in one match
# (a lone backslash at the very end included, so a failed match never rescans the rest of the file).
_JS_TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\\?\Z)'
                        r"|'(?:\\.|[^'\\\n])*(?:'|(?=\n)|\\?\Z)"
                        r'|`(?:\\.|[^`\\])*(?:`|\\?\Z)'
                        r'|/\*(?:[^*]|\*(?!/))*(?:\*/|\Z)'
                        r'|//[^\n]*', re.DOTALL)
_JS_EXPORT_DEF = re.compile(rf'^export\s+(default\s+)?({_JS_FORMS})\s+(?!(?:extends|implements)\b)({NAME})', re.MULTILINE)
_JS_LOCAL_DEF = re.compile(rf'^({_JS_FORMS})\s+(?!(?:extends|implements)\b)({NAME})', re.MULTILINE)
_JS_EXPORT_LIST = re.compile(r'^export\s*(type\s*)?\{([^}]*)\}(?!\s*from)', re.MULTILINE)
_JS_REEXPORT_LIST = re.compile(r'^export\s*(?:type\s*)?\{([^}]*)\}\s*from\b', re.MULTILINE)
_JS_REEXPORT_NAMESPACE = re.compile(rf'^export\s*(?:type\s*)?\*\s*as\s+({NAME})\s+from\b', re.MULTILINE)
_JS_EXPORT_DEFAULT_NAME = re.compile(
    rf'^export\s+default\s+(?!(?:function|class|async|abstract|interface|enum|const|let|var|type|new|await|typeof|void'
    rf'|null|true|false|this|undefined)\b)({NAME})[ \t]*(?:;|$)', re.MULTILINE)
_JS_EXPORT_FROM = re.compile(rf'^export\s*(?:type\s*)?(?:\*(?:\s+as\s+{NAME})?|\{{[^}}]*\}})\s*from\s*(["\'])([^"\'\n]+)\1',
                             re.MULTILINE)
_CJS_EXPORT = re.compile(rf'^(?:module\.)?exports\.({NAME})\s*=', re.MULTILINE)
_CJS_EXPORT_OBJECT = re.compile(r'^module\.exports\s*=\s*\{([^}]*)\}', re.MULTILINE)
_JS_TEST = re.compile(rf'(?<![\w$.])(?:test|it)(?:\.(?:only|skip|todo))?\s*\(\s*(?:{_STRING})', re.DOTALL)
_JS_DESCRIBE = re.compile(rf'(?<![\w$.])(?:test\.)?describe(?:\.(?:only|skip|todo|serial|parallel|fixme|concurrent))*'
                          rf'\s*(\()\s*(?:{_STRING})', re.DOTALL)
_JS_IMPORT = re.compile(r'(?<![\w$.])import\s*(?:[^;\'"`(]{0,500}?\bfrom\s*)?(["\'])([^"\'\n]+)\1')
_JS_REQUIRE = re.compile(r'(?<![\w$.])(?:require|import)\s*\(\s*(["\'])([^"\'\n]+)\1\s*\)')
_ESCAPE = re.compile(r'\\(.)', re.DOTALL)
_JS_OBJECT_CONST = re.compile(rf'^(?:export\s+)?(?:const|let|var)\s+({NAME})\s*(?::[^=;\n]{{0,200}})?=\s*\{{', re.MULTILINE)
_JS_CLASS = re.compile(rf'^(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+(?!(?:extends|implements)\b)({NAME})',
                       re.MULTILINE)
_JS_ENTRY_MARK = re.compile(r'[{}()\[\],]')
_JS_LINE_MARK = re.compile(r'[{}()\[\]\n;]')
_JS_KEY = re.compile(rf'\s*(?:async\s+(?=[*\w$"\']))?(?:\*\s*)?(?:(?:get|set)\s+(?=[\w$"\']))?'
                     rf'(?:({NAME})|{_STRING})\s*(\??\s*[:(<]|$)')
_JS_FUNCTION_VALUE = re.compile(rf'\s*(?:async\b\s*)?(?:function\b|\(|<|{NAME}\s*=>)')
# Decorators and modifiers are read on the member's own line only: every line start is tried, so a decorator or
# modifier line before a member is skipped by the next start, and no start reads past its own line.
_JS_CLASS_MEMBER = re.compile(
    rf'[ \t]*(?:@{NAME}(?:\.{NAME})*(?:\([^()]*\))?[ \t]+)*'
    rf'((?:(?:public|private|protected|static|readonly|abstract|override|declare|async|accessor)[ \t]+)*)'
    rf'(?:(?:get|set)[ \t]+(?=[#\w$]))?(?:\*[ \t]*)?(#?{NAME})\s*[?!]?\s*([(<:=;])')
# A line ending in an operator continues the previous member (`x =⏎ createLogger()`, `f = () =>⏎ g()`), blank
# lines after it included.
_JS_CONTINUED = re.compile(r'(?:=>|[=,.?:&|*%^<]|(?<!\+)\+|(?<!-)-)[ \t]*\n(?:[ \t]*\n)*')
_JS_NOT_MEMBER = frozenset(('if', 'for', 'while', 'switch', 'return', 'await', 'yield', 'throw', 'case', 'else', 'do',
                            'try', 'typeof', 'void'))  # statement starts: a misread continuation line, not a member

_PY_DEF = re.compile(rf'^(?:async\s+)?(def|class)\s+({PY_NAME})', re.MULTILINE)
_PY_ASSIGN = re.compile(rf'^({PY_NAME})\s*(?::[^=\n]+)?=(?!=)', re.MULTILINE)
_PY_TEST = re.compile(r'^[ \t]*(?:async\s+)?def\s+(test\w*)', re.MULTILINE)
_PY_FROM = re.compile(r'^[ \t]*from\s+([.\w]+)\s+import\s+(\([^)]*\)?|(?:[^\n\\]|\\\r?\n)*)', re.MULTILINE)
_PY_IMPORT = re.compile(r'^[ \t]*import\s+([^\n#]+)', re.MULTILINE)
_PY_COMMENT = re.compile(r'#[^\n]*')
# Triple-quoted strings first; an unterminated string runs to the end in one match, like the JavaScript tokens.
_PY_TOKENS = re.compile(r'"""(?:\\.|[^\\])*?(?:"""|\\?\Z)|\'\'\'(?:\\.|[^\\])*?(?:\'\'\'|\\?\Z)'
                        r'|"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\\?\Z)|\'(?:\\.|[^\'\\\n])*(?:\'|(?=\n)|\\?\Z)|#[^\n]*', re.DOTALL)
_PY_CLASS = re.compile(rf'class\s+({PY_NAME})')
_PY_MEMBER = re.compile(rf'(?:async\s+)?(def|class)\s+({PY_NAME})|({PY_NAME})\s*(?::(?!=)[^=\n]*)?=(?!=)|({PY_NAME})\s*:(?!=)\s*\S')
_PY_KEYWORDS = frozenset(('if', 'elif', 'else', 'for', 'while', 'try', 'except', 'finally', 'with', 'match', 'case', 'return',
                          'lambda', 'del', 'pass', 'raise', 'yield', 'assert', 'global', 'nonlocal', 'import', 'from'))
_TEST_CONTAINER = re.compile(r'^Test\w*$|\w*Tests?$|\w*TestCase$')

# Java: text blocks, strings and character literals are matched like JavaScript strings.
_JAVA_TOKENS = re.compile(r'"""(?:\\.|[^\\])*?(?:"""|\\?\Z)'
                          r'|"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\\?\Z)'
                          r"|'(?:\\.|[^'\\\n])*(?:'|(?=\n)|\\?\Z)"
                          r'|/\*(?:[^*]|\*(?!/))*(?:\*/|\Z)'
                          r'|//[^\n]*', re.DOTALL)
_JAVA_PACKAGE = re.compile(r'^[ \t]*package\s+([\w$]+(?:\s*\.\s*[\w$]+)*)\s*;', re.MULTILINE)
_JAVA_IMPORT = re.compile(r'^[ \t]*import\s+(?:static\s+)?([\w$]+(?:\s*\.\s*[\w$]+)*(?:\s*\.\s*\*)?)\s*;', re.MULTILINE)
_JAVA_TYPE = re.compile(rf'(?<![\w$.@])(class|interface|enum|record|@\s*interface)\s+({NAME})')
_JAVA_GENERIC = 200  # longest generic type argument text read, so a stray '<' costs a fixed distance
_JAVA_ANNOTATION_ARGS = r'(?:\s*\([^()]*(?:\([^()]*\)[^()]*)*\))?'
_JAVA_TEST = re.compile(
    rf'@\s*(?:[\w$]+\s*\.\s*)*(?:Test|ParameterizedTest|RepeatedTest|TestFactory|TestTemplate)(?![\w$]){_JAVA_ANNOTATION_ARGS}'
    rf'(?:\s*@\s*[\w$]+(?:\s*\.\s*[\w$]+)*{_JAVA_ANNOTATION_ARGS}){{0,10}}'
    rf'\s*(?:(?:public|protected|private|static|final|synchronized|abstract|default)\s+)*(?:<[^<>{{}};]{{0,{_JAVA_GENERIC}}}>\s*)?'
    rf'[\w$]+(?:\s*\.\s*[\w$]+)*(?:\s*<[^{{}};()]{{0,{_JAVA_GENERIC}}}>)?(?:\s*\[\s*\])*\s+({NAME})\s*\(')
_JAVA_DISPLAY_NAME = re.compile(r'@\s*(?:[\w$]+\s*\.\s*)*DisplayName\s*\(\s*(?:value\s*=\s*)?"((?:\\.|[^"\\\n])*)"')
_JAVA_FORMS = {'class': 'class', 'interface': 'interface', 'enum': 'enum', 'record': 'record'}
_JAVA_HEADER = 4000  # longest type header (`class X<…> extends … implements …`) read before its body `{`
_JAVA_NESTING = 8  # deepest nested type whose members are read, so member names stay short and the scan linear
_JAVA_ANNOTATION = re.compile(r'@\s*(?!interface\b)[\w$]+(?:\s*\.\s*[\w$]+)*')
_JAVA_BODY_MARK = re.compile(r'[{};]')
_JAVA_ASSIGN = re.compile(r'(?<![=!<>])=(?!=)')
_JAVA_NOT_MEMBER = frozenset(('if', 'for', 'while', 'switch', 'catch', 'return', 'new', 'throw', 'super', 'this', 'else',
                              'do', 'try', 'assert', 'yield', 'case'))
_JAVA_MODIFIERS = frozenset(('public', 'protected', 'private', 'static', 'final', 'abstract', 'synchronized',
                             'native', 'transient', 'volatile', 'strictfp', 'default', 'sealed', 'non-sealed'))
_JAVA_SOURCE_ROOTS = ('src/main/java', 'src/test/java')

_CALLBACK_REACH = 300  # how far after an unbalanced describe title its callback's `{` is looked for
_DESCRIBE_LOOKBACK = 64  # enclosing describe calls looked at per test, so deep nesting stays linear
_CANDIDATE_FORMS = ('function', 'class', 'const', 'enum', 'export')
_JAVA_CANDIDATE_FORMS = ('class', 'interface', 'enum', 'record', 'annotation')
# An unterminated string runs to the end of the text (a trailing lone backslash included), so it is read once.
_JSON_STRING = r'"(?:\\.|[^"\\])*(?:"|\\?\Z)'
_JSON_TOKENS = re.compile(_JSON_STRING + r'|//[^\n]*|/\*(?:[^*]|\*(?!/))*(?:\*/|\Z)', re.DOTALL)
_JSON_TRAILING_COMMA = re.compile(_JSON_STRING + r'|,(\s*[}\]])', re.DOTALL)
JS_CONFIG_NAMES = ('tsconfig.json', 'jsconfig.json')
MAX_CONFIG_BYTES = 1024 * 1024
_EXTENDS_DEPTH = 8


def language_of(path):
    return LANGUAGES.get(posixpath.splitext(path)[1].lower())


class _Lines:
    """Line number of a text offset in O(log n), so a file with many matches stays linear."""

    def __init__(self, text):
        self.starts = [m.end() for m in re.finditer('\n', text)]

    def __call__(self, position):
        return bisect_right(self.starts, position) + 1


def _add(found, name, form, line, exported, default=False):
    """Keep the first occurrence of a name; an export wins over a local definition."""
    current = found.get(name)
    if current is None:
        current = found[name] = {'name': name, 'form': form, 'line': line, 'exported': exported}
    elif exported and not current['exported']:
        current.update(form=form, line=line, exported=True)
    if default:
        current['default'] = True


def _form(keyword):
    """The last keyword decides: `const enum` is an enum, `async function` a function."""
    return re.findall(r'function|class|const|let|var|enum|interface|type', keyword)[-1]


def _blank(text, tokens, strings=False, pad=False):
    """Comments become their line breaks; with `pad` they become spaces so offsets are kept too.

    With `strings`, string contents are blanked as well (offsets kept), leaving a skeleton in
    which brackets and keywords are code.
    """
    def replace(match):
        token = match.group()
        if token[0] in '"\'`' and not strings:
            return token
        if strings or pad:
            return '\n'.join(' ' * len(line) for line in token.split('\n'))
        return '\n' * token.count('\n')
    return tokens.sub(replace, text)


def blank_comments(path, text):
    """`text` with its comments blanked to spaces, line breaks and strings kept (so line and column numbers hold), or
    None for a language this scan and `text_scan` do not know. JavaScript/TypeScript (JSX `{/* */}` included), Java
    and Python here; CSS/SCSS/Less, SQL and shell by `text_scan.blank_text_comments`. A Python docstring is a string
    and is kept. Rule checks (`rule_check`, `ignore: ["comments"]`) read it."""
    language = language_of(path)
    tokens = {'javascript': _JS_TOKENS, 'typescript': _JS_TOKENS, 'java': _JAVA_TOKENS, 'python': _PY_TOKENS}.get(language)
    if tokens is None:
        return blank_text_comments(path, text)
    def replace(match):
        token = match.group()
        if token[0] in '"\'`':
            return token
        return re.sub(r'[^\n]', ' ', token)
    return tokens.sub(replace, text)


def _blank_js_comments(text):
    """Comments become newlines of the same count; strings and templates are kept as they are."""
    return _blank(text, _JS_TOKENS)


def _string_value(match, first_group):
    raw = next((g for g in match.groups()[first_group:first_group + 3] if g is not None), '')
    return _ESCAPE.sub(r'\1', raw)


def _closing_brackets(skeleton, opening, closing):
    """{offset of an opening bracket: offset of its closing bracket}; an unclosed one runs to the end."""
    pairs, stack = {}, []
    for match in re.finditer(f'[{re.escape(opening + closing)}]', skeleton):
        if match.group() == opening:
            stack.append(match.start())
        elif stack:
            pairs[stack.pop()] = match.start()
    for start in stack:
        pairs[start] = len(skeleton)
    return pairs


def _depths(skeleton, positions):
    """Brace depth at each of the sorted `positions` in one pass over the braces."""
    braces = [(m.start(), 1 if m.group() == '{' else -1) for m in re.finditer(r'[{}]', skeleton)]
    result, depth, index = [], 0, 0
    for position in positions:
        while index < len(braces) and braces[index][0] < position:
            depth = max(0, depth + braces[index][1])
            index += 1
        result.append(depth)
    return result


def _export_entries(body):
    """(local, exported, type only) of each entry of an `export { … }` list."""
    for entry in body.split(','):
        parts = entry.replace('\n', ' ').split()
        typed = len(parts) in (2, 4) and parts[0] == 'type'
        if typed:
            parts = parts[1:]
        if len(parts) == 3 and parts[1] == 'as':
            yield parts[0], parts[2], typed
        elif len(parts) == 1:
            yield parts[0], parts[0], typed


def _javascript_tests(code, line):
    """Test cases with the titles of the `describe` calls whose parentheses enclose them.

    A `describe(` inside a string, template or comment is not a call. When a call's parentheses do
    not balance (a regex literal such as `/[(]/` is not blanked), the callback's braces bound it
    instead; only when those do not balance either (a file cut off mid-edit) does it run to the end.
    """
    skeleton = _blank(code, _JS_TOKENS, strings=True)
    describes = [(m.start(1), m.end(), _string_value(m, 1)) for m in _JS_DESCRIBE.finditer(code)
                 if skeleton[m.start(1)] == '(']
    closing = _closing_brackets(skeleton, '(', ')') if describes else {}
    braces, blocks = None, []  # an unclosed bracket runs to the end in both maps
    for start, after, title in describes:
        end = closing.get(start, len(skeleton))
        if end >= len(skeleton):
            if braces is None:
                braces = _closing_brackets(skeleton, '{', '}')
            body = skeleton.find('{', after, after + _CALLBACK_REACH)
            end = braces[body] if body >= 0 else len(skeleton)
        blocks.append((start, end, title))
    tests, stack, index = [], [], 0
    for match in _JS_TEST.finditer(code):
        title = _string_value(match, 0)
        if not title.strip():
            continue
        at = match.start()
        while index < len(blocks) and blocks[index][0] < at:
            while stack and stack[-1][1] < blocks[index][0]:
                stack.pop()
            stack.append(blocks[index])
            index += 1
        while stack and stack[-1][1] < at:
            stack.pop()
        context, size = [], len(title)
        for block in reversed(stack[-_DESCRIBE_LOOKBACK:]):  # innermost first; outer titles go when the path is too long
            if block[2].strip():
                size += len(block[2]) + 3
                if size > MAX_UNIT_NAME:
                    break
                context.insert(0, block[2])
        test = {'name': ' > '.join(context + [title]), 'line': line(at), 'title': title}
        if context:
            test['describe'] = context
        tests.append(test)
    return tests


def _javascript_object_members(code, skeleton, body, end, owner, members, line):
    """Keys of one object literal (`key: …`, `key(…) {…}`, `async key()`, `get key()`, shorthand `key`)."""
    depth, start = 0, body + 1
    for mark in _JS_ENTRY_MARK.finditer(skeleton, body + 1, end + 1):
        kind = mark.group()
        if kind in '{([':
            depth += 1
            continue
        if kind in ')]' or (kind == '}' and mark.start() < end):
            depth = max(0, depth - 1)
            continue
        if depth:
            continue
        key = _JS_KEY.match(code, start, mark.start())
        name = (key.group(1) or _string_value(key, 1)) if key else ''
        if name:
            method = key.group(5)[-1:] in ('(', '<') or bool(_JS_FUNCTION_VALUE.match(code, key.end(), mark.start()))
            at = next(key.start(g) for g in range(1, 5) if key.group(g) is not None)
            _add_member(members, owner, name, 'method' if method else 'property', line(at), True)
        start = mark.end()


def _javascript_class_members(code, skeleton, body, end, owner, members, line):
    """Members declared at the top of one class body: a line or statement start at the body's own depth."""
    depth, starts = 0, [body + 1]
    continued = {m.start() + offset for m in _JS_CONTINUED.finditer(skeleton, body + 1, end)
                 for offset, char in enumerate(m.group()) if char == '\n'}
    for mark in _JS_LINE_MARK.finditer(skeleton, body + 1, end):
        kind = mark.group()
        if kind in '{([':
            depth += 1
        elif kind in '})]':
            depth = max(0, depth - 1)
            if depth == 0 and kind == '}':
                starts.append(mark.end())
        elif depth == 0 and not (kind == '\n' and mark.start() in continued):
            starts.append(mark.end())
    for at in starts:
        match = _JS_CLASS_MEMBER.match(code, at, end)
        if match and match.group(2) not in _JS_NOT_MEMBER:
            form = 'constructor' if match.group(2) == 'constructor' else 'method' if match.group(3) in '(<' else 'property'
            _add_member(members, owner, match.group(2), form, line(match.start(2)), True)


def _class_body(skeleton, start):
    """Offset of a class body's `{` after its header (`{` inside `extends Base<{…}>` skipped), or -1."""
    depth = 0
    for mark in re.finditer(r'=>|[<>{;]', skeleton[start:start + _JAVA_HEADER]):
        kind = mark.group()
        if kind == ';' or (kind == '{' and not depth):
            return start + mark.start() if kind == '{' else -1
        if kind in '<>':
            depth = max(0, depth + (1 if kind == '<' else -1))
    return -1


def _javascript_members(code, line):
    """Members of top-level classes and of object literals assigned to a top-level `const`/`let`/`var`."""
    skeleton = _blank(code, _JS_TOKENS, strings=True)
    owners = [(m, 'object') for m in _JS_OBJECT_CONST.finditer(skeleton)]
    owners += [(m, 'class') for m in _JS_CLASS.finditer(skeleton)]
    if not owners:
        return []
    owners.sort(key=lambda o: o[0].start())
    braces = _closing_brackets(skeleton, '{', '}')
    members = {}
    for (match, kind), depth in zip(owners, _depths(skeleton, [o[0].start() for o in owners])):
        if depth:
            continue
        body = match.end() - 1 if kind == 'object' else _class_body(skeleton, match.end())
        if body < 0:
            continue
        read = _javascript_object_members if kind == 'object' else _javascript_class_members
        read(code, skeleton, body, braces[body], match.group(1), members, line)
    return sorted(members.values(), key=lambda m: (m['line'], m['name']))


def _scan_javascript(text):
    code = _blank_js_comments(text)
    line = _Lines(code)
    symbols = {}
    for match in _JS_EXPORT_DEF.finditer(code):
        _add(symbols, match.group(3), _form(match.group(2)), line(match.start()), True, bool(match.group(1)))
    for match in _JS_LOCAL_DEF.finditer(code):
        _add(symbols, match.group(2), _form(match.group(1)), line(match.start()), False)
    for match in _JS_EXPORT_LIST.finditer(code):
        for local, exported, typed in _export_entries(match.group(2)):
            name = local if exported == 'default' else exported
            if name != 'default' and re.fullmatch(NAME, name):
                form = symbols.get(local, {}).get('form', 'type' if match.group(1) or typed else 'export')
                _add(symbols, name, form, line(match.start()), True, exported == 'default')
    for match in _JS_REEXPORT_LIST.finditer(code):
        for local, exported, _ in _export_entries(match.group(1)):
            name = local if exported == 'default' else exported
            if name != 'default' and re.fullmatch(NAME, name):
                _add(symbols, name, 'reexport', line(match.start()), True, exported == 'default')
    for match in _JS_REEXPORT_NAMESPACE.finditer(code):
        _add(symbols, match.group(1), 'reexport', line(match.start()), True)
    for match in _JS_EXPORT_DEFAULT_NAME.finditer(code):
        name = match.group(1)
        _add(symbols, name, symbols.get(name, {}).get('form', 'export'), line(match.start()), True, True)
    for match in _CJS_EXPORT.finditer(code):
        _add(symbols, match.group(1), 'export', line(match.start()), True)
    for match in _CJS_EXPORT_OBJECT.finditer(code):
        for entry in match.group(1).split(','):
            name = entry.split(':')[0].strip()
            if re.fullmatch(NAME, name):
                _add(symbols, name, symbols.get(name, {}).get('form', 'export'), line(match.start()), True)
    tests = _javascript_tests(code, line)
    specs = [(m.group(2), m.start()) for m in _JS_IMPORT.finditer(code)]
    specs += [(m.group(2), m.start()) for m in _JS_REQUIRE.finditer(code)]
    specs += [(m.group(2), m.start()) for m in _JS_EXPORT_FROM.finditer(code)]
    imports = [{'spec': spec, 'line': line(at)} for spec, at in sorted(specs, key=lambda s: s[1])]
    return symbols, tests, imports, _javascript_members(code, line)


def _python_members(text, line):
    """Methods, nested classes and class attributes declared directly in a top-level class body.

    Strings and comments are blanked first, so a `def` in a docstring is not a member. A line is read only
    at the body's own indentation, outside brackets and backslash continuations: method bodies, call
    arguments and nested class bodies are never read.
    """
    skeleton = _blank(text, _PY_TOKENS, strings=True)
    members, owner, indent, depth, continued, offset = {}, None, None, 0, False, 0
    for raw in skeleton.split('\n'):
        stripped = raw.lstrip(' \t')
        at = len(raw) - len(stripped)
        if depth == 0 and not continued and stripped.strip():
            if at == 0:
                match = _PY_CLASS.match(stripped)
                owner, indent = (match.group(1), None) if match else (None, None)
            elif owner is not None:
                indent = at if indent is None else indent
                match = _PY_MEMBER.match(stripped) if at == indent else None
                name = match and (match.group(2) or match.group(3) or match.group(4))
                if name and name not in _PY_KEYWORDS:
                    form = 'class' if match.group(1) == 'class' else 'method' if match.group(1) else 'field'
                    _add_member(members, owner, name, form, line(offset + at), True)
        for bracket in re.findall(r'[()\[\]{}]', raw):
            depth = max(0, depth + (1 if bracket in '([{' else -1))
        continued = raw.rstrip().endswith('\\')
        offset += len(raw) + 1
    return sorted(members.values(), key=lambda m: (m['line'], m['name']))


def _scan_python(text):
    line = _Lines(text)
    symbols = {}
    for match in _PY_DEF.finditer(text):
        name = match.group(2)
        _add(symbols, name, match.group(1) if match.group(1) == 'class' else 'function',
             line(match.start()), not name.startswith('_'))
    for match in _PY_ASSIGN.finditer(text):
        name = match.group(1)
        _add(symbols, name, 'const' if name.isupper() else 'variable', line(match.start()), not name.startswith('_'))
    tests = [{'name': m.group(1), 'line': line(m.start())} for m in _PY_TEST.finditer(text)]
    specs = []
    for match in _PY_FROM.finditer(text):
        names = re.sub(r'[()\\\n\r]', ' ', _PY_COMMENT.sub('', match.group(2)))
        for item in names.split(','):
            name = item.split(' as ')[0].strip()
            if name == '*':
                specs.append((match.group(1), match.start()))
            elif re.fullmatch(r'\w+', name):
                specs.append((f'{match.group(1)}:{name}', match.start()))
    for match in _PY_IMPORT.finditer(text):
        for item in match.group(1).split(','):
            module = item.split(' as ')[0].strip()
            if re.fullmatch(r'[\w.]+', module):
                specs.append((module, match.start()))
    imports = [{'spec': spec, 'line': line(at)} for spec, at in sorted(specs, key=lambda s: s[1])]
    return symbols, tests, imports, _python_members(text, line)


def java_package(text):
    """The `package` name a Java text declares, or None (the default package)."""
    match = _JAVA_PACKAGE.search(_blank(text, _JAVA_TOKENS, strings=True))
    return re.sub(r'\s+', '', match.group(1)) if match else None


def _add_member(members, owner, name, form, line, top_level):
    """Keep the first declaration of a name in an owner (an overload adds nothing)."""
    key = (owner, name)
    if key not in members:
        members[key] = {'name': f'{owner}.{name}', 'owner': owner, 'member': name, 'form': form, 'line': line,
                        'topLevel': top_level}


def _split_top_level(text):
    """(offset, piece) of `text` cut at the commas outside (), [], {} and <>."""
    pieces, depth, start = [], 0, 0
    for match in re.finditer(r'[(\[{<>)\]},]', text):
        mark = match.group()
        if mark in '([{<':
            depth += 1
        elif mark != ',':
            depth = max(0, depth - 1)
        elif depth == 0:
            pieces.append((start, text[start:match.start()]))
            start = match.end()
    pieces.append((start, text[start:]))
    return pieces


_SPACE = re.compile(r'\s*')
_PARENTHESES = re.compile(r'[()]')


def _strip_java_annotations(head):
    """`head` with each annotation and its arguments turned into spaces (offsets kept)."""
    parts, position = [], 0
    for match in _JAVA_ANNOTATION.finditer(head):
        if match.start() < position:
            continue  # inside the arguments of an annotation already removed
        end = match.end()
        after = _SPACE.match(head, end).end()
        if after < len(head) and head[after] == '(':
            depth, end = 0, len(head)  # unbalanced arguments run to the end of the head
            for bracket in _PARENTHESES.finditer(head, after):
                depth += 1 if bracket.group() == '(' else -1
                if depth == 0:
                    end = bracket.end()
                    break
        parts += [head[position:match.start()], re.sub(r'[^\n]', ' ', head[match.start():end])]
        position = end
    parts.append(head[position:])
    return ''.join(parts)


_TRAILING_NAME = re.compile(rf'(?<![\w$])({NAME})\s*(?:\[\s*\]\s*)*$')
_WILDCARD_SUPER = re.compile(r'\?\s*super(?![\w$])')  # `<? super T>`: a type bound, not a `super(…)` call
_LEADING_NAME = re.compile(rf'\s*({NAME})')


def _java_declaration(head, at, terminator, owner, members, line):
    """Members one class-body declaration (`head`, before its `;` or `{`) declares."""
    path, top_level = owner
    code = _WILDCARD_SUPER.sub(lambda m: '?' + ' ' * (len(m.group()) - 1), _strip_java_annotations(head))
    if not code.strip() or _JAVA_TYPE.search(code):
        return  # an initializer block, or a nested type (read as a type of its own)
    name = '.'.join(path)
    paren, assign = code.find('('), _JAVA_ASSIGN.search(code)
    if paren >= 0 and (assign is None or paren < assign.start()):
        match = _TRAILING_NAME.search(code, 0, paren)
        before = code[:match.start()].split() if match else []
        if not match or any(t in _JAVA_NOT_MEMBER or t.endswith(('.', '->')) for t in before + [match.group(1)]):
            return  # a call, a keyword or no name: not a declaration
        if match.group(1) == path[-1]:
            form = 'constructor'
        elif any(t not in _JAVA_MODIFIERS for t in before):
            form = 'method'
        else:
            return
        _add_member(members, name, match.group(1), form, line(at + match.start(1)), top_level)
        return
    if assign is None and terminator != ';':
        return  # `static {`, a compact record constructor
    for index, (offset, piece) in enumerate(_split_top_level(code)):
        value = _JAVA_ASSIGN.search(piece)  # `int x = 1, y = 2;`: each declarator's name is before its own `=`
        declarator = piece[:value.start()] if value else piece
        match = _TRAILING_NAME.search(declarator) if index == 0 else _LEADING_NAME.match(declarator)
        if index == 0 and (not match or not any(t not in _JAVA_MODIFIERS for t in piece[:match.start()].split())):
            return  # a field needs a type before its name
        if match and match.group(1) not in _JAVA_NOT_MEMBER:
            _add_member(members, name, match.group(1), 'field', line(at + offset + match.start(1)), top_level)


def _java_constants(head, at, owner, members, line):
    """Enum constants in one piece of an enum body before its first `;`."""
    path, top_level = owner
    code = _strip_java_annotations(head)
    for offset, piece in _split_top_level(code):
        match = _LEADING_NAME.match(piece)
        if match:
            _add_member(members, '.'.join(path), match.group(1), 'constant', line(at + offset + match.start(1)), top_level)


def _java_body(skeleton, body, braces, owner, keyword, members, line):
    """Members declared directly in one type body; nested blocks (method bodies, nested types) are skipped."""
    end, constants = braces[body], keyword == 'enum'
    start = position = body + 1
    balance = 0  # parentheses open in the current declaration, so `@A({…})` stays in it
    while True:
        mark = _JAVA_BODY_MARK.search(skeleton, position, end)
        if mark is None:
            if constants:
                _java_constants(skeleton[start:end], start, owner, members, line)
            return
        at, kind = mark.start(), mark.group()
        balance += skeleton.count('(', position, at) - skeleton.count(')', position, at)
        if kind == '{' and balance > 0:
            position = braces[at] + 1
            continue
        if kind != '}':
            if constants:
                _java_constants(skeleton[start:at], start, owner, members, line)
                constants = kind == '{'
            else:
                _java_declaration(skeleton[start:at], start, kind, owner, members, line)
        start = position = braces[at] + 1 if kind == '{' else at + 1
        balance = 0


def _java_type_body(skeleton, start):
    """Offset of a type body's `{` after its header, outside parentheses (`record R(@A({…}) int x) {`), or -1."""
    depth = 0
    for mark in _JAVA_HEADER_MARK.finditer(skeleton, start, start + _JAVA_HEADER):
        kind = mark.group()
        if kind in '()':
            depth = depth + 1 if kind == '(' else max(0, depth - 1)
        elif not depth:
            return mark.start() if kind == '{' else -1
    return -1


_JAVA_HEADER_MARK = re.compile(r'[(){;]')


def _java_members(skeleton, line):
    """Members of every top-level and nested type; a local or anonymous class in a method body has none."""
    types = list(_JAVA_TYPE.finditer(skeleton))
    if not types:
        return []
    braces = _closing_brackets(skeleton, '{', '}')
    opens, stack, index = sorted(braces), [], 0
    owners, members = {}, {}
    for match in types:
        at, keyword, name = match.start(), match.group(1), match.group(2)
        while index < len(opens) and opens[index] < at:
            while stack and braces[stack[-1]] < opens[index]:
                stack.pop()
            stack.append(opens[index])
            index += 1
        while stack and braces[stack[-1]] < at:
            stack.pop()
        if not stack:
            path = [name]
        elif stack[-1] in owners and len(owners[stack[-1]][0][0]) < _JAVA_NESTING:
            outer = owners[stack[-1]][0]
            path = outer[0] + [name]
            _add_member(members, '.'.join(outer[0]), name, _JAVA_FORMS.get(keyword, 'annotation'), line(at), outer[1])
        else:
            continue
        body = _java_type_body(skeleton, match.end())
        if body < 0:
            continue
        owner = (path, len(path) == 1)
        owners[body] = (owner, keyword)
        header = skeleton[match.end():body]
        if keyword == 'record' and '(' in header:
            first = header.index('(')
            close = _closing_brackets(header, '(', ')').get(first, len(header))
            for offset, piece in _split_top_level(_strip_java_annotations(header[first + 1:close])):
                component = _TRAILING_NAME.search(piece)
                if component and piece[:component.start()].strip():
                    _add_member(members, '.'.join(path), component.group(1), 'field',
                                line(match.end() + first + 1 + offset + component.start(1)), owner[1])
    for body, (owner, keyword) in owners.items():
        _java_body(skeleton, body, braces, owner, keyword, members, line)
    return sorted(members.values(), key=lambda m: (m['line'], m['name']))


def _scan_java(text):
    """Package, top-level type names, JUnit test methods, imports and type members; method bodies are not read."""
    code = _blank(text, _JAVA_TOKENS, pad=True)
    skeleton = _blank(text, _JAVA_TOKENS, strings=True)
    line = _Lines(skeleton)
    package = _JAVA_PACKAGE.search(skeleton)
    types = list(_JAVA_TYPE.finditer(skeleton))
    symbols = {}
    for match, depth in zip(types, _depths(skeleton, [m.start() for m in types])):
        if depth == 0:
            keyword = match.group(1)
            _add(symbols, match.group(2), _JAVA_FORMS.get(keyword, 'annotation'), line(match.start()), True)
    tests = []
    for match in _JAVA_TEST.finditer(skeleton):
        start = match.start()
        boundary = max(skeleton.rfind(c, max(0, start - 2000), start) for c in '{};') + 1
        test = {'name': match.group(1), 'line': line(match.start(1)), 'title': match.group(1)}
        display = _JAVA_DISPLAY_NAME.search(code, boundary, match.start(1))
        if display:
            test['displayName'] = _ESCAPE.sub(r'\1', display.group(1))
        tests.append(test)
    imports = [{'spec': re.sub(r'\s+', '', m.group(1)), 'line': line(m.start())} for m in _JAVA_IMPORT.finditer(skeleton)]
    package = re.sub(r'\s+', '', package.group(1)) if package else None
    return symbols, tests, imports, package, _java_members(skeleton, line)


def scan_source(path, data):
    """Symbols, test cases and import specifiers of one file, or None for an unsupported extension.

    `data` is bytes; a UTF-8 BOM is dropped and undecodable sequences are replaced so the scan
    still runs. Symbol order follows the text; names are unique (an export wins over a
    same-named local definition). A symbol has `default: true` when it is the default export.
    A test's `name` joins the titles of enclosing `describe` calls with ` > ` (`describe` lists
    them, `title` is the test's own title); a Java scan also has `package`, and a JUnit test its
    `displayName` when `@DisplayName` gives one. `members` lists declared members as
    `{name: 'Owner.member', owner, member, form, line, topLevel}` (`topLevel` when the owner is a
    top-level type or object); a Python scan lists the members of its top-level classes.
    """
    language = language_of(path)
    if language is None:
        return None
    text = data.decode('utf-8-sig', errors='replace')
    extra, members = {}, []
    if language == 'python':
        symbols, tests, imports, members = _scan_python(text)
    elif language == 'java':
        symbols, tests, imports, extra['package'], members = _scan_java(text)
    else:
        symbols, tests, imports, members = _scan_javascript(text)
    return {'language': language, 'symbols': sorted(symbols.values(), key=lambda s: (s['line'], s['name'])),
            'tests': tests, 'imports': imports, 'members': members, **extra}


def case_bodies(path, data):
    """The body fingerprint of each test case `scan_source` lists, in the same order, or None for an unsupported
    extension: a sha256 of its case_texts body. Names and `describe` titles are not in it, so a test that was only
    renamed keeps its fingerprint (`unit_scan.renamed_test_units`)."""
    texts = case_texts(path, data)
    return None if texts is None else [hashlib.sha256(text.encode('utf-8')).hexdigest() for text in texts]


def case_texts(path, data):
    """The body text of each test case `scan_source` lists, in the same order, or None for an unsupported extension:
    the test's text after its name (the rest of a `test("…", …)` call; a Python `def`'s signature and indented
    block; a JUnit method's parameters and body) with comments dropped and runs of whitespace made one space.
    `unit_scan.renamed_test_units` compares two texts of a renamed test with it. An unbalanced bracket runs to the
    end of the file."""
    language = language_of(path)
    if language is None:
        return None
    text = data.decode('utf-8-sig', errors='replace')
    if language == 'python':
        return _python_bodies(text)
    if language == 'java':
        code = _blank(text, _JAVA_TOKENS, pad=True)
        skeleton = _blank(text, _JAVA_TOKENS, strings=True)
        parens, braces = _closing_brackets(skeleton, '(', ')'), _closing_brackets(skeleton, '{', '}')
        bodies = []
        for match in _JAVA_TEST.finditer(skeleton):
            close = parens.get(match.end() - 1, len(skeleton))
            opening = _JAVA_BODY_MARK.search(skeleton, close)
            end = (braces.get(opening.start(), len(skeleton)) if opening and opening.group() == '{'
                   else opening.start() if opening else len(skeleton))
            bodies.append(_normal(code[match.end(1):end + 1]))
        return bodies
    code = _blank_js_comments(text)
    skeleton = _blank(code, _JS_TOKENS, strings=True)
    parens = _closing_brackets(skeleton, '(', ')')
    bodies = []
    for match in _JS_TEST.finditer(code):
        if not _string_value(match, 0).strip():
            continue  # as _javascript_tests: a blank title is no test case
        opening = skeleton.find('(', match.start())
        bodies.append(_normal(code[match.end():parens.get(opening, len(skeleton))]))
    return bodies


def _normal(text):
    """The normalized body text (case_texts): runs of whitespace made one space."""
    return ' '.join(text.split())


def _python_bodies(text):
    """case_texts of a Python text: the signature after the name to its `:` (outside brackets), then the block of
    lines indented deeper than the `def` (blank lines and the lines of a multi-line string included)."""
    code = _blank(text, _PY_TOKENS, pad=True)
    skeleton = _blank(text, _PY_TOKENS, strings=True)
    bodies = []
    for match in _PY_TEST.finditer(text):
        indent = len(match.group()) - len(match.group().lstrip(' \t'))
        depth, at = 0, match.end()
        while at < len(skeleton):
            char = skeleton[at]
            if char in '([{':
                depth += 1
            elif char in ')]}':
                depth = max(0, depth - 1)
            elif char == ':' and depth == 0:
                break
            at += 1
        line_end = skeleton.find('\n', at)
        line_end = len(skeleton) if line_end < 0 else line_end
        if skeleton[at + 1:line_end].strip():
            end = line_end  # `def test_x(): pass`: the body is the rest of the line
        else:
            end = start = line_end
            while start < len(skeleton):
                stop = skeleton.find('\n', start + 1)
                stop = len(skeleton) if stop < 0 else stop
                row = skeleton[start + 1:stop]
                if row.strip() and len(row) - len(row.lstrip(' \t')) <= indent:
                    break
                end = start = stop
        bodies.append(_normal(code[match.end():end]))
    return bodies


def _within(path):
    """Normalized application-relative folder or file ('' is the root); None when it escapes the root."""
    normalized = posixpath.normpath(path) if path else '.'
    if normalized == '..' or normalized.startswith('../') or normalized.startswith('/'):
        return None
    return '' if normalized == '.' else normalized


def _first_existing(candidates, exists):
    for candidate in candidates:
        if candidate and exists(candidate):
            return candidate
    return None


def _js_candidates(target):
    """The files a JavaScript module path may name: itself, with an extension, `index.*`, `.js` → `.ts`."""
    if target is None:
        return []
    candidates = [posixpath.join(target, 'index' + ext) for ext in JS_EXTENSIONS]
    if target:
        candidates = [target] + [target + ext for ext in JS_EXTENSIONS] + candidates
        stem, ext = posixpath.splitext(target)
        if ext in ('.js', '.mjs', '.cjs', '.jsx'):
            candidates += [stem + alt for alt in ('.ts', '.tsx', '.mts', '.cts')]
    return candidates


def parse_jsonc(text):
    """A tsconfig-style JSON text (comments and trailing commas allowed) as a value, or None."""
    if text is None:
        return None
    stripped = _JSON_TOKENS.sub(lambda m: m.group() if m.group()[0] == '"' else ' ', text)
    stripped = _JSON_TRAILING_COMMA.sub(lambda m: m.group(1) if m.group(1) is not None else m.group(), stripped)
    try:
        return json.loads(stripped)
    except ValueError:
        return None


def _alias_targets(spec, paths):
    """Targets of the `paths` pattern that matches `spec`: an exact pattern first, else the longest prefix."""
    best = None
    for pattern, targets in paths.items():
        if not isinstance(pattern, str) or not isinstance(targets, list):
            continue
        if '*' not in pattern:
            if spec == pattern:
                return [t for t in targets if isinstance(t, str)]
            continue
        prefix, _, suffix = pattern.partition('*')
        if (spec.startswith(prefix) and spec.endswith(suffix) and len(spec) >= len(prefix) + len(suffix)
                and (best is None or len(prefix) > len(best[0]))):
            best = (prefix, spec[len(prefix):len(spec) - len(suffix)], targets)
    if best is None:
        return []
    return [t.replace('*', best[1], 1) for t in best[2] if isinstance(t, str)]


class ImportContext:
    """What resolving one file's imports needs from the rest of the application.

    JavaScript/TypeScript: `compilerOptions.baseUrl` and `paths` of the nearest `tsconfig.json`
    or `jsconfig.json` above the importer, following relative `extends` chains and the configs
    listed in `references`. Java: the source roots learned from files whose `package` matches
    their folder. `read(path)` returns a file's text or None; nothing here touches the file system.
    """

    def __init__(self, read=None):
        self._read = read or (lambda path: None)
        self._parsed = {}
        self._options = {}
        self._folders = {}
        self._java_roots = {}

    def add_java_file(self, path, package):
        """Learn the source root of a Java file from its `package`; a mismatched folder teaches nothing."""
        folder = posixpath.dirname(path)
        suffix = package.replace('.', '/') if package else ''
        if not suffix:
            root = folder
        elif folder == suffix:
            root = ''
        elif folder.endswith('/' + suffix):
            root = folder[:-len(suffix) - 1]
        else:
            return
        self._java_roots[path] = root

    def java_roots(self, importer):
        """Source roots to try for an importer: its own, the main/test sibling, then every known root."""
        own = self._java_roots.get(importer)
        if own is None:
            for marker in _JAVA_SOURCE_ROOTS:
                at = ('/' + importer).find('/' + marker + '/')
                if at >= 0:
                    own = importer[:at + len(marker)]
                    break
        roots = []
        if own is not None:
            roots.append(own)
            for marker, sibling in zip(_JAVA_SOURCE_ROOTS, reversed(_JAVA_SOURCE_ROOTS)):
                if own == marker or own.endswith('/' + marker):
                    roots.append(own[:len(own) - len(marker)] + sibling)
        for root in sorted(set(self._java_roots.values())):
            if root not in roots:
                roots.append(root)
        return roots

    def _data(self, path):
        """Parsed text of one config, read and parsed once."""
        if path not in self._parsed:
            self._parsed[path] = parse_jsonc(self._read(path))
        return self._parsed[path]

    def _config(self, path, depth=0):
        """Effective (baseUrl, paths, paths folder) of one config after its relative `extends`, or None."""
        if path in self._options:
            return self._options[path]
        self._options[path] = None  # a cycle reads as no options
        data = self._data(path)
        if not isinstance(data, dict):
            return None
        folder = posixpath.dirname(path)
        base_url, paths, paths_folder = None, None, None
        extends = data.get('extends')
        for parent in ([extends] if isinstance(extends, str) else extends if isinstance(extends, list) else []):
            if depth >= _EXTENDS_DEPTH or not isinstance(parent, str) or not parent.startswith(('./', '../')):
                continue  # a package config (`@tsconfig/…`) is outside the application
            target = _within(posixpath.join(folder, parent))
            for candidate in ([target, target + '.json', posixpath.join(target, 'tsconfig.json')] if target else []):
                inherited = self._config(candidate, depth + 1)
                if inherited is not None:
                    base_url = inherited[0] if inherited[0] is not None else base_url
                    if inherited[1] is not None:
                        paths, paths_folder = inherited[1], inherited[2]
                    break
        options = data.get('compilerOptions')
        if isinstance(options, dict):
            if isinstance(options.get('baseUrl'), str):
                base_url = _within(posixpath.join(folder, options['baseUrl']))
            if isinstance(options.get('paths'), dict):
                paths, paths_folder = options['paths'], folder
        self._options[path] = (base_url, paths, paths_folder)
        return self._options[path]

    def _folder_configs(self, folder):
        """Effective options of the nearest folder (from `folder` up) that has a tsconfig/jsconfig."""
        if folder in self._folders:
            return self._folders[folder]
        found = []
        for name in JS_CONFIG_NAMES:
            path = posixpath.join(folder, name)
            own = self._config(path)
            if own is None:
                continue
            found.append(own)
            data = self._data(path)
            references = data.get('references') if isinstance(data, dict) else None
            for reference in references if isinstance(references, list) else []:
                target = reference.get('path') if isinstance(reference, dict) else None
                target = _within(posixpath.join(folder, target)) if isinstance(target, str) else None
                for candidate in ([target, posixpath.join(target, 'tsconfig.json')] if target else []):
                    referenced = self._config(candidate)
                    if referenced is not None:
                        found.append(referenced)
                        break
        if not found and folder:
            found = self._folder_configs(posixpath.dirname(folder))
        self._folders[folder] = found
        return found

    def js_targets(self, importer, spec):
        """Module paths a non-relative specifier may name through `paths`, then through `baseUrl`."""
        targets = []
        for base_url, paths, paths_folder in self._folder_configs(posixpath.dirname(importer)):
            if paths:
                base = base_url if base_url is not None else paths_folder
                targets += [_within(posixpath.join(base, t)) for t in _alias_targets(spec, paths)]
            if base_url is not None:
                targets.append(_within(posixpath.join(base_url, spec)))
        return [t for t in targets if t is not None]


def _java_candidates(importer, spec, context):
    parts = spec.split('.')
    if parts[-1] == '*':
        parts = parts[:-1]  # `a.b.C.*` (static members of C) or `a.b.*` (a package: no single file)
    roots = (context or ImportContext()).java_roots(importer)
    candidates = []
    for size in range(len(parts), max(1, len(parts) - 3), -1):  # a type, then its outer types (nested type, static member)
        relative = '/'.join(parts[:size]) + '.java'
        candidates += [posixpath.join(root, relative) if root else relative for root in roots]
    return candidates


def resolve_import(importer, spec, language, exists, context=None):
    """Application-relative path a specifier points at, or None when it is a package or not found.

    JavaScript resolves relative specifiers (`./x`, `../x`) and, with a `context`, `paths`/`baseUrl`
    aliases of the nearest tsconfig/jsconfig, trying the extension list and `index.*`, and a `.js`
    specifier against `.ts`/`.tsx` sources. Python resolves relative imports and first-party
    absolute modules found under the root, `src/` or the importer's own folder. Java maps a
    package path to `<source root>/a/b/C.java` under the importer's root (`src/main/java` and
    `src/test/java` are siblings) and roots the `context` learned. `exists` is the caller's file
    set, so nothing here touches the file system.
    """
    base = posixpath.dirname(importer)
    if language == 'python':
        module, _, name = spec.partition(':')
        dots = len(module) - len(module.lstrip('.'))
        tail = module[dots:].replace('.', '/')
        if dots:
            folder = base
            for _ in range(dots - 1):
                folder = posixpath.dirname(folder)
            roots = [_within(posixpath.join(folder, tail))]
        else:
            roots = [tail, posixpath.join('src', tail), posixpath.join(base, tail)]
        candidates = []
        for root in roots:
            if root is None:
                continue
            if name:  # `from pkg import mod` names a submodule before a member of pkg itself
                candidates += [posixpath.join(root, name + '.py'), posixpath.join(root, name, '__init__.py')]
            if root:
                candidates += [root + '.py', posixpath.join(root, '__init__.py')]
        return _first_existing(candidates, exists)
    if language == 'java':
        return _first_existing(_java_candidates(importer, spec, context), exists)
    if spec.startswith(('./', '../')) or spec in ('.', '..'):
        return _first_existing(_js_candidates(_within(posixpath.join(base, spec))), exists)
    if context is None:
        return None
    for target in context.js_targets(importer, spec):
        found = _first_existing(_js_candidates(target), exists)
        if found:
            return found
    return None


def _test_names(test):
    return {test['name'], test.get('title', test['name'])} | ({test['displayName']} if test.get('displayName') else set())


def unit_presence(units, scan):
    """State of each declared unit in the scanned text: found, missing or not_checked.

    A `test` unit is found by the full ` > ` name, the test's own title or a JUnit display name.
    A `symbol` unit is found by name or `locator`, a Java one also by `package.Name`. A member is
    found as `Owner.member` (`Outer.Inner.member` or `Inner.member` in a nested type, with the
    package in front for Java), and by its bare name when it is a method, constructor, field or key
    declared directly in a top-level owner (not in Python); a nested type needs its owner (`Outer.Inner`).
    A `text_scan` result (SQL, CSS, config, shell) compares names in `unit_key` form: SQL case-insensitively
    and with a `CREATE TABLE …` locator read as its object name; its `test` units are not checked.
    """
    result = []
    language = scan.get('language') if scan else None
    key = (lambda value: value) if language in CODE_LANGUAGES or language is None else \
        (lambda value: unit_key(language, value))
    package = f"{scan['package']}." if scan and scan.get('package') else None
    top = {s['name'] for s in scan['symbols']} if scan else set()
    if package:
        top |= {package + name for name in list(top)}
    members = scan.get('members', []) if scan else []
    symbols = top | {m['name'] for m in members} | {package + m['name'] for m in members if package}
    for member in members:
        path = member['name'].split('.')
        symbols |= {'.'.join(path[index:]) for index in range(1, len(path) - 1)}
        # Not in Python: a module's top-level functions share the namespace, and `save` must not be
        # found by `Repo.save` after the function `save` is removed. Python members need `Owner.member`.
        if member['topLevel'] and member['form'] not in _JAVA_CANDIDATE_FORMS and language != 'python':
            symbols.add(member['member'])
    symbols = {key(name) for name in symbols}
    tests = set().union(*(_test_names(t) for t in scan['tests'])) if scan and scan['tests'] else set()
    for unit in units:
        entry = {'unitId': unit['id'], 'kind': unit['kind'], 'name': unit['name']}
        # A text scan (SQL, CSS, config, shell) reads no tests: a `test` unit there is not checked, not missing.
        if scan is None or unit['kind'] not in CHECKED_KINDS or unit['kind'] == 'test' and language not in CODE_LANGUAGES:
            entry['state'] = 'not_checked'
        elif unit['kind'] == 'test':
            entry['state'] = 'found' if unit['name'] in tests or unit['name'] in top else 'missing'
        else:
            entry['state'] = 'found' if key(unit['name']) in symbols or key(unit.get('locator')) in symbols else 'missing'
        result.append(entry)
    return result


def undeclared_units(units, scan):
    """Exported symbols and test cases in the text that no declared unit names, as unit candidates.

    Test container classes (`TestX`, `XTests`, `XTestCase`) are not candidates: their methods are.
    Re-exported names are not candidates either: the file that defines them is their home. A test
    candidate keeps its own `title` when its name carries a `describe` path. A `text_scan` result
    (SQL, CSS, config, shell) has no candidates: those names are declared only when a binding needs one.
    """
    if scan is None or scan.get('language') not in CODE_LANGUAGES:
        return []
    declared = {(u['kind'], u['name']) for u in units}
    located = {u.get('locator') for u in units if u.get('locator')}
    candidates = []
    for test in scan['tests']:
        if not any(('test', name) in declared for name in _test_names(test)):
            candidate = {'kind': 'test', 'name': test['name'], 'line': test['line']}
            if test.get('title', test['name']) != test['name']:
                candidate['title'] = test['title']
            candidates.append(candidate)
    test_names = {t['name'] for t in scan['tests']}
    forms = _JAVA_CANDIDATE_FORMS if scan.get('language') == 'java' else _CANDIDATE_FORMS
    candidates += [{'kind': 'symbol', 'name': s['name'], 'line': s['line'], 'form': s['form']} for s in scan['symbols']
                   if s['exported'] and s['form'] in forms
                   and not (s['form'] == 'class' and _TEST_CONTAINER.match(s['name']))
                   and ('symbol', s['name']) not in declared and s['name'] not in located and s['name'] not in test_names]
    return sorted(candidates, key=lambda c: (c['line'], c['kind'], c['name']))
