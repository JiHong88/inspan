"""Host-specific entry files share roles and preserve existing project rules."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
from unittest.mock import patch

from test_cli import TemporaryProject
from fs_support import symlink_or_skip
from inspan import __version__
from inspan.ai import agent_adapter
from inspan.ai.agent_adapter import ADAPTERS, AgentError, install_adapter, adapter_status, remove_adapter, upgrade_adapter
from inspan.core.model_store import StoreError, project_lock, read_snapshot
from inspan.core.project import init_project

NEW_ADAPTERS = ('claude', 'cursor', 'gemini', 'copilot')


class PortableAdapterTests(TemporaryProject):
    def setUp(self):
        super().setUp()
        init_project(self.directory)

    def test_each_host_installs_from_nested_cwd_and_repeats_without_model_changes(self):
        nested = self.directory / 'src'
        nested.mkdir()
        before = read_snapshot(self.store)
        for host in NEW_ADAPTERS:
            with self.subTest(host=host):
                self.execute('adapter', 'status', host, code=2)
                result = json.loads(self.execute('adapter', 'install', host, cwd=nested).stdout)
                path = Path(result['path'])
                self.assertEqual(path, self.directory / ADAPTERS[host])
                content, stamp = path.read_bytes(), path.stat().st_mtime_ns
                self.assertIn(b'inspan agent show modeling', content)
                self.assertIn(b'(`inspan change`); never rewrite it directly', content)  # the router block names the write path
                self.assertNotIn(str(self.store).encode(), content)
                again = json.loads(self.execute('adapter', 'install', host).stdout)
                self.assertFalse(again['changed'])
                self.assertEqual(path.read_bytes(), content)
                self.assertEqual(path.stat().st_mtime_ns, stamp)
                self.assertEqual(json.loads(self.execute('adapter', 'status', host).stdout)['status'], 'installed')
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_append_hosts_preserve_existing_rules_and_mode(self):
        for host in ('claude', 'gemini', 'copilot'):
            with self.subTest(host=host):
                path = self.directory / ADAPTERS[host]
                path.parent.mkdir(parents=True, exist_ok=True)
                original = '\ufeff# 팀 규칙\r\n원본 보존\r\n'.encode('utf-8')
                path.write_bytes(original)
                mode = path.stat().st_mode
                install_adapter(self.store, host)
                data = path.read_bytes()
                # A CRLF-only file receives the block with CRLF endings so no bare LF is mixed in.
                self.assertTrue(data.startswith(original + b'\r\n\r\n'))
                self.assertEqual(data.count(b'\n'), data.count(b'\r\n'))
                self.assertEqual(adapter_status(self.store, host)['status'], 'installed')
                self.assertEqual(path.stat().st_mode, mode)

    def test_cursor_frontmatter_is_first_and_foreign_file_is_never_wrapped(self):
        path = self.directory / ADAPTERS['cursor']
        install_adapter(self.store, 'cursor')
        self.assertTrue(path.read_bytes().startswith(b'---\ndescription:'))
        self.assertIn(b'\nalwaysApply: true\n---\n', path.read_bytes())
        for content in (b'', b'---\nalwaysApply: false\n---\nmy rule', path.read_bytes() + b'custom'):
            path.write_bytes(content)
            self.assertEqual(adapter_status(self.store, 'cursor')['status'], 'conflict')
            with self.assertRaises(StoreError):
                install_adapter(self.store, 'cursor')
            self.assertEqual(path.read_bytes(), content)

    def test_cursor_user_file_without_block_points_to_move_not_upgrade(self):
        path = self.directory / ADAPTERS['cursor']
        path.parent.mkdir(parents=True)
        for content in (b'---\nalwaysApply: true\n---\n\nMy team rule\n', b'My rule\r\nsecond line\r\n', b''):
            with self.subTest(content=content):
                path.write_bytes(content)
                failed = self.execute('adapter', 'install', 'cursor', code=2)
                error = json.loads(failed.stderr)['error']
                self.assertEqual(error['code'], 'STORE_ERROR')
                self.assertIn('no Inspan block', error['message'])
                self.assertIn('move or rename it', error['message'])
                self.assertIn('inspan adapter install cursor', error['message'])
                self.assertNotIn('adapter upgrade', error['message'])
                self.assertNotIn('malformed', error['message'])
                self.assertEqual(path.read_bytes(), content)

    def test_cursor_file_with_changed_block_keeps_the_upgrade_hint(self):
        path = self.directory / ADAPTERS['cursor']
        install_adapter(self.store, 'cursor')
        for content in (path.read_bytes() + b'custom', b'My rule\n\n' + path.read_bytes()):
            with self.subTest(content=content[:20]):
                path.write_bytes(content)
                failed = self.execute('adapter', 'install', 'cursor', code=2)
                error = json.loads(failed.stderr)['error']
                self.assertEqual(error['code'], 'STORE_ERROR')
                self.assertIn('Inspan block', error['message'])
                self.assertIn('`inspan adapter upgrade cursor`', error['message'])
                self.assertEqual(path.read_bytes(), content)

    def test_claude_imports_existing_agents_instead_of_hiding_rules(self):
        agents = self.directory / 'AGENTS.md'
        agents.write_bytes(b'# Team rules\nPreserve these instructions.\n')
        install_adapter(self.store, 'claude')
        self.assertIn(b'@AGENTS.md\n', (self.directory / 'CLAUDE.md').read_bytes())
        self.assertEqual(agents.read_bytes(), b'# Team rules\nPreserve these instructions.\n')
        self.assertFalse(install_adapter(self.store, 'claude')['changed'])

    def test_claude_detects_new_agents_file_after_install(self):
        agents = self.directory / 'AGENTS.md'
        install_adapter(self.store, 'claude')
        agents.write_bytes(b'new rules')
        status = adapter_status(self.store, 'claude')
        # The block still loads this version's rules: only its AGENTS.md import line is out of date.
        self.assertEqual((status['status'], status['block']['importOutdated']), ('installed', True))
        self.assertIn('`inspan adapter upgrade claude`', status['warnings'][-1])

    def test_modified_managed_blocks_conflict_for_every_host(self):
        for host in NEW_ADAPTERS:
            install_adapter(self.store, host)
            path = self.directory / ADAPTERS[host]
            modified = path.read_bytes().replace(b'design workflow', b'changed workflow')
            path.write_bytes(modified)
            with self.subTest(host=host), self.assertRaises(StoreError):
                install_adapter(self.store, host)
            self.assertEqual(path.read_bytes(), modified)

    def test_each_host_upgrades_in_place_and_removes_only_its_block(self):
        before = read_snapshot(self.store)
        for host in NEW_ADAPTERS:
            with self.subTest(host=host):
                path = self.directory / ADAPTERS[host]
                if host != 'cursor':
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b'# Team rules\nkeep\n')
                install_adapter(self.store, host)
                data = path.read_bytes()
                self.assertIn(f'<!-- inspan:{host}:start {__version__} -->'.encode(), data)
                status = adapter_status(self.store, host)
                self.assertEqual((status['block']['version'], status['block']['known']), (__version__, True))
                result = json.loads(self.execute('adapter', 'upgrade', host).stdout)
                self.assertFalse(result['changed'])
                self.assertEqual(path.read_bytes(), data)
                result = json.loads(self.execute('adapter', 'remove', host).stdout)
                self.assertEqual((result['status'], result['changed']), ('missing', True))
                if host == 'cursor':
                    # The rule file is Inspan's own; folders stay.
                    self.assertFalse(path.exists())
                    self.assertTrue(path.parent.is_dir())
                else:
                    self.assertEqual(path.read_bytes(), b'# Team rules\nkeep\n')
                self.assertFalse(json.loads(self.execute('adapter', 'remove', host).stdout)['changed'])
        self.assertEqual(read_snapshot(self.store), before)

    def test_an_older_block_of_each_host_is_upgraded(self):
        for host in NEW_ADAPTERS:
            with self.subTest(host=host):
                install_adapter(self.store, host)
                path = self.directory / ADAPTERS[host]
                current = path.read_bytes()
                old = current.replace(f'<!-- inspan:{host}:start {__version__} -->'.encode(),
                                      f'<!-- inspan:{host}:start 0.0.0 -->'.encode())
                path.write_bytes(old)
                result = upgrade_adapter(self.store, host)
                self.assertEqual((result['changed'], result['previous']['version'], result['status']), (True, '0.0.0', 'installed'))
                self.assertEqual(path.read_bytes(), current)

    def test_claude_upgrade_adds_the_import_once_agents_md_exists(self):
        install_adapter(self.store, 'claude')
        claude = self.directory / 'CLAUDE.md'
        self.assertNotIn(b'@AGENTS.md', claude.read_bytes())
        (self.directory / 'AGENTS.md').write_bytes(b'# Team rules\n')
        status = adapter_status(self.store, 'claude')
        self.assertEqual((status['status'], status['block']['known'], status['block']['importOutdated']),
                         ('installed', True, True), 'the import is not part of the hashed body')
        self.execute('adapter', 'status', 'claude')  # exit 0: the rules still load
        self.assertTrue(upgrade_adapter(self.store, 'claude')['changed'])
        self.assertIn(b'@AGENTS.md\n', claude.read_bytes())
        status = adapter_status(self.store, 'claude')
        self.assertEqual((status['status'], status['block']['form']), ('installed', 'import+body'))
        self.assertNotIn('importOutdated', status['block'])
        self.assertEqual((self.directory / 'AGENTS.md').read_bytes(), b'# Team rules\n')
        remove_adapter(self.store, 'claude')
        self.assertFalse(claude.exists())
        self.assertEqual((self.directory / 'AGENTS.md').read_bytes(), b'# Team rules\n')

    def test_claude_then_codex_stays_installed_and_upgrades_to_the_import_alone(self):
        install_adapter(self.store, 'claude')
        install_adapter(self.store, 'codex')
        claude = self.directory / 'CLAUDE.md'
        status = json.loads(self.execute('adapter', 'status', 'claude').stdout)  # exit 0, not a conflict
        self.assertEqual((status['status'], status['block']['form'], status['block']['importOutdated']),
                         ('installed', 'body', True))
        self.assertIn('AGENTS.md now holds the Inspan block', status['warnings'][-1])
        written = claude.read_bytes()
        self.assertFalse(install_adapter(self.store, 'claude')['changed'], 'install names the cause and writes nothing')
        self.assertEqual(claude.read_bytes(), written)
        self.assertTrue(upgrade_adapter(self.store, 'claude')['changed'])
        self.assertEqual(claude.read_bytes(), f'<!-- inspan:claude:start {__version__} -->\n@AGENTS.md\n<!-- inspan:claude:end -->\n'.encode(),
                         'Claude Code reads the rules once, through AGENTS.md')
        status = adapter_status(self.store, 'claude')
        self.assertEqual((status['status'], status['block']['form'], status['block']['hash']), ('installed', 'import', None))
        # The codex block goes: the import alone would load no rules, and the refusal says so.
        remove_adapter(self.store, 'codex')
        (self.directory / 'AGENTS.md').write_bytes(b'# Team rules\n')
        status = adapter_status(self.store, 'claude')
        self.assertEqual(status['status'], 'conflict')
        self.assertIn('loads no Inspan rules', status['reason'])
        with self.assertRaisesRegex(StoreError, 'no longer holds the Inspan block'):
            install_adapter(self.store, 'claude')
        self.assertTrue(upgrade_adapter(self.store, 'claude')['changed'])
        self.assertEqual(adapter_status(self.store, 'claude')['block']['form'], 'import+body')
        remove_adapter(self.store, 'claude')
        self.assertFalse(claude.exists())

    def test_codex_then_claude_writes_the_import_alone(self):
        install_adapter(self.store, 'codex')
        result = install_adapter(self.store, 'claude')
        self.assertTrue(result['changed'])
        self.assertEqual((self.directory / 'CLAUDE.md').read_bytes(),
                         f'<!-- inspan:claude:start {__version__} -->\n@AGENTS.md\n<!-- inspan:claude:end -->\n'.encode())
        self.assertEqual(json.loads(self.execute('adapter', 'status', 'claude').stdout)['status'], 'installed')
        self.assertFalse(install_adapter(self.store, 'claude')['changed'])
        self.assertFalse(upgrade_adapter(self.store, 'claude')['changed'])
        # The rules loaded twice (an import and the body) are still installed, with the cause and the fix.
        claude = self.directory / 'CLAUDE.md'
        body = agent_adapter.block_body()
        claude.write_bytes(f'<!-- inspan:claude:start {__version__} -->\n@AGENTS.md\n\n'.encode() + body + b'\n<!-- inspan:claude:end -->\n')
        status = adapter_status(self.store, 'claude')
        self.assertEqual((status['status'], status['block']['importOutdated']), ('installed', True))
        self.assertIn('loads the rules twice', status['warnings'][-1])
        self.assertTrue(upgrade_adapter(self.store, 'claude')['changed'])
        self.assertEqual(adapter_status(self.store, 'claude')['block']['form'], 'import')

    def test_install_refusal_names_why_the_block_conflicts(self):
        install_adapter(self.store, 'claude')
        claude = self.directory / 'CLAUDE.md'
        original = claude.read_bytes()
        claude.write_bytes(original.replace(b'design workflow', b'changed workflow'))
        with self.assertRaisesRegex(StoreError, r'the Inspan block was edited \(or written by another build\); run `inspan adapter upgrade claude` to see the diff, then delete the block'):
            install_adapter(self.store, 'claude')
        claude.write_bytes(original.replace(f'start {__version__}'.encode(), b'start 0.0.0'))
        with self.assertRaisesRegex(StoreError, 'written by inspan 0.0.0; run `inspan adapter upgrade claude`'):
            install_adapter(self.store, 'claude')
        claude.write_bytes(original + original)
        with self.assertRaisesRegex(StoreError, 'malformed'):
            install_adapter(self.store, 'claude')

    def test_edited_blocks_of_every_host_are_refused_with_a_diff(self):
        for host in NEW_ADAPTERS:
            with self.subTest(host=host):
                install_adapter(self.store, host)
                path = self.directory / ADAPTERS[host]
                edits = [path.read_bytes().replace(b'design workflow', b'changed workflow')]
                if host == 'cursor':
                    edits.append(path.read_bytes() + b'my own rule\n')
                for content in edits:
                    path.write_bytes(content)
                    for action in (upgrade_adapter, remove_adapter):
                        with self.assertRaises(AgentError) as caught:
                            action(self.store, host)
                        self.assertEqual(caught.exception.code, 'ADAPTER_BLOCK_MODIFIED')
                        self.assertTrue(caught.exception.diff.startswith(f'--- {ADAPTERS[host]} (installed block)\n'))
                        self.assertEqual(path.read_bytes(), content)
                path.unlink()

    def test_nested_symlink_parents_never_write_outside_project(self):
        outside = self.directory / 'outside'
        outside.mkdir()
        for host, parent_name in (('cursor', '.cursor'), ('copilot', '.github')):
            parent = self.directory / parent_name
            symlink_or_skip(self, parent, outside, target_is_directory=True)
            try:
                with self.assertRaises(StoreError):
                    install_adapter(self.store, host)
                self.assertEqual(list(outside.iterdir()), [])
            finally:
                parent.unlink()

    def test_each_host_writes_through_a_leaf_symlink(self):
        for host in sorted(set(NEW_ADAPTERS) - {'cursor'}):  # Inspan owns the whole Cursor file: nothing to link
            path = self.directory / ADAPTERS[host]
            path.parent.mkdir(parents=True, exist_ok=True)
            target = self.directory / f'{host}-rules.md'
            target.write_bytes(b'# rules\n')
            symlink_or_skip(self, path, target)
            with self.subTest(host=host):
                install_adapter(self.store, host)
                self.assertTrue(path.is_symlink())
                self.assertIn(f'<!-- inspan:{host}:start'.encode(), target.read_bytes())
            path.unlink()
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_all_hosts_use_core_lock(self):
        with project_lock(self.store):
            for host in NEW_ADAPTERS:
                result = self.execute('adapter', 'install', host, code=75)
                self.assertEqual(json.loads(result.stderr)['error']['code'], 'STORE_BUSY')

    def test_publication_failure_preserves_prior_file_and_cleanup(self):
        for host in NEW_ADAPTERS:
            path = self.directory / ADAPTERS[host]
            path.parent.mkdir(parents=True, exist_ok=True)
            before = None if host == 'cursor' else b'User rules'
            if before:
                path.write_bytes(before)
            with patch.object(agent_adapter.os, 'replace', side_effect=OSError('disk failure')):
                with self.assertRaises(OSError):
                    install_adapter(self.store, host)
            self.assertEqual(path.read_bytes() if path.exists() else None, before)
            self.assertFalse(list(path.parent.glob(f'.inspan-{host}-*.tmp')))

    def test_directory_sync_failure_is_retryable_for_nested_host(self):
        path = self.directory / ADAPTERS['copilot']
        path.parent.mkdir()
        with patch.object(agent_adapter, 'sync_directory', side_effect=OSError('sync failure')):
            with self.assertRaises(OSError):
                install_adapter(self.store, 'copilot')
        self.assertEqual(adapter_status(self.store, 'copilot')['status'], 'installed')
        self.assertFalse(install_adapter(self.store, 'copilot')['changed'])

    def test_invalid_host_and_malformed_parent_fail_without_model_change(self):
        with self.assertRaises(ValueError):
            install_adapter(self.store, 'unknown')
        (self.directory / '.github').write_bytes(b'user file')
        with self.assertRaises(StoreError):
            install_adapter(self.store, 'copilot')
        self.assertEqual((self.directory / '.github').read_bytes(), b'user file')
