"""Read commands from a large real-project run: Node keys, path filters, unknown IDs, history summaries,
content-policy display, and --out handling for large data documents."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
from unittest import mock

from test_artifact_model import ArtifactCase, binding
from test_drift import DriftCase
from test_node_deletion import DeletionCase
from inspan.cli import main as cli
from inspan.cli import check as cli_check
from inspan.code.implementation_check import DEFAULT_IGNORE
from inspan.core.model_store import read_snapshot
from inspan.core.node_trash import prepare_node_deletion


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main([*map(str, args)])
    return code, out.getvalue(), err.getvalue()


class CLICase(ArtifactCase):
    def inspan(self, *args, code=0):
        status, out, err = run('--project', self.project, *args)
        self.assertEqual(status, code, err or out)
        return json.loads(out) if code == 0 else json.loads(err)['error']


class NodeKeyTests(CLICase):
    def test_reads_accept_a_node_key_where_they_take_a_node_id(self):
        self.assertEqual(self.inspan('get', 'FEAT-012')['id'], 'n_feat_012')
        self.assertEqual(self.inspan('context', 'FEAT-012', '--depth', '0')['root'], 'n_feat_012')
        self.assertEqual(self.inspan('references', 'DOM-002')['nodeId'], 'n_dom_002')
        self.assertEqual(self.inspan('related', 'DOM-002', '--depth', '0')['nodes'][0]['id'], 'n_dom_002')
        self.assertEqual(self.inspan('impact', 'DOM-002'), self.inspan('impact', 'n_dom_002'))
        self.assertEqual(self.inspan('edges', '--node', 'DOM-002'), self.inspan('edges', '--node', 'n_dom_002'))
        self.assertEqual(self.inspan('views', '--node', 'DOM-002'), self.inspan('views', '--node', 'n_dom_002'))
        self.assertEqual(self.inspan('content-schemas', '--node', 'DOM-002')['node']['nodeId'], 'n_dom_002')
        self.app_file()
        aid, _, _ = self.register([binding('n_feat_012')])
        self.assertEqual([a['id'] for a in self.inspan('artifacts', '--node', 'FEAT-012')], [aid])
        self.assertEqual(self.inspan('code-targets', 'FEAT-012')['targets'][0]['artifactId'], aid)
        self.assertTrue(self.inspan('log', '--node', 'FEAT-012')['items'])
        error = self.inspan('get', 'FEAT-999', code=2)
        self.assertEqual(error, {'code': 'INVALID_INPUT', 'message': 'unknown node FEAT-999', 'action': 'fix_input',
                                 'retryable': False})

    def test_get_prints_compact_json_one_record_per_line(self):
        # Loop-12 round 6: get beside cat passed the 30K output limit and both were read again. The same JSON, no
        # indentation: one line for one record, one line per record inside the brackets for several.
        status, out, _ = run('--project', self.project, 'get', 'FEAT-012')
        self.assertEqual(status, 0)
        node = json.loads(out)
        self.assertEqual(out, json.dumps(node, ensure_ascii=False, separators=(',', ':')) + '\n')
        status, out, _ = run('--project', self.project, 'get', 'FEAT-012', 'DOM-002', '--brief')
        lines = out.splitlines()
        self.assertEqual((lines[0], lines[-1], len(lines)), ('[', ']', 4))
        self.assertEqual([json.loads(line.rstrip(','))['key'] for line in lines[1:3]], ['FEAT-012', 'DOM-002'])
        self.assertEqual(json.loads(out), self.inspan('get', 'FEAT-012', 'DOM-002', '--brief'))

    def test_get_as_update_prints_the_update_node_operation_with_the_current_values(self):
        node = self.inspan('get', 'DOM-002')
        [field] = list(node['content'])[:1]
        ops = self.inspan('get', 'DOM-002', '--path', f'/content/{field}', '--path', '/content/x-new', '--as-update')
        self.assertEqual(ops, [{'opId': 'op_update_DOM-002', 'action': 'update_node',
                                'reason': '<one short sentence citing the request>',
                                'basis': '<user_explicit|source_explicit|inferred>', 'nodeId': 'n_dom_002',
                                'expectedRevision': node['revision'],
                                'changes': [{'op': 'replace', 'path': f'/content/{field}',
                                             'value': node['content'][field]},
                                            {'op': 'add', 'path': '/content/x-new', 'value': None}]}])
        # Always a list, one operation per Node, in the order given.
        both = self.inspan('get', 'FEAT-012', 'DOM-002', '--path', '/summary', '--as-update')
        self.assertEqual([op['nodeId'] for op in both], ['n_feat_012', 'n_dom_002'])
        for args, said in ((('--as-update',), 'add --path'), (('--path', '/revision', '--as-update'), '/revision'),
                           (('--path', '/content', '--as-update'), 'not /content'),
                           (('--path', '/summary', '--as-update', '--brief'), 'two forms')):
            with self.subTest(args=args):
                error = self.inspan('get', 'DOM-002', *args, code=2)
                self.assertEqual(error['code'], 'INVALID_INPUT')
                self.assertIn(said, error['message'])

    def test_the_as_update_reason_placeholder_is_refused_until_it_is_filled(self):
        # Loop-12 round 6 review: only the basis placeholder failed validation; the reason placeholder reached history.
        [op] = self.inspan('get', 'DOM-002', '--path', '/summary', '--as-update')
        op['basis'] = 'user_explicit'
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_as_update',
                    'status': 'ready', 'summary': 'Ticket t05 asks for a shorter summary', 'questions': [],
                    'operations': [op]}
        path = Path(self.project).parent / 'as-update.proposal.json'
        path.write_text(json.dumps(proposal))
        status, out, _ = run('--project', self.project, 'validate-proposal', path)
        self.assertEqual(status, 1, out)
        self.assertIn(f"{op['opId']}: reason is the printed placeholder '<one short sentence citing the request>'",
                      json.loads(out)['errors'][0])
        path.write_text(json.dumps({**proposal, 'summary': '<what this changes>',
                                    'operations': [{**op, 'reason': 'Ticket t05 asks for it'}]}))
        status, out, _ = run('--project', self.project, 'validate-proposal', path)
        self.assertEqual((status, json.loads(out)['errors']),
                         (1, ["summary is the printed placeholder '<what this changes>'; say what the Proposal changes"]))
        path.write_text(json.dumps({**proposal, 'operations': [{**op, 'reason': 'Ticket t05 asks for it'}]}))
        status, out, _ = run('--project', self.project, 'validate-proposal', path)
        self.assertEqual(status, 0, out)

    def test_search_ranks_the_node_whose_key_is_the_term_first(self):
        self.assertEqual(self.inspan('search', 'FEAT-012')[0]['id'], 'n_feat_012')
        self.assertEqual(self.inspan('search', 'feat-012')[0]['id'], 'n_feat_012', 'keys match like other terms, casefolded')


class TrashHintTests(DeletionCase):
    def test_a_trashed_node_names_its_trash_entry_and_the_restore_command(self):
        node = read_snapshot(self.project)[f'model/nodes/{self.node}.json']
        key = json.loads(node)['key']
        self.apply(prepare_node_deletion(self.project, self.node))
        trash_id = next(iter(json.loads(raw)['id'] for path, raw in read_snapshot(self.project).items()
                             if path.startswith('trash/nodes/')))
        for ref in (self.node, key):
            status, _, err = run('--project', self.project, 'get', ref)
            error = json.loads(err)['error']
            self.assertEqual((status, error['code']), (2, 'INVALID_INPUT'))
            self.assertIn(f'unknown node {ref}; it is in the trash as {trash_id}', error['message'])
            self.assertIn(f'inspan restore {trash_id}', error['message'])
        status, _, err = run('--project', self.project, 'context', self.node)
        self.assertIn(f'inspan trash {trash_id}', json.loads(err)['error']['message'])
        # History still knows the deleted Node, so log --node lists its changes instead of refusing the ID.
        status, out, _ = run('--project', self.project, 'log', '--node', self.node)
        self.assertEqual(status, 0)
        self.assertTrue(json.loads(out)['items'])


class ArtifactPathTests(CLICase):
    def setUp(self):
        super().setUp()
        for path in ('src/app.py', 'src/lib/util.py', 'tests/test_app.py'):
            self.app_file(path)
        change, meta, _ = self.commit_ops([
            {'opId': f'op_file_{i}', 'action': 'create_artifact', 'basis': 'user_explicit', 'reason': 'Register',
             'tempId': f'tmp:file{i}', 'artifact': {'path': path, 'bindings': bindings}}
            for i, (path, bindings) in enumerate((('src/app.py', [binding()]), ('src/lib/util.py', []),
                                                  ('tests/test_app.py', [binding('n_feat_012', 'verifies')])))])
        self.ids = {path: meta['temporaryIds'][f'tmp:file{i}']
                    for i, path in enumerate(('src/app.py', 'src/lib/util.py', 'tests/test_app.py'))}

    def paths(self, *args):
        return [item['path'] for item in self.inspan('artifacts', '--summary', *args)]

    def test_path_forms_folder_prefix_and_binding_filters(self):
        app = self.project.parent
        self.assertEqual(self.paths('--path', 'src/app.py'), ['src/app.py'])
        self.assertEqual(self.paths('--path', './src/app.py'), ['src/app.py'])
        self.assertEqual(self.paths('--path', str(app / 'src/app.py')), ['src/app.py'])
        self.assertEqual(sorted(self.paths('--path', 'src')), ['src/app.py', 'src/lib/util.py'])
        self.assertEqual(sorted(self.paths('--path', './src/')), ['src/app.py', 'src/lib/util.py'])
        self.assertEqual(self.paths('--path', 'sr'), [], 'a prefix matches whole folder names only')
        self.assertEqual(self.paths('--path', 'src/missing.py'), [])
        self.assertEqual(len(self.paths('--path', '.')), 3)
        for bad in ('../outside.py', 'src/../src/app.py', str(app.parent / 'elsewhere.py')):
            with self.subTest(path=bad):
                self.assertEqual(self.inspan('artifacts', '--path', bad, code=2)['code'], 'INVALID_FILE_PATH')
        self.assertEqual(sorted(self.paths('--bound')), ['src/app.py', 'tests/test_app.py'])
        self.assertEqual(self.paths('--unbound'), ['src/lib/util.py'])
        self.assertEqual(self.paths('--unbound', '--path', 'tests'), [])
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):  # argparse: mutually exclusive
            cli.main(['--project', str(self.project), 'artifacts', '--bound', '--unbound'])

    def test_artifact_with_a_path_points_to_the_id_or_the_listing(self):
        error = self.inspan('artifact', 'src/app.py', code=2)
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn(f"registered path of {self.ids['src/app.py']}", error['message'])
        error = self.inspan('artifact', 'src/other.py', code=2)
        self.assertIn('inspan artifacts --path src/other.py', error['message'])
        self.assertEqual(self.inspan('artifact', 'a_missing', code=2)['message'], 'unknown artifact a_missing')


class UnknownInputTests(CLICase):
    def test_unknown_ids_and_meaningless_arguments_are_refused_alike(self):
        self.app_file()
        _, change, _ = self.register()
        change_id = change['id']
        for args in (('log', '--node', 'n_nope'), ('log', '--entity', 'edge', '--target', 'e_nope'),
                     ('diff', change_id, '--entity', 'node', '--target', 'n_nope')):
            with self.subTest(args=args):
                error = self.inspan(*args, code=2)
                self.assertEqual(error['code'], 'INVALID_INPUT')
                self.assertIn('not in the current model or in any recorded change', error['message'])
        # A live record that nothing recorded touched is a valid filter with an empty result.
        self.assertEqual(self.inspan('log', '--entity', 'view', '--target', 'v_case_overview')['total'], 0)
        self.assertEqual(self.inspan('test-run', 'show', '--change-set', 'chg_nope', code=2),
                         {'code': 'UNKNOWN_CHANGESET', 'message': 'unknown ChangeSet: chg_nope', 'action': 'inspect',
                          'retryable': False})
        self.assertEqual(self.inspan('test-run', 'show', '--change-set', change_id)['items'], [])
        error = self.inspan('edges', '--direction', 'incoming', code=2)
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('--node', error['message'])
        error = self.inspan('impact', 'n_dom_002', '--changed-path', 'content/states', code=2)
        self.assertEqual(error['code'], 'INVALID_INPUT')
        self.assertIn('JSON Pointer', error['message'])
        for command in ('view', 'render'):
            with self.subTest(command=command):
                error = self.inspan(command, 'n_dom_002', code=2)
                self.assertIn('that is a Node ID: inspan views --node n_dom_002', error['message'])

    def test_a_missing_input_file_is_invalid_input_not_a_store_error(self):
        missing = self.project.parent / 'nope.json'
        for args in (('compile', missing), ('bulk', 'status', missing)):
            with self.subTest(args=args[0]):
                status, _, err = run(*(('--project', self.project) if args[0] == 'compile' else ()), *args)
                self.assertEqual(status, 2)
                self.assertEqual(json.loads(err), {'error': {
                    'code': 'INVALID_INPUT', 'message': f'input file not found: {missing}', 'action': 'fix_input',
                    'retryable': False}, 'exitCode': 2})

    def test_a_missing_bundled_document_stays_a_store_error(self):
        # Only files the user named are INVALID_INPUT; a schema missing from a broken install is not the user's input.
        from inspan.core.query import InputFileError, load, load_input
        missing = self.project.parent / 'schemas' / 'v0.0.1' / 'gone.schema.json'
        with self.assertRaises(FileNotFoundError):
            load(missing)
        with self.assertRaises(InputFileError):
            load_input(missing)


class HistorySummaryTests(CLICase):
    def setUp(self):
        super().setUp()
        for name in ('a', 'b', 'c'):
            self.app_file(f'src/{name}.py')
        change, _, _ = self.commit_ops([
            {'opId': f'op_file_{name}', 'action': 'create_artifact', 'basis': 'user_explicit', 'reason': 'Register',
             'tempId': f'tmp:file_{name}', 'artifact': {'path': f'src/{name}.py', 'bindings': [binding()]}}
            for name in ('a', 'b', 'c')])
        self.change = change

    def test_log_trace_and_diff_summaries_replace_bodies_with_counts(self):
        full = self.inspan('log', '--limit', '1')['items'][0]
        short = self.inspan('log', '--limit', '1', '--summary')['items'][0]
        self.assertEqual(len(full['operations']), 3)
        self.assertNotIn('operations', short)
        self.assertNotIn('impactNodeIds', short)
        self.assertEqual((short['operationCount'], short['operationCounts']), (3, {'artifact.create': 3}))
        self.assertEqual(short['impactCount'], len(full['impactNodeIds']))
        self.assertEqual({k: v for k, v in short.items() if k not in ('operationCount', 'operationCounts', 'impactCount')},
                         {k: v for k, v in full.items() if k not in ('operations', 'impactNodeIds')})
        trace = self.inspan('trace', self.change['id'], '--summary')
        self.assertNotIn('operations', trace['changeSet'])
        self.assertEqual(trace['changeSet']['operationCounts'], {'artifact.create': 3})
        self.assertTrue(all('operations' not in t['changeSet'] for t in trace['transactions']))
        self.assertEqual(trace['approvalRequirement'], self.inspan('trace', self.change['id'])['approvalRequirement'])
        diff = self.inspan('diff', self.change['id'], '--summary')
        self.assertEqual((diff['fileCount'], diff['fileCounts']), (3, {'artifact.create': 3}))
        item = diff['files'][0]
        self.assertEqual(set(item), {'operationId', 'entity', 'targetId', 'action', 'beforeRevision', 'afterRevision',
                                     'changeCount', 'changedPaths'})
        self.assertEqual(item['changedPaths'], [''])


class ContentPolicyDisplayTests(CLICase):
    def test_validate_folds_unmapped_content_warnings_and_config_shows_effective_values(self):
        result = self.inspan('validate')
        lines = [w for w in result['warnings'] if 'no content schema' in w]
        self.assertEqual(len(lines), 1)
        self.assertFalse([w for w in result['warnings'] if 'content schema unavailable' in w])
        listed = {(item['layer'], item['type']): item['nodeIds'] for item in result['unmappedContent']}
        self.assertEqual(listed[('L6', 'feature_spec')], ['n_feat_012'])
        self.assertNotIn(('L1', 'domain_rule'), listed, 'a bound type is not unmapped')
        count = sum(len(ids) for ids in listed.values())
        self.assertTrue(lines[0].startswith(f'{count} Nodes have no content schema'))
        self.assertIn('L6/feature_spec (1)', lines[0])
        self.assertIn('inspan config --effective', lines[0])
        config = self.inspan('config')
        self.assertNotIn('effective', config)
        effective = self.inspan('config', '--effective')
        self.assertEqual({k: v for k, v in effective.items() if k != 'effective'}, config)
        self.assertEqual(effective['effective']['validation']['contentSchemas'],
                         [{'layer': 'L1', 'type': 'domain_rule', 'schemaId': 'core.state-machine', 'version': '0.0.1'}])
        self.assertEqual(effective['effective']['validation']['unmappedContent'], 'warn')
        self.assertEqual(effective['effective']['implementation'],
                         {'layers': ['L3', 'L4', 'L5', 'L6'], 'ignore': list(DEFAULT_IGNORE), 'findings': 'error'})


class OutputTests(CLICase):
    def test_out_file_bytes_equal_stdout(self):
        target = self.project.parent / 'config.out.json'
        status, out, _ = run('--project', self.project, 'compile',
                             Path(__file__).resolve().parent / 'fixtures/minimal/proposals/case-hold-resolved.proposal.json',
                             '--out', target)
        self.assertEqual(status, 0)
        self.assertEqual(target.read_text(encoding='utf-8'), out)

    def test_large_outputs_refuse_an_existing_out_first_and_print_a_summary(self):
        app = self.project.parent
        self.app_file('src/app.py', b'def handler():\n    return 1\n')
        existing = app / 'inventory.json'
        existing.write_text('{}', encoding='utf-8')
        status, out, err = run('scan', 'inventory', app, '--out', existing)
        self.assertEqual((status, out), (2, ''), 'refused before scanning: nothing computed, nothing printed')
        self.assertEqual(json.loads(err)['error']['code'], 'OUTPUT_WRITE_FAILED')
        self.assertEqual(existing.read_text(encoding='utf-8'), '{}')
        target = app / 'inventory.new.json'
        status, out, _ = run('scan', 'inventory', app, '--out', target)
        summary = json.loads(out)
        full = json.loads(target.read_text(encoding='utf-8'))
        self.assertEqual((summary['kind'], summary['counts']), (full['kind'], full['counts']))
        self.assertTrue(summary['contentOmitted'])
        self.assertEqual(summary['omittedKeys'], [k for k, v in full.items() if isinstance(v, list)])
        self.assertEqual((summary['contentBytes'], summary['outputPath']), (len(target.read_bytes()), str(target)))
        status, out, _ = run('scan', 'index', target, '--out', app / 'index.json')
        self.assertEqual(status, 0)
        self.assertNotIn('sections', json.loads(out))
        self.assertIn('sections', json.loads((app / 'index.json').read_text(encoding='utf-8')))

    def test_scan_inventory_out_summary_keeps_rule_warnings(self):
        app = self.project.parent
        self.app_file('src/app.py', b'def handler():\n    return 1\n')
        target = app / 'inventory.json'
        status, out, err = run('scan', 'inventory', app, '--role', 'nomatch/**=source', '--out', target)
        self.assertEqual(status, 0, err)
        summary = json.loads(out)
        self.assertEqual(summary['warnings'], json.loads(target.read_text(encoding='utf-8'))['warnings'])
        self.assertIn('rule nomatch/**=source matched no inventoried file', summary['warnings'][0])
        self.assertNotIn('warnings', summary['omittedKeys'])

    def test_scan_suggestion_survives_an_unreadable_store_and_keeps_the_inventory(self):
        folder = self.project.parent / 'side'
        (folder / '.inspan').mkdir(parents=True)  # partly initialised: no config.json
        (folder / 'src').mkdir()
        (folder / 'src' / 'a.py').write_text('def a():\n    return 1\n', encoding='utf-8')
        inventory, draft = self.project.parent / 'side.inv.json', self.project.parent / 'side.sugg.json'
        status, out, err = run('scan', 'inventory', folder, '--suggest-out', draft, '--out', inventory)
        self.assertEqual(status, 0, err)
        self.assertEqual(json.loads(err)['warning']['code'], 'PROJECT_UNREADABLE')
        self.assertTrue(inventory.exists())
        paths = [op['artifact']['path'] for op in json.loads(draft.read_text(encoding='utf-8'))['operations']]
        self.assertEqual(paths, ['src/a.py'])

    def test_bulk_section_markdown_prints_markdown_also_when_the_out_write_fails(self):
        folder = self.project.parent / 'inputs'
        folder.mkdir()
        (folder / 'a.md').write_text('# A\n\nhello\n', encoding='utf-8')
        catalog, classified, index = (self.project.parent / f'{name}.json' for name in ('cat', 'cls', 'idx'))
        for args in (('bulk', 'scan', folder, '--out', catalog),
                     ('bulk', 'classify', catalog, '--actor', 'test-user', '--rule', '**=design', '--out', classified),
                     ('bulk', 'index', classified, '--out', index)):
            self.assertEqual(run(*args)[0], 0, args)
        section = json.loads(run('bulk', 'sections', index, '--leaf')[1])['sections'][0]['id']
        target = self.project.parent / 'section.md'
        status, written, _ = run('bulk', 'section', index, section, '--format', 'markdown', '--out', target)
        self.assertEqual((status, written), (0, target.read_text(encoding='utf-8')))
        status, failed, err = run('bulk', 'section', index, section, '--format', 'markdown', '--out', target)
        self.assertEqual((status, failed), (2, written), 'the same markdown, not the section_text JSON')
        self.assertEqual(json.loads(err)['error']['code'], 'OUTPUT_WRITE_FAILED')


class DriftOutputTests(DriftCase):
    def test_drift_suggest_out_refuses_an_existing_file_first_and_a_late_failure_prints_the_folded_view(self):
        self.registered()
        self.init_git()
        self.app_file('src/b.py', b'tracked\n')
        existing = self.project.parent / 'drift.proposal.json'
        existing.write_text('{}', encoding='utf-8')
        status, out, err = run('--project', self.project, 'drift', '--suggest-out', existing)
        self.assertEqual((status, out), (2, ''), 'refused before the drift report: nothing computed, nothing printed')
        self.assertEqual(json.loads(err)['error']['code'], 'OUTPUT_WRITE_FAILED')
        with mock.patch.object(cli_check, 'precheck_outputs'):  # a write that fails after the precheck (race)
            status, out, err = run('--project', self.project, 'drift', '--details', '--suggest-out', existing)
        self.assertEqual(status, 2)
        printed = json.loads(out)
        self.assertNotIn('suggestedProposal', printed, 'the draft never reaches stdout when --suggest-out was given')
        self.assertEqual((printed['suggestion']['createArtifact'], printed['suggestion']['output']), (1, None))
        self.assertEqual(existing.read_text(encoding='utf-8'), '{}')
