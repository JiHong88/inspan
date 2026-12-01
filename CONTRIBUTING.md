# Contributing to Inspan

This guide describes the local development
workflow. The repository is [JiHong88/inspan](https://github.com/JiHong88/inspan).
The [PyPI publishing workflow](.github/workflows/publish.yml) builds and publishes releases through GitHub Actions.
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
| `schemas/` | JSON contracts and the built-in Content Schema registry, stored directly in this directory (package data, not a Python package) |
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

Core CI runs for changes to product source, bundled contracts, tests, verification tools, package metadata,
the license, runtime requirements, or the Core and publishing workflows. README, guide and branding edits run the
[Pages checks](.github/workflows/pages.yml) without repeating the six-platform Core matrix.
Both workflows can also be started manually. The Core path lists are checked against
[the release gate's input list](tools/check_release_ci.py) by `test_release_ci`.
The fast Core job uses the minimum supported Python version, 3.10, and checks documented commands and the
release gate before the six-platform matrix starts.
Each platform job first checks command parsing, native path round-trips, portable file writes and GUI startup
connections, then runs the complete suite and installed-distribution checks.

## Preserve the contracts

- Keep semantic decisions in agent workflows and deterministic checks in the Core. The CLI and the GUI must call the same Core APIs.
- Keep JSON as the design source. Nodes own content, Edges own relationships, and Views reference Nodes. Do not add a second writable source in Markdown.
- Treat impact candidates as review work. Tests should detect missing or stale connections, including responsibility moves and `watchPaths` changes.
- Check revisions, hashes, final references, and effective approval policy before applying changes. Cover failures and recovery alongside successful writes.
- Preserve unrelated data and historical evidence. Recovery must detect outside edits before overwriting anything.
- State schema, approval, recovery, dependency, and migration implications before implementing a change to those contracts.
  Choose package versions under [the release procedure](#release-procedure). The supported `schemaVersion` is
  independently `0.0.1`; package releases do not bump it automatically.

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

Source distributions include the product source and bundled contracts. `MANIFEST.in` excludes `tests/`, `runs/`,
`.docs/` and local-only files; `.gitignore` alone does not control setuptools source archives. Tests and their
fixtures are available from the Git repository. README links and images use public HTTPS URLs so they also work on PyPI.

## Release procedure

A maintainer decides when to publish a release. The checks below do not authorize publication. Each release uses a
new package version; never replace files belonging to an already published version. A version covers the changes in
that release, rather than advancing for every commit or build.

The package version has one source: `__version__` in [src/inspan/__init__.py](src/inspan/__init__.py).
`pyproject.toml` reads that value through setuptools dynamic metadata, and the CLI imports the same value.
Edit it once when preparing a release. The installed package metadata, `inspan --version`, distribution files,
Git tag (`v<version>`) and GitHub Release must agree. `tools/check_distribution.py` checks the installed metadata
and CLI against the package value.

Use `MAJOR.MINOR.PATCH` with this project policy:

| Change in the release | Increment | Example |
| --- | --- | --- |
| Compatible bug fixes, documentation or packaging corrections | Patch | `1.0.0` → `1.0.1` |
| Compatible features or new optional behavior | Minor; reset patch | `1.0.0` → `1.1.0` |
| Incompatible public CLI, API or stored-data behavior | Major; reset minor and patch | `1.0.0` → `2.0.0` |

Choose the largest applicable increment when a release contains several kinds of change. Review compatibility
before each release; a patch release must preserve existing public behavior.

Three versions serve different purposes:

| Value | Meaning | When it changes |
| --- | --- | --- |
| Package `__version__` | The installed Inspan release | Each release, using the rules above |
| Stored `schemaVersion` | The data format the Core reads and writes | A separate format-compatibility decision; currently `0.0.1` |
| Record `revision` | The revision of one project record | Core-managed changes to that record |

Schemas live directly under `schemas/`; their directory name does not select a version. Git release tags preserve
the definitions shipped with each release. The current Core supports the `0.0.1` data format only. A format change must
define supported versions, migration and recovery behavior before implementation; a Git tag alone does not make
older records readable. Package releases and moving schema files do not rewrite stored versions or project records.

Complete these checks before publication:

1. Review merged changes since the previous release tag, or the first commit for an initial release. Draft the
   user-facing release notes for the GitHub Release body; the repository does not keep a separate changelog file.
2. Set the chosen version in `src/inspan/__init__.py` and check `inspan --version`. Reinstall an editable development
   install with `python -m pip install -e .` after a version change so its installed metadata is refreshed too.
3. Require successful `main` CI results covering the release's Core inputs: `harness-quick`, the six
   macOS/Linux/Windows × Python 3.10/3.14 combinations, and `gui-assets`. A subsequent documentation-only commit
   can use that result only while every Core input remains unchanged. Having a workflow file is not evidence
   that its jobs passed.
4. Check and build the distributions from the repository root:

   ```bash
   python tools/check_distribution.py
   # If a previous published release exists, use its tag instead:
   python tools/check_distribution.py --upgrade-from <previous-release-tag>
   python -m pip install build twine
   release_version=$(python -c 'import runpy; print(runpy.run_path("src/inspan/__init__.py")["__version__"])')
   python -m build --sdist --wheel --outdir "dist/$release_version"
   python -m twine check "dist/$release_version/"*
   ```

   Keep `release_version` set to this value for the publication commands below. The version-specific output
   directory keeps artifacts for other releases out of the upload.
   Inspect the source archive before uploading: it must not contain tests, local experiment results or credentials.
   The distribution check installs a wheel in a fresh environment and exercises the CLI. With `--upgrade-from`, it
   creates a project with the previous wheel, upgrades in place, then validates, checks repair and applies another change.
   Compare published releases only. The wheel is built from the working tree: include needed untracked files under
   `src/`, `schemas/`, `agents/`, `adapters/` and `docs/` in the release commit and rerun the check.
5. Exercise both README quick starts and the installation/update instructions in the
   [English](guide/en/getting-started.md#install-update-and-uninstall) and
   [Korean](guide/ko/getting-started.md#설치업데이트제거) guides with the distribution being released.

### Publish through GitHub Actions

Publication is an explicit maintainer action. The workflow runs only through **Run workflow** on `main`;
commits and pull requests do not publish packages.

Configure a PyPI Trusted Publisher with these exact values. For the first upload, use the account's
**Publishing** page to add a pending publisher; later releases use the same publisher.

| PyPI field | Value |
| --- | --- |
| Project name | `inspan` |
| Owner | `JiHong88` |
| Repository | `inspan` |
| Workflow filename | `publish.yml` |
| Environment | `pypi` |

The workflow's publishing job uses the GitHub environment `pypi` and requests a short-lived OIDC token.
No PyPI API token secret is needed. The build job has no publishing permission; the publishing job downloads
the exact artifact produced by the build job and does not check out or execute project source.

1. Push the release commit to `main`. If it changes a Core input, wait for **Core contracts** to finish successfully.
   The publishing workflow requires the latest `main` Core run, triggered by a push or manually, to be successful.
   Its tested commit must be an ancestor of the release commit, and all [Core input paths](tools/check_release_ci.py) must have no changes
   between those commits. Missing, unfinished or unsuccessful runs block publication; an older success cannot
   replace the latest failed run. README, guide and branding-only changes can reuse the ancestor's result.
   If no eligible run covers the release, start **Actions → Core contracts → Run workflow** on `main` and wait
   for success. This also covers a push whose relevant changes were omitted by GitHub's path-filter file limit.
2. Open **Actions → Publish to PyPI → Run workflow**, select `main`, and enter the package version, such as `1.0.0`.
   The input must match `src/inspan/__init__.py`. The workflow checks the docs and installed distribution, builds
   a source archive and a wheel from that archive, checks their contents, and smoke-tests the release wheel.
3. The publishing job uploads those verified files to PyPI. Confirm that both files appear on the release page,
   then install the published version in a fresh environment and exercise the quick start.
4. Create the matching `v<version>` tag and GitHub Release at the workflow's commit. Use the prepared release notes
   and attach the distributions downloaded from that workflow run's artifact; do not rebuild them for the attachment.

The workflow targets production PyPI. TestPyPI is a separate service and requires its own publisher or API token
if a maintainer chooses to rehearse publication there. A saved pending publisher alone does not create a project
or reserve its name; the first successful upload does.

See [PyPI's Trusted Publishing guide](https://docs.pypi.org/trusted-publishers/using-a-publisher/) for the authentication flow.

If a published package is wrong, yank that version on PyPI and publish the correction under a new version.
Keep existing tags; create a new tag for the corrected release. PyPI does not allow reusing a published version.
