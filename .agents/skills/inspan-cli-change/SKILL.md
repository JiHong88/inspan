---
name: inspan-cli-change
description: Add or change an inspan CLI command, option, JSON output or exit code. Use when editing src/inspan/cli/ or anything a command prints.
---

# Change the CLI

## Where things are

- `src/inspan/cli/main.py` builds the whole parser (`parser()`) and dispatches; `HIDDEN_COMMANDS` lists commands left out of `inspan --help`.
- One module per command family: `setup`, `query`, `check`, `apply`, `history`, `intake`, `bulk`, `render`, `finish`; shared helpers and exit handling in `common`.
- The command body calls a Core function. The GUI must be able to call the same function; do not put logic only in the CLI.

## Steps

1. Implement in the Core module, then wire the parser and handler in `cli/`.
2. Results are JSON on stdout; errors are `{"error": {"code", "message"}}` on stderr. Reuse existing error codes and follow the output and exit-code rules in the "출력·종료 코드" section of `docs/cli.md` (`--out` behavior, `OUTPUT_WRITE_FAILED`, exit 2 for usage errors and refusals, 1 for checks that found items).
3. Document it in [docs/cli.md](../../../docs/cli.md) (and [lite-workflow](../../../docs/lite-workflow.md) if it changes `init --preset` or `change`). If host AIs should use it, update `agents/` (`inspan-agent-instructions`).
4. Every `inspan …` example in docs, agents, READMEs, AGENTS.md and skills must parse: `test_agent_docs` walks the real parser and fails on unknown subcommands or options.

## Verify

```bash
.venv/bin/python -m inspan <command> --help
cd tests && ../.venv/bin/python -m unittest test_agent_docs test_cli -v
```

Add the command's own tests, then follow `inspan-verify`.
