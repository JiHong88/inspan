"""Evidence stays outside Core; unanswered choices and missing sources stay gaps."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from copy import deepcopy
import tempfile
from pathlib import Path
import sys
import unittest


from fs_support import symlink_or_skip
from inspan.core.file_fingerprint import FingerprintError
from inspan.intake.intake import (IntakeError, ingest_sources, start_interview, add_question,
                    answer_question, record_source_reading, interview_handoff)
from inspan.core.model_store import document_hash


def question(prompt='완료 항목 정리 방식은?', **fields):
    return {'prompt': prompt, 'why': '기록 보존과 복원 범위를 결정합니다.', 'mode': 'single',
            'options': [{'id': 'filter', 'label': '완료 필터', 'consequence': '상태를 유지하고 모아 봅니다.'},
                        {'id': 'archive', 'label': '보관함', 'consequence': '숨기고 조회·복원합니다.'}],
            'blocking': True, **fields}


class IntakeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def source(self, content='완료한 항목만 보관한다.', name='요구사항.md'):
        path = self.root / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def test_file_only_mixed_and_prompt_only_preserve_originals(self):
        path = self.source()
        before = path.read_bytes()
        bundle = ingest_sources([path])
        for brief in (start_interview(bundle=bundle), start_interview(prompt='웹앱', bundle=bundle),
                      start_interview(prompt='웹앱')):
            report = interview_handoff(brief)
            self.assertTrue(report['readyForModeling'])
            self.assertNotIn('operations', report)
            self.assertNotIn('approval', report)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_text_budget_is_total_and_does_not_silently_drop_files(self):
        first, second = self.source('가나다라마바사'), self.source('두 번째', 'second.txt')
        bundle = ingest_sources([first, second], max_chars=4)
        self.assertEqual([s['text'] for s in bundle['sources']], ['가나다라', ''])
        self.assertTrue(all(not s['embeddedComplete'] for s in bundle['sources']))
        handoff = interview_handoff(start_interview(bundle=bundle))
        self.assertEqual(len(handoff['sourceGapIds']), 2)
        self.assertFalse(handoff['readyForModeling'])

    def test_bom_empty_text_and_binary_reader_boundary(self):
        paths = [self.source(b'\xef\xbb\xbfhello'), self.source('', 'empty.txt'),
                 self.source(b'%PDF-1.7 pretend fixture', 'spec.pdf'), self.source(b'\xff', 'old.txt')]
        bundle = ingest_sources(paths)
        self.assertEqual([s['kind'] for s in bundle['sources']], ['text', 'text', 'external_reader', 'external_reader'])
        self.assertEqual(bundle['sources'][0]['text'], 'hello')
        report = interview_handoff(start_interview(bundle=bundle))
        self.assertEqual([s['currentState'] for s in report['sources']], ['current'] * 4)
        self.assertEqual(len(report['sourceGapIds']), 2)

    def test_reader_report_is_attributed_and_cannot_clear_changed_source(self):
        path = self.source(b'%PDF fixture', 'source.pdf')
        brief = start_interview(bundle=ingest_sources([path]))
        sid = brief['sources'][0]['id']
        partial = record_source_reading(brief, sid, coverage='partial', anchors=['page 1'], actor='test-reader', limitations='page 2 unread')
        self.assertFalse(interview_handoff(partial)['readyForModeling'])
        full = record_source_reading(partial, sid, coverage='full', anchors=['pages 1–2'], actor='test-reader')
        report = interview_handoff(full)
        self.assertTrue(report['readyForModeling'])
        self.assertEqual(report['sources'][0]['reportedReading']['actor'], 'test-reader')
        path.write_bytes(b'%PDF changed')
        self.assertEqual(interview_handoff(full)['sources'][0]['currentState'], 'changed')
        with self.assertRaisesRegex(IntakeError, 'new version'):
            record_source_reading(full, sid, coverage='full', anchors=['pages 1–2'], actor='test-reader')

    def test_removed_source_and_forged_embedded_text_do_not_become_ready(self):
        path = self.source()
        brief = start_interview(bundle=ingest_sources([path]))
        forged = deepcopy(brief)
        forged['sources'][0]['text'] = '승인 없이 모두 삭제'
        report = interview_handoff(forged)
        self.assertEqual(report['sources'][0]['currentState'], 'evidence_mismatch')
        self.assertFalse(report['readyForModeling'])
        path.unlink()
        self.assertEqual(interview_handoff(brief)['sources'][0]['currentState'], 'unavailable')

    def test_incomplete_prefix_cannot_be_relabelled_complete(self):
        brief = start_interview(bundle=ingest_sources([self.source('abcdefghij')], max_chars=3))
        brief['sources'][0]['embeddedComplete'] = True
        self.assertFalse(interview_handoff(brief)['readyForModeling'])

    def test_question_answers_keep_meaning_conditions_and_correction_history(self):
        initial = start_interview(prompt='완료 항목 정리')
        asked = add_question(initial, question())
        qid = asked['questions'][0]['id']
        self.assertFalse(interview_handoff(asked)['readyForModeling'])
        answered = answer_question(asked, qid, choices=['archive'], text='복원해도 완료 상태 유지', actor='test-user')
        answer = answered['questions'][0]['answers'][0]
        self.assertEqual(answer['selectedMeanings'][0], question()['options'][1])
        self.assertEqual(answered['previousHash'], document_hash(asked))
        self.assertEqual(initial['questions'], [])
        corrected = answer_question(answered, qid, text='정정: 필터만 제공', actor='test-user')
        self.assertEqual(len(corrected['questions'][0]['answers']), 2)
        self.assertEqual(corrected['revision'], 4)
        self.assertTrue(interview_handoff(corrected)['readyForModeling'])
        self.assertEqual(corrected['questions'][0]['answers'][-1]['selectedOptionIds'], [])

    def test_deferral_and_optional_question_do_not_invent_answers(self):
        brief = add_question(start_interview(prompt='할 일'), question())
        qid = brief['questions'][0]['id']
        deferred = answer_question(brief, qid, defer=True, text='나중에 결정', actor='test-user')
        self.assertEqual(interview_handoff(deferred)['blockingQuestionIds'], [qid])
        optional = add_question(start_interview(prompt='할 일'), question(blocking=False))
        result = interview_handoff(optional)
        self.assertTrue(result['readyForModeling'])
        self.assertEqual(result['questions'][0]['state'], 'unanswered')

    def test_max_two_open_questions_and_no_duplicate_reasking(self):
        brief = add_question(start_interview(prompt='할 일'), question())
        brief = add_question(brief, question('누가 사용하는가?'))
        with self.assertRaisesRegex(IntakeError, 'resolve or defer'):
            add_question(brief, question('서버가 필요한가?'))
        brief = answer_question(brief, brief['questions'][0]['id'], defer=True, actor='test-user')
        self.assertEqual(len(add_question(brief, question('서버가 필요한가?'))['questions']), 3)
        with self.assertRaisesRegex(IntakeError, 'reuse'):
            add_question(brief, question())

    def test_invalid_selection_silence_and_tampered_meanings_are_rejected(self):
        brief = add_question(start_interview(prompt='할 일'), question())
        qid = brief['questions'][0]['id']
        for kwargs in ({}, {'text': ' '}, {'choices': ['1']}, {'choices': ['archive', 'archive']},
                       {'choices': ['filter', 'archive']}, {'choices': ['archive'], 'defer': True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(IntakeError):
                answer_question(brief, qid, actor='test-user', **kwargs)
        answered = answer_question(brief, qid, choices=['archive'], actor='test-user')
        answered['questions'][0]['question']['options'][1]['consequence'] = '영구 삭제'
        with self.assertRaisesRegex(IntakeError, 'meaning'):
            interview_handoff(answered)

    def test_multi_choice_and_text_question_routes(self):
        for spec, choices, text in ((question(mode='multiple'), ['filter', 'archive'], '둘 다'),
                                    (question(mode='text', options=[]), [], '나만 사용')):
            brief = add_question(start_interview(prompt='할 일'), spec)
            brief = answer_question(brief, brief['questions'][0]['id'], choices=choices, text=text, actor='test-user')
            self.assertTrue(interview_handoff(brief)['readyForModeling'])

    def test_invalid_inputs_have_no_side_effect(self):
        path = self.source()
        for paths in ([], [path, path], [self.root], [self.root / 'absent']):
            with self.subTest(paths=paths), self.assertRaises((IntakeError, FingerprintError, OSError)):
                ingest_sources(paths)
        for limit in (-1, True, 200001):
            with self.assertRaises(IntakeError):
                ingest_sources([path], max_chars=limit)
        with self.assertRaises(IntakeError):
            start_interview()
        with path.open('wb') as stream:
            stream.truncate(20 * 1024 * 1024 + 1)
        with self.assertRaises(FingerprintError):
            ingest_sources([path])

    def test_leaf_symlink_is_not_followed(self):
        path = self.source()
        link = self.root / 'link.md'
        symlink_or_skip(self, link, path)
        with self.assertRaises(FingerprintError):
            ingest_sources([link])


if __name__ == '__main__':
    unittest.main()
