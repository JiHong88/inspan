#!/usr/bin/env python3
"""Write gui/static/tokens.css from gui/palette.json (the only place colors are written).

    python tools/build_tokens.py          # regenerate
    python tools/build_tokens.py --check  # exit 1 if the committed file differs

Fails when a palette color misses the contrast floor (marks 3:1, text 4.5:1).
"""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from inspan.report.tokens import render_css  # noqa: E402

TARGET = ROOT / 'src/inspan/gui/static/tokens.css'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--check', action='store_true', help='compare instead of writing')
    args = parser.parse_args(argv)
    css = render_css('app')
    if args.check:
        current = TARGET.read_text(encoding='utf-8') if TARGET.exists() else None
        if current != css:
            print(f'{TARGET.relative_to(ROOT)} is out of date; run tools/build_tokens.py', file=sys.stderr)
            return 1
        return 0
    TARGET.write_bytes(css.encode('utf-8'))
    print(f'wrote {TARGET.relative_to(ROOT)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
