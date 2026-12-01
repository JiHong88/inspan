"""source_scan: a deterministic text scan for definitions, test cases and imports; never a parser."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import unittest

from inspan.code.source_scan import ImportContext, java_package, parse_jsonc, resolve_import, scan_source, undeclared_units, unit_presence

JS = b'''// header comment: export const NOT_A_SYMBOL = 1;
/* block
   export function alsoNot() {} */
import { test } from "node:test";
import assert from 'node:assert/strict';
import { addTask, TITLE_MAX_LENGTH } from "../dist/todo.mjs";
import "./setup.mjs";
export * from './shared.js';
const helper = () => 1;
export const LIMIT = 160;
export default class Store {}
export async function* pages() {}
function local() {}
export { local as exported, helper };
exports.cjsName = 1;
module.exports = { one, two: helper };
const lazy = await import("./lazy.mjs");
const req = require('../util');
test("accepted requirement is 160 UTF-16 units", () => {});
it.only('focused case', () => {});
test.skip(`template ${name} case`, () => {});
describe("suite", () => { test("nested case", () => {}); });
  // indented comment: test("commented out", () => {});
'''

PY = b'''"""module docstring"""
import os, json as j
from pathlib import Path
from .todo import add, LIMIT as MAX
from . import sibling
from src.pkg.mod import thing
LIMIT = 120
_private = 1
label: str = "x"
if LIMIT == 120:
    pass


def create(): ...


async def fetch(): ...


class TestThing:
    def test_one(self): ...

    async def test_two(self): ...


def _hidden(): ...
'''


class ScanTests(unittest.TestCase):
    def test_javascript_symbols_exports_tests_and_imports(self):
        scan = scan_source('dist/todo.mjs', JS)
        self.assertEqual(scan['language'], 'javascript')
        symbols = {s['name']: (s['form'], s['exported']) for s in scan['symbols']}
        self.assertEqual(symbols['LIMIT'], ('const', True))
        self.assertEqual(symbols['Store'], ('class', True))
        self.assertEqual(symbols['pages'], ('function', True))
        self.assertEqual(symbols['helper'], ('const', True), 'export { helper } exports the local definition')
        self.assertEqual(symbols['exported'], ('function', True), 'export { local as exported } exports the alias')
        self.assertEqual(symbols['local'], ('function', False))
        self.assertEqual((symbols['cjsName'][1], symbols['one'][1], symbols['two'][1]), (True, True, True))
        self.assertNotIn('NOT_A_SYMBOL', symbols)
        self.assertNotIn('alsoNot', symbols)
        self.assertEqual([t['name'] for t in scan['tests']],
                         ['accepted requirement is 160 UTF-16 units', 'focused case', 'template ${name} case',
                          'suite > nested case'])
        self.assertEqual((scan['tests'][3]['title'], scan['tests'][3]['describe']), ('nested case', ['suite']))
        self.assertTrue(symbols['Store'] and scan['symbols'][1].get('default'), 'export default class is the default export')
        self.assertEqual(scan['tests'][0]['line'], 19)
        self.assertEqual([i['spec'] for i in scan['imports']],
                         ['node:test', 'node:assert/strict', '../dist/todo.mjs', './setup.mjs', './shared.js', './lazy.mjs',
                          '../util'], 'in text order')

    def test_python_symbols_tests_and_imports(self):
        scan = scan_source('src/pkg/mod.py', PY)
        symbols = {s['name']: (s['form'], s['exported']) for s in scan['symbols']}
        self.assertEqual(symbols['LIMIT'], ('const', True))
        self.assertEqual(symbols['_private'], ('variable', False))
        self.assertEqual(symbols['label'], ('variable', True))
        self.assertEqual(symbols['create'], ('function', True))
        self.assertEqual(symbols['fetch'], ('function', True))
        self.assertEqual(symbols['TestThing'], ('class', True))
        self.assertEqual(symbols['_hidden'], ('function', False))
        self.assertNotIn('test_one', symbols, 'methods are not top-level symbols')
        self.assertEqual([t['name'] for t in scan['tests']], ['test_one', 'test_two'])
        self.assertEqual([i['spec'] for i in scan['imports']],
                         ['os', 'json', 'pathlib:Path', '.todo:add', '.todo:LIMIT', '.:sibling', 'src.pkg.mod:thing'],
                         'in text order')

    def test_unsupported_extensions_and_bad_bytes(self):
        self.assertIsNone(scan_source('README.md', b'# export const x = 1\n'))
        self.assertIsNone(scan_source('Makefile', b''))
        scan = scan_source('a.py', b'def ok(): ...\n\xff\xfe def broken(): ...\n')
        self.assertEqual([s['name'] for s in scan['symbols']], ['ok'])
        self.assertEqual(scan_source('empty.ts', b''), {'language': 'typescript', 'symbols': [], 'tests': [], 'imports': [],
                                                       'members': []})
        self.assertEqual(scan_source('E.java', b''), {'language': 'java', 'symbols': [], 'tests': [], 'imports': [], 'members': [],
                                                       'package': None})

    def test_resolution_without_context_is_relative_for_javascript_and_first_party_for_python(self):
        files = {'dist/todo.mjs', 'dist/index.js', 'src/util.ts', 'src/types/index.tsx', 'pkg/__init__.py', 'pkg/mod.py',
                 'src/app/core.py', 'tests/helper.py'}
        exists = files.__contains__
        resolve = lambda importer, spec, language='javascript': resolve_import(importer, spec, language, exists)
        self.assertEqual(resolve('tests/todo.test.mjs', '../dist/todo.mjs'), 'dist/todo.mjs')
        self.assertEqual(resolve('tests/todo.test.mjs', '../dist'), 'dist/index.js')
        self.assertEqual(resolve('src/app.ts', './util'), 'src/util.ts')
        self.assertEqual(resolve('src/app.ts', './util.js'), 'src/util.ts', 'TS sources imported with a .js specifier')
        self.assertEqual(resolve('src/app.ts', './types'), 'src/types/index.tsx')
        self.assertIsNone(resolve('src/app.ts', 'node:test'))
        self.assertIsNone(resolve('src/app.ts', 'lodash'))
        self.assertIsNone(resolve('src/app.ts', '../../outside.js'))
        self.assertIsNone(resolve('src/app.ts', './missing'))
        self.assertEqual(resolve('pkg/other.py', '.mod:thing', 'python'), 'pkg/mod.py')
        self.assertEqual(resolve('pkg/other.py', '.:mod', 'python'), 'pkg/mod.py')
        self.assertEqual(resolve('pkg/sub/deep.py', '..mod:thing', 'python'), 'pkg/mod.py')
        self.assertEqual(resolve('tests/test_x.py', 'pkg.mod:thing', 'python'), 'pkg/mod.py')
        self.assertEqual(resolve('tests/test_x.py', 'pkg', 'python'), 'pkg/__init__.py')
        self.assertEqual(resolve('tests/test_x.py', 'app.core:run', 'python'), 'src/app/core.py', 'src layout')
        self.assertEqual(resolve('tests/test_x.py', 'helper:thing', 'python'), 'tests/helper.py', 'sibling module')
        self.assertIsNone(resolve('tests/test_x.py', 'os.path', 'python'))

    def test_strings_comments_bom_escapes_and_unicode_names(self):
        js = (b'\xef\xbb\xbfexport const FIRST = "http://x/*";\n'
              b'export const AFTER = 1; // trailing comment: test("not a test", () => {})\n'
              b'const end = "*/";\n'
              b'it(\'doesn\\\'t crash\', () => {});\n'
              b'test(`multi\nline`, () => {});\n'
              b'export default class extends Base {}\n'
              b'export function \xed\x95\xa8\xec\x88\x98() {}\n'
              b'const tpl = `/* not a comment */`;\nexport const LAST = 2;\n')
        scan = scan_source('a.ts', js)
        self.assertEqual([s['name'] for s in scan['symbols']], ['FIRST', 'AFTER', 'end', '함수', 'tpl', 'LAST'],
                         'BOM dropped, /* inside strings ignored, "extends" is not a name, Unicode names count')
        self.assertEqual([t['name'] for t in scan['tests']], ["doesn't crash", 'multi\nline'])
        self.assertEqual(scan['tests'][0]['line'], 4)
        py = (b'\xef\xbb\xbfimport os\n'
              b'from .todo import (\n    add,\n    remove,  # comment\n)\n'
              b'from .util import a, \\\n    b\n'
              b'from pkg.mod import *\n'
              b'def \xed\x95\xa8\xec\x88\x98(): ...\n')
        scan = scan_source('a.py', py)
        self.assertEqual([i['spec'] for i in scan['imports']],
                         ['os', '.todo:add', '.todo:remove', '.util:a', '.util:b', 'pkg.mod'])
        self.assertEqual([(s['name'], s['exported']) for s in scan['symbols']], [('함수', True)])

    def test_large_and_hostile_inputs_stay_linear(self):
        dense = b''.join(b'export const V%d = %d;\n' % (i, i) for i in range(120000))
        scan = scan_source('big.js', dense)
        self.assertEqual(len(scan['symbols']), 120000)
        self.assertEqual(scan['symbols'][-1]['line'], 120000)
        self.assertEqual(scan_source('c.js', b'/* x ' * 50000)['symbols'], [], 'one unterminated comment, not many')
        self.assertEqual(scan_source('i.js', b'import ' * 50000)['imports'], [])
        self.assertEqual(scan_source('t.js', b'`' + b'x' * 100000)['symbols'], [], 'unterminated template')
        self.assertEqual(resolve_import('app.py', '.:todo', 'python', {'todo.py'}.__contains__), 'todo.py',
                         'root-level relative import')
        self.assertEqual(resolve_import('app.mjs', './todo.mjs', 'javascript', {'todo.mjs'}.__contains__), 'todo.mjs')
        self.assertEqual(resolve_import('app.mjs', '.', 'javascript', {'index.js'}.__contains__), 'index.js')

    def test_presence_and_candidates(self):
        scan = scan_source('dist/todo.mjs', JS)
        units = [{'id': 'u_1', 'kind': 'symbol', 'name': 'LIMIT'}, {'id': 'u_2', 'kind': 'symbol', 'name': 'GONE'},
                 {'id': 'u_3', 'kind': 'symbol', 'name': 'Page iterator', 'locator': 'pages'},
                 {'id': 'u_4', 'kind': 'test', 'name': 'focused case'}, {'id': 'u_5', 'kind': 'test', 'name': 'renamed case'},
                 {'id': 'u_6', 'kind': 'api', 'name': 'GET /todos'}]
        self.assertEqual([u['state'] for u in unit_presence(units, scan)],
                         ['found', 'missing', 'found', 'found', 'missing', 'not_checked'])
        self.assertEqual([u['state'] for u in unit_presence(units, None)], ['not_checked'] * 6)
        candidates = undeclared_units(units, scan)
        self.assertEqual([(c['kind'], c['name']) for c in candidates], [
            ('symbol', 'Store'), ('symbol', 'exported'), ('symbol', 'helper'), ('symbol', 'cjsName'),
            ('symbol', 'one'), ('symbol', 'two'), ('test', 'accepted requirement is 160 UTF-16 units'),
            ('test', 'template ${name} case'), ('test', 'suite > nested case')])
        self.assertEqual(candidates[-1]['title'], 'nested case', 'a describe-qualified candidate keeps its own title')
        self.assertTrue(all('line' in c for c in candidates))
        self.assertEqual(undeclared_units(units, None), [])
        self.assertEqual([c['name'] for c in undeclared_units([], scan_source('m.py', PY))],
                         ['LIMIT', 'create', 'fetch', 'test_one', 'test_two'],
                         'variables, private names and test container classes are not candidates; test methods are')


TS_EXPORTS = b"""import { api } from './client';
const local = 1;
export { WarehouseSelect } from "./WarehouseSelect";
export { default as Button, type ButtonProps } from './Button';
export type { Role, Label as RoleLabel } from './role';
export * from './everything';
export * as icons from './icons';
export type { UserRole };
export { type Mode, local };
const api2 = create();
export default api2;
"""

DESCRIBE = b"""import { describe, it, test, expect } from 'vitest';
describe('PHASE 3', () => {
  describe("usePagination", () => {
    it('starts at page 1', () => { expect(f(')')).toBe(1); });
    it(`resets ${'('} after change`, () => {});
  });
  describe('useDebounce', () => {
    it('returns the initial value', () => {});
  });
  it('outer case', () => {});
});
test('top level', () => {});
for (const p of pages) test(`page loads: ${p.name}`, async () => {});
test.describe('smoke', () => { test('opens', async () => {}); });
describe.each([1, 2])('table %s', (n) => { it('row case', () => {}); });
"""

JAVA = b"""/* License: class NotAType {} */
package com.app.inbound.controller;

import com.app.common.dto.ApiResponse;
import static com.app.common.Limits.MAX_ROWS;
import com.app.inbound.dto.*;
import java.util.List;

@RestController
@RequestMapping("/api/admin/inbounds")
public class InboundController {
    private static final String TEXT = "class InString {}";
    enum Nested { A }
    @GetMapping("/{id}")
    public ApiResponse get() { return null; }
}

final class Helper {}
record Pair(int a, int b) {}
@interface Marker {}
interface Port {}
"""

JAVA_TEST = b"""package com.app.integration;

import org.junit.jupiter.api.*;
import com.app.inbound.controller.InboundController;

@DisplayName("Inbound scenarios")
class InboundScenarioTest {
    @Test
    @DisplayName("PLANNED -> IN_PROGRESS (keeps \\"state\\")")
    void createAndProgress() {}

    @DisplayName("cancelled stays cancelled")
    @Test
    public void cannotRevive() throws Exception {}

    @ParameterizedTest
    @CsvSource({"a, b", "c, d"})
    void table(String x, String y) {}

    // @Test void commented() {}
    void helper() {}

    @Nested
    class WhenEmpty {
        @org.junit.jupiter.api.Test
        void listsNothing() {}
    }
}
"""


class ExportAndTestContextTests(unittest.TestCase):
    def test_reexports_type_exports_and_the_default_marker(self):
        scan = scan_source('src/ui/index.ts', TS_EXPORTS)
        symbols = {s['name']: (s['form'], s['exported'], s.get('default', False)) for s in scan['symbols']}
        self.assertEqual(symbols['WarehouseSelect'], ('reexport', True, False))
        self.assertEqual(symbols['Button'], ('reexport', True, False), 'export { default as Button } names Button')
        self.assertEqual(symbols['ButtonProps'], ('reexport', True, False), 'inline type modifier is not a name')
        self.assertEqual((symbols['Role'][0], symbols['RoleLabel'][0], symbols['icons'][0]), ('reexport',) * 3)
        self.assertEqual(symbols['UserRole'], ('type', True, False), 'export type { X } of an imported name')
        self.assertEqual(symbols['Mode'], ('type', True, False), 'an inline type modifier makes a type export')
        self.assertEqual(symbols['local'], ('const', True, False))
        self.assertEqual(symbols['api2'], ('const', True, True), 'export default <identifier> marks the local definition')
        self.assertNotIn('type', symbols)
        self.assertNotIn('default', symbols)
        self.assertIn('./everything', [i['spec'] for i in scan['imports']], '`export *` stays an import, with no names')
        self.assertEqual([c['name'] for c in undeclared_units([], scan)], ['local', 'api2'],
                         're-exported names are found but are not candidates: the defining file is their home')
        presence = unit_presence([{'id': 'u_1', 'kind': 'symbol', 'name': 'WarehouseSelect'}], scan)
        self.assertEqual(presence[0]['state'], 'found')
        named = scan_source('a.ts', b'function make() {}\nexport { make as default };\nexport default memo(View);\n')
        self.assertEqual([(s['name'], s['exported'], s.get('default')) for s in named['symbols']], [('make', True, True)],
                         'export { x as default } marks x; an anonymous default expression has no name')

    def test_test_names_carry_the_enclosing_describe_titles(self):
        scan = scan_source('src/__tests__/phase3.test.ts', DESCRIBE)
        self.assertEqual([(t['line'], t['name']) for t in scan['tests']], [
            (4, 'PHASE 3 > usePagination > starts at page 1'),
            (5, "PHASE 3 > usePagination > resets ${'('} after change"),
            (8, 'PHASE 3 > useDebounce > returns the initial value'),
            (10, 'PHASE 3 > outer case'),
            (12, 'top level'),
            (13, 'page loads: ${p.name}'),
            (14, 'smoke > opens'),
            (15, 'row case'),
        ], 'brackets inside strings do not end a describe; a loop-built title is one test with its raw template text; '
           'describe.each titles are not read')
        self.assertEqual((scan['tests'][2]['title'], scan['tests'][2]['describe']),
                         ('returns the initial value', ['PHASE 3', 'useDebounce']))
        self.assertNotIn('describe', scan['tests'][4])
        units = [{'id': 'u_1', 'kind': 'test', 'name': 'returns the initial value'},
                 {'id': 'u_2', 'kind': 'test', 'name': 'PHASE 3 > outer case'},
                 {'id': 'u_3', 'kind': 'test', 'name': 'useDebounce > returns the initial value'}]
        self.assertEqual([u['state'] for u in unit_presence(units, scan)], ['found', 'found', 'missing'],
                         'a test unit matches its own title or the full path, not a partial path')
        names = [c['name'] for c in undeclared_units(units, scan)]
        self.assertNotIn('PHASE 3 > useDebounce > returns the initial value', names, 'declared by its own title')
        self.assertNotIn('PHASE 3 > outer case', names)
        self.assertIn('PHASE 3 > usePagination > starts at page 1', names)
        long_title = (b'describe("outer", () => { describe("' + b'd' * 300 + b'", () => { it("' + b'i' * 90
                      + b'", () => {}); }); });\n')
        test, = scan_source('l.test.js', long_title)['tests']
        self.assertEqual((test['name'], test['describe']), ('d' * 300 + ' > ' + 'i' * 90, ['d' * 300]),
                         'outer titles are dropped when the path would pass the unit name limit')
        test, = scan_source('l.test.js', b'describe("d", () => { it("' + b'i' * 401 + b'", () => {}); });\n')['tests']
        self.assertEqual((test['name'], 'describe' in test), ('i' * 401, False))
        unclosed = scan_source('u.test.js', b'describe("open", () => {\n it("inside", () => {});\n')['tests']
        self.assertEqual(unclosed[0]['name'], 'open > inside')
        quoted = scan_source('s.test.js', b'it("mentions describe(\'foo\') in title", () => {});\n'
                                          b'const t = `describe(\'tpl\')`;\nit("second", () => {});\n')['tests']
        self.assertEqual([t['name'] for t in quoted], ["mentions describe('foo') in title", 'second'],
                         'a describe( inside a string or template is not a call')
        regex = scan_source('r.test.js', b'describe("parser", () => {\n  it("strips", () => { s.replace(/\\(/g, ""); });\n});\n'
                                         b'describe("other", () => { it("y", () => {}); });\nit("top", () => {});\n')['tests']
        self.assertEqual([t['name'] for t in regex], ['parser > strips', 'other > y', 'top'],
                         'unbalanced parentheses fall back to the callback braces')


class JavaScanTests(unittest.TestCase):
    def test_package_top_level_types_and_imports(self):
        scan = scan_source('backend/src/main/java/com/app/inbound/controller/InboundController.java', JAVA)
        self.assertEqual(scan['language'], 'java')
        self.assertEqual(scan['package'], 'com.app.inbound.controller')
        self.assertEqual([(s['name'], s['form'], s['line']) for s in scan['symbols']], [
            ('InboundController', 'class', 11), ('Helper', 'class', 18), ('Pair', 'record', 19),
            ('Marker', 'annotation', 20), ('Port', 'interface', 21)],
            'nested types, names in comments and strings, and members are not top-level types')
        self.assertTrue(all(s['exported'] for s in scan['symbols']))
        self.assertEqual([i['spec'] for i in scan['imports']],
                         ['com.app.common.dto.ApiResponse', 'com.app.common.Limits.MAX_ROWS', 'com.app.inbound.dto.*',
                          'java.util.List'])
        self.assertEqual(scan['tests'], [])
        self.assertEqual([c['name'] for c in undeclared_units([], scan)],
                         ['InboundController', 'Helper', 'Pair', 'Marker', 'Port'])
        units = [{'id': 'u_1', 'kind': 'symbol', 'name': 'InboundController'},
                 {'id': 'u_2', 'kind': 'symbol', 'name': 'Admin API', 'locator': 'com.app.inbound.controller.Port'},
                 {'id': 'u_3', 'kind': 'symbol', 'name': 'Nested'}]
        self.assertEqual([u['state'] for u in unit_presence(units, scan)], ['found', 'found', 'missing'])
        self.assertEqual(java_package(JAVA.decode()), 'com.app.inbound.controller')
        self.assertIsNone(java_package('class Default {}'))

    def test_junit_test_methods_with_display_names(self):
        scan = scan_source('backend/src/test/java/com/app/integration/InboundScenarioTest.java', JAVA_TEST)
        self.assertEqual([(t['name'], t['line'], t.get('displayName')) for t in scan['tests']], [
            ('createAndProgress', 10, 'PLANNED -> IN_PROGRESS (keeps "state")'),
            ('cannotRevive', 14, 'cancelled stays cancelled'),
            ('table', 18, None),
            ('listsNothing', 26, None)])
        self.assertEqual([s['name'] for s in scan['symbols']], ['InboundScenarioTest'])
        self.assertEqual([c['name'] for c in undeclared_units([], scan)],
                         ['createAndProgress', 'cannotRevive', 'table', 'listsNothing'],
                         'the test container class is not a candidate; its test methods are')
        units = [{'id': 'u_1', 'kind': 'test', 'name': 'cancelled stays cancelled'},
                 {'id': 'u_2', 'kind': 'test', 'name': 'helper'}]
        self.assertEqual([u['state'] for u in unit_presence(units, scan)], ['found', 'missing'],
                         'a display name finds a test; a method without @Test is not one')

    def test_java_resolution_by_package_path_and_source_roots(self):
        files = {'backend/src/main/java/com/app/common/dto/ApiResponse.java', 'backend/src/main/java/com/app/common/Limits.java',
                 'backend/src/test/java/com/app/support/Fixtures.java', 'shared/java/com/app/shared/Money.java',
                 'Plain.java'}  # the default package cannot be imported
        exists = files.__contains__
        test_file = 'backend/src/test/java/com/app/integration/InboundScenarioTest.java'
        resolve = lambda spec, importer=test_file, context=None: resolve_import(importer, spec, 'java', exists, context)
        self.assertEqual(resolve('com.app.common.dto.ApiResponse'), 'backend/src/main/java/com/app/common/dto/ApiResponse.java',
                         'a test root sees the main root')
        self.assertEqual(resolve('com.app.common.Limits.MAX_ROWS'), 'backend/src/main/java/com/app/common/Limits.java',
                         'a static member import names its class file')
        self.assertEqual(resolve('com.app.common.Limits.*'), 'backend/src/main/java/com/app/common/Limits.java')
        self.assertEqual(resolve('com.app.support.Fixtures', 'backend/src/main/java/com/app/App.java'),
                         'backend/src/test/java/com/app/support/Fixtures.java')
        self.assertIsNone(resolve('com.app.common.dto.*'), 'a package import names no single file')
        self.assertIsNone(resolve('java.util.List'))
        self.assertIsNone(resolve('com.app.shared.Money'), 'an unknown source root needs the context')
        context = ImportContext()
        context.add_java_file('shared/java/com/app/shared/Money.java', 'com.app.shared')
        context.add_java_file('misplaced/Thing.java', 'com.app.elsewhere')
        self.assertEqual(resolve('com.app.shared.Money', context=context), 'shared/java/com/app/shared/Money.java',
                         'a root learned from a matching package declaration')

    def test_hostile_java_and_describe_inputs_stay_linear(self):
        self.assertEqual(len(scan_source('T.java', b'@Test ' * 50000)['tests']), 0)
        self.assertEqual(len(scan_source('T.java', b'@Test void t() {}\n' * 50000)['tests']), 50000)
        self.assertEqual(len(scan_source('C.java', b'class C {' * 50000)['symbols']), 1)
        self.assertEqual(scan_source('S.java', b'"""' + b'x' * 100000)['symbols'], [])
        nested = b'describe("d", () => {' * 20000 + b'it("deep", () => {});'
        test, = scan_source('n.test.js', nested)['tests']
        self.assertEqual(test['name'], ' > '.join(['d'] * len(test['describe']) + ['deep']))
        self.assertLessEqual(len(test['name']), 400, 'outer titles are dropped to keep the path within the unit name limit')
        self.assertEqual(len(scan_source('p.test.js', b'describe("x", () => {' + b'(' * 100000)['tests']), 0)
        # A stray generic '<' after @Test reads a fixed distance, not up to the next brace (was quadratic).
        self.assertEqual(scan_source('G.java', b'@Test a<' * 50000)['tests'], [])
        self.assertEqual(scan_source('G.java', b'@Test a<b> ' * 40000)['tests'], [])
        generic, = scan_source('G.java', b'class G { @Test public Map<String, List<Integer>> big() {} }')['tests']
        self.assertEqual(generic['name'], 'big')
        # An unterminated string ending in a lone backslash is one match, not a rescan per escaped quote.
        self.assertEqual(scan_source('q.ts', b'`' + b'\\`' * 100000 + b'\\')['tests'], [])
        self.assertEqual(scan_source('q.ts', b'"' + b'\\"' * 100000 + b'\\')['tests'], [])
        self.assertEqual(scan_source('Q.java', b'"""' + b'\\"' * 100000 + b'\\')['tests'], [])
        self.assertIsNone(parse_jsonc('"' + '\\"' * 100000))
        self.assertIsNone(parse_jsonc('"' + '\\",' * 100000 + '\\'))


class AliasResolutionTests(unittest.TestCase):
    FILES = {
        'frontend/tsconfig.json': '{"files": [], "references": [{"path": "./tsconfig.app.json"}, {"path": "./tsconfig.node.json"}]}',
        'frontend/tsconfig.app.json': '{\n  "compilerOptions": {\n    /* Path alias */\n    "paths": {"@/*": ["./src/*"],\n'
                                      '      // exact beats a wildcard\n      "@config": ["./src/config/index.ts"],},\n  },\n}\n',
        'frontend/tsconfig.node.json': '{"compilerOptions": {"types": ["node"]}}',
        'web/tsconfig.base.json': '{"compilerOptions": {"baseUrl": "./src", "paths": {"~lib/*": ["lib/*", "fallback/*"]}}}',
        'web/tsconfig.json': '{"extends": "./tsconfig.base", "compilerOptions": {"strict": true}}',
        'web/packages/ui/tsconfig.json': '{"extends": ["../../tsconfig.base.json", "@tsconfig/strictest"],'
                                         ' "compilerOptions": {"paths": {"#ui/*": ["../packages/ui/src/*"]}}}',
        'mobile/jsconfig.json': '{"extends": "expo/tsconfig.base", "compilerOptions": {"baseUrl": "."}}',
        'loop/tsconfig.json': '{"extends": "./tsconfig.json", "compilerOptions": {"paths": {"@/*": ["./src/*"]}}}',
        'broken/tsconfig.json': '{"compilerOptions": ',
    }
    SOURCES = {'frontend/src/features/inbound/pages/InboundListPage.tsx', 'frontend/src/shared/lib/utils.ts',
               'frontend/src/shared/types/index.ts', 'frontend/src/config/index.ts', 'frontend/src/config.ts',
               'web/src/lib/date.ts', 'web/src/fallback/money.ts', 'web/src/components/Card.tsx',
               'web/packages/ui/src/Button.tsx', 'mobile/src/api/client.ts', 'loop/src/a.ts', 'broken/src/b.ts'}

    def resolve(self, importer, spec):
        exists = (set(self.FILES) | self.SOURCES).__contains__
        return resolve_import(importer, spec, 'typescript', exists, ImportContext(self.FILES.get))

    def test_paths_from_referenced_configs_resolve_like_relative_imports(self):
        route = 'frontend/src/routes/_authenticated/inbound/index.tsx'
        self.assertEqual(self.resolve(route, '@/features/inbound/pages/InboundListPage'),
                         'frontend/src/features/inbound/pages/InboundListPage.tsx')
        self.assertEqual(self.resolve(route, '@/shared/lib/utils'), 'frontend/src/shared/lib/utils.ts')
        self.assertEqual(self.resolve(route, '@/shared/types'), 'frontend/src/shared/types/index.ts', 'index probing')
        self.assertEqual(self.resolve(route, '@/shared/lib/utils.js'), 'frontend/src/shared/lib/utils.ts')
        self.assertEqual(self.resolve(route, '@config'), 'frontend/src/config/index.ts')
        self.assertIsNone(self.resolve(route, '@/shared/missing'), 'an alias that names no file stays unresolved')
        self.assertIsNone(self.resolve(route, 'react'))
        self.assertIsNone(self.resolve(route, '@tanstack/react-router'))
        self.assertIsNone(resolve_import(route, '@/shared/lib/utils', 'typescript', self.SOURCES.__contains__),
                          'without a context only relative specifiers resolve')

    def test_base_url_extends_chains_and_the_nearest_config(self):
        self.assertEqual(self.resolve('web/src/app.ts', '~lib/date'), 'web/src/lib/date.ts', 'paths relative to baseUrl')
        self.assertEqual(self.resolve('web/src/app.ts', '~lib/money'), 'web/src/fallback/money.ts', 'the next target')
        self.assertEqual(self.resolve('web/src/app.ts', 'components/Card'), 'web/src/components/Card.tsx', 'bare baseUrl import')
        self.assertEqual(self.resolve('web/packages/ui/src/index.ts', '#ui/Button'), 'web/packages/ui/src/Button.tsx',
                         'own paths relative to the inherited baseUrl')
        self.assertEqual(self.resolve('web/packages/ui/src/index.ts', 'components/Card'), 'web/src/components/Card.tsx',
                         'baseUrl inherited through an array extends; a package entry is skipped')
        self.assertIsNone(self.resolve('web/packages/ui/src/index.ts', '~lib/date'),
                          'the nearest config replaces inherited paths with its own')
        self.assertEqual(self.resolve('mobile/App.tsx', 'src/api/client'), 'mobile/src/api/client.ts')
        self.assertEqual(self.resolve('loop/src/b.ts', '@/a'), 'loop/src/a.ts', 'a self-extending config still reads its own options')
        self.assertIsNone(self.resolve('broken/src/c.ts', '@/b'), 'an unreadable config gives no aliases')
        self.assertIsNone(self.resolve('elsewhere/x.ts', '@/b'), 'no config above the importer')

    def test_jsonc_comments_and_trailing_commas(self):
        self.assertEqual(parse_jsonc('{"a": "http://x//y", /* c */ "b": [1, 2,], // d\n}'), {'a': 'http://x//y', 'b': [1, 2]})
        self.assertIsNone(parse_jsonc('{'))
        self.assertIsNone(parse_jsonc(None))


if __name__ == '__main__':
    unittest.main()
