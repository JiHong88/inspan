"""Regression tests for the bulk scan and section-index review findings."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import os
from pathlib import Path
import sys
import tempfile
import time
import unicodedata
import unittest
from unittest import mock


from inspan.core.bulk_input import (BulkInputError, scan_folder, classify_by_rules, classify_files, replay_classification,
                                    split_markdown, cut_text, build_index, checked_index, list_sections, section_text,
                                    descendants, section_key)


def headings(text, path='a.md'):
    return [s['headingPath'] for s in split_markdown(text, path, 'f_0000000000000000')]


class FolderCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def index(self, rule='**=design'):
        return build_index(classify_by_rules(scan_folder(self.root), [rule], actor='u'))


class FenceTests(unittest.TestCase):
    def test_closing_fence_needs_same_char_equal_length_and_no_info(self):  # 1
        self.assertEqual(headings('# Top\n\n````markdown\n```\n# comment in shell\n```\n````\n# After\n'), [['Top'], ['After']])
        self.assertEqual(headings('# Top\n```\ncode\n```js\n# inside still\n```\n'), [['Top']])
        self.assertEqual(headings('# Top\n~~~\n```\n# in tilde\n~~~~\n# Out\n'), [['Top'], ['Out']])
        self.assertEqual(headings('# Top\n```x```\n# Real\n'), [['Top'], ['Real']])  # inline code is not a fence


class SplitTests(unittest.TestCase):
    def test_duplicate_headings_keep_their_own_children(self):  # 24
        cut = split_markdown('# Notes\nx\n## A\na\n# Notes\ny\n## B\nb\n', 'a.md', 'f_0000000000000000')
        first, child_a, second, child_b = cut
        self.assertEqual(second['id'], first['id'] + '.2')
        self.assertEqual(child_a['parentId'], first['id'])
        self.assertEqual(child_b['parentId'], second['id'])
        self.assertFalse(first['leaf'] or second['leaf'])
        index = {'sections': cut}
        with mock.patch('inspan.core.bulk_input.checked_index', return_value={s['id'] for s in cut}):
            self.assertEqual([s['headingPath'] for s in descendants(index, second['id'])], [['Notes'], ['Notes', 'B']])
            self.assertEqual([s['headingPath'] for s in descendants(index, first['id'])], [['Notes'], ['Notes', 'A']])

    def test_splitting_is_linear(self):  # 28
        started = time.perf_counter()
        cut = split_markdown('# top\n' + '## h\n' * 40000, 'a.md', 'f_0000000000000000')
        split_markdown('# a' + ' ' * 200000 + 'b\n', 'b.md', 'f_0000000000000000')
        self.assertLess(time.perf_counter() - started, 3)
        self.assertEqual(len(cut), 40001)
        self.assertEqual(sum(s['leaf'] for s in cut), 40000)

    def test_closing_hashes_and_anchors_still_parse(self):
        cut = split_markdown('# Title ##\n## <a id="x"></a>Sub #\n### C#\n#### ##\n', 'a.md', 'f_0000000000000000')
        self.assertEqual([s['headingPath'][-1] for s in cut], ['Title', 'Sub', 'C#', '(untitled)'])
        self.assertEqual(cut[1]['anchor'], 'x')

    def test_cr_only_whole_file_covers_every_line(self):  # 3, 21, 30
        section = cut_text('{\r"a": 1,\r"b": 2\r}\r', 'cr.json', 'f_0000000000000000')[0][0]
        self.assertEqual((section['lineStart'], section['lineEnd']), (1, 5))
        self.assertEqual(section['sha256'], cut_text('{\n"a": 1,\n"b": 2\n}\n', 'cr.json', 'f_0000000000000000')[0][0]['sha256'])
        self.assertEqual(cut_text('a\rb\nc', 'm.yaml', 'f_0000000000000000')[0][0]['lineEnd'], 3)

    def test_section_keys_do_not_collide_across_files(self):  # 31
        self.assertNotEqual(section_key('x.md', 'y.md/z', ['T']), section_key('x.md#y.md', None, ['z']))
        self.assertNotEqual(section_key('a%23b.md', 'k', []), section_key('a#b.md', 'k', []))
        self.assertEqual(section_key('a.md', 'x', ['T']), 'a.md#x')  # ordinary IDs are unchanged
        self.assertEqual(section_key(unicodedata.normalize('NFD', '컨셉.md'), None, ['T']), '컨셉.md/T')


class IndexTests(FolderCase):
    def test_unfit_anchors_and_long_headings_do_not_abort_the_index(self):  # 4, 19
        self.write('anc.md', '# Intro <a id="it\'s"></a>\nx\n# <a id="' + 'a' * 250 + '"></a>Long\ny\n# Ok <a id="ok"></a>\nz\n')
        self.write('notes.txt', '# ' + 'word ' * 250 + '\nbody\n')
        self.write('b.md', '# Fine\n')
        index = self.index()
        by_path = {}
        for section in index['sections']:
            by_path.setdefault(section['path'], []).append(section)
        self.assertEqual([s['anchor'] for s in by_path['anc.md']], [None, None, 'ok'])
        self.assertEqual(by_path['anc.md'][0]['headingPath'], ['Intro'])
        self.assertEqual(len(by_path['notes.txt'][0]['headingPath'][0]), 1000)

    def test_index_schema_failure_is_reported_as_invalid_index(self):  # 4
        self.write('a.md', '# A\n')
        index = self.index()
        index['sections'][0]['anchor'] = "it's"
        with self.assertRaises(BulkInputError) as caught:
            checked_index(index)
        self.assertEqual(caught.exception.code, 'INVALID_INDEX')

    def test_cr_only_file_reads_back_whole(self):  # 3, 21, 30
        self.write('c.yaml', b'a: 1\rb: 2\rc: 3\r')
        index = self.index()
        self.assertEqual(section_text(index, index['sections'][0]['id'])['text'], 'a: 1\nb: 2\nc: 3\n')

    def test_binary_design_files_are_listed_as_unindexed(self):  # 6
        self.write('a.md', '# A\n')
        self.write('l1.md', b'# caf\xe9\n')
        self.write('spec.pdf', b'%PDF\x00')
        index = self.index()
        self.assertEqual([f['path'] for f in index['files']], ['a.md'])
        self.assertEqual([(f['path'], f['classification'], f['reason']) for f in index['unindexed']],
                         [('l1.md', 'design', 'binary'), ('spec.pdf', 'design', 'binary')])

    def test_cross_file_key_collision_indexes(self):  # 31
        self.write('x.md', '# T <a id="y.md/z"></a>\n')
        self.write('x.md#y.md', '# z\n')
        ids = [s['id'] for s in self.index()['sections']]
        self.assertEqual(len(ids), len(set(ids)))


class ScanTests(FolderCase):
    def test_unreadable_subfolder_is_skipped_and_unreadable_root_fails(self):  # 5, 29
        self.write('a.txt', 'a')
        self.write('sub/c.txt', 'c')
        self.write('sub/deep/b.txt', 'b')
        real = os.scandir

        def failing(target):
            if Path(target) == self.root / 'sub':
                raise PermissionError(13, 'denied', str(target))
            return real(target)
        with mock.patch('os.scandir', failing):
            catalog = scan_folder(self.root)
        self.assertEqual([f['path'] for f in catalog['files']], ['a.txt'])
        self.assertEqual(catalog['skipped'], [{'path': 'sub', 'reason': 'unreadable'}])

        def root_fails(target):
            if Path(target) == self.root:
                raise PermissionError(13, 'denied', str(target))
            return real(target)
        with mock.patch('os.scandir', root_fails), self.assertRaises(BulkInputError) as caught:
            scan_folder(self.root)
        self.assertEqual(caught.exception.code, 'FOLDER_MISSING')

    @unittest.skipIf(os.name == 'nt', 'Windows cannot create a file name with a newline or a tab')
    def test_unportable_names_are_skipped_not_fatal(self):  # 20, 27
        self.write('ok.md', '# ok\n')
        self.write('bad\nname.md', 'x')
        self.write('dir\tx/inner.md', 'y')
        catalog = scan_folder(self.root)
        self.assertEqual([f['path'] for f in catalog['files']], ['ok.md'])
        self.assertEqual(catalog['skipped'], [{'path': 'bad\\x0aname.md', 'reason': 'unportable_path'},
                                              {'path': 'dir\\x09x/inner.md', 'reason': 'unportable_path'}])

    def test_replay_is_one_revision_for_all_user_decisions(self):  # 2
        for number in range(300):
            self.write(f'd/{number:03}.md', f'# {number}\n')
        catalog = scan_folder(self.root)
        previous = classify_by_rules(catalog, ['**=reference'], actor='u')
        previous = classify_files(previous, [f['id'] for f in previous['files']], 'design', actor='u', note='keep')
        started = time.perf_counter()
        replayed = replay_classification(catalog, previous, actor='me')
        self.assertLess(time.perf_counter() - started, 5)
        self.assertEqual(replayed['revision'], 3)  # rules, then every user decision at once
        self.assertEqual(replayed['counts']['design'], 300)
        self.assertTrue(all(f['classifiedBy'] == 'user' and f['note'] == 'keep' for f in replayed['files']))
        self.assertEqual(replay_classification(catalog, classify_by_rules(catalog, ['**=exclude'], actor='u'),
                                               actor='me')['revision'], 2)


class NFCTests(FolderCase):
    def test_nfd_names_match_nfc_rules_files_and_replays(self):  # 26
        nfd = unicodedata.normalize('NFD', '컨셉.md')
        self.write(nfd, '# 제목\n본문\n')
        self.write('other.md', '# x\n')
        catalog = scan_folder(self.root)
        self.assertIn('컨셉.md', [f['path'] for f in catalog['files']])
        classified = classify_by_rules(catalog, [unicodedata.normalize('NFD', '컨셉.md') + '=design', 'other.md=reference'], actor='u')
        self.assertEqual(classified['rules'][0]['matched'], 1)
        self.assertEqual(classified['counts']['design'], 1)
        index = build_index(classified)
        listed = list_sections(index, file=nfd)
        self.assertEqual(listed['count'], 1)
        self.assertEqual(list_sections(index, file='컨셉.md')['count'], 1)
        self.assertIn('본문', section_text(index, listed['sections'][0]['id'])['text'])
        self.assertEqual(listed['sections'][0]['id'], split_markdown('# 제목\n본문\n', nfd, 'f_0000000000000000')[0]['id'])
        edited = classify_by_rules(catalog, ['**=reference'], actor='u')
        target = next(f for f in edited['files'] if f['path'] == '컨셉.md')
        edited = classify_files(edited, [target['id']], 'design', actor='u')
        for file in edited['files']:  # a hand-edited catalog that spells its paths in NFD
            file['path'] = unicodedata.normalize('NFD', file['path'])
        replayed = replay_classification(catalog, edited, actor='me')
        self.assertEqual(next(f for f in replayed['files'] if f['path'] == '컨셉.md')['classification'], 'design')


if __name__ == '__main__':
    unittest.main()


class GitIgnoredScanTests(unittest.TestCase):
    """Loop-14: `bulk scan` of an app walked frontend/node_modules and failed with TOO_MANY_FILES."""

    def test_paths_git_ignores_are_skipped_as_ignored_and_never_read(self):
        import subprocess
        from contextlib import redirect_stderr, redirect_stdout
        import io
        import json
        from inspan.cli import main as cli
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(['git', 'init', '-q', str(root)], check=True)
            (root / '.gitignore').write_text('node_modules/\n*.log\n', encoding='utf-8')
            (root / 'node_modules' / 'pkg').mkdir(parents=True)
            for number in range(5):
                (root / 'node_modules' / 'pkg' / f'{number}.js').write_text('x', encoding='utf-8')
            (root / 'docs').mkdir()
            (root / 'docs' / 'flow.md').write_text('# flow\n', encoding='utf-8')
            (root / 'run.log').write_text('log\n', encoding='utf-8')
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(['bulk', 'scan', str(root), '--max-files', '2'])
            self.assertEqual(code, 0, err.getvalue())
            catalog = json.loads(out.getvalue())
            self.assertEqual([f['path'] for f in catalog['files']], ['docs/flow.md'])
            skipped = {item['path']: item['reason'] for item in catalog['skipped']}
            self.assertEqual(skipped['node_modules'], 'ignored')
            self.assertEqual(skipped['run.log'], 'ignored')
            # Core reads no Git: scan_folder alone skips only what the caller names.
            self.assertEqual(scan_folder(root / 'docs')['skipped'], [])
            # The walk compares in NFC: a name stored decomposed (macOS, extracted zips) matches Git's composed one.
            import unicodedata
            composed = unicodedata.normalize('NFC', '캐시')
            catalog = scan_folder(root, ignored=frozenset({composed + '/'}))
            (root / unicodedata.normalize('NFD', '캐시')).mkdir(exist_ok=True)
            (root / unicodedata.normalize('NFD', '캐시') / 'a.md').write_text('# a\n', encoding='utf-8')
            skipped = {item['path']: item['reason'] for item in scan_folder(root, ignored=frozenset({composed + '/'}))['skipped']}
            self.assertEqual(skipped.get(composed), 'ignored')
            # A folder asked for that lies inside an ignored one is scanned as asked.
            from inspan.cli.bulk import git_ignored
            self.assertEqual(git_ignored(root / 'node_modules'), frozenset())
            self.assertEqual(git_ignored(root / 'node_modules' / 'pkg'), frozenset())
