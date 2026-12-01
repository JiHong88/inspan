"""Readable JSON-schema error lines: the rule in words with its limit, and a short copy of the failing value.

jsonschema's own messages print the whole failing value (a list of 100 sourceRefs) and the raw pattern with its
`(?![\\s\\S])` full-match guard. `describe` keeps the leading words those messages start with (`'x' does not
match`, `is too long`) so existing readers still match, and adds what the rule asks for.
"""
import re

SHOWN = 80  # characters of a failing value echoed in a message
FULL_MATCH = r'(?![\s\S])'
# Character classes the bundled schemas use, as (one, several).
CLASSES = {
    'A-Za-z0-9_-': ('letter, digit, _ or -', 'letters, digits, _ or -'),
    'A-Za-z0-9': ('letter or digit', 'letters or digits'),
    'A-Za-z': ('letter', 'letters'),
    'a-z': ('lowercase letter', 'lowercase letters'),
    'a-f0-9': ('lowercase hex digit', 'lowercase hex digits'),
    '0-9a-f': ('lowercase hex digit', 'lowercase hex digits'),
    '0-9': ('digit', 'digits'),
}
TOKEN = re.compile(r'\[([^\]]+)\](?:\{(\d+)(?:(,)(\d*))?\}|([*+?]))?|\\(.)|([A-Za-z0-9_:/.-])')


def short(value):
    """repr of a value, cut to SHOWN characters; a long list is named by its length."""
    if isinstance(value, list) and len(repr(value)) > SHOWN:
        return f'[{len(value)} items]'
    text = repr(value)
    return text if len(text) <= SHOWN else text[:SHOWN - 3] + '...'


def _amount(names, low, comma, high, sign):
    one, several = names
    if sign == '*':
        return f'any number of {several}'
    if sign == '+':
        return f'one or more {several}'
    if sign == '?':
        return f'an optional {one}'
    if low is None:
        return f'one {one}'
    if comma and high:
        return f'{low}-{high} {several}'
    if comma:
        return f'{low} or more {several}'
    return f'one {one}' if low == '1' else f'{low} {several}'


def _sequence(text):
    """Words for one alternative made of literal text and known character classes; None when it is anything else."""
    phrases, literal, index = [], '', 0
    while index < len(text):
        match = TOKEN.match(text, index)
        if not match:
            return None
        cls, low, comma, high, sign, escaped, plain = match.groups()
        if cls is not None:
            if cls not in CLASSES:
                return None
            if literal:
                phrases.append(literal)
                literal = ''
            phrases.append(_amount(CLASSES[cls], low, comma, high, sign))
        else:
            literal += escaped if escaped is not None else plain
        index = match.end()
    if literal:
        phrases.append(literal)
    if not phrases:
        return None
    return phrases[0] if len(phrases) == 1 else f"{phrases[0]} followed by {', then '.join(phrases[1:])}"


def pattern_words(pattern):
    """What a bundled ID-style pattern asks for, in words (`op_ followed by 3-64 letters, digits, _ or -`)."""
    if pattern == r'\S':
        return 'some text that is not only whitespace'
    if not pattern.startswith('^') or not pattern.endswith(FULL_MATCH):
        return None
    body = pattern[1:-len(FULL_MATCH)]
    if body.startswith('(?:') and body.endswith(')'):
        alternatives = body[3:-1].split('|')
        if any('(' in part or ')' in part for part in alternatives):
            return None
    elif '|' in body or '(' in body:
        return None
    else:
        alternatives = [body]
    words = [_sequence(part) for part in alternatives]
    return None if None in words else '; or '.join(words)


def describe(error):
    """One readable line for a jsonschema ValidationError (without its path; callers print the path)."""
    kind, limit, value = error.validator, error.validator_value, error.instance
    if kind == 'pattern' and isinstance(value, str) and isinstance(limit, str):
        shown = limit[:-len(FULL_MATCH)] if limit.endswith(FULL_MATCH) else limit
        words = pattern_words(limit)
        return f'{short(value)} does not match {shown!r}' + (f': needs {words}' if words else '')
    if kind in ('maxItems', 'minItems') and isinstance(value, list):
        if kind == 'maxItems':
            return f'the list of {len(value)} items is too long: at most {limit} allowed'
        return f'the list of {len(value)} items is too short: at least {limit} needed'
    if kind in ('maxLength', 'minLength') and isinstance(value, str):
        if kind == 'maxLength':
            return f'{short(value)} is too long: {len(value)} characters, at most {limit} allowed'
        return f'{short(value)} is too short: {len(value)} characters, at least {limit} needed'
    message = error.message
    text = repr(value)
    if len(text) > SHOWN and message.startswith(text):
        return short(value) + message[len(text):]
    return message
