# Core: model data and change processing

This page describes model records, the Proposal-to-Apply process, approval policy, and recovery.
The examples assume an application initialized with Inspan and its `.inspan/` directory.
For installation and initialization, see [getting started](getting-started.md).

[Overview](README.md) · [한국어](../ko/core.md) · [Getting started](getting-started.md) · [Full file map](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md)

## Contents

- [Responsibilities](#responsibilities)
- [Model records](#model-records)
- [Layers](#layers)
- [Change processing](#change-processing)
- [Approval policy](#approval-policy)
- [Interruptions and recovery](#interruptions-and-recovery)
- [Project and package paths](#project-and-package-paths)
- [Implementation entry points](#implementation-entry-points)
- [Validation results](#validation-results)

## Responsibilities

Suppose your task app requires a title. When another session changes the save API, it needs to find that rule.
Inspan stores it as JSON in `.inspan/`, along with relationships showing which screens, APIs, and specifications depend on it.

When a rule changes, Core uses those relationships to list dependent design items for review.
The host AI assesses each candidate, edits application code, and executes tests.

| Participant | Responsibility |
| --- | --- |
| Person | Decide desired behavior, important values, and decisions required by policy |
| Host AI | Interpret requests, propose design, assess impact, edit code, execute tests |
| Core | Validate structure, calculate approval requirements, store design, record history and evidence |

The Core does not call an LLM. CLI and local GUI use the same Core functions.

## Model records

| Term | Meaning | Example | Store directory |
| --- | --- | --- | --- |
| Node | One design item and its content | A title is required | `model/nodes/` |
| Edge | A relationship between Nodes | Save API depends on the title rule | `model/edges/` |
| View | A reading order over existing Nodes | Create-task documentation | `model/views/` |
| Artifact | An application file connected to design | API source and tests | `model/artifacts/` |

Paths in this diagram are illustrative.

```mermaid
flowchart TD
    API["Node: save API"] -->|"Edge: depends_on"| Rule["Node: required title"]
    View["View: create-task document"] -->|references Node ID| API
    View -->|references Node ID| Rule
    Source["Artifact: src/tasks.py"] -->|"binding: implements"| API
    Test["Artifact: tests/test_tasks.py"] -->|"binding: verifies"| API
```

Edges connect Nodes; bindings connect files to Nodes. A View stores references to existing Nodes.
The next render reads the current Nodes. Its `nodeIds` list is explicit: newly created Nodes do not appear automatically.

A Node has a permanent ID (`n_…`), a readable key such as `DOM-003`, `content`, and a `revision`.
Its `lifecycle` records `draft`, `review`, `approved`, or `deprecated`. Execution approval is recorded separately
on a prepared change request; setting a Node to `approved` does not authorize another change.
Reports also derive `standing` from lifecycle and open `x-inferred` questions:

| Standing | Condition | How to use it |
| --- | --- | --- |
| `confirmed` | Lifecycle is review or approved | Read as reviewed design |
| `draft` | Draft Node without open inferred questions | Review or settle the draft |
| `estimate` | Draft Node with open inferred questions | Read the questions before relying on the inferred content |
| `deprecated` | Lifecycle is deprecated | Read as retired design |

Blocking model questions appear in `questions`; non-blocking ones appear in `estimates`.
[Scan and settlement](scan-workflow.md) explains how to answer them with `inspan answers`.

See [data contracts](https://github.com/hypeup-labs/inspan/blob/main/docs/contracts.md) for fields and relationships and [content schemas](https://github.com/hypeup-labs/inspan/blob/main/docs/content-schemas.md) for content shapes.

## Layers

| Layer | Question | Task-app example |
| --- | --- | --- |
| L0 Foundation | Why build it? | Help people remember work |
| L1 Domain | What are the business rules? | Every task needs a title |
| L2 Product | What capabilities exist? | Create and complete tasks |
| L3 Experience & Design | How does a person use it? | Show an error below an empty title |
| L4 System Design | How do system parts connect? | Define create-API requests and responses |
| L5 Engineering | Which development rules apply? | Input validation and testing conventions |
| L6 Feature Specification | Exactly what happens and when? | Reject saving with an empty title |

Do not invent content to fill every layer. Layers classify design and participate in approval policy; relationships can cross layers.
The [type catalog](https://github.com/hypeup-labs/inspan/blob/main/schemas/type-catalog.json) lists recommended types. New projects bind built-in content schemas,
including required acceptance criteria for L2 and L6.

## Change processing

For the request “Make task titles required,” the default person-decider flow is:

```mermaid
sequenceDiagram
    actor Person
    participant AI as Host AI
    participant CLI
    participant Core
    participant Store as Design store
    Person->>AI: Require a task title
    AI->>AI: Read design and write Proposal
    AI->>CLI: inspan change proposal.json
    CLI->>Core: Validate, compile, prepare
    Core-->>CLI: Impact candidates and approval requirements
    alt Approval required
        CLI-->>Person: Request and next command
        Person->>CLI: Review and approve
    else Policy permits application
        CLI->>Core: Continue
    end
    CLI->>Core: Apply
    Core->>Store: Recheck, journal, write JSON
    Core-->>AI: ChangeSet ID and next work
    AI->>AI: Edit code and execute tests
    AI->>CLI: Record links, observations, and results
```

| Stage | Plain meaning | Result | Changes model JSON? |
| --- | --- | --- | --- |
| Proposal | Here is the intended change | Proposed JSON written by the AI | No |
| compile | Turn intent into operations | An unapplied ChangeSet | No |
| prepare | Calculate conditions against the current model | Impact, risk, approval requirements, `requestHash` | No |
| approve | Authorize this specific request | A decision tied to the request hash | No |
| apply | Store the checked change | Model JSON, history, recovery journal | Yes |
| Implement and verify | Bring app code into agreement | Links, observations, tests, impact reviews | Additional links use separate changes |

`inspan change` combines validation, compilation, preparation, and application where permitted.
It exits with code 4 when approval is required. Follow its printed continuation commands.
[Getting started](getting-started.md) demonstrates the workflow.

Draft Nodes appear in the `drafts` category of `open-items`. Promoted, deprecated, and deleted Nodes leave that category.
A validly held draft stays visible as `held` and does not fail the drafts gate.
By default, an unsettled draft becomes due after more than 20 committed ChangeSets; due drafts fail the merge gate.

`finish` reports drafts associated with the task as follow-up work. Use a `settle` input with `inspan answers` to prepare
promotion, deprecation, trash, or hold operations. See [draft states and settlement](scan-workflow.md).

An Edge's `from` depends on its `to`. When the target rule changes, confirmed relationships identify dependent review candidates.
`related_to` does not propagate impact; `watchPaths` narrows the first connection to relevant content paths.
Confirming an existing suggested relationship can add its source as a review candidate without propagating that confirmation to dependents.
The [impact contract](https://github.com/hypeup-labs/inspan/blob/main/docs/impact-review.md) defines the exact candidate and disposition rules.

## Approval policy

The Core first calculates whether approval is needed, then checks who may decide and how.

| Mode | Meaning |
| --- | --- |
| Strict | Require explicit approval |
| Balanced | Allow limited additions and draft edits; require approval when review conditions apply |
| Autonomous | Allow changes within configured scope, while still evaluating explicit risks and operation-specific requirements |

Core uses the strictest approval mode among affected layers. Artifact changes also consider linked Nodes.
Config changes are evaluated under the policy stored before the change.

| Setting | Controls | Remaining constraints |
| --- | --- | --- |
| Layer modes | Which changes require approval | Explicit risks and operation-specific rules also apply |
| Deferred review / loop | Whether eligible changes apply before review | Strict, Config, repair, and other blocking conditions still stop them |
| AI decider and scope | Who makes required decisions with reason and evidence | `standard` keeps protected approvals with a person; `all` delegates them to AI and retains integrity checks |

A person approves enabling loop or AI decision mode in their own terminal.
Read AI decisions with `inspan decisions` and deferred reviews with `inspan change-review`.

`content.x-important` marks important values. Under `standard`, changes to them, skeleton changes and removal
of human-owned inferred questions require the person's approval. Under effective `all`, an AI may approve with
its own identity, reason and evidence. The person enables full scope with `inspan config ai-decides on --scope all`;
the new scope cannot approve its own activation. Human acknowledgement and explicit rejections remain separate.

Keeping a design term after removing its spelling from code uses a Proposal for `content.x-notInCode` and follows normal policy.
An AI-approved retention appears as `design kept` in the decision feed.

Approval is bound to `requestHash`. Preparation does not freeze the model. Before application, the Core re-evaluates the request
against the current state. See [approval policy](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md) and [Apply Engine](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md).

## Interruptions and recovery

Before changing files, the Core writes before/after information to a recovery journal.
The journal reaches `committed` only after application and result validation.
Normal commands detect unfinished operations and require recovery.

| Situation | Response |
| --- | --- |
| Another operation holds the store | Retry after `STORE_BUSY`, following the command's wait instructions |
| The model changes after preparation | Resolve conflict and recompile or prepare again |
| Application is interrupted | Use `recover` for the unfinished journal |
| A committed change needs undoing | Prepare a compensating change through `rollback` |
| Model records are damaged outside Core | Diagnose with `repair --check`; follow the approval route for the effective decider and scope |
| Post-apply observation partly fails | Exit 5; application remains committed, so investigate the observation failures |

Recovery handles unfinished execution; rollback handles committed changes. Erasure has its own journal.
These operations concern design data. They do not restore application source, databases, or external test environments.
See [recovery](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md), [rollback](https://github.com/hypeup-labs/inspan/blob/main/docs/rollback.md), [repair](https://github.com/hypeup-labs/inspan/blob/main/docs/repair.md), and
[deletion and restoration](https://github.com/hypeup-labs/inspan/blob/main/docs/node-restructuring.md).

Rejections remain recorded. For `NAME.prepared.json`, the decision slot is `NAME.approval.json`.
A rejection there prevents application of that named request. Prepare a new Proposal name to propose again.

## Project and package paths

The application's main store paths are below. Some directories appear on first use.

```text
my-app/
├── src/ · tests/                application layout chosen by the user
├── design/                     proposals, prepared requests, decisions, GUI work
├── .inspan.lock                 store access lock
└── .inspan/
    ├── config.json             project settings
    ├── model/                  nodes · edges · views · artifacts
    ├── changes/                applied history
    ├── transactions/           recovery journals
    ├── validations/            structural validation at application
    ├── reviews/                impact review decisions
    ├── artifact-observations/  file bytes and design context
    ├── test-runs/              externally executed test results
    ├── git-links/              existing commit / ChangeSet associations
    ├── audits/                 migration audit samples and verdicts
    └── cache/                  derived indexes and draft-age calculations
```

`transactions/` is not a cache. Change design through Proposals and Core commands, not direct JSON editing.
Git is optional for design changes, but checks that depend on Git history have reduced or unavailable coverage without it.

| Inspan package | Responsibility | Connects to |
| --- | --- | --- |
| `cli/` | Parse commands and call APIs | All feature entry points |
| `gui/` | Local HTTP server and browser UI | Core, reports, static modules |
| `core/` | Model, validation, proposals, approval, application, recovery | Schemas and design store |
| `code/` | Source, tests, Git, and design links | Core and implementation checks |
| `intake/` | Input documents and bulk-input ledgers | Scanning and modeling |
| `ai/` | Role context, adapters, edit notifications | Host AI instructions |
| `report/` | Views, reports, remaining work | Core and code evidence |

Packages live under `src/inspan/`. The general dependency direction is CLI/GUI → report/intake/code/ai → Core.
The [architecture map](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md) explains local imports and exceptions.
Root `schemas/`, `agents/`, `adapters/`, and `docs/` ship with the Python package. Guides are read from the checkout or Pages site.

## Implementation entry points

| Change | Entry file / API | Also check |
| --- | --- | --- |
| CLI command or option | [cli/main.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/main.py), `main` | Command-family module, [CLI contract](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md), `test_cli*` |
| Proposal operations | [proposal_compiler.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/proposal_compiler.py), `compile_proposal` | `validate_proposal.py`, [compiler contract](https://github.com/hypeup-labs/inspan/blob/main/docs/proposal-compiler.md), IDs and references |
| Approval rules | [approval.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/approval.py), `approval_requirement` | `apply_engine.approval_for`, CLI and GUI effects |
| Prepare, apply, recover | [apply_engine.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/apply_engine.py), `prepare_apply`, `apply_changeset`, `recover_transaction` | Hashes, journals, conflicts, [apply contract](https://github.com/hypeup-labs/inspan/blob/main/docs/apply-engine.md) |
| Store reads and locks | [model_store.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/model_store.py), `project_access` | Query functions and all store access |
| Content validation | [content_validation.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/content_validation.py), `ContentValidator` | Schemas, initialization, existing models |
| Implementation and coverage | [implementation_check.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/implementation_check.py) | Artifacts, observations, [code contract](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md) |
| Finish a task | [cli/finish.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/finish.py), `run` | `cli/fix.py`, `report/scope_gate.py` |
| Remaining-work reports | [open_items.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/open_items.py), `open_items` | GUI, CI, finish consumers |
| AI decision records | [ai_decisions.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/ai_decisions.py), `effective_decider`, `decision_feed` | Approval, observations, review records |
| Host instructions | [agents/README.md](https://github.com/hypeup-labs/inspan/blob/main/agents/README.md), [agent_adapter.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/agent_adapter.py) | Briefs, adapters, [behavior evals](https://github.com/hypeup-labs/inspan/blob/main/docs/evals.md) |
| GUI or rendered views | [GUI guide](gui.md), [view_renderer.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/view_renderer.py) | Response contracts and [rendering contract](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md) |
| Generated documents | [generated_docs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/generated_docs.py), `write_generated_docs` | Marker Artifacts, docs gate, [generated-doc guide](generated-docs.md) |

Keep contract docs, architecture, and both language guides aligned with behavior changes.
Package versions follow the [release procedure](https://github.com/hypeup-labs/inspan/blob/main/CONTRIBUTING.md#release-procedure).
Stored data uses `schemaVersion: "0.0.1"` independently; schema files live directly in `schemas/`.

## Validation results

| Result | Establishes | Still needs separate judgment |
| --- | --- | --- |
| Structural validation passed | JSON shapes, references, relationship rules | Whether design matches intent |
| Observation `current` | Recorded bytes and design context match | Whether the code implements the design correctly |
| Test run recorded | A session's reported result and its evidence | Actual execution and coverage |
| Git association | Attribution of a design change to an existing commit | Runtime correctness |
| `finish` reports `done` | This task's implementation handoff conditions | Project-wide remaining work |

Continue with [code linking](code-linking.md), [GUI](gui.md), or [development and verification](development.md).
Run the basic document tests from `tests/`:

```bash
../.venv/bin/python -m unittest test_agent_docs
```
