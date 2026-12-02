# Contributing to Inspan

This guide describes the local development
workflow. The repository is [hypeup-labs/inspan](https://github.com/hypeup-labs/inspan).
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
| `tools/` | CI scope selection and parallel test runner, release and distribution checks, tracked-file checks, GUI color token generation |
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

To run the full suite in separate processes while keeping each test module together:

```bash
python tools/run_ci_tests.py --workers 3 --timings tests/ci_timings.json --output runs/ci-parallel
```

Use `--workers 1` for serial execution through the same runner. Test IDs must appear exactly once;
missing or duplicate results, worker failures, and failing tests make the command fail.
Reports and worker logs are saved under the Git-ignored output directory. Choose a new output directory for each
run; existing directories are refused so old results cannot prove a new run. Timing weights affect scheduling only.

The wheel check builds from a temporary source copy, installs in a fresh virtual environment,
compares packaged code/resources, checks the MIT metadata and bundled license text, and exercises the installed CLI outside the checkout.
Use `--wheel path/to/inspan.whl` to verify an existing wheel without rebuilding it, or `--dist-dir dist` to select
the single wheel in a distribution directory. These options are mutually exclusive.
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
the license, runtime requirements, `.gitattributes`, or the Core and publishing workflows. README, guide and branding edits run the
[Pages checks](.github/workflows/pages.yml). The Core path lists are checked against
[the release gate's input list](tools/check_release_ci.py) by `test_release_ci`.

The changed paths select the Core scope:

| Scope | Checks |
| --- | --- |
| Bundled docs, agent instructions or adapter instructions only | Fast harness and document/adapter contracts, plus an installed-wheel check on Linux |
| General source or test changes | Complete suite on Linux with Python 3.10 and 3.14; native paths, encoding, filesystem and CLI checks on macOS and Windows with Python 3.14 |
| Package version, Core/code/intake/AI modules, schemas, packaging, `.gitattributes`, CI tools, shared HTTP test transport or selected persistence/portability tests; manual Core run | Complete suite on Linux, macOS and Windows with Python 3.10 and 3.14 |

The fast harness uses Python 3.10 and runs before the platform jobs. GUI tokens and browser modules run once.
Each full platform job runs three test processes and validates their combined results before checking the wheel.
Modules stay together so class and module fixtures retain their unittest lifecycle. CI saves timing reports and
worker logs even when tests fail. All six platform jobs must succeed for a release.

Core CI builds one source archive and its wheel; platform jobs install and verify that same wheel in fresh
environments. A reduced scope passing does not satisfy the six-environment release gate.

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

A maintainer chooses a new package version and merges the release commit to `main` to publish a release.
Successful full Core CI then starts the PyPI workflow automatically. Each release uses a new package version;
never replace files belonging to an already published version. A version covers the changes in that release,
rather than advancing for every commit or build.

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
3. Require successful `main` CI results covering the release's Core inputs: the fast harness, the six full
   macOS/Linux/Windows × Python 3.10/3.14 combinations, shared distribution build, and GUI checks.
   Reduced-scope runs and skipped platform jobs are not release evidence. Having a workflow file is not evidence
   that its jobs passed.
4. Check and build the distributions from the repository root:

   ```bash
   python -m pip install build twine
   release_version=$(python -c 'import runpy; print(runpy.run_path("src/inspan/__init__.py")["__version__"])')
   python -m build --outdir "dist/$release_version"
   python tools/check_distribution.py --dist-dir "dist/$release_version"
   # With a previous published release, use this instead of the check above:
   python tools/check_distribution.py --dist-dir "dist/$release_version" --upgrade-from <previous-release-tag>
   python -m twine check --strict "dist/$release_version/"*
   ```

   The version-specific output directory keeps artifacts for other releases out of the check.
   `python -m build` builds the wheel from the source archive; the verifier installs that exact wheel.
   Inspect the source archive before uploading: it must not contain tests, local experiment results or credentials.
   The distribution check installs a wheel in a fresh environment and exercises the CLI. With `--upgrade-from`, it
   creates a project with the previous wheel, upgrades in place, then validates, checks repair and applies another change.
   Compare published releases only. The distributions are built from the working tree: include needed untracked files under
   `src/`, `schemas/`, `agents/`, `adapters/` and `docs/` in the release commit and rerun the check.
5. Exercise both README quick starts and the installation/update instructions in the
   [English](guide/en/getting-started.md#install-update-and-uninstall) and
   [Korean](guide/ko/getting-started.md#설치업데이트제거) guides with the distribution being released.

### Publish through GitHub Actions

The workflow starts after a successful **Core contracts** push or manual run on `main` and checks out that run's
exact commit. It skips versions already present on PyPI. An unpublished version must have all six full platform
jobs passing before publication. Pull requests do not publish packages.

**Run workflow** on `main` remains available for a manual retry with an explicit version.

Configure a PyPI Trusted Publisher with these exact values. For the first upload, use the account's
**Publishing** page to add a pending publisher; later releases use the same publisher.

| PyPI field | Value |
| --- | --- |
| Project name | `inspan` |
| Owner | `hypeup-labs` |
| Repository | `inspan` |
| Workflow filename | `publish.yml` |
| Environment | `pypi` |

The workflow's publishing job uses the GitHub environment `pypi` and requests a short-lived OIDC token.
No PyPI API token secret is needed. The build job has no publishing permission; the publishing job downloads
the exact artifact produced by the build job and does not check out or execute project source.

1. Push the release commit with its new version to `main`. The version change selects the full Core matrix.
   After it succeeds, **Publish to PyPI** checks that exact run and commit. Missing, unfinished, unsuccessful or
   reduced-scope evidence blocks publication. If GitHub's path filter omitted the push, start
   **Actions → Core contracts → Run workflow** on `main`; a successful manual Core run also starts publication.
2. The publishing workflow checks whether the version already exists on PyPI. An existing version is skipped;
   network or invalid-response errors stop the workflow. For an unpublished version, it checks the release gate,
   builds a source archive and its wheel once, checks their contents, and verifies that wheel outside the checkout.
   A manual **Publish to PyPI → Run workflow** retry requires a version matching `src/inspan/__init__.py` and the
   latest main Core run to have completed the full matrix successfully. That tested commit must be an ancestor with unchanged
   [Core input paths](tools/check_release_ci.py); an older success cannot replace a newer failed run.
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
