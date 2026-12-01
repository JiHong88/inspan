"""Human-only audit sampling and verdicts at an interactive terminal."""
from collections import Counter
from pathlib import Path
import shlex
import sys

from . import apply as cli_apply
from .common import CLIError, load_object
from ..core import migration, migration_audit
from ..core.apply_engine import check_documents
from ..core.history import HistoryQuery
from ..core.model_store import project_access, read_snapshot
from ..core.project import find_project


def add_audit(commands, project):
    parser = commands.add_parser('audit', parents=[project], help='a person samples scan Nodes and records audit verdicts at a terminal')
    subs = parser.add_subparsers(dest='audit_command', required=True)
    start = subs.add_parser('start', parents=[project], help='draw a reproducible, stratified sample of scan-origin Nodes')
    start.add_argument('--seed', required=True)
    start.add_argument('--inventory', type=Path)
    record = subs.add_parser('record', parents=[project], help='record a pass or fail for one sampled Node')
    record.add_argument('node')
    record.add_argument('--verdict', required=True, choices=('pass', 'fail'))
    record.add_argument('--note')
    for command in (start, record):
        actor = command.add_mutually_exclusive_group(required=True)
        actor.add_argument('--by', help='the person auditing at this terminal')
        actor.add_argument('--ai', help='AI actor; requires full AI approval scope')
        command.add_argument('--reason', help='why the AI makes this audit decision')
        command.add_argument('--evidence', nargs=2, action='append', metavar=('REFERENCE', 'DESCRIPTION'))


PARSERS = {'audit': add_audit}


def _confirm(lines, token):
    sys.stderr.write('\n'.join([*lines, f"Type '{token}' to confirm; anything else aborts: "]))
    sys.stderr.flush()
    if sys.stdin.readline().strip() != token:
        raise CLIError('REVIEW_NOT_CONFIRMED', f"auditing requires typing '{token}'; nothing was recorded")


def run(args):
    from ..core.ai_decisions import normalize_actor, project_ai_scope
    ai = normalize_actor(args.ai) if getattr(args, 'ai', None) else None
    if not ai and not cli_apply.interactive():
        command = ['inspan', 'audit', args.audit_command]
        raise CLIError('NON_INTERACTIVE_REVIEW', "auditing is the person's: ask them to run " + shlex.join(command) + ' in their own terminal')
    by = None if ai else migration_audit._person(args.by)
    project = find_project(getattr(args, 'project', None))
    if ai and project_ai_scope(project) != 'all':
        raise CLIError('AI_NOT_DECIDABLE', 'an AI audit requires effective approval.aiScope all')
    decision = {'ai': ai, 'reason': getattr(args, 'reason', None), 'evidence': getattr(args, 'evidence', None)}
    if args.audit_command == 'start':
        inventory = load_object(args.inventory) if args.inventory is not None else None
        preview = migration_audit.preview(project, args.seed, inventory=inventory)
        size = len(preview['sample'])
        strata = Counter(item['stratum'] for item in preview['sample'])
        if not ai:
            _confirm([f'Audit {size} Nodes from {preview["population"]} scan-origin Nodes:',
                  *[f'  {name}: {count}' for name, count in sorted(strata.items())]], f'yes {size}')
        record = migration_audit.start(project, args.seed, by=by, inventory=inventory,
                                       expect=[item['nodeId'] for item in preview['sample']], **decision)
        with project_access(project, mode='read') as root:
            query, _ = check_documents(read_snapshot(root))
            sample = [{key: item[key] for key in ('nodeId', 'layer', 'basis', 'flags')} |
                      {'key': query.nodes.get(item['nodeId'], {}).get('key')} for item in record['sample']]
        warnings = [] if inventory is not None else [{'code': 'AUDIT_WEIGHT_UNCHECKED', 'message': 'pass --inventory to check the explicit_unsupported sample weight'}]
        return {'kind': 'audit_start_result', 'status': 'started',
                'audit': {'id': record['id'], 'seed': record['seed'], 'size': size, 'population': record['population'],
                          'headChangeSetId': record['headChangeSetId']},
                'sample': sample, 'warnings': warnings, 'next': ('inspan audit record <KEY> --verdict <pass|fail> '
                 + ('--ai ai:<name> --reason <why> --evidence <reference> <description>' if ai else '--by <your name>'))}, 0
    with project_access(project, mode='read') as root:
        query, _ = check_documents(read_snapshot(root))
        current = migration_audit.active(migration_audit.records(root))
        if current is None:
            raise CLIError('AUDIT_NOT_STARTED', 'start the audit before recording a verdict: inspan audit start --seed <seed> --by <your name>')
        node = next((node for node in query.nodes.values() if args.node in (node['id'], node.get('key'))), None)
        key = node['id'] if node else args.node
        if not any(item.get('nodeId') == key for item in current['sample']):
            raise CLIError('AUDIT_NOT_SAMPLED', f'{args.node} is not in the active audit sample')
        shown = (node.get('key') or node['id']) + ' ' + node['title'] if node else args.node
    if not ai:
        _confirm([f'{shown}: {args.verdict}'], f'yes {args.verdict}')
    record = migration_audit.record(project, args.node, args.verdict, by=by, note=args.note, **decision)
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        query, _ = check_documents(snapshot)
        state = migration_audit.state(root, query, HistoryQuery(root), migration.effective(root, snapshot))
    failure = next((item for item in state['failed'] if item['nodeId'] == record['nodeId']), None)
    warnings = [{'code': 'AUDIT_SAMPLE_CHANGED', 'message': 'the sample Node was edited or deleted; this recorded verdict counts as fail'}] if failure and failure['reason'] != 'verdict' else []
    return {'kind': 'audit_record_result', 'status': 'recorded', 'record': record,
            'effective': 'fail' if failure else args.verdict, 'judged': state['judged'], 'fails': state['fails'],
            'unjudged': len(state['unjudged']), 'warnings': warnings}, 0
