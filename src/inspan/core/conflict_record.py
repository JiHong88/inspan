"""Conflict records: a contradiction between sources kept on its Node as `content.x-conflicts`.

When two sources (documents, code, a person) disagree on what a Node says and nobody has decided which holds,
the anchor Node keeps one entry per contradiction in the reserved annotation key `x-conflicts`:

    {"id": "cf_available_stock", "status": "open", "topic": "available stock formula",
     "path": "/content/formula",
     "readings": [{"text": "on hand - reserved + inbound", "sources": ["art:src/Stock.java"], "inContent": true},
                  {"text": "on hand - reserved", "sources": ["sec_ab12"]}],
     "nodeIds": ["n_other"],
     "resolution": {"text": "...", "sources": ["..."], "reading": 1}}

`readings` holds 2..10 readings, each with the sources it comes from; `inContent` marks the one the content
holds now (at most one), so nobody reads that content as decided. `nodeIds` names the other live Nodes the same
contradiction involves. `resolution` (the decision and where it was made) is required once `status` is
`resolved` and refused while it is `open`.

A source is free text (a section ID, `art:<path>`, a document path, a person). One form is read: a source that is a
bulk-input ledger question's ID, `q_<id>` or `ledger:q_<id>` (QUESTION_SOURCE, `cited_questions`), says the entry
is the same decision as that question, so open-items lists the two once (the question folded into the entry).

The key starts with `x-`, so it is an annotation: the closed built-in content schemas accept it, an edit of it
alone propagates nothing (impact_paths: annotation_only), and the verbatim check skips it. Its shape is held
here (ENTRY_SCHEMA plus `conflict_errors`), when a Proposal writes or changes the key (`write_errors`, as
rule_scope checks appliesTo). A value already stored is read as it is (`read_conflicts`: a broken entry is
`malformed`, never dropped) and its problems are validation warnings, never errors.

Who decides is not checked here: an open entry is the person's to settle (open-items owner `human`), or, under AI
decision mode, the AI's: it resolves the entry with `resolution.decidedBy` (`ai:<name>`) and records the decision in
the Proposal's `aiDecisions`, which the Compiler checks against the entry (proposal_compiler.check_ai_decisions). A
write that removes one unresolved, or edits its disputed path, is warned about (`write_warnings`), never refused.
"""
import json
import re

from jsonschema import Draft202012Validator

from .schema_messages import describe

FIELD = 'x-conflicts'
STATES = ('open', 'resolved')
MAX_ENTRIES = 50
SHOWN_CHARS = 120  # characters of the inContent reading a notice carries
# Annotation keys that look like a conflict note written in another shape (field drafts used these names).
CONFLICT_LIKE = re.compile(r'^x-(conflict|contradict|disput|otherReading|alternativeReading|supersed|staleDoc)', re.I)
_FULL = r'(?![\s\S])'
_TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 2000, 'pattern': r'\S'}
_SOURCES = {'type': 'array', 'minItems': 1, 'maxItems': 20,
            'items': {'type': 'string', 'minLength': 1, 'maxLength': 500, 'pattern': r'\S'}}
ENTRY_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2020-12/schema',
    'type': 'object',
    'additionalProperties': False,
    'required': ['id', 'status', 'topic', 'readings'],
    'properties': {
        'id': {'type': 'string', 'pattern': '^cf_[A-Za-z0-9_-]{1,64}' + _FULL},
        'status': {'enum': list(STATES)},
        'topic': {'type': 'string', 'minLength': 1, 'maxLength': 200, 'pattern': r'\S'},
        'path': {'type': 'string', 'pattern': '^/content/'},
        'readings': {'type': 'array', 'minItems': 2, 'maxItems': 10, 'items': {
            'type': 'object', 'additionalProperties': False, 'required': ['text', 'sources'],
            'properties': {'text': _TEXT, 'sources': _SOURCES, 'inContent': {'type': 'boolean'}}}},
        'nodeIds': {'type': 'array', 'minItems': 1, 'maxItems': 20, 'uniqueItems': True,
                    'items': {'type': 'string', 'pattern': '^n_[A-Za-z0-9_-]{3,64}' + _FULL}},
        'resolution': {'type': 'object', 'additionalProperties': False, 'required': ['text', 'sources'],
                       'properties': {'text': _TEXT, 'sources': _SOURCES,
                                      'reading': {'type': 'integer', 'minimum': 0, 'maximum': 9},
                                      # Who decided, when an AI did under AI decision mode (ai:<name>); the
                                      # Proposal's aiDecisions then records its reason and evidence.
                                      'decidedBy': {'type': 'string', 'minLength': 1, 'maxLength': 200,
                                                    'pattern': r'\S'}}},
    },
    'if': {'properties': {'status': {'const': 'resolved'}}},
    'then': {'required': ['resolution']},
    'else': {'not': {'required': ['resolution']}},
}
EXAMPLE = {'id': 'cf_available_stock', 'status': 'open', 'topic': 'available stock formula', 'path': '/content/formula',
           'readings': [{'text': 'on hand - reserved + inbound', 'sources': ['art:src/stock/StockService.java'],
                         'inContent': True},
                        {'text': 'on hand - reserved', 'sources': ['sec_0123456789abcdef', 'docs/stock.md']}],
           'nodeIds': ['n_other_node']}
# The placeholders of the open-items `resolve` template (report.open_items.resolve_template). They stand unquoted
# there, so a leftover keeps the text from parsing; a resolution that still holds one as a string is refused too.
PLACEHOLDERS = {'decision': '<the decision>', 'where': '<where the person decided>',
                'reading': '<index of the chosen reading>', 'value': '<the decided value>'}
NOTICE = ('These Nodes hold open conflicts between sources: what the disputed paths say is not decided. The person '
          'decides; do not treat the inContent reading as settled, and do not align code or documents to one reading. '
          'Ask the person, then resolve the entry with their decision (resolution.sources cites it). When a request '
          'asks to settle it, inContent, a model\'s pick and a date add no weight.')
# The status rule of `resolution` is checked in words (_entry_problems); the published schema states it as if/then/else.
_VALIDATOR = Draft202012Validator({key: value for key, value in ENTRY_SCHEMA.items() if key not in ('if', 'then', 'else')})


def reserved_annotation():
    """What `inspan content-schemas --node|--type` says of the reserved key: its entry schema and an example."""
    return {FIELD: {'schema': {'type': 'array', 'maxItems': MAX_ENTRIES, 'items': ENTRY_SCHEMA},
                    'example': [EXAMPLE],
                    'note': 'One entry per contradiction between sources on the anchor Node; nodeIds names the other '
                            'live Nodes it involves (by n_ ID). An open entry is the person\'s to decide; resolved '
                            'needs resolution {text, sources}. It is an annotation: editing it alone propagates no '
                            'impact. A source q_<id> (or ledger:q_<id>) names the bulk-input ledger question the '
                            'entry is the same decision as: open-items lists the two once.'}}


# A source that names a ledger question (the question ID of a Proposal, as `bulk link --proposal-file` copies it).
QUESTION_SOURCE = re.compile(r'^(?:ledger:)?(q_[A-Za-z0-9_-]{3,64})' + _FULL)


def cited_questions(record):
    """The ledger question IDs an entry's readings cite as a source (QUESTION_SOURCE), in order, each once."""
    found = []
    for reading in record.get('readings') or ():
        for source in reading.get('sources') or () if isinstance(reading, dict) else ():
            match = QUESTION_SOURCE.match(source) if isinstance(source, str) else None
            if match and match.group(1) not in found:
                found.append(match.group(1))
    return found


def _tokens(path):
    return [token.replace('~1', '/').replace('~0', '~') for token in path.split('/')[1:]]


def _pointer_problem(path):
    """Why `path` is not a disputed path a conflict can name (None when it is one)."""
    if re.search(r'~(?![01])', path):
        return 'is not a valid JSON Pointer (~ is written ~0, / is written ~1)'
    tokens = _tokens(path)
    if len(tokens) < 2 or tokens[0] != 'content' or not tokens[1]:
        return 'names a field under /content/, such as /content/formula'
    if tokens[1].startswith('x-'):
        return 'names an annotation key (/content/x-*); a conflict disputes what the design says'
    return None


def resolves(node, path):
    """Whether the JSON Pointer `path` names a value of `node` (presence, not truthiness)."""
    value = node
    for token in _tokens(path):
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif isinstance(value, list) and re.fullmatch(r'0|[1-9][0-9]*', token) and int(token) < len(value):
            value = value[int(token)]
        else:
            return False
    return True


def _entry_problems(entry):
    """(pointer under the entry, message) of one entry's shape and its own rules (no lookups in the model)."""
    found = [(''.join(f'/{part}' for part in error.absolute_path), describe(error))
             for error in sorted(_VALIDATOR.iter_errors(entry), key=lambda e: [str(p) for p in e.absolute_path])]
    if found or not isinstance(entry, dict):
        return found
    if entry['status'] == 'resolved' and 'resolution' not in entry:
        found.append(('/resolution', 'a resolved conflict needs resolution {text, sources}: the decision and where '
                                     'the person made it'))
    if entry['status'] == 'open' and 'resolution' in entry:
        found.append(('/resolution', 'an open conflict has no resolution; set status resolved together with it'))
    marked = [i for i, reading in enumerate(entry['readings']) if reading.get('inContent')]
    if len(marked) > 1:
        found.append(('/readings', f'inContent marks readings {marked}; at most one reading is the one content holds'))
    if 'path' in entry:
        problem = _pointer_problem(entry['path'])
        if problem:
            found.append(('/path', f"{entry['path']!r} {problem}"))
    resolution = entry.get('resolution', {})
    reading = resolution.get('reading')
    if reading is not None and reading >= len(entry['readings']):
        found.append(('/resolution/reading', f'{reading} is not the index of one of the {len(entry["readings"])} readings'))
    placeholders = {text.casefold() for text in PLACEHOLDERS.values()}
    for pointer, text in [('/resolution/text', resolution.get('text')),
                          *((f'/resolution/sources/{i}', source) for i, source in enumerate(resolution.get('sources', [])))]:
        if isinstance(text, str) and text.strip().casefold() in placeholders:
            found.append((pointer, f'{text.strip()!r} is a placeholder of the resolve template; write the person\'s '
                                   'decision and where they made it'))
    return found


def conflict_errors(value, node, live_ids=None, own_id=None):
    """[(pointer under /content/x-conflicts, message)] for a whole x-conflicts value on `node` (the Node after the
    write). `live_ids` (None: not checked) are the Node IDs of the final model, which `nodeIds` must name; `own_id`
    is the Node's own ID (default node['id']), which `nodeIds` must not name. An open entry's `path` must resolve in
    `node`."""
    if not isinstance(value, list):
        return [('', f'must be a list of conflict entries (inspan content-schemas shows reservedAnnotations.{FIELD})')]
    if len(value) > MAX_ENTRIES:
        return [('', f'holds {len(value)} entries; a Node keeps at most {MAX_ENTRIES}')]
    own_id = own_id or (node or {}).get('id')
    errors, first = [], {}
    for i, entry in enumerate(value):
        problems = _entry_problems(entry)
        errors += [(f'/{i}{pointer}', message) for pointer, message in problems]
        if not isinstance(entry, dict):
            continue
        entry_id = entry.get('id')
        if isinstance(entry_id, str):
            if entry_id in first:
                errors.append((f'/{i}/id', f'{entry_id!r} repeats /content/{FIELD}/{first[entry_id]}/id'))
            else:
                first[entry_id] = i
        if problems:
            continue
        for at, other in enumerate(entry.get('nodeIds', [])):
            if other == own_id:
                errors.append((f'/{i}/nodeIds/{at}', f'{other} is this Node; nodeIds names the other Nodes involved'))
            elif live_ids is not None and other not in live_ids:
                errors.append((f'/{i}/nodeIds/{at}', f'{other} is no live Node'))
        if entry['status'] == 'open' and 'path' in entry and node is not None and not resolves(node, entry['path']):
            errors.append((f'/{i}/path', f"{entry['path']} does not resolve in this Node; an open conflict names the "
                                         'field it disputes'))
    return errors


def write_errors(before, after, ref=None, live_ids=None, own_id=None):
    """Error lines for an x-conflicts value a Proposal writes or changes, each naming the Node (`ref`, default
    after['id']) and the path as a content error does. A stored value the Proposal leaves as it is is not checked
    here (validation reports it as warnings), so an edit elsewhere in the Node never fails on it."""
    content = after.get('content')
    if not isinstance(content, dict) or FIELD not in content:
        return []
    old = before.get('content') if before else None
    if isinstance(old, dict) and FIELD in old and old[FIELD] == content[FIELD]:
        return []
    ref = ref or after.get('id')
    return [f'{ref}:content:/content/{FIELD}{pointer} (conflict record): {message}'
            for pointer, message in conflict_errors(content[FIELD], after, live_ids, own_id)]


def _overlaps(changed, disputed):
    return changed == disputed or changed.startswith(disputed + '/') or disputed.startswith(changed + '/')


def removed_open(before, after):
    """(id, topic) of open conflicts removed without a well-formed answer or retained entry."""
    kept = {record['id'] for record in read_conflicts(after) if record['state'] != 'malformed'}
    return [(record['id'], record.get('topic')) for record in read_conflicts(before)
            if record['state'] == 'open' and record['id'] not in kept]


def write_warnings(before, after, changed_paths=None, ref=None):
    """Warning lines for one Node a Proposal writes (`before` None for a new one):

    - CONFLICT_LIKE_KEY: it writes an annotation key that looks like a conflict note (CONFLICT_LIKE) instead of an
      x-conflicts entry;
    - OPEN_CONFLICT_REMOVED: an open entry of `before` is gone from `after` (the entry or the whole key removed, or
      its ID changed) instead of being resolved: the person's undecided question would disappear unanswered;
    - DISPUTED_PATH_EDITED: it changes the path (or a part of it) an open entry of `before` disputes and leaves that
      entry as it was, or removes it. `changed_paths` are the JSON Pointers the update's patches write.
    """
    ref = ref or after.get('id')
    content = after.get('content') if isinstance(after.get('content'), dict) else {}
    old = before.get('content') if before and isinstance(before.get('content'), dict) else {}
    warnings = []
    for key in sorted(content):
        if key != FIELD and CONFLICT_LIKE.match(key) and (key not in old or old[key] != content[key]):
            warnings.append(f'{ref}: CONFLICT_LIKE_KEY: /content/{key} looks like a note of conflicting sources; record '
                            f'each contradiction as one {FIELD} entry (topic, readings with sources, inContent) instead '
                            '(inspan content-schemas --node ID or --type TYPE: reservedAnnotations)')
    if before is None:
        return warnings
    kept = {record['id']: record['entry'] for record in read_conflicts(after) if record['state'] != 'malformed'}
    removed_ids = {identifier for identifier, _ in removed_open(before, after)}
    for record in read_conflicts(before):
        if record['state'] != 'open':
            continue
        removed = record['id'] in removed_ids
        if removed:
            warnings.append(f"{ref}: OPEN_CONFLICT_REMOVED: open conflict {record['id']} ({record['topic']!r}) is "
                            'removed unresolved; the person decides it. Keep the entry, or close it as status resolved '
                            'with resolution {text, sources} citing their decision')
        elif kept[record['id']] != record['entry']:
            continue  # the entry changes too: resolved, re-marked or rewritten with the edit
        if record['path'] and any(_overlaps(path, record['path']) for path in changed_paths or ()):
            warnings.append(f"{ref}: DISPUTED_PATH_EDITED: {record['path']} is disputed by open conflict {record['id']} "
                            f"({record['topic']!r}); the person decides it. Resolve {record['id']} with their decision "
                            '(status resolved, resolution.sources citing it), or keep its inContent on the reading the '
                            'content holds after this edit')
    return warnings


def hides_open_conflict(before, after):
    """Whether replacing Node `before` with `after` hides an open entry of `before` without resolving it: the entry
    is gone (the entry or the whole key removed, its ID changed, or it no longer reads as an entry), or it stays
    open with another disputed `path` or with a reading it had dropped or reworded (a reading is kept when one of
    `after`'s has the same text and at least its sources). Resolving it, re-marking inContent, adding a reading or
    a source, and editing `topic` or `nodeIds` do not hide it. A malformed entry is a free note like any other
    x-* key: rewriting it as records or removing it hides no recorded open conflict. The one annotation edit
    Apply flags as destructive_change (apply_engine.removes_design_content)."""
    kept = {record['id']: record for record in read_conflicts(after) if record['state'] != 'malformed'}
    for record in read_conflicts(before):
        if record['state'] != 'open':
            continue
        now = kept.get(record['id'])
        if now is None:
            return True
        if now['state'] != 'open':
            continue
        if now['path'] != record['path']:
            return True
        for reading in record['readings']:
            sources = set(reading.get('sources') or ())
            if not any(other.get('text') == reading.get('text') and sources <= set(other.get('sources') or ())
                       for other in now['readings']):
                return True
    return False


def read_conflicts(node):
    """Every entry of a Node's stored x-conflicts, leniently: [{index, id, state, topic, path, readings, nodeIds,
    resolution, problem, entry}]. `state` is open, resolved or malformed (a broken entry is kept, with the first
    `problem`); a value that is not a list is one malformed record with index None. No Node lookups are made."""
    content = node.get('content') if isinstance(node, dict) else None
    if not isinstance(content, dict) or FIELD not in content:
        return []
    value = content[FIELD]
    if not isinstance(value, list):
        return [{'index': None, 'id': None, 'state': 'malformed', 'topic': None, 'path': None, 'readings': [],
                 'nodeIds': [], 'resolution': None, 'problem': conflict_errors(value, None)[0][1], 'entry': value}]
    records, seen = [], set()
    for i, entry in enumerate(value):
        problems = _entry_problems(entry)
        item = entry if isinstance(entry, dict) else {}
        entry_id = item.get('id') if isinstance(item.get('id'), str) else None
        if not problems and entry_id in seen:
            problems = [('/id', f'{entry_id!r} repeats an earlier entry')]
        seen.add(entry_id)
        text = lambda key: item.get(key) if isinstance(item.get(key), str) else None  # noqa: E731
        readings = [r for r in item.get('readings', []) if isinstance(r, dict)] if isinstance(item.get('readings'), list) else []
        records.append({'index': i, 'id': entry_id, 'state': 'malformed' if problems else item['status'],
                        'topic': text('topic'), 'path': text('path'), 'readings': readings,
                        'nodeIds': [n for n in item.get('nodeIds', []) if isinstance(n, str)]
                        if isinstance(item.get('nodeIds'), list) else [],
                        'resolution': item.get('resolution') if isinstance(item.get('resolution'), dict) else None,
                        'problem': f'{problems[0][0] or "/"}: {problems[0][1]}' if problems else None, 'entry': entry})
    return records


def stored_warnings(nodes):
    """Validation warnings for the stored x-conflicts of `nodes` ({ID: Node}): shape, nodeIds that name no live Node
    (deleted or trashed since) and an open entry whose path no longer resolves. Never errors."""
    warnings = []
    for node_id in sorted(nodes):
        content = nodes[node_id].get('content')
        if isinstance(content, dict) and FIELD in content:
            warnings += [f'{node_id}: /content/{FIELD}{pointer} (conflict record): {message}'
                         for pointer, message in conflict_errors(content[FIELD], nodes[node_id], set(nodes))]
    return warnings


def in_content(record, chars=SHOWN_CHARS):
    """The text of the reading the content holds (inContent), cut to `chars`, or None."""
    text = next((r['text'] for r in record['readings'] if r.get('inContent') and isinstance(r.get('text'), str)), None)
    return text if text is None or len(text) <= chars else text[:chars - 1] + '…'


def conflict_index(nodes, states=('open',)):
    """{Node ID: [(anchor Node ID, record)]}: the entries of `states` each Node is the anchor of, and those whose
    `nodeIds` name it (a reference to a Node that is not in `nodes` is left out). A deprecated anchor's entries are
    not indexed: they leave the design with it."""
    index = {}
    for anchor in sorted(nodes):
        node = nodes[anchor]
        if node.get('lifecycle') == 'deprecated':
            continue
        for record in read_conflicts(node):
            if record['state'] not in states:
                continue
            index.setdefault(anchor, []).append((anchor, record))
            for other in dict.fromkeys(record['nodeIds']):
                if other in nodes and other != anchor:
                    index.setdefault(other, []).append((anchor, record))
    return index


def open_count(index, node_id):
    """How many open entries name `node_id` (as anchor or in nodeIds) in a `conflict_index`."""
    return len(index.get(node_id, ()))


def notice_entries(nodes, node_ids, index=None):
    """[{nodeId, key, conflicts: [{id, topic, path, anchor, inContent}]}] for the Nodes of `node_ids` that an open
    entry names, in the order given; `anchor` is the key (or ID) of the Node that holds the entry."""
    index = conflict_index(nodes) if index is None else index
    found = []
    for node_id in dict.fromkeys(node_ids):
        entries = index.get(node_id)
        if not entries:
            continue
        found.append({'nodeId': node_id, 'key': nodes[node_id].get('key'),
                      'conflicts': [{'id': record['id'], 'topic': record['topic'], 'path': record['path'],
                                     'anchor': nodes[anchor].get('key') or anchor, 'inContent': in_content(record)}
                                    for anchor, record in entries]})
    return found


SHOWN_ENTRIES = 3  # entries per Node a bounded read keeps once whole entries do not fit
CUTS = ('inContent', 'topic', 'entries', 'count')


def fitted_entries(entries, fits):
    """`notice_entries` cut step by step (CUTS) until `fits(entries, cut)` is true: (entries, cut), cut None when
    nothing was cut. The steps drop each entry's inContent text; then its topic too; then keep the first
    SHOWN_ENTRIES entries of each Node (id, path, anchor) and count the rest in `omittedConflicts`; then keep only
    that count (`conflicts: []`). When even the counts do not fit, the counts are returned and the caller's own size
    check refuses."""
    def level(cut):
        drop = {'inContent': ('inContent',)}.get(cut, ('inContent', 'topic'))
        shown = {'entries': SHOWN_ENTRIES, 'count': 0}.get(cut)
        found = []
        for item in entries:
            conflicts = [{key: value for key, value in c.items() if key not in drop} for c in item['conflicts']]
            kept = conflicts if shown is None else conflicts[:shown]
            omitted = len(conflicts) - len(kept)
            found.append({**item, 'conflicts': kept, **({'omittedConflicts': omitted} if omitted else {})})
        return found
    if fits(entries, None):
        return entries, None
    for cut in CUTS:
        found = level(cut)
        if fits(found, cut) or cut == CUTS[-1]:
            return found, cut


def bounded(result, entries, max_chars):
    """`result` with `entries` (notice_entries) under `conflicts`, cut by fitted_entries so the whole stays within
    `max_chars` (json.dumps, ensure_ascii=False) and the cut named in `conflictsCut`; `result` as it is when there are
    none. Content is filled in afterwards, so the conflicts come before any Node body."""
    if not entries:
        return result

    def shaped(found, cut):
        return {**result, 'conflicts': found, **({'conflictsCut': cut} if cut else {})}
    found, cut = fitted_entries(entries, lambda found, cut: len(json.dumps(shaped(found, cut), ensure_ascii=False)) <= max_chars)
    return shaped(found, cut)


def notice(nodes, node_ids, index=None):
    """The OPEN_CONFLICTS notice read commands print on stderr for the Nodes of `node_ids`, or None."""
    entries = notice_entries(nodes, node_ids, index)
    return {'code': 'OPEN_CONFLICTS', 'nodes': entries, 'message': NOTICE} if entries else None
