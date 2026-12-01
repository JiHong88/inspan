#!/usr/bin/env python3
"""Example-specific code/model contract check. Does not mark Core validation as verified."""
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys

EXAMPLE = Path(__file__).resolve().parent
ROOT = EXAMPLE.parents[1]
sys.path.insert(0, str(ROOT / "src"))
from inspan.core.query import ModelQuery
from inspan.core.validate import validate_project


class FilterParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.filters = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "button" and "data-filter" in values:
            self.filters.append(values["data-filter"])


def read_implementation():
    # Read real module exports and create an actual task; no duplicated contract fixture.
    source = """
const m = await import(process.argv[1]);
const sample = m.addTask(m.decodeState(null), 'contract probe');
console.log(JSON.stringify({
    states: m.STATUSES, labels: m.STATUS_LABELS, transitions: m.ALLOWED_TRANSITIONS,
    defaultStatus: sample.tasks[0].status, taskFields: Object.keys(sample.tasks[0]),
    titleMaxLength: m.TITLE_MAX_LENGTH, storageKey: m.STORAGE_KEY,
    schemaVersion: sample.schemaVersion, checkboxBehavior: m.CHECKBOX_STATUS
}));
"""
    result = subprocess.run(
        ["node", "--input-type=module", "-e", source, (EXAMPLE / "dist/todo.mjs").as_uri()],
        check=True, capture_output=True, text=True,
    )
    implementation = json.loads(result.stdout)
    parser = FilterParser()
    parser.feed((EXAMPLE / "dist/index.html").read_text())
    implementation["filters"] = parser.filters
    return implementation


def compare_contracts(nodes, implementation):
    errors = []

    def check(label, expected, actual):
        if expected != actual:
            errors.append(f"{label}: design={expected!r}, implementation={actual!r}")

    domain = nodes["state_rules"]["content"]
    storage = nodes["storage"]["content"]
    creation = nodes["create_task"]["content"]
    change = nodes["change_status"]["content"]
    check("domain states", domain["states"], implementation["states"])
    pairs = lambda transitions: sorted((item["from"], item["to"]) for item in transitions)
    check("domain transitions", pairs(domain["transitions"]), pairs(implementation["transitions"]))
    check("UI labels", nodes["experience"]["content"]["statusLabels"], implementation["labels"])
    check("UI filters", ["all", *domain["states"]], implementation["filters"])
    check("storage statuses", storage["allowedStatuses"], implementation["states"])
    check("feature statuses", change["allowedStatuses"], implementation["states"])
    check("checkbox behavior", change["checkboxBehavior"], implementation["checkboxBehavior"])
    for field in ("defaultStatus", "titleMaxLength"):
        check(f"storage {field}", storage[field], implementation[field])
        check(f"creation {field}", creation[field], implementation[field])
    for field in ("storageKey", "schemaVersion"):
        check(f"storage {field}", storage[field], implementation[field])
    check("storage task fields", sorted(storage["taskFields"]), sorted(implementation["taskFields"]))
    return errors


def load_design(project=EXAMPLE / ".inspan"):
    mapping = json.loads((EXAMPLE / "implementation-map.json").read_text())
    query = ModelQuery(project)
    nodes = {}
    for binding in mapping["bindings"]:
        try:
            nodes[binding["role"]] = query.get_node(binding["nodeId"])
        except (KeyError, ValueError) as exc:
            raise ValueError("공식 설계 Node가 없습니다. 검토·승인된 초기 계획을 먼저 적용하세요.") from exc
        for file in binding["files"] + binding["tests"]:
            path = (EXAMPLE / file).resolve()
            if not path.is_relative_to(EXAMPLE) or not path.is_file():
                raise ValueError(f"Missing or invalid implementation reference: {file}")
    return nodes


def main():
    try:
        nodes = load_design()
        errors, warnings = validate_project(EXAMPLE / ".inspan", quiet=True)
        errors.extend(compare_contracts(nodes, read_implementation()))
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        print(json.dumps({"status": "not_verified", "reason": str(exc)}, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps({
        "status": "failed" if errors else "passed",
        "scope": "TodoList state, transition, storage and UI label/filter contracts only",
        "errors": errors,
        "coreWarnings": warnings,
        "coreSemanticValidation": "unverified",
    }, ensure_ascii=False, indent=2))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
