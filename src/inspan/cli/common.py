"""What every CLI command module shares: input files, --out writes, stdout printing and the error envelope.

cli.py parses and dispatches; the cli_* command modules define and run their commands with these helpers.
"""

import contextlib
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile

from ..ai.agent_adapter import AgentError
from ..core.apply_engine import ApplyError
from ..core.artifact_observation import (AI_DECISION_WORDS, IMPACT_REVIEW_PLACEHOLDER, ArtifactObservationError,
                                         loop_mode)
from ..core.bulk_input import BulkInputError
from ..core.answers import AnswerError
from ..core.draft_settle import DraftSettleError
from ..core.query import NODE_KEY, BrokenRecordError, ModelQuery, NotFoundError, artifact_path, load_input
from ..core.file_fingerprint import FingerprintError
from ..code.git_integration import GitError
from ..core.history import HistoryError
from ..core.impact_review import ImpactReviewError
from ..intake.intake import IntakeError
from ..core.model_store import JsonDepthError, StoreBusyError, RecoveryRequiredError, StoreError
from ..core.proposal_compiler import CompileError
from ..code.test_runs import TestRunError, test_run_evidence


MAX_JSON_DEPTH = 64
# Commands whose result is a large data document: an existing --out is refused before the work starts, and
# with --out stdout carries only a summary (scalars, counts and git; the lists stay in the file).
LARGE_OUTPUTS = frozenset({('scan', 'inventory'), ('scan', 'index'), ('scan', 'outline'), ('bulk', 'scan'), ('bulk', 'index'), ('bulk', 'map'),
                           ('bulk', 'status')})
SUMMARY_KEEPS = frozenset({'counts', 'git'})  # objects kept in a large-output summary; other objects and lists are omitted
GLOB = re.compile(r'[*?]')


class CLIError(ValueError):
    """`details` (for example `nextArgv`) follow code and message in the error object."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self):
        return {"code": self.code, "message": str(self), **self.details}


class PendingApprovalError(CLIError):
    """CHANGESET_PENDING_APPROVAL: the ChangeSet was compiled and prepared but not applied; it waits for an approval.
    Carries the prepared request and the one line the person runs in their own terminal (`next`). `owner` is human,
    or ai when an AI decision may approve it (`decide`: decideArgv and applyArgv, AI decision mode); `next` stays the
    person's line then."""

    def __init__(self, change_set_id, prepared, command, after, decide=None, person=None):
        if person and not decide:
            # A change of a value marked important: asked in the conversation, recorded only on the person's yes.
            message = (f"{change_set_id} was compiled and prepared but is not applied: it changes a value marked "
                       f"important ({prepared}). Stop here: {person['ask']}: {person['line']}, then "
                       f"{shlex.join(person['applyArgv'])}, then {after}; or the person runs {command} in their own "
                       "terminal (or approves it in inspan gui)")
        elif decide:
            message = (f"{change_set_id} was compiled and prepared but is not applied: it waits for an approval "
                       f"({prepared}). AI decision mode: an AI decision may approve it. Decide it from the evidence: "
                       f"run {shlex.join(decide['decideArgv'])}, then {shlex.join(decide['applyArgv'])}, then {after}; "
                       f"if the evidence does not settle it, ask the person to run {command} in their own terminal")
        else:
            message = (f"{change_set_id} was compiled and prepared but is not applied: it waits for a person's "
                       f"approval ({prepared}). Stop here: ask the person to run {command} in their own terminal "
                       f"(or to approve it in inspan gui), then run {after}")
        super().__init__("CHANGESET_PENDING_APPROVAL", message)
        self.prepared, self.command, self.after, self.decide = prepared, command, after, decide or {}
        self.person = {"personArgv": person["argv"], "applyArgv": person["applyArgv"]} if person and not decide else {}

    def as_dict(self):
        return {**super().as_dict(), "prepared": self.prepared, "owner": "ai" if self.decide else "human",
                "next": [self.command], "then": self.after, **self.decide, **self.person}


class NotAppliedError(CLIError):
    """CHANGESET_NOT_APPLIED: the ChangeSet was compiled and prepared, its request needs no approval (or its review
    is deferred), and nobody applied it. The host AI applies it itself (`owner: ai`)."""

    def __init__(self, change_set_id, prepared, command, after):
        super().__init__("CHANGESET_NOT_APPLIED",
                         f"{change_set_id} was compiled and prepared but is not applied, and its request needs no "
                         f"approval ({prepared}): run {command}, then run {after}")
        self.prepared, self.command, self.after = prepared, command, after

    def as_dict(self):
        return {**super().as_dict(), "prepared": self.prepared, "owner": "ai", "next": [self.command],
                "then": self.after}


class OutputError(StoreError):
    """The Core result is complete; only writing the --out file failed."""

    def __init__(self, message, result):
        super().__init__(message)
        self.result = result


class StepError(Exception):
    """A later step failed after earlier ones left files (`change`: apply refused after the working files were
    written). main() prints the partial result on stdout and the step's error envelope on stderr, exit 2 (75 when retryable)."""

    def __init__(self, error, result):
        super().__init__(error["message"])
        self.error = error
        self.result = result


def json_depth(value):
    """Iterative nesting depth; deep input must fail as INVALID_INPUT, not as a traceback."""
    depth, stack = 0, [(value, 1)]
    while stack:
        item, level = stack.pop()
        depth = max(depth, level)
        if depth > MAX_JSON_DEPTH:
            return depth
        children = item.values() if isinstance(item, dict) else item if isinstance(item, list) else ()
        stack.extend((child, level + 1) for child in children)
    return depth


def load_object(path):
    try:
        value = load_input(path)
    except (RecursionError, JsonDepthError):
        raise ValueError(f"JSON nesting too deep (limit {MAX_JSON_DEPTH}): {path}") from None
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    if json_depth(value) > MAX_JSON_DEPTH:
        raise ValueError(f"JSON nesting too deep (limit {MAX_JSON_DEPTH}): {path}")
    return value


def encode_json(value):
    """--out JSON bytes: the text stdout prints (key insertion order, indent 2), so a file and stdout compare equal."""
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def emit_output(path, data, project, result, *, replace=False):
    """Write --out after the Core succeeded; a failure keeps the computed result reportable.

    `replace` (compile/prepare --replace) swaps an existing regular file atomically instead of refusing it.
    """
    try:
        if replace:
            replace_output_bytes(path, data, project)
        else:
            write_output_bytes(path, data, project)
    except (OSError, StoreError) as exc:
        raise OutputError(str(exc), result) from exc


def finish(args, project, result, status=0):
    """The end of a project command: write its --out (when it has one and gave it), then the result and exit code."""
    if getattr(args, "out", None) is not None:
        emit_output(args.out, encode_json(result), project, result, replace=getattr(args, "replace", False))
    return result, status


def replace_target(path, project):
    """The --out target for --replace: a new file, or an existing regular file (never a link, folder or managed path)."""
    target = path.expanduser().absolute()
    if os.path.islink(target) or (os.path.lexists(target) and not target.is_file()):
        raise StoreError(f"--replace only replaces a regular file: {target}")
    resolved = target.resolve()
    managed = {'.inspan', '.inspan.lock', '.git'}
    if (project is not None and (resolved == project or project in resolved.parents)) or any(
            part.casefold() in managed for part in (*target.parts, *resolved.parts)):
        raise StoreError("output must be outside canonical .inspan, its lock file, and .git")
    if not target.parent.is_dir():
        raise StoreError(f"output folder does not exist: {target.parent}")
    return target


def replace_output_bytes(path, data, project):
    """Write a sibling temporary file, then rename it over the target: readers see the old or the new plan, never half."""
    target = replace_target(path, project)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def design_folder(out, project):
    """Create <app>/design for an --out directly in it when it is missing (the folder the printed repair, compile and
    prepare commands name: validate.repair_files), as `change` does; any other missing output folder is refused."""
    design = project.parent / "design"
    if out.expanduser().absolute().parent.resolve() == design.resolve() and not os.path.lexists(design):
        with contextlib.suppress(FileExistsError):
            design.mkdir()


def check_plan_output(args, project):
    """compile/prepare --out: refuse a bad target before computing; an existing file needs --replace."""
    if args.out is None:
        if args.replace:
            raise CLIError("INVALID_INPUT", "--replace needs --out")
        return
    try:
        if project is not None:
            design_folder(args.out, project)
        if args.replace:
            replace_target(args.out, project)
        else:
            _check_targets((args.out,), project)
    except (OSError, StoreError) as exc:
        hint = "; pass --replace to overwrite it" if "already exists" in str(exc) else ""
        raise CLIError("OUTPUT_WRITE_FAILED", f"{exc}{hint}") from exc


def output_target(path, project):
    """The absolute --out target, refused when it exists or lies in a managed folder."""
    target = path.expanduser().absolute()
    # On Windows an exclusive open can follow a dangling symlink to a new file.
    # lexists includes broken links, unlike exists; reject before resolving/opening.
    if os.path.lexists(target):
        raise StoreError(f"output already exists: {target}")
    resolved = target.resolve()
    managed = {'.inspan', '.inspan.lock', '.git'}
    if (resolved == project or project in resolved.parents or
            any(part.casefold() in managed for part in (*target.parts, *resolved.parts))):
        raise StoreError("output must be outside canonical .inspan, its lock file, and .git")
    return target


def _check_targets(paths, project):
    targets = []
    for path in paths:
        if path is None:
            continue
        target = output_target(path, project)
        if target in targets:
            raise StoreError(f"two outputs name the same file: {target}")
        if not target.parent.is_dir():
            raise StoreError(f"output folder does not exist: {target.parent}")
        targets.append(target)


def check_outputs(paths, project, result):
    """Refuse every target before writing the first, so a refused file never leaves its siblings behind."""
    try:
        _check_targets(paths, project)
    except (OSError, StoreError) as exc:
        raise OutputError(str(exc), result) from exc


def precheck_outputs(paths, project=None):
    """Refuse an existing or misplaced output before a long computation; nothing is computed, so nothing is lost."""
    try:
        _check_targets(paths, project)
    except (OSError, StoreError) as exc:
        raise CLIError("OUTPUT_WRITE_FAILED", str(exc)) from exc


def written_summary(result, data, path, omit=None):
    """What stdout shows for a LARGE_OUTPUTS document written to --out: no lists, so the file holds the data once.

    `omit` names the keys to leave out instead of every list and object (bulk status keeps its progress view).
    Non-empty `warnings` stay (a --role rule that matched nothing must show without opening the file).
    """
    summary = {key: value for key, value in result.items()
               if (key not in omit if omit is not None else
                   not isinstance(value, (list, dict)) or key in SUMMARY_KEEPS or (key == 'warnings' and value))}
    summary.update(contentOmitted=True, omittedKeys=[key for key in result if key not in summary],
                   contentBytes=len(data), outputPath=str(path.expanduser().absolute()))
    return summary


def write_output_bytes(path, data, project):
    """Exclusive create, never overwrite a plan, source file, model, or lock."""
    target = output_target(path, project)
    # Require an existing output parent. Do not silently scaffold application paths.
    try:
        stream = target.open("xb")
    except FileExistsError:
        # Created by another process since the check above: the same words as that check, not a raw errno.
        raise FileExistsError(f"output already exists: {target}") from None
    with stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def shown_path(path):
    """A path for a printed command: relative to the current folder when it lies below it, absolute otherwise."""
    path = Path(path).absolute()
    try:
        return str(path.relative_to(Path.cwd().absolute()))
    except ValueError:
        return str(path)


def in_loop_mode(project):
    """Whether the project is in loop mode (config approval.deferReview) or under the AI decider: a caller's
    --reason then acknowledges nothing (loop_reason_refused)."""
    return loop_mode(ModelQuery(project).config)


def ai_decides(project):
    """Whether Core counts the AI decider (ai_decisions.effective_decider `ai`, read under the read gate)."""
    from ..core.ai_decisions import project_decider
    return project_decider(project) == 'ai'


def _caller_reason(args):
    return getattr(args, 'observe_reason', None) if hasattr(args, 'observe_reason') else getattr(args, 'reason', None)


def _ai_argv(args, reason):
    """The argv of the same artifact-observation record, finish or fix first call as an AI decision: the files and
    flags given, then --ai ai:<name> --reason REASON --evidence <commit> '<what it showed>'."""
    command = getattr(args, 'command', None)
    if command == 'artifact-observation':
        head = ['artifact-observation', 'record', *(getattr(args, 'artifact_ids', None) or ()),
                *[w for path in getattr(args, 'paths', None) or () for w in ('--path', path)],
                *[w for state in getattr(args, 'states', None) or () for w in ('--state', state)]]
    elif command == 'render':
        head = ['render', *[w for path in getattr(args, 'doc', None) or () for w in ('--doc', path)],
                *(['--docs'] if getattr(args, 'docs', False) else [])]
    elif command == 'finish':
        head = ['finish', args.change_set_id, *[w for path in args.files or () for w in ('--file', path)],
                *[w for bind in args.bind or () for w in ('--bind', bind)],
                *[w for flag, ops in (('--confirm-edge', args.confirm_edge), ('--reject-edge', args.reject_edge))
                  for op in ops or () for w in (flag, *op)]]
    else:
        head = [command or 'fix', *(['--why', args.why] if getattr(args, 'why', None) else []),
                *[w for path in getattr(args, 'files', None) or () for w in ('--file', path)],
                *[w for bind in getattr(args, 'bind', None) or () for w in ('--bind', bind)]]
    words = list(AI_DECISION_WORDS)
    words[words.index('--reason') + 1] = reason
    project = getattr(args, 'project', None)
    return ['inspan', *head, *words, *(['--project', str(project)] if project is not None else [])]


def ai_acknowledgement(project, args):
    """The `aiDecision` ({decidedBy, reason, evidence}) of `--ai NAME --reason R --evidence REF DESC`
    (artifact-observation record, the first call of finish and fix), or None without --ai. --ai needs --reason and
    at least one --evidence, and --evidence needs --ai (INVALID_INPUT naming the argv). A bare name is taken as
    ai:<name> (normalize_actor). Core takes it only while it counts the AI decider (AI_DECIDES_OFF otherwise)."""
    from ..core.ai_decisions import decision_text, evidence_items, normalize_actor
    name, evidence, reason = getattr(args, 'ai', None), getattr(args, 'evidence', None), _caller_reason(args)
    if name is None:
        if evidence:
            raise CLIError("INVALID_INPUT", "--evidence goes with --ai and --reason (an AI decision); nothing was "
                                            "recorded")
        return None
    if reason is None or not evidence:
        argv = _ai_argv(args, reason if reason is not None else AI_DECISION_WORDS[3])
        raise CLIError("INVALID_INPUT", "--ai records an AI decision: give --reason (what you compared) and "
                                        "--evidence REF DESC (what it showed) with it: " + shlex.join(argv)
                       + "; nothing was recorded", nextArgv=[argv])
    try:
        decided = {'decidedBy': normalize_actor(name), 'reason': decision_text(reason, '--reason (what you compared)'),
                   'evidence': evidence_items(evidence)}
    except ValueError as exc:
        raise CLIError("INVALID_INPUT", f"{exc}; nothing was recorded") from exc
    if not ai_decides(project):
        # Checked again by Core under its write gate; here before finish or fix writes anything (a bind Proposal).
        raise CLIError("AI_DECIDES_OFF", "--ai records an AI decision only under AI decision mode (a person turns it "
                                         "on with inspan config ai-decides on); nothing was recorded")
    return decided


def add_ai_decision(sub):
    """--ai NAME and --evidence REF DESC: with --reason, an AI decision (designChange.aiDecision) under AI decision
    mode (artifact-observation record, the first call of finish and fix)."""
    sub.add_argument("--ai", metavar="NAME",
                     help="with --reason and --evidence, under AI decision mode: record the acknowledgement as this "
                          "AI's decision (ai:<name>; a bare name is taken as ai:<name>); AI_DECIDES_OFF otherwise")
    sub.add_argument("--evidence", nargs=2, action="append", metavar=("REFERENCE", "DESCRIPTION"),
                     help="with --ai: what you compared (a commit, a file) and what it showed; repeatable, at least one")


def loop_reason_refused(project, args):
    """Refuse a caller --reason that would acknowledge nothing. Under the AI decider (ai_decides) a --reason is an
    AI decision's: with --ai it is taken (Core checks the decider); without, INVALID_INPUT names the argv with --ai
    and --evidence (for change: the --ai-decide reason; the --observe of apply|change takes --test-run). In loop mode
    without the AI decider (config approval.deferReview, or a decider Core does not count) LOOP_REASON_REFUSED:
    artifact-observation record, apply|change --observe, finish and fix take --impact-review IR or --test-run TR."""
    reason = _caller_reason(args)
    if reason is None or getattr(args, 'ai', None) is not None:
        return
    command = getattr(args, 'command', None) or 'this command'
    if ai_decides(project):
        if command == 'change':
            raise CLIError('INVALID_INPUT', 'under AI decision mode change --reason is the reason of --ai-decide '
                                            'ai:<name> (with --evidence REF DESC); the observations of --observe take '
                                            '--test-run TR or nothing; nothing was recorded')
        if command == 'apply':
            raise CLIError('INVALID_INPUT', 'under AI decision mode apply --observe takes --test-run TR or nothing, '
                                            'never --reason: record a file a commit made outside the session changed, '
                                            'or one whose design alone changed, with inspan artifact-observation record '
                                            "AID --ai ai:<name> --reason '<what you compared>' --evidence <commit> "
                                            "'<what it showed>'; nothing was recorded")
        argv = _ai_argv(args, reason)
        raise CLIError('INVALID_INPUT', 'under AI decision mode a reason is an AI decision: add --ai ai:<name> and '
                                        f'--evidence REF DESC: {shlex.join(argv)}; nothing was recorded',
                       nextArgv=[argv])
    if not in_loop_mode(project):
        return
    takes = ('--impact-review IR or --test-run TR' if command == 'artifact-observation' else
             '--test-run TR (or record each file with inspan artifact-observation record AID --impact-review IR)')
    if command == 'artifact-observation':
        command = 'artifact-observation record'
    elif command in ('apply', 'change'):
        command += ' --observe'
    raise CLIError('LOOP_REASON_REFUSED',
                   f'{command} --reason is refused in loop mode (config approval.deferReview, or a decider Core does '
                   f'not count): a stated reason acknowledges nothing there. Give {takes}; nothing was recorded')


def test_run_arg(args):
    """The `test_run` resolver Core's observation paths take for --test-run TR (code/test_runs.test_run_evidence,
    read under their write gate), or None."""
    run_id = getattr(args, 'test_run', None)
    if run_id is None:
        return None
    return lambda root, query: test_run_evidence(root, query, run_id)


def reason_words(project):
    """The acknowledgement a `next` line names: --reason '<what you inspected>', --impact-review <IR> in loop mode
    (in_loop_mode), or under the AI decider (ai_decides) an AI decision: --ai ai:<name> --reason '<what you
    compared>' --evidence <commit> '<what it showed>' (AI_DECISION_WORDS)."""
    from ..core.artifact_observation import REASON_PLACEHOLDER
    if ai_decides(project):
        return AI_DECISION_WORDS
    return ('--impact-review', IMPACT_REVIEW_PLACEHOLDER) if in_loop_mode(project) else ('--reason', REASON_PLACEHOLDER)


def node_ref(project, value, query=None):
    """A Node key (FEAT-001) stands for its Node ID in read commands; an ID or anything else passes through.

    A key that is also a former key (keyAliases) of another Node is named on stderr (key_alias_warning).
    """
    if value is None or not NODE_KEY.fullmatch(value):
        return value
    query = query or ModelQuery(project)
    key_alias_warning(query, value)
    return query.node_id(value)


def key_alias_warning(query, value):
    """Print the KEY_ALIAS_SHARED warning to stderr when a key read resolves to its holder but other Nodes list it as a
    former key (keyAliases); stdout stays the command's own JSON."""
    warning = query.former_key_warning(value)
    if warning is not None:
        print_json({'warning': warning}, sys.stderr)


def conflict_notice(query, node_ids):
    """Print the OPEN_CONFLICTS notice (conflict_record.notice) to stderr when an open conflict record names one of
    `node_ids`; stdout stays the command's own JSON."""
    from ..core.conflict_record import notice
    found = notice(query.nodes, [node_id for node_id in node_ids if node_id in query.nodes])
    if found is not None:
        print_json({'notice': found}, sys.stderr)


def path_filter(project, value):
    """A predicate over registered paths for --path: a file, a folder (see artifact_path) or a relative glob.

    A value with * or ? is a glob over the whole relative path, as bulk and artifact-observation --path take it
    (`src/**`, `**/*.py`); a leading ./ is dropped. None keeps every path.
    """
    if value is None:
        return None
    if not GLOB.search(value):
        try:
            path = artifact_path(project.parent, value)
        except FingerprintError:
            if Path(value).is_absolute():
                raise  # "outside the application root" already says what is wrong
            # Same wording as a bad glob, so a relative path with . or .. segments says what --path accepts.
            raise CLIError('INVALID_FILE_PATH', f'--path takes a registered file, a folder or a relative glob such as '
                                                f"src/** or **/*.py (no leading /, no . or .. segments): {value}") from None
        folder = path + '/'
        return lambda item: not path or item == path or item.startswith(folder)
    from ..core.bulk_input import glob_regex
    text = value
    while text.startswith('./'):
        text = text[2:]
    try:
        pattern = glob_regex(text)
    except BulkInputError:
        raise CLIError('INVALID_FILE_PATH', f'--path takes a registered file, a folder or a relative glob such as '
                                            f"src/** or **/*.py (no leading /, no . or .. segments): {value}") from None
    return lambda item: bool(pattern.match(item))


def print_json(value, stream, *, indent=None):
    """CLI JSON is UTF-8 even when redirected under a non-UTF-8 locale.

    Do not reconfigure the host's streams when main() is embedded. Text-only
    streams (for example StringIO) still receive the original Unicode text.
    """
    output = json.dumps(value, ensure_ascii=False, indent=indent) + '\n'
    if hasattr(stream, 'buffer'):
        stream.flush()
        # Git can report valid POSIX filenames with undecodable bytes. Preserve
        # their surrogate-escaped characters as JSON escapes, without losing
        # bytes or making an otherwise successful status command fail.
        stream.buffer.write(output.encode('utf-8', errors='backslashreplace'))
        stream.buffer.flush()
    else:
        stream.write(output)


def print_text(text, stream):
    """Raw UTF-8 text (for example Markdown) with the same stream handling as JSON."""
    if hasattr(stream, 'buffer'):
        stream.flush()
        stream.buffer.write(text.encode('utf-8', errors='backslashreplace'))
        stream.buffer.flush()
    else:
        stream.write(text)


class StdoutClosed(Exception):
    """The reader of stdout went away (for example `| head`); not a store error."""


def emit(result):
    try:
        if isinstance(result, str):
            print_text(result, sys.stdout)
        else:
            print_json(result, sys.stdout, indent=2)
    except BrokenPipeError:
        raise StdoutClosed() from None


STRUCTURED_ERRORS = (ApplyError, HistoryError, ImpactReviewError, ArtifactObservationError, FingerprintError,
                     GitError, IntakeError, BulkInputError, AgentError, CLIError, TestRunError, BrokenRecordError,
                     AnswerError, DraftSettleError)
# Input and store errors only. Any other KeyError/TypeError is a Core bug: INTERNAL_ERROR (exit 3), never INVALID_INPUT.
HANDLED_ERRORS = (ValueError, OSError, NotFoundError, *STRUCTURED_ERRORS)


# The one next step a driver (an orchestrator or a loop) takes for an error code, and whether the same call may simply
# be retried: a fixed vocabulary, so a driver branches on `action` instead of parsing the message. Every error object
# the CLI prints (stderr) and the GUI answers carries both keys; a code not listed here is (inspect, false).
ERROR_ACTION_NAMES = ('retry', 'recover', 'recompile', 'prepare_again', 'fix_input', 'ask_person', 'inspect', 'none')
ERROR_ACTIONS = {
    **dict.fromkeys(('INFERRED_UNMARKED', 'ESTIMATE_NOT_DRAFT', 'INFERRED_OPEN_REMOVED', 'EVIDENCE_UNVERIFIABLE',
                     'QUESTION_NOT_KEPT', 'OPEN_CONFLICT_REMOVED', 'ANSWER_INVALID', 'ANSWER_PLACEHOLDER',
                     'ANSWER_VIA_RELINK', 'ANSWER_NODE_NOT_IN_BATCH', 'ANSWER_OPERATION_CONFLICT', 'EVIDENCE_NOT_FOUND',
                     'QUESTION_DROPPED_UNANSWERED', 'LEDGER_DECISION_UNCARRIED', 'SKELETON_INVALID',
                     'SKELETON_UNCOVERED', 'SKELETON_UNCHECKED', 'SKELETON_UNSTATED', 'SLOT_UNKNOWN',
                     'SLOT_LAYER_MISMATCH', 'SLOT_FILLED', 'SKELETON_NODE_EDITED', 'SCAN_REFS_UNCHECKED',
                     'SCAN_REF_STALE', 'SETTLE_INVALID', 'SETTLE_MIXED', 'SETTLE_DUPLICATE_NODE',
                     'HOLD_MALFORMED', 'HOLD_TOO_LONG', 'HOLD_ON_CREATE', 'HOLD_ON_SETTLED', 'HOLD_ON_ESTIMATE',
                     'LEDGER_REQUIRED', 'AUDIT_NOT_SAMPLED'), ('fix_input', False)),
    **dict.fromkeys(('ANSWER_HUMAN_ONLY', 'MIGRATION_OFF', 'AUDIT_NOT_STARTED', 'NON_INTERACTIVE_REVIEW'),
                   ('ask_person', False)),
    'AUDIT_SAMPLE_MOVED': ('retry', True),
    'STORE_BUSY': ('retry', True),
    'RECOVERY_REQUIRED': ('recover', False), 'RECOVERY_CONFLICT': ('recover', False),
    'STALE_REVISION': ('recompile', False), 'KEY_CONFLICT': ('recompile', False),
    'PRECONDITION_CONFLICT': ('prepare_again', False), 'APPROVAL_CONFLICT': ('prepare_again', False),
    'NON_INTERACTIVE_APPROVAL': ('ask_person', False), 'APPROVAL_REQUIRED': ('ask_person', False),
    'INVALID_INPUT': ('fix_input', False), 'COMPILE_ERROR': ('fix_input', False),
    'PROPOSAL_ID_REUSED': ('fix_input', False),
    'LOOP_REASON_REFUSED': ('fix_input', False), 'TEST_RUN_NOT_EVIDENCE': ('fix_input', False),
    'COMMITTED_OUTSIDE': ('fix_input', False),
    'BASELINE_UNREADABLE': ('fix_input', False),
    'GENERATED_DOC': ('fix_input', False), 'GENERATED_DOC_EDITED': ('fix_input', False),
    'GENERATED_DOC_INVALID': ('fix_input', False),
    'GENERATED_DOC_CHANGED': ('retry', True),
    'AI_DECIDES_OFF': ('ask_person', False), 'AI_NOT_DECIDABLE': ('ask_person', False),
    'AI_DECISION_MISMATCH': ('fix_input', False), 'AI_DECISION_UNRECORDED': ('fix_input', False),
    'UNKNOWN_DECISION': ('fix_input', False), 'UNKNOWN_CURSOR': ('fix_input', False),
    'ALREADY_APPLIED': ('none', False),
    'STORE_ERROR': ('inspect', False), 'INTERNAL_ERROR': ('inspect', False),
}


def error_action(code):
    """(action, retryable) of an error code (ERROR_ACTIONS); every other INVALID_* code is fix_input."""
    if code in ERROR_ACTIONS:
        return ERROR_ACTIONS[code]
    if isinstance(code, str) and code.startswith('INVALID_'):
        return ('fix_input', False)
    return ('inspect', False)


def with_action(error):
    """`error` ({code, message, ...}) with `action` and `retryable` right after code and message."""
    action, retryable = error_action(error.get('code'))
    head = {key: error[key] for key in ('code', 'message') if key in error}
    return {**head, 'action': action, 'retryable': retryable,
            **{key: value for key, value in error.items() if key not in head and key not in ('action', 'retryable')}}


def recovery_ids(exc):
    """{txIds, erasureIds, nextArgv} of a RECOVERY_REQUIRED or RECOVERY_CONFLICT error that names its journals, else {}.

    Erasures come first in nextArgv: an interrupted erasure resumes before any other recovery (`inspan recover`
    takes both tx_ and er_ IDs)."""
    transactions = list(getattr(exc, 'transaction_ids', None) or ())
    erasures = list(getattr(exc, 'erasure_ids', None) or ())
    if not transactions and not erasures:
        return {}
    return {'txIds': transactions, 'erasureIds': erasures,
            'nextArgv': [['inspan', 'recover', item] for item in (*erasures, *transactions)]}


def error_envelope(exc):
    """The error object the CLI prints for a handled exception; the GUI maps the same codes to HTTP.

    Every branch carries `action` and `retryable` (ERROR_ACTIONS); a recovery error names its journals."""
    if isinstance(exc, (*STRUCTURED_ERRORS, CompileError)):
        error = exc.as_dict()  # CompileError: COMPILE_ERROR, STALE_REVISION with staleRevisions, ALREADY_APPLIED, ...
    else:
        code = (
            "STORE_BUSY" if isinstance(exc, StoreBusyError) else
            "RECOVERY_REQUIRED" if isinstance(exc, RecoveryRequiredError) else
            "STORE_ERROR" if isinstance(exc, (StoreError, OSError)) else
            "INVALID_INPUT"
        )
        # str(KeyError('x')) is "'x'"; report the message itself.
        message = exc.args[0] if isinstance(exc, KeyError) and exc.args and isinstance(exc.args[0], str) else str(exc)
        error = {"code": code, "message": message}
    if error.get('code') in ('RECOVERY_REQUIRED', 'RECOVERY_CONFLICT'):
        error.update(recovery_ids(exc))
    return with_action(error)
