"""Recorded changes and the evidence attached to them: `log`, `trace`, `diff`, `export`, `impact-review`,
`change-review`, `decisions`, `important`, `git`, `artifact-observation` and `test-run`. Each `record` (and
`change-review accept`, `decisions ack`, `important keep`) checks and appends one attributed record in one call; none
approves a change."""

from contextlib import contextmanager
import argparse
import json
from pathlib import Path
import shlex
import sys

from ..core.artifact_observation import get_artifact_status, record_artifact_observation, record_artifact_observations
from .common import (CLIError, add_ai_decision, ai_acknowledgement, finish, load_object, loop_reason_refused, node_ref,
                     precheck_outputs, test_run_arg)
from ..code.outside_commits import committed_outside
from ..core.query import ModelQuery, NotFoundError
from ..code.git_integration import get_git_status, record_git_link, get_git_links, get_node_git_links, summarize_git_links
from ..core.history import HistoryError, HistoryQuery
from ..core.impact_review import (DISPOSITIONS, VALIDATION_STATES, assess_impact, get_impact_reviews, prepare_impact_review,
                            record_impact_review)
from ..core.model_store import project_access
from ..report.open_items import RECORD_PLACEHOLDERS as OPEN_ITEMS_PLACEHOLDERS
from ..core.project import find_project
from ..code.test_runs import list_test_runs, record_test_run


@contextmanager
def node_given(project, value):
    """trace and diff take a ChangeSet ID: given a Node ID or key instead, UNKNOWN_CHANGESET names the command that
    lists that Node's ChangeSets (log --node)."""
    try:
        yield
    except HistoryError as exc:
        if exc.code != 'UNKNOWN_CHANGESET' or value.startswith('chg_'):
            raise
        query = ModelQuery(project)
        if query.node_id(value) not in query.nodes:
            raise
        raise HistoryError(exc.code, f"{value} is a Node, not a ChangeSet: inspan log --node {value} --summary lists "
                                     "its ChangeSets (chg_...); then inspan trace chg_...") from None


def history_filter(sub):
    """log and diff: the --entity/--target pair that narrows them to one record."""
    sub.add_argument("--entity", choices=("node", "edge", "view", "artifact", "trash", "config"))
    sub.add_argument("--target", help="entity ID; use project for Config (requires --entity)")


def add_log(commands, project):
    log = commands.add_parser("log", parents=[project], help="list recorded changes and execution attempts")
    log.add_argument("node_pos", nargs="?", metavar="NODE", help="same as --node (a Node ID or key)")
    log.add_argument("--node", help="include direct changes and recorded impact/reference/approval associations")
    log.add_argument("--limit", type=int, default=20, help="entries per page, 1..100 (default: %(default)s)")
    log.add_argument("--offset", type=int, default=0, help="entries to skip (default: %(default)s)")
    log.add_argument("--summary", action="store_true",
                     help="replace each entry's operation list and impact Node IDs with counts")
    log.add_argument("--ref", metavar="REF",
                     help="only ChangeSets whose externalRefs hold exactly REF (a ticket such as JIRA-123); "
                          "combines with the other filters")
    history_filter(log)


def add_trace(commands, project):
    trace = commands.add_parser("trace", parents=[project], help="inspect recorded reasons, approvals and impact evidence")
    trace.add_argument("change_set_id", help="a ChangeSet ID (chg_...); the ChangeSets of a Node: inspan log --node KEY")
    trace.add_argument("--reviews", action="store_true", help="include current impact review status (requires a valid model)")
    trace.add_argument("--git", action="store_true", help="append recorded Git links with their current status (requires Git for verification)")
    trace.add_argument("--route", metavar="NODE", help="add one impact candidate's whole recorded route (its hops and Edge IDs)")
    trace.add_argument("--summary", action="store_true",
                       help="replace the operation lists (ChangeSet and request copies) with counts; use diff --summary for files")


def add_diff(commands, project):
    diff = commands.add_parser("diff", parents=[project], help="compare committed before/after snapshots")
    diff.add_argument("change_set_id")
    diff.add_argument("--summary", action="store_true", help="list changed files with their changed JSON Pointers, without values")
    history_filter(diff)


def add_impact_review(commands, project):
    review = commands.add_parser("impact-review", help="track attributed dispositions; does not approve or apply")
    review_commands = review.add_subparsers(dest="review_command", required=True)
    for action, text in (("show", "list recorded reviews and their current/stale state"),
                         ("prepare", "read the current baseline for one impacted Node"),
                         ("record", "append one attributed review from a completed baseline or from flags")):
        sub = review_commands.add_parser(action, parents=[project], help=text)
        if action == "record":
            sub.add_argument("request", type=Path, nargs="?",
                             help="prepared baseline with the assessment added; or give the flags below instead")
            sub.add_argument("--change-set", dest="change_set", metavar="CHANGE_SET",
                             help="flags: the committed ChangeSet whose impact candidate is reviewed")
            sub.add_argument("--node", metavar="NODE", help="flags: the candidate Node (ID or key)")
            sub.add_argument("--disposition", choices=DISPOSITIONS, help="flags: the assessment (addressed needs --follow-up)")
            sub.add_argument("--reason", help="flags: why this disposition")
            sub.add_argument("--actor", help="flags: who assessed; attribution, not approval")
            sub.add_argument("--actor-kind", choices=("human", "agent"), help="flags: whether the actor is a person or an AI agent")
            sub.add_argument("--evidence", nargs=2, action="append", metavar=("REFERENCE", "DESCRIPTION"),
                             help="flags: what was checked and what it showed; repeatable, at least one")
            sub.add_argument("--follow-up", dest="follow_ups", action="append", metavar="CHANGE_SET",
                             help="flags: committed follow-up ChangeSet (addressed needs one); repeatable")
            for scope in ("semantic", "implementation"):
                sub.add_argument(f"--{scope}", choices=VALIDATION_STATES,
                                 help=f"flags: reported {scope} result (default: unverified; passed/failed need evidence)")
                sub.add_argument(f"--{scope}-evidence", nargs=2, action="append", metavar=("REFERENCE", "DESCRIPTION"),
                                 help=f"flags: evidence of the {scope} result; repeatable")
            sub.add_argument("--track-artifacts", action="store_true",
                             help="flags: bind the registered file scope with each file's latest current observation")
        else:
            sub.add_argument("change_set_id")
        if action == "prepare":
            sub.add_argument("node_id")
            sub.add_argument("--track-artifacts", action="store_true", help="bind the registered file scope; attach observation IDs before record")
            sub.add_argument("--out", type=Path, help="new baseline file outside .inspan; add assessment before record")


def add_git(commands, project):
    git = commands.add_parser("git", help="inspect local Git and associate existing commits with completed changes")
    git_commands = git.add_subparsers(dest="git_command", required=True)
    git_commands.add_parser("status", parents=[project], help="read HEAD, branch and worktree state; no Git writes")
    sub = git_commands.add_parser("record", parents=[project],
                                  help="associate a completed ChangeSet with one existing commit and store the link")
    sub.add_argument("change_set_id")
    sub.add_argument("--commit", default="HEAD", help="local commit reference (default: HEAD)")
    sub.add_argument("--actor", required=True, help="attribution supplied by the caller; not an approval")
    sub = git_commands.add_parser("links", parents=[project], help="read recorded links and their current state")
    target = sub.add_mutually_exclusive_group(required=True)
    target.add_argument("change_set_id", nargs="?")
    target.add_argument("--node", help="Node ID: committed ChangeSets that touched it and their recorded links")


def add_artifact_observation(commands, project):
    observations = commands.add_parser("artifact-observation", help="inspect bytes and record their design baseline; does not run tests")
    observation_commands = observations.add_subparsers(dest="observation_command", required=True)
    sub = observation_commands.add_parser("show", parents=[project], help="read the registered file's current and recorded state")
    sub.add_argument("artifact_id")
    sub = observation_commands.add_parser("record", parents=[project],
                                          help="hash the current file bytes and store them as its design baseline")
    sub.add_argument("artifact_ids", nargs="*", metavar="artifact_id",
                     help="Artifact ID; several IDs or a filter below record a batch")
    sub.add_argument("--path", dest="paths", action="append", metavar="GLOB",
                     help="batch: registered paths matching this glob (src/**, **/*.py)")
    sub.add_argument("--state", dest="states", action="append", choices=("unobserved", "changed"),
                     help="batch: files in this observation state (default with --path: both)")
    why = sub.add_mutually_exclusive_group()
    why.add_argument("--impact-review", metavar="IR_ID",
                     help="impact review of the design change that justifies re-observing a file whose design "
                          "context changed and bytes did not; stored on the record")
    why.add_argument("--test-run", metavar="TR_ID",
                     help="a passed, current test run recorded after the file's latest observation (and after a "
                          "commit made outside the session that changed it) that verifies a Node the file is bound "
                          "to; stored on the record")
    why.add_argument("--reason", help="what you inspected, for re-observing a file whose design context changed "
                                      "and bytes did not, or that a commit made outside the session changed; stored "
                                      "on the record; refused in loop mode (LOOP_REASON_REFUSED); under AI decision "
                                      "mode it goes with --ai and --evidence")
    add_ai_decision(sub)


def add_test_run(commands, project):
    runs = commands.add_parser("test-run", help="record a session-reported test run bound to current test-code observations")
    run_commands = runs.add_subparsers(dest="test_run_command", required=True)
    sub = run_commands.add_parser("record", parents=[project],
                                  help="check a run report against the current test-code observations and store it; "
                                       "Core never runs the command")
    sub.add_argument("run", type=Path, help="run report JSON: nodeIds, artifactIds, command, times, exitCode, summary "
                                            "(optional summary.failures: the failed test names, as reported)")
    sub = run_commands.add_parser("show", parents=[project], help="list recorded runs with their freshness")
    sub.add_argument("--change-set")
    sub.add_argument("--node")


def add_change_review(commands, project):
    review = commands.add_parser("change-review",
                                 help="list, show or accept ChangeSets applied under deferred review "
                                      "(approval.deferReview); accepting is a person's own step")
    review_commands = review.add_subparsers(dest="change_review_command", required=True)
    sub = review_commands.add_parser("list", parents=[project],
                                     help="deferred ChangeSets still open, oldest first, with why and how to roll back")
    sub.add_argument("--all", action="store_true", help="also list the accepted and reverted ones")
    sub.add_argument("--format", choices=("json", "text"), default="json", help="JSON (default) or text")
    sub = review_commands.add_parser("show", parents=[project], help="one deferred ChangeSet: review state, reasons, "
                                                                      "rollback availability")
    sub.add_argument("change_set_id")
    sub = review_commands.add_parser("accept", parents=[project],
                                     help="record a person's review that keeps deferred ChangeSets (asks 'yes N' at a "
                                          "terminal); not an approval, and a host AI never runs it")
    sub.add_argument("change_set_ids", nargs="+", metavar="change_set_id")
    who = sub.add_mutually_exclusive_group(required=True)
    who.add_argument("--by", help="the reviewer's name, recorded as reviewedBy")
    who.add_argument("--ai", metavar="NAME",
                     help="AI decision mode only (config ai-decides on): the AI's ai:<name> (a bare name is taken as "
                          "ai:<name>); records reviewedVia "
                          "ai_decision with --reason and --evidence (AI_DECIDES_OFF otherwise)")
    sub.add_argument("--reason", help="what the reviewer checked (optional; required with --ai)")
    sub.add_argument("--evidence", nargs=2, action="append", metavar=("REFERENCE", "DESCRIPTION"),
                     help="with --ai: what was checked and what it showed; repeatable, at least one")
    sub.add_argument("--non-interactive", action="store_true",
                     help="a person's unattended run without a terminal (e.g. CI); marks reviewedVia non_interactive. "
                          "A host AI never passes it")


def add_decisions(commands, project):
    sub = commands.add_parser("decisions", parents=[project],
                              help="list the decisions an AI made under AI decision mode (approvals, conflicts, "
                                   "questions, change reviews, impact reviews) with reason, evidence and how to "
                                   "override each; read-only. `decisions ack` is the person's acknowledgement")
    sub.add_argument("--since", metavar="ID|TIME", help="only the decisions after this decisionId or RFC 3339 time")
    sub.add_argument("--format", choices=("json", "text"), default="json", help="JSON (default) or text")
    acks = sub.add_subparsers(dest="decisions_command", metavar="ack")
    ack = acks.add_parser("ack", parents=[project],
                          help="record that the person has seen the decisions up to --through (asks 'yes N' at a "
                               "terminal); it only shortens open-items decisions, and a host AI never runs it")
    ack.add_argument("--through", required=True, metavar="DECISION_ID", help="the newest decisionId acknowledged")
    ack.add_argument("--by", required=True, help="the person's name (never an ai: name)")
    ack.add_argument("--non-interactive", action="store_true",
                     help="a person's unattended run without a terminal; marks acknowledgedVia non_interactive. A host "
                          "AI never passes it")


def add_important(commands, project):
    sub = commands.add_parser("important", parents=[project],
                              help="list every value marked important (x-important) with its history: marked, kept "
                                   "instead of changed, changed or removed with a person's approval; read-only. "
                                   "`important keep` records that a value was kept")
    sub.add_argument("--node", metavar="KEY", help="only this Node's values (an ID or key), with the ones no longer "
                                                   "marked")
    sub.add_argument("--unresolved", action="store_true",
                     help="only the values that were kept and wait for the person's decision")
    sub.add_argument("--format", choices=("json", "text"), default=None,
                     help="JSON (default) or text; important keep prints text unless --format json")
    keeps = sub.add_subparsers(dest="important_command", metavar="keep")
    keep = keeps.add_parser("keep", parents=[project],
                            help="record that the value at --path of KEY was kept instead of changed: by a session "
                                 "or an AI a request asked to change it (--asked, --reason; the person decides), or by "
                                 "the person (--by NAME, their words in --reason); it changes nothing in the model")
    keep.add_argument("key", metavar="KEY", help="the Node (an ID or key)")
    keep.add_argument("--path", required=True, help="the x-important entry's path, e.g. /content/parameters/0/value")
    keep.add_argument("--value", metavar="JSON", help="the entry's value (JSON, or plain text): required when several "
                                                     "entries share --path (one per element of an array)")
    who = keep.add_mutually_exclusive_group()
    who.add_argument("--ai", metavar="NAME", help="the AI that kept it (ai:<name>, or a bare name); without --ai or "
                                                  "--by the record names the session")
    who.add_argument("--by", metavar="NAME", help="the person who said to keep it (never an ai: name)")
    keep.add_argument("--asked", metavar="WORDS",
                      help="what the request asked, in the requester's words (required unless --by)")
    keep.add_argument("--reason", required=True, metavar="WORDS",
                      help="why it was kept; with --by, the person's own words")
    keep.add_argument("--requested", metavar="JSON", help="the value the request asked for (JSON, or plain text)")
    keep.add_argument("--ref", action="append", metavar="REF",
                      help="a ticket or request this answers (repeatable; no whitespace, at most 200 characters)")
    # SUPPRESS: given before `keep` (inspan important --format text keep ...) it stays as given there.
    keep.add_argument("--format", choices=("json", "text"), default=argparse.SUPPRESS,
                      help="text (default: the record in one line, and the person's keep line while it waits) or "
                           "JSON (the whole record), before keep or after it")


def add_export(commands, project):
    sub = commands.add_parser("export", parents=[project],
                              help="print the current Nodes, Edges and Views as JSON Lines for a search index or RAG "
                                   "store, ending in a cursor line; --since CURSOR prints only what changed after it, "
                                   "with delete and erase tombstones; read-only")
    sub.add_argument("--since", metavar="CURSOR",
                     help="the cursor of an earlier export (a committed transaction or erasure ID): only the records "
                          "written after it, in their current state (UNKNOWN_CURSOR otherwise)")
    sub.add_argument("--entity", default="node,edge,view", metavar="KINDS",
                     help="comma-separated kinds: node, edge, view (default: %(default)s)")
    sub.add_argument("--out", type=Path, help="write the JSON Lines to this new file outside .inspan; stdout then "
                                              "prints only the cursor line")


PARSERS = {'log': add_log, 'trace': add_trace, 'diff': add_diff, 'export': add_export, 'impact-review': add_impact_review, 'git': add_git,
           'artifact-observation': add_artifact_observation, 'test-run': add_test_run,
           'change-review': add_change_review, 'decisions': add_decisions, 'important': add_important}


def _queue_item_next(item, project, project_arg):
    """The commands of one open deferred ChangeSet: accept it, or roll it back (prepare, then a person applies)."""
    from ..code.drift import project_option
    from .common import shown_path
    change_id = item['changeSetId']
    prepared = shown_path(project.parent / 'design' / f"rollback-{change_id[4:12]}.prepared.json")
    lines = [shlex.join(['inspan', 'change-review', 'accept', change_id, '--by', '<your name>']) + project_option(project_arg)]
    rollback = item.get('rollback') or {}
    if rollback.get('state') == 'available':
        lines += [shlex.join(['inspan', 'rollback', change_id, '--reason', '<why>', '--out', prepared])
                  + project_option(project_arg),
                  shlex.join(['inspan', 'apply', prepared, '--approve']) + project_option(project_arg)]
    return lines


def change_review_text(result):
    """`change-review list --format text`: the queue, each item with its reasons and commands."""
    if not result['enabled'] and not result['items']:
        return "Deferred review is off (config approval.deferReview is absent): nothing waits for a review.\n"
    head = f"Deferred review: {result['open']} open" + (f" of at most {result['maxOpen']}" if result['maxOpen'] else '')
    lines = [head + ('' if result['enabled'] else ' (deferred review is off now)')]
    for item in result['items']:
        review, rollback = item['review'], item.get('rollback') or {}
        lines.append('')
        lines.append(f"{item['changeSetId']} [{review['state']}] {item['appliedAt']} {item['summary']}".rstrip())
        lines.append(f"  {item['operationCount']} operation(s), {item['impactCount']} impact candidate(s)")
        lines += [f"  why: {rule['message']}" for rule in item['requiredBy']]
        if review['state'] == 'accepted':
            lines.append(f"  accepted by {review['record']['reviewedBy']} at {review['record']['reviewedAt']} "
                         f"({review['record']['reviewedVia']})")
        if rollback.get('state') == 'blocked':
            lines.append(f"  rollback: roll back {', '.join(rollback['blockedBy'])} first (later changes wrote the same "
                         "records)")
        elif rollback.get('state') == 'unavailable':
            lines.append(f"  rollback: unavailable ({rollback['reason']})")
        lines += [f"  {line}" for line in item.get('next', ())]
    if result['items']:
        lines += ['', 'Rolling a design change back does not roll back code written for it.']
    return '\n'.join(lines) + '\n'


def run_change_review(args, project):
    from ..core.change_review import deferred_queue, record_change_review
    from .apply import interactive, no_terminal
    if args.change_review_command == 'accept' and getattr(args, 'ai', None) is not None:
        from ..core.ai_decisions import check_actor, decision_text, evidence_items
        if args.non_interactive:
            raise CLIError("INVALID_INPUT", "--ai records an AI's review; --non-interactive is a person's unattended run")
        return record_change_review(project, args.change_set_ids, by=check_actor(args.ai), via='ai_decision',
                                    reason=decision_text(args.reason, '--reason (why the AI accepts it)'),
                                    evidence=evidence_items(args.evidence))
    if args.change_review_command == 'accept':
        if getattr(args, 'evidence', None):
            raise CLIError("INVALID_INPUT", "--evidence goes with --ai (an AI's review)")
        if args.non_interactive:
            via = 'non_interactive'
        elif interactive():
            via = 'interactive_tty'
        else:
            raise CLIError("NON_INTERACTIVE_REVIEW",
                           no_terminal() + ", so nothing was recorded: ask the person to run "
                           + shlex.join(['inspan', 'change-review', 'accept', *args.change_set_ids, '--by', '<their name>'])
                           + " in their own terminal, or to accept it in inspan gui")
        if via == 'interactive_tty':
            queue = {item['changeSetId']: item for item in deferred_queue(project)['items']}
            shown = [f"Accept {len(args.change_set_ids)} ChangeSet(s) applied under deferred review?"]
            for change_id in args.change_set_ids:
                item = queue.get(change_id)
                shown.append(f"  {change_id}: " + (f"{item['summary']} ({item['operationCount']} operation(s), "
                                                   f"{item['impactCount']} impact candidate(s))" if item else
                                                   'not an open deferred ChangeSet (Core refuses it)'))
                shown += [f"    why: {rule['message']}" for rule in (item or {}).get('requiredBy', ())]
            token = f"yes {len(args.change_set_ids)}"
            shown.append(f"Type '{token}' to accept; anything else aborts: ")
            sys.stderr.write('\n'.join(shown))
            sys.stderr.flush()
            if sys.stdin.readline().strip() != token:
                raise CLIError("REVIEW_NOT_CONFIRMED", f"accepting requires typing '{token}'; nothing was recorded")
        return record_change_review(project, args.change_set_ids, by=args.by, via=via, reason=args.reason)
    if args.change_review_command == 'list':
        result = deferred_queue(project, include_closed=args.all)
        for item in result['items']:
            if item['review']['state'] == 'open':
                item['next'] = _queue_item_next(item, project, args.project)
        return change_review_text(result) if args.format == 'text' else result
    result = deferred_queue(project, include_closed=True)
    found = next((item for item in result['items'] if item['changeSetId'] == args.change_set_id), None)
    if found is None:
        with project_access(project, mode='read'):
            history = HistoryQuery(project)
            if not history.has_change_set(args.change_set_id):
                raise HistoryError('UNKNOWN_CHANGESET', f'unknown ChangeSet: {args.change_set_id}')
        raise CLIError("NOT_DEFERRED", f"{args.change_set_id} was not applied under deferred review")
    if found['review']['state'] == 'open':
        found['next'] = _queue_item_next(found, project, args.project)
    return {'kind': 'change_review', 'enabled': result['enabled'], 'open': result['open'],
            'maxOpen': result['maxOpen'], **found}


def important_waiting_lines(waiting):
    """The text of the values marked important that were kept and wait for the person: the choice, then the line that
    keeps it and the one that records their yes to the change (or how to prepare it)."""
    from ..core.important_kept import person_line
    if not waiting:
        return []
    lines = [f"Important values kept, waiting for the person's decision: {len(waiting)} (only the person decides; ask "
             "them the choice)"]
    for row in waiting:
        latest = row['latest']
        lines.append(f"  - {row['choice']}; kept by {latest['keptBy']} at {latest['keptAt']}"
                     + (f" ({', '.join(latest['refs'])})" if latest.get('refs') else ''))
        if latest.get('asked'):
            lines.append(f"    asked: {latest['asked']}")
        lines.append(f"    keep: {person_line(row['keepArgv'])}")
        if row.get('personArgv'):
            lines.append(f"    change, on their yes: {person_line(row['personArgv'])}, then "
                         f"{shlex.join(row['applyArgv'])}")
        else:
            lines.append(f"    change: {row['changeHow']}")
    return lines


LAG_BUDGET_MS = 3000  # the design-lag check a record adds; past it the record says nothing of lag


def observation_lag(project, artifact_ids):
    """{status, nodes, note} when a Node the recorded files are bound to has design lag (design_lag.vanished), else
    None: an observation, its reason, AI decision, impact review or test run never clears lag, and the note says so.
    Read-only; a check that fails or runs out of time adds nothing."""
    from ..code.design_lag import vanished  # late: only a record that wrote an observation reads Git
    from ..core.apply_engine import check_documents
    from ..core.model_store import read_snapshot
    if not artifact_ids:
        return None
    try:
        with project_access(project, mode='read') as root:
            snapshot = read_snapshot(root)
            query, _ = check_documents(snapshot)
            bound = {b['nodeId'] for aid in artifact_ids for b in (query.artifacts.get(aid) or {}).get('bindings', ())}
            found = vanished(root, query, nodes=bound, budget_ms=LAG_BUDGET_MS) if bound else None
            if found:
                from ..core.migration import effective, split_lag
                found['items'], _ = split_lag(found['items'], query, effective(root, snapshot))
    except Exception:  # noqa: BLE001 - the record is written; this line is advice
        return None
    if not found or not found['items']:
        return None
    nodes = [{'key': row['key'] or row['nodeId'], 'terms': [term['term'] for term in row['terms']]}
             for row in found['items']]
    keys = ', '.join(node['key'] for node in nodes)
    return {'status': found['status'], 'nodes': nodes,
            'note': f"this observation does not clear lag on {keys}: revise the Node by Proposal, or add "
                    "content.x-notInCode [{term, why}] by Proposal"}


def decisions_text(result):
    """`decisions --format text`: the important values kept and waiting for the person first, then one block per AI
    decision."""
    waiting = important_waiting_lines(result['importantKept']['values'])
    if result['importantKept'].get('error'):
        error = result['importantKept']['error']
        waiting = [f"Important values kept: not read ({error['code']}: {error['message']})"]
    head = '\n'.join(waiting) + '\n' + ('\n' if waiting else '')
    if not result['items']:
        return (head if waiting else '') + (f"No AI decision{' after ' + result['since'] if result['since'] else ''} "
                                            f"(decider {result['decider']}, effective {result['effective']}).\n")
    if waiting:
        return head + decisions_text({**result, 'importantKept': {'unresolved': 0, 'values': []}})
    lines = [f"AI decisions: {result['count']}" + (f" after {result['since']}" if result['since'] else '')
             + f" (decider {result['decider']}, effective {result['effective']}; {result['unacknowledged']} not "
               "acknowledged)"]
    if result.get('reportLine'):
        lines.append(f"Report (one line): {result['reportLine']}")
    for item in result['items']:
        subject = ', '.join(f'{key} {value}' for key, value in item['subject'].items())
        flag = ', important' if item.get('important') else ''
        actor = f"by {item['decidedBy']}" if item.get('decidedBy') else 'applied without approval (decider ai)'
        lines += ['', f"{item['decisionId']} [{item['kind']}, {item['state']}{flag}] {item['decidedAt']} {actor}",
                  f"  {subject}", f"  decision: {item['decision']}"]
        if item.get('line'):
            lines.append("  " + item['line'])
        if item.get('important'):
            from .apply import important_said
            lines.append(f"  IMPORTANT_CHANGE: {important_said(item.get('importantChanges') or [])}")
        lines += [f"  design kept {kept['key'] or kept['nodeId']}: {kept['term']}{(' → ' + kept['now']) if kept.get('now') else ''} — {kept['why']}"
                  for kept in item.get('designKept') or ()]
        if item['reason']:
            lines.append(f"  reason: {item['reason']}")
        lines += [f"  evidence: {entry['reference']}: {entry['description']}" for entry in item['evidence']]
        lines.append(f"  override: {shlex.join(item['overrideArgv'])}")
    return '\n'.join(lines) + '\n'


def run_decisions(args, project):
    from ..core.ai_decisions import decision_feed, record_ack
    from .apply import interactive, no_terminal
    if args.decisions_command != 'ack':
        result = decision_feed(project, since=args.since, project_arg=getattr(args, 'project', None))
        return decisions_text(result) if args.format == 'text' else result
    if args.since is not None or args.format != 'json':
        raise CLIError("INVALID_INPUT", "--since and --format go with inspan decisions, not decisions ack")
    if args.non_interactive:
        via = 'non_interactive'
    elif interactive():
        via = 'interactive_tty'
    else:
        raise CLIError("NON_INTERACTIVE_REVIEW",
                       no_terminal() + ", so nothing was recorded: acknowledging AI decisions is the person's: "
                       "ask them to run " + shlex.join(['inspan', 'decisions', 'ack', '--through', args.through, '--by',
                                                       '<their name>']) + " in their own terminal")
    if via == 'interactive_tty':
        feed = decision_feed(project)
        ids = [item['decisionId'] for item in feed['items']]
        shown = ids[:ids.index(args.through) + 1] if args.through in ids else []
        token = f"yes {len(shown)}"
        sys.stderr.write('\n'.join([f"Acknowledge {len(shown)} AI decision(s) through {args.through}?",
                                    *(f"  {item['decisionId']} {item['kind']} by {item['decidedBy']}: "
                                      f"{item['decision']}" for item in feed['items'][:len(shown)]),
                                    f"Type '{token}' to acknowledge; anything else aborts: "]))
        sys.stderr.flush()
        if sys.stdin.readline().strip() != token:
            raise CLIError("REVIEW_NOT_CONFIRMED", f"acknowledging requires typing '{token}'; nothing was recorded")
    return record_ack(project, args.through, by=args.by, via=via)


def run_important(args, project):
    """`inspan important` (the view, json or text) and `inspan important keep` (one record)."""
    from ..core.ai_decisions import normalize_actor
    from ..core.important_kept import ANY, SESSION, important_text, important_values, keep_value
    from .apply import interactive
    project_arg = getattr(args, 'project', None)
    if args.important_command != 'keep':
        result = important_values(project, node=args.node, only_unresolved=args.unresolved, project_arg=project_arg)
        return important_text(result) if args.format == 'text' else result
    # keep prints its one or two lines unless --format json asks for the whole record.
    if args.node is not None or args.unresolved:
        raise CLIError("INVALID_INPUT", "--node and --unresolved go with inspan important, not important keep")
    if args.by is not None:
        name = args.by.strip()
        if not name or len(name) > 200 or name.lower().startswith('ai:') or name == SESSION:
            raise CLIError("INVALID_INPUT", "--by names the person who said to keep it (at most 200 characters), never "
                                            "an ai: name; an AI keeps it with --ai; nothing was recorded")
        kept_by, kind = name, 'person'
    elif args.ai is not None:
        try:
            kept_by, kind = normalize_actor(args.ai), 'ai'
        except ValueError as exc:
            raise CLIError("INVALID_INPUT", f"{exc}; nothing was recorded") from exc
    else:
        kept_by, kind = SESSION, 'session'
    requested, has_requested = None, args.requested is not None
    if has_requested:
        requested = _json_or_text(args.requested)
    for ref in args.ref or ():
        if not ref or len(ref) > 200 or any(char.isspace() for char in ref):
            raise CLIError("INVALID_INPUT", f"--ref takes a ticket or link without whitespace, at most 200 characters: "
                                            f"{ref!r}; nothing was recorded")
    if len(set(args.ref or ())) > 20:
        raise CLIError("INVALID_INPUT", "--ref is given at most 20 times; nothing was recorded")
    result = keep_value(project, args.key, args.path, kept_by=kept_by, kind=kind, reason=args.reason,
                        asked=args.asked, requested=requested, has_requested=has_requested, refs=args.ref or (),
                        terminal=interactive() if kind == 'person' else None,
                        value=ANY if args.value is None else _json_or_text(args.value))
    return result if args.format == 'json' else keep_text(result)


def keep_text(result):
    """`important keep` (text, its default): the record in one line, and what waits for the person when it is open."""
    from ..core.important_kept import person_line
    record = result['record']
    lines = [f"important keep: {result['status']} {record['id']}: {record.get('key') or record['nodeId']} "
             f"{record['path']} kept by {record['keptBy']} ({record['state']})"]
    waiting = record.get('waiting') or {}
    if record['state'] == 'unresolved' and waiting.get('keepArgv'):
        lines.append(f"  the person decides; to keep it, with their name and words: {person_line(waiting['keepArgv'])}")
    return '\n'.join(lines) + '\n'



def _json_or_text(text):
    """A JSON value, or the text itself when it is not JSON."""
    try:
        return json.loads(text)
    except ValueError:
        return text


def run_export(args, project):
    """`inspan export`: JSON Lines on stdout, or in --out with only the cursor line (and outputPath) on stdout."""
    from ..core.export import encode_lines, export_events
    from .common import write_output_bytes
    if args.out is not None:
        precheck_outputs((args.out,), project)
    lines = export_events(project, since=args.since,
                          entities=[kind.strip() for kind in args.entity.split(',') if kind.strip()])
    data = encode_lines(lines)
    if args.out is None:
        return data.decode('utf-8')
    try:
        write_output_bytes(args.out, data, project)
    except (OSError, ValueError) as exc:  # StoreError is a ValueError
        raise CLIError("OUTPUT_WRITE_FAILED", str(exc)) from exc
    return encode_lines([{**lines[-1], 'outputPath': str(args.out.expanduser().absolute())}]).decode('utf-8')


REVIEW_FLAGS = (("change_set", "--change-set"), ("node", "--node"), ("disposition", "--disposition"),
                ("reason", "--reason"), ("actor", "--actor"), ("actor_kind", "--actor-kind"), ("evidence", "--evidence"),
                ("follow_ups", "--follow-up"), ("semantic", "--semantic"), ("semantic_evidence", "--semantic-evidence"),
                ("implementation", "--implementation"), ("implementation_evidence", "--implementation-evidence"),
                ("track_artifacts", "--track-artifacts"))
REVIEW_REQUIRED = ("--change-set", "--node", "--disposition", "--reason", "--actor", "--actor-kind", "--evidence")


def review_actor(project, kind, name):
    """(kind, name) of an impact review's actor (ai_decisions.review_actor): under AI decision mode an agent's review
    is recorded under ai:<name> (a bare name is taken), so `inspan decisions` lists it; INVALID_INPUT otherwise."""
    from ..core.ai_decisions import project_decider, review_actor as normalized
    decider = project_decider(project)  # STORE_BUSY and store errors pass through as they are
    try:
        return normalized(kind, name, decider)
    except ValueError as exc:
        raise CLIError("INVALID_INPUT", "under AI decision mode an agent's review is recorded under --actor "
                                        f"ai:<name>: {exc}; nothing was recorded") from exc


def review_flags(args):
    """The `impact-review record` flags given, in REVIEW_FLAGS order."""
    return [flag for name, flag in REVIEW_FLAGS if getattr(args, name) not in (None, False, [])]


def review_assessment(args, project=None):
    """The `assessment` object of an impact-review request, from `impact-review record` flags (schema-checked by Core).
    With `project`, the actor goes through review_actor (an ai: --actor without --actor-kind is an agent's)."""
    if args.actor_kind is None and isinstance(args.actor, str) and args.actor.strip().lower().startswith('ai:'):
        args.actor_kind = 'agent'  # an ai: name is an agent's
    missing = [flag for name, flag in REVIEW_FLAGS if flag in REVIEW_REQUIRED and getattr(args, name) in (None, [])]
    if missing:
        raise CLIError("INVALID_INPUT", "impact-review record takes a completed baseline file (impact-review prepare --out, "
                                        "with assessment added) or these flags: " + ", ".join(REVIEW_REQUIRED)
                                        + "; missing " + ", ".join(missing))

    def evidence(pairs):
        return [{"reference": reference, "description": description} for reference, description in pairs or ()]

    # open-items' one-line `record` leaves these to the reviewer: a value still a placeholder records nothing.
    given = [args.reason, args.actor, *(value for pair in args.evidence or () for value in pair)]
    left = sorted({value.strip() for value in given if isinstance(value, str)} & set(OPEN_ITEMS_PLACEHOLDERS.values()))
    if left:
        raise CLIError("INVALID_INPUT", "replace the placeholder " + ", ".join(left)
                                        + " with what you assessed; nothing was recorded")
    if project is not None:
        args.actor_kind, args.actor = review_actor(project, args.actor_kind, args.actor)
    return {"actor": {"kind": args.actor_kind, "name": args.actor}, "disposition": args.disposition,
            "reason": args.reason, "evidence": evidence(args.evidence),
            "followUpChangeSetIds": list(args.follow_ups or ()),
            "validation": {scope: {"status": getattr(args, scope) or "unverified",
                                   "evidence": evidence(getattr(args, f"{scope}_evidence"))}
                           for scope in ("semantic", "implementation")}}


def logged_kept(project, history, node_id, entity):
    """`log`'s `importantKept`: the records that a value marked important was kept instead of changed (of `node_id`
    when given), newest first, each with its state; none for an --entity other than node. The caller holds the read
    gate. ({importantKeptError}, []) when the records cannot be read (the ChangeSets are listed still)."""
    from ..core.apply_engine import ApplyError
    from ..core.important_kept import CODE, brief, kept_records
    from ..core.model_store import read_snapshot
    if entity not in (None, 'node'):
        return None, []
    try:
        found = [record for record in kept_records(project, read_snapshot(project), history)
                 if node_id is None or record['nodeId'] == node_id]
    except ApplyError as exc:
        if exc.code != CODE:
            raise
        return exc.as_dict(), []
    return None, [{**{key: record[key] for key in ('nodeId', 'key', 'path', 'value', 'why')}, **brief(record)}
                  for record in reversed(found)]


def unknown_history_target(project, history, entity, target_id):
    """NotFoundError when an --entity/--target (or --node) ID is in no recorded change and not in the model.

    An ID that only history knows (a deleted Edge, an erased Node) is still a valid filter, and an
    empty result for a live record just means nothing recorded touched it.
    """
    if target_id is None or entity == 'config' or history.list_changes(entity=entity, target_id=target_id,
                                                                     limit=1)['total']:
        return
    query = ModelQuery(project)
    table = {'node': query.nodes, 'edge': query.edges, 'view': query.views, 'artifact': query.artifacts,
             'trash': query.trash}[entity]
    if target_id in table or (entity == 'edge' and target_id in query.detached) or query.partition.find(entity, target_id):
        return
    raise NotFoundError(f'unknown {entity} {target_id}: not in the current model or in any recorded change')


def run(args):
    command = args.command
    project = find_project(getattr(args, "project", None))
    status = 0
    if command == "change-review":
        return run_change_review(args, project), 0
    if command == "decisions":
        return run_decisions(args, project), 0
    if command == "important":
        return run_important(args, project), 0
    if command == "export":
        return run_export(args, project), 0
    if command == "impact-review":
        if args.review_command == "show":
            result = get_impact_reviews(project, args.change_set_id)
        elif args.review_command == "prepare":
            result = prepare_impact_review(project, args.change_set_id, args.node_id, track_artifacts=args.track_artifacts)
        else:
            given = review_flags(args)
            if args.request is not None:
                if given:
                    raise CLIError("INVALID_INPUT", "give the review as a completed baseline file or as flags, not both "
                                                    f"(file {args.request} and {', '.join(given)})")
                request = load_object(args.request)
                assessment = request.get('assessment') if isinstance(request, dict) else None
                actor = assessment.get('actor') if isinstance(assessment, dict) else None
                if isinstance(actor, dict) and isinstance(actor.get('name'), str):
                    kind, actor['name'] = review_actor(project, actor.get('kind'), actor['name'])
                    if kind is not None:
                        actor['kind'] = kind
                result = record_impact_review(project, request)
            else:
                result = assess_impact(project, args.change_set, node_ref(project, args.node),
                                       review_assessment(args, project), track_artifacts=args.track_artifacts)
    elif command == "git":
        if args.git_command == "status":
            result = get_git_status(project)
        elif args.git_command == "record":
            result = record_git_link(project, args.change_set_id, args.commit, actor=args.actor)
        elif args.node:
            result = get_node_git_links(project, args.node)
        else:
            result = get_git_links(project, args.change_set_id)
    elif command == "test-run":
        if args.test_run_command == "record":
            result = record_test_run(project, load_object(args.run))
        else:
            result = list_test_runs(project, args.change_set, node_ref(project, args.node))
            if args.change_set is not None and not result['items']:
                with project_access(project, mode='read'):
                    history = HistoryQuery(project)
                    if not history.has_change_set(args.change_set):
                        raise HistoryError('UNKNOWN_CHANGESET', f'unknown ChangeSet: {args.change_set}')
    elif command == "artifact-observation":
        if args.observation_command == "show":
            result = get_artifact_status(project, args.artifact_id)
        elif len(args.artifact_ids) == 1 and not args.paths and not args.states:
            decided = ai_acknowledgement(project, args)
            loop_reason_refused(project, args)
            result = record_artifact_observation(project, args.artifact_ids[0], outside=committed_outside,
                                                 impact_review=args.impact_review,
                                                 reason=None if decided else args.reason,
                                                 test_run=test_run_arg(args), ai_decision=decided)
        else:
            decided = ai_acknowledgement(project, args)
            loop_reason_refused(project, args)
            result = record_artifact_observations(project, args.artifact_ids, outside=committed_outside,
                                                  paths=args.paths, states=args.states,
                                                  impact_review=args.impact_review,
                                                  reason=None if decided else args.reason,
                                                  test_run=test_run_arg(args), ai_decision=decided)
            status = 0 if result['status'] == 'recorded' else 1
        if args.observation_command == "record":
            recorded = ([row['artifactId'] for row in result['results'] if row['status'] == 'recorded']
                        if 'results' in result else [args.artifact_ids[0]] if result['status'] == 'recorded' else [])
            lag = observation_lag(project, recorded)
            if lag:
                result['designLag'] = lag
    else:
        with project_access(project, mode='read'):
            history = HistoryQuery(project)
            if command == "log":
                node, given = node_ref(project, args.node), node_ref(project, args.node_pos)
                if node is not None and given is not None and node != given:
                    raise CLIError("INVALID_INPUT", "NODE and --node name different Nodes; give the Node once")
                node = node if node is not None else given
                result = history.list_changes(node_id=node, entity=args.entity, target_id=args.target,
                                              limit=args.limit, offset=args.offset, summary=args.summary,
                                              ref=args.ref)
                if not result['total']:
                    unknown_history_target(project, history, 'node' if node else args.entity, node or args.target)
                error, kept = logged_kept(project, history, node if node is not None else
                                          args.target if args.entity == 'node' else None, args.entity)
                if kept:
                    result['importantKept'] = kept
                if error:
                    result['importantKeptError'] = error
            elif command == "trace":
                with node_given(project, args.change_set_id):
                    result = history.trace(args.change_set_id, route=args.route, summary=args.summary)
                if args.reviews:
                    result['impactReviews'] = get_impact_reviews(project, args.change_set_id)
                if args.git:
                    result['gitLinks'] = summarize_git_links(get_git_links(project, args.change_set_id))
            else:
                with node_given(project, args.change_set_id):
                    result = history.diff(args.change_set_id, entity=args.entity, target_id=args.target,
                                          summary=args.summary)
                if not result['files'] and result['available']:
                    unknown_history_target(project, history, args.entity, args.target)
    return finish(args, project, result, status)
