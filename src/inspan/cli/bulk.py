"""`bulk`: catalog, classify and index a whole input folder, and track it in a coverage ledger; no design Nodes."""

import json
from pathlib import Path
import sys

from ..core.bulk_input import (CLASSIFICATIONS, MAX_FILES as BULK_MAX_FILES, scan_folder, classify_by_rules, classify_files,
                         catalog_status, build_index, list_sections, section_text, replay_classification)
from .common import (LARGE_OUTPUTS, CLIError, OutputError, check_outputs, emit_output, encode_json, load_object,
                     precheck_outputs, print_json, written_summary)
from ..intake.ledger import (DECISION_STATES, DEFAULT_MAX_CHARS as BATCH_MAX_CHARS, MAX_BATCH_CHARS, ledger_init, make_batch, link_batch,
                     withdraw_batch, decide_many, ledger_status, bulk_drift, bulk_where, rebase_ledger, source_map)
from ..intake.source_report import render_source_map

# bulk status --out keeps progress, batches and warnings on stdout (the --summary view); only the per-file and
# per-section lists stay in the file.
STATUS_OMITS = ('sections', 'unclassified')


def _interactive():
    """cli.apply.interactive, late: a person at their own terminal, never a host AI's shell."""
    from .apply import interactive
    return interactive()


def add_bulk(commands, project):
    bulk = commands.add_parser('bulk', help='catalog and classify a whole input folder; does not create design Nodes')
    bulks = bulk.add_subparsers(dest='bulk_command', required=True)
    sub = bulks.add_parser('scan', help='list every regular file below a folder with size, SHA-256 and a suggested class')
    sub.add_argument('folder', type=Path, help='input folder; hidden entries, links and managed folders are skipped')
    sub.add_argument('--max-files', type=int, default=BULK_MAX_FILES, help='refuse larger folders (default: %(default)s)')
    sub.add_argument('--out', type=Path, help='new catalog file outside .inspan')
    sub = bulks.add_parser('classify', help='record design / reference / exclude decisions in a new catalog revision')
    sub.add_argument('catalog', type=Path, help='existing input catalog JSON')
    sub.add_argument('--rule', action='append', default=[], metavar='GLOB=CLASS',
                     help='glob over relative paths, e.g. arc/**=design or **/*.jpg=exclude; last match wins; repeatable')
    sub.add_argument('--file', action='append', default=[], metavar='FILE_ID', help='catalog file ID; repeatable; needs --as')
    sub.add_argument('--rules-from', type=Path, metavar='CATALOG', help='replay an earlier catalog: its rules in order, then its per-file decisions by path')
    sub.add_argument('--as', dest='classification', choices=CLASSIFICATIONS, help='classification for the named files')
    sub.add_argument('--note', help='why these files were classified this way')
    sub.add_argument('--actor', help='who decided; not a signature or an approval')
    sub.add_argument('--ai', help='AI deciding under AI decision mode')
    sub.add_argument('--evidence', nargs=2, action='append', default=[], metavar=('REFERENCE', 'DESCRIPTION'))
    sub.add_argument('--project', dest='ledger_project', type=Path)
    sub.add_argument('--out', type=Path, help='new catalog file; preserves the previous revision')
    sub = bulks.add_parser('status', help='catalog: what is still unclassified; ledger: progress by section; read-only')
    sub.add_argument('catalog', metavar='catalog|ledger', type=Path, help='input catalog or ledger JSON')
    sub.add_argument('--index', type=Path, help='section index the ledger was made for (ledger only)')
    sub.add_argument('--project', dest='ledger_project', type=Path,
                     help='project whose applied ChangeSets decide reflected (default: the path stored in the ledger)')
    sub.add_argument('--summary', action='store_true', help='ledger only: omit the per-section list')
    sub.add_argument('--root', type=Path, help='read the sources below this folder instead of the index root (moved project, another checkout of the same files)')
    sub.add_argument('--out', type=Path, help='new status file; stdout then omits the section and unclassified lists')
    sub = bulks.add_parser('index', help='cut design/reference text files by heading into sections with stable IDs and hashes')
    sub.add_argument('catalog', type=Path, help='fully classified input catalog JSON')
    sub.add_argument('--out', type=Path, help='new section index file outside .inspan')
    sub = bulks.add_parser('sections', help='list sections without bodies; read-only')
    sub.add_argument('index', type=Path, help='section index JSON')
    sub.add_argument('--file', help='catalog file ID or relative path')
    sub.add_argument('--group', metavar='SECTION_ID', help='a heading section and everything nested under it')
    sub.add_argument('--leaf', action='store_true', help='leaf sections only (no nested headings)')
    sub.add_argument('--path', dest='paths', action='append', default=[], metavar='GLOB',
                     help="relative glob over indexed file paths, e.g. 'backend/**/workorder/**'; repeatable")
    sub.add_argument('--out', type=Path, help='new listing file')
    sub = bulks.add_parser('section', help='print one section (heading and body) re-read from the cataloged file')
    sub.add_argument('index', type=Path, help='section index JSON')
    sub.add_argument('section_id')
    sub.add_argument('--format', choices=('json', 'markdown'), default='json')
    sub.add_argument('--root', type=Path, help='read the sources below this folder instead of the index root (moved project, another checkout of the same files)')
    sub.add_argument('--out', type=Path, help='new file with the section JSON or text')
    sub = bulks.add_parser('ledger', help='init: start a coverage ledger for one section index and one project; '
                                          'latest: find the newest ledger of a project and its index (read-only)')
    sub.add_argument('ledger_command', choices=('init', 'latest'))
    sub.add_argument('--no-skeleton', action='store_true', help='start a small scan ledger without an applied skeleton')
    sub.add_argument('index', type=Path, nargs='?', help='section index JSON (init only)')
    sub.add_argument('--project', dest='ledger_project', type=Path, required=True, help='initialized project (app root or .inspan)')
    sub.add_argument('--out', type=Path, help='new ledger file outside .inspan (init) or result file (latest)')
    sub = bulks.add_parser('batch', help='hand a set of leaf sections to the host AI as one batch; writes a brief and a new ledger revision')
    sub.add_argument('ledger', type=Path, help='existing ledger JSON')
    sub.add_argument('--index', type=Path, required=True, help='section index the ledger was made for')
    sub.add_argument('--section', action='append', default=[], metavar='SECTION_ID', help='leaf section; repeatable')
    sub.add_argument('--group', action='append', default=[], metavar='SECTION_ID', help='heading section: every leaf under it; repeatable')
    sub.add_argument('--path', dest='paths', action='append', default=[], metavar='GLOB',
                     help="every countable section of the indexed files matching a relative glob, e.g. 'backend/**/workorder/**'; repeatable")
    sub.add_argument('--sections-file', type=Path, metavar='FILE',
                     help='section IDs from a file: one per line (# comments), a JSON array, or a JSON object with sectionIds '
                          '(a bulk split group)')
    sub.add_argument('--from-ledger', type=Path, metavar='LEDGER',
                     help='replay a batch of another ledger made for the same index: its sections and priority references '
                          '(with --from-batch; --id defaults to its batch ID)')
    sub.add_argument('--from-batch', metavar='BATCH', help='the batch of --from-ledger to replay')
    sub.add_argument('--root', type=Path, help='read the sources below this folder instead of the index root (moved project, another checkout of the same files)')
    sub.add_argument('--priority', action='append', default=[], metavar='SECTION_ID', help='section to cite when sources conflict; repeatable')
    sub.add_argument('--id', dest='batch_id', help='batch ID b_...; default b_<n>')
    sub.add_argument('--max-chars', type=int, default=BATCH_MAX_CHARS,
                     help=f'refuse larger briefs (1..{MAX_BATCH_CHARS}; default: %(default)s); a larger selection: inspan bulk split')
    sub.add_argument('--allow-rebatch', action='store_true', help='allow sections already in another batch')
    sub.add_argument('--include-decided', action='store_true', help='allow sections marked reference/excluded/deferred')
    sub.add_argument('--project', dest='ledger_project', type=Path,
                     help='project whose applied ChangeSets mark sections reflected (default: the path stored in the ledger)')
    sub.add_argument('--brief-out', type=Path, required=True,
                     help='new batch brief JSON (kind batch_brief; its text field holds the marked section text), e.g. batch-1.json')
    sub.add_argument('--text-out', type=Path, help='also write the brief text alone (section marker lines and bodies) to this new file')
    sub.add_argument('--inventory', type=Path, help='scan inventory the index was made from: the brief names each fact (kind, name, line)')
    sub.add_argument('--out', type=Path, help='new ledger file; preserves the previous revision')
    sub = bulks.add_parser('link', help='record the Proposal written for a batch')
    sub.add_argument('ledger', type=Path, help='existing ledger JSON')
    sub.add_argument('batch_id')
    group = sub.add_mutually_exclusive_group(required=True)
    group.add_argument('--proposal', help='proposalId (prop_...)')
    group.add_argument('--proposal-file', type=Path, help='Proposal JSON; its proposalId is recorded')
    group.add_argument('--unlink', action='store_true',
                       help='retire an abandoned draft: the batch becomes unlinked (refused once its ChangeSet exists); '
                            'the dropped proposalId is kept in retiredProposalIds')
    group.add_argument('--withdraw', action='store_true',
                       help='cancel the batch for good: it leaves bulk inflight and holds no section (reflected and decided '
                            'counts unchanged; a section only it held goes from batched back to pending); refused once its '
                            'Proposal is applied (a failed or reverted one is fine); a new batch takes its sections again')
    sub.add_argument('--reason', help='with --withdraw: why the batch was cancelled (kept in the ledger)')
    sub.add_argument('--project', dest='ledger_project', type=Path,
                     help='project whose ChangeSets decide whether the batch is applied (default: the path stored in the ledger)')
    sub.add_argument('--out', type=Path, help='new ledger file; preserves the previous revision')
    sub = bulks.add_parser('drift', help='compare the indexed sources with their current text; read-only')
    sub.add_argument('ledger', type=Path, help='existing ledger JSON')
    sub.add_argument('--index', type=Path, required=True, help='section index the ledger was made for')
    sub.add_argument('--project', dest='ledger_project', type=Path, help='project whose ChangeSets name the affected Nodes (default: the ledger\'s)')
    sub.add_argument('--suggest-out', type=Path, help='write a needs_clarification Proposal draft listing changed reflected sections')
    sub.add_argument('--root', type=Path, help='read the sources below this folder instead of the index root (moved project, another checkout of the same files)')
    sub.add_argument('--fail-on', choices=('warning',), help='exit 1 when the report has warnings (for CI)')
    sub.add_argument('--out', type=Path, help='new report file')
    sub = bulks.add_parser('rebase', help='move a ledger onto a newly built section index of the same sources')
    sub.add_argument('ledger', type=Path, help='existing ledger JSON')
    sub.add_argument('--index', type=Path, required=True, help='the index the ledger currently points at')
    sub.add_argument('--new-index', type=Path, required=True, help='index built from the rescanned, reclassified sources')
    sub.add_argument('--project', dest='ledger_project', type=Path,
                     help='record a moved project in the ledger (default: keep the stored path); its ChangeSets give changedSections their state')
    sub.add_argument('--out', type=Path, help='new ledger file; preserves the previous revision '
                     '(stdout then shows the dropped section IDs; without --out stdout is the new ledger)')
    sub = bulks.add_parser('split', help='propose batch-sized groups by folder for sections too large for one brief; read-only')
    sub.add_argument('ledger', type=Path, help='existing ledger JSON')
    sub.add_argument('--index', type=Path, required=True, help='section index the ledger was made for')
    sub.add_argument('--section', action='append', default=[], metavar='SECTION_ID', help='countable section; repeatable')
    sub.add_argument('--group', action='append', default=[], metavar='SECTION_ID', help='heading section: every countable section under it')
    sub.add_argument('--path', dest='paths', action='append', default=[], metavar='GLOB', help='relative glob over indexed file paths; repeatable')
    sub.add_argument('--sections-file', type=Path, metavar='FILE', help='section IDs from a file, as for bulk batch')
    sub.add_argument('--max-chars', type=int, default=BATCH_MAX_CHARS,
                     help=f'brief size limit per group (1..{MAX_BATCH_CHARS}; default: %(default)s)')
    sub.add_argument('--include-batched', action='store_true', help='keep sections already in a batch')
    sub.add_argument('--include-decided', action='store_true', help='keep sections marked reference/excluded/deferred')
    sub.add_argument('--root', type=Path, help='read the sources below this folder instead of the index root (moved project, another checkout of the same files)')
    sub.add_argument('--out', type=Path, help='new result file')
    sub = bulks.add_parser('decide', help='mark counted sections as reference, excluded or deferred in one ledger revision')
    sub.add_argument('ledger', type=Path, help='existing ledger JSON')
    sub.add_argument('section_ids', nargs='*', metavar='SECTION_ID', help='leaf section or heading with body; several allowed')
    sub.add_argument('--file', dest='files', action='append', default=[], metavar='PATH',
                     help='indexed file path or file ID: every counted section of it; repeatable')
    sub.add_argument('--index', type=Path, required=True, help='section index the ledger was made for')
    sub.add_argument('--as', dest='state', choices=DECISION_STATES, required=True)
    sub.add_argument('--reason', required=True)
    sub.add_argument('--actor', help='who decided; not a signature or an approval')
    sub.add_argument('--ai', help='AI deciding under AI decision mode')
    sub.add_argument('--evidence', nargs=2, action='append', default=[], metavar=('REFERENCE', 'DESCRIPTION'))
    sub.add_argument('--project', dest='ledger_project', type=Path)
    sub.add_argument('--out', type=Path, help='new ledger file; preserves the previous revision')
    sub = bulks.add_parser('map', help='every file, section, Node and open question of a ledger tied to its source document; read-only')
    sub.add_argument('ledger', type=Path, help='existing ledger JSON')
    sub.add_argument('--index', type=Path, required=True, help='section index the ledger was made for')
    sub.add_argument('--project', dest='ledger_project', type=Path,
                     help='project whose ChangeSets and Nodes are read (default: the path stored in the ledger)')
    sub.add_argument('--file', help='one indexed file: file ID, path, or a unique suffix such as arc/00_a.md')
    sub.add_argument('--format', choices=('json', 'markdown', 'html'), default='json')
    sub.add_argument('--lang', choices=('en', 'ko'), default='en', help='document language for markdown/html (default: %(default)s)')
    sub.add_argument('--out', type=Path, help='new result file')
    sub = bulks.add_parser('inflight', help='batches not applied yet and the Nodes their linked drafts plan to create; read-only')
    sub.add_argument('ledger', type=Path, help='existing ledger JSON')
    sub.add_argument('--index', type=Path, required=True, help='section index the ledger was made for')
    sub.add_argument('--project', dest='ledger_project', type=Path,
                     help='project whose applied ChangeSets end a batch\'s flight (default: the path stored in the ledger)')
    sub.add_argument('--path', dest='paths', action='append', default=[], metavar='GLOB',
                     help='only batches with a file under this relative glob; repeatable')
    sub.add_argument('--batch', dest='exclude_batch', metavar='BATCH',
                     help='your own batch: left out of the list (its plan still counts for contested Nodes) and '
                          'reported as mine, with its own contested and alreadyCreated or its state once out of flight')
    sub.add_argument('--with-ledger', action='append', default=[], type=Path, metavar='LEDGER',
                     help='also read the batches of another head of a forked chain (read-only union, as bulk merge would '
                          'make it; a colliding batch ID is renamed, and a batch or decision bulk merge would refuse keeps '
                          "this ledger's copy and is listed in withLedgers.conflicts); repeatable")
    sub.add_argument('--out', type=Path, help='new result file; stdout then shows a summary')
    sub = bulks.add_parser('where', help='which batch, ChangeSet and candidate Nodes a source section went to; read-only')
    sub.add_argument('first', metavar='LEDGER', help='existing ledger JSON, as for bulk status/map '
                                                     '(or the REF itself when --ledger names the ledger)')
    sub.add_argument('ref', nargs='?', help='section ID, path#anchor or path; the path may be a unique suffix such as a.md#access')
    sub.add_argument('--index', type=Path, required=True, help='section index the ledger was made for')
    sub.add_argument('--ledger', type=Path, help='existing ledger JSON (also accepted: inspan bulk where REF --ledger LEDGER)')
    sub.add_argument('--root', type=Path, help='read the sources below this folder instead of the index root (moved project, another checkout of the same files)')
    sub.add_argument('--project', dest='ledger_project', type=Path,
                     help='project whose ChangeSets and Nodes are read (default: the path stored in the ledger)')
    sub.add_argument('--out', type=Path, help='new result file; stdout then shows a summary')
    sub = bulks.add_parser('merge', help='join the other heads of a forked ledger chain into one new revision of LEDGER')
    sub.add_argument('ledger', type=Path, help='the ledger to continue (the newest revision of its branch)')
    sub.add_argument('others', nargs='+', type=Path, metavar='OTHER', help='the other heads (bulk status names them in ledger_forked)')
    sub.add_argument('--rename-conflicts', action='store_true',
                     help='give a batch of another head a new b_<n> ID when this ledger has a different batch with its ID')
    sub.add_argument('--out', type=Path, help='new ledger file; preserves every merged revision')


PARSERS = {'bulk': add_bulk}
# Read-only bulk results that can be long: an existing --out is refused first and stdout then carries a summary.
SUMMARIZED = frozenset({'inflight', 'split', 'where'})
LEDGER_WRITERS = frozenset({'ledger', 'batch', 'link', 'decide', 'rebase', 'merge'})


def read_section_ids(path):
    """Section IDs from --sections-file: a JSON array of IDs, a JSON object with `sectionIds` (a bulk split group), or
    one ID per line (blank lines and # comments skipped; whitespace also separates IDs)."""
    try:
        text = Path(path).expanduser().read_text(encoding='utf-8-sig')
    except (OSError, UnicodeDecodeError) as exc:
        raise CLIError('INVALID_ARGUMENT', f'cannot read --sections-file {path}: {exc}') from exc
    if text.lstrip().startswith(('[', '{')):
        try:
            value = json.loads(text)
        except ValueError as exc:
            raise CLIError('INVALID_ARGUMENT', f'--sections-file is not valid JSON: {exc}') from exc
        ids = value.get('sectionIds') if isinstance(value, dict) else value
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise CLIError('INVALID_ARGUMENT', '--sections-file JSON must be an array of section IDs or an object with sectionIds')
        return ids
    return [word for line in text.splitlines() for word in line.split('#', 1)[0].split()]


def replayed_batch(path, batch_id, index):
    """(sectionIds, priorityRefs) of a batch of another ledger made for the same index (--from-ledger)."""
    from ..intake.ledger import checked_ledger, index_match
    other = checked_ledger(load_object(path))
    if index_match(other, index) is None:
        raise CLIError('INDEX_MISMATCH', f'{path} was made for another section index than --index')
    batch = next((item for item in other['batches'] if item['batchId'] == batch_id), None)
    if batch is None:
        raise CLIError('UNKNOWN_BATCH', f'not in {path}: {batch_id}')
    return list(batch['sectionIds']), list(batch['priorityRefs'])


def ledger_hint(args, error):
    """The OutputError of a ledger-writing command whose --out exists, with why and what to write instead: a ledger file
    is never overwritten, its revisions form a chain (previousHash). Other output errors are returned unchanged."""
    if args.out is None or 'exists' not in str(error) or not args.out.expanduser().exists():
        return error
    revision = error.result.get('revision') if isinstance(error.result, dict) else None
    name = f'ledger-{revision}.json' if isinstance(revision, int) else 'a new file name'
    return OutputError(f'{error}. A ledger is never overwritten (there is no --replace): its revisions form a chain '
                       f'through previousHash. Write this revision to a new file, e.g. {name}', error.result)


def warn_forks(ledger, path):
    """Print ledger_not_newest / ledger_forked to stderr for a command that writes from `ledger`."""
    from ..intake.ledger import fork_warnings
    for warning in fork_warnings(ledger, path):
        print_json({'warning': {**warning, 'code': warning['code'].upper()}}, sys.stderr)


def ledger_written(result, data, path, batch_id=None, decided=None):
    """stdout of bulk batch/link/decide --out: the ledger's scalars (written_summary) and what this revision added."""
    summary = written_summary(result, data, path)
    batch = next((item for item in result.get('batches') or () if item.get('batchId') == batch_id), None)
    if batch is not None:
        summary['batch'] = {**{key: value for key, value in batch.items() if not isinstance(value, (list, dict))},
                            'sectionCount': len(batch.get('sectionIds') or ())}
    if decided is not None:
        summary['decided'] = decided
    return summary


def summary_extras(command, result):
    """What a SUMMARIZED --out summary adds to the scalars: counts of the lists left in the file."""
    if command == 'inflight':
        listed = [*result.get('batches', ()), *([result['mine']] if result.get('mine', {}).get('inFlight') else [])]
        mine = result.get('mine')
        return {'contested': sum(len(item.get('contested', ())) for item in listed),
                'contestedUpdates': sum(len(item.get('contestedUpdates', ())) for item in listed),
                'sharedSources': sum(len(item.get('sharedSources', ())) for item in listed),
                **({'mine': {key: value for key, value in mine.items() if not isinstance(value, (list, dict))}}
                   if mine else {})}
    if command == 'split':
        return {'groupCount': len(result.get('groups', ())), 'skipped': result.get('skipped')}
    return {}


def run(args):
    try:
        return _run(args)
    except OutputError as error:
        if args.bulk_command in LEDGER_WRITERS and getattr(args, 'ledger_command', 'init') == 'init':
            raise ledger_hint(args, error) from None
        raise


def git_ignored(folder):
    """The paths below `folder` its Git repository ignores (`git ls-files -o -i --exclude-standard --directory`,
    relative to `folder`, a folder ending with `/`, NFC as the walk compares them); empty outside a repository,
    when Git cannot tell, or when `folder` itself lies in an ignored folder (the folder asked for is scanned)."""
    import os
    from ..code.git_read import GitError, git_read
    from ..core.bulk_input import nfc_path
    try:
        result = git_read(folder, 'ls-files', '-z', '--others', '--ignored', '--exclude-standard', '--directory',
                          check=False)
    except (GitError, OSError):
        return frozenset()
    if result.returncode:
        return frozenset()
    return frozenset(nfc_path(os.fsdecode(item)) for item in result.stdout.split(b'\0') if item and item != b'./')


def _run(args):
    large = (args.command, args.bulk_command) in LARGE_OUTPUTS or args.bulk_command in SUMMARIZED
    if large:
        precheck_outputs((args.out, getattr(args, 'suggest_out', None)))

    if getattr(args, 'project', None) is not None:
        raise ValueError('input working documents do not select or initialize a project; omit --project')

    def indexed(path):
        """The section index, reading its sources below --root when given (bulk_input.with_root)."""
        from ..core.bulk_input import with_root
        index = load_object(path)
        return with_root(index, args.root) if getattr(args, 'root', None) is not None else index
    if args.bulk_command == 'scan':
        result = scan_folder(args.folder, max_files=args.max_files, ignored=git_ignored(args.folder))
    elif args.bulk_command == 'classify':
        catalog = load_object(args.catalog)
        actor, metadata = _decision_actor(args, project=args.ledger_project, reason=args.note)
        if args.rules_from is not None:
            if args.rule or args.file or args.classification or args.note:
                raise CLIError('INVALID_RULE', '--rules-from replays an earlier catalog on its own')
            result = replay_classification(catalog, load_object(args.rules_from), actor=actor, project=args.ledger_project)
        elif bool(args.rule) == bool(args.file):
            raise CLIError('INVALID_RULE', 'use either --rule ... or --file ... --as CLASS, not both or neither')
        elif args.rule:
            if args.classification or args.note and not args.ai:
                raise CLIError('INVALID_RULE', '--as and --note belong to --file; a rule carries its own class')
            result = classify_by_rules(catalog, args.rule, actor=actor, project=args.ledger_project, reason=args.note, **metadata)
        else:
            if not args.classification:
                raise CLIError('INVALID_RULE', '--file needs --as design|reference|exclude')
            result = classify_files(catalog, args.file, args.classification, actor=actor, note=args.note,
                                    project=args.ledger_project, **metadata)
    elif args.bulk_command == 'status':
        document = load_object(args.catalog)
        if document.get('kind') == 'ledger':
            if args.index is None:
                raise CLIError('INVALID_LEDGER', 'ledger status needs --index <section index>')
            result = ledger_status(document, indexed(args.index), project=args.ledger_project, summary=args.summary,
                                   ledger_path=args.catalog)
        elif args.index is not None or args.ledger_project is not None or args.summary or args.root is not None:
            raise CLIError('INVALID_CATALOG', '--index, --project, --summary and --root apply to a ledger, not a catalog')
        else:
            result = catalog_status(document)
    elif args.bulk_command == 'ledger' and args.ledger_command == 'latest':
        if args.no_skeleton:
            raise CLIError('INVALID_ARGUMENT', '--no-skeleton applies to ledger init')
        from ..intake.ledger import find_ledger
        if args.index is not None:
            raise CLIError('INVALID_ARGUMENT', 'bulk ledger latest takes no index; it finds the ledger and its index')
        result = find_ledger(args.ledger_project, cwd=Path.cwd())
        result = {'kind': 'ledger_latest', **result, 'notes': [
            'Read from the JSON files directly in <app>/design/, <app>/ and the current folder. found: the newest ledger '
            '(no other ledger names it in previousHash or mergedHashes) and its index; ambiguous: two or more heads (a '
            'forked chain: inspan bulk merge) or missing revisions.']}
    elif args.bulk_command == 'ledger':
        if args.index is None:
            raise CLIError('INVALID_ARGUMENT', 'bulk ledger init needs the section index')
        index = load_object(args.index)
        result = ledger_init(index, args.ledger_project, no_skeleton=args.no_skeleton)
        from ..intake.ledger_core import project_skeleton
        from ..core.bulk_input import from_scan
        sk = project_skeleton(args.ledger_project) if from_scan(index) else None
        if sk and index['catalogHash'] != sk.root.get('inventoryHash'):
            print_json({'warning': {'code': 'SKELETON_STALE', 'message': 'the scan index and skeleton use different inventories'}}, sys.stderr)
        from ..intake.ledger import project_root_warning
        mismatch = project_root_warning(index, args.ledger_project)
        if mismatch:  # not fatal: the ledger is written; status repeats it
            print_json({'warning': {**mismatch, 'code': mismatch['code'].upper()}}, sys.stderr)
    elif args.bulk_command == 'batch':
        ledger, index = load_object(args.ledger), indexed(args.index)
        sections, priority, batch_id = list(args.section), list(args.priority), args.batch_id
        if args.sections_file is not None:
            sections += read_section_ids(args.sections_file)
        if (args.from_ledger is None) != (args.from_batch is None):
            raise CLIError('INVALID_BATCH', '--from-ledger and --from-batch go together')
        if args.from_ledger is not None:
            if sections or args.group or args.paths:
                raise CLIError('INVALID_BATCH', '--from-ledger replays a batch on its own; leave out --section, --group, '
                                                '--path and --sections-file')
            sections, replayed_priority = replayed_batch(args.from_ledger, args.from_batch, index)
            priority = priority or replayed_priority
            batch_id = batch_id or args.from_batch
        if args.brief_out.suffix.casefold() in ('.md', '.markdown', '.txt'):
            print_json({'warning': {'code': 'BRIEF_IS_JSON', 'message': f'{args.brief_out} receives the batch brief as JSON; '
                                    'use --text-out for the section text alone'}}, sys.stderr)
        warn_forks(ledger, args.ledger)
        from ..intake.ledger_core import project_skeleton, recorded_store
        from ..core.bulk_input import from_scan
        if from_scan(index) and not ledger.get('noSkeleton') and project_skeleton(args.ledger_project or recorded_store(ledger)) is None:
            print_json({'warning': {'code': 'SKELETON_ABSENT', 'message': 'this ledger started before the skeleton step; write the skeleton (scanner --section survey), then later batches fill it'}}, sys.stderr)
        result, brief = make_batch(ledger, index, section_ids=sections,
                                   groups=args.group, priority_refs=priority, batch_id=batch_id,
                                   max_chars=args.max_chars, allow_rebatch=args.allow_rebatch,
                                   include_decided=args.include_decided, project=args.ledger_project, paths=args.paths,
                                   inventory=None if args.inventory is None else load_object(args.inventory))
        check_outputs((args.out, args.brief_out, args.text_out), None, result)
        data = None if args.out is None else encode_json(result)
        if args.out is not None:
            emit_output(args.out, data, None, result)
        emit_output(args.brief_out, encode_json(brief), None, result)
        if args.text_out is not None:
            emit_output(args.text_out, brief['text'].encode('utf-8'), None, result)
        text_output = {'textOutput': str(args.text_out.expanduser().absolute())} if args.text_out is not None else {}
        if args.out is not None:
            return {**ledger_written(result, data, args.out, batch_id=result['batches'][-1]['batchId']),
                    'briefOutput': str(args.brief_out.expanduser().absolute()), **text_output}, 0
        return result, 0
    elif args.bulk_command == 'link' and args.withdraw:
        ledger = load_object(args.ledger)
        warn_forks(ledger, args.ledger)
        result = withdraw_batch(ledger, args.batch_id, reason=args.reason, project=args.ledger_project)
    elif args.bulk_command == 'link':
        if args.reason is not None:
            raise CLIError('INVALID_ARGUMENT', '--reason goes with --withdraw')
        proposal = None if args.proposal or args.unlink else load_object(args.proposal_file)
        proposal_id = args.proposal if args.proposal else proposal.get('proposalId') if proposal is not None else None
        if not args.unlink and not isinstance(proposal_id, str):
            raise CLIError('INVALID_PROPOSAL_ID', 'the Proposal file has no proposalId')
        ledger = load_object(args.ledger)
        warn_forks(ledger, args.ledger)
        from ..core.ai_decisions import project_decider
        from ..intake.ledger_core import recorded_store
        decider = project_decider(args.ledger_project or recorded_store(ledger))
        if proposal is not None and decider != 'ai':
            from ..intake.ledger_records import question_drops
            batch = next((b for b in ledger['batches'] if b['batchId'] == args.batch_id), None)
            if batch:
                drops = question_drops(batch, proposal)
                for field, code in (('unanswered', 'QUESTION_DROPPED_UNANSWERED'), ('uncarried', 'LEDGER_DECISION_UNCARRIED')):
                    if drops[field]:
                        print_json({'warning': {'code': code, 'items': drops[field]}}, sys.stderr)
        result = link_batch(ledger, args.batch_id, proposal_id, proposal=proposal, project=args.ledger_project, decider=decider)
        from ..intake.ledger_records import skeleton_link_warnings
        for warning in skeleton_link_warnings(ledger, args.batch_id, proposal, args.ledger_project or recorded_store(ledger)):
            print_json({'warning': warning}, sys.stderr)
    elif args.bulk_command == 'drift':
        result = bulk_drift(load_object(args.ledger), indexed(args.index), project=args.ledger_project)
        check_outputs((args.out, args.suggest_out if result['suggestedProposal'] is not None else None), None, result)
        if args.suggest_out is not None and result['suggestedProposal'] is not None:
            emit_output(args.suggest_out, encode_json(result['suggestedProposal']), None, result)
            result['suggestionOutput'] = str(args.suggest_out)
        if args.out is not None:
            emit_output(args.out, encode_json(result), None, result)
        return result, 1 if args.fail_on == 'warning' and result['counts']['warning'] else 0
    elif args.bulk_command == 'rebase':
        ledger = load_object(args.ledger)
        warn_forks(ledger, args.ledger)
        rebased = rebase_ledger(ledger, load_object(args.index), load_object(args.new_index), project=args.ledger_project)
        result = rebased['ledger']
        for warning in rebased['warnings']:  # changed sections and a new root are on stderr with or without --out
            print_json({'warning': {**warning, 'code': warning['code'].upper()}}, sys.stderr)
        if args.out is None:
            # Like batch/link/decide, stdout is the new ledger; the dropped IDs go to stderr.
            if rebased['droppedSectionIds']:
                print_json({'warning': {'code': 'SECTIONS_DROPPED', 'droppedSectionIds': rebased['droppedSectionIds'],
                                        'message': rebased['notes'][0]}}, sys.stderr)
            return result, 0
        emit_output(args.out, encode_json(result), None, result)
        return {**rebased, 'ledger': {'revision': result['revision'], 'indexHash': result['indexHash']}}, 0
    elif args.bulk_command == 'inflight':
        from ..intake.ledger import inflight_batches, merge_ledgers
        ledger = load_object(args.ledger)
        joined = None
        if args.with_ledger:
            ledger, joined = merge_ledgers(ledger, [load_object(path) for path in args.with_ledger], rename_conflicts=True,
                                           lenient=True)
        from ..intake.ledger_core import project_skeleton, recorded_store
        sk = project_skeleton(args.ledger_project or recorded_store(ledger))
        result = inflight_batches(ledger, load_object(args.index), project=args.ledger_project, skeleton=sk,
                                  paths=args.paths, exclude=args.exclude_batch, ledger_path=args.ledger)
        if joined is not None:
            result['withLedgers'] = {'paths': [str(path) for path in args.with_ledger], 'renamed': joined['renamed'],
                                     'conflicts': joined['conflicts'],
                                     'decidedAcrossBatches': joined['decidedAcrossBatches']}
            result['notes'].append('withLedgers: the batches of the named heads are read as bulk merge would join them '
                                   '(nothing is written); renamed maps <head hash>:<batch> to the ID used here. conflicts '
                                   "lists what bulk merge would refuse (BATCH_CONFLICT, PROPOSAL_ALREADY_LINKED, "
                                   "DECISION_CONFLICT); this ledger's copy is read for those. decidedAcrossBatches lists "
                                   'sections one branch decided while the other batched them. Merge the chain (inspan '
                                   'bulk merge) before the next write.')
    elif args.bulk_command == 'split':
        from ..intake.ledger import split_batches
        sections = list(args.section) + (read_section_ids(args.sections_file) if args.sections_file is not None else [])
        result = split_batches(load_object(args.ledger), indexed(args.index), section_ids=sections, groups=args.group,
                               paths=args.paths, max_chars=args.max_chars, include_batched=args.include_batched,
                               include_decided=args.include_decided)
    elif args.bulk_command == 'decide':
        if not args.section_ids and not args.files:
            raise CLIError('INVALID_DECISION', 'name at least one SECTION_ID or --file PATH')
        ledger = load_object(args.ledger)
        warn_forks(ledger, args.ledger)
        from ..intake.ledger_core import recorded_store
        actor, metadata = _decision_actor(args, project=args.ledger_project or recorded_store(ledger), reason=args.reason)
        decided = -len(ledger.get('decisions') or ())
        result = decide_many(ledger, load_object(args.index), args.section_ids, args.state,
                             files=args.files, reason=args.reason, actor=actor, project=args.ledger_project, **metadata)
        decided += len(result['decisions'])
    elif args.bulk_command == 'where':
        if args.ref is None and args.ledger is None:
            raise CLIError('INVALID_LEDGER', 'name the ledger: inspan bulk where LEDGER REF --index INDEX')
        if args.ref is not None and args.ledger is not None:
            raise CLIError('INVALID_LEDGER', 'give the ledger once: inspan bulk where LEDGER REF, or REF --ledger LEDGER')
        ledger, ref = (args.ledger, args.first) if args.ref is None else (Path(args.first), args.ref)
        result = bulk_where(load_object(ledger), indexed(args.index), ref, project=args.ledger_project)
    elif args.bulk_command == 'merge':
        from ..intake.ledger import merge_ledgers
        result, merged = merge_ledgers(load_object(args.ledger), [load_object(path) for path in args.others],
                                       rename_conflicts=args.rename_conflicts)
        if merged['decidedAcrossBatches']:
            print_json({'warning': {'code': 'DECIDED_ACROSS_BATCHES', 'sections': merged['decidedAcrossBatches'][:100],
                                    'message': 'one branch decided these sections while the other batched them; both stay in '
                                               'the merged ledger. Check bulk status '
                                               '(decision_after_batch) and decide again or withdraw the batch'}}, sys.stderr)
        if args.out is not None:
            data = encode_json(result)
            emit_output(args.out, data, None, result)
            return {**ledger_written(result, data, args.out), 'merged': merged}, 0
        print_json({'warning': {'code': 'MERGED', 'merged': merged,
                                'message': 'stdout is the merged ledger; pass --out to write it'}}, sys.stderr)
        return result, 0
    elif args.bulk_command == 'map':
        result = source_map(load_object(args.ledger), load_object(args.index), project=args.ledger_project, file=args.file)
        if args.format != 'json':
            text = render_source_map(result, args.format, args.lang)['content']
            if args.out is not None:
                # Like render/report --out: the document goes to the file, stdout gets JSON metadata.
                data = text.encode('utf-8')
                emit_output(args.out, data, None, result)
                return {**written_summary(result, data, args.out), 'format': args.format, 'lang': args.lang}, 0
            return text, 0
    elif args.bulk_command == 'index':
        result = build_index(load_object(args.catalog))
    elif args.bulk_command == 'sections':
        result = list_sections(load_object(args.index), file=args.file, leaf_only=args.leaf, group=args.group, paths=args.paths)
    else:
        result = section_text(indexed(args.index), args.section_id)
        if args.format == 'markdown':
            text = result['text'].rstrip('\n') + '\n'
            if args.out is not None:
                emit_output(args.out, text.encode('utf-8'), None, text)  # a failed write still prints the markdown
            return text, 0
    if args.out is not None:
        data = encode_json(result)
        emit_output(args.out, data, None, result)
        if large:
            omit = STATUS_OMITS if args.bulk_command == 'status' else None
            return {**written_summary(result, data, args.out, omit), **summary_extras(args.bulk_command, result)}, 0
        if args.bulk_command == 'link':
            return ledger_written(result, data, args.out, batch_id=args.batch_id), 0
        if args.bulk_command == 'decide':
            return ledger_written(result, data, args.out, decided=decided), 0
    return result, 0


def _decision_actor(args, *, project, reason):
    from ..core.ai_decisions import project_decider, normalize_actor, evidence_items, decision_text
    from ..core.project import find_project
    if args.ai:
        if args.actor:
            raise CLIError('INVALID_INPUT', '--ai and --actor cannot be combined')
        if project is None:
            raise CLIError('INVALID_INPUT', '--ai classify requires --project')
        if project_decider(find_project(project)) != 'ai':
            raise CLIError('AI_DECIDES_OFF', '--ai requires AI decision mode')
        decision_text(reason, '--note' if args.bulk_command == 'classify' else '--reason')
        if args.bulk_command == 'classify' and args.rules_from:
            raise CLIError('INVALID_INPUT', '--ai cannot replay prior classifications; replay preserves their attribution')
        return normalize_actor(args.ai), {'via': 'ai_decision', 'evidence': evidence_items(args.evidence)}
    if args.evidence:
        raise CLIError('INVALID_INPUT', '--evidence requires --ai')
    if not args.actor:
        raise CLIError('INVALID_INPUT', 'supply --actor or --ai')
    if project is not None and project_decider(find_project(project)) == 'ai' and not _interactive():
        raise CLIError('NON_INTERACTIVE_APPROVAL', 'a person decision under AI decision mode requires an interactive terminal')
    return args.actor, {}
