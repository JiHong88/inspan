"""tools/check_distribution.py and tools/check_tracked.py: the parts that need no wheel.

The whole check builds a wheel and a venv and is run by CI and by hand; this holds its rules: bytecode left in
the tree (by an import, or by `compileall` of another Python version) is no part of a distribution, so it is not
looked for in the wheel; only the tests that start the CLI as a subprocess are rerun against the wheel; untracked
files the wheel would carry are only a warning.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import ast
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import check_tracked  # noqa: E402
import check_distribution  # noqa: E402
from check_distribution import JOURNEY_MODULES, gui_data_files, wheel_journeys  # noqa: E402


class GuiDataFilesTests(unittest.TestCase):
    def test_bytecode_caches_python_modules_and_node_tests_are_not_looked_for_in_the_wheel(self):
        with tempfile.TemporaryDirectory(prefix='inspan-distribution-') as folder:
            gui = Path(folder) / 'gui'
            for name in ('__init__.py', 'palette.json', 'static/index.html', 'static/app.mjs', 'static/vendor/lib.mjs',
                         'static/tests/app.test.mjs', '__pycache__/__init__.cpython-310.pyc',
                         '__pycache__/__init__.cpython-314.pyc', 'static/__pycache__/helper.cpython-310.pyc', 'stray.pyc'):
                (gui / name).parent.mkdir(parents=True, exist_ok=True)
                (gui / name).write_bytes(b'x')
            found = list(gui_data_files(gui))
            self.assertEqual([relative for relative, _ in found],
                             ['palette.json', 'static/app.mjs', 'static/index.html', 'static/vendor/lib.mjs'])
            self.assertEqual([path for _, path in found], [gui / relative for relative, _ in found])

    def test_the_files_of_this_checkout_are_listed_whatever_bytecode_lies_beside_them(self):
        names = [relative for relative, _ in gui_data_files(ROOT / 'src/inspan/gui')]
        for expected in ('palette.json', 'static/index.html', 'static/app.css', 'static/app.mjs', 'static/review.mjs'):
            self.assertIn(expected, names)
        self.assertEqual([name for name in names if name.endswith(('.py', '.pyc')) or '__pycache__' in name
                          or name.startswith('static/tests/')], [])



class WheelJourneyTests(unittest.TestCase):
    def journeys(self, source):
        with tempfile.TemporaryDirectory(prefix='inspan-journeys-') as folder:
            path = Path(folder) / 'test_sample.py'
            path.write_text(textwrap.dedent(source), encoding='utf-8')
            return wheel_journeys(path)

    def test_only_tests_that_reach_the_cli_subprocess_are_selected(self):
        selected = self.journeys('''
            from test_cli import CLI, TemporaryProject

            def run_cli(*args):
                return subprocess.run([*CLI, *args])

            class Mixed(TemporaryProject):
                def start(self):
                    return self.execute('init')

                def apply(self):
                    return self.start()

                def test_direct(self):
                    self.execute('status')

                def test_through_two_helpers(self):
                    self.apply()

                def test_module_function(self):
                    run_cli('--version')

                def test_unbound_init(self):
                    self.init_unbound()

                def test_nested_closure(self):
                    def go(): return [*CLI]
                    go()

                def test_in_process(self):
                    cli.main(['status'])

            class Other(TemporaryProject):
                def start(self):
                    return None

                def test_same_named_helper_of_another_class(self):
                    self.start()
        ''')
        self.assertEqual(selected, ['Mixed.test_direct', 'Mixed.test_through_two_helpers', 'Mixed.test_module_function',
                                    'Mixed.test_unbound_init', 'Mixed.test_nested_closure'])

    def test_a_fixture_that_starts_the_cli_selects_every_test_including_inherited_ones(self):
        selected = self.journeys('''
            class Base(TemporaryProject):
                def setUp(self):
                    super().setUp()
                    self.execute('init')

                def test_inherited(self):
                    pass

            class Child(Base):
                def setUp(self):
                    super().setUp()

                def test_own(self):
                    pass

            class InProcess(TemporaryProject):
                def setUp(self):
                    super().setUp()

                def test_plain(self):
                    pass
        ''')
        self.assertEqual(selected, ['Base.test_inherited', 'Child.test_inherited', 'Child.test_own'])

    def test_every_rerun_module_of_this_checkout_has_journeys_and_they_are_real_tests(self):
        for name in JOURNEY_MODULES:
            with self.subTest(module=name):
                path = ROOT / 'tests' / name
                selected = wheel_journeys(path)
                self.assertTrue(selected)
                tree = ast.parse(path.read_text(encoding='utf-8'))
                defined = {node.name for node in tree.body if isinstance(node, ast.ClassDef)}
                self.assertEqual({journey.split('.')[0] for journey in selected} - defined, set())
        selected = wheel_journeys(ROOT / 'tests/test_cli.py')
        self.assertIn('CLIJourneyTests.test_full_journey_with_real_installed_or_source_entrypoint', selected)
        self.assertIn('InitTests.test_concurrent_initializers_only_one_succeeds', selected)
        self.assertNotIn('ExitStatusTests.test_apply_rollback_is_failure_but_successful_recovery_is_success', selected)
        self.assertNotIn('CLIContractTests.test_program_name_is_inspan_however_it_is_invoked', selected)


@unittest.skipUnless(shutil.which('git'), 'git is not installed')
class TrackedSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='inspan-tracked-')
        self.addCleanup(temporary.cleanup)
        self.parent = Path(temporary.name).resolve()
        self.root = self.parent / 'checkout'
        self.root.mkdir()
        # Never let git find a repository above the temporary folder.
        ceiling = patch.dict(os.environ, {'GIT_CEILING_DIRECTORIES': str(self.parent)})
        ceiling.start()
        self.addCleanup(ceiling.stop)

    def write(self, name, text='x'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def git(self, *args):
        subprocess.run(['git', *args], cwd=self.root, check=True, capture_output=True)

    def report(self):
        stream = io.StringIO()
        check_tracked.check(self.root, stream)
        return stream.getvalue()

    def test_untracked_wheel_sources_are_warned_about(self):
        self.git('init', '-q')
        self.write('.gitignore', 'ignored.py\n')
        for name in ('src/inspan/cli/main.py', 'docs/cli.md'):
            self.write(name)
        self.git('add', '.gitignore', 'src/inspan/cli/main.py', 'docs/cli.md')
        for name in ('src/inspan/new_module.py', 'schemas/v0.0.1/new.schema.json', 'agents/new.md', 'adapters/new.md',
                     'docs/new.md', 'src/inspan/ignored.py', 'tests/test_new.py', 'notes.txt'):
            self.write(name)
        self.assertEqual(check_tracked.untracked_sources(self.root),
                         ['adapters/new.md', 'agents/new.md', 'docs/new.md', 'schemas/v0.0.1/new.schema.json',
                          'src/inspan/new_module.py'])
        warning = self.report()
        self.assertIn('check_tracked: warning: untracked, but a wheel built here carries it: src/inspan/new_module.py\n', warning)
        self.assertNotIn('ignored.py', warning)
        self.assertNotIn('tests/test_new.py', warning)

    def test_a_clean_checkout_or_no_git_says_nothing(self):
        self.write('src/inspan/new_module.py')
        self.assertIsNone(check_tracked.untracked_sources(self.root))
        self.assertEqual(self.report(), '')
        self.git('init', '-q')
        self.git('add', 'src/inspan/new_module.py')
        self.assertEqual(check_tracked.untracked_sources(self.root), [])
        with patch.object(check_tracked.subprocess, 'run', side_effect=FileNotFoundError('git')):
            self.assertIsNone(check_tracked.untracked_sources(self.root))


if __name__ == '__main__':
    unittest.main()
