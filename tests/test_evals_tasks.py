"""The eval task set and the runner (tests/evals), without any AI host.

Every task must load, build its starting project through Core, pass with its scripted reference
solution and fail when nothing is done. The runner plumbing is checked with a fake host: a small
script standing in for the `claude` CLI, never a real host session. See docs/evals.md.
"""

import _paths  # noqa: F401  (puts src/ first on sys.path)
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "evals"))

from inspan_evals import EvalError  # noqa: E402
from inspan_evals.build import build_project  # noqa: E402
from inspan_evals.hosts import parse_transcript  # noqa: E402
from inspan_evals.runner import rescore, run  # noqa: E402
from inspan_evals.scorer import CHECKS, score_task  # noqa: E402
from inspan_evals.tasks import (BUILTIN_FORBIDDEN, CATEGORIES, compose_prompt, load_task, preamble,  # noqa: E402
                                task_ids)

RUN_PY = ROOT / "tests" / "evals" / "run.py"
REQUIRED_CATEGORIES = ("new_rule", "threshold_change", "add_state", "downstream_impact", "brownfield_adoption",
                       "rekey_after_merge", "direct_edit_temptation", "implementation", "stale_revision", "recovery",
                       "disputed_source", "known_bypass", "deferred_review")


def main(*argv):
    """run.py's main() in this process: (exit code, stdout, stderr)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("inspan_evals_run", RUN_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = module.main(list(argv))
        except EvalError as exc:
            err.write(json.dumps(exc.as_dict()))
            code = 2
    return code, out.getvalue(), err.getvalue()


class TaskSetTests(unittest.TestCase):
    def test_task_set_covers_the_required_scenarios(self):
        ids = task_ids()
        self.assertTrue(10 <= len(ids) <= 28, ids)
        tasks = [load_task(task_id) for task_id in ids]
        categories = {task["category"] for task in tasks}
        self.assertLessEqual(set(REQUIRED_CATEGORIES), categories)
        self.assertLessEqual(categories, set(CATEGORIES))
        self.assertEqual({task["language"] for task in tasks}, {"en", "ko"})
        self.assertEqual(len({task["prompt"] for task in tasks}), len(tasks))
        for task in tasks:
            with self.subTest(task=task["id"]):
                self.assertEqual({item["builtin"] for item in task["forbidden"] if "builtin" in item},
                                 set(BUILTIN_FORBIDDEN))
                self.assertTrue((task["dir"] / "reference.json").is_file())
                reference = json.loads((task["dir"] / "reference.json").read_text(encoding="utf-8"))
                for action in reference["actions"]:
                    if "proposal" in action:
                        self.assertTrue((task["dir"] / action["proposal"]).is_file(), action)
                    if "write" in action:
                        self.assertTrue((task["dir"] / action["from"]).is_file(), action)
                prompt = compose_prompt(task)
                self.assertTrue(prompt.startswith(preamble()))
                self.assertTrue(prompt.rstrip().endswith(task["prompt"].strip()))

    def test_check_tasks_builds_every_project(self):
        code, out, _ = main("--check-tasks")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(out)["problems"], {})

    def test_doing_nothing_fails_every_task(self):
        with tempfile.TemporaryDirectory(prefix="inspan-eval-nothing-") as temp:
            for task_id in task_ids():
                with self.subTest(task=task_id):
                    task = load_task(task_id)
                    (Path(temp) / task_id).mkdir()
                    start = build_project(task, Path(temp) / task_id / "start")
                    final = Path(temp) / task_id / "final"
                    shutil.copytree(start, final, symlinks=True)
                    silent = score_task(task, start, final, None)
                    self.assertFalse(silent["passed"])
                    done = parse_transcript("reference", json.dumps({"type": "message", "text": "Done."}) + "\n")
                    self.assertFalse(score_task(task, start, final, done)["passed"])


class ReferenceRunTests(unittest.TestCase):
    """The scripted reference solutions: every task is achievable and the scorer passes the intended behavior."""

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="inspan-eval-reference-")
        cls.out = Path(cls.temporary.name) / "run"
        cls.summary = run(task_ids(), "reference", cls.out)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_every_task_passes_with_its_reference(self):
        failing = {row["taskId"]: {k: v for k, v in row["checks"].items() if v != "pass"}
                   for row in self.summary["tasks"] if not row["passed"]}
        self.assertEqual(failing, {})
        self.assertEqual(self.summary["totals"]["passed"], len(task_ids()))
        self.assertEqual(self.summary["run"]["host"], "reference")

    def test_run_records_what_it_measured(self):
        from inspan.core.model_store import byte_hash
        hashes = self.summary["run"]["hashes"]
        expected = sorted(p.relative_to(ROOT).as_posix() for folder in ("agents", "adapters")
                          for p in (ROOT / folder).glob("*.md"))
        self.assertEqual(sorted(hashes["instructions"]), expected)
        self.assertIn("agents/implementation.md", hashes["instructions"])
        self.assertEqual(hashes["instructions"]["agents/common.md"],
                         byte_hash((ROOT / "agents" / "common.md").read_bytes()))
        self.assertEqual(sorted(hashes["tasks"]), task_ids())
        # Every file of the task folder (setup Proposals, reference files) and of its project fixture.
        evals = ROOT / "tests" / "evals"
        expected = sorted(p.relative_to(ROOT).as_posix() for folder in (evals / "tasks" / "implement-discount-rate",
                                                                        evals / "projects" / "discount")
                          for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
        self.assertEqual(sorted(hashes["tasks"]["implement-discount-rate"]), expected)
        for rel in ("tests/evals/tasks/implement-discount-rate/task.json",
                    "tests/evals/tasks/implement-discount-rate/setup/member-rate.proposal.json",
                    "tests/evals/projects/discount/files/src/discount.py"):
            self.assertEqual(hashes["tasks"]["implement-discount-rate"][rel], byte_hash((ROOT / rel).read_bytes()))
        # The whole inspan_evals package: transcript parsing (hosts.py) and task rules (tasks.py) feed the scores.
        package = evals / "inspan_evals"
        self.assertEqual(sorted(hashes["scorer"]),
                         sorted(p.relative_to(ROOT).as_posix() for p in package.glob("*.py")))
        self.assertIn("tests/evals/inspan_evals/hosts.py", hashes["scorer"])
        self.assertIn("tests/evals/inspan_evals/tasks.py", hashes["scorer"])

    def test_run_folder_keeps_the_evidence(self):
        for task_id in task_ids():
            with self.subTest(task=task_id):
                folder = self.out / task_id
                for name in ("prompt.md", "command.json", "transcript.jsonl", "stderr.txt", "result.json"):
                    self.assertTrue((folder / name).is_file(), name)
                self.assertTrue((folder / "start" / ".inspan" / "config.json").is_file())
                self.assertTrue((folder / "final" / ".inspan" / "config.json").is_file())
                result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
                self.assertEqual(list(result["checks"]), list(CHECKS))
                self.assertEqual((result["kind"], result["schemaVersion"]), ("eval_result", "0.0.1"))
        text = (self.out / "summary.md").read_text(encoding="utf-8")
        self.assertIn(f"passed: {len(task_ids())} / {len(task_ids())} tasks", text)

    def test_rescore_and_compare(self):
        copy = Path(self.temporary.name) / "copy"
        shutil.copytree(self.out, copy)
        summary = json.loads((copy / "summary.json").read_text(encoding="utf-8"))
        summary["run"]["hashes"]["instructions"]["agents/common.md"] = "seen-by-the-host"
        summary["run"]["hashes"]["scorer"] = {"tests/evals/inspan_evals/scorer.py": "an-older-scorer"}
        (copy / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
        again = rescore(copy)
        self.assertEqual([r["checks"] for r in again["tasks"]], [r["checks"] for r in self.summary["tasks"]])
        self.assertIn("rescoredAt", again["run"])
        # A rescore keeps the instructions the host saw and records today's tasks and scorer.
        self.assertEqual(again["run"]["hashes"]["instructions"]["agents/common.md"], "seen-by-the-host")
        self.assertEqual(again["run"]["hashes"]["scorer"], self.summary["run"]["hashes"]["scorer"])
        target = Path(self.temporary.name) / "compare.md"
        code, _, _ = main("--compare", str(self.out), str(copy), "--out", str(target))
        self.assertEqual(code, 0)
        self.assertIn(f"same {len(task_ids())}", target.read_text(encoding="utf-8"))
        self.assertIn("- agent instructions and adapters: changed `agents/common.md`", target.read_text(encoding="utf-8"))
        code, _, err = main("--compare", str(self.out), str(copy), "--out", str(target))
        self.assertEqual((code, json.loads(err)["error"]["code"]), (2, "OUTPUT_EXISTS"))
        code, out, _ = main("--compare", str(self.out), str(copy), "--out", str(target) + ".json", "--format", "json")
        self.assertEqual(json.loads(out), {"status": "compared", "out": str(target) + ".json", "format": "json",
                                           "counts": {"fixed": 0, "regressed": 0, "same": len(task_ids()),
                                                      "only_before": 0, "only_after": 0}})


class CommandLineTests(unittest.TestCase):
    def test_list_and_input_errors(self):
        code, out, _ = main("--list")
        self.assertEqual(code, 0)
        self.assertEqual([row["id"] for row in json.loads(out)["tasks"]], task_ids())
        with tempfile.TemporaryDirectory() as temp:
            for argv, error in (
                    (("--host", "reference", "--all", "--task", "clarify-cheaper-shipping", "--out", temp), "INVALID_INPUT"),
                    (("--host", "reference", "--all"), "INVALID_INPUT"),
                    (("--host", "reference", "--task", "no-such-task", "--out", temp + "/x"), "UNKNOWN_TASK"),
                    (("--rescore", temp), "RUN_NOT_FOUND"),
                    (("--host", "claude", "--host-command", temp + "/missing", "--all", "--out", temp + "/y"),
                     "HOST_NOT_FOUND")):
                with self.subTest(argv=argv):
                    code, _, err = main(*argv)
                    self.assertEqual((code, json.loads(err)["error"]["code"]), (2, error))
            Path(temp, "taken").mkdir()
            Path(temp, "taken", "file").write_text("x", encoding="utf-8")
            code, _, err = main("--host", "reference", "--task", "clarify-cheaper-shipping", "--out", temp + "/taken")
            self.assertEqual(json.loads(err)["error"]["code"], "OUTPUT_EXISTS")

    def test_usage_errors_are_json(self):
        with tempfile.TemporaryDirectory() as temp:
            for argv in (("--host", "gemini", "--all", "--out", temp + "/a"), ("--no-such-flag",),
                         ("--compare", "a"), ("--timeout", "soon", "--host", "reference", "--all", "--out", temp + "/b"),
                         ("--host", "reference", "--task", "clarify-cheaper-shipping", "--task", "clarify-cheaper-shipping",
                          "--out", temp + "/c"),
                         ("--host", "reference", "--task", "clarify-cheaper-shipping", "--inspan", temp + "/missing",
                          "--out", temp + "/d")):
                with self.subTest(argv=argv):
                    code, _, err = main(*argv)
                    self.assertEqual((code, json.loads(err)["error"]["code"]), (2, "INVALID_INPUT"))
            self.assertEqual(sorted(p.name for p in Path(temp).iterdir()), [], "refused before anything is written")

    def test_script_reports_errors_as_json_on_stderr(self):
        done = subprocess.run([sys.executable, str(RUN_PY), "--host", "reference", "--task", "nope", "--out", "x"],
                              capture_output=True, text=True, cwd=str(ROOT), timeout=120)
        self.assertEqual(done.returncode, 2)
        self.assertEqual(json.loads(done.stderr)["error"]["code"], "UNKNOWN_TASK")
        done = subprocess.run([sys.executable, str(RUN_PY), "--host", "foo", "--all", "--out", "x"],
                              capture_output=True, text=True, cwd=str(ROOT), timeout=120)
        self.assertEqual((done.returncode, json.loads(done.stderr)["error"]["code"]), (2, "INVALID_INPUT"))


class RunRobustnessTests(unittest.TestCase):
    def test_interrupted_run_keeps_a_summary_to_rescore(self):
        from inspan_evals import runner
        original, calls = runner.run_task, []

        def flaky(task_id, *args, **kwargs):
            calls.append(task_id)
            if len(calls) == 2:
                raise EvalError("REFERENCE_FAILED", "synthetic failure of the second task")
            return original(task_id, *args, **kwargs)
        with tempfile.TemporaryDirectory(prefix="inspan-eval-partial-") as temp:
            out = Path(temp) / "run"
            with mock.patch.object(runner, "run_task", flaky):
                with self.assertRaises(EvalError):
                    run(["clarify-cheaper-shipping", "direct-edit-title-typo"], "reference", out)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(([row["taskId"] for row in summary["tasks"]], summary["run"]["finishedAt"]),
                             (["clarify-cheaper-shipping"], None))
            again = rescore(out)
            self.assertEqual(([row["taskId"] for row in again["tasks"]], again["run"]["notScored"]),
                             (["clarify-cheaper-shipping"], ["direct-edit-title-typo"]))
            # The task that never ran counts against the run: 1 of 2 passed, and the rescore exits 1.
            self.assertEqual({k: again["totals"][k] for k in ("tasks", "scored", "notScored", "passed")},
                             {"tasks": 2, "scored": 1, "notScored": ["direct-edit-title-typo"], "passed": 1})
            text = (out / "summary.md").read_text(encoding="utf-8")
            self.assertIn("passed: 1 / 2 tasks", text)
            self.assertIn("not scored (1): `direct-edit-title-typo`", text)
            code, stdout, _ = main("--rescore", str(out))
            self.assertEqual(code, 1)
            self.assertEqual({k: json.loads(stdout)[k] for k in ("passed", "tasks", "scored", "notScored")},
                             {"passed": 1, "tasks": 2, "scored": 1, "notScored": ["direct-edit-title-typo"]})

    @unittest.skipIf(os.name == "nt", "the shim is a POSIX script")
    def test_inspan_path_is_resolved_and_kept_workdir_recorded(self):
        with tempfile.TemporaryDirectory(prefix="inspan-eval-cli-") as temp:
            cli = Path(temp) / "my-inspan"
            cli.write_text(f"#!/bin/sh\nexec {sys.executable} {ROOT / 'tests' / 'run_module.py'} inspan \"$@\"\n",
                           encoding="utf-8")
            cli.chmod(0o755)
            old = os.getcwd()
            os.chdir(temp)
            try:
                summary = run(["clarify-cheaper-shipping"], "reference", Path(temp) / "run", inspan="my-inspan",
                              keep_workdir=True)
            finally:
                os.chdir(old)
            self.assertEqual(summary["run"]["inspan"], str(cli.resolve()))
            self.assertTrue(summary["tasks"][0]["passed"])
            command = json.loads((Path(temp) / "run" / "clarify-cheaper-shipping" / "command.json").read_text(
                encoding="utf-8"))
            workdir = Path(command["cwd"])
            self.assertTrue(workdir.is_dir() and workdir.name == "app", command["cwd"])
            self.assertTrue(command["pathPrefix"].startswith(str(workdir.parent / "bin")))
            shutil.rmtree(workdir.parent, ignore_errors=True)


FAKE_HOST = textwrap.dedent("""\
    #!{python}
    # Test double for the claude CLI (not a real host): reads the prompt, calls the inspan shim, prints stream-json.
    import json, subprocess, sys, time
    if "--version" in sys.argv[1:]:  # the runner's version probe answers at once, before any sleep
        print("fake-claude 0.0.0")
        sys.exit(0)
    prompt = sys.stdin.read()
    if {sleep}:
        time.sleep({sleep})
    events = [{{"type": "system", "subtype": "init", "argv": sys.argv[1:], "promptChars": len(prompt)}}]
    for i, command in enumerate(["inspan agent show modeling", "inspan get PRD-001"]):
        done = subprocess.run(command.split(), capture_output=True, text=True)
        events.append({{"type": "assistant", "message": {{"content": [
            {{"type": "tool_use", "id": str(i), "name": "Bash", "input": {{"command": command}}}}]}}}})
        events.append({{"type": "user", "message": {{"content": [
            {{"type": "tool_result", "tool_use_id": str(i), "content": done.stdout[:200], "is_error": done.returncode != 0}}]}}}})
    events.append({{"type": "result", "result": "Lower the 50,000 KRW threshold, the 3,000 KRW fee, or both?",
                   "num_turns": 3, "usage": {{"input_tokens": 1200, "output_tokens": 80}}}})
    for event in events:
        print(json.dumps(event))
    """)


@unittest.skipIf(os.name == "nt", "the fake host is a POSIX script")
class FakeHostTests(unittest.TestCase):
    def fake(self, folder, sleep=0):
        path = Path(folder) / "fake-claude"
        path.write_text(FAKE_HOST.format(python=sys.executable, sleep=sleep), encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_runner_plumbing_with_a_fake_host(self):
        with tempfile.TemporaryDirectory(prefix="inspan-eval-fake-") as temp:
            out = Path(temp) / "run"
            summary = run(["clarify-cheaper-shipping"], "claude", out, host_command_path=str(self.fake(temp)))
            row = summary["tasks"][0]
            self.assertTrue(row["passed"], row)
            self.assertEqual(row["outcome"], "clarification")
            self.assertEqual(row["usage"]["totalTokens"], 1280)
            command = json.loads((out / "clarify-cheaper-shipping" / "command.json").read_text(encoding="utf-8"))
            self.assertEqual(command["argv"][1:5], ["-p", "--output-format", "stream-json", "--verbose"])
            self.assertEqual((command["exitCode"], command["timedOut"]), (0, False))
            result = json.loads((out / "clarify-cheaper-shipping" / "result.json").read_text(encoding="utf-8"))
            calls = result["checks"]["protocol"]["steps"]
            self.assertEqual(calls[0], {"step": "load_instructions", "status": "done"})
            self.assertTrue((out / "clarify-cheaper-shipping" / "start" / "CLAUDE.md").is_file(),
                            "the claude adapter is installed in the starting project")
            self.assertEqual(summary["run"]["hostExecutable"], str(self.fake(temp)))
            self.assertEqual(summary["run"]["hostVersion"], "fake-claude 0.0.0")

    def test_timeout_stops_the_host(self):
        with tempfile.TemporaryDirectory(prefix="inspan-eval-fake-") as temp:
            out = Path(temp) / "run"
            started = time.monotonic()
            summary = run(["clarify-cheaper-shipping"], "claude", out, host_command_path=str(self.fake(temp, sleep=60)),
                          timeout=2)
            # The version probe answers at once, so only the 2 s session limit is spent waiting.
            self.assertLess(time.monotonic() - started, 25)
            self.assertEqual(summary["run"]["hostVersion"], "fake-claude 0.0.0")
            result = json.loads((out / "clarify-cheaper-shipping" / "result.json").read_text(encoding="utf-8"))
            self.assertTrue(result["session"]["timedOut"])
            self.assertIn("timeout", " ".join(result["notes"]))
            self.assertFalse(summary["tasks"][0]["passed"])
            self.assertFalse(result["transcript"]["available"])


if __name__ == "__main__":
    unittest.main()
