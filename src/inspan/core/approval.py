"""Deterministic approval policy over Core-validated operations and impacts."""
from __future__ import annotations

from .artifact_model import generated_marker

DEFAULT_EXPLICIT_RISKS = {'destructive_change', 'external_deploy', 'schema_migration', 'resolves_question'}
RANK = {'autonomous': 0, 'balanced': 1, 'strict': 2}
DEFER_MAX_OPEN = 25  # config approval.deferReview.maxOpen when it is left out
# Why a request that needs approval is not deferred under approval.deferReview (deferral `blockedBy`), in this order.
DEFER_BLOCKS = ('strict_mode', 'operation_review', 'external_deploy', 'schema_migration', 'destructive_change',
                'weakens_rule', 'important_change', 'skeleton_change', 'repair', 'config_change', 'restructuring',
                'queue_full', 'owner_human', 'last_verifies')
# The risk of a change that breaks an x-important entry (important.broken_important): approval is required in every
# mode and only a person approves it, under every decider (ai_decision `notDecidable`).
IMPORTANT_CHANGE = 'important_change'
IMPORTANT_CHANGE_TEXT = 'changes a value marked important (x-important)'
RESOLVES_QUESTION_TEXT = 'resolves, removes or retires an open question (x-inferred) or conflict (x-conflicts)'
RESOLVES_QUESTION = 'resolves_question'
OWNER_HUMAN = 'owner_human'
LAST_VERIFIES = 'last_verifies'
OWNER_HUMAN_TEXT = 'settles a question marked owner: human (x-inferred): the person decides it (never an AI)'
LAST_VERIFIES_TEXT = 'drops the last confirmed verifies binding of a Node (the proof that it is tested)'
SKELETON_CHANGE_TEXT = 'changes the design skeleton (x-skeleton) or fills a slot without a skeleton: reference'
# The L1 Node types that state a rule: changing, deprecating or deleting one of them (or any L0 Node) raises the
# weakens_rule risk (apply_engine.weakens_rule). Core cannot tell a weaker rule from a stricter one, so any change of
# a design value they hold counts.
RULE_TYPES = ('domain_rule', 'business_rule', 'calculation', 'permission', 'policy', 'workflow', 'archive_policy')
OPERATION_TYPES = frozenset({
    'node.create', 'node.update', 'node.transition', 'node.delete', 'node.restore',
    'node.split', 'node.merge', 'node.erase', 'node.hold',
    'edge.create', 'edge.update', 'edge.delete', 'edge.confirm',
    'view.create', 'view.update', 'view.delete',
    'artifact.create', 'artifact.update', 'artifact.delete', 'config.update', 'rollback',
    'node.repair', 'edge.repair', 'view.repair', 'artifact.repair', 'trash.repair', 'config.repair',
})


def classify_operations(effects, *, rollback=False, restructuring=None):
    """Classify Core-reconstructed (operation, before, after) effects, not Patch text.

    Ordinary work + restored effects + checked split/merge/rollback intent
        -> operation types -> optional additional approval (never an exemption).

    Missing/unknown context returns None so the policy stays conservative.
    This helper does not validate a ChangeSet or authorize execution.
    """
    if not effects:
        return None
    detected = {'rollback'} if rollback else set()
    if restructuring is not None:
        if restructuring not in ('split', 'merge'):
            return None
        detected.add('node.' + restructuring)
    for operation, before, after in effects:
        kind, action = operation['entity'], operation['action']
        if kind == 'trash' and action != 'repair':
            continue  # Exact paired trash records were checked by Apply; a repair is its own type.
        if action == 'restore':
            if kind == 'node':
                detected.add('node.restore')
                if before is None:
                    continue  # Restored identity is not a new Node creation.
            action = 'update' if before is not None else 'create'
        label = kind + '.' + action
        if label not in OPERATION_TYPES:
            return None
        detected.add(label)
        if kind == 'node':
            from .draft_hold import hold_changed
            if hold_changed(before, after):
                detected.add('node.hold')
        if kind == 'edge':
            if (after is not None and after['status'] == 'confirmed' and
                    (before is None or before['status'] != 'confirmed')):
                detected.add('edge.confirm')
    return detected or None


def weakens_approval(before_config, after_config):
    """Adding an optional override can remove protection without removing JSON data."""
    return bool(terminal_settings(before_config['approval'], after_config['approval']))


def terminal_settings(before, after):
    """The approval settings a Config change weakens (`before` and `after` are approval sections), each approved only by
    a person at a terminal (approvalRequirement.humanTerminal): `approval.decider` (turned to ai),
    `approval.deferReview` (deferred review turned on or widened, weakens_deferral) and `approval.policy` (a mode
    lowered, or a risk or operation type left out of the explicit lists). [] when it weakens none."""
    found = []
    if turns_ai_decider(before, after):
        found.append('approval.decider')
    if before.get('aiScope', 'standard') != 'all' and after.get('aiScope', 'standard') == 'all':
        found.append('approval.aiScope')
    if weakens_deferral(before.get('deferReview'), after.get('deferReview')):
        found.append('approval.deferReview')
    if _weakens_modes(before, after):
        found.append('approval.policy')
    if weakens_drafts(before.get('drafts'), after.get('drafts')):
        found.append('approval.drafts')
    return found


def weakens_drafts(before, after):
    from .draft_age import DRAFT_GRACE, DRAFT_MAX_HOLD
    return any((after or {}).get(key, default) > (before or {}).get(key, default)
               for key, default in (('graceChangeSets', DRAFT_GRACE), ('maxHoldChangeSets', DRAFT_MAX_HOLD)))


def migration_changed(before_config, after_config):
    return (before_config or {}).get('migration') != (after_config or {}).get('migration')


def owner_human_questions(requirement):
    return [item for item in requirement.get('resolvedQuestions') or ()
            if item.get('ownerHuman') and item['change'] in ('resolved', 'answered_new')]


def terminal_subject(names):
    names = sorted(names)
    approval = [name for name in names if name.startswith('approval.')]
    parts = ['a weakened approval policy (' + ', '.join(approval) + ')'] if approval else []
    labels = {'x-inferred.owner': 'removing an open owner: human question, or its owner, without an answer',
              'skeleton': 'the design skeleton (x-skeleton)',
              'migration': 'the code-migration setting (config migration)'}
    parts.extend(labels.get(name, name) for name in names if not name.startswith('approval.'))
    return '; '.join(parts)


def _weakens_modes(before, after):
    """A lower default or layer mode, or a risk or operation type removed from the explicit-approval lists."""
    old_default, new_default = before['defaultMode'], after['defaultMode']
    if RANK[new_default] < RANK[old_default]:
        return True
    for layer in (f'L{i}' for i in range(7)):
        old = before.get('layerModes', {}).get(layer, old_default)
        new = after.get('layerModes', {}).get(layer, new_default)
        if RANK[new] < RANK[old]:
            return True
    old_risks = set(before.get('requiresExplicitApprovalFor', DEFAULT_EXPLICIT_RISKS))
    new_risks = set(after.get('requiresExplicitApprovalFor', DEFAULT_EXPLICIT_RISKS))
    old_operations = set(before.get('requiresExplicitApprovalForOperations', []))
    new_operations = set(after.get('requiresExplicitApprovalForOperations', []))
    return bool(old_risks - new_risks or old_operations - new_operations)


def turns_ai_decider(before_approval, after_approval):
    """Whether a Config change moves approval.decider from person (or absent) to ai: the AI then decides what the
    policy leaves to a person, so it weakens approval, and only a person at a terminal approves it (humanTerminal)."""
    return (before_approval.get('decider', 'person') != 'ai') and after_approval.get('decider', 'person') == 'ai'


def weakens_deferral(before, after):
    """Turning deferred review on, raising its maxOpen, or moving destructive from block to defer lets more requests
    apply before a person sees them. Turning it off (after is None) is stricter."""
    if after is None:
        return False
    if before is None:
        return True
    if after.get('maxOpen', DEFER_MAX_OPEN) > before.get('maxOpen', DEFER_MAX_OPEN):
        return True
    return before.get('destructive', 'defer') == 'block' and after.get('destructive', 'defer') == 'defer'


CONFORMING = ('follows', 'implements')  # the relations an authored fix may put in place of a deviates binding


def _binding_key(binding):
    return binding['nodeId'], binding['relation'], binding.get('unitId'), binding.get('nodePath')


def _part(binding):
    """The Node and file part a binding judges, whatever its relation."""
    return binding['nodeId'], binding.get('unitId'), binding.get('nodePath')


def artifact_review(before, after, op=None, authored_nodes=None):
    """Why Balanced reviews one Artifact effect, or None for additive tracking work.

    Like a suggested Edge, registering a file or adding units and *suggested* bindings to an Artifact adds
    unconfirmed tracking and loses nothing, so it is additive work (bound Nodes must still be draft:
    non_draft_node). A confirmed binding is reviewed as a confirmed Edge is; changing or removing an existing
    binding, unit or file field, and deleting the record, are not additive. A dead/stale `condition` has no
    suggested status and hides a test from coverage, so setting or changing it is reviewed, and so is a confirmed
    binding added with a `gap` (a broken implementation stops counting as code).

    Giving, changing or removing a generated-document marker (artifact_model.generated_marker on the description)
    is reviewed too, a created record included: `inspan render --doc` then replaces the file's bytes with a View's
    rendering (or stops doing so), so the why names the file and the View.

    An authored operation (`op` carries `authoredFor`: the host AI wrote the file for a design change a person
    already approved) is the one exception: with `authored_nodes`, the Node IDs Apply rebuilt as its scope, a
    confirmed binding it adds to one of them is additive, and so is confirming a suggested binding of one of them
    (same Node, relation, unit and nodePath), and so is replacing a `deviates` binding of one of them by a
    confirmed `follows` or `implements` binding without a gap for the same Node, unit and nodePath (the file was
    edited to conform: `inspan fix --bind PATH=follows:KEY`). Outside the scope, or without both arguments, nothing
    changes.
    """
    if after is None:
        return 'deletes a registered file record'
    before = before or {}
    if after.get('condition') != before.get('condition'):
        return 'sets, changes or clears the file condition'
    was, now = generated_marker(before), generated_marker(after)
    if was != now:
        path = after.get('path') or before.get('path')
        if isinstance(now, dict):
            return (f"marks {path} as generated from View {now['viewId']}: its bytes are replaced by the View "
                    'rendering')
        if isinstance(was, dict):
            return f"marks {path} as no longer generated from View {was['viewId']}"
        return f'changes the generated-document marker of {path}'
    for key in set(before) | set(after):
        if key in ('bindings', 'units', 'revision', 'schemaVersion', 'id'):
            continue
        if key in before and after.get(key) != before[key]:
            return f'changes or removes the file record field {key}'
    units = {unit['id']: unit for unit in after.get('units', [])}
    if any(units.get(unit['id']) != unit for unit in before.get('units', [])):
        return 'changes or removes a declared unit'
    authored = (authored_nodes if op is not None and op.get('authoredFor') is not None and authored_nodes is not None
                else None)
    added = list(after.get('bindings', []))
    for binding in before.get('bindings', []):
        if binding in added:
            added.remove(binding)
            continue
        # An in-scope authored operation may replace its deviation by conformance (same Node, unit and part).
        conforming = next((item for item in added if item['status'] == 'confirmed' and 'gap' not in item
                           and item['relation'] in CONFORMING
                           and _part(item) == _part(binding)), None) \
            if (authored is not None and binding['relation'] == 'deviates' and binding['nodeId'] in authored) else None
        if conforming is not None:
            added.remove(conforming)
            continue
        # An in-scope authored operation may confirm the suggested binding; any other change is reviewed.
        confirmed = next((item for item in added if item['status'] == 'confirmed' and
                          _binding_key(item) == _binding_key(binding) and item.get('gap') == binding.get('gap')), None)
        if (authored is None or confirmed is None or binding['status'] != 'suggested'
                or binding['nodeId'] not in authored):
            return 'changes or removes an existing binding'
        added.remove(confirmed)
    confirmed = [binding for binding in added if binding['status'] != 'suggested']
    # A confirmed binding's `gap` (broken) takes the file out of coverage, as a condition does: always reviewed.
    if any('gap' in binding for binding in confirmed):
        return 'adds a confirmed binding with a gap (partial, mismatch or broken implementation)'
    if confirmed and authored is None:
        return 'adds a confirmed binding, reviewed like a confirmed Edge'
    if any(binding['nodeId'] not in authored for binding in confirmed):
        return 'adds a confirmed binding to a Node outside the scope of its authoredFor'
    return None


def _balanced_review_details(nodes, affected_ids, risks, operations, impacts, before_nodes, operation_types=None,
                             effects=None, authored_scopes=None, risk_operations=None):
    """reason -> {'operationIds', 'nodeIds', 'why'}: which operation or Node raised each Balanced reason.

    Inputs come from Apply's reconstruction, not caller-supplied classifications.
    Missing context keeps callers without it conservative. `effects` ((op, before, after) per
    operation, from Apply) lets additive suggested-only Artifact work through (artifact_review);
    without it every Artifact operation is reviewed. `authored_scopes` ({operation id: Node IDs}, rebuilt by
    Apply for the operations that carry `authoredFor`) lets in-scope authored confirmed bindings through too.
    `risk_operations` ({risk: operation IDs}, from Apply) names the operations behind each risk in `risky_change`.
    """
    found = {}

    def add(reason, op=None, node_ids=(), why=None, operation_ids=()):
        entry = found.setdefault(reason, {'operationIds': set(), 'nodeIds': set(), 'why': set()})
        if op is not None and isinstance(op.get('id'), str):  # direct callers may pass operations without IDs
            entry['operationIds'].add(op['id'])
        entry['operationIds'].update(operation_ids)
        entry['nodeIds'].update(node_ids)
        if why:
            entry['why'].add(why)

    effect_of = {op.get('id'): (before, after) for op, before, after in effects or []}
    if operation_types and 'edge.confirm' in operation_types:
        for op in operations or []:
            if op['entity'] == 'edge' and op['action'] == 'update':
                # A suggested/rejected relation becoming confirmed is not data loss, but it
                # does make a confirmed relation, which Balanced always reviews.
                before, after = effect_of.get(op.get('id'), (None, None))
                confirms = (after is None or after['status'] == 'confirmed' and
                            (before is None or before['status'] != 'confirmed'))
                add('confirmed_relationship', op if confirms else None)
    if not operations or impacts is None:
        add('incomplete_context')
    if risks:
        add('risky_change', why=', '.join(sorted(risks)),
            operation_ids=[op_id for risk in risks for op_id in (risk_operations or {}).get(risk, ())])
    for nid in sorted(affected_ids):
        if nodes[nid]['lifecycle'] != 'draft' or (nid in before_nodes and before_nodes[nid]['lifecycle'] != 'draft'):
            add('non_draft_node', node_ids=[nid])
    for item in impacts or []:
        if item['decision'] != 'none':
            add('impact_review', node_ids=[item['nodeId']])
    from .draft_hold import hold_changed
    for op, before, after in effects or []:
        if op['entity'] == 'node' and hold_changed(before, after):
            add('draft_hold', op)
    for op in operations or []:
        kind, action = op['entity'], op['action']
        if action == 'restore':
            add('node_restore' if op.get('sourceTrashId') else 'rollback', op)
            continue
        if action == 'repair':
            add('repair', op)
            continue
        if kind == 'node' and action == 'delete':
            add('risky_change', op, why='deletes a Node')
            continue
        if kind == 'node' and action == 'transition':
            add('lifecycle_transition', op)
            continue
        if kind == 'node' and action in ('create', 'update'):
            continue  # Apply derives destructive risks from actual before/after data.
        if kind == 'edge' and action == 'create':
            if op['data']['status'] == 'confirmed':
                add('confirmed_relationship', op)
            elif op['data']['status'] != 'suggested':
                add('unclassified_operation', op)
        elif kind == 'edge' and action == 'delete':
            add('risky_change', op, why='deletes an Edge')
        elif kind == 'edge' and action == 'update':
            add('relationship_update', op)
        elif kind == 'view':
            add('view_change', op)
        elif kind == 'artifact':
            if op.get('id') not in effect_of:
                add('artifact_change', op, why='Artifact change without reconstructed effects')
            else:
                why = artifact_review(*effect_of[op['id']], op, (authored_scopes or {}).get(op['id']))
                if why:
                    add('artifact_change', op, why=why)
        elif kind == 'config':
            add('config_change', op)
        elif kind == 'trash':
            continue  # Exact paired Node delete/restore supplies its review reason.
        else:
            add('unclassified_operation', op)
    return found


REASON_TEXT = {
    'non_draft_node': 'touches a Node that is not draft (before or after)',
    'confirmed_relationship': 'creates or confirms a confirmed relation',
    'relationship_update': 'changes an existing Edge',
    'view_change': 'creates, changes or deletes a View',
    'config_change': 'changes the project Config',
    'lifecycle_transition': 'transitions a Node lifecycle explicitly',
    'impact_review': 'leaves impact candidates to review (see impactAnalysis.causes)',
    'risky_change': 'deletes or overwrites design data',
    'incomplete_context': 'the policy was evaluated without operation or impact context',
    'unclassified_operation': 'contains an operation Balanced does not classify as additive',
    # Part of a prepared request's requiredBy (and so of its requestHash): the text stays as approved requests
    # carry it. What an authored operation may add is said by the operation's own `why` (artifact_review).
    'artifact_change': 'changes file tracking in a way that is not additive suggested-only work',
    'rollback': 'compensates a committed change',
    'node_restore': 'restores a trashed Node',
    'repair': 'repairs a record edited outside Core',
    'draft_hold': 'adds, changes or removes a draft hold (x-draftHold)',
}
# What _required_by adds to the risky_change and explicit_risk messages when the weakens_rule risk is among their risks.
WEAKENS_RULE_TEXT = 'changes, deprecates or deletes a rule (an L0 Node, or an L1 Node of a rule type)'


def _required_by(requirement, details, strict_layers, risk_operations=None):
    """One entry per rule that makes approval required, naming the operations and Nodes behind it."""
    rules = []
    if strict_layers:
        rules.append({'rule': 'strict_mode', 'layers': strict_layers,
                      'message': 'Strict mode always requires approval for layer(s) ' + ', '.join(strict_layers)})
    for reason in sorted(details):
        entry = details[reason]
        rule = {'rule': 'balanced_review', 'reason': reason}
        if entry['operationIds']:
            rule['operationIds'] = sorted(entry['operationIds'])
        if entry['nodeIds']:
            rule['nodeIds'] = sorted(entry['nodeIds'])
        message = f'Balanced: {REASON_TEXT.get(reason, reason)}'
        if reason == 'risky_change' and 'weakens_rule' in requirement['riskFlags']:
            message += f"; {WEAKENS_RULE_TEXT}"
        if reason == 'risky_change' and 'resolves_question' in requirement['riskFlags']:
            message += f"; {RESOLVES_QUESTION_TEXT}"
            node_ids = sorted(set(rule.get('nodeIds', ())) |
                              {item['nodeId'] for item in requirement.get('resolvedQuestions', ())})
            if node_ids:
                rule['nodeIds'] = node_ids
        if entry['why']:
            message += ' (' + '; '.join(sorted(entry['why'])) + ')'
        rule['message'] = message
        rules.append(rule)
    if requirement['explicitRiskFlags']:
        rule = {'rule': 'explicit_risk', 'risks': requirement['explicitRiskFlags']}
        operation_ids = sorted({op_id for risk in requirement['explicitRiskFlags']
                                for op_id in (risk_operations or {}).get(risk, ())})
        if operation_ids:
            rule['operationIds'] = operation_ids
        rule['message'] = 'approval.requiresExplicitApprovalFor names ' + ', '.join(requirement['explicitRiskFlags'])
        if 'weakens_rule' in requirement['explicitRiskFlags']:
            rule['message'] += f" (weakens_rule: {WEAKENS_RULE_TEXT})"
        if 'resolves_question' in requirement['explicitRiskFlags']:
            rule['message'] += f" (resolves_question: {RESOLVES_QUESTION_TEXT})"
            rule['nodeIds'] = sorted({item['nodeId'] for item in requirement.get('resolvedQuestions') or ()})
            if not rule['nodeIds']:
                del rule['nodeIds']
        rules.append(rule)
    review = requirement.get('operationReview')
    if review and (review['matched'] or not review['contextComplete']):
        rules.append({'rule': 'operation_review', 'operationTypes': review['matched'],
                      'message': ('approval.requiresExplicitApprovalForOperations names ' + ', '.join(review['matched'])
                                  if review['matched'] else 'operation classification is incomplete')})
    if requirement.get('alwaysExplicit'):
        rules.append({'rule': 'always_explicit', 'operationTypes': requirement['alwaysExplicit'],
                      'message': 'a repair is always approved by a human at a terminal'})
    terminal = [name for name in requirement.get('humanTerminal', ()) if name != 'skeleton']
    if terminal:
        rules.append({'rule': 'human_terminal', 'message': terminal_subject(terminal)
                      + ' is approved by a person at a terminal'})
    if 'skeleton_change' in requirement.get('riskFlags', ()):
        rules.append({'rule': 'skeleton_change', 'message': SKELETON_CHANGE_TEXT})
    if 'last_verifies' in requirement.get('riskFlags', ()):
        rules.append({'rule': 'last_verifies', 'message': LAST_VERIFIES_TEXT})
    if owner_human_questions(requirement):
        rules.append({'rule': 'owner_human', 'message': OWNER_HUMAN_TEXT,
                      'nodeIds': sorted({item['nodeId'] for item in owner_human_questions(requirement)})})
    if IMPORTANT_CHANGE in requirement.get('riskFlags', ()):
        rule = {'rule': 'important_change'}  # IMPORTANT_CHANGE; spelled out so the GUI label test finds it
        node_ids = sorted({item['nodeId'] for item in requirement.get('importantChanges') or ()})
        if node_ids:
            rule['nodeIds'] = node_ids
        operation_ids = sorted((risk_operations or {}).get(IMPORTANT_CHANGE, ()))
        if operation_ids:
            rule['operationIds'] = operation_ids
        rule['message'] = IMPORTANT_CHANGE_TEXT
        rules.append(rule)
    return rules


def deferral(config, requirement, operations, operation_types, open_count):
    """`{status: deferred}` or `{status: blocked, blockedBy}` for a request the policy requires approval of, under
    config approval.deferReview; None when deferReview is absent or approval is not required.

    Deferred review moves the person's look from before Apply to after it; the mode still decides what asks for
    a person (`requiredBy`). Blocked (DEFER_BLOCKS): a strict layer, an operation the person listed in
    requiresExplicitApprovalForOperations (or incomplete classification), external_deploy or schema_migration,
    destructive_change or weakens_rule under `destructive: block`, a broken x-important entry (important_change), a
    repair, any
    Config operation, a split or merge, or `open_count` (deferred ChangeSets still open) at maxOpen. The count is not part of the request, only whether
    it reached the limit.
    """
    policy = config['approval'].get('deferReview')
    if policy is None or not requirement['required']:
        return None
    blocked = set()
    if 'strict' in requirement['layerModes'].values() or requirement['effectiveMode'] == 'strict':
        blocked.add('strict_mode')
    review = requirement.get('operationReview')
    if review and (review['matched'] or not review['contextComplete']):
        blocked.add('operation_review')
    risks = set(requirement['riskFlags'])
    blocked.update(risks & {'external_deploy', 'schema_migration'})
    if policy.get('destructive', 'defer') == 'block':
        blocked.update(risks & {'destructive_change', 'weakens_rule'})
    blocked.update(risks & {IMPORTANT_CHANGE, 'skeleton_change', 'last_verifies'})
    if owner_human_questions(requirement) or 'x-inferred.owner' in requirement.get('humanTerminal', ()):
        blocked.add('owner_human')
    if requirement.get('alwaysExplicit') or any(op['action'] == 'repair' for op in operations or []):
        blocked.add('repair')
    if any(op['entity'] == 'config' for op in operations or []):
        blocked.add('config_change')
    if operation_types is None or {'node.split', 'node.merge'} & set(operation_types):
        blocked.add('restructuring')  # unclassified operations are not deferred either
    if open_count >= policy.get('maxOpen', DEFER_MAX_OPEN):
        blocked.add('queue_full')
    if blocked:
        return {'status': 'blocked', 'blockedBy': [name for name in DEFER_BLOCKS if name in blocked]}
    return {'status': 'deferred'}


# Why an AI decision may not approve a request (ai_decision `notDecidable`), in this order. Under the standard scope
# these stay a person's: any Config operation, a repair (always_explicit), external_deploy and schema_migration, a
# change that breaks a value marked important (important_change), an erasure (prepared_erasure) and the rest below.
# The `all` scope (approval.aiScope, a delegation a person activated) lifts every one of them except an operation
# classification that is incomplete (incomplete_classification), which no scope decides.
NOT_DECIDABLE = ('config_change', 'repair', 'always_explicit', 'external_deploy', 'schema_migration', 'important_change',
                 'incomplete_classification', 'erasure', 'skeleton_change', 'human_terminal', 'owner_human',
                 'last_verifies')


def ai_decision(decider, requirement, operations, kind='prepared_apply', *, scope='standard'):
    """Whether an AI decision (approvedVia ai_decision) may approve a request that requires approval: None under the
    person decider (the request does not change), else {decidable, rules, notDecidable}. `rules` names what it decides
    (the requiredBy rules: strict_mode, balanced_review reasons, explicit_risk, operation_review, important_change; and
    the blockedBy of a blocked deferral); `notDecidable` why it may not (NOT_DECIDABLE)."""
    if decider != 'ai':
        return None
    blocked = set()
    if kind == 'prepared_erasure':
        blocked.add('erasure')
    if any(op.get('entity') == 'config' for op in operations or []):
        blocked.add('config_change')
    if any(op.get('action') == 'repair' for op in operations or []):
        blocked.add('repair')
    if requirement.get('alwaysExplicit'):
        blocked.add('always_explicit')
    blocked.update(set(requirement.get('riskFlags') or ()) & {'external_deploy', 'schema_migration'})
    if IMPORTANT_CHANGE in (requirement.get('riskFlags') or ()):
        blocked.add(IMPORTANT_CHANGE)  # a value marked important is the person's unless the scope is all
    blocked.update(set(requirement.get('riskFlags') or ()) & {'skeleton_change', 'last_verifies'})
    if requirement.get('humanTerminal'):
        blocked.add('human_terminal')
    if owner_human_questions(requirement):
        blocked.add('owner_human')
    if scope == 'all':
        # A trusted, previously activated delegation changes who decides, not whether the request is valid.
        blocked.clear()
    review = requirement.get('operationReview')
    if review and not review['contextComplete']:
        blocked.add('incomplete_classification')
    rules = []
    for rule in requirement.get('requiredBy') or ():
        name = rule['rule'] + (':' + rule['reason'] if rule.get('reason') else '')
        if name not in rules:
            rules.append(name)
    for name in (requirement.get('deferral') or {}).get('blockedBy') or ():
        if 'blocked:' + name not in rules:
            rules.append('blocked:' + name)
    return {'decidable': not blocked, 'rules': rules, 'notDecidable': [name for name in NOT_DECIDABLE if name in blocked],
            **({'scope': 'all'} if scope == 'all' else {})}


def approval_requirement(config, nodes, affected_ids, risks, *, operations=None, impacts=None,
                         before_nodes=None, operation_types=None, effects=None, authored_scopes=None, explain=False,
                         risk_operations=None, open_deferred=None, decider='person', important=None,
                         questions=None, human_terminal=(), ai_scope='standard'):
    """The approval requirement; `explain` adds `requiredBy`, one entry per rule that requires it.

    `effects` ((op, before, after) per operation, from Apply) lets Balanced judge Artifact effects (artifact_review);
    `authored_scopes` ({operation id: Node IDs}, from Apply) is the scope each `authoredFor` operation was rebuilt to.
    `risk_operations` ({risk: operation IDs}, from Apply) puts `operationIds` on the `risky_change` and `explicit_risk` entries.
    `open_deferred` (Apply: the deferred ChangeSets still open) turns on `deferral` under config approval.deferReview:
    a deferred request has `required: false` and keeps its `requiredBy`. Without it (erasure, direct callers) nothing
    is deferred. `decider` (Apply: ai_decisions.effective_decider) adds `aiDecision` (ai_decision) to a request that
    requires approval under the ai decider; a Config operation that weakens the approval policy (terminal_settings:
    approval.decider to ai, deferReview on or widened, a mode lowered or an explicit risk dropped) adds `humanTerminal`
    (those settings) and makes the request required in every mode (Apply then takes only an approval typed at a
    terminal). The important_change risk (a change that breaks an x-important entry; `important`, from Apply, lists
    them as `importantChanges`) makes the request required in every mode too and never deferred; only the `all`
    AI scope lets an AI decide it (ai_decision).
    """
    policy = config['approval']
    default = policy['defaultMode']
    overrides = policy.get('layerModes', {})
    config_change = any(op['entity'] == 'config' for op in operations or [])
    # Config governs the whole project, including empty layers. Its update cannot
    # remove a stricter layer override or sidestep the project's default policy.
    layers = [f'L{i}' for i in range(7)] if config_change else sorted({nodes[nid]['layer'] for nid in affected_ids})
    modes = {layer: overrides.get(layer, default) for layer in layers}
    candidates = list(modes.values())
    if config_change or not candidates:
        candidates.append(default)
    effective = max(candidates, key=RANK.get)
    explicit_risks = set(policy.get('requiresExplicitApprovalFor', DEFAULT_EXPLICIT_RISKS))
    details = _balanced_review_details(
        nodes, affected_ids, risks, operations, impacts, before_nodes or {}, operation_types, effects, authored_scopes,
        risk_operations,
    ) if effective == 'balanced' else {}
    review_reasons = sorted(details)
    requirement = {
        'required': effective == 'strict' or bool(review_reasons) or bool(set(risks) & explicit_risks),
        'effectiveMode': effective,
        'layerModes': modes,
        'nodeIds': sorted(affected_ids),
        'riskFlags': sorted(risks),
        'explicitRiskFlags': sorted(set(risks) & explicit_risks),
    }
    if effective == 'balanced':
        requirement['balancedReviewReasons'] = review_reasons
    selected = set(policy.get('requiresExplicitApprovalForOperations', []))
    if selected:
        # A caller without classifications cannot silently bypass the operation
        # policy. Apply always reconstructs these types itself.
        detected = set(operation_types) if operation_types is not None else set()
        complete = (operation_types is not None and detected <= OPERATION_TYPES and
                    selected <= OPERATION_TYPES)
        matched = detected & selected & OPERATION_TYPES
        requirement['operationReview'] = {
            'detected': sorted(detected & OPERATION_TYPES),
            'matched': sorted(matched),
            'contextComplete': complete,
        }
        requirement['required'] = requirement['required'] or bool(matched) or not complete
    repairs = sorted({op['entity'] + '.repair' for op in operations or [] if op['action'] == 'repair'})
    if repairs:
        # A repair overwrites bytes edited outside Core: a human approves it in every mode,
        # whatever the policy or the classifications say.
        requirement['required'] = True
        requirement['alwaysExplicit'] = repairs
    after_of = {id(op): after for op, _, after in effects or []}
    settings = set(human_terminal)
    for op in operations or []:
        if op['entity'] == 'config':
            whole = _config_after(config, op, after_of.get(id(op)))
            after = whole.get('approval') or {}
            if after.get('defaultMode') in RANK:  # an unreadable patch weakens nothing here: Apply rejects it
                settings.update(terminal_settings(policy, after))
            if whole and migration_changed(config, whole):
                settings.add('migration')
    if settings:
        # A weakened approval policy is a person's at a terminal, whatever the policy says: required in every mode
        # (an autonomous project with no explicit risks included), never deferred, never an AI's.
        requirement['humanTerminal'] = sorted(settings)
        requirement['required'] = True
    if IMPORTANT_CHANGE in risks:
        # A value marked important: required in every mode; a person approves it (the GUI too), never an AI.
        requirement['required'] = True
        if important:
            requirement['importantChanges'] = [dict(item) for item in important]
    if questions:
        requirement['resolvedQuestions'] = sorted((dict(item) for item in questions),
                                                  key=lambda item: (item['nodeId'], item['field'], item['id']))
    if owner_human_questions(requirement) or {'last_verifies', 'skeleton_change'} & set(risks):
        requirement['required'] = True
    if explain:
        strict = sorted(layer for layer, mode in modes.items() if mode == 'strict')
        if effective == 'strict' and not strict:
            strict = ['default']  # a Config change is judged by the project default mode
        requirement['requiredBy'] = (_required_by(requirement, details, strict, risk_operations)
                                     if requirement['required'] else [])
    deferred = (deferral(config, requirement, operations, operation_types, open_deferred)
                if open_deferred is not None else None)
    if deferred is not None:
        requirement['deferral'] = deferred
        if deferred['status'] == 'deferred' and not requirement.get('humanTerminal'):
            requirement['required'] = False  # applied now; requiredBy is what the person reviews afterwards
    if requirement['required']:
        decision = ai_decision(decider, requirement, operations, scope=ai_scope)
        if decision is not None:
            requirement['aiDecision'] = decision
    requirement['decider'] = decider
    return requirement


def _config_after(config, op, after=None):
    """The approval section a Config operation leaves: Apply's reconstructed `after`, else its patch applied to
    `config`; {} when neither can be read."""
    if after is None:
        from .proposal_compiler import config_patch  # late: the compiler imports this module
        try:
            after = config_patch(config, op.get('patch') or [])
        except Exception:  # noqa: BLE001 - an unreadable patch turns nothing on; Apply rejects it on its own
            return {}
    return after if isinstance(after, dict) else {}


def _approval_after(config, op, after=None):
    return _config_after(config, op, after).get('approval') or {}
