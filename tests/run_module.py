"""Run a module of the source checkout's inspan package in a child process.

Usage: python tests/run_module.py inspan[.module] [args...]

Child processes cannot see the test runner's sys.path, and the package uses relative
imports, so its files cannot be executed as plain scripts. This puts src/ on the path
for this process only (never PYTHONPATH, so an installed inspan under test stays installed).
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import runpy
import sys

module = sys.argv.pop(1)
runpy.run_module(module, run_name='__main__', alter_sys=True)
