"""A generated document is a View's rendering registered as a file: only `render --doc` writes it, and a hand edit
is never overwritten without an acknowledgement. Every project is a temporary copy."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import stat
import subprocess
from unittest.mock import patch

from test_ai_decides import turn_ai_decides
from test_cli import CLI
from test_view_transactions import ViewProjectCase
from inspan.core.ai_decisions import decision_feed
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.artifact_model import generated_marker, generated_marker_issue
from inspan.core.artifact_observation import (ArtifactObservationError, change_set_targets, observation_records,
                                              observe_change_set, record_artifact_observation,
                                              record_artifact_observations)
from inspan.core.model_store import decode_json, encode_json, project_access, read_snapshot
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.query import ModelQuery
from inspan.core.validate import check_snapshot
from inspan.report import generated_docs
from inspan.report.generated_docs import GeneratedDocError, doc_state, render_document, write_generated_docs
from inspan.report.view_renderer import GENERATED_NOTICE, render_view

DECISION = {'decidedBy': 'ai:loop', 'reason': 'Compared the hand edit with DOM-001: it restates the model',
            'evidence': [{'reference': 'docs/overview.md', 'description': 'the edit adds no decision'}]}


def marker(view='v_overview', lang=None):
    return f'inspan:generated view={view}' + (f' lang={lang}' if lang else '')


class GeneratedDocCase(ViewProjectCase):
    def setUp(self):
        super().setUp()
        self.app = self.project.parent
        self.doc = self.app / 'docs/overview.md'
        self.doc.parent.mkdir()
        self.doc.write_bytes(b'# Overview (hand-written)\n')
        self.commits = 0

    def commit(self, *operations):
        self.commits += 1
        change, meta = compile_proposal(self.proposal_with(list(operations), f'doc{self.commits}'), self.project)
        prepared = prepare_apply(self.project, change)
        apply_changeset(self.project, prepared, self.approve(prepared))
        return change, meta

    def create_doc(self, path='docs/overview.md', description=None, temp='doc', bindings=()):
        return {'opId': f'op_{temp}', 'action': 'create_artifact', 'basis': 'user_explicit',
                'reason': 'Generate this document from its View', 'tempId': f'tmp:{temp}',
                'artifact': {'path': path, 'bindings': list(bindings),
                             **({'description': description} if description is not None else {})}}

    def mark(self, path='docs/overview.md', description=None, temp='doc'):
        _, meta = self.commit(self.create_doc(path, marker() if description is None else description, temp))
        return meta['temporaryIds'][f'tmp:{temp}']

    def edit_node(self, node_id='n_foundation', text='Revised intent'):
        node = ModelQuery(self.project).get_node(node_id)
        return self.commit({'opId': 'op_edit', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'Revise',
                            'nodeId': node_id, 'expectedRevision': node['revision'],
                            'changes': [{'op': 'replace', 'path': '/content/description', 'value': text}]})

    def judged(self, aid):
        with project_access(self.project, mode='read') as root:
            snapshot = read_snapshot(root)
            checked = check_snapshot(snapshot)
            query = ModelQuery.from_snapshot(snapshot, checked)
            return doc_state(root, snapshot, checked, query, query.artifacts[aid])

    def rendering(self, aid):
        return self.judged(aid)['rendered']

    def state(self, aid):
        return self.judged(aid)['state']

    def scope(self, node_id, *globs):
        node = self.read(f'model/nodes/{node_id}.json')
        node['content']['appliesTo'] = list(globs)
        self.write(f'model/nodes/{node_id}.json', node)


class MarkerTests(GeneratedDocCase):
    def test_the_marker_grammar(self):
        doc = {'path': 'docs/a.md', 'bindings': []}
        self.assertIsNone(generated_marker({**doc, 'description': 'An overview'}))
        self.assertIsNone(generated_marker(doc))
        self.assertEqual(generated_marker({**doc, 'description': marker()}),
                         {'viewId': 'v_overview', 'lang': 'en', 'format': 'markdown', 'frontmatter': False})
        self.assertEqual(generated_marker({**doc, 'path': '.claude/rules/db.md', 'description': marker(lang='ko')}),
                         {'viewId': 'v_overview', 'lang': 'ko', 'format': 'markdown', 'frontmatter': True})
        self.assertEqual(generated_marker({**doc, 'path': 'docs/a.html', 'description': marker()})['format'], 'html')
        for broken in ({'description': marker() + ' '}, {'description': marker(lang='fr')},
                       {'description': 'inspan:generated'}, {'path': 'docs/a.txt', 'description': marker()},
                       {'path': '.claude/rules/a.html', 'description': marker()},
                       {'bindings': [{'nodeId': 'n_x'}], 'description': marker()},
                       {'condition': {'state': 'dead'}, 'description': marker()}):
            with self.subTest(broken=broken):
                found, issue = generated_marker_issue({**doc, **broken})
                self.assertEqual(found, 'invalid')
                self.assertIn('docs/a' if 'path' not in broken else broken['path'], issue)


class GeneratedRenderTests(GeneratedDocCase):
    def test_generated_markdown_is_the_compact_rendering_under_a_first_line_and_deterministic(self):
        aid = self.mark()
        data = self.rendering(aid).decode('utf-8')
        first, rest = data.split('\n\n', 1)
        self.assertEqual(first, GENERATED_NOTICE.format(view='v_overview', artifact=aid, path='docs/overview.md'))
        self.assertTrue(first.startswith('<!-- inspan:generated view=v_overview artifact=' + aid))
        self.assertIn('inspan render --doc docs/overview.md -->', first)
        self.assertEqual(rest, render_view(self.project, 'v_overview', compact=True)['content'])
        self.assertNotIn('<a id=', data)
        self.assertEqual(self.rendering(aid), self.rendering(aid))
        self.assertNotIn('inspan:generated', render_view(self.project, 'v_overview')['content'])

    def test_a_rules_file_gets_the_union_of_applies_to_in_view_order(self):
        self.scope('n_product', 'src/**', 'tests/**')
        self.scope('n_foundation', 'lib/*.py', 'src/**')
        aid = self.mark('.claude/rules/overview.md')
        data = self.rendering(aid).decode('utf-8')
        self.assertTrue(data.startswith('---\npaths:\n  - "lib/*.py"\n  - "src/**"\n  - "tests/**"\n---\n'
                                        '<!-- inspan:generated view=v_overview'), data[:200])

    def test_a_rules_file_reads_applies_to_as_inspan_rules_does(self):
        # A stored string is one pattern (never its characters); prose and invalid globs govern no path.
        node = self.read('model/nodes/n_foundation.json')
        node['content']['appliesTo'] = 'src/**/*.ts'
        self.write('model/nodes/n_foundation.json', node)
        self.scope('n_product', 'all API handlers', '/abs/x', 'lib/**')
        aid = self.mark('.claude/rules/overview.md')
        data = self.rendering(aid).decode('utf-8')
        self.assertTrue(data.startswith('---\npaths:\n  - "src/**/*.ts"\n  - "lib/**"\n---\n'), data[:200])
        node['content']['appliesTo'] = ['every handler']
        self.write('model/nodes/n_foundation.json', node)
        self.scope('n_product', '/abs/x')
        self.assertEqual(self.state(aid), 'invalid', 'no usable glob: the rule would apply to no path')

    def test_a_rules_file_without_any_applies_to_is_invalid(self):
        aid = self.mark('.claude/rules/overview.md')
        found = self.judged(aid)
        self.assertEqual(found['state'], 'invalid')
        self.assertIn('appliesTo', found['reason'])

    def test_html_keeps_the_full_document_with_the_line_in_its_head(self):
        aid = self.mark('docs/overview.html')
        data = self.rendering(aid).decode('utf-8')
        self.assertIn('<head><!-- inspan:generated view=v_overview artifact=' + aid, data)
        self.assertIn('class="toc"', data)


class DocStateTests(GeneratedDocCase):
    def test_unwritten_current_stale_edited_and_back(self):
        aid = self.mark()
        self.assertEqual(self.state(aid), 'unwritten')
        write_generated_docs(self.project, ['docs/overview.md'])
        self.assertEqual(self.state(aid), 'current')
        first = self.doc.read_bytes()
        self.edit_node()
        self.assertEqual(self.state(aid), 'stale')
        write_generated_docs(self.project, ['docs/overview.md'])
        self.assertEqual(self.state(aid), 'current')
        self.doc.write_bytes(first)  # an older rendering Core wrote: a merge or a checkout, not a hand edit
        self.assertEqual(self.state(aid), 'stale')
        self.doc.write_bytes(self.doc.read_bytes() + b'\nA decision written by hand.\n')
        self.assertEqual(self.state(aid), 'edited')
        self.doc.unlink()
        self.assertEqual(self.state(aid), 'missing')

    def test_observations_from_before_the_marker_judge_nothing(self):
        # A registered hand-written file observed, edited, then marked: Core never wrote those bytes.
        _, meta = self.commit(self.create_doc(description='An overview written by hand'))
        aid = meta['temporaryIds']['tmp:doc']
        record_artifact_observation(self.project, aid, outside=None)
        observed = self.doc.read_bytes()
        self.doc.write_bytes(b'# Overview (edited after it was observed)\n')
        artifact = ModelQuery(self.project).get_artifact(aid)
        self.commit({'opId': 'op_mark', 'action': 'update_artifact', 'basis': 'user_explicit', 'reason': 'Generate it',
                     'artifactId': aid, 'expectedRevision': artifact['revision'],
                     'changes': [{'op': 'replace', 'path': '/description', 'value': marker()}]})
        found = self.judged(aid)
        self.assertEqual((found['state'], len(found['records']), found['baseline']), ('unwritten', 1, []))
        self.doc.write_bytes(observed)
        self.assertEqual(self.state(aid), 'unwritten', 'an observed hand-written original is no stale rendering')
        [item] = write_generated_docs(self.project, ['docs/overview.md'])['results']
        self.assertEqual((item['stateBefore'], item['action']), ('unwritten', 'written'))
        self.assertEqual(self.state(aid), 'current')
        self.doc.write_bytes(observed)
        self.assertEqual(self.state(aid), 'edited')

    def test_unrecorded_invalid_and_orphan(self):
        aid = self.mark()
        self.doc.write_bytes(self.rendering(aid))
        self.assertEqual(self.state(aid), 'unrecorded')
        other = self.mark('docs/other.md', marker('v_other'), 'other')
        node = ModelQuery(self.project).views['v_other']
        self.commit({'opId': 'op_drop', 'action': 'delete_view', 'basis': 'user_explicit', 'reason': 'Drop it',
                     'viewId': 'v_other', 'expectedRevision': node['revision']})
        found = self.judged(other)
        self.assertEqual((found['state'], found['viewId']), ('orphan', 'v_other'))
        record = self.read(f'model/artifacts/{aid}.json')
        record['description'] = 'inspan:generated view='  # a hand edit of the model file
        self.write(f'model/artifacts/{aid}.json', record)
        self.assertEqual(self.state(aid), 'invalid')

    def test_a_model_with_structural_errors_is_invalid(self):
        aid = self.mark()
        (self.project / 'model/nodes/n_broken.json').write_bytes(b'{')
        found = self.judged(aid)
        self.assertEqual(found['state'], 'invalid')
        self.assertIn('structural', found['reason'])


class WriteTests(GeneratedDocCase):
    def test_unwritten_is_replaced_and_recorded_once(self):
        aid = self.mark()
        result = write_generated_docs(self.project, ['docs/overview.md'])
        [item] = result['results']
        self.assertEqual((result['kind'], result['status']), ('generated_docs_write', 'written'))
        self.assertEqual((item['stateBefore'], item['action'], item['viewId']), ('unwritten', 'written', 'v_overview'))
        self.assertEqual(self.doc.read_bytes(), self.rendering(aid))
        self.assertEqual(item['bytes'], len(self.doc.read_bytes()))
        [record] = observation_records(self.project, aid)
        self.assertEqual(record['id'], item['observationId'])
        self.assertNotIn('designChange', record)
        again = write_generated_docs(self.project, ['docs/overview.md'])
        self.assertEqual((again['status'], again['results'][0]['action']), ('current', 'none'))
        self.assertEqual(len(observation_records(self.project, aid)), 1)

    def test_an_unrecorded_rendering_is_only_recorded(self):
        aid = self.mark()
        self.doc.write_bytes(self.rendering(aid))
        [item] = write_generated_docs(self.project, ['docs/overview.md'])['results']
        self.assertEqual((item['stateBefore'], item['action']), ('unrecorded', 'recorded'))
        self.assertEqual(self.state(aid), 'current')

    def test_a_missing_file_and_its_folders_are_created(self):
        aid = self.mark('docs/deep/er/overview.md')
        [item] = write_generated_docs(self.project, ['docs/deep/er/overview.md'])['results']
        self.assertEqual((item['stateBefore'], item['action']), ('missing', 'written'))
        self.assertEqual((self.app / 'docs/deep/er/overview.md').read_bytes(), self.rendering(aid))

    def test_an_edited_file_is_refused_without_an_acknowledgement(self):
        aid = self.mark()
        write_generated_docs(self.project, ['docs/overview.md'])
        edited = self.doc.read_bytes() + b'\nDecided by hand: keep 30 days.\n'
        self.doc.write_bytes(edited)
        result = write_generated_docs(self.project, ['docs/overview.md'])
        [item] = result['results']
        self.assertEqual((result['status'], item['action'], item['error']['code']),
                         ('refused', 'refused', 'GENERATED_DOC_EDITED'))
        self.assertIn('git diff -- docs/overview.md', item['error']['message'])
        self.assertEqual(item['error']['nextArgv'], [['inspan', 'render', '--doc', 'docs/overview.md', '--reason',
                                                      '<what you inspected>']])
        self.assertEqual(self.doc.read_bytes(), edited)
        self.assertEqual(len(observation_records(self.project, aid)), 1)
        with self.assertRaises(ArtifactObservationError):  # the placeholder is no reason
            write_generated_docs(self.project, ['docs/overview.md'], reason='<what you inspected>')
        why = 'The edit restated DOM-001; nothing to carry into the model'
        [item] = write_generated_docs(self.project, ['docs/overview.md'], reason=why)['results']
        self.assertEqual((item['action'], item['acknowledged']), ('written', {'reason': why}))
        self.assertEqual(observation_records(self.project, aid)[-1]['designChange'], {'reason': why})
        self.assertEqual(self.state(aid), 'current')

    def test_a_reason_given_without_an_edit_is_not_stored(self):
        aid = self.mark()
        write_generated_docs(self.project, ['docs/overview.md'], reason='nothing was edited')
        self.assertNotIn('designChange', observation_records(self.project, aid)[-1])

    def test_loop_mode_refuses_a_reason(self):
        self.mark()
        write_generated_docs(self.project, ['docs/overview.md'])
        self.doc.write_bytes(b'edited\n')
        config = self.read('config.json')
        config['approval']['deferReview'] = {'maxOpen': 5}
        self.write('config.json', config)
        [item] = write_generated_docs(self.project, ['docs/overview.md'], reason='overwrite it')['results']
        self.assertEqual(item['error']['code'], 'GENERATED_DOC_EDITED')
        self.assertIn('git checkout -- docs/overview.md', item['error']['message'])
        self.assertNotIn('nextArgv', item['error'])
        self.assertEqual(self.doc.read_bytes(), b'edited\n')

    def test_the_ai_decider_overwrites_an_edit_with_an_ai_decision_the_feed_lists(self):
        aid = self.mark()
        write_generated_docs(self.project, ['docs/overview.md'])
        self.doc.write_bytes(b'edited\n')
        with self.assertRaises(ArtifactObservationError) as caught:
            write_generated_docs(self.project, ['docs/overview.md'], ai_decision=DECISION)
        self.assertEqual(caught.exception.code, 'AI_DECIDES_OFF')
        turn_ai_decides(self.project, 'on')
        [item] = write_generated_docs(self.project, ['docs/overview.md'])['results']
        self.assertEqual(item['error']['code'], 'GENERATED_DOC_EDITED')
        self.assertIn('--ai', item['error']['nextArgv'][0])
        [item] = write_generated_docs(self.project, ['docs/overview.md'], reason='a person reason')['results']
        self.assertEqual(item['error']['code'], 'GENERATED_DOC_EDITED', 'a reason is no AI decision')
        [item] = write_generated_docs(self.project, ['docs/overview.md'], ai_decision=DECISION)['results']
        self.assertEqual(item['action'], 'written')
        record = observation_records(self.project, aid)[-1]
        self.assertEqual(record['designChange'], {'aiDecision': DECISION})
        [entry] = [entry for entry in decision_feed(self.project)['items'] if entry['kind'] == 'observation']
        self.assertEqual(entry['decidedBy'], 'ai:loop')

    def test_a_file_that_changes_after_it_was_judged_is_refused(self):
        aid = self.mark()
        judge = generated_docs.doc_state

        def racing(*args, **kwargs):
            found = judge(*args, **kwargs)
            self.doc.write_bytes(b'written while judged\n')
            return found
        with patch.object(generated_docs, 'doc_state', racing):
            [item] = write_generated_docs(self.project, ['docs/overview.md'])['results']
        self.assertEqual(item['error']['code'], 'GENERATED_DOC_CHANGED')
        self.assertEqual(self.doc.read_bytes(), b'written while judged\n')
        self.assertEqual(observation_records(self.project, aid), [])

    def test_a_file_that_changes_after_it_was_written_is_not_recorded(self):
        aid = self.mark()
        write_generated_docs(self.project, ['docs/overview.md'])
        self.edit_node()
        replace = generated_docs._replace_file

        def racing(app_root, relative, data):
            replace(app_root, relative, data)
            self.doc.write_bytes(data + b'\nAn editor wrote this before the record.\n')
        with patch.object(generated_docs, '_replace_file', racing):
            [item] = write_generated_docs(self.project, ['docs/overview.md'])['results']
        self.assertEqual(item['error']['code'], 'GENERATED_DOC_CHANGED')
        self.assertEqual(len(observation_records(self.project, aid)), 1, 'the hand edit is no baseline')
        self.assertEqual(self.state(aid), 'edited')

    def test_an_unrecorded_file_that_changes_before_its_record_is_not_recorded(self):
        aid = self.mark()
        self.doc.write_bytes(self.rendering(aid))
        judge = generated_docs.doc_state

        def racing(*args, **kwargs):
            found = judge(*args, **kwargs)
            self.doc.write_bytes(found['rendered'] + b'\nhand decision\n')
            return found
        with patch.object(generated_docs, 'doc_state', racing):
            [item] = write_generated_docs(self.project, ['docs/overview.md'])['results']
        self.assertEqual((item['stateBefore'], item['error']['code']), ('unrecorded', 'GENERATED_DOC_CHANGED'))
        self.assertEqual(observation_records(self.project, aid), [])

    def test_the_file_keeps_its_permission_bits_and_a_new_one_gets_the_umask(self):
        self.mark()
        os.chmod(self.doc, 0o640)
        existing_mode = stat.S_IMODE(os.stat(self.doc).st_mode)
        if os.name != 'nt':
            self.assertEqual(existing_mode, 0o640)
        write_generated_docs(self.project, ['docs/overview.md'])
        self.assertEqual(stat.S_IMODE(os.stat(self.doc).st_mode), existing_mode)
        self.mark('docs/new/overview.md', temp='new')
        mask = os.umask(0o022)
        os.umask(mask)
        control = self.app / 'docs/mode-control'
        control.write_bytes(b'normal file creation')
        new_mode = stat.S_IMODE(os.stat(control).st_mode)
        if os.name != 'nt':
            self.assertEqual(new_mode, 0o666 & ~mask)
        write_generated_docs(self.project, ['docs/new/overview.md'])
        self.assertEqual(stat.S_IMODE(os.stat(self.app / 'docs/new/overview.md').st_mode), new_mode)

    def test_a_platform_without_fchmod_writes_and_records_the_document(self):
        aid = self.mark()
        expected_mode = stat.S_IMODE(self.doc.stat().st_mode)
        with patch.object(generated_docs.os, 'fchmod', None, create=True), \
                patch.object(generated_docs.os, 'chmod', wraps=os.chmod) as chmod:
            [item] = write_generated_docs(self.project, ['docs/overview.md'])['results']
        self.assertEqual(item['action'], 'written')
        self.assertEqual(self.state(aid), 'current')
        self.assertEqual(len(observation_records(self.project, aid)), 1)
        chmod.assert_called_once()
        temporary, mode = chmod.call_args.args
        self.assertEqual((Path(temporary).parent, mode), (self.doc.parent.resolve(), expected_mode))
        self.assertFalse(Path(temporary).exists())

    def test_a_permission_failure_closes_the_temporary_file_and_preserves_the_document(self):
        before = self.doc.read_bytes()
        mkstemp = generated_docs.tempfile.mkstemp

        def refuse(*args):
            raise PermissionError('mode refused')

        for fallback in (False, True):
            with self.subTest(path_chmod=fallback):
                opened = []

                def capture(*args, **kwargs):
                    result = mkstemp(*args, **kwargs)
                    opened.append(result)
                    return result

                with patch.object(generated_docs.tempfile, 'mkstemp', capture), \
                        patch.object(generated_docs.os, 'fchmod', None if fallback else refuse, create=True), \
                        patch.object(generated_docs.os, 'chmod', side_effect=PermissionError('mode refused')):
                    with self.assertRaisesRegex(PermissionError, 'mode refused'):
                        generated_docs._replace_file(self.app, 'docs/overview.md', b'replacement')
                [(fd, temporary)] = opened
                with self.assertRaises(OSError):
                    os.fstat(fd)
                self.assertFalse(Path(temporary).exists())
                self.assertEqual(self.doc.read_bytes(), before)

    def test_refusals_of_the_whole_call(self):
        self.mark()
        for paths, code in ((['docs/none.md'], 'GENERATED_DOC_INVALID'), (['../x.md'], 'INVALID_FILE_PATH'),
                            ([], 'INVALID_INPUT')):
            with self.subTest(paths=paths), self.assertRaises(GeneratedDocError) as caught:
                write_generated_docs(self.project, paths)
            self.assertEqual(caught.exception.code, code)
        (self.project / 'model/nodes/n_broken.json').write_bytes(b'{')
        with self.assertRaises(GeneratedDocError) as caught:
            write_generated_docs(self.project, ['docs/overview.md'])
        self.assertEqual(caught.exception.code, 'INVALID_MODEL')
        self.assertEqual(self.doc.read_bytes(), b'# Overview (hand-written)\n')

    def test_every_document_skips_current_ones_and_refuses_an_orphan(self):
        self.mark()
        write_generated_docs(self.project, ['docs/overview.md'])
        other = self.mark('docs/other.md', marker('v_other'), 'other')
        view = ModelQuery(self.project).views['v_other']
        self.commit({'opId': 'op_drop', 'action': 'delete_view', 'basis': 'user_explicit', 'reason': 'Drop it',
                     'viewId': 'v_other', 'expectedRevision': view['revision']})
        third = self.mark('docs/third.md', temp='third')
        result = write_generated_docs(self.project, every=True)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual([(item['path'], item['action']) for item in result['results']],
                         [('docs/other.md', 'refused'), ('docs/third.md', 'written')])
        self.assertEqual(result['results'][0]['error']['code'], 'GENERATED_DOC_INVALID')
        self.assertEqual(self.state(third), 'current')
        self.assertEqual(self.state(other), 'orphan')


class ObservationPathTests(GeneratedDocCase):
    def test_only_render_records_a_generated_document(self):
        aid = self.mark()
        with self.assertRaises(ArtifactObservationError) as caught:
            record_artifact_observation(self.project, aid, outside=None)
        self.assertEqual(caught.exception.code, 'GENERATED_DOC')
        self.assertEqual(caught.exception.as_dict()['nextArgv'], [['inspan', 'render', '--doc', 'docs/overview.md']])
        batch = record_artifact_observations(self.project, [aid], outside=None, paths=['docs/**'])
        self.assertEqual(batch['results'], [])
        self.assertEqual([item['state'] for item in batch['skipped']], ['generated_doc'])
        self.assertEqual(observation_records(self.project, aid), [])

    def test_apply_observe_leaves_the_marked_file_out(self):
        change, meta = self.commit(self.create_doc(description=marker()))
        aid = meta['temporaryIds']['tmp:doc']
        self.assertEqual(change_set_targets(ModelQuery(self.project), change)[1], [])
        self.assertEqual(observe_change_set(self.project, change['id'], outside=None)['items'], [])
        self.assertEqual(self.state(aid), 'unwritten', 'the hand-written original is no baseline')
        # A file registered without a marker is still observed.
        plain, meta = self.commit(self.create_doc('docs/plain.md', temp='plain'))
        self.assertEqual([a['id'] for a in change_set_targets(ModelQuery(self.project), plain)[1]],
                         [meta['temporaryIds']['tmp:plain']])


class ApprovalTests(GeneratedDocCase):
    def prepared(self, *operations):
        self.commits += 1
        change, _ = compile_proposal(self.proposal_with(list(operations), f'p{self.commits}'), self.project)
        return prepare_apply(self.project, change)

    def why(self, prepared):
        [rule] = [rule for rule in prepared['approvalRequirement']['requiredBy'] if rule.get('reason') == 'artifact_change']
        return rule['message']

    def test_marking_is_reviewed_and_naming_the_file_while_plain_registration_stays_additive(self):
        prepared = self.prepared(self.create_doc(description=marker()))
        self.assertTrue(prepared['approvalRequirement']['required'])
        self.assertIn('artifact_change', prepared['approvalRequirement']['balancedReviewReasons'])
        self.assertIn('marks docs/overview.md as generated from View v_overview', self.why(prepared))
        plain = self.prepared(self.create_doc(description='A hand-written overview'))
        self.assertFalse(plain['approvalRequirement']['required'], plain['approvalRequirement'])

    def test_removing_or_changing_the_marker_is_reviewed(self):
        aid = self.mark()
        artifact = ModelQuery(self.project).get_artifact(aid)
        update = {'opId': 'op_unmark', 'action': 'update_artifact', 'basis': 'user_explicit', 'reason': 'Hand-write it',
                  'artifactId': aid, 'expectedRevision': artifact['revision'],
                  'changes': [{'op': 'remove', 'path': '/description'}]}
        self.assertIn('no longer generated from View v_overview', self.why(self.prepared(update)))
        update['changes'] = [{'op': 'replace', 'path': '/description', 'value': marker('v_other')}]
        self.assertIn('generated from View v_other', self.why(self.prepared(update)))

    def test_the_ai_decider_may_decide_the_marking(self):
        turn_ai_decides(self.project, 'on')
        requirement = self.prepared(self.create_doc(description=marker()))['approvalRequirement']
        self.assertTrue(requirement['required'])
        self.assertTrue(requirement['aiDecision']['decidable'], requirement['aiDecision'])
        self.assertIn('balanced_review:artifact_change', requirement['aiDecision']['rules'])


class CompileTests(GeneratedDocCase):
    def test_a_marked_artifact_that_cannot_be_a_generated_document_does_not_compile(self):
        cases = ((self.create_doc(description=marker('v_absent')), 'v_absent'),
                 (self.create_doc(description=marker() + ' lang=fr'), 'exactly'),
                 (self.create_doc('docs/overview.txt', marker()), '.md'),
                 (self.create_doc(description=marker(), bindings=[{
                     'nodeId': 'n_product', 'relation': 'implements', 'status': 'suggested', 'reason': 'x'}]),
                  'binds nothing'))
        for operation, said in cases:
            with self.subTest(said=said), self.assertRaises(CompileError) as caught:
                compile_proposal(self.proposal_with([operation], 'bad'), self.project)
            self.assertEqual(caught.exception.code, 'GENERATED_DOC_INVALID')
            self.assertIn(said, str(caught.exception))
            self.assertIn('op_doc', str(caught.exception))

    def test_a_view_created_in_the_same_proposal_counts(self):
        view = self.operation('create_view', tempId='tmp:view', view={
            'title': 'New perspective', 'sections': [{'title': 'Design', 'nodeIds': ['n_product']}]})
        change, _ = compile_proposal(self.proposal_with([view], 'probe'), self.project)
        view_id = change['operations'][0]['targetId']
        compile_proposal(self.proposal_with([view, self.create_doc(description=marker(view_id))], 'probe'),
                         self.project)


class RenderCLITests(GeneratedDocCase):
    def run_cli(self, *args, code=0):
        result = subprocess.run([*CLI, *map(str, args)], cwd=self.app, text=True, encoding='utf-8',
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return result

    def error(self, *args, code=2):
        return json.loads(self.run_cli(*args, code=code).stderr)['error']

    def test_render_doc_writes_refuses_an_edit_and_takes_a_reason(self):
        aid = self.mark()
        result = json.loads(self.run_cli('render', '--doc', 'docs/overview.md').stdout)
        self.assertEqual((result['status'], result['results'][0]['action']), ('written', 'written'))
        self.doc.write_bytes(b'edited\n')
        refused = self.run_cli('render', '--doc', './docs/overview.md', code=1)
        self.assertEqual(json.loads(refused.stdout)['results'][0]['error']['code'], 'GENERATED_DOC_EDITED')
        result = json.loads(self.run_cli('render', '--doc', 'docs/overview.md', '--reason', 'restated the model').stdout)
        self.assertEqual(result['results'][0]['acknowledged'], {'reason': 'restated the model'})
        self.assertEqual(self.state(aid), 'current')
        self.assertEqual(json.loads(self.run_cli('render', '--docs').stdout)['results'], [])

    def test_render_doc_input_errors(self):
        self.mark()
        for args in (('render', 'v_overview', '--doc', 'docs/overview.md'), ('render', '--docs', '--compact'),
                     ('render', '--docs', '--format', 'html'), ('render',), ('render', 'v_overview', '--reason', 'x')):
            with self.subTest(args=args):
                self.assertEqual(self.error(*args)['code'], 'INVALID_INPUT')
        self.assertEqual(self.error('render', '--doc', 'docs/none.md')['code'], 'GENERATED_DOC_INVALID')
        config = decode_json((self.project / 'config.json').read_bytes())
        config['approval']['deferReview'] = {'maxOpen': 5}
        (self.project / 'config.json').write_bytes(encode_json(config))
        self.assertEqual(self.error('render', '--doc', 'docs/overview.md', '--reason', 'x')['code'],
                         'LOOP_REASON_REFUSED')
        self.assertEqual(self.doc.read_bytes(), b'# Overview (hand-written)\n')

    def test_under_the_ai_decider_a_reason_needs_ai_and_evidence(self):
        self.mark()
        turn_ai_decides(self.project, 'on')
        error = self.error('render', '--doc', 'docs/overview.md', '--reason', 'x')
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertEqual(error['nextArgv'][0][:4], ['inspan', 'render', '--doc', 'docs/overview.md'])
        self.assertIn('--ai', error['nextArgv'][0])
