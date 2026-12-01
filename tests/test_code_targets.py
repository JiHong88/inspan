"""code-targets: where to look in code for one Node, with evidence levels. A pointer, never proof."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import subprocess

from git_support import GitFixture
from test_artifact_model import binding
from test_artifact_units import UnitCase, scoped, unit
from test_cli import CLI
from inspan.core.artifact_observation import record_artifact_observation
from inspan.code.code_targets import code_targets
from inspan.core.query import ModelQuery


class CodeTargetTests(GitFixture, UnitCase):
    def bookings(self):
        """One API file with two scoped units, a whole-file binding and a test binding for n_prd_003."""
        self.app_file('src/api.py', b'def create(): ...\ndef cancel(): ...\n')
        aid, _, _ = self.create_units(
            [unit('tmp:create', 'POST /bookings'), unit('tmp:cancel', 'DELETE /bookings/{id}')],
            [scoped('tmp:create', path='/content/endpoints/0'), scoped('tmp:cancel', path='/content/endpoints/1'),
             binding()], suffix='api')
        self.app_file('tests/test_api.py', b'def test_create(): ...\n')
        tid, _, _ = self.create_units([unit('tmp:case', 'test_create', kind='test')],
                                      [scoped('tmp:case', relation='verifies', path='/content/endpoints/0')],
                                      suffix='tests', path='tests/test_api.py')
        return aid, tid

    def test_no_binding_is_reported_as_no_link_not_as_missing_implementation(self):
        result = code_targets(self.project, 'n_dom_002')
        self.assertEqual((result['status'], result['targets']), ('no_links', []))
        self.assertIn('not missing implementation', result['note'])
        self.assertEqual(result['authority'], 'pointer_only')

    def test_changed_paths_order_scoped_matches_first_and_hide_nothing(self):
        aid, tid = self.bookings()
        result = code_targets(self.project, 'n_prd_003', ['/content/endpoints/0/request'])
        order = [(t['match'], t['relation'], t['unit']['name'] if t['unit'] else None) for t in result['targets']]
        self.assertEqual(order, [
            ('path', 'implements', 'POST /bookings'),
            ('path', 'verifies', 'test_create'),
            ('unscoped', 'implements', None),
            ('other_path', 'implements', 'DELETE /bookings/{id}'),
        ])
        self.assertEqual(result['summary'], {'files': 2, 'units': 3, 'implements': 3, 'verifies': 1, 'observed': 0,
                                             'missingUnits': 0, 'related': 0})
        states = {(t['path'], t['unit']['name'] if t['unit'] else None): t['unitState'] for t in result['targets']}
        self.assertEqual(states, {('src/api.py', 'POST /bookings'): 'not_checked', ('src/api.py', None): None,
                                  ('src/api.py', 'DELETE /bookings/{id}'): 'not_checked',
                                  ('tests/test_api.py', 'test_create'): 'found'})
        unordered = code_targets(self.project, 'n_prd_003')
        self.assertEqual(len(unordered['targets']), 4)
        self.assertTrue(all(t['match'] is None for t in unordered['targets']))
        self.assertEqual({t['scope'] for t in unordered['targets']}, {'unit', 'file'})

    def test_unit_state_and_related_importers_point_where_to_look(self):
        self.app_file('src/todo.py', b'LIMIT = 120\n\n\ndef add(): ...\n')
        aid, _, _ = self.create_units([unit('tmp:limit', 'LIMIT', kind='symbol'), unit('tmp:gone', 'OLD_NAME', kind='symbol')],
                                      [scoped('tmp:limit'), scoped('tmp:gone')], suffix='todo', path='src/todo.py')
        self.app_file('tests/test_todo.py', b'from src.todo import LIMIT\n\n\ndef test_limit(): ...\n')
        tid, _, _ = self.register([binding('n_feat_012', relation='verifies')], path='tests/test_todo.py', suffix='tests')
        self.app_file('src/app.py', b'from .todo import add\nfrom os import path\n')
        self.app_file('src/other.py', b'import json\n')
        self.app_file('src/sub/deep.py', b'from ..todo import add\n')
        self.app_file('docs/notes.md', b'import src/todo.py\n')
        self.register([binding('n_dom_002')], path='docs/notes.md', suffix='docs')
        result = code_targets(self.project, 'n_prd_003')
        self.assertEqual({t['unit']['name']: t['unitState'] for t in result['targets']}, {'LIMIT': 'found', 'OLD_NAME': 'missing'})
        self.assertEqual(result['summary']['missingUnits'], 1)
        self.assertEqual([(r['path'], r['imports'], r['artifactId']) for r in result['related']],
                         [('tests/test_todo.py', ['src/todo.py'], tid)], 'without Git only registered files are scanned')
        self.assertEqual(result['related'][0]['evidence'], 'inferred')
        self.init_git()
        related = code_targets(self.project, 'n_prd_003')['related']
        self.assertEqual([(r['path'], r['artifactId']) for r in related], [('src/app.py', None), ('tests/test_todo.py', tid)],
                         'with Git, unregistered files in the target folders are scanned too; src/other.py imports nothing '
                         'bound, src/sub/ is not a target folder, and a registered .md file is never scanned')
        self.assertIn('not links', code_targets(self.project, 'n_prd_003')['note'])

    def test_related_follows_tsconfig_aliases_and_java_packages(self):
        self.app_file('web/tsconfig.json', b'{"files": [], "references": [{"path": "./tsconfig.app.json"}]}')
        self.app_file('web/tsconfig.app.json', b'{"compilerOptions": {\n  // alias\n  "paths": {"@/*": ["./src/*"]},\n}}\n')
        self.app_file('web/src/pages/InboundPage.tsx', b'export default function InboundPage() {}\n')
        page, _, _ = self.register([binding()], path='web/src/pages/InboundPage.tsx', suffix='page')
        self.app_file('web/src/routes/inbound.tsx', b'import InboundPage from "@/pages/InboundPage";\n')
        route, _, _ = self.register([binding('n_dom_002')], path='web/src/routes/inbound.tsx', suffix='route')
        self.app_file('api/src/main/java/com/shop/inbound/InboundService.java',
                      b'package com.shop.inbound;\n\npublic class InboundService {}\n')
        service, _, _ = self.create_units([unit('tmp:svc', 'InboundService', kind='symbol')], [scoped('tmp:svc')],
                                          suffix='service', path='api/src/main/java/com/shop/inbound/InboundService.java')
        self.app_file('api/src/test/java/com/shop/inbound/InboundServiceTest.java',
                      b'package com.shop.inbound;\n\nimport com.shop.inbound.InboundService;\n\nclass InboundServiceTest {\n'
                      b'    @Test\n    void creates() {}\n}\n')
        test, _, _ = self.create_units([unit('tmp:case', 'creates', kind='test'), unit('tmp:old', 'removed', kind='test')],
                                       [scoped('tmp:case', node='n_dom_002', relation='verifies'),
                                        scoped('tmp:old', node='n_dom_002', relation='verifies')],
                                       suffix='javatest', path='api/src/test/java/com/shop/inbound/InboundServiceTest.java')
        result = code_targets(self.project, 'n_prd_003')
        self.assertEqual({t['unit']['name']: t['unitState'] for t in result['targets'] if t['unit']}, {'InboundService': 'found'})
        self.assertEqual([(r['path'], r['imports'], r['artifactId']) for r in result['related']], [
            ('api/src/test/java/com/shop/inbound/InboundServiceTest.java',
             ['api/src/main/java/com/shop/inbound/InboundService.java'], test),
            ('web/src/routes/inbound.tsx', ['web/src/pages/InboundPage.tsx'], route)])
        states = {t['unit']['name']: t['unitState'] for t in code_targets(self.project, 'n_dom_002')['targets'] if t['unit']}
        self.assertEqual(states, {'creates': 'found', 'removed': 'missing'}, 'Java test units are checked like Python and JS')
        self.assertTrue(page and service)

    def test_evidence_is_observed_only_while_the_latest_observation_is_current(self):
        aid, _ = self.bookings()
        levels = lambda: {t['artifactId']: t['evidence'] for t in code_targets(self.project, 'n_prd_003')['targets']}
        self.assertEqual(levels()[aid]['level'], 'declared')
        self.assertEqual(levels()[aid]['observation']['state'], 'unobserved')
        record_artifact_observation(self.project, aid, outside=None)
        self.assertEqual(levels()[aid]['level'], 'observed')
        self.assertEqual(levels()[aid]['observation']['scope'], 'file')
        self.app_file('src/api.py', b'def create(): ...\ndef cancel(): changed\n')
        stale = levels()[aid]
        self.assertEqual((stale['level'], stale['observation']['state']), ('declared', 'changed'))
        self.assertIn('file_changed', stale['observation']['staleReasons'])

    def test_missing_file_stays_listed_as_declared(self):
        aid, _, _ = self.create_units([unit('tmp:create', 'POST /bookings')], [scoped('tmp:create')],
                                      path='src/not_written_yet.py')
        target, = code_targets(self.project, 'n_prd_003')['targets']
        self.assertEqual((target['artifactId'], target['evidence']['level']), (aid, 'declared'))
        self.assertEqual(target['evidence']['observation']['state'], 'missing')

    def test_query_rejects_unknown_nodes_and_non_pointer_paths(self):
        query = ModelQuery(self.project)
        with self.assertRaises(KeyError):
            query.get_code_targets('n_missing_node')
        with self.assertRaises(ValueError):
            query.get_code_targets('n_prd_003', ['content/endpoints'])

    def test_cli_matches_the_api_and_reports_invalid_input(self):
        self.bookings()
        run = lambda *args: subprocess.run([*CLI, 'code-targets', *args, '--project', str(self.project)],
                                           capture_output=True, text=True, encoding='utf-8', timeout=60)
        done = run('n_prd_003', '--changed-path', '/content/endpoints/1')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), code_targets(self.project, 'n_prd_003', ['/content/endpoints/1']))
        bad = run('n_prd_003', '--changed-path', 'endpoints')
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(json.loads(bad.stderr)['error']['code'], 'INVALID_INPUT')


if __name__ == '__main__':
    import unittest
    unittest.main()
