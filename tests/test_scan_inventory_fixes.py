"""Regression tests for the scan inventory findings (large-project verification, group g1).

Unreadable files are skipped instead of failing the scan; Gradle, Terraform, Spring, Expo and lint
configs are `config`; config files can join the index; hidden folders open only when a rule names
them; `--max-files` counts what the inventory lists; oversized sections stay out of the index; a
rescan's Artifact draft leaves registered paths out; Gradle scripts give line-cited manifest facts;
a document of another kind is refused in one short line.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


from inspan.core import file_fingerprint
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.bulk_input import BulkInputError, checked_index, parse_rule, scan_folder
from inspan.core.file_fingerprint import FingerprintError, read_source_file
from inspan.intake.ledger import MAX_BATCH_CHARS
from inspan.core.proposal_compiler import compile_proposal
from inspan.code.scanner import (MAX_SECTION_CHARS, artifact_suggestion, checked_inventory, conventional_role, inventory_index,
                              inventory_status, parse_role_rule, scan_inventory)
from test_cli import TemporaryProject
from test_scanner import TODOLIST, AppCase

REAL_OPEN = os.open


def refusing(name):
    """os.open that raises EACCES for one file name, like a root-owned 0600 file."""
    def opened(path, flags, *args, **kwargs):
        if os.path.basename(os.fsdecode(path)) == name:  # the path has backslashes on Windows
            raise PermissionError(13, 'Permission denied', os.fsdecode(path))
        return REAL_OPEN(path, flags, *args, **kwargs)
    return opened


class UnreadableFileTests(AppCase):
    def test_an_unreadable_file_is_skipped_by_scan_inventory_and_bulk_scan(self):  # scanedge:13
        self.write('src/app.py', 'def run(): pass\n')
        self.write('src/secret.py', 'TOKEN = 1\n')
        with mock.patch.object(file_fingerprint.os, 'open', refusing('secret.py')):
            inventory = scan_inventory(self.root)
            catalog = scan_folder(self.root)
        self.assertEqual([f['path'] for f in inventory['files']], ['src/app.py'])
        self.assertEqual(inventory['skipped'], [{'path': 'src/secret.py', 'reason': 'unreadable'}])
        self.assertEqual([f['path'] for f in catalog['files']], ['src/app.py'])
        self.assertEqual(catalog['skipped'], [{'path': 'src/secret.py', 'reason': 'unreadable'}])

    def test_read_source_file_raises_structured_errors_never_a_bare_oserror(self):  # scanedge:13 (ledger, intake)
        path = self.write('notes.md', '# n\n')
        with mock.patch.object(file_fingerprint.os, 'open', refusing('notes.md')), self.assertRaises(FingerprintError) as caught:
            read_source_file(path)
        self.assertEqual(caught.exception.code, 'FILE_UNREADABLE')
        for missing in (self.root / 'absent.md', self.root / 'no-folder' / 'absent.md'):
            with self.subTest(missing=missing), self.assertRaises(FingerprintError) as caught:
                read_source_file(missing)
            self.assertEqual(caught.exception.code, 'FILE_MISSING')


class ConventionTests(AppCase):
    def test_build_infra_runtime_and_lint_configs_are_config(self):  # scanedge:5, facts:2, facts:4
        expected = {
            'backend/build.gradle': ('config', 'package_manager'), 'backend/build.gradle.kts': ('config', 'package_manager'),
            'backend/settings.gradle': ('config', 'build'), 'backend/settings.gradle.kts': ('config', 'build'),
            'backend/gradle.properties': ('config', 'build'), 'backend/gradlew': ('config', 'build'),
            'backend/gradlew.bat': ('config', 'build'), 'backend/gradle/wrapper/gradle-wrapper.properties': ('config', 'build'),
            'backend/gradle/libs.versions.toml': ('config', 'package_manager'), 'backend/deps.gradle.kts': ('config', 'build'),
            'backend/src/main/resources/application.yml': ('config', 'app'),
            'backend/src/main/resources/application-prod.yml': ('config', 'app'),
            'backend/src/main/resources/application.properties': ('config', 'app'),
            'backend/src/main/resources/logback-spring.xml': ('config', 'app'),
            'infra/modules/network/main.tf': ('config', 'infra'), 'infra/environments/dev.tfvars': ('config', 'infra'),
            'infra/.terraform.lock.hcl': ('config', 'infra'),
            'mobile/app.json': ('config', 'app'), 'mobile/app.config.ts': ('config', 'app'), 'mobile/eas.json': ('config', 'build'),
            'commitlint.config.js': ('config', 'lint'), 'prettier.config.mjs': ('config', 'lint'), '.commitlintrc.json': ('config', 'lint'),
            'tailwind.config.ts': ('config', 'build'), 'postcss.config.js': ('config', 'build'), 'cypress.config.ts': ('config', 'test'),
            'backend/Dockerfile': ('config', 'container'), 'api.dockerfile': ('config', 'container'), 'Jenkinsfile': ('config', 'ci'),
            'frontend/src/routeTree.gen.ts': ('generated', None), 'src/schema.generated.ts': ('generated', None),
            'docs/flowchart_for_human.html': ('doc', None), 'frontend/index.html': ('source', None),
            'frontend/e2e/fixtures.ts': ('test', None), 'frontend/e2e/helpers/api.ts': ('test', None),
            'web/cypress/support/commands.ts': ('test', None), 'src/oxygen.ts': ('source', None),
        }
        self.assertEqual({path: conventional_role(path) for path in expected}, expected)

    def test_a_rule_to_config_takes_effect_in_the_index_with_include_config(self):  # facts:2
        self.write('src/app.py', 'def run(): pass\n')
        self.write('package.json', '{"name": "shop"}')
        self.write('infra/main.tf', 'resource "x" "y" {}\n')
        self.write('deploy/values.yaml', 'replicas: 2\n')
        self.write('assets/logo.png', b'\x89PNG\r\n\x1a\n\x00')
        inventory = scan_inventory(self.root, rules=['deploy/*.yaml=config'])
        values = next(f for f in inventory['files'] if f['path'] == 'deploy/values.yaml')
        self.assertEqual((values['role'], values['roleBy'], values['configKind']), ('config', 'rule', None))
        default = inventory_index(inventory)
        self.assertEqual({f['path']: f['classification'] for f in default['files']}, {'src/app.py': 'design', 'package.json': 'design'})
        wide = inventory_index(inventory, include_config=True)
        self.assertEqual({f['path']: f['classification'] for f in wide['files']},
                         {'src/app.py': 'design', 'package.json': 'design', 'infra/main.tf': 'reference',
                          'deploy/values.yaml': 'reference'})
        self.assertEqual((wide['counts']['design'], wide['counts']['reference']), (2, 2))
        checked_index(wide)


class HiddenRuleTests(AppCase):
    def test_a_rule_naming_a_hidden_folder_opens_it_and_bare_globs_do_not(self):  # facts:6, scanedge:11
        self.write('mobile/app.ts', 'export const a = 1;\n')
        self.write('mobile/.maestro/config.yaml', 'flows: []\n')
        self.write('mobile/.maestro/flows/worker-flow.yaml', 'appId: x\n')
        self.write('mobile/.expo/state.json', '{}')
        self.write('frontend/.env', 'SECRET=1\n')
        self.write('frontend/.env.example', 'API_URL=\n')
        default = scan_inventory(self.root)
        self.assertIn({'path': 'mobile/.maestro', 'reason': 'hidden'}, default['skipped'])
        wide = scan_inventory(self.root, rules=['**=source'])
        self.assertFalse([f for f in wide['files'] if '/.' in f['path']])  # ** alone never opens hidden entries
        opened = scan_inventory(self.root, rules=['mobile/.maestro/**=test', 'frontend/.env.example=config'])
        paths = {f['path']: f['role'] for f in opened['files']}
        self.assertEqual(paths['mobile/.maestro/config.yaml'], 'test')
        self.assertEqual(paths['mobile/.maestro/flows/worker-flow.yaml'], 'test')
        self.assertEqual(paths['frontend/.env.example'], 'config')
        self.assertNotIn('frontend/.env', paths)
        self.assertIn({'path': 'mobile/.expo', 'reason': 'hidden'}, opened['skipped'])
        self.assertIn({'path': 'frontend/.env', 'reason': 'hidden'}, opened['skipped'])
        self.assertEqual(opened['warnings'], [])
        anywhere = scan_inventory(self.root, rules=['**/.maestro/**=test'])
        self.assertEqual(sorted(f['path'] for f in anywhere['files'] if '.maestro' in f['path']),
                         ['mobile/.maestro/config.yaml', 'mobile/.maestro/flows/worker-flow.yaml'])
        self.assertIn({'path': 'mobile/.expo', 'reason': 'hidden'}, anywhere['skipped'])

    def test_an_ignored_rule_never_opens_a_hidden_folder(self):  # review: =ignored must lower the load
        self.write('src/app.py', 'def run(): pass\n')
        self.write('backend/.gradle/8.5/checksums.lock', 'x')
        self.write('.idea/workspace.xml', '<x/>')
        inventory = scan_inventory(self.root, rules=['backend/.gradle/**=ignored', '**/.idea/**=ignored'])
        self.assertEqual([f['path'] for f in inventory['files']], ['src/app.py'])
        self.assertIn({'path': 'backend/.gradle', 'reason': 'hidden'}, inventory['skipped'])
        self.assertIn({'path': '.idea', 'reason': 'hidden'}, inventory['skipped'])
        self.assertEqual(inventory['warnings'], [])  # what the rule names is already left out

    def test_env_secrets_stay_out_and_only_what_a_rule_matches_is_listed(self):  # review: .env stays excluded
        self.write('src/app.py', 'def run(): pass\n')
        self.write('frontend/.env', 'SECRET=1\n')
        self.write('frontend/.env.production', 'SECRET=2\n')
        self.write('frontend/.ENV.local', 'SECRET=3\n')
        self.write('frontend/.env.example', 'API_URL=\n')
        self.write('mobile/.env', 'SECRET=4\n')
        self.write('mobile/.maestro/config.yaml', 'flows: []\n')
        self.write('mobile/.maestro/flows/a.yaml', 'appId: x\n')
        self.write('mobile/.maestro/.env', 'SECRET=5\n')
        self.write('.claude/skills/x.md', '# skill\n')
        for rule in ('frontend/.env*=config', '**/.env*=config', '**/.env=config'):
            with self.subTest(rule=rule):
                inventory = scan_inventory(self.root, rules=[rule])
                listed = sorted(f['path'] for f in inventory['files'])
                self.assertEqual(listed, ['frontend/.env.example', 'src/app.py'] if rule != '**/.env=config' else ['src/app.py'])
                for secret in ('frontend/.env', 'frontend/.env.production', 'frontend/.ENV.local', 'mobile/.env'):
                    self.assertIn({'path': secret, 'reason': 'hidden'}, inventory['skipped'])
        dotfiles = scan_inventory(self.root, rules=['**/.*=config'])  # names dotfiles, never opens a folder
        self.assertEqual(sorted(f['path'] for f in dotfiles['files']), ['frontend/.env.example', 'src/app.py'])
        self.assertIn({'path': '.claude', 'reason': 'hidden'}, dotfiles['skipped'])
        self.assertIn({'path': 'mobile/.maestro', 'reason': 'hidden'}, dotfiles['skipped'])
        flows = scan_inventory(self.root, rules=['mobile/.maestro/flows/**=test'])  # inside, only matched files
        self.assertEqual(sorted(f['path'] for f in flows['files']), ['mobile/.maestro/flows/a.yaml', 'src/app.py'])
        self.assertIn({'path': 'mobile/.maestro/config.yaml', 'reason': 'hidden'}, flows['skipped'])
        whole = scan_inventory(self.root, rules=['mobile/.maestro/**=test'])
        self.assertEqual(sorted(f['path'] for f in whole['files']),
                         ['mobile/.maestro/config.yaml', 'mobile/.maestro/flows/a.yaml', 'src/app.py'])
        self.assertIn({'path': 'mobile/.maestro/.env', 'reason': 'hidden'}, whole['skipped'])

    def test_warnings_name_only_skipped_paths_the_rule_can_reach(self):  # review: ** reached everything
        self.write('src/app.py', 'def run(): pass\n')
        self.write('.DS_Store', 'x')
        self.write('node_modules/x/a.xyz', 'x')
        self.write('mobile/.expo/a.json', '{}')
        inventory = scan_inventory(self.root, rules=['**/*.xyz=test', 'node_modules/**/*.xyz=test',
                                                     '**/.expo/**=config', '**/.DS_Store=ignored'])
        self.assertEqual(inventory['warnings'], [
            'rule **/*.xyz=test matched no inventoried file',
            'rule node_modules/**/*.xyz=test matched no inventoried file; it names a skipped path: node_modules (third_party)'])
        self.assertEqual([rule['matched'] for rule in inventory['rules']], [0, 0, 1, 0])

    def test_empty_pattern_segments_are_refused_before_the_scan(self):  # review: trailing / failed late
        self.write('src/app.py', 'def run(): pass\n')
        for pattern in ('frontend/=source', 'a//b=source', '/=source'):
            with self.subTest(pattern=pattern), self.assertRaises(BulkInputError) as caught:
                parse_role_rule(pattern)
            self.assertEqual(caught.exception.code, 'INVALID_RULE')
        with self.assertRaises(BulkInputError) as caught:
            scan_inventory(self.root, rules=[{'pattern': 'src/', 'role': 'source'}])
        self.assertIn('empty segment', str(caught.exception))

    def test_rules_that_match_nothing_warn_and_dot_segments_are_refused(self):  # scanedge:11
        self.write('src/app.py', 'def run(): pass\n')
        self.write('node_modules/x/index.js', 'module.exports = 1;\n')
        inventory = scan_inventory(self.root, rules=['nomatch/**=test', 'node_modules/**=source', 'src/**=source'])
        self.assertEqual([rule['matched'] for rule in inventory['rules']], [0, 0, 1])
        self.assertEqual(inventory['warnings'], [
            'rule nomatch/**=test matched no inventoried file',
            'rule node_modules/**=source matched no inventoried file; it names a skipped path: node_modules (third_party)'])
        self.assertEqual(inventory_status(inventory)['warnings'], inventory['warnings'])
        for pattern in ('../x/**=test', 'a/../b/**=test', './src/**=source'):
            with self.subTest(pattern=pattern), self.assertRaises(BulkInputError) as caught:
                parse_role_rule(pattern)
            self.assertEqual(caught.exception.code, 'INVALID_RULE')
        with self.assertRaises(BulkInputError):
            parse_rule('../docs/**=design')  # the bulk classify glob is the same


class LimitTests(AppCase):
    def git(self, *args):
        env = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
        subprocess.run(['git', *args], cwd=self.root, check=True, env=env, capture_output=True)

    def test_max_files_counts_listed_files_that_are_not_ignored(self):  # scanedge:4
        if shutil.which('git') is None:
            self.skipTest('git is not installed')
        self.write('src/a.py'); self.write('src/b.py')
        for number in range(4):
            self.write(f'build/out{number}.class', b'\xca\xfe')
        self.write('.gitignore', 'build/\n')
        self.git('init', '-q')
        with mock.patch('inspan.code.scanner.MAX_FILE_BYTES', 1):  # every file above 1 byte is too large: none is counted
            self.assertEqual(scan_inventory(self.root, max_files=1)['files'], [])
        inventory = scan_inventory(self.root, max_files=2)
        self.assertEqual(len(inventory['files']) - inventory['counts']['roles']['ignored'], 2)
        self.assertEqual(inventory['counts']['roles']['ignored'], 4)
        with self.assertRaises(BulkInputError) as caught:
            scan_inventory(self.root, max_files=1)
        self.assertEqual(caught.exception.code, 'TOO_MANY_FILES')
        self.assertTrue(str(caught.exception).startswith('2 files to inventory exceed the limit of 1 (4 ignored'))
        self.assertEqual(len(scan_inventory(self.root, max_files=1, rules=['src/b.py=ignored'])['files']), 6)

    def test_languages_leave_out_ignored_files(self):  # facts:5
        self.write('src/a.go', 'package a\n')
        self.write('backend/build/copy/a.go', 'package a\n')
        inventory = scan_inventory(self.root, rules=['backend/build/**=ignored'])
        self.assertEqual(inventory['counts']['languages'], {'go': 1})
        self.assertEqual(inventory['counts']['roles']['ignored'], 1)
        status = inventory_status(inventory)
        self.assertEqual(status['notScannedSummary'],
                         [{'reason': 'unsupported_language', 'role': 'source', 'language': 'go', 'files': 1}])


class IndexTests(AppCase):
    def test_too_large_sources_and_unbatchable_sections_stay_out_of_the_index(self):  # scanedge:12
        self.assertEqual(MAX_SECTION_CHARS, MAX_BATCH_CHARS)
        self.write('src/small.ts', 'export const a = 1;\n')
        self.write('src/huge.ts', '// x\n' * 900000)  # 4.5 MB: above the 4 MiB source scan limit
        self.write('docs/huge.md', '# Huge\n' + 'word ' * 50000 + '\n')
        self.write('docs/split.md', '# A\n' + 'a ' * 60000 + '\n# B\n' + 'b ' * 60000 + '\n')
        inventory = scan_inventory(self.root)
        self.assertEqual(next(f for f in inventory['files'] if f['path'] == 'src/huge.ts')['scan'], 'too_large')
        index = inventory_index(inventory)
        self.assertEqual(sorted(f['path'] for f in index['files']), ['docs/split.md', 'src/small.ts'])
        self.assertEqual(sorted((u['path'], u['reason']) for u in index['unindexed']),
                         [('docs/huge.md', 'too_large'), ('src/huge.ts', 'too_large')])
        checked_index(index)

    def test_the_section_size_check_counts_what_a_batch_brief_spends(self):
        from inspan.code import scanner
        from inspan.intake.ledger import _brief_parts
        self.write('src/app.py', 'def run():\n    return 1\n' * 50)
        self.write('docs/guide.md', 'intro\n\n# Use\nstep\n')
        index = inventory_index(scan_inventory(self.root))
        parts = _brief_parts(index, [section['id'] for section in index['sections'] if section['leaf']])
        code = next(section for section in index['sections'] if section['path'] == 'src/app.py')
        self.assertIn('| (whole file) -->', parts[code['id']])
        size = len(parts[code['id']])
        with mock.patch.object(scanner, 'MAX_SECTION_CHARS', size):
            self.assertIn('src/app.py', [f['path'] for f in inventory_index(scan_inventory(self.root))['files']])
        with mock.patch.object(scanner, 'MAX_SECTION_CHARS', size - 1):
            self.assertEqual([(u['path'], u['reason']) for u in inventory_index(scan_inventory(self.root))['unindexed']],
                             [('src/app.py', 'too_large')], 'a code file one character over a batch is never indexed')


class SuggestionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name).resolve() / 'app'
        shutil.copytree(TODOLIST, self.app)

    def apply(self, proposal):
        change, _ = compile_proposal(proposal, self.app / '.inspan')
        prepared = prepare_apply(self.app / '.inspan', change)
        apply_changeset(self.app / '.inspan', prepared, {'status': 'approved', 'requestHash': prepared['requestHash'],
                                                           'approvedBy': 'test-human', 'approvedAt': '2026-11-08T12:00:00Z'})

    def test_a_rescan_draft_leaves_registered_paths_out_and_uses_a_new_proposal_id(self):  # scanedge:3
        rules = ['dist/**=source', 'dist/icon.svg=asset']
        first = artifact_suggestion(scan_inventory(self.app, rules=rules))
        self.assertTrue(first['proposalId'].startswith('prop_scan_'))
        self.apply(first)
        registered = [op['artifact']['path'] for op in first['operations']]
        (self.app / 'dist' / 'added.mjs').write_text('export const added = 1;\n', encoding='utf-8')
        inventory = scan_inventory(self.app, rules=rules)
        self.assertIsNone(artifact_suggestion(inventory, [path.upper() for path in registered] + ['dist/added.mjs']))
        second = artifact_suggestion(inventory, registered)
        self.assertEqual([op['artifact']['path'] for op in second['operations']], ['dist/added.mjs'])
        self.assertNotEqual(second['proposalId'], first['proposalId'])
        self.assertIn(f'{len(registered)} source and test files are already registered', second['summary'])
        self.apply(second)  # compiles and applies: no ID or path collides with the first draft


class ManifestTests(AppCase):
    def test_gradle_scripts_give_line_cited_plugin_dependency_and_runtime_facts(self):  # facts:9
        self.write('backend/build.gradle', "plugins {\n    id 'java'\n    id 'org.springframework.boot' version '3.4.4'\n}\n\n"
                                           "group = 'com.app'\nversion = '0.0.1-SNAPSHOT'\n\n"
                                           "java {\n    toolchain {\n        languageVersion = JavaLanguageVersion.of(21)\n    }\n}\n\n"
                                           "dependencies {\n    // web\n    implementation 'org.springframework.boot:spring-boot-starter-web'\n"
                                           "    implementation platform('software.amazon.awssdk:bom:2.29.29')\n"
                                           "    runtimeOnly 'com.mysql:mysql-connector-j'\n"
                                           "    implementation project(':core')\n"
                                           "    testImplementation 'org.springframework.boot:spring-boot-starter-test'\n}\n")
        self.write('backend/settings.gradle', "rootProject.name = 'shop-app'\n")
        self.write('app/build.gradle.kts', 'plugins {\n    kotlin("jvm") version "1.9.0"\n    `java-library`\n}\n'
                                           'dependencies {\n    implementation("com.google.guava:guava:32.0")\n'
                                           "    testImplementation(group = \"junit\", name = \"junit\", version = \"4.13\")\n}\n")
        inventory = scan_inventory(self.root)
        facts = [(f['path'], f['manifest'], f['field'], f['value'], f['line']) for f in inventory['facts'] if f['kind'] == 'manifest']
        self.assertEqual(facts, [
            ('app/build.gradle.kts', 'gradle', 'plugin', 'org.jetbrains.kotlin.jvm 1.9.0', 2),
            ('app/build.gradle.kts', 'gradle', 'plugin', 'java-library', 3),
            ('app/build.gradle.kts', 'gradle', 'dependency', 'com.google.guava:guava:32.0', 6),
            ('app/build.gradle.kts', 'gradle', 'devDependency', 'junit:junit:4.13', 7),
            ('backend/build.gradle', 'gradle', 'plugin', 'java', 2),
            ('backend/build.gradle', 'gradle', 'plugin', 'org.springframework.boot 3.4.4', 3),
            ('backend/build.gradle', 'gradle', 'version', '0.0.1-SNAPSHOT', 7),
            ('backend/build.gradle', 'gradle', 'runtime', 'java 21', 11),
            ('backend/build.gradle', 'gradle', 'dependency', 'org.springframework.boot:spring-boot-starter-web', 17),
            ('backend/build.gradle', 'gradle', 'dependency', 'software.amazon.awssdk:bom:2.29.29', 18),
            ('backend/build.gradle', 'gradle', 'dependency', 'com.mysql:mysql-connector-j', 19),
            ('backend/build.gradle', 'gradle', 'devDependency', 'org.springframework.boot:spring-boot-starter-test', 21),
            ('backend/settings.gradle', 'gradle', 'name', 'shop-app', 1)])
        self.assertEqual({f['path']: f['scan'] for f in inventory['files']},
                         {'app/build.gradle.kts': 'scanned', 'backend/build.gradle': 'scanned', 'backend/settings.gradle': 'scanned'})


class WrongKindTests(AppCase):
    def test_another_document_kind_is_refused_in_one_short_line(self):  # scanedge:9
        index = {'schemaVersion': '0.0.1', 'kind': 'section_index', 'files': [{'x': n} for n in range(500)]}
        for value, got in ((index, 'section_index'), ({'files': []}, 'no kind'), ([1, 2], 'list')):
            with self.subTest(got=got), self.assertRaises(BulkInputError) as caught:
                checked_inventory(value)
            self.assertEqual(caught.exception.code, 'INVALID_INVENTORY')
            self.assertEqual(str(caught.exception), f'expected a scan_inventory (inspan scan inventory --out), got {got}')
        self.write('a.py', 'X = 1\n')
        broken = scan_inventory(self.root)
        broken['files'] = [{'id': 'bad'} for _ in range(400)]
        with self.assertRaises(BulkInputError) as caught:
            checked_inventory(broken)
        self.assertLess(len(str(caught.exception)), 2000)
        self.assertRegex(str(caught.exception), r'… and \d+ more schema errors$')


class CLITests(TemporaryProject):
    def test_rescan_keeps_the_inventory_when_nothing_is_new_and_index_takes_include_config(self):  # scanedge:3, facts:2
        app = self.directory / 'app'
        shutil.copytree(TODOLIST, app)
        (app / 'infra').mkdir()
        (app / 'infra' / 'main.tf').write_text('resource "x" "y" {}\n', encoding='utf-8')
        store = app / '.inspan'
        change, _ = compile_proposal(artifact_suggestion(scan_inventory(app)), store)
        prepared = prepare_apply(store, change)
        apply_changeset(store, prepared, {'status': 'approved', 'requestHash': prepared['requestHash'],
                                          'approvedBy': 'test-human', 'approvedAt': '2026-11-08T12:00:00Z'})
        inventory, draft = self.directory / 'inventory.json', self.directory / 'draft.json'
        error = json.loads(self.execute('scan', 'inventory', app, '--out', inventory, '--suggest-out', draft, code=2).stderr)['error']
        self.assertEqual(error['code'], 'NOTHING_TO_SUGGEST')  # every source and test file is registered in app/.inspan
        self.assertTrue(inventory.exists())
        self.assertFalse(draft.exists())
        index = json.loads(self.execute('scan', 'index', inventory, '--include-config').stdout)
        self.assertIn(('infra/main.tf', 'reference'), [(f['path'], f['classification']) for f in index['files']])
        error = json.loads(self.execute('scan', 'status', self.save('index.json', index), code=2).stderr)['error']
        self.assertEqual(error, {'code': 'INVALID_INVENTORY',
                                 'message': 'expected a scan_inventory (inspan scan inventory --out), got section_index',
                                 'action': 'fix_input', 'retryable': False})


if __name__ == '__main__':
    unittest.main()
