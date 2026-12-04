"""Initialize and connect host instructions in one command, including recoverable partial setup."""

import _paths  # noqa: F401
import json
import shlex
import unittest
from unittest.mock import patch

from fs_support import symlink_or_skip
from test_cli import TemporaryProject
from inspan.ai import agent_adapter
from inspan.core.project import init_project


class InitAdapterCLITests(TemporaryProject):
    def test_no_adapter_preserves_existing_init_and_instruction_files(self):
        originals = {'AGENTS.md': b'# Other agent rules\n', 'CLAUDE.md': b'# Other Claude rules\n'}
        for name, text in originals.items():
            (self.directory / name).write_bytes(text)
        result = json.loads(self.execute('init').stdout)
        self.assertEqual(result['status'], 'initialized')
        self.assertNotIn('adapters', result)
        self.assertNotIn('next', result)
        for name, text in originals.items():
            self.assertEqual((self.directory / name).read_bytes(), text)

    def test_codex_connects_and_preserves_the_source_and_existing_rules(self):
        original = '\ufeff# 사용자 지침\r\nUse the existing conventions.\r\n'.encode()
        agents = self.directory / 'AGENTS.md'
        agents.write_bytes(original)
        result = json.loads(self.execute('init', '--adapter', 'codex').stdout)
        self.assertEqual([(item['adapter'], item['status'], item['changed']) for item in result['adapters']],
                         [('codex', 'installed', True)])
        self.assertTrue(agents.read_bytes().startswith(original + b'\r\n\r\n'))
        self.assertEqual(agents.read_bytes().count(b'<!-- inspan:codex:start'), 1)
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')
        self.assertFalse((self.directory / 'CLAUDE.md').exists())
        self.assertFalse((self.directory / '.claude').exists())
        self.assertEqual(json.loads(self.execute('adapter', 'status', 'codex').stdout)['status'], 'installed')
        config = json.loads((self.store / 'config.json').read_bytes())
        self.assertEqual(config['schemaVersion'], '0.0.1')
        self.assertEqual(config['ai']['adapter'], 'auto')

    def test_claude_alone_installs_body_without_creating_agents_or_hooks(self):
        settings = self.directory / '.claude' / 'settings.json'
        settings.parent.mkdir()
        original = b'{"permissions": {"allow": ["Read"]}}\n'
        settings.write_bytes(original)
        result = json.loads(self.execute('init', '--adapter', 'claude').stdout)
        self.assertEqual([item['adapter'] for item in result['adapters']], ['claude'])
        self.assertIn(agent_adapter.block_body(), (self.directory / 'CLAUDE.md').read_bytes())
        self.assertFalse((self.directory / 'AGENTS.md').exists())
        self.assertEqual(settings.read_bytes(), original)
        status = json.loads(self.execute('adapter', 'status', 'claude').stdout)
        self.assertEqual(status['block']['form'], 'body')
        self.assertEqual(status['hook']['status'], 'missing')

    def test_claude_alone_preserves_and_imports_existing_agents(self):
        agents = self.directory / 'AGENTS.md'
        original = b'# Existing project conventions\n'
        agents.write_bytes(original)
        self.execute('init', '--adapter', 'claude')
        self.assertEqual(agents.read_bytes(), original)
        status = json.loads(self.execute('adapter', 'status', 'claude').stdout)
        self.assertEqual(status['block']['form'], 'import+body')

    def test_both_share_one_body_and_keep_user_text_in_both_files(self):
        originals = {'AGENTS.md': b'# Agent rules\r\n', 'CLAUDE.md': b'# Claude rules\n'}
        for name, data in originals.items():
            (self.directory / name).write_bytes(data)
        result = json.loads(self.execute('init', '--adapter', 'both').stdout)
        self.assertEqual([item['adapter'] for item in result['adapters']], ['codex', 'claude'])
        for name, data in originals.items():
            self.assertTrue((self.directory / name).read_bytes().startswith(data))
        agents = (self.directory / 'AGENTS.md').read_bytes().replace(b'\r\n', b'\n')
        claude = (self.directory / 'CLAUDE.md').read_bytes()
        self.assertEqual(agents.count(agent_adapter.block_body()), 1)
        self.assertNotIn(agent_adapter.block_body(), claude)
        self.assertEqual(claude.count(b'@AGENTS.md'), 1)
        self.assertEqual(json.loads(self.execute('adapter', 'status', 'claude').stdout)['block']['form'], 'import')
        self.assertFalse((self.directory / '.claude').exists())

    def test_both_converts_a_known_existing_claude_body_to_the_shared_import(self):
        claude = self.directory / 'CLAUDE.md'
        before, after = b'# User prefix\n\n', b'\n# User suffix\n'
        claude.write_bytes(before + agent_adapter._block(self.directory, 'claude')[2] + after)
        self.execute('init', '--adapter', 'both')
        data = claude.read_bytes()
        self.assertTrue(data.startswith(before))
        self.assertTrue(data.endswith(after))
        self.assertNotIn(agent_adapter.block_body(), data)
        self.assertEqual(data.count(b'@AGENTS.md'), 1)
        status = json.loads(self.execute('adapter', 'status', 'claude').stdout)
        self.assertEqual(status['block']['form'], 'import')
        self.assertNotIn('importOutdated', status['block'])

    def test_both_keeps_a_shared_claude_agents_symlink(self):
        agents = self.directory / 'AGENTS.md'
        original = b'# Shared conventions\n'
        agents.write_bytes(original)
        claude = self.directory / 'CLAUDE.md'
        symlink_or_skip(self, claude, 'AGENTS.md')
        result = json.loads(self.execute('init', '--adapter', 'both').stdout)
        self.assertTrue(claude.is_symlink())
        self.assertTrue(agents.read_bytes().startswith(original))
        self.assertEqual(agents.read_bytes().count(agent_adapter.block_body()), 1)
        self.assertNotIn(b'@AGENTS.md', agents.read_bytes())
        self.assertEqual([item['status'] for item in result['adapters']], ['installed', 'installed'])
        self.assertFalse(result['adapters'][1]['changed'])

    def test_other_supported_adapters_use_the_existing_installers(self):
        for host in ('cursor', 'gemini', 'copilot'):
            with self.subTest(host=host):
                app = self.directory / host
                app.mkdir()
                result = json.loads(self.execute('init', app, '--adapter', host).stdout)
                self.assertEqual(result['adapters'][0]['adapter'], host)
                self.assertTrue((app / agent_adapter.ADAPTERS[host]).is_file())
                self.execute('adapter', 'status', host, '--project', app)

    def test_shared_file_with_a_claude_managed_body_is_refused_without_duplication(self):
        agents = self.directory / 'AGENTS.md'
        original = b'# User rules\n' + agent_adapter._block(self.directory, 'claude')[2] + b'\n'
        agents.write_bytes(original)
        claude = self.directory / 'CLAUDE.md'
        symlink_or_skip(self, claude, 'AGENTS.md')
        settings = self.directory / '.claude' / 'settings.json'
        settings.parent.mkdir()
        hooks = b'{"hooks": {"SessionStart": []}}\n'
        settings.write_bytes(hooks)
        failed = self.execute('init', '--adapter', 'both', code=2)
        error = json.loads(failed.stderr)['error']
        self.assertEqual(error['code'], 'INIT_ADAPTER_FAILED')
        self.assertEqual(error['failedAdapter'], 'codex')
        self.assertEqual(error['initialized']['adapters'], [])
        self.assertIn('would duplicate the rules', error['cause']['message'])
        self.assertEqual(agents.read_bytes(), original)
        self.assertTrue(claude.is_symlink())
        self.assertEqual(settings.read_bytes(), hooks)
        self.assertTrue((self.store / 'config.json').exists())

    def test_shared_file_with_a_codex_managed_body_is_already_connected(self):
        agents = self.directory / 'AGENTS.md'
        original = b'# User rules\n' + agent_adapter._block(self.directory, 'codex')[2] + b'\n'
        agents.write_bytes(original)
        symlink_or_skip(self, self.directory / 'CLAUDE.md', 'AGENTS.md')
        result = json.loads(self.execute('init', '--adapter', 'both').stdout)
        self.assertEqual(agents.read_bytes(), original)
        self.assertEqual([item['changed'] for item in result['adapters']], [False, False])

    def test_first_failure_keeps_the_store_and_reports_all_remaining_steps(self):
        override = self.directory / 'AGENTS.override.md'
        override.write_bytes(b'# Higher-priority instructions\n')
        failed = self.execute('init', '--adapter', 'both', code=2)
        self.assertEqual(failed.stdout, '')
        error = json.loads(failed.stderr)['error']
        self.assertEqual((error['code'], error['failedAdapter']), ('INIT_ADAPTER_FAILED', 'codex'))
        self.assertEqual(error['initialized']['status'], 'initialized')
        self.assertEqual(error['initialized']['adapters'], [])
        self.assertTrue((self.store / 'config.json').exists())
        self.assertFalse((self.directory / 'AGENTS.md').exists())
        self.assertFalse((self.directory / 'CLAUDE.md').exists())
        self.assertEqual([command[3] for command in error['nextArgv']], ['codex', 'claude'])
        self.assertIn('Do not rerun init', error['message'])
        override.unlink()
        for command in error['nextArgv']:
            self.execute(*command[1:])
        self.execute('adapter', 'status', 'codex')
        self.execute('adapter', 'status', 'claude')

    def test_second_failure_preserves_codex_and_recovers_using_printed_command(self):
        app = self.directory / 'app with spaces'
        app.mkdir()
        claude = app / 'CLAUDE.md'
        original = b'# User text\n<!-- inspan:claude:start broken -->\n'
        claude.write_bytes(original)
        failed = self.execute('init', app, '--adapter', 'both', '--preset', 'lite', code=2)
        error = json.loads(failed.stderr)['error']
        self.assertEqual(error['failedAdapter'], 'claude')
        self.assertEqual([item['adapter'] for item in error['initialized']['adapters']], ['codex'])
        self.assertEqual(claude.read_bytes(), original)
        self.assertEqual(error['cause']['code'], 'STORE_ERROR')
        self.assertEqual(error['nextArgv'], [['inspan', 'adapter', 'install', 'claude', '--project', str(app)]])
        self.assertEqual(shlex.split(error['next'][0]), error['nextArgv'][0])
        before = (app / 'AGENTS.md').read_bytes()
        config_before = (app / '.inspan' / 'config.json').read_bytes()
        claude.write_bytes(b'# User text\n')
        self.execute(*error['nextArgv'][0][1:])
        self.assertEqual((app / 'AGENTS.md').read_bytes(), before)
        self.assertEqual((app / '.inspan' / 'config.json').read_bytes(), config_before)
        status = json.loads(self.execute('adapter', 'status', 'claude', '--project', app).stdout)
        self.assertEqual(status['block']['form'], 'import')

    def test_invalid_selection_creates_no_store_or_instructions(self):
        for selection in ('unknown', ''):
            with self.subTest(selection=selection):
                self.execute('init', '--adapter', selection, code=64)
                self.assertFalse(self.store.exists())
                self.assertFalse((self.directory / 'AGENTS.md').exists())
                self.assertFalse((self.directory / 'CLAUDE.md').exists())

    def test_existing_store_is_not_reinitialized_or_connected(self):
        self.execute('init')
        before = (self.store / 'config.json').read_bytes()
        failed = self.execute('init', '--adapter', 'both', code=2)
        self.assertEqual(json.loads(failed.stderr)['error']['code'], 'STORE_ERROR')
        self.assertEqual((self.store / 'config.json').read_bytes(), before)
        self.assertFalse((self.directory / 'AGENTS.md').exists())
        self.assertFalse((self.directory / 'CLAUDE.md').exists())

    def test_managed_init_keeps_preset_but_replaces_unconnected_host_advice(self):
        result = json.loads(self.execute('init', '--preset', 'lite', '--adapter', 'codex').stdout)
        self.assertEqual(result['preset'], 'lite')
        self.assertTrue(result['config']['implementation']['managed'])
        self.assertFalse(any(step.startswith('Connect the host AI:') for step in result['next']))
        self.assertIn('Start or reload', result['next'][0])
        self.assertTrue(any('Every code file' in step for step in result['next']))

    def test_loop_still_requires_the_persons_terminal_before_any_initialization(self):
        failed = self.execute('init', '--preset', 'loop', '--adapter', 'both', code=2)
        error = json.loads(failed.stderr)['error']
        self.assertEqual(error['code'], 'NON_INTERACTIVE_APPROVAL')
        self.assertIn('--adapter both', error['message'])
        self.assertFalse(self.store.exists())
        self.assertFalse((self.directory / 'AGENTS.md').exists())


class InitAdapterAPITests(TemporaryProject):
    def test_missing_selection_returns_the_original_result_without_installing(self):
        initialized = init_project(self.directory)
        with patch.object(agent_adapter, 'install_adapter') as installer:
            self.assertIs(agent_adapter.install_init_adapters(initialized), initialized)
        installer.assert_not_called()

    def test_invalid_api_selection_is_rejected_before_any_adapter_mutation(self):
        initialized = init_project(self.directory)
        for selection in ('unknown', '', 'BOTH'):
            with self.subTest(selection=selection), patch.object(agent_adapter, 'install_adapter') as installer:
                with self.assertRaises(ValueError):
                    agent_adapter.install_init_adapters(initialized, selection)
                installer.assert_not_called()
                self.assertNotIn('adapters', initialized)

    def test_io_failure_reports_completed_work_and_leaves_the_input_result_unchanged(self):
        initialized = init_project(self.directory)
        installer = agent_adapter.install_adapter

        def fail_claude(project, host):
            if host == 'claude':
                raise OSError('synthetic write failure')
            return installer(project, host)

        with patch.object(agent_adapter, 'install_adapter', side_effect=fail_claude):
            with self.assertRaises(agent_adapter.AgentError) as raised:
                agent_adapter.install_init_adapters(initialized, 'both')
        error = raised.exception.as_dict()
        self.assertEqual(error['code'], 'INIT_ADAPTER_FAILED')
        self.assertEqual(error['cause']['code'], 'STORE_ERROR')
        self.assertEqual([item['adapter'] for item in error['initialized']['adapters']], ['codex'])
        self.assertNotIn('adapters', initialized)
        self.assertTrue((self.directory / 'AGENTS.md').exists())

    def test_failed_claude_deduplication_reports_an_upgrade_that_can_complete(self):
        initialized = init_project(self.directory)
        agent_adapter.install_adapter(self.store, 'claude')
        before = (self.directory / 'CLAUDE.md').read_bytes()
        with patch.object(agent_adapter, 'upgrade_adapter', side_effect=OSError('synthetic upgrade failure')):
            with self.assertRaises(agent_adapter.AgentError) as raised:
                agent_adapter.install_init_adapters(initialized, 'both')
        error = raised.exception.as_dict()
        self.assertEqual(error['failedAdapter'], 'claude')
        self.assertEqual(error['nextArgv'],
                         [['inspan', 'adapter', 'upgrade', 'claude', '--project', str(self.directory)]])
        self.assertEqual((self.directory / 'CLAUDE.md').read_bytes(), before)
        agent_adapter.upgrade_adapter(self.store, 'claude')
        self.assertEqual(agent_adapter.adapter_status(self.store, 'claude')['block']['form'], 'import')


if __name__ == '__main__':
    unittest.main()
