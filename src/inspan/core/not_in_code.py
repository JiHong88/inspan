"""Identifiers a Node states that the code no longer has, kept on purpose: `content.x-notInCode`.

Design lag (code/design_lag) flags a Node when an identifier it states was in the code at an anchor commit and
live code no longer has it. The Node clears it by being revised, by the term coming back into live code, or by
saying the design still holds without it, one entry per term in the reserved annotation key `x-notInCode`:

    [{"term": "manager_id", "why": "the assignee is still one manager; the column moved into work_order_assignee"}]

`why` says what still holds in the design, and why the code no longer names it. It is written by Proposal only, so
it carries a Node revision, history and the approval policy. The key starts with `x-`: an edit of it alone
propagates no impact (impact_paths: annotation_only).

Here: the vocabulary of a Node (`vocabulary`: the identifier-shaped words design lag compares with code, so Core
and code/ read the same words), the entry shape, the write check a Proposal must pass (`write_errors`), and the
lenient read of a stored value (`read_acks`: a broken entry is malformed, never dropped, and acknowledges
nothing).
"""
import re

from jsonschema import Draft202012Validator

from .schema_messages import describe

FIELD = 'x-notInCode'
CODE_VALUES = 'x-codeValues'  # {design name: code spelling}; its values are code names and count as vocabulary
MAX_ENTRIES = 50
MAX_WHY = 500
# Identifier-shaped words a reader expects to find in code: UPPER_SNAKE, ALLCAPS of four letters or more,
# snake_case, camelCase. A word glued to a hyphen (RULE-C3, D-24), a slash (paths) or `{` is not one; `table.column`
# gives both parts.
IDENT = re.compile(r'(?<![A-Za-z0-9_\-/{])([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[A-Z]{4,}|[a-z][a-z0-9]*(?:_[a-z0-9]+)+'
                   r'|[a-z]+(?:[A-Z][a-z0-9]+)+)(?![A-Za-z0-9_\-])')
CODE_WORD = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
_FULL = r'(?![\s\S])'
ENTRY_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2020-12/schema',
    'type': 'object',
    'additionalProperties': False,
    'required': ['term', 'why'],
    'properties': {
        'term': {'type': 'string', 'maxLength': 200, 'pattern': '^[A-Za-z_][A-Za-z0-9_]*' + _FULL},
        'now': {'type': 'string', 'maxLength': 200, 'pattern': '^[A-Za-z_][A-Za-z0-9_]*' + _FULL},
        'why': {'type': 'string', 'minLength': 1, 'maxLength': MAX_WHY, 'pattern': r'\S'},
    },
}
EXAMPLE = {'term': 'manager_id', 'why': 'one manager is still assigned per work order; the column moved to '
                                        'work_order_assignee.assignee_ref', 'now': 'assignee_ref'}
# Words that say nothing about why the design still holds.
EMPTY_WHYS = frozenset({'todo', 'tbd', 'n/a', 'na', 'none', 'why', 'ok', 'kept', 'keep', 'same', 'fine', 'as designed',
                        'still valid', 'unchanged', 'no change', '-', '.'})
_VALIDATOR = Draft202012Validator(ENTRY_SCHEMA)


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if not (isinstance(key, str) and key.startswith('x-')):
                yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def vocabulary(node):
    """The identifier-shaped words (IDENT) of a Node's title, summary and content, x-* annotations left out, plus
    every code name `content.x-codeValues` holds."""
    words = set()
    for text in _strings([node.get('title'), node.get('summary'), node.get('content')]):
        words.update(IDENT.findall(text))
    content = node.get('content')
    if isinstance(content, dict):
        for text in _strings([content.get(CODE_VALUES)]):
            text = text.strip()
            words.update([text] if CODE_WORD.fullmatch(text) else IDENT.findall(text))
    return words


def reserved_annotation():
    """What `inspan content-schemas --node|--type` says of the reserved key: its entry schema and an example."""
    return {FIELD: {'schema': {'type': 'array', 'maxItems': MAX_ENTRIES, 'items': ENTRY_SCHEMA},
                    'example': [EXAMPLE],
                    'note': 'One entry per identifier the Node states that the code dropped (design lag, open-items '
                            'lag) while the design still holds: term is a word the Node states, why says what still '
                            'holds and why the code no longer names it (one why per term). Written by Proposal only; '
                            'it is an annotation: editing it alone propagates no impact. Observations never clear '
                            'design lag; revising the Node does. Optional now names the replacement identifier; if it is absent '
                            'from live code, design lag reports now_missing.'}}


def _normal(why):
    return ' '.join(why.split()).casefold()


def entry_problems(entry):
    """[(pointer under the entry, message)] of one entry's shape and its why."""
    from .validate_proposal import is_placeholder  # late: validate_proposal imports the compiler
    found = [(''.join(f'/{part}' for part in error.absolute_path), describe(error))
             for error in sorted(_VALIDATOR.iter_errors(entry), key=lambda e: [str(p) for p in e.absolute_path])]
    if found:
        return found
    if entry.get('now') == entry['term']:
        found.append(('/now', 'names the term itself; now is the code name that replaced it'))
    why = entry['why']
    if is_placeholder(why) or _normal(why).strip('.!') in EMPTY_WHYS:
        found.append(('/why', f'{why.strip()!r} says nothing; write what still holds in the design and why the code '
                              'no longer names the term'))
    return found


def read_acks(node):
    """(terms, malformed) of a Node's stored x-notInCode, leniently: `terms` are the terms of the well-formed
    entries; `malformed` is [(index or None, problem)] for each broken entry (or the whole value when it is not a
    list), which acknowledges nothing."""
    content = node.get('content') if isinstance(node, dict) else None
    if not isinstance(content, dict) or FIELD not in content:
        return set(), []
    value = content[FIELD]
    if not isinstance(value, list):
        return set(), [(None, f'must be a list of {{term, why, now?}} entries, not {type(value).__name__}')]
    terms, malformed = set(), []
    for index, entry in enumerate(value):
        problems = entry_problems(entry)
        if problems:
            malformed.append((index, f'{problems[0][0] or "/"}: {problems[0][1]}'))
        else:
            terms.add(entry['term'])
    return terms, malformed


def write_errors(before, after, ref=None, whys=None):
    """Error lines for an x-notInCode value a Proposal writes or changes on one Node (`before` None for a new one),
    each naming the Node (`ref`, default after['id']) and the path as a content error does. Every entry must be
    well formed, a term appears once, at most MAX_ENTRIES entries. An entry the Proposal adds or rewrites must name a
    term of the Node's vocabulary as written (a term the Node does not state acknowledges nothing), and its why must
    not repeat the why of another entry the same Proposal writes: `whys` ({normalized why: where}) is shared by
    the caller across the Proposal's Nodes. A stored value the Proposal leaves as it is is not checked here."""
    content = after.get('content')
    if not isinstance(content, dict) or FIELD not in content:
        return []
    old = before.get('content') if before else None
    old_value = old.get(FIELD) if isinstance(old, dict) else None
    value = content[FIELD]
    if old_value == value and old_value is not None:
        return []
    ref = ref or after.get('id')
    whys = {} if whys is None else whys

    def line(pointer, message):
        return f'{ref}:content:/content/{FIELD}{pointer} (not in code): {message}'
    if not isinstance(value, list):
        return [line('', 'must be a list of {term, why} entries (inspan content-schemas shows the reserved key)')]
    if len(value) > MAX_ENTRIES:
        return [line('', f'holds {len(value)} entries; a Node keeps at most {MAX_ENTRIES}')]
    kept = [entry for entry in old_value if isinstance(entry, dict)] if isinstance(old_value, list) else []
    words = vocabulary(after)
    errors, terms = [], {}
    for i, entry in enumerate(value):
        problems = entry_problems(entry)
        errors += [line(f'/{i}{pointer}', message) for pointer, message in problems]
        if problems:
            continue
        term = entry['term']
        if term in terms:
            errors.append(line(f'/{i}/term', f'{term!r} repeats /content/{FIELD}/{terms[term]}/term'))
            continue
        terms[term] = i
        if entry in kept:
            continue
        if term not in words:
            errors.append(line(f'/{i}/term', f'{term!r} is not a word this Node states; an entry keeps a term the '
                                             'Node states that the code no longer has'))
        where = f'{ref} {term}'
        first = whys.setdefault(_normal(entry['why']), where)
        if first != where:
            errors.append(line(f'/{i}/why', f'repeats the why written for {first}; say for each term what still '
                                            'holds and why the code no longer names it'))
    return errors


def read_renames(node):
    """Well-formed acknowledged identifiers that name their replacement code word."""
    value = (node.get('content') or {}).get(FIELD, []) if isinstance(node, dict) else []
    if not isinstance(value, list):
        return {}
    return {entry['term']: entry['now'] for entry in value if not entry_problems(entry) and 'now' in entry}
