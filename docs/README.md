# Documentation

[Project overview](../README.md) · [한국어 소개](../README.ko.md) · [Contributing](../CONTRIBUTING.md)

This directory contains product design, behavior contracts, and the AI development and verification harness.
Most detailed documents are in Korean; agent instructions are in English.

## Understand the design first

Start with the [English guides](../guide/en/README.md) or [한국어 가이드](../guide/ko/README.md) for a task-app example,
plain-language concepts, and reading paths.
The guides explain why and how; the contracts below specify exact fields, commands, conditions, and failures.

## Product interfaces and workflows

| Guide | Purpose |
| --- | --- |
| [CLI reference](cli.md) | Runtime requirements, initialization, queries, approval, application, recovery, exit codes |
| [Lite workflow](lite-workflow.md) | `init --preset lite`, one-shot `inspan change`, `--observe`, impact-review flags, which steps are optional |
| [Agent roles](../agents/README.md) | Common rules and Interview → Modeling → Change Planning → Implementation; brief-first loading (`agent show --brief`, `--toc`, `--section`) |
| [Input and interview CLI](intake.md) | File/conversation evidence, bounded choice questions, source freshness, Modeling handoff |
| [Code-to-design workflow](scan-workflow.md) | Skeleton-first scans, explicit estimate questions, answers, draft settlement, holds, migration thresholds and human sample audits |
| [Scanner](scanner.md) | `inspan scan`: inventory an existing application (file roles, cited facts), the Scanner role's input, `validate-proposal --inventory` |
| [Bulk input CLI](bulk-input.md) | `inspan bulk`: catalog and classify a folder, heading-level section index, batches, coverage ledger, source-change tracking, forked-ledger warnings and `bulk merge` |
| [View rendering](view-renderer.md) | Read-only Markdown/HTML export of current referenced Nodes |
| [Graph GUI](gui.md) | `inspan gui`: local Connections tab (Home, one Node's connections and its lenses, lists), overview, Structure (business flows, what rests on each step, layers and types), business steps, documents, reports, the review queue for suggested Edges and the card for requests waiting for approval; prepares review batches and lets a person approve, apply or reject a waiting request by default, `--read-only` turns both off; security model and API |
| [Design-status report](report.md) | `inspan report design-status`: validation, relations, impact, quality, code links and test evidence in one document |
| [AI adapters](ai-adapters.md) | Connect a host AI tool to the shared instructions |
| [Adapter files](../adapters/README.md) | [Shared entry instructions](../adapters/common.md) and host-specific installation formats |
| [Project modeling guidance](project-modeling-guidance.md) | Select existing Nodes through a View as project-specific guidance |

## Core contracts

| Contract | Responsibility |
| --- | --- |
| [Data model](contracts.md) | Node, Edge, View, ChangeSet, Artifact, identity, revisions, and relationships |
| [Modeling protocol](modeling-protocol.md) | Host AI and Core boundaries, Proposal input and handoff |
| [Proposal Compiler](proposal-compiler.md) | Read-only planning, temporary references and validation |
| [Apply Engine](apply-engine.md) | Approval evaluation, the final rebuild-and-compare check, journaled writes, interrupted-work recovery, broken-record and `config.json` repair |
| [Operation-specific approval](operation-approval.md) | Additional approval requirements composed with existing policy; deferred review (loop mode: `approval.deferReview`, `inspan change-review`, `inspan config loop-mode`); AI decision mode and standard/all scope (`approval.decider`, `approval.aiScope`, `inspan config ai-decides`) |
| [Content Schemas](content-schemas.md) | Built-in content rules (state machines, business rules, permission matrices, policies), new-project bindings, selection, validation, version/hash evidence; reserved annotations such as conflict records (`x-conflicts`) |
| [Type catalog](../schemas/v0.0.1/type-catalog.json) | Recommended Node types per layer; advisory, reported by `inspan quality` as `node.unknown_type` |
| [Design quality](design-quality.md) | Read-only warnings and the limits of structural quality checks |
| [History](history.md) | Recorded causes, attempts, propagation evidence, and actual diffs; ticket links (`log --ref`); the JSON Lines export with its cursor and tombstones (`inspan export`); the AI decision feed (`inspan decisions`); important values kept instead of changed (`inspan important`) |
| [Git integration](git-integration.md) | Existing commit associations, immutable link records, local evidence checks and boundaries; branches and merges, the opt-in merge guard |
| [Rollback](rollback.md) | Compensating a completed change using current state and policy |
| [Node deletion and restore](node-restructuring.md) | References, trash, selective restore, permanent deletion scope |
| [Node split and merge](node-restructuring-execution.md) | Explicit responsibility and reference assignment; final graph checks |
| [Implementation Artifacts](artifacts.md) | File registry, Node bindings, observations, and version evidence |
| [Implementation workflow](implementation-workflow.md) | Connect approved design changes to source edits and actual checks; `inspan finish`, and `inspan fix` for code-only fixes |
| [Impact review](impact-review.md) | Assessment, follow-up changes, verification reports, and freshness |
| [Open items](open-items.md) | `inspan open-items`: outstanding work with its next command and owner, plus a separate summary of unread AI activity; compact and detailed views, and the selected-category `--fail-on` CI gate |
| [Code linking](code-linking.md) | Artifact units, drift reports, in-flow implementation checks, test-run evidence, built-in source scan, per-line rule checks (`content.checks`, `inspan rules --check`) |
| [Repair](repair.md) | Restoring or rewriting broken model records through `repair` ChangeSets, duplicate-key rekey after a merge; external-edit detection, journal and storage format |

## Architecture and development harness

For work on Inspan itself, start with [AGENTS.md](../AGENTS.md) or the host-specific [CLAUDE.md](../CLAUDE.md).
They map document ownership, repository skills, and verification rules.

| Document | Purpose |
| --- | --- |
| [Architecture](architecture.md) | Product and harness map: actors, on-disk store, modules, flows, and their source files |
| [Contributing](../CONTRIBUTING.md) | Development setup, source layout, how to verify a change, contract rules |
| [Test contracts](../tests/README.md) | Behaviors protected by tests, including connection changes and recovery |
| [Fast harness checks](../tests/README.md#빠른-하네스-점검) | Selected Core, context, implementation and scan regressions; local reports and limits of automated checks |
| [Host behavior evals](evals.md) | Run Claude Code or Codex headless on small tasks and score what they leave in the model; source checkout only, with results and transcripts kept in local output folders |
| [CI configuration](../.github/workflows/core.yml) | Configured platform matrix; configuration alone is not a passing run |

This index describes the source repository. Core contract pages and agent instructions are bundled in
the wheel; contributor files, the bilingual guide sources and CI configuration require the source checkout.
