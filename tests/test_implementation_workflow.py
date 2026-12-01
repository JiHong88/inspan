"""Real checks must precede attributed, fresh evidence; no mock LLM assessment."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from fs_support import symlink_or_skip

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("implementation_replay", ROOT / "tests/fixtures/implementation-workflow/run.py")
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)
from inspan.core.apply_engine import ApplyError
from inspan.code.code_targets import code_targets
from inspan.core.query import ModelQuery
from inspan.report.design_quality import inspect_quality
from inspan.core.history import HistoryQuery
from inspan.core.model_store import read_snapshot
from inspan.code.test_runs import list_test_runs
from inspan.core.validate import validate_project


def source_bytes():
    return {str(p.relative_to(replay.SOURCE)): p.read_bytes() for p in replay.SOURCE.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


class WorkflowCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.w = replay.TodoWorkflow(Path(self.temp.name) / "fixture")

    def ready(self):
        self.w.change_design()
        self.w.edit_code()

    def reviews(self):
        return [item for cid in self.w.review_changes
                for item in replay.get_impact_reviews(self.w.project, cid)["items"]]

    def after_checks(self, mutation):
        original = replay.run_command
        def run(*args):
            result = original(*args)
            if args[2] == "design_contract":
                self.assertEqual(result["status"], "passed", result)
                mutation()
            return result
        return patch.object(replay, "run_command", side_effect=run)


@unittest.skipUnless(shutil.which("node"), "TodoList workflow requires Node for actual application checks")
class ImplementationWorkflowTests(WorkflowCase):
    def test_real_failure_then_repair_preserves_all_connections_and_failed_evidence(self):
        source = source_bytes()
        self.w.change_design()
        design = read_snapshot(self.w.project)
        failed = self.w.verify()
        self.assertEqual((failed["status"], failed["stage"]), ("needs_work", "reported"), failed)
        self.assertEqual([c["status"] for c in failed["checks"]], ["failed", "failed"])
        for item in self.reviews():
            self.assertEqual(item["validation"]["implementation"], "reported_failed")
            self.assertEqual(item["disposition"], "review_required")
        failure_bytes = (Path(failed["runDirectory"]) / "result.json").read_bytes()
        self.w.edit_code()
        passed = self.w.verify()
        self.assertEqual(passed["status"], "checks_passed", passed)
        self.assertEqual(passed["checks"][0]["counts"]["tests"], 35)
        self.assertEqual(passed["checks"][1]["report"]["status"], "passed")
        self.assertIn("Runtime: Node v", passed["checks"][0]["stdout"])
        self.assertEqual(len(passed["reviews"]), 6)  # 5 source candidates + 1 follow-up candidate.
        self.assertEqual(set(passed["directNodeIds"]), {self.w.nodes[r] for r in
                         ("state_rules", "storage", "create_task", "experience")})
        source_items = replay.get_impact_reviews(self.w.project, self.w.source_change)["items"]
        for item in source_items:
            repaired = item["nodeId"] in {self.w.nodes[r] for r in self.w.repaired_roles}
            self.assertEqual(item["disposition"], "addressed" if repaired else "no_change")
            expected = [self.w.followup_change] if repaired else []
            self.assertEqual(item["latestRecord"]["request"]["assessment"]["followUpChangeSetIds"], expected)
        for item in self.reviews():
            self.assertEqual((item["state"], item["implementationFreshness"]), ("current", "current"))
            self.assertEqual(item["validation"], {"semantic": "unverified", "implementation": "reported_passed"})
            self.assertEqual(len(item["records"]), 2)
            self.assertEqual(item["records"][0]["request"]["assessment"]["validation"]["implementation"]["status"], "failed")
        self.assertEqual(read_snapshot(self.w.project), design)  # tests/reports do not rewrite canonical state
        self.assertEqual((Path(failed["runDirectory"]) / "result.json").read_bytes(), failure_bytes)
        query = ModelQuery(self.w.project)
        self.assertEqual(query.edges, self.w.original_edges)
        for role in ("foundation", "product", "engineering", "change_status"):
            self.assertEqual(query.get_node(self.w.nodes[role]), self.w.original_nodes[self.w.nodes[role]])
        self.w._check_coverage(query)
        self.assertEqual(validate_project(self.w.project, quiet=True)[0], [])
        self.assertEqual(HistoryQuery(self.w.project).trace(self.w.source_change)["validationReport"]["scope"],
                         {"structural": "passed", "semantic": "unverified", "implementation": "unverified"})
        self.assertEqual(source_bytes(), source)

        # Code links: units, the recorded runs (a real failure, then a pass) and the handoff check.
        self.assertEqual(failed["testRun"]["outcome"], "failed")
        self.assertEqual(passed["testRun"]["outcome"], "passed")
        self.assertIn("failing_test_run", failed["implementationCheck"]["items"])
        self.assertEqual(passed["implementationCheck"], {"status": "complete", "items": ["out_of_scope_change"]})
        runs = list_test_runs(self.w.project, change_set_id=self.w.followup_change)["items"]
        self.assertEqual([i["record"]["outcome"] for i in runs], ["passed", "failed"])
        self.assertEqual(runs[0]["freshness"], "current")
        todo = query.get_artifacts(path="dist/todo.mjs")[0]
        self.assertEqual((todo["schemaVersion"], [u["name"] for u in todo["units"]]), ("0.0.1", ["TITLE_MAX_LENGTH"]))
        targets = code_targets(self.w.project, self.w.nodes["create_task"], ["/content/titleMaxLength"])["targets"]
        self.assertEqual([(t["match"], t["path"], (t["unit"] or {}).get("kind")) for t in targets[:2]],
                         [("path", "dist/todo.mjs", "symbol"), ("path", "tests/title-limit.test.mjs", "test")])
        self.assertTrue(all(t["evidence"]["level"] == "observed" for t in targets))
        self.assertNotIn("artifact.binding_overlap", {f["ruleId"] for f in inspect_quality(self.w.project)["findings"]})

    def test_file_drift_during_real_checks_cannot_be_recorded_as_passing(self):
        self.ready()
        target = self.w.root / "dist/todo.mjs"
        with self.after_checks(lambda: target.write_text(target.read_text() + "\n// concurrent edit\n")):
            result = self.w.verify()
        self.assertEqual((result["status"], result["stage"]), ("incomplete", "reviews"), result)
        self.assertEqual(result["error"]["code"], "STALE_REVIEW")  # the observed bytes changed during the checks
        self.assertTrue(all(i["state"] == "unreviewed" for i in self.reviews()))
        self.assertEqual([c["status"] for c in result["checks"]], ["passed", "passed"])
        # A NEW check run is required; no automatic baseline refresh using old results.
        retry = self.w.verify()
        self.assertEqual(retry["status"], "checks_passed", retry)
        self.assertNotEqual(result["runDirectory"], retry["runDirectory"])

    def test_design_drift_after_tests_invalidates_pre_test_observations(self):
        self.ready()
        def change():
            op = self.w.edit_node("state_rules", [{"op": "replace", "path": "/title", "value": "Concurrent design edit"}])
            self.w.commit(replay.proposal([op], "concurrent_design"), "concurrent_design")
        with self.after_checks(change): result = self.w.verify()
        self.assertEqual(result["error"]["code"], "STALE_OBSERVATION", result)
        self.assertEqual(result["reviews"], [])

    def test_binding_drift_after_tests_invalidates_observation_even_with_same_bytes(self):
        self.ready()
        def change():
            artifact = ModelQuery(self.w.project).get_artifacts(path="dist/todo.mjs")[0]
            op = {"opId": "op_remove_binding", "action": "update_artifact", "basis": "source_explicit",
                  "reason": "Synthetic concurrent loss of connection", "artifactId": artifact["id"],
                  "expectedRevision": artifact["revision"], "changes": [{"op": "remove", "path": "/bindings/0"}]}
            self.w.commit(replay.proposal([op], "concurrent_binding"), "concurrent_binding")
        with self.after_checks(change): result = self.w.verify()
        self.assertEqual(result["error"]["code"], "STALE_REVIEW", result)
        self.assertEqual(result["reviews"], [])

    def test_newly_registered_dependency_file_changes_scope_even_if_old_files_still_match(self):
        self.ready()
        def change():
            (self.w.root / "new-test.txt").write_text("new required verification input")
            op = {"opId": "op_new_input", "action": "create_artifact", "basis": "source_explicit",
                  "reason": "Additional verification responsibility", "tempId": "tmp:extra",
                  "artifact": {"path": "new-test.txt", "bindings": [{"nodeId": self.w.nodes["state_rules"],
                  "relation": "verifies", "status": "confirmed", "reason": "Required input"}]}}
            self.w.commit(replay.proposal([op], "new_input"), "new_input")
        with self.after_checks(change): result = self.w.verify()
        self.assertEqual(result["status"], "incomplete", result)
        self.assertEqual(result["stage"], "reviews")
        self.assertEqual(result["error"]["code"], "STALE_REVIEW")
        self.assertEqual(result["reviews"], [])

    def test_partial_review_publication_retains_receipts_and_resumes_without_reapply(self):
        self.ready()
        before = read_snapshot(self.w.project)
        original = replay.record_impact_review
        calls = []
        def fail_second(*args):
            calls.append(args)
            if len(calls) == 2: raise OSError("Injected report write failure")
            return original(*args)
        with patch.object(replay, "record_impact_review", side_effect=fail_second): result = self.w.verify()
        self.assertEqual((result["status"], result["stage"]), ("incomplete", "reviews"), result)
        self.assertEqual(len(result["reviews"]), 1)
        receipt = result["reviews"][0]
        self.assertTrue((Path(result["runDirectory"]) / "review-1.json").exists())
        with patch.object(replay, "apply_changeset", side_effect=AssertionError("must not reapply")):
            retry = self.w.verify()
        self.assertEqual(retry["status"], "checks_passed", retry)
        item = next(i for i in self.reviews() if i["nodeId"] == receipt["nodeId"]
                    and i["records"][0]["id"] == receipt["recordId"])
        self.assertEqual(len(item["records"]), 2)
        self.assertEqual(read_snapshot(self.w.project), before)

    def test_partial_observation_publication_never_marks_the_workflow_complete(self):
        self.ready()
        original = replay.record_artifact_observation
        calls = []
        def fail_second(*args, **kwargs):  # the observation API takes outside= as a keyword
            calls.append(args)
            if len(calls) == 2: raise OSError("Injected observation write failure")
            return original(*args, **kwargs)
        with patch.object(replay, "record_artifact_observation", side_effect=fail_second): result = self.w.verify()
        self.assertEqual((result["status"], result["stage"]), ("incomplete", "observations"), result)
        self.assertEqual(len(result["observations"]), 1)
        self.assertEqual(result["reviews"], [])
        self.assertEqual(self.w.verify()["status"], "checks_passed")

    def test_file_edit_during_report_publication_invalidates_even_previously_written_report(self):
        self.ready()
        original = replay.record_impact_review
        def edit_after_first(*args):
            record = original(*args)
            path = self.w.root / "dist/todo.mjs"
            path.write_text(path.read_text() + "\n// edit during report publication\n")
            return record
        with patch.object(replay, "record_impact_review", side_effect=edit_after_first): result = self.w.verify()
        self.assertEqual(result["status"], "incomplete", result)
        self.assertEqual(len(result["reviews"]), 1)
        reported = [i for i in self.reviews() if i["latestRecord"]]
        self.assertEqual(reported[0]["implementationFreshness"], "stale")
        self.assertEqual(reported[0]["validation"]["implementation"], "unverified")

    def test_unavailable_check_records_unverified_and_keeps_review_open(self):
        self.ready()
        original = replay.run_command
        def missing(argv, cwd, kind):
            if kind == "node_tests":
                return {"argv": argv, "status": "unverified", "exitCode": None, "error": "Synthetic unavailable runtime"}
            return original(argv, cwd, kind)
        with patch.object(replay, "run_command", side_effect=missing): result = self.w.verify()
        self.assertEqual(result["status"], "needs_work", result)
        self.assertEqual(result["testRun"]["status"], "not_recorded")  # a command that never ran is not a run
        self.assertEqual(list_test_runs(self.w.project)["items"], [])
        for item in self.reviews():
            self.assertEqual(item["disposition"], "review_required")
            self.assertEqual(item["validation"]["implementation"], "unverified")


class WorkflowGuardTests(WorkflowCase):
    def test_approval_refusal_precedes_source_or_design_mutation(self):
        before = read_snapshot(self.w.project)
        code = (self.w.root / "dist/todo.mjs").read_bytes()
        with self.assertRaises(ApplyError) as caught: self.w.change_design(approve=False)
        self.assertEqual(caught.exception.code, "APPROVAL_REQUIRED")
        self.assertEqual(read_snapshot(self.w.project), before)
        self.assertEqual((self.w.root / "dist/todo.mjs").read_bytes(), code)
        with self.assertRaisesRegex(RuntimeError, "Apply"): self.w.edit_code()

    def test_existing_user_project_and_symlink_are_refused_before_any_write(self):
        original = source_bytes()
        for path in (self.w.root, replay.SOURCE):
            with self.assertRaises(FileExistsError): replay.TodoWorkflow(path)
        link = Path(self.temp.name) / "alias"
        symlink_or_skip(self, link, replay.SOURCE, target_is_directory=True)
        with self.assertRaises(FileExistsError): replay.TodoWorkflow(link)
        self.assertEqual(source_bytes(), original)

    def test_missing_bound_file_blocks_checks_and_review(self):
        self.ready()
        (self.w.root / "dist/app.mjs").unlink()
        with patch.object(replay, "run_command", side_effect=AssertionError("must not run")):
            result = self.w.verify()
        self.assertEqual((result["status"], result["stage"]), ("incomplete", "observations"), result)
        self.assertEqual(result["checks"], [])
        self.assertEqual(result["reviews"], [])

    def test_missing_consumer_binding_is_a_coverage_gap_not_permission_to_reduce_scope(self):
        self.ready()
        artifact = ModelQuery(self.w.project).get_artifacts(path="dist/todo.mjs")[0]
        op = {"opId": "op_lost_binding", "action": "update_artifact", "basis": "source_explicit",
              "reason": "Synthetic missing consumer", "artifactId": artifact["id"],
              "expectedRevision": artifact["revision"], "changes": [{"op": "remove", "path": "/bindings/0"}]}
        self.w.commit(replay.proposal([op], "coverage_gap"), "coverage_gap")
        with patch.object(replay, "run_command", side_effect=AssertionError("must not run")):
            result = self.w.verify()
        self.assertEqual(result["stage"], "prepare", result)
        self.assertIn("coverage missing", result["error"]["message"])

    def test_zero_skipped_or_incomplete_suite_is_not_passed_even_with_exit_zero(self):
        for counts in ("# tests 0\n# pass 0\n", "# tests 35\n# pass 34\n# skipped 1\n",
                       "# tests 35\n# pass 35\n", "not a test report"):
            with self.subTest(counts=counts), patch.object(replay.subprocess, "run",
                    return_value=subprocess.CompletedProcess(["node"], 0, counts, "")):
                self.assertEqual(replay.run_command(["node"], self.w.root, "node_tests")["status"], "unverified")

    def test_timeout_or_missing_runtime_is_unverified(self):
        for error in (subprocess.TimeoutExpired(["node"], 30), FileNotFoundError("node unavailable")):
            with self.subTest(error=error), patch.object(replay.subprocess, "run", side_effect=error):
                result = replay.run_command(["node"], self.w.root, "node_tests")
                self.assertEqual(result["status"], "unverified")
                self.assertIsNone(result["exitCode"])

    def test_code_anchor_conflict_preserves_other_source_files(self):
        self.w.change_design()
        path = self.w.root / "dist/index.html"
        path.write_text(path.read_text().replace("120자 이내 · Enter로 추가", "user changed hint"))
        before = {name: (self.w.root / name).read_bytes() for name in
                  ("dist/todo.mjs", "dist/index.html", "tests/todo.test.mjs", "README.md")}
        with self.assertRaisesRegex(RuntimeError, "Unexpected fixture source"): self.w.edit_code()
        self.assertEqual({name: (self.w.root / name).read_bytes() for name in before}, before)


if __name__ == "__main__":
    unittest.main()
