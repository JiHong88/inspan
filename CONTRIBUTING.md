# Contributing to Inspan

This guide describes the local development
workflow. The repository is [JiHong88/inspan](https://github.com/JiHong88/inspan);
releases are not published to PyPI.
The project is licensed under the [MIT License](LICENSE).

## Development setup

Use Python **3.10+**. Node.js is also needed to run the TodoList application checks and the
implementation workflow tests. The CI configuration uses Node **22**; the Python Core does not require Node at runtime.

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
inspan --help
```

On Windows, create the environment with `python -m venv .venv` and run
`.venv\Scripts\python.exe -m pip install -e .`. Use that Python executable for the commands below.
The [CLI reference](docs/cli.md) covers installed entry points and project selection.

## Source layout

| Path | Responsibility |
| --- | --- |
| `src/inspan/` | The single importable `inspan` package: `core/` (model store, compiler, apply), `code/` (code links, Git), `intake/` (document input, ledger), `ai/` (host adapters, hook), `report/` (reports, views), `cli/`, `gui/` |
| `schemas/` | Versioned JSON contracts and the built-in Content Schema registry (package data, not a Python package) |
| `agents/` | Shared AI role instructions; semantic decisions belong to the host AI |
| `adapters/` | Tool-specific connection instructions |
| `docs/` | Data, execution, and workflow contracts; begin with the [index](docs/README.md) |
| `tests/` | Core, filesystem, CLI, adapter, and workflow contract tests; test data in `tests/fixtures/` |
| `tools/` | Distribution and tracked-file checks, GUI color token generation |
| `.github/workflows/` | CI configuration |
| `AGENTS.md`, `.agents/skills/`; `CLAUDE.md`, `.claude/skills/` | Codex and Claude Code entry points and skills for AI work on this repository (map of the docs, rules, checks) |
| `guide/` | English/Korean guides and Pages source; not shipped; commands and links checked by tests |

Code imports one way only: relative imports inside the package, and `from inspan.x import ...` in tests
and tools (they put `src/` on `sys.path`). Package modules are run with `python -m inspan.x`,
never as file paths; tests use `tests/run_module.py` for child processes. `schemas/`, `agents/`, `adapters/`
and `docs/` have no `__init__.py`: the wheel ships them inside `inspan/` as data, and a source checkout
reads them from the repository root (`core.resources.resource_directory`).
Users' `.inspan/` directories contain project data, not copies of this source tree.

## Verify a change

For a fast first check from the repository root, run `python tools/check_harness.py` with the development environment active.
It executes the selected tests in [harness_quick.json](tests/harness_quick.json), including real app-test subprocesses, and saves
JSON/Markdown reports under the Git-ignored `runs/harness-quick/`. `--list` shows the scope; `--group host|core|implementation|scan`
selects a group (repeat the flag for several). It does not run an LLM or replace the full checks required below.

Start with the relevant contract tests. For example, a relationship change should exercise
direction, old and new endpoints, impact paths, and unaffected data:

```bash
python -m unittest discover -s tests -p test_edge_update.py -v
```

For Core changes, run the full suite. For CLI, packaging, or bundled documentation/instruction changes,
also run the isolated wheel check:

```bash
python -m unittest discover -s tests -v
python tools/check_distribution.py
```

The wheel check builds from a temporary source copy, installs in a fresh virtual environment,
compares packaged code/resources, checks the MIT metadata and bundled license text, and exercises the installed CLI outside the checkout.
It may need network access for the build backend and declared dependencies. It does not publish a package.
Add `--upgrade-from <git ref>` to also upgrade a project written by that ref's wheel in place
([release procedure](#release-procedure)). This upgrade check applies only between published releases.
The wheel is built from the working tree, so the check first warns about untracked files under `src/`, `schemas/`, `agents/`,
`adapters/` and `docs/` (`python tools/check_tracked.py`); add them in the same commit as the files that use them.

Application and design checks for the TodoList fixture can also be run directly:

```bash
node --test tests/fixtures/todolist/tests/todo.test.mjs
python -m unittest discover -s tests/fixtures/todolist/tests -p 'test_*.py' -v
```

Report the environment, passed/failed/skipped results, and verification limits.
A skipped test is not proof that a platform works, and replaying an existing Proposal is not a fresh AI behavior test.
Fresh host behavior is measured with the [host behavior evals](docs/evals.md) (`python3 tests/evals/run.py`); they run a
real host only when you start them, and their reference runs and scorer are covered by the unit suite.
See [what the tests protect](tests/README.md) and the [CI configuration](.github/workflows/core.yml).

## Preserve the contracts

- Keep semantic decisions in agent workflows and deterministic checks in the Core. The CLI and the GUI must call the same Core APIs.
- Keep JSON as the design source. Nodes own content, Edges own relationships, and Views reference Nodes. Do not add a second writable source in Markdown.
- Treat impact candidates as review work. Tests should detect missing or stale connections, including responsibility moves and `watchPaths` changes.
- Check revisions, hashes, final references, and effective approval policy before applying changes. Cover failures and recovery alongside successful writes.
- Preserve unrelated data and historical evidence. Recovery must detect outside edits before overwriting anything.
- State schema, approval, recovery, dependency, and migration implications before implementing a change to those contracts.
  Keep the package version at `0.0.1` through the first public release, then use a new package version for each subsequent
  release as described in [the release procedure](#release-procedure). The supported `schemaVersion` is independently `0.0.1`;
  package releases do not bump it automatically.

Use temporary copies for mutation tests and sample approvals. Preserve the checked-in fixtures and
original user input. Read a fixture's local instructions (such as `AGENTS.md`) before changing it.

## Describe and document changes

Explain the concrete problem, resulting behavior, compatibility impact, and checks performed.
Keep changes focused on the relevant Core contract rather than adding broad configuration or another execution path.

Update the affected contract document and test fixtures with implementation changes. Describe user-visible changes
in the pull request; release notes are written in the GitHub release ([release procedure](#release-procedure)).
Keep [README.md](README.md) and [README.ko.md](README.ko.md) aligned on features, commands, and limitations;
link new contract pages from the documentation index. `tests/test_agent_docs.py` checks that every relative link
in the Markdown docs resolves and that every `inspan …` command they show (inline or fenced) uses real subcommands
and options. The same checks include `guide/en/` and `guide/ko/`, their matching page sets, and source links.
Build the documentation site with `python -m mkdocs build --strict` after installing `requirements-docs.txt`.
See the [documentation maintenance guide](guide/en/development.md#documentation-site) for preview and Pages deployment.

## Distribution boundary

Tests and local wheel builds are development checks. Release versioning, registry publication,
and hosted workflows are separate release decisions. The [release procedure](#release-procedure) lists the steps.

## Release procedure

A maintainer decides whether to make the repository public and publish a release. The checks below do not authorize
publication. Keep the package version at `0.0.1` through the first public release, including that release.
For each subsequent release, choose a new version; never replace files belonging to an already published version.

Keep `pyproject.toml`'s `version` and `src/inspan/__init__.py`'s `__version__` equal. The CLI version, distribution files,
Git tag and GitHub Release must identify the same package version. Stored `schemaVersion` is independent and remains
`0.0.1`; changing the storage format requires a separate compatibility and migration decision.

Complete these checks before publication:

1. Review merged changes since the previous release tag, or the first commit for an initial release. Draft the
   user-facing release notes for the GitHub Release body; the repository does not keep a separate changelog file.
2. Check the chosen version in both source files and `inspan --version`.
3. Require successful `main` CI results: `harness-quick`, the six macOS/Linux/Windows × Python 3.10/3.14 combinations,
   and `gui-assets`. Having a workflow file is not evidence that its jobs passed.
4. Check and build the distributions from the repository root:

   ```bash
   python tools/check_distribution.py
   # If a previous published release exists, use its tag instead:
   python tools/check_distribution.py --upgrade-from <previous-release-tag>
   python -m pip install build twine
   python -m build --sdist --wheel --outdir dist
   python -m twine check dist/*
   ```

   The distribution check installs a wheel in a fresh environment and exercises the CLI. With `--upgrade-from`, it
   creates a project with the previous wheel, upgrades in place, then validates, checks repair and applies another change.
   Compare published releases only. The wheel is built from the working tree: include needed untracked files under
   `src/`, `schemas/`, `agents/`, `adapters/` and `docs/` in the release commit and rerun the check.
5. Exercise both README quick starts and the installation/update instructions in the
   [English](guide/en/getting-started.md#install-update-and-uninstall) and
   [Korean](guide/ko/getting-started.md#설치업데이트제거) guides with the distribution being released.

The following steps publish or expose release material and require the maintainer's decision:

1. Make the GitHub repository public before distributing its source in a package.
2. Upload to TestPyPI and check installation and the quick start:

   ```bash
   python -m twine upload --repository testpypi dist/*
   pipx install --index-url https://test.pypi.org/simple/ --pip-args="--extra-index-url https://pypi.org/simple/" inspan
   ```

   Stop and correct failures before tagging or uploading to PyPI.
3. Create and push the version tag, then upload the same distribution files tested in the previous step. For the first release:

   ```bash
   git tag -a v0.0.1 -m "Inspan 0.0.1"
   git push origin v0.0.1
   python -m twine upload dist/*
   ```

   Use the chosen new version in the tag and message for later releases.
4. Create a GitHub Release from that tag, use the prepared notes as its body and attach the distribution files.

If a published package is wrong, yank that version on PyPI and publish the correction under a new version.
Keep existing tags; create a new tag for the corrected release. PyPI does not allow reusing a published version.
