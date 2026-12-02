# Development and documentation

This reference lists source files, contract documents, verification commands, and documentation-site settings.
It is for changes to the Inspan repository. Commands run from the repository root unless a different directory is shown.

[Overview](README.md) · [한국어](../ko/development.md) · [Full architecture](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md)

## Reference documents

| Document | Scope | Maintenance rule |
| --- | --- | --- |
| Root READMEs | Product introduction and initial setup | Keep features, commands, and limitations aligned |
| `guide/en/`, `guide/ko/` | User procedures and examples | Match filenames, topics, examples, and feature coverage |
| `docs/` | Fields, conditions, and errors | Describe the implementation; index every new contract |
| `docs/architecture.md` | Module and file responsibilities | §4 maps product and harness modules; §6 maps their source files |
| `agents/`, `adapters/` | AI behavior in an application | Role instructions and host integration; brief budgets and behavior evals |
| `tests/README.md` | Test coverage | Describe guarantees and verification limits |

Guides and the website are not included in the wheel. Core, schemas, contracts, and host instructions are bundled.
Documentation describes the current state; local work plans belong in the gitignored `TODO.md`.

## Source files by change

| Change | Start here | Contracts and verification |
| --- | --- | --- |
| CLI name, option, output | [cli/main.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/main.py), command-family module | [CLI contract](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md), `test_cli*`, documented-command checks |
| Proposal interpretation | [proposal_compiler.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/proposal_compiler.py) | [Compiler contract](https://github.com/hypeup-labs/inspan/blob/main/docs/proposal-compiler.md), references, approval, impact tests |
| Approval, journals, recovery | [approval.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/approval.py), [apply_engine.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/apply_engine.py) | [Approval](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md), [apply](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md), failure/recovery tests |
| Registration, binding, implementation | [implementation_check.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/implementation_check.py) | [Code linking](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md), Artifact, finish, coverage tests |
| Design lag | [design_lag.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/design_lag.py), [not_in_code.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/not_in_code.py) | `test_design_lag`, `test_not_in_code`, `test_lag_surfaces` |
| Generated documents | [generated_docs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/generated_docs.py) | [View contract](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md), `test_generated_docs`, `test_docs_surfaces` |
| GUI APIs and screens | [gui/server.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/server.py), `gui/static/` | [GUI guide](gui.md), Python responses, browser contract fixtures |
| Host instructions and adapters | [agents/README.md](https://github.com/hypeup-labs/inspan/blob/main/agents/README.md), [agent_adapter.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/agent_adapter.py) | Document budgets/sections and [host evals](https://github.com/hypeup-labs/inspan/blob/main/docs/evals.md) |
| Documentation site | [mkdocs.yml](https://github.com/hypeup-labs/inspan/blob/main/mkdocs.yml), [theme](https://github.com/hypeup-labs/inspan/blob/main/docs_theme/main.html), [styles](../assets/guide.css), [diagram renderer](../assets/guide.js) | Build, links, and browser checks below |

The general dependency direction is CLI/GUI → report/intake/code/ai → Core.
Semantic decisions belong to the host AI; deterministic checks belong to Core. Avoid separate approval policies in CLI or GUI.
JSON is the writable design source; Views, HTML, and reports are derived representations.

## Version management

The package version has one source: `__version__` in
[`src/inspan/__init__.py`](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/__init__.py).
Setuptools reads it when building the distribution; `inspan --version` reports the same value.

Choose a new patch version for compatible fixes, a minor version for compatible features, and a major version for breaking changes.
Each published package version is unique. The Git release tag `v<package version>` identifies its source, including its schemas.
Follow the [release procedure](https://github.com/hypeup-labs/inspan/blob/main/CONTRIBUTING.md#release-procedure) for checks and publishing.

Schema files live directly in `schemas/`. Stored records have their own `schemaVersion`, currently `0.0.1`;
package releases do not automatically change it. A different data format requires a separate compatibility and migration decision.
Historical definitions can be inspected at the corresponding Git release tag; the runtime supports only the bundled data format.

## Verification commands

From the repository root, `.venv/bin/python tools/check_harness.py` runs selected context, approval, recovery, implementation, and scan checks.
Use `--list` to inspect the scope or `--group host` to select a group. Reports stay in the Git-ignored `runs/harness-quick/` directory.

This command does not call an LLM; a pass does not prove host compliance or cover every Core path.
See [fast harness checks](https://github.com/hypeup-labs/inspan/blob/main/tests/README.md#빠른-하네스-점검) for the selected contracts and limits.

Use [CONTRIBUTING](https://github.com/hypeup-labs/inspan/blob/main/CONTRIBUTING.md) to set up the development environment.
Run individual document-test modules from `tests/`, where sibling helper imports work:

```bash
cd tests
../.venv/bin/python -m unittest test_agent_docs
```

This checks commands and links in READMEs, contracts, host instructions, and guides.
It also checks that English and Korean page sets match and that guide links to GitHub source files exist in the checkout.
It does not prove translation accuracy or visual layout.

For source changes, choose the relevant tests and required regression checks from the repository root:

```bash
.venv/bin/python -m unittest discover -s tests
node --test "src/inspan/gui/static/tests/*.test.mjs"
python tools/check_distribution.py
python tools/check_tracked.py
python tools/build_tokens.py --check
```

The full Python suite takes time. Start with affected modules; Core/schema behavior changes also require full regression coverage.
Report passed, failed, skipped, and unexecuted checks. Tests mutate temporary copies; do not change checked-in fixtures merely to
make a test pass without explaining why.

## Documentation site

### Sources and output

The site builds the Markdown guides with MkDocs' built-in theme and repository overrides.
Navigation and search are configured in `mkdocs.yml`; `docs_theme/` controls the content language, footer, and color mode.

```text
guide/
├── README.md · README.ko.md    bilingual guide indexes
├── en/                        English index and ten guides
├── ko/                        Korean index and ten guides
└── assets/                    shared styles and Mermaid initialization
mkdocs.yml                     navigation, search, build configuration
requirements-docs.txt           docs dependencies separate from runtime
docs_theme/                    content language, footer, color mode
.github/workflows/pages.yml    checks, build, Pages deployment
site/                          generated output, ignored by Git
```

Use relative Markdown links between guides. Link to contracts and source outside the site through GitHub `blob/main` URLs,
so those files remain reachable on Pages. When moving a file, update the counterpart language and incoming entry-point links.

Mermaid loads a version-pinned script from jsDelivr. Text, search, and styles are part of the build output.
If the diagram library is unavailable, the Mermaid source remains readable. Text and document links also work with JavaScript disabled.

### Local build and preview

From the repository root, create an environment for documentation. It can remain separate from the app's runtime environment.

```bash
python3 -m venv .venv-docs
.venv-docs/bin/python -m pip install -r requirements-docs.txt
.venv-docs/bin/python -m mkdocs build --strict
.venv-docs/bin/python -m mkdocs serve --dev-addr 127.0.0.1:8000
```

On PowerShell, use `.venv-docs\Scripts\python.exe`.
Stop the preview with Ctrl-C in its terminal. Do not edit `site/` directly.
Strict mode fails on warnings such as missing pages, broken internal links, and invalid internal anchors.

### GitHub Pages deployment

1. Set **Settings → Pages → Build and deployment → Source** to **GitHub Actions** in the repository.
2. Integrate the configuration and guide files into `main`.
3. Check the build and deploy jobs in **Documentation site**. It also supports manual execution on main.
4. Open the successful deployment's URL and check both languages, search, and a narrow viewport.

The configured address is [Inspan documentation](https://hypeup-labs.github.io/inspan/).
Having a workflow file is distinct from a successful deployment. Pages availability and repository settings depend on the GitHub account and plan.
For a different owner or repository, update `site_url`, `repo_url`, and the guides' GitHub source links together.

Pull requests run documentation tests and strict builds only. A main push or manual main run uploads the built artifact;
the deployment job uses the `github-pages` environment with `pages: write` and `id-token: write`.
The workflow does not commit or force-push a `gh-pages` branch.
See GitHub's [custom workflow documentation](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages)
for the deployment mechanism.

### Documentation checks

| Check | Expected result |
| --- | --- |
| English and Korean pages | Matching files, topics, commands, and limitations |
| Entry-point links | New paths reachable from READMEs and the contract index |
| Automated checks | Strict build, documented-command checks, and source-link checks pass |
| Narrow viewport | Body text fits; wide tables and diagrams can scroll |
| Browser behavior | Korean/English searches and diagrams work |

Index new contracts in [docs/README.md](https://github.com/hypeup-labs/inspan/blob/main/docs/README.md).
A successful Pages workflow does not establish that the product's full runtime suite passed;
that belongs to the separate Core contracts workflow.
