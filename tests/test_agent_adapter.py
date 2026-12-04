"""Adapter installation safety and portable instruction access, without an LLM."""

import _paths  # noqa: F401  (puts src/ first on sys.path)
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch

from test_cli import TemporaryProject
from fs_support import symlink_or_skip
from inspan import __version__
from inspan.ai import agent_adapter
from inspan.core.model_store import StoreError, project_lock
from inspan.core.project import init_project


class AgentCLITests(TemporaryProject):
    def test_show_without_a_project_and_all_installed_resource_paths(self):
        for role in ("common", "interview", "modeling", "change-planning", "implementation", "scanner"):
            with self.subTest(role=role):
                data = json.loads(self.execute("agent", "show", role).stdout)
                names = [Path(item["path"]).stem for item in data["instructions"]]
                self.assertEqual(names, ["common"] if role == "common" else ["common", role])
                for item in data["instructions"]:
                    self.assertTrue(Path(item["path"]).is_absolute())
                    self.assertEqual(Path(item["path"]).read_text(encoding="utf-8"), item["content"])
                resources = data["resources"]
                self.assertTrue((Path(resources["schemas"]) / "proposal.schema.json").is_file())
                self.assertTrue((Path(resources["docs"]) / "apply-engine.md").is_file())
                self.assertTrue((Path(resources["docs"]) / "implementation-workflow.md").is_file())
        self.assertFalse(self.store.exists())
        self.assertFalse((self.directory / "AGENTS.md").exists())

    def test_fresh_install_idempotence_and_model_preservation(self):
        init_project(self.directory)
        before = {p.relative_to(self.store): p.read_bytes() for p in self.store.rglob("*") if p.is_file()}
        self.assertEqual(json.loads(self.execute("adapter", "status", "codex", code=2).stdout)["status"], "missing")
        result = json.loads(self.execute("adapter", "install", "codex").stdout)
        path = Path(result["path"])
        self.assertEqual(path, self.directory / "AGENTS.md")
        self.assertTrue(result["changed"])
        content, info = path.read_bytes(), path.stat()
        again = json.loads(self.execute("adapter", "install", "codex", "--project", self.store).stdout)
        self.assertFalse(again["changed"])
        self.assertEqual(path.read_bytes(), content)
        self.assertEqual(path.stat().st_mtime_ns, info.st_mtime_ns)
        self.assertEqual(content.count(agent_adapter.START), 1)
        self.assertEqual(json.loads(self.execute("adapter", "status", "codex").stdout)["status"], "installed")
        self.assertEqual(before, {p.relative_to(self.store): p.read_bytes() for p in self.store.rglob("*") if p.is_file()})
        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")
        self.assertFalse((self.directory / ".git").exists())
        self.assertFalse((self.store / "agents").exists())

    def test_preserve_existing_rules_bytes_and_permissions(self):
        init_project(self.directory)
        path = self.directory / "AGENTS.md"
        original = "\ufeff# 사용자 규칙\r\n원본 유지\r\n".encode("utf-8")
        path.write_bytes(original)
        mode = stat.S_IMODE(path.stat().st_mode)
        self.execute("adapter", "install", "codex")
        self.assertTrue(path.read_bytes().startswith(original + b"\r\n\r\n"))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)

    def test_crlf_file_receives_a_crlf_block_and_still_counts_as_installed(self):
        init_project(self.directory)
        path = self.directory / "AGENTS.md"
        original = "# 사용자 규칙\r\n원본 유지\r\n".encode("utf-8")
        path.write_bytes(original)
        result = json.loads(self.execute("adapter", "install", "codex").stdout)
        self.assertTrue(result["changed"])
        data = path.read_bytes()
        self.assertTrue(data.startswith(original + b"\r\n\r\n" + agent_adapter.START + b"\r\n"))
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"), "no bare LF may be mixed into a CRLF file")
        self.assertEqual(data.replace(b"\r\n", b"\n"),
                         original.replace(b"\r\n", b"\n") + b"\n\n" + agent_adapter._block(self.directory, "codex")[2] + b"\n")
        self.assertEqual(json.loads(self.execute("adapter", "status", "codex").stdout)["status"], "installed")
        self.assertFalse(json.loads(self.execute("adapter", "install", "codex").stdout)["changed"])
        self.assertEqual(path.read_bytes(), data)
        # A mixed-ending file keeps the bundled LF block unchanged.
        mixed = self.directory / "mixed" / "AGENTS.md"
        mixed.parent.mkdir()
        init_project(mixed.parent)
        mixed.write_bytes(b"# rules\r\nkeep\n")
        self.execute("adapter", "install", "codex", "--project", mixed.parent)
        self.assertTrue(mixed.read_bytes().startswith(b"# rules\r\nkeep\n\n\n" + agent_adapter.START + b"\n"))

    def test_nested_working_directory_uses_application_root(self):
        init_project(self.directory)
        nested = self.directory / "src"
        nested.mkdir()
        result = json.loads(self.execute("adapter", "install", "codex", cwd=nested).stdout)
        self.assertEqual(result["applicationRoot"], str(self.directory))
        self.assertFalse((nested / "AGENTS.md").exists())

    def test_explicit_project_option_and_missing_project(self):
        self.execute("adapter", "install", "codex", code=2)
        self.assertFalse(self.store.exists())
        init_project(self.directory)
        self.execute("--project", self.directory, "adapter", "install", "codex")
        self.execute("adapter", "status", "codex", "--project", self.directory / "missing", code=2)

    def test_unsupported_commands_and_project_specific_show_are_rejected(self):
        self.execute("agent", "show", "unknown", code=64)
        self.execute("adapter", "install", "unknown", code=64)
        self.execute("--project", self.directory, "agent", "show", "modeling", code=2)

    def test_changed_block_reports_conflict_and_is_preserved(self):
        init_project(self.directory)
        self.execute("adapter", "install", "codex")
        path = self.directory / "AGENTS.md"
        content = path.read_bytes().replace(b"design workflow", b"custom workflow")
        path.write_bytes(content)
        status = json.loads(self.execute("adapter", "status", "codex", code=2).stdout)
        self.assertEqual(status["status"], "conflict")
        self.execute("adapter", "install", "codex", code=2)
        self.assertEqual(path.read_bytes(), content)

    def test_override_shadowing_and_empty_override(self):
        init_project(self.directory)
        override = self.directory / "AGENTS.override.md"
        override.write_text("# Existing override\n", encoding="utf-8")
        self.assertEqual(json.loads(self.execute("adapter", "status", "codex", code=2).stdout)["status"], "shadowed")
        self.execute("adapter", "install", "codex", code=2)
        self.assertFalse((self.directory / "AGENTS.md").exists())
        self.assertEqual(override.read_text(), "# Existing override\n")
        override.write_bytes(b"")
        self.execute("adapter", "install", "codex")
        self.assertEqual(override.read_bytes(), b"")

    def test_install_observes_shared_core_lock(self):
        init_project(self.directory)
        with project_lock(self.store):
            result = self.execute("adapter", "install", "codex", code=75)
        self.assertEqual(json.loads(result.stderr)["error"]["code"], "STORE_BUSY")
        self.assertFalse((self.directory / "AGENTS.md").exists())


class AdapterFailureTests(TemporaryProject):
    def setUp(self):
        super().setUp()
        init_project(self.directory)
        self.path = self.directory / "AGENTS.md"

    def test_file_write_failure_preserves_absent_or_existing_instructions(self):
        for original in (None, b"# Original instructions\n"):
            with self.subTest(original=original):
                if original is not None:
                    self.path.write_bytes(original)
                with patch.object(agent_adapter.os, "fsync", side_effect=OSError("write failure")):
                    with self.assertRaises(OSError):
                        agent_adapter.install_adapter(self.store)
                self.assertEqual(self.path.read_bytes() if self.path.exists() else None, original)
                self.assertEqual(list(self.directory.glob(".inspan-codex-*.tmp")), [])

    def test_publish_failure_preserves_existing_file(self):
        self.path.write_bytes(b"original")
        with patch.object(agent_adapter.os, "replace", side_effect=OSError("publish failure")):
            with self.assertRaises(OSError):
                agent_adapter.install_adapter(self.store)
        self.assertEqual(self.path.read_bytes(), b"original")
        self.assertEqual(list(self.directory.glob(".inspan-codex-*.tmp")), [])

    def test_directory_sync_failure_leaves_complete_retriable_installation(self):
        with patch.object(agent_adapter, "sync_directory", side_effect=OSError("directory sync failure")):
            with self.assertRaises(OSError):
                agent_adapter.install_adapter(self.store)
        self.assertEqual(agent_adapter.adapter_status(self.store)["status"], "installed")
        self.assertFalse(agent_adapter.install_adapter(self.store)["changed"])

    def test_malformed_and_duplicate_markers_are_not_replaced(self):
        for content in (agent_adapter.START, agent_adapter.END,
                        agent_adapter.START + agent_adapter.END,
                        agent_adapter.START * 2 + agent_adapter.END):
            with self.subTest(content=content):
                self.path.write_bytes(content)
                with self.assertRaisesRegex(StoreError, "malformed"):
                    agent_adapter.install_adapter(self.store)
                self.assertEqual(self.path.read_bytes(), content)

    def test_directories_and_dangling_links_are_not_touched(self):
        for name in ("AGENTS.md", "AGENTS.override.md"):
            target = self.directory / name
            for kind in ("dangling", "directory"):
                if (name, kind) == ("AGENTS.override.md", "dangling"):
                    continue  # a dangling override shadows nothing
                with self.subTest(name=name, kind=kind):
                    if kind == "directory":
                        target.mkdir()
                    else:
                        symlink_or_skip(self, target, self.directory / "missing")
                    try:
                        with self.assertRaises(StoreError):
                            agent_adapter.install_adapter(self.store)
                        self.assertEqual(self.source.read_bytes(), b"# unrelated application source\n")
                    finally:
                        target.rmdir() if kind == "directory" else target.unlink()

    def test_linked_instruction_file_is_written_through_the_link(self):
        real = self.directory / "RULES.md"
        real.write_bytes(b"# rules\n")
        symlink_or_skip(self, self.path, real)
        result = agent_adapter.install_adapter(self.store)
        self.assertTrue(result["changed"])
        self.assertTrue(self.path.is_symlink())
        self.assertIn(agent_adapter.START, real.read_bytes())
        self.assertEqual(agent_adapter.adapter_status(self.store)["status"], "installed")
        os.link(real, self.directory / "HARD.md")  # a hardlinked file is an ordinary file
        self.assertFalse(agent_adapter.upgrade_adapter(self.store)["changed"])

    def test_claude_md_linked_to_agents_md_uses_its_codex_block(self):
        agent_adapter.install_adapter(self.store)
        claude = self.directory / "CLAUDE.md"
        symlink_or_skip(self, claude, self.path)
        before = self.path.read_bytes()
        result = agent_adapter.install_adapter(self.store, "claude")
        self.assertEqual((result["status"], result["changed"]), ("installed", False))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertTrue(claude.is_symlink())

    def test_oversized_or_non_utf8_instructions_are_preserved(self):
        for data in (b"a" * agent_adapter.DEFAULT_GUIDANCE_LIMIT, b"\xff"):
            with self.subTest(size=len(data)):
                self.path.write_bytes(data)
                with self.assertRaises(ValueError):
                    agent_adapter.install_adapter(self.store)
                self.assertEqual(self.path.read_bytes(), data)


class AgentSectionTests(TemporaryProject):
    """`agent show --brief/--toc/--section`: the default load, the section table and chosen sections."""

    def listing(self):
        return sorted(p.relative_to(self.directory) for p in self.directory.rglob("*"))

    def test_brief_is_the_common_brief_then_the_role_brief(self):
        before = self.listing()
        for role in ("interview", "modeling", "change-planning", "implementation", "scanner", "common"):
            with self.subTest(role=role):
                data = json.loads(self.execute("agent", "show", role, "--brief", "--format", "json").stdout)
                names = [Path(item["path"]).name for item in data["instructions"]]
                self.assertEqual(names, ["common.brief.md"] if role == "common" else ["common.brief.md", f"{role}.brief.md"])
                self.assertEqual((data["brief"], data["fullInstructions"], data["tableOfContents"]),
                                 (True, f"inspan agent show {role}", f"inspan agent show {role} --toc"))
        self.assertEqual(self.listing(), before, "agent show writes nothing")

    def test_missing_brief_is_refused_with_the_full_command(self):
        agents = Path(json.loads(self.execute("agent", "show", "common").stdout)["resources"]["agents"])
        original = agent_adapter.resource_directory
        for missing, role in (("scanner.brief.md", "scanner"), ("common.brief.md", "modeling")):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as folder:
                copy = Path(folder) / "agents"
                shutil.copytree(agents, copy)
                (copy / missing).unlink()
                with patch.object(agent_adapter, "resource_directory",
                                  side_effect=lambda kind: copy if kind == "agents" else original(kind)):
                    with self.assertRaises(agent_adapter.AgentError) as caught:
                        agent_adapter.show_agent(role, brief=True)
                    # The full text and the sections still work without the brief.
                    self.assertTrue(agent_adapter.show_agent(role)["instructions"])
                self.assertEqual(caught.exception.code, "AGENT_BRIEF_MISSING")
                self.assertIn(missing, str(caught.exception))
                self.assertIn(f"inspan agent show {role}`", str(caught.exception))

    def test_toc_lists_common_then_role_sections_with_titles_and_bytes(self):
        data = json.loads(self.execute("agent", "show", "modeling", "--toc", "--format", "json").stdout)
        expected = agent_adapter.instruction_sections("common") + agent_adapter.instruction_sections("modeling")
        self.assertEqual(data["sections"], [{k: s[k] for k in ("id", "title", "source", "bytes")} for s in expected])
        self.assertEqual(set(data), {"role", "sections", "sectionCommand", "briefCommand"})
        self.assertEqual(data["sectionCommand"], "inspan agent show modeling --section <id>[,<id>...]")
        self.assertEqual(data["briefCommand"], "inspan agent show modeling --brief")
        ids = [s["id"] for s in data["sections"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("repair", ids)
        self.assertIn("node-updates", ids)
        self.assertNotIn("code-evidence", ids, "another role's sections are not listed")
        for section in expected:
            self.assertEqual(section["bytes"], len(section["content"].encode("utf-8")))
        text = self.execute("agent", "show", "modeling", "--toc").stdout
        self.assertTrue(text.startswith("# Sections: modeling\n"))
        self.assertIn("| id | title | file | bytes |\n", text)
        for section in data["sections"]:
            self.assertIn(f"| `{section['id']}` | ", text)
        # Only the common rules for `common`.
        common = json.loads(self.execute("agent", "show", "common", "--toc", "--format", "json").stdout)
        self.assertEqual({s["source"] for s in common["sections"]}, {"common"})

    def test_section_prints_only_the_requested_sections_in_request_order(self):
        by_id = {s["id"]: s for s in agent_adapter.instruction_sections("common") + agent_adapter.instruction_sections("scanner")}
        text = self.execute("agent", "show", "scanner", "--section", "code-evidence,repair").stdout
        self.assertEqual(text, by_id["code-evidence"]["content"] + "\n" + by_id["repair"]["content"])
        self.assertTrue(text.startswith("<!-- section: code-evidence -->\n### "))
        # Repeated flags append; a repeated id is printed once.
        again = self.execute("agent", "show", "scanner", "--section", "code-evidence", "--section", "repair,code-evidence").stdout
        self.assertEqual(again, text)
        data = json.loads(self.execute("agent", "show", "scanner", "--section", "repair", "--format", "json").stdout)
        # `path` names the bundled file of whichever install answered (the checkout here, site-packages
        # under check_distribution), so compare it by its place in the bundle.
        expected = dict(by_id["repair"])
        for entry in (expected, data["sections"][0]):
            entry["path"] = Path(entry["path"]).parent.name + "/" + Path(entry["path"]).name
        self.assertEqual(data, {"role": "scanner", "sections": [expected]})
        self.assertEqual(set(data["sections"][0]), {"id", "title", "source", "path", "bytes", "content"})

    def test_unknown_section_is_refused_with_the_valid_ids(self):
        valid = [s["id"] for s in agent_adapter.instruction_sections("common") + agent_adapter.instruction_sections("modeling")]
        result = self.execute("agent", "show", "modeling", "--section", "edges,code-evidence,nope", code=2)
        self.assertEqual(result.stdout, "")
        error = json.loads(result.stderr)["error"]
        self.assertEqual(error["code"], "AGENT_SECTION_UNKNOWN")
        self.assertEqual(error["unknownIds"], ["code-evidence", "nope"])
        self.assertEqual(error["validIds"], valid)
        self.assertIn("valid ids: " + ", ".join(valid), error["message"])
        self.assertNotIn("nope", error.get("mentionedIn", {}))
        # An unknown id the instructions name as a word points at the sections that cover it.
        error = json.loads(self.execute("agent", "show", "common", "--section", "rollback", code=2).stderr)["error"]
        self.assertIn("conflicts", error["mentionedIn"]["rollback"])
        self.assertIn("rollback is covered in: ", error["message"])
        error = json.loads(self.execute("agent", "show", "modeling", "--section", ",", code=2).stderr)["error"]
        self.assertIn("at least one section id", error["message"])

    def test_brief_toc_and_section_are_alternatives(self):
        for extra in (("--brief", "--toc"), ("--toc", "--section", "edges"), ("--brief", "--section", "edges")):
            with self.subTest(extra=extra):
                self.assertIn("not allowed with argument", self.execute("agent", "show", "modeling", *extra, code=64).stderr)
        with self.assertRaisesRegex(ValueError, "alternatives"):
            agent_adapter.show_agent("modeling", brief=True, toc=True)


class AdapterUpgradeRemoveTests(TemporaryProject):
    """`adapter upgrade` replaces only a block with this version's body; `adapter remove` takes out only Inspan's bytes."""

    def setUp(self):
        super().setUp()
        init_project(self.directory)
        self.path = self.directory / "AGENTS.md"

    def block(self):
        return agent_adapter._block(self.directory, "codex")[2]

    def old_block(self, version="0.0.1"):
        """This version's block body under an earlier version's marker."""
        return f"<!-- inspan:codex:start {version} -->".encode() + b"\n" + agent_adapter.block_body() + b"\n" + agent_adapter.END

    def test_block_names_its_version_and_its_body_hash(self):
        self.assertEqual(agent_adapter.BLOCK_VERSION, __version__)
        self.assertEqual(agent_adapter.START, f"<!-- inspan:codex:start {__version__} -->".encode())
        self.execute("adapter", "install", "codex")
        lines = self.path.read_bytes().split(b"\n")
        self.assertEqual(lines[0], agent_adapter.START)
        # The hash is recomputable from the file: sha256 of the lines between the two markers.
        inner = b"\n".join(lines[1:lines.index(agent_adapter.END)])
        expected = "sha256:" + hashlib.sha256(inner).hexdigest()
        status = json.loads(self.execute("adapter", "status", "codex").stdout)
        self.assertEqual(status["block"], {"version": __version__, "hash": expected, "known": True})
        self.assertNotIn("block", json.loads(self.execute("adapter", "status", "gemini", code=2).stdout))

    def test_template_renders_a_new_package_version_without_changing_the_body(self):
        body = agent_adapter.block_body()
        version = "9.8.7"
        start = f"<!-- inspan:codex:start {version} -->".encode()
        with patch.object(agent_adapter, "BLOCK_VERSION", version), patch.object(agent_adapter, "START", start):
            for adapter in agent_adapter.ADAPTERS:
                with self.subTest(adapter=adapter):
                    _, _, block = agent_adapter._block(self.directory, adapter)
                    self.assertIn(f"<!-- inspan:{adapter}:start {version} -->".encode(), block)
                    self.assertIn(body, block)
                    self.assertNotIn(b"inspan:template:", block)

    def test_an_edited_previous_release_block_is_never_overwritten(self):
        content = self.old_block().replace(b"design workflow", b"custom workflow") + b"\n"
        self.path.write_bytes(content)
        for action in (agent_adapter.upgrade_adapter, agent_adapter.remove_adapter):
            with self.subTest(action=action.__name__), self.assertRaises(agent_adapter.AgentError) as caught:
                action(self.store)
            self.assertEqual(caught.exception.code, "ADAPTER_BLOCK_MODIFIED")
            self.assertEqual(caught.exception.details["version"], "0.0.1")
            self.assertEqual(self.path.read_bytes(), content)

    def test_upgrade_of_the_current_block_changes_nothing(self):
        self.execute("adapter", "install", "codex")
        data, stamp = self.path.read_bytes(), self.path.stat().st_mtime_ns
        result = json.loads(self.execute("adapter", "upgrade", "codex").stdout)
        self.assertEqual((result["status"], result["changed"]), ("installed", False))
        self.assertEqual(result["previous"], {"version": __version__, "hash": result["block"]["hash"]})
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), (data, stamp))

    def test_upgrade_replaces_a_block_an_earlier_version_wrote_and_keeps_user_text(self):
        old = self.old_block()
        digest = agent_adapter.block_hash(agent_adapter.block_body())
        for newline in (b"\n", b"\r\n"):
            with self.subTest(newline=newline):
                before, after = "# 팀 규칙\nkeep\n\n".encode(), b"\nafter the block\n"
                self.path.write_bytes((before + old + after).replace(b"\n", newline))
                mode = stat.S_IMODE(self.path.stat().st_mode)
                self.assertEqual(agent_adapter.adapter_status(self.store)["status"], "conflict")
                result = agent_adapter.upgrade_adapter(self.store)
                self.assertTrue(result["changed"])
                self.assertEqual(result["previous"], {"version": "0.0.1", "hash": digest})
                self.assertEqual((result["status"], result["block"]["version"]), ("installed", __version__))
                self.assertEqual(self.path.read_bytes(), (before + self.block() + after).replace(b"\n", newline))
                self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), mode)
                self.assertEqual(list(self.directory.glob(".inspan-codex-*.tmp")), [])

    def test_every_adapter_upgrades_and_removes_an_earlier_marker_with_this_body(self):
        digest = agent_adapter.block_hash(agent_adapter.block_body())
        for adapter in agent_adapter.ADAPTERS:
            with self.subTest(adapter=adapter):
                path = self.directory / agent_adapter.ADAPTERS[adapter]
                agent_adapter.install_adapter(self.store, adapter)
                path.write_bytes(path.read_bytes().replace(f"<!-- inspan:{adapter}:start {__version__} -->".encode(),
                                                           f"<!-- inspan:{adapter}:start 0.0.0 -->".encode()))
                status = agent_adapter.adapter_status(self.store, adapter)
                form = {"form": "body"} if adapter == "claude" else {}  # Claude's form: no AGENTS.md, so no import
                self.assertEqual((status["status"], status["block"]), ("conflict", {"version": "0.0.0", "hash": digest, "known": True, **form}))
                result = agent_adapter.upgrade_adapter(self.store, adapter)
                self.assertEqual((result["changed"], result["previous"]), (True, {"version": "0.0.0", "hash": digest}))
                self.assertEqual(result["status"], "installed")
                again = agent_adapter.upgrade_adapter(self.store, adapter)
                self.assertEqual((again["changed"], again["status"]), (False, "installed"))
                removed = agent_adapter.remove_adapter(self.store, adapter)
                self.assertEqual((removed["changed"], removed["status"]), (True, "missing"))
                self.assertFalse(path.exists())

    def test_an_earlier_builds_body_under_this_version_is_known_and_upgrades(self):
        # The block body changed within 0.0.1 (the model as the harness, all-task routes): installs of the earlier
        # body are Inspan's own text, so status names `adapter upgrade` and upgrade replaces them.
        self.assertIn("sha256:61550c622d5b300504be35f1721edb173f5000a4bf4f88ada2625ddbf5696c67",
                      agent_adapter.EARLIER_BODY_HASHES)
        earlier = b"## Inspan design workflow\n\nan earlier build's rules"
        digest = agent_adapter.block_hash(earlier)
        self.path.write_bytes(b"# Team\n\n" + agent_adapter.START + b"\n" + earlier + b"\n" + agent_adapter.END + b"\n")
        with patch.object(agent_adapter, "EARLIER_BODY_HASHES", frozenset({digest})):
            status = agent_adapter.adapter_status(self.store)
            self.assertEqual((status["status"], status["block"]), ("conflict", {"version": __version__, "hash": digest, "known": True}))
            self.assertIn(f"an earlier build of inspan {__version__}", status["reason"])
            result = agent_adapter.upgrade_adapter(self.store)
        self.assertEqual((result["changed"], result["status"]), (True, "installed"))
        self.assertEqual(self.path.read_bytes(), b"# Team\n\n" + self.block() + b"\n")

    def test_edited_block_prints_a_diff_exits_2_and_writes_nothing(self):
        self.path.write_bytes(b"# Team\nkeep\n")
        self.execute("adapter", "install", "codex")
        content = self.path.read_bytes().replace(b"design workflow", b"custom workflow")
        self.path.write_bytes(content)
        stamp = self.path.stat().st_mtime_ns
        for action in ("upgrade", "remove"):
            with self.subTest(action=action):
                result = self.execute("adapter", action, "codex", code=2)
                self.assertTrue(result.stdout.startswith(
                    f"--- AGENTS.md (installed block)\n+++ AGENTS.md (inspan {__version__} block)\n@@ "), result.stdout)
                self.assertIn("\n-## Inspan custom workflow\n+## Inspan design workflow\n", result.stdout)
                self.assertNotIn("# Team", result.stdout, "the diff covers the block, not user text")
                error = json.loads(result.stderr)["error"]
                self.assertEqual(error["code"], "ADAPTER_BLOCK_MODIFIED")
                self.assertEqual((error["path"], error["version"]), (str(self.path), __version__))
                self.assertTrue(error["hash"].startswith("sha256:"))
                self.assertIn("nothing was written", error["message"])
                self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), (content, stamp))

    def test_unversioned_marker_is_not_a_known_block(self):
        unversioned = self.block().replace(agent_adapter.START, b"<!-- inspan:codex:start -->")
        self.path.write_bytes(unversioned + b"\n")
        result = self.execute("adapter", "upgrade", "codex", code=2)
        self.assertEqual(json.loads(result.stderr)["error"]["version"], None)
        self.assertIn(f"-<!-- inspan:codex:start -->\n+<!-- inspan:codex:start {__version__} -->\n", result.stdout)
        self.assertEqual(self.path.read_bytes(), unversioned + b"\n")

    def test_upgrade_needs_an_installed_block_and_refuses_malformed_markers(self):
        error = json.loads(self.execute("adapter", "upgrade", "codex", code=2).stderr)["error"]
        self.assertEqual(error["code"], "ADAPTER_NOT_INSTALLED")
        self.assertIn("inspan adapter install codex", error["message"])
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b"# Team\n")
        self.assertEqual(json.loads(self.execute("adapter", "upgrade", "codex", code=2).stderr)["error"]["code"],
                         "ADAPTER_NOT_INSTALLED")
        for content in (agent_adapter.START + b"\n", self.block() + b"\n" + self.block() + b"\n",
                        agent_adapter.END + b"\n" + agent_adapter.START + b"\n"):
            with self.subTest(content=content[:40]):
                self.path.write_bytes(content)
                for action in ("upgrade", "remove"):
                    error = json.loads(self.execute("adapter", action, "codex", code=2).stderr)["error"]
                    self.assertEqual(error["code"], "ADAPTER_BLOCK_MALFORMED")
                    self.assertEqual(self.path.read_bytes(), content)

    def test_remove_restores_user_text_and_is_idempotent(self):
        for original in (b"# Team\nkeep\n", "\ufeff# 팀\r\n유지\r\n".encode()):
            with self.subTest(original=original):
                self.path.write_bytes(original)
                self.execute("adapter", "install", "codex")
                result = json.loads(self.execute("adapter", "remove", "codex").stdout)
                self.assertEqual((result["status"], result["changed"]), ("missing", True))
                self.assertNotIn("block", result)
                self.assertEqual(self.path.read_bytes(), original)
                stamp = self.path.stat().st_mtime_ns
                again = json.loads(self.execute("adapter", "remove", "codex").stdout)
                self.assertFalse(again["changed"])
                self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), (original, stamp))
        # Text the user added after the block stays too.
        self.path.write_bytes(b"# Team\n")
        self.execute("adapter", "install", "codex")
        self.path.write_bytes(self.path.read_bytes() + b"later rule\n")
        self.execute("adapter", "remove", "codex")
        self.assertEqual(self.path.read_bytes(), b"# Team\nlater rule\n")

    def test_remove_deletes_a_file_only_the_block_made_and_never_creates_one(self):
        result = json.loads(self.execute("adapter", "remove", "codex").stdout)
        self.assertEqual((result["status"], result["changed"]), ("missing", False))
        self.assertFalse(self.path.exists())
        self.execute("adapter", "install", "codex")
        self.assertTrue(json.loads(self.execute("adapter", "remove", "codex").stdout)["changed"])
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.directory.glob(".inspan-codex-*.tmp")), [])
        self.assertTrue(self.store.is_dir(), "the model is not touched")

    def test_upgrade_and_remove_observe_the_core_lock_and_publication_failures(self):
        self.execute("adapter", "install", "codex")
        data = self.path.read_bytes()
        with project_lock(self.store):
            for action in ("upgrade", "remove"):
                self.assertEqual(json.loads(self.execute("adapter", action, "codex", code=75).stderr)["error"]["code"],
                                 "STORE_BUSY")
        with patch.object(agent_adapter.Path, "unlink", side_effect=OSError("delete failure")):
            with self.assertRaises(OSError):
                agent_adapter.remove_adapter(self.store)
        self.assertEqual(self.path.read_bytes(), data)
        old = self.old_block()
        self.path.write_bytes(old + b"\n")
        with patch.object(agent_adapter.os, "replace", side_effect=OSError("publish failure")):
            with self.assertRaises(OSError):
                agent_adapter.upgrade_adapter(self.store)
        self.assertEqual(self.path.read_bytes(), old + b"\n")
        self.assertEqual(list(self.directory.glob(".inspan-codex-*.tmp")), [])

    def test_upgrade_and_remove_take_no_hook_flag(self):
        for action in ("upgrade", "remove"):
            self.assertIn("unrecognized arguments: --hook",
                          self.execute("adapter", action, "claude", "--hook", code=64).stderr)


if __name__ == "__main__":
    unittest.main()
