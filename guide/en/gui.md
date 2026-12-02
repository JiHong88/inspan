# Use the local GUI

Use the local GUI to inspect Nodes and relationships, review pending requests, and export documents.
You need an application directory containing an initialized `.inspan/` store and a browser.
Node content changes are prepared as Proposals; the GUI supports the approval and review actions described below.

[Overview](README.md) · [한국어](../ko/gui.md) · [Core](core.md) · [GUI contract](https://github.com/hypeup-labs/inspan/blob/main/docs/gui.md)

## Starting and stopping the server

Start in the application directory containing the design store:

```bash
inspan gui
```

The server binds an available port on `127.0.0.1` and opens a browser.
For inspection without decision routes:

```bash
inspan gui --read-only
```

Document export remains available in this mode. Stop the server with Ctrl-C in its terminal.
The GUI is for a person. Host-role instructions direct the AI to use CLI commands instead of GUI pages,
write APIs, or `design/gui/` work files.

## Screens and tasks

For example, after changing the required-title rule, open Connections and select its Node to find dependent APIs
and screens. Overall flow lists pending approvals and implementation work for the project.

| Tab | Task | Contents |
| --- | --- | --- |
| Connections | Find a Node and inspect its relationships | Home, search, local relationships, reach/rule/source lenses |
| Overall flow | Check progress and remaining work | Workflow stages, pending approvals, open items, intake progress |
| Structure | Browse the design by flow, layer, or type | Business flows, layers, types |
| Business steps | Read the sequence of business actions | Workflow, business-rule, and retention-policy steps and playback |
| Documents & reports | Preview or export a document | Views, design-status/source reports, saved outputs |
| Review | Review suggested relationships and prepare decisions | Suggested Edges, evidence, decision tray |

Pending approval cards appear on Connections Home and Overall flow.
The open-items total counts work to handle. Unread AI activity appears separately as notifications, with attention and routine counts.
Reading or collapsing those notifications does not approve a change or record a person's acknowledgement.

Selecting a Node opens its details. Longer lists use “Show more.”
A Node that still names identifiers removed from code displays a **Design lag** badge and the missing terms.
See [code linking](code-linking.md) for how to resolve that underlying state.

An `estimate` badge identifies a draft with unanswered assumptions. Read the associated questions before treating
its contents as implementation requirements. Open-item categories provide the following work lists:

| Category | Work shown | Follow-up |
| --- | --- | --- |
| `estimates` | Questions attached to estimates | Read the evidence and prepare answers |
| `scan` | Unfilled slots, uncovered folders, and unfinished ledger work | Complete the relevant scan batch or correct the skeleton |
| `drafts` | Draft age, review deadlines, and holds | Review content and prepare promotion, hold, or removal decisions |
| `migration` | Migration thresholds, legacy lag, and audit state | Check migration criteria and complete the required audit |

Use the [scan workflow](scan-workflow.md) for the input files and CLI commands for those actions.

## Approval and review results

| Object being reviewed | GUI action | When the design model changes |
| --- | --- | --- |
| A prepared, unapplied request | Approve and apply, or reject | On successful application |
| A batch of suggested Edges | Collect decisions and prepare a request | After a person approves and applies the batch in the terminal |
| A change already applied under deferred review | Accept it, or prepare rollback | Acceptance retains the model; rollback is separately approved and applied |

```mermaid
flowchart TD
    Person["Person reads request and evidence"] -->|selects unapplied change| Pending["Pending approval card"]
    Pending -->|approve and apply| Apply["Core rechecks and applies with journal"]
    Pending -->|reject| Reject["Keep rejection record and model"]
    Person -->|selects suggested Edges| Review["Prepare review batch"]
    Review -->|provides request and commands| Terminal["Person's terminal"]
    Terminal -->|approve and apply| Apply
    Person -->|selects applied change| Deferred["Deferred review"]
    Deferred -->|accept| Keep["Record review; retain model"]
    Deferred -->|prepare rollback| Pending
```

### Pending approval

Prepared requests are discovered under `design/`. The panel shows the change, approval reasons, impact, and warnings.
The decision is bound to `requestHash`; the Core checks it again immediately before application.
If the request or model changes after opening the panel, review again.

A person can decide a request that breaks `content.x-important` values here.
Requests marked for terminal approval, including skeleton changes and weakened approval policy, stay in the person's
terminal when using a person approval. Under effective AI scope `all`, the host uses the CLI's AI decision route
instead of operating the person's GUI. Repair, erasure, and recovery also use their CLI procedures.

Rejection records are retained. Use a new Proposal name to propose again.

### Suggested relationship batches

Read the evidence for a suggested API-to-rule dependency, then add your decision to the tray.
Preparing a batch runs Proposal → compile → prepare. It does not apply the Edge changes.
The card supplies terminal commands for a person to approve and apply the batch.

### Deferred review

Review changes already applied under loop mode. Acceptance writes a review record only.
Rollback prepares `design/rollback-….prepared.json` and hands it to pending approval.
Later changes to the same records can prevent rollback preparation.

## Approval and application processing

```mermaid
sequenceDiagram
    actor Person
    participant Browser
    participant Server as gui/server.py
    participant Decision as gui/approve.py
    participant Core
    Person->>Browser: Approve and apply after review
    Browser->>Server: POST with token and requestHash
    Server->>Server: Check origin and token, acquire gates
    Server->>Decision: apply_pending
    Decision->>Decision: Check request and decision slot
    Decision->>Core: apply_changeset
    Core->>Core: Revalidate, journal, apply
    Core-->>Browser: Result
    Browser-->>Person: Reload current state
```

The browser does not directly edit model files. GUI and CLI use the same approval and application functions.
Visible browser tabs periodically check state and prompt refresh after model changes.

Server boundaries relevant to contributors:

- Bind only to loopback and check Host, Origin, Sec-Fetch-Site, and a per-run token.
- `CORE_GATE` serializes server-side Core calls; decision/review writes also acquire `WRITE_GATE` first.
- Seven conditional POST write routes cover three review operations, two pending decisions, and two deferred-review operations.
- `--read-only` removes those seven routes. `POST /api/export` remains.
- This is not a security boundary against another local process running with the same user's privileges.

See the [GUI contract](https://github.com/hypeup-labs/inspan/blob/main/docs/gui.md) for payloads, response shapes, and errors.

## Work files and exports

| Location | Contents | Role |
| --- | --- | --- |
| `design/NAME.approval.json` | Approval or rejection of a pending request | Decision record |
| `design/gui/<session>/` | Batch Proposal, plan, prepared request, session | Work files |
| `design/gui/defers/` | Deferral/undeferral of suggested relationships | Work files |
| `design/rollback-….prepared.json` | Prepared rollback from deferred review | Unapplied request |
| `design/docs/` | Exported documents/reports and `.exports.json` | Output copies |
| `.inspan/model/` | Nodes, Edges, Views, Artifacts | Design source |

`--work-dir` and `--export-dir` select different work/export directories.
Ordinary exports are copies: export again after model changes.
A registered model-generated document has a different lifecycle and its own `docs` gate;
see [generated documents](generated-docs.md) before editing one.

## Screen implementation files

Paths below are under `src/inspan/`.

| Screen or behavior | Server file / API | Browser modules and checks |
| --- | --- | --- |
| Startup, security, routing | [gui/server.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/server.py), `App.routes`, `serve` | [api.mjs](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/static/api.mjs); token, read-only, busy responses |
| Model reads and caches | [gui/api.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/api.py), `GuiContext` | `app.mjs`, `wiring.mjs`; freshness and payload shape |
| Connections, search, detail | [gui/focus.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/focus.py), `find.py`, `lens.py`, `reach.py`, `search.py` | `focus*.mjs`, `find.mjs`, `detail.mjs`; selection and list limits |
| Pending decisions | [gui/pending.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/pending.py), [gui/approve.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/approve.py) | `pending-review.mjs`, `pending.mjs`; hashes and decision slots |
| Deferred review | [gui/deferred.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/deferred.py), `accept_deferred`, `rollback_deferred` | `pending.mjs`; acceptance versus rollback preparation |
| Relationship batches | [gui/review.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/review.py), [gui/sessions.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/sessions.py) | `review*.mjs`; stop at compile/prepare |
| Overall flow and open items | [gui/overview.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/overview.py) | `overview.mjs`, `open-items.mjs`, `harness.mjs`; ownership and aggregates |
| Structure and steps | [gui/structure.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/structure.py), [gui/steps.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/steps.py) | `structure.mjs`, `steps.mjs`; graph and step selection |
| Exports | [gui/export.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/export.py) | `docs.mjs`; rendering and freshness |
| Language, color, shared UI | [strings.ko.mjs](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/static/strings.ko.mjs), `strings.en.mjs`, [palette.json](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/gui/palette.json) | `i18n.mjs`, `tokens.css`, `app.css`; matching language keys and contrast |

The [architecture index](https://github.com/hypeup-labs/inspan/blob/main/docs/architecture.md) lists every browser module and its connections.

## Verification for GUI changes

Choose server tests from `tests/test_gui_*.py`. A response change also needs the browser contract fixtures.
Run browser modules and generated color checks from the repository root:

```bash
node --test "src/inspan/gui/static/tests/*.test.mjs"
.venv/bin/python tools/build_tokens.py --check
```

Edit colors in `palette.json`, then regenerate; do not hand-edit `tokens.css`.
See the [test map](https://github.com/hypeup-labs/inspan/blob/main/tests/README.md) and [development guide](development.md) for verification scope.
