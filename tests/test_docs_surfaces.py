"""Where a generated document shows (report/generated_docs.py): the open-items `docs` category and both gates, its
exclusion from `code` and the implementation check, the scope a finish or fix owns, the session-start bundle, the
Claude hooks (read-only: the .inspan bytes stay the same), the design-status report and the scan role. Every project
is a temporary copy."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

from test_ai_decides import turn_ai_decides
from test_cli import CLI
from test_generated_docs import GeneratedDocCase, marker
from test_lag_surfaces import store_bytes
from inspan.ai import claude_hook
from inspan.ai.claude_hook import post_edit_feedback, session_start_feedback
from inspan.cli.finish import scoped_gate
from inspan.cli.fix import DOCS_NOTE
from inspan.cli.intake import generated_role_rules
from inspan.code.implementation_check import changed_scope
from inspan.code.scanner import scan_inventory
from inspan.core.apply_engine import check_documents
from inspan.core.model_store import project_access, read_snapshot
from inspan.core.project import MANAGED_GATE, MERGE_GATE
from inspan.core.query import ModelQuery
from inspan.report import renderer
from inspan.report.generated_docs import hand_edited, write_generated_docs
from inspan.report.open_items import (CATEGORIES, FOLDABLE, decide_how, docs_line, fail_on_categories, fold_by, gate,
                                      open_items, open_items_text, summary_report)
from inspan.report.scope_gate import owned, work_scope
from inspan.report.session_start import generated_docs_line, session_start, session_start_text
from inspan.report.text import TEXT

EDIT = b'\nDecided by hand: keep 30 days.\n'


class DocsCase(GeneratedDocCase):
    def written(self, path='docs/overview.md', **marked):
        aid = self.mark(path, **marked)
        write_generated_docs(self.project, [path])
        return aid

    def docs(self):
        return open_items(self.project)['categories']['docs']

    def malformed(self):
        """A marked document whose marker was then broken by a hand edit of the model file (a compile refuses it)."""
        aid = self.mark()
        record = self.read(f'model/artifacts/{aid}.json')
        record['description'] = 'inspan:generated view='
        self.write(f'model/artifacts/{aid}.json', record)
        return aid


class OpenItemsDocsTests(DocsCase):
    def test_off_without_a_marker_and_one_item_per_document_that_is_not_current(self):
        self.assertEqual(self.docs(), {'status': 'off', 'items': []})
        self.assertEqual(CATEGORIES[CATEGORIES.index('lag') + 1], 'docs')
        aid = self.mark()
        report = open_items(self.project)
        category = report['categories']['docs']
        [item] = category['items']
        self.assertEqual(category['documents'], 1)
        self.assertEqual({key: item[key] for key in ('path', 'artifactId', 'viewId', 'nodeIds', 'state', 'next', 'owner')},
                         {'path': 'docs/overview.md', 'artifactId': aid, 'viewId': 'v_overview',
                          'nodeIds': ['n_foundation', 'n_product'], 'state': 'unwritten',
                          'next': 'inspan render --doc docs/overview.md', 'owner': 'ai'})
        self.assertNotIn(aid, [row['artifactId'] for row in report['categories']['code']['items']],
                         'only render --doc records a generated document: it is no code item')
        write_generated_docs(self.project, ['docs/overview.md'])
        self.assertEqual(self.docs()['items'], [], 'current: nothing open')
        self.edit_node()
        self.assertEqual([(row['state'], row['next']) for row in self.docs()['items']],
                         [('stale', 'inspan render --doc docs/overview.md')])

    def test_both_gates_fail_on_a_stale_or_edited_document(self):
        self.assertIn('docs', MANAGED_GATE.split(','))
        self.assertIn('docs', MERGE_GATE.split(','))
        self.written()
        self.edit_node()
        report = open_items(self.project)
        for name in ('loop', 'merge'):
            self.assertIn('docs', gate(report, fail_on_categories([name]))['failed'], name)
        text = open_items_text(report)
        self.assertIn('Generated documents that are not the rendering of their View: 1', text)
        self.assertIn('docs/overview.md (', text)
        self.assertIn(') from v_overview [stale]', text)
        lines = [row['line'] for row in summary_report(report)['first'] if row['category'] == 'docs']
        self.assertTrue(lines[0].startswith('docs/overview.md ('), lines)

    def test_an_edit_is_the_persons_with_the_diff_first_and_the_ais_under_the_ai_decider(self):
        self.written()
        self.doc.write_bytes(self.doc.read_bytes() + EDIT)
        [item] = self.docs()['items']
        self.assertEqual((item['state'], item['owner'], item.get('aiDecision')), ('edited', 'human', None))
        self.assertEqual(item['diff'], 'git diff -- docs/overview.md')
        self.assertEqual(item['next'], "inspan render --doc docs/overview.md --reason '<what you inspected>'")
        self.assertTrue(docs_line(item).startswith('read the hand edit (git diff -- docs/overview.md), carry what it '
                                                   'decides into the Nodes by Proposal, then inspan render --doc'))
        text = open_items_text(open_items(self.project))
        self.assertIn('    first: git diff -- docs/overview.md\n    inspan render --doc docs/overview.md', text)
        turn_ai_decides(self.project, 'on')
        [item] = self.docs()['items']
        self.assertEqual((item['owner'], item['aiDecision'], item['decideVia']), ('ai', True, 'proposal'))
        self.assertIn("--ai 'ai:<name>'", item['next'])
        self.assertEqual(decide_how('docs', item, None), {'decideVia': 'proposal'})

    def test_loop_mode_names_no_reason_and_states_fold_and_key(self):
        self.written()
        self.doc.write_bytes(b'edited\n')
        config = self.read('config.json')
        config['approval']['deferReview'] = {'maxOpen': 5}
        self.write('config.json', config)
        [item] = self.docs()['items']
        self.assertEqual(item['next'], 'inspan render --doc docs/overview.md', 'a stated reason acknowledges nothing')
        self.assertIn('docs', FOLDABLE)
        self.assertEqual(fold_by('docs', [item, {**item, 'state': 'stale'}, item]), {'state': {'edited': 2, 'stale': 1}})

    def test_a_baseline_gate_counts_a_new_hand_edit_as_new(self):
        # The item key stays the same whatever the state; the edit key names the hand edit a baseline did not hold.
        self.written()
        self.edit_node()
        base = open_items(self.project)
        self.assertEqual(self.docs()['items'][0]['state'], 'stale')
        self.doc.write_bytes(self.doc.read_bytes() + EDIT)
        report = open_items(self.project)
        [item] = report['categories']['docs']['items']
        self.assertEqual(item['itemKey'], base['categories']['docs']['items'][0]['itemKey'])
        verdict = gate(report, ['docs'], baseline=base)
        self.assertEqual((verdict['status'], verdict['baseline']['new']), ('failed', 1))
        self.assertEqual(gate(report, ['docs'], baseline=report)['status'], 'passed', 'the same edit is known')
        self.doc.write_bytes(self.doc.read_bytes() + b'another edit\n')
        self.assertEqual(gate(open_items(self.project), ['docs'], baseline=report)['status'], 'failed')

    def test_invalid_and_orphan_point_at_the_artifact(self):
        aid = self.malformed()
        [item] = self.docs()['items']
        self.assertEqual((item['state'], item['next'], item['owner']), ('invalid', f'inspan artifact {aid}', 'ai'))
        self.assertIn('description must be exactly', item['reason'])
        self.assertTrue(docs_line(item).startswith('fix the Artifact or its View by Proposal ('))

    def test_the_design_status_report_lists_it(self):
        self.mark()
        report = open_items(self.project)
        [item] = report['categories']['docs']['items']
        for lang in ('en', 'ko'):
            row = renderer._open_row('docs', item, {}, TEXT[lang])
            self.assertEqual(row[0], TEXT[lang]['openCategories']['docs'])
            self.assertEqual(row[3], 'unwritten')


class ScopeTests(DocsCase):
    def test_work_that_changed_a_view_node_or_names_the_file_owns_it(self):
        item = {'path': 'docs/flow.md', 'artifactId': 'a_1', 'nodeIds': ['n_a', 'n_b'], 'state': 'stale'}
        self.assertTrue(owned('docs', item, work_scope(node_ids=['n_b'])))
        self.assertTrue(owned('docs', item, work_scope(paths=['docs/flow.md'])))
        self.assertTrue(owned('docs', item, work_scope(artifact_ids=['a_1'])))
        self.assertFalse(owned('docs', item, work_scope(node_ids=['n_c'], paths=['src/a.py'])))
        self.assertIn('inspan render --doc PATH', DOCS_NOTE)

    def test_a_finish_that_changed_a_view_node_fails_until_the_document_is_rendered(self):
        self.written()
        self.edit_node('n_product')
        args = SimpleNamespace(project=None)
        mine = scoped_gate(self.project, args, work_scope(node_ids=['n_product']), lambda *_: None)
        self.assertEqual(mine['scopeGate']['failed'], ['docs'])
        self.assertEqual([(row['category'], row['owner'], row['label'], row['line']) for row in mine['left']],
                         [('docs', 'ai', 'docs/overview.md', 'inspan render --doc docs/overview.md')])
        other = scoped_gate(self.project, args, work_scope(node_ids=['n_unrelated']), lambda *_: None)
        self.assertEqual((other['scopeGate']['status'], other['elsewhere'].get('docs')), ('passed', 1))
        self.assertIn('docs', other['projectGate']['failed'])
        write_generated_docs(self.project, ['docs/overview.md'])
        again = scoped_gate(self.project, args, work_scope(node_ids=['n_product']), lambda *_: None)
        self.assertEqual(again['scopeGate']['status'], 'passed')

    def test_the_implementation_check_leaves_a_changed_generated_document_out(self):
        self.written()
        self.doc.write_bytes(self.doc.read_bytes() + EDIT)
        with project_access(self.project, mode='read') as root:
            query, _ = check_documents(read_snapshot(root))
            scope = changed_scope(root, query, changed_files=['docs/overview.md'])
        self.assertEqual(scope['changedArtifacts'], [])
        self.assertEqual(scope['files'], ['docs/overview.md'])


class SessionStartTests(DocsCase):
    def test_the_bundle_names_the_documents_and_those_not_current(self):
        self.assertNotIn('generatedDocs', session_start(self.project))
        self.written()
        self.mark('docs/other.md', marker('v_other'), 'other')
        bundle = session_start(self.project)
        self.assertEqual(bundle['generatedDocs'], {
            'documents': 2, 'paths': ['docs/other.md', 'docs/overview.md'],
            'open': [{'path': 'docs/other.md', 'state': 'missing'}], 'openCount': 1,
            'details': 'inspan open-items --category docs'})
        line = ('Generated docs (renderings of the model: read freely; change the Nodes by Proposal, never these files, '
                'then inspan render --doc PATH): docs/other.md, docs/overview.md (2); not current: docs/other.md '
                '(missing): inspan open-items --category docs')
        self.assertEqual(generated_docs_line(bundle['generatedDocs']), line)
        self.assertIn(line, session_start_text(bundle).split('\n'))
        self.assertIn(line, session_start_text(bundle, summary=True).split('\n'))
        many = {'documents': 9, 'paths': ['a'] * 5, 'open': [], 'openCount': 0, 'details': 'x'}
        self.assertIn('a, a, a, a, a, … (+4) (9)', generated_docs_line(many))


class HookTests(DocsCase):
    def payload(self, rel, tool='Edit'):
        tool_input = {'file_path': str(self.app / rel), **({'old_string': 'x', 'new_string': 'y'} if tool == 'Edit' else {})}
        return {'session_id': 's', 'hook_event_name': 'PostToolUse', 'cwd': str(self.app), 'tool_name': tool,
                'tool_input': tool_input, 'tool_response': {}}

    def test_an_edit_of_a_generated_document_gets_one_line_and_writes_nothing(self):
        self.written()
        self.doc.write_bytes(self.doc.read_bytes() + EDIT)
        before = store_bytes(self.project)
        text = post_edit_feedback(self.payload('docs/overview.md'))
        self.assertEqual(text, 'Inspan note on docs/overview.md: generated from View v_overview (a rendering of the '
                               'model). A hand edit here is not design: change the Nodes by Proposal, then inspan '
                               'render --doc docs/overview.md. Until then open-items lists it under docs (edited).\n'
                               + claude_hook.READ_ONLY)
        with patch.object(claude_hook, 'bash_changed', return_value=([self.doc], 0)):
            bash = post_edit_feedback({**self.payload('docs/overview.md'), 'tool_name': 'Bash',
                                       'tool_input': {'command': 'python edit.py'}})
        self.assertTrue(bash.startswith('Inspan note on docs/overview.md: generated from View v_overview'), bash)
        self.assertEqual(store_bytes(self.project), before, 'the hook writes nothing')

    def test_bytes_core_wrote_get_no_note_and_an_unwritten_original_its_own(self):
        aid = self.mark()
        text = post_edit_feedback(self.payload('docs/overview.md'))
        self.assertTrue(text.startswith('Inspan note on docs/overview.md: generated from View v_overview, not written by '
                                        'Inspan yet: inspan render --doc docs/overview.md replaces these bytes'), text)
        self.assertNotIn('(edited)', text)
        write_generated_docs(self.project, ['docs/overview.md'])
        for command in ('inspan render --doc docs/overview.md > /tmp/r.json', 'git checkout -- docs/overview.md'):
            with self.subTest(command=command), patch.object(claude_hook, 'bash_changed', return_value=([self.doc], 0)):
                self.assertIsNone(post_edit_feedback({**self.payload('docs/overview.md'), 'tool_name': 'Bash',
                                                      'tool_input': {'command': command}}))
        self.edit_node()  # stale: still bytes Core wrote
        self.assertIsNone(post_edit_feedback(self.payload('docs/overview.md')))
        self.assertEqual(self.state(aid), 'stale')

    def test_a_registered_file_without_a_marker_stays_as_it_was(self):
        self.mark(description='An overview written by hand')
        self.assertIsNone(post_edit_feedback(self.payload('docs/overview.md')))

    def test_a_malformed_marker_says_so(self):
        self.malformed()
        text = post_edit_feedback(self.payload('docs/overview.md'))
        self.assertIn('its Artifact marks it as a generated document, but the marker is malformed', text)

    def test_session_start_lists_the_documents_and_the_hand_edited_ones(self):
        self.assertNotIn('Generated docs', session_start_feedback({'cwd': str(self.app)}))
        aid = self.written()
        self.mark('docs/other.md', marker('v_other'), 'other')
        text = session_start_feedback({'cwd': str(self.app)})
        self.assertIn('\nGenerated docs (read freely; change the Nodes, never these files): docs/other.md, '
                      'docs/overview.md (2)\n', text)
        self.doc.write_bytes(self.doc.read_bytes() + EDIT)
        self.assertTrue(hand_edited(self.project, ModelQuery(self.project).get_artifact(aid)))
        before = store_bytes(self.project)
        text = session_start_feedback({'cwd': str(self.app)})
        self.assertIn('docs/overview.md (2); edited by hand: docs/overview.md: inspan open-items --category docs\n',
                      text)
        self.assertEqual(store_bytes(self.project), before, 'the hook writes nothing')
        self.edit_node()
        self.assertNotIn('edited by hand: docs/other.md', session_start_feedback({'cwd': str(self.app)}),
                         'an unwritten document is no hand edit')
        with patch('inspan.report.generated_docs.generated_artifacts', side_effect=RuntimeError('boom')):
            self.assertNotIn('Generated docs', session_start_feedback({'cwd': str(self.app)}), 'silent on errors')
        many = [{'id': f'a_{n}', 'path': f'docs/{n}.md'} for n in range(30)]
        with patch('inspan.report.generated_docs.generated_artifacts', return_value=many), \
                patch('inspan.report.generated_docs.hand_edited', return_value=True):
            text = session_start_feedback({'cwd': str(self.app)})
        self.assertIn('docs/0.md, docs/1.md, docs/2.md, docs/3.md, docs/4.md, … (+25) (30); edited by hand: '
                      'docs/0.md, docs/1.md, docs/2.md, docs/3.md, docs/4.md, … (+25): ', text)
        self.assertLessEqual(len(text), claude_hook.MAX_CONTEXT)


class ScanTests(DocsCase):
    def test_a_generated_document_is_scanned_as_generated(self):
        self.written()
        self.mark('.claude/rules/overview.md', temp='rules')
        self.assertEqual(generated_role_rules(self.app), ['docs/overview.md=generated'],
                         'a hidden folder or a missing file gets no rule')
        roles = {entry['path']: entry['role'] for entry in scan_inventory(self.app, rules=generated_role_rules(self.app))['files']}
        self.assertEqual(roles['docs/overview.md'], 'generated')
        result = subprocess.run([*CLI, 'scan', 'inventory', str(self.app), '--role', 'docs/overview.md=doc'],
                                cwd=self.app, text=True, encoding='utf-8', capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        roles = {entry['path']: entry['role'] for entry in json.loads(result.stdout)['files']}
        self.assertEqual(roles['docs/overview.md'], 'doc', "the user's own --role rule wins")
        result = subprocess.run([*CLI, 'scan', 'inventory', str(self.app)], cwd=self.app, text=True,
                                encoding='utf-8', capture_output=True)
        roles = {entry['path']: entry['role'] for entry in json.loads(result.stdout)['files']}
        self.assertEqual(roles['docs/overview.md'], 'generated')


if __name__ == '__main__':
    import unittest
    unittest.main()
