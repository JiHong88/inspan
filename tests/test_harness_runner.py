"""The quick runner cannot silently widen selection or turn missing checks green."""
import _paths  # noqa: F401
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("harness_quick_runner", ROOT / "tools" / "check_harness.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class HarnessRunnerTests(unittest.TestCase):
    def test_manifest_and_selection_reject_empty_duplicate_and_broad_ids(self):
        base = {"version": 1, "groups": {"core": {"scope": ["small check"], "tests": [
            "test_harness_runner.HarnessRunnerTests.test_reports_are_fresh_local_and_never_overwrite"]}},
                "limits": ["No host run"]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manifest.json"
            for tests in ([], ["test_harness_runner"], ["test_harness_runner.HarnessRunnerTests"],
                          base["groups"]["core"]["tests"] * 2):
                invalid = json.loads(json.dumps(base))
                invalid["groups"]["core"]["tests"] = tests
                path.write_text(json.dumps(invalid))
                with self.assertRaises(ValueError):
                    runner.read_manifest(path)
            path.write_text(json.dumps(base))
            manifest = runner.read_manifest(path)
            with self.assertRaises(ValueError):
                runner.select_tests(manifest, ["missing"])
            self.assertEqual(len(runner.select_tests(manifest, ["core", "core"])), 1)
        with self.assertRaises(ValueError):
            runner.load_suite([])

    def test_missing_selector_fails_before_any_selected_test_runs(self):
        selected = [("core", "test_harness_runner.HarnessRunnerTests.test_reports_are_fresh_local_and_never_overwrite"),
                    ("core", "test_harness_runner.HarnessRunnerTests.test_does_not_exist")]
        calls = []
        def observed(instance):
            calls.append(instance)
        with patch.object(type(self), "test_reports_are_fresh_local_and_never_overwrite", new=observed):
            with self.assertRaisesRegex(ValueError, "did not resolve"):
                runner.load_suite(selected)
            self.assertEqual(calls, [])

    def test_skips_failures_and_fixture_errors_never_report_green(self):
        class Cases(unittest.TestCase):
            def test_pass(self):
                print("captured output")

            @unittest.skip("deliberately unavailable")
            def test_skip(self):
                pass

            def test_subtest(self):
                with self.subTest(value=1):
                    self.assertEqual(1, 2)

            @unittest.expectedFailure
            def test_expected(self):
                self.fail("still failing")

        class BrokenFixture(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                raise RuntimeError("fixture failed")

            def test_never_runs(self):
                pass

        result = runner.execute_suite(unittest.defaultTestLoader.loadTestsFromTestCase(Cases))
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["counts"], {"pass": 1, "fail": 1, "error": 0, "skip": 1,
                                           "expected_failure": 1, "unexpected_success": 0})
        self.assertIn("captured output", next(row for row in result["tests"] if row["status"] == "pass")["output"])
        self.assertTrue(all(row["durationSeconds"] >= 0 for row in result["tests"]))
        broken = runner.execute_suite(unittest.defaultTestLoader.loadTestsFromTestCase(BrokenFixture))
        self.assertEqual((broken["status"], broken["testsRun"], broken["counts"]["error"]), ("fail", 0, 1))
        self.assertEqual(runner.execute_suite(unittest.TestSuite())["status"], "fail")
        with tempfile.TemporaryDirectory() as directory:
            fresh = runner.report_directory(root=Path(directory))
            with patch.object(runner, "report_directory", return_value=fresh), \
                    patch.object(runner, "load_suite", return_value=unittest.defaultTestLoader.loadTestsFromTestCase(Cases)), \
                    patch("sys.stdout", new_callable=io.StringIO), \
                    patch("sys.stderr", new_callable=io.StringIO) as errors:
                self.assertEqual(runner.main(["--group", "core"]), 1)
            self.assertIn("test_skip", errors.getvalue())
            self.assertIn("deliberately unavailable", errors.getvalue())
            self.assertIn("AssertionError: 1 != 2", errors.getvalue())
            self.assertEqual(json.loads((fresh / "report.json").read_text())["status"], "fail")

    def test_reports_are_fresh_local_and_never_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            outside = root / "outside"
            with self.assertRaises(ValueError):
                runner.report_directory(outside, root=root)
            self.assertFalse(outside.exists())
            first = runner.report_directory(root=root)
            second = runner.report_directory(root=root)
            self.assertNotEqual(first, second)
            with self.assertRaises(FileExistsError):
                runner.report_directory(first, root=root)
            report = {"status": "pass", "testsRun": 1, "durationSeconds": 0.01,
                      "counts": {"pass": 1, "skip": 0}, "tests": [{"id": "test_example.Case.test_one",
                      "status": "pass", "durationSeconds": 0.01, "details": [], "output": ""}],
                      "checkedScope": {"core": ["a deterministic check"]}, "limits": ["No actual LLM"]}
            runner.write_report(first, report)
            original = (first / "report.json").read_bytes()
            self.assertEqual(json.loads(original), report)
            self.assertIn("No actual LLM", (first / "report.md").read_text())
            with self.assertRaises(FileExistsError):
                runner.write_report(first, report)
            self.assertEqual((first / "report.json").read_bytes(), original)
            link = root / "runs" / "escape"
            try:
                link.symlink_to(root, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"symlink creation unavailable: {exc}")
            with self.assertRaises(ValueError):
                runner.report_directory(link / "bad", root=root)
            default_root = root / "default-root"
            (default_root / "runs").mkdir(parents=True)
            (default_root / "runs" / "harness-quick").symlink_to(root, target_is_directory=True)
            with self.assertRaises(ValueError):
                runner.report_directory(root=default_root)

    def test_default_manifest_lists_exact_tests_without_running_them(self):
        manifest = runner.read_manifest()
        selected = runner.select_tests(manifest)
        with runner.test_directory(ROOT / "tests"):
            suite = runner.load_suite(selected)
        self.assertEqual(suite.countTestCases(), len(selected))
        with patch.object(runner, "execute_suite", side_effect=AssertionError("list must not execute")), \
                patch.object(runner, "report_directory", side_effect=AssertionError("list must not write")), \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            self.assertEqual(runner.main(["--list", "--group", "scan"]), 0)
        self.assertEqual(len(output.getvalue().splitlines()), len(manifest["groups"]["scan"]["tests"]))

    def test_experiment_artifacts_are_ignored_and_not_tracked(self):
        git = shutil.which("git")
        if git is None:
            self.skipTest("Git is required to verify repository artifact exclusions")
        ignored = ["runs/harness-quick/example/report.json", "runs/iex0/example/transcript.jsonl",
                   "tests/evals/run_pilot.py", "tests/evals/inspan_evals/pilot_fixture.py",
                   "tests/evals/pilots/iex0.json", "tests/evals/projects/mini-checkout/project.json",
                   "tests/test_evals_pilot.py", ".playwright-mcp/console-example.log"]
        checked = subprocess.run([git, "check-ignore", "--no-index", "--", *ignored], cwd=ROOT,
                                 capture_output=True, text=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(set(checked.stdout.splitlines()), set(ignored))
        private = subprocess.run([git, "ls-files", "--", "runs/", ".playwright-mcp/",
                                  "tests/evals/run_pilot.py", "tests/evals/inspan_evals/pilot*.py",
                                  "tests/evals/pilots/iex0.json", "tests/evals/projects/mini-checkout/",
                                  "tests/test_evals_pilot*.py"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(private.returncode, 0, private.stderr)
        self.assertEqual(private.stdout, "", "local experiment artifacts must not be tracked")
        reusable = subprocess.run([git, "check-ignore", "--no-index", "--", "tools/check_harness.py",
                                  "tests/harness_quick.json", "tests/test_harness_runner.py",
                                  "tests/test_harness_host.py"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(reusable.returncode, 1, reusable.stderr)
        self.assertEqual(reusable.stdout, "")


if __name__ == "__main__":
    unittest.main()
