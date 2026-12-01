#!/usr/bin/env python3
"""Read-only shape + selected model-context checks for AI Modeling Proposals.

Intentionally does NOT compile or apply changes to a project.
"""
import argparse
from pathlib import Path
import re
import unicodedata
from jsonschema.exceptions import best_match
from .model_store import project_access, decode_json, read_snapshot
from .resources import SCHEMA_VERSION, bundled_validator
from .node_lifecycle import check_transition, LifecycleError
from .view_model import proposal_view_references
from .artifact_model import proposal_artifact_references, resolve_units
from .content_validation import ContentValidator, ContentValidationError
from .validate import partition_snapshot
from .schema_messages import describe
from .proposal_questions import unkept_questions, unkept_question_messages

# Route 2 of the repair plan: rewrite a broken record by its path, and remove a duplicate-id copy or restore a
# broken Artifact or trash entry's journaled version (route 1, so one Proposal carries it with rewrites).
# A repair Proposal holds only these operations (proposal.schema.json, the repair form).
REPLACE_ACTIONS = {'replace_node': 'node', 'replace_edge': 'edge', 'replace_view': 'view'}
DISCARD_ACTIONS = {'discard_node': 'node', 'discard_edge': 'edge', 'discard_view': 'view'}
RESTORE_JOURNAL_ACTIONS = {'restore_journal_artifact': 'artifact', 'restore_journal_trash': 'trash'}
# A broken config.json is rewritten (or, unchanged from the journal, restored) by replace_config.
CONFIG_ACTIONS = {'replace_config': 'config'}
# A later-created holder of a journaled key clash gets a new key (its old one becomes a keyAlias).
REKEY_ACTIONS = {'rekey_node': 'node'}
REPAIR_ACTIONS = {**REPLACE_ACTIONS, **DISCARD_ACTIONS, **RESTORE_JOURNAL_ACTIONS, **CONFIG_ACTIONS,
                  **REKEY_ACTIONS}  # one per file


def read(path):
    return decode_json(Path(path).read_bytes())


def validate_proposal(data, project=None, *, snapshot=None, partition=None, inventory=None, index=None, scan_checks=True):
    """Return the error list; check_proposal also returns warnings."""
    return check_proposal(data, project, snapshot=snapshot, partition=partition,
                          inventory=inventory, index=index, scan_checks=scan_checks)['errors']


def check_proposal(data, project=None, *, snapshot=None, partition=None, inventory=None, index=None, scan_checks=True):
    """Return {status, scope, errors, warnings} without compiling or changing the project.

    With a project, Node content is checked by the same ContentValidator compile uses,
    so a passed report never fails compile on a registered content schema. A caller that
    already read the project (compile) passes its `snapshot` and that snapshot's `partition`.
    """
    findings = None
    query = None
    decider = 'person'
    if project is None:
        errors, warnings = _validate_proposal(data)
        if not errors:
            extra, advice = _estimate_checks(data, {}, decider, strict=scan_checks)
            errors.extend(extra)
            warnings.extend(advice)
            if scan_checks and inventory is not None:
                from .scan_refs import evidence_findings
                findings = evidence_findings(data, inventory=inventory, index=index, strict=False)
    else:
        with project_access(project, mode='read') as root:
            snapshot = read_snapshot(root) if snapshot is None else snapshot
            errors, warnings = _validate_proposal(data, root, snapshot, partition)
            if not errors and not any(op['action'] in REPAIR_ACTIONS for op in data['operations']):
                from .query import ModelQuery
                from .ai_decisions import effective_decider
                from .skeleton import proposal_findings
                query = ModelQuery.from_snapshot(snapshot, partition)
                decider = effective_decider(root, snapshot)
                extra, advice = _estimate_checks(data, query.nodes, decider, strict=scan_checks)
                errors.extend(extra)
                warnings.extend(advice)
                if scan_checks:
                    findings = proposal_findings(data, query.nodes, decider=decider, inventory=inventory,
                                                  index=index, app_root=root.parent, config=query.config,
                                                  artifacts=query.artifacts)
    if findings is not None:
        errors.extend(f.text() for f in findings.errors)
        warnings.extend(f.text() for f in findings.warnings)
    if inventory is not None and findings is None:
        warnings.extend(inventory_root_warnings(inventory, project))
    warnings = warnings + summary_warnings(data)
    if index is not None:
        warnings.extend(verbatim_warnings(data, index))
    result = {'status': 'failed' if errors else 'passed', 'scope': 'proposal', 'errors': errors, 'warnings': warnings}
    if isinstance(data, dict) and isinstance(data.get('operations'), list):
        # Binding semantics are checked against the project's Nodes: without one (or after an error) they were not.
        artifact_ops = sum(isinstance(op, dict) and op.get('action') in ('create_artifact', 'update_artifact')
                           for op in data['operations'])
        result['checks'] = proposal_checks(data, artifact_ops if project is not None and not errors else None)
        if inventory is not None:
            from .skeleton import read_skeleton
            all_findings = (findings.errors + findings.warnings) if findings is not None else []
            has_skeleton = query is not None and read_skeleton(query.nodes) is not None
            result['checks']['scan'] = {'skeleton': has_skeleton, 'strict': has_skeleton or decider == 'ai',
                                      'staleFiles': sum(f.code == 'SCAN_REF_STALE' for f in all_findings),
                                      'explicitUnsupported': sum(f.code == 'EXPLICIT_UNSUPPORTED' for f in all_findings)}
    stale = stale_revisions(errors)
    if stale:
        result['staleRevisions'] = stale
    return result


def _estimate_checks(data, nodes, decider, *, strict=True):
    """Preview named compile refusals without replacing their specific error codes."""
    from copy import deepcopy
    from .proposal_compiler import CompileError, json_patch, new_id, changed_patch_paths, check_inferred, check_conflicts
    from .inferred_record import write_errors, write_warnings, standing
    from .node_lifecycle import revise_node, transition_node
    from .draft_hold import write_errors as hold_errors
    errors, warnings, writes = [], [], []
    final = deepcopy(nodes)
    for op in data['operations']:
        action = op['action']
        before = nodes.get(op.get('nodeId'))
        if action == 'create_node':
            after = dict(deepcopy(op['node']), id=new_id('n', data['proposalId'], op['opId']), lifecycle='draft')
            paths = None
        elif action == 'update_node' and before is not None:
            after = revise_node(before, json_patch(before, op['changes']))
            paths = changed_patch_paths(before, op['changes'])
        else:
            if action == 'transition_node' and before is not None:
                final[before['id']] = transition_node(before, op['fromLifecycle'], op['toLifecycle'])
            elif action == 'delete_node':
                final.pop(op['nodeId'], None)
            continue
        final[after['id']] = after
        writes.append((op['opId'], before, after, paths))
        errors.extend(f'{op["opId"]}: {line}' for line in write_errors(before, after))
        warnings.extend(f'{op["opId"]}: {line}' for line in write_warnings(before, after))
    for op_id, before, after, _ in writes:
        warnings.extend(f'{op_id}: {code}: {message} (compile refuses this)' for code, message in
                        hold_errors(before, after, estimate=standing(after) == 'estimate', nodes=final))
    if not errors:
        for checker, args in ((check_inferred, (data, writes, final, decider, [])),
                              (check_conflicts, (writes, final, [], decider))):
            try:
                checker(*args)
            except CompileError as exc:
                if exc.code == 'COMPILE_ERROR' or strict and exc.code == 'OPEN_CONFLICT_REMOVED':
                    errors.append(str(exc))
                else:
                    warnings.append(f'{exc.code}: {exc} (compile refuses this)')
        missing = unkept_questions(data, [after for _, _, after, _ in writes])
        messages = unkept_question_messages(data, missing)
        if strict and decider == 'ai':
            errors.extend(messages)
        else:
            warnings.extend(message + (' (compile refuses this)' if decider == 'ai' else '') for message in messages)
    return errors, warnings


def inventory_root_warnings(inventory, project):
    """[warning] when a scan inventory was taken in another folder than the project's application root.

    `validate-proposal --inventory` checks `scan:<id>` citations and `create_artifact` paths against the inventory,
    which proves something only for an inventory of this application. A different root is a warning, not an error:
    a moved or freshly cloned project has a new absolute path while the inventory is still right.
    """
    root = inventory.get('root') if isinstance(inventory, dict) else None
    if not isinstance(root, str) or project is None:
        return []
    from .project import MODEL_DIR
    store = Path(project).expanduser().absolute().resolve()
    app = store.parent if store.name == MODEL_DIR else store
    if Path(root).expanduser().absolute().resolve() == app:
        return []
    return [f'the inventory was taken in {root}, not in the project folder {app}; its scan:<id> and create_artifact '
            f'path checks hold only for an inventory of this application (inspan scan inventory {app} --out <file> '
            'when the project moved or this is another application)']


# What a Node shows first: `summary` is its overview, `content` the structured detail (the GUI opens the summary and
# folds the detail). Both checks below are advice: they warn and never refuse a Proposal.
SUMMARY_MAX_CHARS = 300
# A string a Proposal writes into a Node that repeats a cited section nearly word for word (character n-gram
# containment). Worked examples, parameter values, appliesTo globs and rule checks are copied on purpose; x-* keys are
# annotations.
# Length is display width: a wide character (Hangul, CJK) counts two, so a pasted Korean sentence of ~40 letters counts.
VERBATIM_MIN_CHARS = 80
VERBATIM_SHARE = 0.8
VERBATIM_GRAM = 8
VERBATIM_EXEMPT_KEYS = frozenset({'examples', 'parameters', 'appliesTo', 'checks'})
# Per check, a large batch lists this many lines and counts the rest in one more line.
ADVICE_LINES = 20


def _capped(lines, what):
    if len(lines) <= ADVICE_LINES:
        return lines
    return lines[:ADVICE_LINES] + [f'{len(lines) - ADVICE_LINES} more {what}; fix the ones above and validate again']


def _width(text):
    return sum(2 if unicodedata.east_asian_width(char) in ('W', 'F') else 1 for char in text)


def _plain(text):
    return ' '.join(text.split()).casefold()


def _summary_shape(op_id, target, summary, title, description):
    found = []
    if len(summary) > SUMMARY_MAX_CHARS:
        found.append(f'{op_id}: {target} summary is {len(summary)} characters; keep it to one or two sentences '
                     f'(at most {SUMMARY_MAX_CHARS}) and move the detail into content')
    for name, other in (('title', title), ('content.description', description)):
        if isinstance(other, str) and _plain(summary) == _plain(other):
            found.append(f'{op_id}: {target} summary repeats its {name}; say in one or two sentences what the Node decides')
    return found


def summary_warnings(proposal):
    """Warnings on the Node summaries a Proposal writes; validate-proposal and compile report the same list.

    A create_node without a summary, a summary longer than SUMMARY_MAX_CHARS, or one that only repeats the title or
    content.description. An update_node is checked when it sets /summary (against a /title or description it sets too).
    Over ADVICE_LINES lines, the rest collapse into one count line.
    A repair Proposal is not checked: replace_node restores a stored record as it was.
    """
    operations = proposal.get('operations') if isinstance(proposal, dict) else None
    warnings = []
    for op in operations if isinstance(operations, list) else []:
        if not isinstance(op, dict):
            continue
        op_id, action = op.get('opId', '?'), op.get('action')
        if action == 'create_node' and isinstance(op.get('node'), dict):
            node, target = op['node'], op.get('tempId', '?')
            summary = node.get('summary')
            if not isinstance(summary, str) or not summary.strip():
                warnings.append(f"{op_id}: {target} has no summary; add one or two sentences in the user's language that "
                                'say what the Node decides (the summary is shown first, content as its detail)')
                continue
            content = node.get('content')
            warnings += _summary_shape(op_id, target, summary, node.get('title'),
                                       content.get('description') if isinstance(content, dict) else None)
        elif action == 'update_node' and isinstance(op.get('changes'), list):
            values = {item.get('path'): item.get('value') for item in op['changes']
                      if isinstance(item, dict) and item.get('op') in ('add', 'replace')}
            if isinstance(values.get('/summary'), str):
                content = values.get('/content')
                description = values.get('/content/description', content.get('description') if isinstance(content, dict) else None)
                warnings += _summary_shape(op_id, op.get('nodeId', '?'), values['/summary'], values.get('/title'), description)
    return _capped(warnings, 'Node summary warnings')


def _source_text(text):
    """Text as compared for copying: Markdown list markers and emphasis dropped, whitespace collapsed, case folded."""
    lines = [re.sub(r'^\s*(?:[-*+]|\d+[.)])\s+', '', line) for line in text.split('\n')]
    return _plain(re.sub(r'[*_`#>|]+', ' ', ' '.join(lines)))


def _grams(text):
    return {text[i:i + VERBATIM_GRAM] for i in range(len(text) - VERBATIM_GRAM + 1)}


def _written_strings(value, pointer):
    """(pointer, string) of every string leaf a Proposal writes, skipping exempt and x-* keys."""
    if isinstance(value, str):
        yield pointer, value
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in VERBATIM_EXEMPT_KEYS or key.startswith('x-'):
                continue
            yield from _written_strings(item, f"{pointer}/{key.replace('~', '~0').replace('/', '~1')}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _written_strings(item, f'{pointer}/{index}')


def _node_strings(op):
    if op.get('action') == 'create_node' and isinstance(op.get('node'), dict):
        node = op['node']
        for field in ('title', 'summary', 'content'):
            if field in node:
                yield from _written_strings(node[field], '/' + field)
    elif op.get('action') == 'update_node' and isinstance(op.get('changes'), list):
        for item in op['changes']:
            if not isinstance(item, dict) or item.get('op') not in ('add', 'replace'):
                continue
            path = item.get('path')
            if isinstance(path, str) and path.split('/')[1:2] in (['title'], ['summary'], ['content']):
                if any(part in VERBATIM_EXEMPT_KEYS or part.startswith('x-') for part in path.split('/')[2:]):
                    continue
                yield from _written_strings(item.get('value'), path.removesuffix('/-'))


def verbatim_warnings(proposal, index):
    """Warnings for Node text that repeats a cited section of a section index nearly word for word.

    Each create_node/update_node string leaf of title, summary and content (not examples, parameters, appliesTo, checks
    or x-* keys) at least VERBATIM_MIN_CHARS wide (a wide character counts two) is compared with every `sec_…` section
    the operation cites (or, citing none, the Proposal's top-level sourceRefs), re-read through
    bulk_input.section_text. A leaf whose VERBATIM_GRAM-character pieces lie VERBATIM_SHARE or more inside one section
    is reported: restate it and keep the section cited. Over ADVICE_LINES such lines collapse into a count. Sections
    the index lacks or cannot read are named once, uncompared.
    """
    from .bulk_input import BulkInputError, checked_index, section_text  # late: only this check reads sources
    known = checked_index(index)
    operations = proposal.get('operations') if isinstance(proposal, dict) else None
    top = proposal.get('sourceRefs') if isinstance(proposal, dict) else None
    warnings, unread, unknown, cache, grams = [], [], [], {}, {}

    def section_grams(section_id):
        if section_id not in grams:
            try:
                grams[section_id] = _grams(_source_text(section_text(index, section_id, cache=cache)['text']))
            except BulkInputError as exc:
                grams[section_id] = None
                unread.append(f'{section_id} was not compared for copied text: {exc}')
        return grams[section_id]

    for op in operations if isinstance(operations, list) else []:
        if not isinstance(op, dict):
            continue
        refs = op.get('sourceRefs') if isinstance(op.get('sourceRefs'), list) and op.get('sourceRefs') else top
        cited = []
        for ref in refs if isinstance(refs, list) else []:
            first = (ref.split(maxsplit=1) or [''])[0] if isinstance(ref, str) else ''
            if first.startswith('sec_') and first not in cited:
                if first in known:
                    cited.append(first)
                elif first not in unknown:
                    unknown.append(first)
        if not cited:
            continue
        for pointer, value in _node_strings(op):
            text = _source_text(value)
            if _width(text) < VERBATIM_MIN_CHARS:
                continue
            pieces = _grams(text)
            for section_id in cited:
                source = section_grams(section_id)
                share = len(pieces & source) / len(pieces) if source else 0
                if share >= VERBATIM_SHARE:
                    warnings.append(f"{op.get('opId', '?')}: {pointer} repeats {round(share * 100)}% of {section_id} "
                                    'verbatim; restate it in the schema fields and keep the section in sourceRefs')
                    break
    warnings = _capped(warnings, 'strings repeat a cited section verbatim') + unread
    if unknown:
        warnings.append('sourceRefs name sections this index does not have, so they were not compared for copied text: '
                        + ', '.join(unknown[:10]) + (', …' if len(unknown) > 10 else ''))
    return warnings


STALE = re.compile(r'^(op_[A-Za-z0-9_-]+): (?:expectedRevision mismatch for (\S+)|(missing or stale trash entry))$')


def stale_revisions(errors):
    """[{opId, targetId}] of the errors that say an operation's expectedRevision is not the current one.

    The model changed after the Proposal was written: read the target again and rebase the
    operation (compile reports these as STALE_REVISION).
    """
    found = []
    for message in errors:
        match = STALE.match(message)
        if match:
            found.append({'opId': match.group(1), 'targetId': match.group(2) or 'trash'})
    return found


def _schema_errors(data):
    """Name the failing field of an operation instead of the opaque oneOf summary."""
    validator = bundled_validator('proposal.schema.json')
    schema = validator.schema
    branches = {d['properties']['action']['const']: d for d in schema['$defs'].values()}
    errs = []
    for err in validator.iter_errors(data):
        prefix = list(err.path)
        if err.validator == 'oneOf' and len(prefix) == 2 and prefix[0] == 'operations' and isinstance(err.instance, dict):
            action = err.instance.get('action')
            branch = branches.get(action) if isinstance(action, str) else None
            if branch is None:
                if action is None:
                    errs.append(f"schema {prefix}: 'action' is a required property")
                else:
                    errs.append(f'schema {prefix + ["action"]}: {action!r} is not one of {sorted(branches)}')
                continue
            found = sorted(validator.evolve(schema=branch).iter_errors(err.instance), key=lambda e: str(list(e.path)))
            if not found:
                errs.append(f'schema {prefix}: {describe(err)}')  # keep the oneOf summary rather than drop it
            errs += [f'schema {prefix + list(e.path)}: {describe(e)}' for e in found]
            continue
        best = best_match([err]) if err.context else err
        errs.append(f'schema {list(best.absolute_path)}: {describe(best)}')
    return errs


# A printed placeholder left as it is (`get --as-update`'s reason, an AI decision's `<why>`): one whole `<...>` with
# no `<` or `>` inside. No reason or summary a writer means looks like that.
PLACEHOLDER = re.compile(r'<[^<>]*>')


def is_placeholder(value):
    return isinstance(value, str) and PLACEHOLDER.fullmatch(value.strip()) is not None


def placeholder_errors(data):
    """An operation `reason` or the Proposal `summary` that is a printed placeholder, which the ChangeSet and
    history would keep as the change's words."""
    errs = [f"{op['opId']}: reason is the printed placeholder {op['reason'].strip()!r}; write "
            "one short sentence citing the request" for op in data['operations'] if is_placeholder(op.get('reason'))]
    if is_placeholder(data.get('summary')):
        errs.append(f"summary is the printed placeholder {data['summary'].strip()!r}; say what "
                    "the Proposal changes")
    return errs


def _repair_action(op):
    return isinstance(op, dict) and isinstance(op.get('action'), str) and op['action'] in REPAIR_ACTIONS


def _repair_input_errors(data):
    """Clear messages for a repair Proposal before its schema: what else it holds, and managed fields.

    The schema refuses the same mixes; these name the operations to move instead of an enum error.
    """
    from .repair_proposal import managed_field_errors  # late: it reaches the Apply Engine, which imports this module
    operations = data.get('operations') if isinstance(data, dict) else None
    if not isinstance(operations, list) or not any(_repair_action(op) for op in operations):
        return []
    errs = []
    others = [str(op.get('opId')) for op in operations if isinstance(op, dict) and not _repair_action(op)]
    if others:
        errs.append('a repair Proposal holds only replace_* (replace_config included), discard_*, '
                    'restore_journal_* and rekey_node; move ' + ', '.join(others) + ' to another Proposal')
    if 'restructuring' in data or data.get('structuralSuggestions'):
        errs.append('a repair Proposal cannot carry restructuring or structural suggestions')
    return errs or managed_field_errors(data)


def _repair_shape_errors(data):
    """A schema-valid repair Proposal rewrites each broken file once."""
    paths = [op['path'] for op in data['operations']]
    if len(paths) != len(set(paths)):
        return ['only one replace_*, discard_*, restore_journal_* or rekey_node per file is supported']
    return []


def _validate_proposal(data, project=None, snapshot=None, partition=None):
    errs, warnings = [], []
    errs += _repair_input_errors(data)
    if errs:
        return errs, warnings
    errs += _schema_errors(data)
    if errs:
        return errs, warnings
    repair = any(op['action'] in REPAIR_ACTIONS for op in data['operations'])
    if repair:
        errs += _repair_shape_errors(data)
    errs += placeholder_errors(data)
    ids = [op['opId'] for op in data['operations']]
    if len(ids) != len(set(ids)):
        errs.append('duplicate opId')
    node_targets = [op['nodeId'] for op in data['operations']
                    if op['action'] in ('update_node', 'transition_node', 'delete_node')]
    if len(node_targets) != len(set(node_targets)):
        errs.append('only one update or transition per Node is supported')
    edge_targets = [op['edgeId'] for op in data['operations']
                    if op['action'] in ('update_edge', 'unlink_nodes')]
    if len(edge_targets) != len(set(edge_targets)):
        errs.append('only one update or unlink per Edge is supported')
    view_targets = [op['viewId'] for op in data['operations']
                    if op['action'] in ('update_view', 'delete_view')]
    if len(view_targets) != len(set(view_targets)):
        errs.append('only one update or delete per View is supported')
    artifact_targets = [op['artifactId'] for op in data['operations']
                        if op['action'] in ('update_artifact', 'delete_artifact')]
    if len(artifact_targets) != len(set(artifact_targets)):
        errs.append('only one update or delete per Artifact is supported')
    config_ops = [op for op in data['operations'] if op['action'] == 'update_config']
    if len(config_ops) > 1:
        errs.append('only one update per Config is supported')
    tmp_ids = [op['tempId'] for op in data['operations'] if op['action']=='create_node']
    all_tmp_ids = tmp_ids + [op['tempId'] for op in data['operations']
                             if op['action'] in ('create_view', 'create_artifact')]
    if len(all_tmp_ids)!=len(set(all_tmp_ids)):
        errs.append('duplicate tempId')
    qids = [q['id'] for q in data['questions']]
    if len(qids)!=len(set(qids)):
        errs.append('duplicate question id')
    q_by_id={q['id']:q for q in data['questions']}
    has_blocking=any(q['blocking'] for q in data['questions'])
    if data['status']=='ready' and has_blocking:
        errs.append('ready proposal has blocking questions')
    if data['status']=='needs_clarification' and not has_blocking:
        errs.append('needs_clarification requires at least one blocking question')
    for op in data['operations']:
        if op['action'] == 'transition_node':
            try:
                check_transition(op['fromLifecycle'], op['toLifecycle'])
            except LifecycleError as exc:
                errs.append(f"{op['opId']}: {exc}")
        for qid in op.get('blockedBy',[]):
            if qid not in q_by_id or not q_by_id[qid]['blocking']:
                errs.append(f"{op['opId']}: blockedBy must reference a blocking question: {qid}")
        if op['action']=='link_nodes':
            for k in ['from','to']:
                if op[k].startswith('tmp:') and op[k] not in tmp_ids:
                    errs.append(f"{op['opId']}: missing temp reference {op[k]}")
            if op['from']==op['to']:
                errs.append(f"{op['opId']}: self relation prohibited")
        if op['action'] == 'update_edge':
            for item in op['changes']:
                if item['path'] in ('/from', '/to') and item['op'] != 'remove':
                    if item['value'].startswith('tmp:') and item['value'] not in tmp_ids:
                        errs.append(f"{op['opId']}: missing temp reference {item['value']}")
        if op['action'] in ('create_view', 'update_view'):
            for ref in proposal_view_references(op):
                if ref.startswith('tmp:') and ref not in tmp_ids:
                    errs.append(f"{op['opId']}: missing temporary Node reference {ref}")
        if op['action'] in ('create_artifact', 'update_artifact'):
            for ref in proposal_artifact_references(op):
                if ref.startswith('tmp:') and ref not in tmp_ids:
                    errs.append(f"{op['opId']}: missing temporary Node reference {ref}")
            try:
                resolve_units(op['artifact'] if op['action'] == 'create_artifact' else op['changes'],
                              lambda temp: 'u_' + temp[4:], patches=op['action'] == 'update_artifact')
            except (ValueError, KeyError, TypeError) as exc:
                errs.append(f"{op['opId']}: {exc}")
    for q in data['questions']:
        for oid in q.get('relatedOpIds',[]):
            if oid not in ids:
                errs.append(f"{q['id']}: references nonexistent operation {oid}")
            elif q['blocking'] and q['id'] not in next(o for o in data['operations'] if o['opId']==oid).get('blockedBy',[]):
                errs.append(f"{q['id']}: blocking question not reflected by {oid}.blockedBy")
    if project is None:
        return errs, warnings
    project=Path(project)
    if repair:
        if errs:
            return errs, warnings
        from .repair_proposal import plan_replace  # late: it reaches the Apply Engine, which imports this module
        plan = plan_replace(data, project, write=False)
        if plan['model']:
            errs.append('project model is invalid: ' + plan['model'])
        errs += plan['errors']
        if plan['final']:
            errs.append('repaired model is invalid: ' + plan['final'])
        return errs, warnings + plan['warnings']
    if snapshot is None:
        snapshot = read_snapshot(project)
    config = decode_json(snapshot['config.json'])
    if config_ops:
        for op in config_ops:
            if config['revision'] != op['expectedRevision']:
                errs.append(f"{op['opId']}: expectedRevision mismatch for project Config")
    # The record pass reads, the same way every read does: a file that is not JSON, has no id or
    # fails its schema is reported as a broken record instead of crashing or passing unseen.
    if partition is None:
        partition = partition_snapshot(snapshot)
    errs += broken_record_errors(partition.broken)
    nodes, views, artifacts, trash = (partition.tables[k] for k in ('node', 'view', 'artifact', 'trash'))
    edges = {**partition.tables['edge'], **{eid: item['edge'] for eid, item in partition.detached.items()}}

    def absent(kind, identifier):
        if partition.find(kind, identifier):
            return f'{kind} {identifier} is broken; run inspan repair --check'
        return f'nonexistent {kind} {identifier}'

    reference_nodes = set(nodes)
    restored = set()
    for op in data['operations']:
        if op['action'] == 'restore_node':
            entry = trash.get(op['trashId'])
            if entry is None or entry['revision'] != op['expectedRevision']:
                errs.append(f"{op['opId']}: missing or stale trash entry")
            elif entry['node']['id'] in restored or entry['node']['id'] in node_targets:
                errs.append('only one operation per Node is supported')
            else:
                restored.add(entry['node']['id'])
                reference_nodes.add(entry['node']['id'])
    edge_keys={}
    for e in edges.values():
        # Modified/deleted keys may be reused; Compiler validates the entire final graph.
        if e['id'] in edge_targets:
            continue
        key=(e['type'],)+tuple(sorted([e['from'],e['to']])) if e['type']=='related_to' else (e['type'],e['from'],e['to'])
        edge_keys[key]=e
    proposed_links=set()
    for op in data['operations']:
        action=op['action']
        if action in ('update_artifact', 'delete_artifact'):
            artifact = artifacts.get(op['artifactId'])
            if artifact is None:
                errs.append(f"{op['opId']}: nonexistent artifact {op['artifactId']}")
            elif artifact['revision'] != op['expectedRevision']:
                errs.append(f"{op['opId']}: expectedRevision mismatch for {op['artifactId']}")
        if action in ('create_artifact', 'update_artifact'):
            for ref in proposal_artifact_references(op):
                if ref.startswith('n_') and ref not in reference_nodes:
                    errs.append(f"{op['opId']}: {absent('node', ref)}")
        if action in ('update_view', 'delete_view'):
            view = views.get(op['viewId'])
            if view is None:
                errs.append(f"{op['opId']}: {absent('view', op['viewId'])}")
            elif view['revision'] != op['expectedRevision']:
                errs.append(f"{op['opId']}: expectedRevision mismatch for {op['viewId']}")
        if action in ('create_view', 'update_view'):
            for ref in proposal_view_references(op):
                if ref.startswith('n_') and ref not in reference_nodes:
                    errs.append(f"{op['opId']}: {absent('node', ref)}")
        if action in ('update_node', 'transition_node', 'delete_node'):
            n=nodes.get(op['nodeId'])
            if not n:
                errs.append(f"{op['opId']}: {absent('node', op['nodeId'])}")
            elif n['revision']!=op['expectedRevision']:
                errs.append(f"{op['opId']}: expectedRevision mismatch for {op['nodeId']}")
            elif action == 'transition_node' and n['lifecycle'] != op['fromLifecycle']:
                errs.append(f"{op['opId']}: fromLifecycle mismatch for {op['nodeId']}")
        elif action in ('unlink_nodes', 'update_edge'):
            e=edges.get(op['edgeId'])
            if not e:
                errs.append(f"{op['opId']}: {absent('edge', op['edgeId'])}")
            elif e['revision']!=op['expectedRevision']:
                errs.append(f"{op['opId']}: expectedRevision mismatch for {op['edgeId']}")
            if action == 'update_edge':
                for item in op['changes']:
                    if item['path'] in ('/from', '/to') and item['op'] != 'remove':
                        if item['value'].startswith('n_') and item['value'] not in reference_nodes:
                            errs.append(f"{op['opId']}: {absent('node', item['value'])}")
        elif action=='link_nodes':
            for k in ['from','to']:
                if op[k].startswith('n_') and op[k] not in reference_nodes:
                    errs.append(f"{op['opId']}: {absent('node', op[k])}")
            key=(op['type'],)+tuple(sorted([op['from'],op['to']])) if op['type']=='related_to' else (op['type'],op['from'],op['to'])
            if key in edge_keys:
                # A rejected relation keeps its logical key; it is re-enabled, not re-linked.
                existing=edge_keys[key]
                errs.append(f"{op['opId']}: redundant/duplicate link {key} of {existing['id']} (status {existing['status']});"
                            " a rejected relation is re-enabled with update_edge /status, not a new link")
            elif key in proposed_links:
                errs.append(f"{op['opId']}: redundant/duplicate link {key}")
            proposed_links.add(key)
    errs += _patch_errors(data, nodes, edges, views, artifacts, config, warnings)
    semantic, _checked = binding_semantic_warnings(data, nodes, edges, artifacts)
    warnings += _capped(semantic, 'binding warnings')
    errs += _content_errors(data, config, nodes, trash, warnings)
    warnings += important_warnings(data, nodes)
    for suggestion in data.get('structuralSuggestions',[]):
        count=len(suggestion['nodeIds'])
        if suggestion['kind']=='split' and count!=1:
            errs.append('split suggestion must reference exactly 1 node')
        if suggestion['kind']=='merge' and count<2:
            errs.append('merge suggestion must reference at least 2 nodes')
        for nid in suggestion['nodeIds']:
            if nid not in nodes and not partition.find('node', nid):  # a broken one is reported above
                errs.append(f'structural suggestion references nonexistent node: {nid}')
    for nid in data.get('impactHints',[]):
        if nid not in nodes and not partition.find('node', nid):
            errs.append(f'impactHints has unknown node: {nid}')
    return errs, warnings


PATCH_TARGETS = {'update_node': 'nodeId', 'update_edge': 'edgeId', 'update_view': 'viewId'}


def _patch_errors(data, nodes, edges, views, artifacts, config, warnings):
    """Apply each operation's Patch to its current target the way compile does, naming the operation on failure.

    Only targets that exist at the expected revision are tried (a missing or stale one is reported already). An
    Artifact result is also checked against the Artifact schema and its own units (a free-text unitId), and the
    nodePath bindings an operation adds get pre-apply warnings: one that does not resolve in the Node's content
    after this Proposal (kept, as compile keeps it; quality reports it after apply) and one that points into a list
    by position (it moves to another item when the list is reordered).

    The final Edges, Views and Artifacts are then checked as compile checks them: a duplicate file path, and a
    reference to a Node this Proposal deletes, each named by the operation that writes the record or deletes the Node.
    A content.appliesTo or content.checks the Proposal writes gets one error per problem at its path (scope_errors),
    and so does a content.x-conflicts (conflict_record.write_errors), whose CONFLICT_LIKE_KEY and
    DISPUTED_PATH_EDITED advice goes to `warnings`, and a content.x-notInCode (not_in_code.write_errors).
    """
    from .proposal_compiler import (CompileError, artifact_patch, config_patch,  # late
                                    changed_patch_paths, duplicate_path_errors, edge_patch, json_patch, new_id,
                                    reference_errors, scope_errors, unit_id, validate_entity, view_patch)
    from .conflict_record import write_errors as conflict_write_errors, write_warnings as conflict_write_warnings
    from .not_in_code import write_errors as not_in_code_errors
    from .view_model import resolve_view_references
    from .artifact_model import binding_key, check_artifacts, referenced_nodes, resolve_artifact
    patchers = {'update_node': (nodes, json_patch), 'update_edge': (edges, edge_patch), 'update_view': (views, view_patch)}
    proposal_id = data['proposalId']
    node_ids, final = {}, dict(nodes)
    for op in data['operations']:
        if op['action'] == 'create_node':
            node_ids[op['tempId']] = new_id('n', proposal_id, op['opId'])
            final[node_ids[op['tempId']]] = op['node']
    errs, written = [], []
    removed = {op[key]: op['action'] for op in data['operations']
               for key in ('edgeId', 'viewId', 'artifactId')
               if op['action'] in ('unlink_nodes', 'delete_view', 'delete_artifact') and key in op}
    final_edges = {eid: edge for eid, edge in edges.items() if eid not in removed}
    final_views = {vid: view for vid, view in views.items() if vid not in removed}
    final_artifacts = {aid: artifact for aid, artifact in artifacts.items() if aid not in removed}
    writers = {}
    validators = []
    whys = {}  # x-notInCode: one why per term across the Proposal
    # The final live Nodes that x-conflicts nodeIds may name (compile checks them itself when a restore adds one).
    gone = {op['nodeId'] for op in data['operations'] if op['action'] == 'delete_node'}
    live = (None if any(op['action'] == 'restore_node' for op in data['operations'])
            else (set(nodes) - gone) | set(node_ids.values()))

    def final_validator():
        """The ContentValidator of the Config this Proposal leaves (None if it does not patch or load), built once."""
        if not validators:
            final_config = config
            try:
                for op in data['operations']:
                    if op['action'] == 'update_config':
                        final_config = config_patch(final_config, op['changes'])
                validators.append(ContentValidator(final_config))
            except (CompileError, ContentValidationError):
                validators.append(None)  # reported with the Config patch or by the content check
        return validators[0]
    for op in data['operations']:
        action, op_id = op['action'], op['opId']
        try:
            if action == 'create_node':  # content.appliesTo and x-conflicts, as compile checks them
                errs += [f'{op_id}: {error}' for error in scope_errors(None, op['node'], op['tempId'], final_validator)]
                errs += [f'{op_id}: {error}' for error in
                         conflict_write_errors(None, op['node'], op['tempId'], live, node_ids[op['tempId']])]
                warnings += [f'{op_id}: {warning}' for warning in conflict_write_warnings(None, op['node'], None, op['tempId'])]
                errs += [f'{op_id}: {error}' for error in not_in_code_errors(None, op['node'], op['tempId'], whys)]
            elif action == 'link_nodes':
                edge_id = new_id('e', proposal_id, op_id)
                final_edges[edge_id] = {'id': edge_id, 'from': node_ids.get(op['from'], op['from']),
                                        'to': node_ids.get(op['to'], op['to'])}
                writers[edge_id] = op_id
            elif action == 'create_view':
                view_id = new_id('v', proposal_id, op_id)
                try:
                    final_views[view_id] = dict(resolve_view_references(op['view'], node_ids), id=view_id)
                    writers[view_id] = op_id
                except (ValueError, KeyError, TypeError):
                    pass  # an unknown temporary reference is reported above
            elif action in patchers:
                table, patch = patchers[action]
                current = table.get(op[PATCH_TARGETS[action]])
                if current is not None and current['revision'] == op['expectedRevision']:
                    after = patch(current, op['changes'])
                    if action == 'update_node':
                        final[current['id']] = after
                        errs += [f'{op_id}: {error}' for error in scope_errors(current, after, None, final_validator)]
                        errs += [f'{op_id}: {error}' for error in conflict_write_errors(current, after, None, live)]
                        errs += [f'{op_id}: {error}' for error in not_in_code_errors(current, after, None, whys)]
                        warnings += [f'{op_id}: {warning}' for warning in
                                     conflict_write_warnings(current, after, changed_patch_paths(current, op['changes']))]
                    elif action == 'update_edge':
                        after = dict(after, **{end: node_ids.get(after[end], after[end]) for end in ('from', 'to') if end in after})
                        final_edges[current['id']], writers[current['id']] = after, op_id
                    else:
                        final_views[current['id']], writers[current['id']] = after, op_id
            elif action == 'update_config' and config['revision'] == op['expectedRevision']:
                config_patch(config, op['changes'])
            elif action in ('create_artifact', 'update_artifact'):
                before = artifacts.get(op['artifactId']) if action == 'update_artifact' else None
                if action == 'update_artifact' and (before is None or before['revision'] != op['expectedRevision']):
                    continue
                if any(ref.startswith('tmp:') and ref not in node_ids for ref in proposal_artifact_references(op)):
                    continue  # reported above as a missing temporary reference
                try:
                    allocate = lambda temp, op_id=op_id: unit_id(proposal_id, op_id, temp)  # noqa: E731
                    if before is None:
                        value = resolve_units(resolve_artifact(op['artifact'], node_ids), allocate)
                    else:
                        patches = resolve_units(resolve_artifact(op['changes'], node_ids, patches=True), allocate,
                                                patches=True)
                except (ValueError, KeyError, TypeError):
                    continue  # resolve_units errors are reported above
                if before is None:
                    value.update(schemaVersion=SCHEMA_VERSION, id=new_id('a', proposal_id, op_id), revision=1)
                else:
                    value = artifact_patch(before, patches)
                    value['revision'] = before['revision'] + 1
                validate_entity(value, 'artifact.schema.json')
                check_artifacts([value], dict.fromkeys(referenced_nodes(value)))
                final_artifacts[value['id']], writers[value['id']] = value, op_id
                old = {binding_key(item) for item in before['bindings']} if before else set()
                written += [(op_id, item) for item in value['bindings']
                            if 'nodePath' in item and binding_key(item) not in old]
        except ValueError as exc:  # CompileError, and check_artifacts' ValueError
            hint = ('; use op add for a field the document does not have yet'
                    if str(exc).startswith('replace missing key') else '')
            errs.append(f'{op_id}: {exc}{hint}')
    deleted = {op['nodeId'] for op in data['operations'] if op['action'] == 'delete_node'}
    errs += duplicate_path_errors(final_artifacts.values(), writers)
    errs += reference_errors(data, lambda node_id: node_id not in deleted,
                             [('Edge', edge) for edge in final_edges.values()] +
                             [('View', view) for view in final_views.values()] +
                             [('Artifact', artifact) for artifact in final_artifacts.values()], writers)
    for op_id, item in written:
        node = final.get(item['nodeId'])
        if node is not None:
            warnings += _node_path_warnings(op_id, item, node)
    return errs


def _node_path_warnings(op_id, binding, node):
    """Pre-apply warnings for one new nodePath binding: it does not resolve, or it addresses a list item by index."""
    path, node_id = binding['nodePath'], binding['nodeId']
    found, positional, value = True, False, node
    for token in path[1:].split('/'):
        token = token.replace('~1', '/').replace('~0', '~')
        if isinstance(value, list) and token.isascii() and token.isdecimal():
            positional = True
            found = found and int(token) < len(value)
            value = value[int(token)] if found else None
        elif found and isinstance(value, dict) and token in value:
            value = value[token]
        else:
            found, value = False, None
    warnings = []
    if not found:
        warnings.append(f'{op_id}: binding nodePath {path} does not resolve in {node_id} after this Proposal; it is '
                        'kept as written and inspan quality reports it after apply')
    if positional:
        warnings.append(f'{op_id}: binding nodePath {path} of {node_id} addresses a list item by position; it points '
                        'at another item when the list is reordered (bind the list itself or a named field)')
    return warnings


ENTITY_NAMES = {'node': 'Node', 'edge': 'Edge', 'view': 'View', 'artifact': 'Artifact', 'trash': 'Trash entry'}


def broken_record_errors(broken):
    """One model error per broken record (path order): its id, first error and where to look next."""
    errs = []
    for entry in sorted(broken, key=lambda e: e['path']):
        first = entry['errors'][0] if entry['errors'] else {'pointer': '/', 'message': entry['cause']}
        where = '' if first['pointer'] == '/' else f"{first['pointer']}: "
        errs.append(f"{entry['id']}: {ENTITY_NAMES[entry['entity']]} document is invalid: {where}{first['message']}"
                    f" ({entry['path']}); run inspan repair --check")
    return errs


def _content_errors(data, config, nodes, trash, warnings):
    """Check the final Node set with the final Config, exactly as compile does.

    Compile validates every Node of the resulting model, so a stricter Config
    binding also reports untouched Nodes here. Node content is unchanged.
    Unverified-content warnings are scoped by scope_unverified.
    """
    # Local import: proposal_compiler imports this module.
    from .proposal_compiler import CompileError, config_patch, json_patch
    final = dict(nodes)
    owners = {}
    for op in data['operations']:
        action = op['action']
        try:
            if action == 'update_config':
                config = config_patch(config, op['changes'])
            elif action == 'create_node':
                final[op['tempId']] = {'id': op['tempId'], 'layer': op['node']['layer'],
                                       'type': op['node']['type'], 'content': op['node']['content']}
                owners[op['tempId']] = op['opId']
            elif action == 'update_node' and op['nodeId'] in nodes:
                final[op['nodeId']] = json_patch(nodes[op['nodeId']], op['changes'])
                owners[op['nodeId']] = op['opId']
            elif action == 'delete_node':
                final.pop(op['nodeId'], None)
            elif action == 'restore_node' and op['trashId'] in trash:
                node = trash[op['trashId']]['node']
                final[node['id']] = node
                owners[node['id']] = op['opId']
        except CompileError:
            return []  # compile reports the Config or Node patch itself
    try:
        validator = ContentValidator(config)
    except ContentValidationError as exc:
        return [str(exc)]
    errs = []
    unverified = {}
    for nid in sorted(final):
        prefix = f"{owners[nid]}: " if nid in owners else ''
        node = final[nid]
        # A corrupted stored Node (missing layer/type/content) is a model error, not a KeyError.
        missing = [field for field in ('id', 'layer', 'type', 'content') if not isinstance(node, dict) or field not in node]
        if missing:  # the stored document is at fault, not the operation: no opId prefix
            errs.append(f"{nid}: Node document is invalid: '{missing[0]}' is a required property; run validate")
            continue
        try:
            _, found, unchecked = validator.validate(node, nodes.get(nid))
        except (KeyError, TypeError) as exc:
            errs.append(f'{nid}: Node document is invalid: {exc!s}; run validate')
            continue
        errs += [prefix + message for message in found]
        unverified[nid] = [prefix + message for message in unchecked]
    config_changed = any(op['action'] == 'update_config' for op in data['operations'])
    warnings += scope_unverified(unverified, owners, config_changed)
    return errs


def important_warnings(data, nodes):
    """IMPORTANT_CHANGE warnings (important.change_warnings): each x-important entry of a live Node that this
    Proposal's update, transition, delete or split/merge breaks, prefixed by its operation; then the advisory
    IMPORTANT_UNMARKED and IMPORTANT_BROAD hints (important.unmarked_warnings, broad_warnings). Compile gives the
    same lines."""
    from .important import broad_warnings, change_warnings, important_entries, unmarked_warnings
    from .proposal_compiler import CompileError, json_patch  # local: proposal_compiler imports this module
    hints = unmarked_warnings(data['operations'], nodes) + broad_warnings(data['operations'], nodes)
    held = {nid: node for nid, node in nodes.items() if important_entries(node)}
    if not held:
        return hints
    after, owners = dict(held), {}
    for op in data['operations']:
        nid = op.get('nodeId')
        if nid not in held or op['action'] not in ('update_node', 'transition_node', 'delete_node'):
            continue
        owners[nid] = op['opId']
        if op['action'] == 'delete_node':
            after.pop(nid, None)
        elif op['action'] == 'transition_node':
            after[nid] = {**after[nid], 'lifecycle': op['toLifecycle']}
        else:
            try:
                after[nid] = json_patch(held[nid], op['changes'])
            except (CompileError, KeyError, ValueError, TypeError):
                owners.pop(nid)  # the patch error is reported by _patch_errors
    sources = {item.get('nodeId') for item in ((data.get('restructuring') or {}).get('sources') or ())
               if isinstance(item, dict)}
    return change_warnings(held, after, owners, sources) + hints


def scope_unverified(unverified, written, config_changed):
    """Keep per-Node 'content schema unavailable' warnings only for Nodes the Proposal writes.

    `unverified` maps Node ID to its warning lines. Other Nodes collapse into one count;
    a Config change keeps every line because bindings may have moved. Compile uses the same rule.
    """
    if config_changed:
        return [line for nid in unverified for line in unverified[nid]]
    lines = [line for nid in unverified if nid in written for line in unverified[nid]]
    rest = sum(1 for nid in unverified if nid not in written and unverified[nid])
    if rest:
        lines.append(f'{rest} unchanged Node{"s have" if rest != 1 else " has"} no content schema;'
                     ' semantic content unverified (inspan validate lists them)')
    return lines

EXPLICIT_BASES = ('user_explicit', 'source_explicit')
MOVING_EDGE_PATHS = ('/type', '/from', '/to')


def binding_semantic_warnings(data, nodes, edges, artifacts):
    """(warnings, Artifacts checked): binding contradictions the Proposal's Artifact writes add
    (artifact_model.binding_semantic_findings on each written Artifact as the Proposal leaves it; a finding the
    Artifact had before is not repeated), and an update_edge on explicit basis that retypes or moves a suggested Edge
    but leaves /status alone. Warnings only: nothing here changes what compile accepts or approval asks."""
    from .artifact_model import binding_semantic_findings, resolve_artifact  # late, with the compiler helpers
    from .proposal_compiler import artifact_patch, new_id  # late: the compiler imports this module
    proposal_id = data.get('proposalId', '')
    node_ids, final = {}, dict(nodes)
    for op in data['operations']:
        if op['action'] == 'create_node':
            node_ids[op['tempId']] = new_id('n', proposal_id, op['opId'])
            final[node_ids[op['tempId']]] = op['node']
    warnings, checked = [], 0
    for op in data['operations']:
        action, op_id = op['action'], op['opId']
        if action == 'update_edge' and op.get('basis') in EXPLICIT_BASES:
            edge = edges.get(op['edgeId'])
            paths = {item.get('path') for item in op['changes']}
            if edge is not None and edge.get('status') == 'suggested' and paths & set(MOVING_EDGE_PATHS) \
                    and '/status' not in paths:
                warnings.append(f"{op_id}: {op['edgeId']} stays suggested after this {op['basis']} change of "
                                f"{', '.join(sorted(paths & set(MOVING_EDGE_PATHS)))}; add replace /status confirmed "
                                'if the source states the relation')
            continue
        if action not in ('create_artifact', 'update_artifact'):
            continue
        before = artifacts.get(op['artifactId']) if action == 'update_artifact' else None
        try:
            if action == 'create_artifact':
                after = resolve_artifact(op['artifact'], node_ids)
            elif before is not None:
                after = artifact_patch(before, resolve_artifact(op['changes'], node_ids, patches=True))
            else:
                continue  # an unknown Artifact is reported by the reference checks
        except (ValueError, KeyError, TypeError):
            continue  # a patch that does not apply is reported by the patch checks
        checked += 1
        old = {code_message for code_message in binding_semantic_findings(before, final)} if before else set()
        warnings += [f'{op_id}: {message}' for code, message in binding_semantic_findings(after, final)
                     if (code, message) not in old]
    return warnings, checked


def proposal_checks(data, checked_artifacts=None):
    """What validate-proposal looked at, so `warnings: []` reads as a count of checks that found nothing:
    operations by action, Node summaries checked, bindings the Artifact operations write (by relation and status)
    and the files they mark dead or stale. `checked_artifacts` is binding_semantic_warnings' count (None without
    a project, when the binding semantics were not checked)."""
    actions, relations, conditions, summaries = {}, {}, {}, 0
    for op in data.get('operations', []):
        if not isinstance(op, dict):
            continue
        actions[op.get('action')] = actions.get(op.get('action'), 0) + 1
        node = op.get('node') if isinstance(op.get('node'), dict) else {}
        summaries += 'summary' in node or any(isinstance(item, dict) and item.get('path') == '/summary'
                                              for item in op.get('changes') or [])
        if op.get('action') == 'create_artifact' and isinstance(op.get('artifact'), dict):
            bindings = op['artifact'].get('bindings') or []
            condition = op['artifact'].get('condition')
        elif op.get('action') == 'update_artifact':
            changes = [item for item in op.get('changes') or [] if isinstance(item, dict) and item.get('op') != 'remove']
            bindings = [binding for item in changes if str(item.get('path', '')).startswith('/bindings')
                        for binding in (item.get('value') if isinstance(item.get('value'), list) else [item.get('value')])]
            condition = next((item.get('value') for item in changes if item.get('path') == '/condition'), None)
        else:
            continue
        for binding in bindings:
            if isinstance(binding, dict):
                counts = relations.setdefault(str(binding.get('relation')), {})
                counts[str(binding.get('status'))] = counts.get(str(binding.get('status')), 0) + 1
        if isinstance(condition, dict) and isinstance(condition.get('state'), str):
            conditions[condition['state']] = conditions.get(condition['state'], 0) + 1
    checks = {'operations': dict(sorted(actions.items(), key=lambda item: str(item[0]))), 'summaries': summaries,
              'bindings': {'byRelation': dict(sorted(relations.items())), 'conditions': dict(sorted(conditions.items())),
                           'semanticsChecked': checked_artifacts}}
    return checks


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('proposal',type=Path)
    ap.add_argument('--project',type=Path,help='path to a .inspan directory (for context checks)')
    args=ap.parse_args()
    report=check_proposal(read(args.proposal),args.project)
    if report['errors']:
        print('FAIL')
        for err in report['errors']: print(' -',err)
    else:
        print('PASS (proposal contract; no changes applied)')
    for warning in report['warnings']: print(' ! warning:',warning)
    raise SystemExit(bool(report['errors']))
