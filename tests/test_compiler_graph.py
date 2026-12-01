"""Compiler graph contracts: cycle resolution, candidate evidence, ID reuse and size limits.

Every scenario runs on a temporary copy of tests/fixtures/minimal; approvals are fixture evidence.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
import subprocess
import sys

from test_apply_engine import ProjectCase, ROOT
from inspan.core.apply_engine import prepare_apply
from inspan.core.impact_paths import edge_ids
from inspan.core.query import ModelQuery
from inspan.core.model_store import encode_json
from inspan.core.impact import impact as impact_script
from inspan.core.proposal_compiler import CompileError, compile_proposal, json_patch
from inspan.core.validate import DEFAULT_MAX_NODE_BYTES, validate_documents, validate_project


class CompilerProjectCase(ProjectCase):
    def setUp(self):
        super().setUp()
        self.counter = 0

    def proposal_with(self, operations, proposal_id=None):
        self.counter += 1
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
                'proposalId': proposal_id or f'prop_graph_{self.counter}', 'status': 'ready',
                'summary': 'Synthetic fixture', 'operations': operations, 'questions': []}

    def operation(self, action, **values):
        return {'opId': 'op_' + action, 'action': action, 'basis': 'user_explicit',
                'reason': 'Synthetic fixture', **values}

    def edge(self, edge_id, source, target, **fields):
        value = {'schemaVersion': '0.0.1', 'id': edge_id, 'revision': 1, 'from': source, 'to': target,
                 'type': 'depends_on', 'status': 'confirmed', 'origin': 'human', 'reason': 'Fixture', **fields}
        self.write(f'model/edges/{edge_id}.json', value)
        return value

    def create(self, name='replacement', **content):
        return {'opId': 'op_create_' + name, 'action': 'create_node', 'tempId': 'tmp:' + name,
                'basis': 'user_explicit', 'reason': 'Synthetic fixture',
                'node': {'layer': 'L6', 'type': 'feature_specification', 'title': name,
                         'content': {'description': name, **content}}}

    def update(self, node_id='n_feat_012', value='Revised'):
        node = self.read(f'model/nodes/{node_id}.json')
        return self.operation('update_node', nodeId=node_id, expectedRevision=node['revision'],
                              changes=[{'op': 'replace', 'path': '/content/description', 'value': value}])

    def candidates(self, change):
        return {item['nodeId']: item for item in change['impacts']}


class CycleResolutionTests(CompilerProjectCase):
    """A pre-existing confirmed cycle must be escapable through ordinary Proposals."""

    def setUp(self):
        super().setUp()
        self.edge('e_cyc', 'n_dom_002', 'n_prd_003', type='implements')  # e_001: n_prd_003 -> n_dom_002
        errors, warnings = validate_project(self.project, quiet=True)
        self.assertEqual(errors, [])
        self.assertTrue(any('cyclic confirmed dependency' in w for w in warnings))

    def test_unrelated_proposal_names_every_cycle_edge_with_its_type_and_the_remedy(self):
        with self.assertRaises(CompileError) as caught:
            self.compile(self.proposal_with([self.update()]))
        message = str(caught.exception)
        self.assertIn('pre-existing confirmed dependency cycle', message)
        self.assertIn('[e_001 depends_on]', message)
        self.assertIn('[e_cyc implements]', message)
        self.assertIn('unlink_nodes or update_edge', message)
        self.assertIn('every confirmed Edge type except related_to', message)

    def test_unlink_or_reject_breaks_the_cycle_and_compiles(self):
        unlink = self.compile(self.proposal_with([
            self.operation('unlink_nodes', edgeId='e_cyc', expectedRevision=1), self.update()]))
        self.assertEqual([op['action'] for op in unlink['operations']], ['update', 'delete'])
        reject = self.compile(self.proposal_with([self.operation(
            'update_edge', edgeId='e_cyc', expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/status', 'value': 'rejected'}])]))
        self.assertEqual(reject['operations'][0]['targetId'], 'e_cyc')

    def test_cycle_breaking_proposal_prepares_and_applies_while_the_final_graph_is_still_checked(self):
        # Apply, like the Compiler, judges the final graph: the current cycle does not
        # block the change that removes it, and a change that leaves it is refused.
        unlink = self.compile(self.proposal_with([
            self.operation('unlink_nodes', edgeId='e_cyc', expectedRevision=1), self.update()]))
        prepared = prepare_apply(self.project, unlink)
        self.assertEqual(self.apply(prepared)['status'], 'applied')
        self.assertNotIn('e_cyc', ModelQuery(self.project).edges)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        # A plan compiled on the acyclic model keeps its preconditions when a cycle is
        # imported afterwards, but the final graph it would leave is refused.
        stale = self.compile(self.proposal_with([self.update(value='Later revision')]))
        self.edge('e_cyc2', 'n_dom_002', 'n_prd_003', type='verifies')
        error = self.expect_error('DEPENDENCY_CYCLE', prepare_apply, self.project, stale)
        self.assertIn('final graph', str(error))
        self.assertIn('n_dom_002', str(error))

    def test_breaking_one_cycle_while_adding_another_is_still_rejected_as_new(self):
        proposal = self.proposal_with([
            self.operation('unlink_nodes', edgeId='e_cyc', expectedRevision=1),
            self.operation('link_nodes', **{'from': 'n_dom_002', 'to': 'n_ux_005', 'type': 'verifies'})])
        with self.assertRaisesRegex(CompileError, 'new confirmed dependency cycle: n_dom_002 -\\[e_[0-9a-f]+ verifies\\]-> '
                                                  'n_ux_005 -\\[e_002 depends_on\\]-> n_dom_002; .*remove, reject or re-point'):
            self.compile(proposal)


class CandidateEvidenceTests(CompilerProjectCase):
    def test_candidate_found_through_a_planned_edge_records_that_edge_id(self):
        change = self.compile(self.proposal_with([
            self.operation('link_nodes', **{'from': 'n_ux_005', 'to': 'n_feat_012', 'type': 'depends_on'}),
            self.update()]))
        new_edge = next(op['targetId'] for op in change['operations'] if op['entity'] == 'edge')
        self.assertEqual(edge_ids(change, 'n_ux_005'), [new_edge])
        self.assertEqual(change['schemaVersion'], '0.0.1')
        snapshot = self.snapshot()
        snapshot[f'changes/{change["id"]}.json'] = json.dumps(change).encode('utf-8')
        errors, warnings = validate_documents(snapshot)
        self.assertEqual(errors, [])
        self.assertFalse(any('missing viaEdgeId' in w or 'missing impact hop' in w for w in warnings), warnings)
        prepared = prepare_apply(self.project, change)
        self.assertEqual(edge_ids(prepared, 'n_ux_005'), [new_edge])
        result = self.apply(prepared)
        self.assertEqual(result['status'], 'applied')
        history = self.read(f'changes/{result["changeSetId"]}.json')
        self.assertEqual(edge_ids(history, 'n_ux_005'), [new_edge])
        self.assertIn(new_edge, ModelQuery(self.project).edges)

    def test_unlinking_a_non_propagating_relation_creates_no_dependency_change_candidate(self):
        self.edge('e_sug', 'n_feat_012', 'n_dom_002', status='suggested')
        self.edge('e_rel', 'n_arc_008', 'n_feat_012', type='related_to')
        for edge_id in ('e_sug', 'e_rel'):
            with self.subTest(edge=edge_id):
                change = self.compile(self.proposal_with([self.operation('unlink_nodes', edgeId=edge_id, expectedRevision=1)]))
                self.assertEqual(change['impacts'], [])
                # Apply recomputes the same candidates, so prepare and the history agree with compile.
                prepared = prepare_apply(self.project, change)
                self.assertEqual(prepared['impacts'], [])
                self.assertNotIn('impact_review', prepared['approvalRequirement'].get('balancedReviewReasons', []))
        change = self.compile(self.proposal_with([self.operation('unlink_nodes', edgeId='e_004', expectedRevision=1)]))
        self.assertEqual(self.candidates(change)['n_feat_012']['reason'], 'Outgoing dependency relation was changed')
        self.assertEqual(prepare_apply(self.project, change)['impacts'], change['impacts'])

    def test_confirming_a_suggested_or_rejected_relation_makes_only_its_source_a_candidate(self):
        # An Edge decision changes no Node content, so nothing propagates past the source (confirmation_only), but
        # the source is checked against the target's current content: a change of the target made while the Edge
        # was suggested reached it only as a suggested-only warning.
        self.edge('e_sug', 'n_feat_012', 'n_dom_002', status='suggested')
        self.edge('e_rej', 'n_arc_008', 'n_feat_012', status='rejected')
        self.edge('e_dep', 'n_ux_005', 'n_arc_008')  # a confirmed dependent of e_rej's source: not reached
        for edge_id, source in (('e_sug', 'n_feat_012'), ('e_rej', 'n_arc_008')):
            with self.subTest(edge=edge_id):
                change, meta = compile_proposal(self.proposal_with([self.operation(
                    'update_edge', edgeId=edge_id, expectedRevision=1,
                    changes=[{'op': 'replace', 'path': '/status', 'value': 'confirmed'}])]), self.project)
                self.assertEqual(change['impacts'], [{'nodeId': source, 'viaEdgeIds': [], 'decision': 'review',
                                                      'reason': 'Outgoing dependency relation was changed'}])
                self.assertEqual(meta['impactAnalysis']['notPropagated'],
                                 [{'edgeId': edge_id, 'reason': 'confirmation_only'}])
                self.assertEqual(meta['impactAnalysis']['seeds'], [])
                self.assertEqual([cause['kind'] for cause in meta['impactAnalysis']['causes'][source]],
                                 ['relation_change'])
                self.assertEqual(prepare_apply(self.project, change)['impacts'], change['impacts'])
        # Confirming with a new endpoint is a relation change: the source and its dependents are candidates.
        change = self.compile(self.proposal_with([self.operation(
            'update_edge', edgeId='e_sug', expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/status', 'value': 'confirmed'},
                     {'op': 'replace', 'path': '/to', 'value': 'n_ux_005'}])]))
        self.assertEqual(self.candidates(change)['n_feat_012']['reason'], 'Outgoing dependency relation was changed')
        self.assertEqual(prepare_apply(self.project, change)['impacts'], change['impacts'])
        # Un-confirming a confirmed relation still makes its source a candidate.
        change = self.compile(self.proposal_with([self.operation(
            'update_edge', edgeId='e_004', expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/status', 'value': 'rejected'}])]))
        self.assertEqual(self.candidates(change)['n_feat_012']['reason'], 'Outgoing dependency relation was changed')

    def test_a_target_changed_while_the_edge_was_suggested_is_reviewed_at_its_confirmation(self):
        self.edge('e_sug', 'n_arc_008', 'n_feat_012', status='suggested')
        changed = self.apply(prepare_apply(self.project, self.compile(self.proposal_with(
            [self.update('n_feat_012', 'Changed while suggested')]))))
        self.assertEqual(self.read(f"changes/{changed['changeSetId']}.json")['impacts'], [])
        change = self.compile(self.proposal_with([self.operation(
            'update_edge', edgeId='e_sug', expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/status', 'value': 'confirmed'}])], 'prop_confirm'))
        self.assertEqual(list(self.candidates(change)), ['n_arc_008'])

    def test_suggested_only_candidates_are_marked_and_warned_but_never_propagated(self):
        self.edge('e_sug', 'n_feat_012', 'n_ux_005', status='suggested', watchPaths=['/content'])
        self.edge('e_sug_chain', 'n_arc_008', 'n_feat_012', status='suggested')
        query = ModelQuery(self.project)
        self.assertEqual({i['nodeId'] for i in query.impact('n_ux_005')}, set())
        self.assertEqual([i for i in query.impact('n_ux_005', include_suggested=True)], [
            {'nodeId': 'n_feat_012', 'depth': 1, 'viaEdgeIds': ['e_sug'], 'decision': 'review', 'basis': 'suggested'},
            {'nodeId': 'n_arc_008', 'depth': 2, 'viaEdgeIds': ['e_sug', 'e_sug_chain'], 'decision': 'review',
             'basis': 'suggested'}])
        self.assertEqual(query.impact('n_ux_005', ['/title'], include_suggested=True), [])
        confirmed = query.impact('n_dom_002', include_suggested=True)
        self.assertEqual([i for i in confirmed if 'basis' in i], [])
        self.assertEqual(confirmed, query.impact('n_dom_002'))
        change, meta = compile_proposal(self.proposal_with([self.update('n_ux_005')]), self.project)
        self.assertEqual(change['impacts'], [])
        self.assertEqual([w for w in meta['warnings'] if 'suggested' in w], [
            '2 Nodes are reachable only through suggested Edges; not impact candidates until those Edges '
            'are confirmed (compileInfo.suggestedOnly lists them)'])
        self.assertEqual(meta['suggestedOnly'], [
            {'nodeId': 'n_arc_008', 'viaEdgeIds': ['e_sug', 'e_sug_chain']},
            {'nodeId': 'n_feat_012', 'viaEdgeIds': ['e_sug']}])

    def test_suggested_pass_records_the_shortest_path_across_mixed_frontier_depths(self):
        # Confirmed: n_prd_003 -e_001-> n_dom_002, n_feat_012 -e_004-> n_prd_003 (depth 1, 2).
        # Suggested shortcuts from the root must not be visited after deeper confirmed Nodes.
        # Edge IDs follow the schema: a record that fails it is broken and never traversed.
        for edge_id in ('e_002', 'e_003'):
            (self.project / f'model/edges/{edge_id}.json').unlink()
        self.edge('e_sug_1', 'n_arc_008', 'n_dom_002', status='suggested')
        self.edge('e_sug_d', 'n_ux_005', 'n_feat_012', status='suggested')
        self.edge('e_conf_d', 'n_ux_005', 'n_arc_008')
        query = ModelQuery(self.project)
        found = {item['nodeId']: item for item in query.impact('n_dom_002', include_suggested=True)}
        self.assertEqual({nid: (item['depth'], item['viaEdgeIds']) for nid, item in found.items()}, {
            'n_prd_003': (1, ['e_001']), 'n_feat_012': (2, ['e_001', 'e_004']),
            'n_arc_008': (1, ['e_sug_1']), 'n_ux_005': (2, ['e_sug_1', 'e_conf_d']),
        })
        self.assertEqual([nid for nid, item in found.items() if 'basis' not in item], ['n_prd_003', 'n_feat_012'])
        self.assertEqual(query.impact('n_dom_002'), [item for item in found.values() if 'basis' not in item])

    def test_rejected_relation_duplicate_names_the_edge_and_the_status_remedy(self):
        edge = self.read('model/edges/e_002.json')
        edge['status'] = 'rejected'
        self.write('model/edges/e_002.json', edge)
        link = self.operation('link_nodes', **{'from': 'n_ux_005', 'to': 'n_dom_002', 'type': 'depends_on'})
        # The pre-check sees the plain case; the Compiler sees the final graph when e_002 is also edited.
        with self.assertRaisesRegex(CompileError, 'invalid proposal: op_link_nodes: redundant/duplicate link .* of e_002'
                                                  ' \\(status rejected\\); .*update_edge /status'):
            self.compile(self.proposal_with([link]))
        proposal = self.proposal_with([
            self.operation('update_edge', edgeId='e_002', expectedRevision=1,
                           changes=[{'op': 'replace', 'path': '/reason', 'value': 'Same relation'}]), link])
        with self.assertRaisesRegex(CompileError, 'op_link_nodes: duplicate logical edge .* of e_002 \\(status rejected\\);'
                                                  ' .*update_edge /status'):
            self.compile(proposal)
        enable = self.compile(self.proposal_with([self.operation(
            'update_edge', edgeId='e_002', expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/status', 'value': 'confirmed'}])]))
        self.assertEqual(enable['operations'][0]['targetId'], 'e_002')


class IdentityAndLimitTests(CompilerProjectCase):
    def test_reused_proposal_id_after_apply_points_to_a_new_proposal_id(self):
        """The applied record carries proposalHash: the same Proposal again is ALREADY_APPLIED (checked before the
        IDs it regenerates), other content under its proposalId is PROPOSAL_ID_REUSED; a record without
        proposalHash (compiled before it existed) keeps the old message."""
        proposal = self.proposal_with([self.create()], 'prop_reused')
        changeset = self.compile(proposal)
        self.apply(prepare_apply(self.project, changeset))
        with self.assertRaises(CompileError) as caught:
            self.compile(proposal)
        self.assertEqual(caught.exception.as_dict()['code'], 'ALREADY_APPLIED')
        self.assertEqual(caught.exception.as_dict()['changeSetId'], changeset['id'])
        retry = self.proposal_with([self.create('second')], 'prop_reused')
        with self.assertRaisesRegex(CompileError, 'proposalId prop_reused was already compiled into chg_.* use a new proposalId'):
            self.compile(retry)
        path = self.project / 'changes' / f"{changeset['id']}.json"
        record = json.loads(path.read_bytes())
        del record['proposalHash']
        path.write_bytes(encode_json(record))
        with self.assertRaisesRegex(CompileError, 'ChangeSet ID already exists: chg_.* proposalId prop_reused; use a new proposalId'):
            self.compile(retry)
        self.assertEqual(len(self.compile(self.proposal_with([self.create('second')]))['operations']), 1)

    def test_empty_pointer_tokens_are_rejected(self):
        for path in ('/content/', '/content//x', '/content/a//b'):
            with self.subTest(path=path):
                with self.assertRaisesRegex(CompileError, 'empty token'):
                    json_patch({'content': {'a': {}}}, [{'op': 'add', 'path': path, 'value': 'x'}])
                proposal = self.proposal_with([self.operation(
                    'update_node', nodeId='n_feat_012', expectedRevision=1,
                    changes=[{'op': 'add', 'path': path, 'value': 'x'}])])
                with self.assertRaisesRegex(CompileError, 'empty token'):
                    self.compile(proposal)

    def test_node_byte_ceiling_is_enforced_at_compile_and_configurable(self):
        proposal = self.proposal_with([self.create(blob='x' * DEFAULT_MAX_NODE_BYTES)])
        with self.assertRaisesRegex(CompileError, 'Node document is .* bytes; validation.maxNodeBytes allows 262144'):
            self.compile(proposal)
        with self.assertRaisesRegex(CompileError, 'maxNodeBytes allows 262144'):
            self.compile(self.proposal_with([self.operation(
                'update_node', nodeId='n_feat_012', expectedRevision=1,
                changes=[{'op': 'add', 'path': '/content/blob', 'value': 'x' * DEFAULT_MAX_NODE_BYTES}])]))
        config = self.read('config.json')
        config['validation'] = {'maxNodeBytes': 1024}
        self.write('config.json', config)
        with self.assertRaisesRegex(CompileError, 'maxNodeBytes allows 1024'):
            self.compile(self.proposal_with([self.create(blob='x' * 1024)]))
        self.assertEqual(self.compile(self.proposal_with([self.create()]))['operations'][0]['action'], 'create')

    def test_existing_oversize_node_is_a_warning_and_does_not_block_other_proposals(self):
        node = self.read('model/nodes/n_feat_012.json')
        node['content']['blob'] = 'x' * DEFAULT_MAX_NODE_BYTES
        self.write('model/nodes/n_feat_012.json', node)
        errors, warnings = validate_project(self.project, quiet=True)
        self.assertEqual(errors, [])
        self.assertEqual([w for w in warnings if 'maxNodeBytes' in w],
                         [f'n_feat_012: Node document is {len(encode_json(node))}'
                          f' bytes; validation.maxNodeBytes allows {DEFAULT_MAX_NODE_BYTES}'])
        self.assertEqual(self.compile(self.proposal_with([self.update('n_ux_005')]))['status'], 'awaiting_approval')


class ImpactScriptTests(CompilerProjectCase):
    def test_impact_script_delegates_to_the_query_api_and_prints_the_cli_shape(self):
        expected = ModelQuery(self.project).impact('n_dom_002', ['/content/states/1'])
        self.assertEqual(impact_script(self.project, 'n_dom_002', ['/content/states/1']), expected)
        process = subprocess.run([sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan.core.impact', str(self.project),
                                  'n_dom_002', '--changed-path', '/content/states/1'],
                                 capture_output=True, text=True, timeout=15, encoding='utf-8')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout), expected)
        self.assertEqual(process.stdout, json.dumps(expected, ensure_ascii=False, indent=2) + '\n')
        self.edge('e_sug', 'n_feat_012', 'n_dom_002', status='suggested')
        process = subprocess.run([sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan.core.impact', str(self.project),
                                  'n_dom_002', '--changed-path', '/title', '--include-suggested'],
                                 capture_output=True, text=True, timeout=15, encoding='utf-8')
        self.assertEqual(json.loads(process.stdout), [{'nodeId': 'n_feat_012', 'depth': 1, 'viaEdgeIds': ['e_sug'],
                                                       'decision': 'review', 'basis': 'suggested'}])
