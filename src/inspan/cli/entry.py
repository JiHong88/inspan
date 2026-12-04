"""Console entry point `inspan` (and `python -m inspan`): the PreToolUse guard before the CLI's imports.

Claude Code runs `inspan hook claude-pre-tool` before every Bash and edit call. Importing cli.main (every command
module, jsonschema) costs about four times the guard itself, so that hook is answered here with the standard
library alone (ai.claude_guard); every other argument list goes to cli.main.main unchanged.
"""
import sys


def main(argv=None):
    raw = sys.argv[1:] if argv is None else list(argv)
    if raw[:2] == ["hook", "claude-pre-tool"]:
        from ..ai import claude_guard
        return claude_guard.run()
    from .main import main as cli_main
    return cli_main(argv)
