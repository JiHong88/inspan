"""Raw document exports and JSON stdout work in source and wheel installations."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
from pathlib import Path
from unittest.mock import patch

from test_cli import TemporaryProject, cli
from fs_support import symlink_or_skip
from inspan.core.model_store import encode_json, read_snapshot, StoreError
from inspan.core.project import init_project


class RenderCLITests(TemporaryProject):
    def setUp(self):
        super().setUp()
        init_project(self.directory)
        (self.store / 'model/nodes/n_rule.json').write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'id': 'n_rule', 'key': 'L6-001', 'layer': 'L6', 'type': 'design_rule',
            'title': '할 일 규칙 🌱', 'summary': '완료 상태 유지', 'lifecycle': 'draft', 'revision': 1,
            'content': {'description': '보관해도 완료 상태는 유지된다.'}}))
        (self.store / 'model/views/v_design.json').write_bytes(encode_json({
            'schemaVersion': '0.0.1', 'id': 'v_design', 'title': '설계 문서', 'revision': 1,
            'sections': [{'title': '업무 규칙', 'nodeIds': ['n_rule']}]}))

    def test_raw_output_and_json_stdout_preserve_model_and_originals(self):
        before = read_snapshot(self.store)
        for format, extension in (('markdown', 'md'), ('html', 'html')):
            target = self.directory / ('설계.' + extension)
            document = json.loads(self.execute('render', 'v_design', '--format', format).stdout)
            self.assertIn('할 일 규칙 🌱', document['content'])
            result = json.loads(self.execute('render', 'v_design', '--format', format, '--out', target).stdout)
            # The body went to the file once; stdout carries the metadata only.
            self.assertNotIn('content', result)
            self.assertTrue(result['contentOmitted'])
            self.assertEqual(result['outputPath'], str(target))
            self.assertEqual(target.read_bytes(), document['content'].encode('utf-8'))
            self.assertEqual(result['contentBytes'], len(target.read_bytes()))
            self.assertEqual({k: v for k, v in document.items() if k != 'content'},
                             {k: v for k, v in result.items() if k not in ('contentOmitted', 'contentBytes', 'outputPath')})
            failed = self.execute('render', 'v_design', '--format', format, '--out', target, code=2)
            self.assertEqual(json.loads(failed.stderr)['error']['code'], 'OUTPUT_WRITE_FAILED')
            self.assertEqual(json.loads(failed.stdout)['content'], document['content'])
            self.assertEqual(target.read_bytes(), document['content'].encode('utf-8'))
        self.assertEqual(read_snapshot(self.store), before)
        self.assertEqual(self.source.read_bytes(), b'# unrelated application source\n')

    def test_korean_document_differs_only_in_content_and_options(self):
        english = json.loads(self.execute('render', 'v_design', '--format', 'html').stdout)
        target = self.directory / 'design-ko.html'
        korean = json.loads(self.execute('render', 'v_design', '--format', 'html', '--lang', 'ko', '--out', target).stdout)
        content = target.read_text(encoding='utf-8')
        self.assertIn('<html lang="ko">', content)
        self.assertIn('구조 검사는 통과했고 의미와 구현은 검증하지 않았습니다', content)
        self.assertEqual(korean['options'], {'lang': 'ko'})
        self.assertEqual({k: v for k, v in english.items() if k not in ('content', 'options')},
                         {k: v for k, v in korean.items() if k not in ('contentOmitted', 'contentBytes', 'outputPath', 'options')})
        self.execute('render', 'v_design', '--lang', 'fr', code=64)

    def test_compact_markdown_option(self):
        normal = json.loads(self.execute('render', 'v_design', '--lang', 'ko').stdout)
        target = self.directory / 'design.compact.md'
        result = json.loads(self.execute('render', 'v_design', '--lang', 'ko', '--compact', '--out', target).stdout)
        content = target.read_text(encoding='utf-8')
        self.assertEqual(result['options'], {'lang': 'ko', 'compact': True})
        self.assertEqual(result['sourceHash'], normal['sourceHash'])
        self.assertIn('### L6-001 할 일 규칙 🌱\n\n완료 상태 유지\n\n보관해도 완료 상태는 유지된다.\n', content)
        self.assertNotIn('<a id=', content)
        self.assertLess(len(content.encode()), len(normal['content'].encode()))
        error = json.loads(self.execute('render', 'v_design', '--compact', '--format', 'html', code=2).stderr)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')

    def test_invalid_model_or_selection_produces_no_document(self):
        target = self.directory / 'out.md'
        self.execute('render', 'v_missing', '--out', target, code=2)
        self.execute('render', 'v_design', '--format', 'pdf', '--out', target, code=64)
        self.assertFalse(target.exists())
        (self.store / 'model/nodes/n_rule.json').unlink()
        error = json.loads(self.execute('render', 'v_design', '--out', target, code=2).stderr)['error']
        self.assertEqual(error['code'], 'INVALID_MODEL')
        self.assertFalse(target.exists())
        # On stdout the document still renders, marked failed, with exit 1.
        result = json.loads(self.execute('render', 'v_design', code=1).stdout)
        self.assertEqual((result['validation']['structural'], result['brokenReferences']),
                         ('failed', [{'nodeId': 'n_rule', 'state': 'missing'}]))

    def test_managed_output_guards_cover_case_aliases_and_git_internals(self):
        before = read_snapshot(self.store)
        for name in ('.inspan', '.INSPAN', '.git', '.GIT'):
            folder = self.directory / name
            folder.mkdir(exist_ok=True)
            for relative in ('out.md', 'model/nodes/working.json'):
                target = folder / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                self.execute('render', 'v_design', '--out', target, code=2)
                self.assertFalse(target.exists())
        self.execute('render', 'v_design', '--out', self.directory / '.INSPAN.LOCK', code=2)
        self.assertEqual(read_snapshot(self.store), before)

    def test_symlink_output_and_parent_alias_into_model_are_rejected(self):
        output = self.directory / 'out.md'
        symlink_or_skip(self, output, self.source)
        self.execute('render', 'v_design', '--out', output, code=2)
        alias = self.directory / 'alias'
        symlink_or_skip(self, alias, self.store, target_is_directory=True)
        self.execute('render', 'v_design', '--out', alias / 'out.md', code=2)
        self.assertFalse((self.store / 'out.md').exists())

    def test_output_failure_cannot_change_model(self):
        before = read_snapshot(self.store)
        with patch.object(cli.os, 'fsync', side_effect=OSError('write failure')):
            with self.assertRaises(OSError):
                cli.write_output_bytes(self.directory / 'out.md', b'derived document', self.store)
        self.assertEqual(read_snapshot(self.store), before)
