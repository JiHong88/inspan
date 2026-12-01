"""Fixed TodoList regression replay; never an executor for an existing project.

All approvals/decisions here are synthetic fixture data. The host AI follows
agents/implementation.md for real projects and obtains their required consent.
Evidence below is example output, not a new Core execution contract.
"""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tests/fixtures/todolist"
# Test case names declared as units of tests/title-limit.test.mjs (declared, not extracted).
TITLE_TESTS = ("accepted requirement is 160 UTF-16 units after trimming",
               "the existing JS string-length convention is preserved",
               "old v1 data remains readable and status changes preserve identity/title",
               "160-unit titles persist with the same key/version and reject invalid stored data",
               "the real input hint advertises the accepted boundary")
sys.path.insert(0, str(ROOT / "src"))
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.artifact_observation import record_artifact_observation, get_artifact_status
from inspan.core.query import ModelQuery
from inspan.core.impact_review import prepare_impact_review, record_impact_review, get_impact_reviews
from inspan.code.implementation_check import implementation_check
from inspan.code.test_runs import record_test_run
from inspan.core.model_store import encode_json
from inspan.core.project import init_project
from inspan.core.proposal_compiler import compile_proposal


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encode_json(value))


def proposal(operations, label):
    return {"schemaVersion": "0.0.1", "kind": "modeling_proposal",
            "proposalId": "prop_workflow_" + label, "status": "ready",
            "summary": "Synthetic TodoList replay: " + label,
            "operations": operations, "questions": []}


def run_command(argv, cwd, kind):
    """Only called with fixed commands below, never strings from model content."""
    result = {"argv": argv, "cwd": str(cwd), "kind": kind, "startedAt": timestamp(),
              "status": "unverified", "exitCode": None}
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        completed = subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=30, check=False)
        result.update(exitCode=completed.returncode, stdout=completed.stdout, stderr=completed.stderr)
        if kind == "node_tests":
            # Counts are kept for failed runs too: the recorded test run reports them as observed.
            result["counts"] = {key: int(value) for key, value in re.findall(
                r"^# (tests|pass|fail|cancelled|skipped|todo) (\d+)\s*$", completed.stdout, re.M)}
        if completed.returncode != 0:
            result["status"] = "failed"
        elif kind == "node_tests":
            counts = result["counts"]
            # 30 existing regressions plus five independent boundary tests.
            if (counts.get("tests") == counts.get("pass") == 35
                    and all(counts.get(k) == 0 for k in ("fail", "cancelled", "skipped", "todo"))):
                result["status"] = "passed"
        else:
            report = json.loads(completed.stdout)
            result["report"] = report
            if report.get("status") == "passed" and report.get("errors") == []:
                result["status"] = "passed"
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        result["error"] = str(error)
    result["finishedAt"] = timestamp()
    return result


class TodoWorkflow:
    """Owns only a newly created fixture; does not open/resume user projects."""
    def __init__(self, directory):
        directory = Path(directory).expanduser().absolute()
        # mkdir(exist_ok=False) refuses existing files, directories and symlinks.
        directory.mkdir()
        self.root = directory.resolve()
        self.project = self.root / ".inspan"
        self.evidence = self.root / "workflow-evidence"
        self.review_changes = []
        self.source_change = None
        self.followup_change = None
        self.changed_files = []
        self.repaired_roles = {"storage", "create_task", "experience"}
        self.mapping = read(SOURCE / "implementation-map.json")
        self.nodes = {b["role"]: b["nodeId"] for b in self.mapping["bindings"]}
        for name in ("dist", "tests"):
            shutil.copytree(SOURCE / name, self.root / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for name in ("README.md", "serve.py", "check_design.py", "implementation-map.json"):
            shutil.copyfile(SOURCE / name, self.root / name)
        shutil.copyfile(Path(__file__).with_name("title-limit.test.mjs"),
                        self.root / "tests/title-limit.test.mjs")
        init_project(self.root, name="Synthetic implementation workflow fixture", mode="strict")
        # The TodoList model predates the content bindings init writes; replay it under the same Config.
        config = read(self.project / "config.json")
        config.pop("validation")
        save(self.project / "config.json", config)
        for label in ("bootstrap", "hold"):
            self.commit(read(SOURCE / f"design/{label}.proposal.json"), label)
        self.required_bindings = self._bindings()
        operations = []
        for index, (path, bindings) in enumerate(sorted(self.required_bindings.items())):
            artifact = {"path": path, "bindings": bindings}
            if path in self.units:
                artifact["units"] = self.units[path]
            operations.append({"opId": f"op_file_{index}", "action": "create_artifact",
                               "basis": "source_explicit", "reason": "Explicit fixture map and check inputs",
                               "tempId": f"tmp:file_{index}", "artifact": artifact})
        self.commit(proposal(operations, "registry"), "registry")
        self.original_nodes = deepcopy(ModelQuery(self.project).nodes)
        self.original_edges = deepcopy(ModelQuery(self.project).edges)

    def _bindings(self):
        result = {}
        def bind(path, node, relation):
            bindings = result.setdefault(path, [])
            if not any(b["nodeId"] == node and b["relation"] == relation for b in bindings):
                bindings.append({"nodeId": node, "relation": relation, "status": "confirmed",
                                 "reason": "Inspected fixed TodoList fixture responsibility"})
        for item in self.mapping["bindings"]:
            for kind, relation in (("files", "implements"), ("tests", "verifies")):
                for path in item[kind]:
                    bind(path, item["nodeId"], relation)
        for role in ("state_rules", "storage", "create_task", "experience", "change_status"):
            for path in ("check_design.py", "implementation-map.json", "tests/title-limit.test.mjs"):
                bind(path, self.nodes[role], "verifies")
        # Units narrow where the title limit lives. The scoped bindings replace the whole-file
        # bindings for the same Node and relation, so the file is not bound twice.
        self.units = {
            "dist/todo.mjs": [{"tempId": "tmp:title_limit", "kind": "symbol", "name": "TITLE_MAX_LENGTH"}],
            "tests/title-limit.test.mjs": [{"tempId": f"tmp:case_{i}", "kind": "test", "name": name}
                                           for i, name in enumerate(TITLE_TESTS)],
        }
        scoped = [("dist/todo.mjs", "storage", "implements", "tmp:title_limit"),
                  ("dist/todo.mjs", "create_task", "implements", "tmp:title_limit"),
                  ("tests/title-limit.test.mjs", "create_task", "verifies", "tmp:case_0")]
        for path, role, relation, unit in scoped:
            node = self.nodes[role]
            result[path] = [b for b in result[path] if (b["nodeId"], b["relation"]) != (node, relation)]
            result[path].append({"nodeId": node, "relation": relation, "status": "confirmed",
                                 "reason": "Title limit constant and its boundary test",
                                 "unitId": unit, "nodePath": "/content/titleMaxLength"})
        return result

    def commit(self, value, label, *, approve=True):
        change, _ = compile_proposal(value, self.project)
        prepared = prepare_apply(self.project, change)
        folder = self.evidence / "design" / label
        save(folder / "proposal.json", value)
        save(folder / "prepared.json", prepared)
        approval = None
        if approve:
            approval = {"status": "approved", "requestHash": prepared["requestHash"],
                        "approvedBy": "SYNTHETIC fixture approver — not user consent",
                        "approvedAt": timestamp()}
            save(folder / "synthetic-approval.json", approval)
        result = apply_changeset(self.project, prepared, approval)
        save(folder / "result.json", result)
        if result["status"] != "applied":
            raise RuntimeError(f"Fixture Apply did not commit: {result['status']}")
        return result["changeSetId"]

    def edit_node(self, role, changes):
        node = ModelQuery(self.project).get_node(self.nodes[role])
        return {"opId": "op_" + role, "action": "update_node", "basis": "source_explicit",
                "reason": "Fictional request: 160 UTF-16 units, preserving storage/status contracts",
                "nodeId": node["id"], "expectedRevision": node["revision"], "changes": changes}

    def change_design(self, *, approve=True):
        if self.source_change is not None:
            raise RuntimeError("Design already applied; resume verification instead")
        # Reproduce an inherited applied source change, then repair its consumers.
        # Both stages remain explicitly unfinished until the final verification.
        op = self.edit_node("state_rules", [{"op": "replace", "path": "/content/rules/1",
                         "value": "제목은 앞뒤 공백 제거 후 1~160 UTF-16 코드 단위다."}])
        self.source_change = self.commit(proposal([op], "source"), "source", approve=approve)
        self.review_changes.append(self.source_change)
        ops = [self.edit_node("storage", [{"op": "replace", "path": "/content/titleMaxLength", "value": 160}]),
               self.edit_node("create_task", [
                   {"op": "replace", "path": "/content/titleMaxLength", "value": 160},
                   {"op": "replace", "path": "/content/scenarios/1", "value": "160 UTF-16 코드 단위를 넘는 제목은 거부한다."}]),
               self.edit_node("experience", [{"op": "add", "path": "/content/titleMaxLength", "value": 160}])]
        self.followup_change = self.commit(proposal(ops, "followup"), "followup", approve=approve)
        self.review_changes.append(self.followup_change)

    def edit_code(self):
        if not self.followup_change:
            raise RuntimeError("Apply the fixture design before editing implementation")
        replacements = {
            "dist/todo.mjs": ("export const TITLE_MAX_LENGTH = 120;", "export const TITLE_MAX_LENGTH = 160;"),
            "dist/index.html": ("120자 이내 · Enter로 추가", "160자 이내 · Enter로 추가"),
            "tests/todo.test.mjs": ("options).tasks[0].title.length, 120);", "options).tasks[0].title.length, 160);"),
            "README.md": ("1~120자", "1~160자"),
        }
        # Check every anchor before any write; this is still not a code transaction.
        pending = {}
        for name, (old, new) in replacements.items():
            path = self.root / name
            content = path.read_text(encoding="utf-8")
            if content.count(old) != 1:
                raise RuntimeError(f"Unexpected fixture source at {name}")
            pending[path] = content.replace(old, new)
        for path, content in pending.items():
            path.write_text(content, encoding="utf-8")
        self.changed_files = sorted(replacements)

    def _check_coverage(self, query):
        # Example-specific expected responsibility map, not a generic Core policy.
        # Unit IDs are issued by Core, so compare Node, relation and Node path.
        key = lambda b: (b["nodeId"], b["relation"], b.get("nodePath"))
        for path, expected in self.required_bindings.items():
            found = query.get_artifacts(path=path)
            if len(found) != 1 or not {key(b) for b in expected} <= {key(b) for b in found[0]["bindings"]}:
                raise RuntimeError(f"Fixture connection coverage missing: {path}")

    def verify(self):
        if not self.followup_change:
            raise RuntimeError("No complete design handoff for verification")
        run_dir = self.evidence / "checks" / uuid4().hex
        summary = {"status": "incomplete", "stage": "prepare", "runDirectory": str(run_dir),
                   "checks": [], "observations": [], "reviews": [],
                   "directNodeIds": [self.nodes[r] for r in ("state_rules", "storage", "create_task", "experience")],
                   "limits": ["Fixture decisions/approvals, not independent semantic validation",
                              "No browser interaction; legacy Python fixture tests are not run here",
                              "Before/after bytes only; no continuous snapshot or environment guarantee",
                              "Per-record publication; application code is outside JSON rollback"]}
        try:
            query = ModelQuery(self.project)
            self._check_coverage(query)
            reviews = [prepare_impact_review(self.project, cid, item["nodeId"], track_artifacts=True)
                       for cid in self.review_changes
                       for item in get_impact_reviews(self.project, cid)["items"]]
            artifacts = [a["id"] for a in query.get_artifacts()]
            save(run_dir / "before.json", {"reviews": reviews, "artifacts": artifacts})
            # The bytes the checks run on: a file edited during the checks is then no longer current, and the
            # test run and reviews that cite these observations are refused.
            summary["stage"] = "observations"
            observed = {}
            for artifact_id in artifacts:
                record = record_artifact_observation(self.project, artifact_id, outside=None)["record"]
                observed[artifact_id] = record["id"]
                summary["observations"].append({"artifactId": artifact_id, "observationId": record["id"]})
                save(run_dir / "result.json", summary)
            summary["stage"] = "checks"
            summary["runtimes"] = {"python": sys.version, "nodeExecutable": shutil.which("node")}
            commands = [([shutil.which("node") or "node", "--test", "--test-reporter=tap",
                          "tests/todo.test.mjs", "tests/title-limit.test.mjs"], "node_tests"),
                        ([sys.executable, "check_design.py"], "design_contract")]
            for argv, kind in commands:
                summary["checks"].append(run_command(argv, self.root, kind))
                save(run_dir / "result.json", summary)
            statuses = [check["status"] for check in summary["checks"]]
            validation = "failed" if "failed" in statuses else "passed" if all(s == "passed" for s in statuses) else "unverified"
            summary["stage"] = "test_run"
            # Record the Node test run exactly as executed (session-reported); a failing run stays failing.
            # A command that never ran (no exit code) is not a run and is not recorded.
            node_check = summary["checks"][0]
            if node_check.get("exitCode") is None:
                summary["testRun"] = {"status": "not_recorded", "reason": "the Node test command did not run"}
            else:
                counts = node_check.get("counts", {})
                query = ModelQuery(self.project)
                test_code = [query.get_artifacts(path=p)[0]["id"]
                             for p in ("tests/todo.test.mjs", "tests/title-limit.test.mjs")]
                report = {"changeSetId": self.followup_change, "nodeIds": [self.nodes["create_task"]],
                          "artifactIds": test_code,
                          "command": {"argv": [str(a) for a in node_check["argv"]], "cwd": "."},
                          "startedAt": node_check["startedAt"], "finishedAt": node_check["finishedAt"],
                          "exitCode": node_check["exitCode"]}
                if counts:
                    report["summary"] = {"passed": counts.get("pass", 0),
                                         "failed": counts.get("fail", 0) + counts.get("cancelled", 0),
                                         "skipped": counts.get("skipped", 0) + counts.get("todo", 0)}
                run = record_test_run(self.project, report)["record"]
                summary["testRun"] = {"recordId": run["id"], "outcome": run["outcome"]}
            save(run_dir / "result.json", summary)
            summary["stage"] = "reviews"
            evidence = [{"reference": str(run_dir / "result.json"),
                         "description": "Actual fixed TodoList commands/output; bounded implementation checks only"}]
            for index, request in enumerate(reviews):
                repaired = (request["changeSetId"] == self.source_change
                            and request["nodeId"] in {self.nodes[r] for r in self.repaired_roles})
                disposition = ("addressed" if repaired else "no_change") if validation == "passed" else "review_required"
                request["artifactEvidence"] = [{"artifactId": a["artifactId"], "observationId": observed[a["artifactId"]]}
                                               for a in request["artifactScope"]]
                request["assessment"] = {
                    "actor": {"kind": "agent", "name": "Fixed TodoList fixture replay"},
                    "disposition": disposition,
                    "reason": ("Consumer limit/hint contracts updated in committed follow-up." if repaired else
                               "Product/status obligations retain their meaning; implementation checks are separate.")
                              + " Fixed fixture assessment; semantic validation remains unverified.",
                    "evidence": evidence,
                    "followUpChangeSetIds": [self.followup_change] if disposition == "addressed" else [],
                    "validation": {"semantic": {"status": "unverified", "evidence": []},
                                   "implementation": {"status": validation, "evidence": evidence}}}
                save(run_dir / f"review-{index}.json", request)
                record = record_impact_review(self.project, request)["record"]
                summary["reviews"].append({"changeSetId": request["changeSetId"], "nodeId": request["nodeId"], "recordId": record["id"]})
                save(run_dir / "result.json", summary)
            summary["stage"] = "freshness"
            self._check_coverage(ModelQuery(self.project))
            states = [item for cid in self.review_changes for item in get_impact_reviews(self.project, cid)["items"]]
            if any(i["state"] != "current" or i["implementationFreshness"] != "current" for i in states):
                raise RuntimeError("Review evidence drifted during publication")
            if any(get_artifact_status(self.project, aid)["state"] != "current" for aid in observed):
                raise RuntimeError("Observed input drifted during publication")
            summary["stage"] = "implementation_check"
            check = implementation_check(self.project, self.followup_change, changed_files=self.changed_files)
            summary["implementationCheck"] = {"status": check["status"],
                                              "items": sorted(i["kind"] for i in check["items"])}
            complete = check["status"] == "complete"
            summary["status"] = "checks_passed" if validation == "passed" and complete else "needs_work"
            summary["stage"] = "reported"
        except Exception as error:
            summary["error"] = {"type": type(error).__name__, "code": getattr(error, "code", None), "message": str(error)}
        save(run_dir / "result.json", summary)
        return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New fixture directory; existing paths are refused")
    args = parser.parse_args()
    workflow = TodoWorkflow(args.output)
    workflow.change_design()
    before = workflow.verify()
    if before["status"] != "needs_work":
        raise RuntimeError(f"Expected real failure before code changes: {before['status']}")
    workflow.edit_code()
    after = workflow.verify()
    result = {"project": str(workflow.root), "before": before, "after": after}
    save(workflow.evidence / "summary.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if after["status"] == "checks_passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
