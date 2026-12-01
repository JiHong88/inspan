---
name: inspan-agent-instructions
description: Edit Inspan's host-AI role instructions (agents/*.md and briefs) or adapter files (adapters/), and measure host behavior with the evals harness. Use when changing what Claude Code or Codex is told to do inside a user's Inspan project.
---

# Change agent instructions

## Layout

- Roles: `common`, `interview`, `modeling`, `change-planning`, `implementation`, `scanner` (`ai/agent_adapter.ROLES`).
- Each role has a full file and a `.brief.md`. A host loads `inspan agent show <role> --brief` every turn; the full file is read by section with `inspan agent show <role> --section <id>`.
- Sections are marked `<!-- section: <id> -->` (lowercase, unique per file).
- `adapters/*.md` hold the block `inspan adapter install` writes into a user's `AGENTS.md`/`CLAUDE.md`. Changing the block text makes existing installs report `conflict`; users reinstall.

## Rules

- Common brief + role brief must stay within 10 KiB (`test_agent_docs` checks every role).
- Instructions tell the host what to decide; the Core enforces. Do not move deterministic checks into prose.
- Every `inspan …` command and every `--section <id>` must exist.
- Keep decisions scoped to what the user said; agents append to recorded content rather than rewriting it.

## Verify

```bash
cd tests && ../.venv/bin/python -m unittest test_agent_docs test_agent_adapter test_delegation_guidance -v
```

Behavior changes need a host run, not just unit tests ([docs/evals.md](../../../docs/evals.md)):

```bash
python3 tests/evals/run.py --check-tasks
python3 tests/evals/run.py --host reference --all --out /tmp/inspan-evals-reference
python3 tests/evals/run.py --host claude --all --out runs/claude-<label>
python3 tests/evals/run.py --compare runs/claude-a runs/claude-b
```

`--host claude|codex` opens real sessions on the user's account and spends tokens: ask before running it. `runs/` is not committed.
