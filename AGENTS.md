# Working on the Inspan repository

Inspan keeps an application's design as a JSON model in `.inspan/` (Nodes, Edges, Views, ChangeSets) and applies
approved changes to it safely. This file is the entry point for an AI working on Inspan itself. Users' projects get
their instructions from `agents/` and `adapters/`, not from this file.

## Where the harness lives

| What | Where | Ships in the wheel | Kept honest by |
| --- | --- | --- | --- |
| Product contracts (CLI, data, apply, GUI, …) | `docs/*.md`, index [docs/README.md](docs/README.md) | yes | `tests/test_agent_docs.py` (links, every `inspan …` command parses), tests that pin doc text |
| Host-AI role instructions | `agents/*.md`, `adapters/*.md` | yes | `test_agent_docs` (byte budget, section anchors), [host behavior evals](docs/evals.md) |
| JSON contracts | `schemas/` | yes | schema and Core tests |
| System map: product and harness modules, flows, files | [docs/architecture.md](docs/architecture.md) | yes | `test_agent_docs` (links only) |
| Contributor workflow, release, evals | [CONTRIBUTING.md](CONTRIBUTING.md), [docs/evals.md](docs/evals.md) | evals only | `test_agent_docs` |
| What the tests protect | [tests/README.md](tests/README.md), [tests/evals/README.md](tests/evals/README.md) | no | review |
| Bilingual guides and Pages site | [guide/](guide/README.md) (`en/`, `ko/`), `mkdocs.yml` | no | `test_agent_docs` (commands, links, language coverage), strict site build |
| This entry point and skills | `AGENTS.md`, `.agents/skills/*/SKILL.md` | no | `test_agent_docs` (links, commands) |

`TODO.md` (gitignored, local) is the only place for plans. Everything above describes the current state.

## Source layout

`src/inspan/` is one package with seven subpackages; the dependency direction is `cli`·`gui` → `report`·`intake`·`code`·`ai` → `core`.

| Package | Holds |
| --- | --- |
| `core/` | model store, query, validation, Proposal compiler, approval, apply engine and journal, history, rollback, erasure, restructuring, impact, repair, bulk input, bundled resources |
| `code/` | scanner, source/unit scans, code targets, drift, implementation check, test runs, Git read/links, merge guard |
| `intake/` | input work documents and the bulk-input ledger (`ledger_*`) |
| `ai/` | host adapters, role context, Claude Code hook |
| `report/` | View renderer, design-status report, open items, quality, layout, color tokens |
| `cli/` | `main.py` builds the parser; console script `inspan.cli.entry:main` answers the PreToolUse guard hook before importing it; one module per command family |
| `gui/` | local HTTP server, read API, review/approval writes, `static/*.mjs` browser modules |

`schemas/`, `agents/`, `adapters/` and `docs/` sit at the repository root and ship as package data
(`core/resources.resource_directory`). Module-by-module detail: [architecture §4 and §6](docs/architecture.md).

## Rules

- Semantic decisions belong to the host AI (agents); deterministic checks belong to the Core. CLI and GUI call the same Core APIs.
- JSON is the only writable design source. Nodes own content, Edges own relationships, Views reference Nodes.
- Before changing schema, approval, apply/recovery or migration behavior, state the implications first.
  Manage the package version in `src/inspan/__init__.py` under [the release rules](CONTRIBUTING.md#release-procedure);
  setuptools and the CLI read that single value. The supported `schemaVersion` is independently `0.0.1`; package releases do not bump it automatically.
- Tests mutate temporary copies. Never edit checked-in fixtures to make a test pass without saying why.
- Docs describe the current state only: no dates, roadmap, "planned/not yet/pre-release" wording or change narration.
  Keep `README.md` and `README.ko.md` aligned and link every new contract page from [docs/README.md](docs/README.md).
- Keep `docs/` limited to product design, behavior contracts, and the AI development/verification harness.
  User procedures belong in `guide/`; release operations belong in `CONTRIBUTING.md`. Do not inventory branding, decorative styles, or documentation-site operations in `docs/`.
- When product or harness behavior changes, update its contract doc, relevant `docs/architecture.md` entries and, when user-visible, both language guides. Cosmetic asset changes do not require contract or architecture entries.
- Git: commit or push only when the user asks. Moved and new files are untracked, so a commit needs `git add -A`
  (`python tools/check_tracked.py` lists untracked files the wheel would carry). Other sessions may have uncommitted work in this tree: never revert what you did not write.

## Verify

Run Python tests from inside `tests/` with the repository virtualenv (sibling test modules import each other):

```bash
cd tests && ../.venv/bin/python -m unittest test_agent_docs
```

Full suite in three independent processes, and the browser-module tests:

```bash
.venv/bin/python tools/run_ci_tests.py --workers 3 --timings tests/ci_timings.json --output runs/ci-parallel
node --test "src/inspan/gui/static/tests/*.test.mjs"
```

Use a new output directory for each run. `--workers 1` runs serially with the same result accounting;
`python -m unittest discover -s tests` remains available for ordinary unittest output.

Packaging, tracked files and GUI tokens: `python tools/check_distribution.py`, `python tools/check_tracked.py`,
`python tools/build_tokens.py --check`. Report passed/failed/skipped counts and what was not run.

## Skills

Project skills in `.agents/skills/` (also available to Claude Code in `.claude/skills/`):

| Skill | Use when |
| --- | --- |
| `inspan-verify` | choosing and running the checks for a change |
| `inspan-doc-sync` | a code change needs its docs updated, or auditing docs against the code |
| `inspan-contract-change` | changing schemas, approval, apply/recovery, history or migration behavior |
| `inspan-cli-change` | adding or changing an `inspan` command, option, output or exit code |
| `inspan-agent-instructions` | editing `agents/` or `adapters/`, or running host behavior evals |
| `inspan-gui-change` | changing `gui/` routes or `gui/static/` modules, strings or colors |
