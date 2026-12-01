"""Existing-project Scanner: an inventory of facts about an application, never a design.

The Scanner's Core part (docs/scanner.md). The Core lists the files of an application
folder with a role (source, test, config, doc, asset, generated, ignored) and extracts shallow,
cited facts: manifest names and dependency names, exported symbols and test-case names, file-to-file
imports, Markdown headings and the kind of each config file. Every fact names its path and, where
one exists, its line. Nothing here reads a value into a Node, guesses a layer or calls a model;
the host AI's Scanner role turns facts into a Proposal and cites them as `scan:<id>` source
references, which `check_scan_refs` verifies. The inventory is a working document outside
`.inspan`, like the bulk-input catalog, and carries no timestamps or random IDs, so scanning an
unchanged folder twice gives byte-identical output.
"""
import codecs
import json
import os
from pathlib import Path, PurePosixPath
import re
import uuid

from ..core.bulk_input import (MAX_FILE_BYTES, MAX_PATH, BulkInputError, checked_index, cut_text, glob_regex, is_text, nfc_path,
                         read_indexed_file, section_label, shown_path, whole_file_section_id)
from ..core.resources import SCHEMA_VERSION, bundled_validator, schema_messages
from ..core.file_fingerprint import FingerprintError, read_application_file, read_source_file, relative_file_path
from .git_read import GitError, git_read, repository_layout
from ..core.model_store import document_hash
from ..core.scan_refs import (CITING_ACTIONS, SCAN_REF, MAX_SHOWN_ERRORS, checked_inventory,
                              check_scan_refs, fact_label, section_files as _section_files)
from .source_scan import MAX_CONFIG_BYTES, MAX_SOURCE_BYTES, ImportContext, java_package, language_of, resolve_import, scan_source

ROLES = ('source', 'test', 'config', 'doc', 'asset', 'generated', 'ignored')
INDEXED_ROLES = ('source', 'test', 'doc')  # plus package manifests; what the bulk ledger counts
MAX_FILES = 20000
DEFAULT_MAX_FILES = 5000
FACT_NAMESPACE = uuid.UUID('5e1f3c0a-7b2d-4c91-9d4e-2a6f8b0c1d3e')
_MANAGED = frozenset({'.inspan', '.inspan.lock', '.git'})
# Pruned while walking: third-party or interpreter-owned trees that can hold more files than the
# whole limit. They are listed once, as a skipped folder, so nothing disappears silently.
THIRD_PARTY_FOLDERS = frozenset({'node_modules', 'bower_components', 'vendor', 'venv', '.venv', '__pycache__'})
GENERATED_FOLDERS = frozenset({'dist', 'build', 'out', 'target', 'coverage', '.next', '.nuxt', 'htmlcov'})
HIDDEN_FOLDERS_KEPT = frozenset({'.github'})
# Hidden folders that hold an AI harness (settings, hooks, skills, agents, rules). They stay skipped like any hidden
# folder; the inventory names each one it skipped with the --role rules that open it (`harness_hint`).
HARNESS_FOLDERS = frozenset({'.claude', '.codex', '.cursor', '.agents', '.gemini', '.windsurf', '.continue', '.roo',
                             '.kiro', '.junie', '.clinerules', '.aider'})
# `.env` and `.env.<anything>` hold secrets and stay skipped even when a rule names them; templates are not secrets.
_SECRET_ENV = re.compile(r'^\.env(?:\..*)?$', re.IGNORECASE)
_ENV_TEMPLATES = ('.example', '.sample', '.template')
LOCKFILES = frozenset({'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'poetry.lock', 'uv.lock', 'pipfile.lock',
                       'cargo.lock', 'go.sum', 'gemfile.lock', 'composer.lock'})
TEST_FOLDERS = frozenset({'test', 'tests', '__tests__', 'spec', 'specs', 'e2e', 'cypress'})
DOC_FOLDERS = frozenset({'doc', 'docs', 'documentation'})
DOC_EXTENSIONS = frozenset({'.md', '.markdown', '.rst', '.txt', '.adoc'})
# Folders of database migrations: history of the schema, not what the code uses now. A two-part entry names a
# folder inside another (alembic/versions). Only the design-lag live corpus (code/design_lag) reads it.
MIGRATION_FOLDERS = frozenset({'migration', 'migrations', 'migrate', 'flyway', 'liquibase', 'alembic/versions'})


def in_migration_folder(path):
    """Whether a folder of `path` (or two consecutive ones) is a MIGRATION_FOLDERS entry."""
    parts = [part.casefold() for part in PurePosixPath(path).parts[:-1]]
    return any(part in MIGRATION_FOLDERS for part in parts) \
        or any(f'{a}/{b}' in MIGRATION_FOLDERS for a, b in zip(parts, parts[1:]))
OTHER_LANGUAGES = {'.go': 'go', '.rs': 'rust', '.java': 'java', '.kt': 'kotlin', '.kts': 'kotlin', '.rb': 'ruby',
                   '.php': 'php', '.cs': 'csharp', '.c': 'c', '.h': 'c', '.cc': 'cpp', '.cpp': 'cpp', '.hpp': 'cpp',
                   '.swift': 'swift', '.m': 'objective-c', '.scala': 'scala', '.vue': 'vue', '.svelte': 'svelte',
                   '.html': 'html', '.htm': 'html', '.css': 'css', '.scss': 'scss', '.sass': 'sass', '.less': 'less',
                   '.sql': 'sql', '.sh': 'shell', '.bash': 'shell', '.ps1': 'powershell', '.bat': 'batch'}
# Config files by exact name (case-insensitive) or by a name pattern; the kind is a coarse label.
CONFIG_NAMES = {
    'package.json': 'package_manager', 'pyproject.toml': 'package_manager', 'setup.py': 'package_manager',
    'setup.cfg': 'package_manager', 'pipfile': 'package_manager', 'cargo.toml': 'package_manager',
    'go.mod': 'package_manager', 'pom.xml': 'package_manager', 'gemfile': 'package_manager',
    'composer.json': 'package_manager', 'libs.versions.toml': 'package_manager',
    'tsconfig.json': 'types', 'jsconfig.json': 'types', 'tox.ini': 'test', 'pytest.ini': 'test',
    'dockerfile': 'container', 'makefile': 'build', '.editorconfig': 'editor', '.gitlab-ci.yml': 'ci',
    'jenkinsfile': 'ci', '.pre-commit-config.yaml': 'lint', '.flake8': 'lint', '.pylintrc': 'lint', 'ruff.toml': 'lint',
    'gradle.properties': 'build', 'gradle-wrapper.properties': 'build', 'gradlew': 'build', 'gradlew.bat': 'build',
    'mvnw': 'build', 'mvnw.cmd': 'build', 'maven-wrapper.properties': 'build', 'eas.json': 'build',
    'app.json': 'app', '.terraform.lock.hcl': 'infra',
}
CONFIG_PATTERNS = (
    (re.compile(r'^requirements[\w.-]*\.txt$'), 'package_manager'),
    (re.compile(r'^tsconfig\.[\w.-]+\.json$'), 'types'),
    (re.compile(r'^(vite|webpack|rollup|esbuild|babel|tsup|postcss|tailwind|next|nuxt|svelte|astro|metro|remix|rspack)'
                r'\.config\.\w+$'), 'build'),
    (re.compile(r'^build\.gradle(\.kts)?$'), 'package_manager'),
    (re.compile(r'^[\w.-]+\.gradle(\.kts)?$'), 'build'),  # settings.gradle and other Gradle scripts
    (re.compile(r'^(jest|vitest|playwright|karma|cypress)\.config\.\w+$'), 'test'),
    (re.compile(r'^(eslint\.config\.\w+|\.eslintrc(\.\w+)?|\.prettierrc(\.\w+)?|\.babelrc(\.\w+)?|\.stylelintrc(\.\w+)?)$'), 'lint'),
    (re.compile(r'^((commitlint|prettier|stylelint|lint-staged)\.config\.\w+|\.(commitlintrc|lintstagedrc)(\.\w+)?)$'), 'lint'),
    (re.compile(r'^dockerfile(\.\w+)?$'), 'container'),
    (re.compile(r'^[\w.-]+\.dockerfile$'), 'container'),
    (re.compile(r'^(docker-)?compose(\.[\w-]+)?\.ya?ml$'), 'container'),
    (re.compile(r'^[\w.-]+\.(tf|tfvars)(\.json)?$'), 'infra'),  # Terraform
    # Settings an application reads at start: Spring profiles, logging, Expo app config.
    (re.compile(r'^(application|bootstrap)(-[\w.-]+)?\.(ya?ml|properties)$'), 'app'),
    (re.compile(r'^(logback|log4j2?)(-[\w.-]+)?\.(xml|properties|ya?ml|json)$'), 'app'),
    (re.compile(r'^app\.config\.\w+$'), 'app'),
)
GENERATED_MARKERS = ('.gen.', '.generated.')  # routeTree.gen.ts, schema.generated.graphql
_PY_REQUIREMENT = re.compile(r'^\s*([A-Za-z0-9][A-Za-z0-9._-]*)')


def parse_role_rule(text):
    """`<glob>=<role>` as typed on the command line."""
    if not isinstance(text, str) or '=' not in text:
        raise BulkInputError('INVALID_RULE', 'write a role rule as <glob>=<' + '|'.join(ROLES) + '>')
    pattern, _, role = text.rpartition('=')
    if role not in ROLES:
        raise BulkInputError('INVALID_RULE', f'unknown role {role!r}; use one of {", ".join(ROLES)}')
    return {'pattern': _checked_pattern(pattern), 'role': role}


def _checked_pattern(pattern):
    glob_regex(pattern)
    if '' in pattern.split('/'):
        raise BulkInputError('INVALID_RULE', f'role rule pattern {pattern!r} has an empty segment (a trailing / or //); '
                                             'write a folder as frontend/**')
    return nfc_path(pattern)


def _hidden_rule(rule):
    """A rule opens hidden entries only through a literal segment starting with a dot (mobile/.maestro/**,
    **/.env.example), and only when its role keeps what it opens: an `ignored` rule never opens anything."""
    return rule['role'] != 'ignored' and any(part.startswith('.') for part in rule['pattern'].split('/'))


def _is_secret_env(name):
    lowered = name.casefold()
    return bool(_SECRET_ENV.match(lowered)) and not lowered.endswith(_ENV_TEMPLATES)


def _names_folder(pattern, path, dotted):
    """True when `pattern` names the folder `path` with a segment of its own (never `**`) and continues below
    it, so a file under the folder can match. With `dotted`, that segment must start with a dot."""
    def walk(segments, parts):
        if not segments:
            return False
        segment = segments[0]
        if segment == '**':
            return walk(segments[1:], parts) or (len(parts) > 1 and walk(segments, parts[1:]))
        if '**' in segment or not glob_regex(segment).match(parts[0]):
            return False
        if len(parts) == 1:
            return len(segments) > 1 and (not dotted or segment.startswith('.'))
        return walk(segments[1:], parts[1:])
    return walk(pattern.split('/'), path.split('/'))


def _config_kind(name):
    lowered = name.casefold()
    if lowered in CONFIG_NAMES:
        return CONFIG_NAMES[lowered]
    for pattern, kind in CONFIG_PATTERNS:
        if pattern.match(lowered):
            return kind
    return None


def _is_test_path(path):
    parts = PurePosixPath(path).parts
    name = parts[-1].casefold()
    stem = name.rsplit('.', 1)[0]
    if any(part.casefold() in TEST_FOLDERS for part in parts[:-1]):
        return language_of(path) is not None or PurePosixPath(path).suffix.casefold() in OTHER_LANGUAGES
    return (name.startswith('test_') and name.endswith('.py')) or name.endswith('_test.py') or name == 'conftest.py' \
        or '.test.' in name or '.spec.' in name or stem.endswith('_spec') and name.endswith('.rb')


def _language(path):
    return language_of(path) or OTHER_LANGUAGES.get(PurePosixPath(path).suffix.casefold())


def conventional_role(path):
    """(role, configKind or None) from the path alone; the only knowledge is naming conventions."""
    parts = PurePosixPath(path).parts
    name = parts[-1]
    lowered = name.casefold()
    suffix = PurePosixPath(name).suffix.casefold()
    if any(part.casefold() in GENERATED_FOLDERS for part in parts[:-1]) or lowered in LOCKFILES \
            or lowered.endswith(('.min.js', '.min.css', '.map', '.pyc')) or any(mark in lowered for mark in GENERATED_MARKERS):
        return 'generated', None
    kind = _config_kind(name)
    if kind is not None:
        return 'config', kind
    if len(parts) > 2 and parts[0] == '.github' and parts[1] == 'workflows' and suffix in ('.yml', '.yaml'):
        return 'config', 'ci'
    if _is_test_path(path):
        return 'test', None
    if suffix in DOC_EXTENSIONS or (suffix in ('.html', '.htm') and any(part.casefold() in DOC_FOLDERS for part in parts[:-1])):
        return 'doc', None
    if _language(path) is not None:
        return 'source', None
    return 'asset', None


def hidden_folder(name):
    """A folder the inventory skips as hidden: managed data, or a dot folder other than `.github`."""
    lowered = name.casefold()
    return lowered in _MANAGED or (name.startswith('.') and lowered not in HIDDEN_FOLDERS_KEPT)


def hidden_file(name):
    """A file the inventory skips as hidden: managed data, or a dotfile that names no known config.
    `.env` and `.env.*` (secret values by convention) are always hidden; without a `--role` rule
    that opts it in, `.env.example` and other unknown dotfiles are hidden too."""
    lowered = name.casefold()
    return lowered in _MANAGED or _is_secret_env(name) or (name.startswith('.') and _config_kind(name) is None)


def hidden_path(path, opened=frozenset()):
    """True when the inventory would skip this relative POSIX path as hidden (one rule for scan,
    drift and implementation-check).

    `--role` rules that open a hidden folder are not stored, so drift and implementation-check pass
    `opened` instead (`opened_folders` of the registered Artifact paths): a file directly in a hidden
    folder that already holds a registered Artifact is not hidden, unless its own name is (`.env`,
    unknown dotfiles). Managed folders are never opened."""
    parts = PurePosixPath(path).parts
    if not parts or hidden_file(parts[-1]) or any(part.casefold() in _MANAGED for part in parts[:-1]):
        return bool(parts)
    if not any(hidden_folder(part) for part in parts[:-1]):
        return False
    return PurePosixPath(path).parent.as_posix() not in opened


def opened_folders(paths):
    """Hidden folders that hold one of `paths` (registered Artifacts): what `hidden_path` treats as opened."""
    return frozenset(PurePosixPath(path).parent.as_posix() for path in paths
                     if any(hidden_folder(part) for part in PurePosixPath(path).parts[:-1]))


def _walk(root, hidden_patterns=()):
    """(relative POSIX path, size) of regular files; skipped entries with a reason. Hidden entries are
    skipped except `.github`, dotfiles that name a known config and what a `--role` rule names through a
    dotted segment (`hidden_patterns`): such a rule opens a hidden folder it names, and inside a hidden
    folder only the files a rule matches are listed. Managed folders, third-party trees and `.env` /
    `.env.*` secrets (templates such as `.env.example` aside) are always skipped."""
    skipped, files = [], []
    hidden_regexes = [glob_regex(pattern) for pattern in hidden_patterns]

    def failed(error):
        where = Path(error.filename or root)
        if where == root:
            raise BulkInputError('FOLDER_MISSING', f'cannot read folder: {root}')
        skipped.append({'path': where.relative_to(root).as_posix(), 'reason': 'unreadable'})

    for current, dirs, names in os.walk(root, onerror=failed, followlinks=False):
        base = Path(current)
        relative = base.relative_to(root).as_posix()
        prefix = '' if relative == '.' else relative + '/'
        inside_hidden = relative != '.' and any(part.startswith('.') and part.casefold() not in HIDDEN_FOLDERS_KEPT
                                                for part in relative.split('/'))
        kept = []
        for name in sorted(dirs):
            lowered = name.casefold()
            if lowered in THIRD_PARTY_FOLDERS:
                skipped.append({'path': prefix + name, 'reason': 'third_party'})
            elif lowered in _MANAGED or (name.startswith('.') and lowered not in HIDDEN_FOLDERS_KEPT
                                         and not any(_names_folder(p, nfc_path(prefix + name), True) for p in hidden_patterns)):
                skipped.append({'path': prefix + name, 'reason': 'hidden'})
            elif (base / name).is_symlink():
                skipped.append({'path': prefix + name, 'reason': 'symlink'})
            else:
                kept.append(name)
        dirs[:] = kept
        for name in sorted(names):
            path = prefix + name
            if name.casefold() in _MANAGED or _is_secret_env(name) \
                    or ((inside_hidden or (name.startswith('.') and _config_kind(name) is None))
                        and not any(regex.match(nfc_path(path)) for regex in hidden_regexes)):
                skipped.append({'path': path, 'reason': 'hidden'})
                continue
            try:
                info = os.lstat(base / name)
            except OSError:
                skipped.append({'path': path, 'reason': 'unreadable'})
                continue
            if os.path.islink(base / name):
                skipped.append({'path': path, 'reason': 'symlink'})
            elif not os.path.isfile(base / name):
                skipped.append({'path': path, 'reason': 'not_regular'})
            else:
                files.append((path, info.st_size))
    return files, skipped


def _git_files(root):
    """(paths Git tracks or would track (untracked, not ignored) below root, None, repository layout), or
    (None, reason, None)."""
    try:
        layout = repository_layout(root)
    except GitError as error:
        return None, error.code, None
    try:
        raw = git_read(root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard').stdout
    except GitError as error:
        return None, error.code, None
    return {nfc_path(os.fsdecode(entry)) for entry in raw.split(b'\0') if entry}, None, layout


def _git_warnings(root, layout, files, skipped):
    """Loud lines when Git hides the application: a nested repository (a folder with its own `.git`, which the
    repository of `root` does not look into) whose files are all listed as `ignored`, and an inventory in which Git
    ignores every file (the folder sits inside an enclosing repository that ignores it, or only nested repositories
    hold files). Each names the cause and the fix; nothing is changed."""
    if layout is None:
        return []
    nested = sorted(PurePosixPath(item['path']).parent.as_posix() for item in skipped
                    if item['reason'] == 'hidden' and '/' in item['path'] and PurePosixPath(item['path']).name.casefold() == '.git')
    by_git = [entry for entry in files if entry['role'] == 'ignored' and entry['roleBy'] == 'git']
    warnings = []
    inside = 0
    for folder in nested:
        count = sum(entry['path'].startswith(folder + '/') for entry in by_git)
        inside += count
        if count:
            warnings.append(f'{folder}/ is a separate Git repository (it has its own .git): the repository of {root} does not '
                            f'look into it, so its {count} files are listed as ignored. Scan it on its own: '
                            f'inspan scan inventory {root / folder} --out <inventory>')
    if files and len(by_git) == len(files):
        project_path = layout.get('projectPath')
        top = layout.get('repo')
        if inside == len(by_git):
            cause = 'they all belong to the nested repositories named above'
        elif project_path in (None, '', '.'):
            cause = f'the .gitignore or info/exclude of the repository at {top} ignores them'
        else:
            cause = (f'{root} is the folder {project_path}/ inside the repository at {top}, whose .gitignore or '
                     'info/exclude ignores it')
        warnings.append(f'Git ignores every one of the {len(files)} files below {root}: {cause}. Nothing would be '
                        'indexed or registered. Scan the application from its own repository (a folder with its own '
                        '.git), or remove the ignore rule; --role <glob>=<role> rules also override the Git result.')
    return warnings


def harness_hint(path, folder=True):
    """The --role rules that open a skipped AI harness folder (`HARNESS_FOLDERS`): every file as config, its
    Markdown instructions as doc, local settings (often secrets) left out. A harness entry that is one file (Cline
    also reads a single `.clinerules` file) opens with one rule. `scan index --include-config` then indexes the config
    files as reference."""
    if not folder:
        return f"--role '{path}=config'"
    return (f"--role '{path}/**=config' --role '{path}/**/*.md=doc' --role '{path}/**/*.local.*=ignored'")


MAX_HARNESS_WARNINGS = 3


def harness_skipped(root, skipped):
    """[(path, folder)] of the hidden AI harness entries in `skipped`: `folder` is False for one that is a file under
    `root` (a folder when `root` cannot be read, as for an inventory moved from where it was made)."""
    return [(item['path'], not (Path(root) / item['path']).is_file()) for item in skipped if item['reason'] == 'hidden'
            and PurePosixPath(item['path']).name.casefold() in HARNESS_FOLDERS]


def _harness_warnings(root, skipped):
    """One line per hidden AI harness folder or file the walk skipped, with the rules that open it; past
    MAX_HARNESS_WARNINGS entries, one line that counts them (`inspan scan status` lists each in `harness`)."""
    found = harness_skipped(root, skipped)
    if len(found) > MAX_HARNESS_WARNINGS:
        return [f'{len(found)} hidden AI harness folders were skipped (first: {", ".join(path for path, _ in found[:3])}); '
                'inspan scan status lists each with the --role rules that open it (harness)']
    return [f'hidden AI harness {"folder" if folder else "file"} {path}{"/" if folder else ""} was skipped; to inventory '
            f'it: {harness_hint(path, folder)}, then inspan scan index --include-config' for path, folder in found]


def _fact_id(key, seen):
    base = 'sf_' + uuid.uuid5(FACT_NAMESPACE, key).hex[:16]
    seen[base] = seen.get(base, 0) + 1
    return base if seen[base] == 1 else f'{base}.{seen[base]}'


def _requirement_name(text):
    match = _PY_REQUIREMENT.match(text)
    return match.group(1) if match else None


def _toml_project(text):
    """`[project]` name, version, requires-python, dependencies and script names from pyproject text.

    Uses tomllib when the interpreter has it (3.11+); otherwise a line-level fallback that reads only
    these fields. Either way the result is the same shape, and a file neither can read gives None."""
    try:
        import tomllib
    except ImportError:  # Python 3.10
        tomllib = None
    if tomllib is not None:
        try:
            data = tomllib.loads(text)
        except (tomllib.TOMLDecodeError, ValueError):
            return None
        project = data.get('project') if isinstance(data.get('project'), dict) else {}
        scripts = project.get('scripts') if isinstance(project.get('scripts'), dict) else {}
        deps = project.get('dependencies') if isinstance(project.get('dependencies'), list) else []
        return {'name': project.get('name') if isinstance(project.get('name'), str) else None,
                'version': project.get('version') if isinstance(project.get('version'), str) else None,
                'runtime': project.get('requires-python') if isinstance(project.get('requires-python'), str) else None,
                'dependencies': [d for d in deps if isinstance(d, str)], 'scripts': sorted(scripts)}
    quoted = re.compile(r'"([^"]*)"|\'([^\']*)\'')
    result = {'name': None, 'version': None, 'runtime': None, 'dependencies': [], 'scripts': []}
    section, collecting = None, False
    for line in text.splitlines():
        stripped = line.split('#', 1)[0].strip()
        if collecting:
            result['dependencies'] += [a or b for a, b in quoted.findall(stripped)]
            collecting = ']' not in stripped
            continue
        if stripped.startswith('['):
            section = stripped.strip('[]').strip()
            continue
        if section == 'project.scripts' and '=' in stripped:
            result['scripts'].append(stripped.split('=', 1)[0].strip().strip('"\''))
        elif section == 'project' and '=' in stripped:
            key, _, value = (part.strip() for part in stripped.partition('='))
            if key == 'dependencies':
                result['dependencies'] += [a or b for a, b in quoted.findall(value)]
                collecting = ']' not in value
            elif key in ('name', 'version', 'requires-python') and value[:1] in '"\'':
                result[{'name': 'name', 'version': 'version', 'requires-python': 'runtime'}[key]] = value.strip('"\'')
    result['scripts'].sort()
    return result


_GRADLE_BLOCK = re.compile(r'^\s*(plugins|dependencies)\s*\{')
_GRADLE_PLUGIN = re.compile(r'''^\s*id\s*\(?\s*["']([\w.-]+)["']\s*\)?(?:\s*version\s*\(?\s*["']([^"']+)["'])?''')
_GRADLE_KOTLIN_PLUGIN = re.compile(r'''^\s*kotlin\s*\(\s*["']([\w.-]+)["']\s*\)(?:\s*version\s*\(?\s*["']([^"']+)["'])?''')
_GRADLE_BACKTICK_PLUGIN = re.compile(r'^\s*`([\w.-]+)`\s*$')
_GRADLE_APPLY = re.compile(r'''^\s*apply\s*\(?\s*plugin\s*[:=]\s*["']([\w.-]+)["']''')
_GRADLE_DEPENDENCY = re.compile(r'''^\s*([A-Za-z]\w*)\s*\(?\s*(?:(?:platform|enforcedPlatform)\s*\(\s*)?["']([^"'\s:]+:[^"'\s]+)["']''')
_GRADLE_MAP_DEPENDENCY = re.compile(r'''^\s*([A-Za-z]\w*)\s*\(?\s*group\s*[:=]\s*["']([^"']+)["']\s*,\s*name\s*[:=]\s*["']([^"']+)["']'''
                                    r'''(?:\s*,\s*version\s*[:=]\s*["']([^"']+)["'])?''')
_GRADLE_VERSION = re.compile(r'''^version\s*=\s*["']([^"']+)["']''')
_GRADLE_ROOT_NAME = re.compile(r'''^\s*rootProject\.name\s*=\s*["']([^"']+)["']''')
_GRADLE_JAVA = (re.compile(r'JavaLanguageVersion\.of\(\s*(\d+)\s*\)'), re.compile(r'jvmToolchain\(\s*(\d+)\s*\)'),
                re.compile(r'''\b(?:source|target)Compatibility\s*=\s*(?:JavaVersion\.VERSION_|["'])(\d+(?:[._]\d+)?)'''))


def _gradle_facts(text):
    """[(field, value, line)] of a Gradle script, read line by line: plugin ids (with versions), dependency
    coordinates, the project version and name, and the Java version. No expression is evaluated."""
    fields, block, depth = [], None, 0
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if line.startswith(('//', '/*', '*')):
            continue
        opened = _GRADLE_BLOCK.match(line)
        if block is None and opened:
            block, block_depth = opened.group(1), depth
        elif block == 'plugins':
            match = _GRADLE_PLUGIN.match(line) or _GRADLE_KOTLIN_PLUGIN.match(line)
            if match:
                plugin = match.group(1) if _GRADLE_PLUGIN.match(line) else 'org.jetbrains.kotlin.' + match.group(1)
                fields.append(('plugin', f'{plugin} {match.group(2)}' if match.group(2) else plugin, number))
            elif _GRADLE_BACKTICK_PLUGIN.match(line):
                fields.append(('plugin', _GRADLE_BACKTICK_PLUGIN.match(line).group(1), number))
        elif block == 'dependencies':
            match = _GRADLE_DEPENDENCY.match(line)
            mapped = _GRADLE_MAP_DEPENDENCY.match(line)
            if match or mapped:
                configuration = (match or mapped).group(1)
                value = match.group(2) if match else ':'.join(part for part in mapped.groups()[1:] if part)
                fields.append(('devDependency' if configuration.startswith('test') else 'dependency', value, number))
        if block is None:
            applied = _GRADLE_APPLY.match(line)
            if applied:
                fields.append(('plugin', applied.group(1), number))
            if depth == 0 and _GRADLE_VERSION.match(line):
                fields.append(('version', _GRADLE_VERSION.match(line).group(1), number))
            if _GRADLE_ROOT_NAME.match(line):
                fields.append(('name', _GRADLE_ROOT_NAME.match(line).group(1), number))
        for pattern in _GRADLE_JAVA:
            found = pattern.search(line)
            if found:
                fields.append(('runtime', 'java ' + found.group(1).replace('_', '.'), number))
                break
        depth += line.count('{') - line.count('}')
        if block is not None and depth <= block_depth:
            block = None
    seen, unique = set(), []
    for field, value, number in fields:
        if (field, value) not in seen:
            seen.add((field, value))
            unique.append((field, value, number))
    return unique


def _manifest_facts(path, text):
    """(kind, [(field, value) or (field, value, line)]) of one manifest file, or None when it is not a
    manifest Core reads."""
    name = PurePosixPath(path).name.casefold()
    fields = []
    if re.match(r'^(build|settings)\.gradle(\.kts)?$', name):
        return 'gradle', _gradle_facts(text)
    if name == 'package.json':
        try:
            data = json.loads(text)
        except ValueError:
            return 'package.json', None
        if not isinstance(data, dict):
            return 'package.json', None
        for key, field in (('name', 'name'), ('version', 'version')):
            if isinstance(data.get(key), str):
                fields.append((field, data[key]))
        engines = data.get('engines') if isinstance(data.get('engines'), dict) else {}
        fields += [('runtime', f'{k} {v}') for k, v in sorted(engines.items()) if isinstance(v, str)]
        for key, field in (('dependencies', 'dependency'), ('devDependencies', 'devDependency'),
                           ('peerDependencies', 'dependency')):
            section = data.get(key) if isinstance(data.get(key), dict) else {}
            fields += [(field, k) for k in sorted(section)]
        scripts = data.get('scripts') if isinstance(data.get('scripts'), dict) else {}
        fields += [('script', k) for k in sorted(scripts)]
        return 'package.json', fields
    if name == 'pyproject.toml':
        project = _toml_project(text)
        if project is None:
            return 'pyproject.toml', None
        for field in ('name', 'version', 'runtime'):
            if project[field]:
                fields.append((field, project[field]))
        fields += [('dependency', dep) for dep in sorted({_requirement_name(d) for d in project['dependencies']} - {None})]
        fields += [('script', s) for s in project['scripts']]
        return 'pyproject.toml', fields
    if re.match(r'^requirements[\w.-]*\.txt$', name):
        names = set()
        for line in text.splitlines():
            stripped = line.split('#', 1)[0].strip()
            if stripped and not stripped.startswith('-'):
                found = _requirement_name(stripped)
                if found:
                    names.add(found)
        return 'requirements', [('dependency', dep) for dep in sorted(names)]
    return None


def _extract(entry, text, data, exists, facts, seen, context=None):
    """Append the facts of one text file to `facts`; return the scan state recorded on the file."""
    path = entry['path']
    if entry['role'] == 'config':
        facts.append({'id': _fact_id(f'config|{path}', seen), 'kind': 'config', 'path': path, 'line': None,
                      'configKind': entry['configKind']})
        manifest = _manifest_facts(path, text)
        if manifest is None:
            return None
        kind, fields = manifest
        if fields is None:
            return 'unreadable_manifest'
        for field, value, *line in fields:
            facts.append({'id': _fact_id(f'manifest|{path}|{field}|{value}', seen), 'kind': 'manifest', 'path': path,
                          'line': line[0] if line else None, 'manifest': kind, 'field': field, 'value': value[:1000]})
        return 'scanned'
    if entry['role'] == 'doc':
        if PurePosixPath(path).suffix.casefold() not in ('.md', '.markdown'):
            return 'not_scanned'
        for section in cut_text(text, path, entry['id'])[0]:
            if section['level']:
                facts.append({'id': _fact_id(f'heading|{path}|{section["lineStart"]}|{section["headingPath"][-1]}', seen),
                              'kind': 'heading', 'path': path, 'line': section['lineStart'], 'level': section['level'],
                              'title': section['headingPath'][-1]})
        return 'scanned'
    if entry['role'] in ('source', 'test'):
        if language_of(path) is None:
            return 'unsupported_language'
        if entry['size'] > MAX_SOURCE_BYTES:
            return 'too_large'
        scan = scan_source(path, data)
        package = {'package': scan['package']} if scan.get('package') else {}
        for symbol in scan['symbols']:
            if symbol['exported']:
                facts.append({'id': _fact_id(f'unit|{path}|{symbol["line"]}|symbol|{symbol["name"]}', seen), 'kind': 'unit',
                              'path': path, 'line': symbol['line'], 'unitKind': 'symbol', 'name': symbol['name'],
                              'form': symbol['form'], **({'default': True} if symbol.get('default') else {}), **package})
        for test in scan['tests']:
            extra = {key: test[key] for key in ('describe', 'displayName') if test.get(key)}
            facts.append({'id': _fact_id(f'unit|{path}|{test["line"]}|test|{test["name"]}', seen), 'kind': 'unit',
                          'path': path, 'line': test['line'], 'unitKind': 'test', 'name': test['name'][:1000],
                          'form': 'test', **extra, **package})
        cited = set()
        for item in scan['imports']:
            target = resolve_import(path, item['spec'], scan['language'], exists, context)
            key = target or item['spec']
            if key in cited:
                continue
            cited.add(key)
            facts.append({'id': _fact_id(f'import|{path}|{key}', seen), 'kind': 'import', 'path': path,
                          'line': item['line'], 'spec': item['spec'][:500], 'target': target})
        return 'scanned'
    return None


def _counts(files, skipped, facts):
    """Totals of the inventory. `languages` counts the files the Scanner may read: an `ignored` file
    (Git-ignored or ruled ignored) is in `roles.ignored` only, not under its language."""
    counts = {'files': len(files), 'skipped': len(skipped), 'roles': {role: 0 for role in ROLES},
              'languages': {}, 'scanned': 0, 'notScanned': 0, 'facts': {}}
    for entry in files:
        counts['roles'][entry['role']] += 1
        if entry['language'] and entry['role'] != 'ignored':
            counts['languages'][entry['language']] = counts['languages'].get(entry['language'], 0) + 1
        if entry['scan'] == 'scanned':
            counts['scanned'] += 1
        elif entry['scan'] is not None:
            counts['notScanned'] += 1
    for fact in facts:
        counts['facts'][fact['kind']] = counts['facts'].get(fact['kind'], 0) + 1
    counts['languages'] = dict(sorted(counts['languages'].items()))
    counts['facts'] = dict(sorted(counts['facts'].items()))
    return counts


def _rule_warnings(rules, skipped, root):
    """One line per rule that matched no inventoried file, naming a skipped path it points at when there is one:
    a skipped path the rule matches, or a skipped folder the rule names by a segment and continues below.
    An `ignored` rule that points only at skipped paths is not warned: what it names is already left out."""
    warnings = []
    for rule in rules:
        if rule['matched']:
            continue
        regex = glob_regex(rule['pattern'])
        hit = next((item for item in skipped if regex.match(item['path'])), None) \
            or next((item for item in skipped if _names_folder(rule['pattern'], item['path'], False)
                     and (root / item['path']).is_dir()), None)
        if hit and rule['role'] == 'ignored':
            continue
        where = f"; it names a skipped path: {hit['path']} ({hit['reason']})" if hit else ''
        warnings.append(f"rule {rule['pattern']}={rule['role']} matched no inventoried file{where}")
    return warnings


def _import_context(root, files, snapshots):
    """Import resolution context: Java source roots from the scanned files, tsconfig/jsconfig text from disk.

    Configs are read like `unit_scan` reads them (`.json` only, under the root, at most MAX_CONFIG_BYTES),
    so a config the walk skips (`.config/`, `node_modules/`) still resolves the same aliases here.
    """
    def config_text(path):
        if not path.endswith('.json'):
            return None
        try:
            return read_application_file(root, path, max_bytes=MAX_CONFIG_BYTES).decode('utf-8-sig', 'replace')
        except FingerprintError:
            return None

    context = ImportContext(config_text)
    for entry in files:
        if entry['role'] in ('source', 'test') and language_of(entry['path']) == 'java' and entry['size'] <= MAX_SOURCE_BYTES:
            snapshot = snapshots.get(entry['path'])
            if snapshot is not None and is_text(snapshot['bytes'], snapshot['size']):
                context.add_java_file(entry['path'], java_package(codecs.decode(snapshot['bytes'], 'utf-8-sig')))
    return context


def scan_inventory(folder, *, rules=(), max_files=DEFAULT_MAX_FILES):
    """Inventory one application folder: every regular file with a role, and the facts Core can read.

    Roles come from naming conventions, then from Git (a file Git ignores is `ignored`), then from
    the caller's `<glob>=<role>` rules, last match winning. A rule other than `ignored` whose pattern names
    a dotted segment (`mobile/.maestro/**`) also opens that hidden entry; `.env` secrets stay skipped. Facts are read only from `source`, `test`,
    `doc` and `config` files that are UTF-8 text. The result never names a Node, layer or type.

    `max_files` bounds the files that will be listed with a role other than `ignored`; ignored files are
    listed but not counted, so `--role <glob>=ignored` lowers the count. Files above 20 MiB are
    skipped before counting. The inventory never holds more than MAX_FILES files in all.
    """
    if not isinstance(max_files, int) or isinstance(max_files, bool) or not 1 <= max_files <= MAX_FILES:
        raise BulkInputError('INVALID_INVENTORY', f'max_files must be between 1 and {MAX_FILES}')
    rules = [parse_role_rule(rule) if isinstance(rule, str) else dict(rule) for rule in rules]
    for rule in rules:
        rule['pattern'] = _checked_pattern(rule['pattern'])
    compiled = [(glob_regex(rule['pattern']), rule['role']) for rule in rules]
    try:
        root = Path(folder).expanduser().resolve(strict=True)
    except OSError as error:
        raise BulkInputError('FOLDER_MISSING', f'cannot open folder: {folder}') from error
    if not root.is_dir():
        raise BulkInputError('FOLDER_MISSING', f'not a folder: {folder}')
    if any(part.casefold() in _MANAGED for part in root.parts):
        raise BulkInputError('UNSAFE_FOLDER', 'managed design and Git internals are not inputs')
    candidates, skipped = _walk(root, [rule['pattern'] for rule in rules if _hidden_rule(rule)])
    tracked, git_reason, layout = _git_files(root)
    planned, named = [], {}
    for path, size in candidates:  # roles come from the path alone, so the limit is checked before any file is read
        if size > MAX_FILE_BYTES:
            skipped.append({'path': path, 'reason': 'too_large'})
            continue
        stored = nfc_path(path)
        try:
            relative_file_path(path)
            if len(stored) > MAX_PATH or stored in named:
                raise FingerprintError('INVALID_FILE_PATH', 'path too long or equal to another after NFC normalization')
        except FingerprintError:
            skipped.append({'path': path, 'reason': 'unportable_path'})
            continue
        named[stored] = path
        role, config_kind = conventional_role(stored)
        role_by = 'convention'
        if tracked is not None and stored not in tracked:
            role, config_kind, role_by = 'ignored', None, 'git'
        hits = []
        for number, (pattern, ruled) in enumerate(compiled):
            if pattern.match(stored):
                hits.append(number)
                role, role_by = ruled, 'rule'
                config_kind = _config_kind(PurePosixPath(stored).name) if ruled == 'config' else None
        planned.append((path, size, stored, role, role_by, config_kind, hits))
    ignored = sum(item[3] == 'ignored' for item in planned)
    if len(planned) - ignored > max_files:
        raise BulkInputError('TOO_MANY_FILES', f'{len(planned) - ignored} files to inventory exceed the limit of {max_files} '
                                               f'({ignored} ignored files are listed but not counted); mark folders ignored '
                                               'with --role <glob>=ignored, narrow the folder or raise --max-files')
    if len(planned) > MAX_FILES:
        raise BulkInputError('TOO_MANY_FILES', f'{len(planned)} files, {ignored} of them ignored, exceed the inventory limit '
                                               f'of {MAX_FILES}; narrow the folder')
    files, snapshots, matched = [], {}, [0] * len(rules)
    for path, size, stored, role, role_by, config_kind, hits in planned:
        try:
            snapshot = read_source_file(root / path, max_bytes=MAX_FILE_BYTES, capture_bytes=size)
        except FingerprintError as error:  # missing, unreadable (permissions) or now too large
            skipped.append({'path': path, 'reason': 'symlink' if error.code == 'UNSAFE_FILE' else 'unreadable'})
            del named[stored]
            continue
        for number in hits:
            matched[number] += 1
        entry = {'id': 'f_' + snapshot['sha256'][:16], 'path': stored, 'size': snapshot['size'], 'sha256': snapshot['sha256'],
                 'role': role, 'roleBy': role_by, 'configKind': config_kind, 'language': _language(stored), 'scan': None}
        files.append(entry)
        snapshots[stored] = snapshot
    files.sort(key=lambda file: file['path'])
    seen_files = {}
    # Same bytes: the base ID goes to a file the Scanner reads before an ignored or generated copy (a Git-ignored
    # build output never takes the source's ID), then by path. files[] stays in path order.
    rank = {'ignored': 2, 'generated': 1}
    for entry in sorted(files, key=lambda file: (rank.get(file['role'], 0), file['path'])):
        base = entry['id']
        seen_files[base] = seen_files.get(base, 0) + 1
        if seen_files[base] > 1:
            entry['id'] = f'{base}.{seen_files[base]}'
    exists = set(named)
    context = _import_context(root, files, snapshots)
    facts, seen = [], {}
    for entry in files:
        if entry['role'] not in ('source', 'test', 'doc', 'config'):
            continue
        snapshot = snapshots[entry['path']]
        if not is_text(snapshot['bytes'], snapshot['size']):
            entry['scan'] = 'binary'
            continue
        text = codecs.decode(snapshot['bytes'], 'utf-8-sig')
        entry['scan'] = _extract(entry, text, snapshot['bytes'], exists.__contains__, facts, seen, context)
    skipped = sorted(({'path': shown_path(item['path']), 'reason': item['reason']} for item in skipped),
                     key=lambda item: (item['path'], item['reason']))
    rules = [{**rule, 'matched': count} for rule, count in zip(rules, matched)]
    warnings = [*_git_warnings(root, layout, files, skipped), *_rule_warnings(rules, skipped, root),
                *_harness_warnings(root, skipped)]
    inventory = {'schemaVersion': SCHEMA_VERSION, 'kind': 'scan_inventory', 'root': str(root),
                 'git': {'used': tracked is not None, 'reason': git_reason}, 'rules': rules,
                 'files': files, 'skipped': skipped, 'facts': facts, 'counts': _counts(files, skipped, facts),
                 'warnings': warnings}
    return checked_inventory(inventory)


def common_prefix(paths):
    """The deepest folder (`a/b/`) every path lies under, or '' at the root."""
    parts = [PurePosixPath(path).parent.parts for path in paths]
    common = []
    for level in zip(*parts):
        if len(set(level)) != 1:
            break
        common.append(level[0])
    return '/'.join(common) + '/' if common else ''


def inventory_status(inventory):
    """Counts and what was not read, so that a gap is visible before the host AI starts."""
    checked_inventory(inventory)
    not_scanned = [{'path': f['path'], 'role': f['role'], 'reason': f['scan']} for f in inventory['files']
                   if f['scan'] not in (None, 'scanned')]
    summary = {}
    for entry in inventory['files']:
        if entry['scan'] not in (None, 'scanned'):
            key = (entry['scan'], entry['role'], entry['language'])
            summary[key] = summary.get(key, 0) + 1
    manifests = sorted({fact['path'] for fact in inventory['facts'] if fact['kind'] == 'manifest'})
    harness = [{'path': path, 'reason': 'hidden', 'include': harness_hint(path, folder)}
               for path, folder in harness_skipped(inventory['root'], inventory['skipped'])]
    ci = [entry['path'] for entry in inventory['files'] if entry['role'] == 'config' and entry['configKind'] == 'ci']
    if ci:
        harness.append({'path': common_prefix(ci), 'reason': 'config_not_indexed', 'files': len(ci),
                        'include': 'inspan scan index <inventory> --include-config'})
    return {'kind': 'scan_status', 'root': inventory['root'], 'git': inventory['git'], 'counts': inventory['counts'],
            'manifests': manifests, 'harness': harness,
            'notScannedSummary': [{'reason': reason, 'role': role, 'language': language, 'files': count}
                                  for (reason, role, language), count in sorted(summary.items(), key=lambda item: (
                                      -item[1], item[0][0], item[0][1], item[0][2] or ''))],
            'notScanned': not_scanned, 'skipped': inventory['skipped'], 'warnings': inventory.get('warnings', []),
            'notes': ['Roles and facts come from file names and text; they say what exists, not what it means.',
                      'counts.languages leaves out ignored files; counts.roles.ignored has them.',
                      'Hidden entries are skipped; a --role rule that names one (e.g. mobile/.maestro/**=test) includes it.',
                      'harness lists AI harness and CI configuration the index leaves out: a hidden folder opens with the '
                      'include rules (re-run scan inventory with them), CI config files with scan index --include-config.',
                      'Next: inspan scan outline <inventory>; write the skeleton Proposal (inspan agent show scanner --section survey), '
                      'then inspan scan index <inventory> --out index.json and the bulk ledger '
                      '(inspan bulk ledger init index.json --project <app>) to batch files for the Scanner role.']}


MAX_SECTION_CHARS = 200000  # ledger.MAX_BATCH_CHARS: a section above it can never be batched


def _section_chars(lines, section, whole_files=frozenset()):
    """Characters a batch brief spends on one section: its marker line and its text (ledger.make_batch).
    `whole_files` holds the file IDs split as `whole`, labelled `(whole file)` as in the brief."""
    where = f"{section['path']}#{section['anchor']}" if section['anchor'] else section['path']
    marker = f"<!-- section {section['id']} | {where} | {section_label(section, whole_files)} -->"
    return len(marker) + 2 + len('\n'.join(lines[section['lineStart'] - 1:section['lineEnd']]).rstrip('\n'))


def inventory_index(inventory, *, include_config=False):
    """A bulk-input section index of the files a Scanner batch can take, so the bulk ledger counts them.

    Source, test and doc files and package manifests are indexed as `design`; with `include_config`
    every other `config` file is indexed as `reference`. Markdown is cut by heading, every other text
    file is one whole-file section. Files of those roles that cannot be batched are listed under
    `unindexed`: binary files (`binary`), and sources above 4 MiB or files with a section larger than
    one batch can hold (`too_large`). Other roles are left out: the ledger does not count generated,
    asset or ignored files.
    """
    checked_inventory(inventory)
    files, sections, unindexed = [], [], []
    for entry in inventory['files']:
        if entry['role'] in INDEXED_ROLES or (entry['role'] == 'config' and entry['configKind'] == 'package_manager'):
            classification = 'design'
        elif entry['role'] == 'config' and include_config:
            classification = 'reference'
        else:
            continue
        if entry['scan'] in ('binary', 'too_large'):
            unindexed.append({'fileId': entry['id'], 'path': entry['path'], 'classification': classification,
                              'reason': entry['scan']})
            continue
        text = read_indexed_file(inventory['root'], entry)
        cut, split = cut_text(text, entry['path'], entry['id'])
        lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
        whole = frozenset({entry['id']}) if split == 'whole' else frozenset()
        if any(_section_chars(lines, section, whole) > MAX_SECTION_CHARS for section in cut if section['leaf'] or section['bytes']):
            unindexed.append({'fileId': entry['id'], 'path': entry['path'], 'classification': classification,
                              'reason': 'too_large'})
            continue
        files.append({'fileId': entry['id'], 'path': entry['path'], 'sha256': entry['sha256'], 'classification': classification,
                      'split': split, 'sections': len(cut), 'leaves': sum(section['leaf'] for section in cut)})
        sections.extend(cut)
    if len(files) > 2000:
        raise BulkInputError('TOO_MANY_FILES', f'{len(files)} files to index exceed the ledger limit of 2000; '
                                               'mark folders ignored with --role <glob>=ignored and scan again')
    counts = {'files': len(files), 'sections': len(sections), 'leaves': sum(section['leaf'] for section in sections),
              'design': sum(file['classification'] == 'design' for file in files),
              'reference': sum(file['classification'] == 'reference' for file in files)}
    index = {'schemaVersion': SCHEMA_VERSION, 'kind': 'section_index', 'root': inventory['root'],
             'catalogHash': document_hash(inventory), 'catalogRevision': 1,
             'files': files, 'sections': sections, 'unindexed': unindexed, 'counts': counts}
    from ..core.bulk_input import attach_scan_facts  # origin + per-section fact IDs (bulk map/where, batch briefs)
    attach_scan_facts(index, inventory['facts'])
    checked_index(index)
    return index


def _path_key(path):
    return nfc_path(path).casefold()  # artifact_model.check_artifacts compares Artifact paths this way


def artifact_suggestion(inventory, registered=()):
    """A Proposal draft that registers each source and test file as an Artifact, with no bindings.

    `registered` holds the Artifact paths the project already has; those files are left out, so a
    rescan proposes only new files. The proposalId is derived from the inventory (without its absolute
    `root`, so every checkout of the same files gets the same draft) and `registered`, so a draft for a
    changed folder never reuses the IDs of an earlier draft. Registration is a fact
    about the files; which Nodes they implement or verify is the Scanner role's reading. Returns None
    when there is nothing to register.
    """
    checked_inventory(inventory)
    known = {_path_key(path) for path in registered}
    operations, skipped = [], 0
    for entry in inventory['files']:
        if entry['role'] not in ('source', 'test'):
            continue
        if _path_key(entry['path']) in known:
            skipped += 1
            continue
        number = len(operations) + 1
        operations.append({'opId': f'op_scan_{number:03d}', 'action': 'create_artifact', 'basis': 'source_explicit',
                           'reason': f"scan inventory: {entry['role']} file {entry['id']}",
                           'tempId': f'tmp:scan_{number:03d}', 'artifact': {'path': entry['path'], 'bindings': []}})
    if not operations:
        return None
    portable = {key: value for key, value in inventory.items() if key != 'root'}  # same draft in every checkout
    digest = document_hash({'inventory': document_hash(portable), 'registered': sorted(known)})
    already = f' {skipped} source and test files are already registered and left out.' if skipped else ''
    return {'schemaVersion': SCHEMA_VERSION, 'kind': 'modeling_proposal', 'proposalId': 'prop_scan_' + digest[:16], 'status': 'ready',
            'summary': 'Register the source and test files of the scanned application as Artifacts. Read each file '
                       'before adding bindings; drop files that are not part of the application.' + already,
            'sourceRefs': ['scan:inventory'], 'operations': operations, 'questions': []}


def brief_facts(inventory, index):
    """{fact ID: {id, kind, label, line}} for a batch brief, from the inventory the scan index was built from.

    Refuses (INVENTORY_MISMATCH) an inventory other than the one `inspan scan index` read: its fact IDs would not match."""
    checked_inventory(inventory)
    if index.get('origin') != 'scan_inventory' or index['catalogHash'] != document_hash(inventory):
        raise BulkInputError('INVENTORY_MISMATCH', 'the index was not built from this inventory with inspan scan index; '
                                                   'pass the inventory the index was made from (or omit --inventory)')
    return {fact['id']: {'id': fact['id'], 'kind': fact['kind'], 'label': fact_label(fact)[:300], 'line': fact.get('line')}
            for fact in inventory['facts']}




def inventory_outline(inventory, *, root=None, depth=3, max_chars=60000):
    """Deterministic, read-only inventory survey; omitted counts retain the scope of clipped output."""
    from collections import Counter, defaultdict
    from ..core.model_store import encode_json

    checked_inventory(inventory)
    if type(depth) is not int or not 1 <= depth <= 8 or type(max_chars) is not int or not 1000 <= max_chars <= 200000:
        raise BulkInputError('INVALID_INPUT', 'depth must be 1..8 and max-chars must be 1000..200000')
    scope = '' if root is None else root
    if not isinstance(scope, str) or '\\' in scope or scope.startswith('/') or any(part in ('', '.', '..') for part in scope.rstrip('/').split('/')) and scope != '':
        raise BulkInputError('INVALID_INPUT', 'root must be a relative inventory folder, for example src/order/')
    scope = scope.rstrip('/') + '/' if scope else ''
    files = [item for item in inventory['files'] if item['role'] not in ('ignored', 'generated', 'asset') and item['path'].startswith(scope)]
    if not files:
        raise BulkInputError('INVALID_INPUT', 'the requested inventory folder contains no survey files')
    files.sort(key=lambda item: item['path'])
    paths = {item['path']: item for item in files}
    def folder(path):
        parts = path[len(scope):].split('/')[:-1][:depth]
        return scope + '/'.join(parts) + ('/' if parts else '') or './'
    groups, symbols = {}, defaultdict(Counter)
    unavailable, source_lines = 0, 0
    for item in files:
        key = folder(item['path'])
        group = groups.setdefault(key, {'path': key, 'files': 0, 'roles': Counter(), 'languages': Counter(), 'lines': 0, 'bytes': 0})
        group['files'] += 1
        group['roles'][item['role']] += 1
        if item.get('language'):
            group['languages'][item['language']] += 1
        group['bytes'] += item.get('size') or 0
        if item['role'] in ('source', 'test') and item.get('scan') == 'scanned':
            try:
                count = len(read_indexed_file(inventory['root'], item).splitlines())
                group['lines'] += count
                source_lines += count
            except (BulkInputError, UnicodeError, OSError):
                unavailable += 1
    manifests, entrypoints, identifiers, headings, edges = {}, set(), defaultdict(Counter), defaultdict(list), Counter()
    for item in files:
        if item['role'] == 'source' and len(item['path'][len(scope):].split('/')) <= 4 and PurePosixPath(item['path']).stem in ('main', 'index', 'app', 'server', 'cli', 'manage', '__main__'):
            entrypoints.add((item['path'], 'name'))
    for fact in inventory['facts']:
        path = fact['path']
        if path not in paths:
            continue
        kind, key = fact['kind'], folder(path)
        if kind == 'unit' and fact.get('unitKind') == 'symbol':
            symbols[key][fact['name']] += 1
            identifiers[fact['name']][key] += 1
        elif kind == 'manifest':
            record = manifests.setdefault(path, {'path': path, 'manifest': fact.get('manifest', PurePosixPath(path).name), 'runtime': [], 'dependencies': 0, 'scripts': []})
            field, value = fact.get('field'), fact.get('value', '')
            if field in ('name', 'version'):
                record[field] = value
            elif field == 'runtime':
                record['runtime'].append(value)
            elif field in ('dependency', 'devDependency'):
                record['dependencies'] += 1
            elif field == 'script':
                name = str(value).split(maxsplit=1)[0] if str(value).split() else ''
                record['scripts'].append(name)
                entrypoints.add((path, 'script ' + name))
        elif kind == 'import' and fact.get('target') in paths:
            target = folder(fact['target'])
            if target != key:
                edges[(key, target)] += 1
        elif kind == 'heading' and paths[path]['role'] == 'doc' and fact.get('level', 99) <= 3:
            headings[path].append({name: fact[name] for name in ('level', 'title', 'line')})
    folders = []
    for key, group in sorted(groups.items()):
        group['roles'], group['languages'] = dict(sorted(group['roles'].items())), dict(sorted(group['languages'].items()))
        group['topIdentifiers'] = [name for name, _ in sorted(symbols[key].items(), key=lambda v: (-v[1], v[0]))[:5]]
        folders.append(group)
    for record in manifests.values():
        record['runtime'] = sorted(set(record['runtime']))
        record['scripts'] = sorted(set(record['scripts']))
    candidates = {
        'manifests': [record for _, record in sorted(manifests.items())],
        'entrypoints': [{'path': path, 'why': why} for path, why in sorted(entrypoints)],
        'folders': folders,
        'edges': [{'from': start, 'to': end, 'count': count} for (start, end), count in sorted(edges.items())],
        'identifiers': [{'name': name, 'count': sum(counts.values()), 'folders': len(counts)} for name, counts in sorted(identifiers.items(), key=lambda v: (-sum(v[1].values()), v[0]))[:200]],
        'docs': [{'path': path, 'headings': sorted(values, key=lambda item: (item['line'], item['title']))} for path, values in sorted(headings.items())],
    }
    result = {'schemaVersion': SCHEMA_VERSION, 'kind': 'scan_survey', 'root': inventory['root'],
              'inventoryHash': document_hash(inventory), 'scope': {'root': scope, 'depth': depth, 'maxChars': max_chars},
              'counts': {'files': len(files), 'folders': len(groups), 'sourceLines': source_lines, 'linesUnavailable': unavailable},
              'folders': [], 'manifests': [], 'entrypoints': [], 'imports': {'edges': [], 'components': []},
              'identifiers': [], 'docs': [],
              'omitted': {'folders': 0, 'manifests': 0, 'entrypoints': 0, 'edges': 0, 'identifiers': max(0, len(identifiers) - 200), 'headings': 0},
              'notes': ['Next: write the skeleton Proposal (inspan agent show scanner --section survey).']}
    used = len(encode_json(result))
    # Conservative per-item accounting avoids serializing the complete result for every input fact.
    for section in ('manifests', 'entrypoints', 'folders', 'edges', 'identifiers', 'docs'):
        target = result['imports']['edges'] if section == 'edges' else result[section]
        omitted_key = 'headings' if section == 'docs' else section
        exhausted = False
        for item in candidates[section]:
            encoded = json.dumps(item, ensure_ascii=False, indent=2).encode('utf-8')
            cost = len(encoded) + (8 if section == 'edges' else 6) * (encoded.count(b'\n') + 1) + 4
            if section == 'edges':
                cost += len(json.dumps([item['from'], item['to']], ensure_ascii=False).encode('utf-8')) + 32
            if exhausted or used + cost > max_chars - 20:
                exhausted = True
                result['omitted'][omitted_key] += len(item['headings']) if section == 'docs' else 1
            else:
                target.append(item)
                used += cost
    def components():
        neighbors = defaultdict(set)
        for edge in result['imports']['edges']:
            neighbors[edge['from']].add(edge['to'])
            neighbors[edge['to']].add(edge['from'])
        remaining, found = set(neighbors), []
        while remaining:
            todo, members = [min(remaining)], set()
            while todo:
                key = todo.pop()
                if key in members:
                    continue
                members.add(key)
                todo.extend(neighbors[key] - members)
            remaining -= members
            found.append(sorted(members))
        return sorted(found)
    result['imports']['components'] = components()
    # Pretty JSON, Unicode bytes and component lists are accounted for by the final hard bound.
    for section in ('docs', 'identifiers', 'edges', 'folders', 'entrypoints', 'manifests'):
        target = result['imports']['edges'] if section == 'edges' else result[section]
        while target and len(encode_json(result)) > max_chars:
            item = target.pop()
            result['omitted']['headings' if section == 'docs' else section] += len(item['headings']) if section == 'docs' else 1
            if section == 'edges':
                result['imports']['components'] = components()
    return result
