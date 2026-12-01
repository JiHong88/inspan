"""Structured estimate questions and derived design standing.

Legacy free-form x-inferred notes remain readable. New structured writes are
checked independently of content schemas, just like x-conflicts.
"""
from copy import deepcopy
from pathlib import PurePosixPath
import re

from jsonschema import Draft202012Validator

from . import conflict_record
from .schema_messages import describe

FIELD = 'x-inferred'
STATES = ('open', 'resolved')
MAX_ENTRIES = 50
SOURCE_KINDS = ('proposal', 'ledger', 'interview', 'drift', 'implementation')
STANDINGS = ('confirmed', 'draft', 'estimate', 'deprecated')
STANDING_RANK = dict(zip(STANDINGS, range(len(STANDINGS))))
_END = r'(?![\s\S])'
_TEXT = {'type': 'string', 'minLength': 1, 'maxLength': 2000, 'pattern': r'\S'}
ENTRY_SCHEMA = {
    '$schema': 'https://json-schema.org/draft/2020-12/schema',
    'type': 'object', 'additionalProperties': False,
    'required': ['id', 'status', 'blocking', 'guess', 'question'],
    'properties': {
        'id': {'type': 'string', 'pattern': '^qi_[A-Za-z0-9_-]{1,64}' + _END},
        'status': {'enum': list(STATES)}, 'blocking': {'type': 'boolean'},
        'guess': _TEXT, 'question': _TEXT, 'owner': {'const': 'human'},
        'path': {'type': 'string', 'pattern': '^/content/'},
        'source': {'type': 'object', 'additionalProperties': False, 'required': ['kind', 'ref'],
                   'properties': {'kind': {'enum': list(SOURCE_KINDS)},
                                  'ref': {'type': 'string', 'minLength': 1, 'maxLength': 500, 'pattern': r'\S'}}},
        'resolution': {'type': 'object', 'additionalProperties': False, 'required': ['text', 'sources'],
                       'properties': {'text': _TEXT,
                                      'sources': {'type': 'array', 'minItems': 1, 'maxItems': 20,
                                                  'items': {'type': 'string', 'minLength': 1, 'maxLength': 500,
                                                            'pattern': r'\S'}},
                                      'decidedBy': {'type': 'string', 'minLength': 1, 'maxLength': 200,
                                                    'pattern': r'\S'}}},
    },
    'if': {'properties': {'status': {'const': 'resolved'}}},
    'then': {'required': ['resolution']}, 'else': {'not': {'required': ['resolution']}},
}
EXAMPLE = {'id': 'qi_refund_window', 'status': 'open', 'blocking': False,
           'guess': 'The refund window is seven days.', 'question': 'Calendar days or business days?',
           'owner': 'human'}
_VALIDATOR = Draft202012Validator(ENTRY_SCHEMA)


def reserved_annotation():
    return {FIELD: {'schema': {'type': 'array', 'maxItems': MAX_ENTRIES, 'items': deepcopy(ENTRY_SCHEMA)},
                    'example': [deepcopy(EXAMPLE)],
                    'note': 'A draft with a well-formed open question is an estimate: reference, not a rule to '
                            'enforce. Resolve it with evidence before promotion. owner: human stays the person\'s.'}}


def is_legacy(value):
    return not isinstance(value, list) or any(not isinstance(item, dict) for item in value)


def _value(node):
    content = (node or {}).get('content')
    return content.get(FIELD) if isinstance(content, dict) else None


def _present(node):
    return isinstance((node or {}).get('content'), dict) and FIELD in node['content']


def inferred_errors(value, node):
    if is_legacy(value):
        return []
    errors, first = [], {}
    if len(value) > MAX_ENTRIES:
        errors.append(('', f'a Node keeps at most {MAX_ENTRIES} inferred questions'))
    for i, entry in enumerate(value):
        problems = sorted(_VALIDATOR.iter_errors(entry), key=lambda e: [str(p) for p in e.absolute_path])
        errors.extend((f'/{i}' + ''.join(f'/{part}' for part in e.absolute_path), describe(e)) for e in problems)
        identifier = entry.get('id')
        if isinstance(identifier, str):
            if identifier in first:
                errors.append((f'/{i}/id', f'{identifier!r} repeats /{first[identifier]}/id'))
            else:
                first[identifier] = i
        if problems:
            continue
        path = entry.get('path')
        if path is not None:
            problem = conflict_record._pointer_problem(path)
            if problem:
                errors.append((f'/{i}/path', problem))
            elif entry['status'] == 'open' and node is not None and not conflict_record.resolves(node, path):
                errors.append((f'/{i}/path', f'{path} does not resolve in this Node'))
    return errors


def read_inferred(node):
    if not _present(node):
        return []
    value = _value(node)
    if is_legacy(value):
        return [{'index': None, 'id': None, 'state': 'legacy', 'entry': deepcopy(value),
                 'problem': 'free-form x-inferred is not a structured estimate question'}]
    errors = inferred_errors(value, node)
    rows = []
    for i, entry in enumerate(value):
        problems = [message for pointer, message in errors if not pointer or pointer == f'/{i}' or
                    pointer.startswith(f'/{i}/')]
        row = {key: deepcopy(entry[key]) for key in ('id', 'blocking', 'owner', 'path', 'guess', 'question',
                                                     'source', 'resolution') if key in entry}
        row.update(index=i, state='malformed' if problems else entry['status'], entry=deepcopy(entry))
        if problems:
            row['problem'] = '; '.join(problems)
        rows.append(row)
    return rows


def open_inferred(node):
    return [row for row in read_inferred(node) if row['state'] == 'open']


def standing(node):
    if node is None:
        raise ValueError('standing needs a Node')
    lifecycle = node.get('lifecycle', 'draft')
    if lifecycle == 'deprecated':
        return 'deprecated'
    if lifecycle in ('review', 'approved'):
        return 'confirmed'
    return 'estimate' if open_inferred(node) else 'draft'


def source_form(ref):
    if not isinstance(ref, str) or not ref.strip() or '\x00' in ref or '\n' in ref or '\r' in ref:
        return None
    if re.fullmatch(r'scan:sf_[0-9a-f]{16}(?:\.[0-9]+)?', ref):
        return 'scan'
    if re.fullmatch(r'intake:.+#q_[0-9a-f]{32}', ref):
        return 'intake'
    if ref.startswith('person:') and ref[7:].strip():
        return 'person'
    match = re.fullmatch(r'(.+)@([0-9a-fA-F]{7,40})', ref)
    if match:
        path = PurePosixPath(match.group(1))
        if ('\\' not in match.group(1) and not path.is_absolute() and '..' not in path.parts
                and not re.match(r'^[A-Za-z]:', str(path))):
            return 'commit'
    return None


def write_errors(before, after, ref=None):
    if not _present(after) or (_present(before) and _value(before) == _value(after)):
        return []
    name = ref or (after or {}).get('id', 'node')
    return [f'{name}:content:/content/{FIELD}{pointer} (inferred record): {message}'
            for pointer, message in inferred_errors(_value(after), after)]


def settle_errors(before, after, ref=None, decider='person'):
    name = ref or (after or before or {}).get('id', 'node')
    old = {row['id']: row for row in read_inferred(before) if row['state'] in STATES}
    new = {row['id']: row for row in read_inferred(after) if row['state'] in STATES}
    found = []
    for identifier, row in old.items():
        if row['state'] == 'open' and identifier not in new:
            found.append(('INFERRED_OPEN_REMOVED', f'{name}: open question {identifier} was removed without an '
                          'answer; keep it or write status resolved and resolution {text, sources}'))
    for identifier, row in new.items():
        if row['state'] != 'resolved' or old.get(identifier, {}).get('state') == 'resolved':
            continue
        for source in row['resolution']['sources']:
            form = source_form(source)
            if form is None or (form == 'person' and decider == 'ai'):
                found.append(('EVIDENCE_UNVERIFIABLE', f'{name}: {identifier}: {source!r} is not verifiable '
                              'evidence; use scan:sf_…, PATH@COMMIT or intake:BRIEF#q_…'
                              + (' (person:NAME is also accepted for a person decision)' if decider == 'person' else '')))
    return found


def write_warnings(before, after, ref=None):
    if _present(after) and (not _present(before) or _value(before) != _value(after)) and is_legacy(_value(after)):
        return [f'INFERRED_LEGACY_FORM: {ref or after.get("id", "node")}: free-form x-inferred is not counted '
                'as an estimate; use the entry array in content-schemas reservedAnnotations.x-inferred']
    return []


def stored_warnings(nodes):
    warnings = []
    for node in nodes.values():
        for row in read_inferred(node):
            if row['state'] in ('legacy', 'malformed'):
                warnings.append(f'{node.get("id", "node")}:content:/content/{FIELD}: {row["problem"]}')
    return warnings


def question_changes(before, after, *, node_id, restructured=False):
    changes = []
    for field, reader in ((FIELD, read_inferred), (conflict_record.FIELD, conflict_record.read_conflicts)):
        old = {row['id']: row for row in reader(before) if row['state'] in STATES}
        new = {row['id']: row for row in reader(after) if row['state'] in STATES}
        for identifier, row in old.items():
            if row['state'] != 'open':
                continue
            target = new.get(identifier)
            change = ('restructured' if restructured else 'node_deleted' if after is None else
                      'node_deprecated' if after.get('lifecycle') == 'deprecated' and
                      (before or {}).get('lifecycle') != 'deprecated' else
                      'removed' if target is None else 'resolved' if target['state'] == 'resolved' else
                      'owner_removed' if field == FIELD and row.get('owner') == 'human' and
                      target.get('owner') != 'human' else None)
            if change:
                changes.append({'nodeId': node_id, 'field': field, 'id': identifier, 'change': change,
                                'ownerHuman': field == FIELD and row.get('owner') == 'human'})
        for identifier, row in new.items():
            if (field == FIELD and identifier not in old and row['state'] == 'resolved'
                    and (row.get('source') or {}).get('kind') == 'proposal'):
                changes.append({'nodeId': node_id, 'field': field, 'id': identifier, 'change': 'answered_new',
                                'ownerHuman': field == FIELD and row.get('owner') == 'human'})
    return sorted(changes, key=lambda item: (item['field'], item['id']))
