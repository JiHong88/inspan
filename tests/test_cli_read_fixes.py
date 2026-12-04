"""Read commands a Modeling Agent needs: edge, types, schema, `get` on an Edge ID, and a closed stdout pipe; and the
command forms round-3 sessions guessed (each works or fails naming the right command), with the hint line under an
argparse usage error."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))

from inspan.cli import main as cli
from inspan.cli import common as cli_common
from inspan.cli import query as cli_query
from project_support import minimal_project


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main([*map(str, args)])
    return code, out.getvalue(), err.getvalue()


class ReadCommandTests(unittest.TestCase):
    def setUp(self):
        self.store = minimal_project(self)

    def test_edge_reads_one_edge_and_get_points_edge_ids_to_it(self):
        code, out, err = run('--project', self.store, 'edge', 'e_001')
        self.assertEqual((code, err), (0, ''))
        edge = json.loads(out)
        self.assertEqual((edge['id'], edge['from'], edge['to']), ('e_001', 'n_prd_003', 'n_dom_002'))
        code, out, err = run('--project', self.store, 'get', 'e_001')  # get reads an Edge ID as edge does
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(json.loads(out), edge)
        code, _, err = run('--project', self.store, 'get', 'e_missing')  # e_ prefix alone is enough for the hint
        error = json.loads(err)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('unknown node e_missing', error['message'])
        self.assertIn('inspan edge', error['message'])
        code, _, err = run('--project', self.store, 'get', 'n_missing')  # unchanged for other IDs
        self.assertEqual(json.loads(err)['error']['message'], 'unknown node n_missing')
        code, _, err = run('--project', self.store, 'edge', 'n_dom_002')
        self.assertEqual(code, 2)
        self.assertIn('use inspan get', json.loads(err)['error']['message'])
        code, _, err = run('--project', self.store, 'edge', 'e_missing')
        self.assertEqual(json.loads(err)['error']['message'], 'unknown edge e_missing')

    def test_types_lists_catalog_types_with_bindings_and_unlisted_model_types(self):
        node = json.loads((self.store / 'model/nodes/n_dom_002.json').read_text(encoding='utf-8'))
        node.update(id='n_custom_001', key='CUSTOM-001', type='custom_thing')
        (self.store / 'model/nodes/n_custom_001.json').write_text(json.dumps(node, ensure_ascii=False), encoding='utf-8')
        code, out, err = run('--project', self.store, 'types')
        self.assertEqual((code, err), (0, ''))
        result = json.loads(out)
        self.assertEqual(list(result['layers']), [f'L{i}' for i in range(7)])
        self.assertIn('Advisory', result['description'])
        l1 = {item['type']: item for item in result['layers']['L1']}
        self.assertEqual(l1['domain_rule']['contentSchema'], 'core.state-machine@0.0.1')
        self.assertEqual((l1['domain_rule']['nodes'], l1['domain_rule']['inCatalog']), (1, True))
        self.assertIsNone(l1['glossary']['contentSchema'])
        l6 = {item['type']: item for item in result['layers']['L6']}
        self.assertEqual(l6['feature_spec']['aliasOf'], 'feature_specification')
        self.assertEqual(result['typesNotInCatalog'],
                         [{'layer': 'L1', 'type': 'custom_thing', 'nodes': 1, 'contentSchema': None}])
        code, out, _ = run('--project', self.store, 'types', '--layer', 'L2')
        self.assertEqual(list(json.loads(out)['layers']), ['L2'])
        self.assertEqual(json.loads(out)['typesNotInCatalog'], [])

    def test_schema_prints_bundled_schemas_without_a_project(self):
        for name in ('proposal', 'node', 'edge', 'view'):
            with self.subTest(name=name):
                code, out, err = run('schema', name)
                self.assertEqual((code, err), (0, ''))
                expected = json.loads((ROOT / 'schemas' / f'{name}.schema.json').read_text(encoding='utf-8'))
                self.assertEqual(json.loads(out), expected)
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(['schema', 'config'])
        code, _, err = run('--project', self.store, 'schema', 'node')
        self.assertEqual(code, 2)


class GuessedCommandTests(unittest.TestCase):
    """Loop-12 round 3: forms sessions typed that failed. Each now works, or its error names the right command."""

    def setUp(self):
        self.store = minimal_project(self)

    def ok(self, *args):
        code, out, err = run('--project', self.store, *args)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def ok_bare(self, *args):
        code, out, err = run(*args)
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def refused(self, *args):
        code, _, err = run('--project', self.store, *args)
        self.assertEqual(code, 2)
        return json.loads(err)['error']

    def usage_error(self, *args):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stop:
            cli.main(['--project', str(self.store), *args])
        self.assertEqual(stop.exception.code, 64)
        return err.getvalue()

    def test_get_reads_view_ids_takes_details_and_points_other_ids_to_their_command(self):
        self.assertEqual(self.ok('get', 'v_case_overview'), self.ok('view', 'v_case_overview'))
        self.assertEqual(self.ok('get', 'DOM-002', '--details'), self.ok('get', 'DOM-002'))
        for ref, command in (('chg_0042', 'inspan trace chg_0042'), ('a_missing', 'inspan artifacts --path'),
                             ('v_missing', 'inspan views')):
            with self.subTest(ref=ref):
                error = self.refused('get', ref)
                self.assertEqual(error['code'], 'INVALID_INPUT')
                self.assertIn(f'unknown node {ref}; it looks like', error['message'])
                self.assertIn(command, error['message'])

    def test_trace_and_diff_of_a_node_name_log_node_and_log_takes_the_node_as_its_argument(self):
        for command in ('trace', 'diff'):
            with self.subTest(command=command):
                error = self.refused(command, 'DOM-002')
                self.assertEqual(error['code'], 'UNKNOWN_CHANGESET')
                self.assertIn('DOM-002 is a Node, not a ChangeSet: inspan log --node DOM-002 --summary', error['message'])
        self.assertEqual(self.refused('trace', 'chg_none')['message'], 'unknown ChangeSet: chg_none')
        self.assertEqual(self.ok('log', 'DOM-002'), self.ok('log', '--node', 'DOM-002'))
        self.assertEqual(self.ok('log', 'DOM-002', '--node', 'n_dom_002'), self.ok('log', '--node', 'DOM-002'))
        self.assertEqual(self.refused('log', 'DOM-002', '--node', 'FEAT-012')['code'], 'INVALID_INPUT')

    def test_types_content_takes_a_type_and_context_node_takes_details(self):
        whole = self.ok('types', '--content')
        one = self.ok('types', '--content', 'domain_rule')
        self.assertEqual(list(one['layers']), ['L1'])
        self.assertEqual([line.split(' ')[0] for line in one['layers']['L1']], ['domain_rule'])
        self.assertEqual(len(one['contentShapes']), 1)
        builtin = self.ok_bare('types', '--builtin', '--content', 'business_rule')
        self.assertEqual(list(builtin['contentShapes']), ['core.business-rule@0.0.1'])
        self.assertGreater(len(self.ok_bare('types', '--builtin', '--content')['contentShapes']), 1)
        self.assertEqual(len(whole['contentShapes']), len(one['contentShapes']))  # this project binds one schema
        self.assertEqual(self.refused('types', '--content', 'nope')['code'], 'INVALID_INPUT')
        # Several types in one read: their lines and shapes, the shared parts once (Loop-12 round 6, t01).
        two = self.ok_bare('types', '--builtin', '--content', 'business_rule', 'domain_rule')
        self.assertEqual(sorted(line.split(' ')[0] for lines in two['layers'].values() for line in lines),
                         ['business_rule', 'domain_rule'])
        self.assertEqual(len(two['contentShapes']), 2)
        self.assertEqual(two['edgeTypes'], builtin['edgeTypes'])
        self.assertEqual(self.refused('types', '--content', 'domain_rule', 'nope')['code'], 'INVALID_INPUT')
        small = self.ok('context', 'DOM-002', '--max-chars', '1500')
        self.assertTrue(small['omittedContentIds'])
        full = self.ok('context', 'DOM-002', '--details')
        self.assertEqual(full['omittedContentIds'], [])
        self.assertEqual(self.refused('context', 'DOM-002', '--details', '--max-chars', '900')['code'], 'INVALID_INPUT')
        # The default budget grows to the required metadata of a hub Node instead of failing; a budget given stays.
        hub = self.ok('context', 'DOM-002')
        self.assertNotIn('maxCharsRaised', hub)
        with patch.object(cli_query, 'CONTEXT_MAX_CHARS', 50):
            raised = self.ok('context', 'DOM-002')
        self.assertGreater(raised['maxCharsRaised'], 50)
        self.assertEqual(raised['nodes'], hub['nodes'])
        self.assertEqual(self.refused('context', 'DOM-002', '--max-chars', '50')['code'], 'INVALID_INPUT')
        self.assertIn('--details goes with NODE', self.refused('context', '--details')['message'])

    def test_implementation_check_takes_format_json(self):
        args = cli.parser().parse_args(['implementation-check', 'chg_0042', '--format', 'json'])
        self.assertEqual(args.format, 'json')
        self.assertIn("invalid choice: 'text'", self.usage_error('implementation-check', 'chg_0042', '--format', 'text'))

    def test_a_usage_error_prints_the_subcommand_usage_and_a_hint(self):
        text = self.usage_error('validate-proposal', 'x.json', '--project')
        self.assertIn('usage: ', text)
        self.assertIn('error: argument --project: expected one argument', text)
        self.assertIn('hint: --project takes the application folder (e.g. --project .); without it the project is '
                      'found from the working directory', text)
        text = self.usage_error('search', 'cart', '--details')
        self.assertTrue(text.startswith(f'usage: {cli.program_name()} search '), text)
        self.assertIn('error: unrecognized arguments: --details', text)
        self.assertIn(f'hint: {cli.program_name()} search --help lists its arguments and options', text)
        self.assertIn('hint: did you mean trace', self.usage_error('trac', 'chg_0042'))
        self.assertIn(f'hint: {cli.program_name()} --help lists the commands', self.usage_error('rag'))

    def test_options_joined_in_one_argument_say_so(self):
        # zsh does not split B="--bind a=K --bind b=K" in `inspan finish $C $B`: one word reaches the parser.
        code, out, err = run('--project', self.store, 'finish', 'chg_0042', '--bind a.mjs=K --bind b.mjs=K', '--ai', 'x')
        self.assertEqual((code, out), (2, ''))
        error = json.loads(err)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('several options were passed as one argument', error['message'])
        self.assertIn('"${B[@]}"', error['message'])
        self.assertIsNone(cli.joined_options(['finish', 'c', '--reason', '--odd words', '--ran', '0', '--',
                                              'sh', '-c', '--x y']))
        self.assertIsNone(cli.joined_options(['get', 'KEY', '--path', '/content/x']))
        arity = cli.option_arity(cli.parser())
        self.assertEqual(cli.joined_options(['finish', 'c', '--bind a.mjs=K'], arity), '--bind a.mjs=K')
        self.assertEqual(cli.joined_options(['finish', 'c', '--frob x --bind b=K'], arity), '--frob x --bind b=K')
        # `--opt=value with spaces` is one option and its value.
        self.assertIsNone(cli.joined_options(['finish', 'c', '--reason=Keep the rows'], arity))
        self.assertIsNone(cli.joined_options(['--project=/a b/app', 'get', 'KEY'], arity))
        # The second word of an option taking two is its value, whatever it starts with.
        self.assertIsNone(cli.joined_options(['finish', 'c', '--ai', 'x', '--reason', 'r', '--evidence', 'abc123',
                                              '--strict flag removed in commit'], arity))
        self.assertIsNone(cli.joined_options(['finish', 'c', '--confirm-edge', 'e_1', '--because it holds'], arity))
        code, _, err = run('--project', self.store, 'finish', 'chg_0042', '--reason=Keep the rows')
        self.assertNotIn('several options were passed', err)


class ExternalCommandParsingTests(unittest.TestCase):
    def test_finish_accepts_options_before_or_after_the_change_id(self):
        external = ['python', '-m', 'unittest', '--format', 'json', '--project', 'outside', '--ran', '9']
        for prefix in (['finish', 'chg_0042', '--ran', '0'], ['finish', '--ran', '0', 'chg_0042']):
            with self.subTest(prefix=prefix):
                args = cli.parser().parse_args(['--project', 'app', *prefix, '--', *external])
                self.assertEqual(args.change_set_id, 'chg_0042')
                self.assertEqual(args.argv, external)
                self.assertEqual((args.ran, args.format, args.project), (0, 'text', Path('app')))

    def test_fix_keeps_external_options_in_the_recorded_command(self):
        external = ['node', '--test', '--test-name-pattern', 'two words']
        args = cli.parser().parse_args(['fix', '--ran', '0', '--output', 'design/test.out', '--', *external])
        self.assertEqual(args.argv, external)
        self.assertEqual((args.ran, args.output), (0, Path('design/test.out')))

    def test_finish_keeps_a_literal_separator_inside_the_recorded_command(self):
        external = ['npm', 'test', '--', '--runInBand']
        for prefix in (['finish', 'chg_0042', '--ran', '0'], ['finish', '--ran', '0', 'chg_0042'],
                       ['fix', '--ran', '0']):
            with self.subTest(prefix=prefix):
                args = cli.parser().parse_args([*prefix, '--', *external])
                self.assertEqual(args.argv, external)

    def test_unknown_inspan_options_before_the_separator_are_still_rejected(self):
        for prefix in (['finish', 'chg_0042'], ['fix'], ['validate']):
            with self.subTest(prefix=prefix), redirect_stderr(io.StringIO()) as error:
                with self.assertRaises(SystemExit) as raised:
                    cli.parser().parse_args([*prefix, '--unknown', 'value', '--', 'python', '-m', 'unittest'])
                self.assertEqual(raised.exception.code, 64)
                self.assertIn('unrecognized arguments: --unknown', error.getvalue())

    def test_a_first_separator_after_command_words_is_still_consumed(self):
        for prefix in (['finish', 'chg_0042'], ['fix']):
            with self.subTest(prefix=prefix):
                args = cli.parser().parse_args([*prefix, 'npm', 'test', '--', '--runInBand'])
                self.assertEqual(args.argv, ['npm', 'test', '--runInBand'])

    def test_reusing_the_parser_does_not_reuse_separator_state(self):
        parser = cli.parser()
        explicit = ['finish', '--ran', '0', 'chg_0042', '--', 'npm', 'test', '--', '--runInBand']
        for _ in range(2):
            self.assertEqual(parser.parse_args(explicit).argv, ['npm', 'test', '--', '--runInBand'])
            implicit = ['finish', 'chg_0042', 'npm', 'test', '--', '--runInBand']
            self.assertEqual(parser.parse_args(implicit).argv, ['npm', 'test', '--runInBand'])

    def test_optional_command_and_separator_before_change_id_keep_their_meaning(self):
        self.assertEqual(cli.parser().parse_args(['finish', 'chg_0042']).argv, [])
        args = cli.parser().parse_args(['finish', '--', 'chg_0042', 'python', '-m', 'unittest'])
        self.assertEqual((args.change_set_id, args.argv), ('chg_0042', ['python', '-m', 'unittest']))


class BrokenPipeTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'a closed pipe raises EINVAL, not EPIPE, on Windows')
    def test_closed_stdout_exits_141_without_an_error_envelope(self):
        read_fd, write_fd = os.pipe()
        os.close(read_fd)  # the reader is gone before the child starts, like `| head` after its lines
        try:
            process = subprocess.Popen([sys.executable, '-m', 'inspan', 'schema', 'proposal'],
                                       stdout=write_fd, stderr=subprocess.PIPE, cwd=ROOT,
                                       env=dict(os.environ, PYTHONPATH=str(ROOT / 'src')))
        finally:
            os.close(write_fd)
        _, err = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 141)
        self.assertEqual(err, b'')

    def test_closed_stdout_in_process_returns_141(self):
        def broken(*args, **kwargs):
            raise BrokenPipeError(32, 'Broken pipe')
        err = io.StringIO()
        with patch.object(cli_common, 'print_json', side_effect=broken), redirect_stdout(io.StringIO()), redirect_stderr(err):
            self.assertEqual(cli.main(['schema', 'node']), 141)
        self.assertEqual(err.getvalue(), '')

    def test_broken_pipe_while_reading_files_stays_a_store_error(self):
        with patch.object(cli_query, 'bundled_schema', side_effect=BrokenPipeError(32, 'Broken pipe')):
            code, _, err = run('schema', 'node')
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(err)['error']['code'], 'STORE_ERROR')


class SchemaDefinitionTests(unittest.TestCase):
    """`schema <name> --def <entry>`: one operation's shape instead of the whole schema (a host used to pipe it into python)."""

    def test_one_definition_carries_the_definitions_it_references(self):
        full = json.loads(run('schema', 'proposal')[1])
        code, out, _ = run('schema', 'proposal', '--def', 'updateNode')
        self.assertEqual(code, 0)
        part = json.loads(out)
        self.assertEqual(part['$ref'], '#/$defs/updateNode')
        self.assertEqual(part['$defs']['updateNode'], full['$defs']['updateNode'])
        self.assertLess(len(out), len(json.dumps(full)) / 4)
        # Every local reference inside the printed entries resolves within the output.
        refs = set()

        def collect(value):
            if isinstance(value, dict):
                ref = value.get('$ref')
                if isinstance(ref, str) and ref.startswith('#/$defs/'):
                    refs.add(ref[len('#/$defs/'):])
                for item in value.values():
                    collect(item)
            elif isinstance(value, list):
                for item in value:
                    collect(item)
        collect(part['$defs'])
        self.assertLessEqual(refs, set(part['$defs']))

    def test_transitive_references_are_followed(self):
        from inspan.core import query as core_query
        fake = {'$schema': 's', '$defs': {'a': {'$ref': '#/$defs/b'}, 'b': {'items': [{'$ref': '#/$defs/c'}]},
                                          'c': {'type': 'string'}, 'd': {'type': 'number'}}}
        with patch.object(core_query, 'bundled_schema', return_value=fake):
            self.assertEqual(core_query.schema_definition('proposal', 'a'),
                             {'$schema': 's', '$ref': '#/$defs/a', '$defs': {k: fake['$defs'][k] for k in 'abc'}})

    def test_unknown_definition_lists_the_names(self):
        code, _, err = run('schema', 'proposal', '--def', 'nope')
        self.assertEqual(code, 2)
        error = json.loads(err)['error']
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('createNode', error['message'])
        code, _, err = run('schema', 'node', '--def', 'x')
        self.assertEqual(code, 2)

    def test_without_def_the_output_is_unchanged(self):
        from inspan.core.query import bundled_schema
        code, out, _ = run('schema', 'proposal')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), bundled_schema('proposal'))


if __name__ == '__main__':
    unittest.main()
