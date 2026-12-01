"""Every test module imports on its own, from the checkout's src/, with no PYTHONPATH or editable install.

tests/_paths.py is the one place that puts src/ on sys.path: each test_*.py imports it first, and so does each
helper that imports inspan. Without it a module passes in a full discover only because an earlier module put
src/ on the path, and `python -m unittest discover -s tests -p test_gui_focus.py` fails with
`No module named 'inspan'` (or, with sys.path.append, imports an installed inspan instead of the checkout).
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import ast
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests'
SRC = ROOT / 'src'

# Run with -I -S: no PYTHONPATH, no current folder, and no site (so no editable-install .pth). Each module is
# imported after the modules of this checkout that the previous one loaded are dropped and sys.path is reset,
# so no module leans on another one's import.
CHILD = r'''
import importlib, json, sys
base, tests, src, names = json.loads(sys.argv[1])
sys.path[:] = base + [tests]
failures = []
for name in names:
    for loaded in [key for key, module in sys.modules.items() if key == 'inspan' or key.startswith('inspan.')
                   or str(getattr(module, '__file__', None) or '').startswith((tests, src))]:
        del sys.modules[loaded]
    sys.path[:] = base + [tests]
    try:
        importlib.import_module(name)
        origin = sys.modules['inspan'].__file__ if 'inspan' in sys.modules else None
        if origin is not None and not origin.startswith(src):
            failures.append([name, 'inspan imported from ' + origin])
    except BaseException as exc:
        failures.append([name, type(exc).__name__ + ': ' + str(exc)])
print(json.dumps(failures))
'''


def test_modules():
    return sorted(TESTS.glob('test_*.py'))


def statements(path):
    """Top-level statements after the docstring and `from __future__` imports."""
    body = ast.parse(path.read_text(encoding='utf-8')).body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        body = body[1:]
    while body and isinstance(body[0], ast.ImportFrom) and body[0].module == '__future__':
        body = body[1:]
    return body


def imports_paths(node):
    return isinstance(node, ast.Import) and [alias.name for alias in node.names] == ['_paths']


def imports_inspan(node):
    names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
             else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
    return any(name == 'inspan' or name.startswith('inspan.') for name in names)


class SharedPathTests(unittest.TestCase):
    def test_every_test_module_imports_paths_first(self):
        late = [path.name for path in test_modules() if not statements(path) or not imports_paths(statements(path)[0])]
        self.assertEqual(late, [], 'start these modules with `import _paths`')

    def test_every_helper_that_imports_inspan_at_its_top_imports_paths_before(self):
        missing = []
        for path in sorted(TESTS.glob('*.py')):
            seen = False
            for node in statements(path):
                seen = seen or imports_paths(node)
                if imports_inspan(node) and not seen:
                    missing.append(path.name)
                    break
        self.assertEqual(missing, [])

    def test_no_module_puts_src_on_the_path_itself(self):
        found = []
        for path in sorted(TESTS.glob('*.py')):
            source = path.read_text(encoding='utf-8')
            for node in statements(path):
                segment = ast.get_source_segment(source, node) or ''
                if segment.startswith(('sys.path.insert', 'sys.path.append')) and 'src' in segment:
                    found.append(f'{path.name}:{node.lineno}')
        self.assertEqual(found, [], 'import _paths instead')

    def test_paths_puts_src_first_once(self):
        saved, src, seen = list(sys.path), str(SRC), []
        code = compile(Path(_paths.__file__).read_text(encoding='utf-8'), _paths.__file__, 'exec')
        try:
            sys.path[:] = ['first', src, 'second', src]
            for _ in range(2):
                exec(code, {'__file__': _paths.__file__})
                seen.append(list(sys.path))
        finally:
            sys.path[:] = saved
        self.assertEqual(seen, [[src, 'first', 'second']] * 2)

    def child(self, tests, names):
        """Import `names` from the folder `tests` as CHILD does; returns [[name, failure], ...]."""
        # The stdlib and third-party folders only: never src/ or tests/, which a runner may have put on sys.path.
        base = [entry for entry in sys.path if entry and Path(entry).resolve() not in (SRC, TESTS, ROOT)]
        payload = json.dumps([base, str(tests), str(SRC), names])
        process = subprocess.run([sys.executable, '-I', '-S', '-c', CHILD, payload], cwd=tests,
                                 capture_output=True, text=True, timeout=600)
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout)

    def test_each_test_module_imports_alone_without_an_install(self):
        self.assertEqual(self.child(TESTS, [path.stem for path in test_modules()]), [])

    def test_the_child_sees_no_installed_inspan(self):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'probe_without_paths.py').write_text('import inspan\n', encoding='utf-8')
            self.assertEqual(self.child(folder, ['probe_without_paths']),
                             [['probe_without_paths', "ModuleNotFoundError: No module named 'inspan'"]])


if __name__ == '__main__':
    unittest.main()
