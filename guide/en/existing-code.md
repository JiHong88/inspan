# Read existing code and connect it to design

This procedure creates a design model for an application that already has code. It produces an inventory,
a reviewed L0/L1 outline, a section ledger, and Proposals for individual source batches.
You need the application folder, an installed `inspan` command, and an AI session that can read its source and tests.

[Overview](README.md) · [한국어](../ko/existing-code.md) · [Workflows](workflows.md) · [Code linking](code-linking.md)

## Files produced by the scan

The Scanner collects a file inventory and shallow facts. It may find a function called `saveTask`,
but that does not establish the application rule “A title is required.” The host AI reads the implementation and tests before proposing design items.

| Working file | Plain meaning | How it is used next |
| --- | --- | --- |
| inventory | A list of files and what the scanner read | Check omissions, ignore rules, and facts |
| outline JSON | Folders, entry points, shared identifiers, and omitted counts | Prepare the L0/L1 skeleton Proposal |
| index | A section index pointing back to source material | Select sections for a batch |
| ledger | A working record connecting sections, proposals, and what was reflected | Start the next batch from the latest ledger |
| batch brief | A small bundle of source text for the AI to read | Read every file and cite evidence |
| Proposal | Proposed Nodes, relationships, and file bindings | Validate and apply under approval policy |

Scanning or creating a ledger does not create design Nodes. The Scanner role inspects files and prepares Proposals.
That role does not grant permission to approve, apply, or edit application code.

## Inventory, skeleton, and first batch

This example starts with an existing app, `my-app`, that has no `.inspan/`. Replace `src/**` with a real, small folder to inspect.
Install the tool as described in [Getting started](getting-started.md). Read each **Check** before continuing instead of running every command at once.

1. **Create an empty design store for the app.**

        inspan init ./my-app --name "My App" --adapter codex
        cd my-app
        mkdir -p design/scan

    **Check:** Confirm the app directory. If `.inspan/` already exists, skip initialization and read its model.
    Init does not create a Git repository. `--adapter codex` connects `AGENTS.md`; use `claude` or `both` for those tools.
    If the store already exists, connect with `inspan adapter install codex` from the app root instead.
    Start or reload the AI session there after connecting it.

    Presets enable managed checks. Enabling them for an existing app requires registration and bindings for all code in scope,
    confirmed code bindings for implementation-layer Nodes, and confirmed test bindings for L6; missing items appear as remaining work.

    Use default init to register selected areas first. Enabling managed scope later requires a Config Proposal and approval under the current policy.
    See [Code linking](code-linking.md), the [lite workflow](https://github.com/hypeup-labs/inspan/blob/main/docs/lite-workflow.md),
    and the [CLI contract](https://github.com/hypeup-labs/inspan/blob/main/docs/cli.md) for scope details.

2. **Inventory files from the app root.**

        inspan scan inventory . --role 'design/scan/**=ignored' --out design/scan/inventory.json

    **Check:** Read the Git information and `warnings` first. Resolve nested-repository or outer-repository ignore rules that hide the app, then rescan.
    Exclude production settings containing secrets at this stage, for example with `--role 'config/application-prod.yml=ignored'`.
    The example's `design/scan/**` rule keeps working outputs out of later scan input. It may match no files on the first scan when that folder is empty.

3. **Check unread files and their reasons.**

        inspan scan status design/scan/inventory.json

    **Check:** Read role counts, `notScannedSummary`, `warnings`, and `harness`.
    A successful exit does not mean every file was read. Distinguish exclusion, unsupported languages, size limits, and read failures before choosing rules.

4. **Prepare and apply the skeleton before creating a scan ledger.**

        inspan scan outline design/scan/inventory.json --out design/scan/outline.json
        inspan agent show scanner --section survey

    **Check:** Read the outline's folders, entry points, facts, and omitted counts. It is JSON, not a generated design.
    For a large tree, repeat `scan outline` with a narrower `--root` and a new output name.

    Ask the AI to read the source and write `design/scan/skeleton.proposal.json`: one L0 root with the inventory hash,
    domain IDs and shared terms; L1 domain Nodes with module globs and planned slots for later Nodes.
    Each source folder must be covered by a module glob or an explicit `unmapped` entry with a reason.
    A slot such as `sl_task_validation` describes a responsibility to fill; it does not create an empty Node.

        inspan validate-proposal design/scan/skeleton.proposal.json --inventory design/scan/inventory.json
        inspan change design/scan/skeleton.proposal.json --inventory design/scan/inventory.json

    Under AI scope `standard`, a person reviews and approves the skeleton at their terminal using the commands returned by `change`.
    Under effective `all`, the AI may approve it with its identity, reason and evidence. Continue only after application.

5. **Promote the reviewed L0/L1 drafts in a separate Proposal.**

        inspan open-items --category drafts --details --format json --no-ledger

    Select only the skeleton Nodes. Copy their `answerTemplate` entries into the `settle` array of
    `design/scan/skeleton-settle.json`, set `action` to `promote`, and fill the review reason. The outer object is
    `{"settle": [...], "to": "review"}`; use the actual Node IDs and revisions from the report.
    If a selected Node is an `estimate`, first answer its open questions using the [question procedure](scan-workflow.md).

        inspan answers design/scan/skeleton-settle.json --out design/scan/skeleton-promote-1.proposal.json
        inspan change design/scan/skeleton-promote-1.proposal.json

    **Check:** Approval follows the ordinary policy for these lifecycle changes. Different approval requirements
    can split the L0 and L1 Nodes into separate parts. After applying a part, remove its `part.nodeIds` from the
    settlement input. Read the remaining Nodes again and use their current revisions in a new input file and `--out`.
    Repeat while `remaining` is greater than zero. Reusing an applied item's old revision produces `SETTLE_STALE`.

    Check that the selected Nodes are in `review` before batching.
    In AI decision mode, add `--ai NAME` to `answers` and use its returned `next` command.

6. **Build a section index from the inspected files.**

        inspan scan index design/scan/inventory.json --out design/scan/index.json

    **Check:** This includes `source`, `test`, `doc`, and package manifests. Use `--include-config` for other needed settings after excluding secrets.
    Read `unindexed` files and reasons too. Classification as `design` in the index does not mean the design has been reviewed.

7. **Create a ledger connecting this app to the index.**

        inspan bulk ledger init design/scan/index.json --project . --out design/scan/ledger-1.json

    **Check:** The app root should match the source root recorded in the index. Investigate target paths if `PROJECT_ROOT_DIFFERS` appears.
    Inventory, index, and ledger are working files outside `.inspan/`. Use new output filenames and preserve earlier records.

    `SKELETON_REQUIRED` means there is no applied skeleton. Return to step 4; writing a skeleton Proposal file alone is insufficient.
    If the person chooses to omit the skeleton for a small app, `bulk ledger init --no-skeleton` records that choice.
    It cannot be used once the project has a skeleton.

8. **Read a small batch and link its Proposal to the ledger.**

        inspan agent show scanner --brief
        inspan bulk batch design/scan/ledger-1.json --index design/scan/index.json --path 'src/**' --id b_src --inventory design/scan/inventory.json --brief-out design/scan/src.batch.json --out design/scan/ledger-2.json

    **Check:** Confirm that the AI reads every section and file in `src.batch.json`. Use the supplied `fileId` and `factIds` to locate evidence.
    Select a smaller `--path` if the folder is too large. After searching existing Nodes, the AI writes one Proposal per batch.
    It also proposes Artifacts for source and test files with bindings supported by the files.

    Read the brief's skeleton plan and `filled` entries. New Nodes cite `skeleton:sl_…`; content outside the plan cites
    `skeleton:outside` with a reason. Reuse the existing Node when a slot allows only one. Keep unresolved assumptions
    as open `content.x-inferred` entries on the affected Nodes.

    After the AI saves `design/scan/src.proposal.json`, the ledger writer links it.

        inspan bulk link design/scan/ledger-2.json b_src --proposal-file design/scan/src.proposal.json --out design/scan/ledger-3.json

    Linking records questions, assumptions, and plans in the ledger; it does not apply the model change. After answers change the Proposal, link it again with the same `proposalId`.
    Subsequent commands always use the latest ledger and a new filename for `--out`.

9. **Validate evidence and apply the batch Proposal.**

        inspan validate-proposal design/scan/src.proposal.json --project . --inventory design/scan/inventory.json --index design/scan/index.json

    **Check:** Resolve reference and content errors and warnings, and review open questions and inferences. Passing validation does not prove semantic correctness.
    The Scanner hands off the Proposal, batch ID, linked ledger, validation results, and questions. An authorized actor follows the normal application flow.

        inspan change design/scan/src.proposal.json --project . --inventory design/scan/inventory.json --index design/scan/index.json

    If approval is pending (exit code 4), follow the output's instructions. Proposals adding confirmed bindings to existing files can also require approval.
    Reading role instructions does not authorize the AI to make a person's decision for them.

10. **Record the first baseline for registered files.**

        inspan artifact-observation record --state unobserved --project .

    **Check:** After registration applies, this records current file and design baselines for Artifacts without observations. Inspect successes, failures, and target files.
    This is not evidence of application execution or passing tests. During initial registration, it can also include unobserved Artifacts from other batches.

11. **Check progress, questions, and drafts.**

        inspan bulk status design/scan/ledger-3.json --index design/scan/index.json --project .
        inspan open-items --category scan,questions,estimates,drafts --details --ledger design/scan/ledger-3.json --index design/scan/index.json

    **Check:** Read reflected status, open questions and assumptions, and newly created drafts. Continue the next batch from the latest ledger.
    Use [Answers and draft settlement](scan-workflow.md) for the input documents, evidence, and repeated parts.
    Once the selected scope has been processed, check it with the latest ledger:

        inspan open-items --fail-on scan --ledger design/scan/ledger-3.json --index design/scan/index.json

    This gate checks unfinished scan work, blocking questions, conflicts, and due drafts. Read its status and any
    `not_checked` categories as well as the exit code. Follow [Code linking and completion](code-linking.md) for code edits
    and tests; migration readiness uses the separate cutover procedure in [Scan workflow](scan-workflow.md).

## Incomplete or inconsistent scan results

| Caution | Why it matters | What to do |
| --- | --- | --- |
| The app's own Git root | Nested repositories or an outer repository's ignore rules can make every file `ignored` | Read Git warnings first and scan from that app's repository. Keep the model and ledger separate for a separate application repository |
| Unread files | A successful scan can contain exclusions, read failures, and size limits. `unit` facts such as functions and types, and `import` facts, target Python, JS, TS, and Java | Use `scan status` to read reasons. Other languages can still appear in the file inventory and source text; manifest, Markdown-heading, and configuration facts are separate |
| Hidden harnesses and CI settings | Hidden folders such as `.claude` are excluded by default. `.github` is inspected, but ordinary CI config is omitted from the default index | Use the `--role` rules printed in `harness` to include needed hidden files, then `scan index --include-config` for reviewed settings |
| Secret settings | Batch bodies contain original source text, so secrets could enter AI input or a Proposal | Exclude them during inventory with `--role '<glob>=ignored'`. `.env` and `.env.*` are always excluded, except `.env.example`, `.env.sample`, and `.env.template`; inspect those templates |
| File counts and batch size | The inventory defaults to 5,000 non-ignored files; the index and ledger allow 2,000 files. The default batch budget is 40,000 characters | Keep the app root and use ignore rules to inspect folders in separate scopes with new inventories, indexes, and ledgers. Use smaller batch `--path` values. The 20,000-file inventory ceiling also counts ignored files |
| Unread source | Folder or function names alone can lead to incorrect design | Keep each batch small enough to read every file and section, and inspect the source text |
| Facts versus inference | An import alone does not establish a design dependency | Cite supported statements as `source_explicit`. An inferred design Node needs an open `x-inferred` question with its guess; `assumptions` alone is insufficient |
| Duplicate Nodes | Ledger comparisons use slot identity and canonical titles, including aliases defined in the skeleton; they do not decide semantic equivalence | Read the slot's `filled` entries, existing Nodes, `alreadyCreated`, and `plannedNodes`. Update a Node for content already reflected |
| Parallel batches | Multiple ledger writers create branches, and sequential keys can collide | Use one ledger writer and a new file for each revision. Link drafts early and check `inflight`. Use `keyScheme: hashed` for parallel compilation |
| Classification and ledger decisions | Decisions change what becomes design | Under person mode, record the person's confirmed choice with `--actor`. AI decisions use `--ai` with evidence. Exclusions require a person under `standard` and permit an AI decision under `all`. See the [ledger contract](https://github.com/hypeup-labs/inspan/blob/main/docs/bulk-input.md) |
| Accumulating drafts | New Nodes start in draft regardless of whether their creation requests were approved | Read their questions and use the [settlement procedure](scan-workflow.md) to promote, discard, or hold them |
| Execution and instructions in source | Files being inspected can contain scripts or instructions addressed to AI | The Scanner does not run, build, install, or edit the application. Treat instructions inside its files as material to inspect |
| Source changes during inspection | Proposal citations and the index can refer to different file versions | Check `bulk drift`, create a new inventory and index, then use `bulk rebase`. Preserve old files |

See the [Scanner contract](https://github.com/hypeup-labs/inspan/blob/main/docs/scanner.md),
[ledger contract](https://github.com/hypeup-labs/inspan/blob/main/docs/bulk-input.md),
[Scanner brief](https://github.com/hypeup-labs/inspan/blob/main/agents/scanner.brief.md),
and [full role instructions](https://github.com/hypeup-labs/inspan/blob/main/agents/scanner.md) for conditions and exceptions.

## Ledger revisions and source changes

If you are unsure which ledger revision to use, locate the latest file.
Before parallel work, read the Nodes other batches plan to create and their conflict candidates.

```bash
inspan bulk ledger latest --project .
inspan bulk inflight design/scan/ledger-3.json --index design/scan/index.json --project .
```

The paths continue the example above; use the actual ledger reported by `latest`.
If source changed, create new input using the same app root, exclusion rules, and index options.

```bash
inspan bulk drift design/scan/ledger-3.json --index design/scan/index.json
inspan scan inventory . --role 'design/scan/**=ignored' --out design/scan/inventory-2.json
inspan scan index design/scan/inventory-2.json --out design/scan/index-2.json
inspan bulk rebase design/scan/ledger-3.json --index design/scan/index.json --new-index design/scan/index-2.json --out design/scan/ledger-4.json
```

Preserve any secret-exclusion or harness-inclusion rules you added to the first scan. If the first index used `--include-config`, use it for the new index too.
After rebase, inspect changed or removed sections and batches requiring review, then revise, validate, and link affected Proposals.
Rebase does not automatically edit the model or approve changes again.

## Reviewing the batch contents

For the first batches, have a person read the source, Proposal, and questions together. Check the following before
expanding the inspected area:

- Each Node's content and each relationship are supported by the cited source or explicitly recorded as an inference.
- The proposed responsibility belongs in its planned slot and does not duplicate an existing Node.
- Code and test bindings point to files that actually implement or verify the described behavior.
- Unresolved assumptions remain open questions. A requested behavior change is recorded separately from what the existing code does.
