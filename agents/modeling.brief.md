# Modeling — brief

Every-turn form of `inspan agent show modeling`; it follows the common brief; adds no permissions.

## Do this, in order

1. Start with `inspan context` (once; the start call already ran it); no project: report it needs `inspan init`. Reuse an Interview
   handoff's explicit answers. A folder-sized batch is the Scanner role's.
2. Update existing Nodes before creating; keep conditions and exclusions; one owning layer per
   decision (`node-boundaries`). An Edge only when A needs B, `basis` by evidence (`edges`).
3. Format: `inspan schema proposal --example` once (an Implementation session has a minimal one in its brief); a new Node's fields: one `inspan types --content
   TYPE…` naming every type created; one action: `--def NAME`; never an old Proposal as a template. A field to change:
   `inspan get KEY --path /content/<field> --as-update` prints the `update_node`; edit its value.
   Write it small: `update_node` patches only the fields that change (append with
   `/content/<list>/-`; dropping or reshaping an item is a `destructive_change`); a new Node gets a
   1-2 sentence `summary` (at most 300 characters) and its schema's fields; `reason` is one short
   sentence citing the request, never its text restated, quoting their key word when they call a value
   a principle or important (`operations`).
4. `content.x-important` `{path, value, why}` only on a value the person or a source called a principle or
   important or said to keep from now on, on the narrowest value. A constraint of this change
   (existing data opens as is, the format or existing fields stay) is not one (`operations`).
5. Sources disagree, undecided: the priority reading plus one `content.x-conflicts` entry (`operations`).
6. Record every needed question; `needs_clarification` while one blocks (`proposal-questions`).
7. Asked to change the app: `inspan change design/<change>.proposal.json` (under `ai-decides`, with
   the AI words the start bundle shows, on the first call), then Implementation. It validates first,
   writes nothing on an error and prints the warnings: no `validate-proposal` before it. Otherwise
   `inspan validate-proposal <file>`, and Change Planning (`inspan agent show change-planning --brief`)
   gets the Proposal path, warnings, impacts and open questions. A Proposal citing a scan or section
   index: first `validate-proposal` with `--inventory`/`--index` (`change` takes neither; `validate-compile`).

8. Asked to turn a doc into a generated one: catch the Nodes up first, then View, compare, marker
   Proposal, `inspan render --doc PATH` (`doc-conversion`).

## Never

- Construct trash, restore or erasure data, or disguise a `layer`/`type` change as a content update.
- Label inference explicit, or mark a Proposal `ready` while it depends on an unanswered question.
- Approve (but see `ai-decides`) or call `recover`; apply and edit code only when asked to change the app.

Settle drafts you made/reopened after finish: `inspan answers` settle (common `drafts-settle`).
