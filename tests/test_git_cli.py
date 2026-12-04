"""Run Git journeys through source or installed CLI, outside the source repository."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
import subprocess

from test_cli import CLI, TemporaryProject
from git_support import GitFixture
from inspan.core.model_store import read_snapshot


# What `inspan guard ci` prints for a project that is not managed (no implementation.managed): the validate step alone.
UNMANAGED_WORKFLOW = """# .github/workflows/inspan-validate.yml: fail a push or pull request whose merged design store has structural errors,
# such as two branches that each created a Node with the same key (repair: inspan repair --check).
# --fail-on warning also fails on warnings.
name: inspan validate
on:
  push:
  pull_request:
jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      # inspan is not on PyPI: install the wheel or checkout your team uses.
      - run: python -m pip install ./path/to/inspan
      - run: inspan validate --project . --fail-on error
"""


class GitCLITests(GitFixture, TemporaryProject):
    def test_status_preserves_platform_filenames_through_utf8_json(self):
        self.execute('init')
        self.init_git(self.directory)
        # Windows paths are Unicode; POSIX permits undecodable raw filename bytes.
        name = 'notes-한글.txt' if os.name == 'nt' else os.fsdecode(b'notes-\xff.txt')
        if os.name == 'nt':
            (self.directory / name).write_bytes(b'fixture')
        else:
            # Git's index can retain these names even on filesystems (APFS)
            # that cannot materialize them in the working tree.
            oid = self.git('hash-object', '-w', '--stdin', input=b'fixture')
            self.git('update-index', '-z', '--index-info',
                     input=b'100644 ' + oid.encode('ascii') + b'\t' + os.fsencode(name) + b'\0')
        before = self.git_bytes()
        result = json.loads(self.execute('git', 'status').stdout)
        self.assertTrue(any(item['path'] == name for item in result['workingTree']['entries']))
        self.assertEqual(self.git_bytes(), before)

    def start(self):
        self.execute('init', '--mode', 'autonomous')
        self.init_git(self.directory)
        proposal = self.save('proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_git_fixture',
            'status': 'ready', 'summary': 'Synthetic Git workflow', 'questions': [], 'operations': [{
                'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:feature',
                'basis': 'user_explicit', 'reason': 'Synthetic fixture', 'node': {
                    'layer': 'L6', 'type': 'feature_spec', 'title': '기록할 기능',
                    'content': {'description': 'A synthetic requirement',
                                'acceptanceCriteria': ['The requirement is recorded']},
                },
            }],
        })
        plan, prepared = self.directory / 'plan.json', self.directory / 'prepared.json'
        self.execute('compile', proposal, '--out', plan)
        self.execute('prepare', plan, '--out', prepared)
        change = json.loads(self.execute('apply', prepared).stdout)['changeSetId']
        self.git_commit()
        return change

    def test_status_record_again_and_links_use_the_installed_core_contract(self):
        change = self.start()
        before, git_before = read_snapshot(self.store), self.git_bytes()
        self.assertEqual(json.loads(self.execute('git', 'status').stdout)['headState'], 'branch')
        result = json.loads(self.execute('git', 'record', change, '--commit', 'HEAD', '--actor', '테스트 실행자').stdout)
        self.assertEqual(result['status'], 'recorded')
        self.assertEqual(result['record']['request']['history']['status'], 'matched')
        self.assertEqual(result['record']['request']['actor'], '테스트 실행자')
        again = json.loads(self.execute('git', 'record', change, '--actor', 'test-only').stdout)
        self.assertEqual((again['status'], again['record']), ('already_recorded', result['record']))
        links = json.loads(self.execute('--project', self.store, 'git', 'links', change).stdout)
        self.assertEqual(len(links['items']), 1)
        self.assertEqual(links['items'][0]['current']['history']['status'], 'matched')
        self.assertEqual(links['implementation'], 'not_checked')
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(self.git_bytes(), git_before)

    def test_invalid_commit_returns_a_structured_error(self):
        change = self.start()
        result = self.execute('git', 'record', change, '--commit=--help', '--actor', 'test-only', code=2)
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'INVALID_COMMIT')
        self.assertEqual(json.loads(self.execute('git', 'links', change).stdout)['items'], [])

    def test_non_git_project_keeps_the_normal_core_available(self):
        self.execute('init')
        result = json.loads(self.execute('git', 'status').stdout)
        self.assertEqual(result['error']['code'], 'NOT_GIT_WORKTREE')
        self.execute('validate')
        self.assertEqual(json.loads(self.execute('list').stdout), [])

    def test_node_links_and_trace_git_flag_are_explicit_opt_ins(self):
        change = self.start()
        request = json.loads(self.execute('git', 'record', change, '--actor', 'journey-actor').stdout)['record']['request']
        default = json.loads(self.execute('trace', change).stdout)
        self.assertNotIn('gitLinks', default)
        traced = json.loads(self.execute('trace', change, '--git').stdout)
        self.assertEqual({key: value for key, value in traced.items() if key != 'gitLinks'}, default)
        self.assertEqual(traced['gitLinks'][0]['commitOid'], request['commitOid'])
        self.assertEqual(traced['gitLinks'][0]['actor'], 'journey-actor')
        self.assertEqual(traced['gitLinks'][0]['current']['history'], 'matched')
        self.assertEqual(traced['gitLinks'][0]['current']['implementation'], 'not_checked')
        node_id = json.loads(self.execute('list').stdout)[0]['id']
        links = json.loads(self.execute('git', 'links', '--node', node_id).stdout)
        self.assertEqual([item['changeSetId'] for item in links['changeSets']], [change])
        self.assertEqual(links['changeSets'][0]['links'], traced['gitLinks'])
        self.assertEqual(json.loads(self.execute('git', 'links', '--node', 'n_missing').stdout)['changeSets'], [])
        self.execute('git', 'links', code=64)
        self.execute('git', 'links', change, '--node', node_id, code=64)

    def test_guard_ci_runs_the_merge_gate_in_a_managed_project_and_validate_alone_otherwise(self):
        """An unmanaged project's workflow is the validate step alone, byte for byte as before; a managed one adds the
        merge gate (`--fail-on merge --no-ledger`: the loop gate plus the person's decisions and the rule hits)."""
        self.execute('init')
        self.init_git(self.directory)
        unmanaged = self.execute('guard', 'ci').stdout
        self.assertEqual(unmanaged, UNMANAGED_WORKFLOW)
        self.assertNotIn('--fail-on merge', unmanaged)
        managed = self.directory / 'managed'
        managed.mkdir()
        self.execute('init', managed, '--preset', 'greenfield')
        out = self.execute('--project', managed / '.inspan', 'guard', 'ci').stdout
        # The merge gate's lag reads the commit before each ChangeSet: the checkout fetches the whole history.
        full = '      - uses: actions/checkout@v4\n        with:\n          fetch-depth: 0\n'
        self.assertTrue(out.startswith(UNMANAGED_WORKFLOW.replace('--project .', '--project managed').replace(
            '      - uses: actions/checkout@v4\n', full)), out)
        self.assertTrue(out.endswith('      - run: inspan open-items --project managed --fail-on merge --no-ledger\n'), out)


class OutsideWorktreeTests(GitFixture, TemporaryProject):
    """A command that finds `.inspan` by searching the parent folders, outside the Git worktree it runs in."""

    def run_in(self, cwd, *args):
        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        return subprocess.run([*CLI, *map(str, args)], cwd=cwd, env=env, text=True, encoding='utf-8',
                              capture_output=True, timeout=60)

    def proposal(self, name):
        return self.save(f'{name}.proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_{name}', 'status': 'ready',
            'summary': 'Synthetic design change', 'questions': [], 'operations': [{
                'opId': 'op_create', 'action': 'create_node', 'tempId': 'tmp:feature', 'basis': 'user_explicit',
                'reason': 'Synthetic fixture', 'node': {
                    'layer': 'L6', 'type': 'feature_spec', 'title': f'Feature {name}', 'summary': 'A synthetic feature.',
                    'content': {'description': 'A synthetic requirement', 'acceptanceCriteria': ['It is recorded']}}}]})

    def test_a_write_command_warns_when_the_model_it_found_is_outside_the_worktree_it_runs_in(self):
        """A Git worktree nested in the application (`.claude/worktrees/<name>`) has no `.inspan` while the design is
        not committed, so the search goes up to the main checkout's model: a write command says so on stderr, in one
        line, and still runs. A read command, --project, the application folder and its own subfolders, a project
        outside Git and a worktree that holds its own `.inspan` get no warning."""
        (self.directory / '.gitignore').write_text('.claude/\n', encoding='utf-8')
        (self.directory / 'src').mkdir()
        self.execute('init', '--preset', 'greenfield')
        first = json.loads(self.execute('change', self.proposal('one'), '--format', 'json',
                                        cwd=self.directory / 'src').stdout)['changeSetId']  # no Git at all: stderr is empty
        self.init_git(self.directory)
        self.git('add', 'app.py', '.gitignore')
        self.git('commit', '-q', '-m', 'Application without its design')
        nested = self.directory / '.claude' / 'worktrees' / 'agent-x'
        self.git('worktree', 'add', '-q', '-b', 'agent-x', nested)
        before = read_snapshot(self.store)
        ran = self.run_in(nested, 'change', self.proposal('two'))
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(len(ran.stderr.splitlines()), 1, ran.stderr)
        warning = json.loads(ran.stderr)['warning']
        self.assertEqual(warning['code'], 'PROJECT_OUTSIDE_WORKTREE')
        self.assertEqual(warning['message'], (
            f'{self.store} was found by searching the parent folders and is outside the Git worktree of the current '
            f'folder ({nested}): this command works on that model and on the files of {self.directory}, not on the '
            'files of this worktree. This worktree has no .inspan of its own (most likely the design is not committed '
            'on its branch): link the code written here after the merge, in that checkout, or name a model with '
            '--project'))
        self.assertNotEqual(read_snapshot(self.store), before, 'the command ran on the model it found')
        self.assertFalse((nested / '.inspan').exists())
        # A command that writes only an output file is a write command too; one that reads is not.
        draft = self.directory / 'design' / 'bind-nested.proposal.json'
        ran = self.run_in(nested, 'implementation-check', first, '--suggest-out', draft)
        self.assertEqual(json.loads(ran.stderr.splitlines()[0])['warning']['code'], 'PROJECT_OUTSIDE_WORKTREE')
        for args in (('open-items',), ('implementation-check', first), ('log',)):
            self.assertEqual(self.run_in(nested, *args).stderr, '', args)
        # --project names the model: the caller chose it.
        ran = self.run_in(nested, 'implementation-check', first, '--suggest-out',
                          self.directory / 'design' / 'bind-named.proposal.json', '--project', self.directory)
        self.assertEqual(ran.stderr, '')
        # The application folder and a folder below it are in the worktree that holds the model.
        for cwd, name in ((self.directory, 'here'), (self.directory / 'src', 'below')):
            ran = self.run_in(cwd, 'implementation-check', first, '--suggest-out',
                              self.directory / 'design' / f'bind-{name}.proposal.json')
            self.assertEqual(ran.stderr, '', cwd)
        # Once the design is committed and merged, the nested worktree holds its own `.inspan`.
        self.git('add', '.inspan')
        self.git('commit', '-q', '-m', 'Design')
        self.git('merge', '-q', 'main', cwd=nested)
        (nested / 'design').mkdir()
        ran = self.run_in(nested / 'design', 'implementation-check', first, '--suggest-out', 'bind-own.proposal.json')
        self.assertEqual(ran.stderr, '')
        self.assertTrue((nested / 'design' / 'bind-own.proposal.json').is_file(), 'drafted from its own model and files')
