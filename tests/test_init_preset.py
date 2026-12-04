"""`init --preset`: the exact starting policy, its exclusivity with --mode, and what it lets through.

Every journey runs the real CLI on a temporary application directory. Approvals are synthetic test-only records.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import io
import json
import shlex
import unittest
import unittest.mock

from git_support import GitFixture
from inspan.cli import apply as cli_apply
from inspan.cli.main import main as cli_main
from inspan.code.merge_guard import CI_PATH, ci_snippet
from test_cli import TemporaryProject
from inspan.core.content_validation import new_project_bindings
from inspan.core.model_store import encode_json, read_snapshot
from inspan.core.project import (GITIGNORE_ENTRIES, GITIGNORE_HEADER, INIT_PRESETS, MANAGED_GATE, init_project,
                            managed_next)
from inspan.core.validate import validate_project

EXPLICIT_RISKS = ['destructive_change', 'external_deploy', 'schema_migration', 'resolves_question']
GREENFIELD = {'defaultMode': 'balanced', 'layerModes': {
    'L0': 'strict', 'L1': 'balanced', 'L2': 'balanced',
    'L3': 'autonomous', 'L4': 'autonomous', 'L5': 'autonomous', 'L6': 'autonomous',
}}


MANAGED = {'managed': {'roots': ['.']}}  # both presets start a managed project: the whole application


def expected_config(name, approval, implementation=None):
    config = {
        'schemaVersion': '0.0.1', 'revision': 1, 'project': {'name': name},
        'approval': {**approval, 'requiresExplicitApprovalFor': EXPLICIT_RISKS},
        'ai': {'adapter': 'auto'},
        'validation': {'contentSchemas': new_project_bindings()},
    }
    if implementation is not None:
        config['implementation'] = implementation
    return config


class PresetJourney(TemporaryProject):
    steps = 0

    def prepare(self, *operations):
        """compile + prepare one Proposal; returns (request path, request, temporary IDs)."""
        self.steps += 1
        name = f'step{self.steps}'
        proposal = self.save(name + '-proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_preset_' + name,
            'status': 'ready', 'summary': 'Synthetic preset policy fixture', 'questions': [],
            'operations': list(operations),
        })
        compiled = json.loads(self.execute('compile', proposal).stdout)
        plan = self.save(name + '-plan.json', compiled)
        request = json.loads(self.execute('prepare', plan).stdout)
        return self.save(name + '-request.json', request), request, compiled['compileInfo']['temporaryIds']

    def apply(self, path, request=None):
        args = ['apply', path]
        if request is not None:
            approval = self.save(f'approval-{self.steps}.json', {
                'status': 'approved', 'requestHash': request['requestHash'],
                'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-11-12T12:00:00Z',
            })
            args += ['--approval', approval]
        result = json.loads(self.execute(*args).stdout)
        self.assertEqual(result['status'], 'applied')
        return result

    def refused(self, path):
        before = read_snapshot(self.store)
        denied = self.execute('apply', path, code=2)
        self.assertEqual(json.loads(denied.stderr)['error']['code'], 'APPROVAL_REQUIRED')
        self.assertEqual(read_snapshot(self.store), before)

    @staticmethod
    def node(temp, layer, node_type, title, **content):
        content = content or {'description': title}
        if layer in ('L2', 'L6'):  # init binds L2 and L6 types to core.acceptance-criteria
            content.setdefault('acceptanceCriteria', [title + ' succeeds'])
        return {'opId': 'op_' + temp, 'action': 'create_node', 'tempId': 'tmp:' + temp,
                'basis': 'user_explicit', 'reason': 'Synthetic preset fixture',
                'node': {'layer': layer, 'type': node_type, 'title': title, 'content': content}}

    @staticmethod
    def link(source, target, basis='user_explicit', edge_type='depends_on'):
        # A user_explicit link compiles to a confirmed Edge, an inferred one to a suggested Edge.
        return {'opId': 'op_link', 'action': 'link_nodes', 'basis': basis, 'reason': 'Synthetic relationship',
                'from': source, 'to': target, 'type': edge_type}

    def edge(self, node_id, edge_type, status):
        """The one Edge of `node_id` with this type and status, as `inspan edges` lists it."""
        [edge] = [edge for edge in json.loads(self.execute('edges', node_id).stdout)
                  if (edge['type'], edge['status']) == (edge_type, status)]
        return edge

    def created(self, *operations):
        path, request, ids = self.prepare(*operations)
        self.apply(path, request if request['approvalRequirement']['required'] else None)
        return ids


class InitPresetTests(PresetJourney):
    def hint(self):
        # An init without a preset reports the missing .gitignore entries instead of writing them.
        entries = list(GITIGNORE_ENTRIES)
        return {'path': str(self.directory / '.gitignore'), 'status': 'hint', 'entries': entries, 'missing': entries,
                'message': 'init does not edit .gitignore: add these lines yourself (or start with inspan init --preset '
                           'lite, which appends them): ' + ', '.join(entries)}

    def test_greenfield_writes_the_exact_config_and_validates(self):
        result = json.loads(self.execute('init', '--preset', 'greenfield', '--name', 'Fresh app').stdout)
        expected = expected_config('Fresh app', GREENFIELD, MANAGED)
        # For a managed project init names what comes next; it installs nothing.
        # Like lite, greenfield appends the runtime entries to .gitignore: a managed project is worked on in Git
        # worktrees, and a tracked lock file or cache would follow every one of them.
        entries = list(GITIGNORE_ENTRIES)
        self.assertEqual(result, {'status': 'initialized', 'projectRoot': str(self.store), 'config': expected,
                                  'warnings': [],
                                  'gitignore': {'path': str(self.directory / '.gitignore'), 'status': 'created',
                                                'entries': entries, 'added': entries},
                                  'preset': 'greenfield',
                                  'next': managed_next(self.directory)})
        self.assertEqual((self.directory / '.gitignore').read_text(encoding='utf-8').splitlines(),
                         [GITIGNORE_HEADER, *entries])
        self.assertFalse((self.directory / '.claude').exists(), 'init names the edit hook and does not install it')
        self.assertEqual((self.store / 'config.json').read_bytes(), encode_json(expected))
        self.assertEqual(validate_project(self.store, quiet=True), ([], []))
        self.assertEqual(json.loads(self.execute('validate').stdout)['status'], 'passed')
        self.assertEqual(json.loads(self.execute('config').stdout), expected)
        effective = json.loads(self.execute('config', '--effective').stdout)['effective']['implementation']
        self.assertEqual(effective['managed'], {'roots': ['.'], 'lifecycles': ['draft', 'review', 'approved']})

    def test_a_managed_preset_names_the_hook_the_linking_loop_and_the_gate(self):
        """`next` of a preset that starts a managed project: the hook install command for this application, the
        loop `change` prints after each design change, and the gate. An init without a preset has no `next`."""
        project = shlex.join(['--project', str(self.directory)])
        hook, loop, gate, ignore = managed_next(self.directory)
        self.assertIn(f'inspan adapter install claude --hook {project} ', hook)
        for command in ('inspan change <proposal>', 'the command that change prints: inspan finish <chg> drafts',
                        'add --bind PATH=KEY', 'add --file PATH for each file you wrote for this change',
                        'inspan finish <chg> --ran <exit code> --output <file> records them',
                        'finish must end done'):
            self.assertIn(command, loop)
        self.assertEqual(MANAGED_GATE, 'code,implementation,coverage,tests,edits,lag,docs')
        self.assertIn('Before a handoff: inspan open-items --fail-on code,implementation,coverage,tests,edits,lag,docs '
                      '(the loop gate, --fail-on loop; finish and fix check it; lag is a Node that states a name the code '
                      'dropped: revise the Node, or record content.x-notInCode, by Proposal; docs is a generated document '
                      'that is not the rendering of its View: inspan render --doc PATH). In CI: inspan open-items '
                      '--fail-on merge --no-ledger (the merge gate', gate)
        self.assertIn('once an edit of a registered file is committed, or without Git, only code reports its stale '
                      'observation', gate)
        self.assertIn('run it in the main checkout after every delegated agent has finished and its work is merged',
                      gate)
        # `inspan guard ci` needs a Git worktree: it is named only where a .git lies at or above the application.
        self.assertNotIn('inspan guard ci --project', gate)
        self.assertIn('not in a Git worktree', gate)
        self.assertIn('.gitignore', ignore)
        self.assertIn('until the first commit every file Git does not ignore counts as a changed file', ignore)
        (self.directory / '.git').mkdir()
        self.assertIn(f'inspan guard ci {project} prints a workflow with the merge gate', managed_next(self.directory)[2])
        self.assertIn(f"inspan guard ci {shlex.join(['--project', str(self.directory / 'sub')])} ",
                      managed_next(self.directory / 'sub')[2], 'a repository above the application counts')
        (self.directory / '.git').rmdir()
        for preset in ('greenfield', 'lite'):
            with self.subTest(preset=preset):
                other = self.directory / preset
                other.mkdir()
                self.assertEqual(init_project(other, preset=preset)['next'], managed_next(other))
        for mode in (None, 'strict', 'autonomous'):
            other = self.directory / str(mode)
            other.mkdir()
            self.assertNotIn('next', init_project(other, mode=mode))

    def test_default_init_is_unchanged(self):
        result = json.loads(self.execute('init', '--name', 'Plain').stdout)
        expected = expected_config('Plain', {'defaultMode': 'balanced', 'layerModes': {}})
        self.assertEqual(result, {'status': 'initialized', 'projectRoot': str(self.store), 'config': expected,
                                  'warnings': [], 'gitignore': self.hint()})
        self.assertFalse((self.directory / '.gitignore').exists(), 'only a preset writes .gitignore')
        self.assertEqual((self.store / 'config.json').read_bytes(), encode_json(expected))
        other = self.directory / 'other'
        other.mkdir()
        self.assertEqual(init_project(other, mode='strict')['config'],
                         expected_config('other', {'defaultMode': 'strict', 'layerModes': {}}))

    def test_preset_and_mode_are_exclusive_on_the_command_line(self):
        for mode in ('strict', 'balanced', 'autonomous'):
            for args in (('--preset', 'greenfield', '--mode', mode), ('--mode', mode, '--preset', 'greenfield')):
                with self.subTest(args=args):
                    result = self.execute('init', *args, code=64)
                    self.assertIn('not allowed with argument', result.stderr)
        self.assertIn('invalid choice', self.execute('init', '--preset', 'unknown', code=64).stderr)
        self.assertEqual(list(self.directory.iterdir()), [self.source])

    def test_core_api_rejects_a_mode_beside_a_preset_and_an_unknown_name(self):
        for kwargs in ({'preset': 'greenfield', 'mode': 'balanced'}, {'preset': 'greenfield', 'mode': 'strict'},
                       {'preset': 'unknown'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                init_project(self.directory, **kwargs)
        self.assertEqual(list(self.directory.iterdir()), [self.source])
        result = init_project(self.directory, name='api', preset='greenfield')
        self.assertEqual(result['config'], expected_config('api', GREENFIELD, MANAGED))
        result['config']['approval']['layerModes']['L0'] = 'autonomous'  # the written config is a copy
        result['config']['implementation']['managed']['roots'].append('src')
        self.assertEqual(INIT_PRESETS['greenfield'], {**GREENFIELD, 'implementation': MANAGED, 'gitignore': True})

    def test_setting_the_same_layer_modes_later_takes_one_approval(self):
        # What choosing the preset at init saves: on a default project the same policy is a weakening Config change.
        self.execute('init')
        path, request, _ = self.prepare({
            'opId': 'op_config', 'action': 'update_config', 'expectedRevision': 1, 'basis': 'user_explicit',
            'reason': 'Adopt the greenfield layer modes later',
            'changes': [{'op': 'replace', 'path': '/approval/layerModes', 'value': GREENFIELD['layerModes']}],
        })
        requirement = request['approvalRequirement']
        self.assertTrue(requirement['required'])
        self.assertEqual(requirement['explicitRiskFlags'], ['destructive_change'])
        self.refused(path)


class GreenfieldApprovalTests(PresetJourney):
    """What the preset lets through, as prepare and apply judge it."""

    def setUp(self):
        super().setUp()
        self.execute('init', '--preset', 'greenfield')

    def assertRequirement(self, request, required, mode, layers):
        requirement = request['approvalRequirement']
        self.assertEqual((requirement['required'], requirement['effectiveMode'], requirement['layerModes']),
                         (required, mode, layers))
        return requirement

    def test_an_l6_only_node_create_needs_no_approval(self):
        path, request, _ = self.prepare(self.node('feature', 'L6', 'feature_specification', 'Export tasks'))
        self.assertRequirement(request, False, 'autonomous', {'L6': 'autonomous'})
        self.apply(path)

    def test_a_confirmed_link_inside_l3_to_l6_needs_no_approval(self):
        ids = self.created(self.node('store', 'L4', 'data_model', 'Task storage'))
        path, request, _ = self.prepare(self.node('feature', 'L6', 'feature_specification', 'Export tasks'),
                                        self.link('tmp:feature', ids['tmp:store']))
        self.assertRequirement(request, False, 'autonomous', {'L4': 'autonomous', 'L6': 'autonomous'})
        self.apply(path)
        edges = json.loads(self.execute('edges', ids['tmp:store']).stdout)
        self.assertEqual([edge['status'] for edge in edges], ['confirmed'])

    def test_a_confirmed_link_from_a_new_l6_node_to_l1_needs_balanced_review(self):
        ids = self.created(self.node('term', 'L1', 'glossary', 'Task'))
        path, request, _ = self.prepare(self.node('feature', 'L6', 'feature_specification', 'Export tasks'),
                                        self.link('tmp:feature', ids['tmp:term']))
        requirement = self.assertRequirement(request, True, 'balanced', {'L1': 'balanced', 'L6': 'autonomous'})
        self.assertEqual(requirement['balancedReviewReasons'], ['confirmed_relationship'])
        self.assertEqual([rule['reason'] for rule in requirement['requiredBy']], ['confirmed_relationship'])
        self.refused(path)
        self.apply(path, request)
        # The same link as a suggestion is additive draft work.
        path, request, _ = self.prepare(self.node('report', 'L6', 'feature_specification', 'Report tasks'),
                                        self.link('tmp:report', ids['tmp:term'], basis='inferred'))
        self.assertRequirement(request, False, 'balanced', {'L1': 'balanced', 'L6': 'autonomous'})

    def test_a_link_to_an_l0_node_is_strict(self):
        path, request, ids = self.prepare(self.node('goal', 'L0', 'principle', 'Keep data local'))
        self.assertRequirement(request, True, 'strict', {'L0': 'strict'})
        self.refused(path)
        self.apply(path, request)
        for basis in ('user_explicit', 'inferred'):
            with self.subTest(basis=basis):
                path, request, _ = self.prepare(self.node('feature', 'L6', 'feature_specification', 'Export tasks'),
                                                self.link('tmp:feature', ids['tmp:goal'], basis=basis))
                requirement = self.assertRequirement(request, True, 'strict', {'L0': 'strict', 'L6': 'autonomous'})
                self.assertEqual(requirement['requiredBy'][0]['rule'], 'strict_mode')
                self.assertEqual(requirement['requiredBy'][0]['layers'], ['L0'])
                self.refused(path)

    def test_a_lifecycle_transition_inside_l6_needs_no_approval(self):
        ids = self.created(self.node('feature', 'L6', 'feature_specification', 'Export tasks'))
        path, request, _ = self.prepare({
            'opId': 'op_review', 'action': 'transition_node', 'nodeId': ids['tmp:feature'], 'expectedRevision': 1,
            'fromLifecycle': 'draft', 'toLifecycle': 'review', 'basis': 'user_explicit', 'reason': 'Ready for review',
        })
        self.assertRequirement(request, False, 'autonomous', {'L6': 'autonomous'})
        self.apply(path)

    def test_an_approved_l4_edit_with_an_l6_impact_candidate_needs_no_approval(self):
        # Autonomous computes no Balanced review reasons: non_draft_node and impact_review do not apply in L3–L6.
        store = self.created(self.node('store', 'L4', 'data_model', 'Task storage',
                                       description='Stores tasks', limit='At most 1000 tasks'))['tmp:store']
        feature = self.created(self.node('feature', 'L6', 'feature_specification', 'Export tasks'),
                               self.link('tmp:feature', store))['tmp:feature']
        for revision, (before, after) in enumerate((('draft', 'review'), ('review', 'approved')), start=1):
            path, request, _ = self.prepare(*({
                'opId': f'op_{name}', 'action': 'transition_node', 'nodeId': node_id, 'expectedRevision': revision,
                'fromLifecycle': before, 'toLifecycle': after, 'basis': 'user_explicit', 'reason': 'Synthetic review',
            } for name, node_id in (('store', store), ('feature', feature))))
            self.assertRequirement(request, False, 'autonomous', {'L4': 'autonomous', 'L6': 'autonomous'})
            self.apply(path)
        path, request, _ = self.prepare({
            'opId': 'op_limit', 'action': 'update_node', 'nodeId': store, 'expectedRevision': 3,
            'basis': 'user_explicit', 'reason': 'Raise the task limit',
            'changes': [{'op': 'replace', 'path': '/content/limit', 'value': 'At most 5000 tasks'}],
        })
        requirement = self.assertRequirement(request, False, 'autonomous', {'L4': 'autonomous', 'L6': 'autonomous'})
        self.assertEqual((requirement['riskFlags'], requirement['requiredBy']), ([], []))
        self.assertNotIn('balancedReviewReasons', requirement)
        self.assertEqual([(item['nodeId'], item['decision']) for item in request['impacts']], [(feature, 'review')])
        self.apply(path)

    def test_a_destructive_change_in_l6_still_needs_explicit_approval(self):
        ids = self.created(self.node('feature', 'L6', 'feature_specification', 'Export tasks',
                                     description='Export tasks to a file', limit='At most 1000 rows'))
        node_id = ids['tmp:feature']
        for operation in (
            {'opId': 'op_trim', 'action': 'update_node', 'nodeId': node_id, 'expectedRevision': 1,
             'basis': 'user_explicit', 'reason': 'Drop the row limit',
             'changes': [{'op': 'remove', 'path': '/content/limit'}]},
            {'opId': 'op_delete', 'action': 'delete_node', 'nodeId': node_id, 'expectedRevision': 1,
             'basis': 'user_explicit', 'reason': 'Remove the feature'},
        ):
            with self.subTest(action=operation['action']):
                path, request, _ = self.prepare(operation)
                requirement = self.assertRequirement(request, True, 'autonomous', {'L6': 'autonomous'})
                self.assertEqual(requirement['explicitRiskFlags'], ['destructive_change'])
                self.assertEqual([rule['rule'] for rule in requirement['requiredBy']], ['explicit_risk'])
                self.refused(path)

    def test_view_artifact_and_edge_changes_in_l3_to_l6_follow_autonomous_and_nodeless_ones_balanced(self):
        # What docs/cli.md#시작-프리셋 lists: View, Artifact and Edge changes inside L3–L6 apply without approval;
        # only a propagating confirmed Edge's deletion (destructive_change) still needs it.
        ids = self.created(self.node('store', 'L4', 'data_model', 'Task storage'),
                           self.node('feature', 'L6', 'feature_specification', 'Export tasks'))
        store, feature = ids['tmp:store'], ids['tmp:feature']
        both, l6 = {'L4': 'autonomous', 'L6': 'autonomous'}, {'L6': 'autonomous'}

        def without_approval(layers, operation):
            path, request, temporary = self.prepare(operation)
            self.assertRequirement(request, False, 'autonomous', layers)
            self.apply(path)
            return temporary

        def unlink(edge):
            return {'opId': 'op_unlink', 'action': 'unlink_nodes', 'edgeId': edge['id'],
                    'expectedRevision': edge['revision'], 'basis': 'user_explicit', 'reason': 'Synthetic removal'}

        without_approval(both, {
            'opId': 'op_view', 'action': 'create_view', 'tempId': 'tmp:view', 'basis': 'user_explicit',
            'reason': 'Synthetic view',
            'view': {'title': 'Tasks', 'sections': [{'title': 'All', 'nodeIds': [store, feature]}]},
        })
        artifact = without_approval(l6, {
            'opId': 'op_file', 'action': 'create_artifact', 'tempId': 'tmp:file', 'basis': 'user_explicit',
            'reason': 'Synthetic binding', 'artifact': {'path': 'app.py', 'bindings': [
                {'nodeId': feature, 'relation': 'implements', 'status': 'confirmed', 'reason': 'Test fixture'}]},
        })['tmp:file']
        without_approval(l6, {'opId': 'op_unfile', 'action': 'delete_artifact', 'artifactId': artifact,
                              'expectedRevision': 1, 'basis': 'user_explicit', 'reason': 'Synthetic removal'})
        self.created(self.link(feature, store))
        dependency = self.edge(store, 'depends_on', 'confirmed')
        without_approval(both, {
            'opId': 'op_reword', 'action': 'update_edge', 'edgeId': dependency['id'], 'expectedRevision': 1,
            'basis': 'user_explicit', 'reason': 'Reword the relationship',
            'changes': [{'op': 'replace', 'path': '/reason', 'value': 'Exports read the stored tasks'}],
        })
        self.created(self.link(store, feature, basis='inferred'))
        without_approval(both, unlink(self.edge(store, 'depends_on', 'suggested')))
        self.created(self.link(store, feature, edge_type='related_to'))
        without_approval(both, unlink(self.edge(store, 'related_to', 'confirmed')))
        path, request, _ = self.prepare(unlink(self.edge(store, 'depends_on', 'confirmed')))
        requirement = self.assertRequirement(request, True, 'autonomous', both)
        self.assertEqual(requirement['explicitRiskFlags'], ['destructive_change'])
        self.assertEqual([rule['rule'] for rule in requirement['requiredBy']], ['explicit_risk'])
        self.refused(path)

        # An Artifact with no bindings touches no Node, so the default mode Balanced judges it: registering
        # the file is additive, changing or deleting it is artifact_change.
        path, request, temporary = self.prepare({
            'opId': 'op_bare', 'action': 'create_artifact', 'tempId': 'tmp:bare', 'basis': 'user_explicit',
            'reason': 'Register a file', 'artifact': {'path': 'app.py', 'bindings': []}})
        self.assertRequirement(request, False, 'balanced', {})
        self.apply(path)
        bare = temporary['tmp:bare']
        for operation in (
            {'opId': 'op_move', 'action': 'update_artifact', 'artifactId': bare, 'expectedRevision': 1,
             'basis': 'user_explicit', 'reason': 'Move the file',
             'changes': [{'op': 'replace', 'path': '/path', 'value': 'main.py'}]},
            {'opId': 'op_drop', 'action': 'delete_artifact', 'artifactId': bare, 'expectedRevision': 1,
             'basis': 'user_explicit', 'reason': 'Stop tracking the file'},
        ):
            with self.subTest(action=operation['action']):
                path, request, _ = self.prepare(operation)
                requirement = self.assertRequirement(request, True, 'balanced', {})
                self.assertIn('artifact_change', requirement['balancedReviewReasons'])
                self.refused(path)

    def test_any_config_change_needs_approval_and_weakening_is_destructive(self):
        for change, risks in (
            ({'op': 'replace', 'path': '/project/name', 'value': 'Renamed'}, []),
            ({'op': 'replace', 'path': '/approval/layerModes/L0', 'value': 'balanced'}, ['destructive_change']),
        ):
            with self.subTest(path=change['path']):
                path, request, _ = self.prepare({
                    'opId': 'op_config', 'action': 'update_config', 'expectedRevision': 1,
                    'basis': 'user_explicit', 'reason': 'Synthetic Config change', 'changes': [change]})
                requirement = request['approvalRequirement']
                self.assertEqual((requirement['required'], requirement['effectiveMode']), (True, 'strict'))
                self.assertEqual(requirement['explicitRiskFlags'], risks)
                self.refused(path)


class AuthoredBindingTests(PresetJourney):
    """A link Proposal for code the host wrote (basis authored) applies without approval in a Balanced layer of
    either preset; the same confirmed binding on another basis is still reviewed (docs/operation-approval.md)."""

    def journey(self, preset, layer, node_type):
        self.execute('init', '--preset', preset)
        path, request, ids = self.prepare(self.node('feature', layer, node_type, 'Export tasks'))
        self.assertFalse(request['approvalRequirement']['required'])
        design = self.apply(path)['changeSetId']
        (self.directory / 'export.py').write_bytes(b'# written for the feature\n')

        def bind(basis, file, **fields):
            return {'opId': 'op_bind', 'action': 'create_artifact', 'tempId': 'tmp:file', 'basis': basis,
                    'reason': 'The host wrote this file for the feature', **fields,
                    'artifact': {'path': file, 'bindings': [{'nodeId': ids['tmp:feature'], 'relation': 'implements',
                                                            'status': 'confirmed', 'reason': 'Builds the export'}]}}
        path, request, _ = self.prepare(bind('user_explicit', 'app.py'))
        requirement = request['approvalRequirement']
        self.assertEqual((requirement['required'], requirement['effectiveMode'], requirement['balancedReviewReasons']),
                         (True, 'balanced', ['artifact_change']))
        self.refused(path)
        path, request, temporary = self.prepare(bind('authored', 'export.py', forChangeSet=design))
        requirement = request['approvalRequirement']
        self.assertEqual((requirement['required'], requirement['effectiveMode'], requirement['layerModes'],
                          requirement['balancedReviewReasons']), (False, 'balanced', {layer: 'balanced'}, []))
        self.apply(path)
        [artifact] = json.loads(self.execute('artifacts', '--node', ids['tmp:feature']).stdout)
        self.assertEqual((artifact['id'], artifact['bindings'][0]['status']), (temporary['tmp:file'], 'confirmed'))
        # Outside the Nodes of the named ChangeSet the Compiler refuses the confirmed binding (exit 2).
        other = self.created(self.node('report', layer, node_type, 'Report tasks'))['tmp:report']
        outside = bind('authored', 'app.py', forChangeSet=design)
        outside['artifact']['bindings'][0]['nodeId'] = other
        proposal = self.save('outside-proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_preset_outside',
            'status': 'ready', 'summary': 'Synthetic preset policy fixture', 'questions': [], 'operations': [outside]})
        denied = self.execute('compile', proposal, code=2)
        self.assertEqual(json.loads(denied.stderr)['error']['code'], 'AUTHORED_BINDING_OUT_OF_SCOPE')

    def test_lite_applies_an_authored_link_without_approval(self):
        self.journey('lite', 'L6', 'feature_specification')

    def test_greenfield_applies_an_authored_link_to_a_balanced_layer_without_approval(self):
        self.journey('greenfield', 'L2', 'product_requirement')


class ManagedLoopTests(PresetJourney, GitFixture):
    """A new application, from the printed commands alone: init --preset, a design change, its code, then the
    commands `change` prints. The code ends up registered, bound (confirmed) and observed, the implementation
    check is complete and the coverage gate passes, outside Git and before the first commit alike."""

    def printed(self, command, code=0, cwd=None):
        """Run one command as `change` printed it, from the application folder (or `cwd`)."""
        words = shlex.split(command)
        self.assertEqual(words[0], 'inspan')
        return self.execute(*words[1:], code=code, cwd=cwd)

    def gate(self, categories, code):
        report = json.loads(self.execute('open-items', '--format', 'json', '--fail-on', categories, code=code).stdout)
        return report['gate']['status'], report['categories']['coverage']

    def journey(self, preset, source, git=False, repo=None):
        self.source.unlink()  # a new application: no code yet
        result = json.loads(self.execute('init', '--preset', preset).stdout)
        self.assertEqual(result['next'], managed_next(self.directory))
        if git:
            self.init_git(repo or self.directory)  # no commit: HEAD is unborn
        lite = preset == 'lite'
        design = self.directory / 'design'
        design.mkdir()
        (design / 'export.proposal.json').write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_loop_export', 'status': 'ready',
            'summary': 'Synthetic managed loop fixture', 'questions': [],
            'operations': [self.node('feature', 'L6', 'feature_specification', 'Export tasks')]}))
        changed = json.loads(self.execute('change', 'design/export.proposal.json', '--format', 'json').stdout)
        change_id = changed['changeSetId']
        [finish] = changed['next']
        self.assertEqual(changed['status'], 'applied')
        self.assertEqual(finish, f'inspan finish {change_id}')
        # open-items names the step-by-step draft; `finish` runs the same Core functions.
        name = f'design/bind-{change_id[4:12]}-1.proposal.json'
        draft = f'inspan implementation-check {change_id} --suggest-out {name}'
        check = f'inspan implementation-check {change_id}'
        # Before the code: the Node owes code and test code, whatever Git knows.
        before = json.loads(self.printed(check, code=0 if lite else 1).stdout)
        self.assertEqual((before['status'], sorted(item['kind'] for item in before['items'])),
                         ('complete' if lite else 'incomplete', ['node_without_code', 'spec_without_test_code']))
        self.assertEqual({item.get('ruleSeverity', item['severity']) for item in before['items']}, {'error'})
        status, coverage = self.gate('coverage', 1)
        self.assertEqual((status, [(item['kind'], item['next']) for item in coverage['items']]),
                         ('failed', [('node_without_code', draft), ('spec_without_test_code', draft)]))
        for path, data in (('src/export.py', b'def export_tasks():\n    return []\n'),
                           ('tests/test_export.py', b'def test_export_tasks():\n    assert True\n')):
            (self.directory / path).parent.mkdir(exist_ok=True)
            (self.directory / path).write_bytes(data)
        status, coverage = self.gate('coverage', 1)
        self.assertEqual([item['path'] for item in coverage['items'] if item['kind'] == 'unmanaged_file'],
                         ['src/export.py', 'tests/test_export.py'])
        self.assertEqual({item['next'] for item in coverage['items']}, {draft},
                         'an unregistered file is drafted by the same command: a basis authored draft, not a drift one')
        # The printed command, unedited: it binds both files, since one Node can be meant, and observes them.
        first = json.loads(self.printed(finish + ' --format json').stdout)
        self.assertEqual((first['status'], first['bind']['status']), ('observed', 'applied'))
        proposal = json.loads((self.directory / f'design/finish-{change_id[4:12]}-bind-1.proposal.json').read_bytes())
        self.assertEqual([(op['action'], op['basis'], op['forChangeSet'], op['artifact']['path'],
                           [(b['relation'], b['status']) for b in op['artifact']['bindings']])
                          for op in proposal['operations']],
                         [('create_artifact', 'authored', change_id, 'src/export.py', [('implements', 'confirmed')]),
                          ('create_artifact', 'authored', change_id, 'tests/test_export.py', [('verifies', 'confirmed')])])
        after = json.loads(self.printed(check).stdout)
        self.assertEqual((after['status'], after['summary']['errors'], after['scope']['source']), ('complete', 0, source))
        self.assertEqual([item for item in after['items'] if item.get('ruleSeverity', item['severity']) == 'error'], [])
        # The session's own run, as it reported it (Core does not run it).
        second = json.loads(self.printed(finish + ' --format json --ran 0 --passed 1 --failed 0 --skipped 0 '
                                                  '-- python -m pytest tests').stdout)
        self.assertEqual((second['status'], second['testRun']['outcome']), ('done', 'passed'))
        status, coverage = self.gate(MANAGED_GATE, 0)
        self.assertEqual((status, coverage['status'], coverage['items'], coverage['scope']['files']),
                         ('passed', 'checked', [], 2))

    def stale_after_the_loop(self, git, preset='greenfield'):
        """The loop is done and the gate passes; then a bound, observed file is edited (and, in Git, committed).
        The gate init and `guard ci` print must fail until the file is observed again; without `code` it passes.
        A registered file that was moved is the same, until its Artifact is given the new path."""
        self.journey(preset, 'unborn' if git else 'filesystem', git=git)
        printed = shlex.split(managed_next(self.directory)[2].split(': ', 1)[1].split(' (', 1)[0])
        self.assertEqual(printed, ['inspan', 'open-items', '--fail-on', MANAGED_GATE])
        old = 'implementation,coverage'  # the gate before `code` joined it

        def gate(categories, code):
            report = json.loads(self.execute(*printed[1:3], categories, '--format', 'json', code=code).stdout)
            return (report['gate']['status'], report['gate']['failed'],
                    [(item['path'], item['state'], item['staleReasons']) for item in report['categories']['code']['items']],
                    [(item['path'], item['kind']) for item in report['categories']['implementation']['items']])

        if git:
            self.git_commit()
        self.assertEqual(gate(MANAGED_GATE, 0), ('passed', [], [], []))
        (self.directory / 'src/export.py').write_bytes(b'def export_tasks():\n    return [1]\n')
        stale = [('src/export.py', 'changed', ['file_changed'])]
        if git:
            # Before the commit the edit is a changed file: the implementation check itself names it.
            self.assertEqual(gate(old, 1), ('failed', ['implementation'], stale, [('src/export.py', 'stale_observation')]))
            self.git_commit()
        # Committed (or outside Git, where no file counts as changed): `implementation` no longer sees the file.
        self.assertEqual(gate(old, 0), ('passed', [], stale, []), 'the gate without code passes on a stale observation')
        self.assertEqual(gate(MANAGED_GATE, 1), ('failed', ['code'], stale, []))
        if git:
            [step] = [line.strip()[len('- run: '):] for line in self.execute('guard', 'ci').stdout.splitlines()
                      if 'open-items' in line and line.strip().startswith('- run: ')]
            self.assertEqual(shlex.split(step), ['inspan', 'open-items', '--project', '.', '--fail-on', 'merge',
                                                 '--no-ledger'])
            self.assertEqual(json.loads(self.printed(step + ' --format json', code=1).stdout)['gate']['failed'], ['code'],
                             'the CI step as the workflow runs it')
        [item] = json.loads(self.execute('open-items', '--format', 'json').stdout)['categories']['code']['items']
        if git:  # a commit of bytes nobody checked since the observation: the record states what was read
            refused = self.printed(item['next'], code=2)  # inspan artifact-observation record <aid>
            self.assertEqual(json.loads(refused.stderr)['error']['code'], 'COMMITTED_OUTSIDE')
            self.printed(item['next'] + " --reason 'Read the committed edit against FEAT-001'")
        else:
            self.printed(item['next'])  # inspan artifact-observation record <aid>
        self.assertEqual(gate(MANAGED_GATE, 0), ('passed', [], [], []))
        # A registered file that was deleted is the same: its binding still stands, so only `code` names it.
        (self.directory / 'tests/test_export.py').unlink()
        if git:
            self.git_commit()
        missing = [('tests/test_export.py', 'missing', ['FILE_MISSING'])]
        self.assertEqual(gate(old, 0), ('passed', [], missing, []))
        self.assertEqual(gate(MANAGED_GATE, 1), ('failed', ['code'], missing, []))
        # The file was moved, not edited: no observation resolves it (`next` shows the history). The Artifact is
        # given the new path instead (docs/code-linking.md), and the gate passes again.
        [item] = json.loads(self.execute('open-items', '--format', 'json').stdout)['categories']['code']['items']
        self.assertEqual(shlex.split(item['next'])[:3], ['inspan', 'artifact-observation', 'show'])
        (self.directory / 'tests/test_exporting.py').write_bytes(b'def test_export_tasks():\n    assert True\n')
        [artifact] = [a for a in json.loads(self.execute('artifacts').stdout) if a['path'] == 'tests/test_export.py']
        (self.directory / 'design/move.proposal.json').write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_loop_move', 'status': 'ready',
            'summary': 'Synthetic managed loop fixture', 'questions': [],
            'operations': [{'opId': 'op_move', 'action': 'update_artifact', 'artifactId': artifact['id'],
                            'expectedRevision': artifact['revision'], 'basis': 'user_explicit',
                            'reason': 'The test file was renamed',
                            'changes': [{'op': 'replace', 'path': '/path', 'value': 'tests/test_exporting.py'}]}]}))
        move = ('change', 'design/move.proposal.json', '--observe', '--wait', '30', '--format', 'json')
        if preset == 'lite':  # L6 is Balanced: changing a file record field is reviewed (artifact_change)
            stopped = json.loads(self.execute(*move, code=4).stdout)
            self.assertEqual((stopped['status'], stopped['approvalRequirement']['balancedReviewReasons']),
                             ('approval_required', ['artifact_change']))
            (self.directory / 'design/move.approval.json').write_bytes(encode_json({
                'status': 'approved', 'requestHash': stopped['requestHash'],
                'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-11-12T12:00:00Z'}))
            self.execute('apply', 'design/move.prepared.json', '--approval', 'design/move.approval.json', '--observe')
        else:
            self.assertEqual(json.loads(self.execute(*move).stdout)['status'], 'applied')
        if git:
            self.git_commit()
        self.assertEqual(gate(MANAGED_GATE, 0), ('passed', [], [], []))

    def test_the_gate_fails_on_a_committed_edit_of_an_observed_file_until_it_is_observed_again(self):
        self.stale_after_the_loop(git=True)

    def test_the_gate_fails_without_git_on_an_edit_of_an_observed_file_until_it_is_observed_again(self):
        self.stale_after_the_loop(git=False)

    def test_the_gate_of_a_lite_project_fails_on_an_edit_of_an_observed_file_until_it_is_observed_again(self):
        self.stale_after_the_loop(git=False, preset='lite')

    def test_the_ci_step_of_an_application_in_a_subfolder_fails_in_a_new_clone_until_the_file_is_observed_again(self):
        """The application is `svc/app` of its repository (lite): `guard ci` prints the gate with that path, and the
        step is run from the root of a new clone, as a CI job does."""
        root = self.directory
        self.directory = root / 'repo' / 'svc' / 'app'
        self.directory.mkdir(parents=True)
        self.store, self.source = self.directory / '.inspan', self.directory / 'app.py'
        self.source.write_bytes(b'# unrelated application source\n')
        self.journey('lite', 'unborn', git=True, repo=root / 'repo')
        [step] = [line.strip()[len('- run: '):] for line in self.execute('guard', 'ci').stdout.splitlines()
                  if 'open-items' in line and line.strip().startswith('- run: ')]
        self.assertEqual(shlex.split(step), ['inspan', 'open-items', '--project', 'svc/app', '--fail-on', 'merge',
                                             '--no-ledger'])

        def cloned(name, code):
            self.git_commit()
            self.git('clone', '--quiet', self.repo, root / name)
            return json.loads(self.printed(step + ' --format json', code=code, cwd=root / name).stdout)['gate']

        self.assertEqual(cloned('clone-done', 0)['status'], 'passed')
        (self.directory / 'src/export.py').write_bytes(b'def export_tasks():\n    return [1]\n')
        old = step.replace('merge', 'implementation,coverage')
        gate = cloned('clone-edited', 1)
        self.assertEqual((gate['status'], gate['failed']), ('failed', ['code']))
        self.assertEqual(json.loads(self.printed(old + ' --format json', cwd=root / 'clone-edited').stdout)['gate']['status'],
                         'passed', 'the gate without code passes on the committed edit')
        [item] = json.loads(self.execute('open-items', '--format', 'json').stdout)['categories']['code']['items']
        # Committed after its observation, to bytes nobody checked: the record states what was read.
        refused = self.printed(item['next'], code=2)
        self.assertEqual(json.loads(refused.stderr)['error']['code'], 'COMMITTED_OUTSIDE')
        self.printed(item['next'] + " --reason 'Read the committed edit against FEAT-001'")
        self.assertEqual(cloned('clone-observed', 0)['status'], 'passed')

    def approved_change(self):
        """A design change that needs a person's approval (a confirmed relation between two new L6 Nodes), applied
        with `apply --approval` as `change` printed it: (the apply result, the temporary IDs)."""
        design = self.directory / 'design'
        design.mkdir()
        (design / 'export.proposal.json').write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_loop_approved', 'status': 'ready',
            'summary': 'Synthetic managed loop fixture', 'questions': [],
            'operations': [self.node('feature', 'L6', 'feature_specification', 'Export tasks'),
                           self.node('format', 'L6', 'feature_specification', 'Export format'),
                           self.link('tmp:feature', 'tmp:format')]}))
        stopped = json.loads(self.execute('change', 'design/export.proposal.json', '--format', 'json', code=4).stdout)
        self.assertEqual((stopped['status'], stopped['approvalRequirement']['balancedReviewReasons']),
                         ('approval_required', ['confirmed_relationship']))
        (design / 'export.approval.json').write_bytes(encode_json({
            'status': 'approved', 'requestHash': stopped['requestHash'], 'approvedBy': 'test-only-synthetic-human',
            'approvedAt': '2026-11-12T12:00:00Z'}))
        applied = json.loads(self.execute('apply', 'design/export.prepared.json', '--approval',
                                          'design/export.approval.json').stdout)
        self.assertEqual(applied['status'], 'applied')
        plan = json.loads((design / 'export.plan.json').read_bytes())
        return applied, plan['compileInfo']['temporaryIds']

    def test_an_approved_apply_prints_the_loop_and_a_change_with_nothing_to_bind_prints_none(self):
        self.source.unlink()
        self.execute('init', '--preset', 'lite')
        applied, ids = self.approved_change()
        change_id = applied['changeSetId']
        self.assertEqual(applied['next'], [f'inspan finish {change_id}'], 'what change prints when it applies itself')
        path, request, _ = self.prepare(self.node('later', 'L6', 'feature_specification', 'Import tasks'))
        later = self.apply(path)
        self.assertEqual(later['next'], [f"inspan finish {later['changeSetId']}"])
        # Once the code of a Node is linked, a change of that Node has nothing to bind: no loop is printed.
        for path, data in (('src/export.py', b'def export_tasks():\n    return []\n'),
                           ('tests/test_export.py', b'def test_export_tasks():\n    assert True\n')):
            (self.directory / path).parent.mkdir(exist_ok=True)
            (self.directory / path).write_bytes(data)
        bindings = lambda relation: [{'nodeId': ids['tmp:feature'], 'relation': relation, 'status': 'confirmed',
                                      'reason': 'Written for the export'}]
        (self.directory / 'design/link.proposal.json').write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_loop_link', 'status': 'ready',
            'summary': 'Synthetic managed loop fixture', 'questions': [],
            'operations': [{'opId': f'op_file_{i}', 'action': 'create_artifact', 'basis': 'authored',
                            'forChangeSet': change_id, 'reason': 'Written for the export', 'tempId': f'tmp:file_{i}',
                            'artifact': {'path': path, 'bindings': bindings(relation)}}
                           for i, (path, relation) in enumerate((('src/export.py', 'implements'),
                                                                 ('tests/test_export.py', 'verifies')), 1)]}))
        self.execute('change', 'design/link.proposal.json', '--observe')
        node = json.loads(self.execute('get', ids['tmp:feature']).stdout)
        node = node.get('node', node)
        (self.directory / 'design/retitle.proposal.json').write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_loop_retitle', 'status': 'ready',
            'summary': 'Synthetic managed loop fixture', 'questions': [],
            'operations': [{'opId': 'op_retitle', 'action': 'update_node', 'basis': 'user_explicit',
                            'reason': 'A clearer title', 'nodeId': node['id'], 'expectedRevision': node['revision'],
                            'changes': [{'op': 'replace', 'path': '/title', 'value': 'Export every task'}]}]}))
        retitled = self.execute('change', 'design/retitle.proposal.json').stdout
        self.assertIn('\napply: applied ', retitled)
        # Its code is linked, and still observed again under the changed design: finish is the step after it.
        # The text Next is the finish call chained with the test step and the --ran call in one shell line.
        change = retitled.split('apply: applied ')[1].split()[0]
        last = retitled.rstrip('\n').splitlines()[-1]
        self.assertTrue(last.startswith(f"  inspan finish {change} && {{ "), retitled)
        self.assertIn(f"inspan finish {change} --ran $?", last)

    def test_an_approved_apply_of_a_project_that_is_not_managed_prints_what_it_always_printed(self):
        self.execute('init')
        applied, _ = self.approved_change()
        self.assertEqual(sorted(applied), ['changeSetId', 'exitCode', 'kind', 'paths', 'schemaVersion', 'status',
                                           'transactionId', 'validation', 'warnings'])

    def test_greenfield_without_git(self):
        self.journey('greenfield', 'filesystem')

    def test_greenfield_before_the_first_commit(self):
        self.journey('greenfield', 'unborn', git=True)

    def test_lite_without_git(self):
        self.journey('lite', 'filesystem')

    def test_lite_before_the_first_commit(self):
        self.journey('lite', 'unborn', git=True)



class LoopPresetDefaultsTests(PresetJourney):
    def test_the_loop_preset_blocks_destructive_changes_hashes_keys_and_waits_for_writes(self):
        init_project(self.directory, preset='loop')
        config = json.loads((self.store / 'config.json').read_bytes())
        self.assertEqual(config['approval']['deferReview'], {'maxOpen': 25, 'destructive': 'block'})
        self.assertEqual(config['keyScheme'], 'hashed')
        self.assertEqual(config['ai'], {'adapter': 'auto', 'writeWait': 15})
        self.assertEqual(validate_project(self.store, quiet=True)[0], [])

    def test_an_explicit_key_scheme_wins_over_the_preset(self):
        init_project(self.directory, preset='loop', key_scheme='sequential')
        self.assertEqual(json.loads((self.store / 'config.json').read_bytes())['keyScheme'], 'sequential')


class LoopPresetCITests(GitFixture, PresetJourney):
    """`init --preset loop` (at the person's terminal) writes the `guard ci` workflow, with the merge gate, to the
    worktree root when the application is in a Git worktree and no such file exists; it never overwrites one."""

    def init_loop(self, directory=None):
        out = io.StringIO()
        with unittest.mock.patch.object(cli_apply, 'interactive', return_value=True), \
                unittest.mock.patch('sys.stdout', out):
            self.assertEqual(cli_main(['init', str(directory or self.directory), '--preset', 'loop']), 0)
        return json.loads(out.getvalue())

    def test_the_loop_preset_writes_the_workflow_in_a_git_worktree(self):
        self.init_git(self.directory)
        result = self.init_loop()
        path = self.repo / CI_PATH
        self.assertEqual(result['ci'], {'status': 'written', 'path': str(path)})
        self.assertEqual(path.read_text(encoding='utf-8'), ci_snippet(self.store))
        self.assertTrue(path.read_text(encoding='utf-8').endswith(
            '      - run: inspan open-items --project . --fail-on merge --no-ledger\n'))
        self.assertIn('      - uses: actions/checkout@v4\n        with:\n          fetch-depth: 0\n',
                      path.read_text(encoding='utf-8'), 'the merge gate\'s lag reads the commits before each ChangeSet')
        self.assertIn(f"init wrote the CI workflow {path}", result['next'][-1])

    def test_an_application_below_the_root_gets_the_workflow_at_the_worktree_root(self):
        self.init_git(self.directory)
        app = self.directory / 'svc' / 'app'
        app.mkdir(parents=True)
        result = self.init_loop(app)
        self.assertEqual(result['ci'], {'status': 'written', 'path': str(self.repo / CI_PATH)})
        self.assertIn('--project svc/app --fail-on merge --no-ledger', (self.repo / CI_PATH).read_text(encoding='utf-8'))

    def test_an_existing_workflow_is_left_alone(self):
        self.init_git(self.directory)
        path = self.repo / CI_PATH
        path.parent.mkdir(parents=True)
        path.write_bytes(b'# the team\'s own workflow\n')
        result = self.init_loop()
        self.assertEqual(result['ci'], {'status': 'exists', 'path': str(path)})
        self.assertEqual(path.read_bytes(), b'# the team\'s own workflow\n')
        self.assertFalse(any('init wrote the CI workflow' in line for line in result['next']))

    def test_without_git_nothing_is_written(self):
        result = self.init_loop()
        self.assertEqual((result['ci']['status'], result['ci']['path']), ('no_git', None))
        self.assertFalse((self.directory / '.github').exists())

    def test_the_other_presets_write_no_workflow(self):
        self.init_git(self.directory)
        result = json.loads(self.execute('init', '--preset', 'greenfield').stdout)
        self.assertNotIn('ci', result)
        self.assertFalse((self.repo / CI_PATH).exists())


if __name__ == '__main__':
    unittest.main()
