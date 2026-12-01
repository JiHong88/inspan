"""bulk link copies Proposal questions into the batch; bulk map ties files, sections, Nodes and questions together."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import unittest

import test_bulk_where_decide as where_case
import test_operation_source_refs as refs_case
from inspan.core.bulk_input import BulkInputError
from inspan.intake.ledger import link_batch, source_map, source_map_markdown
from inspan.core.model_store import encode_json

DESIGN = where_case.DESIGN


class LinkQuestionsTests(unittest.TestCase):
    setUp = where_case.BulkWhereDecideTests.setUp
    save = where_case.BulkWhereDecideTests.save
    json_of = where_case.BulkWhereDecideTests.json_of
    error_of = where_case.BulkWhereDecideTests.error_of

    def batched(self):
        p = self.paths
        self.json_of('bulk', 'batch', p['l1'], '--index', p['index'], '--group', self.access['id'], '--id', 'b_access',
                     '--brief-out', p['brief'], '--out', p['l2'])
        return json.loads(p['l2'].read_text(encoding='utf-8'))

    def proposal(self, proposal_id='prop_quest', **extra):
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': proposal_id, 'status': 'ready',
                'summary': 'Q', 'operations': [], **extra}

    def test_link_with_the_proposal_file_copies_questions_and_assumptions(self):
        ledger = self.batched()
        questions = [{'id': 'q_scope', 'text': f"{self.admin['id']} 범위가 둘로 읽힙니다", 'blocking': False, 'relatedOpIds': ['op_goal_a']},
                     {'id': 'q_stop', 'text': '중단', 'blocking': True}]
        self.save('proposal', self.proposal(questions=questions, assumptions=['content schema 없음']))
        self.json_of('bulk', 'link', self.paths['l2'], 'b_access', '--proposal-file', self.paths['proposal'], '--out', self.paths['l3'])
        linked = json.loads(self.paths['l3'].read_bytes())  # with --out stdout is a summary
        batch = linked['batches'][0]
        self.assertEqual(batch['proposalId'], 'prop_quest')
        self.assertEqual(batch['questions'], questions)
        self.assertEqual(batch['assumptions'], ['content schema 없음'])
        status = self.json_of('bulk', 'status', self.paths['l3'], '--index', self.paths['index'], '--summary')
        self.assertEqual({k: status['batches'][0][k] for k in ('questions', 'blockingQuestions', 'assumptions')},
                         {'questions': 2, 'blockingQuestions': 1, 'assumptions': 1})
        # Linking the same Proposal again by ID keeps the copies; another Proposal by ID drops them.
        same = link_batch(linked, 'b_access', 'prop_quest')
        self.assertEqual(same['batches'][0]['questions'], questions)
        other = link_batch(linked, 'b_access', 'prop_other')
        self.assertNotIn('questions', other['batches'][0])
        self.assertNotIn('assumptions', other['batches'][0])
        # A Proposal without questions leaves empty lists; linking by ID never needs the file.
        plain = link_batch(ledger, 'b_access', 'prop_plain', proposal=self.proposal('prop_plain'))
        self.assertEqual((plain['batches'][0]['questions'], plain['batches'][0]['assumptions']), ([], []))

    def test_malformed_proposal_documents_are_refused(self):
        ledger = self.batched()
        with self.assertRaises(BulkInputError) as caught:
            link_batch(ledger, 'b_access', 'prop_quest', proposal=self.proposal('prop_other'))
        self.assertEqual(caught.exception.code, 'INVALID_PROPOSAL_ID')
        for bad in ({'questions': None}, {'questions': 'text only'}, {'questions': ['text only']},
                    {'questions': [{'id': 'bad id', 'text': 'x', 'blocking': False}]},
                    {'assumptions': 'one string'}, {'questions': [{'id': 'q_x', 'text': '', 'blocking': True}]}):
            with self.subTest(bad=bad), self.assertRaises(BulkInputError) as caught:
                link_batch(ledger, 'b_access', 'prop_quest', proposal=self.proposal(**bad))
            self.assertEqual(caught.exception.code, 'INVALID_PROPOSAL')
        self.save('proposal', self.proposal(questions=['text only']))
        error = self.error_of('bulk', 'link', self.paths['l2'], 'b_access', '--proposal-file', self.paths['proposal'])
        self.assertEqual(error['code'], 'INVALID_PROPOSAL')


class SourceMapTests(unittest.TestCase):
    setUp = where_case.BulkWhereDecideTests.setUp
    save = where_case.BulkWhereDecideTests.save
    json_of = where_case.BulkWhereDecideTests.json_of
    error_of = where_case.BulkWhereDecideTests.error_of
    reflect_access_batch = where_case.BulkWhereDecideTests.reflect_access_batch
    reflect_with_refs = refs_case.WhereSourceRefTests.reflect_with_refs

    def map_of(self, *extra):
        return self.json_of('bulk', 'map', self.paths['l3'], '--index', self.paths['index'], *extra)

    def test_exact_and_approx_nodes_per_file_section_and_node(self):
        nodes = self.reflect_with_refs()  # goal_a cites admin; goal_b cites access and 'admin'+'x' (not a citation)
        a, b = nodes['기록 정리'], nodes['관리자 권한 삭제']
        found = self.map_of()
        self.assertEqual(found['kind'], 'source_map')
        self.assertEqual(found['counts'], {'files': 3, 'sections': 7, 'nodes': {'exact': 2, 'approx': 0, 'total': 2},
                                           'questions': {'total': 0, 'blocking': 0}, 'missingNodeIds': []})
        design = next(f for f in found['files'] if f['path'] == DESIGN)
        self.assertEqual((design['classification'], design['sections'], design['batchIds']), ('design', 3, ['b_access']))
        self.assertEqual(design['states'], {'pending': 1, 'batched': 0, 'reflected': 2, 'reference': 0, 'excluded': 0, 'deferred': 0})
        self.assertEqual((design['exactNodeIds'], design['approxNodeIds']), (sorted([a, b]), []))
        by_id = {s['id']: s for s in found['sections']}
        self.assertEqual(by_id[self.access['id']]['exactNodeIds'], [b])
        self.assertEqual(by_id[self.admin['id']]['exactNodeIds'], [a])
        self.assertEqual((by_id[self.archive['id']]['state'], by_id[self.archive['id']]['exactNodeIds']), ('pending', []))
        self.assertEqual(found['nodes'][a]['exact'], [{'sectionId': self.admin['id'], 'changeSetIds': [by_id[self.admin['id']]['changeSetId']]}])
        self.assertEqual((found['nodes'][a]['approx'], found['nodes'][a]['batchIds']), (None, ['b_access']))
        self.assertEqual(found['nodes'][a]['fileIds'], [design['fileId']])
        self.assertEqual(found['batches'][0]['createdNodeIds'], sorted([a, b]))
        for file in found['files']:
            if file['path'] != DESIGN:
                self.assertEqual((file['exactNodeIds'], file['approxNodeIds'], file['batchIds']), ([], [], []))

    def test_uncited_nodes_are_approx_with_a_heading_hint_and_narrow_by_file(self):
        nodes = self.reflect_access_batch()  # no operation sourceRefs at all
        a, b = nodes['기록 정리'], nodes['관리자 권한 삭제']
        found = self.map_of()
        self.assertEqual(found['counts']['nodes'], {'exact': 0, 'approx': 2, 'total': 2})
        design = next(f for f in found['files'] if f['path'] == DESIGN)
        self.assertEqual((design['exactNodeIds'], design['approxNodeIds']), ([], sorted([a, b])))
        self.assertEqual(found['nodes'][b]['approx']['bestSectionId'], self.admin['id'])  # '관리자 권한' words shared
        self.assertGreater(found['nodes'][b]['approx']['score'], 0)
        self.assertEqual((found['nodes'][a]['approx']['bestSectionId'], found['nodes'][a]['approx']['score']), (None, 0))
        self.assertEqual(found['nodes'][a]['approx']['batchId'], 'b_access')
        for section in found['sections']:
            self.assertEqual(section['exactNodeIds'], [])
        # --file keeps one file's sections and the Nodes tied to it; a reference file has none.
        one = self.map_of('--file', '04_설계_구성안.md')
        self.assertEqual((one['file'], one['counts']['files'], one['counts']['sections']), ('04_설계_구성안.md', 1, 3))
        self.assertEqual(sorted(one['nodes']), sorted([a, b]))
        ref = self.map_of('--file', 'ref/notes.md')
        self.assertEqual((ref['counts']['sections'], ref['nodes'], ref['questions']), (2, {}, []))
        self.assertEqual(self.error_of('bulk', 'map', self.paths['l3'], '--index', self.paths['index'], '--file', 'notes.md')['code'], 'AMBIGUOUS_PATH')
        self.assertEqual(self.error_of('bulk', 'map', self.paths['l3'], '--index', self.paths['index'], '--file', 'nope.md')['code'], 'UNKNOWN_FILE')

    def test_questions_resolve_to_nodes_sections_and_files(self):
        p = self.paths
        self.json_of('bulk', 'batch', p['l1'], '--index', p['index'], '--group', self.access['id'], '--id', 'b_access',
                     '--brief-out', p['brief'], '--out', p['l2'])
        # Non-blocking only: a ready Proposal with a blocking question does not compile.
        questions = [{'id': 'q_scope', 'text': f"{self.admin['id']}의 범위?", 'blocking': False, 'relatedOpIds': ['op_goal_a']},
                     {'id': 'q_free', 'text': '구역 언급 없음', 'blocking': False}]
        self.save('proposal', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_map_q', 'status': 'ready',
            'summary': 'Access', 'questions': questions, 'assumptions': ['가정 하나'], 'operations': [
                {'opId': 'op_goal_a', 'action': 'create_node', 'tempId': 'tmp:goal_a', 'basis': 'source_explicit', 'reason': 'batch',
                 'node': {'layer': 'L0', 'type': 'goal', 'title': '기록 정리', 'content': {'description': 'x'}}}]})
        self.json_of('bulk', 'link', p['l2'], 'b_access', '--proposal-file', p['proposal'], '--out', p['l3'])
        before = self.map_of()
        self.assertEqual(before['batches'][0]['state'], 'not_applied')
        self.assertEqual([q['relatedNodeIds'] for q in before['questions']], [[], []])  # nothing applied yet
        plan, prepared, approval = self.root / 'plan.json', self.root / 'prepared.json', self.root / 'approval.json'
        self.json_of('--project', self.app, 'compile', p['proposal'], '--out', plan)
        request = self.json_of('--project', self.app, 'prepare', plan, '--out', prepared)
        approval.write_bytes(encode_json({'status': 'approved', 'requestHash': request['requestHash'],
                                          'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:00:00Z'}))
        self.json_of('--project', self.app, 'apply', prepared, '--approval', approval)
        node_id = self.json_of('--project', self.app, 'list')[0]['id']
        found = self.map_of()
        design = next(f for f in found['files'] if f['path'] == DESIGN)
        self.assertEqual(found['counts']['questions'], {'total': 2, 'blocking': 0})
        self.assertEqual((design['questions'], design['blockingQuestions']), (2, 0))
        scope, free = found['questions']
        self.assertEqual({k: scope[k] for k in ('id', 'batchId', 'proposalId', 'blocking', 'relatedNodeIds', 'sectionIds', 'fileIds', 'batchState')},
                         {'id': 'q_scope', 'batchId': 'b_access', 'proposalId': 'prop_map_q', 'blocking': False,
                          'relatedNodeIds': [node_id], 'sectionIds': [self.admin['id']], 'fileIds': [design['fileId']], 'batchState': 'reflected'})
        self.assertEqual((free['sectionIds'], free['fileIds'], free['relatedNodeIds']), ([], [design['fileId']], []))
        self.assertEqual(found['batches'][0]['assumptions'], ['가정 하나'])
        text = source_map_markdown(found)
        self.assertIn(f'## {DESIGN}', text)
        self.assertIn('## Open questions', text)
        self.assertIn('**q_free (b_access)**', text)
        self.assertIn('기록 정리', text)
        self.assertEqual(self.json_of('bulk', 'map', p['l3'], '--index', p['index'], '--format', 'json')['questions'], found['questions'])
        code, out, err = where_case.run('bulk', 'map', p['l3'], '--index', p['index'], '--format', 'markdown')
        strip = lambda doc: [line for line in doc.splitlines() if 'generated' not in line]  # noqa: E731 — the timestamp differs
        self.assertEqual((code, strip(out)), (0, strip(text)))
        code, page, err = where_case.run('bulk', 'map', p['l3'], '--index', p['index'], '--format', 'html', '--lang', 'ko')
        self.assertEqual(code, 0, err)
        self.assertIn('<h1>문서 → 모델 대응표</h1>', page)
        self.assertIn('열린 질문', page)
        self.assertIn('기록 정리', page)
        from inspan.intake.source_report import NOTES
        self.assertEqual(set(found['notes']), set(NOTES['ko']), 'every note of the map has its Korean sentence')
        self.assertNotIn('exact: an operation', page)
        # With --out the document goes to the file once; stdout is JSON metadata, as for render/report --out.
        target = self.paths['l3'].with_name('map.md')
        code, out, err = where_case.run('bulk', 'map', p['l3'], '--index', p['index'], '--format', 'markdown', '--out', target)
        self.assertEqual(code, 0, err)
        meta = json.loads(out)
        self.assertEqual(strip(target.read_text(encoding='utf-8')), strip(text))
        self.assertEqual((meta['kind'], meta['format'], meta['contentOmitted']), ('source_map', 'markdown', True))
        self.assertEqual((meta['contentBytes'], meta['outputPath']), (len(target.read_bytes()), str(target)))
        self.assertIn('questions', meta['omittedKeys'])
        code, out, err = where_case.run('bulk', 'map', p['l3'], '--index', p['index'], '--format', 'markdown', '--out', target)
        self.assertEqual((code, out, json.loads(err)['error']['code']), (2, '', 'OUTPUT_WRITE_FAILED'))

    def test_source_map_api_matches_the_cli(self):
        self.reflect_access_batch()
        ledger = json.loads(self.paths['l3'].read_text(encoding='utf-8'))
        index = json.loads(self.paths['index'].read_text(encoding='utf-8'))
        direct = source_map(ledger, index, project=self.app)
        self.assertEqual(direct, self.map_of('--project', self.app))


if __name__ == '__main__':
    unittest.main()
