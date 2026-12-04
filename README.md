<img alt="Inspan" src="https://raw.githubusercontent.com/hypeup-labs/inspan/main/assets/brand/wordmark.svg" width="320">

# Inspan

**Keep design decisions connected to code as your app changes.**

English · [한국어](https://github.com/hypeup-labs/inspan/blob/main/README.ko.md)

[Repository](https://github.com/hypeup-labs/inspan) · [Issues](https://github.com/hypeup-labs/inspan/issues)

Inspan helps AI coding tools preserve a project's design intent as it evolves.
It organizes design decisions into seven layers of JSON data, tracks dependencies,
and connects change review, approval, application, and validation.
You choose the project's language, framework, and AI coding tool.

Install from [PyPI](https://pypi.org/project/inspan/) with pip or pipx.
Check the installed package version with `inspan --version`. Stored data uses schema version `0.0.1`, independently of package releases.
Licensed under the [MIT License](https://github.com/hypeup-labs/inspan/blob/main/LICENSE).

## A small example

Suppose a task app must require a title. That rule affects the form, the API, and the tests.
Inspan stores the rule once and records which design items depend on it. When the rule changes,
Inspan identifies items to review. Your AI checks them, edits the code, and records test results.

```mermaid
flowchart LR
    Person["You explain the change"] -->|request| AI["Your AI proposes a design change"]
    AI -->|Proposal JSON| Core["Inspan checks structure and approval policy"]
    Core -->|apply when permitted| Store[".inspan/: design and history"]
    Store -->|design and impact candidates| Work["AI edits code and runs tests"]
    Work -->|record evidence| Check["Inspan shows remaining work"]
```

An impact candidate means **review this item**, not that it must change.
Inspan itself does not call an LLM, edit application code, or run your app's tests.

| Concept | Simple meaning | Task-app example |
| --- | --- | --- |
| **Node** | One design item with its own content | “A task needs a title” |
| **Edge** | A relationship between design items | The API depends on the title rule |
| **View** | A reading order for existing Nodes | A document about creating tasks |
| **Artifact** | A file registered and linked to Nodes | The API source or test file |

**Start reading:** [English guide](https://github.com/hypeup-labs/inspan/blob/main/guide/en/README.md) · [한국어 가이드](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/README.md) · [Documentation site](https://hypeup-labs.github.io/inspan/).

Follow [getting started](https://github.com/hypeup-labs/inspan/blob/main/guide/en/getting-started.md) → [workflows](https://github.com/hypeup-labs/inspan/blob/main/guide/en/workflows.md) → [Core](https://github.com/hypeup-labs/inspan/blob/main/guide/en/core.md) → [code linking](https://github.com/hypeup-labs/inspan/blob/main/guide/en/code-linking.md).
For an app that already has code, follow [starting from existing code](https://github.com/hypeup-labs/inspan/blob/main/guide/en/existing-code.md).
The [documentation index](https://github.com/hypeup-labs/inspan/blob/main/docs/README.md) holds detailed contracts, mostly in Korean.

## Large and long-running projects

In large projects, recording the relationships between requirements, modules, code, and tests
helps identify what to review when one rule changes.

In long-running projects, design intent, change history, review reasons, and test evidence stay
with the project. A new AI session or a different contributor can read that context and continue the work.

Keep the relevant design items, links, and review records up to date alongside code changes.

## Seven layers classify design decisions

| Layer | Name | Responsibility |
| --- | --- | --- |
| L0 | Foundation | Vision, concept, goals, principles |
| L1 | Domain | Workflows, roles, concepts, business rules |
| L2 | Product | Product scope, requirements, responsibilities |
| L3 | Experience & Design | User flows, UX/UI, design principles |
| L4 | System Design | System structure, data models, APIs, integrations |
| L5 | Engineering | Technology choices, environments, coding and testing rules |
| L6 | Feature Specification | Detailed behavior, exceptions, acceptance criteria |

Layers classify design. Dependencies may connect any relevant layers, and a project does not
need artificial content for every layer. Code and tests are linked as **Implementation Artifacts**.
See the [data model and relationship rules](https://github.com/hypeup-labs/inspan/blob/main/docs/contracts.md).

## Quick start

Requires **Python 3.10+**. This macOS/Linux example installs Inspan from PyPI.
Run it from the directory where you want to create `my-project`.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install inspan
inspan --version

mkdir my-project
inspan init my-project --name "My Project" --adapter codex
inspan validate --project my-project
inspan list --project my-project
```

The command is `inspan`. For Windows commands, pipx, and source or wheel installation,
see [Install and update](https://github.com/hypeup-labs/inspan/blob/main/guide/en/getting-started.md#install-update-and-uninstall). CI checks macOS, Linux, and Windows with Python 3.10 and 3.14.

The example connects Codex through `AGENTS.md` while initializing the project. Choose `--adapter claude`
for `CLAUDE.md`, or `--adapter both` to connect both tools. Existing instructions stay intact; `both` stores
one shared Inspan block in `AGENTS.md` and imports it from `CLAUDE.md`.
Omit `--adapter` to initialize without changing AI instruction files. Claude hooks require a separate
`inspan adapter install claude --hook --project my-project` command.

`init` creates an empty design store in an existing application directory. It does not impose
an application source layout and refuses to overwrite an existing `.inspan` directory.

Its `config.json` binds a built-in content schema to every type of the type catalog: L2 and L6 types
need acceptance criteria, and L1 business rules, calculations, permissions and policies have structured shapes.
See [content schemas](https://github.com/hypeup-labs/inspan/blob/main/docs/content-schemas.md#새-프로젝트의-연결).

```text
my-project/
├── ... application source and tests ...
├── AGENTS.md
├── .inspan.lock
└── .inspan/
    ├── config.json
    ├── model/{nodes,edges,views,artifacts}/
    ├── inputs/
    ├── changes/
    ├── transactions/
    ├── validations/
    └── cache/
```

**Core code, schemas, and agent instructions live in the installed Python package.**
The user's `.inspan` contains project settings, design, inputs, and history. Stores for
artifact observations, impact reviews, and Git links are created when first used.
Recovery journals in `transactions/` must be retained; they are not disposable cache files.

## Work with an AI tool

```bash
inspan agent show modeling --brief    # what a host AI reads every turn (common + role brief, 8-10 KB)
inspan agent show modeling --toc      # sections to read only when stuck: --section <id>
inspan agent show implementation --brief   # roles: interview, modeling, change-planning, implementation, scanner
# Without --brief, `agent show <role>` prints the whole role and common rules (86-124 KB): reference, not a load.

# Check the connection installed by init.
inspan adapter status codex --project my-project
inspan adapter upgrade codex --project my-project   # rewrite an unedited block for this version
inspan adapter remove codex --project my-project    # take the block out; your own text stays
```

For a project already initialized without an adapter, run
`inspan adapter install codex --project my-project` instead of running `init` again.
Start or reload the AI session at the application root after connecting it.

`agent show` returns common rules and role instructions; `--brief` is the default load the
adapter block points at. Your current AI tool reads files,
asks questions, and makes semantic judgments. Interview clarifies intent from conversation,
existing files, or both; **Modeling structures that intent and writes a Proposal**.
Other AI tools can use the same instructions. [Agent roles](https://github.com/hypeup-labs/inspan/blob/main/agents/README.md) · [Adapter setup](https://github.com/hypeup-labs/inspan/blob/main/docs/ai-adapters.md)

```text
Conversation / files → Interview → Modeling → Proposal JSON
                                                   ↓
                                         compile → ChangeSet
                                                   ↓
                          Change Planning → prepare → required approval
                                                   ↓
                                      apply → structural validation / history
                                                   ↓
                       Implementation → code changes / tests / impact reports
```

`compile` and `prepare` leave the design model unchanged. `apply` performs the JSON changes.
Application code edits and test execution belong to the host AI's implementation workflow,
which is separate from the Core's JSON transaction.
See the [application commands and approval format](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md#제안부터-적용까지).

The default approval mode is **Balanced**: draft edits and additions that lose no content can proceed automatically
when no impact or risk review is required; important changes require approval.
Strict requires explicit approval, while Autonomous applies within configured limits.
All modes evaluate affected layers, risk rules, and operation-specific approval requirements.
See the [exact approval rules](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md#승인-평가).

For a first project, `--preset lite` enables code-link checks with a mostly Balanced policy.
`greenfield` allows more implementation-layer changes automatically. `loop` adds eligible changes to a review queue
after applying them. Loop mode and AI decision mode require the person's terminal approval to enable.

AI decision mode records reasons and evidence. Its `standard` scope keeps protected decisions with the person;
explicitly enabling `all` delegates those approvals to the AI too. Read the exact conditions before choosing a mode.

<details>
<summary>Preset details, deferred review, and AI decision mode</summary>

`init --mode` picks one mode for every layer. For a new app, `init --preset greenfield` instead starts with
L0 Strict, L1–L2 Balanced and L3–L6 Autonomous. A change that touches only L3–L6 follows Autonomous, so no Balanced
review reason applies: creating confirmed Edges, lifecycle transitions, edits to review or approved Nodes, impact
candidates left to review, Edge updates and View or Artifact changes all apply without approval.

Only explicit risks (such as destructive changes, which include rewiring an Edge's endpoints or type) and repairs still need
approval there. Any later Config change needs explicit approval (L0 is Strict, and weakening approval is
destructive). Setting the same policy later on a default project takes one approval, which choosing the preset
at init avoids.

Both presets (`greenfield`, `lite`) also start a managed project (`implementation.managed`): every
code file is registered and bound to the Node it implements or verifies, and `init` and `change` print the next commands.
Both also append Inspan's runtime entries to `.gitignore`.

For an unattended AI loop, `init --preset loop` is greenfield plus deferred review (`approval.deferReview`): a change
that would wait for approval is applied at once and waits in a review queue the person accepts or rolls back later
(`inspan change-review`, the GUI pending card); strict layers, Config, split/merge, repairs, a full queue, and
destructive changes and rule changes (`destructive: block`) still wait.

It also issues hashed Node keys, retries a busy
store for 15 seconds (`ai.writeWait`) and, inside a Git worktree, writes the CI workflow of the merge gate
(`inspan guard ci`). The person runs it at their own terminal (a shell that is not one is refused), and
`inspan config loop-mode on|off` turns it on or off with the person's approval at their terminal.
See [start presets](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md#시작-프리셋) and [deferred review](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md#사후-검토-loop-모드).

`inspan config ai-decides on` enables AI decisions at the person's terminal. The default scope, `standard`, keeps
protected decisions such as important values, Config, repair and erasure with the person. To delegate those too,
the person explicitly runs `inspan config ai-decides on --scope all`. Each AI approval records `ai:<name>`, reason,
evidence and its scope; inspect them with `inspan decisions`.

Open-items distinguishes actionable work from unread AI activity.
Routine notifications are summarized; the full audit trail remains available. The full scope retains integrity checks and explicit
rejections, and does not let an AI pretend the person acknowledged a decision. See [AI decision mode](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md#ai-결정-모드).

Values marked important (`content.x-important`) require explicit approval in both scopes. A kept value is recorded
and remains visible until resolved (`inspan important --unresolved`, open-items `important`).
See [important values](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md#중요-값과-유지-기록-important).

</details>

## Your first applied change

From the project root, these commands take a ready Proposal (written by Modeling) through
compile → prepare → approve → apply. The compiler refuses a Proposal with unanswered blocking questions.

```bash
inspan compile proposal.json --out plan.json
inspan prepare plan.json --out prepared.json
inspan approve prepared.json --by "Your name" --out approval.json
inspan apply prepared.json --approval approval.json
inspan log --limit 1
```

`compile` and `prepare` do not modify the JSON model: besides the two output files they only create the
runtime lock file `.inspan.lock` next to `.inspan`, which stays after the command ends (add it to
`.gitignore`). `prepared.json` shows the affected Nodes, impact
candidates and `approvalRequirement`, which says whether approval is required.

`approve` writes an approval record bound to the request's `requestHash` after you have read `prepared.json`;
it is your decision, not an automatic step. In your own terminal, `inspan apply prepared.json --approve` does both in
one command: it asks your name and `yes <hash8>`, writes `approval.json` next to `prepared.json`, then applies.

`apply` performs the JSON change under a recovery journal and
`log` shows the committed ChangeSet. Rerun `inspan quality` to see which new relationships are still `suggested`.

For fewer steps, start with `inspan init --preset lite` (L0 strict, every other layer balanced, implementation-check
findings as warnings, and the runtime entries appended to `.gitignore`) and run each change in one command:

```bash
inspan change design/task-list.proposal.json
```

`change` runs validate-proposal → compile → prepare, keeps `design/task-list.plan.json` and `.prepared.json`, and applies
when no approval is required. When approval is required it stops with exit code 4 and prints the exact `approve` and
`apply` commands.

When the code already matches the new design, `--observe` records the observations of the related
files right after the apply. See the [lite workflow](https://github.com/hypeup-labs/inspan/blob/main/docs/lite-workflow.md) (Korean).

## What you can inspect

```bash
inspan context
inspan context --task "Assign work managers per team"
inspan open-items --summary
inspan gui
```

These show the design context, remaining work, and a local view for people. `--task` has the Core pick the Nodes a
task text is about and print them with their content: the design an AI follows for that task, ahead of repo docs.

The GUI can prepare relationship-review batches, decide pending requests, and review deferred changes.
It does not edit Node content. `--read-only` disables decision and batch writes; document export remains available.

<details>
<summary>Capabilities, limits, and Git commands</summary>

| Area | Implemented |
| --- | --- |
| Design model | Nodes, Edges, Views, Artifacts, Config; queries, search, references, impact analysis |
| Safe changes | Proposal compilation, approval policy, revision/hash conflict checks, journals and interruption recovery; optional deferred review (loop mode: apply now, review later) |
| Broken records | Files broken outside Core: `inspan repair --check` explains each, `inspan repair --all` restores the journaled versions in one ChangeSet approved under the project's policy |
| Traceability | History, diffs, compensating rollback, trash and selective restore, scoped permanent deletion, split/merge reference reassignment; ticket links (`externalRefs`, `inspan log --ref JIRA-123`) and a JSON Lines feed for a search index or RAG store (`inspan export --since <cursor>`, with delete and erase tombstones) |
| Validation | Schema and graph checks, built-in Content Schema selection, design quality warnings; recorded contradictions between sources (`x-conflicts`) stay open until a decision is recorded |
| Implementation links | Artifact file observations and freshness tracking for impact and verification reports; per-line rule checks (`content.checks`, `inspan rules --check`); code-only fixes (`inspan fix`) |
| Open items | `inspan open-items`: what the project still owes after its changes (open ledger questions, impact reviews, file observations, design lag (identifiers a Node states that the code dropped; only a Proposal clears it), generated documents that are not their View's rendering, implementation checks, the code coverage of a managed project, rule-check hits, open conflicts, suggested Edges, deferred reviews, prepared changes nobody applied), each with its next command and who decides, large categories folded, `--summary` for counts, gate status and a few lines; `--fail-on` as a gate: `loop` (what `finish` checks), `merge` (CI), and `--baseline` so a loop fails only on items it added |
| Git associations | Local status, existing commit links, immutable records and history evidence rechecks; an opt-in merge guard (`inspan guard install`: Git post-merge and post-commit hooks, the latter for merge commits only) and a CI check (`inspan guard ci`: `inspan validate --fail-on error` and, in a managed project, the merge gate `inspan open-items --fail-on merge --no-ledger`; `init --preset loop` writes it) for Node keys two branches both issued, repaired by an approved rekey |
| AI workflow | Common rules, five roles, Codex/Claude Code/Cursor/Gemini CLI/Copilot adapters, project guidance queries |

Use the [intake CLI](https://github.com/hypeup-labs/inspan/blob/main/docs/intake.md) to carry files, explicit choices and unresolved questions into Modeling.

Export current Views with `inspan render <view-id> --format html --out design.html`
or the default Markdown format. See the [renderer contract](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md). A repository document registered as a View's
generated document (an Artifact marker, reviewed on approval) is written again by `inspan render --doc PATH`; open-items `docs` lists
one that is stale or edited by hand.

**Graph GUI:** `inspan gui` (Connections, Overview, Structure, business steps, Documents with View documents and the design-status report, the review queue for
suggested Edges and a card for prepared requests waiting for approval) is implemented. By default the Review tab also prepares the decisions you picked as a batch
(the server runs compile and prepare only) and records defers under `design/gui/`; `inspan gui --read-only` serves
without these writes.

The batch card gives one terminal line to copy that approves and applies it (the two separate steps are under "Step by step"); a batch is approved and applied in the terminal.

A request waiting in `design/` (for example from a host AI's `inspan change`) can be reviewed in the pending card and approved and applied,
or rejected, by the person in the page (`approvedVia: gui`); erasures and repairs stay in the terminal.

The GUI does not edit Nodes. `inspan scan` inventories an existing application for the
Scanner role ([contract](https://github.com/hypeup-labs/inspan/blob/main/docs/scanner.md)).

Structural validation does not establish semantic correctness or passing application tests.
Fresh AI session behavior is measured by the [host behavior evals](https://github.com/hypeup-labs/inspan/blob/main/docs/evals.md). Results and transcripts stay in local output folders;
claims about host behavior need evidence from the relevant run, not reference replays or unit-test results.

In a project that is already a Git working tree (and with Git installed), associate an already applied
ChangeSet with a local commit. `init` does not create a repository; outside a working tree `git status`
returns `status: not_available` with `NOT_GIT_WORKTREE` and exit code 0.

```bash
inspan git status
inspan git record chg_YOUR_CHANGE_ID --commit HEAD --actor "Your name"
inspan git links chg_YOUR_CHANGE_ID
inspan git links --node n_YOUR_NODE_ID
inspan trace chg_YOUR_CHANGE_ID --git
```

Replace the placeholder IDs with the IDs returned by `apply` and `list`. A busy project can be awaited with the
global `--wait SECONDS` option (commands that only read the store wait 10 seconds by default). Git links preserve completed Core history;
they do not create commits or approve implementation. See the [Git contract](https://github.com/hypeup-labs/inspan/blob/main/docs/git-integration.md).

</details>

## Documentation and contributing

Read the overview in [English](https://github.com/hypeup-labs/inspan/blob/main/guide/en/README.md) or [한국어](https://github.com/hypeup-labs/inspan/blob/main/guide/ko/README.md), or open a topic directly:

| Guide | What it covers |
| --- | --- |
| [Getting started](https://github.com/hypeup-labs/inspan/blob/main/guide/en/getting-started.md) | Installation, AI setup, and a first change |
| [Choose a workflow](https://github.com/hypeup-labs/inspan/blob/main/guide/en/workflows.md) | Starting paths, new-app presets, approval, and draft review |
| [Start from existing code](https://github.com/hypeup-labs/inspan/blob/main/guide/en/existing-code.md) | Initial scans, batches, design registration, and cautions |
| [Review scanned design](https://github.com/hypeup-labs/inspan/blob/main/guide/en/scan-workflow.md) | Skeleton, estimate questions, answers, draft settlement and migration cutover |
| [Core and architecture](https://github.com/hypeup-labs/inspan/blob/main/guide/en/core.md) | The model, approval, application, and recovery |
| [Code linking and completion](https://github.com/hypeup-labs/inspan/blob/main/guide/en/code-linking.md) | File bindings, observations, one real test run for explicit related changes, and completion gates |
| [Generated documents](https://github.com/hypeup-labs/inspan/blob/main/guide/en/generated-docs.md) | Rendering documents from the model and keeping them current |
| [Local GUI](https://github.com/hypeup-labs/inspan/blob/main/guide/en/gui.md) | Browsing design and reviewing decisions |
| [Delegating work](https://github.com/hypeup-labs/inspan/blob/main/guide/en/delegation.md) | Coordinating AI workers and checking their results |
| [Development and publishing](https://github.com/hypeup-labs/inspan/blob/main/guide/en/development.md) | Implementation files, tests, and documentation site maintenance |

- [GitHub Pages documentation](https://hypeup-labs.github.io/inspan/): the same guides with search, contents, diagrams, and language navigation
- [Documentation site maintenance](https://github.com/hypeup-labs/inspan/blob/main/guide/en/development.md#documentation-site): local build, checks, and GitHub Actions deployment

- [Install and update](https://github.com/hypeup-labs/inspan/blob/main/guide/en/getting-started.md#install-update-and-uninstall): installing, updating and what an update keeps
- [Documentation index](https://github.com/hypeup-labs/inspan/blob/main/docs/README.md): CLI, data and execution contracts, agents
- [Contributing](https://github.com/hypeup-labs/inspan/blob/main/CONTRIBUTING.md): setup, source layout, test commands, change expectations
- [Releases](https://github.com/hypeup-labs/inspan/releases): release notes, newest release first

Detailed contract documents are mostly in Korean; common agent instructions are in English.
