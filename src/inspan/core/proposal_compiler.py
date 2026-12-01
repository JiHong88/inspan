#!/usr/bin/env python3
"""Compile a validated Modeling Proposal into an UNAPPLIED ChangeSet (a repair Proposal into a repair ChangeSet).

Pure modeling compilation: never writes to .inspan, never approves, never applies.
This reference implementation intentionally enforces a strict policy.
"""
from __future__ import annotations
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re
from pathlib import Path
import sys
import uuid
from types import SimpleNamespace

from .query import ModelQuery, load
from .validate_proposal import (REPAIR_ACTIONS, binding_semantic_warnings, scope_unverified, stale_revisions,
                                summary_warnings, validate_proposal)
from .validate import changeset_issues, check_snapshot, invalid_model_message, max_node_bytes
from .model_store import project_access, document_hash, encode_json, read_snapshot
from .resources import SCHEMA_VERSION, bundled_validator
from .node_lifecycle import revise_node, transition_node
from .view_model import referenced_nodes, resolve_view_references, resolve_view_patches
from .artifact_model import binding_key, check_artifacts, path_key, resolve_artifact, resolve_units
from . import artifact_model
from .node_trash import reserved_node_ids, reserved_node_keys, restored_node
from .restructuring import resolve_restructuring, validate_restructuring, RestructuringError
from .content_validation import ContentValidator, ContentValidationError
from .important import CODE as IMPORTANT_CODE, change_warnings as important_change_warnings, broad_warnings, \
    unmarked_warnings
from .file_fingerprint import FingerprintError, fingerprint_file
from .graph_traversal import confirmed_dependencies, cycle_trails
from .impact_paths import ImpactAnalysis, set_impacts

NAMESPACE = uuid.UUID('a47a2b97-5de1-4a9c-9969-a2ef0091bac7')
PREFIX = {'L0':'FND','L1':'DOM','L2':'PRD','L3':'UX','L4':'ARC','L5':'ENG','L6':'FEAT'}
SAFETY = ('UNAPPLIED: needs prepare/policy evaluation, approval when required, state precondition recheck, '
          'transactional apply & post-apply validation')


class CompileError(ValueError):
    """A Proposal that does not compile. `code` is COMPILE_ERROR, or STALE_REVISION when the model changed
    after the Proposal was written (`stale` lists {opId, targetId}); read the targets again and rebase.
    ALREADY_APPLIED and PROPOSAL_ID_REUSED (applied_record) carry `detail` ({changeSetId}), merged into as_dict."""

    def __init__(self, message, code='COMPILE_ERROR', stale=None, detail=None):
        super().__init__(message)
        self.code = code
        self.stale = stale or []
        self.detail = dict(detail or {})

    def as_dict(self):
        result = {'code': self.code, 'message': str(self)}
        if self.stale:
            result['staleRevisions'] = self.stale
        result.update(self.detail)
        return result


def stale_error(message, stale):
    return CompileError(message, 'STALE_REVISION', stale)


def digest(value):
    return document_hash(value)


def new_id(kind, proposal_id, op_id):
    return f'{kind}_{uuid.uuid5(NAMESPACE, proposal_id + ":" + op_id).hex}'


def unit_id(proposal_id, op_id, temp_id):
    """Units are leaves inside one Artifact; a shorter ID is enough and stays stable across renames."""
    return 'u_' + uuid.uuid5(NAMESPACE, f'{proposal_id}:{op_id}:{temp_id}').hex[:16]


def key_for(layer, taken):
    """The sequential key: one above the highest number of the layer prefix in `taken`."""
    prefix=PREFIX[layer]
    current=[int(k[len(prefix)+1:]) for k in taken
             if k.startswith(prefix+'-') and k[len(prefix)+1:].isdigit()]
    num=max(current, default=0)+1
    key=f'{prefix}-{num:03d}'
    taken.add(key)
    return key


KEY_SCHEMES = ('sequential', 'hashed')
HASHED_KEY_CHARS = 4  # hex characters a hashed key starts with


def key_scheme(config):
    """The config's keyScheme: sequential (the default when absent) or hashed."""
    value = config.get('keyScheme') if isinstance(config, dict) else None
    return value if value in KEY_SCHEMES else 'sequential'


def issue_key(layer, node_id, taken, scheme='sequential'):
    """A new key for Node `node_id`, not in `taken` (live and trashed keys and keyAliases), added to it.

    sequential: key_for. hashed: the layer prefix and the first HASHED_KEY_CHARS upper-case hex
    characters of the SHA-256 of the Node ID, one more character at a time while that key is
    taken; it depends only on the ID, so Nodes created on different branches rarely share a key.
    A digest taken at every length (never in practice) falls back to key_for.
    """
    if scheme == 'hashed':
        digest = hashlib.sha256(node_id.encode('utf-8')).hexdigest().upper()
        for size in range(HASHED_KEY_CHARS, len(digest) + 1):
            key = f'{PREFIX[layer]}-{digest[:size]}'
            if key not in taken:
                taken.add(key)
                return key
    return key_for(layer, taken)


def json_patch(document, patches):
    """Node content-only subset of RFC 6902; managed Node fields stay immutable."""
    return _json_patch(document, patches, ('/title', '/summary', '/content'), ('/content/',))


def edge_patch(document, patches):
    """Edit relationship meaning while preserving ID, origin and managed metadata."""
    return _json_patch(document, patches,
                       ('/from', '/to', '/type', '/status', '/reason', '/watchPaths'),
                       ('/watchPaths/',))


def view_patch(document, patches):
    """Edit presentation metadata and references, never Node content or managed fields."""
    return _json_patch(document, patches, ('/title', '/description', '/sections'), ('/sections/',))


def config_patch(document, patches):
    """Edit existing project settings; identity/version metadata remain Core-owned."""
    return _json_patch(document, patches, ('/project', '/approval', '/ai', '/validation', '/implementation', '/keyScheme', '/migration'),
                       ('/project/', '/approval/', '/ai/', '/validation/', '/implementation/', '/migration/'))


def artifact_patch(document, patches):
    """Edit path, description, condition, units and bindings. Unit IDs and kinds are Core-owned identity."""
    for patch in patches:
        if re.fullmatch(r'/units/[^/]+/(?:id|kind)', patch.get('path', '')):
            raise CompileError(f'unit id and kind cannot be patched: {patch["path"]}')
    return _json_patch(document, patches, ('/path', '/description', '/condition', '/units', '/bindings'),
                       ('/condition/', '/units/', '/bindings/'))


def _json_patch(document, patches, fields, prefixes):
    """Shared strict patch mechanics; callers define entity-specific write scopes."""
    doc=deepcopy(document)
    for patch in patches:
        if patch.get('op') not in ('add', 'replace', 'remove'):
            raise CompileError(f'unsupported patch operation: {patch.get("op")}')
        path=patch['path']
        if path not in fields and not path.startswith(prefixes):
            raise CompileError(f'disallowed patch path: {path}')
        tokens=path[1:].split('/')
        if '' in tokens:
            raise CompileError(f'invalid JSON pointer: empty token (trailing or doubled slash): {path}')
        if any('~' in t.replace('~1','').replace('~0','') for t in tokens):
            raise CompileError(f'invalid JSON pointer escaping: {path}')
        tokens=[t.replace('~1','/').replace('~0','~') for t in tokens]
        obj=doc
        for token in tokens[:-1]:
            if isinstance(obj,dict):
                if token not in obj:raise CompileError(f'parent path absent: {path}')
                obj=obj[token]
            elif isinstance(obj,list):
                if not token.isascii() or not token.isdecimal() or (len(token)>1 and token[0]=='0') or int(token)>=len(obj):
                    raise CompileError(f'invalid array index: {path}')
                obj=obj[int(token)]
            else:raise CompileError(f'parent not traversable: {path}')
        last=tokens[-1]
        action=patch['op']
        if isinstance(obj,dict):
            if action=='add':obj[last]=deepcopy(patch['value'])
            elif action=='replace':
                if last not in obj:raise CompileError(f'replace missing key: {path}')
                obj[last]=deepcopy(patch['value'])
            elif action=='remove':
                if last not in obj:raise CompileError(f'remove missing key: {path}')
                del obj[last]
        elif isinstance(obj,list):
            if last=='-' and action=='add':obj.append(deepcopy(patch['value']));continue
            if not last.isascii() or not last.isdecimal() or (len(last)>1 and last[0]=='0'):
                raise CompileError(f'bad array index: {path}')
            idx=int(last)
            if action=='add':
                if idx>len(obj):raise CompileError(f'add index out of bounds: {path}')
                obj.insert(idx,deepcopy(patch['value']))
            elif action=='replace':
                if idx>=len(obj):raise CompileError(f'replace index out of bounds: {path}')
                obj[idx]=deepcopy(patch['value'])
            elif action=='remove':
                if idx>=len(obj):raise CompileError(f'remove index out of bounds: {path}')
                obj.pop(idx)
        else:raise CompileError(f'cannot modify primitive: {path}')
    return doc


def changed_patch_paths(document, patches):
    """Array insertion/removal shifts later indices, so watch the whole array."""
    current = deepcopy(document)
    paths = []
    for patch in patches:
        path = patch['path']
        tokens = [t.replace('~1', '/').replace('~0', '~') for t in path[1:].split('/')]
        parent = current
        for token in tokens[:-1]:
            parent = parent[int(token)] if isinstance(parent, list) else parent[token]
        if isinstance(parent, list) and patch['op'] in ('add', 'remove'):
            path = path.rsplit('/', 1)[0]
        paths.append(path)
        current = json_patch(current, [patch])
    return paths


def validate_entity(value, name, rules=True):
    """One document against its bundled schema; a ChangeSet also against the rules its schema cannot state
    (`rules=False` skips them for a caller that checks each one itself with its own error code)."""
    errors=sorted(bundled_validator(name).iter_errors(value), key=lambda e: str(list(e.path)))
    if errors:
        from .schema_messages import describe  # readable rule and limit, short value
        raise CompileError(f'{name}: '+ '; '.join(f'{list(e.path)} {describe(e)}' for e in errors))
    issues = changeset_issues(value) if rules and name == 'changeset.schema.json' else []
    if issues:
        raise CompileError(f'{name}: ' + '; '.join(issues))


def scope_errors(before, after, ref=None, final_validator=None):
    """Errors for a rule's content.appliesTo and content.checks, checked when a Proposal writes or changes either; a
    stored value (even prose) is read as it is, so an edit elsewhere in the Node never fails on it. See rule_scope and
    rule_checks.

    Each error names the Node (`ref`, its tmp: or n_ ID; default after['id']) and the /content/appliesTo or
    /content/checks path, as a content error does. `final_validator` returns the ContentValidator of the final Config
    (or None): when the schema bound to the Node defines the field, that schema reports its shape and only what it
    cannot state (glob syntax; for checks also regex compilation, duplicate ids and a missing scope) is checked here.
    """
    from .rule_scope import FIELD, applies_to_errors  # late: rule_scope reads through the Apply Engine
    from .rule_checks import FIELD as CHECKS, checks_errors
    content = after.get('content')
    if not isinstance(content, dict) or (FIELD not in content and CHECKS not in content):
        return []
    old = before.get('content') if before else None
    old = old if isinstance(old, dict) else {}
    same = lambda field: field in old and field in content and old[field] == content[field]  # noqa: E731
    validator = final_validator() if final_validator else None
    ref = ref or after.get('id')
    errors = []
    if FIELD in content and not same(FIELD):
        shaped = validator is not None and validator.declares(after, FIELD)
        errors += [f'{ref}:content:/content/{FIELD}{pointer} (rule scope): {message}'
                   for pointer, message in applies_to_errors(content[FIELD], glob_only=shaped)]
    if CHECKS in content and not same(CHECKS):
        shaped = validator is not None and validator.declares(after, CHECKS)
        errors += [f'{ref}:content:/content/{CHECKS}{pointer} (rule check): {message}'
                   for pointer, message in checks_errors(content[CHECKS], glob_only=shaped, scoped=FIELD in content)]
    return errors


def check_scope(op_id, before, after):
    """scope_errors as one CompileError (prefixed by the operation)."""
    errors = scope_errors(before, after)
    if errors:
        raise CompileError((f'{op_id}: ' if op_id else '') + '; '.join(errors))


def important_warnings(before_nodes, after_nodes, operations, restructuring=None):
    """IMPORTANT_CHANGE warnings (important.change_warnings) of a compiled ChangeSet: `operations` name the
    operation of each Node, `restructuring` (resolved) the sources of a split or merge."""
    owners = {op['targetId']: op['id'] for op in operations if op['entity'] == 'node'}
    sources = {item['nodeId'] for item in (restructuring or {}).get('sources') or ()}
    return important_change_warnings(before_nodes, after_nodes, owners, sources)


def check_conflicts(writes, live, warnings, decider='person'):
    """The x-conflicts entries the Proposal writes (conflict_record.write_errors) as one CompileError of the first
    operation that has any, checked against the final live Nodes `live`; its CONFLICT_LIKE_KEY and
    DISPUTED_PATH_EDITED advice (conflict_record.write_warnings) is added to `warnings`, prefixed by the operation."""
    from .conflict_record import removed_open, write_errors, write_warnings
    for op_id, before, after, paths in writes:
        if after['id'] not in live:
            continue  # deleted again by this Proposal
        errors = write_errors(before, after, live_ids=live)
        if errors:
            raise CompileError(f'{op_id}: ' + '; '.join(errors))
        if decider == 'ai':
            removed = removed_open(before, after)
            if removed:
                raise CompileError(f'{op_id}: open conflicts must be resolved, not removed: '
                                   + ', '.join(sorted(identifier for identifier, _ in removed)), 'OPEN_CONFLICT_REMOVED')
        warnings.extend(f'{op_id}: {warning}' for warning in write_warnings(before, after, paths))


def check_not_in_code(writes, live):
    """The x-notInCode entries the Proposal writes (not_in_code.write_errors, one why per term across the whole
    Proposal) as one CompileError of the first operation that has any."""
    from .not_in_code import write_errors
    whys = {}
    for op_id, before, after, _ in writes:
        if after['id'] not in live:
            continue  # deleted again by this Proposal
        errors = write_errors(before, after, whys=whys)
        if errors:
            raise CompileError(f'{op_id}: ' + '; '.join(errors))


def _entries(node, field='x-conflicts'):
    """{conflict id: entry} of the well-formed x-conflicts entries of a Node (None: no Node)."""
    value = ((node or {}).get('content') or {}).get(field)
    return {entry['id']: entry for entry in value if isinstance(entry, dict) and isinstance(entry.get('id'), str)} \
        if isinstance(value, list) else {}


def check_inferred(proposal, writes, live, decider, warnings):
    from .inferred_record import write_errors, settle_errors, write_warnings, open_inferred
    from .impact_paths import annotation_path
    by_id = {op['opId']: op for op in proposal['operations']}
    for op_id, before, after, paths in writes:
        if after['id'] not in live:
            continue
        errors = write_errors(before, after)
        if errors:
            raise CompileError(f'{op_id}: ' + '; '.join(errors))
        errors = settle_errors(before, after, decider=decider)
        if errors:
            raise CompileError(f'{op_id}: ' + '; '.join(line for _, line in errors), errors[0][0])
        warnings.extend(f'{op_id}: {line}' for line in write_warnings(before, after))
        op = by_id[op_id]
        design = before is None or any(not annotation_path(path) for path in paths or ())
        if op.get('basis') == 'inferred' and design and not open_inferred(live[after['id']]):
            raise CompileError(f'{op_id}: inferred design needs an open x-inferred question (qi_…): '
                               'state what was guessed and what to ask', 'INFERRED_UNMARKED')
    for op in proposal['operations']:
        if (op['action'] == 'transition_node' and op['fromLifecycle'] == 'draft'
                and op['toLifecycle'] in ('review', 'approved') and open_inferred(live.get(op['nodeId']))):
            raise CompileError(f'{op["opId"]}: answer open estimate questions before promotion (inspan answers)',
                               'ESTIMATE_NOT_DRAFT')


def check_kept_questions(proposal, writes, decider, warnings):
    from .proposal_questions import unkept_questions, unkept_question_messages
    missing = unkept_questions(proposal, [after for _, _, after, _ in writes])
    if missing:
        messages = unkept_question_messages(proposal, missing)
        if decider == 'ai':
            raise CompileError('; '.join(messages), 'QUESTION_NOT_KEPT')
        warnings.extend(messages)


def check_ai_decisions(proposal, writes, decider):
    """Match recorded decisions to the exact conflict or inferred resolution written here."""
    decisions = proposal.get('aiDecisions') or []
    if decisions and decider != 'ai':
        raise CompileError('aiDecisions requires effective AI decision mode; ask the person or remove the decisions',
                           'AI_DECIDES_OFF')
    turned, newly, unnamed = {}, {}, []
    for _, before, after, _ in writes:
        for kind, field in (('conflict', 'x-conflicts'), ('question', 'x-inferred')):
            old, new = _entries(before, field), _entries(after, field)
            for identifier, entry in new.items():
                if entry.get('status') != 'resolved':
                    continue
                decided = (entry.get('resolution') or {}).get('decidedBy')
                previous = old.get(identifier)
                settled = not (previous is not None and previous.get('status') == 'resolved'
                               and (previous.get('resolution') or {}).get('decidedBy') == decided)
                key = (kind, after['id'], identifier)
                if settled and (previous is not None or decider == 'ai'):
                    turned[key] = decided
                if isinstance(decided, str) and decided.startswith('ai:') and settled:
                    newly[key] = decided
                elif decider == 'ai' and settled:
                    unnamed.append(key)
    if unnamed:
        raise CompileError('under AI decision mode every resolved conflict or question carries resolution.decidedBy '
                           'ai:<name> and its aiDecisions entry (reason and evidence): '
                           + ', '.join(f'{identifier} of {node}' for _, node, identifier in sorted(unnamed)),
                           'AI_DECISION_UNRECORDED')
    asked = {question['id'] for question in proposal.get('questions') or ()}
    recorded = set()
    for index, item in enumerate(decisions):
        if item['kind'] == 'ledger':
            continue  # ledger_records.link_batch checks carried revisions against their ledger
        if item['kind'] == 'question':
            if item['questionId'] in asked:
                raise CompileError(f'aiDecisions/{index}: answered question is still in questions', 'AI_DECISION_MISMATCH')
            if 'interviewId' in item and 'nodeId' in item:
                raise CompileError(f'aiDecisions/{index}: interview and model question subjects cannot be combined',
                                   'AI_DECISION_MISMATCH')
            if 'nodeId' not in item:
                continue
            if not item['questionId'].startswith('qi_'):
                raise CompileError(f'aiDecisions/{index}: a model question has a qi_ questionId', 'AI_DECISION_MISMATCH')
        key = (item['kind'], item['nodeId'], item['conflictId' if item['kind'] == 'conflict' else 'questionId'])
        if key not in turned or turned[key] != item['decidedBy']:
            raise CompileError(f'aiDecisions/{index}: no matching resolution with decidedBy {item["decidedBy"]}',
                               'AI_DECISION_MISMATCH')
        recorded.add(key)
    missing = sorted(key for key in newly if key not in recorded)
    if missing:
        raise CompileError('an AI resolution needs its aiDecisions entry: '
                           + ', '.join(f'{identifier} of {node}' for _, node, identifier in missing),
                           'AI_DECISION_UNRECORDED')


def edge_key(e):
    return ((e['type'],) + tuple(sorted([e['from'],e['to']]))) if e['type']=='related_to' else (e['type'],e['from'],e['to'])


def cycle_path(edges):
    """Return a concrete confirmed directed cycle if one exists."""
    adjacency = {node: sorted(targets) for node, targets in confirmed_dependencies(edges).items()}
    nodes = sorted(set(adjacency) | {target for targets in adjacency.values() for target in targets})
    for trail, start in cycle_trails(adjacency, nodes):
        return trail[start:]
    return None


def cycle_edges(cycle, edges):
    """One propagating Edge per hop of a cycle returned by cycle_path, by lowest ID."""
    by_pair = {}
    for edge in edges:
        if edge['status'] == 'confirmed' and edge['type'] != 'related_to':
            by_pair.setdefault((edge['from'], edge['to']), []).append(edge)
    return [min(by_pair[(source, target)], key=lambda e: e['id']) for source, target in zip(cycle, cycle[1:])]


def cycle_error(cycle, final_edges, original_edges):
    """Name every Edge and its type on the cycle so mixed-type round trips are explicit.

    Cycles are checked over every confirmed type except related_to. A cycle whose
    Edges are all unchanged from the current model is pre-existing: the Proposal
    must break it (unlink_nodes, or update_edge /status to rejected) to compile.
    """
    hops = cycle_edges(cycle, final_edges)
    trail = cycle[0] + ''.join(f' -[{e["id"]} {e["type"]}]-> {e["to"]}' for e in hops)
    current = {e['id']: e for e in original_edges}
    unchanged = all(e['id'] in current and all(current[e['id']][k] == e[k] for k in ('from', 'to', 'type', 'status'))
                    for e in hops)
    if unchanged:
        return CompileError('pre-existing confirmed dependency cycle requires resolution: ' + trail +
                            '; cycles are checked over every confirmed Edge type except related_to;'
                            ' include unlink_nodes or update_edge (/status: rejected) for one of these Edges'
                            ' in this Proposal')
    return CompileError('new confirmed dependency cycle: ' + trail +
                        '; cycles are checked over every confirmed Edge type except related_to;'
                        ' remove, reject or re-point one of these Edges')


def compute_impacts(query, seeds, final_edges, touched, edge_changed_sources, analysis=None):
    """Candidates and the hop table of their routes: (items, hops).

    Union original/final dependency reachability; no AI impactHints trusted. For each search
    run (a seed over one graph) every untouched reached Node walks its parent pointers up to
    the root or to a Node already walked in that run, and each step is one hop, touched
    intermediates included. Items carry `viaEdgeIds: []`; impact_paths.set_impacts drops it
    when hops exist. tests/impact_oracle.py keeps the old per-candidate path lists.
    `analysis` (impact_paths.ImpactAnalysis), when given, records which seed and Edge reached each candidate.
    """
    by_node = {}
    hops = set()
    original_edges = list(query.edges.values())
    # A planned Edge of the same ChangeSet is valid evidence; Apply and validate
    # accept IDs from either the current or the final graph.
    known_edges = set(query.edges) | {e['id'] for e in final_edges}
    tables = {} if analysis is None else {id(edges): {e['id']: e for e in edges} for edges in (original_edges, final_edges)}
    for node, paths in seeds:
        for edge_set in (original_edges, final_edges):
            # query.impact only accepts roots in existing model
            if node not in query.nodes:
                continue
            order, parents = query.impact_tree(node, paths, edge_set)
            walked = set()
            for nid, _, _ in order:
                if nid in touched:
                    continue
                by_node.setdefault(nid, {'nodeId': nid, 'viaEdgeIds': [], 'decision': 'review',
                                         'reason': 'Confirmed dependency may require revalidation'})
                if analysis is not None:
                    analysis.reached(nid, node, tables[id(edge_set)][parents[nid][1]])
                current = nid
                while parents[current] is not None and current not in walked:
                    walked.add(current)
                    parent, edge_id = parents[current]
                    if edge_id in known_edges:
                        hops.add((current, edge_id, parent))
                    current = parent
    # Changing a relationship can directly invalidate the edge's source Node,
    # even if no content patch happened on that Node.
    for nid in edge_changed_sources:
        if nid in query.nodes and nid not in touched:
            by_node.setdefault(nid, {'nodeId': nid, 'viaEdgeIds': [], 'decision': 'review',
                                     'reason': 'Outgoing dependency relation was changed'})
    return [by_node[k] for k in sorted(by_node)], hops


def suggested_candidates(query, seeds, final_edges, touched, impacts):
    """Nodes reachable only through suggested Edges: shown as a warning, never propagated."""
    listed={item['nodeId'] for item in impacts}|set(touched)
    by_node={}
    for node, paths in seeds:
        for edge_set in (list(query.edges.values()), final_edges):
            if node not in query.nodes:continue
            for impact in query.impact(node, paths, edges=edge_set, include_suggested=True):
                if impact.get('basis')=='suggested' and impact['nodeId'] not in listed:
                    by_node.setdefault(impact['nodeId'], set()).update(impact['viaEdgeIds'])
    return [{'nodeId':nid,'viaEdgeIds':sorted(by_node[nid])} for nid in sorted(by_node)]


REFERENCE_REMEDY = {'Edge': 'unlink_nodes or update_edge it in this Proposal',
                    'View': 'update_view or delete_view it in this Proposal',
                    'Artifact': 'remove the binding with update_artifact, or delete_artifact, in this Proposal'}


def reference_errors(proposal, present, records, writers):
    """Final-model references to Nodes that are gone, each named by the operation that leaves them.

    `records` are (kind, record) pairs of the final Edges, Views and Artifacts; `writers` maps a record ID to the
    opId that wrote it in this Proposal. A written record that names a missing Node is blamed on its writer; any other
    one on the delete_node operation that removes the Node (no opId when this Proposal deletes nothing it names).
    """
    deleting = {}
    for op in proposal['operations']:
        if op['action'] == 'delete_node':
            deleting.setdefault(op['nodeId'], op['opId'])
    errors = []
    for kind, record in records:
        names = ({record[end] for end in ('from', 'to') if end in record} if kind == 'Edge' else
                 referenced_nodes(record) if kind == 'View' else artifact_model.referenced_nodes(record))
        missing = sorted(node_id for node_id in names if not present(node_id))
        if not missing:
            continue
        if record['id'] in writers:
            errors.append(f"{writers[record['id']]}: {kind} {record['id']} references missing Node {', '.join(missing)}")
            continue
        for node_id in missing:
            prefix = f'{deleting[node_id]}: ' if node_id in deleting else ''
            errors.append(f'{prefix}deleting {node_id} leaves {kind} {record["id"]} referencing it; {REFERENCE_REMEDY[kind]}')
    return errors


def generated_doc_errors(artifacts, views, writers):
    """Errors for each Artifact this Proposal writes whose description is a generated-document marker
    (artifact_model.generated_marker): a malformed marker, bindings, units or a condition, an extension other than
    .md or .html, or a View the final model does not hold (one this Proposal creates counts)."""
    errors = []
    for artifact_id, op_id in writers.items():
        artifact = artifacts.get(artifact_id)
        marker, issue = artifact_model.generated_marker_issue(artifact)
        if marker == 'invalid':
            errors.append(f'{op_id}: {issue}')
        elif marker is not None and marker['viewId'] not in views:
            errors.append(f"{op_id}: {artifact['path']}: the generated document names View {marker['viewId']}, "
                          'which the model does not hold')
    return errors


def duplicate_path_errors(artifacts, writers):
    """Final Artifacts sharing one file identity, named by the operations of this Proposal that wrote them. When the
    other Artifact is already registered (not written by this Proposal), the message names the fix: bind that
    Artifact with update_artifact instead of registering the file again."""
    by_key = {}
    for artifact in artifacts:
        by_key.setdefault(path_key(artifact['path']), []).append(artifact)
    errors = []
    for same in by_key.values():
        if len(same) < 2:
            continue
        for artifact in same:
            if artifact['id'] in writers:
                others = ', '.join(other['id'] for other in same if other is not artifact)
                registered = [other for other in same if other is not artifact and other['id'] not in writers]
                fix = (f"; to bind this file, update_artifact {registered[0]['id']} (expectedRevision "
                       f"{registered[0].get('revision')}) instead of registering it again" if registered else '')
                errors.append(f"{writers[artifact['id']]}: duplicate artifact path: {artifact['path']} "
                              f"(also registered as {others}){fix}")
    return errors


def source_refs(op):
    """An operation's own sourceRefs, carried onto every ChangeSet operation it produces.

    Absent stays absent, so Proposals without them compile to byte-identical ChangeSets.
    """
    return {'sourceRefs': list(op['sourceRefs'])} if 'sourceRefs' in op else {}


def op_trail(op):
    return {**source_refs(op), **({'basis': op['basis']} if 'basis' in op else {})}


def restructured_nodes(proposal, temp_ids, operations):
    """(source Node IDs, target Node IDs) of the Proposal's restructuring plan as far as they resolve when the
    Artifact operations are compiled (every Node operation is), or None without a plan."""
    plan = proposal.get('restructuring')
    if not isinstance(plan, dict):
        return None
    by_op = {op['id']: op['targetId'] for op in operations}

    def resolve(value):
        return by_op.get(value[3:], value) if value.startswith('op:') else temp_ids.get(value, value)
    return ({source['nodeId'] for source in plan.get('sources', [])},
            {resolve(node_id) for node_id in plan.get('targetNodeIds', [])})


def unconfirm_inferred(before, after, restructured=None):
    """Patches that keep an inferred update_artifact from confirming a binding; `after` is changed to match.

    The confirmed fact is the file's relation to a Node; unitId and nodePath only say where to look. So a
    confirmed binding keeps its status when the file already had a confirmed binding of that Node and relation,
    however the update narrows, widens or splits it. One the update would newly confirm goes back to suggested,
    as every binding of an inferred create_artifact does: a Node or relation with no confirmed binding before
    (a new or retargeted binding), and a suggested binding (same binding_key) being confirmed.

    `restructured` (`restructured_nodes`): under a split or merge plan, a confirmed binding the update moves
    from a source Node to a target Node (the same relation, unit and nodePath; the source's is gone) is the
    binding that was there, not a new claim, and keeps its status: the plan's reference checks judge the move.
    """
    confirmed = {binding_key(binding)[:2] for binding in before['bindings'] if binding['status'] == 'confirmed'}
    suggested = {binding_key(binding) for binding in before['bindings'] if binding['status'] == 'suggested'}
    moved = {}  # (relation, unitId, nodePath) -> confirmed bindings of a source Node that the update took away
    if restructured is not None:
        kept = {binding_key(binding) for binding in after['bindings'] if binding['status'] == 'confirmed'}
        for binding in before['bindings']:
            key = binding_key(binding)
            if binding['status'] == 'confirmed' and binding['nodeId'] in restructured[0] and key not in kept:
                moved[key[1:]] = moved.get(key[1:], 0) + 1
    patches = []
    for index, binding in enumerate(after['bindings']):
        key = binding_key(binding)
        if binding['status'] == 'confirmed' and (key[:2] not in confirmed or key in suggested):
            if key not in suggested and moved.get(key[1:]) and binding['nodeId'] in restructured[1]:
                moved[key[1:]] -= 1
                continue
            binding['status'] = 'suggested'
            patches.append({'op': 'replace', 'path': f'/bindings/{index}/status', 'value': 'suggested'})
    return patches


def downgrade_warning(op, count, nothing_left=False):
    """The compile warning of an inferred Artifact operation whose confirmed bindings were stored as suggested.
    `nothing_left`: an update that then changes nothing but the Artifact's revision (it only confirmed bindings),
    said outright so an `applied` result is not read as a confirmation."""
    nothing = ('; the operation now changes nothing but the Artifact revision: no binding was confirmed'
               if nothing_left else '')
    return (f"{op['opId']}: inferred_binding_downgraded: {count} binding(s) this inferred {op['action']} would "
            f'confirm stay suggested{nothing}; confirm a binding with the basis that grounds it (user_explicit, '
            'source_explicit or authored)')


def unbound_authored_warning(op, path):
    """The compile warning of a `basis: authored` create_artifact that binds nothing: the basis says the host
    wrote the file for a Node, and the registration links it to none (a binding draft submitted unreviewed)."""
    return (f"{op['opId']}: authored_without_binding: {path} is registered as a file written for a Node (basis "
            'authored) but binds none; no binding draft binds a registered file, so add the binding to the Node it '
            'was written for before submitting, or bind it later with an update_artifact Proposal')


def check_authored(project, snapshot, query, final, operations, authored):
    """Check every `basis: authored` Artifact operation: the host AI wrote the file to build a Node of this work.
    Returns the compile warnings it adds.

    `authored` holds (Proposal operation, Artifact before or None, Artifact after, ChangeSet operation) per
    operation; `final` is the model after the Proposal and `operations` its ChangeSet operations. The file must
    exist in the application (AUTHORED_FILE_MISSING) and `forChangeSet` must name a recorded ChangeSet
    (UNKNOWN_CHANGESET, whose message names the likely cause: the design change is not in this checkout,
    `artifact_observation.OTHER_CHECKOUT`). Every confirmed binding the operation writes (all of a create, the added
    or changed ones of an update) must name a Node in scope (AUTHORED_BINDING_OUT_OF_SCOPE): a Node this Proposal
    changes, or one the committed, unreverted `forChangeSet` changed, both as artifact_observation.change_set_targets
    reads a ChangeSet (its Node operations and the endpoints of its Edges), or a Node of `forNodes`.

    `forNodes` (a code-only fix: the file was edited to follow the current design of Nodes nobody changed) names
    live Nodes (FIX_NODE_INVALID otherwise). Those of the implementation layers give scope only to a file the host
    demonstrably wrote: an unregistered file, or a registered one whose bytes differ from its latest observation
    (FIX_FILE_UNWRITTEN when they are the observed ones). A registered file never observed gives Core no such
    proof: its `authoredFor.nodeIds` is dropped with a warning, and Balanced reviews those bindings like any
    confirmed binding. A live Node outside the implementation layers (a test that verifies a business rule nobody
    changed) gives no scope at all: its binding compiles with the warning `fix_node_reviewed` and Balanced reviews
    it like any confirmed binding (Apply's fix_scope leaves it out), so a person or, under AI decision mode, an AI
    decision approves it. A suggested binding is free, as for any basis, and no status is rewritten. Apply rebuilds
    the same scope before Balanced counts the bindings as additive.
    """
    warnings = []
    if not authored:
        return warnings
    from .artifact_observation import (OTHER_CHECKOUT, authored_scope, change_set_targets, fix_scope,  # late: it imports Apply
                                       implementation_layers, written_since_observed)
    before_edges = [query.edges[op['targetId']] for op in operations
                    if op['entity'] == 'edge' and op['targetId'] in query.edges]
    own = set(change_set_targets(final, {'operations': operations}, before_edges)[0])
    recorded = {}  # forChangeSet -> (state, Node IDs): a draft names one ChangeSet in every operation
    for op, before, after, operation in authored:
        op_id, named = op['opId'], op.get('forChangeSet')
        try:
            found = fingerprint_file(project.parent, after['path'])
        except FingerprintError as exc:
            raise CompileError(f"{op_id}: basis authored names a file the host wrote, and {after['path']} cannot be "
                               f'read in the application ({exc})', 'AUTHORED_FILE_MISSING') from exc
        scope, state = own, None
        if named is not None:
            if named not in recorded:
                recorded[named] = authored_scope(project, snapshot, query, named)
            state, nodes = recorded[named]
            if state == 'unknown':
                raise CompileError(f'{op_id}: forChangeSet names no recorded ChangeSet: {named} ({OTHER_CHECKOUT})',
                                   'UNKNOWN_CHANGESET')
            scope = own | nodes
        named_fix = list(op.get('forNodes') or ())
        invalid = [node_id for node_id in named_fix if node_id not in final.nodes]
        if invalid:
            raise CompileError(f"{op_id}: forNodes names {', '.join(invalid)}, which is no live Node",
                               'FIX_NODE_INVALID')
        fix = sorted(fix_scope(final.nodes, query.config, named_fix))
        reviewed = [node_id for node_id in named_fix if node_id not in fix]
        if reviewed:
            warnings.append(f"{op_id}: fix_node_reviewed: forNodes names {', '.join(reviewed)}, outside the "
                            f"implementation layers ({', '.join(implementation_layers(query.config))}): its bindings "
                            'are reviewed like any confirmed binding')
        kept = before['bindings'] if before is not None else []
        outside = sorted({binding['nodeId'] for binding in after['bindings']
                          if binding['status'] == 'confirmed' and binding not in kept} - scope - set(reviewed))
        fixed = [node_id for node_id in outside if node_id in fix]
        if fixed and before is not None:
            proof = written_since_observed(project, before, found['sha256'])
            if proof == 'unwritten':
                raise CompileError(f"{op_id}: forNodes binds {after['path']} as edited to follow "
                                   f"{', '.join(fixed)}, and its bytes are the ones of its latest observation: edit "
                                   'the file first, or write the binding without forNodes (it is then reviewed)',
                                   'FIX_FILE_UNWRITTEN')
            if proof == 'unobserved':
                operation['authoredFor'].pop('nodeIds', None)
                warnings.append(f"{op_id}: fix_binding_reviewed: {after['path']} is registered and was never "
                                'observed, so nothing shows it was edited; its forNodes bindings are reviewed like '
                                'any confirmed binding')
        outside = [node_id for node_id in outside if node_id not in fix]
        if outside:
            why = ('this Proposal creates or changes' if named is None else
                   f'this Proposal or {named} changes' if state == 'committed' else
                   f"this Proposal changes ({named} is {state.replace('_', ' ')}, so it gives no scope)")
            raise CompileError(f"{op_id}: an authored confirmed binding names {', '.join(outside)}, which is not a "
                               f'Node {why}; write that binding as suggested, name the committed ChangeSet that '
                               'changed the Node in forChangeSet, or (a code-only fix of a file you edited) name '
                               'the Node in forNodes', 'AUTHORED_BINDING_OUT_OF_SCOPE')
    return warnings


def suggested_only_warning(items):
    """One line for every suggested-only Node; compileInfo.suggestedOnly keeps the list."""
    if not items:
        return []
    if len(items) == 1:
        return ['1 Node is reachable only through suggested Edges; not an impact candidate until those Edges'
                ' are confirmed (compileInfo.suggestedOnly lists it)']
    return [f'{len(items)} Nodes are reachable only through suggested Edges; not impact candidates until those Edges'
            ' are confirmed (compileInfo.suggestedOnly lists them)']


# ChangeSet record statuses of a Proposal that was applied (a later rollback leaves the record and adds its own).
APPLIED_STATUSES = ('applied', 'verified', 'reverted')


def proposal_hash(proposal):
    """The ChangeSet's `proposalHash`: document_hash of the whole Proposal it was compiled from."""
    return document_hash(proposal)


def applied_record(root, proposal):
    """Refuse a Proposal whose proposalId already has a ChangeSet record (changes/<chg>.json); return None otherwise.

    The same Proposal (proposalHash) applied before: ALREADY_APPLIED (a retry has nothing to do). The same proposalId
    with other content: PROPOSAL_ID_REUSED. A record without proposalHash, or not applied, keeps COMPILE_ERROR.
    Runs before the revision checks, so a retry of an applied Proposal is never reported as STALE_REVISION.
    """
    proposal_id = proposal.get('proposalId') if isinstance(proposal, dict) else None
    if not isinstance(proposal_id, str):
        return None
    change_id = new_id('chg', proposal_id, 'changeset')
    path = Path(root) / 'changes' / f'{change_id}.json'
    if not path.exists():
        return None
    try:
        record = json.loads(path.read_bytes())
    except (OSError, ValueError):
        record = None
    stored = record.get('proposalHash') if isinstance(record, dict) else None
    if isinstance(stored, str):
        detail = {'changeSetId': change_id}
        if stored != proposal_hash(proposal):
            raise CompileError(f'proposalId {proposal_id} was already compiled into {change_id} from other content; '
                               'use a new proposalId for a new or changed Proposal', 'PROPOSAL_ID_REUSED',
                               detail=detail)
        if record.get('status') in APPLIED_STATUSES:
            raise CompileError(f'this Proposal was already applied as {change_id}: nothing to do', 'ALREADY_APPLIED',
                               detail=detail)
    raise CompileError(f'ChangeSet ID already exists: {change_id} was compiled from proposalId {proposal_id};'
                       ' use a new proposalId for a new or retried Proposal')


def applied_facts(root, change_id):
    """{transactionId, appliedAt, reverted} of an applied ChangeSet record (what `change` reports for
    ALREADY_APPLIED): its committed transaction, and whether a live rollback reverts it."""
    from .change_review import reverted_ids  # late: it reads history through modules that import this one
    from .model_store import transaction_index
    root = Path(root)
    records = {}
    for path in sorted((root / 'changes').glob('*.json')):
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and isinstance(record.get('id'), str):
            records[record['id']] = record
    committed = sorted(name for name, entry in transaction_index(root, write=False).items()
                       if entry.get('changeSetId') == change_id and entry.get('status') == 'committed')
    record = records.get(change_id) or {}
    return {'transactionId': committed[-1] if committed else None, 'appliedAt': record.get('appliedAt'),
            'reverted': change_id in reverted_ids(records) or record.get('status') == 'reverted'}


def copy_external_refs(proposal, changeset):
    """The Proposal's externalRefs (tickets or links outside Inspan) onto the ChangeSet, in their order; `inspan log
    --ref` filters by them. A proposalId of the form prop_<ticket>-<n> also makes the ChangeSet ID computable
    (new_id: uuid5 of the proposalId), so a driver retrying one ticket's Proposal gets ALREADY_APPLIED."""
    if proposal.get('externalRefs'):
        changeset['externalRefs'] = list(proposal['externalRefs'])


def compile_proposal(proposal, project, now=None, *, inventory=None, index=None):
    """Return (ChangeSet, metadata), with no disk writes."""
    with project_access(project) as root:
        return _compile_proposal(proposal, root, now, inventory=inventory, index=index)


def _repairs(proposal):
    """Whether this is a repair Proposal (any replace_*, discard_*, restore_journal_* or rekey_node operation): it
    compiles on its own path."""
    if not isinstance(proposal, dict):
        return False
    operations = proposal.get('operations') if isinstance(proposal.get('operations'), list) else []
    return any(isinstance(op, dict) and op.get('action') in REPAIR_ACTIONS for op in operations)


def _compile_repair(proposal, project, now=None):
    """A repair Proposal (replace_*, discard_*, restore_journal_*, rekey_node) as one repair ChangeSet.

    The current model may be broken, but only in the records the Proposal rewrites (the same
    start check as Apply); the repaired model must pass the full check. Operations are checked
    by the Apply Engine's own repair check, and compileInfo.repairs shows each diff against the
    broken file and the journal value (with an excerpt of bytes that do not parse).
    """
    from .repair_proposal import plan_replace  # late: it reaches the Apply Engine, which imports this module
    errors = validate_proposal(proposal)
    if errors:
        raise CompileError('invalid proposal: ' + '; '.join(errors))
    # IDs derive from proposalId + opId, so a reused proposalId regenerates old IDs.
    applied_record(project, proposal)
    if proposal['status'] != 'ready' or any(q['blocking'] for q in proposal['questions']):
        raise CompileError('blocking questions are unresolved; compile only ready proposals')
    if proposal.get('aiDecisions'):
        raise CompileError('a repair Proposal carries no question/conflict aiDecisions; approve the prepared repair '
                           'with a separate approval record', 'AI_DECISION_MISMATCH')
    plan = plan_replace(proposal, project)
    if plan['model']:
        raise CompileError('project model is invalid: ' + plan['model'])
    if plan['errors']:
        raise CompileError('invalid proposal: ' + '; '.join(plan['errors']))
    if plan['final']:
        raise CompileError('repaired model is invalid: ' + plan['final'])
    proposal_id = proposal['proposalId']
    change_id = new_id('chg', proposal_id, 'changeset')
    now = now or datetime.now(timezone.utc)
    changeset = {'schemaVersion': SCHEMA_VERSION, 'id': change_id, 'proposalHash': proposal_hash(proposal),
                 'status': 'awaiting_approval',
                 'trigger': {'entity': 'external', 'targetId': proposal_id, 'reason': proposal['summary']},
                 'operations': plan['operations'], 'impacts': plan['impacts'], 'approval': {'status': 'pending'},
                 'validation': {'status': 'unverified'},
                 'createdAt': now.isoformat(timespec='seconds').replace('+00:00', 'Z')}
    set_impacts(changeset, plan['impacts'], plan['impactHops'])
    copy_external_refs(proposal, changeset)
    validate_entity(changeset, 'changeset.schema.json')
    warnings = plan['warnings'] + suggested_only_warning(plan['suggestedOnly'])
    warnings.append('Repair: explicit approval is required (an AI may decide only under full approval scope); compare compileInfo.repairs (changes against '
                    'the broken file, journalChanges against the journal value) before approving.')
    metadata = {'temporaryIds': {}, 'warnings': warnings, 'suggestedOnly': plan['suggestedOnly'],
                'repairs': plan['repairs'], 'safety': SAFETY, 'proposalId': proposal_id}
    return changeset, metadata


def _compile_proposal(proposal, project, now=None, *, inventory=None, index=None):
    project=Path(project)
    if _repairs(proposal):
        return _compile_repair(proposal, project, now)
    # The current model first: an invalid one refuses every Proposal with the same message
    # (broken records by path, then every error), whatever the Proposal holds.
    # One snapshot read serves the check, the Proposal validation, the query, ID reservation and key reservation.
    # A proposalId with a ChangeSet record first (applied_record): the retry of an applied Proposal is
    # ALREADY_APPLIED, never the STALE_REVISION its own apply caused. IDs derive from proposalId + opId.
    applied_record(project, proposal)
    snapshot=read_snapshot(project)
    checked=check_snapshot(snapshot)
    if checked.errors:
        raise CompileError('project model is invalid: ' + invalid_model_message(checked.errors, checked.broken))
    errors=validate_proposal(proposal,project,snapshot=snapshot,partition=checked,scan_checks=False)
    if errors:
        stale = stale_revisions(errors)
        if stale and len(stale) == len(errors):  # only a rebase is needed
            raise stale_error('stale revision: the model changed after the Proposal was written; read '
                              + ', '.join(item['targetId'] for item in stale) + ' again and rebase: ' + '; '.join(errors), stale)
        raise CompileError('invalid proposal: '+ '; '.join(errors))
    if proposal['status']!='ready' or any(q['blocking'] for q in proposal['questions']):
        raise CompileError('blocking questions are unresolved; compile only ready proposals')
    if proposal.get('structuralSuggestions'):
        raise CompileError('split/merge structural suggestions require a separate complete restructuring Proposal')
    q=ModelQuery.from_snapshot(snapshot, checked)
    from .ai_decisions import effective_decider
    from . import skeleton
    decider = effective_decider(project, snapshot)
    findings = skeleton.proposal_findings(proposal, q.nodes, decider=decider, inventory=inventory, index=index,
                                          app_root=project.parent, config=q.config, artifacts=q.artifacts)
    if findings.errors:
        raise CompileError('; '.join(f.text() for f in findings.errors), findings.errors[0].code or 'COMPILE_ERROR')
    proposal_id=proposal['proposalId']
    change_id=new_id('chg',proposal_id,'changeset')
    operations=[];warnings=[f.text() for f in findings.warnings]
    if index is not None:
        from .validate_proposal import verbatim_warnings
        warnings.extend(verbatim_warnings(proposal, index))
    temp_ids={}; allocated=reserved_node_ids(project, snapshot=snapshot)|set(q.edges)|set(q.views)|set(q.artifacts)|set(q.trash)
    # Trashed keys stay reserved so restore and deletion rollback keep working; keyAliases are never issued again.
    taken_keys=reserved_node_keys(project, snapshot=snapshot)
    live_keys={n['key'] for n in q.nodes.values()}
    proposed_nodes=deepcopy(q.nodes)
    proposed_config=deepcopy(q.config)
    removed=set()
    touched=set(); seeds=[]; edge_changed_sources=set(); analysis=ImpactAnalysis()
    op_by_id={op['opId']:op for op in proposal['operations']}
    conflict_writes=[]  # (opId, Node before or None, Node after, changed paths): checked against the final live Nodes
    if not proposal['operations']:
        raise CompileError('empty proposals cannot be compiled into ChangeSets')

    def add_operation(op):
        if any(existing['id'] == op['id'] or (existing['entity'], existing['targetId']) == (op['entity'], op['targetId'])
               for existing in operations):
            raise CompileError('duplicate operation ID or target')
        operations.append(op)

    def allocate(kind, op_id):
        new=new_id(kind,proposal_id,op_id)
        if new in allocated:
            raise CompileError(f'allocated id already exists: {new} (proposalId {proposal_id} with opId {op_id}'
                               ' regenerates an ID that is already live, planned or retired; use a new proposalId)')
        allocated.add(new)
        return new

    for op in proposal['operations']:
        if op['action'] != 'restore_node':
            continue
        entry = q.get_trash(op['trashId'])
        if entry['revision'] != op['expectedRevision']:
            raise stale_error('stale trash revision', [{'opId': op['opId'], 'targetId': op['trashId']}])
        node = restored_node(entry)
        if node['id'] in q.nodes:
            raise CompileError(f'restored Node ID or key is occupied: {node["id"]} is a live Node')
        if node['key'] in live_keys:
            # Typically two merged branches each issued this key. A trashed Node returns only under its own key.
            holder = next((n['id'] for n in q.nodes.values() if n['key'] == node['key']), 'a Node this Proposal restores')
            raise CompileError(f'restored Node ID or key is occupied: key {node["key"]} of {entry["id"]} is held by live '
                               f'Node {holder}, and a trashed Node returns only under its own key, so this restore stays '
                               f'blocked while {holder} holds it. To bring the content back under a new key, read it '
                               f'(inspan trash {entry["id"]}) and create a Node from it with create_node.')
        live_keys.add(node['key']); taken_keys.add(node['key'])
        proposed_nodes[node['id']] = node
        touched.add(node['id'])
        add_operation({'id': op['opId'], 'entity': 'node', 'action': 'restore',
                       'targetId': node['id'], 'sourceTrashId': entry['id'], 'data': node, **op_trail(op)})
        add_operation({'id': new_id('op', proposal['proposalId'], op['opId'] + ':trash'),
                       'entity': 'trash', 'action': 'delete', 'targetId': entry['id'],
                       'expectedRevision': entry['revision'], 'beforeHash': digest(entry), **source_refs(op)})

    for op in proposal['operations']:
        if op['action'] != 'update_config':
            continue
        after = config_patch(q.config, op['changes'])
        after['revision'] = q.config['revision'] + 1
        validate_entity(after, 'config.schema.json')
        proposed_config = after
        add_operation({
            'id': op['opId'], 'entity': 'config', 'action': 'update', 'targetId': 'project',
            'expectedRevision': q.config['revision'], 'beforeHash': digest(q.config),
            'patch': deepcopy(op['changes']),
        })

    # Create first so proposed temp IDs resolve regardless of source ordering.
    for op in proposal['operations']:
        if op['action']!='create_node':continue
        nid=allocate('n',op['opId'])
        temp_ids[op['tempId']]=nid
        value={'schemaVersion':SCHEMA_VERSION,'id':nid,'key':issue_key(op['node']['layer'],nid,taken_keys,key_scheme(proposed_config)),
               'layer':op['node']['layer'],'type':op['node']['type'],'title':op['node']['title'],
               'revision':1,'lifecycle':'draft','content':deepcopy(op['node']['content'])}
        if 'summary' in op['node']:value['summary']=op['node']['summary']
        if op['opId'] in findings.slots:
            value['content']['x-slot'] = findings.slots[op['opId']]
        validate_entity(value,'node.schema.json')
        check_scope(op['opId'], None, value)
        conflict_writes.append((op['opId'], None, value, None))
        proposed_nodes[nid]=value;touched.add(nid)
        add_operation({'id':op['opId'],'entity':'node','action':'create','targetId':nid,'data':value,**op_trail(op)})

    for op in proposal['operations']:
        if op['action']!='update_node':continue
        current=q.get_node(op['nodeId'])
        if current['revision']!=op['expectedRevision']:
            raise stale_error(f'stale revision {op["nodeId"]}', [{'opId': op['opId'], 'targetId': op['nodeId']}])
        after=revise_node(current, json_patch(current,op['changes']))
        validate_entity(after,'node.schema.json')
        check_scope(op['opId'], current, after)
        conflict_writes.append((op['opId'], current, after, changed_patch_paths(current, op['changes'])))
        proposed_nodes[after['id']]=after;touched.add(after['id'])
        paths = None if after['lifecycle'] != current['lifecycle'] else changed_patch_paths(current, op['changes'])
        paths = analysis.node_change(after['id'], 'lifecycle' if paths is None else 'content', paths)
        if paths is not False:  # an edit of /content/x-* annotation keys only propagates nothing
            seeds.append((after['id'], paths))
        add_operation({'id':op['opId'],'entity':'node','action':'update',
                       'targetId':current['id'],'expectedRevision':current['revision'],
                       'beforeHash':digest(current),'patch':deepcopy(op['changes']),**op_trail(op)})

    for op in proposal['operations']:
        if op['action'] != 'transition_node':
            continue
        current = q.get_node(op['nodeId'])
        after = transition_node(current, op['fromLifecycle'], op['toLifecycle'])
        validate_entity(after, 'node.schema.json')
        proposed_nodes[after['id']] = after
        touched.add(after['id'])
        # Lifecycle governs the whole design's availability, not one content path.
        seeds.append((after['id'], analysis.node_change(after['id'], 'lifecycle')))
        add_operation({
            'id': op['opId'], 'entity': 'node', 'action': 'transition',
            'targetId': current['id'], 'expectedRevision': current['revision'],
            'beforeHash': digest(current),
            'transition': {'from': op['fromLifecycle'], 'to': op['toLifecycle']}, **op_trail(op),
        })

    for op in proposal['operations']:
        if op['action'] != 'delete_node':
            continue
        node = q.get_node(op['nodeId'])
        if node['revision'] != op['expectedRevision']:
            raise stale_error('stale Node deletion revision', [{'opId': op['opId'], 'targetId': op['nodeId']}])
        trash_id = new_id('t', proposal['proposalId'], op['opId'])
        entry = {'schemaVersion': SCHEMA_VERSION, 'id': trash_id, 'revision': 1,
                 'node': deepcopy(node), 'deletedBy': new_id('chg', proposal['proposalId'], 'changeset')}
        proposed_nodes.pop(node['id'])
        touched.add(node['id'])
        seeds.append((node['id'], analysis.node_change(node['id'], 'delete')))
        add_operation({'id': op['opId'], 'entity': 'node', 'action': 'delete', 'targetId': node['id'],
                       'expectedRevision': node['revision'], 'beforeHash': digest(node), **op_trail(op)})
        add_operation({'id': new_id('op', proposal['proposalId'], op['opId'] + ':trash'),
                       'entity': 'trash', 'action': 'create', 'targetId': trash_id, 'data': entry, **source_refs(op)})

    check_conflicts(conflict_writes, proposed_nodes, warnings, decider)
    check_not_in_code(conflict_writes, proposed_nodes)
    from .draft_hold import check_holds, DraftHoldError
    try:
        check_holds(conflict_writes, proposed_nodes, operations, change_id, project)
    except DraftHoldError as exc:
        raise CompileError(str(exc), exc.code) from exc
    check_inferred(proposal, conflict_writes, proposed_nodes, decider, warnings)
    written_ids = {nid for nid in q.nodes.keys() | proposed_nodes.keys()
                   if skeleton._xs(q.nodes.get(nid)) != skeleton._xs(proposed_nodes.get(nid))}
    if written_ids:
        errors = skeleton.write_errors(q.nodes, proposed_nodes, written_ids, config=proposed_config, inventory=inventory)
        if errors:
            raise CompileError('; '.join(errors), 'SKELETON_INVALID')
        sk = skeleton.read_skeleton(proposed_nodes)
        if sk is not None and inventory is not None:
            errors = skeleton.coverage_errors(sk, inventory)
            if errors:
                raise CompileError('; '.join(errors), 'SKELETON_UNCOVERED')
    check_ai_decisions(proposal, conflict_writes, decider)
    check_kept_questions(proposal, conflict_writes, decider, warnings)

    for op in proposal['operations']:
        if op['action']!='unlink_nodes':continue
        e=q.edges[op['edgeId']]
        if e['id'] in removed:raise CompileError(f'duplicate unlink: {e["id"]}')
        removed.add(e['id'])
        # Removing a non-propagating relation (suggested, rejected or related_to)
        # changes no dependency ground, so it creates no review candidate.
        for source in analysis.relation_change('delete', e, None):
            seeds.append((source,None));edge_changed_sources.add(source)
        add_operation({'id':op['opId'],'entity':'edge','action':'delete','targetId':e['id'],
                       'expectedRevision':e['revision'],'beforeHash':digest(e),**source_refs(op)})

    proposed_edges = {eid: deepcopy(e) for eid, e in q.edges.items() if eid not in removed}
    for op in proposal['operations']:
        if op['action'] != 'update_edge':
            continue
        before = q.edges[op['edgeId']]
        patches = deepcopy(op['changes'])
        for item in patches:
            if item['path'] in ('/from', '/to') and item['op'] != 'remove':
                item['value'] = temp_ids.get(item['value'], item['value'])
        after = edge_patch(before, patches)
        after['revision'] = before['revision'] + 1
        validate_entity(after, 'edge.schema.json')
        proposed_edges[after['id']] = after
        # Only a change that keeps or makes a propagating (confirmed, not related_to) version seeds its source(s).
        for source in analysis.relation_change('update', before, after):
            seeds.append((source, None))
            edge_changed_sources.add(source)
        add_operation({
            'id': op['opId'], 'entity': 'edge', 'action': 'update', 'targetId': before['id'],
            'expectedRevision': before['revision'], 'beforeHash': digest(before), 'patch': patches,
            **source_refs(op),
        })

    final_edges = list(proposed_edges.values())
    dangling = reference_errors(proposal, proposed_nodes.__contains__, [('Edge', edge) for edge in final_edges],
                                {op['edgeId']: op['opId'] for op in proposal['operations'] if op['action'] == 'update_edge'})
    if dangling:
        raise CompileError('; '.join(dangling))
    for edge in final_edges:
        if edge['from'] == edge['to']:
            raise CompileError('self relationship prohibited')
    keys={edge_key(e) for e in final_edges}
    if len(keys) != len(final_edges):
        raise CompileError('duplicate logical edge in final graph')
    for op in proposal['operations']:
        if op['action']!='link_nodes':continue
        frm=temp_ids.get(op['from'],op['from']);to=temp_ids.get(op['to'],op['to'])
        if frm not in proposed_nodes or to not in proposed_nodes:
            raise CompileError(f'{op["opId"]}: dangling proposed link')
        if frm==to:raise CompileError('self relationship prohibited')
        edge_id=allocate('e',op['opId'])
        edge={'schemaVersion':SCHEMA_VERSION,'id':edge_id,'revision':1,'from':frm,'to':to,
              'type':op['type'],'status':'suggested' if op['basis']=='inferred' else 'confirmed',
              'origin':{'inferred':'ai','user_explicit':'human','source_explicit':'import'}[op['basis']],
              'reason':op['reason']}
        validate_entity(edge,'edge.schema.json')
        key=edge_key(edge)
        if key in keys:
            existing=next(e for e in final_edges if edge_key(e)==key)
            raise CompileError(f'{op["opId"]}: duplicate logical edge {key} of {existing["id"]} (status {existing["status"]});'
                               ' a rejected relation is re-enabled with update_edge /status, not a new link')
        keys.add(key);final_edges.append(edge)
        # A suggested or related_to link is no dependency ground: it seeds nothing (as unlink_nodes of one).
        for source in analysis.relation_change('create', None, edge):
            seeds.append((source,None));edge_changed_sources.add(source)
        add_operation({'id':op['opId'],'entity':'edge','action':'create','targetId':edge_id,
                       'data':edge,**source_refs(op)})

    if any(e['from'] not in proposed_nodes or e['to'] not in proposed_nodes for e in final_edges):
        raise CompileError('Node deletion leaves an Edge reference; explicitly reassign or remove every reference')
    # The final graph decides: a Proposal that breaks a pre-existing cycle compiles,
    # one that leaves or adds a cycle does not.
    cycle=cycle_path(final_edges)
    if cycle:raise cycle_error(cycle, final_edges, q.edges.values())
    # Views reference Nodes, not other Views. Only the Node allocations resolve references.
    node_temp_ids = dict(temp_ids)
    proposed_views = deepcopy(q.views)
    for op in proposal['operations']:
        action = op['action']
        if action == 'create_view':
            view_id = allocate('v', op['opId'])
            temp_ids[op['tempId']] = view_id
            value = resolve_view_references(op['view'], node_temp_ids)
            value.update(schemaVersion=SCHEMA_VERSION, id=view_id, revision=1)
            operation = {'id': op['opId'], 'entity': 'view', 'action': 'create',
                         'targetId': view_id, 'data': value}
        elif action in ('update_view', 'delete_view'):
            before = q.get_view(op['viewId'])
            operation = {'id': op['opId'], 'entity': 'view',
                         'action': 'update' if action == 'update_view' else 'delete',
                         'targetId': before['id'], 'expectedRevision': before['revision'],
                         'beforeHash': digest(before)}
            value = None
            if action == 'update_view':
                patches = resolve_view_patches(op['changes'], node_temp_ids)
                value = view_patch(before, patches)
                value['revision'] = before['revision'] + 1
                operation['patch'] = patches
        else:
            continue
        if value is not None:
            validate_entity(value, 'view.schema.json')
            if not referenced_nodes(value) <= proposed_nodes.keys():
                raise CompileError(f'{op["opId"]}: {value["id"]}: view references missing node')
            proposed_views[value['id']] = value
        else:
            proposed_views.pop(operation['targetId'])
        add_operation(operation)
    dangling = reference_errors(proposal, proposed_nodes.__contains__, [('View', view) for view in proposed_views.values()], {})
    if dangling:
        raise CompileError('; '.join(dangling))
    proposed_artifacts = deepcopy(q.artifacts)
    artifact_writers = {}
    authored = []  # (Proposal operation, Artifact before or None, Artifact after) of each basis authored operation
    for op in proposal['operations']:
        action = op['action']
        before = None
        if action == 'create_artifact':
            target = allocate('a', op['opId'])
            temp_ids[op['tempId']] = target
            try:
                value = resolve_units(resolve_artifact(op['artifact'], node_temp_ids),
                                      lambda temp, op_id=op['opId']: unit_id(proposal_id, op_id, temp))
            except ValueError as exc:
                raise CompileError(f"{op['opId']}: {exc}") from exc
            value.update(schemaVersion=SCHEMA_VERSION, id=target, revision=1)
            if op['basis'] == 'inferred':
                kept = [binding for binding in value['bindings'] if binding['status'] == 'confirmed']
                for binding in kept:
                    binding['status'] = 'suggested'
                if kept:
                    warnings.append(downgrade_warning(op, len(kept)))
            if op['basis'] == 'authored' and not value['bindings']:
                warnings.append(unbound_authored_warning(op, value['path']))
            operation = {'id': op['opId'], 'entity': 'artifact', 'action': 'create',
                         'targetId': target, 'data': value, **op_trail(op)}
        elif action in ('update_artifact', 'delete_artifact'):
            before = q.get_artifact(op['artifactId'])
            target = before['id']
            operation = {'id': op['opId'], 'entity': 'artifact',
                         'action': 'update' if action == 'update_artifact' else 'delete',
                         'targetId': target, 'expectedRevision': before['revision'],
                         'beforeHash': digest(before), **op_trail(op)}
            value = None
            if action == 'update_artifact':
                try:
                    patches = resolve_units(resolve_artifact(op['changes'], node_temp_ids, patches=True),
                                            lambda temp, op_id=op['opId']: unit_id(proposal_id, op_id, temp),
                                            patches=True)
                except ValueError as exc:
                    raise CompileError(f"{op['opId']}: {exc}") from exc
                value = artifact_patch(before, patches)
                if op['basis'] == 'inferred':
                    # As for a create: an inferred operation confirms nothing.
                    kept = unconfirm_inferred(before, value, restructured_nodes(proposal, temp_ids, operations))
                    if kept:
                        patches = patches + kept
                        warnings.append(downgrade_warning(op, len(kept), nothing_left=value == before))
                value['revision'] = before['revision'] + 1
                operation['patch'] = patches
        else:
            continue
        if value is None:
            proposed_artifacts.pop(target)
        else:
            validate_entity(value, 'artifact.schema.json')
            proposed_artifacts[target] = value
            artifact_writers[target] = op['opId']
            if op['basis'] == 'authored':
                # null: the scope is this ChangeSet's own Nodes. Apply checks either scope again from history.
                operation['authoredFor'] = {'changeSetId': op.get('forChangeSet'),
                                            **({'nodeIds': list(op['forNodes'])} if op.get('forNodes') else {})}
                authored.append((op, before, value, operation))
        add_operation(operation)
    # The final registry, with each error named by the operation that causes it.
    errors = (duplicate_path_errors(proposed_artifacts.values(), artifact_writers) +
              reference_errors(proposal, proposed_nodes.__contains__,
                               [('Artifact', artifact) for artifact in proposed_artifacts.values()], artifact_writers))
    if errors:
        raise CompileError('; '.join(errors))
    generated_errors = generated_doc_errors(proposed_artifacts, proposed_views, artifact_writers)
    if generated_errors:
        raise CompileError('; '.join(generated_errors), code='GENERATED_DOC_INVALID')
    try:
        check_artifacts(proposed_artifacts.values(), proposed_nodes)
    except ValueError as exc:
        writer = artifact_writers.get(str(exc).split(':', 1)[0])
        raise CompileError(f'{writer}: {exc}' if writer else str(exc)) from exc
    warnings.extend(check_authored(project, snapshot, q,
                                   SimpleNamespace(nodes=proposed_nodes, edges={e['id']: e for e in final_edges},
                                                   artifacts=proposed_artifacts), operations, authored))
    # Config and Nodes form ONE final model, regardless of Proposal operation order.
    # Do not reject an intermediate Node with an old content policy during migration.
    try:
        content_validator = ContentValidator(proposed_config)
        unverified = {}
        for node in proposed_nodes.values():
            # A Node this Proposal writes (or creates) must hold every x-important entry it adds or edits.
            _, errors, unverified[node['id']] = content_validator.validate(node, q.nodes.get(node['id']))
            if errors:
                marked = [error for error in errors if error.startswith(IMPORTANT_CODE + ':')]
                raise CompileError('; '.join(marked or errors), code=IMPORTANT_CODE if marked else 'COMPILE_ERROR')
    except ContentValidationError as exc:
        raise CompileError(str(exc)) from exc
    # Same scope as validate-proposal: transitions and Edge-only touches leave content as it was.
    written = {op['targetId'] for op in operations
               if op['entity'] == 'node' and op['action'] in ('create', 'update', 'restore')}
    warnings.extend(scope_unverified(unverified, written,
                                     any(op['entity'] == 'config' for op in operations)))
    warnings.extend(summary_warnings(proposal))  # the same advice validate-proposal gives
    warnings.extend(binding_semantic_warnings(proposal, q.nodes, q.edges, q.artifacts)[0])  # and the same binding advice
    # One oversized document would be copied into every later journal and read by
    # every command. Only Nodes this Proposal writes are measured.
    limit=max_node_bytes(proposed_config)
    for nid in sorted(touched):
        if nid in proposed_nodes and len(encode_json(proposed_nodes[nid]))>limit:
            raise CompileError(f'{nid}: Node document is {len(encode_json(proposed_nodes[nid]))} bytes;'
                               f' validation.maxNodeBytes allows {limit}')
    # Edge seeds include dependents of the modified edge source; a newly created Node is already touched.
    impacts, hops = compute_impacts(q, seeds, final_edges, touched, edge_changed_sources | analysis.direct,
                                   analysis)
    # Large batches can reach 100+ such Nodes; list them as data and keep one warning line.
    suggested_only=suggested_candidates(q,seeds,final_edges,touched,impacts)
    warnings.extend(suggested_only_warning(suggested_only))
    primary=next((op for op in operations if op['entity']=='node' and op['action'] in ('update', 'transition')),None)
    if primary is None:
        primary = next((op for op in operations if op['entity'] == 'edge' and op['action'] == 'update'), None)
    if primary is None:
        primary = next((op for op in operations if op['entity'] == 'view' and op['action'] != 'create'), None)
    if primary is None:
        primary = next((op for op in operations if op['entity'] == 'config'), None)
    if primary is None:
        primary = next((op for op in operations if op['entity'] == 'artifact' and op['action'] != 'create'), None)
    trigger={'entity':primary['entity'],'targetId':primary['targetId'],'reason':proposal['summary']} if primary else {
        'entity':'external','targetId':proposal['proposalId'],'reason':proposal['summary']}
    now = now or datetime.now(timezone.utc)
    changeset={'schemaVersion':SCHEMA_VERSION,'id':change_id,'proposalHash':proposal_hash(proposal),
               'status':'awaiting_approval','trigger':trigger,'operations':operations,
               'impacts':impacts,'approval':{'status':'pending'},
               'validation':{'status':'unverified'},
               'createdAt':now.isoformat(timespec='seconds').replace('+00:00','Z')}
    set_impacts(changeset, impacts, hops)
    copy_external_refs(proposal, changeset)
    if proposal.get('aiDecisions'):
        changeset['aiDecisions'] = deepcopy(proposal['aiDecisions'])
    if 'restructuring' in proposal:
        try:
            structure = resolve_restructuring(proposal['restructuring'], temp_ids, operations)
            final = SimpleNamespace(nodes=proposed_nodes, edges={e['id']: e for e in final_edges},
                                    views=proposed_views, artifacts=proposed_artifacts)
            validate_restructuring(structure, q, final, operations)
            changeset['restructuring'] = structure
        except RestructuringError as exc:
            raise CompileError(str(exc)) from exc
    # Early signal of the important_change risk Apply raises: each x-important entry this Proposal breaks; and the
    # advisory hints of an explicit operation whose reason says keep/important while it marks nothing, and of an entry
    # that marks a whole free text.
    warnings.extend(important_warnings(q.nodes, proposed_nodes, operations, changeset.get('restructuring')))
    warnings.extend(unmarked_warnings(proposal['operations'], q.nodes))
    warnings.extend(broad_warnings(proposal['operations'], q.nodes))
    validate_entity(changeset,'changeset.schema.json')
    metadata={'temporaryIds':temp_ids,'warnings':warnings,'suggestedOnly':suggested_only,
              'safety': SAFETY, 'proposalId':proposal['proposalId'],
              'impactAnalysis': analysis.report(changeset['impacts'])}
    return changeset, metadata


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('proposal',type=Path)
    parser.add_argument('--project',type=Path,required=True,help='path to existing .inspan')
    parser.add_argument('--out',type=Path,help='write a plan outside .inspan (otherwise print stdout)')
    args=parser.parse_args()
    try:
        changes, meta=compile_proposal(load(args.proposal),args.project)
        output=json.dumps({'changeSet':changes,'compileInfo':meta},indent=2,ensure_ascii=False)+'\n'
        if args.out:
            if args.project.resolve() in args.out.resolve().parents:
                raise CompileError('refusing to write output inside canonical .inspan directory')
            if args.out.exists():raise CompileError('refusing to overwrite existing output')
            args.out.parent.mkdir(parents=True,exist_ok=True)
            args.out.write_text(output,encoding='utf-8')
            print(f'Compiled UNAPPLIED plan: {args.out}')
        else:print(output,end='')
    except (CompileError,KeyError,ValueError) as exc:
        print(f'COMPILE FAILED: {exc}',file=sys.stderr)
        raise SystemExit(2)


if __name__=='__main__':main()
