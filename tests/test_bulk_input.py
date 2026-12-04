"""Folder catalogs are deterministic, skip nothing silently, and record only human classification."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest


from fs_support import symlink_or_skip
from inspan.core.bulk_input import (BulkInputError, scan_folder, classify_by_rules, classify_files,
                                    catalog_status, glob_regex, parse_rule, split_markdown, build_index,
                                    list_sections, section_text, descendants, section_key)
from inspan.core.model_store import encode_json, document_hash
from test_cli import TemporaryProject


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def write(self, relative, content=b'x'):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def test_scan_is_deterministic_sorted_and_suggests_by_content_only(self):
        self.write('arc/00_컨셉.md', '# 컨셉\n본문')
        self.write('arc/saas/01_자료.md', '# 자료')
        self.write('assets/photo.jpg', b'\xff\xd8\xff\xe0\x00binary')
        self.write('raw/subs.txt', '﻿자막')  # BOM is still text
        self.write('notes/old.txt', b'\xff\xfe\x00bad')
        first, second = scan_folder(self.root), scan_folder(self.root)
        self.assertEqual(encode_json(first), encode_json(second))
        self.assertEqual([f['path'] for f in first['files']],
                         ['arc/00_컨셉.md', 'arc/saas/01_자료.md', 'assets/photo.jpg', 'notes/old.txt', 'raw/subs.txt'])
        by_path = {f['path']: f for f in first['files']}
        self.assertEqual(by_path['arc/00_컨셉.md']['suggested'], 'reference')  # a folder name never implies design
        self.assertEqual(by_path['assets/photo.jpg']['kind'], 'binary')
        self.assertEqual(by_path['assets/photo.jpg']['suggested'], 'exclude')
        self.assertEqual(by_path['raw/subs.txt']['kind'], 'text')
        self.assertEqual(by_path['notes/old.txt']['kind'], 'binary')
        self.assertTrue(all(f['classification'] is None and f['classifiedBy'] is None for f in first['files']))
        self.assertEqual(first['counts'], {'files': 5, 'skipped': 0, 'unclassified': 5, 'design': 0, 'reference': 0, 'exclude': 0})
        self.assertEqual(first['revision'], 1)
        self.assertIsNone(first['previousHash'])
        self.assertTrue(all(f['id'] == 'f_' + f['sha256'][:16] for f in first['files']))

    def test_identical_bytes_keep_unique_ids_in_path_order(self):
        self.write('a.md', 'same')
        self.write('b.md', 'same')
        self.write('c.md', 'same')
        ids = [f['id'] for f in scan_folder(self.root)['files']]
        self.assertEqual(ids[1], ids[0] + '.2')
        self.assertEqual(ids[2], ids[0] + '.3')

    def test_hidden_managed_links_and_large_files_are_listed_as_skipped(self):
        self.write('kept.md', 'ok')
        self.write('.hidden/secret.md', 'no')
        self.write('.DS_Store', b'\x00')
        self.write('.inspan/config.json', '{}')
        self.write('.git/HEAD', 'ref')
        self.write('big.bin', b'0' * 64)
        symlink_or_skip(self, self.root / 'link.md', self.root / 'kept.md')
        catalog = scan_folder(self.root, max_file_bytes=32)
        self.assertEqual([f['path'] for f in catalog['files']], ['kept.md'])
        reasons = {item['path']: item['reason'] for item in catalog['skipped']}
        self.assertEqual(reasons, {'.hidden': 'hidden', '.DS_Store': 'hidden', '.inspan': 'hidden',
                                   '.git': 'hidden', 'big.bin': 'too_large', 'link.md': 'symlink'})
        self.assertEqual(catalog['counts']['skipped'], 6)
        self.assertEqual((self.root / 'kept.md').read_bytes(), b'ok')
        self.assertFalse((self.root / '.inspan' / 'model').exists())

    def test_limits_and_missing_folder(self):
        for index in range(3):
            self.write(f'{index}.md', str(index))
        with self.assertRaises(BulkInputError) as caught:
            scan_folder(self.root, max_files=2)
        self.assertEqual(caught.exception.code, 'TOO_MANY_FILES')
        with self.assertRaises(BulkInputError) as caught:
            scan_folder(self.root / 'missing')
        self.assertEqual(caught.exception.code, 'FOLDER_MISSING')
        with self.assertRaises(BulkInputError):
            scan_folder(self.root, max_files=0)


class ClassifyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        for relative, content in (('arc/00.md', '# a'), ('arc/saas/01.md', '# b'), ('interview/q.md', '# q'),
                                  ('deck/slide.html', '<html>'), ('deck/photo.jpg', b'\xff\xd8\x00')):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        self.catalog = scan_folder(self.root)

    def classes(self, catalog):
        return {f['path']: (f['classification'], f['classifiedBy']) for f in catalog['files']}

    def test_glob_translation(self):
        self.assertTrue(glob_regex('arc/**').search('arc/saas/01.md'))
        self.assertTrue(glob_regex('**/*.jpg').search('photo.jpg'))
        self.assertTrue(glob_regex('**/*.jpg').search('deck/a/photo.jpg'))
        self.assertFalse(glob_regex('*.md').search('arc/00.md'))
        self.assertFalse(glob_regex('arc/*').search('arc/saas/01.md'))
        self.assertTrue(glob_regex('arc/0?.md').search('arc/00.md'))
        self.assertEqual(parse_rule('a=b=design'), {'pattern': 'a=b', 'classification': 'design'})
        for bad in ('arc/**', 'arc/**=plan', '/abs/**=design', ' =design'):
            with self.assertRaises(BulkInputError) as caught:
                parse_rule(bad)
            self.assertEqual(caught.exception.code, 'INVALID_RULE')

    def test_rules_apply_in_order_last_match_wins_and_user_decisions_survive(self):
        ruled = classify_by_rules(self.catalog, ['**/*.md=reference', '**/*.jpg=exclude', 'arc/**=design'], actor='user')
        self.assertEqual(self.classes(ruled), {'arc/00.md': ('design', 'rule'), 'arc/saas/01.md': ('design', 'rule'),
                                               'interview/q.md': ('reference', 'rule'), 'deck/photo.jpg': ('exclude', 'rule'),
                                               'deck/slide.html': (None, None)})
        self.assertEqual([(r['pattern'], r['matched']) for r in ruled['rules']],
                         [('**/*.md=reference'.split('=')[0], 3), ('**/*.jpg', 1), ('arc/**', 2)])
        self.assertEqual(ruled['revision'], 2)
        self.assertEqual(ruled['previousHash'], document_hash(self.catalog))
        self.assertEqual(self.catalog['revision'], 1)  # inputs are not mutated
        self.assertEqual(ruled['counts'], {'files': 5, 'skipped': 0, 'unclassified': 1, 'design': 2, 'reference': 1, 'exclude': 1})

        q = next(f['id'] for f in ruled['files'] if f['path'] == 'interview/q.md')
        decided = classify_files(ruled, [q], 'exclude', actor='reviewer', note='draft, superseded')
        self.assertEqual(self.classes(decided)['interview/q.md'], ('exclude', 'user'))
        file = next(f for f in decided['files'] if f['id'] == q)
        self.assertEqual((file['actor'], file['note']), ('reviewer', 'draft, superseded'))
        again = classify_by_rules(decided, ['interview/**=design'], actor='user')
        self.assertEqual(self.classes(again)['interview/q.md'], ('exclude', 'user'))
        self.assertEqual(again['rules'][-1]['matched'], 1)

    def test_unknown_files_and_empty_rules_are_rejected(self):
        with self.assertRaises(BulkInputError) as caught:
            classify_files(self.catalog, ['f_0000000000000000'], 'design', actor='user')
        self.assertEqual(caught.exception.code, 'UNKNOWN_FILE')
        with self.assertRaises(BulkInputError):
            classify_files(self.catalog, [], 'design', actor='user')
        with self.assertRaises(BulkInputError):
            classify_by_rules(self.catalog, [], actor='user')
        with self.assertRaises(BulkInputError) as caught:
            classify_files(self.catalog, [self.catalog['files'][0]['id']], 'plan', actor='user')
        self.assertEqual(caught.exception.code, 'INVALID_RULE')

    def test_status_reports_remaining_work_without_deciding(self):
        status = catalog_status(self.catalog)
        self.assertFalse(status['readyForIndexing'])
        self.assertEqual(len(status['unclassified']), 5)
        done = classify_by_rules(self.catalog, ['**=reference', 'arc/**=design', '**/*.jpg=exclude'], actor='user')
        status = catalog_status(done)
        self.assertTrue(status['readyForIndexing'])
        self.assertEqual(status['catalogHash'], document_hash(done))
        self.assertNotIn('operations', status)

    def test_tampered_catalog_is_rejected(self):
        broken = json.loads(encode_json(self.catalog))
        broken['files'][0]['classification'] = 'design'  # without classifiedBy
        with self.assertRaises(BulkInputError) as caught:
            catalog_status(broken)
        self.assertEqual(caught.exception.code, 'INVALID_CATALOG')
        broken = json.loads(encode_json(self.catalog))
        broken['counts']['files'] = 99
        with self.assertRaises(BulkInputError):
            catalog_status(broken)


SAMPLE = """소개 문단.

# 별일 — 도구

> 인용

## <a id="purpose"></a>해결하려는 문제
탐정의 기록은 흩어져 있다.

```md
# 코드 블록 안의 제목은 제목이 아니다
```

### 세부
깊은 본문   
## 열린 결정
첫 번째
## 열린 결정
두 번째
"""


class SplitTests(unittest.TestCase):
    def sections(self, text=SAMPLE, path='arc/00.md'):
        return split_markdown(text, path, 'f_0000000000000000')

    def test_headings_outside_fences_become_sections_with_a_preamble(self):
        cut = self.sections()
        self.assertEqual([(s['level'], s['headingPath'], s['lineStart'], s['lineEnd'], s['leaf']) for s in cut], [
            (0, [], 1, 2, True),
            (1, ['별일 — 도구'], 3, 6, False),
            (2, ['별일 — 도구', '해결하려는 문제'], 7, 13, False),
            (3, ['별일 — 도구', '해결하려는 문제', '세부'], 14, 15, True),
            (2, ['별일 — 도구', '열린 결정'], 16, 17, True),
            (2, ['별일 — 도구', '열린 결정'], 18, 20, True)])
        self.assertEqual(cut[2]['anchor'], 'purpose')
        self.assertEqual(cut[2]['parentId'], cut[1]['id'])
        self.assertEqual(cut[3]['parentId'], cut[2]['id'])
        self.assertIsNone(cut[1]['parentId'])
        self.assertEqual(cut[5]['id'], cut[4]['id'] + '.2')  # same heading path twice, no anchors
        self.assertTrue(all(s['id'].startswith('sec_') for s in cut))

    def test_ids_follow_anchor_or_heading_path_and_hashes_follow_body_only(self):
        base = self.sections()
        renamed = self.sections(SAMPLE.replace('해결하려는 문제', '풀려는 문제'))
        self.assertEqual(renamed[2]['id'], base[2]['id'])          # anchor wins over the heading text
        self.assertEqual(renamed[2]['sha256'], base[2]['sha256'])   # the heading line is not hashed
        retitled = self.sections(SAMPLE.replace('### 세부', '### 상세'))
        self.assertNotEqual(retitled[3]['id'], base[3]['id'])      # no anchor: a renamed heading is a new section
        self.assertEqual(retitled[3]['sha256'], base[3]['sha256'])  # ... with the same body
        edited = self.sections(SAMPLE.replace('깊은 본문', '고친 본문'))
        self.assertEqual(edited[3]['id'], base[3]['id'])
        self.assertNotEqual(edited[3]['sha256'], base[3]['sha256'])
        self.assertEqual(self.sections(SAMPLE.replace('\n', '\r\n'))[3]['sha256'], base[3]['sha256'])  # CRLF and trailing spaces
        moved = self.sections(path='other/00.md')
        self.assertNotEqual(moved[2]['id'], base[2]['id'])          # the path is part of the identity
        self.assertEqual(section_key('a.md', 'x', ['T']), 'a.md#x')
        self.assertEqual(section_key('a.md', None, ['T', 'S']), 'a.md/T/S')

    def test_text_without_headings_is_one_preamble_section(self):
        cut = self.sections('자막 전체\n둘째 줄\n', 'raw/subs.txt')
        self.assertEqual([(s['level'], s['lineStart'], s['lineEnd'], s['leaf']) for s in cut], [(0, 1, 3, True)])
        self.assertEqual(self.sections('# 제목만\n')[0]['headingPath'], ['제목만'])  # blank preamble is skipped


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.write('arc/00.md', SAMPLE)
        self.write('arc/saas/01.md', '# 자료 모델\n\n## 요약\n본문\n')
        self.write('raw/subs.txt', '자막\n')
        self.write('data/deck.json', '{"a": 1}\n')
        self.write('deck/photo.jpg', b'\xff\xd8\x00')
        self.write('interview/q.md', '# 질문\n')
        self.catalog = classify_by_rules(scan_folder(self.root), ['**=reference', 'arc/**=design', '**/*.jpg=exclude',
                                                                   'interview/**=exclude'], actor='user')

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def test_index_covers_design_and_reference_text_only(self):
        index = build_index(self.catalog)
        self.assertEqual([(f['path'], f['classification'], f['split'], f['sections'], f['leaves']) for f in index['files']], [
            ('arc/00.md', 'design', 'headings', 6, 4), ('arc/saas/01.md', 'design', 'headings', 2, 1),
            ('data/deck.json', 'reference', 'whole', 1, 1), ('raw/subs.txt', 'reference', 'headings', 1, 1)])
        self.assertEqual(index['counts'], {'files': 4, 'sections': 10, 'leaves': 7, 'design': 2, 'reference': 2})
        self.assertEqual(index['catalogHash'], document_hash(self.catalog))
        self.assertEqual(index['catalogRevision'], self.catalog['revision'])
        self.assertEqual(encode_json(index), encode_json(build_index(self.catalog)))
        self.assertNotIn('text', json.dumps(index))

    def test_incomplete_or_changed_catalog_is_refused(self):
        with self.assertRaises(BulkInputError) as caught:
            build_index(scan_folder(self.root))
        self.assertEqual(caught.exception.code, 'CATALOG_INCOMPLETE')
        self.write('arc/saas/01.md', '# 자료 모델\n\n## 요약\n고친 본문\n')
        with self.assertRaises(BulkInputError) as caught:
            build_index(self.catalog)
        self.assertEqual(caught.exception.code, 'SOURCE_CHANGED')

    def test_listing_group_and_section_text(self):
        index = build_index(self.catalog)
        every = list_sections(index)
        self.assertEqual(every['count'], 10)
        self.assertNotIn('text', json.dumps(every))
        leaves = list_sections(index, file='arc/00.md', leaf_only=True)
        self.assertEqual([s['headingPath'][-1] if s['headingPath'] else None for s in leaves['sections']],
                         [None, '세부', '열린 결정', '열린 결정'])
        title = next(s for s in index['sections'] if s['headingPath'] == ['별일 — 도구'])
        group = descendants(index, title['id'])
        self.assertEqual(len(group), 5)
        self.assertEqual(list_sections(index, group=title['id'], leaf_only=True)['count'], 3)
        by_id = list_sections(index, file=title['fileId'])
        self.assertEqual(by_id['count'], 6)
        purpose = next(s for s in index['sections'] if s['anchor'] == 'purpose')
        shown = section_text(index, purpose['id'])
        self.assertTrue(shown['text'].startswith('## <a id="purpose"></a>해결하려는 문제\n탐정의 기록은'))
        self.assertIn('# 코드 블록 안의 제목은 제목이 아니다', shown['text'])
        self.assertNotIn('### 세부', shown['text'])
        for code, call in (('UNKNOWN_SECTION', lambda: section_text(index, 'sec_0000000000000000')),
                           ('UNKNOWN_SECTION', lambda: descendants(index, 'sec_0000000000000000')),
                           ('UNKNOWN_FILE', lambda: list_sections(index, file='nope.md'))):
            with self.assertRaises(BulkInputError) as caught:
                call()
            self.assertEqual(caught.exception.code, code)
        self.write('arc/00.md', SAMPLE + '추가\n')
        with self.assertRaises(BulkInputError) as caught:
            section_text(index, purpose['id'])
        self.assertEqual(caught.exception.code, 'SOURCE_CHANGED')


class BulkCLITests(TemporaryProject):
    def test_scan_classify_status_and_output_protection(self):
        folder = self.directory / 'inputs'
        (folder / 'arc').mkdir(parents=True)
        (folder / 'arc' / 'a.md').write_text('# a', encoding='utf-8')
        (folder / 'pic.jpg').write_bytes(b'\xff\xd8\x00')
        one, two, three, status = [self.directory / f'{n}.json' for n in ('c1', 'c2', 'c3', 'status')]
        catalog = json.loads(self.execute('bulk', 'scan', folder, '--out', one).stdout)
        self.assertEqual(catalog['counts']['files'], 2)
        # With --out a large data document goes to the file only; stdout is a summary of it.
        self.assertEqual((catalog['contentOmitted'], catalog['omittedKeys']), (True, ['files', 'skipped', 'rules']))
        self.assertEqual(catalog['contentBytes'], len(one.read_bytes()))
        refused = self.execute("bulk", "scan", folder, "--out", one, code=2)  # never overwrite
        self.assertEqual((json.loads(refused.stderr)['error']['code'], refused.stdout), ('OUTPUT_WRITE_FAILED', ''))
        ruled = json.loads(self.execute('bulk', 'classify', one, '--actor', 'test-user',
                                        '--rule', '**/*.jpg=exclude', '--rule', 'arc/**=design', '--out', two).stdout)
        self.assertEqual(ruled['counts'], {'files': 2, 'skipped': 0, 'unclassified': 0, 'design': 1, 'reference': 0, 'exclude': 1})
        file_id = ruled['files'][0]['id']
        decided = json.loads(self.execute('bulk', 'classify', two, '--actor', 'test-user', '--file', file_id,
                                          '--as', 'reference', '--note', 'draft', '--out', three).stdout)
        self.assertEqual(decided['files'][0]['classifiedBy'], 'user')
        report = json.loads(self.execute('bulk', 'status', three, '--out', status).stdout)
        self.assertTrue(report['readyForIndexing'])
        self.assertEqual((report['omittedKeys'], report['counts']), (['unclassified'], decided['counts']))
        index_file = self.directory / 'index.json'
        index = json.loads(self.execute('bulk', 'index', three, '--out', index_file).stdout)
        self.assertEqual(index['counts']['sections'], 1)
        self.assertNotIn('sections', index)
        self.assertEqual(json.loads(index_file.read_text(encoding='utf-8'))['counts'], index['counts'])
        listed = json.loads(self.execute('bulk', 'sections', index_file, '--leaf', '--file', 'arc/a.md').stdout)
        self.assertEqual(listed['count'], 1)
        shown = self.execute('bulk', 'section', index_file, listed['sections'][0]['id'], '--format', 'markdown').stdout
        self.assertEqual(shown, '# a\n')
        self.execute('bulk', 'index', one, code=2)  # unclassified catalog
        self.execute('bulk', 'section', index_file, 'sec_0000000000000000', code=2)
        self.assertFalse(self.store.exists())
        self.assertEqual((folder / 'arc' / 'a.md').read_text(encoding='utf-8'), '# a')

        for args in (('bulk', 'classify', two, '--actor', 'u', '--file', file_id),           # --file without --as
                     ('bulk', 'classify', two, '--actor', 'u', '--rule', 'a=design', '--file', file_id, '--as', 'design'),
                     ('bulk', 'classify', two, '--actor', 'u', '--rule', 'a=plan'),
                     ('bulk', 'classify', two, '--actor', 'u', '--file', 'f_0000000000000000', '--as', 'design'),
                     ('bulk', 'scan', self.directory / 'missing')):
            result = self.execute(*args, code=2)
            self.assertIn('"code"', result.stdout + result.stderr)
        self.execute('bulk', 'scan', folder, '--project', self.directory, code=64)
        self.execute('bulk', 'scan', folder, '--max-files', '1', code=2)

    def test_scan_folder_inside_managed_store_is_refused(self):
        self.execute('init')
        self.execute('bulk', 'scan', self.store / 'inputs', code=2)



class LedgerCLITests(TemporaryProject):
    """Batches, decisions and reflected state follow the real compile → approve → apply → rollback flow."""

    def json_of(self, *args, code=0):
        return json.loads(self.execute(*args, code=code).stdout)

    def test_batch_link_apply_rollback_round_trip(self):
        from inspan.intake.ledger import expected_change_set_id
        folder = self.directory / 'inputs'
        (folder / 'arc').mkdir(parents=True)
        (folder / 'arc' / 'vision.md').write_text(
            '# 비전\n\n## <a id="job"></a>맡은 일\n기록 정리를 줄인다.\n\n## <a id="rule"></a>규칙\n완료 항목만 보관한다.\n\n'
            '## <a id="later"></a>나중에\n의뢰인 참여는 뒤로 미룬다.\n', encoding='utf-8')
        (folder / 'notes.md').write_text('# 메모\n현장 관찰.\n', encoding='utf-8')
        paths = {name: self.directory / f'{name}.json' for name in (
            'c1', 'c2', 'index', 'l1', 'l2', 'l3', 'l4', 'l5', 'brief', 'brief2', 'status')}
        self.execute('bulk', 'scan', folder, '--out', paths['c1'])
        self.execute('bulk', 'classify', paths['c1'], '--actor', 'u', '--rule', '**=reference', '--rule', 'arc/**=design', '--out', paths['c2'])
        self.json_of('bulk', 'index', paths['c2'], '--out', paths['index'])
        index = json.loads(paths['index'].read_text(encoding='utf-8'))
        by_anchor = {s['anchor']: s for s in index['sections'] if s['anchor']}
        title = next(s for s in index['sections'] if s['headingPath'] == ['비전'])
        memo = next(s for s in index['sections'] if s['path'] == 'notes.md' and s['leaf'])

        self.execute('bulk', 'ledger', 'init', paths['index'], '--project', self.directory, '--out', paths['l1'], code=2)  # not initialized
        self.execute('init')
        ledger = self.json_of('bulk', 'ledger', 'init', paths['index'], '--project', self.directory, '--out', paths['l1'])
        self.assertEqual((ledger['revision'], ledger['batches'], ledger['decisions']), (1, [], []))
        status = self.json_of('bulk', 'status', paths['l1'], '--index', paths['index'])
        self.assertEqual(status['progress'], {'total': 4, 'pending': 4, 'batched': 0, 'reflected': 0,
                                              'reference': 0, 'excluded': 0, 'deferred': 0})

        self.json_of('bulk', 'decide', paths['l1'], memo['id'], '--index', paths['index'], '--as', 'reference',
                     '--reason', '관찰 메모', '--actor', 'u', '--out', paths['l2'])
        ledger = json.loads(paths['l2'].read_bytes())  # with --out stdout is a summary
        self.assertEqual(ledger['decisions'][0]['state'], 'reference')
        self.json_of('bulk', 'batch', paths['l2'], '--index', paths['index'], '--group', title['id'],
                     '--section', by_anchor['later']['id'], '--priority', memo['id'],
                     '--id', 'b_vision', '--brief-out', paths['brief'], '--out', paths['l3'])
        ledger = json.loads(paths['l3'].read_bytes())
        batch = ledger['batches'][0]
        self.assertEqual(batch['batchId'], 'b_vision')
        self.assertEqual(batch['sectionIds'], [by_anchor[a]['id'] for a in ('job', 'rule', 'later')])  # document order, leaves only
        self.assertIsNone(batch['proposalId'])
        brief = json.loads(paths['brief'].read_text(encoding='utf-8'))
        self.assertEqual(brief['kind'], 'batch_brief')
        self.assertIn(f"<!-- section {by_anchor['rule']['id']} | arc/vision.md#rule | 비전 / 규칙 -->", brief['text'])
        self.assertIn('완료 항목만 보관한다.', brief['text'])
        self.assertNotIn('현장 관찰', brief['text'])
        self.assertEqual(brief['priorityRefs'][0]['id'], memo['id'])
        self.assertEqual(brief['chars'], batch['chars'])
        self.assertEqual([s['state'] for s in brief['sections']], ['pending', 'pending', 'pending'])
        status = self.json_of('bulk', 'status', paths['l3'], '--index', paths['index'])
        self.assertEqual(status['progress']['batched'], 3)
        self.assertEqual(status['progress']['reference'], 1)
        self.assertEqual(status['batches'][0]['state'], 'unlinked')

        # Refusals: same sections again, priority ref inside the batch, decided section, oversized brief, unknown batch.
        self.execute('bulk', 'batch', paths['l2'], '--index', paths['index'], '--group', title['id'],
                     '--priority', by_anchor['job']['id'], '--brief-out', paths['brief2'], code=2)
        self.execute('bulk', 'batch', paths['l3'], '--index', paths['index'], '--group', title['id'],
                     '--brief-out', paths['brief2'], code=2)
        self.execute('bulk', 'batch', paths['l3'], '--index', paths['index'], '--section', memo['id'],
                     '--brief-out', paths['brief2'], code=2)
        self.execute('bulk', 'batch', paths['l3'], '--index', paths['index'], '--section', memo['id'], '--include-decided',
                     '--max-chars', '10', '--brief-out', paths['brief2'], code=2)
        self.execute('bulk', 'link', paths['l3'], 'b_nope', '--proposal', 'prop_bulk_vision', code=2)
        self.execute('bulk', 'link', paths['l3'], 'b_vision', '--proposal', 'bad id', code=2)
        self.assertFalse(paths['brief2'].exists())

        proposal = self.save('proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_bulk_vision',
            'status': 'ready', 'summary': 'Vision batch', 'questions': [], 'sourceRefs': [by_anchor['rule']['id']],
            'operations': [
                {'opId': 'op_rule', 'action': 'create_node', 'tempId': 'tmp:rule', 'basis': 'source_explicit',
                 'reason': 'batch b_vision', 'node': {'layer': 'L1', 'type': 'domain_rule', 'title': '완료 보관 규칙',
                 'content': {'description': '완료한 항목만 보관한다.', 'states': ['completed', 'archived'],
                             'transitions': [{'from': 'completed', 'to': 'archived', 'condition': '보관 요청'}],
                             'rules': ['미완료 항목은 보관하지 않는다.']}}}]})
        self.json_of('bulk', 'link', paths['l3'], 'b_vision', '--proposal-file', proposal, '--out', paths['l4'])
        ledger = json.loads(paths['l4'].read_bytes())
        self.assertEqual(ledger['batches'][0]['proposalId'], 'prop_bulk_vision')
        status = self.json_of('bulk', 'status', paths['l4'], '--index', paths['index'])
        self.assertEqual(status['batches'][0]['state'], 'not_applied')
        self.assertEqual(status['progress']['batched'], 3)

        plan, prepared = self.directory / 'plan.json', self.directory / 'prepared.json'
        self.execute('compile', proposal, '--out', plan)
        request = self.json_of('prepare', plan, '--out', prepared)
        approval = self.save('approval.json', {'status': 'approved', 'requestHash': request['requestHash'],
                                             'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:00:00Z'})
        self.execute('apply', prepared, '--approval', approval)
        written = self.json_of('bulk', 'status', paths['l4'], '--index', paths['index'], '--out', paths['status'])
        status = json.loads(paths['status'].read_text(encoding='utf-8'))
        # --out: the file holds the whole status; stdout is the --summary view (no per-section list) plus file facts.
        self.assertEqual((written['contentOmitted'], written['omittedKeys']), (True, ['sections']))
        self.assertEqual(written['contentBytes'], len(paths['status'].read_bytes()))
        self.assertEqual({k: v for k, v in written.items() if k not in ('contentOmitted', 'omittedKeys', 'contentBytes', 'outputPath')},
                         self.json_of('bulk', 'status', paths['l4'], '--index', paths['index'], '--summary'))
        refused = self.execute('bulk', 'status', paths['l4'], '--index', paths['index'], '--out', paths['status'], code=2)
        self.assertEqual((json.loads(refused.stderr)['error']['code'], refused.stdout), ('OUTPUT_WRITE_FAILED', ''))
        self.assertEqual(status['progress'], {'total': 4, 'pending': 0, 'batched': 0, 'reflected': 3,
                                              'reference': 1, 'excluded': 0, 'deferred': 0})
        change_id = expected_change_set_id('prop_bulk_vision')
        self.assertEqual(status['batches'][0]['changeSetId'], change_id)
        nodes = self.json_of('list')
        self.assertEqual(status['batches'][0]['nodeIds'], [nodes[0]['id']])
        rule = next(s for s in status['sections'] if s['id'] == by_anchor['rule']['id'])
        self.assertEqual((rule['state'], rule['changeSetId'], rule['nodeIds']), ('reflected', change_id, [nodes[0]['id']]))
        self.assertEqual(status['warnings'], [])
        self.assertFalse(status['readyForNextBatch'])
        again = self.json_of('bulk', 'status', paths['l4'], '--index', paths['index'])
        self.assertEqual(again, status)  # deterministic for the same inputs

        rolled = self.directory / 'rollback-prepared.json'
        request = self.json_of('rollback', change_id, '--reason', 'test rollback', '--out', rolled)
        approval = self.save('rollback-approval.json', {'status': 'approved', 'requestHash': request['requestHash'],
                                                      'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:05:00Z'})
        self.execute('apply', rolled, '--approval', approval)
        status = self.json_of('bulk', 'status', paths['l4'], '--index', paths['index'])
        self.assertEqual(status['progress']['reflected'], 0)
        self.assertEqual(status['progress']['batched'], 3)
        self.assertEqual(status['batches'][0]['state'], 'reverted')
        self.assertEqual([w['code'] for w in status['warnings']], ['batch_not_live'])

        # Rebatching after the rollback is allowed explicitly and reported as a warning.
        self.json_of('bulk', 'batch', paths['l4'], '--index', paths['index'], '--section', by_anchor['rule']['id'],
                     '--allow-rebatch', '--brief-out', paths['brief2'], '--out', paths['l5'])
        ledger = json.loads(paths['l5'].read_bytes())
        self.assertEqual(ledger['batches'][1]['batchId'], 'b_02')
        self.assertEqual(json.loads(paths['brief2'].read_text(encoding='utf-8'))['sections'][0]['state'], 'batched')
        status = self.json_of('bulk', 'status', paths['l5'], '--index', paths['index'])
        self.assertIn('section_in_several_batches', [w['code'] for w in status['warnings']])

        # A ledger made for another index is refused; the inputs are untouched.
        (folder / 'arc' / 'vision.md').write_text('# 비전\n바뀜\n', encoding='utf-8')
        self.execute('bulk', 'scan', folder, '--out', self.directory / 'c3.json')
        self.execute('bulk', 'classify', self.directory / 'c3.json', '--actor', 'u', '--rule', '**=design', '--out', self.directory / 'c4.json')
        self.execute('bulk', 'index', self.directory / 'c4.json', '--out', self.directory / 'index2.json')
        self.execute('bulk', 'status', paths['l5'], '--index', self.directory / 'index2.json', code=2)
        self.execute('bulk', 'status', paths['l5'], code=2)                      # ledger without --index
        self.execute('bulk', 'status', paths['c2'], '--index', paths['index'], code=2)  # catalog with --index


class LedgerUnitTests(TemporaryProject):
    def test_heading_bodies_count_and_later_decisions_win_over_a_batch(self):
        from inspan.core.bulk_input import scan_folder, classify_by_rules, build_index
        from inspan.intake.ledger import ledger_init, make_batch, decide, ledger_status, link_batch
        folder = self.directory / 'inputs'
        folder.mkdir()
        (folder / 'doc.md').write_text('# 제목\n상위 제목의 본문.\n\n## 하나\n잎 하나.\n\n## 둘\n잎 둘.\n\n## 셋\n', encoding='utf-8')
        self.execute('init')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        by_title = {tuple(s['headingPath']): s for s in index['sections']}
        ledger = ledger_init(index, self.directory)
        status = ledger_status(ledger, index)
        self.assertEqual(status['progress']['total'], 4)  # heading with body + 3 leaves (an empty leaf still counts)
        ledger, brief = make_batch(ledger, index, groups=[by_title[('제목',)]['id']], batch_id='b_all')
        self.assertEqual(len(ledger['batches'][0]['sectionIds']), 4)
        self.assertEqual(brief['sections'][0]['headingPath'], ['제목'])
        self.assertIn('상위 제목의 본문.', brief['text'])
        self.assertEqual(ledger['batches'][0]['revision'], 2)
        ledger = link_batch(ledger, 'b_all', 'prop_unit_trial')
        after = decide(ledger, index, by_title[('제목', '셋')]['id'], 'reference', reason='빈 절', actor='u')
        self.assertEqual(after['decisions'][0]['revision'], 4)
        status = ledger_status(after, index)
        states = {tuple(s['headingPath']): s['state'] for s in status['sections']}
        self.assertEqual(states[('제목', '셋')], 'reference')  # later decision wins over the batch
        self.assertEqual(states[('제목',)], 'batched')
        self.assertEqual([w['code'] for w in status['warnings']], ['decision_after_batch'])
        self.assertEqual(status['progress'], {'total': 4, 'pending': 0, 'batched': 3, 'reflected': 0,
                                              'reference': 1, 'excluded': 0, 'deferred': 0})
        # A decision made before the batch is overridden by --include-decided batching and reported.
        early = decide(ledger_init(index, self.directory), index, by_title[('제목', '둘')]['id'], 'deferred', reason='later', actor='u')
        with self.assertRaises(BulkInputError) as caught:
            make_batch(early, index, section_ids=[by_title[('제목', '둘')]['id']])
        self.assertEqual(caught.exception.code, 'ALREADY_DECIDED')
        forced, _ = make_batch(early, index, section_ids=[by_title[('제목', '둘')]['id']], include_decided=True)
        status = ledger_status(forced, index)
        self.assertEqual([w['code'] for w in status['warnings']], ['decision_overridden'])
        self.assertEqual(status['progress']['batched'], 1)


    def test_ledger_outputs_fit_the_schema_and_caller_values_are_checked(self):
        # Core writes a ledger it builds without validating the whole of it again; this test is that check.
        from inspan.core.bulk_input import scan_folder, classify_by_rules, build_index
        from inspan.core.resources import bundled_validator
        from inspan.intake.ledger import decide, ledger_init, link_batch, make_batch, rebase_ledger, withdraw_batch
        folder = self.directory / 'inputs'
        folder.mkdir()
        (folder / 'doc.md').write_text('# 하나\n잎 하나.\n\n# 둘\n잎 둘.\n', encoding='utf-8')
        self.execute('init')
        index = build_index(classify_by_rules(scan_folder(folder), ['**=design'], actor='u'))
        one, two = (section['id'] for section in index['sections'])
        ledger = ledger_init(index, self.directory)
        batched, brief = make_batch(ledger, index, section_ids=[one], batch_id='b_one')
        linked = link_batch(batched, 'b_one', 'prop_unit_one')
        outputs = [ledger, batched, linked, decide(linked, index, two, 'reference', reason='kept', actor='u'),
                   withdraw_batch(linked, 'b_one', reason='not wanted'), rebase_ledger(linked, index, index)['ledger']]
        for value in outputs:
            self.assertEqual(list(bundled_validator('bulk-input.schema.json', 'ledger').iter_errors(value)), [])
        self.assertEqual(list(bundled_validator('bulk-input.schema.json', 'brief').iter_errors(brief)), [])
        for call in (lambda: decide(ledger, index, two, 'reference', reason=' ', actor='u'),
                     lambda: decide(ledger, index, two, 'reference', reason='r', actor=''),
                     lambda: make_batch(ledger, index, section_ids=[one], batch_id='batch one'),
                     lambda: withdraw_batch(batched, 'b_one', reason='x' * 2001)):
            with self.assertRaises(BulkInputError) as caught:
                call()
            self.assertEqual(caught.exception.code, 'INVALID_LEDGER')
        with self.assertRaises(BulkInputError) as caught:
            link_batch(batched, 'b_one', 'proposal-one')
        self.assertEqual(caught.exception.code, 'INVALID_PROPOSAL_ID')


class DriftTests(TemporaryProject):
    """Source edits after reflection are reported against the batch's ChangeSet and Nodes; nothing is rebuilt."""

    def json_of(self, *args, code=0):
        return json.loads(self.execute(*args, code=code).stdout)

    def warned(self, *args):
        """(stdout JSON, stderr warnings) of a command that succeeds and warns on stderr."""
        import subprocess
        from test_cli import CLI
        env = dict(os.environ)
        env.pop('PYTHONPATH', None)
        result = subprocess.run([*CLI, *map(str, args)], cwd=self.directory, env=env, text=True, encoding='utf-8',
                                capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout), [json.loads(line)['warning'] for line in result.stderr.splitlines()]

    def test_changed_removed_moved_added_missing_and_rebase(self):
        from inspan.core.validate_proposal import check_proposal
        folder = self.directory / 'inputs'
        (folder / 'arc').mkdir(parents=True)
        doc = folder / 'arc' / 'vision.md'
        doc.write_text('# 비전\n\n## <a id="job"></a>맡은 일\n기록 정리를 줄인다.\n\n## 규칙\n완료 항목만 보관한다.\n\n## <a id="later"></a>나중에\n의뢰인은 뒤로.\n', encoding='utf-8')
        other = folder / 'notes.md'
        other.write_text('# 메모\n현장 관찰.\n', encoding='utf-8')
        P = {name: self.directory / f'{name}.json' for name in ('c1', 'c2', 'index', 'l1', 'l2', 'l3', 'brief', 'drift', 'suggest',
                                                               'c3', 'c4', 'index2', 'l4')}
        self.execute('bulk', 'scan', folder, '--out', P['c1'])
        self.execute('bulk', 'classify', P['c1'], '--actor', 'u', '--rule', '**=reference', '--rule', 'arc/**=design', '--out', P['c2'])
        self.json_of('bulk', 'index', P['c2'], '--out', P['index'])
        index = json.loads(P['index'].read_text(encoding='utf-8'))
        by_title = {tuple(s['headingPath']): s for s in index['sections']}
        self.execute('init')
        self.execute('bulk', 'ledger', 'init', P['index'], '--project', self.directory, '--out', P['l1'])
        self.execute('bulk', 'batch', P['l1'], '--index', P['index'], '--group', by_title[('비전',)]['id'], '--id', 'b_v',
                     '--brief-out', P['brief'], '--out', P['l2'])
        proposal = self.save('proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_drift_vision', 'status': 'ready',
            'summary': 'Vision', 'questions': [], 'operations': [
                {'opId': 'op_goal', 'action': 'create_node', 'tempId': 'tmp:goal', 'basis': 'source_explicit', 'reason': 'batch',
                 'node': {'layer': 'L0', 'type': 'goal', 'title': '맡은 일', 'content': {'description': '기록 정리를 줄인다.'}}}]})
        self.execute('bulk', 'link', P['l2'], 'b_v', '--proposal-file', proposal, '--out', P['l3'])
        plan, prepared = self.directory / 'plan.json', self.directory / 'prepared.json'
        self.execute('compile', proposal, '--out', plan)
        request = self.json_of('prepare', plan, '--out', prepared)
        approval = self.save('approval.json', {'status': 'approved', 'requestHash': request['requestHash'],
                                             'approvedBy': 'test-only-human', 'approvedAt': '2026-11-01T10:00:00Z'})
        self.execute('apply', prepared, '--approval', approval)
        node_id = self.json_of('list')[0]['id']

        clean = self.json_of('bulk', 'drift', P['l3'], '--index', P['index'])
        self.assertTrue(clean['indexCurrent'])
        self.assertIsNone(clean['suggestedProposal'])
        self.assertEqual(clean['counts']['unchanged'], len(index['sections']))

        # body edit (changed), heading rename without anchor (moved), new heading (added), reference file deleted (missing)
        doc.write_text('# 비전\n\n## <a id="job"></a>맡은 일\n기록 정리를 크게 줄인다.\n\n## 규정\n완료 항목만 보관한다.\n\n'
                       '## <a id="later"></a>나중에\n의뢰인은 뒤로.\n\n## 새 절\n추가된 결정.\n', encoding='utf-8')
        other.unlink()
        report = self.json_of('bulk', 'drift', P['l3'], '--index', P['index'], '--suggest-out', P['suggest'], '--out', P['drift'])
        self.assertFalse(report['indexCurrent'])
        kinds = {item['kind']: item for item in report['items']}
        self.assertEqual(report['counts'], {'file_missing': 1, 'file_changed': 0, 'changed': 1, 'removed': 0, 'moved': 1, 'added': 1,
                                            'unchanged': 2, 'warning': 2, 'info': 2})
        changed = kinds['changed']
        self.assertEqual((changed['sectionId'], changed['state'], changed['batchIds'], changed['nodeIds']),
                         (by_title[('비전', '맡은 일')]['id'], 'reflected', ['b_v'], [node_id]))
        self.assertEqual(changed['severity'], 'warning')
        self.assertEqual(changed['changeSetId'], 'chg_' + __import__('uuid').uuid5(__import__('inspan.core.proposal_compiler', fromlist=['NAMESPACE']).NAMESPACE, 'prop_drift_vision:changeset').hex)
        moved = kinds['moved']
        self.assertEqual((moved['sectionId'], moved['newHeadingPath'], moved['severity']), (by_title[('비전', '규칙')]['id'], ['비전', '규정'], 'info'))
        self.assertEqual(kinds['added']['headingPath'], ['비전', '새 절'])
        self.assertEqual((kinds['file_missing']['path'], kinds['file_missing']['severity']), ('notes.md', 'warning'))
        self.assertEqual([f['state'] for f in report['files']], ['changed', 'missing'])
        self.assertEqual(report['suggestionOutput'], str(P['suggest']))
        suggestion = json.loads(P['suggest'].read_text(encoding='utf-8'))
        self.assertEqual(suggestion['status'], 'needs_clarification')
        self.assertEqual(suggestion['operations'], [])
        self.assertIn(node_id, suggestion['questions'][0]['text'])
        check_proposal(suggestion, self.store)  # schema-valid draft
        self.execute('compile', P['suggest'], code=2)  # blocking question: never applies by itself
        self.execute('bulk', 'drift', P['l3'], '--index', P['index'], '--fail-on', 'warning', code=1)
        self.assertEqual(self.json_of('bulk', 'status', P['l3'], '--index', P['index'])['progress']['reflected'], 3)  # the ledger itself is untouched

        # Rebuild the index from the edited sources and move the ledger onto it; the surviving IDs keep their state.
        self.execute('bulk', 'scan', folder, '--out', P['c3'])
        replayed = self.json_of('bulk', 'classify', P['c3'], '--actor', 'u', '--rules-from', P['c2'], '--out', P['c4'])
        self.assertEqual({f['path']: f['classification'] for f in replayed['files']}, {'arc/vision.md': 'design'})
        self.json_of('bulk', 'index', P['c4'], '--out', P['index2'])
        rebased, warnings = self.warned('bulk', 'rebase', P['l3'], '--index', P['index'], '--new-index', P['index2'], '--out', P['l4'])
        self.assertEqual(rebased['droppedSectionIds'], [by_title[('비전', '규칙')]['id']])
        # Rebase accepts the new text but names the reflected section whose text changed, on stdout and stderr.
        job = by_title[('비전', '맡은 일')]['id']
        self.assertEqual(rebased['changedSectionIds'], [job])
        self.assertEqual({k: rebased['changedSections'][0][k] for k in ('state', 'batchIds', 'nodeIds')},
                         {'state': 'reflected', 'batchIds': ['b_v'], 'nodeIds': [node_id]})
        self.assertEqual([(w['code'], w.get('changedSectionIds')) for w in warnings], [('SECTIONS_CHANGED', [job])])
        self.execute('bulk', 'status', P['l4'], '--index', P['index'], code=2)       # old index no longer matches
        status = self.json_of('bulk', 'status', P['l4'], '--index', P['index2'])
        self.assertEqual(status['progress'], {'total': 4, 'pending': 2, 'batched': 0, 'reflected': 2,
                                              'reference': 0, 'excluded': 0, 'deferred': 0})
        self.assertTrue(self.json_of('bulk', 'drift', P['l4'], '--index', P['index2'])['indexCurrent'])
        ledger = json.loads(P['l4'].read_text(encoding='utf-8'))
        self.assertEqual(ledger['previousIndexHash'], json.loads(P['l3'].read_text(encoding='utf-8'))['indexHash'])


if __name__ == '__main__':
    unittest.main()


class AnsweredQuestionFlowTests(TemporaryProject):
    """A blocking question in a batch, answered by the user, then applied (the human answer flow)."""

    def json_of(self, *args, code=0):
        return json.loads(self.execute(*args, code=code).stdout)

    def test_blocking_question_answer_relink_and_apply(self):
        folder = self.directory / 'inputs'
        (folder / 'arc').mkdir(parents=True)
        (folder / 'arc' / 'keep.md').write_text(
            '# 보관\n\n## <a id="a"></a>보관 기간\n완료 항목은 30일 보관한다.\n\n'
            '## <a id="b"></a>정리 규칙\n완료 항목은 90일 뒤 지운다.\n', encoding='utf-8')
        paths = {name: self.directory / f'{name}.json' for name in ('c1', 'c2', 'index', 'l1', 'l2', 'l3', 'l4', 'brief')}
        self.execute('bulk', 'scan', folder, '--out', paths['c1'])
        self.execute('bulk', 'classify', paths['c1'], '--actor', 'u', '--rule', '**=design', '--out', paths['c2'])
        self.json_of('bulk', 'index', paths['c2'], '--out', paths['index'])
        index = json.loads(paths['index'].read_text(encoding='utf-8'))
        ids = {s['anchor']: s['id'] for s in index['sections'] if s['anchor']}
        self.execute('init')
        self.execute('bulk', 'ledger', 'init', paths['index'], '--project', self.directory, '--out', paths['l1'])
        self.execute('bulk', 'batch', paths['l1'], '--index', paths['index'], '--section', ids['a'], '--section', ids['b'],
                     '--id', 'b_keep', '--brief-out', paths['brief'], '--out', paths['l2'])

        # Modeling: the sections disagree (30 vs 90 days) and the rule depends on it, so the question blocks.
        question = {'id': 'q_keep_days', 'blocking': True, 'relatedOpIds': ['op_keep'],
                    'text': f'{ids["a"]}는 30일, {ids["b"]}는 90일입니다. 완료 항목은 며칠 보관할까요?'}
        operation = {'opId': 'op_keep', 'action': 'create_node', 'tempId': 'tmp:keep', 'basis': 'source_explicit',
                     'reason': 'batch b_keep', 'sourceRefs': [ids['a'], ids['b']], 'blockedBy': ['q_keep_days'],
                     'node': {'layer': 'L1', 'type': 'archive_policy', 'title': '완료 항목 보관',
                              'content': {'description': '완료 항목의 보관 기간은 답을 받은 뒤 정한다.'}}}
        asked = self.save('proposal.json', {
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_bulk_keep',
            'status': 'needs_clarification', 'summary': 'Keep batch', 'questions': [question], 'operations': [operation]})
        self.execute('validate-proposal', asked)
        self.json_of('bulk', 'link', paths['l2'], 'b_keep', '--proposal-file', asked, '--out', paths['l3'])
        status = self.json_of('bulk', 'status', paths['l3'], '--index', paths['index'])
        self.assertEqual((status['batches'][0]['state'], status['batches'][0]['blockingQuestions']), ('not_applied', 1))
        mapped = self.json_of('bulk', 'map', paths['l3'], '--index', paths['index'])
        self.assertEqual(mapped['counts']['questions'], {'total': 1, 'blocking': 1})
        self.execute('compile', asked, '--out', self.directory / 'refused.json', code=2)  # blocked until answered

        # The user answers 30 days. Same proposalId; the answer is in the content and the assumptions.
        answered = dict(json.loads(asked.read_text(encoding='utf-8')), status='ready', questions=[],
                        assumptions=[f'사용자 답(q_keep_days): 30일. {ids["b"]}의 90일은 이전 안으로 본다.'])
        answered['operations'] = [dict({k: v for k, v in operation.items() if k != 'blockedBy'}, basis='user_explicit',
                                       node=dict(operation['node'], content={'description': '완료 항목은 30일 보관한 뒤 지운다.'}))]
        self.save('proposal.json', answered)
        plan, prepared = self.directory / 'plan.json', self.directory / 'prepared.json'
        self.execute('compile', asked, '--out', plan)
        request = self.json_of('prepare', plan, '--out', prepared)
        approval = self.save('approval.json', {'status': 'approved', 'requestHash': request['requestHash'],
                                             'approvedBy': 'test-only-human', 'approvedAt': '2026-11-07T10:00:00Z'})
        self.execute('apply', prepared, '--approval', approval)

        # Applied, but the ledger still holds the copy from before the answer.
        status = self.json_of('bulk', 'status', paths['l3'], '--index', paths['index'])
        self.assertEqual(status['batches'][0]['state'], 'reflected')
        self.assertEqual([w['code'] for w in status['warnings']], ['stale_questions'])
        from test_bulk_where_decide import run
        code, _, stderr = run('bulk', 'link', paths['l3'], 'b_keep', '--proposal-file', asked, '--out', paths['l4'])
        self.assertEqual(code, 0, stderr)
        self.assertIn('QUESTION_DROPPED_UNANSWERED', stderr)
        ledger = json.loads(paths['l4'].read_bytes())
        self.assertEqual((ledger['batches'][0]['questions'], ledger['batches'][0]['assumptions']),
                         ([], answered['assumptions']))
        status = self.json_of('bulk', 'status', paths['l4'], '--index', paths['index'])
        self.assertEqual((status['warnings'], status['progress']['reflected']), ([], 2))
        mapped = self.json_of('bulk', 'map', paths['l4'], '--index', paths['index'])
        self.assertEqual(mapped['counts']['questions'], {'total': 0, 'blocking': 0})
