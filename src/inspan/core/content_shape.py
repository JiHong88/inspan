"""A one-line view of a JSON Schema: what `inspan types --content` shows of each bound content rule.

The line is a reading aid, not the contract: validation stays the JSON Schema itself (content_validation).
`content_shape` is a pure function of its schema: the same schema always gives the same line.

    {description: str, states: [str](1..), transitions: [{from: str, to: str, condition: str}], rules: [str], x-*}

A required property is written bare and an optional one with `?`; an enum as `a|b`; an array's item count as
`(min..max)`; a closed object that accepts annotations ends with `x-*`, an open one with `...`; a `type` list adds
its other types (`{...}|null`). A rule the line cannot carry (pattern, minLength, an if/then it cannot read, a
recursive $ref, oneOf beside a shape of its own, ...) is never dropped silently: its keyword is returned in
`omitted`, and the caller says where the full rule is.
"""
import json

# Keywords that only describe or name a schema: nothing to validate, nothing to declare.
_ANNOTATIONS = frozenset({'$schema', '$comment', '$id', 'title', 'description', 'default', 'examples', '$defs',
                          'definitions', 'deprecated', 'readOnly', 'writeOnly'})
_TYPES = {'string': 'str', 'integer': 'int', 'number': 'num', 'boolean': 'bool', 'null': 'null',
          'object': 'object', 'array': 'array'}
ANNOTATION_PATTERN = '^x-'


def content_shape(schema):
    """(line, omitted keywords sorted) for a JSON Schema."""
    omitted = set()
    line = _render(schema, schema, omitted, ())
    return line, sorted(omitted)


def _literal(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _resolve(root, ref, omitted):
    if not ref.startswith('#/'):
        omitted.add('$ref (external)')
        return None
    node = root
    for token in ref[2:].split('/'):
        token = token.replace('~1', '/').replace('~0', '~')
        if not isinstance(node, dict) or token not in node:
            omitted.add('$ref (unresolved)')
            return None
        node = node[token]
    return node


def _type_hints(conditions, omitted):
    """{field: 'when-value->type, ...'} for allOf entries of the form if {required [k], properties {k: {enum}}}
    then {properties {field: {type}}}; any other entry is declared omitted (as 'if/then')."""
    hints = {}
    for item in conditions:
        condition, then = item.get('if'), item.get('then')
        keys = set(item) - {'if', 'then'}
        simple = (isinstance(condition, dict) and isinstance(then, dict) and not keys
                  and set(condition) <= {'required', 'properties'} and set(then) == {'properties'}
                  and len(condition.get('properties', {})) == 1)
        if simple:
            (key, rule), = condition['properties'].items()
            simple = set(rule) == {'enum'} and condition.get('required', [key]) == [key] and \
                all(set(target) <= {'type', 'format'} and 'type' in target for target in then['properties'].values())
        if not simple:
            omitted.add('if/then')
            continue
        values = '|'.join(_literal(v) for v in rule['enum'])
        for field, target in then['properties'].items():
            shown = _TYPES.get(target['type'], target['type'])
            if 'format' in target:
                shown += f'<{target["format"]}>'
            hints.setdefault(field, []).append(f'{key}={values}: {shown}')
    return {field: '; '.join(parts) for field, parts in hints.items()}


def _count(schema):
    low, high = schema.get('minItems'), schema.get('maxItems')
    if low in (None, 0) and high is None:
        return ''
    return f'({"" if low in (None, 0) else low}..{"" if high is None else high})'


def _render(schema, root, omitted, refs):
    if schema is True or schema == {}:
        return 'any'
    if schema is False:
        return 'never'
    if not isinstance(schema, dict):
        omitted.add('non-schema value')
        return 'any'
    if '$ref' in schema:
        ref = schema['$ref']
        if ref in refs:
            omitted.add('$ref (recursive)')
            return f'<{ref.rsplit("/", 1)[-1]}>'
        target = _resolve(root, ref, omitted)
        rest = {key: value for key, value in schema.items() if key != '$ref'}
        if target is None:
            return 'any'
        return _render({**target, **rest} if isinstance(target, dict) else target, root, omitted, refs + (ref,))
    for key in schema:
        if key not in _ANNOTATIONS and key not in _HANDLED:
            omitted.add('if/then' if key in ('if', 'then', 'else') else key)
    hints = _type_hints(schema.get('allOf', []), omitted) if 'allOf' in schema else {}
    for item in schema.get('allOf', []):
        if isinstance(item, dict) and set(item) - {'if', 'then'}:
            omitted.add('allOf')
    kind = schema.get('type')
    kinds = kind if isinstance(kind, list) else [kind] if kind else []
    if 'const' in schema or 'enum' in schema:
        # The values imply their type; any other rule beside them is declared, never dropped.
        _declare(schema, omitted, hints, (_STRUCTURE - {'type', 'format'}) | {'oneOf', 'anyOf'}
                 | ({'enum'} if 'const' in schema else set()))
        if 'const' in schema:
            return '=' + _literal(schema['const'])
        return '|'.join(_literal(v) for v in schema['enum'])
    alternatives = [key for key in ('oneOf', 'anyOf') if schema.get(key)]
    if alternatives and not set(schema) & _STRUCTURE:
        _declare(schema, omitted, hints, set(alternatives[1:]))
        return '(' + ' or '.join(_render(item, root, omitted, refs) for item in schema[alternatives[0]]) + ')'
    omitted.update(alternatives)  # beside a shape of their own: the shape is shown, the alternatives declared
    if 'properties' in schema or 'object' in kinds and set(schema) & {'required', 'patternProperties',
                                                                      'additionalProperties'}:
        _declare(schema, omitted, {}, {'items', 'minItems', 'maxItems', 'format'})
        return _object(schema, root, omitted, refs, hints) + _also(kinds, 'object')
    if 'items' in schema or 'array' in kinds:
        _declare(schema, omitted, hints, {'required', 'additionalProperties', 'patternProperties', 'format'})
        item = _render(schema.get('items', True), root, omitted, refs)
        return f'[{item}]{_count(schema)}' + _also(kinds, 'array')
    _declare(schema, omitted, hints, {'required', 'additionalProperties', 'patternProperties', 'minItems', 'maxItems'}
             | (set() if kinds else {'format'}))
    if not kinds:
        return 'any'
    shown = '|'.join(_TYPES.get(k, k) for k in kinds)
    if 'format' in schema:
        shown += f'<{schema["format"]}>'
    return shown


def _declare(schema, omitted, hints, keys):
    """Keywords (and allOf type hints) present but not shown by the branch the line takes: declared in `omitted`."""
    omitted.update(key for key in keys if key in schema)
    if hints:
        omitted.add('if/then')


def _also(kinds, shown):
    """The other JSON types a `type` list allows beside the object or array the line shows (`{...}|null`)."""
    return ''.join(f'|{_TYPES.get(k, k)}' for k in kinds if k != shown)


def _object(schema, root, omitted, refs, hints):
    required = schema.get('required', [])
    properties = schema.get('properties', {})
    parts = []
    for name, rule in properties.items():
        shown = _render(rule, root, omitted, refs)
        if name in hints:
            shown += f' ({hints[name]})'
        parts.append(f'{name}{"" if name in required else "?"}: {shown}')
    parts += [f'{name}: any' for name in required if name not in properties]
    if set(hints) - set(properties):
        omitted.add('if/then')  # a hint on a field the line does not show
    patterns = schema.get('patternProperties', {})
    for pattern, rule in patterns.items():
        shown = _render(rule, root, omitted, refs)
        if pattern == ANNOTATION_PATTERN:
            parts.append('x-*' if shown == 'any' else f'x-*: {shown}')
        else:
            parts.append(f'/{pattern}/: {shown}')
    extra = schema.get('additionalProperties', True)
    if extra is True or extra == {}:
        parts.append('...')
    elif extra is not False:
        parts.append(f'*: {_render(extra, root, omitted, refs)}')
    return '{' + ', '.join(parts) + '}'


# What a shape of its own is made of: beside const/enum or oneOf/anyOf these are shown or declared, never dropped.
_STRUCTURE = frozenset({'type', 'properties', 'required', 'additionalProperties', 'patternProperties', 'items',
                        'minItems', 'maxItems', 'format'})
_HANDLED = frozenset({'type', 'properties', 'required', 'additionalProperties', 'patternProperties', 'items',
                      'minItems', 'maxItems', 'enum', 'const', 'format', 'allOf', 'oneOf', 'anyOf', '$ref'})
