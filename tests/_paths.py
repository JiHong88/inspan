"""Put the checkout's src/ first on sys.path, so `import inspan` never depends on an install.

Every tests/test_*.py imports this module first (test_import_paths checks it), and so do the helpers that
import inspan. A single test module therefore runs on its own, without PYTHONPATH or an editable install
(`python -m unittest discover -s tests -p test_gui_focus.py`), and an installed inspan never shadows src/.

Core's Git reads follow the user's own Git config, so the tests point Git at no global or system config:
a developer's core.excludesFile or core.hooksPath must not change what a test sees. A test that needs a
global config patches GIT_CONFIG_GLOBAL itself.

A host AI's shell marker (CLAUDECODE, cli.apply.HOST_SHELLS) is taken out too: run from Claude Code, every CLI
the tests start would otherwise refuse a terminal approval. A test of that refusal sets it itself.
"""
import os
from pathlib import Path
import sys

SRC = str(Path(__file__).resolve().parents[1] / 'src')

if sys.path[:1] != [SRC]:
    while SRC in sys.path:
        sys.path.remove(SRC)
    sys.path.insert(0, SRC)

os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
os.environ.pop('CLAUDECODE', None)
