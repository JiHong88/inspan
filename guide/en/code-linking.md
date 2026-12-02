# Connect design to code

This page covers file registration, design bindings, observations, and test records after a design change has applied.
Have the applied ChangeSet ID, its Node keys, and the files changed for that work ready.
The examples connect a required-title rule to `src/tasks.py` and `tests/test_tasks.py`.

[Overview](README.md) · [한국어](../ko/code-linking.md) · [Core](core.md) · [Code-linking contract](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md)

## Artifacts and bindings

An **Artifact** registers one file. Its **bindings** say which Nodes it implements, verifies, follows, deviates from, or consumes.
File contents are not copied wholesale into the model.

```mermaid
flowchart TD
    Source["Artifact: src/tasks.py"] -->|"implements"| Spec["Node: reject an empty title"]
    Test["Artifact: tests/test_tasks.py"] -->|"verifies"| Spec
    Source -->|records bytes and design context| Observation["Observation"]
    Test -->|host executes and reports| Run["Test run"]
```

Each binding has `nodeId`, `relation`, and `status`. A `suggested` connection is a proposal;
`confirmed` is an established connection. `implements` and `verifies` serve different responsibilities.

Removing the last confirmed `verifies` binding from a live L6 Node requires explicit approval.
Under `standard`, a person approves; effective AI scope `all` permits an AI approval with reason and evidence.
If the test moved, include the replacement binding in the same Proposal.

## Scope of coverage checks

| Aspect | Managed project | Other project |
| --- | --- | --- |
| Configuration | Has `implementation.managed` | That key is absent |
| Initialization | lite, greenfield, loop presets | Default init or explicit mode |
| File scope | Code within configured roots | Registered and changed files |
| Node scope | Confirmed code connections for implementation layers; confirmed tests for L6 | Connect the files relevant to the task |
| Without Git | Walk directories for registration and connections | Changed-file checks can need additional inputs |

`scan` investigates an existing application; it does not determine managed status.
An approved Config change can enable managed behavior in an existing project.

Default implementation layers are L3–L6. `roots` selects files; `lifecycles` selects Node states.
Exclude build outputs or other non-managed code with `implementation.ignore`.
A directory walk without Git does not read `.gitignore`.

Check each target's `standing` before changing code. An `estimate` is a draft with an open assumption.
Missing implementation or coverage, rule hits, and lag caused by that estimate are reported as advisory findings,
without imposing the same implementation requirements as confirmed design. Report its question instead of enforcing the guess
or editing the design to match the code. Answer it through the [question procedure](scan-workflow.md).

An already reviewed or approved Node remains confirmed even when it has an open question; its normal checks still apply.

## Two finish calls around the test run

```mermaid
flowchart TD
    Design["Design applied"] -->|provides ChangeSet ID| Code["AI edits source and tests"]
    Code --> Settle["Settle reviewed design and known bindings"]
    Settle -->|first finish call| First["Register, bind, observe"]
    First -->|ambiguous connection| Bind["AI chooses PATH=KEY with --bind"]
    Bind -->|retry| First
    First -->|observed| Test["Host executes the tests"]
    Test -->|real exit code and output| Second["Second finish call with --ran"]
    Second -->|checks task scope| Result["done or remaining work"]
```

1. Read the applied ChangeSet ID and Node keys from `change`.
2. Edit source and tests. Settle reviewed design and known bindings before the final observations; leave test-dependent judgments open. The first `finish` submits connection drafts and records observations.
3. Resolve ambiguous candidates with `--bind PATH=KEY`. Connections requiring approval must be decided first.
4. Once the result is `observed`, execute the actual tests in the host shell.
5. Pass `--ran`, the real command, and its saved output to the second call. The Core records results and checks handoff conditions.

The Core does not execute tests. [Getting started](getting-started.md) includes a shell example;
[implementation workflow](https://github.com/hypeup-labs/inspan/blob/main/docs/implementation-workflow.md) covers evidence and error handling.

Put Inspan options such as `--ran` and `--output` before `--`, and the actual test command and its options after it.
For `finish`, Inspan options can appear before or after the ChangeSet ID on every supported Python version.

Use `inspan fix --why "<bug and cause>"` for code fixes when the design is already correct, then record tests through the printed second `fix` call.

### One run for related changes

If one task has several ChangeSets, name them on the first call:

```bash
inspan finish <chg> --include-change <related-chg>
```

Repeat `--include-change` for each related change. Every live changed Node needs a confirmed test binding.
The first call freezes the combined design and file inputs. Run the tests once, then use the printed `--ran` call;
one test-run record covers the named changes. Batch assessed impacts with repeated `--review CHG:KEY` options,
each with its own disposition and reason.

A lifecycle transition is a design judgment, not proof that tests passed. Complete supported judgments before
freezing the run. Changing design, bindings, files or scope afterwards requires preparation and a real rerun;
old output cannot establish results for new inputs. Failed, empty or skipped runs do not complete this flow.

### Keep parallel tasks out of each other's scope

The `finish` command printed by `change` or `apply` does not automatically include a `--file` filter.
If the checkout contains another task's edits, explicitly select your paths:

```bash
inspan finish <chg> --file src/tasks.py --file tests/test_tasks.py
```

These paths are examples. Read the response before continuing. Use `--bind PATH=REL:KEY` when an explicit relation is needed,
for example `verifies` for a test or `follows` for a governing rule. Explicit bindings can also register relevant configuration
and asset files. Markdown and hidden files may need deliberate registration when a Node specifies them.

### Interpret observations accurately

An observation records “these bytes under this design context.” It does not certify the program's behavior.
An unchanged file under new design or a file modified by an outside commit may need more evidence before it can be re-observed.
Follow the returned command and the project's decider policy.
If code or design changes during testing, old results cannot simply be attached to a new observation.

## Completion status and remaining work

`finish` reports the task scope and the whole project separately.
`done` establishes this task's implementation handoff conditions. Other tasks and human decisions can remain.
If `testRun.status` is `not_recorded`, report the unverified scope explicitly.

| Result | Interpretation |
| --- | --- |
| `scopeGate` | Remaining work belonging to this task |
| `projectGate` | Project-wide work in the same gate categories |
| `blockedOn` | Why progress stopped and what must happen next |
| `humanItems` | Number of items left for a person in this task |
| `open-items` → `activity` | Actionable project work, excluding AI activity notifications |
| `open-items` → `notifications` | Unread audit notifications, grouped into attention and routine |
| `open-items --fail-on loop` | Code, implementation, coverage, tests, outside edits, design lag, generated docs |
| `open-items --fail-on merge` | Loop categories plus questions, conflicts, deferred review, rules, and due drafts |

```bash
inspan open-items --summary
inspan open-items --fail-on loop
inspan open-items --fail-on merge
```

The loop categories are `code,implementation,coverage,tests,edits,lag,docs`.
The merge gate adds `questions,conflicts,deferred,rules,drafts`. The drafts category only fails for due or invalid
settlement states; fresh drafts and valid holds remain listed without failing it. `finish` can report draft work
without promoting the Nodes or failing this task's implementation gate. Use [draft settlement](scan-workflow.md) for that work.

A gate may be `draft` if a category could not be checked: **exit 0 alone does not prove complete checking**.
No test-run records can mean tests were not checked, rather than that tests passed.
In lite mode, an implementation-check warning can still count as remaining work in open-items.
See [Open items](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md) for category ownership, off states, and exact gate behavior.

## Binding evidence and approval

- `authored`: the AI says it wrote or changed the file for Nodes in this change.
- `inferred`: the connection was deduced from reading existing files; attempted confirmed bindings are downgraded to suggested.
- Approval policy: separately decides whether this connection change may apply without further review.

The Core verifies authored file existence and the permitted Node scope. It does not prove authorship or semantic correctness.
Scope comes from the same Proposal or a valid ChangeSet named by `forChangeSet`.

Balanced permits limited authored additions, such as confirmed connections to in-scope draft Nodes.
Existing bindings, unit changes, lifecycle, explicit risks, and operation requirements can still require approval.
Artifact path and unit changes can affect a different approval scope from a binding-only update.
See the [compiler](https://github.com/hypeup-labs/inspan/blob/main/docs/proposal-compiler.md) and [approval](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md) contracts.

Connection drafts only fill clear candidates automatically. If bindings are empty or `candidates` remain, read the files and choose.
Use `implementation-check --file` to narrow a manually prepared draft to your reported files.

## Findings and their next actions

| Finding | Meaning | Next action |
| --- | --- | --- |
| `unmanaged_file` | In-scope code is unregistered | Read the file, identify its Node, then register it through a binding Proposal or `finish --bind` |
| `unbound_file` | Registered file has no Node connection | Read the Artifact and add the supported binding |
| `node_without_code` | Node lacks a required confirmed code link | Locate the implementation and propose `implements` or `follows`; implement missing behavior when required |
| `spec_without_test_code` | L6 lacks a confirmed test link | Locate or write the test and add `verifies`, then run and record it |
| `missing` | Registered path cannot be found | Move the Artifact path or remove its registration through a Proposal |
| Stale observation/review | Files or design differ from the recorded basis | Compare the changed files and design, then record a new observation or impact review with supporting evidence |

Coverage can be satisfied while a linked file is missing; the `code` category checks missing files separately.
Without Git, managed scanning can inspect files but does not invent a change history.

The Claude Code edit hook is a read-only reminder. It does not register or apply changes.
It also inspects recent Git-status changes from shell editing, copying, or generators; it skips read-only commands and
only considers app files changed within its 15-second window. A deleted path is reported only when the command directly names
that file or directory. Other hosts can use the same CLI checks and gates.

### Design lag

Suppose a Node names `TITLE_REQUIRED` but live code removes it. If the term existed in a relevant Git anchor and remains in
Node vocabulary, `lag` can remain even with current bindings and observations.
The loop gate fails on this finding. The edit hook also reports `This edit removed X from live code; KEY still states it`
when it detects the removal.

Tests, documentation, migrations, and comments do not count as live implementation of the term.
A term that never existed in the examined code does not trigger this removed-term check.

| Actual situation | Resolution |
| --- | --- |
| The design changed | Update the Node through a Proposal |
| The design remains valid under a different implementation name | Add a per-term `content.x-notInCode` entry containing `term` and a meaningful `why` through a Proposal |
| The removal was an implementation error | Restore the intended term in live code and verify the behavior |

The `why` explains what remains true and why code no longer uses the spelling.
If the identifier was renamed, include `now` with its current spelling. For example,
`{"term":"TITLE_REQUIRED","why":"Validation moved to the shared title check","now":"require_title"}`.
If `require_title` later disappears from live code, the report shows `now_missing`.

`fix --why`, observation reasons, bindings, tests, impact review, and Git links do not dismiss lag.
Removing an Artifact does not erase its historical corpus directory.

No Git/worktree/registered folders can make lag `off`; shallow history or unreadable Git can make it `not_checked`, leaving the gate `draft`.
Use complete Git history for CI checks that need anchors.

With migration enabled, terms seen only in legacy roots are tracked under `migration` while their Node is not yet
migrated. Once the Node is migrated, missing terms and missing replacement names use ordinary `lag` again.
Use the [cutover procedure](scan-workflow.md) to inspect the migration work.
See [design lag](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md#설계-지연lag) and [x-notInCode](https://github.com/hypeup-labs/inspan/blob/main/docs/content-schemas.md#코드에-없는-용어-x-notincode).

### Generated documents

An Artifact marked `inspan:generated view=…` describes a rendering written by `inspan render --doc PATH`.
Stale or hand-edited renderings remain in `docs` and can block both the loop and merge gates.

Move intended manual edits into Node Proposals before rewriting. The edit hook reports manual changes to these files;
it does not report the bytes written by the Core. See [Generated documents](generated-docs.md) and the
[View contract](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md#생성-문서).

## Reference files

| Responsibility | File / API | Consumers |
| --- | --- | --- |
| Artifact and binding rules | [core/artifact_model.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/artifact_model.py) | Compiler and [Artifact contract](https://github.com/hypeup-labs/inspan/blob/main/docs/artifacts.md) |
| Authored scope | [core/proposal_compiler.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/proposal_compiler.py), `check_authored` | Apply rechecks and approval |
| Observations and freshness | [core/artifact_observation.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/artifact_observation.py) | Drift, impact review, test records |
| Implementation and coverage | [code/implementation_check.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/implementation_check.py), `implementation_check`, `node_coverage` | Drafts and open-items |
| Completion commands | [cli/finish.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/finish.py), [cli/fix.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/fix.py) | Observations, tests, task gates |
| Test records | [code/test_runs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/test_runs.py) | Reported commands, outputs, observation basis |
| Remaining work and scope | [report/open_items.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/open_items.py), [report/scope_gate.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/scope_gate.py) | CLI, GUI, CI |
| Edit reminders | [ai/claude_hook.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/claude_hook.py) | Host and delegated-worker notifications |
| Generated documents | [report/generated_docs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/generated_docs.py), `doc_state`, `write_generated_docs` | render, docs gate, finish, hooks |
| Design lag | [code/design_lag.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/design_lag.py), `vanished`, `edit_vanished`; [core/not_in_code.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/not_in_code.py) | Gates, hooks, context, GUI badges |

For work split between several AI workers, [Delegation](delegation.md) specifies the reports and integration steps.
The [code-linking](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md), [implementation](https://github.com/hypeup-labs/inspan/blob/main/docs/implementation-workflow.md), and
[Git](https://github.com/hypeup-labs/inspan/blob/main/docs/git-integration.md) contracts define detailed options and exceptions.
