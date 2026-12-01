"""Skeleton invariants, compiler evidence and deterministic coverage on temporary applications."""
import _paths  # noqa: F401
from copy import deepcopy
from types import SimpleNamespace
import unittest

from inspan.core.model_store import document_hash
from inspan.core.scan_refs import cited_files, evidence_findings, stale_refs
from inspan.core.skeleton import (brief_excerpt, canonical_title, coverage_errors, fills, owner_of,
                                 proposal_findings, read_skeleton, reserved_annotation, scan_rows,
                                 skeleton_change_ops, stored_warnings, write_errors)
from inspan.code.scanner import inventory_index, scan_inventory
from inspan.report.design_quality import skeleton_findings
from test_scanner import AppCase


def skeleton_nodes(inventory=None):
    def node(key, layer, kind, title, content):
        return {'id': key, 'key': key, 'layer': layer, 'type': kind, 'title': title,
                'content': content, 'lifecycle': 'review', 'revision': 1}
    return {
        'n_root': node('n_root', 'L0', 'concept', 'Shop', {'x-skeleton': {
            'inventoryHash': document_hash(inventory) if inventory else '0' * 64, 'domains': ['sl_orders'],
            'terms': [{'term': 'Order', 'aliases': ['Purchase'], 'avoid': ['Cart thing']}],
        }}),
        'n_orders': node('n_orders', 'L1', 'domain_rule', 'Orders', {'x-skeleton': {
            'slot': 'sl_orders', 'modules': ['src/**'], 'plan': [
                {'slot': 'sl_order', 'layer': 'L4', 'type': 'service', 'title': 'Order', 'modules': ['src/orders/**']},
                {'slot': 'sl_many', 'layer': 'L6', 'type': 'feature_specification', 'title': 'Examples', 'cardinality': 'many'},
            ],
        }}),
    }


def create_op(name='one', refs=None):
    return {'opId': 'op_' + name, 'action': 'create_node', 'tempId': 'tmp:' + name,
            'basis': 'inferred', 'reason': 'Observed responsibility', 'sourceRefs': refs or [],
            'node': {'layer': 'L4', 'type': 'service', 'title': 'Order', 'content': {}}}


class SkeletonTests(unittest.TestCase):
    def test_read_is_lenient_and_hash_is_stable(self):
        nodes = skeleton_nodes()
        sk = read_skeleton(nodes)
        self.assertEqual(sk.hash, read_skeleton(dict(reversed(list(nodes.items())))).hash)
        nodes['n_orders']['content']['x-skeleton']['plan'].append({'slot': 'broken'})
        broken = read_skeleton(nodes)
        self.assertEqual(set(broken.plan), {'sl_order', 'sl_many'})
        self.assertTrue(broken.malformed)
        self.assertTrue(stored_warnings(nodes))
        self.assertIsNone(read_skeleton({'n_root': {'layer': 'L0', 'content': {'x-skeleton': []}}}))

    def test_final_invariants_catalog_duplicates_and_removed_fills(self):
        before = skeleton_nodes()
        self.assertEqual(write_errors({}, before, before, config={}), [])
        nodes = deepcopy(before)
        plan = nodes['n_orders']['content']['x-skeleton']['plan']
        plan[1]['title'] = ' order '
        plan[1]['type'] = 'custom_example'
        errors = write_errors(before, nodes, {'n_orders'}, config={})
        self.assertTrue(any('duplicate plan title' in e for e in errors))
        self.assertTrue(any('not registered' in e for e in errors))
        errors = write_errors(before, nodes, {'n_orders'}, config={'validation': {'contentSchemas': [{'layer': 'L6', 'type': 'custom_example'}]}})
        self.assertFalse(any('not registered' in e for e in errors))
        nodes = deepcopy(before)
        nodes['n_fill'] = {'layer': 'L4', 'content': {'x-slot': 'sl_order'}}
        nodes['n_orders']['content']['x-skeleton']['plan'].pop(0)
        self.assertTrue(any('removed or unknown' in e for e in write_errors(before, nodes, {'n_orders'})))

    def test_coverage_specificity_and_equal_owner_conflict(self):
        nodes = skeleton_nodes()
        sk = read_skeleton(nodes)
        self.assertEqual(owner_of('src/orders/main.ts', sk), ('plan', 'sl_order'))
        self.assertEqual(owner_of('src/other.ts', sk), ('domain', 'sl_orders'))
        self.assertEqual(coverage_errors(sk, {'files': [{'path': 'outside/a.py', 'role': 'source'}]}),
                         ['SKELETON_UNCOVERED: folder outside has no covered source file'])
        nodes['n_orders']['content']['x-skeleton']['plan'][1]['modules'] = ['src/orders/**']
        self.assertEqual(owner_of('src/orders/main.ts', read_skeleton(nodes)), ('ambiguous', None))

    def test_slots_are_explicit_and_one_is_enforced_in_final_model(self):
        nodes = skeleton_nodes()
        op = create_op(refs=['skeleton:sl_order'])
        result = proposal_findings({'operations': [op]}, nodes, decider='human')
        self.assertEqual(result.errors, [])
        self.assertEqual(result.slots, {'op_one': 'sl_order'})
        result = proposal_findings({'operations': [op, create_op('two', ['skeleton:sl_order'])]}, nodes, decider='human')
        self.assertEqual([f.code for f in result.errors], ['SLOT_FILLED', 'SLOT_FILLED'])
        op['sourceRefs'] = ['skeleton:sl_orders']
        self.assertIn('SLOT_UNKNOWN', [f.code for f in proposal_findings({'operations': [op]}, nodes, decider='human').errors])
        op['sourceRefs'] = []
        result = proposal_findings({'sourceRefs': ['skeleton:outside'], 'operations': [op]}, nodes, decider='human')
        self.assertIn('SKELETON_UNSTATED', [f.code for f in result.errors])

    def test_domain_edits_are_blocked_only_in_content_batch(self):
        nodes = skeleton_nodes()
        edit = {'opId': 'op_edit', 'action': 'update_node', 'nodeId': 'n_orders',
                'changes': [{'op': 'replace', 'path': '/title', 'value': 'Different'}]}
        findings = proposal_findings({'operations': [edit, create_op(refs=['skeleton:sl_order'])]}, nodes, decider='human')
        self.assertIn('SKELETON_NODE_EDITED', [f.code for f in findings.errors])
        self.assertEqual(proposal_findings({'operations': [edit]}, nodes, decider='human').errors, [])
        edit['changes'] = [{'op': 'add', 'path': '/content/x-note', 'value': 'review'}]
        self.assertEqual(proposal_findings({'operations': [edit, create_op(refs=['skeleton:sl_order'])]}, nodes, decider='human').errors, [])

    def test_write_risk_covers_removal_and_slot_laundering_not_restore(self):
        nodes = skeleton_nodes()
        self.assertEqual(skeleton_change_ops({}, nodes, [], rollback=False), [None])
        after = deepcopy(nodes)
        after['n_fill'] = {'content': {'x-slot': 'sl_order'}}
        op = {'id': 'op_fill', 'entity': 'node', 'action': 'create', 'targetId': 'n_fill'}
        self.assertEqual(skeleton_change_ops(nodes, after, [op], rollback=False), [op])
        op['sourceRefs'] = ['skeleton:sl_order']
        self.assertEqual(skeleton_change_ops(nodes, after, [op], rollback=False), [])
        op.pop('sourceRefs'); op['action'] = 'restore'
        self.assertEqual(skeleton_change_ops(nodes, after, [op], rollback=False), [])

    def test_brief_rows_terms_and_quality_share_slots(self):
        nodes = skeleton_nodes()
        sk = read_skeleton(nodes)
        self.assertEqual(canonical_title(' PURCHASE ', sk), 'order')
        brief, omitted = brief_excerpt(sk, nodes, ['src/orders/main.ts'], 'Purchase', 6000)
        self.assertEqual(omitted, 0)
        self.assertEqual(brief['terms'][0]['term'], 'Order')
        self.assertEqual(len(brief['plan']), 2)
        rows = scan_rows(sk, nodes, ['other/main.ts'], ledger='ledger.json', index='index.json')
        self.assertEqual([r['kind'] for r in rows], ['slot_unfilled', 'slot_unfilled', 'folder_uncovered'])
        self.assertIn('--path', rows[1]['next'])
        self.assertIn('x-slot', reserved_annotation())
        findings = []
        skeleton_findings(SimpleNamespace(nodes=nodes), set(nodes), lambda *args, **kw: findings.append(args[0]))
        self.assertEqual(findings.count('skeleton.unfilled'), 2)


class EvidenceTests(AppCase):
    def test_citations_rehash_changed_and_missing_files(self):
        path = self.write('src/orders/main.py', 'def purchase():\n    pass\n')
        inventory = scan_inventory(self.root)
        file = self.by_path(inventory)['src/orders/main.py']
        proposal = {'operations': [create_op(refs=['scan:' + file['id']])]}
        self.assertEqual(cited_files(proposal, inventory), {'op_one': {file['id']: file['path']}})
        self.assertEqual(stale_refs(proposal, inventory, app_root=self.root), [])
        path.write_text('changed\n')
        self.assertEqual(stale_refs(proposal, inventory, app_root=self.root)[0]['reason'], 'changed')
        self.assertEqual(evidence_findings(proposal, inventory=inventory, app_root=self.root, strict=True).errors[0].code, 'SCAN_REF_STALE')
        path.unlink()
        self.assertEqual(stale_refs(proposal, inventory, app_root=self.root)[0]['reason'], 'missing')

    def test_strict_and_human_legacy_missing_inventory_differ(self):
        proposal = {'sourceRefs': ['scan:f_abc'], 'operations': []}
        self.assertEqual(evidence_findings(proposal, strict=True).errors[0].code, 'SCAN_REFS_UNCHECKED')
        self.assertEqual(evidence_findings(proposal).warnings[0].code, 'SCAN_REFS_UNCHECKED')
        self.assertEqual(evidence_findings({'sourceRefs': 7}).errors, [])

    def test_section_reference_is_scan_origin_only_with_inventory(self):
        self.write('src/orders/main.py', 'def purchase(): pass\n')
        inventory = scan_inventory(self.root)
        index = inventory_index(inventory)
        op = create_op(refs=[index['sections'][0]['id']])
        nodes = skeleton_nodes(inventory)
        self.assertEqual(proposal_findings({'operations': [op]}, nodes, decider='human').errors, [])
        self.assertIn('SKELETON_UNSTATED', [f.code for f in proposal_findings({'operations': [op]}, nodes, decider='human', inventory=inventory, index=index, app_root=self.root).errors])


from test_deferred_review import LoopJourney
from inspan.core.apply_engine import ApplyError, apply_changeset, approval_for, prepare_apply
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.query import ModelQuery


class SkeletonJourney(LoopJourney):
    def setUp(self):
        super().setUp()
        (self.directory / 'src').mkdir()
        (self.directory / 'src' / 'app.py').write_text('def checkout(): pass\n')
        self.inventory = scan_inventory(self.directory)

    def proposal(self, *ops, suffix='one'):
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_skeleton_' + suffix,
                'status': 'ready', 'summary': 'Scan the checkout model', 'questions': [], 'operations': list(ops)}

    def skeleton(self):
        nodes = skeleton_nodes(self.inventory)
        nodes['n_orders']['content']['x-skeleton']['modules'] = ['**']
        root = self.node('root', 'L0', 'concept', 'Shop', description='A shop', **nodes['n_root']['content'])
        domain = self.node('orders', 'L1', 'policy', 'Orders', description='Order responsibilities', **nodes['n_orders']['content'])
        plan, _ = compile_proposal(self.proposal(root, domain), self.store, inventory=self.inventory)
        return plan, prepare_apply(self.store, plan)

    @staticmethod
    def approval(prepared, via):
        return {'status': 'approved', 'requestHash': prepared['requestHash'], 'approvedBy': 'test-only-human',
                'approvedAt': '2026-11-12T12:00:00Z', 'approvedVia': via}

    def test_new_skeleton_is_always_terminal_only_and_coverage_is_checked(self):
        plan, prepared = self.skeleton()
        self.assertIn('skeleton_change', prepared['approvalRequirement']['riskFlags'])
        self.assertEqual(prepared['approvalRequirement']['humanTerminal'], ['skeleton'])
        for via in ('non_interactive', 'gui'):
            with self.subTest(via=via), self.assertRaises(ApplyError) as error:
                approval_for(prepared, self.approval(prepared, via))
            self.assertEqual(error.exception.code, 'APPROVAL_REQUIRED')
        ai_tty = {**self.approval(prepared, 'interactive_tty'), 'approvedBy': 'ai:scanner'}
        with self.assertRaises(ApplyError) as error:
            approval_for(prepared, ai_tty)
        self.assertEqual(error.exception.code, 'APPROVAL_REQUIRED')
        applied = apply_changeset(self.store, prepared, self.approval(prepared, 'interactive_tty'))
        self.assertEqual(applied['status'], 'applied')
        self.assertIsNotNone(read_skeleton(ModelQuery(self.store).nodes))

    def test_compiler_stamps_cited_slot_but_manual_slot_needs_terminal(self):
        _, prepared = self.skeleton()
        apply_changeset(self.store, prepared, self.approval(prepared, 'interactive_tty'))
        op = self.node('order', 'L4', 'service', 'Order', description='Order checkout responsibility')
        op['sourceRefs'] = ['skeleton:sl_order']
        plan, _ = compile_proposal(self.proposal(op, suffix='fill'), self.store)
        created = next(item for item in plan['operations'] if item['entity'] == 'node')
        self.assertEqual(created['data']['content']['x-slot'], 'sl_order')
        self.assertNotIn('skeleton_change', prepare_apply(self.store, plan)['approvalRequirement']['riskFlags'])
        op['sourceRefs'] = []
        op['node']['content']['x-slot'] = 'sl_order'
        manual, _ = compile_proposal(self.proposal(op, suffix='manual'), self.store)
        self.assertEqual(prepare_apply(self.store, manual)['approvalRequirement']['humanTerminal'], ['skeleton'])

    def test_strict_evidence_rehashes_in_project_and_ai_refuses_missing_inventory(self):
        from test_ai_decides import turn_ai_decides
        turn_ai_decides(self.store, 'on')
        entry = next(item for item in self.inventory['files'] if item['path'] == 'src/app.py')
        op = self.node('order', 'L4', 'service', 'Order', description='checkout responsibility')
        op['sourceRefs'] = ['scan:' + entry['id']]
        with self.assertRaises(CompileError) as error:
            compile_proposal(self.proposal(op), self.store)
        self.assertEqual(error.exception.code, 'SCAN_REFS_UNCHECKED')
        from inspan.core.validate_proposal import check_proposal
        self.assertTrue(check_proposal(self.proposal(op), self.store, inventory=self.inventory)['checks']['scan']['strict'])
        (self.directory / 'src' / 'app.py').write_text('def changed(): pass\n')
        with self.assertRaises(CompileError) as error:
            compile_proposal(self.proposal(op), self.store, inventory=self.inventory)
        self.assertEqual(error.exception.code, 'SCAN_REF_STALE')

    def test_human_skeleton_scan_metadata_is_strict_and_root_warning_is_once(self):
        from inspan.core.validate_proposal import check_proposal
        _, prepared = self.skeleton()
        apply_changeset(self.store, prepared, self.approval(prepared, 'interactive_tty'))
        op = self.node('order', 'L4', 'service', 'Order', description='The order checkout responsibility')
        op['sourceRefs'] = ['skeleton:sl_order']
        inventory = deepcopy(self.inventory)
        inventory['root'] = str(self.directory / 'other-checkout')
        result = check_proposal(self.proposal(op, suffix='metadata'), self.store, inventory=inventory)
        self.assertTrue(result['checks']['scan']['strict'])
        self.assertEqual(sum('the inventory was taken in' in value for value in result['warnings']), 1)
