"""Answers CLI: read a snapshot, assemble and check an ordinary Proposal, write outside the store."""
from pathlib import Path

from .common import CLIError, check_outputs, emit_output, encode_json, load_object
from ..core.answers import ANSWER_PART_MAX, AnswerError, assemble, check_items
from ..core.ai_decisions import effective_ai_scope, effective_decider, normalize_actor
from ..core.apply_engine import check_documents
from ..core.inferred_record import source_form
from ..core.model_store import project_access, read_snapshot
from ..core.project import find_project
from ..core.proposal_compiler import compile_proposal
from ..core.validate_proposal import check_proposal
from ..intake.ledger_sources import ledger_questions


def add_answers(commands, project):
    parser = commands.add_parser('answers', parents=[project], help='assemble host answers or draft decisions into a checked Proposal')
    parser.add_argument('answers', type=Path)
    parser.add_argument('--ai', help='AI deciding under AI decision mode')
    parser.add_argument('--ledger', type=Path, action='append', default=[])
    parser.add_argument('--index', type=Path)
    parser.add_argument('--inventory', type=Path, help='scan inventory cited by these answers')
    parser.add_argument('--no-ledger', action='store_true')
    parser.add_argument('--max-answers', type=int, help=f'answers per part (1..{ANSWER_PART_MAX}, default {ANSWER_PART_MAX})')
    parser.add_argument('--max-ops', type=int, help='operations per draft settlement part')
    parser.add_argument('--drop-stale', action='store_true', help='report stale draft decisions without applying them')
    parser.add_argument('--proposal-id')
    parser.add_argument('--out', type=Path, required=True, help='new Proposal file outside .inspan')


PARSERS = {'answers': add_answers}


def check_evidence_refs(project, refs):
    """Verify immutable Git files and latest human interview answers without trusting path escapes."""
    from ..code.git_read import GitError, git_read, repository_layout, resolve_commit
    from ..core.resources import bundled_validator, schema_messages
    app = Path(project).resolve()
    if app.name == '.inspan':
        app = app.parent
    problems = []
    for ref in dict.fromkeys(refs):
        form = source_form(ref)
        if form is None:
            problems.append({'code': 'EVIDENCE_UNVERIFIABLE', 'reference': ref, 'message': 'unsupported or unsafe evidence reference'})
            continue
        if form not in ('commit', 'intake'):
            continue
        path, suffix = ref.rsplit('@', 1) if form == 'commit' else ref[len('intake:'):].rsplit('#', 1)
        candidate = app / path
        try:
            if Path(path).is_absolute() or '..' in Path(path).parts or not candidate.resolve().is_relative_to(app):
                raise ValueError('evidence path must stay inside the application root')
            if form == 'commit':
                layout = repository_layout(app)
                oid = resolve_commit(layout['repo'], suffix, layout['objectFormat'])
                relative = candidate.absolute().relative_to(Path(layout['repo']).resolve()).as_posix()
                found = git_read(layout['repo'], 'cat-file', '-e', f'{oid}:{relative}', check=False)
                if found.returncode:
                    problems.append({'code': 'EVIDENCE_NOT_FOUND', 'reference': ref, 'message': 'file is absent in this commit'})
            else:
                if not candidate.is_file():
                    problems.append({'code': 'EVIDENCE_NOT_FOUND', 'reference': ref, 'message': 'interview brief is absent'})
                    continue
                brief = load_object(candidate)
                if schema_messages(bundled_validator('intake.schema.json', 'brief'), brief):
                    raise ValueError('evidence is not a valid interview brief')
                question = next((q for q in brief['questions'] if q['id'] == suffix), None)
                latest = question['answers'][-1] if question and question['answers'] else None
                if latest is None:
                    problems.append({'code': 'EVIDENCE_NOT_FOUND', 'reference': ref, 'message': 'interview answer is absent'})
                elif latest['status'] != 'answered' or latest.get('via'):
                    problems.append({'code': 'EVIDENCE_UNVERIFIABLE', 'reference': ref,
                                     'message': 'an inferred resolution requires a human answer, not a deferral or AI answer'})
        except (OSError, ValueError, GitError) as exc:
            problems.append({'code': 'EVIDENCE_UNVERIFIABLE', 'reference': ref, 'message': str(exc)})
    return problems


def _evidence(proposal):
    refs = []
    for op in proposal.get('operations', []):
        for patch in op.get('changes', []):
            if '/x-inferred' not in patch.get('path', ''):
                continue
            def visit(value):
                if isinstance(value, dict):
                    refs.extend(value.get('sources', []) if isinstance(value.get('sources'), list) else [])
                    for child in value.values():
                        visit(child)
                elif isinstance(value, list):
                    for child in value:
                        visit(child)
            visit(patch.get('value'))
    return refs


def run(args):
    document = load_object(args.answers)
    if 'items' in document and 'settle' in document:
        raise AnswerError('SETTLE_MIXED', 'items and settle cannot be combined')
    project = find_project(args.project)
    result = {'kind': 'answers_result', 'mode': 'settle' if 'settle' in document else 'answers'}
    check_outputs([args.out], project, result)
    if 'settle' in document:
        if args.max_answers is not None:
            raise AnswerError('INVALID_INPUT', '--max-answers belongs to items mode')
        if args.proposal_id:
            raise AnswerError('INVALID_INPUT', '--proposal-id belongs to items mode')
        from ..core.draft_settle import read_settle, settle_part
        decisions = read_settle(document)
        result = settle_part(project, decisions, max_ops=args.max_ops, drop_stale=args.drop_stale,
                             ai=normalize_actor(args.ai) if args.ai else None)
        proposal = result.get('proposal')
        if proposal:
            emit_output(args.out, encode_json(proposal), project, result)
            result['proposal'] = str(args.out)
            result['output'] = str(args.out)
            for command in result.get('next', []):
                if isinstance(command, list):
                    command[:] = [str(args.out) if token in ('P', '<proposal.json>') else token for token in command]
                    if args.project:
                        command += ['--project', str(args.project)]
        return result, 1 if result.get('refused') else 0
    if args.max_ops is not None or args.drop_stale:
        raise AnswerError('INVALID_INPUT', '--max-ops and --drop-stale belong to settle mode')
    items = check_items(document)
    if args.index and not args.ledger:
        raise AnswerError('INVALID_INPUT', '--index goes with --ledger')
    if args.no_ledger and (args.ledger or args.index):
        raise AnswerError('INVALID_INPUT', '--no-ledger and --ledger contradict each other; give one')
    questions = None if args.no_ledger else ledger_questions(project, ledger=args.ledger or None, index=args.index, cwd=Path.cwd())
    from ..report.open_items import answer_rows
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        decider = effective_decider(root, snapshot)
        scope = effective_ai_scope(root, snapshot)
        rows = answer_rows(query, decider, questions, project_arg=args.project, ai_scope=scope)
        built = assemble(rows, items, query.nodes, decider=decider, ai=normalize_actor(args.ai) if args.ai else None,
                         proposal_id=args.proposal_id, max_answers=ANSWER_PART_MAX if args.max_answers is None else args.max_answers,
                         ai_scope=scope)
    proposal = built.pop('proposal')
    result.update(built, decider=decider, warnings=[])
    if proposal is None:
        return dict(result, status='nothing', next=[]), 0
    problems = check_evidence_refs(project, _evidence(proposal))
    if problems:
        raise AnswerError(problems[0]['code'], problems[0]['message'], problems)
    inventory = load_object(args.inventory) if args.inventory else None
    index = load_object(args.index) if args.index else None
    checked = check_proposal(proposal, project, inventory=inventory, index=index)
    if checked['errors']:
        raise AnswerError('ANSWER_INVALID', 'assembled Proposal failed validation', checked['errors'])
    # Compile after releasing the read gate; compilation acquires its own write gate.
    _, metadata = compile_proposal(proposal, project, inventory=inventory, index=index)
    warnings = [*checked['warnings'], *metadata.get('warnings', [])]
    if args.ai and scope != 'all' and any('IMPORTANT_CHANGE' in str(warning) for warning in warnings):
        raise AnswerError('ANSWER_HUMAN_ONLY', 'important-scope changes require a person', warnings)
    emit_output(args.out, encode_json(proposal), project, result)
    command = ['inspan', 'change', str(args.out)]
    for option in ('inventory', 'index'):
        if value := getattr(args, option, None):
            command += ['--' + option, str(value)]
    if args.ai:
        command += ['--ai-decide', normalize_actor(args.ai), '--reason', '<why>', '--evidence',
                    '<what you checked>', '<what it showed>']
    if args.project:
        command += ['--project', str(args.project)]
    result.update(status='written', output=str(args.out), proposalId=proposal['proposalId'], warnings=warnings,
                  next=[command], then=f'after it is applied, run the same answers with a new --out for remaining {len(built["remaining"])}')
    return result, 0
