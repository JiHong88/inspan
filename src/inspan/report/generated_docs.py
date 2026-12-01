"""Generated documents: registered files whose bytes are the rendering of one View.

A generated document is an Artifact whose whole `description` is the marker `inspan:generated view=<View ID>
[lang=en|ko]` (core/artifact_model.generated_marker); giving it one is reviewed as artifact_change. Its file is
the View's rendering in generated mode (view_renderer.render_snapshot: compact Markdown, a first line naming how to
change it, a `paths:` frontmatter under .claude/rules, no linked commits). Only `write_generated_docs`
(`inspan render --doc PATH` / `--docs`) writes the file and records its observation, which is the baseline every
later state is judged against; no other observation path records it. The baseline is the observations recorded
under the Artifact as it is now (their basis.artifactHash): one recorded before the marker was given, or before an
approved change of the marker or path, judges nothing, so the first write after such a reviewed change needs no
acknowledgement.

doc_state judges one document, in this order:

- invalid: a malformed marker, bindings, units or a condition, a .claude/rules document whose View Nodes declare
  no appliesTo, a model with structural errors, a file Core cannot read safely or a history it cannot read;
- orphan: the View is gone;
- missing: the file is not there;
- current / unrecorded: the bytes are the rendering, recorded as the latest observation or not;
- stale: the bytes are an earlier rendering Core wrote (one of its baseline observations): the model changed since,
  or a merge or checkout brought older bytes;
- unwritten: no baseline observation yet, so the original the marker was given to is still there;
- edited: anything else: bytes Core never wrote, a hand edit.

Writing replaces every state but invalid and orphan; an edited file only with an acknowledgement (a person's
reason outside loop mode, an AI decision under the AI decider), stored as the observation's designChange.
"""
import contextlib
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import shlex
import stat
import tempfile

from ..core.artifact_model import generated_marker_issue, path_key
from ..core.artifact_observation import (AI_DECISION_WORDS, REASON_PLACEHOLDER, ArtifactObservationError,
                                         acknowledgement, acknowledgement_arguments, ai_decides, loop_mode,
                                         observation_records, observe_generated)
from ..core.file_fingerprint import FingerprintError, fingerprint_file, relative_file_path
from ..core.model_store import document_hash, project_access, read_snapshot
from ..core.query import ModelQuery
from ..core.validate import check_snapshot
from .view_renderer import render_snapshot, rule_paths

STATES = ('invalid', 'orphan', 'missing', 'current', 'unrecorded', 'stale', 'unwritten', 'edited')
WRITES = ('missing', 'stale', 'unwritten', 'edited')  # states whose file is replaced by the rendering


class GeneratedDocError(ValueError):
    """`details` follow code and message in the error object."""

    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details

    def as_dict(self):
        return {'code': self.code, 'message': str(self), **self.details}


def generated_artifacts(query):
    """Every registered Artifact that carries a generated-document marker (a malformed one included), by path."""
    return [artifact for artifact in sorted(query.artifacts.values(), key=lambda a: (a['path'], a['id']))
            if generated_marker_issue(artifact)[0] is not None]


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def baseline(artifact, records):
    """The observations of `records` recorded under `artifact` as it is (basis.artifactHash): the bytes Core wrote
    for it as a generated document. Observation paths other than render --doc refuse a marked Artifact, and any
    change of a marked Artifact (marker, path) is reviewed, so older records (a hand-written file observed before it
    was marked) are not Core's rendering."""
    current = document_hash(artifact)
    return [record for record in records if record['request']['basis']['artifactHash'] == current]


def render_document(root, snapshot, checked, query, artifact):
    """(bytes, None) of the rendering of a generated document, or (None, (state, reason)) when it has none."""
    marker, issue = generated_marker_issue(artifact)
    if marker is None or marker == 'invalid':
        return None, ('invalid', issue or f"{artifact['path']}: not a generated document")
    if checked.errors:
        return None, ('invalid', 'the model has structural errors (inspan validate)')
    view = query.views.get(marker['viewId'])
    if view is None:
        return None, ('orphan', f"View {marker['viewId']} is not in the model")
    paths = None
    if marker['frontmatter']:
        paths = rule_paths(view, query.nodes)
        if not paths:
            return None, ('invalid', f"{artifact['path']}: no Node of View {view['id']} declares content.appliesTo, "
                                     'so the rule file would apply to no path')
    result = render_snapshot(root, snapshot, checked, view['id'], marker['format'], marker['lang'],
                             generated={'artifactId': artifact['id'], 'path': artifact['path'], 'paths': paths})
    return result['content'].encode('utf-8'), None


def doc_state(root, snapshot, checked, query, artifact, records=None):
    """The state of one generated document (STATES) and what it was judged from:
    {artifactId, path, viewId, state, reason?, sha256 (file, or None), rendered (bytes, or None), records,
    baseline}. `records` (its observation history) is read when not given; `baseline` is the part of it the state
    is judged against (baseline())."""
    marker = generated_marker_issue(artifact)[0]
    found = {'artifactId': artifact['id'], 'path': artifact['path'],
             'viewId': marker['viewId'] if isinstance(marker, dict) else None,
             'sha256': None, 'rendered': None, 'records': records or [], 'baseline': []}
    data, problem = render_document(root, snapshot, checked, query, artifact)
    if problem is not None:
        return {**found, 'state': problem[0], 'reason': problem[1]}
    found['rendered'] = data
    if records is None:
        try:
            found['records'] = records = observation_records(root, artifact['id'])
        except ArtifactObservationError as exc:
            return {**found, 'state': 'invalid', 'reason': f'its observation history cannot be read ({exc.code}: {exc})'}
    try:
        file = fingerprint_file(root.parent, artifact['path'])
    except FingerprintError as exc:
        if exc.code == 'FILE_MISSING':
            return {**found, 'state': 'missing'}
        return {**found, 'state': 'invalid', 'reason': f'{exc.code}: {exc}'}
    sha = found['sha256'] = file['sha256']
    found['baseline'] = recorded = baseline(artifact, records)
    written = [record['request']['file'].get('sha256') for record in recorded]
    if sha == _sha(data):
        state = 'current' if written and written[-1] == sha else 'unrecorded'
    elif sha in written:
        state = 'stale'
    elif not recorded:
        state = 'unwritten'
    else:
        state = 'edited'
    return {**found, 'state': state}


def _replace_file(app_root, relative, data):
    """Write `data` over the application file at `relative` (a checked relative path): create the missing folders,
    refuse a link or a non-folder on the way and a target that is not a regular file, then rename a sibling
    temporary file over it, so a reader sees the old or the new bytes. The file keeps its permission bits; a new
    one gets the umask's."""
    current = Path(app_root).resolve(strict=True)
    parts = relative.split('/')
    for part in parts[:-1]:
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            current.mkdir()
            info = os.lstat(current)
        if not stat.S_ISDIR(info.st_mode):
            raise FingerprintError('UNSAFE_FILE', f'{relative}: {part} is not a folder (a link or a file)')
    target = current / parts[-1]
    try:
        info = os.lstat(target)
    except FileNotFoundError:
        mode = 0o666 & ~_umask()
    else:
        if not stat.S_ISREG(info.st_mode):
            raise FingerprintError('UNSAFE_FILE', f'{relative}: only a regular file is replaced')
        mode = stat.S_IMODE(info.st_mode)
    fd, temporary = tempfile.mkstemp(prefix=f'.{target.name}.', suffix='.tmp', dir=current)
    try:
        with os.fdopen(fd, 'wb') as stream:
            fchmod = getattr(os, 'fchmod', None)
            if fchmod is not None:
                fchmod(stream.fileno(), mode)  # mkstemp makes it 0600
            else:
                os.chmod(temporary, mode)  # Some platforms expose only path-based chmod.
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def _umask():
    mask = os.umask(0o022)
    os.umask(mask)
    return mask


def edit_words(config, ai):
    """The acknowledgement that writes over an edited document (a refusal and open-items `docs` name it): an AI
    decision under the AI decider (`ai`), a reason outside loop mode, none in loop mode (a person restores the file or
    moves its edit into the model first)."""
    if ai:
        return list(AI_DECISION_WORDS)
    return [] if loop_mode(config) else ['--reason', REASON_PLACEHOLDER]



def written_by_core(root, artifact, records=None):
    """Whether a generated document's file holds bytes Core wrote, without rendering it (a cheap check for the
    session notes): 'written' (its sha256 is a baseline observation's: current, unrecorded aside, or stale),
    'unwritten' (no baseline observation yet), 'edited' (bytes none of them holds), or None when the file is
    missing or Core cannot tell."""
    try:
        recorded = baseline(artifact, observation_records(root, artifact['id']) if records is None else records)
        sha = fingerprint_file(root.parent, artifact['path'])['sha256']
    except (ArtifactObservationError, FingerprintError, OSError, ValueError, KeyError, TypeError):
        return None
    if not recorded:
        return 'unwritten'
    return 'written' if sha in {record['request']['file'].get('sha256') for record in recorded} else 'edited'


def hand_edited(root, artifact, records=None):
    """Whether a generated document's file holds bytes Core never wrote: it is there, it has a baseline
    observation and its sha256 is none of them (written_by_core). False when it cannot tell."""
    return written_by_core(root, artifact, records) == 'edited'


def _edited_error(artifact, words):
    path = artifact['path']
    how = (f"then overwrite it with {shlex.join(['inspan', 'render', '--doc', path, *words])}" if words else
           f'then restore the file (git checkout -- {path}) and run inspan render --doc {path}: in loop mode a stated '
           'reason acknowledges nothing')
    details = {'nextArgv': [['inspan', 'render', '--doc', path, *words]]} if words else {}
    return GeneratedDocError(
        'GENERATED_DOC_EDITED',
        f'{path} was edited by hand since Inspan last wrote it (generated from a View; a hand edit is not design): read '
        f'the edit (git diff -- {path}), carry what it decides into the Nodes by Proposal, {how}; the file was left '
        'as it is', **details)


def _targets(query, paths, every):
    """The generated Artifacts named by `paths` (relative to the application root) and, with `every`, all of them."""
    by_key = {path_key(artifact['path']): artifact for artifact in generated_artifacts(query)}
    chosen = {}
    for path in paths or ():
        try:
            key = path_key(relative_file_path(path))
        except FingerprintError as exc:
            raise GeneratedDocError('INVALID_FILE_PATH', f'{path}: {exc}') from exc
        artifact = by_key.get(key)
        if artifact is None:
            registered = any(path_key(item['path']) == key for item in query.artifacts.values())
            raise GeneratedDocError(
                'GENERATED_DOC_INVALID',
                f'{path} is not a generated document: ' + (
                    'its Artifact carries no inspan:generated marker in its description' if registered else
                    'no Artifact registers it; give it one by Proposal (create_artifact with bindings [] and '
                    "description 'inspan:generated view=<View ID>')") + '; nothing was written')
        chosen[artifact['id']] = artifact
    if every:
        chosen.update((artifact['id'], artifact) for artifact in by_key.values() if artifact['id'] not in chosen)
    return sorted(chosen.values(), key=lambda a: (a['path'], a['id']))


def write_generated_docs(project, paths=None, *, every=False, reason=None, ai_decision=None):
    """Render and write generated documents under one write gate: `paths` (relative to the application root) and,
    with `every`, every generated document that is not current.

    For each: read its state (doc_state), check its bytes again right before writing (a file that changed since is
    refused, GENERATED_DOC_CHANGED), replace it with the rendering and append its observation (observe_generated),
    which records only the rendered bytes: a file that changed between the write and the record is refused
    (GENERATED_DOC_CHANGED) and nothing is recorded, so the change is judged next time. An `unrecorded` file
    (already the rendering) is only recorded, under the same check; a `current` one is left. An `edited` file is
    replaced only with an acknowledgement: `reason` (a person, outside loop mode) or `ai_decision` ({decidedBy,
    reason, evidence}, under the AI decider: AI_DECIDES_OFF otherwise), stored on that observation as its
    designChange; without one it is refused (GENERATED_DOC_EDITED) and left as it is. invalid and orphan
    documents are refused (GENERATED_DOC_INVALID). A model with structural errors refuses the call
    (INVALID_MODEL), as `render --out` does; so does a path that is not a generated document.

    {kind: generated_docs_write, status: written|current|partial|refused, results: [{path, artifactId, viewId,
    stateBefore, action (written|recorded|none|refused), observationId, bytes, error?}]}.
    """
    if not paths and not every:
        raise GeneratedDocError('INVALID_INPUT', 'name a generated document (--doc PATH) or every one (--docs)')
    acknowledgement_arguments(None, reason, None, ai_decision)
    with project_access(project) as root:
        snapshot = read_snapshot(root)
        checked = check_snapshot(snapshot)
        if checked.errors:
            raise GeneratedDocError('INVALID_MODEL', 'the model has structural errors, so no generated document is '
                                                     'written; run inspan validate')
        query = ModelQuery.from_snapshot(snapshot, checked)
        targets = _targets(query, paths, every)
        ack = (acknowledgement(root, query, None, reason, None, ai_decision)
               if reason is not None or ai_decision is not None else None)
        ai = ai_decision is not None or ai_decides(root, snapshot)
        named = {artifact['id'] for artifact in _targets(query, paths, False)}
        results = []
        for artifact in targets:
            found = doc_state(root, snapshot, checked, query, artifact)
            state = found['state']
            if state == 'current' and artifact['id'] not in named and every:
                continue
            result = {'path': artifact['path'], 'artifactId': artifact['id'], 'viewId': found['viewId'],
                      'stateBefore': state, 'action': 'none', 'observationId': None, 'bytes': None}
            results.append(result)
            try:
                result.update(_write_one(root, query, artifact, found, ack, ai))
            except (GeneratedDocError, ArtifactObservationError, FingerprintError, OSError) as exc:
                error = exc.as_dict() if hasattr(exc, 'as_dict') else {'code': 'OUTPUT_WRITE_FAILED', 'message': str(exc)}
                result.update(action='refused', error=error)
    refused = sum(item['action'] == 'refused' for item in results)
    done = sum(item['action'] in ('written', 'recorded') for item in results)
    status = ('refused' if refused and not done else 'partial' if refused else 'written' if done else 'current')
    return {'kind': 'generated_docs_write', 'status': status, 'results': results}


def _write_one(root, query, artifact, found, ack, ai):
    state, records = found['state'], found['records']
    if state in ('invalid', 'orphan'):
        raise GeneratedDocError('GENERATED_DOC_INVALID', f"{artifact['path']}: {found['reason']}; fix the Artifact or "
                                                         'the View by Proposal; nothing was written')
    if state == 'current':
        return {'observationId': found['baseline'][-1]['id'], 'bytes': len(found['rendered'])}
    data = found['rendered']
    change = None
    if state == 'edited':
        # A reason in loop mode stands behind nothing (outside False), as for a commit made outside the session.
        if ack is None or ack.change is None or not ack.outside:
            raise _edited_error(artifact, edit_words(query.config, ai))
        change = ack.change
    if state != 'unrecorded':
        try:
            now = fingerprint_file(root.parent, artifact['path'])['sha256']
        except FingerprintError as exc:
            if exc.code != 'FILE_MISSING':
                raise
            now = None
        if now != found['sha256']:
            raise GeneratedDocError('GENERATED_DOC_CHANGED', f"{artifact['path']} changed while it was being judged; "
                                                             'nothing was written: run the command again')
        _replace_file(root.parent, artifact['path'], data)
    record = observe_generated(root, query, artifact, records, change, expected_sha256=_sha(data))
    return {'action': 'written' if state != 'unrecorded' else 'recorded', 'observationId': record['id'],
            'bytes': len(data), **({'acknowledged': deepcopy(change)} if change else {})}
