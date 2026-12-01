"""Unit checks for non-code files (SQL, CSS, config keys, shell) and Python class members.

Design gap from an end-to-end run on a large real project: SQL tables declared as `symbol` units stayed `not_checked`, and config
keys, CSS tokens and shell functions had no way to be checked. They stay `symbol` units with a naming convention.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from pathlib import Path
import tempfile
import time
import unittest

from inspan.code.source_scan import scan_source, undeclared_units, unit_presence
from inspan.code.text_scan import scan_text, text_language_of, unit_key
from inspan.code.unit_scan import check_artifact_units, summarize_units


def names(scan):
    return [s['name'] for s in scan['symbols']]


def states(names_or_units, scan):
    units = [u if isinstance(u, dict) else {'name': u} for u in names_or_units]
    units = [{'id': f'u_{i:03d}', 'kind': 'symbol', **u} for i, u in enumerate(units)]
    return {u['name']: u['state'] for u in unit_presence(units, scan)}


SQL = b'''-- CREATE TABLE commented_out (id INT);
/* CREATE TABLE also_commented (id INT); */
CREATE TABLE `inventory` (
  `id` INT NOT NULL,
  note VARCHAR(20) DEFAULT 'CREATE TABLE in_a_string (x INT)'
);
create table if not exists app."Order Line" (id int);
CREATE OR REPLACE VIEW v_stock AS SELECT 1;
CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS idx_inventory_sku ON inventory (sku);
CREATE INDEX ON inventory (location_id);
CREATE FUNCTION touch() RETURNS trigger AS $$ BEGIN CREATE TABLE in_a_body (x int); END $$ LANGUAGE plpgsql;
CREATE TRIGGER trg_touch BEFORE UPDATE ON inventory FOR EACH ROW EXECUTE FUNCTION touch();
CREATE PROCEDURE [dbo].[sp_restock] AS SELECT 1;
# CREATE TABLE mysql_comment (id INT);
'''


class SqlTests(unittest.TestCase):
    def test_ddl_object_names_are_read_outside_comments_strings_and_bodies(self):
        scan = scan_text('db/schema.sql', SQL)
        self.assertEqual(scan['language'], 'sql')
        self.assertEqual(names(scan), ['inventory', 'Order Line', 'app.Order Line', 'v_stock', 'idx_inventory_sku', 'touch',
                                       'trg_touch', 'dbo.sp_restock', 'sp_restock'])
        self.assertEqual({s['form'] for s in scan['symbols']}, {'table', 'view', 'index', 'function', 'trigger', 'procedure'})
        self.assertEqual(scan['symbols'][0]['line'], 3)

    def test_presence_is_case_insensitive_and_reads_a_create_locator(self):
        scan = scan_text('db/schema.sql', SQL)
        result = states([{'name': 'Inventory'}, {'name': 'stock table', 'locator': 'CREATE TABLE `inventory`'},
                         {'name': 'app.order line'}, {'name': '"Order Line"'}, {'name': 'commented_out'},
                         {'name': 'in_a_string'}, {'name': 'in_a_body'}, {'name': 'mysql_comment'}, {'name': 'ON'},
                         {'name': 'dropped', 'locator': 'CREATE TABLE `dropped`'}], scan)
        self.assertEqual(result, {'Inventory': 'found', 'stock table': 'found', 'app.order line': 'found',
                                  '"Order Line"': 'found', 'commented_out': 'missing', 'in_a_string': 'missing',
                                  'in_a_body': 'missing', 'mysql_comment': 'missing', 'ON': 'missing', 'dropped': 'missing'})
        self.assertEqual(unit_key('sql', 'CREATE TABLE IF NOT EXISTS `a`.`B`'), 'a.b')
        self.assertEqual(undeclared_units([], scan), [], 'non-code names are never candidates')


class CssTests(unittest.TestCase):
    def test_tokens_and_selectors(self):
        css = b'''/* .commented { --not-a-token: 1; } */
:root { --color-primary: #2563eb; --radius: 4px }
@theme { --width-sidebar: 240px; }
div.card > .card-title, #app { color: #fff; background: url(data:image/png;base64,AAA{}); content: ".in-string {"; }
@media (min-width: 640px) { .btn-primary:hover { color: var(--color-primary); } }
@keyframes spin { from { opacity: 0.5 } to { opacity: 1 } }
@property --angle { syntax: '<angle>'; }
.md\\:flex { display: flex }
'''
        scan = scan_text('src/app.css', css)
        self.assertEqual(names(scan), ['--color-primary', '--radius', '--width-sidebar', '#app', '.card', '.card-title',
                                       '.btn-primary', 'spin', '--angle', '.md\\:flex'])
        self.assertEqual(states(['--color-primary', '.card', '#app', '.commented', '--not-a-token', '#fff', '.in-string',
                                 '.5', '--color-secondary'], scan),
                         {'--color-primary': 'found', '.card': 'found', '#app': 'found', '.commented': 'missing',
                          '--not-a-token': 'missing', '#fff': 'missing', '.in-string': 'missing', '.5': 'missing',
                          '--color-secondary': 'missing'})

    def test_scss_and_less(self):
        scss = b'''// .line-comment { }
$primary: #333;
%card-base { padding: 1rem; }
.panel-#{$name} { a { color: $primary; } &__title { } }
@mixin respond($bp) { @media (min-width: $bp) { @content; } }
.link { background: url(//cdn.example.com/x.png); }
'''
        self.assertEqual(names(scan_text('a.scss', scss)), ['$primary', '%card-base', 'respond', '.link'])
        self.assertEqual(names(scan_text('a.less', b'@brand: #f00;\n.btn { color: @brand; }\n')), ['@brand', '.btn'])
        self.assertEqual(names(scan_text('a.css', b'$x: 1;\n// .shown { }\n')), ['.shown'],
                         '`$` variables and `//` comments are SCSS/Less only: plain CSS has neither')


class ConfigTests(unittest.TestCase):
    def test_json_keys_are_dotted_paths_and_arrays_are_not_read_into(self):
        data = b'''{
  // comments and trailing commas are accepted
  "build": {"production": {"channel": "production", "env": {"API_TOKEN": "secret-value"}}},
  "plugins": [{"name": "inside-array"}],
  "a.b": {"c": 1},
}'''
        scan = scan_text('mobile/eas.json', data)
        self.assertEqual(names(scan), ['build', 'build.production', 'build.production.channel', 'build.production.env',
                                       'build.production.env.API_TOKEN', 'plugins', 'a.b', 'a.b.c'])
        self.assertEqual(scan['symbols'][2]['line'], 3)
        self.assertNotIn('secret-value', repr(scan), 'values are never read into the result')
        self.assertEqual(states(['build.production.channel', 'build.production', 'plugins.name', 'build.staging'], scan),
                         {'build.production.channel': 'found', 'build.production': 'found', 'plugins.name': 'missing',
                          'build.staging': 'missing'})

    def test_yaml_keys(self):
        data = b'''# key: commented
spring:
  datasource:
    url: jdbc:mysql://db/app   # trailing: comment
    "pool size": 10
  jpa.hibernate.ddl-auto: validate
jobs:
  - name: in-a-sequence
    steps: []
script: |
  fake: key
  - item
after: 1
---
second: doc
'''
        self.assertEqual(names(scan_text('application.yml', data)),
                         ['spring', 'spring.datasource', 'spring.datasource.url', 'spring.datasource.pool size',
                          'spring.jpa.hibernate.ddl-auto', 'jobs', 'script', 'after', 'second'])

    def test_toml_properties_and_env_example(self):
        toml = b'''title = "x"
[tool.poetry]
name = "inspan"  # name = comment
description = """
fake = "inside a multi-line string"
"""
[tool.poetry.dependencies]
"python" = "^3.11"
site.url = "https://x"
[[bin]]
name = "in-array-table"
'''
        self.assertEqual(names(scan_text('pyproject.toml', toml)),
                         ['title', 'tool', 'tool.poetry', 'tool.poetry.name', 'tool.poetry.description',
                          'tool.poetry.dependencies', 'tool.poetry.dependencies.python', 'tool.poetry.dependencies.site',
                          'tool.poetry.dependencies.site.url', 'bin'])
        properties = b'# a.comment=1\nspring.datasource.url=jdbc:x \\\n  continued=value\napp.name : app\n! bang=comment\n'
        self.assertEqual(names(scan_text('application.properties', properties)),
                         ['spring', 'spring.datasource', 'spring.datasource.url', 'app', 'app.name'])
        env = b'# COMMENTED=1\nDB_HOST=localhost\nexport DB_PASSWORD=change-me\n'
        scan = scan_text('.env.example', env)
        self.assertEqual(names(scan), ['DB_HOST', 'DB_PASSWORD'])
        self.assertNotIn('change-me', repr(scan))

    def test_a_real_env_file_is_never_read(self):
        for path in ('.env', 'backend/.env', '.env.local', '.env.production', 'notes.md'):
            self.assertIsNone(text_language_of(path), path)
        for path in ('.env.example', 'backend/.env.sample', 'prod.env.template', '.env.dist'):
            self.assertEqual(text_language_of(path), 'dotenv', path)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / '.env').write_text('DB_PASSWORD=real-secret\n')
            check = check_artifact_units(root, {'id': 'a_env', 'path': '.env',
                                                'units': [{'id': 'u_1', 'kind': 'symbol', 'name': 'DB_PASSWORD'}]})
            self.assertEqual(check['scan'], {'state': 'unsupported'})
            self.assertEqual(check['units'][0]['state'], 'not_checked')
            self.assertNotIn('real-secret', repr(check))


class ShellTests(unittest.TestCase):
    def test_functions_and_exported_variables(self):
        data = b'''#!/usr/bin/env bash
# fake_comment() { :; }
export AWS_PROFILE=app AWS_REGION="ap-northeast-2"
export -f cleanup
declare -x DEPLOY_ENV=prod
local NOT_EXPORTED=1
cleanup() {
  echo "fake_string() {"
}
function deploy {
  cat <<-'EOF'
	heredoc_fn() { :; }
	export IN_HEREDOC=1
	EOF
}
log_ok()  { echo ok; }
echo ${#items[@]} # count
'''
        scan = scan_text('infra/aws-env.sh', data)
        self.assertEqual(names(scan), ['AWS_PROFILE', 'AWS_REGION', 'DEPLOY_ENV', 'cleanup', 'deploy', 'log_ok'])
        self.assertEqual(states(['$AWS_PROFILE', 'cleanup()', 'heredoc_fn', 'IN_HEREDOC', 'NOT_EXPORTED', 'fake_string'],
                                scan),
                         {'$AWS_PROFILE': 'found', 'cleanup()': 'found', 'heredoc_fn': 'missing', 'IN_HEREDOC': 'missing',
                          'NOT_EXPORTED': 'missing', 'fake_string': 'missing'})


class PrivateAndMemberTests(unittest.TestCase):
    def test_python_class_members_are_checkable_but_not_candidates(self):
        data = b'''class Service(Base,
              Mixin):
    """Docstring.

    def not_a_member(self): ...
    """
    limit = 3
    timeout: float = 1.0
    name: str

    @property
    def total(self):
        inner = 1
        return call(
    argument=2)

    async def _refresh(self): ...

    class Config:
        nested_attr = 1

    if DEBUG:
        flag = True


def _private_helper(): ...
'''
        scan = scan_source('svc.py', data)
        self.assertEqual([m['name'] for m in scan['members']],
                         ['Service.limit', 'Service.timeout', 'Service.name', 'Service.total', 'Service._refresh',
                          'Service.Config'])
        # Python members need their owner: a bare `total` is a top-level name (review fix).
        self.assertEqual(states(['Service.total', 'total', '_refresh', 'Service._refresh', 'Service.Config', 'Config',
                                 'inner', 'argument', 'not_a_member', 'nested_attr', '_private_helper'], scan),
                         {'Service.total': 'found', 'total': 'missing', '_refresh': 'missing', 'Service._refresh': 'found',
                          'Service.Config': 'found',
                          'Config': 'missing', 'inner': 'missing', 'argument': 'missing', 'not_a_member': 'missing',
                          'nested_attr': 'missing', '_private_helper': 'found'})
        self.assertEqual([c['name'] for c in undeclared_units([], scan)], ['Service'], 'members and private names are not candidates')

    def test_non_exported_javascript_and_private_java_members_are_checkable(self):
        js = scan_source('a.ts', b'function localHelper() {}\nconst internalMap = { key: 1 };\nexport const api = 1;\n')
        self.assertEqual(states(['localHelper', 'internalMap', 'internalMap.key'], js),
                         {'localHelper': 'found', 'internalMap': 'found', 'internalMap.key': 'found'})
        self.assertEqual([c['name'] for c in undeclared_units([], js)], ['api'])
        java = scan_source('A.java', b'class A { private int count; private void reset() {} }\n')
        self.assertEqual(states(['A.count', 'reset'], java), {'A.count': 'found', 'reset': 'found'})


class UnitScanTests(unittest.TestCase):
    def test_check_and_summary_read_text_files_without_candidates(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'db').mkdir()
            (root / 'db/schema.sql').write_bytes(SQL)
            artifact = {'id': 'a_sql', 'path': 'db/schema.sql',
                        'units': [{'id': 'u_1', 'kind': 'symbol', 'name': 'inventory', 'locator': 'CREATE TABLE `inventory`'},
                                  {'id': 'u_2', 'kind': 'symbol', 'name': 'gone'}, {'id': 'u_3', 'kind': 'store', 'name': 'x'}]}
            check = check_artifact_units(root, artifact)
            self.assertEqual(check['scan'], {'state': 'scanned'})
            self.assertEqual([u['state'] for u in check['units']], ['found', 'missing', 'not_checked'])
            self.assertEqual((check['candidates'], check['moreCandidates']), ([], 0))
            summary = summarize_units([check])
            self.assertEqual((summary['status'], summary['found'], summary['missing'], summary['notChecked']),
                             ('checked', 1, 1, 1))


class LinearTimeTests(unittest.TestCase):
    def test_hostile_inputs_stay_linear(self):
        cases = [('a.sql', b"'" + b'x' * 200000), ('b.sql', b'$$' + b'CREATE TABLE x (a int);' * 20000),
                 ('c.sql', b''.join(b'CREATE TABLE t%d (id int);\n' % i for i in range(50000))),
                 ('a.css', b'.a{' * 100000), ('b.scss', b'"' + b'x' * 200000), ('a.json', b'{"a":' * 50000),
                 ('b.json', b'"' + b'x' * 200000), ('a.yml', b''.join(b' ' * i + b'k%d:\n' % i for i in range(2000))),
                 ('a.toml', b'"""' + b'x = 1\n' * 50000), ('a.sh', b'<<EOF\n' * 50000), ('b.sh', b'f() {\n' * 50000),
                 ('a.properties', b'k=v\\\n' * 50000)]
        for path, data in cases:
            started = time.perf_counter()
            scan_text(path, data)
            self.assertLess(time.perf_counter() - started, 3, path)
        self.assertEqual(len(scan_text('c.sql', cases[2][1])['symbols']), 50000)


if __name__ == '__main__':
    unittest.main()
