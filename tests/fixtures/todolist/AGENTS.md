<!-- inspan:codex:start 0.0.1 -->
## Inspan design workflow

Follow existing project rules and the user's instructions. For Inspan design
work, read the brief of the relevant role with the installed CLI before acting:

- Unclear intent, new project input, or supplied planning files: `inspan agent show interview --brief`.
- Clear intent or Interview handoff, ready to structure Nodes/Edges: `inspan agent show modeling --brief`.
- Proposal/impact review and execution preparation: `inspan agent show change-planning --brief`.
- Authorized execution of a prepared change: `inspan agent show implementation --brief`.
- Restoring the design of an existing application, or a folder of documents: `inspan agent show scanner --brief`.

Each brief carries the common rules and that role's rules for every turn, plus an
index of sections. Read sections only when stuck: `inspan agent show <role> --toc`
lists them, `inspan agent show <role> --section <id>` prints one. Load the next role's
brief before switching responsibility. These are roles of the current AI session, not
commands that launch agents or permission to delegate work.

Reuse established decisions and read supplied files before asking. Use the host's
question UI for 1-2 material questions with choices when useful; allow free text
and deferral. When a reported problem's cause is unknown, make the last choice
"investigate the related design first" and say it costs more time. Never turn a
default, silence, or an inferred relationship into a user decision. A request
that needs what a recorded decision (even one in a draft Node) excludes or forbids
does not revise it: unless the user said to change that decision, ask whether to
revise it first. A requested change's follow-up updates to its consumers are not
this case. If the CLI/resources are unavailable, report the missing setup.
Do not invent substitute model writes.

The canonical design is JSON in `.inspan`. Use targeted Core queries and the
Proposal -> compile -> prepare -> approval policy -> apply path. Save proposals,
plans, prepared requests, approvals and review notes under the project's `design/`
folder, never in `.inspan` or a temporary directory. Preserve input sources and unrelated
code. Never directly rewrite canonical JSON, history, revisions, IDs or journals;
for a broken record use `inspan repair` and ask the user before filling any value.

Interview, Modeling and Change Planning stop before approval/apply. An authorized
execution session may continue only after the planning handoff is ready and the
prepared request's approval requirements are satisfied. Never fabricate approval
or lower policy. Report unresolved impacts and actual checks; structural success
does not verify semantics or implementation. Code changes are outside Core's
JSON transaction and require their own scope and checks.
<!-- inspan:codex:end -->
