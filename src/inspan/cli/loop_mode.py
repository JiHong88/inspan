"""`inspan config loop-mode on|off|status` and `inspan config ai-decides on|off|status`: turn deferred review (config
approval.deferReview) or AI decision mode (config approval.decider ai) on or off, or read its state.

on and off are one update_config change each: compiled, prepared and shown, then approved by the person at this
terminal (name and `yes <hash8>`, approvedVia interactive_tty) and applied. A Config change is evaluated over every
layer (an L0 strict project always asks), and turning protection down is a destructive_change
(approval.weakens_approval), so the person's approval is asked every time. A shell that is not a terminal (a host
AI's) is refused, and --non-interactive does not exist here. Turning loop mode on or wider, or the decider to ai, is
also terminal-only in Apply whatever the policy says (approvalRequirement.humanTerminal, approval.terminal_settings)
and is no AI's to decide (a Config operation). `_policy_change` does both.
"""
import os
import shlex
import sys

from . import apply as cli_apply
from .common import CLIError, encode_json, write_output_bytes
from ..core.apply_engine import apply_changeset, prepare_apply
from ..core.approval import DEFER_MAX_OPEN
from ..core.change_review import deferred_queue
from ..core.model_store import StoreError
from ..core.proposal_compiler import compile_proposal
from ..core.query import ModelQuery

WARNING = ("loop mode: a change that would wait for a person's approval is applied at once and waits in the review "
           "queue instead (inspan change-review, inspan gui); strict layers, Config, split/merge, repair, a full "
           "queue and, under destructive block, a destructive change or a changed rule still wait for approval")


def loop_status(project):
    """{loopMode: on|off, deferReview, open, maxOpen}: the setting and the open deferred ChangeSets."""
    queue = deferred_queue(project)
    config = ModelQuery(project).config
    return {'kind': 'loop_mode', 'loopMode': 'on' if queue['enabled'] else 'off',
            'deferReview': config['approval'].get('deferReview'), 'open': queue['open'], 'maxOpen': queue['maxOpen']}


def _wanted(args):
    """The approval.deferReview `on` writes: maxOpen and destructive only when given."""
    value = {}
    if args.max_open is not None:
        if not 1 <= args.max_open <= 500:
            raise ValueError('--max-open must be 1..500')
        value['maxOpen'] = args.max_open
    if args.destructive is not None:
        value['destructive'] = args.destructive
    return value


def _files(project, label):
    """design/<label>[-N].prepared.json and .approval.json: the first pair whose names are both free."""
    folder = project.parent / 'design'
    for number in range(1, 1000):
        stem = label if number == 1 else f'{label}-{number}'
        prepared, approval = folder / f'{stem}.prepared.json', folder / f'{stem}.approval.json'
        if not os.path.lexists(prepared) and not os.path.lexists(approval):
            return prepared, approval
    raise CLIError('OUTPUT_WRITE_FAILED', f'no free {label} file name in {folder}')


def _terminal(label, state):
    """A policy change is the person's, approved at their own terminal: refused in any other shell."""
    if not cli_apply.interactive():
        raise CLIError('NON_INTERACTIVE_APPROVAL',
                       f'config {label} {state} changes the {"code-migration setting" if label == "migration" else "approval policy"}, so a person approves it at their own '
                       'terminal: ' + cli_apply.no_terminal() + ', so nothing was changed; ask the person to run '
                       + shlex.join(['inspan', 'config', label, state]) + ' in their own terminal')


def _policy_change(project, path, target, label, state, warning=None, *, what, extra_changes=()):
    """One update_config change of the approval setting at `path` (/approval/<name>) to `target` (None removes it):
    compiled, prepared (design/<label>[-N].prepared.json), approved by the person at this terminal (name and
    `yes <hash8>`, approvedVia interactive_tty, design/<label>[-N].approval.json) and applied. Returns
    (changeSetId, transactionId, files)."""
    config = ModelQuery(project).config
    current = _current(config, path)
    change = ({'op': 'remove', 'path': path} if target is None else
              {'op': 'replace' if current is not None else 'add', 'path': path, 'value': target})
    slug = label.replace('-', '_')
    proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal',
                'proposalId': f'prop_{slug}_{state}_{config["revision"]}', 'status': 'ready',
                'summary': f'Turn {what} {state}', 'questions': [],
                'operations': [{'opId': f'op_{slug}', 'action': 'update_config', 'basis': 'user_explicit',
                                'reason': f'The person turns {what.split(" (")[0]} {state} (inspan config {label})',
                                'expectedRevision': config['revision'], 'changes': [change, *extra_changes]}]}
    changeset, _ = compile_proposal(proposal, project)
    prepared = prepare_apply(project, changeset)
    prepared_path, approval_path = _files(project, label)
    try:
        prepared_path.parent.mkdir(exist_ok=True)
        write_output_bytes(prepared_path, encode_json(prepared), project)
    except (OSError, StoreError) as exc:
        raise CLIError('OUTPUT_WRITE_FAILED', f'{exc}; nothing was changed') from exc
    if warning:
        sys.stderr.write(warning + '\n')
    approver = cli_apply.ask_approver(cli_apply.git_user_name(project.parent))
    record = cli_apply.approve_request(prepared, prepared_path, by=approver, non_interactive=False, project=project)
    try:
        write_output_bytes(approval_path, encode_json(record), project)
    except (OSError, StoreError) as exc:
        raise CLIError('OUTPUT_WRITE_FAILED', f'{exc}; nothing was changed') from exc
    applied = apply_changeset(project, prepared, record)
    if applied['status'] != 'applied':
        raise CLIError('APPLY_FAILED', f'the {label} change was not applied ({applied["status"]}); '
                                       f'{prepared_path} and {approval_path} stay')
    return applied['changeSetId'], applied['transactionId'], {'prepared': str(prepared_path),
                                                               'approval': str(approval_path)}


def run_loop_mode(args, project):
    if getattr(args, 'scope', None) is not None and (getattr(args, 'setting', None) != 'ai-decides' or args.loop_mode != 'on'):
        raise ValueError('--scope goes with config ai-decides on')
    if getattr(args, 'setting', None) == 'migration':
        return run_migration(args, project)
    if getattr(args, 'legacy_roots', None):
        raise ValueError('--legacy-root goes with config migration on')
    if getattr(args, 'setting', None) == 'ai-decides':
        return run_ai_decides(args, project)
    if args.loop_mode in (None, 'status'):
        if args.max_open is not None or args.destructive is not None:
            raise ValueError('--max-open and --destructive go with config loop-mode on')
        return loop_status(project)
    if args.loop_mode == 'off' and (args.max_open is not None or args.destructive is not None):
        raise ValueError('--max-open and --destructive go with config loop-mode on')
    _terminal('loop-mode', args.loop_mode)
    config = ModelQuery(project).config
    current = config['approval'].get('deferReview')
    target = None
    if args.loop_mode == 'on':
        # Options given change only themselves; a new setting starts from DEFER_MAX_OPEN with destructive block.
        target = {**(current if current is not None else {'maxOpen': DEFER_MAX_OPEN, 'destructive': 'block'}),
                  **_wanted(args)}
    if current == target:
        return {**loop_status(project), 'status': 'unchanged'}
    change_id, transaction_id, files = _policy_change(project, '/approval/deferReview', target, 'loop-mode',
                                                      args.loop_mode, WARNING if args.loop_mode == 'on' else None,
                                                      what='loop mode (deferred review)')
    found = ModelQuery(project).config['approval'].get('deferReview')  # as written, like loop_status
    return {'kind': 'loop_mode_result', 'status': 'applied', 'loopMode': 'off' if found is None else 'on',
            'deferReview': found, 'changeSetId': change_id, 'transactionId': transaction_id, 'files': files}


AI_WARNING = ("AI decision mode: what the approval policy leaves to a person is decided by an AI under an ai:<name> "
              "with its reason and evidence (decidable approvals, deferred reviews, conflicts, ledger questions, "
              "strict-layer impact judgements and suggested Edges); Config changes, repairs, external_deploy, "
              "schema_migration, erasures, changes of values marked important and "
              "incomplete classifications stay yours. Every AI decision is listed by "
              "inspan decisions and open-items decisions; override one with its rollback or a new review, and turn the "
              "mode off with inspan config ai-decides off")


def run_ai_decides(args, project):
    """`config ai-decides on|off|status`: approval.decider ai (on) or absent (off), a person's change at their own
    terminal like loop-mode; status reads the setting, what Core counts (effective) and the decidable sets."""
    from ..core.ai_decisions import configured_decider, decider_status, project_ai_scope
    if args.max_open is not None or args.destructive is not None:
        raise ValueError('--max-open and --destructive go with config loop-mode on')
    if args.loop_mode in (None, 'status'):
        return decider_status(project)
    _terminal('ai-decides', args.loop_mode)
    config = ModelQuery(project).config
    current = configured_decider(config)
    wanted = 'ai' if args.loop_mode == 'on' else 'person'
    old_scope = config['approval'].get('aiScope', 'standard')
    scope = getattr(args, 'scope', None) or project_ai_scope(project)
    if current == wanted and (wanted != 'ai' or scope == old_scope):
        return {**decider_status(project), 'status': 'unchanged'}
    scope_changes = []
    if wanted == 'ai' and (getattr(args, 'scope', None) is not None or scope != old_scope):
        scope_changes = [{'op': 'replace' if 'aiScope' in config['approval'] else 'add',
                          'path': '/approval/aiScope', 'value': scope}]
    elif wanted != 'ai' and 'aiScope' in config['approval']:
        scope_changes = [{'op': 'remove', 'path': '/approval/aiScope'}]
    warning = ("Full AI approval scope: the AI may approve important values, Config, repairs, erasure, restructuring, "
               "scan and audit decisions with its own actor, reason and evidence. Human acknowledgements remain "
               "human records. Inspect inspan decisions and turn the mode off with inspan config ai-decides off."
               if scope == 'all' else AI_WARNING)
    change_id, transaction_id, files = _policy_change(project, '/approval/decider', 'ai' if wanted == 'ai' else None,
                                                      'ai-decides', args.loop_mode,
                                                      warning if wanted == 'ai' else None,
                                                      what='AI decision mode (approval.decider ai)', extra_changes=scope_changes)
    return {**decider_status(project), 'kind': 'ai_decides_result', 'status': 'applied', 'changeSetId': change_id,
            'transactionId': transaction_id, 'files': files}


def _current(config, path):
    value = config
    for token in path.split('/')[1:]:
        value = value.get(token.replace('~1', '/').replace('~0', '~')) if isinstance(value, dict) else None
    return value


MIGRATION_WARNING = ("migration: open-items gains the migration category and the cutover gate "
                     "(inspan open-items --fail-on cutover); design lag of names only legacy code had moves to "
                     "migration until the slot is migrated; inspan audit start fixes the human audit sample")


def root_problems(app_root, roots):
    from pathlib import Path
    from ..code.scanner import THIRD_PARTY_FOLDERS, in_migration_folder
    app_root = Path(app_root).resolve()
    errors, warnings = [], []
    for root in roots:
        path = app_root / root
        if not path.is_dir():
            errors.append(f'legacy root is not an existing folder: {root}')
        if any((app_root.joinpath(*path.relative_to(app_root).parts[:i])).is_symlink() for i in range(1, len(path.relative_to(app_root).parts) + 1)):
            errors.append(f'legacy root contains a symbolic link: {root}')
        if not path.resolve().is_relative_to(app_root):
            errors.append(f'legacy root is outside the application: {root}')
        parts = root.rstrip('/').split('/')
        if any(part in THIRD_PARTY_FOLDERS or part.startswith('.') for part in parts) or in_migration_folder(root + 'file.py'):
            warnings.append({'code': 'MIGRATION_ROOT_EXCLUDED', 'path': root,
                             'message': 'design lag does not read this folder (third-party, hidden or database migrations)'})
    for i, root in enumerate(roots):
        for other in roots[i + 1:]:
            if root.startswith(other) or other.startswith(root):
                errors.append(f'legacy roots overlap: {root} and {other}')
    return errors, warnings


def migration_status(project):
    from collections import Counter
    from ..core import migration
    from ..core.model_store import project_access, read_snapshot
    with project_access(project, mode='read') as root:
        snapshot = read_snapshot(root)
        query = ModelQuery.from_snapshot(snapshot)
        current, counted = migration.configured(query.config), migration.effective(root, snapshot)
        progress = migration.slot_progress(query, counted['legacyRoots']) if counted else {}
        counts = Counter(item['progress'] for item in progress.values())
        return {'kind': 'migration', 'configured': current is not None, 'effective': counted is not None,
                'migration': current, 'slots': {name: counts[name] for name in migration.PROGRESS}}


def run_migration(args, project):
    from copy import deepcopy
    from ..core.migration import DEFAULT_GATE, configured, normalize_root
    if getattr(args, 'max_open', None) is not None or getattr(args, 'destructive', None) is not None:
        raise ValueError('--max-open and --destructive go with config loop-mode on')
    state = args.loop_mode or 'status'
    if state != 'on' and getattr(args, 'legacy_roots', None):
        raise ValueError('--legacy-root goes with config migration on')
    if state == 'status':
        return migration_status(project)
    _terminal('migration', state)
    current = configured(ModelQuery(project).config)
    warnings, target = [], None
    if state == 'on':
        if not getattr(args, 'legacy_roots', None):
            raise ValueError('--legacy-root is required')
        roots = [normalize_root(value) for value in args.legacy_roots]
        errors, warnings = root_problems(project.parent, roots)
        if errors:
            raise ValueError('; '.join(errors))
        target = {**(current or {'gate': deepcopy(DEFAULT_GATE)}), 'legacyRoots': roots}
    if current == target:
        return {**migration_status(project), 'kind': 'migration_result', 'status': 'unchanged', 'warnings': warnings}
    change, transaction, files = _policy_change(project, '/migration', target, 'migration', state,
                                               MIGRATION_WARNING if state == 'on' else None,
                                               what='code migration (config migration)')
    return {'kind': 'migration_result', 'status': 'applied', 'migration': target,
            'changeSetId': change, 'transactionId': transaction, 'files': files, 'warnings': warnings}
