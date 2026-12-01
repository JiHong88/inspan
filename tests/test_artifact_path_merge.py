"""Duplicate Artifact paths after a Git merge: the merge repair and the merge guard.

Two branches each register the same new file. The Artifact IDs differ, so Git merges the two records cleanly
and every Core command then fails on `duplicate artifact path`. These cases reproduce that with real Git
(tests/git_support.py) and recover through `inspan repair`: the Artifact created first (journal createdAt, then
Artifact ID) takes the bindings and units of the others, which the same ChangeSet discards.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import shlex
import unittest
from unittest.mock import patch

from inspan.cli import apply as cli_apply
from inspan.core.apply_engine import ApplyError, apply_changeset, prepare_apply
from inspan.core.artifact_model import merge_artifacts, merge_losses, shared_paths
from inspan.core.artifact_observation import get_artifact_status, record_artifact_observation
from inspan.core.query import ModelQuery
from inspan.core.history import HistoryQuery
from inspan.code.merge_guard import post_merge_lines
from inspan.core.model_repair import check_repairs
from inspan.core.model_store import decode_json
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.repair_proposal import draft_repair_proposal
from inspan.core.repair_restore import RepairTargetError, prepare_restore
from inspan.core.rollback import prepare_rollback
from inspan.core.validate import validate_project
from test_rekey_merge import EARLY, LATE, LATER, MergeCase

FILE = 'src/util.py'
ERROR = f'duplicate artifact path: {FILE}'


def binding(node, relation='implements', status='confirmed', reason='Fixture', **more):
    return {'nodeId': node, 'relation': relation, 'status': status, 'reason': reason, **more}


class PathMergeCase(MergeCase):
    def setUp(self):
        super().setUp()
        self.other = self.create('prop_rule_other', 'Other rule', '2026-11-01T00:00:01Z')
        self.commit('other rule')

    def register_op(self, bindings, path=FILE, units=None, description=None):
        artifact = {'path': path, 'bindings': bindings}
        if units:
            artifact['units'] = units
        if description:
            artifact['description'] = description
        return {'opId': 'op_register', 'action': 'create_artifact', 'tempId': 'tmp:file', 'artifact': artifact}

    def register(self, proposal_id, bindings, at=None, **more):
        _, info = self.propose(proposal_id, self.register_op(bindings, **more), at=at)
        return info['temporaryIds']['tmp:file']

    def register_on(self, name, proposal_id, bindings, at, **more):
        """Branch `name` from main, write the file there, register it and commit; back on main."""
        self.git('checkout', 'main')
        self.git('checkout', '-b', name)
        file = self.app / more.get('path', FILE)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text('def util():\n    return 1\n', encoding='utf-8')
        artifact_id = self.register(proposal_id, bindings, at, **more)
        self.commit(f'register on {name}')
        self.git('checkout', 'main')
        return artifact_id

    def clash(self, at=(EARLY, LATE)):
        """Branch a binds the file to the base Node, branch b to the other Node; merge both."""
        first = self.register_on('a', 'prop_file_alpha', [binding(self.base)], at[0])
        second = self.register_on('b', 'prop_file_beta', [binding(self.other, reason='Other')], at[1])
        self.merge('a', 'b')
        return first, second

    def file(self, artifact_id):
        return f'model/artifacts/{artifact_id}.json'

    def artifact(self, artifact_id):
        return decode_json((self.project / self.file(artifact_id)).read_bytes())

    def run_in_app(self, line, stdin=''):
        """One printed command line, run in the application folder (a human at a terminal)."""
        before = os.getcwd()
        os.chdir(self.app)
        try:
            with patch.object(cli_apply, 'interactive', return_value=True), \
                    patch.object(cli_apply, 'git_user_name', return_value=None), patch('sys.stdin', io.StringIO(stdin)):
                return self.run_cli(*shlex.split(line)[1:])
        finally:
            os.chdir(before)

    def repair(self):
        """Run the one command `inspan repair --check` prints and apply its request; return the prepared request."""
        report = check_repairs(self.project)
        code, _, err = self.run_in_app(report['commands'][0])
        self.assertEqual(code, 0, err)
        prepared = decode_json((self.app / shlex.split(report['commands'][0])[-1]).read_bytes())
        self.apply(prepared)
        return prepared


class MergeFunctionTests(unittest.TestCase):
    def artifact(self, artifact_id, bindings, **more):
        return {'schemaVersion': '0.0.1', 'id': artifact_id, 'revision': 1, 'path': FILE, 'bindings': bindings, **more}

    def test_bindings_are_the_union_and_a_confirmed_one_replaces_a_suggested_one(self):
        kept = self.artifact('a_kept', [binding('n_one', status='suggested', reason='Maybe'), binding('n_two')])
        other = self.artifact('a_other', [binding('n_one', reason='Sure'), binding('n_two', reason='Again'),
                                          binding('n_two', relation='verifies'), binding('n_one', nodePath='/title')])
        merged = merge_artifacts(kept, [other])
        self.assertEqual(merged['bindings'], [binding('n_one', reason='Sure'), binding('n_two'),
                                              binding('n_two', relation='verifies'), binding('n_one', nodePath='/title')])
        self.assertEqual((merged['id'], merged['path'], merged['revision']), ('a_kept', FILE, 1))
        self.assertEqual(kept['bindings'][0]['status'], 'suggested', 'the inputs are not changed')
        # The other reason of a binding both hold is all the merge does not keep.
        self.assertEqual(merge_losses(kept, [other]), {'a_other': ['/bindings/1/reason']})

    def test_units_are_one_per_kind_and_name_and_their_bindings_follow(self):
        kept = self.artifact('a_kept', [binding('n_one', unitId='u_keptparse')],
                             units=[{'id': 'u_keptparse', 'kind': 'symbol', 'name': 'parse', 'locator': 'L1'}])
        other = self.artifact('a_other', [binding('n_two', unitId='u_otherparse'), binding('n_two', unitId='u_dump'),
                                          binding('n_one', unitId='u_otherparse')],
                              units=[{'id': 'u_otherparse', 'kind': 'symbol', 'name': 'parse', 'locator': 'L9'},
                                     {'id': 'u_dump', 'kind': 'symbol', 'name': 'dump'}], description='Helpers')
        merged = merge_artifacts(kept, [other])
        self.assertEqual(merged['units'], [{'id': 'u_keptparse', 'kind': 'symbol', 'name': 'parse', 'locator': 'L1'},
                                           {'id': 'u_dump', 'kind': 'symbol', 'name': 'dump'}])
        self.assertEqual(merged['bindings'], [binding('n_one', unitId='u_keptparse'), binding('n_two', unitId='u_keptparse'),
                                              binding('n_two', unitId='u_dump')])
        self.assertEqual(merged['description'], 'Helpers', 'a field the kept Artifact lacks comes from the other')
        self.assertEqual(merge_losses(kept, [other]), {'a_other': ['/units/0/locator']})

    def test_one_file_part_never_both_follows_and_deviates(self):
        kept = self.artifact('a_kept', [binding('n_rule', 'follows'), binding('n_soft', 'follows', 'suggested')],
                             condition={'state': 'stale', 'reason': 'Old'})
        other = self.artifact('a_other', [binding('n_rule', 'deviates'), binding('n_soft', 'deviates')],
                              condition={'state': 'dead', 'reason': 'Unused'})
        merged = merge_artifacts(kept, [other])
        self.assertEqual(merged['bindings'], [binding('n_rule', 'follows'), binding('n_soft', 'deviates')],
                         'the first stays; a confirmed judgement replaces a suggested one')
        self.assertEqual(merged['condition'], {'state': 'stale', 'reason': 'Old'})
        self.assertEqual(merge_losses(kept, [other]), {'a_other': ['/condition', '/bindings/0']})

    def test_two_different_units_under_one_unit_id_are_not_merged(self):
        kept = self.artifact('a_kept', [], units=[{'id': 'u_same', 'kind': 'symbol', 'name': 'parse'}])
        other = self.artifact('a_other', [], units=[{'id': 'u_same', 'kind': 'symbol', 'name': 'dump'}])
        with self.assertRaisesRegex(ValueError, 'different units by one unit ID u_same'):
            merge_artifacts(kept, [other])

    def test_shared_paths_names_the_holders_of_one_portable_path(self):
        artifacts = [self.artifact('a_one', []), dict(self.artifact('a_two', []), path='src/Util.py'),
                     dict(self.artifact('a_three', []), path='src/other.py')]
        self.assertEqual(shared_paths(artifacts), [('src/Util.py', ['a_one', 'a_two'])])


class PathMergeTests(PathMergeCase):
    def test_a_clean_merge_of_two_registrations_blocks_core_until_the_artifacts_are_merged(self):
        first, second = self.clash()
        self.assertEqual(self.git('status', '--porcelain'), '', 'Git merged both records without a conflict')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [ERROR])
        code, _, err = self.store_cli('open-items')
        error = json.loads(err)['error']
        self.assertEqual((code, error['code']), (2, 'INVALID_MODEL'))
        self.assertIn('inspan repair --check prints the repair of a duplicate Artifact path', error['message'])
        with self.assertRaisesRegex(CompileError, 'duplicate artifact path'):
            compile_proposal(self.proposal('prop_rule_gamma', self.create_op('Rule C')), self.project)

        report = check_repairs(self.project)
        self.assertEqual((report['status'], [item['path'] for item in report['records']]),
                         ('broken', sorted([self.file(first), self.file(second)])))
        records = {item['path']: item for item in report['records']}
        kept, later = records[self.file(first)], records[self.file(second)]
        self.assertEqual({(item['entity'], item['cause'], item['state']) for item in records.values()},
                         {('artifact', 'duplicate_path', 'journaled')})
        self.assertEqual(kept['routes']['merge'], {'available': True, 'path': FILE, 'paths': [self.file(second)]})
        self.assertEqual(later['routes']['discard'], {'available': True, 'keptPaths': [self.file(first)]})
        self.assertFalse(kept['routes']['discard']['available'])
        self.assertTrue(kept['headTransactionId'], 'the kept Artifact was written once: its creation')
        clash = {'path': FILE, 'keptPath': self.file(first), 'discardedPaths': [self.file(second)],
                 'keptTransactionId': kept['headTransactionId']}
        self.assertEqual((kept['pathClash'], later['pathClash']), (clash, clash))
        self.assertNotIn('spell the file differently', kept['hint'])
        for item in (kept, later):  # the hint names the step after the repair command, which prints none
            self.assertIn('(one repair for every holder; a person then applies the file it writes at a terminal with '
                          'inspan apply <that file> --approve; afterwards observe the file again with inspan '
                          'artifact-observation record)', item['hint'])
        (command,) = report['commands']
        arguments = shlex.split(command)
        self.assertEqual(arguments[:-1], ['inspan', 'repair', '--all', '--discard', self.file(second), '--out'])
        prepared_path = Path(arguments[-1])
        self.assertEqual(prepared_path.parent.resolve(), (self.app / 'design').resolve())
        self.assertRegex(prepared_path.name, r'^repair-[0-9a-f]{12}\.prepared\.json$')
        self.assertEqual(kept['commands'][-1], later['commands'][-1], 'each holder names the one merge command')
        self.assertEqual(shlex.split(kept['commands'][-1]),
                         ['inspan', 'repair', self.file(first), '--discard', self.file(second), '--out', arguments[-1]])
        code, out, _ = self.store_cli('repair', '--check')
        self.assertEqual((code, json.loads(out)['commands']), (1, [command]))

        before = self.artifact(first)
        prepared = self.repair()
        self.assert_valid()
        merged = self.artifact(first)
        self.assertEqual(merged, {**before, 'revision': 2,
                                  'bindings': [binding(self.base), binding(self.other, reason='Other')]})
        self.assertFalse((self.project / self.file(second)).exists())
        self.assertEqual([item['id'] for item in ModelQuery(self.project).get_artifacts(path=FILE)], [first])
        operations = prepared['changeSet']['operations']
        self.assertEqual([(op['entity'], op['source'], op['targetId']) for op in operations],
                         [('artifact', 'merge', first), ('artifact', 'discard', second)])
        self.assertNotIn('data', operations[1])
        repairs = {item['path']: item for item in prepared['repairs']}
        self.assertEqual((repairs[self.file(first)]['cause'], repairs[self.file(first)]['mergedPaths']),
                         ('duplicate_path', [self.file(second)]))
        self.assertEqual((repairs[self.file(second)]['recordId'], repairs[self.file(second)]['keptPaths']),
                         (second, [self.file(first)]))
        self.assertEqual(prepared['approvalRequirement']['alwaysExplicit'], ['artifact.repair'])
        self.assertEqual(prepared['approvalRequirement']['riskFlags'], [], 'nothing the Artifacts said is lost')
        self.assertTrue(any(w.startswith(f'Merge {self.file(first)}: ') and
                            f'inspan artifact-observation record {first}' in w for w in prepared['warnings']),
                        prepared['warnings'])
        self.assertFalse(any('not as Core last wrote' in w or 'registers the file as' in w for w in prepared['warnings']),
                         'both files are as Core wrote them and spell the file alike')

        # Core writes work again, and the repair reads like any other ChangeSet.
        self.create('prop_rule_gamma', 'Rule C')
        change_id = prepared['changeSet']['id']
        diff = HistoryQuery(self.project).diff(change_id)
        self.assertEqual([(item['targetId'], item['afterRevision']) for item in diff['files']], [(first, 2), (second, None)])
        with self.assertRaises(ApplyError) as refused:
            prepare_rollback(self.project, change_id, 'Undo the merge')
        self.assertIn('repair', str(refused.exception))
        self.commit('merge the Artifacts')
        self.assertEqual(self.git('status', '--porcelain'), '')

    def test_creation_time_decides_which_artifact_keeps_the_file(self):
        first, second = self.clash(at=(LATE, EARLY))
        self.repair()
        self.assert_valid()
        self.assertFalse((self.project / self.file(first)).exists(), 'branch a registered the file later')
        self.assertEqual(self.artifact(second)['bindings'], [binding(self.other, reason='Other'), binding(self.base)])

    def test_units_and_unit_bindings_move_and_a_shared_binding_is_kept_once(self):
        units = [{'tempId': 'tmp:parse', 'kind': 'symbol', 'name': 'parse'}]
        first = self.register_on('a', 'prop_file_alpha', [binding(self.base, status='suggested', reason='Maybe'),
                                                          binding(self.base, 'verifies', unitId='tmp:parse')],
                                 EARLY, units=units)
        second = self.register_on('b', 'prop_file_beta', [binding(self.base), binding(self.other, unitId='tmp:parse'),
                                                          binding(self.other, unitId='tmp:dump')],
                                  LATE, units=units + [{'tempId': 'tmp:dump', 'kind': 'symbol', 'name': 'dump'}])
        self.merge('a', 'b')
        parse = self.artifact(first)['units'][0]['id']
        dump = self.artifact(second)['units'][1]['id']
        self.assertNotEqual(parse, self.artifact(second)['units'][0]['id'], 'each branch issued its own unit ID')
        self.repair()
        self.assert_valid()
        merged = self.artifact(first)
        self.assertEqual(merged['units'], [{'id': parse, 'kind': 'symbol', 'name': 'parse'},
                                           {'id': dump, 'kind': 'symbol', 'name': 'dump'}])
        self.assertEqual(merged['bindings'], [binding(self.base), binding(self.base, 'verifies', unitId=parse),
                                              binding(self.other, unitId=parse), binding(self.other, unitId=dump)])

    def test_what_the_merge_does_not_keep_is_named_and_needs_the_destructive_review(self):
        first = self.register_on('a', 'prop_file_alpha', [binding(self.base, reason='First')], EARLY, description='Of A')
        second = self.register_on('b', 'prop_file_beta', [binding(self.base, reason='Second')], LATE, description='Of B')
        self.merge('a', 'b')
        prepared = self.repair()
        self.assert_valid()
        merged = self.artifact(first)
        self.assertEqual((merged['description'], merged['bindings']), ('Of A', [binding(self.base, reason='First')]))
        self.assertIn('destructive_change', prepared['approvalRequirement']['riskFlags'])
        self.assertIn(f'Discard {self.file(second)}: the merged {self.file(first)} does not keep its /description, '
                      '/bindings/0/reason; the discarded bytes leave the model and stay only in the journal (inspan diff).',
                      prepared['warnings'])

    def test_artifacts_core_cannot_merge_say_why_and_get_no_command(self):
        units = [{'tempId': 'tmp:parse', 'kind': 'symbol', 'name': 'parse'}]
        first = self.register_on('a', 'prop_file_alpha', [binding(self.base)], EARLY, units=units)
        second = self.register_on('b', 'prop_file_beta', [binding(self.other)], LATE,
                                  units=[{'tempId': 'tmp:dump', 'kind': 'symbol', 'name': 'dump'}])
        self.merge('a', 'b')
        # An edit outside Core gives the later Artifact's other unit the first one's unit ID.
        later = self.artifact(second)
        later['units'][0]['id'] = self.artifact(first)['units'][0]['id']
        (self.project / self.file(second)).write_text(json.dumps(later), encoding='utf-8')
        report = check_repairs(self.project)
        self.assertEqual((report['status'], report['commands']), ('broken', []))
        for item in report['records']:
            self.assertEqual((item['cause'], item['commands'][1:]), ('duplicate_path', []))
            self.assertIn('different units by one unit ID', item['routes']['journal']['reason'])
            self.assertIn('fix the files by hand', item['hint'])
        lines = post_merge_lines(self.app)
        self.assertIn('Core cannot repair them all in one step: see inspan repair --check.', lines)
        # The hook promises no merge Core cannot do.
        self.assertIn('Two branches each registered the same file, and Core cannot merge these Artifacts:', lines)
        self.assertFalse(any('the Artifact created first takes' in line for line in lines), lines)
        with self.assertRaises(RepairTargetError):
            prepare_restore(self.project, [self.file(first)], discards=[self.file(second)])

    def test_three_branches_merge_into_the_first_created_artifact(self):
        first = self.register_on('a', 'prop_file_alpha', [binding(self.base)], EARLY)
        second = self.register_on('b', 'prop_file_beta', [binding(self.other)], LATE)
        third = self.register_on('c', 'prop_file_gamma', [binding(self.base, 'verifies')], LATER)
        self.merge('a', 'b', 'c')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [ERROR])
        prepared = self.repair()
        self.assert_valid()
        self.assertEqual(self.artifact(first)['bindings'],
                         [binding(self.base), binding(self.other), binding(self.base, 'verifies')])
        self.assertEqual(sorted(op['targetId'] for op in prepared['changeSet']['operations'] if op['source'] == 'discard'),
                         sorted([second, third]))

    def test_two_doubly_registered_files_are_merged_by_one_command(self):
        ids = {}
        for name, at in (('a', EARLY), ('b', LATE)):
            self.git('checkout', 'main')
            self.git('checkout', '-b', name)
            for path in (FILE, 'src/more.py'):
                (self.app / path).parent.mkdir(exist_ok=True)
                (self.app / path).write_text('value = 1\n', encoding='utf-8')
                ids[name, path] = self.register(f'prop_{name}_{path[4:8]}', [binding(self.base if name == 'a' else self.other)],
                                                at, path=path)
            self.commit(f'branch {name}')
        self.git('checkout', 'main')
        self.merge('a', 'b')
        self.assertEqual(sorted(validate_project(self.project, quiet=True)[0]),
                         ['duplicate artifact path: src/more.py', ERROR])
        prepared = self.repair()
        self.assert_valid()
        self.assertEqual(sorted(op['targetId'] for op in prepared['changeSet']['operations'] if op['source'] == 'merge'),
                         sorted([ids['a', FILE], ids['a', 'src/more.py']]))
        for path in (FILE, 'src/more.py'):
            self.assertEqual(self.artifact(ids['a', path])['bindings'], [binding(self.base), binding(self.other)])

    def test_a_key_clash_and_a_path_clash_of_one_merge_are_repaired_by_one_command(self):
        for name, at in (('a', EARLY), ('b', LATE)):
            self.git('checkout', 'main')
            self.git('checkout', '-b', name)
            node = self.create(f'prop_rule_{name}', f'Rule {name}', at)
            (self.app / 'src').mkdir(exist_ok=True)
            (self.app / FILE).write_text('def util():\n    return 1\n', encoding='utf-8')
            self.register(f'prop_file_{name}', [binding(node)], at)
            self.commit(f'branch {name}')
        self.git('checkout', 'main')
        self.merge('a', 'b')
        errors = validate_project(self.project, quiet=True)[0]
        self.assertEqual(len(errors), 2, errors)
        self.assertEqual(len(check_repairs(self.project)['commands']), 1)
        prepared = self.repair()
        self.assert_valid()
        self.assertEqual(sorted(op['source'] for op in prepared['changeSet']['operations']), ['discard', 'merge', 'rekey'])
        # Neither repair replaces bytes edited outside Core: the approval prompt says what they are.
        self.assertIn('repairs (3): new keys for Nodes that share a key, and merges of Artifacts that register one file; '
                      'check the diffs and the bindings in the request', cli_apply.describe_request(prepared))

    def test_the_observations_of_a_discarded_artifact_no_longer_count_and_the_kept_file_is_observed_again(self):
        first = self.register_on('a', 'prop_file_alpha', [binding(self.base)], EARLY)
        self.git('checkout', '-b', 'b')
        (self.app / 'src').mkdir(exist_ok=True)
        (self.app / FILE).write_text('def util():\n    return 1\n', encoding='utf-8')
        second = self.register('prop_file_beta', [binding(self.other)], LATE)
        self.assertEqual(record_artifact_observation(self.project, second, outside=None)['status'], 'recorded')
        self.commit('register and observe on b')
        self.git('checkout', 'a')
        self.assertEqual(record_artifact_observation(self.project, first, outside=None)['status'], 'recorded')
        self.commit('observe on a')
        self.git('checkout', 'main')
        self.merge('a', 'b')
        self.repair()
        self.assert_valid()
        self.assertEqual(get_artifact_status(self.project, second)['state'], 'unregistered')
        status = get_artifact_status(self.project, first)
        self.assertEqual((status['state'], status['staleReasons']), ('changed', ['artifact_changed', 'design_context_changed']))
        # open-items names the file and its command; the bytes did not change, so the record states a reason.
        code, out, _ = self.store_cli('open-items', '--format', 'json')
        (item,) = json.loads(out)['categories']['code']['items']
        self.assertEqual((item['path'], item['state']), (FILE, 'changed'))
        self.assertTrue(item['next'].startswith(f'inspan artifact-observation record {first} --reason '), item['next'])
        code, _, err = self.store_cli('artifact-observation', 'record', first)
        self.assertEqual(json.loads(err)['error']['code'], 'DESIGN_CHANGE_UNACKNOWLEDGED')
        code, _, err = self.store_cli('artifact-observation', 'record', first, '--reason', 'Merged two registrations')
        self.assertEqual(code, 0, err)
        self.assertEqual(get_artifact_status(self.project, first)['state'], 'current')


class GuardTests(PathMergeCase):
    def test_the_hook_prints_the_merge_and_its_commands_run_as_printed(self):
        first, second = self.clash()
        before = self.snapshot()
        code, out, _ = self.run_cli('hook', 'git-post-merge', '--project', self.app)
        self.assertEqual((code, self.snapshot()), (0, before))
        lines = out.splitlines()
        self.assertEqual(lines[:2], ['inspan merge guard: the design store has 1 structural error(s) after this merge.',
                                     f'  {ERROR}'])
        self.assertTrue(lines[2].startswith('Two branches each registered the same file; the Artifact created first takes'))
        holders = sorted([f'{self.file(first)} (keeps the file: created first)',
                          f'{self.file(second)} (discarded: its bindings and units move)'],
                         key=lambda text: text.split(' ')[0])
        self.assertIn(f'  {FILE}: ' + ', '.join(holders), lines)
        self.assertNotIn('Run inspan validate and inspan repair --check to see what to fix.', lines)
        repair, apply = (line.strip() for line in lines if line.startswith(('  inspan repair ', '  inspan apply ')))
        self.assertTrue(repair.startswith(f'inspan repair --all --discard {self.file(second)} --out '), repair)
        code, _, err = self.run_in_app(repair)
        self.assertEqual(code, 0, err)
        prepared = shlex.split(repair)[-1]
        self.assertEqual(shlex.split(apply)[:4], ['inspan', 'apply', prepared, '--approve'])
        hash8 = decode_json((self.app / prepared).read_bytes())['requestHash'][:8]
        code, out, err = self.run_in_app(apply, f'Ada\nyes {hash8}\n')
        self.assertEqual((code, json.loads(out)['status']), (0, 'applied'), err)
        self.assert_valid()
        self.assertEqual(post_merge_lines(self.app), [])
        self.assertEqual(self.artifact(first)['bindings'], [binding(self.base), binding(self.other, reason='Other')])

    def test_the_approval_prompt_names_the_merge_and_the_discard(self):
        first, second = self.clash()
        prepared = prepare_restore(self.project, [self.file(first)], discards=[self.file(second)])
        lines = cli_apply.describe_request(prepared)
        self.assertIn('repairs (2): merges Artifacts that register one file; check the bindings in the request', lines)
        self.assertTrue(any(line.startswith(f'  {self.file(first)} MERGE takes the bindings and units of {self.file(second)} ')
                            for line in lines), lines)
        self.assertTrue(any(line.startswith(f'  {self.file(second)} DISCARD artifact {second}: its bindings and units go to '
                                            f'{self.file(first)} ') for line in lines), lines)
        # Both lines show the journal state, as every other repair line does.
        self.assertEqual([line.split(' state=')[1].split(' ')[0] for line in lines if ' MERGE ' in line or ' DISCARD ' in line],
                         ['journaled', 'journaled'])


class RefusalTests(PathMergeCase):
    def setUp(self):
        super().setUp()
        self.first, self.second = self.clash()
        self.kept, self.later = self.file(self.first), self.file(self.second)

    def refused(self, *targets, **options):
        with self.assertRaises(RepairTargetError) as caught:
            prepare_restore(self.project, list(targets), **options)
        return caught.exception

    def test_a_part_of_the_merge_is_refused_with_the_whole_command(self):
        command = f'inspan repair {self.kept} --discard {self.later} --out '
        for options in ({'targets': [self.kept]}, {'targets': [], 'discards': [self.later]}):
            with self.subTest(options=options):
                error = self.refused(*options.pop('targets'), **options)
                (problem,) = error.targets
                self.assertEqual(problem['problem'], 'incomplete_merge')
                self.assertIn(command, str(error))
        error = self.refused(self.later)
        self.assertEqual([p['problem'] for p in error.targets], ['no_journal_route'])
        self.assertIn(f'merge them with {command}', str(error))
        error = self.refused(discards=[self.kept])
        self.assertEqual([p['problem'] for p in error.targets], ['no_discard_route'])
        self.assertIn(f'it registered {FILE} first and keeps it; discard {self.later} instead', str(error))
        error = self.refused(all_records=True)
        self.assertIn(f'repair them all with inspan repair --all --discard {self.later} --out ', str(error))
        self.assertIn('cannot be restored from the journal, rekeyed or merged: ', str(error))
        self.assertEqual(validate_project(self.project, quiet=True)[0], [ERROR], 'nothing was written')

    def test_no_proposal_merges_artifacts_and_the_draft_names_the_command(self):
        with self.assertRaises(RepairTargetError) as caught:
            draft_repair_proposal(self.project, all_records=True)
        self.assertIn(f'no Proposal merges Artifacts: run inspan repair {self.kept} --discard {self.later} --out ',
                      str(caught.exception))

    def change(self, mutate):
        """The prepared merge's ChangeSet, changed by `mutate` and given a new ID."""
        prepared = prepare_restore(self.project, [self.kept], discards=[self.later])
        change = deepcopy(prepared['changeSet'])
        change['id'] = 'chg_' + 'f' * 32
        mutate(change)
        return change

    def expect(self, code, mutate, text):
        with self.assertRaises(ApplyError) as caught:
            prepare_apply(self.project, self.change(mutate))
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertIn(text, str(caught.exception))

    def test_apply_rebuilds_the_merge_and_refuses_another_one(self):
        def tamper(change):
            change['operations'][0]['data']['bindings'].pop()

        def swap(change):
            merge, discard = change['operations']
            merge.update(targetId=self.second, path=self.later, beforeFileHash=discard['beforeFileHash'],
                         replacesTransactionId=discard['replacesTransactionId'],
                         data=dict(merge['data'], id=self.second))
            discard.update(targetId=self.first, path=self.kept, beforeFileHash=merge['beforeFileHash'])

        self.expect('INVALID_OPERATION', tamper, 'changes nothing else; prepare it again')
        self.expect('INVALID_MODEL', lambda change: change['operations'].pop(), ERROR)
        self.expect('INVALID_MODEL', lambda change: change['operations'].pop(0), ERROR)
        self.expect('INVALID_OPERATION', swap, 'merge repair is not available')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [ERROR])

    def test_a_merge_is_approved_by_a_human_at_a_terminal_only(self):
        prepared = prepare_restore(self.project, [self.kept], discards=[self.later])
        with self.assertRaises(ApplyError) as caught:
            apply_changeset(self.project, prepared, dict(self.approval(prepared), approvedVia='non_interactive'))
        self.assertEqual(validate_project(self.project, quiet=True)[0], [ERROR], str(caught.exception))

    def test_a_valid_artifact_file_is_no_repair_target(self):
        self.repair()
        result = prepare_restore(self.project, [self.kept])
        self.assertEqual((result['kind'], result['status']), ('repair_restore', 'ok'))


class OutsideEditTests(PathMergeCase):
    """Holders Core did not write last, a broken holder, and paths that differ only in letter case."""

    def write(self, artifact_id, value):
        (self.project / self.file(artifact_id)).write_text(json.dumps(value), encoding='utf-8')

    def merge_request(self):
        report = check_repairs(self.project)
        return report, prepare_restore(self.project, all_records=True,
                                       discards=[p for item in report['records'][:1] for p in item['pathClash']['discardedPaths']])

    def test_an_artifact_file_without_a_journaled_creation_is_not_called_created_first(self):
        self.git('checkout', '-b', 'a')
        (self.app / 'src').mkdir()
        (self.app / FILE).write_text('def util():\n    return 1\n', encoding='utf-8')
        journaled = self.register('prop_file_alpha', [binding(self.base)], EARLY)
        copied = 'a_' + '0' * 31 + '1'  # a hand-made file: no journaled write, so it sorts first
        self.write(copied, dict(self.artifact(journaled), id=copied, bindings=[binding(self.other)]))
        report, prepared = self.merge_request()
        records = {item['path']: item for item in report['records']}
        kept, later = records[self.file(copied)], records[self.file(journaled)]
        self.assertEqual((kept['state'], kept['routes']['merge']['available'], kept['pathClash']['keptTransactionId']),
                         ('unrecorded', True, None))
        self.assertIn('this Artifact has no journaled creation, so it counts as the first and takes', kept['hint'])
        self.assertIn(f'{self.file(copied)} has no journaled creation, so it counts as the first to register {FILE}, and '
                      'takes the bindings and units of this Artifact, which is discarded', later['hint'])
        self.assertNotIn('first-created', kept['hint'] + later['hint'])
        lines = post_merge_lines(self.app)
        self.assertIn(f'  {FILE}: {self.file(copied)} (keeps the file: no journaled creation, so it counts as the first), '
                      f'{self.file(journaled)} (discarded: its bindings and units move)', lines)
        self.assertIn(f'Merge {self.file(copied)}: {self.file(copied)} (unrecorded) is not as Core last wrote; the merge '
                      'takes each file as it is now, edits made outside Core included. Compare them before approving '
                      '(inspan repair --check explains each state).', prepared['warnings'])
        shown = [line for line in cli_apply.describe_request(prepared) if ' MERGE ' in line or ' DISCARD ' in line]
        self.assertEqual([line.split(' state=')[1].split(' ')[0] for line in shown], ['unrecorded', 'journaled'])
        self.apply(prepared)
        self.assert_valid()

    def test_an_edit_made_outside_core_is_merged_as_it_is_and_the_approver_is_told(self):
        first, second = self.clash()
        self.write(first, dict(self.artifact(first), description='hand note'))
        self.write(second, dict(self.artifact(second), bindings=[binding(self.other, 'verifies')]))
        _, prepared = self.merge_request()
        self.assertIn(f'Merge {self.file(first)}: {", ".join(sorted(f"{self.file(i)} (edited)" for i in (first, second)))} '
                      'are not as Core last wrote; the merge takes each file as it is now, edits made outside Core '
                      'included. Compare them before approving (inspan repair --check explains each state).',
                      prepared['warnings'])
        shown = [line for line in cli_apply.describe_request(prepared) if ' MERGE ' in line or ' DISCARD ' in line]
        self.assertEqual([line.split(' state=')[1].split(' ')[0] for line in shown], ['edited', 'edited'])
        self.apply(prepared)
        self.assert_valid()
        merged = self.artifact(first)
        self.assertEqual((merged['description'], merged['bindings']),
                         ('hand note', [binding(self.base), binding(self.other, 'verifies')]))

    def test_a_broken_holder_is_fixed_by_hand_before_the_merge(self):
        first, second = self.clash()
        good = (self.project / self.file(second)).read_bytes()
        self.write(second, dict(self.artifact(second), bogus=True))
        # The broken file is not read as an Artifact, so the check sees one record to restore, not the clash.
        report = check_repairs(self.project)
        self.assertEqual([(item['path'], item['cause']) for item in report['records']], [(self.file(second), 'schema')])
        with self.assertRaises(ApplyError) as caught:
            prepare_restore(self.project, all_records=True)
        self.assertEqual(caught.exception.code, 'INVALID_MODEL')
        message = str(caught.exception)
        self.assertIn(ERROR, message)
        self.assertIn('inspan repair --check prints the merge that clears it. If it prints the restore of one of those '
                      'Artifact files instead, make that file valid by hand first, for example from version control',
                      message)
        self.assertNotIn('to list every broken record', message, 'that check printed this very command')
        (self.project / self.file(second)).write_bytes(good)  # as `git checkout -- <file>` does
        self.repair()
        self.assert_valid()
        self.assertEqual(self.artifact(first)['bindings'], [binding(self.base), binding(self.other, reason='Other')])

    def test_paths_that_differ_in_letter_case_are_merged_with_a_warning(self):
        other = 'src/Util.py'
        first = self.register_on('a', 'prop_file_alpha', [binding(self.base)], EARLY)
        second = self.register_on('b', 'prop_file_beta', [binding(self.other)], LATE, path=other)
        self.merge('a', 'b')
        self.assertEqual(validate_project(self.project, quiet=True)[0], [f'duplicate artifact path: {other}'])
        report, prepared = self.merge_request()
        for item in report['records']:
            self.assertIn(f'the Artifacts spell the file differently ({FILE}, {other}) and the merged one keeps {FILE}: '
                          'check that they are one file before approving', item['hint'])
        self.assertIn(f'Discard {self.file(second)}: it registers the file as {other}, the merged {self.file(first)} as '
                      f'{FILE}. Check that they are one file before approving: afterwards only {FILE} is registered.',
                      prepared['warnings'])
        self.apply(prepared)
        self.assert_valid()
        self.assertEqual(self.artifact(first)['path'], FILE)


class PlainStoreTests(MergeCase):
    def test_a_store_without_a_doubled_artifact_path_names_no_merge(self):
        """The `--all` refusal reads as it did before the merge repair existed."""
        (self.project / 'model/nodes/n_handmade.json').write_text('{not json', encoding='utf-8')
        with self.assertRaises(RepairTargetError) as caught:
            prepare_restore(self.project, all_records=True)
        self.assertIn('but 1 cannot be restored from the journal or rekeyed: model/nodes/n_handmade.json', str(caught.exception))
        self.assertNotIn('merged', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
