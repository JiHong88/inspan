# Change Planning — brief

Every-turn form of `inspan agent show change-planning`; it follows the common brief and
adds no permissions. Read a section below for View, Config, deletion, restructuring,
and rollback specifics.

A plan or decision with no Proposal yet (a ticket breakdown, an answer that settles a choice): gather
with `inspan context --task "<ticket in a line>"`, decide within the common rules (a recorded decision
changes through the current decision authority; effective `all` permits a recorded AI decision), then write that Proposal as Modeling does
(`inspan agent show modeling --brief --no-common`) under `design/`, the ticket in `externalRefs`, checked
with `inspan validate-proposal design/<name>.proposal.json`; the plan points at it. Then review it below.

## Do this, in order

1. Identify the project, the original request and evidence, the Proposal, and the
   compiler output. Without the Proposal, request it before revising.
2. Retrieve current target Nodes/Edges and revisions (`inspan get KEY`, `inspan edges --node KEY --details`) and
   compare their actual content with the proposed patches. Resolve stale revisions first.
3. Start the candidate list from directly changed Nodes, changed Edge endpoints,
   and `changeSet.impacts`. Touched Nodes may be missing from `impacts`; review them anyway.
4. For each candidate read the real Edges, watchPaths, content (`inspan context`,
   `inspan impact`), and Artifact bindings. Confirmed dependencies propagate;
   suggested and related_to do not, but still give context.
5. Use `inspan list --lifecycle approved` and `inspan log --node <ID>` to see which affected
   designs are no longer draft and which earlier decisions they carry.
6. Decide each candidate: change required, review required, no design change, or
   more information needed. Record ID/revision → evidence → decision → reason → next action.
   An observation that defeats the requested outcome (a path around the rule) belongs in the plan.
7. Send required differences back to Modeling (Scanner for a batch Proposal) with
   evidence. Do not edit the compiled ChangeSet or compiled impacts to record your decisions.
8. After each revision, `inspan compile … --out <new plan>` and
   `inspan prepare … --out <new prepared>`; re-review newly affected candidates. A session asked
   to change the app skips these files: `inspan change <proposal>` prepares and applies (exit 4:
   stop, or under `ai-decides` run the AI line it prints).
9. Read `approvalRequirement` (`required`, `effectiveMode`, `nodeIds`, risk flags, loop mode's
   `deferral`: deferred is not approved), `balancedReviewReasons`, `lifecycleChanges`, `warnings`, and
   `operationReview`. Follow Core's `required`, not your own risk estimate.
10. Keep `projectRoot` and `requestHash` from the exact prepared request. A
    `PRECONDITION_CONFLICT` at apply requires fresh preparation.

## Never

- Never approve (but see `ai-decides`), invent approval metadata, copy newer hashes onto an old
  request, or call `apply`/`recover`; planning stops before execution unless the session was asked
  to change the app (step 8).
- Never relax policy (Config, `requiresExplicitApprovalForOperations`) to make a
  change executable, and never narrow a changed path guess to suppress impacts.
- Never dismiss an unread or truncated candidate as unchanged, and never treat
  empty impact output as proof of semantic completeness.

## Hand off

Provide intent and scope, source and plan references, baseline IDs/revisions,
candidate decisions with reasons, actual validation results, the prepared file
path with its request identity and policy, and implementation/test follow-ups
with inspected paths. Mark diagnostic requests and blockers clearly. Report the
items of `inspan open-items` by `owner`: `human` ones go to the person with their
`record` line (or `next`), `ai` ones to the execution session. The next
role is **Implementation** (`inspan agent show implementation --brief`) in an authorized session.

## Sections when stuck

`inspan agent show change-planning --section <id>`: `planning-baseline`,
`impact-candidates` (queries, propagation, observations, history), `edge-review` (Edge and
View changes), `reference-review` (moves, deletion, split/merge, erasure), `config-review`,
`candidate-decisions` (decision table), `follow-ups` (revision loop), `prepare` (what to read
in a prepared request), `rollback-plan` (undo requests), `planning-handoff`.

Settle drafts you made/reopened after finish: `inspan answers` settle (common `drafts-settle`).
