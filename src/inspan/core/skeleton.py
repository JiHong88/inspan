"""Scan skeleton annotations, derived coverage, and deterministic Proposal findings.

Skeletons are ordinary Nodes; slots are a plan, never empty placeholder Nodes. This module
reads annotations leniently but checks their final shape and cross references when written.
"""
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import PurePosixPath
import re
import shlex

from jsonschema import Draft202012Validator

from .bulk_input import BulkInputError, glob_regex
from .model_store import document_hash
from .resources import schema_directory
from .scan_refs import Finding, Findings, evidence_findings, references, section_files

FIELD = 'x-skeleton'
SLOT_FIELD = 'x-slot'
REF_PREFIX = 'skeleton:'
OUTSIDE = 'skeleton:outside'

SLOT_ID = {'type': 'string', 'pattern': '^sl_[A-Za-z0-9_-]{1,64}(?![\\s\\S])'}
GLOB = {'type': 'string', 'minLength': 1, 'maxLength': 300}            # glob_regex로 추가 검사
WORD = {'type': 'string', 'minLength': 1, 'maxLength': 200, 'pattern': r'\S'}
TERM = {'type': 'object', 'additionalProperties': False, 'required': ['term'],
        'properties': {'term': WORD, 'aliases': {'type': 'array', 'maxItems': 20, 'items': WORD},
                       'avoid': {'type': 'array', 'maxItems': 20, 'items': WORD},
                       'meaning': {'type': 'string', 'maxLength': 2000}}}
ROOT_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['inventoryHash', 'domains'],
               'properties': {'inventoryHash': {'type': 'string', 'pattern': r'^[0-9a-f]{64}(?![\s\S])'},
                              'domains': {'type': 'array', 'minItems': 1, 'maxItems': 200, 'uniqueItems': True, 'items': SLOT_ID},
                              'terms': {'type': 'array', 'maxItems': 500, 'items': TERM},
                              'unmapped': {'type': 'array', 'maxItems': 200, 'items': {
                                  'type': 'object', 'additionalProperties': False, 'required': ['glob', 'reason'],
                                  'properties': {'glob': GLOB, 'reason': WORD}}}}}
PLAN_ITEM = {'type': 'object', 'additionalProperties': False, 'required': ['slot', 'layer', 'type', 'title'],
             'properties': {'slot': SLOT_ID, 'layer': {'enum': ['L2', 'L3', 'L4', 'L5', 'L6']},
                            'type': {'type': 'string', 'minLength': 1, 'maxLength': 100}, 'title': WORD,
                            'aliases': {'type': 'array', 'maxItems': 20, 'items': WORD},
                            'boundary': {'type': 'object', 'additionalProperties': False,
                                         'properties': {'includes': {'type': 'string', 'maxLength': 2000},
                                                        'excludes': {'type': 'string', 'maxLength': 2000}}},
                            'modules': {'type': 'array', 'maxItems': 50, 'items': GLOB},
                            'cardinality': {'enum': ['one', 'many']}}}          # 없으면 one
DOMAIN_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['slot', 'modules', 'plan'],
                 'properties': {'slot': SLOT_ID, 'modules': {'type': 'array', 'maxItems': 50, 'items': GLOB},
                                'plan': {'type': 'array', 'maxItems': 500, 'items': PLAN_ITEM}}}


@dataclass(frozen=True)
class Skeleton:
    root_id: str
    root: dict
    domains: dict
    plan: dict
    terms: list
    unmapped: list
    malformed: list
    hash: str


def _nodes(nodes):
    if isinstance(nodes, dict):
        return nodes
    return {node.get('id', str(i)): node for i, node in enumerate(nodes or []) if isinstance(node, dict)}


def _content(node):
    content = (node or {}).get('content')
    return content if isinstance(content, dict) else {}


def _xs(node):
    return _content(node).get(FIELD)


def _skeleton_changed(before, after):
    return (FIELD in _content(before)) != (FIELD in _content(after)) or _xs(before) != _xs(after)


def _live(nodes):
    return {key: value for key, value in _nodes(nodes).items()
            if isinstance(value, dict) and value.get('lifecycle') != 'deprecated'}


def _problems(schema, value):
    return [(('/' + '/'.join(str(v) for v in err.absolute_path)) if err.absolute_path else '', err.message)
            for err in sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: str(list(e.absolute_path)))]


def read_skeleton(nodes):
    live = _live(nodes)
    roots = [(key, _xs(node)) for key, node in sorted(live.items())
             if node.get('layer') == 'L0' and _xs(node) is not None and not _problems(ROOT_SCHEMA, _xs(node))]
    if not roots:
        return None
    root_id, root = roots[0]
    domains, plan, malformed = {}, {}, [(key, '/content/x-skeleton', 'more than one live root') for key, _ in roots[1:]]
    for key, node in sorted(live.items()):
        value = _xs(node)
        if value is None or key == root_id or any(key == other for other, _ in roots[1:]):
            continue
        if node.get('layer') != 'L1':
            malformed.append((key, '/content/x-skeleton', 'a domain skeleton belongs to L1'))
            continue
        # Keep a structurally sound domain even when one plan item is malformed.
        shell = deepcopy(DOMAIN_SCHEMA)
        shell['properties']['plan']['items'] = {}
        problems = _problems(shell, value)
        if problems:
            malformed.extend((key, '/content/x-skeleton' + ptr, msg) for ptr, msg in problems)
            continue
        slot = value['slot']
        if slot not in root['domains'] or slot in domains:
            malformed.append((key, '/content/x-skeleton/slot', 'domain slot is undeclared or duplicated'))
            continue
        kept = []
        for index, item in enumerate(value['plan']):
            problems = _problems(PLAN_ITEM, item)
            if problems:
                malformed.extend((key, f'/content/x-skeleton/plan/{index}' + ptr, msg) for ptr, msg in problems)
            elif item['slot'] in plan or item['slot'] in root['domains']:
                malformed.append((key, f'/content/x-skeleton/plan/{index}/slot', 'slot is not globally unique'))
            else:
                kept.append(deepcopy(item))
                plan[item['slot']] = {'item': deepcopy(item), 'domain': slot, 'nodeId': key, 'index': index}
        domains[slot] = {'nodeId': key, 'modules': list(value['modules']), 'plan': kept}
    root = deepcopy(root)
    digest = document_hash({'root': root, 'domains': [deepcopy(_xs(live[domains[slot]['nodeId']])) for slot in sorted(domains)]})
    return Skeleton(root_id, root, domains, plan, root.get('terms', []), root.get('unmapped', []), malformed, digest)


def skeleton_hash(sk):
    return sk.hash


def node_slot(node):
    value = _content(node).get(SLOT_FIELD)
    return value if isinstance(value, str) and re.fullmatch(r'sl_[A-Za-z0-9_-]{1,64}', value) else None


def fills(sk, nodes):
    found = {slot: [] for slot in sk.plan} if sk else {}
    for key, node in sorted(_live(nodes).items()):
        if node_slot(node) in found:
            found[node_slot(node)].append(key)
    return found


def normal(text):
    return ' '.join(str(text).split()).casefold()


def canonical_title(text, sk=None):
    value = normal(text)
    terms = sk.terms if isinstance(sk, Skeleton) else sk or []
    for item in terms:
        if value in {normal(word) for word in [item['term'], *item.get('aliases', []), *item.get('avoid', [])]}:
            return normal(item['term'])
    return value


def glob_specificity(pattern):
    literal = 0
    for part in pattern.split('/'):
        if '*' in part or '?' in part:
            break
        literal += 1
    wild = pattern.count('*') + pattern.count('?')
    return literal, len(pattern) - wild, -wild


def _owners(path, sk):
    if sk is None:
        return []
    choices = []
    for slot, domain in sk.domains.items():
        choices.extend((glob, ('domain', slot)) for glob in domain['modules'])
    for slot, data in sk.plan.items():
        choices.extend((glob, ('plan', slot)) for glob in data['item'].get('modules', []))
    choices.extend((item['glob'], ('unmapped', None)) for item in sk.unmapped)
    matched = []
    for pattern, owner in choices:
        try:
            if glob_regex(pattern).match(path):
                matched.append((glob_specificity(pattern), owner, pattern))
        except BulkInputError:
            continue  # malformed stored patterns are validation warnings
    return matched


def owner_of(path, sk):
    matched = _owners(path, sk)
    if not matched:
        return None
    best = max(rank for rank, _, _ in matched)
    owners = {owner for rank, owner, _ in matched if rank == best}
    return next(iter(owners)) if len(owners) == 1 else ('ambiguous', None)


def uncovered_folders(sk, paths):
    groups = {}
    for path in paths:
        groups.setdefault(str(PurePosixPath(path).parent), []).append(path)
    return sorted(folder for folder, members in groups.items() if not any(owner_of(path, sk) for path in members))


def uncovered_files(sk, paths):
    return sorted(path for path in paths if owner_of(path, sk) is None)


def ambiguous_files(sk, paths):
    return sorted(path for path in paths if owner_of(path, sk) == ('ambiguous', None))


@lru_cache(maxsize=1)
def _type_catalog():
    return json.loads((schema_directory() / 'type-catalog.json').read_text(encoding='utf-8'))['layers']


def write_errors(before_nodes, after_nodes, written_ids, *, config=None, inventory=None):
    before, after = _nodes(before_nodes), _nodes(after_nodes)
    changed = {key for key in written_ids if _skeleton_changed(before.get(key), after.get(key))}
    if not changed:
        return []
    live, errors = _live(after), []
    def error(message):
        errors.append('SKELETON_INVALID: ' + message)
    roots, domains, slots, titles, term_words, avoids = [], [], {}, {}, {}, []
    allowed = {(layer, kind) for layer, kinds in _type_catalog().items() for kind in kinds}
    allowed.update((v.get('layer'), v.get('type')) for v in (config or {}).get('validation', {}).get('contentSchemas', []))
    for key, node in sorted(live.items()):
        value = _xs(node)
        if FIELD not in _content(node):
            continue
        layer = node.get('layer')
        schema = ROOT_SCHEMA if layer == 'L0' else DOMAIN_SCHEMA if layer == 'L1' else None
        if schema is None:
            error(f'{key}: x-skeleton belongs only to L0 or L1')
            continue
        problems = _problems(schema, value)
        if problems:
            for ptr, message in problems:
                error(f'{key} /content/x-skeleton{ptr}: {message}')
            continue
        if layer == 'L0':
            roots.append((key, value))
            for item in value.get('terms', []):
                for word in [item['term'], *item.get('aliases', [])]:
                    word = normal(word)
                    if word in term_words:
                        error(f'duplicate term or alias {word!r}')
                    term_words[word] = item['term']
                avoids.extend(item.get('avoid', []))
            globs = [item['glob'] for item in value.get('unmapped', [])]
            if inventory is not None and key in changed and value['inventoryHash'] != document_hash(inventory):
                error(f'{key}: inventoryHash differs from --inventory')
        else:
            domains.append((key, value))
            globs = list(value['modules'])
            for slot in [value['slot'], *[item['slot'] for item in value['plan']]]:
                if slot in slots:
                    error(f'duplicate slot {slot}: {slots[slot]} and {key}')
                slots[slot] = key
            for item in value['plan']:
                if (item['layer'], item['type']) not in allowed:
                    error(f"{item['slot']}: type {item['type']!r} is not registered for {item['layer']}")
                for title in [item['title'], *item.get('aliases', [])]:
                    title = normal(title)
                    if title in titles:
                        error(f'duplicate plan title or alias {title!r}: {titles[title]} and {item["slot"]}')
                    titles[title] = item['slot']
                globs.extend(item.get('modules', []))
        for pattern in globs:
            try:
                glob_regex(pattern)
            except BulkInputError as exc:
                error(f'{key}: invalid glob {pattern!r}: {exc}')
    if len(roots) != 1 and (roots or domains):
        error(f'exactly one live L0 root is required; found {len(roots)}')
    if roots:
        declared, present = set(roots[0][1]['domains']), {value['slot'] for _, value in domains}
        if declared - present:
            error('missing domain slots: ' + ', '.join(sorted(declared - present)))
        if present - declared:
            error('undeclared domain slots: ' + ', '.join(sorted(present - declared)))
    for word in avoids:
        if normal(word) in term_words or normal(word) in titles:
            error(f'avoid word {word!r} is also a term, alias or plan title')
    plan_slots = {item['slot'] for _, domain in domains for item in domain['plan']}
    for key, node in live.items():
        if node_slot(node) and node_slot(node) not in plan_slots:
            error(f'{key}: x-slot {node_slot(node)} names a removed or unknown plan slot')
    return errors


def coverage_errors(sk, inventory):
    if sk is None:
        return []
    paths = [item['path'] for item in inventory['files'] if item['role'] == 'source']
    errors = [f'SKELETON_UNCOVERED: folder {folder} has no covered source file' for folder in uncovered_folders(sk, paths)]
    for path in ambiguous_files(sk, paths):
        matches = _owners(path, sk)
        rank = max(item[0] for item in matches)
        globs = sorted({pattern for score, _, pattern in matches if score == rank})
        errors.append(f'SKELETON_UNCOVERED: {path} matches two globs of equal specificity: ' + ', '.join(globs))
    return errors


def _refs(op):
    refs = op.get('sourceRefs', [])
    return [ref for ref in refs if isinstance(ref, str)] if isinstance(refs, list) else []


def is_scan_origin(proposal, inventory=None, index=None):
    refs = [ref for _, values in references(proposal) for ref in values if isinstance(ref, str)]
    if any(ref.startswith(('scan:', REF_PREFIX)) for ref in refs):
        return True
    sections = section_files(inventory, index) if inventory is not None else {}
    return any(ref.split(maxsplit=1)[0] in sections for ref in refs if ref.split())


def _preview(proposal, nodes):
    """Small final-model preview for advisory validation; the Compiler checks the actual model again."""
    from .proposal_compiler import json_patch
    result, targets = deepcopy(_nodes(nodes)), {}
    for op in proposal.get('operations', []):
        if op.get('action') == 'create_node':
            key = op.get('tempId', op.get('opId'))
            node = deepcopy(op.get('node', {}))
            node.update(id=key, lifecycle='draft')
            result[key] = node
            targets[op.get('opId')] = key
    for action in ('update_node', 'transition_node', 'delete_node'):
        for op in proposal.get('operations', []):
            if op.get('action') != action:
                continue
            key = op.get('nodeId')
            targets[op.get('opId')] = key
            if key not in result:
                continue  # structural Proposal validation owns unresolved targets
            if action == 'delete_node':
                result.pop(key)
            elif action == 'transition_node':
                result[key]['lifecycle'] = op.get('toLifecycle')
            else:
                try:
                    result[key] = json_patch(result[key], op.get('changes', []))
                except (ValueError, KeyError, TypeError, IndexError):
                    pass  # malformed patches belong to structural validation
    return result, targets


def _semantic(node):
    if node is None:
        return None
    return {**{key: node.get(key) for key in ('title', 'summary', 'lifecycle')},
            'content': {key: value for key, value in _content(node).items()
                        if not key.startswith('x-') or key == FIELD}}


def _patterns(sk, slot):
    entry = sk.plan.get(slot)
    return (entry['item'].get('modules') or sk.domains[entry['domain']]['modules']) if entry else []


def _matches(path, patterns):
    for pattern in patterns:
        try:
            if glob_regex(pattern).fullmatch(path):
                return True
        except BulkInputError:
            continue
    return False


def avoided_terms(text, sk):
    value = normal(text)
    return [(word, term['term']) for term in sk.terms for word in term.get('avoid', []) if normal(word) in value]


def proposal_findings(proposal, nodes, *, decider, inventory=None, index=None, app_root=None, config=None, artifacts=None):
    before = _nodes(nodes)
    sk = read_skeleton(before)
    result = evidence_findings(proposal, inventory=inventory, index=index, app_root=app_root,
                               strict=sk is not None or decider == 'ai', nodes=before)
    after, targets = _preview(proposal, before)
    written = {key for key in before.keys() | after.keys() if _skeleton_changed(before.get(key), after.get(key))}
    if written:
        if inventory is None:
            result.add('SKELETON_UNCHECKED', 'writing x-skeleton requires the scan inventory to check coverage and its hash')
        for message in write_errors(before, after, written, config=config, inventory=inventory):
            result.add('SKELETON_INVALID', message.removeprefix('SKELETON_INVALID: '))
        if inventory is not None:
            for message in coverage_errors(read_skeleton(after), inventory):
                result.add('SKELETON_UNCOVERED', message.removeprefix('SKELETON_UNCOVERED: '))
    if sk and inventory is not None and sk.root_id not in written and sk.root['inventoryHash'] != document_hash(inventory):
        result.add('SKELETON_STALE', 'the skeleton inventoryHash differs from this inventory; review its coverage', severity='warning')
    scan = is_scan_origin(proposal, inventory, index)
    if sk is None:
        if any(ref.startswith(REF_PREFIX) for _, values in references(proposal) for ref in values if isinstance(ref, str)):
            result.add('SKELETON_ABSENT', 'no applied skeleton; skeleton: references are ignored', severity='warning')
        return result
    operations = proposal.get('operations', [])
    creates = [op for op in operations if op.get('action') == 'create_node' and _xs(op.get('node')) is None]
    batch = scan and bool(creates)
    for op in operations:
        op_id, action = op.get('opId'), op.get('action')
        key = targets.get(op_id, op.get('nodeId'))
        node = after.get(key, {})
        refs = _refs(op)
        if batch and action in ('update_node', 'transition_node', 'delete_node') and _xs(before.get(key)) is not None:
            if _semantic(before.get(key)) != _semantic(after.get(key)):
                result.add('SKELETON_NODE_EDITED', 'a content batch cannot edit a skeleton Node; use a separate skeleton Proposal', op_id)
        if action == 'create_node' and _xs(op.get('node')) is None:
            slot_refs = [ref for ref in refs if ref.startswith(REF_PREFIX)]
            if scan:
                if len(slot_refs) != 1:
                    result.add('SKELETON_UNSTATED', 'create_node must cite exactly one skeleton:<slot> or skeleton:outside', op_id)
                elif slot_refs[0] == OUTSIDE:
                    result.add('OUTSIDE_SKELETON', f'outside the skeleton: {str(op.get("reason", ""))[:200]}', op_id, 'warning')
                else:
                    slot = slot_refs[0][len(REF_PREFIX):]
                    entry = sk.plan.get(slot)
                    if entry is None:
                        message = f'unknown plan slot {slot}'
                        if slot in sk.domains:
                            message += '; an L1 slot is the L1 Node itself, not a plan item'
                        result.add('SLOT_UNKNOWN', message, op_id)
                    elif node.get('layer') != entry['item']['layer']:
                        result.add('SLOT_LAYER_MISMATCH', f'{slot} requires {entry["item"]["layer"]}, got {node.get("layer")}', op_id)
                    else:
                        result.slots[op_id] = slot
                        after[key].setdefault('content', {})[SLOT_FIELD] = slot
                        if node.get('type') != entry['item']['type']:
                            result.add('SLOT_TYPE_MISMATCH', f'{slot} suggests type {entry["item"]["type"]}, got {node.get("type")}', op_id, 'warning')
            if not any(ref.startswith(REF_PREFIX + 'sl_') for ref in refs):
                title = canonical_title(node.get('title', ''), sk)
                matches = [slot for slot, entry in sk.plan.items()
                           if title in {canonical_title(v, sk) for v in [entry['item']['title'], *entry['item'].get('aliases', [])]}]
                if matches:
                    result.add('SKELETON_MATCH', 'title matches skeleton slot(s): ' + ', '.join(sorted(matches)), op_id, 'warning')
        if scan and action in ('create_node', 'update_node'):
            for field in ('title', 'summary'):
                for word, term in avoided_terms(node.get(field, ''), sk):
                    result.add('TERM_AVOIDED', f'{field} uses {word!r}; the skeleton term is {term!r}', op_id, 'warning')
    final_fills = fills(sk, after)
    for op_id, slot in result.slots.items():
        if sk.plan[slot]['item'].get('cardinality', 'one') == 'one' and len(final_fills[slot]) > 1:
            result.add('SLOT_FILLED', f'{slot} has cardinality one and is filled by: ' + ', '.join(final_fills[slot]), op_id)
    if scan:
        for op in operations:
            if op.get('action') not in ('create_artifact', 'update_artifact'):
                continue
            # create_artifact carries fields directly; updates may use either a complete value or patch values.
            artifact = op.get('artifact', op)
            if op.get('action') == 'update_artifact' and artifacts is not None:
                from .proposal_compiler import json_patch
                current = artifacts.get(op.get('artifactId'))
                if current is not None:
                    artifact = json_patch(current, op.get('changes', []))
            bindings = artifact.get('bindings', [])
            path = artifact.get('path')
            if not isinstance(path, str) or not isinstance(bindings, list):
                continue
            for binding in bindings:
                target = binding.get('nodeId') if isinstance(binding, dict) else None
                slot = node_slot(after.get(target))
                if slot in sk.plan and not _matches(path, _patterns(sk, slot)):
                    result.add('BINDING_OUTSIDE_SLOT', f'{path} is outside modules of {slot} (Node {target})', op.get('opId'), 'warning')
    return result


def skeleton_change_ops(before_nodes, after_nodes, operations, *, rollback=False):
    before, after = _nodes(before_nodes), _nodes(after_nodes)
    owners = {op.get('targetId'): op for op in operations if op.get('entity') == 'node'}
    found = []
    def add(op):
        if op not in found:
            found.append(op)
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        changed = _skeleton_changed(old, new)
        deprecated = (_xs(old) is not None or _xs(new) is not None) and bool(old and old.get('lifecycle') == 'deprecated') != bool(new and new.get('lifecycle') == 'deprecated')
        if changed or deprecated:
            add(owners.get(key))
    if not rollback:
        for op in operations:
            if op.get('entity') != 'node' or op.get('action') not in ('create', 'update'):
                continue
            key = op.get('targetId')
            slot = node_slot(after.get(key))
            if slot and slot != node_slot(before.get(key)) and REF_PREFIX + slot not in _refs(op):
                add(op)
    return found


def brief_excerpt(sk, nodes, paths, text, budget):
    nodes = _nodes(nodes)
    occupied = fills(sk, nodes)
    plan = []
    for slot, entry in sorted(sk.plan.items()):
        item = entry['item']
        modules = _patterns(sk, slot)
        if not any(_matches(path, modules) for path in paths):
            continue
        plan.append({'slot': slot, 'domain': entry['domain'], **{key: item[key] for key in ('layer', 'type', 'title')},
                     'aliases': item.get('aliases', []), 'boundary': item.get('boundary', {}),
                     'cardinality': item.get('cardinality', 'one'), 'modules': modules,
                     'filled': [{'nodeId': key, 'key': nodes[key].get('key'), 'title': nodes[key].get('title', '')} for key in occupied[slot]]})
    chosen = {item['domain'] for item in plan}
    domains = [{'slot': slot, 'nodeId': domain['nodeId'], 'key': nodes[domain['nodeId']].get('key'),
                'title': nodes[domain['nodeId']].get('title', ''), 'modules': domain['modules']}
               for slot, domain in sorted(sk.domains.items()) if slot in chosen]
    haystack = normal(text + ' ' + ' '.join(item['title'] for item in plan))
    terms = [deepcopy(term) for term in sk.terms if any(normal(word) in haystack for word in [term['term'], *term.get('aliases', []), *term.get('avoid', [])])]
    result = {'hash': sk.hash, 'domains': domains, 'plan': plan, 'terms': terms}
    omitted = 0
    for section in ('plan', 'terms', 'domains'):
        while result[section] and len(json.dumps(result, ensure_ascii=False)) > budget:
            result[section].pop()
            omitted += 1
    return result, omitted


def scan_rows(sk, nodes, source_paths=None, *, ledger=None, index=None):
    if sk is None:
        return []
    result, occupied = [], fills(sk, nodes)
    for slot, entry in sorted(sk.plan.items()):
        item, node_ids = entry['item'], occupied[slot]
        if not node_ids:
            modules = _patterns(sk, slot)
            command = f'inspan get {shlex.quote(entry["nodeId"])}'
            if ledger is not None and index is not None and modules:
                command = f'inspan bulk batch {shlex.quote(str(ledger))} --index {shlex.quote(str(index))} --path {shlex.quote(modules[0])}'
            result.append({'kind': 'slot_unfilled', 'slotId': slot, 'nodeId': entry['nodeId'],
                           'title': item['title'], 'layer': item['layer'], 'next': command})
        elif item.get('cardinality', 'one') == 'one' and len(node_ids) > 1:
            result.append({'kind': 'slot_overfilled', 'slotId': slot, 'nodeId': entry['nodeId'], 'nodeIds': node_ids})
    if source_paths is not None:
        result.extend({'kind': 'folder_uncovered', 'path': path} for path in uncovered_folders(sk, source_paths))
    return result


def reserved_annotation():
    return {FIELD: {'schema': {'oneOf': [deepcopy(ROOT_SCHEMA), deepcopy(DOMAIN_SCHEMA)]},
                    'example': {'inventoryHash': '0' * 64, 'domains': ['sl_orders']},
                    'note': 'A scan skeleton is an L0 root and L1 domain plan. Changes require a person at a terminal.'},
            SLOT_FIELD: {'schema': deepcopy(SLOT_ID), 'example': 'sl_refund',
                         'note': 'The plan slot filled by this Node; compiled from skeleton:<slot> evidence.'}}


def stored_warnings(nodes):
    warnings = []
    sk = read_skeleton(nodes)
    for key, node in sorted(_live(nodes).items()):
        content = _content(node)
        if FIELD in content:
            schema = ROOT_SCHEMA if node.get('layer') == 'L0' else DOMAIN_SCHEMA
            if node.get('layer') not in ('L0', 'L1'):
                warnings.append(f'{key}: x-skeleton belongs to an L0 or L1 Node')
            warnings.extend(f'{key}: /content/x-skeleton{ptr}: {message}' for ptr, message in _problems(schema, content[FIELD]))
        if SLOT_FIELD in content:
            if node_slot(node) is None:
                warnings.append(f'{key}: /content/x-slot: expected a sl_ slot ID')
            elif sk is None or node_slot(node) not in sk.plan:
                warnings.append(f'{key}: /content/x-slot: unknown plan slot {node_slot(node)}')
    if sk:
        warnings.extend(f'{key}: {ptr}: {message}' for key, ptr, message in sk.malformed)
    return sorted(set(warnings))
