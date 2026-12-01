"""Commits made outside the session: files a commit changed after their latest observation, to bytes nobody checked.
A commit of the bytes that observation fingerprinted (the session's own checked work, committed by a person or a
harness afterwards) is not one; a later commit that changes those bytes still is.

Core's observation paths (core/artifact_observation) take `committed_outside` as their `outside` callable: Core
cannot import Git (test_module_boundaries), so every CLI caller passes it, and the check runs under the caller's
write gate. A file it returns is recorded only with the caller's acknowledgement (an impact review, a passed test
run recorded after the commit, outside loop mode the caller's reason, or under AI decision mode an AI decision);
otherwise COMMITTED_OUTSIDE. The notes say what to do with such a commit: report it (OUTSIDE_NOTE, OUTSIDE_NOTE_LOOP),
or under AI decision mode restore what breaks a recorded decision and acknowledge it (OUTSIDE_NOTE_AI).
"""
from datetime import datetime, timezone
import hashlib

from ..core.artifact_observation import observation_records
from .drift import app_repository
from .git_read import GitError, git_read


def committed_outside(root, query, artifact_ids):
    """[{artifactId, path, commits, committedAt, keys}] of the files among `artifact_ids` that a commit made after
    their latest observation changed to bytes nobody checked: a commit touching the file is newer than that
    observation and HEAD's bytes are not the observed ones. A commit whose bytes of the file are the ones the latest
    observation fingerprinted (`request.file.sha256`) is not one, whenever it was made: a person or a harness
    committing the session's work as it was checked. `commits` are the short SHAs of the others, newest first (at
    most 5); `committedAt` is the newest one's commit time (RFC 3339, seconds). A file whose newer commits all hold
    the checked bytes is not returned.

    [] outside Git; a file with no observation, not in HEAD, or whose checkout converts its bytes (eol, LFS) is not
    judged. Opens no gate of its own: the caller holds one (the observation paths call it under their write gate).
    """
    layout, prefix = app_repository(root)
    if layout is None:
        return []
    found = []
    for artifact_id in artifact_ids:
        artifact = query.artifacts.get(artifact_id)
        records = observation_records(root, artifact_id) if artifact else []
        if not records:
            continue
        path = prefix + artifact['path']
        try:
            observed_at = datetime.fromisoformat(records[-1]['recordedAt'].replace('Z', '+00:00')).timestamp()
            listed = git_read(layout['repo'], 'rev-list', '--timestamp', '--max-count=20', 'HEAD', '--', path,
                              check=False)
            if listed.returncode:
                continue
            newer = [(int(line.split()[0]), line.split()[1])
                     for line in listed.stdout.decode('ascii', 'replace').splitlines()
                     if line.split() and int(line.split()[0]) > int(observed_at)]
            if not newer:
                continue  # no commit since the check: the differences are the session's own, uncommitted
            eol = git_read(layout['repo'], 'ls-files', '--eol', '--', path, check=False).stdout.decode(
                'utf-8', 'replace').split()
            if len(eol) >= 2 and eol[0].startswith('i/') and eol[1].startswith('w/') \
                    and eol[0][2:] not in ('', '-text', 'none') and eol[0][2:] != eol[1][2:]:
                continue  # checkout converts line endings: HEAD's bytes are not the file's bytes
            blob = git_read(layout['repo'], 'cat-file', 'blob', f'HEAD:{path}', check=False)
        except (GitError, ValueError, KeyError, IndexError):
            return []
        if blob.returncode or blob.stdout.startswith(b'version https://git-lfs.github.com/spec/'):
            continue
        checked = records[-1]['request']['file'].get('sha256')
        if hashlib.sha256(blob.stdout).hexdigest() == checked:
            continue
        try:
            newer = [(stamp, sha[:7]) for stamp, sha in newer if not _commits_checked(layout['repo'], sha, path, checked)]
        except GitError:
            return []
        if not newer:
            continue  # every commit since the check committed the checked bytes
        keys = sorted({query.nodes[b['nodeId']]['key'] for b in artifact['bindings'] if b['nodeId'] in query.nodes})
        newest = max(stamp for stamp, _ in newer)
        found.append({'artifactId': artifact_id, 'path': artifact['path'], 'commits': [sha for _, sha in newer][:5],
                      'committedAt': datetime.fromtimestamp(newest, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                      'keys': keys})
    return found


def _commits_checked(repo, sha, path, checked):
    """Whether commit `sha` holds the bytes of `path` the latest observation fingerprinted (`checked`, sha256): such
    a commit changed the file to checked bytes, not to bytes nobody checked. A commit without the file (deleted
    there) or whose blob is an LFS pointer is not one."""
    blob = git_read(repo, 'cat-file', 'blob', f'{sha}:{path}', check=False)
    return (not blob.returncode and checked is not None
            and not blob.stdout.startswith(b'version https://git-lfs.github.com/spec/')
            and hashlib.sha256(blob.stdout).hexdigest() == checked)


OUTSIDE_NOTE = ('a commit changed these files to bytes nobody checked against the design since their last check. '
                'Read that change (git show) against the Nodes named and say what you found with --reason (or that '
                'the commit is this session\'s own work). If it contradicts the design, do not undo it or change the '
                'design yourself: report it for the person to decide')
# OUTSIDE_NOTE in loop mode (config approval.deferReview, or a decider Core does not count), where a free --reason is
# refused.
OUTSIDE_NOTE_LOOP = ('a commit changed these files to bytes nobody checked against the design since their last check. '
                     'Read that change (git show) against the Nodes named and acknowledge it with an impact review '
                     '(inspan artifact-observation record AID --impact-review IR) or a passed test run recorded after '
                     'the commit (--test-run TR). If it contradicts the design, do not undo it or change the design '
                     'yourself: report it for the person to decide')
# OUTSIDE_NOTE under AI decision mode (Core counts the AI decider): the AI restores what breaks a decision the design
# records and acknowledges every file as its own decision, which `inspan decisions` lists for the person (kind
# observation); finish and fix print it with their one --ai next line.
OUTSIDE_NOTE_AI = ('a commit changed these files to bytes nobody checked. Read it (git show) against the Nodes named '
                   '(inspan get KEY). Where it breaks a decision the design records (basis user_explicit or '
                   'source_explicit, or an x-important value), restore that part (only those hunks and any tests it '
                   'deleted; never rewrite history) and run the tests; a conflict with an inferred Node is reported, '
                   'not restored, and nothing is restored when the design changed to match. Then acknowledge every '
                   'file with the next line (--reason: what you kept and restored; --evidence <commit> \'<what it '
                   'showed>\') and report each restoration to the person')
