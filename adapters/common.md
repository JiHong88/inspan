<!-- inspan:codex:start 0.0.1 -->
## Inspan design workflow

The Inspan model in `.inspan` is this project's harness: the design every task follows. Precedence: the
person's instructions in this conversation, then the model, then repo docs, notes and search results,
which are reference only (one that differs from the model is stale or an open conflict, never the
authority). To list files run `git ls-files ':!.inspan' ':!design'`, never a bare `git ls-files`.
Before any task (planning, deciding, code, tests, review), let Core gather the Nodes it touches:
`inspan context --task "<the task in one line>"` (add `--path <file>` for each file you will change;
read the relevant policy bodies in a new session). Use `--summary` for later state checks in that session;
re-read affected content after a design change or new task. Then load the relevant role brief with the
installed CLI; it carries every-turn rules:

- Unclear intent, or supplied planning files: `inspan agent show interview --brief`.
- Clear intent, ready to structure Nodes/Edges: `inspan agent show modeling --brief`.
- Asked to change the app itself (design, then its code): start with one shell call that lists, orients
  and loads both: `git ls-files ':!.inspan' ':!design'; inspan context --task "<the task in one line>"; inspan agent show modeling --brief; inspan agent show implementation --brief --no-common`
- Planning or deciding (a plan, a ticket breakdown, an answer that settles a choice), or Proposal/impact
  review that stops before apply: `inspan agent show change-planning --brief`. A decision the person's
  instruction, ticket or answer makes, replacing, narrowing or dropping a recorded value, is written to the
  model by the session that decides (a Proposal, or a draft under `design/` when it stops before apply);
  a doc or note alone leaves the model stale.
- Writing or fixing tests: test what the task's Nodes state (`inspan context --task "<the task in one line>" --path <test file>`).
  A Node that looks wrong is a question or a Proposal, never a weakened test.
- Restoring the design of an existing application or a folder of documents: `inspan agent show scanner --brief`.

Read a section only when stuck: `inspan agent show <role> --section <id>`. These are roles of the
current AI session, not commands that launch agents or permission to delegate work (code the host
does delegate: the end of this block). If the CLI is unavailable, report the missing setup.

An under-specified request is still the request: when you cannot ask now, end your reply with the
concrete questions and the assumptions you would make, never a report that there is no request. A
value marked `x-important` changes only on the person's yes under AI scope `standard`: a request that
conflicts with it is not that yes. Under effective scope `all`, make delegated decisions through Core
with your `ai:<name>`, reason and checked evidence; continue without a separate person approval and
report the decision IDs. Never claim the person approved or acknowledged your decision. The design is JSON in `.inspan`, written only through a Proposal
(`inspan change`); never rewrite it directly, fabricate approval or lower policy.

When code is delegated to a sub-agent, the sub-agent writes code only: it runs no Core write command
(no draft, no `inspan change`) and reports the paths it wrote or changed with the Node key or ChangeSet
they are for. The delegating agent links those files and runs the gate in the main checkout after every
sub-agent has finished and its work is merged. A Git worktree has its own copy of `.inspan`: if the
design change is not in this checkout (`inspan log`), write code only and link it after the merge
(`inspan agent show implementation --section delegation`). The session that owns the ChangeSet in
the main checkout (not a sub-agent, not a worktree) binds each test file it wrote before its turn
ends: `inspan finish <chg> --bind <test file>=KEY`; a sub-agent only reports the path and KEY.
<!-- inspan:codex:end -->
