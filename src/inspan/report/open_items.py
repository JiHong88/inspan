"""Read-only list of what a project still owes after its changes (`inspan open-items`).

These categories, each decided by the Core function that owns its rule; nothing is judged here again:

- `important`: values marked important (`content.x-important`) that a session or AI kept instead of changing and
  that wait for the person's decision (`important_kept.waiting_values`): one item per value with the choice, its
  kept record ids and the person's keep line (`next`). Owner `human` under every decider, outside the loop and
  merge gates; none: `off`; records that cannot be read: `not_checked` with IMPORTANT_KEPT_UNREADABLE.
- `questions`: the questions the project's bulk-input ledger still holds (the batches' copies of their Proposals,
  `bulk link --proposal-file`), as `ledger_sources.open_questions` reads them, without withdrawn ones. The caller
  hands them in (`questions`: `ledger_sources.ledger_questions`, which finds the ledger or takes the ones named;
  several ledgers, or a folder's newest ones, are merged: a question carried in several chains is one row, of the
  ledger with the highest revision, and names every ledger that holds it in `ledgers`).
  A row's `state` is `ledger_sources.question_state`: `open` (its batch is not applied), `carried` (applied, it
  blocked nothing) and `stale` (applied while its copy still holds a blocking question: the answered Proposal is
  linked again). Ordered stale, open (blocking first), carried, each in batch order. No ledger, or none asked
  for: `off` (no item, count 0). A ledger that cannot be chosen or read: `not_checked` with LEDGER_AMBIGUOUS,
  LEDGER_TRUNCATED, NO_INDEX or LEDGER_UNREADABLE and what to pass.
- `unreviewed` and `stale`: impact candidates of every completed ChangeSet (committed, and not reverted by a
  committed rollback that is itself not reverted: `ledger.reverted_change_sets`) as `get_impact_reviews`
  reports them (`impact_review.ReviewStatus`). `unreviewed` has no review; `stale` has a review whose
  `state` is `stale`, or whose tracked registered files (`implementationFreshness`) are `stale`. A ChangeSet
  whose candidates or reviews cannot be read is one `stale` item with `state: unreadable` and the error.
  `erased_evidence` (an explicit permanent erasure removed the reviews) is counted under `scope`, not listed.
  A stale review of a Node that has a newer current review (recorded later, by `history.time_order`) is
  superseded: it is counted under `scope.supersededReviews`, not listed. History keeps every review.
- `code`: registered files whose latest observation is not `current` (unobserved, changed, missing,
  unreadable, or an observation history that cannot be read), read as drift reads them. A managed project's
  loop gate selects it with `implementation` and `coverage` (`project.MANAGED_GATE`): once an edit of a registered
  file is committed, or outside Git, `implementation` knows no changed file and only this category reports it.
- `lag`: design lag (code/design_lag.vanished): one item per live Node that states identifiers (its title, summary and
  content, x-* annotations left out, x-codeValues values in) that the code had at an anchor commit (the last commit
  before a committed ChangeSet, or HEAD) and live code no longer has, with the terms (`terms`: term, lastSeenAnchor,
  lastSeenPaths), by key. It is a judgement of the design (owner by the approval mode of the Node's layer, as an
  impact candidate's): revise the Node by Proposal, or add `content.x-notInCode` [{term, why}] by Proposal where the
  design still holds. Observations, bindings, test runs, impact reviews and fix --why never clear it. Stored
  x-notInCode entries that acknowledge nothing are listed in `malformed`. Outside Git, or with no registered folder,
  the category is `off` (`reason`); a Git read that fails or times out, or a shallow clone that lacks the commit
  before a ChangeSet, is `not_checked`. The loop gate (`project.MANAGED_GATE`) selects it, so the merge gate does too.
- `docs`: generated documents (report/generated_docs: an Artifact whose description is `inspan:generated view=…`) that
  are not the rendering of their View, as generated_docs.doc_state judges them, by path: {path, artifactId, viewId,
  nodeIds (the View's Nodes), state (`invalid`, `orphan`, `missing`, `unrecorded`, `stale`, `unwritten`, `edited`)[,
  reason][, diff], next}. `next` is `inspan render --doc PATH`; for an `edited` one with the acknowledgement of the
  decider (generated_docs.edit_words: --reason, or the AI decision words under the AI decider; none in loop mode,
  where render refuses and the person restores the file) and `diff`, the `git diff` that shows the hand edit, whose
  content goes to the Nodes by Proposal first; for an `invalid` or `orphan` one the Artifact (`inspan artifact ID`),
  which a Proposal fixes. Owner `ai`, but `edited` follows the decider: the person's (it may be their intent), the
  AI's under the AI decider (`decideVia: proposal`). `off` while no Artifact carries the marker. These files are left
  out of `code` (only render --doc records them). Both gates select it: a stale or edited document fails the finish
  that changed its Nodes, and the merge.
- `implementation`: the implementation checks (`implementation_check.changed_scope` and `check_change`: Git
  from `base` to HEAD plus the working tree, or `changed_files`) of recent completed ChangeSets, all against
  one changed-file scope. An error of a file itself (CHANGED_FILE_ERRORS: an unregistered code file, a changed
  registered file without a current observation, in a managed project a registered code file without a
  binding) fails every check it applies to alike, so it is one item for the file; a ChangeSet is an item when its
  check has an error of its own (a Node without code or
  test code). Recent is newer than the anchor: the newest completed ChangeSet that changed a Node in an
  implementation layer and whose check has no error of its own (the last implementation handoff that holds
  apart from today's changed files). With `since`, every completed ChangeSet applied after that committed
  ChangeSet is checked instead. Without Git and without `base`/`changed_files` the category is `not_checked`;
  before the first commit it is checked (`scope.source: unborn`: every staged or untracked-unignored file).
  A managed project is checked without Git too (`scope.source: filesystem`: no changed file is known).
- `coverage`: the standing state of a managed project (Config `implementation.managed`), read from the disk and
  the model with no ChangeSet window, commit or diff: a code file under `managed.roots` that no Artifact
  registers (`unmanaged_file`) or that is registered without any binding (`unbound_file`; both from
  `implementation_check.managed_files`), a Node of `managed.lifecycles` in an implementation layer without a
  confirmed implements or follows binding (`node_without_code`: test code alone is not its code) and an L6 one
  without a confirmed verifies binding (`spec_without_test_code`), both as `implementation_check.node_coverage`
  judges them. A Node that has suggested bindings alone says `suggestedOnly`. Under `implementation.findings: warn`
  an item's `severity` is `warning` and it still counts (`ruleSeverity: error`). Without the key the category
  is `off`: no item, count 0 (never None), so a gate that selects it passes; the text form leaves it out.
- `tests`: the live Nodes whose latest recorded test run (test_runs.node_test_states: finishedAt, recordedAt, ID, as
  implementation_check orders them) did not pass, with the run, its outcome, `regression` (an earlier run of the Node
  passed: `lastPassedRunId`) and the session-reported `failures` when the run names them; regressions first, then by
  layer and key. Always `ai`: it fixes the code and records a passing run, which takes the item off. A record that
  cannot be read is counted in `issues`. With no test-run record at all the category is `off` (count 0). The loop
  gate (`project.MANAGED_GATE`) selects it: a run that failed stops the finish of the work that owns its Node.
- `rules`: rule check hits (`content.checks`, code/rule_check) of the registered files, as drift reads them: one item
  per rule check and file whose hits no confirmed deviates binding makes known (a suggested one says `deviation`, a
  confirmed follows `contradicts`). Always `ai`: it fixes the code, or proposes the deviation or a corrected check. A
  hit is a candidate, not a verdict. Without any check in the model the category is `off` (count 0). The loop
  gate (`project.MANAGED_GATE`) does not select it, so hits that were there before do not block a handoff
  (implementation-check reports the hits a change introduces); the merge gate (`project.MERGE_GATE`) and
  `--fail-on rules` do.
- `unguarded`: rule Nodes nothing guards: live, not deprecated, in L1 with a type in approval.RULE_TYPES, without a
  `content.checks` entry and without a confirmed `verifies` binding on any Artifact (one with a `condition`, dead or
  stale, does not count), by key (`unguarded_rule`). Always `ai`: it writes a check or test code and binds it. Advice:
  a finish never owns it (scope_gate.UNSCOPED), and the category is `off` while no such Node exists.
- `conflicts`: conflict records (`content.x-conflicts`, conflict_record) of Nodes that are not deprecated: each
  `open` entry, with its readings, the other Nodes it involves and a `resolve` template of the update_node changes
  that record the person's decision (with `expectedRevision`), and each `malformed` entry (`read_conflicts`). An open
  entry whose readings cite a ledger question (a source `q_<id>`: conflict_record.cited_questions) is the same
  decision: the question's row leaves `questions` and the entry lists it with the command that relinks its batch
  (`fold_cited_questions`), so the person sees and counts it once.
  The loop gate (`project.MANAGED_GATE`) does not select it; the merge gate and `--fail-on conflicts` do.
- `edges`: suggested Edges, with the layers of their ends.
- `deferred`: ChangeSets applied under deferred review (config `approval.deferReview`, change_review) that no person
  accepted and no committed rollback reverts, oldest first: why the policy asked for a person (`reasons`), the
  operation and impact counts and whether a rollback can be prepared now (`rollback`). Always `human`: accepting or
  rolling back is the person's. The category is `off` while deferReview is absent and nothing deferred is open.
  The loop gate (`project.MANAGED_GATE`) does not select it, so a loop's finish does not fail on it; the merge gate
  (`project.MERGE_GATE`, the CI workflow) and `--fail-on deferred` do.
- `pending`: prepared requests under <app>/design that nobody applied (prepared_requests.waiting_requests: a
  prepared_apply of this project, unchanged since prepare, its ChangeSet not in the history, not rejected), newest
  first: {path, changeSetId, hash8, summary, preparedAt, state, aiDecidable, prepared, approval, next[,
  importantChanges][, staleReason][, personArgv, applyArgv]}. `state` `approval_required` (owner `human`: `next` is
  the person's `apply --approve`; one that changes a value marked important and that no AI decides carries
  `personArgv`, the line that records the person's yes said in the conversation, and `applyArgv`), `approved` (an
  approval of it is there: `apply --approval`), `not_applied` (it needs none: the plain `apply`), `stale` (it no longer
  rebuilds on the model: `next` prepares it again, `change <its Proposal> --replace`, with `<proposal>` when no
  Proposal file lies next to it) or `superseded` (its values are in the model already: `next` is the `log` of its
  first target), all four `ai`. `off` with none. Neither gate selects it: a prepared request changes nothing until it
  is applied.
- `edits`: valid model files (Node, Edge, View, Artifact, config.json) edited outside Core after their last journaled
  write, and Node, Edge, View and Artifact files deleted outside Core (model_repair.outside_edits): {path, entity,
  targetId, nodeId and key of a Node, state `edited` or `deleted`, changeSetId of a deleted one's last write}, each
  with `next` `inspan repair <path>` (edited) or `inspan diff <chg> --entity E --target ID` (deleted: the person puts
  the file back, and removes it through Core if they mean to). Always `human`: a repair is approved by a person at a terminal. A file with no
  journaled write (a fixture, init's config.json), a broken one (repair --check) and an ambiguous one (the merge
  guard) are not listed. With nothing edited the category is `off` (count 0, left out of the text). Both gates select
  it: a hand edit bypasses approval, so it stops the finish that owns its Node and the merge.

Every item carries `next`: the exact command to run next (for a design-only file, its prepare `&&` its record with
--reason, whose placeholder the caller replaces first; for an unregistered file of a managed project while a
completed ChangeSet other than the newest still owes code, the draft command with the ChangeSet left as a
placeholder, since nothing says which one the file was written for: the category's `owing` lists them). A command
that writes a file names one that no
earlier round wrote (after the latest record it replaces; a coverage draft is the file of its ChangeSet and round
under <app>/design, `implementation_check.binding_draft_path`), so it runs where the last round ran. Items are
ordered: ChangeSets newest first as `inspan log` lists them (their candidates by Node ID), files by path
(in `implementation`, before the ChangeSets; in `coverage`, before the Nodes, which go by layer and key),
Edges by ID. The caller holds no write gate and nothing is written.

Every item also carries `owner` (`human` or `ai`) and the report counts both (`owners`); the GUI's "for you" and
"for the AI" groups are these. Work an AI does or prepares is `ai`. A judgement (an impact candidate's review, a
suggested Edge, a Node with design lag) follows the approval mode of its Nodes' layers (`approvalMode`, as approval.approval_requirement
resolves it): `strict` is `human`; `balanced` is `ai` with `askWhenUnclear: true` (the AI judges and asks the person
when the judgement is unclear); `autonomous` is `ai`. An open conflict record is `human` in every mode (which source
holds is the person's decision), a malformed one `ai`; so is an `open` or `carried` question (it asks the person), a
`stale` one `ai` (it relinks the answered Proposal). The gate reads none of these unless it is given an owner.

Under AI decision mode (ai_decisions.effective_decider `ai`) the person's decisions become the AI's: an open conflict,
an open or carried question, a deferred ChangeSet, a judgement under a strict mode and a prepared request whose
approvalRequirement says an AI decision may approve it are owner `ai` with `aiDecision: true` and either `decideArgv`
(the command an AI decides it with: `change-review accept --ai`, an impact-review record under an ai: actor, or
`approve --ai` with `applyArgv` after it) or `decideVia` (`proposal_ai_decisions`: a Proposal with `aiDecisions`; a
suggested Edge `change_ai_decide`: a Proposal applied with `change --ai-decide`; a Node with design lag `proposal`: the
Proposal that revises it or adds content.x-notInCode). `edits` stays `human`. The
`decisions` category (owner `human`) lists the AI decisions of `inspan decisions` the person has not acknowledged
(`inspan decisions ack`): a notification, in neither gate; `off` under the person decider with none left.

`digest` identifies the open items (each item's identity fields and each category's status): two reports with the
same digest owe the same things, so a loop that sees it twice made no progress. Every item also carries `itemKey`
(`item_key`: its category and the fields that name what it is about, without its progress), and the report lists every
key in `itemKeys` (with a lag item's term keys, `lag_term_keys`, and an edited docs item's edit key, `docs_edit_keys`):
a later gate given this report as a baseline fails only on items whose key is not in it (a lag item: or with a term
the baseline did not hold; a docs item: or with a hand edit it did not hold), so a loop
judges its own work apart from the debt it started with. `fold_report` shapes what the CLI prints (folding,
--category, --owner); the counts, owners, gate, digest and itemKeys are of the whole report.

Four gates are named (`fail_on_categories` aliases): `loop` (`project.MANAGED_GATE`: the categories finish and fix
check, a session's own work) and `merge` (`project.MANAGED_GATE` plus the person's decisions and the rule hits:
`project.MERGE_GATE`, the CI workflow of `inspan guard ci`), scan (questions, conflicts, scan work and drafts),
and cutover (migration thresholds and the human audit). A scan category selection does not expand its gate alias.
Model estimate questions, scan slots, draft deadlines and migration rows use the same owner/itemKey contract.
Every row names a processing route; answerable rows carry an answerTemplate after their stable identity is stamped.
"""
import hashlib
import json
from pathlib import Path
import shlex

from ..core.apply_engine import check_documents
from ..core.approval import RANK, RULE_TYPES
from ..core.conflict_record import FIELD, PLACEHOLDERS, cited_questions, read_conflicts
from ..core.artifact_observation import (AI_DECISION_WORDS, IMPACT_REVIEW_PLACEHOLDER, REASON_PLACEHOLDER,
                                   ArtifactObservationError, loop_mode,
                                   observation_records,
                                   observation_status, unedited_design_change)
from ..code.design_lag import vanished
from ..code.drift import project_option
from ..code.git_read import GitError
from ..core.history import HistoryError, HistoryQuery
from ..core.impact_review import ImpactReviewError, ReviewStatus
from ..code.implementation_check import (CHANGE_PLACEHOLDER, DEFAULT_FINDINGS, DEFAULT_LAYERS, OWING_SHOWN, RULES, SUBMIT_WAIT,
                                   binding_draft_arg, changed_scope, check_change, code_debts, committed_count,
                                   design_copy_here, draft_change, latest_implementation_change, linked_worktree, managed_files,
                                   managed_settings, no_design_here, node_coverage, open_choice)
from ..intake.ledger import reverted_change_sets
from ..core.model_store import (RecoveryRequiredError, StoreBusyError, StoreError, decode_json, project_access,
                                read_snapshot, time_order)
from ..core.project import MANAGED_GATE, MERGE_GATE, SCAN_GATE, CUTOVER_GATE
from ..core.answers import answer_kind, answer_template, answer_via
from ..core.inferred_record import open_inferred, standing
from ..core.draft_age import DRAFT_FAIL_STATES, draft_rows, unsettled_slots
from ..core.validate import check_snapshot
from .generated_docs import doc_state, edit_words, generated_artifacts
from ..code.rule_check import has_checks, next_command as rule_next, run_checks
from ..code.test_runs import node_test_states, runs_from

# The one wording finish, open-items and the agents use for suggested Edges: deciding one is optional.
EDGES_OPTIONAL = ("optional: deciding a suggested Edge is not part of finishing a change and nothing waits on it; "
                  "leave it unless the work needs it decided")
CATEGORIES = ('important', 'questions', 'estimates', 'unreviewed', 'stale', 'code', 'lag', 'docs', 'implementation', 'coverage', 'tests', 'rules',
              'unguarded', 'scan',
              'conflicts', 'drafts', 'edges', 'deferred', 'pending', 'edits', 'decisions', 'migration')
# The gates a `--fail-on` value can name instead of its categories: `loop` (finish and fix: a session's own work) and
# `merge` (CI: the loop gate plus what a protected branch waits on). `any` is every category.
GATE_ALIASES = {'loop': MANAGED_GATE, 'merge': MERGE_GATE, 'scan': SCAN_GATE, 'cutover': CUTOVER_GATE}
FAIL_ON = tuple(dict.fromkeys((*CATEGORIES, *GATE_ALIASES, 'any')))
CATEGORY_ROUTES = {
    'answers': ('questions', 'estimates', 'conflicts', 'drafts'),
    'ai_decidable': ('unreviewed', 'stale', 'edges', 'deferred', 'pending'),
    'work': ('code', 'lag', 'docs', 'implementation', 'coverage', 'tests', 'rules', 'unguarded', 'scan'),
    'human_only': ('important', 'edits', 'decisions', 'migration'),
}
ROUTE_OF = {name: route for route, names in CATEGORY_ROUTES.items() for name in names}
# Who resolves an item (`owner`): a judgement (an impact candidate's review, a suggested Edge) is `human` under a
# strict approval mode and `ai` otherwise; `ai` does or prepares the rest (observations, implementation checks, a
# review whose files alone changed, an unreadable history).
OWNERS = ('human', 'ai')
JUDGED_STATES = ('unreviewed', 'stale')  # review states of an impact candidate that ask for a judgement of the design
OBSERVE_STATES = ('unobserved', 'changed')  # a code item a new observation resolves
# implementation-check errors of a file itself: the same in every check they fail
CHANGED_FILE_ERRORS = ('stale_observation', 'unregistered_change', 'unbound_file', 'rule_violation')
UNBORN_SOURCE = 'the working tree (no commit yet)'  # the text form of scope.source `unborn`
# The text form of scope.source `filesystem`: a managed project outside a Git worktree.
NO_GIT_FILES = 'no changed file is known without Git (unregistered files are read from the managed roots on disk)'
# A coverage item of a Node: the rule (implementation_check.RULES) and the node_coverage `suggestedOnly` part it reads.
COVERAGE_RULES = (('node_without_code', 'code'), ('spec_without_test_code', 'verifies'))
RULES_DRAFT = 'design/rule-checks.proposal.json'  # the new file a `rules` category's draft command names
NOTE = ('A report, not a gate of Core: it never edits the model, records or files. --fail-on turns it into a CI gate.')
# The values a review item's one-line `record` leaves to the reviewer. Quoted, each reaches the CLI as it is: an
# unedited line is refused (--disposition and --actor-kind take fixed choices; cli.review_assessment refuses the rest).
RECORD_PLACEHOLDERS = {'disposition': '<disposition>', 'reason': '<why>', 'actor': '<your name>',
                       'actorKind': '<human|agent>', 'reference': '<what you checked>', 'description': '<what it showed>'}
RECORD_FLAGS = ('--disposition', RECORD_PLACEHOLDERS['disposition'], '--reason', RECORD_PLACEHOLDERS['reason'],
                '--actor', RECORD_PLACEHOLDERS['actor'], '--actor-kind', RECORD_PLACEHOLDERS['actorKind'],
                '--evidence', RECORD_PLACEHOLDERS['reference'], RECORD_PLACEHOLDERS['description'])


def _command(args, project_arg):
    return shlex.join(['inspan', *map(str, args)]) + project_option(project_arg)


def open_items(project, *, base=None, changed_files=None, since=None, project_arg=None, history=None, cwd=None,
               questions=None, migration_files=False):
    """The report of every open item. `base`/`changed_files` give the implementation check its changed files
    (as `inspan implementation-check`); `since` (a committed ChangeSet ID) replaces the recent window.
    `project_arg` is the CLI's --project, repeated in every printed command. `history` is a HistoryQuery of
    the current history state the caller already holds (the GUI's HistoryCache); None reads it here. `cwd` is
    the folder the printed commands will run in when the caller knows it (the CLI): a coverage draft is then
    named so that it reaches <app>/design from a folder below the application too
    (`implementation_check.binding_draft_arg`). `questions` is the ledger's answer of
    `ledger_sources.ledger_questions` (None: the category is `off`)."""
    if changed_files is not None and base is not None:
        raise ValueError('use either a Git base commit or an explicit changed-file list')
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        return open_items_from(root, query, base=base, changed_files=changed_files, since=since,
                               project_arg=project_arg, history=history, cwd=cwd, questions=questions,
                               snapshot=snapshot, migration_files=migration_files)


def open_items_from(root, query, *, base=None, changed_files=None, since=None, implementation=True,
                    observations=None, project_arg=None, history=None, cwd=None, questions=None, snapshot=None, migration_files=False):
    from ..core.ai_decisions import effective_ai_scope, effective_decider  # late: it imports the Apply Engine's history readers
    snapshot = snapshot if snapshot is not None else read_snapshot(root)
    return _open_items_from(root, query, snapshot, effective_decider(root, snapshot), base=base,
                            changed_files=changed_files, since=since, implementation=implementation,
                            observations=observations, project_arg=project_arg, history=history, cwd=cwd,
                            questions=questions, migration_files=migration_files, ai_scope=effective_ai_scope(root, snapshot))


def _open_items_from(root, query, snapshot, decider, *, base=None, changed_files=None, since=None, implementation=True,
                     observations=None, project_arg=None, history=None, cwd=None, questions=None, migration_files=False,
                     ai_scope='standard'):
    """open_items on a model the caller already read and checked (`check_documents`) under the read gate on `root`.

    `implementation=False` leaves that category `not_checked` (`DISABLED`, the report's --no-drift: no Git
    reads). `observations` ([{artifactId, path, state, staleReasons}] of every registered file,
    as design_overview reads them) saves reading every file again."""
    from ..core import migration
    settings = migration.effective(root, snapshot)
    history = history or HistoryQuery(root)
    committed = history.committed_changes()
    reverted = reverted_change_sets({entry['changeSetId']: entry['record'] for entry in committed})
    completed = [entry for entry in committed if entry['changeSetId'] not in reverted]
    if since is not None and not any(entry['changeSetId'] == since for entry in committed):
        if history.has_change_set(since):
            raise HistoryError('HISTORY_UNAVAILABLE', f'--since needs a committed ChangeSet: {since}')
        raise HistoryError('UNKNOWN_CHANGESET', f'unknown ChangeSet: {since}')
    unreviewed, stale, impact = _impact(root, history, query, completed, project_arg)
    code, code_next, observe = _code(root, query, observations, project_arg, decider)
    managed = managed_settings(query.config)
    runs = runs_from(root, query)  # read once: the implementation checks and the tests category
    # The code files of a managed project are listed once, for the implementation checks and for coverage.
    listing = managed_files(root, query, managed) if managed is not None and implementation else None
    disabled = ('DISABLED', 'the implementation check was turned off (no Git reads)')
    lag = _lag(root, query, history, project_arg, settings=settings) if implementation else _not_checked(*disabled)
    legacy = lag.pop('_legacy', {})
    categories = {
        **_answer_categories(query, questions, project_arg),
        'unreviewed': {'status': 'checked', 'items': unreviewed},
        'stale': {'status': 'checked', 'items': stale},
        'code': {'status': 'checked', 'items': code, **({'next': code_next} if code_next else {})},
        'lag': lag,
        'docs': _docs(root, snapshot, query, decider, project_arg),
        'implementation': (_implementation(root, query, history, committed, reverted, base, changed_files, since,
                                           project_arg, observe, listing, runs)
                           if implementation else _not_checked(*disabled)),
        'coverage': ({'status': 'off', 'items': []} if managed is None else
                     _coverage(root, query, completed, managed, listing, project_arg, cwd) if implementation else
                     _not_checked(*disabled)),
        'tests': _tests(root, query, runs, project_arg),
        'rules': _rules(root, query, project_arg),
        'unguarded': _unguarded(query, project_arg),
        'scan': _scan(query, questions, project_arg),
        'drafts': _drafts(root, query, history, project_arg),
        'edges': {'status': 'checked', 'items': _edges(query, project_arg)},
        'deferred': _deferred(root, history, project_arg),
        'pending': _pending(root, snapshot, project_arg, cwd),
        'edits': _edits(root, project_arg),
        'decisions': _decisions(root, snapshot, decider, project_arg),
        'important': _important(root, snapshot, history, project_arg),
    }
    categories['migration'] = {'status': 'off', 'items': []}
    _unsettled_scan(categories, query, project_arg)
    categories = {name: categories[name] for name in CATEGORIES}  # the report's order
    fold_cited_questions(categories, project_arg)  # a conflict that cites a ledger question shows the decision once
    _append_model_questions(categories, query, project_arg)
    categories['migration'] = _migration(root, query, snapshot, history, categories, questions, project_arg,
                                         migration_files, settings=settings, legacy=legacy)
    if categories['edges']['items']:  # every suggested Edge in one list
        categories['edges']['next'] = [_command(['edges', '--status', 'suggested'], project_arg)]
    # Only a category that could not be checked has no count: one that is `off` owes nothing.
    counts = {name: (None if value['status'] == 'not_checked' else len(value['items']))
              for name, value in categories.items()}
    total = sum(n for n in counts.values() if n)
    status = 'open' if total else 'clear' if None not in counts.values() else 'not_checked'
    owners = dict.fromkeys(OWNERS, 0)
    for name, value in categories.items():
        for item in value['items']:
            _stamp(name, item, query, decider, project_arg, ai_scope)
            owners[item['owner']] += 1
    for entry in categories['questions'].get('inConflicts') or ():  # still unanswered: a gate on questions sees it
        # The same owner as the conflict it is folded into: the AI's to settle under the ai decider.
        entry['owner'] = 'human'
        if decider == 'ai':
            entry.update(owner='ai', aiDecision=True, **decide_how('questions', entry, project_arg))
        entry['itemKey'] = item_key('questions', entry)
    activity, notifications = activity_projection(categories)
    return {'kind': 'open_items', 'status': status, 'counts': {**counts, 'total': total}, 'owners': owners,
            'activity': activity, 'notifications': notifications,
            'digest': digest(categories), 'itemKeys': item_keys(categories), 'categories': categories,
            'decider': decider, 'aiScope': ai_scope,
            'scope': {'completedChangeSets': len(completed), 'revertedChangeSets': len(reverted & {e['changeSetId'] for e in committed}),
                      **impact, 'registeredFiles': len(query.artifacts),
                      'openConflicts': sum(item['state'] == 'open' for item in categories['conflicts']['items']),
                      'suggestedEdges': counts['edges'], 'openQuestions': counts['questions'],
                      'managed': managed is not None},
            'authority': 'report_only', 'note': NOTE}


def activity_projection(categories):
    """Separate work from optional read receipts without changing legacy counts, identity, gates or history."""
    from ..core.ai_decisions import notification_summary
    owners = dict.fromkeys(OWNERS, 0)
    not_checked = [name for name, category in categories.items() if category['status'] == 'not_checked']
    for name, category in categories.items():
        if name != 'decisions':
            for item in category['items']:
                owners[item.get('owner', 'ai')] += 1
    total = sum(owners.values())
    activity = {'status': 'open' if total else 'not_checked' if not_checked else 'clear',
                'total': total, 'owners': owners, 'notChecked': not_checked}
    decisions = categories.get('decisions', {'status': 'off', 'items': []})
    return activity, notification_summary(decisions['items'], decisions['status'])


def _not_checked(reason, message):
    return {'status': 'not_checked', 'reason': reason, 'message': message, 'items': []}


def _error(exc):
    """The error object the CLI prints for the same failure (the codes of cli.error_envelope)."""
    if isinstance(exc, (ImpactReviewError, HistoryError)):
        return exc.as_dict()
    return {'code': 'STORE_ERROR' if isinstance(exc, (StoreError, OSError)) else 'INVALID_INPUT', 'message': str(exc)}


# --- ledger questions -----------------------------------------------------------------------------------------

PROPOSAL_PLACEHOLDER = '<answered-proposal.json>'  # the Proposal file a stale question's relink names
QUESTION_CHARS = 160  # characters of a question's text its line of text shows


def next_ledger(ledger, revision):
    """The new ledger file a relink writes (`bulk link --out` never overwrites): `<stem>-r<revision + 1>.json` beside
    the ledger, a trailing `-r<N>` of the stem replaced."""
    path = Path(ledger)
    stem = path.stem
    head, _, tail = stem.rpartition('-r')
    if head and tail.isdigit():
        stem = head
    return str(path.with_name(f'{stem}-r{(revision or 0) + 1}.json'))


def relink_command(row, project_arg):
    """The command that links a question's batch again with the answered Proposal file (its placeholder replaced),
    which takes the question off the list: a new ledger beside the row's own (`next_ledger`)."""
    return _command(['bulk', 'link', row['ledger'], row['batchId'], '--proposal-file', PROPOSAL_PLACEHOLDER,
                     '--out', next_ledger(row['ledger'], row['revision'])], project_arg)


def _questions(found, project_arg):
    """The `questions` category of a `ledger_questions` answer: `off` without one, `not_checked` when no ledger could be
    chosen or read, else every row with its `ledger` and `next` (stale: link the answered Proposal again; open and
    carried: the source map of its first document, where the question is read in its context). A merged answer
    (several ledgers) gives each row the commands of its own ledger and the category `ledgers` and `unread`."""
    if found is None or found.get('status') == 'none':
        return {'status': 'off', 'items': []}
    if found['status'] not in ('found', 'given'):
        extra = {key: found[key] for key in ('ledger', 'index', 'ledgers') if found.get(key)}
        return {**_not_checked(found.get('reason') or 'LEDGER_UNREADABLE', found.get('message') or found['status']),
                **extra}
    items = []
    for row in found['rows']:
        row = {**row, 'ledger': row.get('ledger') or found['ledger'], 'index': row.get('index') or found['index'],
               'revision': row['revision'] if 'revision' in row else found.get('revision')}
        if row['state'] == 'stale':
            command = relink_command(row, project_arg)
        else:
            command = _command(['bulk', 'map', row['ledger'], '--index', row['index'],
                                *(['--file', row['paths'][0]] if row['paths'] else [])], project_arg)
        if not found.get('merged'):  # one ledger: the category names it once
            row = {key: value for key, value in row.items() if key not in ('index', 'revision')}
        items.append({**row, 'next': command})
    by_state = {state: sum(item['state'] == state for item in items) for state in ('stale', 'open', 'carried')}
    extra = ({key: found[key] for key in ('ledgers', 'unread', 'superseded')} if found.get('merged') else {})
    return {'status': 'checked', 'items': items, 'ledger': found['ledger'], 'index': found['index'],
            'revision': found.get('revision'), 'byState': by_state, **extra}


def _model_questions(query, project_arg):
    blocking, estimates = [], []
    for node in sorted(query.nodes.values(), key=lambda n: (n['layer'], n['key'], n['id'])):
        if node['lifecycle'] == 'deprecated':
            continue
        for entry in sorted(open_inferred(node), key=lambda row: row['id']):
            row = {'kind': 'inferred_question', 'nodeId': node['id'], 'key': node['key'], 'layer': node['layer'],
                   'questionId': entry['id'], 'state': 'open', 'blocking': entry['blocking'],
                   'standing': standing(node), 'ownerHuman': entry.get('owner') == 'human',
                   'question': entry['question'][:QUESTION_CHARS], 'guess': entry['guess'],
                   'expectedRevision': node['revision'],
                   'next': _command(['get', node['key']], project_arg)}
            for field in ('path', 'source'):
                if field in entry:
                    row[field] = entry[field]
            (blocking if row['blocking'] else estimates).append(row)
    return blocking, estimates


def _answer_categories(query, questions, project_arg):
    _, estimates = _model_questions(query, project_arg)
    return {'questions': _questions(questions, project_arg),
            'estimates': {'status': 'checked' if estimates else 'off', 'items': estimates},
            'conflicts': {'status': 'checked', 'items': _conflicts(query, project_arg)}}


def _append_model_questions(categories, query, project_arg):
    rows, _ = _model_questions(query, project_arg)
    category = categories['questions']
    category['items'].extend(rows)
    if rows:
        if category['status'] == 'off':
            category['status'] = 'checked'
        category.setdefault('byState', {})['model'] = len(rows)


def _stamp(name, item, query, decider, project_arg, ai_scope='standard'):
    if needs_judgement(name, item):
        mode = approval_mode(query.config, judged_layers(query, name, item))
        item.update(owner=owner(name, item, mode), approvalMode=mode, askWhenUnclear=mode == 'balanced')
    else:
        item['owner'] = owner(name, item)
    if decider == 'ai' and item['owner'] == 'human' and ai_decidable(name, item, ai_scope):
        item.update(owner='ai', aiDecision=True, **decide_how(name, item, project_arg))
    item['itemKey'] = item_key(name, item)
    item['route'] = ROUTE_OF[name]
    template = answer_template(name, item)
    if template is not None:
        item['answerTemplate'] = template
    if answer_via(name, item) == 'relink':
        item['answerVia'] = 'relink'


def answer_rows(query, decider, questions, project_arg=None, ai_scope='standard'):
    """The exact answerable report rows, without Git, observation or history reads."""
    categories = _answer_categories(query, questions, project_arg)
    fold_cited_questions(categories, project_arg)
    _append_model_questions(categories, query, project_arg)
    result = {}
    for name, category in categories.items():
        for item in category['items']:
            _stamp(name, item, query, decider, project_arg, ai_scope)
            result[item['itemKey']] = (name, item)
    return result


def _scan(query, questions, project_arg):
    from ..core.skeleton import read_skeleton, scan_rows
    skeleton = read_skeleton(query.nodes)
    scan = (questions or {}).get('scan') or {}
    if questions is not None and questions.get('status') not in ('none', 'found', 'given'):
        return _not_checked(questions.get('reason') or 'LEDGER_UNREADABLE',
                            questions.get('message') or questions.get('status', 'ledger unreadable'))
    if skeleton is None and not scan:
        return {'status': 'off', 'items': []}
    items = scan_rows(skeleton, query.nodes, scan.get('sourcePaths'),
                      ledger=(questions or {}).get('ledger'), index=(questions or {}).get('index')) if skeleton else []
    items.extend(dict(row) for row in scan.get('rows', []))
    for row in items:
        if not row.get('next'):
            row['next'] = _command(['open-items', '--category', 'scan', '--details'], project_arg)
        elif project_arg and '--project' not in row['next']:
            row['next'] += project_option(project_arg)
    return {'status': 'checked', 'items': items, **({'info': scan['info']} if scan.get('info') else {})}


def _drafts(root, query, history, project_arg):
    category = draft_rows(root, query, history)
    for row in category['items']:
        row['next'] += project_option(project_arg)
    return category


def _unsettled_scan(categories, query, project_arg):
    from ..core.skeleton import read_skeleton
    skeleton = read_skeleton(query.nodes)
    if skeleton is None:
        return
    category = categories['scan']
    for slot, ids in unsettled_slots(query, categories['drafts']).items():
        if slot not in skeleton.plan:
            continue
        plan = skeleton.plan[slot]
        category['items'].append({'kind': 'unsettled_slot', 'slotId': slot, 'nodeId': plan['nodeId'],
                                  'nodeIds': ids, 'count': len(ids),
                                  'next': _command(['open-items', '--category', 'drafts'], project_arg)})
    if category['items'] and category['status'] == 'off':
        category['status'] = 'checked'


def scan_line(item):
    target = item.get('slotId') or item.get('path') or item.get('batchId') or item.get('ledger') or ''
    detail = f" ({item['layer']} {item.get('title', '')})" if item.get('layer') else ''
    return f"{item['kind']} {target}{detail}".strip()


def migration_line(item):
    target = item.get('metric') or item.get('slot') or item.get('key') or item.get('nodeId') or item.get('auditId') or ''
    detail = f" {item['value']} / {item['limit']}" if 'value' in item and 'limit' in item else ''
    return f"{item['kind']} {target}{detail}".strip()


def _migration(root, query, snapshot, history, categories, questions, project_arg, files, *, settings=None, legacy=None):
    from ..core import migration
    from .design_quality import quality_documents
    if settings is None:
        return {'status': 'off', 'items': []}
    from ..core import migration_audit
    quality = quality_documents(snapshot)
    if quality['status'] == 'not_checked':
        return _not_checked('QUALITY_NOT_CHECKED', 'the design quality checks could not inspect this model')
    scan = (questions or {}).get('scan') or {}
    coverage = None
    if files:
        coverage = (scan['sourcePaths'] if 'sourcePaths' in scan and not (questions or {}).get('unread') else
                    {'status': 'not_checked', 'reason': 'LEDGER_UNREADABLE' if questions else 'LEDGER_REQUIRED'})
    metrics = migration.metrics(query, history, settings, report_categories=categories,
                                quality_findings=quality['findings'], coverage=coverage)
    items = migration.threshold_rows(metrics, settings)
    slots = migration.slot_progress(query, settings['legacyRoots'])
    audit = migration_audit.state(root, query, history, settings)
    gate_settings = settings['gate']
    if not audit.get('auditId') and gate_settings['auditSize'] > 0:
        items.append({'kind': 'audit_not_started', 'auditSize': gate_settings['auditSize'],
                      'next': 'inspan audit start --seed <seed> --by <your name>'})
    elif audit.get('auditId'):
        for row in audit.get('unjudged', []):
            items.append({'kind': 'audit_unjudged', 'auditId': audit['auditId'], **row,
                          'next': _command(['audit', 'record', row.get('key') or row['nodeId'], '--verdict',
                                            '<pass|fail>', '--by', '<your name>'], None)})
        if audit.get('fails', 0) > gate_settings['maxAuditFails']:
            items.append({'kind': 'audit_failed', 'auditId': audit['auditId'], 'fails': audit['fails'],
                          'limit': gate_settings['maxAuditFails'], 'failed': audit.get('failed', []),
                          'next': 'inspan open-items --category migration --details'})
        if audit.get('outdated'):
            items.append({'kind': 'audit_outdated', 'auditId': audit['auditId'], 'population': audit['population'],
                          'now': len(migration.scan_origin_ids(query, history)),
                          'next': 'inspan audit start --seed <seed> --by <your name>'})
    for slot, terms in sorted((legacy or {}).items()):
        by_node = {}
        for nid, term in terms:
            by_node.setdefault(nid, []).append(term)
        nodes = [{'nodeId': nid, 'key': query.nodes[nid]['key'], 'terms': values} for nid, values in sorted(by_node.items())]
        items.append({'kind': 'legacy_lag', 'slot': slot, 'progress': slots.get(slot, {}).get('progress', 'unbound'),
                      'nodes': nodes, 'termCount': len(terms),
                      'next': _command(['get', nodes[0]['key']], None)})
    for row in items:
        row['next'] += project_option(project_arg)
    return {'status': 'checked', 'items': items, 'legacyRoots': settings['legacyRoots'], 'metrics': metrics,
            'slots': {state: sum(row['progress'] == state for row in slots.values()) for state in migration.PROGRESS},
            'audit': {key: audit[key] for key in ('auditId', 'size', 'judged', 'fails', 'population', 'previous') if key in audit},
            'estimatesWithinLimits': all(metrics[key]['status'] == 'within'
                                        for key in ('estimateRatio', 'estimateRatioL0L2', 'nonBlockingQuestions')),
            **({'partial': ['fileCoverage']} if not files else {}),
            **({'legacyLag': categories['lag']['status']} if categories['lag']['status'] != 'checked' else {})}


def fold_cited_questions(categories, project_arg):
    """Show a decision once: an open conflict record that cites a ledger question (conflict_record.cited_questions)
    takes that question's row out of `questions` into its own `questions` [{questionId, batchId, state, blocking,
    ledger, relink}] and `relink` (the commands that link the question's batch again once the person decided; a cited
    question that no ledger read holds is listed with `state` None and no command). The row is counted once, in
    `conflicts` (owner `human`); `questions` keeps `inConflicts` [{questionId, batchId, conflictId, key}]. A question cited
    by two entries is folded into the first (conflicts order) and listed by both."""
    questions, conflicts = categories['questions'], categories['conflicts']
    rows = {}
    for item in questions['items']:
        rows.setdefault(item['questionId'], []).append(item)
    folded = {}
    for item in conflicts['items']:
        cited = item.pop('citedQuestions', None)
        if item['state'] != 'open' or not cited:
            continue
        listed = []
        for question_id in cited:
            matched = rows.get(question_id) or []
            if not matched:
                listed.append({'questionId': question_id, 'batchId': None, 'state': None, 'blocking': None,
                               'ledger': None, 'relink': None})
            for row in matched:
                key = (row['batchId'], row['questionId'])
                folded.setdefault(key, {'questionId': row['questionId'], 'batchId': row['batchId'],
                                        'conflictId': item['conflictId'], 'key': item['key']})
                revision = row['revision'] if 'revision' in row else questions.get('revision')
                listed.append({'questionId': row['questionId'], 'batchId': row['batchId'], 'state': row['state'],
                               'blocking': row['blocking'], 'ledger': row['ledger'],
                               'relink': relink_command({**row, 'revision': revision}, project_arg)})
        item['questions'] = listed
        item['relink'] = [entry['relink'] for entry in listed if entry['relink']]
    if folded:
        questions['items'] = [item for item in questions['items'] if (item['batchId'], item['questionId']) not in folded]
        questions['byState'] = {state: sum(item['state'] == state for item in questions['items'])
                                for state in ('stale', 'open', 'carried')}
        questions['inConflicts'] = list(folded.values())


# --- impact reviews ---------------------------------------------------------------------------------------

def _impact(root, history, query, completed, project_arg):
    """(unreviewed items, stale items, {impactCandidates, erasedEvidence, supersededReviews}) over the completed
    ChangeSets. A stale review is superseded, and left out of `stale`, when a newer review of the same Node (of
    another ChangeSet: recorded later) holds (state current, its files not stale) over the same scope: the newest
    judgement of a Node is the live one. A review whose registered files changed (implementationFreshness stale) is
    superseded only by a newer one that tracked the files too (implementationFreshness current): an untracked review
    never saw them. Its records stay in the review history (inspan impact-review show); `supersededReviews` counts
    them."""
    reader = ReviewStatus(root, history, query)
    unreviewed, stale = [], []
    candidates = erased = 0
    live = {}  # nodeId -> the order (recordedAt, id) of its newest review that holds
    tracked = {}  # nodeId -> the same, of its newest review that holds and tracked the registered files
    orders = {}  # id(stale row) -> the order of its latest record
    for entry in completed:
        change_id = entry['changeSetId']
        if not entry['record'].get('impacts'):
            continue  # no recorded candidate: nothing to review (a rollback records none)
        try:
            status = reader.status(change_id)
        except (StoreBusyError, RecoveryRequiredError):
            raise
        except (ValueError, OSError) as exc:  # this ChangeSet's journal or review history cannot be read
            stale.append({'changeSetId': change_id, 'occurredAt': entry['occurredAt'], 'nodeId': None, 'key': None,
                          'state': 'unreadable', 'error': _error(exc),
                          'next': _command(['impact-review', 'show', change_id], project_arg)})
            continue
        for item in status['items']:
            candidates += 1
            state, freshness = item['state'], item['implementationFreshness']
            if state == 'erased_evidence':
                erased += 1
                continue
            latest = item['latestRecord']
            if state == 'current' and freshness != 'stale':
                if latest:
                    order = time_order(latest['recordedAt'], latest['id'])
                    live[item['nodeId']] = max(order, live.get(item['nodeId'], order))
                    if freshness == 'current':
                        tracked[item['nodeId']] = max(order, tracked.get(item['nodeId'], order))
                continue
            node = query.nodes.get(item['nodeId'])
            args = ['impact-review', 'prepare', change_id, item['nodeId']]
            if freshness != 'untracked':
                args.append('--track-artifacts')  # the latest review bound the registered files: so does the next
            # The first review's file, or one named after the review it replaces: prepare never overwrites a file.
            out = f'review-{change_id}-{item["nodeId"]}' + (f'-after-{latest["id"]}' if latest else '') + '.json'
            row = {'changeSetId': change_id, 'occurredAt': entry['occurredAt'], 'nodeId': item['nodeId'],
                   'key': node['key'] if node else None, 'nodeExists': item['nodeExists'], 'state': state,
                   'staleReasons': item['staleReasons'], 'implementationFreshness': freshness,
                   'implementationStaleReasons': item['implementationStaleReasons'],
                   'disposition': item['disposition'], 'latestRecordId': latest['id'] if latest else None,
                   'next': _command([*args, '--out', out], project_arg),
                   'record': _command(['impact-review', 'record', '--change-set', change_id, '--node', item['nodeId'],
                                       *RECORD_FLAGS, *args[4:]], project_arg)}
            if latest and state != 'unreviewed':
                orders[id(row)] = time_order(latest['recordedAt'], latest['id'])
            (unreviewed if state == 'unreviewed' else stale).append(row)
    def superseded(row):
        newer = (tracked if row.get('implementationFreshness') == 'stale' else live).get(row['nodeId'])
        return id(row) in orders and newer is not None and orders[id(row)] < newer

    kept = [row for row in stale if not superseded(row)]
    return unreviewed, kept, {'impactCandidates': candidates, 'erasedEvidence': erased,
                              'supersededReviews': len(stale) - len(kept)}


# --- registered files ---------------------------------------------------------------------------------------

def acknowledgement_words(config, decider='person'):
    """What a record of a design-only file names: --reason '<what you inspected>', --impact-review <IR> in loop
    mode (artifact_observation.loop_mode), where a stated reason is refused, or under the AI decider (`decider` ai,
    ai_decisions.effective_decider) an AI decision: --ai ai:<name> --reason … --evidence … (AI_DECISION_WORDS)."""
    if decider == 'ai':
        return list(AI_DECISION_WORDS)
    return ['--impact-review', IMPACT_REVIEW_PLACEHOLDER] if loop_mode(config) else ['--reason', REASON_PLACEHOLDER]


def _observe(aid, state, design_only, words=('--reason', REASON_PLACEHOLDER)):
    """The arguments that resolve a file whose observation is `state`: a new observation or, for a missing or
    unreadable file, the history. A file whose bytes are unchanged under a changed design context
    (artifact_observation.unedited_design_change) needs a reason (or an impact review) for its record: `words`
    (acknowledgement_words)."""
    if state not in OBSERVE_STATES:
        return ['artifact-observation', 'show', aid]
    return ['artifact-observation', 'record', aid, *(list(words) if design_only else [])]


def _code(root, query, observations, project_arg, decider='person'):
    """(items, batch commands, {artifactId: next command}) for the registered files whose latest observation is
    not current. A design-only file (unedited bytes, changed design context) is recorded with --reason on its own
    line and in its own batch, apart from the files a plain record resolves. A generated document is left out: only
    render --doc records it (the `docs` category)."""
    generated = {artifact['id'] for artifact in generated_artifacts(query)}
    if observations is None:
        observations = []
        for artifact in sorted(query.artifacts.values(), key=lambda a: (a['path'], a['id'])):
            if artifact['id'] in generated:
                continue
            try:
                records = observation_records(root, artifact['id'])
                state = observation_status(root, query, artifact['id'], records[-1] if records else None)
                observations.append({'artifactId': artifact['id'], 'path': artifact['path'], 'state': state['state'],
                                     'staleReasons': state['staleReasons']})
            except ArtifactObservationError as exc:
                observations.append({'artifactId': artifact['id'], 'path': artifact['path'],
                                     'state': 'unreadable_history', 'staleReasons': [exc.code]})
    items, observe, plain, design = [], {}, [], []
    words = acknowledgement_words(query.config, decider)
    for row in sorted(observations, key=lambda r: (r['path'], r['artifactId'])):
        aid = row['artifactId']
        if aid in generated:
            continue
        design_only = row['state'] == 'changed' and unedited_design_change(row['staleReasons'])
        observe[aid] = _command(_observe(aid, row['state'], design_only, words), project_arg)
        if row['state'] == 'current':
            continue
        items.append({'artifactId': aid, 'path': row['path'], 'state': row['state'],
                      'staleReasons': list(row['staleReasons']), 'next': observe[aid]})
        if row['state'] in OBSERVE_STATES:
            (design if design_only else plain).append(aid)
    batch = []
    if plain:
        # --state would also select the design-only files: then the others are named.
        select = plain if design else ['--state', 'unobserved', '--state', 'changed']
        batch = [_command(['artifact-observation', 'record', *select], project_arg)]
    if design:
        batch += [_command(['artifact-observation', 'record', *design, *words], project_arg)]
    return items, batch, observe


# --- generated documents --------------------------------------------------------------------------------------

def _docs(root, snapshot, query, decider, project_arg):
    """The `docs` category: every generated document whose state (generated_docs.doc_state) is not `current`, by
    path. `off` while no Artifact carries the marker."""
    found = generated_artifacts(query)
    if not found:
        return {'status': 'off', 'items': []}
    checked = check_snapshot(snapshot)
    words = edit_words(query.config, decider == 'ai')
    items = []
    for artifact in found:
        state = doc_state(root, snapshot, checked, query, artifact)
        if state['state'] == 'current':
            continue
        view = query.views.get(state['viewId']) if state['viewId'] else None
        node_ids = list(dict.fromkeys(nid for section in (view or {}).get('sections', ())
                                      for nid in section['nodeIds']))
        path = artifact['path']
        item = {'path': path, 'artifactId': artifact['id'], 'viewId': state['viewId'], 'nodeIds': node_ids,
                'state': state['state'], **({'reason': state['reason']} if state.get('reason') else {})}
        if state['state'] in ('invalid', 'orphan'):
            item['next'] = _command(['artifact', artifact['id']], project_arg)
        elif state['state'] == 'edited':
            item.update(sha256=state['sha256'], diff=shlex.join(['git', 'diff', '--', path]),
                        next=_command(['render', '--doc', path, *words], project_arg))
        else:
            item['next'] = _command(['render', '--doc', path], project_arg)
        items.append(item)
    return {'status': 'checked', 'items': items, 'documents': len(found)}


def docs_line(item):
    """What resolves a `docs` item, for finish and fix: an edited document's hand edit goes to the Nodes first."""
    if item['state'] == 'edited':
        return (f"read the hand edit ({item['diff']}), carry what it decides into the Nodes by Proposal, then "
                f"{item['next']}")
    if item['state'] in ('invalid', 'orphan'):
        return f"fix the Artifact or its View by Proposal ({item.get('reason') or item['state']}): {item['next']}"
    return item['next']


# --- design lag -----------------------------------------------------------------------------------------------

# A reason of design_lag.vanished `off` that means there is no signal to give (no Git worktree or no registered
# folder); any other (a Git read that failed) leaves the category not checked.
LAG_OFF = ('NOT_GIT_WORKTREE', 'GIT_UNAVAILABLE', 'NO_REGISTERED_FOLDERS')
LAG_RESOLVE = 'revise {key} by Proposal, or add content.x-notInCode [{{term, why}}] by Proposal'


def lag_names(item):
    """The terms of a lag item (design_lag.vanished), sorted."""
    return sorted(term['term'] for term in item['terms'])


def lag_line(item):
    """What resolves a lag item, for finish and fix (LAG_RESOLVE)."""
    return LAG_RESOLVE.format(key=item.get('key') or item['nodeId'])


def _lag(root, query, history, project_arg, settings=None):
    """The `lag` category: design_lag.vanished of every live Node, one item per Node by key. `off` without Git or a
    registered folder; `not_checked` when a Git read failed, timed out (`partial`: some Nodes were not checked, so a
    gate cannot pass on it) or the clone is shallow."""
    found = vanished(root, query, history=history)
    malformed = [{'nodeId': row['nodeId'], 'key': row['key'], 'index': row['index'], 'problem': row['problem']}
                 for row in found['malformed']]
    extra = {'malformed': malformed} if malformed else {}
    if found['status'] == 'partial':
        return {**_not_checked('GIT_TIMEOUT', 'a Git read of design lag timed out, so not every Node was checked'),
                **extra}
    if found['status'] == 'off':
        if found.get('reason') in LAG_OFF:
            return {'status': 'off', 'reason': found['reason'], 'items': [], **extra}
        if found.get('reason') == 'GIT_SHALLOW':
            return {**_not_checked('GIT_SHALLOW', 'the clone is shallow and lacks the commit before a ChangeSet: '
                                                  'fetch the whole history (fetch-depth: 0 in CI)'), **extra}
        return {**_not_checked(found.get('reason') or 'GIT_READ_FAILED', 'design lag needs Git reads of the anchor '
                                                                         'commits, and one failed'), **extra}
    from ..core.migration import split_lag
    ordinary, legacy = split_lag(found['items'], query, settings)
    items = [{'nodeId': row['nodeId'], 'key': row['key'], 'layer': query.nodes[row['nodeId']]['layer'],
              'terms': row['terms'], 'next': _command(['get', row['key'] or row['nodeId']], project_arg)}
             for row in ordinary]
    advisory = [row for row in items if standing(query.nodes[row['nodeId']]) == 'estimate']
    items = [row for row in items if standing(query.nodes[row['nodeId']]) != 'estimate']
    return {'status': 'checked', 'items': items, 'anchors': len(found['anchors']), '_legacy': legacy,
            **({'advisory': advisory} if advisory else {}), **extra}


# --- implementation checks ----------------------------------------------------------------------------------

def _implementation(root, query, history, committed, reverted, base, changed_files, since, project_arg, observe,
                    listing=None, recorded=None):
    """`observe` is _code's {artifactId: next command}: a stale observation is resolved as the code item is.
    `listing` is the `managed_files` of a managed project, read once by the caller; `recorded` its `runs_from`."""
    try:
        scope = changed_scope(root, query, base, changed_files, listing)
    except GitError as exc:
        if base is not None:
            raise  # a base the caller named must resolve, as for implementation-check
        return _not_checked(exc.code, str(exc))
    if since is not None:
        position = next(i for i, entry in enumerate(committed) if entry['changeSetId'] == since)
        window = [entry for entry in committed[:position] if entry['changeSetId'] not in reverted]
    else:
        window = [entry for entry in committed if entry['changeSetId'] not in reverted]
    runs = {}
    for run in (recorded or runs_from(root, query))['items']:  # newest first; each ChangeSet keeps that order
        runs.setdefault(run['record']['request'].get('changeSetId'), []).append(run)
    origin = scope['origin']
    if changed_files is not None:
        tail = [arg for path in sorted({*scope['files'], *scope['ignored']}) for arg in ('--changed-file', path)]
    else:
        tail = ['--base', origin['base']] if base is not None else []
    files, changes, checked, anchor = {}, [], 0, None
    for entry in window:
        change_id = entry['changeSetId']
        report = check_change(scope, query, change_id, entry['record'], runs.get(change_id, []), root=root,
                              history=history)
        checked += 1
        own, of_files = {}, 0
        for item in report['items']:
            # Under implementation.findings: warn (lite) an error rule reports as a warning: still owed work.
            if item['severity'] != 'error' and item.get('ruleSeverity') != 'error':
                continue
            if item['kind'] in CHANGED_FILE_ERRORS:
                files.setdefault((item['path'], item['kind']), (change_id, item))  # the newest check it fails
                of_files += 1
            else:
                own[item['kind']] = own.get(item['kind'], 0) + 1
        if not own:
            if since is None and report['nodes']:
                anchor = change_id
                break
            continue
        changes.append({'changeSetId': change_id, 'occurredAt': entry['occurredAt'],
                        'errors': report['summary']['errors'], 'warnings': report['summary']['warnings'],
                        'errorKinds': dict(sorted(own.items())), 'changedFileErrors': of_files,
                        'changedNodes': len(report['nodes']),
                        'next': _command(['implementation-check', change_id, *tail], project_arg)})
    items = []
    for (path, kind), (change_id, item) in sorted(files.items()):
        stale = kind == 'stale_observation'
        items.append({'path': path, 'kind': kind, 'artifactId': item.get('artifactId'), 'state': item.get('state'),
                      'role': item.get('role'), 'staleReasons': list(item.get('staleReasons', [])),
                      'changeSetId': change_id,
                      'next': (observe.get(item['artifactId']) if stale else None)
                      or _command(['implementation-check', change_id, *tail], project_arg)})
    return {'status': 'checked', 'items': items + changes,
            'scope': {'source': origin['source'], 'base': origin['base'], 'changedFiles': len(scope['files']),
                      'ignoredFiles': len(scope['ignored'])},
            'window': {'since': since, 'anchor': anchor, 'checked': checked}}


# --- coverage of a managed project ----------------------------------------------------------------------------

def _coverage(root, query, completed, managed, listing, project_arg, cwd=None):
    """The `coverage` category of a managed project: state only, whatever the ChangeSet window, Git or HEAD.

    Files first, by path (`listing['unregistered']`, and `listing['unbound']`: registered code without a binding),
    then the Nodes of `managed.lifecycles` in an implementation layer by layer and key, each with the rule it
    fails (COVERAGE_RULES: confirmed bindings only, `implements` or `follows` for its code; a consumer or a file
    with a `condition` never counts). An unregistered file's `next` is a binding draft (`basis: authored`), of the
    ChangeSet the edit hook names too (`implementation_check.draft_change`): the newest completed ChangeSet that
    changed a Node still live in an implementation layer, and every unregistered file shares the command; without
    such a ChangeSet a drift draft, which registers the files and binds none (`basis: inferred`). While another
    completed ChangeSet still owes code (one that is not the newest, or two or more) nothing says which one a
    file was written for: no ChangeSet is picked, `owing` ({total, newest: the newest ChangeSet above, changeSets:
    the first OWING_SHOWN as {changeSetId, nodes: [{nodeId, key, title}]}}, newest first) lists them, and each
    file's `next` is the command form that names the file (`--file`), writes a draft named after it and leaves
    the ChangeSet to the reader (CHANGE_PLACEHOLDER: refused until it is replaced). An unbound file's `next` reads
    the Artifact, which a Proposal then binds (no draft binds a registered file). A Node's `next` checks the newest
    completed ChangeSet that changed it (`changeSetId`; one draft for the Nodes of a ChangeSet), or reads the Node
    when no completed ChangeSet changed it (`changeSetId` None). Every other draft is the one file of its ChangeSet
    and round (`implementation_check.binding_draft_arg`). `scope.emptyRoots` names the `managed.roots` that match
    no file (`managed_files`): nothing under one is checked. `worktree` ({root, note}) is there only when files are
    unregistered and the application is in a linked Git worktree (`implementation_check.linked_worktree`), whose
    copy of the model lacks what other checkouts have not committed. No completed ChangeSet changed an
    implementation-layer Node: `note` names the likely cause, a design change that is not committed or merged
    into this checkout (`no_design_here`). One did: the commands above pick a ChangeSet of this copy, which need
    not be the one the code was written for, and `note` says when to link here at all (`design_copy_here`)."""
    settings = query.config.get('implementation', {})
    layers = list(settings.get('layers', DEFAULT_LAYERS))
    warn = settings.get('findings', DEFAULT_FINDINGS) == 'warn'

    round_ = []  # committed_count, read once: every draft of one report names the same round

    def committed():
        if not round_:
            round_.append(committed_count(root))
        return round_[0]

    def draft(change_id=None):
        return binding_draft_arg(root, change_id, project_arg, cwd, committed=committed())

    def bind(change_id):  # the command that drafts the registrations and bindings of one ChangeSet
        return _command(['implementation-check', change_id, '--suggest-out', draft(change_id)], project_arg)

    def item(kind, **extra):
        severity = RULES[kind][0]
        return {'kind': kind, 'severity': 'warning' if warn and severity == 'error' else severity,
                'ruleSeverity': severity, **extra}

    records = [entry['record'] for entry in completed]  # newest first
    latest = latest_implementation_change(root, None, query, records)
    coverage = node_coverage(query, layers, managed['lifecycles'], confirmed_only=True, built_only=True)
    debts = code_debts(query, managed, records, coverage)
    chosen, owing = draft_change(debts, latest)
    register = bind(chosen) if chosen else _command(['drift', '--suggest-out', draft()], project_arg)

    def register_file(path):  # no ChangeSet is picked: the command form of this one file, the ChangeSet left open
        return _command(['implementation-check', CHANGE_PLACEHOLDER, '--suggest-out',
                         binding_draft_arg(root, None, project_arg, cwd, path, committed()), '--file', path], project_arg)
    items = [item('unmanaged_file', path=found['path'], role=found['role'],
                  next=register_file(found['path']) if owing else register)
             for found in listing['unregistered']]
    items += [item('unbound_file', **found, next=_command(['artifact', found['artifactId']], project_arg))
              for found in listing['unbound']]
    items.sort(key=lambda row: row['path'])
    # nodeId -> the newest completed ChangeSet that changed it, of every Node that owes code (`code_debts`)
    changed = {node['nodeId']: node['changeSetId'] for node in debts['nodes']}
    nodes = sorted((query.nodes[node_id] for node_id, found in coverage.items() if found['expects']['implements']),
                   key=lambda node: (node['layer'], node['key'], node['id']))
    owed = []
    for node in nodes:
        found = coverage[node['id']]
        fails = {'node_without_code': not found['code'], 'spec_without_test_code': 'verifies' in found['missing']}
        owed += [item(kind, nodeId=node['id'], key=node['key'], layer=node['layer'], lifecycle=node['lifecycle'],
                      suggestedOnly=found['suggestedOnly'][part], changeSetId=changed.get(node['id']))
                 for kind, part in COVERAGE_RULES if fails[kind]]
    for row in owed:
        row['next'] = bind(row['changeSetId']) if row['changeSetId'] else _command(['get', row['nodeId']], project_arg)
    advisory = [row for row in owed if standing(query.nodes[row['nodeId']]) == 'estimate']
    items += [row for row in owed if standing(query.nodes[row['nodeId']]) != 'estimate']
    # Unregistered code in a linked Git worktree: the likely cause when this copy holds no design change to draft
    # it for, else when the ChangeSet the commands pick can be trusted to be the one the code was written for.
    worktree = linked_worktree(root) if listing['unregistered'] else None
    note = worktree and (no_design_here(worktree) if latest is None else
                         design_copy_here(worktree, project_option(project_arg)))
    return {'status': 'checked', 'items': items, **({'advisory': advisory} if advisory else {}),
            **({'worktree': {'root': str(worktree), 'note': note}} if worktree else {}),
            **({'owing': {'total': len(owing), 'newest': latest,
                          'changeSets': [{'changeSetId': entry['changeSetId'],
                                          'nodes': [{key: node[key] for key in ('nodeId', 'key', 'title')}
                                                    for node in entry['nodes']]}
                                         for entry in owing[:OWING_SHOWN]]}} if owing else {}),
            'scope': {'source': listing['source'], 'roots': managed['roots'], 'emptyRoots': listing['emptyRoots'],
                      'lifecycles': managed['lifecycles'], 'layers': layers, 'files': listing['files'],
                      'nodes': len(nodes)}}


# --- test runs that did not pass ------------------------------------------------------------------------------

def _tests(root, query, runs, project_arg):
    """The `tests` category: every live Node whose latest recorded run did not pass (node_test_states), regressions
    first, then by layer, key and Node ID. `off` while no test-run record exists, readable or not."""
    if not runs['items'] and not runs['issues']:
        return {'status': 'off', 'items': []}
    items = []
    for state in node_test_states(root, query, runs):
        if state['outcome'] == 'passed':
            continue
        node = query.nodes[state['nodeId']]
        items.append({'nodeId': node['id'], 'key': node['key'], 'layer': node['layer'], 'runId': state['runId'],
                      'outcome': state['outcome'], 'regression': state['regression'],
                      **{key: state[key] for key in ('lastPassedRunId', 'failures') if key in state},
                      'next': _command(['context', node['key']], project_arg)})
    items.sort(key=lambda item: (not item['regression'], item['layer'], item['key'], item['nodeId']))
    return {'status': 'checked', 'items': items,
            **({'issues': [dict(issue) for issue in runs['issues']]} if runs['issues'] else {})}


# --- rule Nodes nothing guards ---------------------------------------------------------------------------------

# The layers whose rule-typed Nodes (approval.RULE_TYPES) owe a check or test code. The catalog's L0 types (principle,
# goal, vision, concept) are not rule types, so an L0 Node is listed only when it is typed as a rule.
UNGUARDED_LAYERS = ('L0', 'L1')


def _unguarded(query, project_arg):
    """The `unguarded` category: live L0 and L1 Nodes of a rule type (approval.RULE_TYPES) that are not deprecated and have
    neither a `content.checks` entry nor a confirmed `verifies` binding on an Artifact without a `condition`, by key.
    `off` while there is none."""
    verified = {b['nodeId'] for artifact in query.artifacts.values() if 'condition' not in artifact
                for b in artifact['bindings'] if b['relation'] == 'verifies' and b.get('status') == 'confirmed'}
    items, advisory = [], []
    for node in sorted(query.nodes.values(), key=lambda n: (n['layer'], n['key'], n['id'])):
        if (node['layer'] not in UNGUARDED_LAYERS or node['type'] not in RULE_TYPES or node['lifecycle'] == 'deprecated'
                or node['id'] in verified):
            continue
        checks = (node.get('content') or {}).get('checks')
        if isinstance(checks, list) and checks:
            continue
        if standing(node) == 'estimate':
            advisory.append(node['key'])
            continue
        items.append({'kind': 'unguarded_rule', 'nodeId': node['id'], 'key': node['key'], 'layer': node['layer'],
                      'type': node['type'], 'next': _command(['get', node['key']], project_arg)})
    return {'status': 'checked' if items or advisory else 'off', 'items': items,
            **({'advisory': advisory} if advisory else {})}


# --- conflict records -----------------------------------------------------------------------------------------

READING_CHARS = 200  # characters of a reading's text an item carries


# --- rule checks ----------------------------------------------------------------------------------------------

def _rules(root, query, project_arg):
    """The `rules` category: the rule check hits (content.checks, code/rule_check) of the registered files that no
    confirmed deviates binding makes known, as drift reads them (one item per rule check and file). `off` while no
    Node declares checks."""
    if not has_checks(query):
        return {'status': 'off', 'items': []}
    report = run_checks(root, query)
    items = [{**{key: item[key] for key in ('nodeId', 'key', 'checkId', 'checkMessage', 'checkSeverity', 'path',
                                            'artifactId', 'hitCount', 'judgement')},
              'kind': 'rule_hit', 'severity': item['severity'], 'lines': [hit['line'] for hit in item['hits']],
              **{key: item[key] for key in ('deviation', 'contradicts', 'standing', 'advisory') if key in item},
              'next': rule_next(item, project_arg)} for item in report['items']]
    advisory = [item for item in items if item.get('advisory') or standing(query.nodes[item['nodeId']]) == 'estimate']
    items = [item for item in items if item not in advisory]
    return {'status': 'checked', 'items': items, **({'advisory': advisory} if advisory else {}),
            'scope': {key: report['scope'][key] for key in ('rules', 'checks', 'files', 'cache')},
            'summary': report['summary'], 'checkIssues': report['checkIssues'],
            **({'next': [_command(['rules', '--check', '--suggest-out', RULES_DRAFT], project_arg)]} if items else {})}


def resolve_template(record):
    """The update_node changes that resolve one open entry, as text with <placeholders> (conflict_record.PLACEHOLDERS),
    each unquoted, so the text is no JSON until every one is replaced by a JSON value (a text in quotes): the entry's
    status and resolution, and the disputed path set to the decided value (drop that change when the content already
    holds it)."""
    at = f"/content/{FIELD}/{record['index']}"
    decision, where, reading, value = (PLACEHOLDERS[key] for key in ('decision', 'where', 'reading', 'value'))
    changes = [f'{{"op": "replace", "path": "{at}/status", "value": "resolved"}}',
               f'{{"op": "add", "path": "{at}/resolution", "value": {{"text": {decision}, '
               f'"sources": [{where}], "reading": {reading}}}}}']
    if record['path']:
        changes.append(f'{{"op": "replace", "path": {json.dumps(record["path"])}, "value": {value}}}')
    return '[' + ', '.join(changes) + ']'


def _conflicts(query, project_arg):
    """Open and malformed conflict records (content.x-conflicts) of live, not deprecated Nodes, by layer, key and
    conflict ID (a malformed entry without an ID by its place)."""
    items = []
    nodes = query.nodes
    for node in sorted(nodes.values(), key=lambda n: (n['layer'], n['key'], n['id'])):
        if node['lifecycle'] == 'deprecated':
            continue
        records = [r for r in read_conflicts(node) if r['state'] in ('open', 'malformed')]
        for record in sorted(records, key=lambda r: (r['id'] is None, r['id'] or '', r['index'] or 0)):
            item = {'nodeId': node['id'], 'key': node['key'], 'layer': node['layer'], 'conflictId': record['id'],
                    'index': record['index'], 'state': record['state'], 'topic': record['topic'], 'path': record['path'],
                    'expectedRevision': node['revision']}
            if record['state'] == 'malformed':
                item.update(problem=record['problem'], next=_command(['content-schemas', '--node', node['key']], project_arg))
            else:
                item.update(readings=[{'text': r['text'] if len(r['text']) <= READING_CHARS else r['text'][:READING_CHARS - 1] + '…',
                                       'sources': r['sources'], 'inContent': bool(r.get('inContent'))}
                                      for r in record['readings']],
                            involved=[{'nodeId': other, 'key': nodes[other]['key']}
                                      for other in record['nodeIds'] if other in nodes],
                            next=_command(['get', node['key']], project_arg), resolve=resolve_template(record),
                            citedQuestions=cited_questions(record))
            items.append(item)
    return items


# --- deferred review -------------------------------------------------------------------------------------------

def _deferred(root, history, project_arg):
    """The open deferred ChangeSets (change_review.deferred_queue), or `off` when deferred review is off and none is
    open."""
    from ..core.change_review import deferred_queue
    queue = deferred_queue(root, history)
    if not queue['enabled'] and not queue['items']:
        return {'status': 'off', 'items': []}
    items = [{'changeSetId': item['changeSetId'], 'appliedAt': item['appliedAt'], 'summary': item['summary'],
              'reasons': list(dict.fromkeys(rule['message'] for rule in item['requiredBy'])),
              'operationCount': item['operationCount'], 'impactCount': item['impactCount'],
              'rollback': item['rollback'],
              'next': _command(['change-review', 'show', item['changeSetId']], project_arg)}
             for item in queue['items']]
    return {'status': 'checked', 'items': items, 'open': queue['open'], 'maxOpen': queue['maxOpen']}


# --- prepared requests nobody applied ------------------------------------------------------------------------

def _pending(root, snapshot, project_arg, cwd=None):
    """The prepared requests under <app>/design that nobody applied (prepared_requests.waiting_requests), each with
    the command that applies it: the person's `apply --approve` when it waits for approval, `apply --approval` when an
    approval of it is there, the plain `apply` when it needs none. `off` when there is none."""
    from ..core.prepared_requests import decision_path, waiting_requests
    try:
        found = waiting_requests(root, snapshot)
    except (OSError, ValueError) as exc:
        return _not_checked('PREPARED_UNREADABLE', f'the prepared requests could not be read: {exc}')
    if not found:
        return {'status': 'off', 'items': []}
    items = []
    for entry in found:
        prepared = _app_path(root, entry['path'], project_arg, cwd)
        approval = _app_path(root, decision_path(entry['path']), project_arg, cwd)
        state = entry['state']
        if state == 'stale':  # prepared again from its Proposal (its revisions brought up to date first)
            proposal = (_app_path(root, entry['proposal'], project_arg, cwd) if entry.get('proposal') is not None
                        else STALE_PROPOSAL_PLACEHOLDER)
            argv = ['change', proposal, '--replace']
        elif state == 'superseded':  # its values are in the model: the history of what it would have changed
            argv = _superseded_argv(entry['path'])
        else:
            argv = (['apply', prepared] if state == 'not_applied' else
                    ['apply', prepared, '--approval', approval] if state == 'approved' else
                    ['apply', prepared, '--approve', '--approval', approval])
        item = {'path': entry['path'].relative_to(root.parent).as_posix(), 'changeSetId': entry['changeSetId'],
                'hash8': entry['requestHash'][:8], 'summary': entry['summary'], 'preparedAt': entry['preparedAt'],
                'state': state, 'aiDecidable': entry['aiDecidable'], 'prepared': prepared, 'approval': approval,
                'next': _command(argv, project_arg)}
        if entry.get('importantChanges'):
            item['importantChanges'] = entry['importantChanges']
        if state == 'stale':
            item['staleReason'] = entry['staleReason']
        if state == 'approval_required' and entry.get('importantChanges') and not entry['aiDecidable']:
            # The person decides a value marked important: asked in the conversation, recorded only on their yes.
            from ..core.prepared_requests import person_approve_argv
            tail = ['--project', str(project_arg)] if project_arg is not None else []
            item['personArgv'] = person_approve_argv(prepared, approval)
            item['applyArgv'] = ['inspan', 'apply', prepared, '--approval', approval, *tail]
        items.append(item)
    return {'status': 'checked', 'items': items}


STALE_PROPOSAL_PLACEHOLDER = '<proposal>'  # a stale request with no Proposal file next to it: the caller names it


def _superseded_argv(path):
    """`log --entity E --target ID` of the first operation of a superseded request (the ChangeSets that wrote what it
    would have written), else `log`."""
    try:
        operation = json.loads(Path(path).read_bytes())['changeSet']['operations'][0]
        return ['log', '--entity', str(operation['entity']), '--target', str(operation['targetId'])]
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return ['log']


def _app_path(root, path, project_arg, cwd=None):
    """A file under the application folder as a printed command names it: relative to the application folder, or
    below the application `--project` named, or absolute when the command runs in another folder (`cwd`)."""
    relative = Path(path).relative_to(root.parent)
    if project_arg is not None:
        app = Path(project_arg)
        return str((app.parent if app.name == root.name else app) / relative)
    if cwd is not None and Path(cwd).resolve() != root.parent.resolve():
        return str(path)
    return relative.as_posix()


# --- model files edited outside Core -----------------------------------------------------------------------------

def _edits(root, project_arg):
    """The model files edited or deleted outside Core after their last journaled write (model_repair.outside_edits):
    a hand edit of model JSON that no ChangeSet carries. The person restores an edited one (inspan repair PATH) or keeps
    it through Core (inspan repair --draft-out FILE PATH, then apply); both are repairs a human approves. A deleted one
    the person puts back (inspan diff shows its bytes) and removes through Core if they mean to."""
    from ..core.model_repair import outside_edits  # late: model_repair reads validate, which this module needs not
    from ..core.model_store import transaction_index
    try:
        found = outside_edits(read_snapshot(root), transaction_index(root, write=False))
    except (StoreError, OSError, ValueError) as exc:
        return _not_checked('STORE_ERROR', f'the journal index could not be read: {exc}')
    if not found:
        return {'status': 'off', 'items': []}  # nothing edited: left out of the text, count 0, as `deferred` is
    return {'status': 'checked',
            'items': [{**item, 'next': _command(_deleted_argv(item), project_arg) if item['state'] == 'deleted' else
                       _command(['repair', item['path']], project_arg)} for item in found]}


def _deleted_argv(item):
    """`diff <chg> --entity E --target ID` (the journaled bytes of a file deleted outside Core), else its `log`."""
    if item.get('changeSetId'):
        return ['diff', item['changeSetId'], '--entity', item['entity'], '--target', item['targetId']]
    return ['log', '--entity', item['entity'], '--target', item['targetId']]


# --- values marked important, kept and waiting for the person ----------------------------------------------------

def _important(root, snapshot, history, project_arg):
    """The values marked important that a session or an AI kept instead of changing them and that wait for the
    person's decision (important_kept.waiting_values): one item per value, owner `human` under every decider, with
    the choice, the person's keep line (`next`, `keepArgv`) and their yes to the change (`personArgv` and `applyArgv`
    while its prepared file is there, else `changeHow`). `off` with none."""
    from ..core.important_kept import kept_records, person_line, waiting_values
    try:
        found = waiting_values(kept_records(root, snapshot, history, project_arg))
    except (StoreBusyError, RecoveryRequiredError):
        raise
    except (ValueError, OSError) as exc:  # a record that cannot be read
        return _not_checked('IMPORTANT_KEPT_UNREADABLE', f'the important-kept records could not be read: {exc}')
    if not found:
        return {'status': 'off', 'items': []}
    return {'status': 'checked', 'items': [{**row, 'kind': 'kept', 'next': person_line(row['keepArgv'])}
                                           for row in found]}


# --- AI decisions ---------------------------------------------------------------------------------------------

def _decisions(root, snapshot, decider, project_arg):
    """The AI decisions of `inspan decisions` after the latest acknowledgement (owner `human`: a notification the
    person reads, overrides or acknowledges). `off` under the person decider with none unacknowledged."""
    from ..core.ai_decisions import feed_from, journaled_config, notification_priority, report_line, unacknowledged
    try:
        items, ack, _ = feed_from(root, snapshot)
    except (StoreBusyError, RecoveryRequiredError):
        raise
    except (ValueError, OSError) as exc:  # a review, change-review or acknowledgement record that cannot be read
        return _not_checked('HISTORY_UNAVAILABLE', f'the decision records could not be read: {exc}')
    left = unacknowledged(items, ack)
    if decider != 'ai' and not left:
        return {'status': 'off', 'items': []}
    rows = []
    for item in left:
        row = {'decisionId': item['decisionId'], 'kind': item['kind'], 'decidedBy': item['decidedBy'],
               'decidedAt': item['decidedAt'], 'state': item['state'],
               'notificationPriority': notification_priority(item),
               'details': _command(['decisions', '--format', 'text'], project_arg)}
        if row['notificationPriority'] == 'attention':
            # Routine records keep their existing small projection; the complete feed remains available on demand.
            # Risky decisions carry enough detail to understand the change without opening the full audit history.
            for key in ('decision', 'reason', 'evidence', 'subject', 'counts', 'scope', 'approvedVia', 'irreversible',
                        'importantChanges', 'designKept'):
                if key in item:
                    row[key] = item[key]
        for key in ('changeSetId', 'nodeId'):
            if key in item['subject']:
                row[key] = item['subject'][key]
        if item.get('important'):
            row['important'] = True  # the approved change changed a value marked important
        row['overrideArgv'] = item['overrideArgv']
        row['next'] = _command(['decisions', 'ack', '--through', item['decisionId'], '--by', '<your name>'], project_arg)
        rows.append(row)
    return {'status': 'checked', 'items': rows, 'acknowledgedThrough': ack['through'] if ack else None,
            'details': _command(['open-items', '--category', 'decisions', '--details'], project_arg),
            'reportLine': report_line(left, journaled_config(root, snapshot))}


def ai_decidable(category, item, ai_scope='standard'):
    """Whether an item a person decides under the person decider is the AI's to decide under the ai decider: an open
    conflict, an open or carried question, a deferred ChangeSet, a strict judgement (an impact candidate to review, a
    suggested Edge). Never a hand edit (`edits`) or a decision notification (`decisions`)."""
    if item.get('kind') == 'inferred_question':
        return ai_scope == 'all' or not item.get('ownerHuman', False)
    if category in ('migration', 'edits') and ai_scope == 'all':
        return True
    if category == 'drafts':
        return True
    if category == 'conflicts':
        return item['state'] == 'open'
    if category == 'questions':
        return item['state'] in ('open', 'carried')
    if category == 'deferred':
        return True
    if category == 'pending':  # a request waiting for approval that an AI decision may approve
        return item['state'] == 'approval_required' and item.get('aiDecidable') is True
    if category == 'docs':  # a hand edit of a generated document: carried into the Nodes or overwritten, with a reason
        return item['state'] == 'edited'
    return needs_judgement(category, item)


def decide_how(category, item, project_arg):
    """{decideArgv} or {decideVia} of an item the AI decides (ai_decidable)."""
    tail = ['--project', project_arg] if project_arg else []
    if category == 'edits':
        prepared, approval = '<repair.prepared.json>', '<repair.approval.json>'
        prepare = ['inspan', 'repair', item['path'], '--out', prepared, *tail]
        return {'decideVia': 'repair', 'prepareArgv': prepare, 'next': shlex.join(map(str, prepare)),
                'decideArgv': ['inspan', 'approve', prepared, '--ai', 'ai:<name>', '--reason', '<why>',
                               '--evidence', '<what you checked>', '<what it showed>', '--out', approval, *tail],
                'applyArgv': ['inspan', 'apply', prepared, '--approval', approval, *tail]}
    if category == 'migration':
        words = ['--ai', 'ai:<name>', '--reason', '<why>', '--evidence', '<what you checked>', '<what it showed>']
        if item.get('kind') in ('audit_not_started', 'audit_outdated'):
            return {'decideArgv': ['inspan', 'audit', 'start', '--seed', '<seed>', *words, *tail]}
        if item.get('kind') == 'audit_unjudged':
            return {'decideArgv': ['inspan', 'audit', 'record', item.get('key') or item['nodeId'],
                                   '--verdict', '<pass|fail>', *words, *tail]}
        return {'decideVia': 'proposal'}
    if answer_kind(category, item) or category == 'drafts':
        return {'decideVia': 'answers', 'decideArgv': ['inspan', 'answers',
                '<settle.json>' if category == 'drafts' else '<answers.json>', '--ai', 'ai:<name>',
                '--out', '<answers-proposal.json>', *tail]}
    if category == 'deferred':
        return {'decideArgv': ['inspan', 'change-review', 'accept', item['changeSetId'], '--ai', 'ai:<name>',
                               '--reason', '<why>', '--evidence', '<what you checked>', '<what it showed>', *tail]}
    if category in ('unreviewed', 'stale'):
        return {'decideArgv': ['inspan', 'impact-review', 'record', '--change-set', item['changeSetId'], '--node',
                               item['nodeId'], '--disposition', '<disposition>', '--reason', '<why>', '--actor',
                               'ai:<name>', '--actor-kind', 'agent', '--evidence', '<what you checked>',
                               '<what it showed>', *tail]}
    if category == 'edges':
        return {'decideVia': 'change_ai_decide'}
    if category in ('lag', 'docs'):  # a Proposal that revises the Node (or adds content.x-notInCode), decided as any
        return {'decideVia': 'proposal'}  # other; an edited document is then written with the AI decision words
    if category == 'pending':
        prepared = item['prepared']
        return {'decideArgv': ['inspan', 'approve', prepared, '--ai', 'ai:<name>', '--reason', '<why>', '--evidence',
                               '<what you checked>', '<what it showed>', '--out', item['approval']],
                'applyArgv': ['inspan', 'apply', prepared, '--approval', item['approval'], *tail]}
    return {'decideVia': 'proposal_ai_decisions'}


# --- suggested Edges ------------------------------------------------------------------------------------------

def _edges(query, project_arg):
    items = []
    for edge in sorted((e for e in query.edges.values() if e['status'] == 'suggested'), key=lambda e: e['id']):
        source, target = query.nodes.get(edge['from']), query.nodes.get(edge['to'])
        items.append({'edgeId': edge['id'], 'type': edge['type'], 'from': edge['from'], 'to': edge['to'],
                      'fromKey': source['key'] if source else None, 'toKey': target['key'] if target else None,
                      'fromLayer': source['layer'] if source else None, 'toLayer': target['layer'] if target else None,
                      'origin': edge.get('origin'), 'next': _command(['edge', edge['id']], project_arg)})
    return items


# --- who resolves an item -----------------------------------------------------------------------------------

def needs_judgement(category, item):
    """Whether only a judgement settles this item: whether an impact candidate needs a change (no review yet, or a
    review whose design basis moved: JUDGED_STATES), whether a suggested Edge holds and whether a Node with design lag
    still holds."""
    if category in ('edges', 'lag', 'drafts'):  # whether the design still holds without a name the code dropped
        return True
    return category in ('unreviewed', 'stale') and item['state'] in JUDGED_STATES


def judged_layers(query, category, item):
    """The layers of the Nodes a judgement is about: the candidate's Node, or both ends of an Edge (a Node that no
    longer exists has none)."""
    ids = (item['from'], item['to']) if category == 'edges' else (item['nodeId'],)
    return [query.nodes[nid]['layer'] for nid in ids if nid in query.nodes]


def approval_mode(config, layers):
    """The approval mode that governs `layers`, as approval.approval_requirement resolves it: each layer's
    `layerModes` entry or `defaultMode`, the strictest of them (`defaultMode` when there is no layer)."""
    policy = config['approval']
    modes = [policy.get('layerModes', {}).get(layer, policy['defaultMode']) for layer in layers]
    return max(modes or [policy['defaultMode']], key=RANK.get)


def owner(category, item, mode='strict'):
    """`human` or `ai` (OWNERS): who resolves this item of `category`. An open conflict record is the person's in
    every mode, a malformed one the AI's (it rewrites the entry); an open or carried ledger question is the person's in
    every mode, a stale one the AI's (it links the answered Proposal again); the rest as `_owner` says."""
    if category == 'conflicts':  # which source holds is the person's to decide; a malformed entry an AI rewrites
        return 'human' if item['state'] == 'open' else 'ai'
    if category == 'questions':  # a question asks the person; a stale copy the AI relinks
        return 'ai' if item['state'] == 'stale' else 'human'
    if category == 'estimates':
        return 'human'
    if category == 'scan':
        return 'ai'
    if category in ('deferred', 'edits', 'decisions', 'important', 'migration'):  # applied before the person saw it; a hand edit
        return 'human'  # only a person repairs; an AI decision the person is told of; a value marked important
    if category == 'pending':  # the person approves a request that waits for approval; the AI applies, or prepares
        return 'human' if item['state'] == 'approval_required' else 'ai'  # again, the rest
    if category == 'docs':  # a hand edit may be the person's intent; the AI renders every other state again
        return 'human' if item['state'] == 'edited' else 'ai'
    return _owner(category, item, mode)


def _owner(category, item, mode='strict'):
    """Who resolves an item of the other categories. A judgement (needs_judgement) is the person's
    under a `strict` approval `mode` and the AI's under `balanced` (it asks the person when the judgement is unclear)
    or `autonomous`. An AI does or prepares the rest: an observation, an implementation check (a Proposal it prepares
    is still approved and applied as the approval policy says), a review that holds for the design but whose tracked
    files changed (observe again, record again), and a ChangeSet whose review history cannot be read."""
    return 'human' if needs_judgement(category, item) and mode == 'strict' else 'ai'


def work(report, who):
    """[(category, item)] of `who` in the report's order: categories in CATEGORIES order, items as listed."""
    return [(name, item) for name in CATEGORIES if name in report['categories']
            for item in report['categories'][name]['items'] if item['owner'] == who]


# --- CI gate and text ---------------------------------------------------------------------------------------

def named_aliases(values):
    return {part.strip() for value in values for part in value.split(',') if part.strip() in GATE_ALIASES}


def named_categories(values):
    return {part.strip() for value in values for part in value.split(',')
            if part.strip() in CATEGORIES and part.strip() not in GATE_ALIASES}


def fail_on_categories(values, flag='--fail-on'):
    """The categories named by `--fail-on` (or `--category`) values (each `a,b,...`; `any` is every category, `loop`
    and `merge` the categories of GATE_ALIASES), in CATEGORIES order."""
    names = [part.strip() for value in values for part in value.split(',')]
    unknown = sorted({name for name in names if name not in FAIL_ON})
    if unknown or not names:
        raise ValueError(f'{flag} takes {"|".join(FAIL_ON)}, comma-separated; got: {", ".join(unknown) or "nothing"}')
    if 'any' in names:
        return list(CATEGORIES)
    names = {part for name in names for part in (GATE_ALIASES[name].split(',') if name in GATE_ALIASES and not (flag == '--category' and name in CATEGORIES) else [name])}
    return [name for name in CATEGORIES if name in names]


def gate(report, categories, owner=None, baseline=None, aliases=(), named=()):
    """{failOn, failed, notChecked, status[, owner][, baseline]}: a selected category fails when it has an item (with
    `owner`, an item of that owner). One that was not checked fails nothing: it leaves the verdict a `draft` (no item
    found, but not every selected category was verified). A question folded into a conflict (`questions.inConflicts`,
    fold_cited_questions) still fails `questions` (its owner: `human`, or `ai` under the ai decider): it is counted
    once, but it is not answered. It reads the whole report, before `fold_report`.

    `baseline` is an earlier report ({digest, itemKeys}, as `inspan open-items --format json` printed it): a category
    then fails only on items whose `itemKey` is not in it (a lag item also on a term key, `lag_term_keys`, that is not;
    an edited docs item on its edit key, `docs_edit_keys`),
    and the result adds `baseline` {digest, known, new}: the
    selected items (of `owner`) that were open then and those that are new."""
    known_keys = None if baseline is None else set(baseline['itemKeys'])
    counted = {'known': 0, 'new': 0}

    def selected(name):
        if name == 'estimates' and 'cutover' in aliases and 'estimates' not in named and report['categories']['migration'].get('estimatesWithinLimits') is True:
            return []
        category = report['categories'][name]
        items = [item for item in category['items'] if owner is None or item['owner'] == owner]
        if name == 'questions':
            items += [entry for entry in category.get('inConflicts') or ()
                      if owner is None or entry.get('owner', 'human') == owner]
        if name == 'drafts':
            items = [item for item in items if item['state'] in DRAFT_FAIL_STATES]
        return items

    def owes(name):
        items = selected(name)
        if known_keys is None:
            return bool(items)
        # A lag item is new when it states a term the baseline did not hold for its Node; a shrinking one stays known.
        # A docs item is new when its file holds a hand edit the baseline did not (docs_edit_keys).
        new = sum(item.get('itemKey') not in known_keys
                  or (name == 'lag' and not set(lag_term_keys(item)) <= known_keys)
                  or (name == 'docs' and not set(docs_edit_keys(item)) <= known_keys)
                  or (name == 'drafts' and not set(drafts_state_keys(item)) <= known_keys) for item in items)
        counted['known'] += len(items) - new
        counted['new'] += new
        return bool(new)
    failed = [name for name in categories if owes(name)]
    not_checked = [name for name in categories if report['counts'][name] is None]
    if 'cutover' in aliases and report['categories']['migration'].get('partial') and 'migration' not in not_checked:
        not_checked.append('migration')
    selected_rules = {}
    if 'drafts' in categories:
        selected_rules['drafts'] = list(DRAFT_FAIL_STATES)
    if 'cutover' in aliases and 'estimates' not in named:
        selected_rules['estimates'] = 'beyond_migration_limits'
    return {'failOn': list(categories), 'failed': failed, 'notChecked': not_checked,
            **({'owner': owner} if owner is not None else {}),
            **({'baseline': {'digest': baseline.get('digest'), **counted}} if baseline is not None else {}),
            **({'selected': selected_rules} if selected_rules else {}),
            'status': 'failed' if failed else 'draft' if not_checked else 'passed'}


# --- loop progress and folding --------------------------------------------------------------------------------

# The fields that make an item what it is (a changed field of one of them is another item, or progress on it).
IDENTITY = ('changeSetId', 'nodeId', 'artifactId', 'path', 'kind', 'state', 'edgeId', 'conflictId', 'index',
            'batchId', 'questionId', 'errors', 'errorKinds', 'implementationFreshness', 'checkId', 'hitCount', 'runId',
            'regression')


# The fields that name what an item is about (`itemKey`): IDENTITY without its progress (state, errors, errorKinds,
# implementationFreshness, hitCount, regression), so an item keeps its key while it moves on.
ITEM_KEY_FIELDS = ('changeSetId', 'nodeId', 'artifactId', 'path', 'kind', 'edgeId', 'conflictId', 'index', 'batchId',
                   'questionId', 'checkId', 'runId', 'decisionId')


def _key(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()[:16]


def item_key(category, item):
    """The first 16 hex digits of the sha256 of [category, *ITEM_KEY_FIELDS of the item]: the same item in two reports
    has the same key, whatever its state or command (a lag item: whatever its terms)."""
    if category == 'migration':
        return _key(['migration', *(item.get(key) for key in ('kind', 'metric', 'slot', 'nodeId', 'auditId'))])
    return _key([category, *(item.get(key) for key in ITEM_KEY_FIELDS),
                 *([item['slotId']] if 'slotId' in item else [])])


def lag_term_keys(item):
    """One key per term of a lag item ([lag, nodeId, term]): `itemKeys` holds them, so a baseline gate counts a lag
    item as new when it states a term the baseline did not hold, and as known while its terms only shrink."""
    return [_key(['lag', item.get('nodeId'), term]) for term in lag_names(item)]


def docs_edit_keys(item):
    """The key of an `edited` docs item's hand edit ([docs, artifactId, edited, sha256 of the file]), none for another
    state: `itemKeys` holds it, so a baseline gate counts a document as new when it holds a hand edit the baseline did
    not (stale or missing then, or another edit), though its itemKey is the same whatever its state."""
    if item.get('state') != 'edited':
        return []
    return [_key(['docs', item.get('artifactId'), 'edited', item.get('sha256')])]


def drafts_state_keys(item):
    if item.get('state') not in DRAFT_FAIL_STATES:
        return []
    return [_key(['drafts', item.get('nodeId'), (item.get('enteredDraft') or {}).get('changeSetId'), item['state']])]


def item_keys(categories):
    """Every `itemKey` of the report's items (and of the questions folded into conflicts), the term keys of the lag
    items (`lag_term_keys`) and the edit keys of the docs items (`docs_edit_keys`), sorted, once each."""
    keys = {item['itemKey'] for category in categories.values() for item in category['items'] if 'itemKey' in item}
    keys |= {key for item in categories.get('lag', {}).get('items') or () for key in lag_term_keys(item)}
    keys |= {key for item in categories.get('docs', {}).get('items') or () for key in docs_edit_keys(item)}
    keys |= {key for item in categories.get('drafts', {}).get('items') or () for key in drafts_state_keys(item)}
    keys |= {entry['itemKey'] for entry in categories.get('questions', {}).get('inConflicts') or () if 'itemKey' in entry}
    return sorted(keys)


def digest(categories):
    """The first 16 hex digits of the sha256 of every category's status and every item's IDENTITY fields, sorted:
    equal for two reports that owe the same items, whatever their order or commands."""
    rows = [[name, category['status']] for name, category in categories.items()]
    rows += [[name, *(item.get(key) for key in IDENTITY), *([lag_names(item)] if name == 'lag' else []),
              *([item['slotId']] if 'slotId' in item else []),
              *([item.get(key) for key in ('metric', 'value', 'slot', 'termCount')] if name == 'migration' else [])]
             for name, category in categories.items() for item in category['items']]
    rows.sort(key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False))
    return hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()[:16]


FOLDABLE = ('questions', 'estimates', 'code', 'lag', 'docs', 'unguarded', 'scan', 'drafts', 'edges', 'migration')  # categories whose items fold: many alike, each resolved alike
FOLD_AT = 10  # a foldable category with more items than this folds
FOLD_ROWS = 5  # items a folded category keeps


def _tally(values):
    counted = {}
    for value in values:
        counted[value] = counted.get(value, 0) + 1
    return dict(sorted(counted.items(), key=lambda entry: (-entry[1], str(entry[0]))))


def fold_by(name, items):
    """What a folded category's items are, counted: code and docs by state; lag by layer; unguarded rule Nodes by type; Edges by type and by
    layer pair; questions by state and whether they block. {dimension: {value: count}}, largest first."""
    if name in ('scan', 'migration'):
        return {'kind': _tally(item['kind'] for item in items)}
    if name == 'drafts':
        return {'state': _tally(item['state'] for item in items), 'layer': _tally(item['layer'] for item in items)}
    if name in ('code', 'docs'):
        return {'state': _tally(item['state'] for item in items)}
    if name == 'lag':
        return {'layer': _tally(item['layer'] for item in items)}
    if name == 'unguarded':
        return {'type': _tally(item['type'] for item in items)}
    if name == 'edges':
        return {'type': _tally(item['type'] for item in items),
                'layers': _tally(f"{item.get('fromLayer') or '?'}->{item.get('toLayer') or '?'}" for item in items)}
    return {'state': _tally(item['state'] for item in items),
            'blocking': _tally('blocking' if item['blocking'] else 'not blocking' for item in items)}


def fold_report(report, *, details=False, categories=None, owner=None, project_arg=None, options=()):
    """What `inspan open-items` prints of `report` (CLI only; the Core report, the GUI and finish keep every item):
    only `categories` (CATEGORIES order; None: all), only the items of `owner`, and each FOLDABLE category with more
    than FOLD_AT of them kept to its first FOLD_ROWS with `folded` {total, shown, by (fold_by, of all of them),
    details (the command that lists them all; `options` are repeated in it)}. `details` folds nothing. `counts`,
    `owners`, `digest`, `itemKeys` and a gate are the whole report's, so a folded output is still a complete
    baseline. `shown` says what was asked."""
    names = [name for name in CATEGORIES if categories is None or name in categories]
    kept = {}
    for name in names:
        category = dict(report['categories'][name])
        items = category['items']
        if owner is not None:
            items = [item for item in items if item['owner'] == owner]
        if not details and name in FOLDABLE and len(items) > FOLD_AT:
            command = ['open-items', '--category', name, '--details', *(['--owner', owner] if owner else []), *options]
            category['folded'] = {'total': len(items), 'shown': FOLD_ROWS, 'by': fold_by(name, items),
                                  'details': _command(command, project_arg)}
            items = items[:FOLD_ROWS]
        category['items'] = items
        kept[name] = category
    return {**report, 'categories': kept, 'shown': {'categories': names, 'owner': owner, 'details': bool(details)}}


TITLES = {'important': 'Values marked important that were kept, waiting for the person\'s decision',
          'questions': 'Questions the ledger still holds for the person',
          'unreviewed': 'Impact candidates without a review', 'stale': 'Impact reviews that no longer hold',
          'code': 'Registered files without a current observation',
          'lag': 'Nodes that state identifiers the code dropped (design lag)',
          'docs': 'Generated documents that are not the rendering of their View',
          'implementation': 'Recent ChangeSets with an incomplete implementation check',
          'coverage': 'Managed code files and Nodes without a confirmed link',
          'tests': 'Nodes whose latest test run did not pass',
          'unguarded': 'Rule Nodes without a check or test code',
          'conflicts': 'Open conflicts between sources (the person decides)',
          'edges': 'Suggested Edges (deciding them is optional)',
          'deferred': 'Changes applied under deferred review, waiting for the person',
          'pending': 'Prepared changes nobody applied',
          'edits': 'Model files edited outside Core (the person repairs them)',
          'decisions': 'AI decisions the person has not acknowledged (AI decision mode)',
          'rules': 'Rule check hits not known as deviations (violation candidates)'}
RESOLVES = {'important': 'A request asked to change a value marked important and the session kept it. Only the person '
                         'decides: ask them the choice. If they say keep it, record it with their name and words (the '
                         'line below); if they say change it, record their yes on its person line and apply it (or '
                         'prepare the change alone: inspan change stops at exit 4 and prints that line). A host AI '
                         'never decides it.',
            'questions': 'Answer each. The AI writes the answer into a Proposal when it changes the design, then links '
                         'the batch\'s Proposal file again without the question (bulk link --proposal-file), which takes '
                         'it off this list. A stale one was answered already: link the answered Proposal again.',
            'unreviewed': 'Prepare, add the assessment, then inspan impact-review record the file.',
            'stale': 'Prepare a fresh review, add the assessment, then inspan impact-review record the file.',
            'code': 'Record each file with inspan artifact-observation record.',
            'lag': ('Each Node states identifiers the code had at an anchor commit and live code no longer has. Read '
                    'the Node and the code: where the design changed, revise the Node by Proposal; where it still '
                    'holds, add content.x-notInCode [{term, why}] by Proposal (why: what still holds and why the code '
                    'no longer names the term). Observations, bindings, test runs and fix --why never clear it.'),
            'docs': ('Each file is the rendering of a View, written only by inspan render --doc PATH, which takes off a '
                     'missing, stale, unwritten or unrecorded one. An edited one was changed by hand: read the edit '
                     '(its diff line, from the application folder), carry what it decides into the Nodes by Proposal, '
                     'then render it with the words its line names; a hand edit is never design. An invalid or orphan '
                     'one needs its Artifact or View fixed by Proposal.'),
            'implementation': 'Register each unregistered file (a create_artifact Proposal) and observe each changed one; '
                              'run the check of each ChangeSet and resolve each error it lists.',
            'coverage': 'Write the code a Node still lacks first. Then register each file and bind it to the Node it '
                        'was written for with a confirmed binding: review the draft the command writes (a new file), '
                        f'then inspan change <draft> --observe --wait {SUBMIT_WAIT}. Only a basis authored operation '
                        '(with forChangeSet) '
                        'confirms a binding: the implementation-check draft is one, a drift draft is inferred and '
                        'registers only. A draft binds only the files it registers: bind a registered file with an '
                        'update_artifact Proposal. A code file written for no Node (a build script) is bound to none: '
                        'take it out of the draft and add its path to implementation.ignore with an update_config '
                        'Proposal (keep the entries inspan config --effective lists).',
            'conflicts': 'Ask the person which reading holds (inContent is only what the content holds now). Then '
                         'one update_node Proposal records their decision: the item\'s `resolve` changes with its '
                         'expectedRevision. An entry that cites a ledger question is that question too: after the '
                         'decision, write the answer into the batch\'s Proposal without the question and run its '
                         'relink command. A malformed entry is rewritten to the shape inspan content-schemas --node '
                         'KEY lists under reservedAnnotations.',
            'edges': (EDGES_OPTIONAL[0].upper() + EDGES_OPTIONAL[1:] + '. To decide one: an update_edge Proposal '
                      '(confirmed or rejected), inspan finish --confirm-edge or --reject-edge (under AI decision mode '
                      'with --ai, --reason and --evidence: that call records the decision and applies it), or the GUI '
                      'Review tab. One marked for you is the person\'s; the AI decides the rest only when the work '
                      'needs it and the evidence settles it.'),
            'tests': 'Read the Node (its context), fix the code or the test the run names, run the tests again and record '
                     'the run (inspan finish ... --ran, or inspan test-run record): a passing run takes it off. A '
                     'regression passed before: start from what changed since lastPassedRunId.',
            'unguarded': 'Guard each rule: add a content.checks entry in an update_node Proposal, or write test code and '
                         'bind it with a confirmed verifies binding. Advice: no finish waits on it.',
            'rules': 'Read each hit: fix the code where it breaks the rule; where the deviation is intended, propose a '
                     'deviates binding with nodePath /content/checks/<i> (inspan rules --check --suggest-out NEW_FILE '
                     'drafts them); where the check is wrong, fix the check in an update_node Proposal.',
            'pending': ('A change prepared and not applied. One that waits for approval is the person\'s: they run '
                        'its line in their own terminal (or approve it in inspan gui). One that changes a value '
                        'marked important carries a person line: ask the person in the conversation, and only on '
                        'their yes run it with their name and words, then its apply line. Under AI decision mode the '
                        'AI decides one with a decide line, then applies it. The AI applies one already approved or '
                        'that needs no approval with its line. A stale one no longer rebuilds on the model: prepare '
                        'it again from its Proposal (bring its expectedRevision values up to date first), and the '
                        'decision it waits for is asked again; move its prepared file out of design/ if the change is '
                        'no longer wanted. A superseded one\'s values are in the model already: nothing to apply; '
                        'move its prepared file out of design/.'),
            'deferred': 'The person accepts each (inspan change-review accept, in their own terminal) or rolls it back '
                        '(inspan rollback, then apply --approve), or does either on the GUI Overview. A host AI '
                        'reports them and does neither.',
            'edits': 'A model file was edited by hand after its last journaled write. The person restores it (inspan '
                     'repair PATH) or keeps the edit through Core (inspan repair --draft-out FILE PATH, then compile '
                     'and apply it): both are repairs a human approves at a terminal. A file deleted by hand '
                     '[deleted] is put back by the person (its bytes as next shows them), who then removes it through '
                     'Core if they mean to. A host AI reports them and never edits model JSON itself.',
            'decisions': 'The AI decided these under AI decision mode (inspan decisions lists each with its reason '
                         'and evidence). These notifications are not pending approvals. The person may read them, '
                         'override one with its overrideArgv (a rollback or a new impact review), or record an optional '
                         'read receipt (inspan decisions ack --through ID --by NAME, in their own terminal). '
                         'A host AI reports them with the category\'s reportLine and never acknowledges them.'}
# `implementation` in a managed project (Config `implementation.managed`), where a registered file also owes a binding
# (`unbound_file`). Any other project reads RESOLVES['implementation'], the text it had before the key existed.
MANAGED_IMPLEMENTATION = ('Register each unregistered file (a create_artifact Proposal), bind each registered file '
                          'that has no binding (update_artifact) and observe each changed one; run the check of '
                          'each ChangeSet and resolve each error it lists.')


# Who judges an item that asks for a judgement (its `approvalMode`), after its line of text.
JUDGES = {'strict': ' (for you to decide)', 'balanced': ' (the AI decides; it asks you when unclear)',
          'autonomous': ' (the AI decides)'}


TITLES.update(estimates='Open estimate questions', scan='Skeleton slots, folders and ledger work a scan still owes',
              drafts='Draft Nodes still awaiting a decision',
              migration='Code migration: what stands between the model and cutover (the person decides)')
RESOLVES.update(estimates='Answer the estimate questions with inspan answers.',
                scan='Fill the planned slots and finish or link the outstanding scan batches.',
                drafts='Use inspan answers with a settle document to promote, deprecate, trash or hold these Nodes.',
                migration='Improve the model until its thresholds pass; a person records the audit in the terminal.')


def _judge(item):
    """Who judges an item, after its line of text: AI decision mode, else its approval mode (JUDGES), else nothing."""
    return ' (the AI decides: AI decision mode)' if item.get('aiDecision') else JUDGES.get(item.get('approvalMode'), '')


def _label(name, item):
    if item.get('kind') == 'inferred_question':
        return f"{item['key']} {item['questionId']} [open{', blocking' if item['blocking'] else ''}] {item['question']}"
    if name == 'drafts':
        return f"{item['key']} [{item['state']}] {item.get('ageChangeSets')} ChangeSets: {item['title']}"
    if name == 'scan':
        return scan_line(item)
    if name == 'migration':
        return migration_line(item)
    if name == 'questions':
        text = item['text'] if len(item['text']) <= QUESTION_CHARS else item['text'][:QUESTION_CHARS - 1] + '…'
        chains = f" (in {len(item['ledgers'])} ledgers)" if len(item.get('ledgers') or ()) > 1 else ''
        return (f"{item['batchId']} {item['questionId']} [{item['state']}{', blocking' if item['blocking'] else ''}]"
                f"{chains} {text}")
    if name in ('unreviewed', 'stale'):
        if item['state'] == 'unreadable':
            return f"{item['changeSetId']} (every candidate) [unreadable: {item['error']['code']}]"
        node = f"{item['key']} {item['nodeId']}" if item['key'] else item['nodeId']
        reasons = ', '.join(dict.fromkeys(item['staleReasons'] + item['implementationStaleReasons']))
        return f"{item['changeSetId']} {node} [{item['state']}{': ' + reasons if reasons else ''}]"
    if name == 'code':
        return f"{item['path']} ({item['artifactId']}) [{item['state']}]"
    if name == 'docs':
        reason = f": {item['reason']}" if item.get('reason') else ''
        return f"{item['path']} ({item['artifactId']}) from {item['viewId'] or '?'} [{item['state']}{reason}]"
    if name == 'lag':
        vanished = [term for term in item['terms'] if term.get('state') != 'now_missing']
        renamed = [term for term in item['terms'] if term.get('state') == 'now_missing']
        parts = []
        if vanished:
            anchors = ', '.join(dict.fromkeys(term['lastSeenAnchor'][:12] for term in vanished))
            parts.append(f"{item['key'] or item['nodeId']} {item['nodeId']} states "
                         f"{', '.join(term['term'] for term in vanished)}; code had "
                         f"{'it' if len(vanished) == 1 else 'them'} at {anchors}, live code does not")
        if renamed:
            parts.append(f"{item['key'] or item['nodeId']} {item['nodeId']}: replacement "
                         f"{', '.join(term['now'] for term in renamed)} is missing from live code")
        return '; '.join(parts)
    if name == 'implementation':
        if 'kind' in item:  # a changed file's own error, the same in every check it fails
            file = f"{item['path']} ({item['artifactId']})" if item['artifactId'] else item['path']
            return f"{file} [{item['kind']}{': ' + item['state'] if item['state'] else ''}]"
        kinds = ', '.join(f'{kind} {n}' for kind, n in item['errorKinds'].items())
        return f"{item['changeSetId']} [incomplete: {kinds}]"
    if name == 'coverage':
        if 'path' in item:  # a file: not registered, or registered without a binding
            return f"{item['path']} [{item['kind']}]"
        return f"{item['key']} {item['nodeId']} [{item['kind']}{': suggested only' if item['suggestedOnly'] else ''}]"
    if name == 'conflicts':
        if item['state'] == 'malformed':
            return f"{item['key']} {item['nodeId']} {FIELD}/{item['index']} [malformed: {item['problem']}]"
        asked = ''.join(f", question {entry['questionId']}" for entry in item.get('questions') or ())
        return (f"{item['key']} {item['conflictId']} {item['topic']!r}" + (f" at {item['path']}" if item['path'] else '')
                + f" [open: {len(item['readings'])} readings{asked}]")
    if name == 'rules':
        mark = (f": {item['deviation']} deviation" if item.get('deviation') else
                f": contradicts {item['contradicts']}" if item.get('contradicts') else '')
        return f"{item['path']} {item['key'] or item['nodeId']} {item['checkId']} [{item['hitCount']} hit(s){mark}]"
    if name == 'tests':
        failures = f": {', '.join(item['failures'][:3])}" + (' …' if len(item['failures']) > 3 else '') \
            if item.get('failures') else ''
        regression = f", regression since {item['lastPassedRunId']}" if item['regression'] else ''
        return f"{item['key']} {item['nodeId']} {item['runId']} [{item['outcome']}{regression}{failures}]"
    if name == 'unguarded':
        return f"{item['key']} {item['nodeId']} [{item['type']}: no check, no test code]"
    if name == 'deferred':
        return f"{item['changeSetId']} {item['summary']} [{'; '.join(item['reasons']) or 'deferred'}]"
    if name == 'pending':
        important = ''.join(f", important {entry.get('key')} {entry.get('path')}"
                            for entry in item.get('importantChanges') or ())
        stale = f": {item['staleReason']}" if item.get('staleReason') else ''
        return f"{item['path']} {item['changeSetId']} [{item['state']}{important}{stale}] {item['summary']}".rstrip()
    if name == 'edits':
        return f"{item['path']} ({item['entity']} {item.get('key') or item['targetId']}) [{item['state']}]"
    if name == 'important':
        latest = item['latest']
        return f"{item['choice']} [kept by {latest['keptBy']} at {latest['keptAt']}]"
    if name == 'decisions':
        return (f"{item['decisionId']} {item['kind']} by {item['decidedBy']} at {item['decidedAt']} [{item['state']}"
                + (", important" if item.get('important') else '') + "]")
    return f"{item['edgeId']} {item['type']} {item['fromKey'] or item['from']} -> {item['toKey'] or item['to']}"


def open_items_text(report, gate_result=None):
    """What `inspan open-items` prints without --format json: the counts, then each open item and its command."""
    counts = report['counts']
    activity = report.get('activity') or activity_projection(report['categories'])[0]
    notifications = report.get('notifications') or activity_projection(report['categories'])[1]
    owner_only = (report.get('shown') or {}).get('owner')
    # `off` is left out, and a category fold_report did not keep
    listed = [name for name in CATEGORIES if name in report['categories'] and report['categories'][name]['status'] != 'off']
    shown = ', '.join(f"{name} {'not checked' if counts[name] is None else counts[name]}"
                      for name in listed if name != 'decisions')
    lines = [f"Open items: {activity['total']}" + (f" ({shown})" if shown else '')]
    if activity['total']:
        owners = activity['owners']
        lines.append(f"  for you to decide {owners['human']}, for the AI to do or prepare {owners['ai']}")
    if activity['notChecked']:
        lines.append('Not checked: ' + ', '.join(activity['notChecked']))
    for name in listed:
        category = report['categories'][name]
        lines.append('')
        if category['status'] != 'checked':
            lines.append(f"{TITLES[name]}: not checked ({category['reason']}: {category['message']})")
            for item in category['items']:
                lines.append('  - ' + _label(name, item) + _judge(item))
                if item.get('next'):
                    lines.append('    ' + item['next'])
            continue
        if name == 'decisions':
            # Full JSON and explicit category/details views retain every row. The default human-facing view
            # shows attention items and aggregate routine history, never 105 pending human decisions.
            shown_options = report.get('shown') or {}
            explicit = shown_options.get('details') or (
                shown_options.get('categories') is not None and shown_options['categories'] != list(CATEGORIES))
            rows = category['items']
            selected = rows if explicit else attention_notifications(rows)[:SUMMARY_ITEMS]
            digest = notifications if not owner_only else activity_projection({'decisions': category})[1]
            lines.append(notification_line(digest))
            lines += notification_rows_text(selected, details=bool(explicit))
            if len(rows) > len(selected):
                lines.append(f"  {len(rows) - len(selected)} more audit records: "
                             + category.get('details', 'inspan open-items --category decisions --details'))
            if rows:
                lines.append('  Optional read receipt; it does not approve anything: ' + rows[-1]['next'])
            continue
        folded = category.get('folded')
        size = folded['total'] if folded else len(category['items'])
        lines.append(f"{TITLES[name]}: {size}" + (f" for {'you' if owner_only == 'human' else 'the AI'} "
                                                 f"({counts[name]} in all)" if owner_only and size != counts[name] else ''))
        if category.get('advisory'):
            lines[-1] += f" (+{len(category['advisory'])} estimate, advisory)"
        if name == 'questions' and category.get('ledger'):
            lines.append(f"  ledger: {category['ledger']}" + (f" (revision {category['revision']})"
                                                             if category.get('revision') is not None else ''))
        if name == 'questions' and category.get('ledgers'):
            lines.append(f"  ledgers: {len(category['ledgers'])}, their questions merged (one row for a question "
                         "several of them carry, from the newest)")
            lines += [f"  - {entry['ledger']} (revision {entry['revision']}, {entry['questions']} question(s))"
                      for entry in category['ledgers']]
            lines += [f"  not read: {entry['ledger']} ({entry['reason']}: {entry['message']})"
                      for entry in category.get('unread') or ()]
            if category.get('superseded'):
                lines.append(f"  {len(category['superseded'])} left out: a newer ledger holds the batch without them "
                             f"(linked again or withdrawn): "
                             + ', '.join(f"{entry['questionId']} ({entry['ledger']})" for entry in category['superseded']))
        if name == 'questions' and category.get('inConflicts'):
            lines.append(f"  {len(category['inConflicts'])} more listed under conflicts (the same decision): "
                         + ', '.join(f"{entry['questionId']} in {entry['key']} {entry['conflictId']}"
                                     for entry in category['inConflicts']))
        if name == 'implementation':
            window = category['window']
            basis = (f"applied after {window['since']}" if window['since'] else
                     f"down to {window['anchor']}, the newest implementation-layer change whose check has no error "
                     "of its own" if window['anchor'] else
                     '(every completed ChangeSet: no implementation-layer change is free of errors of its own)')
            scope = category['scope']
            source = UNBORN_SOURCE if scope['source'] == 'unborn' else scope['source']
            files = (NO_GIT_FILES if scope['source'] == 'filesystem' else
                     f"changed files from {source}" + (f" since {scope['base']}" if scope['base'] else '')
                     + f" ({scope['changedFiles']})")
            lines.append(f"  checked {window['checked']} ChangeSet(s) {basis}; {files}")
        if name == 'lag':
            for row in category.get('malformed') or ():
                where = '' if row['index'] is None else f"/{row['index']}"
                lines.append(f"  {row['key'] or row['nodeId']} x-notInCode{where} acknowledges nothing "
                             f"(malformed: {row['problem']}): rewrite it by Proposal")
        if name == 'coverage':
            scope = category['scope']
            lines.append(f"  checked {scope['files']} code file(s) under {', '.join(scope['roots'])} from {scope['source']} "
                         f"and {scope['nodes']} Node(s) of {', '.join(scope['layers'])} "
                         f"({', '.join(scope['lifecycles'])}); confirmed bindings only")
            if scope['emptyRoots']:
                lines.append(f"  no file is under managed root(s) {', '.join(scope['emptyRoots'])}: nothing there is "
                             'checked (roots match by case; fix implementation.managed.roots if a folder was meant)')
            if category.get('worktree'):
                lines.append(f"  {category['worktree']['note']}")
            if category.get('owing') and any(item['kind'] == 'unmanaged_file' for item in category['items']):
                owing = category['owing']
                lines.append('  nothing says which ChangeSet an unregistered file was written for, so no command picks '
                             f"one ({open_choice(owing['changeSets'], owing['newest'], owing['total'])}). In a file's "
                             f'command replace {CHANGE_PLACEHOLDER} with the ChangeSet the file was written for; --file '
                             'keeps the draft to the files named (repeat it for the other files of that ChangeSet).')
        if not category['items']:
            continue
        managed = report['scope'].get('managed', False)
        lines.append(f"  {MANAGED_IMPLEMENTATION if managed and name == 'implementation' else RESOLVES[name]}")
        for item in category['items']:
            lines.append(f'  - {_label(name, item)}{_judge(item)}')
            if item.get('diff'):  # an edited generated document: read the hand edit first
                lines.append(f"    first: {item['diff']}")
            lines.append(f"    {item['next']}")
            if item.get('decideArgv'):
                lines.append(f"    decide: {shlex.join(item['decideArgv'])}")
            if item.get('personArgv'):
                lines.append("    the person decides it: ask them in the conversation; only on their yes, with their "
                             f"name and words: {shlex.join(item['personArgv'][:-4])} "
                             + ' '.join(item['personArgv'][-4:]))
            if item.get('applyArgv'):
                lines.append(f"    then apply: {shlex.join(item['applyArgv'])}")
            for command in item.get('relink') or ():  # a conflict that is a ledger question too
                lines.append(f"    then relink: {command}")
        if folded:
            first = next(iter(folded['by'].values()), {})
            kinds = ', '.join(f'{value} {n}' for value, n in first.items())
            lines.append(f"  … {folded['total'] - len(category['items'])} more of {folded['total']} ({kinds}): "
                         f"{folded['details']}")
        for command in category.get('next', []):
            lines.append(f'  all at once: {command}')
    if gate_result is not None:
        detail = [', '.join(gate_result['failed'])] if gate_result['failed'] else []
        if gate_result['notChecked']:
            detail.append('not checked: ' + ', '.join(gate_result['notChecked']))
        owner_gate = f" --owner {gate_result['owner']}" if gate_result.get('owner') else ''
        base = gate_result.get('baseline')
        if base is not None:
            detail.append(f"baseline {base['digest'] or '(no digest)'}: {base['known']} known, {base['new']} new")
        lines += ['', f"Gate --fail-on {','.join(gate_result['failOn'])}{owner_gate}: {gate_result['status']}"
                  + (f" ({'; '.join(detail)})" if detail else '')]
    return '\n'.join(lines) + '\n'


# --- summary ----------------------------------------------------------------------------------------------------

SUMMARY_ITEMS = 5  # items `open-items --summary` shows, one line each
NOTIFICATION_DETAILS = 3  # before/after values and evidence references in an attention preview


def notification_excerpt(value, limit=160):
    """Bound one preview string; the stored decision and explicit detail views keep the original value."""
    return value if len(value) <= limit else value[:limit - 3] + '...'


def attention_notifications(rows):
    """Attention rows: current first, newest within each group; the full feed keeps its chronological order."""
    from ..core.ai_decisions import notification_priority
    newest = sorted((row for row in rows if notification_priority(row) == 'attention'),
                    key=lambda row: time_order(row.get('decidedAt', ''), row.get('decisionId', '')), reverse=True)
    return sorted(newest, key=lambda row: row.get('state') in ('superseded', 'reverted'))


def notification_line(summary):
    if summary['status'] == 'not_checked':
        return 'AI notifications: not checked (the audit history could not be read)'
    return (f"AI notifications: {summary['total']} unread ({summary['attention']} attention, "
            f"{summary['routine']} routine; {summary['byState'].get('superseded', 0)} superseded). "
            'Reading is optional; these are not pending approvals.')


def notification_rows_text(rows, *, details=False):
    """Attention details stay discoverable, including before/after, reason and evidence; no automatic receipt."""
    lines = []
    for row in rows:
        lines.append('  - ' + _label('decisions', row))
        if row.get('irreversible'):
            lines.append('    irreversible; no rollback is available')
        changes = row.get('importantChanges') or ()
        for change in changes if details else changes[:NOTIFICATION_DETAILS]:
            before = json.dumps(change.get('value'), ensure_ascii=False, sort_keys=True)
            after = json.dumps(change.get('newValue'), ensure_ascii=False, sort_keys=True)
            if not details:
                before, after = notification_excerpt(before), notification_excerpt(after)
            lines.append(f"    important {change.get('key') or change.get('nodeId')} {change.get('path')}: "
                         f'{before} -> {after}')
        if not details and len(changes) > NOTIFICATION_DETAILS:
            lines.append(f'    {len(changes) - NOTIFICATION_DETAILS} more important changes in the full record')
        if row.get('reason'):
            reason = row['reason']
            lines.append('    reason: ' + (reason if details else notification_excerpt(reason, 400)))
        evidence_items = row.get('evidence') or ()
        for evidence in evidence_items if details else evidence_items[:NOTIFICATION_DETAILS]:
            lines.append('    evidence: ' + (evidence['reference'] if details else notification_excerpt(evidence['reference']))
                         + (': ' + evidence['description'] if details else ''))
        if not details and len(evidence_items) > NOTIFICATION_DETAILS:
            lines.append(f'    {len(evidence_items) - NOTIFICATION_DETAILS} more evidence references in the full record')
        if row.get('details'):
            lines.append('    full record: ' + row['details'])
    return lines


def summary_report(report, gate_result=None, *, categories=None, owner=None, project_arg=None, options=()):
    """What `inspan open-items --summary --format json` prints of the whole `report`: its status, the count of each
    category that has an item or was not checked (`null`), the owners, the decider and digest, the status of the loop
    and merge gates (`gates`, `gate` too with --fail-on) and SUMMARY_ITEMS items (of `categories` and `owner` when
    given: the first of each category, then the next ones in report order, listed in report order) as {category,
    owner, line, next}, with how many more there are and the command that lists them all. No itemKeys: a --baseline
    file is the full JSON output."""
    names = [name for name in CATEGORIES if categories is None or name in categories]
    rows = [(name, item) for name in names for item in report['categories'][name]['items']
            if owner is None or item['owner'] == owner]
    # The first item of each category, then the others in report order: every kind of open item shows before a second
    # one of a long category.
    leads = {}
    for index, (name, _) in enumerate(rows):
        leads.setdefault(name, index)
    picked = sorted(leads.values())[:SUMMARY_ITEMS]
    picked = sorted(picked + [index for index in range(len(rows)) if index not in picked][:SUMMARY_ITEMS - len(picked)])
    first = [{'category': rows[index][0], 'owner': rows[index][1]['owner'],
              'line': _label(*rows[index]) + _judge(rows[index][1]), 'next': rows[index][1]['next']} for index in picked]
    work_rows = [(name, item) for name, item in rows if name != 'decisions']
    work_leads = {}
    for index, (name, _) in enumerate(work_rows):
        work_leads.setdefault(name, index)
    work_picked = sorted(work_leads.values())[:SUMMARY_ITEMS]
    work_picked = sorted(work_picked + [index for index in range(len(work_rows)) if index not in work_picked]
                         [:SUMMARY_ITEMS - len(work_picked)])
    activity_first = [{'category': work_rows[index][0], 'owner': work_rows[index][1]['owner'],
                       'line': _label(*work_rows[index]) + _judge(work_rows[index][1]),
                       'next': work_rows[index][1]['next']} for index in work_picked]
    notification_rows = [item for name, item in rows if name == 'decisions']
    attention_rows = attention_notifications(notification_rows)
    selected_notifications = attention_rows + ([item for item in notification_rows
                                                if item.get('notificationPriority') != 'attention']
                                               if categories is not None else [])
    activity, notifications = (report['activity'], report['notifications']) if 'activity' in report else activity_projection(report['categories'])
    counts = {name: n for name, n in report['counts'].items() if name != 'total' and n != 0}
    gates = {name: {key: value for key, value in gate(report, fail_on_categories([name]), aliases=(name,)).items()
                    if key in ('status', 'failed', 'notChecked')} for name in GATE_ALIASES if name != 'cutover' or report['categories']['migration']['status'] != 'off'}
    listing = ['open-items', *(['--category', ','.join(names)] if categories is not None else []),
               *(['--owner', owner] if owner else []), *options]
    return {'kind': 'open_items_summary', 'status': report['status'], 'total': report['counts']['total'],
            'counts': counts, 'owners': report['owners'], 'decider': report['decider'], 'digest': report['digest'],
            'activity': activity, 'notifications': notifications,
            'activityFirst': activity_first, 'activityMore': len(work_rows) - len(activity_first),
            'notificationItems': selected_notifications[:SUMMARY_ITEMS],
            'notificationMore': len(notification_rows) - len(selected_notifications[:SUMMARY_ITEMS]),
            'notificationsShown': 'decisions' in names and owner != 'ai',
            'notificationDetails': _command(['open-items', '--category', 'decisions', '--details', *options], project_arg),
            'gates': gates, **({'gate': gate_result} if gate_result is not None else {}),
            'first': first, 'more': len(rows) - len(first), 'details': _command(listing, project_arg)}


def summary_text(summary, *, compact=False):
    """What `inspan open-items --summary` prints: counts and owners on one line, the gates on one, the first items one
    line each, how many more and the command that lists them, and the --fail-on gate."""
    activity = summary.get('activity', {'total': summary['total'], 'owners': summary['owners'], 'notChecked': []})
    shown = ', '.join(f"{name} {'not checked' if n is None else n}" for name, n in summary['counts'].items()
                      if name != 'decisions')
    owners = activity['owners']
    lines = [f"Open items: {activity['total']}" + (f" ({shown})" if shown else '')
             + (f"; for you {owners['human']}, for the AI {owners['ai']}" if activity['total'] else '')]
    lines.append('Gates: ' + ', '.join(f"{name} {value['status']}" + (f" ({', '.join(value['failed'])})"
                                                                       if value['failed'] else '')
                                       for name, value in summary['gates'].items()))
    if activity['notChecked']:
        lines.append('Not checked: ' + ', '.join(activity['notChecked']))
    first, more = summary.get('activityFirst', summary['first']), summary.get('activityMore', summary['more'])
    if not compact:
        lines += [f"  - {row['category']}: {row['line']}" for row in first]
        if more:
            lines.append(f"  … {more} more: {summary['details']}")
        elif first:
            lines.append(f"  commands: {summary['details']}")
    notifications = summary.get('notifications')
    if notifications and summary.get('notificationsShown', True) and (
            notifications['total'] or notifications['status'] == 'not_checked'):
        lines.append(notification_line(notifications))
        lines += notification_rows_text(summary.get('notificationItems', []))
        if summary.get('notificationMore'):
            lines.append(f"  {summary['notificationMore']} more audit records: {summary['notificationDetails']}")
    verdict = summary.get('gate')
    if verdict is not None:
        owner_gate = f" --owner {verdict['owner']}" if verdict.get('owner') else ''
        detail = ', '.join(verdict['failed'])
        lines.append(f"Gate --fail-on {','.join(verdict['failOn'])}{owner_gate}: {verdict['status']}"
                     + (f" ({detail})" if detail else ''))
    return '\n'.join(lines) + '\n'
