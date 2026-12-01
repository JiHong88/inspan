---
name: inspan-doc-sync
description: Keep Inspan's documentation (docs/, architecture map, READMEs, bilingual guide/, tests/README) aligned with the code after a change, or audit docs against the current implementation. Use whenever code behavior, a module, a command, a schema field or a file moves or changes.
---

# Keep the docs in step with the code

Code is the truth. A change is not done until the docs that describe it say the same thing.

## Which doc owns what

| Code | Contract doc |
| --- | --- |
| `core/apply_engine`, `approval` | [apply-engine](../../../docs/apply-engine.md), [operation-approval](../../../docs/operation-approval.md) |
| `core/proposal_compiler`, `validate_proposal` | [proposal-compiler](../../../docs/proposal-compiler.md), [modeling-protocol](../../../docs/modeling-protocol.md) |
| `core/model_store`, `validate`, `content_validation`, `schemas/` | [contracts](../../../docs/contracts.md), [content-schemas](../../../docs/content-schemas.md) |
| `core/model_repair`, `repair_*` | [repair](../../../docs/repair.md) |
| `core/rollback` | [rollback](../../../docs/rollback.md) |
| `core/erasure`, `node_trash`, `node_lifecycle` / `restructuring` | [node-restructuring](../../../docs/node-restructuring.md) / [node-restructuring-execution](../../../docs/node-restructuring-execution.md) |
| `core/history`, `record_order` | [history](../../../docs/history.md) |
| `core/impact*` | [impact-review](../../../docs/impact-review.md) |
| `intake/intake` / `core/bulk_input`, `intake/ledger*` | [intake](../../../docs/intake.md) / [bulk-input](../../../docs/bulk-input.md) |
| `code/scanner`, `source_scan` | [scanner](../../../docs/scanner.md) |
| `code/drift`, `code_targets`, `implementation_check`, `test_runs`, `unit_scan` | [code-linking](../../../docs/code-linking.md), [implementation-workflow](../../../docs/implementation-workflow.md) |
| `core/artifact_*` | [artifacts](../../../docs/artifacts.md) |
| `code/git_*`, `merge_guard` | [git-integration](../../../docs/git-integration.md) |
| `report/open_items` / `design_quality` / `view_renderer` / `renderer` | [open-items](../../../docs/open-items.md) / [design-quality](../../../docs/design-quality.md) / [view-renderer](../../../docs/view-renderer.md) / [report](../../../docs/report.md) |
| `ai/*` | [ai-adapters](../../../docs/ai-adapters.md), `adapters/` |
| `cli/*`, `core/project` (init presets) | [cli](../../../docs/cli.md), [lite-workflow](../../../docs/lite-workflow.md) |
| `gui/*` | [gui](../../../docs/gui.md) |

Product and harness module changes also check [architecture](../../../docs/architecture.md) §4 (module table) and §6 (file tables),
and both language guides in `guide/` ([English](../../../guide/en/README.md), [한국어](../../../guide/ko/README.md)).
Test behavior changes go to [tests/README.md](../../../tests/README.md).

## Writing rules

- Keep `docs/` limited to product design, behavior contracts, and the AI development/verification harness. User procedures belong in `guide/`; release operations belong in `CONTRIBUTING.md`. Do not add branding, decorative styles, or documentation-site operations to contracts or architecture tables. Cosmetic asset changes do not require entries there.

- Current state only: no dates, roadmap, "planned/not yet/pre-release", "renamed/previously/now". Plans go to the local `TODO.md`.
- Manage the package version only in `src/inspan/__init__.py` under [the release rules](../../../CONTRIBUTING.md#release-procedure); setuptools and the CLI read that value. Keep package releases independent of the stored-data `schemaVersion`, currently `0.0.1`. Evaluate compatibility and migration separately when the data contract changes.
- Name modules by file name when unique (`apply_engine`); qualify with the package in dotted form when names repeat across packages or the package matters (`cli.history`, `gui.history`, `core.query`), as [architecture §4](../../../docs/architecture.md) states.
- Keep each doc's language. Korean contract docs stay Korean; agent instructions and CONTRIBUTING stay English.
- Short and direct. Fix the wrong sentence; do not append a correction paragraph.
- `README.md` and `README.ko.md` say the same features, commands and limits. New contract pages get a row in [docs/README.md](../../../docs/README.md).

## Audit procedure

1. List concrete claims: module/function/constant names, commands and options, defaults, exit codes, paths, schema fields, routes.
2. Check each against `src/`, `schemas/` and `.venv/bin/python -m inspan <cmd> --help`.
3. Find stale names quickly:
   ```bash
   grep -rnE "core_query|core_resources|report_renderer|report_text|gui_[a-z]+\.py|cli_[a-z]+\.py|src/inspan/[a-z_]+\.py" docs guide agents adapters README*.md src/inspan
   grep -rnE "20[0-9]{2}-[0-9]{2}|미커밋|예정|pre-release|not yet" docs guide README*.md
   ```
4. Run `inspan-verify` for docs: `test_agent_docs` plus every test that names the doc.
