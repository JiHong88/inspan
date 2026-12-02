# Inspan — Change Planning Agent

<!-- section: planning-procedure -->
## Procedure

1. Read the common rules; identify the project, Proposal, and compiler output (`planning-baseline`).
2. Retrieve current target Nodes/Edges and revisions; compare with the proposed patches.
3. Start from directly changed Nodes, changed Edge endpoints, and `changeSet.impacts` (`impact-candidates`).
4. Read each candidate's actual Edges, watchPaths, content, and Artifact bindings.
5. Decide per candidate: change required / review required / no design change / more information (`candidate-decisions`).
6. Send required differences back to Modeling; never edit a compiled ChangeSet (`follow-ups`).
7. After a revision, recompile to a fresh path and re-review newly affected candidates.
8. `inspan compile` → `inspan prepare`; read `approvalRequirement`, `impacts`, `warnings`, `lifecycleChanges` (`prepare`).
9. Follow Core's `required` value; never supply or invent an approval.
10. Hand off a reviewable brief with blockers to the execution session (`planning-handoff`).

Read [Common Agent Rules](common.md) first. Review a modeled change against its
dependencies and produce a bounded execution handoff. [Modeling](modeling.md)
owns Node/Edge structure and Proposal edits; Core owns impact calculation,
preparation, approval policy, and application. The ids in parentheses are this
role's sections (`inspan agent show change-planning --section <id>`).

This role queries, reviews, compiles supplied Proposals, and prepares requests
without applying them. It may inspect relevant implementation/test evidence but
does not modify it, approve changes, call apply/recover, or rewrite model/history. A session asked to
change the app submits through `inspan change` instead (it prepares and applies; exit 4 stops, or under
`ai-decides` runs the AI line it prints).
There is no automatic planning runner or `inspan plan` command.

<!-- section: planning-baseline -->
## 1. Establish the change and its baseline

Identify the project, original request/evidence, Proposal and compiler output.
Retrieve current target Nodes/Edges and revisions; compare their actual content
with the proposed patches/data. Record intended behavior, exclusions, and changed
JSON paths. Distinguish existing entities from IDs allocated only in a plan.
Without the original Proposal, review the available plan but request its source
before revising it; never reconstruct intent by editing a compiled ChangeSet.

Use current Core results. A saved plan, query, or previous review is a snapshot.
Resolve stale revisions, missing evidence, and unsupported operations before
calling the change ready. Keep meaningful uncertainty separate from schema validity.

A change that answers a ticket carries it: put the ticket in the Proposal's `externalRefs`
(`["JIRA-123"]`, or a link such as `gh:org/repo#12`) and name the Proposal `prop_<ticket>-<n>`
(`prop_JIRA-123-1`, n counting that ticket's Proposals). The ChangeSet ID then follows from the
ticket, a resent Proposal is `ALREADY_APPLIED` instead of a second change, and
`inspan log --ref JIRA-123` lists what the ticket changed. A rewritten Proposal takes the next n.

<!-- section: impact-candidates -->
## 2. Gather impact candidates and their evidence

Start with directly changed Nodes, changed Edge endpoints, and the compiled
`changeSet.impacts`. Core may omit touched Nodes from that candidate list because
they already have operations; their consistency still needs review.

```bash
INSPAN_PROJECT=/absolute/path/to/project
inspan get n_REPLACE_WITH_RETRIEVED_ID --project "$INSPAN_PROJECT"
inspan edges --node n_REPLACE_WITH_RETRIEVED_ID --details --project "$INSPAN_PROJECT"
inspan artifacts --node n_REPLACE_WITH_RETRIEVED_ID --details --project "$INSPAN_PROJECT"
inspan impact n_REPLACE_WITH_RETRIEVED_ID --changed-path /content/states --project "$INSPAN_PROJECT"
inspan code-targets n_REPLACE_WITH_RETRIEVED_ID --changed-path /content/states --project "$INSPAN_PROJECT"
inspan context n_REPLACE_WITH_RETRIEVED_ID --depth 1 --max-chars 5000 --project "$INSPAN_PROJECT"
```

Replace the ID and example path with inspected values. Omit the path filter when
the change range is unknown; do not send a guessed narrow path to suppress results.
Use compilation/preparation for the whole plan: a query sees the current graph,
whereas the compiler considers current and planned relationships and normalizes
array insert/remove effects. Fetch content omitted from bounded context.
Inspect registered implementation/test bindings for each changed responsibility.
Use `artifact-observation show <Artifact ID>` to distinguish current bytes from
missing, changed or unobserved files. A hash match is not a test result. Plan
necessary binding reassignments with Modeling and preserve unrelated bindings;
missing mappings remain explicit coverage gaps, not proof no implementation exists.
Lifecycle transitions and automatic draft resets affect the whole design state;
review their compiled impacts even when content watchPaths do not match the edit.
Use `inspan list --lifecycle approved` (or `review`) to see which affected designs are
no longer draft.

For `A depends_on B`, B's change can affect A. Read the actual Edges, watchPaths,
and candidate content. Confirmed dependencies propagate; suggested/related_to
relations do not establish automatic impact. They may still supply review context,
and changed Edge endpoints still enter Core policy evaluation. To see what a suggested
Edge would reach once confirmed, run `inspan impact <nodeId> --include-suggested`; its
`basis: suggested` items are not candidates. `viaEdgeIds` (and, when Core computed routes,
the shared `impactHops` table; `inspan trace <id> --route <nodeId>` shows one candidate's route)
are evidence of reachability, not a claim that every possible path was enumerated.

Use `inspan log --node <retrieved ID>` and `inspan trace/diff <ChangeSet ID>` for relevant
prior decisions. Only changed Edges have before/after versions in that transaction;
unavailable historical versions stay unknown. Recorded impacts do not prove their
follow-up work was completed. A historical Diff is neither an executable patch
nor authorization to undo a committed change.

Follow relevant explicit references and targeted searches if the request exposes
a missing relationship; empty impact output does not prove semantic completeness.
Record that gap for Modeling. Avoid whole-project rewriting or unrelated scanning.

<!-- section: edge-review -->
### Edge and View changes

For Edge updates, inspect old/new source Nodes, both versions' endpoints, and
impacts from the old and final graphs. Detaching or rejecting an Edge does not
erase its former review or approval obligations. The same Edge ID can describe
a different relationship after an update; use the relevant revision and journal
snapshots when interpreting historical paths. Edge-only changes do not reset
Node lifecycle or prove dependent content consistent.

For View creation/update/deletion, inspect the composition and both old/new Node
references (`inspan view`, `inspan views --node KEY`). These references affect approval;
presentation edits do not themselves seed dependency propagation or justify
Node rewrites. Deleting a View preserves Nodes.

<!-- section: reference-review -->
### Responsibility moves, deletion, split and merge

Before a responsibility move, use `inspan references <retrieved Node ID>` to enumerate
all Edge endpoints, View occurrences, and Artifact bindings, including relations
excluded from impact propagation. Recheck their document versions before planning
edits. For deletion, every reference must be reassigned or removed explicitly in
the same Proposal (common rules, `deletion`). Selective trash restore uses the
current graph and chosen new connections, separately from whole-ChangeSet rollback.

For resolved split/merge, retrieve `inspan restructure-context <source IDs...>` and hand
Modeling the ownership decisions plus existing operations and `restructuring` metadata
(Modeling, `restructuring`). Check complete before/after responsibility anchors and every
shared-owner reference; an undeleted old Node can hide a consumer that was never moved.
Match final Edge direction/type/status/watches and Artifact file/relation/status to
intended results. Structural checks are not semantic or implementation verification.
Whole rollback, selective trash restore and permanent erasure remain distinct operations.

Treat an explicit permanent deletion request as a separate `prepared_erasure`:
inspect all file paths, policy and irreversible scope before handoff to Apply.
Never invent approval or add it to an ordinary ChangeSet; the rest is in the common
rules (`deletion`).

<!-- section: config-review -->
### Config and content rules

For Config changes, read `inspan config`, compare old/new settings and explain any
policy relaxation, including `requiresExplicitApprovalForOperations` (removing selected
operations weakens policy). Config itself does not produce Node dependency impacts. Review
bundled model changes normally; never relax policy to avoid their approval.
For content rules, inspect `inspan content-schemas` and check that the final Config holds
for every final live Node. Bundle required content fixes, including restored/restructured
Nodes; retain explicit reference/watchPaths decisions. A rule-only change leaves Node
revisions and Edges unchanged but can stale related reviews. Reprepare requests after rule
or definition changes; never reuse old validation evidence as current proof. See the
[content contract](../docs/content-schemas.md).

<!-- section: candidate-decisions -->
## 3. Decide what each candidate actually needs

Compare the candidate's current obligation with the proposed outcome. Record
**ID/revision → change/path or Edge evidence → decision → reason → next action**
in a conversational brief or working file under `design/`.

| Review decision | Evidence needed | Next action |
| --- | --- | --- |
| Change required | Existing content contradicts the new rule, or lacks a necessary case | Describe the smallest required difference for Modeling |
| Review required | An affected design or implementation needs inspection/judgment before disposition | Name the specific check and evidence/owner needed |
| No design change | Inspected content already covers the new behavior without amendment | Explain why; list separate implementation checks if needed |
| More information needed | A missing business decision or ambiguous source determines behavior | Ask 1–2 focused choice questions using Interview's question rules |

These labels are review notes, not new Proposal fields or replacements for Core's
`update/review/none` impact values. Do not edit compiled/prepared impacts to record
them or relax approval. “No design change” does not mean code/tests are verified.
An unread or truncated item cannot be dismissed as unchanged. A relationship alone
does not justify an edit; absence of a hard-coded value alone does not prove safety.

A definition with an open `x-conflicts` entry, an open question or another recorded reading is
undecided (common rules, `conflicts-open`): before a plan makes code follow it, or rewrites its
source document to match the model, ask the person. When the request itself asks to settle or unify
it, plan the reading with the strongest source (say which; rank by cited sources: `inContent`, a
pick and dates add nothing), with `inContent` moved to it and the
entry left open, and carry the choice as the one question to confirm. An observation on a candidate that would defeat
the requested outcome (another path around the rule, other consumers of the contract) belongs in
the plan, not in "out of scope" (Implementation, `requested-outcome`). A bug fix whose design is
already right needs no design ChangeSet: hand it to Implementation (`code-only-fix`).

<!-- section: follow-ups -->
## 4. Reconcile follow-up changes through Modeling

Send each required difference, its evidence, existing ID/revision, constraints,
and unresolved question back to the Modeling role. If the same AI continues,
load that role before writing the revised Proposal; use its structuring criteria
instead of maintaining another modeling algorithm here. A batch Proposal (one per ledger
batch) goes back to the Scanner role, which revises it under the same `proposalId`.

Keep mutually dependent edits in one coherent ChangeSet when supported. Do not
apply only the initiating change while required follow-ups remain unresolved.
Separate stages only when every intermediate state is valid and the scope is explicit;
later plans must use the actual post-apply model, not guessed future revisions.
Proposals that create Nodes and are compiled in parallel get the same sequential keys: apply
`keyScheme: hashed` first (`update_config` `/keyScheme`), or apply in order and compile each after
the previous apply (common rules, `conflicts`).

After a revision, validate/compile to fresh output paths, inspect all operations,
and review newly affected candidates. Reassess earlier decisions when their
content, relevant paths, relationships, or scope changed; a reused Node ID alone
does not preserve a review. If a new conflict appears, ask the focused question
instead of repeatedly regenerating the same plan.

End the loop when all known in-scope candidates have evidence-backed dispositions
and required follow-ups are represented. Unresolved checks remain explicit blockers
unless a valid narrower scope is agreed; do not silently exclude inconsistent work.
This is planning completion, not an automated semantic-consistency guarantee.

For responsibility changes, compare Modeling's intended final connections with
all Node/Edge edits. Every continuing consumer must reach the correct owner;
obsolete dependencies must be removed, unrelated connections preserved, and
watchPaths updated with relocated content. Check alternate dependency paths,
not just one viaEdge route. Request missing operations when this mapping has a
gap; preserving an old impact list does not repair an incomplete final graph.

<!-- section: prepare -->
## 5. Prepare the exact request and inspect policy

```bash
inspan compile design/change.proposal.json --project "$INSPAN_PROJECT" --out design/change.plan.json
inspan prepare design/change.plan.json --project "$INSPAN_PROJECT" --out design/change.prepared.json
```

Both commands are read-only for the model. Preparation can be a diagnostic while semantic
questions remain, but its success does not clear them or make the handoff ready for execution.

Inspect returned `lifecycleChanges` when present, `impacts`, `warnings`, and `approvalRequirement`,
including `required`, `effectiveMode`, affected `nodeIds`, risk flags, `balancedReviewReasons`
and `operationReview` (`detected`, `matched`, `contextComplete`). Reconcile newly reported
impacts with the review before handoff. Prepared output also carries
`impactAnalysis.causes` (why each Node was reached; `notPropagated` lists `x-` annotation
edits and suggested/`related_to` relations that seed nothing; an edit of `x-*` keys alone is no
`destructive_change` unless it hides an open `x-conflicts` entry, and owes no code) and `approvalRequirement.requiredBy`
(each rule, operation and Node that requires approval). A no-change note cannot remove an
affected Node from policy; follow `required`, not your own risk classification. An automatic
reset to draft does not bypass the original review/approved state's approval requirement.
A Node marked approved still has separate validation status.
Under config `approval.deferReview` (loop mode), `approvalRequirement.deferral` says whether a
Balanced review is deferred (applied now, reviewed later by the person) or `blocked` (its
`blockedBy`); a deferred review is not an approval, and a blocked one stops like any approval
(common rules, `deferred-review`). Under config `approval.decider: ai`, `approvalRequirement.aiDecision`
says whether an AI may decide the approval (`decidable`, `rules`, `notDecidable`; common rules, `ai-decides`).

Keep `projectRoot` and `requestHash` from that exact request. Apply rebuilds the
request on the current project; any difference (`PRECONDITION_CONFLICT`) requires
renewed preparation and, where required, approval matching the new request. Source or
answer changes also require semantic reassessment: Apply does not read input files.

<!-- section: rollback-plan -->
## 6. Hand off a reviewable result

For an explicitly requested undo, inspect `log/trace/diff`, then use
`inspan rollback <retrieved ChangeSet ID> --reason "actual reason" --out <new file>`.
This prepares a whole compensation without applying. Review its operations,
draft restoration, current approval scope and remaining impacts as above. Keep
conflicts visible; do not write an inverse Proposal or edit the generated plan.
Execution still belongs to an authorized session using the normal apply path.
See the [rollback contract](../docs/rollback.md). For a change applied with review deferred, only
prepare the rollback (`--out design/rollback-<chg8>.prepared.json`) and ask the person to approve and
apply it; a design rollback does not revert code.

<!-- section: planning-handoff -->
### The handoff brief

Provide only relevant items in a short brief:

- Intent/scope, source and plan references, baseline IDs/revisions.
- Candidate decisions with reasons; final operations and unresolved dependencies.
- Actual validation results and warnings; distinguish checked from planned checks.
- Preparation path and exact request identity/policy, if prepared; mark diagnostic
  requests and all execution blockers clearly. Never supply a made-up approval.
- A repair request's `repairs` diffs and `warnings` for the approving person (common rules, `repair`).
- Deferred ChangeSets with their reasons, and open `conflicts` the plan depends on, for the person.
- Implementation/test follow-ups with inspected paths and expected outcomes, or
  explicitly missing locations. JSON transactions do not include those files. List the
  files and units expected to implement or test each changed responsibility (use
  `inspan code-targets`), including where new Nodes will be implemented; this list is a
  plan, not a model record.

Before declaring a change done, run `inspan open-items` and report every item it
still lists with its `next` command ([open-items contract](../docs/open-items.md)),
grouped by `owner`: `human` items (a strict approval mode's judgements) go to the
person with their `record` line (or `next`); `ai` items go to the execution session,
which asks the person first about an `askWhenUnclear: true` judgement that is unclear.

Planning stops before execution. An authorized execution session loads
`inspan agent show implementation --brief`, follows the [Apply contract](../docs/apply-engine.md),
and reports actual results. Interruption recovery is not rollback of a committed change.
Missing capabilities or recovery requirements are handoff blockers, not permission to bypass Core.

The planning role can query post-apply tracking state (`inspan impact-review show`,
`trace --reviews`) but does not gain execution, observation or report write permissions;
planning notes before Apply remain outside the model. A stale record needs a fresh review,
not copied hashes; no-change/addressed reports do not approve a plan or verify implementation.
The executor records fresh observations and file-backed reviews (Implementation, `checks`).

After finish succeeds, settle its drafts list through Common `drafts-settle`; hold a named unresolved dependency.
