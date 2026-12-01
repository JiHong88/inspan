# From installation to a first change

This walkthrough creates an empty app directory, applies one design change, and records its implementation and test results.
You need Python 3.10 or later, a local Inspan checkout, and an AI session that can read and edit your app's files.
For an app that already has code, use [Starting from existing code](existing-code.md).

[Overview](README.md) · [한국어](../ko/getting-started.md) · [Understand the Core](core.md)

## Installation and application directory

The Inspan checkout contains the tool's source. Your application's directory receives its own `.inspan/` design store.
Start these commands in a downloaded Inspan checkout.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
inspan --help

mkdir ../my-app
inspan init ../my-app --name "My App" --preset lite
cd ../my-app
inspan validate
inspan context --summary
```

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`.
For other installation methods and package maintenance, see [Install, update, and uninstall](#install-update-and-uninstall).

`init` chooses neither an application language nor a framework, and does not initialize Git.
It refuses to overwrite an existing `.inspan/`. Create the app directory first.
Use `--project PATH` when running a command outside the target application.

## Settings used in this example

The commands use `lite`. Compare other presets in [Workflows](workflows.md) before choosing a different initial policy.

| Setting | Default | What it means |
| --- | --- | --- |
| Approval | L0 strict, L1–L6 balanced | Limited draft additions and edits can apply automatically; approval conditions still stop a request |
| Implementation findings | `implementation.findings: warn` | A warning in implementation-check can still count as remaining work |
| Managed scope | `implementation.managed.roots: ["."]` | Code in scope must be registered and connected to Nodes |
| Git exclusions | Locks, caches, temporary paths | Missing entries are added to `.gitignore` |

For an existing app whose code is not ready for comprehensive linking, start with default init and use
[Starting from existing code](existing-code.md) and [incremental intake](https://github.com/JiHong88/inspan/blob/main/docs/intake.md).
Managed behavior is determined by configuration, not by the name of a workflow. Enabling it later requires a Config
Proposal approved under the current policy.

## Design context and Proposal input

```bash
inspan adapter install codex
inspan adapter status codex
inspan agent show modeling --brief
inspan context --task "Require a title when saving a task"
inspan types
inspan schema proposal --example
```

The Codex adapter is optional. Other host integrations are documented in the [AI adapter contract](https://github.com/JiHong88/inspan/blob/main/docs/ai-adapters.md).
Reading a role's instructions does not authorize application or approval of a change.
Read the relevant policy bodies at the start of each new task; `--summary` is for later state checks in the same work.

Read the Node states in the context output. An `estimate` is a draft with an unanswered assumption; the AI reports
that question instead of changing code to enforce it. [Answering questions](scan-workflow.md) describes how to resolve it.

Give the AI the intended behavior and what must be checked:

> Model the rule that a task cannot be saved with an empty title. Read the existing design and rules first.
> Write the necessary Nodes and relationships as a Proposal. After application, connect the form and API behavior
> and the test for an empty title.

The AI checks each Node type's content shape and writes a work file such as `design/title-required.proposal.json`.
L2 and L6 types require content such as acceptance criteria; empty objects are insufficient.
The schema example explains the Proposal format. It does not decide the application's requirements.

## Validation and application

Run these commands after the AI has prepared the actual file:

```bash
inspan validate-proposal design/title-required.proposal.json
inspan change design/title-required.proposal.json
```

| Exit | Meaning | Next action |
| --- | --- | --- |
| 0 | Applied | Read the ChangeSet ID and next commands |
| 4 | Awaiting approval | Follow the printed decision route: a person through the terminal/GUI, or an authorized AI with reason and evidence |
| 1 | Proposal error | Correct the reported field, reference, or content |
| 2 | Compile, prepare, apply, or work-file error | Follow the specific error and resumption instructions |
| 5 | Applied, with some failed observations | Investigate observations without repeating the applied change |

Under the default person decider, the AI does not manufacture a person's approval.
A changed request hash requires renewed review. A rejected request needs a new Proposal name;
`--replace` does not overwrite rejection records.

Use `change --observe` only when the code already matches the design. Otherwise implement after application,
then observe. Re-observing an unchanged file under new design context can require supporting evidence.

## Implementation and test results

After the AI edits application code and tests, run the first `finish`. Replace `<chg>` with the actual applied ID.

```bash
inspan finish <chg>
```

When a connection is ambiguous, the result is `needs_binding` with the next command.
Use `--bind PATH=KEY` to identify a file's Node and `--file PATH` to limit scope when other tasks share the checkout.
After the first call reaches `observed`, execute the application's tests and record the result.

This example is for an app using Python unittest. Substitute its actual test tool and paths.
Pass the real exit code of the immediately preceding test process to `--ran`.

```bash
python -m unittest discover -s tests > design/test.out 2>&1
inspan finish <chg> --ran $? --output design/test.out -- python -m unittest discover -s tests
inspan open-items --summary
inspan open-items --fail-on loop
```

In PowerShell, use `$LASTEXITCODE` instead of `$?` for the process exit code.
If inputs change during testing, observe the final files and rerun tests.
Handle stale [generated documents](generated-docs.md) and identifiers removed from code through the
[design-lag procedure](code-linking.md).

Applying a creation Proposal leaves its Nodes in `draft`, even when a person approved the request.
`finish` checks implementation handoff; it does not promote those Nodes. Read the `drafts` output and use the
[draft settlement procedure](scan-workflow.md) when their content is ready for review.

## Resuming and diagnosing a stopped step

```bash
inspan context --summary
inspan open-items --summary
inspan log
```

These commands show the current design, unresolved work, and applied changes for the next session.
Interpret `done`, `scopeGate`, `projectGate`, and unexecuted tests together. For visual review, see the [GUI guide](gui.md).

| Problem | First check |
| --- | --- |
| `inspan` is not found | Activate the environment where it was installed |
| The wrong app's design appears | Check the current directory and `--project` |
| `STORE_BUSY` | Wait for the other write operation, then retry |
| An unfinished transaction | Follow recovery instructions; retain the journal |
| Application refused after approval | Check request hash, model changes, and rejection records |
| Completion gate failed | Follow the failing category's next command; hiding warnings does not complete work |

The [CLI contract](https://github.com/JiHong88/inspan/blob/main/docs/cli.md) lists all options. The [Core guide](core.md) explains approval and recovery.

## Install, update, and uninstall

Install from a local checkout or a built wheel. Python 3.10 or later is required; the installer adds
`jsonschema` and `rfc3339-validator`. For an installation separate from your application and the editable checkout:

```bash
python3 -m venv ~/.venvs/inspan
~/.venvs/inspan/bin/python -m pip install /path/to/inspan
~/.venvs/inspan/bin/inspan --version
```

On Windows, use `%USERPROFILE%\.venvs\inspan\Scripts\python.exe` and `inspan.exe` in the same directory.
Alternatively, `pipx install /path/to/inspan` creates an isolated environment and adds `inspan` to PATH.
To install a wheel, activate the intended environment, then run:

```bash
python -m pip wheel /path/to/inspan --no-deps --wheel-dir dist
python -m pip install dist/inspan-*.whl
inspan --version
inspan agent show modeling --brief
```

The wheel includes schemas, agent instructions, adapter rules and contract documents, so the installed command
works outside the checkout. Initialize each application's design store separately with `inspan init`.

Before updating, finish an interrupted apply or recover it with `inspan recover`. In the environment where
Inspan is installed, use the command that matches your installation:

```bash
python -m pip install /path/to/newer/inspan
# A rebuilt wheel with the same package version:
python -m pip install --force-reinstall --no-deps dist/inspan-*.whl
# For a pipx installation:
pipx upgrade inspan
```

An update keeps each application's `.inspan/` config, model, history and recovery journals. Validate each project afterwards:

```bash
inspan --project /path/to/app validate
inspan --project /path/to/app repair --check
```

Prepare and approve pending requests again with the updated build: a request prepared by another build may be refused
with `PRECONDITION_CONFLICT`. Stored records use `schemaVersion: "0.0.1"`; updating the package does not migrate them.

Every installation writing the same project must support the fields it uses, including scan estimates, skeletons,
draft holds and migration audits. Matching package version numbers alone do not establish that compatibility.
See the [data contract](https://github.com/JiHong88/inspan/blob/main/docs/contracts.md#식별자-및-버전) and
[scan compatibility](https://github.com/JiHong88/inspan/blob/main/docs/scan-workflow.md#6-저장호환성구현-경계).

To remove the program, run `python -m pip uninstall inspan` in its environment, or `pipx uninstall inspan`.
This leaves each application's `.inspan/` directory and `.inspan.lock` in place; removing the program does not erase its design history.
