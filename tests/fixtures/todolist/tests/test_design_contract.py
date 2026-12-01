"""Apply the proposed model in a disposable fixture and detect code/design drift."""
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_design import EXAMPLE, compare_contracts, load_design, read_implementation
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.proposal_compiler import compile_proposal
from inspan.core.query import ModelQuery
from inspan.core.validate import validate_project


class DesignContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="inspan-todo-test-")
        cls.addClassCleanup(cls.directory.cleanup)
        cls.project = Path(cls.directory.name) / ".inspan"
        for folder in ("model/nodes", "model/edges", "model/views", "changes"):
            (cls.project / folder).mkdir(parents=True, exist_ok=True)
        (cls.project / "config.json").write_bytes((EXAMPLE / ".inspan/config.json").read_bytes())
        cls.apply_fixture_proposal("bootstrap.proposal.json")
        cls.initial_nodes = load_design(cls.project)
        cls.initial_bytes = {
            path.relative_to(cls.project): path.read_bytes()
            for path in (cls.project / "model").rglob("*.json")
        }
        cls.initial_history = {
            path.name: path.read_bytes() for path in (cls.project / "changes").glob("*.json")
        }
        cls.apply_fixture_proposal("hold.proposal.json")
        cls.nodes = load_design(cls.project)
        cls.implementation = read_implementation()

    @classmethod
    def apply_fixture_proposal(cls, filename):
        proposal = json.loads((EXAMPLE / "design" / filename).read_text())
        change, _ = compile_proposal(proposal, cls.project)
        prepared = prepare_apply(cls.project, change)
        # Synthetic approval is confined to this disposable test fixture.
        result = apply_changeset(cls.project, prepared, {
            "status": "approved", "requestHash": prepared["requestHash"],
            "approvedBy": "automated-disposable-test-fixture",
            "approvedAt": datetime.now(timezone.utc).isoformat(),
        })
        if result["status"] != "applied":
            raise AssertionError(result)

    def test_applied_model_matches_implementation(self):
        self.assertEqual(compare_contracts(self.nodes, self.implementation), [])

    def test_new_domain_state_requires_implementation_review(self):
        nodes = copy.deepcopy(self.nodes)
        nodes["state_rules"]["content"]["states"].append("archived")
        errors = compare_contracts(nodes, self.implementation)
        self.assertTrue(any("domain states" in error for error in errors), errors)
        self.assertTrue(any("UI filters" in error for error in errors), errors)

    def test_removed_transition_detects_drift(self):
        nodes = copy.deepcopy(self.nodes)
        nodes["state_rules"]["content"]["transitions"].pop()
        self.assertTrue(any("domain transitions" in error
                            for error in compare_contracts(nodes, self.implementation)))

    def test_storage_key_drift_is_detected(self):
        implementation = copy.deepcopy(self.implementation)
        implementation["storageKey"] = "unexpected.storage"
        self.assertTrue(any("storageKey" in error
                            for error in compare_contracts(self.nodes, implementation)))

    def test_applied_graph_and_history_are_valid(self):
        errors, _ = validate_project(self.project, quiet=True)
        self.assertEqual(errors, [])
        self.assertEqual(len(list((self.project / "model/nodes").glob("*.json"))), 8)
        self.assertEqual(len(list((self.project / "model/edges").glob("*.json"))), 13)
        history = [json.loads(path.read_text()) for path in (self.project / "changes").glob("*.json")]
        self.assertEqual([item["status"] for item in history], ["applied", "applied"])

    def test_unaffected_nodes_edges_and_initial_history_are_preserved(self):
        unchanged_ids = {self.nodes[role]["id"] for role in ("create_task", "engineering")}
        for path, before in self.initial_bytes.items():
            if path.parts[1] == "edges" or path.stem in unchanged_ids:
                self.assertEqual((self.project / path).read_bytes(), before, str(path))
        for filename, before in self.initial_history.items():
            self.assertEqual((self.project / "changes" / filename).read_bytes(), before)
        for role, node in self.nodes.items():
            self.assertEqual(node["revision"], 1 if node["id"] in unchanged_ids else 2, role)

    def test_original_design_detects_the_new_application_contract(self):
        errors = compare_contracts(self.initial_nodes, self.implementation)
        self.assertTrue(any("domain states" in error for error in errors), errors)
        self.assertTrue(any("storage statuses" in error for error in errors), errors)

    def test_state_change_has_five_downstream_candidates(self):
        impact = ModelQuery(self.project).impact(
            self.nodes["state_rules"]["id"], ["/content/states"],
        )
        self.assertEqual(
            {item["nodeId"] for item in impact},
            {self.nodes[role]["id"] for role in
             ("product", "experience", "storage", "create_task", "change_status")},
        )


if __name__ == "__main__":
    unittest.main()
