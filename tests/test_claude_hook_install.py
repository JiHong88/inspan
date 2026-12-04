"""Opt-in Claude Code hook install: merge into .claude/settings.json, keep everything else, never overwrite a change."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
import re
import shlex
import subprocess
import unittest

from test_cli import CLI, TemporaryProject
from fs_support import symlink_or_skip
from unittest.mock import patch

from inspan.ai import agent_adapter
from inspan.ai.agent_adapter import (EARLIER_HOOK_MATCHERS, HOOK_COMMAND, HOOK_MATCHER, PERMISSION_DENY, hook_entries,
                                     hook_entry, hook_status, install_adapter)
from inspan.core.model_store import project_lock
from inspan.core.project import init_project

EXISTING = {
    'permissions': {'allow': ['Bash(npm test)'], 'deny': []},
    'hooks': {
        'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'echo pre'}]}],
        'PostToolUse': [{'matcher': 'Write', 'hooks': [{'type': 'command', 'command': 'prettier --write'}]}],
    },
    'env': {'NAME': '값'},
}
# What install adds next to the hooks: Edit rules hold when `inspan` is missing from PATH.
DENY = {'deny': list(PERMISSION_DENY)}


class HookInstallTests(TemporaryProject):
    def setUp(self):
        super().setUp()
        init_project(self.directory)
        self.settings = self.directory / '.claude' / 'settings.json'

    def install(self, code=0):
        return self.execute('adapter', 'install', 'claude', '--hook', code=code)

    def write_settings(self, value, indent=2):
        self.settings.parent.mkdir(exist_ok=True)
        data = value if isinstance(value, (bytes, str)) else json.dumps(value, indent=indent, ensure_ascii=False) + '\n'
        self.settings.write_bytes(data.encode() if isinstance(data, str) else data)
        return self.settings.read_bytes()

    def test_fresh_install_creates_one_group_and_is_idempotent(self):
        result = json.loads(self.install().stdout)
        self.assertTrue(result['changed'])
        self.assertEqual((result['hook']['status'], result['hook']['changed']), ('installed', True))
        self.assertEqual(json.loads(self.settings.read_text()), {'hooks': hook_entries(), 'permissions': DENY})
        self.assertEqual(list(hook_entries()), ['PostToolUse', 'SessionStart', 'UserPromptSubmit', 'PreToolUse'])
        self.assertEqual(hook_entries()['UserPromptSubmit'], [{'hooks': [
            {'type': 'command', 'command': 'inspan hook claude-prompt 2>/dev/null || true', 'timeout': 10}]}])
        self.assertEqual(hook_entries()['PreToolUse'], [{'matcher': 'Bash|Edit|Write|MultiEdit|NotebookEdit', 'hooks': [
            {'type': 'command', 'command': 'inspan hook claude-pre-tool 2>/dev/null || true', 'timeout': 10}]}])
        self.assertEqual(PERMISSION_DENY, ('Edit(**/.inspan/model/**)', 'Edit(**/.inspan/changes/**)',
                                           'Edit(**/.inspan/transactions/**)', 'Edit(**/.inspan/config.json)',
                                           'Edit(**/*.approval.json)'))
        self.assertFalse(any('inputs' in rule or rule == 'Edit(**/.inspan/**)' for rule in PERMISSION_DENY),
                         'a deny rule cannot be lifted: the person\'s source folder .inspan/inputs/ stays writable')
        self.assertTrue((self.directory / 'CLAUDE.md').exists(), 'the instruction block is installed too')
        data, mtime = self.settings.read_bytes(), self.settings.stat().st_mtime_ns
        again = json.loads(self.install().stdout)
        self.assertEqual((again['changed'], again['hook']['changed']), (False, False))
        self.assertEqual((self.settings.read_bytes(), self.settings.stat().st_mtime_ns), (data, mtime))
        self.assertEqual(list(self.settings.parent.glob('.inspan-*.tmp')), [])

    def test_merge_keeps_other_keys_order_and_hooks(self):
        self.write_settings(EXISTING)
        result = json.loads(self.install().stdout)['hook']
        merged = json.loads(self.settings.read_text(encoding='utf-8'))
        self.assertEqual(list(merged), ['permissions', 'hooks', 'env'])
        self.assertEqual(merged['permissions'], {'allow': ['Bash(npm test)'], 'deny': list(PERMISSION_DENY)})
        self.assertEqual(merged['env'], {'NAME': '값'})
        self.assertEqual(merged['hooks']['PreToolUse'], [*EXISTING['hooks']['PreToolUse'], hook_entry('PreToolUse')])
        self.assertEqual(merged['hooks']['PostToolUse'], [*EXISTING['hooks']['PostToolUse'], hook_entry()])
        self.assertEqual(merged['hooks']['SessionStart'], [hook_entry('SessionStart')])
        self.assertNotIn('Formatting of the existing settings was normalized; every value and key order is kept.', result['warnings'])
        self.assertIn('"NAME": "값"', self.settings.read_text(encoding='utf-8'), 'non-ASCII text is kept as is')

    def test_hooks_key_is_added_when_absent_and_indent_and_crlf_follow_the_file(self):
        self.write_settings(json.dumps({'model': 'opus'}, indent=4).replace('\n', '\r\n') + '\r\n')
        self.install()
        data = self.settings.read_bytes()
        self.assertEqual(data.count(b'\n'), data.count(b'\r\n'))
        self.assertIn(b'\r\n    "model": "opus"', data)
        self.assertEqual(list(json.loads(data)), ['model', 'hooks', 'permissions'])

    def test_compact_formatting_is_normalized_with_a_warning(self):
        self.write_settings('{"model": "opus", "permissions": {"allow": ["a", "b"]}}\n')
        warnings = json.loads(self.install().stdout)['hook']['warnings']
        self.assertTrue(any('normalized' in w for w in warnings))
        self.assertEqual(json.loads(self.settings.read_text())['permissions'], {'allow': ['a', 'b'], **DENY})

    def test_modified_or_duplicated_entry_is_a_conflict_and_nothing_is_written(self):
        modified = [
            {'matcher': HOOK_MATCHER, 'hooks': [{'type': 'command', 'command': HOOK_COMMAND, 'timeout': 30}]},
            {'matcher': 'Edit', 'hooks': [{'type': 'command', 'command': HOOK_COMMAND, 'timeout': 10}]},
            {'matcher': HOOK_MATCHER, 'hooks': [{'type': 'command', 'command': '/opt/bin/inspan hook claude-post-edit'}]},
        ]
        for group in modified + [[hook_entry(), hook_entry()]]:
            with self.subTest(group=group):
                groups = group if isinstance(group, list) else [group]
                original = self.write_settings({'hooks': {'PostToolUse': groups}})
                (self.directory / 'CLAUDE.md').unlink(missing_ok=True)
                error = json.loads(self.install(code=2).stderr)['error']
                self.assertEqual(error['code'], 'STORE_ERROR')
                self.assertIn('Claude hook conflict', error['message'])
                self.assertEqual(self.settings.read_bytes(), original)
                self.assertFalse((self.directory / 'CLAUDE.md').exists(), 'a hook conflict stops before any write')
                self.assertEqual(hook_status(self.store)['status'], 'conflict')

    def test_quoted_managed_command_is_recognized(self):
        quoted = {'matcher': HOOK_MATCHER, 'hooks': [{'type': 'command', 'command': '"inspan" hook claude-post-edit'}]}
        original = self.write_settings({'hooks': {'PostToolUse': [quoted]}})
        self.assertEqual(hook_status(self.store)['status'], 'conflict', 'not missing: no second entry is added')
        self.install(code=2)
        self.assertEqual(self.settings.read_bytes(), original)

    def test_values_that_cannot_be_rewritten_as_json_stop_before_claude_md(self):
        for value in ('{"x": 1e999}', '{"x": NaN}', '{"x": -Infinity}', '{"x": "\\ud800"}'):
            with self.subTest(value=value):
                original = self.write_settings(value)
                (self.directory / 'CLAUDE.md').unlink(missing_ok=True)
                self.assertIn('Claude hook conflict', json.loads(self.install(code=2).stderr)['error']['message'])
                self.assertEqual(self.settings.read_bytes(), original)
                self.assertFalse((self.directory / 'CLAUDE.md').exists())
                self.assertEqual(hook_status(self.store)['status'], 'conflict')

    @unittest.skipIf(os.name == 'nt', 'POSIX shell fallback')
    def test_installed_command_exits_zero_silently_without_inspan_on_path(self):
        for path in ('/nonexistent', None):
            with self.subTest(path=path):
                bin_dir = self.directory / 'oldbin'
                if path is None:
                    # An inspan that predates the hook command: argparse exits 2 with a usage error.
                    bin_dir.mkdir(exist_ok=True)
                    old = bin_dir / 'inspan'
                    old.write_text('#!/bin/sh\necho "usage: inspan: invalid choice" >&2\nexit 2\n')
                    old.chmod(0o755)
                    path = str(bin_dir)
                result = subprocess.run(['/bin/sh', '-c', HOOK_COMMAND], input=b'{}', capture_output=True,
                                        env={'PATH': path + ':/usr/bin:/bin'}, timeout=30)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'', b''))

    def test_an_install_with_the_edit_hook_alone_is_partial_and_install_adds_the_context_hooks(self):
        # An install before the SessionStart and UserPromptSubmit hooks: status names the install command; install
        # keeps the edit group where it is and adds the two others.
        self.write_settings({'env': {'A': '1'}, 'hooks': {'PostToolUse': [hook_entry()]}})
        status = hook_status(self.store)
        self.assertEqual(status['status'], 'partial')
        self.assertIn('SessionStart, UserPromptSubmit, PreToolUse', status['reason'])
        self.assertIn('inspan adapter install claude --hook', status['reason'])
        self.execute('adapter', 'status', 'claude', '--hook', code=2)
        result = json.loads(self.install().stdout)['hook']
        self.assertEqual((result['status'], result['changed']), ('installed', True))
        self.assertEqual(json.loads(self.settings.read_text()),
                         {'env': {'A': '1'}, 'hooks': hook_entries(), 'permissions': DENY})
        self.assertEqual([h['event'] for h in result['hooks']],
                         ['PostToolUse', 'SessionStart', 'UserPromptSubmit', 'PreToolUse'])
        self.write_settings({'hooks': {'UserPromptSubmit': [hook_entry('UserPromptSubmit'), hook_entry('UserPromptSubmit')]}})
        self.assertEqual(hook_status(self.store)['status'], 'conflict')

    def test_an_install_whose_edit_matcher_lacks_bash_is_partial_and_install_updates_it_in_place(self):
        # An earlier build matched the edit tools only: status names the update, not a hand edit; install rewrites the
        # matcher where the group is, and remove takes the old group out whole.
        self.assertIn('Bash', HOOK_MATCHER.split('|'))
        [earlier] = EARLIER_HOOK_MATCHERS['PostToolUse']
        old = {**hook_entry(), 'matcher': earlier}
        other = {'matcher': 'Write', 'hooks': [{'type': 'command', 'command': 'prettier --write'}]}
        self.write_settings({'hooks': {'PostToolUse': [old, other], 'SessionStart': [hook_entry('SessionStart')],
                                       'UserPromptSubmit': [hook_entry('UserPromptSubmit')],
                                       'PreToolUse': [hook_entry('PreToolUse')]}, 'permissions': DENY})
        status = hook_status(self.store)
        self.assertEqual((status['status'], status['outdated']), ('partial', ['PostToolUse']))
        self.assertEqual(status['reason'], f'the Inspan PostToolUse hook has the matcher an earlier build wrote '
                                           f'("{earlier}"; this build writes "{HOOK_MATCHER}"); run `inspan adapter '
                                           'install claude --hook` to update them')
        self.execute('adapter', 'status', 'claude', '--hook', code=2)
        result = json.loads(self.install().stdout)['hook']
        self.assertEqual((result['status'], result['changed']), ('installed', True))
        self.assertEqual(json.loads(self.settings.read_text())['hooks']['PostToolUse'], [hook_entry(), other])
        self.assertNotIn('outdated', hook_status(self.store))
        self.write_settings({'hooks': {'PostToolUse': [old]}})
        self.assertIn('lack SessionStart, UserPromptSubmit, PreToolUse; the Inspan PostToolUse hook has the matcher',
                      hook_status(self.store)['reason'])
        self.execute('adapter', 'remove', 'claude')
        self.assertFalse(self.settings.exists(), 'the old group is the managed one: removed whole')

    def test_missing_deny_rules_are_partial_install_adds_them_and_remove_keeps_the_users_rules(self):
        # Every hook present but no rule (an install before the guard rules): partial, and install adds them after the
        # user's own rules; remove takes out only the managed rules.
        self.write_settings({'hooks': hook_entries(), 'permissions': {'deny': ['Bash(rm:*)']}})
        status = hook_status(self.store)
        self.assertEqual(status['status'], 'partial')
        self.assertIn(f'the Inspan permission rules lack {", ".join(PERMISSION_DENY)}', status['reason'])
        self.assertIn('inspan adapter install claude --hook', status['reason'])
        self.install()
        self.assertEqual(json.loads(self.settings.read_text())['permissions'],
                         {'deny': ['Bash(rm:*)', *PERMISSION_DENY]})
        self.assertEqual(hook_status(self.store)['status'], 'installed')
        self.execute('adapter', 'remove', 'claude')
        self.assertEqual(json.loads(self.settings.read_text()), {'permissions': {'deny': ['Bash(rm:*)']}})
        for bad, reason in (({'permissions': []}, '"permissions" is not an object'),
                            ({'permissions': {'deny': 'Edit'}}, '"permissions.deny" is not a list')):
            with self.subTest(bad=bad):
                original = self.write_settings(bad)
                self.assertEqual((hook_status(self.store)['status'], hook_status(self.store)['reason']),
                                 ('conflict', reason))
                self.install(code=2)
                self.assertEqual(self.settings.read_bytes(), original)

    def test_an_earlier_builds_install_names_the_upgrade_before_install_hook(self):
        # Every install of the earlier build has its CLAUDE.md block too: install --hook refuses that block, so status
        # and the refusal name the upgrade first, and nothing is written until then.
        earlier = b"## Inspan design workflow\n\nan earlier build's rules"
        start, end = agent_adapter._markers('claude')
        claude = self.directory / 'CLAUDE.md'
        claude.write_bytes(start + b'\n' + earlier + b'\n' + end + b'\n')
        [matcher] = EARLIER_HOOK_MATCHERS['PostToolUse']
        settings = self.write_settings({'hooks': {'PostToolUse': [{**hook_entry(), 'matcher': matcher}]}})
        with patch.object(agent_adapter, 'EARLIER_BODY_HASHES', frozenset({agent_adapter.block_hash(earlier)})):
            status = hook_status(self.store)
            self.assertEqual(status['status'], 'partial')
            self.assertTrue(status['reason'].endswith(
                f'; CLAUDE.md: the Inspan block holds the rules of an earlier build of inspan {agent_adapter.BLOCK_VERSION}; run `inspan adapter '
                'upgrade claude` to replace it, then run `inspan adapter install claude --hook` to update them'),
                status['reason'])
            with self.assertRaises(agent_adapter.StoreError) as caught:
                install_adapter(self.store, 'claude', hook=True)
            self.assertTrue(str(caught.exception).endswith(
                'run `inspan adapter upgrade claude` to replace it; the hooks were not written either: run `inspan '
                'adapter install claude --hook` again after that'), str(caught.exception))
            self.assertEqual(self.settings.read_bytes(), settings)
            agent_adapter.upgrade_adapter(self.store, 'claude')
            self.assertTrue(hook_status(self.store)['reason'].endswith(
                '"); run `inspan adapter install claude --hook` to update them'), 'the block is fixed: the one command')
            result = install_adapter(self.store, 'claude', hook=True)
        self.assertEqual((result['hook']['status'], result['hook']['changed']), ('installed', True))

    def test_an_old_group_holding_a_user_handler_keeps_it_and_its_matcher(self):
        mine = {'type': 'command', 'command': 'echo mine'}
        [earlier] = EARLIER_HOOK_MATCHERS['PostToolUse']
        old = {'matcher': earlier, 'hooks': [*hook_entry()['hooks'], mine]}
        self.write_settings({'hooks': {'PostToolUse': [old]}})
        self.assertEqual(hook_status(self.store)['status'], 'partial')
        self.install()
        self.assertEqual(json.loads(self.settings.read_text())['hooks']['PostToolUse'],
                         [{'matcher': earlier, 'hooks': [mine]}, hook_entry()], 'Bash does not reach the user handler')
        self.assertEqual(hook_status(self.store)['status'], 'installed')

    def test_managed_command_under_another_event_is_a_conflict(self):
        self.write_settings({'hooks': {'PreToolUse': [hook_entry()]}})
        self.assertIn('PreToolUse', hook_status(self.store)['reason'])

    def test_malformed_settings_are_refused_and_kept(self):
        for value in ('{', '[]', '{"hooks": []}', '{"hooks": {"PostToolUse": {}}}', '{"a": 1, "a": 2}',
                      b'{"a": "\xff"}', ''):
            with self.subTest(value=value):
                original = self.write_settings(value)
                self.install(code=2)
                self.assertEqual(self.settings.read_bytes(), original)
                self.assertEqual(hook_status(self.store)['status'], 'conflict')

    def test_links_are_refused(self):
        target = self.directory / 'elsewhere.json'
        target.write_text('{}')
        self.settings.parent.mkdir()
        symlink_or_skip(self, self.settings, target)
        self.install(code=2)
        self.assertEqual(target.read_text(), '{}')
        self.settings.unlink()
        self.settings.parent.rmdir()
        real = self.directory / 'real-claude'
        real.mkdir()
        symlink_or_skip(self, self.settings.parent, real, target_is_directory=True)
        self.install(code=2)
        self.assertEqual(list(real.iterdir()), [])

    def test_without_flag_nothing_changes_and_flag_is_claude_only(self):
        result = json.loads(self.execute('adapter', 'install', 'claude').stdout)
        self.assertNotIn('hook', result)
        self.assertFalse(self.settings.parent.exists())
        error = json.loads(self.execute('adapter', 'install', 'codex', '--hook', code=2).stderr)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertFalse((self.directory / 'AGENTS.md').exists())
        self.execute('adapter', 'status', 'codex', '--hook', code=2)
        with self.assertRaises(ValueError):
            install_adapter(self.store, 'cursor', hook=True)

    def test_install_observes_shared_core_lock(self):
        with project_lock(self.store):
            result = self.install(code=75)
        self.assertEqual(json.loads(result.stderr)['error']['code'], 'STORE_BUSY')
        self.assertFalse(self.settings.parent.exists())

    def test_remove_takes_out_the_block_and_the_managed_group_only(self):
        original = self.write_settings(EXISTING)
        claude = self.directory / 'CLAUDE.md'
        claude.write_bytes(b'# Team\nkeep\n')
        self.install()
        result = json.loads(self.execute('adapter', 'remove', 'claude').stdout)
        self.assertTrue(result['changed'])
        self.assertEqual((result['status'], result['hook']['status'], result['hook']['changed']), ('missing', 'missing', True))
        self.assertEqual(self.settings.read_bytes(), original, 'other keys, hooks and formatting stay')
        self.assertEqual(claude.read_bytes(), b'# Team\nkeep\n')
        stamps = (self.settings.stat().st_mtime_ns, claude.stat().st_mtime_ns)
        again = json.loads(self.execute('adapter', 'remove', 'claude').stdout)
        self.assertEqual((again['changed'], again['hook']['changed']), (False, False))
        self.assertEqual((self.settings.stat().st_mtime_ns, claude.stat().st_mtime_ns), stamps)

    def test_remove_drops_containers_it_empties_and_a_settings_file_it_alone_made(self):
        self.install()
        self.execute('adapter', 'remove', 'claude')
        self.assertFalse(self.settings.exists())
        self.assertTrue(self.settings.parent.is_dir(), 'folders stay')
        self.assertFalse((self.directory / 'CLAUDE.md').exists())
        self.write_settings({'env': {'A': '1'}, 'hooks': {'PostToolUse': [hook_entry()]}})
        self.execute('adapter', 'remove', 'claude')
        self.assertEqual(json.loads(self.settings.read_text()), {'env': {'A': '1'}})
        self.write_settings({'hooks': {'PreToolUse': [], 'PostToolUse': [hook_entry()]}})
        self.execute('adapter', 'remove', 'claude')
        self.assertEqual(json.loads(self.settings.read_text()), {'hooks': {'PreToolUse': []}})

    def test_a_handler_the_user_added_to_the_managed_group_stays(self):
        mine = {'type': 'command', 'command': 'echo mine'}
        group = hook_entry()
        group['hooks'].append(mine)
        self.write_settings({'hooks': {'PostToolUse': [group]}})
        self.execute('adapter', 'remove', 'claude')
        self.assertEqual(json.loads(self.settings.read_text()), {'hooks': {'PostToolUse': [{'matcher': HOOK_MATCHER, 'hooks': [mine]}]}})

    def test_remove_refuses_a_modified_hook_before_writing_anything(self):
        self.install()
        settings = json.loads(self.settings.read_text())
        settings['hooks']['PostToolUse'][0]['hooks'][0]['timeout'] = 99
        original = self.write_settings(settings)
        claude = (self.directory / 'CLAUDE.md').read_bytes()
        error = json.loads(self.execute('adapter', 'remove', 'claude', code=2).stderr)['error']
        self.assertEqual(error['code'], 'ADAPTER_HOOK_CONFLICT')
        self.assertEqual(error['path'], str(self.settings))
        self.assertIn('the Inspan hook entry was modified', error['message'])
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertEqual((self.directory / 'CLAUDE.md').read_bytes(), claude, 'the block stays as well')

    def test_settings_that_cannot_be_rewritten_block_removal_only_when_they_name_the_hook(self):
        claude = self.directory / 'CLAUDE.md'
        for value in ('{"a": 1, "a": 2}\n', '{"x": NaN}\n', '{', '[]', '{"hooks": []}'):
            with self.subTest(value=value):
                self.execute('adapter', 'install', 'claude')
                original = self.write_settings(value)
                result = json.loads(self.execute('adapter', 'remove', 'claude').stdout)
                self.assertEqual((result['status'], result['changed']), ('missing', True))
                self.assertEqual((result['hook']['status'], result['hook']['changed']), ('conflict', False))
                self.assertTrue(result['hook']['reason'])
                self.assertTrue(any('claude-post-edit' in w for w in result['hook']['warnings']))
                self.assertEqual(self.settings.read_bytes(), original, 'the settings stay as they are')
                self.assertFalse(claude.exists(), 'the block is removed')
        # A symlinked settings file: read through the link, never written.
        target = self.directory / 'elsewhere.json'
        target.write_text('{"model": "opus"}')
        self.settings.unlink()
        symlink_or_skip(self, self.settings, target)
        self.execute('adapter', 'install', 'claude')
        result = json.loads(self.execute('adapter', 'remove', 'claude').stdout)
        self.assertEqual((result['changed'], result['hook']['changed']), (True, False))
        self.assertIn('symlink', result['hook']['reason'])
        self.assertFalse(claude.exists())
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(target.read_text(), '{"model": "opus"}')
        # When the text names the hook command, the refusal stays and neither file is written.
        managed = json.dumps({'hooks': {'PostToolUse': [hook_entry()]}})
        for link, value in ((True, managed), (False, '{"a": 1, "a": 2, ' + managed[1:])):
            with self.subTest(link=link):
                if link:
                    target.write_text(value)
                    original = target.read_bytes()
                else:
                    self.settings.unlink()
                    original = self.write_settings(value)
                self.execute('adapter', 'install', 'claude')
                block = claude.read_bytes()
                error = json.loads(self.execute('adapter', 'remove', 'claude', code=2).stderr)['error']
                self.assertEqual(error['code'], 'ADAPTER_HOOK_CONFLICT')
                self.assertEqual(claude.read_bytes(), block)
                self.assertEqual((target if link else self.settings).read_bytes(), original)

    def test_bom_and_crlf_settings_round_trip_byte_for_byte(self):
        text = '\ufeff' + json.dumps(EXISTING, indent=2, ensure_ascii=False) + '\n'
        original = self.write_settings(text.replace('\n', '\r\n').encode('utf-8'))
        self.install()
        data = self.settings.read_bytes()
        self.assertTrue(data.startswith(b'\xef\xbb\xbf{'))
        self.assertEqual(data.count(b'\xef\xbb\xbf'), 1, 'one BOM, kept')
        self.assertEqual(data.count(b'\n'), data.count(b'\r\n'))
        self.assertEqual(json.loads(data.decode('utf-8-sig'))['hooks']['PostToolUse'][-1], hook_entry())
        self.execute('adapter', 'remove', 'claude')
        self.assertEqual(self.settings.read_bytes(), original)

    def test_remove_without_a_hook_leaves_the_settings_and_upgrade_never_touches_them(self):
        original = self.write_settings(EXISTING)
        self.execute('adapter', 'install', 'claude')
        stamp = self.settings.stat().st_mtime_ns
        self.assertFalse(json.loads(self.execute('adapter', 'upgrade', 'claude').stdout)['changed'])
        result = json.loads(self.execute('adapter', 'remove', 'claude').stdout)
        self.assertEqual((result['changed'], result['hook']['changed']), (True, False))
        self.assertEqual((self.settings.read_bytes(), self.settings.stat().st_mtime_ns), (original, stamp))
        self.assertNotIn('hook', json.loads(self.execute('adapter', 'remove', 'codex').stdout))

    def test_status_reports_hook_state_and_exit_code_per_mode(self):
        status = json.loads(self.execute('adapter', 'status', 'claude', code=2).stdout)
        self.assertEqual((status['status'], status['hook']['status']), ('missing', 'missing'))
        self.execute('adapter', 'install', 'claude')
        status = json.loads(self.execute('adapter', 'status', 'claude').stdout)
        self.assertEqual(status['hook']['status'], 'missing', 'the hook is reported, not required, without --hook')
        self.execute('adapter', 'status', 'claude', '--hook', code=2)
        self.install()
        status = json.loads(self.execute('adapter', 'status', 'claude', '--hook').stdout)
        self.assertEqual(status['hook']['status'], 'installed')
        self.assertEqual(status['hook']['path'], str(self.settings))
        self.assertTrue(any('PATH' in w for w in status['hook']['warnings']))
        settings = json.loads(self.settings.read_text())
        settings['hooks']['PostToolUse'][0]['hooks'][0]['timeout'] = 99
        settings['disableAllHooks'] = True
        self.settings.write_text(json.dumps(settings))
        status = json.loads(self.execute('adapter', 'status', 'claude', '--hook', code=2).stdout)
        self.assertEqual((status['hook']['status'], status['hook']['reason']), ('conflict', 'the Inspan hook entry was modified'))
        self.assertTrue(any('disableAllHooks' in w for w in status['hook']['warnings']))
        self.assertNotIn('hook', json.loads(self.execute('adapter', 'status', 'codex', code=2).stdout))


class ManagedInitHookTests(TemporaryProject):
    """init --preset starts a managed project and names the hook install (`next`); nothing is installed until the
    printed command runs, and the installed hook then names the first code file written."""

    def test_the_command_init_prints_installs_the_hook_that_names_unlinked_code(self):
        result = json.loads(self.execute('init', '--preset', 'greenfield').stdout)
        self.assertFalse((self.directory / '.claude').exists())
        found = re.search(r'inspan adapter install claude --hook --project \S+', result['next'][0])
        self.assertIsNotNone(found, result['next'][0])
        words = shlex.split(found.group(0))
        self.assertEqual(words[-1], str(self.directory))
        installed = json.loads(self.execute(*words[1:], cwd=self.directory.parent).stdout)
        self.assertEqual((installed['status'], installed['hook']['status']), ('installed', 'installed'))
        self.assertEqual(json.loads((self.directory / '.claude' / 'settings.json').read_text()),
                         {'hooks': hook_entries(), 'permissions': DENY})
        self.execute('adapter', 'status', 'claude', '--hook')
        # The first code file of a new folder, outside Git and with nothing registered yet.
        (self.directory / 'src').mkdir()
        (self.directory / 'src' / 'export.py').write_bytes(b'def export(): ...\n')
        payload = {'session_id': 's', 'hook_event_name': 'PostToolUse', 'cwd': str(self.directory), 'tool_name': 'Write',
                   'tool_input': {'file_path': str(self.directory / 'src' / 'export.py')}, 'tool_response': {}}
        env = {key: value for key, value in os.environ.items() if key not in ('PYTHONPATH', 'INSPAN_DEBUG', 'CLAUDE_PROJECT_DIR')}
        ran = subprocess.run([*CLI, 'hook', 'claude-post-edit'], input=json.dumps(payload).encode(),
                             cwd=self.directory, env=env, capture_output=True, timeout=60)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        said = json.loads(ran.stdout)['hookSpecificOutput']['additionalContext']
        self.assertIn('src/export.py', said)
        self.assertIn('implementation.managed.roots', said)
        # No design change yet: a drift draft under design/, submitted with the one submit command.
        draft = re.search(r'`inspan drift --suggest-out (design/register-0\.proposal\.json)`', said)
        self.assertIsNotNone(draft, said)
        self.assertIn(f'`inspan change {draft.group(1)} --observe --wait 30`', said)
        # The same edit by a sub-agent (`agent_id` in the hook input): a report to the delegating agent, no command.
        ran = subprocess.run([*CLI, 'hook', 'claude-post-edit'], cwd=self.directory, env=env, capture_output=True,
                             input=json.dumps({**payload, 'agent_id': 'agent-1', 'agent_type': 'general-purpose'}).encode(),
                             timeout=60)
        self.assertEqual((ran.returncode, ran.stderr), (0, b''))
        said = json.loads(ran.stdout)['hookSpecificOutput']['additionalContext']
        self.assertIn('You run as a sub-agent (general-purpose): run no inspan command for it', said)
        self.assertIn('report to that agent every code file you wrote or changed (this one: src/export.py)', said)
        self.assertNotIn('--suggest-out', said)
        # greenfield appended the runtime entries: Git never carries the lock file into a new worktree or clone.
        self.assertIn('.inspan.lock', (self.directory / '.gitignore').read_text(encoding='utf-8').splitlines())


if __name__ == '__main__':
    import unittest
    unittest.main()
