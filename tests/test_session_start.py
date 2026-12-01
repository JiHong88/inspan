"""`inspan context` without a Node: the session-start bundle, and the compact default of the listing commands.

Loop-12 sessions repeated config, types, rules and content-schemas reads (rules --path 25-27 times a run) and read
28-81 KB of list/get/edges/artifacts JSON per session. The bundle answers the start in one small read; each part
equals the answer of the command it replaces.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import shlex
import unittest

from types import SimpleNamespace
from unittest.mock import patch

from test_gui_focus import edge_record, node_record, put
from test_rule_scope_query import rules_fixture
from inspan.cli import main as cli
from inspan.core.model_store import read_snapshot
from inspan.report import session_start


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main([*map(str, args)])
    return code, out.getvalue(), err.getvalue()


class BundleCase(unittest.TestCase):
    def setUp(self):
        self.store = rules_fixture(self)
        self.app = self.store.parent
        self.project_arg = shlex.quote(str(self.app))

    def inspan(self, *args, code=0, raw=False):
        status, out, err = run('--project', self.app, *args)
        self.assertEqual(status, code, err or out)
        if code:
            return json.loads(err)['error']
        return out if raw else json.loads(out)


class SessionStartTests(BundleCase):
    def test_the_bundle_holds_what_the_start_reads_and_each_part_equals_its_command(self):
        before = read_snapshot(self.store)
        bundle = self.inspan('context', '--format', 'json')
        self.assertEqual(bundle['kind'], 'session_start')
        summary = self.inspan('config', '--summary')
        self.assertEqual({key: bundle[key] for key in summary}, summary)
        # Live rules with a scope, key and title only (the deprecated one governs nothing).
        listed = self.inspan('rules')['rules']
        self.assertEqual([(r['nodeId'], r['key'], r['title']) for r in bundle['rules']],
                         [(r['nodeId'], r['key'], r['title']) for r in listed if r['lifecycle'] != 'deprecated'])
        self.assertNotIn('n_rule_old', [r['nodeId'] for r in bundle['rules']])
        types = self.inspan('types')
        for layer, entries in types['layers'].items():
            self.assertEqual(bundle['nodeTypes'][layer][:len(entries)], [e['type'] for e in entries])
        self.assertEqual(bundle['edgeTypes'], ['depends_on', 'implements', 'verifies', 'constrained_by', 'related_to'])
        items = self.inspan('open-items', '--summary', '--format', 'json')
        items.pop('exitCode')  # the driver's key on stdout, not the summary's
        self.assertEqual(bundle['openItems'], items)
        self.assertEqual(bundle['model']['files'], 11)
        self.assertEqual(bundle['pending'], [])
        self.assertNotIn('scope', bundle)
        self.assertEqual(bundle['details']['contentSchema'], f'inspan content-schemas --node KEY --project {self.project_arg}')
        self.assertEqual(read_snapshot(self.store), before, 'read-only')

    def test_the_text_bundle_is_small_and_names_where_the_details_are(self):
        text = self.inspan('context', raw=True)
        self.assertLess(len(text.encode('utf-8')), 4096)
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith('Inspan session start: '))
        self.assertIn('decider person (effective person); loop mode off', lines[1])
        self.assertIn('RULE-001 Rule RULE-001', text)
        self.assertIn('Edge types: depends_on, implements, verifies, constrained_by, related_to', text)
        self.assertIn('Open items: ', text)
        self.assertIn('Gates: loop ', text)
        self.assertTrue(lines[-1].startswith('Details when needed: '))
        # Loop-12 round 6: sessions looked for the Proposal format in sections, `schema --def`, the whole
        # `types --content` and old Proposals. The details line names the example and one type's shape first.
        self.assertTrue(lines[-1].startswith('Details when needed: Proposal format: inspan schema proposal --example; '
                                             f"a new Node's fields: inspan types --content TYPE --project {self.project_arg}; "),
                        lines[-1])
        self.assertTrue(lines[-1].endswith(f'inspan content-schemas --node KEY --project {self.project_arg}'), lines[-1])
        self.assertNotIn('important keep', text)  # no Node of this model marks a value important

    def test_the_summary_keeps_the_index_and_counts_and_drops_the_lists(self):
        # Loop-13: each later builder session re-read the whole bundle (7-17 KB). --summary is its short form.
        full, short = self.inspan('context', raw=True), self.inspan('context', '--summary', raw=True)
        self.assertLess(len(short), len(full))
        self.assertTrue(short.startswith('Inspan session start: '))
        self.assertIn('RULE-001 Rule RULE-001', short)  # the rules with a scope stay, and the Node index
        self.assertIn('Open items: ', short)
        self.assertIn('Gates: loop ', short)
        for gone in ('Node types: ', 'Edge types: ', 'Details when needed: ', '  - '):
            self.assertNotIn(gone, short)
        self.assertTrue(short.splitlines()[-1].startswith('Details: inspan context (without --summary)'), short)
        self.assertIn('--summary shortens the text bundle',
                      self.inspan('context', '--summary', '--format', 'json', code=2)['message'])
        self.assertIn('--summary goes with the session-start bundle',
                      self.inspan('context', 'RULE-001', '--summary', code=2)['message'])

    def test_an_important_value_shows_with_the_line_that_keeps_it(self):
        node = json.loads(self.inspan('get', 'RULE-001', raw=True))
        put(self.store, {**node, 'content': {**node['content'],
                                             'x-important': [{'path': '/content/statement', 'value': 'Use braces',
                                                              'why': 'the person said so'}]}})
        text = self.inspan('context', raw=True)
        self.assertIn('  RULE-001 L5 note Rule RULE-001 (draft; important /content/statement="Use braces")\n', text)
        self.assertIn("  important values change only on the person's yes; a request against one: keep it, do the "
                      'rest, record it before any Proposal: inspan important keep KEY --path PATH --asked '
                      f"'<request>' --reason '<why>' --project {self.project_arg}\n", text)

    def test_a_scope_adds_the_rules_and_bindings_of_each_file_and_the_schema_of_each_node(self):
        bundle = self.inspan('context', '--format', 'json', '--path', 'frontend/src/cart/hooks/useCart.ts',
                             '--path', 'new/file.ts', '--node', 'RULE-001')
        hook, new = bundle['scope']['paths']
        answer = self.inspan('rules', '--path', 'frontend/src/cart/hooks/useCart.ts')
        self.assertEqual(hook['rules'], [{'node': r['key'], 'judgement': r['judgement']} for r in answer['rules']])
        self.assertEqual(hook['bindings'], [{'node': 'RULE-001', 'relation': 'deviates', 'status': 'confirmed'},
                                            {'node': 'RULE-001', 'relation': 'follows', 'status': 'suggested'}])
        self.assertEqual((new['registered'], new['bindings'], new['rules']), (False, [], []))
        [node] = bundle['scope']['nodes']
        self.assertEqual((node['nodeId'], node['key'], node['layer']), ('n_rule_braces', 'RULE-001', 'L5'))
        text = self.inspan('context', '--path', 'frontend/src/cart/hooks/useCart.ts', raw=True)
        self.assertIn('frontend/src/cart/hooks/useCart.ts: bound RULE-001 deviates, RULE-001 follows (suggested); '
                      'rules RULE-001 mixed', text)

    def test_options_of_the_other_form_and_bad_scopes_are_refused(self):
        self.assertEqual(self.inspan('context', '--depth', '2', code=2)['code'], 'INVALID_INPUT')
        self.assertEqual(self.inspan('context', '--max-chars', '900', code=2)['code'], 'INVALID_INPUT')
        for flag in (('--path', 'a.py'), ('--node', 'RULE-001'), ('--format', 'json')):
            with self.subTest(flag=flag):
                error = self.inspan('context', 'RULE-001', *flag, code=2)
                self.assertEqual(error['code'], 'INVALID_INPUT')
                self.assertIn('session-start bundle', error['message'])
        self.assertEqual(self.inspan('context', '--node', 'NOPE-404', code=2)['code'], 'INVALID_INPUT')
        self.assertEqual(self.inspan('context', '--path', '../outside.py', code=2)['code'], 'INVALID_FILE_PATH')
        # The neighbourhood read is unchanged.
        self.assertEqual(self.inspan('context', 'RULE-001', '--depth', '0')['root'], 'n_rule_braces')


class NodeIndexTests(BundleCase):
    """Round 3: right after the bundle, sessions read `list --details` and `edges --details` (up to 900 lines with
    head/sed paging) because the bundle held only counts. It now indexes every Node and suggested Edge, one line
    each, within a byte budget."""

    def test_the_bundle_indexes_every_node_and_every_suggested_edge(self):
        put(self.store, edge_record('e_suggested', 'n_rule_braces', 'n_prd_003', status='suggested'))
        bundle = self.inspan('context', '--format', 'json')
        listed = self.inspan('list')
        self.assertEqual(sorted(row['node'] for row in bundle['nodeIndex']),
                         sorted(node.get('key') or node['id'] for node in listed if node['lifecycle'] != 'deprecated'))
        self.assertEqual(bundle['nodesMore'], {})
        by_key = {node.get('key') or node['id']: node for node in listed}
        for row in bundle['nodeIndex']:
            node = by_key[row['node']]
            self.assertEqual((row['layer'], row['type'], row['title'], row['lifecycle']),
                             (node['layer'], node['type'], node['title'], node['lifecycle']))
        layers = [row['layer'] for row in bundle['nodeIndex']]
        self.assertEqual(layers, sorted(layers))
        suggested = self.inspan('edges', '--status', 'suggested')
        self.assertEqual([row['id'] for row in bundle['suggestedEdges']], sorted(edge['id'] for edge in suggested))
        self.assertEqual(bundle['suggestedEdgesMore'], 0)
        [edge] = [row for row in bundle['suggestedEdges'] if row['id'] == 'e_suggested']
        self.assertEqual((edge['from'], edge['to'], edge['type']), ('RULE-001', by_key_of(listed, 'n_prd_003'),
                                                                    'depends_on'))
        text = self.inspan('context', raw=True)
        self.assertIn(f"Nodes (key layer type title; confirmed unless (draft) or (estimate qi_…) is shown; Nodes: "
                      f"inspan get KEY --project {self.project_arg} (several keys in one call, run alone, never beside cat; --brief: key, id, revision, layer, type, title, lifecycle; "
                      f"--path /content/FIELD: those values only) or inspan context KEY --project {self.project_arg}):", text)
        self.assertEqual(bundle['details']['values'], f'inspan get KEY --path /content/FIELD --project {self.project_arg}')
        self.assertNotIn('RULE-002 L5', text)
        self.assertIn(f"  e_suggested depends_on RULE-001 -> {edge['to']}: n_rule_braces to n_prd_003\n", text)
        self.assertLess(len(text.encode('utf-8')), 8192)

    def test_a_node_line_names_its_important_paths_and_cuts_a_long_title(self):
        nodes = {'n_a': {'id': 'n_a', 'key': 'DOM-001', 'layer': 'L1', 'type': 'business_rule', 'lifecycle': 'draft',
                         'title': 'x' * 80, 'content': {'x-important': [{'path': '/content/limit', 'value': 3,
                                                                         'why': 'keep'}]}},
                 'n_b': {'id': 'n_b', 'layer': 'L0', 'type': 'goal', 'lifecycle': 'approved', 'title': 'Goal'},
                 'n_c': {'id': 'n_c', 'key': 'DOM-002', 'layer': 'L1', 'type': 'glossary', 'lifecycle': 'draft',
                         'title': 'Term'}}
        rows, more = session_start._node_index(SimpleNamespace(nodes=nodes), set())
        self.assertEqual(more, {})
        self.assertEqual([row['node'] for row in rows], ['n_b', 'DOM-001', 'DOM-002'])  # a Node without a key: its ID
        self.assertEqual(rows[1]['important'], ['/content/limit'])
        self.assertEqual(rows[1]['importantValues'], ['3'])
        self.assertEqual(len(rows[1]['title']), session_start.TITLE_CHARS)
        self.assertTrue(rows[1]['title'].endswith('…'))
        self.assertEqual(session_start._index_line(rows[0]), '  n_b L0 goal Goal')
        self.assertEqual(session_start._index_line(rows[1]),
                         f"  DOM-001 L1 business_rule {rows[1]['title']} (draft; important /content/limit=3)")
        # Loop-12 round 6 (t06, t10): a request against a kept value re-read the Node to see the value; the index
        # line shows it, cut to VALUE_CHARS as compact JSON.
        nodes['n_a']['content']['x-important'][0]['value'] = {'text': 'y' * 80}
        [row] = [row for row in session_start._node_index(SimpleNamespace(nodes=nodes), set())[0]
                 if row['node'] == 'DOM-001']
        self.assertEqual(len(row['importantValues'][0]), session_start.VALUE_CHARS)
        self.assertTrue(row['importantValues'][0].startswith('{"text":"yyy') and row['importantValues'][0].endswith('…'))

    def test_a_big_model_lists_the_scope_first_then_a_share_of_each_layer_and_counts_the_rest(self):
        for i in range(30):
            put(self.store, node_record(f'n_more_{i:03d}', f'MORE-{i:03d}', 'L1', f'Another Node {i}'))
            put(self.store, edge_record(f'e_more_{i:03d}', f'n_more_{i:03d}', 'n_rule_braces', status='suggested'))
        with patch.object(session_start, 'INDEX_BYTES', 400), patch.object(session_start, 'EDGE_BYTES', 300):
            bundle = self.inspan('context', '--format', 'json', '--node', 'MORE-029')
            text = self.inspan('context', '--node', 'MORE-029', raw=True)
        shown = [row['node'] for row in bundle['nodeIndex']]
        self.assertIn('MORE-029', shown)  # the scope's Node is kept although it sorts last
        self.assertEqual(len(shown) + sum(bundle['nodesMore'].values()), sum(n['lifecycle'] != 'deprecated' for n in self.inspan('list')))
        self.assertEqual(len({row['layer'] for row in bundle['nodeIndex']}),
                         len({node['layer'] for node in self.inspan('list')}), 'every layer keeps a share')
        lines = sum(len(session_start._index_line(row).encode('utf-8')) + 1
                    for row in bundle['nodeIndex'])
        self.assertLessEqual(lines, 400)
        more = ', '.join(f'{layer} {count}' for layer, count in bundle['nodesMore'].items())
        self.assertIn(f"  … {sum(bundle['nodesMore'].values())} more ({more}): inspan list --layer LAYER "
                      f"--project {self.project_arg}\n", text)
        self.assertGreater(bundle['suggestedEdgesMore'], 0)
        self.assertEqual(len(bundle['suggestedEdges']) + bundle['suggestedEdgesMore'], 30)
        self.assertIn(f"  … {bundle['suggestedEdgesMore']} more: inspan edges --status suggested --project {self.project_arg}",
                      text)


def by_key_of(nodes, node_id):
    [node] = [node for node in nodes if node['id'] == node_id]
    return node.get('key') or node_id


class CompactListingTests(BundleCase):
    def test_listings_default_to_identity_status_and_summary_and_details_prints_documents(self):
        for command in ('list', 'edges', 'views', 'artifacts'):
            with self.subTest(command=command):
                compact, full = self.inspan(command), self.inspan(command, '--details')
                self.assertEqual(self.inspan(command, '--summary'), compact)
                self.assertEqual(len(compact), len(full))
                for short, whole in zip(compact, full):
                    self.assertEqual(short['id'], whole['id'])
                    for key, value in short.items():  # a kept field keeps its name; its value is the document's
                        if key not in ('bindings', 'condition', 'unitCount'):
                            self.assertEqual(value, whole[key], key)
                with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):  # a usage error, exit 2
                    cli.main(['--project', str(self.app), command, '--summary', '--details'])
        nodes = self.inspan('list')
        self.assertTrue(all('content' not in node for node in nodes))
        self.assertTrue(all('content' in node for node in self.inspan('list', '--details')))
        [hook] = self.inspan('artifacts', '--path', 'frontend/src/cart/hooks/useCart.ts')
        self.assertEqual(hook['bindings'], [{'nodeKey': 'RULE-001', 'relation': 'deviates', 'status': 'confirmed'},
                                            {'nodeKey': 'RULE-001', 'relation': 'follows', 'status': 'suggested',
                                             'unitId': 'u_hook'}])
        self.assertEqual(hook['unitCount'], 1)
        [stale] = self.inspan('artifacts', '--path', 'backend/a/b/D.java')
        self.assertEqual(set(stale['condition']), {'state'})

    def test_artifacts_for_a_few_files_list_their_units(self):
        # Round 3: a rename sent sessions to `get a_…` (refused) and then `artifacts --path … --details`.
        [hook] = self.inspan('artifacts', '--path', 'frontend/src/cart/hooks/useCart.ts')
        [unit] = self.inspan('artifacts', '--path', 'frontend/src/cart/hooks/useCart.ts', '--details')[0]['units']
        self.assertEqual(hook['units'], [f"{unit['id']} {unit['kind']} {unit['name']}"])
        many = self.inspan('artifacts', '--path', '**')  # more files than UNIT_FILES: counts only
        self.assertGreater(len(many), 3)
        self.assertTrue(all('units' not in item for item in many))
        self.assertTrue(all('units' not in item for item in self.inspan('artifacts')))


if __name__ == '__main__':
    unittest.main()
