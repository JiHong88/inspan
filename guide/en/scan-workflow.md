# Scan review and draft settlement

Use this procedure to answer questions in registered design, settle drafts, and check scan completion.
For a migration from legacy code, also run the cutover checks in the last section.

[Overview](README.md) · [한국어](../ko/scan-workflow.md) · [Existing code](existing-code.md)

## Prerequisites and work files

Start after applying the skeleton and batches in [Existing code](existing-code.md).
Run commands from the application root. Paths below are examples; use the latest output ledger.

| File or state | Purpose |
| --- | --- |
| `.inspan/` | Applied Nodes, relationships, and change records |
| `design/scan/inventory.json` | Code files and extracted facts |
| `design/scan/index.json` | Section index built from the inventory |
| Latest scan ledger | Batch coverage and remaining questions |
| Applied L0/L1 skeleton | Domains and slots for subsequent Nodes; promoted to review in a separate Proposal |

`design/scan/outline.json` is the JSON outline produced by `scan outline`.
Writing that file does not register the skeleton or content Nodes.
Projects without code scans can use the question and draft procedures below, omitting scan ledger and inventory/index options.

## Step 1: Inspect questions

```bash
inspan open-items --category questions,estimates,conflicts --ledger design/scan/ledger-3.json --index design/scan/index.json --details --format json
```

| Category | What to inspect |
| --- | --- |
| `questions` | Blocking questions and ledger questions |
| `estimates` | Nonblocking questions attached to estimates |
| `conflicts` | Contradictory statements from different sources |

`standing: estimate` identifies a draft with an open structured inference question. Finding a thirty-day condition
in code does not establish that it is the intended policy. Keep the inference and question until the policy is confirmed.
A question marked `owner: human` belongs to the person under `standard`; effective scope `all` delegates an AI answer with evidence.

Read each row's question, evidence, `answerTemplate`, and `answerVia`. If `answerVia` is `relink`, update and relink
the batch Proposal instead of writing an answer file. The next section applies to items that support `answers`.

## Step 2: Write and apply answers

Copy each row's `answerTemplate` into an `items` array. This example records how the current implementation counts
days. Replace `itemKey` and `scan:sf_…` with actual output values and save it as `design/answers.json`.

```json
{
  "items": [
    {
      "itemKey": "0123456789abcdef",
      "text": "The current implementation counts elapsed calendar days.",
      "reason": "The refund deadline function uses the difference between dates.",
      "evidence": [
        {
          "reference": "scan:sf_0123456789abcdef",
          "description": "The function compares a date difference with thirty days"
        }
      ]
    }
  ]
}
```

Evidence for an inference answer uses verifiable scan facts, `path@commit`, a human-answered interview brief, or
another supported source. An AI decision cannot cite an AI-authored interview answer or arbitrary prose as evidence.
If the answer also changes the design body, include those edits in the template's `changes`.
Recording an answer does not rewrite the body automatically.

```bash
inspan answers design/answers.json --ledger design/scan/ledger-3.json --index design/scan/index.json --inventory design/scan/inventory.json --out design/answers-1.proposal.json
inspan change design/answers-1.proposal.json --inventory design/scan/inventory.json --index design/scan/index.json
```

The first command builds and checks a Proposal. The second evaluates approval requirements and applies it.
If change stops with exit code 4, follow its approval instructions. Resolving an answer uses the ordinary approval policy.

When a person has enabled AI decision mode and an AI is answering, add `--ai ai:scanner` to the first command.
Fill the returned `next` command's `--ai-decide`, `--reason`, and `--evidence` with the actual decision and evidence.
`--ai` alone does not widen authority. Human-owned questions require effective scope `all` for an AI decision.

| Output | Meaning and next action |
| --- | --- |
| `status: written` | Read the Proposal at `output`, then apply it using `next` |
| Nonempty `remaining` | Apply the current part, then use the same answer input and a new output filename for the next part |
| `status: nothing` | No work file was written; inspect the current question list |
| `ANSWER_PLACEHOLDER` or `EVIDENCE_*` | Replace example values or correct missing or changed evidence |

Scan evidence is checked against the current files. If a file changed, use an updated inventory/index and review
the answer's evidence again. Do not revert design or code merely to make an old citation pass.

## Step 3: Inspect drafts and write decisions

```bash
inspan open-items --category drafts --details --format json
```

Read each Node's content, revision, draft state, and open questions before choosing an action.
This example promotes one reviewed draft to `review`. Replace the Node ID and revision with current values,
then save it as `design/settle.json`.

```json
{
  "to": "review",
  "settle": [
    {
      "nodeId": "n_example_policy",
      "revision": 3,
      "action": "promote",
      "reason": "The responsibility and code evidence were reviewed, with no open questions."
    }
  ]
}
```

| Action | When to use it | Condition |
| --- | --- | --- |
| `promote` | Design review is complete | Resolve open inference questions first; a draft moves to review |
| `deprecate` | Retire design that was previously confirmed | Not available for a draft that was never confirmed |
| `trash` | Discard an unused draft | Remove references or name their replacement with `into` |
| `hold` | Wait for a defined condition | Record a reason and any completion condition in `hold` |

Do not combine `items` and `settle` in one file. Merging Nodes requires a separate Proposal that reallocates their responsibilities and references.

```bash
inspan answers design/settle.json --out design/settle-1.proposal.json
inspan change design/settle-1.proposal.json
```

The result's `part` describes the current Proposal's targets and operation count. `remaining` counts work left,
`separate` lists decisions split by approval requirements, and `refused` lists decisions that cannot proceed.
A nonempty `refused` stops with exit code 1 and writes no Proposal. Correct or remove those decisions before retrying.

Under AI decision mode, also pass `--ai ai:scanner` to the settlement command and supply the approval evidence in
the returned `next` command. Remove applied rows from the input, then check the remaining Nodes and revisions before building the next part.
`--max-ops` counts operations, including reference moves, rather than Nodes.
Stale revisions are refused by default; use `--drop-stale` only when intentionally excluding those decisions.

### Draft age and holds

Age counts committed ChangeSets rather than elapsed time. The default grace is 20 changes; the total hold limit
is 100 changes from the original hold. Settings and history determine the following states.

| State | Action |
| --- | --- |
| `fresh`, `estimate` | Within grace; an estimate is not a confirmed rule |
| `due`, `estimate_due` | Grace elapsed; resolve questions or settle the draft |
| `held` | Waiting for the hold condition |
| `hold_expired` | The deadline elapsed or the completion condition was met; review again |
| `hold_invalid` | Correct the hold condition or choose another action |
| `hold_exhausted` | The total hold limit was reached; changing the reason does not restart it |

## Step 4: Check scan completion

After handling questions and drafts, check the latest ledger:

```bash
inspan open-items --fail-on scan --ledger design/scan/ledger-3.json --index design/scan/index.json --details --format json
```

The scan gate checks questions, conflicts, incomplete scan work, and due drafts.
Follow each row's instructions for empty slots, unlinked batches, divergent ledgers, and other outstanding work.
`--category scan` reads only the scan category; it is not the combined completion check.

Check that `gate.status` is `passed` and both `failed` and `notChecked` are empty.
`draft` means some checks were unavailable. Do not report completion from exit code 0 when the gate is draft.
This check does not establish that application code or tests are complete. Use
[Code linking and completion](code-linking.md) for implementation checks.

## Step 5: Check migration cutover

Use this section when migrating legacy code to a new implementation. A person selects the actual legacy path at their own terminal:

```bash
inspan config migration on --legacy-root legacy/
inspan open-items --fail-on cutover --ledger design/scan/ledger-3.json --index design/scan/index.json --details --format json
```

Inspect estimate ratios, file coverage, slot fill, quality findings, and audit state in the output.
Defaults include at most 10% estimates overall, no estimates in L0–L2, at least 98% file coverage, and 100% slot fill.
The [contract](https://github.com/hypeup-labs/inspan/blob/main/docs/scan-workflow.md) lists all thresholds.

A person starts the sample, reads each sampled Node and its evidence, and records a verdict.
Replace `reviewer` with the actual reviewer and `EX-001` with a key or ID from the sample:

```bash
inspan audit start --seed migration-review --by reviewer --inventory design/scan/inventory.json
inspan audit record EX-001 --verdict pass --by reviewer
```

Under effective AI scope `all`, the AI reads the same sample and evidence and uses its own recorded decision:

```bash
inspan audit start --seed migration-review --ai scanner --reason "Review the migration sample" --evidence design/scan/inventory.json "Source inventory" --inventory design/scan/inventory.json
inspan audit record EX-001 --verdict pass --ai scanner --reason "Design matches the inspected source" --evidence src/example.py "Checked the stated behavior"
```

Replace the example evidence with what was actually read. The records identify an AI reviewer and scope `all`;
they do not say a person audited the design. `standard` keeps this action with the person.

Editing or deleting sampled design invalidates its old verdict. Increasing the required audit size also requires
a new sample if the existing one is too small. After judging all samples and resolving remaining items, rerun the
cutover command and check for `gate.status: passed`.

Cutover requires a scan ledger and rejects `--owner`, `--baseline`, and `--no-ledger`.
A summary that omits file coverage cannot establish completion.
