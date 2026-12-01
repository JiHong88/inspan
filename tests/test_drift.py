"""drift: a read-only report of registered code that may have drifted from the design."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import unittest
import json
from pathlib import Path
import shlex
import subprocess

from git_support import GitFixture
from test_artifact_model import binding
from test_artifact_units import UnitCase, scoped, unit
from test_cli import CLI
from inspan.core.artifact_observation import record_artifact_observation
from inspan.core.query import ModelQuery
from inspan.code.drift import drift_cli_view, drift_report
from inspan.code.git_integration import record_git_link
from inspan.code.git_read import GitError
from inspan.report.open_items import open_items
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.validate_proposal import validate_proposal


def kinds(report):
    return sorted((item['kind'], item['path']) for item in report['items'])


class DriftCase(GitFixture, UnitCase):
    def registered(self):
        self.app_file('src/a.py', b'def create(): ...\n')
        aid, _, _ = self.register([binding()], path='src/a.py', suffix='drift')
        return aid

    def manage(self, **managed):
        """Makes the project a managed one (Config implementation.managed) through a committed update_config."""
        config = ModelQuery(self.project).config
        value = {**config.get('implementation', {}), 'managed': {'roots': ['.'], **managed}}
        self.commit_ops([{'opId': 'op_manage', 'action': 'update_config', 'expectedRevision': config['revision'],
                          'basis': 'user_explicit', 'reason': 'Managed from the start',
                          'changes': [{'op': 'add', 'path': '/implementation', 'value': value}]}],
                        f'manage_{config["revision"]}')

    def touch_node(self, suffix):
        node = ModelQuery(self.project).get_node('n_prd_003')
        op = {'opId': 'op_touch', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'design follow-up',
              'nodeId': 'n_prd_003', 'expectedRevision': node['revision'],
              'changes': [{'op': 'add', 'path': '/content/driftNote', 'value': suffix}]}
        change, _, _ = self.commit_ops([op], suffix)
        return change['id']


class DriftReportTests(DriftCase):
    def test_without_git_reports_observation_state_and_skips_git_sections(self):
        aid = self.registered()
        report = drift_report(self.project, details=True)
        self.assertEqual(kinds(report), [('unobserved', 'src/a.py')])
        self.assertEqual(report['items'][0]['severity'], 'info')
        self.assertEqual((report['status'], report['scope']['git']['status']), ('clean', 'not_available'))
        self.assertEqual(report['scope']['unregistered'], {'status': 'not_checked', 'reason': 'NOT_GIT_WORKTREE'})
        self.assertEqual((report['units']['status'], report['units']['basis']), ('checked', 'source_scan'))
        self.assertEqual(report['units']['files'][0]['scan'], {'state': 'scanned'})
        self.assertEqual([c['name'] for c in report['units']['files'][0]['candidates']], ['create'])
        self.assertEqual(report['suggestedProposal']['operations'][0]['action'], 'update_artifact')
        with self.assertRaises(GitError):
            drift_report(self.project, since='HEAD')
        record_artifact_observation(self.project, aid, outside=None)
        self.assertEqual(drift_report(self.project)['items'], [])
        self.app_file('src/a.py', b'def create(): changed\n')
        changed, = drift_report(self.project)['items']
        self.assertEqual((changed['kind'], changed['severity'], changed['artifactId']), ('changed', 'warning', aid))
        self.assertIn('file_changed', changed['staleReasons'])

    def test_without_git_roots_say_that_unregistered_files_were_not_checked(self):
        """Unregistered files are listed from Git. Outside a worktree a `--root` scan finds nothing, and says why
        instead of reading as a clean scan."""
        self.registered()
        self.app_file('src/b.py', b'never registered\n')
        for roots in (['src'], ['.'], None):
            report = drift_report(self.project, roots=roots)
            self.assertEqual(report['scope']['unregistered'], {'status': 'not_checked', 'reason': 'NOT_GIT_WORKTREE'}, roots)
            self.assertEqual((report['scope']['roots'], report['scope']['git']['reason']), (roots, 'NOT_GIT_WORKTREE'))
            self.assertFalse([i for i in report['items'] if i['kind'] == 'unregistered'])
        view = drift_cli_view(drift_report(self.project, roots=['src']))
        self.assertEqual(view['scope']['unregistered']['status'], 'not_checked', 'the CLI view keeps the scope')
        self.init_git()
        report = drift_report(self.project, roots=['src'])
        self.assertEqual(report['scope']['unregistered'], {'status': 'checked', 'reason': None})
        self.assertEqual([i['path'] for i in report['items'] if i['kind'] == 'unregistered'], ['src/b.py'])

    def test_unregistered_files_default_to_registered_folders_and_roots_widen_the_scan(self):
        self.registered()
        self.init_git()
        self.app_file('src/b.py', b'tracked\n')
        self.app_file('src/sub/c.py', b'nested\n')
        self.app_file('other/d.py', b'elsewhere\n')
        self.git_commit()
        self.app_file('src/new.py', b'untracked\n')
        report = drift_report(self.project)
        self.assertEqual(report['scope']['unregistered'], {'status': 'checked', 'reason': None})
        unregistered = {i['path']: i['tracked'] for i in report['items'] if i['kind'] == 'unregistered'}
        self.assertEqual(unregistered, {'src/b.py': True, 'src/new.py': False})
        self.assertEqual(report['status'], 'drift')
        widened = {i['path'] for i in drift_report(self.project, roots=['src'])['items'] if i['kind'] == 'unregistered'}
        self.assertEqual(widened, {'src/b.py', 'src/new.py', 'src/sub/c.py'})
        everything = {i['path'] for i in drift_report(self.project, roots=['.'])['items'] if i['kind'] == 'unregistered'}
        self.assertIn('other/d.py', everything)
        self.assertFalse(any('.inspan' in p for p in everything))

    def test_a_managed_project_reads_its_roots_by_default_with_or_without_git(self):
        """Config implementation.managed: drift looks for unregistered files under managed.roots, recursively, in
        folders that hold no registered file and outside a Git worktree too. Its code items are the files open-items
        `coverage` lists, and each round's draft is a new Proposal."""
        self.registered()
        for path in ('src/sub/c.py', 'other/d.py', 'tests/test_d.py', 'README.md', 'vite.config.js', 'design/notes.py',
                     'node_modules/pkg/index.js', 'dist/out.js', '.cache/tool.py', 'src/.env'):
            self.app_file(path, b'x = 1\n')
        self.assertEqual(drift_report(self.project)['scope']['unregistered']['status'], 'not_checked', 'not managed')
        self.manage()
        found = lambda report: {i['path']: (i['severity'], i['role'], i['tracked'], i['draft'])
                                for i in report['items'] if i['kind'] == 'unregistered'}
        code = {path: ('warning', role, False, True) for path, role in
                (('other/d.py', 'source'), ('src/sub/c.py', 'source'), ('tests/test_d.py', 'test'))}
        report = drift_report(self.project)
        self.assertEqual((report['status'], report['scope']['roots'], report['scope']['git']['status']),
                         ('drift', ['.'], 'not_available'))
        self.assertEqual(report['scope']['unregistered'],
                         {'status': 'checked', 'reason': None, 'managed': True, 'source': 'filesystem'})
        self.assertEqual(found(report), {**code, 'README.md': ('info', 'doc', False, False),
                                         'vite.config.js': ('info', 'config', False, False)},
                         'implementation.ignore, third-party and generated folders are left out, as for coverage')
        self.assertEqual(report['scope']['hiddenSkipped'], 1, 'src/.env; a hidden folder is not entered on disk')
        self.assertIn('implementation.managed.roots', next(i for i in report['items'] if i['path'] == 'other/d.py')['message'])
        coverage = open_items(self.project)['categories']['coverage']['items']
        self.assertEqual([i['path'] for i in coverage if i['kind'] == 'unmanaged_file'], sorted(code))
        proposal = report['suggestedProposal']
        creates = [op for op in proposal['operations'] if op['action'] == 'create_artifact']
        self.assertEqual([(op['artifact'], op['basis']) for op in creates],
                         [({'path': path, 'bindings': []}, 'inferred') for path in sorted(code)])
        self.assertIn('under implementation.managed.roots', creates[0]['reason'])
        self.assertRegex(proposal['proposalId'], r'^prop_drift_[0-9a-f]{12}$')
        self.assertEqual(validate_proposal(proposal, self.project), [])
        self.commit_ops(proposal['operations'], proposal['proposalId'][5:])
        self.assertFalse([i for i in open_items(self.project)['categories']['coverage']['items'] if i['kind'] == 'unmanaged_file'])
        # The next round is a new Proposal: its ID follows its operations, so it compiles after the first was applied.
        self.app_file('other/e.py', b'x = 1\n')
        second = drift_report(self.project)['suggestedProposal']
        self.assertNotEqual(second['proposalId'], proposal['proposalId'])
        compile_proposal(second, self.project)
        # --root and managed.roots narrow the same list; Git, when there is one, lists the files and knows .gitignore.
        self.assertEqual(sorted(found(drift_report(self.project, roots=['src/']))), [])
        self.assertEqual(sorted(found(drift_report(self.project, roots=['other']))), ['other/e.py'])
        self.manage(roots=['tests', 'other'])
        self.assertEqual((sorted(found(drift_report(self.project))), drift_report(self.project)['scope']['roots']),
                         (['other/e.py'], ['tests', 'other']))
        self.manage()
        self.init_git()
        (self.project.parent / '.gitignore').write_text('other/\n', encoding='utf-8')
        tracked = drift_report(self.project)
        self.assertEqual(tracked['scope']['unregistered'], {'status': 'checked', 'reason': None, 'managed': True, 'source': 'git'})
        self.assertEqual(found(tracked), {'README.md': ('info', 'doc', False, False),
                                          'dist/out.js': ('info', 'generated', False, False),
                                          'vite.config.js': ('info', 'config', False, False)},
                         'other/e.py is ignored by Git; a generated file Git lists is info, never a draft')
        self.assertEqual(tracked['scope']['hiddenSkipped'], 3, '.gitignore, src/.env and .cache/tool.py, which Git lists')
        self.git_commit()
        self.assertEqual({i['tracked'] for i in drift_report(self.project)['items'] if i['kind'] == 'unregistered'}, {True})

    def test_suggested_proposal_registers_unregistered_files_without_inventing_bindings(self):
        self.registered()
        self.init_git()
        self.app_file('src/b.py', b'tracked\n')
        proposal = drift_report(self.project)['suggestedProposal']
        creates = [op['artifact'] for op in proposal['operations'] if op['action'] == 'create_artifact']
        self.assertEqual(creates, [{'path': 'src/b.py', 'bindings': []}])
        self.assertEqual((proposal['proposalId'], proposal['operations'][0]['basis'], proposal['operations'][0]['reason']),
                         ('prop_drift_registration', 'inferred',
                          'drift report: unregistered code file in a folder with registered Artifacts'),
                         'not managed: the draft is what it was')
        self.assertEqual(list(proposal), ['schemaVersion', 'kind', 'proposalId', 'status', 'summary', 'operations', 'questions'])
        self.assertEqual(validate_proposal(proposal, self.project), [])
        compile_proposal(proposal, self.project)

    def test_declared_units_are_checked_against_the_file_text(self):
        self.app_file('src/api.py', b'def create(): ...\ndef cancel(): ...\n\n\ndef test_create(): ...\n')
        aid, _, _ = self.create_units(
            [unit('tmp:create', 'create', kind='symbol'), unit('tmp:gone', 'removed_name', kind='symbol'),
             unit('tmp:case', 'test_create', kind='test'), unit('tmp:route', 'POST /bookings', locator='cancel')],
            [scoped('tmp:create'), scoped('tmp:gone'), scoped('tmp:case', relation='verifies'), scoped('tmp:route')],
            suffix='units', path='src/api.py')
        report = drift_report(self.project)
        missing, = [i for i in report['items'] if i['kind'] == 'missing_unit']
        self.assertEqual((missing['severity'], missing['path'], missing['unit']), ('warning', 'src/api.py',
                                                                                   {'kind': 'symbol', 'name': 'removed_name'}))
        self.assertEqual(report['status'], 'drift')
        states = {u['name']: u['state'] for u in report['units']['files'][0]['units']}
        self.assertEqual(states, {'create': 'found', 'removed_name': 'missing', 'test_create': 'found',
                                  'POST /bookings': 'not_checked'})
        self.assertEqual({k: report['units'][k] for k in ('declared', 'found', 'missing', 'notChecked', 'candidates')},
                         {'declared': 4, 'found': 2, 'missing': 1, 'notChecked': 1, 'candidates': 0},
                         'cancel is the locator of a declared unit and test_create is declared, so nothing is a candidate')
        self.app_file('src/api.py', b'def create(): ...\ndef cancel(): ...\ndef removed_name(): ...\n\n\ndef test_create(): ...\n')
        self.assertFalse([i for i in drift_report(self.project)['items'] if i['kind'] == 'missing_unit'])
        (self.project.parent / 'src/api.py').unlink()
        report = drift_report(self.project)
        self.assertEqual(kinds(report), [('missing', 'src/api.py')], 'an unreadable file is an observation item, not missing units')
        check, = report['units']['files']
        self.assertEqual(check['scan'], {'state': 'unreadable', 'error': 'FILE_MISSING'})
        self.assertEqual({u['state'] for u in check['units']}, {'not_checked'})
        self.assertEqual((report['units']['status'], report['units']['scan']), ('not_checked', {'scanned': 0, 'unsupported': 0, 'unreadable': 1}))
        self.assertIn('could be read', report['units']['reason'])
        self.app_file('src/api.py', b'x = 1\n' * (700 * 1024))
        check, = drift_report(self.project)['units']['files']
        self.assertEqual(check['scan'], {'state': 'unreadable', 'error': 'FILE_TOO_LARGE'}, 'files above 4 MB are not read')

    def test_unit_candidates_become_a_draft_update_that_compiles(self):
        self.app_file('src/api.py', b'def create(): ...\ndef _helper(): ...\nLIMIT = 3\n')
        aid, _, _ = self.create_units([unit('tmp:create', 'create', kind='symbol')], [scoped('tmp:create')],
                                      suffix='units', path='src/api.py')
        self.app_file('tests/test_api.py', b'import unittest\nfrom src.api import create\n\nclass ApiTests(unittest.TestCase):\n'
                                           b'    def test_create(self): ...\n')
        self.register([binding(relation='verifies')], path='tests/test_api.py', suffix='tests')
        self.app_file('docs/notes.md', b'# not source\n')
        self.register([binding()], path='docs/notes.md', suffix='docs')
        report = drift_report(self.project, details=True)
        files = {f['path']: f for f in report['units']['files']}
        self.assertEqual([(c['kind'], c['name']) for c in files['src/api.py']['candidates']], [('symbol', 'LIMIT')],
                         'declared units and private names are not candidates')
        self.assertEqual([(c['kind'], c['name']) for c in files['tests/test_api.py']['candidates']],
                         [('test', 'test_create')], 'the TestCase class is a container, not a unit')
        self.assertEqual(files['docs/notes.md']['scan'], {'state': 'unsupported'})
        self.assertEqual(report['units']['candidates'], 2)
        self.assertEqual(report['units']['status'], 'checked')
        proposal = report['suggestedProposal']
        ops = [op for op in proposal['operations'] if op['action'] == 'update_artifact']
        self.assertEqual([op['changes'][0]['path'] for op in ops], ['/units/-', '/units'],
                         'files with units append; files without units add the list')
        self.assertEqual(ops[0]['changes'][0]['value']['name'], 'LIMIT')
        self.assertEqual(validate_proposal(proposal, self.project), [])
        change, _ = compile_proposal(proposal, self.project)
        self.assertEqual(sum(op['entity'] == 'artifact' for op in change['operations']), 2)
        self.assertNotIn('tmp:', json.dumps(change))
        self.app_file('src/api.py', b''.join(b'def f%d(): ...\n' % i for i in range(60)))
        report = drift_report(self.project, details=True)
        capped = next(f for f in report['units']['files'] if f['path'] == 'src/api.py')
        self.assertEqual((len(capped['candidates']), capped['moreCandidates']), (50, 10))
        self.assertEqual(report['units']['candidates'], 61)
        op = next(op for op in report['suggestedProposal']['operations'] if op.get('artifactId') == aid)
        self.assertEqual(len(op['changes']), 50)
        self.assertIn('first 50 of 60', op['reason'])

    def test_since_reports_code_changes_without_a_git_linked_change_set(self):
        self.registered()
        self.init_git()
        base = self.git_commit()
        self.app_file('src/a.py', b'def create(): edited outside the flow\n')
        self.git_commit()
        report = drift_report(self.project, since=base)
        unlinked, = [i for i in report['items'] if i['kind'] == 'unlinked_change']
        self.assertEqual((unlinked['path'], unlinked['nodeIds']), ('src/a.py', ['n_prd_003']))
        self.assertEqual(report['scope']['since']['linkedChangeSets'], [])
        change_id = self.touch_node('linked')
        commit = self.git_commit()
        record_git_link(self.project, change_id, commit, actor='test-human')
        covered = drift_report(self.project, since=base)
        self.assertFalse([i for i in covered['items'] if i['kind'] == 'unlinked_change'])
        self.assertEqual(covered['scope']['since']['linkedChangeSets'], [change_id])

    def test_since_counts_uncommitted_working_tree_changes(self):
        self.registered()
        self.init_git()
        base = self.git_commit()
        self.app_file('src/a.py', b'uncommitted edit\n')
        report = drift_report(self.project, since=base)
        self.assertIn(('unlinked_change', 'src/a.py'), kinds(report))

    def test_cli_fail_on_warning_and_suggest_out(self):
        self.registered()
        run = lambda *args: subprocess.run([*CLI, 'drift', *args, '--project', str(self.project)],
                                           capture_output=True, text=True, encoding='utf-8', timeout=60)
        clean = run('--fail-on', 'warning')
        self.assertEqual(clean.returncode, 0, clean.stderr)
        self.assertEqual(json.loads(clean.stdout)['status'], 'clean')
        self.init_git()
        self.app_file('src/b.py', b'tracked\n')
        out = self.project.parent / 'drift.proposal.json'
        failing = run('--fail-on', 'warning', '--suggest-out', str(out))
        self.assertEqual(failing.returncode, 1, failing.stderr)
        self.assertEqual(json.loads(out.read_text(encoding='utf-8'))['operations'][0]['artifact']['path'], 'src/b.py')
        printed = json.loads(failing.stdout)
        self.assertNotIn('suggestedProposal', printed, 'the draft goes to the file only, never twice')
        self.assertEqual({k: printed['suggestion'][k] for k in ('createArtifact', 'output', 'next')},
                         {'createArtifact': 1, 'output': str(out), 'next': None})
        # The file is there now: refused before the report, in the words of every --suggest-out, with the fix.
        again = run('--suggest-out', str(out))
        self.assertEqual((again.returncode, again.stdout, json.loads(again.stderr)['error']['code']),
                         (2, '', 'OUTPUT_WRITE_FAILED'))
        self.assertRegex(json.loads(again.stderr)['error']['message'],
                         r'^output already exists: .*drift\.proposal\.json; --suggest-out writes a new file and never '
                         r'overwrites a draft: name another file ')
        plain = run()
        self.assertEqual(plain.returncode, 0)
        printed = json.loads(plain.stdout)
        self.assertNotIn('suggestedProposal', printed)
        self.assertEqual(printed['suggestion']['next'], 'inspan drift --suggest-out drift.proposal.json --project '
                         f'{shlex.quote(str(self.project))} writes the draft Proposal to a new file', 'not managed: as before')
        detailed = json.loads(run('--details').stdout)
        self.assertEqual(detailed['suggestedProposal']['operations'][0]['artifact']['path'], 'src/b.py')
        self.assertIn(('unobserved', 'src/a.py'), kinds(detailed), '--details lists unobserved files')

    def test_the_hint_of_a_managed_project_names_the_draft_open_items_names(self):
        """Config implementation.managed: the `next` of `inspan drift` names the draft file open-items `coverage`
        (and the edit hook) names for the same unregistered files, under <app>/design, and runs as printed."""
        self.registered()
        self.manage()
        self.app_file('lib/b.py', b'x = 1\n')
        app = self.project.parent.resolve()
        plain = subprocess.run([*CLI, 'drift'], cwd=app, capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(plain.returncode, 0, plain.stderr)
        command, rest = json.loads(plain.stdout)['suggestion']['next'].split(' writes ')
        argv = shlex.split(command)
        self.assertEqual(argv[:3], ['inspan', 'drift', '--suggest-out'])
        self.assertEqual(len(argv), 4)
        self.assertRegex(Path(argv[3]).as_posix(), r'^design/register-\d+\.proposal\.json$')
        coverage = open_items(self.project)['categories']['coverage']['items']
        coverage_argv = shlex.split(next(i['next'] for i in coverage if i.get('path') == 'lib/b.py'))
        self.assertEqual(len(coverage_argv), len(argv))
        self.assertEqual(coverage_argv[:3], argv[:3])
        self.assertEqual(Path(coverage_argv[3]), Path(argv[3]))
        written = subprocess.run([*CLI, *argv[1:]], cwd=app, capture_output=True, text=True,
                                 encoding='utf-8', timeout=60)
        self.assertEqual(written.returncode, 0, written.stderr)
        draft = json.loads((app / argv[3]).read_text(encoding='utf-8'))
        self.assertEqual([op['artifact']['path'] for op in draft['operations'] if op['action'] == 'create_artifact'], ['lib/b.py'])

    def test_unobserved_files_fold_into_one_count_unless_details(self):
        aid = self.registered()
        self.app_file('src/c.py', b'def other(): ...\n')
        self.register([binding()], path='src/c.py', suffix='second')
        report = drift_report(self.project)
        self.assertEqual(report['items'], [])
        folded = report['folded']['unobserved']
        self.assertEqual((folded['count'], folded['severity']), (2, 'info'))
        self.assertIn('inspan artifact-observation record --state unobserved.', folded['next'])
        self.assertNotIn('--project', folded['next'])
        # Made with --project (run from outside the app): the printed command keeps it, or it fails as printed.
        hinted = drift_report(self.project, project_arg='my app')['folded']['unobserved']['next']
        self.assertIn("inspan artifact-observation record --state unobserved --project 'my app'.", hinted)
        self.assertEqual(report['summary'], {'warning': 0, 'info': 2}, 'the summary still counts every finding')
        self.assertEqual((report['units']['files'], report['units']['filesOmitted']), ([], 2),
                         'only files with a missing unit or an unreadable scan are listed by default')
        self.assertEqual(report['units']['candidates'], 2)
        self.assertFalse(report['scope']['details'])
        detailed = drift_report(self.project, details=True)
        self.assertEqual(kinds(detailed), [('unobserved', 'src/a.py'), ('unobserved', 'src/c.py')])
        self.assertNotIn('folded', detailed)
        self.assertEqual(len(detailed['units']['files']), 2)
        record_artifact_observation(self.project, aid, outside=None)
        self.assertEqual(drift_report(self.project)['folded']['unobserved']['count'], 1)

    def test_hidden_and_secret_files_never_reach_items_or_the_draft(self):
        self.registered()
        self.init_git()
        for path in ('src/.env', 'src/.env.production', 'src/.env.example', 'src/.cache/x.py', 'src/.npmrc'):
            self.app_file(path, b'SECRET=do-not-read\n')
        self.app_file('src/README.md', b'# notes\n')
        self.app_file('src/package.json', b'{}\n')
        self.app_file('src/logo.png', b'\x89PNG\r\n')
        self.app_file('src/b.py', b'def b(): ...\n')
        self.app_file('src/test_b.py', b'def test_b(): ...\n')
        self.git_commit()
        report = drift_report(self.project, roots=['src'])
        found = {i['path']: (i['severity'], i['role']) for i in report['items'] if i['kind'] == 'unregistered'}
        self.assertEqual(found, {'src/README.md': ('info', 'doc'), 'src/package.json': ('info', 'config'),
                                 'src/logo.png': ('info', 'asset'), 'src/b.py': ('warning', 'source'),
                                 'src/test_b.py': ('warning', 'test')})
        self.assertEqual(report['scope']['hiddenSkipped'], 5, 'the scanner hidden rule: counted, never listed')
        self.assertNotIn('.env', json.dumps(report))
        proposal = report['suggestedProposal']
        self.assertEqual([op['artifact']['path'] for op in proposal['operations'] if op['action'] == 'create_artifact'],
                         ['src/b.py', 'src/test_b.py'], 'only source and test files are drafted, as scan does')
        self.assertNotIn('Read each file', proposal['summary'])
        self.assertEqual(validate_proposal(proposal, self.project), [])

    def test_unrecognised_files_with_a_registered_extension_count_as_code(self):
        self.app_file('lib/a.dart', b'void a() {}\n')
        self.register([], path='lib/a.dart', suffix='dart')
        self.init_git()
        self.app_file('lib/b.dart', b'void b() {}\n')
        self.app_file('lib/data.json', b'{}\n')
        self.git_commit()
        report = drift_report(self.project)
        found = {i['path']: (i['severity'], i['role'], i['draft']) for i in report['items'] if i['kind'] == 'unregistered'}
        self.assertEqual(found, {'lib/b.dart': ('warning', 'asset', True), 'lib/data.json': ('info', 'asset', False)})
        self.assertEqual([op['artifact']['path'] for op in report['suggestedProposal']['operations']
                          if op['action'] == 'create_artifact'], ['lib/b.dart'])

    def test_hidden_rule_is_the_scanner_rule(self):
        from inspan.code.scanner import hidden_path, scan_inventory
        folder = self.project.parent / 'scanned'
        for path in ('.env', '.env.local', '.npmrc', '.eslintrc.json', '.github/workflows/ci.yml', '.agents/skills/a.md',
                     'src/.cache/x.py', 'src/app.py', 'README.md'):
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b'x\n')
        inventory = scan_inventory(folder)
        listed = {f['path'] for f in inventory['files']}
        hidden = {s['path'] for s in inventory['skipped'] if s['reason'] == 'hidden'}
        self.assertEqual({p for p in listed if hidden_path(p)}, set())
        files = {'.env', '.env.local', '.npmrc', '.agents/skills/a.md', 'src/.cache/x.py'}
        self.assertTrue(all(hidden_path(p) for p in files))
        self.assertEqual(hidden, {'.env', '.env.local', '.npmrc', '.agents', 'src/.cache'})
        self.assertEqual(listed, {'.eslintrc.json', '.github/workflows/ci.yml', 'src/app.py', 'README.md'})

    def test_a_hidden_folder_with_a_registered_artifact_stays_open(self):
        from inspan.code.scanner import scan_inventory
        self.app_file('mobile/.maestro/flows/a.py', b'def a(): ...\n')
        inventory = scan_inventory(self.project.parent, rules=['mobile/.maestro/**=test'])
        self.assertIn('mobile/.maestro/flows/a.py', {f['path'] for f in inventory['files']})
        self.register([], path='mobile/.maestro/flows/a.py', suffix='maestro')
        self.init_git()
        for path in ('mobile/.maestro/flows/b.py', 'mobile/.maestro/flows/.env', 'mobile/.maestro/flows/.secretrc',
                     'mobile/.maestro/other/c.py'):
            self.app_file(path, b'x\n')
        self.git_commit()
        report = drift_report(self.project, roots=['mobile'])
        found = {i['path']: (i['severity'], i['draft']) for i in report['items'] if i['kind'] == 'unregistered'}
        self.assertEqual(found, {'mobile/.maestro/flows/b.py': ('warning', True)},
                         'the rule that opened the folder at scan time is not stored; the registration opens it')
        self.assertEqual(report['scope']['hiddenSkipped'], 3, '.env, unknown dotfiles and unopened folders stay hidden')
        self.assertNotIn('.env', json.dumps(report))

    def test_fail_on_warning_ignores_unregistered_config_and_docs(self):
        self.registered()
        self.init_git()
        self.app_file('src/README.md', b'# notes\n')
        self.app_file('src/tsconfig.json', b'{}\n')
        self.git_commit()
        run = subprocess.run([*CLI, 'drift', '--fail-on', 'warning', '--project', str(self.project)],
                             capture_output=True, text=True, encoding='utf-8', timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual((report['status'], report['summary']['warning']), ('clean', 0))
        self.assertEqual(report['suggestion']['createArtifact'], 0)


if __name__ == '__main__':
    import unittest
    unittest.main()


class DriftCliViewTests(unittest.TestCase):
    def test_the_suggestion_hint_keeps_project_and_is_dropped_on_a_failed_write(self):
        report = {'summary': {}, 'suggestedProposal': {'operations': [{'action': 'create_artifact'}]}}
        self.assertEqual(drift_cli_view(report)['suggestion']['next'],
                         'inspan drift --suggest-out drift.proposal.json writes the draft Proposal to a new file')
        self.assertIn("drift.proposal.json --project 'my app' writes", drift_cli_view(report, project_arg='my app')['suggestion']['next'])
        self.assertIsNone(drift_cli_view(report, hint=False)['suggestion']['next'])
        self.assertEqual(drift_cli_view(report, draft='my app/design/register-3.proposal.json')['suggestion']['next'],
                         "inspan drift --suggest-out 'my app/design/register-3.proposal.json' writes the draft Proposal "
                         'to a new file', 'a managed project: the draft file open-items and the edit hook name')
