"""Core modules share helpers only through public names.

A leading underscore marks a helper as private to its module. Another module that needs it
should use a public name, so a rename inside one module never breaks a distant caller.
Function-local (lazy) imports count too.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import ast
from pathlib import Path
import unittest

PACKAGE = Path(__file__).resolve().parents[1] / 'src' / 'inspan'


class ModuleBoundaryTests(unittest.TestCase):
    def test_no_module_imports_another_modules_private_name(self):
        found = []
        for path in sorted(PACKAGE.rglob('*.py')):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.ImportFrom) and node.level:
                    names = [a.name for a in node.names if a.name.startswith('_') and not a.name.startswith('__')]
                    if names:
                        found.append(f'{path.relative_to(PACKAGE)}:{node.lineno} {node.module} {names}')
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
