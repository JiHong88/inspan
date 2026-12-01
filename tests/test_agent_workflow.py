"""Regression checks for artifacts from one live AI/user interview.

These replay saved Proposals through Core; they do not execute or grade an LLM.
"""

import _paths  # noqa: F401  (puts src/ first on sys.path)
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
from inspan.core.apply_engine import ApplyError, apply_changeset, prepare_apply
from inspan.core.query import ModelQuery
from inspan.core.project import init_project
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import validate_proposal
from project_support import without_content_bindings

CASE = ROOT / "tests/fixtures/agent-evaluation"


def fixture(name):
    return json.loads((CASE / name).read_text(encoding="utf-8"))


def snapshot(directory):
    return {path.relative_to(directory): path.read_bytes()
            for path in directory.rglob("*") if path.is_file()}


class RecordedWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="inspan-recorded-workflow-")
        self.addCleanup(self.temporary.cleanup)
        self.application = Path(self.temporary.name)
        init_project(self.application, name="Recorded workflow regression", mode="strict")
        # The recorded interview predates init's content bindings; replay it under the Config it ran with.
        self.store = without_content_bindings(self.application / ".inspan")

    def test_unanswered_stages_validate_but_cannot_compile(self):
        # The recorded source path predates the move to tests/fixtures; the bytes are kept beside it.
        source = CASE / Path(fixture("interview.json")["source"]).name
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),
                         fixture("interview.json")["sourceSha256"])
        baseline = snapshot(self.store)
        for name in ("pending.proposal.json", "followup.proposal.json"):
            with self.subTest(stage=name):
                proposal = fixture(name)
                self.assertEqual(validate_proposal(proposal, self.store), [])
                with self.assertRaisesRegex(CompileError, "blocking questions"):
                    compile_proposal(proposal, self.store)
                self.assertEqual(snapshot(self.store), baseline)

    def test_resolved_handoff_preserves_inference_and_requires_separate_approval(self):
        baseline = snapshot(self.store)
        proposal = fixture("resolved.proposal.json")
        self.assertEqual(validate_proposal(proposal, self.store), [])
        changeset, info = compile_proposal(proposal, self.store)
        nodes = [op["data"] for op in changeset["operations"] if op["entity"] == "node"]
        edges = [op["data"] for op in changeset["operations"] if op["entity"] == "edge"]
        self.assertEqual({node["layer"] for node in nodes}, {"L1", "L2", "L3", "L6"})
        self.assertEqual(len(nodes), 4)
        self.assertEqual(len(edges), 4)
        allocated_ids = {node["id"] for node in nodes}
        self.assertEqual(set(info["temporaryIds"].values()), allocated_ids)
        for edge in edges:
            self.assertEqual(edge["status"], "suggested")
            self.assertEqual(edge["origin"], "ai")
            self.assertIn(edge["from"], allocated_ids)
            self.assertIn(edge["to"], allocated_ids)
        prepared = prepare_apply(self.store, changeset)
        self.assertTrue(prepared["approvalRequirement"]["required"])
        self.assertEqual(prepared["approvalRequirement"]["effectiveMode"], "strict")
        self.assertEqual(set(prepared["approvalRequirement"]["nodeIds"]), allocated_ids)
        self.assertEqual(prepared["impacts"], [])  # Empty baseline; no existing dependents.
        self.assertTrue(any("content schema unavailable" in w for w in prepared["warnings"]))
        self.assertTrue(any("suggested edge" in w for w in prepared["warnings"]))
        # Deliberate negative Core check in this disposable test store, not live execution.
        with self.assertRaises(ApplyError) as refusal:
            apply_changeset(self.store, prepared)
        self.assertEqual(refusal.exception.as_dict()["code"], "APPROVAL_REQUIRED")
        self.assertEqual(ModelQuery(self.store).list_nodes(), [])
        self.assertEqual(snapshot(self.store), baseline)

    def test_autonomous_handoff_applies_without_approval_and_records_history(self):
        application = self.application / "autonomous"
        application.mkdir()
        init_project(application, name="Autonomous workflow regression", mode="autonomous")
        store = without_content_bindings(application / ".inspan")
        config_before = (store / "config.json").read_bytes()
        changeset, _ = compile_proposal(fixture("resolved.proposal.json"), store)
        prepared = prepare_apply(store, changeset)
        self.assertEqual(prepared["approvalRequirement"]["effectiveMode"], "autonomous")
        self.assertFalse(prepared["approvalRequirement"]["required"])
        result = apply_changeset(store, prepared)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["validation"], {
            "structural": "passed", "semantic": "unverified", "implementation": "unverified",
        })
        self.assertEqual(validate_project(store, quiet=True)[0], [])
        nodes = ModelQuery(store).list_nodes()
        self.assertEqual(len(nodes), 4)
        self.assertTrue(all(node["revision"] == 1 and node["lifecycle"] == "draft" for node in nodes))
        edges = [json.loads(path.read_bytes()) for path in (store / "model/edges").glob("*.json")]
        self.assertEqual(len(edges), 4)
        self.assertTrue(all(edge["status"] == "suggested" for edge in edges))
        history = json.loads((store / "changes" / f'{changeset["id"]}.json').read_bytes())
        self.assertEqual(history["status"], "applied")
        self.assertEqual(history["approval"], {"status": "not_required"})
        manifest = json.loads((store / "transactions" / result["transactionId"] / "manifest.json").read_bytes())
        self.assertEqual(manifest["status"], "committed")
        self.assertIsNone(manifest["approval"])
        self.assertEqual((store / "config.json").read_bytes(), config_before)
        applied = snapshot(store)
        with self.assertRaises(ApplyError) as duplicate:
            prepare_apply(store, changeset)
        self.assertEqual(duplicate.exception.as_dict()["code"], "DUPLICATE_CHANGESET")
        self.assertEqual(snapshot(store), applied)


if __name__ == "__main__":
    unittest.main()
