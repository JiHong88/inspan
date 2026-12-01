"""Claude Code PostToolUse hook: read-only feedback for one edited file, silent otherwise, always exit 0."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time

from test_artifact_model import binding
from test_artifact_units import scoped, unit
from test_cli import CLI
from test_drift import DriftCase
from unittest.mock import patch

from inspan.core import apply_engine
from inspan.ai import claude_hook
from inspan.core import model_store
from inspan.ai.claude_hook import CANDIDATES_SHOWN, hook_output, no_node, post_edit_feedback
from inspan.core.query import ModelQuery
from inspan.code.implementation_check import implementation_check
from inspan.core.model_store import project_lock, read_snapshot
from inspan.report.open_items import open_items
from inspan.core.rollback import prepare_rollback
from inspan.code.unit_scan import CANDIDATE_LIMIT


def run_hook(stdin, cwd=None, **variables):
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    env.pop('INSPAN_DEBUG', None)
    env.pop('CLAUDE_PROJECT_DIR', None)
    env.update(variables)
    data = stdin if isinstance(stdin, bytes) else json.dumps(stdin).encode()
    return subprocess.run([*CLI, 'hook', 'claude-post-edit'], input=data, cwd=cwd or tempfile.gettempdir(),
                          env=env, capture_output=True, timeout=60)


class HookCase(DriftCase):
    def setUp(self):
        super().setUp()
        self.app = self.project.parent.resolve()
        self.session()  # as a hook run by hand: the session's project folder is not known

    def session(self, folder=None):
        """Sets or clears CLAUDE_PROJECT_DIR, the project folder of the session a hook runs for, until the test ends."""
        if not hasattr(self, 'environment'):
            self.environment = patch.dict(os.environ)
            self.environment.start()
            self.addCleanup(self.environment.stop)
        os.environ.pop('CLAUDE_PROJECT_DIR', None)
        if folder is not None:
            os.environ['CLAUDE_PROJECT_DIR'] = str(folder)

    def worktree(self, name='agent'):
        """A linked Git worktree of the application's repository on a new branch at HEAD, outside the application:
        (its application folder, its `.inspan`). Like a new clone it has no runtime lock file (Git ignores it)."""
        outside = tempfile.TemporaryDirectory(prefix='inspan-worktree-')
        self.addCleanup(outside.cleanup)
        folder = Path(outside.name).resolve() / name
        self.git('worktree', 'add', '-q', '-b', name, folder)
        return folder, folder / '.inspan'

    def payload_at(self, app, rel, **fields):
        return {**self.payload(rel), 'cwd': str(app), 'tool_input': {'file_path': str(app / rel), 'old_string': 'x',
                                                                     'new_string': 'y'}, **fields}

    def change(self, node_id, suffix):
        """One committed ChangeSet that changes a Node, applied a second after the last one made here: its ID."""
        node = ModelQuery(self.project).get_node(node_id)
        op = {'opId': 'op_change', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'design change',
              'nodeId': node_id, 'expectedRevision': node['revision'],
              'changes': [{'op': 'replace', 'path': '/title', 'value': f"{node['title']} ({suffix})"}]}
        self.applied = getattr(self, 'applied', 0) + 1
        with patch.object(apply_engine, 'timestamp', return_value=f'2099-01-01T00:00:{self.applied:02d}Z'):
            return self.commit_ops([op], suffix)[0]['id']

    def payload(self, rel, tool='Edit', **tool_input):
        key = 'notebook_path' if tool == 'NotebookEdit' else 'file_path'
        base = {'old_string': 'x', 'new_string': 'y'} if tool == 'Edit' else {}
        return {'session_id': 's', 'hook_event_name': 'PostToolUse', 'cwd': str(self.app), 'tool_name': tool,
                'tool_input': {key: str(self.app / rel), **base, **tool_input}, 'tool_response': {}}

    def feedback(self, rel, tool='Edit', **tool_input):
        return post_edit_feedback(self.payload(rel, tool, **tool_input))

    def delegated(self, rel, agent_type='general-purpose', **fields):
        """The note of an edit a sub-agent made: the hook input carries `agent_id` there."""
        return post_edit_feedback({**self.payload(rel), 'agent_id': 'agent-1', 'agent_type': agent_type, **fields})

    def todo(self, data=b'LIMIT = 120\n\n\ndef add(): ...\n', units=None):
        self.app_file('src/todo.py', data)
        units = units or [unit('tmp:limit', 'LIMIT', kind='symbol'), unit('tmp:gone', 'OLD_NAME', kind='symbol')]
        aid, _, _ = self.create_units(units, [scoped(u['tempId']) for u in units] + [binding('n_feat_012', 'verifies')],
                                      suffix='todo', path='src/todo.py')
        return aid


class FeedbackTests(HookCase):
    def test_missing_unit_names_the_unit_and_the_linked_nodes(self):
        aid = self.todo()
        text = self.feedback('src/todo.py')
        self.assertIn('src/todo.py', text)
        self.assertIn(aid, text)
        self.assertIn('symbol:OLD_NAME is not found', text)
        self.assertIn('Bound to: PRD-003 [n_prd_003] L2 implements.', text)
        self.assertIn('Linked Nodes: PRD-003 [n_prd_003] L2 implements, FEAT-012 [n_feat_012] L6 verifies.', text)
        self.assertIn('through a Proposal', text)
        self.assertIn('did not change the model or block the edit', text)
        self.assertNotIn('LIMIT', text, 'found units are not reported')

    def test_silent_when_units_are_found_and_the_edit_adds_no_undeclared_name(self):
        self.todo(units=[unit('tmp:limit', 'LIMIT', kind='symbol')])
        before = read_snapshot(self.project)
        self.assertIsNone(self.feedback('src/todo.py', old_string='LIMIT = 1', new_string='LIMIT = 120'))
        self.assertEqual(read_snapshot(self.project), before)

    def test_undeclared_names_are_reported_only_when_the_edit_introduced_them(self):
        self.todo(units=[unit('tmp:limit', 'LIMIT', kind='symbol')])
        text = self.feedback('src/todo.py', old_string='', new_string='def add(): ...\n')
        self.assertIn('New names no unit declares: symbol add (line 4)', text)
        self.assertIn('Linked Nodes:', text)
        self.assertIsNone(self.feedback('src/todo.py', old_string='def add(): pass', new_string='def add(): ...'),
                          'a name the edit replaced was already there')
        multi = self.feedback('src/todo.py', 'MultiEdit', edits=[{'old_string': 'a', 'new_string': 'b'},
                                                                 {'old_string': '', 'new_string': 'def add(): ...'}])
        self.assertIn('symbol add', multi)
        self.assertIn('symbol add', self.feedback('src/todo.py', 'Write', content='LIMIT = 120\n\n\ndef add(): ...\n'))

    def test_java_units_and_describe_qualified_tests_get_notes(self):
        rel = 'api/src/test/java/com/shop/InboundTest.java'
        self.app_file(rel, b'package com.shop;\n\nclass InboundTest {\n    @Test\n    void lists() {}\n\n    @Test\n    void creates() {}\n}\n')
        self.create_units([unit('tmp:case', 'lists', kind='test'), unit('tmp:old', 'renamed', kind='test')],
                          [scoped('tmp:case', relation='verifies'), scoped('tmp:old', relation='verifies')],
                          suffix='java', path=rel)
        text = self.feedback(rel, old_string='', new_string='    @Test\n    void creates() {}\n')
        self.assertIn('Declared unit test:renamed is not found', text)
        self.assertIn('New names no unit declares: test creates (line 8)', text)
        self.app_file('web/cart.test.ts', b'describe("cart", () => {\n  it("adds", () => {});\n  it("removes", () => {});\n});\n')
        self.create_units([unit('tmp:adds', 'adds', kind='test')], [scoped('tmp:adds', relation='verifies')],
                          suffix='jstest', path='web/cart.test.ts')
        text = self.feedback('web/cart.test.ts', old_string='', new_string='  it("removes", () => {});\n')
        self.assertIn('test cart > removes (line 3)', text, 'matched by the own title the edit wrote')
        self.assertNotIn('adds', text, 'a unit declared by its own title is found')

    def test_candidates_are_capped(self):
        names = [f'f{i}' for i in range(CANDIDATES_SHOWN + 2)]
        source = 'LIMIT = 1\n' + ''.join(f'def {n}(): ...\n' for n in names)
        self.todo(source.encode(), units=[unit('tmp:limit', 'LIMIT', kind='symbol')])
        text = self.feedback('src/todo.py', 'Write', content=source)
        self.assertIn('symbol f4 (line 6) and 2 more.', text)
        self.assertNotIn('f5', text)

    def test_a_new_name_past_the_candidate_limit_is_still_reported(self):
        old = 'LIMIT = 1\n' + ''.join(f'def f{i}(): ...\n' for i in range(CANDIDATE_LIMIT + 5))
        self.todo((old + 'def added(): ...\n').encode(), units=[unit('tmp:limit', 'LIMIT', kind='symbol')])
        text = self.feedback('src/todo.py', old_string='', new_string='def added(): ...\n')
        self.assertIn(f'symbol added (line {CANDIDATE_LIMIT + 7})', text)

    def test_file_level_binding_names_the_linked_nodes(self):
        # scan --suggest-out and bulk batches register files without units: the binding is all there is to report.
        self.app_file('src/app.py', b'def handler(): ...\n')
        aid, _, _ = self.register([binding(), binding('n_feat_012', 'verifies', 'suggested')], path='src/app.py')
        before = read_snapshot(self.project)
        text = self.feedback('src/app.py', 'Write', content='def handler(): ...\n')
        self.assertEqual(text.splitlines()[:2], [
            f'Inspan note on src/app.py (registered Artifact {aid}, file-level binding):',
            '- This file is linked to: PRD-003 [n_prd_003] L2 implements, FEAT-012 [n_feat_012] L6 verifies.'])
        self.assertIn('through a Proposal', text)
        self.assertNotIn('New names', text, 'a file without units gets no unit candidates')
        self.assertIn('did not change the model or block the edit', text)
        self.assertEqual(read_snapshot(self.project), before)

    def test_file_level_registration_without_bindings_stays_quiet(self):
        self.app_file('src/app.py', b'def handler(): ...\n')
        self.register([], path='src/app.py')
        self.assertIsNone(self.feedback('src/app.py', 'Write', content='def handler(): ...\n'))

    def test_unregistered_file_in_a_registered_folder_needs_git_and_skips_ignored_paths(self):
        self.todo(units=[unit('tmp:limit', 'LIMIT', kind='symbol')])
        self.app_file('src/helper.py', b'def help(): ...\n')
        self.assertIsNone(self.feedback('src/helper.py'), 'without Git the unregistered check is silent, as in drift')
        self.init_git()
        text = self.feedback('src/helper.py')
        self.assertIn('Inspan note on src/helper.py:\n- This file is not registered', text)
        self.assertIn('register it through a Proposal', text)
        self.app_file('lib/other.py', b'x = 1\n')
        self.assertIsNone(self.feedback('lib/other.py'), 'a folder without registered Artifacts')
        (self.app / '.gitignore').write_text('src/*.gen.py\n')
        self.app_file('src/out.gen.py', b'x = 1\n')
        self.assertIsNone(self.feedback('src/out.gen.py'), '.gitignore is the filter')
        config = json.loads((self.project / 'config.json').read_text())
        config['implementation'] = {'ignore': ['src/scratch_*']}
        (self.project / 'config.json').write_text(json.dumps(config))
        self.app_file('src/scratch_a.py', b'x = 1\n')
        self.assertIsNone(self.feedback('src/scratch_a.py'), 'implementation.ignore paths are not implementation')

    def test_a_managed_project_notes_the_first_code_file_of_a_new_folder_without_git(self):
        """Config implementation.managed: the one edited file is judged alone (code under managed.roots), so the first
        file of a folder that holds no registered Artifact gets a note, outside a Git worktree too. The note names
        the command that drafts its registration and binding for the newest ChangeSet that changed an
        implementation-layer Node, into the draft file open-items names for the same state, and the one submit
        command (`inspan change <draft> --observe --wait 30`: it waits for a store another session holds). While
        another completed ChangeSet owes code (two or more, or one that is not the newest) it picks none."""
        for rel in ('lib/first.py', 'lib/test_first.py', 'README.md', 'vite.config.js', 'design/notes.py',
                    'node_modules/pkg/index.js', 'dist/out.js', '.cache/tool.py', 'lib/.env'):
            self.app_file(rel, b'def first(): ...\n')
        self.assertIsNone(self.feedback('lib/first.py'), 'not managed: a folder without registered Artifacts')
        self.manage()
        before = read_snapshot(self.project)
        text = self.feedback('lib/first.py', 'Write', content='def first(): ...\n')

        def coverage_next():  # what open-items says of the same file in the same state
            return next(item['next'] for item in open_items(self.project)['categories']['coverage']['items']
                        if item.get('path') == 'lib/first.py')

        register = re.search(r'`inspan drift --suggest-out (design/register-\d+\.proposal\.json)`', text).group(1)
        self.assertEqual(text.splitlines(), [
            'Inspan note on lib/first.py:',
            '- This file is not registered, and this project registers every code file under '
            'implementation.managed.roots and binds it to the Node it implements or verifies. Draft its registration '
            f'with `inspan drift --suggest-out {register}` (a new file), review the draft, then `inspan change '
            f'{register} --observe --wait 30`. That draft is `basis: inferred` and confirms no binding: bind the file with a '
            f'`basis: authored` Proposal once a design change names the Node it implements or verifies. {no_node()}',
            'This note is read-only: it did not change the model or block the edit.'])
        self.assertEqual(coverage_next(), f'inspan drift --suggest-out {register}', 'the draft open-items names')
        self.assertEqual(read_snapshot(self.project), before)
        self.assertIn('not registered', self.feedback('lib/test_first.py'))
        for rel in ('README.md', 'vite.config.js', 'design/notes.py', 'node_modules/pkg/index.js', 'dist/out.js',
                    '.cache/tool.py', 'lib/.env'):
            self.assertIsNone(self.feedback(rel), f'{rel}: not code a managed project registers')
        self.touch_node('requirement')
        self.assertIn('inspan drift --suggest-out', self.feedback('lib/first.py'), 'an L2 change asks for no code')
        first = self.change('n_feat_012', 'first')

        def drafted(change_id, why=None):
            """The note names `inspan finish` of `change_id`; open-items names the step-by-step draft of the same
            ChangeSet. Returns the draft file."""
            said = self.feedback('lib/first.py')
            self.assertIn(f'Once the code and its tests are written, register, bind and observe them with `inspan '
                          f'finish {change_id}` (where it asks which Node a file was written for: --bind PATH=KEY); it '
                          f'prints the test step. {no_node()}', said, why)
            found = re.fullmatch(rf'inspan implementation-check {change_id} --suggest-out '
                                 rf'(design/bind-{change_id[4:12]}-\d+\.proposal\.json)', coverage_next())
            self.assertIsNotNone(found, why or coverage_next())
            return found.group(1)

        round_one = drafted(first)
        self.applied += 1
        with patch.object(apply_engine, 'timestamp', return_value=f'2099-01-01T00:00:{self.applied:02d}Z'):
            change, meta, _ = self.commit_ops([
                {'opId': 'op_spec', 'action': 'create_node', 'basis': 'user_explicit', 'reason': 'New work',
                 'tempId': 'tmp:spec', 'node': {'layer': 'L6', 'type': 'feature_spec', 'title': 'Export the list',
                                                'content': {'description': 'Export the list.'}}}], 'second')
        second, export = change['id'], ModelQuery(self.project).get_node(meta['temporaryIds']['tmp:spec'])
        self.touch_node('later_requirement')
        # Two completed ChangeSets owe code now (FEAT-012 of the first, the new spec of the second): nothing says
        # which one this file was written for, so the note picks neither. It lists them and names the file.
        said = self.feedback('lib/first.py')
        title = ModelQuery(self.project).get_node('n_feat_012')['title']
        form = re.search(r"--suggest-out (design/bind-first-\d+\.proposal\.json) --file lib/first\.py`", said).group(1)
        self.assertIn('Nothing says which ChangeSet this file was written for, so this note picks none (still owing '
                      f"code: {second} ({export['key']} Export the list), {first} (FEAT-012 {title})). Draft its "
                      'registration and binding for the ChangeSet you wrote it for with `inspan implementation-check '
                      f"'<chg>' --suggest-out {form} --file lib/first.py` (a new file: replace <chg> with that "
                      'ChangeSet, and repeat --file for the other files you wrote for it), review the draft, then '
                      f'`inspan change {form} --observe --wait 30`. {no_node()}', said)
        self.assertNotIn(f'inspan implementation-check {second} ', said, 'the newest ChangeSet is not picked silently')
        self.assertEqual(coverage_next(), f"inspan implementation-check '<chg>' --suggest-out {form} --file lib/first.py",
                         'open-items names the same command form')
        unedited = subprocess.run([*CLI, *shlex.split(coverage_next())[1:]], cwd=self.app, capture_output=True, text=True,
                                  encoding='utf-8', timeout=120)
        self.assertEqual((unedited.returncode, json.loads(unedited.stderr)['error']['code'], unedited.stdout),
                         (2, 'UNKNOWN_CHANGESET', ''), 'the command is refused until the ChangeSet is named')
        named = subprocess.run([*CLI, *shlex.split(coverage_next().replace('<chg>', first))[1:]], cwd=self.app,
                               capture_output=True, text=True, encoding='utf-8', timeout=120)
        self.assertEqual(named.returncode, 1, named.stderr)  # incomplete until the draft is submitted
        drafted_file = self.app / form  # named after the file: the ChangeSet is the one thing to replace
        self.assertEqual([(op['artifact']['path'], [b['nodeId'] for b in op['artifact']['bindings']])
                          for op in json.loads(drafted_file.read_text(encoding='utf-8'))['operations']],
                         [('lib/first.py', ['n_feat_012'])], 'with the ChangeSet named, the one file bound to its Node')
        drafted_file.unlink()
        self.apply(prepare_rollback(self.project, second, 'not this way'))
        self.assertNotEqual(drafted(first, 'a reverted ChangeSet is not named'), round_one,
                            'ChangeSets were committed since: a new round, a new file')
        self.manage(roots=['src'])
        self.assertIsNone(self.feedback('lib/first.py'), 'outside managed.roots')
        self.manage()
        self.init_git()
        drafted(first, 'an untracked file Git does not ignore')
        (self.app / '.gitignore').write_text('lib/*.gen.py\n')
        self.app_file('lib/out.gen.py', b'x = 1\n')
        self.assertIsNone(self.feedback('lib/out.gen.py'), 'inside a Git worktree .gitignore still filters')

    def test_a_managed_note_picks_no_change_set_while_an_older_one_owes_code(self):
        """One completed ChangeSet owes code and a newer one that changed an implementation-layer Node has its code.
        The edited file may be the code that is owed or one more file of the newest work, and the unfiltered draft
        of the ChangeSet a note named would bind it to that ChangeSet's Node: the note picks neither, says both and
        gives the command form that names the file, with a draft named after the file. open-items says the same."""
        self.manage(lifecycles=['draft'])
        self.app_file('src/api.py', b'def api(): ...\n')
        self.register([binding('n_arc_008')], path='src/api.py', suffix='api')
        old = self.change('n_feat_012', 'old')  # a draft now, without code
        new = self.change('n_arc_008', 'new')  # the newest change: a draft with its code
        self.app_file('lib/first.py', b'def first(): ...\n')
        said = self.feedback('lib/first.py')
        title = ModelQuery(self.project).get_node('n_feat_012')['title']
        form = re.search(r'--suggest-out (design/bind-first-\d+\.proposal\.json) --file lib/first\.py`', said).group(1)
        self.assertIn('Nothing says which ChangeSet this file was written for, so this note picks none (still owing '
                      f'code: {old} (FEAT-012 {title}); the newest ChangeSet that changed an implementation-layer Node, '
                      f'{new}, owes none). Draft its registration and binding for the ChangeSet you wrote it for with '
                      f"`inspan implementation-check '<chg>' --suggest-out {form} --file lib/first.py` (a new file: "
                      'replace <chg> with that ChangeSet, and repeat --file for the other files you wrote for it), '
                      f'review the draft, then `inspan change {form} --observe --wait 30`. {no_node()}', said)
        for change_id in (old, new):
            self.assertNotIn(f'inspan implementation-check {change_id} ', said, 'neither ChangeSet is picked silently')
        coverage = open_items(self.project)['categories']['coverage']
        self.assertEqual(next(item['next'] for item in coverage['items'] if item.get('path') == 'lib/first.py'),
                         f"inspan implementation-check '<chg>' --suggest-out {form} --file lib/first.py")
        self.assertEqual((coverage['owing']['total'], coverage['owing']['newest']), (1, new))
        # A list cut short says where the whole one is.
        many = [{'changeSetId': f'chg_{number}', 'nodes': [{'key': f'FEAT-{number:03d}', 'title': 'T'}]} for number in range(7)]
        cut = claude_hook._draft_hint(None, False, 'design/bind-first-1.proposal.json', 'app', many, 'lib/first.py', 'chg_0')
        self.assertIn('chg_4 (FEAT-004 T) and 2 more; `inspan open-items --project app` lists every Node that owes code '
                      'with its ChangeSet). Draft its registration', cut)
        # The unfiltered draft of the ChangeSet that owes code, which a note used to name, binds the file to nothing.
        draft = implementation_check(self.project, old, suggest=True)['suggestedProposal']
        self.assertEqual(([(op['artifact']['path'], op['artifact']['bindings']) for op in draft['proposal']['operations']],
                          draft['warning'].split('.')[0]),
                         ([('lib/first.py', [])], f'A newer ChangeSet changed implementation-layer Nodes: {new}'))

    def test_the_commands_of_a_managed_note_run_from_the_session_folder(self):
        """The agent runs a note's commands from its session folder (`cwd` of the hook input). Above the application
        (the top of a monorepo, where no `.inspan` is found) every command also names the application with --project.
        Each printed command runs as it is from that folder; a file written for no Node is sent to
        implementation.ignore."""
        self.app_file('lib/first.py', b'def first(): ...\n')
        self.manage()
        chg = self.change('n_feat_012', 'first')

        def commands(cwd):
            text = post_edit_feedback({**self.payload('lib/first.py'), 'cwd': str(cwd)})
            *found, config = re.findall(r'`(inspan [^`]+)`', text)
            self.assertIn(no_node(config.removeprefix('inspan config --effective')), text)
            return found, config

        def run(command, cwd):
            words = shlex.split(command)
            return subprocess.run([*CLI, *words[1:]], cwd=cwd, capture_output=True, text=True, encoding='utf-8', timeout=120)

        found, config = commands(self.app)
        self.assertEqual((found, config), ([f'inspan finish {chg}'], 'inspan config --effective'))
        self.assertEqual(commands(self.app / 'lib')[0], found, 'below the application: the project is found above')
        above, config = commands(self.app.parent)
        option = f'--project {shlex.quote(self.app.name)}'
        self.assertEqual(above, [f'inspan finish {chg} {option}'])
        self.assertEqual(config, f'inspan config --effective {option}')
        self.assertEqual(run(config, self.app.parent).returncode, 0)
        ran = run(above[0] + ' --format json', self.app.parent)
        self.assertNotIn('Traceback', ran.stderr)
        self.assertEqual(json.loads(ran.stdout)['changeSetId'], chg, 'the command runs as printed from above')
        self.assertEqual(commands(self.app / 'gone')[0], found, 'an unusable cwd: as from the application folder')

    def test_a_managed_project_says_nothing_of_an_empty_or_linked_code_file(self):
        """An empty code file (an empty `__init__.py`, whitespace alone) has nothing to bind and a symlink is the
        file it points to: no note asks to register or bind one, as the check, the draft and coverage ask for none."""
        from fs_support import symlink_or_skip
        for rel, data in (('lib/__init__.py', b''), ('lib/blank.py', b'\n  \n'), ('lib/first.py', b'def first(): ...\n'),
                          ('lib/registered.py', b'')):
            self.app_file(rel, data)
        symlink_or_skip(self, self.app / 'lib/alias.py', 'first.py')
        self.register([], path='lib/registered.py', suffix='empty')
        self.manage()
        self.assertIn('not registered', self.feedback('lib/first.py'))
        for rel in ('lib/__init__.py', 'lib/blank.py', 'lib/alias.py', 'lib/registered.py'):
            self.assertIsNone(self.feedback(rel), rel)
        self.app_file('lib/__init__.py', b'from .first import first\n')
        self.assertIn('not registered', self.feedback('lib/__init__.py'), 'once it holds code it is a code file')

    def test_a_managed_project_notes_a_registered_file_that_no_binding_links(self):
        """Config implementation.managed: a registered code file with no binding at all gets a note that asks for a
        Proposal binding it (no draft binds a registered file), naming the newest ChangeSet that changed an
        implementation-layer Node. Without the key it stays quiet; a bound, dead or non-code file is as before."""
        for rel in ('src/app.py', 'src/dead.py', 'src/linked.py', 'README.md'):
            self.app_file(rel, b'def handler(): ...\n')
        aid, _, _ = self.register([], path='src/app.py', suffix='app')
        dead, _, _ = self.register([], path='src/dead.py', suffix='dead')
        self.commit_ops([self.update_op(dead, [{'op': 'add', 'path': '/condition',
                                                'value': {'state': 'dead', 'reason': 'Unused'}}])], 'dead_code')
        self.register([binding('n_feat_012')], path='src/linked.py', suffix='linked')
        self.register([], path='README.md', suffix='readme')
        self.assertIsNone(self.feedback('src/app.py'), 'not managed: quiet')
        self.manage()
        said = 'This project links every code file under implementation.managed.roots to a Node. '
        self.assertEqual(self.feedback('src/app.py').splitlines(), [
            f'Inspan note on src/app.py (registered Artifact {aid}):',
            'No Node is linked to this file.',
            said + 'Bind it through a Proposal (update_artifact adding a binding) once a design change names the Node '
                   f'it implements or verifies. {no_node()}',
            'This note is read-only: it did not change the model or block the edit.'])
        chg = self.change('n_feat_012', 'spec')
        before = read_snapshot(self.project)
        text = self.feedback('src/app.py')
        bind = (f"When you wrote it for a Node that {chg} changed, bind it with `inspan finish {chg} --bind "
                f"'src/app.py=<KEY>'` once the code and its tests are written (it observes them and prints the test "
                f"step). {no_node()}")
        self.assertIn(said + bind, text)
        self.assertEqual(read_snapshot(self.project), before, 'the hook wrote nothing')
        self.assertIsNone(self.feedback('src/dead.py'), 'a dead file owes no binding')
        self.assertIsNone(self.feedback('README.md'), 'a registered doc is not code')
        linked = self.feedback('src/linked.py')
        self.assertIn('file-level binding', linked)
        self.assertNotIn('forChangeSet', linked, 'a bound file gets the note it always got')
        # A file that declares units gets its unit notes first, then the same sentence in place of the Proposal reminder.
        self.app_file('src/units.py', b'LIMIT = 1\n')
        self.create_units([unit('tmp:gone', 'OLD_NAME', kind='symbol')], [], suffix='units', path='src/units.py')
        text = self.feedback('src/units.py').splitlines()
        self.assertIn('symbol:OLD_NAME is not found', text[1])
        self.assertEqual(text[2], 'No Node is linked to this file.')
        self.assertEqual(text[3], said + bind.replace("'src/app.py=", "'src/units.py="))
        # Two completed ChangeSets that owe code: neither is named as the one; both are listed.
        other = self.change('n_arc_008', 'api')
        listed = self.feedback('src/app.py')
        self.assertIn(f'(`basis: authored` with `forChangeSet` naming the ChangeSet that changed that Node; still owing '
                      f'code: {other} (ARC-008 ', listed)
        self.assertIn(f'), {chg} (FEAT-012 ', listed)
        self.assertNotIn('`forChangeSet: chg_', listed)

    def test_a_sub_agent_is_told_to_report_and_gets_no_command(self):
        """`agent_id` in the hook input: the edit was made by a sub-agent. Its draft would hold the files of every
        other agent, and it does not know the ChangeSet, so a managed note prints no draft or submit command: it
        says to run no inspan command and to report the paths and the Node key or ChangeSet to the agent that
        delegated, with what still owes code to choose from. Without `agent_id` the note is the one with commands."""
        self.manage(lifecycles=['draft'])
        self.app_file('lib/first.py', b'def first(): ...\n')
        self.app_file('src/app.py', b'def handler(): ...\n')
        aid, _, _ = self.register([], path='src/app.py', suffix='app')
        report = ('{who}: run no inspan command for it (no draft, no `inspan change`); the agent that delegated to you '
                  'links the code. When you finish, report to that agent every code file you wrote or changed (this '
                  'one: {path}) and the Node key or ChangeSet each was written for, as your task names it. {known} Say '
                  'so in the report when a file was written for no Node (a build script).')

        def said(path, known, who='You run as a sub-agent (general-purpose)'):
            return report.format(who=who, path=path, known=known)

        self.assertEqual(self.delegated('lib/first.py').splitlines(), [
            'Inspan note on lib/first.py:',
            '- This file is not registered, and this project registers every code file under '
            'implementation.managed.roots and binds it to the Node it implements or verifies. '
            + said('lib/first.py', 'No Node of this model owes code now.'),
            'This note is read-only: it did not change the model or block the edit.'])
        first = self.change('n_feat_012', 'first')  # a draft now: it owes code
        second = self.change('n_arc_008', 'second')
        title = {key: ModelQuery(self.project).get_node(key)['title'] for key in ('n_feat_012', 'n_arc_008')}
        before = read_snapshot(self.project)
        known = (f"Still owing code in this model: {second} (ARC-008 {title['n_arc_008']}), "
                 f"{first} (FEAT-012 {title['n_feat_012']}).")
        text = self.delegated('lib/first.py')
        self.assertIn(said('lib/first.py', known), text)
        for word in ('--suggest-out', 'implementation-check', 'inspan drift', '--observe', 'implementation.ignore',
                     'update_artifact'):
            self.assertNotIn(word, text, 'no command for a sub-agent')
        # A registered file without a binding: the same report in place of the Proposal it would be bound with.
        self.assertEqual(self.delegated('src/app.py').splitlines(), [
            f'Inspan note on src/app.py (registered Artifact {aid}):',
            'No Node is linked to this file.',
            'This project links every code file under implementation.managed.roots to a Node. ' + said('src/app.py', known),
            'This note is read-only: it did not change the model or block the edit.'])
        # `agent_type` is repeated only when it is a plain name; `agent_id` alone decides.
        for agent_type in (None, 7, 'x`; inspan change', 'a\nb', 'n' * 65):
            self.assertIn(said('lib/first.py', known, 'You run as a sub-agent'),
                          self.delegated('lib/first.py', agent_type=agent_type), agent_type)
        plain = self.feedback('lib/first.py')
        for fields in ({'agent_type': 'reviewer'}, {'agent_id': ''}, {'agent_id': None}, {'agent_id': 3}):
            self.assertEqual(post_edit_feedback({**self.payload('lib/first.py'), **fields}), plain,
                             'a main session (also one started with --agent): the note with its commands')
        self.assertIn("`inspan implementation-check '<chg>' --suggest-out ", plain)
        self.assertEqual(read_snapshot(self.project), before, 'the hook wrote nothing')
        # What is not a managed note is the same for a sub-agent: unit notes, a bound file, a project that is not managed.
        self.app_file('src/linked.py', b'def handler(): ...\n')
        self.register([binding('n_feat_012')], path='src/linked.py', suffix='linked')
        self.assertEqual(self.delegated('src/linked.py'), self.feedback('src/linked.py'))
        # More than the note shows: the list is cut like every other list of ChangeSets that owe code.
        debts = {'changeSets': [{'changeSetId': f'chg_{number}', 'nodes': [{'key': f'FEAT-{number:03d}', 'title': 'T'}]}
                                for number in range(7)], 'nodes': []}
        self.assertIn('chg_4 (FEAT-004 T) and 2 more. Say so', claude_hook._report_hint('lib/first.py', '', debts))
        self.assertNotIn('owing', claude_hook._report_hint('lib/first.py', '', None), 'the history could not be read')

    def test_a_sub_agent_note_of_a_project_that_is_not_managed_is_unchanged(self):
        self.todo()
        self.app_file('src/helper.py', b'def help(): ...\n')
        self.init_git()
        for rel in ('src/todo.py', 'src/helper.py'):
            self.assertEqual(self.delegated(rel), self.feedback(rel))
            self.assertNotIn('sub-agent', self.feedback(rel))

    def test_a_file_in_a_worktree_that_is_not_the_sessions_own_says_so(self):
        """A linked Git worktree holds its own checked-out copy of `.inspan`, without the design changes other
        worktrees have not committed. A managed note there says so: write code only and link after the merge, unless
        the ChangeSet of the task is in the copy. With no implementation ChangeSet in the copy it names the cause.
        A session that itself works in that worktree (no `agent_id`, CLAUDE_PROJECT_DIR in it) gets the sentence
        open-items gives there: the cause, or when to link in this copy."""
        self.manage(lifecycles=['draft'])
        self.app_file('lib/first.py', b'def first(): ...\n')
        self.init_git()
        self.git_commit()
        chg = self.change('n_feat_012', 'first')  # the design change: applied in the main checkout, not committed
        wt, store = self.worktree()
        (wt / 'lib' / 'second.py').write_bytes(b'def second(): ...\n')

        def note(app, rel, **fields):
            return post_edit_feedback(self.payload_at(app, rel, **fields))

        self.assertIn('no runtime lock file yet', note(wt, 'lib/second.py'), 'a new worktree: the one fixed line')
        self.assertFalse(store.with_name('.inspan.lock').exists())
        open_items(store)  # the first inspan command in the worktree creates its lock file
        where = (f'- This file is in the Git worktree {wt}, which has its own checked-out copy of .inspan: a design '
                 'change that is not committed on its branch is not in that copy.')
        cause = (' No ChangeSet of that copy changed an implementation-layer Node: the design change this file was '
                 'written for is most likely not committed or merged here.')
        rule = (' Write code only here and link it after the merge, in the main checkout, unless the ChangeSet named '
                'in your task is in this copy (`inspan log` lists them): only then do the commands of this note apply '
                'here.')
        lines = note(wt, 'lib/second.py').splitlines()
        self.assertEqual((lines[0], lines[1], len(lines)), ('Inspan note on lib/second.py:', where + cause + rule, 4))
        self.assertIn('`inspan drift --suggest-out ', lines[2], 'the copy has no ChangeSet to draft a binding for')
        self.assertNotIn(chg, '\n'.join(lines), 'the uncommitted ChangeSet of the main checkout is not in the copy')
        # The session's own workspace is this worktree: a normal session, a sub-agent of it is still told. With no
        # implementation ChangeSet in the copy the note still names the likely cause, as open-items does.
        own = ('- ' + open_items(store)['categories']['coverage']['worktree']['note'])
        self.assertIn(f'This application is in the Git worktree {wt} and its copy of .inspan holds no ChangeSet', own)
        for folder in (wt, wt / 'lib'):
            self.session(folder)
            self.assertEqual(note(wt, 'lib/second.py').splitlines()[1], own)
            self.assertNotIn('Write code only here', note(wt, 'lib/second.py'))
        report = ' Say in your report that the file is in this worktree: its code is linked after the merge, in the main checkout.'
        delegated = note(wt, 'lib/second.py', agent_id='agent-1').splitlines()
        self.assertEqual(delegated[1], where + cause + report)
        self.assertIn('You run as a sub-agent: run no inspan command', delegated[2])
        # A session of the main checkout whose agent edits in the worktree (claude --worktree, an isolated sub-agent).
        self.session(self.app)
        other = where.replace(', which has', f', not the one of this session ({self.app}), which has')
        self.assertEqual(note(wt, 'lib/second.py').splitlines()[1], other + cause + rule)
        self.assertEqual(note(wt, 'lib/second.py', agent_id='agent-1').splitlines()[1], other + cause + report)
        above = post_edit_feedback({**self.payload_at(wt, 'lib/second.py'), 'cwd': str(wt.parent)})
        self.assertIn(f'(`inspan log --project {shlex.quote(wt.name)}` lists them)', above)
        # The main checkout: its own session and a hook run by hand get the note as it was; a session of another
        # worktree is told that this file is not in its worktree.
        plain = note(self.app, 'lib/first.py')
        self.assertNotIn('Git worktree', plain)
        self.assertIn(f'inspan finish {chg}`', plain)
        self.assertEqual(note(self.app, 'lib/first.py', agent_id='agent-1').count('Git worktree'), 0)
        self.session()
        self.assertEqual(note(self.app, 'lib/first.py'), plain)
        self.session(wt)
        there = note(self.app, 'lib/first.py').splitlines()[1]
        self.assertTrue(there.startswith(f'- This file is in the Git worktree {self.app}, not the one of this session '
                                         f'({wt}), which has its own checked-out copy of .inspan'), there)
        self.assertNotIn(cause, there, 'the main checkout holds the design change')
        # Once the design change is committed and merged into the worktree, the note names its ChangeSet there too.
        self.session(self.app)
        self.git_commit()
        self.git('merge', '-q', 'main', cwd=wt)
        merged = note(wt, 'lib/second.py').splitlines()
        self.assertEqual(merged[1], other + rule)
        self.assertIn(f'inspan finish {chg}`', merged[2])
        # Its own session: the copy holds a ChangeSet now, and nothing says it is the one this file was written
        # for (a design change of the main checkout may still be uncommitted), so the note says when to link here.
        self.session(wt)
        own = note(wt, 'lib/second.py').splitlines()
        self.assertEqual(own[1], '- ' + open_items(store)['categories']['coverage']['worktree']['note'])
        self.assertEqual(own[1], (
            f'- This application is in the Git worktree {wt}, which has its own checked-out copy of .inspan: a design '
            'change that is not committed on its branch is not in this copy. Link code here only when the ChangeSet '
            'named in your task is in this copy (`inspan log` lists them); otherwise write code only and link it '
            'after the merge, in the main checkout.'))
        self.assertEqual((own[2], len(own)), (merged[2], len(merged)), 'the commands are the same')
        inside = post_edit_feedback({**self.payload_at(wt, 'lib/second.py'), 'cwd': str(wt.parent)})
        self.assertIn(f'(`inspan log --project {shlex.quote(wt.name)}` lists them)', inside.splitlines()[1])
        self.session(self.app)
        # A file that is no managed code, and a bound file, get no worktree line; neither does a copy Git does not track.
        (wt / 'README.md').write_bytes(b'x\n')
        self.assertIsNone(note(wt, 'README.md'))
        self.git('rm', '-r', '-q', '--cached', '.inspan', cwd=wt)
        self.assertNotIn('Git worktree', note(wt, 'lib/second.py'), 'a .inspan made here, not checked out')

    def test_hidden_and_non_code_files_get_no_registration_note(self):
        self.todo(units=[unit('tmp:limit', 'LIMIT', kind='symbol')])
        self.init_git()
        for rel in ('src/.env', 'src/.env.production', 'src/.secretrc', 'src/README.md', 'src/package.json',
                    'src/data.json'):
            self.app_file(rel, b'x\n')
            self.assertIsNone(self.feedback(rel), f'{rel}: drift leaves it out or lists it as info only')
        self.app_file('src/helper.py', b'def help(): ...\n')
        self.assertIn('register it through a Proposal', self.feedback('src/helper.py'))

    def test_git_runs_after_the_read_gate_is_released(self):
        self.todo(units=[unit('tmp:limit', 'LIMIT', kind='symbol')])
        self.app_file('src/helper.py', b'def help(): ...\n')
        self.init_git()
        held = []
        original = claude_hook.app_repository

        def spy(root):
            held.append(dict(getattr(model_store._held, 'roots', {})))
            return original(root)

        with patch.object(claude_hook, 'app_repository', spy):
            self.assertIn('not registered', self.feedback('src/helper.py'))
        self.assertEqual(held, [{}])

    def test_missing_lock_file_is_silent_and_not_created(self):
        self.todo()
        lock = self.project.with_name(self.project.name + '.lock')
        lock.unlink()
        self.assertIsNone(self.feedback('src/todo.py'))
        self.assertFalse(lock.exists(), 'the hook writes no file, not even the runtime lock')

    def test_a_managed_project_without_a_lock_file_gets_one_fixed_line(self):
        """A new clone or Git worktree has no runtime lock file, and the hook never creates it, so the model is not
        read. A managed project still gets one fixed line for a code file under managed.roots, judged from
        config.json and the file alone; a sub-agent is told to report instead of running a command. A file that is
        not such code, and any project that is not managed, stay silent."""
        for rel in ('lib/first.py', 'README.md', 'node_modules/pkg/index.js', '.cache/tool.py', 'lib/empty.py'):
            self.app_file(rel, b'' if rel == 'lib/empty.py' else b'def first(): ...\n')
        lock = self.project.with_name(self.project.name + '.lock')
        lock.unlink(missing_ok=True)
        self.assertIsNone(self.feedback('lib/first.py'), 'not managed: silent as before')
        self.manage(roots=['lib', 'node_modules', '.cache'])
        lock.unlink()
        before = read_snapshot(self.project)
        said = ('Inspan note on lib/first.py: this project registers every code file under implementation.managed.roots '
                'and binds it to the Node it implements or verifies (a managed project), and the hook did not check this '
                'file because this checkout has no runtime lock file yet (a new clone or Git worktree: no inspan command '
                'has run in it). ')
        self.assertEqual(self.feedback('lib/first.py'),
                         said + 'Run `inspan open-items` after the edit: it lists the file while it needs a '
                                'registration or a binding. This note is read-only.')
        self.assertEqual(post_edit_feedback({**self.payload('lib/first.py'), 'cwd': str(self.app.parent)}).count(
            f'`inspan open-items --project {shlex.quote(self.app.name)}`'), 1, 'run from the session folder')
        self.assertEqual(self.delegated('lib/first.py'),
                         said + 'You run as a sub-agent (general-purpose): run no inspan command; when you finish, '
                                'report this path and the Node key or ChangeSet you wrote it for to the agent that '
                                'delegated to you. This note is read-only.')
        for rel in ('README.md', 'node_modules/pkg/index.js', '.cache/tool.py', 'lib/empty.py', 'src/out.py'):
            self.assertIsNone(self.feedback(rel), f'{rel}: not code a managed project registers under its roots')
        self.assertFalse(lock.exists(), 'the hook writes no file, not even the runtime lock')
        config = self.project / 'config.json'
        saved = config.read_bytes()
        config.write_bytes(b'{')
        self.assertIsNone(self.feedback('lib/first.py'), 'a config that cannot be read: silent')
        config.write_bytes(saved)
        self.init_git()
        (self.app / '.gitignore').write_text('lib/*.gen.py\n')
        self.app_file('lib/out.gen.py', b'x = 1\n')
        self.assertIsNone(self.feedback('lib/out.gen.py'), 'inside a Git worktree a file Git ignores gets no line')
        self.assertIn('no runtime lock file yet', self.feedback('lib/first.py'))
        self.assertFalse(lock.exists())
        self.assertEqual(read_snapshot(self.project), before)

    def test_tool_filter_and_path_forms(self):
        self.todo()
        self.assertIsNone(post_edit_feedback({**self.payload('src/todo.py'), 'tool_name': 'Bash'}))
        self.assertIsNone(post_edit_feedback({**self.payload('src/todo.py'), 'tool_name': 'Read'}))
        self.assertIn('OLD_NAME', self.feedback('src/todo.py', 'MultiEdit', edits=[]))
        self.assertIn('OLD_NAME', self.feedback('src/todo.py', 'NotebookEdit', new_source='x'))
        relative = self.payload('src/todo.py')
        relative['tool_input']['file_path'] = 'src/todo.py'
        self.assertIn('OLD_NAME', post_edit_feedback(relative))
        relative['cwd'] = 'not/absolute'
        self.assertIsNone(post_edit_feedback(relative))
        dotted = self.payload('src/todo.py')
        dotted['tool_input']['file_path'] = str(self.app / 'src' / '..' / 'src' / 'todo.py')
        self.assertIn('OLD_NAME', post_edit_feedback(dotted), 'the parent folder is resolved')
        self.assertIsNone(self.feedback('.inspan/config.json'))
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        self.assertIsNone(post_edit_feedback({**self.payload('x'), 'tool_input': {'file_path': str(Path(outside.name) / 'a.py')}}))

    def test_output_shape_feeds_additional_context_without_blocking(self):
        output = hook_output('note')
        self.assertEqual(output, {'hookSpecificOutput': {'hookEventName': 'PostToolUse', 'additionalContext': 'note'}})
        self.assertNotIn('decision', output)
        self.assertNotIn('continue', output)


class HookProcessTests(HookCase):
    def assertSilent(self, result):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'', b''))

    def test_cli_prints_hook_json_for_a_finding(self):
        self.todo()
        result = run_hook(self.payload('src/todo.py'))
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        output = json.loads(result.stdout)
        self.assertEqual(output['hookSpecificOutput']['hookEventName'], 'PostToolUse')
        self.assertIn('OLD_NAME', output['hookSpecificOutput']['additionalContext'])
        self.assertSilent(run_hook({**self.payload('src/todo.py'), 'tool_name': 'Bash'}))

    def test_garbage_input_exits_zero_silently(self):
        for stdin in (b'', b'\xff\xfe', b'not json', b'[1, 2]', b'{"tool_name": "Edit"}',
                      json.dumps({'tool_name': 'Edit', 'tool_input': {'file_path': 3}}).encode()):
            with self.subTest(stdin=stdin):
                self.assertSilent(run_hook(stdin))

    def test_no_project_exits_zero_silently(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory).resolve() / 'a.py'
            path.write_text('x = 1\n')
            self.assertSilent(run_hook({'tool_name': 'Write', 'cwd': directory, 'tool_input': {'file_path': str(path)}}))
            self.assertSilent(run_hook({'tool_name': 'Write', 'cwd': directory,
                                        'tool_input': {'file_path': str(path.parent / 'missing' / 'a.py')}}))

    def test_broken_store_or_model_exits_zero_silently(self):
        self.todo()
        config = self.project / 'config.json'
        original = config.read_bytes()
        config.write_bytes(b'{')
        self.assertSilent(run_hook(self.payload('src/todo.py')))
        config.write_bytes(original)
        node = self.project / 'model/nodes/n_prd_003.json'
        saved = node.read_bytes()
        document = json.loads(saved)
        del document['title']
        node.write_text(json.dumps(document))
        self.assertSilent(run_hook(self.payload('src/todo.py')))
        node.write_bytes(saved)
        self.assertIn(b'OLD_NAME', run_hook(self.payload('src/todo.py')).stdout)

    def test_pending_transaction_exits_zero_silently(self):
        self.todo()
        self.crash_after(self.prepare(), 1)
        self.assertSilent(run_hook(self.payload('src/todo.py')))

    def test_held_write_lock_exits_zero_silently(self):
        self.todo()
        with project_lock(self.project):
            self.assertSilent(run_hook(self.payload('src/todo.py')))

    def test_a_busy_store_of_a_managed_project_gets_one_fixed_line(self):
        """Another agent holds the store (an `inspan change`): the model is not read, but a managed project's code
        file still gets one fixed line, and a sub-agent the report form of it. Never blocks, exits 0."""
        self.app_file('lib/first.py', b'def first(): ...\n')
        self.app_file('README.md', b'x\n')
        self.manage()
        with project_lock(self.project):
            result = run_hook(self.payload('lib/first.py'))
            delegated = run_hook({**self.payload('lib/first.py'), 'agent_id': 'agent-1'})
            self.assertSilent(run_hook(self.payload('README.md')))
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        said = json.loads(result.stdout)['hookSpecificOutput']['additionalContext']
        self.assertEqual(said, 'Inspan note on lib/first.py: this project registers every code file under '
                               'implementation.managed.roots and binds it to the Node it implements or verifies (a '
                               'managed project), and the hook did not check this file because another inspan command '
                               'holds the store. Run `inspan open-items` after the edit: it lists the file while it '
                               'needs a registration or a binding. This note is read-only.')
        said = json.loads(delegated.stdout)['hookSpecificOutput']['additionalContext']
        self.assertIn('because another inspan command holds the store. You run as a sub-agent: run no inspan command; ',
                      said)
        self.assertIn('not registered', json.loads(run_hook(self.payload('lib/first.py')).stdout)
                      ['hookSpecificOutput']['additionalContext'], 'read again once the store is free')


def tree_bytes(folder):
    """A digest of every file under `folder` (.git and .inspan included) with its path."""
    import hashlib
    found = hashlib.sha256()
    for path in sorted(p for p in folder.rglob('*') if p.is_file()):
        found.update(path.relative_to(folder).as_posix().encode() + b'\0' + path.read_bytes())
    return found.hexdigest()


class BashTests(HookCase):
    """A Bash call names no file: the hook takes the files Git status lists against HEAD that changed within
    BASH_WINDOW seconds, and gives each the note an edit of it with no edit text gets. Read-only commands are silent."""

    def bash(self, command, **fields):
        return {'session_id': 's', 'hook_event_name': 'PostToolUse', 'cwd': str(self.app), 'tool_name': 'Bash',
                'tool_input': {'command': command}, 'tool_response': {'stdout': '', 'stderr': ''}, **fields}

    def said(self, command, **fields):
        """The note, with every file under the application (.git and .inspan too) the same before and after."""
        before = tree_bytes(self.app)
        text = post_edit_feedback(self.bash(command, **fields))
        self.assertEqual(tree_bytes(self.app), before, 'the hook writes nothing')
        return text

    def committed(self):
        self.todo()
        self.init_git()
        self.git_commit()
        self.edited = b'LIMIT = 130\n\n\ndef add(): ...\n'
        self.app_file('src/todo.py', self.edited)  # what `sed -i` would write

    def test_a_sed_edit_of_a_registered_file_gets_the_note_an_edit_gets(self):
        self.committed()
        text = self.said("sed -i 's/120/130/' src/todo.py")
        self.assertEqual(text, self.feedback('src/todo.py', 'Write', content=self.edited.decode()),
                         'the Write form: no edit text, so every undeclared name of the file')
        self.assertIn('symbol:OLD_NAME is not found', text)
        self.assertTrue(text.endswith(claude_hook.READ_ONLY))
        result = run_hook(self.bash("perl -pi -e 's/120/130/' src/todo.py"))
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        self.assertEqual(json.loads(result.stdout)['hookSpecificOutput']['additionalContext'], text)

    def test_read_only_commands_old_changes_and_no_change_are_silent(self):
        self.committed()
        for command in ('cat src/todo.py', 'git status && git diff HEAD', 'grep -n LIMIT src/todo.py 2>/dev/null | head',
                        "sed -n '1,3p' src/todo.py", 'cd tests && ../.venv/bin/python -m unittest test_todo 2>&1',
                        'pytest -q', 'ls -la src', 'npm test'):
            with self.subTest(command=command):
                self.assertIsNone(self.said(command))
        with patch.object(claude_hook, 'clock', return_value=claude_hook.clock() + claude_hook.BASH_WINDOW + 5):
            self.assertIsNone(self.said('python tools/gen.py'), 'changed before the call: not this call')
        self.assertIsNotNone(self.said('echo x > /tmp/out.txt'), 'a redirection may write')
        self.git_commit()
        self.assertIsNone(self.said('python tools/gen.py'), 'nothing differs from HEAD')
        for payload in ({**self.bash('python gen.py'), 'cwd': 'relative'}, {**self.bash(''), 'tool_input': {}},
                        {**self.bash('python gen.py'), 'tool_input': 'x'}):
            self.assertIsNone(post_edit_feedback(payload))

    def test_copied_and_generated_files_get_the_unregistered_note_capped(self):
        self.committed()
        self.git_commit()
        self.app_file('src/copy.py', b'def copied(): ...\n')
        text = self.said('cp src/todo.py src/copy.py')
        self.assertTrue(text.startswith('Inspan note on src/copy.py:\n- This file is not registered'), text)
        self.app_file('src/gen_a.py', b'def a(): ...\n')
        self.app_file('src/gen_b.py', b'def b(): ...\n')
        with patch.object(claude_hook, 'BASH_FILES', 1):
            text = self.said('make generate src/gen_b.py')
        self.assertTrue(text.startswith('Inspan note on src/gen_b.py:'), 'a file the command names comes first')
        self.assertIn('- 2 more files this command changed were not checked: `inspan open-items` lists what they owe.',
                      text)
        with patch.object(claude_hook, 'BASH_MS', 0):
            self.assertEqual(self.said('make generate'), 'Inspan note on this Bash command:\n- 3 more files this '
                             'command changed were not checked: `inspan open-items` lists what they owe.\n'
                             + claude_hook.READ_ONLY, 'past the budget no file is checked, and the note says so')

    def test_a_file_starts_only_while_the_budget_covers_the_slowest_so_far(self):
        self.committed()
        self.git_commit()
        for name in ('a', 'b', 'c'):
            self.app_file(f'src/gen_{name}.py', b'def f(): ...\n')
        # each file takes 1.5 s of the 4 s budget: the third would start with 1 s left, less than the slowest took
        ticks = iter([0, 0, 1.5, 1.5, 3.0, 3.0])
        with patch.object(claude_hook, 'monotonic', side_effect=lambda: next(ticks)):
            text = self.said('make generate')
        self.assertEqual(text.count('Inspan note on src/gen_'), 2, text)
        self.assertIn('- 1 more files this command changed were not checked', text)

    def test_the_git_reads_of_a_bash_call_are_short(self):
        self.committed()
        seen = []
        real = claude_hook.repository_layout
        with patch.object(claude_hook, 'repository_layout', side_effect=lambda *a, **k: seen.append(k) or real(*a, **k)):
            self.said('python tools/gen.py')
        self.assertEqual(seen, [{'timeout': claude_hook.BASH_GIT_SECONDS}])

    def test_a_hash_inside_a_word_is_not_a_comment(self):
        # bash starts a comment only at a word's start: what follows `issue#12` still runs
        for command in ('echo issue#12 && python gen.py', 'ls src#x; rm -rf src',
                        'grep -n TODO src/a.py#L1 ; sed -i s/a/b/ src/a.py', "echo \\ #x; rm f", 'echo "a #b"; rm f',
                        "echo '#x'; rm f", 'echo a;#x\nrm f'):
            with self.subTest(command=command):
                self.assertFalse(claude_hook.read_only_command(command))
        for command in ('ls # rm -rf src', 'ls;#x\nls', '# a comment', 'echo $# ${#x}', 'git log -1 #12'):
            with self.subTest(command=command):
                self.assertTrue(claude_hook.read_only_command(command))

    def test_env_and_the_options_that_write_or_run_a_command_are_not_read_only(self):
        for command in ("env sed -i 's/a/b/' f", 'env python gen.py', '/usr/bin/env rm -rf x', 'env -S "rm x"',
                        'env -i FOO=1 python gen.py', 'uniq a.txt out.txt', 'xxd -r dump bin', 'xxd dump out',
                        'tree -o out.txt', 'fd -e py -x rm', 'fd -X rm', 'fd --exec rm', 'rg --pre ./x foo',
                        'rg --pre=./x foo', 'git diff --output=x.patch', 'git log -p --output x.patch'):
            with self.subTest(command=command):
                self.assertFalse(claude_hook.read_only_command(command))
        for command in ('env', 'env FOO=1 ls', 'env -i -u X ls -la', 'uniq a.txt', 'uniq -f 2 a.txt', 'sort a | uniq -c',
                        'xxd -l 64 file', 'tree -L 2 src', 'fd -e py', 'rg --pre-glob "*.gz" x', 'git diff HEAD'):
            with self.subTest(command=command):
                self.assertTrue(claude_hook.read_only_command(command))
        self.committed()
        self.assertIsNotNone(self.said('env python gen.py'), 'the command env runs is judged')

    def test_only_files_in_an_inspan_application_count(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        stores = {}
        self.assertFalse(claude_hook._in_project(Path(outside.name).resolve() / 'pkg' / 'gen.py', stores))
        self.assertTrue(claude_hook._in_project(self.app / 'src' / 'gone' / 'x.py', stores), 'its nearest folder')

    def test_without_git_a_bash_call_gets_no_note(self):
        self.todo()
        self.assertIsNone(self.said("sed -i 's/120/130/' src/todo.py"))


class HookDeadlineTests(HookCase):
    def test_the_hook_process_exits_0_silently_past_its_deadline(self):
        from inspan.ai.agent_adapter import HOOK_TIMEOUT
        self.assertLess(claude_hook.HOOK_DEADLINE, HOOK_TIMEOUT, 'the process ends before the host kills it')
        script = ('import io, sys, time\n'
                  'from inspan.ai import claude_hook\n'
                  'claude_hook.HOOK_DEADLINE = 0.3\n'
                  "claude_hook.HOOK_FEEDBACK['claude-post-edit'] = ('PostToolUse', lambda p: time.sleep(30) or 'late')\n"
                  "sys.exit(claude_hook.run_hook('claude-post-edit', io.BytesIO(b'{}')) or 7)\n")
        env = {**os.environ, 'PYTHONPATH': str(Path(claude_hook.__file__).parents[2])}
        env.pop('INSPAN_DEBUG', None)
        started = time.monotonic()
        result = subprocess.run([sys.executable, '-c', script], env=env, capture_output=True, timeout=20)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b'', b''))
        self.assertLess(time.monotonic() - started, 15)
        with patch.object(claude_hook, '_watchdog') as watchdog:
            self.assertEqual(claude_hook.run_hook('claude-post-edit', io.BytesIO(b'{}'), io.StringIO()), 0)
        watchdog.assert_not_called()  # a caller that passes stdout (a test) is not ended by it


if __name__ == '__main__':
    import unittest
    unittest.main()
