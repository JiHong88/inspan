"""Test a wheel in a fresh venv outside the source checkout.

Without an input, build a wheel from a temporary source copy. `--wheel PATH` or `--dist-dir DIR`
checks an existing wheel without rebuilding it, so CI and publication can use the same artifact.

`--upgrade-from REF` also installs the wheel of a Git ref (for example `origin/main` or a release tag),
writes a project with it, upgrades in place to this checkout's wheel and checks that the project still
opens, validates and accepts a change. Files the wheel would carry that Git does not track are only warned about
(`check_tracked.py`). No publishing or global installation. Requires network access for the build
backend and declared dependencies unless they are already in pip's cache.
"""
import argparse
import ast
import hashlib
import json
import os
import re
import runpy
from email.parser import BytesParser
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import venv
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_tracked  # noqa: E402

# Modules whose CLI journeys rerun against the installed wheel (INSPAN_TEST_CLI); `wheel_journeys` picks the tests.
JOURNEY_MODULES = ('test_cli.py', 'test_cli_encoding.py', 'test_agent_adapter.py', 'test_init_adapter.py', 'test_git_cli.py',
                   'test_intake_cli.py', 'test_portable_adapters.py', 'test_render_cli.py', 'test_report_renderer.py')
# What a test uses to start the CLI as a subprocess (tests/test_cli.py): the `CLI` command and its helpers.
CLI_NAMES = frozenset({'CLI', 'execute', 'init_unbound'})


def wheel_journeys(path):
    """`Class.test` ids of the module at `path` that start the CLI as a subprocess, so INSPAN_TEST_CLI points them at
    the installed wheel.

    A test is selected when its body, its class's `setUp`/`setUpClass`, or a helper they reach (a module function
    by name, a method of the class or of an in-module base by `self.`/`cls.` attribute) names one of CLI_NAMES. Other
    tests import the checkout in process, so rerunning them tests nothing new. Inherited tests are listed under
    each class that runs them. Over-selection is harmless; a name collision only adds tests.
    """
    tree = ast.parse(path.read_text(encoding='utf-8'))
    classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
    functions = {node.name: [node] for node in tree.body if isinstance(node, ast.FunctionDef)}

    def methods(name, seen=()):
        found = {}
        if name not in classes or name in seen:
            return found
        for base in classes[name].bases:
            if isinstance(base, ast.Name):
                for method, defs in methods(base.id, (*seen, name)).items():
                    found.setdefault(method, []).extend(defs)
        for node in classes[name].body:
            if isinstance(node, ast.FunctionDef):
                found.setdefault(node.name, []).insert(0, node)
        return found

    def runs_cli(node, scope, seen):
        for child in ast.walk(node):
            if isinstance(child, ast.Name):
                if child.id in CLI_NAMES:
                    return True
                targets = functions.get(child.id, [])
            elif isinstance(child, ast.Attribute):
                if child.attr in CLI_NAMES:
                    return True
                targets = scope.get(child.attr, [])
            else:
                continue
            for target in targets:
                if target not in seen and runs_cli(target, scope, seen | {target}):
                    return True
        return False

    selected = []
    for name in classes:
        scope = methods(name)
        fixture = any(runs_cli(node, scope, {node}) for hook in ('setUp', 'setUpClass') for node in scope.get(hook, []))
        selected.extend(f'{name}.{method}' for method, defs in scope.items()
                        if method.startswith('test') and (fixture or runs_cli(defs[0], scope, {defs[0]})))
    return selected


def gui_smoke(inspan, work, env):
    """Initialize both adapters, then serve the wheel's GUI and read /api/project."""
    project = work / 'gui-project'
    project.mkdir()
    subprocess.run([str(inspan), 'init', str(project), '--adapter', 'both'],
                   cwd=work, env=env, check=True, capture_output=True, timeout=120)
    for command in (['validate'], ['adapter', 'status', 'codex'], ['adapter', 'status', 'claude']):
        subprocess.run([str(inspan), *command, '--project', str(project)],
                       cwd=work, env=env, check=True, capture_output=True, timeout=120)
    server = subprocess.Popen([str(inspan), 'gui', '--project', str(project), '--port', '0', '--no-browser'],
                              cwd=work, env=env, stderr=subprocess.PIPE, text=True, encoding='utf-8')
    try:
        line = server.stderr.readline()
        match = re.search(r'http://127\.0\.0\.1:\d+/', line)
        if not match:
            raise RuntimeError(f'inspan gui did not print its URL: {line!r}')
        url = match.group(0)
        with urllib.request.urlopen(url, timeout=30) as response:
            page = response.read().decode('utf-8')
        token = re.search(r'name="inspan-token" content="([^"]+)"', page).group(1)
        request = urllib.request.Request(url + 'api/project', headers={'X-Inspan-Token': token})
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read())
        if payload['result']['counts']['nodes'] != 0 or payload['result']['validation']['status'] != 'passed':
            raise RuntimeError(f'unexpected GUI project payload: {payload}')
        with urllib.request.urlopen(url + 'focus.mjs', timeout=30) as response:
            if b'export class FocusScreen' not in response.read():
                raise RuntimeError('the Connections screen module was not served')
    finally:
        server.terminate()
        server.wait(timeout=30)


def gui_data_files(gui):
    """(path below inspan/gui, file) of every GUI data file of a checkout that the wheel must carry.

    Python modules are compared with the package sources and the node tests stay in the checkout. A bytecode
    cache (`__pycache__`, `*.pyc`) is no part of a distribution: an import of `inspan.gui` or a `compileall`
    of any Python version leaves one beside `__init__.py`, and the build leaves it out of the wheel.
    """
    for path in sorted(gui.rglob('*')):
        relative = path.relative_to(gui)
        if (not path.is_file() or path.suffix in ('.py', '.pyc') or '__pycache__' in relative.parts
                or relative.as_posix().startswith('static/tests/')):
            continue
        yield relative.as_posix(), path


def build_wheel(source_root, work, name, run):
    """Wheel of `source_root` (the checkout, or an extracted Git ref) built outside it."""
    source = work / f'{name}-source'
    source.mkdir()
    for folder in ('src', 'schemas', 'agents', 'adapters', 'docs'):
        shutil.copytree(source_root / folder, source / folder,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    for file in ('pyproject.toml', 'README.md', 'LICENSE'):
        shutil.copy2(source_root / file, source / file)
    if (source_root / 'MANIFEST.in').is_file():
        shutil.copy2(source_root / 'MANIFEST.in', source / 'MANIFEST.in')
    wheels = work / f'{name}-wheels'
    run([sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--wheel-dir', wheels, source], work)
    wheel, = wheels.glob('*.whl')
    return wheel


def upgrade_check(ref, wheel, work, env, run):
    """Old wheel → project with a journaled change → upgrade in place → the project keeps working."""
    old_root = work / 'old-ref'
    old_root.mkdir()
    archive = subprocess.run(['git', 'archive', '--format=tar', ref], cwd=ROOT, check=True, capture_output=True).stdout
    subprocess.run(['tar', '-x', '-C', str(old_root)], input=archive, check=True)
    old_wheel = build_wheel(old_root, work, 'old', run)
    environment = work / 'upgrade-venv'
    venv.EnvBuilder(with_pip=True).create(environment)
    binary = environment / ('Scripts' if os.name == 'nt' else 'bin')
    python = binary / ('python.exe' if os.name == 'nt' else 'python')
    inspan = binary / ('inspan.exe' if os.name == 'nt' else 'inspan')
    project = work / 'upgrade-project'
    run([python, '-m', 'pip', 'install', old_wheel], work)
    project.mkdir()
    run([inspan, 'init', project], work, capture_output=True)
    proposal = work / 'upgrade.proposal.json'

    def change(name, title):
        proposal.write_text(json.dumps({
            'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': f'prop_{name}', 'status': 'ready', 'summary': title,
            'questions': [], 'assumptions': [], 'operations': [{
                'opId': f'op_{name}', 'action': 'create_node', 'tempId': f'tmp:{name}', 'reason': title,
                'basis': 'user_explicit', 'node': {'layer': 'L0', 'type': 'goal', 'title': title, 'content': {'description': title}}}]}),
            encoding='utf-8')
        prepared, approval = work / f'{name}.prepared.json', work / f'{name}.approval.json'
        steps = (['--project', project, 'compile', proposal, '--out', work / f'{name}.plan.json'],
                 ['--project', project, 'prepare', work / f'{name}.plan.json', '--out', prepared],
                 ['approve', prepared, '--by', 'distribution-check', '--non-interactive', '--out', approval],
                 ['--project', project, 'apply', prepared, '--approval', approval])
        for step in steps:
            run([inspan, *step], work, capture_output=True)

    change('before', 'Written before the upgrade')
    old_version = run([inspan, '--version'], work, capture_output=True, text=True).stdout.strip()
    run([python, '-m', 'pip', 'install', '--force-reinstall', '--no-deps', wheel], work)
    new_version = run([inspan, '--version'], work, capture_output=True, text=True).stdout.strip()
    for command in (['validate'], ['repair', '--check'], ['log', '--limit', '1']):
        run([inspan, '--project', project, *command], work, capture_output=True)
    change('after', 'Written after the upgrade')
    return {'from': ref, 'fromVersion': old_version, 'toVersion': new_version, 'status': 'passed'}


def select_wheel(wheel=None, dist_dir=None):
    """Resolve an explicit artifact before changing the subprocess working directory."""
    if dist_dir is not None:
        if not dist_dir.is_dir():
            raise ValueError(f'Distribution directory does not exist: {dist_dir}')
        wheels = sorted(dist_dir.glob('*.whl'))
        if len(wheels) != 1:
            raise ValueError(f'Expected exactly one wheel in {dist_dir}, found {len(wheels)}')
        wheel = wheels[0]
    if wheel is not None:
        if wheel.suffix != '.whl' or not wheel.is_file():
            raise ValueError(f'Wheel must be an existing .whl file: {wheel}')
        return wheel.resolve()
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description='Test a wheel in a fresh venv outside the source checkout.')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--wheel', type=Path, help='verify this wheel without rebuilding it')
    source.add_argument('--dist-dir', type=Path, help='verify the only wheel in this directory without rebuilding it')
    parser.add_argument('--upgrade-from', metavar='GIT_REF', help='also upgrade a project written by the wheel of this ref')
    arguments = parser.parse_args(argv)
    try:
        supplied_wheel = select_wheel(arguments.wheel, arguments.dist_dir)
    except ValueError as error:
        parser.error(str(error))
    upgrade_from = arguments.upgrade_from
    package_version = runpy.run_path(str(ROOT / 'src/inspan/__init__.py'))['__version__']
    check_tracked.check(ROOT)
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    env.pop('INSPAN_TEST_CLI', None)

    def run(command, cwd, **kwargs):
        return subprocess.run(list(map(str, command)), cwd=cwd, env=env, check=True,
                              timeout=600, **kwargs)

    with tempfile.TemporaryDirectory(prefix='inspan-wheel-check-') as directory:
        work = Path(directory).resolve()
        wheel = supplied_wheel if supplied_wheel is not None else build_wheel(ROOT, work, 'current', run)
        # Source and distribution must carry exactly the same code/contracts.
        resources = 0
        with zipfile.ZipFile(wheel) as archive:
            metadata_path, = (name for name in archive.namelist() if name.endswith('.dist-info/METADATA'))
            metadata = BytesParser().parsebytes(archive.read(metadata_path), headersonly=True)
            if metadata.get('Version') != package_version:
                raise RuntimeError(f'wheel version differs from inspan.__version__: {metadata.get("Version")} != {package_version}')
            if metadata.get('License-Expression') != 'MIT' or metadata.get_all('License-File') != ['LICENSE']:
                raise RuntimeError('wheel MIT license metadata is missing or incorrect')
            license_path = metadata_path.rsplit('/', 1)[0] + '/licenses/LICENSE'
            if archive.read(license_path) != (ROOT / 'LICENSE').read_bytes():
                raise RuntimeError('wheel license text differs from LICENSE')
            for folder, pattern in (('src/inspan', '*.py'), ('schemas', '*.json'),
                                    ('agents', '*.md'), ('adapters', '*.md'), ('docs', '*.md')):
                for path in (ROOT / folder).rglob(pattern):
                    relative = path.relative_to(ROOT / folder).as_posix()
                    entry = (f'inspan/{relative}' if folder == 'src/inspan'
                             else f'inspan/{folder}/{relative}')
                    if archive.read(entry) != path.read_bytes():
                        raise RuntimeError(f'wheel content differs: {entry}')
                    resources += 1
            # GUI data files ship inside inspan/gui; its node tests stay in the checkout.
            for relative, path in gui_data_files(ROOT / 'src/inspan/gui'):
                if archive.read(f'inspan/gui/{relative}') != path.read_bytes():
                    raise RuntimeError(f'wheel content differs: inspan/gui/{relative}')
                resources += 1
            # One importable package: no top-level agents/, docs/, schemas/ or adapters/ that
            # would shadow same-named PyPI packages, and no __init__.py in the data folders.
            tops = {name.split('/', 1)[0] for name in archive.namelist()}
            if tops - {'inspan', metadata_path.split('/', 1)[0]}:
                raise RuntimeError(f'unexpected top-level wheel entries: {sorted(tops)}')
            for folder in ('schemas', 'agents', 'adapters', 'docs'):
                if f'inspan/{folder}/__init__.py' in archive.namelist():
                    raise RuntimeError(f'data folder became a package: inspan/{folder}')
        environment = work / 'venv'
        venv.EnvBuilder(with_pip=True).create(environment)
        binary = environment / ('Scripts' if os.name == 'nt' else 'bin')
        python = binary / ('python.exe' if os.name == 'nt' else 'python')
        suffix = '.exe' if os.name == 'nt' else ''
        run([python, '-m', 'pip', 'install', wheel], work)
        run([python, '-m', 'pip', 'check'], work)
        # All entrypoints import the installed package, with no checkout on sys.path.
        run([python, '-c',
             'import pathlib, sys, inspan; from importlib.metadata import version; '
             'assert pathlib.Path(inspan.__file__).is_relative_to(pathlib.Path(sys.prefix)); '
             'assert version("inspan") == inspan.__version__'], work)
        # Installed resources resolve inside the package, never in a checkout.
        run([python, '-c',
             'import pathlib, sys; from inspan.core.resources import resource_directory; '
             "assert all(resource_directory(k).is_relative_to(pathlib.Path(sys.prefix)) "
             "for k in ('schemas', 'agents', 'docs', 'adapters', 'gui'))"], work)
        # The declared dependencies must make `format: date-time` checks active, so a
        # timestamp accepted on one machine is never rejected as INVALID_CONTRACT on another.
        run([python, '-c',
             'import jsonschema, inspan.core.resources; '
             "assert 'date-time' in jsonschema.FormatChecker.checkers, 'date-time checker inactive'"], work)
        for command in ([binary / ('inspan' + suffix)], [python, '-m', 'inspan']):
            reported = run([*command, '--version'], work, capture_output=True, text=True).stdout.strip()
            if reported != f'inspan {package_version}':
                raise RuntimeError(f'CLI version differs from the wheel: {reported!r}')
            result = run([*command, 'agent', 'show', 'modeling'], work, capture_output=True)
            if not json.loads(result.stdout):
                raise RuntimeError('installed agent resources are empty')
        gui_smoke(binary / ('inspan' + suffix), work, env)
        env['INSPAN_TEST_CLI'] = str(binary / ('inspan' + suffix))
        # Only the subprocess journeys reach the wheel; in-process tests already ran against the checkout.
        for pattern in JOURNEY_MODULES:
            journeys = wheel_journeys(ROOT / 'tests' / pattern)
            if not journeys:
                raise RuntimeError(f'no CLI journeys found in tests/{pattern}')
            selection = [argument for journey in journeys for argument in ('-k', f'{Path(pattern).stem}.{journey}')]
            run([python, '-m', 'unittest', 'discover', '-s', ROOT / 'tests', '-p', pattern, '-v', *selection], work)
        upgrade = upgrade_check(upgrade_from, wheel, work, env, run) if upgrade_from else None
        print(json.dumps({'wheel': wheel.name, 'version': package_version, 'sha256': hashlib.sha256(wheel.read_bytes()).hexdigest(),
                          'matchedFiles': resources, 'license': 'MIT', 'upgrade': upgrade, 'status': 'passed'},
                         indent=2))


if __name__ == '__main__':
    main()
