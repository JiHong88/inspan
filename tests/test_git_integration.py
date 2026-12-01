"""A Git association preserves Core history and never implies implementation proof."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from collections import Counter
from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

from test_history import HistoryProjectCase
from test_node_deletion import DeletionCase, SECRET
from git_support import GitFixture
from fs_support import symlink_or_skip
from inspan.code import git_integration as api
from inspan.code import git_read
from inspan.code.drift import app_repository, application_files
from inspan.core.history import HistoryError, HistoryQuery
from inspan.core.apply_engine import prepare_apply
from inspan.core.model_store import RecoveryRequiredError, StoreBusyError, StoreError, encode_json, project_access
from inspan.core.rollback import prepare_rollback
from inspan.report.view_renderer import TEXT, render_snapshot, render_view
from inspan.core.model_store import read_snapshot
from inspan.core.validate import check_snapshot


class GitProjectCase(GitFixture, HistoryProjectCase):
    def setUp(self):
        super().setUp()
        self.project = self.project.resolve()
        self.init_git()

    def linked_fixture(self):
        change, tx = self.record()
        oid = self.git_commit()
        return change, tx, oid

    def link(self, change, commit='HEAD', actor='test-human'):
        return api.record_git_link(self.project, change, commit, actor=actor)

    def link_request(self, change, commit='HEAD', actor='test-human'):
        """The request of the record a link writes (or of the record that already associates that commit)."""
        return self.link(change, commit, actor)['record']['request']

    def assert_git_error(self, code, function, *args, **kwargs):
        with self.assertRaises(api.GitError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))


class GitAssociationTests(GitProjectCase):
    def test_status_record_query_preserve_every_existing_byte(self):
        change, tx, oid = self.linked_fixture()
        self.assertNotIn('.inspan.lock', self.git('ls-files').splitlines())
        core_before, git_before = self.all_bytes(), self.git_bytes()
        trace_before = HistoryQuery(self.project).trace(change)
        status = api.get_git_status(self.project)
        self.assertEqual(status['head'], oid)
        self.assertEqual(status['headState'], 'branch')
        self.assertTrue(status['workingTree']['clean'], status['workingTree'])
        result = self.link(change)
        self.assertEqual(result['status'], 'recorded')
        request = result['record']['request']
        self.assertEqual(request['basis']['transactionId'], tx)
        self.assertEqual(request['commitOid'], oid)
        self.assertEqual(request['repository']['projectPath'], '.inspan')
        self.assertEqual(request['history']['status'], 'matched')
        self.assertEqual(request['history']['scope'], 'changeset_history_bytes')
        links = api.get_git_links(self.project, change)
        self.assertEqual(links['items'][0]['current']['history']['status'], 'matched')
        self.assertEqual(links['items'][0]['current']['implementation'], 'not_checked')
        self.assertEqual(links['legacyGitCommits'], {'status': 'unverified', 'values': []})
        self.assertEqual(HistoryQuery(self.project).trace(change), trace_before)
        self.assertEqual({p: raw for p, raw in self.all_bytes().items() if not p.startswith('git-links/')}, core_before)
        self.assertEqual(self.git_bytes(), git_before)  # Includes index, refs, logs, objects, config.
        self.assertEqual(self.app.read_bytes(), b'# unrelated application\n')
        self.assertNotIn(str(self.repo), encode_json(result).decode())
        self.assertNotIn('Renamed project', encode_json(result).decode())
        result['record']['request']['actor'] = 'mutated response'
        self.assertEqual(api.get_git_links(self.project, change)['items'][0]['record']['request']['actor'], 'test-human')

    def test_linking_the_same_commit_again_returns_the_original_record_even_after_head_moves(self):
        change, _, oid = self.linked_fixture()
        first = self.link(change)
        self.git_commit()
        again = self.link(change, oid, actor='other-actor')
        self.assertEqual(again['status'], 'already_recorded')
        self.assertEqual(again['record'], first['record'])
        self.assertEqual(len(list(self.project.glob('git-links/*/*.json'))), 1)

    def test_multiple_commits_and_changes_preserve_independent_associations(self):
        first, _, oid1 = self.linked_fixture()
        self.link(first)
        second, _ = self.record(self.next_config())
        oid2 = self.git_commit()
        for change in (first, second):
            self.link(change)
        first_links = api.get_git_links(self.project, first)['items']
        self.assertEqual([r['record']['request']['commitOid'] for r in first_links], [oid1, oid2])
        self.assertEqual(len(api.get_git_links(self.project, second)['items']), 1)

    def test_missing_history_and_mismatched_history_are_not_implementation_failures_or_passes(self):
        missing = self.git_commit()
        change, _ = self.record()
        request = self.link_request(change, missing)
        self.assertEqual(request['history']['reason'], 'history_path_missing')
        history_path = self.project / f'changes/{change}.json'
        raw = history_path.read_bytes()
        history_path.write_bytes(b'{}\n')
        mismatch = self.git_commit()
        history_path.write_bytes(raw)
        request = self.link_request(change, mismatch)
        self.assertEqual(request['history']['status'], 'mismatch')
        self.assertEqual(api.get_git_links(self.project, change)['implementation'], 'not_checked')

    def test_rollback_keeps_original_link_and_requires_separate_compensation_link(self):
        change, _, oid = self.linked_fixture()
        self.link(change)
        rollback = self.apply(prepare_rollback(self.project, change, 'Synthetic compensation'))
        result = api.get_git_links(self.project, change)
        self.assertEqual(result['items'][0]['record']['request']['commitOid'], oid)
        self.assertEqual(result['items'][0]['current']['basis'], 'matched')
        self.assertEqual(api.get_git_links(self.project, rollback['changeSetId'])['items'], [])
        self.assertEqual(self.git('rev-parse', 'HEAD'), oid)

    def test_dirty_paths_are_observed_without_index_refresh_or_mutation(self):
        self.linked_fixture()
        self.app.write_text('# modified\n', encoding='utf-8')
        (self.repo / '한글 name.txt').write_text('untracked', encoding='utf-8')
        before = self.git_bytes()
        status = api.get_git_status(self.project)
        self.assertFalse(status['workingTree']['clean'])
        self.assertEqual({item['path'] for item in status['workingTree']['entries']}, {'app.py', '한글 name.txt'})
        self.assertEqual(self.git_bytes(), before)


class GitGuardTests(GitProjectCase):
    def test_uncommitted_and_corrupted_core_history_are_rejected(self):
        self.git_commit()
        plan = self.compile()
        self.write(f'changes/{plan["id"]}.json', plan)
        with self.assertRaises(HistoryError):
            self.link_request(plan['id'])
        (self.project / f'changes/{plan["id"]}.json').unlink()
        change, tx, _ = self.linked_fixture()
        manifest = self.read(f'transactions/{tx}/manifest.json')
        manifest['manifestHash'] = '0' * 64
        self.write(f'transactions/{tx}/manifest.json', manifest)
        with self.assertRaises(ValueError):
            self.link(change)
        self.assertFalse(list(self.project.glob('git-links/*/*.json')))

    def test_unknown_noncommit_and_option_injection_are_rejected(self):
        change, _, _ = self.linked_fixture()
        for ref in ('missing', 'HEAD^{tree}', 'HEAD:app.py', '--help', '--output=owned', 'HEAD\n--help', ''):
            with self.subTest(ref=ref):
                self.assert_git_error('INVALID_COMMIT', self.link_request, change, ref)
        self.assertFalse((self.repo / 'owned').exists())

    def test_ambiguous_branch_tag_name_is_rejected_but_explicit_ref_works(self):
        change, _, oid = self.linked_fixture()
        self.git('update-ref', 'refs/heads/ambiguous', oid)
        self.git('update-ref', 'refs/tags/ambiguous', oid)
        self.assert_git_error('INVALID_COMMIT', self.link_request, change, 'ambiguous')
        self.assertEqual(self.link_request(change, 'refs/tags/ambiguous')['commitOid'], oid)

    def test_attribution_and_change_set_id_are_validated(self):
        change, _, _ = self.linked_fixture()
        self.assert_git_error('INVALID_GIT_LINK', self.link, change, actor=' ')
        self.assert_git_error('INVALID_GIT_LINK', api.get_git_links, self.project, '../escape')

    def test_a_merged_fork_reads_and_accepts_the_next_link(self):
        change, _, _ = self.linked_fixture()
        first = self.link(change)['record']
        self.git_commit()
        second = self.link(change, actor='second')['record']
        # Another Git branch also linked a commit after `first`; its record is second-precise and later.
        branch = {**deepcopy(second), 'id': 'gl_' + 'b' * 32, 'recordedAt': '2999-01-01T00:00:00Z'}
        (self.project / f'git-links/{change}/{branch["id"]}.json').write_bytes(encode_json(branch))
        self.assertEqual(branch['request']['expectedPreviousRecordId'], first['id'])
        self.assertEqual([item['record']['id'] for item in api.get_git_links(self.project, change)['items']],
                         [first['id'], second['id'], branch['id']])
        self.git_commit()
        third = self.link(change, actor='third')['record']
        self.assertEqual(third['request']['expectedPreviousRecordId'], branch['id'])
        self.assertEqual(api.get_git_links(self.project, change)['items'][-1]['record'], third)

    def test_link_directory_symlink_is_rejected(self):
        change, _, _ = self.linked_fixture()
        target = self.repo / 'outside'
        target.mkdir()
        symlink_or_skip(self, self.project / 'git-links', target, target_is_directory=True)
        with self.assertRaises(StoreError):
            self.link(change)
        self.assertEqual(list(target.iterdir()), [])

    def test_hostile_git_environment_is_ignored(self):
        change, _, oid = self.linked_fixture()
        trace_file = self.repo / 'unexpected-trace'
        before = self.git_bytes()
        with patch.dict(os.environ, {'GIT_DIR': str(self.repo / 'missing'), 'GIT_WORK_TREE': '/',
                'GIT_INDEX_FILE': str(trace_file), 'GIT_OBJECT_DIRECTORY': str(trace_file),
                'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'core.worktree', 'GIT_CONFIG_VALUE_0': '/',
                'GIT_TRACE': str(trace_file), 'GIT_REDIRECT_STDOUT': str(trace_file)}):
            self.assertEqual(self.link_request(change)['commitOid'], oid)
            self.assertEqual(api.get_git_status(self.project)['head'], oid)
        self.assertFalse(trace_file.exists())
        self.assertEqual(self.git_bytes(), before)

    def test_pending_apply_blocks_all_git_apis(self):
        change, _, _ = self.linked_fixture()
        self.crash_after(self.prepared(self.next_config()), 1)
        for function, args in ((api.get_git_status, ()), (api.record_git_link, (change,)),
                               (api.get_git_links, (change,))):
            with self.subTest(function=function.__name__), self.assertRaises(RecoveryRequiredError):
                function(self.project, *args, **({'actor': 'test-human'} if function == api.record_git_link else {}))


class GitPublicationTests(GitProjectCase):
    def test_record_needs_the_write_gate(self):
        change, _, _ = self.linked_fixture()
        with project_access(self.project, mode='read'):
            with self.assertRaisesRegex(StoreError, 'cannot be upgraded'):
                self.link(change)
        self.assertEqual(self.link(change)['status'], 'recorded')

    def test_another_core_process_holds_the_same_gate(self):
        change, _, _ = self.linked_fixture()
        script = '''import sys
from inspan.core.model_store import project_access
with project_access(sys.argv[1]):
    print('locked', flush=True)
    sys.stdin.read(1)
'''
        env = dict(os.environ, PYTHONPATH=str(Path(api.__file__).parents[1]))
        process = subprocess.Popen([sys.executable, '-c', script, str(self.project)], env=env,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.assertEqual(process.stdout.readline().strip(), b'locked')
            with self.assertRaises(StoreBusyError):
                self.link(change)
            with self.assertRaises(StoreBusyError):
                api.get_git_status(self.project)
        finally:
            process.communicate(b'x', timeout=30)
        self.assertEqual(process.returncode, 0)
        self.assertEqual(self.link(change)['status'], 'recorded')

    def test_write_failure_does_not_publish_and_retry_is_safe(self):
        change, _, _ = self.linked_fixture()
        before = self.all_bytes()
        with patch.object(api, 'atomic_write', side_effect=OSError('fixture disk failure')):
            with self.assertRaises(OSError):
                self.link(change)
        self.assertEqual(self.all_bytes(), before)
        self.assertEqual(self.link(change)['status'], 'recorded')

    def test_process_exit_after_publication_leaves_one_complete_record(self):
        change, _, _ = self.linked_fixture()
        script = '''import os, sys
from pathlib import Path
from inspan.code import git_integration as api
write = api.atomic_write
def crash(path, data):
    write(path, data)
    os._exit(73)
api.atomic_write = crash
api.record_git_link(Path(sys.argv[1]), sys.argv[2], actor='test-human')
'''
        env = dict(os.environ, PYTHONPATH=str(Path(api.__file__).parents[1]))
        result = subprocess.run([sys.executable, '-c', script, str(self.project), change],
                                env=env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 73, result.stderr)
        self.assertEqual(self.link(change)['status'], 'already_recorded')
        self.assertEqual(len(api.get_git_links(self.project, change)['items']), 1)


class GitRepositoryTests(GitProjectCase):
    def test_status_and_file_lists_follow_the_users_global_excludes_file(self):
        """The user's own Git config applies, so the untracked lists match the user's `git status`."""
        (self.repo / 'secret.local').write_text('fixture', encoding='utf-8')
        (self.repo / 'kept.txt').write_text('fixture', encoding='utf-8')
        with tempfile.TemporaryDirectory() as temp:
            excludes, config = Path(temp) / 'ignore', Path(temp) / 'gitconfig'
            excludes.write_text('*.local\n', encoding='utf-8')
            config.write_text(f'[core]\n\texcludesFile = {excludes.as_posix()}\n', encoding='utf-8')
            for global_config, ignored in ((os.devnull, False), (str(config), True)):
                with self.subTest(ignored=ignored), patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': global_config}):
                    paths = {item['path'] for item in api.get_git_status(self.project)['workingTree']['entries']}
                    self.assertIn('kept.txt', paths)
                    self.assertEqual('secret.local' in paths, not ignored)
                    layout, prefix = app_repository(self.project)
                    files = application_files(layout, prefix, ['.'], True)
                    self.assertFalse(files['kept.txt'])
                    self.assertEqual('secret.local' in files, not ignored)

    def test_unborn_nonrepository_and_missing_executable_are_distinct(self):
        status = api.get_git_status(self.project)
        self.assertEqual(status['headState'], 'unborn')
        self.assertIsNone(status['head'])
        with tempfile.TemporaryDirectory() as temp:
            other = Path(temp) / '.inspan'
            shutil.copytree(self.project, other)
            self.assertEqual(api.get_git_status(other)['error']['code'], 'NOT_GIT_WORKTREE')
        change, _, _ = self.linked_fixture()
        self.link(change)
        with patch.object(git_read.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertEqual(api.get_git_status(self.project)['error']['code'], 'GIT_UNAVAILABLE')
            links = api.get_git_links(self.project, change)
            self.assertEqual(links['items'][0]['current']['history']['reason'], 'GIT_UNAVAILABLE')
            self.assert_git_error('GIT_UNAVAILABLE', self.link_request, change)
            self.assertEqual(HistoryQuery(self.project).trace(change)['changeSet']['status'], 'applied')

    def test_detached_head_in_a_linked_worktree_records_its_own_link(self):
        change, _, oid = self.linked_fixture()
        with tempfile.TemporaryDirectory() as temp:
            worktree = Path(temp).resolve() / 'linked'
            self.git('worktree', 'add', '--detach', str(worktree), oid)
            project = worktree / '.inspan'
            status = api.get_git_status(project)
            self.assertEqual(status['headState'], 'detached')
            self.assertIsNone(status['branch'])
            self.assertEqual(status['head'], oid)
            result = api.record_git_link(project, change, actor='worktree-test')
            self.assertEqual(result['status'], 'recorded')
            self.assertEqual(result['record']['request']['history']['status'], 'matched')
        self.assertEqual(api.get_git_links(self.project, change)['items'], [])

    def test_nested_unicode_and_literal_path_project_uses_git_root_relative_path(self):
        change, _ = self.record()
        nested = self.repo / '앱 [one]' / '.inspan'
        nested.parent.mkdir()
        self.project.rename(nested)
        self.project = nested
        self.git_commit()
        request = self.link_request(change)
        self.assertEqual(request['repository']['projectPath'], '앱 [one]/.inspan')
        self.assertEqual(request['history']['status'], 'matched')
        self.assertEqual(api.get_git_links(self.project, change)['items'][0]['current']['history']['status'], 'matched')

    def test_lightweight_and_annotated_tags_resolve_to_fixed_commit(self):
        change, _, oid = self.linked_fixture()
        self.git('update-ref', 'refs/tags/light-fixture', oid)
        # Plumbing constructs a fixture tag only inside this temporary repository.
        tag = (f'object {oid}\ntype commit\ntag annotated-fixture\n'
               'tagger Fixture <fixture@example.invalid> 1700000000 +0000\n\nFixture\n').encode()
        tag_oid = self.git('mktag', input=tag)
        self.git('update-ref', 'refs/tags/annotated-fixture', tag_oid)
        for name in ('light-fixture', 'annotated-fixture', oid[:12]):
            self.assertEqual(self.link_request(change, name)['commitOid'], oid)

    def test_sha256_repository_uses_sha256_blob_and_commit_ids(self):
        change, _ = self.record()
        with tempfile.TemporaryDirectory() as temp:
            other = Path(temp).resolve() / '.inspan'
            shutil.copytree(self.project, other)
            self.init_git(other.parent, object_format='sha256')
            oid = self.git_commit()
            request = api.record_git_link(other, change, actor='sha256-fixture')['record']['request']
            self.assertEqual(request['repository']['objectFormat'], 'sha256')
            self.assertEqual(request['commitOid'], oid)
            self.assertEqual(len(oid), 64)
            self.assertEqual(request['history']['status'], 'matched')
            self.assertEqual(len(request['history']['expectedBlobOid']), 64)
            self.assertEqual(api.get_git_links(other, change)['items'][0]['current']['commit'], 'available')

    def test_shallow_clone_returns_records_with_unavailable_old_objects_without_fetch(self):
        change, _, old_oid = self.linked_fixture()
        self.link(change)
        new_oid = self.git_commit()
        with tempfile.TemporaryDirectory() as temp:
            clone = Path(temp).resolve() / 'clone'
            self.git('clone', '--depth=1', self.repo.as_uri(), str(clone))
            self.assertEqual(self.git('rev-parse', '--is-shallow-repository', cwd=clone), 'true')
            project = clone / '.inspan'
            before = {p.relative_to(clone / '.git'): p.read_bytes() for p in (clone / '.git').rglob('*') if p.is_file()}
            links = api.get_git_links(project, change)
            self.assertEqual(links['items'][0]['record']['request']['commitOid'], old_oid)
            self.assertEqual(links['items'][0]['current']['commit'], 'not_available')
            current = api.record_git_link(project, change, actor='clone-test')['record']['request']
            self.assertEqual(current['commitOid'], new_oid)
            self.assertEqual(current['history']['status'], 'matched')
            self.assertEqual(before, {p.relative_to(clone / '.git'): p.read_bytes()
                                    for p in (clone / '.git').rglob('*') if p.is_file()})

    def test_missing_history_blob_can_be_compared_from_tree_without_reading_it(self):
        change, _, _ = self.linked_fixture()
        request = self.link_request(change)
        oid = request['history']['actualBlobOid']
        blob = self.repo / '.git' / 'objects' / oid[:2] / oid[2:]
        # Git loose objects are read-only. Windows requires a writable fixture
        # before unlink; this permission change is confined to the temporary repo.
        blob.chmod(0o600)
        blob.unlink()
        self.assertFalse(blob.exists())
        before = self.git_bytes()
        # Exact tree identity remains testable even without the blob body.
        self.assertEqual(api.get_git_links(self.project, change)['items'][0]['current']['history']['status'], 'matched')
        self.assertEqual(self.git_bytes(), before)

    def test_repository_fsmonitor_helper_is_disabled(self):
        change, _, _ = self.linked_fixture()
        marker = self.repo / 'fsmonitor-invoked'
        self.git('config', 'core.fsmonitor', f'echo invoked > "{marker}"')
        before = self.git_bytes()
        api.get_git_status(self.project)
        self.link_request(change)
        self.assertFalse(marker.exists())
        self.assertEqual(self.git_bytes(), before)

    def test_legacy_commit_strings_are_returned_as_unverified_only(self):
        plan = self.compile()
        plan['gitCommits'] = ['a' * 40]
        result = self.apply(prepare_apply(self.project, plan))
        self.git_commit()
        links = api.get_git_links(self.project, result['changeSetId'])
        self.assertEqual(links['items'], [])
        self.assertEqual(links['legacyGitCommits'], {'status': 'unverified', 'values': ['a' * 40]})


class GitErasureTests(GitFixture, DeletionCase):
    def test_erasure_never_retrieves_erased_git_bodies(self):
        self.project = self.project.resolve()
        self.init_git()
        oid = self.git_commit()
        change = self.initial['id']
        old = api.record_git_link(self.project, change, actor='synthetic-actor')['record']
        self.purge()
        self.assert_no_payload()
        self.git_commit()
        # Query only metadata; even ls-tree is unnecessary for an erased history.
        read = git_read.git_read
        def no_payload(directory, *args, **kwargs):
            self.assertNotIn(args[0], ('show', 'cat-file', 'ls-tree'))
            return read(directory, *args, **kwargs)
        with patch.object(git_read, 'git_read', no_payload):
            links = api.get_git_links(self.project, change)
            new = api.record_git_link(self.project, change, actor='post-erasure-actor')['record']['request']
        self.assertEqual(links['items'][0]['record'], old)
        self.assertEqual(links['items'][0]['current']['basis'], 'matched')
        self.assertEqual(links['items'][0]['current']['history']['reason'], 'history_erased')
        self.assertEqual(new['history']['reason'], 'history_erased')
        self.assertNotIn(SECRET, encode_json(links).decode())
        self.assertEqual(api.record_git_link(self.project, change, oid, actor='again')['record'], old)


class GitFollowUpTests(GitProjectCase):
    """Fixes after the first evaluation: discovery, status codes, explicit commits and consumers."""

    def node_change(self, revision=1):
        proposal = self.proposal_with([self.operation('update_node', nodeId='n_foundation', expectedRevision=revision,
            changes=[{'op': 'replace', 'path': '/content/description', 'value': f'Linked intent {revision}'}])],
            f'node{revision}')
        return self.record(proposal)

    def test_an_explicit_commit_id_links_an_older_commit(self):
        change, _, oid = self.linked_fixture()
        head = self.git_commit()
        result = self.link(change, oid)
        self.assertEqual(result['status'], 'recorded')
        request = result['record']['request']
        self.assertEqual(request['commitOid'], oid)
        self.assertEqual(set(request['repository']), {'projectPath', 'objectFormat'})
        self.assertEqual(request['basis'], {'transactionId': request['basis']['transactionId']})
        self.assertEqual(api.get_git_links(self.project, change)['items'][0]['current']['history']['status'], 'matched')
        self.assertEqual(self.link(change, oid[:12])['status'], 'already_recorded', 'the same commit, abbreviated')
        self.assertEqual(self.link_request(change)['commitOid'], head)

    def test_project_path_with_colon_is_accepted(self):
        if os.name == 'nt':
            self.skipTest("':' is not a legal Windows file name character")
        change, _ = self.record()
        nested = self.repo / 'app:v2' / '.inspan'
        nested.parent.mkdir()
        self.project.rename(nested)
        self.project = nested
        self.git_commit()
        self.assertEqual(api.get_git_status(self.project)['projectPath'], 'app:v2/.inspan')
        request = self.link_request(change)
        self.assertEqual(request['repository']['projectPath'], 'app:v2/.inspan')
        self.assertEqual(request['history']['path'], f'app:v2/.inspan/changes/{change}.json')
        self.assertEqual(request['history']['status'], 'matched')
        self.assertEqual(api.get_git_links(self.project, change)['items'][0]['current']['history']['status'], 'matched')

    def test_status_is_structured_for_unusual_head_states_and_timeouts(self):
        change, _, oid = self.linked_fixture()
        self.git('update-ref', 'refs/heads/HEAD', oid)
        status = api.get_git_status(self.project)
        self.assertEqual(status['status'], 'not_available')
        self.assertEqual(status['error']['code'], 'INVALID_COMMIT')
        self.git('update-ref', '-d', 'refs/heads/HEAD')
        if os.name != 'nt':
            # An unborn branch with undecodable name bytes; APFS cannot even name its ref file.
            name = os.fsdecode(b'refs/heads/feat-\xff')
            self.git('symbolic-ref', 'HEAD', name)
            status = api.get_git_status(self.project)
            self.assertEqual(status['status'], 'available')
            self.assertEqual(status['headState'], 'unborn')
            self.assertEqual(os.fsencode(status['branch']), b'refs/heads/feat-\xff')
            self.assert_git_error('INVALID_COMMIT', self.link_request, change)
            self.git('symbolic-ref', 'HEAD', 'refs/heads/main')
        with patch.object(git_read.subprocess, 'run', side_effect=subprocess.TimeoutExpired('git', 30)):
            status = api.get_git_status(self.project)
            self.assertEqual(status['status'], 'not_available')
            self.assertEqual(status['error']['code'], 'GIT_TIMEOUT')
            self.assert_git_error('GIT_TIMEOUT', self.link_request, change)
        self.assertEqual(api.get_git_status(self.project)['head'], oid)
        self.assertFalse(list(self.project.glob('git-links/*/*.json')))

    def test_unsafe_repository_is_distinguished_and_user_safe_directory_applies(self):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_TEST_ASSUME_DIFFERENT_OWNER='1', LC_ALL='C')
        probe = subprocess.run(['git', '-C', str(self.repo), 'rev-parse', '--is-inside-work-tree'],
                               env=env, capture_output=True, timeout=30)
        if probe.returncode == 0:
            self.skipTest('this Git cannot emulate a repository owned by another user')
        change, _, oid = self.linked_fixture()
        self.link(change)
        run = git_read._run
        def different_owner(directory, arguments, environment):
            return run(directory, arguments, {**environment, 'GIT_TEST_ASSUME_DIFFERENT_OWNER': '1'})
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / 'gitconfig'
            config.write_text('', encoding='utf-8')
            # Hosted CI images trust every directory in the system config; GIT_CONFIG_NOSYSTEM keeps it out.
            system = Path(temp) / 'system-gitconfig'
            system.write_text('[safe]\n\tdirectory = *\n', encoding='utf-8')
            with patch.object(git_read, '_run', different_owner), \
                    patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(config), 'GIT_CONFIG_SYSTEM': str(system),
                                            'GIT_CONFIG_NOSYSTEM': '1'}):
                status = api.get_git_status(self.project)
                self.assertEqual(status['status'], 'not_available')
                self.assertEqual(status['error']['code'], 'GIT_UNSAFE_REPOSITORY')
                self.assertIn('safe.directory', status['error']['message'])
                self.assertNotIn(str(self.repo), status['error']['message'])
                self.assert_git_error('GIT_UNSAFE_REPOSITORY', self.link_request, change)
                links = api.get_git_links(self.project, change)
                self.assertEqual(links['items'][0]['current']['history']['reason'], 'GIT_UNSAFE_REPOSITORY')
                config.write_text(f'[safe]\n\tdirectory = {self.repo.as_posix()}\n', encoding='utf-8')
                status = api.get_git_status(self.project)
                self.assertEqual(status['status'], 'available', status)
                self.assertEqual(status['head'], oid)
                self.assertEqual(self.link_request(change)['commitOid'], oid)
                self.assertEqual(api.get_git_links(self.project, change)['items'][0]['current']['history']['status'], 'matched')

    def test_one_api_call_runs_each_distinct_git_query_once(self):
        change, _, oid = self.linked_fixture()
        def count(function, *args, **kwargs):
            calls = Counter()
            run = git_read._run
            def counting(directory, arguments, environment):
                calls[tuple(arguments)] += 1
                return run(directory, arguments, environment)
            with patch.object(git_read, '_run', counting):
                result = function(*args, **kwargs)
            for arguments, number in calls.items():
                self.assertEqual(number, 1, arguments)
            return result, sum(calls.values())
        status, number = count(api.get_git_status, self.project)
        self.assertEqual((status['status'], number), ('available', 5))
        result, number = count(api.record_git_link, self.project, change, oid, actor='count-fixture')
        self.assertEqual((result['status'], result['record']['request']['history']['status'], number),
                         ('recorded', 'matched', 3))
        links, number = count(api.get_git_links, self.project, change)
        self.assertEqual((links['items'][0]['current']['history']['status'], number), ('matched', 3))

    def test_status_reports_ancestor_repository_and_tracked_lock(self):
        status = api.get_git_status(self.project)
        self.assertEqual((status['repositoryRootIsAncestor'], status['lockTracked']), (False, False))
        nested = self.repo / 'work' / 'proj' / '.inspan'
        nested.parent.mkdir(parents=True)
        self.project.rename(nested)
        self.project = nested
        status = api.get_git_status(self.project)
        self.assertEqual(status['projectPath'], 'work/proj/.inspan')
        self.assertEqual((status['repositoryRootIsAncestor'], status['lockTracked']), (True, False))
        self.assertTrue((self.repo / 'work' / 'proj' / '.inspan.lock').exists())
        self.git('add', '-f', '--', 'work/proj/.inspan.lock')
        status = api.get_git_status(self.project)
        self.assertTrue(status['lockTracked'])
        self.assertIn({'status': 'A ', 'path': 'work/proj/.inspan.lock'}, status['workingTree']['entries'])
        self.assertTrue((self.repo / 'work' / 'proj' / '.inspan.lock').exists())

    def test_node_links_follow_committed_changes_that_touched_the_node(self):
        change, _ = self.node_change()
        oid = self.git_commit()
        self.link(change, actor='node-actor')
        unrelated, _ = self.record(self.next_config())
        self.git_commit()
        self.link(unrelated)
        result = api.get_node_git_links(self.project, 'n_foundation')
        self.assertEqual([item['changeSetId'] for item in result['changeSets']], [change])
        self.assertIn('operation', result['changeSets'][0]['matches'])
        summary = result['changeSets'][0]['links'][0]
        self.assertEqual((summary['commitOid'], summary['actor']), (oid, 'node-actor'))
        self.assertEqual(summary['current'], {'basis': 'matched', 'commit': 'available', 'history': 'matched',
                                              'implementation': 'not_checked'})
        self.assertEqual(result['changeSets'][0]['legacyGitCommits'], {'status': 'unverified', 'values': []})
        self.assertEqual((result['repository'], result['implementation']), ('available', 'not_checked'))
        self.assertEqual(api.get_node_git_links(self.project, 'n_unrelated')['changeSets'], [])
        trace_summary = api.summarize_git_links(api.get_git_links(self.project, change))
        self.assertEqual(trace_summary, result['changeSets'][0]['links'])
        self.assertEqual(set(trace_summary[0]), {'recordId', 'changeSetId', 'commitOid', 'actor', 'recordedAt', 'current'})
        with patch.object(git_read.subprocess, 'run', side_effect=FileNotFoundError):
            offline = api.get_node_git_links(self.project, 'n_foundation')
        self.assertEqual(offline['repository'], 'GIT_UNAVAILABLE')
        self.assertEqual(offline['changeSets'][0]['links'][0]['current']['history'], 'not_available')

    def test_node_links_isolate_a_damaged_record_to_its_own_change_set(self):
        first, _ = self.node_change()
        self.git_commit()
        self.link(first, actor='first')
        second, _ = self.node_change(revision=2)
        self.git_commit()
        self.link(second, actor='second')
        record = next((self.project / 'git-links' / first).glob('*.json'))
        record.write_bytes(record.read_bytes().replace(b'"first"', b'" "'))  # not a valid actor
        self.assert_git_error('INVALID_GIT_LINK', api.get_git_links, self.project, first)
        result = api.get_node_git_links(self.project, 'n_foundation')
        by_id = {item['changeSetId']: item for item in result['changeSets']}
        self.assertEqual(set(by_id), {first, second})
        self.assertEqual(by_id[first]['error']['code'], 'INVALID_GIT_LINK')
        self.assertEqual((by_id[first]['links'], by_id[first]['legacyGitCommits']['status']), ([], 'not_available'))
        self.assertNotIn('error', by_id[second])
        self.assertEqual(by_id[second]['links'][0]['actor'], 'second')
        self.assertEqual(by_id[second]['links'][0]['current']['history'], 'matched')
        self.assertEqual(result['repository'], 'available')

    def test_lock_of_a_root_project_is_never_looked_up_in_the_index(self):
        # projectPath '.' means the lock file is a sibling of the repository root, outside the worktree.
        with patch.object(git_read, 'git_read', side_effect=AssertionError('ls-files must not run')):
            self.assertFalse(git_read.lock_tracked({'projectPath': '.', 'repo': self.repo}))

    def test_rendered_view_shows_linked_commits_only_when_recorded(self):
        change, _ = self.node_change()
        oid = self.git_commit()
        before = {format: render_view(self.project, 'v_overview', format) for format in ('markdown', 'html')}
        for result in before.values():
            self.assertNotIn('Linked commits', result['content'])
        self.link(change, actor='renderactor')
        hostile = self.git_commit()
        self.link(change, hostile, actor='<img src=x onerror=fixture>')
        for format in ('markdown', 'html'):
            result = render_view(self.project, 'v_overview', format)
            content = result['content']
            self.assertIn('renderactor', content)
            self.assertIn('not implementation proof', content)
            self.assertNotEqual(result['sourceHash'], before[format]['sourceHash'])
            self.assertEqual(result['validation']['implementation'], 'unverified')
            # Shown under the edited Node only, never under an unrelated one.
            self.assertLess(content.index('id="node-n_foundation"'), content.index(oid))
            self.assertLess(content.index(oid), content.index('id="node-n_product"'))
            self.assertEqual(content.count(hostile), 1)
            self.assertNotIn('<img', content)
        self.assertIn('&lt;img src=x onerror=fixture&gt;', render_view(self.project, 'v_overview', 'html')['content'])
        compact = render_view(self.project, 'v_overview', compact=True)
        self.assertEqual(compact['sourceHash'], render_view(self.project, 'v_overview')['sourceHash'])
        self.assertLess(compact['content'].index(oid), compact['content'].index('product'))
        self.assertIn('— &lt;img src=x onerror=fixture>', compact['content'])
        self.assertNotIn(oid, render_view(self.project, 'v_other', 'html')['content'].split('id="node-n_foundation"')[0])
        with patch.object(git_read.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertIn(oid, render_view(self.project, 'v_overview')['content'])
        self.assertEqual(render_view(self.project, 'v_overview'), render_view(self.project, 'v_overview'))
        # A generated document never shows them, so a Git link record alone does not make it stale.
        with project_access(self.project, mode='read') as root:
            snapshot = read_snapshot(root)
            generated = render_snapshot(root, snapshot, check_snapshot(snapshot), 'v_overview',
                                        generated={'artifactId': 'a_doc', 'path': 'docs/o.md', 'paths': None})
        self.assertNotIn(oid, generated['content'])
        self.assertNotIn(TEXT['en']['linksNotice'], generated['content'])
        self.assertEqual(generated['sourceHash'], before['markdown']['sourceHash'])
