"""`ingest`, `interview` and `scan`: input working documents made outside any project; no design Nodes."""

from pathlib import Path
import sys

from .common import (LARGE_OUTPUTS, CLIError, check_outputs, emit_output, encode_json, load_object, precheck_outputs,
                         print_json, written_summary)
from ..core.artifact_model import generated_marker
from ..core.query import ModelQuery
from ..intake.intake import ingest_sources, start_interview, add_question, answer_question, record_source_reading, interview_handoff
from ..core.model_store import StoreError
from ..core.project import MODEL_DIR
from ..code.scanner import (ROLES as SCAN_ROLES, DEFAULT_MAX_FILES as SCAN_MAX_FILES, scan_inventory, inventory_status,
                      inventory_index, artifact_suggestion)


def add_ingest(commands, project):
    ingest = commands.add_parser('ingest', help='snapshot designated inputs; does not create design Nodes')
    ingest.add_argument('files', nargs='+', type=Path, help='source files to snapshot')
    ingest.add_argument('--max-chars', type=int, default=12000, help='total embedded text budget (default: %(default)s)')
    ingest.add_argument('--out', type=Path, help='new input bundle outside .inspan')


def add_interview(commands, project):
    interview = commands.add_parser('interview', help='prepare file/conversation evidence for the host Modeling Agent')
    interviews = interview.add_subparsers(dest='interview_command', required=True)
    sub = interviews.add_parser('start', help='create a new interview brief from a prompt and/or input bundle')
    sub.add_argument('--prompt', help='user intent in their own words')
    sub.add_argument('--input', type=Path, help='input bundle from ingest; a prompt is optional')
    sub.add_argument('--out', type=Path, help='new brief file outside .inspan')
    for action, text in (('ask', 'add a host-authored question to the brief'),
                         ('answer', "record the user's answer, correction or deferral"),
                         ('read', 'record which source anchors were actually inspected'),
                         ('handoff', 'summarize readiness for the Modeling role')):
        sub = interviews.add_parser(action, help=text)
        sub.add_argument('brief', type=Path, help='existing interview brief JSON')
        sub.add_argument('--out', type=Path, help='new working file; preserves the previous brief')
        if action == 'ask':
            sub.add_argument('--question', type=Path, required=True, help='host-authored question JSON')
        elif action == 'answer':
            sub.add_argument('question_id')
            sub.add_argument('--choice', action='append', default=[], help='stable option ID; repeat for multiple choice')
            sub.add_argument('--text', help='explicit answer or correction/conditions')
            sub.add_argument('--defer', action='store_true', help='record a deferral instead of an answer')
            sub.add_argument('--actor', help='who answered; attribution, not approval')
            sub.add_argument('--ai', help='AI deciding under AI decision mode')
            sub.add_argument('--reason')
            sub.add_argument('--evidence', nargs=2, action='append', default=[], metavar=('REFERENCE', 'DESCRIPTION'))
        elif action == 'read':
            sub.add_argument('source_id')
            sub.add_argument('--coverage', choices=('full', 'partial'), required=True)
            sub.add_argument('--anchor', action='append', required=True, help='actually inspected page/section; repeatable')
            sub.add_argument('--limitations', help='what could not be read or verified')
            sub.add_argument('--actor', required=True, help='who read the source; attribution, not approval')


def add_scan(commands, project):
    scan = commands.add_parser('scan', help='inventory an existing application: file roles and shallow, cited facts; does not create design Nodes')
    scans = scan.add_subparsers(dest='scan_command', required=True)
    sub = scans.add_parser('inventory', help='list every file of an application folder with a role and extract facts (manifest names, exported symbols, tests, imports, headings)')
    sub.add_argument('folder', type=Path, help='application root; hidden entries (except .github, known config dotfiles and those a --role rule names by a dotted segment), links and third-party trees are skipped')
    sub.add_argument('--role', action='append', default=[], metavar='GLOB=ROLE',
                     help='override the role of matching paths, e.g. dist/**=source or mobile/.maestro/**=test; last match wins; roles: ' + ', '.join(SCAN_ROLES))
    sub.add_argument('--max-files', type=int, default=SCAN_MAX_FILES, help='refuse folders with more files that are not ignored (default: %(default)s)')
    sub.add_argument('--suggest-out', type=Path, help='new Proposal draft that registers source and test files as Artifacts (no bindings); '
                                                      'paths the project in FOLDER/.inspan already registers are left out')
    sub.add_argument('--out', type=Path, help='new inventory file outside .inspan')
    sub = scans.add_parser('outline', help='summarize an inventory as a bounded structure outline')
    sub.add_argument('inventory', type=Path)
    sub.add_argument('--root')
    sub.add_argument('--depth', type=int, default=3)
    sub.add_argument('--max-chars', type=int, default=60000)
    sub.add_argument('--out', type=Path)
    sub = scans.add_parser('status', help='counts by role, language and fact kind, and what was not read; read-only')
    sub.add_argument('inventory', type=Path, help='scan inventory JSON')
    sub.add_argument('--out', type=Path, help='new status file')
    sub = scans.add_parser('index', help='write a bulk-input section index of the source, test, doc and manifest files, for the bulk ledger')
    sub.add_argument('inventory', type=Path, help='scan inventory JSON')
    sub.add_argument('--include-config', action='store_true',
                     help='also index the other config files (Terraform, Spring application*.yml, CI, ...) as reference; '
                          'their text goes into batch briefs, so mark secret-bearing files ignored first')
    sub.add_argument('--out', type=Path, help='new section index file outside .inspan')


PARSERS = {'ingest': add_ingest, 'interview': add_interview, 'scan': add_scan}


def registered_artifact_paths(folder):
    """Artifact paths of the project kept at a scanned folder (`FOLDER/.inspan`), read-only; () when there is none.

    An unreadable store (partly initialised, busy, needing recovery, another version) does not fail the scan: a
    warning goes to stderr and every source/test file is suggested, as when there is no store.
    """
    store = Path(folder) / MODEL_DIR
    if store.is_symlink() or not store.is_dir():
        return ()
    try:
        return [artifact['path'] for artifact in ModelQuery(store).artifacts.values()]
    except (StoreError, OSError, ValueError, KeyError, TypeError) as exc:
        print_json({'warning': {'code': 'PROJECT_UNREADABLE',
                                'message': f'could not read {store} ({exc}); --suggest-out lists every source/test file, '
                                           'including any already registered'}}, sys.stderr)
        return ()


def generated_role_rules(folder):
    """`<path>=generated` rules for the generated documents (artifact_model.generated_marker) of the project kept at
    a scanned folder, so the bulk ledger never takes a rendering of the model back in as input. Only a file that is
    there, outside a hidden folder (the walk skips those anyway) and with no glob character in its path; [] when
    there is no readable store (registered_artifact_paths warns about that)."""
    try:
        root = Path(folder).expanduser().resolve(strict=True)
        store = root / MODEL_DIR
        if store.is_symlink() or not store.is_dir():
            return []
        artifacts = ModelQuery(store).artifacts.values()
    except (StoreError, OSError, ValueError, KeyError, TypeError):
        return []
    paths = sorted(artifact['path'] for artifact in artifacts if generated_marker(artifact) is not None)
    return [f'{path}=generated' for path in paths
            if not any(char in path for char in '*?') and not any(part.startswith('.') for part in path.split('/'))
            and (root / path).is_file()]


def run(args):
    command = args.command
    if command in ('ingest', 'interview'):
        ai_answer = command == 'interview' and args.interview_command == 'answer' and args.ai
        if getattr(args, 'project', None) is not None and not ai_answer:
            raise ValueError('input working documents do not select or initialize a project; omit --project')
        if command == 'ingest':
            result = ingest_sources(args.files, max_chars=args.max_chars)
        elif args.interview_command == 'start':
            result = start_interview(prompt=args.prompt, bundle=load_object(args.input) if args.input else None)
        else:
            brief = load_object(args.brief)
            if args.interview_command == 'ask':
                result = add_question(brief, load_object(args.question))
            elif args.interview_command == 'answer':
                metadata = {}
                actor = args.actor
                if args.ai:
                    from ..core.ai_decisions import project_decider, normalize_actor, decision_text, evidence_items
                    from ..core.project import find_project
                    if actor:
                        raise CLIError('INVALID_INPUT', '--ai and --actor cannot be combined')
                    if project_decider(find_project(args.project)) != 'ai':
                        raise CLIError('AI_DECIDES_OFF', '--ai requires AI decision mode')
                    actor = normalize_actor(args.ai)
                    metadata = {'via': 'ai_decision', 'reason': decision_text(args.reason, '--reason', 1000),
                                'evidence': evidence_items(args.evidence)}
                elif not actor:
                    raise CLIError('INVALID_INPUT', 'answer requires --actor or --ai')
                elif args.reason or args.evidence:
                    raise CLIError('INVALID_INPUT', '--reason and --evidence require --ai')
                result = answer_question(brief, args.question_id, choices=args.choice, text=args.text, defer=args.defer,
                                         actor=actor, **metadata)
            elif args.interview_command == 'read':
                result = record_source_reading(brief, args.source_id, coverage=args.coverage, anchors=args.anchor,
                                               actor=args.actor, limitations=args.limitations)
            else:
                result = interview_handoff(brief)
        if args.out is not None:
            emit_output(args.out, encode_json(result), None, result)
        return result, 0
    large = (command, args.scan_command) in LARGE_OUTPUTS
    if large:
        precheck_outputs((args.out, getattr(args, 'suggest_out', None)))
    if getattr(args, 'project', None) is not None:
        raise ValueError('a scan inventory does not select or initialize a project; omit --project')
    if args.scan_command == 'inventory':
        # The user's own --role rules come last, so they win over the generated-document rules.
        result = scan_inventory(args.folder, rules=[*generated_role_rules(args.folder), *args.role],
                                max_files=args.max_files)
        suggestion = artifact_suggestion(result, registered_artifact_paths(result['root'])) if args.suggest_out is not None else None
        check_outputs((args.out, args.suggest_out if suggestion is not None else None), None, result)
        if args.suggest_out is not None:
            if suggestion is None:
                if args.out is not None:  # a rescan with nothing new still keeps its inventory
                    emit_output(args.out, encode_json(result), None, result)
                raise CLIError('NOTHING_TO_SUGGEST', 'no unregistered source or test files to register; --suggest-out was not written'
                               + (' (the inventory was)' if args.out is not None else ''))
            emit_output(args.suggest_out, encode_json(suggestion), None, result)
    elif args.scan_command == 'outline':
        from ..code.scanner import inventory_outline
        result = inventory_outline(load_object(args.inventory), root=args.root, depth=args.depth, max_chars=args.max_chars)
    elif args.scan_command == 'status':
        result = inventory_status(load_object(args.inventory))
    else:
        result = inventory_index(load_object(args.inventory), include_config=args.include_config)
    if args.out is not None:
        data = encode_json(result)
        emit_output(args.out, data, None, result)
        if large:
            return written_summary(result, data, args.out), 0
    return result, 0
