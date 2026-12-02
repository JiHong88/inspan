# Generate documents from the model

This procedure creates a Markdown or HTML file from a View and checks whether it remains current as the model changes.
You need an initialized application, the Nodes to include, and a destination path. Select or create a View containing those Nodes.
The example registers `docs/task-flow.md`, writes it, and reads its status in the `docs` category.

[Overview](README.md) · [한국어](../ko/generated-docs.md) · [Code linking](code-linking.md)

## Output types

| Kind | Purpose | Writing and freshness |
| --- | --- | --- |
| Ordinary View rendering | Read current design or share a copy | Read with `render <VIEW_ID>`; save a new file with `--out` |
| GUI export | Retain a document/report copy | Defaults to `design/docs/`; export again when needed |
| Registered generated document | Keep a repository file as a rendering of the model | Marker Artifact plus `render --doc PATH`; open-items `docs` checks freshness |
| This repository's guides | Explain how to use and develop Inspan | Human-authored Markdown built into GitHub Pages by MkDocs |

“Generated document” here means a model output registered in your application.
Its Nodes supply the content and its View specifies which items to include and their order.

```mermaid
flowchart TD
    Proposal["Design Proposal"] -->|applies under policy| Node["Node: source decision"]
    Node -->|referenced by ID| View["View: selected items and order"]
    View -->|marker Artifact connects| File["Repository document path"]
    View -->|render --doc| Render["Deterministic rendering"]
    Render -->|replaces file and records observation| File
    File -->|compare model, baseline, and bytes| Gate["open-items docs"]
```

A View's `nodeIds` is an explicit list. Add a new Node to the appropriate View if it should appear in the document.

## View and file registration

Run these commands from the application directory to list Views and inspect the intended document. Replace `<view>`
with an actual ID from `views`:

```bash
inspan views
inspan view <view>
inspan render <view> --compact --lang en
```

If the View is absent or omits required Nodes, include its creation or update in the registration Proposal.

The AI creates or updates a View and Artifact through a Proposal, without directly editing `.inspan/model/`.
The Artifact's entire `description` uses this marker:

```text
inspan:generated view=<actual View ID> lang=en
```

`lang` is `en` or `ko`, defaulting to `en`. This is a string convention, not an additional schema field.
The Artifact uses `bindings: []` and has no `units` or `condition`.
A `.md` path produces compact Markdown; `.html` produces a full HTML document.
Adding, changing, or removing the marker is reviewed as `artifact_change`; that change authorizes the initial write.

The following fields belong to the Artifact operation in that Proposal. Use the actual View ID:

```json
{
  "path": "docs/task-flow.md",
  "description": "inspan:generated view=v_REPLACE_WITH_ACTUAL_ID lang=en",
  "bindings": []
}
```

Compilation rejects malformed markers or Views absent from the final model with `GENERATED_DOC_INVALID`.
See [Artifact markers](https://github.com/hypeup-labs/inspan/blob/main/docs/artifacts.md#생성-문서-표지) and the [View contract](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md#생성-문서).

After the AI writes the complete Proposal to `design/generated-docs.proposal.json`, validate and apply it:

```bash
inspan validate-proposal design/generated-docs.proposal.json
inspan change design/generated-docs.proposal.json
```

If `change` waits for approval, follow its returned commands. Continue after the registration has applied.

## Document generation

Use paths actually registered as generated documents and applied to the model:

```bash
inspan render --doc docs/task-flow.md
inspan open-items --category docs
```

Repeat `--doc` for selected files, or use `--docs` for all generated documents that are not current:

```bash
inspan render --doc docs/task-flow.md --doc docs/api.md
inspan render --docs
```

Do not combine `--doc`/`--docs` with a View ID, `--out`, `--format`, `--lang`, or `--compact`.
The registered Artifact determines language and format.

The Core checks the file SHA again immediately before writing, replaces through a sibling temporary file,
and records an observation. A concurrent edit can cause `GENERATED_DOC_CHANGED`.
File writing is outside the model Apply journal, so model application and document writing have separate outcomes.

For partial failures, read `partial`/`refused` and each file's `results` entry.
Exit 0 means every selected document was written or was already current; exit 1 means at least one was refused.
After writing, check that the `docs` report has no unresolved document work for those paths.

## Document states and actions

| State | Meaning | Next action |
| --- | --- | --- |
| `current` | Rendering, file, and latest observation agree | Read as is |
| `missing` | Registered file is absent | Generate with `render --doc` |
| `stale` | Previously written by Core, but differs from the current model | Regenerate with `render --doc` |
| `unwritten` | No generated baseline under the current Artifact | Initial rendering authorized by the marker change |
| `unrecorded` | Bytes match current rendering but lack the latest observation | `render --doc` records only the observation |
| `edited` | A baseline exists, but current bytes were not written by Core | Read the edit, carry intent into Nodes, then rewrite under policy |
| `orphan` | Marker references a missing View | Prepare a Proposal fixing the View or Artifact |
| `invalid` | Marker, model, path, observations, or another validation failed | Address the reported reason before writing |

The baseline consists of Core-generated observations under the current Artifact hash.
Observations from before a file became generated do not count. Marker and path changes are reviewed and establish a different
basis for the first write. `artifact-observation record` cannot substitute for the generated-document writer.

## Manually edited documents

If someone changes “title required” to “title optional” in the document, examine the intention before rewriting.
Use the diff command supplied by open-items:

```bash
git diff -- docs/task-flow.md
```

For an intended design change, prepare and apply a Node Proposal under the project's policy.
Overwriting an edited output then needs an acknowledgement:

| Decision mode | Required handling |
| --- | --- |
| Person decider outside loop | Supply the actual justification with `--reason` |
| AI decision mode | An eligible AI supplies `--ai`, `--reason`, and `--evidence` |
| Loop without AI decision mode | `--reason` cannot bypass the restriction; a person restores the file or carries its intent into Nodes and handles it |

Open-items supplies the next command for the current policy. Replace placeholders with actual judgment and evidence.
Without acknowledgement, `GENERATED_DOC_EDITED` preserves the file.
AI decisions appear in `inspan decisions`.

## Rule files and completion gates

Generated `.claude/rules/*.md` files collect patterns from View Nodes' `content.appliesTo` into `paths` frontmatter.
No valid patterns makes the document `invalid`; `.html` is disallowed under that directory.
The file includes a notice directing readers to change Nodes by Proposal and render again.

Non-current generated documents appear in the `docs` category selected by both loop and merge gates.
For `finish`, a document is in scope when its View includes a changed Node or its file/Artifact belongs to the task.
It must be resolved before that task can complete. Generated files are excluded from ordinary code-drift and
implementation changed-file checks and use their own baseline instead.

## Implementation and verification files

| Responsibility | File | Verification |
| --- | --- | --- |
| Marker parsing and Artifact constraints | [artifact_model.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/core/artifact_model.py) | Marker and compiler-rejection tests |
| View output | [view_renderer.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/view_renderer.py) | `test_view_renderer.py` |
| State, writing, observation | [generated_docs.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/generated_docs.py) | `test_generated_docs.py` |
| CLI arguments and results | [cli/render.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/cli/render.py) | Generated-document CLI tests |
| Open items and task scope | [open_items.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/open_items.py), [scope_gate.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/scope_gate.py) | `test_docs_surfaces.py` |
| Edit reminders and session start | [ai/claude_hook.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/ai/claude_hook.py), [session_start.py](https://github.com/hypeup-labs/inspan/blob/main/src/inspan/report/session_start.py) | Generated-document surface tests |

The [View contract](https://github.com/hypeup-labs/inspan/blob/main/docs/view-renderer.md) and [Open items contract](https://github.com/hypeup-labs/inspan/blob/main/docs/open-items.md#생성-문서docs)
define exact states, errors, and policy conditions.
