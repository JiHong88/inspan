"""The Scanner inventory lists facts with evidence, never design; its index drives the bulk ledger.

Each case builds a small application in a temporary folder (or copies tests/fixtures/todolist) and
checks that roles follow naming conventions, Git and explicit rules, that facts cite path and line,
that the index feeds the bulk ledger unchanged, and that `check_scan_refs` keeps `source_explicit`
honest.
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


from inspan.core.bulk_input import BulkInputError, checked_index
from inspan.intake.ledger import ledger_init, link_batch, make_batch, ledger_status
from inspan.core.model_store import encode_json
from inspan.core.proposal_compiler import compile_proposal
from inspan.code.scanner import (artifact_suggestion, check_scan_refs, conventional_role, inventory_index,
                              inventory_status, parse_role_rule, scan_inventory)
from test_cli import TemporaryProject

ROOT = Path(__file__).resolve().parents[1]
TODOLIST = ROOT / 'tests' / 'fixtures' / 'todolist'


class AppCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def write(self, relative, content='x\n'):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def by_path(self, inventory):
        return {f['path']: f for f in inventory['files']}

    def facts(self, inventory, kind, path=None):
        return [f for f in inventory['facts'] if f['kind'] == kind and (path is None or f['path'] == path)]


class RoleTests(AppCase):
    def test_roles_follow_naming_conventions_and_rules_override_them(self):
        self.write('package.json', '{"name": "shop", "version": "1.2.0", "dependencies": {"react": "^18"}, '
                                   '"devDependencies": {"vitest": "^1"}, "scripts": {"test": "vitest", "build": "vite build"}, '
                                   '"engines": {"node": ">=20"}}')
        self.write('package-lock.json', '{}')
        self.write('src/cart.ts', 'export function addItem() {}\nconst hidden = 1;\n')
        self.write('src/cart.test.ts', 'import { addItem } from "./cart";\ntest("adds an item", () => {});\n')
        self.write('tests/helpers.py', 'def helper(): pass\n')
        self.write('docs/guide.md', '# Guide\n\n## Install\ntext\n')
        self.write('dist/bundle.js', 'var x = 1;\n')
        self.write('assets/logo.png', b'\x89PNG\r\n\x1a\n\x00')
        self.write('data/rows.csv', 'a,b\n')
        self.write('.github/workflows/ci.yml', 'on: push\n')
        self.write('.eslintrc.json', '{}')
        self.write('.env', 'SECRET=1\n')
        self.write('node_modules/react/index.js', 'module.exports = {};\n')
        self.write('Dockerfile', 'FROM node\n')
        inventory = scan_inventory(self.root)
        roles = {f['path']: (f['role'], f['configKind']) for f in inventory['files']}
        self.assertEqual(roles, {
            '.eslintrc.json': ('config', 'lint'), '.github/workflows/ci.yml': ('config', 'ci'), 'Dockerfile': ('config', 'container'),
            'assets/logo.png': ('asset', None), 'data/rows.csv': ('asset', None), 'dist/bundle.js': ('generated', None),
            'docs/guide.md': ('doc', None), 'package-lock.json': ('generated', None), 'package.json': ('config', 'package_manager'),
            'src/cart.test.ts': ('test', None), 'src/cart.ts': ('source', None), 'tests/helpers.py': ('test', None)})
        self.assertEqual(inventory['skipped'], [{'path': '.env', 'reason': 'hidden'},
                                                {'path': 'node_modules', 'reason': 'third_party'}])
        self.assertTrue(all(f['roleBy'] == 'convention' for f in inventory['files']))
        ruled = scan_inventory(self.root, rules=['dist/**=source', 'tests/**=ignored', 'tests/helpers.py=source'])
        by_path = self.by_path(ruled)
        self.assertEqual((by_path['dist/bundle.js']['role'], by_path['dist/bundle.js']['roleBy']), ('source', 'rule'))
        self.assertEqual(by_path['tests/helpers.py']['role'], 'source')  # the last matching rule wins
        self.assertEqual(ruled['rules'], [{'pattern': 'dist/**', 'role': 'source', 'matched': 1},
                                          {'pattern': 'tests/**', 'role': 'ignored', 'matched': 1},
                                          {'pattern': 'tests/helpers.py', 'role': 'source', 'matched': 1}])
        self.assertEqual(ruled['warnings'], [])
        with self.assertRaises(BulkInputError) as caught:
            parse_role_rule('dist/**=design')
        self.assertEqual(caught.exception.code, 'INVALID_RULE')

    def test_the_inventory_is_deterministic_and_carries_no_timestamps(self):
        self.write('a.py', 'X = 1\n')
        self.write('b.py', 'X = 1\n')
        first, second = scan_inventory(self.root), scan_inventory(self.root)
        self.assertEqual(encode_json(first), encode_json(second))
        ids = [f['id'] for f in first['files']]
        self.assertEqual(ids[1], ids[0] + '.2')  # identical bytes, unique IDs in path order
        self.assertEqual(len({fact['id'] for fact in first['facts']}), len(first['facts']))
        self.assertNotIn('createdAt', first)

    def test_conventional_role_for_single_paths(self):
        self.assertEqual(conventional_role('app/models/user_test.py'), ('test', None))
        self.assertEqual(conventional_role('spec/user_spec.rb'), ('test', None))
        self.assertEqual(conventional_role('requirements-dev.txt'), ('config', 'package_manager'))
        self.assertEqual(conventional_role('build/lib/x.py'), ('generated', None))
        self.assertEqual(conventional_role('README.rst'), ('doc', None))
        self.assertEqual(conventional_role('main.go'), ('source', None))
        self.assertEqual(conventional_role('settings.yaml'), ('asset', None))

    def test_git_ignored_files_get_the_ignored_role(self):
        if shutil.which('git') is None:
            self.skipTest('git is not installed')
        self.write('src/app.py', 'def run(): pass\n')
        self.write('local/cache.json', '{}')
        self.write('.gitignore', 'local/\n')
        env = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True, env=env)
        inventory = scan_inventory(self.root)
        self.assertTrue(inventory['git']['used'])
        by_path = self.by_path(inventory)
        self.assertEqual((by_path['local/cache.json']['role'], by_path['local/cache.json']['roleBy']), ('ignored', 'git'))
        self.assertEqual(by_path['src/app.py']['role'], 'source')
        self.assertEqual(inventory['counts']['roles']['ignored'], 1)
        self.assertIsNone(by_path['local/cache.json']['scan'])

    def test_folder_errors_and_limits(self):
        for _ in range(3):
            pass
        self.write('a.py'); self.write('b.py'); self.write('c.py')
        with self.assertRaises(BulkInputError) as caught:
            scan_inventory(self.root, max_files=2)
        self.assertEqual(caught.exception.code, 'TOO_MANY_FILES')
        with self.assertRaises(BulkInputError) as caught:
            scan_inventory(self.root / 'missing')
        self.assertEqual(caught.exception.code, 'FOLDER_MISSING')
        with self.assertRaises(BulkInputError) as caught:
            scan_inventory(self.root, max_files=0)
        self.assertEqual(caught.exception.code, 'INVALID_INVENTORY')


class FactTests(AppCase):
    def test_manifest_facts_name_dependencies_and_script_names_only(self):
        self.write('package.json', '{"name": "shop", "version": "1.2.0", "dependencies": {"react": "^18"}, '
                                   '"devDependencies": {"vitest": "^1"}, "scripts": {"test": "vitest run --secret"}, '
                                   '"engines": {"node": ">=20"}}')
        self.write('pyproject.toml', '[build-system]\nrequires = ["setuptools"]\n\n[project]\nname = "shop-api"\n'
                                     'version = "0.3.0"\nrequires-python = ">=3.10"\ndependencies = [\n  "fastapi>=0.1",  # web\n'
                                     '  "pydantic",\n]\n\n[project.scripts]\nshop = "shop.cli:main"\n')
        self.write('requirements.txt', '# pinned\nrequests==2.0\n-r other.txt\nnumpy>=1 ; python_version > "3"\n')
        self.write('broken/package.json', '{not json')
        inventory = scan_inventory(self.root)
        facts = {(f['path'], f['field'], f['value']) for f in self.facts(inventory, 'manifest')}
        self.assertEqual(facts, {
            ('package.json', 'name', 'shop'), ('package.json', 'version', '1.2.0'), ('package.json', 'runtime', 'node >=20'),
            ('package.json', 'dependency', 'react'), ('package.json', 'devDependency', 'vitest'), ('package.json', 'script', 'test'),
            ('pyproject.toml', 'name', 'shop-api'), ('pyproject.toml', 'version', '0.3.0'), ('pyproject.toml', 'runtime', '>=3.10'),
            ('pyproject.toml', 'dependency', 'fastapi'), ('pyproject.toml', 'dependency', 'pydantic'), ('pyproject.toml', 'script', 'shop'),
            ('requirements.txt', 'dependency', 'numpy'), ('requirements.txt', 'dependency', 'requests')})
        self.assertNotIn('--secret', encode_json(inventory).decode())
        self.assertEqual(self.by_path(inventory)['broken/package.json']['scan'], 'unreadable_manifest')
        self.assertEqual({(f['path'], f['configKind']) for f in self.facts(inventory, 'config')},
                         {('package.json', 'package_manager'), ('pyproject.toml', 'package_manager'),
                          ('requirements.txt', 'package_manager'), ('broken/package.json', 'package_manager')})

    def test_unit_import_and_heading_facts_cite_path_and_line(self):
        self.write('src/cart.ts', 'import { tax } from "./tax";\nimport React from "react";\n\nexport function addItem() {}\n'
                                  'export const LIMIT = 3;\nfunction local() {}\n')
        self.write('src/tax.ts', 'export const tax = 0.1;\n')
        self.write('src/cart.test.ts', 'import { addItem } from "./cart";\ntest("adds an item", () => {});\nit("rejects", () => {});\n')
        self.write('README.md', 'Intro\n\n# Shop\n\n## Cart\ntext\n\n```md\n# not a heading\n```\n')
        self.write('notes.txt', 'plain\n')
        self.write('main.go', 'package main\n')
        inventory = scan_inventory(self.root)
        units = {(f['path'], f['unitKind'], f['name'], f['line']) for f in self.facts(inventory, 'unit')}
        self.assertEqual(units, {('src/cart.ts', 'symbol', 'addItem', 4), ('src/cart.ts', 'symbol', 'LIMIT', 5),
                                 ('src/tax.ts', 'symbol', 'tax', 1), ('src/cart.test.ts', 'test', 'adds an item', 2),
                                 ('src/cart.test.ts', 'test', 'rejects', 3)})
        imports = {(f['path'], f['spec'], f['target'], f['line']) for f in self.facts(inventory, 'import')}
        self.assertEqual(imports, {('src/cart.ts', './tax', 'src/tax.ts', 1), ('src/cart.ts', 'react', None, 2),
                                   ('src/cart.test.ts', './cart', 'src/cart.ts', 1)})
        headings = [(f['level'], f['title'], f['line']) for f in self.facts(inventory, 'heading')]
        self.assertEqual(headings, [(1, 'Shop', 3), (2, 'Cart', 5)])
        by_path = self.by_path(inventory)
        self.assertEqual(by_path['notes.txt']['scan'], 'not_scanned')
        self.assertEqual((by_path['main.go']['language'], by_path['main.go']['scan']), ('go', 'unsupported_language'))
        status = inventory_status(inventory)
        self.assertEqual(status['counts']['facts'], {'heading': 2, 'import': 3, 'unit': 5})
        self.assertEqual([item['path'] for item in status['notScanned']], ['main.go', 'notes.txt'])
        self.assertTrue(all(fact['line'] is None or isinstance(fact['line'], int) for fact in inventory['facts']))

    def test_aliases_java_packages_describe_paths_and_default_exports(self):
        self.write('web/tsconfig.json', '{"files": [], "references": [{"path": "./tsconfig.app.json"}]}')
        self.write('web/tsconfig.app.json', '{\n  "compilerOptions": {\n    /* alias */\n    "paths": {"@/*": ["./src/*"]},\n  },\n}\n')
        self.write('web/src/routes/inbound.tsx', 'import { InboundPage } from "@/pages/InboundPage";\nimport { x } from "@/gone";\n'
                                                 'import React from "react";\n')
        self.write('web/src/pages/InboundPage.tsx', 'const InboundPage = () => null;\nexport default InboundPage;\n')
        self.write('web/src/ui/index.ts', 'export { Select } from "./Select";\n')
        self.write('web/src/ui/Select.tsx', 'export function Select() {}\n')
        self.write('web/src/pages/page.test.ts', 'describe("InboundPage", () => { it("renders", () => {}); });\n')
        self.write('api/src/main/java/com/shop/inbound/InboundController.java',
                   'package com.shop.inbound;\n\nimport com.shop.common.Response;\nimport java.util.List;\n\n'
                   'public class InboundController {\n  enum Inner { A }\n}\n')
        self.write('api/src/main/java/com/shop/common/Response.java', 'package com.shop.common;\npublic record Response(int code) {}\n')
        self.write('api/src/test/java/com/shop/inbound/InboundTest.java',
                   'package com.shop.inbound;\nimport com.shop.inbound.InboundController;\nclass InboundTest {\n'
                   '  @Test\n  @DisplayName("lists inbounds")\n  void lists() {}\n}\n')
        inventory = scan_inventory(self.root)
        imports = {(f['path'], f['spec']): f['target'] for f in self.facts(inventory, 'import')}
        self.assertEqual(imports[('web/src/routes/inbound.tsx', '@/pages/InboundPage')], 'web/src/pages/InboundPage.tsx')
        self.assertIsNone(imports[('web/src/routes/inbound.tsx', '@/gone')], 'an alias that names no file stays null')
        self.assertIsNone(imports[('web/src/routes/inbound.tsx', 'react')])
        self.assertEqual(imports[('api/src/main/java/com/shop/inbound/InboundController.java', 'com.shop.common.Response')],
                         'api/src/main/java/com/shop/common/Response.java')
        self.assertIsNone(imports[('api/src/main/java/com/shop/inbound/InboundController.java', 'java.util.List')])
        self.assertEqual(imports[('api/src/test/java/com/shop/inbound/InboundTest.java', 'com.shop.inbound.InboundController')],
                         'api/src/main/java/com/shop/inbound/InboundController.java')
        units = {(f['path'], f['name']): f for f in self.facts(inventory, 'unit')}
        self.assertTrue(units[('web/src/pages/InboundPage.tsx', 'InboundPage')]['default'])
        self.assertNotIn('default', units[('web/src/ui/Select.tsx', 'Select')])
        self.assertEqual(units[('web/src/ui/index.ts', 'Select')]['form'], 'reexport')
        test = units[('web/src/pages/page.test.ts', 'InboundPage > renders')]
        self.assertEqual(test['describe'], ['InboundPage'])
        java = units[('api/src/main/java/com/shop/inbound/InboundController.java', 'InboundController')]
        self.assertEqual((java['form'], java['package']), ('class', 'com.shop.inbound'))
        self.assertNotIn(('api/src/main/java/com/shop/inbound/InboundController.java', 'Inner'), units, 'nested types are not units')
        self.assertEqual(units[('api/src/main/java/com/shop/common/Response.java', 'Response')]['form'], 'record')
        java_test = units[('api/src/test/java/com/shop/inbound/InboundTest.java', 'lists')]
        self.assertEqual((java_test['unitKind'], java_test['displayName']), ('test', 'lists inbounds'))
        by_path = self.by_path(inventory)
        self.assertEqual(by_path['api/src/main/java/com/shop/common/Response.java']['scan'], 'scanned')
        self.assertEqual(scan_inventory(self.root), inventory, 'deterministic')

    def test_aliases_follow_configs_the_walk_skips_like_code_targets(self):
        from inspan.code.source_scan import MAX_CONFIG_BYTES
        from inspan.code.unit_scan import importers_of
        self.write('tsconfig.json', '{"extends": "./.config/base.json"}')
        self.write('.config/base.json', '{"compilerOptions": {"paths": {"@/*": ["../src/*"]}}}')
        self.write('src/lib/x.ts', 'export const x = 1;\n')
        self.write('src/y.ts', 'import { x } from "@/lib/x";\n')
        self.write('big/tsconfig.json', '{"compilerOptions": {"paths": {"#/*": ["./*"]}}}' + ' ' * MAX_CONFIG_BYTES)
        self.write('big/a.ts', 'export const a = 1;\n')
        self.write('big/b.ts', 'import { a } from "#/a";\n')
        inventory = scan_inventory(self.root)
        self.assertIn('.config', [item['path'].rstrip('/') for item in inventory['skipped']], 'the walk skips the folder')
        imports = {(f['path'], f['spec']): f['target'] for f in self.facts(inventory, 'import')}
        self.assertEqual(imports[('src/y.ts', '@/lib/x')], 'src/lib/x.ts', 'the extended config is read from disk')
        self.assertIsNone(imports[('big/b.ts', '#/a')], 'a config over MAX_CONFIG_BYTES is not read')
        related = importers_of(self.root, ['src/y.ts', 'tsconfig.json'], ['src/lib/x.ts'], {})
        self.assertEqual([item['path'] for item in related], ['src/y.ts'], 'code-targets resolves the same alias')


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name).resolve() / 'app'
        shutil.copytree(TODOLIST, self.app)

    def test_the_index_feeds_the_bulk_ledger_and_a_batch_brief_holds_the_file_text(self):
        inventory = scan_inventory(self.app, rules=['dist/**=source', 'dist/icon.svg=asset'])
        index = inventory_index(inventory)
        checked_index(index)
        self.assertEqual(index['kind'], 'section_index')
        paths = [f['path'] for f in index['files']]
        self.assertIn('README.md', paths)
        self.assertIn('dist/todo.mjs', paths)
        self.assertIn('tests/todo.test.mjs', paths)
        self.assertNotIn('implementation-map.json', paths)  # assets are not batched
        self.assertNotIn('dist/icon.svg', paths)  # the second rule put it back to asset
        self.assertTrue(all(f['classification'] == 'design' for f in index['files']))
        whole = next(f for f in index['files'] if f['path'] == 'dist/todo.mjs')
        self.assertEqual((whole['split'], whole['sections']), ('whole', 1))
        ledger = ledger_init(index, self.app, no_skeleton=True)
        section = next(s['id'] for s in index['sections'] if s['path'] == 'dist/todo.mjs')
        ledger, brief = make_batch(ledger, index, section_ids=[section], batch_id='b_01')
        self.assertIn('export const STATUSES', brief['text'])
        ledger = link_batch(ledger, 'b_01', 'prop_scan_01')
        states = {item['id']: item['state'] for item in ledger_status(ledger, index)['sections']}
        self.assertEqual(states[section], 'batched')

    def test_the_artifact_draft_compiles_against_the_project_and_cites_the_inventory(self):
        inventory = scan_inventory(self.app, rules=['dist/**=source', 'dist/icon.svg=asset'])
        draft = artifact_suggestion(inventory)
        self.assertEqual([op['artifact']['path'] for op in draft['operations']],
                         ['check_design.py', 'dist/app.mjs', 'dist/index.html', 'dist/styles.css', 'dist/todo.mjs', 'serve.py',
                          'tests/test_design_contract.py', 'tests/todo.test.mjs'])
        self.assertTrue(all(op['basis'] == 'source_explicit' and op['artifact']['bindings'] == [] for op in draft['operations']))
        self.assertEqual(check_scan_refs(draft, inventory), ([], []))
        change, _ = compile_proposal(draft, self.app / '.inspan')
        self.assertEqual(len(change['operations']), 8)
        self.assertIsNone(artifact_suggestion(scan_inventory(self.app, rules=['**=asset'])))


class ReferenceCheckTests(AppCase):
    def test_source_explicit_needs_a_real_citation_and_inferred_needs_assumptions(self):
        self.write('README.md', '# Shop\n')
        self.write('src/app.py', 'def run(): pass\n')
        inventory = scan_inventory(self.root)
        heading = next(f['id'] for f in inventory['facts'] if f['kind'] == 'heading')
        file_id = next(f['id'] for f in inventory['files'] if f['path'] == 'src/app.py')
        node = {'layer': 'L0', 'type': 'goal', 'title': 'Shop', 'content': {'description': 'd'}}
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_scan', 'status': 'ready',
                    'summary': 's', 'sourceRefs': ['scan:inventory'], 'operations': [
                        {'opId': 'op_1', 'action': 'create_node', 'basis': 'source_explicit', 'reason': 'r', 'tempId': 'tmp:a',
                         'node': node, 'sourceRefs': [f'scan:{heading} README title']},
                        {'opId': 'op_2', 'action': 'create_node', 'basis': 'source_explicit', 'reason': 'r', 'tempId': 'tmp:b', 'node': node},
                        {'opId': 'op_3', 'action': 'create_node', 'basis': 'inferred', 'reason': 'r', 'tempId': 'tmp:c', 'node': node},
                        {'opId': 'op_4', 'action': 'create_node', 'basis': 'source_explicit', 'reason': 'r', 'tempId': 'tmp:d',
                         'node': node, 'sourceRefs': ['scan:sf_0000000000000000']},
                        {'opId': 'op_5', 'action': 'create_artifact', 'basis': 'source_explicit', 'reason': 'r', 'tempId': 'tmp:e',
                         'artifact': {'path': 'src/app.py', 'bindings': []}},
                        {'opId': 'op_6', 'action': 'create_artifact', 'basis': 'source_explicit', 'reason': 'r', 'tempId': 'tmp:f',
                         'artifact': {'path': 'src/missing.py', 'bindings': []}},
                        {'opId': 'op_7', 'action': 'create_view', 'basis': 'source_explicit', 'reason': 'r', 'tempId': 'tmp:g',
                         'view': {}},
                    ], 'questions': []}
        errors, warnings = check_scan_refs(proposal, inventory)
        self.assertEqual(errors, ['op_2: source_explicit needs a scan:<id> reference to a file or fact of the inventory',
                                  'op_4: unknown scan reference sf_0000000000000000',
                                  'op_6: source_explicit create_artifact names a path that is not in the inventory: src/missing.py'])
        self.assertEqual(warnings, ['inferred operations cite no inventory fact and the Proposal states no assumptions: op_3'])
        proposal['assumptions'] = ['op_3 follows from the module layout']
        proposal['operations'][2]['sourceRefs'] = [f'scan:{file_id}']
        self.assertEqual(check_scan_refs(proposal, inventory)[1], [])
        self.assertEqual(check_scan_refs('nope', inventory), (['proposal must be a JSON object'], []))


class CLITests(TemporaryProject):
    def test_scan_commands_write_new_files_and_validate_proposal_checks_the_inventory(self):
        app = self.directory / 'app'
        shutil.copytree(TODOLIST, app)
        inventory = self.directory / 'inventory.json'
        draft = self.directory / 'artifacts.proposal.json'
        result = json.loads(self.execute('scan', 'inventory', app, '--role', 'dist/**=source', '--role', 'dist/icon.svg=asset',
                                         '--out', inventory, '--suggest-out', draft).stdout)
        self.assertEqual(result['counts']['roles']['source'], 6)
        self.assertEqual(result['counts']['roles']['generated'], 0)
        status = json.loads(self.execute('scan', 'status', inventory).stdout)
        self.assertEqual(status['kind'], 'scan_status')
        index = self.directory / 'index.json'
        indexed = json.loads(self.execute('scan', 'index', inventory, '--out', index).stdout)
        self.assertEqual(indexed['kind'], 'section_index')
        report = json.loads(self.execute('--project', app, 'validate-proposal', draft, '--inventory', inventory).stdout)
        self.assertEqual((report['status'], report['errors'], report['inventory']), ('passed', [], str(inventory)))
        bad = json.loads(draft.read_text(encoding='utf-8'))
        bad['operations'][0]['artifact']['path'] = 'nope.py'
        bad_path = self.save('bad.json', bad)
        report = json.loads(self.execute('--project', app, 'validate-proposal', bad_path, '--inventory', inventory, code=1).stdout)
        self.assertEqual(report['status'], 'failed')
        self.assertIn('not in the inventory', report['errors'][0])
        error = json.loads(self.execute('scan', 'inventory', app, '--out', inventory, code=2).stderr)['error']
        self.assertEqual(error['code'], 'OUTPUT_WRITE_FAILED')
        error = json.loads(self.execute('scan', 'inventory', app, '--role', 'x=nope', code=2).stderr)['error']
        self.assertEqual(error['code'], 'INVALID_RULE')
        error = json.loads(self.execute('--project', app, 'scan', 'status', inventory, code=2).stderr)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        shown = json.loads(self.execute('agent', 'show', 'scanner').stdout)
        self.assertEqual([Path(item['path']).name for item in shown['instructions']], ['common.md', 'scanner.md'])
        self.execute('agent', 'show', 'scanner', '--brief')


if __name__ == '__main__':
    unittest.main()
