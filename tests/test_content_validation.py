"""Content rules describe structure, never semantic truth or user approval."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import unittest

from jsonschema import Draft202012Validator

from test_apply_engine import ROOT  # Make the source API importable in standalone discovery.
from inspan.core import content_validation as content
from inspan.core.content_validation import ContentValidator, ContentValidationError


def binding(layer='L2', kind='design_rule', schema='core.description', version='0.0.1'):
    return {'layer': layer, 'type': kind, 'schemaId': schema, 'version': version}


def settings(*bindings, unmapped='warn'):
    return {'validation': {'unmappedContent': unmapped, 'contentSchemas': list(bindings)}}


class ContentValidationTests(unittest.TestCase):
    def node(self, **values):
        return {'id': 'n_test', 'layer': 'L2', 'type': 'design_rule',
                'content': {'description': 'A design obligation'}, **values}

    def state_node(self):
        return self.node(layer='L1', type='domain_rule', content={
            'description': 'State changes', 'states': ['open', 'closed'],
            'transitions': [{'from': 'open', 'to': 'closed', 'condition': 'Complete'}],
            'rules': ['Only the owner may close it'],
        })

    def test_omitted_and_empty_settings_preserve_default_rule_and_check_content(self):
        node = self.state_node()
        for config in (None, {}, settings()):
            validator = ContentValidator(config)
            self.assertEqual(validator.validate(node)[0]['status'], 'passed')
            self.assertEqual(validator.contract(node)['schemaId'], 'core.state-machine')
        del node['content']['states']
        self.assertTrue(ContentValidator().validate(node)[1])

    def test_default_unmapped_content_is_explicitly_unverified(self):
        result, errors, warnings = ContentValidator().validate(self.node())
        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(errors, [])
        self.assertIn('unverified', warnings[0])

    def test_exact_layer_and_type_selection_has_no_inheritance(self):
        validator = ContentValidator(settings(binding()))
        self.assertEqual(validator.validate(self.node())[0]['status'], 'passed')
        for node in (self.node(layer='L6'), self.node(type='requirement')):
            self.assertEqual(validator.validate(node)[0]['status'], 'unverified')

    def test_error_policy_rejects_unmapped_content_without_inventing_a_schema(self):
        result, errors, warnings = ContentValidator(settings(unmapped='error')).validate(self.node())
        self.assertEqual(result['status'], 'unverified')
        self.assertEqual(warnings, [])
        self.assertTrue(errors)

    def test_description_requires_visible_text_and_allows_domain_extensions(self):
        validator = ContentValidator(settings(binding()))
        for value in ({}, {'description': ''}, {'description': ' \n\t'}, {'description': 7}):
            with self.subTest(value=value):
                result, errors, warnings = validator.validate(self.node(content=value))
                self.assertEqual(result['status'], 'failed')
                self.assertIn('n_test:content:/content', errors[0])
                self.assertIn('core.description@0.0.1', errors[0])
                self.assertEqual(warnings, [])
        self.assertEqual(validator.validate(self.node(content={'description': '설명', 'custom': [1]}))[1], [])

    def test_acceptance_criteria_requires_nonempty_text_items_but_not_semantic_truth(self):
        validator = ContentValidator(settings(binding(schema='core.acceptance-criteria')))
        for values in ([], [''], ['  '], [1], 'Not an array'):
            with self.subTest(values=values):
                _, errors, _ = validator.validate(self.node(content={
                    'description': 'Task creation', 'acceptanceCriteria': values}))
                self.assertIn('/content/acceptanceCriteria', errors[0])
        result, errors, _ = validator.validate(self.node(content={
            'description': 'Task creation', 'acceptanceCriteria': ['This still needs a semantic review']}))
        self.assertEqual(errors, [])
        self.assertEqual(result['status'], 'passed')
        self.assertNotIn('semantic', result)

    def test_state_reference_check_follows_selected_schema_in_other_layers(self):
        node = self.state_node()
        node.update(layer='L6', type='state_specification')
        validator = ContentValidator(settings(binding('L6', 'state_specification', 'core.state-machine')))
        self.assertEqual(validator.validate(node)[1], [])
        node['content']['transitions'][0]['to'] = 'unknown'
        _, errors, _ = validator.validate(node)
        self.assertIn('/content/transitions/0/to', errors[0])
        self.assertIn('undefined state', errors[0])

    def test_explicit_mapping_can_replace_default_without_altering_node(self):
        node = self.state_node()
        del node['content']['states']
        before = deepcopy(node)
        self.assertTrue(ContentValidator().validate(node)[1])
        config = settings(binding('L1', 'domain_rule'))
        self.assertEqual(ContentValidator(config).validate(node)[1], [])
        self.assertEqual(node, before)

    def test_unknown_version_schema_and_duplicate_pair_fail_even_when_unused(self):
        for config in (settings(binding(version='9.0.0')), settings(binding(version='1.0.0')),
                       settings(binding(schema='core.unknown')),
                       settings(binding(), binding(schema='core.acceptance-criteria'))):
            with self.subTest(config=config), self.assertRaises(ContentValidationError):
                ContentValidator(config)

    def test_policy_rejects_wildcards_paths_unknown_fields_and_invalid_values(self):
        for policy in ({'unmappedContent': 'ignore'}, {'contentSchemas': [binding(layer='*')]},
                       {'contentSchemas': [{**binding(), 'file': '../untrusted.json'}]},
                       {'contentSchemas': [binding(schema='https://untrusted/schema')]}, None):
            with self.subTest(policy=policy), self.assertRaises(ContentValidationError):
                ContentValidator({'validation': policy})

    def test_policy_identity_is_order_independent_and_implicit_defaults_are_equivalent(self):
        a, b = binding(), binding('L6')
        self.assertEqual(ContentValidator(settings(a, b)).evidence(), ContentValidator(settings(b, a)).evidence())
        self.assertEqual(ContentValidator().evidence(), ContentValidator(settings()).evidence())
        self.assertEqual(ContentValidator().evidence(),
                         ContentValidator(settings(binding('L1', 'domain_rule', 'core.state-machine'))).evidence())

    def test_catalog_returns_definitions_and_isolated_versioned_evidence(self):
        validator = ContentValidator(settings(binding()))
        report = validator.describe()
        self.assertEqual({(s['schemaId'], s['version']) for s in report['catalog']},
                         {('core.state-machine', '0.0.1'), ('core.description', '0.0.1'),
                          ('core.acceptance-criteria', '0.0.1'), ('core.business-rule', '0.0.1'),
                          ('core.permission-matrix', '0.0.1'), ('core.policy', '0.0.1')})
        for item in report['catalog']:
            self.assertEqual(len(item['schemaHash']), 64)
            self.assertIn('required', item['schema'])
        report['catalog'].clear()
        self.assertEqual(len(validator.describe()['catalog']), 6)
        self.assertNotIn('schema', validator.evidence()['schemas'][0])

    def test_bundled_rules_are_valid_self_contained_and_name_known_checks(self):
        # Core reads the bundle once per process and trusts it (content._bundle); this test is its check.
        registry = content._load('content-registry.json')
        keys = [(item['schemaId'], item['version']) for item in registry['schemas']]
        self.assertEqual(len(keys), len(set(keys)))

        def references(value):
            if isinstance(value, dict):
                return any(k in ('$ref', '$dynamicRef') or references(v) for k, v in value.items())
            return isinstance(value, list) and any(references(v) for v in value)
        for item in registry['schemas']:
            with self.subTest(file=item['file']):
                self.assertTrue(item['file'].endswith('.schema.json') and '/' not in item['file'])
                schema = content._load(item['file'])
                Draft202012Validator.check_schema(schema)
                self.assertFalse(references(schema))  # never fetch a URL
                for check in item.get('checks', []):
                    self.assertEqual(set(check), {'id', 'version'})
                    self.assertIn((check['id'], check['version']), content.CHECKS)
        self.assertTrue(all((item['schemaId'], item['version']) in keys for item in registry['contentSchemas']))
