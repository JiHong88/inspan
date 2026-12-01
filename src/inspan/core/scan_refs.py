"""Deterministic inventory citations and file evidence shared by scanning and the Compiler."""
from dataclasses import dataclass, field
from copy import deepcopy
from pathlib import Path
import re

from .bulk_input import BulkInputError, checked_index, nfc_path, whole_file_section_id
from .file_fingerprint import FingerprintError, fingerprint_file
from .model_store import document_hash
from .resources import bundled_validator, schema_messages

MAX_SHOWN_ERRORS = 5
SCAN_REF = re.compile(r'^scan:(\S+)')
CITING_ACTIONS = frozenset({'create_node', 'update_node', 'link_nodes', 'unlink_nodes', 'transition_node', 'update_edge',
                            'delete_node', 'restore_node'})

def _validate(value, part, code='INVALID_INVENTORY'):
    """Schema check of one inventory. A document of another kind is named in one line; at most
    MAX_SHOWN_ERRORS schema messages are shown, then how many more there were."""
    if part == 'inventory':
        kind = value.get('kind') if isinstance(value, dict) else None
        if kind != 'scan_inventory':
            got = kind if isinstance(kind, str) else type(value).__name__ if not isinstance(value, dict) else 'no kind'
            raise BulkInputError(code, f'expected a scan_inventory (inspan scan inventory --out), got {str(got)[:80]}')
    messages = schema_messages(bundled_validator('scan-inventory.schema.json', part), value)
    if messages:
        shown = [message[:300] for message in messages[:MAX_SHOWN_ERRORS]]
        more = len(messages) - len(shown)
        raise BulkInputError(code, '; '.join(shown) + (f'; … and {more} more schema errors' if more else ''))


def checked_inventory(inventory):
    _validate(inventory, 'inventory')
    ids = set()
    for item in (*inventory['files'], *inventory['facts']):
        if item['id'] in ids:
            raise BulkInputError('INVALID_INVENTORY', f"duplicate id {item['id']}")
        ids.add(item['id'])
    return inventory


def fact_label(fact):
    """A short human name for an inventory fact, shown next to its ID in batch briefs: the symbol or test name with its
    form, the heading title, the import spec, `field value` of a manifest, or the config kind."""
    kind = fact['kind']
    if kind == 'unit':
        label = f"{fact['form']} {fact['name']}"
        return label + (f" ({fact['displayName']})" if fact.get('displayName') else '')
    if kind == 'heading':
        return fact['title']
    if kind == 'import':
        return fact['spec']
    if kind == 'manifest':
        return f"{fact['field']} {fact['value']}"
    return f"config {fact.get('configKind') or 'file'}"


def section_files(inventory, index):
    """{section ID: inventory file ID} for section citations that stand for a file: every section of a scan index
    built from this inventory, and without an index the whole-file section ID of each inventory file (a code file is
    one section, `bulk_input.whole_file_section_id`)."""
    files = {item['id'] for item in inventory['files']}
    if index is not None:
        checked_index(index)
        if index.get('origin') != 'scan_inventory' or index['catalogHash'] != document_hash(inventory):
            raise BulkInputError('INDEX_MISMATCH', 'the section index was not built from this inventory with inspan scan index; '
                                                   'pass the index made from --inventory (or omit --index)')
        return {section['id']: section['fileId'] for section in index['sections'] if section['fileId'] in files}
    return {whole_file_section_id(item['path']): item['id'] for item in inventory['files']}


def check_scan_refs(proposal, inventory, index=None):
    """(errors, warnings) on how a Proposal cites the inventory.

    A `scan:<id>` reference must name a file or fact of this inventory. A `source_explicit` Node or
    Edge operation must cite at least one, since that basis claims the source says so; a
    `source_explicit` `create_artifact` must name a file of the inventory (the file is the fact; Artifact
    operations may also cite in `sourceRefs`, checked like any other). An `inferred` operation is fine without a
    citation but the Proposal should then state its assumptions.
    A section ID from the batch brief of a scan index (`sec_…`) stands for its file, like `scan:f_…`: every section of
    `index` (the scan index made from this inventory) and, without it, the whole-file section of a code file. Section
    IDs that resolve to no inventory file are left alone (a design-document index may cite them).
    """
    checked_inventory(inventory)
    if not isinstance(proposal, dict):
        return ['proposal must be a JSON object'], []
    known = {item['id'] for item in (*inventory['files'], *inventory['facts'])}
    paths = {nfc_path(item['path']) for item in inventory['files']}
    sections = section_files(inventory, index)
    errors, warnings = [], []

    def cited(refs, where):
        found = 0
        for ref in refs if isinstance(refs, list) else []:
            match = SCAN_REF.match(ref) if isinstance(ref, str) else None
            if match:
                found += 1
                if match.group(1) != 'inventory' and match.group(1) not in known:
                    errors.append(f'{where}: unknown scan reference {match.group(1)}')
            elif isinstance(ref, str) and (ref.split(maxsplit=1) or [''])[0] in sections:
                found += 1
        return found

    cited(proposal.get('sourceRefs'), 'proposal')
    uncited_inferred = []
    for op in proposal.get('operations') or []:
        if not isinstance(op, dict):
            continue
        op_id, action = op.get('opId', '?'), op.get('action')
        found = cited(op.get('sourceRefs'), op_id)
        if action == 'create_artifact':
            path = op.get('artifact', {}).get('path') if isinstance(op.get('artifact'), dict) else None
            if op.get('basis') == 'source_explicit' and (not isinstance(path, str) or nfc_path(path) not in paths):
                errors.append(f'{op_id}: source_explicit create_artifact names a path that is not in the inventory: {path}')
            continue
        if action not in CITING_ACTIONS:
            continue  # View and Config have no sourceRefs; an Artifact operation's citation is optional
        if op.get('basis') == 'source_explicit' and not found:
            refs = op.get('sourceRefs') if isinstance(op.get('sourceRefs'), list) else []
            unresolved = index is None and any(isinstance(ref, str) and ref.startswith('sec_') for ref in refs)
            errors.append(f'{op_id}: source_explicit needs a scan:<id> reference to a file or fact of the inventory'
                          + ('; a section ID (sec_…) of a Markdown or split file counts only when validate-proposal also '
                             'gets --index <the scan index>' if unresolved else ''))
        elif op.get('basis') == 'inferred' and not found:
            uncited_inferred.append(op_id)
    if uncited_inferred and not proposal.get('assumptions'):
        warnings.append('inferred operations cite no inventory fact and the Proposal states no assumptions: '
                        + ', '.join(uncited_inferred[:10]) + (', …' if len(uncited_inferred) > 10 else ''))
    return errors, warnings



@dataclass(frozen=True)
class Finding:
    code: str
    op_id: str | None
    message: str
    severity: str = 'error'

    def text(self):
        prefix = f'{self.code}: ' if self.code else ''
        return (f'{self.op_id}: ' if self.op_id else '') + prefix + self.message


@dataclass
class Findings:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    slots: dict = field(default_factory=dict)

    def add(self, code, message, op_id=None, severity='error'):
        finding = Finding(code, op_id, message, severity)
        (self.errors if severity == 'error' else self.warnings).append(finding)
        return finding


def references(proposal):
    """(operation id or 'proposal', source references) without trusting malformed input."""
    if not isinstance(proposal, dict):
        return
    yield 'proposal', proposal.get('sourceRefs') if isinstance(proposal.get('sourceRefs'), list) else []
    for op in proposal.get('operations') or []:
        if isinstance(op, dict):
            yield op.get('opId', '?'), op.get('sourceRefs') if isinstance(op.get('sourceRefs'), list) else []


def cited_files(proposal, inventory, index=None):
    checked_inventory(inventory)
    files = {f['id']: f for f in inventory['files']}
    by_path = {f['path']: f for f in files.values()}
    facts = {f['id']: f for f in inventory['facts']}
    sections = section_files(inventory, index)
    result = {}
    for op_id, refs in references(proposal):
        found = {}
        for ref in refs if isinstance(refs, list) else []:
            if not isinstance(ref, str):
                continue
            token = ref.split(maxsplit=1)[0] if ref.split() else ''
            key = token[5:] if token.startswith('scan:') else sections.get(token)
            item = files.get(key) or by_path.get(facts.get(key, {}).get('path'))
            if item:
                found[item['id']] = item['path']
        if found:
            result[op_id] = found
    return result


def stale_refs(proposal, inventory, index=None, app_root=None):
    if app_root is None:
        return []
    files = {item['id']: item for item in checked_inventory(inventory)['files']}
    seen, result = {}, []
    for op_id, refs in cited_files(proposal, inventory, index).items():
        for file_id, path in sorted(refs.items()):
            if file_id not in seen:
                try:
                    fingerprint = fingerprint_file(app_root, path)
                    seen[file_id] = None if fingerprint['sha256'] == files[file_id]['sha256'] else 'changed'
                except FingerprintError as exc:
                    seen[file_id] = 'missing' if exc.code == 'FILE_MISSING' else 'unreadable'
            if seen[file_id]:
                result.append({'opId': op_id, 'fileId': file_id, 'path': path, 'reason': seen[file_id]})
    return result


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not key.startswith('x-'):
                yield from _strings(item)


def explicit_unsupported(proposal, inventory):
    facts = {f['id']: f for f in checked_inventory(inventory)['facts']}
    result = []
    for op in proposal.get('operations') or []:
        if not isinstance(op, dict) or op.get('basis') != 'source_explicit' \
                or op.get('action') not in ('create_node', 'update_node', 'replace_node'):
            continue
        cited = [facts[ref.split(maxsplit=1)[0][5:]] for ref in op.get('sourceRefs') or []
                 if isinstance(ref, str) and ref.startswith('scan:') and ref.split(maxsplit=1)[0][5:] in facts]
        if not cited:
            continue
        if op['action'] == 'update_node':
            values = [patch.get('value') for patch in op.get('changes') or []
                      if isinstance(patch, dict) and not any(segment.startswith('x-') for segment in patch.get('path', '').split('/'))]
        else:
            node = op.get('node') or {}
            values = [node.get('title'), node.get('summary'), node.get('content')]
        text = ' '.join(_strings(values)).casefold()
        tokens = {word.casefold() for fact in cited for word in re.findall(r'\w{3,}', fact_label(fact))}
        if tokens and not any(token in text for token in tokens):
            result.append(op.get('opId', '?'))
    return result


def resolution_evidence(proposal, nodes=None):
    """Include newly answered estimate evidence without rewriting the submitted Proposal.

    Apply the complete patch before reading entries, so a whole-entry replacement and separate
    status/resolution patches have the same checks. Historical answers are not revalidated when
    an unrelated field changes.
    """
    from .inferred_record import read_inferred
    from .proposal_compiler import json_patch
    if not isinstance(proposal, dict):
        return proposal
    operations = proposal.get('operations')
    if not isinstance(operations, list):
        return proposal
    result = None
    for position, op in enumerate(operations):
        if not isinstance(op, dict):
            continue
        before = (nodes or {}).get(op.get('nodeId'))
        if op.get('action') == 'create_node':
            before, after = None, op.get('node')
        elif op.get('action') == 'update_node' and before is not None:
            try:
                after = json_patch(before, op.get('changes', []))
            except (ValueError, KeyError, TypeError, IndexError):
                continue  # structural validation reports malformed patches
        else:
            continue
        if not isinstance(after, dict):
            continue
        answered = {row['id'] for row in read_inferred(before) if row['state'] == 'resolved'}
        sources = [source for row in read_inferred(after)
                   if row['state'] == 'resolved' and row['id'] not in answered
                   for source in row['resolution']['sources'] if source.startswith('scan:')]
        if not sources:
            continue
        if result is None:
            result = deepcopy(proposal)
        refs = op.get('sourceRefs') if isinstance(op.get('sourceRefs'), list) else []
        result['operations'][position]['sourceRefs'] = list(dict.fromkeys([*refs, *sources]))
    return result if result is not None else proposal


def evidence_findings(proposal, *, inventory=None, index=None, app_root=None, strict=False, nodes=None):
    proposal = resolution_evidence(proposal, nodes)
    result = Findings()
    has_scan = any(isinstance(ref, str) and ref.startswith('scan:')
                   for _, refs in references(proposal) for ref in refs if isinstance(refs, list))
    if inventory is None:
        if has_scan:
            result.add('SCAN_REFS_UNCHECKED', 'scan references need --inventory to check their evidence',
                       severity='error' if strict else 'warning')
        return result
    errors, warnings = check_scan_refs(proposal, inventory, index)
    for message in errors:
        result.add('COMPILE_ERROR', message)
    for message in warnings:
        result.add('', message, severity='warning')
    for item in stale_refs(proposal, inventory, index, app_root):
        result.add('SCAN_REF_STALE', f"{item['fileId']} {item['path']}: {item['reason']}; scan the application again",
                   item['opId'], 'error' if strict else 'warning')
    for op_id in explicit_unsupported(proposal, inventory):
        result.add('EXPLICIT_UNSUPPORTED', 'the written text names none of the cited facts; review source_explicit', op_id, 'warning')
    if app_root is not None:
        # Imported at call time: validate_proposal calls the shared scan checker too.
        from .validate_proposal import inventory_root_warnings
        for message in inventory_root_warnings(inventory, app_root):
            result.add('', message, severity='warning')
    return result
