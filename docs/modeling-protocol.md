# Modeling Protocol

Agents load the brief first: `inspan agent show <role> --brief` returns the
common brief and the role brief. The full [Common Agent Rules](../agents/common.md)
and role instructions are read by section only when stuck (`--toc`, then
`--section <id>`). The [agent instruction index](../agents/README.md) lists the roles
(interview, modeling, change-planning, implementation, scanner) and the opt-in
[host adapters](ai-adapters.md); [host behavior evals](evals.md) measure how a host
follows them. `inspan agent show <role>` without `--brief` returns the full common
rules and selected role; it does not run an LLM or grant execution permission.
The Modeling instructions target Proposal schema version `0.0.1`.
They include retrieval commands, supported operation fields,
question/no-change handling, and validation/compilation before handoff.
The [Interview instructions](../agents/interview.md) support conversation,
file-only, and mixed intake with choice questions before modeling when needed.
The [Change Planning instructions](../agents/change-planning.md) review
compiled impacts, return required edits to Modeling, and prepare an execution handoff.

## Boundaries

```text
User / Source Material
       ↓
Interview Agent when clarification is needed (agents/interview.md)
       ↓
Evidence brief: source references, answers, candidate responsibilities, open questions
       ↓
Read-only Core Model Query
       ↓
Modeling Agent (agents/modeling.md)
       ↓
Change Proposal JSON (schemas/v0.0.1/proposal.schema.json)
       ↓
Schema + Structural/Reference Checks (no writes)
       ↓
Clarification / Human Review if needed
       ↓
Core Proposal Compiler [read-only compilation]
       ↓
ChangeSet (existing changeset.schema.json)
       ↓
Change Planning: review impacts → return to Modeling for required revisions
       ↓
Prepare → Approval → Apply → Structural Validation → History
```

**Change Proposal is not ChangeSet.** The proposal records AI interpretation and candidate edits. It does **not** contain permanent IDs for proposed Nodes/Edges, executable approved operations, Git commit references or authoritative impact results. The existing ChangeSet model represents executable operations after Core resolves references, checks revisions, calculates impacts and enforces approval policy.

### Interview handoff

Supplied files can replace a prose prompt. Interview reads the originals with
available host tools, preserves explicit conditions and exclusions, and asks only
material unresolved questions. It offers concrete choices plus free-text/defer
paths, retaining any conditions added to a selection. A source statement, an agent
interpretation, and an actual user decision remain distinguishable.

The handoff is working evidence, not an alternative official design model. The
[intake CLI](intake.md) stores source, question and answer documents under its own
working-document schema outside the managed store. Candidate layers and relationships are provisional.
Modeling rechecks originals and current model context, assigns proposal-local
references, and translates remaining questions to the existing Proposal fields.
Question options and answer metadata are not additional Proposal properties.
Interview can start before initialization; compiling a Proposal requires a model.

Node text restates the sources. Each created Node carries a one- or two-sentence `summary`
(the overview a reader sees first) and its detail in the schema fields of `content`; the
sources stay in `sourceRefs`, never pasted as paragraphs. On the first modeling of supplied
files the AI shows the planned Nodes as `title — summary` by source anchor and asks only about
a consequential reading (one non-blocking question); unattended, it continues and lists them in
the handoff. `validate-proposal` and `compile` warn on a missing, long or title-repeating summary,
and `validate-proposal --index` on text that repeats a cited section
([pre-check contract](proposal-compiler.md#사전-검사-계약)).

Modeling owns semantic structuring; Interview's mapping remains provisional.
The [structuring procedure](../agents/modeling.md#2-structure-intent-before-choosing-changes)
defines layer ownership, Node boundaries/reuse, content shaping, and justified
Edge types/directions. It also checks intent coverage before serialization.
This is guidance for AI judgment, not a new deterministic classifier or validator.

Project-specific vocabulary, boundary conventions and question triggers stay in
their owning Nodes. A designated View selects evidence for `inspan agent context`;
it does not duplicate the common protocol or create dependency Edges. See the
[retrieval and refresh contract](project-modeling-guidance.md).

### Change Planning handoff

Planning reviews directly changed entities, Edge endpoints, and Core impact
candidates. It records reasons for change, review, no design change, or missing
information in a separate brief; it does not overwrite compiled impact decisions.
Required follow-ups return through Modeling and read-only compilation. A prepared
request may be diagnostic: its structural validity does not clear semantic blockers.
The final handoff identifies the exact preparation/policy, unresolved work, and
implementation checks outside the JSON transaction.

### Deterministic invariants

1. Canonical design model, project config and change history are JSON only.
2. Existing Node/Edge references must resolve to actual IDs and revisions. Core assigns IDs/keys for `tmp:` Nodes and IDs for new Edges; proposal-local `opId`s need be unique only within the proposal.
3. The agent cannot change Node `revision`, `id`, `key`, `layer`, `type`, `lifecycle` or `schemaVersion` with a patch.
4. New relationship direction: `from` depends on `to`; `related_to` does not trigger propagation.
5. Creating, splitting and merging have different ownership obligations. Resolved split/merge uses existing operations with the [explicit reassignment contract](node-restructuring-execution.md). The continuing responsibility keeps its ID; all registered references and before/after content require assignments. Unresolved `structuralSuggestions` still block compilation.
6. An unknown fact remains a question or assumption, never a silently accepted Node value.
7. The Graph Engine computes impact breadth from confirmed Edges, `watchPaths` and current revisions; `impactHints` are not authoritative.
8. Model is never edited before the proposal is resolved, validated and authorized by Core.

### JSON validation vs semantic validation

JSON Schema catches shape, allowed operation kinds, path scope and missing required fields; schema errors name the failing field of the operation. `inspan.core.validate_proposal` (`check_proposal`, CLI `inspan validate-proposal <proposal.json> [--project]`) adds context checks: existence of referenced IDs, matching revisions, nonduplicate links, uniqueness of temporary IDs and operation IDs, existing source Node checks and blocking-question consistency. With a project it also runs the same Content Schema rules as `compile` over the final Node set and reports `{status, scope: proposal, errors, warnings}` (exit 0 passed, 1 errors, 2 input/store errors); a corrupted stored Node is reported as an error naming the Node. `inspan change` runs the same check first and writes nothing on an error (exit 1, the same errors and warnings), so a session that applies its Proposal does not run `validate-proposal` separately; a handoff that stops before apply validates, and a Proposal that cites a scan inventory or a section index is checked with `validate-proposal --inventory`/`--index` first, which `change` does not take. **Neither test proves that the AI interpreted the business intent correctly or that a ChangeSet can be safely applied.** Core implements compilation, impact candidates, approval, transactional application and interrupted-apply recovery. Core does not perform semantic validation; applied ChangeSets record it as `unverified`. Completed changes can be compensated through the separate [rollback planner](rollback.md), using current policy and draft restoration; Modeling does not author restore operations.

### Mapping to ChangeSet (compiler)

- `create_node` → allocate permanent Node ID/key, validate typed content, produce `create` operation.
- `update_node` → check `expectedRevision`, patch a *copy* of Node, validate typed content, produce `update` operation.
- `transition_node` → check current lifecycle/revision, validate the permitted transition, produce Node `transition` with a beforeHash. It follows the same prepare/approval/apply pipeline.
- `update_edge` → patch permitted relationship fields, resolve temporary endpoints, validate the combined final graph, produce Edge `update` with revision/beforeHash. Old/new endpoints and impacts remain in policy evaluation.
- `link_nodes` → resolve temporary IDs, allocate Edge ID, store a `basis: inferred` link as `suggested` (other bases as `confirmed`), produce Edge `create` operation.
- `unlink_nodes` → inspect current Edge and planned impact, produce an Edge delete operation under policy.
- `delete_node` → produce Node delete plus a trash create holding the exact prior record; every Edge/View/Artifact reference must be handled in the same Proposal. `restore_node` → restore the trashed Node as draft with revision + 1 plus a trash delete; old connections are not restored. See [Node trash](proposal-compiler.md#node-휴지통-확장).
- `create_artifact` / `update_artifact` / `delete_artifact` → register, edit or remove a file and its bindings. `basis` decides whether a binding may be stored as confirmed: `inferred` keeps new confirmations suggested, and `authored` is checked against the Nodes of the work. See [Artifact basis](proposal-compiler.md#artifact-연산의-basis).
- `create_view` → allocate a View ID, resolve only Node reference positions (including new Nodes), validate the final View and its references, produce View create.
- `update_view` / `delete_view` → inspect the actual View revision, produce update/delete with beforeHash. Removed and added Node references remain in approval scope without seeding dependency propagation.
- `update_config` → inspect Config revision, validate a patched copy, produce Config update for singleton `project` with beforeHash. Apply uses the old default/all-layer approval policies; new approval settings govern subsequent transactions. Final content settings validate all final live Nodes in the same request. Config alone does not propagate design changes; changed content contracts can stale relevant reviews. See [content selection](content-schemas.md).
- `replace_node` / `replace_edge` / `replace_view` / `replace_config` (a repair Proposal holds only repair operations: these, `discard_*`, `restore_journal_*` and `rekey_node`) → rewrite a file `inspan repair --check` lists as broken, by `path` and its byte hash `baseFileHash`; Core derives id, revision, key, lifecycle, origin and timestamps; produce one ChangeSet of `repair` operations (`source: journal` when the record equals the journal value). Every broken record goes in that Proposal. See [repair](repair.md) and [CLI](cli.md#proposal로-다시-쓰기).
- `rekey_node` (a repair Proposal) → give a Node `inspan repair --check` offers `routes.rekey` for (a later-created holder of a key Core issued twice, typically after a Git merge) a new key by `path` and `baseFileHash`; Core issues the key (keyScheme) and appends the old one to `keyAliases`; the earlier-created holder keeps the key. Never rewritten or guessed by hand. See [rekey](repair.md#중복-key-새-key-발급rekey).
- `questions` with `blocking:true` → reject compilation of the entire proposal until resolved. Partial compilation/application is not supported.
- `restructuring` → resolve typed temporary/operation references, check source hashes and complete responsibility/reference assignments against reconstructed results; attach the checked metadata to the ChangeSet. Apply rechecks independently.
- `structuralSuggestions` → unresolved review/plan step; **not executable** until converted to a resolved assignment and operations.

Changed title/summary/content resets review/approved Nodes to draft; an edit of only
top-level `content.x-*` annotation keys does not. The compiler
and Apply share these rules; generic lifecycle patches remain forbidden. Prepared
`lifecycleChanges` exposes explicit transitions and content-triggered resets.
Same-Node edits and transitions require separate plans using the actual next
revision. See [lifecycle rules](apply-engine.md#node-설계-상태-전환).

### CLI commands

The installed CLI exposes read-only retrieval and the deterministic change
pipeline. For example, from an initialized project:

```bash
inspan search "상태"
inspan compile proposal.json --out plan.json
inspan prepare plan.json --out prepared.json
```

These commands do not run an AI agent. Change Planning can review and prepare the
modeled change. An execution session may subsequently use `apply` with the current
policy and genuine approval when required; neither Modeling nor Change Planning
applies it in its role. See [CLI](cli.md) for actual commands.

There is no `model` or `proposal` command group, and no natural-language entry
point that writes a Proposal: the host AI writes the Proposal JSON and
`inspan compile` compiles it. Only the subcommands listed by `inspan --help`
exist. Python module entry points (`python -m inspan.core.proposal_compiler`, `inspan.core.validate_proposal`,
`inspan.core.impact`) call the same functions. No LLM runtime
is required or called, and installing the CLI does not load agent instructions.

`init` creates `inputs/inbox/` and seven layer-named folders (`00-foundation` …
`06-features`) under `.inspan/inputs/`. They are optional sorting folders
for source material. Folder names do not determine a Node's layer: Modeling
assigns the layer by the decision a Node contains, and `ingest` records the
files it is given regardless of folder.
`inspan ingest` captures designated files and `inspan interview` records questions,
answers, source reading and Modeling handoff. See the [intake contract](intake.md).
Written Interview instructions use the host AI tool's readers and question UI;
the CLI does not provide OCR or an automatic semantic interview runner.
Likewise, there is no `inspan plan` command or automatic Change Planning loop.


## 구현 모듈

`core/proposal_compiler.py`는 ready Proposal만 미적용 ChangeSet으로 컴파일합니다. `core/query.py`는 에이전트용 읽기 전용 조회를 제공합니다. `core/apply_engine.py`는 승인 정책과 현재 상태를 검사하여 지원하는 ChangeSet 연산을 적용하고 중단을 복구합니다. 실제 승인 기록을 Modeling Agent가 만들어서는 안 됩니다. [Compiler](proposal-compiler.md)와 [Apply Engine](apply-engine.md)을 참조하세요.

## Inferred conclusions and answer handoff

A design value proposed with `basis: inferred` stays draft with an open `x-inferred` entry containing
`guess`, `question` and `blocking`. An estimate is a reference, not a confirmed requirement. Send question
answers through an `items` document and draft decisions through a separate `settle` document. Cite the
skeleton slot and actual scan sources; an AI's inference is not the user's `user_explicit` statement.
See the [scan workflow contract](scan-workflow.md) for evidence, approval and settlement restrictions.
