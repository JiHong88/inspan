"""Read-only, deterministic Core Query API for Modeling Agents (prototype)."""
from __future__ import annotations
import json
import math
from collections import Counter, defaultdict, deque
from copy import deepcopy
from pathlib import Path
import re
from .resources import schema_directory
from .model_store import decode_json, document_hash, project_access, read_snapshot
from .content_validation import ContentValidator
from .content_shape import content_shape
from .conflict_record import ENTRY_SCHEMA as CONFLICT_ENTRY, FIELD as CONFLICT_FIELD, bounded as bounded_conflicts, \
    notice_entries, reserved_annotation as conflict_annotation
from .important import reserved_annotation as important_annotation
from .not_in_code import reserved_annotation as not_in_code_annotation
from .inferred_record import standing, STANDING_RANK, open_inferred, reserved_annotation as inferred_annotation
from .validate import compact_broken, compact_detached, partition_snapshot

def reserved_annotations():
    """The reserved annotation keys `content-schemas --node|--type` describes: x-conflicts, x-important and
    x-notInCode."""
    from .draft_hold import reserved_annotation as hold_annotation
    from .skeleton import reserved_annotation as skeleton_annotation
    return {**conflict_annotation(), **important_annotation(), **not_in_code_annotation(),
            **inferred_annotation(), **hold_annotation(), **skeleton_annotation()}


# Bundled documents a Modeling Agent writes or reads; `inspan schema <name>` prints them.
MODELING_SCHEMAS = {'proposal': 'proposal.schema.json', 'node': 'node.schema.json',
                    'edge': 'edge.schema.json', 'view': 'view.schema.json', 'answers': 'answers.schema.json'}
LAYERS = tuple(f'L{i}' for i in range(7))
_WORD = re.compile(r'\w+')


# A sequential key (DOM-001) or a hashed one (DOM-3F9A, keyScheme hashed); node.schema.json has the same rule.
NODE_KEY = re.compile(r'[A-Z][A-Z0-9]*-(?:[0-9]{3,}|[0-9A-F]{4,64})')


class InputFileError(ValueError):
    """A named input file (Proposal, ledger, index, ...) is missing: INVALID_INPUT, not a store error."""


def read_input(path):
    """The bytes of one input document; a missing file is the caller's input problem (INVALID_INPUT)."""
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        raise InputFileError(f'input file not found: {path}') from None
    except IsADirectoryError:
        raise InputFileError(f'input path is a folder, not a file: {path}') from None


def load(path):
    """A JSON document the package or the Core reads (bundled schemas too); OS errors stay store errors."""
    return decode_json(Path(path).read_bytes())


def load_input(path):
    """A JSON document the user named (--input, ledger, index): a missing file is INVALID_INPUT."""
    return decode_json(read_input(path))


def artifact_path(app_root, value):
    """A registered-path filter from what a user typed: `./a/b.py`, `a/b/`, or an absolute path in the app.

    Leading `./` and a trailing `/` are dropped and an absolute path inside the application root
    becomes relative; `.` (or the root itself) selects every file. The result must still be a
    normalized portable relative path (INVALID_FILE_PATH otherwise, as for implementation-check),
    so `..` or a path outside the application is refused instead of matching nothing.
    """
    from .file_fingerprint import FingerprintError, relative_file_path
    if not isinstance(value, str) or not value:
        raise FingerprintError('INVALID_FILE_PATH', 'an explicit relative file path is required')
    text = value
    if Path(text).is_absolute():
        app = Path(app_root).absolute()
        candidate = Path(text).absolute()
        for base, path in ((app, candidate), (app.resolve(), candidate.resolve())):
            try:
                text = path.relative_to(base).as_posix()
                break
            except ValueError:
                continue
        else:
            raise FingerprintError('INVALID_FILE_PATH', f'path is outside the application root {app}: {value}')
    while text.startswith('./'):
        text = text[2:]
    text = text.rstrip('/')
    if text in ('', '.'):
        return ''
    return relative_file_path(text)


class NotFoundError(KeyError):
    """An ID the caller asked for does not exist: INVALID_INPUT in the CLI, 404 NOT_FOUND in the GUI.

    It stays a KeyError so existing `except KeyError` callers keep working, and prints its message
    without the quotes str(KeyError) adds.
    """

    def __str__(self):
        return self.args[0] if self.args and isinstance(self.args[0], str) else super().__str__()


def bundled_schema(name):
    """One modeling schema (the Proposal schema holds both the ordinary and the replace_* repair form)."""
    if name not in MODELING_SCHEMAS:
        raise ValueError(f'unknown schema {name}; use one of {", ".join(MODELING_SCHEMAS)}')
    return decode_json((schema_directory() / MODELING_SCHEMAS[name]).read_bytes())


def schema_definition(name, definition):
    """One `$defs` entry of a modeling schema with the `$defs` it references, so its `$ref`s still resolve."""
    schema = bundled_schema(name)
    defs = schema.get('$defs') or {}
    if definition not in defs:  # the operation's action name (update_node) names its entry (updateNode) too
        definition = re.sub(r'_([a-z])', lambda m: m.group(1).upper(), definition)
    if definition not in defs and definition in (schema.get('properties') or {}):
        # A top-level field (questions, operations, assumptions): its schema, with the $defs it references.
        # The field's own $defs move to the top level, so every $ref of the printed schema resolves in it.
        own = f'#/properties/{definition}/$defs/'
        field = json.loads(json.dumps(schema['properties'][definition]).replace(own, '#/$defs/'))
        nested = field.pop('$defs', None) or {}
        kept = {}
        pending = _local_refs(field) + [ref for value in nested.values() for ref in _local_refs(value)]
        while pending:
            current = pending.pop()
            if current not in kept and current in defs and current not in nested:
                kept[current] = defs[current]
                pending.extend(_local_refs(defs[current]))
        merged = {**{key: kept[key] for key in defs if key in kept}, **nested}
        required = 'required' if definition in schema.get('required', []) else 'optional'
        comment = f'top-level field {definition} of a {name} ({required})'
        if field.get('$comment'):
            comment += f": {field.pop('$comment')}"
        return {'$schema': schema.get('$schema'), '$comment': comment, **field, **({'$defs': merged} if merged else {})}
    if definition not in defs:
        hint = ''
        if name == 'proposal' and ('edge' in definition.lower() or 'link' in definition.lower()):
            hint = ('; an Edge is created with linkNodes (action link_nodes), changed with updateEdge and removed '
                    'with unlinkNodes')
        fields = ', '.join(sorted(schema.get('properties') or {}))
        raise ValueError(f'schema {name} has no $defs entry {definition!r}{hint}; use one of '
                         f'{", ".join(sorted(defs)) or "(none)"}' + (f', or a top-level field: {fields}' if fields else ''))
    kept, pending = {}, [definition]
    while pending:
        current = pending.pop()
        if current in kept:
            continue
        kept[current] = defs[current]
        pending.extend(_local_refs(defs[current]))
    return {'$schema': schema.get('$schema'), '$ref': f'#/$defs/{definition}',
            '$defs': {key: kept[key] for key in defs if key in kept}}


def shape_line(schema, omitted_also, full):
    """A content_shape line with what it leaves out and where the full rule is said on the same line."""
    line, omitted = content_shape(schema)
    told = [f'not shown: {", ".join(omitted)}'] if omitted else []
    told += [f'also checked: {", ".join(omitted_also)}'] if omitted_also else []
    return f'{line}  [{"; ".join(told + [full])}]' if told else line


# A valid example of each content field a first Proposal tends to get wrong (a list value typed "string[]", a null
# value typed "string"): {schema key: {field: [example item]}}. A view of what the schema accepts, never the
# contract; tests/test_types_content.py checks each example against its schema.
CONTENT_EXAMPLES = {
    'core.business-rule@0.0.1': {
        'parameters': [
            {'name': 'maxTitleLength', 'value': 120, 'type': 'integer', 'unit': 'characters'},
            {'name': 'cutoverDate', 'value': '2026-01-31', 'type': 'date'},
            {'name': 'priorities', 'value': ['low', 'normal', 'high'], 'type': 'enum',
             'description': 'a list: type enum, never string[]'},
            {'name': 'dueDate', 'value': None, 'description': 'null: no type'},
        ],
    },
}


def content_examples(keys):
    """{schema key: {field: [example]}} of CONTENT_EXAMPLES for the schema keys given (schemaId@version)."""
    return {key: deepcopy(CONTENT_EXAMPLES[key]) for key in keys if key in CONTENT_EXAMPLES}


def types_content(catalog, layers, unlisted, validator):
    """`inspan types --content`: what writing a Node needs, in one read; a view, never the validation contract."""
    named = {}  # schema key -> the first type bound to it (in layer order), for the pointer to its full rule
    for entries in layers.values():
        for item in entries:
            if item['contentSchema']:
                named.setdefault(item['contentSchema'], item['type'])
    shapes = {}
    for key, kind in named.items():
        schema_id, version = key.split('@')
        rule = validator.catalog[(schema_id, version)]
        shapes[key] = shape_line(rule['schema'], [check['id'] for check in rule['checks']],
                                  f'full rule: inspan content-schemas --type {kind}')

    def line(item):
        count = f'; {item["nodes"]} node{"s" if item["nodes"] != 1 else ""}' if item['nodes'] else ''
        text = item['description'] or (f'alias of {item["aliasOf"]}' if item['aliasOf'] else
                                       'bound in this project, not in the catalog')
        return f'{item["type"]} ({item["contentSchema"] or "no content schema"}{count}): {text}'
    return {'kind': 'type_content',
            'contentShapes': shapes,
            'contentExamples': content_examples(shapes),
            'edgeTypes': dict(catalog.get('edgeTypes', {})),
            'conflictEntry': shape_line(CONFLICT_ENTRY, [],
                                         f'{CONFLICT_FIELD} holds a list of these; full rule: inspan content-schemas '
                                         '--type TYPE (reservedAnnotations)'),
            'layers': {name: [line(item) for item in entries] for name, entries in layers.items()},
            'typesNotInCatalog': unlisted,
            'notes': ['A view of the content rules, not the contract: validate-proposal and change check the JSON '
                      'Schema of inspan content-schemas, including what a line marks "not shown".',
                      'A line reads: name required, name? optional, a|b one of, [T](min..max) a list, x-* other keys '
                      'start with x-, ... any other key.',
                      'An Edge from=A to=B reads "A needs B" (edgeTypes); which relation fits: inspan agent show '
                      'modeling --section edges.',
                      'The type catalog is advisory: any ^[a-z][a-z0-9_]*$ type is accepted.']}


PROPOSAL_EXAMPLE = {
    'kind': 'proposal_example',
    'notes': [
        'questions is required: [] when nothing is open; a question is {"id": "q_<3-64>", "text": ..., "blocking": '
        'true|false, "relatedOpIds": [...]}, and status needs_clarification needs one',
        'opId is op_<1-64 letters, digits, _ or -> (op_link_1), tempId tmp:<letter><2-63>; a later operation names a new Node by '
        'its tempId, an existing one by its n_ ID and revision (inspan get KEY ... --brief)',
        'basis: user_explicit | source_explicit | inferred; a user_explicit link compiles to a confirmed Edge, an '
        'inferred one to a suggested Edge',
        'content of a new Node: inspan types --content TYPE... once, naming each type you create (content-schemas --type '
        'TYPE for the full rule; keys outside its schema start with x-); an '
        'update_node change is a JSON Patch on /content..., /title or /summary with expectedRevision from inspan get KEY '
        '--brief (inspan get KEY --path /content/<key> --as-update prints the whole update_node with the current value)',
        'keep it small: an update_node carries only the changes this request makes (one JSON Patch per changed path; '
        'append to a list with /content/<key>/-), never the whole content or a rewritten description; summary and each '
        'reason are one short sentence that cites the request (e.g. "Ticket t05 asks for search"), not its text '
        'restated; a Node summary holds at most 300 characters',
        'one operation: inspan schema proposal --def <name> (createNode, linkNodes, updateNode, updateEdge, ...)',
        'n_existing_screen stands for a Node already in the model: replace it with a real n_ ID (inspan get KEY ... '
        '--brief) or drop op_link_1 and op_screen_text, else validate-proposal reports a nonexistent node',
        'apply it in one step: inspan change design/<name>.proposal.json (exit 4: a person must approve)'],
    'proposal': {
        'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_example_change', 'status': 'ready',
        'summary': 'What this change does and why, in one or two sentences.', 'questions': [],
        'operations': [
            {'opId': 'op_new_rule', 'action': 'create_node', 'tempId': 'tmp:new_rule', 'basis': 'user_explicit',
             'reason': 'The user asked for it.',
             'node': {'layer': 'L1', 'type': 'business_rule', 'title': 'Rule title',
                      'summary': 'One or two sentences.', 'content': {'description': 'The rule, restated.'}}},
            {'opId': 'op_link_1', 'action': 'link_nodes', 'basis': 'inferred',
             'reason': 'The screen applies this rule.', 'from': 'n_existing_screen', 'to': 'tmp:new_rule',
             'type': 'depends_on'},
            {'opId': 'op_screen_text', 'action': 'update_node', 'nodeId': 'n_existing_screen', 'expectedRevision': 1,
             'basis': 'user_explicit', 'reason': 'The screen now shows the rule.',
             'changes': [{'op': 'replace', 'path': '/content/description', 'value': 'New description.'}]}]}}


def _local_refs(value):
    """Names in `"$ref": "#/$defs/<name>"` anywhere inside `value`."""
    if isinstance(value, dict):
        ref = value.get('$ref')
        found = [ref[len('#/$defs/'):]] if isinstance(ref, str) and ref.startswith('#/$defs/') else []
        return found + [name for item in value.values() for name in _local_refs(item)]
    if isinstance(value, list):
        return [name for item in value for name in _local_refs(item)]
    return []


def text_terms(text):
    """Casefolded word terms for ranking; punctuation splits, digits-only and one-letter words drop."""
    terms = []
    for word in _WORD.findall(text.casefold()):
        if len(word) > 1 and not word.isdigit() and word not in terms:
            terms.append(word)
    return terms


def term_score(terms, title, text):
    """search's ranking: 5 per term found in the title, 1 per term found in the other text."""
    title, text = title.casefold(), text.casefold()
    return sum((5 if t in title else 0) + (1 if t in text else 0) for t in terms)


# Korean particles and verb endings a ticket sentence attaches to a noun ("작업관리자를", "배정한다"): task terms
# strip the longest one that leaves a stem, so the stem matches the model's text ("팀으로" -> "팀").
_KO_ENDINGS = tuple(sorted((
    '에서는', '으로는', '에게서', '까지는', '부터는', '에서도', '으로도', '이라는', '이라고', '해야', '하도록',
    '에서', '으로', '에게', '까지', '부터', '처럼', '보다', '에는', '이나', '이며', '이고', '라는', '라고', '이라',
    '한다', '하는', '된다', '되는', '하면', '했다', '하여', '해서', '하고', '되면', '됐다', '되어', '시킨다', '한',
    '들은', '들을', '들이', '들의', '들도', '를', '을', '은', '는', '이', '가', '의', '에', '로', '와', '과',
    '도', '만', '들', '함', '됨'), key=len, reverse=True))
# A one-letter ending that also ends many nouns (경로, 과정이) strips only from a word that keeps two letters; the
# pure case particles (을 를 은 는 에) and the longer endings may leave one ("팀을" -> "팀"); 의 ends many nouns
# (문의, 회의, 정의), so it keeps two.
_KO_STEM = {e: 2 for e in ('이', '가', '의', '로', '와', '과', '도', '만', '들', '함', '됨', '한')}
_HANGUL = re.compile(r'[\uac00-\ud7a3]')
TASK_TERMS = 200  # distinct terms a task text contributes; a long ticket keeps its first ones
TASK_SMALL_MODEL = 4  # below this many live Nodes no term is too common to count
# A Node key written in a task text: the whole token (NODE_KEY unanchored would cut DOM-123A to DOM-123).
TASK_KEY = re.compile(r'(?<![A-Za-z0-9_-])[A-Z][A-Z0-9]*-(?:[0-9]{3,}|[0-9A-F]{4,64})(?![A-Za-z0-9_-])')
TASK_SEEDS, TASK_NEIGHBOURS, TASK_CHARS = 8, 8, 6000  # task_subgraph: seeds, neighbours, content characters
TASK_KEY_SCORE = 20  # a Node key written in the task text
TASK_TERMS_SHOWN, TASK_MATCHED_SHOWN = 30, 6  # terms and per-seed matched terms the result lists


def task_terms(text):
    """`text_terms` of a task (ticket) text plus each Korean word's stem without its particle or ending, distinct,
    in first-seen order, at most TASK_TERMS."""
    terms = []
    for word in text_terms(text):
        candidates = [word]
        if _HANGUL.search(word[-1:]):
            ending = next((e for e in _KO_ENDINGS if word.endswith(e) and len(word) - len(e) >= _KO_STEM.get(e, 1)), None)
            if ending:
                candidates.append(word[:-len(ending)])
        for term in candidates:
            if term not in terms:
                terms.append(term)
        if len(terms) >= TASK_TERMS:
            break
    return terms[:TASK_TERMS]


def matching(watches, paths):
    if not watches or paths is None:
        return True
    return any(p == w or p.startswith(w + '/') or w.startswith(p + '/') for p in paths for w in watches)


class BrokenRecordError(ValueError):
    """The ID names a record that is broken in the store (BROKEN_RECORD, exit 2 in the CLI).

    It is not a missing ID: the file is there but cannot be read as a valid record. The
    message names the file and its first error; `inspan validate` lists every error.
    """
    code = 'BROKEN_RECORD'

    def __init__(self, entry):
        self.entry = entry
        first = compact_broken(entry)['error']
        super().__init__(f'{entry["entity"]} {entry["id"]} is broken ({entry["cause"]}) in {entry["path"]}: {first}; '
                         'run inspan validate')

    def as_dict(self):
        entry = self.entry
        return {'code': self.code, 'message': str(self), 'entity': entry['entity'], 'id': entry['id'],
                'path': entry['path'], 'cause': entry['cause'], 'errors': entry['errors']}


class ModelQuery:
    """Reads over the readable records of one snapshot.

    Broken records (invalid JSON, schema failure, duplicate id or key) are kept out of the
    tables and listed in `broken`; Edges whose endpoint is missing or broken are in `detached`
    and never traversed. Asking for a broken ID raises BrokenRecordError. Nothing is repaired.
    """

    def __init__(self, project):
        self.project = Path(project)
        with project_access(project, mode='read') as root:
            self._initialize(read_snapshot(root))

    @classmethod
    def from_snapshot(cls, snapshot, partition=None):
        """`partition` (validate.check_snapshot or partition_snapshot of the same bytes) skips the record pass."""
        query = cls.__new__(cls)
        query.project = None
        query._initialize(snapshot, partition)
        return query

    def _initialize(self, snapshot, partition=None):
        self.config = decode_json(snapshot['config.json'])  # an unreadable config is a whole-store failure
        self.partition = partition if partition is not None else partition_snapshot(snapshot)
        tables = self.partition.tables
        self.nodes, self.edges, self.views = tables['node'], tables['edge'], tables['view']
        self.artifacts, self.trash = tables['artifact'], tables['trash']
        self.broken, self.detached = self.partition.broken, self.partition.detached

    def _missing(self, entity, identifier, message):
        entry = self.partition.find(entity, identifier)
        if entry is not None:
            raise BrokenRecordError(entry)
        if entity == 'node':
            holders = self.alias_holders(identifier) if isinstance(identifier, str) else []
            message += (f'; it is a former key (keyAliases) of {", ".join(holders)}: name one by its ID'
                        if len(holders) > 1 else self._trash_hint(identifier))
        raise NotFoundError(message)

    def _trash_hint(self, ref):
        """'; it is in the trash ...' when a trashed Node has this ID, key or former key (keyAliases), else ''."""
        for entry in self.trash.values():
            node = entry.get('node') or {}
            if ref in (node.get('id'), node.get('key')) or ref in node.get('keyAliases', ()):
                return (f'; it is in the trash as {entry["id"]}: inspan trash {entry["id"]} shows it, '
                        f'inspan restore {entry["id"]} --out restore-prepared.json prepares restoring it as draft')
        return ''

    def node_id(self, ref):
        """The Node ID for an ID, a Node key (FEAT-001) or a former key (keyAliases); anything else comes back unchanged.

        Keys are unique among live Nodes, so a key names one Node. A key no live Node holds
        names the one Node that lists it in keyAliases (a rekey repair moved it there); a key
        always beats an alias, and an alias several Nodes list names none. An unknown value is
        returned as is so the caller's lookup raises its usual error and hints.
        """
        if ref is None or ref in self.nodes or not NODE_KEY.fullmatch(ref):
            return ref
        found = [n['id'] for n in self.nodes.values() if n.get('key') == ref]
        if not found:
            found = [n['id'] for n in self.nodes.values() if ref in n.get('keyAliases', ())]
        return found[0] if len(found) == 1 else ref

    def alias_holders(self, ref):
        """Sorted IDs of the live Nodes that list `ref` in keyAliases (a former key of theirs)."""
        return sorted(n['id'] for n in self.nodes.values() if ref in n.get('keyAliases', ()))

    def former_key_warning(self, ref):
        """A KEY_ALIAS_SHARED warning when `ref` is a live Node's key and also a former key of other live Nodes, else None.

        After a rekey the kept Node holds the shared key and the rekeyed one lists it in keyAliases, so a
        reference written on the rekeyed Node's branch now reads the kept Node: the reader is told so.
        """
        if not isinstance(ref, str) or not NODE_KEY.fullmatch(ref):
            return None
        holder = next((n['id'] for n in self.nodes.values() if n.get('key') == ref), None)
        others = [nid for nid in self.alias_holders(ref) if nid != holder]
        if holder is None or not others:
            return None
        named = ', '.join(f'{nid} (now {self.nodes[nid]["key"]})' for nid in others)
        return {'code': 'KEY_ALIAS_SHARED', 'key': ref, 'nodeId': holder, 'formerKeyOf': others,
                'message': f'{ref} is the key of {holder}, which this read uses; it is also the former key (keyAliases) '
                           f'of {named}. Name that Node by its new key or its ID.'}

    def reference(self, node_id):
        """ok, broken or missing for one Node reference."""
        return self.partition.reference(node_id)

    def annotations(self, node_ids=None):
        """brokenRecords/detachedEdges for a list output, empty for a healthy store.

        With `node_ids`, only detached Edges touching those Nodes are named.
        """
        out = {}
        if self.broken:
            out['brokenRecords'] = [compact_broken(e) for e in self.broken]
        detached = [compact_detached(d) for d in self.detached.values()
                    if node_ids is None or {d['edge']['from'], d['edge']['to']} & set(node_ids)]
        if detached:
            out['detachedEdges'] = detached
        return out

    def incomplete(self, node_ids):
        """What a traversal over `node_ids` could not follow, or None.

        detachedEdgeIds: readable Edges to a broken or missing Node; brokenNodeIds: the broken
        ones among those Nodes; brokenEdgeIds: broken Edge records that touch `node_ids`, or
        whose endpoints cannot be read at all (they may touch them).
        """
        ids = set(node_ids)
        touched = sorted((d for d in self.detached.values() if {d['edge']['from'], d['edge']['to']} & ids),
                         key=lambda d: d['id'])
        edges = sorted({e['id'] for e in self.broken if e['entity'] == 'edge' and
                        ({'from', 'to'} - e['hint'].keys() or {e['hint']['from'], e['hint']['to']} & ids)})
        if not touched and not edges:
            return None
        broken = sorted({nid for d in touched for nid in d['nodeIds'] if self.partition.find('node', nid)})
        return {'brokenNodeIds': broken, 'detachedEdgeIds': [d['id'] for d in touched], 'brokenEdgeIds': edges}

    def get_node(self, node_id):
        if node_id not in self.nodes:
            self._missing('node', node_id, f'unknown node {node_id}')
        return self.nodes[node_id]

    def get_edge(self, edge_id):
        if edge_id in self.detached:
            return self.detached[edge_id]['edge']  # readable; only left out of traversal
        if edge_id not in self.edges:
            hint = '; that is a Node ID: use inspan get' if edge_id in self.nodes else ''
            self._missing('edge', edge_id, f'unknown edge {edge_id}{hint}')
        return self.edges[edge_id]

    def get_config(self):
        return self.config

    def get_types(self, layer=None, content=False):
        """The advisory type catalog per layer with descriptions, this project's content-schema bindings and usage counts.

        `content` gives the authoring view instead (types_content): every bound content rule as one line, the Edge
        types, the conflict entry and one line per type, in one read; a type name (or a list of them) as `content`
        narrows it to those types, the shared parts once (ValueError for a type no layer lists, binds or uses)."""
        if layer is not None and layer not in LAYERS:
            raise ValueError(f'layer must be one of {", ".join(LAYERS)}')
        catalog = decode_json((schema_directory() / 'type-catalog.json').read_bytes())
        bindings = ContentValidator(self.config).bindings
        used = Counter((n['layer'], n['type']) for n in self.nodes.values())
        aliases, descriptions = catalog.get('aliases', {}), catalog.get('descriptions', {})

        def entry(pair, listed):
            key = bindings.get(pair)
            return {'type': pair[1], 'description': descriptions.get(pair[1]) if listed else None,
                    'contentSchema': f'{key[0]}@{key[1]}' if key else None,
                    'aliasOf': aliases.get(pair[1]), 'nodes': used[pair], 'inCatalog': listed}
        layers = {}
        for name in LAYERS if layer is None else (layer,):
            listed = catalog['layers'].get(name, [])
            # Bound but not listed types are shown too; a project may bind its own types.
            extra = sorted(kind for lay, kind in bindings if lay == name and kind not in listed)
            layers[name] = [entry((name, kind), True) for kind in listed] + [entry((name, kind), False) for kind in extra]
        unlisted = [{'layer': lay, 'type': kind, 'nodes': count,
                     'contentSchema': '@'.join(bindings[(lay, kind)]) if (lay, kind) in bindings else None}
                    for (lay, kind), count in sorted(used.items())
                    if (layer is None or lay == layer) and kind not in catalog['layers'].get(lay, [])]
        if isinstance(content, (str, list, tuple)):
            names = [content] if isinstance(content, str) else list(content)
            for name in names:
                if not any(item['type'] == name for entries in layers.values() for item in entries) and \
                        not any(item['type'] == name for item in unlisted):
                    raise ValueError(f'unknown type {name}' + (f' in {layer}' if layer else '')
                                     + ': inspan types --content lists every type')
            layers = {name: [item for item in entries if item['type'] in names] for name, entries in layers.items()}
            layers = {name: entries for name, entries in layers.items() if entries}
            unlisted = [item for item in unlisted if item['type'] in names]
        if content:
            return types_content(catalog, layers, unlisted, ContentValidator(self.config))
        return {'kind': 'type_catalog', 'description': catalog['description'], 'layers': layers,
                'typesNotInCatalog': unlisted,
                'notes': ['The catalog is advisory: any ^[a-z][a-z0-9_]*$ type is accepted; inspan quality warns on unknown types.',
                          'contentSchema is the content rule bound to (layer, type) in this project; null means unmapped content.']}

    def get_content_schemas(self, node_id=None, node_type=None, layer=None):
        """Read built-in rules, effective bindings, and optional Node diagnostics.

        `node_type` (with an optional `layer`) narrows the answer to the bindings of that type and the schemas they
        name: what a new Node of that type must hold, without the whole catalog."""
        validator = ContentValidator(self.config)
        result = validator.describe()
        if node_type is not None or layer is not None:
            if node_id is not None:
                raise ValueError('give --node or --type/--layer, not both')
            bindings = [b for b in result['policy']['bindings']
                        if (node_type is None or b['type'] == node_type) and (layer is None or b['layer'] == layer)]
            named = {(b['schemaId'], b['version']) for b in bindings}
            narrowed = {'bindings': bindings, 'unmappedContent': result['policy']['unmappedContent'],
                        'schemas': [s for s in result['catalog'] if (s['schemaId'], s['version']) in named],
                        'reservedAnnotations': reserved_annotations()}
            examples = content_examples(sorted(f'{key[0]}@{key[1]}' for key in named))
            if examples:
                narrowed['examples'] = examples
            if not bindings:
                narrowed['note'] = (f"no content schema is bound to {node_type or 'any type'}"
                                    f"{' in ' + layer if layer else ''}: its content is not schema-checked "
                                    f"(unmappedContent: {result['policy']['unmappedContent']}); inspan types lists "
                                    "the types")
            return narrowed
        if node_id is not None:
            node = self.get_node(node_id)
            content, errors, warnings = validator.validate(node)
            # `node` first, with `binding`: the catalog below lists what CAN be bound, not what is.
            binding = validator.binding(node)
            result = {'node': {'nodeId': node_id, 'revision': node['revision'], 'binding': binding,
                               'contentValidation': content, 'errors': errors, 'warnings': warnings},
                      'reservedAnnotations': reserved_annotations(), **result}
            if binding.get('bound'):
                # The bound schema itself, not the catalog of what could be bound.
                result['schema'] = next((s for s in result.pop('catalog')
                                         if (s['schemaId'], s['version']) == (binding['schemaId'], binding['version'])),
                                        None)
                result.pop('policy')
                examples = content_examples([f"{binding['schemaId']}@{binding['version']}"])
                if examples:
                    result['examples'] = examples
        return result

    def get_trash(self, trash_id=None):
        if trash_id is None:
            return list(self.trash.values())
        if trash_id not in self.trash:
            self._missing('trash', trash_id, f'unknown trash entry {trash_id}')
        return self.trash[trash_id]

    def get_view(self, view_id):
        if view_id not in self.views:
            hint = (f'; that is a Node ID: inspan views --node {view_id} lists the Views that reference it'
                    if view_id in self.nodes else '')
            self._missing('view', view_id, f'unknown view {view_id}{hint}')
        return self.views[view_id]

    def get_views(self, node_id=None):
        if node_id is not None:
            self.get_node(node_id)
        return [view for view in self.views.values() if node_id is None or
                any(node_id in section['nodeIds'] for section in view['sections'])]

    def list_nodes(self, layer=None, type=None, lifecycle=None):
        return [n for n in self.nodes.values() if
                (layer is None or n['layer'] == layer) and
                (type is None or n['type'] == type) and
                (lifecycle is None or n['lifecycle'] == lifecycle)]

    def get_artifact(self, artifact_id):
        if artifact_id not in self.artifacts:
            registered = next((a['id'] for a in self.artifacts.values() if a['path'] == artifact_id), None)
            hint = (f'; that is the registered path of {registered}' if registered else
                    f'; it looks like a file path: inspan artifacts --path {artifact_id} lists registered files under it'
                    if '/' in artifact_id or '.' in artifact_id else '')
            self._missing('artifact', artifact_id, f'unknown artifact {artifact_id}{hint}')
        return self.artifacts[artifact_id]

    def get_artifacts(self, node_id=None, path=None, bound=None):
        """Registered files, optionally bound to a Node, at or under a path, or with/without bindings.

        `path` is a registered relative path or a folder prefix (see artifact_path); it matches the
        file itself and every registered file below it. `bound` True keeps files with a binding,
        False the unbound ones.
        """
        if node_id is not None:
            self.get_node(node_id)
        if bound is not None and type(bound) is not bool:
            raise ValueError('bound must be true, false or omitted')
        folder = None if path in (None, '') else path.rstrip('/') + '/'
        return [item for item in self.artifacts.values() if
                (path in (None, '') or item['path'] == path or item['path'].startswith(folder)) and
                (bound is None or bool(item['bindings']) is bound) and
                (node_id is None or any(b['nodeId'] == node_id for b in item['bindings']))]

    def get_code_targets(self, node_id, changed_paths=None):
        """Files and units bound to one Node, ordered for "where to look" — never proof.

        With changed_paths, bindings whose nodePath overlaps a changed path come first
        (`match: path`), then bindings without a nodePath (`unscoped`), then bindings scoped
        to other paths (`other_path`). Nothing is filtered out: narrowing must not hide code.
        """
        self.get_node(node_id)
        if changed_paths is not None:
            if not isinstance(changed_paths, (list, tuple)) or not all(
                    isinstance(p, str) and p.startswith('/') for p in changed_paths):
                raise ValueError('changed paths must be JSON pointers starting with /')
            changed_paths = list(changed_paths)
        rank = {'path': 0, 'unscoped': 1, 'other_path': 2, None: 0}
        targets = []
        for artifact in self.artifacts.values():
            units = {unit['id']: unit for unit in artifact.get('units', [])}
            for index, binding in enumerate(artifact['bindings']):
                if binding['nodeId'] != node_id:
                    continue
                node_path = binding.get('nodePath')
                if changed_paths is None:
                    match = None
                elif node_path is None:
                    match = 'unscoped'
                else:
                    match = 'path' if matching([node_path], changed_paths) else 'other_path'
                unit = units.get(binding.get('unitId'))
                targets.append({
                    'artifactId': artifact['id'], 'artifactRevision': artifact['revision'], 'path': artifact['path'],
                    'bindingIndex': index, 'relation': binding['relation'], 'status': binding['status'],
                    'reason': binding['reason'], 'scope': 'unit' if unit else 'file',
                    'unit': deepcopy(unit), 'nodePath': node_path, 'match': match,
                    # A dead or stale file (the Artifact's condition) says so next to each of its links.
                    **({'condition': deepcopy(artifact['condition'])} if 'condition' in artifact else {}),
                    # A partial, mismatched or broken implementation (the binding's gap) says so too.
                    **({'gap': deepcopy(binding['gap'])} if 'gap' in binding else {}),
                })
        targets.sort(key=lambda t: (rank[t['match']], t['relation'] != 'implements', t['path'],
                                    (t['unit'] or {}).get('name', ''), t['bindingIndex']))
        return targets

    def search_nodes(self, text, limit=10, *, scored=False):
        """Nodes ranked by term matches. `scored` returns (node, score, matched) instead of the Node alone:
        `matched` lists the fields a term was found in (SEARCH_FIELDS order)."""
        if not text.strip():
            raise ValueError('search text must not be blank; inspan list --summary lists every Node (--layer, --type narrow it)')
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('limit must be 1..100')
        terms = text.casefold().split()
        ranked = []
        for n in self.nodes.values():
            summary, content = n.get('summary', ''), json.dumps(n['content'], ensure_ascii=False)
            brief = summary + ' ' + content
            # A term equal to the Node key (FEAT-001) counts like a title match; one equal to a former key
            # (keyAliases) one less, so the Node holding the key now ranks first.
            aliases = [alias.casefold() for alias in n.get('keyAliases', ())]
            score = (term_score(terms, n['title'], brief) + 5 * terms.count(n.get('key', '').casefold()) +
                     4 * sum(terms.count(alias) for alias in aliases))
            if score:
                ranked.append((-score, n['id'], n))
        ranked = sorted(ranked)[:limit]
        if not scored:
            return [n for _, _, n in ranked]
        return [(n, -negative, self._matched(terms, n)) for negative, _, n in ranked]

    @staticmethod
    def _matched(terms, node):
        """The SEARCH_FIELDS of `node` a search term was found in (key and keyAliases only when equal)."""
        texts = {'title': node['title'], 'summary': node.get('summary', ''),
                 'content': json.dumps(node['content'], ensure_ascii=False)}
        found = [field for field, text in texts.items() if any(t in text.casefold() for t in terms)]
        if node.get('key') and node['key'].casefold() in terms:
            found.append('key')
        if any(alias.casefold() in terms for alias in node.get('keyAliases', ())):
            found.append('keyAliases')
        return found

    def standing_counts(self):
        counts = Counter(standing(node) for node in self.nodes.values())
        return {name: counts[name] for name in ('confirmed', 'draft', 'estimate')}

    def task_seeds(self, text, limit=TASK_SEEDS):
        """The Nodes a task (ticket) text is about: (node, score, terms) ranked by score, at most `limit`.

        Terms come from `task_terms`. A term weighs log(1 + N / df) by the live Nodes whose text holds it (N live
        Nodes, df of them hold it); a term in none, or in more than half of them (in a model of TASK_SMALL_MODEL or more
        live Nodes), weighs nothing. A Node scores 3 x
        weight per term in its title and 1 x weight per term in its summary or content; a Node key written in the
        text adds TASK_KEY_SCORE. Deprecated Nodes are left out. Deterministic: ties go by key, then ID."""
        live = [n for n in self.nodes.values() if n.get('lifecycle') != 'deprecated']
        if not live or not text.strip():
            return []
        terms = task_terms(text)
        texts = {n['id']: (n['title'].casefold(),
                           (n.get('summary', '') + ' ' + json.dumps({key: value for key, value in n['content'].items()
                                                                   if key != 'x-skeleton'}, ensure_ascii=False)).casefold())
                 for n in live}
        weights = {}
        for term in terms:
            df = sum(1 for title, body in texts.values() if term in title or term in body)
            if df and (df * 2 <= len(live) or len(live) < TASK_SMALL_MODEL):
                weights[term] = math.log(1 + len(live) / df)
        written = {match.casefold() for match in TASK_KEY.findall(text)}
        average = sum(len(body) for _, body in texts.values()) / len(live) or 1
        ranked = []
        for n in live:
            title, body = texts[n['id']]
            hits = [t for t in weights if t in title or t in body]
            # A long body holds more words by chance: its matches count less (BM25-style length normalisation).
            norm = 1 / (0.5 + 0.5 * len(body) / average)
            score = sum(weights[t] * ((3 if t in title else 0) + (norm if t in body else 0)) for t in hits)
            if (n.get('key') or '').casefold() in written:
                score += TASK_KEY_SCORE
                hits.insert(0, n['key'])
            if score > 0:
                ranked.append((-round(score, 6), STANDING_RANK[standing(n)], n.get('key') or '~', n['id'], n, hits))
        ranked.sort(key=lambda row: row[:4])
        return [(n, -negative, hits) for negative, _, _, _, n, hits in ranked[:limit]]

    def task_subgraph(self, text, max_chars=TASK_CHARS, seeds=TASK_SEEDS, neighbours=TASK_NEIGHBOURS):
        """The model a task needs, chosen by Core: the `task_seeds` Nodes (at most `seeds`), then at most `neighbours` of their
        neighbours over confirmed Edges (related_to excluded; the ones linked to more seeds first, then to the
        higher seed), Nodes named by key. Content goes seeds first (by score), then neighbours, while the content
        stays within `max_chars` characters of compact JSON; what does not fit is listed in `omitted` (read it with
        `get KEY`). The Edges between the chosen Nodes and their open conflict counts come too. Read-only."""
        limit, seeds = neighbours, self.task_seeds(text, limit=seeds)
        name = {node_id: node.get('key') or node_id for node_id, node in self.nodes.items()}
        order = [node['id'] for node, _, _ in seeds]
        basis = dict.fromkeys(order, 'seed')
        links = {}  # neighbour -> seed ranks it is linked to
        for rank, (node, _, _) in enumerate(seeds):
            for edge in self.get_edges(node['id'], status='confirmed'):
                other = edge['to'] if edge['from'] == node['id'] else edge['from']
                if (edge['type'] != 'related_to' and other in self.nodes and other not in basis
                        and self.nodes[other].get('lifecycle') != 'deprecated'):
                    links.setdefault(other, set()).add(rank)
        ranked = sorted(links, key=lambda node_id: (-len(links[node_id]), min(links[node_id]),
                                                  STANDING_RANK[standing(self.nodes[node_id])], name[node_id]))
        via = {node_id: name[order[min(links[node_id])]] for node_id in ranked[:limit]}
        for node_id in ranked[:limit]:
            order.append(node_id)
            basis[node_id] = 'neighbour'
        chosen = set(order)
        result = {
            'terms': task_terms(text)[:TASK_TERMS_SHOWN],
            'seeds': [{'node': name[n['id']], 'score': round(score, 2), 'matched': hits[:TASK_MATCHED_SHOWN]}
                      for n, score, hits in seeds],
            'nodes': [{'node': name[node_id], **{k: self.nodes[node_id].get(k)
                                                  for k in ('layer', 'type', 'title', 'revision', 'lifecycle')},
                       'standing': standing(self.nodes[node_id]),
                       'basis': basis[node_id], **({'via': via[node_id]} if node_id in via else {})}
                      for node_id in order],
            'neighboursMore': max(0, len(ranked) - limit),
            'edges': [{'from': name[e['from']], 'type': e['type'], 'to': name[e['to']]}
                      for e in sorted(self.edges.values(), key=lambda e: e['id'])
                      if e['status'] == 'confirmed' and e['type'] != 'related_to'
                      and e['from'] in chosen and e['to'] in chosen],
            'conflicts': [{'node': entry.get('key') or entry['nodeId'], 'count': len(entry['conflicts'])}
                          for entry in notice_entries(self.nodes, order)],
            'content': {}, 'omitted': []}
        counts = Counter(row['standing'] for row in result['nodes'])
        result['standingCounts'] = {name: counts[name] for name in ('confirmed', 'draft', 'estimate')}
        for row, node_id in zip(result['nodes'], order):
            if row['standing'] == 'estimate':
                questions = open_inferred(self.nodes[node_id])
                row['openInferred'] = [q['id'] for q in questions[:5]]
                if len(questions) > 5:
                    row['openInferredMore'] = len(questions) - 5
        used = 0
        for node_id in order:
            content = {key: value for key, value in self.nodes[node_id]['content'].items() if key != 'x-skeleton'}
            if 'x-skeleton' in self.nodes[node_id]['content']:
                result.setdefault('skeletonOmitted', []).append(name[node_id])
            piece = len(json.dumps(content, ensure_ascii=False))
            if used + piece <= max_chars:
                result['content'][name[node_id]] = content
                used += piece
            else:
                result['omitted'].append(name[node_id])
        return result

    def get_edges(self, node_id=None, direction='both', status=None):
        if direction not in ('both', 'outgoing', 'incoming'):
            raise ValueError('direction must be both/outgoing/incoming')
        if node_id is not None:
            self.get_node(node_id)
        return [e for e in self.edges.values() if
                (status is None or e['status'] == status) and
                (node_id is None or
                 (direction == 'both' and node_id in (e['from'], e['to'])) or
                 (direction == 'outgoing' and e['from'] == node_id) or
                 (direction == 'incoming' and e['to'] == node_id))]

    def get_node_references(self, node_id):
        """Enumerate formal reference slots, including non-propagating relations.

        This is an inventory of this query's snapshot, not an impact plan or
        proof that all semantic dependencies have been registered. Paths index
        the referenced document version; callers must recheck before writing.
        """
        node = self.get_node(node_id)
        return {'nodeId': node_id, 'revision': node['revision'], 'hash': document_hash(node),
                'references': self.reference_slots(node_id)}

    def reference_slots(self, node_id):
        """get_node_references' slots for any ID, also one that is broken or missing (no Node lookup)."""
        references = []

        def collect(entity, document, slots):
            paths = [path for path, target in slots if target == node_id]
            if paths:
                version = {'entity': entity, 'targetId': document['id'],
                           'revision': document['revision'], 'hash': document_hash(document)}
                references.extend({**version, 'path': path} for path in paths)

        # A detached Edge is still a reference slot of this Node, though no traversal follows it.
        for edge in [*self.edges.values(), *(d['edge'] for d in self.detached.values())]:
            collect('edge', edge, ((f'/{side}', edge[side]) for side in ('from', 'to')))
        for view in self.views.values():
            collect('view', view, (
                (f'/sections/{i}/nodeIds/{j}', target)
                for i, section in enumerate(view['sections'])
                for j, target in enumerate(section['nodeIds'])
            ))
        for artifact in self.artifacts.values():
            collect('artifact', artifact, (
                (f'/bindings/{i}/nodeId', binding['nodeId'])
                for i, binding in enumerate(artifact['bindings'])
            ))
        references.sort(key=lambda item: (item['entity'], item['targetId'], item['path']))
        return references

    def impact(self, root, changed_paths=None, include_edge_ids=True, edges=None, include_suggested=False):
        """Reverse reachability over confirmed, non-related_to Edges.

        `include_suggested=True` appends Nodes reachable only through at least one
        suggested Edge, marked `basis: suggested`. They are visible review candidates,
        never propagation ground: confirmed candidates are computed first and are
        unaffected by the extra pass.
        """
        order, parents = self.impact_tree(root, changed_paths, edges, include_suggested)
        found = []
        for nid, depth, basis in order:
            ids = []
            if include_edge_ids:
                cur = nid
                while parents[cur] is not None:
                    cur, edge_id = parents[cur]
                    ids.append(edge_id)
                ids.reverse()
            item = {'nodeId': nid, 'depth': depth, 'viaEdgeIds': ids, 'decision': 'review'}
            if basis is not None:
                item['basis'] = basis
            found.append(item)
        return found

    def impact_tree(self, root, changed_paths=None, edges=None, include_suggested=False):
        """The search behind impact(): (order, parents).

        `order` lists (nodeId, depth, basis) as found; `parents[node]` is (toward-root Node,
        Edge ID), None for the root. The Edge runs from the Node to its parent.
        """
        self.get_node(root)
        incoming = defaultdict(list)
        suggested = defaultdict(list)
        for e in (edges if edges is not None else self.edges.values()):
            if e['type'] == 'related_to':
                continue
            if e['status'] == 'confirmed':
                incoming[e['to']].append(e)
            elif e['status'] == 'suggested' and include_suggested:
                suggested[e['to']].append(e)
        # Parent pointers: a long chain must not copy its whole path at every hop.
        parents = {root: None}
        order = []

        def search(frontier, table, basis):
            # Depth-ordered layers: the second pass starts from every Node of the
            # first pass at its own depth, so a plain FIFO queue would record a
            # longer path first. Processing layer by layer keeps the shortest one.
            layers = {}
            for node, depth in frontier:
                layers.setdefault(depth, []).append(node)
            while layers:
                depth = min(layers)
                for cur in layers.pop(depth):
                    for e in sorted(table[cur], key=lambda x: x['id']):
                        if depth == 0 and not matching(e.get('watchPaths'), changed_paths):
                            continue
                        src = e['from']
                        if src in parents:
                            continue
                        parents[src] = (cur, e['id'])
                        order.append((src, depth + 1, basis))
                        layers.setdefault(depth + 1, []).append(src)

        search([(root, 0)], incoming, None)
        if include_suggested:
            combined = defaultdict(list)
            for table in (incoming, suggested):
                for target, items in table.items():
                    combined[target].extend(items)
            search([(root, 0)] + [(nid, depth) for nid, depth, _ in order], combined, 'suggested')
        return order, parents

    def related(self, node_id, depth=1):
        self.get_node(node_id)
        if depth < 0 or depth > 6:
            raise ValueError('depth must be 0..6')
        seen = {node_id}
        queue = deque([(node_id, 0)])
        while queue:
            cur, d = queue.popleft()
            if d >= depth:
                continue
            for e in self.get_edges(cur):
                nxt = e['to'] if e['from'] == cur else e['from']
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, d+1))
        result = {'nodes': [self.nodes[k] for k in sorted(seen)],
                  'edges': [e for e in self.edges.values() if e['from'] in seen and e['to'] in seen]}
        incomplete = self.incomplete(seen)
        if incomplete:
            result['incomplete'] = incomplete  # Edges to broken or missing Nodes were not followed
        return result

    def context(self, node_id, depth=1, max_chars=5000, fit=False):
        """Compact, bounded context; deliberate omitted content is declared. `fit` (the CLI's default budget): when
        the required metadata alone (Nodes, Edges, conflicts) exceeds `max_chars`, the budget is raised to it and
        `maxCharsRaised` says so, instead of the ValueError a budget the caller chose gets."""
        rel = self.related(node_id, depth)
        nodes = [{**{key: n[key] for key in ('id','key','layer','type','title','revision','lifecycle')},
                  'standing': standing(n)}
                 for n in rel['nodes']]
        result = {'root': node_id, 'nodes': nodes,
                  'edges': [{'id': e['id'], 'from': e['from'], 'to': e['to'],
                             'type': e['type'], 'status': e['status']} for e in rel['edges']],
                  'content': {}, 'omittedContentIds': [n['id'] for n in rel['nodes']]}
        if 'incomplete' in rel:
            result['incomplete'] = rel['incomplete']
        # Open conflict records are required metadata, like the Edges: they stay when content is omitted, cut to
        # counts if they must be (conflictsCut) rather than failing the read.
        result = bounded_conflicts(result, notice_entries(self.nodes, [n['id'] for n in rel['nodes']]), max_chars)
        needed = len(json.dumps(result, ensure_ascii=False))
        if needed > max_chars and fit:
            max_chars = result['maxCharsRaised'] = needed + 32  # room for this key itself
        elif needed > max_chars:
            raise ValueError('max_chars too small for required relationship metadata')
        # Content goes nearest first: the root, then each hop in turn (by ID within a hop), so a large neighbour never
        # takes the root's place.
        distance, queue = {node_id: 0}, deque([node_id])
        while queue:
            cur = queue.popleft()
            for e in sorted(self.get_edges(cur), key=lambda x: x['id']):
                nxt = e['to'] if e['from'] == cur else e['from']
                if nxt not in distance and nxt in self.nodes and distance[cur] < depth:
                    distance[nxt] = distance[cur] + 1
                    queue.append(nxt)
        for n in sorted(rel['nodes'], key=lambda x: (distance.get(x['id'], depth + 1), x['id'])):
            candidate = json.loads(json.dumps(result, ensure_ascii=False))
            candidate['content'][n['id']] = n['content']
            candidate['omittedContentIds'].remove(n['id'])
            if len(json.dumps(candidate, ensure_ascii=False)) <= max_chars:
                result = candidate
        return result
