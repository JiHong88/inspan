"""Installed CLI evidence → host-authored Proposal → unchanged approval flow."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from test_cli import TemporaryProject
from test_intake import question
from inspan.core.model_store import read_snapshot


class IntakeCLITests(TemporaryProject):
    def test_file_interview_choices_and_modeling_handoff(self):
        source = self.directory / '기획.md'
        source.write_text('완료 항목을 정리하는 개인 웹앱', encoding='utf-8')
        bundle, brief, asked, answered, handoff = [self.directory / (n + '.json') for n in
                                                  ('bundle', 'brief', 'asked', 'answered', 'handoff')]
        self.execute('ingest', source, '--out', bundle)
        self.execute('interview', 'start', '--input', bundle, '--out', brief)
        q = self.save('question.json', question())
        response = json.loads(self.execute('interview', 'ask', brief, '--question', q, '--out', asked).stdout)
        qid = response['questions'][0]['id']
        self.execute('interview', 'answer', asked, qid, '--choice', 'archive', '--text', '완료 상태 유지',
                     '--actor', 'test-only-user', '--out', answered)
        report = json.loads(self.execute('interview', 'handoff', answered, '--out', handoff).stdout)
        self.assertTrue(report['readyForModeling'])
        self.assertEqual(report['questions'][0]['answers'][-1]['selectedMeanings'][0]['id'], 'archive')
        self.assertFalse(self.store.exists())
        # A host agent authors this fixture; intake never interprets or applies it.
        proposal = self.save('proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_interview',
            'status': 'ready', 'summary': 'Synthetic archive rule and feature', 'questions': [],
            'sourceRefs': [str(handoff)],
            'operations': [
                {'opId': 'op_rule', 'action': 'create_node', 'tempId': 'tmp:rule', 'basis': 'user_explicit',
                 'reason': 'Explicit test answer', 'node': {'layer': 'L1', 'type': 'domain_rule',
                 'title': '완료 보관 규칙', 'content': {'description': '완료한 항목만 보관·복원한다.',
                 'states': ['completed', 'archived'], 'transitions': [
                     {'from': 'completed', 'to': 'archived', 'condition': '완료 항목 보관 요청'},
                     {'from': 'archived', 'to': 'completed', 'condition': '보관 항목 복원 요청'}],
                 'rules': ['미완료 항목은 보관하지 않는다.']}}},
                {'opId': 'op_feature', 'action': 'create_node', 'tempId': 'tmp:feature', 'basis': 'user_explicit',
                 'reason': 'Explicit test answer', 'node': {'layer': 'L6', 'type': 'feature_spec',
                 'title': '보관 기능', 'content': {'description': '보관·복원할 때 완료 상태 유지',
                 'acceptanceCriteria': ['보관했다 복원한 항목은 완료 상태다.']}}},
                {'opId': 'op_edge', 'action': 'link_nodes', 'from': 'tmp:feature', 'to': 'tmp:rule',
                 'type': 'depends_on', 'basis': 'user_explicit', 'reason': 'Feature consumes eligibility rule'}]})
        self.execute('init')
        before = read_snapshot(self.store)
        plan, prepared = self.directory / 'plan.json', self.directory / 'prepared.json'
        self.execute('compile', proposal, '--out', plan)
        request = json.loads(self.execute('prepare', plan, '--out', prepared).stdout)
        self.assertTrue(request['approvalRequirement']['required'])
        self.execute('apply', prepared, code=2)
        self.assertEqual(read_snapshot(self.store), before)
        approval = self.save('approval.json', {'status': 'approved', 'requestHash': request['requestHash'],
                                             'approvedBy': 'test-only-human', 'approvedAt': '2026-10-23T10:00:00Z'})
        self.execute('apply', prepared, '--approval', approval)
        self.execute('validate')
        nodes = json.loads(self.execute('list').stdout)
        rule = next(n for n in nodes if n['layer'] == 'L1')
        feature = next(n for n in nodes if n['layer'] == 'L6')
        edges = json.loads(self.execute('edges', '--details').stdout)
        self.assertTrue(any(e['from'] == feature['id'] and e['to'] == rule['id'] for e in edges))
        self.assertEqual(source.read_text(encoding='utf-8'), '완료 항목을 정리하는 개인 웹앱')

    def test_pdf_reading_reports_and_stale_evidence(self):
        path = self.directory / 'spec.pdf'
        path.write_bytes(b'%PDF test fixture')
        bundle = self.save('bundle.json', json.loads(self.execute('ingest', path).stdout))
        brief = self.save('brief.json', json.loads(self.execute('interview', 'start', '--input', bundle).stdout))
        data = json.loads(brief.read_text())
        sid = data['sources'][0]['id']
        read = self.directory / 'read.json'
        self.execute('interview', 'read', brief, sid, '--coverage', 'full', '--anchor', 'page 1',
                     '--actor', 'test-reader', '--out', read)
        self.assertTrue(json.loads(self.execute('interview', 'handoff', read).stdout)['readyForModeling'])
        path.write_bytes(b'%PDF changed')
        self.assertFalse(json.loads(self.execute('interview', 'handoff', read).stdout)['readyForModeling'])
        self.execute('interview', 'read', read, sid, '--coverage', 'full', '--anchor', 'page 1', '--actor', 'test-reader', code=2)

    def test_output_and_input_failures_preserve_project_and_sources(self):
        self.execute('init')
        before = read_snapshot(self.store)
        original = self.source.read_bytes()
        self.execute('interview', 'start', code=2)
        self.execute('--project', self.store, 'interview', 'start', '--prompt', 'test', code=2)
        for target in (self.source, self.store / 'brief.json'):
            self.execute('interview', 'start', '--prompt', 'test', '--out', target, code=2)
        self.execute('ingest', self.directory, code=2)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(read_snapshot(self.store), before)

    def test_defer_and_invalid_choice_cannot_answer_implicitly(self):
        brief = self.save('brief.json', json.loads(self.execute('interview', 'start', '--prompt', '할 일').stdout))
        q = self.save('question.json', question())
        data = json.loads(self.execute('interview', 'ask', brief, '--question', q).stdout)
        asked = self.save('asked.json', data)
        qid = data['questions'][0]['id']
        self.execute('interview', 'answer', asked, qid, '--actor', 'test-user', code=2)
        self.execute('interview', 'answer', asked, qid, '--choice', '1', '--actor', 'test-user', code=2)
        deferred = self.save('deferred.json', json.loads(self.execute('interview', 'answer', asked, qid,
                                                   '--defer', '--actor', 'test-user').stdout))
        self.assertEqual(json.loads(self.execute('interview', 'handoff', deferred).stdout)['blockingQuestionIds'], [qid])

    def test_projectless_output_cannot_enter_case_aliased_managed_directories(self):
        self.execute('init')
        before = read_snapshot(self.store)
        for name in ('.INSPAN', '.GIT'):
            parent = self.directory / name / 'model/nodes'
            parent.mkdir(parents=True, exist_ok=True)
            target = parent / 'working.json'
            self.execute('interview', 'start', '--prompt', 'example', '--out', target, code=2)
            self.execute('ingest', self.source, '--out', target, code=2)
            self.assertFalse(target.exists())
        self.assertEqual(read_snapshot(self.store), before)
