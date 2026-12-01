"""Conflict records (`content.x-conflicts`, core/conflict_record.py): their shape when a Proposal writes them, how
stored ones are read (warnings, never errors), and where they show: open-items, quality, read commands, context,
code targets, rule scope and the Claude Code hook."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import subprocess
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from test_artifact_model import ArtifactCase, binding, create_op
from test_cli import CLI
from test_claude_hook import HookCase
from inspan.ai.agent_context import get_agent_context
from inspan.code.code_targets import code_targets
from inspan.core import conflict_record
from inspan.core.conflict_record import (conflict_errors, conflict_index, notice, read_conflicts, write_errors,
                                         write_warnings)
from inspan.core.model_store import decode_json, encode_json
from inspan.core.project import MANAGED_GATE
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.query import ModelQuery
from inspan.core.resources import schema_directory
from inspan.core.rule_scope import list_rules
from inspan.core.validate import validate_project
from inspan.core.validate_proposal import check_proposal
from inspan.report.design_quality import inspect_quality
from inspan.report.open_items import CATEGORIES, FAIL_ON, fail_on_categories, gate, open_items, open_items_text


def reading(text, *sources, here=False):
    return {'text': text, 'sources': list(sources or ['docs/spec.md']), **({'inContent': True} if here else {})}


def entry(conflict_id='cf_transition', status='open', path='/content/rules', **extra):
    found = {'id': conflict_id, 'status': status, 'topic': 'Who may cancel', 'readings': [
        reading('Only an admin cancels', 'art:src/cancel.py', here=True), reading('The owner cancels too', 'sec_0123')]}
    if path:
        found['path'] = path
    return {**found, **extra}


NODE = {'id': 'n_dom_002', 'content': {'rules': ['a'], 'states': ['x']}}


class ShapeTests(unittest.TestCase):
    def errors(self, value, live=('n_dom_002', 'n_ux_005')):
        return conflict_errors(value, NODE, set(live))

    def test_a_well_formed_value_has_no_error(self):
        resolved = entry('cf_b', 'resolved', resolution={'text': 'The owner too', 'sources': ['person, 2026 review'],
                                                         'reading': 1})
        self.assertEqual(self.errors([entry(nodeIds=['n_ux_005']), resolved, entry('cf_c', path=None)]), [])
        self.assertEqual(self.errors([]), [])

    def test_each_rule_names_its_pointer(self):
        cases = {
            'id': ([entry('cf x')], '/0/id'),
            'one reading': ([dict(entry(), readings=[reading('a')])], '/0/readings'),
            'blank topic': ([dict(entry(), topic='  ')], '/0/topic'),
            'two inContent': ([dict(entry(), readings=[reading('a', here=True), reading('b', here=True)])], '/0/readings'),
            'annotation path': ([entry(path='/content/x-notes')], '/0/path'),
            'path outside content': ([entry(path='/title')], '/0/path'),
            'missing path when open': ([entry(path='/content/absent')], '/0/path'),
            'resolved without resolution': ([entry(status='resolved')], '/0/resolution'),
            'open with resolution': ([entry(resolution={'text': 'x', 'sources': ['y']})], '/0/resolution'),
            'reading index': ([entry(status='resolved', resolution={'text': 'x', 'sources': ['y'], 'reading': 3})],
                              '/0/resolution/reading'),
            'itself': ([entry(nodeIds=['n_dom_002'])], '/0/nodeIds/0'),
            'no live Node': ([entry(nodeIds=['n_gone_000'])], '/0/nodeIds/0'),
            'unknown key': ([entry(note='x')], '/0'),
            'repeated id': ([entry(), entry()], '/1/id'),
        }
        for name, (value, pointer) in cases.items():
            with self.subTest(name):
                self.assertIn(pointer, [p for p, _ in self.errors(value)], self.errors(value))
        self.assertEqual(self.errors('prose')[0][0], '')
        self.assertIn('at most 50', self.errors([entry(f'cf_{i}') for i in range(51)])[0][1])
        # A resolved entry may name a path that is gone: the decision moved the content.
        self.assertEqual(self.errors([entry(status='resolved', path='/content/absent',
                                            resolution={'text': 'x', 'sources': ['y']})]), [])

    def test_stored_values_are_read_leniently(self):
        node = {'id': 'n_a_000', 'lifecycle': 'draft',
                'content': {'x-conflicts': [entry(), {'id': 'cf_bad', 'status': 'open'}, 'prose',
                                            entry('cf_done', 'resolved', resolution={'text': 'x', 'sources': ['y']})]}}
        records = read_conflicts(node)
        self.assertEqual([(r['index'], r['id'], r['state']) for r in records],
                         [(0, 'cf_transition', 'open'), (1, 'cf_bad', 'malformed'), (2, None, 'malformed'),
                          (3, 'cf_done', 'resolved')])
        self.assertIn('topic', records[1]['problem'])
        self.assertEqual(read_conflicts({'content': {'x-conflicts': 'two sources disagree'}})[0]['state'], 'malformed')
        self.assertEqual(read_conflicts({'content': {}}), [])

    def test_the_index_names_the_anchor_and_the_involved_nodes_and_skips_deprecated_anchors(self):
        nodes = {'n_a_000': {'id': 'n_a_000', 'key': 'A-1', 'lifecycle': 'draft',
                             'content': {'rules': 1, 'x-conflicts': [entry(path='/content/rules', nodeIds=['n_b_000'])]}},
                 'n_b_000': {'id': 'n_b_000', 'key': 'B-1', 'lifecycle': 'draft', 'content': {}},
                 'n_c_000': {'id': 'n_c_000', 'key': 'C-1', 'lifecycle': 'deprecated',
                             'content': {'x-conflicts': [entry(path=None, nodeIds=['n_b_000'])]}}}
        index = conflict_index(nodes)
        self.assertEqual({node: [anchor for anchor, _ in found] for node, found in index.items()},
                         {'n_a_000': ['n_a_000'], 'n_b_000': ['n_a_000']})
        found = notice(nodes, ['n_b_000'])
        self.assertEqual(found['code'], 'OPEN_CONFLICTS')
        self.assertEqual(found['nodes'], [{'nodeId': 'n_b_000', 'key': 'B-1', 'conflicts': [
            {'id': 'cf_transition', 'topic': 'Who may cancel', 'path': '/content/rules', 'anchor': 'A-1',
             'inContent': 'Only an admin cancels'}]}])
        # Settling on request ranks readings by their sources: the notice says inContent, a pick and a date weigh nothing.
        self.assertIn("inContent, a model's pick and a date add no weight", found['message'])
        self.assertIsNone(notice(nodes, ['n_c_000']))

    def test_write_checks_and_advice(self):
        before = {'id': 'n_a_000', 'content': {'rules': 'one', 'x-conflicts': [entry(path='/content/rules')]}}
        # A stored value the write leaves alone is not checked again.
        broken = {'id': 'n_a_000', 'content': {'rules': 'one', 'x-conflicts': 'prose'}}
        self.assertEqual(write_errors(broken, dict(broken, title='t')), [])
        self.assertTrue(write_errors(broken, {'id': 'n_a_000', 'content': {'x-conflicts': ['prose']}}, 'tmp:a'))
        after = {'id': 'n_a_000', 'content': {'rules': 'two', 'x-conflicts': [entry(path='/content/rules')],
                                              'x-otherReadings': ['the doc says otherwise']}}
        warnings = write_warnings(before, after, ['/content/rules', '/content/x-otherReadings'])
        self.assertEqual([w.split(': ')[1] for w in warnings], ['CONFLICT_LIKE_KEY', 'DISPUTED_PATH_EDITED'])
        # Resolving the entry in the same edit is not a disputed edit.
        settled = {**after, 'content': {**after['content'], 'x-conflicts': [
            entry(status='resolved', resolution={'text': 'two', 'sources': ['person']})]}}
        self.assertEqual([w for w in write_warnings(before, settled, ['/content/rules', '/content/x-conflicts/0'])
                          if 'DISPUTED' in w], [])
        self.assertEqual(write_warnings(before, after, ['/title'])[1:], [])

    def test_removing_an_open_entry_unresolved_is_warned(self):
        before = {'id': 'n_a_000', 'content': {'rules': 'one', 'x-conflicts': [entry(path='/content/rules'),
                                                                               entry('cf_other', path=None)]}}
        codes = lambda warnings: sorted(w.split(': ')[1] for w in warnings)  # noqa: E731
        # The whole key removed with an edit of the disputed path: both the removal and the edit are named.
        gone = {'id': 'n_a_000', 'content': {'rules': 'two'}}
        warnings = write_warnings(before, gone, ['/content/rules', '/content/x-conflicts'])
        self.assertEqual(codes(warnings), ['DISPUTED_PATH_EDITED', 'OPEN_CONFLICT_REMOVED', 'OPEN_CONFLICT_REMOVED'])
        self.assertIn('cf_transition', ' '.join(warnings))
        # One entry removed, the disputed path left alone.
        one = {'id': 'n_a_000', 'content': {'rules': 'one', 'x-conflicts': [entry('cf_other', path=None)]}}
        self.assertEqual(codes(write_warnings(before, one, ['/content/x-conflicts/0'])), ['OPEN_CONFLICT_REMOVED'])
        # Resolving it is not a removal; a resolved entry may be removed.
        resolved = entry(status='resolved', resolution={'text': 'two', 'sources': ['person']})
        settled = {'id': 'n_a_000', 'content': {'rules': 'two', 'x-conflicts': [resolved, entry('cf_other', path=None)]}}
        self.assertEqual(write_warnings(before, settled, ['/content/rules', '/content/x-conflicts/0']), [])
        cleared = {'id': 'n_a_000', 'content': {'rules': 'two', 'x-conflicts': [entry('cf_other', path=None)]}}
        self.assertEqual(write_warnings(settled, cleared, ['/content/x-conflicts/0']), [])

    def test_a_resolution_that_still_holds_a_template_placeholder_is_refused(self):
        for pointer, resolution in (('/0/resolution/text', {'text': '<the decision>', 'sources': ['person']}),
                                    ('/0/resolution/sources/1', {'text': 'two', 'sources': ['person', ' <Where the person decided> ']})):
            with self.subTest(pointer):
                value = [entry(status='resolved', resolution=resolution)]
                self.assertIn(pointer, [p for p, _ in conflict_errors(value, NODE)])
                self.assertEqual(read_conflicts({'content': {'x-conflicts': value}})[0]['state'], 'malformed')

    def test_fitted_entries_cut_texts_then_entries_then_keep_counts(self):
        many = [{'nodeId': 'n_a_000', 'key': 'A-1', 'conflicts': [
            {'id': f'cf_{i}', 'topic': 't', 'path': None, 'anchor': 'A-1', 'inContent': 'x'} for i in range(5)]}]
        self.assertEqual(conflict_record.fitted_entries(many, lambda found, cut: True), (many, None))
        for allowed in conflict_record.CUTS:
            found, cut = conflict_record.fitted_entries(many, lambda found, cut: cut == allowed)
            with self.subTest(allowed):
                self.assertEqual(cut, allowed)
                item = found[0]
                self.assertEqual(len(item['conflicts']) + item.get('omittedConflicts', 0), 5)
                self.assertEqual('inContent' in item['conflicts'][0] if item['conflicts'] else False, False)
        found, cut = conflict_record.fitted_entries(many, lambda found, cut: False)
        self.assertEqual((cut, found[0]['conflicts'], found[0]['omittedConflicts']), ('count', [], 5))
        self.assertEqual(many[0]['conflicts'][0]['inContent'], 'x', 'the entries given are not changed')


class SharedCasesTests(unittest.TestCase):
    def test_core_reads_the_cases_the_gui_content_view_is_held_to(self):
        """conflict-cases.json: the GUI content view (content.mjs conflictStates) must agree with read_conflicts."""
        cases = json.loads((Path(__file__).resolve().parents[1] / 'src/inspan/gui/static/tests/conflict-cases.json')
                           .read_text(encoding='utf-8'))['cases']
        self.assertGreater(len(cases), 30)
        for case in cases:
            with self.subTest(case['name']):
                self.assertEqual([r['state'] for r in read_conflicts({'content': {'x-conflicts': case['value']}})],
                                 case['states'])


class ConflictCase(ArtifactCase):
    def update(self, node_id, changes, suffix):
        node = ModelQuery(self.project).get_node(node_id)
        return {'opId': 'op_' + suffix, 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'record a conflict',
                'nodeId': node_id, 'expectedRevision': node['revision'], 'changes': changes}

    def open_conflict(self, node_id='n_dom_002', value=None, suffix='conflict'):
        value = value or [entry(nodeIds=['n_ux_005'])]
        return self.commit_ops([self.update(node_id, [{'op': 'add', 'path': '/content/x-conflicts', 'value': value}],
                                            suffix)], suffix)

    def store(self, node_id, value):
        """Writes a value straight into the stored Node (as an older drafter did), bypassing the write check."""
        path = self.project / f'model/nodes/{node_id}.json'
        node = decode_json(path.read_bytes())
        node['content']['x-conflicts'] = value
        path.write_bytes(encode_json(node))


class CompileTests(ConflictCase):
    def test_recording_a_conflict_is_an_annotation_without_impact(self):
        change, meta, _ = self.open_conflict()
        self.assertEqual(change['impacts'], [], 'x-conflicts alone propagates nothing (annotation_only)')
        self.assertEqual(read_conflicts(ModelQuery(self.project).get_node('n_dom_002'))[0]['state'], 'open')
        errors, warnings = validate_project(self.project, quiet=True)
        self.assertEqual((errors, [w for w in warnings if 'conflict record' in w]), ([], []))

    def test_a_bad_entry_is_refused_by_compile_and_validate_proposal_alike(self):
        bad = self.update('n_dom_002', [{'op': 'add', 'path': '/content/x-conflicts',
                                         'value': [entry(path='/content/x-notes', nodeIds=['n_gone_000'])]}], 'bad')
        with self.assertRaisesRegex(CompileError, r'op_bad: n_dom_002:content:/content/x-conflicts/0/path '
                                                  r'\(conflict record\): .*annotation key'):
            compile_proposal(self.plan([bad], 'bad'), self.project)
        errors = check_proposal(self.plan([bad], 'bad'), self.project)['errors']
        self.assertTrue(any(e.startswith('op_bad: n_dom_002:content:/content/x-conflicts/0/path') for e in errors), errors)
        create = {'opId': 'op_new', 'action': 'create_node', 'basis': 'user_explicit', 'reason': 'r', 'tempId': 'tmp:new',
                  'node': {'layer': 'L3', 'type': 'user_flow', 'title': 'New flow',
                           'content': {'description': 'd', 'x-conflicts': [dict(entry(path=None), readings=[])]}}}
        with self.assertRaisesRegex(CompileError, r'op_new: tmp:new:content:/content/x-conflicts/0/readings'):
            compile_proposal(self.plan([create], 'new'), self.project)
        self.assertTrue(any(e.startswith('op_new: tmp:new:content:/content/x-conflicts/0/readings')
                            for e in check_proposal(self.plan([create], 'new'), self.project)['errors']))

    def test_a_stored_malformed_value_warns_and_other_edits_still_compile(self):
        self.store('n_dom_002', [{'id': 'cf_old', 'note': 'docs and code disagree'}])
        errors, warnings = validate_project(self.project, quiet=True)
        self.assertEqual(errors, [])
        self.assertTrue(any(w.startswith('n_dom_002: /content/x-conflicts/0 (conflict record)') for w in warnings), warnings)
        rename = self.update('n_dom_002', [{'op': 'replace', 'path': '/title', 'value': 'Renamed'}], 'rename')
        compile_proposal(self.plan([rename], 'rename'), self.project)

    def test_a_stored_entry_naming_a_deleted_node_warns(self):
        self.store('n_dom_002', [entry(nodeIds=['n_gone_000'])])
        self.assertIn('n_dom_002: /content/x-conflicts/0/nodeIds/0 (conflict record): n_gone_000 is no live Node',
                      validate_project(self.project, quiet=True)[1])

    def test_conflict_like_keys_and_disputed_edits_are_advised(self):
        self.open_conflict()
        node = ModelQuery(self.project).get_node('n_dom_002')
        edit = self.update('n_dom_002', [{'op': 'add', 'path': '/content/rules/-', 'value': 'owner cancels'},
                                         {'op': 'add', 'path': '/content/x-otherReadings', 'value': ['the doc']}], 'edit')
        _, meta = compile_proposal(self.plan([edit], 'edit'), self.project)
        codes = [w.split(': ')[2] for w in meta['warnings'] if w.startswith('op_edit: n_dom_002: ')]
        self.assertEqual(sorted(codes), ['CONFLICT_LIKE_KEY', 'DISPUTED_PATH_EDITED'])
        checked = check_proposal(self.plan([edit], 'edit'), self.project)['warnings']
        self.assertEqual(sorted(w.split(': ')[2] for w in checked if w.startswith('op_edit: n_dom_002: ')), sorted(codes))
        self.assertEqual(node['revision'], edit['expectedRevision'])

    def test_only_hiding_an_open_entry_is_a_destructive_annotation_edit(self):
        """Rewriting a malformed entry as records and dropping a free note is annotation_only, whether or not the
        key was there before (ENG-001 against ARC-001 in the field run); removing an open entry unresolved is
        destructive_change, which Balanced and the explicit-risk list review."""
        from inspan.core.apply_engine import prepare_apply

        def risks(changes, suffix):
            node = ModelQuery(self.project).get_node('n_dom_002')
            op = {**self.update('n_dom_002', changes, suffix), 'expectedRevision': node['revision']}
            change, _ = compile_proposal(self.plan([op], suffix), self.project)
            return prepare_apply(self.project, change)['approvalRequirement']['riskFlags']
        self.store('n_dom_002', ['docs and code disagree on who cancels'])
        path = self.project / 'model/nodes/n_dom_002.json'
        node = decode_json(path.read_bytes())
        node['content'].update({'x-staleDocs': 'the flowchart is old', 'x-note': 'second note'})
        path.write_bytes(encode_json(node))
        rewrite = [{'op': 'replace', 'path': '/content/x-conflicts', 'value': [entry(), entry('cf_second')]},
                   {'op': 'remove', 'path': '/content/x-staleDocs'}, {'op': 'remove', 'path': '/content/x-note'}]
        self.assertEqual(risks(rewrite, 'rewrite'), [])
        self.assertEqual(risks([{'op': 'remove', 'path': '/content/x-conflicts'}], 'malformed'), [])
        self.open_conflict(value=[entry()], suffix='open')
        self.assertEqual(risks([{'op': 'remove', 'path': '/content/x-conflicts'}], 'hide'),
                         ['destructive_change', 'resolves_question'])
        resolved = dict(entry(), status='resolved', resolution={'text': 'Admins only', 'sources': ['meeting']})
        self.assertEqual(risks([{'op': 'replace', 'path': '/content/x-conflicts', 'value': [resolved]}], 'settle'),
                         ['resolves_question'])

    def test_dropping_an_open_entry_is_warned_by_compile_and_validate_proposal_alike(self):
        self.open_conflict()
        drop = self.update('n_dom_002', [{'op': 'add', 'path': '/content/rules/-', 'value': 'owner cancels'},
                                         {'op': 'remove', 'path': '/content/x-conflicts'}], 'drop')
        _, meta = compile_proposal(self.plan([drop], 'drop'), self.project)
        codes = sorted(w.split(': ')[2] for w in meta['warnings'] if w.startswith('op_drop: n_dom_002: '))
        self.assertEqual(codes, ['DISPUTED_PATH_EDITED', 'OPEN_CONFLICT_REMOVED'])
        checked = check_proposal(self.plan([drop], 'drop'), self.project)['warnings']
        self.assertEqual(sorted(w.split(': ')[2] for w in checked if w.startswith('op_drop: n_dom_002: ')), codes)


class OpenItemsTests(ConflictCase):
    def test_open_entries_are_the_persons_in_every_mode_and_malformed_ones_the_ais(self):
        self.open_conflict()
        self.store('n_ux_005', 'prose about two sources')
        for mode in ('strict', 'balanced', 'autonomous'):
            config = self.read('config.json')
            config['approval'] = {'defaultMode': mode}
            self.write('config.json', config)
            report = open_items(self.project)
            items = report['categories']['conflicts']['items']
            with self.subTest(mode):
                self.assertEqual([(i['key'], i['state'], i['owner']) for i in items],
                                 [('DOM-002', 'open', 'human'), ('UX-005', 'malformed', 'ai')])
        self.assertEqual(report['scope']['openConflicts'], 1)
        item = items[0]
        self.assertEqual((item['conflictId'], item['path'], item['involved'], item['next']),
                         ('cf_transition', '/content/rules', [{'nodeId': 'n_ux_005', 'key': 'UX-005'}], 'inspan get DOM-002'))
        self.assertEqual([r['inContent'] for r in item['readings']], [True, False])
        self.assertEqual(items[1]['next'], 'inspan content-schemas --node UX-005')
        self.assertIn('conflicts', CATEGORIES)
        self.assertIn('conflicts', fail_on_categories(['any']))
        self.assertEqual(gate(report, fail_on_categories(['conflicts']))['status'], 'failed')
        self.assertEqual(gate(report, fail_on_categories([MANAGED_GATE]))['failed'], [],
                         'the managed handoff gate does not select conflicts')
        self.assertIn('Open conflicts between sources', open_items_text(report))
        self.assertEqual(FAIL_ON[-1], 'any')

    def test_the_resolve_template_becomes_a_compiling_proposal(self):
        self.open_conflict()
        item = open_items(self.project)['categories']['conflicts']['items'][0]
        # Each placeholder is unquoted: a partly filled template is still no JSON.
        partly = item['resolve'].replace('<index of the chosen reading>', '1').replace('<the decided value>', '["x"]')
        with self.assertRaises(ValueError):
            json.loads(partly)
        filled = (partly.replace('<the decision>', '"The owner cancels too"')
                  .replace('<where the person decided>', '"person, design review"').replace('["x"]', '["owner cancels"]'))
        op = {'opId': 'op_resolve', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'the person decided',
              'nodeId': item['nodeId'], 'expectedRevision': item['expectedRevision'], 'changes': json.loads(filled)}
        self.commit_ops([op], 'resolve')
        self.assertEqual(open_items(self.project)['categories']['conflicts']['items'], [])
        with self.assertRaises(ValueError):
            json.loads(item['resolve'])  # unedited, the template is no JSON

    def test_deprecated_anchors_have_no_items(self):
        self.store('n_dom_002', [entry()])
        node = self.read('model/nodes/n_dom_002.json')
        node['lifecycle'] = 'deprecated'
        self.write('model/nodes/n_dom_002.json', node)
        self.assertEqual(open_items(self.project)['categories']['conflicts']['items'], [])


class ShownTests(ConflictCase):
    def test_quality_findings_fit_the_report_schema(self):
        self.open_conflict()
        node = self.read('model/nodes/n_arc_008.json')
        node['content']['x-otherReadings'] = ['the doc says GET']
        self.write('model/nodes/n_arc_008.json', node)
        report = inspect_quality(self.project)
        schema = decode_json((schema_directory() / 'quality-report.schema.json').read_bytes())
        Draft202012Validator(schema).validate(report)
        found = {(f['ruleId'], f['targetId'], f['path'], tuple(f['nodeIds'])) for f in report['findings']
                 if 'conflict' in f['ruleId']}
        self.assertEqual(found, {('node.open_conflict', 'n_dom_002', '/content/x-conflicts/0', ('n_dom_002', 'n_ux_005')),
                                 ('node.conflict_like_note', 'n_arc_008', '/content/x-otherReadings', ('n_arc_008',))})
        alone = inspect_quality(self.project, 'n_ux_005')['findings']
        self.assertIn('node.open_conflict', [f['ruleId'] for f in alone], 'an involved Node selected alone sees the entry')

    def test_get_search_and_list_print_a_notice_on_stderr_only(self):
        app = str(self.project.parent)
        quiet = subprocess.run([*CLI, 'get', 'PRD-003', '--project', app], capture_output=True)
        self.assertEqual(quiet.stderr, b'')
        self.open_conflict()
        for args in (['get', 'UX-005'], ['search', 'cancel'], ['list', '--layer', 'L1']):
            with self.subTest(args):
                done = subprocess.run([*CLI, *args, '--project', app], capture_output=True)
                self.assertEqual(done.returncode, 0, done.stderr)
                json.loads(done.stdout)  # stdout stays the command's own JSON
                said = json.loads(done.stderr)['notice']
                self.assertEqual(said['code'], 'OPEN_CONFLICTS')
                self.assertEqual(said['nodes'][0]['conflicts'][0]['id'], 'cf_transition')
        node = json.loads(subprocess.run([*CLI, 'get', 'DOM-002', '--project', app], capture_output=True).stdout)
        self.assertEqual(node, ModelQuery(self.project).get_node('n_dom_002'), 'stdout is the stored Node as it is')

    def test_context_keeps_conflicts_when_content_is_omitted(self):
        self.open_conflict()
        query = ModelQuery(self.project)
        whole = query.context('n_ux_005', 1, 100000)
        self.assertEqual(whole['conflicts'][0]['nodeId'], 'n_dom_002')
        small = len(json.dumps({**whole, 'content': {}, 'omittedContentIds': [n['id'] for n in whole['nodes']]},
                               ensure_ascii=False))
        tight = query.context('n_ux_005', 1, small)
        self.assertEqual(tight['content'], {})
        self.assertEqual(tight['conflicts'], whole['conflicts'])
        self.assertNotIn('conflicts', query.context('n_arc_008', 0, 100000))

    def test_many_conflicts_are_cut_to_fit_the_default_budget_instead_of_failing(self):
        long = lambda i: f'{i:02d} ' + 'available stock formula disagreement ' * 5  # noqa: E731
        value = [dict(entry(f'cf_{i:02d}', nodeIds=['n_ux_005']), topic=long(i)[:200], readings=[
            reading('on hand - reserved + inbound ' * 20, 'art:src/stock.py', here=True), reading('on hand', 'sec_0123')])
            for i in range(12)]
        self.open_conflict(value=value)
        query = ModelQuery(self.project)
        whole = query.context('n_ux_005', 1, 100000)
        self.assertNotIn('conflictsCut', whole)
        self.assertGreater(len(json.dumps(whole['conflicts'], ensure_ascii=False)), 5000)
        cut = query.context('n_ux_005')  # the default --max-chars 5000
        self.assertLessEqual(len(json.dumps(cut, ensure_ascii=False)), 5000)
        self.assertIn(cut['conflictsCut'], conflict_record.CUTS)
        self.assertEqual({item['nodeId']: len(item['conflicts']) + item.get('omittedConflicts', 0) for item in cut['conflicts']},
                         {'n_dom_002': 12, 'n_ux_005': 12})
        self.write('model/views/v_conflicts.json', {'schemaVersion': '0.0.1', 'id': 'v_conflicts', 'revision': 1,
                                                    'title': 'Rules', 'sections': [{'title': 'Rules', 'nodeIds': ['n_ux_005']}]})
        bare = get_agent_context(self.project, 'v_conflicts', max_chars=3000)
        self.assertIn(bare['conflictsCut'], conflict_record.CUTS)
        self.assertLessEqual(len(json.dumps(bare, ensure_ascii=False)), 3000)

    def test_agent_context_keeps_conflicts(self):
        self.open_conflict()
        self.write('model/views/v_conflicts.json', {'schemaVersion': '0.0.1', 'id': 'v_conflicts', 'revision': 1,
                                                    'title': 'Rules', 'sections': [{'title': 'Rules', 'nodeIds': ['n_ux_005']}]})
        whole = get_agent_context(self.project, 'v_conflicts', max_chars=100000)
        self.assertEqual([c['id'] for c in whole['conflicts'][0]['conflicts']], ['cf_transition'])
        bare = len(json.dumps({**whole, 'content': {}, 'omittedContentIds': ['n_ux_005']}, ensure_ascii=False))
        tight = get_agent_context(self.project, 'v_conflicts', max_chars=bare)
        self.assertEqual((tight['content'], tight['conflicts']), ({}, whole['conflicts']))

    def test_code_targets_rules_and_content_schemas_carry_it(self):
        self.open_conflict()
        self.register([binding('n_dom_002')], path='src/cancel.py', suffix='code')
        targets = code_targets(self.project, 'n_dom_002')
        self.assertEqual((targets['openConflicts'], targets['conflicts'][0]['path']), (1, '/content/rules'))
        self.assertNotIn('openConflicts', code_targets(self.project, 'n_prd_003'))
        node = self.read('model/nodes/n_ux_005.json')  # a rule that the conflict of DOM-002 involves
        node['content']['appliesTo'] = ['src/**']
        self.write('model/nodes/n_ux_005.json', node)
        self.assertEqual([r.get('openConflicts') for r in list_rules(self.project)['rules']], [1])
        schemas = ModelQuery(self.project).get_content_schemas('n_dom_002')
        self.assertEqual(schemas['reservedAnnotations']['x-conflicts']['schema']['items'], conflict_record.ENTRY_SCHEMA)
        self.assertIn('reservedAnnotations', ModelQuery(self.project).get_content_schemas(node_type='domain_rule'))
        example = schemas['reservedAnnotations']['x-conflicts']['example'][0]
        self.assertEqual(conflict_errors([dict(example, nodeIds=['n_ux_005'], path='/content/rules')], NODE), [])


class HookTests(HookCase):
    def test_an_edit_of_a_file_bound_to_a_disputed_node_names_the_conflict(self):
        self.app_file('src/app.py', b'x = 1\n')
        self.register([binding('n_dom_002')], path='src/app.py', suffix='code')
        quiet = self.feedback('src/app.py')
        self.assertNotIn('open conflict', quiet)
        node = ModelQuery(self.project).get_node('n_dom_002')
        op = {'opId': 'op_conflict', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'two sources',
              'nodeId': 'n_dom_002', 'expectedRevision': node['revision'],
              'changes': [{'op': 'add', 'path': '/content/x-conflicts', 'value': [entry()]}]}
        self.commit_ops([op], 'conflict')
        text = self.feedback('src/app.py')
        self.assertIn("- DOM-002: open conflict cf_transition 'Who may cancel' (/content/rules); the person decides, "
                      'do not settle it in code (inspan get DOM-002)', text)


if __name__ == '__main__':
    unittest.main()
