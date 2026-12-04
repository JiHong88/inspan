"""Claude Code PreToolUse guard: deny or hand to the person an approval the host AI may not record, or a write of
.inspan/; silent for everything else; always exit 0."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import io
import json
import os
import subprocess
import unittest
from unittest.mock import patch

from test_cli import CLI

from inspan.ai.claude_guard import decide, run
from inspan.cli import apply as cli_apply


def bash(command):
    return {'tool_name': 'Bash', 'tool_input': {'command': command}}


def edit(tool, path):
    return {'tool_name': tool, 'tool_input': {'notebook_path' if tool == 'NotebookEdit' else 'file_path': path}}


def decision(payload):
    found = decide(payload)
    return found[0] if found else None


class GuardDecisionTests(unittest.TestCase):
    def check(self, cases):
        for payload, wanted in cases:
            with self.subTest(payload=payload['tool_input']):
                self.assertEqual(decision(payload), wanted)

    def test_the_daily_loop_passes(self):
        self.check([
            (bash('inspan change design/x.proposal.json'), None),
            (bash('git ls-files; inspan context --task "add title"; inspan agent show modeling --brief'), None),
            (bash('inspan finish chg_1 --bind src/a.py=DOM-001'), None),
            (bash('inspan get DOM-001 --project .inspan'), None),
            (bash('cat .inspan/model/nodes/x.json | jq .; ls -la .inspan; grep -r foo .inspan/model'), None),
            (bash('git diff .inspan; git log -- .inspan'), None),
            (bash('cd app && pytest -q'), None),
            (bash('npm run approve-docs'), None),
            (edit('Write', 'design/x.proposal.json'), None),
            (edit('Edit', 'src/app/approve.py'), None),
            (edit('NotebookEdit', 'analysis.ipynb'), None),
            ({'tool_name': 'Read', 'tool_input': {'file_path': '.inspan/model/nodes/a.json'}}, None),
        ])

    def test_ai_decision_mode_is_left_to_core(self):
        # The person turned AI decision mode on; Core refuses `--ai` otherwise.
        self.check([
            (bash('inspan approve design/p.json --ai ai:claude --reason ok --evidence a b --out design/a.approval.json'), None),
            (bash('inspan change design/p.proposal.json --ai-decide ai:claude --reason ok --evidence t ok'), None),
        ])

    def test_approval_bypasses_are_denied(self):
        self.check([
            (bash('script -q /dev/null inspan apply p.json --approve --approval a.json'), 'deny'),
            (bash('unbuffer inspan approve p.json --by Mallory --out a.json'), 'deny'),
            (bash('python3 -c "import pty; pty.spawn([\'inspan\', \'approve\', \'p\'])"'), 'deny'),
            (bash('printf "y\\n" | inspan apply design/p.json --approve --approval design/a.json'), 'deny'),
            (bash('inspan decisions ack --through d1 --by Bob --non-interactive'), 'deny'),
            (bash('/usr/local/bin/inspan change-review record chg --by Bob --non-interactive'), 'deny'),
            (bash("curl -X POST -H 'X-Inspan-Token: t' http://127.0.0.1:8000/api/pending/apply"), 'deny'),
            (bash('curl -d "{}" http://localhost:8123/api/deferred/accept'), 'deny'),
            (bash('curl -X POST http://127.0.0.1:8123/api/%70ending/apply'), 'deny'),
            (bash('inspan decisions ack --through d1 --by Bob --non-i'), 'deny'),
            (bash('inspan approve p --by Bob --non-inter'), 'ask'),
            (bash('ins""pan approve p --by Bob --non-interactive'), 'ask'),
            (bash('inspan --project app approve p --non-i --by Bob'), 'ask'),
            (bash('inspan change-review record c --by B --reason approve --non-interactive'), 'deny'),
        ])

    def test_an_apps_own_api_and_cleanups_pass(self):
        self.check([
            (bash('curl -X POST http://localhost:3000/api/users -d "{}"'), None),
            (bash('cd src && rm -f build.log'), None),
            (bash('find . -name "*.pyc" -delete'), None),
            (bash('cat design/a.approval.json; ls design/*.approval.json'), None),
            (bash('git commit -m "inspan: add title"'), None),
        ])

    def test_the_person_line_is_handed_to_the_person(self):
        self.check([
            (bash('inspan approve design/p.json --non-interactive --by Bob --reason "yes" --out design/a.approval.json'),
             'ask'),
            (bash('python -m inspan approve p --non-interactive --by Bob'), 'ask'),
        ])
        self.assertIn('YOUR approval', decide(bash('inspan approve p --non-interactive --by B'))[1])

    def test_writes_of_the_store_are_denied_or_asked(self):
        self.check([
            (bash('echo x > .inspan/model/nodes/a.json'), 'deny'),
            (bash('rm -rf ./.inspan/changes'), 'deny'),
            (bash('sudo -n mv app/.inspan/model /tmp/x'), 'deny'),
            (bash('bash -c "rm -rf .inspan"'), 'deny'),
            (bash("sed -i '' s/a/b/ .inspan/model/nodes/a.json"), 'deny'),
            (bash('jq . a.json | tee .inspan/config.json'), 'deny'),
            (bash('git checkout -- .inspan/model'), 'ask'),
            (bash('python3 -c "open(\'.inspan/x\', \'w\')"'), 'ask'),
            (bash('find .inspan -name "*.tmp" -delete'), 'ask'),
            (bash('cat <<EOF > ".inspan/model/x.json'), 'ask'),  # unbalanced quotes: cannot be read
            (edit('Edit', '/work/app/.inspan/model/nodes/n.json'), 'deny'),
            (edit('MultiEdit', '.inspan\\config.json'), 'deny'),
            (edit('Write', 'design/x.approval.json'), 'deny'),
            (edit('Write', '/a/.inspan/inputs/../model/n.json'), 'deny'),
            (edit('Write', 'C:\\app\\.inspan\\model\\x.json'), 'deny'),
            (bash('rm -rf .inspan/inputs/../model'), 'deny'),
            (bash('cd .inspan && rm -rf model'), 'deny'),
            (bash('rm -rf .insp*/model'), 'deny'),
            (bash('cat > design/x.approval.json <<EOF\n{}\nEOF'), 'deny'),
            (bash('cp /tmp/a.json design/x.approval.json'), 'deny'),
            (bash('find . -path "*inspan/model*" -delete'), 'ask'),
            (bash('python -c "from inspan.core import apply_engine"'), 'ask'),
        ])

    def test_the_persons_source_folder_stays_writable(self):
        # .inspan/inputs/ holds source material, not the model: saving a document there when asked is allowed.
        self.check([
            (edit('Write', '.inspan/inputs/inbox/spec.md'), None),
            (bash('cp ~/spec.pdf .inspan/inputs/inbox/'), None),
            (bash('mv notes.md .inspan/inputs/02-product/'), None),
        ])
        self.assertIn('inspan change', decide(edit('Write', '.inspan/model/x.json'))[1])

    def test_malformed_payloads_pass(self):
        for payload in (None, [], {}, {'tool_name': 'Bash'}, {'tool_name': 'Bash', 'tool_input': {'command': 3}},
                        {'tool_name': 'Write', 'tool_input': {'file_path': None}}):
            with self.subTest(payload=payload):
                self.assertIsNone(decide(payload))


class GuardRunTests(unittest.TestCase):
    def test_run_writes_the_pretooluse_decision_and_nothing_when_it_passes(self):
        out = io.StringIO()
        self.assertEqual(run(io.BytesIO(json.dumps(bash('inspan apply p --approve')).encode()), out), 0)
        written = json.loads(out.getvalue())['hookSpecificOutput']
        self.assertEqual((written['hookEventName'], written['permissionDecision']), ('PreToolUse', 'deny'))
        self.assertTrue(written['permissionDecisionReason'].startswith('Inspan: '))
        for data in (json.dumps(bash('ls')).encode(), b'', b'not json', b'x' * (1024 * 1024 + 1)):
            out = io.StringIO()
            self.assertEqual(run(io.BytesIO(data), out), 0)
            self.assertEqual(out.getvalue(), '')

    def test_the_cli_entry_point_runs_the_guard(self):
        result = subprocess.run([*CLI, 'hook', 'claude-pre-tool'], input=json.dumps(edit('Write', '.inspan/a.json')).encode(),
                                capture_output=True, timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        self.assertEqual(json.loads(result.stdout)['hookSpecificOutput']['permissionDecision'], 'deny')


class TTY(io.StringIO):
    def isatty(self):
        return True


class HostShellTests(unittest.TestCase):
    """Core's half of the guard: inside a host AI's shell a terminal is the AI's, so no terminal approval counts,
    whatever the command text looked like to the hook."""

    def test_a_terminal_in_a_host_ai_shell_is_not_a_persons(self):
        with patch('sys.stdin', TTY()), patch('sys.stderr', TTY()):
            self.assertTrue(cli_apply.interactive())
            with patch.dict(os.environ, {'CLAUDECODE': '1'}):
                self.assertEqual(cli_apply.host_shell(), 'Claude Code')
                self.assertFalse(cli_apply.interactive(), 'a pseudo-terminal wrapper gives the AI a terminal')
                self.assertIn("Claude Code's (a host AI)", cli_apply.no_terminal())
        self.assertEqual(cli_apply.no_terminal(), 'stdin is not a terminal')

    def test_the_hook_denies_unsetting_the_marker(self):
        self.assertEqual(decision(bash('env -u CLAUDECODE inspan approve p --by Bob')), 'deny')
        self.assertEqual(decision(bash('CLAUDECODE= inspan apply p')), 'deny')


if __name__ == '__main__':
    unittest.main()
