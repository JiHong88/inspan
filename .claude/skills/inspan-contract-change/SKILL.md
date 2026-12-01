---
name: inspan-contract-change
description: Change an Inspan data or execution contract safely - JSON schemas, content schemas, approval policy, Proposal compile/prepare/apply, journal and recovery, history, rollback, erasure, repair or project migration. Use before editing core/ behavior that writes .inspan/ or schemas/.
---

# Change a Core contract

## Before editing

State, in the reply, what the change does to each of these and which you leave alone:

1. **Schema**: which `schemas/*.schema.json` or `content-registry.json` entries change and whether existing records remain valid. Package versions are independent of `schemaVersion` (currently `0.0.1`). Change the data version only when the contract requires it, with an explicit compatibility and migration decision; moving files alone does not change it.
2. **Approval**: does the effective policy (`approval`, operation-specific approval, presets strict/balanced/autonomous) decide differently?
3. **Apply and recovery**: does `apply_engine` write a new file kind, change journal order, or change what `recover` detects? Recovery must detect outside edits before overwriting.
4. **History and evidence**: are ChangeSets, transactions, approval records or links still readable and unchanged for old records?
5. **Existing projects**: what does a project written before the change see (validate, open-items, GUI)?

If any answer changes user-visible behavior, ask the user before implementing.

## Invariants to keep

- JSON is the single writable source; Nodes own content, Edges own relationships, Views reference Nodes.
- Check revisions, hashes, final references and effective policy before writing. Apply rebuilds and compares before committing (`PRECONDITION_CONFLICT` on mismatch).
- Preserve unrelated data and historical evidence. Erasure and repair stay terminal-only (GUI cannot run them).
- CLI and GUI call the same Core function; never add a second execution path.

## Implement

- Change the schema, the Core module and its contract doc together (see `inspan-doc-sync` for which doc).
- Tests: cover success, refusal, interrupted write and recovery on temporary copies (`tests/fs_support.py`, `project_support.py`). Do not change checked-in fixtures to fit new behavior without saying why.
- If agents must act differently, update `agents/` too (`inspan-agent-instructions`).

## Verify

Targeted tests, then the full suite and `python tools/check_distribution.py` (schemas ship in the wheel). See `inspan-verify`.
