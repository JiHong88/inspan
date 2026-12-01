"""'content schema unavailable' warnings name only the Nodes a Proposal writes.

Untouched unbound Nodes collapse into one count; errors still cover the whole final model.
validate-proposal and compile apply the same rule.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from inspan.core.validate_proposal import check_proposal
from inspan.core.proposal_compiler import CompileError, compile_proposal
from project_support import MINIMAL_PROPOSALS, minimal_project

UNAVAILABLE = 'content schema unavailable'
# Unbound Nodes of the minimal example; only L1 domain_rule (n_dom_002) has a content schema.
UNBOUND = {'n_arc_008', 'n_feat_012', 'n_prd_003', 'n_ux_005'}


def resolved():
    return json.loads((MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json').read_text(encoding='utf8'))


def operation(action, **values):
    return {'opId': 'op_' + action, 'action': action, 'basis': 'user_explicit', 'reason': 'Synthetic fixture', **values}


def proposal(*operations, suffix='scope'):
    return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_warning_{suffix}',
            'status': 'ready', 'summary': 'Warning scope fixture', 'questions': [], 'operations': list(operations)}


def config_update(changes):
    return operation('update_config', expectedRevision=1, changes=changes)


def per_node(warnings):
    """Node IDs named by per-Node lines, with any opId prefix removed."""
    found = set()
    for line in warnings:
        match = re.match(r'(?:op_\w+: )?(\S+): ' + UNAVAILABLE, line)
        if match:
            found.add(match.group(1))
    return found


def aggregates(warnings):
    return [line for line in warnings if 'unchanged Node' in line]


class WarningScopeTests(unittest.TestCase):
    def setUp(self):
        self.project = minimal_project(self)

    def both(self, obj):
        report = check_proposal(obj, self.project)
        self.assertEqual(report['errors'], [])
        _, metadata = compile_proposal(obj, self.project)
        self.assertIsInstance(metadata['warnings'], list)
        self.assertTrue(all(isinstance(w, str) for w in metadata['warnings']))
        return report['warnings'], metadata

    def test_untouched_unbound_nodes_give_one_aggregate_line(self):
        warnings, metadata = self.both(resolved())
        self.assertEqual(per_node(warnings), {'tmp:notify_requirement'})
        self.assertIn('op_notify: tmp:notify_requirement: ' + UNAVAILABLE + '; semantic content unverified', warnings)
        expected = ['4 unchanged Nodes have no content schema; semantic content unverified (inspan validate lists them)']
        self.assertEqual(aggregates(warnings), expected)
        self.assertEqual(per_node(metadata['warnings']), {metadata['temporaryIds']['tmp:notify_requirement']})
        self.assertEqual(aggregates(metadata['warnings']), expected)

    def test_patched_unbound_node_gives_its_own_line(self):
        obj = proposal(operation('update_node', nodeId='n_prd_003', expectedRevision=1, changes=[
            {'op': 'replace', 'path': '/content/description', 'value': 'Show the case state'}]))
        warnings, metadata = self.both(obj)
        self.assertEqual(per_node(warnings), {'n_prd_003'})
        self.assertIn('op_update_node: n_prd_003: ' + UNAVAILABLE + '; semantic content unverified', warnings)
        self.assertEqual(aggregates(warnings), ['3 unchanged Nodes have no content schema;'
                                                ' semantic content unverified (inspan validate lists them)'])
        self.assertEqual(per_node(metadata['warnings']), {'n_prd_003'})
        self.assertEqual(aggregates(metadata['warnings']), aggregates(warnings))

    def test_edge_only_or_bound_node_changes_list_no_node(self):
        obj = proposal(operation('link_nodes', **{'from': 'n_feat_012', 'to': 'n_ux_005', 'type': 'related_to'}))
        warnings, metadata = self.both(obj)
        self.assertEqual(per_node(warnings), set())
        self.assertEqual(per_node(metadata['warnings']), set())
        self.assertEqual(len(aggregates(warnings)), 1)
        self.assertEqual(aggregates(metadata['warnings']), aggregates(warnings))

    def test_update_config_keeps_every_per_node_line(self):
        obj = proposal(config_update([{'op': 'replace', 'path': '/project/name', 'value': 'Renamed'}]))
        warnings, metadata = self.both(obj)
        self.assertEqual(per_node(warnings), UNBOUND)
        self.assertEqual(aggregates(warnings), [])
        self.assertEqual(per_node(metadata['warnings']), UNBOUND)
        self.assertEqual(aggregates(metadata['warnings']), [])

    def test_errors_on_untouched_nodes_are_still_reported(self):
        # n_ux_005 has no acceptanceCriteria: the new binding breaks a Node the Proposal never names.
        obj = proposal(config_update([{'op': 'add', 'path': '/validation', 'value': {
            'unmappedContent': 'warn', 'contentSchemas': [
                {'layer': 'L3', 'type': 'user_flow', 'schemaId': 'core.acceptance-criteria', 'version': '0.0.1'}]}}]))
        report = check_proposal(obj, self.project)
        self.assertTrue(any(e.startswith('n_ux_005:content:/content') for e in report['errors']), report['errors'])
        with self.assertRaisesRegex(CompileError, 'n_ux_005:content:/content'):
            compile_proposal(obj, self.project)


if __name__ == '__main__':
    unittest.main()
