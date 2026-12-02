# Workflows

This page covers starting with a new app, existing code, or planning documents, then completing an individual
change. Installation and the first initialization commands are in [Getting started](getting-started.md).

[Overview](README.md) · [한국어](../ko/workflows.md)

## Starting material and initialization

| Current state | Sequence | Procedure |
| --- | --- | --- |
| An app with no code | Initialize with a preset → clarify requirements → write the first Proposal | New app below |
| Existing application code | Default init → inventory and outline → apply and promote skeleton → index and ledger → apply batches | [Existing code](existing-code.md) |
| A folder of planning documents | Initialize → catalog → classify inputs → index and ledger → apply batches | Planning documents below |
| An app with registered design | Read related design and remaining work → Proposal → apply → implement and verify | Individual change below |

`init` creates the design store in `.inspan/`. If a store exists, inspect its settings instead of initializing again.
Analyzing existing code records the current implementation. Keep that evidence distinct from a requested behavior change in the Proposal.

### New app

Presets bundle approval policies and implementation checks.

| Preset | Layer approval policy | Additional settings |
| --- | --- | --- |
| `greenfield` | L0 strict, L1–L2 balanced, L3–L6 autonomous | Implementation findings use `error` |
| `lite` | L0 strict, L1–L6 balanced | Implementation findings use `warn` |
| `loop` | Same as greenfield | Up to 25 deferred reviews, hashed keys, 15-second write-lock wait |

All three manage the whole application. Checks cover code registration and bindings, confirmed code bindings for
implementation-layer Nodes, and confirmed test bindings for L6. Use initialization without a preset to register existing code incrementally.

```bash
mkdir my-app
inspan init my-app --name "My App" --preset lite --key-scheme hashed --adapter codex
cd my-app
mkdir -p design
```

`--adapter codex` connects the AI through `AGENTS.md`. Use `claude` or `both` instead if appropriate;
omitting the option leaves instruction files unchanged. See [Getting started](getting-started.md) for existing projects and optional hooks.

`hashed` reduces duplicate sequential keys across sessions or branches. A later Config Proposal can change the
scheme without changing existing Node keys. A person selects `loop` at their own terminal; eligible changes apply
first and enter a review queue. Strict layers, Config, repair, skeleton changes, a full queue, and other protected conditions block deferral.

To create a work brief for requirements gathering:

```bash
inspan interview start --prompt "Task app: reject saves without a title and track completion" --out design/first.interview.json
```

The output is an interview brief for the host AI. The AI writes the questions and design. Give it the requirements,
exceptions, and acceptance criteria, have it write `design/first.proposal.json`, then continue with [an individual change](#process-an-individual-change).
[Getting started](getting-started.md) contains adapter commands and an example request.

### Planning documents

The application must have a `.inspan/` store. This example assumes a person has confirmed that every file under
`requirements/` is design input. If the folder includes reference material or excluded files, use separate `--rule` patterns for those paths.

```bash
mkdir -p design
inspan bulk scan requirements --out design/catalog.json
inspan bulk classify design/catalog.json --rule '**=design' --actor reviewer --out design/catalog-classified.json
inspan bulk index design/catalog-classified.json --out design/document-index.json
inspan bulk ledger init design/document-index.json --project . --out design/document-ledger.json
```

Classifications are `design`, `reference`, and `exclude`. Replace `reviewer` with the person who made the classification.
A document index does not require the skeleton used by a code scan. See the
[bulk input contract](https://github.com/hypeup-labs/inspan/blob/main/docs/bulk-input.md) for classification under AI decision mode.

Extract a small batch from the ledger. `--path` matches paths in the index; narrow it if the selected text is too large.

```bash
inspan bulk batch design/document-ledger.json --index design/document-index.json --path '**' --id b_first --brief-out design/document-batch.json --out design/document-ledger-2.json
```

The AI reads the brief's source text and section IDs, then writes questions, evidence, and proposed content to
`design/document.proposal.json`. Once the file exists, link, validate, and apply it. Omit the code-specific `--inventory` for document inputs.

```bash
inspan bulk link design/document-ledger-2.json b_first --proposal-file design/document.proposal.json --out design/document-ledger-3.json
inspan validate-proposal design/document.proposal.json --index design/document-index.json
inspan change design/document.proposal.json --index design/document-index.json
inspan bulk status design/document-ledger-3.json --index design/document-index.json --project .
```

Linking records the Proposal in the ledger; change applies it. If approval is pending, follow the printed instructions.
Start the next batch from the latest ledger and use a new filename for each output.

## Process an individual change

| Stage | Action | Result |
| --- | --- | --- |
| Read context | Inspect related Nodes and remaining work | Design responsibility and file scope |
| Write a proposal | The host AI records the request, evidence, and operations | `design/first.proposal.json` |
| Validate and apply | The Core checks references and approval requirements | An applied ChangeSet or pending approval request |
| Implement | An AI or developer edits code and tests | Actual application files |
| Observe and record tests | Run finish, execute tests, and record results | Observations, test records, and remaining work |

Read the design related to the request:

```bash
inspan context --task "Require a title when saving a task"
inspan open-items --summary
```

After the AI has written the Proposal file, validate and apply it. For Proposals citing scanned code, also pass
`--inventory` and `--index` as described in [Existing code](existing-code.md).

```bash
inspan validate-proposal design/first.proposal.json
inspan change design/first.proposal.json
```

Exit code 4 from `change` means the request needs approval. Review it and follow the printed approval instructions.
Use the resulting ChangeSet ID in the next stage. [Approval settings](#approval-settings) explains approval modes;
[Getting started](getting-started.md) covers other errors and resuming work.

After editing code and tests, settle reviewed design and known bindings, then use `finish <chg>` for final observations.
For related ChangeSets, repeat `--include-change <related-chg>` on that first call. Once observation completes,
run the application's tests, then call finish with their exit code, output, and command.
[Code linking and completion](code-linking.md) provides the commands and `needs_binding` handling.
The Core does not execute application tests.

## Resolve questions, settle drafts, and check completion

Inspect open questions and drafts after registering design:

```bash
inspan open-items --category questions,estimates,conflicts,drafts --details --format json
```

Answer questions with evidence. Review each draft and choose promotion, deprecation, trashing, or a hold.
[Scan review and draft settlement](scan-workflow.md) explains the input files and `answers` commands.
The same question and draft procedures apply to projects without a scan.

| Gate | When to use it | Scope |
| --- | --- | --- |
| `loop` | Finish implementation work | Code bindings, implementation, coverage, tests, outside edits, lag, generated documents |
| `merge` | Before merging the project | Loop categories plus questions, conflicts, deferred reviews, rules, and due drafts |
| `scan` | Finish code inspection and design registration | Questions, conflicts, incomplete scan work, and due drafts |
| `cutover` | Migrate code with migration enabled | Scan-related state, estimate limits, important values, AI decision acknowledgements, coverage, quality, and audit |

```bash
inspan open-items --fail-on loop
inspan open-items --fail-on merge
```

Pass the scan ledger for `scan` and `cutover`. Check for `gate.status: passed` in the output.
`draft` means some categories could not be checked; it is not completion.
A passed finish scope gate also differs from a passed project-wide gate.

Nodes start as `draft`, move to `review` after review, then to `approved`. Fresh drafts and valid holds do not fail
the drafts gate. Due drafts and expired, invalid, or exhausted holds fail merge and scan checks.
Editing design content in a `review` or `approved` Node can return it to `draft`.

## Approval settings

The approval mode determines which requests require approval. A request spanning several layers uses the strictest applicable policy.

| Mode | Application conditions |
| --- | --- |
| `strict` | Explicit approval required |
| `balanced` | A limited set of additive changes involving draft Nodes can apply automatically; existing value changes, confirmed relationships, transitions, risks, and other review conditions require review |
| `autonomous` | Changes can apply automatically unless an explicit-approval rule or a human-only condition applies |

The decision maker is a person by default. To delegate eligible decisions, a person reviews and enables AI decision mode at their own terminal:

```bash
inspan config ai-decides status
inspan config ai-decides on
inspan config ai-decides on --scope all
inspan decisions
```

Choose one scope: `on` keeps the stored scope, defaulting to `standard` when absent; `on --scope all` explicitly
delegates protected decisions too. Under `standard`, Config, repair, skeleton changes, important values,
permanent erasure, human-owned questions and the last test binding stay with a person. Under `all`, the AI
records its own approval with reason, evidence and scope, then continues. It does not claim that a person approved.

Check `effective` and `effectiveScope` in `status`. Editing config.json directly cannot enable the mode or widen
its scope. Initial activation uses the previous policy and requires a person at their terminal. Subsequent
requests still pass integrity and evidence checks; explicit rejections remain blocking. `decisions ack` records
the person's actual acknowledgement in either scope.

Unread AI activity is summarized under `notifications`; `activity` counts work to handle. Unread notifications do not block the `loop` or `merge` gate. An explicit `--fail-on any` or `cutover` check includes unread decisions, so its result can still require acknowledgement.

Use `inspan open-items --category decisions` or `--details` to read all notifications. Records are never automatically acknowledged or deleted. See the
[approval contract](https://github.com/hypeup-labs/inspan/blob/main/docs/operation-approval.md) for detailed conditions
and [initialization code](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/project.py) for preset values.
