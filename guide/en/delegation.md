# Coordinate several AI workers

Use this procedure when several AI workers implement one applied design change.
Before delegation, collect its ChangeSet ID, the target Node keys, and the source and test paths each worker may edit.
Workers return file and test results; the delegating AI reads those files and records their design connections.

[Overview](README.md) · [한국어](../ko/delegation.md) · [Code linking](code-linking.md) · [Detailed contract](https://github.com/hypeup-labs/inspan/blob/main/docs/code-linking.md)

## Information passed to each worker

For the required-title change, one worker might implement the API and another the tests.
Both need the target Node keys and applied ChangeSet ID.

| Direction | Information |
| --- | --- |
| Lead → worker | Task purpose, Node keys, ChangeSet ID, owned file scope |
| Worker → lead | Files actually written, intended Node bindings, commands executed and their results |
| Shared file | Which Nodes it serves, or that it serves none; who registers it |

Workers read design through `get`, `context`, and `rules --path`, then write code within their scope.
Include unresolved questions in the handoff. If a target is an `estimate`, the worker reports its question instead of
changing code to enforce the assumption. The lead handles answers and draft settlement through the
[scan workflow](scan-workflow.md); implementation workers do not decide those changes independently.

The lead owns connection drafts, `change`, and completion writes. A worker does not submit a binding draft,
run `change`, or record another worker's finish on its own.

Each worker returns this information, using the paths and results from its own work:

```text
ChangeSet and Node keys:
Files written:
File -> Node / relation:
Checks run, command, exit code, output location:
Not run or remaining issues:
Shared files requiring lead review:
```

## Combining results and registering files

```mermaid
sequenceDiagram
    participant Lead as Delegating AI
    participant Dev as Implementation worker
    participant Test as Test worker
    participant Core
    Lead->>Dev: Node keys, ChangeSet, source scope
    Lead->>Test: Node keys, ChangeSet, test scope
    Dev-->>Lead: Written source paths and intended bindings
    Test-->>Lead: Written tests and actual run results
    Lead->>Lead: Read reported files and confirm scope
    Lead->>Core: Prepare draft for specified files
    Core-->>Lead: Draft, candidates, approval conditions
    Lead->>Core: Submit reviewed draft
    Lead->>Lead: Execute checks on the combined state
    Lead->>Core: Record observations/tests and check project gate
```

Limit a draft to the files reported by this task. Replace the ID and paths with actual results:

```bash
inspan implementation-check <chg> --suggest-out design/bind-task.proposal.json --file src/tasks.py --file tests/test_tasks.py
inspan change design/bind-task.proposal.json --observe --wait 30
```

Use `authored` for **worker-reported files the lead has read**. A file discovered without such a report uses `inferred`.
For an already registered file needing another connection, inspect `candidates` and use an `update_artifact` Proposal
or `finish --bind`. Do not submit an unreviewed candidate merely because a tool produced it.

Read `change`'s status and observation results before testing the combined files. Use the original design ChangeSet ID
for the two `finish` calls described in [Code linking](code-linking.md), with `--file` for this task's reported paths.
Tests run separately by workers are useful evidence, but the lead must also check the integrated files.

## Worktrees and shared files

A worktree is another checkout of the repository. The target design ChangeSet must exist there as well as the code.
Check `inspan log`; if it is absent, integrate the code and connect it in the main checkout.

- Give shared-file registration and observation one owner.
- Use distinct draft names per task; do not submit or remove another task's draft.
- On `STORE_BUSY`, wait and retry the same operation.
- Exit 5 means application succeeded but some observations failed. Treat these as separate outcomes.

After integrating all workers, check the project gate in the combined checkout:

```bash
inspan open-items --fail-on loop
```

A `done` result from every worker's task does not replace this combined-state check.
Generated documents may require rendering after several Nodes change, and removed identifiers can leave design lag.
See [generated documents](generated-docs.md) and [code linking](code-linking.md).

## Problems during integration

| Situation | Core assistance | Lead's responsibility |
| --- | --- | --- |
| Another task's files are present | `--file` narrows draft scope | Select only reported paths |
| Several Node candidates | Candidates and warnings | Read files and choose the correct Node |
| Two branches register the same path | `repair --check` diagnoses merged state | Review conflicts and obtain the required person's decision |
| File moved or deleted | `missing` finding | Change the Artifact path or remove registration through a Proposal |
| Claude Code worker edits a file | Hook instructs a worker to report rather than connect | Gather and connect the result |
| Prompt, eval, or definition files | May fall outside automatic code coverage | Register explicitly when design specifies them |

Neither hooks nor coverage prove semantic correctness. Check host-specific delegation and hook delivery in real sessions.
Passing Core tests is not evidence that every host tool delivered instructions successfully.

## Reference files

| Topic | Location |
| --- | --- |
| Delegation and reporting rules | [agents/implementation.md](https://github.com/hypeup-labs/inspan/blob/main/agents/implementation.md), delegation section |
| Shared evidence and conflict rules | [agents/common.md](https://github.com/hypeup-labs/inspan/blob/main/agents/common.md) |
| Shared host integration instructions | [adapters/common.md](https://github.com/hypeup-labs/inspan/blob/main/adapters/common.md) |
| File scope and binding drafts | [code/implementation_check.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/code/implementation_check.py) |
| Worker and worktree notifications | [ai/claude_hook.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/claude_hook.py) |
| Merging and worktree behavior | [Git integration](https://github.com/hypeup-labs/inspan/blob/main/docs/git-integration.md) |
| Gate scope and verification limits | [Open items](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md), [test map](https://github.com/hypeup-labs/inspan/blob/main/tests/README.md) |
