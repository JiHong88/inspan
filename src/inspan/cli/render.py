"""`render` and `report`: Markdown or HTML documents from the current JSON; read-only, except `render --doc|--docs`,
which writes generated documents and their observations (report/generated_docs)."""

from pathlib import Path

from .common import (CLIError, add_ai_decision, ai_acknowledgement, ai_decides, emit_output, in_loop_mode,
                     loop_reason_refused)
from ..core.file_fingerprint import FingerprintError
from ..core.project import find_project
from ..core.query import artifact_path
from ..report.renderer import DIAGRAMS, KINDS as REPORT_KINDS, render_report
from ..report.text import LANGUAGES as REPORT_LANGUAGES
from ..report.view_renderer import FORMATS, LANGUAGES as VIEW_LANGUAGES, render_view


def add_render(commands, project):
    sub = commands.add_parser('render', parents=[project],
                              help='render a View from current JSON (read-only), or write generated documents (--doc)')
    sub.add_argument('view_id', nargs='?')
    sub.add_argument('--format', choices=FORMATS, help='document format (default: markdown)')
    sub.add_argument('--lang', choices=VIEW_LANGUAGES, help='document language (default: en)')
    sub.add_argument('--compact', action='store_true',
                     help='Markdown without contents, anchors, badge lines or Node IDs; minimal escaping')
    sub.add_argument('--out', type=Path, help='new Markdown/HTML file outside managed data; stdout then omits content')
    sub.add_argument('--doc', action='append', metavar='PATH',
                     help='write this generated document (a registered file marked inspan:generated) from its View '
                          'and record its observation; repeatable')
    sub.add_argument('--docs', action='store_true', help='write every generated document that is not current')
    sub.add_argument('--reason', help='with --doc/--docs: why a hand-edited generated document may be overwritten '
                                      '(a person, outside loop mode; under AI decision mode with --ai and --evidence)')
    add_ai_decision(sub)


def add_report(commands, project):
    sub = commands.add_parser('report', parents=[project], help='render a design-status report from current JSON; read-only')
    sub.add_argument('kind', choices=REPORT_KINDS)
    sub.add_argument('--format', choices=FORMATS, default='markdown', help='document format (default: %(default)s)')
    sub.add_argument('--out', type=Path, help='new Markdown/HTML file outside managed data; stdout then omits content')
    sub.add_argument('--top-impact', type=int, help='Nodes listed in the impact section (1..100, default 10)')
    sub.add_argument('--recent', type=int, help='recent changes listed (1..100, default 20)')
    sub.add_argument('--diagram', choices=DIAGRAMS, default='auto',
                     help='full graph, layer summary or none (default: auto, summary above 300 Nodes)')
    sub.add_argument('--no-drift', action='store_true', help='skip the drift section (no Git reads)')
    sub.add_argument('--lang', choices=REPORT_LANGUAGES, default='en', help='report language (default: %(default)s)')


PARSERS = {'render': add_render, 'report': add_report}


def run(args):
    command = args.command
    project = find_project(getattr(args, "project", None))
    if command == 'render' and (args.doc or args.docs):
        return run_docs(args, project)
    if command == 'render':
        if args.view_id is None:
            raise CLIError('INVALID_INPUT', 'name a View ID, or write generated documents with --doc PATH or --docs')
        if args.reason is not None or args.ai is not None or args.evidence:
            raise CLIError('INVALID_INPUT', '--reason, --ai and --evidence go with --doc or --docs')
        format = args.format or 'markdown'
        if args.compact and format != 'markdown':
            raise CLIError('INVALID_INPUT', '--compact is a Markdown form: do not combine it with --format html')
        result = render_view(project, args.view_id, format, args.lang or 'en', compact=args.compact)
    else:
        options = {'diagram': args.diagram, 'lang': args.lang}
        for key, value in (('topImpact', args.top_impact), ('recentChanges', args.recent)):
            if value is not None:
                options[key] = value
        if args.no_drift:
            options['drift'] = False
        result = render_report(project, args.kind, args.format, options)
    failed = command == 'render' and result['validation']['structural'] == 'failed'
    if failed and args.out is not None:
        raise CLIError('INVALID_MODEL', 'the model has structural errors, so this View document (with placeholders '
                                        'for broken or missing Nodes) is not saved; run inspan validate')
    if args.out is not None:
        data = result['content'].encode('utf-8')
        emit_output(args.out, data, project, result)
        # The document went to the file; do not repeat it on stdout.
        return {**{key: value for key, value in result.items() if key != 'content'},
                'contentOmitted': True, 'contentBytes': len(data),
                'outputPath': str(args.out.expanduser().absolute())}, 0
    return result, 1 if failed else 0


def run_docs(args, project):
    """`render --doc PATH` / `--docs`: write generated documents (report/generated_docs.write_generated_docs).
    Exit 0 when every named document is written or current, 1 when one is refused (partial, refused)."""
    from ..report.generated_docs import GeneratedDocError, write_generated_docs
    given = [name for name, value in (('a View ID', args.view_id), ('--out', args.out), ('--format', args.format),
                                      ('--lang', args.lang), ('--compact', args.compact)) if value]
    if given:
        raise CLIError('INVALID_INPUT', f"--doc and --docs render each document as its Artifact marks it: do not "
                                        f"combine them with {', '.join(given)}")
    paths = []
    for value in args.doc or ():
        try:
            paths.append(artifact_path(project.parent, value))
        except FingerprintError as exc:
            raise CLIError('INVALID_FILE_PATH', f'--doc takes a registered file path: {value}: {exc}') from None
    if args.reason is not None and args.ai is None and not ai_decides(project) and in_loop_mode(project):
        raise CLIError('LOOP_REASON_REFUSED',
                       'render --doc --reason is refused in loop mode (config approval.deferReview): a stated reason '
                       'acknowledges nothing there. A person restores the hand-edited file (git checkout -- PATH) or '
                       'carries its edit into the Nodes by Proposal, then renders it again; nothing was written')
    loop_reason_refused(project, args)
    decision = ai_acknowledgement(project, args)
    try:
        result = write_generated_docs(project, paths, every=args.docs, reason=None if decision else args.reason,
                                      ai_decision=decision)
    except GeneratedDocError as exc:
        raise CLIError(exc.code, str(exc), **exc.details) from None
    return result, 1 if result['status'] in ('partial', 'refused') else 0
