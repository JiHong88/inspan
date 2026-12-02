"""The lighter finish loop and the code-only fix path.

`inspan fix` links and observes a bug fix whose design is already right, with no design ChangeSet; `forNodes`
lets an authored binding name an implementation-layer Node nobody changed, for a file Core can tell was written
(FIX_NODE_INVALID, FIX_FILE_UNWRITTEN). `inspan finish` no longer stops for suggested Edges (deferred), leaves an
Edge decision that needs approval waiting while it goes on, binds a Node the ChangeSet did not touch as a fix,
observes an impact candidate's unedited files at --review time, records no run when no test code verifies the
change (not_recorded) and judges `done` by this change's scope, the project's gate reported beside it.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import unittest
from pathlib import Path

from test_ai_decides import turn_ai_decides
import test_finish
from test_finish import APP, OUTPUT, TEST, FinishFixture
from test_init_preset import PresetJourney
from inspan.core.model_store import encode_json

OTHER = b'def other():\n    return 1\n'
TEST_OTHER = b'import unittest\nfrom other import other\n\n\nclass T(unittest.TestCase):\n    def test_other(self):\n' \
             b'        self.assertEqual(other(), 1)\n'


class FixFixture(FinishFixture):
    def proposal(self, name, *operations):
        return self.save(name + '.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + name, 'status': 'ready',
            'summary': 'Synthetic', 'questions': [], 'operations': list(operations)})

    def finished(self):
        """The fixture's ChangeSet finished: app.py and test_app.py bound to the screen and observed."""
        self.prepared()
        self.assertEqual(self.record()['status'], 'done')

    def other_node(self, layer='L3', node_type='screen', title='Other screen'):
        ids = self.created(self.node('other', layer, node_type, title))
        [node] = json.loads(self.execute('search', title).stdout)
        return node['key'], node['id']

    def fix(self, *args, code=0):
        result = self.execute('fix', '--format', 'json', *args, code=code)
        return json.loads(result.stdout) if result.stdout else json.loads(result.stderr)

    def fixed(self, token, exit_code='0', code=0, output=OUTPUT):
        (self.directory / 'design' / 'test.out').write_text(output)
        return self.fix('--ran', exit_code, '--output', 'design/test.out', '--token', token,
                        '--', 'python', '-m', 'unittest', code=code)

    def change_count(self):
        return len(json.loads(self.execute('log').stdout)['items'])


class FixCommandTests(FixFixture):
    def test_a_fix_of_a_bound_file_needs_no_changeset(self):
        self.finished()
        before = self.change_count()
        (self.directory / 'app.py').write_bytes(APP.replace(b'return a + b', b'return b + a'))
        first = self.fix('--why', 'add swapped its operands', '--file', 'app.py')
        self.assertEqual((first['status'], first['bind']), ('observed', None))
        self.assertEqual(first['nodes'], [self.key])
        [line] = first['nextArgv']
        self.assertIn('<exit code>', line['placeholders'])
        self.assertEqual(line['argv'][:3], ['inspan', 'fix', '--token'])
        self.assertEqual(first['blockedOn'], ['test_run'])
        second = self.fixed(first['token'])
        self.assertEqual((second['status'], second['testRun']['status'], second['testRun']['outcome']),
                         ('done', 'recorded', 'passed'))
        self.assertEqual((second['blockedOn'], second['humanItems'], second['exitCode']), ([], 0, 0))
        self.assertEqual(second['testRun']['nodeIds'], [self.node_id])
        self.assertEqual(self.change_count(), before)
        [record] = [json.loads(p.read_bytes()) for p in (self.store / 'test-runs').glob('*.json')
                    if json.loads(p.read_bytes())['id'] == second['testRun']['id']]
        self.assertNotIn('changeSetId', record['request'])
        self.assertEqual(record['request']['note'],
                         f"inspan fix: add swapped its operands; output {Path('design/test.out')}")

    def test_an_unregistered_test_file_is_bound_to_a_node_nobody_changed(self):
        self.finished()
        key, node_id = self.other_node()
        (self.directory / 'other.py').write_bytes(OTHER)
        (self.directory / 'test_other.py').write_bytes(TEST_OTHER)
        needs = self.fix('--why', 'other returned 0', '--file', 'other.py', '--file', 'test_other.py', code=1)
        self.assertEqual(needs['status'], 'needs_binding')
        self.assertEqual(needs['blockedOn'], ['ai_work', 'test_run'])
        self.assertEqual({item['path'] for item in needs['left']}, {'other.py', 'test_other.py'})
        first = self.fix('--why', 'other returned 0', '--file', 'other.py', '--file', 'test_other.py',
                         '--bind', f'other.py={key}', '--bind', f'test_other.py={key}')
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'))
        self.assertEqual(first['fixBindings'], [{'path': 'other.py', 'key': key}, {'path': 'test_other.py', 'key': key}])
        plan = json.loads((self.directory / first['bind']['proposal'].replace('.proposal.', '.plan.')).read_bytes())
        self.assertEqual({op['authoredFor']['nodeIds'][0] for op in plan['changeSet']['operations']}, {node_id})
        second = self.fixed(first['token'])
        self.assertEqual((second['status'], second['testRun']['nodeIds']), ('done', [node_id]))

    def test_no_test_code_records_no_run_and_a_failure_stays_open(self):
        self.finished()
        key, _ = self.other_node()
        (self.directory / 'other.py').write_bytes(OTHER)
        first = self.fix('--why', 'other returned 0', '--file', 'other.py', '--bind', f'other.py={key}')
        self.assertIn('not_recorded', ' '.join(first['notes']))
        second = self.fixed(first['token'])
        self.assertEqual((second['status'], second['testRun']['status']), ('done', 'not_recorded'))
        self.assertIn(f'unverified: {key}', ' '.join(second['notes']))
        failed = self.fixed(first['token'], exit_code='1', code=1)
        self.assertEqual((failed['status'], failed['testRun']['status']), ('open', 'not_recorded'))
        self.assertEqual((failed['blockedOn'], failed['exitCode']), (['test_run'], 1))

    def test_a_node_outside_the_implementation_layers_is_refused(self):
        self.finished()
        key, _ = self.other_node('L1', 'business_rule', 'Some rule', )
        (self.directory / 'other.py').write_bytes(OTHER)
        error = self.fix('--why', 'x', '--file', 'other.py', '--bind', f'other.py={key}', code=2)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('implementation layers', error['message'])


class ForNodesCompileTests(FixFixture):
    def compile_error(self, name, *operations):
        result = self.execute('compile', self.proposal(name, *operations), code=2)
        return json.loads(result.stderr)['error']

    def update(self, artifact, node_id):
        return {'opId': 'op_fix', 'action': 'update_artifact', 'basis': 'authored', 'forNodes': [node_id],
                'reason': 'Synthetic fix', 'artifactId': artifact['id'], 'expectedRevision': artifact['revision'],
                'changes': [{'op': 'add', 'path': '/bindings/-', 'value': {
                    'nodeId': node_id, 'relation': 'implements', 'status': 'confirmed', 'reason': 'Fixed to follow'}}]}

    def artifact(self, path):
        [found] = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == path]
        return found

    def test_an_unknown_node_and_an_unwritten_file_are_refused(self):
        self.finished()
        _, rule = self.other_node('L1', 'business_rule', 'Some rule')
        _, other = self.other_node()
        app = self.artifact('app.py')
        missing = dict(self.update(app, rule), forNodes=['n_no_such_node'])
        self.assertEqual(self.compile_error('fix_missing', missing)['code'], 'FIX_NODE_INVALID')
        # app.py is registered and its bytes are the observed ones: nothing shows it was edited.
        self.assertEqual(self.compile_error('fix_same', self.update(app, other))['code'], 'FIX_FILE_UNWRITTEN')
        (self.directory / 'app.py').write_bytes(APP + b'# fixed\n')
        compiled = json.loads(self.execute('compile', self.proposal('fix_written', self.update(app, other))).stdout)
        [op] = compiled['changeSet']['operations']
        self.assertEqual(op['authoredFor'], {'changeSetId': None, 'nodeIds': [other]})

    def test_a_node_outside_the_layers_is_reviewed(self):
        """A test of a business rule nobody changed: forNodes gives it no scope, so Balanced reviews the binding."""
        self.finished()
        _, rule = self.other_node('L1', 'business_rule', 'Some rule')
        app = self.artifact('app.py')
        result = json.loads(self.execute('change', self.proposal('fix_rule', self.update(app, rule)),
                                         '--format', 'json', code=4).stdout)
        self.assertEqual(result['status'], 'approval_required')
        self.assertTrue(any('fix_node_reviewed' in w for w in result['compileWarnings']), result['compileWarnings'])

    def test_a_registered_file_never_observed_is_reviewed(self):
        self.finished()
        _, other = self.other_node()
        (self.directory / 'lib.py').write_bytes(OTHER)
        self.execute('change', self.proposal('register_lib', {
            'opId': 'op_lib', 'action': 'create_artifact', 'tempId': 'tmp:lib', 'basis': 'inferred',
            'reason': 'Synthetic registration', 'artifact': {'path': 'lib.py', 'bindings': []}}))
        lib = self.artifact('lib.py')
        result = json.loads(self.execute('change', self.proposal('fix_lib', self.update(lib, other)), '--format',
                                         'json', code=4).stdout)
        self.assertEqual(result['status'], 'approval_required')
        self.assertTrue(any('fix_binding_reviewed' in w for w in result['compileWarnings']))

    def prepared_requirement(self, name, plan):
        return json.loads(self.execute('prepare', self.save(name + '.plan.json', plan)).stdout)['approvalRequirement']

    def test_node_ids_written_into_a_changeset_by_hand_are_still_reviewed(self):
        """Apply rebuilds the proof the Compiler asked for: nodeIds put back into a plan give no scope."""
        self.finished()
        _, other = self.other_node()
        (self.directory / 'lib.py').write_bytes(OTHER)
        self.execute('change', self.proposal('register_lib', {
            'opId': 'op_lib', 'action': 'create_artifact', 'tempId': 'tmp:lib', 'basis': 'inferred',
            'reason': 'Synthetic registration', 'artifact': {'path': 'lib.py', 'bindings': []}}))
        plan = json.loads(self.execute('compile', self.proposal('fix_lib', self.update(self.artifact('lib.py'), other)))
                          .stdout)
        [op] = plan['changeSet']['operations']
        self.assertNotIn('nodeIds', op['authoredFor'])
        self.assertTrue(self.prepared_requirement('compiled', plan)['required'])
        op['authoredFor']['nodeIds'] = [other]
        requirement = self.prepared_requirement('edited', plan)
        self.assertTrue(requirement['required'], requirement)
        self.assertIn('artifact_change', requirement['balancedReviewReasons'])

    def test_node_ids_lose_their_scope_once_the_file_is_back_to_its_observed_bytes(self):
        self.finished()
        _, other = self.other_node()
        app = self.artifact('app.py')
        (self.directory / 'app.py').write_bytes(APP + b'# fixed\n')
        plan = json.loads(self.execute('compile', self.proposal('fix_app', self.update(app, other))).stdout)
        self.assertFalse(self.prepared_requirement('written', plan)['required'])
        (self.directory / 'app.py').write_bytes(APP)  # the observed bytes again: nothing shows an edit
        self.assertTrue(self.prepared_requirement('unwritten', plan)['required'])


class LighterFinishTests(FixFixture):
    def test_bind_to_a_node_the_change_did_not_touch_is_a_fix_binding(self):
        key, other = self.other_node()
        first = self.finish('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                            '--bind', f'test_app.py={self.key},{key}')
        self.assertEqual(first['status'], 'observed', first)
        self.assertEqual(first['fixBindings'], [{'path': 'test_app.py', 'key': key}])
        token = json.loads((self.directory / first['token']).read_bytes())
        self.assertEqual(token['fixNodeIds'], [other])
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        second = self.record()
        self.assertEqual(sorted(second['testRun']['nodeIds']), sorted([self.node_id, other]))

    def test_an_edge_decision_waiting_for_approval_does_not_stop_finish(self):
        key, other = self.other_node()
        self.created(self.link(self.node_id, other, basis='inferred'))
        [edge] = json.loads(self.execute('edges', self.node_id).stdout)
        first = self.finish('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                            '--bind', f'test_app.py={self.key}', '--confirm-edge', edge['id'], 'The screen opens it')
        self.assertEqual(first['status'], 'observed', first)
        [waiting] = first['waitingOnPerson']
        self.assertIn('--observe', waiting['next'][0])
        self.assertIn('the Edge decision waits', ' '.join(first['notes']))
        self.assertTrue((self.directory / first['token']).exists())
        # The person approves and applies it with --observe: Core states the Edge decision as the reason.
        prepared = self.directory / first['edges']['proposal'].replace('.proposal.', '.prepared.')
        request = json.loads(prepared.read_bytes())
        approval = self.save('edge-approval.json', {
            'status': 'approved', 'requestHash': request['requestHash'],
            'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-11-12T12:00:00Z'})
        applied = json.loads(self.execute('apply', prepared, '--approval', approval, '--observe').stdout)
        self.assertEqual(applied['status'], 'applied')
        self.assertNotIn(applied['observations']['status'], ('failed', 'partial'), applied['observations'])
        reasons = [item for item in applied['observations']['items'] if item['status'] == 'recorded']
        for item in reasons:
            shown = json.loads(self.execute('artifact-observation', 'show', item['artifactId']).stdout)
            self.assertIn('only decided Edges', shown['latestRecord']['designChange']['reason'])
        # A re-run with the same decision (now applied) goes on without asking a reason for untouched files.
        again = self.finish('--confirm-edge', edge['id'], 'The screen opens it')
        self.assertEqual(again['status'], 'observed', again)
        self.assertNotIn('deferredEdges', again)

    def test_under_the_ai_decider_an_edge_decision_is_one_call(self):
        """Under AI decision mode --confirm-edge with --ai, --reason and --evidence records the AI decision and
        applies the Edge request in that call. Without them the waiting item's decideArgv is that same call; nothing
        waits on it (optional, never in blockedOn). The confirmation changes no Node content: its source is the only
        candidate (checked against the target), reviewed with the run."""
        key, other = self.other_node()
        self.created(self.link(self.node_id, other, basis='inferred'))
        [edge] = json.loads(self.execute('edges', self.node_id).stdout)
        turn_ai_decides(self.store, 'on')
        args = ('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                '--bind', f'test_app.py={self.key}', '--confirm-edge', edge['id'], 'The screen opens it')
        first = self.finish(*args)
        self.assertEqual(first['status'], 'observed', first)
        [waiting] = first['waitingOnPerson']
        self.assertEqual(waiting['decideArgv'][:3], ['inspan', 'finish', self.change_id])
        self.assertEqual(waiting['decideArgv'][-7:], ['--ai', 'ai:<name>', '--reason', '<why>', '--evidence',
                                                      '<what you checked>', '<what it showed>'])
        self.assertIn('--approve', waiting['next'][0])  # the person's line stays as the fallback
        self.assertNotIn('ai_decision', first['blockedOn'])  # optional: nothing waits on it
        text = self.execute('finish', self.change_id, *args).stdout
        self.assertIn('AI decision (AI decision mode, optional): ', text)
        self.assertIn('(records the decision and applies it)', text)
        decided = self.finish(*args, '--ai', 'claude', '--reason', 'The screen opens the other screen',
                              '--evidence', 'app.py', 'opens it')
        self.assertEqual((decided['status'], decided['edges']['status']), ('observed', 'applied'), decided)
        self.assertNotIn('waitingOnPerson', decided)
        self.assertNotIn('deferredEdges', decided)
        self.assertEqual(decided['edges']['proposal'], first['edges']['proposal'])  # the pending file, decided
        record = json.loads((self.store / 'changes' / f"{decided['edges']['changeSetId']}.json").read_bytes())
        self.assertEqual((record['approval']['approvedVia'], record['approval']['approvedBy']),
                         ('ai_decision', 'ai:claude'))
        self.assertEqual([item['nodeId'] for item in record['impacts']], [self.node_id])
        self.assertEqual(json.loads(self.execute('edge', edge['id']).stdout)['status'], 'confirmed')
        # The unedited files stay listed: the AI decision was the Edges', not a comparison of those files.
        self.assertEqual(decided['token'], first['token'])
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        target = f"{decided['edges']['changeSetId']}:{self.key}"
        left = self.record(code=1)
        self.assertEqual(left['status'], 'open', left)
        self.assertIn(f'--review {target}', ' '.join(left['next']))
        done = self.record('--review', target, 'no_change', 'It opens the other screen as designed',
                           '--actor', 'test-agent')
        self.assertEqual(done['status'], 'done', done)
        report = json.loads(self.execute('open-items', '--format', 'json').stdout)
        self.assertEqual(report['categories']['unreviewed']['items'], [])

    def test_an_approved_edge_request_is_applied_by_a_bare_rerun(self):
        """The approval file written after a stop (an AI decision, or the person's) is applied by the next finish
        call even without --confirm-edge: an approved request is never left behind."""
        key, other = self.other_node()
        self.created(self.link(self.node_id, other, basis='inferred'))
        [edge] = json.loads(self.execute('edges', self.node_id).stdout)
        turn_ai_decides(self.store, 'on')
        first = self.finish('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                            '--bind', f'test_app.py={self.key}', '--confirm-edge', edge['id'], 'The screen opens it')
        prepared = first['edges']['proposal'].replace('.proposal.', '.prepared.')
        self.execute('approve', prepared, '--ai', 'claude', '--reason', 'The screen opens the other screen',
                     '--evidence', 'app.py', 'opens it', '--out', prepared.replace('.prepared.', '.approval.'))
        again = self.finish()
        self.assertEqual((again['status'], again['edges']['status']), ('observed', 'applied'), again)
        self.assertIn('(edges) applied', ' '.join(again['notes']))
        self.assertEqual(json.loads(self.execute('edge', edge['id']).stdout)['status'], 'confirmed')
        self.assertNotIn('deferredEdges', again)
        token = json.loads((self.directory / again['token']).read_bytes())
        self.assertEqual(token['edgesChangeSetId'], again['edges']['changeSetId'])
        pending = json.loads(self.execute('open-items', '--category', 'pending', '--format', 'json').stdout)
        self.assertEqual(pending['categories']['pending']['items'], [])

    def test_a_persons_approved_edge_request_is_applied_by_a_bare_rerun(self):
        key, other = self.other_node()
        self.created(self.link(self.node_id, other, basis='inferred'))
        [edge] = json.loads(self.execute('edges', self.node_id).stdout)
        first = self.finish('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                            '--bind', f'test_app.py={self.key}', '--confirm-edge', edge['id'], 'The screen opens it')
        [waiting] = first['waitingOnPerson']
        self.assertNotIn('decideArgv', waiting)  # the person decider: the person's line only
        prepared = self.directory / first['edges']['proposal'].replace('.proposal.', '.prepared.')
        request = json.loads(prepared.read_bytes())
        self.save(first['edges']['proposal'].replace('.proposal.', '.approval.'), {
            'status': 'approved', 'requestHash': request['requestHash'],
            'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-11-12T12:00:00Z'})
        again = self.finish()
        self.assertEqual(again['edges']['status'], 'applied', again)
        self.assertEqual(json.loads(self.execute('edge', edge['id']).stdout)['status'], 'confirmed')
        # An approval file that does not approve this request is never applied.
        key2, third = self.other_node('L3', 'screen', 'Archive view')
        self.created(self.link(self.node_id, third, basis='inferred'))
        [edge2] = json.loads(self.execute('edges', third).stdout)
        waiting = self.finish('--confirm-edge', edge2['id'], 'Opens it too')
        proposal = waiting['edges']['proposal']
        self.save(proposal.replace('.proposal.', '.approval.'), {
            'status': 'approved', 'requestHash': 'sha256:' + '0' * 64,
            'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-11-12T12:00:00Z'})
        left = self.finish()
        self.assertNotEqual((left.get('edges') or {}).get('status'), 'applied', left)
        self.assertEqual(json.loads(self.execute('edge', edge2['id']).stdout)['status'], 'suggested')

    def test_edge_flags_on_the_ran_call_are_applied_before_the_run(self):
        """--confirm-edge on --ran (with the AI decision under AI decision mode) is applied there: the token moves to
        the files' new observations of the same bytes, so the run is recorded current and the finish is done."""
        key, other = self.other_node()
        self.created(self.link(self.node_id, other, basis='inferred'))
        [edge] = json.loads(self.execute('edges', self.node_id).stdout)
        turn_ai_decides(self.store, 'on')
        self.finish('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                    '--bind', f'test_app.py={self.key}')
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        refused = self.record('--confirm-edge', edge['id'], 'Opens it', '--reason', 'Opens it', code=2)
        self.assertIn('--ai, --reason and --evidence go with --ran only beside', refused['error']['message'])
        waiting = self.record('--confirm-edge', edge['id'], 'Opens it')
        self.assertEqual(waiting['status'], 'done', waiting)  # optional: the waiting Edge request holds nothing
        [item] = waiting['waitingOnPerson']
        self.assertEqual(item['decideArgv'][:5], ['inspan', 'finish', self.change_id, '--ran', '0'])
        self.assertEqual(item['decideArgv'][-4:], ['--', 'python', '-m', 'unittest'])
        decided = self.record('--confirm-edge', edge['id'], 'Opens it', '--ai', 'claude', '--reason', 'Opens it',
                              '--evidence', 'app.py', 'opens it', code=1)
        self.assertEqual((decided['status'], decided['edges']['status'], decided['testRun']['status']),
                         ('open', 'applied', 'recorded'), decided)
        # The Edge's source is its one candidate: reviewed against the target, then the finish is done.
        done = self.record('--review', f"{decided['edges']['changeSetId']}:{self.key}", 'no_change', 'Opens it',
                           '--actor', 'test-agent')
        self.assertEqual(done['status'], 'done', done)
        self.assertEqual(json.loads(self.execute('edge', edge['id']).stdout)['status'], 'confirmed')
        tests = json.loads(self.execute('open-items', '--category', 'tests', '--format', 'json').stdout)
        self.assertEqual(tests['categories']['tests']['items'], [])

    def test_edge_flags_on_the_ran_call_under_the_person_decider(self):
        key, other = self.other_node()
        self.created(self.link(self.node_id, other, basis='inferred'))
        [edge] = json.loads(self.execute('edges', self.node_id).stdout)
        self.finish('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                    '--bind', f'test_app.py={self.key}')
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        refused = self.record('--confirm-edge', edge['id'], 'Opens it', '--ai', 'claude', '--reason', 'Opens it',
                              '--evidence', 'app.py', 'opens it', code=2)
        self.assertEqual(refused['error']['code'], 'AI_DECIDES_OFF')
        result = self.record('--confirm-edge', edge['id'], 'Opens it')
        self.assertEqual(result['status'], 'done', result)
        [item] = result['waitingOnPerson']  # Balanced: the person approves a confirmed relation
        self.assertNotIn('decideArgv', item)
        self.assertIn('--approve', item['next'][0])
        self.assertEqual(json.loads(self.execute('edge', edge['id']).stdout)['status'], 'suggested')

    def test_a_strict_edge_is_the_persons_and_under_the_ai_decider_the_ais(self):
        """finish lists and takes the suggested Edges open-items gives the AI: a strict one only under the ai decider."""
        key, other = self.other_node('L0', 'principle', 'Keep data local')
        self.created(self.link(self.node_id, other, basis='inferred', edge_type='constrained_by'))
        [edge] = json.loads(self.execute('edges', other).stdout)
        args = ('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                '--bind', f'test_app.py={self.key}')
        first = self.finish(*args)
        self.assertNotIn('deferredEdges', first)
        refused = self.finish('--confirm-edge', edge['id'], 'It keeps the data local', code=2)
        self.assertIn('strict layer', refused['error']['message'])
        turn_ai_decides(self.store, 'on')
        listed = self.finish(*args)
        self.assertEqual([item['edgeId'] for item in listed['deferredEdges']['edges']], [edge['id']])
        report = json.loads(self.execute('open-items', '--category', 'edges', '--format', 'json').stdout)
        [item] = report['categories']['edges']['items']
        self.assertEqual((item['owner'], item['aiDecision']), ('ai', True))
        decided = self.finish('--confirm-edge', edge['id'], 'It keeps the data local')
        [waiting] = decided['waitingOnPerson']
        self.assertEqual(waiting['decideArgv'][:2], ['inspan', 'finish'])

    def test_a_restart_after_the_edges_were_applied_elsewhere_needs_no_reason(self):
        """The Edge decided outside finish without --observe: the re-run observes its files with Core's reason."""
        self.finished()
        key, other = self.other_node()
        self.created(self.link(self.node_id, other, basis='inferred'))
        [edge] = json.loads(self.execute('edges', self.node_id).stdout)
        self.created({'opId': 'op_decide', 'action': 'update_edge', 'basis': 'inferred', 'reason': 'Opens it',
                      'edgeId': edge['id'], 'expectedRevision': edge['revision'],
                      'changes': [{'op': 'replace', 'path': '/status', 'value': 'confirmed'}]})
        again = self.finish('--confirm-edge', edge['id'], 'Opens it')
        self.assertEqual(again['status'], 'observed', again)

    def test_done_is_this_changes_scope_and_the_project_gate_is_reported_beside_it(self):
        (self.directory / 'unrelated.py').write_bytes(OTHER)
        self.execute('change', self.proposal('register_unrelated', {
            'opId': 'op_unrelated', 'action': 'create_artifact', 'tempId': 'tmp:unrelated', 'basis': 'inferred',
            'reason': 'Synthetic registration', 'artifact': {'path': 'unrelated.py', 'bindings': []}}))
        self.finish('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                    '--bind', f'test_app.py={self.key}')
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        second = self.record()
        self.assertEqual((second['status'], second['scopeGate']['status']), ('done', 'passed'), second)
        self.assertEqual(second['projectGate']['status'], 'failed')
        self.assertGreaterEqual(second['elsewhere'].get('code', 0), 1)
        self.assertIn('outside this change', ' '.join(second['notes']))

    def test_review_observes_the_candidates_unedited_files(self):
        self.finished()
        key, other = self.other_node()
        self.created(self.link(other, self.node_id))  # other depends on the screen: a candidate when it changes
        (self.directory / 'other.py').write_bytes(OTHER)
        first = self.fix('--why', 'other returned 0', '--file', 'other.py', '--bind', f'other.py={key}')
        self.fixed(first['token'])
        ids = self.created({'opId': 'op_title', 'action': 'update_node', 'basis': 'user_explicit',
                            'reason': 'Synthetic retitle', 'nodeId': self.node_id,
                            'expectedRevision': json.loads(self.execute('get', self.key).stdout)['revision'],
                            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Task board'}]})
        [change] = json.loads(self.execute('log').stdout)['items'][:1]
        self.change_id = change['changeSetId']
        first = self.finish('--reason', 'Only the title changed; the code shows no title')
        self.assertEqual(first['status'], 'observed', first)
        self.assertEqual(first['contextOnly'], {key: ['other.py']})
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        second = self.record('--review', key, 'no_change', 'It reads no title of the screen', '--actor', 'test-agent')
        [review] = second['reviews']
        self.assertEqual((review['status'], review['observed']), ('recorded', 1), review)
        shown = json.loads(self.execute('artifact-observation', 'show',
                                        [a for a in json.loads(self.execute('artifacts', '--details').stdout)
                                         if a['path'] == 'other.py'][0]['id']).stdout)
        self.assertIn(f'impact review {key} (no_change)', shown['latestRecord']['designChange']['reason'])


class ConditionedBaselineTests(FixFixture):
    """A stale test file of a changed Node that was never observed used to block every impact review of the change
    (an unobserved file of this change), and with it the automatic baseline of the unrelated files in that review's
    scope: finish's first call now observes it once as a baseline, outside the token and the gate."""

    def scenario(self):
        self.finished()
        key, other = self.other_node()
        self.created(self.link(other, self.node_id))  # other depends on the screen: a candidate when it changes
        _, dep = self.other_node(title='Inventory form')
        self.created(self.link(other, dep))  # in the candidate's context, changed by nobody
        for path, node_id, extra in (('dep.py', dep, {}), ('old_test.py', self.node_id, {
                'condition': {'state': 'stale', 'reason': 'Tests the old list'}})):
            (self.directory / path).write_bytes(OTHER)
            relation = 'verifies' if path == 'old_test.py' else 'implements'
            self.created({'opId': 'op_reg', 'action': 'create_artifact', 'tempId': 'tmp:reg',
                          'basis': 'user_explicit', 'reason': 'Synthetic registration', 'artifact': {
                              'path': path, **extra, 'bindings': [{'nodeId': node_id, 'relation': relation,
                                                                   'status': 'confirmed', 'reason': 'Bound'}]}})
        self.created({'opId': 'op_title', 'action': 'update_node', 'basis': 'user_explicit',
                      'reason': 'Synthetic retitle', 'nodeId': self.node_id,
                      'expectedRevision': json.loads(self.execute('get', self.key).stdout)['revision'],
                      'changes': [{'op': 'replace', 'path': '/title', 'value': 'Task board'}]})
        [change] = json.loads(self.execute('log').stdout)['items'][:1]
        self.change_id = change['changeSetId']
        return key, other, {a['path']: a['id'] for a in json.loads(self.execute('artifacts', '--details').stdout)}

    def state(self, artifact_id):
        return json.loads(self.execute('artifact-observation', 'show', artifact_id).stdout)

    def test_one_no_change_review_baselines_the_unrelated_files(self):
        key, _, ids = self.scenario()
        first = self.finish('--reason', 'Only the title changed; the code shows no title')
        self.assertEqual(first['status'], 'observed', first)
        self.assertEqual([(i['path'], i['condition']) for i in first['baselines']], [('old_test.py', 'stale')])
        token = json.loads((self.directory / first['token']).read_bytes())
        self.assertNotIn(ids['old_test.py'], [item['artifactId'] for item in token['observations']])
        self.assertEqual(self.state(ids['dep.py'])['state'], 'unobserved')
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        second = self.record('--review', key, 'no_change', 'It reads no title of the screen', '--actor', 'test-agent')
        [review] = second['reviews']
        self.assertEqual(review['status'], 'recorded', review)
        self.assertEqual(self.state(ids['dep.py'])['state'], 'current')  # observed by the review itself
        # The baselined stale file brings no item into this change's gate.
        self.assertEqual((second['status'], second['scopeGate']['status']), ('done', 'passed'), second)

    def test_the_error_names_blocking_files_apart_from_auto_baselines(self):
        from inspan.core.impact_review import ImpactReviewError, assess_impact
        _, other, ids = self.scenario()
        assessment = {'actor': {'kind': 'agent', 'name': 'test-agent'}, 'disposition': 'no_change',
                      'reason': 'It reads no title', 'followUpChangeSetIds': [],
                      'evidence': [{'reference': 'session_reported_command', 'description': 'read the code'}],
                      'validation': {'semantic': {'status': 'unverified', 'evidence': []},
                                     'implementation': {'status': 'unverified', 'evidence': []}}}
        for disposition in ('no_change', 'review_required'):
            with self.subTest(disposition=disposition), self.assertRaises(ImpactReviewError) as raised:
                assess_impact(self.store, self.change_id, other, {**assessment, 'disposition': disposition},
                              track_artifacts=True)
            details = raised.exception.as_dict()
            self.assertEqual(details['code'], 'STALE_OBSERVATION')
            if disposition == 'no_change':
                self.assertEqual([(i['path'], i['state']) for i in details['blocking']],
                                 [('old_test.py', 'unobserved')])
                self.assertIn(ids['dep.py'], [i['artifactId'] for i in details['autoBaseline']])
            else:  # only no_change observes unchanged files itself
                self.assertIn('dep.py', [i['path'] for i in details['blocking']])
                self.assertEqual(details['autoBaseline'], [])
        self.assertEqual(self.state(ids['dep.py'])['state'], 'unobserved', 'a refused review observes nothing')

    def test_the_text_gives_a_record_line_for_blocking_files_only(self):
        from inspan.cli.finish import finish_text
        error = {'code': 'STALE_OBSERVATION', 'message': '-',
                 'blocking': [{'artifactId': 'a_1', 'path': 'old_test.py', 'state': 'unobserved'}],
                 'autoBaseline': [{'artifactId': 'a_2', 'path': 'dep.py', 'state': 'unobserved'}]}
        text = finish_text({'changeSetId': 'chg_x', 'status': 'open', 'notes': [], 'next': [], 'reviews': [
            {'changeSetId': 'chg_x', 'key': 'UX-002', 'disposition': 'no_change', 'status': 'error', 'error': error}]})
        self.assertIn('1 file(s) to record; 1 more a no_change retry observes itself', text)
        self.assertIn('inspan artifact-observation record a_1', text)
        self.assertNotIn('record a_2', text)


class FixResolvesDeviationTests(FixFixture):
    """A fix that makes a file conform turns its deviates binding into follows in the same call: an authored
    binding within forNodes, for a file Core can tell was written, needs no approval in Balanced."""

    def deviating_file(self):
        self.finished()
        key, other = self.other_node()
        (self.directory / 'lib.py').write_bytes(OTHER)
        self.created({'opId': 'op_lib', 'action': 'create_artifact', 'tempId': 'tmp:lib', 'basis': 'user_explicit',
                      'reason': 'Synthetic deviation', 'artifact': {'path': 'lib.py', 'bindings': [
                          {'nodeId': other, 'relation': 'deviates', 'status': 'confirmed',
                           'reason': 'Returns 1 where the design says 2'}]}})
        [lib] = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == 'lib.py']
        self.assertEqual([(b['relation'], b['status']) for b in lib['bindings']], [('deviates', 'confirmed')])
        self.execute('artifact-observation', 'record', lib['id'])
        return key, other

    def test_follows_replaces_the_deviates_binding_without_approval(self):
        key, other = self.deviating_file()
        (self.directory / 'lib.py').write_bytes(OTHER.replace(b'return 1', b'return 2'))
        first = self.fix('--why', 'lib returned 1', '--file', 'lib.py', '--bind', f'lib.py=follows:{key}')
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)
        self.assertEqual(first['fixBindings'], [{'path': 'lib.py', 'key': key, 'replaces': 'deviates'}])
        [lib] = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == 'lib.py']
        self.assertEqual([(b['nodeId'], b['relation'], b['status']) for b in lib['bindings']],
                         [(other, 'follows', 'confirmed')])
        self.assertIn('replaces deviates: Returns 1 where the design says 2', lib['bindings'][0]['reason'])

    def test_a_reviewed_fix_binding_under_the_ai_decider_prints_the_ai_line(self):
        self.finished()
        key, other = self.other_node()
        (self.directory / 'lib.py').write_bytes(OTHER)
        self.created({'opId': 'op_lib', 'action': 'create_artifact', 'tempId': 'tmp:lib', 'basis': 'user_explicit',
                      'reason': 'Synthetic deviation', 'artifact': {'path': 'lib.py', 'bindings': [
                          {'nodeId': other, 'relation': 'deviates', 'status': 'confirmed',
                           'reason': 'Returns 1 where the design says 2'}]}})
        (self.directory / 'lib.py').write_bytes(OTHER.replace(b'return 1', b'return 2'))
        args = ('--why', 'lib returned 1', '--file', 'lib.py', '--bind', f'lib.py=follows:{key}')
        person = self.fix(*args, code=4)
        self.assertNotIn('decideArgv', person)
        self.assertTrue(any(note.startswith('a person must approve') for note in person['notes']), person['notes'])
        turn_ai_decides(self.store, 'on')
        ai = self.fix(*args, code=4)
        self.assertEqual(ai['decideArgv'][:2], ['inspan', 'approve'])
        self.assertEqual(ai['applyArgv'][:2], ['inspan', 'apply'])
        self.assertTrue(any(note.startswith('an AI decision may approve it') for note in ai['notes']), ai['notes'])
        text = self.execute('fix', *args, code=4).stdout
        self.assertIn('decide (AI decision mode), then run this command again (it applies the decided request):', text)
        # approve --ai, then the same fix: it applies the decided fix-<id>-bind-1 (no apply call, no bind-2).
        argv = list(ai['decideArgv'][1:])
        argv[argv.index('ai:<name>')] = 'claude'
        argv[argv.index('--reason'):argv.index('--out')] = ['--reason', 'lib.py now follows the rule',
                                                           '--evidence', 'lib.py', 'returns 2 as the rule says']
        self.execute(*argv)
        again = self.fix(*args)
        self.assertEqual((again['status'], again['bind']['status']), ('observed', 'applied'), again)
        self.assertTrue(again['bind']['proposal'].endswith('-bind-1.proposal.json'), again['bind'])
        self.assertEqual(list((self.directory / 'design').glob('*-bind-2.*')), [])
        record = json.loads((self.store / 'changes' / f"{again['bind']['changeSetId']}.json").read_bytes())
        self.assertEqual(record['approval']['approvedVia'], 'ai_decision')

    def test_two_conforming_relations_replace_the_deviation_once(self):
        key, other = self.deviating_file()
        (self.directory / 'lib.py').write_bytes(OTHER.replace(b'return 1', b'return 2'))
        first = self.fix('--why', 'lib returned 1', '--file', 'lib.py',
                         '--bind', f'lib.py=follows:{key},implements:{key}')
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)
        [lib] = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == 'lib.py']
        self.assertEqual([(b['nodeId'], b['relation']) for b in lib['bindings']],
                         [(other, 'follows'), (other, 'implements')])

    def test_an_unwritten_file_keeps_its_deviation(self):
        key, _ = self.deviating_file()
        error = self.fix('--why', 'lib returned 1', '--file', 'lib.py', '--bind', f'lib.py=follows:{key}', code=2)
        self.assertEqual(error['error']['code'], 'FIX_FILE_UNWRITTEN', error)

    def test_balanced_review_of_the_replacement(self):
        from inspan.core.approval import artifact_review
        deviates = {'nodeId': 'n_other', 'relation': 'deviates', 'status': 'confirmed', 'reason': 'Off'}
        follows = {'nodeId': 'n_other', 'relation': 'follows', 'status': 'confirmed', 'reason': 'Fixed'}
        before, op = {'path': 'lib.py', 'bindings': [deviates]}, {'authoredFor': {'nodeIds': ['n_other']}}
        self.assertIsNone(artifact_review(before, {'path': 'lib.py', 'bindings': [follows]}, op, {'n_other'}))
        for after, nodes, why in [
            ([follows], None, 'no authored scope'),
            ([follows], {'n_else'}, 'a Node outside the scope'),
            ([{**follows, 'relation': 'consumes'}], {'n_other'}, 'not a conforming relation'),
            ([{**follows, 'unitId': 'u_part'}], {'n_other'}, 'another part of the file'),
            ([], {'n_other'}, 'a removal with no replacement'),
        ]:
            with self.subTest(why=why):
                self.assertIsNotNone(artifact_review(before, {'path': 'lib.py', 'bindings': after}, op, nodes))


class FinishResolvesDeviationTests(FixFixture):
    """finish --bind with a conforming relation (follows, implements, or no relation: implements) to a Node a file
    deviates from replaces that deviates binding in place, as inspan fix does: one file part cannot both follow and
    deviate from a Node (artifact_model), so an add would be refused."""

    def deviating(self, node_id, observe=False, suggested=None):
        bindings = ([{'nodeId': suggested, 'relation': 'implements', 'status': 'suggested', 'reason': 'Looks like it'}]
                    if suggested else [])
        bindings.append({'nodeId': node_id, 'relation': 'deviates', 'status': 'confirmed',
                         'reason': 'Returns 1 where the design says 2'})
        (self.directory / 'lib.py').write_bytes(OTHER)
        self.created({'opId': 'op_lib', 'action': 'create_artifact', 'tempId': 'tmp:lib', 'basis': 'user_explicit',
                      'reason': 'Synthetic deviation', 'artifact': {'path': 'lib.py', 'bindings': bindings}})
        lib = self.lib()
        if observe:
            self.execute('artifact-observation', 'record', lib['id'])
        (self.directory / 'lib.py').write_bytes(OTHER.replace(b'return 1', b'return 2'))
        return lib

    def lib(self):
        [lib] = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == 'lib.py']
        return lib

    def binds(self, *extra, code=0):
        return self.finish('--bind', f'app.py={self.key}', '--bind', f'test_app.py={self.key}', *extra, code=code)

    def test_an_observed_edited_file_replaces_the_deviation_without_approval(self):
        key, other = self.other_node()
        self.deviating(other, observe=True)
        first = self.binds('--bind', f'lib.py=follows:{key}')
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)
        self.assertEqual(first['fixBindings'],
                         [{'path': 'lib.py', 'key': key, 'replaces': 'deviates', 'reviewed': False}])
        self.assertEqual([(b['nodeId'], b['relation'], b['status']) for b in self.lib()['bindings']],
                         [(other, 'follows', 'confirmed')])
        self.assertIn('replaces deviates: Returns 1', self.lib()['bindings'][0]['reason'])

    def test_a_never_observed_file_is_reviewed(self):
        """The s4 case: the first finish succeeds as far as the person's approval; Balanced reviews the replacement
        (fix_binding_reviewed drops the forNodes scope, so it changes an existing binding)."""
        key, other = self.other_node()
        self.deviating(other)
        result = self.execute('finish', self.change_id, '--format', 'json', '--bind', f'app.py={self.key}',
                              '--bind', f'test_app.py={self.key}', '--bind', f'lib.py=follows:{key}', code=4)
        first = json.loads(result.stdout)
        self.assertEqual((first['stage'], first['status']), ('bind', 'approval_required'), first)
        self.assertEqual(first['fixBindings'],
                         [{'path': 'lib.py', 'key': key, 'replaces': 'deviates', 'reviewed': True}])
        self.assertTrue(any('fix_binding_reviewed' in w for w in first['change']['compileWarnings']), first['change'])
        prepared = json.loads((self.directory / first['bind']['proposal'].replace('.proposal.', '.prepared.'))
                              .read_bytes())
        [why] = [item for item in prepared['approvalRequirement']['requiredBy'] if item['reason'] == 'artifact_change']
        self.assertIn('changes or removes an existing binding', why['message'])
        plan = json.loads((self.directory / first['bind']['proposal'].replace('.proposal.', '.plan.')).read_bytes())
        [op] = [op for op in plan['changeSet']['operations'] if op.get('targetId') == self.lib()['id']]
        self.assertEqual(why['operationIds'], [op['id']])
        self.assertNotIn('nodeIds', op['authoredFor'])  # fix_binding_reviewed: no forNodes scope
        self.assertEqual([(c['op'], c['path']) for c in op['patch']], [('replace', '/bindings/0')])
        text = self.execute('finish', self.change_id, '--bind', f'app.py={self.key}', '--bind',
                            f'test_app.py={self.key}', '--bind', f'lib.py=follows:{key}', code=4).stdout
        self.assertIn('replaces deviates', text)
        self.assertIn('fix_binding_reviewed', text)

    def test_under_the_ai_decider_a_reviewed_bind_prints_the_ai_line(self):
        """exit 4 of the bind Proposal: the person's note and `next` under the person decider; under AI decision mode
        decideArgv, this same finish call with --ai, --reason and --evidence, which decides, applies and goes on."""
        key, other = self.other_node()
        self.deviating(other)
        binds = ('--bind', f'app.py={self.key}', '--bind', f'test_app.py={self.key}', '--bind', f'lib.py=follows:{key}')
        person = self.binds('--bind', f'lib.py=follows:{key}', code=4)
        self.assertNotIn('decideArgv', person)
        self.assertTrue(any(note.startswith('a person must approve this change first') for note in person['notes']))
        self.assertEqual(person['blockedOn'][-1], 'approval')
        turn_ai_decides(self.store, 'on')
        ai = self.binds('--bind', f'lib.py=follows:{key}', code=4)
        # The AI's to decide, as change's blockedOn says: ai_decision, not a person's approval.
        self.assertEqual((ai['stage'], ai['blockedOn'][-1]), ('bind', 'ai_decision'))
        self.assertNotIn('approval', ai['blockedOn'])
        self.assertTrue(any(note.startswith('an AI decision may approve it (AI decision mode)') for note in ai['notes']))
        decide = ai['decideArgv']
        self.assertNotIn('applyArgv', ai)
        self.assertEqual(decide[:3], ['inspan', 'finish', self.change_id])
        self.assertEqual(decide[-7:-5], ['--ai', 'ai:<name>'])
        self.assertEqual(ai['next'], ai['change']['next'])  # the person's line stays as the fallback
        text = self.execute('finish', self.change_id, *binds, code=4).stdout
        self.assertIn('decide (AI decision mode) with this call (it records the decision, applies the request and '
                      'goes on):', text)
        self.assertIn("--ai 'ai:<name>' --reason '<why>'", text)
        self.assertIn('if the evidence does not settle it, hand the person:', text)
        argv = list(decide[1:])
        argv[argv.index('ai:<name>')] = 'claude'
        argv[argv.index('--reason'):] = ['--reason', 'lib.py now follows the rule', '--evidence', 'lib.py',
                                         'returns 2 as the rule says', '--format', 'json']
        # That one call decides bind-1 and applies it (no approve call, no apply call, no bind-2).
        again = json.loads(self.execute(*argv).stdout)
        self.assertEqual((again['status'], again['bind']['status']), ('observed', 'applied'), again)
        self.assertEqual(again['bind']['proposal'], ai['bind']['proposal'])
        self.assertTrue(again['bind']['proposal'].endswith('-bind-1.proposal.json'))
        self.assertEqual(sorted(p.name for p in (self.directory / 'design').glob('*-bind-2.*')), [])
        record = json.loads((self.store / 'changes' / f"{again['bind']['changeSetId']}.json").read_bytes())
        self.assertEqual((record['status'], record['approval']['approvedVia']), ('applied', 'ai_decision'))
        self.assertEqual([(b['nodeId'], b['relation']) for b in self.lib()['bindings']], [(other, 'follows')])

    def ai_stopped_bind(self):
        """(key, other Node ID, the exit-4 result under AI decision mode) of a reviewed lib.py binding."""
        key, other = self.other_node()
        self.deviating(other)
        turn_ai_decides(self.store, 'on')
        return key, other, self.binds('--bind', f'lib.py=follows:{key}', code=4)

    def approval_file(self, stopped):
        prepared = Path(stopped['change']['files']['prepared'])
        return prepared.with_name(prepared.name[:-len('.prepared.json')] + '.approval.json')

    def decide(self, stopped):
        """The AI's approve --ai of the stopped bind request into its approval file (the two-step path a session may
        still take; the next finish applies the decided request)."""
        self.execute('approve', stopped['change']['files']['prepared'], '--ai', 'claude', '--reason',
                     'lib.py now follows the rule', '--evidence', 'lib.py', 'returns 2 as the rule says',
                     '--out', self.approval_file(stopped))

    def bind_files(self, n):
        return sorted(p.name for p in (self.directory / 'design').glob(f'*-bind-{n}.*'))

    def test_a_rerun_without_a_decision_prepares_the_same_bind_proposal_again(self):
        key, _, first = self.ai_stopped_bind()
        again = self.binds('--bind', f'lib.py=follows:{key}', code=4)
        self.assertEqual(again['bind']['proposal'], first['bind']['proposal'])
        self.assertEqual(again['decideArgv'], first['decideArgv'])
        self.assertEqual(self.bind_files(2), [])

    def test_a_changed_draft_writes_the_next_bind_proposal(self):
        key, _, first = self.ai_stopped_bind()
        self.decide(first)
        # Another relation for lib.py: a different draft is a new Proposal, never the decided one.
        changed = self.binds('--bind', f'lib.py=implements:{key}', code=4)
        self.assertTrue(changed['bind']['proposal'].endswith('-bind-2.proposal.json'), changed['bind'])
        self.assertEqual(changed['status'], 'approval_required')

    def test_a_stale_approval_stops_for_a_decision_again(self):
        key, _, first = self.ai_stopped_bind()
        self.decide(first)
        approval_path = self.approval_file(first)
        stale = {**json.loads(approval_path.read_bytes()), 'requestHash': '0' * 64}
        approval_path.write_bytes(encode_json(stale))
        again = self.binds('--bind', f'lib.py=follows:{key}', code=4)
        self.assertEqual((again['stage'], again['status']), ('bind', 'approval_required'), again)
        self.assertIn('decideArgv', again)
        # The stale decision is never written over: the request is prepared again under the next name.
        self.assertEqual(json.loads(approval_path.read_bytes()), stale)
        self.assertTrue(again['bind']['proposal'].endswith('-bind-2.proposal.json'), again['bind'])

    def test_a_node_of_this_change_is_replaced_and_the_default_relation_conforms(self):
        self.deviating(self.node_id)
        first = self.binds('--bind', f'lib.py={self.key}')  # no relation: implements, a conforming one
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)
        self.assertEqual(first['replacedDeviates'], [{'path': 'lib.py', 'key': self.key, 'reviewed': False}])
        self.assertNotIn('fixBindings', first)
        self.assertEqual([(b['nodeId'], b['relation']) for b in self.lib()['bindings']],
                         [(self.node_id, 'implements')])

    def test_the_drafted_confirmation_keeps_the_original_indexes(self):
        """--file makes the draft confirm lib.py's suggested binding (index 0) in the same operation; the deviates
        binding at index 1 is replaced at its original index."""
        key, other = self.other_node()
        self.deviating(other, observe=True, suggested=self.node_id)
        first = self.finish('--file', 'app.py', '--file', 'test_app.py', '--file', 'lib.py',
                            '--bind', f'app.py={self.key}', '--bind', f'test_app.py={self.key}',
                            '--bind', f'lib.py={self.key},follows:{key}')
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)
        plan = json.loads((self.directory / first['bind']['proposal'].replace('.proposal.', '.plan.')).read_bytes())
        [op] = [op for op in plan['changeSet']['operations'] if op.get('targetId') == self.lib()['id']]
        self.assertEqual([(c['op'], c['path']) for c in op['patch']],
                         [('replace', '/bindings/0/status'), ('replace', '/bindings/1')])
        self.assertEqual([(b['nodeId'], b['relation'], b['status']) for b in self.lib()['bindings']],
                         [(self.node_id, 'implements', 'confirmed'), (other, 'follows', 'confirmed')])

    def test_conforming_changes_replace_each_index_once(self):
        from inspan.cli.finish import conforming_changes
        deviates = {'nodeId': 'n_a', 'relation': 'deviates', 'status': 'confirmed', 'reason': 'Off',
                    'unitId': 'u_1'}
        current = [deviates, {**deviates, 'unitId': 'u_2'}]
        follows = {'nodeId': 'n_a', 'relation': 'follows', 'status': 'confirmed', 'reason': 'Fixed'}
        changes, replaced = conforming_changes(2, current, [follows, {**follows, 'relation': 'implements'},
                                                            {**follows, 'relation': 'consumes'}])
        self.assertEqual(replaced, ['n_a'])
        self.assertEqual([(c['op'], c['path'], c['value'].get('unitId'), c['value']['relation']) for c in changes],
                         [('replace', '/bindings/0', 'u_1', 'follows'), ('replace', '/bindings/1', 'u_2', 'follows'),
                          ('add', '/bindings/-', None, 'implements'), ('add', '/bindings/-', None, 'consumes')])
        with_gap = conforming_changes(2, current, [{**follows, 'gap': {'kind': 'partial', 'reason': 'x'}}])[0]
        self.assertEqual([c['op'] for c in with_gap], ['add'])


class FinishAssetBindingTests(FixFixture):
    """finish --bind PATH=REL:KEY registers an asset file it names (a locale dictionary): no other role, never without
    a relation, and never by switching the draft to the named files only."""

    def write(self, path, data=b'{"title": "Tasks"}\n'):
        (self.directory / path).parent.mkdir(parents=True, exist_ok=True)
        (self.directory / path).write_bytes(data)

    def binds(self, *extra, code=0):
        return self.finish('--bind', f'app.py={self.key}', '--bind', f'test_app.py={self.key}', *extra, code=code)

    def test_an_asset_named_with_a_relation_is_registered_and_bound(self):
        self.write('locales/en.json')
        first = self.binds('--bind', f'locales/en.json=implements:{self.key}')
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)
        [found] = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == 'locales/en.json']
        self.assertEqual([(b['nodeId'], b['relation'], b['status']) for b in found['bindings']],
                         [(self.node_id, 'implements', 'confirmed')])
        self.assertNotIn('units', found)
        # Its extension now makes every .json asset code: a changed, unregistered one is unregistered_change.
        self.write('fixtures/data.json', b'[1]\n')
        check = json.loads(self.execute('implementation-check', self.change_id, '--changed-file',
                                        'fixtures/data.json').stdout)
        self.assertIn(('unregistered_change', 'fixtures/data.json'),
                      [(i['kind'], i.get('path')) for i in check['items']])

    def test_an_asset_without_a_relation_is_refused(self):
        self.write('locales/en.json')
        error = self.binds('--bind', f'locales/en.json={self.key}', code=2)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('REL:KEY', error['message'])
        self.assertFalse(any(a['path'] == 'locales/en.json' for a in json.loads(self.execute('artifacts', '--details').stdout)))

    def test_other_roles_stay_refused(self):
        for path, why in (('package.json', 'config'), ('dist/out.json', 'generated'), ('README.md', 'doc'),
                          ('.hidden/x.json', 'hidden path'), ('node_modules/x/y.json', 'third-party')):
            with self.subTest(why=why):
                self.write(path)
                error = self.binds('--bind', f'{path}=implements:{self.key}', code=2)['error']
                self.assertEqual(error['code'], 'INVALID_INPUT', error)
        self.assertFalse(any(a['path'].endswith(('.json', '.md'))
                             for a in json.loads(self.execute('artifacts', '--details').stdout)))

    def test_a_registered_file_of_another_role_is_still_bound(self):
        """Only an unregistered asset is registered: a registered file (here a config) only gets bindings, as
        before, whatever its role, and takes the default relation."""
        self.write('tailwind.config.js', b'module.exports = {}\n')
        self.created({'opId': 'op_cfg', 'action': 'create_artifact', 'tempId': 'tmp:cfg', 'basis': 'user_explicit',
                      'reason': 'Synthetic config', 'artifact': {'path': 'tailwind.config.js', 'bindings': []}})
        self.write('tailwind.config.js', b'module.exports = {a: 1}\n')
        first = self.binds('--bind', f'tailwind.config.js={self.key}')
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)
        [found] = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == 'tailwind.config.js']
        self.assertEqual([(b['nodeId'], b['relation']) for b in found['bindings']], [(self.node_id, 'implements')])

    def test_an_asset_bind_keeps_the_other_changed_files_in_the_draft(self):
        """The asset is added to whatever the draft holds: with no --file the changed code files stay in it (no
        switch to the named files only); with --file the asset is left out of the code files named."""
        from inspan.code.implementation_check import implementation_check
        self.write('locales/en.json')
        (self.directory / 'other.py').write_bytes(OTHER)
        report = implementation_check(self.store, self.change_id, changed_files=['other.py', 'app.py'],
                                      suggest=True, assets=['locales/en.json'])
        draft = report['suggestedProposal']
        self.assertEqual(draft['assets'], ['locales/en.json'])
        paths = [op['artifact']['path'] for op in draft['proposal']['operations']]
        self.assertTrue({'app.py', 'locales/en.json', 'other.py'} <= set(paths), paths)
        [asset] = [op for op in draft['proposal']['operations'] if op['artifact']['path'] == 'locales/en.json']
        self.assertEqual((asset['artifact']['bindings'], 'units' in asset['artifact']), ([], False))
        first = self.binds('--file', 'app.py', '--file', 'test_app.py',
                           '--bind', f'locales/en.json=follows:{self.key}')
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)


class UneditedFilesTests(FixFixture):
    """A design-only follow-up: files nobody edited under the changed Node are listed, never a stop; the test code
    of the run is observed with Core's reason; a dead file of the changed Node is observed once as a baseline when it
    never was, and stays out of the gate either way."""

    def follow_up(self, observe_old=False):
        first = self.finish('--file', 'app.py', '--file', 'test_app.py', '--bind', f'app.py={self.key}',
                            '--bind', f'test_app.py={self.key}')
        self.assertEqual(first['status'], 'observed', first)
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        self.assertEqual(self.record()['status'], 'done')
        (self.directory / 'old.py').write_bytes(OTHER)
        self.created({'opId': 'op_old', 'action': 'create_artifact', 'tempId': 'tmp:old', 'basis': 'inferred',
                      'reason': 'Synthetic dead file', 'artifact': {
                          'path': 'old.py', 'condition': {'state': 'dead', 'reason': 'Nothing renders it'},
                          'bindings': [{'nodeId': self.node_id, 'relation': 'implements', 'status': 'confirmed',
                                        'reason': 'The old list'}]}})
        if observe_old:
            [old] = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == 'old.py']
            self.execute('artifact-observation', 'record', old['id'])
        self.created({'opId': 'op_title', 'action': 'update_node', 'basis': 'user_explicit',
                      'reason': 'Synthetic retitle', 'nodeId': self.node_id,
                      'expectedRevision': json.loads(self.execute('get', self.key).stdout)['revision'],
                      'changes': [{'op': 'replace', 'path': '/title', 'value': 'Task board'}]})
        [change] = json.loads(self.execute('log').stdout)['items'][:1]
        self.change_id = change['changeSetId']

    def latest(self, path):
        artifact = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == path][0]
        return json.loads(self.execute('artifact-observation', 'show', artifact['id']).stdout)

    def test_a_design_only_follow_up_needs_no_reason(self):
        self.follow_up()
        first = self.finish()
        self.assertEqual(first['status'], 'observed', first)
        self.assertEqual([(i['kind'], i['path']) for i in first['unedited']],
                         [('unedited_under_changed_design', 'app.py')])
        # old.py (dead, never observed) gets its first observation as a baseline, outside the token.
        self.assertEqual([(i['path'], i['condition']) for i in first['baselines']], [('old.py', 'dead')])
        token = json.loads((self.directory / first['token']).read_bytes())
        self.assertNotIn(first['baselines'][0]['artifactId'], [o['artifactId'] for o in token['observations']])
        self.assertEqual(self.latest('old.py')['state'], 'current')
        self.assertEqual(self.latest('app.py')['state'], 'changed')  # left stale: nobody compared it
        test_code = self.latest('test_app.py')
        self.assertEqual(test_code['state'], 'current')
        self.assertIn('test code of this run', test_code['latestRecord']['designChange']['reason'])
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        second = self.record()
        self.assertEqual((second['status'], second['scopeGate']['status']), ('done', 'passed'), second)
        self.assertEqual(sorted((i['kind'], i['path']) for i in second['unedited']),
                         [('unedited_under_changed_design', 'app.py')])
        # app.py stays stale elsewhere; old.py, observed as a baseline, no longer counts as unobserved.
        self.assertGreaterEqual(second['elsewhere'].get('code', 0), 1)
        text = self.execute('finish', self.change_id, '--ran', '0', '--output', 'design/test.out', '--',
                            'python', '-m', 'unittest').stdout
        self.assertIn('info: 1 file(s) not observed', text)

    def test_an_observed_dead_file_stays_quiet_and_unobserved(self):
        """Observed before the design changed: no baseline is due, so finish leaves it stale and lists it as info
        (as any file nobody edited under the changed design)."""
        self.follow_up(observe_old=True)
        first = self.finish()
        self.assertEqual(first['status'], 'observed', first)
        self.assertNotIn('baselines', first)
        self.assertEqual(self.latest('old.py')['state'], 'changed')
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        second = self.record()
        self.assertEqual((second['status'], second['scopeGate']['status']), ('done', 'passed'), second)
        self.assertEqual(sorted((i['kind'], i['path']) for i in second['unedited']),
                         [('unedited_under_changed_design', 'app.py'), ('unedited_under_changed_design', 'old.py')])

    def test_a_fix_file_edited_after_it_was_listed_is_back_in_the_gate(self):
        self.follow_up()
        first = self.fix('--why', 'retitle', '--file', 'app.py')
        self.assertEqual(first['status'], 'observed', first)
        self.assertEqual([i['path'] for i in first['unedited']], ['app.py'])
        quiet = self.fixed(first['token'])
        self.assertEqual((quiet['status'], [i['path'] for i in quiet['unedited']]), ('done', ['app.py']), quiet)
        (self.directory / 'app.py').write_bytes(APP + b'# edited after the first call\n')
        second = self.fixed(first['token'], code=1)
        self.assertNotIn('unedited', second)
        self.assertEqual((second['status'], second['scopeGate']['status']), ('open', 'failed'), second)

    def test_a_given_reason_still_observes_them(self):
        self.follow_up()
        first = self.finish('--reason', 'Read app.py: it shows no title')
        self.assertEqual(first['status'], 'observed', first)
        self.assertNotIn('unedited', first)
        self.assertEqual(self.latest('app.py')['latestRecord']['designChange']['reason'],
                         'Read app.py: it shows no title')



class AiDecidedObservationTests(FixFixture):
    """Under AI decision mode a first call stopped on a file a commit made outside the session changed prints one
    next line, the same call with --ai --reason --evidence (no per-file --impact-review, no --test-run): rerun with
    the AI's values, it records the AI decision and reaches observed, then done."""

    git = test_finish.CommittedOutsideTests.git
    FILLED = {'ai:<name>': 'claude', '<what you compared>': 'Read the teammate commit: a comment line only',
              '<commit>': 'HEAD', '<what it showed>': 'test_app.py gained a comment'}

    def setUp(self):
        super().setUp()
        self.finished()
        self.git('init', '-q')
        self.git('add', '-A')
        self.git('commit', '-qm', 'checked')
        (self.directory / 'test_app.py').write_bytes(TEST + b'# tidy\n')  # a teammate's commit of the test code
        self.git('commit', '-qam', 'teammate tidy', later=5)

    def ai_line(self, result, head):
        self.assertEqual(result['status'], 'needs_reason', result)
        [line] = result['nextArgv']
        argv = line['argv']
        self.assertEqual(argv[:len(head)], head)
        self.assertEqual(argv[-7:], ['--ai', 'ai:<name>', '--reason', '<what you compared>', '--evidence', '<commit>',
                                     '<what it showed>'])
        self.assertFalse({'--impact-review', '--test-run'} & set(argv), argv)
        self.assertTrue(any(note.startswith('no token was written: a commit changed') for note in result['notes']))
        return [self.FILLED.get(word, word) for word in argv[1:]]

    def test_person_decider_keeps_the_reason_line(self):
        result = self.finish(code=1)
        self.assertEqual(result['nextArgv'][0]['argv'][-2:], ['--reason', '<what you inspected>'])

    def test_finish_needs_reason_prints_the_single_ai_line_and_reaches_done(self):
        turn_ai_decides(self.store, 'on')
        argv = self.ai_line(self.finish(code=1), ['inspan', 'finish', self.change_id])
        text = self.execute('finish', self.change_id, code=1).stdout
        self.assertIn("--ai 'ai:<name>'", text)
        again = json.loads(self.execute(*argv, '--format', 'json').stdout)
        self.assertEqual(again['status'], 'observed', again)
        (self.directory / 'design' / 'test.out').write_text(OUTPUT)
        self.assertEqual(self.record()['status'], 'done')
        feed = json.loads(self.execute('decisions').stdout)
        self.assertIn(('observation', 'ai:claude'), [(item['kind'], item['decidedBy']) for item in feed['items']])

    def test_fix_needs_reason_prints_the_single_ai_line_and_reaches_done(self):
        turn_ai_decides(self.store, 'on')
        (self.directory / 'app.py').write_bytes(APP.replace(b'return a + b', b'return b + a'))
        first = self.fix('--why', 'add swapped its operands', '--file', 'app.py', code=1)
        argv = self.ai_line(first, ['inspan', 'fix', '--why', 'add swapped its operands', '--file', 'app.py'])
        again = json.loads(self.execute(*argv, '--format', 'json').stdout)
        self.assertEqual(again['status'], 'observed', again)
        self.assertEqual(self.fixed(again['token'])['status'], 'done')


class FixTestUnitRenameTests(FixFixture):
    """`inspan fix` writes the rename of a test renamed in its file (same body) into its bind Proposal before it
    observes, as finish does; the rename takes that Proposal's approval path (here an AI decision)."""

    git = test_finish.CommittedOutsideTests.git

    def test_a_renamed_test_is_synced_by_the_fix(self):
        self.finished()
        self.git('init', '-q')
        self.git('add', '-A')
        self.git('commit', '-qm', 'checked')
        (self.directory / 'test_app.py').write_bytes(TEST.replace(b'test_add', b'test_add_is_commutative_enough'))
        turn_ai_decides(self.store, 'on')
        first = self.fix('--why', 'clearer test name', '--file', 'test_app.py', code=4)
        self.assertEqual((first['stage'], first['status']), ('bind', 'approval_required'), first)
        self.assertEqual([(item['from'], item['to']) for item in first['unitRenames']],
                         [('test_add', 'test_add_is_commutative_enough')])
        argv = list(first['decideArgv'][1:])
        argv[argv.index('ai:<name>')] = 'claude'
        argv[argv.index('--reason'):argv.index('--out')] = ['--reason', 'Same test body under a new name',
                                                           '--evidence', 'test_app.py', 'renamed, same body']
        self.execute(*argv)
        again = self.fix('--why', 'clearer test name', '--file', 'test_app.py')
        self.assertEqual((again['status'], again['bind']['status']), ('observed', 'applied'), again)
        self.assertEqual(self.fixed(again['token'])['status'], 'done')



class UnchangedFileBindTests(PresetJourney):
    """A project that is not managed (`init --mode balanced`, changed files read from Git): --bind registers a test
    file no commit of the work changed (one another session wrote and committed), and a Node outside the
    implementation layers that the ChangeSet did not touch is refused with runnable nextArgv, or bound as a reviewed
    binding that this call's AI decision approves under AI decision mode."""

    def git(self, *args):
        import subprocess
        subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'core.autocrlf=false',
                        *args], cwd=self.directory, check=True, capture_output=True)

    def created(self, temp, layer, node_type, title):
        path = self.save(f'{temp}.proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + temp, 'status': 'ready',
            'summary': 'Synthetic', 'questions': [], 'operations': [self.node(temp, layer, node_type, title)]})
        result = json.loads(self.execute('change', path, '--format', 'json').stdout)
        [node] = json.loads(self.execute('search', title).stdout)
        return result['changeSetId'], node['key'], node['id']

    def setUp(self):
        super().setUp()
        self.execute('init', '--mode', 'balanced')
        _, self.rule, self.rule_id = self.created('rule', 'L1', 'business_rule', 'Sum rule')
        self.change_id, self.key, self.node_id = self.created('screen', 'L3', 'screen', 'Task list')
        (self.directory / 'test_extra.py').write_bytes(TEST)  # another session's test, committed before this work
        self.git('init', '-q')
        self.git('add', '-A')
        self.git('commit', '-qm', 'base')
        (self.directory / 'app.py').write_bytes(APP)
        (self.directory / 'test_app.py').write_bytes(TEST)

    def finish(self, *args, code=0):
        result = self.execute('finish', self.change_id, '--format', 'json', *args, code=code)
        return json.loads(result.stdout) if result.stdout else json.loads(result.stderr)

    def artifact(self, path):
        found = [a for a in json.loads(self.execute('artifacts', '--details').stdout) if a['path'] == path]
        return found[0] if found else None

    def binds(self, *extra, code=0):
        return self.finish('--bind', f'app.py={self.key}', '--bind', f'test_app.py={self.key}', *extra, code=code)

    def bind_proposal(self, result):
        return json.loads((self.directory / result['bind']['proposal']).read_bytes())

    def test_an_unchanged_file_is_registered_as_found_and_its_binding_is_reviewed(self):
        # Nothing shows this work wrote test_extra.py: registered as found (source_explicit, no forChangeSet), so
        # the person reviews its binding (exit 4) instead of an authored binding applying with no approval.
        first = self.binds('--bind', f'test_extra.py={self.key}', code=4)
        self.assertEqual((first['stage'], first['status']), ('bind', 'approval_required'), first)
        self.assertEqual(first['registeredUnchanged'], ['test_extra.py'])
        [op] = [op for op in self.bind_proposal(first)['operations']
                if op['action'] == 'create_artifact' and op['artifact']['path'] == 'test_extra.py']
        self.assertEqual(op['basis'], 'source_explicit')
        self.assertNotIn('forChangeSet', op)
        self.assertNotIn('forNodes', op)
        self.assertEqual([(b['nodeId'], b['relation'], b['status']) for b in op['artifact']['bindings']],
                         [(self.node_id, 'verifies', 'confirmed')])
        self.assertIsNone(self.artifact('test_extra.py'))
        from inspan.cli.finish import finish_text
        self.assertIn('registered as found: test_extra.py', finish_text(first))

    def test_under_ai_decision_mode_the_ai_decision_approves_an_unchanged_file(self):
        turn_ai_decides(self.store, 'on')
        first = self.binds('--bind', f'test_extra.py={self.rule}', '--ai', 'claude', '--reason',
                           'the tester wrote it for the sum rule', '--evidence', 'test_extra.py', 'asserts add')
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)
        self.assertNotIn('fixBindings', first)  # registered as found: reviewed, no forNodes
        self.assertEqual([(b['nodeId'], b['status']) for b in self.artifact('test_extra.py')['bindings']],
                         [(self.rule_id, 'confirmed')])
        record = json.loads((self.store / 'changes' / f"{first['bind']['changeSetId']}.json").read_bytes())
        self.assertEqual(record['approval']['approvedVia'], 'ai_decision')

    def test_a_node_outside_the_layers_is_refused_with_runnable_next_argv(self):
        error = self.finish('--bind', f'app.py={self.key}', '--bind', f'test_app.py={self.key},{self.rule}',
                            code=2)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn(f'--bind test_app.py={self.rule}: {self.change_id} did not touch that Node', error['message'])
        self.assertIn('hand-written update_artifact Proposal with forNodes', error['message'])
        [without] = error['nextArgv']  # the person decides: no AI line
        self.assertEqual(without['argv'][3:], ['--bind', f'app.py={self.key}', '--bind', f'test_app.py={self.key}'])
        self.assertIsNone(self.artifact('test_app.py'))
        first = json.loads(self.execute(*without['argv'][1:], '--format', 'json').stdout)
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'), first)

    def outside(self, *extra, code=2):
        return self.finish('--bind', f'app.py={self.key}', '--bind', f'test_app.py={self.key},{self.rule}', *extra,
                           code=code)

    def test_under_ai_decision_mode_the_ai_decision_approves_the_reviewed_binding(self):
        turn_ai_decides(self.store, 'on')
        error = self.outside()['error']
        without, decided = error['nextArgv']
        self.assertNotIn(self.rule, ' '.join(without['argv']))
        argv = decided['argv']
        self.assertEqual(argv[argv.index('--ai') + 1], 'ai:<name>')
        self.assertEqual(argv[argv.index('--evidence') + 1], 'test_app.py')  # --evidence names the file
        self.assertIn(f'<why: test_app.py verifies {self.rule}>', decided['placeholders'])
        first = self.outside('--ai', 'claude', '--reason', 'test_app.py checks the sum rule', '--evidence',
                             'test_app.py', 'asserts add(1, 2) == 3', code=0)
        self.assertEqual((first['status'], first['bind']['status'], first['bind']['aiDecision']),
                         ('observed', 'applied', {'decisionId': f"{first['bind']['changeSetId']}#approval"}), first)
        self.assertEqual(first['fixBindings'], [{'path': 'test_app.py', 'key': self.rule, 'reviewedNode': True}])
        from inspan.cli.finish import finish_text
        self.assertIn(f"binding: test_app.py -> {self.rule} (a Node this ChangeSet did not change", finish_text(first))
        self.assertEqual(sorted((b['nodeId'], b['status']) for b in self.artifact('test_app.py')['bindings']),
                         sorted([(self.node_id, 'confirmed'), (self.rule_id, 'confirmed')]))
        record = json.loads((self.store / 'changes' / f"{first['bind']['changeSetId']}.json").read_bytes())
        self.assertEqual(record['approval']['approvedVia'], 'ai_decision')
        # The decision record names the reviewed binding it approved.
        decision = json.dumps(record['approval'])
        self.assertIn(f'test_app.py -> {self.rule}', decision)
        # A reviewed binding widens nothing the call observes: only this ChangeSet's files.
        counts = first['observations']
        self.assertEqual(counts['recorded'] + counts['current'], 2, counts)

    def test_an_ai_decision_that_names_neither_file_nor_key_approves_no_reviewed_binding(self):
        turn_ai_decides(self.store, 'on')
        error = self.outside('--ai', 'claude', '--reason', 'checked the outside commit', '--evidence', 'abc123',
                             'a rename only')['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIsNone(self.artifact('test_app.py'))
        decided = error['nextArgv'][1]['argv']
        self.assertEqual(decided.count('--ai'), 1)
        self.assertNotIn('abc123', decided)

    def test_the_decision_line_of_a_call_with_test_run_drops_it(self):
        turn_ai_decides(self.store, 'on')
        error = self.outside('--test-run', 'tr_0123456789abcdef0123456789abcdef')['error']
        self.assertEqual(error['code'], 'INVALID_INPUT', error)
        without, decided = error['nextArgv']
        self.assertIn('--test-run', without['argv'])
        self.assertNotIn('--test-run', decided['argv'])
        from inspan.cli.main import parser
        parser().parse_args([*decided['argv'][1:]])  # runs as printed: no usage error


class ElsewhereTextTests(unittest.TestCase):
    def test_the_text_leaves_suggested_edges_elsewhere_out(self):
        from inspan.cli.finish import gate_lines
        self.assertEqual(gate_lines({'elsewhere': {'edges': 22, 'code': 1}}), ['elsewhere: code 1'])
        self.assertEqual(gate_lines({'elsewhere': {'edges': 22}}), [])


if __name__ == '__main__':
    unittest.main()
