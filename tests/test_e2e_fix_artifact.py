"""E2E fixes (artifact group): Artifact operations cite sources, and the bulk ledger follows Artifacts.

D3: create/update/delete_artifact take `sourceRefs` (Proposal schemas, compile → ChangeSet operation); bulk where/map
count a cited Artifact operation as an exact source of the Nodes that Artifact is bound to.
D8: bulk where lists the Artifact registered at a section's file and its bound Nodes (`match: binding`), and map lists
them as `boundNodeIds`. Batches list the Nodes their ChangeSet reached through new Edges and bindings (`linkedNodeIds`).
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jsonschema import Draft202012Validator

from inspan.core.resources import SCHEMA_FOLDER, SCHEMA_VERSION, schema_directory
from inspan.intake.ledger import bulk_where, ledger_status, link_batch, make_batch, source_map
from inspan.core.model_store import encode_json
from inspan.core.proposal_compiler import compile_proposal
from test_bulk_scan_flow import ScanAppCase

ROOT = Path(__file__).resolve().parents[1]


def node_op(key, title, refs=None):
    op = {'opId': f'op_{key}', 'action': 'create_node', 'tempId': f'tmp:{key}', 'basis': 'inferred', 'reason': 'seed',
          'node': {'layer': 'L0', 'type': 'goal', 'title': title, 'content': {'description': title,
              'x-inferred': [{'id': 'qi_' + key, 'status': 'open', 'blocking': False, 'guess': title,
                              'question': 'Does the source support this responsibility?'}]}}}
    if refs is not None:
        op['sourceRefs'] = refs
    return op


def proposal(proposal_id, operations):
    return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready',
            'summary': 'artifact', 'questions': [], 'assumptions': ['test'], 'operations': operations}


class SchemaTests(unittest.TestCase):
    def test_every_proposal_schema_lets_artifact_operations_cite_sources_like_node_operations(self):
        for version, folder in ((SCHEMA_VERSION, SCHEMA_FOLDER),):
            schema = json.loads((schema_directory(folder) / 'proposal.schema.json').read_text(encoding='utf-8'))
            node_refs = schema['$defs']['updateNode']['properties']['sourceRefs']
            for name in ('createArtifact', 'updateArtifact', 'deleteArtifact'):
                with self.subTest(version=version, op=name):
                    self.assertEqual(schema['$defs'][name]['properties']['sourceRefs'], node_refs)
                    self.assertFalse(schema['$defs'][name]['additionalProperties'])
        # The bundled schemas are the repository's (editable install).
        self.assertEqual(schema_directory(), ROOT / 'schemas' / 'v0.0.1')

    def test_the_limit_of_fifty_refs_applies_to_artifact_operations(self):
        schema = json.loads((schema_directory() / 'proposal.schema.json').read_text(encoding='utf-8'))
        validator = Draft202012Validator(schema)
        op = {'opId': 'op_art', 'action': 'delete_artifact', 'reason': 'r', 'basis': 'inferred',
              'artifactId': 'a_abcdef', 'expectedRevision': 1}
        ok = proposal('prop_limit', [dict(op, sourceRefs=['scan:f_1'])])
        self.assertEqual(list(validator.iter_errors(ok)), [])
        too_many = proposal('prop_limit', [dict(op, sourceRefs=[f'ref {n}' for n in range(51)])])
        self.assertTrue(list(validator.iter_errors(too_many)))


class BoundNodeIdsTests(unittest.TestCase):
    def test_created_bindings_and_bindings_an_update_adds_or_replaces(self):
        from inspan.core.artifact_model import bound_node_ids
        create = {'entity': 'artifact', 'action': 'create', 'data': {'bindings': [{'nodeId': 'n_aaa'}, {'nodeId': 'n_bbb'}]}}
        update = {'entity': 'artifact', 'action': 'update', 'patch': [
            {'op': 'add', 'path': '/bindings/-', 'value': {'nodeId': 'n_ccc'}},
            {'op': 'replace', 'path': '/bindings/0/nodeId', 'value': 'n_ddd'},
            {'op': 'remove', 'path': '/bindings/1'},
            {'op': 'replace', 'path': '/description', 'value': 'x'}]}
        self.assertEqual(bound_node_ids(create), {'n_aaa', 'n_bbb'})
        self.assertEqual(bound_node_ids(update), {'n_ccc', 'n_ddd'})
        self.assertEqual(bound_node_ids({'entity': 'artifact', 'action': 'delete'}), set())


class ArtifactLedgerTests(ScanAppCase):
    """Nodes exist first; a later batch over the code registers Artifacts with or without citations."""

    def apply(self, value):
        name = value['proposalId']
        path = self.save(f'{name}.json', value)
        plan, prepared, approval = (self.root / f'{name}.{kind}.json' for kind in ('plan', 'prepared', 'approval'))
        self.json_of('--project', self.app, 'compile', path, '--out', plan)
        request = self.json_of('--project', self.app, 'prepare', plan, '--out', prepared)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:00:00Z'}))
        self.json_of('--project', self.app, 'apply', prepared, '--approval', approval)
        return json.loads(plan.read_text(encoding='utf-8'))

    def seed(self):
        self.apply(proposal('prop_seed', [node_op('cart', 'Cart rule'), node_op('user', 'Login rule'),
                                          node_op('total', 'Totals'), node_op('audit', 'Audit')]))
        return {n['title']: n['id'] for n in self.json_of('--project', self.app, 'list')}

    def binding(self, node_id, **extra):
        return {'nodeId': node_id, 'relation': 'implements', 'status': 'confirmed', 'reason': 'code', **extra}

    def code_batch(self, nodes):
        """b_code over src/**: cart.ts registered citing its file, user.ts registered without a citation."""
        ledger, _ = make_batch(self.ledger, self.index, paths=['src/**'], batch_id='b_code', max_chars=200000)
        value = proposal('prop_code', [
            {'opId': 'op_cart_file', 'action': 'create_artifact', 'tempId': 'tmp:cart_file', 'basis': 'source_explicit',
             'reason': 'cart code', 'sourceRefs': [f"scan:{self.file['src/cart/cart.ts']} cart.ts"],
             'artifact': {'path': 'src/cart/cart.ts', 'bindings': [self.binding(nodes['Cart rule'])]}},
            {'opId': 'op_user_file', 'action': 'create_artifact', 'tempId': 'tmp:user_file', 'basis': 'source_explicit',
             'reason': 'user code',
             'artifact': {'path': 'src/user/user.ts',
                          'bindings': [self.binding(nodes['Login rule'], nodePath='/content/description')]}},
            {'opId': 'op_link', 'action': 'link_nodes', 'basis': 'inferred', 'reason': 'totals need audit',
             'from': nodes['Totals'], 'to': nodes['Audit'], 'type': 'depends_on'}])
        ledger = link_batch(ledger, 'b_code', 'prop_code', proposal=value)
        plan = self.apply(value)
        return ledger, plan

    def test_compile_carries_artifact_sourcerefs_and_leaves_uncited_operations_unchanged(self):
        nodes = self.seed()
        _, plan = self.code_batch(nodes)
        ops = {op['id']: op for op in plan['changeSet']['operations']}
        self.assertEqual(ops['op_cart_file']['sourceRefs'], [f"scan:{self.file['src/cart/cart.ts']} cart.ts"])
        self.assertNotIn('sourceRefs', ops['op_user_file'])
        artifact = self.json_of('--project', self.app, 'artifacts', '--path', 'src/cart/cart.ts')
        artifact = artifact[0] if isinstance(artifact, list) else artifact['artifacts'][0]
        update = {'opId': 'op_cart_more', 'action': 'update_artifact', 'basis': 'source_explicit', 'reason': 'more',
                  'sourceRefs': ['scan:inventory'], 'artifactId': artifact['id'], 'expectedRevision': artifact['revision'],
                  'changes': [{'op': 'add', 'path': '/bindings/-', 'value': self.binding(nodes['Totals'])}]}
        delete = {'opId': 'op_cart_gone', 'action': 'delete_artifact', 'basis': 'inferred', 'reason': 'gone',
                  'sourceRefs': ['scan:inventory'], 'artifactId': artifact['id'], 'expectedRevision': artifact['revision']}
        for op in (update, delete):
            change, _ = compile_proposal(proposal(f"prop_{op['opId'][3:]}", [op]), self.app / '.inspan')
            self.assertEqual(change['operations'][0]['sourceRefs'], ['scan:inventory'], op['action'])

    def test_validate_proposal_accepts_and_checks_scan_refs_on_artifact_operations(self):
        self.seed()
        inventory = self.save('inventory.json', self.inventory)
        run = __import__('test_bulk_where_decide').run

        def check(name, refs):
            value = proposal(f'prop_{name}', [{'opId': 'op_total', 'action': 'create_artifact', 'tempId': 'tmp:total',
                                               'basis': 'source_explicit', 'reason': 'x', 'sourceRefs': refs,
                                               'artifact': {'path': 'src/cart/total.ts', 'bindings': []}}])
            return run('--project', self.app, 'validate-proposal', self.save(f'{name}.json', value), '--inventory', inventory)

        code, out, err = check('good', [f"scan:{self.file['src/cart/total.ts']}"])
        self.assertEqual(code, 0, out + err)
        code, out, err = check('bad', ['scan:f_nope'])
        self.assertNotEqual(code, 0)
        self.assertIn('unknown scan reference f_nope', out + err)

    def test_where_follows_cited_artifacts_and_the_files_artifact_to_bound_nodes(self):
        nodes = self.seed()
        ledger, _ = self.code_batch(nodes)
        cart = bulk_where(ledger, self.index, 'src/cart/cart.ts')['sections'][0]
        first = cart['candidates'][0]
        self.assertEqual((first['id'], first['match']), (nodes['Cart rule'], 'sourceRef'))
        self.assertEqual(len(first['artifactIds']), 1)
        self.assertEqual([(a['match'], a['path']) for a in cart['artifacts']], [('sourceRef', 'src/cart/cart.ts')])
        # user.ts was registered without a citation; its bound Node is a binding match with the nodePath.
        user = bulk_where(ledger, self.index, 'src/user/user.ts')['sections'][0]
        self.assertEqual(user['state'], 'reflected')
        bound = [c for c in user['candidates'] if c['match'] == 'binding']
        self.assertEqual([c['id'] for c in bound], [nodes['Login rule']])
        self.assertEqual(bound[0]['bindings'][0]['nodePath'], '/content/description')
        self.assertEqual([(a['match'], a['path']) for a in user['artifacts']], [('path', 'src/user/user.ts')])
        # A file without an Artifact has none.
        total = bulk_where(ledger, self.index, 'src/cart/total.ts')['sections'][0]
        self.assertEqual((total['artifacts'], [c['match'] for c in total['candidates'] if c['match'] != 'text']), ([], []))

    def test_map_counts_cited_artifacts_as_exact_and_lists_bound_nodes(self):
        nodes = self.seed()
        ledger, _ = self.code_batch(nodes)
        found = source_map(ledger, self.index)
        section = {s['path']: s for s in found['sections']}
        self.assertEqual(section['src/cart/cart.ts']['exactNodeIds'], [nodes['Cart rule']])
        self.assertEqual(found['nodes'][nodes['Cart rule']]['exact'][0]['sectionId'], section['src/cart/cart.ts']['id'])
        self.assertIn('artifactIds', found['nodes'][nodes['Cart rule']]['exact'][0])
        self.assertEqual(section['src/user/user.ts']['exactNodeIds'], [])
        self.assertEqual(section['src/user/user.ts']['boundNodeIds'], [nodes['Login rule']])
        files = {f['path']: f for f in found['files']}
        self.assertEqual(files['src/user/user.ts']['boundNodeIds'], [nodes['Login rule']])
        self.assertEqual(files['src/cart/total.ts']['boundNodeIds'], [])

    def test_a_cited_artifact_does_not_take_a_nodes_origin_from_the_batch_that_wrote_it(self):
        ledger, _ = make_batch(self.ledger, self.index, paths=['README.md'], batch_id='b_doc', max_chars=200000)
        value = proposal('prop_doc', [node_op('cart', 'Cart rule')])
        ledger = link_batch(ledger, 'b_doc', 'prop_doc', proposal=value)
        self.apply(value)
        node = next(n['id'] for n in self.json_of('--project', self.app, 'list') if n['title'] == 'Cart rule')
        ledger, _ = make_batch(ledger, self.index, paths=['src/**'], batch_id='b_code', max_chars=200000)
        value = proposal('prop_code', [{
            'opId': 'op_cart_file', 'action': 'create_artifact', 'tempId': 'tmp:cart_file', 'basis': 'source_explicit',
            'reason': 'cart code', 'sourceRefs': [f"scan:{self.file['src/cart/cart.ts']}"],
            'artifact': {'path': 'src/cart/cart.ts', 'bindings': [self.binding(node)]}}])
        ledger = link_batch(ledger, 'b_code', 'prop_code', proposal=value)
        self.apply(value)
        found = source_map(ledger, self.index)
        files = {f['path']: f for f in found['files']}
        self.assertEqual((files['README.md']['approxNodeIds'], files['src/cart/cart.ts']['exactNodeIds']), ([node], [node]))
        entry = found['nodes'][node]
        self.assertEqual(entry['approx']['batchId'], 'b_doc')
        self.assertEqual(entry['batchIds'], ['b_code', 'b_doc'])
        self.assertEqual(sorted(entry['fileIds']), sorted([self.file['README.md'], self.file['src/cart/cart.ts']]))

    def test_batches_list_nodes_reached_by_new_edges_and_bindings(self):
        nodes = self.seed()
        ledger, _ = self.code_batch(nodes)
        expected = sorted(nodes[title] for title in ('Cart rule', 'Login rule', 'Totals', 'Audit'))
        status = {b['batchId']: b for b in ledger_status(ledger, self.index)['batches']}
        self.assertEqual((status['b_code']['nodeIds'], status['b_code']['linkedNodeIds']), ([], expected))
        mapped = {b['batchId']: b for b in source_map(ledger, self.index)['batches']}
        self.assertEqual(mapped['b_code']['linkedNodeIds'], expected)

    def test_a_design_index_outside_the_application_has_no_artifacts(self):
        from inspan.core.bulk_input import build_index, classify_by_rules, scan_folder
        from inspan.intake.ledger import ledger_init
        self.seed()
        self.write('docs/src/cart/cart.ts', 'export function addItem() {}\n')
        index = build_index(classify_by_rules(scan_folder(self.root / 'docs'), ['**=design'], actor='u'))
        where = bulk_where(ledger_init(index, self.app), index, 'src/cart/cart.ts')
        self.assertEqual(where['sections'][0]['artifacts'], [])
        self.assertEqual(where['warnings'], [], 'a design index kept outside the application is not a moved copy')

    def test_where_warns_on_a_moved_index_and_root_restores_binding_candidates(self):
        import shutil
        from inspan.core.bulk_input import with_root
        nodes = self.seed()
        ledger, _ = self.code_batch(nodes)
        # The index was built from another checkout of the same files: its root lies outside the project.
        moved = self.root / 'elsewhere'
        shutil.copytree(Path(self.index['root']), moved)
        index = {**self.index, 'root': str(moved)}
        where = bulk_where(ledger, index, 'src/user/user.ts')
        self.assertEqual([w['code'] for w in where['warnings']], ['index_root_outside_project'])
        self.assertEqual(where['sections'][0]['artifacts'], [])
        fixed = bulk_where(ledger, with_root(index, self.index['root']), 'src/user/user.ts')
        self.assertEqual(fixed['warnings'], [])
        self.assertEqual([c['id'] for c in fixed['sections'][0]['candidates'] if c['match'] == 'binding'],
                         [nodes['Login rule']])


if __name__ == '__main__':
    unittest.main()
