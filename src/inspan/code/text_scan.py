"""Declared-unit scan of non-code text: SQL DDL, CSS/SCSS/Less, config keys and shell scripts.

The companion of `source_scan` for files that hold design-relevant names but no exports: tables in a
schema file, design tokens in a stylesheet, keys in a config file, functions in a script. It only
answers "does a declared `symbol` unit still appear as a definition in this file". These names are
never unit candidates or inventory facts: a config file or stylesheet has too many names for a
listing to help, so the host AI declares the few a binding needs.

Names (the `symbol` unit naming convention, no new unit kind):

- SQL: the object name of `CREATE TABLE|VIEW|INDEX|FUNCTION|PROCEDURE|TRIGGER|SEQUENCE|TYPE|SCHEMA`
  without quotes (`inventory`, `shop.inventory`), matched case-insensitively. A locator written as the
  statement head (``CREATE TABLE `inventory` ``) names the same object.
- CSS: custom properties (`--color-primary`), class and id selectors (`.btn-primary`, `#app`), SCSS
  placeholders (`%card`) and variables (`$primary`), Less variables (`@primary`), `@keyframes`,
  `@mixin` and `@function` names.
- Config (JSON, YAML, TOML, `.properties`, `.env.example`): dotted key paths (`build.production.channel`)
  and every prefix of one. Keys inside arrays are not read. Values are never read or returned.
- Shell: function names and exported variable names (`export NAME=…`, `declare -x NAME`).

Comments and strings are blanked before names are read (heredoc bodies in shell, quoted values in
config), so a name inside them is not a definition. Every pass is linear in the file size. A real
`.env` file is never read: only `.env.example`, `.env.sample`, `.env.template` and `.env.dist`.
"""
from bisect import bisect_right
import posixpath
import re

TEXT_LANGUAGES = {'.sql': 'sql', '.css': 'css', '.scss': 'scss', '.less': 'less',
                  '.json': 'json', '.jsonc': 'json', '.json5': 'json', '.yaml': 'yaml', '.yml': 'yaml', '.toml': 'toml',
                  '.properties': 'properties', '.sh': 'shell', '.bash': 'shell', '.zsh': 'shell', '.ksh': 'shell'}
_DOTENV = re.compile(r'(?:^|\.)env\.(?:example|sample|template|dist)$')


def text_language_of(path):
    """The text scan language of a path, or None. A real `.env` (or `.env.local`…) is None and is never read."""
    name = posixpath.basename(path).lower()
    if _DOTENV.search(name):
        return 'dotenv'
    return TEXT_LANGUAGES.get(posixpath.splitext(name)[1])


class _Lines:
    def __init__(self, text):
        self.starts = [m.end() for m in re.finditer('\n', text)]

    def __call__(self, position):
        return bisect_right(self.starts, position) + 1


def _pad(text):
    return re.sub(r'[^\n]', ' ', text)


def _blank_tokens(text, tokens):
    """Comments and strings become spaces; line breaks are kept, so offsets and line numbers stay."""
    return tokens.sub(lambda m: _pad(m.group()), text)


def _add(found, name, form, line, exported=False):
    if name and name not in found:
        found[name] = {'name': name, 'form': form, 'line': line, 'exported': exported}


# --- SQL -------------------------------------------------------------------------------------------------

# Quoted identifiers are kept (they are names); comments, string literals and dollar-quoted bodies are blanked.
# A MySQL `DELIMITER $$` line is blanked (it is a client command, not a quote). A MySQL version comment
# `/*!50001 … */` is code: only its markers are blanked. A dollar quote starts where an identifier cannot
# continue, so `END$$` and `a$b$c` are not quotes (PostgreSQL reads `$` inside a name as part of it).
_SQL_TOKENS = re.compile(r'`[^`\n]*`?|"(?:""|[^"\n])*"?|\[[^\]\n]*\]?'
                         r"|'(?:''|\\.|[^'\\])*(?:'|\\?\Z)"
                         r'|(?m:^)[ \t]*(?i:DELIMITER)[ \t]+[^\n]*'
                         r'|/\*![0-9]*|\*/'
                         r'|--[^\n]*|(?<![^\s;])#[^\n]*|/\*(?:[^*]|\*(?!/))*(?:\*/|\Z)'
                         r'|(?<![\w$])\$(?:[^\W\d]\w*)?\$', re.DOTALL)
_SQL_IDENT = r'(?:`[^`\n]+`|"[^"\n]+"|\[[^\]\n]+\]|[^\W\d][\w$#@]*)'
_SQL_NAME = rf'{_SQL_IDENT}(?:\s*\.\s*{_SQL_IDENT}){{0,2}}'
_SQL_CREATE = re.compile(
    r'(?<![\w$.])CREATE\s+(?:OR\s+(?:REPLACE|ALTER)\s+)?'
    r'(?:(?:DEFINER\s*=\s*\S+|ALGORITHM\s*=\s*\w+|SQL\s+SECURITY\s+\w+)\s+)*(?:(?:GLOBAL|LOCAL)\s+)?(?:(?:TEMP|TEMPORARY|UNLOGGED|VOLATILE)\s+)?'
    r'(?:(?:UNIQUE|FULLTEXT|SPATIAL|BITMAP)\s+)?(?:(?:NON)?CLUSTERED\s+)?(?:(?:MATERIALIZED|RECURSIVE|CONSTRAINT)\s+)?'
    r'(TABLE|VIEW|INDEX|FUNCTION|PROCEDURE|PROC|TRIGGER|SEQUENCE|TYPE|SCHEMA|DATABASE)\s+(?:CONCURRENTLY\s+)?'
    rf'(?:IF\s+NOT\s+EXISTS\s+)?(?!ON\b)({_SQL_NAME})', re.IGNORECASE)
_SQL_IDENT_PART = re.compile(_SQL_IDENT)


def _sql_parts(name):
    return [p.group()[1:-1] if p.group()[0] in '`"[' else p.group() for p in _SQL_IDENT_PART.finditer(name)]


_SQL_DELIMITER = re.compile(r'^[ \t]*DELIMITER[ \t]+\S', re.IGNORECASE | re.MULTILINE)


def _sql_body(text):
    """Blank comments, string literals and `$tag$ … $tag$` bodies; quoted identifiers stay.

    A script with a `DELIMITER` line is MySQL, which has no dollar quotes: `END $$` there is a delimiter.
    """
    out, pos, mysql = [], 0, bool(_SQL_DELIMITER.search(text))
    while True:
        match = _SQL_TOKENS.search(text, pos)
        if not match:
            break
        token = match.group()
        out.append(text[pos:match.start()])
        end = match.end()
        if token[0] == '$' and mysql:
            out.append(token)
            pos = end
            continue
        if token[0] == '$':
            close = text.find(token, end)
            end = len(text) if close < 0 else close + len(token)
        out.append(token if token[0] in '`"[' else _pad(text[match.start():end]))
        pos = end
    out.append(text[pos:])
    return ''.join(out)


def _scan_sql(text):
    code = _sql_body(text)
    line = _Lines(code)
    symbols = {}
    for match in _SQL_CREATE.finditer(code):
        parts = _sql_parts(match.group(2))
        form = 'procedure' if match.group(1).lower() == 'proc' else match.group(1).lower()
        for start in range(len(parts)):
            _add(symbols, '.'.join(parts[start:]), form, line(match.start()))
    return symbols


# --- CSS / SCSS / Less -----------------------------------------------------------------------------------

_CSS_TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\\?\Z)|\'(?:\\.|[^\'\\\n])*(?:\'|(?=\n)|\\?\Z)'
                         r'|/\*(?:[^*]|\*(?!/))*(?:\*/|\Z)', re.DOTALL)
_CSS_LINE_COMMENT = re.compile(r'(?<![:(\w/\\])//[^\n]*')  # SCSS/Less only; `url(//cdn…)` and `http://` are not comments
_CSS_INTERPOLATION = re.compile(r'[#@]\{[^{}\n]*\}')
_CSS_URL = re.compile(r'url\(\s*[^)\s"\'][^)]*\)', re.IGNORECASE)
_CSS_NAME = r'-?(?:[^\W\d]|_|\\.)(?:[\w-]|\\.)*|--(?:[\w-]|\\.)*'
_CSS_SELECTOR = re.compile(rf'(?<!\\)([.#%])({_CSS_NAME})')
_CSS_AT_NAME = re.compile(r'@(?:-[a-z]+-)?(keyframes|mixin|function|property)\s+(--[\w-]+|-?[^\W\d][\w-]*)', re.IGNORECASE)
_CSS_DECLARATION = re.compile(r'\s*(--[\w-]+|\$[\w-]+|@[\w-]+)\s*:')
_CSS_SELECTOR_FORMS = {'.': 'class', '#': 'id', '%': 'placeholder'}


def _scan_css(text, language):
    code = _blank_tokens(text, _CSS_TOKENS)
    if language != 'css':
        code = _CSS_LINE_COMMENT.sub(lambda m: _pad(m.group()), code)
    code = _CSS_INTERPOLATION.sub(lambda m: '\0' * len(m.group()), code)  # a name cut by `#{…}` is not a name
    code = _CSS_URL.sub(lambda m: _pad(m.group()), code)
    line = _Lines(code)
    symbols, start = {}, 0
    for mark in re.finditer(r'[{};]', code):
        segment = code[start:mark.start()]
        at = start + len(segment) - len(segment.lstrip())
        head = segment.strip()
        if mark.group() == '{' and head.startswith('@'):
            named = _CSS_AT_NAME.match(head)
            if named:
                keyword = named.group(1).lower()
                _add(symbols, named.group(2), 'custom-property' if keyword == 'property' else keyword, line(at))
        elif mark.group() == '{':
            for selector in _CSS_SELECTOR.finditer(code, at, mark.start()):
                if code[selector.end():selector.end() + 1] == '\0':
                    continue
                _add(symbols, selector.group(1) + selector.group(2), _CSS_SELECTOR_FORMS[selector.group(1)],
                     line(selector.start()))
        else:
            declared = _CSS_DECLARATION.match(code, start, mark.start())
            name = declared.group(1) if declared else ''
            if name.startswith('--') or (name[:1] == '$' and language != 'css') or (name[:1] == '@' and language == 'less'):
                _add(symbols, name, 'custom-property' if name.startswith('--') else 'variable', line(declared.start(1)))
        start = mark.end()
    return symbols


# --- Config keys -----------------------------------------------------------------------------------------

_JSON_TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\\?\Z)|\'(?:\\.|[^\'\\\n])*(?:\'|(?=\n)|\\?\Z)|//[^\n]*'
                          r'|/\*(?:[^*]|\*(?!/))*(?:\*/|\Z)|[{}\[\]:,]|[\w$]+', re.DOTALL)
_JSON_ESCAPE = re.compile(r'\\(u[0-9a-fA-F]{4}|.)', re.DOTALL)


def _json_unescape(raw):
    def one(match):
        code = match.group(1)
        if code[0] == 'u' and len(code) == 5:
            return chr(int(code[1:], 16))
        return {'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f'}.get(code, code)
    return _JSON_ESCAPE.sub(one, raw)


_CONFIG_DEPTH = 32  # deepest key path read, so nesting costs a fixed amount per key and the scan stays linear


def _config_key(symbols, path, line, split=False):
    """A key path joined with dots and each of its prefixes; with `split`, a flat key is cut at its dots
    (`spring.datasource.url` → `spring`, `spring.datasource`, …). A nested key with a dot in it stays one step."""
    parts = '.'.join(path).split('.') if split else path
    if len(parts) > _CONFIG_DEPTH:
        return
    for end in range(1, len(parts) + 1):
        _add(symbols, '.'.join(parts[:end]), 'key', line)


def _scan_json(text):
    """Object keys outside arrays, read token by token (comments, trailing commas and JSON5 bare keys allowed)."""
    line = _Lines(text)
    symbols, stack, key, candidate = {}, [], None, None  # stack: (kind, key path or None) per open container
    for token in _JSON_TOKENS.finditer(text):
        value = token.group()
        if value.startswith(('//', '/*')):
            continue
        if value == ':':
            if candidate is not None:
                key = candidate[0]
                _config_key(symbols, stack[-1][1] + [key], line(candidate[1]))
            candidate = None
            continue
        candidate = None
        if value in ('{', '['):
            parent = stack[-1] if stack else None
            if value == '[':
                path = None
            elif parent is None:
                path = []
            else:
                path = parent[1] + [key] if parent[0] == 'object' and parent[1] is not None and key is not None \
                    and len(parent[1]) < _CONFIG_DEPTH - 1 else None
            stack.append(('object' if value == '{' else 'array', path))
            key = None
        elif value in ('}', ']', ','):
            if value != ',' and stack:
                stack.pop()
            key = None
        elif stack and stack[-1][0] == 'object' and stack[-1][1] is not None:
            candidate = (_json_unescape(value[1:-1]) if value[0] in '"\'' else value, token.start())
    return symbols


_YAML_QUOTED_KEY = re.compile(r'''"((?:\\.|[^"\\\n])*)"[ \t]*:(?=[ \t]|$)|'((?:''|[^'\n])*)'[ \t]*:(?=[ \t]|$)''')
_YAML_PLAIN_START = re.compile(r'''[^\s#'"?:,\[\]{}&*!|>%@`-]|-[^\s]''')
_YAML_COLON = re.compile(r':(?=[ \t]|$)')
_YAML_BLOCK_SCALAR = re.compile(r'[ \t]*[|>][-+0-9]*[ \t]*(?:#.*)?$')
_YAML_BLOCK_END = re.compile(r'[|>][-+0-9]*[ \t]*(?:#.*)?$')  # unanchored search: no leading space run to rescan


def _yaml_key(stripped):
    """(name, end) of a block-mapping key at the start of a line, or None.

    A plain key ends at its first `:` followed by a blank or the line end; one search finds it, so a long
    run of spaces is read once (a lazy regex would rescan it from every position).
    """
    quoted = _YAML_QUOTED_KEY.match(stripped)
    if quoted:
        name = quoted.group(1) if quoted.group(1) is not None else quoted.group(2).replace("''", "'")
        return name, quoted.end()
    start = _YAML_PLAIN_START.match(stripped)
    colon = _YAML_COLON.search(stripped, start.end()) if start else None
    return (stripped[:colon.start()].strip(), colon.end()) if colon else None


def _scan_yaml(text):
    """Block-mapping keys by indentation; sequences, flow collections and block scalars are not read into."""
    symbols, stack, scalar_indent, sequences = {}, [], None, 0  # stack: (indent, key or None for a sequence item)
    for number, raw in enumerate(text.split('\n'), 1):
        stripped = raw.lstrip(' ')
        indent = len(raw) - len(stripped)
        if scalar_indent is not None:
            if not stripped.strip() or indent > scalar_indent:
                continue
            scalar_indent = None
        if not stripped.strip() or stripped.startswith('#'):
            continue
        if indent == 0 and (stripped.startswith(('---', '...')) or stripped.startswith('%')):
            stack, sequences = [], 0
            continue
        while stack and stack[-1][0] >= indent:
            sequences -= stack.pop()[1] is None
        if stripped.startswith('-') and (len(stripped) == 1 or stripped[1] in ' \t'):
            stack.append((indent, None))
            sequences += 1
            if _YAML_BLOCK_END.search(stripped):
                scalar_indent = indent
            continue
        key = _yaml_key(stripped) if not sequences and len(stack) < _CONFIG_DEPTH else None
        if not key:
            continue
        name, end = key
        if name == '<<':
            continue
        path = [k for _, k in stack] + [name]
        _config_key(symbols, path, number)
        stack.append((indent, name))
        if _YAML_BLOCK_SCALAR.match(stripped, end):
            scalar_indent = indent
    return symbols


_TOML_TOKENS = re.compile(r'"""(?:\\.|[^\\])*?(?:"""|\\?\Z)|\'\'\'[\s\S]*?(?:\'\'\'|\Z)'
                          r'|"(?:\\.|[^"\\\n])*(?:"|(?=\n)|\\?\Z)|\'[^\'\n]*(?:\'|(?=\n)|\Z)|#[^\n]*', re.DOTALL)
_TOML_PART = r'(?:[A-Za-z0-9_-]+|"(?:\\.|[^"\\\n])*"|\'[^\'\n]*\')'
_TOML_KEYS = rf'{_TOML_PART}(?:[ \t]*\.[ \t]*{_TOML_PART})*'
_TOML_TABLE = re.compile(rf'^[ \t]*(\[\[?)[ \t]*({_TOML_KEYS})[ \t]*\]\]?', re.MULTILINE)
_TOML_PAIR = re.compile(rf'^[ \t]*({_TOML_KEYS})[ \t]*=', re.MULTILINE)
_TOML_PART_RE = re.compile(_TOML_PART)


def _toml_path(keys):
    return [p[1:-1] if p[0] in '"\'' else p for p in _TOML_PART_RE.findall(keys)]


def _scan_toml(text):
    """Tables and keys (dotted keys included); keys under an array of tables (`[[bin]]`) are not read."""
    code = _TOML_TOKENS.sub(lambda m: m.group() if m.group().startswith(('"', "'")) and '\n' not in m.group()
                            else _pad(m.group()), text)
    line = _Lines(code)
    marks = sorted([(m.start(), 'table', m) for m in _TOML_TABLE.finditer(code)]
                   + [(m.start(), 'pair', m) for m in _TOML_PAIR.finditer(code)], key=lambda item: item[0])
    symbols, table = {}, []
    for at, kind, match in marks:
        if kind == 'table':
            path = _toml_path(match.group(2))
            _config_key(symbols, path, line(at))
            table = None if match.group(1) == '[[' else path
        elif table is not None:
            _config_key(symbols, table + _toml_path(match.group(1)), line(at))
    return symbols


_PROPERTIES_KEY = re.compile(r'[ \t\f]*((?:\\.|[^\s=:\\])+)')


def _scan_properties(text):
    symbols, continued = {}, False
    for number, raw in enumerate(text.split('\n'), 1):
        stripped = raw.lstrip(' \t\f')
        comment = not stripped or stripped[0] in '#!'
        was_continued, continued = continued, not comment and (len(raw) - len(raw.rstrip('\\'))) % 2 == 1
        if was_continued or comment:
            continue
        key = _PROPERTIES_KEY.match(raw)
        if key:
            _config_key(symbols, [re.sub(r'\\(.)', r'\1', key.group(1))], number, split=True)
    return symbols


_DOTENV_KEY = re.compile(r'^[ \t]*(?:export[ \t]+)?([A-Za-z_][\w.-]*)[ \t]*=', re.MULTILINE)


def _scan_dotenv(text):
    line = _Lines(text)
    symbols = {}
    for match in _DOTENV_KEY.finditer(text):
        _config_key(symbols, [match.group(1)], line(match.start()), split=True)
    return symbols


# --- Shell -----------------------------------------------------------------------------------------------

_SH_TOKENS = re.compile(r"\$'(?:\\.|[^'\\])*(?:'|\\?\Z)|'[^']*(?:'|\Z)|\"(?:\\.|[^\"\\])*(?:\"|\\?\Z)|(?<![^\s;&|(])#[^\n]*"
                        r"|(?<!<)<<-?[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([A-Za-z_][\w.-]*))", re.DOTALL)
_SH_NAME = r'[A-Za-z_][\w:.-]*'
_SH_FUNCTION = re.compile(rf'^[ \t]*(?:function[ \t]+({_SH_NAME})(?:[ \t]*\([ \t]*\))?|({_SH_NAME})[ \t]*\([ \t]*\))\s*[{{(]',
                          re.MULTILINE)
_SH_EXPORT = re.compile(r'^[ \t]*(?:export|declare|typeset|local|readonly)((?:[ \t]+[-+][A-Za-z]+)*)[ \t]+([^\n;&|]*)', re.MULTILINE)
_SH_EXPORT_ITEM = re.compile(r'([A-Za-z_]\w*)(?:\+?=\S*)?(?:[ \t]+|$)')


def _shell_body(text):
    """Blank comments, quoted text and heredoc bodies (the heredoc's opening line included)."""
    out, pos = [], 0
    while True:
        match = _SH_TOKENS.search(text, pos)
        if not match:
            break
        out.append(text[pos:match.start()])
        delimiter = match.group(1) or match.group(2) or match.group(3)
        if delimiter:
            dash = match.group().lstrip('<')[:1] == '-'
            indent = r'[ \t]*' if dash else ''
            close = re.compile(rf'^{indent}{re.escape(delimiter)}[ \t]*$', re.MULTILINE)
            body = text.find('\n', match.end())
            found = close.search(text, body + 1) if body >= 0 else None
            end = found.end() if found else len(text)
        else:
            end = match.end()
        out.append(_pad(text[match.start():end]))
        pos = end
    out.append(text[pos:])
    return ''.join(out)


def _scan_shell(text):
    code = _shell_body(text)
    line = _Lines(code)
    symbols = {}
    for match in _SH_FUNCTION.finditer(code):
        _add(symbols, match.group(1) or match.group(2), 'function', line(match.start()))
    for match in _SH_EXPORT.finditer(code):
        keyword = code[match.start():match.start(1)].strip()
        options = match.group(1).replace(' ', '').replace('\t', '')
        exported = keyword == 'export' and not re.search(r'-[A-Za-z]*[fn]', options) \
            or keyword in ('declare', 'typeset') and re.search(r'-[A-Za-z]*x', options)
        if not exported:
            continue
        pos = match.start(2)
        while pos < match.end(2):
            item = _SH_EXPORT_ITEM.match(code, pos, match.end(2))
            if not item:
                break
            _add(symbols, item.group(1), 'export', line(item.start()), True)
            pos = item.end()
    return symbols


# --- comments only (rule checks) -------------------------------------------------------------------------

# Strings first, so a comment marker inside one is kept; only the comment tokens are blanked (rule_check `ignore`).
_SCSS_COMMENT_TOKENS = re.compile(_CSS_TOKENS.pattern + r'|(?<![:(\w/\\])//[^\n]*', re.DOTALL)
_SQL_COMMENT_TOKENS = re.compile(r"'(?:''|\\.|[^'\\])*(?:'|\\?\Z)|\"(?:\"\"|[^\"\n])*\"?|`[^`\n]*`?"
                                 r'|--[^\n]*|(?<![^\s;])#[^\n]*|/\*(?!!)(?:[^*]|\*(?!/))*(?:\*/|\Z)', re.DOTALL)
_SH_COMMENT_TOKENS = re.compile(r"\$'(?:\\.|[^'\\])*(?:'|\\?\Z)|'[^']*(?:'|\Z)|\"(?:\\.|[^\"\\])*(?:\"|\\?\Z)"
                                r'|(?<![^\s;&|(])#[^\n]*', re.DOTALL)
_COMMENT_TOKENS = {'css': _CSS_TOKENS, 'scss': _SCSS_COMMENT_TOKENS, 'less': _SCSS_COMMENT_TOKENS,
                   'sql': _SQL_COMMENT_TOKENS, 'shell': _SH_COMMENT_TOKENS}


def blank_text_comments(path, text):
    """`text` with its comments blanked to spaces (line breaks kept, strings kept) for a CSS, SCSS, Less, SQL or shell
    file, or None for another language. A shell heredoc body is read as code."""
    language = text_language_of(path)
    tokens = _COMMENT_TOKENS.get(language)
    if tokens is None:
        return None
    return tokens.sub(lambda m: m.group() if m.group()[0] in '\'"`$' else _pad(m.group()), text)


_READERS = {'sql': _scan_sql, 'json': _scan_json, 'yaml': _scan_yaml, 'toml': _scan_toml,
            'properties': _scan_properties, 'dotenv': _scan_dotenv, 'shell': _scan_shell}


def scan_text(path, data):
    """Definitions of one non-code file as a `scan_source`-shaped result, or None for another extension.

    `symbols` hold `{name, form, line, exported}` (no values); `tests`, `imports` and `members` are empty.
    """
    language = text_language_of(path)
    if language is None:
        return None
    text = data.decode('utf-8-sig', errors='replace').replace('\r\n', '\n')
    if language in ('css', 'scss', 'less'):
        symbols = _scan_css(text, language)
    else:
        symbols = _READERS[language](text)
    return {'language': language, 'symbols': sorted(symbols.values(), key=lambda s: (s['line'], s['name'])),
            'tests': [], 'imports': [], 'members': []}


def unit_key(language, value):
    """The form in which a declared name, a locator or a scanned name is compared for `language`.

    SQL compares unquoted, lower-cased names, and reads a `CREATE …` statement head as its object
    name; shell drops a leading `$` and a trailing `()`. Other languages compare the text as written.
    """
    if value is None:
        return None
    if language == 'sql':
        text = value.strip()
        head = _SQL_CREATE.match(text)
        if head and not text[head.end():].strip(' \t\n(;'):
            text = head.group(2)
        if re.fullmatch(_SQL_NAME, text):
            text = '.'.join(_sql_parts(text))
        return text.lower()
    if language == 'shell':
        return re.sub(r'\(\s*\)$', '', value.strip()).lstrip('$')
    return value
