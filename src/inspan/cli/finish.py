"""`inspan finish`: link, observe, record the test run, review and check the code of one committed ChangeSet in two
calls around the session's own test run.

The first call registers and binds the code files written for the ChangeSet (the implementation-check draft, with
`--bind PATH=KEY` where more than one Node can be meant; a Node the ChangeSet did not touch takes the binding as a
code-only fix, `forNodes`), observes the files of this change (those under the Nodes it changed, the files it bound,
an impact candidate's file whose bytes changed, and the test code of the run; a file nobody edited under the changed
design is listed as `unedited` info and left unobserved unless `--reason` is given, and unedited test code of the run
is observed with TEST_CODE_REASON) and writes a token
(`design/finish-<chg8>.json`) with the observations and the time. Suggested Edges near the change never stop it
and deciding them is optional (EDGES_OPTIONAL): they are listed as deferred, and `--confirm-edge`/`--reject-edge`
(on either call) decide one in a Proposal of its own. Under AI decision mode `--ai`, `--reason` and `--evidence`
beside them are the AI decision that approves it, so it is applied in that call; without an AI decision a request
that needs approval waits for the person while finish goes on. An Edge request of this change approved after an
earlier stop is applied by the next finish call, with or without the flags. The session then runs its tests in
its own shell: Core never runs them. The
second call (`--ran EXIT -- ARGV`) checks that every observed file is unchanged, records the run between the
token's time and now (`session_reported`; no run when no test code verifies the change: `not_recorded`), records the
reviews it is given (`--review`, attributed to an agent, observing the candidate's unedited files with the review's
reason first) and reports the gate of this change's scope apart from the project's. Every write goes through the
Core paths of `change`, `artifact-observation record`, `test-run record` and `impact-review record`, with their
checks; an approval the bind Proposal needs stops it (exit 4).
"""

from datetime import datetime, timezone
import hashlib
from pathlib import Path
import os
import re
import shlex
from types import SimpleNamespace

from ..core.apply_engine import ApplyError, check_documents
from ..core.ai_decisions import EVIDENCE_MOST
from ..core.approval import CONFORMING
from ..core.artifact_observation import (AI_DECISION_WORDS, REASON_LIMIT, REASON_PLACEHOLDER, ArtifactObservationError,
                                         authored_scope, carry_observations,
                                         check_observation_reason, edge_decisions, fix_scope, implementation_layers,
                                         observation_records, observation_status, observe_change_set,
                                         record_artifact_observations, unedited_design_change)
from ..core.history import HistoryError, HistoryQuery
from ..core.impact_review import DISPOSITIONS, ReviewStatus, assess_impact
from ..intake.ledger import reverted_change_sets
from ..core.model_store import document_hash, project_access, read_snapshot
from ..core.project import MANAGED_GATE, find_project
from ..code.drift import code_role, project_option, proposal_draft
from ..code.implementation_check import implementation_check, managed_settings, rename_fields, rename_label
from ..code.test_runs import (TestRunError, coverage_fresh, observations_fresh, parse_counts, prepare_test_coverage,
                              record_test_run, run_targets, runs_from)
from ..report.open_items import RECORD_PLACEHOLDERS, approval_mode, docs_line, gate, lag_line, open_items
from ..report.scope_gate import attribute, lag_bound, scope_gate, work_scope
from ..intake.ledger_sources import ledger_questions
from .apply import (AI_DECIDE_WORDS, AI_NAME, CHANGE_APPROVAL, OBSERVE_INCOMPLETE, ai_approve_argv, decision_path,
                    pending_approval, run_change, run as apply_run)
from .check import draft_files
from .common import (HANDLED_ERRORS, CLIError, add_ai_decision, ai_acknowledgement, ai_decides, encode_json, in_loop_mode, load_object,
                     loop_reason_refused, node_ref, reason_words, replace_output_bytes, shown_path, test_run_arg,
                     write_output_bytes)
from ..code.outside_commits import OUTSIDE_NOTE, OUTSIDE_NOTE_AI, OUTSIDE_NOTE_LOOP, committed_outside

# The loop gate (open-items --fail-on loop): the categories a finish or fix judges its own work by (scopeGate) and
# reports for the project (projectGate). `tests` and `edits` are in it: a failed run of a Node of the work, or a hand
# edit of its Node file, keeps the finish from done. The merge gate (project.MERGE_GATE) is CI's, not a finish's.
GATE = tuple(MANAGED_GATE.split(','))
TEST_OUT = 'design/test.out'  # where the printed template sends the test output
TEST_PLACEHOLDER = '<your test command>'
EDGE_STATES = {'--confirm-edge': 'confirmed', '--reject-edge': 'rejected'}
REVIEW_DISPOSITIONS = tuple(d for d in DISPOSITIONS if d != 'addressed')  # addressed needs a follow-up ChangeSet


def add_finish(commands, project):
    sub = commands.add_parser(
        "finish", parents=[project],
        help="link and observe the code of a committed ChangeSet, then (--ran) record your test run, reviews and the "
             "gate of this change's scope; never runs tests")
    sub.add_argument("change_set_id")
    sub.add_argument("argv", nargs="*", metavar="-- TEST_COMMAND",
                     help="with --ran, after --: the test command you ran (recorded, never run)")
    first = sub.add_argument_group("first call (before your tests)",
                                   "--reason, --ai and --evidence also go on the --ran call, beside --confirm-edge or "
                                   "--reject-edge only (the Edge decision's AI decision)")
    first.add_argument("--bind", action="append", metavar="PATH=KEY",
                       help="bind a code file written for this ChangeSet to the Node (key or ID) it was written for; "
                            "needed where the draft can mean more than one Node; an unregistered file no commit of "
                            "the work changed (a test another session wrote) is registered as named; a Node this "
                            "ChangeSet did not touch (an implementation-layer Node whose design the edited file "
                            "follows) is bound as a code-only fix; any other Node only with this call's AI decision "
                            "(--ai, reviewed and approved by it; refused with nextArgv otherwise) (repeatable)")
    first.add_argument("--file", dest="files", action="append", metavar="PATH",
                       help="as implementation-check --file: the draft takes only the files named (repeatable)")
    first.add_argument("--include-change", dest="include_changes", action="append", metavar="CHG",
                       help="freeze another committed ChangeSet in this test execution's scope before the tests "
                            "(repeatable); all changed live Nodes need confirmed test bindings; scope cannot widen "
                            "on --ran")
    edges = sub.add_argument_group("either call (Edge decisions)")
    for flag in EDGE_STATES:
        edges.add_argument(flag, nargs=2, action="append", metavar=("EDGE", "REASON"),
                           help=f"set a suggested Edge to {EDGE_STATES[flag]}, with why (repeatable; optional: an "
                                "Edge left undecided is listed as deferred and stops nothing)")
    why = first.add_mutually_exclusive_group()
    why.add_argument("--reason", help="what you inspected: needed for files a commit made outside the session "
                                      "changed since their last check; given, it is also recorded on files under a "
                                      "Node this ChangeSet changed whose bytes did not change (without it they are "
                                      "listed, not observed); refused in loop mode (LOOP_REASON_REFUSED); under AI "
                                      "decision mode it goes with --ai and --evidence")
    why.add_argument("--test-run", metavar="TR_ID",
                     help="a passed, current test run recorded after those commits that verifies a Node of each such "
                          "file: acknowledges them in place of --reason (artifact-observation record --test-run)")
    add_ai_decision(first)
    second = sub.add_argument_group("second call (after your tests)")
    second.add_argument("--ran", type=int, metavar="EXIT_CODE", help="the exit code of the test command you ran")
    second.add_argument("--output", type=Path, metavar="FILE",
                        help="the test command's output: the passed/failed/skipped of every runner summary in it "
                             "(node:test, pytest, unittest, vitest, Jest), summed")
    for count in ("passed", "failed", "skipped"):
        second.add_argument(f"--{count}", type=int, metavar="N", help="the count, when --output has no summary")
    second.add_argument("--failed-test", dest="failed_tests", action="append", metavar="NAME",
                        help="the name of a test that failed, as your runner reported it (repeatable, at most 200; "
                             "recorded as summary.failures, never parsed from --output)")
    second.add_argument("--test-file", dest="test_files", action="append", metavar="PATH",
                        help="the registered test files the command ran (default: every one confirmed to verify a Node "
                             "this ChangeSet changed or a --bind fix bound)")
    second.add_argument("--node", dest="nodes", action="append", metavar="KEY",
                        help="the Nodes the run verifies (default: the Nodes this ChangeSet changed, or a --bind fix "
                             "bound, that have test code)")
    second.add_argument("--review", nargs=3, action="append", metavar=("[CHG:]KEY", "DISPOSITION", "REASON"),
                        help=f"record your review of an impact candidate ({'|'.join(REVIEW_DISPOSITIONS)}) with the "
                             "test run as evidence; the candidate's files are observed first with this reason; KEY "
                             "alone is a candidate of this ChangeSet (repeatable)")
    second.add_argument("--actor", help="with --review: your name (recorded as an agent)")
    sub.add_argument("--format", choices=("text", "json"), default="text", help="output (default: %(default)s)")


PARSERS = {'finish': add_finish}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


class Cmd(str):
    """A printed command line that also keeps its argv, for `nextArgv`, and `chain` (the text form with the tests
    and the --ran call after it, chain_stop)."""
    argv = None
    before = None
    chain = None


class ChainedArgv(list):
    """decideArgv (a plain list in JSON) that also keeps `chain`, the text form chain_stop gives it."""
    chain = None


def test_chain(project, change_set_id, project_arg=None):
    """The shell tail a first finish call prints after it: ` && { <your test command> > design/test.out 2>&1;
    inspan finish CHG --ran $? --output design/test.out -- <your test command>; }`: the tests and the --ran call run
    only when that call ends observed (exit 0)."""
    option = project_option(project_arg)
    out = shlex.quote(shown_path(project.parent / TEST_OUT))
    ran = (shlex.join(['inspan', 'finish', change_set_id, '--ran']) + f" $? --output {out}{option} -- "
           + TEST_PLACEHOLDER)
    return f" && {{ {TEST_PLACEHOLDER} > {out} 2>&1; {ran}; }}"


def chain_stop(project, args, result):
    """A first finish call that stopped: the text form of its decideArgv and of each `next` line that runs the first
    call again (`inspan finish CHG` without --ran) carries test_chain, as the `next` of change does, so the call that
    goes on also runs the tests and the --ran call. JSON keeps the plain lines."""
    tail = test_chain(project, args.change_set_id, args.project)
    head = shlex.join(['inspan', 'finish', args.change_set_id])
    if result.get('decideArgv') and result.get('decideSameCall'):
        argv = ChainedArgv(result['decideArgv'])
        argv.chain = shlex.join(argv) + tail
        result['decideArgv'] = argv
    lines = []
    for line in result.get('next') or ():
        if isinstance(line, str) and line.startswith(head) and ' --ran' not in line and '--review' not in line:
            chained = Cmd(line)
            chained.argv, chained.before = getattr(line, 'argv', None), getattr(line, 'before', None)
            chained.chain = line + tail
            line = chained
        lines.append(line)
    result['next'] = lines


def argv_line(*words, project_arg=None):
    argv = ['inspan', *map(str, words), *(['--project', str(project_arg)] if project_arg is not None else [])]
    line = Cmd(shlex.join(['inspan', *map(str, words)]) + project_option(project_arg))
    line.argv = argv
    return line


def _placeholder(word):
    return '<' in word and '>' in word


def next_argv(lines):
    """`nextArgv`: each `next` line as {argv, placeholders?, before?} so a host runs it without shell quoting; a
    word with <...> is a placeholder to replace first."""
    found = []
    for line in lines:
        argv = getattr(line, 'argv', None)
        if argv is None:
            try:
                argv = shlex.split(line)
            except ValueError:
                argv = None
        entry = {'argv': argv}
        marks = [word for word in argv or () if _placeholder(word)]
        if marks:
            entry['placeholders'] = list(dict.fromkeys(marks))
        if getattr(line, 'before', None):
            entry['before'] = line.before
        found.append(entry)
    return found


def _token_path(project, change_set_id):
    return project.parent / 'design' / f'finish-{change_set_id[4:12]}.json'


def _fresh(project, stem):
    """design/<stem>-<n>.proposal.json for the first n whose Proposal, plan and prepared files are all absent."""
    folder = project.parent / 'design'
    n = 1
    while any(os.path.lexists(folder / f'{stem}-{n}.{kind}.json') for kind in ('proposal', 'plan', 'prepared')):
        n += 1
    return folder / f'{stem}-{n}.proposal.json'


def checked_text(value, flag):
    if not isinstance(value, str) or not value.strip() or value.strip().startswith('<'):
        raise CLIError("INVALID_INPUT", f"{flag}: write what you checked, not a placeholder or nothing")
    return value


def _committed(project, change_set_id, project_arg=None):
    with project_access(project, mode='read') as root:
        try:
            trace = HistoryQuery(root).trace(change_set_id)
        except HistoryError as exc:
            # Compiled and prepared, not applied: CHANGESET_PENDING_APPROVAL with the person's command, or
            # CHANGESET_NOT_APPLIED with the plain apply line when the request needs no approval.
            pending = (pending_approval(project, change_set_id, project_arg,
                                        then=argv_line('finish', change_set_id, project_arg=project_arg))
                       if exc.code == 'UNKNOWN_CHANGESET' else None)
            if pending is not None:
                raise pending from exc
            raise
        if trace['executionStatus'] == 'committed':
            committed = {e['changeSetId']: e['record'] for e in HistoryQuery(root).committed_changes()}
            if change_set_id in reverted_change_sets(committed):
                raise CLIError("INVALID_INPUT", f"{change_set_id} was rolled back: its design is not live, so there "
                                                "is no code to finish for it")
    if trace['executionStatus'] != 'committed':
        raise CLIError("INVALID_INPUT", f"ChangeSet is not committed: {change_set_id} ({trace['executionStatus']})")
    return trace['changeSet']


def approval_note(decidable, done, same_call=False, withheld=False):
    """The note of a finish or fix whose Proposal stopped for approval (exit 4): the person's, or (`decidable`, AI
    decision mode) the AI's decideArgv; `done` says what the call did before it stopped. The same command run again
    applies the request its approval file decides (submit), so applyArgv is needed only to apply it alone.
    `same_call`: decideArgv is this finish call with the AI decision (--ai, --reason, --evidence), which decides the
    request, applies it and goes on in that one call; `withheld`: this call gave them and withheld_bind kept them."""
    if decidable and same_call:
        return (f'an AI decision may approve it (AI decision mode): {done}; run decideArgv (this call with --ai, '
                '--reason and --evidence): it records the decision, applies the request and goes on'
                + ('' if withheld else '; next time give them on the first call'))
    if decidable:
        return (f'an AI decision may approve it (AI decision mode): {done}; run decideArgv, then this command again: '
                'it applies the decided request (applyArgv applies it alone)')
    return f'a person must approve this change first: {done}; after the approval, run this command again'


def ai_decide_steps(change, project_arg=None):
    """{decideArgv, applyArgv} of a `change` result that stopped for approval (exit 4) with `aiDecidable` true: the
    AI's `approve --ai` of the prepared request (into NAME.approval.json) and the apply with that file. {} otherwise:
    the person approves it (`next`)."""
    prepared = (change.get('files') or {}).get('prepared')
    if not change.get('aiDecidable') or not prepared:
        return {}
    shown = shown_path(prepared)
    approval = shown_path(decision_path(prepared))
    return {'decideArgv': ai_approve_argv(shown, approval),
            'applyArgv': ['inspan', 'apply', shown, '--approval', approval,
                          *(['--project', str(project_arg)] if project_arg is not None else [])]}


def _numbered(project, stem):
    """[(n, design/<stem>-<n>.proposal.json)] of the Proposal files there, newest (highest n) first."""
    folder = project.parent / 'design'
    found = []
    try:
        names = os.listdir(folder)
    except OSError:
        return found
    head, tail = f'{stem}-', '.proposal.json'
    for name in names:
        number = name[len(head):-len(tail)] if name.startswith(head) and name.endswith(tail) else ''
        if number.isdigit() and not number.startswith('0'):
            found.append((int(number), folder / name))
    return sorted(found, reverse=True)


def _uncommitted(project, stem):
    """(path, Proposal) of each design/<stem>-<n>.proposal.json, newest first, whose ChangeSet is not committed
    (never compiled, waiting for approval, or refused before its journal)."""
    for _, path in _numbered(project, stem):
        if os.path.islink(path) or not path.is_file():
            continue
        try:
            earlier = load_object(path)
        except (CLIError, OSError, ValueError):
            continue
        if not isinstance(earlier, dict):
            continue
        plan = path.with_name(path.name[:-len('.proposal.json')] + '.plan.json')
        try:
            change_id = ((load_object(plan) if os.path.lexists(plan) else {}).get('changeSet') or {}).get('id')
        except (CLIError, OSError, ValueError, AttributeError):
            continue
        if isinstance(change_id, str):
            with project_access(project, mode='read') as root:
                try:
                    if HistoryQuery(root).trace(change_id)['executionStatus'] == 'committed':
                        continue
                except HistoryError as exc:
                    if exc.code != 'UNKNOWN_CHANGESET':
                        raise
        yield path, earlier


def _pending_proposal(project, stem, proposal):
    """The newest design/<stem>-<n>.proposal.json whose operations equal `proposal`'s and whose ChangeSet is not
    committed (_uncommitted), or None. A finish or fix run again with the same draft takes that file again instead
    of writing <stem>-<n+1>."""
    for path, earlier in _uncommitted(project, stem):
        if earlier.get('operations') == proposal['operations']:
            return path
    return None


def _prepared_of(path):
    return path.with_name(path.name[:-len('.proposal.json')] + '.prepared.json')


def withheld_bind(project, stem, proposal, renames):
    """Why the AI decision of this finish call (--ai) does not decide the bind Proposal `proposal`, or None. It
    decides only a request the AI could have read: the first draft of the bind (no earlier stop), or the one an
    earlier call stopped on (a pending Proposal of `stem` with the same operations, prepared: exit 4 printed it).
    WITHHELD_CHANGED: an earlier stop of this stem is undecided and this draft differs from it (the code changed after
    the AI read that request); WITHHELD_RENAMED (WITHHELD_RENAMED_PARTIAL when its bodyDiff is partial, diff_partial):
    a renamed test body changed (body_changed) and no stop showed it
    yet, so the AI compares the old and new test before it decides. The call then stops (exit 4) with decideArgv."""
    seen = _pending_proposal(project, stem, proposal)
    if seen is not None and os.path.lexists(_prepared_of(seen)):
        return None
    if body_changed(renames):
        partial = any(diff_partial(item) for item in body_changed(renames))
        return WITHHELD_RENAMED_PARTIAL if partial else WITHHELD_RENAMED
    for path, _ in _uncommitted(project, stem):
        prepared = _prepared_of(path)
        if os.path.lexists(prepared) and not os.path.lexists(decision_path(prepared)):
            return WITHHELD_CHANGED
    return None


WITHHELD_RENAMED = ('no decision was recorded: a renamed test body changed too (unitRenames) and no stop showed it '
                    'yet; compare the old and new test (its `body:` lines show how the body changed), then run '
                    'decideArgv with a reason that says how it changed')
WITHHELD_RENAMED_PARTIAL = ('no decision was recorded: a renamed test body changed too (unitRenames) and no stop '
                            'showed it yet; bodyDiff is partial: compare the whole test (git diff PATH), then run '
                            'decideArgv with a reason that says how it changed')
WITHHELD_CHANGED = ('no decision was recorded: this bind request differs from the one an earlier call stopped on '
                    '(still undecided); read this one, then run decideArgv')


def _decided(path):
    """{prepared, approval} paths of a reused Proposal whose NAME.approval.json approves the requestHash of its
    NAME.prepared.json (an AI decision under AI decision mode, or a person's), else None. Apply checks the
    approval again."""
    files = {kind: path.with_name(path.name[:-len('.proposal.json')] + f'.{kind}.json')
             for kind in ('prepared', 'approval')}
    if not all(os.path.lexists(item) for item in files.values()):
        return None
    try:
        prepared, approval = load_object(files['prepared']), load_object(files['approval'])
    except (CLIError, OSError, ValueError):
        return None
    if (not isinstance(prepared, dict) or not isinstance(approval, dict) or approval.get('status') != 'approved'
            or approval.get('requestHash') != prepared.get('requestHash')):
        return None
    return files


def apply_decided(project, args, path, decided, observe):
    """Apply the prepared request of the pending Proposal `path` with the approval file that approves it
    (`decided`, from _decided) as `inspan apply --approval` does; the submit result, or None when the request no
    longer rebuilds (PRECONDITION_CONFLICT: decided for a model that moved). Apply checks the approval again."""
    try:
        result, status = apply_run(SimpleNamespace(
            command='apply', prepared=decided['prepared'], approval=decided['approval'], approve=False,
            non_interactive=False, observe=observe, observe_reason=None, test_run=None, project=args.project,
            format='json', out=None))
    except ApplyError as exc:
        if exc.code != 'PRECONDITION_CONFLICT':
            raise
        return None
    approval = load_object(decided['approval'])
    change = {'kind': 'change_result', 'status': result['status'], 'proposal': str(path),
              'changeSetId': result.get('changeSetId'),
              'files': {key: str(value) for key, value in decided.items()},
              'approval': {key: approval[key] for key in ('status', 'approvedVia', 'approvedBy') if key in approval},
              'apply': {key: value for key, value in result.items() if key not in ('next', 'observations')},
              'next': result.get('next') or [],
              'notes': [f"applied {shown_path(decided['prepared'])} with its approval file "
                        f"{shown_path(decided['approval'])} (the decision made after the earlier stop)"]}
    if 'observations' in result:
        change['observations'] = result['observations']
    return {'proposal': shown_path(path), 'status': result['status'], 'changeSetId': result.get('changeSetId'),
            'exit': status, 'change': change}


def submit(project, args, proposal, stem, observe, decide=None, evidence=None):
    """Run the Proposal through `change` (with --observe when asked). The same draft as a pending Proposal of this
    stem (_pending_proposal) runs that file again: when its approval file approves its prepared request, that request
    is applied with it (`inspan apply --approval`); otherwise `change --replace` prepares it again. A new draft, or a
    pending one whose approved request no longer rebuilds (PRECONDITION_CONFLICT), is written to a new file.
    `decide`, the AI decision of this call ({decidedBy, reason, evidence} under AI decision mode), approves a request
    an AI may decide as `change --ai-decide` does, so it is applied in the same call; `evidence` (CLI pairs), when
    given, replaces --evidence as that decision's evidence."""
    path = _pending_proposal(project, stem, proposal)
    if path is not None:
        decided = _decided(path)
        if decided is not None:
            done = apply_decided(project, args, path, decided, observe)
            if done is not None:
                return done
            path = None  # decided for a model that moved: a new Proposal file, prepared again
        elif os.path.lexists(decision_path(path.with_name(path.name[:-len('.proposal.json')] + '.prepared.json'))):
            path = None  # its approval file decides another request (stale, or a rejection): never written over
    replace = path is not None
    if path is None:
        path = _fresh(project, stem)
        path.parent.mkdir(exist_ok=True)
        write_output_bytes(path, encode_json(proposal), project)
    words = ({'ai_decide': decide['decidedBy'], 'observe_reason': args.reason,
              'evidence': evidence if evidence is not None else args.evidence}
             if decide is not None else {'observe_reason': None})
    result, status = run_change(SimpleNamespace(proposal=path, replace=replace, observe=observe, format='json',
                                                project=args.project, **words), project)
    return {'proposal': shown_path(path), 'status': result['status'], 'changeSetId': result['changeSetId'],
            'exit': status, 'change': result}


def approved_requests(project, args, stem, observe, skip=None):
    """Apply every pending Proposal of this stem (_uncommitted) whose approval file approves its prepared request
    (an AI decision, or a person's, made after an earlier stop), except one whose operations equal `skip` (submit
    takes that one); [submit result] of those applied. A request that no longer rebuilds stays where it is."""
    applied = []
    for path, earlier in list(_uncommitted(project, stem)):
        if skip is not None and earlier.get('operations') == skip:
            continue
        decided = _decided(path)
        if decided is None:
            continue
        done = apply_decided(project, args, path, decided, observe)
        if done is not None:
            applied.append(done)
    return applied


# --- first call ---------------------------------------------------------------------------------------------------

def _edge_ops(project, args):
    """(update_edge operations for --confirm-edge/--reject-edge, notes, Edge IDs already decided that way)."""
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    ops, notes, seen, already = [], [], set(), []
    ai = ai_decides(project)  # under AI decision mode a strict Edge is the AI's too (its request is decided with --ai)
    for flag, status in EDGE_STATES.items():
        for edge_id, reason in getattr(args, flag[2:].replace('-', '_')) or ():
            checked_text(reason, flag)
            if edge_id in seen:
                raise CLIError("INVALID_INPUT", f"{edge_id} is decided twice")
            seen.add(edge_id)
            edge = query.edges.get(edge_id)
            if edge is None:
                raise CLIError("INVALID_INPUT", f"unknown Edge {edge_id} (inspan open-items lists the suggested ones)")
            if edge['status'] == status:
                notes.append(f"{edge_id} is {status} already")
                already.append(edge_id)
                continue
            if edge['status'] != 'suggested':
                raise CLIError("INVALID_INPUT", f"{edge_id} is {edge['status']}: {flag} decides a suggested Edge")
            layers = [query.nodes[n]['layer'] for n in (edge['from'], edge['to']) if n in query.nodes]
            if approval_mode(query.config, layers) == 'strict' and not ai:
                raise CLIError("INVALID_INPUT", f"{edge_id} joins Nodes of a strict layer: the person decides it "
                                                "(an update_edge Proposal they approve, or the GUI Review tab)")
            ops.append({'opId': f'op_edge_{len(ops) + 1:03d}', 'action': 'update_edge', 'basis': 'inferred',
                        'reason': reason, 'edgeId': edge_id, 'expectedRevision': edge['revision'],
                        'changes': [{'op': 'replace', 'path': '/status', 'value': status}]})
    return ops, notes, already


def _deciders(project, edge_ids):
    """{Edge ID: the newest committed Edge-decision ChangeSet (edge_decisions) that set its status}."""
    found = {}
    if not edge_ids:
        return found
    with project_access(project, mode='read') as root:
        for entry in HistoryQuery(root).committed_changes():  # newest first
            record = entry['record']
            if not edge_decisions(record):
                continue
            for op in record['operations']:
                if op.get('targetId') in edge_ids:
                    found.setdefault(op['targetId'], entry['changeSetId'])
    return found


BIND_RELATIONS = ('implements', 'verifies', 'follows', 'consumes')  # deviates needs its own reason: a Proposal


def bind_choices(project, values):
    """{application-relative path: [(relation or None, key)]} from `--bind PATH=[REL:]KEY[,[REL:]KEY...]`. Two --bind
    values for one file are joined (each choice once), so a printed placeholder filled with a file another --bind
    already names (`<file>=follows:KEY` of needs_binding) runs as it is."""
    binds = {}
    for value in values or ():
        path, sep, keys = value.rpartition('=')
        if not sep or not path or not keys.strip(','):
            raise CLIError("INVALID_INPUT", f"--bind takes PATH=KEY[,KEY...]: {value}")
        path = draft_files(project, [path])[0]
        choices = binds.get(path, [])
        for part in filter(None, keys.split(',')):
            relation, colon, key = part.rpartition(':')
            if colon and relation not in BIND_RELATIONS:
                raise CLIError("INVALID_INPUT", f"--bind {path}: relation is one of {', '.join(BIND_RELATIONS)}, "
                                                f"got {relation}")
            if (relation or None, key) not in choices:
                choices.append((relation or None, key))
        binds[path] = choices
    return binds


FOLLOWS_LAYER = 'L5'  # engineering rules and environments: code follows them (the placeholder of a Node owed code)


def first_call_words(args, binds=None, reason=True, test_run=True, decision=True):
    """The words of this first finish call after the ChangeSet ID: --file, --bind (`binds` in place of args.bind),
    the Edge decisions, --reason (unless `reason` is False) or --test-run (unless `test_run` is False: it excludes
    --reason, so a line that adds one drops it), and this call's --ai and --evidence (unless `decision` is False)."""
    return [*[w for cid in getattr(args, 'include_changes', None) or () for w in ('--include-change', cid)],
            *[w for path in args.files or () for w in ('--file', path)],
            *[w for bind in (args.bind or () if binds is None else binds) for w in ('--bind', bind)],
            *[w for flag, ops in (('--confirm-edge', args.confirm_edge), ('--reject-edge', args.reject_edge))
              for op in ops or () for w in (flag, *op)],
            *(('--reason', args.reason) if reason and args.reason is not None else ()),
            *(('--test-run', args.test_run) if test_run and getattr(args, 'test_run', None) else ()),
            *(('--ai', args.ai) if decision and args.ai is not None else ()),
            *[w for pair in (args.evidence or () if decision else ()) for w in ('--evidence', *pair)]]


def names_binding(decided, path, key):
    """Whether the AI decision `decided` ({reason, evidence}, or None) names the reviewed binding `path`=`key`: its
    reason or an evidence entry holds the file's path or the Node's KEY. A decision made for something else (an outside
    commit, a rename) never approves a business-rule binding by being on the same call."""
    if not decided:
        return False
    words = [decided.get('reason') or '', *[value for item in decided.get('evidence') or ()
                                            for value in (item['reference'], item['description'])]]
    return any(path in text or re.search(rf'(?<![\w-]){re.escape(key)}(?![\w-])', text) for text in words)


def reviewed_evidence(fixes, evidence, found=()):
    """The --evidence pairs of a bind decision with reviewed bindings (`fixes` with reviewedNode, and the files of
    `found` registered as found): the caller's, then, while there is room, one pair naming each, so the decision
    record and feed say which bindings the decision approved."""
    pairs = [tuple(pair) for pair in evidence or ()]
    shown = '; '.join([*(f"{item['path']} -> {item['key']}" for item in fixes if item.get('reviewedNode')),
                       *(f"{path} (registered as found)" for path in found)])
    if shown and len(pairs) < EVIDENCE_MOST:
        pairs.append((REVIEWED_EVIDENCE, shown if len(shown) <= EVIDENCE_CHARS else shown[:EVIDENCE_CHARS - 1] + '…'))
    return pairs


REVIEWED_EVIDENCE = 'inspan finish: reviewed bindings to Nodes this ChangeSet did not change'


def outside_refusal(project, args, change_set_id, query, keys, outside):
    """INVALID_INPUT for --bind choices naming a live Node this ChangeSet did not touch outside the implementation
    layers (`outside`, (path, key) pairs) that no AI decision of this call names (`names_binding`), with `nextArgv`:
    the same call without them (each --bind keeps its other Nodes), and under AI decision mode the same call with an
    AI decision that names them (its --reason and --evidence placeholders name each file and KEY; --test-run and the
    call's own --reason, --ai and --evidence are left out: --ai needs a --reason of its own). Under the person decider
    no finish call binds them: such a binding takes a hand-written update_artifact Proposal with forNodes, which the
    Compiler accepts with fix_node_reviewed and the person approves."""
    dropped = {}
    for path, key in outside:
        dropped.setdefault(path, set()).add(key)
    kept = []
    for value in args.bind or ():
        path, _, given = value.rpartition('=')
        named = draft_files(project, [path])[0]
        parts = [part for part in given.split(',') if part and part.rpartition(':')[2] not in dropped.get(named, ())]
        if parts:
            kept.append(f"{path}={','.join(parts)}")
    head = ('finish', change_set_id)
    lines = [argv_line(*head, *first_call_words(args, kept), project_arg=args.project)]
    ai = ai_decides(project)
    shown = ', '.join(f"{path}={key}" for path, key in outside)
    if ai:
        named = '; '.join(f"{path} verifies {key}" for path, key in outside)
        evidence = [w for path, key in dict.fromkeys(outside) for w in ('--evidence', path, f'<what {key} requires '
                                                                                          'and how the file checks it>')]
        lines.append(argv_line(*head, *first_call_words(args, reason=False, test_run=False, decision=False),
                               '--ai', AI_NAME, '--reason', f'<why: {named}>', *evidence, project_arg=args.project))
    return CLIError("INVALID_INPUT", f"--bind {shown}: {change_set_id} did not touch "
                                     f"{'that Node' if len(outside) == 1 else 'those Nodes'}, and only Nodes of the "
                                     f"implementation layers ({', '.join(implementation_layers(query.config))}) take "
                                     "an unreviewed code-only binding (Nodes it touched: "
                                     f"{', '.join(keys) or 'none'}); nothing was written. Run nextArgv[0] (without "
                                     "them)" + (", or nextArgv[1]: the same call with an AI decision whose --reason or "
                                                "--evidence names each such file or KEY, which approves them as "
                                                "reviewed bindings" if ai else
                                                "; under the person decider such a binding takes a hand-written "
                                                "update_artifact Proposal with forNodes (Compiler warning "
                                                "fix_node_reviewed), which the person approves"),
                    nextArgv=next_argv(lines))


def owed_bind(item):
    """The `--bind` placeholder of a Node a needs_binding stop owes code: `<test file>=KEY` for a spec owed test code,
    `<file>=follows:KEY` for a Node of FOLLOWS_LAYER (code follows an engineering rule), else `<file>=KEY`
    (implements). A placeholder: the AI names the file, and a relation it judges better replaces this one."""
    if item['kind'] == 'spec_without_test_code':
        return f"<test file>={item['key']}"
    return f"<file>=follows:{item['key']}" if item.get('layer') == FOLLOWS_LAYER else f"<file>={item['key']}"


def _binding(project, args, change_set_id, stem, decided=None):
    """(Proposal or None, unresolved files, warning, keys, owed, fixes, replaced, renames, found): the
    implementation-check draft of this ChangeSet with the `--bind` choices. A chosen file takes exactly the bindings
    named (the relation follows the file's role unless given: verifies for test code, implements otherwise); a
    registered file gets them added (update_artifact). An unregistered code file no commit of the work changed (a
    test another session wrote; `found`, the draft's `registeredUnchanged`) is registered as found (basis
    source_explicit): nothing shows this work wrote it, so each binding it takes is reviewed (the person approves,
    or this call's AI decision under AI decision mode). A Node this ChangeSet touched is in the scope an authored
    binding may confirm; another live Node of the implementation layers is bound as a code-only fix (`forNodes`,
    listed in `fixes`). Any other live Node (a business rule the test verifies) is bound only with `decided` (this
    call's AI decision, {decidedBy, reason, evidence}) whose reason or evidence names that file or KEY
    (`names_binding`): it goes into `forNodes` too, gives no scope (Compiler warning fix_node_reviewed) and Balanced
    reviews it, so that decision approves it (listed in `fixes` with `reviewedNode`). Otherwise it is refused with
    `nextArgv` (`outside_refusal`). Unresolved: a file the draft registers without a binding, or a registered one
    with none, that --bind does not name."""
    binds = bind_choices(project, args.bind)
    files = None if not args.files else list(dict.fromkeys(draft_files(project, args.files) + list(binds)))
    report = implementation_check(project, change_set_id, project_arg=args.project, suggest=True, files=files,
                                  draft_name=f'design/{stem}', assets=list(binds))
    draft = report['suggestedProposal']
    for path in draft.get('assets', ()):
        # An asset file (a locale dictionary, an image) is no code by its role: binding it is a choice, so the relation
        # is named, and a default implements never settles a Node's missing code by accident.
        if any(relation is None for relation, _ in binds.get(path, ())):
            raise CLIError("INVALID_INPUT", f"--bind {path}: an asset file takes REL:KEY for each Node "
                                            f"({', '.join(BIND_RELATIONS)}), e.g. implements:KEY or follows:KEY")
    proposal, candidates = draft['proposal'], draft['candidates']
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        scope = authored_scope(root, snapshot, query, change_set_id)[1]
    eligible = fix_scope(query.nodes, query.config, query.nodes.keys())
    creates = {op['artifact']['path']: op for op in (proposal['operations'] if proposal else ())
               if op['action'] == 'create_artifact'}
    registered = {a['path']: a for a in query.artifacts.values()}
    keys = sorted(query.nodes[n]['key'] for n in scope if n in query.nodes)
    # Files --bind names that no commit of the work changed: registered as found (source_explicit), so every binding
    # they take is reviewed like any confirmed binding (no forNodes, no scope), whoever decides.
    as_found = set(draft.get('registeredUnchanged', ()))
    outside = [(path, key) for path, choices in binds.items() if path not in as_found for _, key in choices
               if node_ref(project, key, query) not in scope | eligible]
    unnamed = [(path, key) for path, key in outside if not names_binding(decided, path, key)]
    if unnamed:
        raise outside_refusal(project, args, change_set_id, query, keys, unnamed)
    added, fixes, replaced = [], [], []
    for path, choices in binds.items():
        if path not in creates and path not in registered:
            raise CLIError("INVALID_INPUT", f"--bind {path}: no code file of this change is there (unregistered: "
                                            f"{', '.join(sorted(creates)) or 'none'}; or a registered file)")
        bindings, for_nodes = [], []
        for relation, key in choices:
            node_id = node_ref(project, key, query)
            relation = relation or default_relation(path)
            verb = {'verifies': 'verify', 'follows': 'follow', 'consumes': 'consume'}.get(relation, 'implement')
            if path in as_found:
                why = (f"Bound to {verb} {query.nodes[node_id]['key']} by inspan finish {change_set_id}: a file no "
                       "commit of the work changed (reviewed)")
            elif node_id not in scope:
                for_nodes.append(node_id)
                fixes.append({'path': path, 'key': query.nodes[node_id]['key'], 'nodeId': node_id,
                              **({'reviewedNode': True} if node_id not in eligible else {})})
                why = (f"Written to {verb} {query.nodes[node_id]['key']}, a Node {change_set_id} did not change "
                       f"(inspan finish {change_set_id}, an AI decision)" if node_id not in eligible else
                       f"Edited to {verb} {query.nodes[node_id]['key']} as designed (inspan finish {change_set_id})")
            else:
                why = f"Written to {verb} {query.nodes[node_id]['key']} ({change_set_id})"
            bindings.append({'nodeId': node_id, 'relation': relation, 'status': 'confirmed', 'reason': why})
        fix = {'forNodes': list(dict.fromkeys(for_nodes))} if for_nodes else {}
        if path in creates:
            creates[path]['artifact']['bindings'] = bindings
            creates[path].update(fix)
            continue
        artifact = registered[path]
        # The draft may already edit this file (confirming a suggested binding): add to that one edit, since an
        # Artifact takes one update per Proposal, judging against the bindings it leaves.
        drafted = next((op for op in (proposal['operations'] if proposal else ())
                        if op['action'] == 'update_artifact' and op.get('artifactId') == artifact['id']), None)
        current = (_bindings_after({'operations': [drafted]}, query) if drafted else
                   [dict(b) for b in artifact['bindings']])
        changes, replacing = conforming_changes(len(artifact['bindings']), current, bindings)
        for node_id in replacing:
            replaced.append({'path': path, 'key': query.nodes[node_id]['key'], 'nodeId': node_id,
                             'artifactId': artifact['id'], 'fix': node_id in for_nodes})
        if drafted:
            drafted['changes'] = list(drafted.get('changes', ())) + changes
            if fix:
                drafted['forNodes'] = list(dict.fromkeys([*drafted.get('forNodes', ()), *fix['forNodes']]))
            continue
        if changes:
            added.append({'opId': f'op_finish_{len(added) + 1:03d}', 'action': 'update_artifact', 'basis': 'authored',
                          'forChangeSet': change_set_id, 'reason': f"finish: {path} written for {change_set_id}",
                          'artifactId': artifact['id'], 'expectedRevision': artifact['revision'],
                          'changes': changes, **fix})
    unresolved = [item for item in candidates if item['path'] not in binds and
                  ('operation' in item or not registered[item['path']]['bindings'])]
    # Test units whose test was renamed in its file (implementation-check `renamedTo`: same body, same position or
    # similar body) are renamed in the same Proposal, before anything is observed, so no test_unit_missing and no
    # stale observation follow.
    renames = [{'artifactId': item['artifactId'], 'path': item['path'], 'unitId': item['unitId'],
                'from': item['unit']['name'], **rename_fields(item['renamedTo'])}
               for item in report['items'] if item.get('renamedTo')]
    operations = (proposal['operations'] if proposal else []) + added
    renamed = rename_operations(renames, query, operations, 'op_finish_units')
    if added or renamed:
        proposal = proposal_draft(proposal['proposalId'] if proposal else f'prop_finish_{stem.replace("-", "_")}' + (
                                      '' if added else f'_units_{document_hash(operations)[:8]}'),
                                  f'Register and bind the code written for {change_set_id} (inspan finish).'
                                  + (f' {renamed_summary(renames)}' if renamed else ''), operations)
    # A changed Node that still has no code (or an L6 one no test code) after these bindings: the gate refuses a
    # handoff anyway, so say it now, before the tests, rather than after them.
    code, tests = set(), set()
    for b in _bindings_after(proposal, query):
        if b.get('status') == 'confirmed':
            (code if b.get('relation') in ('implements', 'follows') else tests if b.get('relation') == 'verifies'
             else set()).add(b.get('nodeId'))
    lifecycles = (managed_settings(query.config) or {}).get('lifecycles')
    owed = [{'kind': item['kind'], 'key': item['key'], 'nodeId': item['nodeId'],
             'layer': query.nodes.get(item['nodeId'], {}).get('layer'),
             'type': query.nodes.get(item['nodeId'], {}).get('type')} for item in report['items']
            if ((item['kind'] == 'node_without_code' and item['nodeId'] not in code)
                or (item['kind'] == 'spec_without_test_code' and item['nodeId'] not in tests))
            and not item.get('advisory')
            and (lifecycles is None or query.nodes.get(item['nodeId'], {}).get('lifecycle') in lifecycles)]
    with project_access(project, mode='read') as root:
        for item in replaced:
            # A fix binding (forNodes) of a file never observed: nothing shows it was edited, so the Compiler drops its
            # forNodes scope (fix_binding_reviewed) and Balanced reviews the replacement like any binding change.
            fix, artifact_id = item.pop('fix'), item.pop('artifactId')
            item['reviewed'] = fix and not observation_records(root, artifact_id)
    for item in fixes:
        found = next((r for r in replaced if r['path'] == item['path'] and r['nodeId'] == item['nodeId']), None)
        if found is not None:
            item.update(replaces='deviates', reviewed=found['reviewed'])
    return (proposal, unresolved, draft.get('warning'), keys, owed, fixes, replaced, renames,
            sorted(as_found))


RENAMED_SUMMARY = 'Rename the test units whose test was renamed in its file (same body).'
RENAMED_CHANGED = ('Rename the test units whose test was renamed in its file; a renamed test body changed too '
                   '(see each operation).')
RENAME_DECIDE_WHY = '<why; a renamed test body changed too: say how and why it is still the same test>'


def renamed_summary(renames):
    """The Proposal summary sentence of its unit renames: RENAMED_CHANGED when a renamed test's body changed."""
    return RENAMED_CHANGED if body_changed(renames) else RENAMED_SUMMARY


def body_changed(renames):
    """The renames whose test body changed too (they carry `similarity`)."""
    return [item for item in renames if 'similarity' in item]


def rename_decision(decide, renames):
    """`decide` (ai_decide_steps) with the reason placeholder of its decideArgv asking the AI to say the body
    changed, and the note line on it, when a rename of the Proposal changed its test body; (decide, None) otherwise.
    The decision record is then honest: the rename is not a pure rename."""
    changed = body_changed(renames)
    if not changed:
        return decide, None
    shown = '; '.join(f"{item['path']}: {item['from']} -> {item['to']} ({rename_label(item)})" for item in changed)
    partial = [item['path'] for item in changed if diff_partial(item)]
    note = ('this Proposal renames test units whose test body changed too: ' + shown + '; compare the old and new '
            'test before deciding (the `body:` lines under each rename'
            + (f"; bodyDiff is partial for {', '.join(dict.fromkeys(partial))}: compare the whole test (git diff "
               "PATH)" if partial else '')
            + '), and say in the reason that the body changed')
    if decide.get('decideArgv'):
        argv = list(decide['decideArgv'])
        at = argv.index('--reason') + 1 if '--reason' in argv else None
        if at is not None:
            argv[at] = RENAME_DECIDE_WHY
        decide = {**decide, 'decideArgv': argv}
    return decide, note


RENAME_EVIDENCE = 'inspan finish: renamed test units whose body changed'


def rename_evidence(renames, evidence):
    """The --evidence pairs of a bind decision made in the finish call itself (--ai): the caller's, then, while there
    is room, one pair Core adds naming each renamed test unit whose body changed, so the decision record says what it
    approved even when the AI wrote its reason before it saw the rename."""
    pairs = [tuple(pair) for pair in evidence or ()]
    changed = body_changed(renames)
    if changed and len(pairs) < EVIDENCE_MOST:
        shown = '; '.join(f"{item['path']}: {item['from']} -> {item['to']} ({rename_label(item)})" for item in changed)
        pairs.append((RENAME_EVIDENCE, shown if len(shown) <= EVIDENCE_CHARS else shown[:EVIDENCE_CHARS - 1] + '…'))
    return pairs


EVIDENCE_CHARS = 1000  # approval.schema.json: an evidence description holds at most 1000 characters


def rename_operations(renames, query, operations, op_prefix):
    """Write each rename ({artifactId, path, unitId, from, to}) into `operations` as `replace /units/<i>/name`: added
    to the update_artifact already drafted for that file (an Artifact takes one update per Proposal), else in an
    `update_artifact` of its own (basis inferred: Core read the rename from the text). Returns whether any was
    written. The rename is a unit change like any other: it takes the Proposal's approval path (Core cannot tell from
    the JSON that the file renamed the test, so Balanced reviews it and a strict-layer binding asks)."""
    by_artifact = {}
    for item in renames:
        by_artifact.setdefault(item['artifactId'], []).append(item)
    written = False
    for artifact_id, items in sorted(by_artifact.items()):
        artifact = query.artifacts.get(artifact_id)
        if artifact is None:
            continue
        index = {unit['id']: number for number, unit in enumerate(artifact.get('units', []))}
        changes = [{'op': 'replace', 'path': f"/units/{index[item['unitId']]}/name", 'value': item['to']}
                   for item in items if item['unitId'] in index]
        if not changes:
            continue
        written = True
        drafted = next((op for op in operations if op['action'] == 'update_artifact'
                        and op.get('artifactId') == artifact_id), None)
        if drafted is not None:
            drafted['changes'] = list(drafted.get('changes', ())) + changes
            continue
        shown = '; '.join(f"{item['from']} -> {item['to']} ({rename_label(item)})" for item in items)
        operations.append({'opId': f'{op_prefix}_{len(operations) + 1:03d}', 'action': 'update_artifact',
                           'basis': 'inferred',
                           'reason': f"test renamed in {artifact['path']}: {shown}"[:REASON_LIMIT],
                           'artifactId': artifact_id, 'expectedRevision': artifact['revision'], 'changes': changes})
    return written


def rename_lines(result):
    """The text lines of `unitRenames` (finish, fix): one per rename, and under one whose body changed its
    `bodyDiff`, so the old and new test are compared from this output; a partial one (diff_partial) says to read
    the whole test."""
    lines = []
    for item in result.get('unitRenames', ()):
        lines.append(f"unit renamed: {item['path']}: {item['from']} -> {item['to']} ({rename_label(item)})")
        lines += [f"  body: {line}" for line in item.get('bodyDiff', ())]
        if 'similarity' in item and diff_partial(item):
            lines.append(f"  body: partial: compare the whole test (git diff {shlex.quote(item['path'])})")
    return lines


def diff_partial(item):
    """Whether a changed rename's bodyDiff does not show the whole change: empty (a body text unknown), or cut
    (a `… N more changes` line, or a line cut with …), so the comparison reads the whole test (git diff PATH)."""
    lines = item.get('bodyDiff') or []
    return not lines or any(line.endswith('…') or line.startswith('… ') for line in lines)


def rename_output(renames):
    """The `unitRenames` entries of a finish or fix result: {path, unitId, from, to, why[, similarity, bodyDiff]}."""
    return [{k: item[k] for k in ('path', 'unitId', 'from', 'to', 'why', 'similarity', 'bodyDiff') if k in item}
            for item in renames]


def conforming_changes(length, current, bindings):
    """(JSON Patch changes, Node IDs whose deviates were replaced) that write `bindings` (confirmed, file-level) to a
    registered file whose bindings are `current`: its `length` original bindings after the edits drafted for it
    earlier in the same operation (those only confirm statuses, so the indexes are the original ones). A binding
    already there is confirmed when suggested. A conforming one (follows, implements, with no gap) whose Node has a
    `deviates` binding in the file replaces each such binding in place, keeping its unitId and nodePath (same Node
    and part: the file was edited to conform; approval.artifact_review counts it additive within an authored scope);
    an index replaced once is never written again. Any other binding is added."""
    have = {(b.get('nodeId'), b.get('relation')): index for index, b in enumerate(current)}
    changes, replaced, replacing = [], set(), []
    for b in bindings:
        index = have.get((b['nodeId'], b['relation']))
        deviating = [i for i in range(min(length, len(current)))
                     if current[i].get('nodeId') == b['nodeId'] and current[i].get('relation') == 'deviates'
                     and i not in replaced] if b['relation'] in CONFORMING and 'gap' not in b else []
        if index is None and deviating:
            replaced.update(deviating)
            for i in deviating:
                old = current[i]
                value = {**b, **{k: old[k] for k in ('unitId', 'nodePath') if k in old},
                         'reason': f"{b['reason']}; replaces deviates: {old.get('reason', '-')}"[:500]}
                changes.append({'op': 'replace', 'path': f'/bindings/{i}', 'value': value})
            replacing.append(b['nodeId'])
            continue
        if index is None:
            changes.append({'op': 'add', 'path': '/bindings/-', 'value': b})
        elif current[index].get('status') != 'confirmed':  # a suggested one: confirm it
            changes.append({'op': 'replace', 'path': f'/bindings/{index}/status', 'value': 'confirmed'})
    return changes, list(dict.fromkeys(replacing))


def _bindings_after(proposal, query):
    """The bindings of each file the Proposal registers or edits, as they would be once it applies (adds and
    replaces of `/bindings/...`; an edit the simulation does not model leaves the file's bindings as they are)."""
    found = []
    for op in proposal['operations'] if proposal else ():
        if op['action'] == 'create_artifact':
            found += op['artifact'].get('bindings', [])
            continue
        artifact = query.artifacts.get(op.get('artifactId')) if op['action'] == 'update_artifact' else None
        if artifact is None:
            continue
        bindings = [dict(b) for b in artifact['bindings']]
        for change in op.get('changes', ()):
            parts = str(change.get('path', '')).split('/')[1:]
            if parts[:1] != ['bindings']:
                continue
            try:
                if parts[1:] == ['-'] and change.get('op') == 'add':
                    bindings.append(dict(change['value']))
                elif len(parts) == 2 and change.get('op') == 'replace':
                    bindings[int(parts[1])] = dict(change['value'])
                elif len(parts) == 2 and change.get('op') == 'remove':
                    bindings[int(parts[1])] = {}
                elif len(parts) == 3 and change.get('op') == 'replace':
                    bindings[int(parts[1])][parts[2]] = change['value']
            except (ValueError, IndexError, TypeError, KeyError):
                continue
        found += bindings
    return found


def default_relation(path):
    """The relation of a --bind without one: verifies for test code, implements otherwise (drift.code_role)."""
    return 'verifies' if code_role(path, frozenset())[0] == 'test' else 'implements'


def no_test_warning(exc):
    if getattr(exc, 'no_test_code', False):
        return f"{exc}; --ran then records no run (not_recorded) and the change stays unverified"
    return f"--ran will be refused until this is fixed: {exc}"


def _scope(project, change, fix_nodes=()):
    """What a first call observes: files bound to a Node the ChangeSet changed or a --bind fix bound, the files it
    registered or changed, an impact candidate's file unless only its design context changed (`contextOnly`, observed
    by --review), and the test code of its run. SimpleNamespace(ids, warning, contextOnly {key: [paths]}, under
    {Artifact ID: keys of the changed Nodes it is bound to}, paths {Artifact ID: path})."""
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        changed = {op['targetId'] for op in change['operations'] if op.get('entity') == 'node'}
        direct = changed | set(fix_nodes)
        candidates = {item['nodeId'] for item in change.get('impacts', ())} - direct
        own = {op['targetId'] for op in change['operations'] if op.get('entity') == 'artifact'}
        ids, under, context_only, baseline = set(), {}, {}, {}
        for artifact in sorted(query.artifacts.values(), key=lambda a: (a['path'], a['id'])):
            bound = {b['nodeId'] for b in artifact['bindings']}
            if 'condition' in artifact:
                # A dead or stale file bound to a Node this work changed that was never observed: its first
                # observation is a baseline (no reason), so an impact review over that Node finds it current. It
                # stays out of the token and of this change's gate.
                try:
                    if bound & direct and not observation_records(root, artifact['id']) and \
                            observation_status(root, query, artifact['id'], None)['state'] == 'unobserved':
                        baseline[artifact['id']] = (artifact['path'], artifact['condition']['state'])
                except (ArtifactObservationError, OSError, ValueError):
                    pass
                continue
            if bound & direct or artifact['id'] in own:
                ids.add(artifact['id'])
                under[artifact['id']] = sorted(query.nodes[n]['key'] for n in bound & changed if n in query.nodes)
                continue
            if not bound & candidates:
                continue
            try:
                records = observation_records(root, artifact['id'])
                found = observation_status(root, query, artifact['id'], records[-1] if records else None)
            except (ArtifactObservationError, OSError, ValueError):
                ids.add(artifact['id'])
                continue
            if records and unedited_design_change(found['staleReasons']):
                for node_id in sorted(bound & candidates):
                    key = query.nodes[node_id]['key'] if node_id in query.nodes else node_id
                    context_only.setdefault(key, []).append(artifact['path'])
            else:
                ids.add(artifact['id'])
        try:
            tests = run_targets(query, change, extra=fix_nodes)[1]
            warning = None
        except TestRunError as exc:
            tests, warning = [], no_test_warning(exc)
        paths = {a['id']: a['path'] for a in query.artifacts.values()}
    return SimpleNamespace(ids=sorted(ids | set(tests)), tests=set(tests), warning=warning, contextOnly=context_only,
                           under=under, paths=paths, baseline={aid: value for aid, value in baseline.items()
                                                               if aid not in tests})


# The `designChange.reason` finish and fix record, with no --reason, on test code of the run whose bytes did not change
# while the design of the Nodes it verifies did: the run recorded after the observation is what checks it.
TEST_CODE_REASON = ('{work}: test code of this run; its bytes did not change while the design it verifies changed '
                    '({keys}); the test run recorded after this observation is its check against that design.')


def unedited_files(project, ids):
    """{Artifact ID: (path, [keys of its Nodes])} of the files among `ids` whose bytes are their latest observation's
    while their design context changed (unedited_design_change): files nobody edited under a changed design."""
    found = {}
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        for artifact_id in ids:
            artifact = query.artifacts.get(artifact_id)
            if artifact is None:
                continue
            try:
                records = observation_records(root, artifact_id)
                state = observation_status(root, query, artifact_id, records[-1] if records else None)
            except (ArtifactObservationError, OSError, ValueError):
                continue
            if records and state['state'] == 'changed' and unedited_design_change(state['staleReasons']):
                keys = sorted({query.nodes[b['nodeId']]['key'] for b in artifact['bindings']
                               if b['nodeId'] in query.nodes})
                found[artifact_id] = (artifact['path'], keys)
    return found


def split_unedited(project, ids, tests, work):
    """(ids to observe, {Artifact ID: (path, keys)} left unobserved) when no --reason was given: a file nobody edited
    under a changed design is not observed (its observation stays stale for open-items) and never stops the work;
    test code of the run among them is observed with TEST_CODE_REASON, since the run checks it. Returns the observed
    test-code batch counts too."""
    found = unedited_files(project, ids)
    test_ids = sorted(aid for aid in found if aid in tests)
    recorded = 0
    for artifact_id in test_ids:
        why = TEST_CODE_REASON.format(work=work, keys=', '.join(found[artifact_id][1]) or '-')[:REASON_LIMIT]
        batch = record_artifact_observations(project, [artifact_id], outside=committed_outside, reason=why,
                                             generated=True)
        recorded += batch['counts']['recorded']
    left = {aid: value for aid, value in found.items() if aid not in tests}
    return [aid for aid in ids if aid not in left], left, recorded


def unedited_items(left, words=('--reason', REASON_PLACEHOLDER)):
    """The info lines of the files left unobserved, one per file: {Artifact ID: (path, keys)} of split_unedited, or
    (path, keys, condition state) of a dead or stale file finish never observes. `words` is the acknowledgement the
    line names (common.reason_words: --impact-review <IR> in loop mode)."""
    items = []
    for aid, value in sorted(left.items(), key=lambda item: item[1][0]):
        path, keys, condition = (*value, None)[:3]
        if condition:
            items.append({'kind': 'conditioned', 'artifactId': aid, 'path': path, 'keys': keys,
                          'line': f"{path} is marked {condition} (Artifact condition): finish does not observe it "
                                  "and it is outside this change's gate"})
            continue
        items.append({'kind': 'unedited_under_changed_design', 'artifactId': aid, 'path': path, 'keys': keys,
                      'line': (f"{path} did not change while {', '.join(keys) or 'its design'} changed: not observed; "
                               f"if you compared it, inspan artifact-observation record {aid} "
                               + shlex.join(words))})
    return items


def outside_items(outside):
    return [{'kind': 'committed_outside', 'artifactId': item['artifactId'], 'path': item['path'],
             'line': (f"{item['path']} was changed by "
                      + (f"commit {', '.join(item['commits'])}" if item['commits'] else 'a commit')
                      + ' after its last check'
                      + (f": compare that change with {', '.join(item['keys'])} (inspan get KEY)"
                         if item['keys'] else ''))} for item in outside]


# The codes of the files an AI decision of a finish or fix may acknowledge, once an earlier output showed them.
SHOWN_CODES = ('COMMITTED_OUTSIDE', 'DESIGN_CHANGE_UNACKNOWLEDGED')
UNSHOWN_NOTE = ('no stop showed these files yet, so the --ai of this call acknowledged none of them: compare each, '
                'then run the next line with what you compared and what it showed')


def shown_file(project, stem):
    """design/shown-<stem>.json: the files an output of this finish (`finish-<chg8>`) or fix (`fix-<id8>`) listed for
    an acknowledgement, {Artifact ID: [outside commits shown]}."""
    return project.parent / 'design' / f'shown-{stem}.json'


def read_shown(project, stem):
    """{Artifact ID: {commits}} of shown_file; {} when there is none or it cannot be read."""
    try:
        data = load_object(shown_file(project, stem))
    except (CLIError, OSError, ValueError):
        return {}
    files = data.get('files') if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return {}
    return {aid: {c for c in commits if isinstance(c, str)} for aid, commits in files.items()
            if isinstance(aid, str) and isinstance(commits, list)}


def remember_shown(project, stem, items):
    """Add the files an output lists for an acknowledgement ((Artifact ID, commits) pairs) to shown_file."""
    items = list(items)
    if not items:
        return
    known = read_shown(project, stem)
    for aid, commits in items:
        known[aid] = known.get(aid, set()) | set(commits or ())
    path = shown_file(project, stem)
    path.parent.mkdir(exist_ok=True)
    data = encode_json({'kind': 'shown_files', 'files': {aid: sorted(c) for aid, c in sorted(known.items())}})
    (replace_output_bytes if os.path.lexists(path) else write_output_bytes)(path, data, project)


def shown_ack(project, stem, ids, acknowledged, **given):
    """record_artifact_observations of `ids` where the AI decision `acknowledged` (--ai --reason --evidence, no bind
    or Edge decision) acknowledges only what an earlier output of this work showed: every file is recorded without
    it first; a file refused for want of an acknowledgement (SHOWN_CODES) is recorded with it only when shown_file
    lists it, with each outside commit it now names. The others stay errors, so the call stops and lists them (the
    next call may acknowledge them). Without `acknowledged` this is one record_artifact_observations with `given`
    (reason, test_run). The batch keeps its shape; `unshown` counts the errors held back."""
    batch = record_artifact_observations(project, ids, outside=committed_outside, **given)
    if acknowledged is None:
        return batch
    shown = read_shown(project, stem)
    due = [item for item in batch['results'] if item['status'] == 'error' and item['error']['code'] in SHOWN_CODES]
    again = [item['artifactId'] for item in due if item['artifactId'] in shown
             and set(item['error'].get('commits') or ()) <= shown[item['artifactId']]]
    batch['unshown'] = len(due) - len(again)
    if not again:
        return batch
    second = record_artifact_observations(project, again, outside=committed_outside, ai_decision=acknowledged)
    redone = {item['artifactId']: item for item in second['results']}
    batch['results'] = [redone.get(item['artifactId'], item) for item in batch['results']]
    batch['counts'] = {**batch['counts'], **{status: sum(r['status'] == status for r in batch['results'])
                                             for status in ('recorded', 'current', 'error')}}
    return batch


def decision_words(args, acknowledged):
    """The AI decision words a printed call carries under AI decision mode: this call's --ai, --reason and --evidence
    as given (an AI decision of this call), else the placeholders (--ai ai:<name> --reason '<why>' --evidence ...), so
    the bind needing approval is decided on that call and not on one more."""
    if acknowledged is None:
        return ('--ai', AI_NAME, *AI_DECIDE_WORDS)
    return ('--ai', args.ai, '--reason', args.reason, *[w for pair in args.evidence or () for w in ('--evidence', *pair)])


def ai_observation_next(head, again, project_arg):
    """The one next line of a first call (finish or fix) stopped on files a commit made outside the session changed,
    or on files unedited under a changed design, under AI decision mode: the same call as an AI decision
    (AI_DECISION_WORDS), recorded on every such file."""
    return [argv_line(*head, *again, *AI_DECISION_WORDS, project_arg=project_arg)]


def _prepare(project, args, change, result):
    change_set_id = args.change_set_id
    included = [_committed(project, cid, args.project) for cid in sorted(set(args.include_changes or ()))
                if cid != change_set_id]
    scope_change = {**change, 'operations': [op for item in [change, *included] for op in item['operations']],
                    'impacts': [impact for item in [change, *included] for impact in item.get('impacts', ())]}
    acknowledged = ai_acknowledgement(project, args)  # --ai --reason --evidence: the AI decision of this call
    if args.reason is not None:
        checked_text(args.reason, '--reason')
        check_observation_reason(args.reason)
    reason = None if acknowledged else args.reason
    stem = f'finish-{change_set_id[4:12]}'
    edge_ops, notes, already = _edge_ops(project, args)
    result['notes'] += notes
    proposal, unresolved, warning, keys, owed, fixes, replaced, renames, found = _binding(
        project, args, change_set_id, f'{stem}-bind', decided=acknowledged)
    if found:
        result['registeredUnchanged'] = found
    if warning:
        result['notes'].append(warning)
    if fixes:
        result['fixBindings'] = [{'path': item['path'], 'key': item['key'],
                                  **({'replaces': item['replaces'], 'reviewed': item['reviewed']}
                                     if 'replaces' in item else {}),
                                  **({'reviewedNode': True} if item.get('reviewedNode') else {})} for item in fixes]
    if replaced:
        result['replacedDeviates'] = [{k: item[k] for k in ('path', 'key', 'reviewed')} for item in replaced]
    # A reviewed binding (a Node outside the implementation layers) widens nothing this call observes or runs.
    fix_nodes = sorted({item['nodeId'] for item in fixes if not item.get('reviewedNode')})
    loop = in_loop_mode(project)
    ai = ai_decides(project)
    # Under AI decision mode --ai, --reason and --evidence on a call with --bind (or beside a bind Proposal) are the
    # bind decision: a bind that needs approval and that an AI may decide is approved and applied in this call (as
    # change --ai-decide does; withheld_bind says when it is not). They acknowledge no file, even when every --bind
    # already holds and no bind Proposal results: files nobody edited stay listed, and a file a commit made outside
    # the session changed stops with its own --ai line, without --bind (ai_observation_next).
    bind_decision = acknowledged if (proposal is not None or args.bind) else None
    # Otherwise --ai acknowledges files, but only those an earlier output of this finish showed (shown_ack): a first
    # call's --ai never acknowledges an outside commit or an unedited file before a stop listed it.
    file_decision = acknowledged if bind_decision is None and not edge_ops else None
    decided = {op['edgeId'] for op in edge_ops}
    deferred_edges(project, change, args, ai, result, decided)
    include_words = [w for item in included for w in ('--include-change', item['id'])]
    again = [*include_words, *[w for path in args.files or () for w in ('--file', path)],
             *[w for bind in args.bind or () for w in ('--bind', bind)],
             *[w for op in edge_ops for w in (_flag(op), op['edgeId'], op['reason'])]]
    # The AI acknowledgement line of a stop on files: no --bind words (by then each binding holds), so its --ai
    # acknowledges those files and decides no bind.
    again_ack = [*include_words, *[w for path in args.files or () for w in ('--file', path)],
                 *[w for op in edge_ops for w in (_flag(op), op['edgeId'], op['reason'])]]
    if unresolved or owed:
        result.update(stage='needs_binding', status='needs_binding')
        result['left'] = [{'kind': 'binding', 'path': item['path'], 'relation': item['relation'],
                           'line': f"--bind {shlex.quote(item['path'] + '=<KEY>[,<KEY>...]')}"} for item in unresolved]
        result['left'] += [{'kind': item['kind'], 'key': item['key'],
                            'line': (f"{item['key']} has no {'test ' if item['kind'] == 'spec_without_test_code' else ''}"
                                     f"code: write it, or name the file written for it: --bind {owed_bind(item)}")}
                           for item in owed]
        result['nodes'] = keys
        result['next'] = [argv_line('finish', change_set_id, *again,
                                *[w for item in unresolved for w in ('--bind', f"{item['path']}=<KEY>")],
                                *[w for item in owed for w in ('--bind', owed_bind(item))],
                                *(decision_words(args, acknowledged) if ai else ()),
                                project_arg=args.project)]
        result['notes'].append('nothing was written: give each file the Nodes it was written for (KEY,KEY; '
                               f"REL:KEY for {', '.join(BIND_RELATIONS[2:])}; the default is verifies for test code, "
                               'implements otherwise)')
        if owed:
            result['notes'].append('each Node without code has a --bind placeholder in next: replace <file> with the '
                                   'file written for it (a file another --bind names takes both values): '
                                   + '; '.join(f"{item['key']} ({item['layer']} {item['type']}) -> "
                                               f"{owed_bind(item).split('=', 1)[1]}" for item in owed))
        return result, 1

    def submitted_ok(name, proposal, observe, wait=False):
        """Run one Proposal through `change`; (stop result, exit) when it did not apply, else None. `wait`: a
        Proposal awaiting the person's approval does not stop the finish (waitingOnPerson)."""
        decide = acknowledged if name == 'edges' else bind_decision if name == 'bind' else None
        withheld = withheld_bind(project, f'{stem}-bind', proposal, renames) if name == 'bind' and decide else None
        if withheld:
            decide = None
        submitted = submit(project, args, proposal, f'{stem}-{name}', observe, decide=decide,
                           evidence=reviewed_evidence(fixes, rename_evidence(renames, args.evidence), found)
                           if name == 'bind' and decide else None)
        result[name] = {k: submitted[k] for k in ('proposal', 'status', 'changeSetId')}
        if submitted['change'].get('aiDecision'):
            result[name]['aiDecision'] = submitted['change']['aiDecision']  # decided and applied in this call
        late = submitted['change'].get('deferredReview')
        if late:
            # Applied under deferred review (approval.deferReview): finish goes on; the person reviews it later.
            result.setdefault('deferred', []).append({'changeSetId': submitted['changeSetId'], 'stage': name,
                                                      'reasons': late['reasons']})
            result['notes'].append(f"{submitted['changeSetId']} ({name}) was applied under deferred review: report it "
                                   "and its reasons to the person, who accepts it or rolls it back (inspan gui, or "
                                   "inspan change-review in their own terminal)")
        if submitted['exit'] in (0, OBSERVE_INCOMPLETE):
            return None
        if wait and submitted['exit'] == CHANGE_APPROVAL:
            result.setdefault('waitingOnPerson', []).append(edge_waiting(submitted, args))
            return None
        result.update(stage=name, status=submitted['status'], change=submitted['change'],
                      next=submitted['change']['next'])
        if submitted['exit'] == CHANGE_APPROVAL:
            # Say what this call did before it stopped: an applied bind and observations already recorded stay.
            done = ([f"bind applied as {result['bind']['changeSetId']}"]
                    if name != 'bind' and result.get('bind') else [])
            recorded = (result.get('observations') or {}).get('recorded') or 0
            if recorded:
                done.append(f"{recorded} observation{'s' if recorded != 1 else ''} recorded")
            decide, renamed = rename_decision(ai_decide_steps(submitted['change'], args.project),
                                              renames if name == 'bind' else ())
            same = name == 'bind' and bool(decide) and (args.ai is None or bool(withheld))
            if same:
                # One call decides it: this finish call with the AI decision, not approve --ai and finish again.
                why = RENAME_DECIDE_WHY if body_changed(renames) else AI_DECIDE_WORDS[1]
                decide = {'decideArgv': same_call(args, '--ai', AI_NAME, '--reason', why, *AI_DECIDE_WORDS[2:]),
                          'decideSameCall': True}
            result.update(decide)
            result['notes'].append(approval_note(bool(decide), ', '.join(done) + '; no finish token was written yet'
                                                 if done else 'nothing was observed', same_call=same,
                                                 withheld=bool(withheld)))
            if renamed:
                result['notes'].append(renamed)
            if withheld:
                result['notes'].append(withheld)
        return result, submitted['exit']

    def observe(scope, reason):
        """Observe the scope; (stop result, 1) when a file could not be recorded, else None. A file a commit made
        outside the session changed needs --reason (outside loop mode), --test-run or, under AI decision mode, the AI
        decision of --ai --reason --evidence (COMMITTED_OUTSIDE)."""
        batch = (shown_ack(project, stem, scope.ids, file_decision, reason=reason, test_run=test_run_arg(args))
                 if scope.ids else None)
        counts = result.setdefault('observations', {'recorded': 0, 'current': 0, 'error': 0, 'skipped': []})
        if batch is None:
            return None
        counts['recorded'] += batch['counts']['recorded']
        counts['current'] = batch['counts']['current']
        counts['error'] = batch['counts']['error']
        counts['skipped'] = [s['path'] for s in batch['skipped']]
        errors = [item for item in batch['results'] if item['status'] == 'error']
        if not errors:
            return None
        result.update(stage='observe', status='needs_reason')
        groups, left, outside = {}, [], []
        for item in errors:
            if item['error']['code'] == 'COMMITTED_OUTSIDE':
                outside.append({'artifactId': item['artifactId'],
                                'path': scope.paths.get(item['artifactId'], item['artifactId']),
                                'commits': item['error'].get('commits') or [], 'keys': item['error'].get('keys') or []})
                continue
            if item['error']['code'] != 'DESIGN_CHANGE_UNACKNOWLEDGED':
                left.append({'kind': 'observation', 'artifactId': item['artifactId'], 'line': item['error']['message']})
                continue
            for key in scope.under.get(item['artifactId']) or ['-']:
                groups.setdefault(key, []).append(scope.paths.get(item['artifactId'], item['artifactId']))
        left += [{'kind': 'unedited_under_changed_node', 'key': key, 'paths': paths,
                  'line': (f"{key} changed and these files did not: {', '.join(paths)}; compare each with "
                           f"inspan get {key}" if key != '-' else f"unchanged files under the changed design: "
                           f"{', '.join(paths)}")} for key, paths in groups.items()]
        result['left'] = left + outside_items(outside)
        if ai and (outside or groups):
            # Under AI decision mode one AI decision acknowledges them all (no impact review or test run is owed),
            # on a later call: this output shows them (shown_file).
            remember_shown(project, stem, [(item['artifactId'], item['error'].get('commits')) for item in errors
                                           if item['error']['code'] in SHOWN_CODES])
            result['next'] = ai_observation_next(('finish', change_set_id), again_ack, args.project)
            if args.bind and acknowledged is not None:
                result['notes'].append('the --ai of a call with --bind decides the bind only: it acknowledged none '
                                       'of these files; the next line (no --bind) does, once you compared them')
            elif batch.get('unshown'):
                result['notes'].append(UNSHOWN_NOTE)
            result['notes'].append('no token was written: ' + (
                OUTSIDE_NOTE_AI if outside else
                'these files sit under a Node this ChangeSet changed and their bytes did not change: compare each '
                'with its Node, then run the next line with what you compared and what it showed (an AI decision, '
                'listed by inspan decisions)'))
        elif outside:
            result['next'] = ([argv_line('artifact-observation', 'record', item['artifactId'], *reason_words(project),
                                         project_arg=args.project) for item in outside]
                              + [argv_line('finish', change_set_id, '--test-run', '<TR>', *again,
                                           project_arg=args.project)]
                              if loop else
                              [argv_line('finish', change_set_id, '--reason', REASON_PLACEHOLDER, *again,
                                         project_arg=args.project)])
            result['notes'].append('no token was written: ' + (OUTSIDE_NOTE_LOOP if loop else OUTSIDE_NOTE))
        elif groups:
            result['next'] = [argv_line('finish', change_set_id, *(('--test-run', '<TR>') if loop else
                                                                     ('--reason', REASON_PLACEHOLDER)), *again,
                                    project_arg=args.project)]
            result['notes'].append('these files sit under a Node this ChangeSet changed and their bytes did not '
                                   'change: look at each and say what you inspected with '
                                   + ('--test-run (a passed run recorded after their latest observation)' if loop
                                      else '--reason')
                                   + '; no token was written'
                                   + ('; no Edge was decided yet' if edge_ops and not result['edges'] else ''))
        return result, 1

    if proposal is not None:
        if renames:
            result['unitRenames'] = rename_output(renames)
        stop = submitted_ok('bind', proposal, True)
        if stop:
            return stop
    # Edges decided before by an Edge-decision ChangeSet (applied after the person's approval): Core observes their
    # files with the decisions as the reason, so a re-run never asks --reason for files nobody touched.
    deciders = _deciders(project, already)
    for decider in sorted(set(deciders.values())):
        done = observe_change_set(project, decider, outside=committed_outside)
        counts = result.setdefault('observations', {'recorded': 0, 'current': 0, 'error': 0, 'skipped': []})
        counts['recorded'] += done['counts']['recorded']
        result['edges'] = result['edges'] or {'proposal': None, 'status': 'applied', 'changeSetId': decider}
    unedited = {}  # files nobody edited under the changed design, left unobserved (info, never a stop)

    def observable(scope):
        """`scope` without the files nobody edited under a changed design (when no --reason is given): those are
        listed, not observed; the test code of the run among them is observed with TEST_CODE_REASON."""
        if args.reason is None or acknowledged is not None:
            # --ai with --confirm-edge/--reject-edge or a bind Proposal is their decision: files nobody edited stay
            # listed. Otherwise --ai acknowledges only the ones an earlier output listed (shown_file).
            scope.ids, left, recorded = split_unedited(project, scope.ids, scope.tests,
                                                       f'inspan finish {change_set_id}')
            if file_decision is not None:
                shown = read_shown(project, stem)
                back = [aid for aid in left if aid in shown]
                scope.ids = sorted({*scope.ids, *back})
                left = {aid: value for aid, value in left.items() if aid not in shown}
            unedited.update(left)
            counts = result.setdefault('observations', {'recorded': 0, 'current': 0, 'error': 0, 'skipped': []})
            counts['recorded'] += recorded
        return scope

    scope = _scope(project, scope_change, fix_nodes)
    if scope.warning:
        result['notes'].append(scope.warning)
    if scope.contextOnly:
        result['contextOnly'] = scope.contextOnly
    # The design change of this ChangeSet first, with the caller's --reason; then the Edges decided here.
    stop = observe(observable(scope), reason)
    if stop:
        return stop
    if scope.baseline:
        # Dead or stale files of the changed Nodes never observed: a first baseline, outside the token and the gate.
        batch = record_artifact_observations(project, sorted(scope.baseline), outside=committed_outside)
        result['observations']['recorded'] += batch['counts']['recorded']
        done = {item['artifactId'] for item in batch['results'] if item['status'] == 'recorded'}
        result['baselines'] = [{'artifactId': aid, 'path': path, 'condition': state,
                                'line': f"{path} is marked {state}: observed once as a baseline only "
                                        f"({state}: still a known gap, outside this change's gate)"}
                               for aid, (path, state) in sorted(scope.baseline.items(), key=lambda i: i[1])
                               if aid in done]
    # An Edge request of this change approved after an earlier stop (an AI decision, or the person's) is applied
    # first, so a bare re-run never leaves it; then the Edges decided in this call.
    draft = edge_draft(stem, change_set_id, edge_ops)
    earlier = approved_edges(project, args, stem, draft, result)
    if edge_ops:
        stop = submitted_ok('edges', draft, True, wait=True)
        if stop:
            return stop
    if earlier or (edge_ops and not result.get('waitingOnPerson')):
        # `change --observe` observed the files near the decided Edges (Core's Edge-decision reason); the files
        # of this change are observed again in case a decision reopened one.
        stop = observe(observable(_scope(project, scope_change, fix_nodes)), reason)
        if stop:
            return stop
        deferred_edges(project, change, args, ai, result, decided)
    batch_skipped = result.get('observations', {}).get('skipped')
    scope = _scope(project, scope_change, fix_nodes)
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        observed = []
        for artifact_id in scope.ids:
            if artifact_id in unedited:
                continue
            records = observation_records(root, artifact_id)
            if records:
                observed.append({'artifactId': artifact_id, 'observationId': records[-1]['id']})
        fresh = observations_fresh(root, query, observed)
        coverage = (prepare_test_coverage(root, query, [change_set_id, *[item['id'] for item in included]],
                                          observed, extra=fix_nodes) if included else None)
    if not fresh or batch_skipped:
        result.update(stage='observe', status='observe_failed')
        result['notes'].append('a file in scope has no current observation (missing, unreadable, or changed '
                               'meanwhile): fix it and run this command again')
        return result, 1
    applied_edges = result['edges'] if result['edges'] and result['edges']['status'] == 'applied' else None
    token = {'kind': 'finish_token', 'changeSetId': change_set_id, 'startedAt': utc_now(), 'observations': observed,
             **({'coverage': coverage} if coverage else {}),
             **({'edgesChangeSetId': applied_edges['changeSetId']} if applied_edges else {}),
             **({'bindChangeSetId': result['bind']['changeSetId']} if result['bind'] else {}),
             **({'fixNodeIds': fix_nodes} if fix_nodes else {})}
    path = _token_path(project, change_set_id)
    path.parent.mkdir(exist_ok=True)
    data = encode_json(token)
    (replace_output_bytes if path.exists() else write_output_bytes)(path, data, project)
    result.update(stage='observed', status='observed', token=shown_path(path))
    if coverage:
        result['coveredChangeSets'] = coverage['changeSetIds']
    if unedited:
        result['unedited'] = unedited_items(unedited, reason_words(project))
        if ai:
            remember_shown(project, stem, [(aid, ()) for aid in unedited])
        result['notes'].append(f"{len(unedited)} file{'s' if len(unedited) != 1 else ''} under the changed design did "
                               "not change and were not observed (unedited): they stay stale in open-items, outside "
                               "this change's gate; record one with --reason only if you compared it")
    waiting = result.get('waitingOnPerson')
    if waiting:
        recorded = result['observations']['recorded']
        result['notes'].append(f"{recorded} observation{'s were' if recorded != 1 else ' was'} recorded; "
                               + waiting_note(waiting) + '. Go on with your tests')
    reviews, contexts = _open_reviews(project, args, _work_ids(change_set_id, token))
    review_words = [w for item in reviews for w in ('--review', item, '<disposition>', '<why>')]
    if review_words:
        review_words += ['--actor', '<your name>']
        result['notes'].append('judge each impact candidate in that command (no_change, review_required, '
                               'change_required or information_required, and why): '
                               + '; '.join(f"{target} ({contexts[target]})" for target in reviews))
    if scope.contextOnly:
        result['notes'].append('files under impact candidates whose bytes did not change were not observed now: '
                               "--review KEY observes them with that review's reason ("
                               + '; '.join(f"{key}: {', '.join(paths)}" for key, paths in scope.contextOnly.items())
                               + ')')
    out = shown_path(project.parent / TEST_OUT)
    result['next'] = [test_next(('finish', change_set_id), review_words, out, args.project)]
    return result, 0


def test_next(head, words, out, project_arg):
    """The line for after the tests: `<your test command> > OUT 2>&1; inspan HEAD --ran $? --output OUT WORDS --
    <your test command>`, with its argv (`<exit code>` for $?) and the shell part as `before`."""
    command = argv_line(*head, '--ran', '$?', '--output', out, *words, project_arg=project_arg)
    shell = f"{TEST_PLACEHOLDER} > {shlex.quote(out)} 2>&1"
    line = Cmd(f"{shell}; " + command.replace("'$?'", '$?') + f" -- {TEST_PLACEHOLDER}")
    line.argv = [('<exit code>' if word == '$?' else word) for word in command.argv] + ['--', TEST_PLACEHOLDER]
    line.before = shell
    return line


def _work_ids(change_set_id, token):
    """The ChangeSets of one finish: the finished one, and the bind and Edge ChangeSets its token names."""
    return {change_set_id, *token.get('coverage', {}).get('changeSetIds', ()),
            *(token.get(key) for key in ('bindChangeSetId', 'edgesChangeSetId') if token.get(key))}


def _open_reviews(project, args, work):
    """`[CHG:]KEY` of each impact candidate the AI judges (not a strict layer) with no current review, over the
    ChangeSets of this finish (`work`): this ChangeSet's own first."""
    found = []
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        history = HistoryQuery(root)
        committed = history.committed_changes()
        reverted = reverted_change_sets({entry['changeSetId']: entry['record'] for entry in committed})
        reader = ReviewStatus(root, history, query)
        for entry in committed:
            change_set_id = entry['changeSetId']
            if change_set_id not in work or change_set_id in reverted or not entry['record'].get('impacts'):
                continue
            try:
                status = reader.status(change_set_id)
            except (ValueError, OSError):
                continue
            for item in status['items']:
                node = query.nodes.get(item['nodeId'])
                tracked = item['state'] == 'current' and item['implementationFreshness'] == 'stale'
                if node is None or not (item['state'] in ('unreviewed', 'stale') or tracked):
                    continue
                if approval_mode(query.config, [node['layer']]) == 'strict':
                    continue  # the person's: open-items gives them its record line
                target = node['key'] if change_set_id == args.change_set_id else f"{change_set_id}:{node['key']}"
                why = ('its reviewed files changed since' if tracked else
                       'reviewed before, the design changed since' if item['state'] == 'stale' else 'not reviewed yet')
                trigger = (entry['record'].get('trigger') or {}).get('reason') or ''
                context = f"{node['title']}: {why}" + (f"; {change_set_id[:12]} was: {trigger[:80]}"
                                                       if change_set_id != args.change_set_id and trigger else '')
                found.append((target, context))
    found.sort(key=lambda pair: ':' in pair[0])
    return [target for target, _ in found], {target: context for target, context in found}


def _flag(op):
    return '--confirm-edge' if op['changes'][0]['value'] == 'confirmed' else '--reject-edge'


def _edge_label(item):
    return f"{item['edgeId']} {item['type']} {item['fromKey'] or item['from']} -> {item['toKey'] or item['to']}"


# What a decision of one adds to a finish call (first or --ran): under AI decision mode the AI decision too, so the
# call records it and applies the Edge request at once.
EDGE_WORDS = "--confirm-edge EDGE '<why>' (or --reject-edge)"
EDGE_AI_WORDS = "--ai ai:<name> --reason '<why>' --evidence <what you checked> '<what it showed>'"


def edge_draft(stem, change_set_id, edge_ops):
    """The Proposal of the Edges decided in this call (--confirm-edge/--reject-edge), or None."""
    if not edge_ops:
        return None
    decisions = '; '.join(f"{op['edgeId']} {op['changes'][0]['value']}: {op['reason']}" for op in edge_ops)
    # Named by its operations: a later decision of other Edges in the same finish is another Proposal ID.
    digest = hashlib.sha256(encode_json(edge_ops)).hexdigest()[:8]
    return proposal_draft(f'prop_{stem.replace("-", "_")}_edges_{len(edge_ops)}_{digest}',
                          f'Decide suggested Edges for {change_set_id} (inspan finish): {decisions}'[:REASON_LIMIT],
                          edge_ops)


def approved_edges(project, args, stem, draft, result):
    """Apply each Edge request of this change (design/<stem>-edges-N) approved after an earlier stop and not
    applied yet (approved_requests: an AI decision under AI decision mode, or the person's), except the one this
    call's draft names (submit takes it); the applied ones, the newest last in `result['edges']`."""
    applied = approved_requests(project, args, f'{stem}-edges', True, skip=draft['operations'] if draft else None)
    for done in applied:
        result['edges'] = {k: done[k] for k in ('proposal', 'status', 'changeSetId')}
        result['notes'].append(f"{done['changeSetId']} (edges) applied: " + ' '.join(done['change']['notes']))
    return applied


def deferred_edges(project, change, args, ai, result, decided=()):
    """Set (or drop) result['deferredEdges']: the suggested Edges near this change nobody decided in this call."""
    deferred = [item for item in _deferred_edges(project, change, args, ai) if item['edgeId'] not in decided]
    result.pop('deferredEdges', None)
    if deferred:
        result['deferredEdges'] = {'edges': deferred, 'optional': True,
                                   'line': argv_line('open-items', '--category', 'edges', project_arg=args.project)
                                   + ' (or the GUI Review tab)'}


def same_call(args, *extra):
    """The argv of this finish call (first, or --ran with its test command after --) with `extra` words added."""
    words = ['finish', args.change_set_id]
    if args.ran is not None:
        words += ['--ran', str(args.ran)]
        if args.output is not None:
            words += ['--output', str(args.output)]
        words += [w for count in ('passed', 'failed', 'skipped') if getattr(args, count) is not None
                  for w in (f'--{count}', str(getattr(args, count)))]
        words += [w for name in args.failed_tests or () for w in ('--failed-test', name)]
        words += [w for path in args.test_files or () for w in ('--test-file', path)]
        words += [w for key in args.nodes or () for w in ('--node', key)]
        words += [w for review in args.review or () for w in ('--review', *review)]
        words += ['--actor', args.actor] if args.actor else []
    else:
        words += [w for cid in getattr(args, 'include_changes', None) or () for w in ('--include-change', cid)]
        words += [w for path in args.files or () for w in ('--file', path)]
        words += [w for bind in args.bind or () for w in ('--bind', bind)]
    words += [w for flag in EDGE_STATES for pair in getattr(args, flag[2:].replace('-', '_')) or ()
              for w in (flag, *pair)]
    argv = ['inspan', *words, *extra, *(['--project', str(args.project)] if args.project is not None else [])]
    return argv + (['--', *args.argv] if args.ran is not None and args.argv else [])


def edge_waiting(submitted, args):
    """The waitingOnPerson item of an Edge request that stopped for approval. Under AI decision mode one the AI may
    decide carries decideArgv: this same finish call with the AI decision, which records it and applies the request
    at once; `next` stays the person's line."""
    item = {'changeSetId': submitted['changeSetId'], 'stage': 'edges', 'next': submitted['change']['next']}
    if submitted['change'].get('aiDecidable') and args.ai is None:
        item['decideArgv'] = same_call(args, '--ai', AI_NAME, *AI_DECIDE_WORDS)
    return item


def waiting_note(waiting):
    if any(item.get('decideArgv') for item in waiting):
        return ("the Edge decision needs an AI decision (AI decision mode): if you still want it, run its decideArgv "
                "(this call with --ai, --reason and --evidence: it records the decision and applies it); it is "
                "optional and nothing waits on it")
    return ("the Edge decision waits for the person's approval (waitingOnPerson: hand them its line; its apply "
            "--observe records the files near the Edges); nothing waits on it")


def _deferred_edges(project, change, args, ai=False):
    """Suggested Edges the AI may decide (open-items `edges`, owner ai: a balanced or autonomous approval mode, or
    any mode under AI decision mode, `ai`) with an end this ChangeSet touched: listed, never blocking and optional
    (EDGES_OPTIONAL), decided with --confirm-edge or --reject-edge only when the work needs it (`askWhenUnclear`
    under a balanced mode, as open-items says). `createdHere` tells the Edges this ChangeSet created from older ones
    it only touches."""
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    touched = {op['targetId'] for op in change['operations'] if op.get('entity') == 'node'}
    created = {op['targetId'] for op in change['operations'] if op.get('entity') == 'edge' and op.get('action') == 'create'}
    found = []
    for edge in sorted(query.edges.values(), key=lambda e: (e['id'] not in created, e['id'])):
        if edge['status'] != 'suggested' or not (touched & {edge['from'], edge['to']} or edge['id'] in created):
            continue
        layers = [query.nodes[n]['layer'] for n in (edge['from'], edge['to']) if n in query.nodes]
        mode = approval_mode(query.config, layers)
        if mode == 'strict' and not ai:
            continue  # the person's (open-items: for you to decide)
        item = {'edgeId': edge['id'], 'type': edge['type'], 'from': edge['from'], 'to': edge['to'],
                'fromKey': query.nodes.get(edge['from'], {}).get('key'), 'toKey': query.nodes.get(edge['to'], {}).get('key')}
        found.append({'edgeId': edge['id'], 'label': _edge_label(item), 'createdHere': edge['id'] in created,
                      'askWhenUnclear': mode == 'balanced' and not ai,
                      'line': f"--confirm-edge {edge['id']} '<why>' (or --reject-edge)"
                              + (f" {EDGE_AI_WORDS}" if ai else '')})
    return found


# --- second call --------------------------------------------------------------------------------------------------

def run_counts(args):
    flags = {name: getattr(args, name) for name in ('passed', 'failed', 'skipped')}
    given = {k: v for k, v in flags.items() if v is not None}
    if given and len(given) < 3:
        raise CLIError("INVALID_INPUT", "give all of --passed, --failed and --skipped, or none")
    parsed = None
    if args.output is not None:
        try:
            parsed = parse_counts(args.output.read_text(encoding='utf-8', errors='replace'))
        except OSError as exc:
            raise CLIError("INVALID_INPUT", f"--output cannot be read: {exc}") from exc
    if parsed and given and parsed != given:
        raise TestRunError('INVALID_TEST_RUN', f"--passed/--failed/--skipped {given} differ from the summary in "
                                               f"{args.output}: {parsed}")
    counts = parsed or (given if given else None)
    if counts is None:
        where = f"no test summary in {args.output}" if args.output is not None else "no --output"
        raise TestRunError('INVALID_TEST_RUN', f"{where}: give --passed, --failed and --skipped")
    return counts


def output_after(args, token, again):
    """Refuse --output written before the token's time: old output is never attached."""
    if args.output is None:
        return
    started = datetime.fromisoformat(token['startedAt'].replace('Z', '+00:00')).timestamp()
    try:
        written = args.output.stat().st_mtime
    except OSError as exc:
        raise CLIError("INVALID_INPUT", f"--output cannot be read: {exc}") from exc
    if written < started:
        raise TestRunError('INVALID_TEST_RUN', f"{shown_path(args.output)} was written before {again} observed the "
                                               "files: run your tests again; old output is never attached")


def _load_token(project, args, required=True):
    change_set_id = args.change_set_id
    path = _token_path(project, change_set_id)
    try:
        token = load_object(path)
    except (OSError, ValueError, CLIError):
        token = None
    if not isinstance(token, dict) or token.get('kind') != 'finish_token' or token.get('changeSetId') != change_set_id:
        if not required:
            return {}
        line = first_call_line(project, args)
        raise CLIError("INVALID_INPUT", f"no observation token of {change_set_id}: the first call has not observed this "
                                        "change yet (a bind request decided after its stop is applied by that call). "
                                        f"Run {line}, then your tests again, then this --ran call",
                       nextArgv=[line.argv])
    return token


def bind_words(project, proposal):
    """The `--bind PATH=REL:KEY,...` words that draft the bindings of a bind Proposal again (each binding with its
    relation named), in operation order; [] when it binds nothing a --bind can name."""
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    found = {}
    for op in proposal.get('operations') or ():
        if not isinstance(op, dict):
            continue
        if op.get('action') == 'create_artifact':
            artifact = op.get('artifact') if isinstance(op.get('artifact'), dict) else {}
            path, bindings = artifact.get('path'), artifact.get('bindings') or []
        elif op.get('action') == 'update_artifact':
            path = (query.artifacts.get(op.get('artifactId')) or {}).get('path')
            bindings = [change.get('value') for change in op.get('changes') or ()
                        if isinstance(change, dict) and change.get('op') == 'add'
                        and str(change.get('path', '')).startswith('/bindings/')]
        else:
            continue
        for binding in bindings:
            if not isinstance(path, str) or not isinstance(binding, dict) or binding.get('relation') not in BIND_RELATIONS:
                continue
            node = query.nodes.get(binding.get('nodeId')) or {}
            found.setdefault(path, []).append(f"{binding['relation']}:{node.get('key') or binding.get('nodeId')}")
    return [word for path, keys in found.items() for word in ('--bind', f"{path}={','.join(keys)}")]


def first_call_line(project, args):
    """The first call a --ran call names when it finds no token: this ChangeSet's finish with the --bind words of its
    newest bind Proposal not yet applied (a request decided since its stop is applied by that call), and under AI
    decision mode the AI decision words while that request is undecided (one call decides, applies and observes)."""
    change_set_id = args.change_set_id
    words = []
    try:
        pending = next(_uncommitted(project, f'finish-{change_set_id[4:12]}-bind'), None)
        if pending is not None:
            path, proposal = pending
            words = bind_words(project, proposal)
            if _decided(path) is None and ai_decides(project):
                words += ['--ai', AI_NAME, *AI_DECIDE_WORDS]
    except (HistoryError, CLIError, OSError, ValueError):
        words = []
    return argv_line('finish', change_set_id, *words, project_arg=args.project)


def _decide_edges_after(project, args, change, token, result):
    """The Edge part of a --ran call: the Edges it decides (--confirm-edge/--reject-edge; under AI decision mode with
    --ai, --reason and --evidence, the AI decision that approves the request in this call) and any Edge request of
    this change approved after an earlier stop are applied before the run is recorded. Their --observe records the
    files near the Edges again under the new design; a token observation whose file was recorded again with the same
    bytes moves to that observation (the token is written again, its time kept), so the run is recorded against
    current observations. Nothing is decided when a file of the token changed (the run is refused as
    STALE_OBSERVATION). Returns the token."""
    stem = f'finish-{args.change_set_id[4:12]}'
    acknowledged = ai_acknowledgement(project, args)
    edge_ops, notes, _ = _edge_ops(project, args)
    draft = edge_draft(stem, args.change_set_id, edge_ops)
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        if not observations_fresh(root, query, token['observations']):
            return token
    result['notes'] += notes
    applied = approved_edges(project, args, stem, draft, result)
    if draft is not None:
        submitted = submit(project, args, draft, f'{stem}-edges', True, decide=acknowledged)
        result['edges'] = {k: submitted[k] for k in ('proposal', 'status', 'changeSetId')}
        if submitted['exit'] == CHANGE_APPROVAL:
            result.setdefault('waitingOnPerson', []).append(edge_waiting(submitted, args))
            result['notes'].append(waiting_note(result['waitingOnPerson']))
        elif submitted['exit'] in (0, OBSERVE_INCOMPLETE):
            applied.append(submitted)
        else:
            errors = (submitted['change'].get('validation') or {}).get('errors') or []
            result['notes'].append(f"the Edge decision was not applied ({submitted['status']}"
                                   + (': ' + '; '.join(map(str, errors)) if errors else '') + ')')
    if not applied:
        return token
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        observed = []
        for item in token['observations']:
            records = observation_records(root, item['artifactId'])
            latest = records[-1] if records else None
            before = next((r for r in records if r['id'] == item['observationId']), None)
            if (latest is not None and before is not None and latest['id'] != before['id']
                    and latest['request']['file'] == before['request']['file']
                    and observation_status(root, query, item['artifactId'], latest)['state'] == 'current'):
                item = {'artifactId': item['artifactId'], 'observationId': latest['id']}
            observed.append(item)
    token = {**token, 'observations': observed, 'edgesChangeSetId': applied[-1]['changeSetId']}
    replace_output_bytes(_token_path(project, args.change_set_id), encode_json(token), project)
    return token


def _carry(project, args, token):
    """The token with the observations carry_observations brings forward (a file whose registration alone changed
    after the first call, e.g. a test unit rename applied in between, observed again with the same bytes), written
    back when one moved; the paths are noted on `args`."""
    items, carried = carry_observations(project, token['observations'])
    if carried:
        token = {**token, 'observations': items}
        replace_output_bytes(_token_path(project, args.change_set_id), encode_json(token), project)
    args.carried = carried
    return token


def _record_run(project, args, change, token):
    """The recorded run, or (None, why) when no registered test code verifies the change (no --node/--test-file):
    nothing is recorded then (not_recorded)."""
    change_set_id = args.change_set_id
    if not args.argv:
        raise CLIError("INVALID_INPUT", "give the test command you ran after --: ... --ran $? -- node --test tests/")
    first = argv_line('finish', change_set_id)
    output_after(args, token, first)
    coverage = token.get('coverage')
    if coverage and (args.nodes or args.test_files):
        raise CLIError('INVALID_INPUT', 'shared test scope was frozen before the tests; --node and --test-file '
                       'cannot change it after the run')
    if not coverage:
        token = _carry(project, args, token)
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        if coverage and not coverage_fresh(root, query, coverage):
            raise TestRunError('STALE_OBSERVATION', 'shared run inputs or design changed after preparation; '
                               'prepare the complete scope again and run fresh tests')
        if not observations_fresh(root, query, token['observations']):
            raise TestRunError('STALE_OBSERVATION', f"a file changed after {first} observed "
                                                    "it: run that again, then your tests; old output is never attached")
        nodes = [node_ref(project, key, query) for key in args.nodes or ()]
        tests = draft_files(project, args.test_files) if args.test_files else None
        try:
            node_ids, artifact_ids = ((coverage['nodeIds'], coverage['artifactIds']) if coverage else
                                     run_targets(query, change, nodes, tests, extra=token.get('fixNodeIds', ())))
        except TestRunError as exc:
            if getattr(exc, 'no_test_code', False):
                return None, str(exc)
            raise
        observed = {item['artifactId']: item['observationId'] for item in token['observations']}
        for artifact_id in artifact_ids:
            records = observation_records(root, artifact_id)
            if artifact_id not in observed or not records or records[-1]['id'] != observed[artifact_id]:
                path = query.artifacts.get(artifact_id, {}).get('path', artifact_id)
                raise TestRunError('STALE_OBSERVATION', f"{path} was not observed by {first} "
                                                        "before the tests (or was observed again since): run that "
                                                        "again, then your tests")
    counts = run_counts(args)
    output = f"; output {shown_path(args.output)}" if args.output is not None else ''
    if args.failed_tests:
        counts = {**counts, 'failures': list(args.failed_tests)}
    run = {'changeSetId': change_set_id, 'nodeIds': node_ids, 'artifactIds': artifact_ids,
           'command': {'argv': list(args.argv), 'cwd': '.'}, 'startedAt': token['startedAt'], 'finishedAt': utc_now(),
           'exitCode': args.ran, 'summary': counts,
           'note': f"inspan finish: the times bracket the run (observed before it, recorded after it){output}"}
    if coverage:
        if counts['skipped']:
            raise TestRunError('INVALID_TEST_RUN', 'shared coverage needs no skipped tests; no run was recorded. '
                               'Run the complete frozen suite, then report its result')
        run['coverage'] = coverage
        output_hash = hashlib.sha256(args.output.read_bytes()).hexdigest() if args.output is not None else None
        identity = document_hash({'run': {k: v for k, v in run.items() if k != 'finishedAt'},
                                  'outputHash': output_hash})
        receipt = token.get('testRunReceipt')
        if receipt:
            if receipt['identity'] != identity:
                raise TestRunError('INVALID_TEST_RUN', 'this preparation already has a different run report; '
                                   'prepare again before executing another test command')
            run = receipt['run']
        else:
            # Save the exact request before publication: retrying an interrupted write returns the same tr_ ID.
            token = {**token, 'testRunReceipt': {'identity': identity, 'run': run}}
            replace_output_bytes(_token_path(project, change_set_id), encode_json(token), project)
    return record_test_run(project, run)['record'], None


def carried_note(paths):
    return (f"observed again with the same bytes: {', '.join(paths)} (only the file's registration changed after the "
            "first call, e.g. a test unit rename); the run is recorded against those observations")


def unverified_note(project, node_ids):
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    keys = sorted(query.nodes[n]['key'] for n in node_ids if n in query.nodes)
    return (f"unverified: {', '.join(keys) or 'this change'} {'has' if len(keys) == 1 else 'have'} no registered test "
            "code: no test run was recorded; say so in your handoff")


def _latest_run(project, change_set_id):
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        items = runs_from(root, query, change_set_id)['items']
    found = items[0]['record'] if items and items[0]['freshness'] == 'current' else None
    if found is None:
        raise CLIError("INVALID_INPUT", f"--review cites the newest test run of {change_set_id}, and it is not current: "
                                        "record one (inspan finish ... --ran) or use inspan impact-review record")
    return found


def _plan_reviews(project, args):
    """[(ChangeSet, Node ID, key, disposition, reason)] of --review, checked before anything is recorded."""
    if not args.review:
        return []
    actor = args.actor
    if not actor or not actor.strip() or actor.strip() == RECORD_PLACEHOLDERS['actor'] or actor.strip().startswith('<'):
        raise CLIError("INVALID_INPUT", "--review needs --actor with your name")
    from .history import review_actor  # late: history's CLI module is not needed otherwise
    _, args.actor = review_actor(project, 'agent', actor)  # ai:<name> under AI decision mode
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        reader = ReviewStatus(root, HistoryQuery(root), query)
        candidates = {}
        for target, _, _ in args.review:
            change_set_id = target.rpartition(':')[0] or args.change_set_id
            if change_set_id not in candidates:
                try:
                    candidates[change_set_id] = {i['nodeId'] for i in reader.status(change_set_id)['items']}
                except (ValueError, OSError) as exc:
                    raise CLIError("INVALID_INPUT", f"--review {target}: {exc}") from exc
    planned, seen = [], set()
    for target, disposition, reason in args.review:
        change_set_id, sep, key = target.rpartition(':')
        change_set_id = change_set_id if sep else args.change_set_id
        if disposition == 'addressed':
            raise CLIError("INVALID_INPUT", "addressed names its follow-up ChangeSet: inspan impact-review record "
                                            "--disposition addressed --follow-up <chg>")
        if disposition not in REVIEW_DISPOSITIONS:
            raise CLIError("INVALID_INPUT", f"--review {target}: disposition is one of {', '.join(REVIEW_DISPOSITIONS)}")
        checked_text(reason, f"--review {target}")
        node_id = node_ref(project, key, query)
        node = query.nodes.get(node_id)
        if node is None:
            raise CLIError("INVALID_INPUT", f"--review {target}: unknown Node")
        if node_id not in candidates[change_set_id]:
            raise CLIError("INVALID_INPUT", f"--review {target}: not an impact candidate of {change_set_id}")
        if (change_set_id, node_id) in seen:
            raise CLIError("INVALID_INPUT", f"--review {target} is given twice")
        seen.add((change_set_id, node_id))
        if approval_mode(query.config, [node['layer']]) == 'strict':
            raise CLIError("INVALID_INPUT", f"--review {target}: {node['layer']} is strict, so the person judges this "
                                            "candidate: hand them its record line from inspan open-items")
        planned.append((change_set_id, node_id, key, disposition, reason))
    return planned


def _candidate_files(project, node_id):
    """Artifact IDs of the files bound to an impact candidate (no condition): what its review tracks."""
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    return sorted(a['id'] for a in query.artifacts.values()
                  if 'condition' not in a and any(b['nodeId'] == node_id for b in a['bindings']))


def _reviews(project, args, planned, run):
    """Record each planned review, attributed to the agent, with the test run as its evidence (`run` None: the
    session's reported command, unverified). The candidate's files are observed first, with the review as the
    reason: what the reviewer judged is what was inspected."""
    actor = args.actor
    if run is not None:
        request = run['request']
        summary = request['summary']
        described = (f"{shlex.join(request['command']['argv'])}: exit {request['exitCode']}, {summary['passed']} "
                     f"passed, {summary['failed']} failed, {summary['skipped']} skipped")
        proof = [{'reference': run['id'], 'description': described}]
        verdict = {'passed': 'passed', 'failed': 'failed'}.get(run['outcome'], 'unverified')
    else:
        proof = [{'reference': 'session_reported_command',
                  'description': f"{shlex.join(args.argv or ['-'])}: exit {args.ran} (no test code verifies the "
                                 "change: no test run was recorded)"}]
        verdict = 'unverified'
    results = []
    for change_set_id, node_id, key, disposition, reason in planned:
        assessment = {'actor': {'kind': 'agent', 'name': actor}, 'disposition': disposition, 'reason': reason,
                      'evidence': proof, 'followUpChangeSetIds': [],
                      'validation': {'semantic': {'status': 'unverified', 'evidence': []},
                                     'implementation': {'status': verdict,
                                                        'evidence': proof if verdict != 'unverified' else []}}}
        row = {'changeSetId': change_set_id, 'nodeId': node_id, 'key': key, 'disposition': disposition}
        try:
            files = _candidate_files(project, node_id)
            if files:
                why = f"impact review {key} ({disposition}): {reason}"[:REASON_LIMIT]
                batch = record_artifact_observations(project, files, outside=committed_outside, reason=why)
                row['observed'] = batch['counts']['recorded']
                failed = [item for item in batch['results'] if item['status'] == 'error']
                if failed:
                    raise ArtifactObservationError(failed[0]['error']['code'], failed[0]['error']['message'])
            done = assess_impact(project, change_set_id, node_id, assessment, track_artifacts=True)
            row.update(status=done['status'], recordId=done['record']['id'])
        except (ValueError, OSError) as exc:
            row.update(status='error', error={'code': getattr(exc, 'code', 'INVALID_INPUT'), 'message': str(exc),
                                              **getattr(exc, 'details', {})})
        results.append(row)
    return results


def finish_scope(project, change, token):
    """(work_scope of one finish, quiet files): its ChangeSets, the files its token observed and every file bound to a
    Node it changed, bound with a fix, or to one of its impact candidates, and the Nodes it changed (a Node a fix
    bound keeps its own coverage items: nobody changed its design here). A bound file the token did not observe that
    nobody edited under the changed design (unedited_files), or that carries a `condition` (dead or stale: the first
    call never observes it), is quiet: outside the scope, listed as info (unedited_items)."""
    fix_nodes = set(token.get('fixNodeIds', ()))
    nodes = {op['targetId'] for op in change['operations'] if op.get('entity') == 'node'}
    nodes.update(token.get('coverage', {}).get('nodeIds', ()))
    candidates = {item['nodeId'] for item in change.get('impacts', ())}
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    files = [a for a in query.artifacts.values()
             if any(b['nodeId'] in nodes | fix_nodes | candidates for b in a['bindings'])]
    # A dead or stale file stays quiet even when observed (the first call's baseline): never in this work's scope.
    conditioned = {a['id'] for a in query.artifacts.values() if 'condition' in a}
    observed = {item['artifactId'] for item in token.get('observations', ())} - conditioned
    unedited = unedited_files(project, [a['id'] for a in files if a['id'] not in observed])
    quiet = {a['id']: unedited.get(a['id']) or (a['path'], sorted({query.nodes[b['nodeId']]['key'] for b in a['bindings']
                                                                   if b['nodeId'] in query.nodes}),
                                                a['condition']['state'])
             for a in files if a['id'] not in observed and (a['id'] in unedited or 'condition' in a)}
    files = [a for a in files if a['id'] not in quiet]
    with project_access(project, mode='read') as root:
        for artifact_id in [aid for aid in quiet if aid not in unedited]:
            try:
                records = observation_records(root, artifact_id)
                current = observation_status(root, query, artifact_id,
                                             records[-1] if records else None)['state'] == 'current'
            except (ArtifactObservationError, OSError, ValueError):
                current = False
            if current:
                del quiet[artifact_id]  # nothing open about it: no info line
    scope = work_scope(_work_ids(change['id'], token), list(observed) + [a['id'] for a in files],
                       [a['path'] for a in files], nodes)
    return scope, quiet


def scoped_gate(project, args, scope, line_for, check=None):
    """The open-items report split by `scope`: {scopeGate, projectGate, elsewhere, left}; `left` holds the work's own
    items (each with a ready line from `line_for(category, owner, item)`, or its own record/next), and the ledger's
    questions in one line for the person."""
    # The ledger's questions are counted in one line for the person; GATE does not select them (no handoff waits on them).
    report = open_items(project, project_arg=args.project, cwd=Path.cwd(),
                        questions=ledger_questions(project, cwd=Path.cwd()))
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
    mine, elsewhere = attribute(report, lag_bound(scope, query))
    left = []
    for name, item in mine:
        if name == 'implementation' and item.get('changeSetId') == check and 'kind' not in item:
            continue  # this ChangeSet's own check is printed above
        who = item['owner']
        decide = {key: item[key] for key in ('aiDecision', 'decideArgv', 'decideVia') if key in item}
        label = item.get('key') or item.get('path') or item.get('changeSetId')
        node = query.nodes.get(item.get('nodeId'))
        if name in ('unreviewed', 'stale') and who == 'ai' and node is not None and report.get('decider') != 'ai' \
                and approval_mode(query.config, [node['layer']]) == 'strict':
            # A strict layer is the person's to judge (the AI's under AI decision mode): hand them the record line.
            left.append({'category': name, 'owner': 'human', 'label': label,
                         'line': item.get('record') or item['next']})
            continue
        found = (lag_line(item) if name == 'lag' else docs_line(item) if name == 'docs' else
                 line_for(name, who, item, node))
        if isinstance(found, dict):
            left.append({'category': name, 'owner': who, 'label': label, **found, **decide})
            continue
        left.append({'category': name, 'owner': who, 'label': label,
                     'line': found or item.get('record') or item['next'], **decide})
    asked = report['categories']['questions']['items']
    if asked:
        stale = sum(item.get('state') == 'stale' for item in asked)
        ai = report.get('decider') == 'ai'  # under AI decision mode the AI answers them (Proposal aiDecisions)
        left.append({'category': 'questions', 'owner': 'ai' if ai else 'human', **({'aiDecision': True} if ai else {}),
                     'label': f"{len(asked)} ledger question(s)" + (f" ({stale} stale: relink the answered Proposal)"
                                                                   if stale else ''),
                     'line': argv_line('open-items', '--category', 'questions', project_arg=args.project)})
    draft_rows = [item for item in report['categories'].get('drafts', {}).get('items', [])
                  if (item.get('enteredDraft') or {}).get('changeSetId') in scope['changeSetIds']
                  or item.get('lastEntered') in scope['changeSetIds']]
    drafts = {'items': [{key: item.get(key) for key in ('nodeId', 'key', 'state', 'ageChangeSets')} for item in draft_rows],
              'line': f'{len(draft_rows)} draft(s) this work made or reopened: settle them (inspan answers <settle.json> --out …; agents: drafts-settle)'}
    reported = report['categories']['decisions'].get('reportLine')
    return {'scopeGate': scope_gate(mine, GATE), 'projectGate': gate(report, GATE), 'elsewhere': elsewhere,
            'left': left, **({'decisionsReport': reported} if reported else {}), **({'drafts': drafts} if draft_rows else {})}


def changed_rule_check(project):
    """`ruleCheck` of a finish or fix that ended done: `inspan rules --check --changed` (rule_check.check_rules over
    the files changed since HEAD and the working tree) in one line, so the handoff needs no separate call. It adds a
    report and decides nothing: a hit is a violation candidate, never a reason the work is not done."""
    from ..code.rule_check import check_rules  # late: only a done result runs it
    try:
        report = check_rules(project, changed=True)
    except HANDLED_ERRORS as exc:
        return {'status': 'not_checked', 'line': f'rules --check --changed: not checked ({exc})'}
    scope, summary = report['scope'], report['summary']
    if not scope['checks']:
        return {'status': 'no_checks', 'line': 'rules --check --changed: no rule declares checks'}
    found = {'files': scope['files'], 'hits': summary['hits'], 'candidates': summary['unknown'],
             'introduced': summary['introduced']}
    if not summary['unknown']:
        return {'status': 'clean', **found,
                'line': f"rules --check --changed: no violation candidate in {scope['files']} changed file(s) in scope"}
    introduced = f", {summary['introduced']} introduced" if summary['introduced'] is not None else ''
    return {'status': 'candidates', **found,
            'line': f"rules --check --changed: {summary['unknown']} violation candidate(s) in "
                    f"{summary['filesWithHits']} file(s){introduced}; report them (inspan rules --check --changed "
                    "lists each)"}


def _gate(project, args, change, token):
    """The implementation check of this ChangeSet and the open items of this change's scope, with a line for each
    item left; the project's own gate and the count of items elsewhere beside them."""
    change_set_id = args.change_set_id
    check = implementation_check(project, change_set_id, project_arg=args.project)

    def line_for(name, who, item, node):
        if name in ('unreviewed', 'stale') and who == 'ai' and node is not None:
            target = (item['key'] or item['nodeId'])
            target = target if item['changeSetId'] == change_set_id else f"{item['changeSetId']}:{target}"
            return {'line': argv_line('finish', change_set_id, '--review', target, '<disposition>', '<why>', '--actor',
                                  '<your name>', project_arg=args.project), 'review': target}
        if name in ('coverage', 'implementation') and item.get('kind') in ('node_without_code', 'spec_without_test_code'):
            return (f"write its code, then {argv_line('finish', item.get('changeSetId') or change_set_id, '--bind', '<file>=' + item['key'], project_arg=args.project)}"
                    f" (then your tests and --ran again)")
        return None

    scope, quiet = finish_scope(project, change, token)
    found = scoped_gate(project, args, scope, line_for, check=change_set_id)
    if quiet:
        found['unedited'] = unedited_items(quiet)
    items = [{'kind': i['kind'], 'severity': i['severity'], 'what': i.get('path') or i.get('key') or i.get('nodeId'),
              'message': i['message']} for i in check['items']]
    return {'check': {'status': check['status'], 'summary': check['summary'], 'items': items,
                      **({'thirdParty': check['thirdParty']} if check.get('thirdParty') else {}),
                      **({'next': check['next']} if check.get('next') else {})}, **found}


def elsewhere_note(found):
    """The note on the project's own gate when it fails outside this work: existing debt, reported, not this work's."""
    verdict = found['projectGate']
    if verdict['status'] == 'passed' or not found['elsewhere']:
        return None
    counts = ', '.join(f"{name} {count}" for name, count in found['elsewhere'].items())
    return (f"the project gate (inspan open-items --fail-on {','.join(verdict['failOn'])}) is {verdict['status']} "
            f"outside this change ({counts}): report it as existing work, not as this change's")


# --- what a driver branches on ------------------------------------------------------------------------------------

# Every reason a finish or fix result is not done, in this order (`blockedOn`; [] when done).
BLOCKED_ON = ('implementation_check', 'scope_gate', 'ai_work', 'review_errors', 'test_run', 'ai_decision',
              'approval', 'human_decision')
FIRST_CALL_AI_WORK = ('needs_binding', 'needs_reason', 'observe_failed')


def blocked_on(result, status, *, ran_ok=None, review_errors=False):
    """`blockedOn` and `humanItems` of a finish or fix result: the reasons it is not done (BLOCKED_ON) and the count
    of items left for a person (owner human; they never hold done back, and `human_decision` names them while the
    result is not done).

    The second call (stage recorded) reads its check, gates, left items, reviews and run; the first call names the
    AI's work it stopped on, the tests it leaves to the caller, and a bind Proposal waiting for approval (exit 4:
    `ai_decision` when an AI may decide it (decideArgv), else `approval`). An Edge decision waiting in
    waitingOnPerson is never a reason: deciding a suggested Edge is optional (EDGES_OPTIONAL)."""
    left = result.get('left') or []
    found = set()
    if result.get('stage') == 'recorded':
        if 'check' in result and result['check']['status'] != 'complete':
            found.add('implementation_check')
        if (result.get('scopeGate') or {}).get('status') != 'passed':
            found.add('scope_gate')
        if review_errors:
            found.add('review_errors')
        if not ran_ok:
            found.add('test_run')
    elif result.get('status') != 'done':
        if result.get('status') in FIRST_CALL_AI_WORK:
            found.add('ai_work')
        found.add('test_run')  # the first call ends before the tests: the second records them
    if any(item.get('owner') == 'ai' for item in left):
        found.add('ai_work')
    if status == CHANGE_APPROVAL:
        # A request an AI may decide (decideArgv, AI decision mode) is the AI's, as `change`'s blockedOn says.
        found.add('ai_decision' if result.get('decideArgv') else 'approval')
    if any(item.get('owner') == 'human' and not item.get('aiDecision') for item in left):
        found.add('human_decision')  # a person's item no AI may decide (under AI decision mode the rest are the AI's)
    if result.get('status') == 'done':
        found = set()
    return {'blockedOn': [name for name in BLOCKED_ON if name in found],
            'humanItems': sum(1 for item in left if item.get('owner') == 'human')}


# --- the command --------------------------------------------------------------------------------------------------

def run(args):
    project = find_project(getattr(args, "project", None))
    recording = args.ran is not None
    edges_given = bool(args.confirm_edge or args.reject_edge)
    # The Edge flags go on either call; on --ran the AI decision words go with them (the Edges' decision).
    with_ran = recording and edges_given and args.ai is not None
    first = [flag for flag, given in (("--bind", args.bind), ("--file", args.files),
                                      ("--include-change", args.include_changes),
                                      ("--confirm-edge", args.confirm_edge and not recording),
                                      ("--reject-edge", args.reject_edge and not recording),
                                      ("--reason", args.reason and not with_ran), ("--test-run", args.test_run),
                                      ("--ai", args.ai and not with_ran),
                                      ("--evidence", args.evidence and not with_ran)) if given]
    second = [flag for flag, given in (("--output", args.output), ("--passed", args.passed is not None),
                                       ("--failed", args.failed is not None), ("--skipped", args.skipped is not None),
                                       ("--test-file", args.test_files), ("--node", args.nodes),
                                       ("--failed-test", args.failed_tests),
                                       ("-- TEST_COMMAND", args.argv)) if given]
    if recording and first:
        raise CLIError("INVALID_INPUT", f"{', '.join(first)} belong to the first call, before the tests"
                       + ("; --ai, --reason and --evidence go with --ran only beside --confirm-edge or --reject-edge "
                          "(the Edges' AI decision)" if {'--ai', '--reason', '--evidence'} & set(first) else ''))
    if not recording and second:
        raise CLIError("INVALID_INPUT", f"{', '.join(second)} go with --ran, after the tests")
    if args.review and first:
        raise CLIError("INVALID_INPUT", "--review comes after the tests: give it with --ran, or alone")
    loop_reason_refused(project, args)
    lone_actor = bool(args.actor and not args.review)  # harmless: noted, not refused
    change = _committed(project, args.change_set_id, args.project)
    result = {'kind': 'finish_result', 'changeSetId': args.change_set_id, 'stage': None, 'status': None,
              'edges': None, 'bind': None, 'notes': [], 'next': []}
    if lone_actor:
        result['notes'].append('--actor was ignored: it names who recorded the --review values, and none was given')
    if not recording and not args.review:
        result, status = _prepare(project, args, change, result)
        if status:
            chain_stop(project, args, result)
        result['nextArgv'] = next_argv(result['next'])
        result.update(blocked_on(result, status))
        return (result if args.format == 'json' else finish_text(result)), status
    planned = _plan_reviews(project, args)
    token = _load_token(project, args, required=recording)
    if recording:
        if token.get('coverage') and edges_given:
            raise CLIError('INVALID_INPUT', 'shared test scope is frozen; decide Edges before the first finish '
                           'call, then run the tests')
        token = _decide_edges_after(project, args, change, token, result)
        run_record, why = _record_run(project, args, change, token)
        if getattr(args, 'carried', None):
            result['notes'].append(carried_note(args.carried))
        if run_record is not None:
            result['testRun'] = {'status': 'recorded', 'id': run_record['id'], 'outcome': run_record['outcome'],
                                 'summary': run_record['request']['summary'],
                                 'nodeIds': run_record['request']['nodeIds']}
            if run_record['request'].get('coverage'):
                result['testRun']['coveredChangeSets'] = run_record['request']['coverage']['changeSetIds']
        else:
            result['testRun'] = {'status': 'not_recorded', 'why': why, 'exitCode': args.ran}
            changed = {op['targetId'] for op in change['operations'] if op.get('entity') == 'node'}
            result['notes'].append(unverified_note(project, changed | set(token.get('fixNodeIds', ()))))
    else:
        run_record = _latest_run(project, args.change_set_id)
    result['reviews'] = _reviews(project, args, planned, run_record)
    result.update(_gate(project, args, change, token))
    failed = any(r['status'] == 'error' for r in result['reviews'])
    ran_ok = run_record['outcome'] == 'passed' if run_record is not None else args.ran == 0
    done = (result['check']['status'] == 'complete' and result['scopeGate']['status'] == 'passed'
            and not any(item['owner'] == 'ai' for item in result['left'])
            and not failed and ran_ok)
    result.update(stage='recorded', status='done' if done else 'open')
    if recording and run_record is not None and run_record['outcome'] != 'passed':
        result['notes'].append(f"the run is recorded as {run_record['outcome']}: fix the code and run both calls again")
    elif recording and run_record is None and args.ran != 0:
        result['notes'].append(f"the tests exited {args.ran}: fix the code and run both calls again")
    note = elsewhere_note(result)
    if note:
        result['notes'].append(note)
    open_reviews = [item for item in result['left'] if item.get('review')]
    if open_reviews:
        words = [w for item in open_reviews for w in ('--review', item['review'], '<disposition>', '<why>')]
        result['next'] = [argv_line('finish', args.change_set_id, *words, '--actor', '<your name>',
                                project_arg=args.project)]
    result['nextArgv'] = next_argv(result['next'])
    status = 0 if done else 1
    if done:
        result['ruleCheck'] = changed_rule_check(project)
    result.update(blocked_on(result, status, ran_ok=ran_ok, review_errors=failed))
    return (result if args.format == 'json' else finish_text(result)), status


# Categories the text leaves out of `elsewhere` (JSON keeps them): suggested Edges outside this change are optional
# and never this work's (EDGES_OPTIONAL).
ELSEWHERE_QUIET = ('edges', 'drafts')


def gate_lines(result):
    """The text lines of the scope gate, the project gate and the items elsewhere."""
    lines = []
    for name, label in (('scopeGate', 'this change'), ('projectGate', 'project')):
        verdict = result.get(name)
        if verdict:
            lines.append(f"gate ({label}) --fail-on {','.join(verdict['failOn'])}: {verdict['status']}"
                         + (f" ({', '.join(verdict['failed'])})" if verdict['failed'] else ''))
    shown = {name: count for name, count in (result.get('elsewhere') or {}).items() if name not in ELSEWHERE_QUIET}
    if shown:
        lines.append('elsewhere: ' + ', '.join(f"{name} {count}" for name, count in shown.items()))
    if result.get('ruleCheck'):
        lines.append(result['ruleCheck']['line'])
    if result.get('decisionsReport'):
        lines.append(f"Report (one line, as is): {result['decisionsReport']}")
    return lines


def left_lines(left):
    lines = []
    if left:
        lines.append(f"left: {len(left)}")
        for item in left:
            if item.get('owner') == 'human':
                lines.append(f"  - [for the person] {item['label']}: {item['line']}")
            elif item.get('kind') == 'binding':
                lines.append(f"  - {item['path']} ({item['relation']}): {item['line']}")
            else:
                lines.append(f"  - {item.get('label') or item.get('key') or item.get('artifactId')}: {item['line']}")
    return lines


def unedited_lines(result):
    """The text lines of `unedited`: info, never this work's item."""
    items = result.get('unedited') or ()
    return ([f"info: {len(items)} file(s) not observed, outside this change's gate"]
            + [f"  - {item['line']}" for item in items]) if items else []


def run_line(run):
    if run.get('status') == 'not_recorded':
        return f"test run: not recorded (exit {run['exitCode']}): {run['why']}"
    s = run['summary']
    failures = s.get('failures') or []
    named = (f"; failed: {', '.join(failures[:3])}" + (f" and {len(failures) - 3} more" if len(failures) > 3 else '')
             if failures else '')
    return (f"test run: {run['id']} {run['outcome']} ({s['passed']} passed, {s['failed']} failed, "
            f"{s['skipped']} skipped{named})")


# A fix binding of a registered file that was never observed (Compiler warning fix_binding_reviewed).
REVIEWED_NOTE = (': no observation shows the file was edited, so Balanced reviews it like any binding change '
                 '(fix_binding_reviewed)')


def finish_text(result):
    lines = [f"finish {result['changeSetId']}: {result['status']}"]
    for name in ('edges', 'bind'):
        if result.get(name):
            step = result[name]
            lines.append(f"{name}: {step['status']} {step['changeSetId'] or ''} ({step['proposal'] or '-'})".replace('  ', ' '))
    lines += rename_lines(result)
    for path in result.get('registeredUnchanged', ()):
        lines.append(f"registered as found: {path} (no commit of this work changed it: its bindings are reviewed)")
    for item in result.get('fixBindings', ()):
        if item.get('reviewedNode'):
            lines.append(f"binding: {item['path']} -> {item['key']} (a Node this ChangeSet did not change, outside the "
                         "implementation layers: reviewed, approved by this call's AI decision)")
            continue
        lines.append(f"fix binding: {item['path']} -> {item['key']} (code-only fix: forNodes"
                     + ('; replaces deviates' if item.get('replaces') else '') + ')'
                     + (REVIEWED_NOTE if item.get('reviewed') else ''))
    fixed = {(item['path'], item['key']) for item in result.get('fixBindings', ())}
    for item in result.get('replacedDeviates', ()):
        if (item['path'], item['key']) not in fixed:
            lines.append(f"binding: {item['path']} -> {item['key']} (replaces deviates)"
                         + (REVIEWED_NOTE if item['reviewed'] else ''))
    for item in result.get('deferred', ()):
        lines.append(f"review deferred: {item['changeSetId']} ({item['stage']}): {'; '.join(item['reasons']) or '-'}")
    for item in result.get('waitingOnPerson', ()):
        if item.get('decideArgv'):
            lines.append(f"AI decision (AI decision mode, optional): {item['changeSetId']} ({item['stage']}): "
                         f"{shlex.join(item['decideArgv'])} (records the decision and applies it); if the evidence "
                         "does not settle it, leave it or hand the person: " + ' / '.join(item['next'] or ['-']))
            continue
        lines.append(f"waiting on the person: {item['changeSetId']} ({item['stage']}): "
                     + ' / '.join(item['next'] or ['-']))
    if result.get('change'):
        change = result['change']
        lines += [f"  error: {e}" for e in change['validation']['errors']]
    observations = result.get('observations')
    if observations:
        lines.append(f"observe: {observations['recorded']} recorded, {observations['current']} current"
                     + (f", {observations['error']} error" if observations['error'] else '')
                     + (f", skipped {', '.join(observations['skipped'])}" if observations['skipped'] else ''))
    lines += [f"baseline: {item['line']}" for item in result.get('baselines', ())]
    if result.get('token'):
        lines.append(f"token: {result['token']} (observed now; Core never runs your tests)")
    lines += edge_lines(result.get('deferredEdges'))
    run = result.get('testRun')
    if run:
        lines.append(run_line(run))
    blockers = {}
    for review in result.get('reviews', ()):
        error = review.get('error') or {}
        if 'blocking' in error:
            # STALE_OBSERVATION: the files to record; the rest a no_change retry observes itself (autoBaseline).
            lines.append(f"review: {review['changeSetId']} {review['key']} {review['disposition']}: error "
                         f"({error['code']}: {len(error['blocking'])} file(s) to record"
                         + (f"; {len(error['autoBaseline'])} more a no_change retry observes itself"
                            if error.get('autoBaseline') else '') + ')')
            blockers.update({item['artifactId']: item for item in error['blocking']})
            continue
        lines.append(f"review: {review['changeSetId']} {review['key']} {review['disposition']}: {review['status']}"
                     + (f" ({error['code']}: {error['message']})" if review['status'] == 'error' else ''))
    lines += [f"  record: inspan artifact-observation record {aid} ({item['path'] or '-'}, {item['state']})"
              for aid, item in sorted(blockers.items(), key=lambda pair: pair[1]['path'] or '')]
    check = result.get('check')
    if check:
        summary = check['summary']
        lines.append(f"implementation-check: {check['status']} ({summary['errors']} errors, {summary['warnings']} "
                     "warnings)")
        lines += [f"  {i['severity']} {i['kind']} {i['what']}: {i['message']}" for i in check['items']]
        if check.get('thirdParty'):
            lines.append(f"  info: {check['thirdParty']['line']}")
        lines += [f"  next: {line}" for line in check.get('next', ())]
    lines += gate_lines(result)
    lines += unedited_lines(result)
    if result.get('nodes'):
        lines.append(f"Nodes this ChangeSet touched: {', '.join(result['nodes'])}")
    left = result.get('left') or []
    lines += left_lines(left)
    if result['status'] == 'done':
        person = sum(1 for item in left if item.get('owner') == 'human')
        lines.append("done: nothing is left for you in this change's scope"
                     + (f'; hand the {person} item(s) marked [for the person] to the person' if person else ''))
    lines += [f"note: {note}" for note in result['notes']]
    if result.get('drafts'):
        lines.append(result['drafts']['line'])
    lines += next_lines(result)
    return '\n'.join(lines) + '\n'


def edge_lines(edges):
    """The text lines of `deferredEdges`: the count in one line with the command that lists them all, and one line per
    Edge this ChangeSet created or marked `askWhenUnclear` (the JSON keeps every Edge). Deciding one is optional
    (EDGES_OPTIONAL)."""
    if not edges:
        return []
    here = [item for item in edges['edges'] if item['createdHere'] or item.get('askWhenUnclear')]
    ai = any(EDGE_AI_WORDS in item['line'] for item in edges['edges'])
    created = sum(1 for item in edges['edges'] if item['createdHere'])
    lines = [f"suggested Edges near this change: {len(edges['edges'])} ({created} created by this ChangeSet), "
             f"optional, nothing waits on them: {edges['line']}"
             + (f"; to decide one, add {EDGE_WORDS}" + (f" {EDGE_AI_WORDS}" if ai else '') + " to a finish call"
                if created else '')]
    lines += [f"  - {item['label']}" + (' (ask the person when unclear)' if item.get('askWhenUnclear') else '')
              for item in here]
    return lines


def next_lines(result):
    """The closing lines of a finish or fix text: `next`, or under AI decision mode the AI's decideArgv first (the
    same command run again applies the decided request) and the person's `next` as the fallback."""
    lines = []
    if result.get('decideArgv') and result.get('decideSameCall'):
        lines.append('decide (AI decision mode) with this call (it records the decision, applies the request and '
                     'goes on):')
        lines.append(f"  {getattr(result['decideArgv'], 'chain', None) or shlex.join(result['decideArgv'])}")
        if result['next']:
            lines.append('if the evidence does not settle it, hand the person:')
    elif result.get('decideArgv'):
        lines.append('decide (AI decision mode), then run this command again (it applies the decided request):')
        lines.append(f"  {shlex.join(result['decideArgv'])}")
        if result['next']:
            lines.append('if the evidence does not settle it, hand the person:')
    elif result['next']:
        lines.append('next:')
    lines += [f"  {getattr(line, 'chain', None) or line}" for line in result['next']]
    return lines
