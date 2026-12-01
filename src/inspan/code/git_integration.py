"""Append-only associations between committed Core history and local Git commits.

A link is an attributed association, not model approval or implementation proof.
Existing ChangeSets and journals are never edited by this module. A ChangeSet's links are read in
record_order's order (recordedAt, then record id).
"""
from copy import deepcopy
from pathlib import PurePosixPath
import re
import uuid

from ..core.apply_engine import load_manifest, unpack
from ..core.resources import SCHEMA_VERSION, bundled_validator, schema_messages
from .git_read import GitError, history_evidence, lock_tracked, repository_context, repository_layout, resolve_commit, worktree_status
from ..core.history import HistoryQuery
from ..core.model_store import atomic_write, decode_json, document_hash, encode_json, project_access, safe_path, StoreError
from ..core.record_order import ordered, recorded_at


def _identifier(change_id):
    if not isinstance(change_id, str) or not re.fullmatch(r'chg_[A-Za-z0-9_-]{3,64}', change_id):
        raise GitError('INVALID_GIT_LINK', 'invalid ChangeSet ID')


def _validate(value, part):
    messages = schema_messages(bundled_validator('git-link.schema.json', part), value)
    if messages:
        raise GitError('INVALID_GIT_LINK', '; '.join(messages))


def _association(request):
    return (request['basis']['transactionId'], request['commitOid'],
            request['repository']['objectFormat'], request['repository']['projectPath'])


def _records(root, change_id):
    _identifier(change_id)
    for relative in ('git-links', f'git-links/{change_id}'):
        folder = safe_path(root, relative)
        if folder.exists() and not folder.is_dir():
            raise GitError('INVALID_GIT_LINK', 'Git link history must be a directory')
    records = []
    for path in sorted(folder.glob('*.json')):
        record = decode_json(safe_path(root, path.relative_to(root)).read_bytes())
        _validate(record, 'record')
        if path.name != record['id'] + '.json' or record['request']['changeSetId'] != change_id:
            raise GitError('INVALID_GIT_LINK', f'Git link record does not match its file: {path.name}')
        records.append(record)
    return ordered(records)


def git_link_records(root, change_set_id):
    """Stored records only, oldest first; runs no Git and makes no freshness claim."""
    return deepcopy(_records(root, change_set_id))


def _core_basis(root, change_id, history=None):
    # History owns completion/approval/journal consistency checks. Do not infer
    # completion merely from a ChangeSet status string or an existing file.
    committed = (history or HistoryQuery(root)).committed_snapshot(change_id)
    manifest = load_manifest(root, committed['transactionId'])
    item = next(item for item in manifest['files'] if item['path'].startswith('changes/'))
    return {'transactionId': committed['transactionId']}, item['path'], unpack(item['after']), committed['changeSet']


def _evidence(repo, context, oid, core):
    _, path, raw, change = core
    path = (PurePosixPath(context['projectPath']) / path).as_posix()
    return history_evidence(repo, oid, context['objectFormat'], path, raw, erased=bool(change.get('erasedNodeIds')))


def get_git_status(project):
    """Inspection only: every Git failure is a structured not_available result."""
    with project_access(project, mode='read') as root:
        try:
            layout = repository_layout(root)
            repo, context = repository_context(root, layout)
            tracked = lock_tracked(layout)
            working = worktree_status(repo)
            return {'status': 'available', 'repositoryRoot': str(repo), **context,
                    'headState': 'unborn' if context['head'] is None else 'branch' if context['branch'] else 'detached',
                    'repositoryRootIsAncestor': PurePosixPath(context['projectPath']).parent != PurePosixPath('.'),
                    'lockTracked': tracked, 'workingTree': working}
        except GitError as exc:
            return {'status': 'not_available', 'error': exc.as_dict()}


def record_git_link(project, change_set_id, commit='HEAD', *, actor):
    """Associate a completed ChangeSet with one existing commit and append the record. Actor is supplied, not
    authenticated. A commit already linked to this transaction returns its original record (`already_recorded`)."""
    _identifier(change_set_id)
    with project_access(project) as root:
        records = _records(root, change_set_id)
        core = _core_basis(root, change_set_id)
        repo, context = _location(repository_layout(root))
        oid = resolve_commit(repo, commit, context['objectFormat'])
        request = {'schemaVersion': SCHEMA_VERSION, 'changeSetId': change_set_id, 'basis': core[0],
                   'repository': context, 'commitOid': oid, 'actor': actor,
                   'history': _evidence(repo, context, oid, core),
                   'expectedPreviousRecordId': records[-1]['id'] if records else None}
        _validate(request, 'request')  # the caller's actor and Git's own values, as a stored record holds them
        # Linking again must not create a second copy of the same association: the original attribution and
        # evidence stay as recorded.
        for existing in records:
            if _association(existing['request']) == _association(request):
                return {'status': 'already_recorded', 'record': deepcopy(existing)}
        record = {'schemaVersion': SCHEMA_VERSION, 'id': 'gl_' + uuid.uuid4().hex, 'recordedAt': recorded_at(records),
                  'request': request, 'requestHash': document_hash(request)}
        atomic_write(safe_path(root, f'git-links/{change_set_id}/{record["id"]}.json'), encode_json(record))
        return {'status': 'recorded', 'record': deepcopy(record)}


def _location(layout):
    """(repository root, the `repository` a link stores: project path and object format)."""
    return layout['repo'], {key: layout[key] for key in ('projectPath', 'objectFormat')}


def _repository(root):
    try:
        return (*_location(repository_layout(root)), None)
    except GitError as exc:
        return None, None, exc.code


def _links(root, history, change_set_id, repository):
    repo, context, unavailable = repository
    records = _records(root, change_set_id)
    core = _core_basis(root, change_set_id, history)
    items = []
    for record in records:
        request = record['request']
        current = {'basis': 'matched' if request['basis'] == core[0] else 'mismatch',
                   'commit': 'not_available', 'history': {'status': 'not_available', 'reason': unavailable},
                   'implementation': 'not_checked'}
        if context:
            if context != request['repository']:
                current['history']['reason'] = 'repository_context_mismatch'
            elif request['basis']['transactionId'] != core[0]['transactionId']:
                current['history']['reason'] = 'transaction_mismatch'
            else:
                try:
                    oid = resolve_commit(repo, request['commitOid'], context['objectFormat'])
                    current['commit'] = 'available'
                    current['history'] = _evidence(repo, context, oid, core)
                except GitError as exc:
                    current['history']['reason'] = exc.code
        items.append({'record': record, 'current': current})
    return {'changeSetId': change_set_id, 'items': items,
            'legacyGitCommits': {'status': 'unverified', 'values': core[3].get('gitCommits', [])},
            'implementation': 'not_checked'}


def get_git_links(project, change_set_id):
    _identifier(change_set_id)
    with project_access(project, mode='read') as root:
        return _links(root, HistoryQuery(root), change_set_id, _repository(root))


def summarize_git_links(links):
    """One line per record for trace/log consumers; the full record stays in `git links`."""
    return [{'recordId': item['record']['id'], 'changeSetId': item['record']['request']['changeSetId'],
             'commitOid': item['record']['request']['commitOid'], 'actor': item['record']['request']['actor'],
             'recordedAt': item['record']['recordedAt'],
             'current': {'basis': item['current']['basis'], 'commit': item['current']['commit'],
                         'history': item['current']['history']['status'],
                         'implementation': item['current']['implementation']}}
            for item in links['items']]


def get_node_git_links(project, node_id):
    """Node -> committed ChangeSets that touched it -> their recorded links.

    Impact-only associations are listed with their roles so a consumer can tell
    a direct edit from a recorded impact. Nothing here verifies implementation.
    """
    with project_access(project, mode='read') as root:
        history = HistoryQuery(root)
        repository = _repository(root)
        change_sets, offset = [], 0
        while True:
            page = history.list_changes(node_id=node_id, limit=100, offset=offset)
            for item in page['items']:
                if item['executionStatus'] != 'committed':
                    continue
                entry = {'changeSetId': item['changeSetId'], 'occurredAt': item['occurredAt'], 'matches': item['matches']}
                try:
                    links = _links(root, history, item['changeSetId'], repository)
                except (GitError, StoreError, ValueError) as exc:
                    # One ChangeSet's damaged git-links/ folder (a schema or name mismatch, truncated or non-JSON bytes)
                    # must not hide the others' records.
                    error = exc.as_dict() if isinstance(exc, GitError) else {'code': 'INVALID_GIT_LINK', 'message': str(exc)}
                    entry.update(links=[], legacyGitCommits={'status': 'not_available', 'values': []}, error=error)
                else:
                    entry.update(links=summarize_git_links(links), legacyGitCommits=links['legacyGitCommits'])
                change_sets.append(entry)
            if not page['hasMore']:
                break
            offset += page['limit']
        return {'nodeId': node_id, 'changeSets': change_sets,
                'repository': 'available' if repository[2] is None else repository[2],
                'implementation': 'not_checked'}
