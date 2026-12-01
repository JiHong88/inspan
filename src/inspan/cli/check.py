"""Checks of the model and of the code against it: `validate`, `repair`, `validate-proposal`, `quality`, `drift`,
`implementation-check` and `open-items`. Each reports; `repair` only prepares a request or drafts a Proposal."""

import os
from pathlib import Path
import re
import shlex

from ..core.apply_engine import describe_stale
from .common import (CLIError, OutputError, design_folder, emit_output, encode_json, finish, load_object, node_ref,
                         precheck_outputs, shown_path)
from ..core.query import ModelQuery
from ..report.design_quality import inspect_quality
from ..code.drift import drift_cli_view, drift_report
from ..core.history import HistoryError
from .apply import pending_approval
from ..code.drift import project_option
from ..code.implementation_check import binding_next, implementation_check, is_managed, registration_draft, unknown_change
from ..core.model_repair import check_repairs, outside_edits
from ..core.model_store import project_access, read_snapshot, transaction_index
from ..report.open_items import (FAIL_ON as OPEN_ITEMS_FAIL_ON, OWNERS as OPEN_ITEMS_OWNERS, SUMMARY_ITEMS,
                                 fail_on_categories, named_aliases, named_categories, fold_report, gate as open_items_gate, open_items, open_items_text,
                                 summary_report, summary_text)
from ..intake.ledger_sources import ledger_questions
from ..core.project import MANAGED_GATE, find_project
from ..core.repair_proposal import draft_next, draft_repair_proposal
from ..core.repair_restore import prepare_restore
from ..code.unit_scan import add_unit_warnings
from ..core.validate import validate_project
from ..core.validate_proposal import check_proposal

UNMAPPED = re.compile(r'(n_[A-Za-z0-9_-]+): content schema unavailable; semantic content unverified')
# core.validate's line for each suggested Edge (kept as it is: prepare and apply repeat it for the Edges they write).
SUGGESTED = re.compile(r'(e_[A-Za-z0-9_-]+): suggested edge is not auto-propagation ground')
# What `implementation-check --suggest-out` and `drift --suggest-out` add when the file is there already, before
# the check or (another session wrote the same name meanwhile) at the write (`new_draft`). The file may be the
# draft another session is reviewing.
DRAFT_EXISTS = ("; --suggest-out writes a new file and never overwrites a draft: name another file (the one that is "
                "there may be another session's draft: never delete or submit a draft you did not write), or delete "
                "this one when it is your own old draft that was submitted or is no longer needed")


def add_validate(commands, project):
    sub = commands.add_parser("validate", parents=[project], help="check structural consistency")
    sub.add_argument("--fail-on", choices=("error", "warning"), default="error",
                     help="exit 1 on errors (error, the default) or on errors and warnings (warning); for CI")


def add_repair(commands, project):
    sub = commands.add_parser("repair", parents=[project],
                              help="list broken Node/Edge/View/Artifact/trash files (--check), prepare restoring them "
                                   "from the journal (or merging the Artifacts that register one file), or draft a "
                                   "Proposal rewriting them (--draft-out); does not apply")
    sub.add_argument("targets", nargs="*", metavar="TARGET",
                     help="records to restore: a model path, a record id or file name, or a Node key")
    sub.add_argument("--check", action="store_true", help="report every broken record and its routes; read-only")
    sub.add_argument("--all", action="store_true", help="restore every broken record in one ChangeSet")
    sub.add_argument("--reason", help="ChangeSet reason, or the draft's summary (default: names the paths)")
    sub.add_argument("--out", type=Path, help="new prepared request outside .inspan")
    sub.add_argument("--draft-out", type=Path, metavar="FILE",
                     help="write a replace_* Proposal for the targets instead: journal values where they exist, "
                          "the broken file's valid fields otherwise; an Artifact or trash entry gets restore_journal_*, "
                          "a later-created Node sharing its journaled key gets rekey_node; compile it like any Proposal")
    sub.add_argument("--from", dest="basis", metavar="TX",
                     help="with --draft-out and one target that has no single last journaled write: fill it from this "
                          "candidate write and keep its key and timestamps")
    sub.add_argument("--discard", action="append", default=[], metavar="PATH",
                     help="also remove this duplicate-id copy, or this Artifact whose file an earlier Artifact "
                          "registers too (that one takes its bindings and units) (repeatable; --check lists which can "
                          "go and prints the command); --all never removes one. With --draft-out: a discard_* operation "
                          "(duplicate-id copies only)")


def add_validate_proposal(commands, project):
    sub = commands.add_parser("validate-proposal", parents=[project], help="check a Modeling Proposal against its contract, the current model and content rules; does not compile")
    sub.add_argument("proposal", type=Path)
    sub.add_argument("--inventory", type=Path, help="scan inventory the Proposal cites; checks scan:<id> references and that source_explicit operations cite one")
    sub.add_argument("--index", type=Path, help="a section index (bulk index, or with --inventory the scan index made from it): warns when Node text repeats a cited section (sec_...) verbatim; with --inventory a brief section ID then also counts as a citation of its file")


def add_quality(commands, project):
    sub = commands.add_parser("quality", parents=[project], help="inspect advisory design quality signals without modifying the model")
    sub.add_argument("--node", help="show one Node and its incident relationship findings")


def add_drift(commands, project):
    sub = commands.add_parser("drift", parents=[project],
                              help="report registered code that may have drifted from the design; read-only")
    sub.add_argument("--since", help="also report registered files changed since this commit without a Git-linked ChangeSet")
    sub.add_argument("--root", dest="roots", action="append",
                     help="application folder to scan for unregistered files (recursive); default: folders of registered "
                          "files, or implementation.managed.roots in a managed project")
    sub.add_argument("--suggest-out", type=Path,
                     help="new file for a draft Proposal registering unregistered files and declaring undeclared unit candidates")
    sub.add_argument("--fail-on", choices=("warning",), help="exit 1 when the report has warnings (for CI)")
    sub.add_argument("--details", action="store_true",
                     help="list every unobserved file, every file's unit check and the full draft Proposal")


def add_implementation_check(commands, project):
    sub = commands.add_parser("implementation-check", parents=[project],
                              help="compare a committed ChangeSet with changed files; the implementation handoff condition")
    sub.add_argument("change_set_id")
    sub.add_argument("--base", help="Git commit before the implementation (default HEAD: uncommitted changes only; "
                                    "before the first commit, every staged and untracked file Git does not ignore)")
    sub.add_argument("--changed-file", dest="changed_files", action="append",
                     help="application-relative changed file, instead of reading Git")
    sub.add_argument("--suggest-out", type=Path,
                     help="new file for a draft Proposal (basis authored) that registers the unregistered code files "
                          "and binds them to this ChangeSet's Nodes: a confirmed binding only where one Node can be "
                          "meant and, in a managed project without --file, no other work can be meant (no Node outside "
                          "the ChangeSet owes code, no newer ChangeSet changed an implementation-layer Node); "
                          "<app>/design/ is created when missing; sessions working in parallel each name their own "
                          "file; submit it with inspan change FILE --observe --wait 30")
    sub.add_argument("--file", dest="files", action="append", metavar="PATH",
                     help="with --suggest-out, repeatable: a code file written for this ChangeSet (relative to the "
                          "application or to the current folder). The draft then registers and binds only the files "
                          "named, so the files of other work on disk stay out of it")
    sub.add_argument("--format", choices=("json",), help="accepted: the output is JSON (its only form)")


def add_open_items(commands, project):
    sub = commands.add_parser("open-items", parents=[project],
                              help="list what the project still owes after its changes (impact reviews, file observations, "
                                   "implementation checks, the code coverage of a managed project, open conflicts between "
                                   "sources, suggested Edges), each "
                                   "with its next command; read-only")
    sub.add_argument("--format", choices=("text", "json"), default="text", help="output (default: %(default)s)")
    sub.add_argument("--fail-on", action="append", metavar="CATEGORY[,...]",
                     help="exit 1 when a named category has an item; one not checked makes the gate a draft, not a failure "
                          f"({'|'.join(OPEN_ITEMS_FAIL_ON)}; loop = {MANAGED_GATE}, the gate finish and fix check; "
                          "merge = loop plus questions, conflicts, deferred and rules, the CI gate)")
    sub.add_argument("--baseline", type=Path, metavar="FILE",
                     help="with --fail-on: an earlier open-items --format json output; a category then fails only on "
                          "items whose itemKey is not in its itemKeys (the gate adds baseline {digest, known, new})")
    sub.add_argument("--base", help="implementation check: Git commit before the implementation "
                                    "(default HEAD: uncommitted changes only; before the first commit, every "
                                    "staged and untracked file Git does not ignore)")
    sub.add_argument("--changed-file", dest="changed_files", action="append",
                     help="implementation check: application-relative changed file, instead of reading Git")
    sub.add_argument("--since", metavar="CHANGESET",
                     help="implementation check: every completed ChangeSet applied after this committed one "
                          "(default: those after the newest implementation-layer change whose check has no error "
                          "but those of the changed files themselves)")
    sub.add_argument("--details", action="store_true",
                     help="list every item: without it a category of questions, registered files or suggested Edges "
                          "with more than 10 items shows 5 and how the rest count, with the command that lists them")
    sub.add_argument("--summary", action="store_true",
                     help="compact: the count of each category with items, the owners, the loop and merge gate status "
                          f"and the first {SUMMARY_ITEMS} items one line each (no itemKeys: a --baseline file is the "
                          "full --format json output)")
    sub.add_argument("--category", action="append", metavar="CATEGORY[,...]",
                     help="print only these categories (the counts, the gate and the digest stay the whole report's)")
    sub.add_argument("--owner", choices=OPEN_ITEMS_OWNERS,
                     help="print only the items of this owner; with --fail-on the gate counts only theirs")
    sub.add_argument("--ledger", type=Path, action="append",
                     help="bulk-input ledger whose questions are listed, or a folder (its newest ledgers and those of "
                          "the folders directly in it); repeat it to merge several ledgers' questions into one list "
                          "(default: the newest one found in <app>/design/ and below, <app>/ or the current folder, "
                          "as inspan gui finds it)")
    sub.add_argument("--index", type=Path,
                     help="with --ledger: the section index it was made for, taken for every ledger (default: the one "
                          "whose hash it names, in its folder, the folders beside it or the folders a ledger is "
                          "looked for in)")
    sub.add_argument("--no-ledger", action="store_true",
                     help="do not look for a ledger: the questions category is off (for a CI gate that must not depend "
                          "on the folder it runs in)")


def read_baseline(path):
    """{digest, itemKeys} of an earlier `open-items --format json` output (`--baseline`). A file that cannot be read
    or decoded, or holds no itemKeys list of strings, is BASELINE_UNREADABLE: a digest alone cannot name the items, so
    the baseline is the report itself."""
    try:
        data = load_object(path)
    except (OSError, ValueError) as exc:
        raise CLIError("BASELINE_UNREADABLE", f"--baseline {path} cannot be read as an open-items JSON output: {exc}") \
            from None
    keys = data.get('itemKeys')
    if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
        raise CLIError("BASELINE_UNREADABLE", f"--baseline {path} has no itemKeys list: pass the output of "
                                              "inspan open-items --format json")
    found = data.get('digest')
    return {'digest': found if isinstance(found, str) else None, 'itemKeys': keys}


def draft_files(project, values):
    """`implementation-check --file` values as application-relative paths, in the order given. A value names a
    file from the application folder (as `--changed-file` does) or, when no file is there, from the current
    folder; an absolute path inside the application is taken too. A path outside the application is refused
    here; a file that does not exist stays as it was typed, and the draft refuses it by that name."""
    app = project.parent.resolve()
    found = []
    for value in values:
        typed = Path(value).expanduser()
        places = [typed] if typed.is_absolute() else [app / typed, Path.cwd() / typed]
        place = next((path for path in places if os.path.lexists(path)), places[0])
        try:  # the folder is resolved, the name is not: a symlink is named, not followed
            found.append((place.parent.resolve() / place.name).relative_to(app).as_posix())
        except ValueError:
            raise CLIError("INVALID_FILE_PATH", f"--file names a file outside the application {app}: {value}") from None
    return found


def draft_place(project, out):
    """The file of a binding draft as its proposalId mixes it in (`implementation_check.binding_draft`): the path
    from the application folder (`design/bind-….proposal.json`) whatever folder the command ran in, so two files
    of one name in two folders are two Proposals; the absolute path of a file outside the application."""
    target = out.expanduser().absolute()
    place = target.parent.resolve() / target.name
    try:
        return place.relative_to(project.parent.resolve()).as_posix()
    except ValueError:
        return place.as_posix()


def new_draft(write, *args):
    """Run a check or write of a `--suggest-out` file (`precheck_outputs`, `emit_output`): a file that is there
    already is refused with what to do about it (DRAFT_EXISTS), under the error it was refused with."""
    try:
        return write(*args)
    except (CLIError, OutputError) as exc:
        if "already exists" not in str(exc):
            raise
        if isinstance(exc, OutputError):
            raise OutputError(f"{exc}{DRAFT_EXISTS}", exc.result) from exc
        raise CLIError(exc.code, f"{exc}{DRAFT_EXISTS}") from exc


PARSERS = {'validate': add_validate, 'repair': add_repair, 'validate-proposal': add_validate_proposal,
           'quality': add_quality, 'drift': add_drift, 'implementation-check': add_implementation_check,
           'open-items': add_open_items}


def summarize_suggested(warnings):
    """`validate` lists 'suggested edge is not auto-propagation ground' once per suggested Edge: a suggested Edge is
    open work (open-items `edges`), not a structural fault. (warnings without those lines, the info line or None,
    the Edge IDs)."""
    found = [match.group(1) for match in map(SUGGESTED.fullmatch, warnings) if match]
    if not found:
        return warnings, None, []
    line = (f"{len(found)} suggested Edge{'s are' if len(found) != 1 else ' is'} not auto-propagation ground; confirm "
            "or reject them: inspan open-items --category edges (or the GUI Review tab)")
    return [w for w in warnings if not SUGGESTED.fullmatch(w)], line, found


def summarize_unmapped(warnings, project):
    """`validate` lists 'content schema unavailable' once per Node; fold them into one line and a list by type."""
    found = [match.group(1) for match in map(UNMAPPED.fullmatch, warnings) if match]
    if len(found) < 2:
        return warnings, None
    nodes = ModelQuery(project).nodes
    groups = {}
    for node_id in found:
        node = nodes.get(node_id) or {}
        groups.setdefault((node.get('layer'), node.get('type')), []).append(node_id)
    listed = [{'layer': layer, 'type': kind, 'nodeIds': ids} for (layer, kind), ids in sorted(groups.items(), key=str)]
    kinds = ', '.join(f"{item['layer']}/{item['type']} ({len(item['nodeIds'])})" for item in listed)
    line = (f'{len(found)} Nodes have no content schema; semantic content unverified: {kinds}. Bind a schema per '
            '(layer, type) with an update_config Proposal (validation.contentSchemas); inspan content-schemas lists the '
            'catalog and inspan config --effective the bindings in effect (unmappedContent lists the Nodes)')
    first = warnings.index(next(w for w in warnings if UNMAPPED.fullmatch(w)))
    rest = [w for w in warnings if not UNMAPPED.fullmatch(w)]
    return rest[:first] + [line] + rest[first:], listed


EDITED_WARNING = 'edited_outside_core'  # the code that starts each validate warning of a model file edited by hand


def edited_warnings(project):
    """One `edited_outside_core: ...` warning per valid model file edited outside Core after its last journaled write
    (model_repair.outside_edits). Here, not in core/validate: model_repair imports validate."""
    with project_access(project, mode='read') as root:
        found = outside_edits(read_snapshot(root), transaction_index(root, write=False))
    return [deleted_warning(item) if item['state'] == 'deleted' else
            f"{EDITED_WARNING}: {item['path']} ({item['entity']} {item.get('key') or item['targetId']}) was edited "
            "outside Core after its last journaled write; a person restores it (inspan repair "
            f"{shlex.quote(item['path'])}) or keeps the edit through Core (inspan repair --draft-out FILE "
            f"{shlex.quote(item['path'])})" for item in found]


def deleted_argv(item):
    """The command (without `inspan`) that shows the journaled bytes of a file deleted outside Core."""
    if item.get('changeSetId'):
        return ['diff', item['changeSetId'], '--entity', item['entity'], '--target', item['targetId']]
    return ['log', '--entity', item['entity'], '--target', item['targetId']]


def deleted_warning(item):
    """The `deleted_outside_core: ...` warning of a model file deleted by hand (model_repair.outside_edits)."""
    shown = shlex.join(['inspan', *deleted_argv(item)])
    return (f"deleted_outside_core: {item['path']} ({item['entity']} {item['targetId']}) was deleted outside Core after "
            f"its last journaled write; a person puts the file back (from version control, or its bytes as {shown} "
            "shows them) and, to remove it, deletes it through Core (a Proposal)")


def run(args):
    command = args.command
    project = find_project(getattr(args, "project", None))
    status = 0
    if command == "validate":
        errors, warnings = validate_project(project, quiet=True)
        warnings, suggested_line, suggested = summarize_suggested(warnings)
        warnings, unmapped = summarize_unmapped(warnings, project)
        warnings = warnings + edited_warnings(project)
        result = {
            "status": "failed" if errors else "passed",
            "scope": "structural",
            "errors": errors, "warnings": warnings,
        }
        if suggested:  # not a warning: --fail-on warning does not fail on it (open-items --fail-on edges does)
            result["info"] = [suggested_line]
            result["suggestedEdges"] = suggested
        if unmapped:
            result["unmappedContent"] = unmapped
        status = 1 if errors or (args.fail_on == "warning" and warnings) else 0
    elif command == "repair":
        if args.check and (args.targets or args.all or args.reason is not None or args.out is not None
                           or args.draft_out is not None or args.basis is not None or args.discard):
            raise CLIError("INVALID_INPUT", "--check only reports: do not combine it with targets, --all, --reason, "
                                            "--out, --draft-out, --from or --discard")
        if args.basis is not None and args.draft_out is None:
            raise CLIError("INVALID_INPUT", "--from picks the candidate write a --draft-out rewrite keeps; a restore "
                                            "takes only a single last journaled write")
        if args.draft_out is not None and args.out is not None:
            raise CLIError("INVALID_INPUT", "--draft-out writes a Proposal, not a prepared request: do not combine it "
                                            "with --out")
        if args.all and args.targets:
            raise CLIError("INVALID_INPUT", "--all restores every broken record: do not name targets as well")
        if not (args.check or args.all or args.targets or args.discard):
            raise CLIError("INVALID_INPUT", "name the records to restore, use --all, or use --check to list them")
        if args.check:
            result = check_repairs(project)
            status = 1 if result["status"] == "broken" else 0
        elif args.draft_out is not None:
            proposal, result = draft_repair_proposal(project, args.targets, all_records=args.all, reason=args.reason,
                                                     basis=args.basis, discards=args.discard)
            if proposal is None:
                return result, 0  # nothing to repair: no draft is written
            result = {**result, "proposalPath": str(args.draft_out.expanduser().absolute()),
                      "next": draft_next(args.draft_out, proposal, project)}
            emit_output(args.draft_out, encode_json(proposal), project, result)
            return result, 0
        else:
            result = prepare_restore(project, args.targets, all_records=args.all, reason=args.reason,
                                     discards=args.discard)
            if result["kind"] != "prepared_apply":
                return result, 0  # nothing to repair: no request, so --out is not written
            if args.out is not None:
                design_folder(args.out, project)
    elif command == "validate-proposal":
        proposal = load_object(args.proposal)
        result = add_unit_warnings(check_proposal(proposal, project, inventory=load_object(args.inventory) if args.inventory else None,
                                                  index=load_object(args.index) if args.index else None), proposal, project)
        if result.get("staleRevisions") and project is not None:
            result["staleRevisions"] = describe_stale(project, result["staleRevisions"])
        if args.inventory is not None:
            result["inventory"] = str(args.inventory)
        status = 1 if result["errors"] else 0
    elif command == "quality":
        result = inspect_quality(project, node_ref(project, args.node))
        status = 1 if result['status'] == 'not_checked' else 0
    elif command == "implementation-check":
        if args.files is not None and args.suggest_out is None:
            raise CLIError("INVALID_INPUT", "--file names the files of a binding draft: use it with --suggest-out")
        if args.suggest_out is not None:  # refuse an existing or misplaced file before the check
            design_folder(args.suggest_out, project)  # <app>/design, where the printed commands put the draft
            new_draft(precheck_outputs, (args.suggest_out,), project)
        try:
            result = implementation_check(project, args.change_set_id, base=args.base, changed_files=args.changed_files,
                                          project_arg=args.project, suggest=args.suggest_out is not None,
                                          files=None if args.files is None else draft_files(project, args.files),
                                          draft_name=None if args.suggest_out is None else
                                          draft_place(project, args.suggest_out))
        except HistoryError as exc:
            if exc.code != 'UNKNOWN_CHANGESET':
                raise
            # Compiled and prepared, not applied (waiting for a person, or for the AI's plain apply): not another checkout.
            pending = pending_approval(project, args.change_set_id, args.project,
                                       then=shlex.join(['inspan', 'implementation-check', args.change_set_id])
                                       + project_option(args.project))
            if pending is not None:
                raise pending from exc
            # A managed project is worked on in more than one checkout: say what an unknown ChangeSet likely means.
            if not is_managed(project):
                raise
            raise HistoryError(exc.code, f'{exc} ({unknown_change(args.change_set_id)})') from exc
        status = 1 if result['status'] == 'incomplete' else 0
        if args.suggest_out is not None:
            # The draft goes to the file only; stdout keeps its counts and the files it left for the reviewer to bind.
            # With nothing to write, `note` says why and what to do next (implementation_check._nothing_drafted).
            draft = result['suggestedProposal']
            proposal = draft.pop('proposal')
            draft['output'] = None
            if proposal is not None:
                # A file that is there now: another session wrote this name since the check above.
                new_draft(emit_output, args.suggest_out, encode_json(proposal), project, result)
                draft['output'] = str(args.suggest_out)
                draft['next'] = binding_next(args.suggest_out, args.change_set_id, base=args.base,
                                             changed_files=args.changed_files, project_arg=args.project)
    elif command == "open-items":
        categories = fail_on_categories(args.fail_on) if args.fail_on else None  # refuse a bad gate before the work
        aliases = named_aliases(args.fail_on or [])
        named = named_categories(args.fail_on or [])
        shown = fail_on_categories(args.category, '--category') if args.category else None
        if 'cutover' in aliases:
            if args.owner:
                raise CLIError('INVALID_INPUT', '--owner does not go with --fail-on cutover: every owner counts')
            if args.baseline:
                raise CLIError('INVALID_INPUT', '--baseline does not go with --fail-on cutover: every open item counts')
            if args.no_ledger:
                raise CLIError('LEDGER_REQUIRED', 'the cutover gate reads the scan ledger: drop --no-ledger or give --ledger')
        if args.baseline is not None and categories is None:
            raise CLIError("INVALID_INPUT", "--baseline goes with --fail-on: it changes what the gate fails on")
        baseline = None if args.baseline is None else read_baseline(args.baseline)
        if args.index is not None and args.ledger is None:
            raise CLIError("INVALID_INPUT", "--index goes with --ledger")
        if args.no_ledger and args.ledger is not None:
            raise CLIError("INVALID_INPUT", "--no-ledger and --ledger contradict each other; give one")
        if args.summary and args.details:
            raise CLIError("INVALID_INPUT", "--summary and --details contradict each other; give one")
        questions = None if args.no_ledger else ledger_questions(project, ledger=args.ledger, index=args.index,
                                                                 cwd=Path.cwd())
        if 'cutover' in aliases and questions is None:
            raise CLIError('LEDGER_REQUIRED', f'the cutover gate reads the scan ledger; no ledger was found from {Path.cwd()}; give --ledger')
        result = open_items(project, base=args.base, changed_files=args.changed_files, since=args.since,
                            project_arg=args.project, cwd=Path.cwd(), questions=questions,
                            migration_files='migration' in set(categories or ()) | set(shown or ()))
        if 'cutover' in aliases and result['categories']['migration']['status'] == 'off':
            raise CLIError('MIGRATION_OFF', 'cutover requires config migration; a person turns it on: '
                           'inspan config migration on --legacy-root <folder>')
        verdict = None if categories is None else open_items_gate(result, categories, owner=args.owner,
                                                                  baseline=baseline, aliases=aliases, named=named)
        # The folded commands repeat the ledger options, so they list the same questions.
        options = (['--no-ledger'] if args.no_ledger else
                   [*(option for ledger in args.ledger or () for option in ('--ledger', ledger)),
                    *(['--index', args.index] if args.index is not None else [])])
        if args.summary:
            result = summary_report(result, verdict, categories=shown, owner=args.owner, project_arg=args.project,
                                    options=options)
            status = 1 if verdict is not None and verdict['status'] == 'failed' else 0
            if args.format == 'text':
                return summary_text(result), status
        else:
            result = fold_report(result, details=args.details, categories=shown, owner=args.owner,
                                 project_arg=args.project, options=options)
            if verdict is not None:
                result['gate'] = verdict
                status = 1 if verdict['status'] == 'failed' else 0
            if args.format == 'text':
                return open_items_text(result, verdict), status
    else:
        if args.suggest_out is not None:  # refuse an existing or misplaced file before the whole drift computation
            if is_managed(project):  # a managed project's draft goes to <app>/design (open-items, the edit hook)
                design_folder(args.suggest_out, project)
            new_draft(precheck_outputs, (args.suggest_out,), project)
        result = drift_report(project, since=args.since, roots=args.roots, details=args.details, project_arg=args.project)
        if args.suggest_out is not None and result['suggestedProposal'] is not None:
            # A late write failure prints the folded view without the draft, as a successful --suggest-out run does.
            new_draft(emit_output, args.suggest_out, encode_json(result['suggestedProposal']), project,
                      drift_cli_view(result, hint=False))
            result['suggestionOutput'] = str(args.suggest_out)
        # A managed project's hint names the draft file open-items and the edit hook name, shown from this folder.
        draft = registration_draft(project) if args.suggest_out is None and result['suggestedProposal'] else None
        result = drift_cli_view(result, args.details, project_arg=args.project,
                                draft=None if draft is None else shown_path(draft))
        if args.fail_on == 'warning' and result['summary']['warning']:
            status = 1
    return finish(args, project, result, status)
