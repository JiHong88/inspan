"""CLI journeys and initialization safety on real temporary project directories.

Set INSPAN_TEST_CLI to an installed executable to run the same journeys
against a wheel from outside the checkout. No test creates real user approvals.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import argparse
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from fs_support import symlink_or_skip
from project_support import without_content_bindings

ROOT = Path(__file__).resolve().parents[1]
from inspan import __version__
from inspan.cli import main as cli
from inspan.cli import apply as cli_apply
from inspan.cli import common as cli_common
from inspan.core import project as project_api
from inspan.core.model_store import StoreError, decode_json, encode_json, project_lock, read_snapshot
from inspan.core.project import find_project, init_project
from inspan.core.validate import validate_project

CLI = [os.environ["INSPAN_TEST_CLI"]] if os.environ.get("INSPAN_TEST_CLI") else [
    sys.executable, str(ROOT / 'tests' / 'run_module.py'), 'inspan',
]
BOOTSTRAP = ROOT / "tests/fixtures/todolist/design/bootstrap.proposal.json"


class TemporaryProject(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="inspan-cli-test-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name).resolve()
        self.store = self.directory / ".inspan"
        self.source = self.directory / "app.py"
        self.source.write_bytes(b"# unrelated application source\n")

    def execute(self, *args, code=0, cwd=None):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        result = subprocess.run(
            [*CLI, *map(str, args)], cwd=cwd or self.directory,
            env=env, text=True, encoding='utf-8', capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        if code == 0:
            self.assertEqual(result.stderr, "")
        else:
            self.assertNotIn("Traceback", result.stderr)
        return result

    def save(self, name, value):
        path = self.directory / name
        path.write_bytes(encode_json(value))
        return path

    def init_unbound(self, *args):
        """`inspan init`, then a config without `validation` (project_support.without_content_bindings): for
        journeys whose fixture Nodes (the todolist bootstrap among them) carry free-form content."""
        result = self.execute("init", *args)
        without_content_bindings(self.store)
        return result


class InitTests(TemporaryProject):
    def test_initialization_is_empty_balanced_valid_and_non_invasive(self):
        original = self.source.read_bytes()
        result = init_project(self.directory, name="내 프로젝트")
        self.assertEqual(result["status"], "initialized")
        self.assertEqual(validate_project(self.store, quiet=True), ([], []))
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(set(p.name for p in self.directory.iterdir()),
                         {"app.py", ".inspan", ".inspan.lock"})
        self.assertEqual(list(read_snapshot(self.store)), ["config.json"])
        config = decode_json((self.store / "config.json").read_bytes())
        self.assertEqual(config["project"]["name"], "내 프로젝트")
        self.assertEqual(config["approval"]["defaultMode"], "balanced")
        self.assertIn("destructive_change", config["approval"]["requiresExplicitApprovalFor"])
        for layer in project_api.INPUT_LAYERS:
            self.assertTrue((self.store / "inputs" / layer).is_dir())
        self.assertFalse(list(self.store.rglob("*.py")))
        self.assertFalse(list(self.store.rglob("*.schema.json")))

    def test_second_init_never_replaces_config_or_data(self):
        init_project(self.directory)
        (self.store / "inputs/inbox/original.md").write_bytes(b"preserve me")
        before = {p.relative_to(self.store): p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        with self.assertRaisesRegex(StoreError, "overwrite"):
            init_project(self.directory, mode="autonomous")
        self.assertEqual(before, {
            p.relative_to(self.store): p.read_bytes() for p in self.store.rglob("*") if p.is_file()
        })

    def test_empty_existing_directory_is_initialized_and_one_with_a_file_is_preserved(self):
        # A .inspan with no file in it (empty folders at most) holds nothing to keep: init replaces it.
        (self.store / "model").mkdir(parents=True)
        self.assertEqual(init_project(self.directory)["status"], "initialized")
        self.assertTrue((self.store / "config.json").is_file())
        other = self.directory / "other"
        (other / ".inspan" / "model").mkdir(parents=True)
        (other / ".inspan" / "model" / "keep.txt").write_bytes(b"user content")
        with self.assertRaisesRegex(StoreError, "overwrite"):
            init_project(other)
        self.assertEqual([p.name for p in (other / ".inspan").rglob("*")], ["model", "keep.txt"])

    def test_a_missing_folder_is_made_when_its_parent_exists_and_removed_when_init_fails(self):
        fresh = self.directory / "fresh"
        result = init_project(fresh)
        self.assertEqual((result["status"], result["createdDirectory"]), ("initialized", True))
        self.assertTrue((fresh / ".inspan" / "config.json").is_file())
        self.assertNotIn("createdDirectory", init_project(self.directory))
        with self.assertRaisesRegex(ValueError, "neither does its parent"):
            init_project(self.directory / "a" / "b")
        self.assertFalse((self.directory / "a").exists())
        with self.assertRaisesRegex(StoreError, "name must not be empty"):
            init_project(self.directory / "unnamed", name=" ")
        self.assertFalse((self.directory / "unnamed").exists(), "a failed init leaves no folder behind")

    def test_existing_file_is_preserved(self):
        self.store.write_bytes(b"user content")
        with self.assertRaisesRegex(StoreError, "overwrite"):
            init_project(self.directory)
        self.assertEqual(self.store.read_bytes(), b"user content")

    def test_dangling_store_symlink_is_rejected(self):
        symlink_or_skip(self, self.store, self.directory / "missing", target_is_directory=True)
        with self.assertRaises(StoreError):
            init_project(self.directory)
        self.assertTrue(self.store.is_symlink())
        self.assertFalse((self.directory / "missing").exists())

    def test_invalid_configuration_has_no_filesystem_side_effect(self):
        for kwargs in ({"name": "  "}, {"mode": "invalid"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(StoreError):
                init_project(self.directory, **kwargs)
        self.assertEqual(list(self.directory.iterdir()), [self.source])

    def test_a_missing_application_path_is_made_one_folder_deep_only(self):
        # The documented first command (`inspan init my-app`) works without mkdir; a missing parent is still refused.
        with self.assertRaisesRegex(ValueError, "create the parent first"):
            init_project(self.directory / "missing" / "deeper")
        self.assertFalse((self.directory / "missing").exists())
        result = self.execute("init", "missing/deeper", code=2)
        error = json.loads(result.stderr)["error"]
        self.assertEqual(error["code"], "INVALID_INPUT")
        self.assertIn("neither does its parent", error["message"])
        self.assertFalse((self.directory / "missing").exists())
        self.assertTrue(json.loads(self.execute("init", "missing").stdout)["createdDirectory"])
        result = self.execute("init", "app.py", code=2)
        error = json.loads(result.stderr)["error"]
        self.assertEqual(error["code"], "INVALID_INPUT")
        self.assertIn("not a directory", error["message"])

    def test_write_failure_does_not_publish_partial_store(self):
        with patch.object(project_api, "atomic_write", side_effect=OSError("disk failure")):
            with self.assertRaisesRegex(OSError, "disk failure"):
                init_project(self.directory)
        self.assertFalse(self.store.exists())
        self.assertFalse(list(self.directory.glob(".inspan-init-*")))
        init_project(self.directory)  # Retry remains safe.
        self.assertEqual(validate_project(self.store, quiet=True), ([], []))

    def test_config_validation_failure_writes_nothing(self):
        # init checks the new config.json once, before anything is staged.
        with patch.object(project_api, "validate_documents", return_value=(["invalid config"], [])):
            with self.assertRaisesRegex(StoreError, "invalid config"):
                init_project(self.directory)
        self.assertFalse(self.store.exists())
        self.assertFalse(list(self.directory.glob(".inspan-init-*")))

    def test_publish_failure_preserves_application_and_allows_retry(self):
        with patch.object(Path, "rename", side_effect=OSError("rename failure")):
            with self.assertRaisesRegex(OSError, "rename failure"):
                init_project(self.directory)
        self.assertFalse(self.store.exists())
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")
        init_project(self.directory)

    def test_concurrent_initializers_only_one_succeeds(self):
        processes = [
            subprocess.Popen([*CLI, "init"], cwd=self.directory,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for _ in range(2)
        ]
        errors = [process.communicate(timeout=30)[1] for process in processes]
        winners = [p for p in processes if p.returncode == 0]
        self.assertEqual(len(winners), 1, errors)
        # The other one either met the winner's lock (STORE_BUSY, retryable: 75) or started after the winner
        # published the store (it already exists: 2); which one depends on timing.
        loser = next(i for i, p in enumerate(processes) if p.returncode != 0)
        envelope = next(line for line in errors[loser].splitlines() if line.startswith('{"error"'))
        code = json.loads(envelope)["error"]["code"]
        self.assertEqual(processes[loser].returncode, 75 if code == "STORE_BUSY" else 2, errors[loser])
        self.assertEqual(validate_project(self.store, quiet=True), ([], []))

    def test_init_uses_the_core_gate_even_before_model_exists(self):
        with project_lock(self.store):
            result = self.execute("init", code=75)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "STORE_BUSY")
        self.assertFalse(self.store.exists())

    def test_crash_before_publish_leaves_model_absent_and_retryable(self):
        code = (
            "import os, sys; from pathlib import Path; "
            f"sys.path.insert(0, {str(ROOT / 'src')!r}); "
            "from inspan.core.project import init_project; "
            "Path.rename = lambda *a, **k: os._exit(73); init_project('.')"
        )
        result = subprocess.run([sys.executable, "-c", code], cwd=self.directory, timeout=30)
        self.assertEqual(result.returncode, 73)
        self.assertFalse(self.store.exists())
        abandoned = list(self.directory.glob(".inspan-init-*"))
        self.assertEqual(len(abandoned), 1)
        init_project(self.directory)
        self.assertTrue(abandoned[0].exists())  # Do not erase unknown prior staging.
        self.assertEqual(validate_project(self.store, quiet=True), ([], []))


class ConfigSummaryTests(TemporaryProject):
    """`config --summary`: the few settings a session starts from in about 500 bytes; `config` stays the full read."""

    def test_the_summary_keys_size_and_the_full_read(self):
        self.execute("init")
        full = self.execute("config").stdout
        self.assertEqual(json.loads(full), json.loads((self.store / "config.json").read_bytes()))
        summary = self.execute("config", "--summary").stdout
        self.assertLessEqual(len(summary.encode()), 600)
        found = json.loads(summary)
        self.assertEqual(list(found), ["project", "revision", "approval", "implementation"])
        self.assertEqual(found["approval"], {"defaultMode": "balanced", "layerModes": {}, "decider": "person",
                                             "effective": "person", "scope": "standard",
                                             "effectiveScope": "standard", "deferReview": None})
        self.assertEqual(found["implementation"], {"managed": None})
        self.assertEqual(self.execute("config").stdout, full)  # the default read is unchanged
        self.execute("config", "--summary", "--effective", code=2)
        self.execute("config", "--summary", "ai-decides", code=2)

    def test_a_hand_edited_decider_is_configured_but_not_effective(self):
        self.execute("init")
        config = json.loads((self.store / "config.json").read_bytes())
        config["approval"]["decider"] = "ai"
        config["approval"]["aiScope"] = "all"
        (self.store / "config.json").write_bytes(encode_json(config))
        approval = json.loads(self.execute("config", "--summary").stdout)["approval"]
        self.assertEqual((approval["decider"], approval["effective"]), ("ai", "person"))
        self.assertEqual((approval["scope"], approval["effectiveScope"]), ("all", "standard"))


class ImpactReviewCLITests(TemporaryProject):
    def apply_operations(self, operations, name):
        source = self.save(f'{name}-proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_review_{name}',
            'status': 'ready', 'summary': 'Synthetic review workflow', 'questions': [], 'operations': operations,
        })
        plan = self.directory / f'{name}-plan.json'
        prepared = self.directory / f'{name}-prepared.json'
        self.execute('compile', source, '--out', plan)
        request = json.loads(self.execute('prepare', plan, '--out', prepared).stdout)
        approval = self.save(f'{name}-approval.json', {
            'status': 'approved', 'requestHash': request['requestHash'],
            'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-10-21T12:00:00Z',
        })
        return json.loads(self.execute('apply', prepared, '--approval', approval).stdout)

    def operation(self, action, **fields):
        return {'opId': f'op_{action}', 'action': action, 'basis': 'user_explicit',
                'reason': 'Synthetic test intent', **fields}

    def start(self):
        self.init_unbound()
        self.apply_operations([
            self.operation('create_node', tempId='tmp:base', node={
                'layer': 'L0', 'type': 'principle', 'title': 'Base rule', 'content': {'rule': 'Initial rule'}}),
            {**self.operation('create_node', tempId='tmp:consumer', node={
                'layer': 'L6', 'type': 'feature_spec', 'title': 'Consumer', 'content': {'rule': 'Use base rule'}}),
                'opId': 'op_consumer'},
            self.operation('link_nodes', **{'from': 'tmp:consumer', 'to': 'tmp:base', 'type': 'depends_on'}),
        ], 'bootstrap')
        nodes = json.loads(self.execute('list').stdout)
        self.base = next(n['id'] for n in nodes if n['title'] == 'Base rule')
        self.consumer = next(n['id'] for n in nodes if n['title'] == 'Consumer')
        self.source_id = self.apply_operations([self.operation('update_node', nodeId=self.base, expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/content/rule', 'value': 'Revised rule'}])], 'source')['changeSetId']

    def request(self, name='review'):
        path = self.directory / f'{name}.json'
        request = json.loads(self.execute('impact-review', 'prepare', self.source_id, self.consumer, '--out', path).stdout)
        request['assessment'] = {
            'actor': {'kind': 'agent', 'name': 'test-only reviewer'}, 'disposition': 'no_change',
            'reason': 'Synthetic review evidence', 'followUpChangeSetIds': [],
            'evidence': [{'reference': 'test:review', 'description': 'Synthetic inspected design'}],
            'validation': {scope: {'status': 'unverified', 'evidence': []} for scope in ('semantic', 'implementation')},
        }
        path.write_bytes(encode_json(request))
        return path, request

    def test_review_prepare_record_follow_up_trace_and_duplicate_retry(self):
        self.start()
        item = json.loads(self.execute('impact-review', 'show', self.source_id).stdout)['items'][0]
        self.assertEqual((item['nodeId'], item['state']), (self.consumer, 'unreviewed'))
        path, request = self.request()
        before = read_snapshot(self.store)
        result = json.loads(self.execute('impact-review', 'record', path).stdout)
        self.assertEqual(result['status'], 'recorded')
        self.assertEqual(json.loads(self.execute('impact-review', 'record', path).stdout)['status'], 'already_recorded')
        self.assertEqual(read_snapshot(self.store), before)
        follow = self.apply_operations([self.operation('update_node', nodeId=self.consumer, expectedRevision=1,
            changes=[{'op': 'replace', 'path': '/content/rule', 'value': 'Use revised rule'}])], 'followup')['changeSetId']
        stale = json.loads(self.execute('trace', self.source_id, '--reviews').stdout)
        self.assertEqual(stale['impactReviews']['items'][0]['state'], 'stale')
        path, request = self.request('followup-review')
        request['assessment'].update(disposition='addressed', followUpChangeSetIds=[follow])
        request['assessment']['validation']['semantic'] = {'status': 'passed', 'evidence': [
            {'reference': 'test:semantic', 'description': 'Synthetic comparison of the revised obligations'}]}
        path.write_bytes(encode_json(request))
        self.execute('impact-review', 'record', path)
        trace = json.loads(self.execute('trace', self.source_id, '--reviews').stdout)
        self.assertEqual(trace['impactReviews']['items'][0]['disposition'], 'addressed')
        self.assertEqual(trace['impactReviews']['items'][0]['state'], 'current')
        self.assertEqual(trace['validationReport']['scope']['semantic'], 'unverified')
        self.assertNotIn('impactReviews', json.loads(self.execute('trace', self.source_id).stdout))
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_review_cli_respects_lock_head_conflicts_and_output_protection(self):
        self.start()
        path, request = self.request()
        with project_lock(self.store):
            for args in (('show', self.source_id), ('record', path), ('prepare', self.source_id, self.consumer)):
                result = self.execute('--wait', '0', 'impact-review', *args, code=75)
                self.assertEqual(json.loads(result.stderr)['error']['code'], 'STORE_BUSY')
        self.execute('impact-review', 'record', path)
        request['assessment']['reason'] = 'Concurrent competing report'
        path.write_bytes(encode_json(request))
        result = self.execute('impact-review', 'record', path, code=2)
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'REVIEW_CONFLICT')
        before = (self.store / 'config.json').read_bytes()
        self.execute('impact-review', 'prepare', self.source_id, self.consumer, '--out', self.store / 'config.json', code=2)
        self.assertEqual((self.store / 'config.json').read_bytes(), before)
        result = self.execute('impact-review', 'prepare', self.source_id, self.base, code=2)
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'NOT_IMPACT_CANDIDATE')


class DiscoveryTests(TemporaryProject):
    def test_discovery_from_nested_application_and_store_paths(self):
        init_project(self.directory)
        child = self.directory / "src/sub"
        child.mkdir(parents=True)
        self.assertEqual(find_project(cwd=child), self.store)
        self.assertEqual(find_project(cwd=self.store / "model/nodes"), self.store)
        self.assertEqual(find_project(self.directory), self.store)
        self.assertEqual(find_project(self.store), self.store)

    def test_nearest_project_wins_and_invalid_nearest_is_not_skipped(self):
        init_project(self.directory)
        child = self.directory / "nested"
        child.mkdir()
        marker = child / ".inspan"
        marker.mkdir()
        with self.assertRaisesRegex(StoreError, "missing config"):
            find_project(cwd=child)
        marker.rmdir()
        init_project(child)
        self.assertEqual(find_project(cwd=child), marker)

    def test_explicit_path_does_not_fall_back_to_ancestor(self):
        init_project(self.directory)
        child = self.directory / "nested"
        child.mkdir()
        with self.assertRaises(StoreError):
            find_project(child)

    def test_symlink_marker_is_not_followed(self):
        actual = self.directory / "actual"
        actual.mkdir()
        symlink_or_skip(self, self.store, actual, target_is_directory=True)
        for path in (self.directory, self.store):
            with self.subTest(path=path), self.assertRaises(StoreError):
                find_project(path)
        with self.assertRaises(StoreError):
            find_project(cwd=self.directory)


class AgentContextCLITests(TemporaryProject):
    def test_example_compiles_applies_and_loads_current_guidance_without_copies(self):
        self.execute('init')
        source = ROOT / 'tests/fixtures/modeling-guidance/proposal.json'
        before_example = source.read_bytes()
        plan, prepared = self.directory / 'plan.json', self.directory / 'prepared.json'
        self.execute('compile', source, '--out', plan)
        request = json.loads(self.execute('prepare', plan, '--out', prepared).stdout)
        self.assertTrue(request['approvalRequirement']['required'])
        self.execute('apply', prepared, code=2)
        approval = self.save('approval.json', {'status': 'approved', 'requestHash': request['requestHash'],
            'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-10-22T00:00:00Z'})
        self.execute('apply', prepared, '--approval', approval)
        view_id = json.loads(self.execute('views').stdout)[0]['id']
        before = read_snapshot(self.store)
        context = json.loads(self.execute('agent', 'context', view_id, '--project', self.store).stdout)
        self.assertEqual(context['kind'], 'agent_context')
        self.assertEqual(len(context['nodes']), 2)
        self.assertEqual(context['omittedContentIds'], [])
        self.assertTrue(all(n['lifecycle'] == 'draft' and n['revision'] == 1 for n in context['nodes']))
        node_ids = set(context['content'])
        self.assertEqual(node_ids, {n for s in context['view']['sections'] for n in s['nodeIds']})
        self.assertTrue(all(not n.startswith('tmp:') for n in node_ids))
        self.assertEqual(json.loads(self.execute('--project', self.directory, 'agent', 'context', view_id).stdout), context)
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(source.read_bytes(), before_example)
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')
        self.assertEqual(json.loads(self.execute('edges').stdout), [])
        self.assertFalse((self.store / 'agents').exists())
        for node_id in node_ids:
            self.assertEqual(context['content'][node_id], json.loads(self.execute('get', node_id).stdout)['content'])
        self.execute('agent', 'context', view_id, '--max-chars', '10', code=2)
        with project_lock(self.store):
            locked = self.execute('--wait', '0', 'agent', 'context', view_id, code=75)
        self.assertEqual(json.loads(locked.stderr)['error']['code'], 'STORE_BUSY')

    def test_missing_project_view_and_invalid_arguments_have_no_automatic_fallback(self):
        self.execute('agent', 'context', 'v_missing', code=2)
        self.assertFalse(self.store.exists())
        self.execute('init')
        before = read_snapshot(self.store)
        for arguments in (('v_missing',), ('#',), ('v_missing', '--max-chars', '0')):
            with self.subTest(arguments=arguments):
                result = self.execute('agent', 'context', *arguments, code=2)
                self.assertEqual(json.loads(result.stderr)['error']['code'], 'INVALID_INPUT')
        self.execute('agent', 'context', code=64)
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(json.loads(self.execute('agent', 'show', 'modeling').stdout)['role'], 'modeling')


class DesignQualityCLITests(TemporaryProject):
    def operation(self, action, **values):
        return {'opId': 'op_' + action, 'action': action, 'basis': 'user_explicit',
                'reason': 'Synthetic quality workflow', **values}

    def commit(self, label, operations):
        proposal = self.save(label + '.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_quality_' + label,
            'status': 'ready', 'summary': 'Inspect then explicitly improve the test design',
            'questions': [], 'operations': operations,
        })
        plan, prepared = self.directory / (label + '-plan.json'), self.directory / (label + '-prepared.json')
        self.execute('compile', proposal, '--out', plan)
        self.execute('prepare', plan, '--out', prepared)
        self.assertFalse(decode_json(prepared.read_bytes())['approvalRequirement']['required'])
        return json.loads(self.execute('apply', prepared).stdout)

    def start(self):
        self.init_unbound('--mode', 'autonomous')  # a requirement without acceptanceCriteria is what quality reports
        self.commit('create', [self.operation('create_node', tempId='tmp:task', node={
            'layer': 'L2', 'type': 'requirement', 'title': 'Task creation', 'content': {'description': 'Create a task'},
        })])
        return json.loads(self.execute('list').stdout)[0]['id']

    def test_empty_quality_report_and_store_lock_through_installed_or_source_cli(self):
        self.execute('init')
        before = read_snapshot(self.store)
        report = json.loads(self.execute('quality').stdout)
        self.assertEqual(report['status'], 'reported')
        self.assertEqual(report['findings'], [])
        self.assertEqual(report['scope']['semantic'], 'unverified')
        self.assertEqual(read_snapshot(self.store), before)
        with project_lock(self.store):
            locked = self.execute('--wait', '0', 'quality', code=75)
        self.assertEqual(json.loads(locked.stderr)['error']['code'], 'STORE_BUSY')

    def test_warnings_are_read_only_exit_zero_and_resolve_only_after_explicit_design_changes(self):
        node_id = self.start()
        before = read_snapshot(self.store)
        report = json.loads(self.execute('quality', '--node', node_id).stdout)
        self.assertEqual({f['ruleId'] for f in report['findings']}, {'node.unconnected'})
        self.assertEqual(report['scope']['checkedNodeIds'], [node_id])
        self.assertEqual(read_snapshot(self.store), before)
        self.commit('fix', [
            self.operation('update_node', nodeId=node_id, expectedRevision=1,
                changes=[{'op': 'add', 'path': '/content/acceptanceCriteria', 'value': ['A task is retained after reload']}]),
            self.operation('create_node', tempId='tmp:storage', node={
                'layer': 'L4', 'type': 'data_model', 'title': 'Task storage', 'content': {'description': 'Store tasks'}}),
            self.operation('link_nodes', **{'from': node_id, 'to': 'tmp:storage', 'type': 'depends_on'}),
        ])
        after = json.loads(self.execute('quality', '--node', node_id).stdout)
        self.assertEqual(after['findings'], [])
        self.assertEqual(after['status'], 'reported')
        self.assertNotEqual(after['basisHash'], report['basisHash'])
        self.assertEqual(after['scope']['implementation'], 'unverified')
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_structural_errors_are_exit_one_and_precede_missing_node_lookup(self):
        node_id = self.start()
        node_path = self.store / f'model/nodes/{node_id}.json'
        node = decode_json(node_path.read_bytes())
        node['content'] = {}
        node_path.write_bytes(encode_json(node))
        before = read_snapshot(self.store)
        for arguments in ((), ('--node', 'n_absent')):
            with self.subTest(arguments=arguments):
                report = json.loads(self.execute('quality', *arguments, code=1).stdout)
                self.assertEqual(report['status'], 'not_checked')
                self.assertEqual(report['findings'], [])
                self.assertTrue(report['validation']['errors'])
        self.assertEqual(read_snapshot(self.store), before)

    def test_unknown_node_and_malformed_filter_are_exit_two(self):
        self.execute('init')
        for node_id in ('n_absent', '#'):
            with self.subTest(node_id=node_id):
                error = json.loads(self.execute('quality', '--node', node_id, code=2).stderr)['error']
                self.assertEqual(error['code'], 'INVALID_INPUT')


class ContentSchemaCLITests(TemporaryProject):
    def operation(self, action, **values):
        return {'opId': 'op_' + action, 'action': action, 'basis': 'user_explicit',
                'reason': 'Synthetic content rule decision', **values}

    def proposal(self, name, operations):
        return self.save(name + '.json', {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
            'proposalId': 'prop_content_' + name, 'status': 'ready', 'questions': [],
            'summary': 'Synthetic content policy migration', 'operations': operations})

    def apply_proposal(self, name, operations):
        source = self.proposal(name, operations)
        plan, prepared = self.directory / (name + '-plan.json'), self.directory / (name + '-prepared.json')
        self.execute('compile', source, '--out', plan)
        request = json.loads(self.execute('prepare', plan, '--out', prepared).stdout)
        self.assertIn('contentValidation', request)
        if request['approvalRequirement']['required']:
            self.assertEqual(json.loads(self.execute('apply', prepared, code=2).stderr)['error']['code'], 'APPROVAL_REQUIRED')
        approval = self.save(name + '-approval.json', {'status': 'approved', 'requestHash': request['requestHash'],
            'approvedBy': 'test-only-synthetic-human', 'approvedAt': '2026-10-21T12:00:00Z'})
        return json.loads(self.execute('apply', prepared, '--approval', approval).stdout)

    def test_catalog_is_read_only_and_ships_actual_schemas_with_the_installed_cli(self):
        self.execute('init')
        before = read_snapshot(self.store)
        catalog = json.loads(self.execute('content-schemas').stdout)
        self.assertEqual({s['schemaId'] for s in catalog['catalog']},
                         {'core.state-machine', 'core.description', 'core.acceptance-criteria', 'core.business-rule',
                          'core.permission-matrix', 'core.policy'})
        rule = next(s for s in catalog['catalog'] if s['schemaId'] == 'core.acceptance-criteria')
        self.assertEqual(set(rule['schema']['required']), {'description', 'acceptanceCriteria'})
        # init binds every catalog type (test_rule_content_schemas has the whole table).
        bound = {(b['layer'], b['type']): b['schemaId'] for b in catalog['policy']['bindings']}
        self.assertEqual((bound[('L1', 'domain_rule')], bound[('L2', 'requirement')]),
                         ('core.state-machine', 'core.acceptance-criteria'))
        self.execute('content-schemas', '--node', 'n_absent', code=2)
        self.assertEqual(read_snapshot(self.store), before)
        self.assertFalse(list(self.store.rglob('*.schema.json')))

    def test_joint_config_node_edge_creation_then_stricter_update_through_all_core_boundaries(self):
        self.execute('init')
        selection = {'layer': 'L2', 'type': 'requirement', 'schemaId': 'core.description', 'version': '0.0.1'}
        create = self.operation('create_node', tempId='tmp:task', node={
            'layer': 'L2', 'type': 'requirement', 'title': 'Task requirement', 'content': {'description': 'Task creation'}})
        config = self.operation('update_config', expectedRevision=1, changes=[
            {'op': 'add', 'path': '/validation', 'value': {'contentSchemas': [selection]}}])
        self.apply_proposal('create', [config, create, {
            **self.operation('create_node', tempId='tmp:consumer', node={
                'layer': 'L6', 'type': 'feature', 'title': 'Task feature', 'content': {'description': 'Use task requirement'}}),
            'opId': 'op_consumer'}, self.operation('link_nodes', **{
                'from': 'tmp:consumer', 'to': 'tmp:task', 'type': 'depends_on'})])
        node = next(n for n in json.loads(self.execute('list').stdout) if n['layer'] == 'L2')
        before = read_snapshot(self.store)
        config['expectedRevision'] = 2
        selection['schemaId'] = 'core.acceptance-criteria'
        invalid = self.proposal('invalid', [config])
        rejected = self.execute('compile', invalid, code=2)
        self.assertIn('acceptanceCriteria', rejected.stderr)
        self.assertIn(node['id'], rejected.stderr)
        self.assertEqual(read_snapshot(self.store), before)
        update = self.operation('update_node', nodeId=node['id'], expectedRevision=1, changes=[
            {'op': 'add', 'path': '/content/acceptanceCriteria', 'value': ['A task can be completed']}])
        result = self.apply_proposal('migrate', [update, config])
        report = json.loads(self.execute('content-schemas', '--node', node['id']).stdout)['node']
        self.assertEqual(report['revision'], 2)
        self.assertEqual(report['contentValidation']['contract']['schemaId'], 'core.acceptance-criteria')
        self.assertEqual(report['contentValidation']['status'], 'passed')
        self.assertEqual(report['errors'], [])
        trace = json.loads(self.execute('trace', result['changeSetId']).stdout)
        self.assertEqual(trace['validationReport']['scope']['semantic'], 'unverified')
        self.assertEqual(len(trace['validationReport']['reviewNodeIds']), 1)
        self.assertEqual(json.loads(self.execute('validate').stdout)['status'], 'passed')
        for path, raw in before.items():
            if path.startswith('model/edges/'):
                self.assertEqual((self.store / path).read_bytes(), raw)
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_validate_proposal_runs_the_compiler_content_rules_and_reports_json_without_writing(self):
        self.execute('init')
        before = read_snapshot(self.store)
        rule = {'layer': 'L1', 'type': 'domain_rule', 'title': 'Order hold rule',
                'summary': 'An open order can be put on hold by its owner.', 'content': {
            'description': 'Orders can be held', 'states': ['open', 'on_hold'],
            'transitions': [{'from': 'open', 'to': 'on_hold', 'condition': 'Hold requested'}]}}
        broken = self.proposal('broken', [self.operation('create_node', tempId='tmp:hold', node=rule)])
        report = json.loads(self.execute('validate-proposal', broken, code=1).stdout)
        self.assertEqual({k: report[k] for k in ('status', 'scope')}, {'status': 'failed', 'scope': 'proposal'})
        self.assertEqual(report['errors'], ["op_create_node: tmp:hold:content:/content (core.state-machine@0.0.1, required): 'rules' is a required property"])
        self.assertIsInstance(report['warnings'], list)
        rejected = json.loads(self.execute('compile', broken, code=2).stderr)['error']
        self.assertEqual(rejected['code'], 'COMPILE_ERROR')
        self.assertIn(report['errors'][0], rejected['message'])
        rule['content']['rules'] = ['Only the owner may hold an order']
        passed = self.proposal('passed', [self.operation('create_node', tempId='tmp:hold', node=rule)])
        report = json.loads(self.execute('validate-proposal', passed).stdout)
        self.assertEqual(report.pop('checks')['operations'], {'create_node': 1})  # what was looked at
        self.assertEqual(report, {'status': 'passed', 'scope': 'proposal', 'errors': [], 'warnings': []})
        self.assertEqual(json.loads(self.execute('compile', passed).stdout)['changeSet']['status'], 'awaiting_approval')
        # op_1 is a valid opId (op_ then 1-64 characters); op_ alone is not.
        malformed = self.proposal('malformed', [{**self.operation('create_node', tempId='tmp:hold', node=rule), 'opId': 'op_'}])
        report = json.loads(self.execute('validate-proposal', malformed, code=1).stdout)
        self.assertEqual(len(report['errors']), 1)
        self.assertIn("['operations', 0, 'opId']: 'op_' does not match", report['errors'][0])
        # A missing input file is the caller's input problem, not a store error, and names the file without "[Errno 2]".
        error = json.loads(self.execute('validate-proposal', self.directory / 'absent.json', code=2).stderr)['error']
        self.assertEqual(error, {'code': 'INVALID_INPUT', 'message': f"input file not found: {self.directory / 'absent.json'}",
                                 'action': 'fix_input', 'retryable': False})
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')


class CLIJourneyTests(TemporaryProject):
    def prepare(self):
        initialized = json.loads(self.init_unbound("--name", "CLI test").stdout)
        self.assertEqual(initialized["config"]["approval"]["defaultMode"], "balanced")
        plan = self.directory / "plan.json"
        self.execute("compile", BOOTSTRAP, "--out", plan)
        prepared = self.directory / "prepared.json"
        self.execute("prepare", plan, "--out", prepared)
        return prepared

    def test_full_journey_with_real_installed_or_source_entrypoint(self):
        prepared = self.prepare()
        before = read_snapshot(self.store)
        rejected = self.execute("apply", prepared, code=2)
        self.assertEqual(json.loads(rejected.stderr)["error"]["code"], "APPROVAL_REQUIRED")
        self.assertEqual(before, read_snapshot(self.store))
        request = decode_json(prepared.read_bytes())
        self.assertEqual(request["approvalRequirement"]["effectiveMode"], "balanced")
        self.assertIn("confirmed_relationship", request["approvalRequirement"]["balancedReviewReasons"])
        approval = self.save("approval.json", {
            "status": "approved", "requestHash": request["requestHash"],
            "approvedBy": "test-only-synthetic-human", "approvedAt": "2026-10-21T12:00:00Z",
        })
        result = json.loads(self.execute("apply", prepared, "--approval", approval).stdout)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["validation"]["semantic"], "unverified")
        self.assertEqual(json.loads(self.execute("validate").stdout)["status"], "passed")
        nodes = json.loads(self.execute("list").stdout)
        self.assertEqual(len(nodes), 8)
        node_id = nodes[0]["id"]
        self.assertEqual(json.loads(self.execute("get", node_id).stdout)["id"], node_id)
        # Several IDs or keys in one call: a list in their order; --brief keeps what a Proposal names a Node by.
        both = json.loads(self.execute("get", nodes[1]["key"], node_id).stdout)
        self.assertEqual([item["id"] for item in both], [nodes[1]["id"], node_id])
        self.assertEqual(both[1], json.loads(self.execute("get", node_id).stdout))
        brief = json.loads(self.execute("get", node_id, nodes[1]["key"], "--brief").stdout)
        fields = ("key", "id", "revision", "layer", "type", "title", "lifecycle")
        full = json.loads(self.execute("get", node_id, nodes[1]["id"]).stdout)
        self.assertEqual(brief, [{key: item[key] for key in fields if key in item} for item in full])
        # --path: the --brief fields plus only the values a Proposal patches; one ID an object, several a list.
        one = json.loads(self.execute("get", node_id, "--path", "/title", "--path", "/content/none").stdout)
        self.assertEqual(one, {**brief[0], "values": {"/title": full[0]["title"]}, "missing": ["/content/none"]})
        picked = json.loads(self.execute("get", node_id, nodes[1]["id"], "--path", "/layer").stdout)
        self.assertEqual([item["values"] for item in picked], [{"/layer": item["layer"]} for item in full])
        self.assertNotIn("missing", picked[0])
        error = json.loads(self.execute("get", node_id, "--path", "content/x", code=2).stderr)["error"]
        self.assertEqual(error["code"], "INVALID_INPUT")
        error = json.loads(self.execute("get", node_id, "n_missing", code=2).stderr)["error"]
        self.assertEqual(error["code"], "INVALID_INPUT")
        self.assertIn("n_missing", error["message"])
        self.assertTrue(json.loads(self.execute("search", "TodoList").stdout))
        self.assertEqual(len(json.loads(self.execute("edges").stdout)), 13)
        for command in ("related", "impact", "context"):
            json.loads(self.execute(command, node_id).stdout)
        after = read_snapshot(self.store)
        self.execute("apply", prepared, "--approval", approval, code=2)
        self.assertEqual(after, read_snapshot(self.store))
        recovery = json.loads(self.execute("recover", result["transactionId"]).stdout)
        self.assertEqual(recovery["status"], "applied")
        self.assertEqual(after, read_snapshot(self.store))
        self.assertEqual(len(list((self.store / "changes").glob("*.json"))), 1)
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")

    def test_default_balanced_applies_draft_workflow_without_approval(self):
        self.init_unbound()
        proposal = ROOT / "tests/fixtures/agent-evaluation/resolved.proposal.json"
        plan = self.directory / "draft-plan.json"
        prepared = self.directory / "draft-prepared.json"
        self.execute("compile", proposal, "--out", plan)
        self.execute("prepare", plan, "--out", prepared)
        requirement = decode_json(prepared.read_bytes())["approvalRequirement"]
        self.assertEqual(requirement["effectiveMode"], "balanced")
        self.assertFalse(requirement["required"])
        self.assertEqual(requirement["balancedReviewReasons"], [])
        result = json.loads(self.execute("apply", prepared).stdout)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(json.loads(self.execute("validate").stdout)["status"], "passed")
        nodes = json.loads(self.execute("list").stdout)
        edges = json.loads(self.execute("edges").stdout)
        self.assertEqual(len(nodes), 4)
        self.assertEqual(len(edges), 4)
        self.assertTrue(all(node["lifecycle"] == "draft" for node in nodes))
        self.assertTrue(all(edge["status"] == "suggested" for edge in edges))
        history = decode_json((self.store / "changes" / f'{result["changeSetId"]}.json').read_bytes())
        self.assertEqual(history["approval"], {"status": "not_required"})
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")

    def test_lifecycle_and_edit_invalidation_through_the_cli(self):
        self.init_unbound("--mode", "autonomous")
        proposal = ROOT / "tests/fixtures/agent-evaluation/resolved.proposal.json"
        plan, prepared = self.directory / "initial-plan.json", self.directory / "initial-prepared.json"
        self.execute("compile", proposal, "--out", plan)
        self.execute("prepare", plan, "--out", prepared)
        self.execute("apply", prepared)
        node = next(item for item in json.loads(self.execute("list").stdout) if item["layer"] == "L1")
        node_id = node["id"]
        for index, target in enumerate(("review", "approved", "draft")):
            node = json.loads(self.execute("get", node_id).stdout)
            operation = {
                "opId": "op_lifecycle", "action": "transition_node",
                "nodeId": node_id, "expectedRevision": node["revision"],
                "fromLifecycle": node["lifecycle"], "toLifecycle": target,
                "basis": "user_explicit", "reason": "Exercise the design lifecycle",
            }
            if target == "draft":
                operation.pop("fromLifecycle")
                operation.pop("toLifecycle")
                operation.update(action="update_node", changes=[{
                    "op": "add", "path": "/content/rules/-", "value": "An additional rule for review",
                }])
            source = self.save(f"lifecycle-{index}.json", {
                "schemaVersion": "0.0.1", "kind": "modeling_proposal",
                "proposalId": f"prop_cli_lifecycle_{index}", "status": "ready",
                "summary": "Test design lifecycle", "questions": [], "operations": [operation],
            })
            plan = self.directory / f"plan-{index}.json"
            prepared = self.directory / f"prepared-{index}.json"
            self.execute("compile", source, "--out", plan)
            self.execute("prepare", plan, "--out", prepared)
            request = decode_json(prepared.read_bytes())
            self.assertFalse(request["approvalRequirement"]["required"])
            effect = request["lifecycleChanges"][0]
            self.assertEqual((effect["nodeId"], effect["from"], effect["to"]),
                             (node_id, node["lifecycle"], target))
            self.assertEqual(effect["reason"], "content_changed" if target == "draft" else "explicit_transition")
            result = json.loads(self.execute("apply", prepared).stdout)
            self.assertEqual(result["status"], "applied")
            self.assertEqual(result["validation"]["semantic"], "unverified")
            updated = json.loads(self.execute("get", node_id).stdout)
            self.assertEqual(updated["lifecycle"], target)
            self.assertEqual(updated["revision"], node["revision"] + 1)
            self.assertIn(node_id, {item["id"] for item in json.loads(self.execute("list", "--lifecycle", target).stdout)})
        self.assertEqual(json.loads(self.execute("validate").stdout)["status"], "passed")
        self.assertEqual(len(list((self.store / "changes").glob("*.json"))), 4)
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")

    def test_edge_confirmation_and_watch_filter_through_the_cli(self):
        self.init_unbound()
        source = ROOT / "tests/fixtures/agent-evaluation/resolved.proposal.json"
        initial_plan = self.directory / "initial-plan.json"
        initial_prepared = self.directory / "initial-prepared.json"
        self.execute("compile", source, "--out", initial_plan)
        self.execute("prepare", initial_plan, "--out", initial_prepared)
        self.execute("apply", initial_prepared)
        edge = json.loads(self.execute("edges", "--details").stdout)[0]
        self.assertEqual(edge["status"], "suggested")
        self.assertEqual(json.loads(self.execute("impact", edge["to"]).stdout), [])
        self.assertEqual(json.loads(self.execute("impact", edge["to"], "--include-suggested").stdout),
                         [{"nodeId": edge["from"], "depth": 1, "viaEdgeIds": [edge["id"]], "decision": "review",
                           "basis": "suggested"}])
        proposal = self.save("update-edge.json", {
            "schemaVersion": "0.0.1", "kind": "modeling_proposal", "proposalId": "prop_cli_confirm_edge",
            "status": "ready", "summary": "Confirm a reviewed relationship and its dependency scope",
            "questions": [], "operations": [{
                "opId": "op_confirm_edge", "action": "update_edge", "edgeId": edge["id"],
                "expectedRevision": edge["revision"], "basis": "user_explicit", "reason": "Reviewed dependency",
                "changes": [
                    {"op": "replace", "path": "/status", "value": "confirmed"},
                    {"op": "add", "path": "/watchPaths", "value": ["/content/description"]},
                ],
            }],
        })
        plan, prepared = self.directory / "edge-plan.json", self.directory / "edge-prepared.json"
        self.execute("compile", proposal, "--out", plan)
        self.execute("prepare", plan, "--out", prepared)
        request = decode_json(prepared.read_bytes())
        self.assertIn("relationship_update", request["approvalRequirement"]["balancedReviewReasons"])
        before = read_snapshot(self.store)
        denied = self.execute("apply", prepared, code=2)
        self.assertEqual(json.loads(denied.stderr)["error"]["code"], "APPROVAL_REQUIRED")
        self.assertEqual(read_snapshot(self.store), before)
        approval = self.save("edge-approval.json", {
            "status": "approved", "requestHash": request["requestHash"],
            "approvedBy": "test-only-synthetic-human", "approvedAt": "2026-10-21T12:00:00Z",
        })
        result = json.loads(self.execute("apply", prepared, "--approval", approval).stdout)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["validation"]["semantic"], "unverified")
        updated = next(item for item in json.loads(self.execute("edges", "--details").stdout) if item["id"] == edge["id"])
        self.assertEqual(updated, {**edge, "status": "confirmed", "revision": 2, "watchPaths": ["/content/description"]})
        changed = json.loads(self.execute("impact", edge["to"], "--changed-path", "/content/description").stdout)
        self.assertEqual({item["nodeId"] for item in changed}, {edge["from"]})
        self.assertEqual(json.loads(self.execute("impact", edge["to"], "--changed-path", "/title").stdout), [])
        # Once the Edge is confirmed, --include-suggested adds nothing and no item is marked suggested.
        plain = json.loads(self.execute("impact", edge["to"]).stdout)
        self.assertEqual(json.loads(self.execute("impact", edge["to"], "--include-suggested").stdout), plain)
        self.assertFalse(any("basis" in item for item in plain))
        for path, raw in before.items():
            if path.startswith("model/nodes/"):
                self.assertEqual((self.store / path).read_bytes(), raw)
        self.assertEqual(json.loads(self.execute("validate").stdout)["status"], "passed")
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")

    def test_view_create_update_delete_and_reference_queries_through_the_cli(self):
        self.init_unbound()

        def apply_proposal(label, operations):
            source = self.save(f"view-{label}.json", {
                "schemaVersion": "0.0.1", "kind": "modeling_proposal", "proposalId": f"prop_cli_view_{label}",
                "status": "ready", "summary": "Compose the design view", "questions": [],
                "operations": operations,
            })
            plan = self.directory / f"view-{label}-plan.json"
            prepared = self.directory / f"view-{label}-prepared.json"
            self.execute("compile", source, "--out", plan)
            self.execute("prepare", plan, "--out", prepared)
            request = decode_json(prepared.read_bytes())
            self.assertEqual(request["impacts"], [])
            self.assertIn("view_change", request["approvalRequirement"]["balancedReviewReasons"])
            before = read_snapshot(self.store)
            denied = self.execute("apply", prepared, code=2)
            self.assertEqual(json.loads(denied.stderr)["error"]["code"], "APPROVAL_REQUIRED")
            self.assertEqual(read_snapshot(self.store), before)
            approval = self.save(f"view-{label}-approval.json", {
                "status": "approved", "requestHash": request["requestHash"],
                "approvedBy": "test-only-synthetic-human", "approvedAt": "2026-10-21T12:00:00Z",
            })
            result = json.loads(self.execute("apply", prepared, "--approval", approval).stdout)
            self.assertEqual(result["status"], "applied")
            self.assertEqual(result["validation"]["semantic"], "unverified")
            return decode_json(plan.read_bytes())

        common = {"basis": "user_explicit", "reason": "A view references the source design"}
        plan = apply_proposal("create", [
            {**common, "opId": "op_create_view", "action": "create_view", "tempId": "tmp:overview",
             "view": {"title": "Overview", "sections": [{"title": "Intent", "nodeIds": ["tmp:intent"]}]}},
            {**common, "opId": "op_create_node", "action": "create_node", "tempId": "tmp:intent",
             "node": {"layer": "L0", "type": "principle", "title": "Intent", "content": {"rule": "Preserve the design"}}},
        ])
        node_id = plan["compileInfo"]["temporaryIds"]["tmp:intent"]
        view_id = plan["compileInfo"]["temporaryIds"]["tmp:overview"]
        node_bytes = (self.store / f"model/nodes/{node_id}.json").read_bytes()
        view = json.loads(self.execute("view", view_id).stdout)
        self.assertEqual(json.loads(self.execute("views", "--node", node_id, "--details").stdout), [view])
        self.assertEqual(view["revision"], 1)
        apply_proposal("update", [{
            **common, "opId": "op_update_view", "action": "update_view", "viewId": view_id,
            "expectedRevision": view["revision"], "changes": [
                {"op": "replace", "path": "/title", "value": "Reading order"},
                {"op": "add", "path": "/sections/-", "value": {"title": "Another context", "nodeIds": [node_id]}},
            ],
        }])
        updated = json.loads(self.execute("view", view_id).stdout)
        self.assertEqual((updated["revision"], updated["title"]), (2, "Reading order"))
        self.assertEqual(len(json.loads(self.execute("views", "--node", node_id).stdout)), 1)
        self.assertEqual(json.loads(self.execute("impact", node_id).stdout), [])
        apply_proposal("delete", [{
            **common, "opId": "op_delete_view", "action": "delete_view", "viewId": view_id,
            "expectedRevision": updated["revision"],
        }])
        self.assertEqual(json.loads(self.execute("views").stdout), [])
        self.assertEqual(json.loads(self.execute("views", "--node", node_id).stdout), [])
        self.execute("view", view_id, code=2)
        self.execute("views", "--node", "n_missing", code=2)
        self.assertEqual((self.store / f"model/nodes/{node_id}.json").read_bytes(), node_bytes)
        self.assertEqual(json.loads(self.execute("validate").stdout)["status"], "passed")
        self.assertEqual(len(list((self.store / "changes").glob("*.json"))), 3)
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")

    def test_config_query_and_update_use_current_policy_then_activate_new_settings(self):
        self.execute("init")
        config = json.loads(self.execute("config").stdout)
        self.assertEqual(config["revision"], 1)
        self.assertEqual(config["approval"]["defaultMode"], "balanced")
        proposal = self.save("config-proposal.json", {
            "schemaVersion": "0.0.1", "kind": "modeling_proposal", "proposalId": "prop_cli_config",
            "status": "ready", "summary": "Change project settings", "questions": [],
            "operations": [{
                "opId": "op_config_update", "action": "update_config", "basis": "user_explicit",
                "reason": "Explicit project configuration change", "expectedRevision": config["revision"],
                "changes": [
                    {"op": "replace", "path": "/project/name", "value": "설정 테스트"},
                    {"op": "replace", "path": "/approval/defaultMode", "value": "autonomous"},
                ],
            }],
        })
        plan, prepared = self.directory / "config-plan.json", self.directory / "config-prepared.json"
        self.execute("compile", proposal, "--out", plan)
        self.execute("prepare", plan, "--out", prepared)
        request = decode_json(prepared.read_bytes())
        self.assertEqual(request["approvalRequirement"]["effectiveMode"], "balanced")
        self.assertIn("config_change", request["approvalRequirement"]["balancedReviewReasons"])
        self.assertEqual(request["approvalRequirement"]["nodeIds"], [])
        before = read_snapshot(self.store)
        result = self.execute("apply", prepared, code=2)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "APPROVAL_REQUIRED")
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(request["approvalRequirement"]["humanTerminal"], ["approval.policy"])
        unattended = self.save("config-unattended.json", {
            "status": "approved", "requestHash": request["requestHash"],
            "approvedBy": "test-only-synthetic-human", "approvedAt": "2026-10-21T12:00:00Z",
        })
        result = self.execute("apply", prepared, "--approval", unattended, code=2)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "APPROVAL_REQUIRED")
        # A lower default mode is a person's at a terminal: a synthetic terminal approval.
        approval = self.save("config-approval.json", {
            "status": "approved", "requestHash": request["requestHash"],
            "approvedBy": "test-only-synthetic-human", "approvedAt": "2026-10-21T12:00:00Z",
            "approvedVia": "interactive_tty",
        })
        result = json.loads(self.execute("apply", prepared, "--approval", approval).stdout)
        self.assertEqual(result["status"], "applied")
        updated = json.loads(self.execute("config").stdout)
        self.assertEqual(updated["revision"], 2)
        self.assertEqual(updated["project"]["name"], "설정 테스트")
        self.assertEqual(updated["approval"]["defaultMode"], "autonomous")
        self.assertEqual(updated["approval"]["requiresExplicitApprovalFor"], config["approval"]["requiresExplicitApprovalFor"])
        self.assertEqual(json.loads(self.execute("validate").stdout)["status"], "passed")
        committed = read_snapshot(self.store)
        self.execute("compile", proposal, code=2)  # Stale Config revision.
        self.execute("apply", prepared, "--approval", approval, code=2)
        self.assertEqual(json.loads(self.execute("recover", result["transactionId"]).stdout)["status"], "applied")
        self.assertEqual(read_snapshot(self.store), committed)
        following = self.save("after-config-proposal.json", {
            "schemaVersion": "0.0.1", "kind": "modeling_proposal", "proposalId": "prop_after_config",
            "status": "ready", "summary": "Use the new approval policy", "questions": [],
            "operations": [{
                "opId": "op_create_node", "action": "create_node", "tempId": "tmp:intent",
                "basis": "user_explicit", "reason": "A new draft principle", "node": {
                    "layer": "L0", "type": "principle", "title": "Intent", "content": {"description": "Preserve design"},
                },
            }],
        })
        next_plan, next_prepared = self.directory / "next-plan.json", self.directory / "next-prepared.json"
        self.execute("compile", following, "--out", next_plan)
        self.execute("prepare", next_plan, "--out", next_prepared)
        next_request = decode_json(next_prepared.read_bytes())
        self.assertEqual(next_request["approvalRequirement"]["effectiveMode"], "autonomous")
        self.assertFalse(next_request["approvalRequirement"]["required"])
        self.assertEqual(json.loads(self.execute("apply", next_prepared).stdout)["status"], "applied")
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")

    def test_additional_operation_approval_is_opt_in_and_explained_in_cli_history(self):
        self.execute('init', '--mode', 'autonomous')

        def prepare_named(name, operations):
            proposal = self.save(name + '-proposal.json', {
                'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_cli_' + name,
                'status': 'ready', 'summary': 'Synthetic operation policy fixture', 'questions': [], 'operations': operations})
            compiled = json.loads(self.execute('compile', proposal).stdout)
            plan = self.save(name + '-plan.json', compiled)
            request = json.loads(self.execute('prepare', plan).stdout)
            return self.save(name + '-request.json', request), request, compiled

        path, request, _ = prepare_named('operation_policy', [{
            'opId': 'op_config', 'action': 'update_config', 'expectedRevision': 1,
            'basis': 'user_explicit', 'reason': 'Only confirmed relations require additional approval',
            'changes': [{'op': 'add', 'path': '/approval/requiresExplicitApprovalForOperations', 'value': ['edge.confirm']}]}])
        self.assertNotIn('operationReview', request['approvalRequirement'])
        self.execute('apply', path)
        config = json.loads(self.execute('config').stdout)
        self.assertEqual(config['approval']['requiresExplicitApprovalForOperations'], ['edge.confirm'])

        path, request, compiled = prepare_named('operation_nodes', [
            {'opId': 'op_' + name, 'action': 'create_node', 'tempId': 'tmp:' + name,
             'basis': 'user_explicit', 'reason': 'Synthetic independent responsibility',
             'node': {'layer': 'L6', 'type': 'feature_specification', 'title': name,
                      'content': {'description': name, 'acceptanceCriteria': ['Synthetic criterion']}}}
            for name in ('source', 'dependency', 'suggestion')])
        self.assertFalse(request['approvalRequirement']['required'])
        self.assertEqual(request['approvalRequirement']['operationReview']['matched'], [])
        self.execute('apply', path)
        ids = compiled['compileInfo']['temporaryIds']
        for name, basis in (('suggestion', 'inferred'), ('source', 'user_explicit')):
            path, request, compiled = prepare_named('operation_' + name, [{
                'opId': 'op_link', 'action': 'link_nodes', 'basis': basis, 'reason': 'Synthetic relationship',
                'from': ids['tmp:' + name], 'to': ids['tmp:dependency'], 'type': 'depends_on'}])
            requirement = request['approvalRequirement']
            self.assertEqual(requirement['effectiveMode'], 'autonomous')
            self.assertEqual(requirement['operationReview']['matched'], [] if basis == 'inferred' else ['edge.confirm'])
            if basis == 'inferred':
                self.execute('apply', path)
            else:
                before = read_snapshot(self.store)
                denied = self.execute('apply', path, code=2)
                self.assertEqual(json.loads(denied.stderr)['error']['code'], 'APPROVAL_REQUIRED')
                self.assertEqual(read_snapshot(self.store), before)
                approval = self.save('operation-approval.json', {
                    'status': 'approved', 'requestHash': request['requestHash'],
                    'approvedBy': 'synthetic-cli-test-human', 'approvedAt': '2026-10-22T10:00:00Z'})
                self.execute('apply', path, '--approval', approval)
                trace = json.loads(self.execute('trace', compiled['changeSet']['id']).stdout)
                self.assertEqual(trace['approvalRequirement'], requirement)
        self.assertEqual(json.loads(self.execute('validate').stdout)['status'], 'passed')
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_history_log_trace_and_diff_read_committed_changes_from_installed_or_source_cli(self):
        prepared = self.prepare()
        request = decode_json(prepared.read_bytes())
        empty = json.loads(self.execute("log").stdout)
        self.assertEqual(empty["total"], 0)
        approval = self.save("history-approval.json", {
            "status": "approved", "requestHash": request["requestHash"],
            "approvedBy": "test-only-synthetic-human", "approvedAt": "2026-10-21T12:00:00Z",
        })
        applied = json.loads(self.execute("apply", prepared, "--approval", approval).stdout)
        change_id = applied["changeSetId"]
        all_bytes = {p.relative_to(self.store): p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        log = json.loads(self.execute("log", "--limit", 1).stdout)
        self.assertEqual(log["total"], 1)
        self.assertEqual(log["items"][0]["changeSetId"], change_id)
        self.assertEqual(log["items"][0]["executionStatus"], "committed")
        node_id = next(op["targetId"] for op in request["changeSet"]["operations"] if op["entity"] == "node")
        self.assertEqual(json.loads(self.execute("log", "--node", node_id).stdout)["total"], 1)
        self.assertEqual(json.loads(self.execute("log", "--offset", 1).stdout)["items"], [])
        trace = json.loads(self.execute("trace", change_id).stdout)
        self.assertEqual(trace["changeSet"]["operations"], request["changeSet"]["operations"])
        self.assertEqual(trace["approvalRequirement"], request["approvalRequirement"])
        self.assertEqual(trace["validationReport"]["scope"]["semantic"], "unverified")
        diff = json.loads(self.execute("diff", change_id, "--entity", "node", "--target", node_id).stdout)
        self.assertTrue(diff["available"])
        self.assertEqual(len(diff["files"]), 1)
        self.assertEqual(diff["files"][0]["targetId"], node_id)
        self.assertFalse(diff["files"][0]["changes"][0]["beforeExists"])
        self.assertEqual(diff["files"][0]["afterRevision"], 1)
        self.assertEqual({p.relative_to(self.store): p.read_bytes() for p in self.store.rglob("*") if p.is_file()}, all_bytes)
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")

    def test_history_errors_and_core_lock_are_preserved_by_cli(self):
        self.execute("init")
        for args, expected in (
            (("trace", "chg_missing"), "UNKNOWN_CHANGESET"),
            (("diff", "chg_missing"), "UNKNOWN_CHANGESET"),
            (("log", "--limit", "0"), "INVALID_QUERY"),
            (("log", "--target", "project"), "INVALID_QUERY"),
            (("log", "--node", "n_example", "--entity", "node"), "INVALID_QUERY"),
        ):
            result = self.execute(*args, code=2)
            self.assertEqual(json.loads(result.stderr)["error"]["code"], expected)
        with project_lock(self.store):
            result = self.execute("--wait", "0", "log", code=75)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "STORE_BUSY")

    def test_rollback_prepares_then_uses_existing_approval_apply_and_history_commands(self):
        original_path = self.prepare()
        original = decode_json(original_path.read_bytes())
        approval = self.save("original-approval.json", {
            "status": "approved", "requestHash": original["requestHash"],
            "approvedBy": "synthetic-cli-test", "approvedAt": "2026-10-21T12:00:00Z",
        })
        source = json.loads(self.execute("apply", original_path, "--approval", approval).stdout)
        old_history = (self.store / f'changes/{source["changeSetId"]}.json').read_bytes()
        before = read_snapshot(self.store)
        prepared_path = self.directory / "rollback.json"
        request = json.loads(self.execute("rollback", source["changeSetId"], "--reason", "Undo the bootstrap",
                                          "--out", prepared_path).stdout)
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(request, decode_json(prepared_path.read_bytes()))
        self.assertEqual(request["changeSet"]["reverts"], source["changeSetId"])
        self.execute("apply", prepared_path, code=2)
        self.execute("apply", prepared_path, "--approval", approval, code=2)
        rollback_approval = self.save("rollback-approval.json", {
            "status": "approved", "requestHash": request["requestHash"],
            "approvedBy": "synthetic-cli-test", "approvedAt": "2026-10-21T12:01:00Z",
        })
        result = json.loads(self.execute("apply", prepared_path, "--approval", rollback_approval).stdout)
        self.assertEqual(result["status"], "applied")
        self.assertEqual(json.loads(self.execute("list").stdout), [])
        self.assertEqual(json.loads(self.execute("edges").stdout), [])
        self.assertEqual(json.loads(self.execute("validate").stdout)["status"], "passed")
        trace = json.loads(self.execute("trace", result["changeSetId"]).stdout)
        self.assertEqual(trace["changeSet"]["reverts"], source["changeSetId"])
        diff = json.loads(self.execute("diff", result["changeSetId"]).stdout)
        self.assertTrue(all(f["afterRevision"] is None for f in diff["files"]))
        self.assertEqual(json.loads(self.execute("log").stdout)["total"], 2)
        self.assertEqual((self.store / f'changes/{source["changeSetId"]}.json').read_bytes(), old_history)
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")
        error = self.execute("rollback", source["changeSetId"], "--reason", "Duplicate", code=2)
        self.assertEqual(json.loads(error.stderr)["error"]["code"], "ALREADY_REVERTED")

    def test_rollback_cli_reports_unknown_source_required_reason_and_store_lock(self):
        self.execute("init")
        unknown = self.execute("rollback", "chg_missing", "--reason", "Inspect source", code=2)
        self.assertEqual(json.loads(unknown.stderr)["error"]["code"], "UNKNOWN_CHANGESET")
        self.execute("rollback", "chg_missing", code=64)
        with project_lock(self.store):
            result = self.execute("--wait", "0", "rollback", "chg_missing", "--reason", "Inspect source", code=75)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "STORE_BUSY")

    def test_denied_approval_and_stale_prepared_preserve_model(self):
        prepared = self.prepare()
        request = decode_json(prepared.read_bytes())
        approval = self.save("denied.json", {
            "status": "rejected", "requestHash": request["requestHash"],
            "approvedBy": "test-only-synthetic-human", "approvedAt": "2026-10-21T12:00:00Z",
        })
        before = read_snapshot(self.store)
        self.execute("apply", prepared, "--approval", approval, code=2)
        self.assertEqual(before, read_snapshot(self.store))
        config = decode_json((self.store / "config.json").read_bytes())
        config["revision"] += 1
        (self.store / "config.json").write_bytes(encode_json(config))
        changed = read_snapshot(self.store)
        self.execute("apply", prepared, code=2)
        self.assertEqual(changed, read_snapshot(self.store))

    def test_explicit_project_before_or_after_command_and_discovery(self):
        self.execute("init")
        nested = self.directory / "src"
        nested.mkdir()
        for args in (("list",), ("--project", self.directory, "list"),
                     ("list", "--project", self.store)):
            self.assertEqual(json.loads(self.execute(*args, cwd=nested).stdout), [])

    def test_out_never_clobbers_model_lock_or_existing_file(self):
        self.execute("init")
        existing = self.save("plan.json", {"keep": True})
        lock = self.directory / ".inspan.lock"
        before = read_snapshot(self.store)
        lock_stat = lock.stat()
        for target in (self.store / "config.json", self.store / "plan.json", lock, existing):
            with self.subTest(target=target):
                self.execute("compile", BOOTSTRAP, "--out", target, code=2)
        self.assertEqual(before, read_snapshot(self.store))
        self.assertEqual(decode_json(existing.read_bytes()), {"keep": True})
        self.assertEqual(lock.stat().st_ino, lock_stat.st_ino)

    def test_output_symlink_is_not_overwritten_or_followed(self):
        self.execute("init")
        target = self.directory / "outside.json"
        link = self.directory / "plan.json"
        symlink_or_skip(self, link, target)
        self.execute("compile", BOOTSTRAP, "--out", link, code=2)
        self.assertTrue(link.is_symlink())
        self.assertFalse(target.exists())

    def test_output_broken_symlink_is_rejected_before_an_exclusive_open(self):
        target = self.directory / "outside.json"
        link = self.directory / "plan.json"
        symlink_or_skip(self, link, target)
        # POSIX exclusive create rejects this itself; Windows may follow it.
        with patch.object(Path, "open") as opened:
            with self.assertRaisesRegex(StoreError, "already exists"):
                cli.write_output_bytes(link, encode_json({"keep": True}), self.store)
            opened.assert_not_called()
        self.assertTrue(link.is_symlink())
        self.assertFalse(target.exists())

    def test_init_explicit_mode_and_no_silent_project_override(self):
        self.execute("--project", self.directory, "init", code=2)
        self.assertFalse(self.store.exists())
        self.execute("init", "--mode", "strict")
        config = decode_json((self.store / "config.json").read_bytes())
        self.assertEqual(config["approval"]["defaultMode"], "strict")

    def test_bad_json_contracts_and_unknown_nodes_return_useful_errors(self):
        self.execute("init")
        for content in ('{"schemaVersion":', '{"x":1,"x":2}', '[]', 'null'):
            bad = self.directory / "bad.json"
            bad.write_text(content)
            for command in ("compile", "prepare", "apply"):
                with self.subTest(content=content, command=command):
                    result = self.execute(command, bad, code=2)
                    self.assertIn("error", json.loads(result.stderr))
        for command in ("get", "related", "impact", "context", "references"):
            result = self.execute(command, "n_missing", code=2)
            self.assertIn("unknown node", json.loads(result.stderr)["error"]["message"])

    def test_validator_failure_has_distinct_exit_code(self):
        self.execute("init")
        config = decode_json((self.store / "config.json").read_bytes())
        config["revision"] = 0
        (self.store / "config.json").write_bytes(encode_json(config))
        result = json.loads(self.execute("validate", code=1).stdout)
        self.assertEqual(result["status"], "failed")
        self.assertTrue(result["errors"])

    def test_malformed_model_records_are_listed_as_broken_instead_of_failing_reads(self):
        self.execute("init")
        # Not an object, no id, an unhashable id, no key, a wrong key type: each is one broken record named by its file.
        for document, ident in (("[]", "broken"), ('{"key": "k_broken"}', "broken"), ('{"id": ["n_x"], "key": "k_broken"}', "broken"),
                                ('{"id": "n_broken_one"}', "n_broken_one"), ('{"id": "n_broken_one", "key": 7}', "n_broken_one")):
            with self.subTest(document=document):
                (self.store / "model/nodes/broken.json").write_text(document)
                for args in (("list",), ("search", "example")):
                    result = json.loads(self.execute(*args).stdout)
                    self.assertEqual(result["items"], [])
                    [record] = result["brokenRecords"]
                    self.assertEqual((record["entity"], record["id"], record["path"], record["cause"]),
                                     ("node", ident, "model/nodes/broken.json", "schema"))
                error = json.loads(self.execute("get", ident, code=2).stderr)["error"]
                self.assertEqual((error["code"], error["path"]), ("BROKEN_RECORD", "model/nodes/broken.json"))
                self.execute("validate", code=1)

    def test_version_and_help_without_a_project(self):
        program = "inspan"
        self.assertEqual(self.execute("--version").stdout.strip(), f"{program} {__version__}")
        help_text = self.execute("--help").stdout
        self.assertIn(f"usage: {program}", help_text)
        self.assertIn("init", help_text)
        result = self.execute("list", code=2)
        self.assertIn(f"{program} init", json.loads(result.stderr)["error"]["message"])


class WriteWaitTests(TemporaryProject):
    """config ai.writeWait: the gate wait of a write command given no --wait; init, gui and adapter never take it."""

    def args(self, *argv):
        args = cli.parser().parse_args([*argv, '--project', str(self.directory)])
        args.project = cli.select_project(args)  # as main() does before run()
        return args

    def test_write_commands_wait_and_others_do_not(self):
        init_project(self.directory, preset='loop')
        self.assertEqual(cli.write_wait(self.args('change', 'design/x.proposal.json')), 15.0)
        self.assertEqual(cli.write_wait(self.args('apply', 'x.prepared.json')), 15.0)
        self.assertEqual(cli.write_wait(self.args('artifact-observation', 'record', 'a_x')), 15.0)
        self.assertIsNone(cli.write_wait(self.args('gui')))
        self.assertIsNone(cli.write_wait(self.args('search', 'x')))
        seen = []
        with patch.object(cli, 'set_default_wait', side_effect=seen.append), \
                patch.dict(cli.COMMAND_MODULES, {'change': argparse.Namespace(run=lambda args: 0),
                                                 'gui': argparse.Namespace(run=lambda args: 0)}):
            cli.run(self.args('change', 'design/x.proposal.json'))
            cli.run(self.args('change', 'design/x.proposal.json', '--wait', '2'))
            cli.run(self.args('gui'))
        self.assertEqual(seen[:2], [15.0, 2.0], 'an explicit --wait wins')
        self.assertNotEqual(seen[2], 15.0)

    def test_without_the_setting_a_write_does_not_wait(self):
        init_project(self.directory)
        self.assertIsNone(cli.write_wait(self.args('change', 'design/x.proposal.json')))


class CLIContractTests(TemporaryProject):
    """Help, paging, error shapes, exit codes and the approve command."""

    def prepare(self):
        self.init_unbound("--name", "CLI contract")
        plan = self.directory / "plan.json"
        self.execute("compile", BOOTSTRAP, "--out", plan)
        prepared = self.directory / "prepared.json"
        self.execute("prepare", plan, "--out", prepared)
        return prepared

    def main(self, *argv, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.stdin", io.StringIO(stdin)), redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(map(str, argv)))
        return code, out.getvalue(), err.getvalue()

    def test_every_command_and_subcommand_has_one_line_help(self):
        missing, names = [], []
        pending = [("", cli.parser())]
        while pending:
            prefix, parser = pending.pop()
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    listed = {choice.dest: choice for choice in action._choices_actions}
                    for name, sub in action.choices.items():
                        names.append(prefix + name)
                        hidden = not prefix and name in cli.HIDDEN_COMMANDS
                        self.assertIs(name in listed, not hidden, prefix + name)
                        line = listed[name].help if name in listed else sub.description
                        if not (line or "").strip():
                            missing.append(prefix + name)
                        pending.append((prefix + name + " ", sub))
        self.assertEqual(missing, [], "subcommands without help")
        for name in ("compile", "prepare", "apply", "approve", "get", "search", "edges", "related", "impact", "context"):
            self.assertIn(name, names)
        help_text = self.execute("--help").stdout
        self.assertIn("compile a Proposal into an UNAPPLIED ChangeSet", help_text)
        # Hidden commands are named once, in the epilog, not in the command list or the usage line; they still run.
        words = " ".join(help_text.split())
        self.assertIn("Less common commands, not listed above: " + ", ".join(cli.HIDDEN_COMMANDS) + ".", words)
        self.assertNotIn("{init,", help_text)
        listed = [line.split()[0] for line in help_text.splitlines() if line.startswith("    ") and line.split()]
        self.assertFalse(set(listed) & set(cli.HIDDEN_COMMANDS), listed)
        self.assertEqual(len(set(listed) & {name for name, _ in cli.COMMANDS}), len(cli.COMMANDS) - len(cli.HIDDEN_COMMANDS))
        self.assertIn("--depth", self.execute("related", "--help").stdout)
        self.assertIn("safe change pipeline", help_text)
        self.assertNotIn("Installable CLI", help_text)
        self.assertIn("--limit", self.execute("search", "--help").stdout)
        compile_help = self.execute("compile", "--help").stdout
        self.assertIn("Proposal JSON", compile_help)
        self.assertIn("--project PROJECT", compile_help)

    def test_output_write_failure_keeps_the_computed_result_on_stdout(self):
        self.execute("init")
        existing = self.save("plan.json", {"keep": True})
        for target in (existing, self.directory / "missing-parent" / "plan.json", self.store / "config.json"):
            with self.subTest(target=target):
                result = self.execute("compile", BOOTSTRAP, "--out", target, code=2)
                self.assertEqual(json.loads(result.stderr)["error"]["code"], "OUTPUT_WRITE_FAILED")
                # compile/prepare refuse a known-bad --out before computing: no plan on stdout that a script could
                # mistake for the file (a write that fails after computing still prints the result).
                self.assertEqual(result.stdout, "")
        self.assertEqual(decode_json(existing.read_bytes()), {"keep": True})
        self.assertFalse((self.directory / "missing-parent").exists())
        # A Core failure still reports its own code and prints no result.
        bad = self.directory / "bad.json"
        bad.write_text("[]")
        result = self.execute("compile", bad, "--out", self.directory / "new.json", code=2)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "INVALID_INPUT")
        self.assertEqual(result.stdout, "")
        self.assertFalse((self.directory / "new.json").exists())

    def test_listing_commands_default_to_bare_arrays_and_page_only_on_request(self):
        prepared = self.prepare()
        request = decode_json(prepared.read_bytes())
        approval = self.save("approval.json", {
            "status": "approved", "requestHash": request["requestHash"],
            "approvedBy": "test-only-synthetic-human", "approvedAt": "2026-10-21T12:00:00Z",
        })
        self.execute("apply", prepared, "--approval", approval)
        # The default is compact (identity, status, one-line summary); --details prints whole documents.
        nodes = json.loads(self.execute("list", "--details").stdout)
        self.assertIsInstance(nodes, list)
        self.assertEqual(len(nodes), 8)
        self.assertIn("content", nodes[0])
        compact = json.loads(self.execute("list").stdout)
        self.assertIsInstance(compact, list)
        self.assertEqual([n["id"] for n in compact], [n["id"] for n in nodes])
        self.assertEqual(set(compact[0]), set(nodes[0]) & {"id", "key", "layer", "type", "lifecycle", "revision",
                                                           "title", "summary"})
        self.assertEqual(json.loads(self.execute("list", "--summary").stdout), compact)
        self.execute("list", "--summary", "--details", code=64)
        page = json.loads(self.execute("list", "--limit", "3", "--offset", "6", "--details").stdout)
        self.assertEqual({k: v for k, v in page.items() if k != "items"},
                         {"total": 8, "offset": 6, "limit": 3, "hasMore": False})
        self.assertEqual(page["items"], nodes[6:8])
        page = json.loads(self.execute("list", "--offset", "0").stdout)
        self.assertEqual((page["limit"], page["hasMore"], page["items"]), (20, False, compact))
        edges = json.loads(self.execute("edges", "--details").stdout)
        self.assertIn("reason", edges[0])
        paged = json.loads(self.execute("edges", "--limit", "5").stdout)
        self.assertEqual((paged["total"], paged["limit"], paged["offset"], paged["hasMore"]), (13, 5, 0, True))
        # The default keeps an Edge's reason (what a suggested Edge is decided from); origin and watchPaths need --details.
        self.assertEqual(paged["items"][0]["reason"], edges[0]["reason"])
        self.assertFalse({"origin", "watchPaths"} & set(paged["items"][0]))
        self.assertEqual([e["id"] for e in paged["items"]], [e["id"] for e in edges[:5]])
        # An end with a key is named by it; its ID stays only for a Node without a key.
        for full, short in zip(edges, json.loads(self.execute("edges").stdout)):
            for end in ("from", "to"):
                self.assertEqual(short.get(f"{end}Key"), full[f"{end}Key"])
                self.assertEqual(short.get(end), None if full[f"{end}Key"] else full[end])
        self.assertEqual(json.loads(self.execute("views", "--limit", "1").stdout),
                         {"items": [], "total": 0, "offset": 0, "limit": 1, "hasMore": False})
        self.assertEqual(json.loads(self.execute("artifacts", "--summary").stdout), [])
        for args in (("list", "--limit", "0"), ("list", "--limit", "101"), ("list", "--offset", "-1"),
                     ("search", "TodoList", "--limit", "0"), ("search", "TodoList", "--limit", "-1"),
                     ("search", "TodoList", "--limit", "101"), ("search", "   ")):
            with self.subTest(args=args):
                result = self.execute(*args, code=2)
                self.assertEqual(json.loads(result.stderr)["error"]["code"], "INVALID_INPUT")
        self.assertTrue(json.loads(self.execute("search", "TodoList", "--limit", "1").stdout))

    def test_unknown_ids_are_reported_without_repr_quotes(self):
        self.execute("init")
        for args in (("get", "n_missing"), ("view", "v_missing"), ("artifact", "a_missing"), ("trash", "t_missing"),
                     ("render", "v_missing"), ("related", "n_missing"), ("edges", "--node", "n_missing")):
            with self.subTest(args=args):
                error = json.loads(self.execute(*args, code=2).stderr)["error"]
                self.assertEqual(error["code"], "INVALID_INPUT")
                self.assertRegex(error["message"], r"^unknown (node|view|artifact|trash entry) [a-z]_missing$")

    def test_internal_errors_interrupts_and_deep_json_have_distinct_exit_codes(self):
        self.execute("init")
        with patch.object(cli, "run", side_effect=RuntimeError("simulated internal failure")):
            code, out, err = self.main("list")
        self.assertEqual((code, out), (3, ""))
        self.assertEqual(json.loads(err),
                         {"error": {"code": "INTERNAL_ERROR", "message": "simulated internal failure",
                                    "action": "inspect", "retryable": False, "type": "RuntimeError"}, "exitCode": 3})
        self.assertNotIn("Traceback", err)
        with patch.object(cli, "run", side_effect=KeyboardInterrupt()):
            code, out, err = self.main("list")
        self.assertEqual((code, out, json.loads(err)["error"]["code"], json.loads(err)["exitCode"]),
                         (130, "", "INTERRUPTED", 130))
        deep = self.directory / "deep.json"
        for depth in (cli.MAX_JSON_DEPTH + 1, 5000):
            deep.write_text('{"content": ' + "[" * depth + "]" * depth + "}")
            for command in ("compile", "prepare", "apply"):
                with self.subTest(depth=depth, command=command):
                    result = self.execute(command, deep, code=2)
                    error = json.loads(result.stderr)["error"]
                    self.assertEqual(error["code"], "INVALID_INPUT")
                    self.assertIn("nesting too deep", error["message"])
        with patch.object(cli_common, "load_input", side_effect=RecursionError()):
            code, out, err = self.main("compile", deep, "--project", self.directory)
        self.assertEqual((code, json.loads(err)["error"]["code"]), (2, "INVALID_INPUT"))

    def test_agent_show_markdown_and_brief_formats(self):
        for role in ("common", "modeling"):
            data = json.loads(self.execute("agent", "show", role).stdout)
            self.assertNotIn("brief", data)
            text = self.execute("agent", "show", role, "--format", "markdown").stdout
            expected = "\n\n".join(item["content"].rstrip("\n") for item in data["instructions"]) + "\n"
            self.assertEqual(text, expected)
            self.assertTrue(text.startswith("# "))
            self.assertEqual(json.loads(self.execute("agent", "show", role, "--format", "json").stdout), data)
        agents = Path(json.loads(self.execute("agent", "show", "common").stdout)["resources"]["agents"])
        common_brief = agents / "common.brief.md"
        for role in ("modeling", "common"):
            # The default load is the common brief, then the role brief; stdout readers cannot follow
            # relative links, so it ends with the commands for the sections and the full text.
            files = [common_brief] if role == "common" else [common_brief, agents / f"{role}.brief.md"]
            scope = "common rules" if role == "common" else "common rules and this role"
            self.assertEqual(self.execute("agent", "show", role, "--brief").stdout,
                             "\n\n".join(p.read_text(encoding="utf-8").rstrip("\n") for p in files) + "\n"
                             f"\n---\nWhen stuck, list sections with `inspan agent show {role} --toc` and read one with "
                             f"`inspan agent show {role} --section <id>`.\n"
                             f"Full instructions ({scope}): `inspan agent show {role}`\n")
            data = json.loads(self.execute("agent", "show", role, "--brief", "--format", "json").stdout)
            self.assertTrue(data["brief"])
            self.assertEqual(data["fullInstructions"], f"inspan agent show {role}")
            self.assertEqual(data["tableOfContents"], f"inspan agent show {role} --toc")
            self.assertEqual([Path(i["path"]) for i in data["instructions"]], files)
        for role in ("interview", "modeling", "change-planning", "implementation", "scanner", "common"):
            self.assertTrue((agents / f"{role}.brief.md").is_file(), role)
        # The parts are alternatives: argparse refuses two of them (exit 2, usage on stderr).
        result = self.execute("agent", "show", "modeling", "--brief", "--toc", code=64)
        self.assertIn("not allowed with argument", result.stderr)

    def test_project_given_twice_must_agree(self):
        self.execute("init")
        other = self.directory / "other"
        other.mkdir()
        self.execute("init", other)
        self.assertEqual(json.loads(self.execute("--project", self.directory, "list", "--project", self.store).stdout), [])
        self.assertEqual(json.loads(self.execute("--project", self.directory, "list", "--project", ".").stdout), [])
        # Compared after resolve(), like find_project: `app/other/..` is the same store as `app`.
        self.assertEqual(json.loads(self.execute("--project", self.directory, "list", "--project",
                                                 self.directory / "other" / "..").stdout), [])
        self.assertEqual(json.loads(self.execute("--project", self.directory / "other" / "..", "list",
                                                 "--project", self.store).stdout), [])
        for first, second in ((self.directory, other), (self.directory / "nonexistent", self.directory)):
            with self.subTest(first=first, second=second):
                result = self.execute("--project", first, "list", "--project", second, code=2)
                error = json.loads(result.stderr)["error"]
                self.assertEqual(error["code"], "INVALID_INPUT")
                self.assertIn("--project specified twice", error["message"])

    def test_program_name_is_inspan_however_it_is_invoked(self):
        for argv0, program in (("/usr/local/bin/inspan", "inspan"), ("inspan.exe", "inspan"),
                               (str(ROOT / "src/inspan/cli/main.py"), "inspan")):
            with self.subTest(argv0=argv0), patch.object(sys, "argv", [argv0]):
                self.assertEqual(project_api.program_name(), program)
                self.assertEqual(cli.parser().prog, program)
                self.assertIn(f"usage: {program}", cli.parser().format_help())
                with self.assertRaisesRegex(StoreError, f"run '{program} init'"):
                    find_project(cwd=self.directory)

    def test_approve_requires_a_terminal_confirmation_or_an_explicit_non_interactive_flag(self):
        prepared = self.prepare()
        request = decode_json(prepared.read_bytes())
        hash8 = request["requestHash"][:8]
        before = read_snapshot(self.store)
        approval = self.directory / "approval.json"
        # A subprocess without a terminal must refuse unless --non-interactive is explicit.
        result = self.execute("approve", prepared, "--by", "human", "--out", approval, code=2)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "NON_INTERACTIVE_APPROVAL")
        # The refusal reaches a host AI's shell: it names the human path only, never the unattended flag.
        message = json.loads(result.stderr)["error"]["message"]
        self.assertNotIn("--non-interactive", message)
        self.assertIn("in their own terminal", message)
        self.assertIn(shlex.join(['inspan', 'approve', str(prepared)]), message)
        self.assertFalse(approval.exists())
        self.execute("approve", prepared, "--by", "   ", "--non-interactive", "--out", approval, code=2)
        self.assertFalse(approval.exists())
        self.execute("--project", self.directory, "approve", prepared, "--by", "human", "--non-interactive", code=2)
        plan = self.directory / "plan.json"
        self.execute("approve", plan, "--by", "human", "--non-interactive", code=2)
        # Only a prepared request (prepared_apply / prepared_erasure) can be approved, not any JSON with a hash.
        # A list or object kind names the allowed kinds instead of an unhashable-type TypeError message.
        for name, document in (("hash-only.json", {"requestHash": request["requestHash"]}),
                               ("wrong-kind.json", {**request, "kind": "changeset"}),
                               ("list-kind.json", {**request, "kind": []}),
                               ("object-kind.json", {**request, "kind": {}})):
            with self.subTest(name=name):
                result = self.execute("approve", self.save(name, document), "--by", "human", "--non-interactive",
                                      "--out", self.directory / (name + ".approval"), code=2)
                error = json.loads(result.stderr)["error"]
                self.assertEqual(error["code"], "INVALID_INPUT")
                self.assertIn("prepared_apply", error["message"])
                self.assertFalse((self.directory / (name + ".approval")).exists())
        # In a terminal the approver must type the first eight hash characters.
        with patch.object(cli_apply, "interactive", return_value=True):
            code, out, err = self.main("approve", prepared, "--by", "human", "--out", approval, stdin="yes\n")
            self.assertEqual((code, out), (2, ""))
            self.assertEqual(json.loads(err[err.rindex('{"error"'):])["error"]["code"], "APPROVAL_NOT_CONFIRMED")
            self.assertIn(hash8, err)
            self.assertIn("operations (", err)
            self.assertFalse(approval.exists())
            code, out, err = self.main("approve", prepared, "--by", "human", "--out", approval, stdin=f"yes {hash8}\n")
            self.assertEqual(code, 0, err)
        record = json.loads(out)
        self.assertEqual(record, decode_json(approval.read_bytes()))
        self.assertEqual((record["status"], record["requestHash"], record["approvedBy"], record["approvedVia"]),
                         ("approved", request["requestHash"], "human", "interactive_tty"))
        self.assertRegex(record["approvedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(before, read_snapshot(self.store))
        unattended = self.directory / "unattended.json"
        record = json.loads(self.execute("approve", prepared, "--by", "ci-bot", "--non-interactive", "--out", unattended).stdout)
        self.assertEqual(record["approvedVia"], "non_interactive")
        self.assertEqual(before, read_snapshot(self.store))
        # Apply keeps approvedVia in the committed ChangeSet and in the trace.
        applied = json.loads(self.execute("apply", prepared, "--approval", unattended).stdout)
        self.assertEqual(applied["status"], "applied")
        trace = json.loads(self.execute("trace", applied["changeSetId"]).stdout)
        self.assertEqual(trace["changeSet"]["approval"],
                         {k: record[k] for k in ("status", "approvedBy", "approvedAt", "approvedVia")})
        self.assertEqual(trace["transactions"][0]["approval"]["approvedVia"], "non_interactive")
        self.assertEqual(json.loads(self.execute("validate").stdout)["status"], "passed")
        self.assertEqual(json.loads(self.execute("recover", applied["transactionId"]).stdout)["status"], "applied")

    def approve_and_apply(self, prepared, *extra, stdin="", name=None):
        """`apply --approve` as a human at a terminal; `name` is what `git config user.name` gives."""
        with patch.object(cli_apply, "interactive", return_value=True), patch.object(cli_apply, "git_user_name", return_value=name):
            return self.main("apply", prepared, "--approve", "--project", self.directory, *extra, stdin=stdin)

    def test_apply_approve_asks_the_name_and_the_hash_then_writes_the_approval_and_applies(self):
        prepared = self.prepare()
        request = decode_json(prepared.read_bytes())
        hash8 = request["requestHash"][:8]
        before = read_snapshot(self.store)
        approval = self.directory / "approval.json"
        # A wrong confirmation records and applies nothing.
        code, out, err = self.approve_and_apply(prepared, stdin="Ada\nyes\n")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(json.loads(err[err.rindex('{"error"'):])["error"]["code"], "APPROVAL_NOT_CONFIRMED")
        self.assertIn("Approver name: ", err)
        self.assertFalse(approval.exists())
        self.assertEqual(before, read_snapshot(self.store))
        # No default name and only empty answers (or the end of input): refused before the request is shown.
        for stdin in ("\n\n\n", ""):
            with self.subTest(stdin=stdin):
                code, _, err = self.approve_and_apply(prepared, stdin=stdin)
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(err[err.rindex('{"error"'):])["error"]["code"], "APPROVAL_NOT_CONFIRMED")
                self.assertNotIn(hash8, err)
                self.assertFalse(approval.exists())
        # Enter takes the Git user name shown in brackets; the approval goes next to the prepared file.
        code, out, err = self.approve_and_apply(prepared, stdin=f"\nyes {hash8}\n", name="Ada Lovelace")
        self.assertEqual(code, 0, err)
        self.assertIn("Approver name [Ada Lovelace]: ", err)
        self.assertIn("operations (", err)
        self.assertIn("Approval recorded in", err)
        applied = json.loads(out)
        self.assertEqual(applied["status"], "applied")
        record = decode_json(approval.read_bytes())
        self.assertEqual((record["status"], record["requestHash"], record["approvedBy"], record["approvedVia"]),
                         ("approved", request["requestHash"], "Ada Lovelace", "interactive_tty"))
        trace = json.loads(self.execute("trace", applied["changeSetId"]).stdout)
        self.assertEqual(trace["changeSet"]["approval"],
                         {k: record[k] for k in ("status", "approvedBy", "approvedAt", "approvedVia")})

    def test_apply_approve_types_a_name_over_the_default_and_writes_the_named_file(self):
        prepared = self.prepare()
        hash8 = decode_json(prepared.read_bytes())["requestHash"][:8]
        approval = self.directory / "chosen.approval.json"
        code, out, err = self.approve_and_apply(prepared, "--approval", approval, stdin=f"Grace\nyes {hash8}\n",
                                                name="Ada")
        self.assertEqual(code, 0, err)
        self.assertEqual(decode_json(approval.read_bytes())["approvedBy"], "Grace")
        self.assertFalse((self.directory / "approval.json").exists())

    def test_apply_approve_reuses_a_valid_approval_and_refuses_another_request(self):
        prepared = self.prepare()
        request = decode_json(prepared.read_bytes())
        before = read_snapshot(self.store)
        approval = self.directory / "approval.json"
        # An approval of another request (or a rejection of this one) is never overwritten and nothing is
        # applied. A person's rejection is its own refusal (APPROVAL_REJECTED), checked before anything is asked.
        for record, expected in (({"status": "approved", "requestHash": "0" * 64, "approvedBy": "Ada",
                                   "approvedAt": "2026-01-01T00:00:00Z"}, "APPROVAL_CONFLICT"),
                                 ({"status": "rejected", "requestHash": request["requestHash"]},
                                  "APPROVAL_REJECTED")):
            with self.subTest(status=record["status"]):
                approval.write_bytes(encode_json(record))
                code, _, err = self.approve_and_apply(prepared, stdin="Ada\n")
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(err)["error"]["code"], expected)
                self.assertEqual(decode_json(approval.read_bytes()), record)
                self.assertEqual(before, read_snapshot(self.store))
        approval.write_bytes(b"not json\n")
        code, _, err = self.approve_and_apply(prepared)
        self.assertEqual((code, json.loads(err)["error"]["code"]), (2, "INVALID_INPUT"))
        approval.unlink()
        # An approval of this request not typed at a terminal (--non-interactive, or no approvedVia) is not
        # reused: refused, kept as it is, and nothing is asked or applied.
        record = json.loads(self.execute("approve", prepared, "--by", "Ada", "--non-interactive", "--out",
                                         approval).stdout)
        bare = {key: value for key, value in record.items() if key != "approvedVia"}
        for found in (record, bare):
            with self.subTest(approvedVia=found.get("approvedVia")):
                approval.write_bytes(encode_json(found))
                code, out, err = self.approve_and_apply(prepared, stdin=f"yes {request['requestHash'][:8]}\n")
                self.assertEqual((code, out), (2, ""))
                error = json.loads(err[err.rindex('{"error"'):])["error"]
                self.assertEqual(error["code"], "APPROVAL_CONFLICT")
                self.assertIn("not typed at a terminal", error["message"])
                self.assertNotIn("Approve prepared request", err)
                self.assertEqual(decode_json(approval.read_bytes()), found)
                self.assertEqual(before, read_snapshot(self.store))
        # One a human typed (a rerun after a failed apply) is reused: the name is not asked, the summary and
        # `yes <hash8>` are; a wrong answer applies nothing.
        typed = {**record, "approvedBy": "Ada", "approvedVia": "interactive_tty"}
        approval.write_bytes(encode_json(typed))
        code, out, err = self.approve_and_apply(prepared, stdin="yes\n")
        self.assertEqual((code, out), (2, ""))
        self.assertEqual(json.loads(err[err.rindex('{"error"'):])["error"]["code"], "APPROVAL_NOT_CONFIRMED")
        self.assertEqual(before, read_snapshot(self.store))
        code, out, err = self.approve_and_apply(prepared, stdin=f"yes {request['requestHash'][:8]}\n")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Approver name", err)
        self.assertIn("Using the approval in", err)
        self.assertIn(f"Approve prepared request {request['requestHash'][:8]}", err)
        self.assertIn("operations (", err)
        self.assertEqual(decode_json(approval.read_bytes()), typed)
        applied = json.loads(out)
        trace = json.loads(self.execute("trace", applied["changeSetId"]).stdout)
        self.assertEqual(trace["changeSet"]["approval"]["approvedVia"], "interactive_tty")

    def test_apply_approve_is_refused_without_a_terminal_or_with_non_interactive(self):
        prepared = self.prepare()
        before = read_snapshot(self.store)
        approval = self.directory / "approval.json"
        result = self.execute("apply", prepared, "--approve", code=2)
        error = json.loads(result.stderr)["error"]
        self.assertEqual(error["code"], "NON_INTERACTIVE_APPROVAL")
        self.assertIn("human in their own terminal", error["message"])
        self.assertEqual(result.stdout, "")
        with patch.object(cli_apply, "interactive", return_value=True):
            code, out, err = self.main("apply", prepared, "--approve", "--non-interactive", "--project",
                                       self.directory, stdin="Ada\n")
        self.assertEqual((code, out, json.loads(err)["error"]["code"]), (2, "", "NON_INTERACTIVE_APPROVAL"))
        self.assertFalse(approval.exists())
        self.assertEqual(before, read_snapshot(self.store))
        self.assertNotIn("--non-interactive", self.execute("apply", "--help").stdout, "a hidden refusal, not an option")

    def test_apply_approve_applies_at_once_when_no_approval_is_required(self):
        self.init_unbound("--name", "CLI autonomous", "--mode", "autonomous")
        plan = self.directory / "plan.json"
        self.execute("compile", BOOTSTRAP, "--out", plan)
        prepared = self.directory / "prepared.json"
        self.execute("prepare", plan, "--out", prepared)
        self.assertFalse(decode_json(prepared.read_bytes())["approvalRequirement"]["required"])
        code, out, err = self.approve_and_apply(prepared, stdin="")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out)["status"], "applied")
        self.assertFalse((self.directory / "approval.json").exists())


class ExitStatusTests(unittest.TestCase):
    def test_apply_rollback_is_failure_but_successful_recovery_is_success(self):
        for command, result_status, expected in (
            ("apply", "rolled_back", 2), ("apply", "recovery_required", 2),
            ("apply", "conflicted", 2), ("recover", "rolled_back", 0),
            ("recover", "conflicted", 2), ("recover", "recovery_required", 2),
        ):
            function = "apply_changeset" if command == "apply" else "recover_transaction"
            with self.subTest(command=command, status=result_status):
                with patch.object(cli_apply, "find_project", return_value=Path("/test/.inspan")), \
                     patch.object(cli_apply, "load_object", return_value={}), \
                     patch.object(cli_apply, function, return_value={"status": result_status}), \
                     redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    self.assertEqual(cli.main([command, "fixture"]), expected)




class ArtifactCLITests(TemporaryProject):
    def setUp(self):
        super().setUp()
        self.init_unbound(self.directory, '--mode', 'autonomous')
        self.counter = 0
        nodes = [{'opId':'op_'+name, 'action':'create_node', 'tempId':'tmp:'+name,
                  'basis':'user_explicit','reason':'Synthetic fixture',
                  'node':{'layer':'L6','type':'feature_specification','title':name,'content':{'description':'Synthetic fixture'}}}
                 for name in ['owner','consumer']]
        artifact = {'opId':'op_file','action':'create_artifact','tempId':'tmp:source',
                    'basis':'user_explicit','reason':'Synthetic implementation binding',
                    'artifact':{'path':'app.py','bindings':[{'nodeId':'tmp:consumer','relation':'implements',
                                                           'status':'confirmed','reason':'Test fixture'}]}}
        edge = {'opId':'op_link','action':'link_nodes','from':'tmp:consumer','to':'tmp:owner',
                'basis':'user_explicit','reason':'Synthetic dependency','type':'depends_on'}
        self.created = self.commit([artifact, edge, *nodes])
        ids = self.created['compileInfo']['temporaryIds']
        self.artifact_id, self.owner, self.consumer = ids['tmp:source'], ids['tmp:owner'], ids['tmp:consumer']

    def commit(self, operations):
        self.counter += 1
        proposal = {'schemaVersion':'0.0.1','kind':'modeling_proposal','proposalId':f'prop_cli_artifact_{self.counter}',
                    'status':'ready','summary':'Synthetic CLI journey','operations':operations,'questions':[]}
        path = self.save(f'proposal-{self.counter}.json', proposal)
        compiled = json.loads(self.execute('compile', path).stdout)
        plan = self.save(f'plan-{self.counter}.json', compiled)
        prepared = json.loads(self.execute('prepare', plan).stdout)
        self.assertFalse(prepared['approvalRequirement']['required'])
        ready = self.save(f'prepared-{self.counter}.json', prepared)
        self.assertEqual(json.loads(self.execute('apply', ready).stdout)['status'], 'applied')
        return compiled

    def observation(self):
        return json.loads(self.execute('artifact-observation','record',self.artifact_id).stdout)['record']

    def test_reference_cli_combines_edge_view_and_artifact_slots_without_writes(self):
        created = self.commit([{
            'opId': 'op_view', 'action': 'create_view', 'tempId': 'tmp:overview',
            'basis': 'user_explicit', 'reason': 'Synthetic repeated reference',
            'view': {'title': 'Overview', 'sections': [
                {'title': 'First', 'nodeIds': [self.consumer]},
                {'title': 'Second', 'nodeIds': [self.consumer, self.owner]},
            ]},
        }])
        view_id = created['compileInfo']['temporaryIds']['tmp:overview']
        edge_id = next(op['targetId'] for op in self.created['changeSet']['operations'] if op['entity'] == 'edge')
        before = read_snapshot(self.store)
        result = json.loads(self.execute('references', self.consumer).stdout)
        self.assertEqual(result['nodeId'], self.consumer)
        self.assertEqual({(r['entity'], r['targetId'], r['path']) for r in result['references']}, {
            ('edge', edge_id, '/from'), ('artifact', self.artifact_id, '/bindings/0/nodeId'),
            ('view', view_id, '/sections/0/nodeIds/0'), ('view', view_id, '/sections/1/nodeIds/0'),
        })
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_reference_cli_uses_shared_cross_process_gate(self):
        before = read_snapshot(self.store)
        with project_lock(self.store):
            result = self.execute('--wait', '0', 'references', self.consumer, code=75)
            self.assertEqual(json.loads(result.stderr)['error']['code'], 'STORE_BUSY')
        self.assertEqual(read_snapshot(self.store), before)

    def test_split_merge_context_compile_apply_and_history_through_cli(self):
        self.commit([{'opId': 'op_responsibility', 'action': 'update_node', 'nodeId': self.consumer,
            'expectedRevision': 1, 'basis': 'user_explicit', 'reason': 'Prepare independent responsibility',
            'changes': [{'op': 'add', 'path': '/content/notifications', 'value': 'Send notification'}]}])
        before = read_snapshot(self.store)
        out = self.directory / 'restructure-context.json'
        context = json.loads(self.execute('restructure-context', self.consumer, '--out', out).stdout)
        self.assertEqual(decode_json(out.read_bytes()), context)
        self.assertEqual(read_snapshot(self.store), before)
        self.assertIn(self.owner, {r['nodeId'] for r in context['references']})
        edge_id = context['edges'][0]['edgeId']

        def operation(label, action, **fields):
            return {'opId': 'op_' + label, 'action': action, 'basis': 'user_explicit', 'reason': 'Synthetic decision', **fields}

        def decisions(baseline, old_id, new_id):
            return [{'before': [ref], 'after': [{**{k: v for k, v in ref.items() if k not in ('revision', 'hash')},
                'nodeId': new_id if ref['nodeId'] == old_id else ref['nodeId']}],
                'decision': 'move' if ref['nodeId'] == old_id else 'keep', 'reason': 'Explicit CLI fixture assignment'}
                for ref in baseline['references']]

        def execute_proposal(label, operations, structure):
            proposal = self.save(label + '-proposal.json', {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
                'proposalId': 'prop_cli_' + label, 'status': 'ready', 'summary': label, 'questions': [],
                'operations': operations, 'restructuring': structure})
            plan = json.loads(self.execute('compile', proposal).stdout)
            plan_path = self.save(label + '-plan.json', plan)
            request = json.loads(self.execute('prepare', plan_path).stdout)
            self.assertIn('destructive_change', request['approvalRequirement']['riskFlags'])
            ready = self.save(label + '-request.json', request)
            denied = self.execute('apply', ready, code=2)
            self.assertEqual(json.loads(denied.stderr)['error']['code'], 'APPROVAL_REQUIRED')
            approval = self.save(label + '-approval.json', {'status': 'approved', 'requestHash': request['requestHash'],
                'approvedBy': 'synthetic-cli-test-human', 'approvedAt': '2026-10-22T10:00:00Z'})
            self.execute('apply', ready, '--approval', approval)
            return plan

        split = {'schemaVersion': '0.0.1', 'kind': 'split', 'retainedNodeId': self.consumer,
            'sources': context['sources'], 'targetNodeIds': [self.consumer, 'tmp:notification'],
            'responsibilities': [
                {'before': [{'nodeId': self.consumer, 'path': '/content/description'}],
                 'after': [{'nodeId': self.consumer, 'path': '/content/description'}], 'reason': 'Continuing responsibility'},
                {'before': [{'nodeId': self.consumer, 'path': '/content/notifications'}],
                 'after': [{'nodeId': 'tmp:notification', 'path': '/content/notifications'}], 'reason': 'Separate notification'}],
            'references': decisions(context, self.consumer, 'tmp:notification'),
            'edges': [{**context['edges'][0], 'from': 'tmp:notification'}]}
        compiled = execute_proposal('split', [
            operation('retained', 'update_node', nodeId=self.consumer, expectedRevision=2,
                      changes=[{'op': 'remove', 'path': '/content/notifications'}]),
            operation('notification', 'create_node', tempId='tmp:notification', node={
                'layer': 'L6', 'type': 'feature_specification', 'title': 'Notifications',
                'content': {'notifications': 'Send notification'}}),
            operation('edge', 'update_edge', edgeId=edge_id, expectedRevision=1,
                      changes=[{'op': 'replace', 'path': '/from', 'value': 'tmp:notification'}]),
            operation('binding', 'update_artifact', artifactId=self.artifact_id, expectedRevision=1,
                      changes=[{'op': 'replace', 'path': '/bindings/0/nodeId', 'value': 'tmp:notification'}]),
        ], split)
        new_id = compiled['compileInfo']['temporaryIds']['tmp:notification']
        self.assertEqual(json.loads(self.execute('artifact', self.artifact_id).stdout)['bindings'][0]['nodeId'], new_id)
        context = json.loads(self.execute('restructure-context', self.consumer, new_id).stdout)
        merge = {'schemaVersion': '0.0.1', 'kind': 'merge', 'retainedNodeId': self.consumer,
            'sources': context['sources'], 'targetNodeIds': [self.consumer], 'responsibilities': [{
                'before': [{'nodeId': nid, 'path': '/content'} for nid in (self.consumer, new_id)],
                'after': [{'nodeId': self.consumer, 'path': '/content'}], 'reason': 'Review and reunite both responsibilities'}],
            'references': decisions(context, new_id, self.consumer),
            'edges': [{**context['edges'][0], 'from': self.consumer}]}
        merged = execute_proposal('merge', [
            operation('retained', 'update_node', nodeId=self.consumer, expectedRevision=3,
                      changes=[{'op': 'add', 'path': '/content/notifications', 'value': 'Send notification'}]),
            operation('retired', 'delete_node', nodeId=new_id, expectedRevision=1),
            operation('edge', 'update_edge', edgeId=edge_id, expectedRevision=2,
                      changes=[{'op': 'replace', 'path': '/from', 'value': self.consumer}]),
            operation('binding', 'update_artifact', artifactId=self.artifact_id, expectedRevision=2,
                      changes=[{'op': 'replace', 'path': '/bindings/0/nodeId', 'value': self.consumer}]),
        ], merge)
        trace = json.loads(self.execute('trace', merged['changeSet']['id']).stdout)
        self.assertEqual(trace['changeSet']['restructuring']['kind'], 'merge')
        self.assertEqual(json.loads(self.execute('trash').stdout)[0]['node']['id'], new_id)
        self.assertEqual(json.loads(self.execute('validate').stdout)['status'], 'passed')
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_restructure_context_validates_sources_output_location_and_lock(self):
        before = read_snapshot(self.store)
        for ids in ((self.consumer, self.consumer), ('n_missing',)):
            self.execute('restructure-context', *ids, code=2)
        self.execute('restructure-context', self.consumer, '--out', self.store / 'context.json', code=2)
        with project_lock(self.store):
            result = self.execute('--wait', '0', 'restructure-context', self.consumer, code=75)
            self.assertEqual(json.loads(result.stderr)['error']['code'], 'STORE_BUSY')
        self.assertEqual(read_snapshot(self.store), before)

    def test_node_trash_restore_and_permanent_flag_use_installed_core(self):
        created = self.commit([{'opId': 'op_isolated', 'action': 'create_node', 'tempId': 'tmp:isolated',
                                'basis': 'user_explicit', 'reason': 'Fixture',
                                'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'Temporary design',
                                         'content': {'description': 'CLI deletion fixture'}}}])
        node_id = created['compileInfo']['temporaryIds']['tmp:isolated']

        def apply_request(request, label):
            request_path = self.save(label + '-prepared.json', request)
            denied = self.execute('apply', request_path, code=2)
            self.assertEqual(json.loads(denied.stderr)['error']['code'], 'APPROVAL_REQUIRED')
            approval = self.save(label + '-approval.json', {
                'status': 'approved', 'requestHash': request['requestHash'],
                'approvedBy': 'synthetic-test-human', 'approvedAt': '2026-10-22T10:00:00Z'})
            result = json.loads(self.execute('apply', request_path, '--approval', approval).stdout)
            self.assertEqual(result['status'], 'applied')
            return result

        before = read_snapshot(self.store)
        deletion = json.loads(self.execute('delete', node_id).stdout)
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(deletion['kind'], 'prepared_apply')
        apply_request(deletion, 'delete')
        entry = json.loads(self.execute('trash').stdout)[0]
        self.assertEqual(entry['node']['id'], node_id)
        self.execute('get', node_id, code=2)
        restoration = json.loads(self.execute('restore', entry['id']).stdout)
        # Restoring from trash brings design back; it is not a destructive risk.
        self.assertEqual(restoration['approvalRequirement']['riskFlags'], [])
        restored = json.loads(self.execute('apply', self.save('restore-prepared.json', restoration)).stdout)
        self.assertEqual(restored['status'], 'applied')
        self.assertEqual(json.loads(self.execute('get', node_id).stdout)['revision'], 2)
        self.assertEqual(json.loads(self.execute('trash').stdout), [])
        permanent = json.loads(self.execute('delete', node_id, '--permanent').stdout)
        self.assertEqual(permanent['kind'], 'prepared_erasure')
        self.assertTrue(permanent['irreversible'])
        result = apply_request(permanent, 'permanent')
        self.assertEqual(json.loads(self.execute('erasure', result['erasureId']).stdout)['status'], 'applied')
        self.assertEqual(json.loads(self.execute('recover', result['erasureId']).stdout)['status'], 'applied')
        self.execute('get', node_id, code=2)
        self.assertEqual(json.loads(self.execute('validate').stdout)['status'], 'passed')
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_permanent_flag_preserves_additional_operation_policy_in_installed_cli(self):
        self.commit([{'opId': 'op_policy', 'action': 'update_config', 'expectedRevision': 1,
            'basis': 'user_explicit', 'reason': 'Synthetic explicit erasure requirement',
            'changes': [{'op': 'add', 'path': '/approval/requiresExplicitApprovalForOperations', 'value': ['node.erase']}]}])
        created = self.commit([{'opId': 'op_isolated', 'action': 'create_node', 'tempId': 'tmp:isolated',
            'basis': 'user_explicit', 'reason': 'Synthetic isolated design',
            'node': {'layer': 'L6', 'type': 'feature_specification', 'title': 'Temporary',
                     'content': {'description': 'Synthetic erasure fixture'}}}])
        node_id = created['compileInfo']['temporaryIds']['tmp:isolated']
        request = json.loads(self.execute('delete', node_id, '--permanent').stdout)
        self.assertEqual(request['approvalRequirement']['operationReview'], {
            'detected': ['node.erase'], 'matched': ['node.erase'], 'contextComplete': True})
        prepared = self.save('operation-erasure.json', request)
        denied = self.execute('apply', prepared, code=2)
        self.assertEqual(json.loads(denied.stderr)['error']['code'], 'APPROVAL_REQUIRED')
        approval = self.save('operation-erasure-approval.json', {
            'status': 'approved', 'requestHash': request['requestHash'],
            'approvedBy': 'synthetic-cli-test-human', 'approvedAt': '2026-10-22T10:00:00Z'})
        result = json.loads(self.execute('apply', prepared, '--approval', approval).stdout)
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(json.loads(self.execute('erasure', result['erasureId']).stdout)['status'], 'applied')
        self.assertEqual(json.loads(self.execute('validate').stdout)['status'], 'passed')

    def test_permanent_flag_never_silently_removes_remaining_references(self):
        before = read_snapshot(self.store)
        result = self.execute('delete', self.owner, '--permanent', code=2)
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'REFERENCES_REMAIN')
        self.execute('delete', self.owner, code=2)
        self.assertEqual(read_snapshot(self.store), before)
        self.assertFalse((self.store / 'erasures').exists())

    def test_registry_observation_history_and_record_again_use_installed_core(self):
        self.assertEqual(json.loads(self.execute('artifact', self.artifact_id).stdout)['path'], 'app.py')
        self.assertEqual(len(json.loads(self.execute('artifacts','--node',self.consumer,'--path','app.py').stdout)), 1)
        record = self.observation()
        again = json.loads(self.execute('artifact-observation','record',self.artifact_id).stdout)
        self.assertEqual((again['status'], again['record']['id']), ('current', record['id']))
        self.assertEqual(json.loads(self.execute('artifact-observation','show',self.artifact_id).stdout)['state'], 'current')
        self.source.write_bytes(b'new source\n')
        status = json.loads(self.execute('artifact-observation','show',self.artifact_id).stdout)
        self.assertEqual(status['state'], 'changed')
        self.assertEqual(status['latestRecord']['id'], record['id'])
        log = json.loads(self.execute('log','--entity','artifact','--target',self.artifact_id).stdout)
        self.assertEqual(len(log['items']), 1)
        diff = json.loads(self.execute('diff', self.created['changeSet']['id'],'--entity','artifact').stdout)
        self.assertEqual(diff['files'][0]['targetId'], self.artifact_id)
        self.execute('validate')

    def test_tracked_review_round_trip_detects_file_drift(self):
        change = self.commit([{'opId':'op_edit','action':'update_node','nodeId':self.owner,'expectedRevision':1,
                              'basis':'user_explicit','reason':'Synthetic design change',
                              'changes':[{'op':'add','path':'/content/addition','value':'New rule'}]}])['changeSet']['id']
        observation = self.observation()
        request = json.loads(self.execute('impact-review','prepare',change,self.consumer,'--track-artifacts').stdout)
        self.assertEqual([s['artifactId'] for s in request['artifactScope']], [self.artifact_id])
        request['artifactEvidence'] = [{'artifactId':self.artifact_id,'observationId':observation['id']}]
        request['assessment'] = {
            'actor':{'kind':'human','name':'synthetic-test-reviewer'}, 'disposition':'no_change',
            'reason':'Fixture only', 'evidence':[{'reference':'test:fixture','description':'Synthetic test evidence'}],
            'followUpChangeSetIds':[], 'validation':{
                'semantic':{'status':'unverified','evidence':[]},
                'implementation':{'status':'passed','evidence':[{'reference':'test:fixture','description':'Synthetic result'}]}}}
        self.execute('impact-review','record',self.save('review.json',request))
        self.source.write_bytes(b'changed after review\n')
        item = json.loads(self.execute('trace',change,'--reviews').stdout)['impactReviews']['items'][0]
        self.assertEqual(item['implementationFreshness'], 'stale')
        self.assertEqual(item['validation']['implementation'], 'unverified')

    def test_missing_source_returns_structured_error_without_false_observation(self):
        self.source.unlink()
        result = self.execute('artifact-observation','record',self.artifact_id,code=2)
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'FILE_MISSING')
        self.assertEqual(json.loads(self.execute('artifact-observation','show',self.artifact_id).stdout)['state'], 'missing')
        self.assertFalse((self.store / 'artifact-observations').exists())

    def test_observation_cli_uses_shared_cross_process_gate(self):
        with project_lock(self.store):
            for action in ('record', 'show'):
                result = self.execute('--wait','0','artifact-observation',action,self.artifact_id,code=75)
                self.assertEqual(json.loads(result.stderr)['error']['code'], 'STORE_BUSY')
        self.assertFalse((self.store / 'artifact-observations').exists())


if __name__ == "__main__":
    unittest.main()
