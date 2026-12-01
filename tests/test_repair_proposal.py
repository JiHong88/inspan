"""Rewriting broken records with a Proposal: replace_* and `inspan repair --draft-out`.

Each case copies tests/fixtures/minimal, journals real writes through compile -> prepare -> apply, breaks
files outside Core, then writes a replace_* Proposal (by hand or with --draft-out) and runs
the real validate-proposal, compile, prepare, approve and apply. Core fills the managed fields, an
unchanged journal value compiles to a journal repair, and every other value is the Proposal's.
"""
import _paths  # noqa: F401  (puts src/ first on sys.path)
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import shlex
import shutil
import tempfile
import unittest
import uuid
from unittest.mock import patch

from jsonschema import Draft202012Validator

from project_support import MINIMAL, MINIMAL_PROPOSALS, minimal_project
from inspan.cli import main as cli
from inspan.cli import apply as cli_apply
from inspan.core.apply_engine import apply_changeset, prepare_apply
from inspan.core.resources import schema_directory
from inspan.core.model_repair import check_repairs
from inspan.core.model_store import byte_hash, decode_json, document_hash
from inspan.core.proposal_compiler import CompileError, compile_proposal
from inspan.core.repair_proposal import MANAGED, draft_repair_proposal, excerpt
from inspan.core.repair_restore import RepairTargetError
from inspan.core.validate import naming_repairs, repair_files, validate_project
from inspan.core.validate_proposal import check_proposal

DOM = 'n_dom_002'                        # journaled by case-hold-resolved, draft
DOM_PATH = f'model/nodes/{DOM}.json'
BASELINE = 'n_prd_003'                   # approved, never journaled
BASELINE_PATH = f'model/nodes/{BASELINE}.json'
VIEW = 'v_case_overview'
VIEW_PATH = f'model/views/{VIEW}.json'
FIELDS = {'node': ('layer', 'type', 'title', 'summary', 'content'),
          'edge': ('from', 'to', 'type', 'status', 'reason', 'watchPaths'),
          'view': ('title', 'description', 'sections')}


class ReplaceCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='inspan-repair-proposal-')
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name) / '.inspan'
        shutil.copytree(MINIMAL, self.project)
        (self.project / 'cache').mkdir()
        proposal = decode_json((MINIMAL_PROPOSALS / 'case-hold-resolved.proposal.json').read_bytes())
        change, _ = compile_proposal(proposal, self.project)
        self.first_tx = self.apply(prepare_apply(self.project, change))['transactionId']
        self.edge = next(op['targetId'] for op in change['operations'] if op['entity'] == 'edge')
        self.edge_path = f'model/edges/{self.edge}.json'

    # -- helpers ---------------------------------------------------------------------------
    def apply(self, prepared):
        approval = {'status': 'approved', 'requestHash': prepared['requestHash'],
                    'approvedBy': 'test-human', 'approvedAt': '2026-11-03T00:00:00Z',
                    'approvedVia': 'interactive_tty'}
        result = apply_changeset(self.project, prepared, approval)
        self.assertEqual(result['status'], 'applied', result)
        return result

    def propose(self, *operations):
        proposal = {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                    'status': 'ready', 'summary': 'Repair proposal fixture', 'questions': [],
                    'operations': [dict(op, basis='user_explicit', reason='Repair proposal fixture') for op in operations]}
        change, _ = compile_proposal(proposal, self.project)
        return self.apply(prepare_apply(self.project, change))

    def read(self, path):
        return decode_json((self.project / path).read_bytes())

    def rewrite(self, path, change):
        document = self.read(path)
        change(document)
        (self.project / path).write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding='utf-8')

    def truncate(self, path):
        file = self.project / path
        file.write_bytes(file.read_bytes().rstrip()[:-1])

    def current_hash(self, path):
        file = self.project / path
        return byte_hash(file.read_bytes()) if file.exists() else None

    def replace(self, path, record, *, entity=None, op_id='op_fix_001', **fields):
        entity = entity or path.split('/')[1][:-1]
        op = {'opId': op_id, 'action': f'replace_{entity}', 'reason': 'Rewrite the broken record',
              'basis': 'user_explicit', 'path': path, 'baseFileHash': self.current_hash(path), entity: record}
        op.update(fields)
        return op

    def record(self, value, entity='node'):
        return {field: deepcopy(value[field]) for field in FIELDS[entity] if field in value}

    def proposal(self, *operations, **fields):
        return {'schemaVersion': '0.0.1', 'kind': 'modeling_proposal', 'proposalId': 'prop_' + uuid.uuid4().hex,
                'status': 'ready', 'summary': 'Rewrite broken records', 'questions': [],
                'operations': list(operations), **fields}

    def compile(self, proposal):
        report = check_proposal(proposal, self.project)
        self.assertEqual(report['errors'], [])  # validate-proposal agrees with compile
        return compile_proposal(proposal, self.project)

    def repair(self, proposal):
        """Compile, prepare, approve and apply; then the model is valid and nothing is broken."""
        change, info = self.compile(proposal)
        prepared = prepare_apply(self.project, change)
        self.assertTrue(prepared['approvalRequirement']['required'])
        self.apply(prepared)
        self.assertEqual(validate_project(self.project, quiet=True)[0], [])
        self.assertEqual(check_repairs(self.project)['status'], 'ok')
        for op in change['operations']:
            self.assertEqual(self.read(op['path']), op['data'])
        return change, info, prepared

    def refused(self, proposal, text):
        """Both validate-proposal and compile refuse it, naming `text`; nothing is written."""
        before = {p: (self.project / p).read_bytes() for p in (DOM_PATH, BASELINE_PATH, self.edge_path)
                  if (self.project / p).exists()}
        errors = check_proposal(proposal, self.project)['errors']
        self.assertTrue(any(text in error for error in errors), errors)
        with self.assertRaises(CompileError) as caught:
            compile_proposal(proposal, self.project)
        self.assertIn(text, str(caught.exception))
        self.assertEqual({p: (self.project / p).read_bytes() for p in before}, before)
        return str(caught.exception)


class CompileTests(ReplaceCase):
    def test_replace_node_keeps_an_outside_edit_and_restores_the_deleted_title(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: (d.pop('title'), d['content'].update(description='edited outside Core')))
        record = dict(self.record(self.read(DOM_PATH)), title=journaled['title'])
        change, info, prepared = self.repair(self.proposal(self.replace(DOM_PATH, record)))
        # A repair with impact candidates stores their routes as hops.
        self.assertEqual((change['schemaVersion'], bool(change.get('impactHops'))), ('0.0.1', True))
        self.assertEqual(change['trigger']['entity'], 'external')
        [op] = change['operations']
        self.assertEqual((op['id'], op['action'], op['source'], op['replacesTransactionId']),
                         ('op_fix_001', 'repair', 'proposal', self.first_tx))
        self.assertNotIn('sourceTransactionId', op)
        node = self.read(DOM_PATH)
        self.assertEqual(node['content']['description'], 'edited outside Core')
        self.assertEqual((node['key'], node['lifecycle'], node['revision']),
                         (journaled['key'], journaled['lifecycle'], journaled['revision'] + 1))
        [summary] = info['repairs']
        self.assertEqual((summary['opId'], summary['state'], summary['cause']), ('op_fix_001', 'edited', 'schema'))
        self.assertIn('/title', [c['path'] for c in summary['changes']])               # against the broken file
        self.assertIn('/content/description', [c['path'] for c in summary['journalChanges']])  # against the journal
        self.assertNotIn('excerpt', summary)
        self.assertEqual(prepared['repairs'][0]['source'], 'proposal')

    def test_an_unchanged_journal_value_compiles_to_a_journal_repair(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.update(revision='x'))
        change, _, _ = self.repair(self.proposal(self.replace(DOM_PATH, self.record(journaled))))
        [op] = change['operations']
        self.assertEqual((op['source'], op['sourceTransactionId']), ('journal', self.first_tx))
        self.assertEqual(self.read(DOM_PATH), dict(journaled, revision=journaled['revision'] + 1))

    def test_truncated_json_shows_an_excerpt_of_its_bytes(self):
        journaled = self.read(DOM_PATH)
        self.truncate(DOM_PATH)
        change, info, _ = self.repair(self.proposal(self.replace(DOM_PATH, self.record(journaled))))
        [summary] = info['repairs']
        self.assertEqual((summary['cause'], summary['changes']), ('invalid_json', None))
        self.assertIn('"type": "domain_rule"', summary['excerpt'])  # where the decoder stopped
        self.assertIsInstance(summary['excerptTruncated'], bool)
        self.assertNotIn('excerpt', json.dumps(change))  # never in the ChangeSet or its journal

    def test_a_reviewed_node_with_changed_content_is_draft_again(self):
        node = self.read(DOM_PATH)
        self.propose({'opId': 'op_review', 'action': 'transition_node', 'nodeId': DOM,
                      'expectedRevision': node['revision'], 'fromLifecycle': 'draft', 'toLifecycle': 'review'})
        head = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.repair(self.proposal(self.replace(DOM_PATH, dict(self.record(head), title='Rewritten'))))
        self.assertEqual(self.read(DOM_PATH)['lifecycle'], 'draft')

    def test_an_unchanged_reviewed_node_keeps_its_lifecycle(self):
        node = self.read(DOM_PATH)
        self.propose({'opId': 'op_review', 'action': 'transition_node', 'nodeId': DOM,
                      'expectedRevision': node['revision'], 'fromLifecycle': 'draft', 'toLifecycle': 'review'})
        head = self.read(DOM_PATH)
        self.truncate(DOM_PATH)
        change, _, _ = self.repair(self.proposal(self.replace(DOM_PATH, self.record(head))))
        self.assertEqual((change['operations'][0]['source'], self.read(DOM_PATH)['lifecycle']), ('journal', 'review'))

    def test_an_unrecorded_baseline_is_draft_and_keeps_its_valid_key(self):
        original = self.read(BASELINE_PATH)
        self.rewrite(BASELINE_PATH, lambda d: d.pop('title'))
        change, info, _ = self.repair(self.proposal(self.replace(BASELINE_PATH, self.record(original))))
        [op] = change['operations']
        self.assertEqual((op['source'], op['replacesTransactionId']), ('proposal', None))
        node = self.read(BASELINE_PATH)
        self.assertEqual((node['key'], node['lifecycle'], node['revision']), (original['key'], 'draft', 2))
        self.assertEqual(info['repairs'][0]['journalChanges'], None)

    def test_replace_edge_with_a_new_reason(self):
        journaled = self.read(self.edge_path)
        self.truncate(self.edge_path)
        record = dict(self.record(journaled, 'edge'), reason='Rewritten reason')
        change, _, prepared = self.repair(self.proposal(self.replace(self.edge_path, record)))
        edge = self.read(self.edge_path)
        self.assertEqual((edge['reason'], edge['origin'], edge['revision']),
                         ('Rewritten reason', journaled['origin'], journaled['revision'] + 1))
        self.assertEqual(change['operations'][0]['source'], 'proposal')

    def test_replace_of_a_missing_file_is_refused(self):
        journaled = self.read(VIEW_PATH)
        (self.project / VIEW_PATH).unlink()
        self.refused(self.proposal(self.replace(VIEW_PATH, self.record(journaled, 'view'))), f'{VIEW_PATH} does not exist')


class RefusalTests(ReplaceCase):
    def test_managed_fields_are_refused_by_name(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        for field in MANAGED['node']:
            with self.subTest(field=field):
                record = dict(self.record(journaled), **{field: journaled.get(field, '2026-11-03T00:00:00Z')})
                self.refused(self.proposal(self.replace(DOM_PATH, record)),
                             f"op_fix_001: '{field}' is managed by Core; omit it from replace_node")
        edge = dict(self.record(self.read(self.edge_path), 'edge'), origin='human')
        self.refused(self.proposal(self.replace(self.edge_path, edge)), "'origin' is managed by Core")

    def test_base_file_hash_must_be_the_file_now(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        proposal = self.proposal(self.replace(DOM_PATH, self.record(journaled)))
        self.rewrite(DOM_PATH, lambda d: d.update(summary='edited again'))
        message = self.refused(proposal, 'changed since the Proposal was written')
        self.assertIn('run inspan repair --check', message)
        missing = self.proposal(self.replace(DOM_PATH, self.record(journaled), baseFileHash=None))
        self.refused(missing, 'the file is now ')

    def test_a_valid_record_is_not_a_target(self):
        record = self.record(self.read(BASELINE_PATH))
        self.refused(self.proposal(self.replace(BASELINE_PATH, record)), f'{BASELINE_PATH} is not broken; use update_node')

    def test_another_broken_record_left_out_is_refused(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.rewrite(BASELINE_PATH, lambda d: d.update(revision='x'))
        message = self.refused(self.proposal(self.replace(DOM_PATH, self.record(journaled))),
                               'project model is invalid: 1 broken record(s) are not repaired by this ChangeSet: '
                               f'{BASELINE_PATH}')
        self.assertIn('inspan repair --draft-out FILE --all', message)

    def test_an_error_outside_the_targets_is_refused(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.rewrite(self.edge_path, lambda d: d.update(to='n_nowhere'))  # schema-valid, dangling
        self.refused(self.proposal(self.replace(DOM_PATH, self.record(journaled))), 'dangling edge reference')

    def test_layer_and_type_stay_as_journaled(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        record = dict(self.record(journaled), type='domain_concept')
        self.refused(self.proposal(self.replace(DOM_PATH, record)), 'layer and type stay')

    def test_the_kept_holder_of_a_duplicate_id_cannot_be_rewritten(self):
        copy = 'model/nodes/n_dom_002_copy.json'
        (self.project / copy).write_bytes((self.project / DOM_PATH).read_bytes())
        record = self.record(self.read(DOM_PATH))
        # The file at its own path is kept: the copy is the one to discard or repair.
        for proposal in (self.proposal(self.replace(DOM_PATH, record)),
                         self.proposal(self.replace(DOM_PATH, record), self.replace(copy, record, op_id='op_fix_002'))):
            self.refused(proposal, f'{DOM_PATH} cannot be rewritten: not broken: the duplicate id comes from {copy}')

    def test_shape_rules(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        replace = self.replace(DOM_PATH, self.record(journaled))
        update = {'opId': 'op_update', 'action': 'update_node', 'reason': 'x', 'basis': 'user_explicit',
                  'nodeId': BASELINE, 'expectedRevision': 1, 'changes': [{'op': 'replace', 'path': '/title', 'value': 'y'}]}
        cases = {
            'a repair Proposal holds only replace_* (replace_config included), discard_*, restore_journal_* and rekey_node; '
            'move op_update to another Proposal': self.proposal(replace, update),
            'a repair Proposal cannot carry restructuring or structural suggestions':
                self.proposal(replace, structuralSuggestions=[{'kind': 'split', 'nodeIds': [DOM], 'reason': 'x',
                                                               'requiresReview': True}]),
            'only one replace_*, discard_*, restore_journal_* or rekey_node per file is supported':
                self.proposal(replace, dict(replace, opId='op_fix_002')),
            "'0.0.1' was expected": dict(self.proposal(replace), schemaVersion='0.9.0'),
        }
        for text, proposal in cases.items():
            with self.subTest(text=text):
                self.refused(proposal, text)
        self.assertEqual(check_proposal(self.proposal(update))['errors'], [])  # without a repair op: an ordinary one

    def test_the_repaired_model_must_pass_the_full_check(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        record = dict(self.record(journaled), content=dict(journaled['content'], unexpected='x'))
        self.refused(self.proposal(self.replace(DOM_PATH, record)), 'repaired model is invalid: ')

    def test_an_untouched_duplicate_key_partner_is_not_a_target(self):
        journaled = self.read(DOM_PATH)
        self.rewrite(DOM_PATH, lambda d: d.update(key=self.read(BASELINE_PATH)['key']))  # the edited holder
        self.refused(self.proposal(self.replace(BASELINE_PATH, self.record(self.read(BASELINE_PATH)))),
                     'not broken: the duplicate key comes from ' + DOM_PATH)
        self.repair(self.proposal(self.replace(DOM_PATH, self.record(journaled))))
        self.assertEqual(self.read(DOM_PATH)['key'], journaled['key'])

    def test_a_key_clash_gets_a_new_key_only_without_a_journaled_one(self):
        key = self.read(DOM_PATH)['key']
        original = self.read(BASELINE_PATH)
        self.rewrite(BASELINE_PATH, lambda d: d.update(key=key))  # neither holder is edited: both are targets
        # The journaled key stays, so rewriting only DOM leaves the clash for the final check.
        message = self.refused(self.proposal(self.replace(DOM_PATH, self.record(self.read(DOM_PATH)))),
                               'repaired model is invalid: ')
        self.assertIn(f'duplicate node key: {key}', message)
        self.repair(self.proposal(self.replace(BASELINE_PATH, self.record(original))))
        self.assertTrue(self.read(BASELINE_PATH)['key'].startswith('PRD-'))  # the file's DOM- key is not its layer's
        self.assertEqual(self.read(DOM_PATH)['key'], key)


class MixedRouteTests(ReplaceCase):
    def test_journal_and_proposal_values_go_in_one_changeset(self):
        node, edge = self.read(DOM_PATH), self.read(self.edge_path)
        original = self.read(BASELINE_PATH)
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        self.truncate(self.edge_path)
        self.rewrite(BASELINE_PATH, lambda d: d.update(revision='x'))
        proposal = self.proposal(self.replace(DOM_PATH, self.record(node)),
                                 self.replace(self.edge_path, dict(self.record(edge, 'edge'), reason='New reason'),
                                              op_id='op_fix_002'),
                                 self.replace(BASELINE_PATH, self.record(original), op_id='op_fix_003'))
        change, info, _ = self.repair(proposal)
        self.assertEqual({op['path']: op['source'] for op in change['operations']},
                         {DOM_PATH: 'journal', self.edge_path: 'proposal', BASELINE_PATH: 'proposal'})
        self.assertEqual(len(info['repairs']), 3)


class DraftTests(ReplaceCase):
    def run_cli(self, *args, project=True):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([*(['--project', str(self.project)] if project else []), *map(str, args)])
        return code, out.getvalue(), err.getvalue()

    def test_round_trip_keeps_an_outside_edit_and_ends_valid(self):
        self.rewrite(DOM_PATH, lambda d: (d.pop('title'), d['content'].update(description='edited outside Core')))
        self.truncate(self.edge_path)
        work = self.project.parent
        draft, plan, prepared, approval = (work / name for name in ('draft.json', 'plan.json', 'prepared.json',
                                                                     'approval.json'))
        code, out, err = self.run_cli('repair', '--draft-out', draft, '--all')
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual((report['kind'], report['status'], report['proposalPath']), ('repair_draft', 'ready', str(draft)))
        # The next commands write design/ files named after the draft (validate.repair_files), never a fixed name.
        with naming_repairs(self.project):
            next_prepared, _ = repair_files([str(draft), document_hash(json.loads(draft.read_bytes()))])
        next_plan = next_prepared[:-len('.prepared.json')] + '.plan.json'
        self.assertEqual([shlex.split(line) for line in report['next']],
                         [['inspan', 'validate-proposal', str(draft)],
                          ['inspan', 'compile', str(draft), '--out', next_plan],
                          ['inspan', 'prepare', next_plan, '--out', next_prepared]])
        self.assertEqual({t['path']: t['filledFrom'] for t in report['targets']},
                         {DOM_PATH: 'journal', self.edge_path: 'journal'})
        self.assertEqual(next(t for t in report['targets'] if t['path'] == DOM_PATH)['droppedEdits'],
                         ['/content/description'])
        self.assertIn('excerpt', next(t for t in report['targets'] if t['path'] == self.edge_path))
        proposal = json.loads(draft.read_bytes())
        self.assertEqual((proposal['schemaVersion'], proposal['status']), ('0.0.1', 'ready'))
        [question] = proposal['questions']
        self.assertFalse(question['blocking'])
        self.assertIn('/content/description', question['text'])
        self.assertTrue(all(op['basis'] == 'source_explicit' for op in proposal['operations']))
        # The user keeps the outside edit, as the question asks.
        op = next(op for op in proposal['operations'] if op['path'] == DOM_PATH)
        op['node']['content']['description'] = 'edited outside Core'
        draft.unlink()
        draft.write_text(json.dumps(proposal, ensure_ascii=False), encoding='utf-8')
        self.assertEqual(self.run_cli('validate-proposal', draft)[0], 0)
        code, _, err = self.run_cli('compile', draft, '--out', plan)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.run_cli('prepare', plan, '--out', prepared)[0], 0)
        self.assertEqual(self.run_cli('approve', prepared, '--by', 'tester', '--non-interactive', project=False)[0], 2)
        with patch.object(cli_apply, 'interactive', return_value=True), patch.object(cli_apply, 'confirm_interactively'):
            code, _, err = self.run_cli('approve', prepared, '--by', 'tester', '--out', approval, project=False)
        self.assertEqual(code, 0, err)
        code, out, err = self.run_cli('apply', prepared, '--approval', approval)
        self.assertEqual((code, json.loads(out)['status']), (0, 'applied'), err)
        self.assertEqual(self.run_cli('validate')[0], 0)
        self.assertEqual(self.run_cli('repair', '--check')[0], 0)
        self.assertEqual(self.read(DOM_PATH)['content']['description'], 'edited outside Core')
        unused = work / 'unused.json'
        code, out, _ = self.run_cli('repair', '--draft-out', unused, '--all')
        self.assertEqual((code, json.loads(out)['message']), (0, 'nothing to repair'))
        self.assertFalse(unused.exists())

    def test_an_unrecorded_target_blocks_until_its_fields_are_given(self):
        original = self.read(BASELINE_PATH)
        self.rewrite(BASELINE_PATH, lambda d: d.pop('title'))
        self.rewrite(DOM_PATH, lambda d: d.update(revision='x'))
        proposal, report = draft_repair_proposal(self.project, all_records=True)
        self.assertEqual({t['path']: (t['filledFrom'], t['omittedFields']) for t in report['targets']},
                         {DOM_PATH: ('journal', []), BASELINE_PATH: ('file', ['title'])})  # both routes, one draft
        op = next(op for op in proposal['operations'] if op['path'] == BASELINE_PATH)
        [question] = proposal['questions']
        self.assertEqual((proposal['status'], op['basis'], op['blockedBy'], question['blocking']),
                         ('needs_clarification', 'inferred', [question['id']], True))
        self.assertIn('do not guess', question['text'])
        self.assertNotIn('title', op['node'])
        with self.assertRaises(CompileError):
            compile_proposal(proposal, self.project)
        # A human gives the title and resolves the question.
        op['node']['title'] = original['title']
        del op['blockedBy']
        proposal.update(status='ready', questions=[])
        self.repair(proposal)
        self.assertEqual(self.read(BASELINE_PATH)['title'], original['title'])

    def test_an_unreadable_file_without_a_journal_drafts_an_empty_record(self):
        (self.project / BASELINE_PATH).write_text('{"id": ', encoding='utf-8')
        proposal, report = draft_repair_proposal(self.project, all_records=True)
        [target] = report['targets']
        self.assertEqual((target['filledFrom'], proposal['operations'][0]['node']), ('empty', {}))
        self.assertIn('excerpt', target)
        self.assertTrue(proposal['questions'][0]['blocking'])

    def test_argument_errors_and_refusals(self):
        self.rewrite(DOM_PATH, lambda d: d.pop('title'))
        work = self.project.parent
        for args in (('repair', '--check', '--draft-out', work / 'a.json'),
                     ('repair', DOM_PATH, '--draft-out', work / 'a.json', '--out', work / 'b.json'),
                     ('repair', '--draft-out', work / 'a.json'),
                     ('repair', '--draft-out', work / 'a.json', '--all', DOM_PATH)):
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual((code, out, json.loads(err)['error']['code']), (2, '', 'INVALID_INPUT'))
        with self.assertRaises(RepairTargetError) as caught:
            draft_repair_proposal(self.project, [DOM_PATH, BASELINE_PATH, 'n_nope'])
        self.assertEqual({t['target']: t['problem'] for t in caught.exception.targets},
                         {BASELINE_PATH: 'not_broken', 'n_nope': 'unknown'})
        self.assertTrue(str(caught.exception).startswith('cannot rewrite 2 target(s): '))
        self.assertFalse((work / 'a.json').exists())


class ContractTests(ReplaceCase):
    def test_old_proposals_compile_as_before(self):
        for path in sorted(MINIMAL_PROPOSALS.glob('*.proposal.json')):
            proposal = decode_json(path.read_bytes())
            if proposal['status'] != 'ready':
                continue
            with self.subTest(proposal=path.name):
                change, info = compile_proposal(proposal, minimal_project(self))
                self.assertEqual(change['schemaVersion'], '0.0.1')
                # impactAnalysis is the one additive compileInfo key (impact explanations); the rest is as before.
                self.assertEqual(set(info), {'temporaryIds', 'warnings', 'suggestedOnly', 'safety', 'proposalId',
                                             'impactAnalysis'})
                self.assertEqual(info['impactAnalysis']['status'], 'computed')

    def test_a_plain_proposal_on_a_broken_model_still_fails_cleanly(self):
        cases = {'truncated': lambda: self.truncate(BASELINE_PATH),
                 'no id': lambda: self.rewrite(BASELINE_PATH, lambda d: d.pop('id')),
                 'no title': lambda: self.rewrite(BASELINE_PATH, lambda d: d.pop('title'))}
        original = (self.project / BASELINE_PATH).read_bytes()
        update = {'opId': 'op_update', 'action': 'update_node', 'reason': 'x', 'basis': 'user_explicit',
                  'nodeId': DOM, 'expectedRevision': self.read(DOM_PATH)['revision'],
                  'changes': [{'op': 'replace', 'path': '/summary', 'value': 'y'}]}
        for name, damage in cases.items():
            with self.subTest(name=name):
                (self.project / BASELINE_PATH).write_bytes(original)
                damage()
                proposal = self.proposal(update)
                errors = check_proposal(proposal, self.project)['errors']
                self.assertTrue(any(BASELINE_PATH in e and 'run inspan repair --check' in e for e in errors), errors)
                with self.assertRaises(CompileError) as caught:
                    compile_proposal(proposal, self.project)
                self.assertIn('project model is invalid', str(caught.exception))

    def test_the_schema_keeps_repair_operations_apart_and_their_records_without_managed_fields(self):
        schema = json.loads((schema_directory() / 'proposal.schema.json').read_bytes())
        validator = Draft202012Validator(schema)
        journaled = self.read(DOM_PATH)
        replace = self.replace(DOM_PATH, self.record(journaled))
        update = {'opId': 'op_update', 'action': 'update_node', 'reason': 'x', 'basis': 'user_explicit',
                  'nodeId': BASELINE, 'expectedRevision': 1, 'changes': [{'op': 'replace', 'path': '/title', 'value': 'y'}]}
        self.assertEqual(list(validator.iter_errors(self.proposal(replace))), [])
        self.assertEqual(list(validator.iter_errors(self.proposal(update))), [])
        self.assertTrue(list(validator.iter_errors(self.proposal(replace, update))))  # the schema refuses the mix too
        for name in ('replaceNode', 'replaceEdge', 'replaceView'):
            record = schema['$defs'][name]['properties'][name[len('replace'):].lower()]['properties']
            self.assertFalse(set(record) & {'id', 'revision', 'schemaVersion', 'key', 'lifecycle', 'origin'}, name)

    def test_schema_command_prints_the_repair_proposal(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(['schema', 'proposal'])
        self.assertEqual(code, 0)
        self.assertIn('replaceNode', json.loads(out.getvalue())['$defs'])

    def test_excerpt_is_bounded(self):
        text, truncated = excerpt(b'{"a": "' + b'x' * 1000)
        self.assertLessEqual(len(text), 240)
        self.assertTrue(truncated)
        self.assertEqual(excerpt(b'{"a": 1'), ('{"a": 1', False))


if __name__ == '__main__':
    unittest.main()
