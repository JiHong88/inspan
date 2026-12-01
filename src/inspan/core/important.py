"""Important values: a design value a person (or a source) said to keep, recorded on its Node as `content.x-important`.

When the person (or a source, in its own words) says a decision stays as it is or is important, the Node that holds
it keeps one entry per value in the reserved annotation key `x-important`:

    {"path": "/content/parameters/0/value", "value": 15, "why": "keep the 15% member rate",
     "sourceRefs": ["docs/pricing.md"]}

`path` is a JSON Pointer from the Node root to a design value (`/summary`, or `/content/<design key>[/...]`, never an
`x-*` annotation key), `value` the value decided (for a path to an array: one element that must remain in it), `why`
the words or reason it is important (1..500 characters) and `sourceRefs` (optional) where it was said, in the shape of
a Proposal's sourceRefs. A Node holds 1..20 entries. Modeling records an entry only from explicit words (basis
user_explicit or source_explicit); Core never infers one from the meaning of a value.

The key starts with `x-`, so it is an annotation: the closed built-in content schemas accept it, and an edit of it
alone propagates nothing. Its shape is held here (`check_important`, called by content_validation for every Node that
carries the key): a malformed entry is INVALID_IMPORTANT, and so is an entry a write adds or edits whose path does not
resolve or whose value does not hold there. Each message names the path forms it takes (PATH_FORMS). An entry a write
adds or edits that marks a whole free text (`/summary`, a key named description, summary, notes or text, or a string
over BROAD_CHARS characters) warns IMPORTANT_BROAD (advisory, `broad_warnings`): the narrowest value that carries the
decision is marked, in a field of its own.

`broken_important` is what the Apply Engine judges on the rebuilt before/after of every Node operation: a change that
breaks an entry (its value no longer holds, the entry is removed or edited, or the Node is deleted, trashed,
deprecated, merged, split or erased) raises the `important_change` risk. Each broken entry is `changed` when the Node
stays live and the write gave it a successor: an entry it added or edited, with the same path, that holds on the Node
(value and entry rewritten together; for an array, the same element or one not in the array before), one successor
per broken entry. Else it is `removed` (`change_kind`): a sibling entry already there, or an entry moved onto a
surviving element, keeps nothing. Approval is required in every mode (approval.approval_requirement). A person
decides under standard scope; journaled all scope delegates the decision to an AI with reason and evidence.

Config approval.important is a setting Core ignores (`setting_warning`: `inspan validate` names it as advisory
IMPORTANT_SETTING_IGNORED); removing it with an update_config change weakens nothing.
"""
import json
import re

from jsonschema import Draft202012Validator

FIELD = 'x-important'
MAX_ENTRIES = 20
WHY_CHARS = 500
CODE = 'INVALID_IMPORTANT'
WARNING = 'IMPORTANT_CHANGE'
UNMARKED = 'IMPORTANT_UNMARKED'
BROAD = 'IMPORTANT_BROAD'
BROAD_KEYS = ('description', 'summary', 'notes', 'text')  # a key that holds free text, not one decided value
BROAD_CHARS = 120  # a marked string longer than this is a free text
PATH_FORMS = ('path is a JSON Pointer from the Node root: /summary, /content/<key> (a key inside content, e.g. '
              '/content/storageVersion), /content/<key>/<sub key>, or /content/<key>/<index> for an array element '
              '(e.g. /content/parameters/0/value); never an x-* key')
SETTING = 'important'  # config approval.important: ignored by Core (setting_warning)
IGNORED = 'IMPORTANT_SETTING_IGNORED'
CHANGED, REMOVED = 'changed', 'removed'
_FULL = r'(?![\s\S])'
ENTRY_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2020-12/schema',
    'type': 'object',
    'additionalProperties': False,
    'required': ['path', 'value', 'why'],
    'properties': {
        'path': {'type': 'string', 'pattern': '^/(?:summary' + _FULL + '|content/)'},
        'value': {},
        'why': {'type': 'string', 'minLength': 1, 'maxLength': WHY_CHARS, 'pattern': r'\S'},
        'sourceRefs': {'type': 'array', 'minItems': 1, 'maxItems': 50, 'uniqueItems': True,
                       'items': {'type': 'string', 'minLength': 1, 'maxLength': 500}},
    },
}
EXAMPLE = {'path': '/content/parameters/0/value', 'value': 15, 'why': 'The 15% member rate is a principle of the shop',
           'sourceRefs': ['docs/pricing.md']}
_VALIDATOR = Draft202012Validator(ENTRY_SCHEMA)
_ESCAPE = re.compile(r'~(?![01])')
STORED = object()  # check_important: the Node as stored (no write): shapes only
# The words that mark a value as important in an operation's reason (IMPORTANT_UNMARKED, an advisory hint). Kept small
# on purpose: Core reads words, never meaning. A plain keep word ("keep", "stays", 유지, 그대로) is how a reason states
# a constraint of this change (existing data opens as it is, existing fields stay), so it alone is no hint: the hint
# needs a word that names importance or a principle (KEEP_WORDS, whole words, any case), a keep verb with a word that
# makes it last beyond this change in the same sentence (KEEP_VERBS with KEEP_LASTING), or the Korean forms of both
# (KEEP_WORDS_KO, substrings, where 중요 is not 중요도, a priority level, or 중요하지 않; KEEP_VERBS_KO with
# KEEP_LASTING_KO in the same sentence). A sentence ends at . ; ! ? followed by a space or the end, or at a line end:
# a version number (v1.0) or a decimal does not split one.
KEEP_WORDS = ('important', 'principle', 'principles')
KEEP_VERBS = ('keep', 'keeps', 'kept', 'stay', 'stays')
KEEP_LASTING = ('always', 'from now on', 'going forward', 'for good', 'permanently')
KEEP_WORDS_KO = ('중요', '원칙', '앞으로도')
KEEP_VERBS_KO = ('유지',)
KEEP_LASTING_KO = ('항상', '계속', '반드시', '언제나')
_KEEP = re.compile(r'\b(?:' + '|'.join(KEEP_WORDS) + r')\b', re.IGNORECASE)
_KEEP_KO = re.compile('|'.join(re.escape(word) + (r'(?!도|하지\s*않)' if word == '중요' else '')
                               for word in KEEP_WORDS_KO))
_VERB = re.compile(r'\b(?:' + '|'.join(KEEP_VERBS) + r')\b', re.IGNORECASE)
_LASTING = re.compile(r'\b(?:' + '|'.join(KEEP_LASTING) + r')\b', re.IGNORECASE)
_SENTENCE = re.compile(r'[.;!?]+(?=\s|$)|\n+')
EXPLICIT = ('user_explicit', 'source_explicit')


class ImportantError(ValueError):
    """A malformed `x-important` value, or an entry written where its value does not hold (INVALID_IMPORTANT)."""

    code = CODE

    def __init__(self, message):
        super().__init__(f'{CODE}: {message}')


def setting_warning(config):
    """The IMPORTANT_SETTING_IGNORED line (advisory) of a config that carries approval.important, which Core ignores;
    else None."""
    approval = (config or {}).get('approval') if isinstance(config, dict) else None
    if not isinstance(approval, dict) or SETTING not in approval:
        return None
    return (f'config.json: {IGNORED}: approval.{SETTING} ({_shown(approval[SETTING])}) is ignored: a change of a value '
            'marked important (x-important) requires a person or an explicitly delegated all-scope AI approval. '
            'This setting grants no AI permission. Remove the key with an '
            'update_config change ({"op": "remove", "path": "/approval/important"}); removing it weakens nothing')


def reserved_annotation():
    """What `inspan content-schemas --node|--type` says of the reserved key: its entry schema and an example."""
    return {FIELD: {'schema': {'type': 'array', 'minItems': 1, 'maxItems': MAX_ENTRIES, 'items': ENTRY_SCHEMA},
                    'example': [EXAMPLE],
                    'note': 'One entry per design value a person or a source called a principle or important, or '
                            'said to keep from now on, with the words or reason (why); a constraint of one change '
                            '(existing data opens as it is, the format or existing fields stay) is not one. Record it '
                            'in the operation that writes the value, from explicit words only (basis user_explicit or '
                            'source_explicit). A change that breaks an entry (the value at path, the entry itself, or '
                            'the Node) requires explicit approval. The person decides under standard scope; an AI '
                            'can decide under journaled approval.aiScope all, with reason and evidence.'}}


def important_entries(node):
    """The entries of a Node's `x-important` that are objects (none for a missing Node or key), as stored."""
    value = (((node or {}).get('content') or {}) if isinstance(node, dict) else {}).get(FIELD)
    if not isinstance(value, list):
        return []
    return [entry for entry in value if isinstance(entry, dict)]


def _tokens(path):
    """The reference tokens of a JSON Pointer; ValueError for a bad `~` escape."""
    if _ESCAPE.search(path):
        raise ValueError(f'{path} has a ~ that is not ~0 or ~1')
    return [part.replace('~1', '/').replace('~0', '~') for part in path.split('/')[1:]]


def _path_problem(path):
    """Why `path` names no design value of a Node, or None."""
    try:
        tokens = _tokens(path)
    except ValueError as exc:
        return str(exc)
    if tokens == ['summary']:
        return None
    if len(tokens) < 2 or tokens[0] != 'content' or not tokens[1]:
        return f'{path} is not /summary or /content/<design key> ({PATH_FORMS})'
    if tokens[1].startswith('x-'):
        return (f'{path} names an annotation key (x-*), not a design value: mark the design value itself; when it '
                'has no field of its own, add one in this operation (a content key, or a parameter where the type '
                'has parameters: inspan content-schemas --node KEY lists the keys)')
    return None


def _not_held(node, entry):
    """Why a written entry does not hold on `node`: its path does not resolve, it names an array whose element the
    value is not, or the value there differs."""
    found, value = resolve(node, entry['path'])
    if not found:
        return f'{entry["path"]} does not resolve on this Node ({PATH_FORMS})'
    if isinstance(value, list):
        if isinstance(entry.get('value'), list):
            return (f'{entry["path"]} names an array: value is one element of it (one entry per element), or point '
                    f'the path at the element ({entry["path"]}/0)')
        return f'{entry["path"]} names an array that does not hold this value as an element'
    return f'{entry["path"]} holds {_shown(value)}, not the entry\'s value (value is exactly what is at path)'


def resolve(node, path):
    """(True, value) at `path` of `node`, or (False, None) when it does not resolve."""
    try:
        tokens = _tokens(path)
    except ValueError:
        return False, None
    value = node
    for token in tokens:
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif isinstance(value, list) and token.isdigit() and (token == '0' or not token.startswith('0')) \
                and int(token) < len(value):
            value = value[int(token)]
        else:
            return False, None
    return True, value


def _same(left, right):
    """JSON equality (1 and true, 1 and 1.0 differ as JSON text does)."""
    return json.dumps(left, sort_keys=True, ensure_ascii=False) == json.dumps(right, sort_keys=True, ensure_ascii=False)


def same_value(left, right):
    """Whether two values are the same JSON (_same): what important_kept compares entries and values with."""
    return _same(left, right)


def holds(node, entry):
    """Whether the value holds on `node`: the path resolves and holds it (an array holds it as an element)."""
    if not isinstance(node, dict) or not isinstance(entry.get('path'), str):
        return False
    found, value = resolve(node, entry['path'])
    if not found:
        return False
    if isinstance(value, list):
        return any(_same(item, entry.get('value')) for item in value)
    return _same(value, entry.get('value'))


def check_important(node, before=STORED):
    """Raise ImportantError for a malformed `x-important` on `node`: not an array of 1..20 entries, an entry that fails
    ENTRY_SCHEMA, or a path that is not /summary or /content/<design key>. With `before` (the Node before this write;
    None for a new Node), an entry it did not hold as it is must resolve and hold its value on `node`. A stored Node
    (no `before`) is checked for shapes only."""
    content = node.get('content') if isinstance(node, dict) else None
    if not isinstance(content, dict) or FIELD not in content:
        return
    name = node.get('id') or node.get('key') or 'Node'
    value = content[FIELD]
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_ENTRIES:
        raise ImportantError(f'{name}: /content/{FIELD} must be an array of 1..{MAX_ENTRIES} entries')
    previous = None if before is STORED else important_entries(before)
    for index, entry in enumerate(value):
        where = f'{name}: /content/{FIELD}/{index}'
        errors = sorted(_VALIDATOR.iter_errors(entry), key=lambda error: list(error.path))
        if errors:
            error = errors[0]
            at = ''.join(f'/{part}' for part in error.path)
            if list(error.path) == ['path'] and error.validator == 'pattern':
                raise ImportantError(f'{where}/path: {_shown(entry["path"])} is not /summary or /content/... '
                                     f'({PATH_FORMS})')
            raise ImportantError(f'{where}{at}: {error.message}')
        problem = _path_problem(entry['path'])
        if problem:
            raise ImportantError(f'{where}/path: {problem}')
        written = previous is not None and not any(_same(entry, old) for old in previous)
        if written and not holds(node, entry):
            raise ImportantError(f'{where}: {_not_held(node, entry)}; record x-important in the operation that '
                                 'writes the value it marks')


def _gone(before, after, restructured):
    """Whether the Node leaves the live model as it was decided: deleted, trashed, erased (`after` None), merged or
    split (`restructured`), or moved to deprecated."""
    return after is None or restructured or (after.get('lifecycle') == 'deprecated'
                                             and before.get('lifecycle') != 'deprecated')


def broken_important(before, after, *, restructured=False):
    """The `x-important` entries of `before` that `after` breaks, in order: every entry when the Node is gone (deleted,
    trashed, erased: `after` None), moved to deprecated, or merged or split (`restructured`); else each entry that
    `after` no longer holds as it is (removed or edited) and each whose value held on `before` and no longer holds
    on `after` (the path is gone, a scalar differs, an array lacks the element; another order is fine). An entry
    whose value did not hold before is not broken by a change that leaves it unheld."""
    entries = [entry for entry in important_entries(before) if isinstance(entry.get('path'), str)]
    if not entries:
        return []
    if _gone(before, after, restructured):
        return entries
    marked = important_entries(after)
    return [entry for entry in entries
            if not any(_same(entry, other) for other in marked) or (holds(before, entry) and not holds(after, entry))]


def _successors(before, entries, after):
    """[successor entry or None] for each broken entry of `entries`, in order: an entry of `after` that this write
    added or edited (not in `before` as it is), with the same path, that holds on `after` (the value and its entry
    rewritten together). Each successor answers one broken entry. For a path to an array of `before`, the successor
    marks the same element (only its entry was edited) or an element `before` did not hold (the one that replaced
    it): an element already in the array is no successor, since marking a surviving element does not keep the
    removed one (nor does a sibling entry that was already there)."""
    earlier = important_entries(before)
    fresh = [other for other in important_entries(after)
             if not any(_same(other, old) for old in earlier) and holds(after, other)]
    taken, found = set(), []
    for entry in entries:
        _, was = resolve(before, entry['path'])
        def fits(other):
            if other.get('path') != entry['path']:
                return False
            if isinstance(was, list) and not _same(other.get('value'), entry.get('value')):
                return not any(_same(item, other.get('value')) for item in was)
            return True
        candidates = [index for index, other in enumerate(fresh) if index not in taken and fits(other)]
        # The same value first (only the words were edited), then any other.
        candidates.sort(key=lambda index: not _same(fresh[index].get('value'), entry.get('value')))
        if candidates:
            taken.add(candidates[0])
            found.append(fresh[candidates[0]])
        else:
            found.append(None)
    return found


def change_kind(before, after, entry, *, restructured=False):
    """`changed` when the Node stays live (not deleted, trashed, erased, deprecated, merged or split) and this write
    gave the entry a successor (_successors: an added or edited entry with the same path that holds on `after`; for
    an array, the same element or one that replaced it); else `removed` (the entry is gone, its path is no longer
    marked, the marked value no longer holds, a surviving element or a sibling entry is all that is marked, or the
    Node is gone)."""
    if _gone(before, after, restructured):
        return REMOVED
    return CHANGED if _successors(before, [entry], after)[0] is not None else REMOVED


def important_records(before, entries, after, *, restructured=False):
    """[{nodeId, key, path, why, value, change[, newValue]}] of the broken entries of the Node `before`
    (prepared approvalRequirement.importantChanges): `value` the marked value before; `newValue` the value the
    successor entry marks (`changed`; each successor pairs with one broken entry), else the value at path while the
    Node stays live and the path resolves."""
    gone = _gone(before, after, restructured)
    successors = [None] * len(entries) if gone else _successors(before, entries, after)
    records = []
    for entry, successor in zip(entries, successors):
        change = CHANGED if successor is not None else REMOVED
        record = {'nodeId': before['id'], 'key': before.get('key') or before['id'], 'path': entry['path'],
                  'why': str(entry.get('why') or ''), 'value': entry.get('value'), 'change': change}
        if change == CHANGED:
            record['newValue'] = successor.get('value')
        elif not gone:
            found, value = resolve(after, entry['path'])
            if found:
                record['newValue'] = value
        records.append(record)
    return records


def _shown(value):
    return json.dumps(value, ensure_ascii=False)


def warning_text(record):
    """The IMPORTANT_CHANGE line of one broken entry: key, path, the value before -> after (`nothing` when the path or
    the Node is gone), changed or removed, the words it was marked with, and the explicit approval requirement."""
    after = _shown(record['newValue']) if 'newValue' in record else 'nothing'
    return f'{WARNING}: {record["key"]} {record["path"]}: {_shown(record.get("value"))} -> {after} ' \
           f'({record.get("change")}; important: "{record["why"]}"); explicit approval required (person, or AI with delegated all scope)'


def change_warnings(before_nodes, after_nodes, owners, restructured=()):
    """IMPORTANT_CHANGE warnings, each prefixed by the operation (`owners`: {Node ID: opId}) that breaks an entry of a
    Node of `before_nodes` ({ID: Node}) in `after_nodes` ({ID: Node}, a Node left out is gone); `restructured`: the
    source Node IDs of a split or merge."""
    lines = []
    for node_id in sorted(before_nodes):
        before = before_nodes[node_id]
        if not important_entries(before):
            continue
        after, moved = after_nodes.get(node_id), node_id in restructured
        entries = broken_important(before, after, restructured=moved)
        prefix = f'{owners[node_id]}: ' if node_id in owners else ''
        lines.extend(prefix + warning_text(record)
                     for record in important_records(before, entries, after, restructured=moved))
    return lines


def says_keep(text):
    """Whether `text` holds a word of KEEP_WORDS (whole word, any case) or of KEEP_WORDS_KO (substring; 중요 not as
    중요도 or 중요하지 않), or a sentence with both a KEEP_VERBS and a KEEP_LASTING word, or both a KEEP_VERBS_KO and
    a KEEP_LASTING_KO word. A keep word alone ("keep the existing data", "그대로 열린다") states a constraint of the
    change, not that the value is important."""
    if not isinstance(text, str):
        return False
    if _KEEP.search(text) or _KEEP_KO.search(text):
        return True
    return any((_VERB.search(part) and _LASTING.search(part))
               or (any(w in part for w in KEEP_VERBS_KO) and any(w in part for w in KEEP_LASTING_KO))
               for part in _SENTENCE.split(text))


def unmarked_warnings(operations, nodes):
    """IMPORTANT_UNMARKED hints (advisory) of a Proposal's operations: a create_node or update_node with basis
    user_explicit or source_explicit whose `reason` names importance or a lasting keep (says_keep) while the Proposal writes no
    x-important entry for that Node and the Node holds none. `nodes` ({ID: Node}) are the live Nodes."""
    marked, lines = set(), []
    for op in operations:
        if not isinstance(op, dict):
            continue
        target = op.get('tempId') if op.get('action') == 'create_node' else op.get('nodeId')
        if op.get('action') == 'create_node' and FIELD in (((op.get('node') or {}).get('content')) or {}):
            marked.add(target)
        if op.get('action') == 'update_node' and any(
                isinstance(change, dict) and isinstance(change.get('path'), str)
                and (change['path'] == f'/content/{FIELD}' or change['path'].startswith(f'/content/{FIELD}/'))
                for change in op.get('changes') or ()):
            marked.add(target)
    for op in operations:
        if not isinstance(op, dict) or op.get('action') not in ('create_node', 'update_node'):
            continue
        if op.get('basis') not in EXPLICIT or not says_keep(op.get('reason')):
            continue
        target = op.get('tempId') if op.get('action') == 'create_node' else op.get('nodeId')
        if target in marked or important_entries(nodes.get(target)):
            continue
        lines.append(f'{op.get("opId")}: {UNMARKED}: its reason calls a value important or a principle, or says to '
                     f'keep it from now on, and '
                     f'this Proposal records no {FIELD} entry for {target}: if the person or a source said so, add '
                     f'one in this operation ({{"path", "value", "why"}}); Core does not judge the meaning')
    return lines


def broad_problem(entry):
    """Why an entry marks a whole free text rather than one decided value, or None: its path is /summary or ends at a
    key of BROAD_KEYS (the last key, an array index aside), or its value is a string over BROAD_CHARS characters."""
    path = entry.get('path') if isinstance(entry, dict) else None
    if not isinstance(path, str):
        return None
    try:
        tokens = _tokens(path)
    except ValueError:
        return None
    keys = [token for token in tokens if not token.isdigit()]
    if tokens == ['summary']:
        return 'the whole summary'
    if keys and keys[-1] in BROAD_KEYS:
        return f'a whole {keys[-1]}'
    value = entry.get('value')
    if isinstance(value, str) and len(value) > BROAD_CHARS:
        return f'a text of {len(value)} characters'
    return None


def broad_warnings(operations, nodes):
    """IMPORTANT_BROAD hints (advisory) of a Proposal's operations: each x-important entry a create_node writes, or an
    update_node adds or edits (not on the live Node as it is), that marks a whole free text (broad_problem). `nodes`
    ({ID: Node}) are the live Nodes; an update whose changes do not apply is left to the patch errors."""
    from .proposal_compiler import CompileError, json_patch  # local: proposal_compiler imports this module
    lines = []
    for op in operations:
        if not isinstance(op, dict) or op.get('action') not in ('create_node', 'update_node'):
            continue
        if op['action'] == 'create_node':
            target, before = op.get('tempId'), None
            after = {'content': ((op.get('node') or {}).get('content')) or {}}
        else:
            target, before = op.get('nodeId'), nodes.get(op.get('nodeId'))
            if not isinstance(before, dict) or not any(
                    isinstance(change, dict) and str(change.get('path', '')).startswith(f'/content/{FIELD}')
                    for change in op.get('changes') or ()):
                continue
            try:
                after = json_patch(before, op.get('changes') or [])
            except (CompileError, KeyError, ValueError, TypeError, AttributeError):
                continue
        earlier = important_entries(before)
        for entry in important_entries(after):
            if any(_same(entry, old) for old in earlier):
                continue
            problem = broad_problem(entry)
            if problem:
                lines.append(f'{op.get("opId")}: {BROAD}: {target} {FIELD} {entry.get("path")} marks {problem}, so any '
                             'later edit of it is an important_change: mark the specific value the person said to '
                             'keep; put it in its own field or parameter if it has none (e.g. /content/storageVersion)')
    return lines
