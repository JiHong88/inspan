#!/usr/bin/env python3
"""Run the curated, local harness regressions without discovery or an LLM host."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import sys
import time
import unittest
import uuid


ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests" / "harness_quick.json"
SELECTOR = re.compile(r"test_[A-Za-z0-9_]+\.[A-Za-z_][A-Za-z0-9_]*\.test_[A-Za-z0-9_]+\Z")


def read_manifest(path: Path = MANIFEST) -> dict:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("groups"), dict) or not document["groups"]:
        raise ValueError("manifest needs version 1 and nonempty groups")
    seen = set()
    for name, group in document["groups"].items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", name) or not isinstance(group, dict):
            raise ValueError("invalid manifest group")
        tests = group.get("tests")
        scope = group.get("scope")
        if not isinstance(tests, list) or not tests:
            raise ValueError(f"{name}: no selected tests")
        if not isinstance(scope, list) or not scope or not all(isinstance(s, str) and s.strip() for s in scope):
            raise ValueError(f"{name}: scope must describe the selected checks")
        for selector in tests:
            if not isinstance(selector, str) or not SELECTOR.fullmatch(selector):
                raise ValueError(f"{name}: use an exact module.Class.test_method selector: {selector!r}")
            if selector in seen:
                raise ValueError(f"duplicate test selector: {selector}")
            seen.add(selector)
    limits = document.get("limits")
    if not isinstance(limits, list) or not limits or not all(isinstance(s, str) and s.strip() for s in limits):
        raise ValueError("manifest must state its limits")
    return document


def select_tests(manifest: dict, groups: list[str] | None = None) -> list[tuple[str, str]]:
    names = list(dict.fromkeys(groups or manifest["groups"]))
    if not names or any(name not in manifest["groups"] for name in names):
        raise ValueError("select at least one known test group")
    return [(name, selector) for name in names for selector in manifest["groups"][name]["tests"]]


@contextmanager
def test_directory(directory: Path):
    previous, old_path = Path.cwd(), sys.path[:]
    try:
        os.chdir(directory)
        sys.path.insert(0, str(directory))
        sys.path.insert(1, str(ROOT / "src"))
        yield
    finally:
        os.chdir(previous)
        sys.path[:] = old_path


def load_suite(selected: list[tuple[str, str]]) -> unittest.TestSuite:
    """Each selector must resolve to exactly its named test, never a whole module."""
    if not selected:
        raise ValueError("zero selected tests")
    suite = unittest.TestSuite()
    for _, selector in selected:
        if not SELECTOR.fullmatch(selector):
            raise ValueError(f"invalid exact test selector: {selector}")
        loader = unittest.TestLoader()
        try:
            loaded = loader.loadTestsFromName(selector)
        except Exception as exc:
            raise ValueError(f"test selector did not resolve: {selector}: {exc}") from exc
        tests = list(loaded)
        if loader.errors or len(tests) != 1 or not isinstance(tests[0], unittest.TestCase) or tests[0].id() != selector:
            detail = "\n".join(loader.errors).strip()
            raise ValueError(f"test selector did not resolve: {selector}" + (f"\n{detail}" if detail else ""))
        suite.addTest(tests[0])
    return suite


class ReportResult(unittest.TestResult):
    """Keep one timed row per test, including fixture errors and subtest failures."""
    def __init__(self, output: io.StringIO):
        super().__init__()
        self.output = output
        self.rows: list[dict] = []
        self.active: dict | None = None
        self.started = 0.0
        self.offset = 0

    def startTest(self, test):
        super().startTest(test)
        self.active = {"id": test.id(), "status": "pass", "durationSeconds": 0.0, "details": []}
        self.rows.append(self.active)
        self.started, self.offset = time.perf_counter(), self.output.tell()

    def stopTest(self, test):
        if self.active is not None:
            self.active["durationSeconds"] = round(time.perf_counter() - self.started, 6)
            self.active["output"] = self.output.getvalue()[self.offset:]
        self.active = None
        super().stopTest(test)

    def outcome(self, test, status, detail):
        row = self.active
        if row is None:
            row = {"id": test.id(), "status": status, "durationSeconds": 0.0, "details": [], "output": ""}
            self.rows.append(row)
        # A later skip must not hide an earlier failed subtest.
        priority = {"pass": 0, "skip": 1, "expected_failure": 2, "unexpected_success": 3, "fail": 4, "error": 5}
        if priority[status] >= priority[row["status"]]:
            row["status"] = status
        row["details"].append(detail)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.outcome(test, "fail", self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super().addError(test, err)
        self.outcome(test, "error", self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.outcome(test, "skip", reason)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.outcome(test, "expected_failure", self._exc_info_to_string(err, test))

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.outcome(test, "unexpected_success", "test marked expectedFailure unexpectedly passed")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self.outcome(test, "fail" if issubclass(err[0], test.failureException) else "error",
                         f"{subtest.id()}\n{self._exc_info_to_string(err, subtest)}")


def execute_suite(suite: unittest.TestSuite) -> dict:
    output = io.StringIO()
    result = ReportResult(output)
    started = time.perf_counter()
    with redirect_stdout(output), redirect_stderr(output):
        suite.run(result)
    counts = {name: sum(row["status"] == name for row in result.rows)
              for name in ("pass", "fail", "error", "skip", "expected_failure", "unexpected_success")}
    return {"status": "pass" if result.testsRun > 0 and counts["pass"] == len(result.rows) else "fail",
            "testsRun": result.testsRun, "counts": counts, "tests": result.rows,
            "durationSeconds": round(time.perf_counter() - started, 6), "output": output.getvalue()}


def report_directory(out: str | Path | None = None, *, root: Path = ROOT) -> Path:
    allowed = root.resolve() / "runs"
    if allowed.resolve() != allowed:
        raise ValueError("runs must be a repository-local directory, not a symlink")
    if out is None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
        candidate = allowed / "harness-quick" / f"{stamp}-{uuid.uuid4().hex[:8]}"
    else:
        candidate = Path(out).expanduser().resolve()
    candidate = candidate.resolve()
    if candidate == allowed or not candidate.is_relative_to(allowed):
        raise ValueError("--out must be a new directory strictly inside this repository's runs/")
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate


def write_report(directory: Path, report: dict) -> None:
    with (directory / "report.json").open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    lines = ["# Harness quick regression report", "", f"Status: **{report['status']}**", "",
             f"Tests run: {report['testsRun']}; duration: {report['durationSeconds']:.3f}s.",
             "Counts: " + ", ".join(f"{key}={value}" for key, value in report["counts"].items()), "",
             "## Checked scope", ""]
    lines.extend(f"- {group}: {description}" for group, descriptions in report["checkedScope"].items() for description in descriptions)
    lines.extend(["", "## Limits", ""])
    lines.extend(f"- {limit}" for limit in report["limits"])
    lines.extend(["", "## Tests", "", "| Test | Status | Seconds |", "| --- | --- | ---: |"])
    lines.extend(f"| `{row['id']}` | {row['status']} | {row['durationSeconds']:.3f} |" for row in report["tests"])
    if report.get("error"):
        lines.extend(["", "## Runner error", "", "```text", report["error"], "```"])
    for row in report["tests"]:
        if row["details"]:
            lines.extend(["", f"### {row['id']}", "", "```text", "\n".join(row["details"]), "```"])
    with (directory / "report.md").open("x", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="validate and list exact selected test IDs without running them")
    parser.add_argument("--group", action="append", help="select a manifest group (repeatable; default: every group)")
    parser.add_argument("--out", help="fresh report directory inside repository runs/ (default: runs/harness-quick/<UTC-unique>)")
    args = parser.parse_args(argv)
    directory = None
    try:
        manifest = read_manifest()
        selected = select_tests(manifest, args.group)
        if args.list:
            with test_directory(ROOT / "tests"):
                load_suite(selected)
            for group, selector in selected:
                print(f"{group}\t{selector}")
            return 0
        directory = report_directory(args.out)
        groups = list(dict.fromkeys(group for group, _ in selected))
        report = {"schemaVersion": 1, "createdAt": datetime.now(timezone.utc).isoformat(),
                  "interpreter": sys.executable, "manifest": str(MANIFEST.relative_to(ROOT)),
                  "groups": groups, "selectedTests": [selector for _, selector in selected],
                  "checkedScope": {group: manifest["groups"][group]["scope"] for group in groups},
                  "limits": manifest["limits"]}
        try:
            with test_directory(ROOT / "tests"):
                report.update(execute_suite(load_suite(selected)))
        except Exception as exc:
            report.update(status="fail", testsRun=0, durationSeconds=0.0, tests=[], output="",
                          counts={"pass": 0, "fail": 0, "error": 1, "skip": 0,
                                  "expected_failure": 0, "unexpected_success": 0}, error=str(exc))
        write_report(directory, report)
        print(f"{report['status']}: {report['testsRun']} tests, {report['durationSeconds']:.3f}s; "
              + ", ".join(f"{key}={value}" for key, value in report["counts"].items()))
        print(f"Report: {directory / 'report.md'}")
        if report["status"] != "pass":
            if report.get("error"):
                print(report["error"], file=sys.stderr)
            for row in report["tests"]:
                if row["status"] != "pass":
                    print(f"{row['status']}: {row['id']}", file=sys.stderr)
                    for detail in row["details"]:
                        print(detail, file=sys.stderr)
        return 0 if report["status"] == "pass" else 1
    except (OSError, ValueError) as exc:
        print(f"harness quick: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
