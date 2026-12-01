"""implementation-check: the in-flow handoff condition that code links follow a design change."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import shlex
import subprocess
import tempfile

from fs_support import symlink_or_skip
from test_artifact_model import binding, create_op
from test_artifact_units import scoped, unit
from test_cli import CLI
from test_drift import DriftCase
from test_impact_review import assessment
from inspan.report import design_overview
from inspan.gui import focus as gui_focus
from inspan.core.apply_engine import prepare_apply
from inspan.core.artifact_observation import (AUTHORED_BINDING_REASON, get_artifact_status, observation_records,
                                         observe_change_set, record_artifact_observation)
from inspan.core.query import ModelQuery
from inspan.code.drift import drift_report, proposal_draft
from inspan.code.git_read import GitError
from inspan.core.impact_review import prepare_impact_review, record_impact_review
from inspan.core.apply_engine import check_model
from inspan.code.implementation_check import (DEFAULT_LAYERS, NO_BUILT_CODE, OWING_SHOWN, RULES, binding_draft_arg,
                                         binding_draft_path, binding_loop, code_debts, completed_changes, draft_change,
                                         implementation_check, linkable_file, node_coverage, node_verification,
                                         open_choice, owing_text)
from inspan.core.model_store import decode_json, encode_json, project_access, read_snapshot, transaction_index
from inspan.report.open_items import open_items
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.rollback import prepare_rollback
from inspan.code.test_runs import record_test_run
from inspan.core.validate_proposal import validate_proposal


def verification(project, node_id):
    with project_access(project, mode='read') as root:
        return node_verification(root, check_model(read_snapshot(root))[0], node_id)


def rules(report):
    return sorted((item['kind'], item.get('path') or item.get('key')) for item in report['items'])


def offered(project, *node_ids):
    """The candidate Nodes of a binding draft as `candidates` lists them, read from the model as it is now."""
    nodes = [ModelQuery(project).get_node(node_id) for node_id in node_ids]
    return [{'nodeId': node['id'], 'key': node['key'], 'layer': node['layer'], 'title': node['title'],
             'summary': node.get('summary')} for node in nodes]


class ImplementationCheckTests(DriftCase):
    def setUp(self):
        super().setUp()
        self.app_file('src/feature.py', b'def add(): ...\n')
        self.app_file('tests/test_feature.py', b'def test_add(): ...\n')
        self.code, _, _ = self.register([binding('n_feat_012')], path='src/feature.py', suffix='code')
        self.tests, _, _ = self.register([binding('n_feat_012', relation='verifies')],
                                         path='tests/test_feature.py', suffix='tests')

    def change(self, node_id, suffix):
        node = ModelQuery(self.project).get_node(node_id)
        op = {'opId': 'op_change', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'design change',
              'nodeId': node_id, 'expectedRevision': node['revision'],
              'changes': [{'op': 'replace', 'path': '/title', 'value': f"{node['title']} ({suffix})"}]}
        change, _, _ = self.commit_ops([op], suffix)
        return change['id']

    def observe(self, *artifact_ids):
        for aid in artifact_ids:
            record_artifact_observation(self.project, aid, outside=None)

    def run_report(self, chg, exit_code=0, passed=1, failed=0, finished='2026-10-27T10:00:05.123Z'):
        return {'changeSetId': chg, 'nodeIds': ['n_feat_012'], 'artifactIds': [self.tests],
                'command': {'argv': ['pytest', 'tests/test_feature.py'], 'cwd': '.'},
                'startedAt': '2026-10-27T10:00:00Z', 'finishedAt': finished,
                'exitCode': exit_code, 'summary': {'passed': passed, 'failed': failed, 'skipped': 0}}

    def record_run(self, chg, **kwargs):
        return record_test_run(self.project, self.run_report(chg, **kwargs))['record']

    def git_base(self):
        self.init_git()
        return self.git_commit()

    def test_complete_when_code_and_test_code_are_registered_and_observed(self):
        base = self.git_base()
        chg = self.change('n_feat_012', 'complete')
        self.app_file('src/feature.py', b'def add(): implemented\n')
        self.app_file('tests/test_feature.py', b'def test_add(): asserts behaviour\n')
        self.app_file('design/feature.proposal.json', b'{}\n')
        self.observe(self.code, self.tests)
        self.assertEqual([i['kind'] for i in implementation_check(self.project, chg, base=base)['items']], ['no_test_run'])
        run = self.record_run(chg)
        report = implementation_check(self.project, chg, base=base)
        self.assertEqual((report['status'], report['items']), ('complete', []), report['items'])
        self.assertEqual(report['nodes'][0]['testRuns'], [run['id']])
        self.assertEqual(report['scope']['changedFiles'], ['src/feature.py', 'tests/test_feature.py'])
        self.assertIn('design/feature.proposal.json', report['scope']['ignoredFiles'])
        self.assertFalse(any(p.startswith('.inspan') for p in report['scope']['changedFiles']))
        node, = report['nodes']
        self.assertEqual((node['implementedBy'], node['verifiedBy']), (['src/feature.py'], ['tests/test_feature.py']))
        self.assertEqual(report['testRuns'], {'status': 'checked', 'records': 1, 'attestation': 'session_reported'})

    def test_declared_unit_missing_from_a_changed_file_is_a_warning(self):
        chg = self.change('n_feat_012', 'units')
        self.app_file('src/limits.py', b'LIMIT = 120\n')
        lid, _, _ = self.create_units([unit('tmp:limit', 'LIMIT', kind='symbol')],
                                      [scoped('tmp:limit', node='n_feat_012')], suffix='limits', path='src/limits.py')
        self.app_file('src/limits.py', b'MAX_TITLE = 160\n')
        self.observe(lid)
        report = implementation_check(self.project, chg, changed_files=['src/limits.py'])
        warning, = [i for i in report['items'] if i['kind'] == 'missing_unit']
        self.assertEqual((warning['severity'], warning['path'], warning['unit']['name']), ('warning', 'src/limits.py', 'LIMIT'))
        self.assertEqual((report['units']['status'], report['units']['scope'], report['units']['missing']),
                         ('checked', 'changed_files', 1))
        self.assertEqual(report['units']['files'][0]['units'][0]['state'], 'missing')
        self.assertEqual(report['status'], 'complete', 'a missing unit is a warning, not a handoff error')
        self.app_file('src/limits.py', b'LIMIT = 160\n')
        self.observe(lid)
        self.assertFalse([i for i in implementation_check(self.project, chg, changed_files=['src/limits.py'])['items']
                          if i['kind'] == 'missing_unit'])

    def test_a_test_unit_gone_from_a_changed_verifies_bound_file_is_an_error(self):
        """Tests shrank: a declared test unit of a changed file that a confirmed verifies binding covers is no longer
        in its text. That is test_unit_missing, an error of the ChangeSet (open-items `implementation` lists it as the
        ChangeSet's own), where the same in any other file stays the missing_unit warning."""
        chg = self.change('n_feat_012', 'shrank')
        self.app_file('tests/test_limits.py', b'def test_limit(): ...\ndef test_other(): ...\n')
        tid, _, _ = self.create_units([unit('tmp:limit', 'test_limit', kind='test')],
                                      [binding('n_feat_012', relation='verifies')], suffix='limit-tests',
                                      path='tests/test_limits.py')
        self.app_file('tests/test_limits.py', b'def test_other(): ...\n')
        self.observe(tid)
        report = implementation_check(self.project, chg, changed_files=['tests/test_limits.py'])
        error, = [i for i in report['items'] if i['kind'] == 'test_unit_missing']
        self.assertEqual((error['severity'], error['path'], error['unit']), ('error', 'tests/test_limits.py',
                                                                              {'kind': 'test', 'name': 'test_limit'}))
        self.assertEqual(error['message'], RULES['test_unit_missing'][1])
        self.assertFalse([i for i in report['items'] if i['kind'] == 'missing_unit'])
        self.assertEqual(report['status'], 'incomplete')
        found = open_items(self.project, changed_files=['tests/test_limits.py'])['categories']['implementation']
        own, = [item for item in found['items'] if item.get('changeSetId') == chg and 'kind' not in item]
        self.assertEqual(own['errorKinds'].get('test_unit_missing'), 1)
        config = ModelQuery(self.project).config
        self.commit_ops([{'opId': 'op_lite', 'action': 'update_config', 'expectedRevision': config['revision'],
                          'basis': 'user_explicit', 'reason': 'Lite findings',
                          'changes': [{'op': 'add', 'path': '/implementation',
                                       'value': {**config.get('implementation', {}), 'findings': 'warn'}}]}], 'lite')
        lite = implementation_check(self.project, chg, changed_files=['tests/test_limits.py'])
        warned, = [i for i in lite['items'] if i['kind'] == 'test_unit_missing']
        self.assertEqual((warned['severity'], warned['ruleSeverity']), ('warning', 'error'))

    def test_a_test_only_renamed_since_the_base_names_its_new_name(self):
        """A declared test unit gone from its file whose test is still there under a new name carries `renamedTo`
        (the test unit rename finish records) with why: the same body, the same position (between the same
        neighbours) with a body still alike, or the one similar body in the file. Several possible new tests leave
        the test_unit_missing error, whose message names them; none leaves the rule's own message."""
        limits = 'def {}():\n    assert limit() == {}\n\ndef test_other():\n    assert other()\n'
        self.app_file('tests/test_limits.py', limits.format('test_limit', 120).encode())
        self.create_units([unit('tmp:limit', 'test_limit', kind='test')], [binding('n_feat_012', relation='verifies')],
                          suffix='limit-tests', path='tests/test_limits.py')
        base = self.git_base()
        chg = self.change('n_feat_012', 'renamed')

        def missing():
            report = implementation_check(self.project, chg, base=base)
            error, = [i for i in report['items'] if i['kind'] == 'test_unit_missing']
            self.assertEqual((error['severity'], error['unit']['name']), ('error', 'test_limit'))
            self.assertNotIn('tests shrank', error['message'])
            return error

        self.app_file('tests/test_limits.py', limits.format('test_limit_is_120', 120).encode())
        found = missing()
        self.assertEqual(found['renamedTo'], {'name': 'test_limit_is_120', 'line': 1, 'why': 'same_body'})
        self.assertIn("'test_limit_is_120' (line 1) takes its place (same test body)", found['message'])
        # The body changed too: the same position between the same neighbours (here only test_other after it).
        self.app_file('tests/test_limits.py', limits.format('test_limit_is_160', 160).encode())
        found = missing()
        # Loop-12 round 6: each such stop was followed by a `git diff` call; the rename carries the body change.
        self.assertEqual(found['renamedTo'], {'name': 'test_limit_is_160', 'line': 1, 'why': 'same_position',
                                              'similarity': 0.9, 'bodyDiff': ['(): assert limit() == [-120-] {+160+}']})
        self.assertIn('(same position, body changed, similarity 0.90)', found['message'])
        # Moved after its neighbour: no longer the same position, but the one similar body in the file.
        self.app_file('tests/test_limits.py', b'def test_other():\n    assert other()\n\n'
                                              b'def test_limit_is_160():\n    assert limit() == 160\n')
        self.assertEqual(missing()['renamedTo'], {'name': 'test_limit_is_160', 'line': 4, 'why': 'similar_body',
                                                  'similarity': 0.9,
                                                  'bodyDiff': ['(): assert limit() == [-120-] {+160+}']})
        # Two new tests that could be it: no rename, and the message names both.
        self.app_file('tests/test_limits.py', (limits.format('test_limit_a', 120)
                                               + 'def test_limit_b():\n    assert limit() == 120\n').encode())
        found = missing()
        self.assertNotIn('renamedTo', found)
        self.assertEqual(found['renameCandidates'], [{'name': 'test_limit_a', 'line': 1},
                                                     {'name': 'test_limit_b', 'line': 6}])
        self.assertIn("one of: 'test_limit_a' (line 1), 'test_limit_b' (line 6)", found['message'])
        # A new test at its place with a body nothing like it: not renamed, but named as the candidate.
        self.app_file('tests/test_limits.py', limits.replace('assert limit() == {}', 'self.check_every_value({})')
                      .format('test_values', '[1, 2, 3]').encode())
        found = missing()
        self.assertNotIn('renamedTo', found)
        self.assertEqual(found['renameCandidates'], [{'name': 'test_values', 'line': 1}])
        # The test is gone and nothing new is there: the rule's message.
        self.app_file('tests/test_limits.py', b'def test_other():\n    assert other()\n')
        found = missing()
        self.assertEqual(found['message'], RULES['test_unit_missing'][1])
        self.assertNotIn('renameCandidates', found)
        # A file moved with git mv is read at its old path in the base.
        self.git('mv', 'tests/test_limits.py', 'tests/test_limit_rules.py')
        self.app_file('tests/test_limit_rules.py', limits.format('test_limit_is_120', 120).encode())
        self.git('add', 'tests/test_limit_rules.py')
        with project_access(self.project, mode='read') as root:
            from inspan.code.implementation_check import _base_reader
            read = _base_reader(root, {'source': 'git', 'base': base})
            self.assertEqual(read('tests/test_limit_rules.py'),
                             ('tests/test_limits.py', limits.format('test_limit', 120).encode()))
            self.assertIsNone(read('tests/nowhere.py'))

    def test_renames_with_changed_bodies_pair_by_position_in_a_javascript_file(self):
        """Several tests of one file renamed while their bodies grew (a method list that gains a name, as in the
        round-3 runs): each pairs with the new test at its place between the same surviving neighbours, in order
        when neighbouring tests were both renamed. A rename across a renamed describe pairs the same way."""
        from inspan.code.source_scan import scan_source
        from inspan.code.unit_scan import _with_bodies, renamed_test_units

        def cases(text):
            data = text.encode()
            return _with_bodies('t.test.mjs', data, scan_source('t.test.mjs', data))

        before = ("describe('store', () => {\n"
                  "  test('offers add and list', () => { deepEqual(keys(store), ['add', 'list']); });\n"
                  "  test('add saves', () => { equal(add('a').title, 'a'); });\n"
                  "  test('save fails for add and list', () => { throws(() => add('x'), /SAVE/); });\n"
                  "  test('status set', () => { equal(setStatus(1, 'done').status, 'done'); });\n"
                  "});\n")
        now = ("describe('store', () => {\n"
               "  test('offers add, list and tags', () => { deepEqual(keys(store), ['add', 'list', 'tags']); });\n"
               "  test('add saves', () => { equal(add('a').title, 'a'); });\n"
               "  test('save fails for add, list and tags', () => { throws(() => add('x'), /SAVE/); "
               "throws(() => tags(1, []), /SAVE/); });\n"
               "  test('status is set', () => { equal(setStatus(1, 'done').status, 'done'); });\n"
               "  test('tags are kept', () => { deepEqual(add('b', { tags: ['x'] }).tags, ['x']); });\n"
               "});\n")
        names = ['store > offers add and list', 'store > save fails for add and list', 'store > status set']
        units = [{'id': f'u_{i}', 'kind': 'test', 'name': name} for i, name in enumerate(names)]
        presence = [{'unitId': u['id'], 'kind': 'test', 'name': u['name'], 'state': 'missing'} for u in units]
        found, possible = renamed_test_units(units, presence, cases(now), cases(before))
        self.assertEqual({unit_id: (item['name'], item['why'], 'similarity' in item) for unit_id, item in found.items()},
                         {'u_0': ('store > offers add, list and tags', 'same_position', True),
                          'u_1': ('store > save fails for add, list and tags', 'same_position', True),
                          'u_2': ('store > status is set', 'same_body', False)})
        self.assertEqual(possible, {})
        # Both neighbours renamed: the two gone tests pair in order with the two new ones between the same anchors.
        adjacent = now.replace("  test('add saves', () => { equal(add('a').title, 'a'); });",
                               "  test('add stores it', () => { equal(add('a').title, 'a'); equal(list().length, 1); });")
        units.append({'id': 'u_3', 'kind': 'test', 'name': 'store > add saves'})
        presence.append({'unitId': 'u_3', 'kind': 'test', 'name': 'store > add saves', 'state': 'missing'})
        found, possible = renamed_test_units(units, presence, cases(adjacent), cases(before))
        self.assertEqual({unit_id: (item['name'], item['why']) for unit_id, item in found.items()},
                         {'u_0': ('store > offers add, list and tags', 'same_position'),
                          'u_1': ('store > save fails for add, list and tags', 'same_position'),
                          'u_2': ('store > status is set', 'same_body')})
        # 'add saves' -> 'add stores it' shares only a word most titles hold, and its body changed: a deleted test
        # and a new one in its place look the same, so it is a candidate, never an automatic rename.
        self.assertEqual(possible, {'u_3': [{'name': 'store > add stores it', 'line': 3},
                                            {'name': 'store > tags are kept', 'line': 6}]})
        # A renamed describe renames every test in it: each keeps its place.
        moved = before.replace("describe('store'", "describe('the store'")
        found, _ = renamed_test_units(units, presence, cases(moved), cases(before))
        self.assertEqual(sorted((u, item['name'], item['why']) for u, item in found.items())[:2],
                         [('u_0', 'the store > offers add and list', 'same_body'),
                          ('u_1', 'the store > save fails for add and list', 'same_body')])

    def test_a_deleted_test_is_not_renamed_to_an_unrelated_or_another_tests_new_test(self):
        """Test bodies of one file share boilerplate: a deleted test is not taken as renamed to an unrelated new test
        in its place (no shared title word), nor to the exact-body rename of another, undeclared test."""
        from inspan.code.source_scan import scan_source
        from inspan.code.unit_scan import _with_bodies, renamed_test_units

        def cases(text):
            return _with_bodies('t.py', text.encode(), scan_source('t.py', text.encode()))

        def missing(names, gone):
            units = [{'id': f'u_{i}', 'kind': 'test', 'name': name} for i, name in enumerate(names)]
            return units, [{'unitId': u['id'], 'kind': 'test', 'name': u['name'],
                            'state': 'missing' if u['name'] in gone else 'found'} for u in units]

        def case(name, *lines):
            return f"    def {name}(self):\n" + ''.join(f"        {line}\n" for line in lines) + "\n"

        head = "import unittest\nclass T(unittest.TestCase):\n"
        ok = case('test_login_ok', "user = make_user('a')", "self.assertTrue(login(user, 'pw'))")
        logout = case('test_logout', "user = make_user('a')", "logout(user)", "self.assertIsNone(user.session)")
        bad = case('test_login_rejects_bad_password', "user = make_user('a')", "self.assertFalse(login(user, 'bad'))")
        before = head + ok + bad + logout
        units, presence = missing(['test_login_ok', 'test_login_rejects_bad_password', 'test_logout'],
                                  {'test_login_rejects_bad_password'})
        profile = case('test_profile_name', "user = make_user('b')", "self.assertEqual(user.name, 'b')")
        found, possible = renamed_test_units(units, presence, cases(head + ok + profile + logout), cases(before))
        self.assertEqual(found, {})
        self.assertEqual(possible, {'u_1': [{'name': 'test_profile_name', 'line': 7}]})
        # A real rename keeps an uncommon title word (password) beside the changed body.
        wrong = case('test_login_refuses_wrong_password', "user = make_user('a')",
                     "self.assertFalse(login(user, 'wrong'))", "self.assertEqual(user.failures, 1)")
        found, _ = renamed_test_units(units, presence, cases(head + ok + wrong + logout), cases(before))
        self.assertEqual({u: (item['name'], item['why']) for u, item in found.items()},
                         {'u_1': ('test_login_refuses_wrong_password', 'same_position')})
        # test_total_kept (declared by no unit) renamed with the same body is that test's rename, never the removed
        # test's, though the two titles share a word and the bodies are alike.
        tests = {name: case(name, f"self.assertEqual(total([{n}, 2, 3]), {n + 5})", "self.assertTrue(ready())")
                 for n, name in enumerate(['test_a', 'test_total_removed', 'test_b', 'test_c', 'test_total_kept',
                                           'test_d'])}
        renamed = tests['test_total_kept'].replace('test_total_kept', 'test_total_kept_renamed')
        before = head + ''.join(tests.values())
        now = head + ''.join(text for name, text in tests.items() if name not in ('test_total_removed', 'test_total_kept'))
        now = now.replace(tests['test_d'], renamed + tests['test_d'])
        units, presence = missing([n for n in tests if n != 'test_total_kept'], {'test_total_removed'})
        found, _ = renamed_test_units(units, presence, cases(now), cases(before))
        self.assertEqual(found, {})

    def test_several_renames_in_one_file_pair_by_title_in_any_script(self):
        """Round 4: one ticket renamed several Korean-titled tests of one file and changed their bodies. Title words
        of Hangul (or any script beyond ASCII) count, compared by their first STEM letters, and the stretch is aligned
        only over pairs whose titles share such a word: each gone test pairs with the new test its title continues,
        never with another's whose body is more alike, and a deleted test stays unpaired."""
        from inspan.code.source_scan import scan_source
        from inspan.code.unit_scan import _same_word, _with_bodies, renamed_test_units

        def cases(text):
            data = text.encode()
            return _with_bodies('t.test.mjs', data, scan_source('t.test.mjs', data))

        def case(title, body):
            return f"  test('{title}', () => {{ {body} }});\n"

        keep = case('기본은 []이다', "deepEqual(add('a').tags, []);")
        tail = case('5개까지 허용', "deepEqual(add('a', { tags: ['a', 'b', 'c', 'd', 'e'] }).tags.length, 5);")
        trim = case('앞뒤 공백을 지우고 소문자로 정규화한다', "deepEqual(add('a', { tags: [' Work ', 'HOME'] }).tags, ['work', 'home']);")
        dedupe = case('정규화 후 겹치면 처음 것 하나만, 순서는 입력 순서',
                      "deepEqual(add('a', { tags: ['b', ' Work ', 'a', 'work'] }).tags, ['b', 'work', 'a']);")
        before = "describe('태그', () => {\n" + keep + trim + dedupe + tail + "});\n"
        now = ("describe('태그', () => {\n" + keep
               + case('앞뒤 공백만 지우고 입력한 대소문자 그대로 저장한다',
                      "const s = memory(); deepEqual(add('a', { tags: [' iOS ', 'API'] }).tags, ['iOS', 'API']); "
                      "deepEqual(JSON.parse(s.raw()).items[0].tags, ['iOS', 'API']);")
               + case('정규화 후 완전히 같으면 처음 것 하나만, 순서는 입력 순서',
                      "deepEqual(add('a', { tags: ['b', ' Work ', 'a', 'Work'] }).tags, ['b', 'Work', 'a']);")
               + case('대소문자가 다르면 다른 태그다', "deepEqual(add('a', { tags: ['Work', 'work'] }).tags, ['Work', 'work']);")
               + tail + "});\n")
        names = ['태그 > 앞뒤 공백을 지우고 소문자로 정규화한다', '태그 > 정규화 후 겹치면 처음 것 하나만, 순서는 입력 순서']
        units = [{'id': f'u_{i}', 'kind': 'test', 'name': name} for i, name in enumerate(names)]
        presence = [{'unitId': u['id'], 'kind': 'test', 'name': u['name'], 'state': 'missing'} for u in units]
        found, possible = renamed_test_units(units, presence, cases(now), cases(before))
        self.assertEqual({unit_id: (item['name'], item['why']) for unit_id, item in found.items()},
                         {'u_0': ('태그 > 앞뒤 공백만 지우고 입력한 대소문자 그대로 저장한다', 'same_position'),
                          'u_1': ('태그 > 정규화 후 완전히 같으면 처음 것 하나만, 순서는 입력 순서', 'same_position')})
        self.assertEqual(possible, {})
        self.assertTrue(_same_word('정규화한다', '정규화'))
        self.assertFalse(_same_word('다르면', '다른'))
        # A deleted Korean-titled test with no title word in common with the new test in its place stays unpaired.
        gone = before.replace(dedupe, '')
        replaced = gone.replace(trim, case('대소문자가 다르면 다른 태그다',
                                           "deepEqual(add('a', { tags: [' Work ', 'HOME'] }).tags, ['Work', 'HOME']);"))
        found, possible = renamed_test_units(units[:1], presence[:1], cases(replaced), cases(gone))
        self.assertEqual(found, {})
        self.assertEqual(possible, {'u_0': [{'name': '태그 > 대소문자가 다르면 다른 태그다', 'line': 3}]})

    def test_renamed_test_units_stays_fast_on_long_test_bodies(self):
        """difflib's ratio is roughly cubic on long repetitive bodies: long bodies are compared by token counts and
        one call computes at most RATIO_LIMIT ratios."""
        import time
        from inspan.code.source_scan import scan_source
        from inspan.code.unit_scan import _with_bodies, renamed_test_units

        def text(names, tweak=''):
            body = ''.join(f"        self.assertEqual(compute(x, {j % 7}), expected_{j % 5}){tweak if j == 3 else ''}\n"
                           for j in range(150))
            return ("import unittest\nclass T(unittest.TestCase):\n"
                    + ''.join(f"    def {name}(self):\n{body}\n" for name in names)).encode()

        old = [f"test_{chr(97 + k) * 3}_works" for k in range(25)]
        units = [{'id': f'u_{k}', 'kind': 'test', 'name': name} for k, name in enumerate(old)]
        presence = [{'unitId': u['id'], 'kind': 'test', 'name': u['name'], 'state': 'missing'} for u in units]
        before, now = text(old), text([name.replace('_works', '_still_runs') for name in old], ' + 1')
        started = time.monotonic()
        found, _ = renamed_test_units(units, presence, _with_bodies('t.py', now, scan_source('t.py', now)),
                                      _with_bodies('t.py', before, scan_source('t.py', before)))
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(found['u_0']['name'], 'test_aaa_still_runs')
        self.assertEqual(len(found), 25)

    def test_failing_or_stale_latest_runs_are_warnings(self):
        base = self.git_base()
        chg = self.change('n_feat_012', 'runs')
        self.app_file('src/feature.py', b'def add(): implemented\n')
        self.app_file('tests/test_feature.py', b'def test_add(): asserts\n')
        self.observe(self.code, self.tests)
        self.record_run(chg, exit_code=1, passed=0, failed=1)
        kinds = lambda: [i['kind'] for i in implementation_check(self.project, chg, base=base)['items']]
        self.assertEqual(kinds(), ['failing_test_run'])
        self.record_run(chg, finished='2026-10-27T10:05:00Z')  # a later passing run is the latest
        self.assertEqual(kinds(), [])
        self.app_file('tests/test_feature.py', b'def test_add(): edited after the run\n')
        self.observe(self.tests)
        self.assertEqual(kinds(), ['stale_test_run'])

    def test_unregistered_and_unobserved_changed_files_are_errors(self):
        base = self.git_base()
        chg = self.change('n_feat_012', 'gaps')
        self.app_file('src/feature.py', b'def add(): implemented\n')
        self.app_file('src/helper.py', b'new helper\n')
        report = implementation_check(self.project, chg, base=base)
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual(rules(report), [('no_test_run', 'FEAT-012'),
                                         ('stale_observation', 'src/feature.py'),
                                         ('test_code_unchanged', 'FEAT-012'),
                                         ('unregistered_change', 'src/helper.py')])
        self.assertEqual(report['summary']['errors'], 2)

    def test_changed_spec_without_verifies_test_code_is_an_error(self):
        base = self.git_base()
        self.commit_ops([self.update_op(self.tests, [{'op': 'replace', 'path': '/bindings/0/relation',
                                                      'value': 'implements'}])], 'demote')
        chg = self.change('n_feat_012', 'untested')
        self.app_file('src/feature.py', b'def add(): implemented\n')
        self.observe(self.code)
        self.assertEqual(rules(implementation_check(self.project, chg, base=base)),
                         [('spec_without_test_code', 'FEAT-012')])

    def test_a_changeset_that_only_annotates_owes_no_code(self):
        """x-* keys (an x-conflicts record, a free note) are notes about the design: a ChangeSet that only edits them
        owes no code, so neither the check nor open-items asks for any. A design edit beside one still does."""
        base = self.git_base()
        before = open_items(self.project, base=base)['categories']['implementation']
        node = ModelQuery(self.project).get_node('n_arc_008')
        record = {'id': 'cf_store', 'status': 'open', 'topic': 'Where the list is stored', 'readings': [
            {'text': 'local storage', 'sources': ['docs/a.md']}, {'text': 'a server', 'sources': ['sec_0123']}]}
        note = {'opId': 'op_note', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'record a conflict',
                'nodeId': 'n_arc_008', 'expectedRevision': node['revision'],
                'changes': [{'op': 'add', 'path': '/content/x-conflicts', 'value': [record]},
                            {'op': 'add', 'path': '/content/x-staleDocs', 'value': 'the diagram is old'}]}
        change, _, _ = self.commit_ops([note], 'annotate')
        report = implementation_check(self.project, change['id'], base=base)
        self.assertEqual((report['status'], rules(report), report['nodes']), ('complete', [], []))
        self.assertEqual(report['annotationOnly'], [{'nodeId': 'n_arc_008', 'key': 'ARC-008', 'layer': 'L4'}])
        self.assertEqual(report['summary']['changedNodes'], 0)
        after = open_items(self.project, base=base)['categories']['implementation']
        self.assertEqual(after['items'], before['items'], 'open-items counts no annotation-only ChangeSet')
        arc = self.change('n_arc_008', 'architecture')
        report = implementation_check(self.project, arc, base=base)
        self.assertEqual(rules(report), [('node_without_code', 'ARC-008')])
        self.assertNotIn('annotationOnly', report)

    def test_an_annotated_node_the_same_design_change_reaches_still_owes_code(self):
        """The Compiler leaves a Node the ChangeSet touched out of `impacts`: an annotation on FEAT-012 beside a
        DOM-002 design edit that reaches it must not hide the follow-up a candidate would owe. It keeps the direct
        checks of a changed Node."""
        base = self.git_base()
        dom, feat = (ModelQuery(self.project).get_node(nid) for nid in ('n_dom_002', 'n_feat_012'))
        ops = [{'opId': 'op_dom', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'design change',
                'nodeId': 'n_dom_002', 'expectedRevision': dom['revision'],
                'changes': [{'op': 'replace', 'path': '/title', 'value': f"{dom['title']} (mixed)"}]},
               {'opId': 'op_note', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'note',
                'nodeId': 'n_feat_012', 'expectedRevision': feat['revision'],
                'changes': [{'op': 'add', 'path': '/content/x-staleDocs', 'value': 'the diagram is old'}]}]
        change, _, _ = self.commit_ops(ops, 'mixed')
        self.assertNotIn('n_feat_012', {item['nodeId'] for item in change['impacts']})
        report = implementation_check(self.project, change['id'], base=base)
        self.assertEqual(rules(report), [('no_test_run', 'FEAT-012'), ('test_code_unchanged', 'FEAT-012')])
        self.assertEqual([node['nodeId'] for node in report['nodes']], ['n_feat_012'])
        self.assertNotIn('annotationOnly', report)

    def test_implementation_layers_select_which_changed_nodes_need_code(self):
        base = self.git_base()
        arc = self.change('n_arc_008', 'architecture')
        self.assertEqual(rules(implementation_check(self.project, arc, base=base)), [('node_without_code', 'ARC-008')])
        dom = self.change('n_dom_002', 'domain')
        # An L1 change asks for no code links of its own, but its L6 candidate's files must follow (TransitiveImpactTests).
        self.assertEqual(rules(implementation_check(self.project, dom, base=base)),
                         [('unaddressed_impact', 'src/feature.py'), ('unaddressed_impact', 'tests/test_feature.py')])
        config = self.read('config.json')
        config['implementation'] = {'layers': ['L1'], 'ignore': ['design/**', 'docs/**']}
        self.write('config.json', config)
        report = implementation_check(self.project, dom, base=base)
        self.assertEqual(rules(report), [('node_without_code', 'DOM-002')])
        self.assertEqual(report['impactScope']['status'], 'not_applicable', 'L1 is an implementation layer now')
        self.app_file('docs/notes.md', b'not implementation\n')
        report = implementation_check(self.project, dom, base=base)
        self.assertIn('docs/notes.md', report['scope']['ignoredFiles'])

    def test_changed_files_bound_elsewhere_are_out_of_scope_warnings(self):
        self.app_file('src/other.py', b'other\n')
        other, _, _ = self.register([binding('n_ux_005')], path='src/other.py', suffix='other')
        base = self.git_base()
        chg = self.change('n_arc_008', 'scope')
        self.app_file('src/other.py', b'edited\n')
        self.observe(other)
        items = implementation_check(self.project, chg, base=base)['items']
        self.assertIn(('out_of_scope_change', 'src/other.py', 'warning'),
                      [(i['kind'], i.get('path'), i['severity']) for i in items])

    def test_explicit_changed_files_work_without_git_and_inputs_are_validated(self):
        chg = self.change('n_feat_012', 'explicit')
        self.observe(self.code, self.tests)
        report = implementation_check(self.project, chg, changed_files=['src/feature.py', 'tests/test_feature.py'])
        self.assertEqual((report['status'], report['scope']['source']), ('complete', 'explicit'))
        with self.assertRaises(GitError) as no_git:
            implementation_check(self.project, chg)
        self.assertEqual(no_git.exception.code, 'NOT_GIT_WORKTREE', 'no Git at all stays an error; no commit yet does not')
        with self.assertRaises(ValueError):
            implementation_check(self.project, chg, base='HEAD', changed_files=['src/feature.py'])
        with self.assertRaises(ValueError):
            implementation_check(self.project, chg, changed_files=['../outside.py'])

    def test_before_the_first_commit_staged_and_untracked_files_are_the_changed_files(self):
        """A repository without a commit (unborn HEAD) has no base to diff from: every file Git does not ignore
        is a changed file, so the check finds real errors instead of failing with INVALID_COMMIT."""
        self.init_git()
        with (self.repo / '.git' / 'info' / 'exclude').open('ab') as stream:
            stream.write(b'build/\n')
        chg = self.change('n_feat_012', 'unborn')
        self.app_file('src/helper.py', b'def helper(): ...\n')  # untracked, never registered
        self.app_file('build/out.py', b'ignored by Git\n')
        self.app_file('design/feature.proposal.json', b'{}\n')
        self.git('add', 'src/feature.py')  # staged
        report = implementation_check(self.project, chg)
        self.assertEqual((report['scope']['source'], report['scope']['base']), ('unborn', None))
        self.assertEqual(report['scope']['changedFiles'], ['src/feature.py', 'src/helper.py', 'tests/test_feature.py'])
        self.assertEqual(report['scope']['ignoredFiles'], ['design/feature.proposal.json'])
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual(rules(report), [('no_test_run', 'FEAT-012'), ('stale_observation', 'src/feature.py'),
                                         ('stale_observation', 'tests/test_feature.py'),
                                         ('unregistered_change', 'src/helper.py')])
        with self.assertRaises(GitError) as named:
            implementation_check(self.project, chg, base='HEAD')
        self.assertEqual(named.exception.code, 'INVALID_COMMIT', 'a base the caller named must resolve')
        self.observe(self.code, self.tests)
        self.assertEqual(rules(implementation_check(self.project, chg)),
                         [('no_test_run', 'FEAT-012'), ('unregistered_change', 'src/helper.py')])
        self.git_commit()
        after = implementation_check(self.project, chg)
        self.assertEqual((after['scope']['source'], after['scope']['changedFiles']), ('git', []),
                         'with a commit the default base is HEAD again: only uncommitted changes')

    def test_hidden_paths_and_agent_instruction_files_are_not_implementation(self):
        base = self.git_base()
        chg = self.change('n_feat_012', 'agents')
        for path in ('.agents/skills/review/SKILL.md', '.codex/hooks.json', '.claude/settings.json', 'AGENTS.md',
                     'CLAUDE.md', 'src/AGENTS.md', 'src/.env', 'src/.env.production'):
            self.app_file(path, b'not application code\n')
        self.app_file('src/feature.py', b'def add(): implemented\n')
        self.app_file('tests/test_feature.py', b'def test_add(): asserts\n')
        self.observe(self.code, self.tests)
        report = implementation_check(self.project, chg, base=base)
        self.assertEqual([i['kind'] for i in report['items']], ['no_test_run'])
        self.assertEqual(report['scope']['changedFiles'], ['src/feature.py', 'tests/test_feature.py'])
        self.assertTrue({'.agents/skills/review/SKILL.md', '.codex/hooks.json', 'AGENTS.md', 'CLAUDE.md', 'src/AGENTS.md',
                         'src/.env'} <= set(report['scope']['ignoredFiles']))
        self.assertIn('AGENTS.md', report['scope']['ignore'])

    def test_unregistered_files_block_only_code_of_an_implementation_change(self):
        base = self.git_base()
        self.app_file('src/new_helper.py', b'def helper(): ...\n')
        self.app_file('README.md', b'# docs\n')
        _, registration, _ = self.register([], path='src/registered_only.py', suffix='registration')
        report = implementation_check(self.project, registration['id'], base=base)
        self.assertEqual(report['status'], 'complete', 'a ChangeSet that changed no implementation Node does not own them')
        self.assertEqual(sorted((i['kind'], i['path'], i['role']) for i in report['items']),
                         [('unregistered_other_change', 'README.md', 'doc'),
                          ('unregistered_other_change', 'src/new_helper.py', 'source')])
        chg = self.change('n_feat_012', 'implementation')
        found = {i['path']: (i['kind'], i['severity']) for i in implementation_check(self.project, chg, base=base)['items']
                 if i['kind'].startswith('unregistered')}
        self.assertEqual(found, {'README.md': ('unregistered_other_change', 'warning'),
                                 'src/new_helper.py': ('unregistered_change', 'error')})

    def test_unrecognised_files_are_errors_only_with_a_registered_extension(self):
        self.app_file('lib/screen.dart', b'x\n')
        self.register([binding('n_feat_012')], path='lib/screen.dart', suffix='dart')
        base = self.git_base()
        for path in ('lib/new_screen.dart', 'lib/router.ex', 'docs/notes.md', 'package.json',
                     'src/locales/ko.json', 'public/logo.svg'):
            self.app_file(path, b'x\n')
        chg = self.change('n_feat_012', 'unknown-language')
        found = {i['path']: (i['kind'], i['role']) for i in implementation_check(self.project, chg, base=base)['items']
                 if i['kind'].startswith('unregistered')}
        self.assertEqual(found, {'lib/new_screen.dart': ('unregistered_change', 'asset'),
                                 'lib/router.ex': ('unregistered_other_change', 'asset'),
                                 'src/locales/ko.json': ('unregistered_other_change', 'asset'),
                                 'public/logo.svg': ('unregistered_other_change', 'asset'),
                                 'docs/notes.md': ('unregistered_other_change', 'doc'),
                                 'package.json': ('unregistered_other_change', 'config')},
                         "drift's rule: an unrecognised file is code only when a registered Artifact has its extension")

    def test_registered_artifacts_under_hidden_folders_are_still_checked(self):
        self.app_file('.storybook/preview.ts', b'export const preview = 1\n')
        hidden, _, _ = self.register([binding('n_feat_012')], path='.storybook/preview.ts', suffix='storybook')
        self.app_file('AGENTS.md', b'# shipped agent guide\n')
        guide, _, _ = self.register([binding('n_feat_012')], path='AGENTS.md', suffix='guide')
        self.observe(hidden, guide)
        base = self.git_base()
        chg = self.change('n_feat_012', 'storybook-edit')
        self.app_file('.storybook/preview.ts', b'export const preview = 2\n')
        self.app_file('.storybook/unregistered.ts', b'export const other = 1\n')
        self.app_file('AGENTS.md', b'# shipped agent guide, edited\n')
        self.app_file('src/CLAUDE.md', b'# not registered\n')
        self.app_file('.storybook/.env', b'SECRET=1\n')
        self.app_file('.husky/pre-commit.ts', b'export const hook = 1\n')
        for report in (implementation_check(self.project, chg, base=base),
                       implementation_check(self.project, chg, changed_files=['.storybook/preview.ts', 'AGENTS.md',
                                                                              '.storybook/unregistered.ts', 'src/CLAUDE.md',
                                                                              '.storybook/.env', '.husky/pre-commit.ts'])):
            self.assertEqual(report['status'], 'incomplete')
            self.assertEqual(report['scope']['changedFiles'], ['.storybook/preview.ts', '.storybook/unregistered.ts',
                                                               'AGENTS.md'],
                             'a hidden folder that holds a registered Artifact is opened for its other files')
            self.assertEqual(report['scope']['ignoredFiles'], ['.husky/pre-commit.ts', '.storybook/.env', 'src/CLAUDE.md'])
            self.assertIn(('stale_observation', '.storybook/preview.ts'), rules(report))
            self.assertIn(('stale_observation', 'AGENTS.md'), rules(report))
            self.assertIn(('unregistered_change', '.storybook/unregistered.ts'), rules(report))

    def test_a_managed_project_counts_only_confirmed_bindings_and_without_the_key_nothing_changes(self):
        """Config implementation.managed: a suggested binding is not code or test code of a changed Node. The error
        keeps its kind and says `suggestedOnly`. Without the key the same model is complete: a binding's status is
        not read. The GUI's marks and the overview report judge a managed project the same way."""
        self.app_file('src/api.py', b'def api(): ...\n')
        api, _, _ = self.register([binding('n_arc_008', status='suggested')], path='src/api.py', suffix='api')
        self.commit_ops([self.update_op(self.tests, [{'op': 'replace', 'path': '/bindings/0/status', 'value': 'suggested'}])],
                        'suggest')
        arc, feat, ux = self.change('n_arc_008', 'arc'), self.change('n_feat_012', 'feat'), self.change('n_ux_005', 'flow')
        self.observe(self.code, self.tests, api)
        files = ['src/api.py', 'src/feature.py', 'tests/test_feature.py']

        def errors(chg):
            report = implementation_check(self.project, chg, changed_files=files)
            return report, [(i['kind'], i['key'], i.get('suggestedOnly')) for i in report['items'] if i['severity'] == 'error']

        def marks():
            with project_access(self.project, mode='read') as root:
                snapshot = read_snapshot(root)
                query = check_model(snapshot)[0]
                focus = node_coverage(query, DEFAULT_LAYERS, confirmed_only=gui_focus.confirmed_only(query.config))
                overview = design_overview.collect(root, snapshot, {**design_overview.DEFAULT_OPTIONS, 'drift': False})
                rows = {row['id']: row for row in overview['implementation']['nodes']}
                return ({nid: focus[nid]['missing'] for nid in ('n_arc_008', 'n_feat_012')},
                        {nid: (rows[nid]['implements'], rows[nid]['verifies']) for nid in ('n_arc_008', 'n_feat_012')})

        before = {chg: errors(chg) for chg in (arc, feat, ux)}
        self.assertEqual([(report['status'], found) for report, found in before.values()],
                         [('complete', []), ('complete', []), ('incomplete', [('node_without_code', 'UX-005', None)])])
        self.assertNotIn('managed', before[arc][0]['scope'])
        self.assertEqual(marks(), ({'n_arc_008': ['implements'], 'n_feat_012': []},
                                   {'n_arc_008': (['src/api.py'], []), 'n_feat_012': (['src/feature.py'], ['tests/test_feature.py'])}),
                         'not managed: the GUI asks for a confirmed implements only, the report counts every binding')
        self.manage()
        report, found = errors(arc)
        self.assertEqual((report['status'], found), ('incomplete', [('node_without_code', 'ARC-008', True)]))
        self.assertEqual(report['nodes'], [{'nodeId': 'n_arc_008', 'key': 'ARC-008', 'layer': 'L4', 'implementedBy': [],
                                            'verifiedBy': []}])
        self.assertEqual(report['scope']['managed'], {'roots': ['.'], 'lifecycles': ['draft', 'review', 'approved'],
                                                      'source': 'filesystem', 'files': 3, 'unregistered': 0,
                                                      'unbound': 0})
        report, found = errors(feat)
        self.assertEqual((report['status'], found), ('incomplete', [('spec_without_test_code', 'FEAT-012', True)]))
        self.assertEqual((report['nodes'][0]['implementedBy'], report['nodes'][0]['verifiedBy']), (['src/feature.py'], []))
        self.assertNotIn('no_test_run', [i['kind'] for i in report['items']], 'a suggested test file is not test code yet')
        self.assertEqual(errors(ux)[1], [('node_without_code', 'UX-005', None)], 'no binding at all: nothing to confirm')
        self.assertEqual(verification(self.project, 'n_arc_008')['implementation']['state'], 'suggested_code')
        self.assertEqual(marks(), ({'n_arc_008': ['implements'], 'n_feat_012': ['verifies']},
                                   {'n_arc_008': ([], []), 'n_feat_012': (['src/feature.py'], [])}),
                         'managed: the GUI marks and the report count confirmed bindings only, as the check does')
        self.commit_ops([self.update_op(api, [{'op': 'replace', 'path': '/bindings/0/status', 'value': 'confirmed'}]),
                         {**self.update_op(self.tests, [{'op': 'replace', 'path': '/bindings/0/status', 'value': 'confirmed'}]),
                          'opId': 'op_edit_tests'}], 'confirm')
        self.observe(self.tests, api)
        self.assertEqual([errors(chg)[1] for chg in (arc, feat)], [[], []])
        self.assertEqual(marks()[0], {'n_arc_008': [], 'n_feat_012': []})

    def test_a_changed_third_party_path_is_one_info_line_not_a_warning(self):
        """A worktree's node_modules linked to the main checkout's: Git lists the link as one path, which a
        `node_modules/` ignore pattern (folders only) does not match. It is counted in `thirdParty`, not warned of
        as an unregistered_other_change; a third-party code file is still unregistered_change."""
        chg = self.change('n_feat_012', 'third_party')
        self.observe(self.code, self.tests)
        self.app_file('notes.txt', b'x\n')
        report = implementation_check(self.project, chg, changed_files=['web/node_modules', 'vendor/data.txt',
                                                                         'notes.txt', 'node_modules/pkg/index.js'])
        self.assertEqual(sorted((i['kind'], i['path']) for i in report['items'] if 'path' in i
                                and i['kind'].startswith('unregistered')),
                         [('unregistered_change', 'node_modules/pkg/index.js'),
                          ('unregistered_other_change', 'notes.txt')])
        self.assertEqual(report['thirdParty'], {'count': 2, 'folders': ['node_modules', 'vendor'],
                                                'line': '2 third-party paths changed (node_modules, vendor): '
                                                        'not checked'})
        self.assertNotIn('thirdParty', implementation_check(self.project, chg, changed_files=['notes.txt']))

    def test_a_managed_project_finds_unregistered_code_under_its_roots_without_git(self):
        """Config implementation.managed: unregistered files are looked for under managed.roots on disk too, not only
        among the changed files, so the check runs without Git and without a changed-file list. Without the key no
        Git is still an error."""
        chg = self.change('n_feat_012', 'managed')
        design = self.change('n_dom_002', 'design_only')
        self.observe(self.code, self.tests)
        for path in ('src/helper.py', 'tests/test_helper.py', 'vite.config.js', 'README.md', 'node_modules/pkg/index.js',
                     'dist/out.js', '.cache/tool.py', 'design/notes.py'):
            self.app_file(path, b'x = 1\n')
        with self.assertRaises(GitError) as no_git:
            implementation_check(self.project, chg)
        self.assertEqual(no_git.exception.code, 'NOT_GIT_WORKTREE')
        explicit = implementation_check(self.project, chg, changed_files=['src/feature.py'])
        self.assertEqual([i['kind'] for i in explicit['items']], ['test_code_unchanged', 'no_test_run'],
                         'not managed: only the changed files are looked at')
        self.manage()
        report = implementation_check(self.project, chg)
        self.assertEqual((report['status'], report['scope']['source'], report['scope']['base'], report['scope']['changedFiles']),
                         ('incomplete', 'filesystem', None, []))
        self.assertEqual(report['scope']['managed'], {'roots': ['.'], 'lifecycles': ['draft', 'review', 'approved'],
                                                      'source': 'filesystem', 'files': 4, 'unregistered': 2,
                                                      'unbound': 0})
        self.assertEqual([(i['kind'], i['severity'], i['path'], i['role'], i['managed']) for i in report['items'] if 'path' in i],
                         [('unregistered_change', 'error', 'src/helper.py', 'source', True),
                          ('unregistered_change', 'error', 'tests/test_helper.py', 'test', True)])
        with self.assertRaises(GitError) as based:
            implementation_check(self.project, chg, base='HEAD')
        self.assertEqual(based.exception.code, 'NOT_GIT_WORKTREE', 'a base the caller named still needs Git')
        # A file among the changed ones is listed once, as a changed file; the others come from the roots.
        listed = implementation_check(self.project, chg, changed_files=['src/helper.py'])
        self.assertEqual([(i['path'], i.get('managed')) for i in listed['items'] if i['kind'] == 'unregistered_change'],
                         [('src/helper.py', None), ('tests/test_helper.py', True)])
        # A ChangeSet that changed no implementation-layer Node keeps them warnings, as for a changed file.
        other = implementation_check(self.project, design)
        self.assertEqual({(i['kind'], i['severity']) for i in other['items'] if i.get('managed')},
                         {('unregistered_other_change', 'warning')})
        self.manage(roots=['src'])
        narrowed = implementation_check(self.project, chg)
        self.assertEqual(([i['path'] for i in narrowed['items'] if i.get('managed')], narrowed['scope']['managed']['roots']),
                         (['src/helper.py'], ['src']))
        shown = subprocess.run([*CLI, 'implementation-check', chg, '--project', str(self.project)],
                               capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual((shown.returncode, json.loads(shown.stdout)['scope']['source']), (1, 'filesystem'), shown.stderr)
        self.git_base()
        tracked = implementation_check(self.project, chg)
        self.assertEqual((tracked['scope']['source'], tracked['scope']['changedFiles'], tracked['scope']['managed']['source']),
                         ('git', [], 'git'))
        self.assertEqual([i['path'] for i in tracked['items'] if i.get('managed')], ['src/helper.py'],
                         'committed and unchanged, yet still unregistered')

    def test_a_managed_project_asks_a_node_for_built_code_and_every_registered_file_for_a_binding(self):
        """Config implementation.managed: only a confirmed implements or follows binding is a changed Node's code
        (test code alone does not build it), and a registered code file under managed.roots that no binding links to
        a Node is an error of every check that asks for code (`unbound_file`; a dead file or a doc owes none).
        Without the key both pass, as before."""
        chg, node = self.create_spec('built')
        design = self.change('n_dom_002', 'design_only')
        key = ModelQuery(self.project).get_node(node)['key']
        for path in ('src/loose.py', 'src/dead.py', 'tests/test_todo.py', 'docs/notes.md'):
            self.app_file(path, b'x = 1\n')
        loose, _, _ = self.register([], path='src/loose.py', suffix='loose')
        dead, _, _ = self.register([], path='src/dead.py', suffix='dead')
        self.commit_ops([self.update_op(dead, [{'op': 'add', 'path': '/condition',
                                                'value': {'state': 'dead', 'reason': 'Unused'}}])], 'dead_code')
        self.register([], path='docs/notes.md', suffix='notes')
        tests, _, _ = self.register([binding(node, relation='verifies')], path='tests/test_todo.py', suffix='todo_tests')
        self.observe(loose, tests)
        errors = lambda report: [(i['kind'], i.get('path') or i['key']) for i in report['items'] if i['severity'] == 'error']
        before = implementation_check(self.project, chg, changed_files=['src/loose.py', 'tests/test_todo.py'])
        self.assertEqual((before['status'], errors(before)), ('complete', []),
                         'not managed: test code is a binding of the Node, and a file without one is only out of scope')
        self.manage()
        report = implementation_check(self.project, chg)
        self.assertEqual((report['status'], errors(report)),
                         ('incomplete', [('unbound_file', 'src/loose.py'), ('node_without_code', key)]))
        self.assertEqual(report['items'][0], {'kind': 'unbound_file', 'severity': 'error', 'message': RULES['unbound_file'][1],
                                              'path': 'src/loose.py', 'role': 'source', 'artifactId': loose, 'managed': True})
        owed = next(i for i in report['items'] if i['kind'] == 'node_without_code')
        self.assertEqual((owed['message'], 'suggestedOnly' in owed), (NO_BUILT_CODE, False))
        self.assertEqual((report['nodes'][0]['implementedBy'], report['nodes'][0]['verifiedBy'], report['scope']['managed']['unbound']),
                         ([], ['tests/test_todo.py'], 1))
        self.assertNotIn('unbound_file', [i['kind'] for i in implementation_check(self.project, design)['items']],
                         'a ChangeSet that changed no implementation-layer Node asks for no code link')
        found = open_items(self.project)['categories']
        self.assertEqual([(i['kind'], i.get('path') or i['nodeId']) for i in found['coverage']['items']
                          if i.get('path') or i['nodeId'] == node],
                         [('unbound_file', 'src/loose.py'), ('node_without_code', node)], 'coverage judges the same')
        self.assertEqual([(i['path'], i['kind']) for i in found['implementation']['items'] if 'kind' in i],
                         [('src/loose.py', 'unbound_file')], 'one item for the file, whatever the checks it fails')
        # A suggested implements binding links the file but is not the Node's code; a confirmed follows binding is.
        self.commit_ops([self.update_op(loose, [{'op': 'add', 'path': '/bindings/-',
                                                 'value': binding(node, status='suggested')}])], 'suggest')
        report = implementation_check(self.project, chg)
        self.assertEqual([(i['kind'], i.get('suggestedOnly')) for i in report['items'] if i['severity'] == 'error'],
                         [('node_without_code', True)])
        self.commit_ops([self.update_op(loose, [{'op': 'replace', 'path': '/bindings/0', 'value': binding(node, relation='follows')}])],
                        'follow')
        report = implementation_check(self.project, chg)
        self.assertEqual((report['status'], errors(report), report['nodes'][0]['followedBy']),
                         ('complete', [], ['src/loose.py']))

    def create_spec(self, suffix, layer='L6', kind='feature_spec'):
        """One committed ChangeSet that creates a draft Node: (ChangeSet ID, Node ID)."""
        op = {'opId': 'op_spec', 'action': 'create_node', 'basis': 'user_explicit', 'reason': 'New work',
              'tempId': 'tmp:spec', 'node': {'layer': layer, 'type': kind, 'title': f'Todo list ({suffix})',
                                             'summary': 'Add and list todo items.',
                                             'content': {'description': 'Add and list todo items.'}}}
        change, meta, _ = self.commit_ops([op], suffix)
        return change['id'], meta['temporaryIds']['tmp:spec']

    def change_together(self, suffix, *node_ids):
        """One committed ChangeSet that changes several Nodes: its ID."""
        nodes = [ModelQuery(self.project).get_node(node_id) for node_id in node_ids]
        return self.commit_ops([{'opId': f'op_change_{i:03d}', 'action': 'update_node', 'basis': 'user_explicit',
                                 'reason': 'design change', 'nodeId': node['id'], 'expectedRevision': node['revision'],
                                 'changes': [{'op': 'replace', 'path': '/title', 'value': f"{node['title']} ({suffix})"}]}
                                for i, node in enumerate(nodes, 1)], suffix)[0]['id']

    def draft(self, chg, **scope):
        """(report, its suggestedProposal) of a check that drafts the bindings."""
        report = implementation_check(self.project, chg, suggest=True, **scope)
        return report, report['suggestedProposal']

    def manage_own(self):
        """A managed project in which only the draft Nodes a test creates can owe code (`managed.lifecycles`). The
        fixture's approved UX-005 and ARC-008 have no code, and while a Node outside a ChangeSet owes code a binding
        draft that names no file fills no binding in (`code_debts`)."""
        self.manage(lifecycles=['draft'])

    def submit(self, proposal):
        """The draft goes through as it is: it passes validate-proposal, compiles and applies."""
        self.assertEqual(validate_proposal(proposal, self.project), [])
        change, _ = compile_proposal(proposal, self.project)
        self.apply(prepare_apply(self.project, change))
        return change

    def test_suggest_out_binds_every_unregistered_code_file_when_one_changed_node_can_be_meant(self):
        """--suggest-out: each unregistered code file gets an authored create_artifact for this ChangeSet. One changed
        Node fits each relation here, so every binding is filled and confirmed: implements for source, verifies for
        test code. Submitting the draft unchanged completes the check. No Node of other work owes code here."""
        self.manage_own()
        chg, node = self.create_spec('todo')
        self.app_file('src/todo.py', b'def add_todo(): ...\n\n\ndef _private(): ...\n')
        self.app_file('tests/test_todo.py', b'def test_add_todo(): ...\n')
        self.app_file('README.md', b'# not code\n')
        self.assertNotIn('suggestedProposal', implementation_check(self.project, chg), 'drafted only when asked')
        report, draft = self.draft(chg)
        self.assertEqual((report['status'], sorted(i['kind'] for i in report['items'] if i['severity'] == 'error')),
                         ('incomplete', ['node_without_code', 'spec_without_test_code', 'unregistered_change',
                                         'unregistered_change']))
        self.assertEqual({k: draft[k] for k in ('operations', 'createArtifact', 'updateArtifact', 'bindings', 'candidates')},
                         {'operations': 2, 'createArtifact': 2, 'updateArtifact': 0, 'bindings': 2, 'candidates': []})
        proposal = draft['proposal']
        key = ModelQuery(self.project).get_node(node)['key']
        reason = f'implementation-check: code file written for {chg}'
        self.assertEqual(proposal['operations'], [
            {'opId': 'op_bind_001', 'action': 'create_artifact', 'basis': 'authored', 'forChangeSet': chg,
             'reason': reason, 'tempId': 'tmp:bind_001',
             'artifact': {'path': 'src/todo.py', 'units': [{'tempId': 'tmp:unit_001_001', 'kind': 'symbol', 'name': 'add_todo'}],
                          'bindings': [{'nodeId': node, 'relation': 'implements', 'status': 'confirmed',
                                        'reason': f'Written to implement {key} ({chg})'}]}},
            {'opId': 'op_bind_002', 'action': 'create_artifact', 'basis': 'authored', 'forChangeSet': chg,
             'reason': reason, 'tempId': 'tmp:bind_002',
             'artifact': {'path': 'tests/test_todo.py',
                          'units': [{'tempId': 'tmp:unit_002_001', 'kind': 'test', 'name': 'test_add_todo'}],
                          'bindings': [{'nodeId': node, 'relation': 'verifies', 'status': 'confirmed',
                                        'reason': f'Written to verify {key} ({chg})'}]}}])
        self.assertEqual((proposal['kind'], proposal['status'], proposal['questions']), ('modeling_proposal', 'ready', []))
        self.assertRegex(proposal['proposalId'], r'^prop_bind_[0-9a-f]{12}$')
        self.assertEqual(self.draft(chg)[1]['proposal'], proposal, 'the same state drafts the same Proposal')
        change = self.submit(proposal)
        self.assertEqual([op.get('authoredFor') for op in change['operations']], [{'changeSetId': chg}] * 2)
        report, draft = self.draft(chg)
        # No changed file is known without Git, but the test file was authored for this ChangeSet: it is test code
        # this change wrote, so the check does not ask whether existing tests cover it (test_code_unchanged).
        self.assertEqual((report['scope']['source'], report['status'], [i['kind'] for i in report['items']]),
                         ('filesystem', 'complete', ['no_test_run']))
        self.assertEqual((report['nodes'][0]['implementedBy'], report['nodes'][0]['verifiedBy']),
                         (['src/todo.py'], ['tests/test_todo.py']))
        self.assertEqual(draft, {'proposal': None, 'operations': 0, 'createArtifact': 0, 'updateArtifact': 0,
                                 'bindings': 0, 'candidates': [],
                                 'note': 'No draft was written: the check found no unregistered code file and no '
                                         'suggested binding to confirm. No Node of this ChangeSet lacks confirmed code '
                                         'or test code.'}, 'nothing is left to draft, and the draft says so')

    def test_suggest_out_leaves_the_binding_empty_and_lists_the_candidates_when_several_nodes_can_be_meant(self):
        """--suggest-out never guesses: with two changed Nodes a source file is registered without a binding and the
        report lists both; the one L6 Node is still the only one a test file can verify. Works on changed files
        alone, without implementation.managed."""
        chg = self.change_together('both', 'n_arc_008', 'n_feat_012')
        for path in ('src/helper.py', 'tests/test_helper.py', 'README.md', 'vite.config.js'):
            self.app_file(path, b'x = 1\n')
        files = ['src/helper.py', 'tests/test_helper.py', 'README.md', 'vite.config.js', 'src/deleted.py']
        report, draft = self.draft(chg, changed_files=files)
        self.assertEqual([(op['artifact']['path'], op['artifact']['bindings']) for op in draft['proposal']['operations']],
                         [('src/helper.py', []),
                          ('tests/test_helper.py', [{'nodeId': 'n_feat_012', 'relation': 'verifies', 'status': 'confirmed',
                                                     'reason': f'Written to verify FEAT-012 ({chg})'}])],
                         'docs, config and a file that is gone are not drafted')
        self.assertEqual(draft['candidates'], [{'path': 'src/helper.py', 'operation': 'op_bind_001', 'relation': 'implements',
                                                'nodes': offered(self.project, 'n_arc_008', 'n_feat_012')}],
                         'each candidate Node with its title and summary: a reviewer maps a path to a Node')
        self.assertEqual([(node['key'], node['layer'], node['title'], node['summary']) for node in draft['candidates'][0]['nodes']],
                         [('ARC-008', 'L4', ModelQuery(self.project).get_node('n_arc_008')['title'], None),
                          ('FEAT-012', 'L6', ModelQuery(self.project).get_node('n_feat_012')['title'], None)])
        self.assertNotIn('warning', draft, 'not managed: the draft is what it was')
        self.assertEqual((draft['createArtifact'], draft['bindings']), (2, 1))
        self.assertNotIn('units', draft['proposal']['operations'][0]['artifact'], 'no unit candidate, no units')
        self.submit(draft['proposal'])
        # A ChangeSet that changed no implementation-layer Node has no Node to offer: the files are only registered.
        design = self.change('n_dom_002', 'design_only')
        self.app_file('src/later.py', b'x = 1\n')
        self.app_file('tests/test_later.py', b'x = 1\n')
        _, draft = self.draft(design, changed_files=['src/later.py', 'tests/test_later.py'])
        self.assertEqual([(c['path'], c['relation'], c['nodes']) for c in draft['candidates']],
                         [('src/later.py', 'implements', []), ('tests/test_later.py', 'verifies', [])])
        self.assertEqual([op['artifact']['bindings'] for op in draft['proposal']['operations']], [[], []])
        self.submit(draft['proposal'])

    def bind(self, chg, artifact_id, value):
        """What a reviewer adds to a draft for a file it only lists: an authored update_artifact with the binding."""
        self.submit(proposal_draft(f'prop_bind_{artifact_id[2:14]}', 'Bind a registered file to the Node it was changed for.', [
            {'opId': 'op_bind_001', 'action': 'update_artifact', 'basis': 'authored', 'forChangeSet': chg,
             'reason': 'Changed for this ChangeSet', 'artifactId': artifact_id,
             'expectedRevision': ModelQuery(self.project).get_artifact(artifact_id)['revision'],
             'changes': [{'op': 'add', 'path': '/bindings/-', 'value': value}]}]))

    def test_suggest_out_confirms_suggested_bindings_and_only_lists_registered_files_that_have_none(self):
        """--suggest-out for registered files: an update_artifact confirms the suggested bindings that name a changed
        Node, and adds none. A registered file that has no binding at all, or a changed one bound to another Node,
        is only listed in `candidates`, also when one changed Node alone can be meant: nothing says it was written
        for this ChangeSet. Without implementation.managed only the changed files are looked at; a managed project
        is read as it stands, and its check keeps the unbound file an error until a reviewer binds it."""
        for path in ('src/api.py', 'src/unbound.py', 'src/other.py', 'src/dead.py'):
            self.app_file(path, b'x = 1\n')
        api, _, _ = self.register([binding('n_arc_008', status='suggested'), binding('n_prd_003', status='suggested')],
                                  path='src/api.py', suffix='api')
        unbound, _, _ = self.register([], path='src/unbound.py', suffix='unbound')
        other, _, _ = self.register([binding('n_ux_005')], path='src/other.py', suffix='other')
        dead, _, _ = self.register([], path='src/dead.py', suffix='dead')
        self.commit_ops([self.update_op(dead, [{'op': 'add', 'path': '/condition',
                                                'value': {'state': 'dead', 'reason': 'Unused'}}])], 'dead_code')
        chg = self.change('n_arc_008', 'arc')
        revision = lambda aid: ModelQuery(self.project).get_artifact(aid)['revision']
        confirm = {'op': 'replace', 'path': '/bindings/0/status', 'value': 'confirmed'}
        listed = lambda path, aid, *nodes: {'path': path, 'artifactId': aid, 'relation': 'implements',
                                            'nodes': offered(self.project, *nodes)}
        arc, ux = 'n_arc_008', 'n_ux_005'
        shape = lambda draft: [(op['action'], op.get('artifactId'), op['changes']) for op in draft['proposal']['operations']]
        report, draft = self.draft(chg, changed_files=['src/api.py', 'src/other.py', 'src/dead.py'])
        self.assertEqual((shape(draft), draft['candidates']),
                         ([('update_artifact', api, [confirm])], [listed('src/other.py', other, arc)]),
                         'the suggested binding to PRD-003 (not changed) and the dead file stay; the changed file bound '
                         'to UX-005 alone is listed with the one changed Node, not bound to it')
        self.assertIn(('out_of_scope_change', 'src/other.py'), rules(report), 'the check names it for the reviewer')
        _, draft = self.draft(chg, changed_files=['src/api.py', 'src/unbound.py'])
        self.assertEqual((shape(draft), draft['candidates']),
                         ([('update_artifact', api, [confirm])], [listed('src/unbound.py', unbound, arc)]))
        self.assertEqual(draft['proposal']['operations'][0]['reason'],
                         f'implementation-check: suggested bindings of src/api.py confirmed for {chg}', 'the file is named')
        _, draft = self.draft(chg, changed_files=['src/dead.py'])
        self.assertEqual((draft['proposal'], draft['candidates']), (None, []),
                         'not managed: a file that did not change is never drafted or listed')
        self.manage()
        report, draft = self.draft(chg)
        self.assertEqual([(i['kind'], i.get('path'), i.get('suggestedOnly')) for i in report['items'] if i['severity'] == 'error'],
                         [('unbound_file', 'src/unbound.py', None), ('node_without_code', None, True)])
        self.assertEqual((shape(draft), draft['candidates']),
                         ([('update_artifact', api, [confirm])], [listed('src/unbound.py', unbound, arc)]),
                         'managed: no changed file is known, the files are read as they stand')
        self.assertEqual([(op['basis'], op['forChangeSet'], op['expectedRevision']) for op in draft['proposal']['operations']],
                         [('authored', chg, revision(api))])
        self.assertEqual((draft['updateArtifact'], draft['bindings']), (1, 1))
        self.submit(draft['proposal'])
        report, draft = self.draft(chg)
        self.assertEqual((report['status'], rules(report), report['nodes'][0]['implementedBy'], draft['proposal']),
                         ('incomplete', [('unbound_file', 'src/unbound.py')], ['src/api.py'], None),
                         'submitting the draft unchanged never binds a file the draft did not register')
        self.assertEqual(draft['candidates'], [listed('src/unbound.py', unbound, arc)])
        self.bind(chg, unbound, {'nodeId': 'n_arc_008', 'relation': 'implements', 'status': 'confirmed',
                                 'reason': 'Holds the ARC-008 helpers'})
        report, draft = self.draft(chg)
        self.assertEqual((report['status'], report['nodes'][0]['implementedBy'], draft['proposal'], draft['candidates']),
                         ('complete', ['src/api.py', 'src/unbound.py'], None, []))
        # Several changed Nodes: a registered file without a binding is listed with them all.
        self.app_file('src/feature_extra.py', b'x = 1\n')
        more, _, _ = self.register([], path='src/feature_extra.py', suffix='extra')
        _, draft = self.draft(self.change_together('pair', 'n_arc_008', 'n_ux_005'))
        self.assertEqual((draft['proposal'], draft['candidates']), (None, [listed('src/feature_extra.py', more, arc, ux)]))

    def test_suggest_out_only_lists_a_changed_file_bound_to_other_nodes_and_a_node_without_code_stays_owed(self):
        """--suggest-out for a second feature written into files the first one is linked to: a changed registered file
        bound only to Nodes outside this ChangeSet (the check's out_of_scope_change) is listed in `candidates` with
        the changed Nodes it can be bound to, and never bound by the draft, however the changed files are known
        (--changed-file, Git from a commit, or before the first commit, where every file is a changed file). A
        changed file may be another ChangeSet's work, so a draft that bound it would settle this Node's open-items
        `coverage` items, whose `next` is this command, with no code written for it. A file that did not change is
        not listed for a second Node. The reviewer binds the file; that completes the check and settles the items."""
        self.manage()
        self.app_file('src/idle.py', b'x = 1\n')
        idle, _, _ = self.register([binding('n_arc_008')], path='src/idle.py', suffix='idle')
        self.init_git()
        chg, node = self.create_spec('second')
        key = ModelQuery(self.project).get_node(node)['key']
        listed = lambda path, aid, relation, nodes=(node,): {'path': path, 'artifactId': aid, 'relation': relation,
                                                             'nodes': offered(self.project, *nodes)}
        both = [listed('src/feature.py', self.code, 'implements'), listed('tests/test_feature.py', self.tests, 'verifies')]
        nothing = lambda candidates: {'proposal': None, 'operations': 0, 'createArtifact': 0, 'updateArtifact': 0,
                                      'bindings': 0, 'candidates': candidates}

        def bare(draft, *said):
            """The draft without its `note`, which says why nothing was written and (`said`) what to do next."""
            note = draft.pop('note')
            self.assertTrue(note.startswith('No draft was written: '), note)
            for part in said:
                self.assertIn(part, note)
            return draft
        write_first = f'{key} still lacks confirmed code or test code: write it first, then run this command again.'
        bind_listed = 'The files in `candidates` are registered, and no draft binds a registered file'
        owed = lambda: [(i['kind'], i['next']) for i in open_items(self.project)['categories']['coverage']['items']
                        if i.get('nodeId') == node]
        report, draft = self.draft(chg)
        self.assertEqual((report['scope']['source'], bare(draft, write_first, bind_listed)), ('unborn', nothing(
            [both[0], listed('src/idle.py', idle, 'implements'), both[1]])), 'nothing says which file changed')
        self.assertEqual(bare(self.draft(chg, changed_files=['src/feature.py', 'tests/test_feature.py'])[1], bind_listed),
                         nothing(both), 'named as changed, yet not named as changed for this ChangeSet')
        self.git_commit()
        # An empty draft never leaves the caller without a next step: the code may be committed already.
        committed = self.draft(chg)[1]
        self.assertNotIn('`candidates`', committed['note'])
        self.assertEqual(bare(committed, write_first, 'pass --base COMMIT (the commit before the code) or '
                                                      '--changed-file PATH so the check sees it.'),
                         nothing([]), 'committed: no file is known to have changed')
        self.app_file('src/feature.py', b'def add(): ...\n\n\ndef add_todo(): ...\n')
        self.app_file('tests/test_feature.py', b'def test_add(): ...\n\n\ndef test_add_todo(): ...\n')
        report, draft = self.draft(chg)
        self.assertEqual((report['scope']['source'], report['status']), ('git', 'incomplete'))
        self.assertEqual([i for i in rules(report) if i[0] == 'out_of_scope_change'],
                         [('out_of_scope_change', 'src/feature.py'), ('out_of_scope_change', 'tests/test_feature.py')])
        self.assertEqual(bare(draft, write_first, bind_listed), nothing(both),
                         'src/idle.py did not change; the changed files are for the reviewer to bind')
        self.assertEqual([kind for kind, _ in owed()], ['node_without_code', 'spec_without_test_code'],
                         'the Node has no code until someone binds a file to it')
        self.assertTrue(all(step.startswith(f'inspan implementation-check {chg} --suggest-out design/bind-{chg[4:12]}-')
                            and step.endswith('.proposal.json') for _, step in owed()))
        # Several changed Nodes: the changed file is listed with them.
        pair = self.change_together('pair', 'n_arc_008', 'n_ux_005')
        self.assertEqual(bare(self.draft(pair)[1]), nothing([listed('src/feature.py', self.code, 'implements',
                                                                    ('n_arc_008', 'n_ux_005'))]),
                         'no changed L6 Node: the test file has no candidate and is left out')
        for aid, relation in ((self.code, 'implements'), (self.tests, 'verifies')):
            self.bind(chg, aid, {'nodeId': node, 'relation': relation, 'status': 'confirmed',
                                 'reason': f'Changed for {key} ({chg})'})
        self.observe(self.code, self.tests)
        report, draft = self.draft(chg)
        self.assertEqual((report['status'], [i['kind'] for i in report['items']],
                          bare(draft, 'No Node of this ChangeSet lacks confirmed code or test code.')),
                         ('complete', ['no_test_run'], nothing([])))
        self.assertEqual((report['nodes'][0]['implementedBy'], report['nodes'][0]['verifiedBy']),
                         (['src/feature.py'], ['tests/test_feature.py']))
        self.assertEqual(owed(), [])

    def test_suggest_out_of_a_reverted_change_set_binds_nothing(self):
        """The draft offers only the Nodes the Compiler accepts for `forChangeSet`: a reverted ChangeSet gives none,
        so the draft still compiles."""
        self.manage()
        chg, node = self.create_spec('reverted')
        self.apply(prepare_rollback(self.project, chg, 'rollback_spec'))
        self.app_file('src/todo.py', b'x = 1\n')
        _, draft = self.draft(chg)
        self.assertEqual([(op['artifact']['path'], op['artifact']['bindings']) for op in draft['proposal']['operations']],
                         [('src/todo.py', [])])
        self.assertEqual(draft['candidates'], [{'path': 'src/todo.py', 'operation': 'op_bind_001',
                                                'relation': 'implements', 'nodes': []}])
        self.submit(draft['proposal'])

    def test_suggest_out_never_registers_a_third_party_file_and_a_managed_check_ignores_it(self):
        """Installed code Git still lists (`node_modules`, `venv`, `vendor`, `__pycache__` that no `.gitignore` names)
        is never code written for a Node: --suggest-out drafts no unregistered file of such a folder, managed or not.
        A managed check ignores those files, as its file list, open-items `coverage` and drift leave them out, so the
        draft alone still completes it; a registered one is checked and listed as any registered file. Without
        implementation.managed the check reports them as before."""
        chg, node = self.create_spec('todo')
        installed = ['__pycache__/todo.py', 'node_modules/pkg/index.js', 'src/Node_Modules/dep.py', 'vendor/lib/x.py',
                     'venv/lib/site.py']
        written = ['src/todo.py', 'tests/test_todo.py']
        for path in (*installed, *written, 'vendor/lib/own.py'):
            self.app_file(path, b'def run(): ...\n')
        own, _, _ = self.register([], path='vendor/lib/own.py', suffix='vendored')
        unregistered = lambda report: [i['path'] for i in report['items'] if i['kind'] == 'unregistered_change']
        shape = lambda draft: [(op['action'], op.get('artifactId') or op['artifact']['path'])
                               for op in draft['proposal']['operations']]
        report, draft = self.draft(chg, changed_files=[*installed, *written])
        self.assertEqual((unregistered(report), report['scope']['ignoredFiles']), (sorted([*installed, *written]), []),
                         'not managed: the check is what it was')
        self.assertEqual((shape(draft), draft['bindings'], draft['candidates']),
                         ([('create_artifact', path) for path in written], 2, []), 'the draft leaves installed code out')
        self.manage_own()
        self.init_git()
        report, draft = self.draft(chg)
        self.assertEqual((report['scope']['source'], unregistered(report)), ('unborn', written))
        self.assertEqual([path for path in report['scope']['ignoredFiles'] if path in installed], installed)
        self.assertEqual(report['scope']['managed']['unregistered'], 2)
        self.assertIn(('stale_observation', 'vendor/lib/own.py'), rules(report), 'a registered file is always checked')
        self.assertEqual(shape(draft), [('create_artifact', path) for path in written])
        self.assertIn(('vendor/lib/own.py', own), [(c['path'], c.get('artifactId')) for c in draft['candidates']],
                      'a registered file without a binding is for the reviewer to bind')
        self.assertEqual([i['path'] for i in open_items(self.project)['categories']['coverage']['items']
                          if i['kind'] == 'unmanaged_file'], written, 'coverage and the check name the same files')
        named = implementation_check(self.project, chg, changed_files=['node_modules/pkg/index.js', 'src/todo.py'])
        self.assertEqual((named['scope']['changedFiles'], named['scope']['ignoredFiles']),
                         (['src/todo.py'], ['node_modules/pkg/index.js']))
        self.submit(draft['proposal'])
        self.observe(*(artifact['id'] for artifact in ModelQuery(self.project).get_artifacts()))
        report, draft = self.draft(chg)
        self.assertEqual((report['status'], report['summary']['errors'], unregistered(report), draft['operations']),
                         ('complete', 0, [], 0), 'the draft alone completes the check')

    def test_an_empty_draft_says_what_to_do_next_with_and_without_git(self):
        """`--suggest-out` with nothing to write never leaves the caller without a next step: `note` names the Nodes
        that still lack code, and how to show the check code that is committed already or, without Git, lies in a
        registered file (`candidates` then lists it)."""
        self.manage()
        chg, node = self.create_spec('later')
        key = ModelQuery(self.project).get_node(node)['key']
        owed = (f'No draft was written: the check found no unregistered code file and no suggested binding to confirm. '
                f'{key} still lacks confirmed code or test code: write it first, then run this command again.')
        report, draft = self.draft(chg)
        self.assertEqual((report['scope']['source'], report['status'], draft['proposal'], draft['candidates']),
                         ('filesystem', 'incomplete', None, []))
        self.assertEqual(draft['note'], owed + ' Without Git no changed file is known: when the code is in a file that '
                                               'is already registered, name it with --changed-file PATH so `candidates` '
                                               'lists it.')
        _, named = self.draft(chg, changed_files=['src/feature.py'])
        self.assertEqual([c['path'] for c in named['candidates']], ['src/feature.py'])
        self.assertEqual(named['note'], owed + ' The files in `candidates` are registered, and no draft binds a '
                                               'registered file: bind one that was written for a Node with an '
                                               'update_artifact Proposal.')
        self.init_git()
        self.git_commit()
        report, draft = self.draft(chg)
        self.assertEqual((report['scope']['source'], draft['proposal'], draft['candidates']), ('git', None, []))
        self.assertEqual(draft['note'], owed + ' When the code is already committed, the checked range does not show '
                                               'it as changed: pass --base COMMIT (the commit before the code) or '
                                               '--changed-file PATH so the check sees it.')
        self.app_file('src/later.py', b'def later(): ...\n')
        self.assertNotIn('note', self.draft(chg)[1], 'a draft that is written carries its commands instead')

    def test_a_managed_project_asks_nothing_of_an_empty_or_linked_code_file(self):
        """An empty code file (no bytes, or whitespace alone: an empty `__init__.py`) has nothing to bind, and a
        symlink is the file it points to. A managed project leaves both out everywhere alike (`linkable_file`): the
        check ignores an unregistered one, the draft registers none, open-items `coverage` and drift list none, and
        a registered empty file owes no binding. So the draft alone still completes the check. Without
        implementation.managed the check is what it was."""
        app = self.project.parent
        chg, node = self.create_spec('pkg')
        for path, data in (('app/__init__.py', b''), ('app/blank.py', b' \n\t\r\n'), ('app/todo.py', b'def add_todo(): ...\n'),
                           ('app/registered.py', b''), ('tests/test_todo.py', b'def test_add_todo(): ...\n')):
            self.app_file(path, data)
        symlink_or_skip(self, app / 'app/alias.py', 'todo.py')
        self.assertEqual([linkable_file(app, path) for path in ('app/__init__.py', 'app/blank.py', 'app/alias.py',
                                                                'app/gone.py', 'app', 'app/todo.py')], [False] * 5 + [True])
        registered, _, _ = self.register([], path='app/registered.py', suffix='empty')
        left_out = ['app/__init__.py', 'app/alias.py', 'app/blank.py']
        written = ['app/todo.py', 'tests/test_todo.py']
        unregistered = lambda report: [i['path'] for i in report['items'] if i['kind'] == 'unregistered_change']
        files = lambda items, *kinds: [i['path'] for i in items if i['kind'] in kinds]
        plain = implementation_check(self.project, chg, changed_files=[*left_out, *written])
        self.assertEqual((unregistered(plain), plain['scope']['ignoredFiles']), (sorted([*left_out, *written]), []),
                         'not managed: the check is what it was')
        self.manage_own()
        self.observe(self.code, self.tests)
        for git in (False, True):
            with self.subTest(git=git):
                if git:
                    self.init_git()  # before the first commit every file is a changed file, the links included
                report, draft = self.draft(chg)
                self.assertEqual((report['scope']['source'], unregistered(report)), ('unborn' if git else 'filesystem', written))
                self.assertEqual([path for path in report['scope']['ignoredFiles'] if path in left_out],
                                 left_out if git else [])
                self.assertEqual((report['scope']['managed']['unregistered'], report['scope']['managed']['unbound']), (2, 0))
                self.assertEqual([op['artifact']['path'] for op in draft['proposal']['operations']], written)
                self.assertNotIn(registered, [c.get('artifactId') for c in draft['candidates']])
                self.assertEqual(files(open_items(self.project)['categories']['coverage']['items'],
                                       'unmanaged_file', 'unbound_file'), written, 'coverage names the same files')
                self.assertEqual(files(drift_report(self.project)['items'], 'unregistered'), written, 'and so does drift')
        named = implementation_check(self.project, chg, changed_files=[*left_out, 'app/gone.py', 'app/todo.py'])
        self.assertEqual((named['scope']['changedFiles'], named['scope']['ignoredFiles']),
                         (['app/todo.py'], [*left_out, 'app/gone.py']))
        self.submit(draft['proposal'])
        self.observe(*(artifact['id'] for artifact in ModelQuery(self.project).get_artifacts()))
        report, draft = self.draft(chg)
        self.assertEqual((report['status'], report['summary']['errors'], draft['operations']), ('complete', 0, 0),
                         'the check and the draft read the same files: the draft alone completes the check')
        self.assertEqual(files(open_items(self.project)['categories']['coverage']['items'],
                               'unmanaged_file', 'unbound_file'), [])

    def test_test_code_authored_for_a_change_is_its_test_code_where_no_changed_file_is_known(self):
        """A managed project outside Git knows no changed file, so `test_code_unchanged` would name every test file.
        One whose registration or binding was authored for the checked ChangeSet is test code that change wrote; a
        later change of the same Node did not write it, and with Git the changed files decide as before."""
        self.manage_own()
        chg, node = self.create_spec('todo')
        self.app_file('src/todo.py', b'def add_todo(): ...\n')
        self.app_file('tests/test_todo.py', b'def test_add_todo(): ...\n')
        self.submit(self.draft(chg)[1]['proposal'])
        kinds = lambda change, **scope: [i['kind'] for i in implementation_check(self.project, change, **scope)['items']
                                         if i['kind'] == 'test_code_unchanged']
        self.assertEqual(kinds(chg), [], 'authored for this ChangeSet')
        later = self.change(node, 'later')
        self.assertEqual(kinds(later), ['test_code_unchanged'], 'a later change did not write that test file')
        self.assertEqual(kinds(chg, changed_files=['src/todo.py']), ['test_code_unchanged'],
                         'named changed files decide, as with Git')
        # Bound by a reviewer as authored for the later change: its test code too.
        tests = next(a for a in ModelQuery(self.project).get_artifacts() if a['path'] == 'tests/test_todo.py')
        self.submit(proposal_draft('prop_touch_tests', 'The test file was extended for the later change.', [
            {'opId': 'op_bind_001', 'action': 'update_artifact', 'basis': 'authored', 'forChangeSet': later,
             'reason': 'Extended for the later change', 'artifactId': tests['id'], 'expectedRevision': tests['revision'],
             'changes': [{'op': 'replace', 'path': '/bindings/0/reason', 'value': 'Extended for the later change'}]}]))
        self.assertEqual(kinds(later), [])

    def test_observe_records_a_file_an_authored_binding_alone_moved_and_still_asks_for_any_other_change(self):
        """`change <draft> --observe` ends cleanly when the draft binds files that are observed and unchanged: the
        binding an authored operation wrote is then the only design change under the bytes, and the operation is
        its statement (the record carries AUTHORED_BINDING_REASON). A binding of any other basis, and a design
        that moved under the file apart from the binding, still need the caller's reason."""
        self.manage()
        chg, node = self.create_spec('observed')
        for path in ('src/todo.py', 'src/more.py', 'src/moved.py'):
            self.app_file(path, b'def add_todo(): ...\n')
        ids = {path: self.register([], path=path, suffix=path[4:-3])[0] for path in ('src/todo.py', 'src/more.py')}
        ids['src/moved.py'] = self.register([binding('n_arc_008')], path='src/moved.py', suffix='moved')[0]
        self.observe(*ids.values())
        link = {'nodeId': node, 'relation': 'implements', 'status': 'confirmed', 'reason': 'Written for it'}

        def bound(path, basis, suffix):
            artifact = ModelQuery(self.project).get_artifact(ids[path])
            op = {'opId': 'op_bind_001', 'action': 'update_artifact', 'basis': basis, 'reason': 'Bind the file',
                  'artifactId': artifact['id'], 'expectedRevision': artifact['revision'],
                  'changes': [{'op': 'add', 'path': '/bindings/-', 'value': link}],
                  **({'forChangeSet': chg} if basis == 'authored' else {})}
            return self.commit_ops([op], suffix)[0]['id']

        change = bound('src/todo.py', 'authored', 'authored')
        result = observe_change_set(self.project, change, outside=None)
        self.assertEqual((result['status'], result['counts']), ('complete', {'recorded': 1, 'current': 0, 'skipped': 0, 'error': 0}))
        with project_access(self.project, mode='read') as root:
            latest = observation_records(root, ids['src/todo.py'])[-1]
        self.assertEqual(latest['designChange'], {'reason': AUTHORED_BINDING_REASON.format(change=change)})
        self.assertEqual(get_artifact_status(self.project, ids['src/todo.py'])['state'], 'current')
        # Any other basis: the caller says what was inspected, as before.
        result = observe_change_set(self.project, bound('src/more.py', 'user_explicit', 'explicit'), outside=None)
        self.assertEqual((result['status'], [i['error']['code'] for i in result['items']]),
                         ('failed', ['DESIGN_CHANGE_UNACKNOWLEDGED']))
        # The design moved under the file before the authored binding: the binding is not the only change.
        self.change('n_arc_008', 'design_moved')
        result = observe_change_set(self.project, bound('src/moved.py', 'authored', 'late'), outside=None)
        self.assertEqual((result['status'], [i['error']['code'] for i in result['items']]),
                         ('failed', ['DESIGN_CHANGE_UNACKNOWLEDGED']))
        result = observe_change_set(self.project, change, outside=None)
        self.assertEqual((result['status'], result['counts']['current']), ('complete', 1), 'already current: left as it is')

    def test_the_binding_loop_is_printed_only_where_something_is_left_to_bind(self):
        """`binding_loop` (the `next` of change and apply): [] without implementation.managed, before the store is
        read at all; [] for a managed ChangeSet whose Nodes have their confirmed code or are outside the implementation
        layers; the three commands while a changed Node lacks code or, for L6, test code.
        The draft is named in one place (`binding_draft_path`): one file per ChangeSet and round under <app>/design,
        the round being the number of committed ChangeSets, so the name moves once a draft is submitted."""
        from unittest.mock import patch
        feat = self.change('n_feat_012', 'bound')
        with patch('inspan.code.implementation_check.read_snapshot', side_effect=AssertionError('the store was read')):
            self.assertEqual(binding_loop(self.project, feat), [], 'not managed: config.json alone')
        self.manage()
        self.assertEqual(binding_loop(self.project, feat), [], 'FEAT-012 has code and test code')
        self.assertEqual(binding_loop(self.project, self.change('n_dom_002', 'rule')), [], 'no implementation layer')
        arc = self.change('n_arc_008', 'unbound')
        design = self.project.resolve().parent / 'design'
        with project_access(self.project, mode='read') as root:
            committed = sum(entry['status'] == 'committed' for entry in transaction_index(root, write=False).values())
            path = binding_draft_path(root, arc)
            self.assertEqual(path, design / f'bind-{arc[4:12]}-{committed}.proposal.json')
            self.assertEqual(binding_draft_path(root), design / f'register-{committed}.proposal.json', 'no ChangeSet: a drift draft')
            self.assertEqual(binding_draft_path(root, arc), path, 'the same state names the same file')
            self.assertEqual([binding_draft_path(root, None, file).name for file in
                              ('src/api.py', 'tests/test_api.py', 'src/my file.test.ts', 'src/목록.py')],
                             [f'bind-{stem}-{committed}.proposal.json' for stem in ('api', 'test_api', 'my-file-test', 'file')],
                             'a command whose ChangeSet is left open: named after the code file, never a placeholder')
            self.assertEqual(binding_draft_arg(root, None, 'my app', None, 'src/api.py'),
                             str(Path('my app/design') / f'bind-api-{committed}.proposal.json'))
            self.assertEqual((binding_draft_arg(root, arc), binding_draft_arg(root, arc, 'my app'),
                              binding_draft_arg(root, arc, 'my app/.inspan')),
                             (f'design/{path.name}', str(Path('my app/design') / path.name), str(Path('my app/design') / path.name)),
                             'from the application folder, or below the application --project named')
        draft = f'design/{path.name}'
        self.assertEqual(binding_loop(self.project, arc), [
            f'inspan implementation-check {arc} --suggest-out {draft}', f'inspan change {draft} --observe --wait 30',
            f'inspan implementation-check {arc}'], 'the submit command waits for a store another session holds')
        self.assertEqual(binding_loop(self.project, arc, 'p'), [
            shlex.join(['inspan', 'implementation-check', arc, '--suggest-out', str(Path('p') / draft), '--project', 'p']),
            shlex.join(['inspan', 'change', str(Path('p') / draft), '--observe', '--wait', '30', '--project', 'p']),
            f'inspan implementation-check {arc} --project p'])
        self.assertEqual(binding_loop(self.project, arc, shown=lambda found: f'<{found.name}>')[0],
                         f"inspan implementation-check {arc} --suggest-out '<{path.name}>'", 'the CLI shows it from its folder')
        self.commit_ops([self.update_op(self.tests, [{'op': 'replace', 'path': '/bindings/0/status', 'value': 'suggested'}])],
                        'suggest')
        later = binding_loop(self.project, arc)[0].split()[-1]
        self.assertEqual(later, f'design/bind-{arc[4:12]}-{committed + 1}.proposal.json', 'a committed ChangeSet starts a new round')
        self.assertEqual(len(binding_loop(self.project, feat)), 3, 'an L6 Node without confirmed test code')
        self.assertEqual(binding_loop(self.project, 'chg_unknown'), [])

    def test_cli_suggest_out_writes_the_draft_and_its_printed_commands_complete_the_check(self):
        """`implementation-check <chg> --suggest-out FILE`: the draft goes to a new file only, stdout keeps its counts
        and what follows. Before the first commit, with every finding an error, the two printed commands alone
        (submit and observe, check again) end in `complete`. The draft's proposalId carries the name of its file."""
        self.manage_own()
        self.init_git()
        self.observe(self.code, self.tests)
        chg, node = self.create_spec('cli')
        self.app_file('src/todo.py', b'def add_todo(): ...\n')
        self.app_file('tests/test_todo.py', b'def test_add_todo(): ...\n')
        (self.project.parent / 'design').mkdir()
        out = self.project.parent / 'design' / 'bind.json'
        run = lambda *args: subprocess.run([*CLI, *args, '--project', str(self.project)], capture_output=True,
                                           text=True, encoding='utf-8', timeout=120)
        plain = json.loads(run('implementation-check', chg).stdout)
        self.assertNotIn('suggestedProposal', plain)
        drafted = run('implementation-check', chg, '--suggest-out', str(out))
        self.assertEqual(drafted.returncode, 1, drafted.stderr)
        printed = json.loads(drafted.stdout)
        self.assertEqual((printed['status'], printed['scope']['source']), ('incomplete', 'unborn'))
        self.assertEqual({k: v for k, v in printed.items() if k != 'suggestedProposal'}, plain,
                         'the option adds the draft and changes nothing else')
        option = f' --project {shlex.quote(str(self.project))}'
        key = ModelQuery(self.project).get_node(node)['key']
        elsewhere = [{'path': path, 'artifactId': aid, 'relation': relation, 'nodes': offered(self.project, node)}
                     for path, aid, relation in (('src/feature.py', self.code, 'implements'),
                                                 ('tests/test_feature.py', self.tests, 'verifies'))]
        self.assertEqual(elsewhere[0]['nodes'], [{'nodeId': node, 'key': key, 'layer': 'L6', 'title': 'Todo list (cli)',
                                                  'summary': 'Add and list todo items.'}])
        self.assertEqual(printed['suggestedProposal'], {
            'operations': 2, 'createArtifact': 2, 'updateArtifact': 0, 'bindings': 2, 'candidates': elsewhere,
            'output': str(out), 'next': [f'inspan change {shlex.quote(str(out))} --observe --wait 30{option}',
                                         f'inspan implementation-check {chg}{option}']})
        proposal = json.loads(out.read_text(encoding='utf-8'))
        named = lambda name: implementation_check(self.project, chg, suggest=True, draft_name=name)['suggestedProposal']['proposal']
        self.assertEqual(proposal, named('design/bind.json'),
                         'the same state and file draft the same Proposal: the file as the application folder names it')
        # Two sessions that draft the same state into their own files do not submit one proposalId, nor do two
        # files of one name in two folders.
        ids = {proposal['proposalId'], named('design/bind-b.json')['proposalId'], named('design/b/bind.json')['proposalId'],
               named(None)['proposalId']}
        self.assertEqual(len(ids), 4, 'the output file is part of the proposalId')
        self.assertEqual({key: value for key, value in named('design/bind-b.json').items() if key != 'proposalId'},
                         {key: value for key, value in proposal.items() if key != 'proposalId'})
        again = run('implementation-check', chg, '--suggest-out', str(out))
        self.assertEqual((again.returncode, again.stdout, json.loads(again.stderr)['error']['code']),
                         (2, '', 'OUTPUT_WRITE_FAILED'), 'an existing file is refused before the check')
        self.assertRegex(json.loads(again.stderr)['error']['message'],
                         r'^output already exists: .*bind\.json; --suggest-out writes a new file and never overwrites a '
                         r"draft: name another file \(the one that is there may be another session's draft: never delete "
                         r'or submit a draft you did not write\), or delete this one when it is your own old draft',
                         'the refusal names the fix, and never asks to delete a draft of another session')
        self.assertEqual(json.loads(out.read_text(encoding='utf-8')), proposal)
        for command, code in zip(printed['suggestedProposal']['next'], (0, 0)):
            done = subprocess.run([*CLI, *shlex.split(command)[1:], *(['--format', 'json'] if ' change ' in command else [])],
                                  capture_output=True, text=True, encoding='utf-8', timeout=120)
            self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual((report['status'], report['summary']['errors'], report['scope']['managed']['unregistered']),
                         ('complete', 0, 0))
        self.assertEqual((report['nodes'][0]['implementedBy'], report['nodes'][0]['verifiedBy']),
                         (['src/todo.py'], ['tests/test_todo.py']))
        # Nothing to draft: no file is written.
        empty = self.project.parent / 'design' / 'empty.json'
        nothing = json.loads(run('implementation-check', chg, '--suggest-out', str(empty)).stdout)['suggestedProposal']
        self.assertEqual((nothing['operations'], nothing['output'], 'next' in nothing, empty.exists()), (0, None, False, False))
        self.assertEqual(nothing['note'], 'No draft was written: the check found no unregistered code file and no '
                                          'suggested binding to confirm. No Node of this ChangeSet lacks confirmed code '
                                          'or test code. The files in `candidates` are registered, and no draft binds a '
                                          'registered file: bind one that was written for a Node with an update_artifact '
                                          'Proposal.', 'an empty draft says why and what is left')
        # --base and --changed-file are repeated in the printed check.
        self.git_commit()
        self.app_file('src/more.py', b'x = 1\n')
        named = run('implementation-check', chg, '--changed-file', 'src/more.py', '--suggest-out', str(empty))
        self.assertEqual(json.loads(named.stdout)['suggestedProposal']['next'][1],
                         f'inspan implementation-check {chg} --changed-file src/more.py{option}')

    def three_features(self):
        """Three features, each its own ChangeSet and draft Node, and the six files three sessions wrote for them:
        {name: (ChangeSet ID, Node ID)}, gamma's the newest. No other Node owes code (`manage_own`; FEAT-012 has
        its code)."""
        from unittest.mock import patch
        self.manage_own()
        work = {}
        for second, name in enumerate(('alpha', 'beta', 'gamma'), 1):
            with patch('inspan.core.apply_engine.timestamp', return_value=f'2099-01-01T00:00:{second:02d}Z'):
                work[name] = self.create_spec(name)
            self.app_file(f'src/{name}.py', f'def {name}(): ...\n'.encode())
            self.app_file(f'tests/test_{name}.py', f'def test_{name}(): ...\n'.encode())
        return work

    def test_a_draft_that_names_no_file_binds_none_while_a_node_of_other_work_owes_code(self):
        """Three sessions, three ChangeSets, six files on one disk (audit scenario verify-parallel/p1). The draft
        reads the disk, not who wrote a file: session A's draft holds all six files. It no longer binds them to A's
        one Node: while a Node outside the ChangeSet owes code the single candidate is not filled in, the files are
        registered unbound and listed, and `warning` names the other ChangeSets and --file. Submitted unreviewed,
        no beta or gamma file is bound to A's Node, every registration warns, and the check stays incomplete."""
        work = self.three_features()
        (a, node_a), (b, node_b), (c, node_c) = (work[name] for name in ('alpha', 'beta', 'gamma'))
        paths = sorted(f'{folder}{name}.py' for name in work for folder in ('src/', 'tests/test_'))
        key = lambda node: ModelQuery(self.project).get_node(node)['key']
        report, draft = self.draft(a)
        self.assertEqual({k: draft[k] for k in ('operations', 'createArtifact', 'updateArtifact', 'bindings')},
                         {'operations': 6, 'createArtifact': 6, 'updateArtifact': 0, 'bindings': 0})
        self.assertEqual([(op['artifact']['path'], op['artifact']['bindings'], op['basis'], op['forChangeSet'])
                          for op in draft['proposal']['operations']], [(path, [], 'authored', a) for path in paths])
        self.assertEqual(draft['candidates'], [
            {'path': path, 'operation': f'op_bind_{number:03d}',
             'relation': 'verifies' if path.startswith('tests/') else 'implements', 'nodes': offered(self.project, node_a)}
            for number, path in enumerate(paths, 1)], "each file with A's Node: the reviewer keeps A's files")
        self.assertEqual(list(draft)[-2:], ['candidates', 'warning'], 'after the candidates it explains')
        warning = draft['warning']
        self.assertTrue(warning.startswith('2 Nodes outside this ChangeSet still owe code: chg_'), warning)
        self.assertIn(f'{b} ({key(node_b)} Todo list (beta))', warning)
        self.assertIn(f'{c} ({key(node_c)} Todo list (gamma))', warning)
        self.assertNotIn(a, warning)
        self.assertTrue(warning.endswith(
            '. This draft registers every unregistered code file on disk, and some may be their code, so no binding '
            'is filled in: `candidates` lists each file with the Nodes of this ChangeSet. Name the files written for '
            'this ChangeSet with --file PATH (repeatable) to draft only those, bound where one Node can be meant; or '
            'bind each file yourself and drop the files of other work before you submit the draft.'), warning)
        # Session A submits its draft unreviewed.
        warnings = compile_proposal(draft['proposal'], self.project)[1]['warnings']
        self.assertEqual([line.split(': ')[1] for line in warnings if 'authored_without_binding' in line],
                         ['authored_without_binding'] * 6, 'every unbound authored registration is a compile warning')
        self.submit(draft['proposal'])
        bound = {artifact['path']: artifact['bindings'] for artifact in ModelQuery(self.project).get_artifacts()
                 if artifact['path'] in paths}
        self.assertEqual(bound, {path: [] for path in paths}, "no file of another session is bound to A's Node")
        report, draft = self.draft(a)
        errors = sorted(item['kind'] for item in report['items'] if item['severity'] == 'error')
        self.assertEqual((report['status'], errors), ('incomplete', ['node_without_code', 'spec_without_test_code',
                                                                    *['unbound_file'] * 6]),
                         "A's check does not pass on files that were bound by guessing")
        self.assertEqual((draft['proposal'], 'warning' in draft, len(draft['candidates'])), (None, False, 6),
                         'nothing is registered any more, so nothing is warned of')
        # Session B names its files now: they are registered, so there is no draft, and the note does not send B
        # back to write code that is there (the same run would say the same).
        _, named = self.draft(b, files=['src/beta.py', 'tests/test_beta.py'])
        self.assertEqual((named['proposal'], [item['path'] for item in named['candidates']]),
                         (None, ['src/beta.py', 'tests/test_beta.py']))
        self.assertEqual(named['note'], 'No draft was written: none of the files --file names is unregistered or holds a '
                                        f'suggested binding to confirm. {key(node_b)} still lacks confirmed code or test '
                                        'code, and every file named is registered already. The files in `candidates` '
                                        'are registered, and no draft binds a registered file: bind one that was '
                                        'written for a Node with an update_artifact Proposal.')
        # The warning is about files a draft registers: with none left there is none, whatever else owes code.
        self.manage()  # the fixture's UX-005 and ARC-008 owe code too
        self.assertNotIn('warning', self.draft(a)[1])

    def test_a_draft_of_an_older_change_set_binds_no_file_of_newer_work_that_owes_no_code(self):
        """An older ChangeSet still owes code (A), the newest one has its code (B), and one more file is written for
        B. No Node outside A owes code, yet the file is not A's: a draft of A that names no file fills no binding
        in while a newer ChangeSet changed an implementation-layer Node, and no printed command picks A for the
        file. Submitted unreviewed, the file does not settle A's Node and the gate fails. (Verifier scenario p7.)"""
        from unittest.mock import patch
        self.manage_own()
        self.observe(self.code, self.tests)
        with patch('inspan.core.apply_engine.timestamp', return_value='2099-01-01T00:00:01Z'):
            a, node_a = self.create_spec('alpha')
        with patch('inspan.core.apply_engine.timestamp', return_value='2099-01-01T00:00:02Z'):  # the newest ChangeSet
            b, node_b = self.create_spec('beta')
        self.app_file('src/beta.py', b'def beta(): ...\n')
        self.app_file('tests/test_beta.py', b'def test_beta(): ...\n')
        _, linked = self.draft(b, files=['src/beta.py', 'tests/test_beta.py'])
        self.assertEqual((linked['bindings'], 'warning' in linked), (2, False), 'the files are named: B is linked')
        self.submit(linked['proposal'])
        self.app_file('src/beta_extra.py', b'def more(): ...\n')
        coverage = lambda: open_items(self.project)['categories']['coverage']
        found = coverage()
        command = next(item['next'] for item in found['items'] if item.get('path') == 'src/beta_extra.py')
        self.assertRegex(command, r"^inspan implementation-check '<chg>' --suggest-out design/bind-beta_extra-\d+"
                                  r'\.proposal\.json --file src/beta_extra\.py$', 'neither ChangeSet is picked for the file')
        self.assertEqual((found['owing']['total'], found['owing']['newest'],
                          [entry['changeSetId'] for entry in found['owing']['changeSets']]), (1, b, [a]))
        report, draft = self.draft(a)
        self.assertEqual([(op['artifact']['path'], op['artifact']['bindings']) for op in draft['proposal']['operations']],
                         [('src/beta_extra.py', [])], "the file is registered, and not bound to A's Node")
        self.assertEqual((draft['bindings'], [item['path'] for item in draft['candidates']]), (0, ['src/beta_extra.py']))
        self.assertTrue(draft['warning'].startswith(
            f'A newer ChangeSet changed implementation-layer Nodes: {b}. This draft registers every unregistered code '
            'file on disk, and some may be their code, so no binding is filled in: '), draft['warning'])
        self.assertIn('--file PATH', draft['warning'])
        self.submit(draft['proposal'])  # unreviewed
        report = implementation_check(self.project, a)
        self.assertEqual((report['status'], sorted({item['kind'] for item in report['items'] if item['severity'] == 'error'})),
                         ('incomplete', ['node_without_code', 'spec_without_test_code', 'unbound_file']))
        self.assertEqual({item['kind'] for item in coverage()['items']},
                         {'unbound_file', 'node_without_code', 'spec_without_test_code'}, 'the gate on coverage fails')
        # A's own files, named: bound whatever else is on disk. And B, the newest, with nothing else owing: unfiltered.
        self.app_file('src/alpha.py', b'def alpha(): ...\n')
        self.app_file('tests/test_alpha.py', b'def test_alpha(): ...\n')
        _, own = self.draft(a, files=['src/alpha.py', 'tests/test_alpha.py'])
        self.assertEqual((own['bindings'], 'warning' in own), (2, False))
        self.submit(own['proposal'])
        self.app_file('src/beta_more.py', b'def again(): ...\n')
        _, newest = self.draft(b)
        self.assertEqual([(op['artifact']['path'], [x['nodeId'] for x in op['artifact']['bindings']])
                          for op in newest['proposal']['operations']], [('src/beta_more.py', [node_b])])
        self.assertNotIn('warning', newest)
        self.assertRegex(next(item['next'] for item in coverage()['items'] if item.get('path') == 'src/beta_more.py'),
                         rf'^inspan implementation-check {b} --suggest-out design/bind-{b[4:12]}-\d+\.proposal\.json$',
                         'nothing else owes code: the newest ChangeSet, as before')

    def test_a_draft_of_a_change_set_newer_than_the_newest_implementation_change_does_not_call_that_one_newer(self):
        """The ChangeSet a draft is asked for changed no implementation-layer Node (a product Node only) and was
        applied after the newest one that did, whose code is linked. Its draft still fills no binding in (it has no
        candidate Node), and the warning names the other ChangeSet as the older one it is, not as a newer one."""
        from unittest.mock import patch
        self.manage_own()
        self.observe(self.code, self.tests)
        with patch('inspan.core.apply_engine.timestamp', return_value='2099-01-01T00:00:01Z'):
            a, _ = self.create_spec('alpha')
        self.app_file('src/alpha.py', b'def alpha(): ...\n')
        self.app_file('tests/test_alpha.py', b'def test_alpha(): ...\n')
        self.submit(self.draft(a, files=['src/alpha.py', 'tests/test_alpha.py'])[1]['proposal'])
        with patch('inspan.core.apply_engine.timestamp', return_value='2099-01-01T00:00:02Z'):
            later = self.change('n_prd_003', 'later')  # the newest ChangeSet: no implementation-layer Node
        self.assertNotIn(ModelQuery(self.project).get_node('n_prd_003')['layer'], ('L3', 'L4', 'L5', 'L6'))
        self.app_file('src/extra.py', b'def extra(): ...\n')
        report, draft = self.draft(later)
        self.assertEqual((report['nodes'], draft['bindings'], [(item['path'], item['nodes']) for item in draft['candidates']]),
                         ([], 0, [('src/extra.py', [])]))
        self.assertTrue(draft['warning'].startswith(
            f'This ChangeSet changed no Node still live in an implementation layer, and an older one did: {a}. This '
            'draft registers every unregistered code file on disk, '), draft['warning'])
        self.assertNotIn('newer ChangeSet', draft['warning'])
        # The older ChangeSet's own draft: it is the newest implementation change and nothing else owes code.
        _, own = self.draft(a)
        self.assertEqual(([op['artifact']['path'] for op in own['proposal']['operations']], own['bindings'], 'warning' in own),
                         (['src/extra.py'], 1, False))

    def test_file_keeps_a_draft_to_the_files_of_its_change_set_and_parallel_sessions_end_with_every_file_on_its_node(self):
        """`--file PATH` (repeatable): the caller names the files written for the ChangeSet, the draft registers and
        binds only those, and the single candidate is filled in whatever else owes code. Three sessions, each with
        its own draft file, end with every file bound to its own Node and the gate passing; the printed submit
        command waits for the store (`--wait`). A path is taken from the application folder or the current one."""
        work = self.three_features()
        self.observe(self.code, self.tests)
        app = self.project.parent.resolve()
        (app / 'design').mkdir()

        def run(*args, cwd=None):
            return subprocess.run([*CLI, *map(str, args), '--project', str(self.project)], cwd=cwd, capture_output=True,
                                  text=True, encoding='utf-8', timeout=120)

        def link(name, *options, cwd=None):
            """One session: draft into its own file, submit with the printed command. Returns the stdout draft view."""
            chg, node = work[name]
            out = app / 'design' / f'bind-{name}.proposal.json'
            drafted = run('implementation-check', chg, '--suggest-out', out, *options, cwd=cwd)
            self.assertEqual(drafted.returncode, 1, drafted.stderr)
            view = json.loads(drafted.stdout)['suggestedProposal']
            proposal = json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual([(op['artifact']['path'], [(b['nodeId'], b['relation'], b['status']) for b in op['artifact']['bindings']])
                              for op in proposal['operations']],
                             [(f'src/{name}.py', [(node, 'implements', 'confirmed')]),
                              (f'tests/test_{name}.py', [(node, 'verifies', 'confirmed')])], 'only the files of this session')
            self.assertEqual(view['next'][0], f"inspan change {shlex.quote(str(out))} --observe --wait 30 --project "
                                              f"{shlex.quote(str(self.project))}")
            done = subprocess.run([*CLI, *shlex.split(view['next'][0])[1:]], capture_output=True, text=True,
                                  encoding='utf-8', timeout=120)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertNotIn('authored_without_binding', done.stdout)
            return view, proposal

        # From the application folder, then from a folder below it (a path of the current folder, an absolute one).
        alpha, first = link('alpha', '--file', 'src/alpha.py', '--file', 'tests/test_alpha.py')
        self.assertEqual({k: alpha[k] for k in ('createArtifact', 'bindings', 'candidates')},
                         {'createArtifact': 2, 'bindings': 2, 'candidates': []})
        self.assertNotIn('warning', alpha, 'the files are named: nothing on disk is guessed at')
        beta, second = link('beta', '--file', 'beta.py', '--file', app / 'tests' / 'test_beta.py', cwd=app / 'src')
        self.assertNotIn('warning', beta)
        self.assertNotEqual(first['proposalId'], second['proposalId'])
        # gamma, the newest, is the one ChangeSet that still owes code: a draft that names no file binds its files
        # again.
        gamma, _ = link('gamma')
        self.assertEqual((gamma['createArtifact'], gamma['bindings'], 'warning' in gamma), (2, 2, False))
        expected = {}
        for name, (chg, node) in work.items():
            expected[f'src/{name}.py'] = [(node, 'implements', 'confirmed')]
            expected[f'tests/test_{name}.py'] = [(node, 'verifies', 'confirmed')]
        bound = {artifact['path']: [(b['nodeId'], b['relation'], b['status']) for b in artifact['bindings']]
                 for artifact in ModelQuery(self.project).get_artifacts() if artifact['path'] in expected}
        self.assertEqual(bound, expected, 'every file is bound to the Node it was written for, and to no other')
        gate = run('open-items', '--fail-on', 'loop')
        self.assertEqual(gate.returncode, 0, gate.stdout + gate.stderr)
        for name, (chg, _) in work.items():
            self.assertEqual(implementation_check(self.project, chg)['status'], 'complete', name)

    def test_file_refuses_a_file_the_draft_cannot_take_and_only_lists_a_registered_one(self):
        """A file `--file` names is claimed as written for the ChangeSet, so one the draft cannot take is an error,
        not a silent gap: a file that is missing, left out of the check, not code or with nothing to bind. A named
        registered file is listed for the reviewer (never bound), also when it is bound to another Node. Without
        --suggest-out the option is refused. It works without implementation.managed too."""
        chg, node = self.create_spec('todo')
        for path, data in (('src/todo.py', b'def add_todo(): ...\n'), ('tests/test_todo.py', b'def test_add_todo(): ...\n'),
                           ('src/extra.py', b'x = 1\n'), ('README.md', b'# doc\n'), ('design/notes.py', b'x = 1\n'),
                           ('node_modules/pkg/index.js', b'x = 1\n'), ('src/empty.py', b'\n')):
            self.app_file(path, data)
        shape = lambda draft: [(op['artifact']['path'], len(op['artifact']['bindings'])) for op in draft['proposal']['operations']]
        changed = ['src/todo.py', 'tests/test_todo.py', 'src/extra.py']
        _, draft = self.draft(chg, changed_files=changed, files=['src/todo.py'])
        self.assertEqual((shape(draft), draft['candidates']), ([('src/todo.py', 1)], []),
                         'not managed: the draft is kept to the named file as well')
        _, draft = self.draft(chg, files=['src/feature.py'], changed_files=[])
        self.assertEqual((draft['proposal'], draft['candidates']),
                         (None, [{'path': 'src/feature.py', 'artifactId': self.code, 'relation': 'implements',
                                  'nodes': offered(self.project, node)}]),
                         'a named registered file bound to another Node is listed, as a changed one is')
        self.assertTrue(draft['note'].startswith('No draft was written: none of the files --file names is unregistered '
                                                 'or holds a suggested binding to confirm.'), draft['note'])
        self.manage()  # UX-005 and ARC-008 owe code: naming the files is what fills the bindings in
        _, unnamed = self.draft(chg)
        self.assertEqual((shape(unnamed), 'warning' in unnamed),
                         ([('src/extra.py', 0), ('src/todo.py', 0), ('tests/test_todo.py', 0)], True))
        self.assertIn('UX-005 ', unnamed['warning'])
        self.assertIn('(no completed ChangeSet changed it)', unnamed['warning'])
        _, draft = self.draft(chg, files=['tests/test_todo.py', 'src/todo.py'])
        self.assertEqual((shape(draft), draft['bindings'], draft['candidates'], 'warning' in draft),
                         ([('src/todo.py', 1), ('tests/test_todo.py', 1)], 2, [], False))
        for value, said in (('src/gone.py', 'no such file in the application'),
                            ('README.md', 'not a code file (role doc)'),
                            ('design/notes.py', 'the check leaves this file out'),
                            ('node_modules/pkg/index.js', 'the check leaves this file out'),
                            ('src/empty.py', 'nothing to bind'),
                            ('../outside.py', 'use a normalized relative path')):
            with self.subTest(file=value), self.assertRaises(ValueError) as caught:
                self.draft(chg, files=['src/todo.py', value])
            self.assertIn(said, str(caught.exception))
            if not value.startswith('..'):
                self.assertTrue(str(caught.exception).startswith(f'--file {value}: '), caught.exception)
        with self.assertRaises(ValueError):
            implementation_check(self.project, chg, files=['src/todo.py'])
        # Inside a Git worktree a file Git ignores is not a file the check lists.
        self.init_git()
        (self.project.parent / '.gitignore').write_text('src/extra.py\n', encoding='utf-8')
        with self.assertRaises(ValueError) as caught:
            self.draft(chg, files=['src/extra.py'])
        self.assertIn('--file src/extra.py: not among the code files the check lists', str(caught.exception))
        # The CLI: the option needs --suggest-out, and a refused file writes no draft.
        out = self.project.parent / 'design' / 'named.json'
        run = lambda *args: subprocess.run([*CLI, 'implementation-check', chg, *args, '--project', str(self.project)],
                                           capture_output=True, text=True, encoding='utf-8', timeout=120)
        alone = run('--file', 'src/todo.py')
        self.assertEqual((alone.returncode, json.loads(alone.stderr)['error']['code']), (2, 'INVALID_INPUT'))
        for value, code in (('README.md', 'INVALID_INPUT'), (str(self.project.parent.parent / 'elsewhere.py'), 'INVALID_FILE_PATH')):
            refused = run('--suggest-out', str(out), '--file', value)
            self.assertEqual((refused.returncode, refused.stdout, json.loads(refused.stderr)['error']['code']), (2, '', code))
            self.assertFalse(out.exists())

    def test_a_draft_file_written_meanwhile_is_refused_in_the_words_of_the_check_before(self):
        """Two sessions name one draft file: the one that loses the race between the check and the write gets the
        refusal an existing file gets before the check (`output already exists`, never a raw errno), with the hint
        that names the fix."""
        from contextlib import redirect_stderr, redirect_stdout
        import io
        from unittest.mock import patch
        from inspan.cli import main as cli
        from inspan.cli import common as cli_common
        self.manage_own()
        chg, _ = self.create_spec('race')
        self.app_file('src/todo.py', b'def add_todo(): ...\n')
        design = self.project.parent / 'design'
        design.mkdir()
        out = design / 'bind.json'
        out.write_text('{}\n', encoding='utf-8')  # the other session's draft
        with patch.object(cli_common, 'output_target', return_value=out), self.assertRaises(FileExistsError) as caught:
            cli_common.write_output_bytes(out, b'{}\n', self.project)
        self.assertEqual(str(caught.exception), f'output already exists: {out}')
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch('inspan.cli.check.precheck_outputs'), redirect_stdout(stdout), redirect_stderr(stderr):
            code = cli.main(['implementation-check', chg, '--suggest-out', str(out), '--project', str(self.project)])
        error = json.loads(stderr.getvalue())['error']
        self.assertEqual((code, error['code']), (2, 'OUTPUT_WRITE_FAILED'))
        self.assertRegex(error['message'], r'^output already exists: .*bind\.json; --suggest-out writes a new file and '
                                           r"never overwrites a draft: name another file \(the one that is there may be "
                                           r"another session's draft")
        self.assertEqual(out.read_text(encoding='utf-8'), '{}\n', 'the draft that was there is kept')
        self.assertEqual(json.loads(stdout.getvalue())['suggestedProposal']['output'], None, 'the check is still reported')

    def test_the_change_sets_that_owe_code_are_one_judgement_and_a_bounded_list(self):
        """`code_debts`: the Nodes that owe code as open-items `coverage` judges them, each with the newest completed
        ChangeSet that changed it, grouped by ChangeSet newest first. `draft_change` picks the newest implementation
        change while no other ChangeSet owes code, and none when another one does (one that is not the newest, or
        two or more): `open_choice` then says what to choose from. `owing_text` names at most OWING_SHOWN of them,
        three Nodes each, a title cut short."""
        self.manage()
        ux, arc = self.change('n_ux_005', 'flow'), self.change('n_arc_008', 'api')
        with project_access(self.project, mode='read') as root:
            snapshot = read_snapshot(root)
            query = check_model(snapshot)[0]
            records = completed_changes(root, snapshot)
            debts = code_debts(query, {'roots': ['.'], 'lifecycles': ['draft', 'review', 'approved']}, records)
        self.assertEqual([(node['key'], node['layer'], node['changeSetId']) for node in debts['nodes']],
                         [('UX-005', 'L3', ux), ('ARC-008', 'L4', arc)], 'by layer and key; FEAT-012 has its code')
        self.assertEqual(sorted((entry['changeSetId'], [node['key'] for node in entry['nodes']]) for entry in debts['changeSets']),
                         sorted([(ux, ['UX-005']), (arc, ['ARC-008'])]))
        self.assertEqual([entry['changeSetId'] for entry in debts['changeSets']],
                         [record['id'] for record in records if record['id'] in (ux, arc)], 'newest first')
        self.assertEqual(draft_change(debts, 'chg_latest'), (None, debts['changeSets']), 'two owe code: none is picked')
        one = {'nodes': debts['nodes'][:1], 'changeSets': debts['changeSets'][:1]}
        owes, node = one['changeSets'][0]['changeSetId'], one['changeSets'][0]['nodes'][0]
        self.assertEqual(draft_change(one, owes), (owes, []), 'the newest one alone owes code: it is picked')
        self.assertEqual(draft_change(one, 'chg_latest'), (None, one['changeSets']),
                         'an older one owes code: the file may be its code or the newest work\'s, so none is picked')
        self.assertEqual(open_choice(one['changeSets'], 'chg_latest'),
                         f"still owing code: {owes} ({node['key']} {node['title']}); the newest "
                         'ChangeSet that changed an implementation-layer Node, chg_latest, owes none')
        self.assertEqual(open_choice(one['changeSets'], owes, total=3),
                         f"still owing code: {owes} ({node['key']} {node['title']}) and 2 more")
        self.assertEqual(draft_change({'nodes': [], 'changeSets': []}, 'chg_latest'), ('chg_latest', []))
        self.assertEqual(draft_change({'nodes': [], 'changeSets': []}, None), (None, []), 'a drift draft registers the file')
        sets = [{'changeSetId': f'chg_{number}', 'nodes': [{'key': f'FEAT-{number:03d}', 'title': 'T' * 50}] * 4}
                for number in range(OWING_SHOWN + 2)]
        text = owing_text(sets, [{'key': 'UX-001', 'title': 'Home'}])
        self.assertEqual((text.count('chg_'), text.count('FEAT-000 '), text.count(' and 1 more)')), (OWING_SHOWN, 3, OWING_SHOWN))
        self.assertTrue(text.startswith(f"chg_0 (FEAT-000 {'T' * 39}…, "), text)
        self.assertTrue(text.endswith(' and 3 more'), 'two ChangeSets and the Node no ChangeSet changed are counted')
        self.assertEqual(owing_text([], [{'key': 'UX-001', 'title': 'Home'}]),
                         'UX-001 Home (no completed ChangeSet changed it)')

    def test_node_coverage_is_the_one_judgement_of_the_code_a_node_has(self):
        """implementation-check, the overview report and the GUI's marks all read node_coverage: a file with a
        condition is never code, consuming is not building, `confirmed_only` drops suggested bindings (all, or
        those of the named relations) and `lifecycles` selects the Nodes."""
        self.app_file('src/draft.py', b'x = 1\n')
        self.register([binding('n_arc_008', status='suggested'), binding('n_ux_005', relation='consumes')],
                      path='src/draft.py', suffix='draft')

        def coverage(*args, **kwargs):
            with project_access(self.project, mode='read') as root:
                query = check_model(read_snapshot(root))[0]
                return query, node_coverage(query, *args, **kwargs)

        query, found = coverage(DEFAULT_LAYERS)
        self.assertEqual(set(found), set(query.nodes))
        spec = found['n_feat_012']
        self.assertEqual({key: spec[key] for key in ('expects', 'implements', 'verifies', 'code', 'missing')},
                         {'expects': {'implements': True, 'verifies': True}, 'implements': ['src/feature.py'],
                          'verifies': ['tests/test_feature.py'], 'code': True, 'missing': []})
        self.assertEqual(sorted((a['path'], b['relation']) for a, b in spec['bound']),
                         [('src/feature.py', 'implements'), ('tests/test_feature.py', 'verifies')])
        self.assertEqual((found['n_arc_008']['implements'], found['n_arc_008']['missing']), (['src/draft.py'], []),
                         'a suggested binding counts unless confirmed_only says otherwise')
        consumed = found['n_ux_005']
        self.assertEqual((consumed['code'], consumed['missing'], len(consumed['bound'])), (False, ['implements'], 1))
        self.assertEqual(found['n_dom_002']['expects'], {'implements': False, 'verifies': False})
        for confirmed_only in (True, ('implements',)):
            strict = coverage(DEFAULT_LAYERS, confirmed_only=confirmed_only)[1]['n_arc_008']
            self.assertEqual((strict['implements'], strict['code'], strict['missing']), ([], False, ['implements']))
            self.assertEqual(strict['suggestedOnly'], {'code': True, 'verifies': False}, 'only the status keeps it out')
        self.assertEqual({found[nid]['suggestedOnly']['code'] for nid in found}, {False}, 'nothing is left out')
        self.assertEqual(coverage(DEFAULT_LAYERS, confirmed_only=True)[1]['n_ux_005']['suggestedOnly'],
                         {'code': False, 'verifies': False}, 'a consumer would not count if it were confirmed')
        self.assertEqual(coverage(DEFAULT_LAYERS, confirmed_only=('verifies',))[1]['n_arc_008']['missing'], [])
        self.assertEqual(coverage(['L1'])[1]['n_dom_002']['missing'], ['implements'], 'layers decide who needs code')
        lifecycle = query.nodes['n_feat_012']['lifecycle']
        self.assertEqual(set(coverage(DEFAULT_LAYERS, lifecycles=(lifecycle,))[1]),
                         {nid for nid, node in query.nodes.items() if node['lifecycle'] == lifecycle})
        self.assertEqual(coverage(DEFAULT_LAYERS, lifecycles=())[1], {})
        self.commit_ops([self.update_op(self.tests, [{'op': 'add', 'path': '/condition',
                                                     'value': {'state': 'stale', 'reason': 'known outdated test'}}])],
                        'stale_test')
        stale = coverage(DEFAULT_LAYERS)[1]['n_feat_012']
        self.assertEqual((stale['verifies'], stale['missing'], stale['code'], len(stale['bound'])),
                         ([], ['verifies'], True, 2), 'a dead or stale file is bound, but is not test code')

    def test_node_verification_confirms_code_only_with_current_observations_and_a_passing_current_run(self):
        chg = self.change('n_feat_012', 'verified')
        self.observe(self.code, self.tests)
        self.record_run(chg, exit_code=1, passed=0, failed=1)
        self.assertEqual(verification(self.project, 'n_feat_012')['implementation']['gaps'], ['test_failed'])
        run = self.record_run(chg, finished='2026-10-27T10:00:09Z')
        self.assertEqual(verification(self.project, 'n_feat_012')['implementation'],
                         {'state': 'confirmed', 'gaps': [], 'files': 1, 'staleFiles': 0,
                          'run': {'id': run['id'], 'outcome': 'passed', 'freshness': 'current'}})
        self.app_file('tests/test_feature.py', b'def test_add(): changed\n')
        self.observe(self.tests)
        self.assertEqual(verification(self.project, 'n_feat_012')['implementation']['gaps'], ['test_stale'],
                         'a run bound to test code that was observed again no longer vouches for it')
        self.app_file('src/feature.py', b'def add(): changed\n')
        self.assertEqual(verification(self.project, 'n_feat_012')['implementation']['gaps'],
                         ['stale_observation', 'test_stale'])

    def test_stale_observations_name_the_commands_that_record_them(self):
        base = self.git_base()
        chg = self.change('n_feat_012', 'next')
        self.app_file('src/feature.py', b'def add(): implemented\n')
        report = implementation_check(self.project, chg, base=base)
        self.assertEqual(report['next'], [f'inspan artifact-observation record {self.code}'])
        self.assertEqual(implementation_check(self.project, chg, base=base, project_arg='app')['next'],
                         [f'inspan artifact-observation record {self.code} --project app'],
                         'a check made with --project prints commands that work from the same folder')
        self.observe(self.code)
        self.assertNotIn('next', implementation_check(self.project, chg, base=base))

    def test_cli_exit_code_follows_completeness(self):
        base = self.git_base()
        chg = self.change('n_feat_012', 'cli')
        run = lambda: subprocess.run([*CLI, 'implementation-check', chg, '--base', base, '--project', str(self.project)],
                                     capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.app_file('src/feature.py', b'def add(): implemented\n')
        incomplete = run()
        self.assertEqual(incomplete.returncode, 1, incomplete.stderr)
        self.assertEqual(json.loads(incomplete.stdout)['status'], 'incomplete')
        self.app_file('tests/test_feature.py', b'def test_add(): asserts\n')
        self.observe(self.code, self.tests)
        complete = run()
        self.assertEqual(complete.returncode, 0, complete.stderr)


def rule_content(limit):
    return {'description': '주문 합계 한도', 'states': ['open', 'placed'],
            'transitions': [{'from': 'open', 'to': 'placed', 'condition': '합계가 한도 이하'}],
            'rules': [f'한 주문의 합계는 {limit:,}원을 넘을 수 없다.']}


class TransitiveImpactTests(DriftCase):
    """An L1 rule change is complete only when the code of its implementation-layer candidates followed it:
    each bound file changed, or the candidate has a current no_change/addressed impact review."""

    def setUp(self):
        super().setUp()
        self.app_file('src/order_limit.py', b'ORDER_LIMIT = 30_000\n')
        self.app_file('tests/test_order_limit.py', b'def test_limit(): assert ORDER_LIMIT == 30_000\n')
        node = lambda name, layer, kind, title, content: {
            'opId': f'op_{name}', 'action': 'create_node', 'tempId': f'tmp:{name}', 'basis': 'user_explicit',
            'reason': 'Order limit fixture', 'node': {'layer': layer, 'type': kind, 'title': title, 'content': content}}
        link = lambda name, source, target: {'opId': f'op_{name}', 'action': 'link_nodes', 'from': source, 'to': target,
                                             'type': 'depends_on', 'basis': 'user_explicit', 'reason': 'Order limit fixture'}
        _, meta, _ = self.commit_ops([
            node('rule', 'L1', 'domain_rule', '주문 한도', rule_content(30_000)),
            node('check', 'L5', 'engineering_rule', '주문 한도 검사', {'description': '합계를 한도와 비교한다.'}),
            node('spec', 'L6', 'feature_spec', '한도 초과 주문 거절', {'description': '한도를 넘는 주문을 거절한다.'}),
            link('check_rule', 'tmp:check', 'tmp:rule'), link('spec_check', 'tmp:spec', 'tmp:check'),
            create_op('src/order_limit.py', [binding('tmp:check')], name='code'),
            create_op('tests/test_order_limit.py', [binding('tmp:spec', relation='verifies')], name='tests'),
        ], 'order_limit')
        ids = meta['temporaryIds']
        self.rule, self.check, self.spec = ids['tmp:rule'], ids['tmp:check'], ids['tmp:spec']
        self.code, self.tests = ids['tmp:code'], ids['tmp:tests']
        query = ModelQuery(self.project)
        self.edges = {(e['from'], e['to']): e['id'] for e in query.get_edges(self.check) + query.get_edges(self.spec)}
        self.observe(self.code, self.tests)
        self.init_git()
        self.base = self.git_commit()

    def set_limit(self, limit, suffix):
        node = ModelQuery(self.project).get_node(self.rule)
        op = {'opId': 'op_limit', 'action': 'update_node', 'basis': 'user_explicit', 'reason': f'한도 {limit:,}원',
              'nodeId': self.rule, 'expectedRevision': node['revision'],
              'changes': [{'op': 'replace', 'path': '/content/rules/0', 'value': rule_content(limit)['rules'][0]}]}
        change, _, _ = self.commit_ops([op], suffix)
        return change['id']

    def observe(self, *artifact_ids, **why):
        for aid in artifact_ids:
            record_artifact_observation(self.project, aid, **why, outside=None)

    def review(self, chg, node_id, disposition='no_change'):
        request = prepare_impact_review(self.project, chg, node_id)
        request['assessment'] = assessment(disposition)
        return record_impact_review(self.project, request)['record']

    def check_report(self, chg, **kwargs):
        return implementation_check(self.project, chg, base=self.base, **kwargs)

    def missing(self, report):
        return sorted((i['path'], i['nodeId']) for i in report['items'] if i['kind'] == 'unaddressed_impact')

    def test_rule_change_with_unchanged_code_is_incomplete_until_a_current_review_and_again_once_stale(self):
        chg = self.set_limit(40_000, 'limit_40k')
        before = self.snapshot()
        report = self.check_report(chg)
        self.assertEqual(before, self.snapshot(), 'the check is read-only')
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual(self.missing(report), [('src/order_limit.py', self.check), ('tests/test_order_limit.py', self.spec)])
        self.assertEqual(report['summary']['errors'], 2)
        code, = [i for i in report['items'] if i['path'] == 'src/order_limit.py']
        self.assertEqual((code['severity'], code['artifactId'], code['relations'], code['layer']),
                         ('error', self.code, ['implements'], 'L5'))
        self.assertEqual(code['cause'], {'nodeId': self.rule, 'key': ModelQuery(self.project).get_node(self.rule)['key'],
                                         'layer': 'L1'})
        self.assertEqual(code['edgePath'], [{'nodeId': self.check, 'edgeId': self.edges[(self.check, self.rule)],
                                             'toNodeId': self.rule}])
        self.assertEqual((code['review']['state'], code['review']['accepted']), ('unreviewed', False))
        out = code['next'][0].rsplit(' ', 1)[-1]
        self.assertRegex(out, rf'^review-{self.check}-[0-9a-f]{{12}}\.json$')
        self.assertEqual(code['next'], [f'inspan impact-review prepare {chg} {self.check} --out {out}',
                                        f'inspan impact-review record {out}'])
        spec, = [i for i in report['items'] if i['path'] == 'tests/test_order_limit.py']
        self.assertEqual([hop['edgeId'] for hop in spec['edgePath']],
                         [self.edges[(self.spec, self.check)], self.edges[(self.check, self.rule)]],
                         'the path runs from the candidate to the changed rule')
        scope = report['impactScope']
        self.assertEqual((scope['status'], [n['nodeId'] for n in scope['designNodes']]), ('checked', [self.rule]))
        self.assertEqual(scope['counts'], {'candidates': 2, 'files': 2, 'changed': 0, 'reviewed': 0, 'missing': 2})

        first = self.review(chg, self.check)
        self.review(chg, self.spec)
        report = self.check_report(chg)
        self.assertEqual((report['status'], report['items']), ('complete', []))
        self.assertEqual([f['state'] for c in report['impactScope']['candidates'] for f in c['files']], ['reviewed', 'reviewed'])
        review = next(c for c in report['impactScope']['candidates'] if c['nodeId'] == self.check)['review']
        self.assertEqual((review['state'], review['disposition'], review['recordId'], review['accepted']),
                         ('current', 'no_change', first['id'], True))

        self.set_limit(50_000, 'limit_50k')  # another change to the rule leaves both reviews of the first one stale
        report = self.check_report(chg)
        self.assertEqual(report['status'], 'incomplete')
        self.assertEqual(self.missing(report), [('src/order_limit.py', self.check), ('tests/test_order_limit.py', self.spec)])
        stale = next(i for i in report['items'] if i['nodeId'] == self.check)
        self.assertEqual((stale['review']['state'], stale['review']['accepted'], stale['review']['recordId']),
                         ('stale', False, first['id']))
        self.assertIn('design_context_changed', stale['review']['staleReasons'])
        self.assertNotIn(out, stale['next'][0], 'the next review round prepares into a new file')

    def test_a_changed_file_is_done_without_a_review_and_still_needs_a_current_observation(self):
        chg = self.set_limit(40_000, 'limit_40k')
        self.app_file('src/order_limit.py', b'ORDER_LIMIT = 40_000\n')
        report = self.check_report(chg)
        self.assertEqual(self.missing(report), [('tests/test_order_limit.py', self.spec)])
        self.assertIn(('stale_observation', 'src/order_limit.py'), rules(report))
        files = {f['path']: f['state'] for c in report['impactScope']['candidates'] for f in c['files']}
        self.assertEqual(files, {'src/order_limit.py': 'changed', 'tests/test_order_limit.py': 'missing'})
        self.observe(self.code)  # bytes changed too: no review or reason needed to re-observe
        self.app_file('tests/test_order_limit.py', b'def test_limit(): assert ORDER_LIMIT == 40_000\n')
        self.observe(self.tests)
        report = self.check_report(chg)
        self.assertEqual((report['status'], report['items']), ('complete', []))
        self.assertEqual(report['impactScope']['counts'], {'candidates': 2, 'files': 2, 'changed': 2, 'reviewed': 0, 'missing': 0})

    def test_only_a_current_no_change_or_addressed_review_settles_a_candidate(self):
        chg = self.set_limit(40_000, 'limit_40k')
        self.review(chg, self.check, 'review_required')
        self.review(chg, self.spec, 'change_required')
        report = self.check_report(chg)
        self.assertEqual(len(self.missing(report)), 2)
        self.assertEqual({i['review']['disposition'] for i in report['items']}, {'review_required', 'change_required'})
        latest = self.review(chg, self.check)  # a later no_change supersedes the earlier record
        self.assertEqual(self.missing(self.check_report(chg)), [('tests/test_order_limit.py', self.spec)])
        # The cited review also lets the unchanged file be re-observed against the new design.
        record = record_artifact_observation(self.project, self.code,
                                             impact_review=latest['id'], outside=None)['record']
        self.assertEqual(record['designChange']['impactReview']['id'], latest['id'])
        self.assertEqual(get_artifact_status(self.project, self.code)['state'], 'current')

    def test_an_implementation_layer_change_keeps_only_its_direct_checks(self):
        node = ModelQuery(self.project).get_node(self.check)
        change, _, _ = self.commit_ops([{
            'opId': 'op_check', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'wording',
            'nodeId': self.check, 'expectedRevision': node['revision'],
            'changes': [{'op': 'replace', 'path': '/title', 'value': '주문 합계 한도 검사'}]}], 'check_only')
        report = self.check_report(change['id'])
        self.assertEqual((report['status'], report['items']), ('complete', []),
                         'the L6 candidate of an L5 change is not required to change')
        self.assertEqual(report['impactScope'], {'status': 'not_applicable', 'designNodes': [], 'candidates': [],
                                                 'counts': {'candidates': 0, 'files': 0, 'changed': 0, 'reviewed': 0,
                                                            'missing': 0}})

    def test_a_mixed_change_requires_every_implementation_layer_candidate(self):
        self.app_file('tests/test_status.py', b'def test_status(): ...\n')
        _, meta, _ = self.commit_ops([
            {'opId': 'op_status', 'action': 'create_node', 'tempId': 'tmp:status', 'basis': 'user_explicit', 'reason': 'fixture',
             'node': {'layer': 'L6', 'type': 'feature_spec', 'title': '상태 API 시험', 'content': {'description': 'API'}}},
            {'opId': 'op_status_link', 'action': 'link_nodes', 'from': 'tmp:status', 'to': 'n_arc_008', 'type': 'depends_on',
             'basis': 'user_explicit', 'reason': 'fixture'},
            create_op('tests/test_status.py', [binding('tmp:status', relation='verifies')], name='status_tests')],
            'status_spec')
        status = meta['temporaryIds']['tmp:status']
        self.observe(meta['temporaryIds']['tmp:status_tests'])
        self.base = self.git_commit()
        query = ModelQuery(self.project)
        rule, arc, check = (query.get_node(n) for n in (self.rule, 'n_arc_008', self.check))
        update = lambda node, suffix, change: {
            'opId': f'op_{suffix}', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'mixed change',
            'nodeId': node['id'], 'expectedRevision': node['revision'], 'changes': [change]}
        change, _, _ = self.commit_ops([
            update(rule, 'rule', {'op': 'replace', 'path': '/content/rules/0', 'value': rule_content(40_000)['rules'][0]}),
            update(arc, 'arc', {'op': 'replace', 'path': '/title', 'value': '사건 상태 변경 API v2'}),
            update(check, 'check', {'op': 'replace', 'path': '/title', 'value': '주문 합계 한도 검사'})], 'mixed')
        report = self.check_report(change['id'])
        self.assertIn(status, {i['nodeId'] for i in change['impacts']})
        candidates = {c['nodeId']: c for c in report['impactScope']['candidates']}
        self.assertEqual(set(candidates), {self.spec, status},
                         'a change outside the implementation layers owns every implementation-layer candidate; '
                         'the changed L5 Node keeps its direct checks')
        self.assertEqual([hop['toNodeId'] for hop in candidates[self.spec]['edgePath']], [self.check, self.rule],
                         'the path passes the changed L5 Node on the way to the rule')
        self.assertEqual(candidates[status]['cause'], {'nodeId': 'n_arc_008', 'key': 'ARC-008', 'layer': 'L4'},
                         'reached only from the changed L4 API: that Node is the cause')
        self.assertEqual([hop['toNodeId'] for hop in candidates[status]['edgePath']], ['n_arc_008'])
        self.assertEqual(self.missing(report), [('tests/test_order_limit.py', self.spec), ('tests/test_status.py', status)])

    def test_a_new_rule_linked_in_the_same_change_is_the_cause_of_the_relation_candidates(self):
        query = ModelQuery(self.project)
        change, meta, _ = self.commit_ops([
            {'opId': 'op_rule2', 'action': 'create_node', 'tempId': 'tmp:rule2', 'basis': 'user_explicit', 'reason': 'fixture',
             'node': {'layer': 'L1', 'type': 'domain_rule', 'title': '주문 개수 한도', 'content': rule_content(10)}},
            {'opId': 'op_link2', 'action': 'link_nodes', 'from': self.check, 'to': 'tmp:rule2', 'type': 'depends_on',
             'basis': 'user_explicit', 'reason': 'fixture'}], 'new_rule')
        rule2 = meta['temporaryIds']['tmp:rule2']
        link = next(e['id'] for e in ModelQuery(self.project).get_edges(self.check) if e['to'] == rule2)
        self.assertNotIn(link, {e['id'] for e in query.edges.values()})
        report = self.check_report(change['id'])
        candidates = {c['nodeId']: c for c in report['impactScope']['candidates']}
        self.assertEqual(set(candidates), {self.check, self.spec})
        cause = {'nodeId': rule2, 'key': ModelQuery(self.project).get_node(rule2)['key'], 'layer': 'L1'}
        self.assertEqual((candidates[self.check]['cause'], candidates[self.check]['edgePath']),
                         (cause, [{'nodeId': self.check, 'edgeId': link, 'toNodeId': rule2}]),
                         'the changed relation is the last hop')
        self.assertEqual(candidates[self.spec]['cause'], cause)
        self.assertEqual([hop['edgeId'] for hop in candidates[self.spec]['edgePath']],
                         [self.edges[(self.spec, self.check)], link])

    def test_an_unlinked_relation_names_its_edge_without_a_changed_node(self):
        query = ModelQuery(self.project)
        edge = query.get_edge(self.edges[(self.check, self.rule)])
        change, _, _ = self.commit_ops([
            {'opId': 'op_unlink', 'action': 'unlink_nodes', 'edgeId': edge['id'], 'expectedRevision': edge['revision'],
             'basis': 'user_explicit', 'reason': 'the check no longer reads the rule'},
            {'opId': 'op_limit', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'title', 'nodeId': 'n_dom_002',
             'expectedRevision': query.get_node('n_dom_002')['revision'],
             'changes': [{'op': 'replace', 'path': '/title', 'value': 'Another rule'}]}], 'unlink')
        report = self.check_report(change['id'])
        check = next(c for c in report['impactScope']['candidates'] if c['nodeId'] == self.check)
        self.assertEqual(check['edgePath'], [{'nodeId': self.check, 'edgeId': edge['id'], 'toNodeId': self.rule}],
                         'the removed Edge is the path even though its target did not change')
        self.assertIsNone(check['cause'])

    def test_dead_or_stale_files_are_listed_not_required(self):
        self.commit_ops([self.update_op(self.tests, [{'op': 'add', 'path': '/condition',
                                                     'value': {'state': 'stale', 'reason': 'known outdated test'}}])],
                        'stale_test')
        chg = self.set_limit(40_000, 'limit_40k')
        report = self.check_report(chg)
        self.assertEqual(self.missing(report), [('src/order_limit.py', self.check)])
        spec = next(c for c in report['impactScope']['candidates'] if c['nodeId'] == self.spec)
        self.assertEqual((spec['files'], spec['conditioned']), ([], [{'path': 'tests/test_order_limit.py', 'state': 'stale'}]))

    def test_plan_listed_candidates_follow_their_decision(self):
        self.app_file('src/status_api.py', b'def patch_status(): ...\n')
        api, _, _ = self.register([binding('n_arc_008')], path='src/status_api.py', suffix='status_api')
        self.app_file('src/limits_ui.py', b'LIMIT_TEXT = "30,000"\n')
        ui, _, _ = self.register([binding('n_ux_005')], path='src/limits_ui.py', suffix='limits_ui')
        self.observe(api, ui)
        self.base = self.git_commit()
        node = ModelQuery(self.project).get_node(self.rule)
        plan = self.plan([{'opId': 'op_limit', 'action': 'update_node', 'basis': 'user_explicit', 'reason': '40k',
                           'nodeId': self.rule, 'expectedRevision': node['revision'],
                           'changes': [{'op': 'replace', 'path': '/content/rules/0',
                                        'value': rule_content(40_000)['rules'][0]}]}], 'plan_listed')
        change = compile_proposal(plan, self.project)[0]
        change['impacts'] += [{'nodeId': 'n_arc_008', 'viaEdgeIds': [], 'decision': 'none', 'reason': 'planner: not affected'},
                              {'nodeId': 'n_ux_005', 'viaEdgeIds': [], 'decision': 'review', 'reason': 'planner: shows the limit'}]
        change['impacts'].sort(key=lambda item: item['nodeId'])
        self.apply(prepare_apply(self.project, change))
        report = self.check_report(change['id'])
        candidates = {c['nodeId']: c for c in report['impactScope']['candidates']}
        self.assertNotIn('n_arc_008', candidates, 'a candidate recorded with decision none was not flagged for review')
        self.assertEqual((candidates['n_ux_005']['cause'], candidates['n_ux_005']['edgePath']), (None, []),
                         'a route that reaches no changed Node stays required')
        self.assertIn(('src/limits_ui.py', 'n_ux_005'), self.missing(report))

    def test_an_unreadable_review_history_does_not_settle_its_candidate(self):
        chg = self.set_limit(40_000, 'limit_40k')
        record = self.review(chg, self.check)
        path = self.project / f'reviews/{chg}/{self.check}/{record["id"]}.json'
        path.write_text('{"x": 1}', encoding='utf-8')
        report = self.check_report(chg)
        code, = [i for i in report['items'] if i['path'] == 'src/order_limit.py']
        self.assertEqual(code['review'], {'state': 'unreadable_history', 'disposition': None, 'recordId': None,
                                          'implementationFreshness': None, 'accepted': False,
                                          'error': code['review']['error']}, 'the documented keys, empty')
        self.assertEqual(code['review']['error']['code'], 'INVALID_REVIEW')
        spec, = [i for i in report['items'] if i['path'] == 'tests/test_order_limit.py']
        self.assertEqual(spec['review']['state'], 'unreviewed', 'one damaged chain does not hide the others')

    def tracked_review(self, chg, node_id, artifact_id, **why):
        """A --track-artifacts no_change review: re-observe the unedited file first, then cite that observation."""
        self.observe(artifact_id, **why)
        request = prepare_impact_review(self.project, chg, node_id, track_artifacts=True)
        request['artifactEvidence'] = [{'artifactId': entry['artifactId'],
                                        'observationId': get_artifact_status(self.project, entry['artifactId'])['latestRecord']['id']}
                                       for entry in request['artifactScope']]
        request['assessment'] = assessment()
        return record_impact_review(self.project, request)['record']

    def test_a_damaged_observation_in_a_tracked_scope_leaves_only_that_candidate_unreadable(self):
        chg = self.set_limit(40_000, 'limit_40k')
        self.tracked_review(chg, self.check, self.code, reason='The check reads the limit from configuration')
        self.review(chg, self.spec)
        self.assertEqual(self.check_report(chg)['status'], 'complete')
        latest = get_artifact_status(self.project, self.code)['latestRecord']
        (self.project / f'artifact-observations/{self.code}/{latest["id"]}.json').write_text('{"broken": true}',
                                                                                            encoding='utf-8')
        report = self.check_report(chg)
        self.assertEqual(report['status'], 'incomplete')
        code, = [i for i in report['items'] if i['kind'] == 'unaddressed_impact']
        self.assertEqual((code['nodeId'], code['review']['state'], code['review']['error']['code']),
                         (self.check, 'unreadable_history', 'INVALID_OBSERVATION'))
        spec = next(c for c in report['impactScope']['candidates'] if c['nodeId'] == self.spec)
        self.assertEqual((spec['review']['accepted'], [f['state'] for f in spec['files']]), (True, ['reviewed']))

    def test_a_tracked_review_whose_file_evidence_went_stale_no_longer_settles_its_candidate(self):
        chg = self.set_limit(40_000, 'limit_40k')
        self.tracked_review(chg, self.check, self.code, reason='The check reads the limit from configuration')
        report = self.check_report(chg)
        check = next(c for c in report['impactScope']['candidates'] if c['nodeId'] == self.check)
        self.assertEqual((check['review']['implementationFreshness'], check['review']['accepted']), ('current', True))
        self.commit_ops([self.update_op(self.code, [{'op': 'replace', 'path': '/bindings/0/reason',
                                                     'value': 'Reworded binding'}])], 'reword')
        report = self.check_report(chg)
        code, = [i for i in report['items'] if i['nodeId'] == self.check]
        self.assertEqual((code['review']['state'], code['review']['implementationFreshness'], code['review']['accepted']),
                         ('current', 'stale', False))
        self.assertIn('artifact_scope_changed', code['review']['staleReasons'])

    def test_an_addressed_review_with_a_committed_follow_up_settles_its_candidate(self):
        chg = self.set_limit(40_000, 'limit_40k')
        node = ModelQuery(self.project).get_node(self.check)
        follow, _, _ = self.commit_ops([{
            'opId': 'op_follow', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'follow the rule',
            'nodeId': self.check, 'expectedRevision': node['revision'],
            'changes': [{'op': 'replace', 'path': '/content/description', 'value': '합계를 40,000원 한도와 비교한다.'}]}],
            'follow_up')
        for node_id in (self.check, self.spec):
            request = prepare_impact_review(self.project, chg, node_id)
            request['assessment'] = assessment('addressed', [follow['id']])
            record_impact_review(self.project, request)
        report = self.check_report(chg)
        self.assertEqual((report['status'], report['items']), ('complete', []))
        self.assertEqual(report['impactScope']['counts'], {'candidates': 2, 'files': 2, 'changed': 0, 'reviewed': 2,
                                                           'missing': 0})
        self.assertEqual({c['review']['disposition'] for c in report['impactScope']['candidates']}, {'addressed'})

    def test_a_changed_file_observed_before_a_design_change_gets_a_separate_reasoned_next(self):
        self.app_file('tests/test_order_limit.py', b'def test_limit(): assert ORDER_LIMIT >= 30_000\n')
        self.observe(self.tests)
        self.app_file('src/order_limit.py', b'ORDER_LIMIT = 40_000\n')
        chg = self.set_limit(80_000, 'limit_80k')
        report = self.check_report(chg)
        stale = {i['path']: i['staleReasons'] for i in report['items'] if i['kind'] == 'stale_observation'}
        self.assertEqual(stale, {'src/order_limit.py': ['design_context_changed', 'file_changed'],
                                 'tests/test_order_limit.py': ['design_context_changed']})
        self.assertEqual(report['next'], [
            f'inspan artifact-observation record {self.code}',
            f"inspan artifact-observation record {self.tests} --reason '<what you inspected>'"])

    def test_in_loop_mode_the_design_only_next_names_an_impact_review(self):
        # Loop mode refuses a stated --reason (LOOP_REASON_REFUSED): the next line cites an impact review instead.
        config_path = self.project / 'config.json'
        config = decode_json(config_path.read_bytes())
        config['approval']['deferReview'] = {'maxOpen': 25, 'destructive': 'block'}
        config_path.write_bytes(encode_json(config))
        self.app_file('tests/test_order_limit.py', b'def test_limit(): assert ORDER_LIMIT >= 30_000\n')
        self.observe(self.tests)
        chg = self.set_limit(80_000, 'limit_80k')
        self.assertIn(f"inspan artifact-observation record {self.tests} --impact-review '<IR>'",
                      self.check_report(chg)['next'])

    def test_node_verification_reports_the_recorded_review_and_each_code_gap(self):
        self.assertEqual(verification(self.project, self.rule)['implementation'], {'state': 'not_expected', 'gaps': []},
                         'an L1 rule is outside the implementation layers: no code is expected of it')
        found = verification(self.project, self.check)
        self.assertEqual(found['content'], {'state': 'none'})
        self.assertEqual((found['implementation']['state'], found['implementation']['gaps']), ('no_test', ['no_test']))
        chg = self.set_limit(40_000, 'limit_40k')
        request = prepare_impact_review(self.project, chg, self.check)
        request['assessment'] = assessment('no_change')
        request['assessment']['validation']['semantic'] = {
            'status': 'passed', 'evidence': [{'reference': 'test:read', 'description': 'Read the rule against it'}]}
        review = record_impact_review(self.project, request)['record']
        content = verification(self.project, self.check)['content']
        self.assertEqual((content['state'], content['reviewId'], content['changeSetId']), ('reviewed', review['id'], chg))
        self.assertEqual(verification(self.project, self.check)['implementation']['gaps'], ['stale_observation', 'no_test'],
                         'the rule change left the bound file observed against the old design')
        node = ModelQuery(self.project).get_node(self.check)
        self.commit_ops([{'opId': 'op_retitle', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'rename',
                          'nodeId': self.check, 'expectedRevision': node['revision'],
                          'changes': [{'op': 'replace', 'path': '/title', 'value': '주문 한도 검사 (개정)'}]}], 'retitle')
        self.assertEqual(verification(self.project, self.check)['content']['state'], 'outdated',
                         'a review of an earlier revision does not vouch for the Node as it is now')
        broken = self.project / 'reviews' / 'chg_broken' / self.check
        broken.mkdir(parents=True)
        (broken / 'x.json').write_text('{bad', encoding='utf-8')
        found = verification(self.project, self.check)
        self.assertEqual(found['content']['state'], 'unavailable',
                         'a broken review file makes the badge unreadable, never the whole detail fail')
        self.assertEqual(found['implementation']['gaps'], ['stale_observation', 'no_test'])

    def test_cli_runs_the_printed_review_commands_and_exits_by_completeness(self):
        chg = self.set_limit(40_000, 'limit_40k')
        with tempfile.TemporaryDirectory() as folder:
            run = lambda *args: subprocess.run([*CLI, *args], capture_output=True, text=True, encoding='utf-8',
                                               timeout=60, cwd=folder)
            check = lambda: run('implementation-check', chg, '--base', self.base, '--project', str(self.project))
            incomplete = check()
            self.assertEqual(incomplete.returncode, 1, incomplete.stderr)
            report = json.loads(incomplete.stdout)

            def follow(report):
                for item in [i for i in report['items'] if i['kind'] == 'unaddressed_impact']:
                    prepare, record = item['next']
                    self.assertEqual(shlex.split(prepare)[-2:], ['--project', str(self.project)], prepare)
                    done = run(*shlex.split(prepare)[1:])
                    self.assertEqual(done.returncode, 0, done.stderr)
                    review = Path(folder) / shlex.split(prepare)[shlex.split(prepare).index('--out') + 1]
                    request = json.loads(review.read_text(encoding='utf-8'))
                    request['assessment'] = assessment()
                    review.write_text(json.dumps(request), encoding='utf-8')
                    done = run(*shlex.split(record)[1:])
                    self.assertEqual(done.returncode, 0, done.stderr)
            follow(report)
            complete = check()
            self.assertEqual(complete.returncode, 0, complete.stderr)
            self.assertEqual(json.loads(complete.stdout)['status'], 'complete')
            self.set_limit(50_000, 'limit_50k')  # the reviews go stale: the printed commands work again, as printed
            again = check()
            self.assertEqual(again.returncode, 1, again.stderr)
            follow(json.loads(again.stdout))
            self.assertEqual(check().returncode, 0)


if __name__ == '__main__':
    import unittest
    unittest.main()
