"""Explicit-risk classification is proportionate and judged on reconstructed effects.

`weakens_rule` marks any change of a rule (an L0 Node, or an L1 Node of a rule type): deleting it, deprecating
it, or changing or removing a design value it held. Core cannot tell a looser rule from a stricter one.

`destructive_change` marks loss of design content or dependency ground, not every
edit: every earlier value stays in the journal and a rollback can restore it.
`schema_migration` marks a change to the content contract existing Nodes were checked
under, not a tightening the whole final model must already pass.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
from pathlib import Path
import sys
import unittest

from test_apply_engine import ProjectCase
from inspan.core.apply_engine import migrates_content_policy, prepare_apply, removes_design_content, weakens_rule
from inspan.core.approval import WEAKENS_RULE_TEXT
from inspan.core.model_store import decode_json

NODE = {'id': 'n_a', 'title': 'Rule', 'summary': 'Why', 'lifecycle': 'draft',
        'content': {'description': 'Text', 'rules': ['one', 'two'], 'limits': {'title': 120}}}
EDGE = {'id': 'e_a', 'from': 'n_a', 'to': 'n_b', 'type': 'depends_on', 'status': 'confirmed',
        'reason': 'Because', 'watchPaths': ['/content/rules']}
CONFIG = {'approval': {'defaultMode': 'balanced', 'requiresExplicitApprovalFor': ['destructive_change']},
          'project': {'name': 'App'}}


def changed(document, mutate):
    value = deepcopy(document)
    mutate(value)
    return value


class DestructiveChangeTests(unittest.TestCase):
    def assert_cases(self, kind, base, cases):
        for label, mutate, expected in cases:
            with self.subTest(label=label):
                after = None if mutate is None else changed(base, mutate)
                self.assertIs(removes_design_content(kind, base, after), expected)

    def test_node_value_edits_are_revisions_but_dropped_structure_is_loss(self):
        self.assert_cases('node', NODE, [
            ('scalar edit', lambda n: n['content']['limits'].__setitem__('title', 200), False),
            ('title edit', lambda n: n.__setitem__('title', 'Renamed'), False),
            ('list element edit', lambda n: n['content']['rules'].__setitem__(1, 'changed'), False),
            ('key added', lambda n: n['content'].__setitem__('dueDate', 'optional'), False),
            ('list grows', lambda n: n['content']['rules'].append('three'), False),
            ('key removed', lambda n: n['content'].pop('description'), True),
            ('list shrinks', lambda n: n['content']['rules'].pop(), True),
            ('container to scalar', lambda n: n['content'].__setitem__('limits', 120), True),
            ('summary removed', lambda n: n.pop('summary'), True),
            ('deleted', None, True),
        ])
        self.assertFalse(removes_design_content('node', None, NODE))  # creation

    def test_a_renamed_key_that_keeps_its_value_is_an_edit(self):
        def rename(old, new, value=None):
            def mutate(n):
                kept = n['content'].pop(old)
                n['content'][new] = kept if value is None else value
            return mutate

        def two_renames(n):
            content = n['content']
            content['steps'], content['bounds'] = content.pop('rules'), content.pop('limits')

        self.assert_cases('node', NODE, [
            ('scalar key renamed', rename('description', 'about'), False),
            ('renamed with a new scalar', rename('description', 'about', 'New text'), False),
            ('list key renamed and grown', rename('rules', 'steps', ['one', 'two', 'three']), False),
            ('object key renamed', rename('limits', 'bounds'), False),
            ('two keys renamed', two_renames, False),
            ('renamed list shrinks', rename('rules', 'steps', ['one']), True),
            ('renamed object loses a key', rename('limits', 'bounds', {}), True),
            ('renamed container becomes scalar', rename('limits', 'bounds', 120), True),
            ('two removed, one added', lambda n: (rename('rules', 'steps')(n), n['content'].pop('limits')), True),
        ])
        # A scalar key may take the only added key a container could keep; matching still finds the pairing.
        before = {'id': 'n_a', 'content': {'a': 'text', 'b': {'x': 1}}}
        after = {'id': 'n_a', 'content': {'c': {'x': 2}, 'd': 'other'}}
        self.assertFalse(removes_design_content('node', before, after))
        nested = changed(NODE, lambda n: n['content'].__setitem__('limits', {'maxTitle': 120}))
        self.assertFalse(removes_design_content('node', NODE, nested))

    def test_a_bulk_rename_is_judged_quickly_and_without_recursion(self):
        import time
        before = {'id': 'n_a', 'content': {'glossary': {f'term{i}': {'text': 'd', 'refs': [i]} for i in range(3000)}}}
        renamed = {'id': 'n_a', 'content': {'glossary': {f'Term{i}': {'text': 'e', 'refs': [i]} for i in range(3000)}}}
        started = time.monotonic()
        self.assertFalse(removes_design_content('node', before, renamed))
        shrunk = deepcopy(renamed)
        shrunk['content']['glossary']['Term2999'] = {'text': 'e'}
        self.assertTrue(removes_design_content('node', before, shrunk))
        self.assertLess(time.monotonic() - started, 5)
        # The first free fit can be the wrong one; a later key moves it along.
        before = {'id': 'n_a', 'content': {'p': 'text', 'q': {'x': 1}, 'r': [1, 2]}}
        after = {'id': 'n_a', 'content': {'s': [1, 2, 3], 't': {'x': 2}, 'u': 'other'}}
        self.assertFalse(removes_design_content('node', before, after))
        after['content']['s'] = [1]  # no added key keeps both elements of `r`
        self.assertTrue(removes_design_content('node', before, after))

    def test_annotation_keys_are_judged_apart_from_the_design(self):
        """x-* keys are notes: rewriting or removing them loses no design content, whatever else the edit adds,
        except hiding an open x-conflicts entry unresolved. A design key moved into a note leaves the design."""
        def entry(status='open', path='/content/rules', readings=None, **extra):
            readings = readings or [{'text': 'Admins only', 'sources': ['docs/a.md'], 'inContent': True},
                                    {'text': 'Owners too', 'sources': ['sec_0123']}]
            return {'id': 'cf_cancel', 'status': status, 'topic': 'Who cancels', 'path': path,
                    'readings': readings, **extra}
        noted = changed(NODE, lambda n: n['content'].update({'x-staleDocs': 'the ERD is old', 'x-notes': ['a', 'b'],
                                                             'x-conflicts': ['docs and code disagree']}))
        self.assert_cases('node', noted, [
            # The ENG-001 shape: a malformed entry rewritten as two records and the free note removed, nothing added.
            ('malformed entry rewritten, note removed',
             lambda n: (n['content'].__setitem__('x-conflicts', [entry(), {**entry(), 'id': 'cf_other'}]),
                        n['content'].pop('x-staleDocs')), False),
            ('note removed alone', lambda n: n['content'].pop('x-staleDocs'), False),
            ('two notes removed, one record added',
             lambda n: (n['content'].pop('x-staleDocs'), n['content'].pop('x-notes'),
                        n['content'].__setitem__('x-conflicts', [entry()])), False),
            ('malformed entries removed', lambda n: n['content'].pop('x-conflicts'), False),
            ('note list shrinks', lambda n: n['content']['x-notes'].pop(), False),
            ('design key moved into a note', lambda n: n['content'].__setitem__('x-rules', n['content'].pop('rules')),
             True),
            ('design list shrinks beside a note edit',
             lambda n: (n['content']['rules'].pop(), n['content'].pop('x-staleDocs')), True),
        ])
        recorded = changed(NODE, lambda n: n['content'].__setitem__('x-conflicts', [entry()]))
        other = {'text': 'Nobody', 'sources': ['docs/b.md']}
        self.assert_cases('node', recorded, [
            ('open entry resolved', lambda n: n['content']['x-conflicts'][0].update(
                status='resolved', resolution={'text': 'Admins only', 'sources': ['meeting']}), False),
            ('inContent re-marked', lambda n: [r.pop('inContent', None) or r.__setitem__('inContent', True)
                                               for r in n['content']['x-conflicts'][0]['readings']], False),
            ('reading added', lambda n: n['content']['x-conflicts'][0]['readings'].append(other), False),
            ('source added', lambda n: n['content']['x-conflicts'][0]['readings'][1]['sources'].append('docs/c.md'),
             False),
            ('topic and nodeIds edited', lambda n: n['content']['x-conflicts'][0].update(
                topic='Who may cancel', nodeIds=['n_other']), False),
            ('another entry added', lambda n: n['content']['x-conflicts'].append({**entry(), 'id': 'cf_more'}), False),
            ('open entry removed', lambda n: n['content'].__setitem__('x-conflicts', []), True),
            ('whole key removed', lambda n: n['content'].pop('x-conflicts'), True),
            ('id changed', lambda n: n['content']['x-conflicts'][0].__setitem__('id', 'cf_renamed'), True),
            ('reading dropped', lambda n: n['content']['x-conflicts'][0].__setitem__(
                'readings', [n['content']['x-conflicts'][0]['readings'][0], other]), True),
            ('reading reworded', lambda n: n['content']['x-conflicts'][0]['readings'][1].__setitem__(
                'text', 'Owners may'), True),
            ('disputed path changed', lambda n: n['content']['x-conflicts'][0].__setitem__(
                'path', '/content/description'), True),
            ('entry broken', lambda n: n['content']['x-conflicts'][0].pop('topic'), True),
        ])
        resolved = changed(NODE, lambda n: n['content'].__setitem__('x-conflicts', [entry(
            'resolved', resolution={'text': 'Admins only', 'sources': ['meeting']})]))
        self.assertFalse(removes_design_content('node', resolved, changed(resolved, lambda n: n['content'].pop(
            'x-conflicts'))), 'a resolved entry is a settled note')

    def test_edges_lose_ground_only_when_a_propagating_relation_goes_away(self):
        self.assert_cases('edge', EDGE, [
            ('reason edit', lambda e: e.__setitem__('reason', 'Reworded'), False),
            ('watchPaths narrowed', lambda e: e.__setitem__('watchPaths', ['/content/rules/0']), False),
            ('watchPaths removed', lambda e: e.pop('watchPaths'), False),
            ('rewired source', lambda e: e.__setitem__('from', 'n_c'), True),
            ('retyped', lambda e: e.__setitem__('type', 'implements'), True),
            ('un-confirmed', lambda e: e.__setitem__('status', 'suggested'), True),
            ('rejected', lambda e: e.__setitem__('status', 'rejected'), True),
            ('deleted', None, True),
        ])
        suggested = {**EDGE, 'status': 'suggested'}
        self.assert_cases('edge', suggested, [
            ('confirmed', lambda e: e.__setitem__('status', 'confirmed'), False),
            ('suggestion rejected', lambda e: e.__setitem__('status', 'rejected'), False),
            ('deleted suggestion', None, False),
            ('rewired suggestion', lambda e: e.__setitem__('to', 'n_c'), True),
        ])
        self.assertFalse(removes_design_content('edge', {**EDGE, 'type': 'related_to'}, None))

    def test_presentation_and_trace_records_are_not_design_content(self):
        for kind in ('view', 'artifact', 'trash'):
            with self.subTest(kind=kind):
                self.assertFalse(removes_design_content(kind, {'id': 'x', 'sections': [1, 2]}, None))
                self.assertFalse(removes_design_content(kind, {'id': 'x', 'sections': [1, 2]}, {'id': 'x', 'sections': []}))

    def test_an_artifact_that_loses_a_confirmed_verifies_binding_is_destructive(self):
        def binding(node, relation='verifies', status='confirmed', **extra):
            return {'nodeId': node, 'relation': relation, 'status': status, 'reason': 'test', **extra}
        artifact = {'id': 'a_tests', 'path': 'tests/test_rule.py',
                    'bindings': [binding('n_a'), binding('n_b', status='suggested'), binding('n_c', 'implements')]}
        self.assert_cases('artifact', artifact, [
            ('deleted', None, True),
            ('verifies binding dropped', lambda a: a['bindings'].pop(0), True),
            ('verifies binding unconfirmed', lambda a: a['bindings'][0].__setitem__('status', 'suggested'), True),
            ('suggested binding dropped', lambda a: a['bindings'].pop(1), False),
            ('implements binding dropped', lambda a: a['bindings'].pop(2), False),
            ('verifies binding moved to another unit', lambda a: a['bindings'][0].__setitem__('unitId', 'u_test_1'),
             False),
            ('verifies binding added', lambda a: a['bindings'].append(binding('n_d')), False),
        ])
        self.assertFalse(removes_design_content('artifact', {**artifact, 'bindings': []}, None))

    def test_config_is_destructive_only_when_it_weakens_approval(self):
        self.assert_cases('config', CONFIG, [
            ('renamed project', lambda c: c['project'].__setitem__('name', 'Renamed'), False),
            ('stricter mode', lambda c: c['approval'].__setitem__('defaultMode', 'strict'), False),
            ('weaker mode', lambda c: c['approval'].__setitem__('defaultMode', 'autonomous'), True),
            ('risk removed', lambda c: c['approval'].__setitem__('requiresExplicitApprovalFor', []), True),
        ])


class SchemaMigrationTests(unittest.TestCase):
    BASE = {'unmappedContent': 'warn', 'validatorVersion': '0.0.1',
            'bindings': [{'layer': 'L1', 'type': 'domain_rule', 'schemaId': 'core.state-machine', 'version': '0.0.1'}]}

    def test_only_changes_to_the_existing_contract_or_relaxation_are_migrations(self):
        extra = {'layer': 'L2', 'type': 'product_requirement', 'schemaId': 'core.description', 'version': '0.0.1'}
        for label, mutate, expected in [
            ('unchanged', lambda p: None, False),
            ('binding added', lambda p: p['bindings'].append(extra), False),
            ('warn to error', lambda p: p.__setitem__('unmappedContent', 'error'), False),
            ('binding removed', lambda p: p.__setitem__('bindings', []), True),
            ('binding version changed', lambda p: p['bindings'][0].__setitem__('version', '0.0.2'), True),
            ('validator changed', lambda p: p.__setitem__('validatorVersion', '0.0.2'), True),
        ]:
            with self.subTest(label=label):
                self.assertIs(migrates_content_policy(self.BASE, changed(self.BASE, mutate)), expected)
        strict = {**self.BASE, 'unmappedContent': 'error'}
        self.assertTrue(migrates_content_policy(strict, self.BASE))  # error to warn relaxes validation


RULE = {'id': 'n_r', 'layer': 'L1', 'type': 'business_rule', 'title': 'Large orders', 'summary': 'Why',
        'lifecycle': 'draft', 'content': {'description': 'Orders above the threshold need a check',
                                          'parameters': [{'name': 'threshold', 'value': 120}],
                                          'checks': [{'id': 'chk_limit', 'statement': 'A larger order is held'}]}}


class WeakensRuleTests(unittest.TestCase):
    def test_a_rule_changed_removed_deprecated_or_deleted_counts(self):
        cases = [
            ('threshold raised', lambda n: n['content']['parameters'][0].__setitem__('value', 500), True),
            ('checks removed', lambda n: n['content'].pop('checks'), True),
            ('summary changed', lambda n: n.__setitem__('summary', 'Other'), True),
            ('deprecated', lambda n: n.__setitem__('lifecycle', 'deprecated'), True),
            ('value added', lambda n: n['content'].__setitem__('examples', ['an order of 130']), False),
            ('title changed', lambda n: n.__setitem__('title', 'Big orders'), False),
            ('annotation changed', lambda n: n['content'].__setitem__('x-note', 'seen'), False),
            ('approved', lambda n: n.__setitem__('lifecycle', 'approved'), False),
        ]
        for label, mutate, expected in cases:
            with self.subTest(label=label):
                self.assertIs(weakens_rule('node', RULE, changed(RULE, mutate)), expected)
        self.assertTrue(weakens_rule('node', RULE, None), 'deleted')
        self.assertFalse(weakens_rule('node', None, RULE), 'created')

    def test_only_l0_nodes_and_l1_rule_types_are_rules(self):
        raise_it = lambda n: n['content']['parameters'][0].__setitem__('value', 500)
        for layer, node_type, expected in (('L0', 'principle', True), ('L1', 'policy', True),
                                           ('L1', 'glossary', False), ('L3', 'business_rule', False)):
            with self.subTest(layer=layer, type=node_type):
                before = dict(RULE, layer=layer, type=node_type)
                self.assertIs(weakens_rule('node', before, changed(before, raise_it)), expected)
        self.assertFalse(weakens_rule('edge', EDGE, None))


class WeakensRuleJourneyTests(ProjectCase):
    """Through compile and prepare on a Balanced copy of the minimal fixture, every Node a draft."""

    def setUp(self):
        super().setUp()
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'balanced'}
        self.write('config.json', config)
        for path in (self.project / 'model/nodes').glob('*.json'):
            node = decode_json(path.read_bytes())
            node['lifecycle'] = 'draft'
            if node['id'] == 'n_dom_002':  # the fixture's L1 rule, as a business rule with a threshold
                node['type'] = 'business_rule'
                node['content'] = {**node['content'], 'parameters': [{'name': 'threshold', 'value': 120}],
                                   'checks': [{'id': 'chk_limit', 'statement': 'A larger order is held'}]}
            self.write(str(path.relative_to(self.project)), node)

    def requirement(self, node_id, *changes):
        node = self.read(f'model/nodes/{node_id}.json')
        self.proposal['operations'] = [{'opId': 'op_edit', 'action': 'update_node', 'nodeId': node_id,
                                        'expectedRevision': node['revision'], 'basis': 'user_explicit',
                                        'reason': 'Rule fixture', 'changes': list(changes)}]
        return prepare_apply(self.project, self.compile())['approvalRequirement']

    def test_a_raised_threshold_is_reviewed_and_an_l3_edit_is_not_a_rule_change(self):
        found = self.requirement('n_dom_002', {'op': 'replace', 'path': '/content/parameters/0/value', 'value': 500})
        self.assertIn('weakens_rule', found['riskFlags'])
        self.assertTrue(found['required'])
        self.assertIn('risky_change', found['balancedReviewReasons'])
        self.assertTrue(any(WEAKENS_RULE_TEXT in rule['message'] for rule in found['requiredBy']), found['requiredBy'])
        found = self.requirement('n_ux_005', {'op': 'replace', 'path': '/content/description', 'value': 'Changed flow'})
        self.assertNotIn('weakens_rule', found['riskFlags'])

    def test_removed_checks_count(self):
        found = self.requirement('n_dom_002', {'op': 'remove', 'path': '/content/checks'})
        self.assertIn('weakens_rule', found['riskFlags'])


if __name__ == '__main__':
    unittest.main()
