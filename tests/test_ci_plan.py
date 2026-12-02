"""CI never treats partial/platform smoke coverage as a full release matrix."""
import _paths  # noqa: F401
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('ci_plan', ROOT / 'tools/ci_plan.py')
ci_plan = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ci_plan)


class CoverageTests(unittest.TestCase):
    def test_full_job_names_match_the_release_gate_evidence(self):
        spec = importlib.util.spec_from_file_location('release_gate_for_plan', ROOT / 'tools/check_release_ci.py')
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        rows = ci_plan.plan_for_paths([], force_full=True)['matrix']['include']
        names = {f"{row['label']} / {row['os']} / Python {row['python']}" for row in rows}
        self.assertEqual(names, gate.FULL_MATRIX_JOBS)

    def test_bundled_instructions_use_doc_and_installed_package_checks(self):
        plan = ci_plan.plan_for_paths(['docs/cli.md', 'agents/scanner.md', 'adapters/README.md'])
        self.assertEqual(plan['level'], 'docs')
        self.assertEqual([row['suite'] for row in plan['matrix']['include']], ['docs'])

    def test_ordinary_code_keeps_both_python_versions_and_all_operating_systems(self):
        plan = ci_plan.plan_for_paths(['src/inspan/report/open_items.py', 'tests/test_open_items.py'])
        self.assertEqual(plan['level'], 'standard')
        full = {(row['os'], row['python']) for row in plan['matrix']['include'] if row['suite'] == 'full'}
        self.assertEqual(full, {('ubuntu-latest', '3.10'), ('ubuntu-latest', '3.14')})
        native = {row['os'] for row in plan['matrix']['include'] if row['suite'] == 'native'}
        self.assertEqual(native, {'macos-latest', 'windows-latest'})

    def test_sensitive_changes_keep_all_six_full_environments(self):
        for path in ('src/inspan/__init__.py', 'src/inspan/core/approval.py', 'src/inspan/code/scanner.py',
                     'src/inspan/ai/agent_adapter.py', 'src/inspan/intake/ledger_store.py',
                     'schemas/node.schema.json', 'pyproject.toml', '.gitattributes', 'src/inspan/cli/setup.py',
                     'tools/check_distribution.py', '.github/workflows/publish.yml',
                     'tests/test_journal_order.py', 'tests/test_cli_encoding.py',
                     'tests/http_support.py', 'tests/test_http_support.py'):
            with self.subTest(path=path):
                plan = ci_plan.plan_for_paths(['docs/cli.md', path])
                self.assertEqual(plan['level'], 'full')
                self.assertEqual(len(plan['matrix']['include']), 6)
                self.assertTrue(all(row['suite'] == 'full' for row in plan['matrix']['include']))

    def test_unknown_and_empty_changes_do_not_silently_reduce_coverage(self):
        for paths in ([], ['new-build-input.toml']):
            self.assertEqual(ci_plan.plan_for_paths(paths)['level'], 'full')

    def test_manual_run_always_provides_full_release_coverage(self):
        self.assertEqual(ci_plan.event_plan(ROOT, 'workflow_dispatch', {})['level'], 'full')


class GitChangeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='inspan-ci-plan-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.git('init', '--initial-branch=main')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'user.name', 'CI plan test')
        self.write('src/inspan/core/storage.py', 'value = 1\n')
        self.write('docs/cli.md', 'CLI\n')
        self.base = self.commit()

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.root, stderr=subprocess.PIPE).decode().strip()

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')

    def commit(self):
        self.git('add', '-A')
        self.git('commit', '-qm', 'test')
        return self.git('rev-parse', 'HEAD')

    def plan(self, **event):
        return ci_plan.event_plan(self.root, 'push', {'before': self.base, 'after': self.git('rev-parse', 'HEAD'), **event})

    def test_push_uses_all_commits_in_the_event_not_just_the_last_commit(self):
        self.write('src/inspan/core/storage.py', 'value = 2\n')
        self.commit()
        self.write('docs/cli.md', 'More CLI docs\n')
        self.commit()
        self.assertEqual(self.plan()['level'], 'full')

    def test_doc_push_can_reduce_coverage(self):
        self.write('docs/cli.md', 'More CLI docs\n')
        self.commit()
        self.assertEqual(self.plan()['level'], 'docs')

    def test_move_out_of_storage_still_counts_as_storage_change(self):
        target = self.root / 'src/inspan/report/storage.py'
        target.parent.mkdir(parents=True, exist_ok=True)
        (self.root / 'src/inspan/core/storage.py').rename(target)
        self.commit()
        self.assertEqual(self.plan()['level'], 'full')

    def test_missing_base_initial_push_and_wrong_checkout_fail_to_full_coverage(self):
        self.write('docs/cli.md', 'More CLI docs\n')
        self.commit()
        for overrides in ({'before': '0' * 40}, {'before': 'f' * 40}, {'after': self.base}, {'before': '--help'}):
            with self.subTest(overrides=overrides):
                self.assertEqual(self.plan(**overrides)['level'], 'full')

    def test_pull_request_compares_against_merge_base(self):
        self.write('docs/cli.md', 'Branch docs\n')
        self.commit()
        result = ci_plan.event_plan(self.root, 'pull_request', {'pull_request': {'base': {'sha': self.base}}})
        self.assertEqual(result['level'], 'docs')

    def test_actions_output_is_single_line_json_and_contains_only_the_matrix(self):
        event = self.root / 'event.json'
        event.write_text('{}', encoding='utf-8')
        output = self.root / 'output'
        with patch.dict(ci_plan.os.environ, {'GITHUB_OUTPUT': str(output)}), patch('builtins.print'):
            self.assertEqual(ci_plan.main(['--root', str(self.root), '--event-name', 'workflow_dispatch',
                                          '--event-path', str(event)]), 0)
        values = dict(line.split('=', 1) for line in output.read_text().splitlines())
        self.assertEqual(values['level'], 'full')
        self.assertEqual(len(json.loads(values['matrix'])['include']), 6)


if __name__ == '__main__':
    unittest.main()
