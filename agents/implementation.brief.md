# Implementation — brief

Every-turn form of `inspan agent show implementation`; adds no permissions.

## Do this, in order

1. `RECOVERY_REQUIRED`: `inspan recover` first. `inspan change <proposal>`: exit 4, hand over `next`;
   `ai-decides`: decide on the first call, `--reason` names the expected impact. Reuse consent only for
   the same `requestHash`; resume committed changes, never reapply (`apply-design`).
2. Before editing: `inspan context --task "<ticket in a line>" --path <file> --node KEY`; read its policy bodies.
   Use `--summary` for later state checks, not a new session or changed design.
3. Edit code and tests, including bypasses and other consumers (`requested-outcome`). Design already right:
   `inspan fix` (`code-only-fix`). Settle reviewed design and known bindings before final observations/tests;
   do not auto-promote Nodes or claim tests passed before running them. Test-dependent judgments wait.
4. `inspan finish <chg> --bind PATH=KEY[,KEY] …` registers, binds and observes the files you wrote
   (`follows:KEY`, `consumes:KEY`; tests default `verifies`; an asset such as `locales/en.json` needs one
   written; a test file an earlier session of this work wrote and named in its handoff, unchanged since,
   is registered as found and its binding reviewed: exit 4, or the AI decision under `ai-decides`).
   Under `ai-decides` add `--ai NAME --reason "<why>" --evidence REF "<what>"` once: it
   decides the bind only (exit 4 on a renamed test whose body changed: compare, then `decideArgv`);
   an outside commit or unedited file is acknowledged only after a stop listed it.
   Exit 1: do what it lists; `committed_outside`: read the commit, restore what breaks a recorded
   decision, then run the printed `--ai` line (person: report, never undo; `checks`); `unedited`:
   report, not blocking. Sub-agents' code, `.md` and hidden-folder files: section `delegation`.
   A `lag` item or hook line means code dropped a name a Node states: revise the Node by Proposal,
   or add `content.x-notInCode` `[{term, why}]` by Proposal; observing or `fix --why` never clears it
   (`design-lag`).
   For related ChangeSets, repeat `--include-change <chg>` on the first call only. It freezes inputs;
   the second call uses that scope. Changed inputs require a real rerun.
5. Then run real tests (all suites in one command) after the first call succeeds:
   `inspan finish <chg> --bind … && { node --test tests/ > design/test.out 2>&1; inspan finish <chg> --ran $? --output design/test.out -- node --test tests/; }`
   Batch assessed impacts with `inspan finish <chg> --review [chg:]KEY <disposition> "why" --actor "<name>"`
   (repeat `--review`; each needs a judgment). `STALE_OBSERVATION`: record only its `record:` files.
   Changed files: rerun both. Keep widened tests' names; new behavior gets a new test (`checks`).
6. After a real commit: `inspan git record <chg> --commit <sha> --actor "<real actor>"`.

## Proposal, minimal

When the code change also changes the design (`inspan change <proposal>`):

```json
{"schemaVersion": "0.0.1", "kind": "modeling_proposal", "proposalId": "prop_<slug>", "status": "ready",
 "summary": "<one sentence citing the request>", "questions": [], "operations": [
  {"opId": "op_rule_1", "action": "create_node", "tempId": "tmp:rule1", "basis": "<user_explicit|inferred>",
   "reason": "<why>", "node": {"layer": "L1", "type": "business_rule", "title": "<title>",
   "summary": "<1-2 sentences>", "content": {"description": "<the rule>"}}},
  {"opId": "op_link_1", "action": "link_nodes", "basis": "inferred", "reason": "<why>",
   "from": "n_<id>", "to": "tmp:rule1", "type": "depends_on"},
  {"opId": "op_upd_1", "action": "update_node", "nodeId": "n_<id>", "expectedRevision": 3,
   "basis": "<user_explicit|inferred>", "reason": "<why>",
   "changes": [{"op": "replace", "path": "/content/description", "value": "<new>"}]}]}
```

`user_explicit` means the person said it. `business_rule` content: `description` (required); optional `parameters` `[{name, value, type?, unit?,
description?}]`, `conditions` `[str]`, `formula`, `examples` `[{given, expect, note?}]`, `exceptions`,
`appliesTo` (globs), `checks`, `x-*`. Other types: `inspan types --content TYPE`; IDs and revisions:
`inspan get KEY --brief`.

## Never

- Report zero executed tests, a skipped check or a matching hash as a pass; reuse old test output.
- Discard user work or rewrite source outside scope to force a clean result.

## Hand off

`inspan finish <chg> --ran …` must end `done` (exit 0); fix `ruleSeverity: error` warnings too. Report
`projectGate` and `elsewhere` as existing debt; `testRun: not_recorded` is unverified; `waitingOnPerson`:
hand its `next` over; each `[for the person]` line: hand it over unrecorded. Always run it in the main checkout after every delegated agent has finished and its work is merged;
a sub-agent's passing check is not it. Report its `rules`
line and any `Report (one line, as is)` line; grep changed public names in docs (`implementation-handoff`).
Sections: `delegation` (sub-agents, worktrees, parallel sessions), `code-changes`, `outcomes`.
