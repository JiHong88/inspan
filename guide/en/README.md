# User guide

These pages cover installation, design changes, code bindings, and review procedures. Run commands from the
application root, or use `--project` to select the application when working elsewhere.

[한국어](../ko/README.md) · [All guides](../README.md)

## Find a procedure

| Task | Page | Contents |
| --- | --- | --- |
| Install Inspan and create a design store | [Getting started](getting-started.md) | Installation, initialization, AI setup, first Proposal |
| Start with a new app, existing code, or planning documents | [Workflows](workflows.md) | Prerequisites, sequence, and results at each stage |
| Register design from application code | [Existing code](existing-code.md) | Inventory, skeleton, index, ledger, and batches |
| Resolve questions and review registered drafts | [Scan review and draft settlement](scan-workflow.md) | Answer files, draft decisions, scan and cutover gates |
| Connect design to source and tests | [Code linking and completion](code-linking.md) | Bindings, observations, test records, and finish |
| Generate documents from the model | [Generated documents](generated-docs.md) | Views, Artifacts, rendering, and hand edits |
| Review design and approval requests in a browser | [GUI](gui.md) | Navigation, approvals, relationship review, deferred review |
| Distribute implementation across AI workers | [Delegation](delegation.md) | Design context, file scope, result collection, and worktrees |
| Understand storage and approval | [Core and data model](core.md) | Nodes, Edges, Views, Artifacts, approval, history, and recovery |
| Modify Inspan itself | [Development](development.md) | Source locations, tests, and documentation builds |

The existing-code procedure covers file inspection through batch application. The scan-review procedure continues
with the resulting questions and drafts. Skip stages you have already completed.

## Terms

| Term | What it stores or handles | Example |
| --- | --- | --- |
| Node | A design item's content | A rule that rejects a task without a title |
| Edge | A relationship between Nodes | The create API depends on the title rule |
| View | Nodes to include in a document and their reading order | Documentation for task creation |
| Artifact | An application file linked to design | API source, an input form, or a test file |
| Proposal | A change request to review before applying | Add the title rule and connect related Nodes |
| ChangeSet | A unit of validation, application, and history | The `chg_…` identifier returned after application |

The user supplies requirements and decisions. The host AI interprets them and writes Proposals and code.
The Core checks JSON structure, references, approval requirements, and records. The user or host AI runs the
application's tests and records the results.

Replace `<chg>`, `<KEY>`, and example paths with actual output and your application's layout.
Use the [contract index](https://github.com/hypeup-labs/inspan/blob/main/docs/README.md) for exact commands, fields,
and errors, and the [architecture map](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md) for source files.
