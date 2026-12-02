"""Published versions are skipped; unavailable or ambiguous PyPI evidence blocks publication."""
import _paths  # noqa: F401
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('prepare_release', ROOT / 'tools/prepare_release.py')
prepare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(prepare)


class PublishedVersionTests(unittest.TestCase):
    def response(self, payload, status=200):
        response = Mock(status=status)
        response.read.return_value = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        context = Mock()
        context.__enter__ = Mock(return_value=response)
        context.__exit__ = Mock(return_value=False)
        return Mock(return_value=context)

    def test_existing_release_is_confirmed_from_public_pypi(self):
        opener = self.response({'info': {'name': 'inspan', 'version': '1.0.2'},
                                'urls': [{'filename': 'inspan-1.0.2-py3-none-any.whl'}]})
        self.assertTrue(prepare.published('1.0.2', opener=opener))
        request = opener.call_args.args[0]
        self.assertEqual(request.full_url, 'https://pypi.org/pypi/inspan/1.0.2/json')
        self.assertEqual(opener.call_args.kwargs['timeout'], 15)

    def test_only_http_404_means_unpublished(self):
        opener = Mock(side_effect=HTTPError('https://pypi.org/', 404, 'Not Found', {}, None))
        self.assertFalse(prepare.published('1.0.2', opener=opener))
        for code in (401, 403, 429, 500, 503):
            with self.subTest(code=code):
                opener.side_effect = HTTPError('https://pypi.org/', code, 'Failed', {}, None)
                with self.assertRaises(prepare.ReleasePreparationError):
                    prepare.published('1.0.2', opener=opener)

    def test_network_failures_do_not_authorize_upload(self):
        for error in (URLError('DNS failed'), TimeoutError('timed out'), OSError('connection failed')):
            with self.subTest(error=error):
                with self.assertRaises(prepare.ReleasePreparationError):
                    prepare.published('1.0.2', opener=Mock(side_effect=error))

    def test_incomplete_or_mismatched_responses_fail_closed(self):
        payloads = [b'not-json', [], {}, {'info': {}},
                    {'info': {'name': 'different', 'version': '1.0.2'}, 'urls': [{}]},
                    {'info': {'name': 'inspan', 'version': '1.0.1'}, 'urls': [{}]},
                    {'info': {'name': 'inspan', 'version': '1.0.2'}, 'urls': []},
                    {'info': {'name': 'inspan', 'version': '1.0.2'}, 'urls': None}]
        for payload in payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(prepare.ReleasePreparationError):
                    prepare.published('1.0.2', opener=self.response(payload))

    def test_unexpected_nonerror_http_status_is_refused(self):
        with self.assertRaises(prepare.ReleasePreparationError):
            prepare.published('1.0.2', opener=self.response({}, status=204))


class PrepareReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='inspan-release-preparation-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.version_file = self.root / 'src/inspan/__init__.py'
        self.version_file.parent.mkdir(parents=True)
        self.write_version('1.0.2')

    def write_version(self, version):
        self.version_file.write_text(f'__version__ = {version!r}\n', encoding='utf-8')

    def test_unpublished_version_is_selected_from_source(self):
        check = Mock(return_value=False)
        self.assertEqual(prepare.prepare_release(self.root, check_published=check),
                         {'version': '1.0.2', 'shouldPublish': True, 'reason': 'unpublished-version'})
        check.assert_called_once_with('1.0.2')

    def test_existing_version_is_skipped_in_both_manual_and_auto_modes(self):
        for requested in ('', '1.0.2'):
            with self.subTest(requested=requested):
                report = prepare.prepare_release(self.root, requested, check_published=lambda _: True)
                self.assertFalse(report['shouldPublish'])
                self.assertEqual(report['reason'], 'already-published')

    def test_wrong_requested_version_is_refused_before_querying_pypi(self):
        check = Mock(side_effect=AssertionError('PyPI query not expected'))
        with self.assertRaisesRegex(prepare.ReleasePreparationError, 'Requested'):
            prepare.prepare_release(self.root, '1.0.1', check_published=check)

    def test_invalid_versions_cannot_enter_urls_or_github_outputs(self):
        check = Mock(side_effect=AssertionError('PyPI query not expected'))
        for version in (None, 1, '', 'v1.0.2', '1.0.2\nshould-publish=true', '../secret', '01.0.2'):
            with self.subTest(version=version):
                self.write_version(version)
                with self.assertRaises(prepare.ReleasePreparationError):
                    prepare.prepare_release(self.root, check_published=check)

    def test_supported_prerelease_and_postrelease_versions(self):
        for version in ('0.0.1', '2.0.0rc1', '2.0.0a2', '2.0.0b1', '1.0.2.post1', '1.0.2.dev1'):
            with self.subTest(version=version):
                self.write_version(version)
                self.assertEqual(prepare.prepare_release(self.root, check_published=lambda _: False)['version'], version)

    def test_main_appends_safe_github_outputs(self):
        output = self.root / 'outputs'
        output.write_text('earlier=value\n', encoding='utf-8')
        env = {'GITHUB_OUTPUT': str(output), 'RELEASE_VERSION': '1.0.2'}
        with patch.dict(os.environ, env), patch.object(prepare, 'published', return_value=False):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(prepare.main(['--root', str(self.root)]), 0)
        self.assertEqual(output.read_text(), 'earlier=value\nversion=1.0.2\nshould-publish=true\n')

    def test_main_failure_produces_no_decision_outputs(self):
        output = self.root / 'outputs'
        with patch.dict(os.environ, {'GITHUB_OUTPUT': str(output), 'RELEASE_VERSION': ''}):
            with patch.object(prepare, 'published', side_effect=prepare.ReleasePreparationError('offline')):
                with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                    self.assertEqual(prepare.main(['--root', str(self.root)]), 1)
        self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
