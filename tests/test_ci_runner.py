"""Parallel CI must preserve fixture boundaries and complete, trustworthy results."""
import _paths  # noqa: F401
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import Mock, call


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tools/run_ci_tests.py'
SPEC = importlib.util.spec_from_file_location('ci_runner_for_tests', SCRIPT)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class RunnerProcessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='inspan-ci-runner-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.tests = self.root / 'tests'
        self.tests.mkdir()
        self.output = self.root / 'results'

    def module(self, name, body):
        (self.tests / f'test_{name}.py').write_text(textwrap.dedent(body), encoding='utf-8')

    def run_suite(self, workers=3):
        process = subprocess.run([sys.executable, str(SCRIPT), '--tests-dir', str(self.tests), '--output', str(self.output),
                                  '--workers', str(workers)], capture_output=True, text=True, timeout=30)
        path = self.output / 'summary.json'
        return process, json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

    def test_parallel_and_serial_run_the_same_ids_with_module_and_class_fixtures(self):
        for name in ('one', 'two', 'three'):
            self.module(name, '''
                import os
                import unittest
                calls = []
                def setUpModule(): calls.append('module')
                def tearDownModule(): assert calls == ['module', 'class', 'a', 'b', 'end']
                class Cases(unittest.TestCase):
                    @classmethod
                    def setUpClass(cls): calls.append('class'); cls.pid = os.getpid()
                    @classmethod
                    def tearDownClass(cls): calls.append('end')
                    def test_a(self): calls.append('a'); self.assertEqual(os.getpid(), self.pid)
                    def test_b(self): calls.append('b'); self.assertEqual(calls, ['module', 'class', 'a', 'b'])
            ''')
        parallel, report = self.run_suite()
        self.assertEqual(parallel.returncode, 0, parallel.stderr)
        self.assertEqual((report['workers'], report['counts']['pass']), (3, 6))
        self.assertEqual(len(report['moduleSeconds']), 3)
        self.output = self.root / 'serial'
        serial, baseline = self.run_suite(1)
        self.assertEqual(serial.returncode, 0, serial.stderr)
        self.assertEqual(set(report['expectedIds']), set(baseline['expectedIds']))
        self.assertEqual(report['counts'], baseline['counts'])

    def test_class_and_module_fixture_skips_are_explicit_skips(self):
        self.module('class_skip', '''
            import unittest
            class Cases(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise unittest.SkipTest('platform class')
                def test_a(self): self.fail('must not run')
                def test_b(self): self.fail('must not run')
        ''')
        self.module('module_skip', '''
            import unittest
            def setUpModule(): raise unittest.SkipTest('platform module')
            class Cases(unittest.TestCase):
                def test_a(self): self.fail('must not run')
        ''')
        self.module('decorated', '''
            import unittest
            @unittest.skip('platform decorator')
            class Cases(unittest.TestCase):
                def test_a(self): self.fail('must not run')
        ''')
        process, report = self.run_suite()
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual((report['counts']['skip'], report['counts']['pass']), (4, 0))
        self.assertTrue(all(row['details'] for row in report['tests']))

    def test_import_skip_is_preserved(self):
        self.module('import_skip', "import unittest\nraise unittest.SkipTest('platform import')\n")
        process, report = self.run_suite()
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(report['counts']['skip'], 1)

    def test_subtest_failure_and_unexpected_success_fail_the_run(self):
        self.module('outcomes', '''
            import unittest
            class Cases(unittest.TestCase):
                def test_bad(self):
                    with self.subTest(value=1): self.assertEqual(1, 2)
                    with self.subTest(value=2): self.skipTest('later skip cannot hide failure')
                @unittest.expectedFailure
                def test_unexpected(self): pass
                def test_ok(self): pass
        ''')
        process, report = self.run_suite()
        self.assertNotEqual(process.returncode, 0)
        self.assertEqual((report['counts']['fail'], report['counts']['unexpected_success'], report['counts']['pass']), (1, 1, 1))

    def test_fixture_errors_cannot_pass_with_missing_or_completed_test_rows(self):
        for fixture in ('setUpClass', 'tearDownClass', 'setUpModule'):
            with self.subTest(fixture=fixture):
                self.output = self.root / fixture
                hook = (f'def {fixture}(): raise RuntimeError("broken fixture")\n' if fixture.endswith('Module') else '')
                class_hook = (f'    @classmethod\n    def {fixture}(cls): raise RuntimeError("broken fixture")\n'
                              if fixture.endswith('Class') else '')
                self.module('fixture', 'import unittest\n' + hook + 'class Cases(unittest.TestCase):\n' + class_hook
                            + '    def test_a(self): pass\n')
                process, report = self.run_suite()
                self.assertNotEqual(process.returncode, 0)
                self.assertEqual(report['status'], 'fail')
                self.assertTrue(any(row['status'] == 'error' for row in report['fixtures']))

    def test_worker_crash_or_missing_result_fails(self):
        self.module('crash', '''
            import os
            import unittest
            class Cases(unittest.TestCase):
                def test_a(self): os._exit(7)
        ''')
        process, report = self.run_suite()
        self.assertNotEqual(process.returncode, 0)
        self.assertTrue(any('status 7' in error for error in report['errors']))
        self.assertTrue(any('missing or invalid report' in error for error in report['errors']))

    def test_existing_output_cannot_reuse_stale_success(self):
        self.module('one', 'import unittest\nclass Cases(unittest.TestCase):\n    def test_a(self): pass\n')
        first, _ = self.run_suite()
        self.assertEqual(first.returncode, 0, first.stderr)
        before = (self.output / 'summary.json').read_bytes()
        second, _ = self.run_suite()
        self.assertNotEqual(second.returncode, 0)
        self.assertEqual((self.output / 'summary.json').read_bytes(), before)

    def test_no_tests_and_import_errors_are_not_successful_empty_suites(self):
        process, report = self.run_suite()
        self.assertNotEqual(process.returncode, 0)
        self.assertIsNone(report)
        self.module('broken', 'raise RuntimeError("import failed")\n')
        process, report = self.run_suite()
        self.assertNotEqual(process.returncode, 0)
        self.assertIsNone(report)

    def test_duplicate_imported_tests_are_not_silently_deduplicated(self):
        self.module('source', 'import unittest\nclass Cases(unittest.TestCase):\n    def test_a(self): pass\n')
        self.module('duplicate', 'from test_source import Cases\n')
        process, report = self.run_suite()
        self.assertNotEqual(process.returncode, 0)
        self.assertIn('duplicate discovered test IDs', process.stderr)
        self.assertIsNone(report)


class EvidenceTests(unittest.TestCase):
    def test_missing_duplicate_foreign_and_wrong_run_results_are_rejected(self):
        plan = {'runId': 'this-run', 'worker': 1, 'expectedIds': ['test_a.Cases.test_a']}
        row = {'id': plan['expectedIds'][0], 'status': 'pass', 'durationSeconds': 0.01, 'details': []}
        good = {'version': 1, **plan, 'tests': [row], 'fixtures': [], 'runnerErrors': [], 'moduleSeconds': {}}
        self.assertEqual(runner.validate_report(good, plan), [])
        cases = [{'tests': []}, {'tests': [row, row]}, {'tests': [{**row, 'id': 'test_other.Cases.test_a'}]},
                 {'runId': 'previous-run'}, {'worker': 2}, {'expectedIds': []}, {'tests': 'corrupt'},
                 {'tests': [{**row, 'durationSeconds': float('nan')}]}, {'runnerErrors': ['failed']}]
        for change in cases:
            with self.subTest(change=change):
                bad = deepcopy(good)
                bad.update(change)
                self.assertTrue(runner.validate_report(bad, plan))

    def test_malformed_report_metadata_does_not_discard_real_failure_counts_or_crash_aggregation(self):
        plan = {'runId': 'this-run', 'worker': 1, 'expectedIds': ['test_a.Cases.test_a']}
        row = {'id': plan['expectedIds'][0], 'status': 'fail', 'durationSeconds': 0.01, 'details': ['failure']}
        for timings in (None, [], 'invalid', {'test_a': float('nan')}, {'test_a': True}):
            with self.subTest(timings=timings):
                report = {'version': 1, **plan, 'tests': [row], 'fixtures': None,
                          'runnerErrors': [], 'moduleSeconds': timings}
                errors = runner.validate_report(report, plan)
                self.assertIn('malformed module timings', errors)
                self.assertIn('test fixture error or malformed fixture results', errors)
                accounted = runner.accounted_report(report, plan)
                self.assertEqual(accounted['tests'], [row])
                self.assertEqual(accounted['fixtures'], [])
                self.assertEqual(accounted['moduleSeconds'], {})

    def test_cancellation_kills_a_worker_that_ignores_termination_with_bounded_waits(self):
        process = Mock()
        process.poll.return_value = None
        process.wait.side_effect = [subprocess.TimeoutExpired(['worker'], 5), 0]
        runner.stop_process(process)
        process.terminate.assert_called_once_with()
        process.kill.assert_called_once_with()
        self.assertEqual(process.wait.call_args_list, [call(timeout=5), call(timeout=5)])
        finished = Mock()
        finished.poll.return_value = 0
        runner.stop_process(finished)
        finished.terminate.assert_not_called()
        finished.wait.assert_not_called()

    def test_timing_weights_only_change_assignment_not_the_selected_modules(self):
        modules = {'slow': [1], 'medium': [1, 2], 'new': [1, 2, 3]}
        batches = runner.split_modules(modules, 2, {'slow': 100, 'medium': 4, 'removed': 999})
        self.assertEqual(batches, [['slow'], ['medium', 'new']])
        self.assertEqual(sorted(name for batch in batches for name in batch), sorted(modules))

    def test_invalid_timing_values_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'timings.json'
            for value in (True, -1, float('nan'), float('inf'), 'slow'):
                with self.subTest(value=value):
                    path.write_text(json.dumps({'test_one': value}), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        runner.read_timings(path)


if __name__ == '__main__':
    unittest.main()
