"""Design lag (code/design_lag.py): identifiers a Node states that code at an anchor commit had and live code no
longer has, on temporary Git repositories. Only revising the Node, the term coming back into live code or an
x-notInCode entry clear it; observations do not."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from git_support import GitFixture
from test_artifact_model import ArtifactCase, binding, create_op
from unittest.mock import patch

from inspan.code import design_lag
from inspan.code.design_lag import MAX_FILE_BYTES, edit_vanished, strip_comments, vanished
from inspan.code.scanner import in_migration_folder
from inspan.core.artifact_observation import record_artifact_observation
from inspan.core.not_in_code import FIELD
from inspan.core.query import ModelQuery


class History:
    """committed_changes() of a history whose ChangeSets committed at `stamps`."""

    def __init__(self, *stamps):
        self.stamps = stamps

    def committed_changes(self):
        return [{'committedAt': stamp} for stamp in self.stamps]


DESIGNED = '2021-03-01T00:00:00.000000Z'  # a ChangeSet between the two commits below


class LagCase(ArtifactCase, GitFixture):
    def setUp(self):
        super().setUp()
        self.aid, _, _ = self.register([binding('n_dom_002')])
        self.init_git()
        self.write('src/app.py', "state = 'in_progress'\nHOLD = 'ON_HOLD'\n")
        self.old = self.commit_at('2021-01-01T00:00:00Z')

    def write(self, path, text):
        self.app_file(path, text.encode())

    def commit_at(self, date):
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_AUTHOR_DATE=date,
                   GIT_COMMITTER_DATE=date)
        self.git('add', '--all')
        subprocess.run(['git', '-c', 'core.hooksPath=' + os.devnull, 'commit', '-q', '-m', 'fixture'], cwd=self.repo,
                       env=env, check=True, capture_output=True)
        return self.git('rev-parse', 'HEAD')

    def lag(self, **options):
        options.setdefault('history', History(DESIGNED))
        return vanished(self.project, ModelQuery(self.project), **options)

    def flagged(self, **options):
        result = self.lag(**options)
        self.assertEqual(result['status'], 'checked', result)
        return {item['key']: [t['term'] for t in item['terms']] for item in result['items']}

    def drop(self):
        """Commits code without in_progress after the ChangeSet: HEAD no longer has it, the anchor does."""
        self.write('src/app.py', "state = 'working'\nHOLD = 'ON_HOLD'\n")
        return self.commit_at('2021-06-01T00:00:00Z')

    def node_op(self, node_id, changes, suffix):
        current = ModelQuery(self.project).get_node(node_id)
        return {'opId': 'op_' + suffix, 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'revise',
                'nodeId': node_id, 'expectedRevision': current['revision'], 'changes': changes}

    def revise(self, node_id, changes, suffix):
        self.commit_ops([self.node_op(node_id, changes, suffix)], suffix)


class VanishedTests(LagCase):
    def test_a_term_the_code_dropped_is_lag_and_nothing_is_written(self):
        self.drop()
        before = self.snapshot()
        result = self.lag()
        self.assertEqual(result['status'], 'checked')
        self.assertEqual(result['anchors'][1:], [self.old], 'HEAD first, then the commit before the ChangeSet')
        self.assertEqual([(i['key'], i['terms']) for i in result['items']],
                         [(key, [{'term': 'in_progress', 'state': 'vanished', 'lastSeenAnchor': self.old, 'lastSeenPaths': ['src/app.py']}])
                          for key in ('ARC-008', 'DOM-002')])
        self.assertEqual(self.snapshot(), before)

    def test_tests_migrations_docs_and_comments_keep_nothing_alive(self):
        self.drop()
        self.write('src/app.py', "state = 'working'  # was in_progress\n")
        self.write('src/view.ts', "/*\n  in_progress\n*/\n// in_progress\nconst s = 'http://x';\n")
        self.write('src/test_app.py', "assert state != 'in_progress'\n")
        self.write('src/migrations/0001_states.py', "STATES = ['in_progress']\n")
        self.write('src/README.md', 'in_progress\n')
        self.write('lib/other.py', "in_progress = 1\n")  # outside every registered folder
        self.assertEqual(self.flagged(), {'ARC-008': ['in_progress'], 'DOM-002': ['in_progress']})
        self.assertTrue(in_migration_folder('db/alembic/versions/0001.py'))
        self.assertFalse(in_migration_folder('src/versions/api.py'))

    def test_a_term_only_ever_in_a_block_comment_is_not_lag(self):
        self.write('src/app.py', "state = 'working'\n")
        self.write('src/app.ts', "/*\n  legacy in_progress mapping\n*/\nconst x = 1;\n")
        self.commit_at('2021-02-01T00:00:00Z')  # the anchor: the file is read whole there too
        self.assertEqual(self.flagged(), {})

    def test_python_is_read_as_python(self):
        self.drop()
        for text in ("pages = total // in_progress\n", "PAT = 'assets/*'\nstate = in_progress\nOTHER = '**/*.ts'\n",
                     "x = 'a#b'; y = in_progress\n"):
            self.write('src/app.py', text)
            self.assertEqual(self.flagged(), {}, text)
        self.assertEqual(strip_comments('a.ts', "u = 'http://x'; // in_progress\n"), "u = 'http://x' ;  \n")
        self.assertEqual(strip_comments('a.yml', 'a: b#c  # in_progress\n'), 'a: b#c   \n')
        self.assertEqual(strip_comments('a.html', '<!-- x -->'), '<!-- x -->', 'another syntax is read as it is')

    def test_a_file_past_the_size_limit_is_out_of_the_corpus_at_every_anchor(self):
        self.write('src/app.py', "state = 'working'\n")
        self.write('src/gen.py', "state = 'in_progress'\n" + '#' * MAX_FILE_BYTES)
        self.commit_at('2021-02-01T00:00:00Z')
        self.assertEqual(self.flagged(), {})
        self.assertEqual(edit_vanished(self.project, ModelQuery(self.project), 'src/gen.py', history=History())['items'],
                         [], 'the file is out of the corpus now and at HEAD')

    def test_every_anchor_is_read_however_many_changesets_follow(self):
        self.write('src/app.py', "state = 'working'\n")
        old = self.commit_at('2021-02-01T00:00:00Z')  # the first anchor: no in_progress
        self.write('src/app.py', "state = 'in_progress'\n")
        seen = self.commit_at('2021-03-01T00:00:00Z')
        self.write('src/app.py', "state = 'working'\n")
        self.commit_at('2021-03-15T00:00:00Z')
        stamps = ['2021-02-02T00:00:00Z', '2021-03-02T00:00:00Z']
        for day in range(1, 36):  # unrelated ChangeSets, each after a commit of another file
            self.write('src/other.py', f'n = {day}\n')
            date = f'2021-04-{day % 28 + 1:02d}T{day // 28:02d}:00:00Z'
            self.commit_at(date)
            stamps.append(date.replace(':00:00Z', ':30:00Z'))
        result = self.lag(history=History(*stamps))
        self.assertEqual([(i['key'], [(t['term'], t['lastSeenAnchor']) for t in i['terms']]) for i in result['items']],
                         [('ARC-008', [('in_progress', seen)]), ('DOM-002', [('in_progress', seen)])])
        self.assertIn(old, result['anchors'])

    def test_last_seen_paths_name_every_file(self):
        self.write('src/app.py', "state = 'working'\n")
        names = [f'src/m{n}.py' for n in range(7)]
        for name in names:
            self.write(name, "s = 'in_progress'\n")
        self.commit_at('2021-02-01T00:00:00Z')
        for name in names:
            self.write(name, 's = 1\n')
        [item, _] = self.lag()['items']
        self.assertEqual(item['terms'][0]['lastSeenPaths'], names)

    def test_a_term_the_code_never_had_is_not_lag(self):
        self.drop()
        self.revise('n_dom_002', [{'op': 'add', 'path': '/content/x-codeValues',
                                   'value': {'on_hold': 'ON_HOLD', 'archived': 'ARCHIVED_STATE'}}], 'values')
        self.assertEqual(self.flagged(), {'ARC-008': ['in_progress'], 'DOM-002': ['in_progress']},
                         'ARCHIVED_STATE was never in code; ARC-008 states PATCH, never in code either')

    def test_x_code_values_are_vocabulary(self):
        self.revise('n_dom_002', [{'op': 'add', 'path': '/content/x-codeValues', 'value': {'on_hold': 'ON_HOLD'}}],
                    'values')
        self.write('src/app.py', "state = 'in_progress'\n")
        self.assertEqual(self.flagged(), {'DOM-002': ['ON_HOLD']}, 'HEAD is an anchor: an uncommitted drop counts')

    def test_revising_the_node_clears_it(self):
        self.drop()
        self.revise('n_dom_002', [{'op': 'replace', 'path': '/content/states/1', 'value': 'working'},
                                  {'op': 'replace', 'path': '/content/transitions/0/to', 'value': 'working'},
                                  {'op': 'replace', 'path': '/content/transitions/1/from', 'value': 'working'}], 'rev')
        self.assertEqual(self.flagged(), {'ARC-008': ['in_progress']})

    def test_the_term_coming_back_clears_it(self):
        self.drop()
        self.write('src/states.py', "IN = 'in_progress'\n")  # untracked, unignored: live code
        self.assertEqual(self.flagged(), {})

    def test_an_acknowledgement_clears_its_term_only(self):
        self.revise('n_dom_002', [{'op': 'add', 'path': '/content/x-codeValues', 'value': {'on_hold': 'ON_HOLD'}}],
                    'values')
        self.drop()
        self.revise('n_dom_002', [{'op': 'add', 'path': f'/content/{FIELD}', 'value': [
            {'term': 'in_progress', 'why': 'cases still move through work; the code calls the state working'}]}], 'ack')
        self.assertEqual(self.flagged(), {'ARC-008': ['in_progress']})
        self.write('src/app.py', "state = 'working'\n")
        self.assertEqual(self.flagged(), {'ARC-008': ['in_progress'], 'DOM-002': ['ON_HOLD']})

    def test_observations_and_bindings_do_not_clear_it(self):
        self.drop()
        recorded = record_artifact_observation(self.project, self.aid, outside=None,
                                               reason='checked the file: the design is still right')
        self.assertEqual(recorded['status'], 'recorded')
        self.assertEqual(self.flagged(), {'ARC-008': ['in_progress'], 'DOM-002': ['in_progress']})

    def test_a_malformed_acknowledgement_is_reported_and_acknowledges_nothing(self):
        self.drop()
        path = self.project / 'model/nodes/n_dom_002.json'
        broken = f'"content": {{"{FIELD}": [{{"term": "in_progress"}}],'
        path.write_text(path.read_text().replace('"content": {', broken, 1))
        result = self.lag()
        self.assertEqual([(m['key'], m['index']) for m in result['malformed']], [('DOM-002', 0)])
        self.assertIn('DOM-002', [item['key'] for item in result['items']])

    def test_some_nodes_and_the_default_history(self):
        self.write('src/app.py', "state = 'working'\n")
        self.assertEqual(self.flagged(nodes=['n_dom_002']), {'DOM-002': ['in_progress']})
        result = vanished(self.project, ModelQuery(self.project))  # HistoryQuery of the project
        self.assertEqual((result['status'], result['anchors']), ('checked', [self.old]))

    def test_deprecated_nodes_are_left_out(self):
        self.drop()
        revision = ModelQuery(self.project).get_node('n_arc_008')['revision']
        self.commit_ops([{'opId': 'op_old', 'action': 'transition_node', 'basis': 'user_explicit', 'reason': 'retired',
                          'nodeId': 'n_arc_008', 'expectedRevision': revision,
                          'fromLifecycle': 'approved', 'toLifecycle': 'deprecated'}], 'old')
        self.assertEqual(self.flagged(), {'DOM-002': ['in_progress']})

    def test_budget_and_off(self):
        self.drop()
        calls = []
        read = design_lag.git_read

        def counted(directory, *arguments, **options):
            calls.append(arguments[0])
            return read(directory, *arguments, **options)
        with patch.object(design_lag, 'git_read', counted):
            partial = self.lag(budget_ms=0)
            edit = edit_vanished(self.project, ModelQuery(self.project), 'src/app.py', 'x = 1\n', history=History(),
                                 budget_ms=0)
        self.assertEqual((partial['status'], partial['items']), ('partial', []))
        self.assertEqual(edit, {'status': 'partial', 'items': []})
        self.assertEqual(calls, [], 'past the budget no Git read starts and no file is read')
        (self.repo / '.git').rename(self.repo / 'git-moved')
        off = self.lag()
        self.assertEqual((off['status'], off['reason'], off['items']), ('off', 'NOT_GIT_WORKTREE', []))


class CorpusFolderTests(LagCase):
    def test_deleting_the_artifacts_of_a_folder_keeps_it_in_the_corpus(self):
        self.write('src/app.py', "state = 'working'\n")
        self.write('legacy/states.py', "STATE = 'in_progress'\n")
        aid, _, _ = self.register([], path='legacy/states.py', suffix='legacy')
        self.commit_at('2021-02-01T00:00:00Z')
        (self.repo / 'legacy/states.py').unlink()
        flagged = lambda: {i['key']: [t['term'] for t in i['terms']]  # noqa: E731
                           for i in vanished(self.project, ModelQuery(self.project))['items']}
        self.assertEqual(flagged(), {'ARC-008': ['in_progress'], 'DOM-002': ['in_progress']})
        self.commit_ops([self.delete_op(aid)], 'unregister')
        self.assertEqual(flagged(), {'ARC-008': ['in_progress'], 'DOM-002': ['in_progress']},
                         'the ChangeSet that created the Artifact keeps legacy/ in the corpus')


class ShallowTests(LagCase):
    def test_a_shallow_clone_without_the_commit_before_a_changeset_is_off(self):
        self.drop()
        with tempfile.TemporaryDirectory() as folder:
            clone = Path(folder) / 'clone'
            self.git('clone', '-q', '--depth', '1', 'file://' + self.repo.as_posix(), clone, cwd=folder)
            store = clone / self.project.resolve().relative_to(self.repo)
            result = vanished(store, ModelQuery(store), history=History(DESIGNED))
        self.assertEqual((result['status'], result['reason'], result['items']), ('off', 'GIT_SHALLOW', []))


class NoFoldersTests(ArtifactCase, GitFixture):
    def test_no_registered_folder_is_off(self):
        self.init_git()
        result = vanished(self.project, ModelQuery(self.project), history=History())
        self.assertEqual((result['status'], result['reason']), ('off', 'NO_REGISTERED_FOLDERS'))


class EditTests(LagCase):
    def edit(self, path='src/app.py', text="state = 'working'\n"):
        return edit_vanished(self.project, ModelQuery(self.project), path, text)

    def test_an_edit_that_removes_the_last_use_names_the_nodes(self):
        self.revise('n_dom_002', [{'op': 'add', 'path': '/content/x-codeValues', 'value': {'on_hold': 'ON_HOLD'}}],
                    'values')
        result = self.edit()
        self.assertEqual(result, {'status': 'checked', 'items': [
            {'term': 'ON_HOLD', 'nodes': [{'nodeId': 'n_dom_002', 'key': 'DOM-002'}]},
            {'term': 'in_progress', 'nodes': [{'nodeId': 'n_arc_008', 'key': 'ARC-008'},
                                              {'nodeId': 'n_dom_002', 'key': 'DOM-002'}]}]})
        self.assertEqual(self.edit(str(self.repo / 'src/app.py'))['items'][1]['term'], 'in_progress',
                         'an absolute path names the same file')

    def test_silent_when_other_live_code_still_has_it(self):
        self.write('src/states.py', "IN = 'in_progress'\nHOLD = 'ON_HOLD'\n")
        self.assertEqual(self.edit()['items'], [])

    def test_silent_outside_the_corpus_and_for_new_files(self):
        self.write('src/test_app.py', "x = 'in_progress'\n")
        self.commit_at('2021-02-01T00:00:00Z')
        self.assertEqual(self.edit('src/test_app.py', 'x = 1\n')['items'], [])
        self.assertEqual(self.edit('src/new.py', 'x = 1\n')['items'], [])

    def test_an_acknowledged_term_is_not_named(self):
        self.revise('n_dom_002', [{'op': 'add', 'path': f'/content/{FIELD}', 'value': [
            {'term': 'in_progress', 'why': 'cases still move through work; the code calls the state working'}]}], 'ack')
        self.assertEqual(self.edit()['items'], [{'term': 'in_progress', 'nodes': [{'nodeId': 'n_arc_008',
                                                                                    'key': 'ARC-008'}]}])


if __name__ == '__main__':
    unittest.main()


class RenameLagTests(LagCase):
    def test_missing_replacement_is_reported_without_a_historical_anchor(self):
        query = ModelQuery(self.project)
        query.nodes['n_dom_002']['content'][FIELD] = [{'term': 'in_progress', 'why': 'The active state remains, but the application renamed its identifier', 'now': 'active_order'}]
        result = vanished(self.project, query, history=History(DESIGNED))
        terms = next(item['terms'] for item in result['items'] if item['nodeId'] == 'n_dom_002')
        self.assertIn({'term': 'in_progress', 'now': 'active_order', 'state': 'now_missing'}, terms)
        self.write('src/app.py', 'active_order = True\n')
        result = vanished(self.project, query, history=History(DESIGNED))
        self.assertFalse(any(term.get('state') == 'now_missing' for item in result['items'] for term in item['terms']))
