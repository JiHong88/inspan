"""Design gaps from an end-to-end run on a large real project: impact explanations, Balanced artifact policy and its reasons,
annotation content keys, content-schema binding guidance, compile/prepare --replace, revision-mismatch detail."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import json
import os

from test_impact_hops import HopProjectCase
from test_cli import TemporaryProject, BOOTSTRAP
from inspan.core.apply_engine import ApplyError, apply_changeset, prepare_apply, request_hash, validate_contract
from inspan.core.approval import approval_requirement, artifact_review
from inspan.core.content_validation import ContentValidator
from inspan.core.query import ModelQuery
from inspan.core.impact_paths import annotation_path
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.validate_proposal import check_proposal


class ImpactExplanationTests(HopProjectCase):
    """n_product -> n_consumer -> n_foundation <- n_architecture (all confirmed depends_on)."""

    def edit(self, changes, node_id='n_foundation', suffix='gap'):
        node = self.read(f'model/nodes/{node_id}.json')
        return self.proposal_with([self.operation('update_node', nodeId=node_id, expectedRevision=node['revision'],
                                                  changes=changes)], suffix)

    def test_every_candidate_names_the_seed_and_the_edge_it_depends_through(self):
        prepared = self.prepared(self.edit([{'op': 'add', 'path': '/content/scope', 'value': 'warehouse'}]))
        analysis = prepared['impactAnalysis']
        self.assertEqual(analysis['status'], 'computed')
        self.assertEqual(analysis['seeds'], [{'nodeId': 'n_foundation', 'changes': ['content'],
                                              'paths': ['/content/scope']}])
        self.assertEqual(set(analysis['causes']), {item['nodeId'] for item in prepared['impacts']})
        self.assertEqual(analysis['causes']['n_product'], [{
            'kind': 'upstream_change', 'nodeId': 'n_foundation', 'edgeId': 'e_product', 'edgeType': 'depends_on',
            'direction': 'outgoing'}])
        self.assertEqual(analysis['causes']['n_consumer'][0]['edgeId'], 'e_consumer')
        # The compile output carries the same explanation for the author.
        info = compile_proposal(self.edit([{'op': 'add', 'path': '/content/scope', 'value': 'warehouse'}]),
                                self.project)[1]
        self.assertEqual(info['impactAnalysis']['causes'], analysis['causes'])
        validate_contract(prepared, 'prepared-apply.schema.json')

    def test_an_empty_impact_list_is_computed_none_not_unknown(self):
        prepared = self.prepared(self.edit([{'op': 'add', 'path': '/content/scope', 'value': 'x'}], 'n_product'))
        self.assertEqual(prepared['impacts'], [])
        self.assertEqual(prepared['impactAnalysis']['status'], 'computed')
        self.assertEqual(prepared['impactAnalysis']['causes'], {})
        self.assertEqual(prepared['impactAnalysis']['seeds'][0]['nodeId'], 'n_product')

    def test_annotation_keys_propagate_nothing_but_design_paths_still_do(self):
        self.assertTrue(annotation_path('/content/x-codeObservations/0'))
        self.assertFalse(annotation_path('/content/codeObservations'))
        self.assertFalse(annotation_path('/x-title'))
        notes = self.prepared(self.edit([{'op': 'add', 'path': '/content/x-codeObservations',
                                          'value': ['raw fetch in InboundService']}]))
        self.assertEqual(notes['impacts'], [])
        self.assertEqual(notes['impactAnalysis']['seeds'], [])
        self.assertEqual(notes['impactAnalysis']['notPropagated'], [{
            'nodeId': 'n_foundation', 'paths': ['/content/x-codeObservations'], 'reason': 'annotation_only'}])
        self.assertFalse(notes['approvalRequirement']['required'])
        self.assertEqual(self.apply(notes)['status'], 'applied')
        # A plain key with the same data still propagates (the old codeObservations convention).
        plain = self.prepared(self.edit([{'op': 'add', 'path': '/content/codeObservations', 'value': ['x']}],
                                        suffix='plain'))
        self.assertEqual({item['nodeId'] for item in plain['impacts']}, {'n_consumer', 'n_product', 'n_architecture'})
        # Mixed: only the design path seeds.
        mixed = self.prepared(self.edit([{'op': 'add', 'path': '/content/x-knownGaps', 'value': ['y']},
                                         {'op': 'add', 'path': '/content/limits', 'value': 3}], suffix='mixed'))
        self.assertEqual(mixed['impactAnalysis']['seeds'][0]['paths'], ['/content/limits'])
        self.assertTrue(mixed['impacts'])

    def test_a_suggested_link_from_an_existing_node_is_no_candidate_a_confirmed_one_is(self):
        def link(basis, suffix):
            return self.proposal_with([self.operation('link_nodes', basis=basis, **{
                'from': 'n_architecture', 'to': 'n_product', 'type': 'depends_on'})], suffix)
        suggested = self.prepared(link('inferred', 'suggested'))
        self.assertEqual(suggested['impacts'], [])
        self.assertEqual(suggested['impactAnalysis']['notPropagated'][0]['reason'], 'non_propagating_relation')
        confirmed = self.prepared(link('user_explicit', 'confirmed'))
        causes = confirmed['impactAnalysis']['causes']['n_architecture']
        self.assertEqual([c['kind'] for c in causes], ['relation_change'])
        self.assertEqual((causes[0]['change'], causes[0]['toNodeId'], causes[0]['direction']),
                         ('create', 'n_product', 'outgoing'))

    def test_plan_listed_candidates_say_so(self):
        change = self.compile(self.edit([{'op': 'add', 'path': '/content/scope', 'value': 'x'}], 'n_product'))
        change['impacts'] = [{'nodeId': 'n_architecture', 'viaEdgeIds': [], 'decision': 'review', 'reason': 'Author'}]
        prepared = prepare_apply(self.project, change)
        self.assertEqual(prepared['impactAnalysis']['causes'], {'n_architecture': [{'kind': 'plan_listed'}]})

    def test_a_request_without_its_explanations_is_refused(self):
        prepared = self.prepared(self.edit([{'op': 'add', 'path': '/content/scope', 'value': 'x'}]))
        # A request without its explanations is not a valid request.
        broken = deepcopy(prepared)
        broken.pop('impactAnalysis')
        with self.assertRaises(ApplyError):
            validate_contract(broken, 'prepared-apply.schema.json')
        # Without requiredBy as well it is still not a valid request: Apply refuses its contract.
        bare = deepcopy(broken)
        bare['approvalRequirement'].pop('requiredBy')
        bare['requestHash'] = request_hash(bare)
        with self.assertRaises(ApplyError) as caught:
            validate_contract(bare, 'prepared-apply.schema.json')
        self.assertIn("'impactAnalysis' is a required property", str(caught.exception))
        self.assertIn("'requiredBy' is a required property", str(caught.exception))
        before = self.read('model/nodes/n_foundation.json')
        with self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, bare, self.approve(bare))
        self.assertEqual(caught.exception.code, 'INVALID_CONTRACT')
        self.assertEqual(self.read('model/nodes/n_foundation.json'), before)


class RevisionDetailTests(HopProjectCase):
    def test_stale_revisions_name_the_current_revision_and_the_change_that_moved_it(self):
        first = self.node_edit(title='First edit', suffix='first')
        stale = deepcopy(first)
        stale['proposalId'] = 'prop_gap_stale'
        source = self.record(first)
        from inspan.core.apply_engine import describe_stale
        with self.assertRaises(CompileError) as caught:
            self.compile(stale)
        entries = describe_stale(self.project, caught.exception.stale)
        self.assertEqual(entries[0]['currentRevision'], 2)
        self.assertEqual(entries[0]['changedBy'], {'changeSetId': source['changeSetId'],
                                                   'transactionId': source['transactionId']})
        reported = check_proposal(stale, self.project)['staleRevisions']
        self.assertEqual(describe_stale(self.project, reported)[0]['changedBy']['changeSetId'], source['changeSetId'])
        # A plan compiled before the move: prepare names the revision and the ChangeSet.
        plan = self.compile(self.node_edit(title='Late', suffix='late'))
        self.record(self.node_edit(title='Second edit', suffix='second'))
        error = self.expect_error('PRECONDITION_CONFLICT', prepare_apply, self.project, plan)
        self.assertIn('expectedRevision 2, current revision 3, last changed by chg_', str(error))


class BalancedArtifactTests(HopProjectCase):
    def setUp(self):
        super().setUp()
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'balanced'}
        self.write('config.json', config)

    def register(self, status, basis='source_explicit', suffix='file', node_id='n_product'):
        return self.proposal_with([self.operation('create_artifact', basis=basis, tempId='tmp:file', artifact={
            'path': f'src/{suffix}.py', 'bindings': [{'nodeId': node_id, 'relation': 'implements', 'status': status,
                                                      'reason': 'Implements it'}]})], suffix)

    def test_registering_a_file_with_suggested_bindings_is_additive(self):
        prepared = self.prepared(self.register('suggested', basis='inferred'))
        policy = prepared['approvalRequirement']
        self.assertEqual((policy['required'], policy['balancedReviewReasons'], policy['requiredBy']), (False, [], []))
        self.assertEqual(apply_changeset(self.project, prepared)['status'], 'applied')

    def test_a_confirmed_binding_is_reviewed_and_the_request_says_which_operation(self):
        prepared = self.prepared(self.register('confirmed'))
        policy = prepared['approvalRequirement']
        self.assertTrue(policy['required'])
        self.assertEqual(policy['balancedReviewReasons'], ['artifact_change'])
        rule = policy['requiredBy'][0]
        self.assertEqual((rule['rule'], rule['reason'], rule['operationIds']),
                         ('balanced_review', 'artifact_change', ['op_create_artifact']))
        self.assertIn('adds a confirmed binding', rule['message'])

    def test_artifact_review_rules(self):
        binding = {'nodeId': 'n_product', 'relation': 'implements', 'status': 'suggested', 'reason': 'r'}
        before = {'id': 'a_x', 'path': 'src/a.py', 'revision': 1, 'bindings': [binding]}
        added = dict(before, revision=2, bindings=[binding, dict(binding, nodeId='n_consumer')])
        self.assertIsNone(artifact_review(before, added))
        self.assertIn('confirmed', artifact_review(before, dict(added, bindings=[binding, dict(binding, status='confirmed')])))
        self.assertIn('existing binding', artifact_review(before, dict(before, bindings=[dict(binding, status='confirmed')])))
        self.assertIn('path', artifact_review(before, dict(before, path='src/b.py')))
        self.assertIn('deletes', artifact_review(before, None))
        self.assertIsNone(artifact_review(None, before))

    def test_bound_nodes_must_still_be_draft(self):
        node = self.read('model/nodes/n_product.json')
        node['lifecycle'] = 'approved'
        self.write('model/nodes/n_product.json', node)
        policy = self.prepared(self.register('suggested', basis='inferred'))['approvalRequirement']
        self.assertEqual(policy['balancedReviewReasons'], ['non_draft_node'])
        self.assertEqual(policy['requiredBy'][0]['nodeIds'], ['n_product'])

    def test_strict_and_contextless_callers_keep_their_rules(self):
        config = self.read('config.json')
        config['approval'] = {'defaultMode': 'strict'}
        self.write('config.json', config)
        policy = self.prepared(self.register('suggested', basis='inferred'))['approvalRequirement']
        self.assertTrue(policy['required'])
        self.assertEqual(policy['requiredBy'][0]['rule'], 'strict_mode')
        # A direct caller without effects reviews every Artifact operation.
        query = ModelQuery(self.project)
        direct = approval_requirement({'approval': {'defaultMode': 'balanced'}}, query.nodes, {'n_product'}, set(),
                                      operations=[{'id': 'op_a', 'entity': 'artifact', 'action': 'create',
                                                   'data': {}}], impacts=[])
        self.assertEqual(direct['balancedReviewReasons'], ['artifact_change'])
        self.assertNotIn('requiredBy', direct)


class AnnotationSchemaTests(HopProjectCase):
    RULE = {'description': 'Order', 'states': ['open', 'done'],
            'transitions': [{'from': 'open', 'to': 'done', 'condition': 'shipped'}], 'rules': ['one way']}

    def node(self, content):
        return {'id': 'n_rule', 'layer': 'L1', 'type': 'domain_rule', 'content': content}

    def test_the_state_machine_accepts_x_keys_only_and_keeps_its_own_checks(self):
        default = ContentValidator()
        chosen = ContentValidator({'validation': {'contentSchemas': [
            {'layer': 'L1', 'type': 'domain_rule', 'schemaId': 'core.state-machine', 'version': '0.0.1'}]}})
        noted = dict(self.RULE, **{'x-codeObservations': ['InboundService skips the done check']})
        for validator in (default, chosen):
            self.assertEqual(validator.validate(self.node(noted))[1], [])
            self.assertTrue(validator.validate(self.node(dict(self.RULE, notes=['x'])))[1])  # other keys still refused
            bad = dict(noted, transitions=[{'from': 'open', 'to': 'gone', 'condition': 'c'}])
            self.assertIn('undefined state', validator.validate(self.node(bad))[1][0])
        self.assertEqual(chosen.binding(self.node(noted))['source'], 'config')
        self.assertTrue(chosen.binding(self.node(noted))['annotations'])
        guidance = default.binding(self.node(noted))
        self.assertEqual((guidance['bound'], guidance['source'], guidance['annotations'], guidance['schemaId'],
                          guidance['version']), (True, 'default', True, 'core.state-machine', '0.0.1'))
        self.assertEqual(guidance['message'], '(L1, domain_rule) is checked by core.state-machine@0.0.1 (built-in default).')

    def test_content_schemas_for_a_node_says_first_whether_a_schema_is_bound(self):
        result = ModelQuery(self.project).get_content_schemas('n_product')
        self.assertEqual(next(iter(result)), 'node')
        binding = result['node']['binding']
        self.assertFalse(binding['bound'])
        self.assertIn('No content schema is bound to (L2, design_rule)', binding['message'])
        self.assertIn('/validation/contentSchemas', binding['message'])
        self.assertIn('catalog', result)


class PlanOutputTests(TemporaryProject):
    def test_existing_out_is_refused_before_computing_and_replace_swaps_it(self):
        self.init_unbound()
        existing = self.save("plan.json", {"keep": True})
        refused = self.execute("compile", BOOTSTRAP, "--out", existing, code=2)
        self.assertEqual(refused.stdout, "")
        error = json.loads(refused.stderr)["error"]
        self.assertEqual(error["code"], "OUTPUT_WRITE_FAILED")
        self.assertIn("pass --replace", error["message"])
        self.execute("compile", BOOTSTRAP, "--out", existing, "--replace")
        plan = json.loads(existing.read_text(encoding="utf-8"))
        self.assertIn("changeSet", plan)
        prepared = self.directory / "prepared.json"
        self.execute("prepare", existing, "--out", prepared)
        self.execute("prepare", existing, "--out", prepared, "--replace")
        self.assertEqual(json.loads(prepared.read_text(encoding="utf-8"))["kind"], "prepared_apply")
        self.assertEqual([p.name for p in self.directory.iterdir() if p.name.endswith(".tmp")], [])

    def test_replace_refuses_links_folders_managed_paths_and_a_missing_out(self):
        self.execute("init")
        target = self.save("real.json", {"keep": True})
        link = self.directory / "link.json"
        os.symlink(target, link)
        for out in (link, self.directory, self.store / "config.json"):
            with self.subTest(out=out):
                result = self.execute("compile", BOOTSTRAP, "--out", out, "--replace", code=2)
                self.assertEqual(json.loads(result.stderr)["error"]["code"], "OUTPUT_WRITE_FAILED")
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"keep": True})
        result = self.execute("compile", BOOTSTRAP, "--replace", code=2)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "INVALID_INPUT")
