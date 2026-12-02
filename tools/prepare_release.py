#!/usr/bin/env python3
"""Select the checkout's package version and skip releases already present on PyPI."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import runpy
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


VERSION_PATTERN = r'(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:(?:a|b|rc)[0-9]+)?(?:\.post[0-9]+)?(?:\.dev[0-9]+)?'


class ReleasePreparationError(ValueError):
    """The release version or public package state cannot be verified."""


def published(version, *, opener=None):
    request = Request(f'https://pypi.org/pypi/inspan/{version}/json',
                      headers={'Accept': 'application/json', 'User-Agent': 'inspan-release-check'})
    try:
        with (opener or urlopen)(request, timeout=15) as response:
            if response.status != 200:
                raise ReleasePreparationError(f'Unexpected PyPI status: {response.status}')
            payload = json.loads(response.read(1024 * 1024))
    except HTTPError as error:
        error.close()
        if error.code == 404:
            return False
        raise ReleasePreparationError(f'Cannot verify PyPI version: HTTP {error.code}') from error
    except (URLError, OSError, ValueError) as error:
        raise ReleasePreparationError(f'Cannot verify PyPI version: {error}') from error
    info = payload.get('info') if isinstance(payload, dict) else None
    if (not isinstance(info, dict) or info.get('name') != 'inspan'
            or info.get('version') != version or not isinstance(payload.get('urls'), list)
            or not payload['urls']):
        raise ReleasePreparationError('PyPI returned incomplete or mismatched release metadata')
    return True


def prepare_release(root: Path, requested: str = '', *, check_published=None):
    version = runpy.run_path(str(root / 'src/inspan/__init__.py')).get('__version__')
    if not isinstance(version, str) or not re.fullmatch(VERSION_PATTERN, version):
        raise ReleasePreparationError('The package must have a canonical major.minor.patch release version')
    if requested and requested != version:
        raise ReleasePreparationError(f'Requested {requested!r}, but the package version is {version!r}')
    exists = (check_published or published)(version)
    if type(exists) is not bool:
        raise ReleasePreparationError('The PyPI check did not return a release decision')
    return {'version': version, 'shouldPublish': not exists,
            'reason': 'already-published' if exists else 'unpublished-version'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--version', default=os.environ.get('RELEASE_VERSION', ''),
                        help='optional requested version; must equal the checkout version')
    args = parser.parse_args(argv)
    try:
        report = prepare_release(args.root, args.version)
        output = os.environ.get('GITHUB_OUTPUT')
        if output:
            with Path(output).open('a', encoding='utf-8') as stream:
                stream.write(f'version={report["version"]}\n')
                stream.write(f'should-publish={str(report["shouldPublish"]).lower()}\n')
    except (ReleasePreparationError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
