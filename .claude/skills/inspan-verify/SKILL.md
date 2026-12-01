---
name: inspan-verify
description: Choose and run the right checks for a change in the Inspan repository (targeted unittest modules, doc tests, full suite, browser-module tests, wheel, tracked files, GUI tokens) and report results honestly. Use before saying any Inspan change is done.
---

# Verify an Inspan change

## 1. Pick the checks

| Changed | Run |
| --- | --- |
| Any `.md` under `docs/`, `agents/`, `adapters/`, READMEs, `CONTRIBUTING.md`, `CLAUDE.md`, skills | `test_agent_docs` + every test that names that doc (step 2) |
| One Core/code/intake module | its `test_<area>*.py` modules, then the full suite before finishing |
| CLI parser, options, output, exit codes | `test_cli*`, `test_agent_docs`, the command's own tests |
| `gui/*.py` | `test_gui_*.py`; response shapes also hit `src/inspan/gui/static/tests/*-contract.json` |
| `gui/static/*.mjs`, `strings.*.mjs` | `node --test "src/inspan/gui/static/tests/*.test.mjs"` |
| `gui/palette.json` | `python tools/build_tokens.py` (writes `tokens.css`), then `--check` and `test_gui_tokens` |
| `schemas/`, packaging, bundled docs/agents | full suite + `python tools/check_distribution.py` |
| New or moved files under `src/ schemas/ agents/ adapters/ docs/` | `python tools/check_tracked.py` |

## 2. Find tests that pin a doc or module

```bash
grep -ln "docs/gui.md" tests/*.py src/inspan/gui/static/tests/*.mjs
grep -ln "from inspan.core.apply_engine\|apply_engine" tests/*.py
```

## 3. Run

Python tests run from inside `tests/` with the repository virtualenv, so sibling helper modules import:

```bash
cd tests && ../.venv/bin/python -m unittest test_agent_docs test_cli -v
```

Full suite (about 25 minutes, run it in the background) and browser modules from the repository root:

```bash
.venv/bin/python -m unittest discover -s tests
node --test "src/inspan/gui/static/tests/*.test.mjs"
```

Fixture app checks: `node --test tests/fixtures/todolist/tests/todo.test.mjs`.

## 4. Report

Give passed/failed/skipped counts per command, what was not run and why. A skipped test is not a pass.
Replaying a saved Proposal is not a fresh AI behavior test; that is `inspan-agent-instructions` (evals).
If a failure comes from another session's uncommitted work, say so and do not "fix" their files.
