"""`inspan types --content`: every bound content rule as one line (core.content_shape), the Edge types, the
x-conflicts entry and one line per type, in one read. The line is a view: whatever it cannot carry is declared on
the same line, never dropped. Every test reads bundled files or a temporary copy."""

import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
from pathlib import Path
import re
import unittest

from test_cli import TemporaryProject
from inspan.core.conflict_record import ENTRY_SCHEMA
from inspan.core.content_shape import content_shape
from inspan.core.content_validation import _bundle
from inspan.core.model_store import decode_json, encode_json
from inspan.core.project import default_config
from inspan.core.query import ModelQuery
from inspan.core.resources import schema_directory

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 8 * 1024  # bytes of `types --content` for the bundled catalog
# Keywords the line shows; every other validation keyword must come back in `omitted`.
SHOWN = {'type', 'properties', 'required', 'additionalProperties', 'patternProperties', 'items', 'minItems',
         'maxItems', 'enum', 'const', 'format', 'allOf', 'oneOf', 'anyOf', '$ref'}
DESCRIBING = {'$schema', '$comment', '$id', 'title', 'description', 'default', 'examples', '$defs', 'definitions'}


def keywords(schema):
    """Every keyword a schema uses, at any depth (property names excluded)."""
    found = set()
    if isinstance(schema, dict):
        for key, value in schema.items():
            found.add(key)
            if key in ('properties', 'patternProperties', '$defs'):
                for item in value.values():
                    found |= keywords(item)
            elif key in ('items', 'additionalProperties'):  # if/then/else and not are declared whole
                found |= keywords(value)
            elif key in ('allOf', 'oneOf', 'anyOf'):
                # An allOf if/then is read into a hint on the field it fixes, or declared 'if/then' (tested below).
                for item in value:
                    found |= keywords({k: v for k, v in item.items() if k not in ('if', 'then')})
    return found


def builtin_schemas():
    catalog, _, _ = _bundle()
    return {f'{key[0]}@{key[1]}': entry['schema'] for key, entry in sorted(catalog.items())}


class ContentShapeTests(unittest.TestCase):
    def test_every_builtin_schema_keeps_required_optional_enum_and_annotations(self):
        for name, schema in builtin_schemas().items():
            with self.subTest(schema=name):
                line, omitted = content_shape(schema)
                for field in schema['properties']:
                    marker = f'{field}: ' if field in schema['required'] else f'{field}?: '
                    self.assertRegex(line, r'[{ ]' + re.escape(marker), field)
                enums = re.findall(r'"enum": \[([^\]]*)\]', json.dumps(schema))
                for values in enums:
                    self.assertIn('|'.join(json.loads(f'[{values}]')), line)
                annotations = '^x-' in schema.get('patternProperties', {})
                self.assertEqual(line.endswith(', x-*}'), annotations)
                self.assertEqual(line.endswith(', ...}'), schema.get('additionalProperties', True) is True)
                self.assertEqual(content_shape(deepcopy(schema)), (line, omitted), 'a pure function of the schema')

    def test_what_the_line_cannot_carry_is_declared(self):
        for name, schema in {**builtin_schemas(), 'x-conflicts entry': ENTRY_SCHEMA}.items():
            with self.subTest(schema=name):
                _, omitted = content_shape(schema)
                expected = {('if/then' if key in ('if', 'then', 'else') else key)
                            for key in keywords(schema) - SHOWN - DESCRIBING}
                self.assertLessEqual(expected, set(omitted))
        self.assertIn('if/then', content_shape(ENTRY_SCHEMA)[1], 'resolution required once resolved')

    def test_a_project_schema_shape_never_loops_and_declares_its_gaps(self):
        node = {'$defs': {'tree': {'type': 'object', 'required': ['name'],
                                   'properties': {'name': {'type': 'string', 'pattern': '^[a-z]+$'},
                                                  'children': {'type': 'array', 'items': {'$ref': '#/$defs/tree'}}},
                                   'additionalProperties': False}},
                'type': 'object', 'required': ['root'], 'properties': {'root': {'$ref': '#/$defs/tree'},
                                                                       'kind': {'const': 'tree'}},
                'if': {'required': ['kind']}, 'then': {'required': ['root']}, 'not': {'required': ['x']}}
        line, omitted = content_shape(node)
        self.assertEqual(line, '{root: {name: str, children?: [<tree>]}, kind?: =tree, ...}')
        self.assertEqual(omitted, ['$ref (recursive)', 'if/then', 'not', 'pattern'])
        unread = {'type': 'object', 'properties': {'a': {'type': 'string'}},
                  'allOf': [{'if': {'properties': {'a': {'const': 'x'}}}, 'then': {'required': ['b']}}]}
        self.assertEqual(content_shape(unread), ('{a?: str, ...}', ['if/then']), 'an if/then it cannot read')

    def test_a_rule_beside_the_shape_the_line_takes_is_shown_or_declared(self):
        """A branch (const/enum, oneOf/anyOf, object, array) never drops the keywords beside it."""
        cases = [
            ({'type': 'object', 'properties': {'a': {'type': 'string'}},
              'oneOf': [{'required': ['a']}, {'required': ['b']}]}, ('{a?: str, ...}', ['oneOf'])),
            ({'type': ['object', 'null'], 'properties': {'a': {'type': 'string'}}}, ('{a?: str, ...}|null', [])),
            ({'type': ['array', 'null'], 'items': {'type': 'string'}}, ('[str]|null', [])),
            ({'type': 'object', 'additionalProperties': {'type': 'string'}}, ('{*: str}', [])),
            ({'type': 'object', 'additionalProperties': False}, ('{}', [])),
            ({'type': 'string', 'enum': ['a', 'b'], 'oneOf': [{'const': 'a'}]}, ('a|b', ['oneOf'])),
            ({'oneOf': [{'type': 'string'}], 'anyOf': [{'type': 'integer'}]}, ('(str)', ['anyOf'])),
            ({'type': 'object', 'properties': {'a': {}}, 'patternProperties': {'^x-': {'type': 'string'}},
              'additionalProperties': False}, ('{a?: any, x-*: str}', [])),
            ({'type': 'string', 'allOf': [{'if': {'properties': {'k': {'enum': [1]}}},
                                           'then': {'properties': {'z': {'type': 'string'}}}}]}, ('str', ['if/then'])),
            ({'format': 'date'}, ('any', ['format']))]
        for schema, expected in cases:
            with self.subTest(schema=schema):
                self.assertEqual(content_shape(schema), expected)

    def test_business_rule_parameters_keep_the_value_type_each_parameter_type_fixes(self):
        line, omitted = content_shape(builtin_schemas()['core.business-rule@0.0.1'])
        self.assertIn('value: any (type=number|percent: num; type=integer: int; type=boolean: bool; '
                      'type=string: str; type=date: str<date>)', line)
        self.assertNotIn('if/then', omitted, 'read into the hint, not left out')


class TypesContentTests(TemporaryProject):
    def test_builtin_content_is_one_read_within_the_limit(self):
        result = self.execute('types', '--builtin', '--content')
        self.assertLessEqual(len(result.stdout.encode()), LIMIT)
        data = json.loads(result.stdout)
        self.assertEqual(list(data), ['source', 'kind', 'contentShapes', 'contentExamples', 'edgeTypes',
                                      'conflictEntry', 'layers', 'typesNotInCatalog', 'notes'])
        self.assertEqual(set(data['contentShapes']), set(builtin_schemas()), 'init binds all six')
        for name, line in data['contentShapes'].items():
            with self.subTest(schema=name):
                shape, omitted = content_shape(builtin_schemas()[name])
                self.assertTrue(line.startswith(shape))
                if omitted:
                    self.assertIn('not shown: ' + ', '.join(omitted), line)
                    self.assertRegex(line, r'full rule: inspan content-schemas --type [a-z_]+\]$')
        self.assertIn('also checked: state-transition-references', data['contentShapes']['core.state-machine@0.0.1'])
        self.assertIn('x-conflicts holds a list of these', data['conflictEntry'])
        self.assertEqual(data['layers']['L1'][0], 'domain_rule (core.state-machine@0.0.1): Business states and the '
                                                  'transitions between them, with their conditions (a state machine)')
        default = json.loads(self.execute('types', '--builtin').stdout)
        self.assertEqual(list(default), ['source', 'kind', 'description', 'layers', 'typesNotInCatalog', 'notes'],
                         'the default output keeps its shape')
        layer = json.loads(self.execute('types', '--builtin', '--content', '--layer', 'L2').stdout)
        self.assertEqual((list(layer['layers']), list(layer['contentShapes'])), (['L2'], ['core.acceptance-criteria@0.0.1']))

    def test_every_content_example_is_valid_content_and_is_shown_where_its_schema_is(self):
        """contentExamples (types --content, content-schemas --type/--node): each example item, put in a content
        that holds otherwise only the required description, passes the bundled schema and its checks; a list value
        is typed enum and a null value has no type (what round-5 Proposals got wrong)."""
        from inspan.core.content_validation import ContentValidator
        from inspan.core.query import CONTENT_EXAMPLES
        validator = ContentValidator(default_config('Examples'))
        layer_type = {'core.business-rule@0.0.1': ('L1', 'business_rule')}
        for key, fields in CONTENT_EXAMPLES.items():
            layer, kind = layer_type[key]
            for field, items in fields.items():
                for item in items:
                    with self.subTest(schema=key, field=field, item=item):
                        node = {'id': 'n_example', 'layer': layer, 'type': kind,
                                'content': {'description': 'An example rule.', field: [item]}}
                        self.assertEqual(validator.validate(node)[1], [])
        parameters = CONTENT_EXAMPLES['core.business-rule@0.0.1']['parameters']
        self.assertIn(('enum', list), [(item.get('type'), type(item['value'])) for item in parameters])
        self.assertIn((None, type(None)), [(item.get('type'), type(item['value'])) for item in parameters])
        data = json.loads(self.execute('types', '--builtin', '--content').stdout)
        self.assertEqual(data['contentExamples'], CONTENT_EXAMPLES)
        narrowed = json.loads(self.execute('content-schemas', '--builtin', '--type', 'business_rule').stdout)
        self.assertEqual(narrowed['examples'], CONTENT_EXAMPLES)
        self.assertNotIn('examples', json.loads(self.execute('content-schemas', '--builtin', '--type',
                                                             'domain_rule').stdout))

    def test_edge_types_come_from_the_catalog_and_match_the_edge_schema_and_modeling_table(self):
        catalog = decode_json((schema_directory() / 'type-catalog.json').read_bytes())
        edge = decode_json((schema_directory() / 'edge.schema.json').read_bytes())
        self.assertEqual(list(catalog['edgeTypes']), edge['properties']['type']['enum'])
        table = dict(re.findall(r'^\| `([a-z_]+)` \| (.+?) \|$', (ROOT / 'agents' / 'modeling.md').read_text('utf-8'),
                                re.M))
        self.assertEqual({key: table[key] for key in catalog['edgeTypes']}, catalog['edgeTypes'],
                         'agents/modeling.md section 2.5 says what the catalog says')

    def test_a_type_bound_outside_the_catalog_and_node_counts_are_shown(self):
        config = default_config()
        config['validation']['contentSchemas'].append({'layer': 'L1', 'type': 'pricing',
                                                       'schemaId': 'core.business-rule', 'version': '0.0.1'})
        query = ModelQuery.from_snapshot({'config.json': encode_json(config)})
        result = query.get_types('L1', content=True)
        self.assertEqual(result['layers']['L1'][-1],
                         'pricing (core.business-rule@0.0.1): bound in this project, not in the catalog')
        self.assertEqual(sorted(result['contentShapes']), ['core.business-rule@0.0.1', 'core.description@0.0.1',
                                                           'core.permission-matrix@0.0.1', 'core.policy@0.0.1',
                                                           'core.state-machine@0.0.1'])


if __name__ == '__main__':
    unittest.main()
