"""Versioned built-in content rules shared by compilation, validation and review.

Old policy authorizes a change; final policy validates the final live model.
The catalog is package data, never a project path or remotely retrieved schema.
"""
from copy import deepcopy
from functools import lru_cache

from jsonschema import Draft202012Validator, FormatChecker

from .resources import schema_directory
from .model_store import decode_json, document_hash
from .important import STORED, ImportantError, check_important

VALIDATOR_VERSION = '0.0.1'
STATE_CHECK = {'id': 'state-transition-references', 'version': '0.0.1'}
# Built-in rules for each type of the bundled type catalog, which `inspan init` writes into a new project's
# config.json (validation.contentSchemas). The registry default (L1/domain_rule only) stays what a project without
# those entries uses, so an existing project changes only through an update_config Proposal.
NEW_PROJECT_SCHEMAS = {
    ('L1', 'domain_rule'): 'core.state-machine',
    ('L1', 'business_rule'): 'core.business-rule',
    ('L1', 'calculation'): 'core.business-rule',
    ('L1', 'permission'): 'core.permission-matrix',
    ('L1', 'policy'): 'core.policy',
}
NEW_PROJECT_LAYER_SCHEMAS = {'L2': 'core.acceptance-criteria', 'L6': 'core.acceptance-criteria'}
NEW_PROJECT_FALLBACK = 'core.description'


class ContentValidationError(ValueError):
    pass


def _load(name):
    return decode_json((schema_directory() / name).read_bytes())


def _pointer(parts):
    return ''.join('/' + str(p).replace('~', '~0').replace('/', '~1') for p in parts)


# Checks beyond JSON Schema, by fixed (id, version). Each runs only on content its schema accepted and yields
# (JSON Pointer under /content, message) for every finding.
def _state_references(content):
    states = set(content['states'])
    for i, transition in enumerate(content['transitions']):
        for end in ('from', 'to'):
            if transition[end] not in states:
                yield f'/transitions/{i}/{end}', 'transition references undefined state'


def _repeats(items, field, what):
    first = {}
    for i, item in enumerate(items):
        if field not in item:
            continue
        value = item[field]
        if value in first:
            yield f'/{what}/{i}/{field}', f'{value!r} repeats /content/{what}/{first[value]}/{field}'
        else:
            first[value] = i


def _unique_parameter_names(content):
    yield from ((pointer, 'parameter name ' + message)
                for pointer, message in _repeats(content.get('parameters', []), 'name', 'parameters'))


def _grant_references(content):
    declared = {field: set(content[plural]) for field, plural in
                (('role', 'roles'), ('action', 'actions'), ('resource', 'resources'))}
    for i, grant in enumerate(content['grants']):
        for field, names in declared.items():
            if grant[field] not in names:
                yield f'/grants/{i}/{field}', f'grant references undeclared {field} {grant[field]!r}'


def _unique_statement_ids(content):
    yield from ((pointer, 'statement id ' + message)
                for pointer, message in _repeats(content.get('statements', []), 'id', 'statements'))


CHECKS = {
    (STATE_CHECK['id'], STATE_CHECK['version']): _state_references,
    ('unique-parameter-names', '0.0.1'): _unique_parameter_names,
    ('grant-references', '0.0.1'): _grant_references,
    ('unique-statement-ids', '0.0.1'): _unique_statement_ids,
}


def new_project_bindings():
    """validation.contentSchemas for a new project: one built-in rule for every (layer, type) of the type catalog.

    domain_rule, business_rule, calculation, permission and policy (L1) have their own rules, every L2 and L6 type
    core.acceptance-criteria and every other type core.description, each at its registered version.
    """
    versions = {item['schemaId']: item['version'] for item in _load('content-registry.json')['schemas']}
    catalog = _load('type-catalog.json')['layers']
    bindings = []
    for layer in sorted(catalog):
        for kind in catalog[layer]:
            schema = NEW_PROJECT_SCHEMAS.get((layer, kind)) or NEW_PROJECT_LAYER_SCHEMAS.get(layer, NEW_PROJECT_FALLBACK)
            bindings.append({'layer': layer, 'type': kind, 'schemaId': schema, 'version': versions[schema]})
    return bindings


@lru_cache(maxsize=None)
def _bundle():
    """(catalog, validators, registry default bindings) of the bundled content rules, read once per process.

    The bundle is package data; tests/test_content_validation.py checks that every schema is valid,
    self-contained and names only known checks.
    """
    registry = _load('content-registry.json')
    catalog, validators = {}, {}
    for item in registry['schemas']:
        key = item['schemaId'], item['version']
        data = _load(item['file'])
        catalog[key] = {
            'schemaId': key[0], 'version': key[1], 'schemaHash': document_hash(data),
            'checks': deepcopy(item.get('checks', [])), 'validatorVersion': VALIDATOR_VERSION, 'schema': data,
        }
        validators[key] = Draft202012Validator(data, format_checker=FormatChecker())
    defaults = {(item['layer'], item['type']): (item['schemaId'], item['version']) for item in registry['contentSchemas']}
    return catalog, validators, defaults


@lru_cache(maxsize=None)
def _policy_validator():
    return Draft202012Validator(_load('config.schema.json')['properties']['validation'])


class ContentValidator:
    """One snapshot's resolved policy over the bundled rules (shared, read-only)."""
    def __init__(self, config=None):
        policy = (config or {}).get('validation', {})
        errors = list(_policy_validator().iter_errors(policy))
        if errors:
            raise ContentValidationError('config.json:/validation: ' + '; '.join(e.message for e in errors))
        self.unmapped = policy.get('unmappedContent', 'warn')
        # Where a new binding goes in config.json, so binding guidance can give a patch that compiles.
        self.has_validation = 'validation' in (config or {})
        self.configured_list = [(item['layer'], item['type']) for item in policy['contentSchemas']] \
            if 'contentSchemas' in policy else None
        self.catalog, self.validators, defaults = _bundle()
        self.bindings = dict(defaults)
        selected = set()
        self.configured = selected  # (layer, type) pairs config.json binds; the rest use the registry default
        for item in policy.get('contentSchemas', []):
            pair = item['layer'], item['type']
            key = item['schemaId'], item['version']
            if pair in selected:
                raise ContentValidationError(f'config.json:/validation: duplicate content binding {pair}')
            selected.add(pair)
            self.bindings[pair] = key
        for pair, key in self.bindings.items():
            if key not in self.catalog:
                raise ContentValidationError(f'config.json:/validation: unknown content schema {key} for {pair}')

    def contract(self, node):
        key = self.bindings.get((node['layer'], node['type']))
        if key is None:
            return {'validatorVersion': VALIDATOR_VERSION, 'unmappedContent': self.unmapped}
        return deepcopy({k: v for k, v in self.catalog[key].items() if k != 'schema'})

    def declares(self, node, field):
        """Whether the schema bound to this Node's (layer, type) defines the top-level content field `field`."""
        key = self.bindings.get((node.get('layer'), node.get('type')))
        return key is not None and field in self.catalog[key]['schema'].get('properties', {})

    def binding(self, node):
        """Which schema is bound to this Node's (layer, type), where the binding comes from, and how to bind one.

        Read-only guidance for `inspan content-schemas --node`: the catalog lists rules that *can* be bound,
        this says which one *is*, and whether it accepts annotation keys (`/content/x-*`).
        """
        layer, kind = node['layer'], node['type']
        key = self.bindings.get((layer, kind))
        def how():
            entry = f'{{"layer": "{layer}", "type": "{kind}", "schemaId": ..., "version": ...}}'
            # The patch that compiles for this config.json: JSON Patch creates no missing parent.
            if not self.has_validation:
                patch = f'{{"op": "add", "path": "/validation", "value": {{"contentSchemas": [{entry}]}}}}'
            elif self.configured_list is None:
                patch = f'{{"op": "add", "path": "/validation/contentSchemas", "value": [{entry}]}}'
            elif (layer, kind) in self.configured_list:
                patch = (f'{{"op": "replace", "path": "/validation/contentSchemas/'
                         f'{self.configured_list.index((layer, kind))}", "value": {entry}}}')
            else:
                patch = f'{{"op": "add", "path": "/validation/contentSchemas/-", "value": {entry}}}'
            return (f'with an update_config Proposal that adds {entry} to /validation/contentSchemas, as the change '
                    f'{patch} (a human approves it)')
        if key is None:
            return {'bound': False, 'layer': layer, 'type': kind, 'unmappedContent': self.unmapped,
                    'message': f'No content schema is bound to ({layer}, {kind}): its content is not schema-checked '
                               f'(unmappedContent: {self.unmapped}). The catalog lists the rules that can be bound; '
                               'bind one ' + how() + '.'}
        source = 'config' if (layer, kind) in self.configured else 'default'
        result = {'bound': True, 'layer': layer, 'type': kind, 'schemaId': key[0], 'version': key[1],
                  'source': source,
                  'message': f'({layer}, {kind}) is checked by {key[0]}@{key[1]} '
                             f'({"config.json validation.contentSchemas" if source == "config" else "built-in default"}).'}
        annotations = '^x-' in self.catalog[key]['schema'].get('patternProperties', {})
        result['annotations'] = annotations
        if not annotations and self.catalog[key]['schema'].get('additionalProperties') is False:
            result['message'] += ' It allows no other content keys.'
        return result

    def policy(self):
        return {'unmappedContent': self.unmapped, 'validatorVersion': VALIDATOR_VERSION,
                'bindings': [{'layer': layer, 'type': kind, **self.contract({'layer': layer, 'type': kind})}
                             for layer, kind in sorted(self.bindings)]}

    def evidence(self):
        used = sorted(set(self.bindings.values()))
        return {'policyHash': document_hash(self.policy()),
                'schemas': [deepcopy({k: v for k, v in self.catalog[key].items() if k != 'schema'}) for key in used]}

    def describe(self):
        return {'catalog': [deepcopy(self.catalog[k]) for k in sorted(self.catalog)], 'policy': self.policy()}

    def validate(self, node, before=STORED):
        """Return (per-Node content result, errors, warnings), without changing it.

        A Node that carries `x-important` is checked by important.check_important whatever its binding: an
        INVALID_IMPORTANT error line. `before` is the Node before a write (None: a new Node), so an entry the write
        adds or edits must hold its value; left out, the Node is read as stored (shapes only)."""
        marked = []
        try:
            check_important(node, before)
        except ImportantError as exc:
            marked = [str(exc)]
        contract = self.contract(node)
        key = self.bindings.get((node['layer'], node['type']))
        if key is None:
            message = f'{node["id"]}: content schema unavailable; semantic content unverified'
            result = {'status': 'failed' if marked else 'unverified', 'contract': contract}
            return (result, marked + ([message] if self.unmapped == 'error' else []),
                    [message] if self.unmapped == 'warn' else [])
        prefix = f'{node["id"]}:content'
        name = f'{key[0]}@{key[1]}'
        found = sorted(self.validators[key].iter_errors(node['content']), key=lambda e: str(list(e.path)))
        errors = [f'{prefix}:/content{_pointer(e.path)} ({name}, {e.validator}): {e.message}' for e in found]
        if not errors:
            for check in contract['checks']:
                errors += [f'{prefix}:/content{pointer} ({name}): {message}'
                           for pointer, message in CHECKS[check['id'], check['version']](node['content'])]
        errors += marked
        return {'status': 'failed' if errors else 'passed', 'contract': contract}, errors, []
