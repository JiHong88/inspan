"""Built-in content schemas for stateless rules: core.business-rule, core.permission-matrix and core.policy.

Shapes and their extra checks, the bindings `inspan init` writes for every catalog type, the catalog and
type listings that show them, and the errors validate-proposal and compile give with the exact content path
(an appliesTo glob error too). Records that carry a rule's contract (impact review, permanent erasure) pass their
schemas. An existing project keeps its config: adopting the bindings is an update_config Proposal, whatever shape
its `validation` has. The documented examples (errors, the split example, the init step) are what the code does.
Approvals are synthetic test-only records.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import re
import unittest
from pathlib import Path

from test_cli import TemporaryProject
from project_support import minimal_project
from inspan.core.content_validation import ContentValidator, new_project_bindings
from inspan.core.resources import schema_directory
from inspan.core.model_store import decode_json, read_snapshot
from inspan.core.project import init_project
from inspan.core.rule_scope import applies_to_errors
from inspan.report.view_renderer import content_tree

ROOT = Path(__file__).resolve().parents[1]
RULES = ('core.business-rule', 'core.permission-matrix', 'core.policy')
RULE_CHECKS = {'state-transition-references', 'unique-parameter-names', 'grant-references', 'unique-statement-ids'}
NEW_PROJECT = {'validation': {'contentSchemas': new_project_bindings()}}


def catalog():
    return decode_json((schema_directory() / 'type-catalog.json').read_bytes())


def node(kind, body, layer='L1'):
    return {'id': 'n_rule', 'layer': layer, 'type': kind, 'content': body}


def check_ids(value):
    """Every content check id a record names (its contracts' `checks` lists), wherever it nests them."""
    if isinstance(value, dict):
        found = {item['id'] for item in value.get('checks', []) if isinstance(item, dict) and 'id' in item}
        return found.union(*(check_ids(v) for k, v in value.items() if k != 'checks'))
    return set().union(*(check_ids(v) for v in value)) if isinstance(value, list) else set()


def doc_block(name, after, fence):
    """The first ```fence block that follows the line `after` in docs/<name>."""
    text = (ROOT / 'docs' / name).read_text(encoding='utf-8')
    return re.search(re.escape(after) + r'.*?```' + fence + r'\n(.*?)```', text, re.S).group(1)


def fee_rule(**extra):
    return {
        'description': 'Orders at or above the threshold ship free',
        'parameters': [
            {'name': 'freeShippingThreshold', 'value': 50000, 'unit': 'KRW', 'type': 'money',
             'description': 'Smallest order total that ships free'},
            {'name': 'shippingFee', 'value': 3000, 'unit': 'KRW', 'type': 'money'},
            {'name': 'vatRate', 'value': 10, 'type': 'percent'},
            {'name': 'maxItems', 'value': 20, 'type': 'integer'},
            {'name': 'appliesOnline', 'value': True, 'type': 'boolean'},
            {'name': 'region', 'value': 'KR', 'type': 'string'},
            {'name': 'startsOn', 'value': '2026-01-01', 'type': 'date'},
            {'name': 'returnWindow', 'value': 'P30D', 'type': 'duration'},
            {'name': 'tier', 'value': 'gold', 'type': 'enum', 'description': 'One of bronze, silver or gold'},
            {'name': 'note', 'value': {'any': ['json']}},
        ],
        'conditions': ['The order is paid', 'The address is domestic'],
        'formula': 'fee = 0 if orderTotal >= freeShippingThreshold else shippingFee',
        'examples': [{'given': {'orderTotal': 50000}, 'expect': 0},
                     {'given': {'orderTotal': 49999}, 'expect': {'fee': 3000}, 'note': 'Just below'},
                     {'given': {}, 'expect': None}],
        'exceptions': ['Bulky items always pay the fee'],
        'appliesTo': ['src/shipping/**', 'web/{cart,checkout}/**'],
        'x-code': {'observed': 'shipping.py'},
        **extra,
    }


def matrix(**extra):
    return {
        'description': 'Unlisted combinations are denied',
        'roles': ['admin', 'clerk'], 'actions': ['read', 'refund'], 'resources': ['order', 'invoice'],
        'grants': [{'role': 'admin', 'action': 'refund', 'resource': 'order', 'effect': 'allow'},
                   {'role': 'clerk', 'action': 'read', 'resource': 'invoice', 'effect': 'allow'},
                   {'role': 'clerk', 'action': 'refund', 'resource': 'order', 'effect': 'deny',
                    'condition': 'Above 100000 KRW'}],
        **extra,
    }


def policy(**extra):
    return {
        'description': 'How long invoices are kept',
        'statements': [{'id': 'RET-1', 'text': 'Keep invoices for five years', 'rationale': 'Tax law'},
                       {'text': 'Delete drafts after 30 days'}],
        'exceptions': ['A legal hold suspends deletion'],
        **extra,
    }


class RuleSchemaTests(unittest.TestCase):
    def setUp(self):
        self.validator = ContentValidator(NEW_PROJECT)

    def check(self, kind, body):
        result, errors, warnings = self.validator.validate(node(kind, body))
        self.assertEqual(warnings, [])
        self.assertEqual(result['status'], 'failed' if errors else 'passed')
        return errors

    def assertErrors(self, kind, body, expected):
        """Each expected (pointer, rule or message part) appears in an error naming the Node, path and schema."""
        errors = self.check(kind, body)
        schema = self.validator.bindings[('L1', kind)][0]
        for pointer, part in expected:
            with self.subTest(pointer=pointer, part=part):
                self.assertTrue(any(e.startswith(f'n_rule:content:/content{pointer} ({schema}@0.0.1') and part in e
                                    for e in errors), errors)
        return errors

    def test_full_rules_pass_and_minimal_rules_need_only_their_required_fields(self):
        for kind, body in (('business_rule', fee_rule()), ('calculation', fee_rule()), ('permission', matrix()),
                           ('policy', policy()), ('business_rule', {'description': 'Only a sentence'}),
                           ('calculation', {'description': 'x', 'formula': 'a + b'}),
                           ('permission', {'roles': ['a'], 'actions': ['b'], 'resources': ['c'], 'grants': []}),
                           ('policy', {'description': 'Only a sentence', 'statements': []})):
            with self.subTest(kind=kind, keys=sorted(body)):
                self.assertEqual(self.check(kind, body), [])

    def test_business_rule_shapes_fail_at_their_exact_path(self):
        body = fee_rule(other='prose', conditions=['', 'ok'], formula=' ', exceptions='one')
        body['parameters'] += [{'name': 'Free shipping', 'value': 1}, {'name': 'noValue'},
                               {'name': 'extra', 'value': 1, 'scale': 2}, {'name': 'kind', 'value': 1, 'type': 'float'}]
        body['examples'] += [{'expect': 1}, {'given': 'orderTotal=1', 'expect': 1}, {'given': {}, 'expected': 1},
                             {'given': {'orderTotal': 1}}]
        body['appliesTo'] = ['src/**', 'every checkout file', 'src/**']
        self.assertErrors('business_rule', body, [
            ('', "'other' does not match any of the regexes: '^x-'"),
            ('/conditions/0', 'minLength'), ('/formula', 'pattern'), ('/exceptions', "is not of type 'array'"),
            ('/parameters/10/name', 'pattern'), ('/parameters/11', "'value' is a required property"),
            ('/parameters/12', "'scale' was unexpected"), ('/parameters/13/type', 'enum'),
            ('/examples/3', "'given' is a required property"), ('/examples/4/given', "is not of type 'object'"),
            ('/examples/5', "'expected' was unexpected"), ('/examples/6', "'expect' is a required property"),
            ('/appliesTo/1', 'pattern'), ('/appliesTo', 'uniqueItems'),
        ])
        for value in ([], ['src/**'] * 2, [f'src/{n}/**' for n in range(101)], 'src/**'):
            with self.subTest(appliesTo=value):
                self.assertTrue(self.check('business_rule', fee_rule(appliesTo=value)))
        self.assertErrors('business_rule', {'formula': 'a + b'}, [('', "'description' is a required property")])

    def test_applies_to_errors_point_at_each_pattern_and_leave_the_list_shape_to_a_schema_that_defines_it(self):
        value = ['src/**', 'src/**', 'has space', 7, '', '/abs/**', 'src/[a-z]/**']
        found = applies_to_errors(value)
        self.assertEqual([pointer for pointer, _ in found], ['/1', '/2', '/3', '/4', '/5', '/6'])
        self.assertEqual(found[0], ('/1', "'src/**' repeats /content/appliesTo/0"))
        self.assertIn('whitespace', found[1][1])
        self.assertEqual([message for _, message in found[2:4]],
                         ['7: a pattern is a non-blank string', "'': a pattern is a non-blank string"])
        # The schema reports repeats, non-strings, blanks and whitespace; the glob syntax is still checked here.
        self.assertEqual(applies_to_errors(value, glob_only=True), found[4:])
        for shape in ([], 'src/**', None, [f'src/{n}/**' for n in range(101)]):
            with self.subTest(shape=shape):
                self.assertEqual(len(applies_to_errors(shape)), 1)
                self.assertEqual(applies_to_errors(shape, glob_only=True), [])

    def test_a_declared_parameter_type_fixes_the_json_type_of_its_value(self):
        for kind, bad, good in (('number', '10', 1.5), ('percent', '10%', 10), ('integer', 1.5, 3),
                                ('boolean', 'yes', False), ('string', 7, 'KR'), ('date', '2026-02-30', '2026-02-28'),
                                ('date', 20260101, '2026-12-31')):
            with self.subTest(type=kind, value=bad):
                parameters = [{'name': 'p', 'value': bad, 'type': kind}]
                self.assertErrors('calculation', {'description': 'x', 'parameters': parameters},
                                  [('/parameters/0/value', '')])
                parameters[0]['value'] = good
                self.assertEqual(self.check('calculation', {'description': 'x', 'parameters': parameters}), [])
        # money, duration and enum have no single JSON shape, and an undeclared type checks nothing.
        for kind in ('money', 'duration', 'enum', None):
            for value in (50000, '50,000 KRW', ['a', 'b'], {'amount': 1}, None):
                parameter = {'name': 'p', 'value': value, **({'type': kind} if kind else {})}
                with self.subTest(type=kind, value=value):
                    self.assertEqual(self.check('business_rule', {'description': 'x', 'parameters': [parameter]}), [])

    def test_parameter_names_are_unique_and_the_repeat_is_named_at_its_own_path(self):
        body = {'description': 'x', 'parameters': [{'name': 'rate', 'value': 1}, {'name': 'fee', 'value': 2},
                                                   {'name': 'rate', 'value': 3}, {'name': 'rate', 'value': 4}]}
        errors = self.check('calculation', body)
        self.assertEqual(errors, [
            "n_rule:content:/content/parameters/2/name (core.business-rule@0.0.1): parameter name 'rate' repeats "
            '/content/parameters/0/name',
            "n_rule:content:/content/parameters/3/name (core.business-rule@0.0.1): parameter name 'rate' repeats "
            '/content/parameters/0/name',
        ])
        # Names differ by case; example inputs are not parameter references and are never matched against them.
        body = {'description': 'x', 'parameters': [{'name': 'rate', 'value': 1}, {'name': 'Rate', 'value': 2}],
                'examples': [{'given': {'rate': 5, 'orderTotal': 1, 'unknownInput': True}, 'expect': 1}]}
        self.assertEqual(self.check('calculation', body), [])

    def test_extra_checks_run_only_on_content_the_schema_accepted(self):
        body = {'description': 'x', 'parameters': [{'name': 'rate', 'value': 1}, {'name': 'rate', 'value': 'x',
                                                                                  'type': 'number'}]}
        errors = self.check('business_rule', body)
        self.assertEqual(len(errors), 1)
        self.assertIn('/content/parameters/1/value (core.business-rule@0.0.1, type)', errors[0])
        errors = self.check('permission', matrix(grants=[{'role': 'nobody', 'action': 'read', 'resource': 'order',
                                                          'effect': 'maybe'}]))
        self.assertEqual(len(errors), 1)
        self.assertIn('/content/grants/0/effect (core.permission-matrix@0.0.1, enum)', errors[0])

    def test_permission_matrix_grants_name_only_declared_roles_actions_and_resources(self):
        grants = matrix()['grants'] + [
            {'role': 'editor', 'action': 'read', 'resource': 'order', 'effect': 'allow'},
            {'role': 'admin', 'action': 'delete', 'resource': 'invoices', 'effect': 'deny'},
            {'role': 'Admin', 'action': 'read', 'resource': 'order', 'effect': 'allow'},
        ]
        errors = self.check('permission', matrix(grants=grants))
        name = 'n_rule:content:/content/grants/{} (core.permission-matrix@0.0.1): grant references undeclared {} {!r}'
        self.assertEqual(errors, [name.format('3/role', 'role', 'editor'), name.format('4/action', 'action', 'delete'),
                                  name.format('4/resource', 'resource', 'invoices'),
                                  name.format('5/role', 'role', 'Admin')])

    def test_permission_matrix_shapes_fail_at_their_exact_path(self):
        grant = {'role': 'admin', 'action': 'read', 'resource': 'order', 'effect': 'allow'}
        self.assertErrors('permission', {'roles': [], 'actions': ['read', 'read'], 'resources': [' '],
                                         'grants': [grant, grant, {**grant, 'condition': ''}, {**grant, 'when': 'x'},
                                                    {'role': 'admin', 'action': 'read', 'resource': 'order'}],
                                         'description': '', 'notes': 1}, [
            ('/roles', 'minItems'), ('/actions', 'uniqueItems'), ('/resources/0', 'pattern'),
            ('/grants', 'uniqueItems'), ('/grants/2/condition', 'minLength'), ('/grants/3', "'when' was unexpected"),
            ('/grants/4', "'effect' is a required property"), ('/description', 'minLength'), ('', "'notes'"),
        ])
        for field in ('roles', 'actions', 'resources', 'grants'):
            body = matrix()
            del body[field]
            with self.subTest(missing=field):
                self.assertErrors('permission', body, [('', f"'{field}' is a required property")])
        body = matrix()
        del body['description']
        self.assertEqual(self.check('permission', body), [], 'description is optional in a permission matrix')

    def test_policy_statement_ids_are_unique_tokens(self):
        statements = [{'id': 'RET-1', 'text': 'a'}, {'text': 'b'}, {'text': 'c'}, {'id': 'RET-1', 'text': 'd'}]
        self.assertEqual(self.check('policy', policy(statements=statements)), [
            "n_rule:content:/content/statements/3/id (core.policy@0.0.1): statement id 'RET-1' repeats "
            '/content/statements/0/id'])
        self.assertErrors('policy', policy(statements=[{'id': 'RET 1', 'text': 'a'}, {'id': 'x'}, {'text': 'b', 'why': 1}],
                                           exceptions=[''], appliesTo=[]), [
            ('/statements/0/id', 'pattern'), ('/statements/1', "'text' is a required property"),
            ('/statements/2', "'why' was unexpected"), ('/exceptions/0', 'minLength'), ('/appliesTo', 'minItems'),
        ])
        self.assertErrors('policy', {'statements': []}, [('', "'description' is a required property")])

    def test_annotation_keys_are_accepted_and_reported_by_the_binding(self):
        for kind, body in (('business_rule', fee_rule()), ('permission', matrix(**{'x-gap': 'x'})),
                           ('policy', policy(**{'x-observed': [1, 2]}))):
            with self.subTest(kind=kind):
                self.assertEqual(self.check(kind, body), [])
                binding = self.validator.binding(node(kind, body))
                self.assertEqual((binding['bound'], binding['source'], binding['annotations']), (True, 'config', True))

    def test_catalog_lists_every_schema_with_its_checks(self):
        catalog_entries = {item['schemaId']: item for item in ContentValidator().describe()['catalog']}
        self.assertEqual(sorted(catalog_entries), ['core.acceptance-criteria', 'core.business-rule', 'core.description',
                                                   'core.permission-matrix', 'core.policy', 'core.state-machine'])
        self.assertEqual({key: [check['id'] for check in catalog_entries[key]['checks']] for key in RULES},
                         {'core.business-rule': ['unique-parameter-names'], 'core.permission-matrix': ['grant-references'],
                          'core.policy': ['unique-statement-ids']})
        for key in RULES:
            schema = catalog_entries[key]['schema']
            self.assertEqual((catalog_entries[key]['version'], schema['additionalProperties']), ('0.0.1', False))
            self.assertIn('^x-', schema['patternProperties'])
            self.assertIn('appliesTo', schema['properties'])

    def test_the_registry_default_and_existing_policies_are_unchanged(self):
        # A project without validation still binds only L1/domain_rule, with the same evidence as before.
        validator = ContentValidator()
        self.assertEqual(sorted(validator.bindings), [('L1', 'domain_rule')])
        self.assertEqual([item['schemaId'] for item in validator.evidence()['schemas']], ['core.state-machine'])
        for kind in ('business_rule', 'calculation', 'permission', 'policy'):
            result, errors, warnings = validator.validate(node(kind, {'free': 'form'}))
            self.assertEqual((result['status'], errors, len(warnings)), ('unverified', [], 1))


class NewProjectBindingTests(unittest.TestCase):
    def test_every_catalog_type_gets_one_rule_by_the_documented_mapping(self):
        bindings = new_project_bindings()
        layers = catalog()['layers']
        self.assertEqual([(b['layer'], b['type']) for b in bindings],
                         [(layer, kind) for layer in sorted(layers) for kind in layers[layer]])
        self.assertEqual({b['version'] for b in bindings}, {'0.0.1'})
        special = {('L1', 'domain_rule'): 'core.state-machine', ('L1', 'business_rule'): 'core.business-rule',
                   ('L1', 'calculation'): 'core.business-rule', ('L1', 'permission'): 'core.permission-matrix',
                   ('L1', 'policy'): 'core.policy'}
        for item in bindings:
            pair = item['layer'], item['type']
            expected = special.get(pair) or ('core.acceptance-criteria' if pair[0] in ('L2', 'L6') else 'core.description')
            with self.subTest(pair=pair):
                self.assertEqual(item['schemaId'], expected)
        self.assertIn(('L6', 'feature_spec'), {(b['layer'], b['type']) for b in bindings}, 'aliases are types too')
        self.assertEqual(ContentValidator(NEW_PROJECT).configured, {(b['layer'], b['type']) for b in bindings})

    def test_type_catalog_lists_the_rule_types_with_a_description_for_every_type(self):
        data = catalog()
        for kind in ('business_rule', 'calculation', 'permission', 'policy'):
            self.assertIn(kind, data['layers']['L1'])
        listed = [kind for kinds in data['layers'].values() for kind in kinds]
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(sorted(data['descriptions']), sorted(listed))
        for kind, text in data['descriptions'].items():
            with self.subTest(kind=kind):
                self.assertTrue(text.strip() and len(text) <= 100 and not text.endswith('.'), text)


class InitBindingJourney(TemporaryProject):
    def proposal(self, name, *operations):
        return self.save(name + '.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_rules_' + name,
            'status': 'ready', 'summary': 'Synthetic rule content fixture', 'questions': [], 'operations': list(operations)})

    @staticmethod
    def create(temp, kind, body, layer='L1'):
        return {'opId': 'op_' + temp, 'action': 'create_node', 'tempId': 'tmp:' + temp, 'basis': 'user_explicit',
                'reason': 'Synthetic rule fixture', 'node': {'layer': layer, 'type': kind, 'title': temp, 'content': body}}

    @staticmethod
    def operation(op_id, action, **fields):
        return {'opId': op_id, 'action': action, 'basis': 'user_explicit', 'reason': 'Synthetic rule fixture', **fields}

    def apply(self, name, request):
        """Apply a prepared request with a synthetic test-only approval."""
        approval = self.save(name + '-approval.json', {
            'status': 'approved', 'requestHash': request['requestHash'],
            'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-11-16T12:00:00Z'})
        result = json.loads(self.execute('apply', self.save(name + '-request.json', request), '--approval', approval).stdout)
        self.assertEqual(result['status'], 'applied')
        return result

    def commit(self, name, *operations):
        """compile, prepare and apply one Proposal; returns (temporary IDs, ChangeSet ID)."""
        plan = json.loads(self.execute('compile', self.proposal(name, *operations)).stdout)
        request = json.loads(self.execute('prepare', self.save(name + '-plan.json', plan)).stdout)
        return plan['compileInfo']['temporaryIds'], self.apply(name, request)['changeSetId']


class InitBindingTests(InitBindingJourney):
    def test_every_mode_and_preset_writes_the_same_bindings_and_lists_them(self):
        for args in ((), ('--mode', 'strict'), ('--mode', 'autonomous'), ('--preset', 'greenfield')):
            with self.subTest(args=args):
                app = self.directory / ('app' + '-'.join(args))
                app.mkdir()
                result = json.loads(self.execute('init', app, *args).stdout)
                self.assertEqual(result['config']['validation'], {'contentSchemas': new_project_bindings()})
                written = json.loads((app / '.inspan/config.json').read_text(encoding='utf-8'))
                self.assertEqual(written['validation'], result['config']['validation'])
                self.assertEqual(json.loads(self.execute('validate', '--project', app).stdout)['status'], 'passed')
        self.assertEqual(init_project(self.directory, name='api')['config']['validation']['contentSchemas'],
                         new_project_bindings())
        listed = json.loads(self.execute('content-schemas').stdout)
        self.assertTrue(set(RULES) <= {item['schemaId'] for item in listed['catalog']})
        bound = {(item['layer'], item['type']): item['schemaId'] for item in listed['policy']['bindings']}
        self.assertEqual(bound, {(b['layer'], b['type']): b['schemaId'] for b in new_project_bindings()})
        effective = json.loads(self.execute('config', '--effective').stdout)['effective']['validation']
        self.assertEqual(len(effective['contentSchemas']), len(new_project_bindings()))

    def test_types_shows_descriptions_and_the_bound_rule_of_each_l1_type(self):
        self.execute('init')
        before = read_snapshot(self.store)
        rows = {row['type']: row for row in json.loads(self.execute('types', '--layer', 'L1').stdout)['layers']['L1']}
        self.assertEqual({kind: rows[kind]['contentSchema'] for kind in ('domain_rule', 'business_rule', 'calculation',
                                                                         'permission', 'policy', 'glossary')},
                         {'domain_rule': 'core.state-machine@0.0.1', 'business_rule': 'core.business-rule@0.0.1',
                          'calculation': 'core.business-rule@0.0.1', 'permission': 'core.permission-matrix@0.0.1',
                          'policy': 'core.policy@0.0.1', 'glossary': 'core.description@0.0.1'})
        self.assertEqual(rows['permission']['description'], catalog()['descriptions']['permission'])
        self.assertEqual(read_snapshot(self.store), before, 'types and content-schemas are read-only')

    def test_validate_proposal_and_compile_reject_invalid_rule_content_with_exact_paths(self):
        self.execute('init')
        fee = fee_rule()
        fee['parameters'][2]['value'] = '10%'
        fee['parameters'].append({'name': 'shippingFee', 'value': 1})
        grants = matrix()['grants'] + [{'role': 'editor', 'action': 'read', 'resource': 'order', 'effect': 'allow'}]
        proposal = self.proposal('bad', self.create('fee', 'calculation', fee),
                                 self.create('access', 'permission', matrix(grants=grants)),
                                 self.create('keep', 'policy', policy(statements=[{'id': 'P1', 'text': 'a'},
                                                                                  {'id': 'P1', 'text': 'b'}])),
                                 self.create('story', 'user_story', {'description': 'No criteria'}, layer='L2'))
        before = read_snapshot(self.store)
        report = json.loads(self.execute('validate-proposal', proposal, code=1).stdout)
        self.assertEqual(report['status'], 'failed')
        self.assertEqual(sorted(report['errors']), sorted([
            "op_access: tmp:access:content:/content/grants/3/role (core.permission-matrix@0.0.1): "
            "grant references undeclared role 'editor'",
            "op_fee: tmp:fee:content:/content/parameters/2/value (core.business-rule@0.0.1, type): "
            "'10%' is not of type 'number'",
            "op_keep: tmp:keep:content:/content/statements/1/id (core.policy@0.0.1): statement id 'P1' repeats "
            "/content/statements/0/id",
            "op_story: tmp:story:content:/content (core.acceptance-criteria@0.0.1, required): "
            "'acceptanceCriteria' is a required property",
        ]))
        failed = self.execute('compile', proposal, code=2)
        error = json.loads(failed.stderr)['error']
        self.assertEqual(error['code'], 'COMPILE_ERROR')
        self.assertIn('/content/parameters/2/value (core.business-rule@0.0.1, type)', error['message'])
        # The duplicate parameter name is checked once the schema passes.
        fee['parameters'][2]['value'] = 10
        report = json.loads(self.execute('validate-proposal', self.proposal('dup', self.create('fee', 'calculation', fee)),
                                         code=1).stdout)
        self.assertEqual(report['errors'], [
            "op_fee: tmp:fee:content:/content/parameters/10/name (core.business-rule@0.0.1): parameter name "
            "'shippingFee' repeats /content/parameters/1/name"])
        self.assertEqual(read_snapshot(self.store), before, 'validate-proposal and a failed compile write nothing')

    def test_valid_rules_compile_apply_and_render(self):
        self.execute('init', '--mode', 'autonomous')
        proposal = self.proposal('good', self.create('fee', 'calculation', fee_rule()),
                                 self.create('access', 'permission', matrix()), self.create('keep', 'policy', policy()))
        report = json.loads(self.execute('validate-proposal', proposal).stdout)
        self.assertEqual((report['status'], report['errors']), ('passed', []))
        plan = json.loads(self.execute('compile', proposal).stdout)
        ids = plan['compileInfo']['temporaryIds']
        request = json.loads(self.execute('prepare', self.save('plan.json', plan)).stdout)
        self.assertFalse(request['approvalRequirement']['required'])
        used = {item['schemaId'] for item in request['contentValidation']['schemas']}
        self.assertTrue(set(RULES) <= used)
        self.assertEqual(json.loads(self.execute('apply', self.save('request.json', request)).stdout)['status'], 'applied')
        checked = json.loads(self.execute('content-schemas', '--node', ids['tmp:fee']).stdout)['node']
        self.assertEqual((checked['contentValidation']['status'], checked['errors']), ('passed', []))
        self.assertEqual(checked['contentValidation']['contract']['checks'],
                         [{'id': 'unique-parameter-names', 'version': '0.0.1'}])
        self.assertEqual(json.loads(self.execute('validate').stdout)['status'], 'passed')
        rules = json.loads(self.execute('rules').stdout)
        self.assertIn(ids['tmp:fee'], json.dumps(rules), 'a business rule with appliesTo is a scoped rule')
        checked = json.loads(self.execute('content-schemas', '--node', ids['tmp:access']).stdout)['node']
        self.assertEqual(checked['contentValidation']['contract']['checks'], [{'id': 'grant-references', 'version': '0.0.1'}])


    def test_an_applies_to_glob_error_names_the_node_and_the_pattern_path(self):
        self.execute('init')
        before = read_snapshot(self.store)
        proposal = self.proposal('scope', self.create('scope', 'business_rule', {'description': 'x',
                                                                                 'appliesTo': ['src/**', 'src/[a-z]/**']}),
                                 self.create('empty', 'policy', {'description': 'x', 'appliesTo': []}),
                                 self.create('coding', 'coding_rule', {'description': 'x', 'appliesTo': []}, layer='L5'))
        report = json.loads(self.execute('validate-proposal', proposal, code=1).stdout)
        self.assertEqual(report['errors'], [
            "op_scope: tmp:scope:content:/content/appliesTo/1 (rule scope): 'src/[a-z]/**': a character class such as "
            "[a-z] is not supported; [ ] are literal path characters",
            # core.description defines no appliesTo, so the rule scope check reports the list's shape ...
            'op_coding: tmp:coding:content:/content/appliesTo (rule scope): must be a non-empty list of path globs '
            'such as ["src/**/*.ts"]',
            # ... and a rule schema that defines appliesTo reports it once, as its own error.
            'op_empty: tmp:empty:content:/content/appliesTo (core.policy@0.0.1, minItems): [] should be non-empty',
        ])
        error = json.loads(self.execute('compile', proposal, code=2).stderr)['error']
        self.assertEqual(error['code'], 'COMPILE_ERROR')
        self.assertIn('op_scope: tmp:scope:content:/content/appliesTo/1 (rule scope)', error['message'])
        self.assertEqual(read_snapshot(self.store), before, 'validate-proposal and a failed compile write nothing')
        # An update names the stored Node; a repeat in a list no schema shapes points at the repeat.
        ids, _ = self.commit('rules', self.create('fee', 'calculation', fee_rule()),
                             self.create('guide', 'coding_rule', {'description': 'x', 'appliesTo': ['src/**']}, layer='L5'))
        fee, guide = ids['tmp:fee'], ids['tmp:guide']
        widen = self.proposal('widen', self.operation('op_widen', 'update_node', nodeId=fee, expectedRevision=1, changes=[
            {'op': 'add', 'path': '/content/appliesTo/-', 'value': 'web/@(a|b)/**'}]),
            self.operation('op_repeat', 'update_node', nodeId=guide, expectedRevision=1, changes=[
                {'op': 'add', 'path': '/content/appliesTo/-', 'value': 'src/**'}]))
        self.assertEqual(json.loads(self.execute('validate-proposal', widen, code=1).stdout)['errors'], [
            f"op_widen: {fee}:content:/content/appliesTo/2 (rule scope): 'web/@(a|b)/**': extglob such as @(a|b) is not "
            'supported; write {a,b}',
            f"op_repeat: {guide}:content:/content/appliesTo/1 (rule scope): 'src/**' repeats /content/appliesTo/0",
        ])

    def test_an_impact_review_of_a_rule_records_both_rule_contracts(self):
        self.execute('init')
        ids, _ = self.commit('rules', self.create('access', 'permission', matrix()), self.create('keep', 'policy', policy()),
                             self.operation('op_link', 'link_nodes', **{'from': 'tmp:keep', 'to': 'tmp:access',
                                                                       'type': 'depends_on'}))
        access, keep = ids['tmp:access'], ids['tmp:keep']
        _, source = self.commit('revise', self.operation('op_revise', 'update_node', nodeId=access, expectedRevision=1,
                                                         changes=[{'op': 'add', 'path': '/content/actions/-',
                                                                   'value': 'cancel'}]))
        item = json.loads(self.execute('impact-review', 'show', source).stdout)['items'][0]
        self.assertEqual((item['nodeId'], item['state']), (keep, 'unreviewed'))
        path = self.directory / 'review.json'
        request = json.loads(self.execute('impact-review', 'prepare', source, keep, '--out', path).stdout)
        request['assessment'] = {
            'actor': {'kind': 'agent', 'name': 'test-only reviewer'}, 'disposition': 'no_change',
            'reason': 'Synthetic review evidence', 'followUpChangeSetIds': [],
            'evidence': [{'reference': 'test:review', 'description': 'Synthetic inspected policy'}],
            'validation': {scope: {'status': 'unverified', 'evidence': []} for scope in ('semantic', 'implementation')},
        }
        self.save('review.json', request)
        result = json.loads(self.execute('impact-review', 'record', path).stdout)
        self.assertEqual(result['status'], 'recorded')
        # The record's context holds the contracts of the changed permission and the reviewed policy (its schema allows them).
        self.assertEqual(check_ids(result['record']['context']), {'grant-references', 'unique-statement-ids'})
        item = json.loads(self.execute('impact-review', 'show', source).stdout)['items'][0]
        self.assertEqual(item['state'], 'current')

    def test_permanent_erasure_of_a_permission_node_carries_every_rule_check(self):
        self.execute('init')
        ids, _ = self.commit('access', self.create('access', 'permission', matrix()))
        access = ids['tmp:access']
        request = json.loads(self.execute('delete', access, '--permanent').stdout)
        self.assertEqual(request['kind'], 'prepared_erasure')
        self.assertEqual(check_ids(request['contentValidation']), RULE_CHECKS, 'every bound rule is evidence')
        result = self.apply('erase', request)
        self.assertEqual(json.loads(self.execute('erasure', result['erasureId']).stdout)['status'], 'applied')
        self.execute('get', access, code=2)
        self.assertEqual(json.loads(self.execute('validate').stdout)['status'], 'passed')


class GenericDisplayTests(unittest.TestCase):
    def test_rule_content_draws_as_lead_tables_lists_and_items(self):
        def kinds(body):
            parts = content_tree(body)
            group = parts[-1]
            return parts[0][0], {key: block[0] for key, block in group[3]}, [key for key, _ in group[2]]
        lead, blocks, scalars = kinds(fee_rule())
        self.assertEqual(lead, 'lead')
        self.assertEqual((blocks['parameters'], blocks['examples'], blocks['conditions'], blocks['appliesTo']),
                         ('items', 'items', 'list', 'list'))
        self.assertIn('formula', blocks.keys() | set(scalars))
        lead, blocks, _ = kinds(matrix())
        self.assertEqual((lead, blocks['grants'], blocks['roles']), ('lead', 'table', 'tags'))
        lead, blocks, _ = kinds(policy())
        self.assertEqual((lead, blocks['statements'], blocks['exceptions']), ('lead', 'table', 'list'))


class AdoptionTests(InitBindingJourney):
    """An existing project keeps its config; binding the rule schemas is one update_config Proposal."""

    def setUp(self):
        super().setUp()
        self.store = minimal_project(self)
        self.directory = self.store.parent
        stored = {'schemaVersion': '0.0.1', 'id': 'n_rule_001', 'key': 'DOM-901', 'layer': 'L1', 'type': 'business_rule',
                  'title': 'Late fee', 'revision': 1, 'lifecycle': 'draft',
                  'content': {'description': 'A late fee applies', 'rate': '5%'}}
        (self.store / 'model/nodes/n_rule_001.json').write_text(json.dumps(stored), encoding='utf-8')

    def bind(self, *more):
        bindings = [b for b in new_project_bindings() if b['layer'] == 'L1' and b['schemaId'] in RULES]
        return self.proposal('adopt', {
            'opId': 'op_bind', 'action': 'update_config', 'expectedRevision': 1, 'basis': 'user_explicit',
            'reason': 'Bind the rule-shaped content schemas new projects use',
            'changes': [{'op': 'add', 'path': '/validation', 'value': {'contentSchemas': bindings}}]}, *more)

    def test_existing_config_is_untouched_and_unbound_rule_content_stays_unverified(self):
        config = json.loads(self.execute('config').stdout)
        self.assertNotIn('validation', config)
        checked = json.loads(self.execute('content-schemas', '--node', 'n_rule_001').stdout)['node']
        self.assertEqual((checked['binding']['bound'], checked['contentValidation']['status']), (False, 'unverified'))
        self.assertIn('/validation', checked['binding']['message'])

    def test_the_documented_patch_fits_each_shape_of_validation(self):
        """content-schemas.md: no validation → add /validation; validation without contentSchemas → add the list;
        a list → add /-. The binding message gives the same patch."""
        binding = {'layer': 'L1', 'type': 'policy', 'schemaId': 'core.policy', 'version': '0.0.1'}
        domain = {'layer': 'L1', 'type': 'domain_rule', 'schemaId': 'core.state-machine', 'version': '0.0.1'}
        config_path = self.store / 'config.json'
        original = json.loads(config_path.read_text(encoding='utf-8'))
        for validation, path, value in ((None, '/validation', {'contentSchemas': [binding]}),
                                        ({'unmappedContent': 'warn'}, '/validation/contentSchemas', [binding]),
                                        ({'contentSchemas': [domain]}, '/validation/contentSchemas/-', binding)):
            config = dict(original, **({'validation': validation} if validation else {}))
            config_path.write_text(json.dumps(config), encoding='utf-8')
            with self.subTest(validation=validation):
                message = json.loads(self.execute('content-schemas', '--node', 'n_rule_001').stdout)['node']['binding']
                self.assertIn(f'"path": "{path}"', message['message'])
                adopt = self.proposal('adopt', {
                    'opId': 'op_bind', 'action': 'update_config', 'expectedRevision': 1, 'basis': 'user_explicit',
                    'reason': 'Bind the policy schema', 'changes': [{'op': 'add', 'path': path, 'value': value}]})
                self.assertEqual(json.loads(self.execute('validate-proposal', adopt).stdout)['errors'], [])
        # A validation object without contentSchemas has no list to append to.
        config_path.write_text(json.dumps(dict(original, validation={'unmappedContent': 'warn'})), encoding='utf-8')
        append = self.proposal('append', {
            'opId': 'op_bind', 'action': 'update_config', 'expectedRevision': 1, 'basis': 'user_explicit',
            'reason': 'Bind the policy schema', 'changes': [{'op': 'add', 'path': '/validation/contentSchemas/-',
                                                            'value': binding}]})
        errors = json.loads(self.execute('validate-proposal', append, code=1).stdout)['errors']
        self.assertTrue(any('parent path absent: /validation/contentSchemas/-' in e for e in errors), errors)

    def test_adopting_the_bindings_checks_stored_nodes_and_compiles_with_their_fix(self):
        report = json.loads(self.execute('validate-proposal', self.bind(), code=1).stdout)
        self.assertEqual(report['errors'], [
            "n_rule_001:content:/content (core.business-rule@0.0.1, additionalProperties): "
            "'rate' does not match any of the regexes: '^x-'"])
        self.assertIn('COMPILE_ERROR', self.execute('compile', self.bind(), code=2).stderr)
        fix = {'opId': 'op_fix', 'action': 'update_node', 'nodeId': 'n_rule_001', 'expectedRevision': 1,
               'basis': 'user_explicit', 'reason': 'Move the rate into a parameter', 'changes': [
                   {'op': 'remove', 'path': '/content/rate'},
                   {'op': 'add', 'path': '/content/parameters', 'value': [{'name': 'rate', 'value': 5, 'type': 'percent'}]}]}
        proposal = self.bind(fix)
        self.assertEqual(json.loads(self.execute('validate-proposal', proposal).stdout)['errors'], [])
        plan = json.loads(self.execute('compile', proposal).stdout)
        request = json.loads(self.execute('prepare', self.save('plan.json', plan)).stdout)
        requirement = request['approvalRequirement']
        self.assertTrue(requirement['required'], 'a Config change follows the approval policy')
        self.assertNotIn('schema_migration', requirement['riskFlags'], 'adding bindings is not a migration')


class DocumentedExampleTests(InitBindingJourney):
    """The examples the docs give run as shown in a project made by `inspan init`."""

    def test_the_content_error_example_is_what_validate_proposal_prints(self):
        lines = doc_block('content-schemas.md', '오류는 다른 스키마처럼', 'text').splitlines()
        self.execute('init')
        fee = {'description': 'x', 'appliesTo': ['src/[a-z]/**'],
               'parameters': [{'name': 'shippingFee', 'value': 3000}, {'name': 'vatRate', 'value': '10%', 'type': 'percent'}]}
        tax = {'description': 'x', 'parameters': [{'name': 'rate', 'value': 1}, {'name': 'fee', 'value': 2},
                                                  {'name': 'rate', 'value': 3}]}
        proposal = self.proposal('errors', self.create('fee', 'calculation', fee), self.create('tax', 'business_rule', tax))
        self.assertEqual(json.loads(self.execute('validate-proposal', proposal, code=1).stdout)['errors'], lines[:3])
        stored = {'id': 'n_REPLACE_WITH_ACTUAL_ID', 'layer': 'L1', 'type': 'permission',
                  'content': matrix(grants=[matrix()['grants'][0], {'role': 'editor', 'action': 'read', 'resource': 'order',
                                                                    'effect': 'allow'}])}
        self.assertEqual(ContentValidator(NEW_PROJECT).validate(stored)[1], lines[3:])

    def test_the_split_example_prepares_and_applies(self):
        namespace = {}
        exec(doc_block('node-restructuring-execution.md', '## API 예', 'python'), namespace)  # noqa: S102 (repo doc)
        self.execute('init')
        ids, _ = self.commit('source', self.create('task', 'feature_specification', {
            'description': 'Tasks are tracked', 'acceptanceCriteria': ['A task can be created'],
            'task': {'rule': 'Create and close tasks'}, 'notification': {'rule': 'Notify the assignee'}}, layer='L6'))
        source = ids['tmp:task']
        prepared, info = namespace['prepare_split'](self.store, source, 'prop_split_doc_example')
        self.assertEqual(prepared['kind'], 'prepared_apply')
        self.apply('split', prepared)
        created = info['temporaryIds']['tmp:notification']
        split = json.loads(self.execute('get', created).stdout)
        self.assertEqual(split['content']['notification'], {'rule': 'Notify the assignee'})
        self.assertNotIn('notification', json.loads(self.execute('get', source).stdout)['content'])
        self.assertEqual(json.loads(self.execute('validate').stdout)['status'], 'passed')

    def test_the_architecture_init_step_names_every_config_key_init_writes(self):
        text = (ROOT / 'docs' / 'architecture.md').read_text(encoding='utf-8')
        step = re.search(r'^3\. config\((.*?)\n4\. ', text, re.S | re.M).group(1)
        app = self.directory / 'app'
        app.mkdir()
        config = init_project(app)['config']
        for key in config:
            with self.subTest(key=key):
                self.assertIn(f'`{key}', step)
        self.assertIn('`validation.contentSchemas`', step)
        self.assertEqual(list(config['validation']), ['contentSchemas'])


if __name__ == '__main__':
    unittest.main()
