"""Project selection, init over an empty .inspan, bundled reads, search --summary, binding keys and gaps, pre-apply
unit and binding warnings, and the error for a ChangeSet that waits for approval. Every test works on a temporary copy."""

import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
import shlex
import shutil

from test_cli import BOOTSTRAP, TemporaryProject
from inspan.code.implementation_check import _third_party, binding_counts
from inspan.core.approval import artifact_review
from inspan.core.model_store import decode_json, read_snapshot


class ProjectSelectionTests(TemporaryProject):
    def test_missing_project_path_is_invalid_input_with_the_next_step(self):
        result = self.execute("list", "--project", self.directory / "no-such-app", code=2)
        error = json.loads(result.stderr)["error"]
        self.assertEqual(error["code"], "INVALID_INPUT")
        self.assertNotIn("Errno", error["message"])
        self.assertIn("--project takes the application folder", error["message"])
        # A folder that exists but holds no .inspan stays a store error, with the init line for that folder.
        (self.directory / "plain").mkdir()
        error = json.loads(self.execute("list", "--project", self.directory / "plain", code=2).stderr)["error"]
        self.assertEqual(error["code"], "STORE_ERROR")
        self.assertIn("inspan init", error["message"])

    def test_empty_store_found_by_search_names_init_and_init_replaces_it(self):
        (self.store / "model").mkdir(parents=True)  # only empty folders: no file
        nested = self.directory / "sub"
        nested.mkdir()
        error = json.loads(self.execute("list", cwd=nested, code=2).stderr)["error"]
        self.assertEqual(error["code"], "STORE_ERROR")
        self.assertIn("initialization is incomplete", error["message"])
        self.assertIn("inspan init", error["message"])
        result = json.loads(self.execute("init", self.directory).stdout)
        self.assertEqual(result["status"], "initialized")
        self.assertTrue((self.store / "config.json").is_file())

    def test_init_still_refuses_a_store_with_a_file(self):
        (self.store / "model").mkdir(parents=True)
        (self.store / "model" / "notes.txt").write_text("keep me")
        error = json.loads(self.execute("init", self.directory, code=2).stderr)["error"]
        self.assertEqual(error["code"], "STORE_ERROR")
        self.assertEqual((self.store / "model" / "notes.txt").read_text(), "keep me")
        self.assertFalse((self.store / "config.json").exists())

    def test_builtin_reads_need_no_project(self):
        rules = json.loads(self.execute("content-schemas", "--builtin", "--type", "permission").stdout)
        self.assertEqual(rules["source"], "builtin")
        self.assertEqual([b["type"] for b in rules["bindings"]], ["permission"])
        types = json.loads(self.execute("types", "--builtin", "--layer", "L0").stdout)
        self.assertEqual((types["source"], list(types["layers"])), ("builtin", ["L0"]))
        error = json.loads(self.execute("content-schemas", "--type", "permission", code=2).stderr)["error"]
        self.assertIn("--builtin", error["message"])
        self.execute("content-schemas", "--builtin", "--project", self.directory, code=2)


class ThirdPartyPathTests(TemporaryProject):
    def test_a_third_party_folder_path_itself_is_third_party(self):
        for path in ("frontend/node_modules", "node_modules", "a/vendor/x.js", "web/node_modules/pkg/index.js"):
            self.assertTrue(_third_party(path), path)
        for path in ("src/vendor.py", "node_modules.md", "src/app.py"):
            self.assertFalse(_third_party(path), path)


class ArtifactReadTests(TemporaryProject):
    """A small autonomous project: two L6 Nodes and app.py implementing one of them."""

    def setUp(self):
        super().setUp()
        self.init_unbound(self.directory, "--mode", "autonomous")
        self.source.write_text("def real_function():\n    return 1\n")
        self.counter = 0
        nodes = [{"opId": "op_" + name, "action": "create_node", "tempId": "tmp:" + name, "basis": "user_explicit",
                  "reason": "Synthetic fixture", "node": {"layer": "L6", "type": "feature_specification", "title": name,
                                                          "summary": f"The {name} feature.",
                                                          "content": {"description": "Synthetic fixture"}}}
                 for name in ("owner", "consumer")]
        artifact = {"opId": "op_file", "action": "create_artifact", "tempId": "tmp:source", "basis": "user_explicit",
                    "reason": "Synthetic implementation binding",
                    "artifact": {"path": "app.py", "bindings": [{"nodeId": "tmp:consumer", "relation": "implements",
                                                                 "status": "confirmed", "reason": "Test fixture"}]}}
        compiled = self.commit([artifact, *nodes])
        ids = compiled["compileInfo"]["temporaryIds"]
        self.artifact_id, self.owner, self.consumer = ids["tmp:source"], ids["tmp:owner"], ids["tmp:consumer"]
        self.keys = {node["id"]: node["key"] for node in json.loads(self.execute("list").stdout)}

    def proposal(self, operations):
        self.counter += 1
        return self.save(f"proposal-{self.counter}.json", {
            "schemaVersion": "0.0.1", "kind": "modeling_proposal", "proposalId": f"prop_cli_fix_{self.counter}",
            "status": "ready", "summary": "Synthetic CLI fixes", "operations": operations, "questions": []})

    def commit(self, operations):
        path = self.proposal(operations)
        compiled = json.loads(self.execute("compile", path).stdout)
        plan = self.save(f"plan-{self.counter}.json", compiled)
        prepared = self.save(f"prepared-{self.counter}.json", json.loads(self.execute("prepare", plan).stdout))
        self.assertEqual(json.loads(self.execute("apply", prepared).stdout)["status"], "applied")
        return compiled

    def test_artifact_bindings_carry_the_node_key_in_read_output_only(self):
        before = read_snapshot(self.store)
        listed = json.loads(self.execute("artifacts", "--path", "app.py", "--details").stdout)
        one = json.loads(self.execute("artifact", self.artifact_id).stdout)
        for artifact in (listed[0], one):
            binding = artifact["bindings"][0]
            self.assertEqual((binding["nodeId"], binding["nodeKey"]), (self.consumer, self.keys[self.consumer]))
            self.assertEqual(list(binding)[:2], ["nodeId", "nodeKey"])
        self.assertEqual(read_snapshot(self.store), before)
        stored = decode_json(before[f"model/artifacts/{self.artifact_id}.json"])
        self.assertNotIn("nodeKey", stored["bindings"][0])

    def test_search_summary_has_score_and_matched_fields_without_content(self):
        full = json.loads(self.execute("search", "consumer").stdout)
        short = json.loads(self.execute("search", "consumer", "--summary").stdout)
        self.assertEqual([item["id"] for item in short], [item["id"] for item in full])
        first = short[0]
        self.assertEqual(first["id"], self.consumer)
        self.assertNotIn("content", first)
        self.assertEqual(first["score"], 6)  # 5 for the title, 1 for the summary
        self.assertEqual(first["matched"], ["title", "summary"])
        by_key = json.loads(self.execute("search", self.keys[self.owner], "--summary").stdout)
        self.assertEqual((by_key[0]["id"], by_key[0]["matched"]), (self.owner, ["key"]))

    def test_validate_proposal_warns_on_a_unit_name_the_file_does_not_show(self):
        def add_units(*names):
            return [{"opId": "op_units", "action": "update_artifact", "artifactId": self.artifact_id,
                     "expectedRevision": 1, "basis": "user_explicit", "reason": "Declare units",
                     "changes": [{"op": "add", "path": "/units", "value": [
                         {"tempId": f"tmp:unit_{i}", "kind": "symbol", "name": name} for i, name in enumerate(names)]}]}]
        result = json.loads(self.execute("validate-proposal", self.proposal(add_units("no_such_function"))).stdout)
        self.assertEqual(result["status"], "passed")
        self.assertTrue(any("unit no_such_function (symbol) is not found in app.py" in w for w in result["warnings"]))
        self.assertEqual(result["checks"]["unitNames"], 1)
        compiled = json.loads(self.execute("compile", self.proposal(add_units("no_such_function"))).stdout)
        self.assertTrue(any("no_such_function" in w for w in compiled["compileInfo"]["warnings"]))
        result = json.loads(self.execute("validate-proposal", self.proposal(add_units("real_function"))).stdout)
        self.assertFalse(any("is not found" in w for w in result["warnings"]))

    def test_binding_contradictions_are_warnings_and_checks_count_them(self):
        (self.directory / "other.py").write_text("x = 1\n")
        operation = {"opId": "op_other", "action": "create_artifact", "tempId": "tmp:other", "basis": "user_explicit",
                     "reason": "Register",
                     "artifact": {"path": "other.py", "condition": {"state": "dead", "reason": "unused"}, "bindings": [
                         {"nodeId": self.owner, "relation": "implements", "status": "confirmed", "reason": "builds"},
                         {"nodeId": self.owner, "relation": "deviates", "status": "confirmed", "reason": "breaks"}]}}
        result = json.loads(self.execute("validate-proposal", self.proposal([operation])).stdout)
        self.assertEqual(result["status"], "passed")
        text = "\n".join(result["warnings"])
        self.assertIn("which is not a rule", text)
        self.assertIn("implements and deviates", text)
        self.assertIn("condition dead", text)
        self.assertEqual(result["checks"]["bindings"]["byRelation"],
                         {"deviates": {"confirmed": 1}, "implements": {"confirmed": 1}})
        self.assertEqual(result["checks"]["bindings"]["conditions"], {"dead": 1})
        self.assertEqual(result["checks"]["bindings"]["semanticsChecked"], 1)
        self.assertEqual(result["checks"]["operations"], {"create_artifact": 1})

    def test_gap_is_only_on_implements_or_consumes_and_reaches_code_targets(self):
        gap = {"kind": "partial", "evidence": "read", "detail": "the parent link is not built"}
        wrong = {"opId": "op_gap", "action": "update_artifact", "artifactId": self.artifact_id, "expectedRevision": 1,
                 "basis": "user_explicit", "reason": "Record the gap",
                 "changes": [{"op": "add", "path": "/bindings/-", "value": {
                     "nodeId": self.owner, "relation": "verifies", "status": "confirmed", "reason": "tests", "gap": gap}}]}
        result = json.loads(self.execute("validate-proposal", self.proposal([wrong]), code=1).stdout)
        self.assertEqual(result["status"], "failed")
        right = {**wrong, "changes": [{"op": "add", "path": "/bindings/0/gap", "value": gap}]}
        self.commit([right])
        targets = json.loads(self.execute("code-targets", self.consumer).stdout)
        self.assertEqual(targets["targets"][0]["gap"], gap)
        self.assertEqual(targets["summary"]["gaps"], 1)


class GapRuleTests(TemporaryProject):
    def test_a_broken_gap_is_not_code_and_a_confirmed_gap_is_reviewed(self):
        artifact = {"path": "a.py", "bindings": []}
        broken = {"nodeId": "n_abc", "relation": "implements", "status": "confirmed", "reason": "r",
                  "gap": {"kind": "broken", "detail": "never called"}}
        partial = {**broken, "gap": {"kind": "partial", "detail": "half"}}
        self.assertFalse(binding_counts(artifact, broken))
        self.assertTrue(binding_counts(artifact, partial))
        after = {"id": "a_abc", "path": "a.py", "bindings": [partial]}
        self.assertIn("gap", artifact_review({"id": "a_abc", "path": "a.py", "bindings": []}, after))


class PendingApprovalTests(TemporaryProject):
    def test_a_prepared_but_unapplied_changeset_names_the_request_and_the_human_command(self):
        self.init_unbound()
        design = self.directory / "design"
        design.mkdir()
        proposal = design / "bootstrap.proposal.json"
        shutil.copyfile(BOOTSTRAP, proposal)
        change = json.loads(self.execute("change", proposal, "--format", "json", code=4).stdout)
        change_set_id = change["changeSetId"]
        for command in ("implementation-check", "finish"):
            error = json.loads(self.execute(command, change_set_id, code=2).stderr)["error"]
            self.assertEqual(error["code"], "CHANGESET_PENDING_APPROVAL", command)
            self.assertEqual(error["owner"], "human")
            self.assertTrue(error["prepared"].endswith("bootstrap.prepared.json"))
            self.assertEqual(error["next"], change["next"][:1])
            self.assertEqual(error["then"], f"inspan {command} {change_set_id}")
            self.assertNotIn("another checkout", error["message"])
        # An ID with no prepared file stays UNKNOWN_CHANGESET.
        error = json.loads(self.execute("finish", "chg_nothing_here", code=2).stderr)["error"]
        self.assertEqual(error["code"], "UNKNOWN_CHANGESET")

    def test_a_prepared_request_that_needs_no_approval_is_the_ais_to_apply(self):
        self.init_unbound()
        design = self.directory / "design"
        design.mkdir()
        proposal = self.save("design/note.proposal.json", {
            "schemaVersion": "0.0.1", "kind": "modeling_proposal", "proposalId": "prop_note", "status": "ready",
            "summary": "Synthetic additive change", "questions": [], "operations": [{
                "opId": "op_note", "action": "create_node", "tempId": "tmp:note", "basis": "user_explicit",
                "reason": "Synthetic", "node": {"layer": "L3", "type": "screen", "title": "Note screen",
                                                "content": {"description": "Shows a note"}}}]})
        plan = self.save("design/note.plan.json", json.loads(self.execute("compile", proposal).stdout))
        self.execute("prepare", plan, "--out", design / "note.prepared.json")
        prepared = json.loads((design / "note.prepared.json").read_bytes())
        self.assertFalse(prepared["approvalRequirement"]["required"])
        change_set_id = prepared["changeSet"]["id"]
        for command in ("implementation-check", "finish"):
            error = json.loads(self.execute(command, change_set_id, code=2).stderr)["error"]
            self.assertEqual((error["code"], error["owner"]), ("CHANGESET_NOT_APPLIED", "ai"), command)
            self.assertEqual(error["next"], [shlex.join(['inspan', 'apply', str(Path('design/note.prepared.json'))])])
            self.assertNotIn("--approve", error["message"])
            self.assertEqual(error["then"], f"inspan {command} {change_set_id}")


if __name__ == "__main__":
    import unittest
    unittest.main()
