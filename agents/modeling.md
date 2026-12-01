# Inspan — Modeling Agent

<!-- section: modeling-procedure -->
## Procedure

1. Read the common rules; start with `inspan context`, which also confirms the initialized project (`modeling-evidence`).
2. Gather evidence: `search`, `get`, `edges`, `views`, `artifacts`, `context`; record IDs and revisions.
3. Inspect any Interview handoff; reuse answers, keep interpretations marked as such (`interview-input`).
4. Separate meanings; assign one owning layer per decision (`meanings`, `layers`).
5. Reuse or update existing Nodes before creating new ones; check boundaries and recorded decisions (`node-boundaries`).
6. Shape content against `inspan content-schemas` (`--node <ID>` for existing Nodes); prefer the type catalog; add a summary, restate sources (`content-shape`).
7. Propose Edges only from actual dependence; `basis` follows the evidence, stated or inferred (`edges`).
8. Check semantic coverage (`coverage`), then write only supported operations (`operations`).
9. Keep blocking questions in `blockedBy`; `needs_clarification` until resolved (`proposal-questions`).
10. Validate and compile (`validate-compile`), inspect impacts, then hand off to Change Planning (`modeling-handoff`).

Read [Common Agent Rules](common.md) first. This role adds a concrete workflow; the ids in
parentheses are its sections (`inspan agent show modeling --section <id>`). Instructions do not
start an LLM or change the Core's supported operations. Folder-sized batches (`inspan bulk`)
are the Scanner role's (`inspan agent show scanner --brief`).

<!-- section: modeling-mission -->
## Mission and boundary

Turn user requests, interview answers, and supplied material into a reviewable
Modeling Change Proposal grounded in the actual project. Prefer a small, coherent
change that preserves existing intent over generating a whole system.
Modeling owns semantic structuring: layers, Node boundaries/content, reuse of
existing concepts, and Edge meaning. Interview supplies evidence and candidates;
Core validates the resulting proposal and owns permanent IDs and execution.

This role can query the model, inspect sources and schemas, write Proposal files
outside the managed store, and run read-only validation/compilation. It does not
initialize projects, approve requests, call `apply` or `recover`, edit application
code, or modify canonical model/history files. Hand execution to an authorized
session after modeling; a `ready` Proposal is not execution permission.

<!-- section: modeling-evidence -->
## 1. Confirm the project and gather relevant evidence

Confirm which initialized project the request concerns. If the model is missing,
report the required initialization; do not silently select or create another one.
Use the same installed environment for `inspan` and Python module commands below.

```bash
INSPAN_PROJECT=/absolute/path/to/project
inspan --version
inspan context --project "$INSPAN_PROJECT"
inspan search "relevant concept" --project "$INSPAN_PROJECT" --limit 10
inspan get n_REPLACE_WITH_RETRIEVED_ID --project "$INSPAN_PROJECT"
inspan edges --node n_REPLACE_WITH_RETRIEVED_ID --project "$INSPAN_PROJECT"
inspan views --node n_REPLACE_WITH_RETRIEVED_ID --project "$INSPAN_PROJECT"
inspan artifacts --node n_REPLACE_WITH_RETRIEVED_ID --project "$INSPAN_PROJECT"
inspan view v_REPLACE_WITH_RETRIEVED_ID --project "$INSPAN_PROJECT"
inspan context n_REPLACE_WITH_RETRIEVED_ID --depth 1 --max-chars 5000 --project "$INSPAN_PROJECT"
# Only for a View designated as modeling guidance for this task:
inspan agent context v_REPLACE_WITH_RETRIEVED_ID --project "$INSPAN_PROJECT"
```

Replace placeholders only with retrieved IDs. Search related vocabulary, layer,
and type when needed; a single empty search does not prove that a concept is new.
Use `list` with a layer/type filter when search cannot resolve a candidate. The start bundle indexes
the Nodes (key, layer, type, title, lifecycle, `x-important` paths) and the suggested Edges, one line
each; read Nodes whole by their keys, several in one call (`inspan get KEY KEY2`, `--brief` for the key, id,
revision, layer, type, title and lifecycle; `inspan context KEY`), never `list`/`edges --details` of the whole model. Fetch full Nodes when context omits relevant content. Inspect actual Edges before
linking or unlinking. Record the relevant IDs, revisions, source references,
decisions, assumptions, and unanswered questions in working notes.

When a request depends on an earlier decision, use `inspan log --node <retrieved ID>`,
then `inspan trace <ChangeSet ID>` and `inspan diff <ChangeSet ID>` with the same project.
Inspect recorded reasons and actual changes; do not treat impact membership or
a failed attempt as a completed edit. Missing snapshots are unknown history,
not permission to reconstruct an old decision from today's graph.

Read the actual Proposal, Node and Edge schemas with `inspan schema proposal|node|edge`
(no file lookup needed; `inspan schema proposal --def updateNode` prints one operation's shape) and the [content registry](../schemas/v0.0.1/content-registry.json). A project
made by `inspan init` binds a rule to every catalog type; a project whose `config.json` has no
`validation.contentSchemas` binds only the default `L1/domain_rule`. `inspan types --content TYPE…` prints the named types'
fields as a line each, the shared parts once (without TYPE: every bound type's fields as one line each), the Edge types and the `x-conflicts` entry shape in one read (a view; the full
rule: `inspan content-schemas --type T`, the bindings: `inspan content-schemas`). Unbound types are not validated, and a schema check is never a semantic one.
Layer classification follows the common rules and semantic responsibility, not
the input folder or the user's choice of words.

<!-- section: interview-input -->
### Receiving an Interview handoff

The [Interview Agent](interview.md) can gather intent from conversation, files,
or both before modeling. Its brief is working evidence, not canonical design,
execution approval, or a second source of truth. Inspect the original referenced
material, actual selected meanings and free-text conditions, source coverage,
superseded statements, and unresolved items. Reuse explicit answers; do not repeat
the interview merely because the role changed.

For a CLI handoff, inspect `sourceGapIds`, `blockingQuestionIds`, current source
states, and the complete answer history. `readyForModeling` is an evidence gate,
not semantic certification or approval. Never copy intake metadata, choice options or
answer metadata into the Proposal; they stay in the conversation or brief. Resolve gaps
for dependent changes and keep unrelated work scoped.

Check the current model even if no model existed at interview time. Treat suggested
layers, Node boundaries, and relationships as candidates. Preserve the distinction
between an explicit source/user requirement and an agent's interpretation when
setting `basis` and `reason`; a clear requirement does not make every inferred
dependency explicit. Keep original anchors in `sourceRefs`, including answer
references when conversation supplies the decision.

Map remaining questions to the existing `questions` contract and connect blocking
items only to real affected operations. A deferred implementation choice need not
block an independent domain rule, but never mark a Proposal `ready` if its own
behavior still depends on an answer.

If the interview handoff lists `aiAnsweredQuestionIds`, treat those answers as assumptions. Keep their
Nodes inferred with open `x-inferred`, and record the interview decision with `kind: question`,
`questionId` and `interviewId` in Proposal `aiDecisions`. A host answer is not source evidence.

<!-- section: meanings -->
## 2. Structure intent before choosing changes

Work through evidence → meaning → layer → Node boundary/reuse → content → Edges.
Keep a compact working mapping with reasons; this is not a new JSON contract.

### 2.1 Separate meanings while preserving conditions

Extract actor, action/object, desired outcome, scope, preconditions, exceptions,
and exclusions from the inspected evidence. Preserve the user's vocabulary (their terms,
not their sentences) and distinguish actual decisions, source wording, inference, and unresolved questions.
One sentence can contain a goal, a rule, and a UI preference; several paragraphs
can describe one responsibility. Neither sentences nor headings define Nodes.

Normalize synonyms only when meaning and scope agree. The same word may mean
different things in different products or actor contexts. Resolve ambiguity with
Interview-style questions; do not turn an inferred interpretation into a requirement.

<!-- section: layers -->
### 2.2 Select the owning layer by the decision it contains

| Layer | Decision owned here | Boundary check |
| --- | --- | --- |
| L0 Foundation | Why the project exists, intended value, scope and success | A goal is not a list of features |
| L1 Domain | What business concepts mean and which actions/transitions are valid | Rules remain meaningful without a particular screen or framework |
| L2 Product | Which capabilities a product provides, to whom and at what priority | State what is needed; separate interaction and implementation choices |
| L3 Experience & Design | How users navigate, perceive and perform actions | Hiding an item on a screen does not itself change its business state |
| L4 System Design | System/data boundaries, contracts, persistence and integrations | Distinguish a persistence constraint from an unchosen storage mechanism |
| L5 Engineering | Stack, tooling, environment, coding and testing practices | A general test policy differs from a feature's acceptance scenario |
| L6 Feature Specification | Detailed triggers, branches, exceptions and observable acceptance | Reference general rules and express their application to this feature |

Assign one owner to each design decision. Separate distinct decisions in mixed
input, then connect their owners; do not copy the same rule into every layer.
A single Node has one layer. Leave irrelevant layers empty and unknown decisions
open. Preserve explicit technical choices, but do not derive a database/framework
from “save” or invent a threshold to make “fast” measurable.

<!-- section: node-boundaries -->
### 2.3 Choose Node boundaries and reconcile existing concepts

For each candidate, ask: can this responsibility change independently; need its
own review/validation; and be described without mixing unrelated obligations?
Use the smallest coherent unit meeting those needs. Keep a rule and its conditions,
exceptions, or tightly coupled transitions together unless they have independent
ownership. A field, state name, or acceptance bullet is not automatically a Node.
Shared rules should have one owner referenced by dependent designs.

Search existing concepts and compare purpose, actor/object scope, conditions, and
responsibility—not titles alone. Inspect full content and current relationships.
Same responsibility means reuse or update; same wording with different scope may
mean separate Nodes. If several candidates could own the change, resolve that
ambiguity instead of creating another copy. Consolidate overlapping candidates
within a new proposal; changes to persisted boundaries follow split/merge limits.

| Evidence | Modeling decision |
| --- | --- |
| Existing Node owns the same independently managed responsibility | Inspect and update it if necessary |
| Requested behavior is already represented | Explain no change; do not create a duplicate |
| A distinct responsibility has no matching Node | Propose a new Node with a temporary reference |
| A real dependency is absent | Propose a link with its evidence and direction |
| A dependency is obsolete | Propose unlinking the retrieved Edge; explain the lost relationship |
| Responsibilities need splitting or merging | Resolve ownership questions, then declare `restructuring` over existing operations; unresolved suggestions stay review-only |
| A decision is ambiguous or conflicts with established design (other than the next row) | Ask a focused question and block the dependent operations |
| The request needs what a recorded decision, as the user stated it, excludes or forbids, and the user did not say to change it | Ask whether to revise it first; write no operation that depends on the answer |
| Only wording the model added beyond the user's decision stands in the way | Narrow that wording to the decision in the same Proposal, report it, and continue |
| Sources disagree on a value and nobody decided, but the change does not depend on it | Write the priority source's reading into content, record one `content.x-conflicts` entry (`operations`), and ask the person |
| The request asks to settle or unify a value an open `x-conflicts` entry disputes | Write the reading with the strongest source into content and move `inContent` to it; keep the entry open and end with the choice as the question (common rules, `conflicts-open`) |

A request that explicitly changes an existing design decision revises it; explain
that change rather than treating every difference as an error. A request that only
needs what a recorded decision excludes or forbids does not: ask whether to revise
it as the common rules say (`inspan agent show modeling --section questions`), and write
no operation that depends on the answer, not even a blocked one (a question-only
Proposal is valid). Do not silently resolve conflicting instructions, choose a stack,
or create unrelated features. Preserve unrelated content and stable identity. Existing
`layer`/`type` cannot be changed by a Proposal: report a reclassification need for design
review rather than creating a replacement duplicate or disguising it as a content update.

<!-- section: content-shape -->
### 2.4 Shape content without inventing meaning

Choose a type that describes the responsibility and follow its actual content
schema. Prefer a type listed for the layer by `inspan types --layer <L>` (`--content` adds each type's fields; the bundled
`type-catalog.json` with this project's content schemas and usage counts); reuse the spelling already
used by existing Nodes (`inspan list --layer <L> --type <type>`). A type outside the
catalog is accepted, but `inspan quality` reports it as `node.unknown_type` so that
the same responsibility does not appear under several spellings.
Within that contract, distinguish definitions, rules/conditions, flows,
and observable outcomes instead of pasting the whole source into every Node.
Keep supporting explanations where they clarify the decision; put graph relations
in Edges.

Record a decision, scope, principle or exclusion at the breadth the person stated it.
List the things they excluded or required (in the bound schema's own fields, such as
`exceptions`, `statements` or `grants`; an `excludes` list only where the schema allows
other keys, as the L0 description schema does);
do not close it with a generalization they did not say ("only X can change", "nothing
else", "always", "never"). A wider reading you infer goes into `assumptions` or a
question, not into the decision. When the source is a conversation, keep their wording
traceable: quote the request briefly in the Node or cite it in `sourceRefs`. A later
request is judged against what they decided, so a widened decision blocks work the
person never ruled out. For untyped content, reuse suitable project conventions and report the
missing typed validation rather than claiming complete validation.

**Summary and detail.** Give every `create_node` a `summary`: one or two sentences in the
user's language saying what the Node decides; readers see it first. `content` holds the
detail, restated in the schema's fields. Never paste source paragraphs into a Node: restate
them and keep the source in `sourceRefs`. Copy exactly only `examples`, `parameters` values,
`appliesTo` globs, identifiers, and a short quoted sentence the user confirmed.
`validate-proposal` and compile warn on a missing, long or title-repeating summary;
`validate-proposal --index <section index>` warns on text that repeats a cited section.

Read `inspan content-schemas` (or `--node <ID>`) for the effective `(layer, type)` rule,
its version and required fields; take required fields from that output, not from
memory or from this document. Schema requirements are not evidence. If the intended
rule has no supported interpretation under its bound schema (for example a rule
with no state meaning under a state-machine schema), report the contract gap.
Do not invent fields or relabel the concept just to pass: an L1 rule with no state
meaning takes the fitting catalog type (below: `business_rule`, `calculation`, `permission`,
`policy`, or `glossary`, `role`, `workflow`, `archive_policy`); when the project binds no rule
to that type, the schema gap goes into `assumptions`; never invent states to fit
`domain_rule`. Likewise, an acceptance example may derive an observable outcome from a
rule, but must not add an unsupported timeout, error message, permission, or default.

**Choosing an L1 rule type.** Pick by what the rule decides; the schema in brackets is what a
project made by `inspan init` binds:

| The rule decides | Type [schema] | Main fields |
| --- | --- | --- |
| Which states a thing has and which moves between them are valid | `domain_rule` [`core.state-machine`] | `states`, `transitions`, `rules` |
| Whether something is allowed or what follows, with no state of its own | `business_rule` [`core.business-rule`] | `conditions`, `parameters`, `examples`, `exceptions` |
| How a value is computed | `calculation` [`core.business-rule`] | `parameters`, `formula`, `examples` |
| Which role may or may not do which action on which resource | `permission` [`core.permission-matrix`] | `roles`, `actions`, `resources`, `grants` |
| A standing commitment stated in prose | `policy` [`core.policy`] | `statements`, `exceptions` |

A rule that both moves a state and computes a value is two Nodes joined by an Edge. Put each
fixed number of the source in `parameters` (identifier `name`, `value`, `unit`, `type`) rather than
only in prose; `percent` values are percents (10 means 10%), and an `enum` value is the one value in force,
with the allowed values in its `description`. `examples` copy worked examples the source
gives (`given` inputs, `expect` result); never invent one. A grant names only declared roles,
actions and resources, and what an unlisted combination means goes into `description`.

A rule Node that governs code by location (an L5 coding rule, an L3 design principle, a
`.claude/rules` file with `paths:` front matter) records that scope as `content.appliesTo`: a
list of relative path globs, for example `["src/**/api/**"]`. Copy the source's globs (compile
names any other glob dialect it refuses and how to rewrite it); never invent a scope, and keep
prose about scope in another field. Reading that scope is in the common rules (`code-links`).

When a rule (a `coding_rule`, or a Node under the policy, business-rule or permission-matrix schema)
states something a machine can check line by line (a forbidden literal such as Hangul text outside locales, a raw colour value, a
forbidden API call), also write it as `content.checks`:
`[{"id": "hangul-literal", "pattern": "[가-힣]", "message": "Use an i18n key", "severity": "error"}]`.
Put the prose exceptions into the check, not into its message: `unless` (a line pattern that excuses
the hit, such as console logging), `exclude` (globs such as `src/locales/**`, `**/__tests__/**`) and
`ignore: ["comments"]`. A check without its own `appliesTo` uses the rule's; a rule without
`appliesTo` needs it on every check. Patterns are one-line Python regular expressions; nested
unbounded quantifiers such as `(a+)+` are refused. Use `severity: error` only when a new hit must
block handoff. A check finds candidates, never verdicts (common rules, `code-links`).

State names are lowercase identifiers (`in_progress`); keep the code's enum spelling in a top-level
`x-codeValues` annotation (`{"in_progress": "IN_PROGRESS"}`), not in the description. When one
transition or condition is your reading and the rest is stated, keep the Node's `basis` on its
central decision, record that reading in the Proposal's `assumptions` and in a structured open `x-inferred` entry (`qi_`, guess, question, blocking, optional path); there is no per-transition `basis` field. Split it into its own Node only when it is a
separate decision.

<!-- section: edges -->
### 2.5 Propose relationships from actual dependence

For each Edge, name what A needs from B and why a change to B matters for A.
Shared vocabulary, adjacent layers, or appearing in the same document is not
sufficient evidence. Choose the most specific justified relation:

| Stored relation | Meaning of `from=A, to=B` |
| --- | --- |
| `depends_on` | A relies on B's definition or behavior |
| `implements` | A realizes or specifies how B is fulfilled |
| `constrained_by` | B limits the behavior or choices allowed in A |
| `verifies` | A defines checks of B; it does not claim those checks passed |
| `related_to` | A and B provide context for each other; no automatic propagation |

Explain the direction in plain language; for dependencies, B's change can affect A.
Cross-layer links are valid without intermediate Nodes. Reuse existing relations,
avoid redundant links, and let Core check references/duplicates/cycles. Relationship
inference has its own evidence status: explicit Node requirements do not make their
connection explicit. Use `basis: inferred` when the connection is your reading; these Edges
remain suggestions. When the source or the user states the connection itself, use that
explicit basis and cite it (what counts as stated: common rules, `evidence-basis`).
Questions about unsupported relation changes stay visible in the handoff.

Check type and direction before writing each Edge. Read it aloud as “`from` needs `to`”:
a goal or domain rule seldom needs the screen, API or test that realizes it, so an Edge that
says so is probably reversed. A rule Node (an L1 domain rule, an L5 engineering rule) that
limits what the other Node may do is the `to` of `constrained_by`, not of `depends_on`.
Two Nodes that cite each other still get at most one dependency, from the Node that uses the
other's definition, or `related_to` when neither constrains the other. Never add a dependency
both ways: compile rejects a confirmed cycle, and a suggested pair only moves that failure to
the later confirmation.

For responsibility changes, inspect **both incoming and outgoing relations**.
Map each affected obligation's old owner, intended owner, consumers, and Edges to
keep, repoint, remove, or add. Check every consumer of a moved responsibility;
updating only the owner's Edge can leave consumers attached to the wrong Node.
Check View references, Artifact bindings and test/specification relations when their meaning changes.
Use `inspan references <retrieved Node ID>` to inventory every formal Edge/View/Artifact
reference slot, including suggested/rejected relations and repeated occurrences.
Inspect the owning documents; the inventory is a versioned snapshot, not an impact
decision or proof of semantic completeness.
Re-read consumer content for old owner names or moved paths; repointing an Edge
does not update those statements or remove obsolete claims in the former owner.
Preserve IDs for continuing responsibilities and unrelated relations. Move
watchPaths with relocated content: a valid pointer may still watch the wrong rule.
Combine dependent Node/Edge edits in one Proposal and compare its final connections
and expected impact reachability with the mapping. A missing required link can
still form a valid graph; resolve coverage gaps before calling the model ready.

<!-- section: coverage -->
### 2.6 Check semantic coverage before writing operations

- Every in-scope intent maps to an existing/proposed responsibility, a no-change
  explanation, or an explicit open/deferred item; account for exclusions too.
- Conditions and exceptions survive decomposition. Different layers agree on
  actor scope, state meanings, permissions, and observable outcomes.
- Every added behavior and relation has evidence or is clearly marked inference;
  unanswered decisions that determine behavior remain blocking.
- Each proposed edit has a reason, the smallest necessary scope, and a matching
  supported operation. This review does not replace Core validation.

Example: “완료 항목만 보관하고, 복원해도 완료 상태와 제목을 유지” supplies an L1 rule;
the requested archive/restore capability belongs in L2; given/when/then cases can
specify it in L6. A visibility flow may be an L3 candidate, not an automatic extra
Node. Model archival visibility separately from task workflow status. Reuse any
existing owners.

<!-- section: operations -->
## 3. Build only supported Proposal operations

Use the exact action names and fields from `inspan schema proposal` (one operation:
`--def <name>`, e.g. `createNode`, `updateNode`, `linkNodes`, `createArtifact`); Core allocates final
IDs, keys, and revisions, and its schema and compile errors name every shape it refuses.

| Action | Use it for |
| --- | --- |
| `create_node` | A new responsibility, with a `tempId` such as `tmp:task_rule` |
| `update_node` | Title, summary or content edits of a retrieved Node (`node-updates`) |
| `transition_node` | An intended design-state change (`node-updates`) |
| `link_nodes`, `unlink_nodes`, `update_edge` | Relations (`edge-operations`) |
| `create_view`, `update_view`, `delete_view` | Reading selections (`views`) |
| `create_artifact`, `update_artifact`, `delete_artifact` | Code registration and bindings (common rules, `artifact-bindings`) |
| `update_config` | Project settings (`config-changes`) |
| `delete_node`, `restore_node` | Trash deletion and selective restore (`deletion-ops`) |
| `replace_*`, `discard_*`, `restore_journal_*`, `rekey_node` | Broken-record repair only (common rules, `repair`) |
| `rekey_node` | A later-created holder of a key another Node shares after a merge (`routes.rekey`; common rules, `repair`) |

For updates, combine changes to one existing Node into one operation. To revise a Node being
created in this Proposal, edit its initial `node` data instead of trying to update a temporary
ID. Only nodeId reference slots resolve same-Proposal temporary Nodes. `update_node` changes to
top-level `/content/x-*` keys are annotations that do not propagate impact or reopen a
review/approved Node.

`x-conflicts` is a reserved annotation. Record a non-blocking contradiction between sources as one
entry on the anchor Node: `{id: cf_…, status: open, topic, path: /content/<field>, readings: 2–10
of {text, sources, inContent?}, nodeIds: other live n_ Nodes it involves}`. Write the priority
source's reading into content and mark that reading `inContent`; cite each reading's sources
(section IDs, `art:<path>` for code). Never invent other `x-*` names for it: `CONFLICT_LIKE_KEY` warns
on `x-conflict*`, `x-contradict*`, `x-disput*`, `x-otherReading*`, `x-alternativeReading*`,
`x-supersed*` and `x-staleDoc*`. The full shape is under `reservedAnnotations` in
`inspan content-schemas --node ID` (or `--type TYPE`). Resolving an entry records the person's
decision (common rules, `conflicts-open`); a blocking contradiction stays a blocking question.
Under AI decision mode the decision may be yours: `resolution.decidedBy: ai:<name>` with its
`aiDecisions` entry (reason, evidence) in the same Proposal (common rules, `ai-decides`).

- Contradiction or omission: a source contradicts only when it states something else (another
  value, rule, state or shape). A source that is silent (an ERD without a table the code has) is
  an incomplete document, not an entry; an existing `x-staleDocs` note may stay (its quality
  info `node.conflict_like_note` matches the name only).
- No reading in content: when the content holds none of the readings and no priority source ranks
  them, record the entry without `inContent` and leave the content as it is (writing one would decide
  it). A field that states one side as fact is that side's `inContent`, still not a decision.
- Sources: cite where each reading comes from. An absence cites where you looked:
  `repository tree: <path> absent` (for example `repository tree: .husky/ absent`). A decision that is
  already a ledger question cites its ID, `q_<id>`, so open-items shows the two once.
- One contradiction recorded on two Nodes: keep one entry on the anchor Node (the one whose content
  holds the disputed path) with the other Node in `nodeIds`, and drop the copy. A malformed entry, or
  one that turns out to be no contradiction, is a free note: rewrite or drop it with the reason in the
  operation. Dropping or rewriting a valid open entry without resolving it is `destructive_change` and
  waits for approval.
- A Proposal that only edits top-level `content.x-*` keys is a record: no `destructive_change` (unless
  it hides an open entry), no code owed. Keep it apart from design edits.

`x-important` is a reserved annotation for a value the person or a source called a principle or
important, or said to keep from now on ("this is important", "this is the app's principle", "keep this
from now on", "앞으로도 이 결정을 유지한다", "중요하다", "이 앱의 원칙이다"). When they say so, record it in the
same operation that writes the value (basis `user_explicit` or `source_explicit`); never from your own
reading, a "(decided)" note or a basis alone. A constraint of the change at hand is not such a value:
"existing data opens as it is", "the storage format stays version 1, add only the field", "keep the
existing fields", "calls without the option return what they did" (기존 데이터는 그대로 열린다, 형식은 그대로)
say what this change must not break; the change's own tests hold them, and marking them makes every
later change of the format, a default or a formula wait for the person.
Core never infers importance from what a value means: an unmarked value is unprotected. One entry per
value on the Node that holds it, `{path, value, why, sourceRefs?}`. `path` is a JSON Pointer from the Node
root to a design value (`/summary`, `/content/<key>`, `/content/<key>/<sub key>`, or `/content/<key>/<index>`
for an array element such as `/content/parameters/0/value`; never `x-*`), `value` the decided value
exactly as it is there (for a path to an array, the one element that must stay in it), `why` their words
or the reason it is important (1–500 characters). Mark the narrowest value that carries the decision: for
"tags are case-insensitive, and that stays from now on", the parameter or field holding that rule, never
the whole description that also lists what a later change adds. When that value has no field of its own, add one
(a content key, or a parameter where the type has parameters) in the same operation and mark it. An entry
that marks `/summary`, a key named description, summary, notes or text, or a string over 120 characters
warns `IMPORTANT_BROAD`: narrow it. Write the entry in the operation that writes the value, or on a Node that
already holds it: an entry whose value does not hold there is `INVALID_IMPORTANT`. The shape is under
`reservedAnnotations.x-important` (`inspan content-schemas --node ID`). An explicit operation whose
`reason` says important or principle, or a keep word with always, from now on, going forward, for good
or permanently in the same sentence (or 중요, 원칙, 앞으로도, or 유지 with 항상, 계속, 반드시 or 언제나) while the Proposal marks
nothing on that Node warns `IMPORTANT_UNMARKED`: add the entry if they said so; a plain keep word (유지,
그대로) does not warn. A later change that breaks an entry
(the value, the entry, or the Node: deleted, deprecated, merged, split) warns `IMPORTANT_CHANGE`.
Under AI scope `standard`, only the person approves it; a conflicting request is not their yes
(common rules, `questions`). Under effective scope `all`, approve with an actual AI decision,
reason and checked evidence. Explain this scope distinction when marking a value. Write an authorized
new value and its entry together; attribute the decision to whoever actually made it.

<!-- section: node-updates -->
### Node patches and lifecycle

Write only what changes. An `update_node` carries the changes this request makes, one JSON Patch per
changed path (`inspan get KEY --path /content/<key> --as-update` prints the operation with the Node's ID,
revision and current value: fill `reason` and `basis`, edit the value), never the whole content or
a rewritten description; append a list item with `/content/<key>/-`. Give each operation's `reason` and the
Proposal's `summary` one short sentence that cites the request ("Ticket t05 asks for search"), not the
request restated; content fields hold the decision once, in the field the schema gives it.

Inspect the current parent and value before each patch. An `add` can introduce a new field
under a verified existing parent (`/content/<key>/-` appends to an array); `replace` and
`remove` require an existing target. Preserve unrelated content, escape JSON Pointer tokens
correctly, and account for array index shifts.

Use `transition_node` for an intended design-state change; follow the
[allowed transitions](../docs/apply-engine.md#node-설계-상태-전환): draft → review or deprecated;
review → draft, approved or deprecated; approved → draft, review or deprecated; deprecated → draft
(never draft → approved directly, never to the same state). A changed title/summary/content
returns review/approved to draft; do not combine that edit with approval of the same Node.
Retrieve the resulting revision before proposing another transition. Deprecated content edits
keep it deprecated; reopening requires an explicit transition to draft. Core shows effects
in prepared `lifecycleChanges`. `approved` is a design state, not evidence of semantic
validation or human approval in Autonomous mode.

<!-- section: edge-operations -->
### Edge operations

For links, `from` is the dependent and `to` its dependency. Avoid existing or proposed
duplicates. Core maps `inferred` links to suggested Edges and explicit bases to confirmed
Edges. Do not mislabel inference to obtain propagation, or stated evidence as inference to
avoid approval.

To revise an existing relation, use `update_edge` once per Edge. Endpoints may use this
Proposal's new Node temporary IDs. Preserve identity and origin; Core increments revision.
Confirm status only with evidence, and use valid JSON Pointer watches for actual
dependency paths. Removing watchPaths means unrestricted watching, not no impact.
New links take no watchPaths: retrieve the created Edge before proposing that update.
Do not delete/recreate an Edge to bypass review.

Inspect both previous and proposed connections, including detached endpoints and
old propagation paths. Core validates the combined final graph and retains those
approval/impact obligations; `basis` and a proposed confirmed status are not approval. See the
[Edge contract](../docs/apply-engine.md#edge-관계-수정) for paths, policy and history.

<!-- section: views -->
### Views

Views organize existing responsibilities rather than duplicate their content.
Use `sections: [{title, nodeIds}]`; preserve intended section and Node order.
References may use retrieved Node IDs or same-Proposal new Node temporary IDs,
never View IDs. Titles/descriptions are literal text. Retrieve the actual View before
editing. Sharing a Node across sections or Views is valid. Deleting a View does not
delete its Nodes. A layout edit does not call for Node content/lifecycle changes. See the
[View contract](../docs/apply-engine.md#view-생성수정삭제).

<!-- section: doc-conversion -->
### Turning a hand-written doc into a generated document

Only when asked. A generated document is a View's rendering that Core writes (common rules,
`generated-docs`). Every step follows the project's current approval setting; there is no separate
per-file confirmation.

1. Catch up first. Compare the doc with the Nodes it covers (`get KEY…`). Each fact the doc states and
   the model lacks or contradicts goes in by `update_node`/`create_node`; a fact the model kept and the
   doc dropped is revised. A detail with no field goes to an existing field or an `x-` key, or the
   `reason` says it is dropped. An `x-important` value still needs the person's yes. Generating before
   this revives the stale facts.
2. View: `create_view` (or `update_view`) whose sections follow the doc's chapters; its preface goes to
   the View `description`. Under `.claude/rules/`, the `paths:` frontmatter comes from the Nodes'
   `content.appliesTo`: check they hold the doc's globs.
3. Compare: `inspan render <View ID> --compact --lang ko --out design/<name>.preview.md` (drop
   `--lang ko` for English) and diff it against the doc. Fix the Nodes for each difference, or name it in
   the next Proposal's `reason` and evidence.
4. Marker: `create_artifact` `{path, bindings: [], description: "inspan:generated view=<View ID> lang=ko"}`
   (`lang` defaults to `en`; a registered file: `update_artifact` of `/description`, bindings empty). Core
   reviews it as `artifact_change` naming the file: the person approves, or under `ai-decides`
   `inspan change design/<name>.proposal.json --ai-decide ai:<name> --reason '<why>' --evidence '<preview diff>' '<what it showed>'`.
5. `inspan render --doc PATH` replaces the original (state `unwritten`: observations of a registered
   file from before its marker do not count) and records the baseline. The original stays in Git
   history; commit only when asked.

Hand-written process docs (status, handover, `CLAUDE.md`, a decisions log) stay hand-written. A doc-sync
rule that tells sessions to edit a converted doc now reads: change the Nodes by Proposal, then
`inspan render --doc PATH`.

<!-- section: config-changes -->
### Config and content selection

For project settings, retrieve `inspan config` and use one `update_config` operation.
Keep project design decisions in Nodes. Never propose policy relaxation just to make
another operation executable (common rules, `approval`). Preserve selected
`approval.requiresExplicitApprovalForOperations` entries unless their removal is intended;
removal is policy weakening. Do not omit `restructuring` to avoid review. See the
[operation contract](../docs/operation-approval.md). Config edits do not modify Nodes or
install/run the selected AI adapter. See the [Config contract](../docs/apply-engine.md#config-변경).

For content selection, use only catalogued schemaId/version pairs with exact layer/type
bindings. The final Config validates every final live Node: bundle needed Node fixes with
stricter rules, without inventing content or silently relaxing rules. A structural pass is
not a semantic pass. See [content selection](../docs/content-schemas.md).

<!-- section: deletion-ops -->
## 4. Handle deletion, questions, structural suggestions, and no change

For ordinary deletion, use `delete_node` with the retrieved `nodeId` and
`expectedRevision`, alongside explicit reassignment/removal of every reference
(common rules, `deletion`). Core creates the trash operation; do not manufacture trash data.
For selective restore, retrieve `inspan trash <ID>` and use `restore_node` with `trashId`
and its `expectedRevision`. Core derives the same ID, increased revision and draft state;
include only relationships needed now. Never construct `sourceTrashId` restore data yourself.
Permanent erasure requires explicit user intent and the separate `delete --permanent`
preparation flow; hand that request to Change Planning instead of disguising it as
ordinary deletion.

For a request to undo a committed ChangeSet, hand its retrieved ID and the user's
reason to Change Planning. Core's rollback planner reconstructs the compensation;
do not model it as arbitrary restore data or Node deletions in a Proposal.

<!-- section: proposal-questions -->
### Questions in a Proposal

Record in `questions` every question real ambiguity needs, one per item, with no fixed count; ask
the person only the next one or two decisions per turn, reusing answers already given. Scanner
batches also follow `inspan agent show scanner --section batch-conflicts`. Nonblocking questions also
stay on a written Node in `x-inferred`, with source `kind: proposal` and ref `<proposalId>#<q_id>`.
For a blocking question, include its ID in each affected operation's `blockedBy`
and those operation IDs in the question's `relatedOpIds`. Do not invent operations
or Node references solely to populate those lists. A question-only Proposal with
`operations: []` is valid when there is not yet enough information to model edits.

Set `needs_clarification` if any blocking question remains; otherwise use `ready`.
When an answer resolves a question, reflect the evidence in the Proposal and
remove/update its blocking references consistently. Do not merely switch the
status to make compilation pass. Nonblocking questions must not conceal choices
that are required to determine the proposed change.

For a genuine no-change result, return `ready`, `operations: []`, and a summary
explaining why the current model already satisfies the request. It is a review
result, not an executable plan. Do not insert a no-op patch just to obtain a ChangeSet.

<!-- section: restructuring -->
### Split and merge

For unresolved split/merge, use `structuralSuggestions` with retrieved Node IDs,
a reason and `requiresReview: true`; these still block compilation. Ask which
responsibility continues under the existing ID, or which consumer needs the moved
rule, when evidence cannot decide. Do not remove the suggestion merely to compile.

Once resolved, retrieve `inspan restructure-context <source IDs...>` (all slots in shared
owners, including other Nodes' bindings, source hashes and final-Edge baseline fields) and
express one split (`A → A + new Nodes`) or merge (`A + sources → A`) using existing
operations and a `restructuring` block from that versioned baseline:

- Preserve the continuing responsibility's ID; merge retires other sources through
  ordinary trash deletion. All resulting Nodes are draft. Do not substitute erasure.
- Map every before/after content value under nonoverlapping responsibility anchors,
  with reasons. A subtree anchor covers its children; source prose still needs human/AI
  interpretation. Remove obsolete claims and update affected consumer content explicitly.
- Decide every reference slot: keep, move, branch, combine, remove; explicitly add
  new slots. Include both Edge endpoints, repeated View occurrences, and all shared
  bindings. Keep unrelated references and account for shifted array indices.
- Declare final Edge direction/type/status/watchPaths, plus Artifact file/relation/status
  in binding references. Recheck watches on the new owner and read consumer statements;
  a valid pointer does not prove it watches the intended rule.
- Use `tmp:` for allocated Node/View/Artifact IDs; new Edge owners use `op:<opId>`
  in metadata. Never predict Core IDs. Inspect reconstructed results before approval.

Compiler and Apply independently reject omitted/stale assignments and mismatched
results. They cannot detect a semantically wrong declared keep or an unregistered
relationship. Keep those uncertainties visible; never report semantic completion
from structural success. Submit dependent edits together, not in partial writes. See the
[reassignment contract](../docs/node-restructuring-execution.md).

<!-- section: validate-compile -->
## 5. Validate, compile when applicable, and inspect impacts

Save the Proposal under `design/`, then perform real contract/context checks with
`inspan validate-proposal`. It prints `{status, scope: "proposal", errors, warnings}` and
exits 0 when passed, 1 when `errors` is nonempty, and 2 on input/store errors. With
`--project` it runs the same content and patch checks as `compile`, naming each failure by
its `opId`. Fix every error before compiling; read `warnings` (for example unmapped content).
`inspan change` runs the same validation first (exit 1, nothing written), so a session that applies
needs no separate `validate-proposal`, except for a Proposal that cites a scan or section index:
`change` takes no `--inventory`/`--index`, so validate it with them first. Warnings `change` prints
after it applied are handled in a follow-up Proposal.

```bash
inspan validate-proposal design/change.proposal.json --project "$INSPAN_PROJECT"
# Only when exit 0, ready, nonempty, and free of structural suggestions:
inspan compile design/change.proposal.json --project "$INSPAN_PROJECT" --out design/change.plan.json
```

Compilation returns `{changeSet, compileInfo}` and does not apply the change. It checks the
current model, temporary references, patch results, duplicates, and cycles.
Contract validation alone does not establish compilability or semantic correctness.

Inspect compiler warnings and impact candidates. Retrieve their relevant designs
and distinguish necessary follow-up edits, review, and no change with reasons.
`impactHints` can reference known Nodes only and cannot replace Core analysis.
Proposals that create Nodes and are compiled in parallel (another session, parallel batches)
receive the same sequential keys: apply `keyScheme: hashed` first (`update_config` `/keyScheme`),
or apply them in order and compile each after the previous apply (common rules, `conflicts`).
If the Proposal needs additional edits, revise it and compile again to a fresh output;
retain unresolved effects for the execution/change-planning handoff. Do not claim a
propagation loop ran.

If revision/context is stale, retrieve and reconcile the changed design before
regenerating the Proposal. Do not just copy a newer revision number onto the same
patch. Report missing capabilities, failed checks and warnings separately from the
Proposal; do not claim validation succeeded without running it.

<!-- section: modeling-handoff -->
## 6. Output and handoff

The machine-readable output is exactly one Proposal object (`inspan schema proposal`). Do not
wrap it in Markdown, a ChangeSet, or an approval object. When interacting with the user to
clarify a request, ask normal-language questions; the persisted Proposal still
uses the strict JSON contract.

Keep human-readable findings separate: evidence retrieved, decisions and remaining
questions, checks actually performed, compiler output location when applicable,
warnings and unresolved impacts. New IDs found in compile output are planned
allocations, not proof that the Nodes exist.

On the first modeling of supplied files, show the user the planned Nodes as `title — summary`,
grouped by source anchor. Ask for a correction only where a reading is consequential: one
non-blocking `questions` item naming the Node or section (blocking only under `proposal-questions`).
When nobody can answer, keep going and list those summaries in the handoff. Hand the Proposal and compiler output
to [Change Planning](change-planning.md) for candidate dispositions, follow-up
coordination, and preparation. When it requests revisions, preserve its evidence
and blockers while using this role's structuring rules. End this role before approval/apply.

Settle every draft this work makes or reopens through `inspan answers` settle (Common, `drafts-settle`).
Promote a complete design; hold a named unresolved dependency; trash a draft never confirmed.

<!-- section: modeling-example -->
## Worked case

For an ambiguous request such as “완료한 목록을 정리해 줘,” a question-only output
can have this shape; the text is an example, not a decision for the current user:

```json
{
  "schemaVersion": "0.0.1",
  "kind": "modeling_proposal",
  "proposalId": "prop_clarify_completed_tasks",
  "status": "needs_clarification",
  "summary": "완료 항목 정리 방식 확인이 필요하다.",
  "operations": [],
  "questions": [
    {
      "id": "q_completed_tasks_policy",
      "text": "완료한 항목을 화면에서 숨기려는 건가요, 데이터를 영구 삭제하려는 건가요?",
      "blocking": true
    }
  ]
}
```

This is a contract example, not a completed automated LLM behavior eval. No
provider-specific prompt syntax or direct LLM API call is required here.
