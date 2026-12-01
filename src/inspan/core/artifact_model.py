"""File registry invariants and reference slots; never read or edit application files."""
from copy import deepcopy
import re
import unicodedata

from .file_fingerprint import relative_file_path

# How a file relates to a Node. implements/verifies: the file builds or tests it. follows: the file complies
# with a rule or convention Node. deviates: the file knowingly breaks it (the binding reason says how and why).
# consumes: the file uses a contract it does not implement (an API client of an L4 contract). Dead code and
# stale tests are states of the file, not links to a Node: the Artifact's optional `condition` records them.
JUDGED = ('follows', 'deviates')  # a judgement against a rule; one file part cannot carry both for one Node
EXTRA_RELATIONS = (*JUDGED, 'consumes')  # the relations beside implements and verifies


def referenced_nodes(artifact):
    return {binding['nodeId'] for binding in artifact['bindings']}


# A generated document: a registered file whose whole `description` is this marker. Its bytes are the rendering of
# one View, written only by `inspan render --doc` (report/generated_docs.py); the Artifact binds nothing, declares no
# unit and no condition. The file extension gives the format; a file under RULES_FOLDER gets a `paths:` frontmatter.
GENERATED_PREFIX = 'inspan:generated'
GENERATED_MARKER = re.compile(r'inspan:generated view=(v_[A-Za-z0-9_-]{3,64})(?: lang=(en|ko))?')
GENERATED_FORMATS = {'.md': 'markdown', '.html': 'html'}
RULES_FOLDER = '.claude/rules/'


def generated_marker_issue(artifact):
    """(marker, issue): marker is None (no marker), 'invalid' (with the issue in words) or
    {viewId, lang, format, frontmatter} for a well-formed generated document."""
    description = (artifact or {}).get('description')
    if not isinstance(description, str) or not description.startswith(GENERATED_PREFIX):
        return None, None
    path = artifact.get('path') if isinstance(artifact.get('path'), str) else ''
    match = GENERATED_MARKER.fullmatch(description)
    if match is None:
        return 'invalid', (f"{path}: the description must be exactly 'inspan:generated view=<View ID>' with an "
                           "optional ' lang=en|ko'")
    if artifact.get('bindings') or 'units' in artifact or 'condition' in artifact:
        return 'invalid', f'{path}: a generated document binds nothing and declares no unit or condition'
    suffix = path[path.rfind('.'):].casefold() if '.' in path.rsplit('/', 1)[-1] else ''
    form = GENERATED_FORMATS.get(suffix)
    if form is None:
        return 'invalid', f'{path}: a generated document is a .md (Markdown) or .html file'
    rules = path.startswith(RULES_FOLDER)
    if rules and form != 'markdown':
        return 'invalid', f'{path}: a generated document under {RULES_FOLDER} is Markdown (.md)'
    if '-->' in path:
        return 'invalid', f'{path}: the path of a generated document cannot hold -->'
    return {'viewId': match.group(1), 'lang': match.group(2) or 'en', 'format': form, 'frontmatter': rules}, None


def generated_marker(artifact):
    """{viewId, lang, format, frontmatter} of a generated document, None for any other Artifact, or 'invalid' for
    a description that starts with GENERATED_PREFIX and is not a well-formed generated document
    (generated_marker_issue says why)."""
    return generated_marker_issue(artifact)[0]


def artifact_policy_nodes(before, after):
    """Nodes an Artifact write brings into approval policy. An update that changes only `bindings` (revision and
    updatedAt aside) brings in the Nodes of the bindings it adds, changes or removes, so an unchanged binding to a
    strict-layer Node does not make a binding-only edit strict. Any other write (create, delete, or an update of
    path, units or condition) brings in every Node either version binds: renaming a test unit too, since Core cannot
    see from the JSON that the file renamed the test with the same body."""
    if before is not None and after is not None:
        rest = lambda artifact: {key: value for key, value in artifact.items()
                                 if key not in ('bindings', 'revision', 'updatedAt')}
        if rest(before) == rest(after):
            old, new = before['bindings'], after['bindings']
            changed = [binding for binding in old if binding not in new] + [
                binding for binding in new if binding not in old]
            return {binding['nodeId'] for binding in changed}
    return {node_id for artifact in (before, after) if artifact is not None
            for node_id in referenced_nodes(artifact)}


def binding_key(binding):
    """A binding is unique per Node, relation, unit and Node path; file-wide bindings omit both."""
    return (binding['nodeId'], binding['relation'], binding.get('unitId'), binding.get('nodePath'))


def path_key(path):
    """One identity per file on case-insensitive/normalizing systems."""
    return unicodedata.normalize('NFC', relative_file_path(path)).casefold()


def shared_paths(artifacts):
    """[(path, [Artifact IDs])] of every file path more than one Artifact registers, in the order given.

    Typical after a git merge: two branches each registered the same new file under their own Artifact ID, so
    Git merged the two records cleanly. The path is the second holder's, as check_artifacts names it. An
    Artifact whose path is not a relative file path is left to check_artifacts.
    """
    holders = {}
    for artifact in artifacts:
        try:
            key = path_key(artifact['path'])
        except ValueError:
            continue
        holders.setdefault(key, []).append(artifact)
    return [(relative_file_path(found[1]['path']), [artifact['id'] for artifact in found])
            for found in holders.values() if len(found) > 1]


def _merge(kept, others):
    """(merged Artifact, {other Artifact ID: JSON Pointers of what the merge does not keep of it})."""
    result = deepcopy(kept)
    units = list(result.get('units', []))
    by_name = {(unit['kind'], unit['name']): unit for unit in units}
    bindings = list(result['bindings'])
    index = {binding_key(binding): position for position, binding in enumerate(bindings)}
    judged = {(node, unit, path): position for (node, relation, unit, path), position in index.items()
              if relation in JUDGED}
    lost = {}
    for other in others:
        missing = lost.setdefault(other['id'], [f'/{field}' for field in ('description', 'condition')
                                                if field in other and field in result and other[field] != result[field]])
        for field in ('description', 'condition'):
            if field not in result and field in other:
                result[field] = deepcopy(other[field])
        renamed = {}
        for position, unit in enumerate(other.get('units', [])):
            name = (unit['kind'], unit['name'])
            if name not in by_name:
                if any(found['id'] == unit['id'] for found in units):
                    raise ValueError(f"{kept['id']} and {other['id']} name different units by one unit ID {unit['id']}")
                by_name[name] = deepcopy(unit)
                units.append(by_name[name])
            elif unit.get('locator') != by_name[name].get('locator'):
                missing.append(f'/units/{position}/locator')
            renamed[unit['id']] = by_name[name]['id']
        for position, binding in enumerate(other['bindings']):
            binding = deepcopy(binding)
            if 'unitId' in binding:
                binding['unitId'] = renamed.get(binding['unitId'], binding['unitId'])
            key = binding_key(binding)
            part = (key[0], key[2], key[3])
            confirmed = binding['status'] == 'confirmed'
            if key in index:
                found = bindings[index[key]]
                if confirmed and found['status'] != 'confirmed':
                    bindings[index[key]] = binding
                elif found['reason'] != binding['reason']:
                    missing.append(f'/bindings/{position}/reason')
                if bindings[index[key]] is not binding and found.get('gap') != binding.get('gap'):
                    missing.append(f'/bindings/{position}/gap')  # the kept binding's gap stays, as its reason does
            elif key[1] in JUDGED and part in judged:
                # One file part cannot both follow and deviate from a Node: a confirmed judgement replaces a
                # suggested one, else the earlier-created Artifact's stays.
                found = bindings[judged[part]]
                if confirmed and found['status'] != 'confirmed':
                    del index[binding_key(found)]
                    bindings[judged[part]], index[key] = binding, judged[part]
                else:
                    missing.append(f'/bindings/{position}')
            else:
                index[key] = len(bindings)
                bindings.append(binding)
                if key[1] in JUDGED:
                    judged[part] = index[key]
    result['bindings'] = bindings
    if units:
        result['units'] = units
    return result, lost


def merge_artifacts(kept, others):
    """`kept` with the units and bindings of `others` (Artifacts that register the same file) added, in order.

    A unit of another Artifact with the kind and name of a unit already there is that unit (its bindings are
    renamed to it); any other unit is added with its ID. Bindings are the union, one per
    (nodeId, relation, unitId, nodePath): a confirmed one replaces a suggested one, else the first stays. Where
    one file part would both follow and deviate from a Node, a confirmed judgement replaces a suggested one,
    else the first stays. `description` and `condition` stay the kept Artifact's; one it lacks is taken from the
    first other that has it. id, path and revision are the kept Artifact's. Raises ValueError when two
    different units share one unit ID (only a person can settle that).
    """
    return _merge(kept, others)[0]


def merge_losses(kept, others):
    """{other Artifact ID: JSON Pointers into it} of what merge_artifacts does not keep: a description or
    condition the kept Artifact states differently, a unit's other locator, a binding's other reason, a
    judgement (follows, deviates) the kept one contradicts. Every other binding and unit is in the result."""
    return _merge(kept, others)[1]


def check_artifacts(artifacts, nodes):
    """Validate the final registry, including portable path identity collisions.

    Units are leaves inside one file: unique IDs and (kind, name) per Artifact, and a
    binding may only name a unit of its own Artifact. A binding's nodePath is not
    resolved here: Node edits may remove it, which quality reports rather than rejects.
    """
    paths = set()
    for artifact in artifacts:
        path = relative_file_path(artifact['path'])
        key = path_key(path)
        if key in paths:
            raise ValueError(f'duplicate artifact path: {path}')
        paths.add(key)
        units = artifact.get('units', [])
        unit_ids = [unit['id'] for unit in units]
        if len(unit_ids) != len(set(unit_ids)):
            raise ValueError(f'{artifact["id"]}: duplicate unit ID')
        names = [(unit['kind'], unit['name']) for unit in units]
        if len(names) != len(set(names)):
            raise ValueError(f'{artifact["id"]}: duplicate unit kind and name')
        bindings = [binding_key(item) for item in artifact['bindings']]
        if len(bindings) != len(set(bindings)):
            raise ValueError(f'{artifact["id"]}: duplicate artifact binding')
        judged = [(node, unit, path) for node, relation, unit, path in bindings if relation in JUDGED]
        if len(judged) != len(set(judged)):
            raise ValueError(f'{artifact["id"]}: one file part both follows and deviates from the same Node; '
                             'keep one, or bind the deviating unit or nodePath separately')
        missing = {item['unitId'] for item in artifact['bindings'] if 'unitId' in item} - set(unit_ids)
        if missing:
            raise ValueError(f'{artifact["id"]}: binding references missing unit {sorted(missing)[0]}')
        if not referenced_nodes(artifact) <= nodes.keys():
            raise ValueError(f'{artifact["id"]}: artifact references missing node')


# Node types a follows/deviates binding is expected to name: rules, policies and conventions of the type catalog
# (type-catalog.json). A Node of another type counts as a rule when its content declares `appliesTo` (rule_scope).
RULE_TYPES = frozenset({'principle', 'domain_rule', 'business_rule', 'policy', 'archive_policy', 'permission',
                        'design_principle', 'design_token', 'engineering_rule', 'coding_rule', 'test_policy',
                        'modeling_guideline'})
RULE_SUFFIXES = ('_rule', '_policy', '_principle', '_guideline', '_convention')


def is_rule_node(node):
    """Whether a Node reads as a rule a file follows or deviates from (RULE_TYPES, a rule-like type name, or a
    content.appliesTo). A hint for warnings only: any Node a project treats as a rule may be judged against."""
    kind = node.get('type') or ''
    content = node.get('content') if isinstance(node.get('content'), dict) else {}
    return kind in RULE_TYPES or kind.endswith(RULE_SUFFIXES) or 'appliesTo' in content


def binding_semantic_findings(artifact, nodes):
    """[(code, message)] for bindings that contradict each other or their target, in binding order. Warnings, never
    errors: the schema and check_artifacts accept them, and a project may mean them.

    - `judgement_on_non_rule`: follows/deviates names a Node that does not read as a rule (is_rule_node).
    - `implements_and_deviates`: one file part (unitId, nodePath) both implements and deviates from one Node.
    - `dead_with_code_binding`: a file whose `condition.state` is dead keeps a confirmed implements/verifies.
    `nodes` maps Node IDs to Nodes; a binding to a Node not in it is left to the reference checks.
    """
    findings = []
    path = artifact.get('path', artifact.get('id'))
    for binding in artifact.get('bindings', []):
        node = nodes.get(binding['nodeId'])
        if binding['relation'] in JUDGED and node is not None and not is_rule_node(node):
            findings.append(('judgement_on_non_rule',
                             f"{path}: {binding['relation']} names {node.get('key') or binding['nodeId']} "
                             f"({node.get('type')}), which is not a rule; implements or consumes says how the file "
                             'relates to it'))
    parts = {}
    for binding in artifact.get('bindings', []):
        parts.setdefault((binding['nodeId'], binding.get('unitId'), binding.get('nodePath')), set()).add(binding['relation'])
    for (node_id, unit, node_path), relations in parts.items():
        if {'implements', 'deviates'} <= relations:
            node = nodes.get(node_id) or {}
            where = ''.join(f' {name} {value}' for name, value in (('unit', unit), ('nodePath', node_path)) if value)
            findings.append(('implements_and_deviates',
                             f"{path}{where}: implements and deviates from {node.get('key') or node_id} at once; "
                             'bind the deviating part separately (unitId or nodePath)'))
    condition = artifact.get('condition') if isinstance(artifact.get('condition'), dict) else {}
    if condition.get('state') == 'dead':
        built = sorted({(nodes.get(b['nodeId']) or {}).get('key') or b['nodeId'] for b in artifact.get('bindings', [])
                        if b['relation'] in ('implements', 'verifies') and b.get('status') == 'confirmed'})
        if built:
            findings.append(('dead_with_code_binding',
                             f"{path}: condition dead, yet confirmed implements/verifies {', '.join(built)}; dead code "
                             'builds no Node: drop those bindings or the condition'))
    return findings


def resolve_units(value, allocate, *, patches=False):
    """Give new units Core IDs and rewrite this operation's temporary unit references.

    `value` is a create_artifact body or an update_artifact Patch list. A unit carrying
    `tempId` receives `allocate(tempId)`; bindings in the same operation may name it by
    that tempId. Temporary unit IDs never leave the operation. Raises ValueError for an
    unknown or duplicate temporary unit ID.
    """
    result = deepcopy(value)
    mapping = {}

    def units_in(item):
        if patches:
            for patch in item:
                tokens = patch['path'].split('/')[1:]
                if patch['op'] == 'remove' or not tokens or tokens[0] != 'units':
                    continue
                if len(tokens) == 1 and isinstance(patch.get('value'), list):
                    yield from (u for u in patch['value'] if isinstance(u, dict))
                elif len(tokens) == 2 and isinstance(patch.get('value'), dict):
                    yield patch['value']
        else:
            yield from (u for u in item.get('units', []) if isinstance(u, dict))

    for unit in units_in(result):
        if 'tempId' in unit:
            temp = unit.pop('tempId')
            if temp in mapping:
                raise ValueError(f'duplicate temporary unit ID: {temp}')
            if 'id' in unit:
                raise ValueError(f'unit {temp} cannot carry both id and tempId')
            mapping[temp] = unit['id'] = allocate(temp)

    def fix(binding_holder, key):
        reference = binding_holder.get(key)
        if isinstance(reference, str) and reference.startswith('tmp:'):
            if reference not in mapping:
                raise ValueError(f'unknown temporary unit ID: {reference}')
            binding_holder[key] = mapping[reference]

    if patches:
        for patch in result:
            if patch['op'] == 'remove':
                continue
            tokens = patch['path'].split('/')[1:]
            value = patch.get('value')
            if tokens == ['bindings'] and isinstance(value, list):
                for binding in value:
                    if isinstance(binding, dict):
                        fix(binding, 'unitId')
            elif tokens[:1] == ['bindings'] and len(tokens) == 2 and isinstance(value, dict):
                fix(value, 'unitId')
            elif tokens[:1] == ['bindings'] and len(tokens) == 3 and tokens[2] == 'unitId':
                fix(patch, 'value')
    else:
        for binding in result.get('bindings', []):
            if isinstance(binding, dict):
                fix(binding, 'unitId')
    return result


def _bindings_slots(bindings):
    if isinstance(bindings, list):
        for item in bindings:
            if isinstance(item, dict) and 'nodeId' in item:
                yield item, 'nodeId'


def _patch_slots(patches):
    for item in patches:
        if item['op'] == 'remove':
            continue
        tokens = item['path'].split('/')[1:]
        value = item.get('value')
        if tokens == ['bindings']:
            yield from _bindings_slots(value)
        elif tokens and tokens[0] == 'bindings':
            if len(tokens) == 2:
                yield from _bindings_slots([value])
            elif len(tokens) == 3 and tokens[2] == 'nodeId':
                yield item, 'value'


def bound_node_ids(operation):
    """Node IDs a ChangeSet Artifact operation binds: every binding of a created Artifact, and the bindings an
    update's patch adds or replaces. A deletion or a removed binding binds nothing."""
    if operation.get('action') == 'create':
        slots = _bindings_slots((operation.get('data') or {}).get('bindings'))
    elif operation.get('action') == 'update':
        slots = _patch_slots(operation.get('patch') or [])
    else:
        return set()
    return {obj[key] for obj, key in slots if isinstance(obj[key], str)}


def proposal_artifact_references(op):
    slots = (_bindings_slots(op['artifact']['bindings']) if op['action'] == 'create_artifact'
             else _patch_slots(op.get('changes', [])))
    return [obj[key] for obj, key in slots if isinstance(obj[key], str)]


def resolve_artifact(value, node_ids, *, patches=False):
    result = deepcopy(value)
    slots = _patch_slots(result) if patches else _bindings_slots(result['bindings'])
    for obj, key in slots:
        if isinstance(obj[key], str):
            obj[key] = node_ids.get(obj[key], obj[key])
    return result
