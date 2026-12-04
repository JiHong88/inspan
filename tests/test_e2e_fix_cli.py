"""CLI defects from an end-to-end run on a large real project: validate-proposal as strict as compile, bulk ledger writers
with --out, artifacts --path globs, CLI argument consistency, read commands during an apply,
readable schema errors, and the GUI harness card's ChangeSet totals."""
import _paths  # noqa: F401  (puts src/ first on sys.path)
import json
import threading
import time
import unittest

import test_bulk_where_decide as where_case
from test_artifact_model import binding, create_op
from test_cli_query_fixes import CLICase, run
from inspan.cli import main as cli
from inspan.gui import api as gui_api
from inspan.core.query import ModelQuery
from inspan.core.model_store import project_access
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.validate_proposal import check_proposal


class ProposalCheckTests(CLICase):
    """D5: what compile rejects, validate-proposal rejects first, naming the operation."""

    def registered(self, **extra):
        self.app_file()
        aid, _, _ = self.register([binding('n_feat_012')])
        return aid

    def errors(self, operations, suffix='check'):
        report = check_proposal(self.plan(operations, suffix), self.project)
        return report['errors'], report['warnings']

    def test_replace_on_an_absent_key_fails_validation_and_compile_names_the_operation(self):
        aid = self.registered()
        op = self.update_op(aid, [{'op': 'replace', 'path': '/description', 'value': 'Entry point'}])
        errors, _ = self.errors([op])
        self.assertEqual(errors, ['op_edit_artifact: replace missing key: /description; use op add for a field the '
                                  'document does not have yet'])
        with self.assertRaises(CompileError) as caught:
            compile_proposal(self.plan([op], 'absent_key'), self.project)
        self.assertIn('op_edit_artifact: replace missing key: /description', str(caught.exception))
        node = ModelQuery(self.project).get_node('n_feat_012')
        update = {'opId': 'op_drop_summary', 'action': 'update_node', 'basis': 'user_explicit', 'reason': 'trim',
                  'nodeId': 'n_feat_012', 'expectedRevision': node['revision'],
                  'changes': [{'op': 'remove', 'path': '/content/nope'}]}
        self.assertEqual(self.errors([update])[0], ['op_drop_summary: remove missing key: /content/nope'])

    def test_a_free_text_unit_id_fails_validation_in_words(self):
        aid = self.registered()
        added = dict(binding('n_feat_012'), unitId='GET /api/cases')
        errors, _ = self.errors([self.update_op(aid, [{'op': 'add', 'path': '/bindings/-', 'value': added}])])
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith('op_edit_artifact: artifact.schema.json: '), errors)
        self.assertIn("'unitId'] 'GET /api/cases' does not match '^u_[A-Za-z0-9_-]{3,64}': needs u_ followed by "
                      '3-64 letters, digits, _ or -', errors[0])
        self.assertNotIn(r'(?![\s\S])', errors[0])
        unknown = dict(binding('n_feat_012'), unitId='u_not_declared')
        errors, _ = self.errors([self.update_op(aid, [{'op': 'add', 'path': '/bindings/-', 'value': unknown}])])
        self.assertEqual(len(errors), 1, errors)
        self.assertRegex(errors[0], r'^op_edit_artifact: a_\w+: binding references missing unit u_not_declared$')

    def test_node_path_bindings_warn_before_apply_when_dangling_or_positional(self):
        self.app_file()
        dangling = dict(binding('n_dom_002'), nodePath='/content/terms/99/nope')
        positional = dict(binding('n_dom_002', relation='verifies'), nodePath='/content/states/1')
        named = dict(binding('n_dom_002', status='suggested'), nodePath='/content/states')
        errors, warnings = self.errors([create_op(bindings=[dangling, positional, named])])
        self.assertEqual(errors, [])
        self.assertIn('op_file: binding nodePath /content/terms/99/nope does not resolve in n_dom_002 after this '
                      'Proposal; it is kept as written and inspan quality reports it after apply', warnings)
        self.assertIn('op_file: binding nodePath /content/states/1 of n_dom_002 addresses a list item by position; it '
                      'points at another item when the list is reordered (bind the list itself or a named field)', warnings)
        self.assertFalse([w for w in warnings if '/content/states ' in w or w.endswith('/content/states')], warnings)
        # Once registered, the same binding is not warned about again by an unrelated edit of its Artifact.
        aid, _, _ = self.register([positional])
        errors, warnings = self.errors([self.update_op(aid, [{'op': 'add', 'path': '/description', 'value': 'Case states'}])])
        self.assertEqual(errors, [])
        self.assertFalse([w for w in warnings if 'nodePath' in w], warnings)


class SchemaMessageTests(CLICase):
    """D11: the rule in words with its limit, never a raw regex or a 100-item echo."""

    def test_bad_op_id_says_what_an_op_id_needs(self):
        op = create_op()
        op['opId'] = 'op_'
        error = self.inspan('validate-proposal', self.save_plan([op]), code=1)['errors'][0]
        self.assertEqual(error, "schema ['operations', 0, 'opId']: 'op_' does not match '^op_[A-Za-z0-9_-]{1,64}': "
                                'needs op_ followed by 1-64 letters, digits, _ or -')

    def test_a_one_character_op_id_validates(self):
        op = create_op()
        op['opId'] = 'op_1'
        self.inspan('validate-proposal', self.save_plan([op]))

    def test_too_many_source_refs_states_the_limit_without_echoing_them(self):
        op = create_op()
        op['sourceRefs'] = [f'docs/a.md#section-{i:03d}' for i in range(100)]
        error = self.inspan('validate-proposal', self.save_plan([op]), code=1)['errors'][0]
        self.assertEqual(error, "schema ['operations', 0, 'sourceRefs']: the list of 100 items is too long: "
                                'at most 50 allowed')

    def save_plan(self, operations):
        path = self.project.parent / 'proposal.json'
        path.write_text(json.dumps(self.plan(operations)), encoding='utf-8')
        return path

    def inspan(self, *args, code=0):
        status, out, err = run('--project', self.project, *args)
        self.assertEqual(status, code, err or out)
        return json.loads(out)


class ArtifactPathAndArgumentTests(CLICase):
    """D7 and D9: globs in artifacts/code-targets --path, positional edges NODE."""

    def setUp(self):
        super().setUp()
        for path in ('src/app.py', 'src/api/cases.py', 'infra/env.sh'):
            self.app_file(path)
        self.ids = {path: self.register([binding('n_feat_012')], path=path, suffix=path.replace('/', '_').replace('.', '_'))[0]
                    for path in ('src/app.py', 'src/api/cases.py', 'infra/env.sh')}

    def paths(self, *args):
        return sorted(item['path'] for item in self.inspan('artifacts', *args))

    def test_artifacts_path_takes_a_glob_like_bulk_commands(self):
        self.assertEqual(self.paths('--path', 'src/**'), ['src/api/cases.py', 'src/app.py'])
        self.assertEqual(self.paths('--path', './**/*.sh'), ['infra/env.sh'])
        self.assertEqual(self.paths('--path', 'src/*.py'), ['src/app.py'])
        self.assertEqual(self.paths('--path', 'src'), ['src/api/cases.py', 'src/app.py'], 'a folder still works')
        error = self.inspan('artifacts', '--path', '../**', code=2)
        self.assertEqual(error['code'], 'INVALID_FILE_PATH')
        self.assertIn('relative glob', error['message'])
        for value in ('../x/[', 'src/../infra'):
            error = self.inspan('artifacts', '--path', value, code=2)
            self.assertEqual(error['code'], 'INVALID_FILE_PATH')
            self.assertIn('relative glob', error['message'], value)

    def test_code_targets_filters_by_path(self):
        everything = self.inspan('code-targets', 'n_feat_012')
        self.assertEqual(len(everything['targets']), 3)
        only = self.inspan('code-targets', 'FEAT-012', '--path', 'src/**')
        self.assertEqual(sorted(t['path'] for t in only['targets']), ['src/api/cases.py', 'src/app.py'])
        self.assertEqual(only['summary']['files'], 2)
        self.assertEqual(self.inspan('code-targets', 'n_feat_012', '--path', 'infra')['summary']['files'], 1)

    def test_edges_takes_the_node_positionally_like_get(self):
        self.assertEqual(self.inspan('edges', 'n_dom_002'), self.inspan('edges', '--node', 'n_dom_002'))
        self.assertEqual(self.inspan('edges', 'DOM-002', '--direction', 'incoming'),
                         self.inspan('edges', '--node', 'n_dom_002', '--direction', 'incoming'))
        self.assertEqual(self.inspan('edges', 'n_dom_002', '--node', 'DOM-002'), self.inspan('edges', '--node', 'n_dom_002'))
        self.assertEqual(self.inspan('edges', 'n_dom_002', '--node', 'n_feat_012', code=2)['code'], 'INVALID_INPUT')


class BulkLedgerOutputTests(unittest.TestCase):
    """D6: bulk batch/link/decide --out print a summary; D9: bulk where takes the ledger positionally."""
    setUp = where_case.BulkWhereDecideTests.setUp
    save = where_case.BulkWhereDecideTests.save
    json_of = where_case.BulkWhereDecideTests.json_of
    error_of = where_case.BulkWhereDecideTests.error_of

    def test_ledger_writers_print_a_summary_not_the_ledger(self):
        p = self.paths
        batched = self.json_of('bulk', 'batch', p['l1'], '--index', p['index'], '--group', self.access['id'],
                               '--id', 'b_access', '--brief-out', p['brief'], '--out', p['l2'])
        ledger = json.loads(p['l2'].read_bytes())
        self.assertNotIn('batches', batched)
        self.assertEqual((batched['revision'], batched['contentOmitted'], batched['outputPath']),
                         (ledger['revision'], True, str(p['l2'])))
        self.assertEqual(batched['batch'], {'batchId': 'b_access', 'proposalId': None, 'chars': ledger['batches'][0]['chars'],
                                            'revision': ledger['batches'][0]['revision'], 'sectionCount': 2})
        self.assertEqual(batched['briefOutput'], str(p['brief']))
        self.save('proposal', {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_sum',
                               'status': 'ready', 'summary': 'S', 'questions': [], 'operations': []})
        linked = self.json_of('bulk', 'link', p['l2'], 'b_access', '--proposal-file', p['proposal'], '--out', p['l3'])
        self.assertEqual((linked['batch']['proposalId'], linked['contentOmitted']), ('prop_sum', True))
        self.assertNotIn('batches', linked)
        decided = self.json_of('bulk', 'decide', p['l3'], self.archive['id'], '--index', p['index'], '--as', 'reference',
                               '--reason', 'background', '--actor', 'u', '--out', self.root / 'l4.json')
        self.assertEqual((decided['decided'], decided['contentOmitted']), (1, True))
        self.assertNotIn('decisions', decided)
        self.assertEqual(json.loads((self.root / 'l4.json').read_bytes())['decisions'][0]['sectionId'], self.archive['id'])
        whole = self.json_of('bulk', 'decide', p['l3'], self.archive['id'], '--index', p['index'], '--as', 'reference',
                             '--reason', 'background', '--actor', 'u')
        self.assertIn('decisions', whole, 'without --out stdout is still the new ledger')

    def test_where_takes_the_ledger_positionally_like_status_and_map(self):
        p = self.paths
        old = self.json_of('bulk', 'where', '04_설계_구성안.md#access', '--index', p['index'], '--ledger', p['l1'])
        new = self.json_of('bulk', 'where', p['l1'], '04_설계_구성안.md#access', '--index', p['index'])
        self.assertEqual(new, old)
        self.assertEqual(self.error_of('bulk', 'where', '04_설계_구성안.md#access', '--index', p['index'])['code'], 'INVALID_LEDGER')
        self.assertEqual(self.error_of('bulk', 'where', p['l1'], '04_설계_구성안.md#access', '--index', p['index'],
                                       '--ledger', p['l1'])['code'], 'INVALID_LEDGER')


class ReadWaitTests(CLICase):
    """D10: a read waits a few seconds for a writer instead of failing at once; writes keep failing at once."""

    def hold_write(self, seconds):
        held = threading.Event()

        def worker():
            with project_access(self.project, mode='write'):
                held.set()
                time.sleep(seconds)

        thread = threading.Thread(target=worker)
        thread.start()
        self.addCleanup(thread.join)
        held.wait(5)

    def test_read_commands_wait_for_a_parallel_apply(self):
        self.hold_write(0.5)
        self.assertEqual(self.inspan('get', 'n_feat_012')['id'], 'n_feat_012')
        self.hold_write(0.5)
        status, _, err = run('--project', self.project, '--wait', '0', 'get', 'n_feat_012')
        self.assertEqual((status, json.loads(err)['error']['code']), (75, 'STORE_BUSY'))

    def test_only_reads_get_the_default_wait(self):
        parse = cli.parser().parse_args
        self.assertEqual(cli.default_wait(parse(['validate-proposal', 'p.json'])), cli.READ_WAIT)
        self.assertEqual(cli.default_wait(parse(['edges'])), cli.READ_WAIT)
        self.assertGreaterEqual(cli.READ_WAIT, 3)
        for argv in (['apply', 'p.json'], ['recover', 'tx_x'], ['git', 'record', 'chg_x', '--actor', 'a'],
                     ['test-run', 'record', 'r.json'], ['artifact-observation', 'record', 'a_x'],
                     ['impact-review', 'record', 'r.json'], ['gui']):
            with self.subTest(argv=argv):
                self.assertEqual(cli.default_wait(parse(argv)), 0.0)


class HarnessCountTests(CLICase):
    """GUI: /api/history carries totals over every ChangeSet, whatever the page size."""

    def test_history_counts_cover_every_page(self):
        self.app_file()
        for suffix in ('one', 'two', 'three'):
            self.app_file(f'src/{suffix}.py')
            self.register([binding('n_feat_012')], path=f'src/{suffix}.py', suffix=suffix)
        ctx = gui_api.GuiContext(self.project)
        page = gui_api.history_list(ctx, limit='1')
        total = page['result']['total']
        self.assertGreaterEqual(total, 3)
        self.assertEqual(len(page['result']['items']), 1)
        everything = gui_api.history_list(ctx, limit='100')['result']['items']
        self.assertEqual(page['gui']['counts'], {
            'total': total,
            'approved': sum((i['approval'] or {}).get('status') == 'approved' for i in everything),
            'rejected': sum((i['approval'] or {}).get('status') == 'rejected' for i in everything),
            'committed': sum(i['executionStatus'] == 'committed' for i in everything)})
        self.assertGreaterEqual(page['gui']['counts']['committed'], 3)


if __name__ == '__main__':
    unittest.main()
