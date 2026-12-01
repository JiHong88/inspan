"""Unified search of the local GUI: Nodes, registered files, source-document sections, ChangeSets and Edge reasons.

GUI-only: `ModelQuery.search_nodes` and `inspan search` keep their own semantics, so this result
has no CLI twin. One request answers every kind, each row says why it matched (one snippet with
highlight ranges) and carries what the page needs to act on it without another request.

- node: key, title, summary and the VALUES of `content` (string and number leaves; never the keys).
- file: a registered Artifact's path, file name and unit names. Nothing deeper than a unit name.
- section: document path and heading of the bulk index the server was started with (`--ledger/--index`).
  A row carries its document's `fileId` (document Focus).
- change: a ChangeSet record of the snapshot: its ID, its trigger's reason, its approver and the
  review notes (`gui:note:`) of its operations' sourceRefs. Rolled-back attempts and journal-only entries
  have no record and are not here (the list `changes&every=true` has them).
- edge: a readable Edge's reason. A row names its two Nodes.

Terms are NFC-normalised (macOS paths may arrive NFD), casefolded and split on whitespace; a term
matches as a substring because Korean has no word boundaries. Rows that hold every term come
first, rows that hold only some follow with `partial: true`.

The tables (`SearchIndex`) hold normalised strings per snapshot, so a keystroke costs one scan.
"""
import os
import unicodedata

from ..core.model_store import StoreError

KINDS = ('node', 'file', 'section', 'change', 'edge')
TOP = {'node': 8, 'file': 5, 'section': 5, 'change': 5, 'edge': 5}  # rows per group when no kind is asked for
NOTE = 'gui:note:'  # the sourceRefs prefix of a review note (gui_sessions)
PAGE = 20  # default rows of one kind's page
MAX_TERMS = 8
SNIPPET = 120  # characters of a snippet, its ellipses included
LEAD = 30  # characters kept before the first match when a long text is cut
UNITS = 3  # matched unit names a file row lists
LABELS = 5  # bound or reflected Nodes a file or section row lists
NODE_LABEL = ('id', 'key', 'title', 'layer', 'type')
NODE_ROW = ('id', 'key', 'layer', 'type', 'title', 'revision', 'lifecycle')
STATUS_ORDER = {'confirmed': 0, 'suggested': 1}
BLANKS = {9: 32, 10: 32, 13: 32}  # tab and line breaks show as one space; lengths stay the same


def shown(text):
    """The text as the page shows it: NFC, with line breaks as spaces (offsets count code points)."""
    return unicodedata.normalize('NFC', text).translate(BLANKS)


def fold(text):
    """The form two texts are compared in: NFC, then full case folding."""
    return unicodedata.normalize('NFC', text).casefold()


def query_terms(text):
    """Distinct search terms in typed order, at most MAX_TERMS."""
    return list(dict.fromkeys(fold(text).split()))[:MAX_TERMS]


def content_leaves(content):
    """[(JSON pointer, text)] of the string and number leaves of a Node's content; keys, booleans and null never."""
    found, stack = [], [('', content)]
    while stack:
        pointer, value = stack.pop()
        if isinstance(value, str):
            if value.strip():
                found.append((pointer, value))
        elif isinstance(value, bool) or value is None:
            continue
        elif isinstance(value, (int, float)):
            found.append((pointer, str(value)))
        elif isinstance(value, dict):
            stack.extend((f"{pointer}/{str(key).replace('~', '~0').replace('/', '~1')}", item)
                         for key, item in reversed(list(value.items())))
        elif isinstance(value, list):
            stack.extend((f'{pointer}/{index}', item) for index, item in reversed(list(enumerate(value))))
    return found


class Entry:
    """One searchable record.

    `blob` is every folded field joined by line breaks (a term has no whitespace, so it never spans
    two fields); `classes` are the (weight, folded text, shadow) groups a term scores in once each,
    a shadowed group only when the term is not in its shadow (a file's path against its name);
    `fields` are the (name, weight, shown text, folded text, pointer) candidates of the snippet.
    """
    __slots__ = ('blob', 'order', 'key', 'classes', 'fields', 'row', 'layers', 'labels', 'units')

    def __init__(self, order, classes, fields, row, key=None, layers=(), labels=(), units=()):
        self.order, self.classes, self.fields, self.row = order, classes, fields, row
        self.key, self.layers, self.labels, self.units = key, frozenset(layers), labels, units
        self.blob = '\n'.join(field[3] for field in fields)


def _field(name, weight, text, pointer=None):
    text = shown(text)
    return (name, weight, text, text.casefold(), pointer)


def _label(node):
    return {key: node[key] for key in NODE_LABEL}


def node_entries(query):
    """Search entries of the readable Nodes, with their confirmed and suggested Edge counts."""
    counts = {}
    for edge in query.edges.values():
        if edge['status'] in STATUS_ORDER:
            for end in (edge['from'], edge['to']):
                counts.setdefault(end, {'confirmed': 0, 'suggested': 0})[edge['status']] += 1
    entries = []
    for node in query.nodes.values():
        key, title, summary = (_field(name, weight, node.get(name) or '')
                               for name, weight in (('key', 5), ('title', 5), ('summary', 3)))
        leaves = [_field('content', 1, text, pointer) for pointer, text in content_leaves(node.get('content'))]
        classes = ((5, key[3], None), (5, title[3], None), (3, summary[3], None),
                   (1, '\n'.join(leaf[3] for leaf in leaves), None))
        row = {'kind': 'node', **{name: node[name] for name in NODE_ROW},
               'edges': dict(counts.get(node['id'], {'confirmed': 0, 'suggested': 0}))}
        entries.append(Entry((key[3], node['id']), classes, [key, title, summary, *leaves], row, key=key[3],
                             layers=(node['layer'],)))
    return entries


def _bound_nodes(query, artifact):
    """Readable Nodes an Artifact is bound to, each with its distinct relations and their best status."""
    found = {}
    for binding in artifact.get('bindings', ()):
        node = query.nodes.get(binding['nodeId'])
        if node is None:
            continue
        relations = found.setdefault(node['id'], (node, {}))[1]
        known = relations.get(binding['relation'])
        if known is None or STATUS_ORDER.get(binding['status'], 9) < STATUS_ORDER.get(known, 9):
            relations[binding['relation']] = binding['status']
    labels = [{**_label(node), 'bindings': [{'relation': relation, 'status': relations[relation]}
                                            for relation in sorted(relations)]}
              for node, relations in found.values()]
    labels.sort(key=lambda label: (min(STATUS_ORDER.get(item['status'], 9) for item in label['bindings']),
                                   label['key'], label['id']))
    return labels


def file_entries(query):
    """Search entries of the registered Artifacts: path, file name and unit names only."""
    entries = []
    for artifact in query.artifacts.values():
        path = _field('path', 3, artifact['path'])
        name = path[3].rsplit('/', 1)[-1]
        units = [_field('unit', 4, unit['name']) for unit in artifact.get('units', ()) if unit.get('name')]
        labels = _bound_nodes(query, artifact)
        confirmed = sum(any(item['status'] == 'confirmed' for item in label['bindings']) for label in labels)
        classes = ((5, name, None), (4, '\n'.join(unit[3] for unit in units), None), (3, path[3], name))
        row = {'kind': 'file', 'id': artifact['id'], 'path': path[2], 'name': path[2].rsplit('/', 1)[-1],
               'unitTotal': len(units), 'nodeTotal': len(labels),
               'nodeCounts': {'confirmed': confirmed, 'suggested': len(labels) - confirmed},
               **({'condition': artifact['condition'].get('state')} if isinstance(artifact.get('condition'), dict) else {})}
        entries.append(Entry((path[3], artifact['id']), classes, [(path[0], 5, *path[2:]), *units], row,
                             layers={label['layer'] for label in labels}, labels=labels, units=units))
    return entries


def section_entries(query, source_map, app_paths=None):
    """Search entries of the counted sections of a bulk index: document path and heading.

    `source_map` is `ledger.source_map`; a section's Nodes are the ones a live ChangeSet reflected from it
    (`exactNodeIds`, the same Nodes the Source tab calls exact). A file indexed as one whole-file section
    that is also a registered Artifact (a scanned code file) is left to the file group: the same file
    would otherwise answer twice.

    Which file it is, is decided by where it lies, not by how the index spells it: `app_paths` maps a
    whole file's `fileId` to its path under the application folder (None outside it), as
    `gui.overview.bulk_search_sources` reads it from the index root. An index scanned from a subfolder
    of the application or from a folder elsewhere names the same file by another path, or another file
    by the same path. Without `app_paths` the index root is taken to be the application folder.
    """
    whole = {item['fileId'] for item in source_map['files'] if item['split'] == 'whole'}
    registered = {unicodedata.normalize('NFC', artifact['path']) for artifact in query.artifacts.values()}
    entries = []
    for position, section in enumerate(source_map['sections']):
        trail = [shown(part) for part in section['headingPath']]
        heading = _field('heading', 5, ' / '.join(trail))
        path = _field('path', 3, section['path'])
        if section['fileId'] in whole:
            place = (unicodedata.normalize('NFC', section['path']) if app_paths is None
                     else app_paths.get(section['fileId']))
            if place in registered:
                continue
        leaf = trail[-1].casefold() if trail else ''
        labels = [_label(query.nodes[node_id]) for node_id in section['exactNodeIds'] if node_id in query.nodes]
        labels.sort(key=lambda label: (label['key'], label['id']))
        classes = ((5, leaf, None), (3, heading[3] + '\n' + path[3], leaf))
        row = {'kind': 'section', 'id': section['id'], 'fileId': section['fileId'], 'path': path[2], 'heading': heading[2],
               'wholeFile': section['fileId'] in whole, 'state': section['state'], 'nodeTotal': len(labels)}
        entries.append(Entry((path[3], position), classes, [heading, path], row,
                             layers={label['layer'] for label in labels}, labels=labels))
    return entries


def _text(value):
    return value if isinstance(value, str) else ''


def change_entries(query, changes):
    """Search entries of the ChangeSet records ({ID: record}): ID, trigger reason, approver and review notes.

    A row names the readable Nodes of its trigger and of its Node operations, so `layer` keeps a ChangeSet
    with a Node of that layer.
    """
    entries = []
    for change_id, change in changes.items():
        trigger = change.get('trigger') if isinstance(change.get('trigger'), dict) else {}
        approval = change.get('approval') if isinstance(change.get('approval'), dict) else {}
        operations = [op for op in change.get('operations') or () if isinstance(op, dict)]
        named = _field('id', 5, change_id)
        reason = _field('reason', 3, _text(trigger.get('reason')))
        approver = _field('approvedBy', 3, _text(approval.get('approvedBy')))
        notes = [_field('note', 1, ref[len(NOTE):]) for op in operations for ref in op.get('sourceRefs') or ()
                 if isinstance(ref, str) and ref.startswith(NOTE) and ref[len(NOTE):].strip()]
        ids = [*([trigger.get('targetId')] if trigger.get('entity') == 'node' else []),
               *(op.get('targetId') for op in operations if op.get('entity') == 'node')]
        labels = sorted((_label(query.nodes[node_id]) for node_id in dict.fromkeys(ids) if node_id in query.nodes),
                        key=lambda label: (label['key'], label['id']))
        classes = ((5, named[3], None), (3, reason[3], None), (3, approver[3], None), (1, '\n'.join(note[3] for note in notes), None))
        row = {'kind': 'change', 'id': change_id, 'status': change.get('status'), 'createdAt': change.get('createdAt'),
               'appliedAt': change.get('appliedAt'), 'trigger': {'entity': trigger.get('entity'), 'targetId': trigger.get('targetId')},
               'approvedBy': approval.get('approvedBy'), 'operations': len(operations)}
        entries.append(Entry((named[3], change_id), classes, [named, reason, approver, *notes], row, key=named[3],
                             layers={label['layer'] for label in labels}, labels=labels))
    return entries


def edge_entries(query):
    """Search entries of the readable Edges: their reason. A row names its two Nodes."""
    entries = []
    for edge in query.edges.values():
        reason = _field('reason', 3, _text(edge.get('reason')))
        ends = [query.nodes.get(edge['from']), query.nodes.get(edge['to'])]
        if not reason[3].strip() or None in ends:
            continue
        row = {'kind': 'edge', 'id': edge['id'], 'type': edge['type'], 'status': edge['status'], 'from': _label(ends[0]), 'to': _label(ends[1])}
        entries.append(Entry((edge['id'],), ((3, reason[3], None),), [reason], row, layers={end['layer'] for end in ends}))
    return entries


def _stat(path):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (info.st_mtime_ns, info.st_size)


class SearchIndex:
    """Search tables of one GuiContext, rebuilt only when what they were read from changes.

    Nodes and files follow the model cache's generation. Sections also follow the ledger and index
    files (modification time and size), so a keystroke never reads or parses them again. The section
    table needs the ledger's source map, the one expensive read here (it is shared with /api/bulk
    through the server's BulkCache): it is built only for a request that answers the section group,
    and a ledger or index that cannot be read is remembered like a table, not tried on every request.
    """

    def __init__(self):
        self.model = None  # ((generation, snapshotHash), {'node': [...], 'file': [...]})
        self.edges = None  # ((generation, snapshotHash), [...]): built for a request that answers the group `edge`
        self.changes = None  # ((generation, snapshotHash), [...]): built for a request that answers the group `change`
        self.sections = None  # (key, [...] or None, error or None)
        self.built = False  # whether the last `tables` call built anything

    def tables(self, ctx, cache, kinds=KINDS):
        """({kind: entries}, {kind: error}) of the snapshot `cache` holds; a kind missing from both is not available.

        `kinds` are the groups the request answers; the section table is left alone when it is not among them.
        """
        self.built = False
        stamp = (cache.generation, cache.snapshot_hash)
        if self.model is None or self.model[0] != stamp:
            self.model = (stamp, {'node': node_entries(cache.query), 'file': file_entries(cache.query)})
            self.built = True
        tables, errors = dict(self.model[1]), {}
        if 'edge' in kinds:
            if self.edges is None or self.edges[0] != stamp:
                self.edges = (stamp, edge_entries(cache.query))
                self.built = True
            tables['edge'] = self.edges[1]
        if 'change' in kinds:
            if self.changes is None or self.changes[0] != stamp:
                from .history import records
                self.changes = (stamp, change_entries(cache.query, records(ctx, cache)[0].changes))
                self.built = True
            tables['change'] = self.changes[1]
        bulk = getattr(ctx, 'bulk', None)
        if bulk is not None and 'section' in kinds:
            key = (stamp, tuple(str(item) for item in bulk), _stat(bulk[0]), _stat(bulk[1]))
            if self.sections is None or self.sections[0] != key:
                self.sections = None
                try:
                    from .overview import bulk_search_sources
                    data, app_paths = bulk_search_sources(ctx, bulk, ctx.bulk_cache)
                except StoreError:
                    raise  # busy or recovery: the whole request answers as any other read, and nothing is remembered
                except (ValueError, OSError) as exc:  # a moved or invalid ledger must not take Node and file search down
                    self.sections = (key, None, {'code': getattr(exc, 'code', 'INVALID_INPUT'), 'message': str(exc)})
                else:
                    self.sections = (key, section_entries(cache.query, data, app_paths), None)
                self.built = True
            if self.sections[1] is not None:
                tables['section'] = self.sections[1]
            else:
                errors['section'] = self.sections[2]
        return tables, errors


def _offsets(text):
    """For each index of text.casefold() the index of the character it came from, plus the end."""
    table = []
    for index, char in enumerate(text):
        table.extend([index] * len(char.casefold()))
    table.append(len(text))
    return table


def match_ranges(text, folded, terms):
    """Merged [start, end) ranges of every term occurrence, as offsets into the shown `text`."""
    spans = []
    for term in terms:
        start = folded.find(term)
        while start >= 0:
            spans.append((start, start + len(term)))
            start = folded.find(term, start + 1)
    if not spans:
        return []
    if len(folded) != len(text):  # case folding changed a length (ß → ss): map back to the shown text
        table = _offsets(text)
        spans = [(table[start], table[end - 1] + 1) for start, end in spans]
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def cut(text, ranges):
    """(text of at most SNIPPET characters around the first range, ranges moved into it)."""
    if len(text) <= SNIPPET:
        return text, ranges
    room = SNIPPET - 2
    end = min(len(text), max(0, ranges[0][0] - LEAD) + room)
    start = max(0, end - room)
    head, tail = ('…' if start else ''), ('…' if end < len(text) else '')
    moved = [[max(a, start) - start + len(head), min(b, end) - start + len(head)] for a, b in ranges if a < end and b > start]
    return head + text[start:end] + tail, moved


def snippet(entry, terms):
    """The one field that explains the match best: most distinct terms, then the heavier field, then field order."""
    best = None
    for position, (name, weight, text, folded, pointer) in enumerate(entry.fields):
        held = sum(term in folded for term in terms)
        if held and (best is None or (held, weight) > best[0]):
            best = ((held, weight), position)
    if best is None:
        return None
    name, _, text, folded, pointer = entry.fields[best[1]]
    cut_text, ranges = cut(text, match_ranges(text, folded, terms))
    return {'field': name, 'text': cut_text, 'ranges': ranges, **({'pointer': pointer} if pointer is not None else {})}


def scan(entries, terms, layer=None):
    """(full, partial): entries holding every term and entries holding some, each ranked by score then a stable key."""
    full, partial = [], []
    wanted = len(terms)
    for entry in entries:
        blob = entry.blob
        held = [term for term in terms if term in blob]
        if not held or (layer is not None and layer not in entry.layers):
            continue
        score = 0
        for term in held:
            if term == entry.key:
                score += 3  # a term equal to the Node key: 8 with the key's own 5
            for weight, text, shadow in entry.classes:
                if term in text and (shadow is None or term not in shadow):
                    score += weight
        (full if len(held) == wanted else partial).append((-score, entry.order, entry))
    full.sort(key=lambda item: item[:2])
    partial.sort(key=lambda item: item[:2])
    return full, partial


def _row(entry, terms, score, partial, layer):
    row = {**entry.row, 'score': score, 'snippet': snippet(entry, terms)}
    if partial:
        row['partial'] = True
    if row['kind'] == 'file':
        matched = [unit[2] for unit in entry.units if any(term in unit[3] for term in terms)]
        row.update(units=matched[:UNITS], unitMatches=len(matched))
    if row['kind'] not in ('node', 'edge'):  # an Edge row names its two Nodes itself
        labels = entry.labels
        if layer is not None:  # Nodes of the asked layer lead the short list
            labels = sorted(labels, key=lambda label: label['layer'] != layer)
        row['nodes'] = labels[:LABELS]
    return row


def search(tables, errors, text, kind=None, layer=None, limit=PAGE, offset=0):
    """The search result: one group per kind (or the asked kind alone, paged).

    {query, terms, kind, layer, groups: [{kind, available, total, partialTotal, offset, rows, more[, error]}]}.
    `total` counts rows holding every term, `partialTotal` rows holding only some; `more` is how many
    rows follow the ones returned.
    """
    terms = query_terms(text)
    groups = []
    for name in ((kind,) if kind else KINDS):
        group = {'kind': name, 'available': name in tables, 'total': 0, 'partialTotal': 0, 'offset': 0, 'rows': [], 'more': 0}
        if name in errors:
            group['error'] = errors[name]
        if name in tables:
            full, partial = scan(tables[name], terms, layer)
            start, count = (offset, limit) if kind else (0, TOP[name])
            ranked = [(item, False) for item in full[start:start + count]]
            if len(ranked) < count:
                skip = max(0, start - len(full))
                ranked += [(item, True) for item in partial[skip:skip + count - len(ranked)]]
            group.update(total=len(full), partialTotal=len(partial), offset=start,
                         rows=[_row(entry, terms, -score, flag, layer) for (score, _, entry), flag in ranked],
                         more=max(0, len(full) + len(partial) - start - len(ranked)))
        groups.append(group)
    return {'query': text, 'terms': terms, 'kind': kind, 'layer': layer, 'groups': groups}
