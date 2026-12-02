"""Where design lag shows (code/design_lag.py): the open-items `lag` category and the loop gate, the scope a finish or
fix owns, the artifact-observation record note, the session-start bundle and task lines, the three Claude hooks
(read-only: the .inspan bytes stay the same), the decisions feed and the GUI Node detail. Temporary Git repositories;
the drop of a term is a working-tree edit, so HEAD is the anchor that had it."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import hashlib
import json
import ntpath
import os
from pathlib import PureWindowsPath
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_cli import CLI
from test_design_lag import LagCase
import test_finish
from test_finish import APP
from test_finish_fix import FixFixture
from test_open_items import set_approval
from inspan.ai import claude_hook
from inspan.ai.claude_hook import post_edit_feedback, prompt_feedback, session_start_feedback
from inspan.cli.finish import scoped_gate
from inspan.cli.fix import LAG_NOTE
from inspan.cli.history import observation_lag
from inspan.core.ai_decisions import _node_sides, kept_entries
from inspan.core.history import HistoryQuery
from inspan.core.model_store import encode_json
from inspan.core.project import MANAGED_GATE, MERGE_GATE
from inspan.gui import api as gui_api
from inspan.report import renderer
from inspan.report.open_items import (CATEGORIES, decide_how, digest, fail_on_categories, fold_by, gate, item_key,
                                      lag_line, lag_term_keys, needs_judgement, open_items, open_items_text,
                                      summary_report)
from inspan.report.scope_gate import lag_bound, owned, work_scope
from inspan.report.session_start import WRITE_DESIGN, session_start, session_start_text, task_text
from inspan.report.session_start import lag_line as session_lag_line
from inspan.report.text import TEXT

DROPPED = "state = 'working'\nHOLD = 'ON_HOLD'\n"  # src/app.py without in_progress, which HEAD has


def store_bytes(store):
    """A digest of every file under .inspan, the cache included, and the runtime lock file's bytes."""
    found = hashlib.sha256()
    for path in sorted(p for p in store.rglob('*') if p.is_file()):
        found.update(path.relative_to(store).as_posix().encode() + b'\0' + path.read_bytes())
    return found.hexdigest()


class LagSurfaceCase(LagCase):
    """DOM-002 (bound to src/app.py) and ARC-008 state in_progress, which HEAD's src/app.py has."""

    def setUp(self):
        super().setUp()
        self.app = self.project.parent.resolve()

    def dropped(self):
        self.write('src/app.py', DROPPED)


class OpenItemsLagTests(LagSurfaceCase):
    def test_a_dropped_term_is_one_item_per_node_and_fails_the_loop_and_merge_gates(self):
        self.assertEqual(open_items(self.project)['categories']['lag'], {'status': 'checked', 'items': [], 'anchors': 1})
        self.dropped()
        report = open_items(self.project)
        category = report['categories']['lag']
        self.assertEqual(CATEGORIES[CATEGORIES.index('code') + 1], 'lag')
        self.assertEqual([item['key'] for item in category['items']], ['ARC-008', 'DOM-002'])
        item = category['items'][1]
        self.assertEqual({key: item[key] for key in ('nodeId', 'key', 'layer', 'terms', 'next')},
                         {'nodeId': 'n_dom_002', 'key': 'DOM-002', 'layer': 'L1', 'next': 'inspan get DOM-002',
                          'terms': [{'term': 'in_progress', 'state': 'vanished', 'lastSeenAnchor': self.old,
                                     'lastSeenPaths': ['src/app.py']}]})
        self.assertEqual(report['counts']['lag'], 2)
        self.assertIn('lag', MANAGED_GATE.split(','))
        self.assertIn('lag', MERGE_GATE.split(','))
        for name in ('loop', 'merge'):
            self.assertIn('lag', gate(report, fail_on_categories([name]))['failed'])
        text = open_items_text(report)
        self.assertIn('Nodes that state identifiers the code dropped (design lag): 2', text)
        self.assertIn(f"  - DOM-002 n_dom_002 states in_progress; code had it at {self.old[:12]}, live code does not",
                      text)
        self.assertIn('content.x-notInCode [{term, why}] by Proposal', text)
        lines = [row['line'] for row in summary_report(report)['first'] if row['category'] == 'lag']
        self.assertTrue(lines[0].startswith('ARC-008 n_arc_008 states in_progress; code had it at '), lines)

    def test_the_owner_follows_the_approval_mode_and_the_ai_decider(self):
        self.dropped()
        for mode, owner in (('strict', 'human'), ('balanced', 'ai'), ('autonomous', 'ai')):
            set_approval(self.project, defaultMode=mode)
            item = open_items(self.project)['categories']['lag']['items'][1]
            self.assertTrue(needs_judgement('lag', item))
            self.assertEqual((item['approvalMode'], item['owner'], item.get('aiDecision')), (mode, owner, None), mode)
        set_approval(self.project, defaultMode='strict')
        with patch('inspan.core.ai_decisions.effective_decider', return_value='ai'):
            item = open_items(self.project)['categories']['lag']['items'][1]
        self.assertEqual((item['owner'], item['aiDecision'], item['decideVia']), ('ai', True, 'proposal'))
        self.assertEqual(decide_how('lag', item, None), {'decideVia': 'proposal'})
        self.assertEqual(fold_by('lag', [item, item]), {'layer': {'L1': 2}})

    def test_the_key_is_the_nodes_and_a_baseline_fails_only_on_a_new_term(self):
        self.dropped()
        report = open_items(self.project)
        item = report['categories']['lag']['items'][1]
        more = {**item, 'terms': [*item['terms'], {'term': 'ON_HOLD', 'lastSeenAnchor': self.old, 'lastSeenPaths': []}]}
        moved = {**item, 'terms': [{**item['terms'][0], 'lastSeenAnchor': 'f' * 40}], 'owner': 'ai'}
        self.assertEqual(item_key('lag', more), item_key('lag', item), 'a Node keeps its key while its terms change')
        self.assertEqual(item_key('lag', moved), item_key('lag', item))
        self.assertTrue(set(lag_term_keys(item)) <= set(report['itemKeys']))
        self.assertNotEqual(digest({'lag': {'status': 'checked', 'items': [more]}}),
                            digest({'lag': {'status': 'checked', 'items': [item]}}), 'the digest sees the terms')
        start = {'digest': 'd', 'itemKeys': report['itemKeys']}
        grown = {**report, 'categories': {**report['categories'], 'lag': {
            **report['categories']['lag'], 'items': [more, *report['categories']['lag']['items'][:1]]}}}
        self.assertEqual(gate(grown, ['lag'], baseline=start)['baseline'], {'digest': 'd', 'known': 1, 'new': 1},
                         'a term the baseline did not hold is new work')
        both = {**item, 'terms': [*item['terms'], {'term': 'ON_HOLD', 'lastSeenAnchor': self.old, 'lastSeenPaths': []}]}
        wide = {'digest': 'd', 'itemKeys': [item_key('lag', both), *lag_term_keys(both)]}
        shrunk = {**report, 'categories': {**report['categories'], 'lag': {
            **report['categories']['lag'], 'items': [item]}}}
        verdict = gate(shrunk, ['lag'], baseline=wide)
        self.assertEqual((verdict['status'], verdict['baseline']['new']), ('passed', 0),
                         'a lag that only shrank is still known: acknowledging one term never fails the loop')

    def test_a_timed_out_check_is_not_checked_and_no_gate_passes_on_it(self):
        self.dropped()
        partial = {'status': 'partial', 'anchors': [], 'items': [], 'malformed': []}
        with patch('inspan.report.open_items.vanished', return_value=partial):
            report = open_items(self.project)
        self.assertEqual((report['categories']['lag']['status'], report['categories']['lag']['reason']),
                         ('not_checked', 'GIT_TIMEOUT'))
        self.assertIsNone(report['counts']['lag'])
        self.assertEqual(gate(report, ['lag'])['status'], 'draft')

    def test_an_acknowledgement_by_proposal_clears_its_item(self):
        self.dropped()
        self.revise('n_dom_002', [{'op': 'add', 'path': '/content/x-notInCode', 'value': [
            {'term': 'in_progress', 'why': 'work still moves through a working state; the code names it working'}]}],
            'ack')
        self.assertEqual([item['key'] for item in open_items(self.project)['categories']['lag']['items']],
                         ['ARC-008'])

    def test_no_drift_leaves_it_not_checked(self):
        self.dropped()
        from inspan.report.open_items import open_items_from
        from inspan.core.apply_engine import check_documents
        from inspan.core.model_store import project_access, read_snapshot
        with project_access(self.project, mode='read') as root:
            query, _ = check_documents(read_snapshot(root))
            report = open_items_from(root, query, implementation=False)
        self.assertEqual((report['categories']['lag']['status'], report['categories']['lag']['reason']),
                         ('not_checked', 'DISABLED'))

    def test_the_report_renderer_has_a_row_for_it(self):
        self.dropped()
        item = open_items(self.project)['categories']['lag']['items'][1]
        for language in ('en', 'ko'):
            row = renderer._open_row('lag', item, {'n_dom_002': 'DOM-002'}, TEXT[language])
            self.assertEqual(row[3:], ['not in code: in_progress', ('code', 'inspan get DOM-002')])


class OpenItemsOffTests(LagCase):
    def setUp(self):
        super(LagCase, self).setUp()  # no Git: no signal
        self.register([])

    def test_without_git_it_is_off_and_no_gate_fails_on_it(self):
        report = open_items(self.project)
        self.assertEqual(report['categories']['lag'], {'status': 'off', 'reason': 'NOT_GIT_WORKTREE', 'items': []})
        self.assertNotIn('lag', gate(report, fail_on_categories(['loop']))['failed'])
        self.assertNotIn('Nodes that state identifiers', open_items_text(report))


class ScopeTests(unittest.TestCase):
    ITEM = {'nodeId': 'n_a', 'terms': [{'term': 'in_progress', 'lastSeenAnchor': 'a' * 40,
                                        'lastSeenPaths': ['src/old.py']}]}

    def test_lag_belongs_to_work_on_its_node_its_bound_files_or_where_the_code_had_it(self):
        self.assertTrue(owned('lag', self.ITEM, work_scope(node_ids=['n_a'])))
        self.assertTrue(owned('lag', self.ITEM, work_scope(bound_node_ids=['n_a'])))
        self.assertTrue(owned('lag', self.ITEM, work_scope(paths=['src/old.py'])))
        self.assertFalse(owned('lag', self.ITEM, work_scope(node_ids=['n_b'], paths=['src/app.py'])))
        query = SimpleNamespace(artifacts={'a_1': {'id': 'a_1', 'path': 'src/app.py',
                                                   'bindings': [{'nodeId': 'n_a'}]}})
        self.assertTrue(owned('lag', self.ITEM, lag_bound(work_scope(artifact_ids=['a_1']), query)))
        self.assertTrue(owned('lag', self.ITEM, lag_bound(work_scope(paths=['src/app.py']), query)))
        self.assertEqual(lag_line({'nodeId': 'n_a', 'key': 'DOM-1'}),
                         'revise DOM-1 by Proposal, or add content.x-notInCode [{term, why}] by Proposal')

    def test_bound_nodes_own_lag_only(self):
        tests = {'nodeId': 'n_a', 'runId': 'tr_1'}
        self.assertFalse(owned('tests', tests, work_scope(bound_node_ids=['n_a'])))


class ScopedGateTests(LagSurfaceCase):
    def test_the_scope_gate_fails_on_lag_of_a_bound_node_and_names_the_proposal(self):
        self.dropped()
        args = SimpleNamespace(project=None)
        mine = scoped_gate(self.project, args, work_scope(paths=['src/app.py']), lambda *_: None)
        self.assertIn('lag', mine['scopeGate']['failed'])
        # DOM-002 through the file's binding; ARC-008 because the code last had its term in that file.
        self.assertEqual([(row['label'], row['line']) for row in mine['left'] if row['category'] == 'lag'],
                         [(key, f'revise {key} by Proposal, or add content.x-notInCode [{{term, why}}] by Proposal')
                          for key in ('ARC-008', 'DOM-002')])
        bound = scoped_gate(self.project, args, work_scope(artifact_ids=[self.aid], paths=['lib/x.py']),
                            lambda *_: None)
        self.assertIn('lag', bound['scopeGate']['failed'])
        other = scoped_gate(self.project, args, work_scope(paths=['lib/other.py']), lambda *_: None)
        self.assertNotIn('lag', other['scopeGate']['failed'])
        self.assertIn('lag', other['projectGate']['failed'])
        self.assertEqual(other['elsewhere']['lag'], 2)


class FixLagTests(FixFixture):
    git = test_finish.CommittedOutsideTests.git

    def test_fix_why_does_not_clear_lag_and_an_x_not_in_code_proposal_does(self):
        (self.directory / 'app.py').write_bytes(APP + b'ADD_LIMIT = 10\n')
        self.finished()
        self.git('init', '-q')
        self.git('add', '-A')
        self.git('commit', '-qm', 'checked')
        node = json.loads(self.execute('get', self.key).stdout)
        path = self.proposal('limit', {
            'opId': 'op_limit', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'state the limit',
            'nodeId': self.node_id, 'expectedRevision': node['revision'],
            'changes': [{'op': 'add', 'path': '/summary', 'value': 'Adds two numbers up to ADD_LIMIT.'}]})
        self.execute('change', path, '--format', 'json')
        (self.directory / 'app.py').write_bytes(APP)  # the limit is gone from the code; the screen still states it
        first = self.fix('--why', 'the limit check was dead code', '--file', 'app.py')
        second = self.fixed(first['token'], code=1)
        self.assertEqual(second['status'], 'open')
        self.assertIn('lag', second['scopeGate']['failed'])
        self.assertIn(LAG_NOTE, second['notes'])
        [left] = [row for row in second['left'] if row['category'] == 'lag']
        self.assertEqual(left['line'], f'revise {self.key} by Proposal, or add content.x-notInCode [{{term, why}}] '
                                       'by Proposal')
        node = json.loads(self.execute('get', self.key).stdout)
        path = self.proposal('kept', {
            'opId': 'op_kept', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'the limit still holds',
            'nodeId': self.node_id, 'expectedRevision': node['revision'],
            'changes': [{'op': 'add', 'path': '/content/x-notInCode', 'value': [
                {'term': 'ADD_LIMIT', 'why': 'the screen still caps the sum; the cap moved to the form validation'}]}]})
        self.execute('change', path, '--format', 'json')
        report = json.loads(self.execute('open-items', '--format', 'json', '--category', 'lag').stdout)
        self.assertEqual(report['counts']['lag'], 0)


class ObservationNoteTests(LagSurfaceCase):
    def test_a_record_says_it_does_not_clear_lag(self):
        self.assertIsNone(observation_lag(self.project, [self.aid]))
        self.dropped()
        found = observation_lag(self.project, [self.aid])
        self.assertEqual(found['nodes'], [{'key': 'DOM-002', 'terms': ['in_progress']}])
        self.assertEqual(found['note'], 'this observation does not clear lag on DOM-002: revise the Node by Proposal, '
                                        'or add content.x-notInCode [{term, why}] by Proposal')
        result = subprocess.run([*CLI, 'artifact-observation', 'record', self.aid, '--project', str(self.project)],
                                capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        printed = json.loads(result.stdout)
        self.assertEqual(printed['designLag']['nodes'], [{'key': 'DOM-002', 'terms': ['in_progress']}])
        self.assertEqual(len(open_items(self.project)['categories']['lag']['items']), 2, 'still lag after the record')


class SessionStartTests(LagSurfaceCase):
    def test_the_bundle_names_the_lagging_nodes_and_the_task_marks_them(self):
        self.dropped()
        bundle = session_start(self.project, task='DOM-002 work states')
        self.assertEqual(bundle['designLag'], {
            'status': 'checked', 'nodes': 2, 'details': 'inspan open-items --category lag',
            'top': [{'key': 'ARC-008', 'terms': ['in_progress']}, {'key': 'DOM-002', 'terms': ['in_progress']}]})
        task = bundle['scope']['task']
        self.assertEqual(task['lag'].get('DOM-002'), ['in_progress'])
        self.assertEqual(task['boundCodeChanged'], [], 'src/app.py was never observed')
        for summary in (False, True):
            text = session_start_text(bundle, summary=summary)
            self.assertIn('Design lag: 2 Node(s) state identifiers the code dropped: ARC-008 (in_progress), DOM-002 '
                          '(in_progress): inspan open-items --category lag', text)
        text = session_start_text(bundle)
        self.assertIn(f'  {WRITE_DESIGN}\n', text)
        self.assertRegex(text, r'\n  DOM-002 [^\n]*\[lag: in_progress not in code\]')

    def test_bound_code_that_changed_since_its_observation_is_marked(self):
        from inspan.core.artifact_observation import record_artifact_observation
        record_artifact_observation(self.project, self.aid, outside=None)
        self.write('src/app.py', "state = 'in_progress'\nHOLD = 'ON_HOLD'\nMORE = 1\n")
        task = session_start(self.project, task='DOM-002 work states')['scope']['task']
        self.assertEqual((task['lag'], task['boundCodeChanged']), ({}, ['DOM-002']))

    def test_task_text_marks_lag_and_moved_code_and_asks_for_the_proposal(self):
        task = {'nodes': [{'node': 'DOM-1', 'title': 'States', 'layer': 'L1', 'type': 'domain_rule', 'revision': 2,
                           'lifecycle': 'approved', 'basis': 'seed'}],
                'content': {}, 'edges': [], 'conflicts': [], 'omitted': [], 'terms': []}
        lines = task_text(task, 'inspan get KEY', lag={'DOM-1': ['CREATED', 'APPROVED']}, moved={'DOM-1'})
        self.assertEqual(lines[1], f'  {WRITE_DESIGN}')
        self.assertEqual(lines[2], '  DOM-1 States (L1 domain_rule, revision 2; seed) [lag: CREATED, APPROVED not in '
                                   'code] [bound code changed since last check]')
        self.assertEqual(task_text(task, 'inspan get KEY')[2],
                         '  DOM-1 States (L1 domain_rule, revision 2; seed)')


class NativeCommandPathTests(unittest.TestCase):
    def test_windows_deleted_file_is_named_by_the_shell_glob_or_folder(self):
        here = PureWindowsPath(r'C:\project')
        path = here / 'src/app.py'
        with patch.object(claude_hook, 'Path', PureWindowsPath), \
                patch.object(claude_hook.os.path, 'relpath', ntpath.relpath):
            for command, expected in [('rm -f src/*.py', True), ('rm -rf src/', True),
                                      ('rm -f other/*.py', False), ('git status', False)]:
                with self.subTest(command=command):
                    self.assertEqual(claude_hook._named(claude_hook._command_words(command), here, path), expected)


class HookTests(LagSurfaceCase):
    def edit(self, rel, old, new, tool='Edit'):
        tool_input = {'file_path': str(self.app / rel)}
        tool_input.update({'old_string': old, 'new_string': new} if tool == 'Edit' else {'content': new})
        return {'session_id': 's', 'hook_event_name': 'PostToolUse', 'cwd': str(self.app), 'tool_name': tool,
                'tool_input': tool_input, 'tool_response': {}}

    def quiet(self, call, *args):
        """The hook's answer, with the .inspan bytes the same before and after it."""
        before = store_bytes(self.project)
        answer = call(*args)
        self.assertEqual(store_bytes(self.project), before, 'a hook writes nothing')
        return answer

    def test_the_edit_that_drops_the_last_use_names_the_nodes(self):
        self.dropped()
        text = self.quiet(post_edit_feedback, self.edit('src/app.py', "state = 'in_progress'", "state = 'working'"))
        lines = text.split('\n')
        self.assertTrue(lines[0].startswith('Inspan note on src/app.py'))
        self.assertEqual(lines[1], '- This edit removed in_progress from live code; ARC-008, DOM-002 still state it: '
                                   'revise them by Proposal or record content.x-notInCode [{term, why}] by Proposal.')
        unrelated = self.quiet(post_edit_feedback, self.edit('src/app.py', 'HOLD', 'HOLD'))
        self.assertNotIn('This edit removed', unrelated or '', 'an edit that did not replace the term says nothing')
        written = self.quiet(post_edit_feedback, self.edit('src/app.py', None, DROPPED, tool='Write'))
        self.assertIn('This edit removed in_progress', written)

    def test_a_file_whose_note_is_otherwise_silent_still_names_the_lag(self):
        self.write('src/other.py', "OTHER = 'in_progress'\n")
        self.register([], path='src/other.py', suffix='other')
        self.commit_at('2021-02-01T00:00:00Z')
        self.dropped()
        self.write('src/other.py', "OTHER = 'done'\n")
        text = self.quiet(post_edit_feedback, self.edit('src/other.py', "OTHER = 'in_progress'", "OTHER = 'done'"))
        self.assertEqual(text.split('\n')[:2], [
            'Inspan note on src/other.py:',
            '- This edit removed in_progress from live code; ARC-008, DOM-002 still state it: revise them by Proposal '
            'or record content.x-notInCode [{term, why}] by Proposal.'])
        self.write('src/app.py', "state = 'in_progress'\n")  # another live file still has it: silent
        self.assertIsNone(self.quiet(post_edit_feedback, self.edit('src/other.py', "OTHER = 'in_progress'", 'x')))

    def test_a_bash_edit_or_delete_that_drops_the_last_use_names_the_nodes(self):
        bash = {'session_id': 's', 'hook_event_name': 'PostToolUse', 'cwd': str(self.app), 'tool_name': 'Bash',
                'tool_input': {'command': "sed -i 's/in_progress/working/' src/app.py"}, 'tool_response': {}}
        line = ('- in_progress is no longer in live code: src/app.py had it at HEAD (removed by this command or an '
                'earlier change); ARC-008, DOM-002 still state it: revise them by Proposal or record '
                'content.x-notInCode [{term, why}] by Proposal.')
        self.assertIsNone(self.quiet(post_edit_feedback, bash), 'nothing changed since HEAD')
        self.dropped()
        lines = self.quiet(post_edit_feedback, bash).split('\n')
        self.assertTrue(lines[0].startswith('Inspan note on src/app.py (registered Artifact'), lines[0])
        self.assertEqual(lines[1], line, 'no edit text: every term the file had at HEAD that no live code has, '
                                         'without saying this command removed it')
        self.write('src/other.py', "OTHER = 'in_progress'\n")  # another live file has it: not lag
        self.assertNotIn('in_progress is no longer', self.quiet(post_edit_feedback, bash) or '')
        (self.app / 'src' / 'other.py').unlink()
        (self.app / 'src' / 'app.py').unlink()
        gone = self.quiet(post_edit_feedback, {**bash, 'tool_input': {'command': 'git rm -q src/app.py'}})
        self.assertEqual(gone.split('\n'), ['Inspan note on src/app.py:', line, claude_hook.READ_ONLY],
                         'a deleted file: its design lag only')
        for command in ('rm -f src/*.py', 'rm -rf src/'):
            self.assertEqual(self.quiet(post_edit_feedback, {**bash, 'tool_input': {'command': command}}), gone,
                             'a glob or a folder the command names')
        self.assertIsNone(self.quiet(post_edit_feedback, {**bash, 'tool_input': {'command': 'git status'}}))

    def test_a_deletion_made_before_a_bash_call_is_not_blamed_on_it(self):
        bash = {'session_id': 's', 'hook_event_name': 'PostToolUse', 'cwd': str(self.app), 'tool_name': 'Bash',
                'tool_input': {'command': 'python gen.py'}, 'tool_response': {}}
        (self.app / 'src' / 'app.py').unlink()  # the person deleted it; git status lists it as ' D'
        self.write('src/scratch.txt', 'x\n')  # this call's write: the folder of the deleted file changed just now
        self.assertIsNone(self.quiet(post_edit_feedback, bash), 'the command does not name src/app.py')
        (self.app / 'src' / 'scratch.txt').unlink()
        (self.app / 'src').rmdir()
        (self.app / 'build').mkdir()  # the nearest folder left is the application root
        self.assertIsNone(self.quiet(post_edit_feedback, {**bash, 'tool_input': {'command': 'mkdir build'}}))

    def test_files_that_cannot_get_a_note_do_not_take_the_bash_slots(self):
        bash = {'session_id': 's', 'hook_event_name': 'PostToolUse', 'cwd': str(self.app), 'tool_name': 'Bash',
                'tool_input': {'command': 'python gen.py'}, 'tool_response': {}}
        self.dropped()
        stamp = (self.app / 'src' / 'app.py').stat().st_mtime
        for index in range(claude_hook.BASH_FILES):  # written later by the same command: newer than src/app.py
            path = self.app / 'docs' / f'n{index}.md'
            self.write(f'docs/n{index}.md', 'notes\n')
            os.utime(path, (stamp + 1, stamp + 1))
        text = self.quiet(post_edit_feedback, bash)
        self.assertIn('- in_progress is no longer in live code: src/app.py had it at HEAD', text or '',
                      'a code file comes before newer docs')
        self.assertTrue(text.endswith('- 1 more files this command changed were not checked: `inspan open-items` '
                                      f'lists what they owe.\n{claude_hook.READ_ONLY}'), text)

    def test_session_start_names_the_lag_within_its_budget(self):
        payload = {'cwd': str(self.app)}
        self.assertNotIn('Design lag', self.quiet(session_start_feedback, payload))
        self.dropped()
        text = self.quiet(session_start_feedback, payload)
        self.assertIn('\nDesign lag: 2 Node(s) state identifiers the code dropped: ARC-008 (in_progress), DOM-002 '
                      '(in_progress): inspan open-items --category lag\nThis note is read-only.', text)
        with patch.object(claude_hook, 'SESSION_LAG_MS', 0):
            self.assertNotIn('Design lag', self.quiet(session_start_feedback, payload), 'past the budget: left out')

    def test_unmigrated_legacy_lag_is_silent_in_all_three_hooks(self):
        self.dropped()
        with patch('inspan.core.migration.effective', return_value={'legacyRoots': ['src/']}):
            text = self.quiet(post_edit_feedback, self.edit('src/app.py', "state = 'in_progress'", "state = 'working'"))
            self.assertNotIn('This edit removed in_progress', text or '')
            self.assertNotIn('Design lag', self.quiet(session_start_feedback, {'cwd': str(self.app)}))
            text = self.quiet(prompt_feedback, {'cwd': str(self.app), 'prompt': 'change the DOM-002 work states'})
            self.assertNotIn('[lag:', text)

    def test_the_prompt_note_marks_lag_and_asks_for_the_proposal(self):
        self.dropped()
        text = self.quiet(prompt_feedback, {'cwd': str(self.app), 'prompt': 'change the DOM-002 work states'})
        self.assertIn(f'\n  {WRITE_DESIGN}\n', text)
        self.assertRegex(text, r'\n  DOM-002 [^\n]*\[lag: in_progress not in code\]')
        with patch.object(claude_hook, 'vanished', side_effect=RuntimeError('boom')):
            text = self.quiet(prompt_feedback, {'cwd': str(self.app), 'prompt': 'change the DOM-002 work states'})
        self.assertNotIn('[lag:', text, 'a failed check leaves the marker out, never the note')


class DecisionFeedTests(unittest.TestCase):
    def test_kept_entries_reads_what_a_changeset_wrote(self):
        record = {'operations': [
            {'entity': 'node', 'action': 'update', 'targetId': 'n_a', 'patch': [
                {'op': 'add', 'path': '/content/x-notInCode', 'value': [{'term': 'A_B', 'why': 'still one'}]},
                {'op': 'add', 'path': '/content/x-notInCode/-', 'value': {'term': 'c_d', 'why': 'moved'}},
                {'op': 'replace', 'path': '/title', 'value': 'x'}]},
            {'entity': 'node', 'action': 'create', 'targetId': 'n_b',
             'data': {'content': {'x-notInCode': [{'term': 'eF', 'why': 'kept'}]}}},
            {'entity': 'artifact', 'action': 'update', 'targetId': 'a_1', 'patch': []}]}
        self.assertEqual(kept_entries(record), [('n_a', 'A_B', 'still one', None), ('n_a', 'c_d', 'moved', None),
                                                ('n_b', 'eF', 'kept', None)])


class DecisionFeedSidesTests(LagSurfaceCase):
    def test_an_entry_the_node_already_had_is_not_listed_again(self):
        first = {'term': 'in_progress', 'why': 'work still moves through a working state; the code names it working'}
        second = {'term': 'ON_HOLD', 'why': 'the hold flag moved to the queue service'}
        self.revise('n_dom_002', [{'op': 'add', 'path': '/content/x-codeValues', 'value': {'on_hold': 'ON_HOLD'}},
                                  {'op': 'add', 'path': '/content/x-notInCode', 'value': [first]}], 'ack1')
        self.revise('n_dom_002', [{'op': 'replace', 'path': '/content/x-notInCode', 'value': [first, second]}], 'ack2')
        history = HistoryQuery(self.project)
        latest = history.committed_changes()[0]
        sides = _node_sides(history, latest['changeSetId'], latest['record'])
        self.assertEqual(kept_entries(latest['record'], sides), [('n_dom_002', 'ON_HOLD', second['why'], None)])
        self.assertEqual(len(kept_entries(latest['record'])), 2, 'the patch alone carries the old entry too')
        whole = {'operations': [{'entity': 'node', 'action': 'update', 'targetId': 'n_a', 'patch': [
            {'op': 'replace', 'path': '/content', 'value': {'x-notInCode': [second]}}]}]}
        self.assertEqual(kept_entries(whole, {'n_a': ({'content': {}}, {'content': {'x-notInCode': [second]}})}),
                         [('n_a', 'ON_HOLD', second['why'], None)], 'a replaced content is read from the journal')


class SessionNoteBoundTests(LagSurfaceCase):
    def test_the_session_note_names_five_terms_a_node_and_stays_within_max_context(self):
        rows = [{'nodeId': f'n_{n}', 'key': f'DOM-{n}', 'terms': [{'term': f'column_{n}_{t}', 'lastSeenAnchor': 'a',
                                                                    'lastSeenPaths': []} for t in range(50)]}
                for n in range(40)]
        found = {'status': 'checked', 'anchors': ['a'], 'items': rows, 'malformed': []}
        with patch.object(claude_hook, 'vanished', return_value=found):
            text = session_start_feedback({'cwd': str(self.app)})
        self.assertLessEqual(len(text), claude_hook.MAX_CONTEXT)
        self.assertIn('DOM-0 (column_0_0, column_0_1, column_0_2, column_0_3, column_0_4, … (+45)), DOM-1 (', text)
        summary = {'nodes': 1, 'top': [{'key': 'DOM-0', 'terms': [f't_{n}' for n in range(7)]}], 'details': 'x'}
        self.assertEqual(session_lag_line(summary),
                         'Design lag: 1 Node(s) state identifiers the code dropped: DOM-0 (t_0, t_1, t_2, t_3, t_4, '
                         '… (+2)): x')


class GuiDetailTests(LagSurfaceCase):
    def test_the_node_detail_carries_the_lag_terms(self):
        self.assertEqual(gui_api.node_detail(gui_api.GuiContext(self.project), 'n_dom_002')['gui']['designLag'],
                         {'status': 'checked', 'terms': []})
        self.dropped()
        self.assertEqual(gui_api.node_detail(gui_api.GuiContext(self.project), 'n_dom_002')['gui']['designLag'],
                         {'status': 'checked', 'terms': ['in_progress']})

    def test_legacy_lag_is_left_for_the_migration_category(self):
        self.dropped()
        with patch('inspan.core.migration.effective', return_value={'legacyRoots': ['src/']}):
            found = gui_api.node_detail(gui_api.GuiContext(self.project), 'n_dom_002')['gui']['designLag']
        self.assertEqual(found, {'status': 'checked', 'terms': []})


if __name__ == '__main__':
    unittest.main()
