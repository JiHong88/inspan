"""The change pipeline: `compile`, `prepare`, `apply`, `change`, `approve`, `recover`, and the prepared requests of
`rollback`, `delete` and `restore`. Approval is a human decision about one requestHash; the AI never records it."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys

from ..core.apply_engine import (ApplyError, apply_changeset, describe_stale, prepare_apply, recover_pending,
                                 recover_transaction, timestamp, validate_contract)
from ..core.artifact_observation import check_observation_reason, observe_change_set
from .common import (HANDLED_ERRORS, CLIError, NotAppliedError, OutputError, PendingApprovalError, StepError, check_plan_output, emit_output, encode_json,
                         error_envelope, finish, load_object, loop_reason_refused, output_target, precheck_outputs,
                         replace_output_bytes, replace_target, shown_path, test_run_arg, write_output_bytes, ai_decides)
from ..code.drift import project_option
from ..code.outside_commits import committed_outside
from ..code.implementation_check import changes_code
from ..code.unit_scan import add_unit_warnings
from ..core.history import HistoryQuery
from ..core.model_store import StoreError, document_hash, project_access
from ..core.node_trash import prepare_node_deletion, prepare_node_restore
from ..core.prepared_requests import decision_path, person_approve_argv, rejection_of
from ..core.project import MANAGED_GATE, find_project
from ..core.proposal_compiler import CompileError, applied_facts, applied_record, compile_proposal
from ..core.query import ModelQuery
from ..core.approval import terminal_subject, owner_human_questions
from ..core.request_summary import Names as RequestNames, plain_summary, summary_language
from ..core.rollback import prepare_rollback
from ..core.validate_proposal import check_proposal


CHANGE_APPROVAL = 4  # exit code of `change` when it stopped after prepare because the request needs a person's approval
OBSERVE_INCOMPLETE = 5  # exit code of `apply|change --observe` when the change was applied but an observation was not recorded (error or skipped)
OBSERVE_HELP = ("after a successful apply, record artifact observations for the files bound to the Nodes the ChangeSet "
                "touched (Node targets and Edge endpoints) and the files it registered or changed: use it when the code "
                f"already matches the new design (exit {OBSERVE_INCOMPLETE} when one could not be recorded or was skipped: a "
                "missing or unreadable file, an unreadable observation history; a file whose design context changed "
                "and bytes did not needs --reason)")
OBSERVE_REASON_HELP = ("with --observe: what you inspected, stored on the observations; required for a file whose design "
                       "context changed and bytes did not, or that a commit made outside the session changed (as "
                       "artifact-observation record --reason); refused in loop mode (LOOP_REASON_REFUSED)")
OBSERVE_TEST_RUN_HELP = ("with --observe: a passed, current test run recorded after the files' latest observations (and "
                         "after a commit made outside the session) that acknowledges them in place of --reason (as "
                         "artifact-observation record --test-run)")
APPROVER = '<name>'  # the approver in the printed approve command; the last word, so an unedited paste is a syntax error
REQUEST_HASH = re.compile(r'[a-f0-9]{64}')
PREPARED_KINDS = frozenset({'prepared_apply', 'prepared_erasure'})  # kinds `approve` records a decision about


def scan_options(parser):
    for option in ('inventory', 'index'):
        parser.add_argument('--' + option, type=Path, help='scan inventory/index cited by the Proposal: checks citations, file hashes and skeleton coverage')


def scan_inputs(args):
    return {key: load_object(value) if value is not None else None
            for key in ('inventory', 'index') for value in (getattr(args, key, None),)}


def add_plan_command(commands, project, command, argument, text):
    """compile, prepare and apply: one input file each; compile and prepare write --out, apply takes the approval."""
    sub = commands.add_parser(command, parents=[project], help=text)
    if command == 'compile':
        scan_options(sub)
    sub.add_argument(argument, type=Path, help={
        "proposal": "Proposal JSON (proposal.schema.json: ordinary operations, or replace_*/discard_*/restore_journal_*/rekey_node "
                    "repair operations only)",
        "plan": "compile output or its changeSet object",
        "prepared": "prepare output reviewed by the approver",
    }[argument])
    if command == "apply":
        sub.add_argument("--approval", type=Path, help="actual approval tied to requestHash (with --approve: the "
                                                       "file to reuse or write; default approval.json next to "
                                                       "PREPARED)")
        sub.add_argument("--approve", action="store_true",
                         help="a human at a terminal approves and applies in one step: asks the approver's name and "
                              "'yes <hash8>' like inspan approve and writes the file first; an --approval file a "
                              "human typed for this requestHash is reused after 'yes <hash8>' again")
        sub.add_argument("--non-interactive", action="store_true", help=argparse.SUPPRESS)  # refused with --approve
        sub.add_argument("--observe", action="store_true", help=OBSERVE_HELP)
        why = sub.add_mutually_exclusive_group()
        why.add_argument("--reason", dest="observe_reason", help=OBSERVE_REASON_HELP)
        why.add_argument("--test-run", metavar="TR_ID", help=OBSERVE_TEST_RUN_HELP)
    else:
        sub.add_argument("--out", type=Path, help="new JSON file outside .inspan (an existing file is refused "
                                                  "before anything is computed; see --replace)")
        sub.add_argument("--replace", action="store_true",
                         help="with --out: replace an existing regular file atomically (a retry after a conflict)")


def add_compile(commands, project):
    add_plan_command(commands, project, "compile", "proposal", "compile a Proposal into an UNAPPLIED ChangeSet; read-only")


def add_prepare(commands, project):
    add_plan_command(commands, project, "prepare", "plan",
                     "evaluate policy and impacts into a prepared request with requestHash; read-only")


def add_apply(commands, project):
    add_plan_command(commands, project, "apply", "prepared", "apply a prepared request under the lock with a recovery journal")


def add_change(commands, project):
    sub = commands.add_parser("change", parents=[project],
                              help="validate-proposal, compile and prepare a Proposal, then apply it when no approval "
                                   f"is required; otherwise stop with exit {CHANGE_APPROVAL} and print the approve and "
                                   "apply commands")
    scan_options(sub)
    sub.add_argument("proposal", type=Path,
                     help="Proposal JSON; the plan and prepared request go next to it when it is under <app>/design/, "
                          "otherwise into <app>/design/ (NAME.proposal.json -> NAME.plan.json, NAME.prepared.json)")
    sub.add_argument("--replace", action="store_true",
                     help="replace an existing plan or prepared file of that name atomically (default: refuse)")
    sub.add_argument("--observe", action="store_true", help=OBSERVE_HELP)
    why = sub.add_mutually_exclusive_group()
    why.add_argument("--reason", dest="observe_reason", help=OBSERVE_REASON_HELP)
    why.add_argument("--test-run", metavar="TR_ID", help=OBSERVE_TEST_RUN_HELP)
    sub.add_argument("--format", choices=("text", "json"), default="text",
                     help="text summary (default) or the JSON result")
    sub.add_argument("--ai-decide", metavar="NAME",
                     help="AI decision mode only (config ai-decides on): when the request needs approval and an AI "
                          "may decide it, the AI ai:<name> (a bare name is taken as ai:<name>) approves it "
                          "(approvedVia ai_decision, written to "
                          "NAME.approval.json) and change applies it; then --reason is the decision's reason and "
                          "--evidence is required")
    sub.add_argument("--evidence", nargs=2, action="append", metavar=("REFERENCE", "DESCRIPTION"),
                     help="with --ai-decide: what was checked and what it showed; repeatable, at least one")


def add_approve(commands, project):
    sub = commands.add_parser("approve", help="record a human approval of a prepared request's requestHash (or, under "
                                              "AI decision mode, an AI's decision with --ai)")
    sub.add_argument("prepared", type=Path, help="prepare output to approve")
    who = sub.add_mutually_exclusive_group(required=True)
    who.add_argument("--by", help="actual approver name recorded as approvedBy")
    who.add_argument("--ai", metavar="NAME",
                     help="AI decision mode only: the AI's ai:<name> (a bare name is taken as ai:<name>), recorded "
                          "with approvedVia ai_decision; needs "
                          "--reason and --evidence and a request whose approvalRequirement.aiDecision is decidable")
    sub.add_argument("--reason", help="with --ai: why the AI approves it; with --by: the person's own words (needed "
                                      "with --non-interactive for a change of a value marked important)")
    sub.add_argument("--evidence", nargs=2, action="append", metavar=("REFERENCE", "DESCRIPTION"),
                     help="with --ai: what was checked and what it showed; repeatable, at least one")
    sub.add_argument("--non-interactive", action="store_true",
                     help="a person's approval recorded without a terminal (e.g. CI); marks approvedVia "
                          "non_interactive. A host AI passes it only to record a change of a value marked important "
                          "that the person agreed to in the conversation, with --by their name and --reason their "
                          "words")
    sub.add_argument("--out", type=Path, help="new approval JSON file outside .inspan")


def add_recover(commands, project):
    sub = commands.add_parser("recover", parents=[project], help="recover an interrupted transaction")
    sub.add_argument("transaction_id", nargs="?", metavar="ID",
                     help="the tx_ or er_ ID an error named; omitted, recovers the one interrupted transaction or "
                          "erasure, reports nothing_to_recover when none is, and names each ID when several are")


def add_rollback(commands, project):
    sub = commands.add_parser("rollback", parents=[project], help="prepare compensation of a committed change; does not apply")
    sub.add_argument("change_set_id")
    sub.add_argument("--reason", required=True, help="reason for the new compensating ChangeSet")
    sub.add_argument("--out", type=Path, help="new prepared request outside .inspan")


def add_delete(commands, project):
    sub = commands.add_parser("delete", parents=[project], help="prepare Node trashing or irreversible erasure; does not apply")
    sub.add_argument("node_id")
    sub.add_argument("--permanent", action="store_true", help="erase recorded Node bodies and recovery data as well as the live/trash copy")
    sub.add_argument("--out", type=Path, help="new prepared request outside .inspan")


def add_restore(commands, project):
    sub = commands.add_parser("restore", parents=[project], help="prepare one trashed Node as draft; does not restore old connections automatically")
    sub.add_argument("trash_id")
    sub.add_argument("--out", type=Path, help="new prepared request outside .inspan")


PARSERS = {'compile': add_compile, 'prepare': add_prepare, 'apply': add_apply, 'change': add_change,
           'approve': add_approve, 'recover': add_recover, 'rollback': add_rollback, 'delete': add_delete,
           'restore': add_restore}


# Environment variables a host AI sets in the shell it runs commands in: a terminal there (a pseudo-terminal
# wrapper such as `script`) is the AI's, not a person's, so it never counts as one.
HOST_SHELLS = (("CLAUDECODE", "Claude Code"),)


def host_shell():
    """The host AI whose shell this process runs in (HOST_SHELLS), or None."""
    return next((name for variable, name in HOST_SHELLS if os.environ.get(variable)), None)


def interactive():
    """A human at a terminal: prompts go to stderr and the answer comes from stdin. Never inside a host AI's shell
    (`host_shell`), even when a pseudo-terminal wrapper gives it a terminal."""
    if host_shell():
        return False
    return all(stream is not None and getattr(stream, "isatty", lambda: False)()
               for stream in (sys.stdin, sys.stderr))


def no_terminal():
    """Why `interactive()` is false, for the refusal it causes."""
    host = host_shell()
    return (f"this shell is {host}'s (a host AI), not a person's terminal" if host
            else "stdin is not a terminal")


def describe_request(prepared):
    requirement = prepared.get("approvalRequirement") or {}
    lines = [f"kind: {prepared.get('kind', 'prepared_apply')}  project: {prepared.get('projectRoot')}",
             f"approval: required={requirement.get('required')} mode={requirement.get('effectiveMode')}"
             f" risks={','.join(requirement.get('riskFlags') or []) or '-'}"]
    operations = (prepared.get("changeSet") or {}).get("operations") or []
    if operations:
        lines.append(f"operations ({len(operations)}):")
        lines.extend(f"  {op.get('entity')}.{op.get('action')} {op.get('targetId')}" for op in operations[:20])
        if len(operations) > 20:
            lines.append(f"  ... {len(operations) - 20} more")
    if prepared.get("nodeId"):
        lines.append(f"erase node: {prepared['nodeId']}  files: {len(prepared.get('files') or [])}")
    repairs = prepared.get("repairs") or []
    rekeys = [item for item in repairs if item.get("source") == "rekey" and not item.get("droppedEdits")]
    merges = [item for item in repairs if item.get("cause") == "duplicate_path"]
    if repairs and len(rekeys) == len(repairs):
        # A rekey writes the journaled version again with a new key: no bytes edited outside Core are lost.
        lines.append(f"repairs ({len(repairs)}): new keys for Nodes that share a key; check the diffs in the request")
    elif repairs and len(merges) == len(repairs):
        # Two branches each registered one file: the first-created Artifact takes the others' bindings and units.
        lines.append(f"repairs ({len(repairs)}): merges Artifacts that register one file; check the bindings in the request")
    elif repairs and len(rekeys) + len(merges) == len(repairs):
        # One merge of two branches made both clashes: neither repair replaces bytes edited outside Core.
        lines.append(f"repairs ({len(repairs)}): new keys for Nodes that share a key, and merges of Artifacts that register"
                     " one file; check the diffs and the bindings in the request")
    elif repairs:
        lines.append(f"repairs ({len(repairs)}): replaces bytes edited outside Core; check both diffs in the request")
    for item in repairs:
        changes = item.get("changes")
        if item.get("source") == "discard" and item.get("cause") == "duplicate_path":
            kept = ", ".join(item.get("keptPaths") or []) or "-"
            lines.append(f"  {item.get('path')} DISCARD {item.get('entity')} {item.get('recordId')}: its bindings and units"
                         f" go to {kept} state={item.get('state')} bytes={(item.get('byteHash') or 'none')[:12]}"
                         f" size={item.get('size')}")
            continue
        if item.get("source") == "merge":
            lines.append(f"  {item.get('path')} MERGE takes the bindings and units of "
                         f"{', '.join(item.get('mergedPaths') or []) or '-'}"
                         f" state={item.get('state')} bytes={(item.get('byteHash') or 'none')[:12]} size={item.get('size')}")
            if changes:
                lines.append(f"    vs file: {_pointers(changes)}")
            continue
        if item.get("source") == "discard":
            # A removed copy: what leaves the model is its difference from the file that keeps the id.
            kept = ", ".join(item.get("keptPaths") or []) or "-"
            lines.append(f"  {item.get('path')} DISCARD copy of {item.get('entity')} {item.get('recordId')}"
                         f" kept in {kept} bytes={(item.get('byteHash') or 'none')[:12]} size={item.get('size')}")
            lines.append(f"    vs kept: {_pointers(changes) if changes else 'same content'}")
            continue
        lines.append(f"  {item.get('path')} state={item.get('state')} cause={item.get('cause')}"
                     f" bytes={(item.get('byteHash') or 'none')[:12]} size={item.get('size')}"
                     f" changed fields={len(changes) if changes is not None else '-'}")
        if isinstance(item.get("rekey"), dict):
            # A new key (a rekey, or a rewrite of a later holder): the old one stays a former key (keyAliases);
            # the kept holder keeps it as its key.
            rekey = item["rekey"]
            lines.append(f"    REKEY {rekey.get('from')} -> {rekey.get('to')} ({rekey.get('from')} stays a keyAlias;"
                         f" kept on {', '.join(rekey.get('keptPaths') or []) or '-'})")
        # What the human overwrites: the fields against the broken file and against the journal value.
        for label, found in (("vs file", changes), ("vs journal", item.get("journalChanges"))):
            if found:
                lines.append(f"    {label}: {_pointers(found)}")
        if item.get("droppedEdits"):
            shown = item["droppedEdits"][:SHOWN_POINTERS]
            more = len(item["droppedEdits"]) - len(shown)
            lines.append(f"    drops outside edits: {', '.join(shown)}{f' (+{more} more)' if more > 0 else ''}")
    lines.append(f"impact candidates: {len(prepared.get('impacts') or [])}")
    return lines


SHOWN_POINTERS = 6  # changed fields named per repair in the approval prompt


def _pointers(changes):
    """Changed JSON Pointers of one diff, with short scalar values (lifecycle, status) shown as before -> after."""
    def short(value):
        text = json.dumps(value, ensure_ascii=False)
        return text if not isinstance(value, (dict, list)) and len(text) <= 40 else None

    parts = []
    for change in [c for c in changes if isinstance(c, dict)][:SHOWN_POINTERS]:
        pointer = change.get("path") or "/"
        before, after = short(change.get("before")), short(change.get("after"))
        if change.get("kind") == "changed" and before and after and pointer != "/revision":
            pointer += f" {before} -> {after}"
        parts.append(pointer)
    more = len(changes) - len(parts)
    return ", ".join(parts) + (f" (+{more} more)" if more > 0 else "")


def human_terminal(prepared):
    """Whether a prepared request changes a setting only a person at a terminal approves (approvalRequirement
    humanTerminal: a weakened approval policy, approval.terminal_settings)."""
    requirement = prepared.get("approvalRequirement") if isinstance(prepared, dict) else None
    return isinstance(requirement, dict) and bool(requirement.get("humanTerminal"))


def important_keys(prepared):
    """The keys of the Nodes whose x-important values a prepared request breaks (approvalRequirement.importantChanges),
    sorted; only the person approves it (at a terminal, in the GUI, or recorded without a terminal with their name and
    words: person_approve_argv), never an AI decision."""
    requirement = prepared.get("approvalRequirement") if isinstance(prepared, dict) else None
    items = requirement.get("importantChanges") if isinstance(requirement, dict) else None
    return sorted({str(item.get("key") or item.get("nodeId")) for item in items or () if isinstance(item, dict)})


def repairs_in(prepared):
    """Whether a prepared request rewrites a broken record (its approval is always a human's at a terminal)."""
    operations = (prepared.get("changeSet") or {}).get("operations") or []
    return bool(prepared.get("repairs")) or any(isinstance(op, dict) and op.get("action") == "repair"
                                                for op in operations)


def confirm_interactively(prepared, request_hash, project=None):
    """The prompt: the plain summary a person reads (request_summary, in the language of the environment), the
    exact lines of the request, then `yes <hash8>`. `project` names the store the summary reads names from
    (`apply --approve`); without it the request's projectRoot is read."""
    hash8 = request_hash[:8]
    summary = plain_summary(prepared, RequestNames.read(prepared, project), summary_language())
    prompt = "\n".join([f"Approve prepared request {hash8} (requestHash {request_hash})?",
                        *summary, "Details:",
                        *describe_request(prepared),
                        f"Type 'yes {hash8}' to approve; anything else aborts: "])
    sys.stderr.write(prompt)
    sys.stderr.flush()
    if sys.stdin.readline().strip() != f"yes {hash8}":
        raise CLIError("APPROVAL_NOT_CONFIRMED", f"approval requires typing 'yes {hash8}'; nothing was recorded")


def approve_request(prepared, path, *, by, non_interactive, project=None, reason=None):
    """Record a human decision about one requestHash; never approves on the AI's behalf. `reason` is the person's
    words (approve --by --reason); a change of a value marked important recorded without a terminal needs them."""
    kind = prepared.get("kind")
    if not isinstance(kind, str) or kind not in PREPARED_KINDS:
        raise ValueError(f"not a prepared request (kind must be one of {sorted(PREPARED_KINDS)}): {path}")
    request_hash = prepared.get("requestHash")
    if not isinstance(request_hash, str) or not REQUEST_HASH.fullmatch(request_hash):
        raise ValueError(f"prepared request has no valid requestHash: {path}")
    if not by.strip():
        raise ValueError("--by must name the actual approver")
    if by.strip().lower().startswith("ai:"):
        raise CLIError("INVALID_INPUT", f"--by names the person who approves, not an AI ({by}): an AI records its own "
                                        "decision with --ai under AI decision mode; nothing was recorded")
    if reason is not None:
        reason = person_words(reason)
    # The decision is about the request shown here: a file edited (or cut down) after prepare is refused,
    # so a repair cannot be hidden from the checks below by removing it from the copy being approved.
    if document_hash({key: value for key, value in prepared.items() if key != "requestHash"}) != request_hash:
        raise ValueError(f"prepared request does not match its requestHash (changed after prepare?): {path}")
    if repairs_in(prepared) and (non_interactive or not interactive()):
        raise CLIError("NON_INTERACTIVE_APPROVAL",
                       "a repair request is approved only by a human at a terminal: run inspan approve in a "
                       "terminal without --non-interactive and compare the diffs in the request first")
    if human_terminal(prepared) and (non_interactive or not interactive()):
        raise CLIError("NON_INTERACTIVE_APPROVAL",
                       terminal_subject(prepared["approvalRequirement"]["humanTerminal"])
                       + " is approved only by a person at their own terminal: they run inspan config ai-decides on, "
                       "inspan config loop-mode on or inspan approve there; nothing was recorded")
    requirement = prepared.get('approvalRequirement') or {}
    if (owner_human_questions(requirement) or 'last_verifies' in requirement.get('riskFlags', ())) and non_interactive and reason is None:
        raise CLIError('INVALID_INPUT', 'this decision belongs to the person: --non-interactive requires their name '
                       'and their own words in --reason; ask them before recording it')
    if important_keys(prepared) and non_interactive and reason is None:
        raise CLIError("INVALID_INPUT",
                       "this changes a value marked important (" + ", ".join(important_keys(prepared))
                       + "): a person's approval recorded without a terminal carries their own words; ask them, and "
                       "only on their yes run " + person_approve_line(path, "<approval file>") + "; nothing was "
                       "recorded")
    if interactive():
        confirm_interactively(prepared, request_hash, project)
        via = "interactive_tty"
    elif non_interactive:
        via = "non_interactive"
    elif important_keys(prepared):
        raise CLIError("NON_INTERACTIVE_APPROVAL",
                       no_terminal() + ", so nothing was recorded. This changes a value marked important ("
                       + ", ".join(important_keys(prepared)) + "): " + ASK_PERSON + ": "
                       + person_approve_line(path, "<approval file>"))
    else:
        raise CLIError("NON_INTERACTIVE_APPROVAL",
                       no_terminal() + ", so nothing was recorded: ask the person to run "
                       + shlex.join(["inspan", "approve", str(path), "--by", "<their name>", "--out", "<approval file>"])
                       + " in their own terminal, or to approve it in inspan gui")
    record = {"status": "approved", "requestHash": request_hash, "approvedBy": by,
              "approvedAt": timestamp(), "approvedVia": via, **({"reason": reason} if reason is not None else {})}
    validate_contract(record, "approval.schema.json")
    return record


# What a host AI does with a change of a value marked important, which only the person decides: it asks them in the
# conversation and records only their yes, in their name and words.
ASK_PERSON = ("only the person decides it: ask them in the conversation (the value before -> after and the words it "
              "was marked with), and only after they agree record their approval with their name and their own "
              "words, then apply it; never record it on your own")


def person_approve_line(prepared_path, approval_path):
    """person_approve_argv as a shell line whose placeholders stay unquoted (an unedited paste is a syntax error)."""
    argv = person_approve_argv(prepared_path, approval_path)
    return shlex.join(argv[:-4]) + " " + " ".join(argv[-4:])


def person_words(text):
    """`approve --by --reason`: the person's words, 1..1000 characters with one that is not blank."""
    if not isinstance(text, str) or not text.strip() or len(text) > 1000:
        raise CLIError("INVALID_INPUT", "--reason with --by is the person's own words (1..1000 characters); nothing "
                                        "was recorded")
    return text


def ai_approve_request(prepared, path, *, ai, reason, evidence):
    """An AI's decision about one requestHash under AI decision mode (approvedVia ai_decision): refused unless the
    prepared request's approvalRequirement.aiDecision is decidable (ai_approval_refusal, the check Apply makes again on
    the rebuilt request)."""
    from ..core.ai_decisions import check_actor, decision_text, evidence_items
    from ..core.apply_engine import ai_approval_refusal
    kind = prepared.get("kind")
    if not isinstance(kind, str) or kind not in PREPARED_KINDS:
        raise ValueError(f"not a prepared request (kind must be one of {sorted(PREPARED_KINDS)}): {path}")
    request_hash = prepared.get("requestHash")
    if not isinstance(request_hash, str) or not REQUEST_HASH.fullmatch(request_hash):
        raise ValueError(f"prepared request has no valid requestHash: {path}")
    if document_hash({key: value for key, value in prepared.items() if key != "requestHash"}) != request_hash:
        raise ValueError(f"prepared request does not match its requestHash (changed after prepare?): {path}")
    actor = check_actor(ai)
    reason = decision_text(reason, "--reason (why the AI approves it)")
    items = evidence_items(evidence)
    refusal = ai_approval_refusal(prepared)
    if refusal is not None:
        raise refusal
    record = {"status": "approved", "requestHash": request_hash, "approvedBy": actor, "approvedAt": timestamp(),
              "approvedVia": "ai_decision", "reason": reason, "evidence": items}
    if (prepared.get('approvalRequirement', {}).get('aiDecision') or {}).get('scope') == 'all':
        record['scope'] = 'all'
    validate_contract(record, "approval.schema.json")
    return record


APPROVER_ASKS = 3  # empty answers `apply --approve` takes before it refuses (no default name)


def git_user_name(folder):
    """`git config user.name` in the project folder: the default the approver prompt shows, or None."""
    import subprocess  # late: only `apply --approve` at a terminal asks Git
    try:
        found = subprocess.run(["git", "config", "user.name"], cwd=folder, capture_output=True, text=True,
                               timeout=5, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    name = found.stdout.strip() if found.returncode == 0 else ""
    return name or None


def ask_approver(default):
    """The approver's name typed at the terminal; Enter takes `default` (shown in brackets)."""
    for _ in range(APPROVER_ASKS):
        sys.stderr.write(f"Approver name [{default}]: " if default else "Approver name: ")
        sys.stderr.flush()
        line = sys.stdin.readline()
        if not line:  # end of input
            break
        name = line.strip() or default
        if name:
            return name
    raise CLIError("APPROVAL_NOT_CONFIRMED", "--approve needs the approver's name; nothing was recorded or applied")


WAITING_NAMES = 4000  # names `waiting_request` looks at in <app>/design and the folders right below it
WAITING_BYTES = 32 * 1024 * 1024  # a prepared file larger than this is not read there


def waiting_request(project, change_set_id):
    """The newest prepared_apply file of this project under <app>/design (or a folder right below it; links are not
    followed) whose ChangeSet is `change_set_id`: a change compiled and prepared that was never applied. Only
    read, for the error of a command that needs the applied ChangeSet; None when no such file is there."""
    design = Path(project).parent / "design"
    folders, found, seen = [design], [], 0
    for folder in folders:
        try:
            with os.scandir(folder) as entries:
                names = sorted(entries, key=lambda item: item.name)
        except OSError:
            continue
        for entry in names:
            seen += 1
            if seen > WAITING_NAMES:
                break
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISDIR(info.st_mode) and folder == design:
                folders.append(Path(entry.path))
            elif (stat.S_ISREG(info.st_mode) and info.st_size <= WAITING_BYTES
                  and (entry.name == "prepared.json" or entry.name.endswith(".prepared.json"))):
                found.append((info.st_mtime_ns, Path(entry.path)))
    for _, path in sorted(found, reverse=True):
        try:
            data = path.read_bytes()
            if change_set_id.encode() not in data:
                continue
            prepared = json.loads(data)
        except (OSError, ValueError):
            continue
        if (isinstance(prepared, dict) and prepared.get("kind") == "prepared_apply"
                and isinstance(prepared.get("changeSet"), dict) and prepared["changeSet"].get("id") == change_set_id
                and prepared.get("projectRoot") in (str(Path(project).resolve()), str(Path(project)))):
            return path
    return None


def _needs_approval(path):
    """Whether the prepared request at `path` needs a person's approval: anything but an explicit
    `approvalRequirement.required: false` (a request that needs none, or whose review is deferred) counts as needing it."""
    try:
        requirement = json.loads(path.read_bytes()).get("approvalRequirement")
    except (OSError, ValueError, AttributeError):
        return True
    return not (isinstance(requirement, dict) and requirement.get("required") is False)


def pending_approval(project, change_set_id, project_arg=None, *, then):
    """The error for a ChangeSet that is only prepared (waiting_request), else None. `then` is the command to run
    again after it is applied. PendingApprovalError (owner human) when the request needs a person's approval;
    NotAppliedError (owner ai, the plain `inspan apply` line) when it needs none or its review is deferred."""
    path = waiting_request(project, change_set_id) if isinstance(change_set_id, str) and change_set_id else None
    if path is None:
        return None
    prepared = shown_path(path)
    if not _needs_approval(path):
        return NotAppliedError(change_set_id, prepared,
                               shlex.join(["inspan", "apply", prepared]) + project_option(project_arg), then)
    approval = shown_path(decision_path(path))
    command = (shlex.join(["inspan", "apply", prepared, "--approve", "--approval", approval])
               + project_option(project_arg))
    decide = person = None
    apply_argv = (["inspan", "apply", prepared, "--approval", approval]
                  + (["--project", str(project_arg)] if project_arg is not None else []))
    if _ai_decidable(path):
        # AI decision mode: the AI decides it (approve --ai), applies it with that file, then runs `then`.
        decide = {"decideArgv": ai_approve_argv(prepared, approval), "applyArgv": apply_argv}
    elif _important(path):
        # A value marked important: the person decides it in the conversation; the AI records only their yes.
        person = {"ask": ASK_PERSON, "line": person_approve_line(prepared, approval),
                  "argv": person_approve_argv(prepared, approval), "applyArgv": apply_argv}
    return PendingApprovalError(change_set_id, prepared, command, then, decide, person)


def _important(path):
    """Whether the prepared request at `path` changes a value marked important (approvalRequirement.importantChanges)."""
    try:
        requirement = json.loads(path.read_bytes()).get("approvalRequirement")
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(requirement, dict) and bool(requirement.get("importantChanges"))


def _ai_decidable(path):
    """Whether the prepared request at `path` says an AI may decide it (approvalRequirement.aiDecision.decidable,
    written under AI decision mode; apply checks it again against the decider of its own time)."""
    try:
        requirement = json.loads(path.read_bytes()).get("approvalRequirement")
    except (OSError, ValueError, AttributeError):
        return False
    return isinstance(requirement, dict) and ((requirement.get("aiDecision") or {}).get("decidable") is True)


def refuse_rejected(prepared_path, prepared):
    """A person's rejection next to a prepared file (rejection_of) stops every apply of it: `apply` (with or without
    --approve or --approval), `change` and the GUI, whether the request needs approval or not. The record is never
    moved by Inspan; the person moves it away, or the change is prepared under a new name."""
    request_hash = prepared.get("requestHash") if isinstance(prepared, dict) else None
    record = rejection_of(prepared_path, request_hash)
    if record is None:
        return
    target = shown_path(decision_path(prepared_path))
    who = ", ".join(str(record[key]) for key in ("approvedBy", "approvedAt") if record.get(key))
    raise CLIError("APPROVAL_REJECTED",
                   f"{target} records a person's rejection of request {record['requestHash'][:8]}"
                   + (f" ({who})" if who else "") + (f": {record['reason']}" if record.get("reason") else "")
                   + "; this prepared request is not applied while that record is there. A host AI never moves it "
                   "and prepares the change under a new name instead; the person may move it away; nothing was "
                   "applied")


def approval_at_terminal(args, prepared, project):
    """`apply --approve`: the approval to apply with, decided by a human at this terminal.

    When the request needs approval, the approver types a name and `yes <hash8>` (approve_request) and the
    record is written by exclusive create before the apply. A valid approval of this requestHash already in the
    file (a rerun after a failed apply) is reused only when a human typed it at a terminal (`approvedVia:
    interactive_tty`), and the summary and `yes <hash8>` are still asked (the name is not); any other record is
    refused, never overwritten. A host AI's shell is not a terminal, so it is refused like `inspan approve`
    without --non-interactive.
    """
    if args.non_interactive or not interactive():
        raise CLIError("NON_INTERACTIVE_APPROVAL",
                       "apply --approve is for a human in their own terminal" + (
                           " and takes no --non-interactive" if args.non_interactive else ": " + no_terminal())
                       + "; apply with an approval file a human made instead (--approval FILE)")
    requirement = prepared.get("approvalRequirement") if isinstance(prepared.get("approvalRequirement"), dict) else {}
    deferral = requirement.get("deferral") if isinstance(requirement.get("deferral"), dict) else {}
    if not requirement.get("required") and deferral.get("status") != "deferred":
        return None  # a deferred request a person applies here is approved here: no later review is owed
    path = args.approval if args.approval is not None else args.prepared.parent / "approval.json"
    shown = shown_path(path)
    if os.path.lexists(path):
        found = load_object(path)
        try:
            validate_contract(found, "approval.schema.json")
        except (ApplyError, ValueError) as exc:
            raise CLIError("INVALID_INPUT", f"{shown} is not an approval record ({exc}); nothing was applied") from exc
        if found["status"] != "approved" or found["requestHash"] != prepared.get("requestHash"):
            raise CLIError("APPROVAL_CONFLICT",
                           f"{shown} is not an approval of this request {str(prepared.get('requestHash'))[:8]} (it "
                           f"records {found['status']} of {found['requestHash'][:8]}): move it away or name a new "
                           "file with --approval; nothing was applied")
        if found.get("approvedVia") != "interactive_tty":
            raise CLIError("APPROVAL_CONFLICT",
                           f"{shown} records an approval not typed at a terminal (approvedVia "
                           f"{found.get('approvedVia') or 'missing'}); apply --approve reuses only one a human typed: "
                           "apply it with --approval, or move it away (or name a new file with --approval) to approve "
                           "here; nothing was applied")
        sys.stderr.write(f"Using the approval in {shown} ({found['approvedBy']}, {found['approvedAt']}); "
                         "confirm the request again\n")
        confirm_interactively(prepared, prepared["requestHash"], project)
        return found
    precheck_outputs((path,), project)
    name = ask_approver(git_user_name(project.parent))
    record = approve_request(prepared, args.prepared, by=name, non_interactive=False, project=project)
    try:
        write_output_bytes(path, encode_json(record), project)
    except (OSError, StoreError) as exc:
        raise CLIError("OUTPUT_WRITE_FAILED", f"{exc}; nothing was applied") from exc
    sys.stderr.write(f"Approval recorded in {shown}\n")
    return record


def run(args):
    command = args.command
    if command == "approve":
        if getattr(args, "project", None) is not None:
            raise ValueError("approve reads a prepared request file; omit --project")
        if args.ai is not None:
            if args.non_interactive:
                raise CLIError("INVALID_INPUT", "--ai records an AI decision; --non-interactive is a person's run")
            from ..core.ai_decisions import check_actor, decision_text, evidence_items
            actor = check_actor(args.ai)
            try:
                decision_text(args.reason, "--reason (why the AI approves it)")
                evidence_items(args.evidence)
            except ValueError as exc:
                argv = ai_approve_argv(args.prepared, args.out if args.out is not None else "<approval file>")
                argv[argv.index(AI_NAME)] = actor
                raise CLIError("INVALID_INPUT", f"{exc}; nothing was recorded. Run it as: {shlex.join(argv)}") from exc
            result = ai_approve_request(load_object(args.prepared), args.prepared, ai=actor, reason=args.reason,
                                        evidence=args.evidence)
        else:
            if args.evidence:
                raise CLIError("INVALID_INPUT", "--evidence goes with --ai (an AI decision)")
            result = approve_request(load_object(args.prepared), args.prepared, by=args.by,
                                     non_interactive=args.non_interactive, reason=args.reason)
        if args.out is not None:
            emit_output(args.out, encode_json(result), None, result)
        return result, 0
    project = find_project(getattr(args, "project", None))
    if command == "change":
        return run_change(args, project)
    status = 0
    if command in ("compile", "prepare"):
        check_plan_output(args, project)  # refuse an existing --out before computing, so stdout gets the error only
    if command == "compile":
        proposal = load_object(args.proposal)
        try:
            changeset, info = compile_proposal(proposal, project, **scan_inputs(args))
        except CompileError as exc:
            if exc.code == 'STALE_REVISION' and exc.stale:
                exc.stale = describe_stale(project, exc.stale)  # currentRevision and the ChangeSet that moved it
            raise
        # Unit names against the file text (code layer, validate-proposal's check): advice, the ChangeSet is unchanged.
        info["warnings"] = list(info.get("warnings", [])) + add_unit_warnings(
            {"errors": [], "warnings": []}, proposal, project)["warnings"]
        result = {"changeSet": changeset, "compileInfo": info}
    elif command == "prepare":
        plan = load_object(args.plan)
        result = prepare_apply(project, plan.get("changeSet", plan))
    elif command == "rollback":
        result = prepare_rollback(project, args.change_set_id, args.reason)
    elif command == "delete":
        result = prepare_node_deletion(project, args.node_id, permanent=args.permanent)
    elif command == "restore":
        result = prepare_node_restore(project, args.trash_id)
    elif command == "apply":
        check_observe_reason(args, project)
        prepared = load_object(args.prepared)
        if args.observe and prepared.get("kind") == "prepared_erasure":
            raise CLIError("INVALID_INPUT", "--observe records observations for a ChangeSet; an erasure "
                                            "(prepared_erasure) has none: apply it without --observe")
        refuse_rejected(args.prepared, prepared)
        if args.approve or args.non_interactive:
            approval = approval_at_terminal(args, prepared, project)
        else:
            approval = load_object(args.approval) if args.approval else None
        result = with_recovery_ids(apply_changeset(project, prepared, approval))
        if result["status"] != "applied":
            status = 2
        elif result.get("kind") == "apply_result":
            # A managed project: the commands that link the code, as `change` prints them when it applies itself
            # (a request that needed approval ends here). Nothing to link, or not managed: the result is as it was.
            linking = linking_next(project, result["changeSetId"], args.project)
            if linking:
                result = {**result, "next": linking}
        if args.observe:
            result = {**result, "observations": observe_after(project, result, args.observe_reason,
                                                              test_run_arg(args))}
            if status == 0 and result["observations"]["status"] in ("partial", "failed"):
                status = OBSERVE_INCOMPLETE
    else:
        result = with_recovery_ids(recover_transaction(project, args.transaction_id) if args.transaction_id
                                   else recover_pending(project))
        if result["status"] in ("conflicted", "recovery_required"):
            status = 2
    return finish(args, project, result, status)


def with_recovery_ids(result):
    """An apply or recover result with status recovery_required names its journal for a driver: `txIds`
    (`inspan recover <id>` recovers it)."""
    if isinstance(result, dict) and result.get("status") == "recovery_required" and result.get("transactionId"):
        return {**result, "txIds": [result["transactionId"]]}
    return result


def already_applied(project, proposal):
    """The change_result of a Proposal applied before (applied_record: ALREADY_APPLIED), else None. A retry of
    `change` with the same Proposal file reports the earlier apply and writes nothing; PROPOSAL_ID_REUSED and the
    COMPILE_ERROR of an older record without proposalHash are raised."""
    with project_access(project, mode="read") as root:
        try:
            applied_record(root, proposal)
        except CompileError as exc:
            if exc.code != "ALREADY_APPLIED":
                raise
            change_set_id = exc.detail["changeSetId"]
            facts = applied_facts(root, change_set_id)
        else:
            return None
    return {"kind": "change_result", "status": "already_applied", "proposalId": proposal.get("proposalId"),
            "changeSetId": change_set_id, "transactionId": facts["transactionId"], "appliedAt": facts["appliedAt"],
            "reverted": facts["reverted"]}


def no_observations(status, change_set_id=None, **detail):
    """A change_set_observations result that recorded nothing (`not_run`, or `failed` with `error`): the same keys
    as observe_change_set's, empty, plus the `reason` or `error`."""
    return {"kind": "change_set_observations", "changeSetId": change_set_id, "status": status, "nodeIds": [],
            "items": [], "counts": {"recorded": 0, "current": 0, "skipped": 0, "error": 0},
            "validationAuthority": "bytes_only", **detail}


def check_observe_reason(args, project=None):
    """`apply|change --reason` (or --test-run) justifies the observations of --observe; alone it has nothing to
    justify. In loop mode a --reason is refused (loop_reason_refused) before anything is applied."""
    for value, flag in ((args.observe_reason, "--reason"), (getattr(args, "test_run", None), "--test-run")):
        if value is not None and not args.observe:
            raise CLIError("INVALID_INPUT", f"{flag} is used with --observe: it is stored on the observations "
                                            "recorded after the apply")
    if args.observe_reason is not None:
        check_observation_reason(args.observe_reason)
        if project is not None:
            loop_reason_refused(project, args)


def observe_after(project, applied, reason=None, test_run=None):
    """`apply|change --observe`: observe_change_set after a committed apply; its own failure never hides the apply.
    A file a commit made outside the session changed needs `reason` or `test_run` (COMMITTED_OUTSIDE items)."""
    if not isinstance(applied, dict) or applied.get("kind") != "apply_result" or applied.get("status") != "applied":
        status = applied.get("status") if isinstance(applied, dict) else None
        return no_observations("not_run", reason=f"nothing was applied (apply status {status})")
    try:
        return observe_change_set(project, applied["changeSetId"], outside=committed_outside, reason=reason,
                                  test_run=test_run)
    except HANDLED_ERRORS as exc:
        return no_observations("failed", applied["changeSetId"], error=error_envelope(exc))


def change_files(project, proposal):
    """The files `change` writes for a Proposal file, and the approval file its approve command names.

    NAME.proposal.json (or NAME.json) gives NAME.plan.json, NAME.prepared.json and NAME.approval.json: next to the
    Proposal when it lies under <app>/design/, in <app>/design/ otherwise (created when missing), as the separate
    commands write them with --out (agents/common.md, section 9).
    """
    source = proposal.expanduser().absolute()
    design = project.parent / "design"
    inside = design.resolve() in source.resolve().parents
    folder = source.parent if inside else design
    name = source.name
    for suffix in (".proposal.json", ".json"):
        if name.endswith(suffix) and len(name) > len(suffix):
            name = name[:-len(suffix)]
            break
    return {"plan": folder / f"{name}.plan.json", "prepared": folder / f"{name}.prepared.json",
            "approval": folder / f"{name}.approval.json"}


def own_outputs(files, project, proposal_id):
    """Whether the plan and prepared files on disk are this Proposal's own, not yet applied and undecided: what
    `compile --out` and `prepare --out` wrote for it before. `change` writes them again from the same Proposal."""
    if not isinstance(proposal_id, str) or os.path.lexists(decision_path(files["prepared"])):
        return False
    try:
        plan = load_object(files["plan"])
        prepared = load_object(files["prepared"]) if os.path.lexists(files["prepared"]) else None
    except (CLIError, OSError, ValueError):
        return False
    def field(document, key):
        value = document.get(key) if isinstance(document, dict) else None
        return value if isinstance(value, dict) else {}
    if not isinstance(plan, dict) or field(plan, "compileInfo").get("proposalId") != proposal_id:
        return False
    change_id = field(plan, "changeSet").get("id")
    if not isinstance(change_id, str):
        return False
    if prepared is not None and (field(prepared, "changeSet").get("id") != change_id
                                 or field(prepared, "approvalRequirement").get("required") is not False):
        return False  # a request a person may be reviewing for approval is never written over
    try:
        with project_access(project, mode="read") as root:
            status = HistoryQuery(root).trace(change_id).get("executionStatus")
    except (ValueError, OSError, StoreError, TypeError):
        return True  # never applied
    return status != "committed"  # committed: resume it, never apply it again; a rolled-back attempt may rerun


def check_change_outputs(files, project, replace, proposal_id=None):
    """Refuse the plan and prepared targets before anything is computed, as compile/prepare --out do. The files
    `compile --out`/`prepare --out` wrote for this same Proposal, unapplied and with no decision next to them, are
    written again without --replace: returns the keys of the files found then ("plan", and "prepared" when it
    existed), which alone may be written over; a file that appears later is refused as a new one would be."""
    try:
        folder = files["plan"].parent
        if os.path.lexists(folder) and not folder.is_dir():
            raise StoreError(f"working folder is not a folder: {folder}")
        own = set()
        if not replace and os.path.lexists(files["plan"]) and own_outputs(files, project, proposal_id):
            replace = True
            own = {key for key in ("plan", "prepared") if os.path.lexists(files[key])}
        for path in (files["plan"], files["prepared"]):
            if replace and folder.is_dir():
                replace_target(path, project)
            else:
                output_target(path, project)
    except (OSError, StoreError) as exc:
        hint = "; pass --replace to overwrite it" if "already exists" in str(exc) else ""
        raise CLIError("OUTPUT_WRITE_FAILED", f"{exc}{hint}") from exc
    return own


def run_change(args, project):
    """`inspan change`: validate-proposal -> compile -> prepare, then apply when no approval is required.

    The plan and prepared request are written (both, after prepare, before apply) as `compile --out` and
    `prepare --out` would write them; apply re-derives the approval requirement under the lock like `apply`.
    Exit codes: 0 applied, 1 Proposal errors (nothing written), 2 an error, an apply that refused (StepError: the
    result names the written files) or did not commit, CHANGE_APPROVAL when the request needs a person's approval,
    OBSERVE_INCOMPLETE when it was applied but --observe could not record every observation.
    """
    decide = ai_decide_args(args)  # takes --reason as the decision's reason when --ai-decide is given
    check_observe_reason(args, project)
    files = change_files(project, args.proposal)
    proposal = load_object(args.proposal)
    # A retry of an applied Proposal first: before the output check (its plan file exists) and validate-proposal
    # (its own apply moved the revisions it names).
    done = already_applied(project, proposal)
    if done is not None:
        return (done if args.format == "json" else already_applied_text(done)), 0
    rewritten = check_change_outputs(files, project, args.replace,
                                     proposal.get("proposalId") if isinstance(proposal, dict) else None)
    validation = add_unit_warnings(check_proposal(proposal, project, **scan_inputs(args)), proposal, project)
    if validation.get("staleRevisions"):
        validation["staleRevisions"] = describe_stale(project, validation["staleRevisions"])
    result = {"kind": "change_result", "status": "invalid_proposal",
              "proposal": str(args.proposal.expanduser().absolute()), "proposalId": proposal.get("proposalId"),
              "validation": validation, "changeSetId": None, "operationCount": None, "nodes": [], "compileWarnings": [],
              "files": {}, "requestHash": None, "approvalRequirement": None, "impactCount": None, "apply": None,
              "next": [], "nextSteps": [], "notes": []}
    if rewritten:
        result["notes"].append("the plan and prepared files compile/prepare --out wrote for this Proposal were "
                               "written again (inspan change does those steps itself)")
    if args.observe:
        result["observations"] = no_observations("not_run", reason="nothing was applied")
    if validation["errors"]:
        result["notes"].append("nothing was compiled or written; fix the Proposal and run inspan change again")
        if args.observe:
            result["observations"]["reason"] = "the Proposal has errors; nothing was applied"
        return change_output(args, result), 1
    try:
        changeset, info = compile_proposal(proposal, project, **scan_inputs(args))
    except CompileError as exc:
        if exc.code == "STALE_REVISION" and exc.stale:
            exc.stale = describe_stale(project, exc.stale)
        raise
    prepared = prepare_apply(project, changeset)
    result["nodes"] = changed_nodes(project, changeset, info)
    result.update(changeSetId=changeset["id"], operationCount=len(changeset["operations"]),
                  compileWarnings=info.get("warnings", []), requestHash=prepared["requestHash"],
                  approvalRequirement=prepared["approvalRequirement"], impactCount=len(prepared["impacts"]))
    for key, value in (("plan", {"changeSet": changeset, "compileInfo": info}), ("prepared", prepared)):
        try:
            files[key].parent.mkdir(exist_ok=True)  # only <app>/design can be missing (change_files)
            if args.replace or key in rewritten:
                replace_output_bytes(files[key], encode_json(value), project)
            else:
                write_output_bytes(files[key], encode_json(value), project)
        except (OSError, StoreError) as exc:
            result["notes"].append("nothing was applied: a working file could not be written")
            raise OutputError(f"{exc}", change_output(args, result)) from exc
        result["files"][key] = str(files[key])
    decision = prepared["approvalRequirement"].get("aiDecision")
    ai_approval = None
    if prepared["approvalRequirement"]["required"] and decide is not None and (decision or {}).get("decidable"):
        ai_approval = ai_approve_request(prepared, files["prepared"], **decide)
        try:
            write_output_bytes(files["approval"], encode_json(ai_approval), project)
        except (OSError, StoreError) as exc:
            result["notes"].append("nothing was applied: the AI decision could not be written")
            raise OutputError(f"{exc}", change_output(args, result)) from exc
        result["files"]["approval"] = str(files["approval"])
    if prepared["approvalRequirement"]["required"] and ai_approval is None:
        prepared_path, approval_path = shown_path(files["prepared"]), shown_path(files["approval"])
        result["status"] = "approval_required"
        if prepared["approvalRequirement"].get("importantChanges"):
            # Values marked important (x-important): only the person's, under every decider.
            result["importantChanges"] = [dict(item) for item in prepared["approvalRequirement"]["importantChanges"]]
            if not (decision or {}).get('decidable'):
                result.update(kept_record(project, prepared, proposal, decide, files["prepared"]))
        blocked = (prepared["approvalRequirement"].get("deferral") or {}).get("blockedBy")
        if blocked:
            result["notes"].append("deferred review (approval.deferReview) does not apply this change before a "
                                   "person approves it: " + ", ".join(blocked))
        options = (project_option(args.project) + (" --observe" if args.observe else "")
                   + (" --reason " + shlex.quote(args.observe_reason) if args.observe_reason is not None else "")
                   + (" --test-run " + shlex.quote(args.test_run) if getattr(args, "test_run", None) else ""))
        # One line for the approver's own terminal (apply --approve asks the name and `yes <hash8>`); the two
        # steps stay for a host AI that applies with the approval file a human made.
        result["next"] = [shlex.join(["inspan", "apply", prepared_path, "--approve", "--approval", approval_path])
                          + options]
        result["nextSteps"] = [shlex.join(["inspan", "approve", prepared_path, "--out", approval_path])
                               + f" --by {APPROVER}",
                               shlex.join(["inspan", "apply", prepared_path, "--approval", approval_path]) + options]
        if result.get("importantChanges") and not (decision or {}).get('decidable'):
            # The person decides a value marked important: the session asks them in the conversation and records
            # only their yes, with their name and words (approvedVia non_interactive with reason).
            result["personArgv"] = person_approve_argv(prepared_path, approval_path)
            result["nextSteps"] = [person_approve_line(prepared_path, approval_path),
                                   shlex.join(["inspan", "apply", prepared_path, "--approval", approval_path]) + options]
        if os.path.lexists(files["approval"]):
            result["notes"].append(existing_approval_note(files["approval"], approval_path))
        if args.observe:
            result["observations"]["reason"] = "approval required: the printed apply command observes after the apply"
        if decide is not None:
            result["notes"].append(
                "--ai-decide approved nothing: " + ("AI decision mode is off (AI_DECIDES_OFF: config approval.decider "
                                                    "is not ai, or config.json differs from its journal)"
                                                    if decision is None else "an AI may not decide this request "
                                                    f"(AI_NOT_DECIDABLE: {', '.join(decision['notDecidable'])})")
                + "; a person approves it")
        result.update(approval_blocked(args, prepared, decision, decide, prepared_path, approval_path))
        if decide is None and result.get("aiDecidable"):
            result["notes"].append(FIRST_CALL_NOTE)
        if "observations" in result:  # observations stays the last key before exitCode
            result["observations"] = result.pop("observations")
        return change_output(args, result), CHANGE_APPROVAL
    deferral = prepared["approvalRequirement"].get("deferral")
    try:
        refuse_rejected(files["prepared"], prepared)  # a person rejected the change under this name (the GUI's [Reject])
        applied = apply_changeset(project, prepared, ai_approval)
    except HANDLED_ERRORS as exc:
        # apply refuses before its journal (PRECONDITION_CONFLICT, APPROVAL_REQUIRED, STORE_BUSY, ...): nothing was applied,
        # but the plan and prepared files are written and a plain rerun would refuse them.
        error = error_envelope(exc)
        result["status"] = "apply_refused"
        if error["code"] == "APPROVAL_REJECTED":
            result["notes"].append(existing_approval_note(files["approval"], shown_path(files["approval"])))
        else:
            result["notes"].append(f"nothing was applied: apply refused ({error['code']}); the plan and prepared files "
                                   "stay. Fix the cause, then run "
                                   + shlex.join(["inspan", "apply", shown_path(files["prepared"])])
                                   + project_option(args.project) + " or inspan change again (it writes its own plan and prepared files again)")
        if args.observe:
            result["observations"]["reason"] = f"nothing was applied (apply refused: {error['code']})"
        raise StepError(error, change_output(args, result)) from exc
    applied = with_recovery_ids(applied)
    result.update(status=applied["status"], apply=applied)
    status = 0 if applied["status"] == "applied" else 2
    if decide is not None and ai_approval is None:
        result["notes"].append("no approval was needed: --ai-decide recorded no decision")
    if ai_approval is not None:
        result["approval"] = {"status": "approved", "approvedVia": "ai_decision", "approvedBy": ai_approval["approvedBy"]}
        if status == 0:
            result["aiDecision"] = {"decisionId": f"{applied['changeSetId']}#approval"}
            result["notes"].append("approved by an AI decision under AI decision mode: inspan decisions lists it for "
                                   "the person with its reason and evidence")
    if status == 0:
        result["next"] = linking_next(project, applied["changeSetId"], args.project)
    if status == 0 and deferral and deferral["status"] == "deferred":
        result["deferredReview"] = deferred_review(project, prepared)
        result["notes"].append(DEFERRED_NOTE)
    if args.observe:
        result["observations"] = observe_after(project, applied, args.observe_reason, test_run_arg(args))
        if status == 0 and result["observations"]["status"] in ("partial", "failed"):
            status = OBSERVE_INCOMPLETE
            result["notes"].append("the change was applied; record the observations that are missing with "
                                   "inspan artifact-observation record")
            skipped = [item for item in result["observations"]["items"] if item["status"] == "skipped"]
            if skipped:
                # A skipped file has no current observation: nothing was recorded for it, so observe is not complete.
                result["notes"].append(
                    f"{len(skipped)} file(s) were skipped and have no current observation (a missing or unreadable "
                    "file, or an unreadable observation history): restore a missing file or remove its registration "
                    "(delete_artifact), then observe it; "
                    + shlex.join(["inspan", "artifact-observation", "show", skipped[0]["artifactId"]])
                    + project_option(args.project) + " shows the state, or the error of the history")
    return change_output(args, result), status


def kept_record(project, prepared, proposal, decide, prepared_path):
    """{importantKept: [record ID], importantKeepArgv: [the person's keep line]} of a `change` that stopped on values
    marked important: Core records that each was kept (important_kept.record_stop: by the --ai-decide AI, else the
    session); a store error is a note instead, nothing else changes."""
    from ..core.important_kept import SESSION, record_stop
    try:
        ids, argvs = record_stop(project, prepared, proposal, prepared_path=prepared_path,
                                 kept_by=decide["ai"] if decide is not None else SESSION)
    except HANDLED_ERRORS as exc:
        return {"importantKeptError": error_envelope(exc)}
    return {"importantKept": ids, "importantKeepArgv": argvs}


def ai_decide_args(args):
    """{ai, reason, evidence} of `change --ai-decide` (its --reason is the decision's reason, not an observation's),
    or None; --evidence alone is refused."""
    if getattr(args, "ai_decide", None) is None:
        if getattr(args, "evidence", None):
            raise CLIError("INVALID_INPUT", "--evidence goes with --ai-decide (an AI decision)")
        return None
    from ..core.ai_decisions import check_actor, decision_text, evidence_items
    actor = check_actor(args.ai_decide, "--ai-decide")
    try:
        decide = {"ai": actor, "reason": decision_text(args.observe_reason, "--reason (why the AI approves it)"),
                  "evidence": evidence_items(args.evidence)}
    except ValueError as exc:
        raise CLIError("INVALID_INPUT", f"{exc}; nothing was written. Run it as: " + shlex.join(
            ["inspan", "change", str(args.proposal), *(["--replace"] if args.replace else []), "--ai-decide", actor,
             *AI_DECIDE_WORDS])
            + project_option(args.project)) from exc
    args.observe_reason = None  # the reason is the decision's; the observations take --test-run or nothing
    return decide


# Under AI decision mode the decision goes on the first call: `change --ai-decide` compiles, prepares, decides and
# applies a decidable request at once, and stops (exit 4) as without it when the request is not decidable.
FIRST_CALL_NOTE = ("AI decision mode: give --ai-decide ai:<name> --reason --evidence on the first inspan change; it "
                   "decides and applies a decidable request in that call")
AI_NAME = "ai:<name>"  # the placeholder of an AI's actor in a printed line (a bare name is taken too)
# What every AI decision line carries after its actor: the decision's reason and at least one evidence pair.
AI_DECIDE_WORDS = ("--reason", "<why>", "--evidence", "<what you checked>", "<what it showed>")


def ai_approve_argv(prepared_path, approval_path):
    """The `approve --ai` line an AI decides a prepared request with (written to `approval_path`)."""
    return ["inspan", "approve", str(prepared_path), "--ai", AI_NAME, *AI_DECIDE_WORDS, "--out", str(approval_path)]


def approval_blocked(args, prepared, decision, decide, prepared_path, approval_path):
    """What a driver branches on when `change` stops for approval (exit 4): `blockedOn` (human_approval, or
    ai_decision when an AI may decide it under AI decision mode) and, under the AI decider, `aiDecidable`,
    `notDecidable` and `nextArgv` (the change again with --ai-decide, or the person's apply --approve)."""
    if decision is None:
        return {"blockedOn": ["human_approval"]}
    decidable = decision["decidable"]
    if decidable:
        argv = ["inspan", "change", str(args.proposal), "--replace", "--ai-decide", AI_NAME, *AI_DECIDE_WORDS,
                *(["--observe"] if args.observe else []),
                *(["--test-run", args.test_run] if getattr(args, "test_run", None) else []), "--format", "json"]
    else:
        argv = ["inspan", "apply", prepared_path, "--approve", "--approval", approval_path]
    if args.project is not None:
        argv += ["--project", str(args.project)]
    found = {"aiDecidable": decidable, "notDecidable": list(decision["notDecidable"]),
             "blockedOn": ["ai_decision" if decidable else "human_approval"], "nextArgv": argv}
    if decidable:
        found["decideLine"] = shlex.join(argv)
    return found


# What `change` calls each Node operation of its ChangeSet, applied and not yet applied (exit 4, apply refused).
NODE_ACTIONS = {"create": ("created", "to create"), "update": ("updated", "to update"),
                "transition": ("transitioned", "to transition"), "delete": ("deleted", "to delete"),
                "restore": ("restored", "to restore")}
NODE_LINES = 20  # text lines of `nodes` before the rest collapse into a count (validate_proposal.ADVICE_LINES)


def changed_nodes(project, changeset, info):
    """`nodes` of a change_result: each Node operation of the compiled ChangeSet with the key Core issued and the
    title, so a later `finish --bind PATH=KEY` needs no lookup. A create names its data; any other action the Node
    in the store (before apply: as it is now), with the title an update's patch writes. Never content."""
    temp = {node_id: temp_id for temp_id, node_id in (info.get("temporaryIds") or {}).items()}
    stored = {}
    if any(op["entity"] == "node" and op["action"] not in ("create", "restore") for op in changeset["operations"]):
        try:
            stored = ModelQuery(project).nodes
        except HANDLED_ERRORS:
            pass  # key and title stay null; the change goes on
    items = []
    for op in changeset["operations"]:
        if op["entity"] != "node" or op["action"] not in NODE_ACTIONS:
            continue
        node = op.get("data") if op["action"] in ("create", "restore") else stored.get(op["targetId"])
        node = node or {}
        title = next((item.get("value") for item in op.get("patch") or ()
                      if item.get("path") == "/title" and item.get("op") in ("add", "replace")), node.get("title"))
        items.append({"opId": op["id"], **({"tempId": temp[op["targetId"]]} if op["targetId"] in temp else {}),
                      "nodeId": op["targetId"], "key": node.get("key"), "title": title, "action": op["action"]})
    return items


def node_lines(result):
    """`  nodes:` lines of the text form; 'created' once applied, 'to create' before (exit 4, apply refused)."""
    applied = (result.get("apply") or {}).get("status") == "applied"
    lines = []
    for item in result.get("nodes") or ():
        done, pending = NODE_ACTIONS[item["action"]]
        name = f"{item['tempId']} -> " if item.get("tempId") else ""
        lines.append(f"  nodes: {name}{item['key'] or item['nodeId']} {item['title'] or ''}".rstrip()
                     + f" ({done if applied else pending})")
    if len(lines) > NODE_LINES:
        lines = lines[:NODE_LINES] + [f"  nodes: {len(lines) - NODE_LINES} more (--format json lists them)"]
    return lines


DEFERRED_NOTE = ("applied without approval under deferred review (approval.deferReview): the person reviews it "
                 "afterwards and accepts it or rolls it back, in inspan gui or with inspan change-review in their own "
                 "terminal; report this ChangeSet and its reasons to the person in your handoff")


def deferred_review(project, prepared):
    """The `deferredReview` of a change applied under approval.deferReview: why a person reviews it (requiredBy
    messages) and the queue (open deferred ChangeSets, maxOpen)."""
    from ..core.change_review import deferred_queue  # late: only a deferred apply reads the queue
    requirement = prepared["approvalRequirement"]
    reasons = list(dict.fromkeys(item["message"] for item in requirement.get("requiredBy") or []))
    try:
        queue = deferred_queue(project)
        opened, most = queue["open"], queue["maxOpen"]
    except HANDLED_ERRORS:
        opened = most = None  # the apply stands; the queue is read again by change-review list
    return {"status": "deferred", "reasons": reasons, "open": opened, "maxOpen": most}


class ChainedLine(str):
    """A `next` line (a plain string in JSON) that also keeps `chain`: the same command with the tests and the
    recording call after it in one shell line, as the text form of `change` and `apply` prints it."""
    chain = None


# The finish first call's AI decision words under AI decision mode (the start bundle's `aiFirstCall` finish line).
FINISH_AI_WORDS = ('--bind', '<PATH=KEY>', '--ai', 'ai:<name>', '--reason', '<why>', '--evidence',
                   '<what you checked>', '<what it showed>')


def linking_next(project, change_set_id, project_arg=None):
    """The `next` of `change` and `apply` after an apply in a managed project (Config `implementation.managed`)
    that changed an implementation-layer Node built in code (`changes_code`), linked yet or not: `inspan finish
    <chg>`, which links, observes and records the tests once the code is written or edited; under AI decision mode
    with FINISH_AI_WORDS, so the bind decision goes on that first call. Its `chain` runs the tests and the --ran call
    after it only when it ends observed (exit 0). [] otherwise, or when the store cannot be read: the apply already
    stands."""
    from .finish import test_chain  # late: finish imports this module
    try:
        code = changes_code(project, change_set_id)
        ai = code and ai_decides(project)
    except HANDLED_ERRORS:
        return []
    if not code:
        return []
    option = project_option(project_arg)
    line = ChainedLine(shlex.join(["inspan", "finish", change_set_id, *(FINISH_AI_WORDS if ai else ())]) + option)
    line.chain = f"{line}{test_chain(project, change_set_id, project_arg)}"
    return [line]


def existing_approval_note(path, shown):
    """The note of `change` when the approval file it names is there already (a rerun, or a rejection)."""
    try:
        found = load_object(path)
    except (OSError, ValueError, CLIError):
        found = {}
    if found.get("status") == "rejected":
        return (f"{shown} already exists and records a person's rejection (the GUI's [Reject]) of request "
                f"{str(found.get('requestHash'))[:8]}: apply (with or without --approve), approve --out, change and the "
                "GUI refuse to apply or write over it, so no request under this name is applied until the person moves "
                "that record away; a host AI never moves it, and may change under a new Proposal name instead")
    return (f"{shown} already exists: apply --approve reuses it only when a human typed it for this requestHash (and "
            "asks 'yes <hash8>' again), and approve --out refuses it, so move an older one away first")


def already_applied_text(result):
    return (f"already applied: {result['changeSetId']} ({result['transactionId'] or '-'}, {result['appliedAt'] or '-'})"
            + (", reverted since by a rollback" if result["reverted"] else "") + "; nothing was written\n")


def important_said(items):
    """`KEY path: old -> new (changed|removed; "why")` of each importantChanges item (`nothing` when the path or the
    Node is gone), '; '-joined."""
    def change(item):
        after = json.dumps(item["newValue"], ensure_ascii=False) if "newValue" in item else "nothing"
        return f'{json.dumps(item.get("value"), ensure_ascii=False)} -> {after}'
    return "; ".join(dict.fromkeys(f'{item["key"]} {item["path"]}: {change(item)} ({item.get("change")}; '
                                   f'"{item["why"]}")'
                                   for item in items))


def important_text(items):
    """What `change` says when the person approves a change of values marked important (approvalRequirement
    importantChanges, not decidable by an AI): ask them in the conversation, then the lines that record their yes."""
    return (f"This changes a value marked important ({important_said(items)}): {ASK_PERSON}; write no code that "
            "assumes it until then. On their yes, with their name and their words:")


def change_output(args, result):
    return result if args.format == "json" else change_text(result)


def change_text(result):
    """The text form of a change_result: one line per step, then what to do next."""
    def count(number, word):
        return f"{number} {word}{'' if number == 1 else 's'}"

    validation = result["validation"]
    lines = [f"validate-proposal: {validation['status']} ({count(len(validation['errors']), 'error')}, "
             f"{count(len(validation['warnings']), 'warning')})"]
    lines += [f"  error: {item}" for item in validation["errors"]]
    lines += [f"  warning: {item}" for item in validation["warnings"]]
    files = result["files"]
    if result["changeSetId"] is not None:
        lines.append(f"compile: {result['changeSetId']}, {count(result['operationCount'], 'operation')}"
                     + (f" -> {shown_path(files['plan'])}" if "plan" in files else ""))
        lines += node_lines(result)
        lines += [f"  warning: {item}" for item in result["compileWarnings"] if item not in validation["warnings"]]
    requirement = result["approvalRequirement"]
    if requirement is not None:
        reasons = [*requirement.get("riskFlags", []), *requirement.get("balancedReviewReasons", [])]
        deferral = (requirement.get("deferral") or {}).get("status")
        lines.append(f"prepare: requestHash {result['requestHash'][:8]}, {count(result['impactCount'], 'impact candidate')}, "
                     f"approval {'required' if requirement['required'] else 'deferred' if deferral == 'deferred' else 'not required'} "
                     f"(mode {requirement['effectiveMode']}{'; ' + ', '.join(reasons) if reasons else ''})"
                     + (f" -> {shown_path(files['prepared'])}" if "prepared" in files else ""))
    applied = result["apply"]
    deferred = result.get("deferredReview")
    if applied is not None:
        lines.append(f"apply: {applied['status']} {applied['changeSetId']} ({applied['transactionId']})"
                     + (f" (review deferred: {'; '.join(deferred['reasons']) or '-'}; "
                        f"{deferred['open'] if deferred['open'] is not None else '?'}/"
                        f"{deferred['maxOpen'] if deferred['maxOpen'] is not None else '?'} open)" if deferred else ""))
        if applied.get("error"):
            lines.append(f"  error: {applied['error'].get('code')}: {applied['error'].get('message')}")
    observations = result.get("observations")
    if observations is not None:
        counts = observations["counts"]
        lines.append(f"observe: {observations['status']}" + (
            f" ({observations['reason']})" if "reason" in observations else "" if "error" in observations else
            f" ({counts['recorded']} recorded, {counts['current']} already current, {counts['skipped']} skipped, "
            f"{count(counts['error'], 'error')})"))
        for item in observations.get("items", []):
            if item["status"] in ("skipped", "error"):
                detail = item.get("reason") or (item.get("error") or {}).get("message")
                lines.append(f"  {item['status']}: {item['path']} ({detail})")
        if observations.get("error"):
            lines.append(f"  error: {observations['error']['code']}: {observations['error']['message']}")
    if result["status"] == "approval_required" and result.get("importantChanges") and not result.get('aiDecidable'):
        # Only the person's lines, never an AI's (important_change is never decidable).
        lines.append(f"Stopped before apply (exit {CHANGE_APPROVAL}). " + important_text(result["importantChanges"]))
        lines += [f"  {command}" for command in result["nextSteps"]]
        lines.append("Or the person approves it in their own terminal (or in inspan gui):")
        lines += [f"  {command}" for command in result["next"][:1]]
        from ..core.important_kept import person_line
        if result.get("importantKept"):
            lines.append(f"Recorded as kept, waiting for the person ({', '.join(result['importantKept'])}): inspan "
                         "important --unresolved lists it. If they say to keep it, with their name and words:")
            lines += [f"  {person_line(argv)}" for argv in dict.fromkeys(
                tuple(argv) for argv in result.get("importantKeepArgv") or ())]
        elif result.get("importantKeptError"):
            lines.append(f"Not recorded as kept ({result['importantKeptError'].get('code')}): record it with inspan "
                         "important keep KEY --path PATH --asked <the request> --reason <why kept>")
    elif result["status"] == "approval_required" and result.get("blockedOn") == ["ai_decision"]:
        rules = ", ".join((requirement.get("aiDecision") or {}).get("rules") or ()) or "-"
        lines.append(f"Stopped before apply (exit {CHANGE_APPROVAL}): AI decision mode: an AI may decide this request "
                     f"({rules}). Decide it from the evidence, then run:")
        lines.append(f"  {result['decideLine']}")
        lines.append("If the evidence does not settle it, hand the person:")
        lines += [f"  {command}" for command in result["next"][:1]]
    elif result["status"] == "approval_required":
        lines.append(f"Stopped before apply (exit {CHANGE_APPROVAL}): this request needs a person's approval. After "
                     f"reviewing {shown_path(files['prepared'])}, the approver runs in their own terminal (it asks "
                     "the name and 'yes <hash8>', then applies):")
        lines += [f"  {command}" for command in result["next"]]
        lines.append(f"Or step by step (with their own name for {APPROVER}; a host AI applies with that file):")
        lines += [f"  {command}" for command in result["nextSteps"]]
        if result.get("notDecidable"):
            lines.append(f"AI decision mode: not decidable by an AI ({', '.join(result['notDecidable'])}): the person "
                         "decides it")
    elif result["next"]:
        lines.append("Next: write the code of this change, then link it. A managed project (implementation.managed) "
                     "registers every code file and binds it to its Node: once the code and its tests are written, "
                     "this registers, binds and observes them and prints the test step (--bind PATH=KEY where it asks "
                     "which Node a file was written for; --file PATH for each file you wrote when the files of other "
                     f"work are on disk too; the --ran call reports the loop gate --fail-on {MANAGED_GATE}). Run it "
                     "with your tests and the --ran call after it in one shell line (a stop, exit 1 or 4, leaves the "
                     "tests unrun):")
        lines += [f"  {getattr(command, 'chain', None) or command}" for command in result["next"]]
    lines += [f"note: {note}" for note in result["notes"]]
    return "\n".join(lines) + "\n"
