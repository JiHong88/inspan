"""A successful mutation must not become a locale-dependent CLI failure."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import io
import json
import os
import subprocess

from project_support import without_content_bindings
from test_cli import BOOTSTRAP, CLI, TemporaryProject, cli
from inspan.core.model_store import decode_json, read_snapshot


class CLIEncodingTests(TemporaryProject):
    def invoke(self, encoding, *args, code=0):
        env = dict(os.environ, PYTHONIOENCODING=encoding, PYTHONUTF8='0')
        env.pop('PYTHONPATH', None)
        result = subprocess.run([*CLI, *map(str, args)], cwd=self.directory, env=env,
                                capture_output=True, timeout=30)
        stdout = result.stdout.decode('utf-8', errors='strict')
        stderr = result.stderr.decode('utf-8', errors='strict')
        self.assertEqual(result.returncode, code, stdout + stderr)
        self.assertNotIn('Traceback', stderr)
        if code == 0:
            self.assertEqual(stderr, '')
            return json.loads(stdout)
        self.assertEqual(stdout, '')
        return json.loads(stderr)

    def test_non_ascii_init_and_apply_are_successful_under_legacy_pipe_encodings(self):
        for encoding in ('ascii', 'cp1252', 'cp949'):
            with self.subTest(encoding=encoding):
                directory = self.directory / encoding
                directory.mkdir()
                initialized = self.invoke(encoding, 'init', directory, '--name', '한글 프로젝트 🌱', '--mode', 'autonomous')
                self.assertEqual(initialized['config']['project']['name'], '한글 프로젝트 🌱')
                store = without_content_bindings(directory / '.inspan')  # BOOTSTRAP L6 has free-form content
                plan = self.invoke(encoding, 'compile', BOOTSTRAP, '--project', directory)
                plan_path = self.save(f'{encoding}-plan.json', plan['changeSet'])
                prepared = self.invoke(encoding, 'prepare', plan_path, '--project', directory)
                request_path = self.save(f'{encoding}-request.json', prepared)
                applied = self.invoke(encoding, 'apply', request_path, '--project', directory)
                self.assertEqual(applied['status'], 'applied')
                self.assertTrue(any(path.startswith('model/nodes/') for path in read_snapshot(store)))
                self.assertEqual(decode_json((store / 'config.json').read_bytes())['project']['name'], '한글 프로젝트 🌱')
                self.assertEqual(self.invoke(encoding, 'validate', '--project', directory)['status'], 'passed')

    def test_error_json_preserves_non_ascii_message_and_exit_code(self):
        self.execute('init')
        before = read_snapshot(self.store)
        result = self.invoke('ascii', 'get', 'n_없는노드_🌱', code=2)
        self.assertEqual(result['error']['code'], 'INVALID_INPUT')
        self.assertIn('n_없는노드_🌱', result['error']['message'])
        self.assertEqual(read_snapshot(self.store), before)

    def test_embedded_text_only_stream_keeps_unicode_without_reconfiguration(self):
        stream = io.StringIO()
        cli.print_json({'text': '한글 🌱'}, stream)
        self.assertEqual(json.loads(stream.getvalue()), {'text': '한글 🌱'})

    def test_surrogate_filename_bytes_survive_json_without_losing_unicode(self):
        buffer = io.BytesIO()
        stream = io.TextIOWrapper(buffer, encoding='ascii')
        self.addCleanup(stream.close)
        value = {'path': 'notes-\udcff.txt', 'originalPath': 'old-\udcfe.txt', 'text': '한글 🌱'}
        cli.print_json(value, stream)
        raw = buffer.getvalue()
        self.assertEqual(json.loads(raw.decode('utf-8')), value)
        self.assertIn(b'\\udcff', raw)
        self.assertIn('한글 🌱'.encode('utf-8'), raw)
