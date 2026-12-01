"""Bundled schema patterns and size caps: a trailing newline or an oversized field never validates."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
from inspan.core.proposal_compiler import CompileError, validate_entity
from inspan.core.validate_proposal import validate_proposal

SCHEMAS = ROOT / 'schemas'
NODE = ROOT / 'tests/fixtures/minimal/.inspan/model/nodes/n_dom_002.json'
EXAMPLE = ROOT / 'tests/fixtures/minimal/proposals/case-hold-resolved.proposal.json'


def patterns(value, path=()):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'pattern' and isinstance(item, str):
                yield path, item
            else:
                yield from patterns(item, path + (key,))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from patterns(item, path + (index,))


def node():
    return json.loads(NODE.read_text(encoding='utf8'))


def sample():
    return json.loads(EXAMPLE.read_text(encoding='utf8'))


def assign(document, path, value):
    target = document
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return document


class SchemaPatternTests(unittest.TestCase):
    def test_no_bundled_pattern_ends_with_a_bare_dollar(self):
        # Python re lets $ match before a trailing newline; bundled schemas end with (?![\s\S]).
        files = sorted(SCHEMAS.rglob('*.json'))
        self.assertTrue(files)
        offenders = [(str(file.relative_to(ROOT)), path)
                     for file in files
                     for path, pattern in patterns(json.loads(file.read_text(encoding='utf8')))
                     if pattern.endswith('$') and not pattern.endswith('\\$')]
        self.assertEqual(offenders, [])

    def test_node_identifiers_reject_a_trailing_newline(self):
        self.assertIsNone(validate_entity(node(), 'node.schema.json'))
        self.assertIsNone(validate_entity({**node(), 'id': 'n_abc'}, 'node.schema.json'))
        for field, value in (('id', 'n_abc\n'), ('type', 'feature\n'), ('key', 'DOM-002\n')):
            with self.subTest(field=field):
                with self.assertRaises(CompileError) as caught:
                    validate_entity({**node(), field: value}, 'node.schema.json')
                self.assertIn(f"['{field}']", str(caught.exception))

    def test_proposal_identifiers_reject_a_trailing_newline(self):
        self.assertEqual(validate_proposal(sample()), [])
        for path, value in ((('proposalId',), 'prop_case_hold_resolved_001\n'),
                            (('operations', 1, 'opId'), 'op_notify\n'),
                            (('operations', 1, 'tempId'), 'tmp:notify_requirement\n'),
                            (('operations', 1, 'node', 'type'), 'feature\n')):
            with self.subTest(path=path):
                errors = validate_proposal(assign(sample(), path, value))
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f'schema {list(path)}:', errors[0])
                self.assertIn('does not match', errors[0])


class SizeCapTests(unittest.TestCase):
    def test_node_title_and_summary_caps(self):
        self.assertIsNone(validate_entity({**node(), 'title': 'x' * 200, 'summary': 'y' * 2000}, 'node.schema.json'))
        for field, size in (('title', 201), ('summary', 2001)):
            with self.subTest(field=field):
                with self.assertRaises(CompileError) as caught:
                    validate_entity({**node(), field: 'x' * size}, 'node.schema.json')
                self.assertIn(f"['{field}']", str(caught.exception))
                self.assertIn('is too long', str(caught.exception))

    def test_proposal_summary_reason_and_new_node_caps(self):
        proposal = sample()
        proposal['summary'] = 'x' * 4000
        operation = proposal['operations'][1]
        operation['reason'] = 'x' * 4000
        operation['node']['title'] = 'x' * 200
        operation['node']['summary'] = 'x' * 2000
        self.assertEqual(validate_proposal(proposal), [])
        for path, size in ((('summary',), 4001), (('operations', 1, 'reason'), 4001),
                           (('operations', 1, 'node', 'title'), 201),
                           (('operations', 1, 'node', 'summary'), 2001)):
            with self.subTest(path=path):
                errors = validate_proposal(assign(sample(), path, 'x' * size))
                self.assertEqual(len(errors), 1, errors)
                self.assertIn(f'schema {list(path)}:', errors[0])
                self.assertIn('is too long', errors[0])


if __name__ == '__main__':
    unittest.main()
