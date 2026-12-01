"""A PyPI release reuses Core CI only when its tested inputs are unchanged."""
import _paths  # noqa: F401
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('check_release_ci', ROOT / 'tools' / 'check_release_ci.py')
release_ci = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release_ci)
REPOSITORY = 'JiHong88/inspan'


def workflow_paths(source, event):
    """Read the deliberately explicit, quoted paths in one workflow event."""
    section = re.search(r'^  ' + re.escape(event) + r':[^\n]*\n(.*?)(?=^  [a-z_]+:|^\S|\Z)',
                        source, flags=re.MULTILINE | re.DOTALL)
    if section is None or '    paths:\n' not in section.group(1):
        raise AssertionError(f'{event} must have an explicit paths list')
    entries = re.findall(r'^      - ([\'"])(.*?)\1\s*$', section.group(1), flags=re.MULTILINE)
    return [value for _, value in entries]


class ReleaseCIWorkflowTests(unittest.TestCase):
    def test_github_query_includes_the_latest_run_regardless_of_result(self):
        payload = {'workflow_runs': []}
        response = subprocess.CompletedProcess([], 0, stdout=json.dumps(payload))
        with patch.object(release_ci.subprocess, 'run', return_value=response) as run:
            self.assertEqual(release_ci.github_runs(REPOSITORY), payload)
        argv = run.call_args.args[0]
        self.assertEqual(argv[:2], ['gh', 'api'])
        endpoint = urlsplit(argv[2])
        self.assertEqual(endpoint.path, f'repos/{REPOSITORY}/actions/workflows/core.yml/runs')
        self.assertEqual(parse_qs(endpoint.query), {'branch': ['main'], 'per_page': ['1']})

    def test_both_core_events_use_exactly_the_release_gate_inputs(self):
        source = (ROOT / '.github/workflows/core.yml').read_text(encoding='utf-8')
        expected = list(release_ci.CORE_INPUT_PATHS)
        self.assertTrue(expected)
        self.assertEqual(len(expected), len(set(expected)))
        for event in ('push', 'pull_request'):
            with self.subTest(event=event):
                self.assertCountEqual(workflow_paths(source, event), expected)

    def test_publication_checks_the_release_gate_with_full_git_history(self):
        source = (ROOT / '.github/workflows/publish.yml').read_text(encoding='utf-8')
        self.assertIn('fetch-depth: 0', source)
        self.assertIn('python tools/check_release_ci.py', source)


class ReleaseCIGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='inspan-release-ci-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.git('init', '--initial-branch=main')
        self.git('config', 'user.email', 'release-ci@example.invalid')
        self.git('config', 'user.name', 'Release CI test')
        self.write('src/inspan/core/model.py', 'value = 1\n')
        self.write('README.md', 'Project documentation\n')
        self.base = self.commit('Initial product')

    def git(self, *args):
        result = subprocess.run(['git', *args], cwd=self.root, capture_output=True, text=True,
                                encoding='utf-8', check=True)
        return result.stdout.strip()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def commit(self, message):
        self.git('add', '-A')
        self.git('commit', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def run_info(self, sha=None, **changes):
        run = {'head_sha': sha or self.base, 'status': 'completed', 'conclusion': 'success',
               'event': 'push', 'head_branch': 'main', 'head_repository': {'full_name': REPOSITORY},
               'html_url': 'https://github.com/JiHong88/inspan/actions/runs/123'}
        run.update(changes)
        return run

    def check(self, runs, commit='HEAD'):
        fetch = Mock(return_value={'workflow_runs': runs})
        result = release_ci.check_release_ci(self.root, REPOSITORY, commit, fetch_runs=fetch)
        fetch.assert_called_once_with(REPOSITORY)
        self.assertIsInstance(result, dict)
        return result

    def test_success_for_the_exact_tested_commit(self):
        self.check([self.run_info()])

    def test_a_successful_manual_main_run_can_satisfy_the_gate(self):
        self.check([self.run_info(event='workflow_dispatch')])

    def test_readme_guide_and_logo_changes_can_reuse_an_ancestor(self):
        self.write('README.md', 'Install from PyPI\n')
        self.write('README.ko.md', 'PyPI에서 설치합니다.\n')
        self.write('guide/en/getting-started.md', 'Installation guide\n')
        self.write('guide/ko/getting-started.md', '설치 가이드\n')
        self.write('assets/brand/symbol.svg', '<svg/>\n')
        self.commit('Update user documentation and logo')
        self.check([self.run_info()])

    def test_missing_run_is_refused(self):
        with self.assertRaises(release_ci.ReleaseCIError):
            self.check([])

    def test_incomplete_or_unsuccessful_latest_run_is_refused(self):
        states = [('queued', None), ('in_progress', None), ('completed', 'failure'),
                  ('completed', 'cancelled'), ('completed', 'skipped'),
                  ('completed', 'timed_out'), ('completed', 'action_required')]
        for status, conclusion in states:
            with self.subTest(status=status, conclusion=conclusion):
                with self.assertRaises(release_ci.ReleaseCIError):
                    self.check([self.run_info(status=status, conclusion=conclusion)])

    def test_a_failed_latest_run_cannot_fall_back_to_an_older_success(self):
        self.write('README.md', 'Updated text\n')
        head = self.commit('Documentation update')
        with self.assertRaises(release_ci.ReleaseCIError):
            self.check([self.run_info(head, conclusion='failure'), self.run_info()])

    def test_a_running_latest_run_cannot_fall_back_to_an_older_success(self):
        self.write('README.md', 'Updated text\n')
        head = self.commit('Documentation update')
        with self.assertRaises(release_ci.ReleaseCIError):
            self.check([self.run_info(head, status='in_progress', conclusion=None), self.run_info()])

    def test_every_core_input_pattern_requires_fresh_ci_when_changed(self):
        baseline = self.base
        for index, pattern in enumerate(release_ci.CORE_INPUT_PATHS):
            with self.subTest(path=pattern):
                name = pattern[:-2] + 'release-input.txt' if pattern.endswith('/**') else pattern
                self.write(name, f'Changed input {index}\n')
                head = self.commit(f'Change {name}')
                with self.assertRaises(release_ci.ReleaseCIError):
                    self.check([self.run_info(baseline)])
                baseline = head

    def test_deleting_core_input_requires_fresh_ci(self):
        (self.root / 'src/inspan/core/model.py').unlink()
        self.commit('Delete a core module')
        with self.assertRaises(release_ci.ReleaseCIError):
            self.check([self.run_info()])

    def test_renaming_a_core_input_outside_the_filter_requires_fresh_ci(self):
        destination = self.root / 'guide/model.py'
        destination.parent.mkdir()
        (self.root / 'src/inspan/core/model.py').rename(destination)
        self.commit('Move a core file outside source')
        with self.assertRaises(release_ci.ReleaseCIError):
            self.check([self.run_info()])

    def test_identical_core_files_from_a_nonancestor_do_not_count(self):
        tree = self.git('rev-parse', 'HEAD^{tree}')
        unrelated = self.git('commit-tree', tree, '-m', 'Unrelated commit with the same files')
        with self.assertRaises(release_ci.ReleaseCIError):
            self.check([self.run_info(unrelated)])

    def test_missing_or_invalid_tested_commit_is_refused(self):
        for sha in ('not-a-commit', '--help', '0' * 40):
            with self.subTest(sha=sha):
                with self.assertRaises(release_ci.ReleaseCIError):
                    self.check([self.run_info(sha)])

    def test_only_main_push_or_manual_runs_can_satisfy_the_gate(self):
        for changes in ({'event': 'pull_request'}, {'event': 'workflow_run'},
                        {'head_branch': 'feature'}, {'head_branch': None}):
            with self.subTest(changes=changes):
                with self.assertRaises(release_ci.ReleaseCIError):
                    self.check([self.run_info(**changes)])


if __name__ == '__main__':
    unittest.main()
